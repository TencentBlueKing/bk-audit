"""验证本地测试入口在个人设置之后生效，并保留独立测试资源。"""

import os
from unittest import mock

from blueapps.core.celery import celery_app
from django.db import connection
from django.test import SimpleTestCase

from config import dev


class TestRuntimeSettings(SimpleTestCase):
    def test_runner_defaults(self):
        self.assertFalse(celery_app.conf.task_always_eager)
        self.assertFalse(celery_app.conf.task_eager_propagates)
        self.assertEqual(celery_app.conf.broker_read_url, "memory://")
        self.assertEqual(celery_app.conf.broker_write_url, "memory://")
        self.assertEqual(connection.settings_dict["OPTIONS"]["isolation_level"], "read committed")

    def test_personal_overrides_and_worker_isolation(self):
        database = {
            "ENGINE": "django.db.backends.mysql",
            "HOST": "localhost",
            "OPTIONS": {"isolation_level": "repeatable read", "connect_timeout": 10},
            "TEST": {"NAME": "test_local"},
        }
        with (
            mock.patch.dict(
                os.environ,
                PYTEST_XDIST_WORKER="gw1",
                CELERY_BROKER_URL="redis://localhost",
                CELERY_BROKER_READ_URL="redis://localhost",
                CELERY_BROKER_WRITE_URL="redis://localhost",
            ),
            mock.patch.multiple(
                dev,
                DATABASES={"default": database},
                CELERY_TEST_QUEUE_PREFIX="isolated",
                CELERY_ALWAYS_EAGER=True,
                CELERY_EAGER_PROPAGATES_EXCEPTIONS=True,
                BROKER_URL="redis://localhost",
                BROKER_READ_URL="redis://localhost",
                BROKER_WRITE_URL="redis://localhost",
            ),
            mock.patch.object(dev, "_disable_test_trace_export"),
        ):
            dev._apply_test_runtime_settings()
            self.assertFalse(dev.CELERY_ALWAYS_EAGER)
            self.assertFalse(dev.CELERY_EAGER_PROPAGATES_EXCEPTIONS)
            self.assertEqual(dev.BROKER_URL, "memory://")
            self.assertIsNone(dev.BROKER_READ_URL)
            self.assertIsNone(dev.BROKER_WRITE_URL)
            self.assertNotIn("CELERY_BROKER_URL", os.environ)
            self.assertNotIn("CELERY_BROKER_READ_URL", os.environ)
            self.assertNotIn("CELERY_BROKER_WRITE_URL", os.environ)
            self.assertEqual(dev.CELERY_TEST_QUEUE_PREFIX, "isolated_gw1")
            self.assertEqual(dev.DATABASES["default"]["HOST"], "localhost")
            self.assertEqual(dev.DATABASES["default"]["TEST"], {"NAME": "test_local"})
            self.assertEqual(
                dev.DATABASES["default"]["OPTIONS"], {"isolation_level": "read committed", "connect_timeout": 10}
            )
