#!/usr/bin/env python3

import argparse
from pathlib import Path
import pandas as pd
import sys
import requests
import os
import json
import io
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from typing import Any, Dict, List, Tuple, Optional

try:
    import ijson
except ImportError:
    ijson = None

LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "dashscope").lower()

if LLM_PROVIDER == "siliconflow":
    API_KEY = os.environ.get("SILICONFLOW_API_KEY")
    DEFAULT_MODEL = os.environ.get("GIT_DIFF_JAVA_MODEL", "Pro/zai-org/GLM-5.1")
    API_URL = "https://api.siliconflow.cn/v1/chat/completions"
else:
    API_KEY = os.environ.get("DASHSCOPE_API_KEY") or os.environ.get("DEEPSEEK_API_KEY")
    DEFAULT_MODEL = os.environ.get("GIT_DIFF_JAVA_MODEL", "deepseek-v4-flash")
    API_URL = "https://dashscope.aliyuncs.com/compatible-mode/v1/chat/completions"

DASHSCOPE_KEY = API_KEY


def empty_llm_metrics(prefix: str = "") -> Dict[str, Any]:
    return {
        f"{prefix}prompt_tokens": None,
        f"{prefix}completion_tokens": None,
        f"{prefix}total_tokens": None,
        f"{prefix}api_time_seconds": None,
    }


def build_llm_metrics(data: Dict[str, Any], elapsed: float, prefix: str = "") -> Dict[str, Any]:
    usage = data.get("usage") or {}
    return {
        f"{prefix}prompt_tokens": usage.get("prompt_tokens"),
        f"{prefix}completion_tokens": usage.get("completion_tokens"),
        f"{prefix}total_tokens": usage.get("total_tokens"),
        f"{prefix}api_time_seconds": round(elapsed, 4),
    }


def merge_llm_totals(*metrics_dicts: Dict[str, Any]) -> Dict[str, Any]:
    totals = {
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "api_time_seconds": 0.0,
    }
    seen = {key: False for key in totals}
    for metrics in metrics_dicts:
        for key in totals:
            value = metrics.get(key)
            if value is not None:
                totals[key] += value
                seen[key] = True
    return {
        key: (round(value, 4) if key == "api_time_seconds" else value) if seen[key] else None
        for key, value in totals.items()
    }


def call_llm_with_metrics(prompt: str) -> Tuple[str, Dict[str, Any]]:
    if not API_KEY:
        provider_hint = (
            "SILICONFLOW_API_KEY" if LLM_PROVIDER == "siliconflow"
            else "DASHSCOPE_API_KEY（或 DEEPSEEK_API_KEY）"
        )
        raise RuntimeError(f"环境变量 {provider_hint} 未设置（当前 LLM_PROVIDER={LLM_PROVIDER}）")

    headers = {
        "Content-Type": "application/json",
        "Authorization": f"Bearer {API_KEY}",
    }

    payload = {
        "model": DEFAULT_MODEL,
        "messages": [
            {"role": "user", "content": prompt}
        ],
        "temperature": 0.2,
        "max_tokens": 7000,
        "enable_thinking": False,
    }

    start_time = time.perf_counter()
    resp = requests.post(
        API_URL,
        headers=headers,
        data=json.dumps(payload),
        timeout=180
    )
    elapsed = time.perf_counter() - start_time
    resp.raise_for_status()

    data = resp.json()
    try:
        content = data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"模型返回格式异常: {e}, 原始响应: {data}")
    return content, build_llm_metrics(data, elapsed)


def call_llm(prompt: str) -> str:
    return call_llm_with_metrics(prompt)[0]


def safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|]', '_', str(name))
    name = name.strip()
    if not name:
        name = "_entity_"
    return name


def read_table(path: Path) -> pd.DataFrame:
    suf = path.suffix.lower()
    if suf in (".xlsx", ".xls"):
        return pd.read_excel(path)
    if suf == ".csv":
        return pd.read_csv(path)
    raise ValueError(f"不支持的文件类型: {suf}")


def unify_match_cols(df: pd.DataFrame) -> pd.DataFrame:
    mapping = {
        "实体名": "实体名",
        "实体类型": "实体类型",
        "实体路径": "实体路径",
        "起始行": "起始行",
        "终止行": "终止行",
        "matched_id": "matched_id",
        "matched_file": "matched_file",
        "matched_start": "matched_start",
        "matched_end": "matched_end",
        "match_fail_reason": "match_fail_reason",
    }
    return df.rename(columns=mapping)


def unify_types_cols(df: pd.DataFrame) -> pd.DataFrame:
    mapping = {
        "entity_name": "实体名",
        "entity_type": "实体类型",
        "file": "实体路径",
        "start": "起始行",
        "end": "终止行",
        "belong": "belong",
        "intrusive_types": "intrusive_types",
        "audit_rules": "audit_rules",
    }
    return df.rename(columns=mapping)


def unify_influence_cols(df: pd.DataFrame) -> pd.DataFrame:
    mapping = {
        "实体名": "实体名",
        "实体类型": "实体类型",
        "实体路径": "实体路径",
        "起始行": "起始行",
        "终止行": "终止行",
        "enhanced_change_impact_score": "enhanced_change_impact_score",
    }
    return df.rename(columns=mapping)


def read_lines(path: Path, start: int, end: int, pad: int = 3) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines(True)
        s = max(1, int(start) - pad)
        e = min(len(lines), int(end) + pad)
        return "".join(lines[s - 1:e])
    except Exception as e:
        return f"<读取失败: {path} — {e}>"


def safe_float(x, default=0.0) -> float:
    try:
        s = str(x).strip()
        if s == "":
            return default
        return float(s)
    except Exception:
        return default


def safe_int(x, default=0) -> int:
    try:
        s = str(x).strip()
        if s == "":
            return default
        return int(float(s))
    except Exception:
        return default


def normalize_path(path: str) -> str:
    return str(path).replace("\\", "/")


def normalize_category(category: str) -> str:
    return str(category).split('(')[0].strip()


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


RESOLUTION_CANDIDATE_CHAR_LIMIT = 18000


def tokenize_code(code: str) -> List[str]:
    return re.findall(r"\w+|[^\w\s]", code or "", flags=re.UNICODE)


def detokenize_code(tokens: List[str]) -> str:
    out: List[str] = []
    no_space_before = set(",.;:)]}")
    no_space_after = set("([{.@")

    for tok in tokens:
        if not out:
            out.append(tok)
            continue
        prev = out[-1]
        if tok in no_space_before or prev in no_space_after:
            out.append(tok)
        elif re.match(r"^[A-Za-z0-9_$]+$", tok) and re.match(r"^[A-Za-z0-9_$]+$", prev):
            out.append(" " + tok)
        else:
            out.append(" " + tok)

    return "".join(out).strip()


def remove_tokens_present_in_base(tokens: List[str], base_tokens: List[str]) -> List[str]:
    cnt = Counter(base_tokens)
    out: List[str] = []
    for tok in tokens:
        if cnt[tok] > 0:
            cnt[tok] -= 1
        else:
            out.append(tok)
    return out


def build_primitive_candidates(code_O: str, code_A: str, code_B: str) -> Dict[str, str]:
    o_tokens = tokenize_code(code_O)
    a_tokens = tokenize_code(code_A)
    b_tokens = tokenize_code(code_B)
    a_prime = remove_tokens_present_in_base(a_tokens, o_tokens)
    b_prime = remove_tokens_present_in_base(b_tokens, o_tokens)

    return {
        "A_DOWNSTREAM_D0": (code_A or "").strip(),
        "B_UPSTREAM_U1": (code_B or "").strip(),
        "O_BASE_U0": (code_O or "").strip(),
        "A_THEN_B": f"{(code_A or '').strip()}\n{(code_B or '').strip()}".strip(),
        "B_THEN_A": f"{(code_B or '').strip()}\n{(code_A or '').strip()}".strip(),
        "A_MINUS_O": detokenize_code(a_prime),
        "B_MINUS_O": detokenize_code(b_prime),
        "A_MINUS_O_THEN_B_MINUS_O": detokenize_code(a_prime + b_prime),
        "B_MINUS_O_THEN_A_MINUS_O": detokenize_code(b_prime + a_prime),
    }


def build_candidate_prompt_section(candidates: Dict[str, str]) -> str:
    compact = {k: v for k, v in candidates.items() if str(v).strip()}
    candidate_json = json.dumps(compact, ensure_ascii=False, indent=2)
    if len(candidate_json) <= RESOLUTION_CANDIDATE_CHAR_LIMIT:
        return f"""
MergeBERT-style primitive candidates (three-way delta reference only, NOT the final Java code):
{candidate_json}

Candidate usage constraints:
- A_DOWNSTREAM_D0, B_UPSTREAM_U1, and O_BASE_U0 are raw Java snippets that can be used to identify entity boundaries and semantic origin.
- A_MINUS_O, B_MINUS_O, A_MINUS_O_THEN_B_MINUS_O, and B_MINUS_O_THEN_A_MINUS_O are token-delta hints, NOT valid Java entities; they must never be copied directly as the final output.
- A_THEN_B and B_THEN_A are simple concatenation references, which are usually not a single valid Java entity, and must not be output as-is.
- The final output must be reorganized into a single valid, complete Java entity snippet with accurate boundaries.
"""

    labels = "\n".join(f"- {label}" for label in compact.keys())
    return f"""
MergeBERT-style primitive candidates have been constructed, but the entity is large, so only candidate labels are provided to control context length (for understanding the delta only; do not output the candidate labels or token sequences directly):
{labels}
Merge the three versions according to the meaning of these candidates, focusing on the downstream delta of A-D0 relative to O-U0, and the upstream delta of B-U1 relative to O-U0. The final output must be an entity-level merge result derived from the raw A/O/B Java snippets, not the token delta.
"""


