# Phase 11 — Local Docker demo, repeatable walkthrough and resume-ready documentation

**Scope:** Docker Compose startup + reproducible end-to-end HTTP walkthrough + repo portfolio materials. This stage **does not add any new application database tables, dependencies to local requirements, or public deployment endpoint**.

## 1. Incremental file list

| Path | Action | Why |
|---|---|---|
| `README.md` | REPLACE | Portfolio-ready project overview and setup |
| `Dockerfile` | ADD | Python 3.11 non-root FastAPI image |
| `.dockerignore` | ADD | Keep secrets/venv/DB outside image |
| `compose.demo.yaml` | ADD | PostgreSQL + Alembic migration + API, localhost-only |
| `.github/workflows/docker-demo.yml` | ADD | **Manual** Docker smoke workflow; no live LLM |
| `scripts/demo_e2e.py` | ADD | No-model and optional live-model demo paths |
| `tests/test_demo_e2e.py` | ADD | Demo flows validated against isolated SQLite |
| `docs/ARCHITECTURE.md` | ADD | Architecture, security boundaries, limitations |
| `docs/RESUME_PROJECT.md` | ADD | Fact-based resume language and demo checklist |
| `PHASE11_GUIDE.md` | ADD | This guide |

**All other files unchanged.** In particular, retain `app/*.py`, `migrations/*`, `knowledge/*`, `requirements*.txt`, `.env`, `service.db`, and your own evaluation files.

If you've customized README, first save a copy or view `git diff` before replacing it.

## 2. Local Python tests first (no Docker required)

Use Trae PowerShell from the repository root:

```powershell
git status
git switch -c feat/docker-demo-portfolio
.\venv\Scripts\python.exe -m pytest -q
.\venv\Scripts\python.exe -m app.agent_eval --mode mock --min-pass-rate 1.0
```

If you already have uncommitted work, commit it before changing branches. Existing test numbers may differ if you have added your own tests.

## 3. Prepare local Docker configuration

Prerequisites: Docker Desktop on Windows, running Linux containers; `docker compose version` works. Use PostgreSQL for the container demonstration; it will **not** import or delete the `service.db` used by Trae.

In the project's **existing `.env`**, choose a new **long, URL-safe alphanumeric** demo-only password (no `@`, `:`, `/`, `#`, `%` to avoid DB URL encoding in this example):

```dotenv
POSTGRES_PASSWORD=ChangeThisToARandomAlphanumericPassword12345
LLM_API_KEY=replace-with-your-key
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
```

Replace both placeholders appropriately. If you only run **offline** mode, you can leave `LLM_API_KEY` as a placeholder (it won't be used). For live mode it must be a valid compatible provider key; model name depends on your provider. Keep `.env` untracked. Do **not** paste or upload its contents or run `docker compose config` in shared logs, since it can print resolved environment values.

Stop any Trae Uvicorn process already listening on port 8000. If needed, set `ESA_DEMO_PORT=8001` in `.env`, then pass `--base-url http://127.0.0.1:8001` to the demo script.

Confirm configuration quietly:

```powershell
docker compose -f compose.demo.yaml config --quiet
```

Start the stack:

```powershell
docker compose -f compose.demo.yaml up -d --build
docker compose -f compose.demo.yaml ps
```

Expected flow: `db` becomes healthy -> `migrate` exits `0` -> `api` becomes healthy. It may take some time on first image build, depending on network speed. If `api` is not healthy, inspect:

```powershell
docker compose -f compose.demo.yaml logs --tail=80 migrate api
```

Open `http://127.0.0.1:8000/docs` and `http://127.0.0.1:8000/health` (change port if customized).

## 4. Offline complete backend demonstration (no API fees)

This is the **reproducible baseline demo**:

```powershell
.\venv\Scripts\python.exe -m scripts.demo_e2e --mode offline --out phase11-offline-report.json
```

It checks:

1. Health check works.
2. Customer A can read their own order but not B's.
3. BM25 retrieves `KB-DELIVERY#late`.
4. Create a synthetic ticket; repeating the same idempotency key gives the **same** ticket.
5. Customer cannot change status, staff can transition `open -> processing -> closed`.
6. Status audit events and staff-only metrics work.

It **creates a synthetic ticket** in the demo PostgreSQL volume; each run uses a fresh key, so repeated runs produce new demonstration records. The report only includes synthetic IDs and test outcomes, not tokens. These checks do **not** invoke the LLM or demonstrate live Agent reasoning.

## 5. Live Agent business walkthrough (explicitly opt in)

If you already configured a working LLM Chat Completions + Function Calling provider, run:

```powershell
.\venv\Scripts\python.exe -m scripts.demo_e2e --mode live --allow-billable --out phase11-live-report.json
```

It runs real LLM field extraction, creates a multi-round persistent workflow, prepares a pending action, previews it, explicitly confirms via the authenticated HTTP API, retries confirmation, and verifies one final ticket and completed workflow. It may incur provider charges; model responses are not guaranteed to choose the expected tool. If it fails, try the same flow in `/docs`, inspect `X-Request-ID` logs, and **do not** hide failures in the README or resume. **No real customer data** is used.

Note: container image installs only base + DB dependencies. It supports knowledge `bm25` by default; optional Dense and Rerank require installing `requirements-rag.txt`, downloading local models and configuring caching separately. This stage deliberately does not enable those heavy components in Docker.

## 6. Persistence and cleanup

Stop containers without removing the PostgreSQL volume:

```powershell
docker compose -f compose.demo.yaml down
```

Restart and verify previous synthetic ticket remains, as named volume `esa_pgdata` survives `down`. **Do not run `down -v` unless you intentionally want to destroy ALL data in the demo volume.** A demo is not a backup; production would need documented backup/restore procedures.

Do not expose or port-forward `8000`, do not set `0.0.0.0` host binding, and do not host this demo on an internet-accessible VM. Fixed demo bearer tokens are not real authentication.

## 7. GitHub manual Docker smoke workflow

The new `.github/workflows/docker-demo.yml` runs on **workflow_dispatch** only. After pushing, go to Actions -> `Docker demo smoke (manual)` -> Run workflow. It builds Docker images on GitHub's Linux runner, starts PostgreSQL and migrates, runs the **offline** HTTP demo, and shuts down. It does not need a paid LLM key. The actual cloud result is **not preverified**; check its status rather than claiming success in advance.

## 8. Resume and project readiness

Read `docs/RESUME_PROJECT.md`; replace placeholder metrics only after a real successful demo and save the actual terminal output. Use the correct wording:

- **Automated tests:** local `pytest` count measured against your real repo.
- **Simulated model contracts:** controlled responses, not live model accuracy.
- **Retrieval:** original 21 positive + 2 negative baseline and 0.50 threshold dev-set sweep; avoid generalizing “100% accuracy”.
- **Deployment:** "Local Docker Compose demo validated" only after your own Docker run succeeds.
- **Privacy:** company logos, production claims, and real platform integration must not be fabricated.
