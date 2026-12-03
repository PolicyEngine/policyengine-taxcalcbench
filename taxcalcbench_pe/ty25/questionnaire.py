"""Audit and unwrap the TY25 questionnaire's value paths."""

import json
from collections.abc import Iterator
from functools import cache
from pathlib import Path

LEDGER_PATH = Path(__file__).with_name("questionnaire_ledger.json")


@cache
def ledger() -> dict:
    return json.loads(LEDGER_PATH.read_text())


def value_paths(node, path: str = "") -> Iterator[tuple[str, object]]:
    """Yield scalar answers, using [] for a record at any list index."""
    if isinstance(node, dict) and "value" in node:
        if not node.keys() <= {"value", "label"} or isinstance(
            node["value"], (dict, list)
        ):
            raise ValueError(f"Malformed answer at {path}")
        yield path, node["value"]
    elif isinstance(node, dict):
        for key, child in node.items():
            yield from value_paths(child, f"{path}.{key}" if path else key)
    elif isinstance(node, list):
        for child in node:
            yield from value_paths(child, f"{path}[]")
    else:
        raise ValueError(f"Expected a questionnaire answer wrapper at {path}")


def _unwrap(node):
    if isinstance(node, list):
        return [_unwrap(child) for child in node]
    if "value" in node:
        return node["value"]
    return {key: _unwrap(child) for key, child in node.items()}


def read_questionnaire(content: bytes) -> dict:
    """Validate the questionnaire against the ledger before any mapping."""
    try:
        raw = json.loads(content)
    except ValueError:
        raise ValueError("Invalid JSON in remaining_data.json") from None
    if (
        not isinstance(raw, dict)
        or raw.keys() != {"input"}
        or not isinstance(raw["input"], dict)
    ):
        raise ValueError("Expected one TY25 questionnaire input object")
    paths = ledger()
    for path, value in value_paths(raw):
        entry = paths.get(path)
        if entry is None:
            raise ValueError(f"Unlisted questionnaire path {path}")
        if entry["status"] == "guarded":
            expected = entry["expected"]
            if type(value) is not type(expected) or value != expected:
                raise ValueError(f"Unexpected questionnaire guard value at {path}")
    return _unwrap(raw["input"])
