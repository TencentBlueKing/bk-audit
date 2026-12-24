"""在新 PULL Source 就绪后声明唯一的快照 Clean。

复用 Source provision 代次保存写意图；Source 继续停止，实际 ResultTable Ref 由下游验证。
"""
import re
import time
from copy import deepcopy

from bk_resource import api
from bk_resource.exceptions import APIRequestError, ValidateException
from django.core.exceptions import ImproperlyConfigured, ObjectDoesNotExist
from django.db import transaction

from api.bk_base_v4.default import CleanCreateRejected
from apps.exceptions import CoreException
from apps.meta.models import ResourceType, System
from apps.meta.utils.builtin_assets import (
    BUILTIN_ASSET_RESOURCE_TYPES,
    get_builtin_asset_system_id,
)
from core.exceptions import LockError
from services.web.bkbase import clean, snapshot_restore, source, storage
from services.web.bkbase.common import (
    get_native_resource_or_none,
    get_resource_or_none,
    operation_result,
    resource_lock,
    resource_params,
    snapshot_lock,
)
from services.web.bkbase.constants import (
    BKBASE_V4_MAX_POLLS,
    CleanRole,
    CleanState,
    TaskState,
)
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.databus.collector.snapshot.join.etl_storage import (
    AssetEtlStorageHandler,
    JoinDataEtlStorageHandler,
)
from services.web.databus.constants import JoinDataType, SnapshotRunningStatus
from services.web.databus.models import Snapshot
from services.web.entry.init.deploy_diagnostics import log_deploy_info, log_identifier


def snapshot_provision_identity(snapshot, operation):
    """用既有 ID 串起 Job 和 Worker，不展示来源声明或认证信息。"""
    identity = f"snapshot_id={snapshot.pk}，resource_type={log_identifier(snapshot.resource_type_id)}"
    if operation.get("operation_id"):
        identity += f"，operation_id={log_identifier(operation['operation_id'])}"
    if type(snapshot.bkbase_data_id) is int:
        identity += f"，raw_data_id={snapshot.bkbase_data_id}"
    return identity


def clean_rejection_diagnosis(rejection):
    """只使用 SDK 确认拒绝的业务码及固定短原因，不渲染历史自由文本。"""
    code = rejection.get("code") if isinstance(rejection, dict) else None
    if isinstance(code, str) and code in CleanCreateRejected.REASONS:
        return f"BKBase 明确拒绝 Clean 创建：HTTP 200，错误码={code}，{CleanCreateRejected.REASONS[code]}"
    return None


def _is_builtin_asset(snapshot):
    return (
        snapshot.join_data_type == JoinDataType.ASSET
        and snapshot.system_id == get_builtin_asset_system_id()
        and any(snapshot.resource_type_id == asset.id for asset in BUILTIN_ASSET_RESOURCE_TYPES)
    )


def _log_snapshot(snapshot, operation, message, *, ref=None):
    if not _is_builtin_asset(snapshot):
        return
    identity = snapshot_provision_identity(snapshot, operation)
    if isinstance(ref, dict):
        identity += f"，BKBase Ref={log_identifier(ref.get('namespace'))}/{log_identifier(ref.get('name'))}"
    log_deploy_info("[SnapshotProvision] %s｜%s", identity, message)


def _observed_phase(phase):
    return phase if phase in ("Pending", "Reconciling", "Ok", "Failed", "Terminating") else "未确认"


def observed_bkbase_error_evidence(error):
    """只从本次已收到的 HTTP 响应中提取固定形状的标识。"""
    status = getattr(error, "http_status", None)
    if not isinstance(error, APIRequestError) or type(status) is not int or not 100 <= status < 600:
        return ""
    response = [f"HTTP {status}"]
    data = getattr(error, "data", None)
    data = data if isinstance(data, dict) else {}
    code, trace_id = data.get("code"), data.get("trace_id")
    if type(code) in (int, str) and re.fullmatch(r"[0-9]{1,10}", str(code)):
        response.append(f"错误码={log_identifier(code)}")
    if isinstance(trace_id, str) and re.fullmatch(r"(?:[0-9a-fA-F]{16,64}|[0-9a-fA-F-]{36})", trace_id):
        response.append(f"trace_id={log_identifier(trace_id)}")
    return "，".join(response)


