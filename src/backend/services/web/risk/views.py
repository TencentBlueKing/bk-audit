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
from typing import List

from bk_resource import resource
from bk_resource.viewsets import ResourceRoute, ResourceViewSet
from blueapps.utils.logger import logger
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.permission.handlers.actions import ActionEnum
from apps.permission.handlers.drf import (
    AnyOfPermissions,
    IAMPermission,
    InstanceActionPermission,
    insert_permission_field,
)
from apps.permission.handlers.resource_types import ResourceEnum
from core.utils.data import (
    get_request_permission_value,
    get_value_by_request_or_path,
    validate_request_permission_targets,
)
from core.view_sets import APIGWViewSet
from services.web.query.utils.es_search import reject_es_target_query_params
from services.web.risk.handlers.ticket import AutoProcess
from services.web.risk.models import TicketNode
from services.web.risk.permissions import (
    BatchRiskTicketPermission,
    BkSecTestTaskStatusPermission,
    RiskConfirmPermission,
    RiskTicketPermission,
    RiskViewPermission,
    strategy_id_of_risk,
)
from services.web.risk.utils import (
    dispatch_node_sync,
    flush_pending_callback,
    is_callback_pending,
    store_callback_retry,
)
from services.web.scene.constants import ResourceVisibilityType
from services.web.scene.models import ResourceBindingScene


class EventsViewSet(ResourceViewSet):
    """
    Event Endpoint
    """

    def get_permissions(self):
        if self.action in ["list"]:
            return [
                RiskViewPermission(
                    actions=[ActionEnum.LIST_RISK],
                    resource_meta=ResourceEnum.RISK,
                    get_instance_id=self.get_instance_id,
                )
            ]
        return []

    def get_instance_id(self) -> str:
        return self.request.query_params.get("risk_id")

    resource_routes = [
        ResourceRoute("POST", resource.risk.create_event),
        ResourceRoute("GET", resource.risk.list_event, decorators=[reject_es_target_query_params]),
    ]


class RiskAPIGWViewSet(APIGWViewSet):
    """
    Risk APIGW - 托管风险相关的 APIGW 接口，校验 app 信息
    """

    resource_routes = [
        ResourceRoute("POST", resource.risk.list_risk_apigw),
        ResourceRoute("GET", resource.risk.retrieve_risk_apigw, pk_field="risk_id"),
        ResourceRoute(
            "GET", resource.risk.retrieve_risk_strategy_info_apigw, pk_field="risk_id", endpoint="strategy_info"
        ),
        ResourceRoute("GET", resource.risk.get_risk_fields_by_strategy, endpoint="risk_fields_by_strategy"),
        ResourceRoute("GET", resource.risk.list_event_fields_by_strategy_brief, endpoint="event_fields_brief"),
    ]


class EventAPIGWViewSet(APIGWViewSet):
    """
    Event APIGW - 托管事件相关的 APIGW 接口，校验 app 信息
    """

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_event_apigw, decorators=[reject_es_target_query_params]),
    ]


class AnalyseReportAPIGWViewSet(APIGWViewSet):
    """
    AI Analyse Report APIGW - 托管 AI 报告给 Agent 使用的接口。
    """

    lookup_field = "report_id"
    resource_routes = [
        ResourceRoute(
            "POST",
            resource.risk.list_analyse_report_risk_apigw,
            pk_field="report_id",
            endpoint="risks",
        ),
    ]


class BkSecTicketAPIGWViewSet(APIGWViewSet):
    """
    BKSEC Ticket APIGW - 供发单插件在 BKSEC 推单成功后回写发单结果，校验 app 信息
    """

    resource_routes = [
        ResourceRoute("POST", resource.risk.report_bk_sec_ticket_sent, endpoint="ticket_sent"),
    ]


