# -*- coding: utf-8 -*-
"""审批回调回归：来源校验、常量时间令牌、服务端回查、错误绑定与重复通知。"""

import inspect
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from services.web.common.itsm_callback import (
    ItsmCallbackError,
    verify_callback_token,
    verify_itsm_callback,
)
from services.web.risk.resources.whitelist import RiskWhitelistCallback
from services.web.risk.whitelist.constants import WhitelistStatus, WhitelistType
from services.web.risk.whitelist.models import RiskWhitelist
from services.web.risk.whitelist.service import sync_pending_whitelists
from services.web.scene.constants import (
    ApplicationStatus,
    ITSMV4TicketStatus,
    SceneRole,
)
from services.web.scene.models import Scene, ScenePermissionApplication
from services.web.scene.resources import ScenePermissionApplicationCallback
from services.web.scene.tasks import sync_scene_application_status
from tests.base import TestCase

DETAIL_PATCH = "services.web.common.itsm_callback.api.bk_itsm_v4.ticket_detail"
LOGS_PATCH = "services.web.common.itsm_callback.api.bk_itsm_v4.ticket_logs"
APP_PATCH = "services.web.common.itsm_callback.get_app_info"
SCENE_GRANT_PATCH = "services.web.scene.permission.grant_scene_role"


def _detail(ticket_id="ticket-1", **kwargs):
    detail = {
        "id": ticket_id,
        "sn": "SN1",
        "frontend_url": "http://itsm/ticket-1",
        "status": ITSMV4TicketStatus.FINISHED,
        "approve_result": True,
        "current_processors": [],
        "current_steps": [],
    }
    detail.update(kwargs)
    return detail


def _logs(action="approve", operator="alice", comment=""):
    item = {"activity_type": "APPROVE_TASK", "action": action, "operator": operator}
    if comment:
        item["extra"] = [{"type": "name_value", "name": "审批意见", "value": comment}]
    return {"items": [item, {"action": "end"}]}


class ItsmCallbackVerifyTests(SimpleTestCase):
    def test_token_compare_is_constant_time_and_rejects_empty(self):
        self.assertTrue(verify_callback_token("secret-token", "secret-token"))
        self.assertFalse(verify_callback_token("secret-token", "wrong-token"))
        self.assertFalse(verify_callback_token("", "secret-token"))
        self.assertFalse(verify_callback_token("secret-token", ""))
        self.assertFalse(verify_callback_token("secret-token", "令牌"))

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    def test_source_app_must_be_itsm(self, get_app_info):
        get_app_info.return_value = SimpleNamespace(bk_app_code="other_app", verified=True)
        with self.assertRaises(ItsmCallbackError):
            verify_itsm_callback(
                ticket_id="ticket-1",
                callback_token="token",
                stored_token="token",
            )

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    def test_itsm_source_app_passes(self, get_app_info):
        get_app_info.return_value = SimpleNamespace(bk_app_code="bk_itsm", verified=True)
        with patch(DETAIL_PATCH, return_value=_detail()), patch(LOGS_PATCH, return_value=_logs()):
            ticket = verify_itsm_callback(
                ticket_id="ticket-1",
                callback_token="token",
                stored_token="token",
            )
        self.assertEqual(ticket["status"], ITSMV4TicketStatus.FINISHED)
        self.assertTrue(ticket["approve_result"])

    def test_delegated_approver_is_recorded_without_extra_qualification(self):
        with patch(DETAIL_PATCH, return_value=_detail()), patch(LOGS_PATCH, return_value=_logs(operator="delegate_b")):
            ticket = verify_itsm_callback(
                ticket_id="ticket-1",
                callback_token="token",
                stored_token="token",
            )
        self.assertTrue(ticket["approve_result"])
        self.assertEqual(ticket["operator"], "delegate_b")


