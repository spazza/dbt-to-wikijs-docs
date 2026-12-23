"""Existing Wiki.js pages, as both clients describe them."""

from dataclasses import dataclass

from dbt_to_wikijs_docs.page import Page

# an integer in Wiki.js 2.x, a UUID in 3.x
PageId = int | str


@dataclass(frozen=True)
class WikiPage:
    """An existing page, as listed by Wiki.js."""

    id: PageId
    path: str
    tags: tuple[str, ...] = ()

    def has_tag(self, tag: str) -> bool:
        """Whether the page carries `tag`."""
        return tag in self.tags


@dataclass(frozen=True)
class WikiPageContent:
    """The editable part of an existing page."""

    title: str
    description: str
    content: str
    # Wiki.js 3.x: saved without the HTML readers see (the render failed),
    # so it must be saved again even if the source did not change
    needs_render: bool = False

    def matches(self, page: Page) -> bool:
        """Whether saving `page` would change nothing."""
        return not self.needs_render and (
            self.title,
            self.description,
            self.content,
        ) == (page.title, page.description, page.content)
