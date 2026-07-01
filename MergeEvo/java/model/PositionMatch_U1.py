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
_TARGET_FILE_NAME_INDEX: Dict[str, List[Tuple[int, str, str]]] = {}
_TARGET_ENTITY_INDEX: Dict[Tuple[str, int], List[Dict]] = {}


def normalize_path(path: str) -> str:
    return str(path).replace("\\", "/") if isinstance(path, str) else ""


def normalize_category(category: str) -> str:
    return str(category).split("(")[0].strip()


def safe_int(v, default=None):
    if pd.isna(v):
        return default
    try:
        return int(float(v))
    except Exception:
        return default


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


def load_entities(json_path: Path) -> Tuple[List[Dict], Dict[int, str]]:
    last_err: Optional[Exception] = None
    for enc in ["utf-8", "gb18030", "gb2312"]:
        try:
            file_entities: Dict[int, str] = {}
            other_entities: List[Dict] = []
            for item in iter_variables_stream_with_encoding(json_path, enc):
                if item.get("category") == "File":
                    fid = item.get("id")
                    if isinstance(fid, int):
                        file_path = item.get("File") or item.get("qualifiedName") or ""
                        file_entities[fid] = normalize_path(file_path)
                else:
                    other_entities.append(item)
            return other_entities, file_entities
        except Exception as e:
            last_err = e

    raise RuntimeError(
        f"Invalid JSON format or encoding error: {json_path}. "
        f"已尝试 utf-8/gb18030/gb2312。最后错误: {type(last_err).__name__}: {last_err}"
    )


def build_target_file_name_index(file_map: Dict[int, str]) -> None:
    global _TARGET_FILE_NAME_INDEX
    _TARGET_FILE_NAME_INDEX = {}
    for fid, fpath in file_map.items():
        p = Path(fpath)
        fname = p.name
        parent = str(p.parent)
        _TARGET_FILE_NAME_INDEX.setdefault(fname, []).append((fid, fpath, parent))


def build_target_entity_index(target_entities: List[Dict]) -> None:
    global _TARGET_ENTITY_INDEX
    _TARGET_ENTITY_INDEX = {}

    path_to_file_id: Dict[str, int] = {}
    for fid, fpath, _parent in _TARGET_FILE_NAME_INDEX.get("__file_map__", []):
        if fpath:
            path_to_file_id.setdefault(normalize_path(fpath), fid)

    for ent in target_entities:
        file_id = ent.get("entityFile")
        if file_id is None:
            ent_file_path = normalize_path(ent.get("File") or "")
            file_id = path_to_file_id.get(ent_file_path)
        if file_id is None:
            continue

        cat = normalize_category(str(ent.get("category", "")))
        key = (cat, file_id)
        _TARGET_ENTITY_INDEX.setdefault(key, []).append(ent)


def inject_file_map_into_index(file_map: Dict[int, str]) -> None:
    _TARGET_FILE_NAME_INDEX["__file_map__"] = [(fid, fpath, str(Path(fpath).parent)) for fid, fpath in file_map.items()]


def resolve_entity_file_path(entity: Dict, file_map: Dict[int, str]) -> Optional[str]:
    file_id = entity.get("entityFile")
    if file_id is not None:
        try:
            file_id = int(file_id)
        except Exception:
            pass
        resolved = file_map.get(file_id)
        if resolved:
            return normalize_path(resolved)

    file_path = entity.get("File") or entity.get("qualifiedName") or entity.get("file")
    if isinstance(file_path, str) and file_path:
        return normalize_path(file_path)

    return None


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
    best_match = (None, None)

    candidates = _TARGET_FILE_NAME_INDEX.get(target_file, [])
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


def interval_overlap_len(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start) + 1)