def syntax_balance_score(code: str) -> float:
    score = 1.0
    for lch, rch in [("(", ")"), ("[", "]"), ("{", "}")]:
        if (code or "").count(lch) != (code or "").count(rch):
            score -= 0.2
    if (code or "").count('"') % 2 != 0:
        score -= 0.15
    if (code or "").count("'") % 2 != 0:
        score -= 0.15
    return max(score, 0.0)


def heuristic_pick_candidate(code_O: str,
                             code_A: str,
                             code_B: str,
                             candidates: Dict[str, str],
                             sync_strategy: str = "") -> str:
    o_tokens = tokenize_code(code_O)
    a_tokens = tokenize_code(code_A)
    b_tokens = tokenize_code(code_B)
    a_prime = remove_tokens_present_in_base(a_tokens, o_tokens)
    b_prime = remove_tokens_present_in_base(b_tokens, o_tokens)

    def overlap_score(x: List[str], y: List[str]) -> float:
        if not x and not y:
            return 1.0
        if not x or not y:
            return 0.0
        cx = Counter(x)
        cy = Counter(y)
        inter = sum((cx & cy).values())
        union = sum((cx | cy).values())
        return inter / union if union else 0.0

    strategy = str(sync_strategy or "")
    overlap_ab = overlap_score(a_prime, b_prime)
    len_a = len(a_prime)
    len_b = len(b_prime)
    scored: List[Tuple[float, str]] = []

    for label, code in candidates.items():
        if not str(code).strip():
            scored.append((-1.0, label))
            continue

        score = 0.5 * syntax_balance_score(code)
        if label == "B_UPSTREAM_U1":
            score += 0.35
        elif label == "A_DOWNSTREAM_D0":
            score += 0.12
        elif label == "O_BASE_U0":
            score -= 0.20

        if "combine" in strategy.lower():
            if label in {"B_THEN_A", "A_THEN_B", "B_MINUS_O_THEN_A_MINUS_O", "A_MINUS_O_THEN_B_MINUS_O"}:
                score += 0.25
        elif "downstream" in strategy.lower():
            if label in {"A_DOWNSTREAM_D0", "A_MINUS_O", "B_THEN_A", "B_MINUS_O_THEN_A_MINUS_O"}:
                score += 0.18
            if label == "B_UPSTREAM_U1" and len_b > 0:
                score += 0.12
        elif "upstream" in strategy.lower():
            if label in {"B_UPSTREAM_U1", "B_MINUS_O"}:
                score += 0.25

        if len_a > 0 and len_b > 0 and overlap_ab < 0.7:
            if label in {"B_THEN_A", "A_THEN_B", "B_MINUS_O_THEN_A_MINUS_O", "A_MINUS_O_THEN_B_MINUS_O"}:
                score += 0.22
        if len_a > 0 and len_b > 0 and overlap_ab > 0.75:
            if len_b >= len_a and label in {"B_UPSTREAM_U1", "B_MINUS_O"}:
                score += 0.18
            elif label in {"A_DOWNSTREAM_D0", "A_MINUS_O"}:
                score += 0.10

        scored.append((score, label))

    scored.sort(reverse=True)
    return scored[0][1] if scored else "B_UPSTREAM_U1"


_TARGET_FILE_NAME_INDEX: Dict[str, List[Tuple[int, str, str]]] = {}
_TARGET_ENTITY_INDEX: Dict[Tuple[str, int], List[Dict]] = {}
_FILE_LINE_RANGE_CACHE: Dict[str, Tuple[int, int]] = {}


def load_json_with_fallback(json_path: Path) -> Dict:
    last_err: Optional[Exception] = None
    for enc in ["utf-8", "gb18030", "gb2312"]:
        try:
            with open(json_path, "r", encoding=enc) as f:
                data = json.load(f)
            print(f"[Info] JSON 编码识别成功: {json_path.name} -> {enc}")
            return data
        except Exception as e:
            last_err = e
    raise RuntimeError(
        f"读取 JSON 失败: {json_path}。已尝试编码 utf-8/gb18030/gb2312；"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def _repair_enre_json_line(line: str) -> str:
    body = line.rstrip("\r\n")
    line_ending = line[len(body):]
    trimmed = body.rstrip()
    if ":" not in trimmed or not (trimmed.endswith('"') or trimmed.endswith('",')):
        return line

    quote_index = len(trimmed) - (2 if trimmed.endswith('",') else 1)
    slash_count = 0
    cursor = quote_index - 1
    while cursor >= 0 and trimmed[cursor] == "\\":
        slash_count += 1
        cursor -= 1

    if slash_count % 2 == 1:
        trimmed = trimmed[:quote_index] + "\\" + trimmed[quote_index:]
        return trimmed + body[len(body.rstrip()):] + line_ending
    return line


class _TolerantEnreJsonReader:
    def __init__(self, text_stream: io.TextIOBase):
        self._stream = text_stream
        self._buffer = ""

    def read(self, size: int = -1) -> str:
        if size == 0:
            return ""
        if size < 0:
            chunks = [self._buffer]
            self._buffer = ""
            chunks.extend(_repair_enre_json_line(line) for line in self._stream)
            return "".join(chunks)

        while len(self._buffer) < size:
            line = self._stream.readline()
            if not line:
                break
            self._buffer += _repair_enre_json_line(line)

        result = self._buffer[:size]
        self._buffer = self._buffer[size:]
        return result


def load_entities_streaming(json_path: Path) -> Tuple[List[Dict], Dict[int, str]]:
    if ijson is None:
        raise RuntimeError("ijson is not installed")

    file_entities: Dict[int, str] = {}
    other_entities: List[Dict] = []

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding="utf-8", errors="replace")
        repaired_text = _TolerantEnreJsonReader(text)
        for ent in ijson.items(repaired_text, "variables.item"):
            if not isinstance(ent, dict):
                continue
            if ent.get("category") == "File":
                file_id = ent.get("id")
                qualified_name = ent.get("qualifiedName") or ent.get("File")
                if file_id is not None and qualified_name:
                    file_entities[file_id] = normalize_path(str(qualified_name))
            else:
                other_entities.append(ent)

    print(
        f"[Info] JSON streaming parse succeeded: {json_path.name} "
        f"(UTF-8, invalid path bytes replaced)"
    )
    return other_entities, file_entities


def load_entities(json_path: Path) -> Tuple[List[Dict], Dict[int, str]]:
    if ijson is not None:
        try:
            return load_entities_streaming(json_path)
        except Exception as stream_err:
            print(
                f"[Warn] JSON streaming parse failed; falling back to full load: "
                f"{type(stream_err).__name__}: {stream_err}"
            )

    data = load_json_with_fallback(json_path)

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
    for ent in target_entities:
        file_id = ent.get("entityFile")
        if file_id is None:
            continue
        cat = normalize_category(str(ent.get("category", "")))
        key = (cat, file_id)
        _TARGET_ENTITY_INDEX.setdefault(key, []).append(ent)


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


def match_u0_anchor_to_u1(row: pd.Series,
                          up_old_repo: Path,
                          up_new_repo: Path,
                          up_new_file_map: Dict[int, str]) -> Dict[str, Optional[str]]:
    source_path = normalize_path(str(row.get("matched_file", "") or row.get("实体路径", "")))
    source_type = normalize_category(str(row.get("实体类型", "")))
    source_name = str(row.get("实体名", ""))
    source_start = safe_int(row.get("matched_start"), safe_int(row.get("起始行")))
    source_end = safe_int(row.get("matched_end"), safe_int(row.get("终止行")))

    if not source_path or source_start <= 0 or source_end <= 0:
        return {
            "u1_file": None,
            "u1_start": None,
            "u1_end": None,
            "u1_match_fail_reason": "invalid_u0_anchor",
        }

    target_file_id, target_file_path = get_most_similar_file(source_path)
    if not target_file_id:
        return {
            "u1_file": None,
            "u1_start": None,
            "u1_end": None,
            "u1_match_fail_reason": "no_file_match",
        }

    key = (source_type, target_file_id)
    candidates_src = _TARGET_ENTITY_INDEX.get(key, [])

    candidates = [
        ent for ent in candidates_src
        if is_name_similar(str(ent.get("qualifiedName", "")), source_name)
    ]

    if not candidates:
        return {
            "u1_file": None,
            "u1_start": None,
            "u1_end": None,
            "u1_match_fail_reason": "no_candidate",
        }

    if len(candidates) == 1:
        ent = candidates[0]
        return {
            "u1_file": up_new_file_map.get(ent.get("entityFile")),
            "u1_start": ent.get("startLine"),
            "u1_end": ent.get("endLine"),
            "u1_match_fail_reason": None,
        }

    try:
        source_file = safe_join_repo_path(up_old_repo, source_path)
        target_file = safe_join_repo_path(up_new_repo, target_file_path)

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
        ent = candidates[0]
        return {
            "u1_file": up_new_file_map.get(ent.get("entityFile")),
            "u1_start": ent.get("startLine"),
            "u1_end": ent.get("endLine"),
            "u1_match_fail_reason": None,
        }
    except Exception as e:
        return {
            "u1_file": None,
            "u1_start": None,
            "u1_end": None,
            "u1_match_fail_reason": f"exception:{e}",
        }


