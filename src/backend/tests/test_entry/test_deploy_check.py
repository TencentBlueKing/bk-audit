import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, override_settings
from requests import Response

import services.web.entry.deploy_checks.diagnostics as probe
from api.bk_base_v4 import default as bk
from api.user_manage.default import ListUserLeaders
from services.web.entry.deploy_checks.diagnostics import (
    gateway_reason,
    inspect_result,
    safe_url,
    valid_route,
)
from services.web.entry.deploy_checks.external import (
    dependencies,
    iam_authorization_checks,
)
from services.web.entry.deploy_checks.local import LocalChecks
from services.web.entry.deploy_checks.probe import Probe


@override_settings(BK_TENANT_ID="tenant_a")
class ReadonlyTests(SimpleTestCase):
    @override_settings(APP_CODE="audit-app")
    @patch.dict("apps.meta.utils.saas.service_addresses", {"audit-app": {None: "https://fallback.test"}})
    def test_notification_url_is_for_manual_review_only(self):
        for value, expected in (
            ("https://audit.test/app/", "https://audit.test/app/risk-manage/detail/<risk_id>"),
            ("", "https://fallback.test/risk-manage/detail/<risk_id>"),
            ("https://secret@audit.test", "已隐藏"),
            ("https://audit.test/?token=secret", "已隐藏"),
            ("https://[secret", "已隐藏"),
        ):
            with self.subTest(value=value), patch.dict("os.environ", {"BKAPP_AUDIT_APP_SAAS_URL": value}):
                stdout, report = StringIO(), StringIO()
                LocalChecks(Probe(stdout, report)).notification_url()
                self.assertIn("[人工确认] local.notification.saas_url", stdout.getvalue())
                self.assertIn(expected, stdout.getvalue())
                row = json.loads(report.getvalue())
                self.assertEqual(row["status"], "OBSERVE")
                self.assertIn(expected, row["detail"])
                self.assertNotIn("secret", report.getvalue() + stdout.getvalue())

    @override_settings(BKPAAS_MULTI_TENANT_MODE=True, IAM_PERMISSION_BACKEND="v4", BUILTIN_ASSET_SYSTEM_ID="asset-v4")
    def test_iam_local_contract_only_checks_origin_data_udf_and_builtin_actions(self):
        probe = Mock()
        with (
            patch.dict("os.environ", {"BKAPP_BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC": "custom"}, clear=True),
            patch("services.web.entry.deploy_checks.local.Action.objects.filter") as actions,
        ):
            actions.return_value.exclude.return_value.exclude.return_value.exists.return_value = False
            LocalChecks(probe).deployment_contract()
        rows = {call.args[0]: call.args[1] for call in probe.emit.call_args_list}
        self.assertEqual(rows["local.config.BKAPP_BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC"], "OK")
        self.assertNotIn("local.config.BKAPP_BKBASE_UDF_JSON_EXTRACT_FUNC", rows)
        self.assertEqual(rows["local.iam.actions"], "MISSING")
        actions.assert_called_once_with(system_id="asset-v4")

    @override_settings(
        APP_CODE="audit_app", SECRET_KEY="fixture", BK_IAM_SYSTEM_ID="audit", BKPAAS_MULTI_TENANT_MODE=True
    )
    @patch("api.bk_iam_v4.default.BK_IAM_V4_API_URL", "https://gateway.test/iam/prod")
    def test_iam_readonly_sdk_probes(self):
        def respond(request, **kwargs):
            response = Response()
            response.status_code = 200
            response.request = request
            if request.url.endswith("authorized-resources/"):
                data = []
            elif request.url.endswith("auth/"):
                data = {"allowed": False}
            else:
                data = [{"resource_id": "12", "allowed": False}]
            response._content = json.dumps({"data": data}).encode()
            return response

        users = Mock()
        users.objects.filter.return_value.order_by.return_value.values_list.return_value.first.return_value = "sample"
        scenes = Mock()
        scenes.objects.filter.return_value.values_list.return_value.first.return_value = 12
        report = StringIO()
        with (
            patch("services.web.entry.deploy_checks.external.get_user_model", return_value=users),
            patch("services.web.entry.deploy_checks.external.Scene", scenes),
            patch("requests.adapters.HTTPAdapter.send", side_effect=respond) as send,
        ):
            iam_authorization_checks(Probe(StringIO(), report))
        rows = list(map(json.loads, report.getvalue().splitlines()))
        self.assertEqual(len(send.call_args_list), 4)
        self.assertTrue(all(row["status"] == "OK" for row in rows), rows)

    @override_settings(
        APP_CODE="audit_app", SECRET_KEY="fixture", BK_IAM_SYSTEM_ID="audit", BKPAAS_MULTI_TENANT_MODE=True
    )
    @patch("api.bk_iam_v4.default.BK_IAM_V4_API_URL", "https://gateway.test/iam/prod")
    def test_iam_gateway_denial_is_not_empty_authorization(self):
        def forbidden(request, **kwargs):
            response = Response()
            response.status_code = 403
            response.request = request
            response._content = b'{"code":1640301,"message":"App has no permission","request_id":"req-1"}'
            return response

        report = StringIO()
        with (
            patch("services.web.entry.deploy_checks.external.active_username", return_value="sample"),
            patch("services.web.entry.deploy_checks.external.Scene") as scenes,
            patch("requests.adapters.HTTPAdapter.send", side_effect=forbidden) as send,
        ):
            scenes.objects.filter.return_value.values_list.return_value.first.return_value = None
            iam_authorization_checks(Probe(StringIO(), report))
        rows = list(map(json.loads, report.getvalue().splitlines()))
        self.assertEqual(send.call_count, 2)
        self.assertEqual([r["status"] for r in rows], ["FAILED"] * 2 + ["SKIPPED"] * 2)
        for row in rows[:2]:
            self.assertEqual(row["code"], "1640301")
            self.assertEqual(row["request_id"], "req-1")

    def test_iam_readonly_routes_and_results(self):
        prefix = "/iam/prod/api/v1/open/rbac/authorization/systems/audit/"
        for suffix in ("auth/", "auth-by-resources/", "relation/authorized-resources/"):
            self.assertTrue(valid_route("POST", prefix + suffix, "iam_readonly"))
        for suffix in ("relation/authorize/", "auth/extra/", "roles/"):
            self.assertFalse(valid_route("POST", prefix + suffix, "iam_readonly"))
        self.assertTrue(inspect_result(("iam_readonly", "authorized"), [])[0])
        self.assertTrue(inspect_result(("iam_readonly", "auth"), {"allowed": False})[0])
        self.assertFalse(inspect_result(("iam_readonly", "auth"), {"allowed": "false"})[0])
        for field in ("action_id", "resource_id"):
            check = ("iam_readonly", (field, ["sample"]))
            self.assertTrue(inspect_result(check, [{field: "sample", "allowed": False}])[0])
            self.assertFalse(inspect_result(check, [])[0])
            self.assertFalse(inspect_result(check, [{field: "other", "allowed": True}])[0])

    def test_error_detail_keeps_reason_not_auth_or_payload(self):
        body = {
            "message": "无权限访问该资源.",
            "data": "private",
            "messages": {
                "details": [
                    {"key": "error_detail", "value": "msg=namespace gateway requests require a verified user"},
                    {"key": "other", "value": "private"},
                ]
            },
        }
        self.assertEqual(
            probe.error_fields(body),
            {"message": "无权限访问该资源.", "error_detail": "msg=namespace gateway requests require a verified user"},
        )
        for msg in [
            'Invalid token: private',
            'bk_app_secret="private"',
            'Authorization: Bearer private',
            'Cookie: session=private',
            '{"password":"private"}',
            'key=private',
        ]:
            self.assertNotIn("private", str(probe.error_fields({"error": {"message": msg}})))

    def test_template_auto_select(self):
        self.assertEqual(probe.template_sample([{"id": None}, {"id": 42}]), "42")
        self.assertIsNone(probe.template_sample([]))

    def test_tail_only_counts_string_rows(self):
        self.assertEqual(inspect_result("tail", ["private"]), (True, {"count": 1}))
        self.assertEqual(inspect_result("tail", []), (True, {"count": 0}))
        self.assertFalse(inspect_result("tail", [{"private": 1}])[0])

    def test_raw_dataset_query_only_allows_application_read_path(self):
        path = "/api/bk-base/prod/system/v4/databus/dataset/audit/dataset_list_raw/"
        self.assertTrue(valid_route("POST", path, "system"))
        self.assertFalse(valid_route("POST", path.replace("/system/", "/"), "system"))
        self.assertFalse(valid_route("POST", path.replace("dataset_list_raw", "dataset_list"), "system"))
        self.assertFalse(inspect_result("dataset_list_raw", {"results": []})[0])

    def test_whitelist_must_match_requested_key(self):
        check = ("whitelist_workflow", "risk")
        self.assertFalse(inspect_result(check, {"results": [{"key": "scene"}]})[0])
        self.assertFalse(inspect_result(check, {"results": []})[0])

    def test_hosts(self):
        for value in ({}, {"0": []}, {"0": [" "]}, {"0": "bad"}):
            self.assertFalse(inspect_result("hosts", value)[0])
        self.assertTrue(inspect_result("hosts", {"0": ["example.test"]})[0])

    def test_token(self):
        ok, info = inspect_result("token", {"bk_data_token": "private"})
        self.assertTrue(ok)
        self.assertNotIn("private", str(info))
        self.assertFalse(inspect_result("token", {})[0])

    def test_resource(self):
        ref = dict(kind="Flow", tenant="tenant_a", namespace="bk_audit", name="test")
        obj = dict(kind="Flow", metadata=dict(ref), status={"phase": "Ok"})
        self.assertTrue(inspect_result(ref, obj)[0])
        obj["metadata"]["tenant"] = "other"
        self.assertFalse(inspect_result(ref, obj)[0])
        obj["metadata"]["tenant"] = "tenant_a"
        obj["status"]["phase"] = "Failed"
        self.assertFalse(inspect_result(ref, obj)[0])

    def test_routes(self):
        self.assertFalse(valid_route("GET", "/api/bk-base/prod/system/v4/databus/data_source/notifies/", "system"))
        self.assertFalse(valid_route("GET", "/api/bk-base/prod/system/v4/tenants/demo/namespaces/", "system"))
        self.assertTrue(valid_route("GET", "/api/bk-base/prod/system/v4/tenants/tenant_a/namespaces/", "system"))
        self.assertFalse(valid_route("GET", "/api/bk-base/prod/v4/tenants/tenant_a/namespaces", "system"))
        self.assertTrue(valid_route("POST", "/api/bk-base/prod/v4/auth/users/direct_auth_by_resources/", "legacy"))
        self.assertFalse(
            valid_route("POST", "/api/bk-base/prod/system/v4/auth/users/direct_auth_by_resources/", "system")
        )
        self.assertFalse(valid_route("POST", "/api/bk-base/prod/system/v4/res_manage/assets/storage/", "system"))
        self.assertFalse(valid_route("PUT", "/api/bk-base/prod/system/v4/flows/", "system"))

    def test_es(self):
        rows = [{"cluster_config": {"cluster_id": 11}}]
        self.assertTrue(inspect_result(("es", 11), rows)[0])
        self.assertFalse(inspect_result(("es", 12), rows)[0])

    def test_permissions(self):
        self.assertFalse(inspect_result(("allowed", "rt"), [{"resource_id": "rt", "allowed": False}])[0])
        self.assertFalse(inspect_result(("allowed", "rt"), [{"resource_id": "other", "allowed": True}])[0])

    def test_redaction(self):
        url, masked = safe_url("https://example.test/a/?token=private&page=1")
        self.assertTrue(masked)
        self.assertNotIn("private", url)
        self.assertEqual(gateway_reason(404, "1640401", {}), "GATEWAY_ROUTE_NOT_FOUND")


