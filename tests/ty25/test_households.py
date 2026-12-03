from collections import Counter
from datetime import date
from types import SimpleNamespace

import pytest
from hypothesis import given
from hypothesis import strategies as st

from taxcalcbench_pe.ty25.households import YEAR, build_household, tax_age
from taxcalcbench_pe.ty25.questionnaire import read_questionnaire
from taxcalcbench_pe.ty25.scoring import score


@given(st.dates(min_value=date(1900, 1, 1), max_value=date(YEAR, 12, 31)))
def test_age_attained_day_before_birthday(born):
    age = tax_age(born.isoformat())
    assert age == YEAR - born.year + (born.month == 1 and born.day == 1)


def test_january_first_birthday_and_future_birth():
    assert tax_age("1961/01/01") == 65
    assert tax_age("1961-01-02") == 64
    with pytest.raises(ValueError, match="Birth date follows tax year"):
        tax_age("2026-01-01")


@pytest.mark.parametrize(
    ("jurisdiction", "reachable"),
    [
        ("us", {"12e", "15", "16", "19", "24", "28", "32", "33", "34", "35a", "37"}),
        ("ca", {"32", "64", "97", "115", "111"}),
    ],
)
@pytest.mark.parametrize("missing", ["tp_blind", "sp_blind"])
@pytest.mark.parametrize("answer", ["absent", "null"])
def test_filer_blindness_limits_only_reachable_lines(
    jurisdiction, reachable, missing, answer, monkeypatch
):
    facts = SimpleNamespace(
        prior_return=SimpleNamespace(values={"state": "NY", "zip_code": "10001"})
    )
    form = {
        "filing_status": "married_jointly",
        "tp_date_of_birth": "1985-01-02",
        "sp_date_of_birth": "1985-01-02",
        "tp_blind": False,
        "sp_blind": False,
    }
    data = {"return_data": {"irs1040": form}, "return_header": {}}
    if jurisdiction == "ca":
        monkeypatch.setattr(
            "taxcalcbench_pe.ty25.households._california_counties",
            lambda: {"Example": "06001"},
        )
        data["ca_tax_return"] = {
            "ca_return_data": {"ca_form540": {"county_in_ca": "Example"}}
        }

    household, limits = build_household(data, facts, jurisdiction)
    assert not limits
    assert all(
        score(0, 0, limitations=limits.get(line, ()))["status"] == "exact"
        for line in reachable
    )

    if answer == "absent":
        del form[missing]
    else:
        form[missing] = None
    missing_household, limits = build_household(data, facts, jurisdiction)
    assert household == missing_household
    assert limits.keys() == reachable
    assert all(
        score(0, 0, limitations=tuple(limit))["status"] == "missing_input"
        for limit in limits.values()
    )


def test_pinned_filing_units_and_counties(fixture_root):
    # Identity is tested by the PDF parser. This fixture exercises the isolated
    # household mapping and makes the fallback observable without personal data.
    facts = SimpleNamespace(
        prior_return=SimpleNamespace(values={"state": "NY", "zip_code": "10001"})
    )
    statuses = Counter()
    paths = sorted(fixture_root.glob("*/input/remaining_data.json"))
    assert len(paths) == 20
    for path in paths:
        data = read_questionnaire(path.read_bytes())
        jurisdiction = path.parent.parent.name.split("-")[1]
        household, limits = build_household(data, facts, jurisdiction)
        status = household["tax_unit"]["filing_status"]
        statuses[status] += 1
        people = household["people"]
        assert sum(person["is_tax_unit_head"] for person in people) == 1
        assert sum(person["is_tax_unit_spouse"] for person in people) == (
            status == "JOINT"
        )
        assert sorted(
            index for group in household["marital_unit"] for index in group["members"]
        ) == list(range(len(people)))
        if jurisdiction == "ca":
            assert household["household"]["state_code"] == "CA"
            code = household["household"]["county_fips"]
            assert isinstance(code, str) and code.startswith("06") and len(code) == 5
        else:
            assert household["household"] == {"state_code": "NY", "zip_code": "10001"}
        if data["return_data"].get("has_duplicate_ssn"):
            assert any(limit.status == "ambiguous_source" for limit in limits["75"])
    assert statuses == {
        "JOINT": 7,
        "SEPARATE": 6,
        "HEAD_OF_HOUSEHOLD": 4,
        "SURVIVING_SPOUSE": 2,
        "SINGLE": 1,
    }


@pytest.mark.parametrize(
    ("header", "us_expected", "ca_expected"),
    [
        ({}, ("NY", "10001"), ("CA", "10001")),
        ({"state": None, "zip_code": None}, ("NY", "10001"), ("CA", "10001")),
        ({"state": "", "zip_code": ""}, ("NY", "10001"), ("CA", "10001")),
        ({"state": "OR", "zip_code": "97201"}, ("OR", "97201"), ("CA", "97201")),
    ],
)
def test_geography_uses_prior_return_for_absent_or_null_header_answers(
    header, us_expected, ca_expected, monkeypatch
):
    facts = SimpleNamespace(
        prior_return=SimpleNamespace(values={"state": "NY", "zip_code": "10001"})
    )
    data = {
        "return_data": {
            "irs1040": {
                "filing_status": "single",
                "tp_date_of_birth": "1985-01-02",
                "tp_blind": False,
            }
        },
        "return_header": header,
    }
    us_household, _ = build_household(data, facts, "us")
    assert (
        us_household["household"]["state_code"],
        us_household["household"]["zip_code"],
    ) == us_expected

    monkeypatch.setattr(
        "taxcalcbench_pe.ty25.households._california_counties",
        lambda: {"Example": "06001"},
    )
    data["ca_tax_return"] = {
        "ca_return_data": {"ca_form540": {"county_in_ca": "Example"}}
    }
    ca_household, _ = build_household(data, facts, "ca")
    assert (
        ca_household["household"]["state_code"],
        ca_household["household"]["zip_code"],
    ) == ca_expected
