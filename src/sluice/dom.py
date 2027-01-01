"""A small, tolerant HTML DOM built on the standard library's ``HTMLParser``.

The parser implements the handful of HTML5 implied-end-tag rules that matter in
practice (paragraphs, list items, table sections, options), then exposes simple
traversal helpers used by the readability, Markdown, metadata and link layers.
"""

from __future__ import annotations

import codecs
import html as _html
import re
from collections.abc import Callable, Iterable, Iterator
from html.parser import HTMLParser

VOID_TAGS = frozenset(
    {
        "area", "base", "br", "col", "embed", "hr", "img", "input",
        "link", "meta", "param", "source", "track", "wbr",
    }
)

BLOCK_CLOSES_P = frozenset(
    {
        "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
        "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
        "header", "hgroup", "hr", "main", "menu", "nav", "ol", "p", "pre", "section",
        "table", "ul",
    }
)

#: Tags that stop the search for an unclosed element when auto-closing.
_P_SCOPE_BARRIERS = frozenset(
    {
        "table", "tbody", "thead", "tfoot", "tr", "td", "th", "ul", "ol", "li",
        "blockquote", "section", "article", "main", "nav", "header", "footer",
        "aside", "form", "fieldset", "body", "html",
    }
)

MAX_DEPTH = 512

_META_CHARSET_BYTES_RE = re.compile(rb"""charset\s*=\s*["']?\s*([a-zA-Z0-9_.:-]+)""", re.I)
_HEADER_CHARSET_RE = re.compile(r"""charset\s*=\s*["']?([\w.:-]+)""", re.I)


class Text:
    """A text node."""

    __slots__ = ("data", "parent")

    def __init__(self, data: str, parent: Element | None = None) -> None:
        self.data = data
        self.parent = parent

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        snippet = self.data if len(self.data) <= 30 else self.data[:27] + "..."
        return f"Text({snippet!r})"


Node = "Text | Element"


class Element:
    """An HTML element."""

    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(
        self,
        tag: str,
        attrs: dict[str, str] | None = None,
        parent: Element | None = None,
    ) -> None:
        self.tag = tag
        self.attrs = attrs or {}
        self.children: list[Text | Element] = []
        self.parent = parent

    def get(self, name: str, default: str = "") -> str:
        return self.attrs.get(name, default)

    @property
    def classes(self) -> list[str]:
        return self.attrs.get("class", "").split()

    @property
    def element_id(self) -> str:
        return self.attrs.get("id", "")

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        ident = f"#{self.attrs['id']}" if "id" in self.attrs else ""
        cls = "." + ".".join(self.classes) if self.classes else ""
        return f"<{self.tag}{ident}{cls}>"


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Element("#document")
        self.stack: list[Element] = [self.root]
        self._html: Element | None = None
        self._body: Element | None = None

    # -- auto-closing -----------------------------------------------------
    def _close_from(self, index: int) -> None:
        del self.stack[index:]

    def _close_in_scope(self, targets: set[str], barriers: set[str]) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            tag = self.stack[index].tag
            if tag in targets:
                self._close_from(index)
                return
            if tag in barriers:
                return

    def _autoclose(self, tag: str) -> None:
        # A <body> or any body-level element implicitly closes an unclosed <head>.
        if tag not in ("title", "meta", "link", "base", "style", "script", "noscript", "template", "head"):
            self._close_in_scope({"head"}, {"html", "body"})
        if tag in BLOCK_CLOSES_P:
            self._close_in_scope({"p"}, set(_P_SCOPE_BARRIERS))
        if tag == "li":
            self._close_in_scope({"li"}, {"ul", "ol", "menu", "body", "html"})
        elif tag in ("dt", "dd"):
            self._close_in_scope({"dt", "dd"}, {"dl", "body", "html"})
        elif tag == "tr":
            self._close_in_scope({"tr", "td", "th"}, {"table", "tbody", "thead", "tfoot", "body", "html"})
        elif tag in ("td", "th"):
            self._close_in_scope({"td", "th"}, {"tr", "table", "tbody", "thead", "tfoot", "body", "html"})
        elif tag in ("thead", "tbody", "tfoot"):
            self._close_in_scope({"thead", "tbody", "tfoot", "tr", "td", "th"}, {"table", "body", "html"})
        elif tag == "option":
            self._close_in_scope({"option"}, {"select", "datalist", "optgroup", "body", "html"})
        elif tag == "optgroup":
            self._close_in_scope({"optgroup", "option"}, {"select", "body", "html"})

    # -- parser callbacks -------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        self._autoclose(tag)
        if tag == "html" and self._html is not None:
            if self._html not in self.stack and len(self.stack) < MAX_DEPTH:
                self.stack.append(self._html)
            return
        if tag == "body" and self._body is not None:
            # A second <body> simply re-opens the existing body element so that
            # stray content is attached to it rather than to the document root.
            if self._body not in self.stack and len(self.stack) < MAX_DEPTH:
                self.stack.append(self._body)
            return
        attr_map: dict[str, str] = {}
        for name, value in attrs:
            key = name.lower()
            if key not in attr_map:
                attr_map[key] = value if value is not None else ""
        parent = self.stack[-1]
        element = Element(tag, attr_map, parent)
        parent.children.append(element)
        if tag == "html":
            self._html = element
        elif tag == "body":
            self._body = element
        if tag not in VOID_TAGS and len(self.stack) < MAX_DEPTH:
            self.stack.append(element)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        self._autoclose(tag)
        attr_map: dict[str, str] = {}
        for name, value in attrs:
            key = name.lower()
            if key not in attr_map:
                attr_map[key] = value if value is not None else ""
        parent = self.stack[-1]
        element = Element(tag, attr_map, parent)
        parent.children.append(element)
        if tag == "html":
            self._html = element
        elif tag == "body":
            self._body = element

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in VOID_TAGS:
            return
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                self._close_from(index)
                return

    def handle_data(self, data: str) -> None:
        if not data:
            return
        parent = self.stack[-1]
        parent.children.append(Text(data, parent))


