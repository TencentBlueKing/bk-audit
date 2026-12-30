# -*- coding: utf-8 -*-
import json
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
import requests

from apps.permission.handlers.actions import ActionEnum
from core.exceptions import PermissionException, ValidationError
from services.web.common.default_value_validator import _values_are_equal_for_empty
from services.web.common.scope_permission import ScopeContext, ScopePermission
from services.web.scene.constants import (
    BindingType,
    PanelStatus,
    ResourceVisibilityType,
    VisibilityScope,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.tool import resources
from services.web.tool.constants import ApiToolConfig, api_input_is_empty
from services.web.tool.data_sources import ToolDataSources
from services.web.tool.exceptions import (
    InputVariableMissingError,
    InvalidVariableFormatError,
    ToolDataSourceDoesNotExist,
)
from services.web.tool.executions import input_summary
from services.web.tool.executor.model import APIToolExecuteParams, ToolVariable
from services.web.tool.executor.parser import ApiVariableParser
from services.web.tool.executor.tool import ApiToolExecutor
from services.web.tool.models import Tool, ToolDataSource, ToolExecution
from services.web.tool.serializers import ToolDataSourceParameterSerializer
from tests.test_tool.test_api_tool_files import UpstreamResponse

NAMESPACE = "platform-candidate-test"
ACCOUNT_PARAMS = {
    "rtx": "alice",
    "cc_id": "590",
    "time_range": [1793462400000, 1794067200000],
}


def _field(raw_name, field_category, **config):
    return {
        "raw_name": raw_name,
        "display_name": raw_name,
        "var_name": raw_name,
        "field_category": field_category,
        "required": True,
        "is_show": True,
        "position": "body",
        **config,
    }


def _dynamic_field(raw_name, source, bindings=None):
    return _field(raw_name, "dynamic_select", data_source={"uid": str(source.uid), "param_bindings": bindings or {}})


def _config(*fields):
    return {
        "api_config": {
            "url": "https://api.example.invalid/run",
            "method": "POST",
            "auth_config": {"method": "none"},
            "headers": [],
        },
        "input_variable": list(fields),
        "output_config": {"enable_grouping": False},
    }


def _bind(resource_type, resource_id, *scenes):
    binding = ResourceBinding.objects.create(
        resource_type=resource_type,
        resource_id=str(resource_id),
        binding_type=BindingType.PLATFORM_BINDING,
        visibility_type=VisibilityScope.SPECIFIC_SCENES,
    )
    ResourceBindingScene.objects.bulk_create([ResourceBindingScene(binding=binding, scene=scene) for scene in scenes])
    return binding


def _source(name, *scenes, sql_template="SELECT '590' AS value, 'Sandbox business' AS label", schema=None):
    source = ToolDataSource.objects.create(
        namespace=NAMESPACE, name=name, sql_template=sql_template, parameter_schema=schema or []
    )
    binding = _bind(ResourceVisibilityType.TOOL_DATA_SOURCE, source.uid, *scenes)
    return source, binding


def _tool(name, *scenes, fields):
    tool = Tool.objects.create(
        namespace=NAMESPACE,
        name=name,
        tool_type="api",
        status=PanelStatus.PUBLISHED,
        version=1,
        config=_config(*fields),
    )
    _bind(ResourceVisibilityType.TOOL, tool.uid, *scenes)
    return tool


@pytest.fixture
def candidate_permissions():
    with (
        patch("services.web.common.scope_permission.Permission") as iam,
        patch(
            "core.models.get_local_request",
            return_value=SimpleNamespace(user=SimpleNamespace(username="sample-operator")),
        ),
    ):
        iam.return_value.is_allowed.return_value = True
        iam.return_value.has_action_any_permission.return_value = True
        yield iam.return_value


def _query(tool, raw_name, scope_type="scene", scope_id=None, params=None, **extra):
    return resources.QueryToolDataSource().request(
        {
            "namespace": NAMESPACE,
            "uid": tool.uid,
            "raw_name": raw_name,
            "scope_type": scope_type,
            "scope_id": str(scope_id) if scope_id is not None else "",
            "params": params or {},
            **extra,
        }
    )


@pytest.mark.django_db
def test_source_directory_returns_saved_fields_without_sql(candidate_permissions):
    scene = Scene.objects.create(name="Candidate directory scope")
    source, _ = _source("Shared business", scene)
    disabled, _ = _source("Disabled business", scene)
    disabled.is_enabled = False
    disabled.save(update_fields=["is_enabled"])

    result = resources.ListToolDataSources().request({"namespace": NAMESPACE, "scene_id": scene.scene_id})

    assert result == [{"uid": source.uid, "name": source.name, "parameter_schema": []}]


@pytest.mark.django_db
def test_shared_source_uses_latest_authorized_config(candidate_permissions):
    scene = Scene.objects.create(name="candidate shared scope")
    source, binding = _source("shared business", scene)
    tools = [
        _tool("candidate query one", scene, fields=[_dynamic_field("game_biz", source)]),
        _tool("candidate query two", scene, fields=[_dynamic_field("game_biz", source)]),
    ]

    def fake_query(sql, **kwargs):
        if "'590'" in sql:
            return {"list": [{"value": 590, "label": "Sandbox business", "ignored": "internal"}]}
        if "'591'" in sql:
            return {"list": [{"value": 591, "label": "Updated business", "ignored": "internal"}]}
        raise AssertionError(f"Unexpected test SQL {sql}")

    with patch("services.web.bkbase.query.query_sync", side_effect=fake_query) as query:
        for tool in tools:
            assert _query(tool, "game_biz", scope_id=scene.scene_id) == {
                "items": [{"value": 590, "label": "Sandbox business"}]
            }

        source.sql_template = "SELECT '591' AS value, 'Updated business' AS label"
        source.save(update_fields=["sql_template"])
        for tool in tools:
            assert _query(tool, "game_biz", scope_id=scene.scene_id) == {
                "items": [{"value": 591, "label": "Updated business"}]
            }

        query.reset_mock()
        source.is_enabled = False
        source.save(update_fields=["is_enabled"])
        for tool in tools:
            with pytest.raises(ToolDataSourceDoesNotExist):
                _query(tool, "game_biz", scope_id=scene.scene_id)
        source.is_enabled = True
        source.save(update_fields=["is_enabled"])
        binding.binding_scenes.all().delete()
        for tool in tools:
            with pytest.raises(ToolDataSourceDoesNotExist):
                _query(tool, "game_biz", scope_id=scene.scene_id)
        query.assert_not_called()


@pytest.mark.django_db
def test_cross_scene_rejects_tool_and_source_visible_in_disjoint_scenes(candidate_permissions):
    tool_scene = Scene.objects.create(name="candidate tool scope")
    source_scene = Scene.objects.create(name="candidate source scope")
    candidate_permissions.get_authorized_resource_ids.return_value = [tool_scene.scene_id, source_scene.scene_id]
    source, _ = _source("disjoint source", source_scene)
    tool = _tool("disjoint tool", tool_scene, fields=[_dynamic_field("game_biz", source)])

    with patch("services.web.bkbase.query.query_sync") as query:
        with pytest.raises(ToolDataSourceDoesNotExist):
            _query(tool, "game_biz", scope_type="cross_scene")
    query.assert_not_called()


@pytest.fixture
def account_tool(candidate_permissions):
    scene = Scene.objects.create(name="account candidate scope")
    business, _ = _source("business source", scene)
    account, _ = _source(
        "account source",
        scene,
        sql_template=(
            "SELECT 'openid-1' AS value, 'Example User' AS label "
            "WHERE rtx = {{ bind('rtx') }} AND biz = {{ bind('cc_id') }} "
            "AND started >= {{ bind('start_time') }} AND finished <= {{ bind('end_time') }}"
        ),
        schema=[
            {
                "name": "rtx",
                "value_type": "string",
                "required": True,
                "source": {"kind": "builtin", "field_category": "person_select", "multiple": False},
            },
            {
                "name": "cc_id",
                "value_type": "string",
                "required": True,
                "source": {"kind": "platform", "uid": str(business.uid)},
            },
            {
                "name": "time_range",
                "value_type": "time_range",
                "required": True,
                "source": {"kind": "builtin", "field_category": "time_range_select"},
                "split_config": {"start_field": "start_time", "end_field": "end_time"},
            },
        ],
    )
    fields = [
        _field("employee", "person_select"),
        _field("period", "time_range_select", split_config={"start_field": "start", "end_field": "end"}),
        _dynamic_field("game_biz", business),
        _dynamic_field("account", account, {"rtx": "employee", "cc_id": "game_biz", "time_range": "period"}),
    ]
    return _tool("account candidate tool", scene, fields=fields), scene


@pytest.mark.django_db
@pytest.mark.parametrize("person", ["alice", ["alice"]])
def test_account_candidate_accepts_single_person_and_splits_millisecond_range(account_tool, person):
    tool, scene = account_tool
    expected_sql = (
        "SELECT 'openid-1' AS value, 'Example User' AS label WHERE rtx = 'alice' AND biz = '590' "
        "AND started >= 1793462400000 AND finished <= 1794067200000"
    )
    with patch("services.web.bkbase.query.query_sync") as query:
        query.side_effect = lambda sql, **kwargs: {
            "list": (
                [{"value": "openid-1", "label": "Example User"}]
                if sql == expected_sql
                else [{"value": "590", "label": "Sandbox business"}]
            )
        }
        assert _query(tool, "account", scope_id=scene.scene_id, params={**ACCOUNT_PARAMS, "rtx": person}) == {
            "items": [{"value": "openid-1", "label": "Example User"}]
        }
    assert expected_sql in [call.args[0] for call in query.call_args_list]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("name", "bad_value"), [("rtx", ["alice", "bob"]), ("cc_id", {"unexpected": "value"}), ("time_range", None)]
)
def test_account_candidate_rejects_forged_or_missing_dependency(account_tool, name, bad_value):
    tool, scene = account_tool
    mocked_rows = {"list": [{"value": "590", "label": "Sandbox business"}]}
    with patch("services.web.bkbase.query.query_sync", return_value=mocked_rows) as query:
        with pytest.raises(ValidationError) as error:
            _query(tool, "account", scope_id=scene.scene_id, params={**ACCOUNT_PARAMS, name: bad_value})
    assert name in str(error.value)
    assert all("Example User" not in call.args[0] for call in query.call_args_list)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("selected", "sql_value"),
    [("590", "'590'"), (590, "590"), (59.5, "59.5"), (0, "0"), (False, "FALSE"), (True, "TRUE")],
)
def test_dynamic_candidates_keep_the_selected_type_through_execution(account_tool, selected, sql_value):
    tool, scene = account_tool

    def fake_query(sql, **kwargs):
        if "WHERE" not in sql:
            return {"list": [{"value": selected, "label": "Business"}]}
        assert f"biz = {sql_value} AND" in sql
        return {"list": [{"value": "openid-1", "label": "Account"}]}

    with (
        patch("services.web.bkbase.query.query_sync", side_effect=fake_query),
        patch(
            "services.web.tool.executor.tool.requests.request",
            return_value=UpstreamResponse("application/json", b'{"ok":true}'),
        ) as upstream,
    ):
        [business] = _query(tool, "game_biz", scope_id=scene.scene_id)["items"]
        assert business == {"value": selected, "label": "Business"}
        assert type(business["value"]) is type(selected)
        assert _query(tool, "account", scope_id=scene.scene_id, params={**ACCOUNT_PARAMS, "cc_id": selected}) == {
            "items": [{"value": "openid-1", "label": "Account"}]
        }
        assert resources.WebExecuteTool().request(
            {
                "namespace": NAMESPACE,
                "uid": tool.uid,
                "scope_type": "scene",
                "scope_id": str(scene.scene_id),
                "params": {
                    "tool_variables": [
                        {"raw_name": "employee", "value": ["alice"]},
                        {"raw_name": "period", "value": ACCOUNT_PARAMS["time_range"]},
                        {"raw_name": "game_biz", "value": selected},
                        {"raw_name": "account", "value": "openid-1"},
                    ]
                },
            }
        )["data"]["result"] == {"ok": True}
    assert upstream.call_args.kwargs["json"]["start"] == ACCOUNT_PARAMS["time_range"][0]
    assert upstream.call_args.kwargs["json"]["end"] == ACCOUNT_PARAMS["time_range"][1]
    assert type(upstream.call_args.kwargs["json"]["game_biz"]) is type(selected)
    assert upstream.call_args.kwargs["json"]["game_biz"] == selected


