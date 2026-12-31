"""The pytest plugin, end to end, through a real pytest run.

`pytester` runs pytest in a project of its own, so these exercise what a consumer
actually gets: the entry point, the ini options, collection, and the outcome of
each generated test.
"""

from __future__ import annotations

import json

import pytest

from tests.conftest import REPO_ROOT
from tests.conftest import write_pyrefly_config

CLEAN = """\
from type_assert import assert_types

assert_types(len([1]), int)
assert_types(sorted({'b', 'a'}), list[str])
"""


@pytest.fixture
def project(pytester, monkeypatch):
    """Return a helper that lays out a project with a cases directory."""
    monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
    pytester.path.joinpath('pyrightconfig.json').write_text(
        json.dumps({'extraPaths': [str(REPO_ROOT)]}), encoding='utf-8'
    )
    pytester.path.joinpath('ty.toml').write_text(
        f'[environment]\nextra-paths = [{str(REPO_ROOT)!r}]\n', encoding='utf-8'
    )

    def _project(source, *, checkers='mypy', cases='cases', name='sample.py'):
        settings = f'type_assert_cases = {cases}\n' if cases is not None else ''
        pytester.makefile(
            '.ini',
            pytest=f'[pytest]\n{settings}type_assert_checkers = {checkers}\n',
        )
        if cases is not None:
            path = pytester.path / cases / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(source, encoding='utf-8')
        return pytester

    return _project


def test_a_clean_case_file_passes(project):
    result = project(CLEAN).runpytest()
    # One setup test, plus a runtime and a static test for each of two cases.
    result.assert_outcomes(passed=5)


def test_each_case_is_named_after_the_claim_it_makes(project):
    result = project(CLEAN).runpytest('--collect-only', '-q')
    # Compared as plain strings: the ids contain brackets, which are wildcards to
    # the fnmatch helpers.
    collected = set(result.outlines)
    assert 'cases/sample.py::setup' in collected
    assert 'cases/sample.py::len([1]) -> int [runtime]' in collected
    assert 'cases/sample.py::len([1]) -> int [static: mypy]' in collected
    assert "cases/sample.py::sorted({'b', 'a'}) -> list[str] [runtime]" in collected


def test_a_wrong_static_type_fails_only_that_case(project):
    source = CLEAN.replace('assert_types(len([1]), int)', 'assert_types(len([1]), str)')
    result = project(source).runpytest()
    result.assert_outcomes(passed=3, failed=2)


def test_a_supertype_fails_statically_but_passes_at_runtime(project):
    # `assert_type` is exact, so this is the case assignability would wrongly allow.
    source = 'from type_assert import assert_types\n\nassert_types(len([1]), object)\n'
    result = project(source).runpytest()
    result.assert_outcomes(passed=2, failed=1)
    result.stdout.fnmatch_lines(['*static: mypy*'])


def test_a_wrong_runtime_value_fails_the_runtime_half(project):
    source = (
        'from typing import Any\n\n'
        'from type_assert import assert_types\n\n'
        'def lies() -> Any:\n'
        '    return "not an int"\n\n'
        'assert_types(lies(), Any)\n'
    )
    result = project(source).runpytest()
    # `Any` satisfies the checker, so only the runtime half has anything to say.
    result.assert_outcomes(passed=3)


def test_a_value_the_type_system_would_promote_fails_the_runtime_half(project):
    # Returning an int for a declared float satisfies every checker, so only the
    # runtime half can say that the declaration does not match what is produced.
    source = (
        'from type_assert import assert_types\n\n'
        'def rounded() -> float:\n'
        '    return 1\n\n'
        'assert_types(rounded(), float)\n'
    )
    result = project(source).runpytest()
    result.assert_outcomes(passed=2, failed=1)
    result.stdout.fnmatch_lines(['*runtime*', '*is int 1, not float*'])


def test_an_error_outside_a_case_fails_the_setup_test(project):
    source = (
        'from type_assert import assert_types\n\nBAD: int = "no"\nassert_types(len([1]), int)\n'
    )
    result = project(source).runpytest()
    result.assert_outcomes(passed=2, failed=1)
    result.stdout.fnmatch_lines(['*::setup*'])


def test_a_malformed_file_fails_its_own_test_without_aborting_collection(project):
    source = 'from type_assert import assert_types\n\ndef helper():\n    assert_types(1, int)\n'
    result = project(source).runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(['*must be a statement at module level*'])


def test_a_syntax_error_reports_the_syntax_error(project):
    result = project('def broken(\n').runpytest()
    result.assert_outcomes(failed=1)
    result.stdout.fnmatch_lines(['*never closed*'])


