#!/usr/bin/env python3
"""Find box-level differences between TY25 facts and an independent transcription."""

import argparse
import json
import sys
from pathlib import Path


def differences(parsed, transcribed):
    parsed_docs = {doc.source: doc for doc in parsed.documents}
    supplied_docs = {doc.source: doc for doc in transcribed.documents}
    for source in sorted(parsed_docs.keys() | supplied_docs.keys()):
        if source not in supplied_docs:
            yield {"source": source, "difference": "missing document"}
            continue
        if source not in parsed_docs:
            yield {"source": source, "difference": "extra document"}
            continue
        expected = {fact.box: fact for fact in parsed_docs[source].facts}
        supplied = {fact.box: fact for fact in supplied_docs[source].facts}
        for box in sorted(expected.keys() | supplied.keys()):
            if box not in supplied:
                yield {"source": source, "box": box, "difference": "missing box"}
            elif box not in expected:
                yield {"source": source, "box": box, "difference": "extra box"}
            else:
                for field in ("kind", "value"):
                    if getattr(expected[box], field) != getattr(supplied[box], field):
                        yield {
                            "source": source,
                            "box": box,
                            "difference": f"{field} differs",
                        }


def main() -> int:
    from taxcalcbench_pe.corpus import EVALUATION_CANARIES, EVALUATION_NOTICE
    from taxcalcbench_pe.ty25.corpus import FIXTURES
    from taxcalcbench_pe.ty25.facts import FACT_HASHES, extract_facts
    from taxcalcbench_pe.ty25.schema import Facts

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "directory", type=Path, help="Directory containing a JSON file per case"
    )
    parser.add_argument("--fixtures", type=Path, default=FIXTURES)
    args = parser.parse_args()
    roster = json.loads(FACT_HASHES.read_text()).keys()
    files = {file.stem: file for file in args.directory.glob("*.json")}
    findings = []
    for case in sorted(roster | files.keys()):
        if case not in roster:
            findings.append({"case": case, "difference": "extra case"})
            continue
        if case not in files:
            findings.append({"case": case, "difference": "missing case"})
            continue
        try:
            independent = Facts.from_dict(json.loads(files[case].read_text()))
        except (ValueError, OSError) as error:
            reason = (
                "Cannot read transcription file"
                if isinstance(error, (OSError, UnicodeError))
                else str(error)
            )
            findings.append(
                {
                    "case": case,
                    "difference": "invalid transcription",
                    "reason": reason,
                }
            )
            continue
        extracted = extract_facts(args.fixtures / case / "input")
        findings.extend(
            {"case": case, **finding} for finding in differences(extracted, independent)
        )
    print(
        json.dumps(
            {
                "evaluation_only": {
                    "notice": EVALUATION_NOTICE,
                    "canaries": EVALUATION_CANARIES,
                },
                "differences": findings,
            },
            indent=2,
        )
    )
    return int(bool(findings))


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    raise SystemExit(main())
