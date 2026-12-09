"""Map TY25 financial inputs and record the limits of each return projection."""

from collections import defaultdict
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

from .limitations import Limitation
from .schema import Document, Facts

_US_PAYMENTS = ("33", "34", "35a", "37")
_CA_PAYMENTS = ("78", "97", "111", "115")
PENSION_WAGES_REASON = (
    "The model counts a pre-retirement disability pension as wages, and Form 1040 "
    "reports it on line 1h, so line 1a is not compared."
)

_EFFECTS = {
    "income": (
        (
            "9",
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
            *_US_PAYMENTS,
        ),
        ("13", "17", "18", "19", "31", "32", "64", "75", "76", *_CA_PAYMENTS),
    ),
    "adjustment": (
        (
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
            *_US_PAYMENTS,
        ),
        ("13", "17", "18", "19", "31", "32", "64", "75", "76", *_CA_PAYMENTS),
    ),
    "deduction": (
        ("12e", "15", "16", "19", "24", "28", "32", *_US_PAYMENTS),
        ("18", "19", "31", "64", "97", "111", "115"),
    ),
    "preferential_rates": (("16", "19", "24", "28", "32", *_US_PAYMENTS), ()),
    "qbi": (("15", "16", "19", "24", "28", "32", *_US_PAYMENTS), ()),
    "additional_tax": (("24", "34", "35a", "37"), ()),
    "ca_additional_tax": ((), ("64", "97", "111", "115")),
    "ca_credit": ((), ("64", "97", "111", "115")),
    "amt": (("19", "24", "28", "32", *_US_PAYMENTS), ("64", "97", "111", "115")),
    "federal_credit": (("19", "24", "28", "32", *_US_PAYMENTS), ()),
    "education": (("19", "24", "28", "29", "32", *_US_PAYMENTS), ()),
    "ca_income": ((), ("17", "18", "19", "31", "64", "75", "76", *_CA_PAYMENTS)),
    "earned_income_credit": (("27a", "32", *_US_PAYMENTS), ("75", "76", *_CA_PAYMENTS)),
}

_STATE_BOXES = {
    "W-2": ("15", "17"),
    "W-2G": ("13", "15"),
    "1099-R": ("15", "14"),
    "1099-INT": ("15", "17"),
    "1099-DIV": ("14", "16"),
    "1099-G": ("10a", "11"),
    "1099-NEC": ("6", "5"),
    "1099-MISC": ("17", "16"),
    "1099-B": ("14", "16"),
}
_FEDERAL_WITHHOLDING_FORMS = frozenset(_STATE_BOXES) - {"W-2"}
_SCH_C_EXPENSES = (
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
    "noFormAmortization",
    "noFormDepreciation",
)
_SCH_E_EXPENSES = ("advertising", "legal", "noFormAmortization", "noFormDepreciation")


def _add(record: dict, name: str, amount) -> None:
    if amount:
        try:
            amount = float(amount)
        except (ValueError, TypeError, OverflowError):
            raise ValueError(f"Invalid amount for {name}") from None
        record[name] = record.get(name, 0) + amount


