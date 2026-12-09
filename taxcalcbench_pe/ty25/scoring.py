"""Classify TY25 comparison cells and check the full grid."""

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from ..scoring import compare_amount
from .limitations import LIMITATION_STATUSES, Limitation

ALLOWED_STATUS_CHANGES = frozenset(
    {
        # Missing current-year taxpayer blindness answer on Form 540.
        ("ty25-ca-002", "32", "different", "missing_input"),
        # Missing current-year filer blindness answers on Form 540.
        ("ty25-ca-004", "32", "different", "missing_input"),
        # The model holds a pre-retirement disability pension inside wages,
        # so line 1a is not compared on that return.
        ("ty25-us-010", "1a", "exact", "unsupported_treatment"),
    }
)


def score(
    reference: int | None,
    actual: float | None,
    *,
    unsupported: str | None = None,
    limitations: tuple[Limitation, ...] = (),
    input_echo: bool = False,
) -> dict:
    if input_echo and actual is None:
        raise ValueError("Missing amount for a TY25 input echo")
    row = compare_amount(
        None if input_echo else reference,
        actual,
        unsupported=None if input_echo else unsupported,
        limitations=tuple(item.reason for item in limitations),
    )
    row["limitations"] = [asdict(item) for item in limitations]
    if row["status"] == "input_or_key_limitation":
        kinds = {item.status for item in limitations}
        row["status"] = next(kind for kind in LIMITATION_STATUSES if kind in kinds)
    if input_echo:
        rounded = row["model_rounded"]
        row.update(
            status="input_echo",
            reference=reference,
            model=None,
            model_rounded=None,
            input=actual,
            input_rounded=rounded,
            input_difference=None if reference is None else rounded - reference,
        )
    return row


def _cells(report):
    cells = {}
    for row in report["rows"]:
        key = (row["case"], row["line"])
        if key in cells:
            raise ValueError("Duplicate comparison cell")
        # An input echo keeps its amount in input_rounded, not model_rounded.
        amounts = (row["reference"], row["model_rounded"], row.get("input_rounded"))
        cells[key] = (row["status"], amounts)
    if not cells:
        raise ValueError("Empty comparison grid")
    return cells


def changed_cells(head, baseline, *, allowed=ALLOWED_STATUS_CHANGES):
    """Return cells that moved other than as listed, or listed moves that failed."""
    before, after = _cells(baseline), _cells(head)
    moves = {(case, line): (old, new) for case, line, old, new in allowed}
    failures = (before.keys() ^ after.keys()) | (
        moves.keys() - before.keys() - after.keys()
    )
    for key in before.keys() & after.keys():
        old_status, old_amounts = before[key]
        new_status, new_amounts = after[key]
        if old_amounts != new_amounts or (old_status, new_status) != moves.get(
            key, (old_status, old_status)
        ):
            failures.add(key)
    return failures


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("head", type=Path)
    parser.add_argument("baseline", type=Path)
    args = parser.parse_args()
    try:
        head = json.loads(args.head.read_text())
        baseline = json.loads(args.baseline.read_text())
        failures = len(changed_cells(head, baseline))
    except (OSError, ValueError, KeyError, TypeError):
        print("TY25 grid check failed (1 invalid report).")
        return 1
    if failures:
        print(f"TY25 grid check failed ({failures} failing cells).")
        return 1
    print("TY25 grid check passed (0 failing cells).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
