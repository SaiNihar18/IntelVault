import json
import math

import pytest

from eval import metrics
from eval.dataset import GoldenQuestion, is_relevant, load_corpus, load_golden, normalize
from eval.report import build_report


def test_hit_at_k():
    assert metrics.hit_at_k([False, False, True], 2) == 0.0
    assert metrics.hit_at_k([False, False, True], 3) == 1.0
    assert metrics.hit_at_k([], 5) == 0.0


def test_reciprocal_rank():
    assert metrics.reciprocal_rank([False, True, True]) == 0.5
    assert metrics.reciprocal_rank([False] * 3) == 0.0
    assert metrics.reciprocal_rank([False] * 10 + [True], k=10) == 0.0


def test_ndcg_matches_hand_computation():
    # Relevant at ranks 1 and 3; two relevant chunks exist in the index.
    expected = (1 + 1 / math.log2(4)) / (1 + 1 / math.log2(3))
    assert metrics.ndcg_at_k([True, False, True], 10, total_relevant=2) == pytest.approx(expected)
    assert metrics.ndcg_at_k([True], 10, total_relevant=1) == 1.0
    assert metrics.ndcg_at_k([False, False], 10, total_relevant=0) == 0.0


def test_auroc_and_threshold():
    assert metrics.auroc([0.9, 0.8], [0.1, 0.2]) == 1.0
    assert metrics.auroc([0.1], [0.9]) == 0.0
    assert metrics.auroc([0.5], [0.5]) == 0.5
    assert metrics.auroc([], [0.1]) is None

    # At 0.6: all positives kept, 2 of 3 negatives rejected -> (1 + 2/3) / 2. The first
    # (lowest) threshold reaching the best score wins.
    threshold, balanced = metrics.best_threshold([0.6, 0.7, 0.8], [0.1, 0.2, 0.65])
    assert threshold == 0.6
    assert balanced == pytest.approx(5 / 6)


def test_golden_set_is_valid():
    corpus = load_corpus()
    questions = load_golden(corpus=corpus)
    assert len(questions) >= 75
    assert sum(not q.in_scope for q in questions) >= 10
    assert {q.document for q in questions if q.in_scope} == set(corpus)


def test_golden_rejects_evidence_missing_from_document(tmp_path):
    path = tmp_path / "golden.jsonl"
    path.write_text(
        json.dumps({"id": "x", "question": "q", "document": "a.md", "evidence": ["not there"]}) + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="not found"):
        load_golden(path, corpus={"a.md": "some other text"})


def test_relevance_requires_document_and_evidence():
    q = GoldenQuestion(id="x", question="q", category="lookup", document="a.md", evidence=("12 kg",))
    assert is_relevant(q, "a.md", "Rated payload |  12 KG\n| next")
    assert not is_relevant(q, "b.md", "Rated payload | 12 kg")
    assert not is_relevant(q, "a.md", "Rated payload | 5 kg")
    assert normalize("  A\n\tB  ") == "a b"


def test_report_renders_from_results():
    question_rows = [
        {"id": "a", "category": "lookup", "in_scope": True, "question": "q", "top1_score": 0.8,
         "top1_document": "a.md", "hit@5": 1.0},
        {"id": "b", "category": "paraphrase", "in_scope": True, "question": "missed one", "top1_score": 0.4,
         "top1_document": "b.md", "hit@5": 0.0},
        {"id": "c", "category": "out_of_scope", "in_scope": False, "question": "q", "top1_score": 0.2,
         "top1_document": None},
    ]
    summary = {
        "in_scope_questions": 2, "out_of_scope_questions": 1,
        "hit@1": 0.5, "hit@3": 0.5, "hit@5": 0.5, "hit@10": 1.0, "mrr@10": 0.5, "ndcg@10": 0.6,
        "latency_p50_ms": 3.0, "latency_p95_ms": 5.0, "scope_auroc": 1.0,
        "scope_best_threshold": 0.4, "scope_balanced_accuracy": 1.0,
        "hit@5_by_category": {"lookup": 1.0, "paraphrase": 0.0},
    }
    result = {
        "config": "baseline", "description": "desc", "chunks": 30, "corpus_documents": 8,
        "embedding_model": "m", "generated_at": "2026-01-01T00:00:00+00:00",
        "summary": summary, "questions": question_rows,
    }
    report = build_report([result])
    assert "| `baseline` | desc | 30 | 50.0% |" in report
    assert "missed one" in report
