from app.services.chunking_service import chunk_segments, chunk_text


def test_chunks_cover_text_with_overlap():
    text = "".join(str(i % 10) for i in range(2500))
    chunks = chunk_text(text, chunk_size=1000, overlap=200)
    assert [len(c) for c in chunks] == [1000, 1000, 900, 100]
    assert chunks[0][-200:] == chunks[1][:200]


def test_overlap_larger_than_chunk_is_clamped():
    chunks = chunk_text("x" * 500, chunk_size=200, overlap=400)
    assert chunks  # would loop forever / produce nothing without the clamp
    assert all(len(c) <= 200 for c in chunks)


def test_blank_text_produces_no_chunks():
    assert chunk_text("   \n  ", chunk_size=200, overlap=20) == []


def test_segment_metadata_is_kept():
    out = chunk_segments(
        [{"text": "a" * 300, "metadata": {"page_number": 4}}, {"text": "", "metadata": {}}],
        chunk_size=200,
        overlap=0,
    )
    assert [c.metadata for c in out] == [
        {"page_number": 4, "segment_chunk_index": 0},
        {"page_number": 4, "segment_chunk_index": 1},
    ]
