#!/usr/bin/env python3
"""把 collab-deploy Skill 打成可上传解压的 zip。

用法：
    python deploy/scripts/build_skill_zip.py
产物：
    deploy/release/collab-deploy-skill.zip
解压到 ~/.codebuddy/skills/ 后会得到 collab-deploy/ 目录。
"""

import argparse
from pathlib import Path
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[2]
SKILL_ROOT = REPO_ROOT / "deploy" / "skill" / "collab-deploy"
OUTPUT = REPO_ROOT / "deploy" / "release" / "collab-deploy-skill.zip"

# 固定时间戳，避免每次构建都产生二进制 diff
FIXED_TIME = (2026, 1, 1, 0, 0, 0)


def main():
    parser = argparse.ArgumentParser(description="构建 collab-deploy Skill zip")
    parser.add_argument("--output", default=str(OUTPUT), help="输出 zip 路径")
    args = parser.parse_args()
    output = Path(args.output).resolve()
    if not SKILL_ROOT.is_dir():
        raise SystemExit(f"找不到 Skill 目录：{SKILL_ROOT}")
    output.parent.mkdir(parents=True, exist_ok=True)

    files = sorted(
        path
        for path in SKILL_ROOT.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"
    )
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            arcname = f"collab-deploy/{path.relative_to(SKILL_ROOT).as_posix()}"
            info = zipfile.ZipInfo(arcname, date_time=FIXED_TIME)
            info.compress_type = zipfile.ZIP_DEFLATED
            mode = 0o755 if path.suffix == ".sh" else 0o644
            info.external_attr = mode << 16
            archive.writestr(info, path.read_bytes())

    print(f"built: {output} ({output.stat().st_size} bytes, {len(files)} files)")
    print("extract: unzip collab-deploy-skill.zip -d ~/.codebuddy/skills/")


if __name__ == "__main__":
    main()