class RisksViewSet(ResourceViewSet):
    """
    Risks
    """

    def get_permissions(self):
        if self.action in [
            "risk_label",
            "close",
            "trans",
            "auto_process",
            "force_revoke_auto_process",
            "reopen",
            "retry_auto_process",
            "process_risk_ticket",
        ]:
            return [RiskTicketPermission()]
        if self.action in ["retrieve", "strategy_info"]:
            return [
                RiskViewPermission(actions=[ActionEnum.LIST_RISK], resource_meta=ResourceEnum.RISK, lookup_field="pk")
            ]
        if self.action in [
            "bulk_trans",
            "bulk_close",
            "bulk_misreport",
            "bulk_unmisreport",
            "bulk_auto_process",
            "batch_actions/preview",
            "bksec_dispatch",
        ]:
            return [BatchRiskTicketPermission(get_risk_ids=self.get_bulk_risk_ids)]
        # 二次确认：确认人，或平台管理员
        if self.action in ["confirm", "confirm_as_misreport", "batch_confirm", "batch_confirm_as_misreport"]:
            get_risk_ids = self.get_bulk_risk_ids if self.action.startswith("batch_") else None
            return [RiskConfirmPermission(get_risk_ids=get_risk_ids)]
        # 风险编辑相关权限
        if self.action in ["update"]:
            return [InstanceActionPermission(actions=[ActionEnum.EDIT_RISK], resource_meta=ResourceEnum.RISK)]
        return []

    def get_bulk_risk_ids(self) -> List[str]:
        from services.web.risk.resources.risk import resolve_bulk_risk_ids

        username = getattr(getattr(self.request, "user", None), "username", "") or ""
        data = self.request.data if isinstance(self.request.data, dict) else {}
        return resolve_bulk_risk_ids(data, username)

    resource_routes = [
        ResourceRoute("GET", resource.risk.retrieve_risk, pk_field="risk_id"),
        ResourceRoute("GET", resource.risk.retrieve_risk_strategy_info, pk_field="risk_id", endpoint="strategy_info"),
        ResourceRoute(
            "POST",
            resource.risk.list_risk,
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_RISK, ActionEnum.PROCESS_RISK],
                    data_field=lambda data: data["results"],
                    id_field=lambda risk: risk["risk_id"],
                )
            ],
        ),
        ResourceRoute(
            "POST",
            resource.risk.list_mine_risk,
            endpoint="todo",
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_RISK, ActionEnum.PROCESS_RISK],
                    data_field=lambda data: data["results"],
                    id_field=lambda risk: risk["risk_id"],
                )
            ],
        ),
        ResourceRoute(
            "POST",
            resource.risk.list_noticing_risk,
            endpoint="watch",
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_RISK, ActionEnum.PROCESS_RISK],
                    data_field=lambda data: data["results"],
                    id_field=lambda risk: risk["risk_id"],
                )
            ],
        ),
        ResourceRoute(
            "POST",
            resource.risk.list_processed_risk,
            endpoint="processed",
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_RISK, ActionEnum.PROCESS_RISK],
                    data_field=lambda data: data["results"],
                    id_field=lambda risk: risk["risk_id"],
                )
            ],
        ),
        ResourceRoute("GET", resource.risk.list_risk_fields, endpoint="fields"),
        ResourceRoute("GET", resource.risk.list_event_fields_by_strategy, endpoint="event_fields"),
        ResourceRoute("PUT", resource.risk.update_risk_label, pk_field="risk_id", endpoint="risk_label"),
        ResourceRoute("GET", resource.risk.risk_display_status_common, endpoint="status_common"),
        ResourceRoute("GET", resource.risk.list_risk_tags, endpoint="tags"),
        ResourceRoute("GET", resource.risk.list_risk_strategy, endpoint="strategies"),
        ResourceRoute("GET", resource.risk.list_risk_scenes, endpoint="scenes"),
        ResourceRoute("POST", resource.risk.custom_close_risk, endpoint="close", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.custom_trans_risk, endpoint="trans", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.bulk_custom_trans_risk, endpoint="bulk_trans"),
        ResourceRoute("POST", resource.risk.custom_auto_process, endpoint="auto_process", pk_field="risk_id"),
        ResourceRoute(
            "POST", resource.risk.force_revoke_auto_process, endpoint="force_revoke_auto_process", pk_field="risk_id"
        ),
        ResourceRoute("POST", resource.risk.retry_auto_process, endpoint="retry_auto_process", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.reopen_risk, endpoint="reopen", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.process_risk_ticket, endpoint="process_risk_ticket", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.risk_export, endpoint="export"),
        ResourceRoute("POST", resource.risk.risk_export_async, endpoint="export/async"),
        # 风险编辑
        ResourceRoute("PUT", resource.risk.update_risk, pk_field="risk_id"),
        # 风险简要列表（用于策略配置时选择风险单进行预览）
        ResourceRoute("GET", resource.risk.list_risk_brief, endpoint="brief", enable_paginate=True),
        ResourceRoute("POST", resource.risk.nl2_risk_filter, endpoint="nl2risk_filter"),
        ResourceRoute(
            "GET", resource.risk.list_nl2_risk_filter_log, endpoint="nl2risk_filter_log", enable_paginate=True
        ),
        # 风险二次确认
        ResourceRoute(
            "POST",
            resource.risk.list_pending_confirm_risk,
            endpoint="pending_confirm",
            decorators=[
                insert_permission_field(
                    actions=[ActionEnum.EDIT_RISK, ActionEnum.PROCESS_RISK],
                    data_field=lambda data: data["results"],
                    id_field=lambda risk: risk["risk_id"],
                )
            ],
        ),
        ResourceRoute("POST", resource.risk.confirm_risk, endpoint="confirm", pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.confirm_as_mis_report, endpoint="confirm_as_misreport", pk_field="risk_id"),
        # 批量确认风险
        ResourceRoute("POST", resource.risk.batch_confirm_risk, endpoint="batch_confirm"),
        # 批量确认为误报
        ResourceRoute("POST", resource.risk.batch_confirm_as_mis_report, endpoint="batch_confirm_as_misreport"),
        # 批量处理 · 弹窗预览 + 关单 + 转单 + 误报 + 处理套餐
        ResourceRoute("POST", resource.risk.batch_actions_preview, endpoint="batch_actions/preview"),
        ResourceRoute("POST", resource.risk.bulk_close_risk, endpoint="bulk_close"),
        ResourceRoute("POST", resource.risk.bulk_misreport, endpoint="bulk_misreport"),
        ResourceRoute("POST", resource.risk.bulk_unmisreport, endpoint="bulk_unmisreport"),
        ResourceRoute("POST", resource.risk.bulk_auto_process, endpoint="bulk_auto_process"),
        # 手动发送 BKSEC 工单（单条/批量共用）
        ResourceRoute("POST", resource.risk.bk_sec_dispatch, endpoint="bksec_dispatch"),
    ]