@pytest.mark.django_db
def test_hidden_selector_is_only_queried_internally_for_visible_child(account_tool, candidate_permissions):
    tool, scene = account_tool
    candidate_permissions.get_authorized_resource_ids.return_value = [str(scene.scene_id)]
    business = next(field for field in tool.config["input_variable"] if field["raw_name"] == "game_biz")
    business.update(is_show=False, default_value="590")
    tool.config["default_value_overrides"] = {"scenes": {str(scene.scene_id): {"game_biz": "590"}}}
    tool.save()

    businesses = [{"value": "590", "label": "Allowed"}, {"value": "591", "label": "Restricted"}]
    accounts = [{"value": "openid-1", "label": "Account"}]
    with patch("services.web.bkbase.query.query_sync", side_effect=[{"list": businesses}, {"list": accounts}]) as query:
        with pytest.raises(ToolDataSourceDoesNotExist):
            _query(tool, "game_biz", scope_id=scene.scene_id)
        with pytest.raises(ValidationError, match="game_biz"):
            _query(tool, "account", scope_id=scene.scene_id, params={**ACCOUNT_PARAMS, "cc_id": "591"})
        query.assert_not_called()

        assert _query(tool, "account", scope_id=scene.scene_id, params=ACCOUNT_PARAMS) == {"items": accounts}
        assert query.call_count == 2


@pytest.mark.django_db
@pytest.mark.parametrize("unlisted", ["1", True, 2])
def test_execution_checks_dynamic_dependencies_before_querying_dependent_field(account_tool, unlisted):
    tool, scene = account_tool
    variables = [
        {"raw_name": "account", "value": "openid-1"},
        {"raw_name": "employee", "value": ["alice"]},
        {"raw_name": "period", "value": [1793462400000, 1794067200000]},
        {"raw_name": "game_biz", "value": unlisted},
    ]
    # Put the dependent field first to catch validation in config order.
    tool.config["input_variable"].reverse()
    sources = ToolDataSources.for_consumer(
        NAMESPACE, ScopeContext("scene", scene.scene_id), ScopePermission("sample-operator")
    )
    with patch("services.web.bkbase.query.query_sync", return_value={"list": [{"value": 1, "label": "Game"}]}) as query:
        with pytest.raises(ValidationError, match="game_biz"):
            sources.validate_execution(tool.config, [ToolVariable(**v) for v in variables], tool_uid=tool.uid)
    assert len(query.call_args_list) == 1
    assert "Sandbox business" in query.call_args.args[0]


@pytest.mark.django_db
def test_tool_save_rejects_cyclic_platform_bindings(candidate_permissions):
    scene = Scene.objects.create(name="cycle candidate scope")
    left, _ = _source("left source", scene)
    right, _ = _source("right source", scene)
    for source, other in ((left, right), (right, left)):
        source.parameter_schema = [
            {
                "name": "selected",
                "value_type": "string",
                "required": True,
                "source": {"kind": "platform", "uid": str(other.uid)},
            }
        ]
        source.save(update_fields=["parameter_schema"])
    config = _config(
        _dynamic_field("left", left, {"selected": "right"}), _dynamic_field("right", right, {"selected": "left"})
    )

    with pytest.raises(ValidationError, match="成环"):
        resources.CreateSceneScopeTool().request(
            {
                "namespace": NAMESPACE,
                "name": "cyclic candidate tool",
                "tool_type": "api",
                "config": config,
                "scene_id": scene.scene_id,
            }
        )
    assert not Tool.objects.filter(name="cyclic candidate tool").exists()


@pytest.mark.django_db
def test_platform_tool_creation_requires_one_scene_shared_with_all_sources(candidate_permissions):
    tool_scene = Scene.objects.create(name="Platform tool visible here")
    source_scene = Scene.objects.create(name="Platform source visible here")
    candidate, _ = _source("Platform candidate", tool_scene, source_scene)
    dependency, _ = _source("Platform dependent candidate", source_scene)
    candidate.parameter_schema = [
        {
            "name": "business",
            "value_type": "string",
            "required": True,
            "source": {"kind": "platform", "uid": str(dependency.uid)},
        }
    ]
    candidate.save(update_fields=["parameter_schema"])
    config = _config(_dynamic_field("account", candidate, {"business": "biz"}), _dynamic_field("biz", dependency))
    payload = {"namespace": NAMESPACE, "name": "Platform tool with candidates", "tool_type": "api", "config": config}
    unchanged_binding_count = ResourceBinding.objects.count()

    with pytest.raises(ToolDataSourceDoesNotExist):
        resources.CreatePlatformSceneTool().request(
            {**payload, "visibility": {"visibility_type": "specific_scenes", "scene_ids": [tool_scene.scene_id]}}
        )
    assert not Tool.objects.filter(name=payload["name"]).exists()
    assert ResourceBinding.objects.count() == unchanged_binding_count

    saved = resources.CreatePlatformSceneTool().request(
        {**payload, "visibility": {"visibility_type": "specific_scenes", "scene_ids": [source_scene.scene_id]}}
    )
    assert Tool.last_version_tool(saved["uid"]).namespace == NAMESPACE