def _input_digest(snapshot, params, context, *, locked=False):
    """冻结已确认源绑定、快照配置和所选存储，避免过期操作发出或回写。"""
    binding = snapshot.bkbase_v4_resources
    operation = binding["source_provision"]
    if not source._provision_input_matches(snapshot, params, context, operation.get("digest")):
        raise BKBaseResourceMappingError(message="Snapshot PULL inputs changed after source provisioning")
    return source._replay_digest(
        {
            "snapshot": source._binding_snapshot_digest(
                snapshot, locked=locked, exclude_bindings=True, context=context
            ),
            "identity": {key: binding.get(key) for key in ("data_source", "data_id", "raw_data_id", "clean")},
        }
    )


def _transition(
    snapshot,
    operation,
    patch,
    *,
    verify=None,
    terminal=None,
    confirmed=None,
    logical_id=None,
    storage_statuses=None,
    retry=False,
):
    """只在同代次且输入未变时保存认领或观察结果。"""
    with transaction.atomic():
        latest = Snapshot.objects.select_for_update().get(pk=snapshot.pk)
        binding = deepcopy(latest.bkbase_v4_resources or {})
        if (
            latest.status != (SnapshotRunningStatus.FAILED if retry else SnapshotRunningStatus.PREPARING)
            or not isinstance(binding, dict)
            or binding.get("source_provision") != operation
            or binding.get("pending_action")
        ):
            return None
        if verify:
            params, context, expected = verify
            if _input_digest(latest, params, context, locked=True) != expected:
                raise BKBaseResourceMappingError(message="Snapshot Clean provisioning inputs changed")
        current = {**operation, **patch}
        if confirmed:
            for key, value in confirmed.items():
                binding[key] = {**binding.get(key, {}), **value} if key == "storages" else value
        binding["source_provision"] = current
        latest.bkbase_v4_resources = binding
        fields = ["bkbase_v4_resources"]
        if logical_id is not None:
            latest.bkbase_table_id = logical_id
            fields.append("bkbase_table_id")
        if retry:
            latest.status, latest.status_msg = SnapshotRunningStatus.PREPARING, ""
            fields.extend(["status", "status_msg"])
        if terminal:
            latest.status, latest.status_msg = SnapshotRunningStatus.FAILED, terminal
            fields.extend(["status", "status_msg"])
        for kind, state in (storage_statuses or {}).items():
            latest.storages.filter(storage_type=kind).update(status=state)
        if verify and current.get("clean_step"):
            # 本事务产出的逻辑表和存储状态属于本代次输出，同步刷新其输入锚点。
            current["clean_step"] = {
                **current["clean_step"],
                "input_digest": _input_digest(latest, params, context, locked=True),
            }
        latest.save(update_fields=fields)
    return current


def _verify_source(snapshot, params, context, operation):
    """核对停止的 Source、DataId 和清洗入口；一并返回 DataId 的真实观察状态。"""
    binding = snapshot.bkbase_v4_resources
    ref = source._replay_ref(context, binding.get("data_source"), "DataSource")
    data_ref = source._replay_ref(context, binding.get("data_id"), "DataId")
    raw_id = source._replay_raw_id(snapshot.bkbase_data_id)
    if operation.get("accepted_source") != ref or source._replay_raw_id(binding.get("raw_data_id")) != raw_id:
        raise BKBaseResourceMappingError(message="Source provision identity conflicts with Snapshot")
    current = api.bk_base_v4.data_source_get(**resource_params(context, ref, kind="DataSource"))
    if source._binding_resource_ref(context, current, "DataSource") != ref:
        raise BKBaseResourceMappingError(message="Source provision DataSource identity changed")
    spec = current["spec"]
    conn = source._replay_ref(context, spec.get("data_conn"), "DataConn")
    if (
        source._replay_raw_id(current["metadata"].get("labels", {}).get("raw_data_id")) != raw_id
        or source._replay_ref(context, spec.get("data_id"), "DataId") != data_ref
        or (conn["namespace"], conn["name"]) != (ref["namespace"], operation.get("conn_name"))
        or not isinstance(current.get("status"), dict)
        or not source._source_desires_stopped(current)
        or operation_result(current, ref, "observe")["task_state"] != TaskState.STOPPED
    ):
        raise BKBaseResourceMappingError(message="Snapshot Clean requires the verified stopped source")
    source.validate_source_provision_report(snapshot, params, conn["name"], spec.get("report_config"))
    step = operation.get("clean_step")
    if step:
        clean.validate_pull_clean_input(spec["report_config"], step["target_spec"]["rules"])
    data = api.bk_base_v4.data_id_get(namespace=data_ref["namespace"], name=data_ref["name"])
    if source._binding_resource_ref(context, data, "DataId") != data_ref:
        raise BKBaseResourceMappingError(message="Source provision DataId identity changed")
    status = data.get("status")
    phase = status.get("phase") if isinstance(status, dict) else None
    if phase in ("Failed", "Terminating"):
        _log_snapshot(snapshot, operation, f"DataId 回读 phase={phase}；未继续推进 Clean 或入库。", ref=data_ref)
        raise BKBaseResourceMappingError(message="Source provision DataId failed")
    return (current if phase == "Ok" else None), phase


