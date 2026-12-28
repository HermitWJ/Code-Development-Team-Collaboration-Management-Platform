from rest_framework import serializers

from apps.delivery.models import (
    DeployServer,
    Deployment,
    Pipeline,
    normalize_work_dir,
)
from apps.delivery.runner import is_valid_branch

MAX_STAGES = 30
STAGE_TYPES = {"shell", "http"}
SSH_USER_RE = r"^[A-Za-z0-9._-]{1,64}$"


def _valid_abs_path(value):
    text = (value or "").strip()
    if not text.startswith("/"):
        return False
    if ".." in text.split("/"):
        return False
    return True


class DeployServerSerializer(serializers.ModelSerializer):
    provider_label = serializers.CharField(
        source="get_provider_display", read_only=True
    )
    auth_label = serializers.CharField(source="get_auth_display", read_only=True)
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    os_label = serializers.CharField(source="get_os_family_display", read_only=True)
    has_credential = serializers.BooleanField(read_only=True)
    fingerprint_short = serializers.SerializerMethodField()
    pipeline_count = serializers.SerializerMethodField()
    onboarding = serializers.SerializerMethodField()
    deploy_binding = serializers.SerializerMethodField()

    # 只进不出：空串表示不改动，clear_credential=true 才清空
    credential = serializers.CharField(
        write_only=True, required=False, allow_blank=True, max_length=8000
    )
    clear_credential = serializers.BooleanField(write_only=True, required=False)

    class Meta:
        model = DeployServer
        fields = [
            "id",
            "name",
            "provider",
            "provider_label",
            "region",
            "host",
            "ssh_port",
            "ssh_user",
            "auth_type",
            "auth_label",
            "has_credential",
            "credential",
            "clear_credential",
            "credential_hint",
            "host_key_fingerprint",
            "fingerprint_short",
            "os_family",
            "os_label",
            "work_root",
            "web_root",
            "deploy_dir",
            "repo_url",
            "repo_branch",
            "service_name",
            "python_bin",
            "facts",
            "status",
            "status_label",
            "last_checked_at",
            "last_error",
            "notes",
            "pipeline_count",
            "onboarding",
            "deploy_binding",
            "created_at",
            "updated_at",
        ]
        read_only_fields = [
            "credential_hint",
            "host_key_fingerprint",
            "facts",
            "status",
            "last_checked_at",
            "last_error",
            "created_at",
            "updated_at",
        ]

    def get_fingerprint_short(self, obj):
        value = obj.host_key_fingerprint or ""
        return value[-16:] if value else ""

    def get_pipeline_count(self, obj):
        return obj.pipelines.count()

    def get_deploy_binding(self, obj):
        return (obj.facts or {}).get("deploy_binding") or None

    def get_onboarding(self, obj):
        facts = obj.facts or {}
        binding = facts.get("deploy_binding") or {}
        custom_bound = bool(binding.get("script")) and binding.get("mode") in (
            "custom",
            "existing",
        )

        def step(key, label, done, hint):
            return {"key": key, "label": label, "done": bool(done), "hint": hint}

        check_keys = ("GIT", "PYTHON") if custom_bound else ("GIT", "PYTHON", "NODE", "NPM")
        missing = [
            key
            for key in check_keys
            if facts.get(key) in (None, "", "none")
        ]
        steps = [
            step(
                "credential",
                "配置 SSH 凭据",
                obj.has_credential,
                "编辑服务器，填写私钥或密码",
            ),
            step(
                "connect",
                "测试连接",
                obj.status == DeployServer.STATUS_ONLINE,
                "点「测试连接」，通过后会自动记录主机指纹",
            ),
            step(
                "deps",
                "安装基础依赖",
                bool(facts) and not missing,
                "缺 git / python3 / node / npm 时按报告命令补齐",
            ),
            step(
                "repo",
                "检出代码",
                facts.get("REPO_ROOT") not in (None, "", "none"),
                "初始化脚本加 --repo，或手工 git clone 到工作目录",
            ),
            step(
                "script",
                "下发部署脚本",
                facts.get("DEPLOY_SCRIPT") == "yes" or bool(binding.get("script")),
                "点「下发部署脚本」完成预检下发，或直接绑定服务器已有的自定义入口",
            ),
            step(
                "pipeline",
                "绑定流水线",
                obj.pipelines.exists(),
                "新建/编辑流水线，把执行服务器选成这台",
            ),
        ]
        return {
            "steps": steps,
            "done": sum(1 for item in steps if item["done"]),
            "total": len(steps),
        }

    def validate_name(self, value):
        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("请填写服务器名称")
        return name

    def validate_host(self, value):
        host = (value or "").strip()
        if not host:
            raise serializers.ValidationError("请填写服务器地址")
        if "://" in host or "/" in host or any(ch.isspace() for ch in host):
            raise serializers.ValidationError("只填 IP 或域名，不要带协议与路径")
        if len(host) > 255:
            raise serializers.ValidationError("地址过长")
        return host

    def validate_ssh_port(self, value):
        if not 1 <= int(value) <= 65535:
            raise serializers.ValidationError("端口需在 1~65535 之间")
        return int(value)

    def validate_ssh_user(self, value):
        import re

        user = (value or "").strip()
        if not re.match(SSH_USER_RE, user):
            raise serializers.ValidationError("登录名只允许字母、数字、. _ -")
        return user

    def validate_service_name(self, value):
        import re

        name = (value or "").strip()
        if not re.match(r"^[A-Za-z0-9@._-]{1,64}$", name):
            raise serializers.ValidationError("服务名不合法")
        return name

    def validate_work_root(self, value):
        if not _valid_abs_path(value):
            raise serializers.ValidationError("工作根目录必须是绝对路径，且不能包含 ..")
        return value.strip()

    def validate_web_root(self, value):
        if not _valid_abs_path(value):
            raise serializers.ValidationError("Web 根目录必须是绝对路径，且不能包含 ..")
        return value.strip()

    def validate_deploy_dir(self, value):
        if not _valid_abs_path(value):
            raise serializers.ValidationError("部署脚本目录必须是绝对路径，且不能包含 ..")
        return value.strip()

    def validate_python_bin(self, value):
        text = (value or "").strip()
        if ".." in text:
            raise serializers.ValidationError("Python 路径不能包含 ..")
        return text

    def validate_repo_url(self, value):
        text = (value or "").strip()
        if len(text) > 255:
            raise serializers.ValidationError("仓库地址过长")
        if any(ch.isspace() for ch in text):
            raise serializers.ValidationError("仓库地址不能包含空格")
        return text

    def validate_repo_branch(self, value):
        branch = (value or "").strip() or "main"
        if not is_valid_branch(branch):
            raise serializers.ValidationError("仓库分支名不合法")
        return branch

    def validate(self, attrs):
        instance = self.instance
        credential = attrs.get("credential")
        clear = attrs.get("clear_credential")
        if clear:
            attrs.pop("credential", None)
        elif credential is not None:
            attrs["credential"] = credential.strip()
        if not instance and not attrs.get("credential") and not clear:
            raise serializers.ValidationError(
                {"credential": "首次添加服务器必须填写私钥或密码"}
            )
        auth_type = attrs.get("auth_type") or (
            instance.auth_type if instance else "key"
        )
        if (
            instance
            and "auth_type" in attrs
            and auth_type != instance.auth_type
            and not attrs.get("credential")
            and not clear
        ):
            raise serializers.ValidationError(
                {"credential": "切换登录方式后需要重新填写私钥或密码"}
            )
        if auth_type == "key" and attrs.get("credential"):
            if "PRIVATE KEY" not in attrs["credential"]:
                raise serializers.ValidationError(
                    {
                        "credential": (
                            "看起来不是 OpenSSH/PEM 私钥内容：请粘贴以 "
                            "-----BEGIN ... PRIVATE KEY----- 开头的私钥全文；"
                            "PuTTY 的 .ppk 文件需先用 PuTTYgen 转成 OpenSSH 格式，"
                            "公钥（.pub）不能代替私钥"
                        )
                    }
                )
        return attrs

    def create(self, validated_data):
        credential = validated_data.pop("credential", None)
        validated_data.pop("clear_credential", None)
        server = DeployServer(**validated_data)
        server.set_credential(credential)
        server.save()
        return server

    def update(self, instance, validated_data):
        has_credential = "credential" in validated_data
        credential = validated_data.pop("credential", None)
        clear = validated_data.pop("clear_credential", False)
        for key, value in validated_data.items():
            setattr(instance, key, value)
        if clear:
            instance.set_credential(None)
        elif has_credential and credential:
            instance.set_credential(credential)
        instance.save()
        return instance



