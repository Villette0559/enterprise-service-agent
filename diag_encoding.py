from app.retrieval import search_documents

question = "申请电子发票需要哪些材料"

for threshold in [0.62, 0.50, 0.40, 0.0]:
    hits = search_documents(
        question,
        top_k=3,
        strategy="dense",
        min_dense_cosine=threshold,
    )

    print(f"\nThreshold: {threshold}")

    for hit in hits:
        print(
            hit["source_id"],
            round(hit["score"], 4)
        )