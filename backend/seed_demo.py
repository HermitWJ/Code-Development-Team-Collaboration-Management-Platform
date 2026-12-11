"""本地演示数据：只用于把页面跑起来看效果，生产环境禁止执行。

用法（先 migrate）：
    DB_ENGINE=sqlite python seed_demo.py
演示账号口令可用 DEMO_PASSWORD 环境变量覆盖，默认仅本地演示值。
"""
import hashlib
import os
from datetime import timedelta

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.db import transaction  # noqa: E402
from django.utils import timezone  # noqa: E402

from apps.delivery.models import DeployServer, Deployment, Pipeline  # noqa: E402
from apps.stories.models import Iteration, Project, Story, StoryTransition  # noqa: E402
from apps.stories.services import import_commits  # noqa: E402
from apps.teams.models import Team, TeamCounter, TeamMember  # noqa: E402

DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo12345")

USERS = [
    ("zhangsan", "张三"),
    ("lisi", "李四"),
    ("wangwu", "王五"),
]

# 团队下的多个项目，每个项目有自己的仓库与 main 基线
PROJECTS = [
    ("STAR-WEB", "星河前端", "https://github.com/example/star-web.git", "main", "前端控制台与工作看板"),
    ("STAR-API", "星河服务端", "https://github.com/example/star-api.git", "main", "Django REST 服务与状态机"),
]

# 单号 1016-1023 作为历史需求；计数器停在 1023，用户新建的第一条正好是 STAR-1024
STORIES = [
    (1016, "feat", "支持按季度归档审计日志", "planning", "medium", "zhangsan", "lisi",
     "每季度首月自动归档上一季度的审计日志，归档后只读。"),
    (1017, "fix", "修复导出月报时区偏移八小时", "developing", "high", "lisi", "lisi",
     "导出接口的起止时间按 UTC 计算，导致运营看到的月份少一天。"),
    (1018, "docs", "补齐团队邀请流程说明", "planning", "low", "zhangsan", None,
     "把建团、添加成员、角色边界写进团队上手文档。"),
    (1019, "feat", "需求单支持按负责人筛选", "pending_accept", "medium", "lisi", "zhangsan",
     "列表筛选栏增加负责人条件，并与关键字搜索叠加生效。"),
    (1020, "refactor", "拆分状态轮转与写流水逻辑", "developing", "medium", "zhangsan", "lisi",
     "把转移矩阵与乐观锁收进领域层，视图只负责参数与响应。"),
    (1021, "perf", "列表首屏查询减少一次连表", "released", "high", "lisi", "lisi",
     "创建人与负责人改为一次 select_related 取回。"),
    (1022, "fix", "旧版导入脚本兼容 MySQL 5.7", "cancelled", "low", "zhangsan", None,
     "目标库已统一 8.0，不再需要兼容分支。"),
    (1023, "chore", "统一本地开发环境变量模板", "suspended", "low", "zhangsan", "zhangsan",
     "等部署方案确定后再统一模板，避免反复改。"),
]

# 迭代演示：当前迭代覆盖需求单与缺陷单，上一迭代用于展示已结束状态
# 迭代演示：按运行当天所在周生成，避免固定日期过期后状态全部变成「已结束」
_TODAY = timezone.localdate()
_MONDAY = _TODAY - timedelta(days=_TODAY.weekday())
_FRIDAY = _MONDAY + timedelta(days=4)
_PREV_MONDAY = _MONDAY - timedelta(days=7)
_PREV_FRIDAY = _FRIDAY - timedelta(days=7)

ITERATIONS = [
    {
        "name": f"{_MONDAY:%Y%m%d}-{_FRIDAY:%Y%m%d}",
        "start_date": _MONDAY,
        "end_date": _FRIDAY,
        "status": Iteration.STATUS_ACTIVE,
        "goal": "冲刺交付：迭代看板、缺陷模块与验收标准展示",
    },
    {
        "name": f"{_PREV_MONDAY:%Y%m%d}-{_PREV_FRIDAY:%Y%m%d}",
        "start_date": _PREV_MONDAY,
        "end_date": _PREV_FRIDAY,
        "status": Iteration.STATUS_CLOSED,
        "goal": "上一迭代：评审门禁与部署联动",
    },
]

