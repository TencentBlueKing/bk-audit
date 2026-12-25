# -*- coding: utf-8 -*-
"""
场景授权功能单元测试

覆盖：
- ITSM 工单日志状态推断
- 拒绝理由提取
- 申请状态更新
- 申请列表查询逻辑
"""
import json
from contextlib import ExitStack
from unittest import mock

from blueapps.utils.logger import logger_celery
from django.test import override_settings
from django.utils import timezone

from api.bk_iam_v4.default import (
    AddAuthorizationResource,
    ListAuthorizationSubjectResource,
)
from services.web.scene.constants import (
    SYNC_SCENE_PERMISSION_PERIODIC_TASK_MINUTE,
    ApplicationStatus,
    GrantStatus,
    ITSMV4TicketStatus,
    ScenePermissionFormFields,
    SceneRole,
    get_scene_permission_callback_url,
)
from services.web.scene.exceptions import ApproveServiceNotConfigured
from services.web.scene.models import Scene, ScenePermissionApplication
from services.web.scene.permission import (
    _extract_reject_reason_from_logs,
    apply_ticket_result,
    parse_itsm_ticket_from_logs,
)
from services.web.scene.resources import (
    ApplyScenePermission,
    ScenePermissionApplicationCallback,
)
from services.web.scene.tasks import (
    retry_scene_permission_grant,
    sync_scene_application_status,
)
from tests.base import TestCase

# ==================== parse_itsm_ticket_from_logs 测试 ====================


class TestParseItsTicketFromLogs(TestCase):
    """测试从 ITSM V4 工单日志推断工单状态"""

    def test_empty_logs_returns_running(self):
        """空日志返回 RUNNING 状态"""
        result = parse_itsm_ticket_from_logs({"items": []})
        self.assertEqual(
            result,
            {
                "status": ITSMV4TicketStatus.RUNNING,
                "approve_result": False,
                "is_terminal": False,
                "is_terminated": False,
            },
        )

    def test_logs_without_end_returns_running(self):
        """没有 end 日志返回 RUNNING 状态"""
        logs_data = {
            "items": [
                {"action": "start", "activity_type": None},
                {"action": "submit", "activity_type": "SUBMIT"},
            ]
        }
        result = parse_itsm_ticket_from_logs(logs_data)
        self.assertEqual(
            result,
            {
                "status": ITSMV4TicketStatus.RUNNING,
                "approve_result": False,
                "is_terminal": False,
                "is_terminated": False,
            },
        )

    def test_logs_with_approve_and_end_returns_finished(self):
        """审批通过 + end 日志返回 FINISHED（approve_result=True）"""
        logs_data = {
            "items": [
                {"action": "start", "activity_type": None},
                {"action": "submit", "activity_type": "SUBMIT"},
                {"action": "approve", "activity_type": "APPROVE_TASK"},
                {"action": "end", "activity_type": None},
            ]
        }
        result = parse_itsm_ticket_from_logs(logs_data)
        self.assertEqual(
            result,
            {
                "status": ITSMV4TicketStatus.FINISHED,
                "approve_result": True,
                "is_terminal": True,
                "is_terminated": False,
            },
        )

    def test_logs_with_refuse_and_end_returns_finished(self):
        """审批拒绝 + end 日志返回 FINISHED（approve_result=False）"""
        logs_data = {
            "items": [
                {"action": "start", "activity_type": None},
                {"action": "submit", "activity_type": "SUBMIT"},
                {"action": "refuse", "activity_type": "APPROVE_TASK"},
                {"action": "end", "activity_type": None},
            ]
        }
        result = parse_itsm_ticket_from_logs(logs_data)
        self.assertEqual(
            result,
            {
                "status": ITSMV4TicketStatus.FINISHED,
                "approve_result": False,
                "is_terminal": True,
                "is_terminated": False,
            },
        )

    def test_logs_with_multiple_approve_tasks_uses_first(self):
        """多个审批节点取第一个审批节点的结果"""
        logs_data = {
            "items": [
                {"action": "start", "activity_type": None},
                {"action": "approve", "activity_type": "APPROVE_TASK"},
                {"action": "approve", "activity_type": "APPROVE_TASK"},
                {"action": "end", "activity_type": None},
            ]
        }
        result = parse_itsm_ticket_from_logs(logs_data)
        self.assertTrue(result["approve_result"])

    def test_logs_without_approve_task_returns_false(self):
        """没有审批节点时 approve_result 为 False"""
        logs_data = {
            "items": [
                {"action": "start", "activity_type": None},
                {"action": "end", "activity_type": None},
            ]
        }
        result = parse_itsm_ticket_from_logs(logs_data)
        self.assertEqual(
            result,
            {
                "status": ITSMV4TicketStatus.FINISHED,
                "approve_result": False,
                "is_terminal": True,
                "is_terminated": False,
            },
        )


