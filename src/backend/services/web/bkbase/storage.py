"""管理结果表共享入库与显式集群引用。

入库资源按RT/目标集群/用途复用；数字旧集群ID不当作V4名字。
完整PUT在资源锁内保留未修改配置，单来源删除不清理共享存储。
"""

import hashlib
import json
import time
from copy import deepcopy

from bk_resource import api
from bk_resource.exceptions import APIRequestError
from bk_resource.settings import bk_resource_settings
from blueapps.utils.logger import logger
from django.db import IntegrityError, connection, transaction

from api.bk_base_v4.default import (
    InitDeadlineBeforeSend,
    init_deadline_remaining,
    is_init_deadline_before_send,
)
from api.bk_base_v4.serializers import RedisAssetCreateRequestSerializer
from api.bk_base_v4.tenant import get_bkbase_v4_platform_username
from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, System
from core.tenant import use_multi_tenant_mode
from services.web.bkbase.common import (
    get_bkbase_context,
    get_bkbase_version,
    get_native_resource_or_none,
    get_resource_or_none,
    legacy_call,
    operation_result,
    resource_lock,
    resource_params,
    stable_name,
    update_owner_binding,
)
from services.web.bkbase.constants import (
    BKBASE_V4_FLOW_CONFIG,
    BKBASE_V4_REDIS_BINDING,
    BKBASE_V4_STORAGE_CLUSTER_KINDS,
    BKBASE_V4_STORAGE_CLUSTER_MAP,
    BKBaseVersion,
    DorisDataModel,
    RedisRegistrationState,
    TaskState,
)
from services.web.bkbase.exceptions import (
    BKBaseResourceMappingError,
    RedisRegistrationPending,
)
from services.web.databus.constants import PluginSceneChoices
from services.web.databus.models import CollectorPlugin, RedisConfig
from services.web.entry.init.deploy_diagnostics import (
    in_deploy_init,
    log_deploy_result,
    log_identifier,
    set_deploy_failure,
)

# 网关找不到接口时不会转发 POST；普通 404、超时或 BKBase 业务报错都不能证明这一点。
_GATEWAY_ROUTE_NOT_FOUND = (404, "1640401")
_EVENT_STORAGE_CREATE_INTENT = "event_storage_create_intent"


def request_was_not_dispatched(error):
    """只信任初始化 deadline 和已知网关“路由不存在”这两类明确未转发证据。"""
    if is_init_deadline_before_send(error):
        return True
    if not isinstance(error, APIRequestError):
        return False
    detail = getattr(error, "data", {})
    code = getattr(error, "gateway_error_code", "")
    if not code and isinstance(detail, dict):
        code = str(detail.get("code", ""))
    return (getattr(error, "http_status", None), code) == _GATEWAY_ROUTE_NOT_FOUND


def clear_plugin_retry_marker_if_not_dispatched(owner, step, ref, error):
    """仅确凿未发送时撤销该插件步骤的重试认领。"""
    if not request_was_not_dispatched(error):
        return False
    marker_key = f"plugin_deploy_retry_{step}"
    marker = (owner.bkbase_v4_resources or {}).get(marker_key)
    if not isinstance(marker, dict) or marker.get("ref") != ref:
        return False
    update_owner_binding(owner, {}, remove=[marker_key])
    return True


def plugin_retry_is_still_failed(owner, step, ref, phase):
    """保留旧Failed作为未确认状态，等待正式状态推进而不重发。"""
    marker = (owner.bkbase_v4_resources or {}).get(f"plugin_deploy_retry_{step}")
    return isinstance(marker, dict) and marker.get("ref") == ref and phase == "Failed"


def resolve_storage_cluster(context, *, audit_namespace, storage_type, legacy_cluster_id):
    """从登记映射取得同租户集群，主副用途不能猜测。"""
    mapping = GlobalMetaConfig.get(
        config_key=BKBASE_V4_STORAGE_CLUSTER_MAP,
        config_level=ConfigLevelChoices.NAMESPACE.value,
        instance_key=audit_namespace,
        default={},
    )
    clusters = mapping.get(storage_type) if isinstance(mapping, dict) else None
    ref = clusters.get(str(legacy_cluster_id)) if isinstance(clusters, dict) else None
    kind = BKBASE_V4_STORAGE_CLUSTER_KINDS.get(storage_type)
    if storage_type == "redis":
        local = RedisConfig.objects.filter(
            namespace=audit_namespace, redis_name_en=str(legacy_cluster_id), is_deleted=False
        ).first()
        if local is not None and BKBASE_V4_REDIS_BINDING in (local.extra or {}):
            saved = (local.extra or {}).get(BKBASE_V4_REDIS_BINDING) or {}
            if saved.get("registration_state") != RedisRegistrationState.BOUND:
                raise BKBaseResourceMappingError(message="Redis registration has no verified resource binding")
            registered_ref = saved.get("resource_ref")
            if ref is not None and ref != registered_ref:
                raise BKBaseResourceMappingError(message="Redis registration conflicts with configured cluster mapping")
            ref = deepcopy(registered_ref)
    if kind is None or not isinstance(ref, dict):
        raise BKBaseResourceMappingError(message=f"Missing V4 {storage_type} cluster mapping for {legacy_cluster_id}")
    resource_params(context, ref, kind=kind)
    return deepcopy(ref)


def _merge_spec(old, config):
    """保留未调整的配置；Doris主键模型不沿用历史普通索引。"""
    spec = deepcopy(old)
    for key, value in config.items():
        if key in ("tableInfo", "taskFieldSetting"):
            spec.setdefault(key, {}).update(deepcopy(value))
        else:
            spec[key] = deepcopy(value)
    if spec.get("tableInfo", {}).get("data_model") in (DorisDataModel.PRIMARY, DorisDataModel.PRIMARY_PARTITION):
        fields = spec.get("taskFieldSetting", {})
        if fields.get("index_fields") is not None:
            fields.pop("index_fields", None)
    return spec


