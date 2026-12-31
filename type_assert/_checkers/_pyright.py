"""The pyright backend."""

from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping
    from collections.abc import Sequence

from ._base import Checker
from ._base import CheckerError
from ._base import Diagnostic


def _extract_report(stdout: str) -> dict | None:
    """Return the JSON report from pyright's output, or `None` if there is none.

    The `pyright` distribution downloads its own copy of node on first use and
    announces it on stdout, so the report is not always the whole of it.
    """
    for start, line in enumerate(stdout.splitlines(keepends=True)):
        if line.startswith('{'):
            offset = sum(len(previous) for previous in stdout.splitlines(keepends=True)[:start])
            try:
                return json.loads(stdout[offset:])
            except json.JSONDecodeError:
                continue
    return None


class PyrightChecker(Checker):
    """Runs pyright and reads its JSON output."""

    name = 'pyright'
    distribution = 'pyright'

    def run(
        self,
        package: str,
        *,
        root: Path,
        cache_dir: Path | None,
        extra_args: Sequence[str] = (),
        sources: Mapping[Path, str] | None = None,
    ) -> dict[Path, list[Diagnostic]]:
        """Type-check `package` from `root` and return pyright's errors keyed by file.

        pyright discovers the project's own configuration from `root`, so nothing
        has to be restated here. Anything it cannot express goes in `extra_args`.
        pyright has no way to check one text in place of another, so given `sources`
        it checks a copy of the package made outside the project, with those files
        replaced, and reports on the originals. Imports relative to the package
        resolve inside the copy; absolute ones resolve from `root` as before.
        """
        del cache_dir  # pyright keeps no cache of its own to point elsewhere.
        # pyright reports only on the files it is given, so unlike mypy it needs no
        # equivalent of `--follow-imports=silent` to stay quiet about the host project.
        target = Path(root) / Path(*package.split('.'))
        if not sources:
            return self._run(target, root=root, extra_args=extra_args, checked=target)
        with tempfile.TemporaryDirectory(prefix='type_assert-pyright-') as directory:
            mirror = Path(directory) / target.name
            shutil.copytree(target, mirror, ignore=shutil.ignore_patterns('__pycache__'))
            for path, text in sources.items():
                (mirror / path.relative_to(target)).write_text(text, encoding='utf-8')
            return self._run(target, root=root, extra_args=extra_args, checked=mirror)

    def _run(
        self, target: Path, *, root: Path, extra_args: Sequence[str], checked: Path
    ) -> dict[Path, list[Diagnostic]]:
        """Run pyright on `checked` and report its errors as errors in `target`."""
        args = [
            sys.executable,
            '-m',
            'pyright',
            '--pythonpath',
            sys.executable,
            *extra_args,
            # Last, because the output is parsed and has to stay parsable.
            '--outputjson',
            str(checked),
        ]

        try:
            process = subprocess.run(args, capture_output=True, cwd=root, text=True, check=False)
        except OSError as error:  # pragma: no cover - defensive
            msg = f'Could not run pyright: {error}'
            raise CheckerError(msg) from error

        report = _extract_report(process.stdout)
        if report is None:
            hint = ''
            if 'No module named pyright' in process.stderr:
                hint = '\n\nInstall it with: pip install type-assert[pyright]'
            msg = (
                f'pyright failed to run:\n{" ".join(args)}\n\n'
                f'{process.stderr}{process.stdout}{hint}'
            )
            raise CheckerError(msg)

        diagnostics: dict[Path, list[Diagnostic]] = {}
        for entry in report.get('generalDiagnostics', []):
            if entry.get('severity') != 'error':
                continue
            path = target / Path(entry['file']).resolve().relative_to(checked.resolve())
            path = path.resolve()
            # pyright counts lines from zero; everything else here counts from one.
            line = entry['range']['start']['line'] + 1
            diagnostics.setdefault(path, []).append(
                Diagnostic(
                    path=path,
                    line=line,
                    message=entry['message'].replace('\n', ' '),
                    code=entry.get('rule'),
                )
            )
        return diagnostics
