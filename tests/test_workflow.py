"""阶段8：工作流持久化、越权、并发、人工确认以及回归安全测试（无需真实API Key）。"""

import json
from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

import app.workflow as workflow
from app.auth import DEMO_TOKENS
from app.database import get_session, make_sqlite_engine
from app.llm_client import LLMSettings, get_llm_settings
from app.main import app
from app.models import AgentWorkflowDB, AgentWorkflowStepDB, Base, PendingTicketActionDB, TicketDB
from app.seed import seed_demo_orders

CUSTOMER_1 = {"Authorization": "Bearer demo-c001-token"}
CUSTOMER_2 = {"Authorization": "Bearer demo-c002-token"}
STAFF = {"Authorization": "Bearer demo-staff-token"}


@pytest.fixture
def test_engine(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'test.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_demo_orders(session)
    yield engine
    engine.dispose()


@pytest.fixture
def client(test_engine):
    def override_session():
        with Session(test_engine) as session:
            yield session

    app.dependency_overrides[get_session] = override_session
    app.dependency_overrides[get_llm_settings] = lambda: LLMSettings(
        "fake-secret", "https://example.invalid", "fake-model"
    )
    c = TestClient(app, headers=CUSTOMER_1)
    try:
        yield c
    finally:
        c.close()
        app.dependency_overrides.clear()


def mock_extract(monkeypatch, *, order_id=None, reason=None):
    """模拟模型正确发起信息提取工具调用，仍使用真实Pydantic解析。"""
    args = {}
    if order_id is not None:
        args["order_id"] = order_id
    if reason is not None:
        args["reason"] = reason

    def fake_completion(settings, messages, tools):
        assert tools[0]["function"]["name"] == "extract_ticket_fields"
        return {
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {
                    "name": "extract_ticket_fields", "arguments": json.dumps(args, ensure_ascii=False)
                }}
            ]
        }

    monkeypatch.setattr(workflow, "call_chat_completion", fake_completion)


def new_workflow(client):
    resp = client.post("/ai/workflows", json={})
    assert resp.status_code == 201, resp.text
    return resp.json()["workflow_id"]


def message(client, workflow_id, text="帮我处理售后"):
    return client.post(f"/ai/workflows/{workflow_id}/messages", json={"message": text})


def make_ready(client, monkeypatch):
    workflow_id = new_workflow(client)
    mock_extract(monkeypatch, order_id="ORD-1001", reason="超过承诺日期仍未送达")
    assert message(client, workflow_id).status_code == 200
    return workflow_id


def count(test_engine, model):
    with Session(test_engine) as session:
        return session.scalar(select(func.count()).select_from(model))


def test_workflow_starts_with_trace_and_request_id(client):
    resp = client.post("/ai/workflows", json={})
    assert resp.status_code == 201
    data = resp.json()
    assert data["state"] == "need_order"
    assert data["version"] == 0
    assert data["steps"][0]["event"] == "started"
    assert data["steps"][0]["sequence"] == 0
    assert resp.headers["x-request-id"].startswith("req-")


def test_multi_turn_fills_missing_order_then_reason(client, monkeypatch):
    wid = new_workflow(client)
    mock_extract(monkeypatch, order_id="ORD-1001")
    response = message(client, wid, "我想处理 ORD-1001")
    assert response.status_code == 200
    assert response.json()["state"] == "need_reason"
    mock_extract(monkeypatch, reason="商品超过承诺送达日期")
    response = message(client, wid, "物流严重延迟")
    assert response.status_code == 200
    assert response.json()["state"] == "ready"
    assert [s["sequence"] for s in response.json()["steps"]] == [0, 1, 2]
    assert len(response.json()["steps"]) == 3


def test_prepare_incomplete_does_not_write_any_draft(client, test_engine):
    wid = new_workflow(client)
    resp = client.post(f"/ai/workflows/{wid}/prepare")
    assert resp.status_code == 409
    assert count(test_engine, PendingTicketActionDB) == 0


