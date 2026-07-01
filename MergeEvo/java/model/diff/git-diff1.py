import argparse
import re
from openpyxl import Workbook


def parse_git_diff(diff_text):
    results = []
    current_file = None
    upstream_line = None
    downstream_line = None
    upstream_deleted = []
    downstream_added = []

    lines = diff_text.splitlines()
    start_parsing = False

    for line in lines:
        if not start_parsing:
            if line.strip().startswith("="):
                start_parsing = True
            continue

        if line.startswith("diff --git"):
            if current_file:
                results.append(
                    {
                        "file": current_file,
                        "deleted_lines": sorted(set(upstream_deleted)),
                        "added_lines": sorted(set(downstream_added)),
                    }
                )
                upstream_deleted = []
                downstream_added = []

            match = re.search(r"b/(.+)$", line)
            current_file = match.group(1).strip('"') if match else None

        elif line.startswith("@@"):
            match = re.search(r"@@ -(\d+),?\d* \+(\d+),?", line)
            if match:
                upstream_line = int(match.group(1))
                downstream_line = int(match.group(2))

        elif line.startswith("-") and not line.startswith("---"):
            if downstream_line is not None:
                upstream_deleted.append(downstream_line)
            if upstream_line is not None:
                upstream_line += 1

        elif line.startswith("+") and not line.startswith("+++"):
            if downstream_line is not None:
                downstream_added.append(downstream_line)
                downstream_line += 1

        elif line.startswith(" ") or line.startswith("\t") or line.strip() == "":
            if upstream_line is not None:
                upstream_line += 1
            if downstream_line is not None:
                downstream_line += 1

    if current_file:
        results.append(
            {
                "file": current_file,
                "deleted_lines": sorted(set(upstream_deleted)),
                "added_lines": sorted(set(downstream_added)),
            }
        )

    return results


def save_to_excel(results, output_path):
    wb = Workbook()
    ws = wb.active
    ws.title = "GitDiffSummary"
    ws.append(["文件路径", "上游仓库删除行号", "下游仓库新增行号"])

    for entry in results:
        deleted_str = ", ".join(map(str, entry["deleted_lines"]))
        added_str = ", ".join(map(str, entry["added_lines"]))
        ws.append([entry["file"], deleted_str, added_str])

    wb.save(output_path)
    print("Output saved to:", output_path)


def main():
    parser = argparse.ArgumentParser(description="解析 Git diff 文件并导出为 Excel（Java版流程第2步）")
    parser.add_argument("diff_file", type=str, help="Git diff 的 .txt 文件路径")
    parser.add_argument("output_excel", type=str, help="输出 Excel 文件路径（.xlsx）")
    args = parser.parse_args()

    with open(args.diff_file, "r", encoding="utf-8") as f:
        diff_text = f.read()

    results = parse_git_diff(diff_text)
    save_to_excel(results, args.output_excel)


if __name__ == "__main__":
    main()
