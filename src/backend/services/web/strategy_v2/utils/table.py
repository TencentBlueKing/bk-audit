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

import abc
import re
from typing import List, Set

from bk_resource import api, resource
from blueapps.utils.logger import logger
from blueapps.utils.request_provider import get_request_username
from django.conf import settings
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.utils.module_loading import import_string

from api.bk_base.constants import AUTH_DIMENSION_BIZ, UserAuthActionEnum
from apps.meta.constants import ConfigLevelChoices, SpaceType
from apps.meta.models import GlobalMetaConfig, ResourceType, System
from apps.meta.resources import SystemListAllResource
from apps.meta.utils.fields import BKLOG_BUILD_IN_FIELDS, STANDARD_FIELDS
from services.web.analyze.utils import is_asset
from services.web.bkbase import clean as bkbase_clean
from services.web.bkbase import metadata as bkbase_metadata
from services.web.bkbase import permissions as bkbase_permissions
from services.web.bkbase import table_capabilities
from services.web.bkbase.common import get_bkbase_context, get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.common.constants import ScopeType
from services.web.databus.constants import COLLECTOR_PLUGIN_ID, SnapshotRunningStatus
from services.web.databus.models import CollectorPlugin, Snapshot
from services.web.strategy_v2.constants import (
    ALLOWED_OFFLINE_STORAGES,
    ALLOWED_REALTIME_STORAGES,
    BIZ_RT_TABLE_ALLOW_STORAGES,
    BKBASE_INTERNAL_FIELD,
    BKBaseProcessingType,
    ResultTableType,
    RuleAuditSourceType,
)
from services.web.strategy_v2.models import LinkTable


class TableHandler:
    def __new__(cls, table_type: str, *args, **kwargs) -> "TableHandler":
        # check child
        if cls.__name__ != TableHandler.__name__:
            return super().__new__(cls)
        # load control
        handler_path = "services.web.strategy_v2.utils.table.{}TableHandler".format(table_type)
        handler_class = import_string(handler_path)
        # init controller
        return handler_class(table_type=table_type, *args, **kwargs)

    def __init__(self, table_type: str, *args, **kwargs):
        self.table_type = table_type

    @abc.abstractmethod
    def list_tables(self) -> List[dict]:
        raise NotImplementedError()

    def format_result_tables(self, result_tables: List[dict]) -> List[dict]:
        """
        格式化RT,配置映射关系
        """

        # 获取所有的空间
        spaces = {
            s["id"]: {"label": "{}({})".format(s["name"], s["id"]), "value": s["id"], "children": []}
            for s in resource.meta.get_spaces_mine()
            if s["space_type_id"] == SpaceType.BIZ.value
        }
        for rt in result_tables:
            bk_biz_id = str(rt["bk_biz_id"])
            if bk_biz_id not in spaces:
                spaces[bk_biz_id] = {"label": bk_biz_id, "value": bk_biz_id, "children": []}
            spaces[bk_biz_id]["children"].append({"label": rt["result_table_name"], "value": rt["result_table_id"]})
        # 响应
        data = list(spaces.values())
        data.sort(key=lambda biz: (not bool(biz["children"]), int(biz["value"])))
        return data


_RAW_RT_ID = re.compile(r"[0-9]+_[A-Za-z0-9_]+")
# Raw 单页大小取上游上限：页数越少，expand 串行轮数越少；实测大页响应仍快。
RAW_PAGE_SIZE = 600


def list_raw_pages(read_page, namespaces):
    """按项目并发读取 Raw 全部分页：首屏拿页数，同池派生剩余页，缺页即失败。"""

    def read(task):
        namespace, page = task
        response = read_page(namespace, page)
        if not isinstance(response, dict) or type(response.get("pages_num")) is not int or response["pages_num"] < 0:
            raise BKBaseResourceMappingError(message="Invalid raw Dataset pages_num")
        return namespace, page, response["pages_num"], response

    def expand(result):
        namespace, page, pages_num, _ = result
        if page != 1:
            return []
        return [(namespace, next_page) for next_page in range(2, pages_num + 1)]

    results = bkbase_metadata.bounded_read_map(read, [(name, 1) for name in namespaces], expand=expand)
    pages = {name: {} for name in namespaces}
    for namespace, page, pages_num, response in results:
        if page in pages[namespace]:
            raise BKBaseResourceMappingError(message="Repeated raw Dataset page")
        pages[namespace][page] = (pages_num, response)
    batches = []
    for namespace in namespaces:
        found = pages[namespace]
        if 1 not in found:
            raise BKBaseResourceMappingError(message="Missing raw Dataset first page")
        expected = found[1][0]
        if expected == 0:
            batches.append([])
            continue
        if sorted(found) != list(range(1, expected + 1)):
            raise BKBaseResourceMappingError(message="Missing raw Dataset page")
        if any(pages_num != expected for pages_num, _ in found.values()):
            raise BKBaseResourceMappingError(message="Raw Dataset pages_num changed")
        batches.append([found[page][1] for page in range(1, expected + 1)])
    return batches