# 交付部署演示：三条流水线覆盖「生产前端 / 生产后端 / 预发后端」
PIPELINES = [
    {
        "name": "星河前端 · 生产",
        "environment": "production",
        "project": "STAR-WEB",
        "description": "构建 dist 后由 Nginx 直接托管，不重启后端",
        "work_dir": "/www/wwwroot/collab/frontend",
        "repo_url": "https://github.com/example/star-web.git",
        "default_branch": "main",
        "production_branch": "main",
        "engine_script": "/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh",
        "health_check_url": "https://collab.example.com/",
        "allowed_branches": ["main"],
        "allowed_branch_glob": ["feature/*"],
        "auto_rollback": True,
        "stages": [
            {"key": "pull", "name": "拉取代码", "type": "shell",
             "command": "git fetch --prune origin && git checkout -B {branch} origin/{branch}",
             "timeout": 300},
            {"key": "install", "name": "安装依赖", "type": "shell",
             "command": "npm ci", "timeout": 600},
            {"key": "build", "name": "构建产物", "type": "shell",
             "command": "npm run build", "timeout": 900},
            {"key": "health", "name": "健康检查", "type": "http",
             "command": "{health_check_url}", "timeout": 30, "expect": 200},
        ],
    },
    {
        "name": "星河服务端 · 生产",
        "environment": "production",
        "project": "STAR-API",
        "description": "依赖 + 迁移 + collectstatic + 平滑重载 gunicorn",
        "work_dir": "/www/wwwroot/collab/backend",
        "repo_url": "https://github.com/example/star-api.git",
        "default_branch": "main",
        "production_branch": "main",
        "engine_script": "/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh",
        "health_check_url": "https://collab.example.com/api/v1/auth/me/",
        "allowed_branches": ["main"],
        "allowed_branch_glob": ["feature/*"],
        "auto_rollback": True,
        "stages": [
            {"key": "pull", "name": "拉取代码", "type": "shell",
             "command": "git fetch --prune origin && git checkout -B {branch} origin/{branch}",
             "timeout": 300},
            {"key": "install", "name": "安装依赖", "type": "shell",
             "command": ".venv/bin/pip install -r requirements.txt",
             "timeout": 900},
            {"key": "migrate", "name": "数据库迁移", "type": "shell",
             "command": ".venv/bin/python manage.py migrate --noinput",
             "timeout": 600},
            {"key": "restart", "name": "重启服务", "type": "shell",
             "command": "systemctl reload collab-web || systemctl restart collab-web",
             "timeout": 120},
            {"key": "health", "name": "健康检查", "type": "http",
             "command": "{health_check_url}", "timeout": 30, "expect": 200},
        ],
    },
    {
        "name": "星河服务端 · 预发",
        "environment": "staging",
        "project": "STAR-API",
        "description": "联调环境，允许发布 feature/*，失败自动退回 main",
        "work_dir": "/www/wwwroot/collab-staging/backend",
        "repo_url": "https://github.com/example/star-api.git",
        "default_branch": "feature",
        "production_branch": "main",
        "engine_script": "/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh",
        "health_check_url": "http://127.0.0.1:8001/api/v1/auth/me/",
        "allowed_branches": ["main", "feature"],
        "allowed_branch_glob": ["feature/*"],
        "auto_rollback": False,
        "stages": [
            {"key": "pull", "name": "拉取代码", "type": "shell",
             "command": "git fetch --prune origin && git checkout -B {branch} origin/{branch}",
             "timeout": 300},
            {"key": "install", "name": "安装依赖", "type": "shell",
             "command": ".venv/bin/pip install -r requirements.txt",
             "timeout": 900},
            {"key": "restart", "name": "重启服务", "type": "shell",
             "command": "systemctl restart collab-web-staging",
             "timeout": 120},
            {"key": "health", "name": "健康检查", "type": "http",
             "command": "{health_check_url}", "timeout": 30, "expect": 200},
        ],
    },
]


def _demo_stage_states(pipeline, failed_at=None, running=False):
    states = []
    for index, stage in enumerate(pipeline.stages or []):
        if failed_at is not None and index > failed_at:
            status = "pending"
        elif failed_at is not None and index == failed_at:
            status = "failed"
        elif running and index >= len(pipeline.stages) - 1:
            status = "running" if index == len(pipeline.stages) - 1 else "pending"
        else:
            status = "success"
        states.append(
            {
                "key": stage.get("key") or f"s{index + 1}",
                "name": stage.get("name") or f"阶段 {index + 1}",
                "status": status,
                "started_at": "2026-12-01 10:12:00" if status != "pending" else None,
                "finished_at": "2026-12-01 10:12:08" if status == "success" else None,
                "duration_ms": 8000 if status == "success" else 0,
                "exit_code": 0 if status == "success" else (1 if status == "failed" else None),
            }
        )
    return states


