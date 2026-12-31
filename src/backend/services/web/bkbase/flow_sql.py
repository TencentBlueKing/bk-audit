"""校验 V4 规则图中的审计事件表达式，不改写用户 SQL。"""

import sqlglot
from django.conf import settings
from sqlglot import exp
from sqlglot.optimizer.scope import traverse_scope

from services.web.bkbase.exceptions import BKBaseResourceMappingError


def _validate_origin_data(call):
    """审计生成的 CONCAT_WS 用空串连接，字段值与显式分隔符交替出现。"""
    separator = settings.BKBASE_BUILD_ORIGIN_DATA_SEPERATOR
    if len(call.expressions) != 2:
        raise BKBaseResourceMappingError(message="事件数据函数参数数量错误")
    keys, values = call.expressions
    if not keys.is_string or not isinstance(values, exp.ConcatWs):
        raise BKBaseResourceMappingError(message="无法核实事件数据函数的字段名和取值")
    args = values.expressions
    if (
        not args
        or args[0] != exp.Literal.string("")
        or len(args) % 2
        or any(arg != exp.Literal.string(separator) for arg in args[2::2])
    ):
        raise BKBaseResourceMappingError(message="事件数据函数的取值分隔符不匹配")
    name_count = len(keys.this.split(separator))
    value_count = len(args) // 2
    if name_count != value_count:
        raise BKBaseResourceMappingError(message=f"事件数据字段名有 {name_count} 个，取值有 {value_count} 个，请核对字段映射")


def _validate_inputs(query, metadata):
    """仅检查直接引用输入表的列，子查询输出别名和 JSON 路径不属于物理列。"""
    schemas = {
        table["result_table_id"].casefold(): {field["field_name"].casefold() for field in table.get("fields", [])}
        for table in metadata
    }
    missing = set()
    for scope in traverse_scope(query):
        for column in scope.columns:
            source = scope.sources.get(column.table)
            if not isinstance(source, exp.Table):
                continue
            fields = schemas.get(source.name.casefold())
            if fields is not None and column.name.casefold() not in fields:
                missing.add(f"{source.name}.{column.name}")
    if missing:
        raise BKBaseResourceMappingError(message="V4 输入表缺少规则引用字段，请核对策略配置：" + ", ".join(sorted(missing)))


def validate_rule_sql(node, *, metadata=None):
    """迁移时检查远端表达式，构图时同时复用本次读取的输入表元数据。"""
    sql = node.get("processing_info") if node["kind"] == "BatchSqlNode" else node.get("config", {}).get("sql")
    function = settings.BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC.casefold()
    if not sql or function not in sql.casefold():
        return
    try:
        query = sqlglot.parse_one(sql, read="hive")
    except sqlglot.errors.SqlglotError as exc:
        raise BKBaseResourceMappingError(message="无法解析规则事件 SQL，请核对迁移后的表达式") from exc
    calls = [call for call in query.find_all(exp.Anonymous) if call.name.casefold() == function]
    if not calls:
        return
    for call in calls:
        _validate_origin_data(call)
    if metadata is not None:
        _validate_inputs(query, metadata)
