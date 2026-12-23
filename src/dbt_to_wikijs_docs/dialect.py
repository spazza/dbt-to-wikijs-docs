"""What differs between Wiki.js versions in the Markdown the pages are written in."""

import re
import unicodedata
from enum import Enum

_SEPARATORS = re.compile(r"[\s_-]+")


class WikiDialect(Enum):
    """The Wiki.js version a page is written for: its paths and its diagrams.

    Pages are rendered for one dialect from the start, because links between
    pages and the comparison with existing pages both need the stored paths.
    """

    WIKIJS2 = "wikijs2"
    WIKIJS3 = "wikijs3"

    @classmethod
    def for_major(cls, major: int) -> "WikiDialect":
        """Return the dialect of a Wiki.js major version."""
        return cls.WIKIJS3 if major >= 3 else cls.WIKIJS2  # noqa: PLR2004

    def page_path(self, path: str) -> str:
        """Return the path Wiki.js stores for a page saved at `path`.

        2.x stores the path it is given. 3.x lowercases it and turns runs of
        spaces, underscores and hyphens into one hyphen (normalizeNewPagePath
        in its helpers/common.ts).
        """
        if self is WikiDialect.WIKIJS2:
            return path
        path = _SEPARATORS.sub("-", path.strip()).strip("/").lower()
        path = unicodedata.normalize("NFC", path)
        return "/".join(segment.strip("-") for segment in path.split("/"))

    def diagram(self, mermaid: str) -> str:
        """Return the Markdown block drawing the Mermaid diagram `mermaid`.

        2.x draws any mermaid code block. 3.x only draws one inside a
        `block-diagram` block, and shows a bare fence as an undrawn source.
        """
        fence = f"```mermaid\n{mermaid}\n```"
        if self is WikiDialect.WIKIJS2:
            return fence
        return f"::block-diagram\n{fence}\n::"
