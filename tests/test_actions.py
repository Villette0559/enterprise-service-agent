"""第五阶段：模型只能创建草稿；用户明确确认后才发生原子、幂等的正式写入。"""

import json
from concurrent.futures import ThreadPoolExecutor
from time import time

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from sqlalchemy.orm import Session

import app.agent as agent
from app.actions import ACTION_TTL_SECONDS, confirm_ticket_action, prepare_ticket_action
from app.auth import DEMO_TOKENS
from app.database import get_session, make_sqlite_engine
from app.llm_client import LLMSettings, get_llm_settings
from app.main import app
from app.models import Base, IdempotencyRecordDB, PendingTicketActionDB, TicketDB
from app.schemas import TicketRequest
from app.seed import seed_demo_orders

CUSTOMER1 = {"Authorization": "Bearer demo-c001-token"}
CUSTOMER2 = {"Authorization": "Bearer demo-c002-token"}
STAFF = {"Authorization": "Bearer demo-staff-token"}


def make_call(name, args, call_id="call_prepare_1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)}}


@pytest.fixture
def test_engine(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'phase5.db').as_posix()}")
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
        api_key="FAKE_FOR_TEST", base_url="https://example.test", model="fake-model"
    )
    c = TestClient(app, headers=CUSTOMER1)
    yield c
    c.close()
    app.dependency_overrides.clear()


def fake_prepare(monkeypatch, *, order_id="ORD-1001", reason="物流超时需要售后协助"):
    replies = iter([
        {"content": None, "tool_calls": [make_call("prepare_ticket", {"order_id": order_id, "reason": reason})]},
        {"content": "已生成待确认草稿，请检查订单和原因后再确认提交。"},
    ])
    monkeypatch.setattr(agent, "call_chat_completion", lambda *_: next(replies))


def prepare(client, monkeypatch, *, order_id="ORD-1001", reason="物流超时需要售后协助", headers=None):
    fake_prepare(monkeypatch, order_id=order_id, reason=reason)
    return client.post("/ai/chat", json={"message": f"请为{order_id}生成售后草稿"}, headers=headers)


def count_records(engine):
    with Session(engine) as session:
        return (
            len(session.scalars(select(TicketDB)).all()),
            len(session.scalars(select(PendingTicketActionDB)).all()),
            len(session.scalars(select(IdempotencyRecordDB)).all()),
        )


def test_agent_proposal_is_draft_not_ticket(client, monkeypatch, test_engine):
    res = prepare(client, monkeypatch)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["tool_trace"] == [{"name": "prepare_ticket", "ok": True}]
    assert len(body["pending_actions"]) == 1
    assert body["pending_actions"][0]["status"] == "pending"
    assert body["pending_actions"][0]["action_id"].startswith("A-")
    assert count_records(test_engine) == (0, 1, 0)


def test_preview_and_explicit_confirm_create_exactly_once(client, monkeypatch, test_engine):
    action = prepare(client, monkeypatch).json()["pending_actions"][0]
    action_id = action["action_id"]
    preview = client.get(f"/ai/actions/{action_id}")
    assert preview.status_code == 200
    assert preview.json()["order_id"] == "ORD-1001"
    assert preview.json()["reason"] == "物流超时需要售后协助"
    assert count_records(test_engine) == (0, 1, 0)
    first = client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True})
    assert first.status_code == 201, first.text
    ticket_id = first.json()["ticket"]["ticket_id"]
    assert first.json()["newly_created"] is True
    assert client.get(f"/tickets/{ticket_id}").status_code == 200
    assert count_records(test_engine) == (1, 1, 1)
    # HTTP重试不创建第二张工单，不依赖于同一Session。
    again = client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True})
    assert again.status_code == 200
    assert again.json()["ticket"]["ticket_id"] == ticket_id
    assert again.json()["newly_created"] is False
    assert count_records(test_engine) == (1, 1, 1)


def test_no_confirmation_no_write(client, monkeypatch, test_engine):
    action_id = prepare(client, monkeypatch).json()["pending_actions"][0]["action_id"]
    assert client.post(f"/ai/actions/{action_id}/confirm", json={}).status_code == 422
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": False}).status_code == 422
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True, "reason": "篡改"}).status_code == 422
    assert count_records(test_engine) == (0, 1, 0)


def test_other_customer_cannot_preview_confirm_or_cancel(client, monkeypatch, test_engine):
    action_id = prepare(client, monkeypatch).json()["pending_actions"][0]["action_id"]
    assert client.get(f"/ai/actions/{action_id}", headers=CUSTOMER2).status_code == 404
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True}, headers=CUSTOMER2).status_code == 404
    assert client.post(f"/ai/actions/{action_id}/cancel", headers=CUSTOMER2).status_code == 404
    assert count_records(test_engine) == (0, 1, 0)


def test_unknown_action_is_404(client):
    assert client.post("/ai/actions/A-UNKNOWN/confirm", json={"confirm": True}).status_code == 404


def test_prepare_does_not_accept_foreign_order(client, monkeypatch, test_engine):
    res = prepare(client, monkeypatch, order_id="ORD-1002")
    assert res.status_code == 200
    assert res.json()["tool_trace"] == [{"name": "prepare_ticket", "ok": False}]
    assert res.json()["pending_actions"] == []
    assert count_records(test_engine) == (0, 0, 0)


