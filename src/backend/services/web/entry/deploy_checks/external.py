"""外部依赖只读检查及本地样本选择。"""

import json
import os

from django.conf import settings
from django.contrib.auth import get_user_model

from api.bk_base_v4 import default as bk
from api.bk_cmsi import default as cmsi
from api.bk_iam_v4.default import (
    DirectAuthByResourcesResource,
    DirectAuthResource,
    ListAuthorizedResourceResource,
    ListSystemResource,
    RetrieveCallbackSystemResource,
    RetrieveSystemResource,
)
from api.bk_itsm_v4 import default as itsm
from api.bk_log import default as log
from api.bk_paas.default import UniAppsQuery
from api.bk_sops import default as sops
from api.bk_vision import default as vision
from api.user_manage import default as user
from api.user_manage.default import BatchLookupVirtualUserResource
from apps.itsm.utils import get_itsm_v4_system_id
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.builtin_assets import get_builtin_asset_system_id
from core.tenant import TENANT_ID_HEADER, use_multi_tenant_mode
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_STORAGE_CONFIG_KEY,
    CustomTypeEnum,
    JoinDataType,
)
from services.web.databus.models import CollectorConfig, CollectorPlugin, Snapshot
from services.web.entry.constants import INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY
from services.web.risk.constants import BKAUDIT_EVENT_RT_INDEX_SET_ID
from services.web.risk.whitelist import constants as whitelist
from services.web.scene.constants import (
    DEFAULT_SCENE_NAME,
    SCENE_PERMISSION_WORKFLOW_KEY,
    SceneStatus,
)
from services.web.scene.models import Scene
from services.web.strategy_v2.models import Strategy

from .diagnostics import identifier, obj, positive_id, safe_url, template_sample


