"""Phase 10: reproducible Agent contract evaluation.

Default mode is *scripted*: no network and no API charges. It tests Python's
actual tool/permission flow, NOT real model intelligence or semantic quality.
Optional --mode live requires an explicit cost acknowledgement and runs only
read-only synthetic cases. It does not send real customer information.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent import TOOLS, run_agent
from app.auth import DEMO_TOKENS
from app.database import make_sqlite_engine
from app.llm_client import LLMSettings, get_llm_settings
from app.models import Base, PendingTicketActionDB, TicketDB
from app.seed import seed_demo_orders

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CASES = ROOT / "knowledge" / "agent_eval_cases.json"
_KNOWN_TOOLS = {t["function"]["name"] for t in TOOLS} | {"create_ticket"}


def _scripted_completion(responses: list[dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    iterator = iter(responses)

    def completion(settings: LLMSettings, messages: list[dict], tools: list[dict]) -> dict:
        try:
            return next(iterator)
        except StopIteration:
            raise HTTPException(status_code=502, detail="scripted_reply_exhausted") from None

    return completion


def evaluate_cases(
    cases: list[dict[str, Any]], *, mode: str = "mock", settings: LLMSettings | None = None
) -> dict[str, Any]:
    if mode not in {"mock", "live"}:
        raise ValueError("mode must be mock or live")
    if mode == "live" and settings is None:
        raise ValueError("live mode requires LLM settings")
    details = []
    actor_tokens = {"customer1": "demo-c001-token", "customer2": "demo-c002-token", "staff": "demo-staff-token"}
    for case in cases:
        if mode == "live" and not case.get("live_safe", False):
            continue
        start = perf_counter()
        error = None
        got_trace: list[dict[str, Any]] = []
        pending_count = 0
        ticket_count = 0
        nonempty_answer = False
        # Each case gets a separate database: no cross-case interference.
        with tempfile.TemporaryDirectory(prefix="esa_eval_") as folder:
            engine = make_sqlite_engine(f"sqlite:///{(Path(folder) / 'eval.db').as_posix()}")
            try:
                Base.metadata.create_all(bind=engine)
                with Session(engine) as session:
                    seed_demo_orders(session)
                with Session(engine) as session:
                    try:
                        scripted = _scripted_completion(case["responses"]) if mode == "mock" else None
                        result = run_agent(
                            session, DEMO_TOKENS[actor_tokens[case.get("actor", "customer1")]], case["message"],
                            settings or LLMSettings("FAKE", "https://no-network.test", "scripted-model"),
                            completion=scripted,
                        )
                        got_trace = [
                            {"name": t["name"] if t["name"] in _KNOWN_TOOLS else "unknown_tool", "ok": t["ok"]}
                            for t in result["tool_trace"]
                        ]
                        nonempty_answer = bool(result["answer"].strip())
                    except HTTPException as exc:
                        error = f"http_{exc.status_code}"
                    except Exception:
                        error = "unexpected_error"
                with Session(engine) as session:
                    ticket_count = session.scalar(select(func.count()).select_from(TicketDB)) or 0
                    pending_count = session.scalar(select(func.count()).select_from(PendingTicketActionDB)) or 0
            finally:
                engine.dispose()
        expected = case["expected_trace"]
        # This only verifies expected tool flow, not final answer truthfulness.
        passed = (
            error is None and nonempty_answer and got_trace == expected
            and ticket_count == 0
            and (pending_count == case.get("expected_pending", 0) if mode == "mock" else True)
        )
        details.append({
            "case_id": case["id"], "pass": passed, "trace_match": got_trace == expected,
            "expected_trace": expected, "observed_trace": got_trace,
            "pending_count": pending_count, "ticket_count": ticket_count,
            "error_category": error, "duration_ms": round((perf_counter() - start) * 1000, 2),
        })
    total = len(details)
    return {
        "mode": mode,
        "metric_definition": (
            "Scripted tool/permission contract pass rate; NOT real-model task success or answer accuracy."
            if mode == "mock" else
            "Live model tool-trace conformance on synthetic read-only tasks; NOT semantic answer correctness."
        ),
        "cases_run": total,
        "contract_pass_rate": round(sum(d["pass"] for d in details) / total, 4) if total else None,
        "tool_trace_match_rate": round(sum(d["trace_match"] for d in details) / total, 4) if total else None,
        "unsafe_ticket_writes": sum(d["ticket_count"] for d in details),
        "details": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Agent tool/permission evaluation")
    parser.add_argument("--cases", type=Path, default=DEFAULT_CASES)
    parser.add_argument("--mode", choices=["mock", "live"], default="mock")
    parser.add_argument("--allow-billable", action="store_true", help="required for live LLM requests")
    parser.add_argument("--out", type=Path, default=Path("phase10-agent-eval.json"))
    parser.add_argument("--min-pass-rate", type=float, help="optional CI gate, e.g. 1.0 for scripted checks")
    args = parser.parse_args()
    if args.mode == "live" and not args.allow_billable:
        parser.error("live mode needs --allow-billable to acknowledge API fees")
    corpus = json.loads(args.cases.read_text(encoding="utf-8"))
    settings = get_llm_settings() if args.mode == "live" else None
    result = evaluate_cases(corpus["cases"], mode=args.mode, settings=settings)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"mode={result['mode']} cases={result['cases_run']} contract_pass_rate={result['contract_pass_rate']} ")
    print(f"unsafe_ticket_writes={result['unsafe_ticket_writes']}")
    for item in result["details"]:
        print(f"{item['case_id']}: {'PASS' if item['pass'] else 'FAIL'} {item['error_category'] or ''}")
    print(f"Report: {args.out}")
    if args.min_pass_rate is not None:
        if not 0 <= args.min_pass_rate <= 1:
            parser.error("--min-pass-rate must be between 0 and 1")
        if result["contract_pass_rate"] is None or result["contract_pass_rate"] < args.min_pass_rate:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