def test_staff_cannot_prepare_or_confirm(client, monkeypatch, test_engine):
    res = prepare(client, monkeypatch, headers=STAFF)
    assert res.status_code == 200
    assert res.json()["pending_actions"] == []
    action_id = prepare(client, monkeypatch).json()["pending_actions"][0]["action_id"]
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True}, headers=STAFF).status_code == 403
    assert count_records(test_engine) == (0, 1, 0)


def test_cancel_prevents_future_confirmation(client, monkeypatch, test_engine):
    action_id = prepare(client, monkeypatch).json()["pending_actions"][0]["action_id"]
    cancelled = client.post(f"/ai/actions/{action_id}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert client.post(f"/ai/actions/{action_id}/cancel").status_code == 200
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True}).status_code == 409
    assert count_records(test_engine) == (0, 1, 0)


def test_expired_confirmation_returns_410(client, monkeypatch, test_engine):
    action_id = prepare(client, monkeypatch).json()["pending_actions"][0]["action_id"]
    with Session(test_engine) as session:
        with session.begin():
            session.execute(
                update(PendingTicketActionDB)
                .where(PendingTicketActionDB.action_id == action_id)
                .values(expires_at=int(time()) - 1)
            )
    assert client.get(f"/ai/actions/{action_id}").json()["status"] == "expired"
    assert client.post(f"/ai/actions/{action_id}/confirm", json={"confirm": True}).status_code == 410
    assert count_records(test_engine) == (0, 1, 0)


def test_persisted_confirmation_after_new_session(test_engine):
    actor = DEMO_TOKENS["demo-c001-token"]
    payload = TicketRequest(order_id="ORD-1001", reason="希望重新安排配送")
    action = prepare_ticket_action(test_engine, actor, payload)
    with Session(test_engine) as first:
        ticket, created = confirm_ticket_action(first, actor, action["action_id"])
        assert created
    with Session(test_engine) as second:
        again, created = confirm_ticket_action(second, actor, action["action_id"])
        assert not created
        assert ticket.ticket_id == again.ticket_id
    assert count_records(test_engine) == (1, 1, 1)


def test_concurrent_confirm_creates_one_ticket(test_engine):
    actor = DEMO_TOKENS["demo-c001-token"]
    action = prepare_ticket_action(
        test_engine, actor, TicketRequest(order_id="ORD-1001", reason="物流多次延迟")
    )

    def worker():
        with Session(test_engine) as session:
            return confirm_ticket_action(session, actor, action["action_id"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: worker(), range(2)))
    assert results[0][0].ticket_id == results[1][0].ticket_id
    assert sorted(created for _, created in results) == [False, True]
    assert count_records(test_engine) == (1, 1, 1)


def test_transaction_rolls_back_on_creation_error(test_engine, monkeypatch):
    import app.actions as actions

    actor = DEMO_TOKENS["demo-c001-token"]
    action = prepare_ticket_action(test_engine, actor, TicketRequest(order_id="ORD-1001", reason="想取消一项申请"))

    def crash(*args, **kwargs):
        raise RuntimeError("simulate ticket service failure")

    with monkeypatch.context() as m:
        m.setattr(actions, "create_ticket_in_transaction", crash)
        with Session(test_engine) as session:
            with pytest.raises(RuntimeError):
                confirm_ticket_action(session, actor, action["action_id"])

    with Session(test_engine) as session:
        saved = session.get(PendingTicketActionDB, action["action_id"])
        assert saved.status == "pending"
        assert saved.ticket_id is None
    assert count_records(test_engine) == (0, 1, 0)
    with Session(test_engine) as session:
        assert confirm_ticket_action(session, actor, action["action_id"])[1] is True
    assert count_records(test_engine) == (1, 1, 1)


def test_tool_prepare_after_read_does_not_nest_transactions(client, monkeypatch):
    replies = iter([
        {"content": None, "tool_calls": [make_call("get_order", {"order_id": "ORD-1001"})]},
        {"content": None, "tool_calls": [make_call("prepare_ticket", {"order_id": "ORD-1001", "reason": "物流问题需客服协助"})]},
        {"content": "已生成待确认草稿"},
    ])
    monkeypatch.setattr(agent, "call_chat_completion", lambda *_: next(replies))
    res = client.post("/ai/chat", json={"message": "先查订单，再帮我准备售后工单"})
    assert res.status_code == 200
    assert len(res.json()["pending_actions"]) == 1
    assert [t["name"] for t in res.json()["tool_trace"]] == ["get_order", "prepare_ticket"]


def test_invalid_prepare_args_rejected(client, monkeypatch, test_engine):
    replies = iter([
        {"content": None, "tool_calls": [make_call("prepare_ticket", {"order_id": "ORD-1001", "reason": "x", "confirm": True})]},
        {"content": "参数无效"},
    ])
    monkeypatch.setattr(agent, "call_chat_completion", lambda *_: next(replies))
    res = client.post("/ai/chat", json={"message": "处理工单"})
    assert res.status_code == 200
    assert res.json()["tool_trace"] == [{"name": "prepare_ticket", "ok": False}]
    assert count_records(test_engine) == (0, 0, 0)


def test_plain_chat_confirmation_cannot_execute_business_write(client, monkeypatch, test_engine):
    monkeypatch.setattr(agent, "call_chat_completion", lambda *_: {"content": "确认已收到"})
    res = client.post("/ai/chat", json={"message": "我确认，请执行"})
    assert res.status_code == 200
    assert res.json()["pending_actions"] == []
    assert count_records(test_engine) == (0, 0, 0)