# ==================== _extract_reject_reason_from_logs 测试 ====================


class TestExtractRejectReasonFromLogs(TestCase):
    """测试从已获取的 ITSM V4 工单日志数据中提取拒绝理由"""

    def test_empty_logs_returns_empty(self):
        """空日志返回空字符串"""
        result = _extract_reject_reason_from_logs({"items": []})
        self.assertEqual(result, "")

    def test_no_refuse_action_returns_empty(self):
        """没有 refuse 操作返回空字符串"""
        logs_data = {
            "items": [
                {"action": "approve", "extra": []},
            ]
        }
        result = _extract_reject_reason_from_logs(logs_data)
        self.assertEqual(result, "")

    def test_refuse_with_opinion_extracts_reason(self):
        """refuse 操作有审批意见时提取理由"""
        logs_data = {
            "items": [
                {
                    "action": "refuse",
                    "extra": [{"type": "name_value", "name": "审批意见", "value": "不通过，理由不充分"}],
                },
            ]
        }
        result = _extract_reject_reason_from_logs(logs_data)
        self.assertEqual(result, "不通过，理由不充分")

    def test_refuse_without_opinion_returns_empty(self):
        """refuse 操作没有审批意见时返回空字符串"""
        logs_data = {
            "items": [
                {
                    "action": "refuse",
                    "extra": [],
                },
            ]
        }
        result = _extract_reject_reason_from_logs(logs_data)
        self.assertEqual(result, "")

    def test_refuse_with_whitespace_opinion_strips(self):
        """refuse 操作审批意见有空格时去除空格"""
        logs_data = {
            "items": [
                {
                    "action": "refuse",
                    "extra": [{"type": "name_value", "name": "审批意见", "value": "  理由  "}],
                },
            ]
        }
        result = _extract_reject_reason_from_logs(logs_data)
        self.assertEqual(result, "理由")

    def test_multiple_refuses_uses_last(self):
        """多个 refuse 操作取最后一个"""
        logs_data = {
            "items": [
                {
                    "action": "refuse",
                    "extra": [{"type": "name_value", "name": "审批意见", "value": "第一次拒绝"}],
                },
                {
                    "action": "refuse",
                    "extra": [{"type": "name_value", "name": "审批意见", "value": "第二次拒绝"}],
                },
            ]
        }
        result = _extract_reject_reason_from_logs(logs_data)
        self.assertEqual(result, "第二次拒绝")


# ==================== apply_ticket_result 测试 ====================


class TestApplyTicketResult(TestCase):
    """测试根据 ITSM 工单结果更新申请状态"""

    def setUp(self):
        """创建测试场景和申请单"""
        self.scene = Scene.objects.create(
            name="测试场景",
            description="测试场景描述",
        )
        self.application = ScenePermissionApplication._objects.create(
            scene=self.scene,
            applicant="test_user",
            role="user",
            status=ApplicationStatus.PENDING,
            itsm_sn="test_sn",
            itsm_ticket_id="test_ticket_id",
        )

    def test_approve_grants_permission(self):
        """审批通过时更新状态为 APPROVED 并执行授权"""
        parsed = {
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": True,
            "is_terminal": True,
        }
        with mock.patch(
            "services.web.scene.permission.grant_scene_role", return_value={"success": True, "method": "v4_role_grant"}
        ):
            apply_ticket_result(self.application, parsed, operator="admin")
            self.application.save()

        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.APPROVED)
        self.assertEqual(self.application.grant_status, GrantStatus.SUCCESS)

    def test_reject_sets_rejected_status(self):
        """审批驳回时更新状态为 REJECTED"""
        parsed = {
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": False,
            "is_terminal": True,
        }
        apply_ticket_result(self.application, parsed, reject_reason="理由不充分")
        self.application.save()

        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.REJECTED)
        self.assertEqual(self.application.reject_reason, "理由不充分")
        self.assertIsNotNone(self.application.finished_at)

    def test_running_keeps_pending(self):
        """流程进行中时保持 PENDING 状态"""
        parsed = {
            "status": ITSMV4TicketStatus.RUNNING,
            "approve_result": False,
            "is_terminal": False,
        }
        apply_ticket_result(self.application, parsed)

        self.application.refresh_from_db()
        self.assertEqual(self.application.status, ApplicationStatus.PENDING)


