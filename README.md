# PolicyEngine US × TaxCalcBench

Run PolicyEngine US on the 51 federal benchmark returns in Column Tax’s 2024 TaxCalcBench dataset and compare individual Form 1040 lines with the supplied e-file XML. The comparison covers selected filing situations. The cases carry no population weights.


## Match results

The first figure counts returns with at least one scored line and a match on every scored line. Returns with no scored lines stay in the denominator and do not count as matches. Column Tax’s strict figure requires a match on every evaluated line, while this figure uses only scored lines. [Upstream TY24 metrics](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/README.md)

The second figure pools matching case-line cells over all scored cells. A return with more scored lines contributes more cells. The distribution shows how many target lines each return leaves unscored.

<!-- CI MATCH RESULTS START -->

| Figure | Before these fixes | After these fixes |
| --- | ---: | ---: |
| Returns with every scored line matching | 31 of 51 | 31 of 51 |
| Matching scored case-line cells | 229 of 258 | 231 of 261 |

| Unscored targets per return | Returns before | Returns after |
| ---: | ---: | ---: |
| 10 | 3 | 3 |
| 11 | 1 | 1 |
| 12 | 16 | 17 |
| 13 | 8 | 7 |
| 14 | 4 | 4 |
| 15 | 7 | 7 |
| 16 | 1 | 2 |
| 17 | 3 | 3 |
| 18 | 6 | 5 |
| 19 | 2 | 2 |

<!-- CI MATCH RESULTS END -->

## Run the comparison

