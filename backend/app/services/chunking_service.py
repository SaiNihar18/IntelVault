from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(slots=True)
class ChunkCandidate:
    content: str
    metadata: dict[str, object]


# ---------------------------------------------------------------------------
# Fixed-size character windows (the original strategy, kept for comparison)
# ---------------------------------------------------------------------------


def chunk_text(text: str, *, chunk_size: int, overlap: int) -> list[str]:
    cleaned = text.strip()
    if not cleaned:
        return []

    if overlap >= chunk_size:
        overlap = max(0, chunk_size // 4)

    chunks: list[str] = []
    step = max(1, chunk_size - overlap)
    start = 0
    length = len(cleaned)

    while start < length:
        end = min(length, start + chunk_size)
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start += step

    return chunks


def chunk_segments(
    segments: list[dict[str, object]],
    *,
    chunk_size: int,
    overlap: int,
) -> list[ChunkCandidate]:
    out: list[ChunkCandidate] = []
    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue

        segment_meta = dict(segment.get("metadata", {}))
        text_chunks = chunk_text(text, chunk_size=chunk_size, overlap=overlap)
        for piece_index, piece in enumerate(text_chunks):
            out.append(
                ChunkCandidate(
                    content=piece,
                    metadata={
                        **segment_meta,
                        "segment_chunk_index": piece_index,
                    },
                )
            )
    return out


# ---------------------------------------------------------------------------
# Structure-aware chunking
# ---------------------------------------------------------------------------

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[\"'(\[]?[A-Z0-9₹$])")
MIN_BODY_CHARS = 200


@dataclass(slots=True)
class _Section:
    path: tuple[str, ...]
    blocks: list[str]


def _split_sections(text: str) -> list[_Section]:
    """Group lines into blocks (paragraphs, tables, lists) under their heading path."""
    sections: list[_Section] = []
    path: list[tuple[int, str]] = []
    current = _Section(path=(), blocks=[])
    block: list[str] = []

    def flush_block() -> None:
        if block:
            current.blocks.append("\n".join(block).strip())
            block.clear()

    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        heading = _HEADING.match(line)
        if heading:
            flush_block()
            if current.blocks:
                sections.append(current)
            level, title = len(heading.group(1)), heading.group(2).strip()
            path = [(lvl, t) for lvl, t in path if lvl < level] + [(level, title)]
            current = _Section(path=tuple(t for _, t in path), blocks=[])
        elif not line.strip():
            flush_block()
        else:
            # A table or list stays one block; a change between table and prose starts a new one.
            if block and line.lstrip().startswith("|") != block[-1].lstrip().startswith("|"):
                flush_block()
            block.append(line)
    flush_block()
    if current.blocks:
        sections.append(current)
    return sections


def _split_oversized(unit: str, budget: int) -> list[str]:
    """Break a block that does not fit: by lines, then sentences, then hard character cuts."""
    if len(unit) <= budget:
        return [unit]
    lines = unit.split("\n")
    pieces = lines if len(lines) > 1 else _SENTENCE_END.split(unit)
    if len(pieces) == 1:
        return [unit[i : i + budget] for i in range(0, len(unit), budget)]
    out: list[str] = []
    for piece in pieces:
        out.extend(_split_oversized(piece.strip(), budget))
    return [p for p in out if p]


def _pack(units: list[str], budget: int, overlap: int) -> list[str]:
    """Greedily pack units into bodies of at most ``budget`` chars, repeating trailing
    units (up to ``overlap`` chars) at the start of the next body for continuity."""
    bodies: list[str] = []
    current: list[str] = []
    size = 0
    for unit in units:
        added = len(unit) + (2 if current else 0)
        if current and size + added > budget:
            bodies.append("\n\n".join(current))
            carry: list[str] = []
            carried = 0
            for prev in reversed(current):
                if carried + len(prev) > overlap:
                    break
                carry.insert(0, prev)
                carried += len(prev) + 2
            current, size = carry, max(0, carried - 2)
            added = len(unit) + (2 if current else 0)
        current.append(unit)
        size += added
    if current:
        bodies.append("\n\n".join(current))
    return bodies


def chunk_structured(text: str, *, chunk_size: int, overlap: int) -> list[tuple[str, str]]:
    """Split text into (section_path, chunk_content) pairs.

    Chunks never cross a heading, never cut a sentence unless a single sentence
    is longer than the chunk, and start with their section path so each chunk
    carries the context a reader (or an embedding) needs.
    """
    out: list[tuple[str, str]] = []
    for section in _split_sections(text):
        header = " > ".join(section.path)
        prefix = f"{header}\n\n" if header else ""
        budget = max(MIN_BODY_CHARS, chunk_size - len(prefix))
        units = [u for block in section.blocks for u in _split_oversized(block, budget)]
        for body in _pack(units, budget, overlap):
            out.append((header, f"{prefix}{body}"))
    return out


def chunk_segments_structured(
    segments: list[dict[str, object]],
    *,
    chunk_size: int,
    overlap: int,
) -> list[ChunkCandidate]:
    out: list[ChunkCandidate] = []
    for segment in segments:
        text = str(segment.get("text", "")).strip()
        if not text:
            continue
        segment_meta = dict(segment.get("metadata", {}))
        for piece_index, (section, content) in enumerate(chunk_structured(text, chunk_size=chunk_size, overlap=overlap)):
            meta = {**segment_meta, "segment_chunk_index": piece_index}
            if section:
                meta["section"] = section
            out.append(ChunkCandidate(content=content, metadata=meta))
    return out


def build_chunks(
    segments: list[dict[str, object]],
    *,
    strategy: str,
    chunk_size: int,
    overlap: int,
) -> list[ChunkCandidate]:
    if strategy == "fixed":
        return chunk_segments(segments, chunk_size=chunk_size, overlap=overlap)
    return chunk_segments_structured(segments, chunk_size=chunk_size, overlap=overlap)
