"""Map the financial questionnaire and tax documents for the pinned TY2024 corpus.

Only input.json enters this module. Each limitation names the first affected tax
concept. The scorer can retain comparisons of independently supported lines.
"""

import struct
from collections import defaultdict
from datetime import date


def _values(obj):
    if isinstance(obj, list):
        return [_values(v) for v in obj]
    if isinstance(obj, dict):
        if "value" in obj:
            return obj["value"]
        return {k: _values(v) for k, v in obj.items()}
    return obj


def _add(entity, variable, amount):
    entity[variable] = entity.get(variable, 0) + amount


def _owner(people, owner):
    return people[{"taxpayer": 0, "spouse": 1}[owner]]


# Conservative propagation to the 19 upstream 1040 targets. Income can affect
# the taxable share of Social Security, the student loan deduction, credits,
# and the itemize-or-standard election; payments cannot affect income.
_PAYMENTS = {"33", "34", "35a", "37"}
_TAX = {"24", "34", "35a", "37"}
_CREDITS = _TAX | _PAYMENTS | {"19", "27", "28", "29", "32"}
_TAXABLE_INCOME = _CREDITS | {"15", "16"}
_QBI = _TAXABLE_INCOME - {"27", "29"}
_ADJUSTMENTS = _TAXABLE_INCOME | {"10", "11", "12"}
_AGI = _ADJUSTMENTS | {"9"}
_NONDIVIDEND_BASIS = "capital: cost basis for nondividend distribution unavailable"
_NONDIVIDEND_ADJUSTMENT = (
    "capital: gain from nondividend distribution can change the student loan deduction"
)
_NONDIVIDEND_ITEMIZING = (
    "capital: gain from nondividend distribution can change itemized deductions"
)
_NONDIVIDEND_ROUTES = {
    _NONDIVIDEND_BASIS: _AGI - {"10", "12"},
    _NONDIVIDEND_ADJUSTMENT: {"10"},
    _NONDIVIDEND_ITEMIZING: {"12"},
}
# Form 8962 Part II line 26 flows to Schedule 3 line 9. Part III line
# 29 flows to Schedule 2 line 1a. The deduction routes follow Form 7206
# line 14 and Schedule A lines 1–4 (see the Form 8962 instructions).
_MARKETPLACE_ROUTES = {
    "1a": (),  # W-2 box 1 precedes reconciliation.
    "9": (
        "taxable Social Security",
    ),  # 1040 line 6b worksheet deducts Schedule 1 line 17.
    "10": ("self-employed premiums",),  # Form 7206 → Schedule 1 lines 17 and 26.
    "11": ("self-employed premiums",),  # 1040 line 9 minus line 10.
    "12": (
        "itemized premiums",
    ),  # Schedule A medical expenses and AGI floor → line 17.
    "15": ("self-employed premiums", "itemized premiums"),  # 1040 lines 11–15.
    "16": ("self-employed premiums", "itemized premiums"),  # Tax on line 15.
    "19": (
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # Schedule 8812 Worksheet A uses 1040 line 18.
    "24": (
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # 1040 lines 17–24.
    "25d": (),  # Withholding is separate from advance PTC.
    "26": (),  # Estimated payments and prior-year credit are separate from PTC.
    "27": ("self-employed premiums",),  # EIC Worksheet uses AGI, not tax or payments.
    "28": (
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # Schedule 8812 uses unused line 19 credit.
    "29": (
        "self-employed premiums",
    ),  # Form 8863 lines 2–8 use MAGI, not tax or payments.
    "32": (
        "net credit",
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # Schedule 3 lines 9/15; 1040 lines 27–31.
    "33": (
        "net credit",
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # 1040 line 32 → payments.
    "34": (
        "net credit",
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # 1040 payments minus line 24.
    "35a": (
        "net credit",
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # Refund of the line 34 overpayment.
    "37": (
        "net credit",
        "repayment",
        "self-employed premiums",
        "itemized premiums",
    ),  # 1040 line 24 minus payments.
}
_EFFECTS = {
    "business": _AGI,
    "capital": _AGI,
    # Term changes the preferential rate and the taxable-income limit on QBI.
    # The combined Schedule D gain, AGI, and EITC investment income are invariant.
    "holding period": _QBI,
    "educator": _ADJUSTMENTS,
    "educator with Social Security": _AGI,
    "student loan": _ADJUSTMENTS,
    "dependent care": _AGI,  # taxable unused carryover can enter 1040 line 1e
    "QBI": _QBI,
    "uncollected FICA": _TAX,
    "excess FICA": _PAYMENTS | {"32"},
    "estimated payment": _PAYMENTS | {"26"},
}


def affected_by_limitation(line_number: str, reason: str) -> bool:
    """Whether a financial input limitation can affect this 1040 line."""
    if reason in _NONDIVIDEND_ROUTES:
        return line_number in _NONDIVIDEND_ROUTES[reason]
    kind, detail = reason.split(": ", 1)
    if kind == "marketplace":
        return detail in _MARKETPLACE_ROUTES[line_number]
    return line_number in _EFFECTS[kind]


def has_reported_social_security(return_data: dict) -> bool:
    """Return whether a filer reports nonzero Social Security benefits."""
    reports = _values(return_data.get("ssa_1099", {})).get("ssa_1099_grp", [])
    return any(row.get("ssa_net_benefits") for row in reports)


def _wages(data, people, tax_unit, reasons):
    social_security_wages = defaultdict(float)
    ss_withheld = defaultdict(lambda: defaultdict(float))
    for w2 in data.get("w2", []):
        owner = w2["who_applies_to"]
        person = _owner(people, owner)
        deferrals = 0
        for item in w2.get("employers_use_grp", []):
            code, amount = item["box_12_code"], item["box_12_amount"]
            if code == "D":
                deferrals += amount
            elif code in {"A", "B", "M", "N"} and amount:
                reasons.add("uncollected FICA: W-2 box 12 amounts on Schedule 2")
        # Box 1 already excludes elective deferrals. PE's employment_income
        # starts before deferrals and its irs_employment_income deducts them.
        _add(person, "employment_income", w2.get("wages", 0) + deferrals)
        _add(person, "traditional_401k_contributions_desired", deferrals)
        _add(person, "payroll_tax_gross_wages", w2.get("medicare_wages_and_tips", 0))
        social_security_wages[owner] += w2.get("social_security_wages", 0) + w2.get(
            "social_security_tips", 0
        )
        ss_withheld[owner][w2.get("ein")] += w2.get("social_security_tax", 0)
        for loc in w2.get("w2_state_local_tax_grp", []):
            _add(tax_unit, "state_withheld_income_tax", loc.get("state_income_tax", 0))
            _add(tax_unit, "local_income_tax", loc.get("local_income_tax", 0))
    for owner, wages in social_security_wages.items():
        # TY24 wage base and employee rate: https://www.ssa.gov/news/en/cola/factsheets/2024.html
        _owner(people, owner)["taxable_earnings_for_social_security"] = min(
            wages, 168600
        )
        if sum(ss_withheld[owner].values()) > 10453.20:
            reasons.add(
                "excess FICA: employee Social Security withholding over the annual cap"
            )


def _investment(data, people, reasons):
    schedule_b = data.get("irs1040_scheduleb", {})
    for row in schedule_b.get("irs1099_int", []):
        owner = row["interest_1099int_who_applies_to"]
        # The pinned joint account belongs to taxpayers filing jointly; the
        # equal allocation preserves their joint taxable interest and penalty.
        owners = people[:2] if owner == "joint" else [_owner(people, owner)]
        for p in owners:
            _add(
                p,
                "taxable_interest_income",
                row.get("interest_1099int_interest", 0) / len(owners),
            )
            _add(
                p,
                "early_withdrawal_penalty",
                row.get("interest_1099int_early_withdrawal", 0) / len(owners),
            )
    for row in schedule_b.get("irs1099_div", []):
        p = _owner(people, row["dividend_1099div_who_applies_to"])
        qualified = row.get("dividend_1099div_qualified_div", 0)
        _add(p, "qualified_dividend_income", qualified)
        _add(
            p,
            "non_qualified_dividend_income",
            row.get("dividend_1099div_ordinary_div", 0) - qualified,
        )
        _add(
            p,
            "long_term_capital_gains",
            row.get("dividend_1099div_capital_gain_distr", 0),
        )
        if row.get("dividend_1099div_nondividend_distributions"):
            reasons.add(_NONDIVIDEND_BASIS)
    for group in data.get("irs8949", {}).get("irs1099_b_grp", []):
        p = _owner(people, group["who_applies_to"])
        for sale in group["irs1099_b"]:
            term = sale["input_sale_term"]
            if sale.get("acquired_dt") and sale.get("sold_disposed_dt"):
                bought = date.fromisoformat(sale["acquired_dt"])
                sold = date.fromisoformat(sale["sold_disposed_dt"])
                # The day after the anniversary begins the long-term period.
                # Comparing calendar components handles a February 29 purchase.
                anniversary = (bought.year + 1, bought.month, bought.day)
                long_term = (sold.year, sold.month, sold.day) > anniversary
                if (term == "long_term") != long_term:
                    reasons.add(
                        "holding period: 1099-B sale term conflicts with transaction dates"
                    )
            name = {
                "long_term": "long_term_capital_gains",
                "short_term": "short_term_capital_gains",
            }[term]
            gain = sale["proceeds"] - sale["cost_basis"]
            wash = sale.get("wash_sale_loss", 0)
            discount = sale.get("accrued_market_discount", 0)
            # Form 8949 columns (f)-(g): market discount is taxable interest
            # up to realized gain. A disallowed wash loss increases the recognized gain.
            discount_interest = min(discount, max(gain, 0))
            if wash > max(-gain, 0):
                reasons.add("capital: 1099-B reports wash loss exceeding realized loss")
            _add(p, name, gain + wash - discount_interest)
            _add(p, "taxable_interest_income", discount_interest)
    schedule_d = data.get("irs1040_schedule_d", {})
    _add(
        people[0],
        "long_term_capital_gains",
        -schedule_d.get("lt_capital_loss_carryover_input", 0),
    )
    _add(
        people[0],
        "short_term_capital_gains",
        -schedule_d.get("st_capital_loss_carryover_input", 0),
    )


_EXPENSES = [
    "advertising",
    "commissions_fees",
    "contract_labor",
    "depletion",
    "employee_benefit",
    "insurance",
    "mortgage_interest",
    "other_interest",
    "legal_professional",
    "office_expense",
    "pension_psp",
    "machinery_equip_rent",
    "other_rent",
    "repairs_maintenance",
    "supplies",
    "tax_licenses",
    "travel",
    "utilities",
    "wages_expense",
]
_MISC_BOXES = [
    "rents",
    "royalties",
    "other_income",
    "fish_boat_proceeds",
    "medandhlth_care_pmts",
    "subpmts_inlieuof_div_int",
    "crop_ins_proceeds",
    "grsproceeds_pd_to_atty",
    "fish_purch_for_resale",
    "nonqual_deferred_comp",
]


def _businesses(data, people, reasons):
    may_deduct_premiums = False
    # Form 7206 caps premiums at the profit of the business that carries them.
    # The model caps them at the owner's pooled self-employment income instead.
    owner_uncertain = defaultdict(bool)
    owner_premiums = defaultdict(float)
    for business in data.get("irs1040_schedulec", []):
        owner = business["who_applies_to"]
        p = _owner(people, owner)
        revenue = business.get("gross_receipts_cash", 0) + business.get(
            "other_income", 0
        )
        revenue += sum(r.get("nec_comp", 0) for r in business.get("irs1099_nec", []))
        revenue += sum(r.get("k_comp", 0) for r in business.get("irs1099_k", []))
        revenue += sum(
            r.get(k, 0) for r in business.get("irs1099_misc", []) for k in _MISC_BOXES
        )
        expenses = sum(business.get(k, 0) for k in _EXPENSES)
        expenses += sum(
            r["other_expense_detail_amt"]
            for r in business.get("other_expense_detail", [])
        )
        profit_uncertain = (
            business.get("vehicle_info_group")
            or business.get("business_home_area")
            or business.get("meal_entertainment")
        )
        if profit_uncertain:
            reasons.add("business: Schedule C vehicle, home office, or meals worksheet")
        profit = revenue - expenses - business.get("returns_allowances", 0)
        premiums = business.get("se_health_insurance", 0)
        if premiums and (profit > 0 or profit_uncertain):
            may_deduct_premiums = True
        owner_uncertain[owner] = owner_uncertain[owner] or bool(profit_uncertain)
        owner_premiums[owner] += premiums
        sstb = business.get("specified_service", False)
        prefix = "sstb_" if sstb else ""
        _add(p, prefix + "self_employment_income", profit)
        _add(p, "self_employed_health_insurance_premiums", premiums)
        _add(
            p,
            prefix + "w2_wages_from_qualified_business",
            business.get("wages_paid", 0),
        )
        _add(
            p,
            prefix + "unadjusted_basis_qualified_property",
            business.get("ubia_qualified_property", 0),
        )
        if (
            business.get("former_employer")
            or not business.get("use_calculated_qbi", True)
            or not business.get("qualified_business", True)
        ):
            reasons.add("QBI: business-specific eligibility or taxpayer adjustment")
    if data.get("irs8995a_schedulec", {}).get("prior_yr_qbi_loss_carryforward"):
        reasons.add("QBI: prior-year loss carryforward")
    # Either cap can leave a deduction, so either keeps the AGI route open.
    may_deduct_premiums |= any(
        premiums and (owner_uncertain[owner] or _model_pool(_owner(people, owner)) > 0)
        for owner, premiums in owner_premiums.items()
    )
    return may_deduct_premiums


def _model_pool(person):
    """Return the owner's pooled Schedule C income as the locked model holds it.

    The model stores the regular and SSTB totals this adapter sends as 32-bit
    floats and adds them, which can round a pool near zero to either side.
    """
    return sum(
        struct.unpack("f", struct.pack("f", person.get(variable, 0)))[0]
        for variable in ("self_employment_income", "sstb_self_employment_income")
    )


def _education(data, people):
    for student in data.get("irs8863", {}).get("student_educational_instn_grp", []):
        p = _owner(
            people,
            {"taxpayer_info": "taxpayer", "spouse_info": "spouse"}[student["student"]],
        )
        schools = student["educational_institution_group"]
        p.update(
            qualified_tuition_expenses=sum(
                s.get("qualified_expenses", 0) for s in schools
            ),
            is_pursuing_credential_for_american_opportunity_credit=student[
                "academic_period_eligible_student"
            ],
            is_enrolled_at_least_half_time_for_american_opportunity_credit=student[
                "academic_period_eligible_student"
            ],
            has_completed_first_four_years_of_postsecondary_education=student[
                "post_secondary_education"
            ],
            has_felony_drug_conviction=student["drug_felony_conviction"],
            # The questionnaire asks whether the four-claim limit was reached.
            american_opportunity_credit_claimed_prior_years=4
            if student["prior_year_credit_claimed"]
            else 0,
            has_american_opportunity_credit_1098_t_or_exception=any(
                s.get("current_year_1098t_received") for s in schools
            ),
            has_american_opportunity_credit_institution_ein=any(
                s.get("ein") for s in schools
            ),
            attends_eligible_educational_institution_for_american_opportunity_credit=any(
                s.get("current_year_1098t_received") for s in schools
            ),
            attends_eligible_educational_institution_for_lifetime_learning_credit=any(
                s.get("current_year_1098t_received") for s in schools
            ),
            has_lifetime_learning_credit_1098_t_or_exception=any(
                s.get("current_year_1098t_received") for s in schools
            ),
        )


def add_finances(raw: dict, household: dict) -> list[str]:
    """Add document-based TY24 inputs and return material comparability limits."""
    data = _values(raw["input"]["return_data"])
    people, tax_unit = household["people"], household["tax_unit"]
    reasons = set()
    tax_unit.update(state_withheld_income_tax=0, local_income_tax=0)
    _wages(data, people, tax_unit, reasons)
    _investment(data, people, reasons)
    may_deduct_premiums = _businesses(data, people, reasons)
    _education(data, people)

    schedule = data.get("irs1040_schedule1", {})
    for p in people:
        # Alaska residence alone does not establish receipt of its dividend.
        p["ak_permanent_fund_dividend"] = 0
    people[0]["ak_permanent_fund_dividend"] = schedule.get(
        "alaska_permanent_dividend_tp_input", 0
    )
    interest = schedule.get("student_interest", 0)
    if interest and not schedule.get("paid_student_loan_interest"):
        reasons.add("student loan: interest conflicts with payment answer")
    people[0]["student_loan_interest"] = (
        interest if schedule.get("paid_student_loan_interest") else 0
    )
    if people[0]["student_loan_interest"] and (
        data["irs1040"].get("tp_dependent") or data["irs1040"].get("sp_dependent")
    ):
        reasons.add(
            "student loan: interest ownership or dependency eligibility unresolved"
        )
    for prefix, p in zip(
        ("tp", "sp"),
        people[: 2 if data["irs1040"]["filing_status"] == "married_jointly" else 1],
    ):
        amount = schedule.get(prefix + "_educator_exp_amount", 0)
        if amount and not schedule.get("qualified_educator"):
            # The Social Security Benefits Worksheet subtracts educator expenses.
            kind = (
                "educator with Social Security"
                if has_reported_social_security(data)
                else "educator"
            )
            reasons.add(f"{kind}: expense conflicts with eligibility answer")
        if schedule.get("qualified_educator"):
            p["educator_expense"] = amount
    for row in schedule.get("irs1099_g", []):
        p = _owner(people, row["g_who_applies_to"])
        _add(
            p,
            "unemployment_compensation",
            row.get("g_unemployment_comp", 0)
            - row.get("g_amount_repaid_current_year", 0),
        )
        for loc in row.get("irs1099_g_state", []):
            _add(tax_unit, "state_withheld_income_tax", loc.get("g_state_wh", 0))
    for row in data.get("irs1099_r", []):
        p = _owner(people, row["who_applies_to"])
        name = (
            "taxable_ira_distributions"
            if row.get("irasepsimple_ind_input")
            else "taxable_pension_income"
        )
        _add(p, name, row["taxable_amt_input"])
    for row in data.get("ssa_1099", {}).get("ssa_1099_grp", []):
        p = _owner(people, row["ssa_who_applies_to"])
        _add(p, "social_security", row.get("ssa_net_benefits", 0))
        _add(
            p,
            "medical_expense_health_insurance_premiums",
            row.get("ssa_medicare_premiums", 0)
            + row.get("ssa_prescription_drug_premiums", 0),
        )
    if _NONDIVIDEND_BASIS in reasons:
        if people[0]["student_loan_interest"]:
            reasons.add(_NONDIVIDEND_ADJUSTMENT)
        # PE can elect to itemize and its medical floor and SALT limit use AGI.
        if (
            data.get("will_itemize")
            or any(p.get("medical_expense_health_insurance_premiums") for p in people)
            or tax_unit["state_withheld_income_tax"] + tax_unit["local_income_tax"] > 0
        ):
            reasons.add(_NONDIVIDEND_ITEMIZING)
    care = data.get("irs2441", {})
    tax_unit["tax_unit_childcare_expenses"] = sum(
        r.get("qualifying_expenses_paid", 0)
        for r in care.get("qualifying_person_grp", [])
    )
    if care.get("carryover") or care.get("forfeited"):
        reasons.add("dependent care: prior-year carryover or forfeiture")
    if any((w2.get("dependent_care_benefits") or 0) > 0 for w2 in data.get("w2", [])):
        # Form 2441 lines 12–26 can put taxable box 10 benefits on 1040 line 1e.
        # The locked model's employer benefit input only applies to the care credit.
        reasons.add("dependent care: W-2 box 10 benefit needs Form 2441 reconciliation")

    marketplace = data.get("irs8962", {})
    if marketplace.get("received_1095a"):
        annual = (
            marketplace.get("full_year_coverage_1095a")
            and not marketplace.get("share_policy_alt_calc")
            and not marketplace.get("married_in_tax_year")
        )
        # A zero annual amount is meaningful only when the annual figures apply.
        may_repay = not annual or marketplace.get("annual_advanced_ptc") != 0
        may_claim = not annual or marketplace.get("annual_premium") != 0
        if may_repay:
            reasons.add("marketplace: repayment")
        if may_claim:
            reasons.add("marketplace: net credit")
        if may_repay or may_claim:
            if data.get("will_itemize"):
                reasons.add("marketplace: itemized premiums")
            if may_deduct_premiums:
                reasons.add("marketplace: self-employed premiums")
                if has_reported_social_security(data):
                    reasons.add("marketplace: taxable Social Security")
    form = data["irs1040"]
    if any(
        form.get(f"estimated_tax_payment_{i}") for i in range(1, 5)
    ) and not form.get("paid_estimated_tax_pmts"):
        reasons.add("estimated payment: amounts conflict with payment answer")
    return sorted(reasons)