def _write_demo_log(deployment):
    """给演示记录写一份短日志，让「查看日志」不是空面板。"""
    from pathlib import Path

    from django.conf import settings

    root = Path(settings.DELIVERY_LOG_ROOT)
    root.mkdir(parents=True, exist_ok=True)
    lines = [
        "=" * 68,
        f"流水线   : {deployment.pipeline_name}（{deployment.environment}）",
        f"目标分支 : {deployment.branch}",
        f"操作人   : {deployment.operator_name}",
        "=" * 68,
    ]
    for state in deployment.stage_states or []:
        lines.append(f"--- {state['name']}")
        lines.append(f"[{'ok' if state['status'] == 'success' else 'error'}] "
                     f"{state['name']}：{state['status']}")
    lines.append("=" * 68)
    lines.append(f"部署结束，状态: {deployment.status.upper()}")
    lines.append("=" * 68)
    path = root / f"{deployment.id}.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    deployment.log_file = path.name
    deployment.log_lines = len(lines)
    deployment.save(update_fields=["log_file", "log_lines"])


SERVERS = [
    {
        "name": "腾讯云 · 广州 · 生产",
        "provider": "tencent",
        "region": "ap-guangzhou",
        "host": "203.0.113.10",
        "ssh_user": "root",
        "work_root": "/www/wwwroot/collab",
        "web_root": "/www/wwwroot/collab-web",
        "repo_url": "https://github.com/example/star-web.git",
        "repo_branch": "main",
        "service_name": "collab-web",
        "notes": "演示数据：请替换成你自己的 CVM 公网 IP 与私钥",
    },
    {
        "name": "AWS · 新加坡 · 预发",
        "provider": "aws",
        "region": "ap-southeast-1",
        "host": "203.0.113.24",
        "ssh_user": "ubuntu",
        "work_root": "/srv/collab",
        "web_root": "/srv/collab-web",
        "repo_url": "https://github.com/example/star-api.git",
        "repo_branch": "main",
        "service_name": "collab-staging",
        "notes": "演示数据：Ubuntu AMI 默认用户是 ubuntu",
    },
]


def ensure_servers_demo(team, users):
    """演示用的服务器占位：不填凭据，避免误连真实机器。"""
    if DeployServer.objects.filter(team=team).exists():
        return 0
    for item in SERVERS:
        DeployServer.objects.create(
            team=team,
            created_by=users["zhangsan"],
            auth_type=DeployServer.AUTH_KEY,
            **item,
        )
    return len(SERVERS)


def _sync_pipeline_last(pipelines):
    """让列表页的「最近状态」与最新一条记录一致。"""
    for pipeline in pipelines.values():
        last = Deployment.objects.filter(pipeline=pipeline).order_by("-id").first()
        if last is None:
            continue
        Pipeline.objects.filter(pk=pipeline.pk).update(
            last_status=(
                Pipeline.STATUS_SUCCESS
                if last.status == Deployment.STATUS_SUCCESS
                else Pipeline.STATUS_FAILED
            ),
            last_run_at=last.finished_at,
            last_operator=last.operator_name,
        )


