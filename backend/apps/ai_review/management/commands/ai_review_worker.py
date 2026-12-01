"""AI 评审 worker：消费排队中的评审任务。

生产部署（宝塔 Supervisor 常驻）：
    python manage.py ai_review_worker
排障时只跑一轮：
    python manage.py ai_review_worker --once
"""

import time

from django.core.management.base import BaseCommand
from django.utils import timezone

from apps.ai_review import config
from apps.ai_review.service import run_pending


class Command(BaseCommand):
    help = "AI 评审 worker：执行排队中的 AI 代码评审任务"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只跑一轮就退出")
        parser.add_argument("--interval", type=int, default=5, help="轮询间隔秒数")
        parser.add_argument("--limit", type=int, default=2, help="每轮最多处理几个任务")

    def handle(self, *args, **options):
        if not config.enabled():
            self.stdout.write("AI 评审未启用（AI_REVIEW_ENABLED=false），worker 退出")
            return
        if config.provider_name() in ("openai", "deepseek", "hunyuan"):
            if not config.api_key():
                self.stdout.write(
                    "警告：未配置 AI_API_KEY，任务会被标记失败而不是静默跳过"
                )
        interval = max(1, options["interval"])
        limit = max(1, options["limit"])
        self.stdout.write("AI 评审 worker 已启动")
        while True:
            done = run_pending(limit=limit)
            if done:
                self.stdout.write(f"处理了 {done} 个评审任务")
            if options["once"]:
                break
            time.sleep(interval)
        self.stdout.write(f"worker 结束，时间 {timezone.now():%Y-%m-%d %H:%M:%S}")