def compute_sync_risk(semantic_level: str, impact_coeff: float) -> str:
    lvl = (semantic_level or "").strip().upper()
    if lvl not in {"A", "B", "C", "D"}:
        lvl = "D"

    up_map = {"A": "S", "B": "A", "C": "B", "D": "C"}
    down_map = {"A": "B", "B": "C", "C": "D", "D": "E"}

    if impact_coeff > (2.0 / 3.0):
        return up_map[lvl]
    if impact_coeff < (1.0 / 3.0):
        return down_map[lvl]
    return lvl

def extract_field(pattern: str, text: str) -> str:
    m = re.search(pattern, text, re.MULTILINE)
    return m.group(1).strip() if m else ""


def extract_code_block(text: str) -> str:
    m = re.search(r"```(?:[\w#+.-]*)\n(.*?)```", text, flags=re.DOTALL)
    if m:
        return m.group(1).rstrip()
    return text.strip()


def java_short_entity_name(entity_name: str) -> str:
    name = str(entity_name or "").strip()
    if not name:
        return ""
    name = name.split("::")[-1].split("#")[-1]
    parts = [p for p in name.split(".") if p]
    if not parts:
        return name
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        return parts[-1]
    if parts[-1] in {"Anonymous_Class", "AnonymousClass"} and len(parts) >= 2:
        return parts[-1]
    return parts[-1]


def find_java_entity_start(lines: List[str], entity_name: str, entity_type: str = "") -> Optional[int]:
    short_name = java_short_entity_name(entity_name)
    etype = str(entity_type or "").strip().lower()
    if not short_name:
        return None

    if "anonymous" in str(entity_name).lower() or "anonymous" in etype:
        for i, line in enumerate(lines):
            if re.search(r"\bnew\s+[\w.$<>?,\s]+\s*\(", line) or re.search(r"\bnew\s+[\w.$<>?,\s]+\s*\{", line):
                return i
            if re.search(r"\bnew\s+[\w.$<>?,\s]+\s*\(\)\s*\{", line):
                return i
        return None

    if etype in {"class", "interface", "annotation", "enum"}:
        if etype == "annotation":
            pattern = rf"\b@interface\s+{re.escape(short_name)}\b"
        else:
            pattern = rf"\b{etype}\s+{re.escape(short_name)}\b"
        for i, line in enumerate(lines):
            if re.search(pattern, line):
                return i
        for i, line in enumerate(lines):
            if short_name in line and re.search(r"\b(class|interface|enum|@interface)\b", line):
                return i
        return None

    possible = {short_name}
    parts = [p for p in str(entity_name or "").split(".") if p]
    if len(parts) >= 2 and parts[-1] == parts[-2]:
        possible.add(parts[-1])
    for token in list(possible):
        if not token or token in {"Anonymous_Class", "AnonymousClass"}:
            continue
        pattern = rf"\b{re.escape(token)}\s*\("
        for i, line in enumerate(lines):
            if re.search(pattern, line):
                return i
    return None


def crop_to_entity_body(code_text: str, entity_name: str, entity_type: str = "") -> str:
    code_text = extract_code_block(code_text or "").strip()

    if not code_text:
        return ""

    lines = code_text.splitlines()
    start_idx = find_java_entity_start(lines, entity_name, entity_type)

    if start_idx is not None:
        keep_idx = start_idx
        seen_prefix = False
        while keep_idx > 0:
            prev = lines[keep_idx - 1].strip()
            if prev.startswith(("@", "//", "/*", "*", "*/")):
                seen_prefix = True
                keep_idx -= 1
                continue
            if prev == "" and seen_prefix:
                keep_idx -= 1
                continue
            break
        code_text = "\n".join(lines[keep_idx:]).rstrip()

    return code_text.strip()


def normalize_code_for_similarity(code: str) -> str:
    code = (code or "").replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in code.split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return "\n".join(lines)


def code_similarity(a: str, b: str) -> float:
    a = normalize_code_for_similarity(a)
    b = normalize_code_for_similarity(b)
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def get_resolution_sources(row, up_repo: Path, down_repo: Path, up_new_repo: Path) -> Dict[str, str]:
    rel = str(row["实体路径"]).replace("\\", "/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])

    down_file = (down_repo / rel).resolve()
    down_code = read_lines(down_file, start, end, pad=0)

    old_up_rel = normalize_path(str(row.get("matched_file", "") or rel))
    old_up_start = safe_int(row.get("matched_start"), start)
    old_up_end = safe_int(row.get("matched_end"), end)
    old_up_file = safe_join_repo_path(up_repo, old_up_rel).resolve()
    old_up_code = read_lines(old_up_file, old_up_start, old_up_end, pad=0)

    new_up_rel = normalize_path(str(row.get("u1_file", "") or rel))
    new_up_start = safe_int(row.get("u1_start"), start)
    new_up_end = safe_int(row.get("u1_end"), end)
    new_up_file = safe_join_repo_path(up_new_repo, new_up_rel).resolve()
    new_up_code = read_lines(new_up_file, new_up_start, new_up_end, pad=0)

    return {"O_BASE_U0": old_up_code, "A_DOWNSTREAM_D0": down_code, "B_UPSTREAM_U1": new_up_code}


def looks_like_token_soup(code: str) -> bool:
    text = normalize_code_for_similarity(code)
    if not text:
        return True
    head = text[:500]
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", head)
    java_marks = sum(head.count(ch) for ch in "{}();=,.@")
    if len(words) >= 18 and java_marks <= 2:
        return True
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) <= 2 and len(words) >= 25 and java_marks <= 4:
        return True
    return False


def validate_resolution_code(code: str, row) -> Tuple[bool, str]:
    text = extract_code_block(code or "").strip()
    if not text:
        return False, "empty"

    entity_name = str(row["实体名"])
    entity_type = str(row.get("实体类型", "")).strip()
    etype = entity_type.lower()
    stripped = text.lstrip()
    first_line = stripped.splitlines()[0].strip() if stripped.splitlines() else ""

    audit_markers = ["Entity Name:", "Entity Type:", "Sync Upgrade Strategy", "Strategy Rule", "Strategy Reason", "Conclusion:", "Code Modification Pattern"]
    if any(marker in stripped[:500] for marker in audit_markers):
        return False, "audit_text"
    if looks_like_token_soup(stripped):
        return False, "token_soup"

    if etype == "method":
        if re.match(r"^(package|import)\s+", first_line):
            return False, "method_import_or_package"
        short = java_short_entity_name(entity_name)
        parts = [p for p in entity_name.split(".") if p]
        possible = {short}
        if len(parts) >= 2 and parts[-1] == parts[-2]:
            possible.add(parts[-1])
        if not any(re.search(rf"\b{re.escape(tok)}\s*\(", stripped) for tok in possible if tok):
            return False, "method_signature_missing"
        if re.search(r"\n\s*(public|protected|private)?\s*(class|interface|enum|@interface)\s+\w+", stripped):
            return False, "method_contains_type"

    if etype in {"class", "interface", "annotation", "enum"}:
        if "anonymous" in entity_name.lower():
            if not re.search(r"\bnew\s+[\w.$<>?,\s]+\s*(?:\(|\{)", stripped):
                return False, "anonymous_missing_new"
            if first_line.startswith(("*", "//", "/**")):
                return False, "anonymous_comment_only"
        else:
            short = java_short_entity_name(entity_name)
            type_regex = r"@interface" if etype == "annotation" else etype
            if not re.search(rf"\b{type_regex}\s+{re.escape(short)}\b", stripped):
                return False, "type_declaration_missing"
            source_len = safe_int(row.get("_validator_u1_len"), 0)
            if source_len >= 50000 and len(stripped) < source_len * 0.75:
                return False, "large_type_truncated"

    if etype in {"variable", "field"}:
        if "\n" in stripped.strip().rstrip(";"):
            return False, "field_multiline_too_large"
        if re.search(r"\b(class|interface|enum)\s+\w+", stripped):
            return False, "field_contains_type"

    if syntax_balance_score(stripped) < 0.55:
        return False, "unbalanced"
    return True, ""


