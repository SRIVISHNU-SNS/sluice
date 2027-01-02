"""Tests for heading-aware Markdown chunking."""

from __future__ import annotations

import pytest

from sluice.chunker import _iter_sections, chunk_markdown, split_text


def test_sections_follow_heading_paths() -> None:
    markdown = (
        "# Title\n\nIntro paragraph.\n\n"
        "## Part A\n\nContent A.\n\n"
        "### Detail\n\nDeep content.\n\n"
        "## Part B\n\nContent B.\n\n"
        "```python\n# not a heading\nprint('hi')\n```\n\n"
        "### Deep in B\n\nMore text.\n"
    )
    sections = _iter_sections(markdown)
    paths = [path for path, _ in sections]
    assert paths == [
        ["Title"],
        ["Title", "Part A"],
        ["Title", "Part A", "Detail"],
        ["Title", "Part B"],
        ["Title", "Part B", "Deep in B"],
    ]
    bodies = [body for _, body in sections]
    assert bodies[0] == "Intro paragraph."
    assert "# not a heading" in bodies[3]
    assert bodies[4] == "More text."


def test_sections_ignore_headings_before_any_content_and_empty_docs() -> None:
    assert _iter_sections("# Only a heading\n\n## Another\n") == []
    assert _iter_sections("") == []
    sections = _iter_sections("Plain text without headings")
    assert sections == [([], "Plain text without headings")]


def test_chunk_markdown_carries_context_and_deterministic_ids() -> None:
    markdown = "# Guide\n\nIntro.\n\n## Install\n\nRun pip install sluice-web now.\n"
    chunks = chunk_markdown(markdown, url="https://example.com/guide", title="Guide", max_chars=100, overlap=10)
    assert len(chunks) == 2
    first, second = chunks
    assert first.index == 0 and second.index == 1
    assert first.heading_path == ["Guide"] and second.heading_path == ["Guide", "Install"]
    assert second.heading == "Install"
    assert all(chunk.url == "https://example.com/guide" and chunk.title == "Guide" for chunk in chunks)
    assert first.text == "Intro." and second.text == "Run pip install sluice-web now."
    again = chunk_markdown(markdown, url="https://example.com/guide", title="Guide", max_chars=100, overlap=10)
    assert [c.id for c in chunks] == [c.id for c in again]
    assert all(len(chunk.id) == 16 and chunk.chars == len(chunk.text) for chunk in chunks)


def test_chunk_markdown_empty() -> None:
    assert chunk_markdown("") == []
    assert chunk_markdown("# Heading\n\n   \n") == []


def test_split_text_basic_and_validation() -> None:
    assert split_text("") == []
    assert split_text("short") == ["short"]
    with pytest.raises(ValueError):
        split_text("x" * 50, max_chars=10)
    long_text = " ".join(f"word{i}" for i in range(200))
    chunks = split_text(long_text, max_chars=300, overlap=50)
    assert len(chunks) > 1
    assert all(len(chunk) <= 300 for chunk in chunks)
    assert all(chunk.strip() == chunk for chunk in chunks)
    # Consecutive chunks overlap and together cover every word exactly once at the edges.
    assert chunks[0].split()[0] == "word0"
    assert chunks[-1].split()[-1] == "word199"
    words = {word for chunk in chunks for word in chunk.split()}
    assert words == {f"word{i}" for i in range(200)}
    assert set(chunks[0].split()) & set(chunks[1].split())
    assert chunks[0].split()[-1] != chunks[-1].split()[0]


def test_split_text_prefers_paragraph_boundaries() -> None:
    text = ("A" * 100) + "\n\n" + ("B" * 100) + "\n\n" + ("C" * 100)
    chunks = split_text(text, max_chars=210, overlap=0)
    assert chunks == ["A" * 100 + "\n\n" + "B" * 100, "C" * 100]


def test_split_text_no_spaces_and_overlap_clamped() -> None:
    text = "x" * 1000
    chunks = split_text(text, max_chars=300, overlap=5000)
    assert len(chunks) >= 3
    assert all(len(c) <= 300 for c in chunks)
    assert "".join(chunks).count("x") >= 1000
