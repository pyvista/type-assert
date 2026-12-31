"""State what each type checker infers for a case the checkers disagree on."""

from __future__ import annotations

from typing import Any


class rejects:  # noqa: N801
    """Say a checker reports an error on a case, optionally naming the error's code."""

    def __init__(self, code: str | None = None) -> None:
        """Record the error code the checker is expected to report, if one is named."""
        self.code = code


class expect:  # noqa: N801
    """Give a case a shared expected type, and what each named checker does instead."""

    def __init__(self, shared: Any, /, **checkers: Any) -> None:
        """Record the shared type and the per-checker types or rejections."""
        self.shared = shared
        self.checkers = checkers
