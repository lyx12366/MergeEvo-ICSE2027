# MergeEvo C/C++ Main Tool

## Requirements

- Python 3.9+
- pandas
- openpyxl
- requests
- ENRE C/C++ entity-dependency JSON files
- `DEEPSEEK_API_KEY` for LLM-based stages

Install dependencies:

```bash
pip install -r requirements.txt
```

## Workflow

1. `model/main.py`: extracts differences, aligns upstream/downstream entities, detects intrusive changes, infers intrusive types, and computes impact influence.
2. `model/PositionMatch_U1.py`: aligns intrusive downstream entities with the new upstream version.
3. `model/model.py`: performs risk/strategy analysis and generates conflict-resolution code.

## Example

```bash
python model/main.py --up_repo <U0_REPO> --down_repo <D0_REPO> --up_json <U0_JSON> --down_json <D0_JSON> --output <OUT_DIR>
python model/PositionMatch_U1.py --match_intrusive <OUT_DIR>/match_intrusive.xlsx --up_old_json <U0_JSON> --up_new_json <U1_JSON> --up_old_repo <U0_REPO> --up_new_repo <U1_REPO> --out_u1_match <OUT_DIR>/u1_match.xlsx --out_3way <OUT_DIR>/three_way_match.xlsx
python model/model.py <OUT_DIR>/three_way_match.xlsx <OUT_DIR>/intrusive_type.xlsx <OUT_DIR>/influence.xlsx <U0_REPO> <D0_REPO> <RISK_OUT_DIR> <U1_REPO> <U1_JSON> --workers 10
```
