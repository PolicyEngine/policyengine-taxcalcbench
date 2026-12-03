import hashlib
import json
import sys
from types import SimpleNamespace

import pytest

from taxcalcbench_pe import __main__ as runner
from taxcalcbench_pe import corpus
from taxcalcbench_pe.lines import LINES


def test_curated_cases_use_pinned_inputs_supported_lines_and_sources():
    selection = json.loads(corpus.MANIFEST.with_name("curated.json").read_text())
    roster = json.loads(corpus.MANIFEST.read_text())
    supported = {line.number for line in LINES if not line.unsupported_reason}
    assert selection and selection.keys() <= roster.keys()
    for case in selection.values():
        assert case["focus_lines"] and set(case["focus_lines"]) <= supported
        assert case["question"] and case["source"].startswith("https://www.irs.gov/")


def test_refuses_changed_reference_or_partial_roster(tmp_path, monkeypatch):
    fixture = tmp_path / "fixtures"
    case = fixture / "example"
    case.mkdir(parents=True)
    inputs = case / "input.json"
    inputs.write_bytes(b"{}")
    key = case / "output.xml"
    key.write_bytes(b"original")
    manifest = tmp_path / "manifest.json"
    write_manifest(manifest, case)
    monkeypatch.setattr(corpus, "MANIFEST", manifest)
    assert corpus.verified_cases(fixture) == [
        corpus.VerifiedCase("example", b"{}", b"original")
    ]
    key.write_bytes(b"replacement")
    with pytest.raises(ValueError, match="checksum"):
        corpus.verified_cases(fixture)
    (fixture / "extra").mkdir()
    with pytest.raises(ValueError, match="roster"):
        corpus.verified_cases(fixture)


def test_report_carries_upstream_evaluation_notice_and_canaries(tmp_path, monkeypatch):
    path = tmp_path / "report.json"
    monkeypatch.setattr(sys, "argv", ["taxcalcbench_pe", "--out", str(path)])
    monkeypatch.setattr(runner, "verified_cases", lambda fixtures: [])
    monkeypatch.setattr(runner, "version", lambda package: "0.0")
    runner.main()
    metadata = json.loads(path.read_text())["evaluation_only"]
    assert metadata["notice"] == corpus.EVALUATION_NOTICE
    assert metadata["canaries"] == list(corpus.EVALUATION_CANARIES)


def write_manifest(manifest, case):
    manifest.write_text(
        json.dumps(
            {
                case.name: {
                    name: hashlib.sha256((case / name).read_bytes()).hexdigest()
                    for name in ("input.json", "output.xml")
                }
            }
        )
    )


def test_file_edits_after_verification_do_not_change_model_or_reference(
    tmp_path, monkeypatch
):
    directory = tmp_path / "fixtures"
    case = directory / "example"
    case.mkdir(parents=True)
    inputs = case / "input.json"
    reference = case / "output.xml"
    inputs.write_text('{"wages": 10}')
    xml = (
        "<Return><ReturnHeader><TaxYr>2024</TaxYr></ReturnHeader><ReturnData>"
        "<IRS1040><WagesAmt>{}</WagesAmt></IRS1040></ReturnData></Return>"
    )
    reference.write_text(xml.format(10))
    manifest = tmp_path / "manifest.json"
    write_manifest(manifest, case)
    monkeypatch.setattr(corpus, "MANIFEST", manifest)
    [verified] = corpus.verified_cases(directory)
    inputs.write_text('{"wages": 99}')
    reference.write_text(xml.format(99))

    monkeypatch.setitem(
        sys.modules,
        "policyengine",
        SimpleNamespace(
            us=SimpleNamespace(calculate_household=lambda **kwargs: kwargs["wages"])
        ),
    )
    monkeypatch.setattr(
        runner, "build_household", lambda raw: {"people": [{"age": 30}], **raw}
    )
    monkeypatch.setattr(runner, "limitations", lambda raw: [])
    monkeypatch.setattr(runner, "add_finances", lambda raw, household: [])
    monkeypatch.setattr(runner, "model_amount", lambda line, result: result)
    wages = next(row for row in runner.evaluate_case(verified) if row["line"] == "1a")
    assert wages["reference"] == wages["model_rounded"] == 10
    assert wages["status"] == "exact"
