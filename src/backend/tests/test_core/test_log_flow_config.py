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

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from core.log_flow_config import resolve_log_flow_budget


class ResolveLogFlowBudgetTests(SimpleTestCase):
    def test_default_budget_is_valid(self):
        self.assertEqual(
            (settings.LOG_FLOW_PERIOD_MINUTES, settings.LOG_FLOW_TIME_LIMIT, settings.LOG_FLOW_LOCK_TIMEOUT),
            (60, 2700, 2700),
        )
        self.assertEqual(
            resolve_log_flow_budget(
                settings.LOG_FLOW_PERIOD_MINUTES, settings.LOG_FLOW_TIME_LIMIT, settings.LOG_FLOW_LOCK_TIMEOUT
            ),
            (settings.LOG_FLOW_TIME_LIMIT, settings.LOG_FLOW_LOCK_TIMEOUT),
        )

    def test_time_limit_equal_to_lock_ttl_is_allowed(self):
        self.assertEqual(resolve_log_flow_budget(1, 59, 59), (59, 59))

    def test_minimum_period_is_normalized(self):
        self.assertEqual(resolve_log_flow_budget(0, 45, 59), (45, 59))

    def test_review_case_time_limit_exceeds_lock_ttl_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_log_flow_budget(10, 700, 599)
        self.assertIn("must not exceed BKAPP_LOG_FLOW_LOCK_TIMEOUT", str(ctx.exception))

    def test_lock_ttl_equal_to_period_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_log_flow_budget(10, 450, 600)
        self.assertIn("must be shorter than the sampling period", str(ctx.exception))

    def test_lock_ttl_over_period_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured):
            resolve_log_flow_budget(10, 450, 700)

    def test_zero_time_limit_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_log_flow_budget(10, 0, 450)
        self.assertIn("BKAPP_LOG_FLOW_TIME_LIMIT must be >= 1", str(ctx.exception))

    def test_zero_lock_ttl_is_rejected(self):
        with self.assertRaises(ImproperlyConfigured) as ctx:
            resolve_log_flow_budget(10, 450, 0)
        self.assertIn("BKAPP_LOG_FLOW_LOCK_TIMEOUT must be >= 1", str(ctx.exception))