def storage_ref(context, owner, *, rt_ref, cluster_ref, purpose):
    """按同一 RT、集群和用途取得稳定入库引用，声明前后使用相同身份。"""
    resource_params(context, rt_ref, kind="ResultTable")
    resource_params(context, cluster_ref)
    binding = deepcopy(owner.bkbase_v4_resources or {})
    ref = binding.get("storages", {}).get(purpose)
    if ref is None:
        operation = binding.get("source_provision") or {}
        if not isinstance(operation, dict):
            raise BKBaseResourceMappingError(message="Invalid Snapshot provision operation")
        if operation.get("stage") == "clean_ready" and not operation.get("completed"):
            # 已有存储认领时沿用原引用；格式异常交给单快照的失败处理。
            steps = operation.get("storage_steps", {})
            if not isinstance(steps, dict):
                raise BKBaseResourceMappingError(message="Invalid Snapshot storage claims")
            step = steps.get(purpose)
            if step is not None:
                if not isinstance(step, dict):
                    raise BKBaseResourceMappingError(message="Invalid Snapshot storage claim")
                ref = step.get("ref")
    if ref is None:
        ref = {
            "kind": "DataStorage",
            "tenant": context["tenant"],
            "namespace": rt_ref["namespace"],
            "name": stable_name(
                "s", rt_ref["name"], cluster_ref["kind"], cluster_ref["namespace"], cluster_ref["name"], purpose
            ),
        }
    return deepcopy(ref)


def normalize_physical_table_name(storage_type, value):
    """统一 ES 日期模板；Doris 显式目标必须同时声明库和表。"""
    if not isinstance(value, str) or not value or any(char.isspace() or char in "/\\" for char in value):
        raise BKBaseResourceMappingError(message="Invalid physical storage destination")
    if storage_type == "es":
        return value.replace("{yyyyMMdd}", "%Y%m%d")
    if storage_type == "doris":
        parts = value.split(".")
        if len(parts) != 2 or not all(parts) or any(char in value for char in "{}%"):
            raise BKBaseResourceMappingError(message="V4 Doris destination must be an explicit database.table")
    return value


def _refresh_plugin_storage_owner(context, owner, ref, rt_ref, cluster_ref, purpose, *, event_main):
    """资源锁内刷新登记，避免旧插件对象认领新绑定。"""
    fields = ["bkbase_v4_resources", "has_storage"] if event_main else ["bkbase_v4_resources"]
    owner.refresh_from_db(fields=fields)
    if storage_ref(context, owner, rt_ref=rt_ref, cluster_ref=cluster_ref, purpose=purpose) != ref:
        raise BKBaseResourceMappingError(message="DataStorage binding changed while acquiring its resource lock")
    current_rt_ref = (owner.bkbase_v4_resources or {}).get("result_table")
    if current_rt_ref is not None and current_rt_ref != rt_ref:
        raise BKBaseResourceMappingError(message="DataStorage ResultTable binding changed during initialization")


def _storage_create_intent(owner, ref, key):
    """既有写意图只能确认原引用和原目标，不能重新生成。"""
    intent = (owner.bkbase_v4_resources or {}).get(key) if key else None
    if intent is None:
        return None
    if not isinstance(intent, dict) or intent.get("ref") != ref:
        raise BKBaseResourceMappingError(message="DataStorage creation intent identity mismatch")
    target = intent.get("physical_table_name")
    if key == _EVENT_STORAGE_CREATE_INTENT and not target:
        raise BKBaseResourceMappingError(message="Event DataStorage creation intent has no physical target")
    return intent


def _check_missing_storage(owner, purpose, event_main):
    """已建立的入库消失时阻断，不能当作新建。"""
    if (owner.bkbase_v4_resources or {}).get("storages", {}).get(purpose) is not None:
        raise BKBaseResourceMappingError(message="The established V4 DataStorage is missing; cannot recreate it")
    if event_main and owner.has_storage:
        raise BKBaseResourceMappingError(message="The established V4 event DataStorage is missing; cannot recreate it")


def _new_event_doris_destination(context, owner, cluster_ref, table_name):
    """仅为新建事件入库从既有 Flow 配置解析正式 Doris Ref 的库名。"""
    flow_config = (
        GlobalMetaConfig.get(
            config_key=BKBASE_V4_FLOW_CONFIG,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=getattr(owner, "namespace", None) or context["namespace"],
            default={},
        )
        or {}
    )
    databases = flow_config.get("doris_databases") if isinstance(flow_config, dict) else None
    database = databases.get(cluster_ref["name"]) if isinstance(databases, dict) else None
    if not isinstance(database, str) or not database:
        raise BKBaseResourceMappingError(
            message=(
                f"Missing Doris database mapping for Ref {cluster_ref.get('name')} "
                f"in {BKBASE_V4_FLOW_CONFIG}.doris_databases"
            )
        )
    return normalize_physical_table_name("doris", f"{database}.{table_name}")


