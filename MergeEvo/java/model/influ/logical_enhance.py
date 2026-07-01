#!/usr/bin/env python3

import argparse
import io
import json
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import pandas as pd

try:
    import ijson
except ImportError:
    ijson = None

COCHANGE_FREQ_THRESHOLD = 3
DEFAULT_LOGIC_WEIGHT = 0.7
DEFAULT_HISTORY_WEIGHT = 0.3

LOGICAL_EDGE_TYPES_NORMALIZED = {
    "call",
    "calls",
    "set",
    "modify",
    "parameter use",
    "addr parameter use",
    "parameter use field reference",
    "flow to",
    "cast",
}


@dataclass(frozen=True)
class Ent:
    ent_id: int
    category: str
    file_path: str
    name: str
    start: int
    end: int


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if isinstance(path, str) else ""


def normalize_rel_category(cat: str) -> str:
    return str(cat).strip().lower()


def extract_line_range(v: Dict) -> Tuple[Optional[int], Optional[int]]:
    start = v.get("startLine")
    end = v.get("endLine")
    if start is None or end is None:
        loc = v.get("location") or {}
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


def iter_with_encoding(json_path: str, prefix: str, encoding: str, errors: str = "strict"):
    if ijson is None:
        raise RuntimeError("缺少依赖 ijson。请先执行: pip install ijson")

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding=encoding, errors=errors)
        for item in ijson.items(text, prefix):
            yield item


def choose_json_encoding(json_path: str) -> List[Tuple[str, str]]:
    return [
        ("utf-8", "strict"),
        ("gb18030", "strict"),
        ("gb2312", "strict"),
        ("gb2312", "ignore"),
    ]


