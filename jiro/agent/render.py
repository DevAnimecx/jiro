"""Markdown and JSON output for ``jiro agent``.

The saved report is the artefact the memory layer points at. Rendering is pure:
it never fetches, never mutates the report except to record its own paths, and
produces the same bytes for the same report.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Dict

from jiro.agent.types import Report, to_iso


def slugify(question: str) -> str:
    """A stable, readable file name for a question."""
    text = re.sub(r"[^a-z0-9]+", "-", str(question or "").lower()).strip("-")
    text = text[:60].strip("-") or "report"
    digest = hashlib.sha1(
        " ".join(str(question or "").lower().split()).encode("utf-8")
    ).hexdigest()[:8]
    return f"{text}-{digest}"


def render_markdown(report: Report) -> str:
    lines = [f"# {report.question}", ""]
    if report.answer:
        lines.extend([report.answer, ""])

    cited = report.cited_sources()
    if report.cells:
        header = ["Entity", *report.attributes]
        lines.append("| " + " | ".join(header) + " |")
        lines.append("| " + " | ".join("---" for _ in header) + " |")
        for entity in report.entities:
            row = [_md_cell(entity)]
            for attribute in report.attributes:
                cell = report.cell(entity, attribute)
                if cell is None or not cell.value:
                    row.append("—")
                    continue
                citations = "".join(f"[{i}]" for i in cell.sources[:3])
                row.append(_md_cell(cell.value) + (f" {citations}" if citations else ""))
            lines.append("| " + " | ".join(row) + " |")
        lines.append("")

    if report.contradictions:
        lines.append("## Contradictions")
        lines.append("")
        for item in report.contradictions:
            alternatives = "; ".join(
                f"{alt.get('value', '')} ({', '.join(alt.get('domains') or [])})"
                for alt in item.get("alternatives") or []
            )
            lines.append(
                f"- **{item.get('entity')} / {item.get('attribute')}**: "
                f"chose {item.get('chosen')}"
                + (f"; also seen: {alternatives}" if alternatives else ""))
        lines.append("")

    listed = cited or report.sources[:20]
    if listed:
        lines.append("## Sources")
        lines.append("")
        for source in listed:
            title = source.title or source.domain or source.url
            detail = f" — {source.url}"
            meta = f"`{source.domain}` · trust {source.trust:.2f}"
            if source.fetched:
                meta += " · read"
            lines.append(f"{source.id}. **{title}**{detail} ({meta})")
        lines.append("")

    facts = [
        f"{cell.entity} / {cell.attribute}: {cell.confidence:.2f}"
        for cell in report.cells if cell.filled
    ]
    lines.append("---")
    lines.append(
        f"{len(report.entities)} entities · {len(cited)} cited sources · "
        f"{len(facts)} extracted cells · {report.elapsed_ms / 1000:.2f}s"
        + (" · cached" if report.cached else "")
    )
    if report.generated_at:
        lines.append(f"Generated {to_iso(report.generated_at)}")
    if report.memory_id:
        lines.append(f"Memory episode `{report.memory_id}`")
    if report.trust_updated:
        lines.append(f"Trust updated: {', '.join(report.trust_updated)}")
    lines.append("")
    return "\n".join(lines)


def _md_cell(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "\\|").strip()


def write_report(report: Report, directory: Path) -> Dict[str, str]:
    """Write ``<slug>.md`` and ``<slug>.json``; return both absolute paths."""
    target = Path(directory).expanduser().resolve()
    target.mkdir(parents=True, exist_ok=True)
    slug = slugify(report.question)
    json_path = target / f"{slug}.json"
    markdown_path = target / f"{slug}.md"
    report.artifacts = {
        "json": str(json_path),
        "markdown": str(markdown_path),
    }
    markdown_path.write_text(render_markdown(report), encoding="utf-8")
    json_path.write_text(
        json.dumps(report.to_dict(), indent=2, ensure_ascii=False, default=str)
        + "\n",
        encoding="utf-8",
    )
    return dict(report.artifacts)


__all__ = ["render_markdown", "slugify", "write_report"]