def _storage_destination(
    context, owner, *, cluster_ref, purpose, old, desired, event_main, intent_target, new_doris_table_name
):
    """优先确认已有物理表，只有明确新建事件入库才生成完整表名。"""
    storage_type = {"Doris": "doris", "ElasticSearch": "es"}.get(cluster_ref["kind"])
    if storage_type:
        saved = (owner.bkbase_v4_resources or {}).get("physical_targets", {}).get(purpose)
        existing = (old or {}).get("spec", {}).get("tableInfo", {}).get("physical_table_name")
        requested = desired["tableInfo"].get("physical_table_name")
        targets = [
            normalize_physical_table_name(storage_type, value)
            for value in (saved, existing, requested, intent_target)
            if value is not None
        ]
        if targets:
            if any(value != targets[0] for value in targets):
                raise BKBaseResourceMappingError(message="V4 storage destination conflicts with its saved target")
            return targets[0]
    if old is None and intent_target is not None:
        return None
    if old is None and new_doris_table_name is not None:
        if storage_type != "doris":
            raise BKBaseResourceMappingError(message="A new Doris table name requires a Doris storage Ref")
        return _new_event_doris_destination(context, owner, cluster_ref, new_doris_table_name)
    if old is None and event_main:
        raise BKBaseResourceMappingError(message="Event DataStorage creation requires a confirmed Doris destination")
    return None


def _update_existing_storage(
    context,
    owner,
    *,
    purpose,
    ref,
    params,
    old,
    desired,
    rt_ref,
    cluster_ref,
    preserve_existing_retention,
    retry_failed,
    retry_existing,
    observe_create=False,
):
    """仅更新已验证归属的 DataStorage，并返回是否写入及是否已重试。"""
    table = old["spec"].get("tableInfo", {})
    if table.get("source") != rt_ref or table.get("storage") != cluster_ref:
        raise BKBaseResourceMappingError(message="DataStorage ownership mismatch")
    if observe_create:
        _assert_storage_identity(old, params)
        return old, False, False
    if preserve_existing_retention:
        desired["tableInfo"].pop("expire", None)
    merged = _merge_spec(old["spec"], desired)
    phase = (old.get("status") or {}).get("phase")
    changed = merged != old["spec"]
    retry_decision = None
    if retry_existing is not None:
        retry_decision = retry_existing(old)
        if retry_decision is not None:
            _assert_storage_identity(old, params)
        if retry_decision is True:
            retry_failed = True
        elif retry_decision is False and phase == "Ok" and changed:
            raise BKBaseResourceMappingError(message="Existing DataStorage configuration differs during plugin retry")
    retrying_failed = retry_failed and phase == "Failed"
    if not (retrying_failed or (retry_decision is None and changed)):
        return old, False, False
    retried_plugin = retry_existing is not None and retrying_failed
    try:
        result = api.bk_base_v4.data_storage_update(
            **params, metadata=deepcopy(old["metadata"]), spec=merged, status=None
        )
    except Exception as error:
        if retried_plugin:
            clear_plugin_retry_marker_if_not_dispatched(owner, purpose, ref, error)
        raise
    return result, True, retried_plugin


def _assert_storage_identity(resource, params):
    metadata = resource.get("metadata") or {}
    if resource.get("kind") != "DataStorage" or any(metadata.get(key) != value for key, value in params.items()):
        raise BKBaseResourceMappingError(message="Existing DataStorage resource identity mismatch")


def _create_storage(
    context,
    owner,
    *,
    purpose,
    ref,
    params,
    desired,
    cluster_ref,
    preserve_existing_retention,
    intent_key,
    physical,
    retry_existing,
):
    """插件首建入库先持久化写入意图，周期任务也可据此只读续跑。"""
    storage_managed_retention = (
        isinstance(owner, CollectorPlugin)
        and owner.plugin_scene == PluginSceneChoices.COLLECTOR
        and purpose == "replica"
        and cluster_ref["kind"] == "Doris"
        and "expire" not in desired["tableInfo"]
    )
    if preserve_existing_retention and not storage_managed_retention:
        expire = desired["tableInfo"].get("expire")
        if not isinstance(expire, int) or isinstance(expire, bool) or (expire <= 0 and expire != -1):
            raise BKBaseResourceMappingError(message="V4 plugin storage creation requires an explicit valid retention")
    if retry_existing is not None and retry_existing(None) is False:
        raise BKBaseResourceMappingError(message="Previous DataStorage creation is still unconfirmed")
    if intent_key:
        update_owner_binding(
            owner,
            {intent_key: {"ref": deepcopy(ref), "physical_table_name": physical}},
        )
    try:
        return api.bk_base_v4.data_storage_create(
            tenant=params["tenant"],
            namespace=params["namespace"],
            metadata={key: ref[key] for key in ("tenant", "namespace", "name")},
            spec=desired,
            status=None,
        )
    except Exception as error:
        if intent_key and request_was_not_dispatched(error):
            update_owner_binding(owner, {}, remove=[intent_key])
        raise