def recover_anchor_entity(anchor_row: pd.Series, source_file_map: Dict[int, str]) -> Dict:
    anchor_file = normalize_path(str(anchor_row.get("matched_file", "")))
    anchor_start = safe_int(anchor_row.get("matched_start"))
    anchor_end = safe_int(anchor_row.get("matched_end"))
    anchor_type = normalize_category(str(anchor_row.get("实体类型", "")))
    anchor_name = str(anchor_row.get("实体名", ""))

    if not anchor_file or anchor_start is None or anchor_end is None:
        return {"match_fail_reason": "invalid_u0_anchor"}

    file_ids = [fid for fid, path in source_file_map.items() if normalize_path(path) == anchor_file]
    if not file_ids:
        return {"match_fail_reason": "u0_anchor_file_not_found"}

    best_ent = None
    best_score = None

    for fid in file_ids:
        key = (anchor_type, fid)
        candidates = _TARGET_ENTITY_INDEX.get(key, [])
        for ent in candidates:
            ent_name = str(ent.get("qualifiedName", ent.get("name", "")))
            ent_start, ent_end = extract_line_range(ent)
            if ent_start is None or ent_end is None:
                continue

            overlap = interval_overlap_len(anchor_start, anchor_end, ent_start, ent_end)
            start_gap = abs(anchor_start - ent_start)
            end_gap = abs(anchor_end - ent_end)
            name_bonus = 1 if is_name_similar(ent_name, anchor_name) else 0

            score = (-overlap, start_gap, end_gap, -name_bonus)
            if best_score is None or score < best_score:
                best_score = score
                best_ent = ent

    if best_ent is None:
        return {"match_fail_reason": "u0_anchor_entity_not_found"}

    result = dict(best_ent)
    result["match_fail_reason"] = None
    return result


def match_entity(source_row: pd.Series,
                 target_file_map: Dict[int, str],
                 source_repo: Path,
                 target_repo: Path) -> Dict:
    source_path = normalize_path(source_row["实体路径"])
    source_type = normalize_category(source_row["实体类型"])
    source_name = str(source_row["实体名"])
    source_start = safe_int(source_row["起始行"])

    if source_start is None:
        return {"match_fail_reason": "invalid_source_start"}

    target_file_id, target_file_path = get_most_similar_file(source_path)
    if not target_file_id:
        return {"match_fail_reason": "no_file_match"}

    key = (source_type, target_file_id)
    candidates_src = _TARGET_ENTITY_INDEX.get(key, [])

    candidates = [
        ent for ent in candidates_src
        if is_name_similar(str(ent.get("qualifiedName", ent.get("name", ""))), source_name)
    ]

    if len(candidates) == 1:
        result = dict(candidates[0])
        result["match_fail_reason"] = None
        return result

    elif len(candidates) > 1:
        try:
            source_file = safe_join_repo_path(source_repo, source_path)
            target_file = safe_join_repo_path(target_repo, target_file_path)

            source_file_start, source_file_end = get_file_line_range(source_file)
            target_file_start, target_file_end = get_file_line_range(target_file)

            source_rel_pos = get_relative_position_in_file(
                source_start, source_file_start, source_file_end
            )

            candidates.sort(
                key=lambda e: abs(
                    source_rel_pos - get_relative_position_in_file(
                        safe_int(e.get("startLine"), 1), target_file_start, target_file_end
                    )
                )
            )
            result = dict(candidates[0])
            result["match_fail_reason"] = None
            return result
        except Exception as e:
            print(f"[异常] 文件读取失败：{e}")
            return {"match_fail_reason": "exception"}
    else:
        return {"match_fail_reason": "no_candidate"}