def choose_resolution_fallback(row,
                               sources: Dict[str, str],
                               sync_strategy: str,
                               model_code: str = "") -> str:
    entity_type = str(row.get("实体类型", "")).strip().lower()
    strategy = str(sync_strategy or "")
    candidates: List[Tuple[str, str]] = []

    if "combine" not in strategy.lower() and "downstream" in strategy.lower():
        order = ["A_DOWNSTREAM_D0", "B_UPSTREAM_U1", "O_BASE_U0"]
    else:
        order = ["B_UPSTREAM_U1", "A_DOWNSTREAM_D0", "O_BASE_U0"]

    for label in order:
        code = crop_to_entity_body(sources.get(label, ""), str(row["实体名"]), str(row.get("实体类型", "")))
        if code.strip():
            candidates.append((label, code))

    if model_code.strip():
        candidates.append(("MODEL", model_code.strip()))

    valid: List[Tuple[float, str, str]] = []
    row_for_validation = row.copy()
    row_for_validation["_validator_u1_len"] = len(sources.get("B_UPSTREAM_U1", ""))
    for label, code in candidates:
        ok, _ = validate_resolution_code(code, row_for_validation)
        if not ok:
            continue
        score = syntax_balance_score(code)
        if label == "B_UPSTREAM_U1":
            score += 0.35
        elif label == "A_DOWNSTREAM_D0":
            score += 0.25
        elif label == "MODEL":
            score += 0.18
        if "combine" in strategy.lower() and label == "MODEL":
            score += 0.22
        if entity_type in {"class", "interface", "annotation", "enum"} and len(sources.get("B_UPSTREAM_U1", "")) >= 50000:
            if label == "B_UPSTREAM_U1":
                score += 0.80
            if len(code) < len(sources.get("B_UPSTREAM_U1", "")) * 0.75:
                score -= 0.80
        if model_code.strip():
            score += 0.20 * code_similarity(code, model_code)
        valid.append((score, label, code))

    if valid:
        valid.sort(reverse=True, key=lambda item: item[0])
        return valid[0][2].strip()

    return (sources.get("B_UPSTREAM_U1") or sources.get("A_DOWNSTREAM_D0") or model_code or "").strip()


def build_resolution_code_candidates(row,
                                     sources: Dict[str, str],
                                     model_code: str = "") -> List[Tuple[str, str]]:
    candidates: List[Tuple[str, str]] = []
    seen: set = set()

    def add(label: str, code: str) -> None:
        cropped = crop_to_entity_body(code, str(row["实体名"]), str(row.get("实体类型", ""))).strip()
        if not cropped:
            return
        key = normalize_code_for_similarity(cropped)
        if key in seen:
            return
        seen.add(key)
        candidates.append((label, cropped))

    add("MODEL", model_code)
    add("B_UPSTREAM_U1", sources.get("B_UPSTREAM_U1", ""))
    add("A_DOWNSTREAM_D0", sources.get("A_DOWNSTREAM_D0", ""))
    add("O_BASE_U0", sources.get("O_BASE_U0", ""))
    return candidates


def strategy_label_bonus(label: str, sync_strategy: str) -> float:
    strategy = str(sync_strategy or "").lower()
    if label == "MODEL":
        return 0.18 if "combine" in strategy else 0.08
    if "combine" in strategy:
        if label in {"B_UPSTREAM_U1", "A_DOWNSTREAM_D0"}:
            return 0.16
        if label == "O_BASE_U0":
            return 0.05
    elif "upstream" in strategy:
        return 0.34 if label == "B_UPSTREAM_U1" else (0.10 if label == "O_BASE_U0" else 0.02)
    elif "downstream" in strategy:
        return 0.34 if label == "A_DOWNSTREAM_D0" else (0.10 if label == "O_BASE_U0" else 0.02)
    return 0.0


def source_consensus_bonus(label: str, code: str, source_candidates: List[Tuple[str, str]]) -> float:
    if label == "MODEL" or not source_candidates:
        return 0.0
    sims = [
        code_similarity(code, other_code)
        for other_label, other_code in source_candidates
        if other_label != label and other_code.strip()
    ]
    if not sims:
        return 0.0
    sims.sort(reverse=True)
    return 0.22 * sims[0]


def score_resolution_candidate(label: str,
                               code: str,
                               row,
                               sources: Dict[str, str],
                               sync_strategy: str,
                               model_code: str,
                               source_candidates: List[Tuple[str, str]]) -> float:
    entity_type = str(row.get("实体类型", "")).strip().lower()
    score = 0.70 + syntax_balance_score(code)

    if label == "MODEL":
        score += 0.45
    elif label == "B_UPSTREAM_U1":
        score += 0.28
    elif label == "A_DOWNSTREAM_D0":
        score += 0.24
    elif label == "O_BASE_U0":
        score += 0.12

    score += strategy_label_bonus(label, sync_strategy)
    score += source_consensus_bonus(label, code, source_candidates)

    model_norm = normalize_code_for_similarity(model_code)
    if model_norm and label != "MODEL":
        sim_to_model = code_similarity(code, model_code)
        score += 0.45 * sim_to_model
        if sim_to_model < 0.55:
            score -= 0.35
        if len(code) > len(model_code) * 1.06 and sim_to_model >= 0.72:
            score += 0.20
        if len(model_code) < len(code) * 0.80 and sim_to_model >= 0.75:
            score += 0.16
        if entity_type == "method" and len(model_code) >= 8000 and sim_to_model < 0.95:
            score -= 0.75

    u1_len = len(sources.get("B_UPSTREAM_U1", ""))
    if entity_type in {"class", "interface", "annotation", "enum"} and u1_len >= 50000:
        if label == "B_UPSTREAM_U1":
            score += 0.95
        elif len(code) < u1_len * 0.75:
            score -= 1.20

    if label != "MODEL" and model_norm:
        near_model = code_similarity(code, model_code)
        if near_model >= 0.88 and len(code) >= len(model_code):
            score += 0.22

    return score


def select_resolution_code(row,
                           sources: Dict[str, str],
                           sync_strategy: str,
                           model_code: str) -> str:
    validation_row = row.copy()
    validation_row["_validator_u1_len"] = len(sources.get("B_UPSTREAM_U1", ""))

    model_code = crop_to_entity_body(model_code, str(row["实体名"]), str(row.get("实体类型", ""))).strip()
    model_ok, _ = validate_resolution_code(model_code, validation_row)
    if not model_ok:
        return choose_resolution_fallback(row, sources, sync_strategy, model_code)

    candidates = build_resolution_code_candidates(row, sources, model_code)
    valid: List[Tuple[float, str, str]] = []
    source_candidates = [
        (label, code) for label, code in candidates if label != "MODEL"
    ]
    for label, code in candidates:
        ok, _ = validate_resolution_code(code, validation_row)
        if not ok:
            continue
        score = score_resolution_candidate(
            label, code, row, sources, sync_strategy, model_code, source_candidates
        )
        valid.append((score, label, code))

    if not valid:
        return model_code

    valid.sort(reverse=True, key=lambda item: item[0])
    best_score, best_label, best_code = valid[0]
    model_score = next((score for score, label, _ in valid if label == "MODEL"), None)

    if model_score is None:
        return best_code.strip()

    entity_type = str(row.get("实体类型", "")).strip().lower()
    replace_margin = 0.24
    if entity_type in {"class", "interface", "annotation", "enum"} and len(sources.get("B_UPSTREAM_U1", "")) >= 50000:
        replace_margin = 0.05

    if best_label != "MODEL" and best_score >= model_score + replace_margin:
        return best_code.strip()
    return model_code.strip()


def parse_model_output(txt: str) -> dict:
    sync_strategy = extract_field(r"Sync Upgrade Strategy:\s*(.+)", txt)
    big = extract_field(r"Code Modification Pattern - Major Category:\s*(.+)", txt)
    sub = extract_field(r"Code Modification Pattern - Sub-category:\s*(.+)", txt)

    semantic_lvl = extract_field(r"Semantic Change Risk Level:\s*([A-D])", txt)
    sync_risk = extract_field(r"Sync Upgrade Risk Level:\s*([SABCDE])", txt)

    big_reason = extract_field(r"Classification Reason \(Major \+ Sub-category\):[^\n]*\n- .+?:(.+)", txt)
    sub_reason = extract_field(r"Classification Reason \(Major \+ Sub-category\):[^\n]*\n- .+?\n- .+?:(.+)", txt)

    rule_used = extract_field(r"Strategy Rule:\s*(.+)", txt)
    rule_reason = extract_field(r"Strategy Reason:\s*(.+)", txt)
    return {
        "sync_strategy": sync_strategy,
        "strategy_rule": rule_used,
        "strategy_reason": rule_reason,
        "mod_category_major": big,
        "mod_category_minor": sub,
        "semantic_risk_level": semantic_lvl,
        "sync_risk_level": sync_risk,
        "major_category_reason": big_reason,
        "minor_category_reason": sub_reason,
    }

