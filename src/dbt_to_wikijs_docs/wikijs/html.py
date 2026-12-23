"""The HTML Wiki.js 3.x shows for a Markdown page, rendered here instead of by Wiki.js.

Wiki.js 3.x turns Markdown into HTML in the browser editor, with markdown-it.
A page saved through the API needs that HTML too: either the server renders
it in a headless browser (rate limited, and needs the Puppeteer extension) or
the client sends it. This module is the second way, using markdown-it-py (the
Python port of markdown-it) set up like the Wiki.js markdown editor's
defaults, for the Markdown the generated pages contain:

* `allowHTML`, `lineBreaks` and `linkify` on, `typographer` off;
* `{.class}` alone on the last line of a block, as markdown-it-attrs reads it:
  `> text` then `{.is-info}` gives `<blockquote class="is-info">`;
* `::block-name` ... `::` blocks (MDC syntax), as `<block-name>` elements;
* diagram fences left as source in `<pre class="codeblock-mermaid">`, which
  the `<block-diagram>` around them draws in the reader's browser;
* `is-external-link` on links leaving the wiki.

The server still sanitizes the HTML, adds heading anchors and derives the
table of contents and search text from it. Opening the page in the editor and
saving it replaces this HTML with the editor's own.
"""

import re
from collections.abc import Sequence
from typing import Any

from markdown_it import MarkdownIt
from markdown_it.common.utils import escapeHtml
from markdown_it.rules_block import StateBlock
from markdown_it.rules_core import StateCore
from markdown_it.token import Token

# the fence languages Wiki.js 3.x leaves as source for a block to draw
DIAGRAM_LANGUAGES = ("abc", "kroki", "mermaid", "plantuml", "wavedrom")

_MDC_OPEN = re.compile(r"^::([a-z][a-z0-9-]*)\s*$")
_MDC_CLOSE = re.compile(r"^::\s*$")
_CURLY_LINE = re.compile(r"^\{([^{}]+)\}\s*$")
_EXTERNAL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|//)", re.IGNORECASE)
# the attributes Wiki.js lets markdown-it-attrs set
_ALLOWED_ATTRIBUTES = ("id", "class", "target")
_CODE_INDENT = 4


class MarkdownToHtml:
    """Renders Markdown to the HTML the Wiki.js 3.x markdown editor would store."""

    def __init__(self) -> None:
        """Set markdown-it up like the Wiki.js markdown editor's defaults."""
        self._md = (
            MarkdownIt(
                "commonmark",
                {
                    "html": True,
                    "xhtmlOut": False,
                    "breaks": True,
                    "linkify": True,
                    "typographer": False,
                },
            )
            .enable(["table", "strikethrough", "linkify"])
            .use(_mdc_blocks)
            .use(_attributes_on_last_line)
        )
        self._md.add_render_rule("fence", _render_fence)
        self._md.add_render_rule("link_open", _render_link_open)

    def render(self, markdown: str) -> str:
        """Return the HTML of `markdown`."""
        return self._md.render(markdown)


def _mdc_blocks(md: MarkdownIt) -> None:
    """`::name` ... `::` as a `<name>` element around the Markdown between."""
    md.block.ruler.before(
        "fence", "mdc_block", _mdc_block, {"alt": ["paragraph", "blockquote"]}
    )


def _line(state: StateBlock, line: int) -> str:
    start = state.bMarks[line] + state.tShift[line]
    return state.src[start : state.eMarks[line]]


def _mdc_block(state: StateBlock, start: int, end: int, silent: bool) -> bool:  # noqa: FBT001 - markdown-it's rule signature
    if state.sCount[start] - state.blkIndent >= _CODE_INDENT:
        return False
    opening = _MDC_OPEN.match(_line(state, start))
    if opening is None:
        return False
    close = start + 1
    while close < end and not (
        _MDC_CLOSE.match(_line(state, close))
        and state.sCount[close] <= state.sCount[start]
    ):
        close += 1
    if close >= end:  # not closed: not a block
        return False
    if silent:
        return True

    name = opening.group(1)
    old_parent, old_max = state.parentType, state.lineMax
    state.parentType = "mdc"  # type: ignore[assignment]
    state.lineMax = close
    token = state.push("mdc_block_open", name, 1)
    token.block, token.markup, token.map = True, "::", [start, close + 1]
    state.md.block.tokenize(state, start + 1, close)
    token = state.push("mdc_block_close", name, -1)
    token.block, token.markup = True, "::"
    state.parentType, state.lineMax = old_parent, old_max
    state.line = close + 1
    return True


def _attributes_on_last_line(md: MarkdownIt) -> None:
    """Read `{.a #b}` alone on the last line of a paragraph as attributes.

    As markdown-it-attrs does: on the outermost block that the paragraph
    ends, so on the blockquote when the paragraph is its last.
    """
    md.core.ruler.after("inline", "attributes_on_last_line", _apply_last_line)


def _apply_last_line(state: StateCore) -> None:
    tokens = state.tokens
    for index, token in enumerate(tokens):
        children = token.children or []
        if token.type != "inline" or len(children) < 2:  # noqa: PLR2004
            continue
        *_, before, last = children
        curly = _CURLY_LINE.match(last.content) if last.type == "text" else None
        if before.type not in ("softbreak", "hardbreak") or curly is None:
            continue
        attributes = _parse_attributes(curly.group(1))
        if not attributes:
            continue
        token.children = children[:-2]
        token.content = token.content.rsplit("\n", 1)[0]
        closing = index + 1
        while closing + 1 < len(tokens) and tokens[closing + 1].nesting == -1:
            closing += 1
        target = _opening_of(tokens, closing)
        for name, value in attributes:
            if name == "class":
                target.attrJoin("class", value)
            else:
                target.attrSet(name, value)


def _parse_attributes(text: str) -> list[tuple[str, str]]:
    attributes = []
    for part in text.split():
        if part.startswith("."):
            attributes.append(("class", part[1:]))
        elif part.startswith("#"):
            attributes.append(("id", part[1:]))
        elif "=" in part:
            name, _, value = part.partition("=")
            attributes.append((name, value.strip("\"'")))
        else:
            return []  # not an attribute list: leave the text alone
    return [(name, value) for name, value in attributes if name in _ALLOWED_ATTRIBUTES]


def _opening_of(tokens: Sequence[Token], closing: int) -> Token:
    depth = 0
    for index in range(closing, -1, -1):
        depth += tokens[index].nesting
        if depth == 0:
            return tokens[index]
    return tokens[closing]


def _render_fence(
    renderer: Any,  # noqa: ANN401 - markdown-it's renderer
    tokens: Sequence[Token],
    index: int,
    options: Any,  # noqa: ANN401
    env: Any,  # noqa: ANN401
) -> str:
    token = tokens[index]
    language = token.info.strip().split(maxsplit=1)[0] if token.info.strip() else ""
    if language in DIAGRAM_LANGUAGES:
        source = escapeHtml(token.content)
        return f'<pre class="codeblock-{language}"><code>{source}</code></pre>\n'
    return renderer.fence(tokens, index, options, env)


def _render_link_open(
    renderer: Any,  # noqa: ANN401 - markdown-it's renderer
    tokens: Sequence[Token],
    index: int,
    options: Any,  # noqa: ANN401
    env: Any,  # noqa: ANN401
) -> str:
    href = str(tokens[index].attrGet("href") or "")
    if _EXTERNAL.match(href):
        tokens[index].attrJoin("class", "is-external-link")
    return renderer.renderToken(tokens, index, options, env)