def _build_spec(snapshot, report_config):
    """复用既有 Asset/Basic 规则构造，每个快照只声明一个 Clean。"""
    system = System.objects.get(system_id=snapshot.system_id)
    resource_type = ResourceType.objects.get(system_id=snapshot.system_id, resource_type_id=snapshot.resource_type_id)
    handler_class = {JoinDataType.ASSET: AssetEtlStorageHandler, JoinDataType.BASIC: JoinDataEtlStorageHandler}
    handler = handler_class[snapshot.join_data_type](
        snapshot.bkbase_data_id, system, resource_type, None, snapshot=snapshot, pull_report_config=report_config
    )
    config = handler.clean_config
    spec = clean.build_clean_spec(
        config,
        data_ref=snapshot.bkbase_v4_resources["data_id"],
        logical_id=clean.declared_result_table_id(config),
        rt_owner=True,
    )
    revision = int(time.time() * 1000)
    spec.update(config_revision=revision, deploy_revision=revision, desired_status=CleanState.RUNNING)
    return spec


def _wait(snapshot, operation, verify=None, *, waiting_for, ref=None, phase=None, response=""):
    count = operation.get("clean_poll_count", 0) + 1
    patch = {"clean_poll_count": count}
    message = None
    if count >= BKBASE_V4_MAX_POLLS:
        downstream = bool(snapshot.bkbase_v4_resources.get("clean_ready"))
        patch["stage"] = "clean_ready" if downstream else "clean_failed"
        message = (
            "Snapshot storage provisioning observation timed out"
            if downstream
            else "Snapshot Clean provisioning observation timed out"
        )
        steps = operation.get("storage_steps", {}).values() if downstream else [operation.get("clean_step", {})]
        if any(step and step.get("accepted") is None for step in steps):
            message += "; creation outcome unknown, automatic retry disabled"
            if not downstream:
                patch["stage"] = "clean_unknown"
    current = _transition(snapshot, operation, patch, verify=verify, terminal=message)
    if current and (count == 1 or message):
        evidence = f"回读返回 {response}；未记录可展示的错误原因" if response else f"最后回读 phase={_observed_phase(phase)}；未记录可展示的上游错误"
        submit = "" if operation.get("clean_step") else "；未记录 Clean 提交"
        observation = f"观察超时（已观察 {count} 次）" if message else f"尚未就绪（第 {count} 次观察）"
        _log_snapshot(snapshot, current, f"{waiting_for}{observation}；{evidence}{submit}。", ref=ref)


def _submit(snapshot, context, operation, ref, verify, spec):
    if snapshot.bkbase_v4_resources.get("clean"):
        raise BKBaseResourceMappingError(message="New Snapshot already has another Clean binding")
    params = resource_params(context, ref, kind="Clean")
    if get_resource_or_none(api.bk_base_v4.clean_get, **params) is not None:
        raise BKBaseResourceMappingError(message="Clean exists without this Snapshot provision intent")
    step = {
        "ref": ref,
        "input_digest": verify[2],
        "target_keys": sorted(spec),
        "target_digest": source._replay_digest(spec),
        "target_spec": deepcopy(spec),
        "accepted": None,
    }
    claimed = _transition(snapshot, operation, {"clean_step": step, "clean_poll_count": 0}, verify=verify)
    if not claimed:
        return
    _log_snapshot(
        snapshot,
        claimed,
        "已回读原 DataSource 停止、DataId=Ok，沿用已登记来源。",
        ref=snapshot.bkbase_v4_resources.get("data_source"),
    )
    _log_snapshot(snapshot, claimed, "已登记本代 Clean 创建请求，开始提交。", ref=ref)
    try:
        result = api.bk_base_v4.clean_create(
            tenant=params["tenant"], namespace=params["namespace"], metadata=params, spec=spec, status=None
        )
    except CleanCreateRejected as error:
        rejected = {**step, "accepted": False, "rejection": error.rejection}
        current = _transition(
            snapshot,
            claimed,
            {"stage": "clean_failed", "clean_step": rejected},
            verify=verify,
            terminal=str(error),
        )
        if current:
            _log_snapshot(snapshot, current, clean_rejection_diagnosis(error.rejection) or "Clean 创建失败。", ref=ref)
        return
    except (APIRequestError, ValidateException) as error:
        # 此处已持久化认领；重入只读取该 Ref。
        response = observed_bkbase_error_evidence(error) or "未记录可展示的上游响应"
        _log_snapshot(snapshot, claimed, f"Clean 受理结果未确认（{response}）；只观察原 Ref，不自动补发。", ref=ref)
        return
    if not clean.clean_create_receipt_matches(ref, result):
        _log_snapshot(snapshot, claimed, "Clean 回执无法确认归属；只观察原 Ref，不自动补发。", ref=ref)
        return
    status = result.get("status")
    receipt = {**step, "accepted": True, "history_id": (status or {}).get("history_id")}
    current = _transition(snapshot, claimed, {"clean_step": receipt}, verify=verify)
    if current:
        phase = _observed_phase((status or {}).get("phase"))
        _log_snapshot(snapshot, current, f"Clean 已受理，回执 phase={phase}；等待回读确认运行。", ref=ref)


