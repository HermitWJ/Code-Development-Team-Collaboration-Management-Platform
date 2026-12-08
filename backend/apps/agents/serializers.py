import re

from rest_framework import serializers

from apps.agents import spec as spec_mod
from apps.agents.models import Agent, CapabilityModule, PromptTemplate

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{2,15}$")
MAX_TAGS = 5


class AgentSerializer(serializers.ModelSerializer):
    kind_label = serializers.SerializerMethodField()
    provider_label = serializers.CharField(
        source="get_provider_display", read_only=True
    )
    runtime_label = serializers.CharField(
        source="get_runtime_display", read_only=True
    )
    status_label = serializers.CharField(
        source="get_status_display", read_only=True
    )
    visibility_label = serializers.CharField(
        source="get_visibility_display", read_only=True
    )
    has_key = serializers.BooleanField(read_only=True)
    has_platform_token = serializers.BooleanField(read_only=True)
    env_key_available = serializers.SerializerMethodField()
    resolved_base_url = serializers.CharField(read_only=True)
    owner = serializers.SerializerMethodField()
    is_starred = serializers.SerializerMethodField()
    spec = serializers.SerializerMethodField()
    active_version = serializers.SerializerMethodField()
    tools = serializers.SerializerMethodField()
    has_unpublished_changes = serializers.SerializerMethodField()

    class Meta:
        model = Agent
        fields = [
            "id",
            "team",
            "name",
            "slug",
            "description",
            "tags",
            "business",
            "prompt",
            "kind",
            "kind_label",
            "provider",
            "provider_label",
            "base_url",
            "resolved_base_url",
            "model",
            "key_hint",
            "has_key",
            "env_key_available",
            "params",
            "enabled",
            "is_default",
            "runtime",
            "runtime_label",
            "platform_endpoint",
            "has_platform_token",
            "spec",
            "tools",
            "active_version",
            "has_unpublished_changes",
            "status",
            "status_label",
            "published_at",
            "visibility",
            "visibility_label",
            "authorizable",
            "star_count",
            "use_count",
            "note",
            "owner",
            "is_starred",
            "created_at",
            "updated_at",
        ]

    def get_kind_label(self, obj):
        # 已知场景显示中文名，自定义场景原样回显
        return spec_mod.scene_label(obj.kind)

    def get_owner(self, obj):
        user = obj.created_by
        if user is None:
            return None
        return {
            "id": user.id,
            "username": user.username,
            "display_name": user.first_name or user.username,
        }

    def get_is_starred(self, obj):
        starred = self.context.get("starred_ids")
        if starred is None:
            return False
        return obj.id in starred

    def get_env_key_available(self, obj):
        """环境变量里是否配了兜底 Key（页面上用来提示"Key 可以不填"）。"""
        from apps.ai_review import config

        return bool(config.api_key())

    def get_spec(self, obj):
        """编辑页读草稿规格；草稿为空时退回当前版本或旧列派生。"""
        return spec_mod.editable_spec(obj)

    def get_tools(self, obj):
        return spec_mod.allowed_tools(self.get_spec(obj))

    def get_has_unpublished_changes(self, obj):
        """草稿与当前发布版本是否不同：页面据此决定能否发布新版本。

        没有发布过、或草稿 checksum 与版本快照不一致，都算有未发布变更。
        """
        version = obj.active_version
        if version is None:
            return True
        draft = spec_mod.editable_spec(obj)
        return spec_mod.spec_checksum(draft) != version.checksum

    def get_active_version(self, obj):
        version = obj.active_version
        if version is None:
            return None
        return {
            "id": version.id,
            "version": version.version,
            "major": version.major,
            "minor": version.minor,
            "label": version.label,
            "checksum": version.checksum,
            "note": version.note,
            "created_at": version.created_at,
        }


