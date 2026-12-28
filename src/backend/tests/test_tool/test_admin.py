# -*- coding: utf-8 -*-

from datetime import timedelta
from unittest.mock import Mock

import pytest
from bs4 import BeautifulSoup
from django.contrib import admin
from django.test import RequestFactory
from django.utils import timezone

from services.web.tool.constants import ToolExecutionStatus
from services.web.tool.models import Tool, ToolExecution, ToolExecutionAttachment


class TestToolAdmin:
    def test_tool_admin_allows_editing_existing_tool_fields(self):
        tool_admin = admin.site._registry[Tool]
        readonly_fields = tool_admin.get_readonly_fields(request=None, obj=object())

        assert "uid" not in readonly_fields
        assert "tool_type" not in readonly_fields
        assert "version" not in readonly_fields
        assert readonly_fields == ["created_at", "updated_at"]

    def test_display_purpose_uses_the_same_choices_for_all_tools(self):
        tool_admin = admin.site._registry[Tool]
        request = RequestFactory().get("/admin/tool/tool/add/")
        field = tool_admin.get_form(request).base_fields["display_purpose"]

        assert set(dict(field.choices)) == {"query", "analysis"}
        assert field.initial == "query"
        assert field.clean("analysis") == "analysis"
        assert "display_purpose" in tool_admin.list_filter


@pytest.fixture
def execution():
    now = timezone.now().replace(microsecond=0)
    return ToolExecution.objects.create(
        namespace="sample",
        source="square",
        execution_mode="async",
        status="processing",
        next_poll_at=now + timedelta(seconds=10),
        deadline_at=now + timedelta(hours=1),
        context_data={"poll_dispatch": {"token": "private"}, "poll": {"response": {"ok": True}}},
    )


def admin_form(obj):
    request = RequestFactory().get("/")
    request.user = Mock()
    model_admin = admin.site._registry[type(obj)]
    return model_admin, request, model_admin.get_form(request, obj, change=True)


def form_values(form):
    # 模拟浏览器提交，包括 Django 用于识别并发更新的初始值及拆分的日期时间控件。
    page = BeautifulSoup(form.as_p(), "html.parser")
    values = {field["name"]: field.get("value", "") for field in page.select("input:not([type=checkbox])")}
    values.update({field["name"]: "on" for field in page.select("input[type=checkbox]:checked")})
    values.update({field["name"]: field.text for field in page.select("textarea")})
    for field in page.select("select"):
        selected = field.select_one("option[selected]")
        values[field["name"]] = selected["value"] if selected else ""
    return values


def save(obj, values):
    model_admin, request, form_class = admin_form(obj)
    form = form_class(values, instance=obj)
    assert form.is_valid(), form.errors
    model_admin.save_model(request, form.save(commit=False), form, True)
    return model_admin.get_queryset(request).get(pk=obj.pk)


@pytest.mark.django_db
def test_execution_admin_edits_business_fields_without_state_transitions(execution):
    model_admin, _, form = admin_form(execution)
    assert set(model_admin.readonly_fields) == {"uid", "created_by", "created_at", "updated_by", "updated_at"}
    assert set(dict(form.base_fields["status"].choices)) - {""} == set(ToolExecutionStatus.values)
    values = form_values(form(instance=execution))
    values.update(
        status="succeeded",
        message="人工修正",
        tool_uid="sample",
        scope_type="scene",
        scope_id="17",
        input_data='{"summary": []}',
        context_data='{"source": "mock"}',
        output_data='{"ok": true}',
        is_deleted="on",
        created_by="other",
        uid="other",
    )
    record = save(execution, values)
    assert record.is_deleted and record.status == "succeeded" and record.message == "人工修正"
    assert record.finished_at is None and record.next_poll_at == execution.next_poll_at
    assert (record.tool_uid, record.scope_type, record.scope_id) == ("sample", "scene", "17")
    assert record.input_data == {"summary": []} and record.output_data == {"ok": True}
    assert record.context_data == {"source": "mock"}
    assert record.uid == execution.uid and record.created_by != "other"
    values = form_values(form(instance=record))
    values.pop("is_deleted")
    values.update(status="processing", execution_mode="sync", source="debug", next_poll_at_0="", next_poll_at_1="")
    restored = save(record, values)
    assert not restored.is_deleted and restored.status == "processing"
    assert restored.execution_mode == "sync" and restored.source == "debug" and restored.next_poll_at is None
    invalid = form(dict(values, status="unknown", output_data="{"), instance=restored)
    assert set(invalid.errors) == {"status", "output_data"}


@pytest.mark.django_db
def test_admin_old_form_preserves_worker_result(execution):
    _, _, form = admin_form(execution)
    values = form_values(form(instance=execution))
    finished = timezone.now()
    ToolExecution.objects.filter(pk=execution.pk).update(
        status="succeeded",
        finished_at=finished,
        next_poll_at=None,
        message="worker",
        context_data={"poll": {"response": 200}},
        output_data={"ok": True},
    )
    execution.refresh_from_db()
    record = save(execution, dict(values, tool_uid="corrected"))
    assert record.tool_uid == "corrected" and record.status == "succeeded" and record.message == "worker"
    assert record.finished_at == finished and record.next_poll_at is None
    assert record.context_data == {"poll": {"response": 200}} and record.output_data == {"ok": True}


@pytest.mark.django_db
def test_attachment_admin_can_reassign_and_edit_storage_metadata(execution):
    attachment = ToolExecutionAttachment.objects.create(
        execution=execution, filename="old.md", content_type="text/markdown", size_bytes=1, storage_key="private"
    )
    execution.delete()
    _, _, form = admin_form(attachment)
    assert set(form.base_fields) == {"execution", "filename", "storage_key", "size_bytes", "content_type", "extra"}
    values = dict(
        execution=execution.pk,
        filename="new.txt",
        storage_key="new",
        size_bytes=5,
        content_type="text/plain",
        extra='{"v": 1}',
    )
    updated = save(attachment, values)
    assert updated.execution_id == execution.pk and updated.filename == "new.txt"
    assert (updated.storage_key, updated.size_bytes, updated.content_type, updated.extra) == (
        "new",
        5,
        "text/plain",
        {"v": 1},
    )
    other = ToolExecution.objects.create(namespace="other", source="debug", execution_mode="sync", status="succeeded")
    assert save(updated, dict(values, execution=other.pk)).execution_id == other.pk


@pytest.mark.django_db
def test_admin_retains_permissions(execution):
    for obj in (execution, ToolExecutionAttachment()):
        model_admin, request, _ = admin_form(obj)
        assert not model_admin.has_add_permission(request)
        assert not model_admin.has_delete_permission(request, obj)
        request.user.has_perm.return_value = False
        assert not model_admin.get_form(request, obj, change=True).base_fields
