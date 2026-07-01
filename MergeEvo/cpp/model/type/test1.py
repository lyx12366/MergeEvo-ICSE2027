import argparse
import json
import sys
import time
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple, Set
import pandas as pd

FUNCTION_TYPES = {"Function", "Method", "CFunction", "CXXMethod"}
MACRO_TYPES = {"Macro", "Define", "Undef"}

STRUCT_TYPES = {"Struct", "CXXStruct"}
CLASS_TYPES = {"Class", "CXXRecord"}
FIELD_TYPES = {"Field", "ClassField", "Member", "MemberField"}

PARAM_REL_CATS_ALL = [
    ,
    ,
    ,
    ,
]

PARAM_DEFINE_COMPARE_CATS = {"Parameter", "Parameter Use"}

VAR_REL_CATS = {"Reads", "Writes", "Sets", "Defines"}

OUT_COLS = [
    , "entity_type", "file", "start", "end",
    , "intrusive_types", "audit_rules"
]

def safe_str(x) -> str:
    if pd.isna(x) or x is None:
        return ""
    return str(x).strip()

def normalize_path(p: Any) -> str:
    if p is None:
        return ""
    return str(p).replace("\\", "/")

def parse_list_like(val) -> List[str]:
    if pd.isna(val) or val is None:
        return []
    s = str(val).strip()
    if not s:
        return []
    for sep in [",", ";"]:
        if sep in s:
            return [x.strip() for x in s.split(sep) if x.strip()]
    return [x.strip() for x in s.split() if x.strip()]

def to_int(v, default=0) -> int:
    try:
        return int(v)
    except Exception:
        return default

def fmt_lines(lines: List[int]) -> str:

    if not lines:
        return "无"

    uniq = sorted(set(int(x) for x in lines if str(x).strip().isdigit()))
    if not uniq:
        return "无"

    ranges = []
    start = prev = uniq[0]
    for num in uniq[1:]:
        if num == prev + 1:
            prev = num
        else:
            if start == prev:
                ranges.append(f"{start}")
            else:
                ranges.append(f"{start}-{prev}")
            start = prev = num

    if start == prev:
        ranges.append(f"{start}")
    else:
        ranges.append(f"{start}-{prev}")

    return ", ".join(ranges)