def test_cases_are_independent_of_each_other(project):
    source = (
        'from type_assert import assert_types\n\n'
        'VALUES = []\n'
        'assert_types(VALUES.append(1), None)\n'
        'assert_types(len(VALUES), int)\n'
    )
    result = project(source).runpytest('-p', 'no:randomly')
    result.assert_outcomes(passed=5)


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_a_skip_block_skips_only_its_runtime_half(project, checker):
    source = (
        'from typing import Never\n\n'
        'from type_assert import assert_types\n'
        'from type_assert import skip_runtime\n\n\n'
        'def boom() -> Never:\n'
        '    raise ValueError\n\n\n'
        "with skip_runtime(reason='a reason'):\n"
        '    assert_types(boom(), Never)\n'
        '    assert_types(len([1]), str)\n'
    )
    result = project(source, checkers=checker).runpytest('-rs')
    result.assert_outcomes(passed=2, failed=1, skipped=2)
    result.stdout.fnmatch_lines(['*a reason*'])


QUOTED_NEVER = (
    'from typing import TYPE_CHECKING\n\n'
    'from type_assert import assert_types\n\n'
    'if TYPE_CHECKING:\n'
    '    from typing import Never\n\n\n'
    'def empty() -> list[Never]:\n'
    '    return []\n\n\n'
    "assert_types(empty(), 'list[Never]')\n"
)


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_a_quoted_type_only_a_checker_can_build_is_checked_statically(project, checker):
    result = project(QUOTED_NEVER, checkers=checker).runpytest('-rs')
    result.assert_outcomes(passed=2, skipped=1)
    result.stdout.fnmatch_lines(['*cannot be built at runtime*'])


def test_a_case_file_named_on_the_command_line_is_collected_once_as_cases(project):
    # pytest collects an explicitly named `.py` file as a test module whatever its
    # name; importing this one would run the quoted assertion at import and fail.
    result = project(QUOTED_NEVER).runpytest('cases/sample.py', '-rs')
    result.assert_outcomes(passed=2, skipped=1, errors=0)
    result.stdout.fnmatch_lines(['*cannot be built at runtime*'])


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_a_case_file_in_a_subdirectory_is_collected_and_checked(project, checker):
    # The wrong type is what proves the checker was pointed at the subdirectory too.
    source = CLEAN.replace('assert_types(len([1]), int)', 'assert_types(len([1]), str)')
    result = project(source, checkers=checker, name='core/sample.py').runpytest('-q')
    result.assert_outcomes(passed=3, failed=2)
    result.stdout.fnmatch_lines(
        [f'*cases/core/sample.py::len([[]1[]]) -> str [[]static: {checker}[]]*']
    )


def test_a_case_file_named_on_the_command_line_yields_the_same_tests(project):
    result = project(CLEAN).runpytest('cases/sample.py', '--collect-only', '-q')
    result.stdout.fnmatch_lines(['*::setup', '*len([[]1[]]) -> int [[]runtime[]]'])
    assert result.stdout.str().count('[runtime]') == 2


def test_a_quoted_type_the_runtime_can_build_is_held_to_by_both_halves(project):
    source = (
        'from type_assert import assert_types\n\n'
        "assert_types(len([1]), 'int')\n"
        "assert_types(len([1]), 'str')\n"
    )
    result = project(source).runpytest()
    # The right type passes both halves and the wrong one fails both: quoting weakens neither.
    result.assert_outcomes(passed=3, failed=2)


def test_nothing_is_collected_when_no_cases_directory_is_configured(project):
    result = project(CLEAN, cases=None).runpytest()
    result.assert_outcomes()


def test_files_outside_the_cases_directory_are_left_alone(project):
    pytester = project(CLEAN)
    pytester.path.joinpath('not_a_case.py').write_text(CLEAN, encoding='utf-8')
    result = pytester.runpytest()
    result.assert_outcomes(passed=5)


def test_an_unknown_checker_is_reported(project):
    result = project(CLEAN, checkers='nope').runpytest()
    result.stdout.fnmatch_lines(['*Unknown type checker*'])


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_either_checker_drives_the_static_half(project, checker):
    result = project(CLEAN, checkers=checker).runpytest()
    result.assert_outcomes(passed=5)


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_either_checker_catches_a_wrong_type(project, checker):
    source = 'from type_assert import assert_types\n\nassert_types(len([1]), str)\n'
    result = project(source, checkers=checker).runpytest()
    result.assert_outcomes(passed=1, failed=2)


def test_the_checker_defaults_to_mypy(pytester, monkeypatch):
    monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
    pytester.makefile('.ini', pytest='[pytest]\ntype_assert_cases = cases\n')
    directory = pytester.path / 'cases'
    directory.mkdir()
    directory.joinpath('sample.py').write_text(CLEAN, encoding='utf-8')
    result = pytester.runpytest()
    result.assert_outcomes(passed=5)


