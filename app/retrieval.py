"""第七阶段：真实中文文本Embedding、BM25/向量融合与Cross-Encoder重排。

注意：外部模型采用懒加载。原有BM25不依赖FastEmbed；测试通过注入假模型
验证检索逻辑，不声称离线假模型的数值是真实模型表现。
"""
from __future__ import annotations

from functools import lru_cache
from math import sqrt
from typing import Any, Literal

from app.rag import load_chunks, search_knowledge

Strategy = Literal["bm25", "dense", "hybrid", "hybrid_rerank"]
EMBEDDING_MODEL = "BAAI/bge-small-zh-v1.5"
RERANK_MODEL = "BAAI/bge-reranker-base"
MIN_DENSE_COSINE = 0.62  # 教学初值，必须用含负例的验证集校准
RRF_K = 60
CANDIDATES = 10


class RetrievalSetupError(RuntimeError):
    """依赖/模型不可用，不应偷偷退回BM25伪装成向量检索。"""


@lru_cache(maxsize=1)
def get_embedder():
    try:
        from fastembed import TextEmbedding
    except ImportError as exc:
        raise RetrievalSetupError("需要安装可选依赖：python -m pip install -r requirements-rag.txt") from exc
    try:
        return TextEmbedding(model_name=EMBEDDING_MODEL)
    except Exception as exc:
        raise RetrievalSetupError("中文Embedding模型加载失败：检查首次下载网络和本机磁盘空间") from exc


@lru_cache(maxsize=1)
def get_reranker():
    try:
        from fastembed.rerank.cross_encoder import TextCrossEncoder
    except ImportError as exc:
        raise RetrievalSetupError("需要安装可选依赖：python -m pip install -r requirements-rag.txt") from exc
    try:
        return TextCrossEncoder(model_name=RERANK_MODEL)
    except Exception as exc:
        raise RetrievalSetupError("中文Reranker模型加载失败：首次下载约1GB权重；可先使用hybrid") from exc


def _text(hit: dict[str, Any]) -> str:
    return f"{hit['title']} {hit['heading']} {hit['content']}"


def _unit(vector: Any) -> tuple[float, ...]:
    values = tuple(float(x) for x in vector)
    norm = sqrt(sum(x*x for x in values))
    return tuple(x / norm for x in values) if norm else tuple(0.0 for _ in values)


@lru_cache(maxsize=3)
def _cached_document_vectors(texts: tuple[str, ...]) -> tuple[tuple[float, ...], ...]:
    # FastEmbed的embed()返回generator；先完整消费再缓存，避免每次重复计算整份文档。
    return tuple(_unit(v) for v in get_embedder().embed(list(texts)))


def _dense_candidates(query: str, *, embedder: Any | None, min_similarity: float) -> list[dict[str, Any]]:
    chunks = load_chunks()
    if not chunks:
        return []
    texts = tuple(_text(c) for c in chunks)
    try:
        if embedder is None:
            model = get_embedder()
            document_vectors = _cached_document_vectors(texts)
        else:
            model = embedder
            document_vectors = tuple(_unit(v) for v in model.embed(list(texts)))
        # FastEmbed对query提供query_embed；这与文档embed分开，避免混淆检索指令。
        qvec = _unit(next(iter(model.query_embed(query))))
    except RetrievalSetupError:
        raise
    except Exception as exc:
        raise RetrievalSetupError("Embedding推理失败，请检查模型安装和输入数据") from exc
    if len(document_vectors) != len(chunks):
        raise RetrievalSetupError("Embedding模型返回的向量数量与知识片段数量不匹配")
    hits: list[dict[str, Any]] = []
    for chunk, dvec in zip(chunks, document_vectors):
        if len(qvec) != len(dvec):
            raise RetrievalSetupError("Embedding查询向量与文档向量维度不一致")
        cosine = sum(a*b for a, b in zip(qvec, dvec))
        if cosine >= min_similarity:
            hits.append({**chunk, "score": round(cosine, 6)})
    hits.sort(key=lambda x: (-x["score"], x["source_id"]))
    return hits[:CANDIDATES]


def search_documents(
    query: str,
    top_k: int = 3,
    strategy: Strategy = "bm25",
    *,
    embedder: Any | None = None,
    reranker: Any | None = None,
    min_dense_cosine: float = MIN_DENSE_COSINE,
) -> list[dict[str, Any]]:
    """统一检索入口；四条策略返回相同的证据字段。

    score的尺度因策略不同不可直接比较；基线的BM25分数不变。
    """
    if not 1 <= top_k <= 5:
        raise ValueError("top_k需在1~5之间")
    if strategy not in ("bm25", "dense", "hybrid", "hybrid_rerank"):
        raise ValueError("不支持的检索策略")
    if not -1 <= min_dense_cosine <= 1:
        raise ValueError("min_dense_cosine需在-1~1之间")
    query = query[:300].strip()
    if not query:
        return []
    if strategy == "bm25":
        return search_knowledge(query, top_k)

    dense = _dense_candidates(query, embedder=embedder, min_similarity=min_dense_cosine)
    if strategy == "dense":
        return dense[:top_k]

    sparse = search_knowledge(query, top_k=5)
    by_id: dict[str, dict[str, Any]] = {h["source_id"]: h for h in sparse + dense}
    rrf: dict[str, float] = {sid: 0.0 for sid in by_id}
    for ranked_hits in (sparse, dense):
        for rank, h in enumerate(ranked_hits, start=1):
            rrf[h["source_id"]] += 1.0 / (RRF_K + rank)
    candidates = [
        {**by_id[sid], "score": round(fused_score, 8)}
        for sid, fused_score in sorted(rrf.items(), key=lambda x: (-x[1], x[0]))
    ][:CANDIDATES]
    if strategy == "hybrid":
        return candidates[:top_k]
    if not candidates:
        return []

    try:
        model = reranker if reranker is not None else get_reranker()
        scores = list(model.rerank(query, [_text(h) for h in candidates]))
    except RetrievalSetupError:
        raise
    except Exception as exc:
        raise RetrievalSetupError("Reranker推理失败，请检查模型是否完整下载") from exc
    if len(scores) != len(candidates):
        raise RetrievalSetupError("Reranker得分数量与候选数量不匹配")
    reordered = [{**hit, "score": round(float(score), 6)} for hit, score in zip(candidates, scores)]
    reordered.sort(key=lambda h: (-h["score"], h["source_id"]))
    return reordered[:top_k]
