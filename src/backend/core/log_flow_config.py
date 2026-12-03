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

from django.core.exceptions import ImproperlyConfigured


def resolve_log_flow_budget(period_minutes: int, time_limit: int, lock_timeout: int) -> tuple[int, int]:
    """校验并返回日志流监控的任务上限与锁 TTL。

    三者必须满足 ``1 <= time_limit <= lock_timeout < period_minutes * 60``。
    锁 TTL 不短于采样周期时，上一轮未释放的锁会挡住下一轮 beat；
    任务上限大于锁 TTL 时，上一轮仍在执行而锁已过期，下一轮会并发读写续采游标。
    两种关系错误都必须在配置加载阶段失败，不能静默裁剪后继续运行。
    """
    period_seconds = max(int(period_minutes), 1) * 60
    time_limit = int(time_limit)
    lock_timeout = int(lock_timeout)

    if time_limit < 1:
        raise ImproperlyConfigured(f"BKAPP_LOG_FLOW_TIME_LIMIT must be >= 1, got {time_limit}")
    if lock_timeout < 1:
        raise ImproperlyConfigured(f"BKAPP_LOG_FLOW_LOCK_TIMEOUT must be >= 1, got {lock_timeout}")
    if lock_timeout >= period_seconds:
        raise ImproperlyConfigured(
            "BKAPP_LOG_FLOW_LOCK_TIMEOUT must be shorter than the sampling period: "
            f"lock_timeout={lock_timeout}, period={period_seconds}"
        )
    if time_limit > lock_timeout:
        raise ImproperlyConfigured(
            "BKAPP_LOG_FLOW_TIME_LIMIT must not exceed BKAPP_LOG_FLOW_LOCK_TIMEOUT: "
            f"time_limit={time_limit}, lock_timeout={lock_timeout}"
        )
    return time_limit, lock_timeout
