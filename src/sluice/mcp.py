"""Model Context Protocol (MCP) server over stdio.

Implements the JSON-RPC 2.0 methods used by MCP clients: ``initialize``,
``ping``, ``tools/list``, ``tools/call``, ``resources/list`` and
``resources/read``. Transport is newline-delimited JSON on stdin/stdout, so the
server can be launched by any MCP host with ``sluice mcp``.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import Any, TextIO

from .client import Sluice
from .errors import SluiceError
from .markdown import with_frontmatter
from .version import __version__

DEFAULT_PROTOCOL_VERSION = "2025-03-26"
MAX_TEXT_CHARS = 400_000

INSTRUCTIONS = (
    "Sluice is a local-first web knowledge engine. Use sluice_scrape to turn one URL into clean "
    "Markdown, sluice_crawl to crawl a site, sluice_map to list URLs on a site, sluice_extract to "
    "pull structured fields with a schema (optionally with an LLM), sluice_search for web search, "
    "and sluice_kb_index / sluice_kb_search to build and query a local searchable knowledge base."
)

TOOLS: list[dict[str, Any]] = [
    {
        "name": "sluice_scrape",
        "description": (
            "Fetch a single web page and return clean Markdown with frontmatter (title, url, "
            "timestamps) or a JSON envelope. Removes navigation, scripts, ads and boilerplate."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The URL to scrape"},
                "format": {"type": "string", "enum": ["markdown", "json"], "default": "markdown"},
                "only_main": {"type": "boolean", "default": True, "description": "Extract only the main content"},
                "respect_robots": {"type": "boolean", "default": False},
                "frontmatter": {"type": "boolean", "default": True, "description": "Prepend YAML frontmatter in markdown format"},
                "cache": {"type": "boolean", "description": "Override the HTTP cache for this request"},
                "escalate": {
                    "type": "string",
                    "enum": ["auto", "never", "browser", "cloud"],
                    "description": "Adaptive escalation mode (default auto)",
                },
                "max_escalations": {"type": "integer", "minimum": 0, "description": "Maximum escalation renderer calls"},
                "max_tokens": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000000,
                    "description": "Approximate token budget for Markdown and text output",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "sluice_crawl",
        "description": "Crawl a website breadth-first from a start URL and return clean Markdown for each page.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Start URL"},
                "max_pages": {"type": "integer", "default": 10, "minimum": 1, "maximum": 100},
                "max_depth": {"type": "integer", "default": 2, "minimum": 0, "maximum": 5},
                "concurrency": {"type": "integer", "default": 4, "minimum": 1, "maximum": 8},
                "respect_robots": {"type": "boolean", "default": True},
                "only_main": {"type": "boolean", "default": True},
                "use_sitemap": {"type": "boolean", "default": False},
                "include_paths": {"type": "array", "items": {"type": "string"}},
                "exclude_paths": {"type": "array", "items": {"type": "string"}},
                "include_markdown": {"type": "boolean", "default": True},
                "index": {"type": "boolean", "default": False, "description": "Index crawled pages into the local knowledge base"},
                "escalate": {
                    "type": "string",
                    "enum": ["auto", "never", "browser", "cloud"],
                    "description": "Adaptive escalation mode (default auto)",
                },
                "max_escalations": {"type": "integer", "minimum": 0, "description": "Maximum escalation renderer calls"},
                "max_tokens": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000000,
                    "description": "Approximate token budget for each page's Markdown and text",
                },
            },
            "required": ["url"],
        },
    },
    {
        "name": "sluice_map",
        "description": "Discover URLs on a site from its sitemap and link graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "Site URL"},
                "limit": {"type": "integer", "default": 50, "minimum": 1, "maximum": 1000},
                "search": {"type": "string", "description": "Only return URLs matching all terms"},
                "deep": {"type": "boolean", "default": False, "description": "Also crawl pages to discover more links"},
                "use_sitemap": {"type": "boolean", "default": True},
                "respect_robots": {"type": "boolean", "default": True},
                "include_paths": {"type": "array", "items": {"type": "string"}},
                "exclude_paths": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["url"],
        },
    },
    {
        "name": "sluice_extract",
        "description": (
            "Extract structured JSON from a web page using a schema. By default uses keyless "
            "selector/JSON-LD rules; set llm=true to use an OpenAI-compatible model."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "The URL to extract from"},
                "schema": {"type": "object", "description": "Extraction schema object"},
                "llm": {"type": "boolean", "default": False},
                "only_main": {"type": "boolean", "default": True},
                "respect_robots": {"type": "boolean", "default": False},
                "model": {"type": "string"},
                "escalate": {
                    "type": "string",
                    "enum": ["auto", "never", "browser", "cloud"],
                    "description": "Adaptive escalation mode (default auto)",
                },
                "max_escalations": {"type": "integer", "minimum": 0, "description": "Maximum escalation renderer calls"},
                "max_tokens": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000000,
                    "description": "Approximate token budget for the scraped Markdown and text",
                },
            },
            "required": ["url", "schema"],
        },
    },
    {
        "name": "sluice_search",
        "description": "Search the web (DuckDuckGo HTML by default, or Brave with an API key). Optionally scrape results.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search query"},
                "limit": {"type": "integer", "default": 5, "minimum": 1, "maximum": 20},
                "engine": {"type": "string", "enum": ["ddg", "brave"]},
                "scrape": {"type": "boolean", "default": False},
                "escalate": {
                    "type": "string",
                    "enum": ["auto", "never", "browser", "cloud"],
                    "description": "Adaptive escalation mode when scraping results",
                },
                "max_escalations": {"type": "integer", "minimum": 0, "description": "Maximum escalation renderer calls"},
                "max_tokens": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 1000000,
                    "description": "Approximate token budget for scraped result Markdown and text",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "sluice_kb_index",
        "description": "Scrape a URL and index its Markdown into the local full-text knowledge base.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string"},
                "only_main": {"type": "boolean", "default": True},
                "respect_robots": {"type": "boolean", "default": False},
                "escalate": {
                    "type": "string",
                    "enum": ["auto", "never", "browser", "cloud"],
                    "description": "Adaptive escalation mode (default auto)",
                },
                "max_escalations": {"type": "integer", "minimum": 0, "description": "Maximum escalation renderer calls"},
            },
            "required": ["url"],
        },
    },
    {
        "name": "sluice_kb_search",
        "description": "Search the local knowledge base with BM25 ranking and return the best matching chunks.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "limit": {"type": "integer", "default": 8, "minimum": 1, "maximum": 50},
                "url_filter": {"type": "string", "description": "Optional URL prefix filter"},
            },
            "required": ["query"],
        },
    },
]


def _req(args: dict[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing or invalid required argument: {name}")
    return value.strip()


def _opt_bool(args: dict[str, Any], name: str, default: bool) -> bool:
    value = args.get(name, default)
    if value is None:
        return default
    if not isinstance(value, bool):
        raise ValueError(f"Argument {name} must be a boolean")
    return value


def _opt_int(args: dict[str, Any], name: str, default: int, *, minimum: int = 1, maximum: int = 500) -> int:
    value = args.get(name, default)
    if value is None:
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"Argument {name} must be an integer")
    return max(minimum, min(maximum, value))


def _opt_str_list(args: dict[str, Any], name: str) -> list[str]:
    value = args.get(name, [])
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"Argument {name} must be a list of strings")
    return list(value)


def _opt_escalate(args: dict[str, Any]) -> str | None:
    value = args.get("escalate")
    if value is None:
        return None
    if not isinstance(value, str) or value.strip().lower() not in ("auto", "never", "browser", "cloud"):
        raise ValueError("Argument escalate must be one of: auto, never, browser, cloud")
    return value.strip().lower()


def _opt_max_escalations(args: dict[str, Any]) -> int | None:
    value = args.get("max_escalations")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("Argument max_escalations must be an integer of at least 0")
    return value


def _opt_max_tokens(args: dict[str, Any]) -> int | None:
    value = args.get("max_tokens")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 1_000_000:
        raise ValueError("Argument max_tokens must be an integer between 1 and 1000000")
    return value


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _truncate(text: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[:MAX_TEXT_CHARS] + f"\n\n[truncated at {MAX_TEXT_CHARS} characters]"


def _tool_result(text: str, *, is_error: bool = False) -> dict[str, Any]:
    return {"content": [{"type": "text", "text": _truncate(text)}], "isError": is_error}


class MCPServer:
    """In-process MCP server. Feed JSON-RPC messages through :meth:`handle`."""

    def __init__(self, app: Sluice, *, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
        self.app = app
        self.stdin = stdin or sys.stdin
        self.stdout = stdout or sys.stdout
        self._tools: dict[str, Callable[[dict[str, Any]], str]] = {
            "sluice_scrape": self._tool_scrape,
            "sluice_crawl": self._tool_crawl,
            "sluice_map": self._tool_map,
            "sluice_extract": self._tool_extract,
            "sluice_search": self._tool_search,
            "sluice_kb_index": self._tool_kb_index,
            "sluice_kb_search": self._tool_kb_search,
        }

    # -- JSON-RPC entry points -------------------------------------------
    def run(self) -> None:
        """Serve MCP messages from stdin until EOF."""
        for raw in self.stdin:
            line = raw.strip()
            if not line:
                continue
            try:
                message = json.loads(line)
            except ValueError:
                self._write(
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                )
                continue
            if isinstance(message, list):
                responses = []
                for item in message:
                    response = self._handle_safe(item)
                    if response is not None:
                        responses.append(response)
                if responses:
                    self._write(responses)
                continue
            response = self._handle_safe(message)
            if response is not None:
                self._write(response)

    def _write(self, payload: Any) -> None:
        self.stdout.write(json.dumps(payload, ensure_ascii=False, default=str) + "\n")
        self.stdout.flush()

    def _handle_safe(self, message: Any) -> dict[str, Any] | None:
        if not isinstance(message, dict):
            return self._error_response(None, -32600, "Invalid Request")
        try:
            return self.handle(message)
        except Exception as exc:  # noqa: BLE001
            return self._error_response(message.get("id"), -32603, f"Internal error: {exc}")

    @staticmethod
    def _error_response(msg_id: Any, code: int, message: str) -> dict[str, Any]:
        return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}

    def handle(self, message: dict[str, Any]) -> dict[str, Any] | None:
        """Process one JSON-RPC message and return the response (or None for notifications)."""
        if not isinstance(message, dict) or message.get("jsonrpc") != "2.0" and "method" not in message:
            return self._error_response(
                message.get("id") if isinstance(message, dict) else None, -32600, "Invalid Request"
            )
        method = message.get("method")
        if not isinstance(method, str):
            return self._error_response(message.get("id"), -32600, "Invalid Request: missing method")
        is_notification = "id" not in message
        msg_id = message.get("id")
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return None if is_notification else self._error_response(msg_id, -32602, "Invalid params")

        if method == "notifications/initialized" or method.startswith("notifications/"):
            return None
        if method == "initialize":
            result: Any = {
                "protocolVersion": params.get("protocolVersion") or DEFAULT_PROTOCOL_VERSION,
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": "sluice", "version": __version__},
                "instructions": INSTRUCTIONS,
            }
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            result = self._call_tool(params)
        elif method == "resources/list":
            result = self._resources_list()
        elif method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str):
                return None if is_notification else self._error_response(msg_id, -32602, "Missing resource uri")
            resource = self._resource_read(uri)
            if resource is None:
                return None if is_notification else self._error_response(msg_id, -32002, f"Resource not found: {uri}")
            result = resource
        elif method == "prompts/list":
            result = {"prompts": []}
        else:
            if is_notification:
                return None
            return self._error_response(msg_id, -32601, f"Method not found: {method}")

        if is_notification:
            return None
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    # -- tools ------------------------------------------------------------
    def _call_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        arguments = params.get("arguments", {})
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            return _tool_result(_dumps({"error": "arguments must be an object"}), is_error=True)
        handler = self._tools.get(name) if isinstance(name, str) else None
        if handler is None:
            return _tool_result(_dumps({"error": f"Unknown tool: {name}"}), is_error=True)
        try:
            text = handler(arguments)
        except SluiceError as exc:
            return _tool_result(_dumps({"error": exc.message, "code": exc.code}), is_error=True)
        except Exception as exc:  # noqa: BLE001
            return _tool_result(_dumps({"error": str(exc), "code": "error"}), is_error=True)
        return _tool_result(text)

    def _tool_scrape(self, args: dict[str, Any]) -> str:
        url = _req(args, "url")
        fmt = args.get("format", "markdown")
        if fmt not in ("markdown", "json"):
            raise ValueError("Argument format must be 'markdown' or 'json'")
        cache = args.get("cache")
        if cache is not None and not isinstance(cache, bool):
            raise ValueError("Argument cache must be a boolean")
        doc = self.app.scrape(
            url,
            only_main=_opt_bool(args, "only_main", True),
            respect_robots=_opt_bool(args, "respect_robots", False),
            cache=cache,
            escalate=_opt_escalate(args),
            max_escalations=_opt_max_escalations(args),
            max_tokens=_opt_max_tokens(args),
        )
        if fmt == "json":
            return _dumps({"success": True, "data": doc.to_dict()})
        if _opt_bool(args, "frontmatter", True):
            return with_frontmatter(doc.markdown, doc.metadata.to_dict())
        return doc.markdown

    def _tool_crawl(self, args: dict[str, Any]) -> str:
        url = _req(args, "url")
        include_markdown = _opt_bool(args, "include_markdown", True)
        result = self.app.crawl(
            url,
            max_pages=_opt_int(args, "max_pages", 10, minimum=1, maximum=100),
            max_depth=_opt_int(args, "max_depth", 2, minimum=0, maximum=5),
            concurrency=_opt_int(args, "concurrency", 4, minimum=1, maximum=8),
            respect_robots=_opt_bool(args, "respect_robots", True),
            only_main=_opt_bool(args, "only_main", True),
            use_sitemap=_opt_bool(args, "use_sitemap", False),
            include_paths=_opt_str_list(args, "include_paths"),
            exclude_paths=_opt_str_list(args, "exclude_paths"),
            index=_opt_bool(args, "index", False),
            escalate=_opt_escalate(args),
            max_escalations=_opt_max_escalations(args),
            max_tokens=_opt_max_tokens(args),
        )
        pages = []
        for page in result.pages:
            item: dict[str, Any] = {
                "url": page.url,
                "depth": page.depth,
                "title": page.document.metadata.title,
                "escalation": page.document.escalation.to_dict(),
                "tokens": page.document.tokens,
            }
            if page.document.receipt is not None:
                item["receipt"] = page.document.receipt.to_dict()
            if include_markdown:
                item["markdown"] = page.document.markdown
            pages.append(item)
        payload = {
            "id": result.id,
            "status": result.status,
            "start_url": result.start_url,
            "completed": result.completed,
            "failed": result.failed,
            "pages": pages,
            "errors": [error.to_dict() for error in result.errors],
        }
        if result.escalation is not None:
            payload["escalation"] = result.escalation
        return _dumps(payload)

    def _tool_map(self, args: dict[str, Any]) -> str:
        entries = self.app.map(
            _req(args, "url"),
            limit=_opt_int(args, "limit", 50, minimum=1, maximum=1000),
            search=args.get("search") if isinstance(args.get("search"), str) else None,
            deep=_opt_bool(args, "deep", False),
            use_sitemap=_opt_bool(args, "use_sitemap", True),
            respect_robots=_opt_bool(args, "respect_robots", True),
            include_paths=_opt_str_list(args, "include_paths"),
            exclude_paths=_opt_str_list(args, "exclude_paths"),
        )
        return _dumps({"count": len(entries), "links": [entry.to_dict() for entry in entries]})

    def _tool_extract(self, args: dict[str, Any]) -> str:
        schema = args.get("schema")
        if not isinstance(schema, dict) or not schema:
            raise ValueError("Argument schema must be a non-empty object")
        model = args.get("model") if isinstance(args.get("model"), str) else None
        result = self.app.extract(
            _req(args, "url"),
            schema,
            use_llm=_opt_bool(args, "llm", False),
            only_main=_opt_bool(args, "only_main", True),
            respect_robots=_opt_bool(args, "respect_robots", False),
            model=model,
            escalate=_opt_escalate(args),
            max_escalations=_opt_max_escalations(args),
            max_tokens=_opt_max_tokens(args),
        )
        payload = {"url": result["url"], "extraction": result["extraction"], "data": result["data"]}
        if "escalation" in result:
            payload["escalation"] = result["escalation"]
        if "model" in result:
            payload["model"] = result["model"]
        if "tokens" in result:
            payload["tokens"] = result["tokens"]
        if isinstance(result.get("receipt"), dict):
            payload["receipt"] = result["receipt"]
        return _dumps(payload)

    def _tool_search(self, args: dict[str, Any]) -> str:
        engine = args.get("engine") if isinstance(args.get("engine"), str) else None
        results = self.app.search(
            _req(args, "query"),
            limit=_opt_int(args, "limit", 5, minimum=1, maximum=20),
            engine=engine,
            scrape=_opt_bool(args, "scrape", False),
            escalate=_opt_escalate(args),
            max_escalations=_opt_max_escalations(args),
            max_tokens=_opt_max_tokens(args),
        )
        return _dumps({"results": [result.to_dict() for result in results]})

    def _tool_kb_index(self, args: dict[str, Any]) -> str:
        result = self.app.index_url(
            _req(args, "url"),
            only_main=_opt_bool(args, "only_main", True),
            respect_robots=_opt_bool(args, "respect_robots", False),
            escalate=_opt_escalate(args),
            max_escalations=_opt_max_escalations(args),
        )
        return _dumps(result.to_dict())

    def _tool_kb_search(self, args: dict[str, Any]) -> str:
        url_filter = args.get("url_filter") if isinstance(args.get("url_filter"), str) else None
        hits = self.app.kb_search(
            _req(args, "query"),
            limit=_opt_int(args, "limit", 8, minimum=1, maximum=50),
            url_filter=url_filter,
        )
        return _dumps({"results": [hit.to_dict() for hit in hits]})

    # -- resources --------------------------------------------------------
    def _resources_list(self) -> dict[str, Any]:
        documents = self.app.storage.kb_list(limit=100)
        return {
            "resources": [
                {
                    "uri": f"sluice://kb/{doc['id']}",
                    "name": doc["title"] or doc["url"],
                    "description": doc["url"],
                    "mimeType": "text/markdown",
                }
                for doc in documents
            ]
        }

    def _resource_read(self, uri: str) -> dict[str, Any] | None:
        prefix = "sluice://kb/"
        if not uri.startswith(prefix):
            return None
        document = self.app.storage.kb_get_document(uri[len(prefix) :])
        if document is None:
            return None
        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "text/markdown",
                    "text": document["markdown"],
                }
            ]
        }


def run_mcp_server(app: Sluice, *, stdin: TextIO | None = None, stdout: TextIO | None = None) -> None:
    MCPServer(app, stdin=stdin, stdout=stdout).run()