# ==================== 无权限场景列表查询逻辑测试 ====================


class TestListNoPermissionScenes(TestCase):
    """测试无权限场景列表查询逻辑（与 ListMyScenePermissionApplications 一致）"""

    def setUp(self):
        """创建测试数据"""
        self.scene1 = Scene.objects.create(name="场景1", description="描述1")
        self.scene2 = Scene.objects.create(name="场景2", description="描述2")
        self.scene3 = Scene.objects.create(name="场景3", description="描述3")

    def test_get_latest_application_per_scene(self):
        """同一场景多条申请时返回最新一条"""
        # 场景1 创建两条申请
        ScenePermissionApplication._objects.create(
            scene=self.scene1,
            applicant="test_user",
            role="user",
            status=ApplicationStatus.REJECTED,
            created_at=timezone.now() - timezone.timedelta(days=2),
            itsm_sn="sn_old",
            itsm_ticket_id="ticket_old",
        )
        app_new = ScenePermissionApplication._objects.create(
            scene=self.scene1,
            applicant="test_user",
            role="user",
            status=ApplicationStatus.PENDING,
            created_at=timezone.now() - timezone.timedelta(days=1),
            itsm_sn="sn_new",
            itsm_ticket_id="ticket_new",
        )

        # 查询用户对场景1的最新申请
        from django.db.models import Max

        latest = (
            ScenePermissionApplication.objects.filter(
                applicant="test_user",
                scene_id=self.scene1.scene_id,
            )
            .values("scene_id")
            .annotate(latest_id=Max("id"))
            .order_by("-latest_id")
            .first()
        )

        self.assertIsNotNone(latest)
        self.assertEqual(latest["latest_id"], app_new.id)

    def test_only_returns_user_applications(self):
        """只返回当前用户的申请"""
        ScenePermissionApplication._objects.create(
            scene=self.scene1,
            applicant="test_user",
            role="user",
            status=ApplicationStatus.PENDING,
            itsm_sn="sn_user",
            itsm_ticket_id="ticket_user",
        )
        ScenePermissionApplication._objects.create(
            scene=self.scene1,
            applicant="other_user",
            role="user",
            status=ApplicationStatus.PENDING,
            itsm_sn="sn_other",
            itsm_ticket_id="ticket_other",
        )

        result = ScenePermissionApplication.objects.filter(applicant="test_user")
        self.assertEqual(result.count(), 1)
        self.assertEqual(result.first().applicant, "test_user")


# ==================== 审批后后台授权（无 Web request）回归 ====================


def _iam_v4_response(data):
    response = mock.MagicMock()
    response.json.return_value = {"data": data, "request_id": "request-id"}
    response.raise_for_status.return_value = None
    response.request.url = "http://bkiam.test"
    return response


