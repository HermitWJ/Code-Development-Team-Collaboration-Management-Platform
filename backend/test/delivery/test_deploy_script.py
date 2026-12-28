"""部署脚本上传与下发的单元测试。"""

import shlex
from types import SimpleNamespace
from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from apps.delivery import deploy_script, remote, runner
from apps.delivery.models import DeployServer, Deployment, Pipeline
from apps.teams.models import Team, TeamMember
from .base import DeliveryTestBase


class _FakeSFTP:
    def __init__(self, files, dirs):
        self.files = files
        self.dirs = dirs

    def stat(self, path):
        if path not in self.dirs and path not in self.files:
            raise OSError("missing")
        return object()

    def mkdir(self, path):
        self.dirs.add(path)

    def chmod(self, path, mode):
        pass

    def open(self, path, mode="r"):
        files = self.files

        class _Handle:
            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def write(self, data):
                files[path] = data if isinstance(data, bytes) else data.encode("utf-8")

        return _Handle()

    def close(self):
        pass


class _FakeShell:
    shared_files = {}
    shared_dirs = set()

    def __init__(self, server):
        self.server = server
        self.client = SimpleNamespace(
            open_sftp=lambda: _FakeSFTP(self.shared_files, self.shared_dirs)
        )

    def connect(self):
        return self

    def close(self):
        pass

    def run(self, *args, **kwargs):
        return 0

    def capture(self, command, timeout=60):
        files = self.shared_files
        if "for p in " in command and "STATE" in command:
            segment = command.split("for p in ", 1)[1].split("; do", 1)[0]
            paths = shlex.split(segment)
            lines = []
            for path in paths:
                if path in files:
                    managed = b"managed-by: collab-platform" in files[path]
                    lines.append(
                        f"STATE\x1c{path}\x1cyes\x1c{'yes' if managed else 'no'}\x1cdeadbeef"
                    )
                else:
                    lines.append(f"STATE\x1c{path}\x1cno\x1cno\x1c")
            return 0, "\n".join(lines)

        if "manifest.txt" in command and "ROLLBACK_OK" in command:
            bdir = shlex.split("B=" + command.split("B=", 1)[1].splitlines()[0])[0][2:]
            manifest = files.get(f"{bdir}/manifest.txt", b"").decode()
            for target in manifest.splitlines():
                backup_file = f"{bdir}/files/{target.lstrip('/')}"
                if backup_file in files:
                    files[target] = files[backup_file]
            return 0, "ROLLBACK_OK"

        if "manifest.txt" in command and "created.txt" in command:
            # 解析多行备份脚本，按简单 shell 语义落到内存文件系统
            for raw_line in command.splitlines():
                line = raw_line.strip()
                if not line or line.startswith(":"):
                    if line.startswith(": >"):
                        path = shlex.split(line[3:].strip())[0]
                        files[path] = b""
                    continue
                if line.startswith("mkdir -p "):
                    path = shlex.split(line)[2]
                    self.shared_dirs.add(path)
                    continue
                if line.startswith("cp -p "):
                    _, _, src, dst = shlex.split(line)
                    if src in files:
                        files[dst] = files[src]
                    continue
                if line.startswith("printf "):
                    target_part, dest_part = line.split(" >> ", 1)
                    target = shlex.split(target_part.split(" ", 2)[2])[0]
                    dest = shlex.split(dest_part)[0]
                    prev = files.get(dest, b"").decode()
                    files[dest] = (prev + target + "\n").encode()
            return 0, ""

        if " capabilities" in command or command.endswith(" capabilities"):
            conf = files.get(f"{self.server.deploy_dir.rstrip('/')}/deploy.conf", b"").decode()
            if "ENGINE=custom" in conf:
                return 0, '{"engine":"custom","manages_git":false,"manages_rollback":false,"manages_health_check":false}\n'
            return 0, '{"engine":"builtin","manages_git":true,"manages_rollback":true,"manages_health_check":true}\n'
        if " doctor" in command:
            return 0, "doctor ok"
        if "--dry-run" in command:
            return 0, "dry-run ok"
        return 0, ""


