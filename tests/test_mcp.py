"""Tests for the MCP (Model Context Protocol) stdio server."""

from __future__ import annotations

import io
import json

import pytest

from sluice.mcp import MAX_TEXT_CHARS, TOOLS, MCPServer, _truncate, run_mcp_server
from sluice.version import __version__


def _tool(server: MCPServer, name: str, arguments: dict) -> tuple[bool, str]:
    response = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}
    )
    assert response is not None and response["id"] == 1
    result = response["result"]
    assert result["content"][0]["type"] == "text"
    return result["isError"], result["content"][0]["text"]


def _json_tool(server: MCPServer, name: str, arguments: dict) -> tuple[bool, object]:
    is_error, text = _tool(server, name, arguments)
    return is_error, json.loads(text)


def test_initialize_ping_and_lists(app) -> None:
    server = MCPServer(app)
    init = server.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "test"}},
        }
    )
    assert init["id"] == 1
    result = init["result"]
    assert result["protocolVersion"] == "2025-03-26"
    assert result["serverInfo"] == {"name": "sluice", "version": __version__}
    assert result["capabilities"]["tools"]["listChanged"] is False
    assert "sluice_scrape" in result["instructions"]
    default_init = server.handle({"jsonrpc": "2.0", "id": 2, "method": "initialize", "params": {}})
    assert default_init["result"]["protocolVersion"] == "2025-03-26"
    assert server.handle({"jsonrpc": "2.0", "id": 3, "method": "ping"}) == {"jsonrpc": "2.0", "id": 3, "result": {}}
    listing = server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/list"})
    names = [tool["name"] for tool in listing["result"]["tools"]]
    assert names == [
        "sluice_scrape",
        "sluice_crawl",
        "sluice_map",
        "sluice_extract",
        "sluice_search",
        "sluice_kb_index",
        "sluice_kb_search",
    ]
    assert [tool["name"] for tool in TOOLS] == names
    for tool in TOOLS:
        assert tool["description"] and tool["inputSchema"]["type"] == "object"
        assert tool["inputSchema"]["required"]
    assert server.handle({"jsonrpc": "2.0", "id": 5, "method": "prompts/list"})["result"] == {"prompts": []}
    assert server.handle({"jsonrpc": "2.0", "id": 6, "method": "resources/list"})["result"] == {"resources": []}


def test_notifications_and_protocol_errors(app) -> None:
    server = MCPServer(app)
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert server.handle({"jsonrpc": "2.0", "method": "notifications/anything"}) is None
    assert server.handle({"jsonrpc": "2.0", "method": "unknown/notification"}) is None
    missing = server.handle({"jsonrpc": "2.0", "id": 9, "method": "does/not/exist"})
    assert missing["error"]["code"] == -32601 and missing["id"] == 9
    bad_params = server.handle({"jsonrpc": "2.0", "id": 10, "method": "ping", "params": [1, 2]})
    assert bad_params["error"]["code"] == -32602
    assert server.handle({"jsonrpc": "2.0", "id": 11})["error"]["code"] == -32600
    assert server.handle({"id": 12})["error"]["code"] == -32600
    assert server.handle("not a dict")["error"]["code"] == -32600  # type: ignore[arg-type]
    read = server.handle({"jsonrpc": "2.0", "id": 13, "method": "resources/read", "params": {}})
    assert read["error"]["code"] == -32602
    missing_resource = server.handle(
        {"jsonrpc": "2.0", "id": 14, "method": "resources/read", "params": {"uri": "sluice://kb/nope"}}
    )
    assert missing_resource["error"]["code"] == -32002


