#!/usr/bin/env python3

import argparse
import io
import json
from pathlib import Path
from typing import Dict, Optional, Tuple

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


def iter_variables_with_encoding(json_path: Path, encoding: str):
    if ijson is None:
        raise RuntimeError("缺少依赖 ijson。请先执行: pip install ijson")

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding=encoding, errors="strict")
        for item in ijson.items(text, "variables.item"):
            yield item


def build_idmap(json_path: Path) -> Tuple[Dict[str, Dict], str]:
    last_err: Optional[Exception] = None

    for encoding in ["utf-8", "gb18030"]:
        try:
            idmap: Dict[str, Dict] = {}
            file_path_to_id: Dict[str, int] = {}

            for ent in iter_variables_with_encoding(json_path, encoding):
                if ent.get("category") == "File" and isinstance(ent.get("id"), int):
                    fpath = normalize_path(ent.get("File") or ent.get("qualifiedName") or "")
                    if fpath:
                        file_path_to_id.setdefault(fpath, ent["id"])

            for ent in iter_variables_with_encoding(json_path, encoding):
                eid = ent.get("id")
                if eid is None:
                    continue

                entity_file = ent.get("entityFile")
                if entity_file is None:
                    fpath = normalize_path(ent.get("File") or "")
                    entity_file = file_path_to_id.get(fpath)

                qualified_file = normalize_path(
                    ent.get("qualifiedFile")
                    or ent.get("File")
                    or ent.get("qualifiedName")
                    or ""
                )

                start_line, end_line = extract_line_range(ent)

                idmap[str(eid)] = {
                    "qualifiedName": ent.get("qualifiedName") or ent.get("name"),
                    "category": ent.get("category"),
                    "type": ent.get("type") or ent.get("rawType"),
                    "entityFile": entity_file,
                    "qualifiedFile": qualified_file,
                    "startLine": start_line,
                    "endLine": end_line,
                    "name": ent.get("name"),
                }

            return idmap, encoding
        except Exception as e:
            last_err = e
            print(f"[Warn] {json_path.name} 使用编码 {encoding} 解析失败，继续尝试。原因: {type(e).__name__}: {e}")

    raise RuntimeError(
        f"无法解析 JSON: {json_path}。已尝试 utf-8, gb18030。"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def main():
    parser = argparse.ArgumentParser(description="Build entity map for upstream/downstream Java repos")
    parser.add_argument("up_json", help="上游 Java 实体 JSON")
    parser.add_argument("down_json", help="下游 Java 实体 JSON")
    parser.add_argument("output_json", help="输出 entity_map.json")
    args = parser.parse_args()

    up_path = Path(args.up_json)
    down_path = Path(args.down_json)
    out_path = Path(args.output_json)

    print(f"[Info] 加载上游实体: {up_path}")
    idmap_up, up_enc = build_idmap(up_path)
    print(f"[Info] 上游编码: {up_enc}")

    print(f"[Info] 加载下游实体: {down_path}")
    idmap_down, down_enc = build_idmap(down_path)
    print(f"[Info] 下游编码: {down_enc}")

    out_data = {"idmap_up": idmap_up, "idmap_down": idmap_down}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(out_data, f, ensure_ascii=False, indent=2)

    print(f"[✓] 映射表生成完成: {out_path}")
    print(f"上游实体数: {len(idmap_up)}, 下游实体数: {len(idmap_down)}")


if __name__ == "__main__":
    main()
