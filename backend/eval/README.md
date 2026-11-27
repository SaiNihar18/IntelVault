# Evaluation harness

Measures how well IntelVault finds the right passages and answers questions. Every change to
retrieval (chunking, embeddings, ranking, prompts) should be compared against these numbers
before it ships. Latest results: [RESULTS.md](RESULTS.md).

## What it measures

| Area | Metrics |
|---|---|
| Retrieval | Hit@1/3/5/10, MRR@10, nDCG@10, overall and per question type |
| Out-of-scope detection | AUROC of the top retrieval score (answerable vs unanswerable), best threshold |
| Latency | p50 / p95 of a retrieval call (database fetch + scoring) |
| Answers (optional) | LLM-as-judge correctness, faithfulness to retrieved context, false refusals, correct refusals |

## How it works

1. **Corpus** (`corpus/`): 8 synthetic documents for a fictional company (HR handbook, security policy,
   financial report, product specs, a vendor contract, IT runbook, travel policy). Several facts are
   deliberately near-duplicated across documents (for example 99.5% vs 99.9% uptime, or 60 / 90 / 120
   day notice periods) so retrieval has to pick the right one.
2. **Golden set** (`golden.jsonl`): 78 answerable questions, each tagged with its source document and a
   short evidence span, plus 15 questions the documents cannot answer. The loader verifies every
   evidence span exists verbatim in its document, so a typo cannot silently skew results.
3. **Relevance**: a retrieved chunk is relevant if it comes from the expected document and contains the
   evidence span. This works for any chunking strategy, so configurations can be compared fairly.
4. **Real pipeline**: each configuration uploads the corpus through the actual upload → parse → chunk →
   embed → store path into a scratch Postgres database, then calls the production
   `retrieve_relevant_chunks` and `ask_question` functions. Nothing is re-implemented for the eval.
5. **Ablation** (`configs.py`): `baseline` mirrors production; every other configuration changes exactly
   one setting.
   `results/phase2/` keeps the results from before the pgvector / hybrid-search work, and RESULTS.md
   compares against them.
6. **Caching** (`.cache/`, git-ignored): embeddings, reranks, answers and judge verdicts are cached in
   SQLite, keyed by model and input. Only the first run uses API quota; reruns are free and fast.

## Running it

Needs a **disposable** Postgres database with pgvector, such as a separate free Supabase project. It is
wiped on every run, so the runner refuses to use the production `DATABASE_URL`. It reads
`EVAL_DATABASE_URL`, or `DEV_DATABASE_URL` from `backend/.env`.

```bash
cd backend
pip install -r requirements-dev.txt
export EVAL_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/intelvault_eval

# Retrieval metrics for every configuration (keys read from backend/.env)
python -m eval.run --configs all

# Also generate and judge answers for 20 answerable + all out-of-scope questions
python -m eval.run --configs baseline --answers 20

# No API keys or network: checks the harness itself; the numbers are meaningless
python -m eval.run --offline --configs baseline --output-dir /tmp/eval

# Rebuild RESULTS.md from eval/results/*.json
python -m eval.report
```

Only the API keys and model names are read from `backend/.env`. The database URL and storage settings are
always overridden, so the eval cannot touch production data.

## Limitations

- The corpus is small (about 30 chunks), so absolute scores are higher than on a real document set.
  The numbers are most useful for comparing configurations against each other.
- The LLM judge is the same model as the answer generator, which can be lenient. Spot-check the
  `judge_reason` field in the results files.
- Latency is measured with cached API calls, so it reflects database and scoring time, not
  network time to the embedding or rerank provider.
