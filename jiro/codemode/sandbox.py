"""Run agent-written Code Mode code with explicit capabilities.

This is a language-level sandbox, not a kernel sandbox. It removes the ability
to import modules, open files, reach dunder attributes or create sockets, and it
injects one object (``jiro``) whose calls go through the bridge policy. A step
budget and a wall-clock watchdog stop runaway loops.

Kernel isolation (gVisor, Firecracker, a container) is deliberately out of
scope: run Jiro itself in one of those when the code is hostile. What this
module guarantees is narrower and testable: no import mechanism, no filesystem
builtin, no attribute path to the interpreter internals, and no network object
other than the bridge facade.
"""

from __future__ import annotations

import ast
import builtins
import ctypes
import json
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

CODE_FILENAME = "<jiro-codemode>"

#: Names that must never resolve inside the sandbox. The restricted builtins
#: already omit them; rejecting them early gives a clear error instead of a
#: NameError, and blocks the classic ``__builtins__`` retrieval paths.
DENIED_NAMES = frozenset({
    "__builtins__", "__import__", "breakpoint", "compile", "delattr", "dir",
    "eval", "exec", "exit", "getattr", "globals", "help", "input", "locals",
    "memoryview", "open", "quit", "setattr", "vars",
})

_SAFE_BUILTIN_NAMES = (
    "abs", "all", "any", "bool", "chr", "dict", "divmod", "enumerate",
    "filter", "float", "format", "frozenset", "hash", "hex", "int",
    "isinstance", "issubclass", "iter", "len", "list", "map", "max", "min",
    "next", "oct", "ord", "pow", "range", "repr", "reversed", "round", "set",
    "slice", "sorted", "str", "sum", "tuple", "zip",
)

_SAFE_EXCEPTIONS = (
    "ArithmeticError", "AssertionError", "AttributeError", "Exception",
    "IndexError", "KeyError", "LookupError", "NotImplementedError",
    "RuntimeError", "TypeError", "ValueError", "ZeroDivisionError",
)


class SandboxViolation(Exception):
    """The code asked for a capability the sandbox does not grant."""


class SandboxTimeout(SandboxViolation):
    """The code exceeded its step or wall-clock budget."""


@dataclass(frozen=True)
class SandboxPolicy:
    """Budgets for one run. Tools are allowlisted separately by the bridge."""

    max_steps: int = 200_000
    max_seconds: float = 20.0
    max_output_chars: int = 20_000
    max_value_chars: int = 200_000
    allowed_tools: Optional[Tuple[str, ...]] = ("search", "scrape", "web_query")

    def to_dict(self) -> Dict[str, Any]:
        return {
            "max_steps": self.max_steps,
            "max_seconds": self.max_seconds,
            "max_output_chars": self.max_output_chars,
            "max_value_chars": self.max_value_chars,
            "allowed_tools": (
                list(self.allowed_tools)
                if self.allowed_tools is not None else None),
        }


@dataclass(frozen=True)
class SandboxResult:
    value: Any = None
    stdout: str = ""
    calls: Tuple[str, ...] = ()
    steps: int = 0
    elapsed_ms: int = 0
    truncated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "value": self.value,
            "stdout": self.stdout,
            "calls": list(self.calls),
            "steps": self.steps,
            "elapsed_ms": self.elapsed_ms,
            "truncated": self.truncated,
        }


class _Output:
    """Bounded writer shared by the sandbox's ``print``."""

    def __init__(self, limit: int) -> None:
        self._limit = max(0, int(limit))
        self._parts: List[str] = []
        self._size = 0
        self.truncated = False

    def write(self, text: str) -> None:
        if self.truncated:
            return
        remaining = self._limit - self._size
        if remaining <= 0:
            self.truncated = True
            return
        chunk = text[:remaining]
        self._parts.append(chunk)
        self._size += len(chunk)
        if len(chunk) < len(text):
            self.truncated = True

    def text(self) -> str:
        return "".join(self._parts)


class _JsonFacade:
    """``json.dumps``/``json.loads`` without exposing the module object."""

    @staticmethod
    def dumps(value: Any, **kwargs: Any) -> str:
        return json.dumps(value, **kwargs)

    @staticmethod
    def loads(value: str, **kwargs: Any) -> Any:
        return json.loads(value, **kwargs)


@dataclass
class _State:
    steps: int = 0
    started: float = 0.0
    done: bool = False
    calls: List[str] = field(default_factory=list)


def _interrupt(thread_id: int, state: _State) -> None:
    if state.done:
        return
    ctypes.pythonapi.PyThreadState_SetAsyncExc(
        ctypes.c_ulong(thread_id), ctypes.py_object(SandboxTimeout))


def _check(node: ast.AST) -> None:
    for child in ast.walk(node):
        if isinstance(child, (ast.Import, ast.ImportFrom)):
            raise SandboxViolation(
                "imports are disabled in the sandbox; use the injected "
                "`jiro` object")
        if isinstance(child, ast.Name) and child.id in DENIED_NAMES:
            raise SandboxViolation(f"{child.id!r} is not available in the sandbox")
        if isinstance(child, ast.Attribute):
            if child.attr.startswith("_"):
                raise SandboxViolation(
                    f"attribute {child.attr!r} is not accessible in the sandbox")
        if isinstance(child, ast.Global):
            raise SandboxViolation("global statements are not allowed")


def validate(code: str) -> ast.Module:
    """Parse and check code, raising :class:`SandboxViolation` on refusal."""
    text = (code or "").strip()
    if not text:
        raise SandboxViolation("code is empty")
    try:
        tree = ast.parse(text, filename=CODE_FILENAME, mode="exec")
    except SyntaxError as exc:
        raise SandboxViolation(
            f"syntax error at line {exc.lineno}: {exc.msg}") from exc
    _check(tree)
    return tree


