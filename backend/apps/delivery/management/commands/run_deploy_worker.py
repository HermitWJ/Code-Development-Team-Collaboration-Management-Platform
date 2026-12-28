"""独立部署 worker。

Web 进程只负责创建 queued 任务；worker 轮询领取并执行。
不同项目（且不共用检出目录）的任务可以并行执行，同项目/同目录保持互斥。

用法：
    python manage.py run_deploy_worker                       # 常驻
    python manage.py run_deploy_worker --once                # 同步执行一条后退出
    python manage.py run_deploy_worker --concurrency 4       # 最大并行任务数
"""

import os
import threading
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections, connection, transaction
from django.utils import timezone

from apps.delivery.models import Deployment, normalize_work_dir
from apps.delivery.runner import execute_deployment, reap_stale_all


class Command(BaseCommand):
    help = "轮询并执行排队中的部署任务（按项目/工作目录隔离并发）"

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true", help="只处理一条后退出")
        parser.add_argument(
            "--interval", type=float, default=2.0, help="空闲轮询间隔（秒）"
        )
        parser.add_argument(
            "--concurrency",
            type=int,
            default=int(os.environ.get("DELIVERY_WORKER_CONCURRENCY", "4") or 4),
            help="同时执行的部署任务上限（仍按项目/目录互斥）",
        )

    def handle(self, *args, **options):
        once = options["once"]
        interval = max(0.5, float(options["interval"]))
        concurrency = max(1, int(options["concurrency"]))
        reaped = reap_stale_all()
        if reaped:
            self.stdout.write(f"[warn] 清理僵尸部署任务 {reaped} 条")
        self.stdout.write(f"deploy worker started (concurrency={concurrency})")

        running = {}
        running_lock = threading.Lock()

        def worker_body(dep_id):
            close_old_connections()
            try:
                execute_deployment(dep_id)
            except Exception as exc:  # noqa: BLE001
                self.stderr.write(f"deployment #{dep_id} crashed: {exc}")
            finally:
                with running_lock:
                    running.pop(dep_id, None)

        while True:
            close_old_connections()
            with running_lock:
                finished = [k for k, t in running.items() if not t.is_alive()]
                for k in finished:
                    running.pop(k, None)
                slots = 1 if once else max(0, concurrency - len(running))
                busy_ids = list(running.keys())

            claimed_any = False
            for _ in range(slots):
                deployment = self._claim(exclude_ids=busy_ids)
                if deployment is None:
                    break
                claimed_any = True
                if once:
                    self.stdout.write(
                        f"claim #{deployment.id} {deployment.pipeline_name} [{deployment.branch}]"
                    )
                    execute_deployment(deployment.id)
                    return

                self.stdout.write(
                    f"claim #{deployment.id} {deployment.pipeline_name} "
                    f"[{deployment.branch}] (project={deployment.project_id or '-'})"
                )
                thread = threading.Thread(
                    target=worker_body,
                    args=(deployment.id,),
                    daemon=True,
                    name=f"deploy-worker-{deployment.id}",
                )
                with running_lock:
                    running[deployment.id] = thread
                    busy_ids.append(deployment.id)
                thread.start()

            if once and not claimed_any:
                self.stdout.write("no queued deployment")
                return
            time.sleep(interval if not claimed_any else 0.2)

    def _claim(self, exclude_ids=None):
        from django.db.models import Q

        exclude_ids = exclude_ids or []
        with transaction.atomic():
            base = (
                Deployment.objects.filter(status=Deployment.STATUS_QUEUED)
                .select_related("pipeline")
                .exclude(id__in=exclude_ids)
            )
            for candidate in base.order_by("id")[:20]:
                if candidate.cancel_requested:
                    Deployment.objects.filter(pk=candidate.pk, status=Deployment.STATUS_QUEUED).update(
                        status=Deployment.STATUS_CANCELED,
                        finished_at=timezone.now(),
                        error_message="排队期间被取消",
                    )
                    self.stdout.write(f"skip #{candidate.id}: 已取消")
                    continue

                project_q = (
                    Q(project_id=candidate.project_id)
                    | Q(pipeline__project_id=candidate.project_id)
                    if candidate.project_id
                    else Q(project__isnull=True)
                )
                running = Deployment.objects.filter(
                    status=Deployment.STATUS_RUNNING
                ).exclude(pk=candidate.pk)
                conflict = running.filter(project_q).exists()
                if not conflict and candidate.pipeline and candidate.pipeline.work_dir:
                    cand_server_id = candidate.pipeline.server_id
                    cand_norm = normalize_work_dir(candidate.pipeline.work_dir)
                    conflict = any(
                        row.pipeline
                        and normalize_work_dir(row.pipeline.work_dir) == cand_norm
                        for row in running.filter(
                            pipeline__server_id=cand_server_id
                        ).select_related("pipeline").only(
                            "id", "pipeline__work_dir"
                        )
                    )
                if conflict:
                    continue

                queryset = Deployment.objects.filter(pk=candidate.pk)
                if connection.features.has_select_for_update:
                    queryset = queryset.select_for_update()
                    if getattr(connection.features, "has_select_for_update_skip_locked", False):
                        queryset = queryset.select_for_update(skip_locked=True)
                deployment = queryset.first()
                if deployment is None or deployment.status != Deployment.STATUS_QUEUED:
                    continue
                deployment.status = Deployment.STATUS_RUNNING
                deployment.started_at = timezone.now()
                deployment.save(update_fields=["status", "started_at"])
                return deployment
        return None
