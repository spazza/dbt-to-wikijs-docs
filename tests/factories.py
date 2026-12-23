"""Builders of fake dbt artifacts."""

import json
from pathlib import Path
from typing import Any

from dbt_to_wikijs_docs import Page
from dbt_to_wikijs_docs.wikijs import PageId, WikiPage, WikiPageContent

Node = dict[str, Any]


def model_node(name: str, path: str, description: str = "", **fields: object) -> Node:
    """Build a manifest model node; `meta` goes to `config.meta`, the rest as is."""
    node: Node = {
        "unique_id": f"model.shop.{name}",
        "resource_type": "model",
        "name": name,
        "original_file_path": path,
        "schema": "marts",
        "alias": None,
        "description": description,
        "config": {"meta": fields.pop("meta", {})},
        "meta": {},
        "columns": {},
    }
    node.update(fields)
    return node


def data_test_node(
    model_name: str,
    name: str,
    column: str | None = None,
    kwargs: dict[str, object] | None = None,
    where: str | None = None,
) -> Node:
    """Build a manifest node of a generic test attached to `model_name`."""
    return {
        "resource_type": "test",
        "attached_node": f"model.shop.{model_name}",
        "column_name": column,
        "test_metadata": {"name": name, "kwargs": kwargs or {}},
        "config": {"where": where} if where else {},
    }


def write_project(
    root: Path,
    nodes: dict[str, Node],
    catalog: dict[str, Node] | None = None,
    pyproject: str | None = None,
) -> Path:
    """Write target/manifest.json, and catalog.json and pyproject.toml if given."""
    target = root / "target"
    target.mkdir(parents=True)
    (target / "manifest.json").write_text(json.dumps({"nodes": nodes}))
    if catalog is not None:
        (target / "catalog.json").write_text(json.dumps({"nodes": catalog}))
    if pyproject is not None:
        (root / "pyproject.toml").write_text(pyproject)
    return target


class FakeWikiPageStore:
    """In-memory WikiPageStore that records every call."""

    def __init__(self, pages: list[tuple[WikiPage, WikiPageContent]]) -> None:
        """Hold the existing `pages`."""
        self.pages = pages
        self.calls: list[tuple[object, ...]] = []

    def list_pages(self, locale: str, prefix: str) -> dict[str, WikiPage]:
        """Return the existing pages by path."""
        self.calls.append(("list", locale, prefix))
        return {page.path: page for page, _ in self.pages}

    def page_content(self, page_id: PageId) -> WikiPageContent:
        """Return the content of an existing page."""
        return next(content for page, content in self.pages if page.id == page_id)

    def create_page(self, page: Page, *, tags: list[str], locale: str) -> None:
        """Record a creation."""
        self.calls.append(("create", page.path, tuple(tags), locale))

    def update_page(self, page_id: PageId, page: Page, *, tags: list[str]) -> None:
        """Record an update."""
        self.calls.append(("update", page_id, page.path, tuple(tags)))

    def delete_page(self, page: WikiPage) -> None:
        """Record a deletion."""
        self.calls.append(("delete", page.id, page.path))
