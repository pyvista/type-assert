"""State what each type checker infers for a case the checkers disagree on."""

from __future__ import annotations

from typing import Any


class xfail:  # noqa: N801
    """Say a checker is expected to report an error on a case, optionally naming its code."""

    def __init__(self, code: str | None = None, *, reason: str | None = None) -> None:
        """Record the error code the checker is expected to report, and why."""
        self.code = code
        self.reason = reason


class expect:  # noqa: N801
    """Say what each checker infers for a case, by name, with `others` for the rest."""

    def __init__(self, **checkers: Any) -> None:
        """Record the type or expected failure stated for each checker."""
        self.checkers = checkers

    @property
    def types(self) -> list[Any]:
        """Return each distinct type stated, leaving out the expected failures."""
        types: list[Any] = []
        for stated in self.checkers.values():
            if not isinstance(stated, xfail) and stated not in types:
                types.append(stated)
        return types
