"""Tests for the command-line interface (invoked in-process via ``main``)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from sluice.cli import UsageError, _build_parser, _load_schema, _slugify, main
from sluice.search import SearchClient
from sluice.version import __version__


def _install_fake_browser(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    script = tmp_path / "cli_fake_browser.py"
    script.write_text(
        "print('<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        "<title>Rendered CLI</title></head><body><main><h1>Rendered CLI</h1>"
        "<p>This rendered page contains plenty of useful words and content for the "
        "command line escalation test.</p></main></body></html>')",
        encoding="utf-8",
    )
    monkeypatch.setenv("SLUICE_BROWSER_COMMAND", f'"{sys.executable}" "{script}" {{url}}')


@pytest.fixture()
def cli_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.chdir(tmp_path)
    return home


def _run(capsys, argv: list[str]) -> tuple[int, str, str]:
    code = main(argv)
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_version_and_help(capsys) -> None:
    assert main(["version"]) == 0
    assert capsys.readouterr().out == f"sluice {__version__}\n"
    with pytest.raises(SystemExit) as excinfo:
        main(["--version"])
    assert excinfo.value.code == 0
    assert __version__ in capsys.readouterr().out
    assert main([]) == 2
    assert "usage: sluice" in capsys.readouterr().out
    parser = _build_parser()
    help_text = parser.format_help()
    for command in ("scrape", "crawl", "map", "extract", "search", "batch", "serve", "mcp", "kb", "jobs", "cache"):
        assert command in help_text


def test_config_show_masks_secrets(cli_home: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SLUICE_LLM_API_KEY", "super-secret")
    monkeypatch.delenv("SLUICE_BRAVE_API_KEY", raising=False)
    code, out, _ = _run(capsys, ["config", "show", "--home", str(cli_home)])
    assert code == 0
    data = json.loads(out)
    assert data["home"] == str(cli_home)
    assert data["llm_api_key"] == "***"
    assert "super-secret" not in out
    assert data["search_engine"] == "ddg"


def test_scrape_markdown_and_formats(clean_site, cli_home: Path, capsys) -> None:
    url = clean_site.url("/article")
    code, out, err = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache"])
    assert code == 0 and err == ""
    assert "# The Sluice Article" in out
    assert "Sidebar noise" not in out

    code, out, _ = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache", "--json", "--include-html", "--chunk"])
    assert code == 0
    payload = json.loads(out)
    assert payload["success"] is True
    data = payload["data"]
    assert data["metadata"]["title"] == "The Sluice Article"
    assert "<article" in data["html"]
    assert data["chunks"] and data["chunks"][0]["url"] == url

    code, out, _ = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache", "--format", "text"])
    assert code == 0
    assert "Great sluices separate signal from noise" in out
    assert "**" not in out

    code, out, _ = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache", "--format", "links"])
    assert code == 0
    assert f"- [installation guides]({clean_site.url('/docs/install')})" in out

    code, out, _ = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache", "--format", "metadata"])
    assert code == 0
    assert json.loads(out)["title"] == "The Sluice Article"

    code, out, _ = _run(capsys, ["scrape", url, "--home", str(cli_home), "--no-cache", "--frontmatter"])
    assert code == 0
    assert out.startswith("---\n") and 'title: "The Sluice Article"' in out


def test_scrape_output_file_and_full_page(clean_site, cli_home: Path, tmp_path: Path, capsys) -> None:
    target = tmp_path / "nested" / "article.md"
    code, out, err = _run(
        capsys, ["scrape", clean_site.url("/article"), "--home", str(cli_home), "--no-cache", "-o", str(target)]
    )
    assert code == 0
    assert "wrote" in err and out == ""
    assert "# The Sluice Article" in target.read_text(encoding="utf-8")
    code, out, _ = _run(capsys, ["scrape", clean_site.url("/article"), "--home", str(cli_home), "--no-cache", "--full"])
    assert code == 0
    assert "Great post! First!" in out


def test_scrape_errors_exit_codes(clean_site, cli_home: Path, capsys) -> None:
    code, out, err = _run(capsys, ["scrape", "ftp://example.com/file", "--home", str(cli_home)])
    assert code == 1 and out == ""
    assert "error [invalid_url]" in err
    code, out, err = _run(capsys, ["scrape", clean_site.url("/status/404"), "--home", str(cli_home), "--json"])
    assert code == 1
    payload = json.loads(out)
    assert payload["success"] is False and payload["error"]["code"] == "http_error"
    assert "error [http_error]" in err
    code, out, err = _run(capsys, ["scrape", clean_site.url("/private/secret"), "--home", str(cli_home), "--respect-robots"])
    assert code == 1 and "robots_disallowed" in err
    code, _, err = _run(capsys, ["scrape", clean_site.url("/tiny"), "--home", str(cli_home), "--max-chars", "50"])
    assert code == 2 and "--max-chars" in err


def test_crawl_json_progress_and_output_dir(clean_site, cli_home: Path, tmp_path: Path, capsys) -> None:
    out_dir = tmp_path / "site"
    code, out, err = _run(
        capsys,
        [
            "crawl",
            clean_site.url("/"),
            "--home",
            str(cli_home),
            "--no-cache",
            "--max-pages",
            "3",
            "--max-depth",
            "1",
            "--concurrency",
            "1",
            "--output",
            str(out_dir),
            "--quiet",
        ],
    )
    assert code == 0
    assert "crawled 3 page(s)" in out
    assert err == ""
    index_payload = json.loads((out_dir / "index.json").read_text(encoding="utf-8"))
    assert index_payload["success"] is True and index_payload["completed"] == 3
    assert [item["file"] for item in index_payload["files"]] == [
        "0001-index.md",
        "0002-article.md",
        "0003-docs.md",
    ]
    assert "# The Sluice Article" in (out_dir / "0002-article.md").read_text(encoding="utf-8")
    assert (out_dir / "0002-article.md").read_text(encoding="utf-8").startswith("---\n")

    code, out, err = _run(
        capsys,
        [
            "crawl",
            clean_site.url("/"),
            "--home",
            str(cli_home),
            "--no-cache",
            "--max-pages",
            "2",
            "--max-depth",
            "1",
            "--concurrency",
            "1",
            "--json",
            "--chunk",
        ],
    )
    assert code == 0
    assert err != "" and "ok" in err  # progress goes to stderr
    payload = json.loads(out)
    assert payload["success"] is True and len(payload["data"]) == 2
    assert payload["data"][0]["chunks"]


def test_map_plain_and_json(clean_site, cli_home: Path, capsys) -> None:
    code, out, _ = _run(capsys, ["map", clean_site.url("/"), "--home", str(cli_home)])
    assert code == 0
    lines = out.strip().splitlines()
    assert lines[0] == clean_site.url("/")
    assert clean_site.url("/article") in lines
    assert clean_site.url("/private/secret") not in lines
    code, out, _ = _run(capsys, ["map", clean_site.url("/"), "--home", str(cli_home), "--json", "--limit", "2"])
    assert code == 0
    payload = json.loads(out)
    assert payload["success"] is True and payload["count"] == 2
    assert payload["links"][0]["source"] == "start"
    code, out, _ = _run(
        capsys, ["map", clean_site.url("/"), "--home", str(cli_home), "--no-sitemap", "--search", "pricing"]
    )
    assert code == 0 and out.strip() == clean_site.url("/pricing")


def test_extract_schema_inline_file_and_errors(
    clean_site, cli_home: Path, tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("SLUICE_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    url = clean_site.url("/article")
    schema = '{"title": "h1", "links": {"selector": "article a", "type": "list", "attr": "href"}}'
    code, out, _ = _run(capsys, ["extract", url, "--home", str(cli_home), "--no-cache", "--schema", schema])
    assert code == 0
    payload = json.loads(out)
    assert payload["success"] is True and payload["extraction"] == "rules"
    assert payload["data"]["title"] == "The Sluice Article"
    assert payload["data"]["links"] == [clean_site.url("/docs/install")]
    code, out, _ = _run(
        capsys, ["extract", url, "--home", str(cli_home), "--no-cache", "--schema", schema, "--data-only"]
    )
    assert code == 0
    assert json.loads(out) == {"title": "The Sluice Article", "links": [clean_site.url("/docs/install")]}
    schema_file = tmp_path / "schema.json"
    schema_file.write_text('{"doc_title": {"type": "title"}}', encoding="utf-8")
    code, out, _ = _run(
        capsys, ["extract", url, "--home", str(cli_home), "--no-cache", "--schema", str(schema_file), "--data-only"]
    )
    assert code == 0 and json.loads(out) == {"doc_title": "The Sluice Article"}
    code, _, err = _run(capsys, ["extract", url, "--home", str(cli_home), "--schema", '{"broken": '])
    assert code == 2 and "not valid JSON" in err
    code, _, err = _run(capsys, ["extract", url, "--home", str(cli_home), "--schema", str(tmp_path / "missing.json")])
    assert code == 2 and "inline JSON or a path" in err
    code, _, err = _run(capsys, ["extract", url, "--home", str(cli_home), "--schema", "[]"])
    assert code == 2
    code, _, err = _run(capsys, ["extract", url, "--home", str(cli_home), "--schema", '{"a": "h1"}', "--llm"])
    assert code == 1 and "llm_error" in err
    empty_file = tmp_path / "empty.json"
    empty_file.write_text("{}", encoding="utf-8")
    with pytest.raises(UsageError):
        _load_schema(str(empty_file))
    bad_file = tmp_path / "bad.json"
    bad_file.write_text("not json", encoding="utf-8")
    with pytest.raises(UsageError):
        _load_schema(str(bad_file))


def test_search_human_json_and_scrape(clean_site, cli_home: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_ddg(self, query, limit):
        rows = [
            {"title": "Featured Sluice Article", "url": clean_site.url("/article"), "snippet": "About sluices."},
            {"title": "Install Guide", "url": clean_site.url("/docs/install"), "snippet": "Install it."},
            {"title": "Third", "url": clean_site.url("/about"), "snippet": "More."},
        ]
        return rows[:limit]

    monkeypatch.setattr(SearchClient, "_search_ddg", fake_ddg)
    code, out, _ = _run(capsys, ["search", "sluices", "--home", str(cli_home), "--limit", "2"])
    assert code == 0
    assert "1. Featured Sluice Article" in out
    assert clean_site.url("/article") in out
    assert "About sluices." in out
    assert "3. Third" not in out
    code, out, _ = _run(capsys, ["search", "sluices", "--home", str(cli_home), "--json", "--limit", "3"])
    assert code == 0
    payload = json.loads(out)
    assert payload["success"] is True and payload["query"] == "sluices"
    assert [item["position"] for item in payload["data"]] == [1, 2, 3]
    assert "markdown" not in payload["data"][0]
    code, out, _ = _run(capsys, ["search", "sluices", "--home", str(cli_home), "--no-cache", "--scrape", "--limit", "2"])
    assert code == 0
    scraped = json.loads(out)
    assert scraped["data"][0]["markdown"].startswith("# The Sluice Article")
    assert scraped["data"][1]["markdown"].startswith("# Installation")
    with pytest.raises(SystemExit) as excinfo:
        main(["search", "x", "--home", str(cli_home), "--engine", "bing"])
    assert excinfo.value.code == 2


def test_batch_from_args_and_file(clean_site, cli_home: Path, tmp_path: Path, capsys) -> None:
    code, out, _ = _run(
        capsys,
        [
            "batch",
            clean_site.url("/article"),
            clean_site.url("/status/404"),
            "--home",
            str(cli_home),
            "--no-cache",
            "--concurrency",
            "2",
        ],
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["success"] is True and payload["total"] == 2
    assert payload["completed"] == 1 and payload["failed"] == 1
    url_file = tmp_path / "urls.txt"
    url_file.write_text(
        f"# comment\n\n{clean_site.url('/docs/install')}\n{clean_site.url('/plain.txt')}\n", encoding="utf-8"
    )
    out_dir = tmp_path / "pages"
    code, out, err = _run(
        capsys,
        ["batch", "--file", str(url_file), "--home", str(cli_home), "--no-cache", "--output", str(out_dir)],
    )
    assert code == 0
    payload = json.loads(out)
    assert payload["completed"] == 2 and len(payload["files"]) == 2
    assert "wrote 2 page(s)" in err
    names = sorted(p.name for p in out_dir.iterdir())
    assert len(names) == 2 and all(name.endswith(".md") for name in names)
    code, _, err = _run(capsys, ["batch", "--home", str(cli_home)])
    assert code == 2 and "Provide at least one URL" in err
    code, _, err = _run(capsys, ["batch", "--file", str(tmp_path / "missing.txt"), "--home", str(cli_home)])
    assert code == 2 and "Batch file not found" in err


def test_kb_commands(clean_site, cli_home: Path, tmp_path: Path, capsys) -> None:
    home = str(cli_home)
    code, out, _ = _run(capsys, ["kb", "index", clean_site.url("/docs/install"), "--home", home, "--no-cache"])
    assert code == 0
    assert "indexed" in out and "chunks" in out
    notes = tmp_path / "notes.md"
    notes.write_text("# My Notes\n\nSluice keeps a local BM25 index backed by SQLite FTS5.\n", encoding="utf-8")
    code, out, _ = _run(capsys, ["kb", "index", "--file", str(notes), "--home", home, "--json"])
    assert code == 0
    indexed = json.loads(out)
    assert indexed["success"] is True and len(indexed["indexed"]) == 1
    assert indexed["indexed"][0]["url"].startswith("file://")

    code, out, _ = _run(capsys, ["kb", "search", "install", "sluice", "--home", home])
    assert code == 0 and "Installation" in out and clean_site.url("/docs/install") in out
    code, out, _ = _run(capsys, ["kb", "search", "bm25", "--home", home, "--json", "--limit", "1"])
    hits = json.loads(out)["data"]
    assert len(hits) == 1 and hits[0]["title"] == "My Notes"
    code, out, _ = _run(capsys, ["kb", "search", "zzzznotfound", "--home", home])
    assert code == 0 and "No matches." in out
    code, out, _ = _run(capsys, ["kb", "search", "sqlite", "--home", home, "--url-filter", "file://"])
    assert code == 0 and "My Notes" in out and "Installation" not in out

    code, out, _ = _run(capsys, ["kb", "list", "--home", home])
    assert code == 0 and "My Notes" in out and "chunks" in out
    code, out, _ = _run(capsys, ["kb", "list", "--home", home, "--json"])
    docs = json.loads(out)["documents"]
    assert len(docs) == 2
    doc_id = docs[0]["id"]
    code, out, _ = _run(capsys, ["kb", "show", doc_id, "--home", home])
    assert code == 0 and "# My Notes" in out
    code, out, _ = _run(capsys, ["kb", "show", doc_id, "--home", home, "--json"])
    assert json.loads(out)["document"]["id"] == doc_id
    code, _, err = _run(capsys, ["kb", "show", "missing", "--home", home])
    assert code == 1 and "not_found" in err
    code, out, _ = _run(capsys, ["kb", "stats", "--home", home])
    assert code == 0 and "documents: 2" in out
    code, out, _ = _run(capsys, ["kb", "stats", "--home", home, "--json"])
    assert json.loads(out)["stats"]["documents"] == 2

    code, out, _ = _run(capsys, ["kb", "delete", doc_id, "--home", home])
    assert code == 0 and "deleted 1" in out
    code, _, err = _run(capsys, ["kb", "delete", doc_id, "--home", home])
    assert code == 1 and "not_found" in err
    code, _, err = _run(capsys, ["kb", "clear", "--home", home])
    assert code == 2 and "--yes" in err
    code, out, _ = _run(capsys, ["kb", "clear", "--home", home, "--yes"])
    assert code == 0 and "cleared 1" in out
    code, _, err = _run(capsys, ["kb", "index", "--home", home])
    assert code == 2 and "at least one URL" in err
    code, _, err = _run(capsys, ["kb", "index", "--file", str(tmp_path / "missing.md"), "--home", home])
    assert code == 2 and "File not found" in err


def test_jobs_and_cache_commands(clean_site, cli_home: Path, capsys) -> None:
    home = str(cli_home)
    code, out, _ = _run(
        capsys,
        ["crawl", clean_site.url("/"), "--home", home, "--max-depth", "0", "--no-cache", "--quiet", "--json"],
    )
    assert code == 0
    job_id = json.loads(out)["id"]
    code, out, _ = _run(capsys, ["jobs", "list", "--home", home])
    assert code == 0 and job_id in out and "crawl" in out
    code, out, _ = _run(capsys, ["jobs", "list", "--home", home, "--json"])
    assert json.loads(out)["jobs"][0]["id"] == job_id
    code, out, _ = _run(capsys, ["jobs", "show", job_id, "--home", home])
    assert code == 0 and json.loads(out)["id"] == job_id
    code, _, err = _run(capsys, ["jobs", "show", "missing", "--home", home])
    assert code == 1 and "Job not found" in err

    code, out, _ = _run(capsys, ["scrape", clean_site.url("/about"), "--home", home])
    assert code == 0
    code, out, _ = _run(capsys, ["cache", "stats", "--home", home])
    assert code == 0 and "entries: 1" in out
    code, out, _ = _run(capsys, ["cache", "stats", "--home", home, "--json"])
    assert json.loads(out)["stats"]["entries"] == 1
    code, out, _ = _run(capsys, ["cache", "clear", "--home", home])
    assert code == 0 and "purged 1" in out
    code, out, _ = _run(capsys, ["cache", "stats", "--home", home])
    assert "entries: 0" in out


def test_slugify_and_cache_expired_clear(clean_site, cli_home: Path, capsys) -> None:
    assert _slugify("https://example.com/") == "index"
    assert _slugify("https://example.com/docs/install") == "docs-install"
    assert _slugify("https://example.com/a?b=c&d=e") == "a-b-c-d-e"
    assert len(_slugify("https://example.com/" + "x" * 200)) <= 80


def test_cli_scrape_escalation_flags_and_transparency(
    clean_site, cli_home: Path, tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_browser(tmp_path, monkeypatch)
    js_url = clean_site.url("/js-shell")
    code, out, err = _run(
        capsys,
        ["scrape", js_url, "--home", str(cli_home), "--no-cache", "--json"],
    )
    assert code == 0
    payload = json.loads(out)
    info = payload["data"]["escalation"]
    assert info["tier"] == "browser" and info["escalated"] is True
    assert "empty_app_root" in info["signals"]
    assert "escalation: tier=browser reason=signals detected" in err
    assert payload["data"]["markdown"].startswith("# Rendered CLI")

    code, out, err = _run(
        capsys,
        ["scrape", clean_site.url("/article"), "--home", str(cli_home), "--no-cache", "--escalate", "never", "--json"],
    )
    assert code == 0 and err == ""
    assert json.loads(out)["data"]["escalation"]["mode"] == "never"
    assert json.loads(out)["data"]["escalation"]["tier"] == "fast"

    code, out, err = _run(
        capsys,
        [
            "scrape",
            clean_site.url("/article"),
            "--home",
            str(cli_home),
            "--no-cache",
            "--escalate",
            "browser",
            "--max-escalations",
            "1",
            "--quiet",
            "--json",
        ],
    )
    assert code == 0 and err == ""
    forced = json.loads(out)["data"]["escalation"]
    assert forced["tier"] == "browser" and forced["reason"] == "forced browser rendering"
    assert forced["budget"] == {"limit": 1, "used": 1, "remaining": 0}

    code, _, err = _run(
        capsys,
        [
            "scrape",
            clean_site.url("/article"),
            "--home",
            str(cli_home),
            "--no-cache",
            "--max-escalations",
            "-1",
        ],
    )
    assert code == 2 and "--max-escalations" in err


def test_cli_crawl_extract_search_batch_kb_escalation(
    clean_site, cli_home: Path, tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    _install_fake_browser(tmp_path, monkeypatch)
    home = str(cli_home)
    js_url = clean_site.url("/js-shell")

    code, out, err = _run(
        capsys,
        [
            "crawl",
            js_url,
            "--home",
            home,
            "--no-cache",
            "--max-depth",
            "0",
            "--max-pages",
            "1",
            "--concurrency",
            "1",
            "--escalate",
            "browser",
            "--max-escalations",
            "1",
            "--quiet",
            "--json",
        ],
    )
    assert code == 0 and err == ""
    crawl_payload = json.loads(out)
    assert crawl_payload["escalation"]["budget"] == {"limit": 1, "used": 1, "remaining": 0}
    assert crawl_payload["escalation"]["tiers"] == {"browser": 1}
    assert crawl_payload["data"][0]["escalation"]["tier"] == "browser"

    code, out, _ = _run(
        capsys,
        [
            "extract",
            js_url,
            "--home",
            home,
            "--no-cache",
            "--schema",
            '{"title": "h1"}',
            "--escalate",
            "browser",
        ],
    )
    assert code == 0
    extracted = json.loads(out)
    assert extracted["data"]["title"] == "Rendered CLI"
    assert extracted["escalation"]["tier"] == "browser"

    def fake_ddg(self, query, limit):
        return [{"title": "Shell", "url": js_url, "snippet": "One"}][:limit]

    monkeypatch.setattr(SearchClient, "_search_ddg", fake_ddg)
    code, out, _ = _run(
        capsys,
        [
            "search",
            "sluice",
            "--home",
            home,
            "--no-cache",
            "--scrape",
            "--limit",
            "1",
            "--escalate",
            "browser",
            "--max-escalations",
            "1",
        ],
    )
    assert code == 0
    search_payload = json.loads(out)
    assert search_payload["data"][0]["escalation"]["tier"] == "browser"
    assert search_payload["data"][0]["markdown"].startswith("# Rendered CLI")

    code, out, _ = _run(
        capsys,
        [
            "batch",
            js_url,
            "--home",
            home,
            "--no-cache",
            "--concurrency",
            "1",
            "--escalate",
            "browser",
            "--max-escalations",
            "1",
        ],
    )
    assert code == 0
    batch_payload = json.loads(out)
    assert batch_payload["escalation"]["escalated"] == 1
    assert batch_payload["results"][0]["data"]["escalation"]["tier"] == "browser"

    code, out, _ = _run(
        capsys,
        [
            "kb",
            "index",
            js_url,
            "--home",
            home,
            "--no-cache",
            "--escalate",
            "browser",
            "--max-escalations",
            "1",
            "--json",
        ],
    )
    assert code == 0
    indexed = json.loads(out)
    assert indexed["success"] is True and indexed["indexed"][0]["chunks"] >= 1


def test_interrupted_exit_code(clean_site, cli_home: Path, capsys, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*args, **kwargs):
        raise KeyboardInterrupt

    from sluice import cli as cli_module

    monkeypatch.setitem(cli_module._HANDLERS, "version", boom)
    assert main(["version"]) == 130
    assert "Interrupted" in capsys.readouterr().err


def test_cli_max_tokens_flags_and_validation(
    clean_site, cli_home: Path, capsys, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = str(cli_home)
    article = clean_site.url("/article")
    code, out, _ = _run(
        capsys, ["scrape", article, "--home", home, "--no-cache", "--json"]
    )
    assert code == 0
    data = json.loads(out)["data"]
    assert data["tokens"] > 0 and data["receipt"]["grade"] == "A"
    assert data["receipt"]["token_estimator"] == "sluice-token-v1"

    code, out, _ = _run(
        capsys,
        [
            "scrape",
            article,
            "--home",
            home,
            "--no-cache",
            "--max-tokens",
            "25",
            "--chunk",
            "--json",
        ],
    )
    assert code == 0
    data = json.loads(out)["data"]
    assert data["tokens"] <= 25
    assert data["receipt"]["truncated"] is True and data["receipt"]["max_tokens"] == 25
    assert data["markdown"].startswith("# The Sluice Article")
    assert data["chunks"] and all(chunk["tokens"] > 0 for chunk in data["chunks"])

    code, out, _ = _run(
        capsys,
        [
            "crawl",
            clean_site.url("/"),
            "--home",
            home,
            "--no-cache",
            "--max-depth",
            "0",
            "--max-pages",
            "1",
            "--concurrency",
            "1",
            "--max-tokens",
            "20",
            "--quiet",
            "--json",
        ],
    )
    assert code == 0
    payload = json.loads(out)
    page = payload["data"][0]
    assert page["tokens"] <= 20
    assert page["receipt"]["truncated"] is True and page["receipt"]["max_tokens"] == 20

    code, out, _ = _run(
        capsys,
        [
            "extract",
            article,
            "--home",
            home,
            "--no-cache",
            "--schema",
            '{"title": "h1"}',
            "--max-tokens",
            "20",
        ],
    )
    assert code == 0
    extracted = json.loads(out)
    assert extracted["success"] is True and extracted["data"]["title"] == "The Sluice Article"
    assert extracted["tokens"] <= 20 and extracted["receipt"]["truncated"] is True
    assert extracted["receipt"]["max_tokens"] == 20

    def fake_ddg(self, query, limit):
        return [{"title": "Featured", "url": article, "snippet": "One"}][:limit]

    monkeypatch.setattr(SearchClient, "_search_ddg", fake_ddg)
    code, out, _ = _run(
        capsys,
        [
            "search",
            "sluice",
            "--home",
            home,
            "--no-cache",
            "--scrape",
            "--limit",
            "1",
            "--max-tokens",
            "20",
        ],
    )
    assert code == 0
    result = json.loads(out)["data"][0]
    assert result["tokens"] <= 20
    assert result["receipt"]["truncated"] is True and result["receipt"]["max_tokens"] == 20
    assert result["markdown"].startswith("# The Sluice Article")

    code, out, _ = _run(
        capsys,
        [
            "batch",
            article,
            "--home",
            home,
            "--no-cache",
            "--concurrency",
            "1",
            "--max-tokens",
            "20",
        ],
    )
    assert code == 0
    item = json.loads(out)["results"][0]["data"]
    assert item["tokens"] <= 20
    assert item["receipt"]["truncated"] is True and item["receipt"]["max_tokens"] == 20

    for argv in (
        ["scrape", article, "--max-tokens", "0"],
        ["crawl", clean_site.url("/"), "--max-tokens", "0"],
        ["extract", article, "--schema", '{"title": "h1"}', "--max-tokens", "0"],
        ["search", "sluice", "--max-tokens", "0"],
        ["batch", article, "--max-tokens", "0"],
        ["scrape", article, "--max-tokens", "1000001"],
    ):
        code, _, err = _run(capsys, [*argv, "--home", home, "--no-cache"])
        assert code == 2 and "--max-tokens" in err, (argv, err)