def ensure_storage(
    context,
    owner,
    *,
    rt_ref,
    cluster_ref,
    purpose,
    config,
    new_doris_table_name: str | None = None,
    preserve_existing_retention=False,
    _before_write=None,
    _bind_owner=True,
    _retry_failed=False,
    _retry_existing=None,
):
    """复用共享入库；初始编排可先认领写意图，再独立确认绑定。"""
    event_main = (
        isinstance(owner, CollectorPlugin) and owner.plugin_scene == PluginSceneChoices.EVENT and purpose == "main"
    )
    intent_key = _plugin_storage_intent_key(owner, purpose, event_main)
    if new_doris_table_name is not None and not event_main:
        raise BKBaseResourceMappingError(message="A new Doris table name is supported only for event main storage")
    if event_main:
        owner.refresh_from_db(fields=["bkbase_v4_resources", "has_storage"])
    ref = storage_ref(context, owner, rt_ref=rt_ref, cluster_ref=cluster_ref, purpose=purpose)
    params = resource_params(context, ref, kind="DataStorage")
    wrote = False
    retried_plugin = False
    with resource_lock(context, ref):
        if intent_key:
            _refresh_plugin_storage_owner(context, owner, ref, rt_ref, cluster_ref, purpose, event_main=event_main)
        old = get_resource_or_none(api.bk_base_v4.data_storage_get, **params)
        if old is None:
            _check_missing_storage(owner, purpose, event_main)
        desired = deepcopy(config)
        desired.setdefault("tableInfo", {}).update(source=rt_ref, storage=cluster_ref)
        intent = _storage_create_intent(owner, ref, intent_key)
        physical = _storage_destination(
            context,
            owner,
            cluster_ref=cluster_ref,
            purpose=purpose,
            old=old,
            desired=desired,
            event_main=event_main,
            intent_target=(intent or {}).get("physical_table_name"),
            new_doris_table_name=new_doris_table_name,
        )
        if physical is not None:
            desired["tableInfo"]["physical_table_name"] = physical
        if old is None and intent is not None:
            # 仅当平台明确原生不存在（HTTP 200 resource_not_found）时清除遗留意图，按同一 Ref 重发。
            try:
                old = get_native_resource_or_none(api.bk_base_v4.data_storage_get, **params)
            except APIRequestError:
                old = None
                native_missing = False
            else:
                native_missing = old is None
            if native_missing:
                update_owner_binding(owner, {}, remove=[intent_key])
            elif old is None:
                return {
                    "task_state": None,
                    "message": "DataStorage creation is unconfirmed; observing without resending",
                }
        if _before_write is not None:
            _before_write(ref, desired, old)
        if old is not None:
            result, wrote, retried_plugin = _update_existing_storage(
                context,
                owner,
                purpose=purpose,
                ref=ref,
                params=params,
                old=old,
                desired=desired,
                rt_ref=rt_ref,
                cluster_ref=cluster_ref,
                preserve_existing_retention=preserve_existing_retention,
                retry_failed=_retry_failed,
                retry_existing=_retry_existing,
                observe_create=intent is not None,
            )
        else:
            wrote = True
            result = _create_storage(
                context,
                owner,
                purpose=purpose,
                ref=ref,
                params=params,
                desired=desired,
                cluster_ref=cluster_ref,
                preserve_existing_retention=preserve_existing_retention,
                intent_key=intent_key,
                physical=physical,
                retry_existing=_retry_existing,
            )
        if _bind_owner:
            binding = {"storages": {purpose: ref}}
            if physical is not None:
                binding["physical_targets"] = {purpose: physical}
            if intent_key and (intent or old is None):
                update_owner_binding(owner, binding, remove=[intent_key])
            else:
                update_owner_binding(owner, binding)
    observed = operation_result(result, ref, "configure")
    if physical is not None:
        observed["physical_table_name"] = physical
    # 插件显式重试以之后的正式 GET 为准，PUT 回执可能仍携带旧失败。
    if (
        retried_plugin
        or plugin_retry_is_still_failed(owner, purpose, ref, observed["resource_phase"])
        or (wrote and observed["task_state"] != TaskState.FAILED)
    ):
        observed["task_state"] = None
    return observed


def _plugin_storage_intent_key(owner, purpose, event_main):
    if event_main:
        return _EVENT_STORAGE_CREATE_INTENT
    if isinstance(owner, CollectorPlugin):
        return f"plugin_storage_create_{purpose}"
    return None


def set_storage_state(context, storage_ref, *, running):
    """仅写字符串task_stopped，不删除共享资源。"""
    params = resource_params(context, storage_ref, kind="DataStorage")
    with resource_lock(context, storage_ref):
        old = api.bk_base_v4.data_storage_get(**params)
        metadata = deepcopy(old["metadata"])
        metadata.setdefault("annotations", {})["task_stopped"] = "false" if running else "true"
        result = api.bk_base_v4.data_storage_update(
            **params, metadata=metadata, spec=deepcopy(old["spec"]), status=None
        )
    observed = operation_result(result, storage_ref, "start" if running else "stop")
    if observed["task_state"] != TaskState.FAILED:
        observed["task_state"] = None
    return observed


def convert_storage_config(params):
    """转换已有审计存储语义，只使用V4文档明确的字段。"""
    info = deepcopy(params.get("config", {}))
    model = info.get("data_model")
    if model is not None and model not in DorisDataModel.values:
        raise BKBaseResourceMappingError(message="Unsupported V4 Doris data model")
    expires = params.get("expires")
    if expires is not None:
        value = str(expires)
        info["expire"] = int(value[:-1] if value.endswith("d") else value)
    allowed = {
        "data_model",
        "dimension_table",
        "has_unique_key",
        "is_profiling",
        "replicas",
        "setnx",
        "storage_separator",
        "storage_type",
        "unique_partition_table",
        "expire",
    }
    table = {k: v for k, v in info.items() if k in allowed}
    if params.get("storage_type") in ("es", "doris") and "physical_table_name" in params:
        table["physical_table_name"] = normalize_physical_table_name(
            params["storage_type"], params["physical_table_name"]
        )
    fields = params.get("fields", [])
    field_settings = {
        key: deepcopy(params[key])
        for key in (
            "key_fields",
            "value_fields",
            "index_fields",
            "analyzed_fields",
            "json_fields",
            "doc_value_fields",
            "original_json_fields",
            "flattened_fields",
            "zh_analyzed_fields",
            "tokenizers",
        )
        if key in params
    }
    for key in ("key_fields", "value_fields"):
        if key in field_settings:
            field_settings[key] = [f["field_name"] if isinstance(f, dict) else f for f in field_settings[key]]
    for option, target in (
        ("is_key", "key_fields"),
        ("is_zh_analyzed", "zh_analyzed_fields"),
        ("is_index", "index_fields"),
        ("is_analyzed", "analyzed_fields"),
        ("is_json", "json_fields"),
        ("is_original_json", "original_json_fields"),
        ("is_doc_values", "doc_value_fields"),
    ):
        if target == "key_fields" and target in field_settings:
            continue
        if any(option in f for f in fields):
            field_settings[target] = [f["field_name"] for f in fields if f.get(option)]
    if model in (DorisDataModel.PRIMARY, DorisDataModel.PRIMARY_PARTITION):
        field_settings.pop("index_fields", None)
    return {
        "tableInfo": table,
        "taskFieldSetting": field_settings,
        "autoOffsetReset": params.get("auto_offset_reset", "earliest"),
    }


