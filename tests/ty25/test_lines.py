import runpy
from types import SimpleNamespace
from xml.etree import ElementTree

import numpy
import pytest
from hypothesis import given
from hypothesis import strategies as st

from taxcalcbench_pe.lines import model_amount
from taxcalcbench_pe.ty25.limitations import LIMITATION_STATUSES, Limitation
from taxcalcbench_pe.ty25.lines import (
    FORM_PATH,
    LINES,
    YEAR_PATH,
    project_amount,
    read_expected,
    tax_table_diagnostic,
    xml_paths,
)
from taxcalcbench_pe.ty25.scoring import score


@pytest.mark.parametrize("jurisdiction, count", [("us", 19), ("ca", 14)])
def test_xml_table_matches_upstream(fixture_root, jurisdiction, count):
    source = fixture_root.parents[1] / "ty25_scoring.py"
    fields = runpy.run_path(str(source))["TY25_SCORING_FIELDS_BY_JURISDICTION"]
    upstream = {f.label.split(":")[0].split()[1]: f.xpath for f in fields[jurisdiction]}
    assert len(upstream) == count
    assert xml_paths(jurisdiction) == upstream


def make_form(jurisdiction, year="2025"):
    root, form_path = FORM_PATH[jurisdiction].split("/", 1)
    xml = ElementTree.Element(root)
    header, year_tag = YEAR_PATH[jurisdiction].split("/")
    ElementTree.SubElement(ElementTree.SubElement(xml, header), year_tag).text = year
    container, form = form_path.split("/")
    return xml, ElementTree.SubElement(ElementTree.SubElement(xml, container), form)


def add_amount(form, xml_path, amount):
    sections = xml_path.split("/")
    for section in sections[:-1]:
        existing = form.find(section)
        form = ElementTree.SubElement(form, section) if existing is None else existing
    ElementTree.SubElement(form, sections[-1]).text = amount


@pytest.mark.parametrize("jurisdiction", ["us", "ca"])
def test_xml_requires_single_form_correct_year_and_unique_integer_amounts(jurisdiction):
    xml, form = make_form(jurisdiction)
    first, second = LINES[jurisdiction][:2]
    add_amount(form, first.xml_tag, "0")
    assert read_expected(ElementTree.tostring(xml), jurisdiction) == {first.number: 0}

    for amount in ("", "1.5", "x", "12_3"):
        xml, form = make_form(jurisdiction)
        add_amount(form, second.xml_tag, amount)
        with pytest.raises(ValueError, match="Invalid"):
            read_expected(ElementTree.tostring(xml), jurisdiction)

    xml, form = make_form(jurisdiction)
    add_amount(form, first.xml_tag, "1")
    add_amount(form, first.xml_tag, "2")
    with pytest.raises(ValueError, match="Duplicate"):
        read_expected(ElementTree.tostring(xml), jurisdiction)

    xml, form = make_form(jurisdiction)
    next(parent for parent in xml if form in list(parent)).append(form)
    with pytest.raises(ValueError, match="Duplicate"):
        read_expected(ElementTree.tostring(xml), jurisdiction)

    xml, _ = make_form(jurisdiction, year="2024")
    with pytest.raises(ValueError, match="Expected one TY25"):
        read_expected(ElementTree.tostring(xml), jurisdiction)


def test_disability_pension_projection_requires_pension_in_model_wages():
    line = next(line for line in LINES["us"] if line.number == "1a")
    person = SimpleNamespace(irs_employment_income=99, is_tax_unit_dependent=False)
    result = SimpleNamespace(person=[person])
    assert project_amount(line, result, 9) == 90
    assert project_amount(line, result, 99) == 0
    with pytest.raises(ValueError, match="below pension wages for line 1a"):
        project_amount(line, result, 100)