def platform(probe):
    space = settings.DEFAULT_NAMESPACE
    project = identifier(settings.BKBASE_V4_NAMESPACE)
    if not project:
        probe.emit("bkbase.project", "MISSING")
    else:
        scope = dict(tenant=settings.BK_TENANT_ID, namespace=project)
        probe.bk("namespaces", bk.NamespacesList(), {"tenant": settings.BK_TENANT_ID}, check=("project", project))
        probe.bk("dataset_list", bk.DatasetList(), dict(scope, page=1, page_size=5))
        probe.bk(
            "dataset_list_raw",
            bk.DatasetListRaw(),
            dict(scope, page=1, page_size=5, permissions=["query"]),
            method="POST",
            check="dataset_list_raw",
        )
        probe.emit("bkbase.user_dataset_list_raw", "BROWSER_REQUIRED", detail="用普通用户在策略编辑页选择项目，核对可见结果表")
        probe.bk(
            "storage_assets",
            bk.StorageAssetList(),
            dict(tenant=settings.BK_TENANT_ID, project_name=project, page_size=5),
        )
        for case, cls in [("sources", bk.DataSourceList), ("cleans", bk.CleanList), ("storages", bk.DataStorageList)]:
            probe.bk(case, cls(), scope)
    probe.call("bklog.host", log.GetReportHost(), {}, check="hosts")
    selected = env_id("AUDIT_PROBE_BKLOG_COLLECTOR_ID")
    collectors = CollectorConfig.objects.filter(custom_type=CustomTypeEnum.OTLP_LOG.value)
    if selected:
        collectors = collectors.filter(collector_config_id=selected)
    cid = collectors.order_by("pk").values_list("collector_config_id", flat=True).first()
    probe.call("bklog.token", log.GetReportToken(), {"collector_config_id": cid} if cid else None, check="token")

    def config(key, local=False):
        return (
            GlobalMetaConfig.objects.filter(
                config_key=key,
                config_level="namespace" if local else "global",
                instance_key=space if local else "global",
            )
            .values_list("config_value", flat=True)
            .first()
        )

    probe.call(
        "bklog.storages",
        log.GetStorages(),
        {"bk_biz_id": settings.DEFAULT_BK_BIZ_ID},
        check=("es", config(DEFAULT_STORAGE_CONFIG_KEY, True)),
    )

    for scene, field, index in [
        ("collector", "collector_plugin_id", config(COLLECTOR_PLUGIN_ID, True)),
        ("event", "index_set_id", config(BKAUDIT_EVENT_RT_INDEX_SET_ID)),
    ]:
        plugin = (
            CollectorPlugin.objects.filter(namespace=space, plugin_scene=scene, **{field: index}).first()
            if positive_id(index)
            else None
        )
        if not plugin:
            probe.emit(scene, "MISSING", reason="NO_LOCAL_PLUGIN")
            continue
        binding = obj(plugin.bkbase_v4_resources)
        probe.emit(
            scene + ".sample",
            "INFO",
            plugin_id=plugin.collector_plugin_id,
            name_en=identifier(plugin.collector_plugin_name_en),
            dataid=identifier(binding.get("source_raw_data_id")),
        )
        for key, kind in [("data_id", "DataId"), ("result_table", "ResultTable"), ("clean", "Clean")]:
            ref = binding.get(key)
            result = probe.resource(scene + "." + key, kind, ref)
            if kind == "DataId":
                # 只读取当前租户已核对的插件数据源，不从项目列表随意取样。
                params = {k: ref[k] for k in ("namespace", "name")} if result else None
                probe.call(
                    "bkbase." + scene + ".tail",
                    bk.DataIdTail(),
                    params,
                    route="legacy",
                    check="tail",
                    skip=None if result else "UNVERIFIED_DATA_ID",
                )
        stores = obj(binding.get("storages"))
        for slot in (
            ["main", "replica"]
            if scene == "collector" and (plugin.has_replica_storage or stores.get("replica"))
            else ["main"]
        ):
            probe.resource(scene + ".storage." + slot, "DataStorage", stores.get(slot))
        rt = identifier(binding.get("result_table_id"))
        ns = identifier(obj(binding.get("result_table")).get("namespace"))
        if rt and ns:
            probe.bk(scene + ".rt", bk.ResultTableInfo(), dict(tenant=settings.BK_TENANT_ID, result_table_id=rt))
            probe.bk(
                scene + ".dataset",
                bk.DatasetDetail(),
                dict(tenant=settings.BK_TENANT_ID, namespace=ns, dataset_name=rt),
                check=("dataset_name", rt),
            )
            probe.call(
                "bkbase." + scene + ".auth",
                bk.DirectAuthByResources(),
                dict(user_id=probe.admin, resource_ids=[rt]) if probe.admin else None,
                route="legacy",
                method="POST",
                actor="application",
                check=("allowed", rt),
            )

    snapshot = Snapshot.objects.filter(
        system_id=get_builtin_asset_system_id(), join_data_type=JoinDataType.ASSET, resource_type_id="manual_event"
    ).first()
    refs = obj(snapshot.bkbase_v4_resources) if snapshot else {}
    source = probe.resource("manual_event.source", "DataSource", refs.get("data_source"))
    conn = obj(obj(source).get("spec")).get("data_conn") or refs.get("data_conn")
    probe.resource("manual_event.conn", "DataConn", conn)
    strategy = Strategy.objects.filter(
        pk=config(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY), namespace=space, source="system", strategy_type="rule"
    ).first()
    flow = obj(obj(strategy.backend_data).get("bkbase_v4")).get("flow") if strategy else None
    probe.resource("strategy.flow", "Flow", flow)
    probe.emit("bkbase.notifies", "SKIPPED", reason="GET_MAY_CREATE_DEFAULT_CONFIG")
    probe.emit("bkbase.batch_status", "SKIPPED", reason="NO_BATCH_JOB_SAMPLE")


def env_id(name):
    value = os.getenv(name, "").strip()
    if value and not identifier(value):
        return None
    return value or None


def active_username():
    return identifier(
        get_user_model()
        .objects.filter(tenant_id=settings.BK_TENANT_ID, is_active=True, last_login__isnull=False)
        .order_by("-last_login", "pk")
        .values_list("username", flat=True)
        .first()
    )


def user_checks(probe):
    # 使用本租户最近登录的用户，不为自检申请全员目录权限。
    username = active_username()
    params = {"id": username} if username else None
    for key, cls, check in [
        ("departments", user.ListUserDepartments, "user_departments"),
        ("leaders", user.ListUserLeaders, "leaders"),
    ]:
        probe.call("user." + key, cls(), params, actor="application", check=check)