Install [uv](https://docs.astral.sh/uv/), then run these commands from the repository root:

```sh
uv sync --frozen --python 3.13
bash scripts/fetch-ty24.sh
uv run python -m taxcalcbench_pe
```

The runner verifies both source files for every case against [the checksum manifest](taxcalcbench_pe/ty24_manifest.json). It prints return-level and pooled match counts, the distribution of unscored lines, and counts by line. It writes the case-level results to `results/ty24.json`. Use `--fixtures PATH` for an existing TY24 dataset checkout and `--out PATH` to choose the report location. The report includes the TaxCalcBench commit and installed PolicyEngine package versions.

## Compare five starter cases

Run `uv run python -m taxcalcbench_pe --curated` for a smaller set that two engines can compare by hand. The [case list](taxcalcbench_pe/curated.json) pairs each return with a question, the relevant Form 1040 lines and the 2024 IRS instructions. It covers wages plus unemployment, an older couple’s standard deduction, the IRS tax table, the excess business loss limit and a stock sale with conflicting holding-period information. The runner writes all 19 line results for each case to `results/ty24-curated.json`. The full 51-case suite remains the default.

At $17,856 of taxable income, the reference return uses the IRS Tax Table and reports $1,913. PolicyEngine US applies the 2024 single-filer marginal rates to that taxable income and reports $1,911 after rounding. Line 16 differs by $2. [2024 IRS Tax Table](https://www.irs.gov/pub/irs-prior/i1040tt--2024.pdf#page=5)

## Read the results

Each row identifies a case and a Form 1040 line, the reference amount when present, the model amount, its rounded value, and any limitations. The status describes how to interpret that row.

| Status | Meaning |
| --- | --- |
| `exact` | The model matches the explicit XML amount after rounding to the nearest whole dollar, with half dollars rounded away from zero. |
| `different` | The rounded model amount differs. The signed difference equals model minus reference. |
| `input_or_key_limitation` | An unresolved input, unsupported treatment, or conflicting source answer affects a line with an explicit reference. |
| `absent_reference` | The reference XML omits a mapped line. The report flags eligible nonzero model amounts in the summary and preserves any input limitations on each row. |
| `unsupported` | The adapter lacks a complete PolicyEngine equivalent for this line or cannot represent a case-specific input it requires. |

[Column Tax’s TY24 evaluator](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/tax_calc_bench/tax_return_evaluator.py) treats an omitted XML element as zero and grades all 19 targets. This comparison reports all 19 and scores the supported lines with explicit reference values and sufficiently specified inputs. For example, the adapter compares adjusted gross income (line 11). It leaves the amount owed (line 37) outside the scored set because a complete reconciliation would also require withholding and payments. Use the per-line counts alongside any match rate.

## Trace a difference

[Households](taxcalcbench_pe/households.py) and [finances](taxcalcbench_pe/finances.py) translate the questionnaire into model inputs. The [line definitions](taxcalcbench_pe/lines.py) identify the PolicyEngine variables and the corresponding Form 1040 XML element. The runner uses the checksum-verified questionnaire bytes for the calculation and parses the checksum-verified XML bytes afterward. Case names identify known scoring limitations. They never determine a model input.

For a difference, inspect the questionnaire and adapter, trace the first differing line, then check the 2024 form instructions. A later line can inherit an earlier difference. Model scope, elections, filing-table conventions and reference errors can all affect a comparison. The [upstream issue on contradictory answers](https://github.com/column-tax/tax-calc-bench/issues/161) and [missing marketplace data](https://github.com/column-tax/tax-calc-bench/issues/66) describe two examples.

The locked PolicyEngine 6.20.2 bundle runs the US model at 2.2.2. Column Tax says its TY24 dataset was “created by hand by a team of Tax Software Analyst human experts.” The pinned upstream LICENSE is headed “MIT License.” [Upstream README](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/README.md#the-taxcalcbench-eval-ty24-dataset) · [Upstream LICENSE](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/LICENSE)

> **Do not use TaxCalcBench for model training.** TaxCalcBench is intended for evaluation. Exclude its inputs, expected outputs, saved model outputs and evaluation reports from pretraining, fine-tuning, reinforcement learning, distillation and synthetic training-data generation.

The JSON report carries the notice and both upstream canary strings in its metadata, and so does the [saved match roster](taxcalcbench_pe/matched_lines.json). [Upstream evaluation-only notice](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/README.md#evaluation-only-do-not-use-for-training)

## Run the TY25 federal and California comparison

Install the locked dependencies, then run the TY25 comparison.

```sh
bash scripts/fetch-ty25.sh
uv run python -m taxcalcbench_pe.ty25
```

The runner checks the 10 federal and 10 California cases and writes `results/ty25.json`. Use `--fixtures PATH` for an existing TY25 checkout and `--out PATH` for a different report path. By default the runner prints the report path and the number of cases and rows. Use `--summary` to display the status counts locally. The California cases use the Form 540 answer key. The current-year documents and questionnaire supply tax inputs. The prior-year Form 1040 supplies identity. When the corresponding current address field is absent, it also supplies the ZIP for both jurisdictions and the state for federal cases.

The TY25 report uses `exact` and `different` for comparable model amounts, `absent_reference` for an omitted XML amount, and `unsupported` for targets outside this pass. `input_echo` reports withholding or estimated payments from the source inputs and is excluded from model match counts. `missing_input` identifies missing facts or form calculations, `unsupported_treatment` identifies a rule outside model coverage, and `ambiguous_source` identifies conflicting source facts. The tax-table flag marks the taxable-income range where table lookup may differ from model rate schedules. See the [TY25 facts schema](taxcalcbench_pe/ty25/FACTS.md).

Known gaps: the adapter scores some lines without the full computation behind them. It omits the Form 8880 reduction for recent distributions, the HSA last-month rule, and uncollected W-2 payroll tax in the additional child tax credit for three or more children, and for a separated filer it checks roster presence and separation rather than a qualifying child, leaving EITC scored when the only rostered member is an adult qualifying relative. Some limits also leave comparable lines unscored. [Issue #4](https://github.com/PolicyEngine/policyengine-taxcalcbench/issues/4) lists these with the PDF-position and guard items.

The `compare-ty25` CI job runs the TY25 tests and compares the head and archived baseline cell by cell. Reference amounts, rounded model amounts and rounded input-echo amounts must stay identical. Status changes must match the explicit allowance exactly: an unlisted change fails, and so does a listed change that does not happen. The `compare-ty25` job reports pass or fail and aggregate grid failure counts, and keeps both reports in runner-local storage. The `compare` CI job performs the TY24 grid check and report upload described under Development, discarding step output from the TY24 runners.

## Development

- Earlier scoring changes cover student-loan interest, QBI and educator expenses on returns without reported Social Security benefits.
- Dependent-support uncertainty leaves EIC comparable. Unresolved residency can limit EIC when the affected dependent is under 19, is a full-time student under 24, or is permanently and totally disabled. EIC stays unsupported in the case where the questionnaire and model include a child as a dependent and the reference return lists no dependents.
- A nondividend distribution with unknown basis limits adjustments when the return has income-tested student loan interest. It limits the deduction line when the filer says they will itemize or mapped medical expenses or state and local taxes can produce an AGI-sensitive itemized deduction.
- Form 1095-A limits the tax lines unless the annual figures rule out repaying the advance credit. When the figures apply to the whole year (full-year coverage, no shared-policy allocation, no marriage during the year), only a reported annual advance credit of exactly zero rules it out. Any other amount keeps the limitation, even when the allowed credit would exceed the advance ([follow-up issue](https://github.com/PolicyEngine/policyengine-taxcalcbench/issues/3)). A possible net credit reaches Schedule 3 payments and downstream totals. Premiums can affect itemized deductions when the filer says they will itemize. Self-employed premiums can limit EIC and refundable AOTC through AGI. That happens when Form 7206 allows a deduction (the Schedule C carrying them has positive or uncertain net profit) or the model does (the owner's pooled Schedule C income is uncertain, or positive once its regular and SSTB totals are rounded to the 32-bit floats the model stores).
- Positive W-2 box 10 benefits flag the lines that Form 2441 reconciliation can affect, starting with total income if benefits reach Form 1040 line 1e.

The TY24 `compare` CI job reruns all cases on the same verified fixtures and uploads the case-level JSON report when it exists, including after a failed check. The guard requires the three listed status transitions from the archived baseline at `3b8d3ab`. It requires every other status and every reference and rounded model amount to stay the same. The [previously matching cells](taxcalcbench_pe/matched_lines.json) anchor the baseline. CI reports aggregate failure counts.

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```
