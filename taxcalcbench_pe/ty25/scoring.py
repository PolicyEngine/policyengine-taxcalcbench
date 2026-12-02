"""Classify one TY25 comparison with TY24 whole-dollar rounding."""

from dataclasses import asdict

from ..scoring import compare_amount
from .limitations import LIMITATION_STATUSES, Limitation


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