PROMPT_TEMPLATE = """
You are an expert auditor who has long been involved in reviewing intrusive modifications within the "upstream-downstream dependency evolution" of large software systems. Your job is to analyze intrusive modifications to entities based on the upstream/downstream source code differences and assess the risk of a synchronized upgrade. Based on the given upstream and downstream code snippets,
follow the strictly fixed txt template format below and complete the intrusive modification audit.

Rules that MUST be followed:
1. The "intrusive modification type" comes from the input and must not be changed or re-inferred.

[Intrusive Modification Types and Definitions] (to help you understand the nature of the change)
1) Modify accessibility: Changes the access modifier (e.g., public/protected/private) of a native entity (class/method/field, etc.).
2) Modify modifiers: Changes the Java modifiers or declared attributes of a native entity (e.g., static/final/abstract/synchronized/native/default/strictfp, etc.).
3) Newly defined Inner Class: Adds a new Java inner class, nested class, anonymous-class-related implementation, or companion helper type inside a native class.
4) Add Class field: Adds a new field to a native class.
5) Modify parameters of method: Changes the parameter list of a native method or constructor (count, type, order, generics, varargs, or annotations).
6) Native class inherits extensive base-class: Changes the extends/implements relationship of a native class, or adds a downstream extension base class/interface.
7) Remove Class Field: Removes a field from a native class.
8) Modify Attribute in Method: Changes statements related to internal variables of a native method (assignment, computation, conditional checks, etc.).
9) Modify Call Code: Changes method calls, constructor calls, or Binder/Parcelable/API call statements inside a native method (adding/removing/replacing calls).
10) Add Function block: Adds a new code block or logic branch inside a native method, constructor, initializer block, or anonymous class implementation.
11) Delete Function block: Removes an existing code block or logic branch from a native method, constructor, initializer block, or anonymous class implementation.
12) Macro Definition: Java/Android has no C/C++ macros; if this type appears in the input, interpret it as a feature flag, SystemProperties, a resource switch, @FlaggedApi, or a build-configuration-conditional change.
13) Modify structural morphology: Changes to the Java type structure, such as adjustments to the fields, methods, constructors, nested types, enum constants, or member declaration structure of a class/interface/enum/annotation — this is NOT a C/C++ struct layout.

The statically identified intrusive modification type of the current entity is:
- {intrusive_type}

2. The "code modification pattern - major category / sub-category" MUST be chosen from the classification below (do not invent new categories; the text in parentheses after each sub-category is an explanation to help you classify, and must NOT appear in the final output):

[Perfective Modification]
- New feature addition (extends existing system capability by introducing a new feature or module)
- Performance optimization (improves runtime efficiency by improving algorithms, data structures, or resource usage)
- Code cleanup / refactoring (fine-grained improvement of structure, readability, or modularity, with no business-logic change)
- Documentation improvement (improves comments, README, design docs, etc.)
- Test enhancement (adds or improves tests to increase coverage and quality assurance)

[Preventive Modification]
- Potential defect fix (eliminates a potential issue that has been identified but not yet triggered)
- Structural improvement (improves architecture, dependencies, or module coupling to prevent future maintenance difficulty)
- Coding convention / style adjustment (unifies formatting, naming, and code style to prevent future bugs or readability issues)

[Corrective Modification]
- Bug fix (fixes a functional error, crash, or logic flaw that has already occurred or been confirmed)
- Exception handling fix (improves or adds exception-catching logic or fault-tolerance logic)

[Adaptive Modification]
- Environment adaptation (modifies code to adapt to changes in the external runtime environment, platform, or API)
- Dependency library/framework upgrade (updates external dependencies for compatibility with a new version or security requirements)
- Deployment/architecture adjustment (adjustments to accommodate a new deployment method, containerized environment, cloud platform, etc. — configuration-file related)

3. The semantic change risk level MUST output only: A / B / C / D
according to the following definitions (used for the subsequent upgrade decision):

Level A (Critical high risk / mandatory manual intervention)
--------------------------------
Definition:
- The change directly affects a core business path, global critical resource management, or a cross-module/cross-process protocol.
- Typical cases include but are not limited to:
  - Changing the parameter list, return type, or error-code convention of a public or cross-module interface;
  - Changing key logic in Android resource lifecycle management (Closeable/Cursor/Parcel/Binder/WakeLock/listener registration-unregistration, Handler/Looper/thread scheduling, etc.);
  - Involves core thread-safety logic such as concurrency control, lock granularity, atomic operations, callback ordering, or Binder identity clearing/restoration;
  - Affects a cross-process interface, Parcelable serialization, permission checks, a public/system API contract, or compatibility annotations, leading to compatibility risk.

Upgrade requirements:
- Must be manually confirmed, with review by an architect or senior engineer;
- A dedicated migration/compatibility plan must be designed; the downstream modification must not simply be copied over;
- Targeted regression testing and stress/stability testing are required;
- "Pure automatic migration" is prohibited — the tool can only assist, and the final decision must rely on human judgment.

Applicability hints (not hard rules):
- If the intrusive modification type involves Modify parameters of method, Modify structural morphology, a constructor/overload signature change, a Parcelable/Binder/API contract change, or a serious change to the calling protocol, prefer Level A.

Level B (High risk / manual confirmation strongly recommended)
--------------------------------
Definition:
- The change significantly affects important functional behavior or system characteristics, but its impact on overall survivability and low-level protocols is slightly lower than Level A.
- Typical cases include but are not limited to:
  - Adding/removing a fairly large logic block (Add/Delete Function block) in important business logic;
  - Changing variable/call logic inside a key method (Modify Attribute in Method, Modify Call Code);
  - Adding an important field to a class (Add Class Field) or removing a field (Remove Class Field), but with a relatively local impact scope;
  - Changing behavior under a specific configuration via a feature flag, SystemProperties, a resource switch, @FlaggedApi, or build configuration, but affecting only some scenarios.

Upgrade requirements:
- Must undergo manual review to confirm the behavior change is expected;
- Targeted functional regression testing is required (covering at least the key use cases of the affected module);
- Semi-automatic migration via tooling is allowed, but the diff result must be manually checked and confirmed.

Applicability hints (not hard rules):
- Consider Level B when the change affects a functional path that is "important but not globally core," or has a clear potential impact on performance/timing.

Level C (Medium risk / sampled manual confirmation recommended)
-----------------------------------
Definition:
- The change is mainly a feature enhancement, observability improvement, or local implementation adjustment, with limited impact on core interface protocols and global assumptions.
- Typical cases include but are not limited to:
  - Adding a small logic block (Add Function block) to a method or class, mainly for statistics, logging, or optional enhancements;
  - Making limited adjustments to statements inside a method (Modify Attribute in Method) without changing the main business branch;
  - Adding a class field (Add Class Field) used only for internal caching or statistics, without affecting the externally visible data structure;
  - Some switch-controlled logic is only used to enable an extra feature, not a core path.

Upgrade requirements:
- Sampled manual review is recommended, focusing on compatibility and boundary conditions;
- At least smoke testing or small-scope regression verification is required;
- Automatic migration can be the primary approach, with manual spot-checks on high-attention entities.

Applicability hints (not hard rules):
- Lean toward Level C when the change is more of an "enhancement" or "local optimization" and has almost no impact on the external protocol/ABI.

Level D (Low risk / can be migrated automatically)
---------------------------
Definition:
- The change essentially does not alter functional behavior, and only has a minor impact on the system's maintainability, readability, or observability.
- Typical cases include but are not limited to:
  - Pure logging, comment, or naming adjustments, etc.;
  - Equivalent refactoring (e.g., splitting a function, extracting common code) that is clearly semantically equivalent to the original implementation;
  - Lightweight access-control or modifier adjustments (Modify accessibility / Modify modifiers) that clearly do not change the externally visible behavior or set of callers;
  - Removing clearly unused fields or code that has no static or dynamic references.

Upgrade requirements:
- Can default to automatic migration, only needing to ensure the build passes and basic smoke tests succeed;
- Manual review is generally not mandatory, unless the change is concentrated in a sensitive module.

Applicability hints (not hard rules):
- Prefer Level D when the change is more of a maintenance task such as "tidying up code," "cleaning up dead code," or "adding logging."

Avoid concentrating all cases in the same level; distinguish them based on the actual impact scope and upgrade cost.

4. Explanation of the [Change Impact Scope Coefficient] and the [Sync Upgrade Risk Level]:

- Change impact scope coefficient (0~1): {impact_coeff}
  Meaning: how broad the impact scope of this entity's change is, based on logical propagation + historical co-change; the larger the value, the broader the impact scope.

- Sync upgrade risk level (S/A/B/C/D/E):
  This is the final risk level used for the upgrade decision. After completing the semantic change risk level, you must compute and output it yourself according to the following rules:

  Calculation rules (must be strictly followed):
  - If the change impact scope coefficient > 2/3: raise the semantic risk level by one level
      A → S, B → A, C → B, D → C
  - If the change impact scope coefficient < 1/3: lower the semantic risk level by one level
      A → B, B → C, C → D, D → E
  - If it falls within [1/3, 2/3]: the level stays unchanged

  Level meanings:
  S: Semantic change risk is high and the impact scope is extremely broad (highest risk)
  A: High risk
  B: Medium-high risk
  C: Medium risk
  D: Low risk
  E: Very low risk

Strategy output rule (must be followed, choose one of three: "Keep downstream intrusive modification code" / "Keep upstream native code" / "Combine both versions of the code"):
- Rule 1: If the sync upgrade risk level is S or A, this only means the entity requires careful handling — it must NOT automatically be judged as "Combine both versions of the code" for that reason alone. First determine whether the Java entity structure/signature/API contract changes of U1 relative to U0 already dominate the upgrade result:
  - If U1 has already absorbed, superseded, or replaced the downstream delta of D0, or the D0 delta conflicts with the new semantics of U1, lean toward "Keep upstream native code";
  - Only lean toward "Combine both versions of the code" if the downstream semantics of D0 are still core behavior that must be preserved, and can be clearly migrated into the same Java entity boundary as U1;
  - Only output "Keep downstream intrusive modification code" if the deletion/refactoring in U1 would break core behavior that the downstream must preserve, and D0 should still serve as the primary implementation basis.
- If the sync upgrade risk level is B/C/D/E, determine the strategy yourself through analysis:
  - Rule 2: If the semantic risk is very low but the impact scope is broad, lean more toward "Keep upstream native code"
  - Rule 3: If the semantic risk is high but the impact scope is narrow, lean more toward "Keep downstream intrusive modification code"
  - Rule 4: If there is only added code or only deleted code, you must NOT automatically judge it as "Combine both versions of the code" based on "addition/deletion" alone. If U1 already has an equivalent implementation, has removed the insertion point, or the entity boundary/overload target is unclear, prefer "Keep upstream native code"; only judge it as "Combine both versions of the code" when the added/deleted downstream delta is still necessary and can be precisely placed within the same Java entity in U1.
  - Rule 5: If the downstream code modified the upstream code (not simply adding or deleting code), lean toward "Combine both versions of the code" only when the D0-U0 and U1-U0 changes modify the same semantic region, the two do not conflict logically, and a definite result can be produced within a Java entity boundary such as a method/constructor/field/anonymous class/annotation; otherwise, choose whichever of "Keep upstream native code" and "Keep downstream intrusive modification code" better preserves the correct entity boundary.
  - Rule 6: For the overall combined situation, use your own judgment as the model.

5. The output format MUST exactly match the txt template below (including all separator lines and section titles).
The output must strictly substitute the following fields:
- Entity Name: {entity_name}
- Entity Type: {entity_type}
- Entity Path: {entity_path}
- Start Line: {start}
- End Line: {end}
- Intrusive Type: {intrusive_type}
- Change Impact Scope Coefficient: {impact_coeff}
- Upstream code snippet: {up_code}
- Downstream code snippet: {down_code}

6. The output must not contain any explanation, reasoning steps, or extra remarks — output only the final txt.

The final format that must be generated is as follows:

Entity Name: {entity_name}
Entity Type: {entity_type}
Entity Path: {entity_path}
Start Line: {start}
End Line: {end}
Intrusive Modification Type: {intrusive_type}
Code Modification Pattern - Major Category: <determined by the model, format like: Perfective Maintenance (Perfective)>
Code Modification Pattern - Sub-category: <the sub-category determined by the model>
Semantic Change Risk Level: <A/B/C/D>
Change Impact Scope Coefficient: {impact_coeff}
Sync Upgrade Risk Level: <the S/A/B/C/D/E you computed according to the rules>
Sync Upgrade Strategy: <must output one of three: "Keep downstream intrusive modification code" / "Keep upstream native code" / "Combine both versions of the code">
Strategy Rule: <must output one of Rule 1 / Rule 2 / Rule 3 / Rule 4 / Rule 5>
Strategy Reason: <one or a few sentences explaining why this rule leads to this strategy>

────────────────────────────────────────────────────────────────────────────

[Entity Function and Change Semantics Analysis]

Entity Function:
(The model summarizes the entity's original function based on the upstream code)

Change Semantics Analysis:
Changes in the downstream relative to the upstream include:
1. (Summarized by the model)
2. (Summarized by the model)
3. (The number of items is not fixed; generate as many as needed based on the actual situation)

Classification Reason (Major + Sub-category):
- <Major category (English)>: state the reason explaining why the change belongs to this major category
- <Sub-category>: state the reason explaining why the change belongs to this sub-category within the major category

────────────────────────────────────────────────────────────────────────────

[Sync Upgrade Risk Assessment]
(The model outputs 3-6 risk assessment points)

────────────────────────────────────────────────────────────────────────────

[Risk Level Definitions]
Semantic Change Risk Level (A/B/C/D): describes the risk level of the "modification semantics itself" (same definition as above).
Sync Upgrade Risk Level (S/A/B/C/D/E): the final level after combining semantic risk and impact scope:
S: Semantic change risk is high and the impact scope is broad
A: High risk (semantic risk or impact scope is relatively high)
B: Medium-high risk
C: Medium risk
D: Low risk
E: Semantic risk is low and the impact scope is very small

────────────────────────────────────────────────────────────────────────────

[Recommended Sync Upgrade Strategy (how to handle the downstream modification during an upstream upgrade)]

Sync Upgrade Strategy: <must output one of three: "Keep downstream intrusive modification code" / "Keep upstream native code" / "Combine both versions of the code">
Reason: <the model's analysis reason>

How to preserve it after the upgrade:
1. (Migration strategy given by the model)
2. (Migration strategy given by the model)
3. (The number of items is not fixed; generate as needed)

────────────────────────────────────────────────────────────────────────────

[Summary Output]
Maintenance Major Category: <Perfective / Preventive / Corrective / Adaptive>
Maintenance Sub-category: <the sub-category selected by the model>
Intrusive Type: {intrusive_type}
Semantic Change Risk Level: <A/B/C/D>
Change Impact Scope Coefficient: {impact_coeff}
Sync Upgrade Risk Level: <S/A/B/C/D/E>
Sync Upgrade Strategy: <one of the three>
Conclusion: <a brief one-sentence summary>
"""

