from rest_framework import serializers


class McpTokenCreateSerializer(serializers.Serializer):
    name = serializers.CharField(
        max_length=64, required=False, allow_blank=True, default=""
    )
    scopes = serializers.ListField(
        child=serializers.CharField(max_length=32),
        allow_empty=False,
    )
    expires_in_days = serializers.IntegerField(
        required=False, allow_null=True, min_value=1, max_value=180
    )

    def validate_scopes(self, value):
        return list(dict.fromkeys(item.strip() for item in value if item.strip()))
