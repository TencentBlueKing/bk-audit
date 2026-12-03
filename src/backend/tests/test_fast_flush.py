"""快速清理要清掉业务行，并按迁移结束时的主键恢复 post_migrate 种子。"""
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.test import SimpleTestCase

from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
from apps.notice.models import NoticeGroup
from services.web.version.models import VersionLog
from tests.base import FastTransactionTestCase, TestCase


class TestRuntimeSettingsTests(SimpleTestCase):
    def test_trace_export_and_password_hasher_are_lightweight(self):
        self.assertFalse(settings.ENABLE_OTEL_TRACE)
        self.assertFalse(getattr(settings, "ENABLE_OTEL_METRICS", False))
        self.assertFalse(getattr(settings, "BKAPP_OTEL_BK_DATA_TOKEN", ""))
        self.assertEqual(settings.PASSWORD_HASHERS, ["django.contrib.auth.hashers.MD5PasswordHasher"])


class PasswordHasherTests(TestCase):
    def test_create_user_uses_md5_hasher(self):
        user = get_user_model().objects.create_user(username="fast-flush-hasher", password="secret")
        self.assertTrue(user.password.startswith("md5$"))


class FastFlushSeedTests(FastTransactionTestCase):
    def test_01_business_rows_commit_and_seed_rows_can_change(self):
        permission = Permission.objects.order_by("pk").first()
        version = VersionLog.objects.order_by("pk").first()
        notice = NoticeGroup._objects.get(group_id=ADMIN_NOTICE_GROUP_ID)
        self.assertIsNotNone(permission)
        self.assertIsNotNone(version)
        self.__class__.permission_id = permission.pk
        self.__class__.permission_codename = permission.codename
        self.__class__.version_id = version.pk
        self.__class__.version_content = version.content
        self.__class__.notice_name = notice.group_name
        permission.codename = "fast_flush_sentinel"
        permission.save(update_fields=["codename"])
        version.content = "fast-flush-sentinel"
        version.save(update_fields=["content"])
        NoticeGroup._objects.filter(group_id=ADMIN_NOTICE_GROUP_ID).update(group_name="fast-flush-sentinel")
        Group.objects.create(name="fast-flush-not-a-seed")

    def test_02_flush_removes_business_rows_and_restores_original_seed_keys(self):
        permission = Permission.objects.get(pk=self.permission_id)
        version = VersionLog.objects.get(pk=self.version_id)
        notice = NoticeGroup._objects.get(group_id=ADMIN_NOTICE_GROUP_ID)
        self.assertEqual(permission.codename, self.permission_codename)
        self.assertEqual(version.content, self.version_content)
        self.assertEqual(notice.group_name, self.notice_name)
        self.assertFalse(Permission.objects.filter(codename="fast_flush_sentinel").exists())
        self.assertFalse(Group.objects.filter(name="fast-flush-not-a-seed").exists())