class ScenePermissionCallbackSecurityTests(TestCase):
    def setUp(self):
        self.scene = Scene.objects.create(name="回调安全测试场景", description="合成数据")
        self.application = ScenePermissionApplication._objects.create(
            scene=self.scene,
            applicant="mallory",
            role=SceneRole.MANAGER,
            reason="临时权限",
            itsm_sn="SN-101",
            itsm_ticket_id="ticket-scene-1",
            itsm_ticket_url="http://itsm/ticket-scene-1",
            callback_token="scene-token-1",
            status=ApplicationStatus.PENDING,
            approvers=["alice"],
        )

    def _callback_body(self, token="scene-token-1", ticket_id="ticket-scene-1", **ticket):
        body = {"id": ticket_id, "status": "finished", "approve_result": True}
        body.update(ticket)
        return {"callback_token": token, "ticket": body}

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_valid_approve_callback_grants_and_invalidates_token(self, ticket_logs, ticket_detail, grant):
        ticket_detail.return_value = _detail(ticket_id="ticket-scene-1")
        ticket_logs.return_value = _logs(operator="alice")
        grant.return_value = {"success": True, "method": "v4_role_grant"}

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertTrue(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)
        self.assertEqual(self.application.grant_status, "success")
        self.assertEqual(self.application.callback_token, "")
        grant.assert_called_once()

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_duplicate_notification_does_not_change_state_again(self, ticket_logs, ticket_detail, grant):
        ticket_detail.return_value = _detail(ticket_id="ticket-scene-1")
        ticket_logs.return_value = _logs(operator="alice")
        grant.return_value = {"success": True, "method": "v4_role_grant"}
        body = self._callback_body()

        first = ScenePermissionApplicationCallback().perform_request(body)
        second = ScenePermissionApplicationCallback().perform_request(body)

        self.assertTrue(first["result"])
        self.assertFalse(second["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)
        self.assertEqual(self.application.callback_token, "")
        self.assertEqual(grant.call_count, 1)
        self.assertEqual(ticket_detail.call_count, 1)

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_body_approval_is_ignored_when_real_ticket_still_running(self, ticket_logs, ticket_detail, grant):
        ticket_detail.return_value = _detail(
            ticket_id="ticket-scene-1", status=ITSMV4TicketStatus.RUNNING, approve_result=None
        )
        ticket_logs.return_value = {"items": [{"action": "start"}]}

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertTrue(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.PENDING)
        self.assertEqual(self.application.callback_token, "scene-token-1")
        grant.assert_not_called()

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_delegated_approver_callback_applies_and_polling_does_not_duplicate(
        self, ticket_logs, ticket_detail, grant
    ):
        ticket_detail.return_value = _detail(ticket_id="ticket-scene-1")
        ticket_logs.return_value = _logs(operator="delegate_b")
        grant.return_value = {"success": True, "method": "v4_role_grant"}

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertTrue(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)
        self.assertEqual(self.application.updated_by, "delegate_b")
        self.assertEqual(self.application.callback_token, "")
        grant.assert_called_once()
        detail_calls = ticket_detail.call_count
        log_calls = ticket_logs.call_count

        inspect.unwrap(sync_scene_application_status.run)()

        self.assertEqual(grant.call_count, 1)
        self.assertEqual(ticket_detail.call_count, detail_calls)
        self.assertEqual(ticket_logs.call_count, log_calls)
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_real_rejection_uses_queried_reason_and_invalidates_token(self, ticket_logs, ticket_detail, grant):
        ticket_detail.return_value = _detail(ticket_id="ticket-scene-1", approve_result=False)
        ticket_logs.return_value = _logs(action="refuse", operator="alice", comment="理由不充分")

        result = ScenePermissionApplicationCallback().perform_request(
            self._callback_body(status="finished", approve_result=True, comment="请求体理由")
        )

        self.assertTrue(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.REJECTED)
        self.assertEqual(self.application.reject_reason, "理由不充分")
        self.assertEqual(self.application.callback_token, "")
        grant.assert_not_called()

    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_wrong_ticket_binding_with_other_ticket_token_is_rejected(self, ticket_logs, ticket_detail, grant):
        other = ScenePermissionApplication._objects.create(
            scene=self.scene,
            applicant="bob",
            role=SceneRole.USER,
            reason="另一个申请",
            itsm_sn="SN-102",
            itsm_ticket_id="ticket-scene-2",
            itsm_ticket_url="http://itsm/ticket-scene-2",
            callback_token="scene-token-2",
            status=ApplicationStatus.PENDING,
            approvers=["alice"],
        )

        result = ScenePermissionApplicationCallback().perform_request(
            self._callback_body(token="scene-token-1", ticket_id="ticket-scene-2")
        )

        self.assertFalse(result["result"])
        self.application.refresh_from_db()
        other.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.PENDING)
        self.assertEqual(other.status, ApplicationStatus.PENDING)
        self.assertEqual(self.application.callback_token, "scene-token-1")
        self.assertEqual(other.callback_token, "scene-token-2")
        ticket_detail.assert_not_called()
        grant.assert_not_called()

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_callback_from_non_itsm_app_is_rejected(self, ticket_logs, ticket_detail, grant, get_app_info):
        get_app_info.return_value = SimpleNamespace(bk_app_code="other_app", verified=True)

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertFalse(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.PENDING)
        self.assertEqual(self.application.callback_token, "scene-token-1")
        ticket_detail.assert_not_called()
        grant.assert_not_called()

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_callback_query_failure_keeps_pending_and_retains_token(
        self, ticket_logs, ticket_detail, grant, _get_app_info
    ):
        _get_app_info.return_value = SimpleNamespace(bk_app_code="bk_itsm", verified=True)
        ticket_detail.side_effect = RuntimeError("itsm unavailable")

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertFalse(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.PENDING)
        self.assertEqual(self.application.callback_token, "scene-token-1")
        grant.assert_not_called()

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    @patch(SCENE_GRANT_PATCH)
    @patch(DETAIL_PATCH)
    @patch(LOGS_PATCH)
    def test_callback_from_itsm_app_passes(self, ticket_logs, ticket_detail, grant, get_app_info):
        get_app_info.return_value = SimpleNamespace(bk_app_code="bk_itsm", verified=True)
        ticket_detail.return_value = _detail(ticket_id="ticket-scene-1")
        ticket_logs.return_value = _logs(operator="alice")
        grant.return_value = {"success": True, "method": "v4_role_grant"}

        result = ScenePermissionApplicationCallback().perform_request(self._callback_body())

        self.assertTrue(result["result"])
        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)


