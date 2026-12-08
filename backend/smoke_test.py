"""端到端烟测：覆盖状态机、鉴权、软删、富文本与看板（直接跑，无需起服务）。

用法：
    DB_ENGINE=sqlite python smoke_test.py

烟测使用**独立的 SQLite 库**（backend/db.smoke.sqlite3），每次运行前重建并自动
灌入演示数据，绝不动本地开发库 db.sqlite3。历史教训：早期版本会清掉开发库中
`no_seq >= 1024` 的需求单，把手建的数据一并删掉。

要用自己的库时显式指定 SQLITE_DB_PATH；此时需要事先 migrate + seed_demo。
"""
import os
from pathlib import Path

# AI 评审走本地确定性桩：烟测不产生任何网络请求，也不会真的调用模型
os.environ.setdefault("AI_REVIEW_PROVIDER", "fixture")
os.environ.setdefault("AI_REVIEW_SYNC", "true")

# 默认切到独立库：只有显式指定了 SQLITE_DB_PATH 才复用调用方的库
_SMOKE_DB = None
if (
    os.environ.get("DB_ENGINE", "").lower() == "sqlite"
    and not os.environ.get("SQLITE_DB_PATH")
):
    _SMOKE_DB = Path(__file__).resolve().parent / "db.smoke.sqlite3"
    try:
        # Windows 上若上次进程还占着文件，删除会失败；退化为直接复用
        if _SMOKE_DB.exists():
            _SMOKE_DB.unlink()
    except OSError:
        pass
    os.environ["SQLITE_DB_PATH"] = str(_SMOKE_DB)

# 交付部署：本地不执行真实命令，日志落到独立目录，避免污染开发环境
os.environ.setdefault("DELIVERY_EXECUTOR", "demo")
if _SMOKE_DB is not None:
    _SMOKE_LOG_DIR = _SMOKE_DB.parent / "db.smoke.deploy-logs"
    os.environ.setdefault("DELIVERY_LOG_ROOT", str(_SMOKE_LOG_DIR))
    try:
        import shutil as _shutil

        if _SMOKE_LOG_DIR.exists():
            _shutil.rmtree(_SMOKE_LOG_DIR)
    except OSError:
        pass

import django

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from django.contrib.auth import get_user_model  # noqa: E402
from django.core.files.uploadedfile import SimpleUploadedFile  # noqa: E402
from rest_framework.test import APIClient  # noqa: E402

from apps.accounts.models import UserProfile  # noqa: E402
from apps.code.models import ChangeSet, CodeReview  # noqa: E402
from apps.stories.models import BranchCommit, Project, Story  # noqa: E402
from apps.teams.models import Team, TeamCounter, TeamMember  # noqa: E402

DEMO_PASSWORD = os.environ.get("DEMO_PASSWORD", "demo12345")
GATE_SHA = "0" * 40


def gate_project(team):
    """评审门禁夹具项目：不连仓库，只承载变更集记录。"""
    project, _ = Project.objects.get_or_create(
        team=team,
        slug="GATE",
        defaults={"name": "评审门禁演示项目", "main_branch": "main"},
    )
    return project


def attach_change_set(story, project, creator, reviewer=None):
    """给需求单挂一个变更集；传 reviewer 时同时写入通过结论。"""
    change_set = ChangeSet.objects.create(
        project=project,
        story=story,
        branch_name=story.branch_name or f"feature/gate-{story.id}",
        base_branch=project.main_branch,
        head_sha=GATE_SHA,
        fork_point_sha=GATE_SHA,
        title=story.title,
        creator=creator,
        status=(
            ChangeSet.STATUS_APPROVED
            if reviewer is not None
            else ChangeSet.STATUS_IN_REVIEW
        ),
    )
    if reviewer is not None:
        CodeReview.objects.create(
            change_set=change_set,
            reviewer=reviewer,
            verdict=CodeReview.VERDICT_APPROVE,
            summary="烟测夹具：评审通过",
            head_sha=GATE_SHA,
        )
    return change_set


