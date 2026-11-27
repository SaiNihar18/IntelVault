<div align="center">

<img src="frontend/public/favicon.svg" width="72" height="72" alt="IntelVault logo" />

# IntelVault

Secure document workspaces with retrieval-grounded AI chat.

[Live App](https://intelvault.intelvault.workers.dev/login) &nbsp;·&nbsp; [API Health](https://intelvault.onrender.com/api/v1/health) &nbsp;·&nbsp; [API Docs](https://intelvault.onrender.com/docs)

</div>

---

## What this is

IntelVault is a workspace-based document platform. Teams upload PDFs, images, and text files into isolated workspaces, the backend chunks and embeds them, and a chat interface answers questions by retrieving the actual passages that support the answer, not by guessing from a model's training data. Every workspace has role-based membership, every document can be shared through an expiring token link, and every meaningful action (uploads, invites, deletions, shares) lands in an audit log tied to the workspace.

It's built as two independently deployable pieces: a FastAPI backend that owns auth, storage, retrieval and chat, and a TanStack Start frontend that renders the UI and talks to it over a REST API.

## Table of contents

- [Features](#features)
- [Architecture](#architecture)
- [Request flow: asking a question](#request-flow-asking-a-question)
- [Tech stack](#tech-stack)
- [Access control](#access-control)
- [API surface](#api-surface)
- [Project layout](#project-layout)
- [Running it locally](#running-it-locally)
- [Testing](#testing)
- [Evaluation](#evaluation)
- [Configuration reference](#configuration-reference)
- [Deploying](#deploying)
- [License](#license)

---

## Features

| Area | What it does |
|---|---|
| Workspaces | Isolated containers for documents, chats, members and audit history. Users can belong to several. |
| Document ingestion | PDF, PNG, JPG, WEBP, TXT, MD, CSV, JSON and log files are parsed, chunked and embedded automatically after upload. |
| OCR fallback | Pages with little or no extractable text run through Gemini Vision first, then Tesseract, so scanned pages and screenshots still get indexed. |
| RAG chat | Answers come from retrieved passages, with numbered inline citations (`[1]`, `[2]`) linked to the source file and section. Greetings and general questions are answered without citations. |
| Answerability | Two stages: questions with no similar passage at all get no context, so the model cannot improvise from unrelated text; borderline ones are judged by the model, which must decline rather than guess. |
| Quality monitoring | Every question records latency per stage, best similarity, whether it was declined or gated, model names and errors, plus 👍/👎 feedback. Owners get an **AI Quality** tab with trends and drift indicators, built from aggregates only (no chat text). |
| Conversation memory | Recent turns are sent to the model, and follow-ups such as "what about its payload?" are rewritten into standalone questions before retrieval. |
| Hybrid retrieval | pgvector similarity search (HNSW index) and Postgres full-text search, merged with Reciprocal Rank Fusion, then an optional Cohere rerank of the top candidates. |
| Structure-aware chunking | Documents are split on headings, paragraphs, tables and sentences, and every chunk carries its section path (e.g. `Handbook > Leave > Sick leave`), shown on chat citations. |
| Swappable embeddings | Gemini in the cloud, or a local CPU model (`bge-base-en-v1.5`) for on-prem and offline deployments. Each vector records the model that made it, so models are never mixed. |
| Document versioning | Retrying or re-indexing a document creates a new version; retrieval always reads from the latest ready version. |
| Share links | Per-document, token-based links with an expiry time and an optional max-use count. No account needed to open one. |
| Role-based access | Four roles per workspace (owner, analyst, reviewer, guest), each mapped to a fixed permission set enforced on every endpoint. |
| Audit log | Uploads, deletions, re-processing, shares, invites, role changes and chat queries are recorded per workspace with the actor and timestamp. |
| Upload validation | Extension allowlist, size cap, and a magic-byte check so a renamed binary is rejected before it is stored. Duplicate files in a workspace are detected by checksum. |
| Resilience | All AI provider calls are async with exponential backoff. A provider outage returns a clear 503 instead of a fake answer, and a failed document can be retried from the UI. |
| Rate limiting | Per-IP limits on auth and public share links, per-user limits on chat and uploads. |
| Row-level security | RLS is enabled with no policies, which blocks Supabase's auto-generated public Data API from reading any table. The backend connects as the table owner, so API authorization comes from the RBAC checks on every route. |

## Architecture

```mermaid
flowchart LR
    subgraph Client
        UI[React 19 + TanStack Start]
    end

    subgraph Edge
        CF[Cloudflare Workers]
    end

    subgraph API["FastAPI backend (Render)"]
        AUTH[Auth<br/>JWT + refresh tokens]
        WS[Workspaces & RBAC]
        DOC[Document service]
        PROC[Background processing<br/>parse -> chunk -> embed]
        RET[Retrieval<br/>pgvector + full-text<br/>RRF + rerank]
        CHAT[Chat service]
    end

    subgraph Data
        PG[(PostgreSQL<br/>Supabase)]
        FS[(File storage<br/>Supabase Storage or local disk)]
    end

    subgraph External
        GEM[Gemini<br/>embeddings + vision OCR]
        GROQ[Groq LLaMA<br/>chat completions]
        COH[Cohere<br/>rerank, optional]
    end

    UI -->|HTTPS / JSON| CF --> AUTH
    AUTH --> WS --> DOC
    DOC --> FS
    DOC -.uploads trigger.-> PROC
    PROC --> GEM
    PROC --> PG
    CHAT --> RET --> PG
    RET --> GEM
    RET --> COH
    CHAT --> GROQ
    CHAT --> PG
```

## Request flow: asking a question

```mermaid
sequenceDiagram
    participant U as User
    participant F as Frontend
    participant B as FastAPI
    participant R as Retrieval
    participant D as Postgres
    participant L as Groq LLM

    U->>F: Type a question
    F->>B: POST /workspaces/{id}/chat/messages
    B->>B: Check membership + permission
    B->>D: Save user message
    alt Greeting or small talk
        B->>L: Ask directly, no context
    else Needs document context
        B->>R: retrieve_relevant_chunks(question)
        R->>D: HNSW vector search (top 30)
        R->>D: Full-text search (top 30)
        R->>R: Reciprocal Rank Fusion
        opt Cohere key configured
            R->>R: Rerank top candidates
        end
        R-->>B: Ranked chunks with scores
        B->>L: Ask with chunk context attached
    end
    L-->>B: Answer text
    B->>D: Save assistant message + sources
    B->>D: Log chat.question_asked audit event
    B-->>F: Answer + cited sources
    F-->>U: Render answer with source chips
```

## Tech stack

**Frontend**

| Technology | Role |
|---|---|
| React 19 + TypeScript | UI layer |
| TanStack Start | SSR framework and file-based routing |
| TanStack Query | Server state, caching, mutations |
| Tailwind CSS v4 + Radix UI | Styling and accessible primitives |
| react-markdown + remark-gfm | Rendering chat responses |
| Vite | Dev server and bundler |
| Cloudflare Workers | Edge hosting |

**Backend**

| Technology | Role |
|---|---|
| FastAPI (Python 3.11) | REST API framework |
| SQLAlchemy 2.x (async) + asyncpg | ORM and Postgres driver |
| Alembic | Schema migrations, run automatically on startup |
| PostgreSQL (Supabase) | Primary datastore, with row-level security enabled |
| pgvector + Postgres full-text search | Vector similarity (HNSW index) and keyword search inside the database |
| PyMuPDF + Pillow + Pytesseract | PDF parsing and local OCR |
| Gemini | 768-dim text embeddings and vision-based OCR for scanned pages |
| fastembed (optional) | Local CPU embeddings for on-prem deployments |
| Groq (LLaMA / GPT-OSS) | Chat completions |
| Cohere | Optional reranking of retrieved chunks |
| PyJWT + bcrypt | Access/refresh token auth, password hashing |
| httpx | Async client for every AI provider call, with shared retry and backoff |
| pytest + Ruff + GitHub Actions | Unit and API tests against real Postgres, linting, CI |
| Render | Backend hosting |

## Access control

Every workspace member has exactly one role, and every API route checks a specific permission rather than checking the role directly. This keeps the permission list in one place ([`app/core/permissions.py`](backend/app/core/permissions.py)) instead of scattered across route handlers.

| Permission | Owner | Analyst | Reviewer | Guest |
|---|:---:|:---:|:---:|:---:|
| View workspace | ✓ | ✓ | ✓ | ✓ |
| Ask the AI chat | ✓ | ✓ | ✓ | ✓ |
| Upload / delete documents | ✓ | ✓ | | |
| Download documents | ✓ | ✓ | ✓ | |
| Create share links | ✓ | ✓ | | |
| Invite / change member roles | ✓ | | | |
| View audit log | ✓ | | | |
| View AI quality metrics | ✓ | | | |
| Delete workspace | ✓ | | | |

## API surface

All routes are mounted under `/api/v1`. Full interactive docs are available at `/docs` when `DEBUG=true`.

| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/register` | Create an account, receive a token pair |
| POST | `/auth/login` | Sign in |
| POST | `/auth/refresh` | Rotate a refresh token for a new access token |
| POST | `/auth/logout` | Revoke a refresh token |
| GET | `/auth/me` | Current user profile |
| POST | `/workspaces` | Create a workspace |
| GET | `/workspaces` | List workspaces the user belongs to |
| GET | `/workspaces/{id}` | Workspace detail with members |
| POST | `/workspaces/{id}/members` | Invite a member by email |
| PATCH | `/workspaces/{id}/members/{userId}/role` | Change a member's role |
| DELETE | `/workspaces/{id}` | Delete a workspace |
| POST | `/workspaces/{id}/documents` | Upload a document, kicks off async processing |
| POST | `/workspaces/{id}/documents/{docId}/reprocess` | Retry a failed document or re-index a ready one |
| GET | `/workspaces/{id}/documents` | List documents in a workspace |
| GET | `/workspaces/{id}/documents/{docId}/download` | Download the original file |
| DELETE | `/workspaces/{id}/documents/{docId}` | Delete a document |
| POST | `/workspaces/{id}/chat/messages` | Ask a question, get a grounded answer with sources |
| GET | `/workspaces/{id}/chat/sessions` | List chat sessions |
| GET | `/workspaces/{id}/chat/sessions/{id}/messages` | Message history for a session |
| POST | `/workspaces/{id}/documents/{docId}/shares` | Create an expiring share link |
| GET | `/shares/{token}` | Resolve a share link, no auth required |
| GET | `/workspaces/{id}/audit` | Workspace audit log |
| GET | `/workspaces/{id}/quality?days=30` | Usage, latency, answer behaviour, feedback and drift (owners) |
| POST | `/workspaces/{id}/chat/messages/{messageId}/feedback` | Rate one of your answers: 1, -1, or 0 to clear |
| GET | `/health` | Liveness probe |
| GET | `/health/ready` | Readiness probe, checks the database |

## Project layout

```
IntelVault/
├── backend/
│   ├── app/
│   │   ├── api/v1/endpoints/     # Route handlers, one file per resource
│   │   ├── core/                 # Config, RBAC, permissions, security, errors
│   │   ├── models/                # SQLAlchemy ORM models
│   │   ├── schemas/                # Pydantic request/response models
│   │   ├── services/              # Business logic: parsing, chunking, retrieval, chat
│   │   └── main.py                # App factory, middleware, startup migrations
│   ├── alembic/                   # Migration scripts
│   ├── scripts/                   # Maintenance scripts (re-embedding)
│   ├── tests/                     # pytest: unit tests + API tests against Postgres
│   └── requirements.txt
└── frontend/
    ├── src/
    │   ├── routes/                 # File-based TanStack Router routes
    │   ├── components/tabs/       # Workspace tab views: Documents, Chat, Members, Shares, Audit
    │   ├── components/ui/          # Radix-based UI primitives
    │   ├── hooks/api.ts             # TanStack Query hooks for every endpoint
    │   └── lib/                    # Auth context, API client
    └── package.json
```

## Running it locally

**Prerequisites:** Python 3.11+, Node.js 18+, a PostgreSQL database (Supabase works well), and API keys for Gemini and Groq.

### Backend

```bash
cd backend
python -m venv .venv

# Windows
.\.venv\Scripts\Activate.ps1
# macOS/Linux
source .venv/bin/activate

pip install -r requirements.txt
cp .env.example .env   # then fill in the values below
uvicorn app.main:app --reload --port 8000
```

The backend applies Alembic migrations automatically on startup. API runs at `http://localhost:8000`, docs at `http://localhost:8000/docs`.

Minimum required values in `backend/.env`:

```ini
DATABASE_URL=postgresql+asyncpg://postgres:password@db.your-project.supabase.co:5432/postgres
GEMINI_API_KEY=your_gemini_api_key
GROQ_API_KEY=your_groq_api_key
LLM_PROVIDER=groq
JWT_SECRET=a-random-string-at-least-32-characters-long
CORS_ORIGINS=http://localhost:5173
```

### Frontend

```bash
cd frontend
npm install
echo "VITE_API_BASE_URL=http://localhost:8000/api/v1" > .env
npm run dev
```

Frontend runs at `http://localhost:5173`.

## Testing

Backend tests live in `backend/tests`. Unit tests need nothing external. API tests run the real Alembic migrations against a **disposable** Postgres database, which they wipe on every run, so never point them at a database you care about.

```bash
cd backend
pip install -r requirements-dev.txt

ruff check .
pytest -q                     # unit tests only; API tests are skipped

# Full suite, against a throwaway database
TEST_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/intelvault_test pytest -q
```

Tests never read `backend/.env` and mock every HTTP call, so they cost nothing and never touch Supabase or a model API.

Frontend checks:

```bash
cd frontend
npm run typecheck
npm run build
```

GitHub Actions runs all of the above on every push and pull request (`.github/workflows/ci.yml`).

## Evaluation

Retrieval quality is measured, not assumed. [`backend/eval`](backend/eval/README.md) runs the real
upload → chunk → embed → retrieve pipeline over a synthetic 8-document corpus and 93 labelled questions
(78 answerable, 15 the documents cannot answer), then compares configurations that each change one setting.
Full results: [RESULTS.md](backend/eval/RESULTS.md).

| Configuration | Hit@1 | Hit@5 | MRR@10 | Out-of-scope AUROC |
|---|---|---|---|---|
| **Production now**: structured chunks, pgvector + full-text (RRF), Cohere rerank | **97.4–98.7%** | **98.7–100%** | **0.981–0.994** | **0.911–0.949** |
| Same, without rerank | 92.3–93.6% | 98.7% | 0.953–0.959 | 0.918–0.921 |
| Vector search only | 93.6% | 100% | 0.968 | 0.922 |
| Full-text search only | 79.5% | 94.9% | 0.853 | n/a |
| Fixed 1200-char chunks instead of structured | 71.8% | 98.7% | 0.840 | 0.724 |
| *Before Phase 3*: 128-dim vectors in Python, token overlap, fixed chunks, rerank | 92.3% | 98.7% | 0.955 | 0.887 |

Hit@k: the answer-bearing passage is in the top k. MRR: average of 1 / rank of that passage.
Out-of-scope AUROC: how well the best similarity score separates answerable questions from ones the
documents cannot answer (0.5 = no signal, 1.0 = perfect).

What the numbers show:

- **Structure-aware chunking is the biggest single win.** Splitting on headings and sentences, and
  prefixing each chunk with its section path, beats fixed windows by 21.8 points of Hit@1 on the same
  retrieval setup.
- **Full-text search needs a lower weight.** It is weak on paraphrased questions ("I'm about to become a
  mother" vs. "parental leave"), so equal-weight fusion scored 89.7%. Halving its weight in the fusion
  gives 93.6% while keeping its wins on exact names and numbers. That weight was chosen on this question
  set, so treat it as tuned, not independently validated.
- **Reranking still adds 4–5 points** on top; the production setup misses 1–2 of 78 questions.
- **Ranges come from two runs.** Equal-scoring chunks were originally tie-broken by their random IDs,
  so re-uploading the same documents could flip one question. Ties are now broken by filename and
  chunk position, which makes rankings repeatable.
- **Out-of-scope detection is reliable without the reranker.** The best cosine similarity alone reaches
  AUROC 0.92, so the system can still decline unanswerable questions when Cohere is rate-limited.

### Answer quality

End-to-end answers (retrieval, gating and generation with Groq `gpt-oss-120b`) were graded by an LLM judge on
15 answerable and 15 unanswerable questions, using the setup without rerank:

| Metric | Result |
|---|---|
| Correctness (correct = 1, partial = 0.5) | 93.3% (13 correct, 2 partial, 0 wrong) |
| Faithfulness: every claim supported by the cited passages | 100% |
| Answerable questions wrongly declined | 0% |
| Unanswerable questions correctly declined | 100% |

The two partial answers were right but left out a detail from the reference answer. The judge is the same model
as the generator, which can be lenient, so these numbers are best used to compare changes over time.

### Scaling: vector search

[`scripts/benchmark_vector_search.py`](backend/scripts/benchmark_vector_search.py) compares the old design
(load every vector into Python and loop) with search inside Postgres. Full table: [BENCHMARK.md](backend/eval/BENCHMARK.md).

| Chunks | Old: Python loop | Old: data moved per question | pgvector exact scan |
|---|---|---|---|
| 1,000 | 242 ms | 3 MB | 4 ms |
| 10,000 | 1,795 ms | 31 MB | 45 ms |
| 25,000 | 2,070 ms | 77 MB | 116 ms |

Moving search into the database is about 18x faster at 25k chunks and stops shipping every vector to the
app on every question. The HNSW index did **not** help at this scale on the free-tier database: on random
vectors (its worst case) its recall was low and, with little memory available, it was slower than an exact
scan. Exact search is fast enough for workspaces of this size; validating HNSW on real embeddings at larger
scale is the open item.

## Monitoring and drift

Each question writes one `chat_metrics` row: per-stage latency (follow-up rewrite, retrieval, generation),
the best cosine similarity between the question and the retrieved passages, whether passages were gated
out, whether the answer was declined, citation counts, model names, errors, and the user's 👍/👎.
No question or answer text is stored there, so owners can monitor quality without reading members'
private chats.

The **AI Quality** tab compares the last 7 days with the rest of the selected window:

| Indicator | Measure | Bands |
|---|---|---|
| Question drift | Population Stability Index (and KS statistic) of best-match similarity | PSI < 0.1 stable, 0.1–0.25 moderate, > 0.25 significant |
| Decline-rate shift | Change in the share of "not in the documents" answers | < 10 points stable, 10–20 moderate, > 20 significant |
| Content drift | Cosine similarity between the average embedding of recent and older chunks | ≥ 0.95 stable, 0.85–0.95 moderate, < 0.85 significant |

Each indicator needs at least 20 samples in both windows before it reports a level. The content-drift
bands are heuristics; PSI's are the conventional ones from model monitoring.

## Configuration reference

Every setting below lives in [`backend/app/core/config.py`](backend/app/core/config.py) and has a matching entry in `backend/.env.example`.

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | required | Must use the `postgresql+asyncpg://` scheme |
| `JWT_SECRET` | required | 32+ characters, signs both access and refresh tokens |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access token lifetime |
| `REFRESH_TOKEN_EXPIRE_DAYS` | `7` | Refresh token lifetime |
| `LLM_PROVIDER` | `deterministic` | `deterministic` (no API calls, for offline testing) or `groq` |
| `GEMINI_API_KEY` | empty | Enables real embeddings and vision OCR. If unset, hash-based vectors are used for offline development only, and the server logs a warning. |
| `GROQ_API_KEY` | empty | Required when `LLM_PROVIDER=groq` |
| `ENABLE_OCR` | `false` | Runs OCR on PDF pages with little extractable text |
| `CHUNK_SIZE_CHARS` / `CHUNK_OVERLAP_CHARS` | `1200` / `200` | Maximum chunk size and overlap |
| `CHUNK_STRATEGY` | `structured` | `structured` (headings, paragraphs, sentences) or `fixed` (character windows) |
| `EMBEDDING_PROVIDER` | `auto` | `auto` (Gemini if a key is set), `gemini`, `local` (needs `requirements-local.txt`) or `deterministic` (offline dev) |
| `RETRIEVAL_TOP_K` | `5` | Chunks given to the LLM per question |
| `RETRIEVAL_MODE` | `hybrid` | `hybrid` (vector + full-text, fused with RRF), `vector` or `keyword` |
| `RETRIEVAL_CANDIDATES` / `RETRIEVAL_RRF_K` | `30` / `60` | Candidates per search before fusion, and the RRF damping constant |
| `RETRIEVAL_KEYWORD_WEIGHT` | `0.5` | Weight of the full-text ranking relative to vector ranking in the fusion |
| `ANSWERABILITY_MIN_SIMILARITY` | `0.60` | Below this best cosine similarity, no passages are sent to the model |
| `CHAT_HISTORY_MESSAGES` | `6` | Previous messages included as conversation context |
| `GROQ_CONDENSE_MODEL` | `llama-3.1-8b-instant` | Small model that rewrites follow-up questions for retrieval |
| `COHERE_API_KEY` | empty | Optional reranking pass over the top 20 candidates |
| `SUPABASE_URL` / `SUPABASE_SERVICE_KEY` | empty | Leave blank to store files on local disk instead |
| `MAX_UPLOAD_SIZE_MB` | `25` | Per-file upload limit |
| `RATE_LIMIT_ENABLED` | `true` | Toggles the in-memory rate limiter |
| `RATE_LIMIT_*_PER_MINUTE` | `10` / `20` / `20` / `30` | Auth, chat, upload and public-share limits |
| `TRUSTED_PROXY_HOPS` | `1` | Reverse proxies in front of the API, used to find the client IP. Use `0` locally. |
| `PROCESSING_STALE_AFTER_MINUTES` | `10` | After this, a document stuck in processing can be retried |

## Deploying

**Backend on Render**

1. New Web Service, root directory `backend`.
2. Build command: `pip install -r requirements.txt`
3. Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Set `DATABASE_URL` to Supabase's **pooler** connection string on port `6543`, not the direct connection on `5432`. Render's network doesn't support the IPv6 that Supabase's direct connection needs.

**Upgrading an existing deployment to pgvector**

The migration enables pgvector and adds the new columns automatically on startup. Existing documents keep working through full-text search, but need their vectors rebuilt once:

```bash
cd backend
python -m scripts.reindex_documents --dry-run   # see what will be reprocessed
python -m scripts.reindex_documents             # rebuild chunks and 768-dim vectors
```

The old `EMBEDDING_DIMENSION`, `RETRIEVAL_MIN_SCORE` and `RETRIEVAL_LEXICAL_WEIGHT` variables are no longer read and can be removed from `.env` and Render.
5. Add `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_PROVIDER=groq`, `JWT_SECRET`, `CORS_ORIGINS`, `PYTHON_VERSION=3.11.0`, `PYTHONUNBUFFERED=1`.

Render's free tier spins the service down after inactivity. A cold start takes 30 to 60 seconds; hit `GET /api/v1/health` to wake it up.

**Frontend on Cloudflare Workers**

1. Workers & Pages, connect the repo, root directory `frontend`.
2. Build command: `npm run build`, output directory `dist/client`, worker entry `src/server.ts`.
3. Set `VITE_API_BASE_URL` to the Render backend URL plus `/api/v1`.

**Current deployment**

| Service | URL |
|---|---|
| Frontend | https://intelvault.intelvault.workers.dev |
| Backend API | https://intelvault.onrender.com |
| Health check | https://intelvault.onrender.com/api/v1/health |

## License

MIT
