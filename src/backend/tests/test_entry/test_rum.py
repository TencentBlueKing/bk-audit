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

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from blueapps.utils.local import request_local
from django.test import SimpleTestCase, override_settings
from django.urls import resolve
from rest_framework.test import APIRequestFactory, force_authenticate

from services.web.entry.constants import RUM_CONFIG_KEY
from services.web.entry.handler.entry import EntryHandler
from services.web.entry.init.base import SystemInitHandler

READY_SETTINGS = dict(
    BKAPP_RUM_ENABLED=True,
    BKAPP_RUM_APPLICATION_NAME="bk-audit",
    BKAPP_RUM_ENVIRONMENT="bkop",
    BKAPP_RUM_ENDPOINT="https://rum-collector.example.com/v1/rum/",
    BKAPP_RUM_SAMPLE_RATE="0.2",
    BKAPP_RUM_TOKEN="browser-token",
)

STORED_READY = {
    "enabled": True,
    "application": {"name": "bk-audit", "environment": "bkop", "version": "V1.0.0"},
    "transport": {"endpoint": "https://rum-collector.example.com", "token": "from-db"},
    "session": {"sampleRate": 0},
}


class RumInitTests(SimpleTestCase):
    def test_invalid_enabled_env_starts_with_rum_disabled(self):
        result = subprocess.run(
            [
                sys.executable,
                "-c",
                "from django.conf import settings; assert settings.BKAPP_RUM_ENABLED is False",
            ],
            cwd=Path(__file__).resolve().parents[2],
            env={**os.environ, "DJANGO_SETTINGS_MODULE": "settings", "BKAPP_RUM_ENABLED": "treu"},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _init(self):
        with mock.patch("builtins.print") as mock_print:
            SystemInitHandler().init_rum_config()
        printed = " ".join(str(call) for call in mock_print.call_args_list)
        return printed

    @mock.patch("services.web.entry.handler.entry.EntryHandler.get_version", return_value="V1.19.18")
    @mock.patch("services.web.entry.init.base.GlobalMetaConfig.set")
    @override_settings(**READY_SETTINGS)
    def test_sync_strips_rum_path_and_keeps_token_out_of_storage(self, mock_set, _version):
        printed = self._init()

        mock_set.assert_called_once_with(
            RUM_CONFIG_KEY,
            {
                "enabled": True,
                "application": {"name": "bk-audit", "environment": "bkop", "version": "V1.19.18"},
                "transport": {"endpoint": "https://rum-collector.example.com"},
                "session": {"sampleRate": 0.2},
            },
        )
        self.assertNotIn("browser-token", json.dumps(mock_set.call_args))
        self.assertNotIn("browser-token", printed)
        self.assertIn("token_configured=True", printed)

    @mock.patch("services.web.entry.handler.entry.EntryHandler.get_version", return_value="V1.19.18")
    @mock.patch("services.web.entry.init.base.GlobalMetaConfig.get", return_value=True)
    @mock.patch("services.web.entry.init.base.GlobalMetaConfig.set")
    @override_settings(**{**READY_SETTINGS, "BKAPP_RUM_ENABLED": False, "BKAPP_RUM_SAMPLE_RATE": "0"})
    def test_rerun_can_disable_without_finished_flag(self, mock_set, mock_get, _version):
        SystemInitHandler().init_rum_config()

        stored = mock_set.call_args.args[1]
        self.assertFalse(stored["enabled"])
        self.assertEqual(stored["session"]["sampleRate"], 0)
        self.assertNotIn("token", stored["transport"])
        mock_get.assert_not_called()

    @mock.patch("services.web.entry.handler.entry.EntryHandler.get_version", return_value="")
    @mock.patch("services.web.entry.init.base.GlobalMetaConfig.set")
    @override_settings(
        **{
            **READY_SETTINGS,
            "BKAPP_RUM_ENDPOINT": "https://collector.example.com/extra",
            "BKAPP_RUM_SAMPLE_RATE": "2",
        }
    )
    def test_invalid_config_disables_without_raising(self, mock_set, _version):
        SystemInitHandler().init_rum_config()

        stored = mock_set.call_args.args[1]
        self.assertFalse(stored["enabled"])
        self.assertEqual(stored["transport"]["endpoint"], "")
        self.assertNotIn("session", stored)

    @mock.patch("services.web.entry.rum.build_rum_meta_config", side_effect=RuntimeError("browser-token"))
    @mock.patch("services.web.entry.init.base.GlobalMetaConfig.set")
    def test_build_failure_stores_disabled_config(self, mock_set, _build):
        with mock.patch("builtins.print") as mock_print:
            SystemInitHandler().init_rum_config()

        mock_set.assert_called_once_with(RUM_CONFIG_KEY, {"enabled": False})
        printed = " ".join(str(call) for call in mock_print.call_args_list)
        self.assertNotIn("browser-token", printed)
        self.assertIn("BuildFailed", printed)


@mock.patch("services.web.entry.handler.entry.get_entry_feature_toggle", new=dict)
class RumEntryTests(SimpleTestCase):
    @staticmethod
    def _request():
        return SimpleNamespace(user=SimpleNamespace(username="admin"))

    def _entry(self, configs):
        def _get(config_key, *args, **kwargs):
            return configs.get(config_key, kwargs.get("default"))

        permission_patch = mock.patch(
            "services.web.entry.handler.entry.resource.permission.check_permission",
            return_value={},
        )
        config_patch = mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get", side_effect=_get)
        with permission_patch, config_patch:
            return EntryHandler.entry(self._request())

    @mock.patch("services.web.entry.handler.entry.EntryHandler.get_version", return_value="V9.9.9")
    @override_settings(BKAPP_RUM_TOKEN="browser-token")
    def test_homepage_returns_token_only_when_config_is_complete(self, _version):
        data = self._entry({RUM_CONFIG_KEY: STORED_READY})

        self.assertEqual(data["username"], "admin")
        self.assertEqual(
            data["rum"],
            {
                "enabled": True,
                "application": {"name": "bk-audit", "environment": "bkop", "version": "V9.9.9"},
                "transport": {"endpoint": "https://rum-collector.example.com", "token": "browser-token"},
                "session": {"sampleRate": 0},
            },
        )
        self.assertNotIn("from-db", json.dumps(data["rum"]))

    @override_settings(BKAPP_RUM_TOKEN="")
    def test_homepage_stays_disabled_without_token(self):
        data = self._entry({RUM_CONFIG_KEY: STORED_READY})

        self.assertEqual(data["rum"], {"enabled": False})
        self.assertNotIn("from-db", json.dumps(data))

    @override_settings(BKAPP_RUM_TOKEN="browser-token")
    def test_homepage_stays_available_with_malformed_stored_collector_url(self):
        config = {**STORED_READY, "transport": {"endpoint": "https://[invalid"}}

        data = self._entry({RUM_CONFIG_KEY: config})

        self.assertEqual(data["rum"], {"enabled": False})
        self.assertEqual(data["username"], "admin")

    @override_settings(BKAPP_RUM_TOKEN="browser-token")
    def test_homepage_response_contains_token_but_request_log_redacts_it(self):
        request = APIRequestFactory().get("/")
        force_authenticate(request, user=self._request().user)
        view = resolve("/").func

        def get_config(key, *args, **kwargs):
            if key == RUM_CONFIG_KEY:
                return STORED_READY
            return kwargs.get("default")

        with (
            mock.patch.object(view.cls, "get_permissions", return_value=[]),
            mock.patch.object(request_local, "request", request, create=True),
            mock.patch("services.web.entry.handler.entry.resource.permission.check_permission", return_value={}),
            mock.patch("services.web.entry.handler.entry.GlobalMetaConfig.get", side_effect=get_config),
            mock.patch("bk_resource.viewsets.bk_resource_settings.REQUEST_LOG_HANDLER") as framework_log,
            self.assertLogs("app", level="INFO") as captured,
        ):
            response = view(request)
            response.render()

        self.assertEqual(response.status_code, 200, captured.output)
        self.assertEqual(json.loads(response.content)["data"]["rum"]["transport"]["token"], "browser-token")
        logged = "\n".join(captured.output)
        self.assertIn('"token": "***"', logged)
        self.assertNotIn("browser-token", logged)
        framework_log.assert_not_called()

    def test_homepage_stays_disabled_when_uninitialized(self):
        data = self._entry({})

        self.assertEqual(data["rum"], {"enabled": False})
        self.assertIn("username", data)
