"""严格初始化按依赖分两段；只有 finalize 的实际资源就绪才算完成。"""
import os

from bk_resource import resource
from django.conf import settings
from django.core.management.base import CommandError
from django.db import transaction

from api.bk_base_v4.default import CleanCreateRejected
from apps.meta.constants import GLOBAL_CONFIG_LEVEL_INSTANCE, ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.builtin_assets import (
    BUILTIN_ASSET_RESOURCE_TYPES,
    get_builtin_asset_system_id,
)
from apps.permission.handlers.resource_types import ResourceEnum
from services.web.bkbase import source as bkbase_source
from services.web.bkbase.clean import plugin_deploy_retry_steps
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBASE_V4_MAX_POLLS, BKBaseVersion, TaskState
from services.web.bkbase.exceptions import (
    BKBasePluginSourceNotFound,
    BKBasePluginSourceNotReady,
    BKBaseResourceMappingError,
)
from services.web.bkbase.snapshot_clean_provision import (
    clean_rejection_diagnosis,
    observed_bkbase_error_evidence,
    snapshot_provision_identity,
)
from services.web.databus.collector_plugin.handlers import (
    EventCollectorEtlHandler,
    PluginEtlHandler,
)
from services.web.databus.constants import (
    COLLECTOR_PLUGIN_ID,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    JoinDataType,
    PluginSceneChoices,
    SnapshotRunningStatus,
)
from services.web.databus.models import CollectorPlugin, Snapshot
from services.web.entry.constants import (
    INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY,
    INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
    get_manual_event_strategy_config,
)
from services.web.entry.init.deploy_diagnostics import (
    in_deploy_init,
    log_deploy_result,
    log_identifier,
    set_deploy_failure,
    set_deploy_step,
)
from services.web.entry.init.v4_wait import V4InitWait
from services.web.risk.handlers import EventHandler
from services.web.scene.constants import BindingType, ResourceVisibilityType
from services.web.scene.models import ResourceBinding
from services.web.strategy_v2.constants import (
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy

DEFAULT_FINALIZE_WAIT_SECONDS = 300
DEFAULT_PLUGIN_DATA_ID_ENV = {
    PluginSceneChoices.COLLECTOR: "BKAPP_INIT_BKBASE_V4_COLLECTOR_DATA_ID",
    PluginSceneChoices.EVENT: "BKAPP_INIT_BKBASE_V4_EVENT_DATA_ID",
}
_FAILED_FLOW_STATUSES = (
    StrategyStatusChoices.START_FAILED,
    StrategyStatusChoices.UPDATE_FAILED,
    StrategyStatusChoices.FAILED,
)


def _fail_default_plugin_data_id(message):
    """保存部署摘要中的明确配置原因并以原映射错误终止。"""
    set_deploy_failure(message)
    raise BKBaseResourceMappingError(message=message)


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _asset_diagnosis(snapshot):
    """只读原快照和写意图，不把旧失败正文当新回包。"""
    binding = _mapping(snapshot.bkbase_v4_resources)
    operation = _mapping(binding.get("source_provision"))
    step = _mapping(operation.get("clean_step"))
    identity = snapshot_provision_identity(snapshot, operation)
    if not operation and snapshot.status != SnapshotRunningStatus.RUNNING:
        return f"{identity}；快照本地状态={log_identifier(snapshot.status)}；未记录来源推进步骤"
    if ref := _mapping(step.get("ref")).get("name"):
        identity += f"，Clean Ref={log_identifier(ref)}"
    if step.get("accepted") is True:
        evidence = "Clean 已受理，等待回读确认运行"
    elif step.get("retry_allowed") is True:
        evidence = "已授权原 Clean 重试，本轮受理未确认"
    elif step:
        evidence = "已登记 Clean 请求，受理结果未确认"
    else:
        evidence = "未记录 Clean 提交"
    if snapshot.status == SnapshotRunningStatus.FAILED:
        count = operation.get("clean_poll_count")
        if step.get("accepted") is True:
            evidence = "Clean 已受理，未确认后续运行结果"
        timeout_messages = {
            "Snapshot Clean provisioning observation timed out",
            "Snapshot storage provisioning observation timed out",
        }
        timeout = (snapshot.status_msg or "").removesuffix("; creation outcome unknown, automatic retry disabled")
        if type(count) is int and count >= BKBASE_V4_MAX_POLLS and timeout in timeout_messages:
            target = "" if step or binding.get("clean_ready") else "前置"
            if binding.get("clean_ready"):
                evidence = "此前已确认 Clean 就绪"
            return f"{identity}；{target}观察超时（已观察 {count} 次）；{evidence}；快照未记录实际等待步骤或可展示的上游错误"
        if step.get("accepted") is False and step.get("retry_allowed") is not True:
            if rejection := clean_rejection_diagnosis(step.get("rejection")):
                return f"{identity}；{rejection}"
        if snapshot.status_msg in ("Snapshot Clean failed", "Snapshot Clean failed before Source activation"):
            evidence = "Clean 回读确认 Failed"
        elif binding.get("clean_ready"):
            evidence = "Clean 曾确认就绪，入库或首次启动未完成"
            restore_msg = snapshot.status_msg or ""
            if restore_msg.startswith("Snapshot restore ") and restore_msg.endswith(" failed"):
                failed_dep = restore_msg[len("Snapshot restore ") : -len(" failed")]
                evidence = f"首次启动依赖 {log_identifier(failed_dep)} 回读确认 Failed"
            for kind, storage_step in _mapping(operation.get("storage_steps")).items():
                if (
                    _mapping(storage_step).get("observed") == TaskState.FAILED
                    and snapshot.status_msg == f"Snapshot {kind} storage failed"
                ):
                    storage_ref = _mapping(storage_step.get("ref")).get("name")
                    evidence = f"{log_identifier(kind)} DataStorage Ref={log_identifier(storage_ref)} 回读确认 Failed"
                    break
        return f"{identity}；快照本地状态 Failed；{evidence}；未记录可展示的上游错误"
    if operation.get("handoff_ready"):
        evidence = "入库已确认就绪；等待首次启动"
    elif binding.get("clean_ready"):
        evidence = "Clean 已确认就绪；等待入库"
    elif not step:
        evidence = "等待来源或 Clean 前置检查；未记录 Clean 提交"
    if snapshot.status == SnapshotRunningStatus.RUNNING:
        evidence = "快照本地状态 Running；未确认结果表 ID"
    return f"{identity}；{evidence}"


def _plugin_diagnosis(plugin, observed):
    """优先显示本次观察到的子步骤，不打印上游自由文本。"""
    observed = _mapping(observed)
    ref = _mapping(observed.get("ref"))
    if ref.get("kind") == "Clean":
        step = "Clean"
    elif ref.get("kind") == "DataStorage":
        storages = _mapping(_mapping(plugin.bkbase_v4_resources).get("storages"))
        step = "副入库" if ref == storages.get("replica") else "主入库" if ref == storages.get("main") else "入库"
    else:
        step = "Clean/入库（未确认具体子步骤）"
    if ref.get("name"):
        step += f"，Ref={log_identifier(ref['name'])}"
    phase = observed.get("resource_phase")
    if phase in ("Pending", "Reconciling", "Ok", "Failed", "Terminating"):
        step += f"，观察 phase={phase}"
    return step


def _flow_diagnosis(strategy):
    """策略 ID、Flow 本地认领和平台回包是不同证据。"""
    identity = f"strategy_id={log_identifier(strategy.strategy_id)}"
    data = _mapping(strategy.backend_data)
    binding = _mapping(data.get("bkbase_v4"))
    flow = _mapping(binding.get("flow")).get("name")
    if flow:
        identity += f"，Flow Ref={log_identifier(flow)}"
    if op_id := binding.get("operation_id"):
        identity += f"，operation_id={log_identifier(op_id)}"
    if strategy.status in _FAILED_FLOW_STATUSES:
        return f"{identity}；策略状态={strategy.status}，请按策略 ID 核对原部署任务"
    in_progress = strategy.status in (StrategyStatusChoices.STARTING, StrategyStatusChoices.UPDATING)
    if in_progress and flow and binding.get("operation") == "wait_running" and not binding.get("pending_spec"):
        return f"{identity}；Flow 已发起，等待确认运行"
    if flow and binding.get("operation") == "wait_stopped":
        return f"{identity}；等待原 Flow 停止或配置收敛"
    if flow_id := data.get("flow_id"):
        return f"{identity}，flow_id={log_identifier(flow_id)}；等待确认原 Flow 运行"
    return f"{identity}；策略已登记，Flow 受理未确认；请按策略 ID 核对部署任务"


class StrictSystemInit:
    """复用原初始化动作和登记，不引入另一套资源状态机。"""

    def __init__(self, handler, deployment, *, wait=None, allow_default_plugin_data_id_binding=False):
        self.handler = handler
        self.deployment = deployment
        self.namespace = settings.DEFAULT_NAMESPACE
        self.wait = wait
        self.allow_default_plugin_data_id_binding = allow_default_plugin_data_id_binding
        self._deployment_applied = False

    def apply_deployment(self):
        """同一正式执行只导入一次，独立阶段仍各自校验并导入。"""
        if not self._deployment_applied:
            self.deployment.apply()
            self._deployment_applied = True

    def bootstrap(self):
        """迁移后只做不依赖本次 API/Puller 的工作。"""
        set_deploy_step("bootstrap / 导入部署声明")
        self.apply_deployment()
        set_deploy_step("bootstrap / 标准字段")
        self.handler.init_standard_fields()
        if get_bkbase_version() == BKBaseVersion.V3:
            set_deploy_step("bootstrap / ES 绑定")
            self.handler.init_es()
            set_deploy_step("bootstrap / Doris 绑定")
            self.handler.init_doris()
            set_deploy_step("bootstrap / Redis 登记")
            self.handler.init_redis()
        else:
            # 预定义 ES/Doris 已在 apply 写入本地绑定，不再次注册或修改集群。
            if self.deployment.redis:
                set_deploy_step("bootstrap / Redis 登记")
                wait = self.wait or V4InitWait.from_settings()
                self.handler.init_redis(v4_wait=wait)
            else:
                log_deploy_result("InitRedis", self.namespace, "跳过：本次没有 Redis 部署声明。")
        set_deploy_step("bootstrap / 本地基础元数据")
        self.handler.init_global_meta_config()

    def finalize(self):
        """本次工作负载可达后推进原登记；所有 Pending 共用一次等待预算。"""
        set_deploy_step("finalize / 导入部署声明" if not self._deployment_applied else "finalize / 沿用本轮部署声明")
        self.apply_deployment()
        set_deploy_step("finalize / 系统快照")
        is_v4 = get_bkbase_version() == BKBaseVersion.V4
        wait = self.wait or (V4InitWait.from_settings() if is_v4 else V4InitWait(DEFAULT_FINALIZE_WAIT_SECONDS))
        if is_v4:
            self.handler.init_snapshot(v4_wait=wait)
        else:
            self.handler.init_snapshot()
        set_deploy_step("finalize / 系统元数据")
        self.handler.init_system(strict=True)
        set_deploy_step("finalize / 内置资产")
        self.handler.init_asset(strict=True)
        set_deploy_step("finalize / 默认采集与事件插件登记")
        plugins = self.ensure_plugins()
        enable_data_id_recovery = self.allow_default_plugin_data_id_binding and is_v4
        data_id_binding_pending = enable_data_id_recovery
        data_id_step_announced = False
        retry_candidates = self.plugin_retry_candidates(plugins)
        completed_v3_plugins = set()

        def advance():
            nonlocal data_id_binding_pending, data_id_step_announced
            if data_id_binding_pending:
                pending = self.bind_configured_default_plugin_data_ids(
                    plugins, announce_step=not data_id_step_announced
                )
                data_id_step_announced = True
                if pending:
                    # 显式 DataID 未就绪时，不能让插件回退到按名称查找。
                    return pending
                data_id_binding_pending = False
                set_deploy_step("finalize / 确认资源就绪")
            pending = self.plugins_pending(
                plugins,
                retry_candidates=retry_candidates,
                suggest_data_id_configuration=enable_data_id_recovery,
                completed_v3_plugins=completed_v3_plugins if not is_v4 else None,
            )
            pending.update(self.assets_pending())
            # Flow 可启动的依赖只看事件入库和手工快照，不强求无关资产抢先完成。
            pending.update(self.rule_pending())
            return pending

        set_deploy_step("finalize / 确认资源就绪")
        wait.until_ready("deployment finalize", advance)
        set_deploy_step("finalize / ITSM V4 迁移包导入")
        if not self.handler.init_itsm_v4():
            raise CommandError("[InitItsmV4] Unfinished: ITSM V4 迁移包导入未完成，阻断发布")
        print("[InitSystem] Finalize 完成：默认采集、事件入库、内置资产和默认策略已就绪")

    def bind_configured_default_plugin_data_ids(self, plugins, *, announce_step=True):
        """解析临时 ID，保留已有绑定，并返回尚待同步的插件。"""
        if not self.allow_default_plugin_data_id_binding or get_bkbase_version() != BKBaseVersion.V4:
            return {}

        values = []
        for plugin in plugins:
            variable = DEFAULT_PLUGIN_DATA_ID_ENV.get(plugin.plugin_scene)
            value = os.environ.get(variable) if variable else None
            if value not in (None, ""):
                values.append((plugin, variable, value))
        if not values:
            return {}
        if announce_step:
            set_deploy_step("finalize / 默认插件 DataID 回读")
        configured = []
        for plugin, variable, value in values:
            if not value.isascii() or not value.isdecimal() or int(value) <= 0:
                _fail_default_plugin_data_id(f"{variable} 必须为 ASCII 正十进制整数；未改写插件绑定。")
            configured.append((plugin, variable, int(value)))
        if len({raw_id for _, _, raw_id in configured}) != len(configured):
            _fail_default_plugin_data_id("默认采集和事件插件不能使用相同的 BKBase V4 DataID；请核对 BKLog 配对。")

        to_bind = []
        for plugin, variable, raw_data_id in configured:
            binding = plugin.bkbase_v4_resources or {}
            if not isinstance(binding, dict):
                _fail_default_plugin_data_id("默认插件已有的 BKBase V4 来源登记格式无效；未覆盖原登记。")
            saved_id = binding.get("source_raw_data_id")
            if saved_id is not None and (type(saved_id) is not int or saved_id <= 0):
                _fail_default_plugin_data_id("默认插件已有 DataID 登记无效；未覆盖原登记。")
            if saved_id is None and any(key in binding for key in ("data_source", "data_id", "source_bk_biz_id")):
                _fail_default_plugin_data_id("默认插件已有未绑定 DataID 的来源 Ref；未重新发现或覆盖。")
            if saved_id is not None and saved_id != raw_data_id:
                _fail_default_plugin_data_id(
                    f"{variable} 与默认插件 ID={log_identifier(plugin.collector_plugin_id)} 的现有 DataID 不同；"
                    "为保护原绑定不自动换绑，请核对 BKLog 回执和审计本地登记。"
                )
            for other in plugins:
                other_binding = other.bkbase_v4_resources or {}
                other_id = other_binding.get("source_raw_data_id") if isinstance(other_binding, dict) else None
                if other.pk != plugin.pk and type(other_id) is int and other_id == raw_data_id:
                    _fail_default_plugin_data_id(
                        f"{variable} 与另一默认插件（ID={log_identifier(other.collector_plugin_id)}）的 DataID 重复；"
                        "请核对 BKLog 逐插件配对。"
                    )
            if saved_id is None:
                to_bind.append((plugin, raw_data_id, variable))

        pending = {}
        for plugin, raw_data_id, variable in to_bind:
            try:
                bkbase_source.bind_default_plugin_by_data_id(plugin, raw_data_id)
            except BKBasePluginSourceNotReady:
                pending[f"plugin {plugin.collector_plugin_id}"] = f"等待 BKBase DataSource/DataId 就绪，DataID={raw_data_id}"
                continue
            except Exception:
                message = (
                    f"默认插件 ID={log_identifier(plugin.collector_plugin_id)} 的 BKBase DataID 回读失败（{variable}）；"
                    "请核对 BKLog 同步结果、租户、接入项目和 DataId Ref，再重跑 deploy_init。"
                )
                set_deploy_failure(message)
                raise
            log_deploy_result(
                "InitPlugin",
                self.namespace,
                "已按显式 DataID 回读默认插件绑定，plugin_id=%s, raw_data_id=%s。",
                plugin.collector_plugin_id,
                raw_data_id,
            )
        return pending

    def ensure_plugins(self):
        """只认正式登记 ID；未落库的 BKLog 创建允许下次 finalize 重试。"""
        set_deploy_step("finalize / 默认采集插件登记")
        plugin_id = GlobalMetaConfig.get(
            COLLECTOR_PLUGIN_ID, config_level="namespace", instance_key=self.namespace, default=None
        )
        new_regular = plugin_id is None
        if plugin_id is None:
            # 索引集失败时一并回滚本地插件和默认 ID，下次允许重建未绑定插件。
            with transaction.atomic():
                resource.databus.collector_plugin.create_plugin(namespace=self.namespace, is_default=True)
            plugin_id = GlobalMetaConfig.get(
                COLLECTOR_PLUGIN_ID, config_level="namespace", instance_key=self.namespace, default=None
            )
        regular = list(
            CollectorPlugin.objects.filter(
                collector_plugin_id=plugin_id,
                namespace=self.namespace,
                plugin_scene=PluginSceneChoices.COLLECTOR,
            )
        )
        if len(regular) != 1:
            set_deploy_failure(f"默认采集插件 ID={log_identifier(plugin_id)} 缺失或归属不符；请核对审计本地登记。")
            raise BKBaseResourceMappingError(message="Default collector plugin binding is missing or mismatched")
        if in_deploy_init():
            action = "已读到本轮登记" if new_regular else "沿用本地登记"
            log_deploy_result("InitPlugin", self.namespace, "默认采集插件 %s，plugin_id=%s。", action, plugin_id)
        set_deploy_step("finalize / 事件插件登记")
        events = list(CollectorPlugin.objects.filter(namespace=self.namespace, plugin_scene=PluginSceneChoices.EVENT))
        new_event = not events
        if not events:
            # 旧完成标记不是插件 ID，严格模式不能据此跳过实际创建。
            EventHandler().update_or_create_rt()
            events = list(
                CollectorPlugin.objects.filter(namespace=self.namespace, plugin_scene=PluginSceneChoices.EVENT)
            )
        if len(events) != 1:
            set_deploy_failure("审计本地事件插件记录缺失或不唯一；请核对原登记。")
            raise BKBaseResourceMappingError(message="Event collector plugin binding is missing or ambiguous")
        if in_deploy_init():
            action = "已读到本轮登记" if new_event else "沿用本地登记"
            log_deploy_result(
                "InitPlugin", self.namespace, "事件插件 %s，plugin_id=%s；入库就绪另行确认。", action, events[0].collector_plugin_id
            )
        return [regular[0], events[0]]

    @staticmethod
    def plugin_retry_candidates(plugins):
        """冻结原登记且每步只授权一次；真正失败仍在资源锁内确认。"""
        return {
            plugin.pk: steps
            for plugin in plugins
            if (steps := plugin_deploy_retry_steps(plugin.bkbase_v4_resources or {})) is not None
        }

    @staticmethod
    def plugins_pending(
        plugins, *, retry_candidates=None, suggest_data_id_configuration=False, completed_v3_plugins=None
    ):
        """使用原清洗入库推进，但明确错误向部署命令传播，不等成超时。"""
        if retry_candidates is None:
            retry_candidates = StrictSystemInit.plugin_retry_candidates(plugins)
        pending = {}
        for original in plugins:
            # V3 更新会停启清洗。只在本次 finalize 内跳过已成功的插件，下次部署仍正常更新。
            if completed_v3_plugins is not None and original.pk in completed_v3_plugins:
                continue
            plugin = CollectorPlugin.objects.get(pk=original.pk)
            handler = EventCollectorEtlHandler if plugin.plugin_scene == PluginSceneChoices.EVENT else PluginEtlHandler
            try:
                observed = handler(plugin=plugin).create_or_update(
                    raise_errors=True, deploy_retry_steps=retry_candidates.get(plugin.pk)
                )
            except BKBasePluginSourceNotReady:
                pending[f"plugin {plugin.collector_plugin_id}"] = "等待 BKBase DataSource/DataId 就绪"
                continue
            except Exception as error:
                set_deploy_step(f"finalize / 采集插件 plugin_id={plugin.collector_plugin_id}")
                rejection = (
                    clean_rejection_diagnosis(error.rejection) if isinstance(error, CleanCreateRejected) else None
                )
                if (
                    suggest_data_id_configuration
                    and plugin.plugin_scene in DEFAULT_PLUGIN_DATA_ID_ENV
                    and isinstance(error, BKBasePluginSourceNotFound)
                ):
                    variable = DEFAULT_PLUGIN_DATA_ID_ENV[plugin.plugin_scene]
                    rejection = (
                        "BKBase V4 按插件英文名没有找到 DataSource；请让 BKLog 确认插件已同步及 DataID，" f"再设置 {variable} 并重跑 deploy_init。"
                    )
                response = observed_bkbase_error_evidence(error)
                evidence = f"{response}；未记录可展示的错误原因" if response else "未记录可展示的上游响应"
                set_deploy_failure(rejection or f"Clean/入库推进出错（{evidence}）；未确认具体子步骤，请按插件 ID 核对本轮日志。")
                raise
            plugin.refresh_from_db()
            if observed and observed.get("task_state") == TaskState.FAILED:
                set_deploy_step(f"finalize / 采集插件 plugin_id={plugin.collector_plugin_id}")
                set_deploy_failure(f"{_plugin_diagnosis(plugin, observed)}；已确认失败，未记录可展示的上游原因。")
                raise BKBaseResourceMappingError(message=f"Collector plugin {plugin.collector_plugin_id} failed")
            ready = (
                (plugin.bkbase_v4_resources or {}).get("ready")
                if get_bkbase_version() == BKBaseVersion.V4
                else plugin.has_storage
            )
            if not ready:
                pending[f"plugin {plugin.collector_plugin_id}"] = f"尚未就绪：{_plugin_diagnosis(plugin, observed)}"
            elif completed_v3_plugins is not None:
                completed_v3_plugins.add(plugin.pk)
        return pending

    @staticmethod
    def assets_pending():
        """检查六项实际快照，不用 init_asset 的接受标记代替运行态。"""
        pending = {}
        for asset in BUILTIN_ASSET_RESOURCE_TYPES:
            snapshot = Snapshot.objects.filter(
                system_id=get_builtin_asset_system_id(), resource_type_id=asset.id, join_data_type=JoinDataType.ASSET
            ).first()
            if snapshot and snapshot.status == SnapshotRunningStatus.FAILED:
                set_deploy_step(f"finalize / 内置资产 {asset.id}")
                set_deploy_failure(f"[InitAsset] Failed｜{_asset_diagnosis(snapshot)}；请用快照 ID 查 Worker 日志。")
                raise BKBaseResourceMappingError(
                    message=f"Built-in asset {asset.id} failed; fix the cause and rerun finalize"
                )
            if not snapshot or snapshot.status != SnapshotRunningStatus.RUNNING or not snapshot.bkbase_table_id:
                pending[f"asset {asset.id}"] = _asset_diagnosis(snapshot) if snapshot else "审计本地未读到快照登记"
        return pending

    @transaction.atomic
    def _restore_legacy_strategy_id(self, rt_id):
        """旧入口只保存完成标记。仅在原系统策略和场景归属都唯一时补登记，不按名称认领。"""
        set_deploy_step("finalize / 默认 Flow")
        candidates = list(
            Strategy.objects.select_for_update()
            .filter(
                namespace=self.namespace,
                source=StrategySource.SYSTEM,
                strategy_type=StrategyType.RULE,
                strategy_name=get_manual_event_strategy_config(rt_id)["strategy_name"],
                configs__data_source__rt_id=rt_id,
            )
            .values_list("strategy_id", flat=True)[:2]
        )
        scene = self.handler._get_default_scene()
        binding = None
        if len(candidates) == 1 and scene:
            binding = (
                ResourceBinding.objects.select_for_update()
                .filter(
                    resource_type=ResourceVisibilityType.STRATEGY,
                    resource_id=str(candidates[0]),
                    binding_type=BindingType.SCENE_BINDING,
                )
                .first()
            )
        if (
            not binding
            or binding.binding_systems.exists()
            or list(binding.binding_scenes.values_list("scene_id", flat=True)) != [scene.pk]
        ):
            set_deploy_failure("旧默认策略缺少 ID，无法唯一确认系统策略、手工事件结果表和默认场景，请核对原绑定。")
            raise BKBaseResourceMappingError(message="Legacy default strategy binding is missing or ambiguous")
        claim, _ = GlobalMetaConfig.objects.get_or_create(
            config_level=ConfigLevelChoices.GLOBAL,
            instance_key=GLOBAL_CONFIG_LEVEL_INSTANCE,
            config_key=INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
            defaults={"config_value": candidates[0]},
        )
        if type(claim.config_value) is not int or claim.config_value != candidates[0]:
            set_deploy_failure("默认策略 ID 登记冲突，请核对原登记。")
            raise BKBaseResourceMappingError(message="Default strategy ID conflicts with legacy binding")
        return claim.config_value

    def rule_pending(self):
        """Doris 事件物理表及手工事件快照就绪后才允许创建默认 Flow。"""
        physical = GlobalMetaConfig.get(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY, config_level="namespace", instance_key=self.namespace, default=None
        )
        event = CollectorPlugin.objects.filter(namespace=self.namespace, plugin_scene=PluginSceneChoices.EVENT).first()
        ready = event and event.has_storage
        if get_bkbase_version() == BKBaseVersion.V4:
            ready = ready and (event.bkbase_v4_resources or {}).get("ready")
        if not ready or not isinstance(physical, str) or not physical.strip():
            plugin = f"plugin_id={event.collector_plugin_id}，" if event else ""
            return {"event physical table": f"{plugin}等待事件 Doris 入库和物理表；本次检查未发起 Flow"}
        snapshot = Snapshot.objects.filter(
            system_id=get_builtin_asset_system_id(),
            resource_type_id=ResourceEnum.MANUAL_EVENT.id,
            join_data_type=JoinDataType.ASSET,
            status=SnapshotRunningStatus.RUNNING,
        ).first()
        if not snapshot or not isinstance(snapshot.bkbase_table_id, str) or not snapshot.bkbase_table_id.strip():
            return {"manual event snapshot": "等待手工事件快照及结果表就绪；本次检查未发起 Flow"}
        self.handler.init_system_rule_audit()
        strategy_id = GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY, default=None)
        if strategy_id is None and GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY, default=False):
            strategy_id = self._restore_legacy_strategy_id(snapshot.bkbase_table_id)
        if strategy_id is None:
            return {"default Flow": "未确认默认策略的本地登记；请查看 [InitSystemRuleAudit] 日志"}
        strategy = Strategy.objects.filter(
            strategy_id=strategy_id,
            namespace=self.namespace,
            source=StrategySource.SYSTEM,
            strategy_type=StrategyType.RULE,
        ).first()
        if strategy is None:
            set_deploy_step("finalize / 默认 Flow")
            set_deploy_failure(f"strategy_id={log_identifier(strategy_id)} 的本地登记缺失或归属不符；请核对原策略。")
            raise BKBaseResourceMappingError(message="Default Flow strategy binding is missing or mismatched")
        if ((strategy.configs or {}).get("data_source") or {}).get("rt_id") != snapshot.bkbase_table_id:
            set_deploy_step("finalize / 默认 Flow")
            set_deploy_failure(f"strategy_id={strategy_id} 的输入与手工事件快照结果表不符；请核对原绑定。")
            raise BKBaseResourceMappingError(message="Default Flow input does not match the registered manual snapshot")
        if strategy.status in _FAILED_FLOW_STATUSES:
            set_deploy_step("finalize / 默认 Flow")
            set_deploy_failure(_flow_diagnosis(strategy))
            raise BKBaseResourceMappingError(
                message=f"Default Flow {strategy_id} failed; fix the cause and rerun finalize"
            )
        return {} if strategy.status == StrategyStatusChoices.RUNNING else {"default Flow": _flow_diagnosis(strategy)}
