import argparse
from pathlib import Path
import pandas as pd
import sys
import requests
import os
import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from difflib import SequenceMatcher
from typing import Dict, List, Tuple, Optional

DEEPSEEK_KEY = os.environ.get("DEEPSEEK_API_KEY")

def call_llm(prompt: str) -> str:

    if not DEEPSEEK_KEY:
        raise RuntimeError("环境变量 DEEPSEEK_API_KEY 未设置")

    url = "https://api.deepseek.com/v1/chat/completions"

    headers = {
        : "application/json",
        : f"Bearer {DEEPSEEK_KEY}",
    }

    payload = {
        : "deepseek-chat",
        : [
            {"role": "user", "content": prompt}
        ],
        : 0.2,
        : 7000,
    }

    resp = requests.post(
        url,
        headers=headers,
        data=json.dumps(payload),
        timeout=180
    )
    resp.raise_for_status()

    data = resp.json()
    try:
        return data["choices"][0]["message"]["content"].strip()
    except Exception as e:
        raise RuntimeError(f"模型返回格式异常: {e}, 原始响应: {data}")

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
        : "实体名",
        : "实体类型",
        : "实体路径",
        : "起始行",
        : "终止行",
        : "matched_id",
        : "matched_file",
        : "matched_start",
        : "matched_end",
        : "match_fail_reason",
    }
    return df.rename(columns=mapping)

def unify_types_cols(df: pd.DataFrame) -> pd.DataFrame:

    mapping = {
        : "实体名",
        : "实体类型",
        : "实体路径",
        : "起始行",
        : "终止行",
        : "belong",
        : "intrusive_types",
        : "audit_rules",
    }
    return df.rename(columns=mapping)

