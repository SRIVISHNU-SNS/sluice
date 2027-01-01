"""Metadata extraction: titles, meta tags, Open Graph, Twitter cards and JSON-LD."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from .dom import Element, find_all, text_content, walk

_WS_RE = re.compile(r"\s+")


def _clean(value: str | None) -> str:
    return _WS_RE.sub(" ", value or "").strip()


def _resolve(value: str | None, base_url: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    if value.lower().startswith(("data:", "javascript:", "mailto:", "tel:")):
        return None
    try:
        absolute = urljoin(base_url, value)
        scheme = urlsplit(absolute).scheme.lower()
    except ValueError:
        return None
    return absolute if scheme in ("http", "https") else None


def _parse_json_ld(raw: str) -> Any | None:
    text = raw.strip()
    if not text:
        return None
    if text.startswith("<!--"):
        text = text[4:]
    if text.endswith("-->"):
        text = text[:-3]
    text = text.strip()
    # Some sites wrap JSON-LD in CDATA or embed literal newlines/tabs in strings.
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        pass
    # Tolerate a trailing semicolon or control characters.
    cleaned = text.rstrip(";").strip()
    try:
        return json.loads(cleaned)
    except (ValueError, TypeError):
        return None


def flatten_json_ld(items: list[Any]) -> list[dict[str, Any]]:
    """Flatten JSON-LD top-level lists and ``@graph`` containers into objects."""
    result: list[dict[str, Any]] = []

    def visit(value: Any) -> None:
        if isinstance(value, list):
            for entry in value:
                visit(entry)
        elif isinstance(value, dict):
            graph = value.get("@graph")
            if isinstance(graph, list):
                # The wrapper around @graph usually carries only @context; keep
                # it as an object only when it has real properties of its own.
                rest = {k: v for k, v in value.items() if k not in ("@graph", "@context")}
                if rest:
                    result.append(rest)
                for entry in graph:
                    visit(entry)
            else:
                result.append(value)

    for item in items:
        visit(item)
    return result


def _jsonld_lookup(objects: list[dict[str, Any]], path: str) -> Any | None:
    """Resolve a dotted path such as ``author.name`` against JSON-LD objects."""
    parts = [p for p in path.split(".") if p]
    for obj in objects:
        current: Any = obj
        for part in parts:
            if isinstance(current, list) and current:
                current = current[0]
            if isinstance(current, dict):
                current = current.get(part)
            else:
                current = None
                break
        if current not in (None, "", []):
            return current
    return None


def _human(value: Any) -> str | None:
    if isinstance(value, str):
        return _clean(value) or None
    if isinstance(value, dict):
        name = value.get("name") or value.get("@id")
        return _clean(name) if isinstance(name, str) else None
    if isinstance(value, list) and value:
        return _human(value[0])
    return None


def extract_metadata(root: Element, base_url: str) -> dict[str, Any]:
    """Extract document metadata from a parsed DOM."""
    meta_values: dict[str, list[str]] = {}
    open_graph: dict[str, str] = {}
    twitter: dict[str, str] = {}

    for meta in find_all(root, "meta"):
        content = meta.get("content")
        if not content:
            continue
        name = (meta.get("name") or meta.get("property") or meta.get("itemprop") or "").strip().lower()
        if not name:
            continue
        meta_values.setdefault(name, []).append(content)
        if name.startswith("og:") and "og:" not in open_graph:
            key = name[3:]
            if key:
                open_graph[key] = content.strip()
        elif name.startswith("twitter:"):
            key = name[8:]
            if key and key not in twitter:
                twitter[key] = content.strip()

    def first(*keys: str) -> str | None:
        for key in keys:
            values = meta_values.get(key)
            if values:
                cleaned = _clean(values[0])
                if cleaned:
                    return cleaned
        return None

    lang = None
    for element in walk(root):
        if element.tag == "html":
            lang = _clean(element.get("lang")) or None
            break

    canonical = None
    favicon = None
    for link in find_all(root, "link"):
        rel = (link.get("rel") or "").lower()
        tokens = set(rel.split())
        href = link.get("href")
        if href and "canonical" in tokens and canonical is None:
            canonical = _resolve(href, base_url)
        if href and favicon is None and ("icon" in tokens):
            favicon = _resolve(href, base_url)

    json_ld: list[Any] = []
    for script in find_all(root, "script"):
        script_type = (script.get("type") or "").strip().lower()
        if script_type == "application/ld+json":
            parsed = _parse_json_ld(text_content(script))
            if parsed is not None:
                json_ld.append(parsed)
    jsonld_objects = flatten_json_ld(json_ld)

    headings: list[dict[str, Any]] = []
    for element in walk(root):
        if element.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
            text = _clean(text_content(element))
            if text:
                headings.append({"level": int(element.tag[1]), "text": text})

    title_tag = find_all(root, "title")
    title = _clean(text_content(title_tag[0])) if title_tag else ""
    if not title:
        title = open_graph.get("title") or twitter.get("title") or ""
    if not title:
        for heading in headings:
            if heading["level"] == 1:
                title = heading["text"]
                break
    if not title and headings:
        title = headings[0]["text"]

    description = first("description", "og:description", "twitter:description")
    author = first("author", "article:author", "og:article:author")
    if not author:
        author = _human(_jsonld_lookup(jsonld_objects, "author"))
    published = first(
        "article:published_time",
        "datepublished",
        "date",
        "pubdate",
        "publishdate",
        "og:published_time",
        "citation_publication_date",
    )
    if not published:
        candidate = _human(_jsonld_lookup(jsonld_objects, "datePublished"))
        if candidate:
            published = candidate
    if not published:
        for element in find_all(root, "time"):
            value = _clean(element.get("datetime"))
            if value:
                published = value
                break
    modified = first("article:modified_time", "og:updated_time", "datemodified", "last-modified")
    if not modified:
        candidate = _human(_jsonld_lookup(jsonld_objects, "dateModified"))
        if candidate:
            modified = candidate

    site_name = first("og:site_name", "application-name")
    image = _resolve(first("og:image", "og:image:url", "twitter:image", "twitter:image:src"), base_url)
    keywords_raw = first("keywords")
    keywords = [k.strip() for k in re.split(r"[,\n]", keywords_raw or "") if k.strip()]

    images_count = len(find_all(root, "img"))

    return {
        "title": title or None,
        "description": description,
        "author": author,
        "published_time": published,
        "modified_time": modified,
        "site_name": site_name,
        "canonical": canonical,
        "lang": lang or (open_graph.get("locale") or None),
        "favicon": favicon,
        "image": image,
        "keywords": keywords,
        "open_graph": open_graph,
        "twitter": twitter,
        "json_ld": json_ld,
        "headings": headings,
        "images_count": images_count,
    }
