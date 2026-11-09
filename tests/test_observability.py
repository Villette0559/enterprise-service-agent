"""Stage 10: tracing, metrics and privacy/exception regression tests."""

import io
import json
import logging

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.llm_client import LLMSettings, call_chat_completion
from app.main import app
from app.observability import (
    _LOG, current_request_id, enter_request, leave_request, metrics, observe,
)


def test_server_request_ids_and_status_tracking():
    before = metrics.snapshot()["events"].get("http_request", 0)
    client = TestClient(app)
    response = client.get("/health", headers={"X-Request-ID": "attacker-controlled"})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"].startswith("req-")
    assert response.headers["X-Request-ID"] != "attacker-controlled"
    assert metrics.snapshot()["events"].get("http_request", 0) >= before + 1


def test_metrics_only_staff_and_no_prompt_data():
    client = TestClient(app)
    assert client.get("/ai/metrics").status_code == 401
    assert client.get("/ai/metrics", headers={"Authorization": "Bearer demo-c001-token"}).status_code == 403
    staff = client.get("/ai/metrics", headers={"Authorization": "Bearer demo-staff-token"})
    assert staff.status_code == 200
    data = staff.json()
    assert data["scope"] == "single_process_since_startup"
    assert "latency_ms" in data
    assert "secret" not in json.dumps(data)
    assert "DEMO-C001" not in json.dumps(data)


def test_emits_only_allowlisted_structured_fields():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    _LOG.addHandler(handler)
    original_level = _LOG.level
    _LOG.setLevel(logging.INFO)
    token = enter_request("req-safe-demo")
    try:
        observe("tool_call", outcome="rejected", tool="secret-user-key-ABC123", error_code="secret-token")
    finally:
        leave_request(token)
        _LOG.removeHandler(handler)
        _LOG.setLevel(original_level)
    data = json.loads(stream.getvalue().strip())
    assert data["request_id"] == "req-safe-demo"
    assert data["tool"] == "unknown_tool"
    assert data["error_code"] == "server_error"
    assert "secret-user-key" not in stream.getvalue()
    assert "secret-token" not in stream.getvalue()
    assert current_request_id() is None


def test_request_logs_no_credentials_or_order_ids(tmp_path):
    """Test redaction against an isolated, explicitly initialized database.

    A bare TestClient(app) does not run application lifespan, so relying on a
    developer's existing service.db makes the test fail on fresh CI runners.
    """
    from sqlalchemy.orm import Session
    from app.database import get_session, make_sqlite_engine
    from app.models import Base
    from app.seed import seed_demo_orders

    test_engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'redaction.db').as_posix()}")
    Base.metadata.create_all(bind=test_engine)
    with Session(test_engine) as session:
        seed_demo_orders(session)

    def get_test_session():
        with Session(test_engine) as session:
            yield session

    previous_override = app.dependency_overrides.get(get_session)
    app.dependency_overrides[get_session] = get_test_session
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    previous_level = _LOG.level
    _LOG.addHandler(handler)
    _LOG.setLevel(logging.INFO)
    try:
        # Keep lifespan off: the test explicitly owns its temporary DB.
        client = TestClient(app)
        try:
            response = client.get(
                "/orders/ORD-1002",
                headers={"Authorization": "Bearer demo-c001-token"},
            )
        finally:
            client.close()
        assert response.status_code == 404
        text = stream.getvalue()
        assert "ORD-1002" not in text
        assert "demo-c001-token" not in text
        data = json.loads(text.strip().splitlines()[-1])
        assert data["event"] == "http_request"
        assert data["route"] == "/orders/{order_id}"
    finally:
        _LOG.removeHandler(handler)
        _LOG.setLevel(previous_level)
        if previous_override is None:
            app.dependency_overrides.pop(get_session, None)
        else:
            app.dependency_overrides[get_session] = previous_override
        test_engine.dispose()


