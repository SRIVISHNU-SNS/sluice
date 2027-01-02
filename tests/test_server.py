"""Tests for the REST API server against a real loopback HTTP server."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import pytest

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