def load_entity_map(map_path: Path) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    if not map_path.exists():
        print(f"[Warning] entity_map.json 不存在: {map_path}")
        return {}, {}
    try:
        with open(map_path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return data.get("idmap_up", {}), data.get("idmap_down", {})
    except Exception as e:
        print(f"[Error] 读取 entity_map.json 失败: {e}")
        return {}, {}

def id2sig(id_str: Any, idmap: Dict[str, Dict[str, Any]]) -> Tuple[str, str, Any]:
    sid = str(id_str) if id_str is not None else ""
    ent = idmap.get(sid, {}) if sid else {}
    return (
        safe_str(ent.get("qualifiedName")),
        safe_str(ent.get("category")),
        ent.get("type"),
    )

def build_pair_index(json_path: Path):

    if not json_path.exists():
        return {}, {}, set()

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    pairs = []
    if isinstance(data, list):
        pairs = data
    elif isinstance(data, dict) and isinstance(data.get("pairs"), list):
        pairs = data["pairs"]

    by_id, by_key, idset = {}, {}, set()

    for p in pairs:
        down_ent = p.get("down_entity", {})
        did = down_ent.get("id")
        if did is not None:
            did = str(did)
            by_id[did] = p
            idset.add(did)

        key = (
            safe_str(p.get("entity_name") or down_ent.get("qualifiedName")),
            normalize_path(p.get("entity_path") or ""),
            safe_str(p.get("entity_type") or down_ent.get("category")),
            to_int(down_ent.get("startLine")),
            to_int(down_ent.get("endLine")),
        )
        by_key[key] = p

    return by_id, by_key, idset

class RuleContext:

    def __init__(self, row: pd.Series,
                 pair_by_id: Dict[str, Dict[str, Any]],
                 pair_by_key: Dict[Tuple[str, str, str, int, int], Dict[str, Any]],
                 full_df: pd.DataFrame,
                 idmap_up: Dict[str, Dict[str, Any]],
                 idmap_down: Dict[str, Dict[str, Any]]):
        self.row = row
        self.pair_by_id = pair_by_id
        self.pair_by_key = pair_by_key
        self.full_df = full_df
        self.idmap_up = idmap_up
        self.idmap_down = idmap_down

    def get_pair(self) -> Optional[Dict[str, Any]]:

        eid = safe_str(self.row.get("entity_id"))
        if eid and eid in self.pair_by_id:
            return self.pair_by_id[eid]
        name = safe_str(self.row.get("entity_name") or self.row.get("实体名"))
        path = normalize_path(self.row.get("file") or self.row.get("实体路径"))
        etype = safe_str(self.row.get("entity_type") or self.row.get("实体类型"))
        start = to_int(self.row.get("start") or self.row.get("起始行") or 0)
        end = to_int(self.row.get("end") or self.row.get("终止行") or 0)
        key = (name, path, etype, start, end)
        return self.pair_by_key.get(key)

class IntrusiveRule:

    label: str = "BaseRule"
    priority: int = 50

    def detect(self, ctx: RuleContext) -> Tuple[bool, str, str, int]:

        return False, self.label, "", self.priority

RULES: List[IntrusiveRule] = []

def register(rule_cls):
    RULES.append(rule_cls())
    return rule_cls

@register
class R10_MacroDefinition(IntrusiveRule):
    label = "Macro Definition"
    priority = 10

    def detect(self, ctx: RuleContext):
        et = safe_str(ctx.row.get("entity_type") or ctx.row.get("实体类型"))
        belong = safe_str(ctx.row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong) or et not in MACRO_TYPES:
            return False, self.label, "", self.priority
        s = to_int(ctx.row.get("start") or ctx.row.get("起始行"))
        e = to_int(ctx.row.get("end") or ctx.row.get("终止行"))
        return True, self.label, f"宏定义实体 (行号: {fmt_lines([s] if s == e else [s, e])})", self.priority

@register
class R20_ModifyStruct(IntrusiveRule):
    label = "Modify structural morphology"
    priority = 20

    def detect(self, ctx: RuleContext):
        et = safe_str(ctx.row.get("entity_type") or ctx.row.get("实体类型"))
        belong = safe_str(ctx.row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong) or et not in STRUCT_TYPES:
            return False, self.label, "", self.priority
        s = to_int(ctx.row.get("start") or ctx.row.get("起始行"))
        e = to_int(ctx.row.get("end") or ctx.row.get("终止行"))
        return True, self.label, f"结构体形态修改 (行号: {fmt_lines([s] if s == e else [s, e])})", self.priority

@register
class R30_FunctionBlock(IntrusiveRule):
    label = "Modify function block/add/delete"
    priority = 30

    def detect(self, ctx: RuleContext):
        et = safe_str(ctx.row.get("entity_type") or ctx.row.get("实体类型"))
        belong = safe_str(ctx.row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong) or et not in FUNCTION_TYPES:
            return False, self.label, "", self.priority

        added = [int(x) for x in parse_list_like(ctx.row.get("命中新增行")) if str(x).isdigit()]
        deleted = [int(x) for x in parse_list_like(ctx.row.get("命中删除行")) if str(x).isdigit()]

        if added and deleted:
            if set(added) == set(deleted):

                return True, "Modify Function block", f"函数体修改（新增与删除行一致） (行号: {fmt_lines(added)})", self.priority
            return True, "add/delete function block", f"函数体同时存在新增与删除行 (行号: 新增={fmt_lines(added)}; 删除={fmt_lines(deleted)})", self.priority
        elif added:
            return True, "add function block", f"函数体存在新增行 (行号: {fmt_lines(added)})", self.priority
        elif deleted:
            return True, "delete function block", f"函数体存在删除行 (行号: {fmt_lines(deleted)})", self.priority
        return False, self.label, "", self.priority

@register
class R40_ModifyParametersRelations(IntrusiveRule):

    label = "Modify parameters of method"
    priority = 40

    def detect(self, ctx: RuleContext):
        et = safe_str(ctx.row.get("entity_type") or ctx.row.get("实体类型"))
        belong = safe_str(ctx.row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong) or et not in FUNCTION_TYPES:
            return False, self.label, "", self.priority

        pair = ctx.get_pair()
        if not pair:
            return False, self.label, "", self.priority

        down_children = pair.get("down_children", []) or []
        up_children   = pair.get("up_children", []) or []

        def is_param(ent: Dict[str, Any]) -> bool:
            cat = safe_str(ent.get("category"))

            return ("parameter" in cat.lower())

        down_params = [c for c in down_children if is_param(c)]
        up_params   = [c for c in up_children if is_param(c)]

        def param_signature_list(params: List[Dict[str, Any]], idmap: Dict[str, Dict[str, Any]]):
            sigs = []
            for p in sorted(params, key=lambda x: int(x.get("parameterIndex", 0) or 0)):
                idx = int(p.get("parameterIndex", 0) or 0)
                name = safe_str(p.get("qualifiedName") or p.get("name"))

                t_sig = id2sig(p.get("type"), idmap)
                is_ptr = bool(p.get("isPointer")) if "isPointer" in p else None
                sigs.append((idx, name, t_sig[0], t_sig[1], t_sig[2], is_ptr))
            return sigs

        down_sigs = param_signature_list(down_params, ctx.idmap_down)
        up_sigs   = param_signature_list(up_params,   ctx.idmap_up)

        if down_sigs != up_sigs:

            lines = []
            fn_start = to_int(ctx.row.get("start") or ctx.row.get("起始行"))
            fn_end = to_int(ctx.row.get("end") or ctx.row.get("终止行"))
            for p in down_params:
                ln = p.get("startLine")
                if isinstance(ln, int) and fn_start and fn_end and fn_start <= ln <= fn_end:
                    lines.append(ln)
            if not lines:
                if fn_start:
                    lines.append(fn_start)

            return True, self.label, (

            ), self.priority

        return False, self.label, "", self.priority

@register
class R50_ModifyAccessibility(IntrusiveRule):
    label = "Modify accessibility"
    priority = 50

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong):
            return False, self.label, "", self.priority
        vis_down = safe_str(row.get("visibility") or row.get("access"))
        vis_up = safe_str(row.get("matched_visibility") or row.get("up_visibility"))
        if vis_down and vis_up and vis_down != vis_up:
            s = to_int(row.get("start") or row.get("起始行"))
            return True, self.label, f"visibility 差异：down='{vis_down}' vs up='{vis_up}' (行号: {fmt_lines([s])})", self.priority
        return False, self.label, "", self.priority

