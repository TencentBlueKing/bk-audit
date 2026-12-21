# -*- coding: utf-8 -*-

import json
from datetime import timedelta
from unittest.mock import Mock

import pytest
from django.contrib import admin
from django.test import RequestFactory
from django.utils import timezone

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


def edit_form(obj, **values):
    request = RequestFactory().post("/")
    request.user = Mock()
    model_admin = admin.site._registry[type(obj)]
    form_class = model_admin.get_form(request, obj, change=True)
    return model_admin, request, form_class(values, instance=obj)


def dates(name, value):
    if timezone.is_aware(value):
        value = timezone.localtime(value)
    return {name + "_0": value.date().isoformat(), name + "_1": value.strftime("%H:%M:%S")}


def poll_fields(obj):
    return {
        **dates("next_poll_at", obj.next_poll_at),
        **dates("initial-next_poll_at", obj.next_poll_at),
        **dates("deadline_at", obj.deadline_at),
    }


@pytest.mark.django_db
@pytest.mark.parametrize("status", ["failed", "timed_out"])
def test_admin_finishes_poll_and_rejects_stale_edit(execution, status):
    fields = poll_fields(execution)
    model_admin, request, form = edit_form(execution, status=status, message="人工结束", **fields)
    assert form.is_valid(), form.errors
    assert not model_admin.has_add_permission(request)
    assert not model_admin.has_delete_permission(request)
    assert model_admin.has_change_permission(request, execution)
    model_admin.save_model(request, form.save(commit=False), form, True)
    execution.refresh_from_db()
    assert execution.status == status and execution.message == "人工结束"
    assert execution.finished_at and execution.next_poll_at is None
    assert "poll_dispatch" not in execution.context_data
    assert json.loads(model_admin.upstream_responses(execution)) == {"poll": {"response": {"ok": True}}}
    assert not edit_form(execution, status="processing", **fields)[2].is_valid()


@pytest.mark.django_db
def test_admin_adjusts_schedule_without_overwriting_worker(execution):
    fields = poll_fields(execution)
    due = execution.next_poll_at + timedelta(seconds=20)
    ToolExecution.objects.filter(pk=execution.pk).update(
        next_poll_at=due, context_data={"poll": {"outcome": "pending"}}
    )
    execution.refresh_from_db()
    deadline = execution.deadline_at + timedelta(hours=1)
    fields.update(dates("deadline_at", deadline))
    model_admin, request, form = edit_form(execution, status="processing", message="延期", **fields)
    assert form.is_valid(), form.errors
    assert set(form.changed_data) == {"deadline_at", "message"}
    model_admin.save_model(request, form.save(commit=False), form, True)
    execution.refresh_from_db()
    assert execution.deadline_at == deadline and execution.next_poll_at == due
    assert execution.context_data == {"poll": {"outcome": "pending"}}
    assert not edit_form(execution, status="succeeded", **fields)[2].is_valid()
    fields.update(dates("next_poll_at", deadline + timedelta(seconds=1)))
    assert not edit_form(execution, status="processing", **fields)[2].is_valid()
    fields.update(dates("next_poll_at", deadline))
    _, _, form = edit_form(execution, status="processing", **fields)
    assert form.is_valid(), form.errors
    model_admin.save_model(request, form.save(commit=False), form, True)
    execution.refresh_from_db()
    assert execution.next_poll_at == deadline


@pytest.mark.django_db
def test_admin_hide_restore_and_rename_attachment(execution):
    assert "is_deleted" not in edit_form(execution)[2].fields
    execution.status = "succeeded"
    execution.save()
    attachment = ToolExecutionAttachment.objects.create(
        execution=execution, filename="old.md", content_type="text/markdown", size_bytes=1, storage_key="private"
    )
    finished = execution.created_at.replace(microsecond=0) + timedelta(seconds=60)
    for deleted in (True, False):
        model_admin, request, form = edit_form(execution, is_deleted=deleted, **dates("finished_at", finished))
        assert set(form.fields) == {"is_deleted", "finished_at", "message"}
        assert form.is_valid(), form.errors
        model_admin.save_model(request, form.save(commit=False), form, True)
        execution = model_admin.get_queryset(request).get(pk=execution.pk)
        assert execution.finished_at == finished
        assert ToolExecution.objects.filter(pk=execution.pk).exists() != deleted
    assert not edit_form(attachment, filename="../new.md")[2].is_valid()
    model_admin, request, form = edit_form(attachment, filename="new.md", storage_key="other")
    assert set(form.fields) == {"filename"}
    assert form.is_valid(), form.errors
    model_admin.save_model(request, form.save(commit=False), form, True)
    attachment.refresh_from_db()
    assert attachment.filename == "new.md" and attachment.storage_key == "private"
    assert attachment.execution_id == execution.pk


@pytest.mark.django_db
def test_execution_admin_honors_view_only_and_protects_submissions(execution):
    model_admin, request, _ = edit_form(execution)
    request.user.has_perm.return_value = False
    assert not model_admin.has_change_permission(request, execution)
    assert not model_admin.get_form(request, execution, change=True).base_fields
    execution.status = "submitting"
    assert not edit_form(execution)[2].fields
    execution.status = "processing"
    execution.execution_mode = "sync"
    assert not edit_form(execution)[2].fields
