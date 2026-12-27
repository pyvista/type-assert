"""Type checker backends, and the registry that selects one."""

from __future__ import annotations

from ._base import Checker
from ._base import CheckerError
from ._base import Diagnostic
from ._mypy import MypyChecker
from ._pyrefly import PyreflyChecker
from ._pyright import PyrightChecker
from ._ty import TyChecker

__all__ = [
    'CHECKERS',
    'Checker',
    'CheckerError',
    'Diagnostic',
    'MypyChecker',
    'PyreflyChecker',
    'PyrightChecker',
    'TyChecker',
    'get_checker',
]

#: Every checker that can be selected, by name.
#:
#: Adding a backend is one module implementing `Checker` plus an entry here.
CHECKERS: dict[str, type[Checker]] = {
    MypyChecker.name: MypyChecker,
    PyreflyChecker.name: PyreflyChecker,
    PyrightChecker.name: PyrightChecker,
    TyChecker.name: TyChecker,
}


def get_checker(name: str) -> Checker:
    """Return the checker called `name`."""
    try:
        checker = CHECKERS[name]
    except KeyError:
        known = ', '.join(sorted(CHECKERS))
        msg = f'Unknown type checker {name!r}. Available: {known}.'
        raise CheckerError(msg) from None
    return checker()