@override_settings(
    BKPAAS_MULTI_TENANT_MODE=True,
    BK_TENANT_ID="tenant_a",
    BKBASE_V4_TENANT="tenant_a",
    IAM_PERMISSION_BACKEND="v4",
    BKBASE_API_VERSION="v4",
)
class CommandTests(SimpleTestCase):
    @patch("services.web.entry.deploy_checks.local.get_saas_url", return_value="")
    def test_missing_notification_url_does_not_fail_command(self, get_url):
        stdout = StringIO()
        with patch(
            "services.web.entry.management.commands.deploy_check.sections",
            return_value=[lambda probe: LocalChecks(probe).notification_url()],
        ):
            call_command("deploy_check", "--scope", "local", stdout=stdout)
        self.assertIn("未解析到前端地址", stdout.getvalue())
        self.assertIn("通过 0，异常 0", stdout.getvalue())

    @override_settings(APP_CODE="audit_app", SECRET_KEY="private", BK_IAM_SYSTEM_ID="audit", SYSTEM_TENANT_ID="system")
    @patch("api.bk_iam_v4.default.BK_IAM_V4_API_URL", "https://gateway.test/iam/prod")
    @patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.invalid/{stage}")
    def test_builtin_dependencies_use_instance_except_callback(self):
        def respond(request, **kwargs):
            response = Response()
            response.status_code = 200
            response.request = request
            body = {"data": {"count": 0, "results": []}}
            if "/systems/audit/" in request.url:
                body = {"data": {"system_info": {"id": "audit", "auth_token": "private"}}}
            elif "/uni_applications/" in request.url:
                body = [{"code": "audit_app", "developers": ["private"]}]
            elif "virtual-users" in request.url:
                body = {"data": [{"bk_username": "admin"}]}
            response._content = json.dumps(body).encode()
            return response

        report = StringIO()
        with (
            patch("requests.adapters.HTTPAdapter.send", side_effect=respond),
            patch("services.web.entry.deploy_checks.external.iam_authorization_checks"),
        ):
            dependencies(Probe(StringIO(), report))
        rows = {r["case"]: r for r in map(json.loads, report.getvalue().splitlines())}
        for case in ("iam.system", "paas.app", "iam_callback_token"):
            row = rows[case]
            self.assertEqual(row["status"], "OK", row)
            self.assertEqual(row["actor"], "application")
            self.assertEqual(row["tenant_header"], "system" if case == "iam_callback_token" else "tenant_a")
        self.assertNotIn("private", report.getvalue())

    def test_wrong_system_or_application_is_not_a_pass(self):
        self.assertFalse(inspect_result(("iam_system", "audit"), {"system_info": {"id": "other"}})[0])
        for apps in ([], [{"code": "other"}], {"code": "audit_app"}):
            self.assertFalse(inspect_result(("paas_app", "audit_app"), apps)[0])

    @override_settings(APP_CODE="app", SECRET_KEY="sensitive")
    def test_user_lookup_masks_path_and_keeps_raw_leader_contract(self):
        report = StringIO()
        probe = Probe(StringIO(), report)
        response = Response()
        response.status_code = 200
        response._content = json.dumps(
            {"result": True, "code": 0, "data": [{"bk_username": "private_leader"}]}
        ).encode()
        with (
            patch("api.user_manage.default.get_endpoint", return_value="https://gateway.test/api/users/prod"),
            patch("requests.adapters.HTTPAdapter.send", return_value=response),
        ):
            result = probe.call(
                "user.leaders", ListUserLeaders(), {"id": "private_user"}, actor="application", check="leaders"
            )
        self.assertEqual(result, [{"bk_username": "private_leader"}], report.getvalue())
        self.assertNotIn("private", report.getvalue())
        self.assertEqual(json.loads(report.getvalue())["status"], "OK")

    def test_skip_missing_sample_without_any_request(self):
        report = StringIO()
        probe = Probe(StringIO(), report)
        with (
            patch("api.bk_base_v4.default.get_endpoint", return_value="https://gateway.test/api/base/prod"),
            patch("requests.adapters.HTTPAdapter.send") as send,
        ):
            probe.call("tail", bk.DataIdTail(), None, route="legacy", check="tail")
        send.assert_not_called()
        self.assertEqual(json.loads(report.getvalue())["status"], "SKIPPED")

    @override_settings(APP_CODE="app", SECRET_KEY="sensitive")
    def test_admin_get_uses_sdk_and_reports_only_safe_error(self):
        report, stream = StringIO(), StringIO()
        probe = Probe(stream, report)
        probe.admin = "tenant_admin"
        response = Response()
        response.status_code = 403
        response.headers["X-Bkapi-Request-Id"] = "req"
        response._content = json.dumps(
            {"error": {"code": "1640302", "message": "denied"}, "trace_id": "trace", "data": "sensitive"}
        ).encode()
        with (
            patch("api.bk_base_v4.default.get_endpoint", return_value="https://gateway.test/api/base/prod"),
            patch("requests.adapters.HTTPAdapter.send", return_value=response) as send,
        ):
            probe.bk("namespaces", bk.NamespacesList(), {"tenant": "tenant_a"})
        self.assertEqual(send.call_count, 1, report.getvalue())
        request = send.call_args.args[0]
        self.assertEqual(request.url, "https://gateway.test/api/base/prod/system/v4/tenants/tenant_a/namespaces/")
        self.assertEqual(request.headers["X-Bk-Tenant-Id"], "tenant_a")
        self.assertEqual(json.loads(request.headers["X-Bkapi-Authorization"])["bk_username"], "tenant_admin")
        self.assertNotIn("sensitive", report.getvalue() + stream.getvalue())
        data = json.loads(report.getvalue())
        self.assertEqual(
            (data["http"], data["code"], data["message"], data["trace_id"], data["request_id"]),
            (403, "1640302", "denied", "trace", "req"),
        )

    @override_settings(BKPAAS_MULTI_TENANT_MODE=False)
    def test_unsupported_does_not_run_checks(self):
        stream = StringIO()
        call_command("deploy_check", stdout=stream)
        self.assertIn("不适用", stream.getvalue())

    def test_collect_failures_continue_and_do_not_log_exception_payload(self):
        def broken(probe):
            raise RuntimeError("sensitive")

        def skipped(probe):
            probe.emit("case2", "SKIPPED", reason="NO_TEST_SAMPLE")

        with (
            TemporaryDirectory() as folder,
            patch("services.web.entry.management.commands.deploy_check.sections", return_value=[broken, skipped]),
        ):
            path = Path(folder) / "out.jsonl"
            stream = StringIO()
            with self.assertRaises(CommandError):
                call_command("deploy_check", "--output", str(path), stdout=stream)
            content = path.read_text()
            self.assertNotIn("sensitive", content + stream.getvalue())
            records = [json.loads(line) for line in content.splitlines()]
            self.assertEqual(records[-1]["errors"], 1)
            self.assertEqual(records[-2]["case"], "case2")
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_wrong_tenant_blocks_outbound(self):
        with self.settings(BKBASE_V4_TENANT="other"), self.assertRaises(CommandError):
            call_command("deploy_check", "--scope", "external", stdout=StringIO())

    def test_ref_mismatch_blocks_outbound(self):
        probe = Probe(StringIO(), None)
        probe.resource("flow", "Flow", dict(kind="Flow", tenant="other", namespace="app", name="obj"))
        self.assertEqual(probe.results["BLOCKED"], 1)
