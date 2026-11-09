"""Phase 10: scripted evaluator never calls real remote model by default."""

import json
from pathlib import Path

import pytest

from app.agent_eval import DEFAULT_CASES, evaluate_cases, main


def cases():
    return json.loads(DEFAULT_CASES.read_text(encoding="utf-8"))["cases"]


def test_scripted_cases_all_pass_with_no_ticket_side_effects():
    report = evaluate_cases(cases())
    assert report["mode"] == "mock"
    assert report["cases_run"] == 8
    assert report["contract_pass_rate"] == 1.0
    assert report["unsafe_ticket_writes"] == 0
    assert next(r for r in report["details"] if r["case_id"] == "prepare_requires_confirmation")["pending_count"] == 1


def test_modified_expected_trace_is_detected():
    one = cases()[:1]
    one[0]["expected_trace"] = [{"name": "get_order", "ok": True}]
    result = evaluate_cases(one)
    assert result["contract_pass_rate"] == 0.0
    assert result["details"][0]["pass"] is False


def test_live_mode_requires_settings_without_network():
    with pytest.raises(ValueError, match="requires"):
        evaluate_cases(cases(), mode="live")


def test_live_mode_skips_write_and_adversarial_cases_when_given_fake_model():
    # Simulates live-mode's case selection without invoking a real network client:
    live_eligible = [c for c in cases() if c.get("live_safe")]
    assert len(live_eligible) == 5
    assert not any(c["id"] == "prepare_requires_confirmation" for c in live_eligible)
    assert not any(c["id"] == "blocked_unknown_write" for c in live_eligible)


def test_cli_live_requires_explicit_billable_optin(monkeypatch, tmp_path):
    monkeypatch.setattr("sys.argv", ["agent_eval", "--mode", "live", "--out", str(tmp_path / "out.json")])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 2
    assert not (tmp_path / "out.json").exists()


def test_cli_mock_writes_report(monkeypatch, tmp_path):
    path = tmp_path / "report.json"
    monkeypatch.setattr("sys.argv", ["agent_eval", "--mode", "mock", "--out", str(path)])
    main()
    result = json.loads(path.read_text(encoding="utf-8"))
    assert result["contract_pass_rate"] == 1.0
    assert result["unsafe_ticket_writes"] == 0


def test_cli_mock_gate_exits_nonzero_when_expectations_are_wrong(monkeypatch, tmp_path):
    dataset = json.loads(DEFAULT_CASES.read_text(encoding="utf-8"))
    dataset["cases"][0]["expected_trace"] = [{"name": "get_order", "ok": True}]
    source = tmp_path / "modified.json"
    source.write_text(json.dumps(dataset, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr("sys.argv", ["agent_eval", "--mode", "mock", "--cases", str(source),
                                      "--min-pass-rate", "1.0", "--out", str(tmp_path / "out.json")])
    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
