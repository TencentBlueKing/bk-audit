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

import os

from bk_resource import api as _api
from bk_resource import resource as _resource
from django.conf import settings
from django.core.management import call_command
from django.db import connections
from django.test import TestCase as _TestCase
from django.test import TransactionTestCase

# 每个进程只抓一次。flush 会清空这些表，但 create_permissions / init_version_log
# 不需要按用例重跑，按迁移结束后的行集插回去即可。
_SEED_SNAPSHOTS = {}


class TestCase(_TestCase):
    """
    Base Test Case for Bk Audit
    """

    app_code = settings.APP_CODE
    app_secret = settings.SECRET_KEY
    namespace = settings.DEFAULT_NAMESPACE
    bk_biz_id = settings.DEFAULT_BK_BIZ_ID
    system_id = settings.BK_IAM_SYSTEM_ID
    resource = _resource
    api = _api


def _seed_models():
    """迁移与 post_migrate 会写入的种子表。顺序满足外键依赖。"""
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType
    from django.contrib.sites.models import Site

    from apps.meta.models import GlobalMetaConfig, ResourceTypeTreeLock
    from apps.notice.models import NoticeGroup
    from services.web.analyze.models import Control, ControlVersion
    from services.web.risk.models import AnalyseReportScenario
    from services.web.scene.models import Scene
    from services.web.version.models import VersionLog
    from services.web.vision.models import SceneReportGroup

    return (
        ContentType,
        Site,
        Permission,
        NoticeGroup,
        VersionLog,
        GlobalMetaConfig,
        ResourceTypeTreeLock,
        Control,
        ControlVersion,
        AnalyseReportScenario,
        Scene,
        SceneReportGroup,
    )


def _plain_manager(model):
    """绕过软删除和自动填操作人的管理器，按库里的原行读写。"""
    plain = getattr(model, "_objects", None)
    if plain is not None:
        return plain
    return model._base_manager


def _version_logs_expected():
    version_dir = os.path.join(settings.BASE_DIR, settings.VERSION_MD_DIR)
    if not os.path.isdir(version_dir):
        return False
    return any(name.endswith(".md") for name in os.listdir(version_dir))


def _post_migrate_seeds_present(using):
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType
    from django.contrib.sites.models import Site

    from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
    from apps.notice.models import NoticeGroup
    from services.web.version.models import VersionLog

    if not ContentType.objects.using(using).exists():
        return False
    if not Permission.objects.using(using).exists():
        return False
    if not Site.objects.using(using).filter(pk=settings.SITE_ID).exists():
        return False
    if not _plain_manager(NoticeGroup).using(using).filter(group_id=ADMIN_NOTICE_GROUP_ID).exists():
        return False
    if _version_logs_expected() and not VersionLog.objects.using(using).exists():
        return False
    return True


def _seed_queryset(model, using):
    from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
    from apps.notice.models import NoticeGroup

    queryset = _plain_manager(model).using(using)
    if model is NoticeGroup:
        # post_migrate 只初始化管理员通知组；避免误把前置用例遗留的普通通知组纳入种子快照。
        return queryset.filter(group_id=ADMIN_NOTICE_GROUP_ID)
    return queryset


def capture_post_migrate_seeds(using="default"):
    """记录迁移完成后的种子行。同一进程、同一库只抓一次。"""
    if using in _SEED_SNAPSHOTS:
        return
    if not _post_migrate_seeds_present(using):
        from django.core.management.sql import emit_post_migrate_signal

        # 复用测试库时，上次若在 flush 之后中断，种子行会丢。这里只补一次。
        emit_post_migrate_signal(0, False, using)
    _SEED_SNAPSHOTS[using] = {
        model._meta.label: list(_seed_queryset(model, using).values()) for model in _seed_models()
    }


def _set_mysql_foreign_key_checks(using, enabled):
    connection = connections[using]
    if connection.vendor != "mysql":
        return
    with connection.cursor() as cursor:
        cursor.execute("SET FOREIGN_KEY_CHECKS=1" if enabled else "SET FOREIGN_KEY_CHECKS=0")


def restore_post_migrate_seeds(using="default"):
    """把种子行插回已清空的表，不触发 post_migrate。"""
    snapshot = _SEED_SNAPSHOTS.get(using)
    if not snapshot:
        return
    from django.contrib.contenttypes.models import ContentType

    _set_mysql_foreign_key_checks(using, False)
    try:
        for model in _seed_models():
            rows = snapshot.get(model._meta.label) or []
            if not rows:
                continue
            _plain_manager(model).using(using).bulk_create([model(**row) for row in rows], batch_size=500)
    finally:
        _set_mysql_foreign_key_checks(using, True)
    ContentType.objects.clear_cache()


class FastTransactionTestCase(TransactionTestCase):
    """跳过 flush 之后的 post_migrate，并恢复迁移时写入的种子行。

    常规 TransactionTestCase 每次 teardown 都会 flush，然后跑
    create_permissions 和 init_version_log。权限表重建远慢于清表本身。
    测试库在 migrate 时已经跑过这些接收器。这里仍清空业务表，再把当时的
    权限、ContentType、站点、管理员通知组和版本日志插回去。

    依赖真实提交、行锁或“不能包在外层事务里”的用例继续用本类，不要降成 TestCase。
    设置 fast_flush = False 时退回 Django 原清理，给确实要重放 post_migrate 的用例。
    available_apps 仍走原逻辑：只清指定应用，且 Django 已经不会发 post_migrate。
    """

    fast_flush = True

    def _fixture_setup(self):
        if self.fast_flush and self.available_apps is None and not self.serialized_rollback:
            for db_name in self._databases_names(include_mirrors=False):
                capture_post_migrate_seeds(db_name)
        super()._fixture_setup()

    def _fixture_teardown(self):
        if self.available_apps is not None or self.serialized_rollback or not self.fast_flush:
            super()._fixture_teardown()
            return
        for db_name in self._databases_names(include_mirrors=False):
            call_command(
                "flush",
                verbosity=0,
                interactive=False,
                database=db_name,
                reset_sequences=self.reset_sequences,
                allow_cascade=False,
                inhibit_post_migrate=True,
            )
            restore_post_migrate_seeds(db_name)