@register
class R52_ModifyModifiers(IntrusiveRule):
    label = "Modify modifiers"
    priority = 52

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        if ("intrusive" not in belong and "侵入" not in belong):
            return False, self.label, "", self.priority
        sc_down = safe_str(row.get("storageClass") or row.get("storage_class"))
        sc_up = safe_str(row.get("matched_storageClass") or row.get("up_storage_class"))
        if sc_down and sc_up and sc_down != sc_up:
            s = to_int(row.get("start") or row.get("起始行"))
            return True, self.label, f"storageClass 差异：down='{sc_down}' vs up='{sc_up}' (行号: {fmt_lines([s])})", self.priority
        return False, self.label, "", self.priority

    @register
    class R54_NewlyDefinedInnerClass(IntrusiveRule):
        label = "Newly defined Inner Class"
        priority = 54

        def detect(self, ctx: RuleContext):
            row = ctx.row
            belong = safe_str(row.get("belong")).lower()
            et = safe_str(row.get("entity_type") or row.get("实体类型"))
            if ("intrusive" not in belong and "侵入" not in belong) or et not in {"Class", "CXXRecord",
                                                                                  }:
                return False, self.label, "", self.priority

            cls_file = normalize_path(row.get("file") or row.get("实体路径"))
            s, e = to_int(row.get("start") or row.get("起始行")), to_int(row.get("end") or row.get("终止行"))
            if not cls_file or s <= 0 or e <= 0 or e < s:
                return False, self.label, "", self.priority

            df = ctx.full_df
            hits, lines = [], []
            for _, r in df.iterrows():
                r_belong = safe_str(r.get("belong")).lower()

                if "extensive" not in r_belong and "新增" not in r_belong:
                    continue
                r_type = safe_str(r.get("实体类型") or r.get("entity_type"))
                if r_type not in {"Class", "CXXRecord", "Class Template"}:
                    continue
                r_file = normalize_path(r.get("实体路径") or r.get("file"))
                if r_file != cls_file:
                    continue
                r_start = to_int(r.get("起始行") or r.get("start"))
                r_end = to_int(r.get("终止行") or r.get("end"))

                if s <= r_start <= e:
                    hits.append(safe_str(r.get("实体名") or r.get("entity_name")))
                    lines.append(r_start)

            if hits:
                return True, self.label, f"新增内部类：{', '.join(hits)} (行号: {fmt_lines(lines)})", self.priority
            return False, self.label, "", self.priority