@pytest.mark.django_db
def test_platform_tool_visibility_update_rolls_back_when_sources_are_disjoint(candidate_permissions):
    allowed_scene = Scene.objects.create(name="Allowed platform candidate scene")
    disjoint_scene = Scene.objects.create(name="Disjoint platform candidate scene")
    source, _ = _source("Platform candidate", allowed_scene)
    tool = _tool("Platform tool visibility", allowed_scene, fields=[_dynamic_field("biz", source)])

    with pytest.raises(ToolDataSourceDoesNotExist):
        resources.UpdatePlatformSceneTool().request(
            {
                "uid": tool.uid,
                "namespace": NAMESPACE,
                "visibility": {"visibility_type": "specific_scenes", "scene_ids": [disjoint_scene.scene_id]},
            }
        )
    binding = ResourceBinding.objects.get(resource_type=ResourceVisibilityType.TOOL, resource_id=tool.uid)
    assert list(binding.binding_scenes.values_list("scene_id", flat=True)) == [allowed_scene.scene_id]
    assert Tool.last_version_tool(tool.uid).version == 1


@pytest.mark.django_db
@pytest.mark.parametrize("initial, changed", [(0, False), (True, 1)])
def test_platform_tool_versions_boolean_and_number_defaults_separately(candidate_permissions, initial, changed):
    scene = Scene.objects.create(name="Typed default scene")
    source, _ = _source("Typed candidate", scene)
    field = dict(_dynamic_field("biz", source), default_value=initial)
    tool = _tool("Typed default", scene, fields=[field])
    update = resources.UpdatePlatformSceneTool()

    for version, value in [(2, changed), (3, initial)]:
        config = _config({**field, "default_value": value})
        result = update.request({"uid": tool.uid, "config": config})
        assert result["version"] == version
        saved = Tool.last_version_tool(tool.uid).config["input_variable"][0]["default_value"]
        assert type(saved) is type(value) and saved == value

        metadata = update.request({"uid": tool.uid, "config": config, "description": f"Revision {version}"})
        assert metadata["version"] == version


@pytest.mark.django_db
def test_platform_tool_presentation_edit_skips_rechecking_unchanged_visibility(candidate_permissions):
    tool_scene = Scene.objects.create(name="Legacy platform tool scene")
    source_scene = Scene.objects.create(name="Legacy platform disjoint source scene")
    source, _ = _source("Legacy platform candidate", source_scene)
    tool = _tool("Legacy platform tool visibility", tool_scene, fields=[_dynamic_field("biz", source)])
    config = _config(_dynamic_field("biz", source))
    result = resources.UpdatePlatformSceneTool().request(
        {
            "uid": tool.uid,
            "namespace": NAMESPACE,
            "config": config,
            "display_purpose": "analysis",
            "visibility": {"visibility_type": "specific_scenes", "scene_ids": [tool_scene.scene_id]},
        }
    )
    assert result["version"] == 1
    assert Tool.last_version_tool(tool.uid).display_purpose == "analysis"


@pytest.mark.django_db
@pytest.mark.parametrize("replace_source", [False, True], ids=["missing-source", "valid-source"])
def test_scene_tool_namespace_edit_validates_sources_in_destination(candidate_permissions, replace_source):
    scene = Scene.objects.create(name="Scene tool source namespace")
    source, _ = _source("Original candidate", scene)
    original = resources.CreateSceneScopeTool().request(
        {
            "namespace": NAMESPACE,
            "name": "Scene tool with a namespace change",
            "tool_type": "api",
            "scene_id": scene.scene_id,
            "config": _config(_dynamic_field("biz", source)),
        }
    )
    destination = f"{NAMESPACE}-destination"
    update = {"uid": original["uid"], "namespace": destination, "scene_id": scene.scene_id}

    if not replace_source:
        with pytest.raises(ToolDataSourceDoesNotExist):
            resources.UpdateSceneScopeTool().request(update)
        unchanged = Tool.last_version_tool(original["uid"])
        assert (unchanged.namespace, unchanged.version) == (NAMESPACE, 1)
        return

    new_source, _ = _source("Destination candidate", scene)
    new_source.namespace = destination
    new_source.save(update_fields=["namespace"])
    result = resources.UpdateSceneScopeTool().request({**update, "config": _config(_dynamic_field("biz", new_source))})
    assert result["version"] == 2
    saved = Tool.last_version_tool(original["uid"])
    assert saved.namespace == destination
    assert saved.config["input_variable"][0]["data_source"]["uid"] == str(new_source.uid)


def test_shared_source_renderer_quotes_scalar_and_preserves_new_and_legacy_binding_shapes():
    from services.web.tool.executor.smart_page import render_sql_template

    template = "SELECT {{ bind('text') }}, {{ bind('none') }}, {{ bind('number') }}, {{ bind_in('items') }}"
    values = {"text": "o'neal\\id", "none": None, "number": 3, "items": ["one", "two"]}

    assert render_sql_template(template, values, quote_scalar_strings=True) == (
        "SELECT 'o\\'neal\\\\id', NULL, 3, 'one', 'two'"
    )
    assert render_sql_template("SELECT '{{ bind('text') }}'", values) == "SELECT 'o\\'neal\\\\id'"


@pytest.mark.django_db
@pytest.mark.parametrize(("scope_type", "scope_id"), [("system", "sample-system"), ("cross_system", None)])
def test_platform_candidates_do_not_expand_scene_grants_to_system_scope(candidate_permissions, scope_type, scope_id):
    scene = Scene.objects.create(name="candidate grants only scenes")
    source, _ = _source("scene-bound source", scene)
    tool = _tool("platform tool", scene, fields=[_dynamic_field("game_biz", source)])
    ResourceBinding.objects.filter(resource_type=ResourceVisibilityType.TOOL, resource_id=tool.uid).update(
        visibility_type=VisibilityScope.ALL_VISIBLE
    )

    with (
        patch("services.web.common.scope_permission.ScopePermission.get_system_ids", return_value=["sample-system"]),
        patch("services.web.bkbase.query.query_sync") as query,
    ):
        with pytest.raises(ToolDataSourceDoesNotExist):
            _query(tool, "game_biz", scope_type=scope_type, scope_id=scope_id)
    query.assert_not_called()


@pytest.mark.parametrize(
    "colliding_parameter",
    [
        {
            "name": "from_ms",
            "value_type": "string",
            "required": True,
            "source": {"kind": "builtin", "field_category": "input"},
        },
        {
            "name": "different_period",
            "value_type": "time_range",
            "required": True,
            "source": {"kind": "builtin", "field_category": "time_range_select"},
            "split_config": {"start_field": "from_ms", "end_field": "other_to_ms"},
        },
    ],
)
def test_data_source_parameter_schema_rejects_colliding_sql_bind_names(colliding_parameter):
    first_period = {
        "name": "period",
        "value_type": "time_range",
        "required": True,
        "source": {"kind": "builtin", "field_category": "time_range_select"},
        "split_config": {"start_field": "from_ms", "end_field": "to_ms"},
    }
    serializer = ToolDataSourceParameterSerializer(data=[first_period, colliding_parameter], many=True)

    assert not serializer.is_valid()


@pytest.mark.parametrize(
    ("value_type", "origin", "split"),
    [
        ("string_list", {"kind": "builtin", "field_category": "input", "multiple": True}, None),
        ("string", {"kind": "builtin", "field_category": "time_range_select"}, None),
        (
            "time_range",
            {"kind": "builtin", "field_category": "time_range_select", "multiple": False},
            {"start_field": "start", "end_field": "end"},
        ),
        ("string_list", {"kind": "platform", "uid": "c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91", "multiple": True}, None),
    ],
)
def test_source_parameter_schema_rejects_incompatible_declarations(value_type, origin, split):
    field = {"name": "selection", "value_type": value_type, "required": True, "source": origin}
    if split:
        field["split_config"] = split

    assert not ToolDataSourceParameterSerializer(data=field).is_valid()


@pytest.mark.django_db
def test_dynamic_platform_tool_cannot_be_saved_with_system_visibility(candidate_permissions):
    scene = Scene.objects.create(name="Candidate only visible in a scene")
    source, _ = _source("Scene only source", scene)
    payload = {
        "namespace": NAMESPACE,
        "tool_type": "api",
        "name": "New tool with scene-only candidates",
        "config": _config(_dynamic_field("business", source)),
    }

    with pytest.raises(ValidationError, match="仅支持配置场景可见范围"):
        resources.CreatePlatformSceneTool().request(payload)
    assert not Tool.objects.filter(name=payload["name"]).exists()

    saved = resources.CreatePlatformSceneTool().request({**payload, "visibility": {"visibility_type": "all_scenes"}})
    with pytest.raises(ValidationError, match="仅支持配置场景可见范围"):
        resources.UpdatePlatformSceneTool().request(
            {"uid": saved["uid"], "namespace": NAMESPACE, "visibility": {"visibility_type": "all_systems"}}
        )
    assert (
        ResourceBinding.objects.get(resource_type=ResourceVisibilityType.TOOL, resource_id=saved["uid"]).visibility_type
        == "all_scenes"
    )


