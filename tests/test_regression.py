import json
import sys

import pytest

from taxcalcbench_pe import regression
from taxcalcbench_pe.regression import check_grid, check_matches, match_count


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
    matches.write_text(json.dumps({"invented-case": ["9", "11"]}))
    monkeypatch.setattr(regression, "MATCHED_LINES", matches)
    monkeypatch.setattr(sys, "argv", ["regression", str(report), str(report)])
    with pytest.raises(SystemExit) as exc:
        regression.main()
    assert str(exc.value) == "Committed baseline failed to reproduce 2 saved matches"
