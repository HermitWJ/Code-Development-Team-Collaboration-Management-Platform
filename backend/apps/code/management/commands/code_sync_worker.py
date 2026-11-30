"""代码同步 worker：消费待执行任务，并按间隔做定时校准。

生产部署（宝塔 Supervisor 常驻）：
    python manage.py code_sync_worker
排障时只跑一轮：
    python manage.py code_sync_worker --once
"""

import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.code.sync_service import queue_calibration, run_pending_tasks


class Command(BaseCommand):
    help = "代码同步 worker：执行同步任务并定时校准分支 head"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只跑一轮就退出")
        parser.add_argument("--interval", type=int, default=5, help="轮询间隔秒数")
        parser.add_argument(
            "--calibrate", type=int, default=300, help="校准间隔秒数"
        )

    def handle(self, *args, **options):
        interval = max(1, options["interval"])
        calibrate_every = max(30, options["calibrate"])
        last_calibrate = time.monotonic()
        self.stdout.write("代码同步 worker 已启动")
        while True:
            processed = run_pending_tasks()
            if processed:
                self.stdout.write(f"处理了 {processed} 个同步任务")
            now = time.monotonic()
            if now - last_calibrate >= calibrate_every:
                created = queue_calibration()
                if created:
                    self.stdout.write(f"排入 {created} 个校准任务")
                last_calibrate = now
            if options["once"]:
                break
            time.sleep(interval)
        self.stdout.write(f"worker 结束，时间 {timezone.now():%Y-%m-%d %H:%M:%S}")
