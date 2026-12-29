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

from unittest.mock import patch

from django.core.management.base import BaseCommand
from iam.contrib.iam_migration.migrator import IAMMigrator

from apps.permission.handlers.backends import is_iam_v4_backend


class Command(BaseCommand):
    @patch("sys.argv", ["migrate"])
    def handle(self, **options):
        if is_iam_v4_backend():
            self.stdout.write("Skipping IAM V3 migration. Use iam_v4_migrate for the V4 model.")
            return
        migrator = IAMMigrator("initial.json")
        migrator.migrate()
        print("[IAM_MIGRATE] finished")
