"""Generate Code Mode stubs from Jiro's existing MCP tool schemas.

A Code Mode prompt contains a handful of function signatures, not 25 JSON
schemas. This module renders those signatures from the schemas in
:func:`jiro.ai.tools.mcp_tools`, so the stubs and the tools cannot drift apart:
if a schema changes, the generated stub changes on the next build.

The generated stubs are plain functions that forward to ``jiro.call``. They are
meant to be pasted next to the client object the Code Mode sandbox injects.
"""

from __future__ import annotations

import json
import keyword
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from jiro.mcp.protocol import PROTOCOL_VERSION

#: JSON-schema type -> Python annotation. Unknown types fall back to ``Any``.
_PYTHON_TYPES = {
    "string": "str",
    "integer": "int",
    "number": "float",
    "boolean": "bool",
    "array": "list",
    "object": "dict",
    "null": "None",
}

_TRUNCATE = 240


def _short(text: Any, limit: int = _TRUNCATE) -> str:
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[: limit - 1].rstrip() + "\u2026"


def _identifier(name: str) -> Optional[str]:
    """Return a safe parameter name, or ``None`` if it cannot be written."""
    candidate = str(name or "")
    if not candidate.isidentifier() or keyword.iskeyword(candidate):
        return None
    return candidate


@dataclass(frozen=True)
class Parameter:
    name: str
    type: str = "string"
    required: bool = False
    description: str = ""
    default: Any = None
    enum: Tuple[Any, ...] = ()

    @property
    def python_type(self) -> str:
        return _PYTHON_TYPES.get(self.type, "Any")

    def to_dict(self) -> Dict[str, Any]:
        payload: Dict[str, Any] = {
            "name": self.name,
            "type": self.type,
            "required": self.required,
            "description": _short(self.description),
        }
        if self.default is not None:
            payload["default"] = self.default
        if self.enum:
            payload["enum"] = list(self.enum)
        return payload


@dataclass(frozen=True)
class ToolSignature:
    name: str
    description: str = ""
    parameters: Tuple[Parameter, ...] = ()
    returns: str = "dict"

    @property
    def safe_name(self) -> str:
        return _identifier(self.name) or "tool"

    def required(self) -> List[Parameter]:
        return [parameter for parameter in self.parameters if parameter.required]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": _short(self.description, 600),
            "returns": self.returns,
            "parameters": [parameter.to_dict() for parameter in self.parameters],
        }

    def python_stub(self) -> str:
        parts: List[str] = []
        for parameter in self.parameters:
            name = _identifier(parameter.name)
            if name is None:
                continue
            annotation = parameter.python_type
            if parameter.required:
                parts.append(f"{name}: {annotation}")
            else:
                parts.append(f"{name}: {annotation} = None")
        signature = ", ".join(parts)
        call = ", ".join(
            f"{name}={parameter.name}"
            for parameter in self.parameters
            if (name := _identifier(parameter.name)) is not None
        )
        if call:
            call = ", " + call
        doc = _short(self.description, 500) or f"Call the {self.name} tool."
        return (
            f"def {self.safe_name}({signature}) -> {self.returns}:\n"
            f'    """{doc}"""\n'
            f'    return jiro.call("{self.name}"{call})\n'
        )

    def javascript_stub(self) -> str:
        parts: List[str] = []
        call = []
        for parameter in self.parameters:
            name = _identifier(parameter.name)
            if name is None:
                continue
            if parameter.default is not None:
                parts.append(f"{name} = {json.dumps(parameter.default)}")
            else:
                parts.append(name)
            call.append(name)
        signature = ", ".join(parts)
        doc = _short(self.description, 400) or f"Call the {self.name} tool."
        return (
            f"/** {doc} */\n"
            f"async function {self.safe_name}({{ {signature} }} = {{}}) {{\n"
            f'  return jiro.call("{self.name}", {{ {", ".join(call)} }});\n'
            f"}}\n"
        )


