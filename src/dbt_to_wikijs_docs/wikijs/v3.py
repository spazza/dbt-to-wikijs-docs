"""Wiki.js 3.x client: the page operations the publisher needs, over REST.

Differences from 2.x that shape this client:

* pages belong to a site, found from the hostname of the URL by default;
* there is no flat page list: pages are listed by browsing the tree;
* the Markdown source is turned into HTML by the editor in the browser, so a
  page saved through the API needs its HTML from somewhere: rendered here
  (`render="local"`, see html.py) or by the server in a headless browser
  (`render="server"`), which needs the Puppeteer extension and is rate
  limited to 10 pages every 5 minutes per user without `manage:system`.
"""

import logging
import time
from collections.abc import Callable, Iterator
from typing import Any

from dbt_to_wikijs_docs.errors import WikiJsError
from dbt_to_wikijs_docs.page import Page
from dbt_to_wikijs_docs.wikijs.html import MarkdownToHtml
from dbt_to_wikijs_docs.wikijs.http import JsonApi, WikiJsHttpError
from dbt_to_wikijs_docs.wikijs.pages import PageId, WikiPage, WikiPageContent

logger = logging.getLogger(__name__)

_TREE_PAGE_SIZE = 1000  # the maximum the tree accepts
_TREE_MAX_DEPTH = 10  # same
_RENDER_RETRY_SECONDS = 60  # when a 429 does not say how long to wait
# who turns a page's Markdown into the HTML readers see
RENDER_MODES = ("local", "server")
_HTTP_UNAUTHORIZED = 401
_HTTP_TOO_MANY_REQUESTS = 429
_HTTP_SERVICE_UNAVAILABLE = 503