def configure_storage(
    owner,
    params,
    *,
    purpose="main",
    update=False,
    new_doris_table_name: str | None = None,
    preserve_existing_retention=False,
    _before_write=None,
    _bind_owner=True,
    _retry_failed=False,
    _retry_existing=None,
):
    """按业务所有者配置入库，V4只保存独立引用。

    普通插件维护保留锁内读到的当前周期；副Doris新建不声明周期，其他来源仍校验。
    默认仍消费显式 expires，供业务发起实际周期变更。
    未声明消费起点时保留已有值，新建由平台采用默认值。
    """
    if get_bkbase_version() == BKBaseVersion.V3:
        method = api.bk_base.databus_storages_put if update else api.bk_base.databus_storages_post
        return method(**params)
    context = get_bkbase_context()
    ref = (owner.bkbase_v4_resources or {}).get("result_table")
    if not ref:
        raise BKBaseResourceMappingError(message="V4 result table binding is not ready")
    cluster = resolve_storage_cluster(
        context,
        audit_namespace=getattr(owner, "namespace", None) or System.objects.get(system_id=owner.system_id).namespace,
        storage_type=params["storage_type"],
        legacy_cluster_id=params["storage_cluster"],
    )
    config = convert_storage_config(params)
    if (
        preserve_existing_retention
        and "expires" in params
        and params["expires"] is None
        and "expire" not in config["tableInfo"]
    ):
        # 保留显式空值供新建校验；已有存储仍由锁内合并保留当前周期。
        config["tableInfo"]["expire"] = None
    if "auto_offset_reset" not in params:
        config.pop("autoOffsetReset", None)
    intent = {}
    if new_doris_table_name is not None:
        intent["new_doris_table_name"] = new_doris_table_name
    if _before_write is not None:
        intent.update(_before_write=_before_write, _bind_owner=_bind_owner, _retry_failed=_retry_failed)
    if _retry_existing is not None:
        intent["_retry_existing"] = _retry_existing
    return ensure_storage(
        context,
        owner,
        rt_ref=ref,
        cluster_ref=cluster,
        purpose=purpose,
        config=config,
        preserve_existing_retention=preserve_existing_retention,
        **intent,
    )


def _redis_registration_params(params):
    """仅映射已明确的直连Redis；项目、租户和IAM管理员来自可信平台上下文。"""
    context = get_bkbase_context()
    resource_params(context)
    actor = get_bkbase_v4_platform_username()
    legacy_auth_disabled = not use_multi_tenant_mode() and not bk_resource_settings.PLATFORM_AUTH_ENABLED
    if legacy_auth_disabled or not isinstance(actor, str) or not actor:
        raise BKBaseResourceMappingError(message="Redis registration requires the configured platform user identity")
    info = params.get("connection_info")
    if not isinstance(info, dict):
        raise BKBaseResourceMappingError(message="Missing Redis connection configuration")
    if info.get("enable_sentinel") is not False and (
        info.get("enable_sentinel") or any(info.get(key) for key in ("name_sentinel", "host_sentinel", "port_sentinel"))
    ):
        raise BKBaseResourceMappingError(message="Sentinel registration requires its explicit V4 connection contract")
    if set(info) - {
        "enable_sentinel",
        "name_sentinel",
        "host_sentinel",
        "port_sentinel",
        "host",
        "port",
        "password",
        "db",
    }:
        raise BKBaseResourceMappingError(message="Unsupported Redis connection options")
    if info.get("password") == "*******":
        raise BKBaseResourceMappingError(message="Masked Redis password cannot be used for registration")
    if params.get("share"):
        raise BKBaseResourceMappingError(message="Redis sharing requires explicit target projects")
    payload = {
        "tenant": context["tenant"],
        "project_name": context["namespace"],
        "asset_name": params.get("resource_set_id"),
        "asset_alias": params.get("resource_set_name"),
        "sub_type": "Redis",
        "belong_type": "project_private",
        "connection": {
            "kind": "Redis",
            "config": {key: info[key] for key in ("host", "port", "password", "db") if key in info},
        },
        "tags": params.get("tag", []),
        "encrypt_password": True,
        "sync_to_iam": True,
    }
    serializer = RedisAssetCreateRequestSerializer(data=payload)
    if not serializer.is_valid():
        # 校验异常可能回显口令原文，不将其完整details带入业务异常或登记记录。
        raise BKBaseResourceMappingError(message="Incomplete or invalid Redis registration parameters")
    return context, actor, dict(serializer.validated_data)


def create_resource_set(request_data=None, **params):
    """V3保持原语；V4只登记直连Redis，成功返回asset_name受理回执。"""
    if get_bkbase_version() == BKBaseVersion.V3:
        return legacy_call("create_resource_set", request_data, **params)
    _, _, payload = _redis_registration_params({**(request_data or {}), **params})
    return api.bk_base_v4.storage_asset_create(**payload)


def list_registered_redis_assets(*, page=1, page_size=100, asset_name=None):
    """按可信BKBase项目读取一页Redis资产；列表状态不表示连接或任务就绪。"""
    context = get_bkbase_context()
    resource_params(context)
    params = {
        "tenant": context["tenant"],
        "project_name": context["namespace"],
        "sub_types": ["Redis"],
        "page": page,
        "page_size": page_size,
    }
    if asset_name is not None:
        params["asset_name"] = asset_name
    return api.bk_base_v4.storage_asset_list(**params)


