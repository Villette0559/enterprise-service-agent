"""Phase 10: privacy-conscious request/tool telemetry (process-local demo).

Never record prompt bodies, tool arguments, tool results, credentials or user identifiers.
Counters are process-local and are reset upon restart, not a production metrics backend.
"""

from __future__ import annotations

import json
import logging
from collections import Counter, deque
from contextvars import ContextVar, Token
from datetime import datetime, timezone
from statistics import median
from threading import Lock
from typing import Any

_LOG = logging.getLogger("enterprise_service.telemetry")


def configure_telemetry() -> None:
    """Configure JSON logs for Uvicorn; avoid duplicating handlers on reload."""
    if not _LOG.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(message)s"))
        _LOG.addHandler(handler)
    _LOG.setLevel(logging.INFO)
    _LOG.propagate = False
_CURRENT_REQUEST: ContextVar[str | None] = ContextVar("esa_request_id", default=None)
_SAFE_EVENTS = frozenset({"http_request", "agent_run", "tool_call", "llm_call"})
_SAFE_TOOLS = frozenset({"get_order", "get_ticket", "list_tickets", "search_policy", "prepare_ticket"})
_SAFE_OUTCOMES = frozenset({"ok", "error", "rejected"})
_SAFE_ERRORS = frozenset({
    "none", "invalid_arguments", "unknown_tool", "not_found", "forbidden",
    "retrieval_unavailable", "provider_timeout", "provider_rate_limit",
    "provider_http_error", "provider_network_error", "provider_invalid_response",
    "model_invalid_output", "tool_limit", "server_error", "http_error",
})


def enter_request(request_id: str) -> Token:
    return _CURRENT_REQUEST.set(request_id)


def leave_request(token: Token) -> None:
    _CURRENT_REQUEST.reset(token)


def current_request_id() -> str | None:
    return _CURRENT_REQUEST.get()


def _quantile(values: list[float], frac: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, int((len(ordered) - 1) * frac + 0.999999))
    return round(ordered[index], 2)


class RuntimeMetrics:
    """Bounded per-process aggregate metrics with no high-cardinality labels."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._events: Counter[str] = Counter()
        self._outcomes: Counter[str] = Counter()
        self._errors: Counter[str] = Counter()
        self._tools: Counter[str] = Counter()
        self._durations: dict[str, deque[float]] = {
            key: deque(maxlen=500) for key in _SAFE_EVENTS
        }

    def record(self, event: str, outcome: str, error_code: str, duration_ms: float | None, tool: str | None) -> None:
        with self._lock:
            self._events[event] += 1
            self._outcomes[f"{event}:{outcome}"] += 1
            if error_code != "none":
                self._errors[error_code] += 1
            if event == "tool_call" and tool is not None:
                self._tools[tool] += 1
            if duration_ms is not None:
                self._durations[event].append(max(0.0, float(duration_ms)))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "scope": "single_process_since_startup",
                "events": dict(self._events),
                "outcomes": dict(self._outcomes),
                "errors": dict(self._errors),
                "tools": dict(self._tools),
                "latency_ms": {
                    event: {"count": len(samples), "p50": round(median(samples), 2) if samples else None,
                            "p95": _quantile(list(samples), 0.95)}
                    for event, samples in self._durations.items()
                },
            }


metrics = RuntimeMetrics()


def observe(
    event: str,
    *,
    outcome: str = "ok",
    error_code: str = "none",
    duration_ms: float | None = None,
    tool: str | None = None,
    method: str | None = None,
    route: str | None = None,
    status_code: int | None = None,
    calls: int | None = None,
) -> None:
    """Emits only allowlisted fields; never pass raw text from requests/providers."""
    if event not in _SAFE_EVENTS:
        raise ValueError("unsupported event")
    outcome = outcome if outcome in _SAFE_OUTCOMES else "error"
    error_code = error_code if error_code in _SAFE_ERRORS else "server_error"
    tool = tool if tool in _SAFE_TOOLS else "unknown_tool" if tool is not None else None
    payload: dict[str, Any] = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "event": event,
        "request_id": current_request_id(),
        "outcome": outcome,
    }
    if error_code != "none":
        payload["error_code"] = error_code
    if duration_ms is not None:
        payload["duration_ms"] = round(max(0.0, duration_ms), 2)
    if tool is not None:
        payload["tool"] = tool
    if method in {"GET", "POST", "PATCH", "PUT", "DELETE"}:
        payload["method"] = method
    # Route must come from FastAPI's registered route template, not request.url/path.
    if route and route.startswith("/") and len(route) <= 150:
        payload["route"] = route
    if status_code is not None:
        payload["status_code"] = int(status_code)
    if calls is not None:
        payload["tool_calls"] = min(100, max(0, int(calls)))
    metrics.record(event, outcome, error_code, duration_ms, tool)
    _LOG.info(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
