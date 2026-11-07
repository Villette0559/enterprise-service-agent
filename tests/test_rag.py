"""阶段6：离线检索、证据引用与Agent工具测试。"""

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from app.auth import DEMO_TOKENS
from app.llm_client import LLMSettings, call_chat_completion, get_llm_settings
from app.main import app
from app.rag import grounded_answer, load_chunks, search_knowledge
from app.rag_eval import evaluate
from app.agent import _call_business_tool
from app.database import make_sqlite_engine
from sqlalchemy.orm import Session
from app.models import Base
from app.seed import seed_demo_orders


@pytest.fixture
def client():
    app.dependency_overrides[get_llm_settings] = lambda: LLMSettings(
        api_key="FAKE", base_url="https://example.test", model="mock"
    )
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()


AUTH = {"Authorization": "Bearer demo-c001-token"}


def test_knowledge_has_stable_unique_sources():
    chunks = load_chunks()
    assert len(chunks) >= 12
    assert len({c["source_id"] for c in chunks}) == len(chunks)
    assert all(c["version"] == "DEMO-2026-11" for c in chunks)


def test_late_delivery_retrieval():
    hits = search_knowledge("物流超时超过承诺送达日期怎么办？")
    assert hits
    assert "KB-DELIVERY#late" in [x["source_id"] for x in hits]


def test_no_evidence_for_unrelated_question():
    assert search_knowledge("量子纠缠卫星的轨道参数如何测定") == []


def test_topk_limit_and_validation():
    assert len(search_knowledge("如何申请售后工单", top_k=1)) <= 1
    with pytest.raises(ValueError):
        search_knowledge("发票", top_k=0)


def test_eval_has_expected_sections():
    from app.rag import ROOT
    cases = json.loads((ROOT / "knowledge" / "eval_cases.json").read_text(encoding="utf-8"))
    stats = evaluate(cases, top_k=3)
    assert stats["positive_cases"] == 21
    assert stats["negative_cases"] == 2
    assert stats["recall_at_k"] is not None
    assert stats["mrr_at_k"] is not None


def test_knowledge_search_requires_auth(client):
    res = client.get("/ai/knowledge/search", params={"q": "物流超时"})
    assert res.status_code == 401


def test_knowledge_search_endpoint(client):
    res = client.get("/ai/knowledge/search", params={"q": "物流超时"}, headers=AUTH)
    assert res.status_code == 200
    assert res.json()
    assert "source_id" in res.json()[0]


def test_knowledge_search_rejects_bad_topk(client):
    res = client.get("/ai/knowledge/search", params={"q": "发票", "top_k": 7}, headers=AUTH)
    assert res.status_code == 422


def test_knowledge_answer_has_verified_citation(client, monkeypatch):
    import app.llm_client as llm
    # ai_routes 引用函数是在请求期间导入，patch原模块即可。
    monkeypatch.setattr(llm, "call_chat_completion", lambda settings, messages, tools: {
        "content": "如果超过承诺日期未签收，先核验物流轨迹，再提交售后工单。[KB-DELIVERY#late]"
    })
    response = client.post("/ai/knowledge/ask", json={"question": "物流超时超过承诺送达日期怎么办？"}, headers=AUTH)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["has_evidence"] is True
    assert "KB-DELIVERY#late" in body["citations"]
    assert all(s["source_id"] in body["citations"] for s in body["sources"])


def test_bad_model_citation_fails_closed(client, monkeypatch):
    import app.llm_client as llm
    monkeypatch.setattr(llm, "call_chat_completion", lambda *_: {"content": "我保证退款。[KB-FAKE#madeup]"})
    body = client.post("/ai/knowledge/ask", json={"question": "物流超时超过承诺送达日期怎么办？"}, headers=AUTH).json()
    assert body["has_evidence"] is False
    assert body["citations"] == []
    assert "保证退款" not in body["answer"]


def test_no_retrieval_means_no_llm_call(client, monkeypatch):
    import app.llm_client as llm
    monkeypatch.setattr(llm, "call_chat_completion", lambda *_: (_ for _ in ()).throw(AssertionError("不应调用LLM")))
    body = client.post("/ai/knowledge/ask", json={"question": "量子纠缠卫星的轨道参数如何测定"}, headers=AUTH).json()
    assert body["has_evidence"] is False
    assert body["sources"] == []


def test_agent_search_policy_tool_without_database_writes(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'rag.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        seed_demo_orders(session)
        result = _call_business_tool(session, DEMO_TOKENS["demo-c001-token"], "search_policy", json.dumps({"question": "电子发票怎么申请"}, ensure_ascii=False))
        assert "hits" in result and result["hits"]
    engine.dispose()


def test_agent_search_policy_rejects_bad_args(tmp_path):
    engine = make_sqlite_engine(f"sqlite:///{(tmp_path / 'rag2.db').as_posix()}")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        result = _call_business_tool(session, DEMO_TOKENS["demo-c001-token"], "search_policy", '{"question":"x","top_k":10}')
        assert result == {"error": "invalid_arguments"}
    engine.dispose()


def test_http_chat_without_tools_does_not_send_tool_choice():
    captured = {}
    def response(request):
        captured.update(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"content": "test"}}]})
    with httpx.Client(transport=httpx.MockTransport(response)) as client:
        msg = call_chat_completion(LLMSettings("key", "https://example.test", "test"), [{"role": "user", "content": "你好"}], [], client=client)
    assert msg["content"] == "test"
    assert "tools" not in captured
    assert "tool_choice" not in captured


def test_grounded_answer_requires_citation():
    hits = search_knowledge("物流超时超过承诺送达日期怎么办？")
    result = grounded_answer("物流超时", hits, lambda _: {"content": "可以直接退款"})
    assert result["has_evidence"] is False


def test_ai_chat_can_call_policy_tool(client, monkeypatch):
    import app.agent as agent
    seen = []
    responses = iter([
        {"content": None, "tool_calls": [{
            "id": "policy_1", "type": "function",
            "function": {"name": "search_policy", "arguments": json.dumps({"question": "如何申请电子发票"}, ensure_ascii=False)},
        }]},
        {"content": "申请电子发票需要订单编号和开票抬头。[KB-INVOICE#request]"},
    ])

    def fake_completion(settings, messages, tools):
        seen.append(messages)
        return next(responses)

    monkeypatch.setattr(agent, "call_chat_completion", fake_completion)
    result = client.post("/ai/chat", json={"message": "电子发票怎么申请"}, headers=AUTH)
    assert result.status_code == 200, result.text
    assert result.json()["tool_trace"] == [{"name": "search_policy", "ok": True}]
    tool_result = json.loads(seen[1][-1]["content"])
    assert any(h["source_id"] == "KB-INVOICE#request" for h in tool_result["hits"])
