import json
import pandas as pd
import argparse
from pathlib import Path
from typing import List, Dict, Tuple, Any

def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if isinstance(path, str) else path

def _extract_entities_and_files(data: Any) -> Tuple[List[Dict], Dict[int, str]]:

    if isinstance(data, dict):
        if "variables" in data and isinstance(data["variables"], list):
            raw_list = data["variables"]
        elif "entities" in data and isinstance(data["entities"], list):
            raw_list = data["entities"]
        else:

            raw_list = None
            for v in data.values():
                if isinstance(v, list) and v and isinstance(v[0], dict) and "category" in v[0]:
                    raw_list = v
                    break
            if raw_list is None:
                raise ValueError("未找到实体列表（variables/entities）")
    elif isinstance(data, list):
        raw_list = data
    else:
        raise ValueError("实体 JSON 结构不支持")

    file_map: Dict[int, str] = {}
    entities: List[Dict] = []
    for ent in raw_list:
        if ent.get("category") == "File":
            file_map[ent["id"]] = normalize_path(ent.get("qualifiedName", ""))
        else:
            entities.append(ent)
    return entities, file_map

def load_entities_and_relations(json_path: Path) -> Tuple[List[Dict], Dict[int, str], List[Dict]]:

    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    entities, file_map = _extract_entities_and_files(data)

    relations: List[Dict] = []
    if isinstance(data, dict):

        for key in ("relations", "edges"):
            if key in data and isinstance(data[key], list):
                relations = data[key]
                break

        if not relations:
            for k, v in data.items():
                if isinstance(v, list) and v and isinstance(v[0], dict) and ("from" in v[0] or "to" in v[0]):
                    relations = v
                    break
    elif isinstance(data, list):

        relations = []

    return entities, file_map, relations

def find_entity(entities: List[Dict], name: str, start: int, end: int,
                path: str, file_map: Dict[int, str]) -> Dict:

    for ent in entities:
        ent_path = file_map.get(ent.get("entityFile"))
        if ent_path == path and ent.get("qualifiedName") == name           and ent.get("startLine") == start and ent.get("endLine") == end:
            return ent
    return {}

def find_children(entities: List[Dict], parent_id: int) -> List[Dict]:
    return [e for e in entities if e.get("parentID") == parent_id]

def collect_relations_for_entity(all_relations: List[Dict], ent_id: int) -> List[Dict]:

    if ent_id is None:
        return []
    out = []
    for r in all_relations:
        try:
            rf = r.get("from")
            rt = r.get("to")
            if rf == ent_id or rt == ent_id:
                out.append(r)
        except Exception:

            continue
    return out

def main(match_file: Path, down_json: Path, up_json: Path, output_json: Path):

    df = pd.read_excel(match_file)
    if "match_fail_reason" in df.columns:
        df = df[df["match_fail_reason"].isnull()]

    down_entities, down_file_map, down_relations = load_entities_and_relations(down_json)
    up_entities, up_file_map, up_relations = load_entities_and_relations(up_json)

    results = []

    for _, row in df.iterrows():

        name = str(row["实体名"])
        type_ = str(row["实体类型"])
        path = normalize_path(str(row["实体路径"]))
        start = int(row["起始行"])
        end = int(row["终止行"])

        matched_start = int(row.get("matched_start", start))
        matched_end = int(row.get("matched_end", end))
        matched_path = normalize_path(str(row.get("matched_file", path)))

        down_ent = find_entity(down_entities, name, start, end, path, down_file_map)
        up_ent = find_entity(up_entities, name, matched_start, matched_end, matched_path, up_file_map)

        if not down_ent or not up_ent:

            continue

        down_children = find_children(down_entities, down_ent["id"])
        up_children = find_children(up_entities, up_ent["id"])

        rels_down = collect_relations_for_entity(down_relations, down_ent["id"])
        rels_up = collect_relations_for_entity(up_relations, up_ent["id"])

        results.append({
            : name,
            : type_,
            : path,
            : down_ent,
            : down_children,
            : up_ent,
            : up_children,
            : rels_down,
            : rels_up
        })

    output_json.parent.mkdir(parents=True, exist_ok=True)
    with open(output_json, "w", encoding="utf-8") as f:
        json.dump(results, f, indent=2, ensure_ascii=False)

    print(f"[✓] 匹配结果已保存至：{output_json}（共 {len(results)} 条）")

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("match_file", type=Path, help="匹配结果的 Excel 文件路径")
    parser.add_argument("down_json", type=Path, help="下游实体 JSON 文件路径（含全局 relations）")
    parser.add_argument("up_json", type=Path, help="上游实体 JSON 文件路径（含全局 relations）")
    parser.add_argument("output_json", type=Path, help="输出结果 JSON 文件路径")
    args = parser.parse_args()

    main(args.match_file, args.down_json, args.up_json, args.output_json)