def load_enre(enre_json_path: str) -> Tuple[List[Ent], List[dict]]:
    candidates = choose_json_encoding(enre_json_path)
    last_err: Optional[Exception] = None

    for encoding, errors in candidates:
        try:
            file_id_to_path: Dict[int, str] = {}

            for v in iter_with_encoding(enre_json_path, "variables.item", encoding, errors=errors):
                if v.get("category") == "File" and isinstance(v.get("id"), int):
                    fp = normalize_path(v.get("File") or v.get("qualifiedName") or "")
                    if fp:
                        file_id_to_path[int(v["id"])] = fp

            ents: List[Ent] = []

            for v in iter_with_encoding(enre_json_path, "variables.item", encoding, errors=errors):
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

                name = str(v.get("qualifiedName") or v.get("name") or "")

                ents.append(
                    Ent(
                        ent_id=int(ent_id),
                        category=str(cat),
                        file_path=file_path,
                        name=name,
                        start=int(start),
                        end=int(end),
                    )
                )

            relations: List[dict] = []
            for r in iter_with_encoding(enre_json_path, "relations.item", encoding, errors=errors):
                if isinstance(r, dict):
                    relations.append(r)

            if errors == "ignore":
                print("[Warn] ENRE 解析使用 gb2312 + ignore 非法字节模式。")
            print(f"      ENRE encoding: {encoding} ({errors})")
            return ents, relations
        except Exception as e:
            last_err = e
            print(f"[Warn] JSON 编码 {encoding} ({errors}) 解析失败，尝试回退。原因: {type(e).__name__}: {e}")

    raise RuntimeError(
        f"无法解析 JSON: {enre_json_path}。已尝试 utf-8, gb18030, gb2312。"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def build_entity_lookup(ents: List[Ent]) -> Dict[Tuple[str, str, str], List[Ent]]:
    mp: Dict[Tuple[str, str, str], List[Ent]] = defaultdict(list)
    for e in ents:
        mp[(e.file_path, e.category, e.name)].append(e)
    for k in mp:
        mp[k].sort(key=lambda x: (x.start, x.end, x.ent_id))
    return mp


def pick_best_entity(cands: List[Ent], seed_start: int, seed_end: int) -> Optional[Ent]:
    best = None
    best_score = None
    for e in cands:
        overlap = max(0, min(seed_end, e.end) - max(seed_start, e.start) + 1)
        dist = 0
        if overlap == 0:
            if seed_end < e.start:
                dist = e.start - seed_end
            elif e.end < seed_start:
                dist = seed_start - e.end
        score = (overlap, -dist)
        if best_score is None or score > best_score:
            best_score = score
            best = e
    return best


def build_logical_adj(relations: List[dict]) -> Dict[int, List[int]]:
    adj: Dict[int, List[int]] = defaultdict(list)
    for r in relations:
        cat = normalize_rel_category(r.get("category"))
        if cat not in LOGICAL_EDGE_TYPES_NORMALIZED:
            continue
        fr = r.get("from")
        to = r.get("to")
        if fr is None or to is None:
            continue
        adj[int(fr)].append(int(to))
    return adj


def parse_freq_map(freq_str: str) -> Dict[int, int]:
    if not freq_str:
        return {}
    try:
        obj = json.loads(freq_str)
        out: Dict[int, int] = {}
        if isinstance(obj, dict):
            for k, v in obj.items():
                out[int(k)] = int(v)
        return out
    except Exception:
        return {}


def hot_strength_sum(freq_map: Dict[int, int], threshold: int) -> int:
    if not freq_map:
        return 0
    return int(sum(cnt for cnt in freq_map.values() if cnt > threshold))


def safe_int(x, default=0) -> int:
    try:
        s = str(x).strip()
        if s == "":
            return default
        return int(float(s))
    except Exception:
        return default


def normalize_weights(wL: float, wH: float) -> Tuple[float, float]:
    wL = float(wL)
    wH = float(wH)
    s = wL + wH
    if s <= 0:
        return 0.7, 0.3
    return wL / s, wH / s


def main():
    ap = argparse.ArgumentParser(
        description="Compute logical influence scope and weighted enhanced impact score (logical + hot-cochange strength)."
    )
    ap.add_argument("cochange_xlsx", help="Input cochange.xlsx (output of evolution.py)")
    ap.add_argument("enre_json", help="Java ENRE JSON containing variables & relations")
    ap.add_argument("output_xlsx", help="Output xlsx path, e.g., influence.xlsx")
    ap.add_argument("--threshold", type=int, default=COCHANGE_FREQ_THRESHOLD,
                    help="Hot cochange threshold: include ids with freq > threshold (default: 3)")
    ap.add_argument("--logic_weight", type=float, default=DEFAULT_LOGIC_WEIGHT,
                    help="Weight for logical scope (default: 0.7)")
    ap.add_argument("--history_weight", type=float, default=DEFAULT_HISTORY_WEIGHT,
                    help="Weight for hot-cochange strength (default: 0.3)")
    args = ap.parse_args()

    W_L, W_H = normalize_weights(args.logic_weight, args.history_weight)

    print(f"[1/3] Loading ENRE: {args.enre_json}")
    ents, relations = load_enre(args.enre_json)
    lookup = build_entity_lookup(ents)
    adj = build_logical_adj(relations)
    logical_edges_cnt = sum(len(v) for v in adj.values())
    print(f"      Entities: {len(ents)}; logical edges: {logical_edges_cnt}")

    print(f"[2/3] Loading cochange: {args.cochange_xlsx}")
    df = pd.read_excel(args.cochange_xlsx, dtype=str).fillna("")

    required = ["实体名", "实体类型", "实体路径", "起始行", "终止行"]
    for c in required:
        if c not in df.columns:
            raise ValueError(f"Missing required column in cochange.xlsx: {c}")

    print(
        f"[3/3] Computing logical scopes & enhanced impact score "
        f"(threshold={args.threshold}, weights={W_L:.3f}:{W_H:.3f}) ..."
    )

    logical_ids_col: List[str] = []
    logical_cnt_col: List[int] = []
    history_strength_col: List[int] = []

    n = len(df)
    for i, row in df.iterrows():
        name = str(row["实体名"]).strip()
        cat = str(row["实体类型"]).strip()
        file_path = normalize_path(str(row["实体路径"]).strip())

        s = safe_int(row.get("起始行", ""), 0)
        e = safe_int(row.get("终止行", ""), 0)

        seed_id = None
        cands = lookup.get((file_path, cat, name), [])
        if cands:
            best = pick_best_entity(cands, s, e)
            seed_id = best.ent_id if best else None

        logical_ids: List[int] = []
        if seed_id is not None:
            logical_ids = sorted(set(adj.get(seed_id, [])))

        logical_ids_col.append(",".join(map(str, logical_ids)))
        logical_cnt_col.append(len(logical_ids))

        freq_map = parse_freq_map(str(row.get("history_cochange_freq", "")).strip())
        H = hot_strength_sum(freq_map, args.threshold)
        history_strength_col.append(H)

        if (i + 1) % 200 == 0 or (i + 1) == n:
            print(f"      progress: {i + 1}/{n}")

    L_list = logical_cnt_col
    H_list = history_strength_col

    L_max = max(L_list) if L_list else 0
    H_max = max(H_list) if H_list else 0

    denom_L = math.log1p(L_max) if L_max > 0 else 0.0
    denom_H = math.log1p(H_max) if H_max > 0 else 0.0

    enhanced_score_col: List[float] = []
    for L, H in zip(L_list, H_list):
        L_norm = (math.log1p(L) / denom_L) if denom_L > 0 else 0.0
        H_norm = (math.log1p(H) / denom_H) if denom_H > 0 else 0.0
        score = W_L * L_norm + W_H * H_norm
        enhanced_score_col.append(round(score, 6))

    df["logical_change_entity_ids"] = logical_ids_col
    df["logical_change_entity_count"] = logical_cnt_col
    df["enhanced_change_impact_score"] = enhanced_score_col

    out = Path(args.output_xlsx)
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_excel(str(out), index=False)

    print(f"Done. Output written to: {out}")
    print(
        f"score norm stats: L_max={L_max}, H_max={H_max}, "
        f"threshold={args.threshold}, weights={W_L:.3f}:{W_H:.3f}"
    )


if __name__ == "__main__":
    main()
