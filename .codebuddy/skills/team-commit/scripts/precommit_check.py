#!/usr/bin/env python3
"""提交前自检：按项目 CI 标准在本地复跑一遍，并校验分支与 commit message。

用法：
    python .codebuddy/skills/team-commit/scripts/precommit_check.py
    python .codebuddy/skills/team-commit/scripts/precommit_check.py --message "feat: xxx --story=1024"
    python .codebuddy/skills/team-commit/scripts/precommit_check.py --skip-build --skip-smoke

退出码：0 表示全部通过，可以提交；1 表示还有检查没过。
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

COMMIT_TYPES = ("feat", "fix", "docs", "refactor", "perf", "test", "chore", "build", "ci")
COMMIT_PATTERN = re.compile(
    r"^(" + "|".join(COMMIT_TYPES) + r")(\([A-Za-z0-9._/-]+\))?: .+$"
)
# scope 只用前后端，禁止 (code) 这类含糊写法
ALLOWED_SCOPES = {"backend", "frontend", "docs", "ci", "skill"}
SCOPE_PATTERN = re.compile(r"^[a-z]+\(([^)]+)\):")
STORY_PATTERN = re.compile(r"--story=(\d+)")
SUBJECT_LIMIT = 72
PROTECTED_BRANCHES = {"main", "master"}

# 烟测要断言「上传的文件能访问」，需要 Django 直接托管 MEDIA_ROOT；
# 生产环境由 Nginx 托管，所以线上仍然是 false，这里保持 true。
BACKEND_ENV = {
    "DB_ENGINE": "sqlite",
    "DJANGO_DEBUG": "true",
    "DEMO_PASSWORD": "demo12345",
    "DJANGO_SECRET_KEY": "local-precommit-check-only",
}


def find_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "backend" / "manage.py").exists():
            return parent
    return Path.cwd()


def git(root: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(root), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (result.stdout or "").strip()


def run(cmd, cwd, env=None, timeout=900):
    merged = {**os.environ, **(env or {})}
    start = time.time()
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(cwd),
            env=merged,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        return 127, f"命令不存在：{cmd[0]}", 0.0
    except subprocess.TimeoutExpired:
        return 124, f"命令超时（{timeout}s）", time.time() - start
    output = ((proc.stdout or "") + (proc.stderr or "")).strip()
    return proc.returncode, output, time.time() - start


def python_exe(root: Path) -> str:
    venv = root / "backend" / ".venv"
    for candidate in (venv / "Scripts" / "python.exe", venv / "bin" / "python"):
        if candidate.exists():
            return str(candidate)
    return sys.executable


def django(root: Path, *args, timeout=600):
    return run([python_exe(root), "manage.py", *args], root / "backend", BACKEND_ENV, timeout)


def ci_steps(root: Path) -> list[str]:
    """读取 CI 定义里的步骤名 —— CI 是唯一权威标准，脚本按它决定跑什么。"""
    path = root / ".github" / "workflows" / "ci.yml"
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    return [m.strip() for m in re.findall(r"^\s*-\s*name:\s*(.+?)\s*$", text, re.M)]


# ---------- 各项检查实现 ----------


def check_django(root: Path):
    code, out, dur = django(root, "check")
    return code == 0, (out or "无问题")[-400:], dur


def check_migrations(root: Path):
    code, out, dur = django(root, "makemigrations", "--check", "--dry-run")
    return code == 0, out or "模型与迁移一致", dur


def check_migrate(root: Path):
    code, out, dur = django(root, "migrate", "--noinput")
    return code == 0, out[-400:] or "迁移已应用", dur


def check_seed(root: Path):
    code, out, dur = run(
        [python_exe(root), "seed_demo.py"], root / "backend", BACKEND_ENV
    )
    return code == 0, out[-300:] or "演示数据就绪", dur


def check_smoke(root: Path):
    code, out, dur = run(
        [python_exe(root), "smoke_test.py"], root / "backend", BACKEND_ENV, timeout=1200
    )
    if code == 0:
        return True, out[-1200:] or "端到端烟测通过", dur
    detail = out[-1200:]
    if any(
        flag in out
        for flag in ("IntegrityError", "NOT NULL constraint", "no such column")
    ):
        detail += (
            "\n提示：本地演示库与当前分支不同步（切分支后表结构对不上），"
            "用 --reset-db 重建演示库再跑"
        )
    return False, detail, dur


def check_build(root: Path):
    npm = shutil.which("npm")
    if not npm:
        return False, "未找到 npm，跳过前端构建", 0.0
    code, out, dur = run([npm, "run", "build"], root / "frontend", timeout=900)
    return code == 0, out[-500:] or "构建通过", dur


def check_sensitive(root: Path):
    """敏感信息扫描：规则从 .github/scan/patterns.txt 读取，并排除规则文件自身。"""
    if not (root / ".github" / "scan" / "patterns.txt").exists():
        return True, "规则文件不存在，跳过", 0.0
    code, out, dur = run(
        [
            "git", "grep", "-nEI", "-f", ".github/scan/patterns.txt",
            "--", ".", ":!.github/scan/patterns.txt",
        ],
        root,
    )
    if code == 1:
        return True, "未发现敏感信息", dur
    if code == 0:
        return False, out[:800] or "命中敏感规则", dur
    return False, out or "扫描命令执行失败", dur


# CI 步骤名关键字 → 本地实现。CI 里没写的项默认跳过，脚本自己声明的项默认都跑。
CHECKS = [
    ("Django 配置检查", "后端 · Django 配置检查", check_django),
    ("迁移文件与模型一致性", "后端 · 迁移一致性", check_migrations),
    ("应用迁移", "后端 · 应用迁移", check_migrate),
    ("演示数据", "后端 · 演示数据", check_seed),
    ("烟测", "后端 · 端到端烟测", check_smoke),
    ("构建", "前端 · 构建", check_build),
    ("扫描密钥", "敏感信息扫描", check_sensitive),
]


def check_message(message: str, explicit: bool) -> tuple[bool, str]:
    if not message.strip():
        return True, "没有可校验的 commit message"
    subject = message.strip().splitlines()[0]
    if subject.startswith("Merge "):
        return True, "合并提交，跳过格式校验"
    if len(subject) > SUBJECT_LIMIT:
        return False, f"首行 {len(subject)} 字符，超过 {SUBJECT_LIMIT}：{subject}"
    if not COMMIT_PATTERN.match(subject):
        return False, (
            f"不符合 Conventional Commits：{subject}\n"
            f"    应为 type(scope): 描述，type 取 {'/'.join(COMMIT_TYPES)}"
        )
    scope_match = SCOPE_PATTERN.match(subject)
    if scope_match:
        scope = scope_match.group(1).lower()
        if scope not in ALLOWED_SCOPES:
            return False, (
                f"scope 只能是 {'/'.join(sorted(ALLOWED_SCOPES))}，"
                f"不要用 ({scope})：{subject}"
            )
    note = "格式正确"
    story = STORY_PATTERN.search(subject)
    if story:
        note += f"，已带需求单序号 --story={story.group(1)}"
    elif explicit:
        note += "；若本次改动对应某条需求单，建议追加 --story={no_seq} 以便平台自动关联"
    return True, note


def main() -> int:
    parser = argparse.ArgumentParser(description="提交前自检")
    parser.add_argument("--message", default="", help="校验准备写的 commit message")
    parser.add_argument("--skip-build", action="store_true", help="跳过前端构建")
    parser.add_argument("--skip-smoke", action="store_true", help="跳过端到端烟测")
    parser.add_argument(
        "--reset-db",
        action="store_true",
        help="重建本地演示库（切换分支后表结构对不上时用）",
    )
    args = parser.parse_args()

    root = find_root()
    print(f"项目根目录：{root}")

    # 烟测与迁移都走独立临时库：不动你本地正在跑服务的演示库，
    # 也和 CI 每次干净起库的行为一致。
    tmp_dir = Path(tempfile.mkdtemp(prefix="collab-precommit-"))
    BACKEND_ENV["SQLITE_DB_PATH"] = str(tmp_dir / "precommit.sqlite3")
    print(f"临时库：{BACKEND_ENV['SQLITE_DB_PATH']}")

    steps = ci_steps(root)
    print("\n== CI 标准（.github/workflows/ci.yml）==")
    if steps:
        for step in steps:
            print(f"  · {step}")
    else:
        print("  （未读到 CI 定义，按脚本内置清单全量执行）")

    results: list[tuple[str, bool, str]] = []

    branch = git(root, "rev-parse", "--abbrev-ref", "HEAD")
    if branch in PROTECTED_BRANCHES:
        results.append(
            (
                "分支检查",
                False,
                f"当前在受保护分支 {branch}，禁止直接提交主干；"
                f"请先 git switch -c feat/<主题>",
            )
        )
    else:
        results.append(("分支检查", True, f"当前分支 {branch}"))

    # 基线对齐：本仓库前后端同仓，开发分支落后 main 时，工作目录里的
    # 另一半代码也是旧的（2026-11-30 教训：旧基线跑出新前端，后端 404/403）
    if branch not in PROTECTED_BRANCHES:
        try:
            fetch = subprocess.run(
                [
                    sys.executable,
                    str(Path(__file__).resolve().with_name("git_with_proxy.py")),
                    "fetch", "origin", "main",
                ],
                cwd=root, capture_output=True, text=True, timeout=120, check=False,
            )
            fetch_ok = fetch.returncode == 0
        except subprocess.TimeoutExpired:
            fetch_ok = False
        ref = "origin/main" if fetch_ok else "main"
        note = "" if fetch_ok else "（fetch 失败，按本地 main 判断）"
        behind = git(root, "rev-list", "--count", f"HEAD..{ref}")
        if behind and behind != "0":
            results.append(
                (
                    "基线对齐检查",
                    False,
                    f"当前分支落后 {ref} {behind} 个提交{note}；"
                    f"请先 git rebase {ref} 对齐基线再提交",
                )
            )
        else:
            results.append(
                ("基线对齐检查", True, f"已包含最新 {ref} {note}".rstrip())
            )

    message = args.message or git(root, "log", "-1", "--pretty=%B")
    ok, detail = check_message(message, bool(args.message))
    results.append(("commit message 校验", ok, detail))

    staged = git(root, "diff", "--cached", "--name-only")
    changed = git(root, "diff", "--name-only")
    files = [f for f in (staged or changed).splitlines() if f.strip()]
    scope = "暂存区" if staged else "工作区（暂存区为空）"
    results.append(("待提交内容", True, f"{scope}：{len(files)} 个文件"))

    planned = []
    for keyword, label, func in CHECKS:
        if args.skip_build and label.startswith("前端"):
            continue
        if args.skip_smoke and label.endswith("端到端烟测"):
            continue
        planned.append((keyword, label, func))

    if args.reset_db:
        db = root / "backend" / "db.sqlite3"
        try:
            if db.exists():
                backup = db.with_name(db.name + ".bak")
                db.replace(backup)
                print(f"已把本地演示库备份为 {backup.name}")
        except OSError as exc:
            print(
                f"无法重建本地演示库：{exc}\n"
                "（多半是 dev server 正占用这个库，先停掉服务再试；"
                "不影响下面的检查，烟测用的是独立临时库）"
            )

    matched = set()
    for keyword, label, func in planned:
        hit = [step for step in steps if keyword in step]
        if steps and not hit:
            continue
        if label in matched:
            continue
        matched.add(label)
        ok, detail, dur = func(root)
        results.append((label, ok, f"{detail}  [{dur:.1f}s]"))

    for keyword, label, func in planned:
        if label not in matched:
            results.append((label, True, "CI 未声明该步骤，跳过"))

    for step in steps:
        if not any(keyword in step for keyword, _, _ in CHECKS):
            results.append(
                ("CI 步骤对齐", True, f"CI 步骤「{step}」由 CI 环境自己完成，本地不重复执行")
            )

    print("\n== 检查结果 ==")
    for label, ok, detail in results:
        mark = "PASS" if ok else "FAIL"
        print(f"[{mark}] {label}: {detail}")

    tmp_db = Path(BACKEND_ENV["SQLITE_DB_PATH"])
    if tmp_db.exists():
        try:
            tmp_db.unlink()
        except OSError:
            print(f"（临时库留在 {tmp_db}，可手动删除）")

    failed = [label for label, ok, _ in results if not ok]
    print()
    if failed:
        print(f"有 {len(failed)} 项没过：{'、'.join(failed)}")
        print("请先修好再提交；提交前再跑一次本脚本确认。")
        return 1
    print("全部通过，可以提交。别忘了在 feat 分支上提交，然后推分支 + 开 PR。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
