# TY25 PDF facts

Create one UTF-8 JSON file per case and name it for the case, for example
`ty25-us-001.json`. Transcribe the populated fields from the PDFs in that case's
`input/` directory. Keep these files local for evaluation.

Use an object with a `documents` array. Each document has a `source` filename
without directories, a `form`, and a `facts` array. Each fact has the identifier
`box`, the classification `kind`, and the visible text `value`. The document
containing a fact identifies its source. The parser checks each value against
the box its text matrix places it in, not against where the page renders it
([issue #4](https://github.com/PolicyEngine/policyengine-taxcalcbench/issues/4)). For example, this imaginary document
shows how to preserve punctuation and an explicit zero.

```json
{
  "documents": [
    {
      "source": "1099int_1.pdf",
      "form": "1099-INT",
      "facts": [
        {"box": "1", "kind": "money", "value": "1,456.70"},
        {"box": "4", "kind": "money", "value": "0"}
      ]
    }
  ]
}
```

Record each box once per document. Leave a blank box out of the array. A lone
`/` marks a blank state and payer's state ID in Form 1099-R box 15 and Form
W-2G box 13. Preserve punctuation in other text boxes. Use
`money` for dollar amounts, preserving the sign, commas, decimal point and
cents as printed. Use `date` for dates printed with slashes, `checkbox` for
boxes marked with a visible `X`, `ssn` for SSNs with the printed hyphens, and
`text` for other entries. Preserve internal spaces and remove surrounding
whitespace. Document and box order are flexible. Canonical serialization
sorts documents by filename, facts by box identifier, and object keys
lexicographically. It uses UTF-8 with no formatting whitespace or trailing
newline. The per-case SHA-256 hashes cover these canonical bytes.

## Box identifiers

Use the printed box number, including lowercase letters where present. The table
lists the supported box identifiers for the pinned templates. The additional keys
identify printed fields without a unique box number. Current-year payee forms list
the recipient's name and SSN as `recipient_name` and `recipient_ssn`. The W-2 uses
its printed identity boxes.

| Form | Money boxes | Other recorded boxes |
| --- | --- | --- |
| `1040` | | `taxpayer_first_name`, `taxpayer_last_name`, `taxpayer_ssn`, corresponding `spouse_*` keys, `city`, `state`, `zip_code`, and `dependent_name.N`, `dependent_ssn.N`, `dependent_relationship.N` with rows numbered from 1 |
| `W-2` | `1`–`8`, `10`, `11`, `12a`, `12b`, `12d`, `16`–`19` | `a` for SSN, `b` for EIN, `c_name` for employer name, `e_first_name`, `e_last_name`, `12a_code`, `12b_code`, `12d_code`, `13_retirement`, `14` for the full visible entry, `15` for state and `15_id` for employer state ID |
| `W-2G` | `1`, `4`, `14`, `15` | `calendar_year_suffix`, `2` for date, `3` for wager type, `13` for the state and payer's state ID as printed |
| `1098` | `1`, `2`, `4` | `calendar_year`, `3` for date |
| `1098-E` | `1` | Standard recipient fields |
| `1098-T` | `1` | `8` for the half-time checkbox, `filer_tin` for the school’s employer identification number |
| `1099-B` | `1d`, `1e` | `8949` for the applicable Form 8949 checkbox letter, `1a` for description, `1b` and `1c` for dates, `2_long`, `2_short` and `2_ordinary` for the box 2 checkboxes |
| `1099-DIV` | `1a`, `1b`, `2a` | `calendar_year` |
| `1099-G` | `1`, `4` | `calendar_year` |
| `1099-INT` | `1`–`6`, `8`–`12` | `7` for the country or territory field, `calendar_year` |
| `1099-MISC` | `1`–`6`, `8`–`12`, `15` | `calendar_year` |
| `1099-NEC` | `1` | Standard recipient fields |
| `1099-R` | `1`, `2a`, `4`, `5`, `10`, `14`, `16` | `2b_total` for the total distribution checkbox, `7` for the distribution code, `7_ira` for the IRA/SEP/SIMPLE checkbox, `15` for the state and payer's state ID as printed |
| `1099-SA` | `1`, `2`, `4` | `3` for the distribution code, `5_hsa` for the HSA checkbox, `calendar_year` |

Transcribe identity fields only from the prior-year Form 1040, including its
mailing city, state and ZIP. The text layers contain filled numeric entries on
line 11 in 19 of the 20 prior returns and on line 36 in five. These entries use a
different font from the printed standard deduction figures. Current-year PDF
facts preserve document ownership through recipient names and SSNs. The adapter
looks up the owner from those fields, so the JSON omits a derived owner key.

## Compare a transcription

```sh
uv run python scripts/compare_facts.py /path/to/transcribed
```

The command reports each disagreement by case, source filename, box and field.
It reports missing or extra cases, files or boxes as well. A disagreement yields
exit code 1. Use `--fixtures` to choose an existing TY25 case directory. The
command reads the PDF inputs of both jurisdictions.
