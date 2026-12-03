"""Check financial mappings against synthetic source documents."""

import numpy
import pytest
from hypothesis import given
from hypothesis import strategies as st

from taxcalcbench_pe.finances import add_finances, affected_by_limitation
from taxcalcbench_pe.lines import LINES


def questionnaire(**forms):
    return {
        "input": {
            "return_data": {
                "irs1040": {"filing_status": {"value": "married_jointly"}},
                **forms,
            }
        }
    }


def filers():
    return {"people": [{}, {}], "tax_unit": {}}


@given(wages=st.integers(0, 120000), deferral=st.integers(0, 10000))
def test_w2_deferral_does_not_reduce_box_one_again(wages, deferral):
    raw = questionnaire(
        w2=[
            {
                "who_applies_to": {"value": "spouse"},
                "wages": {"value": wages},
                "medicare_wages_and_tips": {"value": wages + deferral},
                "social_security_wages": {"value": wages + deferral},
                "employers_use_grp": [
                    {
                        "box_12_code": {"value": "D"},
                        "box_12_amount": {"value": deferral},
                    }
                ],
            }
        ]
    )
    hh = filers()
    assert not add_finances(raw, hh)
    spouse = hh["people"][1]
    assert (
        spouse["employment_income"] - spouse["traditional_401k_contributions_desired"]
        == wages
    )
    assert spouse["payroll_tax_gross_wages"] == wages + deferral


def test_return_totals_preserve_document_ownership_and_exclude_double_counted_dividends():
    raw = questionnaire(
        irs1040_schedule1={
            "irs1099_g": [
                {
                    "g_who_applies_to": "spouse",
                    "g_unemployment_comp": 500,
                    "g_amount_repaid_current_year": 100,
                }
            ]
        },
        irs1040_scheduleb={
            "irs1099_int": [
                {
                    "interest_1099int_who_applies_to": "joint",
                    "interest_1099int_interest": 99,
                }
            ],
            "irs1099_div": [
                {
                    "dividend_1099div_who_applies_to": "taxpayer",
                    "dividend_1099div_ordinary_div": 80,
                    "dividend_1099div_qualified_div": 73,
                }
            ],
        },
    )
    hh = filers()
    assert not add_finances(raw, hh)
    head, spouse = hh["people"]
    assert head["qualified_dividend_income"] == 73
    assert head["non_qualified_dividend_income"] == 7
    assert head["taxable_interest_income"] + spouse["taxable_interest_income"] == 99
    assert spouse["unemployment_compensation"] == 400
    assert "unemployment_compensation" not in head


def test_business_separates_receipts_withholding_expenses_and_qbi():
    raw = questionnaire(
        irs1040_schedulec=[
            {
                "who_applies_to": "spouse",
                "gross_receipts_cash": 1200,
                "other_income": 10,
                "irs1099_nec": [{"nec_comp": 400, "nec_fed_wh": 50}],
                "irs1099_k": [{"k_comp": 250}],
                "returns_allowances": 30,
                "advertising": 100,
                "other_expense_detail": [{"other_expense_detail_amt": 20}],
                "specified_service": True,
                "wages_paid": 10,
                "wages_expense": 25,
                "se_health_insurance": 50,
                "former_employer": True,
            }
        ]
    )
    hh = filers()
    reasons = add_finances(raw, hh)
    assert hh["people"][1]["sstb_self_employment_income"] == 1685
    assert hh["people"][1]["self_employed_health_insurance_premiums"] == 50
    assert len(reasons) == 1
    assert affected_by_limitation("15", reasons[0])
    assert not affected_by_limitation("9", reasons[0])


def test_disputed_educator_answer_is_visible_and_wages_remain_comparable():
    raw = questionnaire(
        irs1040_schedule1={"qualified_educator": False, "tp_educator_exp_amount": 200}
    )
    hh = filers()
    [reason] = add_finances(raw, hh)
    assert affected_by_limitation("11", reason)
    assert not affected_by_limitation("9", reason)
    assert not affected_by_limitation("1a", reason)
    assert "educator_expense" not in hh["people"][0]