def ensure_delivery_demo(team, users):
    """幂等补齐流水线与部署记录（只用于演示，不执行任何命令）。"""
    projects = {row.slug: row for row in Project.objects.filter(team=team)}
    pipelines = {}
    for item in PIPELINES:
        pipeline, _ = Pipeline.objects.get_or_create(
            team=team,
            name=item["name"],
            defaults={
                "project": projects.get(item["project"]),
                "environment": item["environment"],
                "description": item["description"],
                "work_dir": item["work_dir"],
                "repo_url": item["repo_url"],
                "default_branch": item["default_branch"],
                "production_branch": item["production_branch"],
                "allowed_branches": item["allowed_branches"],
                "allowed_branch_glob": item["allowed_branch_glob"],
                "engine_script": item["engine_script"],
                "health_check_url": item["health_check_url"],
                "auto_rollback": item["auto_rollback"],
                "stages": item["stages"],
                "created_by": users["zhangsan"],
            },
        )
        pipelines[item["name"]] = pipeline

    if Deployment.objects.filter(team=team).exists():
        _sync_pipeline_last(pipelines)
        return 0

    now = timezone.now()
    plans = [
        ("星河前端 · 生产", "main", "success", "zhangsan", 1, 96, 0, "2a7f31c9"),
        ("星河服务端 · 生产", "main", "success", "lisi", 2, 214, 0, "8c1d4e02"),
        ("星河前端 · 生产", "feature/star-1019", "failed", "lisi", 3, 41, 2, "d90b7a15"),
        ("星河服务端 · 预发", "feature/star-1020", "success", "zhangsan", 4, 133, 0, "31be9f6d"),
        ("星河服务端 · 生产", "main", "failed", "zhangsan", 5, 38, 1, "74c2a8e0"),
        ("星河前端 · 生产", "main", "success", "zhangsan", 6, 88, 0, "19ad5b6f"),
        ("星河服务端 · 预发", "feature", "success", "lisi", 7, 121, 0, "c58e0d33"),
        ("星河服务端 · 生产", "main", "success", "lisi", 8, 201, 0, "e6f17b94"),
    ]
    created = []
    for name, branch, status, operator, days_ago, seconds, failed_at, sha in plans:
        pipeline = pipelines[name]
        started = now - timedelta(days=days_ago, hours=2)
        failed_at = failed_at if status == "failed" else None
        deployment = Deployment.objects.create(
            team=team,
            pipeline=pipeline,
            pipeline_name=pipeline.name,
            environment=pipeline.environment,
            project_name=pipeline.project.name if pipeline.project else "",
            branch=branch,
            commit_before=sha,
            commit_after=sha if status == "success" else "",
            commit_subject="feat: 支持按季度归档审计日志 --story=1016",
            status=status,
            trigger="manual",
            operator=users[operator],
            operator_name=users[operator].first_name or operator,
            stage_states=_demo_stage_states(pipeline, failed_at=failed_at),
            stages_snapshot=pipeline.stages,
            exit_code=0 if status == "success" else 1,
            error_message="" if status == "success" else "健康检查返回 502（期望 200）",
            started_at=started,
            finished_at=started + timedelta(seconds=seconds),
            duration_ms=seconds * 1000,
        )
        # auto_now_add 会覆盖传入值，这里回填成历史时间，让「近 7 天」筛选有意义
        Deployment.objects.filter(pk=deployment.pk).update(created_at=started)
        deployment.refresh_from_db(fields=["created_at"])
        _write_demo_log(deployment)
        created.append(deployment)

    first = created[0]
    # 一条回退记录，演示「失败 → 回退生产分支」的链路
    rollback = Deployment.objects.create(
        team=team,
        pipeline=first.pipeline,
        pipeline_name=first.pipeline_name,
        environment=first.environment,
        project_name=first.project_name,
        branch="main",
        commit_before=first.commit_before,
        commit_after=first.commit_before,
        status=Deployment.STATUS_SUCCESS,
        trigger=Deployment.TRIGGER_ROLLBACK,
        operator=users["zhangsan"],
        operator_name="张三",
        stage_states=_demo_stage_states(first.pipeline),
        stages_snapshot=first.pipeline.stages,
        exit_code=0,
        note=f"手动回退自 #{first.id}",
        rollback_of=first,
        started_at=first.started_at + timedelta(minutes=20),
        finished_at=first.started_at + timedelta(minutes=22),
        duration_ms=120000,
    )
    Deployment.objects.filter(pk=rollback.pk).update(
        created_at=first.started_at + timedelta(minutes=20)
    )
    rollback.refresh_from_db(fields=["created_at"])
    _write_demo_log(rollback)
    _sync_pipeline_last(pipelines)
    return len(created) + 1