def run_u0_to_u1_matching(match_intrusive_path: Path,
                          up_old_json: Path,
                          up_new_json: Path,
                          up_old_repo: Path,
                          up_new_repo: Path) -> Tuple[pd.DataFrame, pd.DataFrame]:
    df_intrusive = pd.read_excel(match_intrusive_path)

    u0_entities, u0_file_map = load_entities(up_old_json)
    u1_entities, u1_file_map = load_entities(up_new_json)

    build_target_file_name_index(u0_file_map)
    inject_file_map_into_index(u0_file_map)
    build_target_entity_index(u0_entities)

    recovered_rows = []
    for _, row in df_intrusive.iterrows():
        fail = row.get("match_fail_reason")
        if pd.notna(fail):
            continue

        anchor_ent = recover_anchor_entity(row, u0_file_map)
        if anchor_ent.get("match_fail_reason") is not None:
            continue

        recovered_rows.append({
            "orig_实体名": row["实体名"],
            "orig_实体类型": row["实体类型"],
            "orig_实体路径": row["实体路径"],
            "orig_起始行": row["起始行"],
            "orig_终止行": row["终止行"],
            "matched_file": row.get("matched_file"),
            "matched_start": row.get("matched_start"),
            "matched_end": row.get("matched_end"),

            "u0_id": anchor_ent.get("id"),
            "u0_name": str(anchor_ent.get("qualifiedName", row["实体名"])),
            "u0_type": normalize_category(str(anchor_ent.get("category", row["实体类型"]))),
            "u0_file": normalize_path(
                u0_file_map.get(anchor_ent.get("entityFile"), row.get("matched_file", ""))
            ).lstrip("/"),
            "u0_start": safe_int(anchor_ent.get("startLine"), safe_int(row.get("matched_start"))),
            "u0_end": safe_int(anchor_ent.get("endLine"), safe_int(row.get("matched_end"))),
        })

    if not recovered_rows:
        return pd.DataFrame(), pd.DataFrame()

    df_u0 = pd.DataFrame(recovered_rows)

    build_target_file_name_index(u1_file_map)
    inject_file_map_into_index(u1_file_map)
    build_target_entity_index(u1_entities)

    u1_rows = []
    for _, row in df_u0.iterrows():
        pseudo_row = pd.Series({
            "实体名": row["u0_name"],
            "实体类型": row["u0_type"],
            "实体路径": row["u0_file"],
            "起始行": row["u0_start"] if pd.notna(row["u0_start"]) else row.get("matched_start"),
            "终止行": row["u0_end"] if pd.notna(row["u0_end"]) else row.get("matched_end"),
        })

        matched = match_entity(pseudo_row, u1_file_map, up_old_repo, up_new_repo)

        u1_rows.append({
            "orig_实体名": row["orig_实体名"],
            "orig_实体类型": row["orig_实体类型"],
            "orig_实体路径": row["orig_实体路径"],
            "orig_起始行": row["orig_起始行"],
            "orig_终止行": row["orig_终止行"],

            "u0_id": row["u0_id"],
            "u0_name": row["u0_name"],
            "u0_type": row["u0_type"],
            "u0_file": row["u0_file"],
            "u0_start": row["u0_start"],
            "u0_end": row["u0_end"],
            "matched_file": row.get("matched_file"),
            "matched_start": row.get("matched_start"),
            "matched_end": row.get("matched_end"),

            "u1_id": matched.get("id"),
            "u1_file": resolve_entity_file_path(matched, u1_file_map),
            "u1_start": extract_line_range(matched)[0],
            "u1_end": extract_line_range(matched)[1],
            "u1_match_fail_reason": matched.get("match_fail_reason"),
        })

    df_u1 = pd.DataFrame(u1_rows)

    df_3way = df_intrusive.rename(columns={
        "matched_id": "u0_id_from_match",
        "matched_file": "u0_file_from_match",
        "matched_start": "u0_start_from_match",
        "matched_end": "u0_end_from_match",
        "match_fail_reason": "u0_match_fail_reason",
    }).merge(
        df_u1,
        left_on=["实体名", "实体类型", "实体路径", "起始行", "终止行"],
        right_on=["orig_实体名", "orig_实体类型", "orig_实体路径", "orig_起始行", "orig_终止行"],
        how="left"
    )

    drop_cols = [
        "orig_实体名", "orig_实体类型", "orig_实体路径", "orig_起始行", "orig_终止行"
    ]
    for c in drop_cols:
        if c in df_3way.columns:
            df_3way.drop(columns=c, inplace=True)

    return df_u1, df_3way


def main():
    parser = argparse.ArgumentParser(
        description="Java版 U0->U1 实体匹配脚本，输出 match_3way 给 mergegen/mergebert 使用。"
    )
    parser.add_argument("--match_intrusive", type=Path, required=True, help="现有工具输出的 match_intrusive.xlsx")
    parser.add_argument("--up_old_json", type=Path, required=True, help="上游旧版本 ENRE JSON")
    parser.add_argument("--up_new_json", type=Path, required=True, help="上游新版本 ENRE JSON")
    parser.add_argument("--up_old_repo", type=Path, required=True, help="上游旧版本仓库")
    parser.add_argument("--up_new_repo", type=Path, required=True, help="上游新版本仓库")
    parser.add_argument("--out_u1_match", type=Path, required=True, help="输出 U0->U1 匹配表")
    parser.add_argument("--out_3way", type=Path, required=True, help="输出 D0/U0/U1 三版本对齐表")
    args = parser.parse_args()

    df_u1, df_3way = run_u0_to_u1_matching(
        args.match_intrusive,
        args.up_old_json,
        args.up_new_json,
        args.up_old_repo,
        args.up_new_repo
    )

    args.out_u1_match.parent.mkdir(parents=True, exist_ok=True)
    args.out_3way.parent.mkdir(parents=True, exist_ok=True)

    df_u1.to_excel(args.out_u1_match, index=False)
    df_3way.to_excel(args.out_3way, index=False)

    print(f"[✓] U0->U1 匹配结果已输出: {args.out_u1_match}")
    print(f"[✓] 三版本对齐结果已输出: {args.out_3way}")


if __name__ == "__main__":
    main()
