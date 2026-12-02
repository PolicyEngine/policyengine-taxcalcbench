from decimal import Decimal

import pytest

from taxcalcbench_pe.ty25.finances import add_finances


class SourceDocument:
    def __init__(self, form, **boxes):
        self.form = form
        self.source = "source_" + form + ".pdf"
        self.owner = "taxpayer"
        self.values = boxes

    def amount(self, box):
        return Decimal(self.values.get(box, "0"))


class Sources:
    def __init__(self, *documents):
        self.documents = documents


def household():
    return {
        "people": [{}],
        "tax_unit": {"filing_status": "SINGLE"},
        "household": {"state_code": "CA"},
    }


def test_withholding_echo_uses_box_6_excess_and_federal_estimates():
    facts = Sources(
        SourceDocument(
            "W-2", **{"1": "300000", "2": "60000", "5": "300000", "6": "5250"}
        ),
        SourceDocument("1099-INT", **{"4": "600"}),
        SourceDocument("W-2G", **{"4": "20"}),
    )
    data = {
        "return_data": {
            "irs1040": {
                "paid_estimated_tax_pmts": True,
                "estimated_tax_payment_1": 100,
                "estimated_tax_payment_2": 200,
                "prior_year_overpayment_applied": 300,
            }
        }
    }

    limits, echoes = add_finances(data, facts, household(), "us")

    assert limits == {}
    assert echoes == {"25d": 61520, "26": 600}


def test_ca_echo_uses_document_state_and_includes_w2g():
    facts = Sources(
        SourceDocument(
            "W-2",
            **{"1": "10000", "15": "CA", "17": "300", "15.2": "OR", "17.2": "100"},
        ),
        SourceDocument("1099-INT", **{"15": "CA", "17": "20"}),
        SourceDocument(
            "1099-R",
            **{"1": "100", "2a": "100", "7": "7", "14": "10", "15": "CA/12345"},
        ),
        SourceDocument("W-2G", **{"13": "CA/12345", "15": "10"}),
    )
    model_household = household()

    limits, echoes = add_finances(
        {"return_data": {"irs1040": {}}}, facts, model_household, "ca"
    )

    assert limits == {}
    assert echoes == {"71": 340}
    assert model_household["tax_unit"]["state_withheld_income_tax"] == 440


@pytest.mark.parametrize(
    ("jurisdiction", "line", "form", "status"),
    [
        ("us", "24", "5329", "missing_input"),
        ("ca", "64", "3805P", "unsupported_treatment"),
    ],
)
def test_guard_early_retirement_tax_leaves_agi_comparable(
    jurisdiction, line, form, status
):
    facts = Sources(SourceDocument("1099-R", **{"1": "100", "2a": "100", "7": "1"}))
    data = {"return_data": {"irs1040": {}}}
    model_household = household()

    limits, _ = add_finances(data, facts, model_household, jurisdiction)

    assert not limits.keys() & {"1a", "9", "11a", "13", "17", "25d", "71"}
    [limit] = limits[line]
    assert form in limit.reason
    assert limit.status == status
    assert model_household["people"][0]["taxable_pension_income"] == 100


def test_explicit_schedule_c_expense_maps_but_vehicle_calculation_is_limited():
    business = {
        "who_applies_to": "taxpayer",
        "gross_receipts_cash": 5000,
        "noFormDepreciation": 400,
        "vehicle_info_group": [{"vehicle_business_miles": 600}],
    }
    data = {"return_data": {"irs1040": {}, "irs1040_schedulec": [business]}}
    model_household = household()

    limits, _ = add_finances(data, Sources(), model_household, "us")

    assert model_household["people"][0]["self_employment_income"] == 4600
    assert "vehicle" in limits["9"][0].reason
    assert limits["9"][0].status == "missing_input"
    assert "1a" not in limits