def unify_influence_cols(df: pd.DataFrame) -> pd.DataFrame:

    mapping = {
        : "实体名",
        : "实体类型",
        : "实体路径",
        : "起始行",
        : "终止行",
        : "enhanced_change_impact_score",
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

def row_first(row: pd.Series, *names, default=""):

    for name in names:
        if name not in row.index:
            continue
        value = row[name]
        if isinstance(value, pd.Series):
            for item in value.tolist():
                if not pd.isna(item) and str(item).strip() != "":
                    return item
            continue
        if not pd.isna(value) and str(value).strip() != "":
            return value
    return default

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

_TARGET_FILE_NAME_INDEX: Dict[str, List[Tuple[int, str, str]]] = {}
_TARGET_ENTITY_INDEX: Dict[Tuple[str, int], List[Dict]] = {}
_FILE_LINE_RANGE_CACHE: Dict[str, Tuple[int, int]] = {}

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

    source_path = normalize_path(str(row_first(
        row, "u0_file", "u0_file_from_match", "matched_file", "实体路径"
    )))
    source_type = normalize_category(str(row.get("实体类型", "")))
    source_name = str(row.get("实体名", ""))
    source_start = safe_int(row_first(row, "u0_start", "u0_start_from_match", "matched_start", "起始行"))
    source_end = safe_int(row_first(row, "u0_end", "u0_end_from_match", "matched_end", "终止行"))

    if not source_path or source_start <= 0 or source_end <= 0:
        return {
            : None,
            : None,
            : None,
            : "invalid_u0_anchor",
        }

    target_file_id, target_file_path = get_most_similar_file(source_path)
    if not target_file_id:
        return {
            : None,
            : None,
            : None,
            : "no_file_match",
        }

    key = (source_type, target_file_id)
    candidates_src = _TARGET_ENTITY_INDEX.get(key, [])

    candidates = [
        ent for ent in candidates_src
        if is_name_similar(str(ent.get("qualifiedName", "")), source_name)
    ]

    if not candidates:
        return {
            : None,
            : None,
            : None,
            : "no_candidate",
        }

    if len(candidates) == 1:
        ent = candidates[0]
        return {
            : up_new_file_map.get(ent.get("entityFile")),
            : ent.get("startLine"),
            : ent.get("endLine"),
            : None,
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
            : up_new_file_map.get(ent.get("entityFile")),
            : ent.get("startLine"),
            : ent.get("endLine"),
            : None,
        }
    except Exception as e:
        return {
            : None,
            : None,
            : None,
            : f"exception:{e}",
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

def crop_to_entity_body(code_text: str, entity_name: str) -> str:

    code_text = extract_code_block(code_text or "").strip()

    if not code_text:
        return ""

    lines = code_text.splitlines()
    short_name = str(entity_name).split("::")[-1].strip()
    candidates = [str(entity_name).strip(), short_name]

    start_idx = None
    for i, line in enumerate(lines):
        for token in candidates:
            if token and token in line:
                start_idx = i
                break
        if start_idx is not None:
            break

    if start_idx is not None:
        code_text = "\n".join(lines[start_idx:]).rstrip()

    return code_text.strip()

def parse_model_output(txt: str) -> dict:

    sync_strategy = extract_field(r"同步升级策略：(.+)", txt)
    big = extract_field(r"代码修改模式-大类：(.+)", txt)
    sub = extract_field(r"代码修改模式-二级子类：(.+)", txt)

    semantic_lvl = extract_field(r"语义变更风险分级：([A-D])", txt)
    sync_risk = extract_field(r"同步升级变更风险分级：([SABCDE])", txt)

    big_reason = extract_field(r"分类原因（大类 \+ 子类）：[^\n]*\n- .+?：(.+)", txt)
    sub_reason = extract_field(r"分类原因（大类 \+ 子类）：[^\n]*\n- .+?\n- .+?：(.+)", txt)

    rule_used = extract_field(r"策略判别规则：(.+)", txt)
    rule_reason = extract_field(r"策略判别理由：(.+)", txt)
    return {
        : sync_strategy,
        : rule_used,
        : rule_reason,
        : big,
        : sub,
        : semantic_lvl,
        : sync_risk,
        : big_reason,
        : sub_reason,
    }

PROMPT_TEMPLATE = """
你是一名长期参与大型软件体系中“上游—下游依赖关系演进”的侵入式修改审计专家，负责根据上下游源码差异对实体进行侵入式修改分析与同步升级风险评估。请基于给定的上下游代码片段，
按照严格固定的 txt 模板格式，完成侵入式修改审计。

⚠️ 必须遵守的规则：
1. “侵入式类型”来自输入，不允许修改，不允许重新推断。

【侵入式修改类型及含义说明】（供你理解变更性质）
1) Modify accessibility：修改原生实体（类/方法/字段等）的访问权限（如 public/protected/private）。
2) Modify modifiers：修改原生实体的修饰符（如 static/const/final/virtual 等）。
3) Newly defined Inner Class：在原生类中新增内部类或伴生类。
4) Add Class field：在原生类中新增字段。
5) Modify parameters of method：修改原生方法的参数列表（数量、类型、顺序或默认值）。
6) Native class inherits extensive base-class：原生类新增继承一个伴生（下游）基类。
7) Remove Class Field：删除原生类中的字段。
8) Modify Attribute in Method：修改原生方法内部变量相关的语句（赋值、计算、条件判断等）。
9) Modify Call Code：修改原生方法内部的函数调用语句（新增/删除/替换调用）。
10) Add Function block：在原生方法内部新增代码块或逻辑分支。
11) Delete Function block：在原生方法内部删除原有代码块或逻辑分支。
12) Macro Definition：宏定义相关修改（新增/删除/修改宏或条件编译逻辑）。
13) Modify structural morphology：结构体（struct）相关修改，如新增/删除字段或调整布局。

当前实体的静态识别侵入式修改类型为：
- {intrusive_type}

2. “代码修改模式-大类 / 二级子类”必须从以下分类中选择（不得创造新分类，且二级子类后面括号（）中的内容是该类别的解释，是提供给你用来辅助分类的信息，不显示在最终结果里）：

【完善性修改（Perfective）】
- 新功能增加（扩展现有系统能力，引入新功能或新模块）
- 性能优化（通过改进算法、数据结构或资源使用方式以提升系统运行效率）
- 整洁代码/重构（细粒度的改善结构、可读性、模块化，无业务逻辑变更）
- 文档改进（改善注释、README、设计文档等）
- 测试增强（新增或改进测试以提高覆盖率和质量保障）

【预防性修改（Preventive）】
- 潜在缺陷修复（消除尚未触发但已识别的潜在问题）
- 结构改进（改善架构、依赖、模块耦合，防止未来维护困难）
- 编码规范/风格调整（统一格式、命名和代码风格，防止未来bug/可读性问题）

【纠正性修改（Corrective）】
- Bug修复（修复已出现或已确认的功能性错误、崩溃、逻辑漏洞）
- 异常处理修正（改善或补充异常捕获逻辑、容错逻辑）

【适应性修改（Adaptive）】
- 环境适配（修改代码以适应外部运行环境、平台或API的变化）
- 依赖库/框架升级（更新外部依赖以适应新版本兼容性或安全要求）
- 部署/架构调整（为适配新的部署方式、容器化环境、云平台等进行调整（配置文件相关））

3. 语义变更风险分级必须只输出：A / B / C / D
并按以下定义（用于后续升级决策）：

A级（关键高风险 / 必须人工干预）
--------------------------------
定义：
- 改动直接影响核心业务路径、全局关键资源管理或跨模块/跨进程协议。
- 典型情况包括但不限于：
  - 修改对外或跨模块接口的参数列表、返回类型、错误码约定；
  - 修改资源生命周期管理（内存分配/释放、句柄/FD 管理、线程/事件循环等）的关键逻辑；
  - 涉及并发控制、锁粒度、原子操作、顺序一致性等核心线程安全逻辑；
  - 影响底层协议、二进制结构布局（如关键 struct 变更）导致兼容性风险。

升级时要求：
- 必须人工确认，且需要架构师或资深工程师参与评审；
- 必须设计专门的迁移 / 兼容方案，不能简单复制下游修改；
- 必须有针对性的回归测试和压力/稳定性测试；
- 禁止“纯自动迁移”，工具只能作为辅助，最终决策依赖人工判断。

适用提示（非硬规则）：
- 如果侵入式修改类型涉及：Modify parameters of method、Modify structural morphology 或严重改变调用协议时，优先考虑 A 级。

B级（高风险 / 强烈建议人工确认）
--------------------------------
定义：
- 改动会显著影响重要功能行为或系统特性，但对整体存活性和底层协议的影响略低于A级。
- 典型情况包括但不限于：
  - 在重要业务逻辑中新增/删除较大逻辑块（Add/Delete Function block）；
  - 修改关键方法内部的变量/调用逻辑（Modify Attribute in Method、Modify Call Code）；
  - 对类增加重要字段（Add Class Field）或删除字段（Remove Class Field），但影响范围相对局部；
  - 通过宏（Macro Definition）在特定配置下改变行为，但只影响部分场景。

升级时要求：
- 必须人工 Review，以确认行为变化是预期的；
- 需要有针对性的功能回归测试（至少覆盖受影响模块的关键用例）；
- 可以使用工具进行半自动迁移，但必须由人工对差异结果进行核查和确认。

适用提示（非硬规则）：
- 当修改影响的是“重要但非全局核心”的功能路径，或对性能/时序有明显潜在影响时，可考虑 B 级。

C级（中等风险 / 建议抽样人工确认）
-----------------------------------
定义：
- 改动主要是功能增强、可观测性提升或局部实现调整，对核心接口协议和全局假设影响有限。
- 典型情况包括但不限于：
  - 在方法或类中新增少量逻辑块（Add Function block），主要是统计、日志或可选增强功能；
  - 对方法内部语句（Modify Attribute in Method）做有限调整，但不改变主要业务分支；
  - 新增类字段（Add Class Field）仅用于内部缓存或统计，不影响对外数据结构；
  - 部分宏控制逻辑仅用于开关额外特性，而不是核心路径。

升级时要求：
- 建议进行抽样人工 Review，重点关注兼容性与边界条件；
- 需要至少进行冒烟测试或小范围回归验证；
- 可以以自动迁移为主，人工对高关注实体进行重点检查。

适用提示（非硬规则）：
- 当修改更多是“增强”和“局部优化”，且对对外协议/ABI 几乎无影响时，倾向于 C 级。

D级（低风险 / 可自动迁移）
---------------------------
定义：
- 改动基本不改变功能行为，对系统仅有可维护性、可读性或观测性方面的轻微影响。
- 典型情况包括但不限于：
  - 纯日志、注释、命名调整等；
  - 等价的重构（如拆分函数、提取公共代码），在语义上与原实现明显等价；
  - 轻量的访问控制或修饰符调整（Modify accessibility / Modify modifiers），但明确不改变对外可见行为和调用方集合；
  - 删除明显未使用的字段或代码，在静态/动态上均无引用。

升级时要求：
- 可以默认自动迁移，只需保证编译通过和基本冒烟测试；
- 一般不强制要求人工 Review，除非改动集中在敏感模块。

适用提示（非硬规则）：
- 当修改更多是“整理代码”、“清理死代码”、“增加日志”等维护性工作时，优先考虑 D 级。

请避免所有情况都集中在同一等级，应根据真实影响范围和升级成本做出区分。

4. 【变更影响范围系数】与【同步升级变更风险分级】说明：

- 变更影响范围系数（0~1）：{impact_coeff}
  含义：该实体变更在逻辑传播 + 历史共变上体现出的影响范围强弱，值越大影响范围越广。

- 同步升级变更风险分级（S/A/B/C/D/E）：
  这是最终用于升级决策的风险等级，你需要【在完成语义变更风险分级后】按以下规则自行计算并输出：

  计算规则（必须严格遵守）：
  - 若变更影响范围系数 > 2/3：语义风险等级上调一级
      A → S, B → A, C → B, D → C
  - 若变更影响范围系数 < 1/3：语义风险等级下降一级
      A → B, B → C, C → D, D → E

  - 若介于 [1/3, 2/3]：等级保持不变

  等级含义：
  S：语义变更风险高且影响范围极广（最高风险）
  A：高风险
  B：中高风险
  C：中等风险
  D：低风险
  E：极低风险

策略输出规则（必须遵守，三选一：建议保留下游侵入式修改代码 / 建议保留上游原生代码 / 建议上下游代码结合）：
- 规则一：若同步升级变更风险分级为 S 或 A：策略倾向于“建议保留下游侵入式修改代码”
- 若同步升级变更风险分级为 B/C/D/E：由你分析判断给出策略（可在两者中选其一）：
  - 规则二：若语义风险极低但影响范围广：倾向“建议保留上游原生代码”
  - 规则三：若语义风险高但影响范围窄：倾向“建议保留下游侵入式修改代码”
  - 规则四：若只有新增代码或只有删除代码，则建议不要被判定为“建议上下游代码结合”
  - 规则五：若下游代码对上游代码进行了修改（不是单纯新增代码或删除代码），且上游代码与下游修改后的代码逻辑不冲突且互补,上下游代码结合后更有利于同步升级：倾向“建议上下游代码结合”
  - 规则六：具体情况最终还是由大模型综合判断，给出最最优解。

5. 输出格式必须与以下 txt 模板完全一致（包括所有分割线与模块标题）。
输出必须严格替换以下字段：
- 实体名：{entity_name}
- 实体类型：{entity_type}
- 实体路径：{entity_path}
- 起始行：{start}
- 终止行：{end}
- 侵入式类型：{intrusive_type}
- 变更影响范围系数：{impact_coeff}
- 上游代码片段：{up_code}
- 下游代码片段：{down_code}

6. 输出不得包含解释、思考步骤、额外说明，只能输出最终 txt。

以下为必须生成的最终格式：

实体名：{entity_name}
实体类型：{entity_type}
实体路径：{entity_path}
起始行：{start}
终止行：{end}
侵入式修改类型：{intrusive_type}
代码修改模式-大类：<由模型判断，格式如：完善性维护（Perfective）>
代码修改模式-二级子类：<模型判定的二级子类>
语义变更风险分级：<A/B/C/D>
变更影响范围系数：{impact_coeff}
同步升级变更风险分级：<你按规则计算后的 S/A/B/C/D/E>
同步升级策略：<必须输出三选一：建议保留下游侵入式修改代码 / 建议保留上游原生代码 / 建议上下游代码结合 >
策略判别规则：<必须输出 规则一 / 规则二 / 规则三 / 规则四 / 规则五之一>
策略判别理由：<一句话或几句话说明为什么用该规则得到该策略>

────────────────────────────────────────────────────────────────────────────

【实体功能与变更语义分析】

实体功能：
（模型根据上游代码总结该实体的原始功能）

变更语义分析：
下游相较上游的变化包括：
1. （模型总结）
2. （模型总结）
3. （条数不固定，根据实际情况生成）

分类原因（大类 + 子类）：
- <大类中文（英文）>：说明理由，解释变更属于该大类的原因
- <子类中文>：说明理由，解释改变更属于该大类中的子类的原因

────────────────────────────────────────────────────────────────────────────

【同步升级风险评估】
（模型输出 3–6 条风险评估要点）

────────────────────────────────────────────────────────────────────────────

【风险等级定义】
语义变更风险分级（A/B/C/D）：用于描述“修改语义本身”的风险等级（定义同上）。
同步升级变更风险分级（S/A/B/C/D/E）：综合语义风险与影响范围后的最终等级：
S: 语义变更风险大且影响范围广
A: 高风险（语义风险或影响范围偏高）
B: 中高风险
C: 中风险
D: 低风险
E: 语义风险低且影响范围很小

────────────────────────────────────────────────────────────────────────────

【建议的同步升级策略（上游升级时如何处理下游修改）】

同步升级策略：<必须输出三选一：建议保留下游侵入式修改代码 / 建议保留上游原生代码 / 建议上下游代码结合 >
理由：<模型分析理由>

如何在升级后继续保留：
1. （模型给出的迁移策略）
2. （模型给出的迁移策略）
3. （条数不固定，按需要生成）

────────────────────────────────────────────────────────────────────────────

【总结输出】
维护大类：<Perfective / Preventive / Corrective / Adaptive>
维护子类：<模型选定的子类中文>
侵入式类型：{intrusive_type}
语义变更风险分级：<A/B/C/D>
变更影响范围系数：{impact_coeff}
同步升级变更风险分级：<S/A/B/C/D/E>
同步升级策略：<三选一>
判定结论：<一句话简短总结>
"""

RESOLUTION_PROMPT_TEMPLATE = """
你是一名大型软件同步升级与代码冲突消解专家。

当前场景不是普通二选一合并，而是：
- 已有旧上游版本代码（U0）
- 已有当前下游版本代码（D0）
- 现在上游演进到了新版本代码（U1）
- 并且我们已经确定了该实体的“同步升级策略”

你的任务是：
在“引入上游新版本代码(U1)”这一升级场景下，
严格依据给定的“同步升级策略”，综合旧上游(U0)、下游(D0)、新上游(U1)三版本实体代码，
生成该实体最终的“解冲突代码”。

必须严格遵守以下规则：
1. 你必须严格依据“同步升级策略”生成代码：
   - 若策略是“建议保留下游侵入式修改代码”，则以下游代码(D0)为主生成最终代码，同时参考新上游(U1)进行必要兼容；
   - 若策略是“建议保留上游原生代码”，则以上游新版本代码(U1)为主生成最终代码，必要时仅保留少量不可缺失的下游兼容内容；
   - 若策略是“建议上下游代码结合”，则你必须融合下游代码(D0)与上游新版本代码(U1)，并参考旧上游(U0)理解原始语义，输出一个更合理的最终版本。
2. 输出内容必须是“最终解冲突代码本身”，不要输出解释、不要输出分析、不要输出标题。
3. 输出必须尽量从该实体定义的第一行开始，不得包含该实体前面的其它代码。
4. 优先输出完整的实体级代码（函数/结构体/类字段相关片段等）。
5. 如果上下文不足，也要基于当前片段尽可能生成可落地的合理代码。
6. 请尽量保持语言风格、命名风格与输入代码一致。
7. 允许使用 markdown 代码块包裹；如果使用，代码块中只放代码。

输入信息如下：
实体名：{entity_name}
实体类型：{entity_type}
实体路径：{entity_path}
起始行：{start}
终止行：{end}
侵入式修改类型：{intrusive_type}
同步升级策略：{sync_strategy}

旧上游版本代码（U0）：
{old_up_code}

当前下游版本代码（D0）：
{down_code}

新上游版本代码（U1）：
{new_up_code}
"""

def build_prompt(row, up_repo: Path, down_repo: Path) -> str:
    entity_name = row["实体名"]
    entity_type = row["实体类型"]
    rel = str(row["实体路径"]).replace("\\", "/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])
    intrusive_type = row["intrusive_types"]

    impact_coeff = safe_float(row.get("变更影响范围系数", 0.0), 0.0)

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

    old_up_rel = normalize_path(str(row_first(
        row, "u0_file", "u0_file_from_match", "matched_file", default=rel
    )))
    old_up_start = safe_int(row_first(row, "u0_start", "u0_start_from_match", "matched_start", default=start))
    old_up_end = safe_int(row_first(row, "u0_end", "u0_end_from_match", "matched_end", default=end))
    old_up_file = safe_join_repo_path(up_repo, old_up_rel).resolve()
    old_up_code = read_lines(old_up_file, old_up_start, old_up_end, pad=0)

    new_up_rel = normalize_path(str(row_first(row, "u1_file", default=rel)))
    new_up_start = safe_int(row_first(row, "u1_start", default=start))
    new_up_end = safe_int(row_first(row, "u1_end", default=end))
    new_up_file = safe_join_repo_path(up_new_repo, new_up_rel).resolve()
    new_up_code = read_lines(new_up_file, new_up_start, new_up_end, pad=0)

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
    )

def process_one(row, up_repo, down_repo, up_new_repo, out_root):

    name = str(row["实体名"])
    rel_path = str(row["实体路径"]).replace("\\", "/").rstrip("/")
    start = safe_int(row["起始行"])
    end = safe_int(row["终止行"])

    prompt = build_prompt(row, up_repo, down_repo)

    try:
        txt = call_llm(prompt)
    except Exception as e:
        return {"实体名": name, "错误": str(e)}

    parsed = parse_model_output(txt)

    impact = safe_float(row.get("变更影响范围系数", 0.0), 0.0)

    semantic_lvl = str(parsed.get("语义变更风险分级", "")).strip().upper()
    model_sync = str(parsed.get("同步升级变更风险分级", "")).strip().upper()
    if model_sync == "" and semantic_lvl in {"A", "B", "C", "D"}:
        model_sync = compute_sync_risk(semantic_lvl, impact)
        parsed["同步升级变更风险分级"] = model_sync

    sync_strategy = str(parsed.get("同步升级策略", "")).strip()
    resolution_code = ""
    try:
        resolution_prompt = build_resolution_prompt(
            row, up_repo, down_repo, up_new_repo, sync_strategy
        )
        resolution_raw = call_llm(resolution_prompt)
        resolution_code = crop_to_entity_body(resolution_raw, name)
    except Exception as e:

        print(f"[WARN] 解冲突代码生成失败: {name} | {type(e).__name__}: {e}")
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

    return {
        : name,
        : row["实体类型"],
        : rel_path,
        : start,
        : end,
        : row["intrusive_types"],

        : str(parsed.get("代码修改模式-大类", "")).strip(),
        : str(parsed.get("代码修改模式-二级子类", "")).strip(),
        : str(parsed.get("大类原因", "")).strip(),
        : str(parsed.get("子类原因", "")).strip(),

        : str(parsed.get("语义变更风险分级", "")).strip(),
        : impact,
        : model_sync,
        : str(parsed.get("同步升级策略", "")).strip(),
        : str(parsed.get("策略判别规则", "")).strip(),
        : str(parsed.get("策略判别理由", "")).strip(),

        : "",
    }

def main():
    parser = argparse.ArgumentParser(description="Belong-Intrusive Audit 自动审计脚本（三版本解冲突版）")
    parser.add_argument("match_file")
    parser.add_argument("intrusive_file")
    parser.add_argument("influence_file")
    parser.add_argument("up_repo")
    parser.add_argument("down_repo")
    parser.add_argument("output_root")
    parser.add_argument("up_new_repo")
    parser.add_argument("up_new_json")
    parser.add_argument("--workers", type=int, default=10, help="并发线程数")
    args = parser.parse_args()

    match_df = unify_match_cols(read_table(Path(args.match_file)))
    intrusive_df = unify_types_cols(read_table(Path(args.intrusive_file)))
    influ_df = unify_influence_cols(read_table(Path(args.influence_file)))

    if "belong" not in intrusive_df.columns:
        raise ValueError("intrusive_file 缺少 belong 列")
    intrusive_df = intrusive_df[
        intrusive_df["belong"].astype(str).str.contains("intrusive", case=False, na=False)
    ]

    keys = ["实体名", "实体路径", "起始行", "终止行"]

    df = pd.merge(match_df, intrusive_df, on=keys, how="inner")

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
    df["变更影响范围系数"] = df["enhanced_change_impact_score"].fillna(0.0).astype(float)

    if df.empty:
        print("没有匹配到可分析的 intrusive 实体")
        return

    up_repo = Path(args.up_repo)
    down_repo = Path(args.down_repo)
    up_new_repo = Path(args.up_new_repo)
    out_root = Path(args.output_root)
    out_root.mkdir(parents=True, exist_ok=True)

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

                if res.get("错误"):
                    print(f"[✗] {row['实体名']} 失败：{res['错误']}")
                else:
                    print(f"[✓] {row['实体名']} 完成")
            except Exception as e:
                print(f"[✗] 线程执行异常：{e}")

    summary_df = pd.DataFrame(results)

    preferred_cols = [
        , "实体类型", "实体路径", "起始行", "终止行", "侵入式修改类型",
        , "代码修改模式-二级子类", "大类原因", "子类原因",
        , "变更影响范围系数", "同步升级变更风险分级",
        , "策略判别规则", "策略判别理由",

    ]

    cols = [c for c in preferred_cols if c in summary_df.columns] +           [c for c in summary_df.columns if c not in preferred_cols]
    summary_df = summary_df[cols]

    summary_path = out_root / "summary.xlsx"
    summary_df.to_excel(summary_path, index=False)
    print(f"\n✅ summary.xlsx 已输出：{summary_path}")

if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"[✗] 错误：{e}")
        sys.exit(1)
