import json
from collections.abc import Mapping

import pytest

from taxcalcbench_pe.ty25 import __main__ as runner
from taxcalcbench_pe.ty25.corpus import verified_cases
from taxcalcbench_pe.ty25.questionnaire import ledger, read_questionnaire, value_paths


class RecordingMapping(Mapping):
    def __init__(self, answers, path, reads):
        self.answers = answers
        self.path = path
        self.reads = reads

    def __getitem__(self, key):
        path = f"{self.path}.{key}"
        value = self.answers[key]
        if isinstance(value, dict):
            return RecordingMapping(value, path, self.reads)
        if isinstance(value, list):
            return [RecordingMapping(item, f"{path}[]", self.reads) for item in value]
        self.reads.add(path)
        return value

    def __iter__(self):
        return iter(self.answers)

    def __len__(self):
        return len(self.answers)


def test_ledger_covers_every_questionnaire_value_path(fixture_root):
    paths = set()
    cases = sorted(fixture_root.glob("*/input/remaining_data.json"))
    assert len(cases) == 20
    for case in cases:
        content = case.read_bytes()
        paths.update(path for path, _ in value_paths(json.loads(content)))
        assert read_questionnaire(content)["return_data"]["irs1040"]["filing_status"]
    assert paths == ledger().keys()


def test_adapter_reads_used_questionnaire_paths(fixture_root, monkeypatch):
    reads = set()
    present = set()

    def record(content):
        present.update(path for path, _ in value_paths(json.loads(content)))
        return RecordingMapping(read_questionnaire(content), "input", reads)

    monkeypatch.setattr(runner, "read_questionnaire", record)
    for case in verified_cases(fixture_root):
        runner.adapt_case(case.input_files(), case.jurisdiction)

    unread = {path for path in present - reads if ledger()[path]["status"] == "used"}
    assert not unread


def test_ledger_entries_have_valid_status_and_reason():
    for entry in ledger().values():
        assert entry["status"] in ("used", "ignored", "guarded")
        assert entry["reason"].strip()
        assert ("expected" in entry) == (entry["status"] == "guarded")


@pytest.mark.parametrize(
    ("payload", "error"),
    [
        (b'{"input":{"broken":"\xff"}}', "Invalid JSON in remaining_data.json"),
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
