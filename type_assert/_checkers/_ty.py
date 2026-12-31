"""The ty backend."""

from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

from ._base import Checker
from ._base import CheckerError
from ._base import Diagnostic

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

# `path:line:col: severity[rule] message`, the shape of `--output-format concise`.
_DIAGNOSTIC = re.compile(
    r'^(?P<path>.+?):(?P<line>\d+):\d+: (?P<severity>\w+)\[(?P<rule>[\w-]+)\] (?P<msg>.*)$'
)

# ty says this, then reports success, when its configuration leaves out every file it was given.
_NO_FILES = 'No python files found'


class TyChecker(Checker):
    """Runs ty and reads its one-line-per-diagnostic output."""

    name = 'ty'
    distribution = 'ty'

    def run(
        self,
        package: str,
        *,
        root: Path,
        cache_dir: Path | None,
        extra_args: Sequence[str] = (),
        sources: Mapping[Path, str] | None = None,
    ) -> dict[Path, list[Diagnostic]]:
        """Type-check `package` from `root` and return ty's errors keyed by file.

        ty discovers the project's own configuration from `root`, so nothing has
        to be restated here. Anything it cannot express goes in `extra_args`. ty
        has no way to check one text in place of another, so given `sources` it
        checks a copy of the package made outside the project, with those files
        replaced, and reports on the originals. Imports relative to the package
        resolve inside the copy, which is put on `PYTHONPATH` for that; absolute
        ones resolve from `root` as before.
        """
        del cache_dir  # ty keeps no cache on disk to point elsewhere.
        target = Path(root) / Path(*package.split('.'))
        if not sources:
            return self._run(target, root=root, extra_args=extra_args, checked=target)
        with tempfile.TemporaryDirectory(prefix='type_assert-ty-') as directory:
            # Resolved, because ty names a module by its real path.
            mirror = Path(directory).resolve() / target.name
            shutil.copytree(target, mirror, ignore=shutil.ignore_patterns('__pycache__'))
            for path, text in sources.items():
                (mirror / path.relative_to(target)).write_text(text, encoding='utf-8')
            return self._run(target, root=root, extra_args=extra_args, checked=mirror)

    def _run(
        self, target: Path, *, root: Path, extra_args: Sequence[str], checked: Path
    ) -> dict[Path, list[Diagnostic]]:
        """Run ty on `checked` and report its errors as errors in `target`."""
        args = [
            sys.executable,
            '-m',
            'ty',
            'check',
            '--python',
            sys.executable,
            *extra_args,
            # The output is parsed, so its shape is fixed here; ty refuses a repeated flag.
            '--output-format',
            'concise',
            '--color',
            'never',
            '--no-progress',
            str(checked),
        ]

        env = dict(os.environ)
        if checked != target:
            paths = [str(checked.parent), env.get('PYTHONPATH', '')]
            env['PYTHONPATH'] = os.pathsep.join(path for path in paths if path)
        try:
            process = subprocess.run(
                args, capture_output=True, cwd=root, env=env, text=True, check=False
            )
        except OSError as error:  # pragma: no cover - defensive
            msg = f'Could not run ty: {error}'
            raise CheckerError(msg) from error

        # ty exits 1 when it reports diagnostics and 2 when it could not run.
        if process.returncode > 1 or 'No module named ty' in process.stderr:
            hint = ''
            if 'No module named ty' in process.stderr:
                hint = '\n\nInstall it with: pip install type-assert[ty]'
            msg = f'ty failed to run:\n{" ".join(args)}\n\n{process.stderr}{process.stdout}{hint}'
            raise CheckerError(msg)

        # Refuse rather than pass for nothing.
        if _NO_FILES in process.stderr + process.stdout:
            msg = (
                f'ty found no files to check in {checked} and so checked nothing, which '
                'would pass every case without looking at it. A `src.include` setting in '
                'the ty configuration leaves out every file it does not name, the cases '
                'included: name the files to check on the ty command line instead.\n\n'
                f'{process.stderr}{process.stdout}'
            )
            raise CheckerError(msg)

        matches = [_DIAGNOSTIC.match(line) for line in process.stdout.splitlines()]
        # Exit code 1 means diagnostics; none to read means the output was not understood.
        if process.returncode == 1 and not any(matches):
            msg = (
                'ty reported diagnostics but none could be read from its output:\n'
                f'{" ".join(args)}\n\n{process.stderr}{process.stdout}'
            )
            raise CheckerError(msg)

        diagnostics: dict[Path, list[Diagnostic]] = {}
        for match in matches:
            if match is None or match['severity'] != 'error':
                continue
            reported = (Path(root) / match['path']).resolve()
            path = (target / reported.relative_to(checked.resolve())).resolve()
            message = f'{match["msg"]}  [{match["rule"]}]'
            diagnostics.setdefault(path, []).append(
                Diagnostic(path=path, line=int(match['line']), message=message, code=match['rule'])
            )
        return diagnostics