class TestSeveralCheckers:
    """A case can be held to more than one checker at once."""

    def test_each_case_gets_a_static_test_per_checker(self, project):
        result = project(CLEAN, checkers='mypy pyright').runpytest('--collect-only', '-q')
        collected = set(result.outlines)
        assert 'cases/sample.py::len([1]) -> int [static: mypy]' in collected
        assert 'cases/sample.py::len([1]) -> int [static: pyright]' in collected
        # One runtime test only: the value does not depend on who checked it.
        assert 'cases/sample.py::len([1]) -> int [runtime]' in collected

    def test_both_checkers_run(self, project):
        # setup + 2 cases x (1 runtime + 2 static) = 7
        result = project(CLEAN, checkers='mypy pyright').runpytest()
        result.assert_outcomes(passed=7)

    def test_a_wrong_type_fails_once_per_checker(self, project):
        source = 'from type_assert import assert_types\n\nassert_types(len([1]), str)\n'
        result = project(source, checkers='mypy pyright').runpytest()
        # The runtime half fails once, and each checker's static half fails.
        result.assert_outcomes(passed=1, failed=3)

    def test_the_failure_names_the_checker_that_reported_it(self, project):
        source = 'from type_assert import assert_types\n\nassert_types(len([1]), str)\n'
        result = project(source, checkers='mypy pyright').runpytest()
        result.stdout.fnmatch_lines(['*mypy reported 1 error*'])
        result.stdout.fnmatch_lines(['*pyright reported 1 error*'])

    def test_repeated_and_padded_names_are_tolerated(self, project):
        result = project(CLEAN, checkers='  mypy   mypy  ').runpytest('--collect-only', '-q')
        collected = [line for line in result.outlines if 'static' in line]
        # Named twice, so collected twice; pytest disambiguates the duplicate ids.
        assert len(collected) == 4

    def test_an_empty_setting_falls_back_to_the_default(self, project):
        result = project(CLEAN, checkers='').runpytest('--collect-only', '-q')
        assert any('static: mypy' in line for line in result.outlines)


class TestCheckerConfiguration:
    """The project's own checker configuration applies, and can be added to."""

    UNUSED_IGNORE = (
        'from type_assert import assert_types\n\nassert_types(len([1]), int)  # type: ignore\n'
    )

    def test_a_project_mypy_config_is_picked_up(self, project):
        # Nothing tells the checker about this file: it is found because the
        # checker runs from the rootdir, which is what makes project config work.
        pytester = project(self.UNUSED_IGNORE)
        pytester.path.joinpath('mypy.ini').write_text(
            '[mypy]\nwarn_unused_ignores = True\n', encoding='utf-8'
        )
        result = pytester.runpytest()
        # setup, runtime and static for the one case; the static half fails.
        result.assert_outcomes(passed=2, failed=1)
        result.stdout.fnmatch_lines(['*nused*ignore*'])

    def test_without_that_config_the_same_file_passes(self, project):
        result = project(self.UNUSED_IGNORE).runpytest()
        result.assert_outcomes(passed=3)

    def test_extra_mypy_arguments_are_passed_through(self, pytester, monkeypatch):
        monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
        pytester.makefile(
            '.ini',
            pytest=(
                '[pytest]\ntype_assert_cases = cases\n'
                'type_assert_mypy_args = --warn-unused-ignores\n'
            ),
        )
        directory = pytester.path / 'cases'
        directory.mkdir()
        directory.joinpath('sample.py').write_text(self.UNUSED_IGNORE, encoding='utf-8')
        result = pytester.runpytest()
        result.assert_outcomes(passed=2, failed=1)

    def test_extra_arguments_can_override_a_default(self, pytester, monkeypatch):
        # `--follow-imports=silent` is a default, so it has to be overridable.
        monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
        pytester.makefile(
            '.ini',
            pytest=(
                '[pytest]\ntype_assert_cases = cases\n'
                'type_assert_mypy_args = --follow-imports=normal\n'
            ),
        )
        directory = pytester.path / 'cases'
        directory.mkdir()
        directory.joinpath('sample.py').write_text(CLEAN, encoding='utf-8')
        result = pytester.runpytest()
        result.assert_outcomes(passed=5)

    def test_extra_pyright_arguments_are_passed_through(self, pytester, monkeypatch):
        monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
        pytester.path.joinpath('pyrightconfig.json').write_text(
            json.dumps({'extraPaths': [str(REPO_ROOT)]}), encoding='utf-8'
        )
        pytester.makefile(
            '.ini',
            pytest=(
                '[pytest]\ntype_assert_cases = cases\n'
                'type_assert_checkers = pyright\n'
                'type_assert_pyright_args = --level error\n'
            ),
        )
        directory = pytester.path / 'cases'
        directory.mkdir()
        directory.joinpath('sample.py').write_text(CLEAN, encoding='utf-8')
        result = pytester.runpytest()
        result.assert_outcomes(passed=5)

    def test_extra_ty_arguments_are_passed_through(self, pytester):
        pytester.path.joinpath('ty.toml').write_text(
            f'[environment]\nextra-paths = [{str(REPO_ROOT)!r}]\n', encoding='utf-8'
        )
        pytester.makefile(
            '.ini',
            pytest=(
                '[pytest]\ntype_assert_cases = cases\n'
                'type_assert_checkers = ty\n'
                'type_assert_ty_args = --ignore type-assertion-failure\n'
            ),
        )
        directory = pytester.path / 'cases'
        directory.mkdir()
        wrong = 'from type_assert import assert_types\n\nassert_types(len([1]), object)\n'
        directory.joinpath('sample.py').write_text(wrong, encoding='utf-8')
        result = pytester.runpytest()
        result.assert_outcomes(passed=3)

    def test_a_bad_argument_is_reported_rather_than_swallowed(self, pytester, monkeypatch):
        monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
        pytester.makefile(
            '.ini',
            pytest=(
                '[pytest]\ntype_assert_cases = cases\ntype_assert_mypy_args = --no-such-flag\n'
            ),
        )
        directory = pytester.path / 'cases'
        directory.mkdir()
        directory.joinpath('sample.py').write_text(CLEAN, encoding='utf-8')
        result = pytester.runpytest()
        result.stdout.fnmatch_lines(['*mypy failed to run*'])


