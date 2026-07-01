import argparse
import subprocess
import time
import sys
from pathlib import Path

def run_step(cmd: list, desc: str, log_file) -> None:
    print(f"\n[Step] {desc}")
    print("命令:", " ".join(cmd))
    log_file.write(f"\n[Step] {desc}\n{' '.join(cmd)}\n")
    start = time.time()
    try:
        subprocess.run(cmd, check=True)
        dur = time.time() - start
        print(f"[✓] {desc} 完成，用时 {dur:.2f} 秒")
        log_file.write(f"[✓] {desc} 完成，用时 {dur:.2f} 秒\n")
    except subprocess.CalledProcessError as e:
        dur = time.time() - start
        print(f"[✗] {desc} 失败 ({dur:.2f}s)：{e}")
        log_file.write(f"[✗] {desc} 失败 ({dur:.2f}s)：{e}\n")
        sys.exit(1)

def main():
    parser = argparse.ArgumentParser(description="Belong-cpp 全流程主控脚本（含 build_entity_map + cochange + influence）")
    parser.add_argument("--up_repo", required=True)
    parser.add_argument("--down_repo", required=True)
    parser.add_argument("--up_json", required=True)
    parser.add_argument("--down_json", required=True)
    parser.add_argument("--output", required=True)

    parser.add_argument("--cochange_max_commits", type=int, default=100, help="evolution.py: --max_commits (default 100)")
    parser.add_argument("--cochange_topk", type=int, default=10, help="evolution.py: --topk (default 10)")
    parser.add_argument("--hot_threshold", type=int, default=3, help="logical_enhance.py: --threshold (default 3)")
    parser.add_argument("--logic_weight", type=float, default=0.7, help="logical_enhance.py: --logic_weight (default 0.7)")
    parser.add_argument("--history_weight", type=float, default=0.3, help="logical_enhance.py: --history_weight (default 0.3)")

    args = parser.parse_args()

    model_dir = Path(__file__).resolve().parent
    diff_dir = model_dir / "diff"
    pos_dir = model_dir / "position"
    type_dir = model_dir / "type"
    influ_dir = model_dir / "influ"

    output_dir = Path(args.output)
    output_dir.mkdir(parents=True, exist_ok=True)
    log_path = output_dir / "run.log"

    total_start = time.time()

    with open(log_path, "w", encoding="utf-8") as log_file:
        print(f"🕒 启动 Belong-cpp 全流程执行")
        log_file.write(f"🕒 启动 Belong-cpp 全流程执行\n")

        entity_map_path = output_dir / "entity_map.json"
        run_step([
            , str(pos_dir / "build_entity_map.py"),
            args.up_json, args.down_json, str(entity_map_path)
        ], "执行 build_entity_map（生成上下游实体映射表）", log_file)

        run_step([
            , str(diff_dir / "git-diff.py"),
            args.up_repo, args.down_repo, str(output_dir / "diff1.txt")
        ], "执行 git-diff（仓库差异导出 .txt）", log_file)

        run_step([
            , str(diff_dir / "git-diff1.py"),
            str(output_dir / "diff1.txt"), str(output_dir / "diff2.xlsx")
        ], "执行 git-diff1（解析差异行）", log_file)

        run_step([
            , str(diff_dir / "git-diff2.py"),
            args.down_json, str(output_dir / "diff2.xlsx"), str(output_dir / "belong.xlsx")
        ], "执行 git-diff2（实体归属分类）", log_file)

        run_step([
            , str(pos_dir / "PositionMatch.py"),
            , args.down_json,
            , args.up_json,
            , str(output_dir / "belong.xlsx"),
            , str(output_dir / "match_intrusive.xlsx"),
            , str(output_dir / "match_native.xlsx"),
            , str(output_dir / "match_extensive.xlsx"),
            , args.down_repo,
            , args.up_repo
        ], "执行 PositionMatch（上下游实体匹配）", log_file)

        run_step([
            , str(type_dir / "test2.py"),
            str(output_dir / "match_intrusive.xlsx"),
            args.down_json, args.up_json, str(output_dir / "intrusive_pairs.json")
        ], "执行 test2（生成 intrusive_pairs.json）", log_file)

        run_step([
            , str(type_dir / "test1.py"),
            str(output_dir / "belong.xlsx"),
            str(output_dir / "match_intrusive.xlsx"),
            str(output_dir / "intrusive_pairs.json"),
            str(entity_map_path),
            str(output_dir / "intrusive_type.xlsx")
        ], "执行 test1（侵入式类型识别与统计）", log_file)

        cochange_xlsx = output_dir / "co-change.xlsx"
        influence_xlsx = output_dir / "influence.xlsx"

        run_step([
            , str(influ_dir / "evolution.py"),
            str(output_dir / "match_intrusive.xlsx"),
            str(args.down_json),
            str(args.down_repo),
            str(cochange_xlsx),
            , str(args.cochange_max_commits),
            , str(args.cochange_topk),
        ], "执行 evolution（历史共变分析，输出 co-change.xlsx）", log_file)

        run_step([
            , str(influ_dir / "logical_enhance.py"),
            str(cochange_xlsx),
            str(args.down_json),
            str(influence_xlsx),
            , str(args.hot_threshold),
            , str(args.logic_weight),
            , str(args.history_weight),
        ], "执行 logical_enhance（逻辑影响 + 加权增强，输出 influence.xlsx）", log_file)

        total_dur = time.time() - total_start
        print(f"\n✅ 全流程执行完毕，总耗时 {total_dur:.2f} 秒")
        log_file.write(f"\n✅ 全流程执行完毕，总耗时 {total_dur:.2f} 秒\n")

if __name__ == "__main__":
    main()
