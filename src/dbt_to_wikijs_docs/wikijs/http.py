"""JSON over HTTP, shared by the Wiki.js 2.x and 3.x clients."""

import json
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Mapping
from typing import Any, BinaryIO

from dbt_to_wikijs_docs.errors import WikiJsError

_SCHEMES = ("http", "https")

Opener = Callable[..., BinaryIO]


class WikiJsHttpError(WikiJsError):
    """Wiki.js answered with an HTTP error status."""

    def __init__(self, status: int, message: str, retry_after: int | None) -> None:
        """Record the status and, for 429 and 503, when to try again."""
        super().__init__(f"Wiki.js HTTP {status}: {message}")
        self.status = status
        self.retry_after = retry_after


class WikiJsResponseError(WikiJsError):
    """Wiki.js answered, but not with JSON: often not the API that was expected."""


class JsonApi:
    """Sends JSON requests to one Wiki.js, authenticated with an API key."""

    def __init__(
        self,
        url: str,
        api_key: str,
        *,
        user_agent: str,
        timeout: float = 60,
        opener: Opener | None = None,
    ) -> None:
        """Talk to the Wiki.js at `url` (http or https); `opener` is for tests."""
        if urllib.parse.urlsplit(url).scheme not in _SCHEMES:
            msg = f"Wiki.js URL must start with http:// or https://: {url}"
            raise WikiJsError(msg)
        self.url = url.rstrip("/")
        self._api_key = api_key
        # Cloudflare's Browser Integrity Check rejects urllib's default
        # "Python-urllib/3.x" signature (HTTP 403, error code 1010)
        self._user_agent = user_agent
        self._timeout = timeout
        self._open = opener

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        query: Mapping[str, str | int | bool] | None = None,
        authenticated: bool = True,
    ) -> Any:  # noqa: ANN401 - whatever JSON the endpoint returns
        """Send a request to `path` and return its decoded JSON (None when empty).

        `authenticated=False` leaves the key out, for public endpoints that
        would refuse it (Wiki.js 3.x refuses a personal access token on every
        route that does not declare a token scope, public or not).
        """
        url = self.url + path
        if query:
            url += "?" + urllib.parse.urlencode(
                {
                    key: str(value).lower() if isinstance(value, bool) else value
                    for key, value in query.items()
                }
            )
        headers = {
            "Accept": "application/json",
            "User-Agent": self._user_agent,
        }
        if authenticated:
            headers["Authorization"] = f"Bearer {self._api_key}"
        data = None
        if body is not None:
            # only with a body: Wiki.js 3.x refuses an empty JSON body
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode()
        request = urllib.request.Request(  # noqa: S310 - scheme checked in __init__
            url, data=data, headers=headers, method=method
        )
        try:
            opener = self._open or urllib.request.urlopen
            with opener(request, timeout=self._timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as error:
            raise _http_error(error) from None
        except urllib.error.URLError as error:
            msg = f"Cannot reach Wiki.js at {self.url}: {error.reason}"
            raise WikiJsError(msg) from None
        if not raw.strip():
            return None
        try:
            return json.loads(raw)
        except ValueError:
            msg = f"Wiki.js answered {method} {path} with something other than JSON"
            raise WikiJsResponseError(msg) from None


def _http_error(error: urllib.error.HTTPError) -> WikiJsHttpError:
    """Turn an HTTP error into a message, using the JSON `message` when there is one."""
    body = error.read().decode(errors="replace")
    message = body[:500]
    try:
        payload = json.loads(body)
    except ValueError:
        pass
    else:
        if isinstance(payload, dict) and payload.get("message"):
            message = str(payload["message"])
    retry_after = error.headers.get("Retry-After") if error.headers else None
    return WikiJsHttpError(
        error.code,
        message,
        int(retry_after) if retry_after and retry_after.isdigit() else None,
    )