def _verify_redis_recovery(detail, resource_ns, payload):
    """回执丢失时不能只凭同名绑定，还要核对明确的归属和可见连接配置。"""
    identity_fields = ("asset_name", "project_name", "sub_type", "belong_type")
    if resource_ns.get("tenant") != payload["tenant"] or any(
        detail.get(key) != payload[key] for key in identity_fields
    ):
        raise BKBaseResourceMappingError(message="Unknown Redis registration asset identity or ownership conflicts")

    properties = detail.get("ext_properties")
    remote_connection = properties.get("connection") if isinstance(properties, dict) else None
    remote = remote_connection.get("config") if isinstance(remote_connection, dict) else None
    desired = payload["connection"]["config"]
    # 远端口令可能是遮罩，只比较可见的地址、端口和库编号，不改写本地凭据。
    if (
        not isinstance(remote, dict)
        or remote_connection.get("kind") != "Redis"
        or remote.get("host") != desired["host"]
        or type(remote.get("port")) is not int
        or remote["port"] != desired["port"]
        or type(remote.get("db", 0)) is not int
        or remote.get("db", 0) != desired.get("db", 0)
    ):
        raise BKBaseResourceMappingError(
            message="Unknown Redis registration has missing or conflicting non-secret connection configuration"
        )


def _redis_asset_ref(context, asset_name, *, recovery_payload=None):
    """读取 BKBase 正式资产引用；能引用不代表 Redis 已连通。"""
    detail = api.bk_base_v4.storage_asset_get(
        tenant=context["tenant"], project_name=context["namespace"], sub_type="Redis", asset_name=asset_name
    )
    if not isinstance(detail, dict):
        raise BKBaseResourceMappingError(message="Redis asset detail is not a resource object")
    ns = detail.get("resource_ns")
    if not isinstance(ns, dict) or ns.get("kind") != "Redis":
        raise BKBaseResourceMappingError(message="Redis asset detail has no authoritative resource_ns")
    ref = {
        "kind": "Redis",
        "tenant": ns.get("tenant", context["tenant"]),
        "namespace": ns.get("namespace"),
        "name": ns.get("name"),
    }
    resource_params(context, ref, kind="Redis")
    if ref["name"] != asset_name:
        raise BKBaseResourceMappingError(
            message="Registered Redis resource does not match the trusted project and asset"
        )
    if detail.get("belong_type", "project_private") != "project_private":
        raise BKBaseResourceMappingError(message="New Redis registration cannot adopt a shared or public asset")
    if recovery_payload is not None:
        _verify_redis_recovery(detail, ns, recovery_payload)
    return ref


def _save_redis_registration(config, patch, *, expected=None):
    """在锁内合并登记状态，保留 extra 内的使用计数等其他字段。"""
    with transaction.atomic():
        current = RedisConfig.objects.select_for_update().get(pk=config.pk)
        extra = deepcopy(current.extra or {})
        saved = extra.setdefault(BKBASE_V4_REDIS_BINDING, {})
        # GET 在事务外执行，落库前必须确认查询期间没有其他进程更新这次登记。
        if expected is not None and (current.is_deleted or saved != expected):
            raise BKBaseResourceMappingError(message="Redis registration changed concurrently; do not resend creation")
        saved.update(deepcopy(patch))
        current.extra = extra
        current.save(update_fields=["extra"])
    config.extra = extra


