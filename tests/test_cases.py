"""How a case file is parsed, run, and reported on when it is malformed."""

from __future__ import annotations

from pathlib import Path

import pytest

from type_assert import CaseError
from type_assert import CaseSkipped
from type_assert import collect_case_file
from type_assert import collect_cases
from type_assert._cases import GUARD

IMPORT = 'from type_assert import assert_types\n'
SKIP_IMPORT = IMPORT + 'from type_assert import skip_runtime\n'


@pytest.fixture
def write(tmp_path):
    """Return a helper that writes a case file and parses it."""

    def _write(body, name='cases.py', *, prelude=IMPORT):
        path = tmp_path / name
        path.write_text(prelude + body, encoding='utf-8')
        return collect_case_file(path)

    return _write


def test_each_assertion_becomes_a_case(write):
    case_file = write('assert_types(len([1]), int)\nassert_types(str(1), str)\n')
    assert [case.id for case in case_file.cases] == ['len([1]) -> int', 'str(1) -> str']
    assert case_file.error is None


def test_a_case_records_its_expression_and_expected_type(write):
    case_file = write('assert_types(sorted({1}), list[int])\n')
    (case,) = case_file.cases
    assert case.expression == 'sorted({1})'
    assert case.expected == 'list[int]'


def test_formatting_is_normalised_in_the_id(write):
    case_file = write('assert_types( len( [ 1 ] ) ,   list [ int ] )\n')
    assert case_file.cases[0].id == 'len([1]) -> list[int]'


def test_a_case_knows_which_lines_it_occupies(write):
    case_file = write('X = 1\nassert_types(X, int)\n')
    assert case_file.cases[0].lines == frozenset({3})


def test_a_case_spanning_several_lines_claims_all_of_them(write):
    case_file = write('assert_types(\n    len([1]),\n    int,\n)\n')
    assert case_file.cases[0].lines == frozenset({2, 3, 4, 5})


def test_setup_lines_are_everything_that_is_not_a_case(write):
    case_file = write('X = 1\nassert_types(X, int)\nY = 2\n')
    assert case_file.setup_lines == frozenset({1, 2, 4})


def test_a_file_with_no_cases_is_all_setup(write):
    case_file = write('X = 1\n')
    assert case_file.cases == ()
    assert case_file.setup_lines == frozenset({1, 2})


def test_an_empty_file_parses(write):
    case_file = write('', prelude='')
    assert case_file.cases == ()
    assert case_file.error is None


def test_other_calls_are_setup_not_cases(write):
    case_file = write('print\nlen([1])\nassert_types(1, int)\n')
    assert len(case_file.cases) == 1


def test_the_file_name_is_available_for_test_ids(write):
    case_file = write('assert_types(1, int)\n', name='wrap.py')
    assert case_file.name == 'wrap.py'


def test_collect_cases_reads_a_directory_in_order(tmp_path):
    for name in ('b.py', 'a.py'):
        (tmp_path / name).write_text(IMPORT + 'assert_types(1, int)\n', encoding='utf-8')
    assert [case_file.name for case_file in collect_cases(tmp_path)] == ['a.py', 'b.py']


def test_collect_cases_on_an_empty_directory(tmp_path):
    assert collect_cases(tmp_path) == []


def test_collect_cases_descends_into_subdirectories(tmp_path):
    (tmp_path / 'core').mkdir()
    for name in ('z.py', 'core/a.py'):
        (tmp_path / name).write_text(IMPORT + 'assert_types(1, int)\n', encoding='utf-8')
    collected = [case_file.path.relative_to(tmp_path) for case_file in collect_cases(tmp_path)]
    assert collected == [Path('core/a.py'), Path('z.py')]


