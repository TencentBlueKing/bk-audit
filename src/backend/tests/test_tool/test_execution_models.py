# -*- coding: utf-8 -*-

import json

import pytest
from django.apps import apps
from django.contrib import admin
from django.db import connection
from django.test import RequestFactory

from services.web.scene.models import ResourceBinding
from services.web.tool.models import Tool

pytestmark = pytest.mark.django_db


def test_execution_preserves_stable_tool_uid_and_attachment_after_soft_delete():
    assert apps.is_installed("services.web.tool")
    assert "ToolExecution" in {model.__name__ for model in apps.get_app_config("tool").get_models()}
    execution_model = apps.get_model("tool", "ToolExecution")
    attachment_model = apps.get_model("tool", "ToolExecutionAttachment")
    tool = Tool.objects.create(namespace="sample", name="sample", version=1, tool_type="api", permission_owner="tester")
    execution = execution_model.objects.create(
        namespace=tool.namespace,
        tool_uid=tool.uid,
        source="square",
        scope_type="scene",
        scope_id="17",
        execution_mode="async",
        status="processing",
    )
    attachment = attachment_model.objects.create(
        execution=execution,
        storage_key="private/sample",
        filename="report.md",
        content_type="text/markdown",
        size_bytes=32,
    )

    execution.delete()

    assert Tool.last_version_tool(tool.uid).config == {}
    assert execution.tool_uid == tool.uid
    assert not execution_model.objects.filter(uid=execution.uid).exists()
    assert execution.uid not in execution_model.objects.order_by("created_at").values_list("uid", flat=True)
    attachment.refresh_from_db()
    assert attachment.execution_id == execution.pk

    execution_model._objects.filter(pk=execution.pk).delete()

    attachment.refresh_from_db()
    assert attachment.execution_id is None


def test_execution_query_indexes_are_created_by_migration():
    assert "ToolExecution" in {model.__name__ for model in apps.get_app_config("tool").get_models()}
    table_name = apps.get_model("tool", "ToolExecution")._meta.db_table
    with connection.cursor() as cursor:
        constraints = connection.introspection.get_constraints(cursor, table_name)

    indexes = {tuple(constraint["columns"]) for constraint in constraints.values() if constraint["index"]}
    assert ("created_by", "tool_uid", "scope_type", "scope_id", "source", "is_deleted", "created_at", "id") in indexes
    assert ("created_by", "is_deleted", "created_at", "id") in indexes
    assert ("task_type", "status", "is_deleted", "next_poll_at") in indexes


def test_new_admin_forms_support_data_sources_and_hide_execution_secrets():
    assert "ToolDataSource" in {model.__name__ for model in apps.get_app_config("tool").get_models()}
    data_source = apps.get_model("tool", "ToolDataSource").objects.create(namespace="sample", name="游戏帐号")
    binding_admin = admin.site._registry[ResourceBinding]
    request = RequestFactory().post("/admin/scene/resourcebinding/add/")
    binding_form = binding_admin.get_form(request)(
        {
            "resource_type": "tool_data_source",
            "resource_id": data_source.uid.hex,
            "binding_type": "platform_binding",
            "visibility_type": "specific_scenes",
        }
    )

    assert binding_form.is_valid(), binding_form.errors
    assert binding_form.cleaned_data["resource_id"] == str(data_source.uid)

    execution_model = apps.get_model("tool", "ToolExecution")
    attachment_model = apps.get_model("tool", "ToolExecutionAttachment")
    execution_admin = admin.site._registry[execution_model]
    attachment_admin = admin.site._registry[attachment_model]
    assert {"uid", "tool_uid", "status"} <= set(execution_admin.get_fields(request))
    assert {"input_data", "output_data"} <= set(execution_admin.readonly_fields)
    assert "context_data" not in execution_admin.get_fields(request)
    record = execution_model(
        context_data={
            "submit": {"request": {"method": "post"}, "response": {"data": "upstream"}},
            "poll_snapshot": "private",
        }
    )
    assert "upstream_requests" in execution_admin.readonly_fields
    assert json.loads(execution_admin.upstream_requests(record)) == {"submit": {"method": "post"}}
    assert {"uid", "execution", "filename"} <= set(attachment_admin.get_fields(request))
    assert {"storage_key", "extra"}.isdisjoint(attachment_admin.get_fields(request))


@pytest.mark.parametrize(
    "parameter_schema",
    [
        '{"rtx": "string"}',
        '[{"name": "rtx", "value_type": "string", "required": true, "source": {"kind": "builtin"}}]',
        '[{"name": "game_id", "value_type": "string", "required": true, "source": {"kind": "platform"}}]',
        '[{"name": "period", "value_type": "time_range", "required": true, '
        '"source": {"kind": "builtin", "field_category": "time_range_select"}}]',
        '[{"name": "rtx", "value_type": "string", "required": true, '
        '"source": {"kind": "builtin", "field_category": "person_select"}}, '
        '{"name": "rtx", "value_type": "string", "required": false, '
        '"source": {"kind": "builtin", "field_category": "input"}}]',
    ],
)
def test_data_source_admin_rejects_malformed_parameter_declarations(parameter_schema):
    source_admin = admin.site._registry[apps.get_model("tool", "ToolDataSource")]
    request = RequestFactory().post("/admin/tool/tooldatasource/add/")
    form = source_admin.get_form(request)(
        {
            "namespace": "sample",
            "name": "样例数据源",
            "is_enabled": True,
            "sql_template": "SELECT 1 AS value, 'sample' AS label",
            "parameter_schema": parameter_schema,
        }
    )

    assert not form.is_valid()
    assert "parameter_schema" in form.errors


def test_data_source_admin_normalizes_valid_parameter_declarations():
    source_model = apps.get_model("tool", "ToolDataSource")
    source_model.objects.create(
        uid="350a143e-09fa-4b08-87b8-01e444024d91",
        namespace="sample",
        name="被引用的数据源",
        sql_template="SELECT 1 AS value, 'sample' AS label",
    )
    source_admin = admin.site._registry[source_model]
    request = RequestFactory().post("/admin/tool/tooldatasource/add/")
    form = source_admin.get_form(request)(
        {
            "namespace": "sample",
            "name": "样例数据源",
            "is_enabled": True,
            "sql_template": "SELECT 1 AS value, 'sample' AS label",
            "parameter_schema": (
                '[{"name": "game_id", "value_type": "string", "required": true, '
                '"source": {"kind": "platform", "uid": "350a143e09fa4b0887b801e444024d91"}}]'
            ),
        }
    )

    assert form.is_valid(), form.errors
    assert form.cleaned_data["parameter_schema"][0]["source"]["uid"] == "350a143e-09fa-4b08-87b8-01e444024d91"


@pytest.mark.parametrize("metadata", [{}, {"value_type": "time_range"}, {"value_type": "custom"}])
def test_admin_persists_optional_parameter_metadata(metadata):
    source_model = apps.get_model("tool", "ToolDataSource")
    request = RequestFactory().post("/admin/tool/tooldatasource/add/")

    params = [
        {
            "name": "amount",
            "source": {"kind": "builtin", "field_category": "number_input"},
            "required": True,
            **metadata,
        }
    ]
    form = admin.site._registry[source_model].get_form(request)(
        {
            "namespace": "sample",
            "name": "Number source",
            "is_enabled": True,
            "sql_template": "SELECT {{ bind('amount') }} AS value, 'sample' AS label",
            "parameter_schema": json.dumps(params),
        }
    )
    assert form.is_valid(), form.errors
    source = form.save()
    source.refresh_from_db()
    assert source.parameter_schema == params