def test_the_checker_runs_once_across_xdist_workers(project):
    # Each worker would otherwise type-check the cases again, into a cache of its own.
    pytester = project(CLEAN)
    result = pytester.runpytest_subprocess('-p', 'xdist', '-n', '2')
    result.assert_outcomes(passed=5)
    caches = list((pytester.path / '.mypy_cache').glob('type_assert-*'))
    assert [path.name for path in caches] == ['type_assert-mypy']


RAISES = """\
from type_assert import assert_types

assert_types(int('nope'), int)
"""

WRONG_TYPE = """\
from type_assert import assert_types

assert_types(len([1]), str)
"""

BROKEN_SETUP = """\
from type_assert import assert_types

VALUE: int = int('nope')

assert_types(VALUE, int)
"""


def test_a_case_that_raises_reports_the_case_not_the_plugin(project):
    result = project(RAISES).runpytest()
    report = '\n'.join(result.outlines)
    assert 'Running this raised ValueError' in report
    assert "sample.py:3: assert_types(int('nope'), int)" in report
    # The frames between pytest and the case file say nothing about the case.
    assert '_pytest/runner.py' not in report
    assert '_hookexec' not in report


def test_a_failed_assertion_reports_the_expected_and_actual_types(project):
    result = project(WRONG_TYPE).runpytest()
    report = '\n'.join(result.outlines)
    assert 'len([1]) -> str' in report
    assert "Runtime value of type 'int'" in report
    assert '_pytest/runner.py' not in report
    assert '_hookexec' not in report


def test_a_setup_that_raises_reports_the_line_it_raised_on(project):
    result = project(BROKEN_SETUP).runpytest()
    report = '\n'.join(result.outlines)
    assert 'Running this raised ValueError' in report
    assert 'sample.py:3:' in report
    assert '_pytest/runner.py' not in report
    assert '_hookexec' not in report


AFTER_NEVER = """\
from typing import Never
from typing import NoReturn

from type_assert import assert_types


def boom() -> NoReturn:
    raise RuntimeError


assert_types(boom(), Never)
assert_types(len([1]), str)
assert_types(boom(), Never)
"""


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_a_case_file_may_rebind_builtin_names(project, checker):
    # The guard a checker reads in front of each case relies on no builtin.
    source = (
        'from type_assert import assert_types\n\n'
        "id = bool = 'rebound'\n"
        'assert_types(len([1]), int)\n'
    )
    result = project(source, checkers=checker).runpytest()
    result.assert_outcomes(passed=3)


@pytest.mark.parametrize('checker', ['mypy', 'pyright', 'ty'])
def test_a_case_after_one_that_never_returns_is_still_checked(project, checker):
    # The checker would otherwise treat everything after the first `Never` as
    # unreachable and check none of it, passing the wrong case in the middle.
    result = project(AFTER_NEVER, checkers=checker).runpytest()
    result.assert_outcomes(passed=5, failed=2)
    result.stdout.fnmatch_lines([f'*len([[]1]) -> str [[]static: {checker}]*'])