class TestRunning:
    """Executing a case against its file's setup."""

    def test_a_passing_case_runs(self, write):
        case_file = write('assert_types(len([1]), int)\n')
        case_file.run(case_file.cases[0])

    def test_a_failing_case_raises(self, write):
        case_file = write('assert_types(len([1]), str)\n')
        with pytest.raises(AssertionError, match='not assignable'):
            case_file.run(case_file.cases[0])

    def test_setup_is_available_to_the_case(self, write):
        case_file = write('def make():\n    return [1]\n\nassert_types(make(), list[int])\n')
        case_file.run(case_file.cases[0])

    def test_a_case_cannot_see_another_cases_state(self, write):
        body = 'V = []\nassert_types(V.append(1), None)\nassert_types(len(V), int)\n'
        case_file = write(body)
        case_file.run(case_file.cases[0])
        namespace = case_file.setup_namespace()
        case_file.run(case_file.cases[1])
        # The append in the first case must not be visible anywhere else.
        assert namespace['V'] == []

    def test_running_a_case_twice_starts_from_the_same_state(self, write):
        body = 'V = []\nassert_types(V.append(1), None)\n'
        case_file = write(body)
        case_file.run(case_file.cases[0])
        case_file.run(case_file.cases[0])

    def test_setup_namespace_carries_the_file_identity(self, write):
        case_file = write('assert_types(1, int)\n', name='named.py')
        namespace = case_file.setup_namespace()
        assert namespace['__name__'] == 'named'
        assert namespace['__file__'].endswith('named.py')

    def test_an_error_in_setup_propagates(self, write):
        case_file = write('raise RuntimeError("boom")\nassert_types(1, int)\n')
        with pytest.raises(RuntimeError, match='boom'):
            case_file.run(case_file.cases[0])


class TestMalformed:
    """A file the parser cannot make sense of reports rather than raises."""

    def test_a_nested_assertion_is_rejected(self, write):
        body = 'def helper():\n    assert_types(1, int)\n\nassert_types(2, int)\n'
        case_file = write(body)
        assert 'must be a statement at module level' in case_file.error
        assert 'line(s) 3' in case_file.error

    def test_an_assertion_inside_a_conditional_is_rejected(self, write):
        case_file = write('if True:\n    assert_types(1, int)\n')
        assert 'must be a statement at module level' in case_file.error

    def test_the_wrong_number_of_arguments_is_rejected(self, write):
        case_file = write('assert_types(1)\n')
        assert 'takes an expression and a type' in case_file.error

    def test_too_many_arguments_are_rejected(self, write):
        case_file = write('assert_types(1, int, str)\n')
        assert 'takes an expression and a type' in case_file.error

    def test_a_syntax_error_is_reported(self, write):
        case_file = write('def broken(\n')
        assert 'never closed' in case_file.error
        assert case_file.cases == ()

    def test_a_missing_file_is_reported(self, tmp_path):
        case_file = collect_case_file(tmp_path / 'absent.py')
        assert case_file.error is not None
        assert case_file.cases == ()

    def test_a_file_that_did_not_parse_has_no_setup_to_run(self, write):
        case_file = write('def broken(\n')
        with pytest.raises(CaseError, match='did not parse'):
            case_file.setup_namespace()


class TestQuotedTypes:
    """A quoted expected type reads like an unquoted one, and may exist only for a checker."""

    NEVER = (
        'from typing import TYPE_CHECKING\n\n'
        'if TYPE_CHECKING:\n'
        '    from typing import Never\n\n\n'
        'def empty() -> list[Never]:\n'
        '    return []\n\n\n'
        "assert_types(empty(), 'list[Never]')\n"
    )

    def test_the_id_drops_the_quotes(self, write):
        case_file = write("assert_types(len([1]), 'int')\n")
        assert case_file.cases[0].id == 'len([1]) -> int'
        assert case_file.cases[0].quoted

    def test_an_unquoted_type_is_not_marked_quoted(self, write):
        case_file = write('assert_types(len([1]), int)\n')
        assert not case_file.cases[0].quoted

    def test_the_spelling_inside_the_quotes_is_normalised(self, write):
        case_file = write("assert_types(len([1]), 'list[ int ]')\n")
        assert case_file.cases[0].expected == 'list[int]'

    def test_a_type_that_exists_at_runtime_is_checked(self, write):
        case_file = write("assert_types(len([1]), 'str')\n")
        with pytest.raises(AssertionError, match='not assignable'):
            case_file.run(case_file.cases[0])

    def test_a_type_that_cannot_be_built_skips_the_runtime_half(self, write):
        case_file = write(self.NEVER)
        with pytest.raises(CaseSkipped, match=r"'list\[Never\]' cannot be built at runtime"):
            case_file.run(case_file.cases[0])

    def test_the_skip_names_the_error(self, write):
        case_file = write(self.NEVER)
        with pytest.raises(CaseSkipped, match='NameError'):
            case_file.run(case_file.cases[0])

    def test_a_quoted_type_that_is_not_an_expression_is_malformed(self, write):
        case_file = write("assert_types(len([1]), 'not a type')\n")
        assert case_file.error is not None
        assert 'not a type expression' in case_file.error