class TestApprovedGrantWithoutWebRequest(TestCase):
    """审批回调与 Celery 轮询没有 Web request，IAM V4 角色管理接口须以应用身份出站。"""

    MOCK_ADMIN = "bk_admin_t"
    MULTI_TENANT_SETTINGS = dict(
        BKPAAS_MULTI_TENANT_MODE=True,
        BK_TENANT_ID="tencent",
        BK_IAM_SYSTEM_ID="bk-audit",
        IAM_V4_AUTHORIZATION_EXPIRED_DAYS=365,
        # 多租户独立部署：按部署形态关闭旧平台鉴权
        BK_RESOURCE={
            "PLATFORM_AUTH_ENABLED": False,
            "PLATFORM_AUTH_ACCESS_USERNAME": "",
            "PLATFORM_AUTH_ACCESS_TOKEN": "",
        },
    )

    def _enter_app_identity(self, stack):
        """无登录用户 + 固定管理员解析结果，确保全程不触真实网关。"""
        stack.enter_context(mock.patch("core.tenant.get_admin_username", return_value=self.MOCK_ADMIN))
        stack.enter_context(mock.patch("core.bk_api_base.get_admin_username", return_value=self.MOCK_ADMIN))
        stack.enter_context(mock.patch("blueapps.utils.request_provider.get_local_request", return_value=None))

    @override_settings(**MULTI_TENANT_SETTINGS)
    def test_role_management_resources_use_app_identity_without_web_request(self):
        """成员查询与角色授权都不再要求登录用户，operator 默认取应用身份。"""
        with ExitStack() as stack:
            self._enter_app_identity(stack)

            list_resource = ListAuthorizationSubjectResource()
            list_transport = mock.Mock(return_value=_iam_v4_response({"count": 0, "results": []}))
            list_resource.session.request = list_transport
            list_resource.request(
                {
                    "system_id": "bk-audit",
                    "role_id": "scene_user",
                    "related_resource_type_id": "scene",
                    "resource": {"type": "scene", "id": "1"},
                    "page": 1,
                    "page_size": 100,
                }
            )

            add_resource = AddAuthorizationResource()
            add_transport = mock.Mock(return_value=_iam_v4_response(None))
            add_resource.session.request = add_transport
            add_resource.request(
                {
                    "system_id": "bk-audit",
                    "authorizations": [
                        {
                            "role_id": "scene_user",
                            "subject": {"type": "user", "id": "applicant_user"},
                            "related_resource_type_id": "scene",
                            "resources": [{"type": "scene", "id": "1"}],
                            "expired_at": 4102444800,
                        }
                    ],
                }
            )

        for sent_headers in (list_transport.call_args.kwargs["headers"], add_transport.call_args.kwargs["headers"]):
            auth = json.loads(sent_headers["x-bkapi-authorization"])
            self.assertNotIn("bk_username", auth, "后台应用身份不得携带用户账号")
            self.assertNotIn("bk_token", auth)
            self.assertNotIn("access_token", auth)
            self.assertEqual(sent_headers["X-Bkiam-Operator"], self.MOCK_ADMIN)
            self.assertEqual(sent_headers["X-Bk-Tenant-Id"], "tencent")

        body = add_transport.call_args.kwargs["json"]
        self.assertEqual(body[0]["subject"], {"type": "user", "id": "applicant_user"})
        self.assertNotIn("operator", body[0])

    @override_settings(**MULTI_TENANT_SETTINGS)
    def test_approval_grant_completes_without_web_request(self):
        """审批通过后授权成功：申请人仍是被授权人，operator 与出站身份均为应用态。"""
        application = mock.Mock()
        application.id = 1
        application.applicant = "applicant_user"
        application.role = SceneRole.USER
        application.scene.scene_id = "1"
        application.status = ApplicationStatus.PENDING
        application.grant_status = None
        application.grant_error = ""
        application.grant_method = ""
        application.retry_count = 0
        application.finished_at = None

        parsed = {
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": True,
            "is_terminal": True,
        }

        with ExitStack() as stack:
            self._enter_app_identity(stack)
            stack.enter_context(
                mock.patch("services.web.scene.permission.IAMGroupManager.is_v4_backend", return_value=True)
            )
            stack.enter_context(
                mock.patch("services.web.scene.permission.IAMGroupManager.get_scene_role_members", return_value=[])
            )
            stack.enter_context(mock.patch("services.web.scene.permission.IAMGroupManager.refresh_scene_members"))
            stack.enter_context(mock.patch("apps.permission.handlers.service.is_iam_v4_backend", return_value=True))
            # api.* 资源经 __call__ 出站，session 是实例级的；在传输层兜底保证不触真实网关
            transport = stack.enter_context(
                mock.patch("requests.sessions.Session.request", return_value=_iam_v4_response(None))
            )

            apply_ticket_result(application, parsed)

        self.assertEqual(application.status, ApplicationStatus.APPROVED)
        self.assertEqual(application.grant_status, GrantStatus.SUCCESS, application.grant_error)
        self.assertEqual(application.grant_error, "")
        self.assertEqual(application.retry_count, 0)
        self.assertEqual(transport.call_count, 1)

        sent = transport.call_args.kwargs
        self.assertEqual(sent["headers"]["X-Bkiam-Operator"], self.MOCK_ADMIN)
        auth = json.loads(sent["headers"]["x-bkapi-authorization"])
        self.assertNotIn("bk_username", auth, "后台应用身份不得携带用户账号")
        self.assertNotIn("bk_token", auth)
        self.assertNotIn("access_token", auth)
        self.assertEqual(sent["json"][0]["subject"], {"type": "user", "id": "applicant_user"})

    @override_settings(**MULTI_TENANT_SETTINGS)
    def test_callback_with_nonempty_request_username_grants_as_tenant_admin(self):
        """回调请求携带非空用户名时，授权操作人仍按应用身份解析为租户管理员。"""
        scene = Scene.objects.create(name="回调身份测试场景", description="合成数据")
        application = ScenePermissionApplication._objects.create(
            scene=scene,
            applicant="applicant_user",
            role=SceneRole.USER,
            status=ApplicationStatus.PENDING,
            itsm_sn="SN-IDENTITY",
            itsm_ticket_id="ticket-identity-1",
            callback_token="identity-token",
        )
        ticket_detail = {
            "id": application.itsm_ticket_id,
            "sn": "SN-IDENTITY",
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": True,
            "current_processors": [],
            "current_steps": [],
        }
        ticket_logs = {
            "items": [
                {"action": "approve", "activity_type": "APPROVE_TASK", "operator": "delegate_b"},
                {"action": "end"},
            ]
        }

        with ExitStack() as stack:
            self._enter_app_identity(stack)
            stack.enter_context(
                mock.patch("services.web.scene.resources.get_request_username", return_value="callback_user")
            )
            stack.enter_context(
                mock.patch("services.web.common.itsm_callback.api.bk_itsm_v4.ticket_detail", return_value=ticket_detail)
            )
            stack.enter_context(
                mock.patch("services.web.common.itsm_callback.api.bk_itsm_v4.ticket_logs", return_value=ticket_logs)
            )
            stack.enter_context(
                mock.patch("services.web.scene.permission.IAMGroupManager.is_v4_backend", return_value=True)
            )
            stack.enter_context(
                mock.patch("services.web.scene.permission.IAMGroupManager.get_scene_role_members", return_value=[])
            )
            stack.enter_context(mock.patch("services.web.scene.permission.IAMGroupManager.refresh_scene_members"))
            stack.enter_context(mock.patch("apps.permission.handlers.service.is_iam_v4_backend", return_value=True))
            transport = stack.enter_context(
                mock.patch("requests.sessions.Session.request", return_value=_iam_v4_response(None))
            )
            result = ScenePermissionApplicationCallback().perform_request(
                {"callback_token": "identity-token", "ticket": {"id": application.itsm_ticket_id}}
            )

        self.assertTrue(result["result"], result)
        application.refresh_from_db()
        self.assertEqual(application.status, ApplicationStatus.APPROVED)
        self.assertGreater(len(transport.call_args_list), 0)
        for headers in (call.kwargs["headers"] for call in transport.call_args_list):
            self.assertEqual(headers["X-Bkiam-Operator"], self.MOCK_ADMIN)
            self.assertNotEqual(headers["X-Bkiam-Operator"], "callback_user")