class WikiJsV3Client:
    """Reads and writes the pages of one site through the Wiki.js 3.x REST API.

    Wiki.js 3.x only saves pages for a user, so the key must be a personal
    access token with the `pages:write` scope, not an API key (API keys act
    for groups). The user needs to read the source of, write and delete pages
    and assign tags under the path prefix.

    With `render="server"`, rendering is rate limited to 10 pages every 5
    minutes unless the user holds `manage:system`; the client waits when it
    hits the limit.
    """

    def __init__(
        self,
        api: JsonApi,
        *,
        site: str = "current",
        render: str = "local",
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        """Work on `site`: an ID, a hostname, or "current" for the URL's hostname.

        `render` is "local" to send the HTML along with each page, or
        "server" to have Wiki.js render it.
        """
        if render not in RENDER_MODES:
            msg = f"render must be one of {', '.join(RENDER_MODES)}, not {render!r}"
            raise ValueError(msg)
        self._api = api
        self._site = site
        self._html = MarkdownToHtml() if render == "local" else None
        self._site_id: str | None = None
        self._sleep = sleep
        self._warned_rate_limit = False

    @property
    def site_id(self) -> str:
        """The UUID of the site, looked up on first use."""
        if self._site_id is None:
            try:
                site = self._request("GET", f"/_api/sites/{self._site}")
            except WikiJsHttpError as error:
                msg = (
                    f"Wiki.js has no site '{self._site}' ({error}); "
                    "set `site` in the config to its hostname or ID"
                )
                raise WikiJsError(msg) from None
            self._site_id = str(site["id"])
        return self._site_id

    def list_pages(self, locale: str, prefix: str) -> dict[str, WikiPage]:
        """Return the pages of the locale at or under `prefix`, keyed by path."""
        parent, _, name = prefix.rpartition("/")
        # the page at the prefix is a file of the parent folder...
        entries = [
            entry
            for entry in self._tree(parent, locale, depth=0)
            if entry["fileName"] == name
        ]
        # ...and the pages under it are in the prefix folder and its subfolders
        entries += self._tree(prefix, locale, depth=_TREE_MAX_DEPTH)
        pages = {}
        for entry in entries:
            folder = entry.get("folderPath") or ""
            path = f"{folder}/{entry['fileName']}" if folder else entry["fileName"]
            pages[path] = WikiPage(
                id=entry["id"], path=path, tags=tuple(entry.get("tags") or ())
            )
        return pages

    def page_content(self, page_id: PageId) -> WikiPageContent:
        """Return the title, description and content of a page."""
        page = self._request(
            "GET",
            f"/_api/sites/{self.site_id}/pages/{page_id}",
            query={"withContent": True},
        )
        if "content" not in page:
            msg = (
                f"Wiki.js does not let the API key read the source of {page['path']} "
                "(read:source)"
            )
            raise WikiJsError(msg)
        return WikiPageContent(
            title=page["title"],
            description=page.get("description") or "",
            content=page["content"],
            needs_render=not page.get("render"),
        )

    def create_page(self, page: Page, *, tags: list[str], locale: str) -> None:
        """Create `page`, published, with its HTML."""
        result = self._request(
            "POST",
            f"/_api/sites/{self.site_id}/pages",
            body={
                "path": page.path,
                "locale": locale,
                "editor": "markdown",
                **self._fields(page, tags),
            },
        )
        self._render(result["page"]["id"], page.path)

    def update_page(self, page_id: PageId, page: Page, *, tags: list[str]) -> None:
        """Replace the title, description, content, tags and HTML of a page."""
        self._request(
            "PATCH",
            f"/_api/sites/{self.site_id}/pages/{page_id}",
            body=self._fields(page, tags),
        )
        self._render(page_id, page.path)

    def delete_page(self, page: WikiPage) -> None:
        """Delete a page."""
        self._request("DELETE", f"/_api/sites/{self.site_id}/pages/{page.id}")

    def _fields(self, page: Page, tags: list[str]) -> dict[str, Any]:
        """Return the fields both a creation and an update set."""
        fields: dict[str, Any] = {
            "title": page.title,
            "description": page.description,
            "content": page.content,
            "tags": tags,
            "publishState": "published",
        }
        if self._html is not None:
            fields["render"] = self._html.render(page.content)
        return fields

    def _request(self, method: str, path: str, **options: Any) -> Any:  # noqa: ANN401 - JSON
        try:
            return self._api.request(method, path, **options)
        except WikiJsHttpError as error:
            if error.status != _HTTP_UNAUTHORIZED:
                raise
            msg = (
                "Wiki.js 3.x only saves pages for a user: set WIKIJS_API_KEY to a "
                "personal access token with the pages:write scope, not an API key "
                f"({error})"
            )
            raise WikiJsError(msg) from None

    def _tree(self, folder: str, locale: str, *, depth: int) -> list[dict[str, Any]]:
        return list(self._tree_pages(folder, locale, depth))

    def _tree_pages(
        self, folder: str, locale: str, depth: int
    ) -> Iterator[dict[str, Any]]:
        offset = 0
        while True:
            query: dict[str, str | int] = {
                "types": "page",
                "locale": locale,
                "depth": depth,
                "limit": _TREE_PAGE_SIZE,
                "offset": offset,
            }
            if folder:
                query["parentPath"] = folder
            entries = self._request(
                "GET", f"/_api/sites/{self.site_id}/tree", query=query
            )
            yield from entries
            if len(entries) < _TREE_PAGE_SIZE:
                return
            offset += _TREE_PAGE_SIZE

    def _render(self, page_id: PageId, path: str) -> None:
        """With server rendering, queue the page to be rendered from its source."""
        if self._html is not None:
            return
        while (wait := self._try_render(page_id, path)) is not None:
            self._wait(wait)

    def _try_render(self, page_id: PageId, path: str) -> int | None:
        """Queue a render; return the seconds to wait first when rate limited."""
        try:
            self._request("POST", f"/_api/sites/{self.site_id}/pages/{page_id}/render")
        except WikiJsHttpError as error:
            if error.status == _HTTP_SERVICE_UNAVAILABLE:
                msg = (
                    f"{path} is saved, but Wiki.js cannot render it, so readers "
                    "see an empty page. Install the Puppeteer extension "
                    "(Administration > Extensions) and run again (pages saved "
                    "without HTML are rendered on the next run), or set "
                    f'render = "local". ({error})'
                )
                raise WikiJsError(msg) from None
            if error.status != _HTTP_TOO_MANY_REQUESTS:
                raise
            return error.retry_after or _RENDER_RETRY_SECONDS
        return None

    def _wait(self, seconds: int) -> None:
        if not self._warned_rate_limit:
            self._warned_rate_limit = True
            logger.warning(
                "Wiki.js renders at most 10 pages every 5 minutes for an API key "
                "without manage:system; waiting for it between pages"
            )
        logger.info("waiting %ds for the Wiki.js render limit", seconds)
        self._sleep(seconds)