class TestToolTable:
    """The settings can live in a `[tool.type-assert]` table of pyproject.toml."""

    UNUSED_IGNORE = TestCheckerConfiguration.UNUSED_IGNORE

    @pytest.fixture
    def table_project(self, pytester, monkeypatch):
        """Return a helper that configures a project through the table alone."""
        monkeypatch.setenv('MYPYPATH', str(REPO_ROOT))
        pytester.path.joinpath('pyrightconfig.json').write_text(
            json.dumps({'extraPaths': [str(REPO_ROOT)]}), encoding='utf-8'
        )

        def _project(table, source=CLEAN, ini=''):
            pytester.makepyprojecttoml(f'[tool.type-assert]\n{table}{ini}')
            directory = pytester.path / 'cases'
            directory.mkdir(exist_ok=True)
            directory.joinpath('sample.py').write_text(source, encoding='utf-8')
            return pytester

        return _project

    def test_the_cases_directory_is_read_from_the_table(self, table_project):
        result = table_project("cases = 'cases'\n").runpytest()
        result.assert_outcomes(passed=5)

    def test_the_checkers_are_read_from_the_table(self, table_project):
        pytester = table_project("cases = 'cases'\ncheckers = ['mypy', 'pyright']\n")
        result = pytester.runpytest('--collect-only', '-q')
        collected = set(result.outlines)
        assert 'cases/sample.py::len([1]) -> int [static: mypy]' in collected
        assert 'cases/sample.py::len([1]) -> int [static: pyright]' in collected

    def test_extra_checker_arguments_are_read_from_the_table(self, table_project):
        table = "cases = 'cases'\nmypy-args = ['--warn-unused-ignores']\n"
        result = table_project(table, self.UNUSED_IGNORE).runpytest()
        result.assert_outcomes(passed=2, failed=1)

    def test_the_table_takes_precedence_over_an_ini_option(self, table_project):
        ini = "\n[tool.pytest.ini_options]\ntype_assert_checkers = 'pyright'\n"
        pytester = table_project("cases = 'cases'\ncheckers = ['mypy']\n", ini=ini)
        result = pytester.runpytest('--collect-only', '-q')
        assert any('static: mypy' in line for line in result.outlines)
        assert not any('static: pyright' in line for line in result.outlines)

    def test_an_ini_option_fills_a_key_the_table_leaves_out(self, table_project):
        ini = "\n[tool.pytest.ini_options]\ntype_assert_checkers = 'pyright'\n"
        pytester = table_project("cases = 'cases'\n", ini=ini)
        result = pytester.runpytest('--collect-only', '-q')
        assert any('static: pyright' in line for line in result.outlines)
        assert not any('static: mypy' in line for line in result.outlines)

    def test_a_command_line_override_takes_precedence(self, table_project):
        pytester = table_project("cases = 'cases'\ncheckers = ['mypy']\n")
        result = pytester.runpytest('-o', 'type_assert_checkers=pyright', '--collect-only', '-q')
        assert any('static: pyright' in line for line in result.outlines)
        assert not any('static: mypy' in line for line in result.outlines)

    def test_an_unknown_key_is_a_usage_error(self, table_project):
        result = table_project("cases = 'cases'\ncheker = ['mypy']\n").runpytest()
        assert result.ret == pytest.ExitCode.USAGE_ERROR
        result.stderr.fnmatch_lines(["*unknown [[]tool.type-assert[]] key 'cheker'*"])

    @pytest.mark.parametrize(
        ('table', 'message'),
        [
            ('cases = 1\n', '*cases must be a string, got 1*'),
            ("cases = 'cases'\ncheckers = 'mypy'\n", '*checkers must be a list of strings*'),
            ("cases = 'cases'\nmypy-args = [1]\n", '*mypy-args must be a list of strings*'),
        ],
    )
    def test_a_value_of_the_wrong_type_is_a_usage_error(self, table_project, table, message):
        result = table_project(table).runpytest()
        assert result.ret == pytest.ExitCode.USAGE_ERROR
        result.stderr.fnmatch_lines([message])

    def test_the_table_is_ignored_without_the_plugin(self, table_project):
        # pytest checks its ini options against the registered ones, never this table.
        pytester = table_project("cases = 'cases'\n")
        result = pytester.runpytest('-p', 'no:type_assert', '--strict-config')
        assert result.ret == pytest.ExitCode.NO_TESTS_COLLECTED


DISAGREE = """\
from typing import Literal

from type_assert import assert_types
from type_assert import expect

assert_types(max(1, 2), expect(ty='Literal[1, 2]', others=int))
assert_types(
    1 + 1,
    expect(mypy=int, others='Literal[2]'),
)
assert_types(len([1]), int)
"""

ALL_CHECKERS = 'mypy pyrefly pyright ty'

REFUSED = """\
from type_assert import assert_types
from type_assert import expect
from type_assert import error


def same(value: int) -> int:
    return value


"""


