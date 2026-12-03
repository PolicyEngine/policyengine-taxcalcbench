"""Build a TY25 filing unit from audited questionnaire and identity facts."""

from collections import defaultdict
from datetime import date
from functools import cache

from .facts import Facts
from .limitations import Limitation

YEAR = 2025
FILING_STATUSES = {
    "single": "SINGLE",
    "married_jointly": "JOINT",
    "married_separately": "SEPARATE",
    "head_of_household": "HEAD_OF_HOUSEHOLD",
    "qualifying_widower": "SURVIVING_SPOUSE",
}
_BLINDNESS_LINES = {
    "us": ("12e", "15", "16", "19", "24", "28", "32", "33", "34", "35a", "37"),
    "ca": ("32", "64", "97", "115", "111"),
}


def tax_age(birth_date: str) -> int:
    """An age is attained on the day before the birthday for income tax."""
    try:
        born = date.fromisoformat(birth_date.replace("/", "-"))
    except (AttributeError, TypeError, ValueError):
        raise ValueError("Invalid birth date in Form 1040 questionnaire") from None
    if born > date(YEAR, 12, 31):
        raise ValueError("Birth date follows tax year")
    return YEAR - born.year + ((born.month, born.day) == (1, 1))


def _person(role: str, birth_date: str) -> dict:
    return {
        "age": tax_age(birth_date),
        "is_tax_unit_head": role == "head",
        "is_tax_unit_spouse": role == "spouse",
        "is_tax_unit_dependent": role == "dependent",
    }


@cache
def _california_counties() -> dict[str, str]:
    from policyengine_us.tools.geography.county_helpers import load_county_fips_dataset

    counties = load_county_fips_dataset()
    ca = counties[counties["state"] == "CA"]
    return dict(zip(ca["county_name"].str.removesuffix(" County"), ca["county_fips"]))


def _limit(
    limitations: dict[str, list[Limitation]],
    lines: tuple[str, ...],
    status: str,
    reason: str,
) -> None:
    for number in lines:
        limitations[number].append(Limitation(status, reason))


def _childcare(
    data: dict, ca_data: dict, household: dict, limitations: dict[str, list[Limitation]]
) -> None:
    form = data.get("irs2441", {})
    claims = form.get("qualifying_person_grp", [])
    ca_claims = ca_data.get("ca_form3506", {}).get("ca_qualifying_person", [])
    people = household["people"]
    first_dependent = 2 if household["tax_unit"]["filing_status"] == "JOINT" else 1
    affected = (
        ("64", "97", "115", "111")
        if ca_data
        else ("19", "24", "28", "32", "33", "34", "35a", "37")
    )
    form_name = "Form 3506" if ca_data else "Form 2441"
    costs = 0
    for i, claim in enumerate(claims):
        # The CA-specific answer can differ from federal qualified expenses.
        ca_claim = ca_claims[i] if i < len(ca_claims) else {}
        expense = ca_claim.get(
            "ca_qualified_expenses", claim["qualifying_expenses_paid"]
        )
        if not expense:
            continue
        person = claim["person"]
        prefix = "dependent_detail#dependent_"
        if not person.startswith(prefix):
            _limit(
                limitations,
                affected,
                "missing_input",
                f"{form_name} identifies a care recipient outside the dependent roster.",
            )
            continue
        try:
            index = int(person.removeprefix(prefix)) - 1
        except ValueError:
            raise ValueError(f"Invalid person field for {form_name}") from None
        if not 0 <= index < len(people) - first_dependent:
            raise ValueError(f"Invalid dependent roster index for {form_name}")
        recipient = people[first_dependent + index]
        if recipient["age"] < 13:
            costs += expense
        elif recipient["is_permanently_and_totally_disabled"]:
            # Form 2441 explicitly lists this person as a qualifying care recipient.
            recipient["is_incapable_of_self_care"] = True
            recipient["care_expenses"] = expense
        else:
            _limit(
                limitations,
                affected,
                "missing_input",
                f"{form_name} lists an older dependent without a date of care or evidence they need adult care.",
            )
    household["tax_unit"]["tax_unit_childcare_expenses"] = costs

    if not ca_data and any(
        provider.get("household_employee")
        for provider in form.get("care_provider_grp", [])
    ):
        _limit(
            limitations,
            ("24", "34", "35a", "37"),
            "missing_input",
            "Schedule H needs payroll details for the household employee listed on Form 2441.",
        )


def _marketplace(
    data: dict, is_ca: bool, limitations: dict[str, list[Limitation]]
) -> None:
    marketplace = data.get("irs8962", {})
    if not marketplace.get("received_1095a"):
        return
    if is_ca and data.get("irs2441", {}).get("qualifying_person_grp"):
        _limit(
            limitations,
            ("64", "97", "115", "111"),
            "missing_input",
            "Form 8962 advance-credit repayment can change the federal tax cap on the Form 3506 credit.",
        )
    if not is_ca:
        _limit(
            limitations,
            ("19", "24", "28", "32", "33", "34", "35a", "37"),
            "missing_input",
            "Form 8962 needs marketplace premium and advance-credit reconciliation.",
        )
    # Marketplace premiums can also change above-the-line self-employed
    # premiums or Schedule A medical expenses in cases with those inputs.
    self_employed = any(
        business.get("se_health_insurance")
        for business in data.get("irs1040_schedulec", [])
    )
    if self_employed:
        _limit(
            limitations,
            (
                "13",
                "17",
                "18",
                "19",
                "31",
                "32",
                "64",
                "75",
                "76",
                "78",
                "97",
                "115",
                "111",
            )
            if is_ca
            else (
                "10",
                "11a",
                "12e",
                "15",
                "16",
                "19",
                "24",
                "27a",
                "28",
                "29",
                "32",
                "33",
                "34",
                "35a",
                "37",
            ),
            "missing_input",
            "Form 8962 marketplace reconciliation can affect the Form 7206 self-employed health insurance deduction.",
        )
    if data.get("deduction_override") == "force_itemized" or data.get("med_exp"):
        _limit(
            limitations,
            ("18", "19", "31", "64", "97", "115", "111")
            if is_ca
            else ("12e", "15", "16", "19", "24", "28", "32", "33", "34", "35a", "37"),
            "missing_input",
            "Form 8962 marketplace reconciliation can affect the Schedule A medical deduction.",
        )


