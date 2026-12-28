# -*- coding: utf-8 -*-
"""
Log subscription resources.
"""
import abc
import uuid
from typing import List, Optional, Union

from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy
from pydantic import ValidationError as PydanticValidationError
from pypika.enums import Order as PypikaOrder

from apps.audit.resources import AuditMixinResource
from apps.meta.models import GlobalMetaConfig
from core.sql.builder.builder import BKBaseQueryBuilder
from core.sql.builder.generator import BkBaseComputeSqlGenerator
from core.sql.constants import FieldType, FilterConnector, Operator
from core.sql.model import (
    Condition,
    Field,
    Order,
    Pagination,
    SqlConfig,
    Table,
    WhereCondition,
)
from services.web.bkbase import metadata as bkbase_metadata
from services.web.bkbase import query as bkbase_query
from services.web.log_subscription.constants import (
    GLOBAL_FIELD_BLACKLIST_SOURCE_ID,
    LOG_SUBSCRIPTION_FIELD_BLACKLIST_KEY,
)
from services.web.log_subscription.exceptions import (
    DataSourceNotFound,
    DataSourceNotInSubscription,
    FieldNotAllowed,
    LogSubscriptionNotFound,
    NoAvailableFields,
)
from services.web.log_subscription.models import LogDataSource, LogSubscription
from services.web.log_subscription.serializers import (
    LogSubscriptionQueryResponseSerializer,
    LogSubscriptionQuerySerializer,
)


class LogSubscriptionMeta(AuditMixinResource, abc.ABC):
    """日志订阅资源基类"""

    tags = ["LogSubscription"]
    audit_action = None
    audit_resource_type = None