def _matches_clean_target(step, actual):
    """只归一已确认的算子默认回显，旧认领没有声明原像时仍严格比较。"""
    observed = {key: actual.get(key) for key in step["target_keys"]}
    declared = step.get("target_spec")
    if not isinstance(declared, dict):
        return source._replay_digest(observed) == step["target_digest"]
    if sorted(declared) != step["target_keys"] or source._replay_digest(declared) != step["target_digest"]:
        return False
    expected_fields = {key: value for key, value in declared.items() if key != "rules"}
    actual_fields = {key: value for key, value in observed.items() if key != "rules"}
    return source._replay_digest(expected_fields) == source._replay_digest(actual_fields) and clean._same_clean_rules(
        declared.get("rules"), observed.get("rules"), strict_types=True
    )


def _observe(snapshot, context, operation, ref, verify):
    step = operation["clean_step"]
    current = get_resource_or_none(api.bk_base_v4.clean_get, **resource_params(context, ref, kind="Clean"))
    if current is None or not isinstance(current.get("status"), dict):
        _wait(snapshot, operation, verify, waiting_for="Clean 回读", ref=ref)
        return
    binding = snapshot.bkbase_v4_resources
    logical_id = clean._existing_clean_table_id(
        context, ref, current, raw_id=snapshot.bkbase_data_id, data_ref=binding["data_id"], source_role="new"
    )
    if not _matches_clean_target(step, current["spec"]):
        raise BKBaseResourceMappingError(message="Snapshot Clean differs from its declared configuration")
    observed = operation_result(current, ref, "observe")
    state = observed["task_state"]
    # history_id是最新历史记录，运行收敛会改变它；就绪按本代声明和实际状态确认。
    if state == TaskState.FAILED:
        if _transition(snapshot, operation, {"stage": "clean_failed"}, verify=verify, terminal="Snapshot Clean failed"):
            _log_snapshot(snapshot, operation, "Clean 回读确认 Failed；未记录可展示的上游原因。", ref=ref)
    elif state == TaskState.RUNNING:
        rt_ref = clean._verified_result_table_ref(context, binding, logical_id)
        if not binding.get("result_table") and rt_ref["namespace"] != ref["namespace"]:
            raise BKBaseResourceMappingError(message="New Snapshot ResultTable is outside its Clean project")
        confirmed = _transition(
            snapshot,
            operation,
            {"stage": "clean_ready"},
            verify=verify,
            logical_id=logical_id,
            confirmed={
                "clean": ref,
                "clean_role": CleanRole.OWNER,
                "clean_ready": True,
                "result_table_id": logical_id,
                "result_table": rt_ref,
            },
        )
        if confirmed:
            _log_snapshot(snapshot, confirmed, "Clean 已确认就绪，ResultTable 已回读验证；等待入库。", ref=ref)
    else:
        _wait(snapshot, operation, verify, waiting_for="Clean 回读", ref=ref, phase=observed["resource_phase"])


def _storage_handler(snapshot, kind):
    """复用实际资产或基础快照 Handler 的字段、周期及集群选择。"""
    system = System.objects.get(system_id=snapshot.system_id)
    resource_type = ResourceType.objects.get(system_id=snapshot.system_id, resource_type_id=snapshot.resource_type_id)
    handler = AssetEtlStorageHandler if snapshot.join_data_type == JoinDataType.ASSET else JoinDataEtlStorageHandler
    return handler(snapshot.bkbase_data_id, system, resource_type, kind, snapshot=snapshot)