class TestPerCheckerExpectations:
    """One case can pin what each checker infers where the checkers disagree."""

    @pytest.fixture
    def disagreeing(self, project, pytester):
        """Return a helper that lays out a project every checker can check."""
        write_pyrefly_config(pytester.path)
        return project

    def test_each_checker_is_held_to_its_own_type(self, disagreeing):
        result = disagreeing(DISAGREE, checkers=ALL_CHECKERS).runpytest('-v')
        # The setup, and per case one runtime test and one static test per checker.
        result.assert_outcomes(passed=1 + 3 * 5)
        result.stdout.fnmatch_lines(
            [
                '*::max(1, 2) -> ty: Literal?1, 2?, others: int ?runtime? PASSED*',
                '*::max(1, 2) -> int ?static: mypy? PASSED*',
                '*::max(1, 2) -> Literal?1, 2? ?static: ty? PASSED*',
                '*::1 + 1 -> Literal?2? ?static: pyrefly? PASSED*',
                '*::1 + 1 -> Literal?2? ?static: pyright? PASSED*',
            ]
        )

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_a_shared_type_alone_does_not_hold_under_every_checker(self, disagreeing, checker):
        source = DISAGREE.replace("expect(ty='Literal[1, 2]', others=int)", 'int')
        source = source.replace("expect(mypy=int, others='Literal[2]')", 'int')
        result = disagreeing(source, checkers=checker).runpytest()
        failed = {'mypy': 0, 'pyrefly': 1, 'pyright': 1, 'ty': 2}[checker]
        result.assert_outcomes(passed=7 - failed, failed=failed)

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_a_checker_that_stops_disagreeing_fails_its_case(self, disagreeing, checker):
        source = DISAGREE.replace(
            'len([1]), int', f"len([1]), expect({checker}='Literal[1]', others=int)"
        )
        result = disagreeing(source, checkers=ALL_CHECKERS).runpytest()
        result.assert_outcomes(passed=15, failed=1)
        result.stdout.fnmatch_lines([f'*len(?1?) -> Literal?1? ?static: {checker}?*'])
        result.stdout.fnmatch_lines([f'{checker} reported 1 error(s):'])

    @pytest.mark.parametrize(
        ('checker', 'code'),
        [
            ('pyrefly', 'assert-type'),
            ('pyright', 'reportAssertTypeFailure'),
            ('ty', 'type-assertion-failure'),
        ],
    )
    def test_a_checker_can_be_expected_to_infer_another_type(self, disagreeing, checker, code):
        source = f"""\
from type_assert import assert_types
from type_assert import expect
from type_assert import error

assert_types(1 + 1, expect(mypy=int, {checker}=error({code!r})))
"""
        result = disagreeing(source, checkers=f'mypy {checker}').runpytest('-v')
        result.assert_outcomes(passed=3, xfailed=1)
        result.stdout.fnmatch_lines([f'*::1 + 1 -> error ({code}) ?static: {checker}? XFAIL*'])

    @pytest.mark.parametrize(
        ('checker', 'code'),
        [
            ('mypy', 'arg-type'),
            ('pyrefly', 'bad-argument-type'),
            ('pyright', 'reportArgumentType'),
            ('ty', 'invalid-argument-type'),
        ],
    )
    def test_a_checker_can_be_expected_to_refuse_the_expression(self, disagreeing, checker, code):
        source = (
            REFUSED
            + f"""\
assert_types(same('a'), expect({checker}=error({code!r}), others=error()))
"""
        )
        result = disagreeing(source, checkers=ALL_CHECKERS).runpytest('-v')
        result.assert_outcomes(passed=2, xfailed=4)
        result.stdout.fnmatch_lines([f"*::same('a') -> error ({code}) ?static: {checker}? XFAIL*"])

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_an_error_without_that_code_is_only_about_the_expression(self, disagreeing, checker):
        # Each checker infers `int` for `same(1)`, so asserting `str` would be an error.
        source = (
            REFUSED
            + f"""\
assert_types(same(1), expect({checker}=error(), others=str))
"""
        )
        result = disagreeing(source, checkers=checker).runpytest()
        result.assert_outcomes(passed=1, failed=2)
        result.stdout.fnmatch_lines(
            [f'{checker} was expected to report an error on this case, but reported none.*']
        )

    def test_mypy_can_be_expected_to_fail_a_case(self, disagreeing):
        source = """\
from type_assert import assert_types
from type_assert import expect
from type_assert import error

assert_types(1 + 1, expect(ty=Literal[2], mypy=error('assert-type')))
"""
        result = disagreeing(
            'from typing import Literal\n' + source, checkers='mypy ty'
        ).runpytest()
        result.assert_outcomes(passed=3, xfailed=1)

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_an_expected_failure_fails_once_the_checker_passes(self, disagreeing, checker):
        source = f"""\
from type_assert import assert_types
from type_assert import expect
from type_assert import error

assert_types(len([1]), expect({checker}=error(), others=int))
"""
        result = disagreeing(source, checkers=ALL_CHECKERS).runpytest()
        result.assert_outcomes(passed=5, failed=1)
        result.stdout.fnmatch_lines(
            [f'{checker} was expected to report an error on this case, but reported none.*']
        )

    def test_an_expected_failure_is_reported_with_its_reason(self, disagreeing):
        source = (
            REFUSED
            + """\
assert_types(1 + 1, expect(mypy=int, ty=error('type-assertion-failure', reason='kept')))
assert_types(same('a'), expect(mypy=error('arg-type'), ty=error(reason='no code')))
"""
        )
        result = disagreeing(source, checkers='mypy ty').runpytest('-rx')
        result.assert_outcomes(passed=4, xfailed=3)
        result.stdout.fnmatch_lines(
            [
                'XFAIL *1 + 1 -> * - ty reports ?type-assertion-failure?: kept',
                "XFAIL *same('a') -> error ?static: ty? - ty reports an error: no code",
            ]
        )

    def test_an_expected_failure_fails_on_a_different_error(self, disagreeing):
        source = (
            REFUSED
            + """\
assert_types(same('a'), expect(mypy=error('arg-type'), ty=error('no-matching-overload')))
"""
        )
        result = disagreeing(source, checkers='mypy ty').runpytest()
        result.assert_outcomes(passed=2, xfailed=1, failed=1)
        result.stdout.fnmatch_lines(
            [
                "*same('a') -> error (no-matching-overload) ?static: ty?*",
                'ty was expected to report ?no-matching-overload? on this case, but did not.',
                '*invalid-argument-type*',
            ]
        )

    def test_a_checker_the_case_does_not_speak_for_fails(self, disagreeing):
        source = DISAGREE.replace(', others=int', ', mypy=int')
        result = disagreeing(source, checkers='mypy pyright ty').runpytest()
        result.assert_outcomes(passed=12, failed=1)
        result.stdout.fnmatch_lines(
            [
                '*max(1, 2) -> unstated ?static: pyright?*',
                'This case does not say what pyright infers.*',
            ]
        )

    def test_a_value_that_breaks_one_stated_type_fails_the_runtime_half(self, disagreeing):
        source = DISAGREE.replace("ty='Literal[1, 2]'", "ty='Literal[1, 3]'")
        result = disagreeing(source, checkers='mypy').runpytest()
        result.assert_outcomes(passed=6, failed=1)
        result.stdout.fnmatch_lines(
            ['The value does not have the type stated for ty: Literal?1, 3?']
        )

    def test_a_malformed_expectation_fails_the_setup_test(self, disagreeing):
        source = DISAGREE.replace("ty='Literal[1, 2]'", "flake8='str'")
        result = disagreeing(source).runpytest()
        result.assert_outcomes(failed=1)
        result.stdout.fnmatch_lines(['*unknown checker(s) flake8*'])

    def test_the_views_are_shared_across_xdist_workers(self, disagreeing):
        result = disagreeing(DISAGREE, checkers=ALL_CHECKERS).runpytest('-n', '2')
        result.assert_outcomes(passed=16)