class QueryLogSubscription(LogSubscriptionMeta):
    """
    日志订阅查询接口

    根据 token 和数据源标识查询日志数据。
    """

    name = gettext_lazy("日志订阅查询")
    RequestSerializer = LogSubscriptionQuerySerializer
    ResponseSerializer = LogSubscriptionQueryResponseSerializer

    def perform_request(self, validated_request_data):
        """
        执行查询请求

        流程:
        1. 验证 token，获取订阅配置
        2. 验证 source_id，获取数据源
        3. 组装完整的查询条件（时间 + 订阅条件 + 自定义条件）
        4. 使用 BkBaseComputeSqlGenerator 构建 SQL
        5. 执行查询并返回分页结果
        """
        # 1. 获取订阅配置
        subscription = self._get_subscription(validated_request_data["token"])

        # 2. 获取数据源
        source_id = validated_request_data["source_id"]
        data_source = self._get_data_source(subscription, source_id)

        # 2.1 读取数据源真实 Schema，作为字段白名单的唯一权威来源。
        #     读取失败必须拒绝查询（fail-closed），不能降级为跳过校验。
        schema_fields = self._get_schema_field_names(data_source)

        # 3. 组装完整的查询条件
        where_condition = self._build_where_condition(
            data_source=data_source,
            subscription=subscription,
            source_id=source_id,
            start_time=validated_request_data["start_time"],
            end_time=validated_request_data["end_time"],
            custom_filters=validated_request_data.get("filters"),
            schema_fields=schema_fields,
        )

        # 4. 构建 SqlConfig
        page = validated_request_data["page"]
        page_size = validated_request_data["page_size"]
        select_fields = self._build_select_fields(
            data_source=data_source,
            custom_fields=validated_request_data.get("fields"),
            schema_fields=schema_fields,
        )

        sql_config = SqlConfig(
            from_table=Table(table_name=data_source.get_table_name()),
            select_fields=select_fields,  # 为空时使用 SELECT *
            where=where_condition,
            order_by=[
                Order(
                    field=Field(
                        table=data_source.get_table_name(),
                        raw_name=data_source.time_field,
                        display_name=data_source.time_field,
                        field_type=FieldType.LONG,
                    ),
                    order=PypikaOrder.desc,
                )
            ],
            pagination=Pagination(limit=page_size, offset=page_size * (page - 1)),
        )

        # 5. 生成 SQL
        generator = BkBaseComputeSqlGenerator(BKBaseQueryBuilder())
        query_sql = str(generator.generate(sql_config))
        count_sql = str(generator.generate_count(sql_config))

        # 构造响应
        response = {
            "page": page,
            "page_size": page_size,
            "total": 0,
            "results": [],
            "query_sql": query_sql,
            "count_sql": count_sql,
        }

        # 如果只需要 SQL，直接返回
        if validated_request_data.get("raw"):
            return response

        # 6. 执行查询
        data_resp, count_resp = bkbase_query.query_sync_bulk(
            [{"sql": query_sql}, {"sql": count_sql}], scene="log_subscription"
        )

        results = data_resp.get("list", [])
        count_list = count_resp.get("list", [])

        # 过滤黑名单字段
        results = self._filter_blacklist_fields(results, source_id)

        response["results"] = results
        response["total"] = count_list[0].get("count", 0) if count_list else 0

        return response

    def _get_subscription(self, token: Union[str, uuid.UUID]) -> LogSubscription:
        """
        获取启用的订阅配置

        Args:
            token: 订阅 Token (UUID 对象或字符串)

        Returns:
            订阅配置对象

        Raises:
            LogSubscriptionNotFound: 订阅不存在或未启用
        """
        # 注意：Serializer 会把 token 转换为 UUID 对象，但数据库中存储的是 hex 格式字符串（无连字符）
        # 需要转换为 hex 格式
        if isinstance(token, uuid.UUID):
            token = token.hex

        # LogSubscription 使用 SoftDeleteModel，objects manager 会自动过滤 is_deleted=True
        subscription = (
            LogSubscription.objects.filter(token=token, is_enabled=True).prefetch_related("items__data_sources").first()
        )

        if not subscription:
            raise LogSubscriptionNotFound()

        return subscription

    def _get_data_source(self, subscription: LogSubscription, source_id: str) -> LogDataSource:
        """
        获取数据源并验证其在订阅配置中

        Args:
            subscription: 订阅配置
            source_id: 数据源标识

        Returns:
            数据源对象

        Raises:
            DataSourceNotFound: 数据源不存在或未启用
            DataSourceNotInSubscription: 数据源不在订阅配置中
        """
        # 查找数据源
        data_source = LogDataSource.objects.filter(source_id=source_id, is_enabled=True).first()

        if not data_source:
            raise DataSourceNotFound(source_id)

        # 验证该数据源是否在订阅配置的某个配置项中
        has_source = subscription.items.filter(data_sources=data_source).exists()

        if not has_source:
            raise DataSourceNotInSubscription(source_id)

        return data_source

    def _get_subscription_condition(self, subscription: LogSubscription, source_id: str) -> Optional[WhereCondition]:
        """
        获取订阅配置中针对该数据源的筛选条件

        如果多个配置项都包含该数据源，使用 OR 连接。

        Args:
            subscription: 订阅配置
            source_id: 数据源标识

        Returns:
            筛选条件对象，如果没有配置项包含该数据源则返回 None
        """
        # 查找所有包含该数据源的配置项
        items = subscription.items.filter(data_sources__source_id=source_id).all()

        if not items:
            return None

        # 收集所有配置项的条件
        conditions = []
        for item in items:
            condition = item.get_where_condition()
            if condition:
                conditions.append(condition)

        if not conditions:
            return None

        # 如果只有一个条件，直接返回
        if len(conditions) == 1:
            return conditions[0]

        # 多个条件用 OR 连接
        return WhereCondition(connector=FilterConnector.OR, conditions=conditions)

    def _get_schema_field_names(self, data_source: LogDataSource) -> set:
        """
        读取数据源真实 Schema 字段名，作为字段白名单的唯一权威来源。

        Args:
            data_source: 数据源对象

        Returns:
            Schema 字段名集合

        Raises:
            ValidationError: 读取 Schema 失败时拒绝查询（fail-closed），
                不降级为跳过校验
        """
        try:
            fields = bkbase_metadata.get_rt_fields(result_table_id=data_source.bkbase_table_id)
        except Exception as exc:
            raise ValidationError({"fields": gettext_lazy("读取数据源字段信息失败: {error}").format(error=str(exc))})

        return {field["field_name"] for field in fields if isinstance(field, dict) and field.get("field_name")}

    def _get_blacklist_fields(self, source_id: str) -> set:
        """
        读取字段黑名单（全局 + 数据源特定）。

        Args:
            source_id: 数据源标识

        Returns:
            需要剔除的字段名集合
        """
        blacklist_config = GlobalMetaConfig.get(config_key=LOG_SUBSCRIPTION_FIELD_BLACKLIST_KEY, default={})
        if not blacklist_config:
            return set()

        fields_to_remove = set(blacklist_config.get(GLOBAL_FIELD_BLACKLIST_SOURCE_ID, []))
        fields_to_remove.update(blacklist_config.get(source_id, []))
        return fields_to_remove

    def _validate_fields_in_schema(
        self, field_names: List[str], schema_fields: set, data_source: LogDataSource
    ) -> None:
        """
        校验字段名是否都在数据源 Schema 内。

        Args:
            field_names: 待校验的字段名列表
            schema_fields: Schema 字段名集合
            data_source: 数据源对象

        Raises:
            FieldNotAllowed: 存在不在 Schema 内的字段
        """
        invalid_fields = [name for name in field_names if name not in schema_fields]
        if invalid_fields:
            raise FieldNotAllowed(
                fields=invalid_fields,
                source_id=data_source.source_id,
                allowed_fields=sorted(schema_fields),
            )

    def _collect_condition_field_names(self, condition: WhereCondition) -> List[str]:
        """
        递归收集 WhereCondition 中所有叶子条件的字段名。

        Args:
            condition: 条件对象

        Returns:
            字段名列表
        """
        names = []
        if condition.condition and condition.condition.field:
            names.append(condition.condition.field.raw_name)
        for sub_condition in condition.conditions or []:
            names.extend(self._collect_condition_field_names(sub_condition))
        return names

    def _parse_custom_condition(
        self, filters: Optional[dict], schema_fields: Optional[set] = None, data_source: Optional[LogDataSource] = None
    ) -> Optional[WhereCondition]:
        """
        解析用户传入的自定义筛选条件

        Args:
            filters: WhereCondition 格式的字典
            schema_fields: Schema 字段名集合，传入时校验字段白名单
            data_source: 数据源对象，用于报错信息

        Returns:
            筛选条件对象

        Raises:
            ValidationError: 条件格式不正确
            FieldNotAllowed: 字段不在数据源 Schema 内
        """
        if not filters:
            return None

        try:
            condition = WhereCondition.model_validate(filters)
        except PydanticValidationError as exc:
            raise ValidationError({"filters": str(exc)})

        # filters 中的字段名与 fields 走同一套 Schema 校验
        if schema_fields is not None and data_source is not None:
            self._validate_fields_in_schema(self._collect_condition_field_names(condition), schema_fields, data_source)

        return condition

    def _replace_table_name(self, condition: WhereCondition, table_name: str) -> None:
        """
        递归替换 WhereCondition 中所有 Field 的 table 名称（原地修改）

        Args:
            condition: 条件对象（会被原地修改）
            table_name: 目标表名
        """
        # 如果是叶子节点（包含 condition 字段）
        if condition.condition and condition.condition.field:
            # 直接修改 field 的 table 属性
            condition.condition.field.table = table_name

        # 如果是组合节点（包含 conditions 列表），递归处理每个子条件
        if condition.conditions:
            for sub_condition in condition.conditions:
                self._replace_table_name(sub_condition, table_name)

    def _build_where_condition(
        self,
        data_source: LogDataSource,
        subscription: LogSubscription,
        source_id: str,
        start_time: int,
        end_time: int,
        custom_filters: Optional[dict] = None,
        schema_fields: Optional[set] = None,
    ) -> WhereCondition:
        """
        组装完整的 WHERE 条件

        将时间范围、订阅条件、自定义条件组合成一个 WhereCondition 对象。

        Args:
            data_source: 数据源对象
            subscription: 订阅配置
            source_id: 数据源标识
            start_time: 开始时间（毫秒）
            end_time: 结束时间（毫秒）
            custom_filters: 自定义筛选条件
            schema_fields: Schema 字段名集合，传入时校验自定义条件字段白名单

        Returns:
            完整的查询条件对象
        """
        conditions = []
        table_name = data_source.get_table_name()

        # 1. 添加时间范围条件（表名已经是正确的）
        time_condition = WhereCondition(
            condition=Condition(
                field=Field(
                    table=table_name,
                    raw_name=data_source.time_field,
                    display_name=data_source.time_field,
                    field_type=FieldType.LONG,
                ),
                operator=Operator.BETWEEN,
                filters=[start_time, end_time],
            )
        )
        conditions.append(time_condition)

        # 2. 添加订阅配置的筛选条件
        subscription_condition = self._get_subscription_condition(subscription, source_id)
        if subscription_condition:
            conditions.append(subscription_condition)

        # 3. 添加自定义筛选条件
        custom_condition = self._parse_custom_condition(custom_filters, schema_fields, data_source)
        if custom_condition:
            conditions.append(custom_condition)

        # 4. 组合所有条件（使用 AND 连接）
        if len(conditions) == 1:
            final_condition = conditions[0]
        else:
            final_condition = WhereCondition(connector=FilterConnector.AND, conditions=conditions)

        # 5. 统一替换所有条件中的表名占位符 't' 为实际表名
        self._replace_table_name(final_condition, table_name)

        return final_condition

    def _build_select_fields(
        self,
        data_source: LogDataSource,
        custom_fields: Optional[List[str]] = None,
        schema_fields: Optional[set] = None,
    ) -> List[Field]:
        """
        构建 SELECT 字段列表

        白名单 = Schema ∩ 数据源配置(若配置) - 黑名单。
        Schema 校验是强制的：数据源未配 fields 是被允许的默认配置，
        此时不能跳过校验（否则 fields 参数完全无约束）。

        Args:
            data_source: 数据源对象
            custom_fields: 自定义字段列表
            schema_fields: Schema 字段名集合，传入时强制校验字段白名单

        Returns:
            Field 对象列表，为空时表示 SELECT *

        Raises:
            FieldNotAllowed: 请求字段不在数据源允许的字段范围内
            NoAvailableFields: 数据源已配置字段限制，但允许字段全部被黑名单过滤
        """
        # 数据源配置的允许字段列表
        allowed_fields = data_source.fields or []
        blacklist_fields = self._get_blacklist_fields(data_source.source_id)

        # 如果用户指定了自定义字段
        if custom_fields:
            # 1) Schema 白名单：不在真实字段内的直接拒绝（此前未配 fields 时整段跳过）
            if schema_fields is not None:
                self._validate_fields_in_schema(custom_fields, schema_fields, data_source)

            # 2) 数据源配置的字段限制（额外收窄）
            if allowed_fields:
                invalid_fields = set(custom_fields) - set(allowed_fields)
                if invalid_fields:
                    raise FieldNotAllowed(
                        fields=list(invalid_fields),
                        source_id=data_source.source_id,
                        allowed_fields=allowed_fields,
                    )

            # 3) 黑名单前置：在构造查询前按字段名拦截
            blocked_fields = set(custom_fields) & blacklist_fields
            if blocked_fields:
                raise FieldNotAllowed(
                    fields=list(blocked_fields),
                    source_id=data_source.source_id,
                    allowed_fields=sorted(set(custom_fields) - blacklist_fields),
                )

            # 用户字段校验通过，使用用户指定的字段
            fields_to_select = custom_fields
        else:
            # 用户未指定字段：
            # - 数据源未配置字段限制：返回空列表，保持 SELECT * 语义
            # - 数据源已配置字段限制：按配置字段剔除黑名单后返回，
            #   过滤后无可用字段时拒绝查询
            if not allowed_fields:
                fields_to_select = []
            else:
                fields_to_select = [name for name in allowed_fields if name not in blacklist_fields]
                if not fields_to_select:
                    raise NoAvailableFields(source_id=data_source.source_id)

        # 如果没有字段列表，返回空（表示 SELECT *）
        if not fields_to_select:
            return []

        # 构建 Field 对象列表
        return [
            Field(
                table=data_source.get_table_name(),
                raw_name=field_name,
                display_name=field_name,
                field_type=FieldType.STRING,  # 默认字符串类型，实际类型由 Doris 决定
            )
            for field_name in fields_to_select
        ]

    def _filter_blacklist_fields(self, results: List[dict], source_id: str) -> List[dict]:
        """
        过滤返回结果中的黑名单字段（兜底）

        黑名单已在 _build_select_fields 中前置拦截；此处保留用于 SELECT * 场景，
        该场景无法在构造阶段枚举列，仍需按结果列名过滤。

        Args:
            results: 查询结果列表
            source_id: 数据源标识

        Returns:
            过滤后的结果列表
        """
        fields_to_remove = self._get_blacklist_fields(source_id)

        if not fields_to_remove:
            return results

        # 过滤结果中的黑名单字段（兼容字段不存在的情况）
        filtered_results = []
        for item in results:
            filtered_item = {k: v for k, v in item.items() if k not in fields_to_remove}
            filtered_results.append(filtered_item)

        return filtered_results
