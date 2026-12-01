import re

from rest_framework import serializers

from apps.agents.models import Agent

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{2,15}$")
MAX_TAGS = 5


class AgentSerializer(serializers.ModelSerializer):
    kind_label = serializers.CharField(source="get_kind_display", read_only=True)
    provider_label = serializers.CharField(
        source="get_provider_display", read_only=True
    )
    status_label = serializers.CharField(
        source="get_status_display", read_only=True
    )
    visibility_label = serializers.CharField(
        source="get_visibility_display", read_only=True
    )
    has_key = serializers.BooleanField(read_only=True)
    env_key_available = serializers.SerializerMethodField()
    resolved_base_url = serializers.CharField(read_only=True)
    owner = serializers.SerializerMethodField()
    is_starred = serializers.SerializerMethodField()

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
    kind = serializers.ChoiceField(
        choices=[value for value, _ in Agent.KIND_CHOICES],
        default=Agent.KIND_CODE_REVIEW,
    )
    provider = serializers.ChoiceField(
        choices=[value for value, _ in Agent.PROVIDER_CHOICES]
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

    def validate(self, attrs):
        # partial 更新时用实例现值兜底：只改备注不应该被"模型名必填"挡住
        provider = attrs.get("provider") or getattr(
            self.instance, "provider", None
        )
        model = attrs.get("model")
        if model is None and self.instance is not None:
            model = getattr(self.instance, "model", "")
        if provider and provider != Agent.PROVIDER_FIXTURE and not model:
            raise serializers.ValidationError(
                {"model": "非本地桩的智能体必须填写模型名"}
            )
        return attrs


class PreviewSerializer(serializers.Serializer):
    message = serializers.CharField(
        max_length=2000, required=False, allow_blank=True, default="你好"
    )