class RiskWhitelistCallbackSecurityTests(TestCase):
    def setUp(self):
        self.scene = Scene.objects.create(name="白名单回调安全测试场景", description="合成数据")

    def _create_rule(self, **kwargs):
        defaults = {
            "scene_id": self.scene.scene_id,
            "risk_id": "",
            "whitelist_type": WhitelistType.RISK_ACCEPTANCE,
            "match_scope": {},
            "reason": "合成测试",
            "status": WhitelistStatus.PENDING,
            "callback_token": "wl-token-1",
            "itsm_ticket_id": "ticket-wl-1",
            "itsm_sn": "SN-WL-1",
            "itsm_ticket_url": "",
            "created_by": "mallory",
            "updated_by": "mallory",
        }
        defaults.update(kwargs)
        return RiskWhitelist.objects.create(**defaults)

    def _callback_body(self, token="wl-token-1", ticket_id="ticket-wl-1", **ticket):
        body = {"id": ticket_id, "status": "finished", "approve_result": True}
        body.update(ticket)
        return {"callback_token": token, "ticket": body}

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_valid_approve_activates_invalidates_token_and_uses_real_approver(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-1")
        ticket_logs.return_value = _logs(operator="alice")

        result = RiskWhitelistCallback().perform_request(self._callback_body(operator="mallory", comment="请求体意见"))

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.ACTIVE)
        self.assertEqual(rule.callback_token, "")
        self.assertEqual(rule.updated_by, "alice")
        ticket_detail.assert_called_once_with(id="ticket-wl-1")
        ticket_logs.assert_called_once_with(ticket_id="ticket-wl-1")

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_duplicate_notification_does_not_change_state_again(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-1")
        ticket_logs.return_value = _logs(operator="alice")
        body = self._callback_body()

        first = RiskWhitelistCallback().perform_request(body)
        second = RiskWhitelistCallback().perform_request(body)

        self.assertTrue(first["result"])
        self.assertFalse(second["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.ACTIVE)
        self.assertEqual(rule.callback_token, "")
        self.assertEqual(rule.updated_by, "alice")
        self.assertEqual(ticket_detail.call_count, 1)

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_body_approval_is_ignored_when_real_ticket_still_running(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(
            ticket_id="ticket-wl-1", status=ITSMV4TicketStatus.RUNNING, approve_result=None
        )
        ticket_logs.return_value = {"items": [{"action": "start"}]}

        result = RiskWhitelistCallback().perform_request(self._callback_body())

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.PENDING)
        self.assertEqual(rule.callback_token, "wl-token-1")

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_delegated_approver_callback_applies_and_polling_does_not_duplicate(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-1")
        ticket_logs.return_value = _logs(operator="delegate_b")
        body = self._callback_body()

        result = RiskWhitelistCallback().perform_request(body)

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.ACTIVE)
        self.assertEqual(rule.updated_by, "delegate_b")
        self.assertEqual(rule.callback_token, "")
        self.assertEqual(ticket_detail.call_count, 1)
        log_calls = ticket_logs.call_count

        sync_pending_whitelists()

        self.assertEqual(ticket_detail.call_count, 1)
        self.assertEqual(ticket_logs.call_count, log_calls)
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.ACTIVE)

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_real_rejection_uses_queried_comment_and_approver(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-1", approve_result=False)
        ticket_logs.return_value = _logs(action="refuse", operator="reviewer", comment="真实驳回理由")

        result = RiskWhitelistCallback().perform_request(self._callback_body(comment="请求体理由", operator="mallory"))

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.REJECTED)
        self.assertEqual(rule.reject_reason, "真实驳回理由")
        self.assertEqual(rule.updated_by, "reviewer")
        self.assertEqual(rule.callback_token, "")

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_wrong_ticket_binding_with_other_rule_token_is_rejected(self, ticket_detail, ticket_logs):
        rule_a = self._create_rule(itsm_ticket_id="ticket-wl-a", callback_token="wl-token-a")
        rule_b = self._create_rule(itsm_ticket_id="ticket-wl-b", callback_token="wl-token-b")

        result = RiskWhitelistCallback().perform_request(
            self._callback_body(token="wl-token-a", ticket_id="ticket-wl-b")
        )

        self.assertFalse(result["result"])
        rule_a.refresh_from_db()
        rule_b.refresh_from_db()
        self.assertEqual(rule_a.status, WhitelistStatus.PENDING)
        self.assertEqual(rule_b.status, WhitelistStatus.PENDING)
        self.assertEqual(rule_a.callback_token, "wl-token-a")
        self.assertEqual(rule_b.callback_token, "wl-token-b")
        ticket_detail.assert_not_called()

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_bound_rule_token_cannot_bind_to_unknown_ticket(self, ticket_detail, ticket_logs):
        rule = self._create_rule(itsm_ticket_id="ticket-wl-bound", callback_token="wl-token-bound")

        result = RiskWhitelistCallback().perform_request(
            self._callback_body(token="wl-token-bound", ticket_id="ticket-wl-unknown")
        )

        self.assertFalse(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.PENDING)
        self.assertEqual(rule.itsm_ticket_id, "ticket-wl-bound")
        self.assertEqual(rule.callback_token, "wl-token-bound")
        ticket_detail.assert_not_called()

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_early_callback_binds_queried_ticket_info(self, ticket_detail, ticket_logs):
        rule = self._create_rule(itsm_ticket_id="", itsm_sn="", callback_token="wl-token-early")
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-early", sn="REAL-SN")
        ticket_logs.return_value = _logs(operator="alice")

        result = RiskWhitelistCallback().perform_request(
            {
                "callback_token": "wl-token-early",
                "ticket": {
                    "id": "ticket-wl-early",
                    "sn": "FAKE-SN",
                    "status": "finished",
                    "approve_result": True,
                },
            }
        )

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.itsm_ticket_id, "ticket-wl-early")
        self.assertEqual(rule.itsm_sn, "REAL-SN")
        self.assertEqual(rule.status, WhitelistStatus.ACTIVE)
        self.assertEqual(rule.callback_token, "")

    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_finished_without_approve_result_and_no_approve_node_stays_pending(self, ticket_detail, ticket_logs):
        rule = self._create_rule()
        ticket_detail.return_value = _detail(ticket_id="ticket-wl-1", approve_result=None)
        ticket_logs.return_value = {"items": [{"action": "start"}]}

        result = RiskWhitelistCallback().perform_request(self._callback_body(approve_result=None))

        self.assertTrue(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.PENDING)
        self.assertEqual(rule.callback_token, "wl-token-1")

    @override_settings(RUN_MODE="PRODUCT")
    @patch(APP_PATCH)
    @patch(LOGS_PATCH)
    @patch(DETAIL_PATCH)
    def test_callback_from_non_itsm_app_is_rejected(self, ticket_detail, ticket_logs, get_app_info):
        rule = self._create_rule()
        get_app_info.return_value = SimpleNamespace(bk_app_code="other_app", verified=True)

        result = RiskWhitelistCallback().perform_request(self._callback_body())

        self.assertFalse(result["result"])
        rule.refresh_from_db()
        self.assertEqual(rule.status, WhitelistStatus.PENDING)
        self.assertEqual(rule.callback_token, "wl-token-1")
        ticket_detail.assert_not_called()
        ticket_logs.assert_not_called()
