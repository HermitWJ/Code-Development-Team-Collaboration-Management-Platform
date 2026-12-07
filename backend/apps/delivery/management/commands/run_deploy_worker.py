"""独立部署 worker。

Web 进程只负责创建 queued 任务；worker 轮询领取并执行。
平台部署自身时，重启 collab-web 不会影响这个进程，日志与状态仍能落库。

用法：
    python manage.py run_deploy_worker            # 常驻
    python manage.py run_deploy_worker --once     # 只处理一条（排障/烟测）
"""

import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from apps.delivery.models import Deployment
from apps.delivery.runner import execute_deployment, reap_stale_all


class Command(BaseCommand):
    help = "轮询并执行排队中的部署任务（平台自部署必须常驻）"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只处理一条后退出")
        parser.add_argument(
            "--interval", type=float, default=2.0, help="空闲轮询间隔（秒）"
        )

    def handle(self, *args, **options):
        once = options["once"]
        interval = max(0.5, float(options["interval"]))
        reaped = reap_stale_all()
        if reaped:
            self.stdout.write(f"[warn] 清理僵尸部署任务 {reaped} 条")
        self.stdout.write("deploy worker started")

        while True:
            close_old_connections()
            deployment = self._claim()
            if deployment is None:
                if once:
                    self.stdout.write("no queued deployment")
                    return
                time.sleep(interval)
                continue

            self.stdout.write(
                f"claim #{deployment.id} {deployment.pipeline_name} "
                f"[{deployment.branch}]"
            )
            try:
                execute_deployment(deployment.id)
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"deployment #{deployment.id} crashed: {exc}")
            if once:
                return

    def _claim(self):
        with transaction.atomic():
            queryset = Deployment.objects.all()
            if connection.features.has_select_for_update:
                queryset = queryset.select_for_update()
            deployment = (
                queryset.filter(status=Deployment.STATUS_QUEUED)
                .order_by("id")
                .first()
            )
            if deployment is None:
                return None
            if deployment.cancel_requested:
                deployment.status = Deployment.STATUS_CANCELED
                deployment.finished_at = timezone.now()
                deployment.error_message = "排队期间被取消"
                deployment.save(
                    update_fields=["status", "finished_at", "error_message"]
                )
                self.stdout.write(f"skip #{deployment.id}: 已取消")
                return None
            deployment.status = Deployment.STATUS_RUNNING
            deployment.started_at = timezone.now()
            deployment.save(update_fields=["status", "started_at"])
            return deployment
