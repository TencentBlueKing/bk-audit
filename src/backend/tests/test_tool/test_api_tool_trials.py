# -*- coding: utf-8 -*-
from copy import deepcopy
from unittest.mock import patch

import pytest

from core.exceptions import ValidationError
from services.web.tool import resources
from services.web.tool.models import Tool, ToolExecution
from tests.test_tool.test_api_tool_files import NAMESPACE, USER, UpstreamResponse
from tests.test_tool.test_api_tool_files import file_tool as _file_tool

file_tool = _file_tool


def _debug(config, stage, **params):
    return resources.ToolExecuteDebug().request(
        {
            "namespace": NAMESPACE,
            "tool_type": "api",
            "config": config,
            "params": {
                "debug_stage": stage,
                "tool_variables": [{"raw_name": "condition", "value": "example"}],
                **params,
            },
        }
    )


@pytest.mark.django_db
def test_first_full_debug_discovers_and_saves_a_file_without_result_kind(file_tool):
    tool, _ = file_tool
    config = deepcopy(tool.config)
    assert "result_schema" not in config["output_config"]
    upstream = UpstreamResponse("text/markdown", b"# Report", disposition='attachment; filename="report.md"')
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=upstream),
        patch("services.web.tool.attachments.write_attachment"),
    ):
        result = _debug(config, "full")
    data = result["data"]
    assert result["tool_type"] == "api"
    record = ToolExecution.objects.get(uid=data["execution_id"], created_by=USER)
    assert record.source == "debug" and record.status == "succeeded"
    assert record.tool_uid == "" and record.scope_type == ""
    assert [row["filename"] for row in data["attachments"]] == ["report.md"]

    config["output_config"].update({"result_schema": {"kind": "files"}, "last_debug_execution_id": str(record.uid)})
    saved = resources.CreatePlatformSceneTool().request(
        {"namespace": NAMESPACE, "name": "Adopt debug sample", "tool_type": "api", "config": config}
    )
    record.refresh_from_db()
    assert str(record.tool_uid) == str(saved["uid"])
    assert Tool.last_version_tool(saved["uid"]).config["output_config"]["last_debug_execution_id"] == str(record.uid)


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "poll"])
def test_single_step_trial_does_not_create_execution_or_publish_a_file(file_tool, stage):
    tool, _ = file_tool
    config = deepcopy(tool.config)
    if stage == "submit":
        config.pop("output_config")
        params = {}
    else:
        config["output_config"] = {
            "polling": {
                "poll_request": {
                    "url": "https://files.example.invalid/status/{task_id}",
                    "method": "GET",
                    "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}],
                }
            }
        }
        params = {"poll_params": {"task_id": "fixture-id"}}
    response = UpstreamResponse("application/pdf", b"%PDF-example")
    with (
        patch("services.web.tool.executor.tool.requests.request", return_value=response) as upstream,
        patch("services.web.tool.attachments.private_attachment_storage") as storage,
    ):
        data = _debug(config, stage, **params)["data"]

    assert data["debug_stage"] == stage
    assert len(data["attachments"]) == 1
    assert "attachment_id" not in data["attachments"][0]
    assert not ToolExecution.objects.filter(namespace=NAMESPACE).exists()
    storage.assert_not_called()
    upstream.assert_called_once()


@pytest.mark.django_db
def test_save_tool_rejects_other_users_debug_sample(file_tool):
    tool, _ = file_tool
    record = ToolExecution.objects.create(
        namespace=NAMESPACE,
        created_by="another-user",
        source="debug",
        execution_mode="sync",
        status="succeeded",
    )
    config = deepcopy(tool.config)
    config["output_config"]["last_debug_execution_id"] = str(record.uid)
    with pytest.raises(ValidationError):
        resources.CreatePlatformSceneTool().request(
            {"namespace": NAMESPACE, "name": "Other user's debug record", "tool_type": "api", "config": config}
        )
    record.refresh_from_db()
    assert record.tool_uid == ""
    assert not Tool.objects.filter(name="Other user's debug record").exists()
