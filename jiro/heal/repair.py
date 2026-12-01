"""Generate candidate selectors from a broken schema and a new DOM sample.

The deterministic path is the default. It never calls a model and is what makes
repairs reproducible in tests and on an air-gapped install. When a BYOK or local
LLM is configured, its JSON answer is tried first and the heuristic is the
fallback.
"""

from __future__ import annotations

import difflib
import json
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

from jiro.heal.extract import parse_html
from jiro.heal.types import (
    FieldSelector,
    HealFailure,
    RepairCandidate,
    ScraperSchema,
)
from jiro.log import get_logger

log = get_logger("jiro.heal.repair")

_CLASS = re.compile(r"\.([A-Za-z0-9_-]+)")
_ID = re.compile(r"#([A-Za-z0-9_-]+)")
_TAG = re.compile(r"^([A-Za-z][A-Za-z0-9-]*)")
_TOKEN = re.compile(r"[a-z0-9]+")
_SKIP_TAGS = {
    "html", "head", "body", "script", "style", "meta", "link", "title",
    "noscript", "template", "svg", "path", "br", "hr", "input", "button",
}
_STOP = {
    "div", "span", "class", "item", "items", "the", "and", "for", "with",
    "text", "content", "result", "results", "container", "wrapper", "main",
    "node", "el", "element", "a", "p", "li", "ul", "ol", "h1", "h2", "h3",
}
_MAX_CANDIDATES = 400


def _tokens(value: str) -> set[str]:
    return {token for token in _TOKEN.findall((value or "").lower())
            if len(token) > 1 and token not in _STOP}


def _old_parts(selector: str) -> Tuple[str, set[str], set[str]]:
    tag_match = _TAG.match(selector.strip())
    tag = tag_match.group(1).lower() if tag_match else ""
    return tag, set(_CLASS.findall(selector)), set(_ID.findall(selector))


def _node_selector(node: Any) -> Optional[str]:
    tag = (node.tag or "").lower()
    if not tag or tag in _SKIP_TAGS:
        return None
    attributes = node.attributes or {}
    node_id = (attributes.get("id") or "").strip()
    if node_id and re.fullmatch(r"[A-Za-z0-9_-]+", node_id):
        return f"{tag}#{node_id}"
    test_id = (attributes.get("data-testid") or "").strip()
    if test_id and re.fullmatch(r"[A-Za-z0-9_-]+", test_id):
        return f"{tag}[data-testid='{test_id}']"
    classes = [
        value for value in (attributes.get("class") or "").split()
        if re.fullmatch(r"[A-Za-z0-9_-]+", value)
    ]
    if classes:
        return f"{tag}.{classes[0]}"
    return None


def _candidate_nodes(tree: Any) -> Iterable[Any]:
    count = 0
    for node in tree.css("*"):
        if count >= _MAX_CANDIDATES:
            break
        if (node.tag or "").lower() in _SKIP_TAGS:
            continue
        if not (node.attributes or {}).get("class") and not (
                node.attributes or {}).get("id"):
            continue
        count += 1
        yield node


def _score(
    old_selector: str, candidate: str, field_name: str, node: Any,
    *, tag: str, old_classes: set[str], old_ids: set[str],
) -> float:
    cand_tag, cand_classes, cand_ids = _old_parts(candidate)
    target = _tokens(field_name) | _tokens(old_selector)
    found = _tokens(candidate)
    overlap = len(target & found) / max(1, len(target | found))
    class_ratio = 0.0
    for left in old_classes:
        for right in cand_classes:
            class_ratio = max(
                class_ratio, difflib.SequenceMatcher(None, left, right).ratio())
    id_bonus = 0.2 if old_ids & cand_ids else 0.0
    tag_bonus = 0.4 if tag and tag == cand_tag else 0.0
    text_bonus = 0.1 if (node.text(strip=True) or "") else 0.0
    return round(overlap * 2.0 + class_ratio * 0.8 + id_bonus
                 + tag_bonus + text_bonus, 4)


def _repair_field(
    field_name: str, field: FieldSelector, roots: List[Any],
) -> Optional[str]:
    tag, old_classes, old_ids = _old_parts(field.selector)
    best: Optional[Tuple[float, str]] = None
    for root in roots:
        try:
            if root.css(field.selector):
                return field.selector
        except Exception:
            pass
        for node in _candidate_nodes(root):
            if node is root:
                # The container itself would read the whole record as one
                # value; a field selector must point inside it.
                continue
            candidate = _node_selector(node)
            if candidate is None:
                continue
            score = _score(
                field.selector, candidate, field_name, node,
                tag=tag, old_classes=old_classes, old_ids=old_ids)
            if score <= 0:
                continue
            try:
                count = len(root.css(candidate))
            except Exception:
                continue
            if count > 200:
                continue
            if field.many and count < 2:
                score -= 0.2
            if best is None or score > best[0]:
                best = (score, candidate)
    return best[1] if best else None