def _storage_target(snapshot, context, handler):
    """与 configure_storage 使用同一转换及稳定引用，配置映射变化必须显式处理。"""
    params = handler.v4_storage_config
    cluster = storage.resolve_storage_cluster(
        context,
        audit_namespace=handler.system.namespace,
        storage_type=handler.storage_type,
        legacy_cluster_id=params["storage_cluster"],
    )
    rt_ref = snapshot.bkbase_v4_resources["result_table"]
    ref = storage.storage_ref(context, snapshot, rt_ref=rt_ref, cluster_ref=cluster, purpose=handler.storage_type)
    config = storage.convert_storage_config(params)
    if "auto_offset_reset" not in params:
        config.pop("autoOffsetReset", None)
    config.setdefault("tableInfo", {}).update(source=rt_ref, storage=cluster)
    return ref, config


def _create_storage(snapshot, context, operation, kind, handler, ref, target, verify, *, retry_failed=False):
    """存储锁内写前认领；超时或旧回包均不能重新创建或回写绑定。"""
    claimed = None
    step = None

    def claim(actual_ref, actual_target, old):
        nonlocal claimed, step
        if actual_ref != ref or actual_target != target:
            raise BKBaseResourceMappingError(message="Snapshot storage configuration changed before claim")
        if old is not None and not retry_failed:
            raise BKBaseResourceMappingError(message="DataStorage exists without this Snapshot provision intent")
        if retry_failed and (
            old is None
            or (old.get("status") or {}).get("phase") != "Failed"
            or storage._merge_spec(old["spec"], target) != old["spec"]
        ):
            raise BKBaseResourceMappingError(message="Failed storage retry requires the exact previous target")
        step = {"ref": ref, "target": target, "accepted": None}
        if retry_failed:
            step.update(retry_failed=True, previous_status=deepcopy(old["status"]), saw_transition=False)
        steps = {**operation.get("storage_steps", {}), kind: step}
        claimed = _transition(snapshot, operation, {"storage_steps": steps, "clean_poll_count": 0}, verify=verify)
        if not claimed:
            raise BKBaseResourceMappingError(message="Snapshot storage operation was superseded")
        action = "原 Ref 重试" if retry_failed else "首次创建"
        _log_snapshot(snapshot, claimed, f"已登记 {kind} DataStorage {action}请求，开始提交。", ref=ref)

    try:
        result = handler.create_storage(_before_write=claim, _bind_owner=False, _retry_failed=retry_failed)
    except (APIRequestError, ValidateException) as error:
        if claimed:
            response = observed_bkbase_error_evidence(error) or "未记录可展示的上游响应"
            _log_snapshot(snapshot, claimed, f"{kind} DataStorage 受理未确认（{response}）；继续观察原 Ref。", ref=ref)
        return
    if claimed:
        receipt = {**step, "accepted": True}
        if retry_failed and result.get("resource_phase") != "Pending":
            return
        current = _transition(
            snapshot, claimed, {"storage_steps": {**claimed["storage_steps"], kind: receipt}}, verify=verify
        )
        if current:
            _log_snapshot(snapshot, current, f"{kind} DataStorage 已受理；等待回读确认入库。", ref=ref)


def _should_retry_missing_storage(context, ref, step) -> bool:
    """仅在显式重试且平台原生返回不存在（HTTP 200 resource_not_found）时允许按原 Ref 重发。"""
    if not step.get("retry_allowed"):
        return False
    try:
        return (
            get_native_resource_or_none(
                api.bk_base_v4.data_storage_get, **resource_params(context, ref, kind="DataStorage")
            )
            is None
        )
    except APIRequestError:
        return False