@pytest.mark.django_db
@pytest.mark.parametrize("status", [PanelStatus.UNPUBLISHED, PanelStatus.PUBLISHED])
def test_draft_candidates_are_independent_of_saved_tool_publication(candidate_permissions, status):
    from rest_framework.exceptions import PermissionDenied

    scene = Scene.objects.create(name="Managed candidate scope")
    source, _ = _source("Managed source", scene)
    tool = _tool("Managed candidate tool", scene, fields=[_dynamic_field("business", source)])
    tool.status = status
    tool.save(update_fields=["status"])
    candidate_permissions.is_allowed.side_effect = lambda action, *args, **kwargs: action == ActionEnum.MANAGE_SCENE
    candidate_permissions.has_action_any_permission.return_value = False
    directory = {"namespace": NAMESPACE, "scene_id": scene.scene_id}
    draft = {**directory, "data_source_uid": source.uid, "params": {}}

    with patch("services.web.bkbase.query.query_sync", return_value={"list": [{"value": 590, "label": "Managed"}]}):
        assert resources.ListToolDataSources().request(directory) == [
            {"uid": source.uid, "name": source.name, "parameter_schema": []}
        ]
        assert resources.QueryToolDataSource().request(draft) == {"items": [{"value": 590, "label": "Managed"}]}
        with pytest.raises(PermissionException):
            _query(tool, "business", scope_id=scene.scene_id)
        with pytest.raises(PermissionDenied):
            resources.QueryToolDataSource().request(
                {
                    "namespace": NAMESPACE,
                    "data_source_uid": source.uid,
                    "params": {},
                    "scope_type": "scene",
                    "scope_id": str(scene.scene_id),
                }
            )
        candidate_permissions.is_allowed.side_effect = None
        candidate_permissions.is_allowed.return_value = True
        assert _query(tool, "business", scope_id=scene.scene_id) == {"items": [{"value": 590, "label": "Managed"}]}


@pytest.mark.django_db
@pytest.mark.parametrize("role", ["scene", "platform"])
def test_dynamic_tool_management_without_scene_view_permission(candidate_permissions, role):
    scene = Scene.objects.create(name="Managed tool scope")
    source, _ = _source("Managed candidate", scene)
    scope = {"scope_type": "scene", "scope_id": str(scene.scene_id)}
    context = {"namespace": NAMESPACE, **({"scene_id": scene.scene_id} if role == "scene" else scope)}
    config = _config(_dynamic_field("business", source))
    candidate_permissions.is_allowed.side_effect = lambda action, *args, **kwargs: (
        role == "scene" and action == ActionEnum.MANAGE_SCENE
    )
    candidate_permissions.has_action_any_permission.side_effect = lambda action: (
        role == "platform" and action == ActionEnum.MANAGE_PLATFORM
    )

    assert [item["uid"] for item in resources.ListToolDataSources().request(context)] == [source.uid]
    items = [{"value": "590", "label": "Sandbox business"}]
    with (
        patch("services.web.bkbase.query.query_sync", return_value={"list": items}),
        patch(
            "services.web.tool.executor.tool.requests.request",
            return_value=UpstreamResponse("application/json", b'{"ready": true}'),
        ) as upstream,
    ):
        draft = {**context, "data_source_uid": source.uid, "params": {}}
        assert resources.QueryToolDataSource().request(draft) == {"items": items}
        debug = resources.ToolExecuteDebug().request(
            {
                **context,
                "tool_type": "api",
                "config": config,
                "params": {
                    "debug_stage": "full",
                    "tool_variables": [{"raw_name": "business", "value": "590"}],
                },
            }
        )
        assert debug["data"]["result"] == {"ready": True}
        assert debug["data"]["execution_id"]
        assert upstream.call_args.kwargs["json"] == {"business": "590"}

    if role == "scene":
        create, update = resources.CreateSceneScopeTool(), resources.UpdateSceneScopeTool()
        create_scope = update_scope = {"scene_id": scene.scene_id}
    else:
        create, update = resources.CreatePlatformSceneTool(), resources.UpdatePlatformSceneTool()
        create_scope = {**scope, "visibility": {"visibility_type": "specific_scenes", "scene_ids": [scene.scene_id]}}
        update_scope = scope
    saved = create.request(
        {"namespace": NAMESPACE, "name": "Managed dynamic tool", "tool_type": "api", "config": config, **create_scope}
    )
    config["api_config"]["url"] += "-updated"
    changed = update.request({"namespace": NAMESPACE, "uid": saved["uid"], "config": config, **update_scope})
    assert changed["version"] == 2

    tool = Tool.last_version_tool(saved["uid"])
    tool.status = PanelStatus.PUBLISHED
    tool.save(update_fields=["status"])
    with pytest.raises(PermissionException):
        resources.WebExecuteTool().request(
            {"namespace": NAMESPACE, **scope, "uid": tool.uid, "params": {"tool_variables": []}}
        )


@pytest.mark.django_db
@pytest.mark.parametrize("selected", [["alice", "bob"], "alice,bob", [" alice ", "bob "], " alice , bob "])
def test_multi_person_dependency_renders_the_same_sql_for_list_and_legacy_execution(candidate_permissions, selected):
    scene = Scene.objects.create(name="Multi-person dependency scope")
    source, _ = _source(
        "Multi-person dependency",
        scene,
        sql_template="SELECT 'a' AS value, 'A' AS label WHERE 'alice' IN ({{ bind_in('users') }})",
        schema=[
            {
                "name": "users",
                "value_type": "string_list",
                "required": True,
                "source": {"kind": "builtin", "field_category": "person_select", "multiple": True},
            }
        ],
    )
    tool = _tool(
        "Multi-person candidate tool",
        scene,
        fields=[_field("people", "person_select"), _dynamic_field("business", source, {"users": "people"})],
    )
    variables = [{"raw_name": "people", "value": selected}, {"raw_name": "business", "value": "a"}]
    with patch("services.web.bkbase.query.query_sync", return_value={"list": [{"value": "a", "label": "A"}]}) as query:
        assert _query(tool, "business", scope_id=scene.scene_id, params={"users": ["alice", "bob"]}) == {
            "items": [{"value": "a", "label": "A"}]
        }
        sources = ToolDataSources.for_consumer(
            NAMESPACE, ScopeContext("scene", scene.scene_id), ScopePermission("sample-operator")
        )
        sources.validate_execution(tool.config, [ToolVariable(**v) for v in variables], tool_uid=tool.uid)

    assert [call.args[0] for call in query.call_args_list] == [
        "SELECT 'a' AS value, 'A' AS label WHERE 'alice' IN ('alice', 'bob')"
    ] * 2

    request = ApiToolExecutor(tool.config).prepare_request({"tool_variables": variables})
    assert request["json"] == {"people": "alice,bob", "business": "a"}


@pytest.mark.parametrize("value", [["alice", "  "], ["alice,bob"], [None], [123], "alice,,bob"])
def test_multi_person_dependency_does_not_drop_or_coerce_invalid_entries(value):
    parameter = {"source": {"kind": "builtin", "field_category": "person_select", "multiple": True}}
    with pytest.raises(ValueError):
        ToolDataSources._bound_value(parameter, value)


def test_legacy_single_person_dependency_matches_api_request():
    parameter = {"source": {"kind": "builtin", "field_category": "person_select", "multiple": False}}
    value = [" alice "]
    executor = ApiToolExecutor(_config(_field("people", "person_select")))
    request = executor.prepare_request({"tool_variables": [{"raw_name": "people", "value": value}]})
    assert request["json"]["people"] == ToolDataSources._bound_value(parameter, value) == "alice"


@pytest.mark.django_db
def test_candidate_date_format_uses_the_same_local_boundary_for_query_and_execution(candidate_permissions, settings):
    settings.TIME_ZONE = "Asia/Shanghai"
    scene = Scene.objects.create(name="Candidate date scope")
    source, _ = _source(
        "Candidate date",
        scene,
        sql_template=(
            "SELECT 590 AS value, {{ date_format(-2, '%Y-%m-%d') }} AS label "
            "FROM fixture WHERE thedate = {{ date_format(-1, '%Y%m%d', 'int') }} "
            "AND dteventtimestamp >= {{ date_format(-1, 'epoch_ms') }} "
            "AND dteventtimestamp < {{ date_format(format='epoch_ms') }}"
        ),
    )
    tool = _tool("Candidate date", scene, fields=[_dynamic_field("business", source)])
    rows = [{"value": 590, "label": "2025-12-30"}]
    now = datetime(2025, 12, 31, 16, 0, 1, tzinfo=timezone.utc)
    with (
        patch("django.utils.timezone.now", return_value=now),
        patch("services.web.bkbase.query.query_sync", return_value={"list": rows}) as query,
    ):
        assert _query(tool, "business", scope_id=scene.scene_id) == {"items": rows}
        sources = ToolDataSources.for_consumer(
            NAMESPACE, ScopeContext("scene", scene.scene_id), ScopePermission("sample-operator")
        )
        sources.validate_execution(tool.config, [ToolVariable(raw_name="business", value=590)], tool_uid=tool.uid)

    assert [call.args[0] for call in query.call_args_list] == [
        "SELECT 590 AS value, '2025-12-30' AS label FROM fixture WHERE thedate = 20251231 "
        "AND dteventtimestamp >= 1767110400000 AND dteventtimestamp < 1767196800000"
    ] * 2


