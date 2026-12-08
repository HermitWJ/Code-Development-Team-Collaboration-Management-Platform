from rest_framework import serializers


class SendCodeSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=190)


class RegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=32, trim_whitespace=True)
    email = serializers.EmailField(max_length=190)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    code = serializers.CharField(max_length=6, min_length=6)


class InviteRegisterSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=32, trim_whitespace=True)
    email = serializers.EmailField(max_length=190, required=False, allow_blank=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False)
    # 团队统一邀请码：团队配置后必填（是否必填由服务端按团队现状判定）
    team_code = serializers.CharField(
        max_length=32, required=False, allow_blank=True, default=""
    )