def _clean_stage(stage, index):
    if not isinstance(stage, dict):
        raise serializers.ValidationError(f"第 {index + 1} 个阶段格式不正确")
    name = str(stage.get("name") or "").strip()
    if not name:
        raise serializers.ValidationError(f"第 {index + 1} 个阶段缺少名称")
    kind = str(stage.get("type") or "shell").strip().lower()
    if kind not in STAGE_TYPES:
        raise serializers.ValidationError(
            f"阶段「{name}」的类型只能是 shell 或 http"
        )
    command = str(stage.get("command") or "").strip()
    if kind == "shell" and not command:
        raise serializers.ValidationError(f"阶段「{name}」缺少命令")
    try:
        timeout = int(stage.get("timeout") or 600)
    except (TypeError, ValueError):
        raise serializers.ValidationError(f"阶段「{name}」的超时必须是整数")
    if not 1 <= timeout <= 3600:
        raise serializers.ValidationError(f"阶段「{name}」的超时需在 1~3600 秒之间")
    payload = {
        "key": str(stage.get("key") or f"s{index + 1}")[:32],
        "name": name[:64],
        "type": kind,
        "command": command[:2000],
        "timeout": timeout,
        "optional": bool(stage.get("optional")),
        "enabled": stage.get("enabled") is not False,
    }
    if not payload["enabled"] and stage.get("yielded_by_capability"):
        payload["yielded_by_capability"] = True
    if kind == "http":
        try:
            payload["expect"] = int(stage.get("expect") or 200)
        except (TypeError, ValueError):
            raise serializers.ValidationError(f"阶段「{name}」的期望状态码必须是整数")
    return payload


