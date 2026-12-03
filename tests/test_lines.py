import sys
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from taxcalcbench_pe import __main__ as runner
from taxcalcbench_pe.corpus import VerifiedCase
from taxcalcbench_pe.lines import LINES, key_limitation, model_amount, read_expected


def line(number):
    return next(line for line in LINES if line.number == number)


def test_omitted_zero_and_schedule_values_are_distinct(tmp_path):
    path = tmp_path / "output.xml"
    path.write_text(
        "<Return><ReturnHeader><TaxYr>2024</TaxYr></ReturnHeader><ReturnData>"
        "<IRS1040><TaxAmt>0</TaxAmt><AdjustedGrossIncomeAmt>-50</AdjustedGrossIncomeAmt>"
        "</IRS1040><Schedule><WagesAmt>250</WagesAmt></Schedule></ReturnData></Return>"
    )
    assert read_expected(path.read_bytes()) == {"11": -50, "16": 0}


@pytest.mark.parametrize("bad_amount", ["", "garbage", "1.7", "NaN", "RAW_SECRET_999"])
def test_malformed_reference_is_an_error(tmp_path, bad_amount):
    path = tmp_path / "output.xml"
    path.write_text(
        "<Return><ReturnHeader><TaxYr>2024</TaxYr></ReturnHeader><ReturnData>"
        f"<IRS1040><TaxAmt>{bad_amount}</TaxAmt></IRS1040></ReturnData></Return>"
    )
    with pytest.raises(ValueError, match="TaxAmt") as failure:
        read_expected(path.read_bytes())
    assert failure.value.__cause__ is None
    assert failure.value.__suppress_context__
    if bad_amount:
        assert bad_amount not in str(failure.value)


def test_malformed_xml_drops_exception_chain():
    with pytest.raises(
        ValueError, match=r"^Invalid XML in synthetic/output\.xml$"
    ) as f:
        read_expected(b"<Return><SECRET_XML_TOKEN", source="synthetic/output.xml")
    assert f.value.__cause__ is None
    assert f.value.__suppress_context__
    assert "SECRET_XML_TOKEN" not in str(f.value)


@given(
    gross=st.integers(0, 1000000),
    loss=st.integers(0, 100000),
    adjustments=st.integers(0, 100000),
)
def test_reclassifying_losses_preserves_adjusted_gross_income(gross, loss, adjustments):
    # The model includes losses among its above-the-line deductions. Form 1040
    # places them among income on line 9. The two definitions of AGI must agree.
    result = SimpleNamespace(
        person=[SimpleNamespace(irs_gross_income=gross, is_tax_unit_dependent=False)],
        tax_unit=SimpleNamespace(
            loss_ald=loss,
            above_the_line_deductions=loss + adjustments,
            adjusted_gross_income=gross - loss - adjustments,
        ),
    )
    assert model_amount(line("9"), result) == gross - loss
    assert model_amount(line("10"), result) == adjustments
    assert model_amount(line("9"), result) - model_amount(
        line("10"), result
    ) == model_amount(line("11"), result)


def test_nonrefundable_credit_is_limited_by_liability():
    result = SimpleNamespace(
        tax_unit=SimpleNamespace(
            non_refundable_ctc=1200, ctc_limiting_tax_liability=400
        )
    )
    assert model_amount(line("19"), result) == 400


def test_issue_161_quarantines_downstream_lines_but_keeps_wages_and_total_income():
    case = "mfj-dependent-claimed-2441-exclusion"
    for n in ("10", "11", "15", "16", "24", "26", "37"):
        assert "#161" in key_limitation(case, n)
    for n in ("1a", "9"):
        assert key_limitation(case, n) is None


def test_non_dependent_child_case_keeps_eic_out_of_the_score(monkeypatch):
    # This invented return exercises the named case exception without the corpus.
    case = VerifiedCase(
        "single-eic-non-dependent-child",
        b"{}",
        b"<Return><ReturnHeader><TaxYr>2024</TaxYr></ReturnHeader><ReturnData>"
        b"<IRS1040><EarnedIncomeCreditAmt>123</EarnedIncomeCreditAmt>"
        b"<WagesAmt>1</WagesAmt></IRS1040></ReturnData></Return>",
    )
    monkeypatch.setitem(
        sys.modules,
        "policyengine",
        SimpleNamespace(us=SimpleNamespace(calculate_household=lambda **kwargs: None)),
    )
    monkeypatch.setattr(
        runner, "build_household", lambda raw: {"people": [{"age": 30}]}
    )
    monkeypatch.setattr(runner, "limitations", lambda raw: [])
    monkeypatch.setattr(runner, "add_finances", lambda raw, household: [])
    monkeypatch.setattr(runner, "model_amount", lambda line, result: 1)
    rows = {row["line"]: row for row in runner.evaluate_case(case)}
    assert rows["27"]["status"] == "unsupported"
    assert rows["27"]["reference"] == 123
    assert rows["27"]["model"] is None
    assert "model includes the child" in rows["27"]["unsupported_reason"]
    assert "reference return lists no dependents" in rows["27"]["unsupported_reason"]
    assert rows["1a"]["status"] == "exact"