def _raw_tables(batch):
    """解析单个项目的 dataset_list_raw 响应；只保留可被保存链路核权的逻辑 RT ID。"""
    # dataset_list_raw 的行用 name/alias；dataset_name/dataset_alias 属于正式 dataset_list。
    if not isinstance(batch, dict) or not isinstance(batch.get("list"), list):
        raise BKBaseResourceMappingError(message="Invalid raw Dataset list response")
    tables = {}
    for row in batch["list"]:
        if not isinstance(row, dict):
            raise BKBaseResourceMappingError(message="Invalid raw Dataset row")
        # 不请求 permissions 时行里没有权限结果；带上权限结果则严格按 query=True 收敛。
        grant = row.get("permission_result") or row.get("permissions")
        if grant is not None and (not isinstance(grant, dict) or grant.get("query") is not True):
            continue
        rt_id = row.get("name") or row.get("dataset_name")
        # 保存链路 check_owner_result_tables 只接受标准逻辑 RT ID；混入其他名称时不能进入候选。
        if not isinstance(rt_id, str) or not _RAW_RT_ID.fullmatch(rt_id):
            continue
        alias = row.get("alias") or row.get("dataset_alias")
        tables.setdefault(rt_id, alias if isinstance(alias, str) and alias else rt_id)
    return tables


def list_v4_raw_tables(context, projects, request):
    """按项目英文名分页读取 V4 原始数据集，沿用列表读预算，按逻辑 ID 去重。"""

    # 个人接口同样带 permissions，和平台路径语义一致：只保留 query=True 的行。
    def read_page(namespace, page):
        return api.bk_base_v4.user_dataset_list_raw(
            tenant=context["tenant"],
            namespace=namespace,
            page=page,
            page_size=RAW_PAGE_SIZE,
            permissions=["query"],
            _request=request,
        )

    tables = {}
    for pages in list_raw_pages(read_page, projects):
        for batch in pages:
            for rt_id, alias in _raw_tables(batch).items():
                tables.setdefault(rt_id, alias)
    return [{"result_table_id": rt_id, "result_table_name": alias} for rt_id, alias in sorted(tables.items())]


def list_platform_raw_tables(context, namespace):
    """按平台身份分页读取单个项目的可查询数据集，沿用列表读预算。"""
    # 带 permissions 才能按 query=True 收敛，与正式 dataset_list 的 _queryable_tables 语义一致。
    def read_page(ns, page):
        return api.bk_base_v4.dataset_list_raw(
            tenant=context["tenant"], namespace=ns, page=page, page_size=RAW_PAGE_SIZE, permissions=["query"]
        )

    tables = {}
    for pages in list_raw_pages(read_page, [namespace]):
        for batch in pages:
            for rt_id, alias in _raw_tables(batch).items():
                tables[rt_id] = alias
    return [
        {
            "result_table_id": rt_id,
            "result_table_name": alias,
            "bk_biz_id": int(rt_id.split("_", 1)[0]),
        }
        for rt_id, alias in sorted(tables.items())
    ]


def v4_projects(context, *, namespace=None):
    """取当前用户项目目录；显式项目名必须先核权，再作为 dataset_list_raw 的路径参数。"""
    request = bkbase_permissions.require_user(context)
    projects = bkbase_permissions.list_user_projects(context=context)
    if namespace is not None:
        if namespace not in projects:
            raise PermissionDenied("BKBase project is not accessible to the authenticated user")
        projects = [namespace]
    return projects, request