@register
class R60_AddClassField(IntrusiveRule):

    label = "Add Class Field"
    priority = 60

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        et = safe_str(row.get("entity_type") or row.get("实体类型"))

        if ("intrusive" not in belong and "侵入" not in belong) or (et not in STRUCT_TYPES and et not in CLASS_TYPES):
            return False, self.label, "", self.priority

        cls_file = normalize_path(row.get("file") or row.get("实体路径"))
        s, e = to_int(row.get("start") or row.get("起始行")), to_int(row.get("end") or row.get("终止行"))
        if not cls_file or s <= 0 or e <= 0 or e < s:
            return False, self.label, "", self.priority

        df = ctx.full_df
        hits, lines = [], []
        for _, r in df.iterrows():
            f_belong = safe_str(r.get("belong")).lower()
            if "extensive" not in f_belong and "扩展" not in f_belong and "新增" not in f_belong:
                continue
            f_type = safe_str(r.get("entity_type") or r.get("实体类型"))
            if f_type not in FIELD_TYPES:
                continue
            f_file = normalize_path(r.get("file") or r.get("实体路径"))
            if f_file != cls_file:
                continue
            f_start = to_int(r.get("start") or r.get("起始行"))
            f_end = to_int(r.get("end") or r.get("终止行"))
            if s <= f_start <= e:
                hits.append(safe_str(r.get("entity_name") or r.get("实体名")))
                if f_start == f_end:
                    lines.append(f_start)
                else:
                    lines.extend([f_start, f_end])

        if hits:
            return True, self.label, f"新增字段：{', '.join(hits)} (行号: {fmt_lines(lines)})", self.priority
        return False, self.label, "", self.priority

@register
class R62_DeleteClassField(IntrusiveRule):

    label = "Delete Class Field"
    priority = 62

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        et = safe_str(row.get("entity_type") or row.get("实体类型"))
        if ("intrusive" not in belong and "侵入" not in belong) or (et not in STRUCT_TYPES and et not in CLASS_TYPES):
            return False, self.label, "", self.priority

        pair = ctx.get_pair()
        if not pair:
            return False, self.label, "", self.priority

        rels_down = pair.get("relations_down", []) or []
        rels_up = pair.get("relations_up", []) or []
        d_ent = pair.get("down_entity") or {}
        u_ent = pair.get("up_entity") or {}
        d_id = d_ent.get("id")
        u_id = u_ent.get("id")

        def declared_field_sigs(rels, self_id, idmap) -> Set[Tuple[str, str, Any]]:
            sigs = set()
            for r in rels:
                if r.get("category") != "Declares":
                    continue
                if self_id is not None and r.get("from") != self_id:
                    continue
                sigs.add(id2sig(r.get("to"), idmap))
            return sigs

        down_s = declared_field_sigs(rels_down, d_id, ctx.idmap_down)
        up_s = declared_field_sigs(rels_up, u_id, ctx.idmap_up)

        if up_s - down_s:
            return True, self.label, "上游声明字段多于下游 (行号: 无)", self.priority
        return False, self.label, "", self.priority

