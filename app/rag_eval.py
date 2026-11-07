"""检索A/B评测：统一题集比较bm25/dense/hybrid/hybrid_rerank。

python -m app.rag_eval --strategies bm25 dense hybrid
python -m app.rag_eval --strategies bm25 dense hybrid hybrid_rerank --out phase7-results.json
注意：真实模型首次需要联网下载；测试桩的结果不能充当简历指标。
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from time import perf_counter
from typing import Any, Callable

from app.rag import ROOT
from app.retrieval import Strategy, search_documents


def evaluate(
    cases: list[dict[str, Any]],
    top_k: int = 3,
    strategy: Strategy = "bm25",
    *,
    search_fn: Callable[..., list[dict[str, Any]]] = search_documents,
) -> dict[str, Any]:
    positives = [c for c in cases if c["expected"]]
    negatives = [c for c in cases if not c["expected"]]
    recall_total = 0.0
    reciprocal_rank = 0.0
    hits_at_k = 0
    false_positive = 0
    details: list[dict[str, Any]] = []
    began = perf_counter()
    for case in cases:
        hits = search_fn(case["question"], top_k=top_k, strategy=strategy)
        retrieved = [h["source_id"] for h in hits]
        expected = set(case["expected"])
        if expected:
            matched = expected.intersection(retrieved)
            recall_total += len(matched) / len(expected)
            hits_at_k += bool(matched)
            ranks = [retrieved.index(source) + 1 for source in matched]
            reciprocal_rank += 1 / min(ranks) if ranks else 0.0
        elif retrieved:
            false_positive += 1
        details.append({
            "question": case["question"], "expected": case["expected"],
            "retrieved": retrieved,
            "top1_hit": bool(expected and retrieved and retrieved[0] in expected),
        })
    elapsed = perf_counter() - began
    return {
        "strategy": strategy,
        "metric_notes": "同一问题集正例检索Recall@K/Hit@K/MRR；负例拒答率仅衡量检索返回是否为空。不同策略的score不能直接比。",
        "top_k": top_k,
        "positive_cases": len(positives),
        "negative_cases": len(negatives),
        "recall_at_k": round(recall_total / len(positives), 4) if positives else None,
        "hit_at_k": round(hits_at_k / len(positives), 4) if positives else None,
        "mrr_at_k": round(reciprocal_rank / len(positives), 4) if positives else None,
        "negative_rejection_rate": round((len(negatives) - false_positive) / len(negatives), 4) if negatives else None,
        "total_search_seconds": round(elapsed, 3),
        "cases": details,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="第七阶段RAG检索策略对比（真实模型首次需要联网下载）")
    parser.add_argument("--top-k", type=int, default=3, choices=range(1, 6))
    parser.add_argument("--cases", default=str(ROOT / "knowledge" / "eval_cases.json"))
    parser.add_argument("--strategies", nargs="+", choices=["bm25", "dense", "hybrid", "hybrid_rerank"], default=["bm25"])
    parser.add_argument("--out", help="选填：将详细结果保存为JSON文件")
    args = parser.parse_args()
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = [evaluate(cases, args.top_k, strategy) for strategy in args.strategies]
    print("策略              Recall@K Hit@K   MRR@K   负例拒答  总耗时(s)")
    for r in results:
        print(f"{r['strategy']:<18}{r['recall_at_k']!s:<9}{r['hit_at_k']!s:<8}{r['mrr_at_k']!s:<8}{r['negative_rejection_rate']!s:<10}{r['total_search_seconds']}")
    if args.out:
        path = Path(args.out)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"详细结果已保存：{path}")


if __name__ == "__main__":
    main()