@bkbase_metadata.list_read_scope()
def list_scoped_v4_tables(
    *, table_type, namespace, bkbase_namespace=None, result_table_ids=None, scene_id=None, skip_missing=False
):
    """单项目或有限ID读取共用能力和预算；场景候选可跳过缺失表，已选回显默认严格。"""
    if get_bkbase_version() != BKBaseVersion.V4 or table_type not in ("BizRt", "BuildIn", "MineBizRt"):
        raise BKBaseResourceMappingError(message="Unsupported scoped BKBase table type or version")
    if table_type == "MineBizRt":
        context = get_bkbase_context(user=bkbase_permissions.get_request_username() or "")
        projects, request = v4_projects(context, namespace=bkbase_namespace)
        return list_v4_raw_tables(context, projects, request) if projects else []
    context = {**get_bkbase_context(), "rt_namespaces": {}}
    tables = (
        list_platform_raw_tables(context, bkbase_namespace)
        if bkbase_namespace is not None
        else bkbase_permissions.list_queryable_result_tables(
            result_table_ids or [], context=context, skip_missing=skip_missing
        )
    )
    if scene_id:
        from services.web.scene.data_filter import SceneDataFilter

        allowed = set(SceneDataFilter.get_table_ids(scene_id))
        tables = [rt for rt in tables if rt["result_table_id"] in allowed]
    if table_type == "BizRt":
        excluded = BizRtTableHandler(table_type, namespace).get_exclude_rt_ids()
        tables = [rt for rt in tables if rt["result_table_id"] not in excluded]
    candidates = bkbase_metadata.get_result_tables_with_capabilities(
        [rt["result_table_id"] for rt in tables],
        context=context,
        allow_unavailable=bkbase_namespace is not None,
        skip_missing=skip_missing,
    )
    return [
        rt
        for rt, capability in candidates
        if (
            table_capabilities.asset_status(capability) is True
            if table_type == "BuildIn"
            else any(
                table_capabilities.source_node_type(capability, mode) is not None
                for mode in (RuleAuditSourceType.REALTIME, RuleAuditSourceType.BATCH)
            )
        )
    ]


class EventLogTableHandler(TableHandler):
    def __init__(self, table_type: str, namespace: str, scene_id: str = None):
        super().__init__(table_type)
        self.namespace = namespace
        self.scene_id = scene_id

    def list_tables(self) -> List[dict]:
        # 检查场景是否有授权系统
        # 场景视角（携带 scene_id）：查该场景授权系统；平台视角（全局策略，无 scene_id）：查全部系统
        try:
            if self.scene_id:
                authorized_systems = SystemListAllResource().request(
                    namespace=settings.DEFAULT_NAMESPACE,
                    scope_type=ScopeType.SCENE,
                    scope_id=self.scene_id,
                )
            else:
                authorized_systems = System.objects.all()
            # 如果没有授权系统，返回空列表
            if not authorized_systems:
                return []
        except Exception as e:
            logger.error("[EventLogTableHandler] Error checking scene authorization systems: %s", e)
            # 如果检查失败，抛出异常
            raise Exception(f"检查场景授权系统失败: {str(e)}")

        plugin = CollectorPlugin.get_namespace_collector(self.namespace)
        return [{"label": plugin.collector_plugin_name, "value": plugin.result_table_id}]


class BuildInTableHandler(TableHandler):
    def __init__(self, table_type: str, namespace: str, *args, **kwargs):
        super().__init__(table_type)
        self.namespace = namespace

    def list_tables(self) -> List[dict]:
        # 获取系统列表
        systems = {
            s.system_id: {"label": "{}({})".format(s.name, s.system_id), "value": s.system_id, "children": []}
            for s in System.objects.filter(namespace=self.namespace)
        }
        # 获取所有的快照
        snapshots = Snapshot.objects.filter(bkbase_table_id__isnull=False, status=SnapshotRunningStatus.RUNNING.value)
        # 获取所有的资源类型
        q = Q()
        for snapshot in snapshots:
            q |= Q(system_id=snapshot.system_id, resource_type_id=snapshot.resource_type_id)
        resource_types = {
            "{}.{}".format(r.system_id, r.resource_type_id): r.name for r in ResourceType.objects.filter(q)
        }
        # 映射到系统
        for snapshot in snapshots:
            systems[snapshot.system_id]["children"].append(
                {
                    "label": resource_types.get(
                        "{}.{}".format(snapshot.system_id, snapshot.resource_type_id), snapshot.resource_type_id
                    ),
                    "value": snapshot.bkbase_table_id,
                }
            )
        # 响应
        data = list(systems.values())
        data.sort(key=lambda system: (not bool(system["children"]), system["value"]))
        return data