class TestSkipBlock:
    """A `with skip_runtime(...):` block skips the runtime half of the cases inside it."""

    def test_a_case_in_the_block_is_skipped(self, write):
        body = "with skip_runtime(reason='a reason'):\n    assert_types(len([1]), int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        with pytest.raises(CaseSkipped, match='a reason'):
            case_file.run(case_file.cases[0])

    def test_every_case_in_the_block_is_skipped(self, write):
        body = (
            "with skip_runtime(reason='a reason'):\n"
            '    assert_types(len([1]), int)\n'
            '    assert_types(str(1), str)\n'
        )
        case_file = write(body, prelude=SKIP_IMPORT)
        assert len(case_file.cases) == 2
        for case in case_file.cases:
            with pytest.raises(CaseSkipped):
                case_file.run(case)

    def test_a_case_outside_the_block_still_runs(self, write):
        body = (
            "with skip_runtime(reason='a reason'):\n"
            '    assert_types(len([1]), int)\n'
            'assert_types(str(1), str)\n'
        )
        case_file = write(body, prelude=SKIP_IMPORT)
        case_file.run(case_file.cases[1])

    def test_a_false_condition_runs_the_case(self, write):
        body = "with skip_runtime(False, reason='a reason'):\n    assert_types(len([1]), int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        case_file.run(case_file.cases[0])

    def test_the_condition_sees_the_setup(self, write):
        body = (
            'FLAG = True\n'
            "with skip_runtime(FLAG, reason='a reason'):\n"
            '    assert_types(len([1]), int)\n'
        )
        case_file = write(body, prelude=SKIP_IMPORT)
        with pytest.raises(CaseSkipped, match='a reason'):
            case_file.run(case_file.cases[0])

    def test_a_block_holding_anything_else_is_malformed(self, write):
        body = "with skip_runtime(reason='a reason'):\n    x = 1\n    assert_types(x, int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        assert case_file.error is not None
        assert 'holds only' in case_file.error

    def test_a_block_binding_a_name_is_malformed(self, write):
        body = "with skip_runtime(reason='a reason') as s:\n    assert_types(len([1]), int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        assert case_file.error is not None

    def test_a_case_in_another_block_is_still_rejected(self, write):
        body = 'if True:\n    assert_types(len([1]), int)\n'
        case_file = write(body, prelude=SKIP_IMPORT)
        assert case_file.error is not None
        assert 'module level' in case_file.error

    def test_the_guard_goes_after_the_indentation(self, write):
        body = "with skip_runtime(reason='a reason'):\n    assert_types(len([1]), int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        assert f'    {GUARD}assert_types(len([1]), int)' in case_file.checked_source

    def test_running_the_file_runs_the_block(self, write):
        body = "with skip_runtime(reason='a reason'):\n    assert_types(len([1]), int)\n"
        case_file = write(body, prelude=SKIP_IMPORT)
        exec(compile(case_file.path.read_text(), str(case_file.path), 'exec'), {})  # noqa: S102


class TestCheckedSource:
    """The text a checker reads: every case guarded, nothing else touched."""

    def test_every_case_is_guarded(self, write):
        case_file = write('assert_types(len([1]), int)\nassert_types(str(1), str)\n')
        assert case_file.checked_source == (
            f'{IMPORT}{GUARD}assert_types(len([1]), int)\n{GUARD}assert_types(str(1), str)\n'
        )

    def test_setup_lines_are_untouched(self, write):
        body = 'x = [1]\n\n\ndef f() -> int:\n    return 1\n\n\nassert_types(f(), int)\n'
        case_file = write(body)
        assert case_file.checked_source == IMPORT + body.replace(
            'assert_types', f'{GUARD}assert_types'
        )

    def test_the_line_count_is_preserved(self, write):
        body = 'assert_types(\n    len([1]),\n    int,\n)\nassert_types(str(1), str)\n'
        case_file = write(body)
        assert case_file.checked_source is not None
        assert case_file.checked_source.count('\n') == (IMPORT + body).count('\n')

    def test_a_case_spanning_several_lines_is_guarded_on_its_first(self, write):
        case_file = write('assert_types(\n    len([1]),\n    int,\n)\n')
        assert (
            case_file.checked_source
            == f'{IMPORT}{GUARD}assert_types(\n    len([1]),\n    int,\n)\n'
        )

    def test_the_guard_shares_the_module_scope(self, write):
        # A guard that opened a new scope would lose narrowing done in the setup.
        assert GUARD.startswith('if ')

    def test_a_file_that_did_not_parse_has_none(self, write):
        assert write('assert_types(len([1]) int)\n').checked_source is None


