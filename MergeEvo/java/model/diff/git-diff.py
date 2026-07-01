#!/usr/bin/env python3
import argparse
import os
import subprocess
from datetime import datetime


def is_git_repo(path):
    return os.path.exists(os.path.join(path, ".git"))


def compare_repos(repo1_path, repo2_path):
    try:
        result = subprocess.run(
            ["git", "diff", "--no-index", repo1_path, repo2_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
        )
        if result.stderr:
            print(f"比较过程中出现警告: {result.stderr}")
        return result.stdout
    except subprocess.CalledProcessError as e:
        if e.returncode == 1:
            return e.stdout.decode("utf-8", errors="replace")
        print(f"比较仓库时出错: {e.stderr.decode('utf-8', errors='replace')}")
        return None
    except Exception as e:
        print(f"发生意外错误: {str(e)}")
        return None


def main():
    parser = argparse.ArgumentParser(description="比较两个本地仓库的差异（Java版流程第1步）")
    parser.add_argument("repo1_path", help="第一个仓库的本地路径 上游")
    parser.add_argument("repo2_path", help="第二个仓库的本地路径 下游")
    parser.add_argument("output", help="输出文件路径（如：merge/diff-java.txt）")
    args = parser.parse_args()

    repo1_path = os.path.normpath(args.repo1_path)
    repo2_path = os.path.normpath(args.repo2_path)
    output_path = os.path.normpath(args.output)

    if not os.path.isdir(repo1_path):
        print(f"错误: 仓库路径不存在 {repo1_path}")
        return
    if not os.path.isdir(repo2_path):
        print(f"错误: 仓库路径不存在 {repo2_path}")
        return

    if not is_git_repo(repo1_path):
        print(f"警告: {repo1_path} 可能不是Git仓库（缺少.git目录）")
    if not is_git_repo(repo2_path):
        print(f"警告: {repo2_path} 可能不是Git仓库（缺少.git目录）")

    print("正在比较仓库差异...")
    diff_output = compare_repos(repo1_path, repo2_path)
    if diff_output is None:
        print("无法比较仓库差异")
        return

    out_dir = os.path.dirname(output_path)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    try:
        with open(output_path, "w", encoding="utf-8") as f:
            f.write("仓库差异比较报告(Java)\n")
            f.write(f"生成时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"仓库1: {os.path.abspath(repo1_path)}\n")
            f.write(f"仓库2: {os.path.abspath(repo2_path)}\n")
            f.write("\n==============================\n\n")
            f.write(diff_output)
        print(f"diff-txt saved to: {os.path.abspath(output_path)}")
    except PermissionError:
        print(f"错误: 无权限写入文件 {output_path}")
    except Exception as e:
        print(f"写入文件失败: {str(e)}")


if __name__ == "__main__":
    main()
