"""HTML DOM to clean GitHub-flavoured Markdown conversion."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import urljoin, urlsplit

from .dom import Element, Text, element_children, parse_html, text_content
from .readability import extract_main

SKIP_TAGS = frozenset(
    {
        "script", "style", "noscript", "template", "svg", "canvas", "iframe", "object",
        "embed", "form", "button", "input", "select", "textarea", "nav", "footer",
        "aside", "dialog", "menu", "link", "meta", "base", "audio", "video", "map",
        "area", "track", "source", "head", "title",
    }
)

HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})

BLOCK_TAGS = frozenset(
    {
        "address", "article", "aside", "blockquote", "center", "dd", "details", "div",
        "dl", "dt", "fieldset", "figcaption", "figure", "footer", "form", "h1", "h2",
        "h3", "h4", "h5", "h6", "header", "hgroup", "hr", "legend", "li", "main", "nav",
        "ol", "p", "pre", "section", "summary", "table", "ul", "body", "html",
        "#document",
    }
)

_WS_RE = re.compile(r"\s+")
_BACKTICK_RUN_RE = re.compile(r"`+")
_FENCE_RUN_RE = re.compile(r"`{3,}")
_LANG_CLASS_RE = re.compile(r"^(?:language|lang|highlight)-(.+)$", re.I)


def _norm_text(data: str) -> str:
    """Collapse HTML whitespace in a text node, preserving boundary spaces."""
    if not data:
        return ""
    return _WS_RE.sub(" ", data.replace("\xa0", " "))


def _collapse_outside_code(text: str) -> str:
    """Collapse runs of spaces/tabs outside inline code spans."""
    out: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "`":
            j = i
            while j < n and text[j] == "`":
                j += 1
            run = j - i
            k = j
            end = -1
            while k < n:
                if text[k] == "`":
                    m = k
                    while m < n and text[m] == "`":
                        m += 1
                    if m - k == run:
                        end = m
                        break
                    k = m
                else:
                    k += 1
            if end != -1:
                out.append(text[i:end])
                i = end
                continue
            out.append(text[i:j])
            i = j
            continue
        if ch in " \t":
            j = i
            while j < n and text[j] in " \t":
                j += 1
            prev = out[-1][-1] if out and out[-1] else ""
            nxt = text[j] if j < n else ""
            if prev and prev != "\n" and nxt and nxt != "\n":
                out.append(" ")
            i = j
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _clean_inline(text: str) -> str:
    collapsed = _collapse_outside_code(text)
    lines = [line.strip(" \t") for line in collapsed.split("\n")]
    # Drop whitespace-only lines created around hard breaks.
    return "\n".join(lines).strip()


def _wrap(marker: str, inner: str) -> str:
    if not inner or not inner.strip():
        return inner
    lead = " " if inner[0].isspace() else ""
    trail = " " if inner[-1].isspace() else ""
    core = inner.strip()
    if not core:
        return inner
    return f"{lead}{marker}{core}{marker}{trail}"


def _code_span(text: str) -> str:
    text = text.strip()
    if not text:
        return ""
    runs = [len(m.group()) for m in _BACKTICK_RUN_RE.finditer(text)]
    if not runs:
        return f"`{text}`"
    fence = "`" * (max(runs) + 1)
    if text.startswith("`") or text.endswith("`"):
        return f"{fence} {text} {fence}"
    return f"{fence}{text}{fence}"


class MarkdownRenderer:
    """Render a DOM subtree as Markdown."""

    def __init__(self, base_url: str = "") -> None:
        self.base_url = base_url or ""

    # -- public API -------------------------------------------------------
    def render(self, node: Element) -> str:
        blocks = self._blocks(node)
        text = "\n\n".join(block for block in blocks if block and block.strip())
        text = re.sub(r"\n{3,}", "\n\n", text)
        lines = [line.rstrip() for line in text.split("\n")]
        return "\n".join(lines).strip()

    # -- URLs -------------------------------------------------------------
    def _resolve(self, target: str) -> str | None:
        target = (target or "").strip()
        if not target or target.lower().startswith(("javascript:", "data:", "blob:", "vbscript:")):
            return None
        try:
            absolute = urljoin(self.base_url, target) if self.base_url else target
            scheme = urlsplit(absolute).scheme.lower()
        except ValueError:
            return None
        if scheme not in ("http", "https"):
            return None
        return absolute.replace(" ", "%20")

    # -- block level ------------------------------------------------------
    def _blocks(self, container: Element) -> list[str]:
        blocks: list[str] = []
        buffer: list[str] = []

        def flush() -> None:
            if buffer:
                inline = _clean_inline("".join(buffer))
                if inline:
                    blocks.append(inline)
                buffer.clear()

        for child in container.children:
            if isinstance(child, Text):
                buffer.append(_norm_text(child.data))
                continue
            tag = child.tag
            if tag in SKIP_TAGS:
                continue
            if tag in BLOCK_TAGS:
                flush()
                blocks.extend(self._block(child))
            else:
                buffer.append(self._inline(child))
        flush()
        return blocks

    def _block(self, el: Element) -> list[str]:
        tag = el.tag
        if tag in HEADING_TAGS:
            text = _clean_inline(self._inline_children(el))
            return [f"{'#' * int(tag[1])} {text}"] if text else []
        if tag == "p":
            text = _clean_inline(self._inline_children(el))
            return [text] if text else []
        if tag == "hr":
            return ["---"]
        if tag == "pre":
            block = self._pre(el)
            return [block] if block else []
        if tag == "blockquote":
            inner = self._blocks(el)
            if not inner:
                return []
            body = "\n\n".join(inner)
            quoted = "\n".join(("> " + line) if line else ">" for line in body.split("\n"))
            return [quoted]
        if tag in ("ul", "ol"):
            rendered = self._list(el)
            return [rendered] if rendered else []
        if tag == "table":
            rendered = self._table(el)
            return [rendered] if rendered else []
        if tag == "dl":
            out: list[str] = []
            for child in element_children(el):
                if child.tag == "dt":
                    text = _clean_inline(self._inline_children(child))
                    if text:
                        out.append(f"**{text}**")
                elif child.tag == "dd":
                    out.extend(self._blocks(child))
                else:
                    out.extend(self._block(child))
            return out
        if tag == "dt":
            text = _clean_inline(self._inline_children(el))
            return [f"**{text}**"] if text else []
        if tag == "li":
            rendered = self._list_item(el)
            return [rendered] if rendered else []
        if tag == "figcaption":
            text = _clean_inline(self._inline_children(el))
            return [f"*{text}*"] if text else []
        if tag == "summary":
            text = _clean_inline(self._inline_children(el))
            return [f"**{text}**"] if text else []
        if tag == "header":
            return self._blocks(el)
        # Generic containers (div, section, article, main, body, figure, details, ...)
        return self._blocks(el)

    # -- lists ------------------------------------------------------------
    def _list(self, el: Element, depth: int = 0) -> str:
        ordered = el.tag == "ol"
        counter = 1
        if ordered:
            try:
                counter = int(el.get("start") or "1")
            except ValueError:
                counter = 1
        items: list[str] = []
        for child in element_children(el):
            if child.tag != "li":
                continue
            marker = f"{counter}. " if ordered else "- "
            if ordered:
                counter += 1
            content = self._list_item(child)
            if not content:
                continue
            lines = content.split("\n")
            indent = " " * len(marker)
            first = marker + lines[0]
            rest = [indent + line if line else "" for line in lines[1:]]
            items.append("\n".join([first, *rest]))
        return "\n".join(items)

    def _list_item(self, li: Element) -> str:
        segments: list[tuple[str, str]] = []
        buffer: list[str] = []

        def flush() -> None:
            if buffer:
                text = _clean_inline("".join(buffer))
                if text:
                    segments.append(("text", text))
                buffer.clear()

        for child in li.children:
            if isinstance(child, Text):
                buffer.append(_norm_text(child.data))
                continue
            tag = child.tag
            if tag in SKIP_TAGS:
                continue
            if tag in ("ul", "ol"):
                flush()
                nested = self._list(child)
                if nested:
                    segments.append(("list", nested))
            elif tag == "p":
                flush()
                text = _clean_inline(self._inline_children(child))
                if text:
                    segments.append(("text", text))
            elif tag in BLOCK_TAGS:
                flush()
                for block in self._block(child):
                    if block:
                        segments.append(("block", block))
            else:
                buffer.append(self._inline(child))
        flush()

        out = ""
        for kind, value in segments:
            if kind == "list":
                out = f"{out}\n{value}" if out else value
            else:
                out = f"{out}\n\n{value}" if out else value
        return out

    # -- tables -----------------------------------------------------------
    def _table(self, table: Element) -> str:
        rows: list[Element] = []
        for child in element_children(table):
            if child.tag == "tr":
                rows.append(child)
            elif child.tag in ("thead", "tbody", "tfoot"):
                rows.extend(c for c in element_children(child) if c.tag == "tr")
        grid: list[list[Element]] = []
        for row in rows:
            cells = [c for c in element_children(row) if c.tag in ("td", "th")]
            if cells:
                grid.append(cells)
        if not grid:
            return ""
        header = grid[0]
        ncols = max(len(row) for row in grid)
        renders = []
        for row in grid:
            values = []
            for cell in row:
                text = _clean_inline(self._inline_children(cell))
                text = text.replace("\n", "<br>").replace("|", "\\|")
                values.append(text)
            while len(values) < ncols:
                values.append("")
            renders.append(values)

        alignments: list[str] = []
        for index in range(ncols):
            align = ""
            if index < len(header):
                cell = header[index]
                align = (cell.get("align") or "").lower().strip()
                if not align:
                    match = re.search(r"text-align\s*:\s*(left|right|center)", cell.get("style"), re.I)
                    if match:
                        align = match.group(1).lower()
            if align == "center":
                alignments.append(":---:")
            elif align == "right":
                alignments.append("---:")
            elif align == "left":
                alignments.append(":---")
            else:
                alignments.append("---")

        lines = ["| " + " | ".join(renders[0]) + " |", "| " + " | ".join(alignments) + " |"]
        for values in renders[1:]:
            lines.append("| " + " | ".join(values) + " |")
        return "\n".join(lines)

    # -- code blocks ------------------------------------------------------
    def _pre(self, el: Element) -> str:
        code_el: Element | None = None
        for child in el.children:
            if isinstance(child, Element) and child.tag == "code":
                code_el = child
                break
        lang = ""
        for candidate in (code_el, el):
            if candidate is None:
                continue
            for cls in candidate.classes:
                match = _LANG_CLASS_RE.match(cls)
                if match:
                    lang = match.group(1)
                    break
            if not lang:
                lang = candidate.get("data-language").strip()
            if lang:
                break
        raw = text_content(el).replace("\r\n", "\n").replace("\r", "\n").strip("\n")
        if not raw.strip():
            return ""
        runs = [len(m.group()) for m in _FENCE_RUN_RE.finditer(raw)]
        fence = "`" * max(3, (max(runs) + 1) if runs else 3)
        lang = re.sub(r"[^\w+#.-]", "", lang)
        return f"{fence}{lang}\n{raw}\n{fence}"

    # -- inline level -----------------------------------------------------
    def _inline_children(self, el: Element) -> str:
        parts: list[str] = []
        for child in el.children:
            if isinstance(child, Text):
                parts.append(_norm_text(child.data))
            elif child.tag not in SKIP_TAGS:
                parts.append(self._inline(child))
        return "".join(parts)

    def _inline(self, el: Element) -> str:
        tag = el.tag
        if tag in SKIP_TAGS:
            return ""
        if tag == "br":
            return "\\\n"
        if tag == "wbr":
            return ""
        if tag == "img":
            if el.get("aria-hidden").lower() == "true":
                return ""
            src = self._resolve(el.get("src") or el.get("data-src") or "")
            if not src:
                return ""
            alt = (
                _norm_text(el.get("alt")).strip().replace("[", "\\[").replace("]", "\\]").replace("\n", " ")
            )
            title = _norm_text(el.get("title")).strip().replace('"', '\\"')
            suffix = f' "{title}"' if title else ""
            return f"![{alt}]({src}{suffix})"
        if tag in ("strong", "b"):
            return _wrap("**", self._inline_children(el))
        if tag in ("em", "i"):
            return _wrap("*", self._inline_children(el))
        if tag in ("del", "s", "strike"):
            return _wrap("~~", self._inline_children(el))
        if tag in ("code", "kbd", "samp", "tt"):
            raw = _WS_RE.sub(" ", text_content(el).replace("\xa0", " ")).strip()
            return _code_span(raw) if raw else ""
        if tag == "a":
            return self._anchor(el)
        if tag in ("sup", "sub"):
            inner = self._inline_children(el)
            return inner
        if tag in BLOCK_TAGS:
            # Block content in an inline context (for example a block-level link).
            inner = self._inline_children(el)
            return f" {inner} " if inner.strip() else ""
        return self._inline_children(el)

    def _anchor(self, el: Element) -> str:
        href = (el.get("href") or "").strip()
        raw_inner = self._inline_children(el)
        core = _clean_inline(raw_inner)
        if not core or not href:
            return raw_inner
        lower = href.lower()
        if lower.startswith(("mailto:", "tel:", "javascript:", "data:", "blob:", "vbscript:")):
            return raw_inner
        if href.startswith("#"):
            resolved = href
        else:
            resolved = self._resolve(href)
        if not resolved:
            return raw_inner
        title = _norm_text(el.get("title")).strip().replace('"', '\\"')
        target = f"({resolved}" + (f' "{title}"' if title else "") + ")"
        lead = " " if raw_inner[:1].isspace() else ""
        trail = " " if raw_inner[-1:].isspace() else ""
        return f"{lead}[{core}]{target}{trail}"


def plain_text(node: Element) -> str:
    """Extract readable plain text (block-separated) from a DOM subtree.

    Preformatted blocks keep their internal whitespace; everything else has
    runs of whitespace collapsed to single spaces.
    """
    pieces: list[str] = []
    pre_blocks: list[str] = []

    def visit(el: Element) -> None:
        for child in el.children:
            if isinstance(child, Text):
                pieces.append(_WS_RE.sub(" ", child.data.replace("\xa0", " ")))
            elif child.tag in SKIP_TAGS:
                continue
            elif child.tag == "br":
                pieces.append("\n")
            elif child.tag == "pre":
                token = f"\x00PRE{len(pre_blocks)}\x00"
                pre_blocks.append(text_content(child).strip("\n"))
                pieces.append("\n" + token + "\n")
            elif child.tag in BLOCK_TAGS:
                pieces.append("\n")
                visit(child)
                pieces.append("\n")
            else:
                visit(child)

    visit(node)
    text = "".join(pieces)
    lines = [_WS_RE.sub(" ", line).strip() for line in text.split("\n")]
    cleaned: list[str] = []
    for line in lines:
        if line:
            cleaned.append(line)
        elif cleaned and cleaned[-1] != "":
            cleaned.append("")
    joined = "\n".join(cleaned).strip()
    for index, block in enumerate(pre_blocks):
        joined = joined.replace(f"\x00PRE{index}\x00", block)
    return joined


def html_to_markdown(html: str, base_url: str = "", only_main: bool = True) -> str:
    """Convenience helper: HTML string -> Markdown string."""
    root = parse_html(html)
    node = extract_main(root).node if only_main else root
    return MarkdownRenderer(base_url).render(node)


_FRONTMATTER_FIELDS = (
    "title",
    "url",
    "final_url",
    "description",
    "author",
    "published_time",
    "modified_time",
    "site_name",
    "lang",
    "fetched_at",
    "word_count",
)


def format_frontmatter(metadata: dict[str, Any], fields: tuple[str, ...] | None = None) -> str:
    """Render metadata as a YAML frontmatter block (without trailing body)."""
    keys = fields or _FRONTMATTER_FIELDS
    lines: list[str] = []
    for key in keys:
        value = metadata.get(key)
        if value in (None, "", [], {}):
            continue
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            lines.append(f"{key}: {value}")
        else:
            lines.append(f"{key}: {json.dumps(str(value), ensure_ascii=False)}")
    if not lines:
        return ""
    return "---\n" + "\n".join(lines) + "\n---\n"


def with_frontmatter(markdown: str, metadata: dict[str, Any]) -> str:
    front = format_frontmatter(metadata)
    if not front:
        return markdown
    return front + "\n" + markdown.lstrip("\n")