class PipelineSerializer(serializers.ModelSerializer):
    project_id = serializers.ReadOnlyField()
    project_name = serializers.CharField(source="project.name", read_only=True)
    server_name = serializers.CharField(source="server.name", read_only=True)
    server_provider = serializers.CharField(source="server.provider", read_only=True)
    server_status = serializers.CharField(source="server.status", read_only=True)
    environment_label = serializers.CharField(
        source="get_environment_display", read_only=True
    )
    last_status_label = serializers.CharField(
        source="get_last_status_display", read_only=True
    )
    stats = serializers.SerializerMethodField()
    is_busy = serializers.SerializerMethodField()

    class Meta:
        model = Pipeline
        fields = [
            "id",
            "project",
            "project_id",
            "project_name",
            "server",
            "server_name",
            "server_provider",
            "server_status",
            "name",
            "environment",
            "environment_label",
            "description",
            "work_dir",
            "repo_url",
            "default_branch",
            "production_branch",
            "allowed_branches",
            "allowed_branch_glob",
            "stages",
            "engine_script",
            "deploy_target",
            "health_check_url",
            "auto_rollback",
            "auto_rollback_yielded",
            "enabled",
            "last_status",
            "last_status_label",
            "last_run_at",
            "last_operator",
            "created_at",
            "updated_at",
            "stats",
            "is_busy",
        ]
        read_only_fields = [
            "last_status",
            "last_run_at",
            "last_operator",
            "created_at",
            "updated_at",
        ]

    def get_stats(self, obj):
        stats_map = self.context.get("stats_map") or {}
        row = stats_map.get(obj.id) or {}
        total = row.get("total", 0)
        success = row.get("success", 0)
        return {
            "total": total,
            "success": success,
            "failed": row.get("failed", 0),
            "success_rate": round(success * 100 / total) if total else None,
            "avg_duration_ms": row.get("avg_duration_ms") or 0,
        }

    def get_is_busy(self, obj):
        busy_ids = self.context.get("busy_pipeline_ids")
        if busy_ids is None:
            return False
        return obj.id in busy_ids

    def validate_name(self, value):
        name = (value or "").strip()
        if not name:
            raise serializers.ValidationError("请填写流水线名称")
        return name

    def validate_work_dir(self, value):
        work_dir = normalize_work_dir(value)
        if not work_dir:
            raise serializers.ValidationError("请填写服务器上的工作目录")
        if len(work_dir) > 255 or not _valid_abs_path(work_dir):
            raise serializers.ValidationError("工作目录必须是绝对路径且不能包含 ..")
        return work_dir

    def validate_deploy_target(self, value):
        import re

        target = (value or "").strip()
        if target and not re.match(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,47}$", target):
            raise serializers.ValidationError("部署目标名只允许字母、数字、_、-")
        return target

    def validate_project(self, value):
        if value is None:
            raise serializers.ValidationError("流水线必须绑定所属项目，以实现项目级隔离")
        return value

    def validate_default_branch(self, value):
        branch = (value or "").strip()
        if not is_valid_branch(branch):
            raise serializers.ValidationError("默认分支名不合法")
        return branch

    def validate_production_branch(self, value):
        branch = (value or "").strip()
        if not is_valid_branch(branch):
            raise serializers.ValidationError("生产分支名不合法")
        return branch

    def validate_stages(self, value):
        if not isinstance(value, list):
            raise serializers.ValidationError("阶段必须是一个数组")
        if len(value) > MAX_STAGES:
            raise serializers.ValidationError(f"阶段最多 {MAX_STAGES} 个")
        return [_clean_stage(stage, index) for index, stage in enumerate(value)]

    def validate_allowed_branches(self, value):
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("分支白名单必须是数组")
        branches = [str(item).strip() for item in value if str(item).strip()]
        for branch in branches:
            if not is_valid_branch(branch):
                raise serializers.ValidationError(f"分支名 {branch} 不合法")
        return branches

    def validate_allowed_branch_glob(self, value):
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise serializers.ValidationError("分支通配符必须是数组")
        return [str(item).strip() for item in value if str(item).strip()][:20]


