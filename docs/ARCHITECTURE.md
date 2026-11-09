# Enterprise Service Agent | System architecture

> An educational **local-only** enterprise AI application, based on synthetic orders and documented fake policies. No real e-commerce platform connectivity. Do not deploy publicly with the hard-coded demo tokens.

## Components

```text
Local user / /docs / scripts/demo_e2e.py
                 |
                 v
      FastAPI HTTP interface
      + demo auth + request tracing
                 |
   +-------------+--------------------+
   |             |                    |
   v             v                    v
Business APIs   Agent service        Knowledge service
/ orders        - LLM API            - BM25 by default
/ tickets       - Tool Calling       - optional FastEmbed Dense
   |            - read-only tools    - optional hybrid / reranker
   |            - prepare draft      - source references / offline eval
   |             |
   +------+------+
          |
          v
      SQLAlchemy
   - transactions, idempotency, staff controls
   - workflows, drafts, audit events
          |
          v
      PostgreSQL
   (Docker named volume)
```

## Business flow

1. A customer queries an order or an FAQ; model queries use a **limited tool allowlist**.
2. For a multi-round after-sales request, the persistent workflow collects order ID and reason.
3. Workflow creates a **pending action**, not a formal ticket.
4. The user reviews the pending action and submits a **separate authenticated HTTP confirmation**.
5. Backend validates order ownership and transactionally creates one ticket; duplicate confirmation returns the same ticket.
6. Staff transitions ticket `open -> processing -> closed`, recording audit entries.

## Docker startup

`db` PostgreSQL healthcheck -> `migrate` Alembic upgrade and schema check -> `api` FastAPI healthcheck. The API is published only to host `127.0.0.1`. DB has no published host port. PostgreSQL data is persisted in named volume `esa_pgdata`.

The container installs `requirements-db.txt`, **not** `requirements-rag.txt`; only the BM25 knowledge search runs by default inside Docker. Optional Dense / Rerank models were evaluated locally in Phase 7 and require additional dependencies and model weights for container use. Do not claim they are enabled in the default Docker image.

## Security and reliability controls

- Hardcoded tokens are **for demonstration only**; they are not a real authentication provider. Local binding is not a production security boundary.
- Role/ownership checks are inside backend handlers; the model cannot bypass them by requesting a different tool.
- Ticket writes use a unique idempotency key or pending-action confirmation with DB transactions.
- Request IDs and sanitized JSON logs support debugging without putting raw prompts, tokens or order IDs in logs.
- No user-sensitive information is sent to real providers in the synthetic demonstration; running a real model still transmits the synthetic prompt to an external LLM API.
- Database migrations use Alembic; app startup checks PostgreSQL schema. The application itself does not silently create tables in PostgreSQL.

## Verification and limitations

- `pytest` checks deterministic code behavior; `python -m app.agent_eval --mode mock` checks scripted tool contracts, **not live model accuracy**.
- `python -m scripts.demo_e2e --mode offline` verifies **real HTTP + database** behavior without LLM fees.
- `python -m scripts.demo_e2e --mode live --allow-billable` makes **real LLM** calls and creates synthetic tickets in the demo DB. Run only after choosing a provider and reviewing costs.
- Docker configuration checks are static unless `docker compose` is executed. GitHub's manual `Docker demo smoke` workflow can run a real Docker smoke test.
- Missing before production: real identity provider, HTTPS/TLS, multi-tenant policies, API throttling, centralized observability, secret manager, resilient deployment, backup/restore and data retention policies.