class RiskReportViewSet(ResourceViewSet):
    """
    风险报告管理

    提供风险报告的创建、编辑、生成等功能。
    路由前缀：/api/v1/risk_report/{risk_id}/
    """

    def get_permissions(self):
        # 所有报告相关操作都需要风险编辑权限
        if self.action not in ["task"]:
            return [InstanceActionPermission(actions=[ActionEnum.EDIT_RISK], resource_meta=ResourceEnum.RISK)]
        return []

    resource_routes = [
        # POST /api/v1/risk_report/{risk_id}/save/ -> 创建报告
        ResourceRoute("POST", resource.risk.create_risk_report, pk_field="risk_id", endpoint="save"),
        # PUT /api/v1/risk_report/{risk_id}/ -> 编辑报告
        ResourceRoute("PUT", resource.risk.update_risk_report, pk_field="risk_id"),
        # POST /api/v1/risk_report/{risk_id}/generate/ -> 生成报告
        ResourceRoute("POST", resource.risk.generate_risk_report, pk_field="risk_id", endpoint="generate"),
        # AI 智能体预览
        ResourceRoute("POST", resource.risk.ai_preview, pk_field="risk_id", endpoint="ai_preview"),
        # 查询任务结果 (task_id 通过查询参数传递: ?task_id=xxx)
        ResourceRoute("GET", resource.risk.get_task_result, endpoint="task"),
    ]


