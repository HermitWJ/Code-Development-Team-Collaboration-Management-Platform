from rest_framework import serializers

from apps.code.models import CodeBranch


class CodeBranchSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_last_sync_status_display", read_only=True
    )
    fork_short_sha = serializers.SerializerMethodField()
    head_short_sha = serializers.SerializerMethodField()

    class Meta:
        model = CodeBranch
        fields = [
            "id", "project", "name", "base_branch",
            "fork_point_sha", "fork_short_sha", "head_sha", "head_short_sha",
            "commit_count", "last_synced_at", "last_sync_status", "status_label",
            "last_sync_message", "created_at", "updated_at",
        ]

    def get_fork_short_sha(self, obj):
        return obj.fork_point_sha[:8] if obj.fork_point_sha else ""

    def get_head_short_sha(self, obj):
        return obj.head_sha[:8] if obj.head_sha else ""