def _get_or_create_redis_registration(namespace, actor, payload, params):
    """读取同一份登记；新请求先落本地意图，再到事务外调用 BKBase。"""
    fingerprint = hashlib.sha256(
        json.dumps(
            {"payload": payload, "audit_namespace": namespace, "actor": actor, "version": params["version"]},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    try:
        with transaction.atomic():
            config = RedisConfig.objects.select_for_update().filter(redis_name_en=payload["asset_name"]).first()
            if config is not None:
                saved = (config.extra or {}).get(BKBASE_V4_REDIS_BINDING, {})
                if config.is_deleted or not isinstance(saved, dict):
                    raise BKBaseResourceMappingError(
                        message="Redis name already exists locally; explicit binding or update is required"
                    )
                # 已 BOUND 禁止静默更改已确认连接参数；在途 REGISTERING 保持原样等待。
                if saved.get("registration_state") == RedisRegistrationState.BOUND:
                    if saved.get("request_digest") != fingerprint:
                        raise BKBaseResourceMappingError(
                            message="Redis name already exists locally; explicit binding or update is required"
                        )
                    return config, saved
                if (
                    saved.get("registration_state") == RedisRegistrationState.REGISTERING
                    and (saved.get("inflight_until") or 0) > time.time()
                ):
                    return config, saved
                # 未完成/失败登记只允许同 tenant/project_name/asset_name/namespace 修正连接参数续跑，禁止跨项目迁移。
                same_identity = (
                    config.namespace == namespace
                    and saved.get("tenant") == payload["tenant"]
                    and saved.get("project_name") == payload["project_name"]
                    and saved.get("asset_name") == payload["asset_name"]
                )
                if same_identity:
                    if saved.get("request_digest") != fingerprint:
                        extra = deepcopy(config.extra or {})
                        updated_saved = {**saved, "request_digest": fingerprint}
                        extra[BKBASE_V4_REDIS_BINDING] = updated_saved
                        config.redis_name = payload["asset_alias"]
                        config.admin = [actor]
                        config.connection_info = deepcopy(params["connection_info"])
                        config.version = params["version"]
                        config.extra = extra
                        config.save(update_fields=["redis_name", "admin", "connection_info", "version", "extra"])
                        saved = updated_saved
                else:
                    raise BKBaseResourceMappingError(
                        message="Redis name already exists locally; explicit binding or update is required"
                    )
                return config, saved
            config = RedisConfig.objects.create(
                namespace=namespace,
                redis_name_en=payload["asset_name"],
                redis_name=payload["asset_alias"],
                admin=[actor],
                connection_info=deepcopy(params["connection_info"]),
                version=params["version"],
                extra={
                    BKBASE_V4_REDIS_BINDING: {
                        "registration_state": RedisRegistrationState.REGISTERING,
                        "request_digest": fingerprint,
                        "tenant": payload["tenant"],
                        "project_name": payload["project_name"],
                        "asset_name": payload["asset_name"],
                        "inflight_until": int(time.time()) + 60,
                    }
                },
            )
            return config, None
    except IntegrityError:
        raise BKBaseResourceMappingError(
            message="Concurrent Redis registration exists; do not resend creation"
        ) from None


def _report_redis_deploy(config, message, *, failure=False):
    """只汇报部署链已确认的判断，不记录连接参数或平台响应正文。"""
    if not in_deploy_init():
        return
    detail = f"Redis 配置 ID={config.pk}，资产={log_identifier(config.redis_name_en)}｜{message}"
    log_deploy_result("InitRedis", config.namespace, "%s", detail)
    if failure:
        set_deploy_failure(detail)


def _report_redis_ref(config, ref, action):
    if in_deploy_init():
        identity = "/".join(log_identifier(ref.get(key)) for key in ("kind", "tenant", "namespace", "name"))
        _report_redis_deploy(config, f"{action}：{identity}；未验证 Redis 连通性。")


def _redis_error_evidence(error):
    """仅从接口保留的 HTTP 状态和数字错误码取证，不解读错误正文。"""
    if not isinstance(error, APIRequestError):
        return "未记录可展示的上游错误"
    status = getattr(error, "http_status", None)
    code = getattr(error, "gateway_error_code", "")
    if not code and isinstance(data := getattr(error, "data", None), dict):
        code = data.get("code")
    evidence = []
    if type(status) is int and 100 <= status <= 599:
        evidence.append(f"HTTP {status}")
    if type(code) is int:
        code = str(code)
    if isinstance(code, str) and len(code) <= 12 and code.isascii() and code.isdecimal():
        evidence.append(f"错误码 {log_identifier(code)}")
    if not evidence:
        return "未记录上游响应或可展示的错误码"
    return "，".join(evidence)


def _bind_redis_or_claim_retry(config, context, payload, saved):
    """查到匹配资产则绑定并返回 True；否则仅在安全认领重试后返回 False。"""
    try:
        ref = _redis_asset_ref(context, payload["asset_name"], recovery_payload=payload)
    except APIRequestError as error:
        if is_init_deadline_before_send(error):
            raise
        if not getattr(error, "asset_not_found", False):
            if in_deploy_init():
                _report_redis_deploy(
                    config,
                    f"原资产未能核实（{_redis_error_evidence(error)}）；登记未完成，本次不会重发。请按原资产标识核对。",
                    failure=True,
                )
                message = f"Redis 配置 ID={config.pk} 登记未完成；请查看部署诊断。"
            else:
                message = f"Redis registration {config.pk} is unknown; asset lookup failed, creation retry disabled"
            raise BKBaseResourceMappingError(message=message) from None
        # 明确原生不存在（HTTP 200 + 1553002）时允许按原资产名 CAS 认领重试，并写入在途租约防并发重发。
        _save_redis_registration(
            config,
            {
                "registration_state": RedisRegistrationState.REGISTERING,
                "error_code": "",
                "error_http_status": None,
                "init_not_dispatched": False,
                # 另一个进程重试后即使收到相同结果，旧的查询结果也不能再用来认领。
                "retry_attempt": saved.get("retry_attempt", 0) + 1,
                "inflight_until": int(time.time()) + 60,
            },
            expected=saved,
        )
        _report_redis_deploy(config, "已确认原资产不存在；已取得同一资产的重试认领。")
        return False
    except BKBaseResourceMappingError:
        _report_redis_deploy(
            config,
            "原资产的正式引用、归属或配置未通过核对；不绑定、不重发。请核对已有资产及原登记。",
            failure=True,
        )
        raise

    _save_redis_registration(
        config,
        {"registration_state": RedisRegistrationState.BOUND, "resource_ref": ref, "inflight_until": 0},
        expected=saved,
    )
    _report_redis_ref(config, ref, "已回读原资产，正式 Ref 已保存")
    return True


def _submit_redis_registration(config, params):
    """提交已认领的登记，只保存受理结果，所有回写均按本次认领快照做 CAS，防止过期结果覆盖新代次。"""
    claimed_saved = deepcopy(config.extra[BKBASE_V4_REDIS_BINDING])
    try:
        receipt = create_resource_set(**params)
        if not isinstance(receipt, dict) or receipt.get("asset_name") != config.redis_name_en:
            raise BKBaseResourceMappingError(message="Redis registration receipt does not match requested asset")
    except (APIRequestError, BKBaseResourceMappingError, InitDeadlineBeforeSend) as error:
        if is_init_deadline_before_send(error):
            _save_redis_registration(
                config,
                {
                    "registration_state": RedisRegistrationState.UNKNOWN,
                    "init_not_dispatched": True,
                    "inflight_until": 0,
                },
                expected=claimed_saved,
            )
            _report_redis_deploy(config, "等待预算在提交发送前耗尽；同一部署配置续跑会先回读原资产。", failure=True)
            raise
        detail = getattr(error, "data", {})
        code = getattr(error, "gateway_error_code", "")
        if not code and isinstance(detail, dict):
            code = str(detail.get("code", ""))
        http_status = getattr(error, "http_status", None)
        # 1553003 是明确的同名冲突，不进行自动接管。
        state = RedisRegistrationState.REJECTED if code == "1553003" else RedisRegistrationState.UNKNOWN
        _save_redis_registration(
            config,
            {
                "registration_state": state,
                "error_code": code,
                "error_http_status": http_status,
                "inflight_until": 0,
            },
            expected=claimed_saved,
        )
        if in_deploy_init():
            evidence = _redis_error_evidence(error)
            if (http_status, code) == _GATEWAY_ROUTE_NOT_FOUND:
                outcome = "网关拒绝登记请求：路由不存在，未转发至 BKBase；本地登记仍为 unknown。"
                action = "请确认 BKBase 网关已开通该路由，再用同一部署配置续跑；原流程先回读。"
            elif state == RedisRegistrationState.REJECTED:
                outcome = "平台返回同名资产冲突；本地登记标记为 rejected。"
                action = "请核对原资产归属和登记，暂不自动重试。"
            else:
                outcome = "提交结果未知，未确认受理。"
                action = "请按原资产标识核对登记；没有明确未下发证据时不会重发。"
            _report_redis_deploy(config, f"{outcome} {evidence}。{action}", failure=True)
            message = f"Redis 配置 ID={config.pk} 登记未完成；请查看部署诊断。"
        else:
            retry_hint = (
                "repeat the same create request to verify asset absence before retrying"
                if (http_status, code) == _GATEWAY_ROUTE_NOT_FOUND
                else "automatic creation retry is disabled"
            )
            message = f"Redis registration {config.pk} is {state}; {retry_hint}"
        raise BKBaseResourceMappingError(message=message) from None
    _save_redis_registration(
        config,
        {"registration_state": RedisRegistrationState.ACCEPTED, "inflight_until": 0},
        expected=claimed_saved,
    )
    _report_redis_deploy(config, "平台已受理登记，准备回读正式 Ref。")


def register_redis_config(data, params):
    """创建或续跑 V4 Redis 登记；只有查到正式资产引用才标记为 BOUND。"""
    context, actor, payload = _redis_registration_params(params)
    if connection.in_atomic_block:
        raise BKBaseResourceMappingError(message="Redis registration must run outside an outer database transaction")

    init_deadline_remaining()
    config, saved = _get_or_create_redis_registration(data["namespace"], actor, payload, params)
    state = saved.get("registration_state") if saved is not None else None
    if saved is None:
        _report_redis_deploy(config, "本地登记已保存，准备提交存储资产登记。")
        _submit_redis_registration(config, params)
    elif state == RedisRegistrationState.BOUND:
        ref = saved.get("resource_ref") or {}
        resource_params(context, ref, kind="Redis")
        _report_redis_ref(config, ref, "复用已登记的正式 Ref")
        return config
    elif state == RedisRegistrationState.REGISTERING and (saved.get("inflight_until") or 0) > time.time():
        _report_redis_deploy(config, "另一初始化进程正在提交同一 Redis 资产登记，等待完成。")
        raise RedisRegistrationPending(
            payload["asset_name"],
            message=f"Redis registration {config.pk} is currently in flight; waiting for completion",
        )
    elif state in (RedisRegistrationState.UNKNOWN, RedisRegistrationState.REGISTERING):
        if _bind_redis_or_claim_retry(config, context, payload, saved):
            return config
        _submit_redis_registration(config, params)
    elif state != RedisRegistrationState.ACCEPTED:
        if in_deploy_init():
            phase = state if state in RedisRegistrationState.values else "未识别"
            _report_redis_deploy(config, f"原登记状态={phase}，不会重发。请核对原登记。", failure=True)
        raise BKBaseResourceMappingError(
            message=f"Redis registration {config.pk} is {state}; automatic creation retry is disabled"
        )

    # 已受理或本轮写入成功，只查正式引用，不再发起创建。
    try:
        ref = _redis_asset_ref(context, payload["asset_name"])
    except (APIRequestError, BKBaseResourceMappingError) as error:
        if is_init_deadline_before_send(error):
            raise
        if in_deploy_init():
            message = f"Redis 配置 ID={config.pk} 已受理，正式 Ref 未核对。"
        else:
            message = (
                f"Redis registration {config.pk} accepted but Ref unverified; "
                "repeat the same create request to read detail only"
            )
        if getattr(error, "asset_not_found", False):
            if in_deploy_init():
                _report_redis_deploy(
                    config,
                    f"已受理，详情暂不可见（{_redis_error_evidence(error)}），等待正式 Ref；" "按同一部署配置续跑只回读。",
                )
            raise RedisRegistrationPending(payload["asset_name"], message=message) from None
        if in_deploy_init():
            _report_redis_deploy(
                config,
                f"已受理，但未核对到正式 Ref（{_redis_error_evidence(error)}）；请先核对详情权限和原资产，续跑只回读。",
                failure=True,
            )
        raise BKBaseResourceMappingError(message=message) from None
    _save_redis_registration(config, {"registration_state": RedisRegistrationState.BOUND, "resource_ref": ref})
    _report_redis_ref(config, ref, "正式 Ref 已保存")
    return config


def update_resource_set(request_data=None, **params):
    """V4一期跳过已有Redis更新并保留原注册配置；V3透传原请求。"""
    if get_bkbase_version() == BKBaseVersion.V4:
        logger.warning("[BKBaseV4RedisUpdateSkipped] B05: Redis更新暂不支持，已跳过并保留原注册配置")
        return None
    return legacy_call("update_resource_set", request_data, **params)


def databus_storages_post(request_data=None, **params):
    """V3原语；V4由该能力的完整流程替代。"""
    return legacy_call("databus_storages_post", request_data, **params)


def databus_storages_put(request_data=None, **params):
    """V3原语；V4由该能力的完整流程替代。"""
    return legacy_call("databus_storages_put", request_data, **params)
