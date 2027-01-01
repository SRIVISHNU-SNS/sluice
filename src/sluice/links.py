"""Link extraction and resolution."""

from __future__ import annotations

import re
from urllib.parse import urljoin, urlsplit

from .dom import Element, find_all, text_content, walk
from .errors import InvalidURLError
from .models import Link
from .urls import normalize_url, same_site

_WS_RE = re.compile(r"\s+")
_SKIP_SCHEMES = ("javascript:", "mailto:", "tel:", "data:", "sms:", "whatsapp:", "viber:", "blob:")


def collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text or "").strip()


def _link_text(anchor: Element) -> str:
    text = collapse_ws(text_content(anchor))
    if text:
        return text
    for attr in ("title", "aria-label"):
        value = collapse_ws(anchor.get(attr))
        if value:
            return value
    for img in walk(anchor):
        if img.tag == "img" and img.get("alt").strip():
            return collapse_ws(img.get("alt"))
    return ""


def extract_links(
    root: Element,
    base_url: str,
    *,
    same_site_only: bool = False,
    allow_subdomains: bool = False,
    strip_fragment: bool = True,
) -> list[Link]:
    """Extract unique, absolute http(s) links from anchors in document order."""
    seen: set[str] = set()
    links: list[Link] = []
    for anchor in find_all(root, "a"):
        href = anchor.get("href").strip()
        if not href or href.startswith("#"):
            continue
        if href.lower().startswith(_SKIP_SCHEMES):
            continue
        try:
            absolute = urljoin(base_url, href)
            normalized = normalize_url(absolute, strip_fragment=strip_fragment)
        except (InvalidURLError, ValueError):
            continue
        try:
            scheme = urlsplit(normalized).scheme.lower()
        except ValueError:  # pragma: no cover
            continue
        if scheme not in ("http", "https"):
            continue
        if same_site_only and not same_site(normalized, base_url, allow_subdomains=allow_subdomains):
            continue
        if normalized in seen:
            continue
        seen.add(normalized)
        links.append(Link(url=normalized, text=_link_text(anchor), rel=collapse_ws(anchor.get("rel"))))
    return links


def base_href(root: Element, document_url: str) -> str:
    """Resolve the document's ``<base href>`` (if present) against its URL."""
    for element in walk(root):
        if element.tag == "base":
            href = element.get("href").strip()
            if href:
                try:
                    return urljoin(document_url, href)
                except ValueError:  # pragma: no cover
                    return document_url
            break
    return document_url
