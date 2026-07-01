import json
import argparse
from pathlib import Path

def load_entities(json_path):
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)
    entities = data.get("variables", [])
    idmap = {}
    for e in entities:
        eid = str(e.get("id"))
        if not eid:
            continue
        idmap[eid] = {
            : e.get("qualifiedName"),
            : e.get("category"),
            : e.get("type"),
            : e.get("entityFile"),
            : e.get("qualifiedFile", e.get("qualifiedName")),
        }
    return idmap

def main():
    parser = argparse.ArgumentParser(description="Build entity map for upstream/downstream repos")
    parser.add_argument("up_json", help="上游 ENRE 输出 JSON")
    parser.add_argument("down_json", help="下游 ENRE 输出 JSON")
    parser.add_argument("output_json", help="输出 entity_map.json")
    args = parser.parse_args()

    up_path, down_path, out_path = Path(args.up_json), Path(args.down_json), Path(args.output_json)

    print(f"[Info] 加载上游实体: {up_path}")
    idmap_up = load_entities(up_path)
    print(f"[Info] 加载下游实体: {down_path}")
    idmap_down = load_entities(down_path)

    out_data = {"idmap_up": idmap_up, "idmap_down": idmap_down}
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_data, f, ensure_ascii=False, indent=2)

    print(f"[✓] 映射表生成完成: {out_path}")
    print(f"上游实体数: {len(idmap_up)}, 下游实体数: {len(idmap_down)}")

if __name__ == "__main__":
    main()
