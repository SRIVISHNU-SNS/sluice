"""A small CSS selector engine for schema-based extraction.

Supports the practical subset used by scraping schemas:

* type selectors (``h1``, ``a``), universal (``*``), ``#id`` and ``.class``
* attribute selectors: ``[attr]``, ``[attr=value]``, ``*=``, ``^=``, ``$=``, ``~=``, ``|=``
* combinators: descendant (space) and child (``>``)
* selector lists (comma separated)
* structural pseudo-classes: ``:first-child``, ``:last-child``, ``:nth-child(n)``
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .dom import Element, walk
from .errors import ConfigError


@dataclass(frozen=True)
class _Compound:
    tag: str | None = None
    id: str | None = None
    classes: tuple[str, ...] = ()
    attrs: tuple[tuple[str, str | None, str | None], ...] = ()
    pseudos: tuple[str, ...] = ()


@dataclass
class _Complex:
    # list of (combinator connecting previous part, compound); first combinator is None
    parts: list[tuple[str | None, _Compound]] = field(default_factory=list)


def _split_top_level(text: str, delimiter: str) -> list[str]:
    parts: list[str] = []
    depth = 0
    quote = ""
    current: list[str] = []
    for ch in text:
        if quote:
            current.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            current.append(ch)
        elif ch in "[(":
            depth += 1
            current.append(ch)
        elif ch in "])":
            depth -= 1
            current.append(ch)
        elif ch == delimiter and depth == 0:
            parts.append("".join(current))
            current = []
        else:
            current.append(ch)
    parts.append("".join(current))
    return parts


def _parse_compound(text: str) -> _Compound:
    tag: str | None = None
    ident: str | None = None
    classes: list[str] = []
    attrs: list[tuple[str, str | None, str | None]] = []
    pseudos: list[str] = []
    i = 0
    n = len(text)

    def read_ident(start: int) -> tuple[str, int]:
        j = start
        while j < n and (text[j].isalnum() or text[j] in "_-"):
            j += 1
        return text[start:j], j

    if i < n and text[i] == "*":
        i += 1
    elif i < n and (text[i].isalpha() or text[i] in "_-"):
        tag, i = read_ident(i)
        tag = tag.lower()

    while i < n:
        ch = text[i]
        if ch == "#":
            ident, i = read_ident(i + 1)
            if not ident:
                raise ConfigError(f"Invalid selector: {text!r}")
        elif ch == ".":
            cls, i = read_ident(i + 1)
            if not cls:
                raise ConfigError(f"Invalid selector: {text!r}")
            classes.append(cls)
        elif ch == "[":
            end = text.find("]", i + 1)
            if end == -1:
                raise ConfigError(f"Unterminated attribute selector: {text!r}")
            body = text[i + 1 : end].strip()
            op: str | None = None
            name = body
            value: str | None = None
            for candidate in ("*=", "^=", "$=", "~=", "|=", "="):
                pos = body.find(candidate)
                if pos != -1:
                    name = body[:pos].strip()
                    op = candidate
                    raw = body[pos + len(candidate) :].strip()
                    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
                        raw = raw[1:-1]
                    value = raw
                    break
            if not name:
                raise ConfigError(f"Invalid attribute selector: {text!r}")
            attrs.append((name.lower(), op, value))
            i = end + 1
        elif ch == ":":
            j = i + 1
            if j < n and text[j] == ":":
                raise ConfigError(f"Pseudo-elements are not supported: {text!r}")
            name_start = j
            while j < n and (text[j].isalnum() or text[j] in "-()"):
                j += 1
            pseudo = text[name_start:j].lower()
            if pseudo not in ("first-child", "last-child") and not pseudo.startswith("nth-child("):
                raise ConfigError(f"Unsupported pseudo-class :{pseudo} in {text!r}")
            pseudos.append(pseudo)
            i = j
        else:
            raise ConfigError(f"Unexpected character {ch!r} in selector {text!r}")
    return _Compound(tag=tag, id=ident, classes=tuple(classes), attrs=tuple(attrs), pseudos=tuple(pseudos))


def _parse_complex(selector: str) -> _Complex:
    """Parse one complex selector into ``(combinator, compound)`` parts."""
    tokens: list[tuple[str, str]] = []  # ("sel", text) | ("comb", " " | ">")
    buffer: list[str] = []
    depth = 0
    quote = ""
    saw_space = False

    def push_sel() -> None:
        nonlocal saw_space
        chunk = "".join(buffer).strip()
        buffer.clear()
        if chunk:
            tokens.append(("sel", chunk))
        saw_space = False

    for ch in selector:
        if quote:
            buffer.append(ch)
            if ch == quote:
                quote = ""
            continue
        if ch in "\"'":
            quote = ch
            buffer.append(ch)
            continue
        if ch in "[(":
            depth += 1
            buffer.append(ch)
            continue
        if ch in "])":
            depth -= 1
            if depth < 0:
                raise ConfigError(f"Unbalanced brackets in selector: {selector!r}")
            buffer.append(ch)
            continue
        if depth == 0 and ch.isspace():
            if buffer:
                push_sel()
                saw_space = True
            elif tokens and tokens[-1][0] == "sel":
                saw_space = True
            continue
        if depth == 0 and ch == ">":
            if buffer:
                push_sel()
            if not tokens or tokens[-1][0] != "sel":
                raise ConfigError(f"Unexpected '>' in selector: {selector!r}")
            tokens.append(("comb", ">"))
            saw_space = False
            continue
        if not buffer:
            if saw_space:
                if not tokens or tokens[-1][0] != "sel":
                    raise ConfigError(f"Unexpected whitespace in selector: {selector!r}")
                tokens.append(("comb", " "))
                saw_space = False
        buffer.append(ch)
    if quote or depth != 0:
        raise ConfigError(f"Unterminated bracket or quote in selector: {selector!r}")
    if buffer:
        push_sel()
    if not tokens or tokens[-1][0] != "sel":
        raise ConfigError(f"Incomplete selector: {selector!r}")

    parts: list[tuple[str | None, _Compound]] = []
    combinator: str | None = None
    expect_sel = True
    for kind, text in tokens:
        if expect_sel:
            if kind != "sel":  # pragma: no cover - guarded by token construction
                raise ConfigError(f"Invalid selector: {selector!r}")
            parts.append((combinator if parts else None, _parse_compound(text)))
            combinator = None
            expect_sel = False
        else:
            if kind != "comb":  # pragma: no cover - guarded by token construction
                raise ConfigError(f"Invalid selector: {selector!r}")
            combinator = text
            expect_sel = True
    if expect_sel or not parts:  # pragma: no cover - guarded by token construction
        raise ConfigError(f"Incomplete selector: {selector!r}")
    return _Complex(parts=parts)


def parse_selector(selector: str) -> list[_Complex]:
    """Parse a selector list into complex selectors."""
    if not selector or not selector.strip():
        raise ConfigError("Selector is empty")
    complexes: list[_Complex] = []
    for chunk in _split_top_level(selector, ","):
        chunk = chunk.strip()
        if chunk:
            complexes.append(_parse_complex(chunk))
    if not complexes:
        raise ConfigError(f"Invalid selector: {selector!r}")
    return complexes


def _matches_compound(el: Element, compound: _Compound) -> bool:
    if compound.tag and compound.tag != "*" and el.tag != compound.tag:
        return False
    if compound.id is not None and el.attrs.get("id") != compound.id:
        return False
    if compound.classes:
        classes = el.classes
        for cls in compound.classes:
            if cls not in classes:
                return False
    for name, op, value in compound.attrs:
        if name not in el.attrs:
            return False
        if op is None:
            continue
        actual = el.attrs[name]
        assert value is not None
        if op == "=":
            ok = actual == value
        elif op == "*=":
            ok = value in actual
        elif op == "^=":
            ok = actual.startswith(value)
        elif op == "$=":
            ok = actual.endswith(value)
        elif op == "~=":
            ok = value in actual.split()
        elif op == "|=":
            ok = actual == value or actual.startswith(value + "-")
        else:  # pragma: no cover - parser only produces known operators
            ok = False
        if not ok:
            return False
    if compound.pseudos and el.parent is None:
        return False
    if compound.pseudos:
        siblings = [c for c in el.parent.children if isinstance(c, Element)] if el.parent else [el]
        position = siblings.index(el) + 1 if el in siblings else -1
        for pseudo in compound.pseudos:
            if pseudo == "first-child":
                if position != 1:
                    return False
            elif pseudo == "last-child":
                if position != len(siblings):
                    return False
            elif pseudo.startswith("nth-child(") and pseudo.endswith(")"):
                raw = pseudo[len("nth-child(") : -1].strip()
                try:
                    wanted = int(raw)
                except ValueError:
                    return False
                if position != wanted:
                    return False
    return True


def _matches_complex(el: Element, complex_sel: _Complex, index: int) -> bool:
    combinator, compound = complex_sel.parts[index]
    if not _matches_compound(el, compound):
        return False
    if index == 0:
        return True
    if combinator == ">":
        parent = el.parent
        return isinstance(parent, Element) and _matches_complex(parent, complex_sel, index - 1)
    ancestor = el.parent
    while isinstance(ancestor, Element):
        if _matches_complex(ancestor, complex_sel, index - 1):
            return True
        ancestor = ancestor.parent
    return False


def matches(el: Element, selector: str) -> bool:
    """Return True when ``el`` matches any complex selector in ``selector``."""
    for complex_sel in parse_selector(selector):
        if _matches_complex(el, complex_sel, len(complex_sel.parts) - 1):
            return True
    return False


def query_all(root: Element, selector: str) -> list[Element]:
    """Return all descendants of ``root`` matching ``selector`` in document order."""
    complexes = parse_selector(selector)
    results: list[Element] = []
    for element in walk(root):
        for complex_sel in complexes:
            if _matches_complex(element, complex_sel, len(complex_sel.parts) - 1):
                results.append(element)
                break
    return results


def query(root: Element, selector: str) -> Element | None:
    """Return the first descendant of ``root`` matching ``selector``, if any."""
    complexes = parse_selector(selector)
    for element in walk(root):
        for complex_sel in complexes:
            if _matches_complex(element, complex_sel, len(complex_sel.parts) - 1):
                return element
    return None
