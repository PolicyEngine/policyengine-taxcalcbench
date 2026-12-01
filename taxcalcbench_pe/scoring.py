"""Classify one amount in a TY24 benchmark case."""

from collections import Counter, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from math import isfinite


def compare_amount(
    reference: int | None,
    actual: float | None,
    *,
    unsupported: str | None = None,
    limitations: tuple[str, ...] = (),
) -> dict:
    """Compare whole dollars only when the XML, inputs and model support the line."""
    if actual is not None and not isfinite(actual):
        raise ValueError("Model returned a non-finite amount")
    rounded = (
        None
        if actual is None
        else int(Decimal(str(actual)).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    )
    delta = None
    if unsupported:
        status = "unsupported"
    elif reference is None:
        status = "absent_reference"
    elif limitations:
        status = "input_or_key_limitation"
    else:
        if rounded is None:
            raise ValueError("Missing model calculation for a supported line")
        delta = rounded - reference
        status = "exact" if delta == 0 else "different"
    return {
        "reference": reference,
        "model": actual,
        "model_rounded": rounded,
        "difference": delta,
        "status": status,
        "unsupported_reason": unsupported,
        "limitations": list(limitations),
    }


def return_summary(rows: list[dict]) -> dict:
    """Count returns with at least one scored line and only exact scored lines."""
    by_case = defaultdict(Counter)
    for row in rows:
        by_case[row["case"]][row["status"]] += 1

    unscored = Counter()
    exact = 0
    for counts in by_case.values():
        scored = counts["exact"] + counts["different"]
        unscored[counts.total() - scored] += 1
        exact += scored > 0 and counts["different"] == 0
    return {
        "all_scored_exact": exact,
        "returns": len(by_case),
        "unscored_lines_distribution": dict(sorted(unscored.items())),
    }