RESOLUTION_PROMPT_TEMPLATE = """
You are an expert in large-scale software synchronized upgrades and code conflict resolution.

The current scenario is not an ordinary two-way merge, but rather:
- There is an old upstream version of the code (U0)
- There is a current downstream version of the code (D0)
- The upstream has now evolved to a new version of the code (U1)
- And we have already determined the "sync upgrade strategy" for this entity (this strategy is a merge risk signal, not a mechanical copy command)

Your task is:
Under this "introducing the new upstream version code (U1)" upgrade scenario,
combine the old upstream (U0), downstream (D0), and new upstream (U1) versions of the entity code
to generate the final "resolved code" for this entity.

Core merge principles:
1. First treat U1 as the base version after the upgrade. Signatures, parameters, access control, exception handling, condition checks, call order, return values, field initialization, annotations, and compatibility logic that U1 added/removed/refactored relative to U0 should be kept by default.
2. Then identify the downstream intrusive delta of D0 relative to U0. Only migrate these deltas onto U1 when they do not conflict with the new semantics of U1.
3. Do not output D0 directly just because the strategy is "Keep downstream intrusive modification code." In the upgrade scenario, this strategy means "rebase the downstream modification onto U1," not "ignore U1."
4. If the strategy is "Keep upstream native code," output the corresponding U1 entity by default; only keep a delta from D0 if it is an independent downstream adaptation that is still applicable and can be precisely placed within the current Java entity boundary.
5. When both D0 and U1 have modifications relative to U0, do not mechanically concatenate them. Only output "the new U1 structure + a compatible D0 delta" when the two deltas modify the same semantic region and both must be preserved; if the entity boundary, overload target, anonymous-class ownership, or annotation ownership is unclear, prefer keeping the complete U1 entity.
6. The primitive candidates can only be used to understand the delta; they are not the final answer. In particular, A_MINUS_O, B_MINUS_O, and their combinations are token sequences and must never be copied directly as the final code.

The following rules must be strictly followed:
1. Explanation of the sync upgrade strategy:
   - "Keep downstream intrusive modification code": Use U1 as the upgrade base and migrate the downstream delta of D0 relative to U0; do not directly copy D0.
   - "Keep upstream native code": Use U1 as the primary source, only keeping adaptations from D0 that are independent and do not break U1's semantics.
   - "Combine both versions of the code": Compare D0-U0 with U1-U0, and merge only the necessary and compatible deltas from both, prioritizing the new U1 structure and Java entity boundaries.
2. The output content must be "the final resolved code itself" — do not output an explanation, an analysis, or a title.
3. The output must start from the first line of the Java entity's definition, and must not include any package/import statements, other fields, other methods, other classes, or audit text preceding the entity.
4. Strictly control the boundary according to the entity type:
   - Method: Output the complete declaration, annotations, and body of the target method or constructor, and only that; do not output package/import, adjacent methods, adjacent constructors, or the whole class.
   - Class / Interface / Annotation / Enum: Output the complete type definition from the type declaration line to the matching closing brace; only include members inside that type, and do not include unrelated outer code.
   - Variable / Field: Output a single field declaration and its initializer expression; do not output the whole class or adjacent fields.
   - Anonymous_Class: Output the anonymous class expression or anonymous class code block itself, e.g., new Xxx() {{ ... }}; do not output the entire surrounding method, and do not output only a comment.
   - Constructors and overloaded methods must be located based on the entity name, parameters, start/end lines, and the signatures in the A/O/B snippets; do not select an adjacent overload with the same name.
5. Non-code content is prohibited in the output: it must not contain "Entity Name:", "Entity Type:", "Sync Upgrade Strategy", "Strategy Rule", "Analysis", "Conclusion", candidate labels, JSON, token sequences, or pseudo-diffs.
6. If the context is insufficient, do not freely fabricate large blocks of code; instead, choose whichever Java snippet from U1 or D0 has the most complete boundary and is closest to the target entity as the base, and make only the minimal migration that can be clearly derived from the A/O/B snippets.
7. Please keep the Java language style, indentation, annotations, generics, throws clauses, nullability annotations, and Android API/permission annotations consistent with the input code as much as possible.
8. Do not use markdown code blocks; output only the final Java code text.

Input information is as follows:
Entity Name: {entity_name}
Entity Type: {entity_type}
Entity Path: {entity_path}
Start Line: {start}
End Line: {end}
Intrusive Modification Type: {intrusive_type}
Sync Upgrade Strategy: {sync_strategy}

Version marker explanation:
- A / D0 = current downstream version
- O / U0 = old upstream base version
- B / U1 = new upstream version

Old upstream version code (O / U0):
{old_up_code}

Current downstream version code (A / D0):
{down_code}

New upstream version code (B / U1):
{new_up_code}

{candidate_section}
"""


