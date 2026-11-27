"""Load and validate the golden question set and the evaluation corpus."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent
CORPUS_DIR = EVAL_DIR / "corpus"
GOLDEN_PATH = EVAL_DIR / "golden.jsonl"

_WS = re.compile(r"\s+")


def normalize(text: str) -> str:
    """Lowercase and collapse whitespace so evidence matching survives chunk boundaries' reflow."""
    return _WS.sub(" ", text).strip().lower()


@dataclass(frozen=True, slots=True)
class GoldenQuestion:
    id: str
    question: str
    category: str
    type: str = "in_scope"  # or "out_of_scope"
    document: str | None = None
    evidence: tuple[str, ...] = field(default_factory=tuple)
    answer: str | None = None

    @property
    def in_scope(self) -> bool:
        return self.type == "in_scope"


def load_corpus(corpus_dir: Path = CORPUS_DIR) -> dict[str, str]:
    files = sorted(p for p in corpus_dir.iterdir() if p.suffix in {".md", ".txt"})
    if not files:
        raise ValueError(f"No corpus documents found in {corpus_dir}")
    return {p.name: p.read_text(encoding="utf-8") for p in files}


def load_golden(path: Path = GOLDEN_PATH, corpus: dict[str, str] | None = None) -> list[GoldenQuestion]:
    """Parse the golden set and verify every evidence span exists verbatim in its document."""
    corpus = corpus if corpus is not None else load_corpus()
    normalized_corpus = {name: normalize(text) for name, text in corpus.items()}

    questions: list[GoldenQuestion] = []
    seen: set[str] = set()
    for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        raw = json.loads(line)
        q = GoldenQuestion(
            id=raw["id"],
            question=raw["question"],
            category=raw.get("category", "uncategorized"),
            type=raw.get("type", "in_scope"),
            document=raw.get("document"),
            evidence=tuple(raw.get("evidence", [])),
            answer=raw.get("answer"),
        )
        if q.id in seen:
            raise ValueError(f"line {line_no}: duplicate id {q.id}")
        seen.add(q.id)

        if q.in_scope:
            if not q.document or q.document not in corpus:
                raise ValueError(f"{q.id}: unknown document {q.document!r}")
            if not q.evidence:
                raise ValueError(f"{q.id}: in-scope questions need at least one evidence span")
            for span in q.evidence:
                if normalize(span) not in normalized_corpus[q.document]:
                    raise ValueError(f"{q.id}: evidence {span!r} not found in {q.document}")
        elif q.type != "out_of_scope":
            raise ValueError(f"{q.id}: unknown type {q.type!r}")
        questions.append(q)
    return questions


def is_relevant(question: GoldenQuestion, document_filename: str, chunk_content: str) -> bool:
    """A chunk is relevant if it comes from the expected document and contains an evidence span."""
    if not question.in_scope or document_filename != question.document:
        return False
    content = normalize(chunk_content)
    return any(normalize(span) in content for span in question.evidence)