@register
class R65_NativeClassInheritsExtensiveBase(IntrusiveRule):

    label = "Native class inherits extensive base-class"
    priority = 65

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        et = safe_str(row.get("entity_type") or row.get("实体类型"))
        if ("intrusive" not in belong and "侵入" not in belong) or (et not in STRUCT_TYPES and et not in CLASS_TYPES):
            return False, self.label, "", self.priority

        pair = ctx.get_pair()
        if not pair:
            return False, self.label, "", self.priority

        rels_down = pair.get("relations_down", []) or []
        rels_up = pair.get("relations_up", []) or []
        d_ent = pair.get("down_entity") or {}
        u_ent = pair.get("up_entity") or {}
        d_id = d_ent.get("id")
        u_id = u_ent.get("id")

        def extend_sigs(rels, self_id, idmap):
            sigs, lines = set(), []
            for r in rels:
                if r.get("category") != "Extend":
                    continue
                if self_id is not None and r.get("from") != self_id:
                    continue
                sig = id2sig(r.get("to"), idmap)
                sigs.add(sig)
                loc = r.get("loc") or {}
                if isinstance(loc.get("line"), int):
                    lines.append(loc["line"])
            return sigs, lines

        down_s, d_lines = extend_sigs(rels_down, d_id, ctx.idmap_down)
        up_s, _ = extend_sigs(rels_up, u_id, ctx.idmap_up)

        added = down_s - up_s
        if added:
            return True, self.label, f"下游新增继承关系（Extend）数量：{len(added)} (行号: {fmt_lines(d_lines)})", self.priority
        return False, self.label, "", self.priority

    @register
    class R69_ModifyClassDefinitionBody(IntrusiveRule):

        label = "Modify class definition body"
        desc = "类定义体内容变化（如新增/删除方法）"
        priority = 69

        def detect(self, ctx: RuleContext):

            et = safe_str(ctx.row.get("entity_type") or ctx.row.get("实体类型"))
            belong = safe_str(ctx.row.get("belong")).lower()
            if ("intrusive" not in belong and "侵入" not in belong) or et not in {"Class", "Class Template",
                                                                                  }:
                return False, self.label, "", self.priority

            pair = ctx.get_pair()
            if not pair:
                return False, self.label, "", self.priority

            down_ent = pair.get("down_entity", {})
            up_ent = pair.get("up_entity", {})
            rels_down = pair.get("relations_down", []) or []
            rels_up = pair.get("relations_up", []) or []

            has_define_down = any(r.get("category") == "Define" for r in rels_down)
            has_define_up = any(r.get("category") == "Define" for r in rels_up)
            if not (has_define_down and has_define_up):
                return False, self.label, "", self.priority

            start_up = up_ent.get("startLine")
            end_up = up_ent.get("endLine")
            start_down = down_ent.get("startLine")
            end_down = down_ent.get("endLine")

            if not all(isinstance(x, int) for x in [start_up, end_up, start_down, end_down]):
                return False, self.label, "", self.priority

            diff_len = abs((end_down - start_down) - (end_up - start_up))
            diff_start = abs(start_down - start_up)
            diff_end = abs(end_down - end_up)

            if diff_len >= 3:
                return True, self.label, (

                ), self.priority
            if diff_start >= 3 or diff_end >= 3:
                return True, self.label, (

                ), self.priority

            return False, self.label, "", self.priority

