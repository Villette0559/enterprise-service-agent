"""阶段4：离线模拟LLM响应，不需要API Key，也不发生付费网络调用。"""

import json
from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import get_session, make_sqlite_engine
from app.llm_client import LLMSettings, call_chat_completion, get_llm_settings
from app.main import app
from app.models import Base, TicketDB
from app.seed import seed_demo_orders

CUSTOMER1 = {"Authorization": "Bearer demo-c001-token"}


def make_call(name, args, call_id="call_demo_1"):
    return {"id": call_id, "type": "function", "function": {"name": name, "arguments": args}}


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
        api_key="FAKE_FOR_TEST", base_url="https://example.test", model="fake-model"
    )
    test_client = TestClient(app, headers=CUSTOMER1)
    yield test_client
    test_client.close()
    app.dependency_overrides.clear()


def set_fake_model(monkeypatch, replies):
    import app.agent as agent

    captured = []
    reply_queue = iter(replies)

    def fake_completion(settings, messages, tools):
        assert settings.model == "fake-model"
        assert any(t["function"]["name"] == "get_order" for t in tools)
        captured.append(messages.copy())
        return next(reply_queue)

    monkeypatch.setattr(agent, "call_chat_completion", fake_completion)
    return captured


def test_ai_chat_rejects_missing_auth(client):
    res = client.post("/ai/chat", json={"message": "查询我的订单"}, headers={"Authorization": ""})
    assert res.status_code == 401


def test_ai_chat_validates_input(client):
    res = client.post("/ai/chat", json={"message": ""})
    assert res.status_code == 422


def test_ai_chat_without_tools(client, monkeypatch):
    set_fake_model(monkeypatch, [{"content": "你好，我可以查询订单和工单信息。"}])
    res = client.post("/ai/chat", json={"message": "你好"})
    assert res.status_code == 200
    assert "查询订单" in res.json()["answer"]
    assert res.json()["tool_trace"] == []


def test_ai_calls_order_tool_then_returns_response(client, monkeypatch):
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("get_order", '{"order_id":"ORD-1001"}')]},
        {"content": "订单ORD-1001目前正在运输中。"},
    ])
    res = client.post("/ai/chat", json={"message": "我的 ORD-1001 订单在哪里？"})
    assert res.status_code == 200
    assert res.json()["tool_trace"] == [{"name": "get_order", "ok": True}]
    tool_msg = captured[1][-1]
    assert tool_msg["role"] == "tool"
    order = json.loads(tool_msg["content"])
    assert order["order_id"] == "ORD-1001"
    assert order["delivery_status"] == "in_transit"


def test_ai_cannot_read_another_customers_order(client, monkeypatch):
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("get_order", '{"order_id":"ORD-1002"}')]},
        {"content": "无法查询该订单。"},
    ])
    res = client.post("/ai/chat", json={"message": "查询 ORD-1002"})
    assert res.status_code == 200
    assert res.json()["tool_trace"][0]["ok"] is False
    assert json.loads(captured[1][-1]["content"]) == {"error": "not_found"}


def test_ai_can_read_own_ticket(client, monkeypatch):
    created = client.post(
        "/tickets",
        json={"order_id": "ORD-1001", "reason": "需要售后咨询"},
        headers={"Idempotency-Key": "test-agent-ticket-001"},
    )
    assert created.status_code == 201
    ticket_id = created.json()["ticket_id"]
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("get_ticket", json.dumps({"ticket_id": ticket_id}))]},
        {"content": "工单当前状态为open。"},
    ])
    assert client.post("/ai/chat", json={"message": f"查询{ticket_id}"}).status_code == 200
    assert json.loads(captured[1][-1]["content"])["ticket_id"] == ticket_id


def test_bad_tool_parameters_do_not_crash_server(client, monkeypatch):
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("get_order", "not json")]},
        {"content": "查询参数无效。"},
    ])
    res = client.post("/ai/chat", json={"message": "查询订单"})
    assert res.status_code == 200
    assert res.json()["tool_trace"] == [{"name": "get_order", "ok": False}]
    assert json.loads(captured[1][-1]["content"]) == {"error": "invalid_arguments"}


def test_model_cannot_invent_write_tools(client, monkeypatch, test_engine):
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("create_ticket", '{"order_id":"ORD-1001"}')]},
        {"content": "目前不支持自动创建工单。"},
    ])
    res = client.post("/ai/chat", json={"message": "帮我创建工单"})
    assert res.status_code == 200
    assert json.loads(captured[1][-1]["content"]) == {"error": "unknown_tool"}
    with Session(test_engine) as session:
        assert session.scalars(select(TicketDB)).all() == []