def cmsi_checks(probe):
    probe.call("cmsi.channels", cmsi.GetMsgType(), {}, action="/v1/channels/", actor="application", check="channels")
    # 发送接口仅组装模拟参数，不调用 request，也不判断远端发送权限。
    for name, resource, sample, expected in [
        ("sms", cmsi.SendMsg(), {"msg_type": "sms", "title": "test", "content": "test"}, {"content": "test"}),
        (
            "weixin",
            cmsi.SendWeixin(),
            {"data": {"message": "test", "url": "https://example.invalid"}},
            {"message_data": {"message": "test"}, "url": "https://example.invalid"},
        ),
    ]:
        headers = resource.build_header(dict(sample))
        auth = json.loads(headers["x-bkapi-authorization"])
        valid = (
            headers.get(TENANT_ID_HEADER) == settings.BK_TENANT_ID
            and set(auth) == {"bk_app_code", "bk_app_secret"}
            and all(auth.values())
            and resource.build_request_data(dict(sample)) == expected
        )
        probe.emit(
            "cmsi." + name,
            "LOCAL_ONLY" if valid else "MISMATCH",
            planned_url=safe_url(resource.build_url({}))[0],
            sent=False,
            headers_and_body_match=valid,
        )


def dependencies(probe):

    iam_system_id, iam_tenant = settings.BK_IAM_SYSTEM_ID, settings.SYSTEM_TENANT_ID
    iam_allowed_paths = {f"/api/v1/open/{ns}/share/model/systems/{{system_id}}/" for ns in ("rabc", "rbac")}
    # 回调令牌属于注册租户，业务同步使用实例租户；同一路径需分别验证。
    for case, resource, tenant, check in (
        ("iam_callback_token", RetrieveCallbackSystemResource(), iam_tenant, "callback_token"),
        ("iam.system", RetrieveSystemResource(), settings.BK_TENANT_ID, ("iam_system", iam_system_id)),
    ):
        probe.call(
            case,
            resource,
            {"system_id": iam_system_id, "fields": "system_info"} if identifier(iam_system_id) else None,
            tenant=tenant,
            actor="application",
            check=check,
            skip=None if resource.action in iam_allowed_paths else "UNEXPECTED_IAM_CALLBACK_PATH",
        )
    probe.admin = probe.call(
        "user_manage_tenant_admin",
        BatchLookupVirtualUserResource(),
        {
            "bk_tenant_id": settings.BK_TENANT_ID,
            "lookup_field": "login_name",
            "lookups": "bk_admin",
            "bk_username": "admin",
        },
        action="/api/v3/open/tenant/virtual-users/-/lookup/",
        actor="application",
        check="admin",
    )
    probe.call("iam.systems", ListSystemResource(), {"page": 1, "page_size": 1}, actor="application")
    probe.call(
        "paas.app",
        UniAppsQuery(),
        {"id": settings.APP_CODE, "include_deploy_info": 1, "include_market_info": "true"},
        action="/system/uni_applications/query/by_id/",
        actor="application",
        check=("paas_app", settings.APP_CODE),
    )
    if use_multi_tenant_mode() and settings.IAM_PERMISSION_BACKEND == "v4":
        iam_authorization_checks(probe)


def iam_authorization_checks(probe):
    username = active_username()
    scene_id = (
        Scene.objects.filter(name=DEFAULT_SCENE_NAME, status=SceneStatus.ENABLED).values_list("pk", flat=True).first()
    )
    system_id = settings.BK_IAM_SYSTEM_ID
    subject = {"type": "user", "id": username} if username else None
    base = {"system_id": system_id, "subject": subject}
    for action in ("view_system", "view_scene"):
        probe.call(
            f"iam.{action}.authorized",
            ListAuthorizedResourceResource(),
            dict(base, action_id=action),
            route="iam_readonly",
            method="POST",
            actor="application",
            check=("iam_readonly", "authorized"),
            skip=None if subject else "NO_TEST_SAMPLE",
        )
    resource = {"type": "scene", "id": str(scene_id)} if scene_id is not None else None
    for operation, cls, extra, check in (
        ("auth", DirectAuthResource, {"action_id": "view_scene", "resource": resource}, "auth"),
        (
            "resources",
            DirectAuthByResourcesResource,
            {"action_id": "view_scene", "resources": [resource]},
            ("resource_id", [str(scene_id)]),
        ),
    ):
        probe.call(
            f"iam.view_scene.{operation}",
            cls(),
            dict(base, **extra),
            route="iam_readonly",
            method="POST",
            actor="application",
            check=("iam_readonly", check),
            skip=None if subject and resource else "NO_TEST_SAMPLE",
        )