def _advance_storages(snapshot, params, context, operation, verify):
    """每项存储以正式 GET 确认；全部就绪才转交首次 Source/Basic 启动。"""
    binding = snapshot.bkbase_v4_resources
    ref = binding["clean"]
    current = api.bk_base_v4.clean_get(**resource_params(context, ref, kind="Clean"))
    logical_id = clean._existing_clean_table_id(
        context, ref, current, raw_id=snapshot.bkbase_data_id, data_ref=binding["data_id"], source_role="new"
    )
    step = operation["clean_step"]
    if (
        logical_id != snapshot.bkbase_table_id
        or logical_id != binding["result_table_id"]
        or not _matches_clean_target(step, current["spec"])
        or clean._verified_result_table_ref(context, binding, logical_id) != binding["result_table"]
    ):
        raise BKBaseResourceMappingError(message="Snapshot Clean or ResultTable changed before activation")
    observed = operation_result(current, ref, "observe")
    state = observed["task_state"]
    if state == TaskState.FAILED:
        if _transition(
            snapshot, operation, {}, verify=verify, terminal="Snapshot Clean failed before Source activation"
        ):
            _log_snapshot(snapshot, operation, "启用 Source 前回读 Clean 为 Failed，未继续启用。", ref=ref)
        return
    if state != TaskState.RUNNING:
        _wait(snapshot, operation, verify, waiting_for="启用前 Clean 回读", ref=ref, phase=observed["resource_phase"])
        return
    selected = dict(snapshot.storages.values_list("storage_type", "status"))
    steps = operation.get("storage_steps", {})
    if (
        not selected
        or not isinstance(steps, dict)
        or not isinstance(binding.get("storages", {}), dict)
        or set(steps) - set(selected)
        or set(binding.get("storages", {})) - set(selected)
    ):
        raise BKBaseResourceMappingError(message="Snapshot storage selection is empty or changed")
    all_ready = True
    waiting = None
    for kind in sorted(selected):
        handler = _storage_handler(snapshot, kind)
        ref, target = _storage_target(snapshot, context, handler)
        step = steps.get(kind)
        if step is None:
            _create_storage(snapshot, context, operation, kind, handler, ref, target, verify)
            return
        if not isinstance(step, dict) or step.get("ref") != ref or step.get("target") != target:
            raise BKBaseResourceMappingError(message="Snapshot storage claim or cluster mapping changed")
        current = get_resource_or_none(
            api.bk_base_v4.data_storage_get, **resource_params(context, ref, kind="DataStorage")
        )
        if current is None:
            if _should_retry_missing_storage(context, ref, step):
                _create_storage(snapshot, context, operation, kind, handler, ref, target, verify)
                return
            all_ready = False
            # 未知受理先定位该 Ref；不对其他存储发新写。
            _wait(snapshot, operation, verify, waiting_for=f"{kind} DataStorage 回读", ref=ref)
            return
        if (
            source._binding_resource_ref(context, current, "DataStorage") != ref
            or not isinstance(current.get("status"), dict)
            or storage._merge_spec(current["spec"], target) != current["spec"]
        ):
            raise BKBaseResourceMappingError(message="Snapshot DataStorage differs from the declared target")
        state = operation_result(current, ref, "observe")["task_state"]
        if step.get("retry_allowed"):
            if state == TaskState.FAILED:
                _create_storage(snapshot, context, operation, kind, handler, ref, target, verify, retry_failed=True)
                return
            step = {key: value for key, value in step.items() if key != "retry_allowed"}
        if step.get("retry_failed"):
            previous = step["previous_status"]
            status = current["status"]
            if status.get("phase") in ("Pending", "Reconciling"):
                step = {**step, "saw_transition": True}
            new_time = status.get("start_time") and status.get("start_time") != previous.get("start_time")
            new_history = status.get("history_id") is not None and status.get("history_id") != previous.get(
                "history_id"
            )
            if not (step.get("accepted") is True and (new_time or new_history or step.get("saw_transition"))):
                state = None
        local = (
            SnapshotRunningStatus.RUNNING
            if state == TaskState.RUNNING
            else SnapshotRunningStatus.FAILED
            if state == TaskState.FAILED
            else SnapshotRunningStatus.PREPARING
        )
        next_step = {**step, "observed": state}
        if state == TaskState.RUNNING:
            next_step["accepted"] = True
        if next_step != steps[kind] or selected[kind] != local or binding.get("storages", {}).get(kind) != ref:
            confirmed = _transition(
                snapshot,
                operation,
                {"storage_steps": {**steps, kind: next_step}, "clean_poll_count": 0},
                verify=verify,
                confirmed={"storages": {kind: ref}},
                storage_statuses={kind: local},
                terminal=f"Snapshot {kind} storage failed" if state == TaskState.FAILED else None,
            )
            if confirmed:
                observed = {
                    TaskState.RUNNING: "回读确认就绪",
                    TaskState.FAILED: "回读确认 Failed；未记录可展示的上游原因",
                }.get(state, "本轮回读未确认就绪")
                _log_snapshot(snapshot, confirmed, f"{kind} DataStorage {observed}。", ref=ref)
            return
        all_ready = all_ready and state == TaskState.RUNNING
        if state != TaskState.RUNNING and waiting is None:
            waiting = (kind, ref, current["status"].get("phase"))
    if not all_ready:
        kind, ref, phase = waiting
        _wait(snapshot, operation, verify, waiting_for=f"{kind} DataStorage 回读", ref=ref, phase=phase)
        return
    handed_off = _transition(snapshot, operation, {"stage": "ready", "handoff_ready": True}, verify=verify)
    if handed_off:
        snapshot.refresh_from_db()
        try:
            snapshot_restore.prepare_initial(snapshot, params)
        except (CoreException, ImproperlyConfigured, ObjectDoesNotExist, KeyError, TypeError, ValueError) as error:
            message = (
                error.message if isinstance(error, BKBaseResourceMappingError) else "Snapshot Clean inputs are invalid"
            )
            if _transition(snapshot, handed_off, {"stage": "clean_ready"}, terminal=str(message)):
                _log_snapshot(snapshot, handed_off, "入库或首次启动无法继续；请核对本步骤的配置或资源回读。")
            return
        _log_snapshot(snapshot, handed_off, "Clean 和所选入库均已确认就绪，已转交首次启动；尚未确认 Source 已启用。")