def test_tool_scrape(clean_site, app) -> None:
    server = MCPServer(app)
    url = clean_site.url("/article")
    is_error, text = _tool(server, "sluice_scrape", {"url": url})
    assert is_error is False
    assert text.startswith("---\n") and 'title: "The Sluice Article"' in text
    assert "# The Sluice Article" in text
    is_error, text = _tool(server, "sluice_scrape", {"url": url, "frontmatter": False})
    assert is_error is False and text.startswith("# The Sluice Article")
    is_error, payload = _json_tool(server, "sluice_scrape", {"url": url, "format": "json"})
    assert is_error is False
    assert payload["success"] is True and payload["data"]["metadata"]["title"] == "The Sluice Article"
    is_error, text = _tool(server, "sluice_scrape", {"url": clean_site.url("/status/404")})
    assert is_error is True and json.loads(text)["code"] == "http_error"
    is_error, text = _tool(server, "sluice_scrape", {"url": clean_site.url("/private/secret"), "respect_robots": True})
    assert is_error is True and json.loads(text)["code"] == "robots_disallowed"
    is_error, text = _tool(server, "sluice_scrape", {"url": url, "format": "html"})
    assert is_error is True and "format" in json.loads(text)["error"]
    is_error, text = _tool(server, "sluice_scrape", {})
    assert is_error is True and "url" in json.loads(text)["error"]
    is_error, text = _tool(server, "sluice_scrape", {"url": url, "cache": "yes"})
    assert is_error is True and "cache" in json.loads(text)["error"]


def test_tool_crawl_and_map(clean_site, app) -> None:
    server = MCPServer(app)
    is_error, payload = _json_tool(
        server,
        "sluice_crawl",
        {"url": clean_site.url("/"), "max_pages": 2, "max_depth": 1, "concurrency": 1, "index": True},
    )
    assert is_error is False
    assert payload["status"] == "completed" and payload["completed"] == 2
    assert [page["url"] for page in payload["pages"]] == [clean_site.url("/"), clean_site.url("/article")]
    assert payload["pages"][1]["markdown"].startswith("# The Sluice Article")
    assert payload["pages"][1]["title"] == "The Sluice Article"
    assert payload["errors"] == []
    assert app.storage.kb_stats()["documents"] == 2

    is_error, payload = _json_tool(
        server,
        "sluice_crawl",
        {"url": clean_site.url("/"), "max_pages": 1, "max_depth": 0, "include_markdown": False},
    )
    assert is_error is False and payload["completed"] == 1
    assert "markdown" not in payload["pages"][0]

    is_error, text = _tool(server, "sluice_crawl", {"url": clean_site.url("/private/secret")})
    assert is_error is True and json.loads(text)["code"] == "robots_disallowed"
    is_error, text = _tool(server, "sluice_crawl", {"url": clean_site.url("/"), "include_paths": ["("]})
    assert is_error is True and json.loads(text)["code"] == "config_error"

    is_error, payload = _json_tool(
        server, "sluice_map", {"url": clean_site.url("/"), "use_sitemap": False, "limit": 3}
    )
    assert is_error is False and payload["count"] == 3
    assert payload["links"][0]["url"] == clean_site.url("/")
    is_error, payload = _json_tool(server, "sluice_map", {"url": clean_site.url("/"), "search": "pricing"})
    assert is_error is False and [link["url"] for link in payload["links"]] == [clean_site.url("/pricing")]
    is_error, payload = _json_tool(
        server, "sluice_map", {"url": clean_site.url("/"), "deep": True, "search": "usage"}
    )
    assert is_error is False and [link["url"] for link in payload["links"]] == [clean_site.url("/docs/usage")]


