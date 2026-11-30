"""站内通知接口：列表、未读数、标记已读。

通知是个人级的，不做团队隔离 —— 跨团队协作时也应该收到提醒。
"""

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.notifications.models import Notification
from apps.notifications.serializers import NotificationSerializer

MAX_LIMIT = 200


class NotificationListView(APIView):
    """我的通知（最新在前），支持只看未读与按事件类型筛选。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        params = request.query_params
        rows = Notification.objects.filter(user=request.user)
        if (params.get("unread") or "").lower() in ("1", "true", "yes"):
            rows = rows.filter(read_at__isnull=True)
        event_type = (params.get("event_type") or "").strip()
        if event_type:
            rows = rows.filter(event_type=event_type)
        try:
            limit = int(params.get("limit") or 50)
        except (TypeError, ValueError):
            limit = 50
        limit = max(1, min(limit, MAX_LIMIT))
        return Response(
            {
                "results": NotificationSerializer(rows[:limit], many=True).data,
                "unread_count": Notification.objects.filter(
                    user=request.user, read_at__isnull=True
                ).count(),
            }
        )


class NotificationUnreadCountView(APIView):
    """未读数：顶栏角标轮询这个接口。"""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        count = Notification.objects.filter(
            user=request.user, read_at__isnull=True
        ).count()
        return Response({"unread_count": count})


class NotificationReadView(APIView):
    """标记单条已读；只能读自己的通知。"""

    permission_classes = [IsAuthenticated]

    def post(self, request, notification_id):
        updated = Notification.objects.filter(
            id=notification_id, user=request.user, read_at__isnull=True
        ).update(read_at=timezone.now())
        return Response({"marked": bool(updated)})


class NotificationReadAllView(APIView):
    """全部标记已读。"""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        marked = Notification.objects.filter(
            user=request.user, read_at__isnull=True
        ).update(read_at=timezone.now())
        return Response({"marked": marked})
