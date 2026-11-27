"""Run the retrieval (and optionally answer-quality) evaluation.

Usage, from the backend directory:

    # Uses EVAL_DATABASE_URL, or DEV_DATABASE_URL from backend/.env.
    # Real embeddings/LLM via keys in backend/.env; results cached in eval/.cache
    python -m eval.run --configs all --answers 20

    # No API keys, no network: checks the harness itself (numbers are meaningless)
    python -m eval.run --offline --configs baseline

The eval database is WIPED on every run. Never point it at real data.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import secrets
import sys
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

BACKEND_DIR = Path(__file__).resolve().parent.parent
EVAL_DIR = BACKEND_DIR / "eval"
RESULTS_DIR = EVAL_DIR / "results"
CACHE_PATH = EVAL_DIR / ".cache" / "eval_cache.sqlite"

# Only these values are read from backend/.env. Everything else (notably
# DATABASE_URL and storage credentials) is pinned so the eval cannot touch
# production data.
PASSTHROUGH_KEYS = (
    "GEMINI_API_KEY",
    "GEMINI_API_BASE_URL",
    "GEMINI_MODEL",
    "GROQ_API_KEY",
    "GROQ_API_BASE_URL",
    "GROQ_MODEL",
    "COHERE_API_KEY",
    "COHERE_RERANK_MODEL",
)
K_VALUES = (1, 3, 5, 10)
RETRIEVE_DEPTH = 10


def _read_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _normalize_db_url(url: str) -> str:
    return url.replace("postgresql://", "postgresql+asyncpg://", 1) if url.startswith("postgresql://") else url


def _check_database_url(db_url: str, production_url: str | None) -> None:
    """Refuse to wipe the production database (same host, user and database as DATABASE_URL)."""
    if not production_url:
        return
    dev, prod = urlparse(_normalize_db_url(db_url)), urlparse(_normalize_db_url(production_url))
    if (dev.hostname, dev.username, dev.path) == (prod.hostname, prod.username, prod.path):
        sys.exit("Refusing to run: EVAL_DATABASE_URL points at the production DATABASE_URL. The eval wipes it.")


def _prepare_environment(db_url: str, offline: bool) -> None:
    file_env = _read_env_file(BACKEND_DIR / ".env")
    _check_database_url(db_url, file_env.get("DATABASE_URL"))

    passthrough = {} if offline else {k: os.environ.get(k) or file_env.get(k, "") for k in PASSTHROUGH_KEYS}
    os.environ.update({k: v for k, v in passthrough.items() if v})
    os.environ.update(
        {
            "INTELVAULT_ENV_FILE": "",
            "DATABASE_URL": _normalize_db_url(db_url),
            "JWT_SECRET": secrets.token_urlsafe(48),
            "SUPABASE_URL": "",
            "SUPABASE_SERVICE_KEY": "",
            "FILE_STORAGE_ROOT": tempfile.mkdtemp(prefix="intelvault-eval-"),
            "RATE_LIMIT_ENABLED": "false",
            "ENABLE_OCR": "false",
            "LOG_LEVEL": "WARNING",
            "LLM_PROVIDER": "groq" if passthrough.get("GROQ_API_KEY") else "deterministic",
        }
    )
    if offline:
        for key in ("GEMINI_API_KEY", "GROQ_API_KEY", "COHERE_API_KEY"):
            os.environ[key] = ""


def _select_answer_subset(questions: list, n: int) -> list:
    """N in-scope questions spread evenly across the set, plus every out-of-scope question."""
    in_scope = [q for q in questions if q.in_scope]
    out_scope = [q for q in questions if not q.in_scope]
    if n <= 0:
        return []
    step = max(1, len(in_scope) // n)
    return in_scope[::step][:n] + out_scope


async def _reset_database() -> None:
    from sqlalchemy import text

    from app.db.session import engine
    from app.main import _run_migrations

    async with engine.begin() as conn:
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("CREATE SCHEMA public"))
    errors: list[BaseException] = []

    def migrate() -> None:
        try:
            _run_migrations()
        except BaseException as exc:  # surfaced below
            errors.append(exc)

    thread = threading.Thread(target=migrate)
    thread.start()
    thread.join()
    if errors:
        raise errors[0]


async def _ingest(session: Any, workspace_id: Any, user: Any, corpus: dict[str, str]) -> int:
    from sqlalchemy import func, select
    from starlette.datastructures import UploadFile

    from app.models.document import Document
    from app.models.document_chunk import DocumentChunk
    from app.services import document_processing_service, document_service

    for name, text in corpus.items():
        upload = UploadFile(file=io.BytesIO(text.encode("utf-8")), filename=name)
        doc = await document_service.upload_document(session, workspace_id, user, upload)
        await document_processing_service.process_document(doc.id)

    failed = (
        await session.execute(
            select(Document.filename, Document.error_message).where(
                Document.workspace_id == workspace_id, Document.status != "ready"
            )
        )
    ).all()
    if failed:
        raise RuntimeError(f"Ingestion failed: {failed}")
    return (
        await session.execute(
            select(func.count(DocumentChunk.id))
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(Document.workspace_id == workspace_id)
        )
    ).scalar_one()


async def _workspace_chunks(session: Any, workspace_id: Any) -> list[tuple[str, str]]:
    from sqlalchemy import select

    from app.models.document import Document
    from app.models.document_chunk import DocumentChunk

    rows = await session.execute(
        select(Document.filename, DocumentChunk.content)
        .join(Document, DocumentChunk.document_id == Document.id)
        .where(Document.workspace_id == workspace_id)
    )
    return [(r[0], r[1]) for r in rows.all()]


async def run_config(config: Any, questions: list, corpus: dict[str, str], ctx: dict[str, Any]) -> dict[str, Any]:
    from app.core.config import settings
    from app.db.session import async_session_maker
    from app.models.user import User
    from app.schemas.workspace import WorkspaceCreate
    from app.services import chat_service, retrieval_service, workspace_service
    from eval import metrics
    from eval.dataset import is_relevant

    saved = {key: getattr(settings, key) for key in [*config.overrides, "COHERE_API_KEY"]}
    for key, value in config.overrides.items():
        setattr(settings, key, value)
    if not config.rerank:
        settings.COHERE_API_KEY = ""
    rerank_active = bool(settings.COHERE_API_KEY)

    try:
        async with async_session_maker() as session:
            user = User(email=f"eval-{config.name}-{secrets.token_hex(4)}@example.com", hashed_password="!")
            session.add(user)
            await session.commit()
            workspace = await workspace_service.create_workspace(
                session, user, WorkspaceCreate(name=f"Eval {config.name}")
            )

            print(f"[{config.name}] ingesting {len(corpus)} documents...", flush=True)
            chunk_count = await _ingest(session, workspace.id, user, corpus)
            all_chunks = await _workspace_chunks(session, workspace.id)

            # Embed every question in one batch so retrieval below hits the cache.
            await ctx["embedder"]().embed_texts([q.question for q in questions])

            print(f"[{config.name}] {chunk_count} chunks; scoring {len(questions)} questions...", flush=True)
            records: list[dict[str, Any]] = []
            for q in questions:
                start = time.perf_counter()
                results = await retrieval_service.retrieve_relevant_chunks(
                    session,
                    workspace_id=workspace.id,
                    question=q.question,
                    top_k=RETRIEVE_DEPTH,
                )
                latency_ms = (time.perf_counter() - start) * 1000
                relevances = [is_relevant(q, r.document_filename, r.content) for r in results]
                total_relevant = sum(is_relevant(q, name, content) for name, content in all_chunks)
                record: dict[str, Any] = {
                    "id": q.id,
                    "category": q.category,
                    "in_scope": q.in_scope,
                    "question": q.question,
                    "top1_score": results[0].score if results else 0.0,
                    # The signal production's answerability gate uses: the best cosine
                    # similarity between the question and any retrieved passage.
                    "gate_score": max((r.vector_score or 0.0 for r in results), default=0.0),
                    "top1_document": results[0].document_filename if results else None,
                    "retrieved": len(results),
                    "latency_ms": round(latency_ms, 2),
                }
                if q.in_scope:
                    first = next((i + 1 for i, rel in enumerate(relevances) if rel), None)
                    record.update(
                        {f"hit@{k}": metrics.hit_at_k(relevances, k) for k in K_VALUES}
                        | {
                            "mrr@10": metrics.reciprocal_rank(relevances, 10),
                            "ndcg@10": metrics.ndcg_at_k(relevances, 10, total_relevant),
                            "first_relevant_rank": first,
                            "relevant_in_index": total_relevant,
                        }
                    )
                records.append(record)

            answer_subset = _select_answer_subset(questions, ctx["answers"]) if config.name in ctx["answer_configs"] else []
            if answer_subset:
                print(f"[{config.name}] generating and judging {len(answer_subset)} answers...", flush=True)
                by_id = {r["id"]: r for r in records}
                for q in answer_subset:
                    turn = await chat_service.ask_question(
                        session, workspace_id=workspace.id, user=user, question=q.question
                    )
                    verdict = await ctx["judge"].grade(
                        q.question, q.answer, ctx["chat"].last_context, turn.answer
                    )
                    by_id[q.id].update(
                        {
                            "answer": turn.answer,
                            "judge_correctness": verdict.correctness,
                            "judge_faithful": verdict.faithful,
                            "judge_refused": verdict.refused,
                            "judge_reason": verdict.reason,
                        }
                    )
    finally:
        for key, value in saved.items():
            setattr(settings, key, value)

    return {
        "config": config.name,
        "description": config.description,
        "overrides": config.overrides,
        "rerank": rerank_active,
        "offline": ctx["offline"],
        "embedding_model": ctx["embedding_model"],
        "llm_model": ctx["llm_model"] if answer_subset else None,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "database": ctx["database"],
        "corpus_documents": len(corpus),
        "chunks": chunk_count,
        "summary": summarize(records),
        "questions": records,
    }


def summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    import pandas as pd

    from app.core.config import settings
    from eval import metrics

    df = pd.DataFrame(records)
    in_scope = df[df["in_scope"]]
    out_scope = df[~df["in_scope"]]
    threshold, balanced_acc = metrics.best_threshold(in_scope["gate_score"], out_scope["gate_score"])
    summary: dict[str, Any] = {
        "in_scope_questions": int(len(in_scope)),
        "out_of_scope_questions": int(len(out_scope)),
        **{f"hit@{k}": round(float(in_scope[f"hit@{k}"].mean()), 4) for k in K_VALUES},
        "mrr@10": round(float(in_scope["mrr@10"].mean()), 4),
        "ndcg@10": round(float(in_scope["ndcg@10"].mean()), 4),
        "latency_p50_ms": round(metrics.percentile(df["latency_ms"], 50), 2),
        "latency_p95_ms": round(metrics.percentile(df["latency_ms"], 95), 2),
        "scope_auroc": metrics.auroc(in_scope["gate_score"], out_scope["gate_score"]),
        "gate_threshold": settings.ANSWERABILITY_MIN_SIMILARITY,
        "gate_answerable_passed": round(float((in_scope["gate_score"] >= settings.ANSWERABILITY_MIN_SIMILARITY).mean()), 4),
        "gate_out_of_scope_blocked": round(float((out_scope["gate_score"] < settings.ANSWERABILITY_MIN_SIMILARITY).mean()), 4),
        "scope_best_threshold": round(threshold, 4),
        "scope_balanced_accuracy": round(balanced_acc, 4),
        "hit@5_by_category": {
            str(cat): round(float(v), 4) for cat, v in in_scope.groupby("category")["hit@5"].mean().items()
        },
    }

    if "judge_correctness" in df:
        judged = df[df["judge_correctness"].notna()]
        judged_in = judged[judged["in_scope"]]
        judged_out = judged[~judged["in_scope"]]
        points = {"correct": 1.0, "partial": 0.5}
        summary["answers"] = {
            "judged_in_scope": int(len(judged_in)),
            "judged_out_of_scope": int(len(judged_out)),
            "correctness": round(float(judged_in["judge_correctness"].map(lambda c: points.get(c, 0.0)).mean()), 4),
            "faithfulness": round(float(judged_in["judge_faithful"].astype(bool).mean()), 4),
            "false_refusal_rate": round(float(judged_in["judge_refused"].astype(bool).mean()), 4),
            "correct_refusal_rate": round(float(judged_out["judge_refused"].astype(bool).mean()), 4),
            "out_of_scope_unfaithful_rate": round(float((~judged_out["judge_faithful"].astype(bool)).mean()), 4),
        }
    return summary


async def main() -> int:
    parser = argparse.ArgumentParser(description="IntelVault retrieval and answer-quality evaluation")
    parser.add_argument("--configs", default="all", help="Comma-separated config names, or 'all'")
    parser.add_argument("--answers", type=int, default=0, help="In-scope questions to answer and judge (0 = skip)")
    parser.add_argument("--answer-configs", default="baseline", help="Configs to run answer evaluation for")
    parser.add_argument("--offline", action="store_true", help="No API calls: hash embeddings, no rerank, no LLM")
    parser.add_argument("--llm-interval", type=float, default=8.0, help="Seconds between uncached LLM calls")
    parser.add_argument("--rerank-interval", type=float, default=7.0, help="Seconds between uncached rerank calls (Cohere trial: 10/min)")
    parser.add_argument("--output-dir", type=Path, default=RESULTS_DIR)
    args = parser.parse_args()

    db_url = os.environ.get("EVAL_DATABASE_URL") or _read_env_file(BACKEND_DIR / ".env").get("DEV_DATABASE_URL")
    if not db_url:
        sys.exit("Set EVAL_DATABASE_URL (or DEV_DATABASE_URL in backend/.env) to a disposable Postgres database.")
    _prepare_environment(db_url, args.offline)

    # Import the app only after the environment is pinned.
    from app.core.config import settings
    from app.db.session import engine
    from app.services import (
        chat_service,
        document_processing_service,
        embedding_service,
        llm_service,
        retrieval_service,
    )
    from eval.cache import CachingChatProvider, CachingEmbeddingProvider, CallStats, DiskCache, Throttle, digest
    from eval.configs import CONFIGS
    from eval.dataset import load_corpus, load_golden
    from eval.judge import Judge, OfflineJudge
    from eval.report import write_report

    names = list(CONFIGS) if args.configs == "all" else [n.strip() for n in args.configs.split(",")]
    unknown = [n for n in names if n not in CONFIGS]
    if unknown:
        sys.exit(f"Unknown config(s): {unknown}. Available: {list(CONFIGS)}")
    if args.answers and not args.offline and not settings.GROQ_API_KEY:
        sys.exit("--answers needs GROQ_API_KEY (in backend/.env or the environment).")

    cache = DiskCache(CACHE_PATH)
    stats = {name: CallStats() for name in ("embedding", "rerank", "answer", "judge")}

    real_get_embedder = embedding_service.get_embedding_provider

    def embedder() -> CachingEmbeddingProvider:
        return CachingEmbeddingProvider(real_get_embedder(), cache, stats["embedding"])

    document_processing_service.get_embedding_provider = embedder
    retrieval_service.get_embedding_provider = embedder

    rerank_throttle = Throttle(args.rerank_interval)
    real_rerank = retrieval_service._cohere_rerank

    async def cached_rerank(query: str, documents: list[str]) -> list[dict]:
        key = digest(settings.COHERE_RERANK_MODEL, query, documents)
        hit = cache.get("rerank", key)
        if hit is not None:
            stats["rerank"].hits += 1
            return hit
        stats["rerank"].misses += 1
        # Production silently falls back to hybrid order when rerank fails. In the
        # eval that would mix reranked and un-reranked questions in one config, so
        # wait out the rate-limit window and retry, or abort the run.
        for attempt in range(4):
            await rerank_throttle.wait()
            result = await real_rerank(query, documents)
            if result:
                cache.set("rerank", key, result)
                return result
            print(f"  rerank failed (attempt {attempt + 1}); waiting 65s for the rate-limit window", flush=True)
            await asyncio.sleep(65)
        raise RuntimeError("Cohere rerank kept failing; aborting so results are not silently mixed")

    retrieval_service._cohere_rerank = cached_rerank

    llm_throttle = Throttle(args.llm_interval)
    real_chat = llm_service.get_chat_completion_provider()
    # Cache answers under the provider actually used, so offline answers never
    # masquerade as real model output in a later run.
    llm_model = (
        settings.GROQ_MODEL
        if isinstance(real_chat, llm_service.GroqChatProvider)
        else f"{type(real_chat).__name__}"
    )
    chat = CachingChatProvider(real_chat, cache, stats["answer"], llm_throttle, llm_model)
    chat_service.get_chat_completion_provider = lambda: chat

    corpus = load_corpus()
    questions = load_golden(corpus=corpus)
    ctx = {
        "embedder": embedder,
        "chat": chat,
        "judge": OfflineJudge() if args.offline else Judge(cache, stats["judge"], llm_throttle, settings.GROQ_MODEL),
        "answers": args.answers,
        "answer_configs": {n.strip() for n in args.answer_configs.split(",")},
        "offline": args.offline,
        "embedding_model": real_get_embedder().model_name,
        "llm_model": llm_model,
        "database": "local" if urlparse(_normalize_db_url(db_url)).hostname in {"localhost", "127.0.0.1"} else "remote",
    }

    args.output_dir.mkdir(parents=True, exist_ok=True)
    try:
        await _reset_database()
        for name in names:
            result = await run_config(CONFIGS[name], questions, corpus, ctx)
            path = args.output_dir / f"{name}.json"
            path.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
            s = result["summary"]
            print(
                f"[{name}] hit@1={s['hit@1']:.3f} hit@5={s['hit@5']:.3f} mrr={s['mrr@10']:.3f} "
                f"ndcg={s['ndcg@10']:.3f} scope_auroc={s['scope_auroc']:.3f} p95={s['latency_p95_ms']}ms",
                flush=True,
            )
    finally:
        cache.close()
        await engine.dispose()

    print("API calls (cache hits / misses): " + ", ".join(f"{k} {v.hits}/{v.misses}" for k, v in stats.items()))
    if args.output_dir == RESULTS_DIR and not args.offline:
        report_path = write_report(RESULTS_DIR)
        print(f"Report written to {report_path.relative_to(BACKEND_DIR)}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