class TestNeverCases:
    """A case expecting `Never` runs its expression and asserts it does not return."""

    RAISES = (
        'from typing import Never\n'
        'from typing import NoReturn\n\n'
        'def boom() -> NoReturn:\n'
        "    raise RuntimeError('nope')\n\n"
        'def fine() -> int:\n'
        '    return 1\n\n'
    )

    def case(self, write, body, name='cases.py'):
        """Parse a file whose setup defines a raising and a returning function."""
        return write(body, name=name, prelude=SKIP_IMPORT + self.RAISES)

    def test_an_expression_that_raises_passes(self, write):
        case_file = self.case(write, 'assert_types(boom(), Never)\n')
        (case,) = case_file.cases
        case_file.run(case)

    def test_an_expression_that_returns_fails(self, write):
        case_file = self.case(write, 'assert_types(fine(), Never)\n')
        (case,) = case_file.cases
        with pytest.raises(AssertionError, match='never to return'):
            case_file.run(case)

    def test_the_failure_names_what_it_returned(self, write):
        case_file = self.case(write, 'assert_types(fine(), Never)\n')
        (case,) = case_file.cases
        with pytest.raises(AssertionError, match='int 1'):
            case_file.run(case)

    def test_no_return_is_read_the_same_way(self, write):
        case_file = self.case(write, 'assert_types(boom(), NoReturn)\n')
        (case,) = case_file.cases
        case_file.run(case)

    def test_a_skip_still_applies(self, write):
        body = "with skip_runtime(reason='not here'):\n    assert_types(boom(), Never)\n"
        case_file = self.case(write, body)
        (case,) = case_file.cases
        with pytest.raises(CaseSkipped):
            case_file.run(case)

    def test_an_ordinary_case_still_runs_the_assertion(self, write):
        case_file = self.case(write, 'assert_types(fine(), str)\n')
        (case,) = case_file.cases
        with pytest.raises(AssertionError):
            case_file.run(case)

    def test_a_case_in_the_same_file_is_unaffected(self, write):
        body = 'assert_types(boom(), Never)\nassert_types(fine(), int)\n'
        case_file = self.case(write, body)
        for case in case_file.cases:
            case_file.run(case)

    def test_every_case_carries_its_expression(self, write):
        case_file = self.case(write, 'assert_types(fine(), int)\n')
        (case,) = case_file.cases
        assert case.expression_code is not None


EXPECT_IMPORT = IMPORT + 'from type_assert import expect\nfrom type_assert import error\n'