@register
class R70_ModifyAttributeInMethod(IntrusiveRule):

    label = "Modify Attribute in Method"
    priority = 70

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        et = safe_str(row.get("entity_type") or row.get("实体类型"))
        if ("intrusive" not in belong and "侵入" not in belong) or et not in FUNCTION_TYPES:
            return False, self.label, "", self.priority

        pair = ctx.get_pair()
        if not pair:
            return False, self.label, "", self.priority

        d_ent = pair.get("down_entity") or {}
        u_ent = pair.get("up_entity") or {}
        d_id = d_ent.get("id")
        u_id = u_ent.get("id")
        rels_down = pair.get("relations_down", []) or []
        rels_up = pair.get("relations_up", []) or []

        def var_sig_side(rels, self_id, idmap):
            sig = set()
            obj = []
            for r in rels:
                cat = r.get("category")
                if cat not in VAR_REL_CATS:
                    continue
                if self_id is not None and r.get("from") != self_id:
                    continue
                to_sig = id2sig(r.get("to"), idmap)
                tup = (cat, to_sig[0], to_sig[1], to_sig[2])
                sig.add(tup)
                loc = r.get("loc") or {}
                if isinstance(loc.get("line"), int):
                    obj.append((tup, loc["line"]))
            return sig, obj

        down_sig, down_obj = var_sig_side(rels_down, d_id, ctx.idmap_down)
        up_sig, _ = var_sig_side(rels_up, u_id, ctx.idmap_up)

        added = down_sig - up_sig
        removed = up_sig - down_sig

        if added or removed:
            lines = [ln for (tup, ln) in down_obj if tup in added] or [ln for (tup, ln) in down_obj]
            return True, self.label, f"变量操作关系变化：+{len(added)}, -{len(removed)} (行号: {fmt_lines(lines)})", self.priority
        return False, self.label, "", self.priority

@register
class R72_ModifyCallCode(IntrusiveRule):

    label = "Modify Call Code"
    priority = 72

    def detect(self, ctx: RuleContext):
        row = ctx.row
        belong = safe_str(row.get("belong")).lower()
        et = safe_str(row.get("entity_type") or row.get("实体类型"))
        if ("intrusive" not in belong and "侵入" not in belong) or et not in FUNCTION_TYPES:
            return False, self.label, "", self.priority

        pair = ctx.get_pair()
        if not pair:
            return False, self.label, "", self.priority

        d_ent = pair.get("down_entity") or {}
        u_ent = pair.get("up_entity") or {}
        d_id = d_ent.get("id")
        u_id = u_ent.get("id")
        rels_down = pair.get("relations_down", []) or []
        rels_up = pair.get("relations_up", []) or []

        def call_side(rels, self_id, idmap):
            sigs, lines = set(), []
            for r in rels:
                if r.get("category") != "Calls":
                    continue
                if self_id is not None and r.get("from") != self_id:
                    continue
                to_sig = id2sig(r.get("to"), idmap)
                sigs.add((to_sig[0], to_sig[1], to_sig[2]))
                loc = r.get("loc") or {}
                if isinstance(loc.get("line"), int):
                    lines.append((to_sig, loc["line"]))
            return sigs, lines

        d_sig, d_lines = call_side(rels_down, d_id, ctx.idmap_down)
        u_sig, _ = call_side(rels_up, u_id, ctx.idmap_up)

        added = d_sig - u_sig
        removed = u_sig - d_sig

        if added or removed:
            lines = [ln for ((sig), ln) in d_lines if sig in added] or [ln for ((sig), ln) in d_lines]
            return True, self.label, f"函数自身调用关系变化：+{len(added)}, -{len(removed)} (行号: {fmt_lines(lines)})", self.priority
        return False, self.label, "", self.priority

def apply_rules(df: pd.DataFrame,
                pair_by_id: Dict[str, Dict[str, Any]],
                pair_by_key: Dict[Tuple[str, str, str, int, int], Dict[str, Any]],
                idmap_up: Dict[str, Dict[str, Any]],
                idmap_down: Dict[str, Dict[str, Any]]) -> pd.DataFrame:
    out_rows = []
    for _, row in df.iterrows():
        belong = safe_str(row.get("belong")).lower()

        if ("intrusive" not in belong and "侵入" not in belong):
            continue

        std_row = {
            : row.get("实体名") or row.get("entity_name"),
            : row.get("实体类型") or row.get("entity_type"),
            : row.get("实体路径") or row.get("file"),
            : row.get("起始行") or row.get("start"),
            : row.get("终止行") or row.get("end"),
            : row.get("belong"),
            : row.get("命中新增行"),
            : row.get("命中删除行"),
            : row.get("entity_id")
        }

        ctx = RuleContext(
            row=pd.Series(std_row),
            pair_by_id=pair_by_id,
            pair_by_key=pair_by_key,
            full_df=df,
            idmap_up=idmap_up,
            idmap_down=idmap_down
        )

        hits = []
        for rule in RULES:
            hit, label, reason, prio = rule.detect(ctx)
            if hit:
                hits.append((prio, label, reason))

        if not hits:
            out_rows.append({
                : std_row["entity_name"],
                : std_row["entity_type"],
                : std_row["file"],
                : std_row["start"],
                : std_row["end"],
                : std_row["belong"],
                : "",
                : ""
            })
            continue

        hits.sort(key=lambda x: x[0])
        seen, labels, reasons = set(), [], []
        for pr, lb, rs in hits:
            if lb in seen:
                continue
            seen.add(lb)
            labels.append(lb)
            reasons.append(f"[{lb}] {rs}")

        out_rows.append({
            : std_row["entity_name"],
            : std_row["entity_type"],
            : std_row["file"],
            : std_row["start"],
            : std_row["end"],
            : std_row["belong"],
            : "; ".join(labels),
            : " | ".join(reasons)
        })
    return pd.DataFrame(out_rows, columns=OUT_COLS)

