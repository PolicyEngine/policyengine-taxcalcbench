"""TY25 XML paths and model projections for the scored form lines."""

import re
from dataclasses import replace
from xml.etree import ElementTree

from ..lines import LINES as TY24_LINES
from ..lines import PAYMENTS_LIMIT, Line, model_amount

FEDERAL_RENUMBERING = {"11": "11a", "12": "12e", "27": "27a"}
INPUT_ECHO_LINES = {"us": frozenset({"25d", "26"}), "ca": frozenset({"71"})}

FEDERAL_LINES = tuple(
    replace(
        line,
        number=FEDERAL_RENUMBERING.get(line.number, line.number),
        unsupported_reason=None
        if line.number in INPUT_ECHO_LINES["us"]
        else line.unsupported_reason,
    )
    for line in TY24_LINES
)

CALIFORNIA_LINES = (
    Line(
        "13",
        "Federal adjusted gross income",
        "TaxableIncome/FederalAGI",
        ("adjusted_gross_income",),
    ),
    Line("17", "California adjusted gross income", "TaxableIncome/CAAGI", ("ca_agi",)),
    Line(
        "18", "California deductions", "TaxableIncome/CADeductions", ("ca_deductions",)
    ),
    Line(
        "19",
        "California taxable income",
        "TaxableIncome/CATaxableIncome",
        ("ca_taxable_income",),
    ),
    Line(
        "31",
        "California income tax",
        "Tax/StateIncomeTax",
        ("ca_income_tax_before_credits",),
    ),
    Line("32", "Exemption credits", "Tax/ExemptionCredits", ("ca_exemptions",)),
    Line(
        "64",
        "Total tax",
        "OtherTaxes/TotalTax",
        ("ca_income_tax_before_refundable_credits",),
    ),
    Line("71", "California withholding", "Payments/CAWithholding"),
    Line(
        "75",
        "California earned income tax credit",
        "Payments/EarnedIncomeTaxCredit",
        ("ca_eitc",),
    ),
    Line("76", "Young child tax credit", "Payments/YoungChildTaxCredit", ("ca_yctc",)),
    Line(
        "78",
        "Total payments",
        "Payments/TotalPayments",
        unsupported_reason=PAYMENTS_LIMIT,
    ),
    Line(
        "97",
        "Overpaid tax",
        "OverpaidTaxAndTaxDue/OverpaidTax",
        unsupported_reason=PAYMENTS_LIMIT,
    ),
    Line("115", "Refund or no amount due", "Refund", unsupported_reason=PAYMENTS_LIMIT),
    Line("111", "Amount owed", "AmountOwed", unsupported_reason=PAYMENTS_LIMIT),
)

LINES = {"us": FEDERAL_LINES, "ca": CALIFORNIA_LINES}

FORM_PATH = {
    "us": "Return/ReturnData/IRS1040",
    "ca": "CA-Return/CA-ReturnData/CAForm540",
}
YEAR_PATH = {
    "us": "ReturnHeader/TaxYr",
    "ca": "CA-ReturnHeader/TaxYear",
}


def extra_variables(jurisdiction: str) -> list[str]:
    return sorted(
        {variable for line in LINES[jurisdiction] for variable in line.variables}
    )


def project_amount(line: Line, result, disability_pension_wages: float) -> float:
    amount = model_amount(line, result)
    if line.number == "1a" and disability_pension_wages:
        # The model includes taxable pre-retirement disability pensions in
        # employment income. Form 1040 reports them on line 1h. The model holds
        # wages as 32-bit floats, so allow their rounding before calling the
        # pension missing, and never let that rounding push line 1a negative.
        shortfall = disability_pension_wages - amount
        if shortfall > 2e-7 * max(abs(amount), disability_pension_wages):
            raise ValueError(
                "Model employment income is below pension wages for line 1a"
            )
        return max(0.0, amount - disability_pension_wages)
    return amount


def xml_paths(jurisdiction: str) -> dict[str, str]:
    return {
        line.number: f"/{FORM_PATH[jurisdiction]}/{line.xml_tag}"
        for line in LINES[jurisdiction]
    }


def _unique(element, path: str, source: str):
    for tag in path.split("/"):
        matches = element.findall(tag)
        if len(matches) > 1:
            raise ValueError(f"Duplicate {tag} in {source}")
        if not matches:
            return None
        element = matches[0]
    return element


def read_expected(
    xml_bytes: bytes, jurisdiction: str, *, source: str = "output.xml"
) -> dict[str, int]:
    """Require one main form and an explicit year. Preserve absent amounts."""
    try:
        root = ElementTree.fromstring(xml_bytes)
    except (ElementTree.ParseError, LookupError):
        raise ValueError(f"Invalid XML in {source}") from None
    root_tag, form_path = FORM_PATH[jurisdiction].split("/", 1)
    year = _unique(root, YEAR_PATH[jurisdiction], source)
    form = _unique(root, form_path, source)
    if (
        root.tag != root_tag
        or year is None
        or len(year)
        or year.text != "2025"
        or form is None
    ):
        raise ValueError(f"Expected one TY25 {jurisdiction} form in {source}")

    expected = {}
    for line in LINES[jurisdiction]:
        element = _unique(form, line.xml_tag, source)
        if element is None:
            continue
        amount = (element.text or "").strip()
        if len(element) or re.fullmatch(r"[+-]?[0-9]+", amount) is None:
            raise ValueError(f"Invalid {line.xml_tag} in {source}")
        try:
            expected[line.number] = int(amount)
        except ValueError:
            raise ValueError(f"Invalid {line.xml_tag} in {source}") from None
    return expected


def tax_table_diagnostic(jurisdiction: str, number: str, result) -> list[str]:
    if (
        jurisdiction == "us"
        and number == "16"
        and 0 < result.tax_unit.taxable_income < 100_000
    ):
        return ["irs_tax_table_range"]
    if (
        jurisdiction == "ca"
        and number == "31"
        and 0 < result.tax_unit.ca_taxable_income <= 100_000
    ):
        return ["ftb_tax_table_range"]
    return []
