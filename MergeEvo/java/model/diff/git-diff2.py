import argparse
import io
import os
import time
from typing import Dict, List, Optional, Tuple

import pandas as pd
from openpyxl import Workbook

try:
    import ijson
except ImportError:
    ijson = None


def normalize_path(path: str) -> str:
    return path.replace("\\", "/") if isinstance(path, str) else ""


def extract_entity_file_path(entity: Dict, files_map: Dict[int, str]) -> str:
    if entity.get("File"):
        return normalize_path(entity.get("File"))

    file_id = entity.get("entityFile")
    if file_id is not None and file_id in files_map:
        return normalize_path(files_map[file_id])

    return ""


def extract_line_range(entity: Dict) -> Tuple[Optional[int], Optional[int]]:
    start = entity.get("startLine")
    end = entity.get("endLine")

    if start is None or end is None:
        loc = entity.get("location") or {}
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


def iter_variables_stream(json_path: str):
    return iter_variables_stream_with_encoding(json_path, encoding="utf-8")


def iter_variables_stream_with_encoding(json_path: str, encoding: str):
    if ijson is None:
        raise RuntimeError(
            "缺少依赖 ijson。请先执行: pip install ijson"
        )

    with open(json_path, "rb") as raw:
        text = io.TextIOWrapper(raw, encoding=encoding, errors="strict")
        for item in ijson.items(text, "variables.item"):
            yield item


def build_files_map_stream(json_path: str) -> Tuple[Dict[int, str], int, str]:
    last_err: Optional[Exception] = None
    for encoding in ["utf-8", "gb18030"]:
        files_map: Dict[int, str] = {}
        entity_count = 0
        try:
            for item in iter_variables_stream_with_encoding(json_path, encoding=encoding):
                category = item.get("category")
                if category == "File":
                    file_path = item.get("File") or item.get("qualifiedName") or ""
                    if "id" in item:
                        files_map[item["id"]] = normalize_path(file_path)
                else:
                    entity_count += 1

            print(
                f"OK 加载Java实体索引完成（编码: {encoding}），"
                f"共实体 {entity_count} 个，文件映射 {len(files_map)} 个"
            )
            return files_map, entity_count, encoding
        except Exception as e:
            last_err = e
            print(f"警告: 使用编码 {encoding} 解析失败，将尝试回退。原因: {type(e).__name__}: {e}")

    raise RuntimeError(
        "无法解析实体 JSON。已尝试编码: utf-8, gb18030。"
        f"最后错误: {type(last_err).__name__}: {last_err}"
    )


def load_diff_excel(diff_path: str):
    df = pd.read_excel(diff_path, dtype=str).fillna("")
    diff_dict = {}

    for _, row in df.iterrows():
        full_path = normalize_path(row["文件路径"])
        deleted_lines = {
            int(x)
            for x in str(row["上游仓库删除行号"]).split(",")
            if x.strip().isdigit()
        }
        added_lines = {
            int(x)
            for x in str(row["下游仓库新增行号"]).split(",")
            if x.strip().isdigit()
        }
        diff_dict[full_path] = {"deleted": deleted_lines, "added": added_lines}

    print(f"OK 差异行加载完成，共处理 {len(diff_dict)} 个文件")
    return diff_dict


def match_path(entity_path: str, diff_paths: List[str]) -> Optional[str]:
    entity_parts = normalize_path(entity_path).split("/")
    for diff_path in diff_paths:
        diff_parts = normalize_path(diff_path).split("/")
        min_match = 2
        for i in range(len(entity_parts)):
            suffix = entity_parts[i:]
            if len(suffix) < min_match:
                continue
            if diff_parts[-len(suffix):] == suffix:
                return diff_path
    return None


