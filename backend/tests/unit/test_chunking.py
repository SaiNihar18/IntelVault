from uuid import uuid4

from app.services.chunking_service import build_chunks, chunk_segments, chunk_structured, chunk_text
from app.services.retrieval_service import reciprocal_rank_fusion

# --- fixed-size windows -----------------------------------------------------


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


# --- structure-aware chunking ------------------------------------------------

DOC = """# Handbook

Intro paragraph about the company.

## Leave

### Sick leave

Employees receive 12 days. A certificate is needed after 3 days.

## Travel

| Class | Rule |
|---|---|
| Economy | Up to 6 hours |
"""


def test_chunks_follow_headings_and_carry_section_path():
    chunks = chunk_structured(DOC, chunk_size=1200, overlap=200)
    sections = [section for section, _ in chunks]
    assert sections == ["Handbook", "Handbook > Leave > Sick leave", "Handbook > Travel"]
    sick = chunks[1][1]
    assert sick.startswith("Handbook > Leave > Sick leave\n\n")
    assert "12 days" in sick and "Travel" not in sick.split("\n\n", 1)[1]


def test_tables_stay_together():
    _, travel = chunk_structured(DOC, chunk_size=1200, overlap=200)[2]
    assert "| Class | Rule |\n|---|---|\n| Economy | Up to 6 hours |" in travel


def test_long_sections_split_on_sentences_with_overlap():
    sentences = [f"Sentence number {i} explains a policy detail clearly." for i in range(40)]
    text = "## Policy\n\n" + " ".join(sentences)
    chunks = chunk_structured(text, chunk_size=400, overlap=120)
    assert len(chunks) > 3
    for _, content in chunks:
        assert len(content) <= 400
        body = content.split("\n\n", 1)[1]
        assert body.rstrip().endswith(".")  # never cut mid-sentence
    # Consecutive chunks share trailing sentences for continuity.
    first_body = chunks[0][1].split("\n\n", 1)[1]
    second_body = chunks[1][1].split("\n\n", 1)[1]
    assert first_body.split("\n\n")[-1] in second_body


def test_plain_text_without_headings_still_chunks():
    chunks = chunk_structured("Para one.\n\nPara two.", chunk_size=1200, overlap=0)
    assert chunks == [("", "Para one.\n\nPara two.")]


def test_build_chunks_dispatches_and_records_section():
    segments = [{"text": DOC, "metadata": {"page_number": 1}}]
    structured = build_chunks(segments, strategy="structured", chunk_size=1200, overlap=200)
    fixed = build_chunks(segments, strategy="fixed", chunk_size=1200, overlap=200)
    assert structured[1].metadata == {"page_number": 1, "segment_chunk_index": 1, "section": "Handbook > Leave > Sick leave"}
    assert len(fixed) == 1 and "section" not in fixed[0].metadata


# --- rank fusion ---------------------------------------------------------------


def test_reciprocal_rank_fusion_rewards_agreement():
    a, b, c = uuid4(), uuid4(), uuid4()
    scores = reciprocal_rank_fusion([[a, b], [b, c]], k=60)
    # b is ranked by both lists, so it beats a (only first in one list).
    assert scores[b] == 1 / 62 + 1 / 61
    assert sorted(scores, key=lambda x: -scores[x]) == [b, a, c]
    assert reciprocal_rank_fusion([[], []]) == {}


def test_weighted_fusion_lets_one_list_count_less():
    a, b = uuid4(), uuid4()
    # a is first in the vector list, b first in the keyword list.
    equal = reciprocal_rank_fusion([[a, b], [b, a]], k=60)
    assert equal[a] == equal[b]
    weighted = reciprocal_rank_fusion([[a, b], [b, a]], k=60, weights=[1.0, 0.5])
    assert weighted[a] > weighted[b]
