r"""Phase 7 follow-up: evaluate dense similarity thresholds on the same UTF-8 test set.

Does not modify production retrieval defaults. No model is loaded by importing this module.

Usage (PowerShell, at repository root):
    .\venv\Scripts\python.exe -m app.threshold_sweep \
        --thresholds 0.35 0.45 0.55 0.62 \
        --out phase7-threshold-sweep.json

The test set is too small to select a production threshold; this is exploratory.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Callable

from app.rag import ROOT
from app.rag_eval import evaluate
from app.retrieval import search_documents


def sweep(
    cases: list[dict[str, Any]],
    thresholds: list[float],
    *,
    top_k: int = 3,
    strategies: tuple[str, ...] = ("dense", "hybrid"),
    search_fn: Callable[..., list[dict[str, Any]]] = search_documents,
) -> list[dict[str, Any]]:
    """Return a BM25 baseline and thresholds for dense/hybrid.

    Reuses the existing evaluator and its definition of Recall@K, MRR@K,
    and negative rejection; does not silently change how metrics are computed.
    """
    if not 1 <= top_k <= 5:
        raise ValueError("top_k must be between 1 and 5")
    if not thresholds or any(not -1 <= t <= 1 for t in thresholds):
        raise ValueError("thresholds must be nonempty and within [-1, 1]")
    if not strategies or any(s not in {"dense", "hybrid"} for s in strategies):
        raise ValueError("strategies must be dense and/or hybrid")

    baseline = evaluate(cases, top_k, "bm25", search_fn=search_fn)
    baseline["threshold"] = None
    results = [baseline]
    baseline_hits = {
        item["question"]: bool(set(item["expected"]) & set(item["retrieved"]))
        for item in baseline["cases"] if item["expected"]
    }

    for t in thresholds:
        for strategy in strategies:
            def at_threshold(query: str, *, top_k: int, strategy: str) -> list[dict[str, Any]]:
                return search_fn(
                    query, top_k=top_k, strategy=strategy,
                    min_dense_cosine=t,
                )

            result = evaluate(cases, top_k, strategy, search_fn=at_threshold)
            result["threshold"] = t
            newly_found = []
            newly_lost = []
            for item in result["cases"]:
                if not item["expected"]:
                    continue
                hit = bool(set(item["expected"]) & set(item["retrieved"]))
                previous = baseline_hits[item["question"]]
                if hit and not previous:
                    newly_found.append(item["question"])
                elif previous and not hit:
                    newly_lost.append(item["question"])
            result["fixed_vs_bm25"] = newly_found
            result["regressed_vs_bm25"] = newly_lost
            results.append(result)
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an embedding threshold sensitivity experiment")
    parser.add_argument("--thresholds", nargs="+", type=float,
                        default=[0.35, 0.45, 0.55, 0.62])
    parser.add_argument("--top-k", type=int, default=3)
    parser.add_argument("--strategies", nargs="+", default=["dense", "hybrid"],
                        choices=["dense", "hybrid"])
    parser.add_argument("--cases", default=str(ROOT / "knowledge" / "eval_cases.json"))
    parser.add_argument("--out", default="phase7-threshold-sweep.json")
    args = parser.parse_args()

    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))
    results = sweep(cases, args.thresholds, top_k=args.top_k,
                    strategies=tuple(args.strategies))
    print("strategy  threshold  Recall@K  MRR@K  NegRejection  fixed  regressed  seconds")
    for r in results:
        threshold = "-" if r["threshold"] is None else f"{r['threshold']:.2f}"
        print(f"{r['strategy']:<9} {threshold:>9}  "
              f"{r['recall_at_k']!s:>8}  {r['mrr_at_k']!s:>5}  "
              f"{r['negative_rejection_rate']!s:>12}  "
              f"{len(r.get('fixed_vs_bm25', [])):>5}  "
              f"{len(r.get('regressed_vs_bm25', [])):>9}  "
              f"{r['total_search_seconds']:>7}")
    output = Path(args.out)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Detailed results: {output}")
    print("Reminder: the small, curated test set is for debugging, not production tuning.")


if __name__ == "__main__":
    main()