def _decimal(value, field: str) -> Decimal:
    try:
        return Decimal(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValueError(f"Invalid amount in {field}") from None


def _sum_fields(record: dict, names) -> float:
    return sum(record.get(name) or 0 for name in names)


def _date(value: str, field: str) -> date:
    try:
        if "/" in value:
            return datetime.strptime(value, "%m/%d/%Y").date()
        return date.fromisoformat(value)
    except (TypeError, ValueError):
        raise ValueError(f"Invalid date in {field}") from None


def _state_withholding(document: Document, state: str | None = None) -> Decimal:
    if document.form not in _STATE_BOXES:
        return Decimal(0)
    state_box, tax_box = _STATE_BOXES[document.form]
    return sum(
        (
            document.amount(tax_box + row)
            for row in ("", ".2")
            if state is None
            or document.values.get(state_box + row, "").split("/")[0].split(" ")[0]
            == state
        ),
        Decimal(0),
    )


class FinanceAdapter:
    def __init__(self, data: dict, facts: Facts, household: dict, jurisdiction: str):
        self.data = data["return_data"]
        self.ca = data.get("ca_tax_return", {}).get("ca_return_data", {})
        self.people = household["people"]
        self.head = self.people[0]
        self.unit = household["tax_unit"]
        self.jurisdiction = jurisdiction
        self.limits: dict[str, list[Limitation]] = defaultdict(list)
        self.disability_pension_wages = 0.0
        self.documents = defaultdict(list)
        for document in sorted(facts.documents, key=lambda document: document.source):
            self.documents[document.form].append(document)
        self.retirement_plan_owners = set()

    def limit(
        self,
        effect: str,
        reason: str,
        status: str = "missing_input",
        *,
        federal_line: str | None = None,
    ) -> None:
        lines = _EFFECTS[effect][self.jurisdiction == "ca"]
        if federal_line and self.jurisdiction == "us":
            lines = (federal_line, *lines)
        item = Limitation(status, reason)
        for line in lines:
            if item not in self.limits[line]:
                self.limits[line].append(item)

    def persons(self, owner: str) -> list[dict]:
        if owner == "joint":
            if self.unit["filing_status"] != "JOINT":
                raise ValueError("Joint financial source on a nonjoint return")
            return self.people[:2]
        if owner == "taxpayer":
            return [self.head]
        if owner == "spouse" and self.unit["filing_status"] == "JOINT":
            return [self.people[1]]
        raise ValueError("Financial source owner field does not identify a filer")

    def _kiddie_tax_age(self) -> bool:
        def under_limit(person: dict, *, allow_zero: bool = False) -> bool:
            age = person.get("age")
            if age is None or (not allow_zero and age == 0):
                return False
            return age < (24 if person.get("is_full_time_student") else 19)

        if not under_limit(self.head):
            return False
        if len(self.people) > 1 and self.people[1].get("is_tax_unit_spouse"):
            return under_limit(self.people[1], allow_zero=True)
        return True

    def questionnaire_documents(self, form: str, rows: list) -> list:
        documents = self.documents[form]
        if rows and len(rows) != len(documents):
            raise ValueError(f"{form}: PDF and questionnaire document counts differ")
        return list(zip(documents, rows or [{} for _ in documents], strict=True))

    def wages(self) -> None:
        ss_wages = defaultdict(Decimal)
        ss_tax = defaultdict(Decimal)
        for doc in self.documents["W-2"]:
            (person,) = self.persons(doc.owner)
            if doc.values.get("13_retirement"):
                self.retirement_plan_owners.add(doc.owner)
            gross = doc.amount("1")
            for box in ("12a", "12b", "12c", "12d"):
                code = doc.values.get(box + "_code")
                amount = doc.amount(box)
                variable = {
                    "D": "traditional_401k_contributions_desired",
                    "E": "traditional_403b_contributions_desired",
                    "AA": "roth_401k_contributions_desired",
                    "BB": "roth_403b_contributions_desired",
                    "W": "health_savings_account_payroll_contributions",
                }.get(code)
                if variable:
                    _add(person, variable, amount)
                    if code in ("D", "E", "W"):
                        # PolicyEngine subtracts these from gross wages. Box 1 already excludes them.
                        gross += amount
                if amount and code in {"A", "B", "M", "N"}:
                    self.limit(
                        "additional_tax",
                        "W-2 box 12 reports uncollected payroll tax for Schedule 2.",
                    )
                if amount and code == "H":
                    self.limit(
                        "adjustment",
                        "W-2 box 12 code H requires a Schedule 1 retirement plan deduction.",
                    )
                if amount and code == "Q":
                    self.limit(
                        "earned_income_credit",
                        "Schedule EIC non-taxable combat pay election has no dedicated model input.",
                    )
            _add(person, "employment_income", gross)
            _add(person, "payroll_tax_gross_wages", doc.amount("5"))
            ss_wages[doc.owner] += doc.amount("3") + doc.amount("7")
            ss_tax[doc.owner] += doc.amount("4")
            if doc.amount("10"):
                _add(person, "dependent_care_employer_benefits", doc.amount("10"))
                self.limit(
                    "income",
                    "Form 2441 needs to reconcile W-2 box 10 dependent care benefits.",
                )
            if doc.amount("8"):
                self.limit(
                    "income",
                    "Form 4137 needs unreported tip and payroll tax information for W-2 box 8.",
                )
            if doc.values.get("13_statutory"):
                self.limit(
                    "income",
                    "Schedule C treatment of statutory-employee Form W-2 needs business allocation.",
                )
                self.limits["1a"].append(
                    Limitation(
                        "missing_input",
                        "Statutory employee wages belong on Schedule C.",
                    )
                )
        for owner, wages in ss_wages.items():
            (person,) = self.persons(owner)
            # Annual 2025 Social Security wage base. This input is already capped by definition.
            person["taxable_earnings_for_social_security"] = float(min(wages, 176_100))
            if ss_tax[owner] > Decimal("10918.20") and self.jurisdiction == "us":
                # Excess Social Security withholding affects unsupported Schedule 3 payments.
                issue = Limitation(
                    "missing_input",
                    "Schedule 3 may include excess Social Security withholding.",
                )
                for line in ("32", *_US_PAYMENTS):
                    self.limits[line].append(issue)

    def portfolio(self) -> None:
        schedule = self.data.get("irs1040_scheduleb", {})
        for doc, row in self.questionnaire_documents(
            "1099-INT", schedule.get("irs1099_int", [])
        ):
            people = self.persons(row.get("interest_1099int_who_applies_to", doc.owner))
            for person in people:
                for name, value in (
                    ("taxable_interest_income", doc.amount("1") + doc.amount("3")),
                    ("early_withdrawal_penalty", doc.amount("2")),
                    ("tax_exempt_interest_income", doc.amount("8")),
                ):
                    _add(person, name, value / len(people))
            if doc.amount("3") and self.jurisdiction == "ca":
                self.limit(
                    "ca_income",
                    "Schedule CA (540) subtraction for U.S. Treasury interest lacks a dedicated input.",
                )
            if any(doc.amount(box) for box in ("10", "11", "12", "13")):
                self.limit(
                    "income",
                    "Schedule B needs Form 1099-INT bond premium and market discount treatment.",
                )
            if doc.amount("6"):
                self.limit(
                    "federal_credit",
                    "Form 1116 foreign tax credit needs foreign income and election facts.",
                )

        for doc, row in self.questionnaire_documents(
            "1099-DIV", schedule.get("irs1099_div", [])
        ):
            people = self.persons(row.get("dividend_1099div_who_applies_to", doc.owner))
            for person in people:
                for name, value in (
                    ("qualified_dividend_income", doc.amount("1b")),
                    (
                        "non_qualified_dividend_income",
                        doc.amount("1a") - doc.amount("1b"),
                    ),
                    ("long_term_capital_gains", doc.amount("2a")),
                    ("qualified_reit_and_ptp_income", doc.amount("5")),
                    ("tax_exempt_interest_income", doc.amount("12")),
                ):
                    _add(person, name, value / len(people))
            _add(self.unit, "unrecaptured_section_1250_gain", doc.amount("2b"))
            if doc.amount("2c") or doc.amount("2d"):
                self.limit(
                    "preferential_rates",
                    "Schedule D needs the special capital-gains rate groups from Form 1099-DIV.",
                )
            if doc.amount("3"):
                self.limit(
                    "income",
                    "Form 1099-DIV nondividend distribution needs the investment's remaining basis.",
                )
            if doc.amount("7"):
                self.limit(
                    "federal_credit",
                    "Form 1116 foreign tax credit needs foreign income and election facts.",
                )

        sales = [
            {**sale, "owner": group["who_applies_to"]}
            for group in self.data.get("irs8949", {}).get("irs1099_b_grp", [])
            for sale in group["irs1099_b"]
        ]
        for doc, row in self.questionnaire_documents("1099-B", sales):
            (person,) = self.persons(row.get("owner", doc.owner))
            values = doc.values
            long_term = bool(values.get("2_long"))
            bought, sold = values.get("1b"), values.get("1c")
            if (
                bought
                and sold
                and bought.lower() not in {"various", "unknown", "inherited"}
            ):
                acquired = _date(bought, f"{doc.source} box 1b")
                disposed = _date(sold, f"{doc.source} box 1c")
                from_dates = (disposed.year, disposed.month, disposed.day) > (
                    acquired.year + 1,
                    acquired.month,
                    acquired.day,
                )
                if long_term != from_dates:
                    self.limit(
                        "preferential_rates",
                        "Form 1099-B holding-period checkbox conflicts with the transaction dates.",
                        "ambiguous_source",
                    )
                    self.limit(
                        "qbi",
                        "Form 1099-B holding period can affect the net capital-gain limit on Form 8995.",
                        "ambiguous_source",
                    )
            if values.get("2_ordinary") or row.get("follow_up_flags", {}).get(
                "other_adjustments"
            ):
                self.limit(
                    "income", "Form 8949 needs a nonstandard transaction adjustment."
                )
            if "1e" not in values:
                self.limit(
                    "income", "Form 8949 needs cost basis absent from the Form 1099-B."
                )
            gain = doc.amount("1d") - doc.amount("1e") + doc.amount("1g")
            if doc.amount("1f"):
                self.limit(
                    "income",
                    "Form 8949 market discount requires a taxable-interest reclassification.",
                )
            _add(
                person,
                "long_term_capital_gains" if long_term else "short_term_capital_gains",
                gain,
            )
        schedule_d = self.data.get("irs1040_schedule_d", {})
        for prefix, term in (("lt", "long"), ("st", "short")):
            _add(
                self.head,
                term + "_term_capital_gains",
                -schedule_d.get(prefix + "_capital_loss_carryover_input", 0),
            )

    def retirement(self) -> None:
        for doc, row in self.questionnaire_documents(
            "1099-R", self.data.get("f1099r", [])
        ):
            owner = row.get("OWNER", doc.owner)
            (person,) = self.persons(owner)
            codes = doc.values["7"]
            supplement = row.get("supplemental_inputs", {})
            questionnaire_ira = supplement.get("typeOfIRA")
            ira = doc.values.get("7_ira") or questionnaire_ira
            override = row.get("taxableAmountOR")
            taxable = (
                doc.amount("2a")
                if override is None
                else _decimal(str(override), "Form 1099-R taxableAmountOR")
            )
            taxable_unknown = override is None and (
                doc.values.get("2b_unknown")
                or ("2a" not in doc.values and not any(c in codes for c in "GHQ"))
            )
            if taxable_unknown:
                self.limit(
                    "income", "Form 1099-R does not determine the taxable distribution."
                )
            if (
                (taxable or taxable_unknown)
                and "3" in codes
                and not ira
                and supplement.get("notRetirementAge") is None
            ):
                # Before minimum retirement age the benefit is earned income;
                # after it, a pension. Without the answer either can apply to
                # earned-income credits and any earned-income-sensitive rule.
                reason = "Form 1099-R code 3 lacks the minimum-retirement-age answer."
                self.limit("earned_income_credit", reason, federal_line="28")
                if self.jurisdiction == "us":
                    if (
                        self.unit.get("head_is_dependent_elsewhere")
                        and self.data.get("deduction_override") != "force_itemized"
                        and self.data.get("mfs_deduction") != "spouse_itemized"
                    ):
                        self.limit("deduction", reason)
                    if self._kiddie_tax_age():
                        self.limit("amt", reason)
                if self.unit.get("tax_unit_childcare_expenses") or any(
                    person.get("care_expenses") for person in self.people
                ):
                    self.limit(
                        "ca_credit" if self.jurisdiction == "ca" else "federal_credit",
                        reason,
                    )
            if "3" in codes and not ira and supplement.get("notRetirementAge"):
                if taxable:
                    # Form 1040 line 1h and earned income, outside W-2 and FICA wages.
                    _add(person, "employment_income", taxable)
                    self.disability_pension_wages += float(taxable)
                    person.setdefault("payroll_tax_gross_wages", 0)
                    if self.jurisdiction == "us":
                        item = Limitation("unsupported_treatment", PENSION_WAGES_REASON)
                        if item not in self.limits["1a"]:
                            self.limits["1a"].append(item)
            elif supplement.get("rothConvAmount"):
                # The printed taxable amount is preliminary when Form 8606 is needed.
                _add(person, "taxable_roth_conversions", taxable)
            else:
                _add(
                    person,
                    "taxable_ira_distributions" if ira else "taxable_pension_income",
                    taxable,
                )
            if ira:
                _add(
                    person,
                    "tax_exempt_ira_distributions",
                    max(0, doc.amount("1") - taxable),
                )
            if doc.amount("1") and ("1" in codes or "J" in codes):
                self.limit(
                    "ca_additional_tax"
                    if self.jurisdiction == "ca"
                    else "additional_tax",
                    "FTB 3805P early-distribution tax belongs on Form 540 line 63, outside the model projection."
                    if self.jurisdiction == "ca"
                    else "Form 5329 must determine the taxable early distribution and applicable exceptions.",
                    "unsupported_treatment"
                    if self.jurisdiction == "ca"
                    else "missing_input",
                )
            if row.get("ROLLOVERAMT"):
                self.limit(
                    "income",
                    "Form 1099-R rollover requires reconciliation of the reported taxable amount.",
                )
        ira_contributions = self.data.get("ira", {})
        traditional = ira_contributions.get("IRAcontributionTP")
        roth = ira_contributions.get("rothIRAcontributionTP")
        if self.data.get("ira_contributions_credits_screen") is not False:
            _add(self.head, "traditional_ira_contributions_desired", traditional)
            _add(self.head, "roth_ira_contributions_desired", roth)

    def businesses(self) -> None:
        businesses = self.data.get("irs1040_schedulec", [])
        revenue = [
            r.get("gross_receipts_cash", 0) + r.get("other_income", 0)
            for r in businesses
        ]
        for form, boxes in (
            ("1099-NEC", ("1",)),
            ("1099-MISC", ("1", "2", "3", "5", "6", "8", "9", "10", "11", "15")),
        ):
            for doc in self.documents[form]:
                fields = doc.source.split("_schedule-c-")
                try:
                    index = int(fields[1].split("-")[0]) - 1 if len(fields) > 1 else 0
                except ValueError:
                    raise ValueError(
                        f"{doc.source}: invalid Schedule C index"
                    ) from None
                if index >= len(businesses):
                    raise ValueError(f"{doc.source}: no matching Schedule C")
                revenue[index] += float(sum(doc.amount(box) for box in boxes))
        qbi_flags = defaultdict(set)
        for business, gross in zip(businesses, revenue, strict=True):
            owner = business["who_applies_to"]
            (person,) = self.persons(owner)
            sstb = business.get("specified_service", False)
            prefix = "sstb_" if sstb else ""
            expenses = _sum_fields(business, _SCH_C_EXPENSES)
            expenses += sum(
                row["other_expense_detail_amt"]
                for row in business.get("other_expense_detail", [])
            )
            _add(
                person,
                prefix + "self_employment_income",
                gross - expenses - business.get("returns_allowances", 0),
            )
            _add(
                person,
                "self_employed_health_insurance_premiums",
                business.get("se_health_insurance"),
            )
            _add(
                person,
                "self_employed_pension_contributions_desired",
                business.get("keogh_contributions"),
            )
            if (
                business.get("keogh_contributions")
                and self.data.get("employer_retirement_contributions_credits_screen")
                is False
            ):
                self.limit(
                    "adjustment",
                    "The employer retirement contribution question does not establish whether it includes the reported self-employed plan contribution.",
                    "ambiguous_source",
                )
            qbi = business.get("qualified_business", True) and not business.get(
                "former_employer", False
            )
            qbi_flags[(owner, prefix)].add(qbi)
            if qbi:
                for variable, amount in (
                    ("w2_wages_from_qualified_business", business.get("wages_paid")),
                    (
                        "unadjusted_basis_qualified_property",
                        business.get("ubia_qualified_property"),
                    ),
                ):
                    _add(person, variable, amount)
                    if sstb:
                        _add(person, "sstb_" + variable, amount)
            if not business.get("use_calculated_qbi", True) and qbi:
                self.limit(
                    "qbi",
                    "Form 8995-A uses a taxpayer-adjusted QBI amount that is unavailable.",
                )
            if business.get("depreciable_assets_group"):
                self.limit(
                    "income",
                    "Form 4562 depreciation requires MACRS and section 179 treatment.",
                )
            if business.get("amortizable_assets_group"):
                self.limit(
                    "income",
                    "Form 4562 amortization requires asset-level amortization.",
                )
            if business.get("business_home_area"):
                self.limit(
                    "income",
                    "Form 8829 home-office expenses require allocation and a business-income limit.",
                )
            if business.get("vehicle_info_group"):
                self.limit(
                    "income",
                    "Schedule C vehicle expenses need the Form 4562 or standard mileage computation.",
                )
            if business.get("meal_entertainment"):
                self.limit(
                    "income",
                    "Schedule C meals require a business-meal eligibility and deduction calculation.",
                )
            if not business.get("schc_at_risk", True):
                self.limit(
                    "income",
                    "Form 6198 at-risk limits require basis and loss information.",
                )
        for (owner, prefix), flags in qbi_flags.items():
            (person,) = self.persons(owner)
            if len(flags) > 1:
                self.limit(
                    "qbi",
                    "Form 8995-A needs separate qualified and nonqualified businesses of the same type.",
                )
            else:
                person[prefix + "self_employment_income_would_be_qualified"] = (
                    flags.pop()
                )

        rental_qbi = defaultdict(set)
        for rental in self.data.get("scherentslist", []):
            owner = {
                None: "taxpayer",
                "T": "taxpayer",
                "S": "spouse",
                "J": "joint",
            }.get(rental.get("OWNER"))
            if owner is None:
                raise ValueError("Schedule E OWNER field does not identify a filer")
            people = self.persons(owner)
            net = _sum_fields(
                rental, ("otherIncome", "rents", "royalties")
            ) - _sum_fields(rental, _SCH_E_EXPENSES)
            for person in people:
                _add(person, "rental_income", net / len(people))
            rental_qbi[owner].add(
                rental.get("qualified_business", rental.get("isQBI", False))
            )
            if rental.get("sch_e_depreciable_assets_group"):
                self.limit(
                    "income", "Schedule E depreciation needs Form 4562 MACRS treatment."
                )
            if net < 0 and not rental.get("material_participant"):
                self.limit(
                    "income",
                    "Form 8582 passive loss rules need carryovers, participation and activity-level income.",
                )
            if not rental.get("atRisk", True):
                self.limit(
                    "income",
                    "Form 6198 at-risk limits require rental basis and loss information.",
                )
        rental_filer_flags = defaultdict(set)
        for owner, flags in rental_qbi.items():
            for person in self.persons(owner):
                rental_filer_flags[0 if person is self.head else 1].update(flags)
        for index, flags in rental_filer_flags.items():
            if len(flags) > 1:
                self.limit(
                    "qbi",
                    "Form 8995-A needs separate qualified and nonqualified rental activities.",
                )
            else:
                self.people[index]["rental_income_would_be_qualified"] = flags.pop()
        if self.data.get("irs8995a_schedulec", {}).get(
            "prior_yr_qbi_loss_carryforward"
        ):
            self.limit(
                "qbi",
                "Form 8995-A prior-year QBI loss carryforward has no model input.",
            )

    def income_and_adjustments(self) -> None:
        schedule = self.data.get("irs1040_schedule1", {})
        for doc, row in self.questionnaire_documents(
            "1099-G", schedule.get("irs1099_g", [])
        ):
            (person,) = self.persons(row.get("g_who_applies_to", doc.owner))
            supplement = row.get("supplemental_inputs", {})
            _add(
                person,
                "unemployment_compensation",
                doc.amount("1")
                - _decimal(
                    supplement.get("g_amount_repaid_current_year", 0),
                    "Form 1099-G g_amount_repaid_current_year",
                ),
            )
            if doc.amount("2"):
                self.limit(
                    "income",
                    "Form 1099-G state income tax refund requires the prior-year Schedule A tax-benefit determination.",
                )
        self.head["ak_permanent_fund_dividend"] = schedule.get(
            "alaska_permanent_dividend_tp_input", 0
        )
        for row in self.data.get("ssa_1099", {}).get("ssa_1099_grp", []):
            (person,) = self.persons(row["ssa_who_applies_to"])
            _add(person, "social_security", row.get("ssa_net_benefits", 0))
            if row.get("ssa_lump_sum_benefits"):
                # California subtracts taxable Social Security, but federal AGI still
                # feeds state deduction and credit calculations.
                self.limit(
                    "income",
                    "Form 1040 line 6b lump-sum election needs prior-year Social Security and income facts.",
                    federal_line="6b",
                )
            _add(
                person,
                "medical_expense_health_insurance_premiums",
                _sum_fields(
                    row, ("ssa_medicare_premiums", "ssa_prescription_drug_premiums")
                ),
            )
        reported_interest = {}
        paid_student_loan_interest = schedule.get("paid_student_loan_interest")
        for owner, field in (
            ("taxpayer", "student_interest"),
            ("spouse", "student_interest_spouse"),
        ):
            amount = schedule.get(field)
            if not paid_student_loan_interest or amount is None:
                continue
            reported_interest[owner] = _decimal(str(amount), field)
            if amount:
                (person,) = self.persons(owner)
                _add(person, "student_loan_interest", amount)
        documented_interest = defaultdict(Decimal)
        for doc in self.documents["1098-E"]:
            documented_interest[doc.owner] += doc.amount("1")
        for owner, total in documented_interest.items():
            (person,) = self.persons(owner)
            if owner in reported_interest:
                if total != reported_interest[owner]:
                    self.limit(
                        "adjustment",
                        "The sum of Form 1098-E box 1 amounts and the Schedule 1 loan interest amount differ.",
                        "ambiguous_source",
                    )
            else:
                _add(person, "student_loan_interest", total)
        head_educator_expense = schedule.get("tp_educator_exp_amount")
        spouse_educator_expense = schedule.get("sp_educator_exp_amount")
        if schedule.get("qualified_educator"):
            _add(self.head, "educator_expense", head_educator_expense)
            if spouse_educator_expense:
                _add(
                    self.persons("spouse")[0],
                    "educator_expense",
                    spouse_educator_expense,
                )

        income = self.data.get("addtl_income", {})
        adjustments = self.data.get("adjustments", {})
        alimony_income = income.get("alimonyReceivedTP", 0)
        alimony_paid = adjustments.get("alimonyPaidAmount", 0)
        divorces = {
            _date(value, field).year
            for value, field in (
                (income.get("alimonyRecDate"), "alimonyRecDate"),
                (adjustments.get("alimonyPaidDate"), "alimonyPaidDate"),
            )
            if value
        }
        if divorces:
            # One input covers both receipts and payments if the instruments fall on the
            # same side of the 2019 cutoff.
            self.head["divorce_year"] = min(divorces)
        if len({year < 2019 for year in divorces}) > 1:
            self.limit(
                "income",
                "Schedule 1 alimony receipt and payment have different effective dates across the 2019 cutoff.",
            )
        _add(self.head, "alimony_income", alimony_income)
        _add(self.head, "alimony_expense", alimony_paid)
        _add(
            self.head,
            "miscellaneous_income",
            _sum_fields(
                income,
                (
                    "juryPayTP",
                    "prizesAwardsTP",
                    "stockOptionsTP",
                    "otherIncomeAmount1",
                    "otherIncomeAmount2",
                    "otherIncomeAmount3",
                ),
            ),
        )
        earnings = income.get("OtherGamblingIncomeAmtTP", 0)
        _add(self.head, "gambling_winnings", earnings)
        _add(self.head, "miscellaneous_income", earnings)
        for doc in self.documents["W-2G"]:
            (person,) = self.persons(doc.owner)
            _add(person, "gambling_winnings", doc.amount("1"))
            # Gambling winnings are available to the wagering-loss formula. Federal
            # gross income reads miscellaneous_income rather than gambling_winnings.
            _add(person, "miscellaneous_income", doc.amount("1"))
        attorney_fees = [
            adjustments.get(field) or 0
            for field in ("attorneyFees", "attorneyFeesIRSAward")
        ]
        if self.data.get("oth_adjustments") or sum(attorney_fees):
            self.limit(
                "adjustment",
                "Schedule 1 other adjustments for jury pay, repayment and attorney fees lack corresponding inputs.",
            )
        if self.data.get("taxable_state_refund"):
            self.limit(
                "income",
                "Schedule 1 taxable state refund needs the prior-year tax benefit.",
            )

        ca_adjustments = self.ca.get("ca_form540_schca", {})
        if ca_adjustments.get("reqd_employee_for_ca"):
            self.limit(
                "ca_income",
                "Schedule CA (540) contractor-to-employee reclassification and related deduction adjustments lack separate inputs.",
            )
        if any(
            row.get("sub_wages_amount")
            for row in ca_adjustments.get("ca_subtractions_wages", [])
        ):
            self.limit(
                "ca_income",
                "Schedule CA (540) has a state-specific subtraction from wages.",
            )

    def itemized_deductions(self) -> None:
        for index, doc in enumerate(self.documents["1098"]):
            for person in self.persons(doc.owner):
                _add(
                    person, "home_mortgage_interest", doc.amount("1") + doc.amount("6")
                )
            if doc.amount("4"):
                # A taxable recovery belongs in Schedule 1 other income and can
                # change AGI-dependent deductions.
                self.limit(
                    "income",
                    "Form 1098 box 4 interest refund needs a prior-year tax-benefit determination.",
                    federal_line="8",
                )
            if index > 1:
                self.limit(
                    "deduction",
                    "Schedule A mortgage balance cap needs more than two mortgages.",
                )
                continue
            position = ("first", "second")[index] + "_home_mortgage"
            _add(self.unit, position + "_balance", doc.amount("2"))
            if origin := doc.values.get("3"):
                self.unit[position + "_origination_year"] = _date(
                    origin, f"{doc.source} box 3"
                ).year
            if doc.amount("5"):
                self.limit(
                    "deduction",
                    "Form 1098 mortgage insurance premiums require separate deduction eligibility.",
                )

        taxes = self.data.get("scha_tax", {})
        election = taxes.get("stateTaxOrSalesTax")
        if election == "L":
            # The filer selected state/local income taxes.
            self.unit.update(state_sales_tax=0, local_sales_tax=0)
        elif "salesTaxesPaid" in taxes:
            self.unit["state_sales_tax"] = taxes["salesTaxesPaid"]
            self.unit["local_sales_tax"] = 0
        if election == "G":
            # The filer selected general sales tax in lieu of income tax.
            self.unit.update(state_withheld_income_tax=0, local_income_tax=0)
        _add(self.head, "real_estate_taxes", taxes.get("taxRE"))
        if any((taxes.get("taxPP"), taxes.get("taxAmt1"))):
            self.limit(
                "deduction",
                "Schedule A separately reported personal property or other tax has no matching deduction input.",
            )

        medical = self.data.get("med_exp", {})
        _add(
            self.head,
            "other_medical_expenses",
            _sum_fields(
                medical,
                (
                    "medExpDrDentistTP",
                    "medExpPrescYesSCHATP",
                    "medExpDrDentistDep",
                    "medExpPrescYesSCHADep",
                ),
            ),
        )
        spouse_medical = _sum_fields(
            medical, ("medExpDrDentistSP", "medExpPrescYesSCHASP")
        )
        if spouse_medical:
            _add(self.persons("spouse")[0], "other_medical_expenses", spouse_medical)
        gifts = self.data.get("scha_gft", {})
        _add(
            self.head,
            "charitable_cash_donations",
            _sum_fields(gifts, ("cash60", "qualifiedContrCash")),
        )
        _add(self.head, "charitable_non_cash_donations", gifts.get("nonCash50"))
        special_gifts = [
            gifts.get(key)
            for key in (
                "cash30",
                "cash30CO",
                "cash60CO",
                "contrib30CapGain",
                "contrib30CapGainCO",
                "nonCash30",
                "nonCash30CO",
                "noncash50CO",
            )
        ]
        if self.data.get("f8283list") or any(special_gifts):
            self.limit(
                "deduction",
                "Form 8283 and Schedule A donation categories, valuation or carryovers need separate inputs.",
            )
        other = self.data.get("scha_oth", {})
        for i in (1, 2):
            if amount := other.get(f"miscNot2Amt{i}"):
                if other[f"miscNot2Type{i}"].upper() == "GAMBLING LOSSES":
                    _add(self.head, "gambling_losses", amount)
                else:
                    self.limit(
                        "deduction",
                        "Schedule A other itemized deductions need a dedicated input for the reported expense.",
                    )
        if self.data.get("f4684list"):
            self.limit(
                "deduction",
                "Form 4684 casualty loss requires insurance, basis, disaster and AGI calculations.",
            )
        interest = self.data.get("f4952", {})
        if interest.get("currentYearExpenses"):
            # CA exposes the expense amount. Federal interest deduction has no Form 4952 election.
            _add(
                self.head,
                "investment_interest_expense",
                interest["currentYearExpenses"],
            )
        if any(
            interest.get(key)
            for key in (
                "COfromBefore",
                "currentYearExpenses",
                "qualDivLineElectedInvest",
            )
        ):
            self.limit(
                "deduction",
                "Form 4952 / FTB 3526 investment-interest limit, carryforward or election lacks a complete model mapping.",
            )
        if interest.get("qualDivLineElectedInvest"):
            self.limit(
                "preferential_rates",
                "Form 4952 election changes dividends or gains eligible for preferential rates.",
            )
        if (
            self.data.get("deduction_override") == "force_itemized"
            or self.data.get("mfs_deduction") == "spouse_itemized"
        ):
            self.unit["tax_unit_itemizes"] = True
            if (
                self.jurisdiction == "ca"
                and self.data.get("mfs_deduction") == "spouse_itemized"
            ):
                self.limit(
                    "deduction",
                    "Form 540 line 18 requires itemizing when the separate filer’s spouse itemizes.",
                )

    def education(self) -> None:
        students = self.data.get("irs8863", {}).get("student_educational_instn_grp", [])
        for doc, student in self.questionnaire_documents("1098-T", students):
            student_role = student["student"]
            if student_role.startswith("dependent_detail#"):
                roster = self.data["irs1040"].get("dependent_detail", [])
                dependent_id = student_role.split("#")[1]
                index = next(
                    i
                    for i, dep in enumerate(roster)
                    if dep.get("uuid", f"dependent_{i + 1}") == dependent_id
                )
                filer_count = 2 if self.unit["filing_status"] == "JOINT" else 1
                person = self.people[filer_count + index]
            else:
                owner = {"taxpayer_info": "taxpayer", "spouse_info": "spouse"}.get(
                    student_role
                )
                if owner is None:
                    raise ValueError(
                        "Form 8863 student field does not identify a filer"
                    )
                (person,) = self.persons(owner)
            received = any(
                s.get("current_year_1098t_received")
                for s in student["educational_institution_group"]
            )
            _add(
                person,
                "qualified_tuition_expenses",
                max(0, doc.amount("1") - doc.amount("5")),
            )
            person.update(
                has_american_opportunity_credit_1098_t_or_exception=received,
                attends_eligible_educational_institution_for_american_opportunity_credit=received,
                attends_eligible_educational_institution_for_lifetime_learning_credit=received,
                has_lifetime_learning_credit_1098_t_or_exception=received,
                has_american_opportunity_credit_institution_ein=bool(
                    doc.values.get("filer_tin")
                ),
                is_enrolled_at_least_half_time_for_american_opportunity_credit=bool(
                    doc.values.get("8")
                ),
                has_completed_first_four_years_of_postsecondary_education=student[
                    "post_secondary_education"
                ],
                has_felony_drug_conviction=student["drug_felony_conviction"],
                american_opportunity_credit_claimed_prior_years=4
                if student["prior_year_credit_claimed"]
                else 0,
            )
            if doc.amount("4") or doc.amount("6"):
                self.limit(
                    "education",
                    "Form 8863 needs prior tuition or grant adjustment and potential credit recapture.",
                )

    def form_limits(self) -> None:
        ira_adjustments = [
            value
            for form in ("f8606_di", "f8606_rd", "f8606_ui")
            for value in self.data.get(form, {}).values()
        ]
        if any(ira_adjustments):
            self.limit(
                "income",
                "Form 8606 taxable IRA distribution or conversion needs basis and account balances.",
            )
        hsa = self.data.get("hsa", {})
        if self.data.get("hsa_credits_screen") is False:
            hsa = {
                field: value
                for field, value in hsa.items()
                if field not in {"hsaContribCurYrTP", "hsaContribCurYrSP"}
            }
        if any(tuple(hsa.values())) or self.documents["1099-SA"]:
            effect = "income" if self.documents["1099-SA"] else "adjustment"
            self.limit(
                effect,
                "Form 8889 HSA deduction, distributions and additional tax require eligibility and qualified-expense calculations.",
            )
            if self.documents["1099-SA"] and self.jurisdiction == "ca":
                self.limit(
                    "ca_additional_tax",
                    "Form 540 line 63 can include California HSA distribution additional tax not modeled in line 64.",
                    "unsupported_treatment",
                )
        if any(tuple(self.data.get("f6251", {}).values())):
            self.limit(
                "amt",
                "Form 6251 and Schedule P (540) need the case-specific AMT adjustments.",
            )
        if self.data.get("f8396"):
            self.limit(
                "federal_credit",
                "Form 8396 mortgage interest credit has no model input.",
            )
            self.limit(
                "deduction",
                "Form 8396 reduces the Schedule A mortgage interest deduction by the credit.",
            )
        if any(tuple(self.data.get("f8960", {}).values())):
            # Schedule 2 Part II flows to Form 1040 line 23 after the CTC.
            self.limit(
                "additional_tax",
                "Form 8960 requires the case-specific net investment income adjustments.",
            )
        if self.data.get("check_sch_r_calc"):
            self.limit(
                "federal_credit",
                "Schedule R needs the qualifying disability pension, taxable and nontaxable benefit inputs.",
            )
        if self.data.get("sell_business_property"):
            self.limit(
                "income",
                "Form 4797 needs sale proceeds, basis, depreciation recapture and business-use data.",
            )
        if self.data.get("depreciation") and not self.data.get("irs1040_schedulec"):
            self.limit("income", "Form 4562 depreciation requires asset-level inputs.")

    def withholding_and_payments(self) -> dict[str, float]:
        documents = [doc for group in self.documents.values() for doc in group]
        self.unit["state_withheld_income_tax"] = float(
            sum(_state_withholding(doc) for doc in documents)
        )
        self.unit["local_income_tax"] = float(
            sum(doc.amount("19") + doc.amount("19.2") for doc in self.documents["W-2"])
        )
        form = self.data["irs1040"]
        quarterly_payments = [
            form.get(f"estimated_tax_payment_{i}") or 0 for i in range(1, 5)
        ]
        if self.jurisdiction == "ca":
            return {
                "71": float(sum(_state_withholding(doc, "CA") for doc in documents))
            }

        wages = self.documents["W-2"]
        federal_withholding = sum(doc.amount("2") for doc in wages)
        federal_withholding += sum(
            doc.amount("4")
            for doc in documents
            if doc.form in _FEDERAL_WITHHOLDING_FORMS
        )
        federal_withholding += _sum_fields_by_row(
            self.data.get("ssa_1099", {}).get("ssa_1099_grp", []),
            "ssa_federal_withholding",
        )
        # Form 8959 Part V isolates federal Medicare withholding in excess of base
        # Medicare tax. It flows to Form 1040 line 25c (before the line 25d sum).
        federal_withholding += max(
            Decimal(0),
            sum(doc.amount("6") - doc.amount("5") * Decimal("0.0145") for doc in wages),
        )
        estimated = _sum_fields(
            form, ("prior_year_overpayment_applied", "applied_prior_year_refund")
        )
        if form.get("paid_estimated_tax_pmts") is not False:
            estimated += sum(quarterly_payments)
        return {"25d": float(federal_withholding), "26": float(estimated)}


def _sum_fields_by_row(rows: list[dict], name: str) -> Decimal:
    return sum((_decimal(str(row.get(name) or 0), name) for row in rows), Decimal(0))


def add_finances(
    data: dict, facts: Facts, household: dict, jurisdiction: str
) -> tuple[dict[str, list[Limitation]], dict[str, float], float]:
    """Add model inputs and return limitations, payment echoes, and line 1h wages."""
    adapter = FinanceAdapter(data, facts, household, jurisdiction)
    echoes = adapter.withholding_and_payments()
    adapter.wages()
    adapter.portfolio()
    adapter.retirement()
    adapter.businesses()
    adapter.income_and_adjustments()
    adapter.itemized_deductions()
    adapter.education()
    adapter.form_limits()
    return dict(adapter.limits), echoes, adapter.disability_pension_wages