def parse_html(html: str) -> Element:
    """Parse an HTML string into a DOM tree rooted at a ``#document`` element."""
    builder = _TreeBuilder()
    try:
        builder.feed(html)
        builder.close()
    except Exception:  # pragma: no cover - HTMLParser is extremely tolerant
        pass
    return builder.root


# ---------------------------------------------------------------------------
# Charset detection
# ---------------------------------------------------------------------------

def _lookup_codec(name: str) -> str | None:
    try:
        return codecs.lookup(name.strip()).name
    except (LookupError, ValueError):
        return None


def decode_html(data: bytes, content_type: str | None = None) -> tuple[str, str]:
    """Decode raw HTML bytes using BOM, HTTP header, meta charset and fallbacks.

    Returns ``(text, charset_used)``.
    """
    if not data:
        return "", "utf-8"
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig", errors="replace"), "utf-8"
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return data.decode("utf-16", errors="replace"), "utf-16"

    candidates: list[str] = []
    if content_type:
        match = _HEADER_CHARSET_RE.search(content_type)
        if match:
            codec = _lookup_codec(match.group(1))
            if codec:
                candidates.append(codec)
    head = data[:4096]
    match = _META_CHARSET_BYTES_RE.search(head)
    if match:
        codec = _lookup_codec(match.group(1).decode("ascii", errors="ignore"))
        if codec and codec not in candidates:
            candidates.append(codec)
    for fallback in ("utf-8", "cp1252", "latin-1"):
        if fallback not in candidates:
            candidates.append(fallback)

    for codec in candidates:
        try:
            return data.decode(codec), codec
        except (UnicodeDecodeError, LookupError):
            continue
    return data.decode("utf-8", errors="replace"), "utf-8"  # pragma: no cover


# ---------------------------------------------------------------------------
# Traversal helpers
# ---------------------------------------------------------------------------

def walk(node: Element) -> Iterator[Element]:
    """Yield all descendant elements of ``node`` in document order (excluding node)."""
    stack: list[Element] = list(reversed([c for c in node.children if isinstance(c, Element)]))
    while stack:
        current = stack.pop()
        yield current
        for child in reversed(current.children):
            if isinstance(child, Element):
                stack.append(child)


