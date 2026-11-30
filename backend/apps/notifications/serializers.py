from rest_framework import serializers

from apps.notifications.events import EVENT_LABELS
from apps.notifications.models import Notification


class NotificationSerializer(serializers.ModelSerializer):
    is_read = serializers.SerializerMethodField()
    event_label = serializers.SerializerMethodField()

    class Meta:
        model = Notification
        fields = [
            "id", "event_type", "event_label", "title", "body", "url",
            "priority", "is_read", "read_at", "created_at",
        ]

    def get_is_read(self, obj):
        return obj.read_at is not None

    def get_event_label(self, obj):
        return EVENT_LABELS.get(obj.event_type, obj.event_type)
