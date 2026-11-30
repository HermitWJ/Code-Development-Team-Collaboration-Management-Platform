from django.conf import settings
from django.db import models


class Notification(models.Model):
    """一条通知 = 一个事件给一个用户的一次提醒。

    `dedupe_key` 是幂等的根据：同一个键重复触发只会有一条记录，跨请求重试、
    定时校准、webhook 重投都不会把用户的通知刷屏。
    """

    PRIORITY_HIGH = "high"
    PRIORITY_NORMAL = "normal"
    PRIORITY_LOW = "low"
    PRIORITY_CHOICES = [
        (PRIORITY_HIGH, "高"),
        (PRIORITY_NORMAL, "普通"),
        (PRIORITY_LOW, "低"),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="notifications",
    )
    event_type = models.CharField(max_length=32)
    title = models.CharField(max_length=200)
    body = models.TextField(blank=True, default="")
    # 站内跳转地址（相对路径），前端点击时用路由打开
    url = models.CharField(max_length=500, blank=True, default="")
    priority = models.CharField(
        max_length=16, choices=PRIORITY_CHOICES, default=PRIORITY_NORMAL
    )
    # 为空表示这条通知不做去重（每次触发都是新消息）
    dedupe_key = models.CharField(max_length=160, null=True, blank=True)
    read_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notification"
        ordering = ["-created_at", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["user", "dedupe_key"], name="uk_notification_user_dedupe"
            )
        ]

    @property
    def is_read(self):
        return self.read_at is not None

    def __str__(self):
        return f"{self.user_id} {self.event_type} {self.title}"


class NotificationDelivery(models.Model):
    """投递记录：一条通知往每个通道各发一次，结果留痕。"""

    STATUS_PENDING = "pending"
    STATUS_SENT = "sent"
    STATUS_FAILED = "failed"
    STATUS_CHOICES = [
        (STATUS_PENDING, "待投递"),
        (STATUS_SENT, "已送达"),
        (STATUS_FAILED, "失败"),
    ]

    CHANNEL_IN_APP = "in_app"
    CHANNEL_DINGTALK = "dingtalk"
    CHANNEL_CHOICES = [
        (CHANNEL_IN_APP, "站内"),
        (CHANNEL_DINGTALK, "钉钉"),
    ]

    notification = models.ForeignKey(
        Notification, on_delete=models.CASCADE, related_name="deliveries"
    )
    channel = models.CharField(
        max_length=16, choices=CHANNEL_CHOICES, default=CHANNEL_IN_APP
    )
    status = models.CharField(
        max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING
    )
    attempts = models.PositiveIntegerField(default=0)
    last_error = models.CharField(max_length=255, blank=True, default="")
    sent_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = "notification_delivery"
        ordering = ["id"]