class TestDeferredOperatorResolution(TestCase):
    """管理员查询失败不应阻断回调落库，也不应让后台任务在读单据前退出。"""

    def setUp(self):
        self.scene = Scene.objects.create(name="延迟解析场景", description="")
        self.error = RuntimeError("user management unavailable")

    @staticmethod
    def _parsed_approved():
        return {
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": True,
            "is_terminal": True,
            "is_terminated": False,
        }

    def _create_application(self, *, status, grant_status="pending", ticket_id="deferred-ticket"):
        return ScenePermissionApplication._objects.create(
            scene=self.scene,
            applicant="applicant_user",
            role=SceneRole.USER,
            status=status,
            grant_status=grant_status,
            itsm_sn="deferred-sn",
            itsm_ticket_id=ticket_id,
            callback_token="callback-token",
        )

    def test_callback_saves_approval_result_when_operator_lookup_keeps_failing(self):
        """回调不预解析 operator，查询异常进入 do_grant 记授权失败，审批结果仍保存。"""
        application = self._create_application(status=ApplicationStatus.PENDING)
        approver = "delegate_b"
        ticket_detail = {
            "id": application.itsm_ticket_id,
            "sn": "deferred-sn",
            "status": ITSMV4TicketStatus.FINISHED,
            "approve_result": True,
            "current_processors": [],
            "current_steps": [],
        }
        ticket_logs = {
            "items": [
                {"action": "approve", "activity_type": "APPROVE_TASK", "operator": approver},
                {"action": "end"},
            ]
        }
        payload = {"id": application.itsm_ticket_id}

        with (
            mock.patch("services.web.common.itsm_callback.api.bk_itsm_v4.ticket_detail", return_value=ticket_detail),
            mock.patch("services.web.common.itsm_callback.api.bk_itsm_v4.ticket_logs", return_value=ticket_logs),
            mock.patch("services.web.scene.permission.get_platform_operator", side_effect=self.error) as mocked_lookup,
        ):
            instance = ScenePermissionApplicationCallback()
            result = instance.perform_request({"callback_token": "callback-token", "ticket": payload})

        self.assertTrue(result["result"], result)
        application.refresh_from_db()
        self.assertEqual(application.status, ApplicationStatus.APPROVED)
        self.assertEqual(application.grant_status, GrantStatus.FAILED)
        self.assertEqual(application.grant_error, str(self.error))
        self.assertEqual(application.retry_count, 1)
        self.assertEqual(application.callback_token, "")
        self.assertEqual(application.updated_by, approver)
        mocked_lookup.assert_called_once_with()

    def test_sync_task_does_not_lookup_operator_before_reading_applications(self):
        """轮询任务在查询管理员持续失败时仍读取单据，并将异常交由 do_grant 处理。"""
        application = self._create_application(status=ApplicationStatus.PENDING, ticket_id="sync-deferred-ticket")

        def failing_lookup():
            logger_celery.info("LOOKUP_OPERATOR_CALLED")
            raise self.error

        def ticket_logs(*, ticket_id):
            logger_celery.info("TICKET_LOGS_CALLED ticket_id=%s", ticket_id)
            return {
                "items": [
                    {"action": "approve", "activity_type": "APPROVE_TASK"},
                    {"action": "end", "activity_type": None},
                ]
            }

        with (
            mock.patch("services.web.scene.tasks.get_platform_operator", side_effect=failing_lookup, create=True),
            mock.patch(
                "services.web.scene.permission.get_platform_operator", side_effect=failing_lookup
            ) as mocked_lookup,
            mock.patch("services.web.scene.tasks.api.bk_itsm_v4.ticket_logs", side_effect=ticket_logs),
            mock.patch.object(logger_celery, "info", wraps=logger_celery.info) as mocked_info,
        ):
            sync_scene_application_status()

        messages = [call.args[0] for call in mocked_info.call_args_list if call.args]
        self.assertTrue(any("TICKET_LOGS_CALLED" in message for message in messages))
        mocked_lookup.assert_called_once_with()

        application.refresh_from_db()
        self.assertEqual(application.status, ApplicationStatus.APPROVED)
        self.assertEqual(application.grant_status, GrantStatus.FAILED)
        self.assertEqual(application.grant_error, str(self.error))

    def test_retry_task_does_not_lookup_operator_before_reading_applications(self):
        """重试任务在查询管理员持续失败时仍读取单据，并将异常交由 do_grant 处理。"""
        application = self._create_application(
            status=ApplicationStatus.APPROVED,
            grant_status=GrantStatus.FAILED,
            ticket_id="retry-deferred-ticket",
        )

        with (
            mock.patch("services.web.scene.tasks.get_platform_operator", side_effect=self.error, create=True),
            mock.patch("services.web.scene.permission.get_platform_operator", side_effect=self.error) as mocked_lookup,
        ):
            retry_scene_permission_grant()

        mocked_lookup.assert_called_once_with()
        application.refresh_from_db()
        self.assertEqual(application.status, ApplicationStatus.APPROVED)
        self.assertEqual(application.grant_status, GrantStatus.FAILED)
        self.assertEqual(application.grant_error, str(self.error))
        self.assertEqual(application.retry_count, 1)