@pytest.mark.parametrize(
    ("bought", "sold", "term", "conflicting"),
    [
        ("2024-05-05", "2024-06-06", "long_term", True),
        ("2023-02-28", "2024-02-28", "short_term", False),
        ("2023-02-28", "2024-02-29", "short_term", True),
        ("2020-02-29", "2021-02-28", "short_term", False),
        ("2020-02-29", "2021-03-01", "long_term", False),
        (None, None, "long_term", False),
    ],
)
def test_1099b_checks_reported_term_without_changing_net_gain(
    bought, sold, term, conflicting
):
    raw = questionnaire(
        irs8949={
            "irs1099_b_grp": [
                {
                    "who_applies_to": "taxpayer",
                    "irs1099_b": [
                        {
                            "input_sale_term": term,
                            "acquired_dt": bought,
                            "sold_disposed_dt": sold,
                            "proceeds": 10000,
                            "cost_basis": 1000,
                        }
                    ],
                }
            ]
        }
    )
    household = filers()
    reasons = add_finances(raw, household)
    assert household["people"][0][term + "_capital_gains"] == 9000
    assert bool(reasons) == conflicting
    if conflicting:
        [reason] = reasons
        assert all(affected_by_limitation(line, reason) for line in ("15", "16", "24"))
        assert all(
            not affected_by_limitation(line, reason)
            for line in ("1a", "9", "10", "11", "27", "29")
        )


def test_disputed_student_loan_interest_keeps_total_income_comparable():
    raw = questionnaire(
        irs1040_schedule1={"paid_student_loan_interest": False, "student_interest": 200}
    )
    [reason] = add_finances(raw, filers())
    assert reason.startswith("student loan: ")
    assert not affected_by_limitation("9", reason)
    assert all(
        affected_by_limitation(line, reason) for line in ("10", "11", "15", "24")
    )


@pytest.mark.parametrize(
    ("forms", "limited"),
    [
        pytest.param({}, set(), id="neither"),
        pytest.param(
            {
                "irs1040_schedule1": {
                    "paid_student_loan_interest": True,
                    "student_interest": 200,
                }
            },
            {"10"},
            id="student-loan-interest",
        ),
        pytest.param({"will_itemize": True}, {"12"}, id="stated-itemization"),
        pytest.param(
            {
                "ssa_1099": {
                    "ssa_1099_grp": [
                        {
                            "ssa_who_applies_to": "taxpayer",
                            "ssa_medicare_premiums": 2000,
                        }
                    ]
                }
            },
            {"12"},
            id="medicare-premiums",
        ),
        pytest.param(
            {
                "w2": [
                    {
                        "who_applies_to": "taxpayer",
                        "w2_state_local_tax_grp": [{"state_income_tax": 300}],
                    }
                ]
            },
            {"12"},
            id="state-withholding",
        ),
        pytest.param(
            {
                "irs1040_schedule1": {
                    "paid_student_loan_interest": True,
                    "student_interest": 200,
                },
                "will_itemize": True,
            },
            {"10", "12"},
            id="both",
        ),
    ],
)
def test_nondividend_distribution_limits_only_reachable_adjustments_and_deductions(
    forms, limited
):
    raw = questionnaire(
        irs1040_scheduleb={
            "irs1099_div": [
                {
                    "dividend_1099div_who_applies_to": "taxpayer",
                    "dividend_1099div_nondividend_distributions": 100,
                }
            ]
        },
        **forms,
    )
    reasons = add_finances(raw, filers())
    assert {
        line
        for line in ("9", "10", "11", "12")
        if any(affected_by_limitation(line, reason) for reason in reasons)
    } == {"9", "11"} | limited


def test_qbi_limitation_keeps_independent_refundable_credits_comparable():
    raw = questionnaire(irs8995a_schedulec={"prior_yr_qbi_loss_carryforward": 200})
    [reason] = add_finances(raw, filers())
    assert reason.startswith("QBI: ")
    assert all(not affected_by_limitation(line, reason) for line in ("27", "29"))
    assert all(
        affected_by_limitation(line, reason) for line in ("15", "16", "19", "24", "28")
    )