class TestPerCheckerExpectations:
    """A case can say what each checker infers where the checkers disagree."""

    def test_a_case_records_what_each_checker_infers(self, write):
        body = "assert_types(max(1, 2), expect(mypy=int, ty='Literal[1, 2]', others=bool))\n"
        (case,) = write(body, prelude=EXPECT_IMPORT).cases
        assert case.id == 'max(1, 2) -> mypy: int, ty: Literal[1, 2], others: bool'
        assert case.claim('mypy') == 'max(1, 2) -> int'
        assert case.claim('ty') == 'max(1, 2) -> Literal[1, 2]'
        assert case.claim('pyright') == 'max(1, 2) -> bool'

    def test_a_checker_the_case_leaves_out_has_no_claim(self, write):
        body = "assert_types(max(1, 2), expect(mypy=int, ty='Literal[1, 2]'))\n"
        (case,) = write(body, prelude=EXPECT_IMPORT).cases
        assert case.claim_for('pyright') is None
        assert case.claim('pyright') == 'max(1, 2) -> unstated'

    def test_a_case_records_which_checker_fails_it(self, write):
        stated = "expect(ty=error('some-rule'), mypy=error(), others=int)"
        body = f'assert_types(len([1]), {stated})\n'
        (case,) = write(body, prelude=EXPECT_IMPORT).cases
        assert case.claim('ty') == 'len([1]) -> error (some-rule)'
        assert case.claim('mypy') == 'len([1]) -> error'
        assert case.claim_for('ty').code == 'some-rule'
        assert case.claim_for('mypy').error

    def test_an_expected_failure_records_its_reason(self, write):
        body = "assert_types(len([1]), expect(mypy=int, ty=error('a-rule', reason='why')))\n"
        (case,) = write(body, prelude=EXPECT_IMPORT).cases
        assert case.claim_for('ty').code == 'a-rule'
        assert case.claim_for('ty').reason == 'why'
        (case,) = write(
            "assert_types(len([1]), expect(mypy=int, ty=error(reason='why')))\n",
            'b.py',
            prelude=EXPECT_IMPORT,
        ).cases
        assert case.claim_for('ty').code is None
        assert case.claim_for('ty').reason == 'why'

    @pytest.mark.parametrize(
        'stated',
        [
            'expect(mypy=error(), ty=error())',
            "expect(mypy=error('a'), ty=error('a'))",
            "expect(mypy=error(reason='a'), others=error(reason='b'))",
            "expect(mypy=int, ty=error('a'), pyrefly=error('a'))",
        ],
    )
    def test_checkers_may_be_expected_to_report_the_same_error(self, write, stated):
        case_file = write(f'assert_types(len([1]), {stated})\n', prelude=EXPECT_IMPORT)
        assert case_file.error is None

    @pytest.mark.parametrize(
        'second',
        [
            "error('a')",
            "'expect(mypy=int, ty=str)'",
            'expect(mypy=expect(ty=int), ty=str)',
            "expect(mypy=int, ty='error()')",
        ],
    )
    def test_an_expectation_in_the_wrong_place_is_reported(self, write, second):
        case_file = write(f'assert_types(len([1]), {second})\n', prelude=EXPECT_IMPORT)
        assert case_file.error is not None
        assert 'is not a type' in case_file.error
        assert 'cases.py:4' in case_file.error

    def test_an_error_code_can_be_given_by_name(self, write):
        body = "assert_types(len([1]), expect(mypy=int, ty=error(code='a-rule')))\n"
        (case,) = write(body, prelude=EXPECT_IMPORT).cases
        assert case.claim('ty') == 'len([1]) -> error (a-rule)'

    def test_each_checker_reads_the_type_it_is_held_to(self, write):
        body = "assert_types(max(1, 2), expect(ty='Literal[1, 2]', mypy=error(), others=int))\n"
        case_file = write(body, prelude=EXPECT_IMPORT)
        assert f'{GUARD}assert_types(max(1, 2), int)\n' in case_file.source_for('pyright')
        assert f"{GUARD}assert_types(max(1, 2), 'Literal[1, 2]')\n" in case_file.source_for('ty')
        assert case_file.per_checker

    def test_a_checker_expected_to_report_an_error_reads_only_the_expression(self, write):
        body = "assert_types(max(1, 2), expect(ty=error('some-rule'), mypy=error(), others=int))\n"
        case_file = write(body, prelude=EXPECT_IMPORT)
        assert f'{GUARD}(max(1, 2))\n' in case_file.source_for('ty')
        assert f'{GUARD}(max(1, 2))\n' in case_file.source_for('mypy')
        case_file.run(case_file.cases[0])

    def test_an_expression_read_alone_keeps_every_line_number(self, write):
        body = (
            'assert_types(\n'
            "    'é' + str(1),  # a comment\n"
            '    expect(\n'
            '        mypy=str,\n'
            '        ty=error(),\n'
            '    ),\n'
            ')\n'
            'assert_types(len([1]), int)\n'
        )
        case_file = write(body, prelude=EXPECT_IMPORT)
        seen = case_file.source_for('ty').splitlines()
        assert len(seen) == len(case_file.path.read_text(encoding='utf-8').splitlines())
        assert seen[3:5] == [f'{GUARD}(', "'é' + str(1))"]
        assert seen[-1] == f'{GUARD}assert_types(len([1]), int)'
        compile(case_file.source_for('ty'), 'cases.py', 'exec')

    @pytest.mark.parametrize(
        ('checker', 'code'),
        [
            ('mypy', 'assert-type'),
            ('pyrefly', 'assert-type'),
            ('pyright', 'reportAssertTypeFailure'),
            ('ty', 'type-assertion-failure'),
            ('ty', 'assert-type-unspellable-subtype'),
        ],
    )
    def test_a_checker_expected_to_infer_another_type_reads_that_type(self, write, checker, code):
        other = 'ty' if checker == 'mypy' else 'mypy'
        body = f'assert_types(max(1, 2), expect({other}=int, {checker}=error({code!r})))\n'
        case_file = write(body, prelude=EXPECT_IMPORT)
        assert f'{GUARD}assert_types(max(1, 2), int)\n' in case_file.source_for(checker)

    def test_another_checkers_mismatch_code_is_an_error_about_the_expression(self, write):
        body = "assert_types(max(1, 2), expect(mypy=int, ty=error('reportAssertTypeFailure')))\n"
        case_file = write(body, prelude=EXPECT_IMPORT)
        assert f'{GUARD}(max(1, 2))\n' in case_file.source_for('ty')

    @pytest.mark.parametrize(
        'stated',
        [
            "expect(mypy=error('assert-type'))",
            "expect(ty=error(), others=error('assert-type'))",
            "expect(mypy=error(), others=error('assert-type-unspellable-subtype'))",
        ],
    )
    def test_inferring_another_type_needs_a_type_stated(self, write, stated):
        case_file = write(f'assert_types(max(1, 2), {stated})\n', prelude=EXPECT_IMPORT)
        assert case_file.error is not None
        assert 'states no type' in case_file.error

    @pytest.mark.parametrize('ending', ['\n', ''])
    def test_imports_for_a_checker_follow_the_last_line(self, write, ending):
        case_file = write('assert_types(len([1]), int)' + ending)
        plain = case_file.source_for('ty')
        seen = case_file.source_for('ty', ['import a', 'from b import c'])
        assert seen == plain.removesuffix('\n') + '\nimport a\nfrom b import c\n'

    def test_a_file_without_such_a_case_reads_the_same_for_every_checker(self, write):
        case_file = write('assert_types(len([1]), int)\n')
        assert not case_file.per_checker
        assert case_file.source_for('ty') == case_file.checked_source

    def test_a_case_over_several_lines_keeps_every_line_number(self, write):
        body = (
            'assert_types(\n'
            "    'é' + str(1),\n"
            '    expect(\n'
            '        mypy=str,\n'
            "        ty='Literal[1]',\n"
            '    ),\n'
            ')\n'
            'assert_types(len([1]), int)\n'
        )
        case_file = write(body, prelude=EXPECT_IMPORT)
        source = case_file.path.read_text(encoding='utf-8').splitlines()
        for checker, expected in (('ty', "'Literal[1]'"), ('mypy', 'str')):
            seen = case_file.source_for(checker).splitlines()
            assert len(seen) == len(source)
            assert seen[-1] == f'{GUARD}assert_types(len([1]), int)'
            assert seen[5] == f'    {expected}'
            assert seen[4] == "    'é' + str(1),"

    def test_the_value_is_checked_against_every_stated_type(self, write):
        prelude = EXPECT_IMPORT + 'from typing import Literal\n'
        good = write('assert_types(len([1]), expect(mypy=int, ty=Literal[1]))\n', prelude=prelude)
        good.run(good.cases[0])
        bad = write(
            'assert_types(len([1]), expect(mypy=int, ty=Literal[2]))\n', 'b.py', prelude=prelude
        )
        with pytest.raises(AssertionError, match=r'type stated for ty: Literal\[2\]'):
            bad.run(bad.cases[0])

    def test_a_type_stated_for_several_checkers_is_named_for_each(self, write):
        body = 'assert_types(len([1]), expect(mypy=str, ty=str, pyright=int))\n'
        case_file = write(body, prelude=EXPECT_IMPORT)
        with pytest.raises(AssertionError, match='type stated for mypy, ty: str'):
            case_file.run(case_file.cases[0])

    def test_an_expected_failure_states_nothing_about_the_value(self, write):
        body = 'assert_types(len([1]), expect(mypy=int, ty=error()))\n'
        case_file = write(body, prelude=EXPECT_IMPORT)
        case_file.run(case_file.cases[0])

    def test_a_quoted_type_that_cannot_be_built_is_left_to_its_checker(self, write):
        body = "assert_types(len([1]), expect(mypy=int, ty='Missing[int]'))\n"
        case_file = write(body, prelude=EXPECT_IMPORT)
        case_file.run(case_file.cases[0])
        assert "assert_types(len([1]), 'Missing[int]')" in case_file.source_for('ty')

    def test_a_case_with_no_type_the_runtime_can_build_is_skipped(self, write):
        body = "assert_types(len([1]), expect(mypy='Missing', ty=error()))\n"
        case_file = write(body, prelude=EXPECT_IMPORT)
        with pytest.raises(CaseSkipped, match='none of the expected types'):
            case_file.run(case_file.cases[0])

    def test_an_unquoted_type_that_cannot_be_built_is_an_error(self, write):
        body = 'assert_types(len([1]), expect(mypy=int, ty=Missing))\n'
        case_file = write(body, prelude=EXPECT_IMPORT)
        with pytest.raises(NameError):
            case_file.run(case_file.cases[0])

    def test_a_case_can_state_that_the_expression_never_returns(self, write):
        prelude = EXPECT_IMPORT + 'from typing import Never, NoReturn\n'
        body = 'assert_types(int("x"), expect(mypy=Never, ty=NoReturn))\n'
        case_file = write(body, prelude=prelude)
        case_file.run(case_file.cases[0])
        returns = write(
            'assert_types(int("1"), expect(mypy=Never, ty=NoReturn))\n', 'b.py', prelude=prelude
        )
        with pytest.raises(AssertionError, match='expected never to return'):
            returns.run(returns.cases[0])
        mixed = write(
            'assert_types(int("x"), expect(mypy=Never, ty=int))\n', 'c.py', prelude=prelude
        )
        with pytest.raises(ValueError, match='invalid literal'):
            mixed.run(mixed.cases[0])

    def test_a_skip_block_skips_such_a_case(self, write):
        body = (
            "with skip_runtime(reason='not here'):\n"
            '    assert_types(len([1]), expect(mypy=int, ty=str))\n'
        )
        prelude = EXPECT_IMPORT + 'from type_assert import skip_runtime\n'
        case_file = write(body, prelude=prelude)
        with pytest.raises(CaseSkipped, match='not here'):
            case_file.run(case_file.cases[0])

    @pytest.mark.parametrize(
        ('second', 'message'),
        [
            ('expect()', 'takes each checker by name'),
            ('expect(others=int)', 'takes each checker by name'),
            ("expect(int, ty='str')", 'takes each checker by name'),
            ("expect(**{'ty': 'str'})", 'takes each checker by name'),
            ("expect(mypy=int, flake8='str')", 'unknown checker'),
            ("expect(ty='int', others=int)", 'only where it differs'),
            ("expect(mypy=int, ty='int')", 'only where it differs'),
            ("expect(mypy=int, ty=error('a', 'b'))", 'takes an error code and a `reason`'),
            ("expect(mypy=int, ty=error('a', code='b'))", 'takes an error code and a `reason`'),
            ('expect(mypy=int, ty=error(code=code))', 'takes an error code and a `reason`'),
            ('expect(mypy=int, ty=error(1))', 'takes an error code and a `reason`'),
            ("expect(mypy=int, ty=error(rule='a'))", 'takes an error code and a `reason`'),
            (
                "expect(mypy=int, ty=error('a', reason=1))",
                'takes an error code and a `reason`',
            ),
            ("expect(mypy=int, ty=error(**{'code': 'a'}))", 'takes an error code and a `reason`'),
        ],
    )
    def test_a_malformed_expectation_is_reported(self, write, second, message):
        case_file = write(f'assert_types(len([1]), {second})\n', prelude=EXPECT_IMPORT)
        assert case_file.error is not None
        assert message in case_file.error
        assert 'cases.py:4' in case_file.error


def test_a_file_that_did_not_parse_has_no_text_for_a_checker(write):
    case_file = write('assert_types(len([1]))\n')
    assert case_file.error is not None
    assert case_file.source_for('mypy') is None
