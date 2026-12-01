"""Errors raised by the web query language."""

from __future__ import annotations

from typing import Optional

from jiro.errors import JiroError


class WebQueryError(JiroError):
    code = "web_query_error"
    status_code = 400


class WebQueryParseError(WebQueryError):
    """The SQL-like text is not a valid query."""

    code = "web_query_parse_error"

    def __init__(
        self,
        message: str,
        *,
        position: Optional[int] = None,
        hint: Optional[str] = None,
        sql: str = "",
    ) -> None:
        super().__init__(
            message,
            details={
                "position": position,
                "hint": hint,
                "sql": sql[:500],
            },
        )
        self.position = position
        self.hint = hint
        self.sql = sql

    def __str__(self) -> str:
        where = f" at character {self.position}" if self.position is not None else ""
        hint = f" Hint: {self.hint}" if self.hint else ""
        return f"{self.message}{where}.{hint}"


class WebQueryDisabledError(WebQueryError):
    code = "web_query_disabled"
    status_code = 404


__all__ = [
    "WebQueryDisabledError",
    "WebQueryError",
    "WebQueryParseError",
]