class RiskExperiencesViewSet(ResourceViewSet):
    def get_permissions(self):
        if self.action in ["retrieve"]:
            return [
                RiskViewPermission(actions=[ActionEnum.LIST_RISK], resource_meta=ResourceEnum.RISK, lookup_field="pk")
            ]
        if self.action in ["create"]:
            return [RiskTicketPermission()]
        return []

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_risk_experience, pk_field="risk_id"),
        ResourceRoute("POST", resource.risk.save_risk_experience),
    ]


class ProcessApplicationsViewSet(ResourceViewSet):
    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_scene_id_by_pa(self):
        """详情类流程应用接口优先使用 path 主键，再反查所属场景。"""
        pa_id = self.kwargs.get("pk")
        if not pa_id:
            return None
        scene_id = (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.PROCESS_APPLICATION,
                binding__resource_id=str(pa_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

        if self.action in {"update", "toggle"}:
            validate_request_permission_targets(self.request, id=pa_id, scene_id=scene_id)
        return scene_id

    def get_scene_id_for_pa_rules(self):
        """套餐规则列表的鉴权场景。

        场景套餐沿用自身绑定的场景。全局套餐没有场景实例，改用请求中的 scene_id，
        校验调用方在该场景下的规则查看权限。
        """
        scene_id = self.get_scene_id_by_pa()
        if scene_id is not None:
            return scene_id
        return self.get_scene_id()

    def get_permissions(self):
        # 执行记录（列表/详情）为只读审计流水，登录即可查看，不做场景实例级鉴权；
        # 数据范围由资源内部按风险授权（IAM + 本地授权）收敛，与风险列表同口径
        if self.action in ["execution_records", "execution_record_detail"]:
            return [IsAuthenticated()]
        if self.action in ["list"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_PA],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["update", "toggle"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_PA],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_by_pa,
                ),
            ]
        if self.action in ["create"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.CREATE_PA],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["rules"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_for_pa_rules,
                ),
            ]
        return []

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_process_applications, enable_paginate=True),
        ResourceRoute("GET", resource.risk.list_all_process_applications, endpoint="all"),
        ResourceRoute("POST", resource.risk.create_process_application),
        ResourceRoute("PUT", resource.risk.update_process_application, pk_field="id"),
        ResourceRoute("GET", resource.risk.list_rule_by_pa, pk_field="id", endpoint="rules", enable_paginate=True),
        ResourceRoute("PUT", resource.risk.toggle_process_application, pk_field="id", endpoint="toggle"),
        ResourceRoute("GET", resource.risk.approve_build_in_fields, endpoint="approve_build_in_fields"),
        ResourceRoute("GET", resource.risk.list_pa_execution_records, endpoint="execution_records"),
        ResourceRoute("GET", resource.risk.get_pa_execution_record_detail, endpoint="execution_record_detail"),
    ]


class RiskRulesViewSet(ResourceViewSet):
    def get_scene_id(self):
        return get_request_permission_value(self.request, "scene_id")

    def get_scene_id_by_rule(self):
        """兼容 rule_id/pk 两种主键名，并支持从路由参数中反查所属场景。"""
        rule_id = self.kwargs.get("pk")
        if not rule_id:
            return None
        scene_id = (
            ResourceBindingScene.objects.filter(
                scene__is_deleted=False,
                binding__resource_type=ResourceVisibilityType.RISK_RULE,
                binding__resource_id=str(rule_id),
            )
            .values_list("scene_id", flat=True)
            .first()
        )

        if self.action in {"update", "toggle", "destroy"}:
            validate_request_permission_targets(self.request, rule_id=rule_id, scene_id=scene_id)
        return scene_id

    def get_permissions(self):
        if self.action in ["list"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["risks"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.LIST_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_by_rule,
                )
            ]
        if self.action in ["create"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.CREATE_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["update", "toggle"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_by_rule,
                ),
            ]
        if self.action in ["set_priority_index"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id,
                ),
            ]
        if self.action in ["destroy"]:
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.DELETE_RULE],
                    resource_meta=ResourceEnum.SCENE,
                    get_instance_id=self.get_scene_id_by_rule,
                ),
            ]
        return []

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_risk_rule, enable_paginate=True),
        ResourceRoute("GET", resource.risk.list_all_risk_rule, endpoint="all"),
        ResourceRoute("POST", resource.risk.create_risk_rule),
        ResourceRoute("PUT", resource.risk.update_risk_rule, pk_field="rule_id"),
        ResourceRoute("DELETE", resource.risk.delete_risk_rule, pk_field="rule_id"),
        ResourceRoute(
            "GET", resource.risk.list_risk_by_rule, pk_field="rule_id", endpoint="risks", enable_paginate=True
        ),
        ResourceRoute("PUT", resource.risk.toggle_risk_rule, pk_field="rule_id", endpoint="toggle"),
        ResourceRoute("GET", resource.risk.list_risk_rule_operator, endpoint="operators"),
        ResourceRoute("PUT", resource.risk.batch_update_risk_rule_priority_index, endpoint="set_priority_index"),
        ResourceRoute("GET", resource.risk.list_event_fields_by_strategy, endpoint="event_fields"),
    ]


