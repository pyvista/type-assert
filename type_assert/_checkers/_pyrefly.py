"""The pyrefly backend."""

from __future__ import annotations

from pathlib import Path
import re
import subprocess
import sys
import tomllib
from typing import TYPE_CHECKING

from ._base import Checker
from ._base import CheckerError
from ._base import Diagnostic
from ._base import mirrored

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

# `ERROR path:line:col-col: message`, the shape of `--output-format min-text`. A span over
# several lines ends `-line:col`.
_DIAGNOSTIC = re.compile(r'^ERROR (?P<path>.+?):(?P<line>\d+):\d+(?:-(?:\d+:)?\d+)?: (?P<msg>.*)$')

# The error kind pyrefly ends a message with.
_CODE = re.compile(r'\[(?P<code>[\w-]+)\]$')

# pyrefly says this, then checks nothing at all and reports success.
_NO_CONFIG = 'No `pyrefly.toml` found'


class PyreflyChecker(Checker):
    """Runs pyrefly and reads its one-line-per-error output."""

    name = 'pyrefly'
    distribution = 'pyrefly'
    mismatch_codes = ('assert-type',)
    checks_unreachable = True

    def run(
        self,
        package: str,
        *,
        root: Path,
        cache_dir: Path | None,
        extra_args: Sequence[str] = (),
        sources: Mapping[Path, str] | None = None,
    ) -> dict[Path, list[Diagnostic]]:
        """Type-check `package` from `root` and return pyrefly's errors keyed by file.

        pyrefly discovers the project's own configuration from `root`, and unlike
        the others it will not check anything without one -- see below. pyrefly
        has no way to check one text in place of another, so given `sources` it
        checks a copy of the package made outside the project, with those files
        replaced, under the project's configuration, and reports on the originals.
        """
        del cache_dir  # pyrefly keeps no cache of its own to point elsewhere.
        target = Path(root) / Path(*package.split('.'))
        if not sources:
            return self._run(target, root=root, extra_args=extra_args, checked=target)
        with mirrored(target, sources, name=self.name) as mirror:
            return self._run(target, root=root, extra_args=extra_args, checked=mirror)

    def _run(
        self, target: Path, *, root: Path, extra_args: Sequence[str], checked: Path
    ) -> dict[Path, list[Diagnostic]]:
        """Run pyrefly on `checked` and report its errors as errors in `target`."""
        # pyrefly reports success for a path that does not exist, where mypy and
        # pyright both refuse. Refuse here too: passing for nothing is the one
        # outcome a checker must never produce.
        if not target.exists():
            msg = f'pyrefly was asked to check {target}, which does not exist.'
            raise CheckerError(msg)
        args = [
            sys.executable,
            '-m',
            'pyrefly',
            'check',
            '--python-interpreter-path',
            sys.executable,
            *extra_args,
            *([] if checked == target else _mirror_args(root, extra_args, checked)),
            # Last, because the output is parsed and has to stay parsable.
            '--output-format',
            'min-text',
            # A copy lies outside the project, where pyrefly matches files but not a directory.
            str(target) if checked == target else str(checked / '**' / '*.py'),
        ]

        try:
            process = subprocess.run(args, capture_output=True, cwd=root, text=True, check=False)
        except OSError as error:  # pragma: no cover - defensive
            msg = f'Could not run pyrefly: {error}'
            raise CheckerError(msg) from error

        output = process.stdout + process.stderr
        if 'No module named pyrefly' in process.stderr:
            msg = (
                f'pyrefly failed to run:\n{" ".join(args)}\n\n{output}\n\n'
                f'Install it with: pip install type-assert[pyrefly]'
            )
            raise CheckerError(msg)

        # Without a config pyrefly ignores the paths it is given and reports success,
        # which would silently pass every case. Refuse rather than pass for nothing.
        if _NO_CONFIG in output:
            msg = (
                'pyrefly found no configuration and so checked nothing, which would '
                'pass every case without looking at it. Give the project a '
                '`pyrefly.toml`, or a `[tool.pyrefly]` table in `pyproject.toml`, '
                f'naming the cases directory in `project-includes`.\n\n{output}'
            )
            raise CheckerError(msg)

        diagnostics: dict[Path, list[Diagnostic]] = {}
        for line in output.splitlines():
            match = _DIAGNOSTIC.match(line.strip())
            if match is None:
                continue
            path = (Path(root) / match['path']).resolve()
            if checked != target:
                path = (target / path.relative_to(checked.resolve())).resolve()
            code = _CODE.search(match['msg'])
            diagnostics.setdefault(path, []).append(
                Diagnostic(
                    path=path,
                    line=int(match['line']),
                    message=match['msg'],
                    code=None if code is None else code['code'],
                )
            )
        return diagnostics


def _mirror_args(root: Path, extra_args: Sequence[str], mirror: Path) -> list[str]:
    """Return the arguments that make a copy outside the project check as the project does."""
    # Imports relative to the package resolve inside the copy.
    args = ['--search-path', str(mirror.parent)]
    if any(arg.split('=', 1)[0] in {'--config', '-c'} for arg in extra_args):
        return args
    # pyrefly looks for its configuration upward from the file, which the copy has left.
    for directory in (root, *root.parents):
        if (directory / 'pyrefly.toml').is_file():
            return [*args, '--config', str(directory / 'pyrefly.toml')]
        pyproject = directory / 'pyproject.toml'
        if pyproject.is_file():
            with pyproject.open('rb') as file:
                if 'pyrefly' in tomllib.load(file).get('tool', {}):
                    return [*args, '--config', str(pyproject)]
    return args
