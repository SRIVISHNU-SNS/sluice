"""URL validation, normalisation and crawl filtering helpers."""

from __future__ import annotations

import re
from collections.abc import Iterable
from re import Pattern
from urllib.parse import parse_qsl, urlencode, urljoin, urlsplit, urlunsplit

from .errors import ConfigError, InvalidURLError

DEFAULT_PORTS = {"http": 80, "https": 443}

TRACKING_PARAM_PREFIXES = ("utm_",)
TRACKING_PARAMS = frozenset(
    {
        "gclid",
        "fbclid",
        "msclkid",
        "mc_cid",
        "mc_eid",
        "igshid",
        "yclid",
        "twclid",
        "wickedid",
        "vero_id",
        "_hsenc",
        "_hsmi",
    }
)

#: Extensions that never produce useful Markdown and are skipped while crawling.
BINARY_EXTENSIONS = frozenset(
    {
        "png", "jpg", "jpeg", "gif", "webp", "svg", "ico", "bmp", "tif", "tiff", "avif",
        "mp3", "mp4", "m4a", "m4v", "webm", "mov", "avi", "mkv", "wav", "ogg", "flac",
        "zip", "tar", "gz", "tgz", "bz2", "xz", "7z", "rar", "exe", "msi", "dmg", "pkg",
        "deb", "rpm", "apk", "jar", "pdf", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
        "epub", "woff", "woff2", "ttf", "otf", "eot", "bin", "iso", "img", "psd", "eps",
    }
)

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")


def coerce_url(raw: str) -> str:
    """Turn user input like ``example.com`` into ``https://example.com``."""
    if not isinstance(raw, str):
        raise InvalidURLError("URL must be a string")
    value = raw.strip()
    if not value:
        raise InvalidURLError("URL is empty")
    if value.startswith("//"):
        value = "https:" + value
    elif not _SCHEME_RE.match(value):
        value = "https://" + value
    return value


def _idna_host(host: str) -> str:
    host = host.strip().rstrip(".")
    try:
        return host.encode("idna").decode("ascii").lower()
    except (UnicodeError, UnicodeDecodeError) as exc:  # pragma: no cover - exotic input
        raise InvalidURLError(f"Invalid hostname: {host!r}") from exc


def validate_url(url: str) -> str:
    """Return ``url`` if it is a syntactically valid http(s) URL, else raise."""
    if not isinstance(url, str) or not url or any(ch.isspace() or ord(ch) < 0x20 for ch in url):
        raise InvalidURLError(f"Invalid URL: {url!r}")
    try:
        parts = urlsplit(url)
    except ValueError as exc:
        raise InvalidURLError(f"Invalid URL: {url!r}") from exc
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise InvalidURLError(f"Unsupported URL scheme {parts.scheme!r} (only http and https are supported)")
    if not parts.hostname:
        raise InvalidURLError(f"URL has no host: {url!r}")
    try:
        _ = parts.port
    except ValueError as exc:
        raise InvalidURLError(f"Invalid port in URL: {url!r}") from exc
    return url


def _remove_dot_segments(path: str) -> str:
    if not path:
        return "/"
    trailing = path.endswith("/") or path.endswith("/.") or path.endswith("/..")
    parts: list[str] = []
    for segment in path.split("/"):
        if segment in ("", "."):
            continue
        if segment == "..":
            if parts:
                parts.pop()
            continue
        parts.append(segment)
    result = "/" + "/".join(parts)
    if trailing and not result.endswith("/"):
        result += "/"
    return result


def normalize_url(
    url: str,
    *,
    base: str | None = None,
    strip_fragment: bool = True,
    strip_tracking: bool = False,
    sort_query: bool = False,
    coerce: bool = False,
) -> str:
    """Normalise a URL for deduplication and caching.

    - lowercases scheme and host, removes default ports and dot segments
    - optionally drops fragments, tracking parameters and sorts query params
    """
    if base is not None:
        url = urljoin(base, str(url).strip())
        if not _SCHEME_RE.match(url):
            url = coerce_url(url)
    elif coerce:
        url = coerce_url(url)
    validate_url(url)
    parts = urlsplit(url)
    scheme = parts.scheme.lower()
    host = _idna_host(parts.hostname or "")
    port = parts.port
    if port is not None and DEFAULT_PORTS.get(scheme) == port:
        port = None

    host_out = f"[{host}]" if ":" in host else host
    userinfo = ""
    if parts.username:
        userinfo = parts.username
        if parts.password:
            userinfo += ":" + parts.password
        userinfo += "@"
    netloc = f"{userinfo}{host_out}" + (f":{port}" if port is not None else "")

    path = _remove_dot_segments(parts.path)
    query = parts.query
    if query and (strip_tracking or sort_query):
        pairs = parse_qsl(query, keep_blank_values=True)
        if strip_tracking:
            pairs = [
                (k, v)
                for k, v in pairs
                if k.lower() not in TRACKING_PARAMS and not k.lower().startswith(TRACKING_PARAM_PREFIXES)
            ]
        if sort_query:
            pairs.sort()
        query = urlencode(pairs)
    fragment = "" if strip_fragment else parts.fragment
    return urlunsplit((scheme, netloc, path, query, fragment))


def site_key(host: str) -> str:
    host = host.lower().rstrip(".")
    return host[4:] if host.startswith("www.") else host


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def same_site(first: str, second: str, *, allow_subdomains: bool = False) -> bool:
    """Return True when two URLs belong to the same site."""
    host_a = site_key(host_of(first))
    host_b = site_key(host_of(second))
    if not host_a or not host_b:
        return False
    if host_a == host_b:
        return True
    if allow_subdomains:
        return host_a.endswith("." + host_b) or host_b.endswith("." + host_a)
    return False


def is_binary_url(url: str) -> bool:
    path = urlsplit(url).path
    filename = path.rsplit("/", 1)[-1]
    if "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[-1].lower()
    return ext in BINARY_EXTENSIONS


def depth_of(url: str) -> int:
    """Number of meaningful path segments (``/`` is depth 0, ``/a/b`` is 2)."""
    path = urlsplit(url).path
    return len([seg for seg in path.split("/") if seg])


def compile_patterns(patterns: Iterable[str] | None) -> list[Pattern[str]]:
    compiled: list[Pattern[str]] = []
    for pattern in patterns or []:
        try:
            compiled.append(re.compile(pattern))
        except re.error as exc:
            raise ConfigError(f"Invalid regex pattern {pattern!r}: {exc}") from exc
    return compiled


def url_allowed(
    url: str,
    *,
    include: Iterable[str | Pattern[str]] = (),
    exclude: Iterable[str | Pattern[str]] = (),
    skip_binary: bool = True,
) -> bool:
    """Apply path include/exclude regexes and binary-extension filtering."""
    if skip_binary and is_binary_url(url):
        return False
    include_pats = [re.compile(p) if isinstance(p, str) else p for p in include]
    exclude_pats = [re.compile(p) if isinstance(p, str) else p for p in exclude]
    if include_pats and not any(p.search(url) for p in include_pats):
        return False
    if any(p.search(url) for p in exclude_pats):
        return False
    return True