def test_model_extracts_only_no_writes_until_explicit_prepare(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)
    assert count(test_engine, PendingTicketActionDB) == 0
    assert count(test_engine, TicketDB) == 0
    result = client.post(f"/ai/workflows/{wid}/prepare")
    assert result.status_code == 200
    assert result.json()["state"] == "awaiting_confirmation"
    assert result.json()["action_id"].startswith("A-")
    assert count(test_engine, PendingTicketActionDB) == 1
    assert count(test_engine, TicketDB) == 0


def test_resume_and_confirm_via_existing_action_endpoint(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)
    prepared = client.post(f"/ai/workflows/{wid}/prepare").json()
    with Session(test_engine) as session:
        row = session.get(AgentWorkflowDB, wid)
        assert row.state == "awaiting_confirmation"
        assert row.action_id == prepared["action_id"]
    resumed = client.get(f"/ai/workflows/{wid}")
    assert resumed.json()["state"] == "awaiting_confirmation"
    done = client.post(f"/ai/actions/{prepared['action_id']}/confirm", json={"confirm": True})
    assert done.status_code == 201
    assert client.get(f"/ai/workflows/{wid}").json()["state"] == "completed"
    assert client.get(f"/ai/workflows/{wid}").json()["ticket_id"] == done.json()["ticket"]["ticket_id"]
    assert count(test_engine, TicketDB) == 1
    assert client.get(f"/ai/workflows/{wid}").json()["steps"][-1]["event"] == "confirmed"


def test_repeated_prepare_idempotent(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)
    first = client.post(f"/ai/workflows/{wid}/prepare")
    second = client.post(f"/ai/workflows/{wid}/prepare")
    assert first.status_code == second.status_code == 200
    assert first.json()["action_id"] == second.json()["action_id"]
    assert count(test_engine, PendingTicketActionDB) == 1
    assert count(test_engine, AgentWorkflowStepDB) == 3


def test_other_customer_cannot_see_or_change_workflow(client, monkeypatch):
    wid = new_workflow(client)
    assert client.get(f"/ai/workflows/{wid}", headers=CUSTOMER_2).status_code == 404
    mock_extract(monkeypatch, order_id="ORD-1001")
    assert message(client, wid).status_code == 200
    assert client.post(f"/ai/workflows/{wid}/messages", json={"message": "hi"}, headers=CUSTOMER_2).status_code == 404
    assert client.post(f"/ai/workflows/{wid}/prepare", headers=CUSTOMER_2).status_code == 404


def test_staff_cannot_start_customer_workflow(client):
    assert client.post("/ai/workflows", headers=STAFF).status_code == 403


def test_other_customers_order_rejected_without_progress(client, monkeypatch, test_engine):
    wid = new_workflow(client)
    mock_extract(monkeypatch, order_id="ORD-1002", reason="客户报告物流异常")
    assert message(client, wid).status_code == 404
    data = client.get(f"/ai/workflows/{wid}").json()
    assert data["state"] == "need_order"
    assert data["version"] == 0
    assert count(test_engine, AgentWorkflowStepDB) == 1


def test_bound_order_cannot_be_swapped(client, monkeypatch):
    wid = new_workflow(client)
    mock_extract(monkeypatch, order_id="ORD-1001")
    assert message(client, wid).status_code == 200
    mock_extract(monkeypatch, order_id="ORD-1002")
    assert message(client, wid).status_code == 409
    assert client.get(f"/ai/workflows/{wid}").json()["order_id"] == "ORD-1001"


def test_unsupported_model_tool_rejected(client, monkeypatch, test_engine):
    wid = new_workflow(client)
    monkeypatch.setattr(workflow, "call_chat_completion", lambda *_: {
        "tool_calls": [{"function": {"name": "create_ticket", "arguments": "{}"}}]
    })
    assert message(client, wid).status_code == 502
    assert count(test_engine, TicketDB) == 0
    assert count(test_engine, PendingTicketActionDB) == 0


def test_unvalidated_tool_parameters_rejected(client, monkeypatch):
    wid = new_workflow(client)
    monkeypatch.setattr(workflow, "call_chat_completion", lambda *_: {
        "tool_calls": [{"function": {"name": "extract_ticket_fields", "arguments": '{"admin":true}'}}]
    })
    assert message(client, wid).status_code == 502


