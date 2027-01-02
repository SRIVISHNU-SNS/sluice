"""Tests for the REST API server against a real loopback HTTP server."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import pytest

from sluice.quality import estimate_tokens
from sluice.server import create_server, openapi_spec


def _call(
    base: str,
    method: str,
    path: str,
    body: Any = None,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], Any]:
    data: bytes | None = None
    hdrs = dict(headers or {})
    if body is not None:
        data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    request = urllib.request.Request(base + path, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            status, raw, response_headers = response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        status, raw, response_headers = exc.code, exc.read(), dict(exc.headers)
    content_type = response_headers.get("Content-Type", "")
    if raw and "application/json" in content_type:
        return status, response_headers, json.loads(raw.decode("utf-8"))
    return status, response_headers, raw


def _start(app: Any, **kwargs: Any) -> tuple[Any, str, threading.Thread]:
    server = create_server(app, "127.0.0.1", 0, **kwargs)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{server.server_address[1]}", thread


def _stop(server: Any, thread: threading.Thread) -> None:
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)


@pytest.fixture()
def api(app: Any):
    server, base, thread = _start(app)
    try:
        yield base
    finally:
        _stop(server, thread)


@pytest.fixture()
def auth_api(app: Any):
    server, base, thread = _start(app, api_key="secret-key")
    try:
        yield base
    finally:
        _stop(server, thread)


def _poll_crawl(base: str, job_id: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    payload: dict[str, Any] = {}
    while time.time() < deadline:
        status, _, payload = _call(base, "GET", f"/v1/crawl/{job_id}")
        assert status == 200
        if payload["status"] != "running":
            return payload
        time.sleep(0.03)
    raise AssertionError(f"crawl job did not finish in time: {payload}")


def _poll_v2(base: str, path: str, timeout: float = 20.0) -> dict[str, Any]:
    deadline = time.time() + timeout
    payload: dict[str, Any] = {}
    while time.time() < deadline:
        status, _, payload = _call(base, "GET", path)
        assert status == 200, payload
        if payload["status"] != "scraping":
            return payload
        time.sleep(0.03)
    raise AssertionError(f"v2 job did not finish in time: {payload}")


def test_health_landing_openapi_and_cors(api: str) -> None:
    status, headers, payload = _call(api, "GET", "/health")
    assert status == 200
    assert payload["status"] == "ok" and payload["service"] == "sluice"
    assert isinstance(payload["uptime_s"], (int, float))
    assert headers["Access-Control-Allow-Origin"] == "*"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert "no-store" in headers["Cache-Control"]

    status, _, body = _call(api, "GET", "/")
    assert status == 200
    assert b"<title>Sluice API</title>" in body and b"/v1/scrape" in body

    status, _, head = _call(api, "HEAD", "/health")
    assert status == 200 and head == b"" and int(headers["Content-Length"]) > 0

    status, _, spec = _call(api, "GET", "/v1/openapi.json")
    assert status == 200 and spec["openapi"] == "3.0.3"
    assert "/v1/scrape" in spec["paths"] and "security" not in spec
    assert openapi_spec(auth_enabled=True)["security"] == [{"bearerAuth": []}]

    status, headers, body = _call(api, "OPTIONS", "/v1/scrape")
    assert status == 204 and body == b""
    assert headers["Access-Control-Allow-Methods"] == "GET, POST, DELETE, OPTIONS"
    assert "Authorization" in headers["Access-Control-Allow-Headers"]

    status, _, payload = _call(api, "GET", "/does-not-exist")
    assert status == 404 and payload["success"] is False and payload["error"]["code"] == "not_found"
    status, _, payload = _call(api, "POST", "/v1/nope", {"x": 1})
    assert status == 404 and payload["error"]["code"] == "not_found"
    status, _, payload = _call(api, "DELETE", "/v1/nope")
    assert status == 404 and payload["error"]["code"] == "not_found"


def test_scrape_endpoint(clean_site, api: str) -> None:
    url = clean_site.url("/article")
    status, headers, payload = _call(
        api,
        "POST",
        "/v1/scrape",
        {"url": url, "includeHtml": True, "chunk": True, "frontmatter": True, "maxChars": 300, "overlap": 30},
    )
    assert status == 200
    assert "application/json" in headers["Content-Type"]
    assert payload["success"] is True
    data = payload["data"]
    assert data["markdown"].startswith("---\n")
    assert "# The Sluice Article" in data["markdown"]
    assert data["metadata"]["title"] == "The Sluice Article"
    assert "<article" in data["html"]
    assert data["chunks"] and data["chunks"][0]["url"] == url
    assert data["text"].startswith("The Sluice Article")

    # snake_case aliases and whole-page mode work too.
    status, _, full = _call(api, "POST", "/v1/scrape", {"url": url, "only_main": False, "formats": ["markdown"]})
    assert status == 200
    assert "Great post! First!" in full["data"]["markdown"]
    assert "html" not in full["data"]


def test_scrape_validation_and_error_mapping(clean_site, api: str) -> None:
    status, _, payload = _call(api, "POST", "/v1/scrape", {})
    assert status == 400 and payload["error"]["code"] == "invalid_request"
    assert "url" in payload["error"]["message"]
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": "   "})
    assert status == 400
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": 123})
    assert status == 400
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/tiny"), "onlyMain": "yes"})
    assert status == 400 and "onlyMain" in payload["error"]["message"]
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/tiny"), "maxChars": 50})
    assert status == 400
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/tiny"), "cacheTtl": "soon"})
    assert status == 400
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/tiny"), "formats": "markdown"})
    assert status == 400

    status, _, payload = _call(api, "POST", "/v1/scrape", b"{not json", {"Content-Type": "application/json"})
    assert status == 400 and payload["error"]["code"] == "invalid_json"
    status, _, payload = _call(api, "POST", "/v1/scrape", b"[]", {"Content-Type": "application/json"})
    assert status == 400 and payload["error"]["code"] == "invalid_json"
    status, _, payload = _call(api, "POST", "/v1/scrape", b"", {"Content-Type": "application/json"})
    assert status == 400 and payload["error"]["code"] == "invalid_json"

    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": "ftp://example.com/file"})
    assert status == 400 and payload["error"]["code"] == "invalid_url"
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/status/404")})
    assert status == 404 and payload["error"]["code"] == "http_error"
    assert payload["error"]["details"]["status"] == 404
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": clean_site.url("/file.bin")})
    assert status == 415 and payload["error"]["code"] == "unsupported_content"
    status, _, payload = _call(
        api, "POST", "/v1/scrape", {"url": clean_site.url("/private/secret"), "respectRobots": True}
    )
    assert status == 403 and payload["error"]["code"] == "robots_disallowed"


def test_map_endpoint(clean_site, api: str) -> None:
    status, _, payload = _call(api, "POST", "/v1/map", {"url": clean_site.url("/")})
    assert status == 200 and payload["success"] is True
    urls = [link["url"] for link in payload["links"]]
    assert payload["count"] == len(urls)
    assert clean_site.url("/article") in urls
    assert clean_site.url("/private/secret") not in urls
    assert payload["links"][0]["source"] == "start"

    status, _, limited = _call(
        api,
        "POST",
        "/v1/map",
        {"url": clean_site.url("/"), "limit": 2, "useSitemap": False, "includePaths": [r"/docs|/article"]},
    )
    assert status == 200
    assert [link["url"] for link in limited["links"]] == [clean_site.url("/article"), clean_site.url("/docs/")]

    status, _, deep = _call(api, "POST", "/v1/map", {"url": clean_site.url("/"), "deep": True, "search": "usage"})
    assert status == 200 and [link["url"] for link in deep["links"]] == [clean_site.url("/docs/usage")]

    for bad, fragment in (
        ({"url": clean_site.url("/"), "search": 5}, "search"),
        ({"url": clean_site.url("/"), "maxFetch": 0}, "maxFetch"),
        ({"url": clean_site.url("/"), "maxFetch": True}, "maxFetch"),
        ({"url": clean_site.url("/"), "limit": 0}, "limit"),
        ({"url": clean_site.url("/"), "useSitemap": "yes"}, "useSitemap"),
        ({"url": clean_site.url("/"), "includePaths": "docs"}, "includePaths"),
    ):
        status, _, payload = _call(api, "POST", "/v1/map", bad)
        assert status == 400 and payload["error"]["code"] == "invalid_request", bad
        assert fragment in payload["error"]["message"]


def test_extract_endpoint(clean_site, api: str) -> None:
    url = clean_site.url("/article")
    schema = {"title": "h1", "author": {"selector": ".byline", "regex": "By (.+)"}}
    status, _, payload = _call(api, "POST", "/v1/extract", {"url": url, "schema": schema})
    assert status == 200 and payload["success"] is True
    assert payload["extraction"] == "rules" and "model" not in payload
    assert payload["data"] == {"title": "The Sluice Article", "author": "Grace Hopper"}
    assert payload["metadata"]["title"] == "The Sluice Article"
    assert payload["url"] == url
    status, _, payload = _call(api, "POST", "/v1/extract", {"url": url, "schema": schema, "use_llm": True})
    assert status == 422 and payload["error"]["code"] == "llm_error"
    for bad in (
        {"url": url},
        {"url": url, "schema": {}},
        {"url": url, "schema": "h1"},
        {"url": url, "schema": schema, "model": 5},
        {"schema": schema},
    ):
        status, _, payload = _call(api, "POST", "/v1/extract", bad)
        assert status == 400 and payload["error"]["code"] == "invalid_request", bad


def test_search_endpoint(clean_site, api: str, app) -> None:
    def fake_ddg(query: str, limit: int) -> list[dict[str, str]]:
        rows = [
            {"title": "Featured", "url": clean_site.url("/article"), "snippet": "One"},
            {"title": "Install", "url": clean_site.url("/docs/install"), "snippet": "Two"},
        ]
        return rows[:limit]

    app.search_client._search_ddg = fake_ddg  # type: ignore[method-assign]
    status, _, payload = _call(api, "POST", "/v1/search", {"query": "sluice", "limit": 1})
    assert status == 200
    assert [item["title"] for item in payload["data"]] == ["Featured"]
    assert payload["data"][0]["position"] == 1
    status, _, payload = _call(api, "POST", "/v1/search", {"query": "sluice", "limit": 2, "scrape": True})
    assert status == 200
    assert payload["data"][0]["markdown"].startswith("# The Sluice Article")
    for bad in (
        {"query": ""},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 51},
        {"query": "x", "engine": 7},
        {"query": "x", "scrape": "yes"},
    ):
        status, _, payload = _call(api, "POST", "/v1/search", bad)
        assert status == 400 and payload["error"]["code"] == "invalid_request", bad


def test_batch_endpoint(clean_site, api: str) -> None:
    urls = [clean_site.url("/article"), clean_site.url("/status/404"), clean_site.url("/plain.txt")]
    status, _, payload = _call(api, "POST", "/v1/batch", {"urls": urls, "includeHtml": True})
    assert status == 200 and payload["success"] is True
    assert payload["total"] == 3 and payload["completed"] == 2 and payload["failed"] == 1
    assert [item["success"] for item in payload["results"]] == [True, True, False]
    assert payload["results"][0]["data"]["html"].lstrip().lower().startswith("<!doctype html>")
    assert payload["results"][2]["error"]["code"] == "http_error"
    status, _, plain = _call(api, "POST", "/v1/batch", {"urls": [urls[0]]})
    assert "html" not in plain["results"][0]["data"]
    for bad in (
        {},
        {"urls": []},
        {"urls": "https://example.com"},
        {"urls": [""]},
        {"urls": ["https://example.com"] * 201},
        {"urls": ["https://example.com"], "concurrency": 0},
        {"urls": ["https://example.com"], "concurrency": 99},
    ):
        status, _, payload = _call(api, "POST", "/v1/batch", bad)
        assert status == 400 and payload["error"]["code"] == "invalid_request", bad


def test_crawl_endpoint_lifecycle(clean_site, api: str) -> None:
    status, _, started = _call(
        api,
        "POST",
        "/v1/crawl",
        {"url": clean_site.url("/"), "maxPages": 3, "maxDepth": 1, "concurrency": 1},
    )
    assert status == 202
    assert started["success"] is True and started["status"] == "running"
    job_id = started["id"]
    assert started["url"] == f"/v1/crawl/{job_id}"

    final = _poll_crawl(api, job_id)
    assert final["status"] == "completed"
    assert final["total"] == 3 and final["completed"] == 3 and final["failed"] == 0
    urls = [page["url"] for page in final["data"]]
    assert urls == [clean_site.url("/"), clean_site.url("/article"), clean_site.url("/docs/")]
    assert final["errors"] == []

    status, _, payload = _call(api, "DELETE", f"/v1/crawl/{job_id}")
    assert status == 409 and payload["error"]["code"] == "conflict"
    status, _, payload = _call(api, "GET", "/v1/crawl/missing-id")
    assert status == 404 and payload["error"]["code"] == "not_found"


def test_crawl_endpoint_validation(clean_site, api: str) -> None:
    for bad, expected in (
        ({"url": "ftp://example.com/x"}, 400),
        ({"url": ""}, 400),
        ({"url": clean_site.url("/"), "maxPages": 0}, 400),
        ({"url": clean_site.url("/"), "maxDepth": 99}, 400),
        ({"url": clean_site.url("/"), "delay": -1}, 400),
        ({"url": clean_site.url("/"), "concurrency": 0}, 400),
        ({"url": clean_site.url("/"), "excludePaths": ["(unclosed"]}, 400),
    ):
        status, _, payload = _call(api, "POST", "/v1/crawl", bad)
        assert status == expected, (bad, payload)
        assert payload["error"]["code"] in ("invalid_request", "invalid_url", "config_error")
    # A minimal valid request is accepted asynchronously; wait for it to finish
    # so the shared app is not torn down while the job thread is still running.
    status, _, payload = _call(
        api, "POST", "/v1/crawl", {"url": clean_site.url("/"), "respectRobots": True, "maxPages": 1}
    )
    assert status == 202
    final = _poll_crawl(api, payload["id"])
    assert final["status"] == "completed" and final["completed"] == 1


def test_crawl_endpoint_records_and_cancels_jobs(clean_site, api: str, app) -> None:
    running_id = app.storage.create_job("crawl", {"url": clean_site.url("/")})
    status, _, payload = _call(api, "DELETE", f"/v1/crawl/{running_id}")
    assert status == 202 and payload["status"] == "cancelling"
    assert app.storage.is_cancel_requested(running_id) is True
    status, _, payload = _call(api, "DELETE", "/v1/crawl/does-not-exist")
    assert status == 404

    # A failed crawl records its error and surfaces it when polled.
    failed_id = app.storage.create_job(
        "crawl", {"url": clean_site.url("/private/secret"), "respect_robots": True}
    )
    from sluice.errors import RobotDisallowedError

    with pytest.raises(RobotDisallowedError):
        app.crawl(clean_site.url("/private/secret"), job_id=failed_id)
    status, _, payload = _call(api, "GET", f"/v1/crawl/{failed_id}")
    assert status == 200 and payload["status"] == "failed"
    assert payload["error"]["code"] == "robots_disallowed"


def test_kb_endpoints(clean_site, api: str, app) -> None:
    article = clean_site.url("/article")
    status, _, indexed = _call(api, "POST", "/v1/kb/index", {"url": article})
    assert status == 200 and indexed["success"] is True
    doc_id = indexed["data"]["document_id"]
    assert indexed["data"]["chunks"] >= 1
    install_url = clean_site.url("/docs/install")
    status, _, indexed2 = _call(api, "POST", "/v1/kb/index", {"url": install_url, "max_chars": 500})
    assert status == 200

    status, _, found = _call(api, "POST", "/v1/kb/search", {"query": "sluice markdown", "limit": 3})
    assert status == 200
    assert found["data"] and found["data"][0]["url"] == article
    assert {"chunk_id", "url", "title", "score", "text", "snippet", "heading_path"} <= set(found["data"][0])
    status, _, filtered = _call(
        api, "POST", "/v1/kb/search", {"query": "install", "urlFilter": clean_site.url("/docs/")}
    )
    assert status == 200
    assert filtered["data"] and all(hit["url"].startswith(clean_site.url("/docs/")) for hit in filtered["data"])

    status, _, stats = _call(api, "GET", "/v1/kb/stats")
    assert status == 200 and stats["stats"]["documents"] == 2
    status, _, docs = _call(api, "GET", "/v1/kb/documents")
    assert status == 200 and len(docs["documents"]) == 2
    status, _, doc = _call(api, "GET", f"/v1/kb/documents/{doc_id}")
    assert status == 200 and doc["document"]["markdown"].startswith("# The Sluice Article")
    status, _, doc = _call(api, "GET", f"/v1/kb/documents/{article}")
    assert status == 200 and doc["document"]["id"] == doc_id
    status, _, payload = _call(api, "GET", "/v1/kb/documents/missing")
    assert status == 404 and payload["error"]["code"] == "not_found"
    status, _, payload = _call(api, "DELETE", f"/v1/kb/documents/{doc_id}")
    assert status == 200 and payload["deleted"] == 1
    status, _, payload = _call(api, "DELETE", f"/v1/kb/documents/{doc_id}")
    assert status == 404
    status, _, payload = _call(api, "DELETE", f"/v1/kb/documents/{install_url}")
    assert status == 200 and payload["deleted"] == 1

    for bad in (
        {"query": ""},
        {"query": "x", "limit": 0},
        {"query": "x", "urlFilter": 5},
    ):
        status, _, payload = _call(api, "POST", "/v1/kb/search", bad)
        assert status == 400 and payload["error"]["code"] == "invalid_request", bad
    for bad in (
        {},
        {"url": article, "maxChars": 50},
        {"url": article, "overlap": -1},
        {"url": "ftp://example.com/x"},
    ):
        status, _, payload = _call(api, "POST", "/v1/kb/index", bad)
        assert status == 400, bad


def test_jobs_endpoints(clean_site, api: str, app) -> None:
    job_id = app.storage.create_job("crawl", {"url": clean_site.url("/")})
    status, _, payload = _call(api, "GET", "/v1/jobs")
    assert status == 200 and any(job["id"] == job_id for job in payload["jobs"])
    status, _, payload = _call(api, "GET", f"/v1/jobs/{job_id[:8]}")
    assert status == 200 and payload["job"]["id"] == job_id
    status, _, payload = _call(api, "GET", "/v1/jobs/missing")
    assert status == 404
    status, _, payload = _call(api, "DELETE", f"/v1/jobs/{job_id}")
    assert status == 200 and payload["deleted"] is True
    status, _, payload = _call(api, "DELETE", f"/v1/jobs/{job_id}")
    assert status == 404


def test_auth_enforced_on_v1_routes(clean_site, auth_api: str) -> None:
    body = {"url": clean_site.url("/tiny")}
    status, _, payload = _call(auth_api, "POST", "/v1/scrape", body)
    assert status == 401 and payload["error"]["code"] == "unauthorized"
    status, _, payload = _call(auth_api, "POST", "/v1/scrape", body, {"Authorization": "Bearer wrong"})
    assert status == 401
    status, _, payload = _call(auth_api, "POST", "/v1/scrape", body, {"Authorization": "Bearer secret-key"})
    assert status == 200 and payload["success"] is True
    status, _, payload = _call(auth_api, "POST", "/v1/scrape", body, {"X-API-Key": "secret-key"})
    assert status == 200 and payload["success"] is True
    status, _, payload = _call(auth_api, "GET", "/v1/kb/stats")
    assert status == 401
    status, _, payload = _call(auth_api, "GET", "/v1/kb/stats", headers={"X-API-Key": "secret-key"})
    assert status == 200
    status, _, payload = _call(auth_api, "DELETE", "/v1/jobs/x")
    assert status == 401
    # Health, landing page, OpenAPI and CORS preflight stay public.
    assert _call(auth_api, "GET", "/health")[0] == 200
    assert _call(auth_api, "GET", "/")[0] == 200
    status, _, spec = _call(auth_api, "GET", "/v1/openapi.json")
    assert status == 200 and spec["security"] == [{"bearerAuth": []}]
    assert _call(auth_api, "OPTIONS", "/v1/scrape")[0] == 204
    assert _call(auth_api, "POST", "/v1/unknown", body)[0] == 404


def test_request_without_content_length_is_rejected(api: str) -> None:
    import http.client

    host_port = api.removeprefix("http://")
    host, port = host_port.split(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        connection.putrequest("POST", "/v1/scrape")
        connection.putheader("Content-Type", "application/json")
        connection.endheaders()
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        assert response.status == 411 and payload["error"]["code"] == "length_required"
    finally:
        connection.close()


def test_oversized_body_is_rejected(api: str) -> None:
    import http.client

    from sluice.server import MAX_BODY_BYTES

    host_port = api.removeprefix("http://")
    host, port = host_port.split(":")
    connection = http.client.HTTPConnection(host, int(port), timeout=10)
    try:
        connection.putrequest("POST", "/v1/scrape")
        connection.putheader("Content-Type", "application/json")
        connection.putheader("Content-Length", str(MAX_BODY_BYTES + 1))
        connection.endheaders()
        response = connection.getresponse()
        payload = json.loads(response.read().decode("utf-8"))
        assert response.status == 413 and payload["error"]["code"] == "payload_too_large"
    finally:
        connection.close()


def _enable_fixture_cloud(app: Any, clean_site: Any) -> None:
    app.config.browser_command = ""
    app.config.cloud_endpoint = clean_site.url("/cloud/render")
    app.config.cloud_api_key = "test-cloud-key"


def test_escalation_endpoints_and_openapi(clean_site, api: str, app) -> None:
    _enable_fixture_cloud(app, clean_site)
    js_url = clean_site.url("/js-shell")

    status, _, spec = _call(api, "GET", "/v1/openapi.json")
    assert status == 200
    schemas = spec["components"]["schemas"]
    assert schemas["EscalationOptions"]["properties"]["escalate"]["enum"] == [
        "auto",
        "never",
        "browser",
        "cloud",
    ]
    assert "tier" in schemas["EscalationInfo"]["properties"]
    assert "escalation controls" in spec["info"]["description"]
    status, _, landing = _call(api, "GET", "/")
    assert status == 200 and b"Adaptive escalation" in landing

    # Auto escalation over REST uses the cloud fallback and reports transparency fields.
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": js_url, "escalate": "auto"})
    assert status == 200 and payload["success"] is True
    data = payload["data"]
    assert data["markdown"].startswith("# Rendered page for /js-shell")
    info = data["escalation"]
    assert info["tier"] == "cloud" and info["escalated"] is True
    assert info["tried"] == ["browser", "cloud"]
    assert "empty_app_root" in info["signals"]
    assert any("local browser disabled" in error for error in info["errors"])
    assert info["budget"] == {"limit": 10, "used": 2, "remaining": 8}
    assert clean_site.state.cloud_requests

    # snake_case and camelCase escalation_mode aliases and never mode.
    status, _, never = _call(
        api, "POST", "/v1/scrape", {"url": js_url, "escalation_mode": "never", "max_escalations": 0}
    )
    assert status == 200
    assert never["data"]["escalation"]["mode"] == "never"
    assert never["data"]["escalation"]["tier"] == "fast"
    status, _, forced = _call(
        api, "POST", "/v1/scrape", {"url": js_url, "escalationMode": "cloud", "maxEscalations": 1}
    )
    assert status == 200 and forced["data"]["escalation"]["reason"] == "forced cloud rendering"
    assert forced["data"]["escalation"]["budget"] == {"limit": 1, "used": 1, "remaining": 0}

    # Extract includes escalation info.
    status, _, extracted = _call(
        api,
        "POST",
        "/v1/extract",
        {"url": js_url, "schema": {"title": "h1"}, "escalate": "cloud", "maxEscalations": 1},
    )
    assert status == 200
    assert extracted["data"]["title"] == "Rendered page for /js-shell"
    assert extracted["escalation"]["tier"] == "cloud"

    # Batch shares the budget and reports both per-document and summary escalation.
    status, _, batch = _call(
        api,
        "POST",
        "/v1/batch",
        {"urls": [js_url], "escalate": "cloud", "maxEscalations": 1},
    )
    assert status == 200
    assert batch["escalation"]["escalated"] == 1
    assert batch["escalation"]["budget"] == {"limit": 1, "used": 1, "remaining": 0}
    assert batch["results"][0]["data"]["escalation"]["tier"] == "cloud"

    # Search scraping includes escalation info on each scraped result.
    def fake_ddg(self: Any, query: str, limit: int) -> list[dict[str, str]]:
        return [{"title": "Shell", "url": js_url, "snippet": "One"}][:limit]

    app.search_client._search_ddg = fake_ddg.__get__(app.search_client)  # type: ignore[method-assign]
    status, _, searched = _call(
        api,
        "POST",
        "/v1/search",
        {"query": "shell", "scrape": True, "escalate": "cloud", "maxEscalations": 1},
    )
    assert status == 200
    assert searched["data"][0]["escalation"]["tier"] == "cloud"

    # KB index accepts escalation controls.
    status, _, indexed = _call(
        api,
        "POST",
        "/v1/kb/index",
        {"url": js_url, "escalate": "cloud", "maxEscalations": 1},
    )
    assert status == 200 and indexed["data"]["chunks"] >= 1

    # Crawl accepts escalation controls and stores the summary in the finished job.
    status, _, started = _call(
        api,
        "POST",
        "/v1/crawl",
        {
            "url": js_url,
            "maxPages": 1,
            "maxDepth": 0,
            "respectRobots": False,
            "escalate": "cloud",
            "maxEscalations": 1,
        },
    )
    assert status == 202
    final = _poll_crawl(api, started["id"])
    assert final["status"] == "completed"
    assert final["escalation"]["budget"] == {"limit": 1, "used": 1, "remaining": 0}
    assert final["data"][0]["escalation"]["tier"] == "cloud"


def test_escalation_endpoint_validation(clean_site, api: str) -> None:
    tiny = clean_site.url("/tiny")
    endpoints = [
        ("/v1/scrape", {"url": tiny}),
        ("/v1/batch", {"urls": [tiny]}),
        ("/v1/extract", {"url": tiny, "schema": {"title": "h1"}}),
        ("/v1/search", {"query": "x"}),
        ("/v1/kb/index", {"url": tiny}),
        ("/v1/crawl", {"url": tiny}),
    ]
    for path, base in endpoints:
        for extra in (
            {"escalate": "headless"},
            {"escalation_mode": 5},
            {"maxEscalations": -1},
            {"maxEscalations": True},
            {"max_escalations": "2"},
            {"maxEscalations": 1.5},
        ):
            status, _, payload = _call(api, "POST", path, {**base, **extra})
            assert status == 400, (path, extra, payload)
            assert payload["error"]["code"] == "invalid_request"


def test_v2_scrape_formats_metadata_and_leniency(clean_site, api: str) -> None:
    url = clean_site.url("/article")
    status, _, payload = _call(
        api,
        "POST",
        "/v2/scrape",
        {
            "url": url,
            "formats": [
                "markdown",
                "html",
                "rawHtml",
                "links",
                {"type": "links", "includeText": True},
                "text",
                "screenshot",
            ],
            "proxy": "auto",
            "mobile": True,
            "storeInCache": True,
        },
    )
    assert status == 200 and payload["success"] is True
    data = payload["data"]
    assert data["markdown"].startswith("# The Sluice Article")
    assert "<article" in data["html"] and data["rawHtml"].lstrip().lower().startswith("<!doctype html>")
    assert data["text"].startswith("The Sluice Article")
    assert all(isinstance(link, str) for link in data["links"])
    assert clean_site.url("/docs/install") in data["links"]
    assert {"url": clean_site.url("/docs/install"), "text": "installation guides"} in data["linksWithText"]
    meta = data["metadata"]
    assert meta["sourceURL"] == url and meta["url"] == url
    assert meta["statusCode"] == 200 and meta["contentType"].startswith("text/html")
    assert meta["title"] == "The Sluice Article"
    assert meta["author"] == "Grace Hopper"
    assert meta["language"] == "en"
    assert meta["keywords"] == ["water", "web", "testing"]
    assert meta["ogImage"] == clean_site.url("/images/cover.png")
    assert meta["publishedTime"] == "2024-01-02T03:04:05Z"
    assert meta["headings"] and meta["headings"][0]["text"] == "The Sluice Article"
    assert meta["jsonLd"] and meta["cacheState"] == "miss"
    assert "creditsUsed" not in meta
    assert "screenshot" in data["warning"]
    assert data["escalation"]["tier"] == "fast"

    status, _, payload = _call(
        api,
        "POST",
        "/v2/scrape",
        {
            "url": url,
            "formats": [{"type": "markdown"}],
            "only_main": False,
            "include_html": True,
            "frontmatter": True,
            "chunk": True,
            "max_chars": 300,
            "overlap": 30,
            "cache": False,
        },
    )
    assert status == 200
    data = payload["data"]
    assert data["markdown"].startswith("---\n")
    assert "Great post! First!" in data["markdown"]
    assert "<article" in data["html"]
    assert data["chunks"] and data["chunks"][0]["url"] == url

    status, _, payload = _call(api, "POST", "/v2/scrape", {"url": url})
    assert status == 200
    data = payload["data"]
    assert "markdown" in data
    assert "html" not in data and "links" not in data and "text" not in data

    status, _, payload = _call(api, "POST", "/v2/scrape", {"url": url, "formats": ["html"]})
    assert status == 200
    assert "html" in payload["data"] and "markdown" not in payload["data"]

    status, _, payload = _call(api, "POST", "/v2/scrape", {"url": url, "formats": ["summary"]})
    assert status == 200
    assert "markdown" not in payload["data"] and "summary" in payload["data"]["warning"]

    status, _, payload = _call(
        api,
        "POST",
        "/v2/scrape",
        {
            "url": url,
            "formats": ["markdown"],
            "actions": [{"type": "wait", "milliseconds": 10}],
            "waitFor": 500,
            "includeTags": ["main"],
            "excludeTags": ["footer"],
            "onlyCleanContent": True,
            "headers": {"X-Test": "1"},
        },
    )
    assert status == 200
    warning = payload["data"]["warning"]
    for fragment in ("actions", "waitFor", "includeTags", "excludeTags", "onlyCleanContent", "headers"):
        assert fragment in warning


def test_v2_scrape_validation_and_errors(clean_site, api: str) -> None:
    url = clean_site.url("/article")
    for path, body in (
        ("/v2/scrape", {}),
        ("/v2/scrape", {"url": "   "}),
        ("/v2/scrape", {"url": url, "formats": "markdown"}),
        ("/v2/scrape", {"url": url, "formats": [{"type": 5}]}),
        ("/v2/scrape", {"url": url, "onlyMainContent": "yes"}),
        ("/v2/scrape", {"url": url, "waitFor": "soon"}),
        ("/v2/scrape", {"url": url, "actions": "click"}),
        ("/v2/scrape", {"url": url, "headers": []}),
        ("/v2/scrape", {"url": url, "cacheTtl": "soon"}),
        ("/v2/scrape", {"url": url, "maxEscalations": -1}),
        ("/v2/scrape", {"url": url, "escalate": "headless"}),
    ):
        status, _, payload = _call(api, "POST", path, body)
        assert status == 400, (body, payload)
        assert payload["success"] is False and isinstance(payload["error"], str)
        assert payload["code"] == "invalid_request", payload

    for body, expected_status, expected_code in (
        ({"url": "ftp://example.com/file"}, 400, "invalid_url"),
        ({"url": clean_site.url("/status/404")}, 404, "http_error"),
        ({"url": clean_site.url("/file.bin")}, 415, "unsupported_content"),
        ({"url": clean_site.url("/private/secret"), "respectRobots": True}, 403, "robots_disallowed"),
    ):
        status, _, payload = _call(api, "POST", "/v2/scrape", body)
        assert status == expected_status, (body, payload)
        assert payload["success"] is False and isinstance(payload["error"], str)
        assert payload["code"] == expected_code
    status, _, payload = _call(api, "POST", "/v2/scrape", {"url": clean_site.url("/status/404")})
    assert payload["details"]["status"] == 404

    status, _, payload = _call(api, "POST", "/v2/scrape", b"{not json", {"Content-Type": "application/json"})
    assert status == 400 and payload["code"] == "invalid_json"
    assert isinstance(payload["error"], str)
    for method, path in (
        ("POST", "/v2/nope"),
        ("GET", "/v2/nope"),
        ("DELETE", "/v2/nope"),
        ("GET", "/v2/crawl/missing"),
        ("GET", "/v2/crawl/missing/errors"),
        ("GET", "/v2/batch/scrape/missing"),
        ("GET", "/v2/batch/scrape/missing/errors"),
    ):
        status, _, payload = _call(api, method, path, {"x": 1} if method == "POST" else None)
        assert status == 404, (method, path, payload)
        assert payload["success"] is False and payload["code"] == "not_found"
        assert isinstance(payload["error"], str)


def test_v2_map(clean_site, api: str) -> None:
    status, _, payload = _call(api, "POST", "/v2/map", {"url": clean_site.url("/")})
    assert status == 200 and payload["success"] is True and payload["sitemapFound"] is True
    links = payload["links"]
    urls = [link["url"] for link in links]
    assert clean_site.url("/article") in urls and clean_site.url("/docs/install") in urls
    assert clean_site.url("/private/secret") not in urls and clean_site.url("/file.bin") not in urls
    assert all("source" not in link for link in links)
    assert any(link.get("title") for link in links)

    status, _, payload = _call(api, "POST", "/v2/map", {"url": clean_site.url("/"), "sitemap": "skip"})
    assert status == 200 and payload["sitemapFound"] is False
    assert clean_site.url("/article") in [link["url"] for link in payload["links"]]

    status, _, payload = _call(
        api, "POST", "/v2/map", {"url": clean_site.url("/"), "sitemap": "only", "limit": 10}
    )
    assert status == 200 and payload["sitemapFound"] is True
    urls = [link["url"] for link in payload["links"]]
    assert clean_site.url("/article") in urls and clean_site.url("/") not in urls
    assert len(urls) <= 10

    status, _, payload = _call(
        api,
        "POST",
        "/v2/map",
        {
            "url": clean_site.url("/"),
            "deep": True,
            "search": "usage",
            "includeSubdomains": False,
            "ignoreQueryParameters": True,
            "timeout": 5000,
            "sitemap": "skip",
        },
    )
    assert status == 200 and [link["url"] for link in payload["links"]] == [
        clean_site.url("/docs/usage")
    ]

    for bad, code in (
        ({"url": "ftp://example.com/x"}, "invalid_url"),
        ({"url": clean_site.url("/"), "search": 5}, "invalid_request"),
        ({"url": clean_site.url("/"), "limit": 0}, "invalid_request"),
        ({"url": clean_site.url("/"), "limit": 10001}, "invalid_request"),
        ({"url": clean_site.url("/"), "sitemap": "sometimes"}, "invalid_request"),
        ({"url": clean_site.url("/"), "includeSubdomains": "yes"}, "invalid_request"),
        ({"url": clean_site.url("/"), "includePaths": "docs"}, "invalid_request"),
        ({"url": clean_site.url("/"), "includePaths": ["(unclosed"]}, "invalid_request"),
        ({"url": clean_site.url("/"), "timeout": "soon"}, "invalid_request"),
    ):
        status, _, payload = _call(api, "POST", "/v2/map", bad)
        assert status == 400, (bad, payload)
        assert payload["code"] == code, (bad, payload)
        assert isinstance(payload["error"], str)


def test_v2_search(clean_site, api: str, app) -> None:
    article = clean_site.url("/article")
    install = clean_site.url("/docs/install")

    def set_rows(rows: list[dict[str, str]]) -> None:
        def fake_ddg(query: str, limit: int) -> list[dict[str, str]]:
            return rows[:limit]

        app.search_client._search_ddg = fake_ddg  # type: ignore[method-assign]

    set_rows(
        [
            {"title": "Featured", "url": article, "snippet": "One"},
            {"title": "Install", "url": install, "snippet": "Two"},
            {"title": "Broken", "url": "not a url", "snippet": "Bad"},
            {"title": "External", "url": "https://example.invalid/x", "snippet": "External"},
        ]
    )
    status, _, payload = _call(api, "POST", "/v2/search", {"query": "sluice", "limit": 10})
    assert status == 200 and payload["success"] is True
    assert list(payload["data"].keys()) == ["web"]
    web = payload["data"]["web"]
    assert [item["position"] for item in web] == [1, 2, 3]
    assert web[0] == {
        "title": "Featured",
        "url": article,
        "position": 1,
        "description": "One",
    }
    assert "markdown" not in web[0]
    assert "invalid" in payload["warning"]

    status, _, payload = _call(
        api, "POST", "/v2/search", {"query": "sluice", "limit": 10, "includeDomains": ["127.0.0.1"]}
    )
    assert status == 200 and len(payload["data"]["web"]) == 2
    status, _, payload = _call(
        api, "POST", "/v2/search", {"query": "sluice", "limit": 10, "excludeDomains": ["127.0.0.1"]}
    )
    assert status == 200 and [item["title"] for item in payload["data"]["web"]] == ["External"]
    status, _, payload = _call(
        api, "POST", "/v2/search", {"query": "sluice", "limit": 10, "includeDomains": ["example.invalid"]}
    )
    assert status == 200 and [item["title"] for item in payload["data"]["web"]] == ["External"]
    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {"query": "x", "includeDomains": ["a.com"], "excludeDomains": ["b.com"]},
    )
    assert status == 400 and payload["code"] == "invalid_request"

    set_rows(
        [
            {"title": "Featured", "url": article, "snippet": "One"},
            {"title": "Install", "url": install, "snippet": "Two"},
        ]
    )
    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {"query": "sluice", "limit": 10, "scrapeOptions": {"onlyMainContent": True}},
    )
    assert status == 200
    assert all("markdown" not in item for item in payload["data"]["web"])
    assert "warning" not in payload

    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {
            "query": "sluice",
            "limit": 2,
            "scrapeOptions": {"formats": ["markdown", "links"], "onlyMainContent": True},
        },
    )
    assert status == 200
    web = payload["data"]["web"]
    assert len(web) == 2
    assert web[0]["title"] == "The Sluice Article"
    assert web[0]["markdown"].startswith("# The Sluice Article")
    assert web[0]["metadata"]["sourceURL"] == article
    assert all(isinstance(link, str) for link in web[0]["links"])
    assert web[0]["position"] == 1 and "escalation" in web[0]
    assert web[1]["markdown"].startswith("# Installation")

    status, _, payload = _call(
        api, "POST", "/v2/search", {"query": "sluice", "limit": 1, "scrape": True}
    )
    assert status == 200 and payload["data"]["web"][0]["markdown"].startswith("# The Sluice Article")

    set_rows(
        [
            {"title": "Missing", "url": clean_site.url("/status/404"), "snippet": "Missing page"},
            {"title": "Featured", "url": article, "snippet": "One"},
        ]
    )
    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {"query": "sluice", "limit": 2, "scrapeOptions": {"formats": ["markdown"]}},
    )
    assert status == 200
    assert "markdown" not in payload["data"]["web"][0]
    assert payload["data"]["web"][0]["position"] == 1
    assert payload["data"]["web"][1]["markdown"].startswith("# The Sluice Article")
    assert "Failed to scrape" in payload["warning"]

    def raise_if_called(query: str, limit: int) -> list[dict[str, str]]:
        raise AssertionError("search engine should not be called")

    app.search_client._search_ddg = raise_if_called  # type: ignore[method-assign]
    status, _, payload = _call(
        api, "POST", "/v2/search", {"query": "sluice", "sources": ["news"]}
    )
    assert status == 200 and payload["data"] == {"news": []}
    assert "news" in payload["warning"]

    set_rows([{"title": "Featured", "url": article, "snippet": "One"}])
    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {
            "query": "sluice",
            "sources": [{"type": "web"}, "images"],
            "tbs": "qdr:d",
            "location": "US",
            "country": "us",
            "categories": ["github"],
        },
    )
    assert status == 200
    assert list(payload["data"].keys()) == ["web", "images"]
    assert payload["data"]["images"] == [] and payload["data"]["web"]
    for fragment in ("images", "tbs", "location", "country", "categories"):
        assert fragment in payload["warning"]

    for bad in (
        {},
        {"query": ""},
        {"query": "x" * 501},
        {"query": "x", "limit": 0},
        {"query": "x", "limit": 101},
        {"query": "x", "limit": "5"},
        {"query": "x", "sources": "web"},
        {"query": "x", "sources": [5]},
        {"query": "x", "scrapeOptions": "yes"},
        {"query": "x", "engine": 7},
        {"query": "x", "includeDomains": "example.com"},
        {"query": "x", "excludeDomains": [1]},
    ):
        status, _, payload = _call(api, "POST", "/v2/search", bad)
        assert status == 400, (bad, payload)
        assert payload["code"] == "invalid_request"
        assert isinstance(payload["error"], str)

    from sluice.errors import SearchError

    def failing(query: str, limit: int) -> list[dict[str, str]]:
        raise SearchError("boom")

    app.search_client._search_ddg = failing  # type: ignore[method-assign]
    status, _, payload = _call(api, "POST", "/v2/search", {"query": "sluice"})
    assert status == 502 and payload["success"] is False
    assert payload["code"] == "search_error" and payload["error"] == "boom"


def test_v2_crawl_lifecycle_errors_and_active(clean_site, api: str, app) -> None:
    status, _, started = _call(
        api,
        "POST",
        "/v2/crawl",
        {
            "url": clean_site.url("/"),
            "limit": 3,
            "maxDepth": 1,
            "concurrency": 1,
            "sitemap": "skip",
            "scrapeOptions": {"formats": ["markdown", "html", "rawHtml", "links"]},
        },
    )
    assert status == 200 and started["success"] is True
    job_id = started["id"]
    assert started["url"] == f"{api}/v2/crawl/{job_id}"
    final = _poll_v2(api, f"/v2/crawl/{job_id}")
    assert final["status"] == "completed"
    assert final["total"] == 3 and final["completed"] == 3 and final["creditsUsed"] == 0
    assert final["next"] is None
    assert final["createdAt"].endswith("Z") and final["completedAt"].endswith("Z")
    assert final["expiresAt"].endswith("Z")
    assert isinstance(final["duration"], (int, float)) and final["duration"] >= 0
    pages = final["data"]
    assert [page["metadata"]["sourceURL"] for page in pages] == [
        clean_site.url("/"),
        clean_site.url("/article"),
        clean_site.url("/docs/"),
    ]
    assert pages[0]["metadata"]["title"] == "Example Site — Home"
    assert pages[0]["markdown"] and "<html" in pages[0]["html"]
    assert pages[0]["rawHtml"].lstrip().lower().startswith("<!doctype html>")
    assert all(isinstance(link, str) for link in pages[0]["links"])
    assert "escalation" in final
    status, _, errs = _call(api, "GET", f"/v2/crawl/{job_id}/errors")
    assert status == 200 and errs == {"success": True, "errors": [], "robotsBlocked": []}

    # Host/proxy-aware absolute status URLs and warning propagation.
    status, _, warned = _call(
        api,
        "POST",
        "/v2/crawl",
        {
            "url": clean_site.url("/tiny"),
            "limit": 1,
            "maxDepth": 0,
            "sitemap": "skip",
            "scrapeOptions": {
                "formats": ["markdown", "summary"],
                "actions": [{"type": "click"}],
                "waitFor": 100,
            },
        },
        {"X-Forwarded-Proto": "https"},
    )
    assert status == 200 and warned["url"].startswith("https://127.0.0.1:")
    warned_final = _poll_v2(api, f"/v2/crawl/{warned['id']}")
    assert warned_final["status"] == "completed"
    for fragment in ("summary", "actions", "waitFor"):
        assert fragment in warned_final["warning"]

    # Failed crawl synthesizes an error and robotsBlocked entry.
    status, _, failed = _call(
        api,
        "POST",
        "/v2/crawl",
        {
            "url": clean_site.url("/private/secret"),
            "limit": 1,
            "maxDepth": 0,
            "sitemap": "skip",
            "respectRobots": True,
        },
    )
    assert status == 200
    failed_final = _poll_v2(api, f"/v2/crawl/{failed['id']}")
    assert failed_final["status"] == "failed"
    assert "robots" in failed_final["error"]
    status, _, errs = _call(api, "GET", f"/v2/crawl/{failed['id']}/errors")
    assert status == 200 and errs["success"] is True
    secret = clean_site.url("/private/secret")
    assert errs["robotsBlocked"] == [secret]
    assert errs["errors"][0]["url"] == secret
    assert errs["errors"][0]["code"] == "robots_disallowed"
    assert errs["errors"][0]["error"] and errs["errors"][0]["timestamp"].endswith("Z")

    # Active listing and cancellation semantics.
    running_id = app.storage.create_job("crawl", {"url": clean_site.url("/"), "max_pages": 1})
    status, _, active = _call(api, "GET", "/v2/crawl/active")
    assert status == 200 and active["success"] is True
    row = next(item for item in active["crawls"] if item["id"] == running_id)
    assert row["teamId"] == "local"
    assert row["url"] == clean_site.url("/") and isinstance(row["options"], dict)
    assert job_id not in [item["id"] for item in active["crawls"]]
    status, _, payload = _call(api, "DELETE", f"/v2/crawl/{running_id}")
    assert status == 200 and payload == {"status": "cancelled"}
    assert app.storage.is_cancel_requested(running_id) is True
    status, _, payload = _call(api, "DELETE", f"/v2/crawl/{job_id}")
    assert status == 409 and payload["success"] is False and payload["code"] == "conflict"
    assert isinstance(payload["error"], str)
    status, _, payload = _call(api, "DELETE", "/v2/crawl/does-not-exist")
    assert status == 404 and payload["code"] == "not_found"

    for bad, code in (
        ({"url": "ftp://example.com/x"}, "invalid_url"),
        ({"url": ""}, "invalid_request"),
        ({"url": clean_site.url("/"), "limit": 0}, "invalid_request"),
        ({"url": clean_site.url("/"), "limit": 501}, "invalid_request"),
        ({"url": clean_site.url("/"), "maxDiscoveryDepth": 99}, "invalid_request"),
        ({"url": clean_site.url("/"), "concurrency": 0}, "invalid_request"),
        ({"url": clean_site.url("/"), "concurrency": 17}, "invalid_request"),
        ({"url": clean_site.url("/"), "sitemap": "sometimes"}, "invalid_request"),
        ({"url": clean_site.url("/"), "excludePaths": ["(unclosed"]}, "invalid_request"),
        ({"url": clean_site.url("/"), "scrapeOptions": "bad"}, "invalid_request"),
    ):
        status, _, payload = _call(api, "POST", "/v2/crawl", bad)
        assert status == 400, (bad, payload)
        assert payload["code"] == code, (bad, payload)
        assert payload["success"] is False and isinstance(payload["error"], str)


def test_v2_batch_lifecycle_errors_and_invalid_urls(clean_site, api: str, app) -> None:
    from sluice.firecrawl_compat import execute_batch_job

    article = clean_site.url("/article")
    urls = [article, clean_site.url("/status/404"), clean_site.url("/plain.txt")]
    status, _, started = _call(
        api,
        "POST",
        "/v2/batch/scrape",
        {
            "urls": urls,
            "formats": ["markdown", "html"],
            "concurrency": 2,
            "chunk": True,
            "maxChars": 300,
        },
    )
    assert status == 200 and started["success"] is True
    job_id = started["id"]
    assert started["url"] == f"{api}/v2/batch/scrape/{job_id}"
    assert "invalidURLs" not in started
    final = _poll_v2(api, f"/v2/batch/scrape/{job_id}")
    assert final["status"] == "completed"
    assert final["total"] == 3 and final["completed"] == 2 and final["failed"] == 1
    assert final["creditsUsed"] == 0 and final["next"] is None
    assert final["createdAt"].endswith("Z") and final["completedAt"].endswith("Z")
    assert final["expiresAt"].endswith("Z") and isinstance(final["duration"], (int, float))
    data = final["data"]
    assert [doc["metadata"]["sourceURL"] for doc in data] == [article, clean_site.url("/plain.txt")]
    assert data[0]["markdown"].startswith("# The Sluice Article")
    assert "<article" in data[0]["html"] and data[0]["chunks"]
    assert data[1]["markdown"] == "Hello plain text.\nSecond line."
    assert "escalation" in final
    status, _, errs = _call(api, "GET", f"/v2/batch/scrape/{job_id}/errors")
    assert status == 200 and errs["success"] is True and errs["robotsBlocked"] == []
    assert len(errs["errors"]) == 1
    assert errs["errors"][0]["url"] == urls[1]
    assert errs["errors"][0]["code"] == "http_error"
    assert errs["errors"][0]["error"] and errs["errors"][0]["id"]
    assert errs["errors"][0]["timestamp"].endswith("Z")

    # Nested scrapeOptions, html-only formats, warning propagation and https URL.
    status, _, nested = _call(
        api,
        "POST",
        "/v2/batch/scrape",
        {
            "urls": [article],
            "scrapeOptions": {
                "formats": ["html", "summary"],
                "actions": [{"type": "click"}],
                "waitFor": 100,
            },
        },
        {"X-Forwarded-Proto": "https"},
    )
    assert status == 200 and nested["url"].startswith("https://127.0.0.1:")
    nested_final = _poll_v2(api, f"/v2/batch/scrape/{nested['id']}")
    assert nested_final["status"] == "completed"
    assert "html" in nested_final["data"][0]
    assert "markdown" not in nested_final["data"][0]
    for fragment in ("summary", "actions", "waitFor"):
        assert fragment in nested_final["warning"]

    # ignoreInvalidURLs skips bad URLs and reports them.
    status, _, ignored = _call(
        api,
        "POST",
        "/v2/batch/scrape",
        {"urls": [article, "not a url", "ftp://example.com/x"], "ignoreInvalidURLs": True},
    )
    assert status == 200 and ignored["success"] is True
    assert ignored["invalidURLs"] == ["not a url", "ftp://example.com/x"]
    ignored_final = _poll_v2(api, f"/v2/batch/scrape/{ignored['id']}")
    assert ignored_final["status"] == "completed"
    assert ignored_final["total"] == 1 and ignored_final["completed"] == 1
    assert ignored_final["failed"] == 0 and len(ignored_final["data"]) == 1
    status, _, errs = _call(api, "GET", f"/v2/batch/scrape/{ignored['id']}/errors")
    assert status == 200 and errs["errors"] == [] and errs["robotsBlocked"] == []

    status, _, payload = _call(
        api, "POST", "/v2/batch/scrape", {"urls": [article, "not a url"]}
    )
    assert status == 400 and payload["code"] == "invalid_url"
    assert payload["details"]["invalidURLs"] == ["not a url"]
    status, _, payload = _call(
        api,
        "POST",
        "/v2/batch/scrape",
        {"urls": ["not a url", "ftp://example.com/x"], "ignoreInvalidURLs": True},
    )
    assert status == 400 and payload["code"] == "invalid_url"

    for bad in (
        {},
        {"urls": []},
        {"urls": "x"},
        {"urls": [5]},
        {"urls": ["https://example.com"] * 201},
        {"urls": [article], "concurrency": 0},
        {"urls": [article], "concurrency": 17},
        {"urls": [article], "formats": "markdown"},
        {"urls": [article], "actions": "click"},
    ):
        status, _, payload = _call(api, "POST", "/v2/batch/scrape", bad)
        assert status == 400, (bad, payload)
        assert payload["code"] == "invalid_request"
        assert isinstance(payload["error"], str)

    # Cancellation semantics: terminal 200 status, active 200 cancelled, missing 404.
    status, _, payload = _call(api, "DELETE", f"/v2/batch/scrape/{job_id}")
    assert status == 200 and payload == {"status": "completed"}
    running_id = app.storage.create_job(
        "batch_scrape", {"urls": [article], "concurrency": 1}
    )
    status, _, payload = _call(api, "DELETE", f"/v2/batch/scrape/{running_id}")
    assert status == 200 and payload == {"status": "cancelled"}
    assert app.storage.is_cancel_requested(running_id) is True
    status, _, payload = _call(api, "DELETE", "/v2/batch/scrape/missing")
    assert status == 404 and payload["code"] == "not_found"

    # Pre-cancelled background execution finishes cancelled with empty data.
    cancel_id = app.storage.create_job(
        "batch_scrape",
        {
            "urls": [article, clean_site.url("/plain.txt")],
            "concurrency": 1,
            "include_html": False,
            "chunk": False,
        },
        job_id="pre-cancelled-batch",
    )
    app.storage.request_cancel(cancel_id)
    execute_batch_job(app, cancel_id, app.storage.get_job(cancel_id)["params"])
    status, _, cancelled = _call(api, "GET", f"/v2/batch/scrape/{cancel_id}")
    assert status == 200 and cancelled["status"] == "cancelled"
    assert cancelled["total"] == 2 and cancelled["completed"] == 0
    assert cancelled["data"] == [] and cancelled["completedAt"].endswith("Z")


def test_v2_auth_and_openapi(clean_site, auth_api: str, api: str) -> None:
    body = {"url": clean_site.url("/tiny")}
    status, _, payload = _call(auth_api, "POST", "/v2/scrape", body)
    assert status == 401 and payload["success"] is False
    assert payload["code"] == "unauthorized" and isinstance(payload["error"], str)
    status, _, payload = _call(
        auth_api, "POST", "/v2/scrape", body, {"Authorization": "Bearer secret-key"}
    )
    assert status == 200 and payload["success"] is True
    status, _, payload = _call(auth_api, "GET", "/v2/crawl/active")
    assert status == 401 and payload["code"] == "unauthorized"
    status, _, payload = _call(
        auth_api, "GET", "/v2/crawl/active", headers={"X-API-Key": "secret-key"}
    )
    assert status == 200 and payload["success"] is True
    status, _, payload = _call(auth_api, "GET", "/v2/crawl/missing")
    assert status == 401
    status, _, payload = _call(
        auth_api, "GET", "/v2/crawl/missing", headers={"Authorization": "Bearer secret-key"}
    )
    assert status == 404 and payload["code"] == "not_found"
    status, _, payload = _call(auth_api, "DELETE", "/v2/crawl/missing")
    assert status == 401
    status, _, payload = _call(auth_api, "POST", "/v2/unknown", {"x": 1})
    assert status == 404 and payload["code"] == "not_found"
    status, _, payload = _call(auth_api, "GET", "/v2/unknown")
    assert status == 401
    assert _call(auth_api, "GET", "/health")[0] == 200
    assert _call(auth_api, "GET", "/")[0] == 200
    assert _call(auth_api, "GET", "/v1/openapi.json")[0] == 200
    assert _call(auth_api, "OPTIONS", "/v2/scrape")[0] == 204

    status, _, spec = _call(api, "GET", "/v1/openapi.json")
    assert status == 200 and spec["openapi"] == "3.0.3"
    for route in (
        "/v2/scrape",
        "/v2/crawl",
        "/v2/crawl/active",
        "/v2/crawl/{id}",
        "/v2/crawl/{id}/errors",
        "/v2/map",
        "/v2/search",
        "/v2/batch/scrape",
        "/v2/batch/scrape/{id}",
        "/v2/batch/scrape/{id}/errors",
    ):
        assert route in spec["paths"], route
    status, _, landing = _call(api, "GET", "/")
    assert status == 200 and b"<title>Sluice API</title>" in landing
    assert b"/v2/scrape" in landing and b"Firecrawl" in landing


def test_v1_quality_receipts_and_max_tokens(clean_site, api: str, app) -> None:
    article = clean_site.url("/article")
    status, _, payload = _call(api, "POST", "/v1/scrape", {"url": article})
    assert status == 200
    data = payload["data"]
    assert data["tokens"] == estimate_tokens(data["markdown"]) > 0
    receipt = data["receipt"]
    assert receipt["grade"] == "A" and receipt["token_estimator"] == "sluice-token-v1"
    assert [check["name"] for check in receipt["checks"]] == [
        "content",
        "main_content",
        "boilerplate",
        "structure",
        "encoding",
        "token_budget",
    ]

    status, _, payload = _call(
        api,
        "POST",
        "/v1/scrape",
        {"url": article, "maxTokens": 25, "includeHtml": True},
    )
    assert status == 200
    data = payload["data"]
    assert data["tokens"] <= 25 and estimate_tokens(data["text"]) <= 25
    receipt = data["receipt"]
    assert receipt["truncated"] is True and receipt["max_tokens"] == 25
    assert receipt["original_tokens"] > 25
    assert any(check["name"] == "token_budget" and check["status"] == "warn" for check in receipt["checks"])
    assert "</html>" in data["html"]

    status, _, payload = _call(
        api, "POST", "/v1/scrape", {"url": article, "max_tokens": 25}
    )
    assert status == 200 and payload["data"]["receipt"]["max_tokens"] == 25
    assert payload["data"]["tokens"] <= 25

    status, _, payload = _call(
        api,
        "POST",
        "/v1/extract",
        {"url": article, "schema": {"title": "h1"}, "maxTokens": 20},
    )
    assert status == 200
    assert payload["data"]["title"] == "The Sluice Article"
    assert payload["tokens"] <= 20
    assert payload["receipt"]["truncated"] is True and payload["receipt"]["max_tokens"] == 20

    def fake_ddg(query: str, limit: int) -> list[dict[str, str]]:
        return [{"title": "Featured", "url": article, "snippet": "One"}][:limit]

    app.search_client._search_ddg = fake_ddg  # type: ignore[method-assign]
    status, _, payload = _call(
        api,
        "POST",
        "/v1/search",
        {"query": "sluice", "limit": 1, "scrape": True, "maxTokens": 20},
    )
    assert status == 200
    item = payload["data"][0]
    assert item["tokens"] <= 20
    assert item["receipt"]["truncated"] is True and item["receipt"]["max_tokens"] == 20
    assert item["markdown"].startswith("# The Sluice Article")

    status, _, payload = _call(
        api,
        "POST",
        "/v1/batch",
        {"urls": [article, clean_site.url("/plain.txt")], "maxTokens": 20, "concurrency": 1},
    )
    assert status == 200 and payload["completed"] == 2
    first = payload["results"][0]["data"]
    second = payload["results"][1]["data"]
    assert first["tokens"] <= 20 and first["receipt"]["truncated"] is True
    assert first["receipt"]["max_tokens"] == 20
    assert second["receipt"]["max_tokens"] == 20

    status, _, started = _call(
        api,
        "POST",
        "/v1/crawl",
        {
            "url": clean_site.url("/"),
            "maxPages": 1,
            "maxDepth": 0,
            "concurrency": 1,
            "respectRobots": False,
            "useSitemap": False,
            "maxTokens": 20,
        },
    )
    assert status == 202
    final = _poll_crawl(api, started["id"])
    assert final["status"] == "completed" and final["completed"] == 1
    page = final["data"][0]
    assert page["tokens"] <= 20
    assert page["receipt"]["truncated"] is True and page["receipt"]["max_tokens"] == 20

    for path, body in (
        ("/v1/scrape", {"url": article}),
        ("/v1/extract", {"url": article, "schema": {"title": "h1"}}),
        ("/v1/search", {"query": "x"}),
        ("/v1/batch", {"urls": [article]}),
        ("/v1/crawl", {"url": clean_site.url("/")}),
    ):
        for bad in (0, -1, 1_000_001, True, "10"):
            status, _, payload = _call(api, "POST", path, {**body, "maxTokens": bad})
            assert status == 400, (path, bad, payload)
            assert payload["error"]["code"] == "invalid_request"
            assert "maxTokens" in payload["error"]["message"]


def test_v2_quality_receipts_and_max_tokens(clean_site, api: str, app) -> None:
    article = clean_site.url("/article")
    status, _, payload = _call(api, "POST", "/v2/scrape", {"url": article})
    assert status == 200
    data = payload["data"]
    assert data["tokens"] == estimate_tokens(data["markdown"]) > 0
    assert data["receipt"]["grade"] == "A"
    assert data["receipt"]["tokens"] == data["tokens"]

    status, _, payload = _call(
        api,
        "POST",
        "/v2/scrape",
        {"url": article, "maxTokens": 25, "formats": ["markdown", "text", "html"]},
    )
    assert status == 200
    data = payload["data"]
    assert data["tokens"] <= 25 and estimate_tokens(data["text"]) <= 25
    receipt = data["receipt"]
    assert receipt["truncated"] is True and receipt["max_tokens"] == 25
    assert receipt["original_tokens"] > 25
    assert "</html>" in data["html"]

    status, _, payload = _call(
        api, "POST", "/v2/scrape", {"url": article, "max_tokens": 25}
    )
    assert status == 200 and payload["data"]["receipt"]["truncated"] is True
    assert payload["data"]["tokens"] <= 25

    def fake_ddg(query: str, limit: int) -> list[dict[str, str]]:
        return [{"title": "Featured", "url": article, "snippet": "One"}][:limit]

    app.search_client._search_ddg = fake_ddg  # type: ignore[method-assign]
    status, _, payload = _call(
        api,
        "POST",
        "/v2/search",
        {
            "query": "sluice",
            "limit": 1,
            "scrapeOptions": {"formats": ["markdown"], "maxTokens": 20},
        },
    )
    assert status == 200
    item = payload["data"]["web"][0]
    assert item["tokens"] <= 20 and item["markdown"].startswith("# The Sluice Article")
    assert item["receipt"]["truncated"] is True and item["receipt"]["max_tokens"] == 20

    status, _, started = _call(
        api,
        "POST",
        "/v2/crawl",
        {
            "url": clean_site.url("/"),
            "limit": 1,
            "maxDepth": 0,
            "concurrency": 1,
            "sitemap": "skip",
            "maxTokens": 20,
        },
    )
    assert status == 200
    final = _poll_v2(api, f"/v2/crawl/{started['id']}")
    assert final["status"] == "completed" and final["completed"] == 1
    page = final["data"][0]
    assert page["tokens"] <= 20
    assert page["receipt"]["truncated"] is True and page["receipt"]["max_tokens"] == 20

    status, _, started = _call(
        api,
        "POST",
        "/v2/batch/scrape",
        {
            "urls": [article],
            "concurrency": 1,
            "scrapeOptions": {"formats": ["markdown"], "maxTokens": 20},
        },
    )
    assert status == 200
    final = _poll_v2(api, f"/v2/batch/scrape/{started['id']}")
    assert final["status"] == "completed" and final["completed"] == 1
    batch_item = final["data"][0]
    assert batch_item["tokens"] <= 20 and batch_item["markdown"].startswith("# The Sluice Article")
    assert batch_item["receipt"]["truncated"] is True
    assert batch_item["receipt"]["max_tokens"] == 20

    for path, body in (
        ("/v2/scrape", {"url": article}),
        ("/v2/crawl", {"url": clean_site.url("/")}),
        ("/v2/batch/scrape", {"urls": [article]}),
        ("/v2/search", {"query": "x", "scrapeOptions": {"formats": ["markdown"]}}),
    ):
        for bad in (0, -1, 1_000_001, True, "10"):
            request = dict(body)
            if path == "/v2/search":
                request["scrapeOptions"] = {**body["scrapeOptions"], "maxTokens": bad}
            else:
                request["maxTokens"] = bad
            status, _, payload = _call(api, "POST", path, request)
            assert status == 400, (path, bad, payload)
            assert payload["success"] is False and payload["code"] == "invalid_request"
            assert isinstance(payload["error"], str) and "maxTokens" in payload["error"]

    status, _, spec = _call(api, "GET", "/v1/openapi.json")
    assert status == 200
    schemas = spec["components"]["schemas"]
    assert "QualityReceipt" in schemas and "TokenBudget" in schemas
    info = spec["info"]["description"]
    assert "quality receipt" in info and "sluice-token-v1" in info and "maxTokens" in info
    status, _, landing = _call(api, "GET", "/")
    assert b"Quality receipts and token budgets" in landing
    assert b"sluice-token-v1" in landing and b"maxTokens" in landing
