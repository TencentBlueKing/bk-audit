from datetime import datetime, timezone
from types import SimpleNamespace
from unittest import mock

from bk_resource.exceptions import APIRequestError, IAMNoPermission
from django.test import SimpleTestCase, override_settings

from api.bk_log.default import BKLogBaseResource, GetApiPushTailLog, GetCollectorTailLog
from services.web.databus import tasks
from services.web.databus.collector.handlers import BkLogTailLogHandler
from services.web.databus.constants import SourcePlatformChoices


class TailSyncTests(SimpleTestCase):
    def setUp(self):
        self.previous = datetime(2025, 1, 1, tzinfo=timezone.utc)
        self.collector = SimpleNamespace(
            collector_config_id=12,
            source_platform=SourcePlatformChoices.BKLOG.value,
            tail_log_time=self.previous,
            save=mock.Mock(),
        )

    def test_background_resource_selection(self):
        for multi in (True, False):
            resources = SimpleNamespace(
                get_api_push_tail_log=mock.Mock(return_value=[]), get_collector_tail_log=mock.Mock(return_value=[])
            )
            with self.subTest(multi=multi), mock.patch(
                "services.web.databus.collector.handlers.use_multi_tenant_mode", return_value=multi
            ), mock.patch("services.web.databus.collector.handlers.api", SimpleNamespace(bk_log=resources)):
                BkLogTailLogHandler(self.collector).sync()
                selected = resources.get_api_push_tail_log if multi else resources.get_collector_tail_log
                other = resources.get_collector_tail_log if multi else resources.get_api_push_tail_log
                selected.assert_called_once_with(collector_config_id=12)
                other.assert_not_called()
                if multi:
                    self.assertEqual(self.collector.tail_log_time, self.previous)
                    self.collector.save.assert_not_called()
                else:
                    self.assertIsNone(self.collector.tail_log_time)
                    self.collector.save.assert_called_once_with(update_fields=["tail_log_time"])
                self.collector.tail_log_time = self.previous
                self.collector.save.reset_mock()

    def test_platform_resource_keeps_tail_contract(self):
        platform = GetApiPushTailLog()
        personal = GetCollectorTailLog()
        self.assertTrue(platform.platform_authorization)
        self.assertTrue(platform.use_admin_username)
        self.assertFalse(personal.platform_authorization)
        self.assertEqual(platform.action, personal.action)

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_failed_or_malformed_response_preserves_timestamp(self):
        for response, error in (
            (None, APIRequestError(result={"code": 500})),
            ([{"origin": {"datetime": "invalid"}}], None),
        ):
            with self.subTest(error=type(error).__name__), mock.patch(
                "services.web.databus.collector.handlers.api.bk_log.get_api_push_tail_log",
                return_value=response,
                side_effect=error,
            ):
                BkLogTailLogHandler(self.collector).sync()
                self.assertEqual(self.collector.tail_log_time, self.previous)
                self.collector.save.assert_not_called()

    def test_partition_error_is_an_empty_result_but_other_errors_propagate(self):
        resource = GetApiPushTailLog()
        with mock.patch.object(
            BKLogBaseResource, "perform_request", side_effect=APIRequestError(result={"code": 3631402})
        ):
            self.assertEqual(resource.perform_request({"collector_config_id": 12}), [])
        with mock.patch.object(BKLogBaseResource, "perform_request", side_effect=APIRequestError(result={"code": 500})):
            with self.assertRaises(APIRequestError):
                resource.perform_request({"collector_config_id": 12})

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True)
    def test_denied_collector_does_not_block_next_collector(self):
        other = SimpleNamespace(
            collector_config_id=13, source_platform=SourcePlatformChoices.BKLOG.value, save=mock.Mock()
        )
        with mock.patch.object(tasks.CollectorConfig.objects, "all", return_value=[self.collector, other]), mock.patch(
            "services.web.databus.collector.handlers.api.bk_log.get_api_push_tail_log",
            side_effect=[IAMNoPermission(), [{"origin": {"datetime": "2025-01-02 00:00:00"}}]],
        ):
            tasks.sync_tail_log_time.run()
        self.assertEqual(self.collector.tail_log_time, self.previous)
        self.collector.save.assert_not_called()
        self.assertIsNotNone(other.tail_log_time)
        other.save.assert_called_once_with(update_fields=["tail_log_time"])