def _rejected_clean_spec(step):
    """限定明确创建拒绝的重试使用原声明。"""
    rejection = step.get("rejection")
    code = rejection.get("code") if isinstance(rejection, dict) else None
    spec = step.get("target_spec")
    if (
        step.get("accepted") is not False
        or not isinstance(code, str)
        or code not in CleanCreateRejected.REASONS
        or not isinstance(spec, dict)
        or spec.get("result_table_source") != "new"
        or sorted(spec) != step.get("target_keys")
        or source._replay_digest(spec) != step.get("target_digest")
    ):
        raise BKBaseResourceMappingError(message="Initial Snapshot retry requires a verified Clean create rejection")
    return spec


def can_resume_before_clean(snapshot):
    """只接续原来源已落库、但从未认领过 Clean 的内置资产。"""
    binding = snapshot.bkbase_v4_resources
    if not isinstance(binding, dict):
        return False
    operation = binding.get("source_provision") or {}
    if not isinstance(operation, dict):
        return False
    return (
        _is_builtin_asset(snapshot)
        and snapshot.status == SnapshotRunningStatus.FAILED
        and operation.get("stage") in ("ready", "clean_failed")
        and bool(operation.get("operation_id"))
        and not operation.get("completed")
        and not operation.get("handoff_ready")
        and "clean_step" not in operation
        and not operation.get("storage_steps")
        and not binding.get("clean")
        and not binding.get("clean_ready")
        and not (binding.get("asset_etl_maintenance") or {}).get("active")
        and snapshot.bkbase_data_id is not None
        and isinstance(binding.get("data_source"), dict)
        and operation.get("accepted_source") == binding["data_source"]
        and isinstance(binding.get("data_id"), dict)
    )


def retry(snapshot, request_data, pull_handler, pre_check):
    """按原代次显式继续首次启动；结果未知时继续观察原 Ref。"""
    binding = snapshot.bkbase_v4_resources or {}
    operation = binding.get("source_provision") or {}
    if (
        snapshot.status != SnapshotRunningStatus.FAILED
        or operation.get("completed")
        or binding.get("pending_action")
        or (binding.get("source_replay") or {}).get("active")
        or request_data["join_data_type"] != snapshot.join_data_type
        or request_data["pull_type"] != snapshot.pull_type
        or set(request_data["storage_type"]) != set(snapshot.storages.values_list("storage_type", flat=True))
        or request_data.get("custom_config") not in (None, snapshot.custom_config)
    ):
        raise BKBaseResourceMappingError(message="Initial Snapshot retry requires the unchanged failed operation")
    if operation.get("handoff_ready"):
        return snapshot_restore.prepare(snapshot, request_data, pull_handler, pre_check, initial_start=True)
    step = operation.get("clean_step") or {}
    params = pull_handler.config
    context = source.source_provision_context(snapshot, params)
    if context is None:
        raise BKBaseResourceMappingError(message="Initial Snapshot retry inputs changed")
    expected = _input_digest(snapshot, params, context)
    if not can_resume_before_clean(snapshot) and step.get("input_digest") != expected:
        raise BKBaseResourceMappingError(message="Initial Snapshot retry inputs changed")
    pre_check()
    steps = {
        kind: (
            {**step, "retry_allowed": True}
            if step.get("observed") == TaskState.FAILED or step.get("accepted") is None
            else step
        )
        for kind, step in operation.get("storage_steps", {}).items()
    }
    patch = {
        "stage": "clean_ready" if binding.get("clean_ready") else "ready",
        "clean_poll_count": 0,
        "storage_steps": steps,
    }
    if step.get("rejection") is not None or step.get("accepted") is False:
        if operation.get("stage") != "clean_failed" or not operation.get("operation_id") or binding.get("clean"):
            raise BKBaseResourceMappingError(message="Initial Snapshot retry requires a failed unbound Clean")
        _rejected_clean_spec(step)
        patch["clean_step"] = {**step, "retry_allowed": True}
    elif operation.get("stage") == "clean_unknown" and step and not binding.get("clean"):
        # 原生查无 Clean 时允许在显式重试时继续观察或按原 Ref 重发，避免永久卡在 clean_unknown。
        patch["clean_step"] = {**step, "retry_allowed": True}
    if not _transition(snapshot, operation, patch, verify=(params, context, expected), retry=True):
        raise BKBaseResourceMappingError(message="Initial Snapshot retry was superseded")
    snapshot.refresh_from_db()
    return snapshot


