"""Which Wiki.js answers at a URL, and the client that talks to it."""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from dbt_to_wikijs_docs.errors import WikiJsError
from dbt_to_wikijs_docs.paths import PathStyle
from dbt_to_wikijs_docs.wikijs.http import (
    JsonApi,
    WikiJsHttpError,
    WikiJsResponseError,
)
from dbt_to_wikijs_docs.wikijs.v2 import WikiJsV2Client
from dbt_to_wikijs_docs.wikijs.v3 import WikiJsV3Client

SUPPORTED_MAJORS = (2, 3)
_V2_VERSION = "{ system { info { currentVersion } } }"
_V3_SPEC_TITLE = "Wiki.js API"


@dataclass(frozen=True)
class WikiJsVersion:
    """A Wiki.js major version, and the exact version when it is known."""

    major: int
    exact: str | None = None
    # how the version was found: "detected" or "configured"
    source: str = "detected"

    def __str__(self) -> str:
        """Return e.g. "Wiki.js 3.11.0" or "Wiki.js 2.x"."""
        return f"Wiki.js {self.exact or f'{self.major}.x'}"

    @property
    def path_style(self) -> PathStyle:
        """How this version stores page paths."""
        return PathStyle.WIKIJS3 if self.major >= 3 else PathStyle.VERBATIM  # noqa: PLR2004


def detect_version(api: JsonApi) -> WikiJsVersion:
    """Ask the Wiki.js behind `api` which version it is.

    Wiki.js 3.x publishes its OpenAPI description, version included, at
    /_api/json to anyone. Wiki.js 2.x has a GraphQL endpoint,
    which only tells the version to an API key holding manage:system.
    """
    version = _probe_v3(api) or _probe_v2(api)
    if version is None:
        msg = (
            f"No Wiki.js 2.x or 3.x answers at {api.url}: neither "
            f"{api.url}/_api/json nor {api.url}/graphql is a Wiki.js API"
        )
        raise WikiJsError(msg)
    if version.major not in SUPPORTED_MAJORS:
        msg = f"{version} is not supported (supported: 2.x and 3.x)"
        raise WikiJsError(msg)
    return version


def _probe_v3(api: JsonApi) -> WikiJsVersion | None:
    try:
        # public, and refused to a personal access token: ask without it
        spec = api.request("GET", "/_api/json", authenticated=False)
    except (WikiJsHttpError, WikiJsResponseError):
        return None
    info = spec.get("info") if isinstance(spec, Mapping) else None
    if not isinstance(info, Mapping) or info.get("title") != _V3_SPEC_TITLE:
        return None
    exact = str(info.get("version") or "") or None
    return WikiJsVersion(_major_of(exact, default=3), exact)


def _probe_v2(api: JsonApi) -> WikiJsVersion | None:
    try:
        payload = api.request("POST", "/graphql", body={"query": _V2_VERSION})
    except (WikiJsHttpError, WikiJsResponseError):
        return None
    if not isinstance(payload, Mapping) or not (
        "data" in payload or "errors" in payload
    ):
        return None
    # without manage:system the field is null and an error says why
    exact = _dig(payload, "data", "system", "info", "currentVersion")
    exact = str(exact) if exact else None
    return WikiJsVersion(_major_of(exact, default=2), exact)


def _major_of(version: str | None, *, default: int) -> int:
    match = re.match(r"v?(\d+)\.", version or "")
    return int(match.group(1)) if match else default


def _dig(value: Any, *keys: str) -> Any:  # noqa: ANN401 - walks untyped JSON
    for key in keys:
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


@dataclass(frozen=True)
class Connection:
    """A client for the Wiki.js at a URL, and the version it speaks to."""

    client: WikiJsV2Client | WikiJsV3Client
    version: WikiJsVersion


def connect(  # noqa: PLR0913 - every option of the connection, by keyword
    url: str,
    api_key: str,
    *,
    user_agent: str,
    version: str = "auto",
    site: str = "current",
    timeout: float = 60,
) -> Connection:
    """Connect to the Wiki.js at `url` with the client matching its version.

    `version` is "auto" to ask Wiki.js, or "2" / "3" to skip the detection;
    `site` only matters for 3.x (an ID, a hostname, or "current").
    """
    api = JsonApi(url, api_key, user_agent=user_agent, timeout=timeout)
    if version == "auto":
        found = detect_version(api)
    else:
        found = WikiJsVersion(int(version), source="configured")
    client: WikiJsV2Client | WikiJsV3Client = (
        WikiJsV3Client(api, site=site) if found.major >= 3 else WikiJsV2Client(api)  # noqa: PLR2004
    )
    return Connection(client, found)