class AgentUpsertSerializer(serializers.Serializer):
    """写入用：api_key 只进不出，空串表示"不改动"，null 表示清空。"""

    name = serializers.CharField(max_length=64, trim_whitespace=True)
    slug = serializers.CharField(max_length=16, trim_whitespace=True)
    description = serializers.CharField(
        max_length=1000, required=False, allow_blank=True, default=""
    )
    tags = serializers.JSONField(required=False, default=list)
    business = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    prompt = serializers.CharField(
        max_length=8000, required=False, allow_blank=True, default=""
    )
    # 场景与服务商都是「建议值 + 自由输入」：预置选项只负责带出默认，
    # 不构成白名单，最终以用户填写的内容为准。
    kind = serializers.CharField(
        max_length=32, required=False, allow_blank=True
    )
    provider = serializers.CharField(
        max_length=24, required=False, allow_blank=True
    )
    base_url = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    model = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    api_key = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, trim_whitespace=True
    )
    params = serializers.JSONField(required=False, default=dict)
    enabled = serializers.BooleanField(default=True)
    is_default = serializers.BooleanField(default=False)
    authorizable = serializers.BooleanField(default=True)
    note = serializers.CharField(
        max_length=200, required=False, allow_blank=True, default=""
    )
    runtime = serializers.ChoiceField(
        choices=[value for value, _ in Agent.RUNTIME_CHOICES],
        required=False,
        default=Agent.RUNTIME_EMBEDDED,
    )
    platform_endpoint = serializers.CharField(
        max_length=255, required=False, allow_blank=True, default=""
    )
    platform_token = serializers.CharField(
        required=False, allow_blank=True, allow_null=True, trim_whitespace=True
    )
    spec = serializers.JSONField(required=False)
    # 能力模块引用：只传模块 id，工具与提示词由后端按当前模块版本解析
    module_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        required=False,
        allow_empty=True,
    )

    def validate_name(self, value):
        if not value.strip():
            raise serializers.ValidationError("名称不能为空")
        return value.strip()

    def validate_slug(self, value):
        text = (value or "").strip().lower()
        if not SLUG_RE.match(text):
            raise serializers.ValidationError(
                "英文名只能用小写字母、数字与减号，以字母开头，3~16 位"
            )
        return text

    def validate_kind(self, value):
        text = (value or "").strip()
        return text or Agent.KIND_CODE_REVIEW

    def validate_provider(self, value):
        text = (value or "").strip()
        return text or Agent.PROVIDER_DEEPSEEK

    def validate_tags(self, value):
        items = []
        for raw in value or []:
            text = str(raw or "").strip()[:16]
            if text and text not in items:
                items.append(text)
            if len(items) >= MAX_TAGS:
                break
        return items

    def validate_base_url(self, value):
        text = (value or "").strip()
        if text and not text.startswith(("http://", "https://")):
            raise serializers.ValidationError("接口地址必须以 http:// 或 https:// 开头")
        return text.rstrip("/")

    def validate_params(self, value):
        data = value or {}
        if not isinstance(data, dict):
            raise serializers.ValidationError("params 必须是对象")
        clean = {}
        if "temperature" in data:
            try:
                temp = float(data["temperature"])
            except (TypeError, ValueError):
                raise serializers.ValidationError("temperature 必须是数字")
            clean["temperature"] = max(0.0, min(1.0, temp))
        if "timeout" in data:
            try:
                clean["timeout"] = max(10, min(600, int(data["timeout"])))
            except (TypeError, ValueError):
                raise serializers.ValidationError("timeout 必须是整数秒")
        if "max_steps" in data:
            try:
                clean["max_steps"] = max(1, min(30, int(data["max_steps"])))
            except (TypeError, ValueError):
                raise serializers.ValidationError("max_steps 必须是整数")
        return clean

    def validate_spec(self, value):
        if value in (None, ""):
            return {}
        if not isinstance(value, dict):
            raise serializers.ValidationError("spec 必须是对象")
        return value

    def validate_platform_endpoint(self, value):
        text = (value or "").strip()
        if text and not text.startswith(("http://", "https://")):
            raise serializers.ValidationError(
                "外部平台地址必须以 http:// 或 https:// 开头"
            )
        return text.rstrip("/")

    def validate(self, attrs):
        # partial 更新时用实例现值兜底：只改备注不应该被"模型名必填"挡住
        provider = attrs.get("provider") or getattr(
            self.instance, "provider", None
        )
        model = attrs.get("model")
        if model is None and self.instance is not None:
            model = getattr(self.instance, "model", "")
        spec = attrs.get("spec")
        if model is None and isinstance(spec, dict):
            model = (spec.get("model") or {}).get("model")
        if provider and provider != Agent.PROVIDER_FIXTURE and not model:
            raise serializers.ValidationError(
                {"model": "非本地桩的智能体必须填写模型名"}
            )
        runtime = attrs.get("runtime") or getattr(
            self.instance, "runtime", Agent.RUNTIME_EMBEDDED
        )
        endpoint = attrs.get("platform_endpoint")
        if endpoint is None and self.instance is not None:
            endpoint = self.instance.platform_endpoint
        if runtime == Agent.RUNTIME_REMOTE and not endpoint:
            raise serializers.ValidationError(
                {"platform_endpoint": "选择外部平台运行时必须填写平台地址"}
            )
        return attrs


