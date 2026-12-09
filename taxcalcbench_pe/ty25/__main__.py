"""Run the pinned TY25 federal and California comparisons."""

import argparse
import json
from collections import Counter, defaultdict
from importlib.metadata import version
from pathlib import Path
from tempfile import NamedTemporaryFile

from ..corpus import EVALUATION_CANARIES, EVALUATION_NOTICE, REVISION
from .corpus import FIXTURES, Fixture, verified_cases
from .facts import extract_documents
from .finances import add_finances
from .households import build_household
from .lines import (
    INPUT_ECHO_LINES,
    LINES,
    extra_variables,
    project_amount,
    read_expected,
    tax_table_diagnostic,
)
from .questionnaire import read_questionnaire
from .scoring import score


def adapt_case(files, jurisdiction):
    data = read_questionnaire(files["remaining_data.json"])
    facts = extract_documents(files)
    household, family_limits = build_household(data, facts, jurisdiction)
    finance_limits, echoes, disability_pension_wages = add_finances(
        data, facts, household, jurisdiction
    )
    if echoes.keys() != INPUT_ECHO_LINES[jurisdiction]:
        raise ValueError(f"Unexpected input echo roster for {jurisdiction}")
    limitations = {
        line.number: tuple(
            dict.fromkeys(
                (
                    *family_limits.get(line.number, ()),
                    *finance_limits.get(line.number, ()),
                )
            )
        )
        for line in LINES[jurisdiction]
    }
    return household, limitations, echoes, disability_pension_wages


def calculate(household, jurisdiction):
    variables = extra_variables(jurisdiction)
    if len(household["people"]) == 1 and household["people"][0]["age"] < 18:
        from ..model import calculate_federal_outputs

        return calculate_federal_outputs(household, variables)

    import policyengine as pe

    return pe.us.calculate_household(**household, extra_variables=variables)


def evaluate_case(case: Fixture) -> list[dict]:
    jurisdiction = case.jurisdiction
    household, limitations, echoes, disability_pension_wages = adapt_case(
        case.input_files(), jurisdiction
    )
    result = calculate(household, jurisdiction)
    expected = read_expected(
        case.reference_bytes(), jurisdiction, source=f"{case.name}/output.xml"
    )

    rows = []
    for line in LINES[jurisdiction]:
        number = line.number
        if number in echoes:
            actual = echoes[number]
        elif line.unsupported_reason:
            actual = None
        else:
            actual = project_amount(line, result, disability_pension_wages)
        row = score(
            expected.get(number),
            actual,
            unsupported=line.unsupported_reason,
            limitations=limitations[number],
            input_echo=number in echoes,
        )
        rows.append(
            dict(
                case=case.name,
                jurisdiction=jurisdiction,
                line=number,
                label=line.label,
                diagnostics=tax_table_diagnostic(jurisdiction, number, result),
                **row,
            ),
        )
    return rows


def summarize(rows: list[dict]) -> dict:
    statuses = Counter()
    by_line = defaultdict(Counter)
    by_case = defaultdict(Counter)
    for row in rows:
        status = row["status"]
        statuses[status] += 1
        by_line[f"{row['jurisdiction']}:{row['line']}"][status] += 1
        by_case[row["case"]][status] += 1
    return {
        "statuses": dict(sorted(statuses.items())),
        "by_line": dict(by_line),
        "by_case": dict(by_case),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    parser.add_argument("--out", type=Path, default=Path("results/ty25.json"))
    parser.add_argument(
        "--summary", action="store_true", help="Print the local summary"
    )
    args = parser.parse_args()

    cases = verified_cases(args.fixtures)
    rows = []
    for case in cases:
        rows.extend(evaluate_case(case))
    summary = summarize(rows)
    report = {
        "tax_year": 2025,
        "corpus_commit": REVISION,
        "evaluation_only": {
            "notice": EVALUATION_NOTICE,
            "canaries": EVALUATION_CANARIES,
        },
        "cases": len(cases),
        "packages": {
            name: version(name)
            for name in (
                "policyengine",
                "policyengine-us",
                "policyengine-core",
                "pypdf",
            )
        },
        "target_lines": {
            jurisdiction: len(lines) for jurisdiction, lines in LINES.items()
        },
        "summary": summary,
        "rows": rows,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=args.out.parent, delete=False) as tmp:
        json.dump(report, tmp, indent=2, allow_nan=False)
        tmp.write("\n")
    Path(tmp.name).replace(args.out)
    print(f"Wrote {args.out} ({len(cases)} cases, {len(rows)} rows)")
    if args.summary:
        # The summary counts statuses by case, so it carries the notice too.
        summary_report = {"evaluation_only": report["evaluation_only"], **summary}
        print(json.dumps(summary_report, indent=2))


if __name__ == "__main__":
    main()
