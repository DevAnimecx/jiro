"""Parse the restricted SQL-like web query language.

The grammar is intentionally small:

.. code-block:: sql

    SELECT facts, sources, confidence
    FROM web
    WHERE topic = 'Indian startup funding Q4 2026'
      AND freshness < 7d
      AND trust > 0.8
      AND domain NOT IN ('twitter.com', 'instagram.com')
    ORDER BY relevance DESC
    LIMIT 10

Every clause is optional except ``SELECT``, ``FROM web`` and a ``topic``
condition. Anything outside the grammar is rejected with a position and a hint
rather than being silently ignored.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from jiro.query.errors import WebQueryParseError
from jiro.query.schema import (
    COMPARISONS,
    CONDITION_FIELDS,
    ORDER_FIELDS,
    PROJECTIONS,
    UNITS,
    UNIT_SECONDS,
    Condition,
    WebQuerySpec,
)

_KEYWORDS = {
    "SELECT", "FROM", "WHERE", "AND", "OR", "ORDER", "BY", "LIMIT",
    "ASC", "DESC", "IN", "NOT", "WEB",
}

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_NUMBER = re.compile(r"\d+(?:\.\d+)?[A-Za-z]*")
_OPERATORS = ("<=", ">=", "!=", "=", "<", ">")
_MAX_TOPIC = 500
_MAX_DOMAINS = 20


@dataclass(frozen=True)
class Token:
    kind: str
    value: str
    position: int


def tokenize(sql: str) -> List[Token]:
    tokens: List[Token] = []
    index = 0
    length = len(sql)
    while index < length:
        char = sql[index]
        if char.isspace():
            index += 1
            continue
        if char in ("'", '"'):
            quote = char
            start = index
            index += 1
            chunks: List[str] = []
            while index < length:
                current = sql[index]
                if current == quote:
                    if index + 1 < length and sql[index + 1] == quote:
                        chunks.append(quote)
                        index += 2
                        continue
                    index += 1
                    break
                if current == "\\" and index + 1 < length:
                    chunks.append(sql[index + 1])
                    index += 2
                    continue
                chunks.append(current)
                index += 1
            else:
                raise WebQueryParseError(
                    "unterminated string literal", position=start,
                    hint="close the string with the same quote you opened it with",
                    sql=sql)
            tokens.append(Token("string", "".join(chunks), start))
            continue
        match = _NUMBER.match(sql, index)
        if match:
            tokens.append(Token("number", match.group(0), index))
            index = match.end()
            continue
        match = _IDENT.match(sql, index)
        if match:
            word = match.group(0)
            upper = word.upper()
            kind = "keyword" if upper in _KEYWORDS else "ident"
            tokens.append(Token(kind, upper if kind == "keyword" else word,
                                index))
            index = match.end()
            continue
        matched = False
        for operator in _OPERATORS:
            if sql.startswith(operator, index):
                tokens.append(Token("op", operator, index))
                index += len(operator)
                matched = True
                break
        if matched:
            continue
        if char in "(),*;":
            tokens.append(Token(char, char, index))
            index += 1
            continue
        raise WebQueryParseError(
            f"unexpected character {char!r}", position=index,
            hint="allowed punctuation is , ( ) * ; and the comparison operators",
            sql=sql)
    tokens.append(Token("eof", "", length))
    return tokens


def _suggest(value: str, options: Sequence[str]) -> str:
    close = difflib.get_close_matches(value.lower(), list(options), n=1)
    return f"did you mean '{close[0]}'?" if close else (
        "expected one of: " + ", ".join(options))


class _Parser:
    def __init__(self, sql: str) -> None:
        self.sql = sql
        self.tokens = tokenize(sql)
        self.index = 0

    # -- token helpers -----------------------------------------------------

    @property
    def current(self) -> Token:
        return self.tokens[self.index]

    def advance(self) -> Token:
        token = self.current
        if token.kind != "eof":
            self.index += 1
        return token

    def accept(self, kind: str, value: Optional[str] = None) -> Optional[Token]:
        token = self.current
        if token.kind != kind:
            return None
        if value is not None and token.value.upper() != value.upper():
            return None
        return self.advance()

    def expect(self, kind: str, value: Optional[str] = None,
               message: Optional[str] = None) -> Token:
        token = self.accept(kind, value)
        if token is None:
            expected = value or kind
            self.fail(message or f"expected {expected}", hint=None)
        return token

    def fail(self, message: str, *, hint: Optional[str] = None,
             token: Optional[Token] = None) -> None:
        raise WebQueryParseError(
            message, position=(token or self.current).position,
            hint=hint, sql=self.sql)

    # -- grammar -----------------------------------------------------------

    def parse(self) -> WebQuerySpec:
        if not self.sql.strip():
            raise WebQueryParseError(
                "query is empty", position=0,
                hint=("SELECT facts, sources, confidence FROM web "
                      "WHERE topic = '...' LIMIT 10"))

        self.expect("keyword", "SELECT",
                    "a web query starts with SELECT")
        select = self.parse_projection()
        self.expect("keyword", "FROM", "expected FROM web after the projection")
        self.expect("keyword", "WEB", "the only supported source is web")

        topic: Optional[str] = None
        conditions: List[Condition] = []
        if self.accept("keyword", "WHERE"):
            topic, conditions = self.parse_conditions()

        order_by = "relevance"
        descending = True
        if self.accept("keyword", "ORDER"):
            self.expect("keyword", "BY", "expected ORDER BY <field>")
            token = self.expect("ident", None, "expected an order field")
            field_name = token.value.lower()
            if field_name not in ORDER_FIELDS:
                self.fail(f"unknown order field '{token.value}'",
                          hint=_suggest(field_name, ORDER_FIELDS), token=token)
            order_by = field_name
            direction = self.accept("keyword", "ASC") or self.accept(
                "keyword", "DESC")
            if direction is not None:
                descending = direction.value.upper() == "DESC"
            elif self.current.kind == "ident":
                self.fail(f"expected ASC or DESC, got '{self.current.value}'",
                          hint="ORDER BY relevance DESC", token=self.current)

        limit = 10
        limit_explicit = False
        if self.accept("keyword", "LIMIT"):
            limit_explicit = True
            token = self.expect("number", None, "expected a number after LIMIT")
            if not token.value.isdigit():
                self.fail("LIMIT must be a whole number", token=token)
            limit = int(token.value)
            if limit < 1 or limit > 100:
                self.fail("LIMIT must be between 1 and 100",
                          hint="use a smaller page and paginate instead",
                          token=token)

        self.accept(";")
        if self.current.kind != "eof":
            self.fail(f"unexpected token '{self.current.value}'",
                      hint="only one statement per query is supported")

        if topic is None:
            self.fail(
                "WHERE topic = '...' is required",
                hint=("SELECT facts, sources, confidence FROM web "
                      "WHERE topic = 'your question'"))

        return WebQuerySpec(
            sql=self.sql,
            topic=topic,
            select=select,
            conditions=tuple(conditions),
            order_by=order_by,
            descending=descending,
            limit=limit,
            limit_explicit=limit_explicit,
            engine=_engine(conditions),
        )

    def parse_projection(self) -> Tuple[str, ...]:
        if self.accept("*"):
            return tuple(PROJECTIONS)
        fields: List[str] = []
        while True:
            token = self.expect("ident", None,
                                "expected a field name after SELECT")
            name = token.value.lower()
            if name not in PROJECTIONS:
                self.fail(f"unknown projection '{token.value}'",
                          hint=_suggest(name, PROJECTIONS), token=token)
            if name not in fields:
                fields.append(name)
            if not self.accept(","):
                break
        return tuple(fields)

    def parse_conditions(self) -> Tuple[Optional[str], List[Condition]]:
        topic: Optional[str] = None
        conditions: List[Condition] = []
        while True:
            token = self.expect("ident", None, "expected a condition field")
            field_name = token.value.lower()
            if field_name == "query":
                field_name = "topic"
            if field_name not in CONDITION_FIELDS:
                self.fail(f"unknown condition field '{token.value}'",
                          hint=_suggest(field_name, CONDITION_FIELDS),
                          token=token)

            if field_name == "domain":
                condition = self.parse_domain(token)
            elif field_name == "topic":
                operator = self.expect(
                    "op", None, "expected = after topic")
                if operator.value != "=":
                    self.fail("topic only supports =",
                              hint="WHERE topic = 'your question'",
                              token=operator)
                value = self.expect(
                    "string", None, "topic must be a quoted string")
                topic = value.value.strip()
                if not topic:
                    self.fail("topic must not be empty", token=value)
                if len(topic) > _MAX_TOPIC:
                    self.fail(
                        f"topic exceeds {_MAX_TOPIC} characters", token=value)
                condition = Condition("topic", "=", topic)
            elif field_name == "engine":
                operator = self.expect("op", None, "expected = after engine")
                if operator.value != "=":
                    self.fail("engine only supports =", token=operator)
                value = self.advance()
                if value.kind not in ("string", "ident"):
                    self.fail("engine must be a name such as google or bing",
                              token=value)
                condition = Condition("engine", "=", value.value.lower())
            elif field_name == "freshness":
                condition = self.parse_freshness()
            else:  # trust
                condition = self.parse_trust()

            conditions.append(condition)

            if self.accept("keyword", "AND"):
                continue
            if self.current.kind == "keyword" and self.current.value == "OR":
                self.fail(
                    "OR is not supported",
                    hint=("combine conditions with AND, or run two queries "
                          "and merge the facts"))
            break
        return topic, conditions

    def parse_domain(self, token: Token) -> Condition:
        negate = bool(self.accept("keyword", "NOT"))
        self.expect("keyword", "IN",
                    "domain only supports IN (...) or NOT IN (...)")
        self.expect("(", None, "expected ( after IN")
        values: List[str] = []
        while True:
            value = self.expect(
                "string", None, "domain values must be quoted strings")
            domain = value.value.strip().lower()
            if not domain:
                self.fail("domain must not be empty", token=value)
            if domain not in values:
                values.append(domain)
            if not self.accept(","):
                break
        self.expect(")", None, "expected ) after the domain list")
        if len(values) > _MAX_DOMAINS:
            self.fail(
                f"at most {_MAX_DOMAINS} domains per condition", token=token)
        return Condition("domain", "not in" if negate else "in", tuple(values))

    def parse_freshness(self) -> Condition:
        operator = self.expect("op", None,
                               "expected a comparison after freshness")
        if operator.value not in COMPARISONS:
            self.fail("freshness supports =, !=, <, <=, >, >=", token=operator)
        token = self.expect(
            "number", None, "expected a duration such as 7d or 24h")
        match = re.fullmatch(r"(\d+(?:\.\d+)?)([A-Za-z]*)", token.value)
        if match is None:
            self.fail(f"invalid duration '{token.value}'", token=token)
        amount = float(match.group(1))
        unit = match.group(2).lower()
        if not unit and self.current.kind == "ident":
            # Allow the spaced form: ``freshness < 2 weeks``. An unknown word
            # is reported as a bad unit rather than as a stray token later.
            unit = self.current.value.lower()
            self.advance()
        unit = unit or "days"
        if unit not in UNITS:
            self.fail(f"unknown duration unit '{unit}'",
                      hint="use s, m, h, d, w, mo or y", token=token)
        seconds = amount * UNIT_SECONDS[UNITS[unit]]
        if seconds <= 0:
            self.fail("freshness must be greater than zero", token=token)
        days = round(seconds / UNIT_SECONDS["days"], 6)
        return Condition("freshness", operator.value, days)

    def parse_trust(self) -> Condition:
        operator = self.expect("op", None,
                               "expected a comparison after trust")
        if operator.value not in COMPARISONS:
            self.fail("trust supports =, !=, <, <=, >, >=", token=operator)
        token = self.expect("number", None, "expected a number between 0 and 1")
        if not re.fullmatch(r"\d+(?:\.\d+)?", token.value):
            self.fail(f"invalid trust value '{token.value}'", token=token)
        value = float(token.value)
        if value < 0 or value > 1:
            self.fail("trust must be between 0 and 1",
                      hint="trust > 0.8 keeps only strongly trusted domains",
                      token=token)
        return Condition("trust", operator.value, value)


def _engine(conditions: Sequence[Condition]) -> str:
    for condition in conditions:
        if condition.field == "engine":
            return str(condition.value)
    return "auto"


def parse(sql: str) -> WebQuerySpec:
    """Parse one query, raising ``WebQueryParseError`` with a position."""
    return _Parser(sql or "").parse()


def parse_many(sqls: Sequence[str]) -> List[WebQuerySpec]:
    return [parse(sql) for sql in sqls]


__all__ = ["Token", "parse", "parse_many", "tokenize"]