class TestScenePermissionCallbackUrlValidation(TestCase):
    """测试场景权限申请回调 URL 前缀校验。"""

    def test_callback_url_requires_absolute_http_prefix(self):
        for invalid in (
            "",
            "   ",
            "/relative/path",
            "ftp://example.com/api",
            "example.com/api",
            "https://[::1/api",
            "https://:8080/api",
            "https://audit.example.com:99999/api",
            "https://audit.example.com:abc/api",
            "https://audit example.com/api",
            "https://audit.example.com/api\n/v1",
            "https://audit.example.com/api\t/v1",
            "https://audit.example.com/api?",
            "https://audit.example.com/api#",
            "https://audit.example.com/api?foo=1",
            "https://audit.example.com/api#frag",
        ):
            with self.subTest(prefix=invalid), override_settings(BKAUDIT_CALLBACK_URL_PREFIX=invalid):
                self.assertEqual(get_scene_permission_callback_url(), "")

        with override_settings(BKAUDIT_CALLBACK_URL_PREFIX="https://audit.example.com/api/v1/"):
            self.assertEqual(
                get_scene_permission_callback_url(),
                "https://audit.example.com/api/v1/scene_permission_callback/callback/",
            )

    @override_settings(BKAUDIT_CALLBACK_URL_PREFIX="")
    def test_apply_scene_permission_rejects_missing_callback_prefix(self):
        scene = Scene.objects.create(
            name="回调校验测试场景",
            status="enabled",
            managers=["admin"],
        )
        with (
            mock.patch("services.web.scene.resources.get_request_username", return_value="applicant_a"),
            mock.patch("services.web.scene.resources.SCENE_PERMISSION_WORKFLOW_KEY", "wf-scene"),
            mock.patch("services.web.scene.resources.already_has_role", return_value=False),
            mock.patch.object(ApplyScenePermission, "_create_itsm_ticket") as create_ticket,
        ):
            with self.assertRaises(ApproveServiceNotConfigured):
                ApplyScenePermission().perform_request(
                    {"scene_id": scene.scene_id, "role": SceneRole.USER, "reason": "申请测试"}
                )
        create_ticket.assert_not_called()