@pytest.mark.django_db
@pytest.mark.parametrize("multi_tenant", [False, True])
def test_candidate_uses_instance_bkbase_route_and_identity(candidate_permissions, settings, multi_tenant):
    """候选直调 SDK 跳过采集时，仍由 BKBase 公共链路选择网关和认证身份。"""
    settings.BKPAAS_MULTI_TENANT_MODE = multi_tenant
    settings.BK_TENANT_ID = settings.AUDIT_INSTANCE_TENANT_ID = "fixture"
    settings.BK_BASE_APIGW_NAME = "bk-base"
    settings.BK_RESOURCE = {
        "PLATFORM_AUTH_ENABLED": True,
        "PLATFORM_AUTH_ACCESS_USERNAME": "legacy_admin",
        "PLATFORM_AUTH_ACCESS_TOKEN": "legacy_token",
    }
    settings.API_TOOL_CANDIDATE_QUERY_TIMEOUT = 4
    scene = Scene.objects.create(name="Candidate route")
    source, _ = _source("Candidate route", scene)
    tool = _tool("Candidate route", scene, fields=[_dynamic_field("business", source)])
    rows = [{"value": "590", "label": "Sandbox business"}]
    response = requests.Response()
    response.status_code = 200
    response._content = json.dumps({"result": True, "code": "00", "data": {"list": rows}}).encode()
    with (
        patch("api.bk_base.default.BK_BASE_DEBUG_API_URL", "https://debug.test/"),
        patch("api.utils.APIGW_URL_FORMAT", "https://{api_name}.test/{stage}/"),
        patch("core.bk_api_base.get_admin_username", return_value="tenant_admin") as admin,
        patch("requests.sessions.Session.request", return_value=response) as send,
    ):
        assert _query(tool, "business", scope_id=scene.scene_id) == {"items": rows}

    send.assert_called_once()
    request = send.call_args.kwargs
    base = "https://bk-base.test/prod" if multi_tenant else "https://debug.test"
    assert request["url"] == base + settings.BKBASE_QUERY_SYNC_ACTION
    assert request["timeout"].total == 4
    assert "request_timeout" not in request["json"]
    assert request["json"]["sql"] == source.sql_template
    headers = request["headers"]
    auth = json.loads(headers["x-bkapi-authorization"])
    if multi_tenant:
        admin.assert_called_once_with("fixture")
        assert headers["X-Bk-Tenant-Id"] == "fixture"
        assert auth["bk_username"] == "tenant_admin"
        assert "access_token" not in auth
    else:
        admin.assert_not_called()
        assert "X-Bk-Tenant-Id" not in headers
        assert auth["bk_username"] == "legacy_admin"
        assert auth["access_token"] == "legacy_token"


@pytest.mark.django_db
def test_candidate_returns_all_rows_and_keeps_debug_query_timeout(candidate_permissions, settings):
    scene = Scene.objects.create(name="Candidate query timeout")
    source, _ = _source("Candidate query timeout", scene)
    tool = _tool("Candidate query timeout", scene, fields=[_dynamic_field("business", source)])
    settings.API_TOOL_CANDIDATE_QUERY_TIMEOUT = 4
    rows = [{"value": n, "label": str(n)} for n in range(5001)]

    with patch("services.web.bkbase.query.query_sync", return_value={"list": rows}) as query:
        assert _query(tool, "business", scope_id=scene.scene_id) == {"items": rows}
    query.assert_called_once_with(
        source.sql_template, debug=True, collect_data=False, scene="api_tool_candidate", request_timeout=4
    )


@pytest.mark.django_db
def test_admin_reuses_read_only_template_validation_and_allows_inactive_draft():
    from django.forms import modelform_factory

    from services.web.tool.admin import ToolDataSourceAdminForm

    form = modelform_factory(
        ToolDataSource,
        form=ToolDataSourceAdminForm,
        fields=("namespace", "name", "parameter_schema", "sql_template", "is_enabled"),
    )
    fields = {"namespace": "default", "name": "Candidate", "parameter_schema": "[]"}
    assert form(fields).is_valid()
    assert not form({**fields, "is_enabled": True}).is_valid()
    invalid = form({**fields, "sql_template": "DELETE FROM test", "is_enabled": True})
    assert "sql_template" in invalid.errors
    valid = form({**fields, "sql_template": "SELECT 1 AS value, {{ date_format() }} AS label", "is_enabled": True})
    assert valid.is_valid(), valid.errors


@pytest.mark.django_db
@pytest.mark.parametrize(
    "entry",
    [
        resources.PublishPlatformSceneTool,
        resources.PublishSceneScopeTool,
        resources.UpdatePlatformSceneTool,
        resources.UpdateSceneScopeTool,
    ],
)
def test_dynamic_tool_publish_rechecks_latest_source_authorization(candidate_permissions, entry):
    scene = Scene.objects.create(name="Publish scope")
    source, binding = _source("Candidate", scene)
    tool = _tool("Candidate", scene, fields=[_dynamic_field("value", source)])
    tool.status = PanelStatus.UNPUBLISHED
    tool.save(update_fields=["status"])
    request = {"uid": tool.uid, "status": "published"}
    if entry in {resources.PublishSceneScopeTool, resources.UpdateSceneScopeTool}:
        tool_binding = ResourceBinding.objects.get(resource_type=ResourceVisibilityType.TOOL, resource_id=tool.uid)
        tool_binding.binding_type = BindingType.SCENE_BINDING
        tool_binding.save(update_fields=["binding_type"])
        request["scene_id"] = scene.scene_id
    binding.binding_scenes.all().delete()
    with pytest.raises(ToolDataSourceDoesNotExist):
        entry().request(request)
    tool.refresh_from_db()
    assert tool.status == PanelStatus.UNPUBLISHED
    tool.status = PanelStatus.PUBLISHED
    tool.save(update_fields=["status"])
    assert entry().request(request)["uid"] == tool.uid
    tool.refresh_from_db()
    assert tool.status == PanelStatus.PUBLISHED


@pytest.mark.django_db
def test_directory_batches_bindings_and_requires_common_scene_across_dependencies():
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    first = Scene.objects.create(name="Candidate inherited permission")
    second = Scene.objects.create(name="Candidate independently visible")
    parent, _ = _source("Parent", first)
    schema = [
        {
            "name": "parent",
            "value_type": "string",
            "required": True,
            "source": {"kind": "platform", "uid": str(parent.uid)},
        }
    ]
    valid = {_source(f"Child {index}", first, second, schema=schema)[0].uid for index in range(12)}
    _source("No common scene", second, schema=schema)
    _source(
        "Missing parent",
        first,
        schema=[{**schema[0], "source": {"kind": "platform", "uid": "6c41faa1-f0ac-4ac9-96a4-2cb88e17864e"}}],
    )
    with CaptureQueriesContext(connection) as queries:
        result = ToolDataSources(NAMESPACE, {first.scene_id, second.scene_id}).list_sources()
    assert {source.uid for source in result} == valid | {parent.uid}
    assert len(queries) <= 4


@pytest.mark.django_db
def test_source_admin_rejects_other_namespace_and_double_quoted_binding_and_counts_latest_references():
    import json

    from django.contrib.admin import AdminSite
    from django.forms import modelform_factory

    from services.web.tool.admin import ToolDataSourceAdmin, ToolDataSourceAdminForm

    parent, _ = _source("Source referenced by one tool")
    copied_config = _config(_dynamic_field("input", parent))
    tool = Tool.objects.create(namespace=NAMESPACE, name="Used", version=1, tool_type="api", config=copied_config)
    another = Tool.objects.create(namespace=NAMESPACE, name="Older", version=1, tool_type="api", config=copied_config)
    Tool.objects.create(
        uid=another.uid, namespace=NAMESPACE, name="Newer", version=2, tool_type="api", config=_config()
    )
    Tool.objects.create(
        uid=tool.uid, namespace=NAMESPACE, name="Used latest", version=2, tool_type="api", config=copied_config
    )
    assert ToolDataSourceAdmin(ToolDataSource, AdminSite()).referencing_tool_count(parent) == 1
    form = modelform_factory(
        ToolDataSource,
        form=ToolDataSourceAdminForm,
        fields=("namespace", "name", "parameter_schema", "sql_template", "is_enabled"),
    )
    fields = {
        "namespace": NAMESPACE,
        "name": "Child",
        "is_enabled": True,
        "parameter_schema": json.dumps(
            [
                {
                    "name": "parent",
                    "value_type": "string",
                    "required": True,
                    "source": {"kind": "platform", "uid": str(parent.uid)},
                }
            ]
        ),
    }
    valid = form({**fields, "sql_template": "SELECT 1 AS value, {{ bind('parent') }} AS label"})
    assert valid.is_valid(), valid.errors
    invalid_sql = form({**fields, "sql_template": "SELECT 1 AS value, '{{ bind('parent') }}' AS label"})
    assert "sql_template" in invalid_sql.errors
    invalid_namespace = form(
        {**fields, "namespace": "different", "sql_template": "SELECT 1 AS value, {{ bind('parent') }} AS label"}
    )
    assert "parameter_schema" in invalid_namespace.errors
    invalid_draft = form({**fields, "namespace": "different", "is_enabled": False})
    assert "parameter_schema" in invalid_draft.errors


