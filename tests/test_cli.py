"""Tests of the command line."""

import subprocess
import sys
from pathlib import Path

import pytest

from dbt_to_wikijs_docs import WikiJsVersion, __version__, cli, main
from dbt_to_wikijs_docs.wikijs import Connection
from tests.factories import FakeWikiPageStore


def test_module_entry_point() -> None:
    """`python -m dbt_to_wikijs_docs` runs the command line."""
    result = subprocess.run(
        [sys.executable, "-m", "dbt_to_wikijs_docs", "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "--dry-run" in result.stdout


def test_version(capsys: pytest.CaptureFixture[str]) -> None:
    """--version prints the installed version and exits."""
    with pytest.raises(SystemExit) as exit_info:
        main(["--version"])
    assert exit_info.value.code == 0
    assert capsys.readouterr().out == f"dbt-to-wikijs-docs {__version__}\n"


def test_dry_run(shop_project: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """--dry-run writes the pages locally; options override the config."""
    assert main(["--dry-run", "out", "--path-prefix", "docs"]) == 0

    assert (shop_project / "out" / "docs" / "fct_sales.md").exists()
    assert "Wrote 6 pages to out/docs" in capsys.readouterr().out


@pytest.mark.usefixtures("shop_project")
def test_publish_needs_credentials(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Publishing without URL and key fails with a hint, not a traceback."""
    monkeypatch.delenv("WIKIJS_URL", raising=False)
    monkeypatch.delenv("WIKIJS_API_KEY", raising=False)

    assert main([]) == 1
    assert "Set WIKIJS_URL" in capsys.readouterr().err


def test_missing_artifacts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Running before `dbt docs generate` explains what to do."""
    monkeypatch.chdir(tmp_path)

    assert main(["--dry-run", "out"]) == 1
    assert "run `dbt docs generate` first" in capsys.readouterr().err


def test_delete_all_excludes_dry_run(capsys: pytest.CaptureFixture[str]) -> None:
    """--delete-all and --dry-run are different modes."""
    with pytest.raises(SystemExit):
        main(["--delete-all", "--dry-run", "out"])
    assert "not allowed with argument" in capsys.readouterr().err


def test_dry_run_with_wikijs3_paths(shop_project: Path) -> None:
    """--wikijs-version 3 writes the paths Wiki.js 3.x stores, offline."""
    assert main(["--dry-run", "out", "--wikijs-version", "3"]) == 0

    assert (shop_project / "out" / "team" / "dm" / "fct-sales.md").exists()
    sales = (shop_project / "out" / "team" / "dm" / "fct-sales.md").read_text()
    assert "(/team/dm/dim-shops)" in sales
    # 3.x only draws a Mermaid diagram inside a block-diagram
    assert "::block-diagram\n```mermaid\n" in sales


@pytest.mark.usefixtures("shop_project")
def test_publish_logs_the_version_first(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """The detected version is the first line; pages get the 3.x paths."""
    store = FakeWikiPageStore([])
    found: list[str] = []

    def fake_connect(*_: str, **options: str) -> Connection:
        found.append(options["version"])
        return Connection(store, WikiJsVersion(3, "3.11.0"))  # type: ignore[arg-type]

    monkeypatch.setenv("WIKIJS_URL", "https://wiki.example.com")
    monkeypatch.setenv("WIKIJS_API_KEY", "key")
    monkeypatch.setattr(cli, "connect", fake_connect)

    assert main([]) == 0

    lines = capsys.readouterr().out.splitlines()
    assert lines[0] == "Wiki.js 3.11.0 detected at https://wiki.example.com"
    assert found == ["auto"]
    assert store.calls[0] == ("list", "en", "team/dm")
    assert ("create", "team/dm/fct-sales", ("dbt-generated",), "en") in store.calls


@pytest.mark.usefixtures("shop_project")
def test_configured_version_is_logged_as_such(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """A version from the config is not presented as detected."""
    monkeypatch.setenv("WIKIJS_URL", "https://wiki.example.com")
    monkeypatch.setenv("WIKIJS_API_KEY", "key")
    monkeypatch.setattr(
        cli,
        "connect",
        lambda *_, **__: Connection(
            FakeWikiPageStore([]),  # type: ignore[arg-type]
            WikiJsVersion(2, source="configured"),
        ),
    )

    assert main(["--delete-all", "--wikijs-version", "2"]) == 0

    out = capsys.readouterr().out.splitlines()
    assert out[0] == (
        "Wiki.js 2.x at https://wiki.example.com (set by wikijs-version, not detected)"
    )
