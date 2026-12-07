#!/usr/bin/env python3
"""PR 前检查：是否对齐主干、是否线性、rebase merge 是否会冲突。

用法：
    python .codebuddy/skills/team-commit/scripts/check_pr_ready.py
    python .../check_pr_ready.py --base main --no-fetch

退出码 0 表示可以点 GitHub 的 "Rebase and merge"；非 0 表示先修。
"""

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def git(args, cwd, check=False):
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
    )


def run_or_fail(args, cwd):
    proc = git(args, cwd)
    if proc.returncode != 0:
        raise RuntimeError(proc.stdout.strip() or f"git {' '.join(args)} 失败")
    return proc.stdout.strip()


def repo_root(cwd):
    out = run_or_fail(["rev-parse", "--show-toplevel"], cwd)
    return Path(out)


def merge_tree_conflicts(root, base_ref, head_ref):
    """返回 (是否支持 merge-tree, 是否有冲突, 冲突输出)。"""
    proc = git(["merge-tree", "--write-tree", base_ref, head_ref], root)
    text = proc.stdout.strip()
    if proc.returncode == 0:
        return True, False, ""
    if "unknown option" in text or "usage:" in text.lower():
        return False, False, ""
    return True, True, text


def worktree_rebase_conflicts(root, base_ref):
    """merge-tree 不可用时，用临时 worktree 真跑一次 rebase。"""
    tmp = tempfile.mkdtemp(prefix="pr-ready-")
    try:
        add = git(["worktree", "add", "--detach", tmp, "HEAD"], root)
        if add.returncode != 0:
            return True, add.stdout.strip()
        proc = git(
            [
                "-c",
                "user.name=PR Check",
                "-c",
                "user.email=pr-check@example.invalid",
                "rebase",
                base_ref,
            ],
            tmp,
        )
        text = proc.stdout.strip()
        if proc.returncode != 0:
            git(["rebase", "--abort"], tmp)
            return True, text
        return False, ""
    finally:
        git(["worktree", "remove", "--force", tmp], root)
        shutil.rmtree(tmp, ignore_errors=True)


def main():
    parser = argparse.ArgumentParser(description="检查分支能否 Rebase and merge")
    parser.add_argument("--base", default="main")
    parser.add_argument("--remote", default="origin")
    parser.add_argument("--no-fetch", action="store_true")
    parser.add_argument("--strict", action="store_true", help="工作区有改动也判失败")
    options = parser.parse_args()

    try:
        root = repo_root(Path.cwd())
    except RuntimeError as exc:
        print(f"[FAIL] {exc}")
        return 1

    base_ref = f"{options.remote}/{options.base}"
    current = run_or_fail(["rev-parse", "--abbrev-ref", "HEAD"], root)
    failures = []
    warnings = []

    if not options.no_fetch:
        fetch = git(["fetch", options.remote, options.base], root)
        if fetch.returncode != 0:
            warnings.append(f"fetch {base_ref} 失败，使用本地已有引用")

    def check(ok, ok_text, fail_text, fix):
        if ok:
            print(f"[PASS] {ok_text}")
        else:
            print(f"[FAIL] {fail_text}")
            failures.append(fix)

    print(f"仓库: {root}")
    print(f"分支: {current}  ←  {base_ref}")
    print("")

    check(current not in ("main", "master"), f"当前分支是 {current}", "不能从主干分支发 PR", "git switch -c feat/<主题>")

    behind = int(run_or_fail(["rev-list", "--count", f"HEAD..{base_ref}"], root) or 0)
    check(behind == 0, "已对齐主干（没有落在后面的提交）", f"落后 {base_ref} {behind} 个提交", f"git rebase {base_ref}")

    merges = run_or_fail(["rev-list", "--merges", f"{base_ref}..HEAD"], root).splitlines()
    check(not merges, "没有 merge commit（线性历史）", f"存在 {len(merges)} 个 merge commit，无法 Rebase and merge", "git rebase -i " + base_ref + "  # 去掉 merge commit / 压平")

    ahead = int(run_or_fail(["rev-list", "--count", f"{base_ref}..HEAD"], root) or 0)
    check(ahead > 0, f"有 {ahead} 个待合并提交", "没有新提交可发 PR", "git log " + base_ref + "..HEAD")

    if behind == 0 and not merges:
        supported, conflicts, detail = merge_tree_conflicts(root, base_ref, "HEAD")
        if not supported:
            conflicts, detail = worktree_rebase_conflicts(root, base_ref)
        if conflicts:
            preview = "\n".join(detail.splitlines()[:8])
            print("[FAIL] rebase 到主干存在冲突")
            if preview:
                print(preview)
            failures.append(f"git rebase {base_ref}  # 解冲突后 git rebase --continue")
        else:
            print("[PASS] 模拟 rebase 到主干无冲突")

    dirty = run_or_fail(["status", "--porcelain"], root).splitlines()
    if dirty:
        message = f"工作区有 {len(dirty)} 个未提交改动（不会进入 PR）"
        if options.strict:
            print(f"[FAIL] {message}")
            failures.append("git add -A && git commit")
        else:
            print(f"[WARN] {message}")
            warnings.append(message)

    print("")
    if failures:
        print("结论：暂不能 Rebase and merge，先处理：")
        for item in dict.fromkeys(failures):
            print(f"  - {item}")
        return 1

    print("结论：可以 Rebase and merge")
    if warnings:
        for item in dict.fromkeys(warnings):
            print(f"  - 提示：{item}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