def test_ai_model_loop_has_upper_bound(client, monkeypatch):
    replies = [
        {"content": None, "tool_calls": [make_call("get_order", '{"order_id":"ORD-1001"}', f"c_{i}")]}
        for i in range(4)
    ]
    set_fake_model(monkeypatch, replies)
    res = client.post("/ai/chat", json={"message": "持续查询"})
    assert res.status_code == 502
    assert "最大轮数" in res.json()["detail"]


def test_http_client_sends_tool_schema_and_api_key():
    seen = {}

    def respond(request):
        seen["url"] = str(request.url)
        seen["authorization"] = request.headers["authorization"]
        seen["json"] = json.loads(request.content)
        return httpx.Response(200, json={"choices": [{"message": {"content": "你好"}}]})

    with httpx.Client(transport=httpx.MockTransport(respond)) as transport_client:
        result = call_chat_completion(
            LLMSettings("test-secret", "https://example.test/v1", "mock-model"),
            [{"role": "user", "content": "你好"}],
            [{"type": "function", "function": {"name": "get_order", "parameters": {"type": "object"}}}],
            client=transport_client,
        )
    assert result["content"] == "你好"
    assert seen["url"] == "https://example.test/v1/chat/completions"
    assert seen["authorization"] == "Bearer test-secret"
    assert seen["json"]["tools"][0]["function"]["name"] == "get_order"


def test_http_client_safely_handles_provider_error():
    with httpx.Client(transport=httpx.MockTransport(lambda _: httpx.Response(401, text="secret stuff"))) as client:
        with pytest.raises(HTTPException) as exc:
            call_chat_completion(
                LLMSettings("secret", "https://example.test", "mock-model"), [], [], client=client
            )
    assert exc.value.status_code == 502
    assert "secret stuff" not in exc.value.detail


def test_missing_key_reports_configuration_error(tmp_path, monkeypatch):
    monkeypatch.setattr("app.llm_client.ROOT_DIR", tmp_path)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(HTTPException) as exc:
        get_llm_settings()
    assert exc.value.status_code == 503


def test_multi_tool_calls_both_receive_correlated_results(client, monkeypatch):
    captured = set_fake_model(monkeypatch, [
        {
            "content": None,
            "tool_calls": [
                make_call("get_order", '{"order_id":"ORD-1001"}', "call_one"),
                make_call("get_order", '{"order_id":"ORD-1002"}', "call_two"),
            ],
        },
        {"content": "已完成查询"},
    ])
    result = client.post("/ai/chat", json={"message": "查这两笔订单"})
    assert result.status_code == 200
    assert [x["ok"] for x in result.json()["tool_trace"]] == [True, False]
    messages = captured[1]
    assert messages[-2]["tool_call_id"] == "call_one"
    assert messages[-1]["tool_call_id"] == "call_two"
    assert json.loads(messages[-1]["content"]) == {"error": "not_found"}


def test_list_tickets_is_scoped_to_current_customer(client, monkeypatch):
    first = client.post(
        "/tickets", json={"order_id": "ORD-1001", "reason": "客户一的问题"},
        headers={"Idempotency-Key": "list-scope-001"},
    )
    second = client.post(
        "/tickets", json={"order_id": "ORD-1002", "reason": "客户二的问题"},
        headers={"Authorization": "Bearer demo-c002-token", "Idempotency-Key": "list-scope-002"},
    )
    assert first.status_code == second.status_code == 201
    captured = set_fake_model(monkeypatch, [
        {"content": None, "tool_calls": [make_call("list_tickets", '{"status":"open","limit":10}')]},
        {"content": "只有你的工单"},
    ])
    result = client.post("/ai/chat", json={"message": "列出我的工单"})
    assert result.status_code == 200
    returned = json.loads(captured[1][-1]["content"])["tickets"]
    assert [t["ticket_id"] for t in returned] == [first.json()["ticket_id"]]


def test_malformed_tool_call_returns_502_not_500(client, monkeypatch):
    set_fake_model(monkeypatch, [{"content": None, "tool_calls": [{"id": "x", "function": "not-a-dict"}]}])
    result = client.post("/ai/chat", json={"message": "查询订单"})
    assert result.status_code == 502
