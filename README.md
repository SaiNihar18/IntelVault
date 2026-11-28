<div align="center">

<img src="frontend/public/favicon.svg" width="72" height="72" alt="IntelVault logo" />

# IntelVault

Secure document workspaces with retrieval-grounded AI chat.

[Live App](https://intelvault.intelvault.workers.dev/login) &nbsp;·&nbsp; [API Health](https://intelvault.onrender.com/api/v1/health) &nbsp;·&nbsp; [API Docs](https://intelvault.onrender.com/docs)

</div>

---

Teams upload PDFs, images and text files into isolated workspaces, and a chat interface answers questions from the passages in those documents, with citations. The project has two independently deployable parts: a FastAPI backend and a TanStack Start frontend.

## Features

- **Workspaces and roles:** isolated documents, chats and members, with four roles (owner, analyst, reviewer, guest).
- **Ingestion:** PDF, PNG, JPG, WEBP, TXT, MD, CSV, JSON and log files, with OCR (Gemini Vision, then Tesseract) for scanned pages and images.
- **Grounded chat:** numbered citations to the source file and section, follow-up questions, and a refusal when the documents don't contain the answer.
- **Hybrid retrieval:** structure-aware chunking, pgvector and Postgres full-text search merged with Reciprocal Rank Fusion, optional Cohere rerank.
- **Swappable embeddings:** Gemini in the cloud, or a local CPU model for offline and on-prem use.
- **Sharing:** per-document links with an expiry time and optional use limit.
- **Quality monitoring:** latency, answer behaviour, 👍/👎 feedback and drift indicators for owners, with no chat text stored in the metrics.
- **Security:** audit log, upload validation, rate limiting and Postgres row-level security.

## Architecture

```mermaid
flowchart LR
    UI[React 19 + TanStack Start<br/>Cloudflare Workers] -->|HTTPS / JSON| API[FastAPI<br/>Render]
    API --> PG[(PostgreSQL + pgvector<br/>Supabase)]
    API --> FS[(File storage<br/>Supabase or local disk)]
    API --> GEM[Gemini<br/>embeddings + OCR]
    API --> GROQ[Groq<br/>chat completions]
    API -.optional.-> COH[Cohere<br/>rerank]
```

## Tech stack

- **Frontend:** React 19, TypeScript, TanStack Start and Query, Tailwind CSS v4, Radix UI, Vite
- **Backend:** FastAPI (Python 3.11), SQLAlchemy 2 (async), Alembic, PyMuPDF, Pytesseract, PyJWT, bcrypt
- **Data and AI:** PostgreSQL with pgvector, Gemini, Groq, Cohere (optional), fastembed (optional)
- **Tooling:** pytest, Ruff, GitHub Actions

## Access control

Every API route checks a permission, defined in [`app/core/permissions.py`](backend/app/core/permissions.py).

| Permission | Owner | Analyst | Reviewer | Guest |
|---|:---:|:---:|:---:|:---:|
| View workspace and use AI chat | ✓ | ✓ | ✓ | ✓ |
| Download documents | ✓ | ✓ | ✓ | |
| Upload, delete and share documents | ✓ | ✓ | | |
| Manage members, view audit log and quality metrics, delete workspace | ✓ | | | |

## Running it locally

**Prerequisites:** Python 3.11+, Node.js 18+, a PostgreSQL database (Supabase works well), and API keys for Gemini and Groq.

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate        # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env             # then fill in the values below
uvicorn app.main:app --reload --port 8000
```

Minimum values in `backend/.env`:

```ini
DATABASE_URL=postgresql+asyncpg://postgres:password@db.your-project.supabase.co:5432/postgres
GEMINI_API_KEY=your_gemini_api_key
GROQ_API_KEY=your_groq_api_key
LLM_PROVIDER=groq
JWT_SECRET=a-random-string-at-least-32-characters-long
CORS_ORIGINS=http://localhost:5173
```

All other settings and their defaults are in [`backend/.env.example`](backend/.env.example) and [`config.py`](backend/app/core/config.py).

Migrations run automatically on startup. The API is at `http://localhost:8000`, with docs at `/docs` when `DEBUG=true`.

### Frontend

```bash
cd frontend
npm install
echo "VITE_API_BASE_URL=http://localhost:8000/api/v1" > .env
npm run dev
```

The app is at `http://localhost:5173`.

## Testing

```bash
cd backend
pip install -r requirements-dev.txt
ruff check .
pytest -q          # unit tests only

# Full suite. This database is wiped on every run.
TEST_DATABASE_URL=postgresql+asyncpg://postgres@localhost:5432/intelvault_test pytest -q

cd ../frontend
npm run typecheck
npm run build
```

Tests never read `backend/.env` or call external APIs. GitHub Actions runs them on every push and pull request.

## Evaluation

Retrieval is measured on a synthetic 8-document corpus with 93 labelled questions (78 answerable, 15 not).

| Configuration | Hit@1 | Hit@5 | MRR@10 |
|---|---|---|---|
| **Production** (hybrid search + rerank) | **97.4–98.7%** | **98.7–100%** | **0.981–0.994** |
| Without rerank | 92.3–93.6% | 98.7% | 0.953–0.959 |
| Fixed-size chunks, without rerank | 71.8% | 98.7% | 0.840 |

Ranges cover two runs. In a 30-question answer test without rerank, an LLM judge scored 93.3% correctness and 100% faithfulness, and all unanswerable questions were declined. The corpus is small and the judge is the same model as the generator, so treat these as comparative numbers.

More detail: [method](backend/eval/README.md) · [full results](backend/eval/RESULTS.md) · [vector search benchmark](backend/eval/BENCHMARK.md)

## Deploying

**Backend on Render**

1. Create a Web Service with root directory `backend`.
2. Build command: `pip install -r requirements.txt`
3. Start command: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
4. Set `DATABASE_URL` to Supabase's **pooler** string (port `6543`). Render can't reach the direct IPv6 connection on `5432`.
5. Add `GEMINI_API_KEY`, `GROQ_API_KEY`, `LLM_PROVIDER=groq`, `JWT_SECRET`, `CORS_ORIGINS`, `PYTHON_VERSION=3.11.0`, `PYTHONUNBUFFERED=1`.

Render's free tier sleeps when idle, so the first request can take 30 to 60 seconds.

**Frontend on Cloudflare Workers**

1. In Workers & Pages, connect the repo with root directory `frontend`.
2. Build command: `npm run build`, output directory `dist/client`, worker entry `src/server.ts`.
3. Set `VITE_API_BASE_URL` to the backend URL plus `/api/v1`.

**Upgrading a pre-pgvector deployment:** migrations run on startup, but existing documents need their vectors rebuilt once:

```bash
cd backend
python -m scripts.reindex_documents --dry-run   # preview
python -m scripts.reindex_documents
```

## License

MIT
