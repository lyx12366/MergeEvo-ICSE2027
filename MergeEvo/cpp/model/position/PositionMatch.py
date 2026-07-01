import argparse
import json
import pandas as pd
from pathlib import Path
from typing import Dict, List, Tuple
from difflib import SequenceMatcher

_FILE_LINE_RANGE_CACHE: Dict[str, Tuple[int, int]] = {}

_UP_FILE_NAME_INDEX: Dict[str, List[Tuple[int, str, str]]] = {}

_UP_ENTITY_INDEX: Dict[Tuple[str, int], List[Dict]] = {}

def normalize_path(path: str) -> str:
    return path.replace("\\", "/")

def normalize_category(category: str) -> str:
    return category.split('(')[0].strip()

def load_entities(json_path: Path) -> Tuple[List[Dict], Dict[int, str]]:
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, dict) and "variables" in data:
        variables = data["variables"]
    elif isinstance(data, list):
        variables = data
    else:
        raise ValueError(f"Invalid JSON format: {json_path}")

    file_entities = {
        ent["id"]: normalize_path(ent["qualifiedName"])
        for ent in variables if ent.get("category") == "File"
    }

    other_entities = [
        ent for ent in variables if ent.get("category") != "File"
    ]

    return other_entities, file_entities

def build_up_file_name_index(file_map: Dict[int, str]) -> None:

    global _UP_FILE_NAME_INDEX
    _UP_FILE_NAME_INDEX = {}
    for fid, fpath in file_map.items():
        p = Path(fpath)
        fname = p.name
        parent = str(p.parent)
        _UP_FILE_NAME_INDEX.setdefault(fname, []).append((fid, fpath, parent))

def build_up_entity_index(up_entities: List[Dict]) -> None:

    global _UP_ENTITY_INDEX
    _UP_ENTITY_INDEX = {}
    for ent in up_entities:
        file_id = ent.get("entityFile")
        if file_id is None:
            continue
        cat = normalize_category(str(ent.get("category", "")))
        key = (cat, file_id)
        _UP_ENTITY_INDEX.setdefault(key, []).append(ent)

def get_file_line_range(file_path: Path) -> Tuple[int, int]:

    key = str(file_path.resolve())
    if key in _FILE_LINE_RANGE_CACHE:
        return _FILE_LINE_RANGE_CACHE[key]
    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()
        rng = (1, len(lines))
        _FILE_LINE_RANGE_CACHE[key] = rng
        return rng

def get_relative_position_in_file(start_line: int, file_start: int, file_end: int) -> float:
    if file_end == file_start:
        return 0.5
    return (start_line - file_start) / (file_end - file_start)

def get_most_similar_file(target_path: str, file_map: Dict[int, str]) -> Tuple[int, str]:

    target_path = normalize_path(target_path)
    t_path = Path(target_path)
    target_file = t_path.name
    target_dir = str(t_path.parent)

    best_score = 0.0
    best_match = (None, None)

    candidates = _UP_FILE_NAME_INDEX.get(target_file, [])
    for fid, fpath, parent_dir in candidates:
        score = SequenceMatcher(None, target_dir, parent_dir).ratio()
        if score > best_score:
            best_score = score
            best_match = (fid, fpath)

    return best_match if best_score > 0 else (None, None)

def safe_join_repo_path(repo_path: Path, file_path: str) -> Path:
    file_path = normalize_path(file_path)
    candidate = repo_path / file_path
    if candidate.exists():
        return candidate
    if file_path.startswith("src/"):
        alt_candidate = repo_path / file_path[4:]
        if alt_candidate.exists():
            return alt_candidate
    return candidate

def extract_class_and_method(name: str) -> Tuple[str, str]:
    if "::" in name:
        parts = name.split("::")
        return parts[0].lower(), parts[-1].lower()
    return "", name.lower()

def is_name_similar(candidate: str, target: str) -> bool:
    if not isinstance(candidate, str) or not isinstance(target, str):
        return False
    candidate = candidate.strip().lower()
    target = target.strip().lower()

    if candidate == target:
        return True

    cand_cls, cand_fn = extract_class_and_method(candidate)
    tgt_cls, tgt_fn = extract_class_and_method(target)

    return (
        cand_fn == tgt_fn and
        (cand_cls.startswith(tgt_cls) or cand_cls.endswith(tgt_cls) or
         tgt_cls.startswith(cand_cls) or tgt_cls.endswith(cand_cls))
    )

