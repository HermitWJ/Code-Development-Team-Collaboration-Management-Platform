from rest_framework import serializers

from apps.ai_review.models import AIReviewRun


class AIReviewRunSerializer(serializers.ModelSerializer):
    status_label = serializers.CharField(
        source="get_status_display", read_only=True
    )
    verdict_label = serializers.CharField(
        source="get_verdict_display", read_only=True
    )
    trigger_label = serializers.CharField(
        source="get_trigger_display", read_only=True
    )
    fresh = serializers.BooleanField(source="is_fresh", read_only=True)

    class Meta:
        model = AIReviewRun
        fields = [
            "id",
            "change_set",
            "head_sha",
            "round_no",
            "trigger",
            "mode",
            "target_paths",
            "trigger_label",
            "focus",
            "status",
            "status_label",
            "verdict",
            "verdict_label",
            "summary",
            "requirement_coverage",
            "security_check",
            "counts",
            "checked_scope",
            "not_covered",
            "open_questions",
            "dimensions",
            "dismissed",
            "agent",
            "provider",
            "model",
            "prompt_version",
            "rules_version",
            "steps",
            "tokens",
            "duration_ms",
            "progress",
            "progress_text",
            "error",
            "fresh",
            "created_at",
            "started_at",
            "finished_at",
        ]
