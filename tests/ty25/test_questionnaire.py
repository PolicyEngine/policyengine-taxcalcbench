import json

import pytest

from taxcalcbench_pe.ty25.questionnaire import ledger, read_questionnaire, value_paths


def test_ledger_covers_every_questionnaire_value_path(fixture_root):
    paths = set()
    cases = sorted(fixture_root.glob("*/input/remaining_data.json"))
    assert len(cases) == 20
    for case in cases:
        content = case.read_bytes()
        paths.update(path for path, _ in value_paths(json.loads(content)))
        assert read_questionnaire(content)["return_data"]["irs1040"]["filing_status"]
    assert paths == ledger().keys()


def test_ledger_entries_have_valid_status_and_reason():
    for entry in ledger().values():
        assert entry["status"] in ("used", "ignored", "guarded")
        assert entry["reason"].strip()
        assert ("expected" in entry) == (entry["status"] == "guarded")


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        (b'{"input":{"unlisted":{"value":7}}}', "Unlisted.*input.unlisted"),
        (
            b'{"input":{"return_data":{"has_ssn":{"value":false}}}}',
            "guard value.*has_ssn",
        ),
        (
            b'{"input":{"return_data":{"has_ssn":{"value":1}}}}',
            "guard value.*has_ssn",
        ),
        (
            b'{"input":{"return_data":{"has_ssn":{"value":{"extra":7}}}}}',
            "Malformed answer.*has_ssn",
        ),
    ],
)
def test_unknown_or_changed_guarded_paths_are_rejected(payload, error):
    with pytest.raises(ValueError, match=error):
        read_questionnaire(payload)