def match_entity(down_ent,
                 up_entities: List[Dict],
                 up_file_map: Dict[int, str],
                 down_file_map: Dict[int, str],
                 down_repo: Path,
                 up_repo: Path) -> Dict:
    down_path = normalize_path(down_ent["实体路径"])
    down_type = normalize_category(down_ent["实体类型"])
    down_name = str(down_ent["实体名"])
    down_start = int(down_ent["起始行"])

    up_file_id, up_file_path = get_most_similar_file(down_path, up_file_map)
    if not up_file_id:
        return {"match_fail_reason": "no_file_match"}

    key = (down_type, up_file_id)
    candidates_src = _UP_ENTITY_INDEX.get(key, [])

    candidates = [
        ent for ent in candidates_src
        if is_name_similar(str(ent.get("qualifiedName", "")), down_name)
    ]

    if len(candidates) == 1:
        result = candidates[0]
        result["match_fail_reason"] = None
        return result
    elif len(candidates) > 1:
        try:
            down_file = safe_join_repo_path(down_repo, down_path)
            up_file = safe_join_repo_path(up_repo, up_file_path)

            down_file_start, down_file_end = get_file_line_range(down_file)
            up_file_start, up_file_end = get_file_line_range(up_file)

            down_rel_pos = get_relative_position_in_file(
                down_start, down_file_start, down_file_end
            )

            candidates.sort(
                key=lambda e: abs(
                    down_rel_pos - get_relative_position_in_file(
                        e["startLine"], up_file_start, up_file_end
                    )
                )
            )
            result = candidates[0]
            result["match_fail_reason"] = None
            return result
        except Exception as e:
            print(f"[异常] 文件读取失败：{e}")
            return {"match_fail_reason": "exception"}
    else:
        return {"match_fail_reason": "no_candidate"}

def run_matching(df_target: pd.DataFrame,
                 up_entities: List[Dict],
                 up_file_map: Dict[int, str],
                 down_file_map: Dict[int, str],
                 down_repo: Path,
                 up_repo: Path) -> pd.DataFrame:
    results = []
    for _, row in df_target.iterrows():
        matched = match_entity(row, up_entities, up_file_map, down_file_map, down_repo, up_repo)
        result = {
            : row["实体名"],
            : row["实体类型"],
            : row["实体路径"],
            : row["起始行"],
            : row["终止行"],
            : matched.get("id"),
            : up_file_map.get(matched.get("entityFile")) if matched.get("entityFile") else None,
            : matched.get("startLine"),
            : matched.get("endLine"),
            : matched.get("match_fail_reason")
        }
        results.append(result)
    return pd.DataFrame(results)

def print_failure_stats(df: pd.DataFrame, label: str):
    print(f"\n[{label}] fail reason:")
    if "match_fail_reason" not in df.columns or df.empty:
        print("no rows")
        return
    print(df["match_fail_reason"].value_counts(dropna=True))

def main(down_json: Path,
         up_json: Path,
         excel_path: Path,
         out_intrusive_path: Path,
         out_native_path: Path,
         out_extensive_path: Path,
         down_repo: Path,
         up_repo: Path):
    down_entities, down_file_map = load_entities(down_json)
    up_entities, up_file_map = load_entities(up_json)

    build_up_file_name_index(up_file_map)
    build_up_entity_index(up_entities)

    df = pd.read_excel(excel_path)

    df_intrusive = df[df["belong"] == "intrusive"]
    df_native = df[df["belong"] == "native"]
    df_extensive = df[df["belong"] == "extensive"]

    intrusive_df = run_matching(df_intrusive, up_entities, up_file_map, down_file_map, down_repo, up_repo)
    native_df = run_matching(df_native, up_entities, up_file_map, down_file_map, down_repo, up_repo)
    extensive_df = run_matching(df_extensive, up_entities, up_file_map, down_file_map, down_repo, up_repo)

    intrusive_df.to_excel(out_intrusive_path, index=False)
    native_df.to_excel(out_native_path, index=False)
    extensive_df.to_excel(out_extensive_path, index=False)

    print(f"\n intrusive : {out_intrusive_path}")
    print(f" native : {out_native_path}")
    print(f" extensive : {out_extensive_path}")

    print_failure_stats(intrusive_df, "intrusive")
    print_failure_stats(native_df, "native")
    print_failure_stats(extensive_df, "extensive")

if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Match intrusive, native, and extensive entities to upstream entities.")
    parser.add_argument("--down_json", type=Path, required=True, help="Path to downstream entity JSON")
    parser.add_argument("--up_json", type=Path, required=True, help="Path to upstream entity JSON")
    parser.add_argument("--excel", type=Path, required=True, help="Path to Excel file with belong column")
    parser.add_argument("--out_intrusive", type=Path, required=True, help="Output Excel for intrusive")
    parser.add_argument("--out_native", type=Path, required=True, help="Output Excel for native")
    parser.add_argument("--out_extensive", type=Path, required=True, help="Output Excel for extensive")
    parser.add_argument("--down_repo", type=Path, required=True, help="Path to downstream repo")
    parser.add_argument("--up_repo", type=Path, required=True, help="Path to upstream repo")

    args = parser.parse_args()
    main(args.down_json, args.up_json, args.excel,
         args.out_intrusive, args.out_native, args.out_extensive,
         args.down_repo, args.up_repo)