class AnalyseReportViewSet(ResourceViewSet):
    """
    风险AI分析报告管理

    路由前缀：/api/v1/analyse_report/
    """

    serializer_class = None  # 由各 ResourceRoute 提供
    lookup_field = "report_id"

    def get_queryset(self):
        from services.web.risk.models import AnalyseReport

        return AnalyseReport.objects.all()

    def get_permissions(self):
        if self.action in ["update", "destroy"]:
            return [IAMPermission(actions=[ActionEnum.EDIT_RISK])]
        return [IAMPermission(actions=[ActionEnum.LIST_RISK])]

    resource_routes = [
        # 场景列表
        ResourceRoute("GET", resource.risk.list_analyse_report_scenario, endpoint="scenarios"),
        # 生成报告（异步）
        ResourceRoute("POST", resource.risk.generate_analyse_report, endpoint="generate"),
        # 重试报告（异步）
        ResourceRoute("POST", resource.risk.retry_analyse_report, pk_field="report_id", endpoint="retry"),
        # 查询任务状态
        ResourceRoute("GET", resource.risk.get_analyse_report_task_result, endpoint="task"),
        # 历史报告列表（POST支持复杂搜索）
        ResourceRoute("POST", resource.risk.list_analyse_report, enable_paginate=True),
        # 报告详情
        ResourceRoute("GET", resource.risk.retrieve_analyse_report, pk_field="report_id"),
        # 编辑报告
        ResourceRoute("PUT", resource.risk.update_analyse_report, pk_field="report_id"),
        # 删除报告
        ResourceRoute("DELETE", resource.risk.delete_analyse_report, pk_field="report_id"),
        # 导出报告
        ResourceRoute("GET", resource.risk.export_analyse_report, pk_field="report_id", endpoint="export"),
        # 报告关联风险列表
        ResourceRoute(
            "GET", resource.risk.list_analyse_report_risk, pk_field="report_id", endpoint="risks", enable_paginate=True
        ),
        # 风险反查报告
        ResourceRoute("GET", resource.risk.list_analyse_report_by_risk, endpoint="by_risk"),
    ]


class BkSecViewSet(ResourceViewSet):
    """
    BKSEC 元数据查询（项目下拉 → 风险类型下拉）
    """

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_bk_sec_projects, endpoint="projects"),
    ]


