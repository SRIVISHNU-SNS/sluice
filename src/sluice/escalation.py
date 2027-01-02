"""Adaptive escalation: detect unfinished pages and render them when needed.

Sluice's default path is the fast, stdlib-only HTML pipeline. When that pipeline
sees a JavaScript shell, bot challenge or otherwise unfinished page, this module
can escalate to a locally installed Chromium-based browser (headless) and then
to an optional Firecrawl-compatible cloud renderer. Site memory remembers which
domains/sections need that treatment so repeat scrapes skip the fast path.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .dom import Element, parse_html, text_content, walk
from .errors import ConfigError, EscalationError, EscalationUnavailableError
from .markdown import plain_text

MODES = ("auto", "never", "browser", "cloud")
SIGNALS = ("challenge", "empty_app_root", "noscript_wall", "low_text")

_CHALLENGE_MARKERS = (
    "just a moment",
    "checking your browser",
    "verify you are human",
    "enable javascript and cookies to continue",
    "attention required! | cloudflare",
    "cf-chl-",
    "challenge-platform",
    "cf-browser-verification",
    "ddos-guard",
    "bot verification",
)
_APP_ROOT_IDS = ("root", "__next", "__nuxt", "app")
_MEDIA_TAGS = frozenset({"img", "video", "canvas", "iframe", "svg", "picture", "object", "embed"})
_NOSCRIPT_HINTS = ("javascript", "enable", "browser", "cookies", "script")
_WORD_RE = re.compile(r"\w+", re.UNICODE)

_BROWSER_CANDIDATES = (
    "msedge",
    "microsoft-edge",
    "google-chrome",
    "google-chrome-stable",
    "chrome",
    "chromium",
    "chromium-browser",
)


def normalize_mode(value: Any, *, default: str = "auto") -> str:
    """Normalize an escalation mode or raise :class:`ConfigError`."""
    if value is None:
        return default
    if not isinstance(value, str):
        raise ConfigError(f"Invalid escalation mode: {value!r} (supported: auto, never, browser, cloud)")
    mode = value.strip().lower()
    if mode not in MODES:
        raise ConfigError(f"Invalid escalation mode: {value!r} (supported: auto, never, browser, cloud)")
    return mode


# ---------------------------------------------------------------------------
# Detection
# ---------------------------------------------------------------------------


def _has_empty_app_root(root: Element) -> bool:
    for element in walk(root):
        if element.element_id not in _APP_ROOT_IDS:
            continue
        if text_content(element, strip=True):
            continue
        if any(child.tag in _MEDIA_TAGS for child in walk(element)):
            continue
        return True
    return False


def _has_noscript_wall(root: Element) -> bool:
    for noscript in walk(root):
        if noscript.tag != "noscript":
            continue
        text = " ".join(text_content(noscript, separator=" ").split())
        if not text:
            continue
        lowered = text.lower()
        if len(text) >= 120 or (len(text) >= 20 and any(hint in lowered for hint in _NOSCRIPT_HINTS)):
            return True
    return False


def _has_low_text(root: Element, html_lower: str) -> bool:
    spa_markers = (
        "<script",
        "__next",
        "__nuxt",
        "data-reactroot",
        "ng-app",
        'id="root"',
        "id='root'",
        'id="app"',
        "id='app'",
    )
    if not any(marker in html_lower for marker in spa_markers):
        return False
    text = plain_text(root).strip()
    words = len(_WORD_RE.findall(text))
    return words < 10 or len(text) < 80


def detect_escalation_signals(html: str) -> list[str]:
    """Return unfinished-page signals in a stable order.

    Signals: ``challenge``, ``empty_app_root``, ``noscript_wall`` and
    ``low_text``. A tiny page without any script/SPA markers is considered
    complete and never triggers ``low_text``.
    """
    if not html or not html.strip():
        return []
    lowered = html.lower()
    root = parse_html(html)
    signals: list[str] = []
    if any(marker in lowered for marker in _CHALLENGE_MARKERS):
        signals.append("challenge")
    if _has_empty_app_root(root):
        signals.append("empty_app_root")
    if _has_noscript_wall(root):
        signals.append("noscript_wall")
    if _has_low_text(root, lowered):
        signals.append("low_text")
    return signals


# ---------------------------------------------------------------------------
# Budget
# ---------------------------------------------------------------------------


class EscalationBudget:
    """Thread-safe escalation counter shared across a crawl/batch/search run."""

    def __init__(self, limit: int) -> None:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise ConfigError("max_escalations must be an integer")
        if limit < 0:
            raise ConfigError("max_escalations must be zero or greater")
        self.limit = limit
        self._used = 0
        self._lock = threading.Lock()

    @property
    def used(self) -> int:
        with self._lock:
            return self._used

    @property
    def remaining(self) -> int:
        with self._lock:
            return max(0, self.limit - self._used)

    def try_consume(self) -> bool:
        with self._lock:
            if self._used >= self.limit:
                return False
            self._used += 1
            return True

    def snapshot(self) -> dict[str, int]:
        with self._lock:
            used = self._used
        return {"limit": self.limit, "used": used, "remaining": max(0, self.limit - used)}


# ---------------------------------------------------------------------------
# Renderers
# ---------------------------------------------------------------------------


@dataclass
class RenderedPage:
    tier: str
    html: str = ""
    markdown: str = ""
    final_url: str = ""


def _split_command(command: str) -> list[str]:
    """Split a custom browser command, tolerating quoted paths on Windows."""
    try:
        if os.name == "nt":
            parts = shlex.split(command, posix=False)
            cleaned: list[str] = []
            for part in parts:
                if len(part) >= 2 and part[0] == part[-1] and part[0] in ("'", '"'):
                    part = part[1:-1]
                cleaned.append(part)
            return cleaned
        return shlex.split(command)
    except ValueError as exc:
        raise EscalationUnavailableError(f"invalid browser_command: {exc}") from exc


def _auto_detect_browser() -> str | None:
    for name in _BROWSER_CANDIDATES:
        found = shutil.which(name)
        if found:
            return found
    candidates: list[Path] = []
    if os.name == "nt":
        env = os.environ
        for root in (env.get("PROGRAMFILES(X86)"), env.get("PROGRAMFILES"), env.get("LOCALAPPDATA")):
            if not root:
                continue
            candidates.extend(
                [
                    Path(root) / "Microsoft/Edge/Application/msedge.exe",
                    Path(root) / "Google/Chrome/Application/chrome.exe",
                    Path(root) / "Chromium/Application/chrome.exe",
                ]
            )
    elif sys.platform == "darwin":
        candidates.extend(
            [
                Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
                Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
                Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
            ]
        )
    else:
        for path in ("/usr/bin/chromium", "/usr/bin/google-chrome", "/snap/bin/chromium"):
            candidates.append(Path(path))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


class BrowserRenderer:
    """Render a URL with a local headless Chromium-based browser."""

    def __init__(self, config: Any) -> None:
        self.config = config

    def _command(self, url: str) -> tuple[list[str], str | None]:
        configured = getattr(self.config, "browser_command", None)
        if configured is None:
            executable = _auto_detect_browser()
            if not executable:
                raise EscalationUnavailableError(
                    "no local Chromium-based browser found; set browser_command or use cloud rendering"
                )
            base = [executable]
            template = False
        else:
            text = str(configured).strip()
            if not text:
                raise EscalationUnavailableError("local browser disabled (browser_command is empty)")
            base = _split_command(text)
            if not base:
                raise EscalationUnavailableError("local browser disabled (browser_command is empty)")
            template = any("{url}" in token for token in base)
        if template:
            return [token.replace("{url}", url) for token in base], None
        wait_ms = int(getattr(self.config, "browser_wait_ms", 2000))
        profile = tempfile.mkdtemp(prefix="sluice-browser-")
        flags = [
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            f"--user-data-dir={profile}",
            f"--virtual-time-budget={wait_ms}",
            "--dump-dom",
            url,
        ]
        return base + flags, profile

    def render(self, url: str) -> RenderedPage:
        command, profile = self._command(url)
        timeout = float(getattr(self.config, "browser_timeout", 30.0))
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                **kwargs,
            )
        except subprocess.TimeoutExpired as exc:
            raise EscalationError(f"browser render timed out after {timeout:g}s", url=url) from exc
        except FileNotFoundError as exc:
            raise EscalationUnavailableError(
                f"browser executable not found: {command[0] if command else ''}", url=url
            ) from exc
        except OSError as exc:
            raise EscalationError(f"browser render failed: {exc}", url=url) from exc
        finally:
            if profile:
                shutil.rmtree(profile, ignore_errors=True)
        html = completed.stdout or ""
        if html.strip():
            return RenderedPage(tier="browser", html=html, final_url=url)
        detail = (completed.stderr or "").strip().splitlines()
        message = detail[-1] if detail else f"exit status {completed.returncode}"
        if completed.returncode != 0:
            raise EscalationError(f"browser render failed ({message})", url=url)
        raise EscalationError("browser render produced no HTML output", url=url)


class CloudRenderer:
    """Render a URL through a Firecrawl-compatible HTTP endpoint."""

    def __init__(self, config: Any) -> None:
        self.config = config

    def render(self, url: str) -> RenderedPage:
        endpoint = str(getattr(self.config, "cloud_endpoint", None) or "").strip()
        if not endpoint:
            raise EscalationUnavailableError(
                "cloud renderer is not configured; set cloud_endpoint or SLUICE_CLOUD_ENDPOINT",
                url=url,
            )
        timeout = float(getattr(self.config, "cloud_timeout", 60.0))
        api_key = getattr(self.config, "cloud_api_key", None)
        body = json.dumps({"url": url, "formats": ["markdown", "html"]}).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": str(getattr(self.config, "user_agent", "Sluice")),
        }
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        request = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                snippet = exc.read(300).decode("utf-8", errors="replace").strip()
            except Exception:  # pragma: no cover - defensive
                snippet = ""
            detail = f": {snippet}" if snippet else ""
            raise EscalationError(f"cloud renderer returned HTTP {exc.code}{detail}", url=url) from exc
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise EscalationError(f"cloud renderer request failed: {exc}", url=url) from exc
        try:
            payload = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError as exc:
            raise EscalationError("cloud renderer returned invalid JSON", url=url) from exc
        if not isinstance(payload, dict):
            raise EscalationError("cloud renderer returned an unexpected payload", url=url)
        if payload.get("success") is False:
            error = payload.get("error")
            message = error.get("message") if isinstance(error, dict) else error
            raise EscalationError(f"cloud renderer reported failure: {message or 'unknown error'}", url=url)
        data = payload.get("data")
        container: dict[str, Any]
        if isinstance(data, dict):
            container = data
        else:
            container = payload
        markdown = container.get("markdown")
        html = container.get("html")
        if isinstance(markdown, str) and container is not payload and not markdown.strip():
            markdown = None
        if isinstance(data, str) and data.strip() and not markdown and not html:
            markdown = data
        if not isinstance(markdown, str):
            markdown = ""
        if not isinstance(html, str):
            html = ""
        if not markdown.strip() and not html.strip():
            raise EscalationError("cloud renderer returned no content", url=url)
        metadata = container.get("metadata")
        final_url = url
        if isinstance(metadata, dict):
            for key in ("url", "sourceURL", "final_url"):
                value = metadata.get(key)
                if isinstance(value, str) and value.strip():
                    final_url = value.strip()
                    break
        return RenderedPage(tier="cloud", html=html, markdown=markdown, final_url=final_url)


# ---------------------------------------------------------------------------
# Memory + manager
# ---------------------------------------------------------------------------


def memory_key(url: str) -> tuple[str, str, str]:
    """Return ``(host, section, key)`` for site-memory lookups."""
    parts = urlsplit(url)
    host = (parts.hostname or parts.netloc or "").lower()
    path = parts.path or "/"
    segments = [segment for segment in path.split("/") if segment]
    if len(segments) >= 2 or (len(segments) == 1 and path.endswith("/")):
        section = "/" + segments[0] + "/"
    else:
        section = "/"
    return host, section, f"{host}|{section}"


class EscalationManager:
    """Coordinates mode resolution, renderers, site memory and budgets."""

    def __init__(self, config: Any, storage: Any = None) -> None:
        self.config = config
        self.storage = storage
        self.browser = BrowserRenderer(config)
        self.cloud = CloudRenderer(config)

    # -- config -----------------------------------------------------------
    def resolve_mode(self, mode: Any = None) -> str:
        if mode is None:
            value = getattr(self.config, "escalation_mode", "auto")
        else:
            value = mode
        return normalize_mode(value)

    def make_budget(self, max_escalations: int | None = None) -> EscalationBudget:
        if max_escalations is None:
            limit = int(getattr(self.config, "max_escalations", 10))
        else:
            limit = max_escalations
        return EscalationBudget(limit)

    # -- memory -----------------------------------------------------------
    @property
    def memory_enabled(self) -> bool:
        return bool(getattr(self.config, "escalation_memory", True)) and self.storage is not None

    def memory_state(self) -> str:
        if not bool(getattr(self.config, "escalation_memory", True)):
            return "disabled"
        if self.storage is None:
            return "off"
        return "miss"

    def lookup_memory(self, url: str) -> tuple[str, str, dict[str, Any] | None]:
        if not bool(getattr(self.config, "escalation_memory", True)):
            return "", "disabled", None
        if self.storage is None:
            return "", "off", None
        _, _, key = memory_key(url)
        row = self.storage.memory_get(key)
        if row is None:
            return key, "miss", None
        ttl = float(getattr(self.config, "escalation_memory_ttl", 86400.0))
        age = time.time() - float(row.get("updated_at", 0.0))
        if ttl >= 0 and age <= ttl:
            return key, "fresh", row
        return key, "stale", row

    def remember(self, url: str, tier: str, reason: str) -> str:
        if not bool(getattr(self.config, "escalation_memory", True)):
            return "disabled"
        if self.storage is None:
            return "off"
        host, section, key = memory_key(url)
        existing = self.storage.memory_get(key)
        self.storage.memory_put(
            key,
            host=host,
            section=section,
            tier=tier,
            reason=reason,
        )
        return "refreshed" if existing else "stored"

    def touch_memory(self, url: str) -> None:
        if not self.memory_enabled:
            return
        _, _, key = memory_key(url)
        self.storage.memory_record_hit(key)

    def forget(self, url: str) -> str:
        if not bool(getattr(self.config, "escalation_memory", True)):
            return "disabled"
        if self.storage is None:
            return "off"
        _, _, key = memory_key(url)
        existing = self.storage.memory_get(key)
        if existing is None:
            return "miss"
        self.storage.memory_delete(key)
        return "cleared"


def summarize_escalations(documents: list[Any], budget: EscalationBudget | None = None) -> dict[str, Any]:
    """Build a compact top-level summary for crawl/batch results."""
    tiers: dict[str, int] = {}
    escalated = 0
    memory_hits = 0
    signals: dict[str, int] = {}
    for document in documents:
        info = getattr(document, "escalation", None)
        if info is None:
            continue
        tier = getattr(info, "tier", "fast")
        tiers[tier] = tiers.get(tier, 0) + 1
        if getattr(info, "escalated", False):
            escalated += 1
        if getattr(info, "memory", "") == "hit":
            memory_hits += 1
        for signal in getattr(info, "signals", []) or []:
            signals[signal] = signals.get(signal, 0) + 1
    summary: dict[str, Any] = {
        "escalated": escalated,
        "tiers": tiers,
        "memory_hits": memory_hits,
        "signals": signals,
    }
    if budget is not None:
        summary["budget"] = budget.snapshot()
    return summary


__all__ = [
    "MODES",
    "SIGNALS",
    "BrowserRenderer",
    "CloudRenderer",
    "EscalationBudget",
    "EscalationManager",
    "RenderedPage",
    "detect_escalation_signals",
    "memory_key",
    "normalize_mode",
    "summarize_escalations",
]
