"""Wiki.js 2.x client: the page operations the publisher needs, over GraphQL."""

from collections.abc import Mapping
from typing import Any

from dbt_to_wikijs_docs.errors import WikiJsError
from dbt_to_wikijs_docs.page import Page
from dbt_to_wikijs_docs.wikijs.http import JsonApi
from dbt_to_wikijs_docs.wikijs.pages import PageId, WikiPage, WikiPageContent

_LIST_PAGES = """
query ($locale: String) {
  pages { list(locale: $locale, limit: 100000) { id path tags } } }"""

_PAGE_CONTENT = """
query ($id: Int!) {
  pages { single(id: $id) { content title description } } }"""

_CREATE_PAGE = """
mutation ($content: String!, $description: String!, $path: String!, $title: String!,
          $tags: [String]!, $locale: String!) {
  pages { create(content: $content, description: $description, editor: "markdown",
                 isPublished: true, isPrivate: false, locale: $locale, path: $path,
                 tags: $tags, title: $title) {
    responseResult { succeeded errorCode slug message } } } }"""

_UPDATE_PAGE = """
mutation ($id: Int!, $content: String!, $description: String!, $title: String!,
          $tags: [String]!) {
  pages { update(id: $id, content: $content, description: $description,
                 editor: "markdown", isPublished: true, tags: $tags, title: $title) {
    responseResult { succeeded errorCode slug message } } } }"""

_DELETE_PAGE = """
mutation ($id: Int!) {
  pages { delete(id: $id) {
    responseResult { succeeded errorCode slug message } } } }"""


class WikiJsV2Client:
    """Reads and writes pages through the Wiki.js 2.x GraphQL API.

    The API key needs read and write access to the pages it touches
    (Wiki.js: Administration > API Access).
    """

    def __init__(self, api: JsonApi) -> None:
        """Send the requests through `api`."""
        self._api = api

    def list_pages(self, locale: str, prefix: str) -> dict[str, WikiPage]:
        """Return the pages of the locale at or under `prefix`, keyed by path."""
        data = self._execute(_LIST_PAGES, {"locale": locale})
        return {
            page["path"]: WikiPage(
                id=page["id"], path=page["path"], tags=tuple(page.get("tags") or ())
            )
            for page in data["pages"]["list"]
            if page["path"] == prefix or page["path"].startswith(prefix + "/")
        }

    def page_content(self, page_id: PageId) -> WikiPageContent:
        """Return the title, description and content of a page."""
        page = self._execute(_PAGE_CONTENT, {"id": page_id})["pages"]["single"]
        return WikiPageContent(
            title=page["title"],
            description=page["description"],
            content=page["content"],
        )

    def create_page(self, page: Page, *, tags: list[str], locale: str) -> None:
        """Create `page`, published and public."""
        data = self._execute(
            _CREATE_PAGE,
            {
                "path": page.path,
                "title": page.title,
                "description": page.description,
                "content": page.content,
                "tags": tags,
                "locale": locale,
            },
        )
        self._check(data["pages"]["create"], "create", page.path)

    def update_page(self, page_id: PageId, page: Page, *, tags: list[str]) -> None:
        """Replace the title, description, content and tags of a page."""
        data = self._execute(
            _UPDATE_PAGE,
            {
                "id": page_id,
                "title": page.title,
                "description": page.description,
                "content": page.content,
                "tags": tags,
            },
        )
        self._check(data["pages"]["update"], "update", page.path)

    def delete_page(self, page: WikiPage) -> None:
        """Delete a page."""
        data = self._execute(_DELETE_PAGE, {"id": page.id})
        self._check(data["pages"]["delete"], "delete", page.path)

    def _execute(self, query: str, variables: Mapping[str, Any]) -> dict[str, Any]:
        payload = self._api.request(
            "POST", "/graphql", body={"query": query, "variables": variables}
        )
        if payload.get("errors"):
            msg = f"Wiki.js GraphQL error: {payload['errors']}"
            raise WikiJsError(msg)
        data: dict[str, Any] = payload["data"]
        return data

    @staticmethod
    def _check(result: Mapping[str, Any], action: str, path: str) -> None:
        status = result["responseResult"]
        if not status["succeeded"]:
            msg = (
                f"Wiki.js refused to {action} {path}: "
                f"{status['message']} ({status['errorCode']})"
            )
            raise WikiJsError(msg)
