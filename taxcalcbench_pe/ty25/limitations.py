"""Limitations attached to the TY25 lines affected by incomplete coverage."""

from dataclasses import dataclass

LIMITATION_STATUSES = ("ambiguous_source", "missing_input", "unsupported_treatment")


@dataclass(frozen=True)
class Limitation:
    status: str
    reason: str

    def __post_init__(self):
        if self.status not in LIMITATION_STATUSES or not self.reason.strip():
            raise ValueError("A TY25 limitation needs a recognized status and a reason")
