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
    assert check_grid(actual, baseline, social_security_cases=set()) == [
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
        check_grid([cell, cell], [cell], social_security_cases=set())
    with pytest.raises(ValueError, match="Duplicate baseline cell"):
        check_grid([cell], [cell, cell], social_security_cases=set())


def test_accepts_only_the_documented_scoring_changes():
    old = [
        row(
            "9",
            "input_or_key_limitation",
            1,
            model_rounded=1,
            limitations=["student loan: conflict"],
        ),
        row(
            "27",
            "input_or_key_limitation",
            2,
            model_rounded=3,
            limitations=["QBI: carryover"],
        ),
        row(
            "29",
            "input_or_key_limitation",
            3,
            model_rounded=3,
            limitations=["QBI: carryover", "business: expenses"],
        ),
        row("27", "different", 4, case="single-eic-non-dependent-child"),
    ]
    new = [
        row("9", "exact", 1),
        row("27", "different", 2),
        old[2],
        row("27", "unsupported", 4, case="single-eic-non-dependent-child"),
    ]
    assert check_grid(new, old, social_security_cases=set()) == []
    new[2] = row("29", "exact", 3)
    assert check_grid(new, old, social_security_cases=set()) == [
        "a, line 29: expected input_or_key_limitation, got exact"
    ]


def test_match_count_uses_only_explicit_scored_statuses():
    rows = [
        row("9", "exact", 1),
        row("11", "different", 2),
        row("12", "absent_reference", None),
        row("24", "input_or_key_limitation", 3),
        row("26", "unsupported", 4),
    ]
    assert match_count(rows) == "1/2"


def test_educator_conflict_keeps_income_limited_only_with_social_security():
    baseline = [
        row(
            "9",
            "input_or_key_limitation",
            1,
            case=case,
            model_rounded=1,
            limitations=["educator: conflict", "student loan: conflict"],
        )
        for case in ("wage-only", "receives-benefits")
    ]
    actual = [row("9", "exact", 1, case="wage-only"), baseline[1]]
    assert (
        check_grid(actual, baseline, social_security_cases={"receives-benefits"}) == []
    )
    assert check_grid(actual, baseline, social_security_cases=set()) == [
        "receives-benefits, line 9: expected exact, got input_or_key_limitation"
    ]


def test_cli_baseline_failure_reports_count_without_cell_identifiers(
    tmp_path, monkeypatch
):
    report = tmp_path / "report.json"
    report.write_text(json.dumps({"corpus_commit": "invented", "rows": []}))
    matches = tmp_path / "matches.json"
    matches.write_text(json.dumps({"invented-case": ["9", "11"]}))
    monkeypatch.setattr(regression, "MATCHED_LINES", matches)
    monkeypatch.setattr(
        sys, "argv", ["regression", str(report), str(report), str(tmp_path)]
    )
    with pytest.raises(SystemExit) as exc:
        regression.main()
    assert str(exc.value) == "Committed baseline failed to reproduce 2 saved matches"