class DeployScriptUploadTests(TestCase):
    def test_normalize_target_preserves_dot_venv_and_validates_args(self):
        target = deploy_script.normalize_target(
            {
                "name": "old",
                "backend_dir": "/srv/nky/NKY-Backend",
                "python_bin": ".venv/bin/python",
                "skip_migrate": True,
                "target_args": "old",
            }
        )
        self.assertEqual(target["python_bin"], "/srv/nky/NKY-Backend/.venv/bin/python")
        self.assertEqual(target["root_dir"], "/srv/nky")
        self.assertIn("PYTHON_BIN=/srv/nky/NKY-Backend/.venv/bin/python", deploy_script.target_conf_text(target))
        with self.assertRaises(deploy_script.DeployScriptError):
            deploy_script.normalize_target({"name": "bad;name", "root_dir": "/srv/x"})

    def setUp(self):
        _FakeShell.shared_files = {}
        _FakeShell.shared_dirs = set()
        user = get_user_model().objects.create_user(username="up-owner", password="x")
        self.team = Team.objects.create(name="下发测试团队", slug="UPLD", owner=user)
        self.server = DeployServer.objects.create(
            team=self.team,
            name="目标机",
            deploy_dir="/www/wwwroot/deploy",
            work_root="/www/wwwroot/collab",
            web_root="/www/wwwroot/collab-web",
        )
        self.patcher = patch.object(deploy_script, "RemoteShell", _FakeShell)
        self.patcher.start()
        self.addCleanup(self.patcher.stop)

    def test_builtin_upload_minimal_targets_and_protects_legacy(self):
        files = _FakeShell.shared_files
        legacy = "/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh"
        custom_script = b"#!/usr/bin/env bash\nexec /opt/nky-deploy/scripts/deploy.sh \"$@\"\n"
        files[legacy] = custom_script

        result = deploy_script.upload(
            self.server,
            {
                "mode": "builtin",
                "targets": [
                    {
                        "name": "new",
                        "root_dir": "/www/wwwroot/nky-new",
                        "backend_dir": "/www/wwwroot/nky-new/NKY-Backend",
                        "service": "nky-backend",
                        "health_url": "http://127.0.0.1:8000/api/",
                    },
                    {
                        "name": "old",
                        "root_dir": "/www/wwwroot/nky-old",
                        "skip_migrate": True,
                        "target_args": "old",
                    },
                ],
            },
        )
        self.assertTrue(result["ok"], result)
        self.assertIn("/www/wwwroot/deploy/.collab/engine/scripts/deploy.sh", files)
        entry_bytes = files["/www/wwwroot/deploy/deploy.sh"]
        self.assertIn(b"managed-by: collab-platform", entry_bytes)
        self.assertIn(b"SKIP_MIGRATE=1", files["/www/wwwroot/deploy/targets/old.conf"])
        self.assertIn(b"TARGET_ENGINE_ARGS=old", files["/www/wwwroot/deploy/targets/old.conf"])
        # 历史自定义脚本原样保留，且不会一锅端下发 bootstrap/install/SKILL
        self.assertEqual(files[legacy], custom_script)
        self.assertFalse(any("bootstrap.sh" in k or "install.sh" in k or k.endswith("SKILL.md") for k in files))
        self.assertEqual(self.server.facts["DEPLOY_SCRIPT"], "yes")
        self.assertEqual(self.server.facts["deploy_binding"]["mode"], "builtin")

    def test_custom_engine_and_conflict_keep_then_rollback(self):
        files = _FakeShell.shared_files
        entry = "/www/wwwroot/deploy/deploy.sh"
        original = b"#!/usr/bin/env bash\necho custom-entry \"$@\"\n"
        files[entry] = original
        custom_engine = "/opt/nky-deploy/scripts/deploy.sh"
        files[custom_engine] = b"#!/usr/bin/env bash\n"

        kept = deploy_script.upload(
            self.server,
            {
                "mode": "custom",
                "custom_engine": custom_engine,
                "conflict_policy": "keep",
                "targets": [{"name": "new", "root_dir": "/srv/nky"}],
            },
        )
        self.assertTrue(kept["preserved_entry"])
        self.assertEqual(files[entry], original)
        self.assertEqual(kept["script"], entry)

        replaced = deploy_script.upload(
            self.server,
            {
                "mode": "custom",
                "custom_engine": custom_engine,
                "conflict_policy": "backup",
                "targets": [
                    {"name": "new", "root_dir": "/srv/nky-new", "target_args": "new"},
                    {"name": "old", "root_dir": "/srv/nky-old", "target_args": "old", "skip_migrate": True},
                ],
            },
        )
        self.assertIn(b"managed-by: collab-platform", files[entry])
        self.assertIn(b"CUSTOM_ENGINE=/opt/nky-deploy/scripts/deploy.sh", files["/www/wwwroot/deploy/deploy.conf"])
        self.assertTrue(replaced["backup_dir"])
        self.assertFalse(replaced["capabilities"]["manages_git"])

        rolled = deploy_script.rollback(self.server)
        self.assertTrue(rolled["ok"])
        self.assertEqual(files[entry], original)

    def test_existing_mode_binds_without_writing_any_file(self):
        files = _FakeShell.shared_files
        legacy = "/www/wwwroot/deploy/skill/collab-deploy/scripts/deploy.sh"
        files[legacy] = b"#!/usr/bin/env bash\necho hi\n"
        before = dict(files)
        result = deploy_script.upload(
            self.server,
            {"mode": "existing", "existing_script": legacy},
        )
        self.assertTrue(result["ok"])
        self.assertEqual(files, before)
        self.assertEqual(result["script"], legacy)
        self.assertEqual(self.server.facts["deploy_binding"]["mode"], "existing")
