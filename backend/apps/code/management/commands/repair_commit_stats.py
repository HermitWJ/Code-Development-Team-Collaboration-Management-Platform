"""修复历史提交的增删统计。

背景：合并提交在 `git show --shortstat` 下没有输出，早期同步把它们记成了
+0/-0/0 文件；代码提交页与提交树因此整列显示 0/0。`commit_stat` 已改成按
第一父提交计算，本命令用于把库里已有的旧数据重算一遍。

用法：
    python manage.py repair_commit_stats               # 全部项目
    python manage.py repair_commit_stats --project 3   # 只修某个项目
    python manage.py repair_commit_stats --dry-run
"""

from django.core.management.base import BaseCommand

from apps.code import git_ops
from apps.stories.models import BranchCommit


class Command(BaseCommand):
    help = "重算统计为 0 的历史提交（合并提交曾因 git show 无输出被记成 0/0）"

    def add_arguments(self, parser):
        parser.add_argument("--project", type=int, default=0, help="项目 ID")
        parser.add_argument("--dry-run", action="store_true", help="只统计不落库")

    def handle(self, *args, **options):
        rows = BranchCommit.objects.filter(
            additions=0, deletions=0, files_changed=0
        ).select_related("project")
        if options["project"]:
            rows = rows.filter(project_id=options["project"])
        rows = list(rows)
        if not rows:
            self.stdout.write("没有需要修复的提交")
            return

        by_project = {}
        for row in rows:
            by_project.setdefault(row.project_id, []).append(row)

        fixed = 0
        skipped = 0
        for project_id, items in by_project.items():
            project = items[0].project
            repo = git_ops.mirror_if_ready(project, block=True)
            if repo is None:
                skipped += len(items)
                self.stdout.write(
                    f"项目 {project.slug} 镜像不可用，跳过 {len(items)} 条"
                )
                continue
            for row in items:
                stat = git_ops.commit_stat(repo, row.sha)
                if not (stat["additions"] or stat["deletions"] or stat["files_changed"]):
                    continue
                if options["dry_run"]:
                    self.stdout.write(
                        f"[dry-run] {row.sha[:8]} {row.title[:30]} "
                        f"+{stat['additions']}/-{stat['deletions']}"
                    )
                    fixed += 1
                    continue
                BranchCommit.objects.filter(id=row.id).update(
                    additions=stat["additions"],
                    deletions=stat["deletions"],
                    files_changed=stat["files_changed"],
                )
                fixed += 1

        action = "可修复" if options["dry_run"] else "已修复"
        self.stdout.write(
            f"{action} {fixed} 条提交，跳过 {skipped} 条（镜像不可用）"
        )