def walk_nodes(node: Element) -> Iterator[Text | Element]:
    """Yield all descendant nodes (elements and text) in document order."""
    stack: list[Text | Element] = list(reversed(node.children))
    while stack:
        current = stack.pop()
        yield current
        if isinstance(current, Element):
            for child in reversed(current.children):
                stack.append(child)


def element_children(node: Element) -> list[Element]:
    return [child for child in node.children if isinstance(child, Element)]


def find_all(
    root: Element,
    tag: str | set[str] | tuple[str, ...] | None = None,
    *,
    cls: str | None = None,
    id_: str | None = None,
    attrs: dict[str, str] | None = None,
    predicate: Callable[[Element], bool] | None = None,
) -> list[Element]:
    """Return descendant elements matching all given criteria."""
    tags = {tag} if isinstance(tag, str) else set(tag) if tag else None
    results: list[Element] = []
    for element in walk(root):
        if tags is not None and element.tag not in tags:
            continue
        if cls is not None and cls not in element.classes:
            continue
        if id_ is not None and element.element_id != id_:
            continue
        if attrs and any(element.attrs.get(k) != v for k, v in attrs.items()):
            continue
        if predicate is not None and not predicate(element):
            continue
        results.append(element)
    return results


def find(root: Element, tag: str | set[str] | tuple[str, ...] | None = None, **kwargs) -> Element | None:
    for element in walk(root):
        tags = {tag} if isinstance(tag, str) else set(tag) if tag else None
        if tags is not None and element.tag not in tags:
            continue
        if kwargs.get("cls") is not None and kwargs["cls"] not in element.classes:
            continue
        if kwargs.get("id_") is not None and element.element_id != kwargs["id_"]:
            continue
        if kwargs.get("attrs") and any(element.attrs.get(k) != v for k, v in kwargs["attrs"].items()):
            continue
        predicate = kwargs.get("predicate")
        if predicate is not None and not predicate(element):
            continue
        return element
    return None


def text_content(node: Text | Element, *, separator: str = "", strip: bool = False) -> str:
    """Concatenate all text under ``node`` in document order."""
    if isinstance(node, Text):
        return node.data.strip() if strip else node.data
    pieces: list[str] = []
    stack: list[Text | Element] = list(reversed(node.children))
    while stack:
        current = stack.pop()
        if isinstance(current, Text):
            pieces.append(current.data)
        else:
            for child in reversed(current.children):
                stack.append(child)
    text = separator.join(pieces) if separator else "".join(pieces)
    return text.strip() if strip else text


def direct_text(node: Element) -> str:
    """Text directly inside ``node`` (not inside child elements)."""
    return "".join(child.data for child in node.children if isinstance(child, Text))


def has_ancestor(node: Element, tags: Iterable[str]) -> bool:
    wanted = set(tags)
    parent = node.parent
    while parent is not None:
        if parent.tag in wanted:
            return True
        parent = parent.parent
    return False


def remove(node: Text | Element) -> None:
    """Detach ``node`` from its parent."""
    parent = node.parent
    if parent is None:
        return
    try:
        parent.children.remove(node)
    except ValueError:  # pragma: no cover - already removed
        return
    node.parent = None


def unwrap(node: Element) -> None:
    """Replace ``node`` with its children, preserving order."""
    parent = node.parent
    if parent is None:
        return
    try:
        index = parent.children.index(node)
    except ValueError:  # pragma: no cover
        return
    for child in node.children:
        child.parent = parent
    parent.children[index : index + 1] = node.children
    node.children = []
    node.parent = None


def serialize_node(node: Text | Element) -> str:
    """Serialise a node back to HTML (used for ``type: html`` extraction)."""
    if isinstance(node, Text):
        return _html.escape(node.data, quote=False)
    attrs = "".join(
        f' {name}="{_html.escape(value, quote=True)}"' if value != "" else f" {name}"
        for name, value in node.attrs.items()
    )
    if node.tag in VOID_TAGS:
        return f"<{node.tag}{attrs}>"
    inner = "".join(serialize_node(child) for child in node.children)
    return f"<{node.tag}{attrs}>{inner}</{node.tag}>"


def inner_html(node: Element) -> str:
    return "".join(serialize_node(child) for child in node.children)


def outer_html(node: Element) -> str:
    return serialize_node(node)
