# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""
import time

from blueapps.contrib.celery_tools.periodic import periodic_task
from blueapps.core.celery import celery_app
from celery.schedules import crontab

from apps.notice.handlers import NoticeHandler
from apps.notice.models import NoticeLogV2
from apps.notice.send_service import (
    RetryableNoticeBatchError,
    process_notice_batch,
    recover_stuck_notice_batches,
    settle_due_convergence_buckets,
)
from core.lock import lock


@periodic_task(queue="notice", run_every=(crontab(minute="*")))
@lock(lock_name="celery:send_notice_from_db")
def send_notice_from_db():
    """
    真实发送通知到用户
    """

    # 初始化调度时间
    schedule_time = time.time()

    # 获取聚合键
    schedule_configs = (
        NoticeLogV2.objects.filter(event_type__isnull=True)
        .values("relate_type", "agg_key")
        .order_by("relate_type", "agg_key")
        .distinct()
    )

    # 逐个执行
    for schedule_config in schedule_configs:
        NoticeHandler(
            schedule_time=schedule_time,
            relate_type=schedule_config["relate_type"],
            agg_key=schedule_config["agg_key"],
            notice_logs=NoticeLogV2.objects.filter(
                relate_type=schedule_config["relate_type"],
                agg_key=schedule_config["agg_key"],
                event_type__isnull=True,
                schedule_at__isnull=True,
            ).order_by("create_at"),
        ).send()


@celery_app.task(bind=True, queue="notice", max_retries=3)
def send_notice_batch(self, log_ids=None, context=None, bucket_id=None, retry_attempt=0):
    """新链路通知批量发送：每条日志独立发送与重试，避免同批失败互相消耗重试额度。"""
    if isinstance(log_ids, (int, str)):
        log_ids = [log_ids]
    log_ids = list(log_ids or [])
    results = []
    retry_log_ids = []
    for log_id in log_ids:
        try:
            results.extend(
                process_notice_batch(
                    log_ids=[log_id],
                    context=context,
                    retry_attempt=retry_attempt,
                    max_retries=self.max_retries,
                    bucket_id=bucket_id,
                )
                or []
            )
        except RetryableNoticeBatchError:
            retry_log_ids.append(log_id)
    if retry_log_ids and retry_attempt < self.max_retries:
        countdown = min(60, 2**retry_attempt)
        retry_bucket_id = bucket_id if len(log_ids) == 1 else None
        for log_id in retry_log_ids:
            send_notice_batch.apply_async(
                kwargs={
                    "log_ids": [log_id],
                    "context": context,
                    "bucket_id": retry_bucket_id,
                    "retry_attempt": retry_attempt + 1,
                },
                countdown=countdown,
            )
    return results


@periodic_task(queue="notice", run_every=(crontab(minute="*")))
@lock(lock_name="celery:settle_notice_convergence_buckets")
def settle_notice_convergence_buckets():
    """结算到期收敛窗口并恢复 sending 超时桶。"""
    return settle_due_convergence_buckets()


@periodic_task(queue="notice", run_every=(crontab(minute="*")))
@lock(lock_name="celery:recover_stuck_notice_batches")
def recover_stuck_notice_batches_task():
    """补偿投递失败/丢失的普通通知行，避免 delay 发布失败导致通知永远不发。"""
    return recover_stuck_notice_batches()
