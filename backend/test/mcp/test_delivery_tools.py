"""MCP 交付部署工具的单元测试。"""

import json
import shutil
import tempfile
from django.test import TestCase, override_settings
from apps.code.models import ChangeSet, CodeBranch, ReviewComment
from apps.delivery.models import Deployment, Pipeline
from apps.stories.models import Project, Story, StoryTransition
from .base import McpBaseTest


class DeliveryToolTests(McpBaseTest):
    def setUp(self):
        super().setUp()
        # 每个用例独立日志目录，避免测试库 ID 重置后读到上一次的 1.log
        self._log_root = tempfile.mkdtemp(prefix="mcp-deploy-logs-")
        self.addCleanup(shutil.rmtree, self._log_root, True)
        self._log_override = override_settings(DELIVERY_LOG_ROOT=self._log_root)
        self._log_override.enable()
        self.addCleanup(self._log_override.disable)

    def make_pipeline(self, **kwargs):
        data = {
            "team": self.team,
            "project": self.project,
            "name": "预发",
            "environment": Pipeline.ENV_STAGING,
            "work_dir": "/tmp/app",
            "default_branch": "dev",
            "production_branch": "main",
            "allowed_branches": ["dev", "main"],
            "stages": [
                {
                    "key": "build",
                    "name": "构建",
                    "type": "shell",
                    "command": "echo ok",
                }
            ],
            "enabled": True,
        }
        data.update(kwargs)
        return Pipeline.objects.create(**data)

    def test_list_and_preflight(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read"])
        _, result, text = self.call(
            raw, "list_pipelines", endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["results"][0]["id"], pipeline.id)

        _, result, text = self.call(
            raw,
            "preflight_deploy",
            {"pipeline_id": pipeline.id, "branch": "main"},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        payload = json.loads(text)
        self.assertTrue(payload["production"])
        codes = {item["code"] for item in payload["blockers"]}
        self.assertIn("PROD_SCOPE_REQUIRED", codes)
        self.assertIn("PROD_ROLE_REQUIRED", codes)

    def test_run_disabled_pipeline_blocked(self):
        pipeline = self.make_pipeline(enabled=False)
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "run_pipeline",
            {"pipeline_id": pipeline.id, "idempotency_key": "run-1"},
            endpoint="delivery",
        )
        self.assertTrue(result.get("isError"))
        body = json.loads(text)
        self.assertEqual(body["error"]["code"], "PREFLIGHT_FAILED")
        codes = {
            item["code"] for item in body["error"]["detail"]["blockers"]
        }
        self.assertIn("PIPELINE_DISABLED", codes)

    def test_production_requires_prod_scope(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "run_pipeline",
            {
                "pipeline_id": pipeline.id,
                "branch": "main",
                "idempotency_key": "run-2",
            },
            endpoint="delivery",
        )
        self.assertTrue(result.get("isError"))
        body = json.loads(text)
        self.assertEqual(body["error"]["code"], "PREFLIGHT_FAILED")
        codes = {
            item["code"] for item in body["error"]["detail"]["blockers"]
        }
        self.assertIn("PROD_SCOPE_REQUIRED", codes)

    @override_settings(DELIVERY_WORKER="queue")
    def test_run_staging_queued_and_idempotent(self):
        pipeline = self.make_pipeline()
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        args = {
            "pipeline_id": pipeline.id,
            "branch": "dev",
            "idempotency_key": "run-ok",
        }
        _, result, text = self.call(
            raw, "run_pipeline", args, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        first = json.loads(text)["deployment"]
        self.assertEqual(first["status"], "queued")
        _, result, text = self.call(
            raw, "run_pipeline", args, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)
        second = json.loads(text)["deployment"]
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(Deployment.objects.count(), 1)

    @override_settings(DELIVERY_WORKER="queue")
    def test_pipeline_options_deploy_story_log_wait_rollback(self):
        pipeline = self.make_pipeline()
        story = Story.objects.create(
            team=self.team,
            project=self.project,
            story_no="COL-60",
            no_seq=60,
            type="feat",
            title="部署",
            creator=self.owner,
            branch_name="dev",
        )
        CodeBranch.objects.create(
            project=self.project,
            name="dev",
            base_branch="main",
            head_sha="a" * 40,
        )
        _, raw = self.issue(
            self.owner, ["deploy:read", "deploy:run", "deploy:prod"]
        )

        _, result, text = self.call(
            raw, "get_pipeline", {"pipeline_id": pipeline.id}, endpoint="delivery"
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "get_deploy_options",
            {"pipeline_id": pipeline.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertIn("dev", [row["name"] for row in json.loads(text)["results"]])

        _, result, text = self.call(
            raw,
            "deploy_story",
            {
                "story_id": story.id,
                "environment": "staging",
                "idempotency_key": "story-deploy",
            },
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        deployment = json.loads(text)["deployment"]
        self.assertEqual(deployment["status"], "queued")

        _, result, text = self.call(
            raw,
            "get_deployment",
            {"deployment_id": deployment["id"]},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)

        _, result, text = self.call(
            raw,
            "tail_deployment_log",
            {"deployment_id": deployment["id"]},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["lines"], [])

        _, result, text = self.call(
            raw,
            "wait_deployment",
            {"deployment_id": deployment["id"], "timeout_s": 1},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertTrue(json.loads(text).get("pending"))

        Deployment.objects.filter(id=deployment["id"]).update(
            status=Deployment.STATUS_SUCCESS
        )
        _, result, text = self.call(
            raw,
            "rollback_deployment",
            {
                "deployment_id": deployment["id"],
                "confirm": f"ROLLBACK {deployment['id']}",
            },
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertEqual(json.loads(text)["rollback_of"], deployment["id"])

    def test_get_and_cancel_deployment(self):
        pipeline = self.make_pipeline()
        deployment = Deployment.objects.create(
            team=self.team,
            pipeline=pipeline,
            pipeline_name=pipeline.name,
            branch="dev",
            status=Deployment.STATUS_RUNNING,
            operator=self.member,
            operator_name="member",
        )
        _, raw = self.issue(self.member, ["deploy:read", "deploy:run"])
        _, result, text = self.call(
            raw,
            "get_deployment",
            {"deployment_id": deployment.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        _, result, text = self.call(
            raw,
            "cancel_deployment",
            {"deployment_id": deployment.id},
            endpoint="delivery",
        )
        self.assertFalse(result.get("isError"), text)
        self.assertTrue(json.loads(text)["cancel_requested"])