SPLIT_BY_CHECKER = '''\
from __future__ import annotations

from typing import Any
from typing import Generic
from typing import Literal
from typing import Never
from typing import TypeVar
from typing import overload

from type_assert import assert_types
from type_assert import expect
from type_assert import error

T = TypeVar('T')
D = TypeVar('D')


class Base:
    """A base class."""


class A(Base):
    """One subclass."""


class B(Base):
    """Another subclass."""


class Box(Generic[T]):
    """A container that takes its item type from the items it is given."""

    def __init__(self, items: list[T] | None = None) -> None:
        """Keep the items."""
        self.items = items


@overload
def get(default: None = None) -> str | None: ...
@overload
def get(default: D) -> str | D: ...
def get(default: object = None) -> object:
    """Return the default."""
    return default


# mypy widens a literal default, and ty keeps it
assert_types(get(0), expect(mypy=str | int, ty=str | Literal[0]))
# mypy joins items of two classes to their base, and ty keeps a union
assert_types(Box([A(), B()]), expect(mypy=Box[Base], ty=Box[A | B]))
# With no items, each checker leaves the item type open in its own way
assert_types(Box([]), expect(mypy=Box[Never], ty=Box[Any]))
assert_types(Box([]), expect(mypy=Box[Never], ty=error('type-assertion-failure')))
'''


def test_cases_split_by_checker_fold_into_one_case_each(project):
    result = project(SPLIT_BY_CHECKER, checkers='mypy ty').runpytest('-v')
    result.assert_outcomes(passed=1 + 4 * 3 - 1, xfailed=1)
    result.stdout.fnmatch_lines(
        [
            '*::get(0) -> str | int ?static: mypy? PASSED*',
            '*::get(0) -> str | Literal?0? ?static: ty? PASSED*',
            '*::Box(?A(), B()?) -> Box?Base? ?static: mypy? PASSED*',
            '*::Box(?A(), B()?) -> Box?A | B? ?static: ty? PASSED*',
            '*::Box(??) -> Box?Any? ?static: ty? PASSED*',
            '*::Box(??) -> error (type-assertion-failure) ?static: ty? XFAIL*',
        ]
    )


NARROWED = """\
from type_assert import assert_types
from type_assert import error
from type_assert import expect
from typing_extensions import TypeIs


class A: ...


class B: ...


def is_b(value: object) -> TypeIs[B]:
    return isinstance(value, B)


VALUE: A = A()

"""


def test_ty_can_be_expected_to_infer_a_subtype_it_cannot_spell(project):
    source = (
        NARROWED
        + """\
assert_types(is_b(VALUE), expect(mypy=bool, ty=error('assert-type-unspellable-subtype')))
"""
    )
    result = project(source, checkers='mypy ty').runpytest('-v')
    result.assert_outcomes(passed=3, xfailed=1)
    result.stdout.fnmatch_lines(
        ['*-> error (assert-type-unspellable-subtype) ?static: ty? XFAIL*']
    )


