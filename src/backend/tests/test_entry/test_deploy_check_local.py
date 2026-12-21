"""独立自检 Job 只读核验，不触发部署初始化。"""

import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.utils.timezone import now
from requests import Response

from services.web.entry.deploy_checks.external import user_checks
from services.web.entry.deploy_checks.local import LocalChecks


@override_settings(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tenant_a",
    BKBASE_V4_TENANT="tenant_a",
    BKBASE_API_VERSION="v4",
    IAM_PERMISSION_BACKEND="v4",
    BKAPP_ENABLE_ITSM_V4=True,
    BKAUDIT_CALLBACK_URL_PREFIX="",
)
class LocalDeployCheckTests(TestCase):
    def test_user_checks_only_use_logged_in_active_user_in_this_tenant(self):
        users = get_user_model().objects
        users.create(username="sample", tenant_id="tenant_a", last_login=now())
        users.create(username="foreign", tenant_id="tenant_b", last_login=now())
        users.create(username="inactive", tenant_id="tenant_a", last_login=now(), is_active=False)
        probe = Mock()
        user_checks(probe)
        self.assertEqual(
            [(call.args[0], call.args[2]["id"]) for call in probe.call.call_args_list],
            [("user.departments", "sample"), ("user.leaders", "sample")],
        )

    @override_settings(
        CORS_ALLOWED_ORIGINS=["https://web.test"],
        CSRF_TRUSTED_ORIGINS=[],
        ITSM_V4_WORKFLOW_PORTAL_ID="portal",
        BKAUDIT_CALLBACK_URL_PREFIX="https://gateway.test/prod",
    )
    @patch("services.web.entry.deploy_checks.local.get_saas_url", return_value="https://web.test:443/audit")
    @patch("services.web.entry.deploy_checks.local.whitelist.RISK_WHITELIST_WORKFLOW_KEY", "risk")
    @patch(
        "services.web.entry.deploy_checks.local.whitelist.RISK_WHITELIST_CALLBACK_URL",
        "https://gateway.test/prod/risk_whitelist_callback/callback/",
    )
    def test_local_origins_and_whitelist(self, get_url):

        for prefix, expected in (("/api", "NA"), ("", "OBSERVE"), ("https://api.test/api", "MISMATCH")):
            probe = Mock()
            checks = LocalChecks(probe)
            with patch.dict("os.environ", AUDIT_AJAX_URL_PREFIX=prefix):
                checks.browser_origins()
            self.assertEqual(probe.emit.call_args.args[1], expected)
        self.assertEqual(probe.emit.call_args_list[0].args, ("local.browser.CORS_ALLOWED_ORIGINS", "OK"))
        checks.risk_whitelist()
        rows = dict(call.args for call in probe.emit.call_args_list)
        for item in ("portal", "workflow", "callback", "definition"):
            self.assertEqual(rows["local.whitelist." + item], "OK")
        self.assertEqual(rows["local.whitelist.release"], "OBSERVE")

    @patch.dict("os.environ", AUDIT_PROBE_RISK_WHITELIST="1")
    @patch("services.web.entry.deploy_checks.local.whitelist.RISK_WHITELIST_WORKFLOW_KEY", "")
    def test_missing_config_reports_all_sections_without_writes_or_http(self):
        with TemporaryDirectory() as folder, patch("requests.sessions.Session.send") as send:
            report = Path(folder) / "report.jsonl"
            with CaptureQueriesContext(connection) as queries, self.assertRaises(CommandError):
                call_command("deploy_check", "--scope", "local", "--output", str(report), stdout=StringIO())
            send.assert_not_called()
            self.assertTrue(queries)
            for query in queries:
                self.assertRegex(query["sql"], r"(?i)^\s*SELECT\b")
            records = [json.loads(line) for line in report.read_text().splitlines()]
            results = {row["case"]: row["status"] for row in records if "case" in row}
            self.assertIn("local.base.space", results)
            self.assertIn("local.asset.manual_event", results)
            self.assertIn("local.gateway.public_key", results)
            self.assertEqual(results["local.notification.saas_url"], "OBSERVE")
            self.assertEqual(results["local.approval.callback"], "MISSING")
            self.assertEqual(results["local.whitelist.workflow"], "MISSING")
            self.assertGreater(records[-1]["errors"], 0)

    @override_settings(
        APP_CODE="fixture_app",
        SECRET_KEY="fixture_secret",
        BKBASE_V4_NAMESPACE="fixture_project",
        BK_RESOURCE={"PLATFORM_AUTH_ENABLED": False},
    )
    @patch("services.web.entry.deploy_checks.external.SCENE_PERMISSION_WORKFLOW_KEY", "fixture_flow")
    @patch("services.web.entry.deploy_checks.external.whitelist.RISK_WHITELIST_WORKFLOW_KEY", "risk")
    @patch("services.web.entry.deploy_checks.external.get_itsm_v4_system_id", return_value="audit")
    @patch("api.bk_itsm_v4.default.get_itsm_v4_system_token", return_value="")
    @patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.invalid/{stage}")
    def test_external_job_reports_failures_and_continues_without_writes(self, token, system):
        def respond(request, **kwargs):
            response = Response()
            response.request = request
            response.status_code = 403
            body = {"message": "a verified user is required", "code": "1500139", "trace_id": "fixture_trace"}
            if "virtual-users/-/lookup/" in request.url:
                response.status_code = 200
                body = {"data": [{"bk_username": "fixture_admin", "login_name": "bk_admin"}]}
            if "/report_host/" in request.url:
                response.status_code = 200
                body = {"result": True, "code": 0, "data": {"0": []}}
            if "/system_workflow/list/" in request.url and "key__in=risk" in request.url:
                response.status_code = 200
                body = {"result": True, "code": 20000, "data": {"results": [{"key": "risk"}]}}
            if request.url.endswith("/dataset_list_raw/"):
                response.status_code = 200
                body = {"result": True, "code": "00", "data": {"list": []}}
            if "/workflows/" in request.url:
                response.status_code = 200
                body = {"result": True, "code": 20000, "data": {"items": []}}
            response._content = json.dumps(body).encode()
            return response

        with TemporaryDirectory() as folder, patch("requests.adapters.HTTPAdapter.send", side_effect=respond) as send:
            report = Path(folder) / "report.jsonl"
            with CaptureQueriesContext(connection) as queries, self.assertRaises(CommandError):
                call_command("deploy_check", "--scope", "external", "--output", str(report), stdout=StringIO())
            for query in queries:
                self.assertRegex(query["sql"], r"(?i)^\s*SELECT\b")
            for call in send.call_args_list:
                request = call.args[0]
                if request.method != "GET":
                    self.assertEqual(request.method, "POST")
                    self.assertTrue(
                        request.url.endswith("/prod/system/v4/databus/dataset/fixture_project/dataset_list_raw/")
                    )
                    self.assertEqual(json.loads(request.body)["permissions"], ["query"])
            self.assertNotIn("fixture_secret", report.read_text())
            rows = [json.loads(line) for line in report.read_text().splitlines()]
            results = {row["case"]: row for row in rows if "case" in row}
            admin = results["user_manage_tenant_admin"]
            self.assertEqual(admin["status"], "OK", admin)
            for case in ("user.list", "user.detail", "department.list", "department.detail"):
                self.assertNotIn(case, results)
            for case in ("user.departments", "user.leaders"):
                self.assertEqual(results[case]["reason"], "NO_TEST_SAMPLE")
            self.assertEqual(results["bkbase.namespaces"]["reason"], "USER_AUTH_REQUIRED")
            self.assertEqual(results["bkbase.namespaces"]["trace_id"], "fixture_trace")
            self.assertEqual(results["bklog.host"]["status"], "UNEXPECTED_DATA")
            self.assertEqual(results["itsm_scene_workflow"]["status"], "UNEXPECTED_DATA")
            for case in ("itsm_whitelist_workflow", "bkbase.dataset_list_raw"):
                self.assertEqual(results[case]["status"], "OK", results[case])
            self.assertEqual(results["bkbase.user_dataset_list_raw"]["status"], "BROWSER_REQUIRED")
            self.assertEqual(results["cmsi.sms"]["status"], "LOCAL_ONLY")
