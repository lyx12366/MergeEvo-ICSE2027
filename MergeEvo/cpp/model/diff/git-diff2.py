import json
import pandas as pd
import os
import time
from typing import List, Optional, Dict
from concurrent.futures import ThreadPoolExecutor, as_completed

ENABLE_MACRO_FILTER = True

MACRO_ONLY_IN_HEADER = True

def load_entities(json_path):
    with open(json_path, 'r', encoding='utf-8') as f:
        data = json.load(f)
    variables = data.get('variables', [])
    files_map = {item['id']: item['qualifiedName'] for item in variables if item.get('category') == 'File'}
    entities = [item for item in variables if item.get('category') != 'File']
    print(f"OK 加载实体完成，共 {len(entities)} 个，文件映射 {len(files_map)} 个")
    return files_map, entities

def load_diff_excel(diff_path):
    df = pd.read_excel(diff_path, dtype=str).fillna('')
    diff_dict = {}

    for _, row in df.iterrows():
        full_path = row['文件路径'].replace('\\', '/')
        deleted_lines = set(int(x) for x in str(row['上游仓库删除行号']).split(',') if x.strip().isdigit())
        added_lines = set(int(x) for x in str(row['下游仓库新增行号']).split(',') if x.strip().isdigit())
        diff_dict[full_path] = {
            : deleted_lines,
            : added_lines
        }

    print(f"OK 差异行加载完成，共处理 {len(diff_dict)} 个文件")
    return diff_dict

def match_path(entity_path: str, diff_paths: List[str]) -> Optional[str]:

    entity_parts = entity_path.replace("\\", "/").split("/")
    for diff_path in diff_paths:
        diff_parts = diff_path.replace("\\", "/").split("/")
        min_match = 2
        for i in range(len(entity_parts)):
            suffix = entity_parts[i:]
            if len(suffix) < min_match:
                continue
            if diff_parts[-len(suffix):] == suffix:
                return diff_path
    return None

def classify_single_entity(ent, files_map, diff_dict, diff_paths) -> Optional[List]:
    file_id = ent.get('entityFile')
    entity_path = files_map.get(file_id)
    if not entity_path:
        return None

    if ENABLE_MACRO_FILTER and ent.get('category') == 'Macro':

        return None

    matched_path = match_path(entity_path, diff_paths)
    if not matched_path:

        start = ent.get('startLine')
        end = ent.get('endLine')
        if start is None or end is None:
            return None
        return [
            ent.get('qualifiedName'),
            entity_path,
            ent.get('category'),
            start,
            end,
            ,
            ,

        ]

    start = ent.get('startLine')
    end = ent.get('endLine')
    if start is None or end is None:
        return None

    entity_lines = set(range(start, end + 1))
    diffs = diff_dict.get(matched_path, {'deleted': set(), 'added': set()})
    added = diffs['added']
    deleted = diffs['deleted']

    if end > start:
        core_lines = set(range(start, end))
        last_line = end
        if core_lines.issubset(added) and (last_line not in added) and (last_line not in deleted):
            belong = 'extensive'
            return [
                ent.get('qualifiedName'), entity_path, ent.get('category'),
                start, end,
                .join(map(str, sorted(deleted & entity_lines))),
                .join(map(str, sorted(added & entity_lines))),
                belong
            ]

    belong = 'others'
    if entity_lines.issubset(added):
        belong = 'extensive'
    elif entity_lines & added or entity_lines & deleted:
        if len(entity_lines) == 1:
            line = next(iter(entity_lines))
            if line in added and line in deleted:
                belong = 'intrusive'
            else:
                belong = 'native'
        else:
            belong = 'intrusive'
    elif not (entity_lines & added):
        belong = 'native'

    return [
        ent.get('qualifiedName'),
        entity_path,
        ent.get('category'),
        start,
        end,
        .join(map(str, sorted(deleted & entity_lines))),
        .join(map(str, sorted(added & entity_lines))),
        belong
    ]

def classify_entities(files_map, entities, diff_dict, output_path):

    rows = []
    skipped = 0
    diff_paths = list(diff_dict.keys())

    with ThreadPoolExecutor(max_workers=os.cpu_count() or 8) as executor:
        futures = [executor.submit(classify_single_entity, ent, files_map, diff_dict, diff_paths)
                   for ent in entities]

        for fut in as_completed(futures):
            result = fut.result()
            if result is None:
                skipped += 1
            else:
                rows.append(result)

    df = pd.DataFrame(rows, columns=[
        , '实体路径', '实体类型', '起始行', '终止行',
        , '命中新增行', 'belong'
    ])

    os.makedirs(os.path.dirname(output_path), exist_ok=True)
    df.to_excel(output_path, index=False)
    print(f"\nOK 实体分类完成：总实体 {len(entities)}，跳过 {skipped}，结果保存到 {output_path}")

def main():
    import argparse
    start_time = time.time()

    parser = argparse.ArgumentParser()
    parser.add_argument("json_path", help="实体 JSON 文件路径")
    parser.add_argument("diff_excel", help="代码差异 Excel 路径")
    parser.add_argument("output_excel", help="输出文件路径")
    args = parser.parse_args()

    files_map, entities = load_entities(args.json_path)
    diff_dict = load_diff_excel(args.diff_excel)
    classify_entities(files_map, entities, diff_dict, args.output_excel)

    end_time = time.time()
    print(f"运行时长：{end_time - start_time:.2f} 秒")

if __name__ == "__main__":
    main()
