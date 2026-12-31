"""State what each type checker infers for a case the checkers disagree on."""

from __future__ import annotations

from typing import Any


class rejects:  # noqa: N801
    """Say a checker reports an error on a case, optionally naming the error's code."""

    def __init__(self, code: str | None = None) -> None:
        """Record the error code the checker is expected to report, if one is named."""
        self.code = code


class expect:  # noqa: N801
    """Say what each checker infers for a case, by name, with `others` for the rest."""

    def __init__(self, **checkers: Any) -> None:
        """Record the type or rejection stated for each checker."""
        self.checkers = checkers

    @property
    def types(self) -> list[Any]:
        """Return each distinct type stated, leaving out the rejections."""
        types: list[Any] = []
        for stated in self.checkers.values():
            if not isinstance(stated, rejects) and stated not in types:
                types.append(stated)
        return types
