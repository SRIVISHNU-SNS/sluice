#!/usr/bin/env python3
"""Minimal MCP client that drives ``sluice mcp`` over stdio.

MCP hosts (Claude Desktop, Cursor, Codex, ...) speak newline-delimited JSON-RPC
2.0 to the server process. This script shows the whole handshake with only the
standard library, so you can debug an integration or embed Sluice in your own
agent runtime.

By default it serves a small page from a local HTTP server, so the example is
completely offline. Pass ``--url`` to point it at a real website instead.

Usage::

    python examples/mcp_stdio_client.py
    python examples/mcp_stdio_client.py --url https://example.com
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"

DEMO_HTML = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>MCP Demo — Sluice</title></head>
<body><nav><a href="/">Home</a></nav>
<main><article>
<h1>Sluice over MCP</h1>
<p>Sluice speaks the Model Context Protocol over stdio so agents can scrape,
crawl, map, extract, search and query a local knowledge base.</p>
<h2>Install</h2>
<p>Run <code>sluice mcp</code> from any MCP host; seven tools become available.</p>
<h2>Knowledge base</h2>
<p>Indexed pages are exposed as sluice://kb/&lt;document_id&gt; resources backed by SQLite FTS5.</p>
</article></main>
<footer>Footer noise</footer></body></html>
"""


class _DemoHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return

    def do_GET(self) -> None:  # noqa: N802
        body = DEMO_HTML.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _DemoServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class MCPClient:
    """A tiny synchronous JSON-RPC client for a stdio MCP server."""

    def __init__(self, command: list[str], env: dict[str, str]) -> None:
        self._next_id = 0
        self._process = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            env=env,
            bufsize=1,
        )

    def notify(self, method: str, params: dict[str, Any] | None = None) -> None:
        assert self._process.stdin is not None
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if params:
            message["params"] = params
        self._process.stdin.write(json.dumps(message) + "\n")
        self._process.stdin.flush()

    def request(self, method: str, params: dict[str, Any] | None = None) -> Any:
        assert self._process.stdin is not None and self._process.stdout is not None
        self._next_id += 1
        msg_id = self._next_id
        message: dict[str, Any] = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params:
            message["params"] = params
        self._process.stdin.write(json.dumps(message) + "\n")
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        if not line:
            stderr = self._process.stderr.read() if self._process.stderr else ""
            raise RuntimeError(f"MCP server closed stdout unexpectedly: {stderr}")
        response = json.loads(line)
        if response.get("id") != msg_id:
            raise RuntimeError(f"Unexpected response id: {response}")
        if "error" in response:
            raise RuntimeError(f"MCP error {response['error']['code']}: {response['error']['message']}")
        return response["result"]

    def call_tool(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        return self.request("tools/call", {"name": name, "arguments": arguments})

    def close(self) -> None:
        if self._process.stdin:
            self._process.stdin.close()
        try:
            self._process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self._process.terminate()
            self._process.wait(timeout=5)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Drive the Sluice MCP stdio server with plain JSON-RPC.")
    parser.add_argument("--url", help="Scrape this URL instead of starting an offline demo server")
    args = parser.parse_args(argv)

    server: _DemoServer | None = None
    thread: threading.Thread | None = None
    if args.url:
        target_url = args.url
    else:
        server = _DemoServer(("127.0.0.1", 0), _DemoHandler)
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        target_url = f"http://127.0.0.1:{server.server_address[1]}/"

    env = os.environ.copy()
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SRC}{os.pathsep}{existing}" if existing else str(SRC)

    with tempfile.TemporaryDirectory(prefix="sluice-mcp-demo-") as tmp:
        env["SLUICE_HOME"] = tmp
        client = MCPClient([sys.executable, "-m", "sluice", "mcp"], env)
        try:
            info = client.request(
                "initialize",
                {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "sluice-example", "version": "1.0"}},
            )
            print(f"connected: {info['serverInfo']['name']} {info['serverInfo']['version']} (protocol {info['protocolVersion']})")
            client.notify("notifications/initialized")

            tools = client.request("tools/list")["tools"]
            print("tools:", ", ".join(tool["name"] for tool in tools))

            scraped = client.call_tool("sluice_scrape", {"url": target_url, "frontmatter": False})
            text = scraped["content"][0]["text"]
            print("\n--- sluice_scrape ---")
            print("\n".join(text.splitlines()[:10]))

            indexed = client.call_tool("sluice_kb_index", {"url": target_url})
            print("\n--- sluice_kb_index ---")
            print(indexed["content"][0]["text"].strip())

            found = client.call_tool("sluice_kb_search", {"query": "knowledge base sqlite", "limit": 2})
            print("\n--- sluice_kb_search ---")
            payload = json.loads(found["content"][0]["text"])
            for hit in payload["results"]:
                print(f"{hit['score']:.4f}  {hit['title']}  {hit['url']}")
                print(f"        {hit['snippet']}")
        finally:
            client.close()
            if server is not None:
                server.shutdown()
                server.server_close()
            if thread is not None:
                thread.join(timeout=5)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