def itsm_checks(probe):
    if not settings.BKAPP_ENABLE_ITSM_V4:
        probe.emit("itsm", "NA", detail="未启用 ITSM V4")
        return
    workflow_key = identifier(SCENE_PERMISSION_WORKFLOW_KEY)
    ticket_id = env_id("AUDIT_PROBE_ITSM_TICKET_ID")

    try:
        system_id = identifier(get_itsm_v4_system_id())
    except Exception as exc:
        probe.emit("itsm_system_id_config", "FAILED", error_type=type(exc).__name__)
        system_id = None
    probe.call(
        "itsm_workflow_list",
        itsm.SystemWorkflowList(),
        {"system_id": system_id, "page": 1, "page_size": 1, "is_enable": True} if system_id else None,
        action="/api/v1/system_workflow/list/",
        skip=None if system_id else "MISSING_ITSM_SYSTEM_ID",
    )
    probe.call(
        "itsm_scene_workflow",
        itsm.Workflows(),
        {"workflow_keys": workflow_key} if workflow_key else None,
        action="/api/v1/workflows/",
        check="scene_workflow",
        skip=None if workflow_key else "MISSING_SCENE_WORKFLOW_KEY",
    )
    # 按 key 过滤，不能用系统流程列表的第一页判断白名单流程是否存在。
    if whitelist.RISK_WHITELIST_WORKFLOW_KEY:
        key = identifier(whitelist.RISK_WHITELIST_WORKFLOW_KEY)
        probe.call(
            "itsm_whitelist_workflow",
            itsm.SystemWorkflowList(),
            {"system_id": system_id, "key__in": key, "is_enable": True} if system_id and key else None,
            action="/api/v1/system_workflow/list/",
            check=("whitelist_workflow", key),
            skip="MISSING_ITSM_SYSTEM_ID_OR_WORKFLOW_KEY" if not (system_id and key) else None,
        )
    probe.call(
        "itsm_ticket_detail",
        itsm.TicketDetail(),
        {"id": ticket_id} if ticket_id else None,
        action="/api/v1/ticket/detail/",
    )
    probe.call(
        "itsm_ticket_logs",
        itsm.TicketLogs(),
        {"ticket_id": ticket_id} if ticket_id else None,
        action="/api/v1/ticket/logs/",
    )


def sops_checks(probe):
    biz_id, template_id, task_id, node_id = map(
        env_id,
        (
            "AUDIT_PROBE_SOPS_BIZ_ID",
            "AUDIT_PROBE_SOPS_TEMPLATE_ID",
            "AUDIT_PROBE_SOPS_TASK_ID",
            "AUDIT_PROBE_SOPS_NODE_ID",
        ),
    )
    biz_id = biz_id or identifier(settings.DEFAULT_BK_BIZ_ID)

    templates = probe.call(
        "sops_template_list",
        sops.GetTemplateList(),
        {"bk_biz_id": biz_id} if biz_id else None,
        action="/system/get_template_list/{bk_biz_id}/",
    )
    template_id = template_id or template_sample(templates)
    probe.call(
        "sops_template_detail",
        sops.GetTemplateInfo(),
        {"bk_biz_id": biz_id, "template_id": template_id} if biz_id and template_id else None,
        action="/system/get_template_info/{template_id}/{bk_biz_id}/",
    )
    probe.call(
        "sops_task_status",
        sops.GetTaskStatus(),
        {"bk_biz_id": biz_id, "task_id": task_id} if biz_id and task_id else None,
        action="/system/get_task_status/{task_id}/{bk_biz_id}/",
    )
    probe.call(
        "sops_node_data",
        sops.GetNodeData(),
        {"bk_biz_id": biz_id, "task_id": task_id, "node_id": node_id} if biz_id and task_id and node_id else None,
        action="/system/get_task_node_data/{bk_biz_id}/{task_id}/",
    )


def vision_checks(probe):
    share_uid, share_user = map(env_id, ("AUDIT_PROBE_VISION_SHARE_UID", "AUDIT_PROBE_VISION_USERNAME"))

    probe.call(
        "vision_meta",
        vision.QueryMeta(),
        {"type": "dashboard", "share_uid": share_uid} if share_uid else None,
        action="/api/v1/meta/query/",
    )
    probe.call(
        "vision_share_auth",
        vision.CheckShareAuth(),
        {"share_uid": share_uid, "username": share_user} if share_uid and share_user else None,
        action="/api/v1/share/check_share_auth/",
        check="share_permission",
    )

    probe.emit("vision.share_list", "BROWSER_REQUIRED", reason="CURRENT_USER")
