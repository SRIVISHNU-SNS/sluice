"""Heading-aware Markdown chunking for RAG, embeddings and local search."""

from __future__ import annotations

import hashlib
import re

from .models import Chunk
from .quality import estimate_tokens

_HEADING_RE = re.compile(r"^(#{1,6})[ \t]+(.+?)[ \t]*#*[ \t]*$")
_FENCE_OPEN_RE = re.compile(r"^[ \t]*(`{3,}|~{3,})")


def _iter_sections(markdown: str) -> list[tuple[list[str], str]]:
    """Split Markdown into ``(heading_path, body)`` sections, ignoring code fences."""
    sections: list[tuple[list[str], str]] = []
    path: list[tuple[int, str]] = []
    buffer: list[str] = []
    fence_char = ""
    fence_len = 0

    def close() -> None:
        body = "\n".join(buffer).strip()
        if body:
            sections.append(([title for _, title in path], body))

    for line in markdown.split("\n"):
        fence_match = _FENCE_OPEN_RE.match(line)
        if fence_match:
            marker = fence_match.group(1)
            if not fence_char:
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len and line.strip() == marker:
                fence_char = ""
                fence_len = 0
            buffer.append(line)
            continue
        if not fence_char:
            heading = _HEADING_RE.match(line)
            if heading:
                close()
                buffer = []
                level = len(heading.group(1))
                title = re.sub(r"[ \t]+#+[ \t]*$", "", heading.group(2)).strip()
                path = [(lvl, txt) for lvl, txt in path if lvl < level]
                path.append((level, title))
                continue
        buffer.append(line)
    close()
    return sections


def split_text(text: str, max_chars: int = 1800, overlap: int = 200) -> list[str]:
    """Split text into overlapping windows, preferring paragraph/sentence boundaries."""
    text = text.strip()
    if not text:
        return []
    if max_chars < 100:
        raise ValueError("max_chars must be at least 100")
    overlap = max(0, min(overlap, max_chars // 2))
    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0
    length = len(text)
    sentence_separators = (". ", "? ", "! ", "; ", ", ")
    while start < length:
        limit = min(start + max_chars, length)
        end = limit
        if limit < length:
            # Only cut in the second half of the window so chunks stay substantial.
            floor = start + max(1, max_chars // 2)
            for separator in ("\n\n", "\n", *sentence_separators, " "):
                index = text.rfind(separator, floor, limit)
                if index == -1:
                    continue
                if separator in sentence_separators:
                    end = index + len(separator)
                elif separator == " ":
                    end = index + 1
                else:
                    end = index
                break
        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        if end >= length:
            break
        next_start = end - overlap
        if overlap > 0:
            # Snap the overlap start backwards to the beginning of a word.
            while next_start > start and text[next_start - 1] not in " \n\t":
                next_start -= 1
        while next_start < length and text[next_start] in " \n\t":
            next_start += 1
        if next_start <= start:
            next_start = end
        start = next_start
    return chunks


def _chunk_id(url: str, index: int, text: str) -> str:
    digest = hashlib.sha1(f"{url}\x00{index}\x00{text}".encode()).hexdigest()
    return digest[:16]


def chunk_markdown(
    markdown: str,
    *,
    url: str = "",
    title: str = "",
    max_chars: int = 1800,
    overlap: int = 200,
) -> list[Chunk]:
    """Split Markdown into retrieval-friendly chunks that carry their heading path."""
    chunks: list[Chunk] = []
    index = 0
    for heading_path, body in _iter_sections(markdown):
        heading = heading_path[-1] if heading_path else ""
        for piece in split_text(body, max_chars=max_chars, overlap=overlap):
            chunks.append(
                Chunk(
                    id=_chunk_id(url, index, piece),
                    index=index,
                    url=url,
                    title=title,
                    heading=heading,
                    heading_path=list(heading_path),
                    text=piece,
                    chars=len(piece),
                    tokens=estimate_tokens(piece),
                )
            )
            index += 1
    return chunks
