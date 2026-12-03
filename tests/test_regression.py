import json
import sys
from pathlib import Path

import pytest

from taxcalcbench_pe import corpus, regression
from taxcalcbench_pe.regression import (
    check_grid,
    check_matches,
    load_matched_lines,
    match_count,
)


@pytest.fixture(autouse=True)
def ignore_pinned_transitions(monkeypatch):
    monkeypatch.setattr(regression, "ALLOWED_STATUS_TRANSITIONS", ())


@pytest.fixture
def listed_transition(monkeypatch):
    monkeypatch.setattr(
        regression,
        "ALLOWED_STATUS_TRANSITIONS",
        (("a", "9", "input_or_key_limitation", "exact"),),
    )
    before = row("9", "input_or_key_limitation", 1, model_rounded=1)
    return before, before | {"status": "exact"}


def test_gains_cannot_offset_lost_or_newly_excluded_cells():
    baseline = {"a": ["1a", "11"], "b": ["11"]}
    rows = [
        {"case": "a", "line": "1a", "status": "exact"},
        {"case": "a", "line": "11", "status": "input_or_key_limitation"},
        {"case": "b", "line": "12", "status": "exact"},
    ]
    assert check_matches(rows, baseline) == ["a, line 11", "b, line 11"]


def row(line, status, reference, *, case="a", model_rounded=None, limitations=()):
    return {
        "case": case,
        "line": line,
        "status": status,
        "reference": reference,
        "model_rounded": model_rounded,
        "limitations": limitations,
    }


def test_full_grid_checks_unsupported_cells_and_changed_or_omitted_reference_values():
    baseline = [
        row("1a", "exact", 1),
        row("15", "different", 2),
        row("24", "input_or_key_limitation", 3),
        row("32", "unsupported", 4),
        row("35a", "unsupported", 0),
    ]
    actual = [
        row("1a", "exact", 1),
        row("15", "different", 5),
        row("24", "absent_reference", None),
        row("35a", "unsupported", None),
        row("37", "unsupported", 0),
    ]
    assert check_grid(actual, baseline) == [
        "a, line 32: missing cell",
        "a, line 37: unexpected cell",
        "a, line 15: reference amount changed",
        "a, line 24: reference amount changed",
        "a, line 24: expected input_or_key_limitation, got absent_reference",
        "a, line 35a: reference amount changed",
    ]


def test_listed_status_transition_passes(listed_transition):
    before, after = listed_transition
    assert check_grid([after], [before]) == []


@pytest.mark.parametrize(
    ("before_status", "after_status", "failure"),
    [
        (
            "input_or_key_limitation",
            "different",
            "expected exact, got different",
        ),
        (
            "input_or_key_limitation",
            "input_or_key_limitation",
            "expected exact, got input_or_key_limitation",
        ),
        (
            "unsupported",
            "exact",
            "expected baseline input_or_key_limitation, got unsupported",
        ),
    ],
)
def test_wrong_listed_status_transition_fails(
    listed_transition, before_status, after_status, failure
):
    before, after = listed_transition
    assert check_grid(
        [after | {"status": after_status}], [before | {"status": before_status}]
    ) == [f"a, line 9: {failure}"]


def test_unlisted_status_transition_fails(listed_transition):
    before, after = listed_transition
    unlisted_before = before | {"line": "11"}
    unlisted_after = after | {"line": "11"}
    assert check_grid([after, unlisted_after], [before, unlisted_before]) == [
        "a, line 11: expected input_or_key_limitation, got exact"
    ]


@pytest.mark.parametrize(
    ("field", "failure"),
    [("model_rounded", "rounded model amount"), ("reference", "reference amount")],
)
def test_listed_status_transition_with_amount_change_fails(
    listed_transition, field, failure
):
    before, after = listed_transition
    assert check_grid([after | {field: 2}], [before]) == [
        f"a, line 9: {failure} changed"
    ]


def test_listed_status_transition_cannot_be_missing_from_both_grids(listed_transition):
    cell = row("11", "exact", 1, model_rounded=1)
    assert check_grid([cell], [cell]) == [
        "a, line 9: expected transition cell missing from both grids"
    ]


def test_rejects_duplicate_cells():
    cell = row("25d", "unsupported", 0)
    with pytest.raises(ValueError, match="Duplicate comparison cell"):
        check_grid([cell, cell], [cell])
    with pytest.raises(ValueError, match="Duplicate baseline cell"):
        check_grid([cell], [cell, cell])


def test_match_count_uses_only_explicit_scored_statuses():
    rows = [
        row("9", "exact", 1),
        row("11", "different", 2),
        row("12", "absent_reference", None),
        row("24", "input_or_key_limitation", 3),
        row("26", "unsupported", 4),
    ]
    assert match_count(rows) == "1/2"


@pytest.mark.parametrize(
    ("status", "reference", "old", "new"),
    [
        ("different", 1, 2, 500),
        ("absent_reference", None, 0, 100),
    ],
)
def test_rounded_amount_drift_fails_even_when_status_is_unchanged(
    status, reference, old, new
):
    before = row("9", status, reference, model_rounded=old)
    after = before | {"model_rounded": new}
    assert check_grid([after], [before]) == ["a, line 9: rounded model amount changed"]


def test_cli_baseline_failure_reports_count_without_cell_identifiers(
    tmp_path, monkeypatch
):
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"corpus_commit": "invented", "rows": []}))
    matches = tmp_path / "matches.json"
    matches.write_text(
        json.dumps(
            {
                "evaluation_only": {
                    "notice": corpus.EVALUATION_NOTICE,
                    "canaries": list(corpus.EVALUATION_CANARIES),
                },
                "matches": {"invented-case": ["9", "11"]},
            }
        )
    )
    monkeypatch.setattr(regression, "MATCHED_LINES", matches)
    monkeypatch.setattr(sys, "argv", ["regression", str(report), str(report)])
    with pytest.raises(SystemExit) as exc:
        regression.main()
    assert str(exc.value) == "Committed baseline failed to reproduce 2 saved matches"


def test_committed_matched_lines_carries_evaluation_markers():
    payload = json.loads(regression.MATCHED_LINES.read_text())
    assert payload["evaluation_only"] == {
        "notice": corpus.EVALUATION_NOTICE,
        "canaries": list(corpus.EVALUATION_CANARIES),
    }
    matches = load_matched_lines()
    assert len(matches) == 49
    assert sum(len(lines) for lines in matches.values()) == 226


@pytest.mark.parametrize(
    "payload",
    [
        {"a": ["1a"]},
        {
            "evaluation_only": {"notice": corpus.EVALUATION_NOTICE, "canaries": []},
            "matches": {"a": ["1a"]},
        },
        {
            "evaluation_only": {
                "notice": corpus.EVALUATION_NOTICE,
                "canaries": list(corpus.EVALUATION_CANARIES),
            },
            "matches": {},
        },
    ],
)
def test_load_matched_lines_requires_evaluation_markers_and_matches(tmp_path, payload):
    path = tmp_path / "matched_lines.json"
    path.write_text(json.dumps(payload))
    with pytest.raises(ValueError):
        load_matched_lines(path)


def test_ci_keeps_no_ty24_runner_output():
    workflow = (
        Path(__file__).parents[1] / ".github" / "workflows" / "compare.yml"
    ).read_text()
    job = workflow[workflow.index("compare:") : workflow.index("compare-ty25:")]
    assert job.count(">/dev/null 2>&1") == 2