def ensure_pending_accept(team):
    """老演示库幂等补齐一条「待验收」单，方便首页看板展示新状态。"""
    if Story.objects.filter(
        team=team, status=Story.STATUS_PENDING_ACCEPT, is_deleted=False
    ).exists():
        return False
    candidate = (
        Story.objects.filter(
            team=team, status=Story.STATUS_PENDING_TEST, is_deleted=False
        )
        .order_by("no_seq")
        .first()
    )
    if candidate is None:
        return False
    StoryTransition.objects.create(
        story=candidate,
        from_status=Story.STATUS_PENDING_TEST,
        to_status=Story.STATUS_PENDING_ACCEPT,
        operator=candidate.assignee or candidate.creator,
        remark="测试通过，提交验收",
    )
    candidate.status = Story.STATUS_PENDING_ACCEPT
    candidate.version = candidate.version + 1
    candidate.save(update_fields=["status", "version", "updated_at"])
    return True


def ensure_codebase_demo(team, users):
    """幂等补齐：项目、需求单开发分支、相对 main 的新增 commit 记录。"""
    projects = {}
    for slug, name, repo, main, desc in PROJECTS:
        project, _ = Project.objects.get_or_create(
            team=team,
            slug=slug,
            defaults={
                "name": name,
                "repo_url": repo,
                "main_branch": main,
                "description": desc,
            },
        )
        projects[slug] = project

    linked = 0
    ordered = list(
        Story.objects.filter(team=team, is_deleted=False).order_by("no_seq")
    )
    for index, story in enumerate(ordered):
        if story.status in (Story.STATUS_PLANNING, Story.STATUS_CANCELLED):
            continue
        project = projects["STAR-WEB" if index % 2 == 0 else "STAR-API"]
        branch = f"feature/{story.story_no.lower()}"
        changed = False
        if story.project_id != project.id or story.branch_name != branch:
            story.project = project
            story.branch_name = branch
            story.base_branch = project.main_branch
            story.save(
                update_fields=["project", "branch_name", "base_branch", "updated_at"]
            )
            changed = True

        rows = []
        for i in range(2):
            sha = hashlib.sha1(
                f"{story.story_no}:{i}".encode("utf-8")
            ).hexdigest()
            author = users["zhangsan"] if i == 0 else users["lisi"]
            rows.append({
                "sha": sha,
                "title": (
                    f"{story.type}: {story.title} --story={story.no_seq}"
                    if i == 0
                    else f"test: 补充 {story.story_no} 自动化用例"
                ),
                "message": "演示数据：该开发分支相对 main 的新增提交",
                "author": author.username,
                "committed_at": timezone.now() - timedelta(days=6 - index, hours=i * 3),
                "additions": 48 + i * 17,
                "deletions": 7 + i * 4,
                "files_changed": 3 + i,
            })
        result = import_commits(project, branch, project.main_branch, rows, story)
        if changed or result["created"]:
            linked += 1
    return linked


def ensure_iteration_demo(team, users):
    """幂等补齐迭代与缺陷演示：当前迭代 5 条（含 1 条缺陷），上一迭代 3 条。"""
    iterations = []
    for item in ITERATIONS:
        iteration, _ = Iteration.objects.get_or_create(
            team=team,
            name=item["name"],
            defaults={
                "start_date": item["start_date"],
                "end_date": item["end_date"],
                "status": item["status"],
                "goal": item["goal"],
                "creator": users["zhangsan"],
            },
        )
        iterations.append(iteration)

    rows = list(
        Story.objects.filter(team=team, is_deleted=False).order_by("no_seq")
    )
    fallback_project = Project.objects.filter(team=team, slug="STAR-WEB").first()
    changed = 0
    for index, story in enumerate(rows):
        target = iterations[0] if index >= 3 else iterations[1]
        updates = []
        if story.iteration_id != target.id:
            story.iteration = target
            updates.append("iteration")
        # 演示「缺陷模块与需求单同构」：历史 fix 类型单据归到缺陷分类
        if story.type == "fix" and story.category != Story.CATEGORY_BUG:
            story.category = Story.CATEGORY_BUG
            updates.append("category")
        # 已取消单据不参与分支演示，可能没有项目；给缺陷补一个项目，缺陷页才有内容
        if story.category == Story.CATEGORY_BUG and not story.project_id and fallback_project:
            story.project = fallback_project
            updates.append("project")
        if not story.acceptance_criteria:
            story.acceptance_criteria = [
                {"text": f"{story.title}的主路径可用，空数据与异常输入有明确提示"},
                {"text": "相关页面在预发环境完成回归，无阻断问题"},
            ]
            updates.append("acceptance_criteria")
        if updates:
            story.save(update_fields=updates + ["updated_at"])
            changed += 1
    return changed, len(iterations)


