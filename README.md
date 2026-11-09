# Enterprise Service Agent

A **local-only** Python backend + AI application engineering portfolio project: synthetic e-commerce customer service, knowledge-based policy Q&A, multi-turn after-sales ticket workflow, and reproducible database safety checks. This is a **learning / graduate recruitment demonstration**, not a production deployment or a real Taobao service.

## What is implemented?

- **Backend:** FastAPI, Pydantic, SQLAlchemy, PostgreSQL and SQLite, Alembic migrations, REST APIs.
- **Business correctness:** demo role and ownership checks, transactions, idempotent ticket creation, `open -> processing -> closed` updates and audit history.
- **AI integration:** compatible Chat Completions LLM API, Function Calling allowlist, retrieval of synthetic policies, and preparation of pending actions. **The LLM cannot directly confirm a ticket.**
- **Multi-turn workflow:** database-persisted state, optimistic concurrency, explicit HTTP confirmation, duplicate-confirmation protection.
- **RAG experiments:** BM25, optional FastEmbed Chinese Embedding, RRF fusion, optional Cross-Encoder reranking and offline case-based evaluation.
- **Engineering:** sanitized JSON request/tool logs, X-Request-ID, mock Agent contract evaluation, Pytest, GitHub CI and PostgreSQL smoke tests.
- **Local Docker:** PostgreSQL + Alembic migration + FastAPI in Compose, with local HTTP demo. Only BM25 is included in the default image.

See [architecture](docs/ARCHITECTURE.md), [Phase 11 walkthrough](PHASE11_GUIDE.md), and [resume evidence template](docs/RESUME_PROJECT.md).

## Quick start (Windows + Trae)

Prerequisites: Docker Desktop running Linux containers, Git, Python 3.11, and an ignored local `.env` containing an **alphanumeric local demo password**:

```dotenv
POSTGRES_PASSWORD=ChooseYourOwnLongAlphanumericPassword123456
# Optional for live LLM demonstration (can incur separate provider fees):
LLM_API_KEY=replace-with-your-key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
```

The provider model ID is only an example; use one your provider actually supports. Never commit `.env` or expose the API publicly.

```powershell
docker compose -f compose.demo.yaml config --quiet
docker compose -f compose.demo.yaml up -d --build
docker compose -f compose.demo.yaml ps
```

Visit `http://127.0.0.1:8000/docs` or `http://127.0.0.1:8000/health`. If port 8000 is already occupied, set `ESA_DEMO_PORT=8001` in `.env` and use that port in the client. The database is **isolated from your existing local `service.db`**.

Run **model-free HTTP backend demonstration**:

```powershell
.\venv\Scripts\python.exe -m scripts.demo_e2e --mode offline --out phase11-offline-report.json
```

Run **real LLM workflow demonstration** only after configuring the API and accepting potential fees:

```powershell
.\venv\Scripts\python.exe -m scripts.demo_e2e --mode live --allow-billable --out phase11-live-report.json
```

The first mode verifies HTTP, authorization, policy lookup, ticket creation/retry, staff transitions and audit. The second mode additionally checks a real LLM-driven, persisted, multi-round workflow and explicit ticket confirmation. Both create **only synthetic demo tickets** in the local Docker database.

Stop without deleting stored PostgreSQL data:

```powershell
docker compose -f compose.demo.yaml down
```

Do **not** use `down -v` unless you intentionally want to erase the demo database volume.

## Tests and evaluations

```powershell
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m app.agent_eval --mode mock --min-pass-rate 1.0
```

Mock contract evaluation is **not** live model task success. Retrieval experiments used a small, same-source, manually curated development set; avoid treating an in-set `Recall@3=100%` as production answer accuracy. Docker's offline smoke test can be started manually from GitHub Actions **Docker demo smoke (manual)**.

## Architecture at a glance

```text
User / CLI -> FastAPI auth + request tracing
               |-- order / ticket REST API -> SQLAlchemy -> PostgreSQL
               |-- Agent Function Calling -> authorized read tools
               |-- persistent workflow -> pending action -> user confirmation -> ticket transaction
               `-- BM25 RAG (Dense/Rerank optional outside default Docker image)
PostgreSQL migrations: Alembic, executed before API startup
```

## Security scope and known gaps

All tokens such as `demo-c001-token` are **fixed public teaching credentials**. The API binds only to `127.0.0.1`; do not use a port-forward, reverse proxy or public cloud deployment. External LLM use sends **synthetic** prompts to the chosen provider. This is not production-ready authentication, observability, billing, secret management, scaling or backup/restore. See [architecture](docs/ARCHITECTURE.md) for details.

## Attribution and demonstration honesty

Synthetic orders and fabricated knowledge-policy fragments; no proprietary customer records or live e-commerce APIs. CI and scripts demonstrate technical behavior, not adoption by a real enterprise. Only claim Docker deployment, live model functionality or measured performance after reproducing them on your own setup.
