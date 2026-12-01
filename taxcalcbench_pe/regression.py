"""Check the TY24 report against a run of the committed baseline."""

import json
import sys
from collections import Counter
from pathlib import Path

from .scoring import return_summary

MATCHED_LINES = Path(__file__).with_name("matched_lines.json")


# Allowed status or rounded-amount changes for this pin: none. The two
# marketplace cases omit lines 27 and 29 in XML, and no W-2 in the pinned
# suite reports positive box 10 benefits. Only limitation explanations change.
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
    failures = [
        f"{case}, line {line}: missing cell"
        for case, line in sorted(baseline.keys() - actual.keys())
    ]
    failures.extend(
        f"{case}, line {line}: unexpected cell"
        for case, line in sorted(actual.keys() - baseline.keys())
    )
    for case, line in sorted(baseline.keys() & actual.keys()):
        before = baseline[case, line]
        after = actual[case, line]
        if before["reference"] != after["reference"]:
            failures.append(f"{case}, line {line}: reference amount changed")
        if before["model_rounded"] != after["model_rounded"]:
            failures.append(f"{case}, line {line}: rounded model amount changed")
        expected = before["status"]
        if after["status"] != expected:
            failures.append(
                f"{case}, line {line}: expected {expected}, got {after['status']}"
            )
    return failures


def match_count(rows: list[dict]) -> str:
    """Return the number of matches and the denominator of scored cells."""
    counts = Counter(row["status"] for row in rows)
    return f"{counts['exact']}/{counts['exact'] + counts['different']}"


def main() -> None:
    report = json.loads(Path(sys.argv[1]).read_text())
    baseline_report = json.loads(Path(sys.argv[2]).read_text())
    if report["corpus_commit"] != baseline_report["corpus_commit"]:
        raise SystemExit("Comparison and baseline use different corpus commits")
    baseline = json.loads(MATCHED_LINES.read_text())
    if not baseline or any(not lines for lines in baseline.values()):
        raise ValueError("Expected a nonempty baseline of case/line pairs")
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