def test_disputed_educator_expense_can_change_taxable_social_security_and_total_income():
    raw = questionnaire(
        irs1040_schedule1={"qualified_educator": False, "tp_educator_exp_amount": 200},
        ssa_1099={
            "ssa_1099_grp": [
                {"ssa_who_applies_to": "taxpayer", "ssa_net_benefits": 4000}
            ]
        },
    )
    [reason] = add_finances(raw, filers())
    assert affected_by_limitation("9", reason)
    assert affected_by_limitation("11", reason)
    assert not affected_by_limitation("1a", reason)


def test_marketplace_reconciliation_keeps_refundable_credits_scored_until_agi_can_change():
    market = {"received_1095a": True}
    wages = [{"who_applies_to": "taxpayer", "wages": 25000}]
    ordinary = questionnaire(irs8962=market, w2=wages)
    reasons = add_finances(ordinary, filers())
    assert {
        line.number
        for line in LINES
        if any(affected_by_limitation(line.number, reason) for reason in reasons)
    } == {"19", "24", "28", "32", "33", "34", "35a", "37"}

    itemizes = questionnaire(irs8962=market, w2=wages, will_itemize=True)
    for number in ("27", "29"):
        assert not any(
            affected_by_limitation(number, reason)
            for reason in add_finances(itemizes, filers())
        )
    assert any(
        affected_by_limitation("12", reason)
        for reason in add_finances(itemizes, filers())
    )

    self_employed = questionnaire(
        irs8962=market,
        w2=wages,
        irs1040_schedulec=[
            {
                "who_applies_to": "taxpayer",
                "gross_receipts_cash": 6000,
                "se_health_insurance": 3000,
            }
        ],
    )
    reasons = add_finances(self_employed, filers())
    for number in ("10", "11", "27", "29"):
        assert any(affected_by_limitation(number, reason) for reason in reasons)
    assert not any(affected_by_limitation("9", reason) for reason in reasons)
    self_employed["input"]["return_data"]["ssa_1099"] = {
        "ssa_1099_grp": [{"ssa_who_applies_to": "taxpayer", "ssa_net_benefits": 8000}]
    }
    assert any(
        affected_by_limitation("9", reason)
        for reason in add_finances(self_employed, filers())
    )


def test_marketplace_self_employed_premiums_limit_adjustments_agi_and_taxable_income():
    raw = questionnaire(
        irs8962={"received_1095a": True},
        irs1040_schedulec=[
            {
                "who_applies_to": "taxpayer",
                "gross_receipts_cash": 25000,
                "se_health_insurance": 3000,
            }
        ],
    )
    reason = "marketplace: self-employed premiums"
    assert reason in add_finances(raw, filers())
    assert all(
        affected_by_limitation(line, reason) for line in ("10", "11", "15", "16")
    )


@pytest.mark.parametrize(
    ("expenses", "other_business", "limited"),
    [
        pytest.param(0, None, False, id="zero-profit"),
        pytest.param(1000, None, False, id="loss"),
        # The model pools an owner's Schedule C income, so another business's
        # profit or uncertainty lets it deduct premiums Form 7206 would deny.
        pytest.param(
            1000,
            {"who_applies_to": "taxpayer", "gross_receipts_cash": 8000},
            True,
            id="same-owner-profit",
        ),
        pytest.param(
            1000,
            {"who_applies_to": "taxpayer", "meal_entertainment": 1000},
            True,
            id="same-owner-uncertainty",
        ),
        pytest.param(
            1000,
            {"who_applies_to": "spouse", "gross_receipts_cash": 8000},
            False,
            id="spouse-profit",
        ),
        pytest.param(
            1000,
            {"who_applies_to": "spouse", "meal_entertainment": 1000},
            False,
            id="spouse-uncertainty",
        ),
    ],
)
def test_marketplace_premiums_need_a_deduction_under_form_7206_or_the_model(
    expenses, other_business, limited
):
    businesses = [
        {
            "who_applies_to": "taxpayer",
            "supplies": expenses,
            "se_health_insurance": 3000,
        }
    ]
    if other_business:
        businesses.append(other_business)
    raw = questionnaire(
        irs8962={"received_1095a": True},
        w2=[{"who_applies_to": "taxpayer", "wages": 25000}],
        irs1040_schedulec=businesses,
    )
    reasons = add_finances(raw, filers())
    assert ("marketplace: self-employed premiums" in reasons) is limited