@pytest.mark.django_db
def test_source_binding_admin_checks_scene_inline_and_denies_system_association():
    from django.contrib.admin import AdminSite
    from django.forms import inlineformset_factory, modelform_factory
    from django.test import RequestFactory

    from services.web.scene.admin import (
        DataSourceBindingScenesFormSet,
        ResourceBindingSceneAdmin,
        ResourceBindingSystemAdminForm,
    )
    from services.web.scene.models import ResourceBindingSystem

    scene = Scene.objects.create(name="Inline candidate scope")
    _, binding = _source("Source whose binding needs a scene", scene)
    relation = binding.binding_scenes.get()
    formset = inlineformset_factory(
        ResourceBinding,
        ResourceBindingScene,
        formset=DataSourceBindingScenesFormSet,
        fields=("scene",),
    )
    data = {
        "binding_scenes-TOTAL_FORMS": "1",
        "binding_scenes-INITIAL_FORMS": "1",
        "binding_scenes-0-id": str(relation.pk),
        "binding_scenes-0-scene": str(scene.pk),
    }
    assert formset(data, instance=binding).is_valid()
    assert not formset({**data, "binding_scenes-0-DELETE": "on"}, instance=binding).is_valid()
    form = modelform_factory(
        ResourceBindingSystem, form=ResourceBindingSystemAdminForm, fields=("binding", "system_id")
    )
    assert "binding" in form({"binding": binding.pk, "system_id": "example"}).errors
    assert (
        not ResourceBindingSceneAdmin(ResourceBindingScene, AdminSite())
        .get_queryset(RequestFactory().get("/"))
        .exists()
    )


def test_submit_url_reserves_query_name_only_for_dynamic_query_targets():
    field = _dynamic_field("biz", SimpleNamespace(uid="c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91"))
    config = _config(field)
    config["api_config"]["url"] += "?biz=default"
    ApiToolConfig.model_validate(config)
    field["position"] = "query"
    with pytest.raises(ValueError, match="biz"):
        ApiToolConfig.model_validate(config)
    config["input_variable"] = [_field("biz", "input", position="query")]
    ApiToolConfig.model_validate(config)


@pytest.mark.parametrize("target", ["employee", "start", "end"])
@pytest.mark.parametrize("before", [True, False])
def test_dynamic_dependencies_reserve_each_request_target(target, before):
    source = SimpleNamespace(uid="c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91")
    account = _dynamic_field("account", source, {"rtx": "owner", "window": "period"})
    employee = _field("owner", "single_person_select", var_name="employee")
    period = _field("period", "time_range_select", split_config={"start_field": "start", "end_field": "end"})
    other = _field("other", "input", var_name=target)
    config = _config(account, employee, period)
    config["input_variable"].insert(0 if before else 3, other)
    with pytest.raises(ValueError, match=rf"body\.{target}"):
        ApiToolConfig.model_validate(config)
    other["position"] = "query"
    ApiToolConfig.model_validate(config)


def test_dynamic_dependency_rejects_static_url_and_duplicate_split_names():
    source = SimpleNamespace(uid="c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91")
    period = _field(
        "period", "time_range_select", position="query", split_config={"start_field": "a", "end_field": "b"}
    )
    config = _config(_dynamic_field("account", source, {"window": "period"}), period)
    config["api_config"]["url"] += "?b=old"
    with pytest.raises(ValueError, match="Query"):
        ApiToolConfig.model_validate(config)
    period["split_config"]["end_field"] = "a"
    with pytest.raises(ValueError, match=r"query\.a"):
        ApiToolConfig.model_validate(config)


@pytest.mark.parametrize("target", ["selected", "dependency"])
def test_ieop_rejects_dynamic_data_body_without_changing_legacy_inputs(target):
    source = SimpleNamespace(uid="c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91")
    selected = _dynamic_field("selected", source, {"owner": "owner"})
    owner = _field("owner", "single_person_select")
    config = _config(selected, owner)
    config["api_config"]["auth_config"] = {
        "method": "ieop_auth",
        "config": {"app_code": "sample", "app_secret": "test", "secret_id": "sample", "secret_key": "test"},
    }
    (selected if target == "selected" else owner)["var_name"] = "data"
    with pytest.raises(ValueError, match=r"body\.data"):
        ApiToolConfig.model_validate(config)
    # 普通输入仍保留 IEOP 对 data 字符串的历史解包行为。
    config["input_variable"] = [_field("data", "input")]
    ApiToolConfig.model_validate(config)


@pytest.mark.parametrize("target", ["before", "after", "dynamic", "time", "page", "page_size", "auth"])
def test_dynamic_field_reserves_its_final_request_target(target):
    source = SimpleNamespace(uid="c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91")
    field = _dynamic_field("biz", source)
    other = _field("other", "input", var_name="biz")
    config = _config(field)
    if target == "auth":
        field["var_name"] = "operator"
        config["api_config"]["auth_config"] = {
            "method": "ieop_auth",
            "config": {"app_code": "sample", "app_secret": "test", "secret_id": "sample", "secret_key": "test"},
        }
    elif target in ("page", "page_size"):
        page = {
            "list_field": {"json_path": "rows", "raw_name": "rows", "display_name": "Rows"},
            "total_field": {"json_path": "total", "raw_name": "total", "display_name": "Total"},
            "page_param": {"raw_name": "page", "var_name": "page"},
            "page_size_param": {"raw_name": "size", "var_name": "size"},
            "position": "body",
        }
        page[f"{target}_param"]["var_name"] = "biz"
        config["output_config"].update(enable_pagination=True, pagination_config=[page])
    else:
        if target == "dynamic":
            other = {**_dynamic_field("other", source), "var_name": "biz"}
        elif target == "time":
            other = _field("period", "time_range_select", split_config={"start_field": "start", "end_field": "biz"})
        config["input_variable"].insert(0 if target == "before" else 1, other)

    with pytest.raises(ValueError, match=rf"body\.{field['var_name']}"):
        ApiToolConfig.model_validate(config)
    field["position"] = "query"
    ApiToolConfig.model_validate(config)


@pytest.mark.django_db
def test_saved_dynamic_tool_rejects_invalid_inputs_and_conflicting_mappings_before_query(candidate_permissions):
    scene = Scene.objects.create(name="Input contract")
    source, _ = _source("Input source", scene)
    tool = _tool("Input test", scene, fields=[_dynamic_field("biz", source)])
    body = {
        "namespace": NAMESPACE,
        "uid": tool.uid,
        "scope_type": "scene",
        "scope_id": str(scene.scene_id),
        "params": {"tool_variables": [{"value": "private-test-value"}]},
    }
    with (
        patch("services.web.bkbase.query.query_sync") as query,
        patch("services.web.tool.executor.tool.requests.request") as upstream,
    ):
        with pytest.raises(ValidationError, match=r"params.tool_variables.0.raw_name") as error:
            resources.WebExecuteTool().request(body)
        assert "private-test-value" not in str(error.value)
        tool.config["input_variable"].append(_field("other", "input", var_name="biz"))
        tool.save(update_fields=["config"])
        body["params"]["tool_variables"] = [{"raw_name": "biz", "value": 590}, {"raw_name": "other", "value": "other"}]
        with pytest.raises(ValidationError, match="配置无效"):
            resources.WebExecuteTool().request(body)
    query.assert_not_called()
    upstream.assert_not_called()
    assert not ToolExecution.objects.filter(tool_uid=tool.uid).exists()


