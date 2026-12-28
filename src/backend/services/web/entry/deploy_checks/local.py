"""直接读取当前实例登记和绑定，不调用初始化或修复逻辑。"""

import os
from pathlib import Path
from urllib.parse import urlsplit

import yaml
from apigw_manager.apigw.models import Context
from django.conf import settings
from django.db.models import Q

from apps.meta.models import (
    Action,
    Field,
    GlobalMetaConfig,
    Namespace,
    ResourceType,
    System,
)
from apps.meta.utils.builtin_assets import (
    BUILTIN_ASSET_RESOURCE_TYPES,
    get_builtin_asset_system_id,
)
from apps.meta.utils.fields import STANDARD_FIELDS
from apps.meta.utils.saas import get_saas_url
from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
from apps.notice.models import NoticeGroup
from apps.permission.handlers.resource_types import ResourceEnum
from core.kms import get_secret_json
from core.tenant import use_multi_tenant_mode
from services.web.analyze.constants import (
    DEFAULT_HDFS_STORAGE_CLUSTER_KEY,
    DEFAULT_QUEUE_STORAGE_CLUSTER_KEY,
)
from services.web.bkbase.constants import (
    BKBASE_V4_FLOW_CONFIG,
    BKBASE_V4_STORAGE_CLUSTER_MAP,
)
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    DORIS_EVENT_BKBASE_RT_ID_KEY,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    DORIS_EVENT_STORAGE_CONFIG_KEY,
    JoinDataType,
    SnapshotRunningStatus,
)
from services.web.databus.models import CollectorPlugin, Snapshot
from services.web.entry.constants import INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY
from services.web.risk.constants import (
    BKAUDIT_EVENT_RT_INDEX_SET_ID,
    EVENT_DORIS_CLUSTER_ID_KEY,
    EVENT_ES_CLUSTER_ID_KEY,
)
from services.web.risk.whitelist import constants as whitelist
from services.web.scene import constants as scene_constants
from services.web.scene.models import ResourceBinding, Scene
from services.web.strategy_v2.constants import (
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy

from .diagnostics import identifier, nonblank, obj, positive_id, safe_url


def origin(url):
    try:
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            return None
        port = parsed.port
    except ValueError:
        return None
    host = parsed.hostname
    if ":" in host:
        host = f"[{host}]"
    suffix = "" if port in (None, 443 if parsed.scheme == "https" else 80) else f":{port}"
    return f"{parsed.scheme}://{host}{suffix}"


class LocalChecks:
    """按独立检查组读取本地数据，配置只加载一次。"""

    def __init__(self, probe):
        self.probe = probe

    def add(self, name, status, detail):
        self.probe.emit("local." + name, "OK" if status == "PASS" else status, detail=detail)

    def require(self, name, exists, detail):
        self.add(name, "PASS" if exists else "MISSING", detail)

    def compare(self, name, matches, detail):
        self.add(name, "PASS" if matches else "MISMATCH", detail)

    def refs(self, name, entries):
        missing = [key for key, (value, _) in entries.items() if not value]
        invalid = [
            key
            for key, (value, kind) in entries.items()
            if value
            and (
                obj(value).get("kind") != kind
                or obj(value).get("tenant") != settings.BK_TENANT_ID
                or not all(nonblank(obj(value).get(field)) for field in ("namespace", "name"))
            )
        ]
        issues = [f"缺少 {', '.join(missing)}"] if missing else []
        if invalid:
            issues.append(f"类型、租户或引用不符：{', '.join(invalid)}")
        self.add(name, "MISMATCH" if invalid else "MISSING" if missing else "PASS", "；".join(issues) or "本地 Ref 齐全")

    def load_config(self):
        space = settings.DEFAULT_NAMESPACE
        global_keys = (
            INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
            BKAUDIT_EVENT_RT_INDEX_SET_ID,
            EVENT_DORIS_CLUSTER_ID_KEY,
            EVENT_ES_CLUSTER_ID_KEY,
        )
        space_keys = (
            COLLECTOR_PLUGIN_ID,
            DEFAULT_STORAGE_CONFIG_KEY,
            DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
            DORIS_EVENT_BKBASE_RT_ID_KEY,
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
            DORIS_EVENT_STORAGE_CONFIG_KEY,
            DEFAULT_QUEUE_STORAGE_CLUSTER_KEY,
            DEFAULT_HDFS_STORAGE_CLUSTER_KEY,
            BKBASE_V4_FLOW_CONFIG,
            BKBASE_V4_STORAGE_CLUSTER_MAP,
        )
        self.global_data = dict(
            GlobalMetaConfig.objects.filter(
                config_level="global",
                instance_key="global",
                config_key__in=global_keys,
            ).values_list("config_key", "config_value")
        )
        self.scoped = dict(
            GlobalMetaConfig.objects.filter(
                config_level="namespace",
                instance_key=space,
                config_key__in=space_keys,
            ).values_list("config_key", "config_value")
        )

    def base(self):
        # 基础数据：看实际记录和绑定，不用初始化标记代替。
        self.require(
            "base.space",
            Namespace.objects.filter(namespace=settings.DEFAULT_NAMESPACE).exists(),
            f"默认审计空间 {settings.DEFAULT_NAMESPACE}",
        )
        scene = Scene.objects.filter(
            name=scene_constants.DEFAULT_SCENE_NAME, status=scene_constants.SceneStatus.ENABLED
        ).first()
        self.require("base.scene", scene is not None, "启用的默认场景 system_default")
        actual_fields = set(Field.objects.filter(is_built_in=True).values_list("field_name", flat=True))
        missing_fields = sorted({field.field_name for field in STANDARD_FIELDS} - actual_fields)
        self.require(
            "base.fields",
            not missing_fields,
            f"缺少：{', '.join(missing_fields)}" if missing_fields else "内置标准字段齐全",
        )
        notice = NoticeGroup.objects.filter(pk=ADMIN_NOTICE_GROUP_ID).exists()
        binding = ResourceBinding.objects.filter(
            resource_type="notice_group", resource_id=str(ADMIN_NOTICE_GROUP_ID)
        ).first()
        if not (notice and binding and scene):
            self.add("base.notice", "MISSING", "默认通知组、默认场景或通知组绑定缺失")
        else:
            scene_ids = set(binding.binding_scenes.values_list("scene_id", flat=True))
            self.compare(
                "base.notice",
                binding.binding_type == "scene_binding" and scene_ids == {scene.pk},
                f"通知组 {ADMIN_NOTICE_GROUP_ID} 应绑定且只绑定默认场景 {scene.pk}",
            )

    def deployment_contract(self):
        if not (use_multi_tenant_mode() and settings.IAM_PERMISSION_BACKEND == "v4"):
            return
        key = "BKAPP_BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC"
        self.require("config." + key, nonblank(os.environ.get(key)), "需显式配置 " + key)
        system = get_builtin_asset_system_id()
        self.require(
            "iam.actions",
            Action.objects.filter(system_id=system).exclude(action_id__isnull=True).exclude(action_id="").exists(),
            "审计系统本地 Action 登记非空",
        )

    def plugins(self):
        # 默认插件：DataID 可以接自同租户其他项目，不能与审计 Flow 项目强行比较。
        plugin_ids = {}
        for kind, registration, query_field, registration_id in (
            ("collector", COLLECTOR_PLUGIN_ID, "collector_plugin_id", self.scoped.get(COLLECTOR_PLUGIN_ID)),
            (
                "event",
                BKAUDIT_EVENT_RT_INDEX_SET_ID,
                "index_set_id",
                self.global_data.get(BKAUDIT_EVENT_RT_INDEX_SET_ID),
            ),
        ):
            name = f"plugin.{kind}"
            if not positive_id(registration_id):
                self.add(name, "MISSING", f"未登记正整数 {registration}")
                continue
            plugins = list(
                CollectorPlugin.objects.filter(
                    namespace=settings.DEFAULT_NAMESPACE, plugin_scene=kind, **{query_field: registration_id}
                )[:2]
            )
            if len(plugins) != 1:
                self.compare(name, False, f"{registration} 未指向唯一的本空间 {kind} 插件")
                continue
            plugin = plugins[0]
            saved = obj(plugin.bkbase_v4_resources)
            raw_id, table = saved.get("source_raw_data_id"), saved.get("result_table_id")
            if positive_id(raw_id):
                plugin_ids[kind] = str(raw_id).lstrip("0")
            if not positive_id(raw_id) or not nonblank(table):
                self.add(name, "MISSING", f"插件 {plugin.collector_plugin_id} 缺数字 DataID 或结果表登记")
            else:
                self.compare(
                    name,
                    saved.get("ready") is True and not saved.get("blocked") and plugin.has_storage,
                    f"插件 {plugin.collector_plugin_id} 的本地 ready / blocked / has_storage",
                )
            storage_refs = obj(saved.get("storages"))
            expected = {
                key: (saved.get(key), ref_kind)
                for key, ref_kind in (
                    ("data_id", "DataId"),
                    ("clean", "Clean"),
                    ("result_table", "ResultTable"),
                )
            }
            expected["storages.main"] = (storage_refs.get("main"), "DataStorage")
            if kind == "collector" and (
                plugin.has_replica_storage or self.scoped.get(DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY)
            ):
                expected["storages.replica"] = (storage_refs.get("replica"), "DataStorage")
            self.refs(f"{name}.refs", expected)
            if kind == "event" and table:
                self.compare(
                    "plugin.event.table",
                    self.scoped.get(DORIS_EVENT_BKBASE_RT_ID_KEY) == table,
                    f"事件插件与 {DORIS_EVENT_BKBASE_RT_ID_KEY} 应指向同一结果表",
                )
        if len(plugin_ids) == 2:
            self.compare("plugin.dataids", plugin_ids["collector"] != plugin_ids["event"], "普通采集和事件不能共用 DataID")

    def assets_and_strategy(self):
        system = get_builtin_asset_system_id()
        required_assets = {asset.id for asset in BUILTIN_ASSET_RESOURCE_TYPES}
        available_types = set(
            ResourceType.objects.filter(system_id=system, resource_type_id__in=required_assets).values_list(
                "resource_type_id", flat=True
            )
        )
        missing_types = sorted(required_assets - available_types)
        self.require(
            "asset.resource_types",
            not missing_types,
            "缺少：" + ", ".join(missing_types) if missing_types else "内置资源类型齐全",
        )
        self.require("asset.system", System.objects.filter(system_id=system).exists(), "内置资产 System 登记")
        snapshots = {
            snap.resource_type_id: snap
            for snap in Snapshot.objects.filter(
                system_id=system,
                join_data_type=JoinDataType.ASSET,
                resource_type_id__in=required_assets,
            )
        }
        for asset in sorted(required_assets):
            snap = snapshots.get(asset)
            if asset not in available_types or snap is None or not nonblank(snap.bkbase_table_id):
                self.add(f"asset.{asset}", "MISSING", "核对本地资源类型、快照和快照结果表登记")
            else:
                self.compare(
                    f"asset.{asset}",
                    snap.status == SnapshotRunningStatus.RUNNING,
                    f"快照 {snap.pk} 本地状态应为 running",
                )
        manual = snapshots.get(ResourceEnum.MANUAL_EVENT.id)
        manual_rt = manual.bkbase_table_id if manual else None
        self.add("base.manual_event_table", "NA", "系统默认策略内部初始化豁免场景表授权；快照和策略输入仍分别核对")

        strategy_id = self.global_data.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY)
        if not positive_id(strategy_id):
            self.add("strategy.record", "MISSING", f"缺少 {INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY} 登记")
        else:
            strategy = Strategy.objects.filter(
                pk=strategy_id,
                namespace=settings.DEFAULT_NAMESPACE,
                source=StrategySource.SYSTEM,
                strategy_type=StrategyType.RULE,
            ).first()
            if not strategy:
                self.add("strategy.record", "MISMATCH", "默认策略登记未指向本空间系统规则")
            else:
                flow = obj(obj(strategy.backend_data).get("bkbase_v4"))
                self.compare(
                    "strategy.record",
                    strategy.status == StrategyStatusChoices.RUNNING and flow.get("flow_write") is None,
                    f"策略 {strategy.pk} 本地状态应为 running 且无遗留写保护",
                )
                self.compare(
                    "strategy.input",
                    nonblank(manual_rt) and obj(obj(strategy.configs).get("data_source")).get("rt_id") == manual_rt,
                    "默认策略输入应指向手工事件快照结果表",
                )
                self.refs("strategy.flow_ref", {"flow": (flow.get("flow"), "Flow")})

    def storage(self):
        # 仅核对已保存的存储声明，不发连接探测或比较 BKBase 实际配置。
        local_map = obj(self.scoped.get(BKBASE_V4_STORAGE_CLUSTER_MAP))
        event_doris = self.global_data.get(EVENT_DORIS_CLUSTER_ID_KEY)
        log_doris = obj(self.scoped.get(DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY)).get("bkbase_cluster_id")
        es_refs = obj(local_map.get("es")).values()
        if not (
            positive_id(self.scoped.get(DEFAULT_STORAGE_CONFIG_KEY))
            and positive_id(self.global_data.get(EVENT_ES_CLUSTER_ID_KEY))
            and es_refs
        ):
            self.add("storage.es", "MISSING", f"核对 {DEFAULT_STORAGE_CONFIG_KEY}、{EVENT_ES_CLUSTER_ID_KEY} 和本地 ES Ref")
        else:
            self.compare(
                "storage.es",
                any(
                    obj(ref).get("tenant") == settings.BK_TENANT_ID
                    and obj(ref).get("kind") == "ElasticSearch"
                    and all(nonblank(obj(ref).get(field)) for field in ("namespace", "name"))
                    for ref in es_refs
                ),
                "本地至少应登记一个本租户 ES Ref；不检查 BKLog 远端映射",
            )
        for name, kind, cluster in (
            ("kafka", "Kafka", self.scoped.get(DEFAULT_QUEUE_STORAGE_CLUSTER_KEY)),
            ("hdfs", "Hdfs", self.scoped.get(DEFAULT_HDFS_STORAGE_CLUSTER_KEY)),
            ("event_doris", "Doris", event_doris),
            ("log_doris", "Doris", log_doris),
        ):
            mapping = "doris" if kind == "Doris" else name
            ref = obj(local_map.get(mapping)).get(cluster) if nonblank(cluster) else None
            self.refs(f"storage.{name}", {name: (ref, kind)})
        physical = self.scoped.get(DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY)
        stored = obj(self.scoped.get(DORIS_EVENT_STORAGE_CONFIG_KEY)).get("physical_table_name")
        if not nonblank(physical) or not nonblank(stored):
            self.add("storage.event_target", "MISSING", f"缺少 {DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY} 或存储配置中的物理表")
        else:
            parts = physical.split(".")
            self.compare(
                "storage.event_target",
                physical == stored and len(parts) == 2 and all(nonblank(p) for p in parts),
                "事件物理目标应为 库名.表名，且与本地入库配置一致",
            )
        # 环境声明可能已清理；已有绑定时以保存目标为准。有显式声明或本地映射时报告漂移，不重绑。
        doris_ref = obj(obj(local_map.get("doris")).get(event_doris)) if nonblank(event_doris) else {}
        ref_name = doris_ref.get("name")
        env = "BKAPP_INIT_BKBASE_V4_CONFIG"
        try:
            declared = get_secret_json(env, {})
            if not isinstance(declared, dict):
                raise ValueError("invalid root")
        except Exception:
            self.add("storage.doris_database", "MISMATCH", f"{env} 不是有效 JSON 对象（不回显值）")
        else:
            local_dbs = obj(obj(self.scoped.get(BKBASE_V4_FLOW_CONFIG)).get("doris_databases"))
            declared_profile = obj(obj(declared.get(settings.DEFAULT_NAMESPACE)).get("flow_config"))
            env_dbs = obj(declared_profile.get("doris_databases"))
            if nonblank(ref_name) and nonblank(physical) and "." in physical:
                saved_db = physical.split(".", 1)[0]
                values = [dbs[ref_name] for dbs in (env_dbs, local_dbs) if ref_name in dbs]
                self.compare(
                    "storage.doris_database",
                    all(value == saved_db for value in values),
                    "核对已绑定物理库名、Doris Ref.name、本地 flow_config 和显式部署声明",
                )
            else:
                self.add("storage.doris_database", "NA", "先补齐事件 Doris 引用和物理表登记")

    def notification_url(self):
        # 与风险通知共用地址解析；目标域名由运维核对，不请求页面或发送通知。
        key = f"BKAPP_{settings.APP_CODE.replace('-', '_').upper()}_SAAS_URL"
        url = get_saas_url(settings.APP_CODE)
        detail = "未解析到前端地址"
        if url:
            detail = "地址格式异常或包含敏感信息，已隐藏"
            prefix = f"{url}/risk-manage/detail/"
            try:
                safe, _ = safe_url(prefix)
            except ValueError:
                safe = None
            if safe == prefix and url.startswith(("http://", "https://")):
                detail = f"实际地址：{url}；风险链接示例：{prefix}<risk_id>"
        self.add("notification.saas_url", "OBSERVE", f"{key}｜{detail}；请核对通知 Worker 的前端地址")

    def browser_origins(self):
        web = origin(get_saas_url(settings.APP_CODE))
        # 反向代理可能把 API 暴露在 Web 同域，不能用网关回源地址推断浏览器 Origin。
        prefix = os.getenv("AUDIT_AJAX_URL_PREFIX", "")
        api = web if prefix.startswith("/") and not prefix.startswith("//") else origin(prefix)
        if not web or not api:
            self.add("browser.origin", "OBSERVE", "请核对 Web 地址，并将前端 AUDIT_AJAX_URL_PREFIX 传给自检 Job 复验跨域")
        elif web == api:
            self.add("browser.origin", "NA", "Web 与 API 同源")
        else:
            for key in ("CORS_ALLOWED_ORIGINS", "CSRF_TRUSTED_ORIGINS"):
                self.compare(f"browser.{key}", web in getattr(settings, key, []), f"BKAPP_{key} 应包含 {web}")

    def risk_whitelist(self):
        key = whitelist.RISK_WHITELIST_WORKFLOW_KEY
        if not key and os.getenv("AUDIT_PROBE_RISK_WHITELIST") != "1":
            self.add("whitelist.workflow", "OBSERVE", "未配置白名单流程；启用时请设置 BKAPP_RISK_WHITELIST_WORKFLOW_KEY")
            return
        if not settings.BKAPP_ENABLE_ITSM_V4:
            self.add("whitelist.itsm", "MISSING", "风险白名单需要 ITSM V4")
            return
        self.require("whitelist.workflow", identifier(key), "BKAPP_RISK_WHITELIST_WORKFLOW_KEY")
        portal = settings.ITSM_V4_WORKFLOW_PORTAL_ID
        self.require("whitelist.portal", nonblank(portal) and portal != "DEFAULT", "BKAPP_ITSM_V4_WORKFLOW_PORTAL_ID")
        path = "/risk_whitelist_callback/callback/"
        prefix = settings.BKAUDIT_CALLBACK_URL_PREFIX
        self.compare(
            "whitelist.callback",
            bool(scene_constants.get_scene_permission_callback_url())
            and whitelist.RISK_WHITELIST_CALLBACK_URL == prefix.rstrip("/") + path,
            "BKAPP_BKAUDIT_CALLBACK_URL_PREFIX 应为网关前缀，末尾不带斜杠",
        )
        directory = Path(settings.BASE_DIR) / "support-files/apigw"

        resources = yaml.safe_load((directory / "resources.yaml").read_text(encoding="utf-8"))
        operation = resources["paths"].get(path, {}).get("post", {}).get("operationId")
        self.compare(
            "whitelist.definition",
            operation == "risk_whitelist_callback_callback",
            f"镜像网关定义应含 POST {path}（risk_whitelist_callback_callback）",
        )
        self.add("whitelist.release", "OBSERVE", "请确认目标 stage 已发布 risk_whitelist_callback_callback，并已授权 ITSM 调用")

    def gateway_and_approval(self):
        gateway = getattr(settings, "BK_APIGW_NAME", "")
        self.require("gateway.name", nonblank(gateway), "BKAPP_BK_APIGW_NAME")
        present = nonblank(gateway) and any(
            nonblank(value)
            for value in Context.objects.filter(
                Q(key=gateway) | Q(key__endswith=f":{gateway}"),
                scope="public_key",
            ).values_list("value", flat=True)
        )
        self.require("gateway.public_key", present, "本租户数据库中的审计 APIGW 公钥记录")
        if not getattr(settings, "BKAPP_ENABLE_ITSM_V4", False):
            self.add("approval.enabled", "NA", "未启用 ITSM V4")
            return
        self.require(
            "approval.workflow",
            nonblank(scene_constants.SCENE_PERMISSION_WORKFLOW_KEY),
            "BKAPP_SCENE_PERMISSION_WORKFLOW_KEY",
        )
        self.require(
            "approval.gateway",
            nonblank(getattr(settings, "BK_CW_AITSM_APIGW_NAME", "")),
            "BKAPP_BK_CW_AITSM_APIGW_NAME",
        )
        callback = getattr(settings, "BKAUDIT_CALLBACK_URL_PREFIX", "")
        if nonblank(callback):
            self.compare(
                "approval.callback",
                bool(scene_constants.get_scene_permission_callback_url()),
                "BKAPP_BKAUDIT_CALLBACK_URL_PREFIX 应是有效网关前缀",
            )
        else:
            self.add("approval.callback", "MISSING", "BKAPP_BKAUDIT_CALLBACK_URL_PREFIX")


def local(probe):
    checks = LocalChecks(probe)
    for check in (
        checks.base,
        checks.deployment_contract,
        checks.notification_url,
        checks.browser_origins,
        checks.risk_whitelist,
        checks.gateway_and_approval,
        checks.load_config,
        checks.plugins,
        checks.assets_and_strategy,
        checks.storage,
    ):
        try:
            check()
        except Exception as exc:
            probe.emit("local." + check.__name__, "FAILED", reason="本地检查未完成", error_type=type(exc).__name__)
