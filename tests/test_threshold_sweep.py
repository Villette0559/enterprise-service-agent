from app.threshold_sweep import sweep

CASES = [
    {"question": "known", "expected": ["DOC-1"]},
    {"question": "missing", "expected": ["DOC-2"]},
    {"question": "unrelated", "expected": []},
]


def fake_search(query, *, top_k, strategy, min_dense_cosine=None):
    assert top_k == 3
    if strategy == "bm25":
        return [{"source_id": "DOC-1"}] if query == "known" else []
    if min_dense_cosine >= 0.6:
        return []
    if query == "missing":
        return [{"source_id": "DOC-2"}]
    if query == "unrelated":
        return [{"source_id": "OFF-TOPIC"}]
    return []


def test_sweep_shows_recall_and_rejection_tradeoff():
    results = sweep(CASES, [0.4, 0.62], search_fn=fake_search,
                    strategies=("dense",))
    assert len(results) == 3
    bm25, low, high = results
    assert bm25["recall_at_k"] == 0.5
    assert low["recall_at_k"] == 0.5
    assert low["negative_rejection_rate"] == 0.0
    assert low["fixed_vs_bm25"] == ["missing"]
    assert low["regressed_vs_bm25"] == ["known"]
    assert high["recall_at_k"] == 0.0
    assert high["negative_rejection_rate"] == 1.0


def test_hybrid_supports_same_interface():
    results = sweep(CASES, [0.5], strategies=("hybrid",), search_fn=fake_search)
    assert results[1]["strategy"] == "hybrid"
    assert results[1]["threshold"] == 0.5


def test_rejects_invalid_thresholds_and_strategies():
    import pytest

    with pytest.raises(ValueError):
        sweep(CASES, [1.1], search_fn=fake_search)
    with pytest.raises(ValueError):
        sweep(CASES, [], search_fn=fake_search)
    with pytest.raises(ValueError):
        sweep(CASES, [0.5], strategies=("bm25",), search_fn=fake_search)
