import hashlib
import json
from pathlib import Path
from shutil import copytree
from types import SimpleNamespace

import pytest

from taxcalcbench_pe.corpus import EVALUATION_CANARIES, EVALUATION_NOTICE
from taxcalcbench_pe.lines import model_amount
from taxcalcbench_pe.ty25 import __main__ as runner
from taxcalcbench_pe.ty25 import corpus
from taxcalcbench_pe.ty25.lines import INPUT_ECHO_LINES, LINES, extra_variables


def input_files(directory: Path):
    return {path.name: path.read_bytes() for path in directory.iterdir()}


def test_adapt_all_cases_from_input_directory_only(fixture_root, tmp_path):
    cases = corpus.verified_cases(fixture_root)
    assert len(cases) == 20
    for case in cases:
        isolated = tmp_path / case.name / "input"
        copytree(case.directory / "input", isolated)
        household, limitations, echoes, _ = runner.adapt_case(
            input_files(isolated), case.jurisdiction
        )
        assert household["year"] == 2025
        assert household["people"]
        assert limitations.keys() == {line.number for line in LINES[case.jurisdiction]}
        assert echoes.keys() == INPUT_ECHO_LINES[case.jurisdiction]
        assert list(isolated.parent.iterdir()) == [isolated]


def test_single_record_and_household_api_agree(fixture_root):
    import policyengine as pe

    from taxcalcbench_pe.model import calculate_federal_outputs

    case = fixture_root / "ty25-us-006" / "input"
    household, _, _, _ = runner.adapt_case(input_files(case), "us")
    assert len(household["people"]) == 1
    variables = extra_variables("us")
    single = calculate_federal_outputs(household, variables)
    grouped = pe.us.calculate_household(**household, extra_variables=variables)
    for line in LINES["us"]:
        if line.variables:
            assert model_amount(line, single) == pytest.approx(
                model_amount(line, grouped)
            )


def test_refuses_changes_to_fixture_roster_and_verified_bytes(tmp_path, monkeypatch):
    root = tmp_path / "fixtures"
    case = root / "ty25-us-001"
    inputs = case / "input"
    inputs.mkdir(parents=True)
    source = inputs / "remaining_data.json"
    source.write_bytes(b"input")
    key = case / "output.xml"
    key.write_bytes(b"key")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                case.name: {
                    path.relative_to(case).as_posix(): hashlib.sha256(
                        path.read_bytes()
                    ).hexdigest()
                    for path in (source, key)
                },
            },
        ),
    )
    monkeypatch.setattr(corpus, "MANIFEST", manifest)
    [fixture] = corpus.verified_cases(root)
    assert fixture.input_files() == {source.name: b"input"}
    source.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        fixture.input_files()
    key.write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        fixture.reference_bytes()
    (inputs / "extra").touch()
    with pytest.raises(ValueError, match="File roster"):
        corpus.verified_cases(root)
    (root / "extra").mkdir()
    with pytest.raises(ValueError, match="Case roster"):
        corpus.verified_cases(root)


def test_calculates_before_reading_comparison_key(monkeypatch):
    events = []

    def reference_bytes():
        assert events == ["calculation"]
        return b"key"

    case = SimpleNamespace(
        name="ty25-us-001",
        jurisdiction="us",
        input_files=dict,
        reference_bytes=reference_bytes,
    )
    monkeypatch.setattr(
        runner,
        "adapt_case",
        lambda files, jurisdiction: (
            {},
            {line.number: () for line in LINES["us"]},
            dict.fromkeys(INPUT_ECHO_LINES["us"], 0),
            10,
        ),
    )
    monkeypatch.setattr(
        runner,
        "calculate",
        lambda household, jurisdiction: events.append("calculation"),
    )
    monkeypatch.setattr(
        runner, "read_expected", lambda *args, **kwargs: {"1a": 90, "25d": 0}
    )
    monkeypatch.setattr(runner, "model_amount", lambda line, result: 100)
    monkeypatch.setattr(runner, "tax_table_diagnostic", lambda *args: [])
    rows = runner.evaluate_case(case)
    assert len(rows) == 19
    summary = runner.summarize(rows)
    assert summary["statuses"] == {
        "absent_reference": 11,
        "exact": 1,
        "input_echo": 2,
        "unsupported": 5,
    }
    assert summary["by_line"]["us:25d"] == {"input_echo": 1}
    assert summary["by_line"]["us:1a"] == {"exact": 1}
    assert summary["by_case"][case.name] == summary["statuses"]


def test_cli_report_metadata_and_paths(tmp_path, monkeypatch):
    fixtures = tmp_path / "fixtures"
    output = tmp_path / "report.json"
    monkeypatch.setattr(
        "sys.argv", ["ty25", "--fixtures", str(fixtures), "--out", str(output)]
    )

    def verified_cases(directory):
        assert directory == fixtures
        return []

    monkeypatch.setattr(runner, "verified_cases", verified_cases)
    monkeypatch.setattr(runner, "version", lambda name: "0.0")
    runner.main()
    report = json.loads(output.read_text())
    assert report["evaluation_only"]["notice"] == EVALUATION_NOTICE
    assert report["evaluation_only"]["canaries"] == list(EVALUATION_CANARIES)
    assert report["packages"]["pypdf"] == "0.0"
