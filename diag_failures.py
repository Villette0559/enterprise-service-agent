
from app.retrieval import search_documents

cases = [
    (
        "快递三天都没有动静了",
        "KB-DELIVERY#lost"
    ),
    (
        "订单迟迟不到货怎么申请人工帮助",
        "KB-DELIVERY#late"
    ),
    (
        "电器开不了机需要联系谁",
        "KB-DAMAGE#malfunction"
    ),
    (
        "顾客想补开增值税票应该怎么办",
        "KB-INVOICE#request"
    ),
]

for question, expected in cases:
    print("\n" + "=" * 60)
    print("问题：", question)
    print("标准文档：", expected)

    # 尽量不使用阈值过滤，观察原始排序
    all_hits = search_documents(
        question,
        top_k=5,
        strategy="dense",
        min_dense_cosine=0.0,
    )

    target = next(
        (
            (rank, hit["score"])
            for rank, hit in enumerate(all_hits, 1)
            if hit["source_id"] == expected
        ),
        None
    )

    print("正确文档排名及相似度：", target)

    print("Top 5：")
    for rank, hit in enumerate(all_hits[:5], 1):
        print(
            rank,
            hit["source_id"],
            round(hit["score"], 4)
        )

    # 对比原来的0.62阈值
    default_hits = search_documents(
        question,
        top_k=3,
        strategy="dense",
        min_dense_cosine=0.62,
    )

    print(
        "默认阈值返回：",
        [h["source_id"] for h in default_hits]
    )