def build_household(
    data: dict, facts: Facts, jurisdiction: str
) -> tuple[dict, dict[str, list[Limitation]]]:
    """Return API inputs plus source/model limitations indexed by scored line."""
    if jurisdiction not in ("us", "ca"):
        raise ValueError("Unsupported TY25 jurisdiction")
    limitations = defaultdict(list)
    raw = data["return_data"]
    form = raw["irs1040"]
    try:
        status = FILING_STATUSES[form["filing_status"]]
    except (KeyError, TypeError):
        raise ValueError("Invalid filing_status in Form 1040 questionnaire") from None
    tax_unit = {"filing_status": status}
    people = []
    roles = [("head", "tp")]
    if status == "JOINT":
        roles.append(("spouse", "sp"))
    if any(form.get(f"{prefix}_blind") is None for _, prefix in roles):
        source = (
            "Form 540 exemption credit"
            if jurisdiction == "ca"
            else "Form 1040 standard deduction"
        )
        _limit(
            limitations,
            _BLINDNESS_LINES[jurisdiction],
            "missing_input",
            f"The current-year blindness answer is missing for a filer and can affect the {source}.",
        )
    for role, prefix in roles:
        person = _person(role, form[f"{prefix}_date_of_birth"])
        person.update(
            is_full_time_student=form.get(f"{prefix}_student", False),
            is_blind=bool(form.get(f"{prefix}_blind")),
        )
        tax_unit[f"{role}_is_dependent_elsewhere"] = form.get(
            f"{prefix}_dependent", False
        )
        people.append(person)
    if "tp_disability" in form:
        people[0]["is_disabled"] = form["tp_disability"]

    marital_unit = [{"members": list(range(len(roles)))}]
    dependents = form.get("dependent_detail", [])
    for dependent in dependents:
        person = _person("dependent", dependent["dependent_date_of_birth"])
        person.update(
            is_full_time_student=dependent["dependent_student_for_5_plus_months"],
            is_permanently_and_totally_disabled=dependent["dependent_disabled"],
        )
        marital_unit.append({"members": [len(people)]})
        people.append(person)

    basic = raw.get("basic3", {})
    if status == "SEPARATE":
        tax_unit["cohabitating_spouses"] = not basic["livedApartFromSpouse"]
        care = raw.get("irs2441", {})
        people[0]["is_separated"] = all(
            care.get(key, False)
            for key in (
                "lived_apart",
                "provide_greater_half_cost",
                "qual_person_live_in_home",
            )
        )
        qualifying_separation = basic["livedApartFromSpouse"] or (
            basic.get("legallySeparated", False)
            or basic.get("livedWithSpouse6Mos") is False
        )
        if not dependents or not qualifying_separation:
            _limit(
                limitations,
                ("75", "76", "78", "97", "115", "111")
                if jurisdiction == "ca"
                else ("27a", "32", "33", "34", "35a", "37"),
                "unsupported_treatment",
                "Separate-filer earned income credit requires a qualifying child and separation tests that the model does not enforce.",
            )
    if status == "SURVIVING_SPOUSE":
        try:
            death_year = int(basic["FilingStatus5YSDIED"])
        except (KeyError, TypeError, ValueError, OverflowError):
            raise ValueError("Invalid FilingStatus5YSDIED in questionnaire") from None
        if death_year not in (YEAR - 1, YEAR - 2):
            raise ValueError("Surviving-spouse status is outside the two-year window")

    if raw.get("has_duplicate_ssn"):
        _limit(
            limitations,
            ("32", "64", "75", "76", "78", "97", "115", "111")
            if jurisdiction == "ca"
            else ("19", "24", "27a", "28", "32", "33", "34", "35a", "37"),
            "ambiguous_source",
            "The questionnaire reports a duplicate SSN without identifying whose SSN cannot be used.",
        )

    identity = facts.prior_return.values
    header = data["return_header"]
    location = {
        "state_code": "CA"
        if jurisdiction == "ca"
        else (header.get("state") or identity["state"]),
        "zip_code": header.get("zip_code") or identity["zip_code"],
    }
    ca_data = data.get("ca_tax_return", {}).get("ca_return_data", {})
    if jurisdiction == "ca":
        ca_form = ca_data["ca_form540"]
        try:
            location["county_fips"] = _california_counties()[ca_form["county_in_ca"]]
        except (KeyError, TypeError):
            raise ValueError("Invalid county_in_ca in Form 540 questionnaire") from None
        rent = ca_form.get("ca_special_credits", {})
        # The capped renter credit reads only whether qualifying rent is positive.
        people[0]["rent"] = int(
            rent.get("pay_rent", False)
            and not any(
                rent.get(flag, False)
                for flag in (
                    "exempt_property_tax",
                    "claim_homeowners_exemption",
                    "dopr_lived_in_home",
                )
            )
        )

    household = {
        "people": people,
        "marital_unit": marital_unit,
        "tax_unit": tax_unit,
        "household": location,
        "year": YEAR,
        "spm": {"geography_kind": "national"},
    }
    _childcare(raw, ca_data, household, limitations)
    _marketplace(raw, jurisdiction == "ca", limitations)
    return household, dict(limitations)
