import hashlib
import json
import shutil
from collections import Counter
from decimal import Decimal

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from pypdf import PdfReader

from scripts.compare_facts import differences
from taxcalcbench_pe.ty25.facts import (
    FACT_HASHES,
    LAYOUTS,
    _page_text,
    _read_boxes,
    extract_facts,
)
from taxcalcbench_pe.ty25.schema import Document, Fact, Facts

FORM_COUNTS = {
    "1040": 20,
    "W-2": 24,
    "1099-R": 17,
    "1099-INT": 10,
    "1099-DIV": 9,
    "1099-MISC": 8,
    "1099-B": 6,
    "1098": 6,
    "1098-T": 3,
    "1099-SA": 3,
    "W-2G": 3,
    "1099-G": 1,
    "1099-NEC": 1,
    "1098-E": 1,
}


def test_every_pinned_pdf_parser_hash_and_provenance(fixture_root):
    hashes = json.loads(FACT_HASHES.read_text())
    cases = {case.name: case for case in fixture_root.iterdir() if case.is_dir()}
    assert cases.keys() == hashes.keys()
    counts = Counter()
    prior_amount_boxes = Counter()
    for case, path in sorted(cases.items()):
        directory = path / "input"
        facts = extract_facts(directory)
        assert {doc.source for doc in facts.documents} == {
            pdf.name for pdf in directory.glob("*.pdf")
        }
        contents = facts.canonical_json()
        assert hashlib.sha256(contents).hexdigest() == hashes[case]
        assert Facts.from_dict(json.loads(contents)).canonical_json() == contents
        for doc in facts.documents:
            counts[doc.form] += 1
            pdf = PdfReader(directory / doc.source)
            text, first_page = _page_text(pdf.pages[0])
            if doc.form == "1040":
                assert all(fact.kind != "money" for fact in doc.facts)
                _, second_page = _page_text(pdf.pages[1])
                if (505.2, 118.2) in dict(first_page):
                    prior_amount_boxes["11"] += 1
                if (411.6, 436.1) in dict(second_page):
                    prior_amount_boxes["36"] += 1
            else:
                assert doc.owner is not None
            for fact in doc.facts:
                if fact.kind == "money" and fact.value not in text:
                    pytest.fail(
                        f"{case}/{doc.source} box {fact.box} lacks text provenance"
                    )
    assert counts == FORM_COUNTS
    assert prior_amount_boxes == {"11": 19, "36": 5}


@given(contents=st.binary(max_size=123))
@settings(
    max_examples=5,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)
def test_extraction_is_independent_of_xml(fixture_root, tmp_path, contents):
    input_dir = tmp_path / "input"
    shutil.copytree(
        fixture_root / "ty25-us-005" / "input", input_dir, dirs_exist_ok=True
    )
    expected = tmp_path / "output.xml"
    expected.unlink(missing_ok=True)
    input_only = extract_facts(input_dir).canonical_json()
    expected.write_bytes(contents)
    assert extract_facts(input_dir).canonical_json() == input_only


@pytest.mark.parametrize(
    "fact",
    [
        {"box": "1", "kind": "money", "value": "unreadable"},
        {"box": "1", "kind": "money", "value": "1,34"},
        {"box": "1", "kind": "money", "value": 5},
        {"box": "a", "kind": "ssn", "value": "000001234"},
        {"box": "2", "kind": "date", "value": "13/21/2025"},
        {"box": "8", "kind": "checkbox", "value": "0"},
        {"box": "1", "kind": "currency", "value": "1"},
    ],
)
def test_fact_schema_rejects_malformed_values(fact):
    with pytest.raises(ValueError):
        Fact(**fact)


def test_fact_schema_preserves_an_explicit_zero_and_rejects_duplicate_boxes():
    zero = Fact("4", "money", "0")
    money = Fact("1", "money", "1,003.15")
    doc = Document("1099int_1.pdf", "1099-INT", (zero, money))
    assert doc.amount("1") == Decimal("1003.15")
    assert doc.amount("4") == doc.amount("5") == 0
    assert "4" in doc.values and "5" not in doc.values
    with pytest.raises(ValueError, match="duplicate"):
        Document(doc.source, doc.form, (zero, zero))
    with pytest.raises(ValueError, match="Wrong form"):
        Document(doc.source, "1099-DIV", doc.facts)
    with pytest.raises(ValueError, match="Duplicate source"):
        Facts((doc, doc))


def test_layout_rejects_a_box_it_cannot_read():
    source, form = "w2_1.pdf", "W-2"
    layout = LAYOUTS[form]
    wages = layout["money"]["1"]
    with pytest.raises(ValueError, match="Cannot read w2_1.pdf box 1"):
        _read_boxes(source, form, [(wages, "bad amount")], layout, ("1",))
    with pytest.raises(ValueError, match="Unrecognized box position"):
        _read_boxes(source, form, [((400, 700), "100")], layout, ("1",))
    with pytest.raises(ValueError, match="Missing boxes"):
        _read_boxes(source, form, [(layout["money"]["2"], "0")], layout, ("1",))


@pytest.mark.parametrize("printed", ["/", " / "])
def test_a_text_box_holding_only_its_separator_is_blank(printed):
    layout = LAYOUTS["1099-R"]
    code = (layout["text"]["7"], "7")
    state = layout["text"]["15"]
    blank = _read_boxes("1099r_1.pdf", "1099-R", [code, (state, printed)], layout, ())
    assert blank.values == {"7": "7"}
    filled = _read_boxes("1099r_1.pdf", "1099-R", [code, (state, "CA/123")], layout, ())
    assert filled.values["15"] == "CA/123"


def test_compare_reports_each_changed_missing_and_extra_value():
    source = "1099int_1.pdf"
    parsed = Facts(
        (
            Document(
                source, "1099-INT", (Fact("1", "money", "100"), Fact("4", "money", "0"))
            ),
            Document("w2_1.pdf", "W-2", (Fact("1", "money", "100"),)),
        )
    )
    independent = Facts(
        (
            Document(
                source, "1099-INT", (Fact("1", "text", "12"), Fact("10", "money", "0"))
            ),
        )
    )
    assert list(differences(parsed, independent)) == [
        {"source": source, "box": "1", "difference": "kind differs"},
        {"source": source, "box": "1", "difference": "value differs"},
        {"source": source, "box": "10", "difference": "extra box"},
        {"source": source, "box": "4", "difference": "missing box"},
        {"source": "w2_1.pdf", "difference": "missing document"},
    ]
