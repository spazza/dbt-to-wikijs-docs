"""Tests of the Wiki.js clients and of the version detection, over a fake server."""

import io
import json
import urllib.error
import urllib.parse
import urllib.request
from email.message import Message
from typing import Any

import pytest

from dbt_to_wikijs_docs import Page, WikiDialect, WikiJsError
from dbt_to_wikijs_docs.wikijs import (
    JsonApi,
    WikiJsV2Client,
    WikiJsV3Client,
    WikiJsVersion,
    WikiPage,
    connect,
    detect_version,
)

URL = "https://wiki.example.com"
SITE = "0b6a4c2e-0000-4000-8000-000000000001"
V3_SPEC = {"openapi": "3.1.0", "info": {"title": "Wiki.js API", "version": "3.11.0"}}
NOT_FOUND = (404, {"ok": False, "statusCode": 404, "message": "Not Found"})


class FakeWikiJs:
    """An opener answering each (method, path) with queued (status, body) replies.

    A body is JSON unless it is a string; the last reply of a route repeats.
    """

    def __init__(self, routes: dict[tuple[str, str], list[tuple[int, Any]]]) -> None:
        """Answer the requests listed in `routes`; anything else is a 404."""
        self.routes = routes
        self.requests: list[tuple[str, str, dict[str, str], Any]] = []

    def __call__(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        """Answer `request` like urllib.request.urlopen."""
        assert timeout > 0
        url = urllib.parse.urlsplit(request.full_url)
        query = dict(urllib.parse.parse_qsl(url.query))
        body = json.loads(request.data) if request.data else None  # type: ignore[arg-type]
        method = request.get_method()
        self.requests.append((method, url.path, query, body))
        # the OpenAPI description refuses a personal access token: sent without
        public = url.path == "/_api/json"
        expected = None if public else "Bearer key"
        assert request.get_header("Authorization") == expected

        replies = self.routes.get((method, url.path), [NOT_FOUND])
        status, payload = replies.pop(0) if len(replies) > 1 else replies[0]
        raw = (payload if isinstance(payload, str) else json.dumps(payload)).encode()
        if status >= 400:  # noqa: PLR2004
            headers = Message()
            if status == 429:  # noqa: PLR2004
                headers["Retry-After"] = "120"
            raise urllib.error.HTTPError(
                request.full_url, status, "error", headers, io.BytesIO(raw)
            )
        return io.BytesIO(raw)

    def paths(self) -> list[tuple[str, str]]:
        """Return the method and path of every request, in order."""
        return [(method, path) for method, path, _, _ in self.requests]


def api(server: FakeWikiJs) -> JsonApi:
    """Return a JsonApi talking to `server`."""
    return JsonApi(URL, "key", user_agent="test", opener=server)


def v3_client(
    server: FakeWikiJs, sleeps: list[float] | None = None, render: str = "local"
) -> WikiJsV3Client:
    """Return a 3.x client on `server`, whose site is SITE."""
    server.routes.setdefault(("GET", "/_api/sites/current"), [(200, {"id": SITE})])
    record = sleeps if sleeps is not None else []
    return WikiJsV3Client(api(server), render=render, sleep=record.append)


# --- path styles ---


@pytest.mark.parametrize(
    ("path", "stored"),
    [
        ("team/dm/dim_shops", "team/dm/dim-shops"),
        ("/Team/My  Page__x-/", "team/my-page-x"),
        ("dm/_private_", "dm/private"),
        ("dm/fct-sales", "dm/fct-sales"),
    ],
)
def test_wikijs3_dialect(path: str, stored: str) -> None:
    """Wiki.js 3.x lowercases and hyphenates; 2.x keeps the path as given."""
    assert WikiDialect.WIKIJS3.page_path(path) == stored
    assert WikiDialect.WIKIJS2.page_path(path) == path


# --- version detection ---


def test_detects_wikijs3_from_its_openapi_description() -> None:
    """3.x tells its version at /_api/json; GraphQL is never asked."""
    server = FakeWikiJs({("GET", "/_api/json"): [(200, V3_SPEC)]})

    assert detect_version(api(server)) == WikiJsVersion(3, "3.11.0")
    assert server.paths() == [("GET", "/_api/json")]


def test_detects_wikijs2_with_its_version() -> None:
    """2.x answers /_api/json with its web app, and its version on GraphQL."""
    server = FakeWikiJs(
        {
            ("GET", "/_api/json"): [(200, "<!DOCTYPE html><html></html>")],
            ("POST", "/graphql"): [
                (200, {"data": {"system": {"info": {"currentVersion": "2.5.315"}}}})
            ],
        }
    )

    version = detect_version(api(server))

    assert version == WikiJsVersion(2, "2.5.315")
    assert str(version) == "Wiki.js 2.5.315"
    assert version.dialect is WikiDialect.WIKIJS2


def test_detects_wikijs2_without_manage_system() -> None:
    """A key without manage:system still identifies 2.x, without the exact version."""
    forbidden = {
        "data": {"system": {"info": {"currentVersion": None}}},
        "errors": [{"message": "Forbidden"}],
    }
    server = FakeWikiJs({("POST", "/graphql"): [(200, forbidden)]})

    version = detect_version(api(server))

    assert version == WikiJsVersion(2)
    assert str(version) == "Wiki.js 2.x"


def test_detection_fails_without_wikijs() -> None:
    """Something else at the URL is an error naming both endpoints."""
    with pytest.raises(WikiJsError, match=r"No Wiki\.js 2\.x or 3\.x answers"):
        detect_version(api(FakeWikiJs({})))


def test_connect_picks_the_client(monkeypatch: pytest.MonkeyPatch) -> None:
    """connect() detects the version, or trusts the configured one."""
    server = FakeWikiJs({("GET", "/_api/json"): [(200, V3_SPEC)]})
    monkeypatch.setattr(urllib.request, "urlopen", server)

    detected = connect(URL, "key", user_agent="test")
    configured = connect(URL, "key", user_agent="test", version="2")

    assert isinstance(detected.client, WikiJsV3Client)
    assert detected.version.dialect is WikiDialect.WIKIJS3
    assert isinstance(configured.client, WikiJsV2Client)
    assert configured.version == WikiJsVersion(2, source="configured")
    assert server.paths() == [("GET", "/_api/json")]


# --- Wiki.js 2.x ---


def test_v2_lists_only_the_section() -> None:
    """2.x lists the whole locale; only the pages at or under the prefix are kept."""
    listed = [
        {"id": 1, "path": "dm", "tags": ["t"]},
        {"id": 2, "path": "dm/a", "tags": None},
        {"id": 3, "path": "dm-old/a", "tags": []},
        {"id": 4, "path": "home", "tags": []},
    ]
    server = FakeWikiJs(
        {("POST", "/graphql"): [(200, {"data": {"pages": {"list": listed}}})]}
    )

    pages = WikiJsV2Client(api(server)).list_pages("en", "dm")

    assert pages == {"dm": WikiPage(1, "dm", ("t",)), "dm/a": WikiPage(2, "dm/a")}


# --- Wiki.js 3.x ---


def test_v3_lists_the_prefix_page_and_the_pages_under_it() -> None:
    """The prefix page is in its parent folder, the others in the prefix folder."""
    tree = f"/_api/sites/{SITE}/tree"
    server = FakeWikiJs(
        {
            ("GET", tree): [
                (
                    200,
                    [
                        {
                            "id": "p1",
                            "folderPath": "team",
                            "fileName": "dm",
                            "tags": [],
                        },
                        {"id": "x", "folderPath": "team", "fileName": "other"},
                    ],
                ),
                (
                    200,
                    [
                        {
                            "id": "p2",
                            "folderPath": "team/dm",
                            "fileName": "dim-shops",
                            "tags": ["dbt-generated"],
                        }
                    ],
                ),
            ]
        }
    )

    pages = v3_client(server).list_pages("en", "team/dm")

    assert pages == {
        "team/dm": WikiPage("p1", "team/dm"),
        "team/dm/dim-shops": WikiPage("p2", "team/dm/dim-shops", ("dbt-generated",)),
    }
    queries = [query for _, path, query, _ in server.requests if path == tree]
    assert queries == [
        {
            "types": "page",
            "locale": "en",
            "depth": "0",
            "limit": "1000",
            "offset": "0",
            "parentPath": "team",
        },
        {
            "types": "page",
            "locale": "en",
            "depth": "10",
            "limit": "1000",
            "offset": "0",
            "parentPath": "team/dm",
        },
    ]


def test_v3_create_sends_the_html() -> None:
    """By default a new page is published with its HTML; nothing asks the server."""
    pages = f"/_api/sites/{SITE}/pages"
    server = FakeWikiJs({("POST", pages): [(200, {"ok": True, "page": {"id": "x"}})]})

    v3_client(server).create_page(
        Page("dm/a", "A", "Desc", "Some **body**"), tags=["t"], locale="en"
    )

    assert server.paths()[1:] == [("POST", pages)]
    assert server.requests[1][3] == {
        "path": "dm/a",
        "title": "A",
        "description": "Desc",
        "content": "Some **body**",
        "render": "<p>Some <strong>body</strong></p>\n",
        "editor": "markdown",
        "locale": "en",
        "tags": ["t"],
        "publishState": "published",
    }


def test_v3_server_render_saves_then_renders() -> None:
    """With server rendering, a page is saved as Markdown, then queued to render."""
    pages = f"/_api/sites/{SITE}/pages"
    server = FakeWikiJs(
        {
            ("POST", pages): [(200, {"ok": True, "page": {"id": "new-id"}})],
            ("POST", f"{pages}/new-id/render"): [(202, {"ok": True})],
        }
    )

    v3_client(server, render="server").create_page(
        Page("dm/a", "A", "Desc", "body"), tags=["dbt-generated"], locale="en"
    )

    assert server.paths()[1:] == [("POST", pages), ("POST", f"{pages}/new-id/render")]
    assert server.requests[1][3] == {
        "path": "dm/a",
        "title": "A",
        "description": "Desc",
        "content": "body",
        "editor": "markdown",
        "locale": "en",
        "tags": ["dbt-generated"],
        "publishState": "published",
    }
    # no body, so no Content-Type: Wiki.js refuses an empty JSON body
    assert server.requests[2][3] is None


def test_v3_waits_for_the_render_rate_limit(caplog: pytest.LogCaptureFixture) -> None:
    """A 429 on render waits Retry-After seconds, warns once, and tries again."""
    page = f"/_api/sites/{SITE}/pages/p1"
    server = FakeWikiJs(
        {
            ("PATCH", page): [(200, {"ok": True})],
            ("POST", f"{page}/render"): [
                (429, {"message": "Too many render requests."}),
                (202, {"ok": True}),
            ],
        }
    )
    sleeps: list[float] = []

    v3_client(server, sleeps, render="server").update_page(
        "p1", Page("dm/a", "A", "", "b"), tags=[]
    )

    assert sleeps == [120]
    assert server.paths().count(("POST", f"{page}/render")) == len([429, 202])
    assert "manage:system" in caplog.text


def test_v3_render_without_puppeteer_explains() -> None:
    """A 503 on render says which extension to install."""
    page = f"/_api/sites/{SITE}/pages/p1"
    server = FakeWikiJs(
        {
            ("PATCH", page): [(200, {"ok": True})],
            ("POST", f"{page}/render"): [
                (503, {"message": "Rendering a page needs the Puppeteer extension"})
            ],
        }
    )

    with pytest.raises(WikiJsError, match="Install the Puppeteer extension"):
        v3_client(server, render="server").update_page(
            "p1", Page("dm/a", "A", "", "b"), tags=[]
        )


def test_v3_page_without_html_needs_saving() -> None:
    """A page saved but never rendered does not match, so the next run renders it."""
    page = f"/_api/sites/{SITE}/pages/p1"
    stored = {"path": "dm/a", "title": "A", "description": None, "content": "b"}
    server = FakeWikiJs(
        {
            ("GET", page): [
                (200, {**stored, "render": "<p>b</p>"}),
                (200, {**stored, "render": ""}),
            ]
        }
    )
    client = v3_client(server)

    rendered, blank = client.page_content("p1"), client.page_content("p1")

    assert rendered.matches(Page("dm/a", "A", "", "b"))
    assert not blank.matches(Page("dm/a", "A", "", "b"))
    assert server.requests[1][2] == {"withContent": "true"}


def test_v3_unknown_site() -> None:
    """A site that does not exist points at the `site` setting."""
    server = FakeWikiJs({("GET", "/_api/sites/docs.example.com"): [NOT_FOUND]})
    client = WikiJsV3Client(api(server), site="docs.example.com")

    with pytest.raises(WikiJsError, match="set `site` in the config"):
        client.list_pages("en", "dm")


def test_v3_api_key_instead_of_personal_token() -> None:
    """A 401 on a write says to use a personal access token."""
    refused = (
        401,
        {"message": "Saving a page requires a logged in user. API keys act for groups"},
    )
    server = FakeWikiJs({("POST", f"/_api/sites/{SITE}/pages"): [refused]})

    with pytest.raises(WikiJsError, match="personal access token with the pages:write"):
        v3_client(server).create_page(Page("dm/a", "A", "", "b"), tags=[], locale="en")
