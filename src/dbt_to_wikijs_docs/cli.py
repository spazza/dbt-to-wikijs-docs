r"""Publish business documentation of the dbt marts to Wiki.js (2.x or 3.x).

Reads the artifacts written by `dbt docs generate` (target/manifest.json and,
when present, target/catalog.json), keeps the enabled models under the
marts path (default models/marts/) that are not marked
`meta: {hidden: true}`, and renders one Markdown page per mart plus an index
page, using the business layer in the yml files
(`config.meta.business_name` / `business_description`, column
`business_description` and `hidden`), falling back to `description`.

Settings live in the [tool.dbt-to-wikijs-docs] table of the dbt project's
pyproject.toml; command line options override them. The Wiki.js version is
detected, and logged, before anything is published.

Usage (after `dbt docs generate`):
    # review locally, no network
    dbt-to-wikijs-docs --dry-run docs_preview

    # publish (CI step)
    WIKIJS_URL=https://wiki.example.com WIKIJS_API_KEY=... \
        dbt-to-wikijs-docs
"""

import argparse
import logging
import os
import sys
from collections.abc import Generator, Sequence
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path

from dbt_to_wikijs_docs.config import TOOL_NAME, WIKIJS_VERSIONS, Config
from dbt_to_wikijs_docs.dialect import WikiDialect
from dbt_to_wikijs_docs.errors import ConfigError, DbtToWikiJsError
from dbt_to_wikijs_docs.publishing import DirectoryWriter, WikiJsPublisher
from dbt_to_wikijs_docs.rendering import DocumentationSite
from dbt_to_wikijs_docs.wikijs import Connection, connect

URL_VARIABLE = "WIKIJS_URL"
API_KEY_VARIABLE = "WIKIJS_API_KEY"

logger = logging.getLogger("dbt_to_wikijs_docs")


def build_parser() -> argparse.ArgumentParser:
    """Return the command line parser; its defaults are None so config can apply."""
    parser = argparse.ArgumentParser(
        prog=TOOL_NAME,
        description=(__doc__ or "").split("\n\n", maxsplit=1)[0],
        epilog=(
            f"Defaults come from [tool.{TOOL_NAME}] in pyproject.toml; "
            "options given here override them."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {version(TOOL_NAME)}",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="pyproject.toml to read settings from (default: ./pyproject.toml)",
    )
    parser.add_argument(
        "--target-dir", type=Path, help="dbt target directory (default: target)"
    )
    parser.add_argument(
        "--marts-path", help="folder of the documented models (default: models/marts/)"
    )
    parser.add_argument(
        "--path-prefix", help="Wiki.js path of the section (default: data-model)"
    )
    parser.add_argument(
        "--wikijs-version",
        choices=WIKIJS_VERSIONS,
        help=(
            "Wiki.js major version; auto detects it (default: auto). "
            "With --dry-run, 3 writes the paths Wiki.js 3.x stores"
        ),
    )
    parser.add_argument("--locale", help="Wiki.js locale (default: en)")
    parser.add_argument(
        "--tag", help="tag marking generated pages (default: dbt-generated)"
    )
    parser.add_argument(
        "--delete-stale",
        action="store_true",
        default=None,
        help="delete the generated pages of models that no longer exist",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--dry-run",
        metavar="DIR",
        type=Path,
        help="write the Markdown pages to DIR instead of publishing",
    )
    mode.add_argument(
        "--delete-all",
        action="store_true",
        help="delete every generated page under the path prefix, then stop",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line and return its exit code."""
    args = build_parser().parse_args(argv)
    with _console_logging():
        try:
            return _run(args)
        except DbtToWikiJsError as error:
            failure = error
        # logged outside the except block: the message is enough, no traceback
        logger.error("%s: error: %s", TOOL_NAME, failure)
        return 1


def _run(args: argparse.Namespace) -> int:
    config = Config.load(
        args.config,
        target_dir=args.target_dir,
        marts_path=args.marts_path,
        wikijs_version=args.wikijs_version,
        path_prefix=args.path_prefix,
        locale=args.locale,
        tag=args.tag,
        delete_stale=args.delete_stale,
    )
    if args.dry_run:
        # no Wiki.js to ask: written for 2.x unless the config says 3
        dialect = (
            WikiDialect.WIKIJS3 if config.wikijs_version == "3" else WikiDialect.WIKIJS2
        )
        pages = DocumentationSite.from_artifacts(config, dialect).pages()
        DirectoryWriter(args.dry_run).write(pages)
        logger.info(
            "Wrote %d pages to %s/%s",
            len(pages),
            args.dry_run,
            dialect.page_path(config.path_prefix),
        )
        return 0

    connection = _connect(config)
    dialect = connection.version.dialect
    publisher = WikiJsPublisher(
        connection.client,
        prefix=dialect.page_path(config.path_prefix),
        tag=config.tag,
        locale=config.locale,
        delete_stale=config.delete_stale,
    )
    if args.delete_all:
        deleted = publisher.delete_all()
        logger.info("Done: %d deleted.", len(deleted))
        return 0

    pages = DocumentationSite.from_artifacts(config, dialect).pages()
    logger.info(publisher.publish(pages).summary())
    return 0


def _connect(config: Config) -> Connection:
    """Connect to Wiki.js and log which version answered."""
    url = os.environ.get(URL_VARIABLE) or config.url
    api_key = os.environ.get(API_KEY_VARIABLE)
    if not url or not api_key:
        msg = (
            f"Set {URL_VARIABLE} (or `url` in the config) and {API_KEY_VARIABLE}, "
            "or use --dry-run."
        )
        raise ConfigError(msg)
    connection = connect(
        url,
        api_key,
        user_agent=config.user_agent,
        version=config.wikijs_version,
        site=config.site,
        render=config.render,
    )
    version = connection.version
    if version.source == "configured":
        logger.info("%s at %s (set by wikijs-version, not detected)", version, url)
    elif version.exact is None:
        logger.info(
            "%s detected at %s (the exact version needs an API key with manage:system)",
            version,
            url,
        )
    else:
        logger.info("%s detected at %s", version, url)
    return connection


@contextmanager
def _console_logging() -> Generator[None, None, None]:
    """Show progress on stdout and errors on stderr while the command runs."""
    stdout = logging.StreamHandler(sys.stdout)
    stdout.addFilter(lambda record: record.levelno < logging.ERROR)
    stderr = logging.StreamHandler(sys.stderr)
    stderr.setLevel(logging.ERROR)
    handlers = (stdout, stderr)

    previous_level = logger.level
    logger.setLevel(logging.INFO)
    for handler in handlers:
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger.addHandler(handler)
    try:
        yield
    finally:
        for handler in handlers:
            logger.removeHandler(handler)
        logger.setLevel(previous_level)
