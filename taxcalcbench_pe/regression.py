"""Check the TY24 report against a run of the committed baseline."""

import json
import sys
from collections import Counter
from pathlib import Path

from .corpus import EVALUATION_CANARIES, EVALUATION_NOTICE
from .scoring import return_summary

MATCHED_LINES = Path(__file__).with_name("matched_lines.json")

# Only the listed status transitions are allowed for this pin. Reference and
# rounded model amounts must stay the same for every cell.
ALLOWED_STATUS_TRANSITIONS: tuple[tuple[str, str, str, str], ...] = (
    # Fix 1: The dependent with unresolved residency fails the EITC age test.
    (
        "mfj-w2-six-dependents-student-over-17",
        "27",
        "input_or_key_limitation",
        "different",
    ),
    # Fix 2: No mapped income-tested adjustment depends on nondividend basis.
    ("single-w2-multiple-1099int-dividend", "10", "input_or_key_limitation", "exact"),
    # Fix 2: No itemization election or AGI-sensitive mapped itemized deduction.
    ("single-w2-multiple-1099int-dividend", "12", "input_or_key_limitation", "exact"),
)


def check_matches(rows: list[dict], baseline: dict[str, list[str]]) -> list[str]:
    """Identify previously matching cells that changed or disappeared."""
    matches = {(row["case"], row["line"]) for row in rows if row["status"] == "exact"}
    return [
        f"{case}, line {line}"
        for case, lines in baseline.items()
        for line in lines
        if (case, line) not in matches
    ]


def _index_rows(rows: list[dict], report_name: str) -> dict[tuple[str, str], dict]:
    indexed = {}
    for row in rows:
        key = row["case"], row["line"]
        if key in indexed:
            raise ValueError(f"Duplicate {report_name} cell")
        indexed[key] = row
    return indexed


def check_grid(rows: list[dict], baseline_rows: list[dict]) -> list[str]:
    """Check every cell, including explicit amounts on unsupported lines."""
    actual = _index_rows(rows, "comparison")
    baseline = _index_rows(baseline_rows, "baseline")
    if not baseline:
        raise ValueError("Expected a nonempty baseline grid")
    transitions = {
        (case, line): (before, after)
        for case, line, before, after in ALLOWED_STATUS_TRANSITIONS
    }
    failures = [
        f"{case}, line {line}: missing cell"
        for case, line in sorted(baseline.keys() - actual.keys())
    ]
    failures.extend(
        f"{case}, line {line}: unexpected cell"
        for case, line in sorted(actual.keys() - baseline.keys())
    )
    failures.extend(
        f"{case}, line {line}: expected transition cell missing from both grids"
        for case, line in sorted(transitions.keys() - baseline.keys() - actual.keys())
    )
    for case, line in sorted(baseline.keys() & actual.keys()):
        before = baseline[case, line]
        after = actual[case, line]
        if before["reference"] != after["reference"]:
            failures.append(f"{case}, line {line}: reference amount changed")
        if before["model_rounded"] != after["model_rounded"]:
            failures.append(f"{case}, line {line}: rounded model amount changed")
        baseline_status = before["status"]
        expected_before, expected = transitions.get(
            (case, line), (baseline_status, baseline_status)
        )
        if baseline_status != expected_before:
            failures.append(
                f"{case}, line {line}: expected baseline {expected_before}, "
                f"got {baseline_status}"
            )
        if after["status"] != expected:
            failures.append(
                f"{case}, line {line}: expected {expected}, got {after['status']}"
            )
    return failures


def match_count(rows: list[dict]) -> str:
    """Return the number of matches and the denominator of scored cells."""
    counts = Counter(row["status"] for row in rows)
    return f"{counts['exact']}/{counts['exact'] + counts['different']}"


def load_matched_lines(path: Path = MATCHED_LINES) -> dict[str, list[str]]:
    """Read the saved match roster and require the upstream evaluation markers."""
    payload = json.loads(path.read_text())
    if not isinstance(payload, dict) or payload.get("evaluation_only") != {
        "notice": EVALUATION_NOTICE,
        "canaries": list(EVALUATION_CANARIES),
    }:
        raise ValueError("Matched lines file lacks the upstream evaluation markers")
    baseline = payload.get("matches")
    if (
        not isinstance(baseline, dict)
        or not baseline
        or any(not lines for lines in baseline.values())
    ):
        raise ValueError("Expected a nonempty baseline of case/line pairs")
    return baseline


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text())
    baseline_report = json.loads(Path(sys.argv[2]).read_text())
    if report["corpus_commit"] != baseline_report["corpus_commit"]:
        raise SystemExit("Comparison and baseline use different corpus commits")
    baseline = load_matched_lines(MATCHED_LINES)
    rows, baseline_rows = report["rows"], baseline_report["rows"]
    if failures := check_matches(baseline_rows, baseline):
        raise SystemExit(
            f"Committed baseline failed to reproduce {len(failures)} saved matches"
        )
    if failures := check_grid(rows, baseline_rows):
        raise SystemExit(f"Comparison grid failed {len(failures)} checks")
    for label, report_rows in (("before", baseline_rows), ("after", rows)):
        returns = return_summary(report_rows)
        print(f"{label}_returns={returns['all_scored_exact']}/{returns['returns']}")
        print(f"{label}_cells={match_count(report_rows)}")
        distribution = ",".join(
            f"{lines}:{count}"
            for lines, count in returns["unscored_lines_distribution"].items()
        )
        print(f"{label}_unscored={distribution}")


if __name__ == "__main__":
    main()