def _builtins(output: _Output) -> Dict[str, Any]:
    safe: Dict[str, Any] = {
        name: getattr(builtins, name) for name in _SAFE_BUILTIN_NAMES}
    safe.update({name: getattr(builtins, name) for name in _SAFE_EXCEPTIONS})

    def print(*values: Any, sep: str = " ", end: str = "\n", **_: Any) -> None:
        output.write(sep.join(str(value) for value in values) + end)

    safe["print"] = print
    return safe


class _GuardedTools:
    """Expose only the allowed tools, and record each call."""

    def __init__(self, target: Any, allowed: Optional[Iterable[str]],
                 state: _State) -> None:
        object.__setattr__(self, "_target", target)
        object.__setattr__(self, "_allowed", None if allowed is None else frozenset(allowed))
        object.__setattr__(self, "_state", state)

    def _check(self, name: str) -> None:
        allowed = object.__getattribute__(self, "_allowed")
        if allowed is not None and name not in allowed:
            raise SandboxViolation(
                f"tool {name!r} is not allowed; allowed: "
                f"{', '.join(sorted(allowed)) or 'none'}")

    def call(self, tool: str, **arguments: Any) -> Any:
        name = str(tool or "").strip()
        self._check(name)
        state = object.__getattribute__(self, "_state")
        state.calls.append(name)
        target = object.__getattribute__(self, "_target")
        return target.call(name, **arguments)

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        self._check(name)
        target = object.__getattribute__(self, "_target")
        attribute = getattr(target, name)
        if not callable(attribute):
            return attribute

        def wrapper(*args: Any, **kwargs: Any) -> Any:
            state = object.__getattribute__(self, "_state")
            state.calls.append(name)
            return attribute(*args, **kwargs)

        wrapper.__name__ = name
        return wrapper

    def __dir__(self) -> List[str]:
        allowed = object.__getattribute__(self, "_allowed")
        return sorted(set(allowed or ()) | {"call"})


def _jsonable(value: Any, depth: int = 0) -> Any:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if depth >= 8:
        return repr(value)[:200]
    if isinstance(value, dict):
        return {str(key): _jsonable(item, depth + 1)
                for key, item in list(value.items())[:1000]}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_jsonable(item, depth + 1) for item in list(value)[:1000]]
    return repr(value)[:1000]


def _bounded_value(value: Any, limit: int) -> Tuple[Any, bool]:
    try:
        text = json.dumps(value, default=str)
    except (TypeError, ValueError):
        text = json.dumps(repr(value))
    if len(text) <= limit:
        return value, False
    return text[:limit], True


def run_code(
    code: str,
    *,
    tools: Any,
    policy: Optional[SandboxPolicy] = None,
) -> SandboxResult:
    """Execute ``code`` and return its value, output and tool calls.

    The snippet may either be a single expression or a block that assigns
    ``result``. ``tools`` is normally a
    :class:`~jiro.codemode.bridge.ToolFacade`.
    """
    policy = policy or SandboxPolicy()
    tree = validate(code)
    output = _Output(policy.max_output_chars)
    state = _State()
    env: Dict[str, Any] = {
        "__builtins__": _builtins(output),
        "jiro": _GuardedTools(tools, policy.allowed_tools, state),
        "json": _JsonFacade(),
        "result": None,
    }

    expression = (
        len(tree.body) == 1 and isinstance(tree.body[0], ast.Expr))
    if expression:
        node: ast.AST = ast.Expression(body=tree.body[0].value)
        ast.fix_missing_locations(node)
        mode = "eval"
    else:
        node = tree
        mode = "exec"
    compiled = compile(node, CODE_FILENAME, mode)

    def trace(frame: Any, event: str, arg: Any) -> Any:
        if event == "line" and frame.f_code.co_filename == CODE_FILENAME:
            state.steps += 1
            if state.steps > policy.max_steps:
                raise SandboxTimeout(
                    f"step budget exhausted ({policy.max_steps} steps)")
            if state.steps % 256 == 0:
                elapsed = time.perf_counter() - state.started
                if policy.max_seconds > 0 and elapsed > policy.max_seconds:
                    raise SandboxTimeout(
                        f"time budget exhausted ({policy.max_seconds}s)")
        return trace

    timer: Optional[threading.Timer] = None
    previous = sys.gettrace()
    state.started = time.perf_counter()
    if policy.max_seconds > 0:
        timer = threading.Timer(
            policy.max_seconds,
            _interrupt, args=(threading.get_ident(), state))
        timer.daemon = True
        timer.start()
    sys.settrace(trace)
    try:
        if mode == "eval":
            value = eval(compiled, env, env)
        else:
            exec(compiled, env, env)
            value = env.get("result")
        value = _jsonable(value)
        value, truncated = _bounded_value(value, policy.max_value_chars)
    finally:
        sys.settrace(previous)
        state.done = True
        if timer is not None:
            timer.cancel()
    return SandboxResult(
        value=value,
        stdout=output.text(),
        calls=tuple(state.calls),
        steps=state.steps,
        elapsed_ms=int((time.perf_counter() - state.started) * 1000),
        truncated=truncated or output.truncated,
    )


__all__ = [
    "CODE_FILENAME",
    "DENIED_NAMES",
    "SandboxPolicy",
    "SandboxResult",
    "SandboxTimeout",
    "SandboxViolation",
    "run_code",
    "validate",
]