def advance(snapshot, params):
    """接力新 Clean、入库和首次启动；每次写先认领，观察失败独立隔离。"""
    if transaction.get_connection().in_atomic_block:
        raise BKBaseResourceMappingError(message="Snapshot Clean provisioning requires no outer DB transaction")
    try:
        with snapshot_lock(snapshot.system_id, snapshot.resource_type_id):
            snapshot.refresh_from_db()
            binding = snapshot.bkbase_v4_resources or {}
            operation = binding.get("source_provision") or {}
            if (
                snapshot.status != SnapshotRunningStatus.PREPARING
                or operation.get("stage") not in ("ready", "clean_ready")
                or not operation.get("operation_id")
                or operation.get("completed")
                or binding.get("pending_action")
                or (binding.get("source_replay") or {}).get("active")
            ):
                return
            verify = None
            waiting_for = "DataSource/DataId 前置"
            try:
                context = source.source_provision_context(snapshot, params)
                if context is None:
                    raise BKBaseResourceMappingError(message="Snapshot PULL inputs changed after source provisioning")
                expected = _input_digest(snapshot, params, context)
                verify = (params, context, expected)
                step = operation.get("clean_step")
                if step is not None:
                    if not isinstance(step, dict) or step.get("input_digest") != expected:
                        raise BKBaseResourceMappingError(message="Snapshot Clean claim does not match current inputs")
                    ref = source._replay_ref(context, step.get("ref"), "Clean")
                    if ref["namespace"] != context["namespace"] or binding.get("clean") not in (None, ref):
                        raise BKBaseResourceMappingError(message="Snapshot Clean claim does not match its binding")
                current_source, phase = _verify_source(snapshot, params, context, operation)
                if current_source is None:
                    _wait(snapshot, operation, verify, waiting_for=waiting_for, ref=binding.get("data_id"), phase=phase)
                elif binding.get("clean_ready"):
                    waiting_for = "入库或首次启动"
                    _advance_storages(snapshot, params, context, operation, verify)
                elif step is not None:
                    waiting_for = "Clean 回读"
                    with resource_lock(context, ref):
                        if step.get("retry_allowed") is True:
                            if step.get("rejection") is not None or step.get("accepted") is False:
                                _submit(snapshot, context, operation, ref, verify, _rejected_clean_spec(step))
                            else:
                                existing_clean = get_native_resource_or_none(
                                    api.bk_base_v4.clean_get, **resource_params(context, ref, kind="Clean")
                                )
                                if existing_clean is not None:
                                    _observe(snapshot, context, operation, ref, verify)
                                else:
                                    spec = _build_spec(snapshot, current_source["spec"]["report_config"])
                                    _submit(snapshot, context, operation, ref, verify, spec)
                        else:
                            _observe(snapshot, context, operation, ref, verify)
                else:
                    waiting_for = "Clean 创建前检查"
                    spec = _build_spec(snapshot, current_source["spec"]["report_config"])
                    ref = clean.new_owner_clean_ref(context, spec["result_table_id"])
                    with resource_lock(context, ref):
                        _submit(snapshot, context, operation, ref, verify, spec)
            except (APIRequestError, ValidateException) as error:
                _wait(
                    snapshot, operation, verify, waiting_for=waiting_for, response=observed_bkbase_error_evidence(error)
                )
            except (CoreException, ImproperlyConfigured, ObjectDoesNotExist, KeyError, TypeError, ValueError) as error:
                message = (
                    error.message
                    if isinstance(error, BKBaseResourceMappingError)
                    else "Snapshot Clean inputs are invalid"
                )
                stage = "clean_ready" if binding.get("clean_ready") else "clean_failed"
                # 输入冲突仍保留原认领，显式重试不能绕过该摘要。
                if _transition(snapshot, operation, {"stage": stage}, terminal=str(message)):
                    _log_snapshot(snapshot, operation, f"{waiting_for}无法继续；请核对本步骤的配置或资源回读。")
    except (LockError, Snapshot.DoesNotExist):
        return
