#!/usr/bin/env python3

import argparse
import io
import json
import re
import subprocess
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

try:
    import ijson
except ImportError:
    ijson = None


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if isinstance(path, str) else ""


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
    except (TypeError, ValueError):
        return None, None
    return start, end


def iter_variables_with_encoding(json_path: str, encoding: str, errors: str = "strict"):
    if ijson is None:
        raise RuntimeError("缺少依赖 ijson。请先执行: pip install ijson")

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding=encoding, errors=errors)
        for item in ijson.items(text, "variables.item"):
            yield item


def choose_json_encoding(json_path: str) -> List[Tuple[str, str]]:
    return [
        ("utf-8", "strict"),
        ("gb18030", "strict"),
        ("gb2312", "strict"),
        ("gb2312", "ignore"),
    ]


def _run_git(repo_path: str, args: List[str]) -> Tuple[int, str, str]:
    p = subprocess.run(
        ["git"] + args,
        cwd=repo_path,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return p.returncode, p.stdout, p.stderr


def git_log_L(repo_path: str, func_name: str, file_path: str, max_n: int) -> List[str]:
    rc, out, _ = _run_git(repo_path, ["log", "-L", f":{func_name}:{file_path}", "--pretty=format:%H"])
    if rc != 0 or not out.strip():
        return []
    return [c.strip() for c in out.splitlines() if c.strip()][:max_n]


def git_log_S(repo_path: str, symbol: str, file_path: str, max_n: int) -> List[str]:
    rc, out, _ = _run_git(repo_path, ["log", "-S", symbol, "--pretty=format:%H", "--", file_path])
    if rc != 0 or not out.strip():
        return []
    return [c.strip() for c in out.splitlines() if c.strip()][:max_n]


def git_diff_u0(repo_path: str, commit: str) -> str:
    rc, out, _ = _run_git(repo_path, ["diff", f"{commit}^", commit, "-U0"])
    return out if rc == 0 else ""


_DIFF_FILE_RE = re.compile(r"^diff --git a/(.+?) b/(.+?)$")
_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


def parse_diff_ranges(diff_text: str) -> Dict[str, List[Tuple[int, int, int, int]]]:
    file_ranges: Dict[str, List[Tuple[int, int, int, int]]] = defaultdict(list)
    cur_file = None

    for line in diff_text.splitlines():
        m = _DIFF_FILE_RE.match(line)
        if m:
            cur_file = normalize_path(m.group(2))
            continue

        if cur_file is None:
            continue

        h = _HUNK_RE.match(line)
        if h:
            old_start = int(h.group(1))
            old_cnt = int(h.group(2) or "1")
            new_start = int(h.group(3))
            new_cnt = int(h.group(4) or "1")
            file_ranges[cur_file].append((old_start, old_cnt, new_start, new_cnt))

    return file_ranges


def expand_line_ranges(starts_cnts: List[Tuple[int, int]], hard_cap: int = 10000) -> List[int]:
    lines = set()
    for start, cnt in starts_cnts:
        if cnt <= 0:
            continue
        end = start + cnt - 1
        for ln in range(start, end + 1):
            lines.add(ln)
            if len(lines) >= hard_cap:
                break
        if len(lines) >= hard_cap:
            break
    return sorted(lines)


@dataclass(frozen=True)
class Interval:
    start: int
    end: int
    ent_id: int


def build_enre_index(enre_json_path: str) -> Dict[str, Dict[str, List[Interval]]]:
    candidates = choose_json_encoding(enre_json_path)
    last_err: Optional[Exception] = None

    for encoding, errors in candidates:
        try:
            file_id_to_path: Dict[int, str] = {}

            for v in iter_variables_with_encoding(enre_json_path, encoding, errors=errors):
                if v.get("category") == "File" and isinstance(v.get("id"), int):
                    file_path = normalize_path(v.get("File") or v.get("qualifiedName") or "")
                    if file_path:
                        file_id_to_path[int(v["id"])] = file_path

            entities_by_file_and_type: Dict[str, Dict[str, List[Interval]]] = defaultdict(lambda: defaultdict(list))

            for v in iter_variables_with_encoding(enre_json_path, encoding, errors=errors):
                cat = v.get("category")
                if not cat or cat == "File":
                    continue

                ent_id = v.get("id")
                if ent_id is None:
                    continue

                start, end = extract_line_range(v)
                if start is None or end is None:
                    continue

                file_path = ""
                file_id = v.get("entityFile")
                if isinstance(file_id, int):
                    file_path = file_id_to_path.get(file_id, "")
                if not file_path:
                    file_path = normalize_path(v.get("File") or "")

                if not file_path:
                    continue

                entities_by_file_and_type[file_path][str(cat)].append(Interval(start, end, int(ent_id)))

            for f in entities_by_file_and_type:
                for cat in entities_by_file_and_type[f]:
                    entities_by_file_and_type[f][cat].sort(key=lambda it: (it.start, it.end, it.ent_id))

            if errors == "ignore":
                print("[Warn] ENRE 解析使用 gb2312 + ignore 非法字节模式。")
            print(f"      ENRE encoding: {encoding} ({errors}), indexed files: {len(entities_by_file_and_type)}")
            return entities_by_file_and_type
        except Exception as e:
            last_err = e
            print(f"[Warn] JSON 编码 {encoding} ({errors}) 解析失败，尝试回退。原因: {type(e).__name__}: {e}")

    raise RuntimeError(
        f"无法解析 JSON: {enre_json_path}。已尝试 utf-8, gb18030, gb2312。"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def resolve_diff_file_to_enre_file(diff_file: str, enre_index: Dict[str, Dict[str, List[Interval]]]) -> Optional[str]:
    diff_file = normalize_path(diff_file)
    if diff_file in enre_index:
        return diff_file

    diff_parts = diff_file.split("/")
    best = None
    best_len = -1
    for key in enre_index.keys():
        kp = key.split("/")
        m = min(len(diff_parts), len(kp))
        matched = 0
        while matched < m and diff_parts[-(matched + 1)] == kp[-(matched + 1)]:
            matched += 1
        if matched >= 2 and matched > best_len:
            best = key
            best_len = matched
    return best


def map_lines_to_entity_ids_same_type(intervals: List[Interval], lines_sorted: List[int]) -> List[int]:
    if not intervals or not lines_sorted:
        return []

    ids = []
    li = 0
    n_lines = len(lines_sorted)

    for it in intervals:
        while li < n_lines and lines_sorted[li] < it.start:
            li += 1
        if li >= n_lines:
            break
        if lines_sorted[li] <= it.end:
            ids.append(it.ent_id)

    return ids


L_TRACK_TYPES = {
    "Function",
    "Function Template",
    "Method",
    "Constructor",
}


def extract_track_symbol(seed_name: str) -> str:
    s = str(seed_name).strip()
    if not s:
        return s

    for sep in ["::", "#"]:
        if sep in s:
            return s.split(sep)[-1]

    if "." in s:
        return s.split(".")[-1]

    return s


def compute_history_cochange_for_seed(
    repo_path: str,
    seed_name: str,
    seed_type: str,
    seed_file: str,
    enre_index: Dict[str, Dict[str, List[Interval]]],
    max_commits: int,
    topk: int,
) -> Tuple[int, List[int], Dict[int, int], str]:
    symbol_for_track = extract_track_symbol(seed_name)

    commits: List[str]
    if seed_type in L_TRACK_TYPES:
        commits = git_log_L(repo_path, symbol_for_track, seed_file, max_commits)
        if not commits:
            commits = git_log_S(repo_path, symbol_for_track, seed_file, max_commits)
    else:
        commits = git_log_S(repo_path, symbol_for_track, seed_file, max_commits)

    commits = commits[:max_commits]
    history_commit_count = len(commits)

    freq = Counter()

    for c in commits:
        diff_text = git_diff_u0(repo_path, c)
        if not diff_text:
            continue

        file_ranges = parse_diff_ranges(diff_text)
        for file_path, hunks in file_ranges.items():
            resolved_file = resolve_diff_file_to_enre_file(file_path, enre_index)
            if not resolved_file:
                continue

            intervals = enre_index.get(resolved_file, {}).get(seed_type, [])
            if not intervals:
                continue

            old_ranges = []
            new_ranges = []
            for old_start, old_cnt, new_start, new_cnt in hunks:
                old_ranges.append((old_start, old_cnt))
                new_ranges.append((new_start, new_cnt))

            changed_lines = expand_line_ranges(old_ranges)
            changed_lines_new = expand_line_ranges(new_ranges)
            changed_lines = sorted(set(changed_lines).union(changed_lines_new))

            if not changed_lines:
                continue

            impacted_ids = map_lines_to_entity_ids_same_type(intervals, changed_lines)
            for eid in impacted_ids:
                freq[eid] += 1

    cochange_ids = sorted(freq.keys())
    freq_map = dict(freq)
    top_items = freq.most_common(topk)
    topk_str = ",".join([f"{eid}:{cnt}" for eid, cnt in top_items]) if top_items else ""

    return history_commit_count, cochange_ids, freq_map, topk_str


def main():
    parser = argparse.ArgumentParser(
        description="Compute history co-change impacted entity IDs (same-type only) for seeds in match_intrusive.xlsx"
    )
    parser.add_argument("match_intrusive_xlsx", help="Path to match_intrusive.xlsx (input seeds)")
    parser.add_argument("enre_json", help="Path to Java ENRE JSON")
    parser.add_argument("repo_path", help="Path to git repository root (downstream project)")
    parser.add_argument("output_xlsx", help="Path to output cochange.xlsx")

    parser.add_argument("--max_commits", type=int, default=100, help="Max commits to trace per seed (default: 100)")
    parser.add_argument("--topk", type=int, default=10, help="Top-K cochanged entities to output (default: 10)")

    args = parser.parse_args()

    match_path = args.match_intrusive_xlsx
    enre_json_path = args.enre_json
    repo_path = args.repo_path
    out_path = args.output_xlsx
    max_commits = max(1, args.max_commits)
    topk = max(1, args.topk)

    print(f"[1/3] Loading ENRE index from: {enre_json_path}")
    enre_index = build_enre_index(enre_json_path)

    print(f"[2/3] Loading seeds from: {match_path}")
    df = pd.read_excel(match_path, dtype=str).fillna("")

    required_cols = ["实体名", "实体类型", "实体路径", "起始行", "终止行"]
    for c in required_cols:
        if c not in df.columns:
            raise ValueError(f"Missing required column: {c}")

    before_n = len(df)

    match_cols = ["match_fail_reason", "matched_id", "matched_file", "matched_start", "matched_end"]
    has_any_match_col = any(c in df.columns for c in match_cols)

    if has_any_match_col:
        for c in match_cols:
            if c not in df.columns:
                df[c] = ""

        df["match_fail_reason"] = df["match_fail_reason"].fillna("").astype(str).str.strip()

        def _nonempty(series):
            return series.fillna("").astype(str).str.strip().ne("")

        ok = (
            (df["match_fail_reason"] == "")
            & _nonempty(df["matched_id"])
            & _nonempty(df["matched_file"])
            & _nonempty(df["matched_start"])
            & _nonempty(df["matched_end"])
        )

        df = df[ok].copy()

    after_n = len(df)
    if has_any_match_col:
        print(f"      match filter: {before_n} -> {after_n} (removed {before_n - after_n} match-failed rows)")

    print(f"[3/3] Computing history co-change (max_commits={max_commits}, topk={topk}) ...")
    out_rows = []
    total = len(df)

    for i, (_, row) in enumerate(df.iterrows(), start=1):
        seed_name = str(row["实体名"]).strip()
        seed_type = str(row["实体类型"]).strip()
        seed_file = normalize_path(str(row["实体路径"]).strip())
        seed_start = str(row["起始行"]).strip()
        seed_end = str(row["终止行"]).strip()

        if not seed_name or not seed_type or not seed_file:
            out_rows.append(
                {
                    "实体名": seed_name,
                    "实体类型": seed_type,
                    "实体路径": seed_file,
                    "起始行": seed_start,
                    "终止行": seed_end,
                    "history_commit_count": 0,
                    "history_cochange_entity_ids": "",
                    "history_cochange_freq": "{}",
                    "topK_cochange_entities": "",
                }
            )
            continue

        history_commit_count, cochange_ids, freq_map, topk_str = compute_history_cochange_for_seed(
            repo_path=repo_path,
            seed_name=seed_name,
            seed_type=seed_type,
            seed_file=seed_file,
            enre_index=enre_index,
            max_commits=max_commits,
            topk=topk,
        )

        out_rows.append(
            {
                "实体名": seed_name,
                "实体类型": seed_type,
                "实体路径": seed_file,
                "起始行": seed_start,
                "终止行": seed_end,
                "history_commit_count": history_commit_count,
                "history_cochange_entity_ids": ",".join(map(str, cochange_ids)),
                "history_cochange_freq": json.dumps(freq_map, ensure_ascii=False),
                "topK_cochange_entities": topk_str,
            }
        )

        if i % 20 == 0 or i == total:
            print(f"      progress: {i}/{total}")

    out_df = pd.DataFrame(out_rows)
    out_path = str(Path(out_path))
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    out_df.to_excel(out_path, index=False)
    print(f"Done. Output written to: {out_path}")


if __name__ == "__main__":
    main()
