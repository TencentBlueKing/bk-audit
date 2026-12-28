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
either express or implied. See the License for the specific language governing
permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.

F1 字段上下文服务（SYSTEM_SELECTION 消息核心组件）

字段清单与现有检索白名单（COLLECT_SEARCH_CONFIG）同源全量，三层构建：
- L0 兜底：COLLECT_SEARCH_CONFIG 全量字段元数据
- L1 人工：GlobalMetaConfig（ai_assistant_field_meta）覆盖/新增，运行时写入立即生效
- L2 采样：Doris 最新 N 条采样——最新一条回填 sample_value，多条融合发现拓展字段

nl_name 规则（D-G）：通用字段缺省 = display_name；拓展字段缺省 = extend.{display_name}。
sample_value 给原始查询值（0/-1），不给展示值（"成功(0)"），防止 AI 照抄展示值构造查询；
sample_value_display 为展示映射值（枚举字段 options id → name），仅前端渲染用，不进 AI prompt。
"""

import json
from datetime import timedelta
from typing import Dict, List, Optional, Tuple

from bk_resource import resource
from blueapps.utils.logger import logger
from django.conf import settings
from django.utils import timezone

from api.bk_base.constants import StorageType
from apps.meta.models import GlobalMetaConfig
from apps.meta.permissions import SearchLogPermission
from services.web.bkbase import query as bkbase_query
from services.web.databus.models import CollectorPlugin
from services.web.query.ai_assistant.constants import (
    AI_ASSISTANT_FIELD_DISPLAY_OVERRIDES,
    AI_ASSISTANT_FIELD_META_CONFIG_KEY,
    AI_ASSISTANT_FIELD_SAMPLE_ENABLED,
    AI_ASSISTANT_FIELD_SAMPLE_ROWS,
    EXTENSION_FIELD_DEFAULT_OPERATORS,
    EXTENSION_NL_NAME_PREFIX,
    FIELD_SAMPLE_LOOKBACK_DAYS,
)
from services.web.query.ai_assistant.exceptions import AIPermissionDeniedError
from services.web.query.ai_assistant.schemas import (
    SelectionFieldMeta,
    SelectionFieldOption,
    SelectionSystem,
    SystemSelectionInput,
    SystemSelectionOutput,
)
from services.web.query.constants import (
    COLLECT_SEARCH_CONFIG,
    DEFAULT_COLLECTOR_SORT_LIST,
    DEFAULT_TIMEDELTA,
)
from services.web.query.serializers import CollectorSearchAllReqSerializer
from services.web.query.utils.doris import DorisQuerySQLBuilder
from services.web.query.utils.field_map import FieldMapHandler
from services.web.query.utils.search_config import (
    FieldSearchConfig,
    QueryConditionOperator,
)


class FieldContextService:
    """F1 字段上下文服务"""

    @classmethod
    def build_selection(cls, namespace: str, system_ids: List[str], username: str) -> SystemSelectionOutput:
        """
        SYSTEM_SELECTION 消息主入口。

        :param namespace: 命名空间
        :param system_ids: 用户选择的系统（一期限 1 个）
        :param username: 操作人（显式传入，不依赖请求上下文）
        :return: SystemSelectionOutput
        :raises AIPermissionDeniedError: 所选系统均无检索权限
        """
        payload = SystemSelectionInput(system_ids=system_ids)

        # ① 权限过滤：无权限系统静默剔除（与检索页 _build_system_conditions 语义一致）
        allowed_ids = [
            system_id
            for system_id in payload.system_ids
            if SearchLogPermission.has_system_search_permission(system_id, username)
        ]
        if not allowed_ids:
            raise AIPermissionDeniedError(
                extra={"system_ids": payload.system_ids, "username": username},
            )

        return cls._build_context(namespace=namespace, system_ids=allowed_ids)

    @classmethod
    def build_common_fields(cls, namespace: str) -> List[SelectionFieldMeta]:
        """构建所有系统共享的标准字段目录，不读取系统详情或日志样例。

        系统级 L1 覆盖、拓展字段和样例只属于当前或最终目标系统，不能在
        授权候选维度展开。枚举值仍与检索页 field_map 保持同源。
        """

        options_map = cls._load_enum_options(namespace)
        return [
            cls._to_standard_field(cfg, {}, options_map.get(cfg.field.field_name))
            for cfg in COLLECT_SEARCH_CONFIG.field_configs
        ]

    @classmethod
    def _build_context(cls, namespace: str, system_ids: List[str]) -> SystemSelectionOutput:
        """批量加载公共依赖后构造各系统字段快照。"""

        system_map = cls._load_system_map(namespace, system_ids)
        all_system_configs = GlobalMetaConfig.get(config_key=AI_ASSISTANT_FIELD_META_CONFIG_KEY, default={}).get(
            "systems", {}
        )
        options_map = cls._load_enum_options(namespace)
        systems = [
            cls._build_system(
                namespace=namespace,
                system_id=system_id,
                system=system_map.get(system_id, {}),
                sys_cfg=all_system_configs.get(system_id, {}),
                options_map=options_map,
            )
            for system_id in system_ids
        ]
        return SystemSelectionOutput(systems=systems)

    # ------------------------------------------------------------------
    # 系统信息
    # ------------------------------------------------------------------

    @classmethod
    def _load_system_map(cls, namespace: str, system_ids: List[str]) -> Dict[str, dict]:
        systems = resource.meta.system_list(namespace=namespace)
        return {system["system_id"]: system for system in systems if system["system_id"] in system_ids}

    # ------------------------------------------------------------------
    # 字段清单（L0 + L1 + L2）
    # ------------------------------------------------------------------

    @classmethod
    def _build_system(
        cls,
        namespace: str,
        system_id: str,
        system: dict,
        sys_cfg: dict,
        options_map: Dict[str, List[dict]],
    ) -> SelectionSystem:
        """使用已批量加载的公共配置构造单个系统字段快照。"""

        # L0 + L1：通用字段（白名单同源全量）；枚举字段 options 与日志检索页 field_map 同源
        field_overrides = sys_cfg.get("fields", {})
        standard_fields = [
            cls._to_standard_field(
                cfg, field_overrides.get(cfg.field.field_name, {}), options_map.get(cfg.field.field_name)
            )
            for cfg in COLLECT_SEARCH_CONFIG.field_configs
        ]

        # L2：采样回填 sample_value（原始查询值）+ 多行融合发现拓展字段（默认开启，可配置关闭）
        sample_rows = cls._sample_system_logs(namespace, system_id)
        extension_fields = []
        if sample_rows:
            cls._fill_sample_values(standard_fields, field_overrides, sample_rows[0])
            extension_fields = cls._discover_extension_fields(system_id, sample_rows)

        # L1：人工配置的拓展字段（L2 关闭时的唯一来源；与 L2 结果按 (raw_name, keys) 去重合并）
        extension_fields = cls._merge_extension_fields(extension_fields, cls._l1_extension_fields(system_id, sys_cfg))

        # 枚举字段 sample_value 展示映射回填（sample_value 确定后统一计算，前端渲染用）
        cls._fill_sample_display_values(standard_fields)
        cls._fill_sample_display_values(extension_fields)

        return SelectionSystem(
            system_id=system_id,
            name=system.get("name", ""),
            description=system.get("description", ""),
            standard_fields=standard_fields,
            extension_fields=extension_fields,
        )

    @staticmethod
    def _load_enum_options(namespace: str) -> Dict[str, List[dict]]:
        """复用日志检索页的枚举展示；选项不限制可输入的实际过滤值。"""
        return FieldMapHandler(
            fields=[cfg.field.field_name for cfg in COLLECT_SEARCH_CONFIG.field_configs],
            timedelta=DEFAULT_TIMEDELTA,
            namespace=namespace,
        ).field_map

    @staticmethod
    def _to_standard_field(
        cfg: FieldSearchConfig, override: dict, options: Optional[List[dict]] = None
    ) -> SelectionFieldMeta:
        """L0 兜底 + L1 覆盖（nl_name / description / sample_value）；枚举字段附 options"""
        # alias_name 均为字段名本身，中文显示名取 description
        display_name = AI_ASSISTANT_FIELD_DISPLAY_OVERRIDES.get(
            cfg.field.field_name,
            str(cfg.field.description or cfg.field.alias_name or cfg.field.field_name),
        )
        return SelectionFieldMeta(
            raw_name=cfg.field.field_name,
            keys=[],
            field_type=cfg.field.field_type,
            display_name=display_name,
            nl_name=override.get("nl_name") or display_name,
            description=override.get("description") or str(cfg.field.description or ""),
            allow_operators=[operator.value for operator in cfg.allow_operators],
            sample_value=override.get("sample_value"),
            options=[SelectionFieldOption(**item) for item in options] if options else None,
        )

    @staticmethod
    def _to_extension_field(system_id: str, raw_name: str, keys: List[str], override: dict) -> SelectionFieldMeta:
        """拓展字段（L2 发现或 L1 配置共用）；nl_name 缺省带 extend. 前缀（D-G）"""
        display_name = override.get("display_name") or (keys[-1] if keys else raw_name)
        return SelectionFieldMeta(
            raw_name=raw_name,
            keys=keys,
            # 一期拓展字段恒按 string 处理（协议待冻结 #6）
            field_type="string",
            display_name=display_name,
            nl_name=override.get("nl_name") or f"{EXTENSION_NL_NAME_PREFIX}{display_name}",
            description=override.get("description", ""),
            # 一期拓展字段恒按 string 处理（协议待冻结 #6），给出通用操作符
            allow_operators=override.get("allow_operators") or list(EXTENSION_FIELD_DEFAULT_OPERATORS),
            sample_value=override.get("sample_value"),
            system_id=system_id,
        )

    # ------------------------------------------------------------------
    # L2 采样（默认开启，可配置关闭）
    # ------------------------------------------------------------------

    @classmethod
    def _sample_system_logs(cls, namespace: str, system_id: str) -> List[dict]:
        """
        Doris 采样「最新 N 条」日志（按 dtEventTimeStamp 倒序）。

        standard_fields 的 sample_value 取自最新一条（产品口径不变）；
        其余样本用于融合发现更多拓展字段（单条日志的拓展子键覆盖不全）。
        时间窗口仅用于分区裁剪与性能兜底。
        系统级采样：调用前已做 has_system_search_permission 过滤，不走权限 Mixin。
        """
        if not getattr(settings, "AI_ASSISTANT_FIELD_SAMPLE_ENABLED", AI_ASSISTANT_FIELD_SAMPLE_ENABLED):
            return []
        try:
            table = CollectorPlugin.build_collector_rt(namespace)
            end_time = timezone.now()
            start_time = end_time - timedelta(days=FIELD_SAMPLE_LOOKBACK_DAYS)
            conditions = CollectorSearchAllReqSerializer._build_time_conditions(
                {"start_time": start_time.isoformat(), "end_time": end_time.isoformat()}
            )
            conditions.append(
                {
                    "field": {"raw_name": "system_id", "field_type": "string", "keys": []},
                    "operator": QueryConditionOperator.EQ.value,
                    "filters": [system_id],
                }
            )
            sql_builder = DorisQuerySQLBuilder(
                table=table,
                conditions=conditions,
                sort_list=DEFAULT_COLLECTOR_SORT_LIST,
                page=1,
                page_size=getattr(settings, "AI_ASSISTANT_FIELD_SAMPLE_ROWS", AI_ASSISTANT_FIELD_SAMPLE_ROWS),
            )
            records = bkbase_query.query_sync(
                sql=sql_builder.build_data_sql(),
                prefer_storage=StorageType.DORIS.value,
                scene="ai_field_sample",
            )
            return records.get("list") or []
        except Exception as err:  # noqa: BLE001
            # 采样失败不阻断主流程，退化为 sample_value=None
            logger.warning(f"[FieldContextService] sample system log failed: {system_id}, err: {err}")
            return []

    @classmethod
    def _fill_sample_values(cls, standard_fields: List[SelectionFieldMeta], field_overrides: dict, row: dict) -> None:
        """采样值回填（原始查询值，取最新一条）；L1 人工配置的 sample_value 优先"""
        for item in standard_fields:
            if item.raw_name in field_overrides and "sample_value" in field_overrides[item.raw_name]:
                continue
            value = row.get(item.raw_name, row.get(item.raw_name.lower()))
            if value is not None:
                item.sample_value = value

    @staticmethod
    def _fill_sample_display_values(fields: List[SelectionFieldMeta]) -> None:
        """枚举字段回填 sample_value 的展示映射值（options 按 id 匹配 name，前端渲染用）。

        sample_value 保持原始查询值（AI 构造 filters 的形态参照，防照抄展示值"成功(0)"）；
        展示映射仅供前端渲染（原始值 0/-1 对用户不友好），条件组装序列化时排除。
        非枚举字段（options 为空，含全部拓展字段）不产出；采样值不在枚举 options 内时
        透出原始值字符串兜底（脏数据/枚举未同步不至于空白）。
        """
        for item in fields:
            if item.sample_value is None or not item.options:
                continue
            raw_value = str(item.sample_value)
            for option in item.options:
                if option.id == raw_value:
                    item.sample_value_display = option.name
                    break
            else:
                item.sample_value_display = raw_value

    # L2 自动发现的容器范围：仅拓展数据（extend_data）——产品语义"拓展字段"专指
    # extend_data 下钻；instance_data（实例当前内容）等其余 is_json 容器的子键
    # 不属于拓展字段（曾把风险事件的实例子键全量捞出污染字段清单）
    EXTENSION_DISCOVERY_CONTAINER = "extend_data"

    @classmethod
    def _discover_extension_fields(cls, system_id: str, rows: List[dict]) -> List[SelectionFieldMeta]:
        """从拓展数据（extend_data）容器发现第一层子键（多行融合，跳过白名单已声明的 sub_keys）

        仅发现 extend_data 容器（产品语义"拓展字段"专指拓展数据下钻）；其余 is_json
        容器（instance_data 实例当前内容等）的子键不进 AI 拓展字段清单——需要下钻
        时由 L1 人工配置显式声明。
        rows 按时间倒序：同一 (容器, 子键) 保留最新一行的采样值，多行并集提升拓展字段覆盖率。
        """
        discovered: Dict[Tuple[str, Tuple[str, ...]], SelectionFieldMeta] = {}
        for row in rows:
            for cfg in COLLECT_SEARCH_CONFIG.field_configs:
                if not cfg.field.is_json:
                    continue
                raw_name = cfg.field.field_name
                if raw_name != cls.EXTENSION_DISCOVERY_CONTAINER:
                    continue
                container = row.get(raw_name, row.get(raw_name.lower()))
                if isinstance(container, str):
                    try:
                        container = json.loads(container)
                    except (json.JSONDecodeError, TypeError):
                        container = None
                if not isinstance(container, dict):
                    continue
                declared_keys = {sub["field_name"] for sub in (cfg.field.property or {}).get("sub_keys", [])}
                for key, value in container.items():
                    if key in declared_keys:
                        continue
                    dedup_key = (raw_name, tuple([key]))
                    if dedup_key in discovered:
                        continue
                    discovered[dedup_key] = cls._to_extension_field(system_id, raw_name, [key], {"sample_value": value})
        return list(discovered.values())

    # ------------------------------------------------------------------
    # L1 拓展字段
    # ------------------------------------------------------------------

    @classmethod
    def _l1_extension_fields(cls, system_id: str, sys_cfg: dict) -> List[SelectionFieldMeta]:
        return [
            cls._to_extension_field(system_id, item["raw_name"], list(item.get("keys") or []), item)
            for item in sys_cfg.get("extension_fields", [])
            if item.get("raw_name")
        ]

    @staticmethod
    def _merge_extension_fields(
        discovered: List[SelectionFieldMeta], configured: List[SelectionFieldMeta]
    ) -> List[SelectionFieldMeta]:
        """L1 配置优先，L2 发现补充（按 (raw_name, keys) 去重）"""
        merged: Dict[Tuple[str, Tuple[str, ...]], SelectionFieldMeta] = {}
        for item in discovered + configured:
            merged[(item.raw_name, tuple(item.keys))] = item
        return list(merged.values())
