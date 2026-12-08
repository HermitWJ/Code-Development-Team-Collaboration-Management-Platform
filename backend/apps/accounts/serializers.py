from rest_framework import serializers

from apps.accounts.registration import PHONE_RE, normalize_phone


class PhoneField(serializers.CharField):
    """手机号：允许 +86/空格/短横线写法，最终统一成 11 位大陆号码。"""

    default_error_messages = {
        "invalid": "手机号不合法：请填 11 位大陆手机号",
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("max_length", 20)
        kwargs.setdefault("trim_whitespace", True)
        super().__init__(**kwargs)

    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        phone = normalize_phone(value)
        if not PHONE_RE.fullmatch(phone):
            self.fail("invalid")
        return phone


class SendCodeSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=190)


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=32, trim_whitespace=True)
    email = serializers.EmailField(max_length=190)
    phone = PhoneField()
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    code = serializers.CharField(max_length=6, min_length=6)


class InviteRegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=32, trim_whitespace=True)
    email = serializers.EmailField(max_length=190)
    phone = PhoneField()
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    # 团队统一邀请码：团队配置后必填（是否必填由服务端按团队现状判定）
    team_code = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
