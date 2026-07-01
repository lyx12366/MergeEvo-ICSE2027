# MergeEvo Java Main Tool

## Requirements

- Python 3.9+
- pandas
- openpyxl
- requests
- ijson (optional, enables streaming parsing of large ENRE JSON files)
- Java ENRE entity-dependency JSON files
- An LLM API key for the LLM-based stage (`model/model.py`):
  - `LLM_PROVIDER=dashscope` (default): `DASHSCOPE_API_KEY` (or the legacy `DEEPSEEK_API_KEY`)
  - `LLM_PROVIDER=siliconflow`: `SILICONFLOW_API_KEY`
  - the model name can be overridden with `GIT_DIFF_JAVA_MODEL`

Install dependencies:

```bash
pip install -r requirements.txt
```

## Workflow

1. `model/diff/git-diff.py`: exports the raw diff between the upstream (U0) and downstream (D0) repositories to a `.txt` file.
2. `model/diff/git-diff1.py`: parses the diff `.txt` into per-file added/deleted line numbers.
3. `model/diff/git-diff2.py`: classifies each downstream entity as `intrusive` / `native` / `extensive` based on the diff line numbers.
4. `model/position/build_entity_map.py`: builds an id-based entity map between the upstream and downstream Java ENRE JSON files.
5. `model/position/PositionMatch.py`: aligns downstream entities (per `belong` category) with their matching upstream (U0) entities.
6. `model/influ/evolution.py`: analyzes historical co-change to find entities that changed together with each intrusive entity.
7. `model/influ/logical_enhance.py`: combines logical dependency scope and co-change strength into a weighted `enhanced_change_impact_score`.
8. `model/PositionMatch_U1.py`: aligns intrusive downstream entities (already matched to U0) with the new upstream version (U1).
9. `model/model.py`: performs risk/strategy analysis and generates conflict-resolution code for each intrusive entity.

## Example

```bash
python model/diff/git-diff.py <U0_REPO> <D0_REPO> <OUT_DIR>/diff.txt
python model/diff/git-diff1.py <OUT_DIR>/diff.txt <OUT_DIR>/diff.xlsx
python model/diff/git-diff2.py <D0_JSON> <OUT_DIR>/diff.xlsx <OUT_DIR>/belong.xlsx

python model/position/build_entity_map.py <U0_JSON> <D0_JSON> <OUT_DIR>/entity_map.json
python model/position/PositionMatch.py --down_json <D0_JSON> --up_json <U0_JSON> --excel <OUT_DIR>/belong.xlsx --out_intrusive <OUT_DIR>/match_intrusive.xlsx --out_native <OUT_DIR>/match_native.xlsx --out_extensive <OUT_DIR>/match_extensive.xlsx --down_repo <D0_REPO> --up_repo <U0_REPO>

python model/influ/evolution.py <OUT_DIR>/match_intrusive.xlsx <D0_JSON> <D0_REPO> <OUT_DIR>/cochange.xlsx --max_commits 100 --topk 10
python model/influ/logical_enhance.py <OUT_DIR>/cochange.xlsx <D0_JSON> <OUT_DIR>/influence.xlsx --threshold 3 --logic_weight 0.7 --history_weight 0.3

python model/PositionMatch_U1.py --match_intrusive <OUT_DIR>/match_intrusive.xlsx --up_old_json <U0_JSON> --up_new_json <U1_JSON> --up_old_repo <U0_REPO> --up_new_repo <U1_REPO> --out_u1_match <OUT_DIR>/u1_match.xlsx --out_3way <OUT_DIR>/three_way_match.xlsx

python model/model.py <OUT_DIR>/match_intrusive.xlsx <OUT_DIR>/influence.xlsx <U0_REPO> <D0_REPO> <RISK_OUT_DIR> <U1_REPO> <U1_JSON> --workers 10
```