def test_disability_pension_projection_allows_32_bit_wage_rounding():
    line = next(line for line in LINES["us"] if line.number == "1a")
    wages = float(numpy.float32(100.03))
    assert wages < 100.03
    person = SimpleNamespace(irs_employment_income=wages, is_tax_unit_dependent=False)
    result = SimpleNamespace(person=[person])
    assert abs(project_amount(line, result, 100.03)) < 0.01
    with pytest.raises(ValueError, match="below pension wages for line 1a"):
        project_amount(line, result, 100.04)


def test_disability_pension_projection_clamps_large_float32_rounding():
    line = next(line for line in LINES["us"] if line.number == "1a")
    pension = 2**24 + 1
    wages = float(numpy.float32(pension))
    assert wages == pension - 1
    person = SimpleNamespace(irs_employment_income=wages, is_tax_unit_dependent=False)
    result = SimpleNamespace(person=[person])
    projected = project_amount(line, result, pension)
    assert projected == 0
    scored = score(0, projected)
    assert scored["model_rounded"] == 0
    assert scored["status"] == "exact"


@given(st.integers(-100_000_000, 100_000_000))
def test_rounding_half_away_from_zero(cents):
    rounded = (abs(cents) + 50) // 100
    if cents < 0:
        rounded *= -1
    assert score(rounded, cents / 100)["status"] == "exact"


@given(
    reference=st.none() | st.integers(-100_000, 100_000),
    amount=st.integers(-100_000, 100_000),
    unsupported=st.booleans(),
    limits=st.sets(st.sampled_from(LIMITATION_STATUSES)),
)
def test_classification(reference, amount, unsupported, limits):
    reasons = tuple(Limitation(status, "test reason") for status in sorted(limits))
    row = score(
        reference,
        amount,
        unsupported="test" if unsupported else None,
        limitations=reasons,
    )
    if unsupported:
        expected = "unsupported"
    elif reference is None:
        expected = "absent_reference"
    elif limits:
        expected = next(kind for kind in LIMITATION_STATUSES if kind in limits)
    else:
        expected = "exact" if reference == amount else "different"
    assert row["status"] == expected
    assert row["difference"] == (
        amount - reference if expected in {"exact", "different"} else None
    )


@given(
    reference=st.none() | st.integers(-100_000, 100_000),
    amount=st.integers(-100_000, 100_000),
)
def test_echo_never_counts_as_model_match(reference, amount):
    row = score(reference, amount, input_echo=True)
    assert row["status"] == "input_echo"
    assert row["difference"] is None
    assert row["model"] is None
    assert row["input_rounded"] == amount


@given(st.integers(0, 1_000_000), st.integers(0, 100_000), st.integers(0, 100_000))
def test_federal_agi_from_total_income_and_adjustments(gross, loss, deductions):
    result = SimpleNamespace(
        person=[SimpleNamespace(irs_gross_income=gross, is_tax_unit_dependent=False)],
        tax_unit=SimpleNamespace(
            loss_ald=loss,
            above_the_line_deductions=loss + deductions,
            adjusted_gross_income=gross - loss - deductions,
        ),
    )
    amounts = {
        line.number: model_amount(line, result)
        for line in LINES["us"]
        if line.number in {"9", "10", "11a"}
    }
    assert amounts["11a"] == amounts["9"] - amounts["10"]


@pytest.mark.parametrize(
    ("jurisdiction", "line", "income", "diagnostic"),
    [
        ("us", "16", 99_999, "irs_tax_table_range"),
        ("us", "16", 100_000, None),
        ("ca", "31", 100_000, "ftb_tax_table_range"),
        ("ca", "31", 100_001, None),
        ("ca", "32", 100, None),
    ],
)
def test_tax_table_diagnostic_boundaries(jurisdiction, line, income, diagnostic):
    result = SimpleNamespace(
        tax_unit=SimpleNamespace(taxable_income=income, ca_taxable_income=income)
    )
    assert tax_table_diagnostic(jurisdiction, line, result) == (
        [diagnostic] if diagnostic else []
    )