class TestCheckerImports:
    """A checker can be given imports of its own, for names only it knows."""

    SOURCE = """\
from type_assert import assert_types
from type_assert import expect

assert_types(len([1]), expect(ty='Intersection[int, object]', others=int))
"""
    IMPORT = 'from ty_extensions import Intersection'

    def test_a_name_only_one_checker_knows_resolves_for_that_checker(self, project):
        pytester = project(self.SOURCE, checkers='mypy ty')
        result = pytester.runpytest('-v', '-o', f'type_assert_ty_imports={self.IMPORT}')
        result.assert_outcomes(passed=4)
        result.stdout.fnmatch_lines(['*-> Intersection?int, object? ?static: ty? PASSED*'])

    def test_without_the_import_the_name_does_not_resolve(self, project):
        result = project(self.SOURCE, checkers='ty').runpytest()
        result.assert_outcomes(passed=2, failed=1)
        result.stdout.fnmatch_lines(['*unresolved-reference*'])

    def test_another_checker_is_not_given_them(self, project):
        source = CLEAN.replace('int)', "'Sized')")
        pytester = project(source, checkers='mypy ty')
        result = pytester.runpytest('-o', 'type_assert_ty_imports=from typing import Sized')
        result.assert_outcomes(passed=4, skipped=1, failed=2)
        result.stdout.fnmatch_lines(
            ['*Name "Sized" is not defined*', '*does not match asserted type `Sized`*']
        )

    def test_the_imports_are_read_from_the_table(self, project, pytester):
        project(self.SOURCE, checkers='ty')
        pytester.makepyprojecttoml(f"[tool.type-assert]\nty-imports = ['{self.IMPORT}']\n")
        pytester.runpytest().assert_outcomes(passed=3)

    def test_an_error_is_still_reported_on_its_own_line(self, project):
        source = self.SOURCE.replace('Intersection[int, object]', 'Intersection[int, str]')
        pytester = project(source, checkers='ty')
        result = pytester.runpytest('-o', f'type_assert_ty_imports={self.IMPORT}')
        result.assert_outcomes(passed=2, failed=1)
        result.stdout.fnmatch_lines(['sample.py:4: *'])

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_every_checker_reads_its_imports(self, project, pytester, checker):
        write_pyrefly_config(pytester.path)
        project(CLEAN.replace('int)', "'Whole')"), checkers=checker)
        option = f'type_assert_{checker}_imports=from builtins import int as Whole'
        pytester.runpytest('-o', option).assert_outcomes(passed=4, skipped=1)
        pytester.runpytest().assert_outcomes(passed=3, skipped=1, failed=1)

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_an_import_the_checker_cannot_resolve_fails_the_setup(
        self, project, pytester, checker
    ):
        write_pyrefly_config(pytester.path)
        project(CLEAN, checkers=checker)
        result = pytester.runpytest('-o', f'type_assert_{checker}_imports=import no_such_module')
        result.assert_outcomes(passed=4, failed=1)
        result.stdout.fnmatch_lines(
            [
                f'{checker} reported 1 error(s) on its imports from {checker}-imports:',
                'import no_such_module: *',
            ]
        )

    @pytest.mark.parametrize('checker', ['mypy', 'pyrefly', 'pyright', 'ty'])
    def test_a_file_with_no_case_is_not_given_the_imports(self, project, pytester, checker):
        write_pyrefly_config(pytester.path)
        project(CLEAN.replace('int)', "'Whole')"), checkers=checker)
        helper = pytester.path / 'cases' / 'helper.py'
        helper.write_text('Whole = int\n', encoding='utf-8')
        option = f'type_assert_{checker}_imports=from .helper import Whole'
        result = pytester.runpytest('-o', option)
        # The helper's setup, then the case file's setup and two cases.
        result.assert_outcomes(passed=5, skipped=1)

    def test_a_bad_item_in_the_table_is_a_usage_error(self, project, pytester):
        project(CLEAN)
        pytester.makepyprojecttoml("[tool.type-assert]\nty-imports = ['x = 1']\n")
        result = pytester.runpytest()
        result.stderr.fnmatch_lines(['*ty-imports (type_assert_ty_imports) takes one import*'])
        assert result.ret == pytest.ExitCode.USAGE_ERROR

    @pytest.mark.parametrize('line', ['x = 1', 'import os; import sys', 'from', 'print(1)'])
    def test_anything_but_one_import_statement_is_a_usage_error(self, project, line):
        result = project(CLEAN).runpytest('-o', f'type_assert_ty_imports={line}')
        result.stderr.fnmatch_lines(
            ['*ty-imports (type_assert_ty_imports) takes one import statement per item, got *']
        )
        assert result.ret == pytest.ExitCode.USAGE_ERROR
