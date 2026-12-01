"""Selector schemas for the engines that ship with Jiro.

These are the current, known-good selectors. They are registered at startup so
``jiro heal --all`` has something to inspect; a scraper only becomes healable
once at least one sample page has been captured for it.
"""

from __future__ import annotations

from jiro.heal.registry import SchemaRegistry
from jiro.heal.types import FieldSelector, ScraperSchema


def _search_schema(
    name: str, container: str, title: str, snippet: str,
) -> ScraperSchema:
    return ScraperSchema(
        name=name,
        container=container,
        fields={
            "title": FieldSelector(title),
            "link": FieldSelector(title, attr="href"),
            "snippet": FieldSelector(snippet),
        },
    )


BUILTIN_SCHEMAS = (
    _search_schema("google", "div.MjjYud", "h3", ".VwiC3b"),
    _search_schema("bing", "li.b_algo", "h2 a", ".b_caption p"),
    _search_schema("duckduckgo", "div.result", "h2 a", ".result__snippet"),
    _search_schema(
        "brave", "div.snippet", "div.title a",
        "div.snippet-description, div.generic-snippet div.content"),
    ScraperSchema(
        name="amazon",
        container="div[data-component-type='s-search-result']",
        fields={
            "title": FieldSelector("h2 a span, h2 span"),
            "link": FieldSelector("h2 a[href]", attr="href"),
            "price": FieldSelector("span.a-price-whole"),
        },
    ),
)


def register_builtin_schemas(registry: SchemaRegistry) -> SchemaRegistry:
    for schema in BUILTIN_SCHEMAS:
        registry.register(schema)
    return registry


__all__ = ["BUILTIN_SCHEMAS", "register_builtin_schemas"]