def test_tool_extract(clean_site, app, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLUICE_LLM_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    server = MCPServer(app)
    url = clean_site.url("/article")
    is_error, payload = _json_tool(
        server, "sluice_extract", {"url": url, "schema": {"title": "h1", "links": "article a"}}
    )
    assert is_error is False
    assert payload["extraction"] == "rules" and payload["data"]["title"] == "The Sluice Article"
    is_error, text = _tool(server, "sluice_extract", {"url": url, "schema": {"title": "h1"}, "llm": True})
    assert is_error is True and json.loads(text)["code"] == "llm_error"
    is_error, text = _tool(server, "sluice_extract", {"url": url, "schema": {}})
    assert is_error is True and "schema" in json.loads(text)["error"]
    is_error, text = _tool(server, "sluice_extract", {"url": url})
    assert is_error is True


def test_tool_search(clean_site, app) -> None:
    def fake_ddg(self, query: str, limit: int) -> list[dict[str, str]]:
        rows = [
            {"title": "Featured", "url": clean_site.url("/article"), "snippet": "One"},
            {"title": "Install", "url": clean_site.url("/docs/install"), "snippet": "Two"},
        ]
        return rows[:limit]

    app.search_client._search_ddg = fake_ddg.__get__(app.search_client)  # type: ignore[method-assign]
    server = MCPServer(app)
    is_error, payload = _json_tool(server, "sluice_search", {"query": "sluices", "limit": 1})
    assert is_error is False
    assert [item["title"] for item in payload["results"]] == ["Featured"]
    is_error, payload = _json_tool(server, "sluice_search", {"query": "sluices", "limit": 2, "scrape": True})
    assert is_error is False
    assert payload["results"][0]["markdown"].startswith("# The Sluice Article")
    is_error, text = _tool(server, "sluice_search", {"query": "x", "engine": "bing"})
    assert is_error is True and json.loads(text)["code"] == "search_error"
    is_error, text = _tool(server, "sluice_search", {})
    assert is_error is True


def test_tool_kb_and_resources(clean_site, app) -> None:
    server = MCPServer(app)
    is_error, indexed = _json_tool(server, "sluice_kb_index", {"url": clean_site.url("/docs/install")})
    assert is_error is False and indexed["chunks"] >= 1
    doc_id = indexed["document_id"]
    is_error, payload = _json_tool(server, "sluice_kb_search", {"query": "install sluice"})
    assert is_error is False and payload["results"]
    assert payload["results"][0]["url"] == clean_site.url("/docs/install")

    listing = server.handle({"jsonrpc": "2.0", "id": 20, "method": "resources/list"})["result"]["resources"]
    assert len(listing) == 1
    resource = listing[0]
    assert resource["uri"] == f"sluice://kb/{doc_id}"
    assert resource["name"] == "Installation — Docs"
    assert resource["description"] == clean_site.url("/docs/install")
    assert resource["mimeType"] == "text/markdown"
    read = server.handle(
        {"jsonrpc": "2.0", "id": 21, "method": "resources/read", "params": {"uri": resource["uri"]}}
    )["result"]["contents"][0]
    assert read["uri"] == resource["uri"] and read["mimeType"] == "text/markdown"
    assert "# Installation" in read["text"] and "pip install sluice-web" in read["text"]
    bad_uri = server.handle(
        {"jsonrpc": "2.0", "id": 22, "method": "resources/read", "params": {"uri": "https://example.com/"}}
    )
    assert bad_uri["error"]["code"] == -32002


def test_unknown_tools_and_bad_arguments(app) -> None:
    server = MCPServer(app)
    is_error, text = _tool(server, "nope", {})
    assert is_error is True and "Unknown tool" in json.loads(text)["error"]
    response = server.handle(
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "sluice_scrape", "arguments": [1]}}
    )
    assert response["result"]["isError"] is True
    response = server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": 42}})
    assert response["result"]["isError"] is True


def test_run_stdio_loop_and_batches(app) -> None:
    messages = [
        "",
        "this is not json",
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps([{"jsonrpc": "2.0", "id": 2, "method": "ping"}, {"jsonrpc": "2.0", "method": "notifications/initialized"}]),
        json.dumps([{"jsonrpc": "2.0", "id": 3, "method": "tools/list"}]),
        json.dumps(42),
        json.dumps({"jsonrpc": "2.0", "id": 4, "method": "ping"}),
    ]
    stdin = io.StringIO("\n".join(messages) + "\n")
    stdout = io.StringIO()
    run_mcp_server(app, stdin=stdin, stdout=stdout)
    lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
    assert len(lines) == 6
    assert lines[0]["error"]["code"] == -32700 and lines[0]["id"] is None
    assert lines[1] == {"jsonrpc": "2.0", "id": 1, "result": {}}
    assert isinstance(lines[2], list) and len(lines[2]) == 1 and lines[2][0]["id"] == 2
    assert isinstance(lines[3], list) and lines[3][0]["result"]["tools"]
    assert lines[4]["error"]["code"] == -32600
    assert lines[5] == {"jsonrpc": "2.0", "id": 4, "result": {}}


