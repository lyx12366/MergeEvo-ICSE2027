#!/usr/bin/env python3

import argparse
import io
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

try:
    import ijson
except ImportError:
    ijson = None

_FILE_LINE_RANGE_CACHE: Dict[str, Tuple[int, int]] = {}

_UP_FILE_NAME_INDEX: Dict[str, List[Tuple[int, str, str]]] = {}

_UP_ENTITY_INDEX: Dict[Tuple[str, int], List[Dict]] = {}


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if isinstance(path, str) else ""


def normalize_category(category: str) -> str:
    return str(category).split("(")[0].strip()


def extract_line_range(ent: Dict) -> Tuple[Optional[int], Optional[int]]:
    start = ent.get("startLine")
    end = ent.get("endLine")

    if start is None or end is None:
        loc = ent.get("location") or {}
        start = loc.get("startLine")
        end = loc.get("endLine")

    try:
        if start is not None:
            start = int(start)
        if end is not None:
            end = int(end)
    except (ValueError, TypeError):
        return None, None

    return start, end


def iter_variables_stream_with_encoding(json_path: Path, encoding: str):
    if ijson is None:
        raise RuntimeError("缺少依赖 ijson。请先执行: pip install ijson")

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding=encoding, errors="strict")
        for item in ijson.items(text, "variables.item"):
            yield item