def build_prompt(row, up_repo: Path, down_repo: Path) -> str:
    entity_name = row["实体名"]
    entity_type = row["实体类型"]
    rel = str(row["实体路径"]).replace("\\", "/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])
    intrusive_type = row["intrusive_types"]

    impact_coeff = safe_float(row.get("impact_coefficient", 0.0), 0.0)

    down_file = (down_repo / rel).resolve()
    up_file = (up_repo / rel).resolve()

    up_code = read_lines(up_file, start, end)
    down_code = read_lines(down_file, start, end)

    return PROMPT_TEMPLATE.format(
        entity_name=entity_name,
        entity_type=entity_type,
        entity_path=rel,
        start=start,
        end=end,
        intrusive_type=intrusive_type,
        impact_coeff=f"{impact_coeff:.6f}",
        up_code=up_code,
        down_code=down_code,
    )


def build_resolution_prompt(row,
                            up_repo: Path,
                            down_repo: Path,
                            up_new_repo: Path,
                            sync_strategy: str) -> str:
    entity_name = row["实体名"]
    entity_type = row["实体类型"]
    rel = str(row["实体路径"]).replace("\\", "/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])
    intrusive_type = row["intrusive_types"]

    down_file = (down_repo / rel).resolve()
    down_code = read_lines(down_file, start, end, pad=0)

    old_up_rel = normalize_path(str(row.get("matched_file", "") or rel))
    old_up_start = safe_int(row.get("matched_start"), start)
    old_up_end = safe_int(row.get("matched_end"), end)
    old_up_file = safe_join_repo_path(up_repo, old_up_rel).resolve()
    old_up_code = read_lines(old_up_file, old_up_start, old_up_end, pad=0)

    new_up_rel = normalize_path(str(row.get("u1_file", "") or rel))
    new_up_start = safe_int(row.get("u1_start"), start)
    new_up_end = safe_int(row.get("u1_end"), end)
    new_up_file = safe_join_repo_path(up_new_repo, new_up_rel).resolve()
    new_up_code = read_lines(new_up_file, new_up_start, new_up_end, pad=0)

    candidates = build_primitive_candidates(
        code_O=old_up_code,
        code_A=down_code,
        code_B=new_up_code,
    )
    candidate_section = build_candidate_prompt_section(candidates)

    return RESOLUTION_PROMPT_TEMPLATE.format(
        entity_name=entity_name,
        entity_type=entity_type,
        entity_path=rel,
        start=start,
        end=end,
        intrusive_type=intrusive_type,
        sync_strategy=sync_strategy or "",
        old_up_code=old_up_code,
        down_code=down_code,
        new_up_code=new_up_code,
        candidate_section=candidate_section,
    )


def build_resolution_fallback_code(row,
                                   up_repo: Path,
                                   down_repo: Path,
                                   up_new_repo: Path,
                                   sync_strategy: str) -> str:
    rel = str(row["实体路径"]).replace("\\", "/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])

    down_file = (down_repo / rel).resolve()
    down_code = read_lines(down_file, start, end, pad=0)

    old_up_rel = normalize_path(str(row.get("matched_file", "") or rel))
    old_up_start = safe_int(row.get("matched_start"), start)
    old_up_end = safe_int(row.get("matched_end"), end)
    old_up_file = safe_join_repo_path(up_repo, old_up_rel).resolve()
    old_up_code = read_lines(old_up_file, old_up_start, old_up_end, pad=0)

    new_up_rel = normalize_path(str(row.get("u1_file", "") or rel))
    new_up_start = safe_int(row.get("u1_start"), start)
    new_up_end = safe_int(row.get("u1_end"), end)
    new_up_file = safe_join_repo_path(up_new_repo, new_up_rel).resolve()
    new_up_code = read_lines(new_up_file, new_up_start, new_up_end, pad=0)

    candidates = build_primitive_candidates(
        code_O=old_up_code,
        code_A=down_code,
        code_B=new_up_code,
    )
    selected = heuristic_pick_candidate(
        code_O=old_up_code,
        code_A=down_code,
        code_B=new_up_code,
        candidates=candidates,
        sync_strategy=sync_strategy,
    )
    return candidates.get(selected, new_up_code).strip()


def process_one(row, up_repo, down_repo, up_new_repo, out_root):
    name = str(row["实体名"])
    rel_path = str(row["实体路径"]).replace("\\", "/").rstrip("/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])

    prompt = build_prompt(row, up_repo, down_repo)

    try:
        txt, audit_metrics = call_llm_with_metrics(prompt)
    except Exception as e:
        result = {"实体名": name, "error": str(e)}
        result.update(empty_llm_metrics())
        result.update(empty_llm_metrics("audit_"))
        result.update(empty_llm_metrics("resolution_"))
        return result

    parsed = parse_model_output(txt)

    impact = safe_float(row.get("impact_coefficient", 0.0), 0.0)

    semantic_lvl = str(parsed.get("semantic_risk_level", "")).strip().upper()
    model_sync = str(parsed.get("sync_risk_level", "")).strip().upper()
    if model_sync == "" and semantic_lvl in {"A", "B", "C", "D"}:
        model_sync = compute_sync_risk(semantic_lvl, impact)
        parsed["sync_risk_level"] = model_sync

    sync_strategy = str(parsed.get("sync_strategy", "")).strip()
    resolution_code = ""
    resolution_metrics = empty_llm_metrics()
    resolution_sources = get_resolution_sources(row, up_repo, down_repo, up_new_repo)
    try:
        resolution_prompt = build_resolution_prompt(
            row, up_repo, down_repo, up_new_repo, sync_strategy
        )
        resolution_raw, resolution_metrics = call_llm_with_metrics(resolution_prompt)
        resolution_code = crop_to_entity_body(resolution_raw, name, str(row.get("实体类型", "")))
    except Exception:
        resolution_code = ""

    resolution_code = select_resolution_code(
        row, resolution_sources, sync_strategy, resolution_code
    )

    if not resolution_code.strip():
        try:
            resolution_code = crop_to_entity_body(
                build_resolution_fallback_code(row, up_repo, down_repo, up_new_repo, sync_strategy),
                name,
                str(row.get("实体类型", "")),
            )
        except Exception:
            resolution_code = ""

    entity_dir_name = safe_filename(name)
    base_name = safe_filename(name)

    out_dir = out_root / rel_path / entity_dir_name
    out_dir.mkdir(parents=True, exist_ok=True)

    txt_file = out_dir / f"{base_name}.txt"
    code_file = out_dir / f"{base_name}_code.txt"

    txt_file.write_text(txt, encoding="utf-8")

    code_text = (resolution_code or "").rstrip()
    if code_text:
        code_file.write_text(code_text + "\n", encoding="utf-8")
    else:
        code_file.write_text("", encoding="utf-8")

    total_metrics = merge_llm_totals(audit_metrics, resolution_metrics)

    result = {
        "实体名": name,
        "实体类型": row["实体类型"],
        "实体路径": rel_path,
        "起始行": start,
        "终止行": end,
        "intrusive_modification_type": row["intrusive_types"],

        "mod_category_major": str(parsed.get("mod_category_major", "")).strip(),
        "mod_category_minor": str(parsed.get("mod_category_minor", "")).strip(),
        "major_category_reason": str(parsed.get("major_category_reason", "")).strip(),
        "minor_category_reason": str(parsed.get("minor_category_reason", "")).strip(),

        "semantic_risk_level": str(parsed.get("semantic_risk_level", "")).strip(),
        "impact_coefficient": impact,
        "sync_risk_level": model_sync,
        "sync_strategy": str(parsed.get("sync_strategy", "")).strip(),
        "strategy_rule": str(parsed.get("strategy_rule", "")).strip(),
        "strategy_reason": str(parsed.get("strategy_reason", "")).strip(),

        "error": "",
    }
    result.update(total_metrics)
    result.update({f"audit_{key}": value for key, value in audit_metrics.items()})
    result.update({f"resolution_{key}": value for key, value in resolution_metrics.items()})
    return result


def build_output_files_for_row(row, out_root: Path) -> Tuple[Path, Path]:
    rel_path = normalize_path(str(row.get("实体路径", "")))
    name = str(row.get("实体名", "")).strip()
    entity_dir_name = safe_filename(name)
    base_name = safe_filename(name)
    out_dir = out_root / rel_path / entity_dir_name
    return out_dir / f"{base_name}.txt", out_dir / f"{base_name}_code.txt"


def has_completed_output_files(row, out_root: Path) -> bool:
    txt_file, code_file = build_output_files_for_row(row, out_root)
    return (
        txt_file.exists()
        and txt_file.stat().st_size > 0
        and code_file.exists()
        and code_file.stat().st_size >= 0
    )


def result_from_existing_output_files(row, out_root: Path) -> dict:
    txt_file, _ = build_output_files_for_row(row, out_root)
    txt = txt_file.read_text(encoding="utf-8", errors="replace")
    parsed = parse_model_output(txt)

    name = str(row.get("实体名", "")).strip()
    rel_path = normalize_path(str(row.get("实体路径", "")))
    start = safe_int(row.get("起始行"), 0)
    end = safe_int(row.get("终止行"), 0)
    impact = safe_float(row.get("impact_coefficient", 0.0), 0.0)
    semantic_lvl = str(parsed.get("semantic_risk_level", "")).strip().upper()
    model_sync = str(parsed.get("sync_risk_level", "")).strip().upper()
    if model_sync == "" and semantic_lvl in {"A", "B", "C", "D"}:
        model_sync = compute_sync_risk(semantic_lvl, impact)

    result = {
        "实体名": name,
        "实体类型": row["实体类型"],
        "实体路径": rel_path,
        "起始行": start,
        "终止行": end,
        "intrusive_modification_type": row.get("intrusive_types", ""),

        "mod_category_major": str(parsed.get("mod_category_major", "")).strip(),
        "mod_category_minor": str(parsed.get("mod_category_minor", "")).strip(),
        "major_category_reason": str(parsed.get("major_category_reason", "")).strip(),
        "minor_category_reason": str(parsed.get("minor_category_reason", "")).strip(),

        "semantic_risk_level": str(parsed.get("semantic_risk_level", "")).strip(),
        "impact_coefficient": impact,
        "sync_risk_level": model_sync,
        "sync_strategy": str(parsed.get("sync_strategy", "")).strip(),
        "strategy_rule": str(parsed.get("strategy_rule", "")).strip(),
        "strategy_reason": str(parsed.get("strategy_reason", "")).strip(),

        "error": "",
    }
    result.update({
        "prompt_tokens": 0,
        "completion_tokens": 0,
        "total_tokens": 0,
        "api_time_seconds": 0.0,
    })
    result.update({
        "audit_prompt_tokens": 0,
        "audit_completion_tokens": 0,
        "audit_total_tokens": 0,
        "audit_api_time_seconds": 0.0,
    })
    result.update({
        "resolution_prompt_tokens": 0,
        "resolution_completion_tokens": 0,
        "resolution_total_tokens": 0,
        "resolution_api_time_seconds": 0.0,
    })
    return result


def main():
    parser = argparse.ArgumentParser(description="Belong-Intrusive Audit 自动审计脚本（三版本解冲突版）")
    parser.add_argument("match_file")
    parser.add_argument("influence_file")
    parser.add_argument("up_repo")
    parser.add_argument("down_repo")
    parser.add_argument("output_root")
    parser.add_argument("up_new_repo")
    parser.add_argument("up_new_json")
    parser.add_argument("--intrusive_file", default="", help="可选：intrusive_type.xlsx 路径；不提供则仅使用 match_file")
    parser.add_argument("--workers", type=int, default=10, help="并发线程数")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="读取输出目录中的 summary.xlsx，仅补跑未完成的实体并合并结果",
    )
    args = parser.parse_args()

    match_df = unify_match_cols(read_table(Path(args.match_file)))
    influ_df = unify_influence_cols(read_table(Path(args.influence_file)))

    keys = ["实体名", "实体路径", "起始行", "终止行"]

    if args.intrusive_file:
        intrusive_df = unify_types_cols(read_table(Path(args.intrusive_file)))

        if "belong" not in intrusive_df.columns:
            raise ValueError("intrusive_file 缺少 belong 列")
        intrusive_df = intrusive_df[
            intrusive_df["belong"].astype(str).str.contains("intrusive", case=False, na=False)
        ]
        if "intrusive_types" not in intrusive_df.columns:
            intrusive_df["intrusive_types"] = ""

        df = pd.merge(match_df, intrusive_df, on=keys, how="inner")
    else:
        df = match_df.copy()
        if "intrusive_types" not in df.columns:
            df["intrusive_types"] = ""

    if "实体类型_x" in df.columns:
        df = df.rename(columns={"实体类型_x": "实体类型"})
    if "实体类型_y" in df.columns:
        df = df.drop(columns=["实体类型_y"])

    if not set(keys).issubset(set(influ_df.columns)):
        missing = [c for c in keys if c not in influ_df.columns]
        raise ValueError(f"influence.xlsx 缺少用于对齐的列: {missing}")

    if "enhanced_change_impact_score" not in influ_df.columns:
        raise ValueError("influence.xlsx 缺少列 enhanced_change_impact_score（影响范围系数）")

    influ_df = influ_df[keys + ["enhanced_change_impact_score"]].copy()
    influ_df["enhanced_change_impact_score"] = influ_df["enhanced_change_impact_score"].apply(
        lambda x: safe_float(x, 0.0)
    )

    df = pd.merge(df, influ_df, on=keys, how="left")
    df["impact_coefficient"] = df["enhanced_change_impact_score"].fillna(0.0).astype(float)

    if df.empty:
        print("没有匹配到可分析的 intrusive 实体")
        return

    up_repo = Path(args.up_repo)
    down_repo = Path(args.down_repo)
    up_new_repo = Path(args.up_new_repo)
    out_root = Path(args.output_root)
    out_root.mkdir(parents=True, exist_ok=True)

    previous_results = pd.DataFrame()
    summary_path = out_root / "summary.xlsx"
    if args.resume:
        original_total = len(df)
        if summary_path.exists():
            previous_summary = pd.read_excel(summary_path)
            resume_keys = ["实体名", "实体类型", "实体路径", "起始行", "终止行"]
            required_resume_cols = resume_keys + [
                "audit_total_tokens", "resolution_total_tokens"
            ]
            missing_resume_cols = [
                col for col in required_resume_cols if col not in previous_summary.columns
            ]
            if missing_resume_cols:
                raise ValueError(
                    f"现有 summary.xlsx 缺少断点续跑列: {missing_resume_cols}"
                )

            completed_mask = (
                previous_summary["audit_total_tokens"].notna()
                & previous_summary["resolution_total_tokens"].notna()
            )
            previous_results = previous_summary.loc[completed_mask].copy()

            def resume_key(row) -> Tuple[str, str, str, int, int]:
                return (
                    str(row.get("实体名", "")).strip(),
                    str(row.get("实体类型", "")).strip(),
                    normalize_path(str(row.get("实体路径", ""))),
                    safe_int(row.get("起始行"), 0),
                    safe_int(row.get("终止行"), 0),
                )

            completed_keys = {
                resume_key(row) for _, row in previous_results.iterrows()
            }
            df = df[
                ~df.apply(lambda row: resume_key(row) in completed_keys, axis=1)
            ].copy()
            print(
                f"[Resume] 已保留 {len(previous_results)} 条 summary 完整结果，"
                f"待补跑 {len(df)}/{original_total} 条。"
            )
        else:
            completed_mask = df.apply(
                lambda row: has_completed_output_files(row, out_root), axis=1
            )
            completed_from_files = int(completed_mask.sum())
            previous_results = pd.DataFrame([
                result_from_existing_output_files(row, out_root)
                for _, row in df.loc[completed_mask].iterrows()
            ])
            df = df[~completed_mask].copy()
            print(
                f"[Resume] 未发现 summary.xlsx，已按 txt/code 文件跳过 "
                f"{completed_from_files} 条，待补跑 {len(df)}/{original_total} 条。"
            )

        if df.empty:
            print(f"[Resume] 所有实体均已完成：{summary_path}")
            return

    up_new_entities, up_new_file_map = load_entities(Path(args.up_new_json))
    build_target_file_name_index(up_new_file_map)
    build_target_entity_index(up_new_entities)

    u1_rows = []
    for _, row in df.iterrows():
        u1_info = match_u0_anchor_to_u1(row, up_repo, up_new_repo, up_new_file_map)
        u1_rows.append(u1_info)

    u1_df = pd.DataFrame(u1_rows)
    df = pd.concat([df.reset_index(drop=True), u1_df.reset_index(drop=True)], axis=1)

    results = []
    total = len(df)
    done_count = 0

    print(f"[INFO] 并发执行，线程数 = {args.workers}")

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        future_map = {
            executor.submit(process_one, row, up_repo, down_repo, up_new_repo, out_root): row
            for _, row in df.iterrows()
        }

        for fut in as_completed(future_map):
            row = future_map[fut]
            try:
                res = fut.result()
                results.append(res)
                done_count += 1
                if res.get("error"):
                    print(f"[{done_count}/{total}] [✗] {row['实体名']} 失败：{res['error']}")
                else:
                    print(f"[{done_count}/{total}] [✓] {row['实体名']} 完成")
            except Exception as e:
                done_count += 1
                print(f"[{done_count}/{total}] [✗] 线程执行异常：{e}")

    summary_df = pd.concat(
        [previous_results, pd.DataFrame(results)],
        ignore_index=True,
        sort=False,
    )

    preferred_cols = [
        "实体名", "实体类型", "实体路径", "起始行", "终止行", "intrusive_modification_type",
        "mod_category_major", "mod_category_minor", "major_category_reason", "minor_category_reason",
        "semantic_risk_level", "impact_coefficient", "sync_risk_level",
        "sync_strategy", "strategy_rule", "strategy_reason",
        "error"
    ]

    cols = [c for c in preferred_cols if c in summary_df.columns] + \
           [c for c in summary_df.columns if c not in preferred_cols]
    summary_df = summary_df[cols]

    summary_df.to_excel(summary_path, index=False)
    print(f"\n✅ summary.xlsx 已输出：{summary_path}")


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[✗] 错误：{e}")
        sys.exit(1)
