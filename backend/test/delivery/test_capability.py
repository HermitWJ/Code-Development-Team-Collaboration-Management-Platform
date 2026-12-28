"""部署能力上报与检查报告的单元测试。"""

from django.test import TestCase, override_settings
from apps.delivery import deploy_script, remote, runner
from apps.delivery.models import DeployServer, Deployment, Pipeline
from .base import DeliveryTestBase


class CapabilityAndReportTests(DeliveryTestBase):
    def test_apply_capabilities_does_not_mutate_input_and_runner_skips(self):
        original = [
            {"key": "pull", "name": "拉取代码", "type": "shell", "command": "git pull"},
            {"key": "engine", "name": "引擎", "type": "shell", "command": "bash {script} all"},
            {"key": "health", "name": "健康", "type": "http", "command": "{health_check_url}"},
        ]
        snapshot = [dict(row) for row in original]
        stages, auto_rb, notes = deploy_script.apply_capabilities(original, deploy_script.BUILTIN_CAPABILITIES)
        self.assertEqual(original, snapshot)
        self.assertEqual([s.get("enabled", True) for s in stages], [False, True, False])
        self.assertIs(auto_rb, False)
        self.assertTrue(notes)

        pipeline = Pipeline.objects.create(
            team=self.team,
            project=self.project_a,
            name="能力让位",
            work_dir="/tmp",
            default_branch="master",
            production_branch="master",
            auto_rollback=False,
            stages=[{**s, "enabled": s.get("enabled", True)} for s in stages],
        )
        with override_settings(DELIVERY_EXECUTOR="demo"):
            dep = runner.start_deployment(pipeline, "master", self.user)
            runner.execute_deployment(dep.id)
        dep.refresh_from_db()
        self.assertEqual(dep.status, Deployment.STATUS_SUCCESS)
        self.assertEqual([s["status"] for s in dep.stage_states], ["skipped", "success", "skipped"])

    def test_apply_capabilities_restores_only_yielded_stages(self):
        stages = [
            {"key": "pull", "name": "拉取代码", "type": "shell", "command": "git pull"},
            {"key": "health", "name": "健康", "type": "http", "command": "http://127.0.0.1/"},
            {"key": "manual", "name": "手动停用", "type": "shell", "command": "git status", "enabled": False},
        ]
        yielded, _, _ = deploy_script.apply_capabilities(stages, deploy_script.BUILTIN_CAPABILITIES)
        self.assertEqual(yielded[0]["enabled"], False)
        self.assertTrue(yielded[0]["yielded_by_capability"])
        self.assertEqual(yielded[1]["enabled"], False)
        self.assertTrue(yielded[1]["yielded_by_capability"])
        self.assertEqual(yielded[2]["enabled"], False)
        self.assertNotIn("yielded_by_capability", yielded[2])

        restored, rb, _ = deploy_script.apply_capabilities(yielded, deploy_script.CUSTOM_CAPABILITIES)
        self.assertEqual([s.get("enabled", True) for s in restored], [True, True, False])
        self.assertTrue(all("yielded_by_capability" not in s for s in restored))
        self.assertIsNone(rb)

    def test_switch_server_binding_restores_stages_and_auto_rollback(self):
        server = DeployServer.objects.create(
            team=self.team,
            name="内置引擎机",
            work_root="/srv/builtin",
            facts={"deploy_binding": {"script": "/srv/deploy/deploy.sh", "capabilities": deploy_script.BUILTIN_CAPABILITIES}},
        )
        resp = self.client.post(
            f"{self.base}/pipelines/",
            {
                "name": "切换引擎",
                "project": self.project_a.id,
                "work_dir": "/srv/builtin/",
                "default_branch": "main",
                "production_branch": "main",
                "server": server.id,
                "auto_rollback": True,
                "stages": [
                    {"key": "pull", "name": "拉取代码", "type": "shell", "command": "git pull"},
                    {"key": "manual", "name": "手动停用", "type": "shell", "command": "git status", "enabled": False},
                ],
            },
            format="json",
        )
        self.assertEqual(resp.status_code, 201, resp.data)
        self.assertEqual(resp.data["work_dir"], "/srv/builtin")
        self.assertFalse(resp.data["auto_rollback"])
        self.assertTrue(resp.data["auto_rollback_yielded"])
        self.assertFalse(resp.data["stages"][0]["enabled"])
        self.assertTrue(resp.data["stages"][0]["yielded_by_capability"])
        self.assertFalse(resp.data["stages"][1]["enabled"])
        self.assertNotIn("yielded_by_capability", resp.data["stages"][1])

        server.facts = {"deploy_binding": {"script": "/srv/custom.sh", "capabilities": deploy_script.CUSTOM_CAPABILITIES}}
        server.save(update_fields=["facts"])
        patched = self.client.patch(
            f"{self.base}/pipelines/{resp.data['id']}/",
            {"server": server.id},
            format="json",
        )
        self.assertEqual(patched.status_code, 200, patched.data)
        self.assertTrue(patched.data["auto_rollback"])
        self.assertFalse(patched.data["auto_rollback_yielded"])
        self.assertTrue(patched.data["stages"][0]["enabled"])
        self.assertNotIn("yielded_by_capability", patched.data["stages"][0])
        self.assertFalse(patched.data["stages"][1]["enabled"])

    def test_report_reads_venv_and_custom_binding(self):
        server = DeployServer(
            team=self.team,
            name="百度云",
            work_root="/www/wwwroot/nky-new",
            service_name="nky-backend",
            facts={
                "deploy_binding": {
                    "mode": "custom",
                    "script": "/www/wwwroot/deploy/deploy.sh",
                    "custom_engine": "/opt/nky-deploy/scripts/deploy.sh",
                    "engine_label": "项目自带引擎",
                    "verified": True,
                    "targets": [{"service": "nky-backend-old"}],
                }
            },
        )
        facts = {
            "OS_ID": "ubuntu",
            "OS_NAME": "Ubuntu 20.04",
            "PYTHON": "Python 3.8.10",
            "PYTHON_BIN_USED": "/usr/bin/python3",
            "PYTHON_OK": "no",
            "NODE": "v20.0.0",
            "NPM": "10.0.0",
            "SERVICE_STATES": "nky-backend=active,nky-backend-old=active",
            "DEPLOY_SCRIPT": "yes",
            "SCRIPT_KIND": "managed",
            "REPO_ROOT": "/www/wwwroot/nky-new",
            "REPO_REMOTE": "https://example.com/nky.git",
            "REPO_BRANCH": "master",
            "REPO_DIRTY": "9",
        }
        server.repo_url = "https://example.com/nky.git"
        server.repo_branch = "main"
        checks = {row["key"]: row for row in remote._checks_from_facts(facts, "debian", server)}
        self.assertEqual(checks["python3"]["status"], "ok")
        self.assertIn("自定义引擎", checks["python3"]["hint"])
        self.assertEqual(checks["deploy_script"]["status"], "ok")
        self.assertIn("项目自带引擎", checks["deploy_script"]["value"])
        self.assertEqual(checks["service"]["status"], "ok")
        self.assertIn("nky-backend-old", checks["service"]["value"])
        self.assertEqual(checks["worktree_dirty"]["status"], "warn")
        self.assertIn("不一致", checks["repo"]["hint"])

    def test_venv_python_takes_priority_for_collab_server(self):
        server = DeployServer(team=self.team, name="c", work_root="/srv/c", python_bin=".venv/bin/python")
        facts = {
            "PYTHON": "Python 3.11.10",
            "PYTHON_BIN_USED": "/srv/c/.venv/bin/python",
            "PYTHON_OK": "yes",
            "DEPLOY_SCRIPT": "yes",
            "SCRIPT_KIND": "custom",
        }
        checks = {row["key"]: row for row in remote._checks_from_facts(facts, "debian", server)}
        self.assertEqual(checks["python3"]["status"], "ok")
        self.assertIn("/srv/c/.venv/bin/python", checks["python3"]["hint"])
        self.assertEqual(checks["deploy_script"]["status"], "ok")
