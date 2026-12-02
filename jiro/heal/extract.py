"""Selector execution shared by detection and validation."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from selectolax.lexbor import LexborHTMLParser as HTMLParser, LexborNode as Node

from jiro.heal.types import FieldSelector, ScraperSchema


def parse_html(html: str) -> HTMLParser:
    return HTMLParser(html or "")


def _value(node: Node, attr: str) -> str:
    key = (attr or "text").strip().lower()
    if key in ("text", "inner_text", "innertext", "content"):
        text = node.text(strip=True)
        if text:
            return text
        if key == "content":
            return (node.attributes.get("content") or "").strip()
        return ""
    if key in ("html", "outer_html"):
        return (node.html or "").strip()
    return (node.attributes.get(key) or "").strip()


def field_value(node: Node, field: FieldSelector) -> Any:
    values: List[str] = []
    for child in node.css(field.selector):
        value = _value(child, field.attr)
        if value:
            values.append(value)
            if not field.many:
                return value
    if field.many:
        return values
    return values[0] if values else ""


def extract_records(
    html: str, schema: ScraperSchema, *, limit: int = 200,
) -> List[Dict[str, Any]]:
    """Run a schema against one page.

    With a container, each container node becomes one record. Without one, the
    whole document is a single record.
    """
    tree = parse_html(html)
    if schema.container:
        roots: List[Node] = tree.css(schema.container)[:limit]
    else:
        roots = [tree.root] if tree.root is not None else []
    records: List[Dict[str, Any]] = []
    for root in roots:
        record: Dict[str, Any] = {}
        for name, field in schema.fields.items():
            if schema.container:
                record[name] = field_value(root, field)
            else:
                values: List[str] = []
                for node in tree.css(field.selector)[:limit]:
                    value = _value(node, field.attr)
                    if value:
                        values.append(value)
                        if not field.many:
                            break
                record[name] = values if field.many else (
                    values[0] if values else "")
        if any(_has_value(value) for value in record.values()):
            records.append(record)
    return records


def _has_value(value: Any) -> bool:
    if isinstance(value, (list, tuple)):
        return any(str(item).strip() for item in value)
    return bool(str(value or "").strip())


def missing_required(record: Dict[str, Any], schema: ScraperSchema) -> List[str]:
    missing: List[str] = []
    for name, field in schema.fields.items():
        if not field.required:
            continue
        if not _has_value(record.get(name)):
            missing.append(name)
    return missing


def selector_matches(html: str, selector: Optional[str]) -> bool:
    if not selector:
        return False
    try:
        return bool(parse_html(html).css(selector))
    except Exception:
        return False


__all__ = [
    "extract_records",
    "field_value",
    "missing_required",
    "parse_html",
    "selector_matches",
]