@pytest.mark.django_db
def test_saved_candidates_check_hidden_dependencies_before_query(candidate_permissions):
    scene = Scene.objects.create(name="Restricted accounts")
    candidate_permissions.get_authorized_resource_ids.return_value = [str(scene.scene_id)]
    source, _ = _source(
        "Accounts by owner",
        scene,
        schema=[
            {"name": name, "required": False, "source": {"kind": "builtin", "field_category": "single_person_select"}}
            for name in ("rtx", "unbound")
        ],
    )
    owner = _field("employee", "single_person_select", is_show=False, required=False, default_value="original")
    tool = _tool("Restricted", scene, fields=[owner, _dynamic_field("account", source, {"rtx": "employee"})])
    tool.config["default_value_overrides"] = {"scenes": {str(scene.scene_id): {"employee": "alice"}}}
    tool.save()
    with patch("services.web.bkbase.query.query_sync", return_value={"list": []}) as query:
        for params in ({"rtx": "bob"}, {"rtx": "original"}, {}, {"rtx": None}, {"rtx": ""}):
            with pytest.raises(ValidationError, match="employee"):
                _query(tool, "account", scope_id=scene.scene_id, params=params)
        with pytest.raises(ValidationError, match="未绑定"):
            _query(tool, "account", scope_id=scene.scene_id, params={"rtx": "alice", "unbound": "bob"})
        with pytest.raises(ValidationError, match="employee"):
            resources.WebExecuteTool().request(
                {
                    "namespace": NAMESPACE,
                    "uid": tool.uid,
                    "scope_type": "scene",
                    "scope_id": str(scene.scene_id),
                    "params": {"tool_variables": [{"raw_name": "account", "value": "590"}]},
                }
            )
        query.assert_not_called()
        _query(tool, "account", scope_id=scene.scene_id, params={"rtx": "alice"})
        query.assert_called_once()

        owner["is_show"] = True
        tool.save()
        _query(tool, "account", scope_id=scene.scene_id, params={"rtx": "bob"})
        assert query.call_count == 2


@pytest.mark.django_db
@pytest.mark.parametrize("hidden, cross_scene", [(True, False), (False, False), (True, True)])
def test_child_candidates_revalidate_parent_with_its_own_dependencies(candidate_permissions, hidden, cross_scene):
    scene = Scene.objects.create(name="Business owner")
    scenes = [scene]
    if cross_scene:
        scenes.extend([Scene.objects.create(name="Second"), Scene.objects.create(name="Outside business")])
    scope = {"scope_type": "cross_scene"} if cross_scene else {"scope_id": scene.scene_id}
    candidate_permissions.is_allowed.side_effect = lambda action, *args, **kwargs: action == ActionEnum.VIEW_SCENE
    candidate_permissions.has_action_any_permission.return_value = False
    candidate_permissions.get_authorized_resource_ids.return_value = [str(item.scene_id) for item in scenes]
    business, _ = _source(
        "Business",
        *scenes[:2],
        sql_template="SELECT id AS value, name AS label FROM business WHERE owner = {{ bind('rtx') }}",
        schema=[
            {"name": "rtx", "required": True, "source": {"kind": "builtin", "field_category": "single_person_select"}}
        ],
    )
    account, _ = _source(
        "Account",
        *scenes,
        sql_template="SELECT id AS value, name AS label FROM account WHERE biz = {{ bind('cc_id') }}",
        schema=[{"name": "cc_id", "required": True, "source": {"kind": "platform", "uid": str(business.uid)}}],
    )
    tool = _tool(
        "Business accounts",
        *scenes,
        fields=[
            _field("employee", "single_person_select", is_show=not hidden, default_value="original"),
            _dynamic_field("business", business, {"rtx": "employee"}),
            _dynamic_field("account", account, {"cc_id": "business"}),
        ],
    )
    overrides = {str(item.scene_id): {"employee": "alice"} for item in scenes[:2]}
    if cross_scene:
        # 第三个场景能看工具和账号源，却看不到业务源，不能参与隐藏条件取值。
        overrides[str(scenes[2].scene_id)] = {"employee": "other"}
    tool.config["default_value_overrides"] = {"scenes": overrides}
    tool.save()
    context = {} if hidden else {"parent_values": {"employee": "alice"}}
    parent = {"list": [{"value": 1, "label": "Business"}]}
    child = {"list": [{"value": "a", "label": "Account"}]}
    with patch("services.web.bkbase.query.query_sync", side_effect=[parent, parent, child]) as query:
        with pytest.raises(ValidationError, match="business"):
            _query(tool, "account", **scope, params={"cc_id": 2}, **context)
        query.assert_called_once()
        assert "FROM business WHERE owner = 'alice'" in query.call_args.args[0]
        assert _query(tool, "account", **scope, params={"cc_id": 1}, **context) == {"items": child["list"]}
        assert "FROM account WHERE biz = 1" in query.call_args.args[0]

    with patch("services.web.bkbase.query.query_sync") as query:
        invalid = {"parent_values": {"employee": "other"}} if hidden else {}
        with pytest.raises(ValidationError, match="employee" if hidden else "rtx"):
            _query(tool, "account", **scope, params={"cc_id": 1}, **invalid)
        with pytest.raises(ValidationError, match="business"):
            _query(tool, "account", **scope, params={"cc_id": 2}, parent_values={"business": 1})
        if cross_scene:
            overrides[str(scenes[1].scene_id)] = {"employee": "bob"}
            tool.save()
            with pytest.raises(ValidationError, match="employee"):
                _query(tool, "account", **scope, params={"cc_id": 1})
        query.assert_not_called()


@pytest.mark.django_db
def test_candidate_checks_ancestors_in_order_and_skips_unused_branches(candidate_permissions):
    scene = Scene.objects.create(name="Three selectors")
    source, _ = _source("First", scene)
    fields = [_dynamic_field("first", source)]
    for name, parent in (("second", "first"), ("third", "second")):
        source, _ = _source(
            name,
            scene,
            sql_template=f"SELECT id AS value, name AS label FROM {name} "
            "{% if has('id') %}WHERE parent = {{ bind('id') }}{% endif %}",
            schema=[{"name": "id", "required": False, "source": {"kind": "platform", "uid": str(source.uid)}}],
        )
        fields.append(_dynamic_field(name, source, {"id": parent}))
    tool = _tool("Nested", scene, fields=fields)
    rows = [{"value": 0, "label": "Zero"}]
    with patch("services.web.bkbase.query.query_sync", return_value={"list": rows}) as query:
        _query(tool, "third", scope_id=scene.scene_id, params={"id": 0}, parent_values={"first": 0})
        calls = [call.args[0] for call in query.call_args_list]
        assert len(calls) == 3
        assert "Sandbox business" in calls[0]
        assert "FROM second WHERE parent = 0" in calls[1]
        assert "FROM third WHERE parent = 0" in calls[2]
        query.reset_mock()
        _query(tool, "third", scope_id=scene.scene_id, params={})
        query.assert_called_once()
        assert "FROM third" in query.call_args.args[0]


@pytest.mark.django_db
@pytest.mark.parametrize("unlisted", ["1", True, 2])
def test_child_candidates_reject_invalid_parent_before_child_query(account_tool, unlisted):
    tool, scene = account_tool
    with patch("services.web.bkbase.query.query_sync", return_value={"list": [{"value": 1, "label": "Game"}]}) as query:
        with pytest.raises(ValidationError, match="game_biz"):
            _query(tool, "account", scope_id=scene.scene_id, params={**ACCOUNT_PARAMS, "cc_id": unlisted})
        query.assert_called_once()
        assert "Sandbox business" in query.call_args.args[0]


@pytest.mark.django_db
def test_single_person_dependency_uses_one_rtx_for_candidates_and_execution(candidate_permissions):
    scene = Scene.objects.create(name="single person scope")
    source, _ = _source(
        "single person accounts",
        scene,
        sql_template="SELECT '1' AS value, 'Account' AS label WHERE owner = {{ bind('rtx') }}",
        schema=[
            {
                "name": "rtx",
                "value_type": "string",
                "required": True,
                "source": {"kind": "builtin", "field_category": "single_person_select"},
            }
        ],
    )
    field = _field("owner", "single_person_select", default_value=" alice ")
    fields = [field, _dynamic_field("account", source, {"rtx": "owner"})]
    tool = _tool("single person tool", scene, fields=fields)
    variable = ApiToolConfig.model_validate(_config(*fields)).input_variable[0]
    assert variable.default_value == "alice"
    parser = ApiVariableParser(variable)
    assert parser.parse(" alice ") == "alice"
    with patch(
        "services.web.bkbase.query.query_sync", return_value={"list": [{"value": "1", "label": "Account"}]}
    ) as query:
        _query(tool, "account", scope_id=scene.scene_id, params={"rtx": "alice"})
        assert "owner = 'alice'" in query.call_args.args[0]
        for value in (["alice"], "alice,bob", 123):
            with pytest.raises(ValidationError):
                _query(tool, "account", scope_id=scene.scene_id, params={"rtx": value})
            with pytest.raises(InvalidVariableFormatError):
                parser.parse(value)
            with pytest.raises(ValueError):
                ApiToolConfig.model_validate(_config({**field, "default_value": value}))
        query.assert_called_once()


