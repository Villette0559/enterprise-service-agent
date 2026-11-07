"""阶段7：不下载模型，使用可控向量/重排评分检验融合与评测逻辑。"""
import json
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.rag import load_chunks
from app.rag_eval import evaluate
from app.retrieval import RetrievalSetupError, search_documents
import app.retrieval as retr

AUTH = {"Authorization": "Bearer demo-c001-token"}


class FakeEmbedder:
    """这个假的向量模型仅用于测试程序逻辑，不是语义Embedding评测。"""
    def embed(self, texts):
        for text in texts:
            if "发票" in text:
                yield [1.0, 0.0]
            elif "物流" in text:
                yield [0.0, 1.0]
            else:
                yield [0.1, 0.1]

    def query_embed(self, query):
        if "发票" in query or "税票" in query:
            yield [1.0, 0.0]
        else:
            yield [0.0, 1.0]


class FakeReranker:
    def rerank(self, query, docs):
        return (10.0 if "修改发票抬头" in doc else 0.1 for doc in docs)


def test_dense_returns_real_corpus_fields_with_injected_vectors():
    hits = search_documents("想补开增值税票", strategy="dense", embedder=FakeEmbedder())
    assert hits
    assert hits[0]["source_id"].startswith("KB-INVOICE#")
    assert all(set(("source_id", "title", "heading", "content", "score", "version")) <= set(h) for h in hits)


def test_dense_cosine_threshold_can_reject_all():
    # 通过给定不可能达到的相似度阈值来测试校验行为，避免把负例准确率伪造出来。
    with pytest.raises(ValueError):
        search_documents("发票", strategy="dense", embedder=FakeEmbedder(), min_dense_cosine=2.0)


def test_hybrid_rrf_is_sorted_and_unique():
    hits = search_documents("我要开电子发票", strategy="hybrid", embedder=FakeEmbedder(), top_k=5)
    assert hits
    assert len({h["source_id"] for h in hits}) == len(hits)
    assert [h["score"] for h in hits] == sorted((h["score"] for h in hits), reverse=True)


def test_reranker_is_pairwise_and_reorders_candidates():
    hits = search_documents("修改发票抬头", strategy="hybrid_rerank", embedder=FakeEmbedder(), reranker=FakeReranker())
    assert hits[0]["source_id"] == "KB-INVOICE#change"
    assert hits[0]["score"] == 10.0


def test_bm25_backwards_compatible():
    from app.rag import search_knowledge
    question = "物流超时超过承诺送达日期怎么办？"
    assert search_documents(question) == search_knowledge(question)


def test_evaluate_strategy_and_scores_via_injection():
    from app.rag import ROOT
    cases = json.loads((ROOT / "knowledge" / "eval_cases.json").read_text(encoding="utf-8"))
    result = evaluate(cases, strategy="dense", search_fn=lambda q, top_k, strategy: search_documents(q, top_k, strategy, embedder=FakeEmbedder()))
    assert result["strategy"] == "dense"
    assert result["positive_cases"] == 21
    assert "hit_at_k" in result
    assert len(result["cases"]) == len(cases)


def test_missing_model_not_silently_replaced_by_bm25(monkeypatch):
    retr._cached_document_vectors.cache_clear()
    def missing():
        raise RetrievalSetupError("测试：缺少模型")
    monkeypatch.setattr(retr, "get_embedder", missing)
    with pytest.raises(RetrievalSetupError, match="缺少模型"):
        search_documents("物流超时", strategy="dense")
    assert search_documents("物流超时", strategy="bm25")


def test_new_search_api_supports_strategy_bm25():
    with TestClient(app) as client:
        resp = client.get("/ai/knowledge/search", headers=AUTH, params={"q": "电子发票", "strategy": "bm25"})
        assert resp.status_code == 200
        assert resp.json()
        bad = client.get("/ai/knowledge/search", headers=AUTH, params={"q": "电子发票", "strategy": "arbitrary"})
        assert bad.status_code == 422


def test_api_reports_embedding_unavailable(monkeypatch):
    def fail(*args, **kwargs):
        raise RetrievalSetupError("测试缺少embedding")
    import app.ai_routes as ar
    monkeypatch.setattr(ar, "search_documents", fail)
    with TestClient(app) as client:
        resp = client.get("/ai/knowledge/search", headers=AUTH, params={"q": "电子发票", "strategy": "dense"})
        assert resp.status_code == 503
        assert "embedding" in resp.text


def test_rag_ask_accepts_strategy_bm25(monkeypatch):
    import app.llm_client as llm
    monkeypatch.setattr(llm, "call_chat_completion", lambda *args, **kwargs: {"content": "按知识库流程处理。[KB-DELIVERY#late]"})
    from app.llm_client import LLMSettings, get_llm_settings
    app.dependency_overrides[get_llm_settings] = lambda: LLMSettings("fake", "https://example.test", "mock")
    try:
        with TestClient(app) as client:
            resp = client.post("/ai/knowledge/ask", headers=AUTH, json={"question": "物流超时超过承诺送达日期怎么办？", "strategy": "bm25"})
            assert resp.status_code == 200, resp.text
            assert resp.json()["has_evidence"]
    finally:
        app.dependency_overrides.pop(get_llm_settings, None)