def _repair_container(schema: ScraperSchema, tree: Any) -> Optional[str]:
    if not schema.container:
        return None
    tag, old_classes, old_ids = _old_parts(schema.container)
    if tree.css(schema.container):
        return schema.container
    field_names = " ".join(schema.fields)
    best: Optional[Tuple[float, str]] = None
    for node in _candidate_nodes(tree):
        candidate = _node_selector(node)
        if candidate is None:
            continue
        try:
            count = len(tree.css(candidate))
        except Exception:
            continue
        if count < 2 or count > 200:
            continue
        score = _score(
            schema.container, candidate, field_names, node,
            tag=tag, old_classes=old_classes, old_ids=old_ids)
        # A container should contain at least one old field hint.
        descendant_text = " ".join(
            child.text(strip=True) or "" for child in node.css("*")[:20])
        hints = _tokens(field_names)
        if hints and not (hints & _tokens(descendant_text)):
            score -= 0.5
        if best is None or score > best[0]:
            best = (score, candidate)
    return best[1] if best else None


def heuristic_repair(
    schema: ScraperSchema, html: str, failure: Optional[HealFailure] = None,
) -> RepairCandidate:
    """Derive new selectors from class/id/tag similarity.

    Field selectors are resolved inside the repaired container, because a
    selector that still exists elsewhere on the page says nothing about the
    list the scraper actually reads.
    """
    tree = parse_html(html)
    container = _repair_container(schema, tree)
    roots = tree.css(container)[:5] if container else [tree.root]
    roots = [root for root in roots if root is not None]
    fields: Dict[str, FieldSelector] = {}
    changed: List[str] = []
    for name, field in schema.fields.items():
        selector = _repair_field(name, field, roots)
        if selector and selector != field.selector:
            changed.append(name)
        fields[name] = FieldSelector(
            selector=selector or field.selector,
            attr=field.attr, many=field.many, required=field.required,
        )
    new_schema = schema.with_fields(
        fields, container=container or schema.container)
    if container and container != schema.container:
        changed.insert(0, "container")
    rationale = (
        f"{failure.kind.value if failure else 'repair'}: "
        f"{len(changed)} selector(s) rewritten from class/id similarity"
    )
    return RepairCandidate(
        schema=new_schema, source="heuristic", rationale=rationale,
        changed_fields=changed)


def _llm_available(llm: Any) -> bool:
    if llm is None:
        return False
    try:
        return bool(getattr(llm, "available", True))
    except Exception:
        return False


def _json_object(text: str) -> Dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the model response")
    data = json.loads(text[start:end + 1])
    if not isinstance(data, dict):
        raise ValueError("model response is not an object")
    return data


_SYSTEM = (
    "You repair CSS selectors for a web scraper. Return one JSON object only, "
    "with keys 'container' (string or null) and 'fields' (an object mapping "
    "each field name to {\"selector\": str, \"attr\": \"text\"|\"href\"|..., "
    "\"many\": bool}). Do not add commentary or markdown."
)


async def repair_schema(
    schema: ScraperSchema,
    html: str,
    failure: Optional[HealFailure] = None,
    *,
    llm: Any = None,
    max_dom_chars: int = 20_000,
) -> RepairCandidate:
    """Try the configured LLM, then fall back to the deterministic repair."""
    heuristic = heuristic_repair(schema, html, failure)
    if not _llm_available(llm):
        return heuristic

    prompt = (
        f"Scraper: {schema.name}\n"
        f"Failure: {failure.detail if failure else 'unknown'}\n"
        f"Old schema:\n{schema.to_json()}\n\n"
        f"New DOM sample:\n{(html or '')[:max_dom_chars]}"
    )
    try:
        response = await llm.complete(
            [{"role": "user", "content": prompt}], system=_SYSTEM)
        data = _json_object(response)
        raw_fields = data.get("fields") or {}
        if not isinstance(raw_fields, dict):
            raise ValueError("fields must be an object")
        fields: Dict[str, FieldSelector] = {}
        changed: List[str] = []
        for name, old in schema.fields.items():
            raw = raw_fields.get(name)
            if raw is None:
                fields[name] = old
                continue
            candidate = FieldSelector.from_dict(raw)
            if candidate.selector != old.selector:
                changed.append(name)
            fields[name] = FieldSelector(
                selector=candidate.selector,
                attr=candidate.attr or old.attr,
                many=bool(candidate.many),
                required=old.required,
            )
        container = data.get("container")
        if container is not None:
            container = str(container).strip() or None
        if container and container != schema.container:
            changed.insert(0, "container")
        repaired = schema.with_fields(
            fields, container=container or schema.container)
        return RepairCandidate(
            schema=repaired, source="llm",
            rationale="model-proposed selectors",
            changed_fields=changed)
    except Exception as exc:
        log.warning("LLM repair failed; using heuristic", extra={
            "scraper": schema.name, "error": str(exc)[:240]})
        return heuristic


__all__ = ["heuristic_repair", "repair_schema"]
