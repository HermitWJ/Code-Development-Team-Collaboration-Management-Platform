"""通知事件层。

业务侧只调用 `notify()`，不关心去重、投递记录与优先级默认值 —— 这些规则集中在这里，
将来加钉钉通道也只改这一层。
"""

from django.utils import timezone

from apps.notifications.events import EVENT_PRIORITIES
from apps.notifications.models import Notification, NotificationDelivery


def notify(
    user,
    event_type,
    title,
    body="",
    url="",
    priority=None,
    dedupe_key=None,
):
    """给一个用户产生一条通知。

    - 传了 `dedupe_key` 时幂等：同一个键重复调用只保留第一条，不会刷屏；
    - 站内通道立即视为已送达，同时留一条投递记录，便于后续排查其它通道。
    """
    if user is None:
        return None

    defaults = {
        "event_type": event_type,
        "title": (title or "")[:200],
        "body": body or "",
        "url": (url or "")[:500],
        "priority": priority or EVENT_PRIORITIES.get(event_type, Notification.PRIORITY_NORMAL),
    }

    if dedupe_key:
        notification, created = Notification.objects.get_or_create(
            user=user, dedupe_key=dedupe_key, defaults=defaults
        )
    else:
        notification = Notification.objects.create(user=user, **defaults)
        created = True

    if created:
        NotificationDelivery.objects.create(
            notification=notification,
            channel=NotificationDelivery.CHANNEL_IN_APP,
            status=NotificationDelivery.STATUS_SENT,
            attempts=1,
            sent_at=timezone.now(),
        )
    return notification


def notify_many(users, event_type, title, body="", url="", priority=None, dedupe_key=None):
    """一次事件通知多个人；去重键按人加后缀，避免互相顶掉。"""
    results = []
    for user in users:
        if user is None:
            continue
        key = f"{dedupe_key}:{user.pk}" if dedupe_key else None
        results.append(
            notify(
                user,
                event_type,
                title,
                body=body,
                url=url,
                priority=priority,
                dedupe_key=key,
            )
        )
    return results