class PreviewSerializer(serializers.Serializer):
    message = serializers.CharField(
        max_length=2000, required=False, allow_blank=True, default="你好"
    )


def _owner_brief(user):
    if user is None:
        return None
    return {
        "id": user.id,
        "username": user.username,
        "display_name": user.first_name or user.username,
    }


class PromptTemplateSerializer(serializers.ModelSerializer):
    """团队系统提示词模板：读接口回显作者与场景中文名。"""

    scene_label = serializers.SerializerMethodField()
    owner = serializers.SerializerMethodField()

    class Meta:
        model = PromptTemplate
        fields = [
            "id",
            "name",
            "scene",
            "scene_label",
            "description",
            "content",
            "tags",
            "owner",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["created_at", "updated_at"]

    def get_scene_label(self, obj):
        return spec_mod.scene_label(obj.scene)

    def get_owner(self, obj):
        return _owner_brief(obj.created_by)

    def validate_name(self, value):
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("模板名称不能为空")
        return text

    def validate_scene(self, value):
        return (value or "").strip()[:32]

    def validate_content(self, value):
        return (value or "")[:50000]

    def validate_tags(self, value):
        items = []
        for raw in value or []:
            text = str(raw or "").strip()[:16]
            if text and text not in items:
                items.append(text)
            if len(items) >= 5:
                break
        return items


class CapabilityModuleSerializer(serializers.ModelSerializer):
    """能力模块：按类型打包 MCP 接口 / Skill 技能 / 提示词，供智能体引用。"""

    tools = serializers.ListField(
        child=serializers.CharField(), required=False, allow_empty=True
    )
    kind_label = serializers.SerializerMethodField()
    tool_count = serializers.SerializerMethodField()
    tool_items = serializers.SerializerMethodField()
    owner = serializers.SerializerMethodField()

    class Meta:
        model = CapabilityModule
        fields = [
            "id",
            "name",
            "kind",
            "kind_label",
            "slug",
            "summary",
            "prompt",
            "tools",
            "tool_count",
            "tool_items",
            "skill_ref",
            "max_calls",
            "enabled",
            "owner",
            "created_at",
            "updated_at",
        ]
        read_only_fields = ["slug", "created_at", "updated_at"]

    def get_kind_label(self, obj):
        return obj.get_kind_display()

    def get_tool_count(self, obj):
        return len(obj.tools or [])

    def get_tool_items(self, obj):
        rows = []
        for name in obj.tools or []:
            item = catalog_tool(name)
            rows.append(
                {
                    "name": name,
                    "title": (item or {}).get("title") or name,
                    "pack": (item or {}).get("pack") or "",
                }
            )
        return rows

    def get_owner(self, obj):
        return _owner_brief(obj.created_by)

    def validate_name(self, value):
        text = (value or "").strip()
        if not text:
            raise serializers.ValidationError("模块名称不能为空")
        return text

    def validate_kind(self, value):
        text = (value or "").strip()
        allowed = {item[0] for item in CapabilityModule.KIND_CHOICES}
        return text if text in allowed else CapabilityModule.KIND_MCP

    def validate_tools(self, value):
        names = []
        for raw in value or []:
            text = str(raw or "").strip()
            if not text:
                continue
            if not catalog_tool(text):
                raise serializers.ValidationError(f"未登记的 MCP 工具：{text}")
            if text not in names:
                names.append(text)
        return names

    def validate_skill_ref(self, value):
        return (value or "").strip()[:200]

    def validate_max_calls(self, value):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return 8
        return max(0, min(30, number))

    def validate(self, attrs):
        kind = attrs.get("kind")
        if kind is None:
            kind = getattr(self.instance, "kind", CapabilityModule.KIND_MCP)
        tools = attrs.get("tools")
        if tools is None and self.instance is not None:
            tools = self.instance.tools
        # 只有 MCP 模块强依赖接口清单；Skill / 其他模块可以只挂提示词
        if kind == CapabilityModule.KIND_MCP and not tools:
            raise serializers.ValidationError(
                {"tools": "MCP 模块至少选择一个 MCP 接口"}
            )
        return attrs


def catalog_tool(name):
    """按名字取 MCP 工具元数据；未登记返回 None。"""
    from apps.agents import catalog

    return catalog.TOOL_BY_NAME.get(str(name or "").strip())

