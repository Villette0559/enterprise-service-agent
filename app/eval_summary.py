"""读取Phase7生成的真实检索评测JSON，汇总指标和策略失败案例。无须下载模型。"""
import argparse
import json
from pathlib import Path
from typing import Any


def _fmt(value: Any) -> str:
    if isinstance(value, (int, float)):
        return f"{value * 100:.2f}%"
    return "N/A"


def _hit(case: dict[str, Any]) -> bool:
    return bool(set(case.get("expected", [])) & set(case.get("retrieved", [])))


def summarize(results: list[dict[str, Any]]) -> str:
    if not results:
        raise ValueError("评测文件为空")
    if not all(isinstance(x, dict) and isinstance(x.get("strategy"), str) for x in results):
        raise ValueError("期望Phase7的策略结果列表")

    by_strategy = {r["strategy"]: r for r in results}
    names = [r["strategy"] for r in results]
    lines = ["Phase7 本机实际评测摘要（单位：比例；用同一批样本比较）", ""]
    lines.append(f"{'策略':<18} {'Recall@K':>10} {'Hit@K':>10} {'MRR@K':>10} {'拒答率':>10} {'总耗时(s)':>12}")
    for r in results:
        lines.append(
            f"{r['strategy']:<18} {_fmt(r.get('recall_at_k')):>10} "
            f"{_fmt(r.get('hit_at_k')):>10} {_fmt(r.get('mrr_at_k')):>10} "
            f"{_fmt(r.get('negative_rejection_rate')):>10} {str(r.get('total_search_seconds', 'N/A')):>12}"
        )
    if "bm25" in by_strategy:
        base = by_strategy["bm25"]
        lines.extend(["", "与BM25相比："])
        for name in names:
            if name == "bm25":
                continue
            r = by_strategy[name]
            deltas = []
            for key in ("recall_at_k", "mrr_at_k"):
                a, b = r.get(key), base.get(key)
                if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                    deltas.append(f"{key} {100*(a-b):+.2f}百分点")
            lines.append(f"  {name}: " + (" / ".join(deltas) if deltas else "暂无可比指标"))

    # 同一问题根据字段(question)关联；修改过评测集时不能跨不同题集强行对比。
    case_sets: dict[str, dict[str, dict[str, Any]]] = {}
    for name, r in by_strategy.items():
        case_sets[name] = {x["question"]: x for x in r.get("cases", []) if isinstance(x, dict) and "question" in x}
    if "bm25" in by_strategy:
        b_cases = case_sets["bm25"]
        for name in names:
            if name != "bm25" and set(b_cases) != set(case_sets[name]):
                lines.append(f"警告：{name}和BM25的题目集合不同，不应直接把总体指标差异当成策略效果。")
        for name in names:
            if name == "bm25":
                continue
            target = case_sets[name]
            rescued = [q for q, c in b_cases.items() if c.get("expected") and not _hit(c) and q in target and _hit(target[q])]
            regressed = [q for q, c in b_cases.items() if c.get("expected") and _hit(c) and q in target and not _hit(target[q])]
            lines.append(f"\n{name}: 相比BM25挽回{len(rescued)}题，退步{len(regressed)}题（按Top-K是否命中计算）")
            for q in rescued[:3]:
                lines.append(f"  + 挽回: {q}")
            for q in regressed[:3]:
                lines.append(f"  - 退步: {q}")

    lines.append("\n注意：总耗时可能包含首次模型下载/加载和缓存预热；不要把它当成生产P95延迟。")
    lines.append("小规模、自编题集不能代表真实线上准确率；负例数量过少时拒答率不稳定。")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="对Phase7真实评测结果做差值与失败案例分析")
    parser.add_argument("file", help="phase7-comparison*.json的路径")
    args = parser.parse_args()
    data = json.loads(Path(args.file).read_text(encoding="utf-8"))
    print(summarize(data))


if __name__ == "__main__":
    main()