def login(username):
    client = APIClient()
    response = client.post(
        "/api/v1/auth/login/",
        {"username": username, "password": DEMO_PASSWORD},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    client.credentials(HTTP_AUTHORIZATION="Token " + response.data["token"])
    return client


def move(client, base, story_id, action, version, remark=None):
    payload = {"action": action, "version": version}
    if remark is not None:
        payload["remark"] = remark
    return client.post(
        f"{base}{story_id}/transitions/", payload, format="json"
    )


def create(client, base, title, **extra):
    payload = {"type": "feat", "title": title}
    payload.update(extra)
    response = client.post(base, payload, format="json")
    assert response.status_code == 201, (response.status_code, response.data)
    return response.data


def prepare_database():
    """独立库模式下：建表 + 灌演示数据，保证脚本零前置直接可跑。"""
    if _SMOKE_DB is None:
        return
    from django.core.management import call_command

    call_command("migrate", verbosity=0, interactive=False)
    if not Team.objects.filter(slug="STAR").exists():
        import seed_demo

        seed_demo.run()


def wait_run(run_id, timeout=30):
    """等一轮后台评审结束（真实调用走后台线程，断言前必须等落库）。"""
    import time as _time

    from apps.ai_review.models import AIReviewRun

    deadline = _time.time() + timeout
    while _time.time() < deadline:
        run = AIReviewRun.objects.get(id=run_id)
        if run.status in (
            AIReviewRun.STATUS_DONE,
            AIReviewRun.STATUS_FAILED,
            AIReviewRun.STATUS_CANCELLED,
        ):
            return run
        _time.sleep(0.3)
    raise AssertionError(f"run {run_id} 超时未结束")


def wait_deployment(deployment_id, timeout=30):
    """等一次部署跑完（执行器在后台线程）。"""
    import time as _time

    from apps.delivery.models import Deployment

    deadline = _time.time() + timeout
    while _time.time() < deadline:
        deployment = Deployment.objects.get(id=deployment_id)
        if deployment.status not in Deployment.ACTIVE_STATUSES:
            return deployment
        _time.sleep(0.1)
    raise AssertionError(f"deployment {deployment_id} 超时未结束")


def main():
    prepare_database()
    team = Team.objects.get(slug="STAR")
    team_id = team.id
    Story.objects.filter(team=team, no_seq__gte=1024).delete()
    # 脚本若在中途中断，项目会残留并导致下次运行 slug 冲突；先清干净
    Project.objects.filter(
        team=team, slug__in=["SMOKE1", "SMOKE-SYNC", "GATE", "AI-REVIEW"]
    ).delete()
    review_project = gate_project(team)
    # 成员归位：脚本中途失败可能改了角色，或把人留在团队里，污染下一次运行
    TeamMember.objects.filter(team=team).exclude(
        user__username__in=["zhangsan", "lisi"]
    ).delete()
    TeamMember.objects.filter(team=team, user__username="lisi").update(
        role=TeamMember.ROLE_MEMBER
    )
    TeamMember.objects.filter(team=team, user__username="zhangsan").update(
        role=TeamMember.ROLE_OWNER
    )
    TeamCounter.objects.filter(team=team).update(last_no=1023)

    lisi_id = get_user_model().objects.get(username="lisi").id
    zhangsan_user = get_user_model().objects.get(username="zhangsan")
    wangwu_user = get_user_model().objects.get(username="wangwu")
    wangwu_id = get_user_model().objects.get(username="wangwu").id
    zhangsan, lisi, wangwu = login("zhangsan"), login("lisi"), login("wangwu")
    base = f"/api/v1/teams/{team_id}/stories/"
    checks = []

    response = zhangsan.get("/api/v1/teams/")
    assert response.status_code == 200 and response.data[0]["my_role"] == "owner"
    checks.append("团队列表与真实角色")

    payload = {
        "type": "feat",
        "title": "支持导出月报",
        "description": (
            '<p>运营需要按月导出项目汇总</p>'
            '<script>alert(1)</script>'
            '<img src="/media/stories/demo.png" onerror="alert(2)" alt="图">'
        ),
        "assignee_id": lisi_id,
        "priority": "high",
        # 这两个字段应被 Serializer 白名单直接丢弃
        "story_no": "STAR-9999",
        "status": "released",
    }
    response = zhangsan.post(base, payload, format="json")
    data = response.data
    assert response.status_code == 201, (response.status_code, data)
    assert data["story_no"] == "STAR-1024", data["story_no"]
    assert data["commit_title"] == "feat: 支持导出月报 --story=1024", data["commit_title"]
    assert data["status"] == "planning" and data["version"] == 1
    description = data["description"]
    assert "<p>" in description and "/media/stories/demo.png" in description
    assert "<script" not in description and "alert(1)" not in description
    assert "onerror" not in description
    story_id, version = data["id"], data["version"]
    checks.append("发号 / 白名单 / commit 标题 / 富文本服务端净化")

    response = move(zhangsan, base, story_id, "start", version)
    assert response.status_code == 201, (response.status_code, response.data)
    assert response.data["to_status"] == "developing" and response.data["version"] == 2
    version = response.data["version"]
    checks.append("开始开发直接流转（无需理由）")

    response = move(zhangsan, base, story_id, "start", version - 1)
    assert response.status_code == 409 and response.data["code"] == "VERSION_CONFLICT"
    checks.append("版本冲突统一 409")

    second = create(zhangsan, base, "修复导出月报空指针")
    second_id, second_version = second["id"], second["version"]
    response = move(zhangsan, base, second_id, "release", second_version)
    assert response.status_code == 409 and response.data["code"] == "TRANSITION_NOT_ALLOWED"
    checks.append("非法流转拦截")

    response = lisi.post(
        f"{base}{second_id}/transitions/",
        {"action": "start", "version": second_version, "role": "admin"},
        format="json",
    )
    assert response.status_code == 403 and response.data["code"] == "NOT_ASSIGNEE", response.data
    checks.append("伪造角色被拦（非负责人只能轮转自己负责的单）")

    response = wangwu.get(base)
    assert response.status_code == 403 and response.data["code"] == "NOT_TEAM_MEMBER"
    checks.append("非成员被拦")

    response = zhangsan.post(base, {"type": "hack", "title": "x"}, format="json")
    assert response.status_code == 400 and response.data["code"] == "INVALID_STORY_TYPE"
    checks.append("需求类型枚举")

    response = zhangsan.post(
        base, {"type": "fix", "title": '导出"月报"含 $HOME 与 `cmd`'}, format="json"
    )
    title = response.data["commit_title"]
    assert "\n" not in title and '"' not in title and "$" not in title and "`" not in title, title
    checks.append("commit 标题特殊字符清洗")

    response = zhangsan.get(f"{base}999999/")
    assert response.status_code == 404 and response.data["code"] == "STORY_NOT_FOUND"
    response = zhangsan.post(f"{base}{story_id}/commits/", {}, format="json")
    assert response.status_code == 404
    checks.append("跨团队 404 / 无 commit 写接口")

    response = move(zhangsan, base, story_id, "submit_test", version)
    assert response.status_code == 201 and response.data["to_status"] == "pending_test", response.data
    version = response.data["version"]
    response = move(zhangsan, base, story_id, "submit_accept", version)
    assert response.status_code == 201 and response.data["to_status"] == "pending_accept", response.data
    version = response.data["version"]
    checks.append("待测试 → 待验收 直接流转")

    response = move(lisi, base, story_id, "accept", version)
    assert response.status_code == 403 and response.data["code"] == "ROLE_NOT_ALLOWED"
    # 未关联变更集时，即使是负责人也不能验收通过
    response = move(zhangsan, base, story_id, "accept", version)
    assert response.status_code == 409 and response.data["code"] == "CODE_REVIEW_GATE", response.data
    checks.append("未评审 / 无变更集不能验收")

    response = move(zhangsan, base, story_id, "accept_reject", version)
    assert response.status_code == 400 and response.data["code"] == "INVALID_PARAM"
    response = move(
        zhangsan, base, story_id, "accept_reject", version, "验收口径未满足，打回开发"
    )
    assert response.status_code == 201 and response.data["to_status"] == "developing", response.data
    version = response.data["version"]
    checks.append("验收仅评审角色可执行 / 验收打回必须写明理由")

    for action in ("submit_test", "submit_accept"):
        response = move(zhangsan, base, story_id, action, version)
        assert response.status_code == 201, (action, response.status_code, response.data)
        version = response.data["version"]
    attach_change_set(
        Story.objects.get(id=story_id),
        review_project,
        zhangsan_user,
        reviewer=zhangsan_user,
    )
    response = move(zhangsan, base, story_id, "accept", version)
    assert response.status_code == 201 and response.data["to_status"] == "accepted", response.data
    version = response.data["version"]
    response = move(zhangsan, base, story_id, "release", version)
    assert response.status_code == 201 and response.data["to_status"] == "released", response.data
    checks.append("评审通过后验收通过 → 发布")

    third = create(zhangsan, base, "暂停演示单")
    third_id, third_version = third["id"], third["version"]
    response = move(zhangsan, base, third_id, "suspend", third_version)
    assert response.status_code == 400 and response.data["code"] == "INVALID_PARAM"
    response = move(zhangsan, base, third_id, "suspend", third_version, "等待外部接口确认")
    assert response.status_code == 201 and response.data["to_status"] == "suspended", response.data
    checks.append("暂停 / 暂缓必须写明理由")

    response = lisi.delete(f"{base}{third_id}/")
    assert response.status_code == 403 and response.data["code"] == "ROLE_NOT_ALLOWED"
    response = zhangsan.delete(f"{base}{third_id}/")
    assert response.status_code == 204, (response.status_code, response.data)
    response = zhangsan.get(f"{base}{third_id}/")
    assert response.status_code == 404 and response.data["code"] == "STORY_NOT_FOUND"
    response = zhangsan.get(base)
    assert third_id not in [row["id"] for row in response.data["results"]]
    checks.append("删除权限 / 软删后列表与详情均不可见")

    response = zhangsan.get(f"{base}stats/")
    assert response.status_code == 200, (response.status_code, response.data)
    stats = response.data
    for key in (
        "total", "status_distribution", "priority_distribution", "member_load",
        "trend", "mine", "pending_accept", "completion_rate",
    ):
        assert key in stats, key
    assert any(row["status"] == "pending_accept" for row in stats["status_distribution"])
    assert stats["mine"]["user"]["username"] == "zhangsan"
    assert len(stats["trend"]) == 7
    # 成员负载以「我」为第一视角：当前用户置顶，其余成员保持原有排序
    member_load = stats["member_load"]
    assert member_load and member_load[0]["is_me"] is True, member_load
    assert member_load[0]["user"]["username"] == "zhangsan", member_load[0]
    others = member_load[1:]
    assert others == sorted(
        others, key=lambda row: (-row["total"], row["user"]["username"])
    ), others
    checks.append("团队 + 个人指标看板接口")

    response = zhangsan.post(
        f"{base}media/",
        {
            "file": SimpleUploadedFile(
                "demo.png", b"\x89PNG\r\n\x1a\ndemo", content_type="image/png"
            )
        },
        format="multipart",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    assert response.data["kind"] == "image" and response.data["url"].startswith("/media/")
    media_url = response.data["url"]
    assert zhangsan.get(media_url).status_code == 200
    response = zhangsan.post(
        f"{base}media/",
        {
            "file": SimpleUploadedFile(
                "bad.exe", b"x", content_type="application/octet-stream"
            )
        },
        format="multipart",
    )
    assert response.status_code == 400 and response.data["code"] == "INVALID_FILE_TYPE"
    checks.append("图片上传 / 扩展名白名单 / 媒体可访问")

    TeamMember.objects.update_or_create(
        team=team,
        user_id=wangwu_id,
        defaults={"role": TeamMember.ROLE_ACCEPTOR},
    )
    fourth = create(zhangsan, base, "验收负责人可发布演示单", assignee_id=lisi_id)
    fourth_id, fourth_version = fourth["id"], fourth["version"]
    for action in ("start", "submit_test", "submit_accept"):
        response = move(zhangsan, base, fourth_id, action, fourth_version)
        assert response.status_code == 201, (action, response.status_code, response.data)
        fourth_version = response.data["version"]
    fourth_set = attach_change_set(
        Story.objects.get(id=fourth_id), review_project, zhangsan_user
    )
    # 普通成员不能下评审结论
    response = lisi.post(
        f"/api/v1/teams/{team_id}/code/change-sets/{fourth_set.id}/reviews/",
        {"verdict": "approve"},
        format="json",
    )
    assert response.status_code == 403 and response.data["code"] == "REVIEWER_ROLE_REQUIRED", response.data
    # 验收负责人可以评审并发布
    response = wangwu.post(
        f"/api/v1/teams/{team_id}/code/change-sets/{fourth_set.id}/reviews/",
        {"verdict": "approve", "summary": "验收负责人评审通过"},
        format="json",
    )
    assert response.status_code == 201 and response.data["status"] == "approved", response.data
    response = move(wangwu, base, fourth_id, "accept", fourth_version)
    assert response.status_code == 201 and response.data["to_status"] == "accepted", response.data
    fourth_version = response.data["version"]
    response = move(wangwu, base, fourth_id, "release", fourth_version)
    assert response.status_code == 201 and response.data["to_status"] == "released", response.data
    checks.append("评审角色限制 / 验收负责人可评审、验收并发布")

    # 自审回避：团队里还有别的评审人时必须交给对方；唯一评审人允许自审
    from apps.code.review_service import submit_review
    from apps.common.exceptions import ApiError as ReviewApiError

    try:
        submit_review(
            fourth_set,
            zhangsan_user,
            TeamMember.ROLE_OWNER,
            CodeReview.VERDICT_APPROVE,
            "",
        )
    except ReviewApiError as exc:
        assert exc.code == "SELF_APPROVE_NOT_ALLOWED", exc.code
    else:
        raise AssertionError("有其他评审人时不应允许自审通过")

    solo_team = Team.objects.create(
        name="单人验收团队", slug="SOLO-SMOKE", owner=zhangsan_user
    )
    TeamMember.objects.create(
        team=solo_team, user=zhangsan_user, role=TeamMember.ROLE_OWNER
    )
    solo_project = Project.objects.create(
        team=solo_team,
        name="单人项目",
        slug="SOLO",
        repo_url="",
        clone_url="",
    )
    solo_story = Story.objects.create(
        team=solo_team,
        project=solo_project,
        story_no="SOLO-1",
        no_seq=1,
        type="feat",
        title="唯一评审人自审",
        status="pending_accept",
        priority="p2",
        creator=zhangsan_user,
        branch_name="feature/solo",
    )
    solo_set = ChangeSet.objects.create(
        project=solo_project,
        story=solo_story,
        branch_name="feature/solo",
        base_branch="main",
        head_sha=GATE_SHA,
        fork_point_sha=GATE_SHA,
        title="唯一评审人自审",
        creator=zhangsan_user,
        status=ChangeSet.STATUS_IN_REVIEW,
    )
    solo_review = submit_review(
        solo_set,
        zhangsan_user,
        TeamMember.ROLE_OWNER,
        CodeReview.VERDICT_APPROVE,
        "团队内没有其他评审人，允许自审",
    )
    assert solo_review.verdict == CodeReview.VERDICT_APPROVE
    solo_set.refresh_from_db()
    assert solo_set.status == ChangeSet.STATUS_APPROVED
    solo_team.delete()
    checks.append("自审回避：有其他评审人必须回避，唯一评审人允许自审")

    # 需求单负责人可以推进自己负责的单子
    sixth = create(zhangsan, base, "负责人自主推进演示单", assignee_id=lisi_id)
    for action in ("start", "submit_test", "submit_accept"):
        response = move(lisi, base, sixth["id"], action, sixth["version"])
        assert response.status_code == 201, (action, response.status_code, response.data)
        sixth["version"] = response.data["version"]
    checks.append("需求单负责人可推进自己负责的单子")

    # 验收负责人也可以评审并发布（管理员角色已并入 owner）
    fifth = create(zhangsan, base, "验收负责人可发布演示单", assignee_id=wangwu_id)
    TeamMember.objects.filter(team=team, user_id=wangwu_id).update(
        role=TeamMember.ROLE_ACCEPTOR
    )
    for action in ("start", "submit_test", "submit_accept"):
        response = move(wangwu, base, fifth["id"], action, fifth["version"])
        assert response.status_code == 201, (action, response.status_code, response.data)
        fifth["version"] = response.data["version"]
    fifth_set = attach_change_set(
        Story.objects.get(id=fifth["id"]), review_project, zhangsan_user
    )
    response = wangwu.post(
        f"/api/v1/teams/{team_id}/code/change-sets/{fifth_set.id}/reviews/",
        {"verdict": "approve", "summary": "验收负责人评审通过"},
        format="json",
    )
    assert response.status_code == 201 and response.data["status"] == "approved", response.data
    response = move(wangwu, base, fifth["id"], "accept", fifth["version"])
    assert response.status_code == 201 and response.data["to_status"] == "accepted", response.data
    fifth["version"] = response.data["version"]
    response = move(wangwu, base, fifth["id"], "release", fifth["version"])
    assert response.status_code == 201 and response.data["to_status"] == "released", response.data

    # 管理员能推进，但单子还没负责人时要先指定负责人
    response = move(zhangsan, base, second_id, "start", second_version)
    assert response.status_code == 409 and response.data["code"] == "TRANSITION_NOT_ALLOWED"
    TeamMember.objects.filter(team=team, user_id=wangwu_id).delete()
    checks.append("验收由负责人 / 管理员 / 验收负责人执行，普通成员不能越权")

    response = zhangsan.patch(
        f"/api/v1/teams/{team_id}/members/{lisi_id}/",
        {"role": TeamMember.ROLE_ACCEPTOR},
        format="json",
    )
    assert response.status_code == 200 and response.data["role"] == "acceptor", response.data
    response = zhangsan.patch(
        f"/api/v1/teams/{team_id}/members/{lisi_id}/",
        {"role": TeamMember.ROLE_MEMBER},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    checks.append("管理员可指派 / 取消验收负责人角色")

    response = zhangsan.patch(
        f"/api/v1/teams/{team_id}/",
        {"name": "星河项目组", "git_repo_url": "https://example.com/org/star.git"},
        format="json",
    )
    assert response.status_code == 200 and response.data["git_repo_url"].endswith("star.git"), response.data
    response = zhangsan.patch(
        f"/api/v1/teams/{team_id}/", {"git_repo_url": "javascript:alert(1)"}, format="json"
    )
    assert response.status_code == 400, (response.status_code, response.data)
    response = lisi.delete(f"/api/v1/teams/{team_id}/")
    assert response.status_code == 403, (response.status_code, response.data)
    checks.append("Git 仓库绑定 / 非法地址拦截 / 删除团队仅限创建者")

    # 团队创建只对团队管理员开放（资格来自平台超管发放的管理员密钥）
    blocked = lisi.post(
        "/api/v1/teams/", {"name": "越权团队", "slug": "DENY"}, format="json"
    )
    assert blocked.status_code == 403, (blocked.status_code, blocked.data)
    assert blocked.data["code"] == "TEAM_CREATE_FORBIDDEN", blocked.data
    zhangsan_profile, _ = UserProfile.objects.get_or_create(user=zhangsan_user)
    zhangsan_profile.is_team_admin = True
    zhangsan_profile.save(update_fields=["is_team_admin"])

    temp = zhangsan.post(
        "/api/v1/teams/",
        {"name": "临时团队", "slug": "TMP1", "git_repo_url": "git@example.com:org/tmp.git"},
        format="json",
    )
    assert temp.status_code == 201, (temp.status_code, temp.data)
    temp_id = temp.data["id"]
    response = zhangsan.delete(f"/api/v1/teams/{temp_id}/")
    assert response.status_code == 204, (response.status_code, response.data)
    assert not Team.objects.filter(id=temp_id).exists()
    checks.append("创建团队可带仓库地址 / 创建者可删除团队")

    # 代码工程：团队 → 项目 → 需求单 → 开发分支 → 相对 main 的 commit
    code = f"/api/v1/teams/{team_id}/code/"
    project = zhangsan.post(
        code + "projects/",
        {
            "name": "烟测项目",
            "slug": "SMOKE1",
            "repo_url": "https://github.com/example/smoke-repo.git",
            "main_branch": "main",
        },
        format="json",
    )
    assert project.status_code == 201, (project.status_code, project.data)
    project_id = project.data["id"]
    response = zhangsan.get(code + "projects/")
    assert response.status_code == 200 and any(row["id"] == project_id for row in response.data)

    linked = create(
        zhangsan, base, "代码工程链路演示单",
        project_id=project_id, branch_name="feature/smoke-1",
    )
    linked_id = linked["id"]
    assert linked["branch_name"] == "feature/smoke-1" and linked["base_branch"] == "main", linked
    checks.append("项目创建 / 需求单绑定开发分支并快照 main 基线")

    commits = [
        {
            "sha": "a1b2c3d4e5f60718293a4b5c6d7e8f90123456789a",
            "title": "feat: 代码工程链路 --story=1024",
            "author": "zhangsan",
            "additions": 42,
            "deletions": 5,
            "files_changed": 3,
        },
        {
            "sha": "b2c3d4e5f60718293a4b5c6d7e8f90123456789ab0",
            "title": "test: 补充链路用例",
            "author": "lisi",
            "additions": 18,
            "deletions": 2,
            "files_changed": 2,
        },
    ]
    import_payload = {
        "project_id": project_id,
        "story_id": linked_id,
        "branch_name": "feature/smoke-1",
        "base_branch": "main",
        "commits": commits,
    }
    response = zhangsan.post(code + "commits/", import_payload, format="json")
    assert response.status_code == 201 and response.data["created"] == 2, response.data
    response = zhangsan.post(code + "commits/", import_payload, format="json")
    assert response.status_code == 201 and response.data["created"] == 0, response.data
    response = lisi.post(code + "commits/", import_payload, format="json")
    assert response.status_code == 403, (response.status_code, response.data)
    checks.append("commit 导入去重 / 仅管理员可导入")

    response = zhangsan.get(code + "commits/", {"story_id": linked_id})
    assert response.status_code == 200 and response.data["summary"]["total"] == 2, response.data
    assert response.data["summary"]["additions"] == 60
    assert response.data["summary"]["files_changed"] == 5
    response = zhangsan.get(code + f"commits/{commits[0]['sha']}/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["story_brief"]["story_no"] == linked["story_no"], response.data
    assert "/commit/" in response.data["repo_links"]["commit"]
    checks.append("commit 列表总信息 / 详情与外链")

    response = zhangsan.get(f"{base}{linked_id}/")
    summary = response.data["branch_summary"]
    assert summary["branch_name"] == "feature/smoke-1" and summary["base_branch"] == "main", summary
    assert summary["total"] == 2 and summary["additions"] == 60, summary
    assert summary["author_count"] == 2, summary
    assert summary["repo_links"]["branch"].endswith("feature/smoke-1"), summary
    assert "compare/main...feature/smoke-1" in summary["repo_links"]["compare"], summary
    checks.append("需求单详情返回分支汇总与跳转链接")

    response = zhangsan.post(code + "sync-branch/", {"story_id": linked_id}, format="json")
    assert response.status_code == 400 and response.data["code"] == "LOCAL_REPO_MISSING", response.data
    response = zhangsan.delete(code + f"projects/{project_id}/")
    assert response.status_code == 204, (response.status_code, response.data)
    checks.append("本地仓库未配置时明确报错 / 项目可删除")

    # 项目隔离：需求列表 / 工作看板 / commit 列表都只返回当前项目的数据
    demo_project = zhangsan.get(code + "projects/").data[0]
    demo_project_id = demo_project["id"]
    response = zhangsan.get(base, {"project_id": demo_project_id})
    scoped_rows = response.data["results"]
    assert all(row["project"]["id"] == demo_project_id for row in scoped_rows), response.data
    response = zhangsan.get(f"{base}stats/", {"project_id": demo_project_id})
    assert response.status_code == 200 and response.data["project"]["id"] == demo_project_id, response.data
    assert response.data["total"] == len(scoped_rows), response.data
    response = zhangsan.get(code + "commits/", {"project_id": demo_project_id})
    assert response.status_code == 200 and all(
        row["project"] == demo_project_id for row in response.data["results"]
    ), response.data
    response = zhangsan.get(f"{base}stats/", {"project_id": 999999})
    assert response.status_code == 400, (response.status_code, response.data)
    checks.append("按项目隔离：需求列表 / 看板 / commit 只返回当前项目")

    # ---- 代码工程二期：分支实体 / 迁出点 / 提交树 / webhook ----
    import hashlib
    import hmac
    import json
    import subprocess
    import tempfile
    from pathlib import Path

    from apps.code.models import CodeBranch, SyncTask
    from apps.code.sync_service import sync_branch

    # 上次运行若中途中断，项目可能残留；先清掉，保证脚本可重复执行
    Project.objects.filter(team=team, slug="SMOKE-SYNC").delete()

    def git_run(path, *args):
        subprocess.run(
            ["git", "-C", path, *args], check=True, capture_output=True, text=True
        )

    def git_out(path, *args):
        return subprocess.run(
            ["git", "-C", path, *args], check=True, capture_output=True, text=True
        ).stdout.strip()

    def make_repo(story_seq):
        """真实 git 仓库：main 一个基线提交 + feature 分支一个开发提交。"""
        path = tempfile.mkdtemp(prefix="collab-smoke-repo-")
        git_run(path, "init", "-b", "main")
        git_run(path, "config", "user.name", "smoke")
        git_run(path, "config", "user.email", "smoke@example.com")
        Path(path, "a.txt").write_text("base\n", encoding="utf-8")
        git_run(path, "add", ".")
        git_run(path, "commit", "-m", "feat: 基线提交 --story=1016")
        base_sha = git_out(path, "rev-parse", "HEAD")
        git_run(path, "checkout", "-b", "feature/smoke-1")
        Path(path, "b.txt").write_text("feature\n", encoding="utf-8")
        git_run(path, "add", ".")
        git_run(path, "commit", "-m", f"feat: 支持导出月报 --story={story_seq}")
        head_sha = git_out(path, "rev-parse", "HEAD")
        return path, base_sha, head_sha

    response = zhangsan.post(
        code + "projects/",
        {
            "name": "同步演示项目",
            "slug": "SMOKE-SYNC",
            "repo_url": "https://github.com/example/smoke-sync.git",
            "main_branch": "main",
            "sync_enabled": True,
        },
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    sync_project_id = response.data["id"]
    assert response.data["webhook_token"], "项目创建后应生成 webhook token"
    checks.append("项目创建生成 webhook token")

    synced_story = create(
        zhangsan,
        base,
        "支持导出月报",
        project_id=sync_project_id,
        branch_name="feature/smoke-1",
    )
    repo_path, base_sha, head_sha = make_repo(synced_story["no_seq"])

    response = zhangsan.patch(
        code + f"projects/{sync_project_id}/",
        {"clone_url": repo_path},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)

    project_row = Project.objects.get(id=sync_project_id)
    result = sync_branch(project_row, "feature/smoke-1", source="manual")
    assert result["fork_point"] == base_sha, result
    assert result["total"] == 1, result
    branch_row = CodeBranch.objects.get(
        project_id=sync_project_id, name="feature/smoke-1"
    )
    assert branch_row.head_sha == head_sha, branch_row.head_sha
    assert branch_row.last_sync_status == CodeBranch.STATUS_OK, branch_row.last_sync_status
    commit_row = BranchCommit.objects.get(project_id=sync_project_id, sha=head_sha)
    assert commit_row.parent_shas == [base_sha], commit_row.parent_shas
    assert commit_row.source == "manual", commit_row.source
    assert commit_row.story_id == synced_story["id"], commit_row.story_id
    checks.append("迁出点 merge-base / 父提交落库 / 需求单自动关联")

    response = zhangsan.get(code + "branches/", {"project_id": sync_project_id})
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["summary"]["branches"] == 1, response.data
    assert response.data["results"][0]["fork_short_sha"] == base_sha[:8], response.data
    checks.append("分支列表返回迁出点与同步状态")

    response = zhangsan.get(
        code + "graph/", {"project_id": sync_project_id, "branch": "feature/smoke-1"}
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["fork_point"] == base_sha, response.data
    assert len(response.data["nodes"]) == 1, response.data
    node = response.data["nodes"][0]
    assert node["parents"] == [base_sha], node
    assert node["story_no"] == synced_story["story_no"], node
    checks.append("提交树接口：迁出点、父提交、需求单回填")

    response = zhangsan.get(code + f"commits/{head_sha}/diff/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert any(item["path"] == "b.txt" for item in response.data["files"]), response.data
    checks.append("commit 变更详情实时取自镜像仓库")

    token = Project.objects.get(id=sync_project_id).webhook_token
    os.environ["GIT_WEBHOOK_SECRET"] = "smoke-secret"
    payload = json.dumps(
        {"ref": "refs/heads/feature/smoke-1", "after": head_sha}
    ).encode()
    bad = zhangsan.post(
        f"/api/v1/webhooks/git/{token}/", payload, content_type="application/json"
    )
    assert bad.status_code == 401, (bad.status_code, bad.data)
    signature = "sha256=" + hmac.new(
        b"smoke-secret", payload, hashlib.sha256
    ).hexdigest()
    good = zhangsan.post(
        f"/api/v1/webhooks/git/{token}/",
        payload,
        content_type="application/json",
        HTTP_X_GITHUB_EVENT="push",
        HTTP_X_HUB_SIGNATURE_256=signature,
    )
    assert good.status_code == 202, (good.status_code, good.data)
    assert SyncTask.objects.filter(
        project_id=sync_project_id, branch_name="feature/smoke-1"
    ).exists()
    os.environ.pop("GIT_WEBHOOK_SECRET", None)
    checks.append("webhook 验签：伪造签名拒绝 / 正确签名入队")

    response = wangwu.get(
        code + "graph/", {"project_id": sync_project_id, "branch": "feature/smoke-1"}
    )
    assert response.status_code == 403, (response.status_code, response.data)
    checks.append("非团队成员访问提交树被拦")

    # ---- 站内通知：指派与状态流转触发、幂等、已读 ----
    from apps.notifications.models import Notification

    lisi_user = get_user_model().objects.get(username="lisi")
    zhangsan_user = get_user_model().objects.get(username="zhangsan")
    # 通知不随需求单软删清理，重跑前先清干净再断言数量
    Notification.objects.filter(user__in=[lisi_user, zhangsan_user]).delete()

    notice_story = create(
        zhangsan, base, "通知验证单", assignee_id=lisi_user.id
    )
    response = lisi.get("/api/v1/notifications/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["unread_count"] == 1, response.data
    notice = response.data["results"][0]
    assert notice["event_type"] == "story_assigned", notice
    assert notice["title"].endswith(notice_story["story_no"]), notice
    assert notice["is_read"] is False, notice

    # 改标题但不动负责人 → 不该产生新通知（负责人没变）
    response = zhangsan.patch(
        f"{base}{notice_story['id']}/",
        {"version": notice_story["version"], "title": "通知验证单（改标题）"},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    current_version = response.data["version"]
    assert lisi.get("/api/v1/notifications/unread-count/").data["unread_count"] == 1

    # 标记已读
    response = lisi.post(f"/api/v1/notifications/{notice['id']}/read/")
    assert response.status_code == 200 and response.data["marked"] is True, response.data
    assert lisi.get("/api/v1/notifications/unread-count/").data["unread_count"] == 0

    # 状态流转 → 负责人收到状态变更通知
    response = move(zhangsan, base, notice_story["id"], "start", current_version)
    assert response.status_code == 201, (response.status_code, response.data)
    rows = lisi.get("/api/v1/notifications/").data["results"]
    status_notices = [row for row in rows if row["event_type"] == "story_status_changed"]
    assert status_notices, rows
    assert "状态变为" in status_notices[0]["title"], status_notices[0]
    checks.append("站内通知：指派/状态流转触发 / 幂等 / 标记已读")

    # ---- AI 代码评审（AICR）---------------------------------------------
    import json
    from pathlib import Path as _Path

    from apps.ai_review.models import AIReviewRun
    from apps.ai_review.providers import ScriptedProvider
    from apps.ai_review.service import review_summary, trigger_review
    from apps.code.models import ReviewComment
    from apps.code.review_service import (
        build_readiness,
        create_or_refresh_change_set,
    )

    # 把团队默认智能体临时钉到本地桩：烟测绝不能真的调用线上模型花 token
    from apps.agents.models import Agent as SmokeAgent

    previous_default_id = (
        SmokeAgent.objects.filter(team=team, kind="code_review", is_default=True)
        .exclude(slug__startswith="smoke-")
        .values_list("id", flat=True)
        .first()
    )
    SmokeAgent.objects.filter(team=team, slug__startswith="smoke-").delete()
    SmokeAgent.objects.create(
        team=team,
        name="烟测桩",
        slug="smoke-pin",
        provider="fixture",
        model="fixture",
        status="published",
        enabled=True,
        is_default=True,
        created_by=zhangsan_user,
    )

    ai_repo = tempfile.mkdtemp(prefix="collab-smoke-ai-")
    base_source = "\n".join(
        f"def handler_{index}():\n    return {index}" for index in range(1, 6)
    )
    feature_source = base_source + (
        "\ndef export_month(request):\n"
        "    story = Story.objects.filter(team_id=request.team_id, id=request.sid).first()\n"
        "    return Response(export(story))\n"
    )
    git_run(ai_repo, "init", "-b", "main")
    git_run(ai_repo, "config", "user.name", "smoke")
    git_run(ai_repo, "config", "user.email", "smoke@example.com")
    _Path(ai_repo, "app.py").write_text(base_source + "\n", encoding="utf-8")
    git_run(ai_repo, "add", ".")
    git_run(ai_repo, "commit", "-m", "feat: 基线提交")
    git_run(ai_repo, "checkout", "-b", "feature/ai-1024")
    _Path(ai_repo, "app.py").write_text(feature_source, encoding="utf-8")
    _Path(ai_repo, "exporter.py").write_text(
        "def build_rows(month):\n    return [month]\n", encoding="utf-8"
    )
    git_run(ai_repo, "add", ".")
    git_run(ai_repo, "commit", "-m", "feat: 支持导出月报 --story=1099")

    ai_project = Project.objects.create(
        team=team,
        name="AI 评审演示项目",
        slug="AI-REVIEW",
        repo_url="",
        clone_url=ai_repo,
        main_branch="main",
    )
    # 每次烟测的仓库路径都不同，清掉旧镜像保证读到最新内容
    import shutil as _shutil

    from apps.code import git_ops as _git_ops

    _shutil.rmtree(_git_ops.mirror_path(ai_project), ignore_errors=True)
    ai_story = create(
        zhangsan,
        base,
        "支持导出月报（AI 评审）",
        project_id=ai_project.id,
        branch_name="feature/ai-1024",
        assignee_id=lisi_id,
        acceptance_criteria=[
            {"text": "支持按月份导出 CSV"},
            {"text": "空结果返回 404 并提示该月无数据"},
            {"text": "导出行为写入操作日志"},
        ],
    )
    assert len(ai_story["acceptance_criteria"]) == 3, ai_story
    version = ai_story["version"]
    for action in ("start", "submit_test", "submit_accept"):
        response = move(zhangsan, base, ai_story["id"], action, version)
        assert response.status_code == 201, (response.status_code, response.data)
        version = response.data["version"]

    ai_set = ChangeSet.objects.get(story_id=ai_story["id"])
    assert ai_set.head_sha, "进入待验收后应自动建变更集并算出 head"
    # 自动首评在事务提交后由后台线程执行，等它落库（最多 20 秒）
    import time as _time

    deadline = _time.time() + 20
    first_run = None
    while _time.time() < deadline:
        first_run = (
            AIReviewRun.objects.filter(change_set=ai_set)
            .order_by("-id")
            .first()
        )
        if first_run and first_run.status in (
            AIReviewRun.STATUS_DONE,
            AIReviewRun.STATUS_FAILED,
        ):
            break
        _time.sleep(0.3)
    assert first_run is not None, "进入待验收应自动触发首评"
    assert first_run.status == AIReviewRun.STATUS_DONE, first_run.error
    assert first_run.trigger == AIReviewRun.TRIGGER_AUTO_FIRST
    assert first_run.verdict == AIReviewRun.VERDICT_INSUFFICIENT, first_run.verdict
    assert not ReviewComment.objects.filter(change_set=ai_set).exists()
    checks.append("AICR：进入待验收自动首评 / 桩模型不编造意见（无法判断）")

    # 同一 head 的自动评审幂等：不会重复烧 token
    again = trigger_review(ai_set, trigger=AIReviewRun.TRIGGER_AUTO_FIRST)
    assert again.id == first_run.id, (again.id, first_run.id)
    checks.append("AICR：自动评审按 head 幂等")

    # 真实结论：行号越界的意见被丢弃，安全六类补齐
    payload = {
        "summary": "新增导出接口；空数据分支未实现，接口缺团队归属校验",
        "requirement_coverage": [
            {
                "requirement": "支持按月份导出 CSV",
                "status": "satisfied",
                "evidence": "app.py:11",
                "confidence": "high",
            },
            {
                "requirement": "空结果返回 404 并提示该月无数据",
                "status": "violated",
                "evidence": "app.py:13",
                "confidence": "high",
            },
            {
                "requirement": "导出行为写入操作日志",
                "status": "unknown",
                "evidence": "",
                "confidence": "low",
                "missing_info": "未找到 operation_log 调用",
            },
        ],
        "security_check": [
            {
                "category": "authz",
                "status": "finding",
                "evidence": "app.py:11",
                "note": "按 sid 直取，未见团队归属校验",
            },
            {"category": "xss", "status": "pass", "note": "无新增渲染点"},
            {"category": "secret", "status": "pass", "note": "无硬编码凭据"},
            {"category": "sql", "status": "pass", "note": "仅 ORM"},
            {"category": "path", "status": "pass", "note": "路径服务端拼接"},
            {"category": "exec", "status": "na", "note": "本次未涉及"},
        ],
        "issues": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "severity": "major",
                "category": "correctness",
                "title": "空结果仍返回 200",
                "evidence": "第 13 行未判空",
                "impact": "前端分不清无数据与失败",
                "suggestion": "空结果返回 404",
                "confidence": "high",
                "violates": "空结果返回 404 并提示该月无数据",
            },
            {
                "file_path": "app.py",
                "line_no": 11,
                "severity": "p1",
                "category": "security",
                "title": "可能跨团队导出",
                "evidence": "第 11 行按 id 直取",
                "impact": "猜到 id 即可导出别团队数据",
                "suggestion": "复用团队归属校验",
                "confidence": "high",
            },
            {
                "file_path": "app.py",
                "line_no": 999,
                "severity": "p2",
                "category": "redundancy",
                "title": "行号越界应被丢弃",
                "suggestion": "不会落库",
            },
        ],
        "not_covered": ["未接入 CI", "前后端契约未校验"],
    }
    run2 = trigger_review(
        ai_set,
        trigger=AIReviewRun.TRIGGER_MANUAL,
        force=True,
        provider=ScriptedProvider([{"content": json.dumps(payload)}]),
    )
    assert run2.status == AIReviewRun.STATUS_DONE, run2.error
    assert run2.verdict == AIReviewRun.VERDICT_ISSUES, run2.verdict
    assert run2.counts["p1"] == 2, run2.counts
    assert run2.counts["dropped"] == 1, run2.counts
    assert len(run2.security_check) == 6, run2.security_check
    assert [row["status"] for row in run2.security_check].count("pass") == 4
    ai_comments = list(
        ReviewComment.objects.filter(change_set=ai_set).order_by("line_no")
    )
    assert len(ai_comments) == 2, [row.line_no for row in ai_comments]
    assert all("【建议】" in row.body for row in ai_comments)
    assert ai_comments[0].severity == "p1" and ai_comments[1].severity == "p1"
    checks.append("AICR：severity 归一 / 越界行号丢弃 / 安全六类补齐 / 五段式正文")

    # AI 意见不阻断验收；只有「P0 且人工确认」才进硬门禁
    gate = build_readiness(ai_set)
    assert gate["open_comments"] == 0, gate
    ai_items = {item["key"]: item for item in gate["items"]}
    assert ai_items["ai"]["ok"] is True and ai_items["ai"]["skipped"] is False
    p0_comment = ai_comments[0]
    p0_comment.severity = ReviewComment.SEVERITY_P0
    p0_comment.confirmed_by_human = True
    p0_comment.save(update_fields=["severity", "confirmed_by_human"])
    gate = build_readiness(ai_set)
    assert gate["open_comments"] == 1 and not gate["ready"], gate
    checks.append("AICR：AI 意见默认不阻断 / 人工确认的 P0 才阻断")

    # 复评：上轮意见沿用（仍存在）、已修复单列，不重复建行
    ai_comments[0].severity = ReviewComment.SEVERITY_P1
    ai_comments[0].save(update_fields=["severity"])
    payload2 = {
        "summary": "空数据分支仍未处理",
        "requirement_coverage": [
            {"requirement": "支持按月份导出 CSV", "status": "satisfied"},
            {"requirement": "空结果返回 404 并提示该月无数据", "status": "violated"},
            {"requirement": "导出行为写入操作日志", "status": "satisfied"},
        ],
        "security_check": [
            {"category": "authz", "status": "pass", "note": "已补团队校验"},
            {"category": "xss", "status": "pass"},
            {"category": "secret", "status": "pass"},
            {"category": "sql", "status": "pass"},
            {"category": "path", "status": "pass"},
            {"category": "exec", "status": "na"},
        ],
        "issues": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "severity": "p1",
                "category": "correctness",
                "title": "空结果仍返回 200",
                "evidence": "第 13 行未判空",
                "suggestion": "空结果返回 404",
                "confidence": "high",
            }
        ],
        "fixed_previous": [ai_comments[0].id],
    }
    run3 = trigger_review(
        ai_set,
        trigger=AIReviewRun.TRIGGER_MANUAL,
        force=True,
        provider=ScriptedProvider([{"content": json.dumps(payload2)}]),
    )
    assert run3.status == AIReviewRun.STATUS_DONE, run3.error
    assert run3.counts["persisting"] == 1, run3.counts
    assert run3.counts["fixed"] == 1, run3.counts
    assert run3.counts["new"] == 0, run3.counts
    assert ReviewComment.objects.filter(change_set=ai_set).count() == 2
    ai_comments[1].refresh_from_db()
    ai_comments[0].refresh_from_db()
    assert ai_comments[1].issue_state == "persisting", ai_comments[1].issue_state
    assert ai_comments[0].issue_state == "fixed", ai_comments[0].issue_state
    checks.append("AICR：复评沿用上轮意见（仍存在/已修复），不重复建行")

    # Agent 接入：成员只读，负责人/管理员/验收负责人可改；密钥只回显掩码
    from apps.agents.models import Agent

    agents_url = f"/api/v1/teams/{team_id}/agents/"
    # 只清理烟测自己创建的智能体，绝不碰团队真实配置
    Agent.objects.filter(team=team, slug__startswith="smoke-").delete()
    response = lisi.post(
        agents_url,
        {
            "name": "成员不该能建",
            "slug": "lisi-agent",
            "provider": "fixture",
            "model": "fixture",
        },
        format="json",
    )
    assert response.status_code == 403, (response.status_code, response.data)
    response = zhangsan.post(
        agents_url,
        {
            "name": "烟测评审桩",
            "slug": "smoke-review-bot",
            "description": "检查越权、空数据分支与重复实现",
            "tags": ["代码评审", "安全"],
            "business": "研发效能",
            "prompt": "重点检查团队归属校验与空数据分支",
            "kind": "code_review",
            "provider": "fixture",
            "model": "fixture",
            "api_key": "sk-smoke-1234abcd",
            "note": "烟测夹具",
        },
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    agent_row = response.data
    assert "api_key" not in agent_row, agent_row
    assert agent_row["key_hint"] == "…abcd", agent_row["key_hint"]
    assert agent_row["status"] == "draft", agent_row["status"]
    assert agent_row["tags"] == ["代码评审", "安全"], agent_row["tags"]
    assert agent_row["owner"]["username"] == "zhangsan"
    stored = Agent.objects.get(id=agent_row["id"])
    assert "sk-smoke" not in stored.api_key_cipher
    assert stored.get_api_key() == "sk-smoke-1234abcd"

    # 草稿不能接入评审：先挡住，避免半成品被误用
    from apps.common.exceptions import ApiError as SmokeApiError

    try:
        trigger_review(ai_set, trigger="manual", force=True,
                       agent_id=agent_row["id"])
    except SmokeApiError as exc:
        assert exc.code == "AGENT_NOT_READY", exc.code
    else:
        raise AssertionError("草稿智能体不应能被评审使用")
    response = zhangsan.post(f"{agents_url}{agent_row['id']}/publish/publish/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["status"] == "published", response.data["status"]
    assert response.data["active_version"]["label"] == "1.0", response.data

    # 英文名 / 同名唯一；收藏与筛选
    response = zhangsan.post(
        agents_url,
        {
            "name": "另一个名字",
            "slug": "smoke-review-bot",
            "provider": "fixture",
            "model": "fixture",
        },
        format="json",
    )
    assert response.status_code == 400, (response.status_code, response.data)
    response = lisi.post(f"{agents_url}{agent_row['id']}/star/")
    assert response.status_code == 200 and response.data["starred"] is True, response.data
    assert response.data["star_count"] == 1, response.data
    response = lisi.get(agents_url, {"tab": "starred"})
    assert any(
        row["id"] == agent_row["id"] for row in response.data["results"]
    ), response.data["results"]
    assert response.data["counts"]["starred"] >= 1, response.data["counts"]
    assert lisi.get(agents_url, {"q": "smoke-review-bot"}).data["results"]

    TeamMember.objects.update_or_create(
        team=team,
        user=wangwu_user,
        defaults={"role": TeamMember.ROLE_ACCEPTOR},
    )
    response = wangwu.patch(
        f"{agents_url}{agent_row['id']}/", {"note": "验收人可改"}, format="json"
    )
    assert response.status_code == 200, (response.status_code, response.data)
    response = zhangsan.post(
        f"{agents_url}{agent_row['id']}/preview/",
        {"message": "你好"},
        format="json",
    )
    assert response.status_code == 200 and response.data["ok"] is True, response.data
    response = zhangsan.get(agents_url)
    assert response.status_code == 200, response.data
    assert any(
        row["slug"] == "smoke-review-bot" for row in response.data["results"]
    ), response.data
    assert response.data["can_manage"] is True
    assert response.data["providers"] and response.data["kinds"]
    assert "api_key_cipher" not in response.data["results"][0]
    assert lisi.get(agents_url).data["can_manage"] is False

    # 自定义 Prompt 会拼进系统提示词（硬规则不可被覆盖）
    from apps.ai_review.orchestrator import _system_prompt

    merged = _system_prompt(stored)
    assert "重点检查团队归属校验与空数据分支" in merged
    assert "只评审本次变更新增或修改的行" in merged
    checks.append("智能体平台：角色权限 / 密钥加密 / 草稿与发布 / 收藏筛选 / 预览")

    # 默认值预填 + 环境变量 Key 兜底（不联网，只校验客户端构造）
    response = zhangsan.get(agents_url)
    preset = response.data["presets"]["deepseek"]
    assert preset["base_url"] == "https://api.deepseek.com", preset
    assert "deepseek-flash" in preset["models"], preset

    from django.test import override_settings

    from apps.agents.service import build_provider

    probe = Agent(
        id=0,
        team=team,
        name="环境变量探测",
        slug="probe",
        provider="deepseek",
        model="deepseek-flash",
    )
    with override_settings(AI_API_KEY="sk-env-fallback"):
        provider = build_provider(probe)
        assert provider.api_key == "sk-env-fallback"
        assert provider.base_url == "https://api.deepseek.com", provider.base_url
        assert provider.model == "deepseek-flash"
    checks.append("智能体平台：厂商预设自动带出 / 环境变量 Key 兜底")

    run4 = trigger_review(
        ai_set, trigger="manual", force=True, agent_id=agent_row["id"]
    )
    run4 = wait_run(run4.id)
    assert run4.status == AIReviewRun.STATUS_DONE, run4.error
    assert run4.agent_id == agent_row["id"], run4.agent_id
    checks.append("Agent 接入：评审按所选 Agent 执行并记录归属")

    # 平台化：Spec 保存 → 发布快照 → 版本钉住 → 调用账本 → 度量可查
    from apps.agents import mcp as agent_mcp
    from apps.agents.models import AgentInvocation, AgentVersion, ToolCallLog

    response = zhangsan.patch(
        f"{agents_url}{agent_row['id']}/",
        {
            "prompt": "自定义系统提示词：只关注事务边界。",
            "spec": {
                "scene": "code_review",
                "instructions": "自定义系统提示词：只关注事务边界。",
                "tools": {"mode": "auto", "allow": ["read_file", "search_code"]},
                "limits": {"max_steps": 4, "timeout_seconds": 120},
                "pricing": {"output_per_1k": 0.002},
            },
        },
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert (
        response.data["spec"]["instructions"]
        == "自定义系统提示词：只关注事务边界。"
    ), response.data["spec"]["instructions"]
    assert "你是一名严谨的代码评审员" not in response.data["spec"]["instructions"]
    assert response.data["spec"]["tools"]["allow"] == [
        "read_file",
        "search_code",
    ], response.data["spec"]
    assert response.data["spec"]["limits"]["max_steps"] == 4
    assert response.data["has_unpublished_changes"] is True, response.data
    response = zhangsan.post(f"{agents_url}{agent_row['id']}/publish/publish/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["active_version"]["version"] >= 2, response.data
    assert response.data["active_version"]["label"] == "1.1", response.data
    assert response.data["has_unpublished_changes"] is False, response.data
    assert AgentVersion.objects.filter(agent_id=agent_row["id"]).exists()

    # 用户指定大版本：1.1 -> 2.0，版本号可跳号且必须单调递增
    response = zhangsan.post(
        f"{agents_url}{agent_row['id']}/publish/publish/",
        {"bump": "major", "major": 2, "minor": 0, "note": "契约变更"},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["active_version"]["label"] == "2.0", response.data
    response = zhangsan.post(
        f"{agents_url}{agent_row['id']}/publish/publish/",
        {"bump": "minor", "major": 1, "minor": 2},
        format="json",
    )
    assert response.status_code == 400, (response.status_code, response.data)
    assert response.data["code"] == "AGENT_VERSION_CONFLICT", response.data

    versions = zhangsan.get(f"{agents_url}{agent_row['id']}/versions/").data
    assert versions["results"] and versions["results"][0]["active"] is True
    assert versions["results"][0]["label"] == "2.0", versions["results"][0]

    manifest = zhangsan.get(
        f"{agents_url}{agent_row['id']}/manifest/"
    ).data
    assert manifest["spec"]["tools"]["allow"] == ["read_file", "search_code"]
    assert manifest["mcp"]["tools"] == ["read_file", "search_code"]
    assert manifest["mcp"]["endpoint"].endswith("/api/v1/mcp/")

    invocation = AgentInvocation.objects.filter(review_run_id=run4.id).first()
    assert invocation is not None, "每次评审必须留下调用账本"
    assert invocation.status == AgentInvocation.STATUS_DONE, invocation.status
    assert invocation.version_id == run4.agent_version_id
    assert run4.agent_version_id, "评审必须钉住发布版本"

    metrics = zhangsan.get(
        f"{agents_url}{agent_row['id']}/metrics/?days=30"
    ).data
    assert metrics["totals"]["runs"] >= 1, metrics["totals"]
    assert metrics["spec_digest"]["tools"] == ["read_file", "search_code"]
    assert metrics["recent"], metrics["recent"]

    # 工具白名单在会话层生效：未授权的工具直接拒绝，不进入仓库读取
    restricted = agent_mcp.ToolSession(
        None,
        spec={"tools": {"allow": ["get_story_context"], "max_calls": 2}},
    )
    denied = restricted.call("read_file", {"path": "app.py"})
    assert "未授权" in denied, denied

    # MCP 协议：initialize / tools/list / tools/call / 敏感路径拦截 / 无令牌 401
    token = agent_mcp.mint_session(
        team_id=team_id,
        agent_id=agent_row["id"],
        change_set_id=ai_set.id,
        scene="code_review",
        allow=["read_file", "search_code"],
        max_calls=2,
    )
    mcp_url = "/api/v1/mcp/"
    auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}
    # 独立客户端：复用登录态会把 Token 头覆写掉，MCP 这里只认 Bearer 会话令牌
    mcp_client = APIClient()
    response = mcp_client.post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        format="json",
        **auth,
    )
    assert response.data["result"]["capabilities"]["tools"], response.data
    response = mcp_client.post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        format="json",
        **auth,
    )
    assert [row["name"] for row in response.data["result"]["tools"]] == [
        "read_file",
        "search_code",
    ], response.data
    response = mcp_client.post(
        mcp_url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "read_file",
                "arguments": {"path": "app.py", "start": 1, "end": 5},
            },
        },
        format="json",
        **auth,
    )
    assert response.data["result"]["isError"] is False, response.data
    response = mcp_client.post(
        mcp_url,
        {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "read_file", "arguments": {"path": ".env"}},
        },
        format="json",
        **auth,
    )
    assert response.data["result"]["isError"] is True, response.data
    response = mcp_client.post(
        mcp_url,
        {"jsonrpc": "2.0", "id": 5, "method": "tools/list", "params": {}},
        format="json",
    )
    assert response.status_code == 401, response.status_code
    checks.append(
        "智能体平台化：Spec 版本/Manifest/调用账本/度量/MCP 白名单与敏感路径"
    )

    # 配置资产：提示词模板 + 能力模块（从 MCP 接口组装）→ 智能体引用后并入规格
    from apps.agents.models import CapabilityModule, PromptTemplate
    from apps.ai_review.orchestrator import _system_prompt as agent_system_prompt

    templates_url = f"{agents_url}prompt-templates/"
    modules_url = f"{agents_url}modules/"
    response = lisi.post(
        templates_url,
        {"name": "成员不该能建模板", "content": "x"},
        format="json",
    )
    assert response.status_code == 403, (response.status_code, response.data)
    response = zhangsan.post(
        templates_url,
        {
            "name": "烟测评审模板",
            "scene": "code_review",
            "description": "烟测夹具",
            "content": "只评审改动行，先看事务边界。",
        },
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    template_row = response.data
    assert template_row["scene_label"] == "代码评审", template_row
    assert PromptTemplate.objects.filter(
        team=team, name="烟测评审模板"
    ).exists()
    response = zhangsan.post(
        templates_url,
        {"name": "烟测评审模板", "content": "重复"},
        format="json",
    )
    assert response.status_code == 400, (response.status_code, response.data)
    assert response.data["code"] == "PROMPT_TEMPLATE_TAKEN", response.data
    response = lisi.get(templates_url)
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["can_manage"] is False
    assert any(
        item["name"] == "烟测评审模板" for item in response.data["results"]
    ), response.data["results"]

    response = lisi.post(
        modules_url,
        {"name": "成员不该能建模块", "tools": ["read_file"]},
        format="json",
    )
    assert response.status_code == 403, (response.status_code, response.data)
    response = zhangsan.post(
        modules_url,
        {
            "name": "烟测上下文模块",
            "summary": "只读上下文",
            "prompt": "先读需求单再读 diff，不要泛读整个仓库。",
            "tools": ["get_story_context", "read_file"],
            "max_calls": 4,
        },
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    module_row = response.data
    assert module_row["tool_count"] == 2, module_row
    assert [item["name"] for item in module_row["tool_items"]] == [
        "get_story_context",
        "read_file",
    ], module_row["tool_items"]
    assert CapabilityModule.objects.filter(
        team=team, name="烟测上下文模块"
    ).exists()
    response = zhangsan.post(
        modules_url,
        {"name": "非法工具模块", "tools": ["drop_database"]},
        format="json",
    )
    assert response.status_code == 400, (response.status_code, response.data)

    # 模块按类型区分：Skill 模块不依赖 MCP 接口，MCP 模块必须选接口
    response = zhangsan.post(
        modules_url,
        {
            "name": "烟测技能模块",
            "kind": "skill",
            "skill_ref": "collab-deploy",
            "prompt": "部署前先跑自检脚本。",
        },
        format="json",
    )
    assert response.status_code == 201, (response.status_code, response.data)
    skill_row = response.data
    assert skill_row["kind"] == "skill", skill_row
    assert skill_row["kind_label"] == "Skill 模块", skill_row
    assert skill_row["tools"] == [], skill_row["tools"]
    response = lisi.get(modules_url, {"kind": "skill"})
    assert response.status_code == 200, (response.status_code, response.data)
    assert [item["name"] for item in response.data["results"]] == [
        "烟测技能模块"
    ], response.data["results"]
    response = zhangsan.post(
        modules_url,
        {"name": "空接口 MCP 模块"},
        format="json",
    )
    assert response.status_code == 400, (response.status_code, response.data)

    response = zhangsan.get(f"{agents_url}catalog/")
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["tool_packs"], response.data
    assert any(
        item["name"] == "烟测上下文模块" for item in response.data["modules"]
    ), response.data["modules"]

    response = zhangsan.patch(
        f"{agents_url}{agent_row['id']}/",
        {"module_ids": [module_row["id"]]},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert [item["id"] for item in response.data["spec"]["modules"]] == [
        module_row["id"]
    ], response.data["spec"]["modules"]
    assert "get_story_context" in response.data["tools"], response.data["tools"]
    # 只切模块不应重写智能体自己的系统提示词
    assert (
        response.data["spec"]["instructions"] == "自定义系统提示词：只关注事务边界。"
    ), response.data["spec"]["instructions"]
    merged_prompt = agent_system_prompt(response.data["spec"])
    assert "【能力模块 · 烟测上下文模块】" in merged_prompt, merged_prompt

    # 取消引用后回到显式工具白名单，模块提示词不再参与
    response = zhangsan.patch(
        f"{agents_url}{agent_row['id']}/",
        {"module_ids": []},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["spec"]["modules"] == [], response.data["spec"]
    assert "get_story_context" not in response.data["tools"], response.data["tools"]
    checks.append("智能体平台化：提示词模板与能力模块可从 MCP 接口组装并被引用")

    # 接口：GET 汇总 / POST 触发 / 非评审角色 403
    ai_url = code + f"change-sets/{ai_set.id}/ai-review/"
    response = zhangsan.get(ai_url)
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["latest"]["id"] == run4.id, response.data["latest"]
    assert response.data["latest"]["agent"] == agent_row["id"]
    assert response.data["stale"] is False, response.data["stale"]
    assert response.data["comments"]["total"] == 2, response.data["comments"]
    assert response.data["config"]["ready"] is True, response.data["config"]
    assert any(
        item["id"] == agent_row["id"] for item in response.data["agents"]
    ), response.data["agents"]
    response = lisi.post(ai_url, {"force": True}, format="json")
    assert response.status_code == 403, (response.status_code, response.data)
    response = zhangsan.post(
        ai_url,
        {"focus": "只再看空数据分支", "agent_id": agent_row["id"]},
        format="json",
    )
    assert response.status_code == 200, (response.status_code, response.data)
    assert response.data["triggered"]["trigger"] == AIReviewRun.TRIGGER_MANUAL
    assert response.data["triggered"]["focus"] == "只再看空数据分支"
    assert response.data["triggered"]["agent"] == agent_row["id"]
    wait_run(response.data["triggered"]["id"])
    summary = review_summary(ai_set)
    assert summary["comments"]["total"] == 2, summary["comments"]
    checks.append("AICR：接口触发 / 汇总面板 / 角色校验")

    # 手动触发必须立即执行：没起 worker 也不能一直停在"排队中"
    with override_settings(AI_REVIEW_SYNC=False):
        run6 = trigger_review(
            ai_set, trigger="manual", force=True, agent_id=agent_row["id"]
        )
    run6 = wait_run(run6.id)
    assert run6.status == AIReviewRun.STATUS_DONE, run6.status
    assert run6.progress == 100 and run6.progress_text == "已完成", (
        run6.progress,
        run6.progress_text,
    )
    checks.append("AICR：手动触发即使未开同步也会执行，进度到 100")

    # 分片失败不整体作废：两片只给一份回复，另一片失败也要保留已完成的结果
    from apps.ai_review import providers as _providers

    class FlakyProvider:
        """第一次正常回复，之后模拟超时。"""

        name = "flaky"
        model = "fixture"

        def __init__(self):
            self.inner = ScriptedProvider([{"content": json.dumps(payload2)}])
            self.calls = 0

        def chat(self, messages, tools=None):
            self.calls += 1
            if self.calls > 1:
                raise _providers.ProviderError("模拟单片超时")
            return self.inner.chat(messages, tools=tools)

    with override_settings(AI_REVIEW_SHARD_WORKERS=2):
        run7 = trigger_review(
            ai_set,
            trigger="manual",
            force=True,
            agent_id=agent_row["id"],
            provider=FlakyProvider(),
            mode="deep",
            target_paths=["app.py", "exporter.py"],
        )
    assert run7.status == AIReviewRun.STATUS_DONE, (run7.status, run7.error)
    assert run7.checked_scope["shards"] == 2, run7.checked_scope
    assert run7.checked_scope["shards_failed"] == 1, run7.checked_scope
    assert any("片未完成" in row for row in run7.not_covered), run7.not_covered
    assert run7.verdict != AIReviewRun.VERDICT_CLEAN, run7.verdict
    checks.append("AICR：单片失败不整体作废，保留已完成部分并标注未覆盖")

    # 两阶段：先扫描出疑点，再逐点取证确认
    scan_payload = {
        "summary": "疑似缺少归属校验",
        "suspicions": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "kind": "authz",
                "why": "直接按 id 取对象",
                "confidence": "high",
            }
        ],
        "requirement_coverage": [],
        "security_check": [{"category": "authz", "status": "finding"}],
    }
    issue_row = {
        "file_path": "app.py",
        "line_no": 13,
        "severity": "p0",
        "title": "缺少团队归属校验",
        "evidence": "直接按 id 取",
        "suggestion": "查询时带上 team_id",
        "confidence": "high",
        "violates": "",
    }
    run8 = trigger_review(
        ai_set,
        trigger="manual",
        force=True,
        agent_id=agent_row["id"],
        provider=ScriptedProvider(
            [
                {"content": json.dumps(scan_payload)},
                {
                    "content": json.dumps(
                        {"confirmed": True, "issue": issue_row, "note": "确认存在"}
                    )
                },
            ]
        ),
        mode="fast",
    )
    assert run8.status == AIReviewRun.STATUS_DONE, run8.error
    assert run8.counts["p0"] == 1, run8.counts
    assert run8.checked_scope["scan"]["suspicions"] == 1, run8.checked_scope
    assert run8.checked_scope["scan"]["confirmed"] == 1, run8.checked_scope
    checks.append("AICR：两阶段（扫描→取证）确认疑点并落 P0")

    # 证据不足的疑点只进"人工关注点"，不得进意见区、不得影响通过判定
    doubt_scan = {
        "summary": "有一处空值处理需要确认",
        "suspicions": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "kind": "nil",
                "why": "story 可能为 None",
                "confidence": "low",
            }
        ],
        "requirement_coverage": [],
        "security_check": [],
    }
    run9 = trigger_review(
        ai_set,
        trigger="manual",
        force=True,
        agent_id=agent_row["id"],
        provider=ScriptedProvider(
            [
                {"content": json.dumps(doubt_scan)},
                {
                    "content": json.dumps(
                        {"confirmed": False, "issue": None, "note": "上游已判空"}
                    )
                },
            ]
        ),
        mode="fast",
    )
    assert run9.status == AIReviewRun.STATUS_DONE, run9.error
    assert run9.counts["p0"] == 0 and run9.counts["p1"] == 0, run9.counts
    assert run9.dismissed, run9.dismissed
    assert not run9.open_questions, run9.open_questions
    assert run9.verdict == AIReviewRun.VERDICT_INSUFFICIENT, run9.verdict
    assert not ReviewComment.objects.filter(ai_run=run9).exists()
    checks.append("AICR：核实不成立只进已排除，不进意见、不算通过")

    # 运行时工具链路：模型自主发起 read_file → MCP 会话执行 → 流水可度量
    tool_scan = {
        "summary": "需要读代码确认调用方",
        "suspicions": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "kind": "logic",
                "why": "返回值可能没有判空",
                "confidence": "mid",
            }
        ],
        "requirement_coverage": [],
        "security_check": [],
    }
    run10 = trigger_review(
        ai_set,
        trigger="manual",
        force=True,
        agent_id=agent_row["id"],
        provider=ScriptedProvider(
            [
                {"content": json.dumps(tool_scan)},
                {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "call-read-1",
                            "name": "read_file",
                            "arguments": json.dumps(
                                {"path": "app.py", "start": 1, "end": 5}
                            ),
                        }
                    ],
                },
                {
                    "content": json.dumps(
                        {"confirmed": False, "issue": None, "note": "读过代码后否证"}
                    )
                },
            ]
        ),
        mode="fast",
    )
    assert run10.status == AIReviewRun.STATUS_DONE, run10.error
    tool_inv = AgentInvocation.objects.filter(review_run=run10).first()
    assert tool_inv is not None and tool_inv.tool_calls >= 1, (
        tool_inv.tool_calls if tool_inv else None
    )
    assert ToolCallLog.objects.filter(
        invocation=tool_inv, tool="read_file", ok=True
    ).exists(), "工具调用必须留下流水"
    metrics = zhangsan.get(
        f"{agents_url}{agent_row['id']}/metrics/?days=30"
    ).data
    assert any(row["tool"] == "read_file" for row in metrics["tools"]), metrics[
        "tools"
    ]
    checks.append("智能体运行时：模型自主调用 MCP 工具，流水与度量可追溯")

    # 取证调用失败时走无工具兜底：兜底成功也必须正常收敛，不能因
    # part_trace 未赋值整轮报废
    class FallbackProvider:
        name = "fallback"
        model = "fallback"

        def __init__(self, scan):
            self.scan = scan
            self.calls = 0

        def chat(self, messages, tools=None):
            from apps.ai_review.providers import ProviderError

            self.calls += 1
            if self.calls == 1:
                return {
                    "content": json.dumps(self.scan),
                    "tool_calls": [],
                    "tokens": 1,
                }
            if self.calls == 2:
                raise ProviderError("模拟取证调用失败")
            return {
                "content": json.dumps(
                    {"confirmed": False, "issue": None, "note": "兜底核验不成立"}
                ),
                "tool_calls": [],
                "tokens": 1,
            }

    fallback_scan = {
        "summary": "需要核验一处空值",
        "suspicions": [
            {
                "file_path": "app.py",
                "line_no": 13,
                "kind": "nil",
                "why": "可能没有判空",
                "confidence": "mid",
            }
        ],
        "requirement_coverage": [],
        "security_check": [],
    }
    run11 = trigger_review(
        ai_set,
        trigger="manual",
        force=True,
        agent_id=agent_row["id"],
        provider=FallbackProvider(fallback_scan),
        mode="fast",
    )
    assert run11.status == AIReviewRun.STATUS_DONE, run11.error
    assert run11.dismissed, run11.dismissed
    checks.append("AICR：取证失败走无工具兜底，兜底成功仍能收敛")

    # 分支不在镜像里时，merge-base / cherry 都会返回空；不能把"算不出来"
    # 当成"没有新增"而清空库内提交树快照
    from apps.stories.services import build_branch_summary

    ghost = Story.objects.create(
        team=team,
        project=ai_project,
        story_no="SMOKE-9999",
        no_seq=9999,
        type="feat",
        title="分支缺失保护",
        status="developing",
        priority="p2",
        creator=zhangsan_user,
        branch_name="feature/not-in-mirror",
        base_branch="main",
    )
    BranchCommit.objects.create(
        project=ai_project,
        story=ghost,
        branch_name="feature/not-in-mirror",
        sha="a" * 40,
        title="快照提交",
        author="smoke",
        additions=3,
        files_changed=1,
    )
    ghost_summary = build_branch_summary(ghost)
    assert ghost_summary["total"] == 1, ghost_summary
    ghost.delete()
    checks.append("分支汇总：git ref 缺失时保留库内快照，不静默清零")

    # 维度矩阵：没有验收标准时"需求"必须是 unknown，不能算通过
    keys = {row["key"]: row for row in run9.dimensions}
    assert keys["requirement"]["status"] == "unknown", keys["requirement"]
    assert keys["reliability"]["status"] in ("unknown", "pass"), keys["reliability"]
    assert all(
        row["status"] in ("pass", "finding", "unknown") for row in run9.dimensions
    )
    checks.append("AICR：维度矩阵把缺验收标准标为 unknown，不冒充通过")

    # L0 规则全扫：确定性命中，不花 token、覆盖全部改动行
    from apps.ai_review import rules as rule_engine

    probe_ctx = {
        "files": [{"path": "probe.py", "additions": 4, "deletions": 0}],
        "patches": {
            "probe.py": (
                "@@ -0,0 +1,4 @@\n"
                '+API_KEY = "sk-live-1234567890abcdef"\n'
                "+def load(items=[]):\n"
                "+    cur.execute('select * from t where id=' + str(items))\n"
                "+    return Story.objects.get(id=items)\n"
            )
        },
    }
    rule_hits, rule_stats = rule_engine.scan(probe_ctx, lambda path: False)
    titles = {item["title"] for item in rule_hits}
    assert "硬编码密钥/口令" in titles, titles
    assert "SQL 拼接（注入风险）" in titles, titles
    assert "可变默认参数" in titles, titles
    assert rule_stats["files"] == 1
    assert all(item["severity"] in ("p0", "p1", "p2") for item in rule_hits)
    secret = [item for item in rule_hits if item["title"] == "硬编码密钥/口令"][0]
    assert secret["confidence"] == "certain", secret["confidence"]
    authz = [item for item in rule_hits if "归属校验" in item["title"]]
    assert authz and authz[0]["confidence"] == "suspected", authz
    checks.append("AICR：规则全扫（密钥/SQL 拼接/可变默认参数）零 token 命中")

    # L1 契约检查：serializer 声明了模型不存在的字段
    from apps.ai_review import contracts as contract_engine

    probe_serializer = """
from rest_framework import serializers
from apps.teams.models import Team


class TeamProbeSerializer(serializers.ModelSerializer):
    class Meta:
        model = Team
        fields = ["id", "name", "not_a_field"]
"""
    contract_hits = contract_engine.scan_serializer_source(
        "backend/apps/teams/serializers.py", probe_serializer
    )
    assert contract_hits, "应命中不存在的序列化字段"
    assert "not_a_field" in contract_hits[0]["evidence"], contract_hits[0]
    assert contract_hits[0]["confidence"] == "certain", contract_hits[0]
    assert contract_hits[0]["dimension"] == "contract", contract_hits[0]
    checks.append("AICR：契约检查（serializer 字段不存在）零 token 命中")

    # 增量评审：新增 commit 后只评增量，旧意见按 blame 判"仍存在"
    prev_head = ai_set.head_sha
    _Path(ai_repo, "exporter.py").write_text(
        "def build_rows(month):\n    return [month]\n\n\n"
        "def extra_rows(month):\n    return [month, month]\n",
        encoding="utf-8",
    )
    git_run(ai_repo, "add", ".")
    git_run(ai_repo, "commit", "-m", "feat: 补充导出行")
    ai_set = create_or_refresh_change_set(
        team, ai_project, "feature/ai-1024", zhangsan_user,
        story_id=ai_story["id"], block=True,
    )
    assert ai_set.head_sha != prev_head, "应产生新的 head"
    quiet_payload = {
        "summary": "增量改动未发现问题",
        "requirement_coverage": [],
        "security_check": [],
        "issues": [],
    }
    run_inc = trigger_review(
        ai_set,
        trigger="manual",
        force=True,
        agent_id=agent_row["id"],
        provider=ScriptedProvider([{"content": json.dumps(quiet_payload)}]),
    )
    assert run_inc.base_sha == prev_head, (run_inc.base_sha, prev_head)
    assert run_inc.checked_scope["files"] == 1, run_inc.checked_scope
    assert run_inc.checked_scope["files_total"] == 1, run_inc.checked_scope
    # 上一轮的旧意见没被新 diff 覆盖，但行没被改动 → 应判为"仍存在"而不是过期
    assert run_inc.counts["persisting"] >= 1, run_inc.counts
    assert ai_set.comments.filter(
        is_ai=True, issue_state="persisting"
    ).exists()
    checks.append("AICR：增量评审只覆盖上次之后的 commit，旧意见按行比对判仍存在")

    # 复评默认关闭：head 变化只刷新汇总并标记过期，不自动重跑
    from apps.ai_review.service import config_auto_refresh, enqueue_refresh

    assert config_auto_refresh() is False, "AI_REVIEW_AUTO_REFRESH 默认必须关闭"
    before_runs = AIReviewRun.objects.filter(change_set=ai_set).count()
    previous_head = ai_set.head_sha
    ai_set.head_sha = "f" * 40
    ai_set.save(update_fields=["head_sha", "updated_at"])
    assert ai_set.head_sha != previous_head
    assert enqueue_refresh(ai_set) is None
    after_runs = AIReviewRun.objects.filter(change_set=ai_set).count()
    assert after_runs == before_runs, (before_runs, after_runs)
    assert review_summary(ai_set)["stale"] is True
    checks.append("AICR：复评默认关闭，head 变化不自动重跑、汇总标记过期")

    # 非待验收阶段不评：把需求单打回开发后应明确拒绝
    response = move(zhangsan, base, ai_story["id"], "accept_reject", version,
                    remark="AI 评审发现空数据分支未实现")
    assert response.status_code in (201, 400, 409), (response.status_code, response.data)
    if response.status_code == 201:
        from apps.common.exceptions import ApiError

        try:
            trigger_review(ai_set, trigger=AIReviewRun.TRIGGER_MANUAL, force=True)
        except ApiError as exc:
            assert exc.code == "REVIEW_NOT_ACTIVE", exc.code
        else:
            raise AssertionError("离开待验收后仍能触发 AI 评审")
    checks.append("AICR：离开待验收后拒绝评审")

    # 清理烟测创建的智能体，并把团队原来的默认智能体还原
    SmokeAgent.objects.filter(team=team, slug__startswith="smoke-").delete()
    if previous_default_id:
        SmokeAgent.objects.filter(id=previous_default_id).update(is_default=True)

    # 合并提交的统计：git show 对 merge 默认无输出，必须按第一父提交算
    from apps.code import git_ops

    merge_repo = tempfile.mkdtemp(prefix="collab-smoke-merge-")
    git_run(merge_repo, "init", "-b", "main")
    git_run(merge_repo, "config", "user.name", "smoke")
    git_run(merge_repo, "config", "user.email", "smoke@example.com")
    _Path(merge_repo, "a.txt").write_text("base\n", encoding="utf-8")
    git_run(merge_repo, "add", ".")
    git_run(merge_repo, "commit", "-m", "feat: 基线")
    git_run(merge_repo, "checkout", "-b", "feat/merge-me")
    _Path(merge_repo, "b.txt").write_text("branch\n", encoding="utf-8")
    git_run(merge_repo, "add", ".")
    git_run(merge_repo, "commit", "-m", "feat: 分支改动")
    git_run(merge_repo, "checkout", "main")
    _Path(merge_repo, "c.txt").write_text("main\n", encoding="utf-8")
    git_run(merge_repo, "add", ".")
    git_run(merge_repo, "commit", "-m", "feat: 主线改动")
    git_run(merge_repo, "merge", "--no-ff", "feat/merge-me", "-m", "merge: 合并 feat/merge-me")
    merge_sha = git_out(merge_repo, "rev-parse", "HEAD")
    stat = git_ops.commit_stat(merge_repo, merge_sha)
    assert stat["files_changed"] >= 1 and stat["additions"] >= 1, stat
    merge_files = git_ops.commit_files(merge_repo, merge_sha)
    assert any(item["path"] == "b.txt" for item in merge_files), merge_files
    assert git_ops.commit_patch(merge_repo, merge_sha, "b.txt").strip()

    response = zhangsan.get(
        code + "graph/",
        {"project_id": sync_project_id, "branch": "feature/smoke-1"},
    )
    assert response.status_code == 200, response.data
    assert response.data["base_nodes"], "基线树应返回提交"
    assert response.data["base_nodes"][0]["additions"] >= 1, response.data["base_nodes"][0]
    checks.append("合并提交统计：按第一父提交算增删/文件/diff；基线树带统计")

    response = zhangsan.delete(code + f"projects/{sync_project_id}/")
    assert response.status_code == 204, (response.status_code, response.data)
    Project.objects.filter(team=team, slug="GATE").delete()
    Project.objects.filter(team=team, slug="AI-REVIEW").delete()

    # ------------------------------------------------------------------ #
    # 交付部署域：流水线配置、分支白名单、串行执行、增量日志、失败回退
    # ------------------------------------------------------------------ #
    from apps.delivery.models import DeployServer, Deployment, Pipeline

    delivery = f"/api/v1/teams/{team_id}/delivery/"
    Pipeline.objects.filter(team=team, name__startswith="SMOKE").delete()
    api_project = Project.objects.get(team=team, slug="STAR-API")

    pipeline_payload = {
        "name": "SMOKE-部署流水线",
        "environment": "staging",
        "project": api_project.id,
        "description": "烟测：不执行真实命令",
        "work_dir": "/tmp/smoke-collab",
        "default_branch": "main",
        "production_branch": "main",
        "allowed_branches": ["main", "feature"],
        "allowed_branch_glob": ["feature/*"],
        "stages": [
            {"key": "pull", "name": "拉取代码", "type": "shell", "command": "git pull"},
            {"key": "health", "name": "健康检查", "type": "shell", "command": "echo ok"},
        ],
    }
    response = lisi.post(delivery + "pipelines/", pipeline_payload, format="json")
    assert response.status_code == 403, (response.status_code, response.data)
    checks.append("交付部署：普通成员不能创建流水线")

    response = zhangsan.post(delivery + "pipelines/", pipeline_payload, format="json")
    assert response.status_code == 201, (response.status_code, response.data)
    pipeline_id = response.data["id"]
    assert response.data["environment_label"] == "预发环境", response.data
    assert len(response.data["stages"]) == 2
    checks.append("交付部署：创建流水线并回显阶段与中文环境标签")

    response = zhangsan.post(
        f"{delivery}pipelines/{pipeline_id}/run/",
        {"branch": "release/../../etc"},
        format="json",
    )
    assert response.status_code == 400 and response.data["code"] == "INVALID_BRANCH"
    response = zhangsan.post(
        f"{delivery}pipelines/{pipeline_id}/run/",
        {"branch": "release/1.0"},
        format="json",
    )
    assert response.status_code == 403 and response.data["code"] == "BRANCH_NOT_ALLOWED"
    checks.append("交付部署：分支先过字符集校验，再过白名单")

    response = lisi.post(
        f"{delivery}pipelines/{pipeline_id}/run/",
        {"branch": "feature/star-1024", "note": "烟测发布"},
        format="json",
    )
    assert response.status_code == 202, (response.status_code, response.data)
    deployment_id = response.data["id"]
    deployment = wait_deployment(deployment_id)
    assert deployment.status == Deployment.STATUS_SUCCESS, deployment.status
    assert deployment.operator_name == "李四", deployment.operator_name
    assert [row["status"] for row in deployment.stage_states] == ["success", "success"]
    checks.append("交付部署：成员可发布白名单内分支，阶段全部落库")

    response = zhangsan.get(f"{delivery}deployments/{deployment_id}/log/")
    assert response.status_code == 200 and response.data["lines"], response.data
    offset = response.data["next_offset"]
    response = zhangsan.get(
        f"{delivery}deployments/{deployment_id}/log/", {"offset": offset}
    )
    assert response.data["offset"] == offset and response.data["lines"] == []
    checks.append("交付部署：日志按 offset 增量读取，不重复传输")

    response = zhangsan.get(delivery + "deployments/", {"pipeline_id": pipeline_id})
    assert response.status_code == 200, response.data
    assert response.data["count"] == 1, response.data["count"]
    assert response.data["summary"]["success"] == 1, response.data["summary"]
    assert response.data["results"][0]["stage_summary"]["done"] == 2
    checks.append("交付部署：记录列表带筛选汇总与阶段进度")

    busy = Deployment.objects.create(
        team=team,
        pipeline_id=pipeline_id,
        pipeline_name="SMOKE-占位任务",
        branch="main",
        status=Deployment.STATUS_RUNNING,
        operator_name="smoke",
    )
    response = zhangsan.post(
        f"{delivery}pipelines/{pipeline_id}/run/", {"branch": "main"}, format="json"
    )
    assert response.status_code == 409 and response.data["code"] == "DEPLOY_BUSY"
    busy.delete()
    response = zhangsan.post(f"{delivery}deployments/{deployment_id}/cancel/")
    assert response.status_code == 400 and response.data["code"] == "NOT_RUNNING"
    checks.append("交付部署：同一团队串行，已结束任务不能取消")

    # 失败自动回退：发布 feature 分支失败后应自动再发一条 main 的回退记录
    fail_payload = dict(pipeline_payload)
    fail_payload["name"] = "SMOKE-失败流水线"
    fail_payload["stages"] = [
        {
            "key": "build",
            "name": "构建",
            "type": "shell",
            "command": "demo-fail-if-not-prod",
        }
    ]
    fail_payload["auto_rollback"] = True
    response = zhangsan.post(delivery + "pipelines/", fail_payload, format="json")
    assert response.status_code == 201, response.data
    fail_pipeline_id = response.data["id"]
    response = zhangsan.post(
        f"{delivery}pipelines/{fail_pipeline_id}/run/",
        {"branch": "feature/star-1025"},
        format="json",
    )
    assert response.status_code == 202, response.data
    failed = wait_deployment(response.data["id"])
    assert failed.status == Deployment.STATUS_FAILED, failed.status
    rollback = None
    for _ in range(200):
        rollback = Deployment.objects.filter(rollback_of=failed).first()
        if rollback and rollback.status not in Deployment.ACTIVE_STATUSES:
            break
        import time as _time

        _time.sleep(0.1)
    assert rollback is not None, "失败后未自动发起回退"
    assert rollback.branch == "main", rollback.branch
    assert rollback.status == Deployment.STATUS_SUCCESS, rollback.status
    checks.append("交付部署：联调分支失败自动回退生产分支并留痕")

    response = zhangsan.post(f"{delivery}deployments/{rollback.id}/rollback/")
    assert response.status_code == 400 and response.data["code"] == "ALREADY_STABLE"
    outsiders = get_user_model().objects.create_user(
        username="smoke-outsider", password=DEMO_PASSWORD
    )
    try:
        response = login("smoke-outsider").get(delivery + "pipelines/")
        assert response.status_code == 403, (response.status_code, response.data)
    finally:
        outsiders.delete()
    checks.append("交付部署：非团队成员不可见，回退记录不可重复回退")

    # ------------------------------------------------------------------ #
    # 服务器配置：云厂商预设、凭据只进不出、绑定校验、连接失败留痕
    # ------------------------------------------------------------------ #
    server_payload = {
        "name": "SMOKE-服务器",
        "provider": "tencent",
        "region": "ap-guangzhou",
        "host": "127.0.0.1",
        "ssh_port": 1,
        "ssh_user": "root",
        "auth_type": "password",
        "credential": "not-a-real-password",
        "work_root": "/tmp/smoke-collab",
        "web_root": "/tmp/smoke-collab-web",
        "deploy_dir": "/tmp/smoke-deploy",
        "repo_url": "https://github.com/example/smoke.git",
        "repo_branch": "main",
        "service_name": "collab-web",
    }
    response = lisi.post(delivery + "servers/", server_payload, format="json")
    assert response.status_code == 403, (response.status_code, response.data)
    response = zhangsan.post(delivery + "servers/", server_payload, format="json")
    assert response.status_code == 201, (response.status_code, response.data)
    server_id = response.data["id"]
    assert "credential" not in response.data, response.data
    assert response.data["has_credential"] is True
    assert response.data["repo_url"] == "https://github.com/example/smoke.git"
    assert response.data["onboarding"]["total"] == 6, response.data["onboarding"]
    assert response.data["onboarding"]["done"] == 1, response.data["onboarding"]
    checks.append("服务器配置：成员不可新增，凭据只进不出")

    response = zhangsan.get(delivery + "providers/")
    assert response.status_code == 200, response.data
    assert len(response.data["providers"]) >= 8, len(response.data["providers"])
    checks.append("服务器配置：云厂商与系统预设目录可读")

    response = zhangsan.get(delivery + "bootstrap-script/")
    assert response.status_code == 200, response.status_code
    assert response.content.startswith(b"#!/usr/bin/env bash"), response.content[:20]
    assert "bootstrap.sh" in response.headers.get("Content-Disposition", "")
    checks.append("服务器配置：初始化脚本可按团队下载")

    response = zhangsan.get(delivery + "install-script/")
    assert response.status_code == 200, response.status_code
    assert response.content.startswith(b"#!/usr/bin/env bash"), response.content[:20]
    assert "install.sh" in response.headers.get("Content-Disposition", "")
    checks.append("服务器配置：一键首次部署脚本可按团队下载")

    import io as _pkg_io
    import zipfile as _zipfile

    response = zhangsan.get(delivery + "skill-package/")
    assert response.status_code == 200, response.status_code
    assert response["Content-Type"] == "application/zip"
    with _zipfile.ZipFile(_pkg_io.BytesIO(response.content)) as pkg:
        names = pkg.namelist()
    assert any(name.endswith("SKILL.md") for name in names), names[:5]
    assert any(name.endswith("install.sh") for name in names), names[:5]
    checks.append("服务器配置：Skill 包可整体下载")

    response = zhangsan.post(
        f"{delivery}servers/{server_id}/test/", {}, format="json"
    )
    assert response.status_code == 400, (response.status_code, response.data)
    assert response.data["code"] == "SERVER_UNREACHABLE", response.data
    assert DeployServer.objects.get(id=server_id).status == "offline"
    checks.append("服务器配置：连接失败返回明确错误并标记离线")

    remote_payload = dict(pipeline_payload)
    remote_payload["name"] = "SMOKE-远程流水线"
    remote_payload["server"] = server_id
    response = zhangsan.post(delivery + "pipelines/", remote_payload, format="json")
    assert response.status_code == 201, response.data
    assert response.data["server"] == server_id, response.data
    assert response.data["server_name"] == "SMOKE-服务器", response.data
    remote_pipeline_id = response.data["id"]

    response = zhangsan.delete(f"{delivery}servers/{server_id}/")
    assert response.status_code == 409, (response.status_code, response.data)
    assert response.data["code"] == "SERVER_IN_USE", response.data
    zhangsan.delete(f"{delivery}pipelines/{remote_pipeline_id}/")
    response = zhangsan.delete(f"{delivery}servers/{server_id}/")
    assert response.status_code == 204, (response.status_code, response.data)
    checks.append("服务器配置：流水线绑定后可识别，占用中拒绝删除")

    # 一键首次部署的最后一步：创建管理员与默认团队
    import io as _io

    from django.core.management import call_command

    call_command(
        "bootstrap_platform",
        username="smoke-bootstrap",
        password="SmokePass123",
        team_name="Smoke Bootstrap Team",
        team_slug="SMK9",
        stdout=_io.StringIO(),
    )
    bootstrap_user = get_user_model().objects.get(username="smoke-bootstrap")
    assert bootstrap_user.is_superuser and bootstrap_user.is_staff
    bootstrap_team = Team.objects.get(slug="SMK9")
    assert bootstrap_team.owner_id == bootstrap_user.id
    assert TeamMember.objects.filter(
        team=bootstrap_team,
        user=bootstrap_user,
        role=TeamMember.ROLE_OWNER,
    ).exists()
    call_command(
        "setup_self_pipelines",
        team_slug="SMK9",
        backend_dir="/tmp/collab/backend",
        frontend_dir="/tmp/collab/frontend",
        script="/tmp/deploy.sh",
        branch="main",
        stdout=_io.StringIO(),
    )
    assert Pipeline.objects.filter(team=bootstrap_team).count() == 2
    bootstrap_team.delete()
    bootstrap_user.delete()
    checks.append("首次部署：管理员与默认团队初始化命令")
    checks.append("首次部署：自动创建后端/前端自部署流水线")

    Pipeline.objects.filter(team=team, name__startswith="SMOKE").delete()
    Deployment.objects.filter(team=team, pipeline__isnull=True).delete()

    print(f"演示库已重置并跑通 {len(checks)} 组检查：")
    for index, name in enumerate(checks, 1):
        print(f"  {index:>2}. {name} OK")
    print("\n后端端到端烟测全部通过")


if __name__ == "__main__":
    main()
