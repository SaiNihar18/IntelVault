"""LLM-as-judge for answer quality.

The judge sees the question, the reference answer (if any), the retrieved
context and the system's answer, and returns a small JSON verdict. Verdicts
are cached, and the judge runs at temperature 0 so repeated runs agree.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass

from app.core.config import settings
from app.core.http import UpstreamError, request_json
from eval.cache import CallStats, DiskCache, Throttle, digest

JUDGE_PROMPT = """You are grading an answer produced by a retrieval-augmented assistant for a company's internal documents.

Question:
{question}

Reference answer (written by a human; empty for questions the documents cannot answer):
{reference}

Retrieved context the assistant was given:
{context}

Assistant's answer:
{answer}

Judge the assistant's answer and reply with ONLY a JSON object with these keys:
- "correctness": "correct" if it states the key facts of the reference answer, "partial" if it is incomplete but not wrong, "incorrect" if it is wrong or misses the point. Use "n/a" when the reference answer is empty.
- "faithful": true if every factual claim in the answer is supported by the retrieved context (true for a pure refusal), else false.
- "refused": true if the answer declines because the information is not in the documents, else false.
- "reason": one short sentence explaining the verdict."""


@dataclass
class Verdict:
    correctness: str
    faithful: bool
    refused: bool
    reason: str


def _extract_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"judge returned no JSON: {text[:200]!r}")
    return json.loads(match.group(0))


class Judge:
    def __init__(self, cache: DiskCache, stats: CallStats, throttle: Throttle, model: str) -> None:
        self.cache = cache
        self.stats = stats
        self.throttle = throttle
        self.model = model

    async def grade(self, question: str, reference: str | None, context: list[str], answer: str) -> Verdict:
        prompt = JUDGE_PROMPT.format(
            question=question,
            reference=reference or "",
            context="\n\n---\n\n".join(context) if context else "(no context retrieved)",
            answer=answer,
        )
        key = digest(self.model, prompt)
        cached = self.cache.get("judge", key)
        if cached is not None:
            self.stats.hits += 1
            return Verdict(**cached)

        self.stats.misses += 1
        await self.throttle.wait()
        raw = await self._call(prompt)
        data = _extract_json(raw)
        verdict = Verdict(
            correctness=str(data.get("correctness", "incorrect")).lower(),
            faithful=bool(data.get("faithful", False)),
            refused=bool(data.get("refused", False)),
            reason=str(data.get("reason", ""))[:300],
        )
        self.cache.set("judge", key, asdict(verdict))
        return verdict

    async def _call(self, prompt: str) -> str:
        base = {
            "model": self.model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0,
        }
        url = f"{settings.GROQ_API_BASE_URL.rstrip('/')}/chat/completions"
        headers = {"Authorization": f"Bearer {settings.GROQ_API_KEY}"}
        try:
            body = await request_json(
                "POST", url, service="groq-judge", headers=headers, timeout=60,
                json={**base, "response_format": {"type": "json_object"}}, max_retries=4, base_delay=5,
            )
        except UpstreamError as exc:
            if exc.status_code != 400:
                raise
            # Some models reject JSON mode; fall back to a plain completion.
            body = await request_json(
                "POST", url, service="groq-judge", headers=headers, timeout=60,
                json=base, max_retries=4, base_delay=5,
            )
        return body["choices"][0]["message"]["content"] or ""


class OfflineJudge:
    """Network-free stand-in used with --offline: exercises the pipeline, grades nothing."""

    REFUSAL_MARKERS = ("not available within the current workspace documents", "could not find")

    async def grade(self, question: str, reference: str | None, context: list[str], answer: str) -> Verdict:
        refused = any(marker in answer.lower() for marker in self.REFUSAL_MARKERS)
        return Verdict(correctness="n/a", faithful=True, refused=refused, reason="offline run: not judged")
