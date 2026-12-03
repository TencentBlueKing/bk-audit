"""快速清理要清掉业务行，并按迁移结束时的主键恢复 post_migrate 种子。"""
import os
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase

from apps.meta.models import GlobalMetaConfig
from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
from apps.notice.models import NoticeGroup
from config.default import _resolve_redis_db
from services.web.risk.constants import SECURITY_PERSON_KEY
from services.web.version.models import VersionLog
from tests.base import FastTransactionTestCase, TestCase


class TestRuntimeSettingsTests(SimpleTestCase):
    def test_trace_export_and_password_hasher_are_lightweight(self):
        self.assertFalse(settings.ENABLE_OTEL_TRACE)
        self.assertFalse(getattr(settings, "ENABLE_OTEL_METRICS", False))
        self.assertFalse(getattr(settings, "BKAPP_OTEL_BK_DATA_TOKEN", ""))
        self.assertEqual(settings.PASSWORD_HASHERS, ["django.contrib.auth.hashers.MD5PasswordHasher"])

    def test_xdist_redis_db_requires_explicit_disjoint_allocation(self):
        with mock.patch.dict(os.environ, {"REDIS_DB": "4"}, clear=False):
            os.environ.pop("BKAPP_PYTEST_XDIST_REDIS_DBS", None)
            self.assertEqual(_resolve_redis_db(""), "4")
            with self.assertRaises(RuntimeError):
                _resolve_redis_db("gw0")
        with mock.patch.dict(os.environ, {"BKAPP_PYTEST_XDIST_REDIS_DBS": "8,9"}, clear=False):
            self.assertEqual(_resolve_redis_db("gw0"), "8")
            self.assertEqual(_resolve_redis_db("gw1"), "9")
            with self.assertRaises(RuntimeError):
                _resolve_redis_db("gw2")
        with mock.patch.dict(os.environ, {"BKAPP_PYTEST_XDIST_REDIS_DBS": "8,8"}, clear=False):
            with self.assertRaises(RuntimeError):
                _resolve_redis_db("gw0")


class PasswordHasherTests(TestCase):
    def test_create_user_uses_md5_hasher(self):
        user = get_user_model().objects.create_user(username="fast-flush-hasher", password="secret")
        self.assertTrue(user.password.startswith("md5$"))


class FastFlushSeedTests(FastTransactionTestCase):
    def test_fast_flush_removes_business_rows_and_restores_original_seed_keys(self):
        permission = Permission.objects.order_by("pk").first()
        version = VersionLog.objects.order_by("pk").first()
        notice = NoticeGroup._objects.get(group_id=ADMIN_NOTICE_GROUP_ID)
        self.assertIsNotNone(permission)
        self.assertIsNotNone(version)
        permission_id, permission_codename = permission.pk, permission.codename
        version_id, version_content = version.pk, version.content
        notice_name = notice.group_name

        permission.codename = "fast_flush_sentinel"
        permission.save(update_fields=["codename"])
        version.content = "fast-flush-sentinel"
        version.save(update_fields=["content"])
        NoticeGroup._objects.filter(group_id=ADMIN_NOTICE_GROUP_ID).update(group_name="fast-flush-sentinel")
        NoticeGroup.objects.create(group_name="fast-flush-extra-notice", group_member=["admin"], notice_config=[])
        GlobalMetaConfig.objects.filter(config_key=SECURITY_PERSON_KEY).delete()
        Group.objects.create(name="fast-flush-not-a-seed")

        self._fixture_teardown()

        restored_permission = Permission.objects.get(pk=permission_id)
        restored_version = VersionLog.objects.get(pk=version_id)
        restored_notice = NoticeGroup._objects.get(group_id=ADMIN_NOTICE_GROUP_ID)
        self.assertEqual(restored_permission.codename, permission_codename)
        self.assertEqual(restored_version.content, version_content)
        self.assertEqual(restored_notice.group_name, notice_name)
        self.assertTrue(GlobalMetaConfig.objects.filter(config_key=SECURITY_PERSON_KEY).exists())
        self.assertFalse(Permission.objects.filter(codename="fast_flush_sentinel").exists())
        self.assertFalse(NoticeGroup._objects.filter(group_name="fast-flush-extra-notice").exists())
        self.assertFalse(Group.objects.filter(name="fast-flush-not-a-seed").exists())