class BizAssetTableHandler(TableHandler):
    def list_tables(self) -> List[dict]:
        if get_bkbase_version() == BKBaseVersion.V4:
            with bkbase_metadata.list_read_scope():
                tables = bkbase_permissions.get_project_data(project_id=settings.BKBASE_PROJECT_ID, extra_fields=True)
                candidates = bkbase_metadata.get_result_tables_with_capabilities(
                    [rt["result_table_id"] for rt in tables]
                )
                return self.format_result_tables(
                    [rt for rt, capability in candidates if table_capabilities.asset_status(capability) is True]
                )
        # 获取所有的RT
        result_table_ids = [
            r["result_table_id"]
            for r in bkbase_permissions.get_project_data(project_id=settings.BKBASE_PROJECT_ID, extra_fields=True)
        ]
        request_params = []
        batch_size = 50
        for i in range(0, len(result_table_ids), batch_size):
            # fmt: off
            request_params.append({"result_table_ids": result_table_ids[i: i + batch_size]})
        # 获取RT信息
        result_tables = []
        for rts in bkbase_metadata.get_result_tables_bulk(request_params):
            result_tables.extend(
                rt
                for rt in rts
                if rt
                and (
                    rt["processing_type"] == BKBaseProcessingType.CDC
                    or rt.get("result_table_type") == ResultTableType.STATIC
                )
            )
        return self.format_result_tables(result_tables)


class BizRtTableHandler(TableHandler):
    """
    获取业务下 RT 数据(排除日志和资产)
    """

    def __init__(self, table_type: str, namespace: str, *args, **kwargs):
        super().__init__(table_type)
        self.namespace = namespace

    def get_exclude_rt_ids(self) -> Set[str]:
        """
        获取需要排除的 rt
        """

        # 资产 rt
        exclude_rt_ids = set(
            list(
                Snapshot.objects.filter(
                    bkbase_table_id__isnull=False, status=SnapshotRunningStatus.RUNNING.value
                ).values_list("bkbase_table_id", flat=True)
            )
        )
        # 日志 rt
        log_rt_id = CollectorPlugin.build_collector_rt(namespace=self.namespace)
        exclude_rt_ids.add(log_rt_id)
        return exclude_rt_ids

    def list_tables(self) -> List[dict]:
        exclude_rt_ids = self.get_exclude_rt_ids()
        if get_bkbase_version() == BKBaseVersion.V4:
            with bkbase_metadata.list_read_scope():
                tables = [
                    rt
                    for rt in bkbase_permissions.get_project_data(
                        project_id=settings.BKBASE_PROJECT_ID, extra_fields=True, related=["storages"]
                    )
                    if rt["result_table_id"] not in exclude_rt_ids
                ]
                candidates = bkbase_metadata.get_result_tables_with_capabilities(
                    [rt["result_table_id"] for rt in tables]
                )
                return self.format_result_tables(
                    [
                        rt
                        for rt, capability in candidates
                        if any(
                            table_capabilities.source_node_type(capability, mode) is not None
                            for mode in (RuleAuditSourceType.REALTIME, RuleAuditSourceType.BATCH)
                        )
                    ]
                )
        # 获取业务下的RT
        result_table_ids = [
            r["result_table_id"]
            for r in bkbase_permissions.get_project_data(
                project_id=settings.BKBASE_PROJECT_ID, extra_fields=True, related=["storages"]
            )
            if r["result_table_id"] not in exclude_rt_ids
        ]
        request_params = []
        batch_size = 50
        for i in range(0, len(result_table_ids), batch_size):
            # fmt: off
            request_params.append({"result_table_ids": result_table_ids[i: i + batch_size], "related": ["storages"]})

        # 获取RT信息,过滤掉不包含指定存储的 RT
        result_tables = []
        for rts in bkbase_metadata.get_result_tables_bulk(request_params):
            result_tables.extend(
                rt for rt in rts if rt and (rt.get("storages", {}).keys() & BIZ_RT_TABLE_ALLOW_STORAGES)
            )
        return self.format_result_tables(result_tables)


