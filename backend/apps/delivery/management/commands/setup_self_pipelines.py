"""为首次部署创建「平台自部署」流水线（幂等）。"""

from django.core.management.base import BaseCommand, CommandError

from apps.delivery.models import Pipeline, normalize_work_dir
from apps.teams.models import Team


class Command(BaseCommand):
    help = "创建平台后端/前端自部署流水线（执行服务器留空，走本机 worker）"

    def add_arguments(self, parser):
        parser.add_argument("--team-slug", default="TEAM")
        parser.add_argument("--backend-dir", required=True)
        parser.add_argument("--frontend-dir", required=True)
        parser.add_argument("--script", required=True)
        parser.add_argument("--branch", default="main")
        parser.add_argument("--repo-url", default="")
        parser.add_argument("--force", action="store_true")
        parser.add_argument("--project-slug", default="", help="绑定到指定项目 slug，缺省匹配仓库或首个项目")

    def handle(self, *args, **options):
        team = Team.objects.filter(slug=options["team_slug"].upper()).first()
        if team is None:
            raise CommandError(f"团队不存在：{options['team_slug']}")

        from apps.stories.models import Project

        project = None
        if options["project_slug"]:
            project = Project.objects.filter(team=team, slug=options["project_slug"]).first()
            if project is None:
                raise CommandError(f"项目不存在：{options['project_slug']}")
        elif options["repo_url"]:
            project = Project.objects.filter(team=team, repo_url=options["repo_url"]).first()
        if project is None:
            project = Project.objects.filter(team=team).order_by("id").first()
        if project is None:
            project = Project.objects.create(
                team=team,
                slug="PLATFORM",
                name="协作平台自部署",
                repo_url=options["repo_url"] or "",
                main_branch=options["branch"] or "main",
            )

        specs = [
            {
                "name": "平台后端 · 自部署",
                "work_dir": options["backend_dir"],
                "command": "bash {script} backend --branch {branch}",
                "health": "http://127.0.0.1:8000/api/v1/teams/",
                "environment": Pipeline.ENV_PRODUCTION,
            },
            {
                "name": "平台前端 · 自部署",
                "work_dir": options["frontend_dir"],
                "command": "bash {script} frontend --branch {branch}",
                "health": "http://127.0.0.1/",
                "environment": Pipeline.ENV_PRODUCTION,
            },
        ]
        created = 0
        branch = options["branch"] or "main"
        for spec in specs:
            work_dir = normalize_work_dir(spec["work_dir"])
            conflict = next(
                (
                    row
                    for row in Pipeline.objects.filter(team=team, server__isnull=True)
                    if row.project_id != project.id
                    and normalize_work_dir(row.work_dir) == work_dir
                ),
                None,
            )
            if conflict is not None:
                raise CommandError(
                    f"工作目录 {work_dir} 已被其它项目流水线「{conflict.name}」使用"
                )
            payload = {
                "team": team,
                "project": project,
                "server": None,
                "name": spec["name"],
                "environment": spec["environment"],
                "description": "首次部署自动创建；执行服务器留空，走独立 worker",
                "work_dir": work_dir,
                "repo_url": options["repo_url"],
                "default_branch": branch,
                "production_branch": branch,
                "allowed_branches": [branch, "feature"],
                "allowed_branch_glob": ["feature/*"],
                "engine_script": options["script"],
                "health_check_url": spec["health"],
                "auto_rollback": True,
                "enabled": True,
                "stages": [
                    {
                        "key": "engine",
                        "name": "调用部署脚本",
                        "type": "shell",
                        "command": spec["command"],
                        "timeout": 1800,
                    }
                ],
                "created_by": team.owner,
            }
            pipeline = Pipeline.objects.filter(team=team, project=project, name=spec["name"]).first()
            if pipeline is None:
                Pipeline.objects.create(**payload)
                created += 1
                self.stdout.write(f"created: {spec['name']} ({spec['work_dir']})")
            elif options["force"]:
                for key, value in payload.items():
                    setattr(pipeline, key, value)
                pipeline.save()
                self.stdout.write(f"updated: {spec['name']}")
            else:
                self.stdout.write(f"exists: {spec['name']}")

        self.stdout.write(f"SELF_PIPELINES_CREATED={created}")
