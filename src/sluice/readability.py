"""Main-content extraction ("readability") for HTML documents.

Inspired by the classic Arc90 Readability algorithm, re-implemented from scratch
on top of Sluice's own DOM so that the package stays dependency-free. The goal:
strip navigation, chrome, comments, ads and hidden elements, then pick the
densest content container and recover the heading when it lives right outside
the winning container.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .dom import Element, Text, direct_text, has_ancestor, text_content, walk

NOISE_TAGS = frozenset(
    {
        "script", "style", "noscript", "template", "svg", "canvas", "iframe", "object",
        "embed", "form", "button", "input", "select", "textarea", "nav", "footer",
        "aside", "dialog", "menu", "link", "meta", "base", "audio", "video", "map",
        "area", "track", "source", "head", "title",
    }
)

PROTECTED_TAGS = frozenset({"html", "body", "main", "article", "h1", "h2", "h3", "h4", "h5", "h6"})
HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

_NOISE_ROLES = frozenset(
    {"navigation", "banner", "contentinfo", "complementary", "search", "menubar", "menu", "toolbar"}
)

_NEGATIVE_RE = re.compile(
    r"(?:^|[\s_-])(?:"
    r"nav|navbar|navigation|menu|footer|sidebar|comment|comments|share|sharing|social|"
    r"related|recommend|recommended|recommendations|promo|promotion|banner|cookie|consent|"
    r"popup|modal|advert|advertisement|ads|sponsor|sponsored|breadcrumb|breadcrumbs|"
    r"pagination|pager|newsletter|subscribe|signup|login|hidden|print|skip|widget|toolbar|"
    r"masthead|site-header|site-footer|site-nav|table-of-contents|toc|outbrain|taboola|"
    r"disqus|giscus|paywall|upsell|cta|author-bio|byline-social"
    r")(?:$|[\s_-])",
    re.I,
)

_POSITIVE_RE = re.compile(
    r"(?:^|[\s_-])(?:"
    r"article|body|content|entry|main|page|post|story|text|blog|prose|markdown|"
    r"documentation|docs|readme|rich-text|article-body|entry-content|post-content"
    r")(?:$|[\s_-])",
    re.I,
)

_BASE_WEIGHTS = {
    "article": 10.0,
    "main": 10.0,
    "div": 5.0,
    "section": 3.0,
    "td": 3.0,
    "blockquote": 3.0,
    "pre": 3.0,
    "body": 5.0,
}

_TEXT_BLOCK_TAGS = frozenset(
    {"p", "pre", "td", "th", "blockquote", "li", "div", "section", "dd", "figcaption"}
)


@dataclass
class MainContent:
    node: Element
    score: float
    used_fallback: bool = False


def _attr_blob(element: Element) -> str:
    return f"{element.attrs.get('class', '')} {element.attrs.get('id', '')}".strip()


def _is_negative(element: Element) -> bool:
    blob = _attr_blob(element)
    return bool(blob) and bool(_NEGATIVE_RE.search(blob))


def _is_positive(element: Element) -> bool:
    blob = _attr_blob(element)
    return bool(blob) and bool(_POSITIVE_RE.search(blob))


def _is_hidden(element: Element) -> bool:
    if "hidden" in element.attrs:
        return True
    if element.attrs.get("aria-hidden", "").lower() == "true":
        return True
    style = element.attrs.get("style", "").replace(" ", "").lower()
    if "display:none" in style or "visibility:hidden" in style:
        return True
    return False


def _is_noise(element: Element) -> bool:
    if element.tag in NOISE_TAGS:
        return True
    if _is_hidden(element):
        return True
    role = element.attrs.get("role", "").lower()
    if role in _NOISE_ROLES and element.tag not in PROTECTED_TAGS:
        return True
    if element.tag not in PROTECTED_TAGS and _is_negative(element):
        return True
    return False


def _has_heading(element: Element) -> bool:
    return any(child.tag in HEADING_TAGS for child in walk(element))


def _unwrap_header(element: Element, parent: Element, index: int) -> None:
    for child in element.children:
        child.parent = parent
    parent.children[index : index + 1] = element.children
    element.children = []
    element.parent = None


def prune(root: Element) -> Element:
    """Remove noise elements in place and return ``root``."""
    stack: list[Element] = [root]
    while stack:
        parent = stack.pop()
        index = 0
        while index < len(parent.children):
            child = parent.children[index]
            if isinstance(child, Text):
                index += 1
                continue
            tag = child.tag
            if tag in NOISE_TAGS or _is_hidden(child):
                parent.children.pop(index)
                child.parent = None
                continue
            role = child.attrs.get("role", "").lower()
            if role in _NOISE_ROLES and tag not in PROTECTED_TAGS:
                parent.children.pop(index)
                child.parent = None
                continue
            if tag == "header":
                # Keep headings that belong to the article itself; drop site chrome.
                if _has_heading(child) and has_ancestor(child, ("article", "main")) and not _is_negative(child):
                    _unwrap_header(child, parent, index)
                    continue  # reprocess the spliced children at this index
                parent.children.pop(index)
                child.parent = None
                continue
            if tag not in PROTECTED_TAGS and _is_negative(child):
                parent.children.pop(index)
                child.parent = None
                continue
            stack.append(child)
            index += 1
    return root


def _static_weight(element: Element) -> float:
    weight = _BASE_WEIGHTS.get(element.tag, 0.0)
    if _is_positive(element):
        weight += 25.0
    if _is_negative(element):
        weight -= 25.0
    return weight


def _node_depth(element: Element) -> int:
    depth = 0
    parent = element.parent
    while parent is not None:
        depth += 1
        parent = parent.parent
    return depth


def _plain_len(element: Element) -> int:
    return len(re.sub(r"\s+", " ", text_content(element)).strip())


def score_tree(root: Element) -> dict[Element, float]:
    """Score candidate containers by the text density of their descendants."""
    scores: dict[Element, float] = {}
    for element in walk(root):
        if element.tag not in _TEXT_BLOCK_TAGS:
            continue
        text = direct_text(element)
        stripped = text.strip()
        if len(stripped) < 20:
            continue
        base = 1.0 + min(len(stripped) / 100.0, 3.0) + text.count(",")
        parent = element.parent
        if parent is None:
            continue
        scores[parent] = scores.get(parent, 0.0) + base
        grandparent = parent.parent
        if grandparent is not None:
            scores[grandparent] = scores.get(grandparent, 0.0) + base * 0.5

    weighted: dict[Element, float] = {}
    for element, score in scores.items():
        weighted[element] = score + _static_weight(element)
    return weighted


def _climb(candidate: Element) -> Element:
    """Recover a heading/meta wrapper that sits just above the winning container."""
    current = candidate
    while True:
        parent = current.parent
        if parent is None or parent.tag in ("body", "html", "#document"):
            break
        if parent.tag in ("article", "main") or _is_positive(parent):
            if _plain_len(parent) <= _plain_len(current) * 2.2 + 200:
                current = parent
                continue
        break
    return current


def extract_main(root: Element) -> MainContent:
    """Prune noise from ``root`` and return the most content-dense container.

    The tree is modified in place: noise elements are removed. If no confident
    candidate exists (short or unusual pages), the cleaned root is returned.
    """
    prune(root)
    scores = score_tree(root)
    if not scores:
        return MainContent(node=root, score=0.0, used_fallback=True)
    best = max(scores.items(), key=lambda item: (item[1], _node_depth(item[0])))
    candidate, best_score = best
    candidate = _climb(candidate)
    candidate_len = _plain_len(candidate)
    root_len = _plain_len(root)
    if candidate_len < 40 or (candidate.tag in ("body", "html", "#document")):
        if candidate_len < 40 or root_len <= candidate_len * 1.05:
            return MainContent(node=candidate, score=best_score, used_fallback=candidate is root)
    return MainContent(node=candidate, score=best_score)


def extract_title(root: Element, fallback: str | None = None) -> str | None:
    """Best-effort title from the document's title/og:title/h1."""
    from .metadata import extract_metadata  # avoids a circular import at module load

    data = extract_metadata(root, base_url="")
    return data.get("title") or fallback
