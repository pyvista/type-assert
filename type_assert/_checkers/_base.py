"""What every type checker backend has to provide."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import shutil
import tempfile
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterator
    from collections.abc import Mapping
    from collections.abc import Sequence


class CheckerError(Exception):
    """Raised when a checker could not run, as opposed to reporting diagnostics."""


@dataclass(frozen=True)
class Diagnostic:
    """One error a checker reported, at one line of one file."""

    path: Path
    line: int
    message: str
    #: The checker's own name for the kind of error, when it gives one.
    code: str | None = None


@contextmanager
def mirrored(target: Path, sources: Mapping[Path, str], *, name: str) -> Iterator[Path]:
    """Yield a copy of `target` made outside the project, with `sources` in place of its files."""
    with tempfile.TemporaryDirectory(prefix=f'type_assert-{name}-') as directory:
        # Resolved, because a checker may name a module by its real path.
        mirror = Path(directory).resolve() / target.name
        shutil.copytree(target, mirror, ignore=shutil.ignore_patterns('__pycache__'))
        for path, text in sources.items():
            (mirror / path.relative_to(target)).write_text(text, encoding='utf-8')
        yield mirror


class Checker:
    """Runs a type checker over a package and returns its errors keyed by file.

    Subclasses supply the command to run and how to read its output. Both run the
    checker in a separate process, so a crash surfaces as a failed call rather
    than taking the test session down with it.
    """

    #: Name this checker is selected by.
    name: str
    #: Distribution to install to get it, when it is missing.
    distribution: str
    #: The codes of the errors it reports when an asserted type is not the inferred one.
    mismatch_codes: tuple[str, ...]
    #: Whether it checks a case after one that never returns, so needs no guard.
    checks_unreachable = False

    def run(
        self,
        package: str,
        *,
        root: Path,
        cache_dir: Path | None,
        extra_args: Sequence[str] = (),
        sources: Mapping[Path, str] | None = None,
    ) -> dict[Path, list[Diagnostic]]:
        """Type-check `package` from `root` and return its errors keyed by file.

        Running from `root` is what makes the project's own checker configuration
        apply, since that is where every checker looks for it. `extra_args` covers
        what the configuration cannot say: a different config file, a Python
        version, a strictness flag. `sources` maps a file under `package` to the
        text to check in place of what is on disk, reported as if it were the file;
        the plugin passes each case file guarded so that a case whose expression
        never returns does not make the cases after it unreachable.
        """
        raise NotImplementedError