def iter_variables_stream_with_fallback(json_path: Path):
    last_err: Optional[Exception] = None
    for enc in ["utf-8", "gb18030"]:
        try:
            yield enc, iter_variables_stream_with_encoding(json_path, enc)
            return
        except Exception as e:
            last_err = e

    raise RuntimeError(
        "无法解析 JSON。已尝试编码: utf-8, gb18030。"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def build_indexes_from_json(json_path: Path) -> Tuple[Dict[int, str], Dict[Tuple[str, int], List[Dict]], str]:
    file_map: Dict[int, str] = {}
    entity_list: List[Dict] = []
    used_encoding = "utf-8"

    parse_ok = False
    last_err: Optional[Exception] = None
    for enc in ["utf-8", "gb18030"]:
        try:
            file_map = {}
            entity_list = []
            for item in iter_variables_stream_with_encoding(json_path, enc):
                cat = item.get("category")
                if cat == "File":
                    fpath = normalize_path(item.get("File") or item.get("qualifiedName") or "")
                    fid = item.get("id")
                    if isinstance(fid, int):
                        file_map[fid] = fpath
                else:
                    entity_list.append(item)
            used_encoding = enc
            parse_ok = True
            break
        except Exception as e:
            last_err = e
            print(f"警告: 解析 {json_path.name} 时编码 {enc} 失败，继续尝试。原因: {type(e).__name__}: {e}")

    if not parse_ok:
        raise RuntimeError(
            "解析实体 JSON 失败。已尝试编码: utf-8, gb18030。"
            f"最后错误: {type(last_err).__name__}: {last_err}"
        )

    path_to_file_id: Dict[str, int] = {}
    for fid, fpath in file_map.items():
        if fpath:
            path_to_file_id.setdefault(fpath, fid)

    entity_index: Dict[Tuple[str, int], List[Dict]] = {}

    for ent in entity_list:
        cat = normalize_category(ent.get("category", ""))

        file_id = ent.get("entityFile")
        if file_id is None:
            ent_file_path = normalize_path(ent.get("File") or "")
            file_id = path_to_file_id.get(ent_file_path)

        if not isinstance(file_id, int):
            continue

        start, end = extract_line_range(ent)
        if start is None or end is None:
            continue

        match_name = str(ent.get("qualifiedName") or ent.get("name") or "")
        if not match_name:
            continue

        normalized_ent = {
            "id": ent.get("id"),
            "category": cat,
            "entityFile": file_id,
            "startLine": start,
            "endLine": end,
            "qualifiedName": match_name,
        }

        key = (cat, file_id)
        entity_index.setdefault(key, []).append(normalized_ent)

    print(
        f"[Info] 加载 {json_path.name} 完成（编码: {used_encoding}），"
        f"文件映射: {len(file_map)}，可匹配实体: {sum(len(v) for v in entity_index.values())}"
    )
    return file_map, entity_index, used_encoding


def build_up_file_name_index(file_map: Dict[int, str]) -> None:
    global _UP_FILE_NAME_INDEX
    _UP_FILE_NAME_INDEX = {}
    for fid, fpath in file_map.items():
        p = Path(fpath)
        fname = p.name
        parent = str(p.parent)
        _UP_FILE_NAME_INDEX.setdefault(fname, []).append((fid, fpath, parent))


def set_up_entity_index(entity_index: Dict[Tuple[str, int], List[Dict]]) -> None:
    global _UP_ENTITY_INDEX
    _UP_ENTITY_INDEX = entity_index


def get_file_line_range(file_path: Path) -> Tuple[int, int]:
    key = str(file_path.resolve())
    if key in _FILE_LINE_RANGE_CACHE:
        return _FILE_LINE_RANGE_CACHE[key]

    with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
        lines = f.readlines()

    rng = (1, len(lines) if lines else 1)
    _FILE_LINE_RANGE_CACHE[key] = rng
    return rng


def get_relative_position_in_file(start_line: int, file_start: int, file_end: int) -> float:
    if file_end == file_start:
        return 0.5
    return (start_line - file_start) / (file_end - file_start)


def get_most_similar_file(target_path: str) -> Tuple[Optional[int], Optional[str]]:
    target_path = normalize_path(target_path)
    t_path = Path(target_path)
    target_file = t_path.name
    target_dir = str(t_path.parent)

    best_score = 0.0
    best_match: Tuple[Optional[int], Optional[str]] = (None, None)

    candidates = _UP_FILE_NAME_INDEX.get(target_file, [])
    for fid, fpath, parent_dir in candidates:
        score = SequenceMatcher(None, target_dir, parent_dir).ratio()
        if score > best_score:
            best_score = score
            best_match = (fid, fpath)

    return best_match if best_score > 0 else (None, None)


def safe_join_repo_path(repo_path: Path, file_path: str) -> Path:
    file_path = normalize_path(file_path).lstrip("./")
    candidate = repo_path / file_path
    if candidate.exists():
        return candidate

    if file_path.startswith("src/"):
        alt_candidate = repo_path / file_path[4:]
        if alt_candidate.exists():
            return alt_candidate

    return candidate


def extract_owner_and_member(name: str) -> Tuple[str, str]:
    if not isinstance(name, str):
        return "", ""

    s = name.strip().lower()
    if not s:
        return "", ""

    for sep in ["::", "#"]:
        if sep in s:
            parts = [p for p in s.split(sep) if p]
            if len(parts) >= 2:
                return sep.join(parts[:-1]), parts[-1]

    if "." in s:
        parts = [p for p in s.split(".") if p]
        if len(parts) >= 2:
            return ".".join(parts[:-1]), parts[-1]

    return "", s


def is_name_similar(candidate: str, target: str) -> bool:
    if not isinstance(candidate, str) or not isinstance(target, str):
        return False

    c = candidate.strip().lower()
    t = target.strip().lower()

    if c == t:
        return True

    c_owner, c_member = extract_owner_and_member(c)
    t_owner, t_member = extract_owner_and_member(t)

    if c_member and t_member and c_member == t_member:
        if not c_owner or not t_owner:
            return True
        return (
            c_owner.startswith(t_owner)
            or c_owner.endswith(t_owner)
            or t_owner.startswith(c_owner)
            or t_owner.endswith(c_owner)
        )

    return False


def match_entity(down_ent: pd.Series, up_file_map: Dict[int, str], down_repo: Path, up_repo: Path) -> Dict:
    down_path = normalize_path(str(down_ent.get("实体路径", "")))
    down_type = normalize_category(str(down_ent.get("实体类型", "")))
    down_name = str(down_ent.get("实体名", ""))

    try:
        down_start = int(down_ent.get("起始行"))
    except (ValueError, TypeError):
        return {"match_fail_reason": "invalid_down_start"}

    up_file_id, up_file_path = get_most_similar_file(down_path)
    if up_file_id is None or up_file_path is None:
        return {"match_fail_reason": "no_file_match"}

    key = (down_type, up_file_id)
    candidates_src = _UP_ENTITY_INDEX.get(key, [])

    candidates = [
        ent for ent in candidates_src
        if is_name_similar(str(ent.get("qualifiedName", "")), down_name)
    ]

    if len(candidates) == 1:
        result = dict(candidates[0])
        result["match_fail_reason"] = None
        return result

    if len(candidates) > 1:
        try:
            down_file = safe_join_repo_path(down_repo, down_path)
            up_file = safe_join_repo_path(up_repo, up_file_path)

            down_file_start, down_file_end = get_file_line_range(down_file)
            up_file_start, up_file_end = get_file_line_range(up_file)

            down_rel_pos = get_relative_position_in_file(down_start, down_file_start, down_file_end)

            candidates.sort(
                key=lambda e: abs(
                    down_rel_pos
                    - get_relative_position_in_file(int(e["startLine"]), up_file_start, up_file_end)
                )
            )
            result = dict(candidates[0])
            result["match_fail_reason"] = None
            return result
        except Exception as e:
            print(f"[异常] 文件读取失败：{e}")
            return {"match_fail_reason": "exception"}

    return {"match_fail_reason": "no_candidate"}


def run_matching(df_target: pd.DataFrame, up_file_map: Dict[int, str], down_repo: Path, up_repo: Path) -> pd.DataFrame:
    results = []
    for _, row in df_target.iterrows():
        matched = match_entity(row, up_file_map, down_repo, up_repo)
        result = {
            "实体名": row.get("实体名"),
            "实体类型": row.get("实体类型"),
            "实体路径": row.get("实体路径"),
            "起始行": row.get("起始行"),
            "终止行": row.get("终止行"),
            "matched_id": matched.get("id"),
            "matched_file": up_file_map.get(matched.get("entityFile")) if matched.get("entityFile") is not None else None,
            "matched_start": matched.get("startLine"),
            "matched_end": matched.get("endLine"),
            "match_fail_reason": matched.get("match_fail_reason"),
        }
        results.append(result)

    return pd.DataFrame(results)


def print_failure_stats(df: pd.DataFrame, label: str):
    print(f"\n[{label}] fail reason:")
    print(df["match_fail_reason"].value_counts(dropna=True))


def main(
    down_json: Path,
    up_json: Path,
    excel_path: Path,
    out_intrusive_path: Path,
    out_native_path: Path,
    out_extensive_path: Path,
    down_repo: Path,
    up_repo: Path,
):
    down_file_map, _down_entity_index, down_enc = build_indexes_from_json(down_json)
    up_file_map, up_entity_index, up_enc = build_indexes_from_json(up_json)

    print(f"[Info] 下游 JSON 编码: {down_enc}，文件映射: {len(down_file_map)}")
    print(f"[Info] 上游 JSON 编码: {up_enc}，文件映射: {len(up_file_map)}")

    build_up_file_name_index(up_file_map)
    set_up_entity_index(up_entity_index)

    df = pd.read_excel(excel_path)

    required_cols = {"实体名", "实体类型", "实体路径", "起始行", "终止行", "belong"}
    missing = required_cols - set(df.columns)
    if missing:
        raise ValueError(f"Excel 缺少必要列: {sorted(missing)}")

    df_intrusive = df[df["belong"] == "intrusive"]
    df_native = df[df["belong"] == "native"]
    df_extensive = df[df["belong"] == "extensive"]

    intrusive_df = run_matching(df_intrusive, up_file_map, down_repo, up_repo)
    native_df = run_matching(df_native, up_file_map, down_repo, up_repo)
    extensive_df = run_matching(df_extensive, up_file_map, down_repo, up_repo)

    out_intrusive_path.parent.mkdir(parents=True, exist_ok=True)
    out_native_path.parent.mkdir(parents=True, exist_ok=True)
    out_extensive_path.parent.mkdir(parents=True, exist_ok=True)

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
        description="Match intrusive/native/extensive entities to upstream entities (Java adapted)."
    )
    parser.add_argument("--down_json", type=Path, required=True, help="Path to downstream Java entity JSON")
    parser.add_argument("--up_json", type=Path, required=True, help="Path to upstream Java entity JSON")
    parser.add_argument("--excel", type=Path, required=True, help="Path to Excel file with belong column")
    parser.add_argument("--out_intrusive", type=Path, required=True, help="Output Excel for intrusive")
    parser.add_argument("--out_native", type=Path, required=True, help="Output Excel for native")
    parser.add_argument("--out_extensive", type=Path, required=True, help="Output Excel for extensive")
    parser.add_argument("--down_repo", type=Path, required=True, help="Path to downstream repo")
    parser.add_argument("--up_repo", type=Path, required=True, help="Path to upstream repo")

    args = parser.parse_args()
    main(
        args.down_json,
        args.up_json,
        args.excel,
        args.out_intrusive,
        args.out_native,
        args.out_extensive,
        args.down_repo,
        args.up_repo,
    )
