"""Phase 11: repeatable, local-only HTTP demo for the Enterprise Service Agent.

Offline mode exercises a full real backend flow with NO LLM call.
Live mode additionally exercises LLM-backed multiround workflow; it is billable.
Both modes create only synthetic demo tickets, using hardcoded demo identities.

Run from repository root:
    python -m scripts.demo_e2e --mode offline
    python -m scripts.demo_e2e --mode live --allow-billable
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

CUSTOMER_HEADERS = {"Authorization": "Bearer demo-c001-token"}
STAFF_HEADERS = {"Authorization": "Bearer demo-staff-token"}


class DemoFailed(RuntimeError):
    """A demo step failed; intentionally never include tokens or remote response bodies."""


def request_json(client: Any, method: str, path: str, expected: int, **kwargs: Any) -> dict | list:
    response = client.request(method, path, **kwargs)
    if response.status_code != expected:
        raise DemoFailed(
            f"{method} {path.split('?')[0]} expected HTTP {expected}, got HTTP {response.status_code}; "
            "inspect server logs by X-Request-ID"
        )
    try:
        result = response.json()
    except ValueError as exc:
        raise DemoFailed(f"{method} {path.split('?')[0]} did not return JSON") from exc
    if not isinstance(result, (dict, list)):
        raise DemoFailed(f"{method} {path.split('?')[0]} returned an unexpected JSON shape")
    return result


def require(condition: bool, description: str) -> None:
    if not condition:
        raise DemoFailed(description)


def run_offline(client: Any) -> dict[str, Any]:
    """No paid model: permissions, BM25, ticket idempotency, audit and metrics."""
    health = request_json(client, "GET", "/health", 200)
    require(health.get("status") == "ok", "health endpoint did not report ok")

    order = request_json(client, "GET", "/orders/ORD-1001", 200, headers=CUSTOMER_HEADERS)
    require(order.get("customer_id") == "DEMO-C001", "demo order ownership mismatch")
    request_json(client, "GET", "/orders/ORD-1002", 404, headers=CUSTOMER_HEADERS)

    hits = request_json(
        client, "GET", "/ai/knowledge/search", 200, headers=CUSTOMER_HEADERS,
        params={"q": "物流超时超过承诺送达日期怎么办", "strategy": "bm25", "top_k": 3},
    )
    require(any(hit.get("source_id") == "KB-DELIVERY#late" for hit in hits), "delivery policy not found")

    key = "phase11-demo-" + uuid4().hex
    payload = {"order_id": "ORD-1001", "reason": "本地演示：配送超过承诺日期未送达"}
    headers = {**CUSTOMER_HEADERS, "Idempotency-Key": key}
    first = request_json(client, "POST", "/tickets", 201, headers=headers, json=payload)
    second = request_json(client, "POST", "/tickets", 200, headers=headers, json=payload)
    ticket_id = first.get("ticket_id")
    require(bool(ticket_id) and ticket_id == second.get("ticket_id"), "idempotency replay created a different ticket")
    require(request_json(client, "GET", f"/tickets/{ticket_id}", 200, headers=CUSTOMER_HEADERS).get("status") == "open", "new ticket not open")

    request_json(client, "PATCH", f"/tickets/{ticket_id}/status", 403,
                 headers=CUSTOMER_HEADERS, json={"status": "processing"})
    for state in ("processing", "closed"):
        updated = request_json(client, "PATCH", f"/tickets/{ticket_id}/status", 200,
                               headers=STAFF_HEADERS, json={"status": state})
        require(updated.get("status") == state, f"ticket did not transition to {state}")
    events = request_json(client, "GET", f"/tickets/{ticket_id}/events", 200, headers=STAFF_HEADERS)
    require(len(events) >= 2, "status-change audit events missing")
    request_json(client, "GET", "/ai/metrics", 403, headers=CUSTOMER_HEADERS)
    metrics = request_json(client, "GET", "/ai/metrics", 200, headers=STAFF_HEADERS)
    require(isinstance(metrics, dict), "metrics response invalid")

    return {
        "mode": "offline", "status": "passed", "llm_calls": 0,
        "checks": ["health", "order_scope", "policy_bm25", "create_ticket",
                   "idempotent_replay", "staff_authorization", "state_transitions",
                   "audit_events", "staff_metrics"],
        "ticket_id": ticket_id,
        "audit_events": len(events),
        "limitations": "Backend-only HTTP demo; NOT a real-model Agent success metric.",
    }


def run_live(client: Any) -> dict[str, Any]:
    """LLM-backed multi-turn collection -> draft -> explicit HTTP confirm -> replay.

    No direct writing by the model; confirmation is a separate authenticated API.
    """
    request_json(client, "GET", "/health", 200)
    wf = request_json(client, "POST", "/ai/workflows", 201, headers=CUSTOMER_HEADERS)
    workflow_id = wf.get("workflow_id")
    require(bool(workflow_id), "server did not return a workflow_id")

    messages = [
        "我要为订单 ORD-1001 申请售后。",
        "我的订单是 ORD-1001，售后原因是物流超过承诺日期仍未送达。",
        "请记录 ORD-1001；售后原因：配送超期还没收到商品。",
    ]
    for message in messages:
        if wf.get("state") == "ready":
            break
        wf = request_json(client, "POST", f"/ai/workflows/{workflow_id}/messages", 200,
                          headers=CUSTOMER_HEADERS, json={"message": message})
    require(wf.get("state") == "ready", "LLM did not collect required fields; check your provider and retry in /docs")
    require(wf.get("order_id") == "ORD-1001" and bool(wf.get("reason")), "extracted fields invalid")
    prepared = request_json(client, "POST", f"/ai/workflows/{workflow_id}/prepare", 200,
                            headers=CUSTOMER_HEADERS)
    require(prepared.get("state") == "awaiting_confirmation", "workflow did not await confirmation")
    action_id = prepared.get("action_id")
    require(bool(action_id), "no pending action ID")
    preview = request_json(client, "GET", f"/ai/actions/{action_id}", 200, headers=CUSTOMER_HEADERS)
    require(preview.get("order_id") == "ORD-1001" and preview.get("status") == "pending", "invalid action preview")
    first = request_json(client, "POST", f"/ai/actions/{action_id}/confirm", 201,
                         headers=CUSTOMER_HEADERS, json={"confirm": True})
    second = request_json(client, "POST", f"/ai/actions/{action_id}/confirm", 200,
                          headers=CUSTOMER_HEADERS, json={"confirm": True})
    ticket_id = first.get("ticket", {}).get("ticket_id")
    require(bool(ticket_id) and ticket_id == second.get("ticket", {}).get("ticket_id"), "confirmation replay created another ticket")
    final = request_json(client, "GET", f"/ai/workflows/{workflow_id}", 200,
                         headers=CUSTOMER_HEADERS)
    require(final.get("state") == "completed" and final.get("ticket_id") == ticket_id, "workflow did not complete")
    return {
        "mode": "live", "status": "passed", "real_llm_used": True,
        "checks": ["multiturn_extraction", "persisted_workflow", "draft_preview",
                   "explicit_confirmation", "idempotent_confirmation", "workflow_completed"],
        "workflow_id": workflow_id, "ticket_id": ticket_id,
        "limitations": "One synthetic live-model demonstration; not a statistical task-success evaluation.",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Local demo HTTP walkthrough; writes synthetic records")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--mode", choices=["offline", "live"], default="offline")
    parser.add_argument("--allow-billable", action="store_true", help="mandatory for live LLM calls")
    parser.add_argument("--out", type=Path, help="optional synthetic report output JSON path")
    args = parser.parse_args()
    if args.mode == "live" and not args.allow_billable:
        parser.error("live mode requires --allow-billable (LLM calls can cost money)")
    url = args.base_url.rstrip("/")
    if not (url.startswith("http://127.0.0.1:") or url.startswith("http://localhost:")):
        parser.error("demo client only accepts local HTTP endpoints")
    try:
        with httpx.Client(base_url=url, timeout=60.0) as client:
            result = run_live(client) if args.mode == "live" else run_offline(client)
    except (httpx.RequestError, DemoFailed) as exc:
        parser.exit(1, f"DEMO FAILED: {exc}\n")
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