class TestSceneApproverVariesByScene(TestCase):
    """不同场景管理员决定单据审批人。"""

    @override_settings(BKAUDIT_CALLBACK_URL_PREFIX="https://audit.example.com/api/v1/")
    def test_ticket_approver_follows_scene_managers(self):
        scenes = [
            Scene.objects.create(name=f"场景_{index}", status="enabled", managers=[manager])
            for index, manager in enumerate(("alice", "bob"))
        ]
        with (
            mock.patch("services.web.scene.resources.get_request_username", return_value="applicant_a"),
            mock.patch("services.web.scene.resources.SCENE_PERMISSION_WORKFLOW_KEY", "wf-scene"),
            mock.patch("services.web.scene.resources.already_has_role", return_value=False),
            mock.patch("services.web.scene.resources.api.user_manage.list_user_departments", return_value=[]),
            mock.patch(
                "services.web.scene.resources.api.bk_itsm_v4.ticket_create",
                side_effect=[{"id": "ticket-1", "sn": "sn-1"}, {"id": "ticket-2", "sn": "sn-2"}],
            ) as create_ticket,
        ):
            for scene in scenes:
                ApplyScenePermission().perform_request(
                    {"scene_id": scene.scene_id, "role": SceneRole.USER, "reason": "申请测试"}
                )
        self.assertEqual(
            [call.kwargs["form_data"][ScenePermissionFormFields.APPROVER] for call in create_ticket.call_args_list],
            [["alice"], ["bob"]],
        )
        self.assertEqual(
            [item.approvers for item in ScenePermissionApplication.objects.order_by("id")],
            [["alice"], ["bob"]],
        )


class TestScenePermissionPollIntervalDefault(TestCase):
    """验证场景权限申请轮询默认周期为 10 分钟。"""

    def test_default_sync_minute_is_every_10_minutes(self):
        self.assertEqual(SYNC_SCENE_PERMISSION_PERIODIC_TASK_MINUTE, "*/10")
        expected_minutes = {0, 10, 20, 30, 40, 50}
        self.assertEqual(sync_scene_application_status.run_every.minute, expected_minutes)
        self.assertEqual(retry_scene_permission_grant.run_every.minute, expected_minutes)