class TicketViewSet(ResourceViewSet):
    """
    预览 / 测试发送 / 任务状态查询
    """

    resource_routes = [
        ResourceRoute("POST", resource.risk.preview_ticket, endpoint="preview"),
        ResourceRoute("POST", resource.risk.send_test_ticket, endpoint="test_send"),
        ResourceRoute("GET", resource.risk.get_task_status, endpoint="test_task_status"),
    ]

    def get_sample_risk_id(self):
        """预览和测试发送只认请求体里的 risk_id，与 POST Resource 取数一致。"""

        data = getattr(self.request, "data", None) or {}
        if not isinstance(data, dict):
            return None
        return data.get("risk_id")

    def get_sample_strategy_id(self):
        """样例风险单所属策略。与 get_sample_risk_id 使用同一个请求体 risk_id。"""

        return strategy_id_of_risk(self.get_sample_risk_id())

    def has_preview_config(self) -> bool:
        """策略页保存前预览会传未保存配置；手动发单预览只传 risk_id。"""

        data = getattr(self.request, "data", None) or {}
        return bool(isinstance(data, dict) and data.get("bksec_config"))

    def get_permissions(self):
        if self.action == "preview":
            if self.has_preview_config():
                # 策略页保存前预览：保持原有策略编辑 + 风险查看口径。
                return [
                    InstanceActionPermission(
                        actions=[ActionEnum.EDIT_STRATEGY],
                        resource_meta=ResourceEnum.STRATEGY,
                        get_instance_id=self.get_sample_strategy_id,
                    ),
                    RiskViewPermission(
                        actions=[ActionEnum.LIST_RISK],
                        resource_meta=ResourceEnum.RISK,
                        get_instance_id=self.get_sample_risk_id,
                    ),
                ]
            # 手动发单预览：只需要风险查看权限。
            return [
                RiskViewPermission(
                    actions=[ActionEnum.LIST_RISK],
                    resource_meta=ResourceEnum.RISK,
                    get_instance_id=self.get_sample_risk_id,
                ),
            ]
        if self.action == "test_send":
            return [
                InstanceActionPermission(
                    actions=[ActionEnum.EDIT_STRATEGY],
                    resource_meta=ResourceEnum.STRATEGY,
                    get_instance_id=self.get_sample_strategy_id,
                ),
                RiskViewPermission(
                    actions=[ActionEnum.LIST_RISK],
                    resource_meta=ResourceEnum.RISK,
                    get_instance_id=self.get_sample_risk_id,
                ),
            ]
        if self.action == "test_task_status":
            return [IsAuthenticated(), BkSecTestTaskStatusPermission()]


class RiskEventSubscriptionApigwViewSet(APIGWViewSet):
    resource_routes = [
        ResourceRoute("POST", resource.risk.query_risk_event_subscription, endpoint="subscription"),
    ]


class RiskEventSubscriptionAdminViewSet(ResourceViewSet):
    resource_routes = [
        ResourceRoute("POST", resource.risk.query_risk_event_subscription, endpoint="preview"),
    ]


class RiskWhitelistsViewSet(ResourceViewSet):
    """风险白名单。"""

    def get_instance_scene_id(self) -> str:
        # 列表/枚举/详情的场景管理权限统一在此校验，path 与 query 取同一份 scene_id
        return get_value_by_request_or_path(self.request, "scene_id")

    def get_permissions(self):
        if self.action in ["list", "contains_fields", "detail_info"]:
            # 平台管理员，或该场景管理员，任一即可
            return [
                AnyOfPermissions(
                    IAMPermission(actions=[ActionEnum.MANAGE_PLATFORM]),
                    InstanceActionPermission(
                        actions=[ActionEnum.MANAGE_SCENE],
                        resource_meta=ResourceEnum.SCENE,
                        get_instance_id=self.get_instance_scene_id,
                    ),
                )
            ]
        return []

    resource_routes = [
        ResourceRoute("GET", resource.risk.list_risk_whitelists),
        ResourceRoute("GET", resource.risk.list_whitelist_contains_fields, endpoint="contains_fields"),
        # endpoint 不能叫 "detail"：与 DRF 保留 initkwarg detail(bool) 同名，会被路由 as_view
        # 的 initkwargs={'detail': True} 覆盖成布尔，dispatch 取 self.get 时变成 True(request) 调用，必现 500
        # 批量详情：POST，ids 走 body，服务端只返回待审批 / 已驳回的单，权限仍按 body 的 scene_id 校验
        ResourceRoute("POST", resource.risk.retrieve_risk_whitelist, endpoint="detail_info"),
        ResourceRoute("POST", resource.risk.create_risk_whitelist),
        ResourceRoute("POST", resource.risk.batch_create_risk_whitelist, endpoint="batch"),
        # 审批预检：前端建单前查询当前用户能否立刻通过（场景管理员口径，平台管理员不算），只读无副作用不拦权限
        ResourceRoute("GET", resource.risk.whitelist_approve_preflight, endpoint="approve_preflight"),
        ResourceRoute("PUT", resource.risk.update_risk_whitelist, pk_field="id"),
        ResourceRoute("DELETE", resource.risk.delete_risk_whitelist, pk_field="id"),
        ResourceRoute("GET", resource.risk.list_whitelist_hit_records, pk_field="id", endpoint="hit_records"),
        ResourceRoute("GET", resource.risk.fetch_whitelist_hit_event, pk_field="id", endpoint="hit_events"),
        ResourceRoute("POST", resource.risk.approve_risk_whitelist, pk_field="id", endpoint="approve"),
        ResourceRoute("POST", resource.risk.reject_risk_whitelist, pk_field="id", endpoint="reject"),
        ResourceRoute("POST", resource.risk.enable_risk_whitelist, pk_field="id", endpoint="enable"),
        ResourceRoute("POST", resource.risk.disable_risk_whitelist, pk_field="id", endpoint="disable"),
        ResourceRoute("POST", resource.risk.renew_risk_whitelist, pk_field="id", endpoint="renew"),
    ]


