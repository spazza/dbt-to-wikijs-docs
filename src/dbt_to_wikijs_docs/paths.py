"""How a Wiki.js version spells the path a page is stored under."""

import re
import unicodedata
from enum import Enum

_SEPARATORS = re.compile(r"[\s_-]+")


class PathStyle(Enum):
    """The path a page ends up at, given the path it is saved with.

    Links between pages and the comparison with existing pages both need the
    stored path, so pages are rendered with it from the start.
    """

    # Wiki.js 2.x stores the path it is given
    VERBATIM = "verbatim"
    # Wiki.js 3.x lowercases the path and turns runs of spaces, underscores
    # and hyphens into one hyphen (normalizeNewPagePath in its helpers/common.ts)
    WIKIJS3 = "wikijs3"

    def apply(self, path: str) -> str:
        """Return the path Wiki.js stores for `path`."""
        if self is PathStyle.VERBATIM:
            return path
        path = _SEPARATORS.sub("-", path.strip()).strip("/").lower()
        path = unicodedata.normalize("NFC", path)
        return "/".join(segment.strip("-") for segment in path.split("/"))