def test_truncation_helper() -> None:
    assert _truncate("short") == "short"
    long_text = "x" * (MAX_TEXT_CHARS + 10)
    truncated = _truncate(long_text)
    assert truncated.startswith("x" * MAX_TEXT_CHARS)
    assert truncated.endswith(f"[truncated at {MAX_TEXT_CHARS} characters]")
    assert len(truncated) < len(long_text) + 60


def test_mcp_server_uses_injected_streams(app) -> None:
    stdin = io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "ping"}) + "\n")
    stdout = io.StringIO()
    MCPServer(app, stdin=stdin, stdout=stdout).run()
    assert json.loads(stdout.getvalue())["result"] == {}


def test_mcp_max_tokens_receipts_and_validation(clean_site, app) -> None:
    from sluice.quality import estimate_tokens

    server = MCPServer(app)
    tools = {tool["name"]: tool for tool in TOOLS}
    for name in ("sluice_scrape", "sluice_crawl", "sluice_extract", "sluice_search"):
        schema = tools[name]["inputSchema"]["properties"]["max_tokens"]
        assert schema["type"] == "integer"
        assert schema["minimum"] == 1 and schema["maximum"] == 1_000_000

    article = clean_site.url("/article")
    is_error, payload = _json_tool(
        server, "sluice_scrape", {"url": article, "format": "json", "max_tokens": 20}
    )
    assert is_error is False
    data = payload["data"]
    assert data["tokens"] <= 20 and estimate_tokens(data["text"]) <= 20
    assert data["receipt"]["truncated"] is True and data["receipt"]["max_tokens"] == 20
    assert "html" not in data

    is_error, payload = _json_tool(
        server,
        "sluice_extract",
        {"url": article, "schema": {"title": "h1"}, "max_tokens": 20},
    )
    assert is_error is False
    assert payload["data"]["title"] == "The Sluice Article"
    assert payload["tokens"] <= 20 and payload["receipt"]["truncated"] is True
    assert payload["receipt"]["max_tokens"] == 20

    is_error, payload = _json_tool(
        server,
        "sluice_crawl",
        {
            "url": clean_site.url("/"),
            "max_pages": 1,
            "max_depth": 0,
            "concurrency": 1,
            "max_tokens": 20,
            "include_markdown": True,
        },
    )
    assert is_error is False and payload["completed"] == 1
    page = payload["pages"][0]
    assert page["tokens"] <= 20 and page["receipt"]["truncated"] is True
    assert page["receipt"]["max_tokens"] == 20
    assert estimate_tokens(page["markdown"]) <= 20

    def fake_ddg(self, query: str, limit: int) -> list[dict[str, str]]:
        return [{"title": "Featured", "url": article, "snippet": "One"}][:limit]

    app.search_client._search_ddg = fake_ddg.__get__(app.search_client)  # type: ignore[method-assign]
    is_error, payload = _json_tool(
        server,
        "sluice_search",
        {"query": "sluice", "limit": 1, "scrape": True, "max_tokens": 20},
    )
    assert is_error is False
    result = payload["results"][0]
    assert result["tokens"] <= 20 and result["markdown"].startswith("# The Sluice Article")
    assert result["receipt"]["truncated"] is True and result["receipt"]["max_tokens"] == 20

    for name, arguments in (
        ("sluice_scrape", {"url": article}),
        ("sluice_crawl", {"url": clean_site.url("/")}),
        ("sluice_extract", {"url": article, "schema": {"title": "h1"}}),
        ("sluice_search", {"query": "sluice"}),
    ):
        for bad in (0, -1, 1_000_001, True, "10"):
            is_error, text = _tool(server, name, {**arguments, "max_tokens": bad})
            assert is_error is True, (name, bad)
            assert "max_tokens" in json.loads(text)["error"], (name, bad, text)