class MineBizRtTableHandler(TableHandler):
    """
    获取个人有权限的结果表
    """

    def __init__(self, table_type: str, *args, **kwargs):
        super().__init__(table_type)
        self.bk_biz_id = kwargs.get("bk_biz_id")
        self.bkbase_namespace = kwargs.get("bkbase_namespace")
        self.bk_username = get_request_username() or ""

    @bkbase_metadata.list_read_scope()
    def list_v4_tables(self) -> List[dict]:
        """先取个人项目，再按项目英文名用 dataset_list_raw 读取，一级返回结果表。"""
        context = get_bkbase_context(user=self.bk_username)
        projects, request = v4_projects(context, namespace=self.bkbase_namespace)
        if not projects:
            return []
        return [
            {"label": row["result_table_name"], "value": row["result_table_id"]}
            for row in list_v4_raw_tables(context, projects, request)
        ]

    def list_v3_tables(self) -> List[dict]:
        """保留 V3 原有业务目录与按业务取表协议，失败时按旧行为返回空列表。"""
        try:
            # V3 沿用旧协议：先校验业务列表，再按是否指定业务返回目录或结果表。
            biz_list_result = bkbase_permissions.get_bizs_list(
                bk_username=self.bk_username, action_id=UserAuthActionEnum.RT_QUERY, dimension=AUTH_DIMENSION_BIZ
            )
            if not isinstance(biz_list_result, list):
                return []

            # 如果指定了业务 ID，只返回该业务下的结果表
            if self.bk_biz_id:
                request_params = {
                    "bk_username": self.bk_username,
                    "action_id": UserAuthActionEnum.RT_QUERY.value,
                    "bk_biz_id": self.bk_biz_id,
                }
                result_tables = bkbase_permissions.get_mine_result_tables(request_params)
                result_tables = (
                    result_tables
                    if isinstance(result_tables, list)
                    else result_tables.get("data", [])
                    if isinstance(result_tables, dict)
                    else []
                )
                return [
                    {
                        "label": rt.get("result_table_name", ""),
                        "value": rt.get("result_table_id", ""),
                    }
                    for rt in result_tables
                    if rt.get("result_table_id")
                ]

            # 不传 bk_biz_id，只返回业务列表
            biz_trees = []
            for biz in biz_list_result:
                biz_id = biz.get("bk_biz_id")
                biz_name = biz.get("bk_biz_name", "")
                biz_node = {"label": "{}({})".format(biz_name, biz_id), "value": str(biz_id)}
                biz_trees.append(biz_node)

            # 按业务 ID 排序
            biz_trees.sort(key=lambda x: int(x["value"]) if x["value"].isdigit() else 0)
            return biz_trees
        except BKBaseResourceMappingError:
            raise
        except Exception as e:
            logger.error("[ListTables] 获取业务列表失败: %s", e)
            return []

    def list_tables(self) -> List[dict]:
        """V4 走项目原始数据集，V3 保留业务目录及按业务取表协议。"""
        if get_bkbase_version() == BKBaseVersion.V4:
            return self.list_v4_tables()
        return self.list_v3_tables()


