"""Tiny PEP 562 helper for packages whose exports are expensive to import.

The CLI imports every command module to build the Typer tree. Package
``__init__`` files used to pull in HTTP clients, databases and scrapers as a
side effect of ``from pkg.cli import app``. ``lazy_exports`` keeps the same
public attributes while importing each source module only when the attribute is
first touched.
"""

from __future__ import annotations

import importlib
from typing import Dict


def lazy_exports(namespace: Dict[str, object], mapping: Dict[str, str]) -> None:
    pkg_name = str(namespace.get("__name__", __name__))

    def __getattr__(name: str):
        module_name = mapping.get(name)
        if module_name is None:
            raise AttributeError(
                f"module {pkg_name!r} has no attribute {name!r}")
        module = importlib.import_module(module_name)
        value = getattr(module, name)
        namespace[name] = value
        return value

    namespace["__getattr__"] = __getattr__
    namespace["__dir__"] = lambda: sorted(set(namespace) | set(mapping))