@pytest.mark.parametrize("metadata", [{}, {"value_type": "string_list"}, {"value_type": "legacy"}])
def test_candidate_sql_types_and_admin_samples_come_from_components(metadata):
    def param(name, category, **extra):
        return {
            "name": name,
            "required": True,
            "source": {"kind": "builtin", "field_category": category},
            **metadata,
            **extra,
        }

    params = [
        param("number", "number_input"),
        param("time", "time_select"),
        param("range", "time_range_select", split_config={"start_field": "a", "end_field": "b"}),
        param("person", "person_select"),
        param("team", "person_select"),
        param("optional", "single_person_select", required=False),
        {
            "name": "parent",
            "source": {"kind": "platform", "uid": "c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91"},
            "required": True,
            **metadata,
        },
    ]
    params[4]["source"]["multiple"] = True
    serializer = ToolDataSourceParameterSerializer(data=params, many=True)
    assert serializer.is_valid(), serializer.errors
    assert serializer.data == params
    source = ToolDataSource(
        name="fixture",
        parameter_schema=params,
        sql_template=(
            "SELECT {{ bind('number') }}, {{ bind('time') }}, {{ bind('a') }}, {{ bind('b') }}, {{ bind('parent') }}"
        ),
    )
    sources = ToolDataSources(NAMESPACE, [])
    assert sources.validate_template(source)
    values = {
        "number": 0.5,
        "time": 0,
        "range": [0, 1000],
        "person": ["a"],
        "team": "a,b",
        "optional": "   ",
        "parent": False,
    }
    actual = sources._params(source, values, "test")
    assert actual == {"number": 0.5, "time": 0, "a": 0, "b": 1000, "person": "a", "team": ["a", "b"], "parent": False}
    assert actual["parent"] is False
    for key, value in (
        ("number", True),
        ("time", "123"),
        ("range", [None, 1]),
        ("person", ["a", "b"]),
        ("parent", "  "),
    ):
        with pytest.raises(ValidationError, match=key):
            sources._params(source, {**values, key: value}, "test")


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["submit", "full", "execute"])
def test_empty_optional_person_and_dynamic_selection_are_not_sent(candidate_permissions, stage):
    scene = Scene.objects.create(name="Optional inputs")
    source, _ = _source("Optional source", scene)
    fields = [
        _field("owner", "single_person_select", required=False, default_value=""),
        {**_dynamic_field("choice", source), "required": False, "default_value": "stored"},
    ]
    tool = _tool("Optional test", scene, fields=fields)
    params = {"tool_variables": [{"raw_name": "owner", "value": ""}, {"raw_name": "choice", "value": " "}]}
    with patch("services.web.bkbase.query.query_sync") as query, patch(
        "services.web.tool.executor.tool.requests.request",
        return_value=UpstreamResponse("application/json", b'{"ok":true}'),
    ) as upstream:
        if stage == "execute":
            resources.WebExecuteTool().request(
                {
                    "namespace": NAMESPACE,
                    "uid": tool.uid,
                    "params": params,
                    "scope_type": "scene",
                    "scope_id": str(scene.scene_id),
                    "record_history": True,
                }
            )
        else:
            resources.ToolExecuteDebug().request(
                {
                    "namespace": NAMESPACE,
                    "tool_type": "api",
                    "config": tool.config,
                    "params": {**params, "debug_stage": stage},
                }
            )
        query.assert_not_called()
        upstream.assert_called_once()
        assert "json" not in upstream.call_args.kwargs
        if stage != "submit":
            assert ToolExecution.objects.get(namespace=NAMESPACE).input_data["summary"] == []


@pytest.mark.django_db
@pytest.mark.parametrize("management", [True, False], ids=["management", "execution"])
def test_candidate_blank_labels_fall_back_to_value(candidate_permissions, management):
    scene = Scene.objects.create(name="Candidate labels")
    source, _ = _source("Business", scene)
    rows = [
        {"value": "game", "label": ""},
        {"value": 0, "label": "  "},
        {"value": False, "label": None},
        {"value": 1.5, "label": "Named"},
        {"value": "zero", "label": 0},
        {"value": "flag", "label": False},
    ]
    with patch("services.web.bkbase.query.query_sync", return_value={"list": rows}):
        if management:
            result = resources.QueryToolDataSource().request(
                {"namespace": NAMESPACE, "data_source_uid": source.uid, "params": {}}
            )
        else:
            tool = _tool("Candidate labels", scene, fields=[_dynamic_field("game_biz", source)])
            result = _query(tool, "game_biz", scope_id=scene.scene_id)

    assert [item["label"] for item in result["items"]] == ["game", "0", "False", "Named", "0", "False"]
    for item, row in zip(result["items"], rows):
        assert item["value"] == row["value"]
        assert type(item["value"]) is type(row["value"])


@pytest.mark.django_db
@pytest.mark.parametrize("candidate", ["", "   ", float("inf"), float("nan"), None, [], {}])
def test_invalid_candidate_values_are_not_selectable(candidate_permissions, candidate):
    scene = Scene.objects.create(name="Invalid candidates")
    source, _ = _source("Invalid candidate", scene)
    with patch("services.web.bkbase.query.query_sync", return_value={"list": [{"value": candidate, "label": "test"}]}):
        with pytest.raises(ValidationError, match="value"):
            resources.QueryToolDataSource().request(
                {"namespace": NAMESPACE, "data_source_uid": source.uid, "params": {}}
            )


@pytest.mark.parametrize(
    "category",
    [
        "input",
        "number_input",
        "time_select",
        "time_range_select",
        "person_select",
        "single_person_select",
        "multiselect",
        "dynamic_select",
    ],
)
def test_api_component_empty_defaults_execution_and_history(category):
    field = _field("entry", category)
    blanks = [None, "", "  "]
    if category == "time_range_select":
        field["split_config"] = {"start_field": "from", "end_field": "to"}
        blanks.extend([[None, None], ["", " "], [" ", None]])
    if category == "dynamic_select":
        field["data_source"] = {"uid": "c28fa9de-af1f-4a27-8d1e-aa0ef7e82f91"}
    if category not in ("input", "number_input", "time_select"):
        blanks.append([])
    else:
        assert not api_input_is_empty(category, [])
    for value in (0, 0.0, False, "0", "false", "null", {}, [""], [None], " a "):
        assert not api_input_is_empty(category, value)
    for value in blanks:
        executor = ApiToolExecutor(_config({**field, "default_value": value}))
        variable = executor.config.input_variable[0]
        assert variable.default_value is None
        params = APIToolExecuteParams(tool_variables=[ToolVariable(raw_name="entry", value=value)])
        for submitted in (params, APIToolExecuteParams()):
            variable.required = True
            with pytest.raises(InputVariableMissingError, match="entry"):
                executor.prepare_request(submitted)
            variable.required = False
            assert "json" not in executor.prepare_request(submitted)
            assert input_summary(executor.config, submitted) == {"summary": []}


@pytest.mark.parametrize("value", [[None, 1], [0, " "], ["", 1000]])
def test_incomplete_time_range_is_invalid_even_when_optional(value):
    field = _field("period", "time_range_select", required=False, split_config={"start_field": "a", "end_field": "b"})
    with pytest.raises(ValueError):
        ApiToolConfig.model_validate(_config({**field, "default_value": value}))
    with pytest.raises(InvalidVariableFormatError):
        ApiToolExecutor(_config(field)).prepare_request({"tool_variables": [{"raw_name": "period", "value": value}]})


@pytest.mark.parametrize("category", ["single_person_select", "dynamic_select"])
def test_hidden_selection_checks_empty_against_permission_default(category):
    assert _values_are_equal_for_empty([], None, category)
    assert not _values_are_equal_for_empty([], "restricted", category)
    assert not _values_are_equal_for_empty(False, 0, category)
    assert not _values_are_equal_for_empty([""], None, category)


@pytest.mark.django_db
@pytest.mark.parametrize("selected, candidate", [(0, False), (False, 0)])
def test_dynamic_selection_separates_boolean_and_number(candidate_permissions, selected, candidate):
    scene = Scene.objects.create(name="Typed values")
    source, _ = _source("Typed", scene)
    sources = ToolDataSources(NAMESPACE, [scene.scene_id])
    config = _config(_dynamic_field("business", source))
    with patch(
        "services.web.bkbase.query.query_sync", return_value={"list": [{"label": "test", "value": candidate}]}
    ) as query:
        with pytest.raises(ValidationError, match="business.*必填"):
            sources.validate_execution(config, [ToolVariable(raw_name="business", value=[])])
        query.assert_not_called()
        with pytest.raises(ValidationError, match="失效"):
            sources.validate_execution(config, [ToolVariable(raw_name="business", value=selected)])


def test_nonempty_inputs_do_not_lose_precision_or_whitespace():
    executor = ApiToolExecutor(_config(_field("amount", "number_input"), _field("text", "input")))
    values = {"amount": 1.25, "text": " hello "}
    assert (
        executor.prepare_request({"tool_variables": [{"raw_name": k, "value": v} for k, v in values.items()]})["json"]
        == values
    )