@pytest.mark.parametrize("upstream_status,expected_status,expected_code", [
    (429, 503, "provider_rate_limit"), (503, 502, "provider_http_error"),
    (401, 502, "provider_http_error"),
])
def test_llm_status_codes_are_safe(upstream_status, expected_status, expected_code):
    before = metrics.snapshot()["errors"].get(expected_code, 0)
    with httpx.Client(transport=httpx.MockTransport(
        lambda req: httpx.Response(upstream_status, text="private-token-and-prompt")
    )) as client:
        with pytest.raises(HTTPException) as exc:
            call_chat_completion(LLMSettings("secret", "https://example.test", "fake"), [], [], client=client)
    assert exc.value.status_code == expected_status
    assert "private-token" not in exc.value.detail
    assert metrics.snapshot()["errors"].get(expected_code, 0) == before + 1


def test_llm_timeout_is_504_and_redacted():
    def timeout(request):
        raise httpx.ReadTimeout("credentials=secret", request=request)

    with httpx.Client(transport=httpx.MockTransport(timeout)) as client:
        with pytest.raises(HTTPException) as exc:
            call_chat_completion(LLMSettings("secret", "https://example.test", "fake"), [], [], client=client)
    assert exc.value.status_code == 504
    assert "secret" not in exc.value.detail


def test_llm_malformed_json_and_message_are_safe():
    for responder in [
        lambda req: httpx.Response(200, text="not-json"),
        lambda req: httpx.Response(200, json={"choices": [{"message": ["not-a-dict"]}]}),
    ]:
        with httpx.Client(transport=httpx.MockTransport(responder)) as client:
            with pytest.raises(HTTPException) as exc:
                call_chat_completion(LLMSettings("secret", "https://example.test", "fake"), [], [], client=client)
        assert exc.value.status_code == 502
        assert "secret" not in exc.value.detail


def test_process_metrics_track_tool_outcomes_without_ids():
    before = metrics.snapshot()["tools"].get("get_ticket", 0)
    observe("tool_call", tool="get_ticket", outcome="rejected", error_code="not_found")
    after = metrics.snapshot()["tools"].get("get_ticket", 0)
    assert after == before + 1
    assert "ticket_id" not in json.dumps(metrics.snapshot())


def test_agent_and_tool_events_correlate_to_request_id(monkeypatch, tmp_path):
    from sqlalchemy.orm import Session
    from app.database import get_session, make_sqlite_engine
    from app.models import Base
    from app.llm_client import get_llm_settings
    from app.seed import seed_demo_orders
    from app import agent

    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'case.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_demo_orders(session)

    def get_test_session():
        with Session(engine) as session:
            yield session

    messages = iter([
        {"content": None, "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "get_order", "arguments": '{"order_id":"ORD-1001"}'}}]},
        {"content": "查询完成"},
    ])
    monkeypatch.setattr(agent, "call_chat_completion", lambda *args, **kwargs: next(messages))
    app.dependency_overrides[get_session] = get_test_session
    app.dependency_overrides[get_llm_settings] = lambda: LLMSettings("fake", "https://example.test", "mock")

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    _LOG.addHandler(handler)
    _LOG.setLevel(logging.INFO)
    try:
        response = TestClient(app).post("/ai/chat", json={"message": "查ORD-1001"}, headers={"Authorization": "Bearer demo-c001-token"})
        assert response.status_code == 200
        events = [json.loads(line) for line in stream.getvalue().splitlines()]
        traced = [e for e in events if e["event"] in {"agent_run", "tool_call", "http_request"}]
        assert {e["event"] for e in traced} == {"agent_run", "tool_call", "http_request"}
        assert all(e["request_id"] == response.headers["X-Request-ID"] for e in traced)
        assert "ORD-1001" not in stream.getvalue()
        assert "demo-c001-token" not in stream.getvalue()
    finally:
        _LOG.removeHandler(handler)
        app.dependency_overrides.clear()
        engine.dispose()