class RiskWhitelistCallbackViewSet(APIGWViewSet):
    """
    ITSM 工单回调
        POST /api/v1/risk_whitelist_callback/callback/
    """

    resource_routes = [
        ResourceRoute("POST", resource.risk.risk_whitelist_callback, endpoint="callback"),
    ]


class RiskApproveCallbackViewSet(APIGWViewSet):
    """
    ITSM 审批回调
        POST /api/v1/risk_approve_callback/callback/
    """

    resource_routes = [
        ResourceRoute("POST", resource.risk.risk_approve_callback, endpoint="callback"),
    ]


class SopsTaskCallbackView(APIView):
    authentication_classes = []
    permission_classes = []

    def post(self, request, token):
        raw_payload = request.data
        payload = raw_payload if isinstance(raw_payload, dict) else {}
        task_id = str(payload.get("task_id") or "")
        raw_task_success = payload.get("task_success")
        task_success = raw_task_success if isinstance(raw_task_success, bool) else None
        callback_token = str(token or "")
        logger.info(
            "[TicketCallback] received, source=sops, token=%s, task_id=%s, payload_type=%s",
            callback_token[:8],
            task_id,
            type(raw_payload).__name__,
        )
        node = None
        if callback_token:
            node = TicketNode.objects.filter(action=AutoProcess.__name__, callback_token=callback_token).first()
            if node is not None and task_id and node.sops_task_id and node.sops_task_id != task_id:
                node = None
        if node is None:
            if is_callback_pending(callback_token):
                store_callback_retry(callback_token, {"task_id": task_id, "task_success": task_success})
                # 回调可能早于节点提交：落 retry 后再查一次；节点已可见则立即消费，否则保留给 on_commit flush。
                node = TicketNode.objects.filter(action=AutoProcess.__name__, callback_token=callback_token).first()
                if node is not None and task_id and node.sops_task_id and node.sops_task_id != task_id:
                    node = None
                if node is None:
                    logger.info("[TicketCallback] node not persisted yet, source=sops, task_id=%s", task_id)
                    return Response({"result": True, "handled": False})
                result = flush_pending_callback(callback_token, source="sops")
                if result is None:
                    result = dispatch_node_sync(node, source="sops", task_success=task_success)
                logger.info("[TicketCallback] node persisted before callback retry, source=sops, task_id=%s", task_id)
                return Response(result)
            logger.warning("[TicketCallback] node not found, source=sops, task_id=%s", task_id)
            return Response({"result": True, "handled": False})
        result = dispatch_node_sync(node, source="sops", task_success=task_success)
        logger.info(
            "[TicketCallback] handled, source=sops, node_id=%s, risk_id=%s, node_status=%s, handled=%s",
            node.id,
            node.risk_id,
            node.status,
            result.get("handled"),
        )
        return Response(result)
