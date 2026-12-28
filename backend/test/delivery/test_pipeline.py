"""流水线项目隔离的单元测试。"""

from django.test import TestCase, override_settings
from apps.delivery import deploy_script, remote, runner
from apps.delivery.models import DeployServer, Deployment, Pipeline
from apps.stories.models import Project
from apps.teams.models import Team, TeamMember
from .base import DeliveryTestBase

@override_settings(DELIVERY_EXECUTOR="demo", DELIVERY_WORKER="queue")
class PipelineProjectIsolationTests(DeliveryTestBase):
    def test_create_requires_project_and_rejects_reassignment(self):
        resp = self.client.post(
            f"{self.base}/pipelines/", self.make_payload(project=None), format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "PROJECT_REQUIRED")

        resp = self.client.post(f"{self.base}/pipelines/", self.make_payload(), format="json")
        self.assertEqual(resp.status_code, 201, resp.data)
        pid = resp.data["id"]
        self.assertEqual(resp.data["project_id"], self.project_a.id)

        resp = self.client.patch(
            f"{self.base}/pipelines/{pid}/", {"project": None}, format="json"
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        resp = self.client.patch(
            f"{self.base}/pipelines/{pid}/",
            {"project": self.project_b.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.data)
        self.assertEqual(resp.data["code"], "PROJECT_IMMUTABLE")

        resp = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(name="坏目录", work_dir="../escape"),
            format="json",
        )
        self.assertEqual(resp.status_code, 400, resp.data)

    def test_lists_details_runs_and_records_follow_project_scope(self):
        pa = self.client.post(f"{self.base}/pipelines/", self.make_payload(), format="json").data
        pb = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(name="乙流水线", project=self.project_b.id, work_dir="/srv/proj-b"),
            format="json",
        ).data

        resp = self.client.get(f"{self.base}/pipelines/")
        self.assertEqual(resp.data["results"], [])
        resp = self.client.get(f"{self.base}/pipelines/", {"project_id": self.project_a.id})
        self.assertEqual([row["id"] for row in resp.data["results"]], [pa["id"]])
        resp = self.client.get(f"{self.base}/pipelines/", {"all_projects": 1})
        self.assertEqual(len(resp.data["results"]), 2)
        # 别团队的项目 ID 不能作为过滤条件
        other_team = Team.objects.create(name="别的团队", slug="OTHR", owner=self.user)
        foreign = Project.objects.create(team=other_team, name="外部项目", slug="EXT")
        resp = self.client.get(f"{self.base}/pipelines/", {"project_id": foreign.id})
        self.assertEqual(resp.status_code, 404)

        resp = self.client.get(
            f"{self.base}/pipelines/{pa['id']}/", {"project_id": self.project_b.id}
        )
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(
            f"{self.base}/pipelines/{pa['id']}/run/",
            {"branch": "master", "project_id": self.project_b.id},
            format="json",
        )
        self.assertEqual(resp.status_code, 404)

        # 同步跑完一条 demo 部署，验证记录按项目隔离与 project 外键快照
        dep_id = self.client.post(
            f"{self.base}/pipelines/{pa['id']}/run/",
            {"branch": "master", "project_id": self.project_a.id},
            format="json",
        ).data["id"]
        runner.execute_deployment(dep_id)
        dep = Deployment.objects.get(pk=dep_id)
        self.assertEqual(dep.status, Deployment.STATUS_SUCCESS)
        self.assertEqual(dep.project_id, self.project_a.id)

        Deployment.objects.create(
            team=self.team,
            project=self.project_b,
            pipeline_id=pb["id"],
            pipeline_name=pb["name"],
            branch="main",
            status=Deployment.STATUS_SUCCESS,
        )
        resp = self.client.get(f"{self.base}/deployments/", {"project_id": self.project_a.id})
        self.assertEqual(resp.data["count"], 1)
        self.assertEqual(resp.data["results"][0]["id"], dep_id)
        self.assertEqual(resp.data["results"][0]["project_name"], self.project_a.name)
        # 不带项目过滤时不返回全团队混杂数据
        self.assertEqual(self.client.get(f"{self.base}/deployments/").data["count"], 0)
        self.assertEqual(
            self.client.get(
                f"{self.base}/deployments/{dep_id}/", {"project_id": self.project_b.id}
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"{self.base}/deployments/{dep_id}/log/", {"project_id": self.project_b.id}
            ).status_code,
            404,
        )

    def test_work_dir_conflict_and_concurrency_scope(self):
        self.client.post(f"{self.base}/pipelines/", self.make_payload(work_dir="/srv/shared"), format="json")
        conflict = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(
                name="跨项目撞目录",
                project=self.project_b.id,
                work_dir="/srv/shared",
            ),
            format="json",
        )
        self.assertEqual(conflict.status_code, 409, conflict.data)
        self.assertEqual(conflict.data["code"], "WORK_DIR_CONFLICT")

        pb = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(name="乙项目流水线", project=self.project_b.id, work_dir="/srv/b"),
            format="json",
        ).data

        # 同项目已有运行任务时拒绝新的发布，但另一个项目不受影响
        Deployment.objects.create(
            team=self.team,
            project=self.project_b,
            pipeline_id=pb["id"],
            pipeline_name=pb["name"],
            branch="main",
            status=Deployment.STATUS_RUNNING,
        )
        self.assertEqual(
            self.client.post(
                f"{self.base}/pipelines/{pb['id']}/run/", {"branch": "master"}, format="json"
            ).status_code,
            409,
        )
        ok_resp = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(name="甲项目另一条", work_dir="/srv/a2"),
            format="json",
        )
        self.assertEqual(ok_resp.status_code, 201, ok_resp.data)
        run_a = self.client.post(
            f"{self.base}/pipelines/{ok_resp.data['id']}/run/",
            {"branch": "master"},
            format="json",
        )
        self.assertEqual(run_a.status_code, 202, run_a.data)

    def test_work_dir_normalization_blocks_trailing_slash_bypass(self):
        resp = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(work_dir="/srv/shared/"),
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["work_dir"], "/srv/shared")

        for candidate in ("/srv/shared/", "/srv/shared", "/srv/./shared/"):
            dup = self.client.post(
                f"{self.base}/pipelines/",
                self.make_payload(
                    name="尾斜杠绕过",
                    project=self.project_b.id,
                    work_dir=candidate,
                ),
                format="json",
            )
            self.assertEqual(dup.status_code, 409, (candidate, dup.data))
            self.assertEqual(dup.data["code"], "WORK_DIR_CONFLICT")

        # 历史遗留未归一化数据同样能被识别
        Pipeline.objects.filter(pk=resp.data["id"]).update(work_dir="/srv/legacy/")
        legacy_dup = self.client.post(
            f"{self.base}/pipelines/",
            self.make_payload(
                name="撞历史目录",
                project=self.project_b.id,
                work_dir="/srv/legacy",
            ),
            format="json",
        )
        self.assertEqual(legacy_dup.status_code, 409, legacy_dup.data)

        # ORM save 会归一化 ./ 与双斜杠；绕过 save 的存量非规范行同样不能撞目录
        saved = Pipeline.objects.create(
            team=self.team,
            project=self.project_a,
            name="ORM目录归一化",
            work_dir="/srv/orm/./alias//",
        )
        saved.refresh_from_db()
        self.assertEqual(saved.work_dir, "/srv/orm/alias")
        for legacy_value in ("/srv/./shared", "/srv//shared"):
            Pipeline.objects.filter(pk=resp.data["id"]).update(work_dir=legacy_value)
            for candidate in ("/srv/shared", "/srv/./shared/"):
                legacy_resp = self.client.post(
                    f"{self.base}/pipelines/",
                    self.make_payload(
                        name="撞非规范历史目录",
                        project=self.project_b.id,
                        work_dir=candidate,
                    ),
                    format="json",
                )
                self.assertEqual(legacy_resp.status_code, 409, (legacy_value, legacy_resp.data))
                self.assertEqual(legacy_resp.data["code"], "WORK_DIR_CONFLICT")

    def test_start_deployment_workdir_busy_matches_trailing_slash_variants(self):
        from apps.common.exceptions import ApiError

        p1 = Pipeline.objects.create(
            team=self.team,
            project=self.project_a,
            name="目录A",
            work_dir="/srv/race/",
            default_branch="master",
            production_branch="master",
            stages=[{"key": "s1", "type": "shell", "command": "echo 1"}],
        )
        p2 = Pipeline.objects.create(
            team=self.team,
            project=self.project_b,
            name="目录B",
            work_dir="/srv/race",
            default_branch="master",
            production_branch="master",
            stages=[{"key": "s1", "type": "shell", "command": "echo 2"}],
        )
        Deployment.objects.create(
            team=self.team,
            project=self.project_a,
            pipeline=p1,
            pipeline_name=p1.name,
            branch="master",
            status=Deployment.STATUS_RUNNING,
        )
        # 让活动任务的 project 快照为空，确保只由工作目录互斥（而非项目互斥）触发
        Deployment.objects.filter(pipeline=p1).update(project_id=None)
        for stored_dir in ("/srv/race/", "/srv/./race", "/srv//race"):
            Pipeline.objects.filter(pk=p1.pk).update(work_dir=stored_dir)
            with self.assertRaises(ApiError) as ctx:
                runner.start_deployment(p2, "master", self.user)
            self.assertEqual(ctx.exception.http_status, 409, stored_dir)
            self.assertEqual(ctx.exception.code, "DEPLOY_BUSY")
            self.assertEqual(ctx.exception.detail.get("scope"), "work_dir")

    def test_worker_claim_blocks_legacy_non_normalized_work_dir(self):
        from apps.delivery.management.commands.run_deploy_worker import (
            Command as WorkerCommand,
        )

        p1 = Pipeline.objects.create(
            team=self.team, project=self.project_a, name="占用目录", work_dir="/srv/occupy"
        )
        p2 = Pipeline.objects.create(
            team=self.team, project=self.project_b, name="待领目录", work_dir="/srv/occupy/"
        )
        running = Deployment.objects.create(
            team=self.team,
            project=self.project_a,
            pipeline=p1,
            pipeline_name=p1.name,
            branch="master",
            status=Deployment.STATUS_RUNNING,
        )
        queued = Deployment.objects.create(
            team=self.team,
            project=self.project_b,
            pipeline=p2,
            pipeline_name=p2.name,
            branch="master",
            status=Deployment.STATUS_QUEUED,
        )
        Deployment.objects.filter(pk=running.pk).update(
            project_id=None, pipeline=p1
        )
        Pipeline.objects.filter(pk=p1.pk).update(work_dir="/srv/./occupy")
        self.assertIsNone(WorkerCommand()._claim())
        Pipeline.objects.filter(pk=p1.pk).update(work_dir="/srv/other")
        claimed = WorkerCommand()._claim()
        self.assertIsNotNone(claimed)
        self.assertEqual(claimed.pk, queued.pk)