def _stage_summary(deployment):
    states = deployment.stage_states or []
    done = sum(1 for state in states if state.get("status") in ("success", "skipped"))
    return {"done": done, "total": len(states)}


class DeploymentListSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(source="get_status_display", read_only=True)
    trigger_label = serializers.CharField(source="get_trigger_display", read_only=True)
    executor_label = serializers.CharField(
        source="get_executor_display", read_only=True
    )
    environment_label = serializers.SerializerMethodField()
    commit_short = serializers.SerializerMethodField()
    stage_summary = serializers.SerializerMethodField()
    is_active = serializers.BooleanField(read_only=True)
    can_rollback = serializers.SerializerMethodField()
    has_log = serializers.SerializerMethodField()

    class Meta:
        model = Deployment
        fields = [
            "id",
            "pipeline",
            "pipeline_name",
            "environment",
            "environment_label",
            "project_name",
            "server_name",
            "executor",
            "executor_label",
            "branch",
            "commit_before",
            "commit_after",
            "commit_short",
            "commit_subject",
            "status",
            "status_label",
            "trigger",
            "trigger_label",
            "operator_name",
            "stage_summary",
            "created_at",
            "started_at",
            "finished_at",
            "duration_ms",
            "note",
            "rollback_of",
            "is_active",
            "can_rollback",
            "has_log",
        ]

    def get_environment_label(self, obj):
        return dict(Pipeline.ENV_CHOICES).get(obj.environment, obj.environment or "-")

    def get_commit_short(self, obj):
        return (obj.commit_after or obj.commit_before or "")[:8]

    def get_stage_summary(self, obj):
        return _stage_summary(obj)

    def get_can_rollback(self, obj):
        if obj.is_active or obj.rollback_of_id is not None:
            return False
        pipeline = obj.pipeline
        if pipeline is None or not pipeline.enabled:
            return False
        return bool(pipeline.production_branch) and obj.branch != pipeline.production_branch

    def get_has_log(self, obj):
        return bool(obj.log_file)


class DeploymentDetailSerializer(DeploymentListSerializer):
    stage_states = serializers.JSONField(read_only=True)

    class Meta(DeploymentListSerializer.Meta):
        fields = DeploymentListSerializer.Meta.fields + [
            "stage_states",
            "exit_code",
            "error_message",
            "log_file",
            "log_lines",
        ]