def _as_parameters(schema: Optional[Dict[str, Any]]) -> Tuple[Parameter, ...]:
    schema = schema or {}
    properties = schema.get("properties") or {}
    required = set(schema.get("required") or ())
    parameters: List[Parameter] = []
    for name, spec in properties.items():
        if not isinstance(spec, dict):
            spec = {}
        parameters.append(Parameter(
            name=str(name),
            type=str(spec.get("type") or "string"),
            required=str(name) in required,
            description=str(spec.get("description") or ""),
            default=spec.get("default"),
            enum=tuple(spec.get("enum") or ()),
        ))
    return tuple(parameters)


def signatures(tools: Optional[Iterable[Dict[str, Any]]] = None) -> List[ToolSignature]:
    """Turn MCP tool descriptors into ordered signatures."""
    if tools is None:
        from jiro.ai.tools import mcp_tools

        tools = mcp_tools()
    result: List[ToolSignature] = []
    for tool in tools:
        name = str(tool.get("name") or "").strip()
        if not name:
            continue
        result.append(ToolSignature(
            name=name,
            description=str(tool.get("description") or ""),
            parameters=_as_parameters(tool.get("inputSchema")),
            returns="dict",
        ))
    return result


@dataclass(frozen=True)
class Manifest:
    version: str
    protocol: str = PROTOCOL_VERSION
    tools: Tuple[ToolSignature, ...] = field(default_factory=tuple)

    def tool(self, name: str) -> ToolSignature:
        for signature in self.tools:
            if signature.name == name:
                return signature
        raise KeyError(name)

    @property
    def names(self) -> Tuple[str, ...]:
        return tuple(signature.name for signature in self.tools)

    def python_stub(self, *, header: bool = True) -> str:
        lines: List[str] = []
        if header:
            lines.extend([
                '"""Jiro Code Mode stubs. Forward every call through `jiro`.',
                "",
                f"Generated from Jiro {self.version} "
                f"(MCP {self.protocol}).",
                '"""',
                "",
                "from typing import Any",
                "",
            ])
        lines.extend(signature.python_stub() for signature in self.tools)
        return "\n".join(lines).rstrip() + "\n"

    def javascript_stub(self, *, header: bool = True) -> str:
        lines: List[str] = []
        if header:
            lines.extend([
                "/**",
                f" * Jiro Code Mode stubs (Jiro {self.version}, "
                f"MCP {self.protocol}).",
                " * Forward every call through the injected `jiro` object.",
                " */",
                "",
            ])
        lines.extend(signature.javascript_stub() for signature in self.tools)
        return "\n".join(lines).rstrip() + "\n"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "protocol": self.protocol,
            "tool_count": len(self.tools),
            "tools": [signature.to_dict() for signature in self.tools],
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, default=str)

    def prompt(self) -> str:
        """A compact tool list suitable for a system prompt."""
        rows = [
            f"- {signature.safe_name}({', '.join(p.name for p in signature.required())})"
            f": {_short(signature.description, 120)}"
            for signature in self.tools
        ]
        return (
            f"Jiro {self.version} exposes {len(self.tools)} tools. Call them as "
            "functions through the `jiro` object; pass optional arguments by "
            "keyword.\n\n" + "\n".join(rows)
        )


def build_manifest(
    tools: Optional[Iterable[Dict[str, Any]]] = None,
    *,
    version: Optional[str] = None,
) -> Manifest:
    """Build a manifest from MCP descriptors (defaults to Jiro's 25 tools)."""
    if version is None:
        try:
            from jiro import __version__

            version = __version__
        except Exception:  # pragma: no cover - packaged metadata missing
            version = "0.0.0"
    return Manifest(version=version, tools=tuple(signatures(tools)))


__all__ = [
    "Manifest",
    "Parameter",
    "ToolSignature",
    "build_manifest",
    "signatures",
]