def classify_single_entity(ent: Dict, files_map: Dict[int, str], diff_dict: Dict, diff_paths: List[str]) -> Optional[List]:
    entity_path = extract_entity_file_path(ent, files_map)
    if not entity_path:
        return None

    start, end = extract_line_range(ent)
    if start is None or end is None:
        return None

    matched_path = match_path(entity_path, diff_paths)
    if not matched_path:
        return [
            ent.get("qualifiedName") or ent.get("name") or "",
            entity_path,
            ent.get("category") or "",
            start,
            end,
            "",
            "",
            "native",
        ]

    entity_lines = set(range(start, end + 1))
    diffs = diff_dict.get(matched_path, {"deleted": set(), "added": set()})
    added = diffs["added"]
    deleted = diffs["deleted"]

    if end > start:
        core_lines = set(range(start, end))
        last_line = end
        if core_lines.issubset(added) and (last_line not in added) and (last_line not in deleted):
            belong = "extensive"
            return [
                ent.get("qualifiedName") or ent.get("name") or "",
                entity_path,
                ent.get("category") or "",
                start,
                end,
                ", ".join(map(str, sorted(deleted & entity_lines))),
                ", ".join(map(str, sorted(added & entity_lines))),
                belong,
            ]

    belong = "others"
    if entity_lines.issubset(added):
        belong = "extensive"
    elif entity_lines & added or entity_lines & deleted:
        if len(entity_lines) == 1:
            line = next(iter(entity_lines))
            if line in added and line in deleted:
                belong = "intrusive"
            else:
                belong = "native"
        else:
            belong = "intrusive"
    elif not (entity_lines & added):
        belong = "native"

    return [
        ent.get("qualifiedName") or ent.get("name") or "",
        entity_path,
        ent.get("category") or "",
        start,
        end,
        ", ".join(map(str, sorted(deleted & entity_lines))),
        ", ".join(map(str, sorted(added & entity_lines))),
        belong,
    ]


def classify_entities_stream(
    json_path: str,
    files_map: Dict[int, str],
    diff_dict: Dict,
    output_path: str,
    entity_count_hint: int,
    json_encoding: str,
):
    skipped = 0
    processed = 0
    written = 0
    diff_paths = list(diff_dict.keys())

    wb = Workbook(write_only=True)
    ws = wb.create_sheet(title="EntityBelong")
    ws.append([
        "实体名",
        "实体路径",
        "实体类型",
        "起始行",
        "终止行",
        "命中删除行",
        "命中新增行",
        "belong",
    ])

    for item in iter_variables_stream_with_encoding(json_path, encoding=json_encoding):
        if item.get("category") == "File":
            continue

        processed += 1
        result = classify_single_entity(item, files_map, diff_dict, diff_paths)
        if result is None:
            skipped += 1
        else:
            ws.append(result)
            written += 1

        if processed % 50000 == 0:
            hint = entity_count_hint if entity_count_hint > 0 else "?"
            print(f"处理中: {processed}/{hint}, 已写入 {written}, 已跳过 {skipped}")

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    wb.save(output_path)
    print(f"\nOK Java实体分类完成：总实体 {processed}，跳过 {skipped}，写入 {written}，结果保存到 {output_path}")


def main():
    start_time = time.time()

    parser = argparse.ArgumentParser(description="Java实体归属分类（Java版流程第3步）")
    parser.add_argument("json_path", help="Java 实体 JSON 文件路径（如 base-out-aosp.json） 下游")
    parser.add_argument("diff_excel", help="代码差异 Excel 路径")
    parser.add_argument("output_excel", help="输出文件路径")
    args = parser.parse_args()

    files_map, entity_count, json_encoding = build_files_map_stream(args.json_path)
    diff_dict = load_diff_excel(args.diff_excel)
    classify_entities_stream(
        args.json_path,
        files_map,
        diff_dict,
        args.output_excel,
        entity_count,
        json_encoding,
    )

    end_time = time.time()
    print(f"运行时长：{end_time - start_time:.2f} 秒")


if __name__ == "__main__":
    main()
