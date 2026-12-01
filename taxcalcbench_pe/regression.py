"""Check the TY24 report against a run of the committed baseline."""

import json
import sys
from collections import Counter
from pathlib import Path

from .corpus import verified_cases
from .finances import has_reported_social_security

MATCHED_LINES = Path(__file__).with_name("matched_lines.json")

# Only these scoring changes are allowed relative to the baseline commit.
_RELEASED_LIMITATIONS = {"9": ("student loan: ",), "27": ("QBI: ",), "29": ("QBI: ",)}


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


def _expected_status(row: dict, social_security_cases: set[str]) -> str:
    if (row["case"], row["line"]) == ("single-eic-non-dependent-child", "27"):
        return "unsupported"
    prefixes = _RELEASED_LIMITATIONS.get(row["line"], ())
    if row["line"] == "9" and row["case"] not in social_security_cases:
        prefixes += ("educator: ",)
    if (
        row["status"] == "input_or_key_limitation"
        and prefixes
        and row["limitations"]
        and all(reason.startswith(prefixes) for reason in row["limitations"])
    ):
        return "exact" if row["model_rounded"] == row["reference"] else "different"
    return row["status"]


def check_grid(
    rows: list[dict], baseline_rows: list[dict], *, social_security_cases: set[str]
) -> list[str]:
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
        expected = _expected_status(before, social_security_cases)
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
            "Committed baseline no longer reproduces matches:\n" + "\n".join(failures)
        )
    social_security_cases = {
        case.name
        for case in verified_cases(Path(sys.argv[3]))
        if has_reported_social_security(
            json.loads((case / "input.json").read_text())["input"]["return_data"]
        )
    }
    if failures := check_grid(
        rows, baseline_rows, social_security_cases=social_security_cases
    ):
        raise SystemExit(f"Comparison grid failed {len(failures)} checks")
    print(f"before={match_count(baseline_rows)}")
    print(f"after={match_count(rows)}")


if __name__ == "__main__":
    main()
