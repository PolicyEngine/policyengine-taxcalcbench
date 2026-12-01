# PolicyEngine US × TaxCalcBench

Run PolicyEngine US on the 51 federal benchmark returns in Column Tax’s 2024 TaxCalcBench dataset and compare individual Form 1040 lines with the supplied e-file XML. The comparison covers selected filing situations. Each case has equal standing and carries no population weight.

## Run the comparison

Install [uv](https://docs.astral.sh/uv/), then run these commands from the repository root:

```sh
uv sync --frozen --python 3.13
bash scripts/fetch-ty24.sh
uv run python -m taxcalcbench_pe
```

The runner verifies both source files for every case against [the checksum manifest](taxcalcbench_pe/ty24_manifest.json). It prints counts by line and writes the case-level results to `results/ty24.json`. Use `--fixtures PATH` for an existing TY24 dataset checkout and `--out PATH` to choose the report location. The report includes the TaxCalcBench commit and installed PolicyEngine package versions.

## Compare five starter cases

Run `uv run python -m taxcalcbench_pe --curated` for a smaller set that two engines can compare by hand. The [case list](taxcalcbench_pe/curated.json) pairs each return with a question, the relevant Form 1040 lines and the 2024 IRS instructions. It covers wages plus unemployment, an older couple’s standard deduction, the IRS tax table, the excess business loss limit and a stock sale with conflicting holding-period information. The runner writes all 19 line results for each case to `results/ty24-curated.json`. The full 51-case suite remains the default.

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

[Households](taxcalcbench_pe/households.py) and [finances](taxcalcbench_pe/finances.py) translate the questionnaire into model inputs. The [line definitions](taxcalcbench_pe/lines.py) identify the PolicyEngine variables and the corresponding Form 1040 XML element. The runner checks fixture hashes before calculation and parses reference amounts afterward. Case names identify known scoring limitations. They never determine a model input.

For a difference, inspect the questionnaire and adapter, trace the first differing line, then check the 2024 form instructions. A later line can inherit an earlier difference. Model scope, elections, filing-table conventions and reference errors can all affect a comparison. The [upstream issue on contradictory answers](https://github.com/column-tax/tax-calc-bench/issues/161) and [missing marketplace data](https://github.com/column-tax/tax-calc-bench/issues/66) describe two examples.

The locked PolicyEngine 6.20.2 bundle runs the US model at 2.2.2. Column Tax says its TY24 dataset was “created by hand by a team of Tax Software Analyst human experts.” The pinned upstream LICENSE is headed “MIT License.” [Upstream README](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/README.md#the-taxcalcbench-eval-ty24-dataset) · [Upstream LICENSE](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/LICENSE)

> **Do not use TaxCalcBench for model training.** TaxCalcBench is intended for evaluation. Exclude its inputs, expected outputs, saved model outputs and evaluation reports from pretraining, fine-tuning, reinforcement learning, distillation and synthetic training-data generation.

The JSON report carries the notice and both upstream canary strings in its metadata. [Upstream evaluation-only notice](https://github.com/column-tax/tax-calc-bench/blob/fdfe0db992ae9033f5b8b942633181a3596da64c/README.md#evaluation-only-do-not-use-for-training)

## Development

CI reruns all 51 cases and uploads the JSON report as a workflow artifact. It also runs the committed baseline on the same verified fixtures, checks every case and line for status and reference-amount changes, and reports the aggregate match counts. The regression check allows the documented scoring changes for student-loan interest, QBI, educator expenses on returns without reported Social Security benefits, and the nondependent EIC child. It preserves the [previously matching cells](taxcalcbench_pe/matched_lines.json).

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest -q
```
