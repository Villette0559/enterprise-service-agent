from app.eval_summary import summarize


def test_summary_calculates_real_delta_not_fake_numbers():
    data = [
        {
            "strategy": "bm25", "recall_at_k": 0.5, "hit_at_k": 0.5, "mrr_at_k": 0.25,
            "negative_rejection_rate": 1.0, "total_search_seconds": 0.2,
            "cases": [
                {"question": "q1", "expected": ["a"], "retrieved": ["x"]},
                {"question": "q2", "expected": ["b"], "retrieved": ["b"]},
            ],
        },
        {
            "strategy": "hybrid", "recall_at_k": 1.0, "hit_at_k": 1.0, "mrr_at_k": 0.75,
            "negative_rejection_rate": 0.5, "total_search_seconds": 2,
            "cases": [
                {"question": "q1", "expected": ["a"], "retrieved": ["a"]},
                {"question": "q2", "expected": ["b"], "retrieved": ["b"]},
            ],
        },
    ]
    text = summarize(data)
    assert "recall_at_k +50.00百分点" in text
    assert "挽回1题，退步0题" in text
    assert "+ 挽回: q1" in text


def test_summary_rejects_missing_strategies():
    try:
        summarize([])
    except ValueError:
        pass
    else:
        raise AssertionError("空报告应该报错")