def build_type_stats(out_df: pd.DataFrame) -> pd.DataFrame:
    def split_types(x):
        if pd.isna(x) or not str(x).strip():
            return []
        return [s.strip() for s in str(x).split(";") if s.strip()]

    stats_df = out_df.copy()
    stats_df["intrusive_type"] = stats_df["intrusive_types"].apply(split_types)
    stats_df = stats_df.explode("intrusive_type", ignore_index=False)
    stats_df["_cnt"] = 1
    type_stats = (
        stats_df.groupby("intrusive_type", dropna=False)["_cnt"]
        .sum()
        .reset_index()
        .rename(columns={"_cnt": "count"})
        .sort_values("count", ascending=False)
    )
    return type_stats

def main():
    parser = argparse.ArgumentParser(description="Intrusive-type recognizer (semantic compare to avoid cross-repo id mismatch)")
    parser.add_argument("belong_file", help="实体归属/差异 Excel 文件")
    parser.add_argument("match_file", help="匹配结果 Excel 文件（当前版本不强依赖）")
    parser.add_argument("pair_json_file", help="intrusive_pairs.json（含 relations）")
    parser.add_argument("entity_map_json", help="entity_map.json（由 build_entity_map.py 生成，含 idmap_up/down）")
    parser.add_argument("output_excel_file", help="输出 Excel 文件路径")
    args = parser.parse_args()

    belong_path = Path(args.belong_file)
    pair_path = Path(args.pair_json_file)
    map_path = Path(args.entity_map_json)
    out_path = Path(args.output_excel_file)

    if not belong_path.exists():
        print(f"[Error] belong_file 不存在: {belong_path}")
        sys.exit(2)

    try:
        df = pd.read_excel(belong_path)
    except Exception as e:
        print(f"[Error] 读取 belong_file 失败: {e}")
        sys.exit(3)

    t0 = time.time()

    pair_by_id, pair_by_key, _ = build_pair_index(pair_path)
    idmap_up, idmap_down = load_entity_map(map_path)

    out_df = apply_rules(df, pair_by_id, pair_by_key, idmap_up, idmap_down)
    type_stats = build_type_stats(out_df)

    with pd.ExcelWriter(out_path, engine="openpyxl") as writer:
        out_df.to_excel(writer, index=False, sheet_name="intrusive_types")
        type_stats.to_excel(writer, index=False, sheet_name="type_stats")

    if not type_stats.empty:
        total = int(type_stats["count"].sum())
        print("\n====== 侵入式类型统计 ======")
        for _, r in type_stats.iterrows():
            name = safe_str(r["intrusive_type"])
            cnt = int(r["count"])
            perc = (cnt / total * 100) if total else 0.0
            print(f"{name:<40} {cnt:>5d} ({perc:5.1f}%)")
        print(f"----------------------------------------")
        print(f"总计: {total} 条侵入式类型识别结果")

    print(f"\n[✓] 输出完成: {out_path}  |  运行耗时: {time.time() - t0:.2f} 秒")

if __name__ == "__main__":
    main()
