"""V4 迁移绑定和规则下发使用的事件 SQL 校验。"""

from unittest.mock import patch

from django.conf import settings
from django.test import SimpleTestCase

from services.web.bkbase import flow, flow_migration
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.bkbase.flow_sql import validate_rule_sql


def event_sql(names, values):
    sep = settings.BKBASE_BUILD_ORIGIN_DATA_SEPERATOR
    args = (",'" + sep + "',").join(values)
    return (
        f"SELECT {settings.BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC}('{sep.join(names)}',CONCAT_WS('',{args})) event_data "
        "FROM (SELECT a.payload AS data, a.code FROM 1_events a JOIN 2_types b ON a.code=b.id "
        "WHERE b.active=1) sub_table"
    )


class FlowSqlTests(SimpleTestCase):
    def test_migration_rejects_removed_values_before_binding(self):
        names = [f"key{i}" for i in range(12)]
        sql = event_sql(names, ["CAST(sub_table.data AS STRING)"] * 10)
        for node in (dict(kind="BatchSqlNode", processing_info=sql), dict(kind="StreamNode", config={"sql": sql})):
            node.update(name="compute", output="1_out")
            with self.subTest(kind=node["kind"]), patch.object(flow, "read_flow_nodes", return_value=[node]):
                with self.assertRaisesRegex(BKBaseResourceMappingError, "12.*10"):
                    flow_migration._verify_remote({}, {"flow": {}, "output_rt_id": "1_out"})

    def test_checks_physical_columns_within_their_own_scope(self):
        sql = event_sql(["data", "code"], ["GET_JSON_OBJECT(sub_table.data,'$.a,b')", "CAST(sub_table.code AS STRING)"])
        metadata = [
            {"result_table_id": "1_events", "fields": [{"field_name": "PAYLOAD"}, {"field_name": "code"}]},
            {"result_table_id": "2_types", "fields": [{"field_name": "id"}, {"field_name": "active"}]},
        ]
        validate_rule_sql(dict(kind="BatchSqlNode", processing_info=sql), metadata=metadata)
        for column in ("a.payload", "a.code", "b.id", "b.active"):
            with self.subTest(column=column), self.assertRaisesRegex(BKBaseResourceMappingError, "missing"):
                validate_rule_sql(
                    dict(kind="BatchSqlNode", processing_info=sql.replace(column, column.split(".")[0] + ".missing")),
                    metadata=metadata,
                )

    def test_unrelated_sql_and_quoted_function_name_are_unchanged(self):
        for sql in ["SELECT * FROM 1_events", f"SELECT '{settings.BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC}' FROM 1_events"]:
            validate_rule_sql({"kind": "BatchSqlNode", "processing_info": sql})

    def test_invalid_separator_cannot_hide_missing_value(self):
        sql = event_sql(["a", "b"], ["sub_table.data", "sub_table.code"])
        wrong = sql.replace(settings.BKBASE_BUILD_ORIGIN_DATA_SEPERATOR, "?", 2)
        with self.assertRaisesRegex(BKBaseResourceMappingError, "分隔符"):
            validate_rule_sql({"kind": "BatchSqlNode", "processing_info": wrong})
