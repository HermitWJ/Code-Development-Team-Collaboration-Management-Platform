"""为首次部署创建「平台自部署」流水线（幂等）。"""

from django.core.management.base import BaseCommand, CommandError

from apps.delivery.models import Pipeline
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

    def handle(self, *args, **options):
        team = Team.objects.filter(slug=options["team_slug"].upper()).first()
        if team is None:
            raise CommandError(f"团队不存在：{options['team_slug']}")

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
            payload = {
                "team": team,
                "project": None,
                "server": None,
                "name": spec["name"],
                "environment": spec["environment"],
                "description": "首次部署自动创建；执行服务器留空，走独立 worker",
                "work_dir": spec["work_dir"],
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
            pipeline = Pipeline.objects.filter(team=team, name=spec["name"]).first()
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
