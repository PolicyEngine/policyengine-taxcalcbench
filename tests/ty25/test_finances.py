from decimal import Decimal

import pytest

from taxcalcbench_pe.ty25.finances import PENSION_WAGES_REASON, add_finances
from taxcalcbench_pe.ty25.limitations import Limitation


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

    limits, echoes, _ = add_finances(data, facts, household(), "us")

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

    limits, echoes, _ = add_finances(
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

    limits, _, _ = add_finances(data, facts, model_household, jurisdiction)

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

    limits, _, _ = add_finances(data, Sources(), model_household, "us")

    assert model_household["people"][0]["self_employment_income"] == 4600
    assert "vehicle" in limits["9"][0].reason
    assert limits["9"][0].status == "missing_input"
    assert "1a" not in limits


def test_false_student_loan_gate_ignores_stale_taxpayer_and_spouse_amounts():
    data = {
        "return_data": {
            "irs1040": {},
            "irs1040_schedule1": {
                "paid_student_loan_interest": False,
                "student_interest": 100,
                "student_interest_spouse": 200,
            },
        }
    }
    model_household = household()

    limits, _, _ = add_finances(data, Sources(), model_household, "us")

    assert limits == {}
    assert "student_loan_interest" not in model_household["people"][0]


@pytest.mark.parametrize(
    ("reported", "document_amount", "agree"),
    [(100.45, "100.45", True), (100.45, "125", False), (0, "125", False)],
)
def test_true_student_loan_gate_checks_1098e_without_duplicate_interest(
    reported, document_amount, agree
):
    data = {
        "return_data": {
            "irs1040": {},
            "irs1040_schedule1": {
                "paid_student_loan_interest": True,
                "student_interest": reported,
            },
        }
    }
    facts = Sources(SourceDocument("1098-E", **{"1": document_amount}))
    model_household = household()

    limits, _, _ = add_finances(data, facts, model_household, "us")

    assert model_household["people"][0].get("student_loan_interest", 0) == reported
    if agree:
        assert limits == {}
    else:
        [limit] = limits["10"]
        assert limit.status == "ambiguous_source"
        assert "1098-E" in limit.reason


def test_student_loan_questionnaire_total_matches_multiple_servicers_per_owner():
    data = {
        "return_data": {
            "irs1040": {},
            "irs1040_schedule1": {
                "paid_student_loan_interest": True,
                "student_interest": 100.45,
                "student_interest_spouse": 200,
            },
        }
    }
    spouse_document = SourceDocument("1098-E", **{"1": "200"})
    spouse_document.owner = "spouse"
    facts = Sources(
        SourceDocument("1098-E", **{"1": "35.10"}),
        SourceDocument("1098-E", **{"1": "65.35"}),
        spouse_document,
    )
    model_household = household()
    model_household["people"].append({})
    model_household["tax_unit"]["filing_status"] = "JOINT"

    limits, _, _ = add_finances(data, facts, model_household, "us")

    assert limits == {}
    assert [
        person["student_loan_interest"] for person in model_household["people"]
    ] == [
        100.45,
        200,
    ]


def test_niit_limits_total_tax_without_limiting_ctc_or_payments():
    data = {"return_data": {"irs1040": {}, "f8960": {"otherMods": 100}}}

    limits, _, _ = add_finances(data, Sources(), household(), "us")

    assert limits.keys() == {"24", "34", "35a", "37"}
    assert all("8960" in limitation[0].reason for limitation in limits.values())


@pytest.mark.parametrize("prior_mortgages", [0, 2])
def test_mortgage_interest_refund_limits_income_and_deductions(prior_mortgages):
    data = {"return_data": {"irs1040": {}}}
    facts = Sources(
        *[SourceDocument("1098") for _ in range(prior_mortgages)],
        SourceDocument("1098", **{"4": "100"}),
    )

    limits, _, _ = add_finances(data, facts, household(), "us")

    for line in ("8", "9", "11a", "12e", "15", "16", "19", "24", "27a", "28", "29"):
        assert any("Form 1098 box 4" in limit.reason for limit in limits[line])
    assert not limits.keys() & {"1a", "25d", "26"}


@pytest.mark.parametrize("jurisdiction", ["us", "ca"])
def test_lump_sum_benefits_limit_taxable_income_followers(jurisdiction):
    row = {
        "ssa_who_applies_to": "taxpayer",
        "ssa_net_benefits": 500,
        "ssa_lump_sum_benefits": 0,
    }
    data = {"return_data": {"irs1040": {}, "ssa_1099": {"ssa_1099_grp": [row]}}}

    limits, _, _ = add_finances(data, Sources(), household(), jurisdiction)
    assert limits == {}

    row["ssa_lump_sum_benefits"] = 100
    model_household = household()
    limits, _, _ = add_finances(data, Sources(), model_household, jurisdiction)

    assert model_household["people"][0]["social_security"] == 500
    assert not limits.keys() & {"6a", "25d", "26", "71"}
    affected = (
        {"6b", "9", "10", "11a", "12e", "15", "16", "19", "24", "27a", "28", "29"}
        if jurisdiction == "us"
        else {"13", "17", "18", "19", "31", "32", "64", "75", "76"}
    )
    assert affected <= limits.keys()
    assert all(
        "lump-sum election" in limitation[0].reason for limitation in limits.values()
    )


def test_malformed_mortgage_date_names_source_box():
    data = {"return_data": {"irs1040": {}}}
    facts = Sources(SourceDocument("1098", **{"3": "synthetic/bad/date"}))

    with pytest.raises(
        ValueError, match=r"^Invalid date in source_1098\.pdf box 3$"
    ) as failure:
        add_finances(data, facts, household(), "us")

    assert failure.value.__suppress_context__


def test_false_payment_ira_and_hsa_gates_ignore_stale_amounts():
    data = {
        "return_data": {
            "irs1040": {
                "paid_estimated_tax_pmts": False,
                "estimated_tax_payment_1": 200,
                "prior_year_overpayment_applied": 300,
            },
            "ira_contributions_credits_screen": False,
            "ira": {"IRAcontributionTP": 100, "rothIRAcontributionTP": 200},
            "hsa_credits_screen": False,
            "hsa": {"hsaContribCurYrTP": 100},
        }
    }
    model_household = household()

    limits, echoes, _ = add_finances(data, Sources(), model_household, "us")

    assert limits == {}
    assert echoes["26"] == 300
    assert "traditional_ira_contributions_desired" not in model_household["people"][0]
    assert "roth_ira_contributions_desired" not in model_household["people"][0]


def test_false_employer_plan_screener_does_not_discard_self_employed_contribution():
    data = {
        "return_data": {
            "irs1040": {},
            "employer_retirement_contributions_credits_screen": False,
            "irs1040_schedulec": [
                {
                    "who_applies_to": "taxpayer",
                    "gross_receipts_cash": 5000,
                    "keogh_contributions": 500,
                }
            ],
        }
    }
    model_household = household()

    limits, _, _ = add_finances(data, Sources(), model_household, "ca")

    assert (
        model_household["people"][0]["self_employed_pension_contributions_desired"]
        == 500
    )
    [limit] = limits["13"]
    assert limit.status == "ambiguous_source"
    assert "self-employed plan" in limit.reason


@pytest.mark.parametrize("before_retirement_age", [True, False])
def test_code_3_disability_pension_routes_by_minimum_retirement_age(
    before_retirement_age,
):
    facts = Sources(
        SourceDocument("W-2", **{"1": "9000", "3": "9000", "5": "9000"}),
        SourceDocument("1099-R", **{"1": "2000", "2a": "1000", "7": "3"}),
    )
    data = {
        "return_data": {
            "irs1040": {},
            "f1099r": [
                {"supplemental_inputs": {"notRetirementAge": before_retirement_age}}
            ],
        }
    }
    model_household = household()

    limits, _, pension_wages = add_finances(data, facts, model_household, "us")

    if before_retirement_age:
        assert limits == {
            "1a": [Limitation("unsupported_treatment", PENSION_WAGES_REASON)]
        }
    else:
        assert limits == {}
    person = model_household["people"][0]
    assert person["payroll_tax_gross_wages"] == 9000
    assert person["taxable_earnings_for_social_security"] == 9000
    if before_retirement_age:
        assert pension_wages == 1000
        assert person["employment_income"] == 10000
        assert "taxable_pension_income" not in person
    else:
        assert pension_wages == 0
        assert person["employment_income"] == 9000
        assert person["taxable_pension_income"] == 1000


def test_code_3_disability_pension_leaves_california_lines_scored():
    facts = Sources(
        SourceDocument("W-2", **{"1": "9000", "3": "9000", "5": "9000"}),
        SourceDocument("1099-R", **{"1": "2000", "2a": "1000", "7": "3"}),
    )
    data = {
        "return_data": {
            "irs1040": {},
            "f1099r": [{"supplemental_inputs": {"notRetirementAge": True}}],
        }
    }

    limits, _, pension_wages = add_finances(data, facts, household(), "ca")

    assert pension_wages == 1000
    assert limits == {}


@pytest.mark.parametrize("supplement", [{}, {"notRetirementAge": None}])
@pytest.mark.parametrize("jurisdiction", ["us", "ca"])
def test_code_3_without_the_retirement_age_answer_limits_earned_income_lines(
    supplement, jurisdiction
):
    facts = Sources(
        SourceDocument("W-2", **{"1": "9000", "3": "9000", "5": "9000"}),
        SourceDocument("1099-R", **{"1": "2000", "2a": "1000", "7": "3"}),
    )
    data = {
        "return_data": {
            "irs1040": {},
            "f1099r": [{"supplemental_inputs": supplement}],
        }
    }

    limits, _, _ = add_finances(data, facts, household(), jurisdiction)

    lines = {"us": {"27a", "28", "32"}, "ca": {"75", "76"}}[jurisdiction]
    assert lines <= limits.keys()
    for line in lines:
        assert any("minimum-retirement-age" in item.reason for item in limits[line])


def test_code_3_without_retirement_age_limits_dependent_and_childcare_lines():
    facts = Sources(SourceDocument("1099-R", **{"1": "10000", "2a": "10000", "7": "3"}))
    data = {"return_data": {"irs1040": {}, "f1099r": [{"supplemental_inputs": {}}]}}

    dependent_household = household()
    dependent_household["tax_unit"]["head_is_dependent_elsewhere"] = True
    dependent_limits, _, _ = add_finances(data, facts, dependent_household, "us")
    assert {
        "12e",
        "15",
        "16",
        "19",
        "24",
        "27a",
        "28",
        "32",
    } <= dependent_limits.keys()

    us_care_household = household()
    us_care_household["tax_unit"]["tax_unit_childcare_expenses"] = 3000
    us_care_limits, _, _ = add_finances(data, facts, us_care_household, "us")
    assert {"19", "24", "27a", "28", "32"} <= us_care_limits.keys()
    assert not us_care_limits.keys() & {"12e", "15", "16"}

    ca_care_household = household()
    ca_care_household["tax_unit"]["tax_unit_childcare_expenses"] = 3000
    ca_care_limits, _, _ = add_finances(data, facts, ca_care_household, "ca")
    assert {"64", "75", "76"} <= ca_care_limits.keys()
    assert not ca_care_limits.keys() & {"18", "19", "31", "32"}

    kiddie_household = household()
    kiddie_household["people"][0]["age"] = 17
    kiddie_limits, _, _ = add_finances(data, facts, kiddie_household, "us")
    assert {"19", "24", "27a", "28", "32"} <= kiddie_limits.keys()
    assert not kiddie_limits.keys() & {"12e", "15", "16"}


@pytest.mark.parametrize("jurisdiction", ["us", "ca"])
def test_known_zero_taxable_code_3_needs_no_retirement_age_limit(jurisdiction):
    facts = Sources(
        SourceDocument("W-2", **{"1": "9000", "3": "9000", "5": "9000"}),
        SourceDocument("1099-R", **{"1": "2000", "2a": "0", "7": "3"}),
    )
    outputs = []
    for supplement in (
        {"notRetirementAge": True},
        {"notRetirementAge": False},
        {},
    ):
        data = {
            "return_data": {
                "irs1040": {},
                "f1099r": [{"supplemental_inputs": supplement}],
            }
        }
        model_household = household()
        limits, _, pension_wages = add_finances(
            data, facts, model_household, jurisdiction
        )
        assert limits == {}
        assert pension_wages == 0
        outputs.append(model_household)
    assert outputs[0] == outputs[1] == outputs[2]