def test_marketplace_premiums_can_affect_agi_when_business_profit_is_uncertain():
    raw = questionnaire(
        irs8962={"received_1095a": True},
        irs1040_schedulec=[
            {
                "who_applies_to": "taxpayer",
                "meal_entertainment": 1000,
                "se_health_insurance": 3000,
            }
        ],
    )
    reasons = add_finances(raw, filers())
    assert any(reason.startswith("business: ") for reason in reasons)
    assert "marketplace: self-employed premiums" in reasons


def test_marketplace_full_year_without_advance_credit_only_has_net_credit_route():
    raw = questionnaire(
        irs8962={
            "received_1095a": True,
            "full_year_coverage_1095a": True,
            "annual_advanced_ptc": 0,
            "annual_premium": 100,
        }
    )
    assert add_finances(raw, filers()) == ["marketplace: net credit"]


def test_positive_w2_box_10_marks_taxable_care_benefits_without_limiting_box_1():
    raw = questionnaire(
        w2=[{"who_applies_to": "taxpayer", "dependent_care_benefits": 5000}]
    )
    [reason] = add_finances(raw, filers())
    assert "box 10" in reason
    assert all(
        affected_by_limitation(number, reason)
        for number in ("9", "11", "24", "27", "29")
    )
    assert not affected_by_limitation("1a", reason)


def schedule_c(owner, amount, *, premiums=0, sstb=False):
    business = {
        "who_applies_to": owner,
        "specified_service": sstb,
        "se_health_insurance": premiums,
    }
    business["gross_receipts_cash" if amount >= 0 else "supplies"] = abs(amount)
    return business


def premiums_limited(businesses):
    raw = questionnaire(irs8962={"received_1095a": True}, irs1040_schedulec=businesses)
    return "marketplace: self-employed premiums" in add_finances(raw, filers())


@pytest.mark.parametrize(
    ("businesses", "limited"),
    [
        # The locked model holds each total as a 32-bit float. Here the regular
        # total rounds up and the SSTB loss rounds down, so the model deducts
        # premiums although the decimal pool is zero.
        pytest.param(
            [
                schedule_c("taxpayer", 4_194_304.13),
                schedule_c("taxpayer", -4_194_304.25, premiums=3000, sstb=True),
                *[schedule_c("taxpayer", 0.03) for _ in range(4)],
            ],
            True,
            id="pool-rounds-up",
        ),
        # Here the SSTB profit loses its cent, so the model's pool is zero.
        pytest.param(
            [
                schedule_c("taxpayer", -262_144, premiums=3000),
                schedule_c("taxpayer", 262_144.01, sstb=True),
            ],
            False,
            id="pool-rounds-to-zero",
        ),
    ],
)
def test_premium_pool_follows_the_models_32_bit_amounts(businesses, limited):
    assert premiums_limited(businesses) is limited


@given(
    st.lists(st.integers(2**24, 2**33), min_size=1, max_size=4),
    st.lists(st.booleans(), min_size=5, max_size=5),
    st.integers(-500, 500),
)
def test_premium_pool_matches_the_models_arithmetic(cents, sstb, residual):
    # A loss carries the premiums, and the last business closes the pool to
    # within five dollars of zero, where 32-bit rounding decides its sign.
    cents = [-c if i % 2 == 0 else c for i, c in enumerate(cents)]
    cents.append(residual - sum(cents))
    businesses = [
        schedule_c("taxpayer", c / 100, premiums=3000 if i == 0 else 0, sstb=s)
        for i, (c, s) in enumerate(zip(cents, sstb))
    ]
    totals = {False: 0.0, True: 0.0}
    for c, s in zip(cents, sstb):
        totals[s] += c / 100
    pool = numpy.array([totals[False]], dtype=numpy.float32) + numpy.array(
        [totals[True]], dtype=numpy.float32
    )
    assert premiums_limited(businesses) is bool(pool[0] > 0)