@transaction.atomic
def run():
    User = get_user_model()
    users = {}
    for username, display_name in USERS:
        user, created = User.objects.get_or_create(
            username=username, defaults={"first_name": display_name}
        )
        if created:
            user.set_password(DEMO_PASSWORD)
            user.save(update_fields=["password"])
        users[username] = user

    team, _ = Team.objects.get_or_create(
        slug="STAR", defaults={"name": "星河项目组", "owner": users["zhangsan"]}
    )
    TeamMember.objects.get_or_create(
        team=team, user=users["zhangsan"], defaults={"role": TeamMember.ROLE_OWNER}
    )
    TeamMember.objects.get_or_create(
        team=team, user=users["lisi"], defaults={"role": TeamMember.ROLE_MEMBER}
    )
    counter, _ = TeamCounter.objects.get_or_create(team=team, defaults={"last_no": 0})

    if Story.objects.filter(team=team).exists():
        print("演示数据已存在，跳过导入")
        if ensure_pending_accept(team):
            print("已补齐一条「待验收」演示需求")
    else:
        for seq, kind, title, status, priority, creator, assignee, desc in STORIES:
            story = Story.objects.create(
                team=team,
                story_no=f"STAR-{seq}",
                no_seq=seq,
                type=kind,
                title=title,
                description=desc,
                status=status,
                priority=priority,
                creator=users[creator],
                assignee=users[assignee] if assignee else None,
                version=2 if status != "planning" else 1,
            )
            if status == "developing":
                StoryTransition.objects.create(
                    story=story, from_status="planning", to_status="developing",
                    operator=users["zhangsan"], remark="排期确定，开始开发",
                )
            elif status == "pending_test":
                StoryTransition.objects.create(
                    story=story, from_status="planning", to_status="developing",
                    operator=users["zhangsan"], remark="评审排期完成",
                )
                StoryTransition.objects.create(
                    story=story, from_status="developing", to_status="pending_test",
                    operator=users["lisi"], remark="已自测，提交测试",
                )
            elif status == "pending_accept":
                StoryTransition.objects.create(
                    story=story, from_status="planning", to_status="developing",
                    operator=users["zhangsan"], remark="排期确定",
                )
                StoryTransition.objects.create(
                    story=story, from_status="developing", to_status="pending_test",
                    operator=users["lisi"], remark="提测通过",
                )
                StoryTransition.objects.create(
                    story=story, from_status="pending_test", to_status="pending_accept",
                    operator=users["lisi"], remark="测试通过，提交验收",
                )
            elif status == "released":
                StoryTransition.objects.create(
                    story=story, from_status="planning", to_status="developing",
                    operator=users["zhangsan"], remark="排期确定",
                )
                StoryTransition.objects.create(
                    story=story, from_status="developing", to_status="pending_test",
                    operator=users["lisi"], remark="提测",
                )
                StoryTransition.objects.create(
                    story=story, from_status="pending_test", to_status="pending_accept",
                    operator=users["lisi"], remark="测试通过，提交验收",
                )
                StoryTransition.objects.create(
                    story=story, from_status="pending_accept", to_status="released",
                    operator=users["zhangsan"], remark="验收通过",
                )

        counter.last_no = 1023
        counter.save(update_fields=["last_no"])
        print(f"演示数据就绪：团队 {team.slug}，{len(STORIES)} 条需求，计数器 1023")
        print(f"演示账号：zhangsan / lisi / wangwu，口令见 DEMO_PASSWORD（默认 {DEMO_PASSWORD}）")

    linked = ensure_codebase_demo(team, users)
    if linked:
        print(f"代码工程演示数据就绪：{len(PROJECTS)} 个项目，{linked} 条需求绑定分支与 commit")

    iteration_changed, iteration_count = ensure_iteration_demo(team, users)
    if iteration_changed:
        print(
            f"迭代演示数据就绪：{iteration_count} 个迭代，"
            f"{iteration_changed} 条需求/缺陷归入迭代"
        )

    deployments = ensure_delivery_demo(team, users)
    if deployments:
        print(f"交付部署演示数据就绪：{len(PIPELINES)} 条流水线，{deployments} 条部署记录")

    servers = ensure_servers_demo(team, users)
    if servers:
        print(f"服务器演示数据就绪：{servers} 台（占位地址，不含凭据）")


if __name__ == "__main__":
    run()
