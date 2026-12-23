"""Tests of the HTML rendered for Wiki.js 3.x pages."""

import pytest

from dbt_to_wikijs_docs import Config, DocumentationSite, WikiDialect
from dbt_to_wikijs_docs.wikijs.html import MarkdownToHtml


@pytest.fixture(scope="module")
def html() -> MarkdownToHtml:
    """Return the renderer."""
    return MarkdownToHtml()


def test_callout_class_goes_to_the_blockquote(html: MarkdownToHtml) -> None:
    """`{.is-info}` after a blockquote styles the blockquote, as in Wiki.js."""
    assert html.render("> Generated, do not edit.\n{.is-info}\n") == (
        '<blockquote class="is-info">\n<p>Generated, do not edit.</p>\n</blockquote>\n'
    )


def test_attributes_on_a_paragraph(html: MarkdownToHtml) -> None:
    """On a paragraph of its own, the attributes go to the paragraph; junk is text."""
    assert html.render("Text\n{.lead #intro}\n") == (
        '<p class="lead" id="intro">Text</p>\n'
    )
    assert html.render("Text\n{not attributes}\n") == (
        "<p>Text<br>\n{not attributes}</p>\n"
    )


def test_diagram_block(html: MarkdownToHtml) -> None:
    """A block-diagram holds the escaped Mermaid source for the browser to draw."""
    assert html.render('::block-diagram\n```mermaid\na["<A>"] --> b\n```\n::\n') == (
        "<block-diagram>\n"
        '<pre class="codeblock-mermaid"><code>a[&quot;&lt;A&gt;&quot;] --&gt; b\n'
        "</code></pre>\n"
        "</block-diagram>\n"
    )


def test_unclosed_block_is_text(html: MarkdownToHtml) -> None:
    """`::name` without its closing `::` is not a block."""
    assert html.render("::block-diagram\nnothing\n") == (
        "<p>::block-diagram<br>\nnothing</p>\n"
    )


def test_links_tables_and_line_breaks(html: MarkdownToHtml) -> None:
    """External links are marked; tables render; a newline is a line break."""
    rendered = html.render(
        "[Shops](/dm/dim-shops), https://example.com\nnext\n\n"
        "| A | B |\n|---|---|\n| a\\|b | `c` |\n"
    )
    assert '<a href="/dm/dim-shops">Shops</a>' in rendered
    assert (
        '<a href="https://example.com" class="is-external-link">https://example.com</a>'
        "<br>\nnext"
    ) in rendered
    assert "<td>a|b</td>\n<td><code>c</code></td>" in rendered


@pytest.mark.usefixtures("shop_project")
def test_generated_pages_render(html: MarkdownToHtml) -> None:
    """Every generated 3.x page renders, with its banner and its diagram drawn."""
    pages = DocumentationSite.from_artifacts(Config.load(), WikiDialect.WIKIJS3).pages()
    sales = next(page for page in pages if page.path == "team/dm/fct-sales")

    rendered = html.render(sales.content)

    assert rendered.startswith('<blockquote class="is-info">')
    assert '<block-diagram>\n<pre class="codeblock-mermaid">' in rendered
    assert '<a href="/team/dm/dim-shops">Shops</a>' in rendered
    assert all(html.render(page.content) for page in pages)