class RuleAuditSourceTypeChecker:
    def __init__(self, namespace: str):
        self.namespace = namespace

    def link_table_support_source_types(self, link_table: LinkTable) -> List[RuleAuditSourceType]:
        """
        判断联表是否支持某种调度类型
        1. 实时计算：必须是日志作为实时流水表，其余都是资产作为离线维表；例如：一个日志与其他资产维表关联
        2. 离线计算：全部都是资产作为离线维表，或者可以加上日志作为离线流水表；例如：一个日志和其他资产维表关联或者多个资产维表关联
        """

        if get_bkbase_version() == BKBaseVersion.V4:
            collector_log_rt = CollectorPlugin.build_collector_rt(namespace=self.namespace)
            rt_ids = list(link_table.rt_ids)
            if not rt_ids:
                return []
            capabilities = {rt_id: bkbase_metadata.get_source_capabilities(rt_id) for rt_id in rt_ids}
            supported = []
            for mode in (RuleAuditSourceType.REALTIME, RuleAuditSourceType.BATCH):
                if mode == RuleAuditSourceType.REALTIME and collector_log_rt not in rt_ids:
                    continue
                if all(
                    table_capabilities.source_node_type(capabilities[rt_id], mode, asset=rt_id != collector_log_rt)
                    is not None
                    for rt_id in rt_ids
                ):
                    supported.append(mode)
            return supported
        support_source_types = []
        collector_log_rt = CollectorPlugin.build_collector_rt(namespace=self.namespace)
        rt_ids = link_table.rt_ids.copy()
        # 如果有日志表则可以作为实时任务
        if collector_log_rt in rt_ids:
            rt_ids.remove(collector_log_rt)
            support_source_types.append(RuleAuditSourceType.REALTIME)
        # 需要确保其他 rt 必须为维表
        rts = bkbase_metadata.get_result_tables(result_table_ids=rt_ids, related=["storages"])
        if len(rts) != len(rt_ids):
            return []
        for rt in rts:
            if not is_asset(rt):
                return []
        support_source_types.append(RuleAuditSourceType.BATCH)
        return support_source_types

    def rt_support_source_types(self, rt_id: str) -> List[RuleAuditSourceType]:
        """
        判断 rt 是否支持某种调度类型
        1. 实时计算：rt 入 kafka；例如：实时的日志，资产或其他数据
        2. 离线计算：入 HDFS 作为离线流水表，资产作为离线维表；例如：日志，资产，以及入 HDFS 存储的其他数据
        """

        if get_bkbase_version() == BKBaseVersion.V4:
            capability = bkbase_metadata.get_source_capabilities(rt_id)
            return [
                mode
                for mode in (RuleAuditSourceType.REALTIME, RuleAuditSourceType.BATCH)
                if table_capabilities.source_node_type(capability, mode) is not None
            ]
        support_source_types = []
        rt = bkbase_metadata.get_result_table(result_table_id=rt_id, related=["storages"])
        storage = set(rt.get("storages", {}).keys())
        # 实时计算中：kafka 可作为实时流水表
        if ALLOWED_REALTIME_STORAGES & storage:
            support_source_types.append(RuleAuditSourceType.REALTIME)
        # 离线计算中：HDFS 可作为离线流水表；资产表可作为离线维表
        if ALLOWED_OFFLINE_STORAGES & storage or is_asset(rt):
            support_source_types.append(RuleAuditSourceType.BATCH)
        return support_source_types


def enhance_rt_fields(fields, result_table_id):
    """在原始BKBase RT Field信息基础上，添加审计侧的附加信息。"""
    result = [
        {
            "label": "{}".format(field["field_alias"] or field["field_name"]),
            "alias": field["field_alias"] or field["field_name"],
            "value": field["field_name"],
            "field_type": field["field_type"],
            "spec_field_type": field["field_type"],
            "property": {},
        }
        for field in fields
        if field["field_name"] not in BKBASE_INTERNAL_FIELD
    ]
    collector_plugin_id = GlobalMetaConfig.get(
        config_key=COLLECTOR_PLUGIN_ID,
        config_level=ConfigLevelChoices.NAMESPACE.value,
        instance_key='default',
        default=None,
    )
    if collector_plugin_id:
        plugin = CollectorPlugin.objects.get(collector_plugin_id=collector_plugin_id)
        if result_table_id == bkbase_clean.result_table_id(plugin, require_ready=False):
            standard_fields = {field.field_name: field for field in STANDARD_FIELDS + BKLOG_BUILD_IN_FIELDS}
            for field in result:
                if field["value"] in standard_fields:
                    field["spec_field_type"] = standard_fields[field["value"]].property.get(
                        "spec_field_type", standard_fields[field["value"]].field_type
                    )
                    field['property'] = enhance_property(standard_fields[field["value"]].property)
    return result


def enhance_property(property_data):
    """增强属性处理，将sub_keys信息转换成与字段一致的格式"""
    if not property_data:
        return {}

    enhanced_property = {}

    if "sub_keys" in property_data:
        enhanced_property["sub_keys"] = [
            {
                "label": "{}".format(subkey["field_alias"] or subkey["field_name"]),
                "alias": subkey["field_alias"] or subkey["field_name"],
                "value": subkey["field_name"],
                "field_type": subkey["field_type"],
                "spec_field_type": subkey["field_type"],
                "property": enhance_property(subkey["property"]),  # 递归处理嵌套的property
            }
            for subkey in property_data["sub_keys"]
        ]

    # 处理其他属性字段
    for key, value in property_data.items():
        if key != "sub_keys":
            enhanced_property[key] = value

    return enhanced_property
