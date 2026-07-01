# Java data

The summarized Java results are included in `../overall_results.xlsx`. Detailed result artifacts are organized by research question, covering the three Java subject projects: `frameworkbase`, `messaging`, and `opt_telephony`.

- `RQ1`: overall resolution outputs for the MergeEvo variants (`ours_dsV4_flash` / `ours_glm5_1` / `ours_qwen3_5`) and the `mergebert` / `mergegen` / `codex_agent_direct` baselines.
- `RQ2`: strategy-level summary CSV files from the main MergeEvo runs.
- `RQ3`: ablation output artifacts (`no_influence` / `no_intrusive_info` / `raw_LLM`), plus the main run reused as the `ours_dsV4_flash` baseline for comparison.
- `RQ4`: expert-review cases and labels.

Each `RQ1`/`RQ3` archive contains `summary.csv` plus the per-entity audit report (`*.txt`) and resolved code (`*_code.txt`) produced by the tool; intermediate pipeline artifacts (diff/position/influence/entity-map files) are not included.
