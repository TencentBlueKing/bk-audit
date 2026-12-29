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

EventProvider SQL 生成器

按风险构造时从主库读取重叠窗口，不执行 BKBase 查询。
使用 BkbaseDorisSqlGenerator 生成聚合、Latest、First 三种 SQL。
"""
from __future__ import annotations

from typing import List, Optional

from django.conf import settings
from pypika import Order as PypikaOrder

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from core.sql.builder.builder import BKBaseQueryBuilder
from core.sql.builder.generator import BkbaseDorisSqlGenerator
from core.sql.constants import AggregateType, FieldType, Operator
from core.sql.model import (
    Condition,
    Field,
    Order,
    Pagination,
    SqlConfig,
    Table,
    WhereCondition,
)
from services.web.databus.constants import DORIS_EVENT_BKBASE_RT_ID_KEY
from services.web.query.utils.doris import _escape_doris_string
from services.web.risk.handlers.event_ownership import single_risk_condition
from services.web.risk.models import Risk
from services.web.risk.utils.event_time import event_partition_dates, risk_event_bounds


class EventFieldConfig(Field):
    """
    风险事件字段配置

    继承 core.sql.model.Field，预填 table 别名。
    对于 event_data JSON 下钻字段，使用 event_data() 工厂方法。
    """

    table: str = "t"

    @classmethod
    def event_data(
        cls,
        field_name: str,
        display_name: str,
        field_type: FieldType = FieldType.STRING,
        aggregate: Optional[AggregateType] = None,
    ) -> "EventFieldConfig":
        """
        构造 event_data JSON 下钻字段

        Args:
            field_name: event_data 中的 JSON key 名称
            display_name: SQL 别名
            field_type: 字段类型
            aggregate: 聚合函数
        """
        return cls(
            raw_name="event_data",
            display_name=display_name,
            field_type=field_type,
            keys=[field_name],
            aggregate=aggregate,
        )


class EventAggregateSqlBuilder:
    """
    EventAggregateSqlBuilder 用于生成事件聚合查询 SQL
    """

    TABLE_ALIAS: str = "t"

    def __init__(
        self,
        table_name: str,
        strategy_id: int,
        raw_event_id: str,
        start_time: int,
        end_time: int,
    ):
        """
        初始化 SQL Builder

        Args:
            table_name: BKBase 表名，如 "591_xxx_1.doris"
            strategy_id: 策略 ID
            raw_event_id: 原始事件 ID
            start_time: 事件开始时间（毫秒时间戳）
            end_time: 排他结束时间（毫秒时间戳）
        """
        self.table_name = table_name
        self.strategy_id = strategy_id
        self.raw_event_id = raw_event_id
        self.start_time = start_time
        self.end_time = end_time

        self._table = Table(table_name=table_name, alias=self.TABLE_ALIAS)
        self._scene_condition = None
        self._base_where = self._build_base_where()

    def _build_base_where(self) -> WhereCondition:
        """构建基础 WHERE 条件"""
        start_date, end_date = event_partition_dates(self.start_time, self.end_time - 1)
        time_field = self._build_time_field()
        date_field = EventFieldConfig(raw_name="thedate", display_name="thedate", field_type=FieldType.STRING)
        conditions = [
            WhereCondition(
                condition=Condition(
                    field=Field(
                        table=self.TABLE_ALIAS,
                        raw_name="strategy_id",
                        display_name="strategy_id",
                        field_type=FieldType.LONG,
                    ),
                    operator=Operator.EQ,
                    filter=self.strategy_id,
                )
            ),
            WhereCondition(
                condition=Condition(
                    field=Field(
                        table=self.TABLE_ALIAS,
                        raw_name="raw_event_id",
                        display_name="raw_event_id",
                        field_type=FieldType.STRING,
                    ),
                    operator=Operator.EQ,
                    filter=_escape_doris_string(self.raw_event_id),
                )
            ),
            WhereCondition(condition=Condition(field=time_field, operator=Operator.GTE, filter=self.start_time)),
            WhereCondition(condition=Condition(field=time_field, operator=Operator.LT, filter=self.end_time)),
            WhereCondition(condition=Condition(field=date_field, operator=Operator.GTE, filter=start_date)),
            WhereCondition(condition=Condition(field=date_field, operator=Operator.LTE, filter=end_date)),
        ]
        return WhereCondition(conditions=conditions)

    def _build_time_field(self) -> Field:
        """构建筛选和排序字段（dtEventTimeStamp）"""
        return Field(
            table=self.TABLE_ALIAS,
            raw_name="dtEventTimeStamp",
            display_name="dtEventTimeStamp",
            field_type=FieldType.LONG,
        )

    def _render(self, config: SqlConfig, *, count: bool = False) -> str:
        # 生成器会保存本次查询的表映射，不在不同字段的查询间共享。
        generator = BkbaseDorisSqlGenerator(BKBaseQueryBuilder())
        query = generator.generate_count(config) if count else generator.generate(config)
        if self._scene_condition is not None:
            query = query.where(self._scene_condition)
        return str(query)

    def build_count_sql(self) -> str:
        """
        构建 COUNT(*) SQL

        COUNT(*) 不能通过普通字段机制生成（PyPika 会将 * 转义为 `t`.`*`），
        使用 generator.generate_count 专用方法。
        """
        config = SqlConfig(
            select_fields=[],
            from_table=self._table,
            where=self._base_where,
        )
        return self._render(config, count=True)

    def build_aggregate_sql(self, fields: List[Field]) -> Optional[str]:
        """
        构建聚合查询 SQL

        Args:
            fields: 字段列表（Field 或其子类，如 EventFieldConfig）

        Returns:
            SQL 字符串，或 None（字段为空时）
        """
        if not fields:
            return None

        config = SqlConfig(
            select_fields=list(fields),
            from_table=self._table,
            where=self._base_where,
            group_by=[],
        )

        return self._render(config)

    def _event_order(self, direction: PypikaOrder) -> List[Order]:
        event_id = EventFieldConfig(raw_name="event_id", display_name="event_id", field_type=FieldType.STRING)
        return [Order(field=self._build_time_field(), order=direction), Order(field=event_id, order=direction)]

    def build_first_sql(self, fields: List[Field]) -> Optional[str]:
        """
        构建 first 查询 SQL（ORDER BY ASC LIMIT 1）

        Args:
            fields: 字段列表

        Returns:
            SQL 字符串，或 None（字段为空时）
        """
        if not fields:
            return None

        order_by = self._event_order(PypikaOrder.asc)

        config = SqlConfig(
            select_fields=list(fields),
            from_table=self._table,
            where=self._base_where,
            order_by=order_by,
            pagination=Pagination(limit=1),
        )

        return self._render(config)

    def build_latest_sql(self, fields: List[Field]) -> Optional[str]:
        """
        构建 latest 查询 SQL（ORDER BY DESC LIMIT 1）

        Args:
            fields: 字段列表

        Returns:
            SQL 字符串，或 None（字段为空时）
        """
        if not fields:
            return None

        order_by = self._event_order(PypikaOrder.desc)

        config = SqlConfig(
            select_fields=list(fields),
            from_table=self._table,
            where=self._base_where,
            order_by=order_by,
            pagination=Pagination(limit=1),
        )

        return self._render(config)


class RiskEventAggregateSqlBuilder(EventAggregateSqlBuilder):
    """
    基于 Risk 对象的事件聚合 SQL Builder

    自动从 Risk 对象提取 strategy_id、raw_event_id、起止时间等参数，
    简化调用方代码。
    """

    STORAGE_SUFFIX: str = "doris"

    @classmethod
    def get_rt_id(cls, namespace: Optional[str] = None) -> str:
        """获取事件结果表 ID（带 doris 后缀）"""

        rt_id = GlobalMetaConfig.get(
            config_key=DORIS_EVENT_BKBASE_RT_ID_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=namespace or settings.DEFAULT_NAMESPACE,
            default="",
        )
        if rt_id:
            rt_id = rt_id.strip()
        if rt_id and not rt_id.endswith(f".{cls.STORAGE_SUFFIX}"):
            rt_id = f"{rt_id}.{cls.STORAGE_SUFFIX}"
        return rt_id

    def __init__(self, risk: "Risk"):
        """
        初始化

        Args:
            risk: Risk 对象
        """
        self.risk = risk
        start_time, end_time = risk_event_bounds(risk)
        namespace = getattr(getattr(risk, "strategy", None), "namespace", None)

        super().__init__(
            table_name=self.get_rt_id(namespace),
            strategy_id=risk.strategy_id,
            raw_event_id=risk.raw_event_id,
            start_time=start_time,
            end_time=end_time,
        )
        # 同一构造器生成的计数、聚合、首末事件共用一次主库判重结果。
        self._scene_condition = single_risk_condition(risk, start_time, end_time)