def test_model_without_tool_call_leaves_collecting_state(client, monkeypatch):
    wid = new_workflow(client)
    monkeypatch.setattr(workflow, "call_chat_completion", lambda *_: {"content": "请提供订单号"})
    result = message(client, wid)
    assert result.status_code == 200
    assert result.json()["state"] == "need_order"


def test_optimistic_lock_rejects_stale_llm_result(client, monkeypatch, test_engine):
    wid = new_workflow(client)

    def simulate_competing_request(*_):
        with Session(test_engine) as session:
            with session.begin():
                session.execute(
                    update(AgentWorkflowDB)
                    .where(AgentWorkflowDB.workflow_id == wid)
                    .values(version=AgentWorkflowDB.version + 1)
                )
        return workflow.ExtractedFields(order_id="ORD-1001")

    monkeypatch.setattr(workflow, "_extract_fields", simulate_competing_request)
    assert message(client, wid).status_code == 409
    assert client.get(f"/ai/workflows/{wid}").json()["order_id"] is None


def test_prepare_failure_rolls_back_workflow_and_draft(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)

    def crash(*_, **__):
        raise RuntimeError("模拟草稿写入失败")

    monkeypatch.setattr(workflow, "prepare_ticket_in_transaction", crash)
    with pytest.raises(RuntimeError):
        # TestClient 默认会把未捕获的服务端异常交给pytest。
        client.post(f"/ai/workflows/{wid}/prepare")
    assert client.get(f"/ai/workflows/{wid}").json()["state"] == "ready"
    assert count(test_engine, PendingTicketActionDB) == 0


def test_cancelled_and_expired_actions_reflected_in_workflow(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)
    action_id = client.post(f"/ai/workflows/{wid}/prepare").json()["action_id"]
    assert client.post(f"/ai/actions/{action_id}/cancel").status_code == 200
    cancelled = client.get(f"/ai/workflows/{wid}").json()
    assert cancelled["state"] == "cancelled"
    assert cancelled["steps"][-1]["event"] == "cancelled"

    wid2 = make_ready(client, monkeypatch)
    action2 = client.post(f"/ai/workflows/{wid2}/prepare").json()["action_id"]
    with Session(test_engine) as session:
        with session.begin():
            session.execute(
                update(PendingTicketActionDB)
                .where(PendingTicketActionDB.action_id == action2)
                .values(expires_at=int(time()) - 1)
            )
    assert client.get(f"/ai/workflows/{wid2}").json()["state"] == "expired"


def test_steps_do_not_persist_raw_user_message(client, monkeypatch, test_engine):
    wid = new_workflow(client)
    mock_extract(monkeypatch, order_id="ORD-1001")
    secret_phrase = "不要记录这段原始输入xyz999"
    assert message(client, wid, secret_phrase).status_code == 200
    with Session(test_engine) as session:
        events = session.scalars(select(AgentWorkflowStepDB)).all()
        assert all(secret_phrase not in str((x.event, x.old_state, x.new_state)) for x in events)


def test_read_request_returns_no_model_dependency(client):
    # GET和prepare不需要远端模型API；只有/messages依赖配置。
    wid = new_workflow(client)
    assert client.get(f"/ai/workflows/{wid}").status_code == 200
    assert client.post(f"/ai/workflows/{wid}/prepare").status_code == 409


def test_message_input_is_restricted(client):
    wid = new_workflow(client)
    assert client.post(f"/ai/workflows/{wid}/messages", json={"message": ""}).status_code == 422
    assert client.post(f"/ai/workflows/{wid}/messages", json={"message": "x", "confirm": True}).status_code == 422


def test_concurrent_prepare_creates_one_draft(client, monkeypatch, test_engine):
    wid = make_ready(client, monkeypatch)
    actor = DEMO_TOKENS["demo-c001-token"]
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: workflow.prepare_workflow(test_engine, actor, wid), range(2)))
    assert results[0]["action_id"] == results[1]["action_id"]
    assert count(test_engine, PendingTicketActionDB) == 1
