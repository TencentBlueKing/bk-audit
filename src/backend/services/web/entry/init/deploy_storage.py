"""严格部署的声明校验与本地配置导入，不探测平台资源可用性。"""
import os
from copy import deepcopy
from json import JSONDecodeError

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction

from apps.meta.constants import GLOBAL_CONFIG_LEVEL_INSTANCE, ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig, Namespace
from core.kms import get_secret_json
from core.tenant import use_multi_tenant_mode
from core.utils.distutils import strtobool
from services.web.bkbase.common import (
    get_bkbase_context,
    get_bkbase_version,
    resource_params,
)
from services.web.bkbase.constants import (
    BKBASE_V4_FLOW_CONFIG,
    BKBASE_V4_STORAGE_CLUSTER_MAP,
    BKBaseVersion,
)
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.bkbase.flow import _new_deployment
from services.web.databus.collector.snapshot.system.provision import _create_config
from services.web.databus.constants import (
    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
    DEFAULT_STORAGE_CONFIG_KEY,
    DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY,
    PluginSceneChoices,
)
from services.web.databus.models import CollectorPlugin
from services.web.databus.storage.serializers import CreateRedisRequestSerializer
from services.web.entry.init.deploy_diagnostics import (
    log_deploy_result,
    log_identifier,
    set_deploy_failure,
)
from services.web.entry.init.strategy_storage import (
    ENV_KEY,
    STORAGE_CONFIG,
    _validated_entries,
)
from services.web.risk.constants import (
    EVENT_DORIS_CLUSTER_ID_KEY,
    EVENT_ES_CLUSTER_ID_KEY,
)

V4_ENV_KEY = "BKAPP_INIT_BKBASE_V4_CONFIG"
ES_ENV_KEY = "BKAPP_INIT_ES_CONFIG"
DORIS_ENV_KEY = "BKAPP_INIT_DORIS_CONFIG"
REDIS_ENV_KEY = "BKAPP_INIT_REDIS_CONFIG"
REF_KINDS = {"es": "ElasticSearch", "doris": "Doris", "kafka": "Kafka", "hdfs": "Hdfs"}
STORAGE_LABELS = {"es": "ES", "doris": "Doris", "kafka": "Kafka", "hdfs": "HDFS"}


def invalid(env, space, field, reason):
    """只暴露变量和字段位置，不回显包含凭据的声明。"""
    detail = f"{env}: space={log_identifier(space) if space else '实例级'}, field={field}；{reason}"
    set_deploy_failure(detail)
    return BKBaseResourceMappingError(message=f"部署配置无效：{detail}")


def _read_json(env, default):
    try:
        return get_secret_json(env, default)
    except ImproperlyConfigured:
        # 本入口始终提供默认值，get_secret_json 的配置异常来自 JSON 解析。
        set_deploy_failure(f"{env}: space=实例级, field=root；JSON 格式错误。")
        raise


def _log_import_commit(results):
    for space, outcome in results.items():
        for changed, label in ((True, "本地配置已写入"), (False, "本地配置沿用已有值")):
            if keys := outcome.get(changed):
                log_deploy_result("部署导入", space, "%s：%s。", label, "、".join(keys))


class DeployStorage:
    """同一份已校验声明用于 preflight 与初始化，避免两套解释规则。"""

    def __init__(self):
        self.v4 = get_bkbase_version() == BKBaseVersion.V4
        if self.v4:
            self._validate_v4_settings()
        self.strategy = _read_json(ENV_KEY, {})
        try:
            self.entries = _validated_entries(self.strategy)
        except BKBaseResourceMappingError:
            # 兼容旧的非严格入口；字段定位仍由共用的校验返回。
            set_deploy_failure(f"{ENV_KEY} 的 Kafka/HDFS 写端声明无效；字段定位见命令错误。")
            raise
        self.spaces = set(self.strategy) | {settings.DEFAULT_NAMESPACE}
        for space in self.spaces:
            for kind in STORAGE_CONFIG:
                if not isinstance(self.strategy.get(space, {}).get(kind), dict) or not self.strategy[space][kind]:
                    raise invalid(ENV_KEY, space, kind, f"缺少 {STORAGE_LABELS[kind]} 写端声明")
                if self.v4 and "ref" not in self.strategy[space][kind]:
                    raise invalid(ENV_KEY, space, f"{kind}.ref", "BKBase V4 写端需要正式 Ref")
            log_deploy_result("部署预检", space, "Kafka/HDFS 写端声明通过：%s（%s）。", ENV_KEY, "含正式 Ref" if self.v4 else "V3 集群 ID")
        self.es = self._storage_list(ES_ENV_KEY)
        self.doris = self._storage_list(DORIS_ENV_KEY)
        redis = _read_json(REDIS_ENV_KEY, [])
        if not isinstance(redis, list):
            raise invalid(REDIS_ENV_KEY, settings.DEFAULT_NAMESPACE, "root", "Redis 声明应为 JSON 数组")
        # Serializer 只做本地字段校验，不建立连接或查询集群。
        serializer = CreateRedisRequestSerializer(data=redis, many=True)
        if not serializer.is_valid():
            raise invalid(REDIS_ENV_KEY, settings.DEFAULT_NAMESPACE, "redis declaration", "Redis 字段缺失或类型不符")
        self.redis = serializer.validated_data
        self._validate_redis(self.redis)
        self._validate_consumer()
        if not isinstance(settings.ASSET_RT_STORAGE_CLUSTER, str) or not settings.ASSET_RT_STORAGE_CLUSTER.strip():
            raise invalid(
                "BKAPP_ASSET_RT_STORAGE_CLUSTER", settings.DEFAULT_NAMESPACE, "cluster_id", "缺少资产入库 HDFS 集群 ID"
            )
        log_deploy_result("部署预检", settings.DEFAULT_NAMESPACE, "资产入库 HDFS 集群已声明：BKAPP_ASSET_RT_STORAGE_CLUSTER。")
        self.v4_config = _read_json(V4_ENV_KEY, {}) if self.v4 else {}
        if self.v4:
            self._validate_v4()

    def _validate_redis(self, declarations, *, require_fallback=False):
        """Redis 声明只做本地结构校验；首装静态预检才要求新建快照的 fallback 候选。"""
        for config in declarations:
            if config["namespace"] not in self.spaces:
                raise invalid(REDIS_ENV_KEY, config["namespace"], "namespace", "该空间未声明 Kafka/HDFS 写端")
        if not self.v4:
            if not declarations:
                raise invalid(REDIS_ENV_KEY, settings.DEFAULT_NAMESPACE, "root", "BKBase V3 必须配置 Redis")
            log_deploy_result("部署预检", settings.DEFAULT_NAMESPACE, "BKBase V3 要求 Redis，%s 校验通过。", REDIS_ENV_KEY)
            return
        kinds = ["action", "resource_type"]
        if settings.SNAPSHOT_USERINFO_RESOURCE_URL:
            kinds.append("user")
        missing_refs = []
        context = get_bkbase_context()
        for kind in kinds:
            try:
                explicit = _create_config(kind, context)
            except BKBaseResourceMappingError as error:
                malformed_json = isinstance(error.__cause__, JSONDecodeError)
                raise invalid(
                    "BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE",
                    settings.DEFAULT_NAMESPACE,
                    "root" if malformed_json else "declaration",
                    "JSON 格式错误" if malformed_json else "系统快照创建声明无效；请核对根对象、快照项和 Redis Ref",
                ) from None
            if explicit is None:
                missing_refs.append(kind)
        candidates = {
            config["redis_name_en"] for config in declarations if config["namespace"] == settings.DEFAULT_NAMESPACE
        }
        if require_fallback and missing_refs and len(candidates) != 1:
            raise invalid(
                REDIS_ENV_KEY,
                settings.DEFAULT_NAMESPACE,
                "unique Redis fallback candidate",
                f"首装需要且只能配置一个默认空间的 Redis 兜底候选；目前 {len(candidates)} 个",
            )
        if not missing_refs:
            fallback = "已声明系统快照 Redis Ref，不要求兜底"
        elif require_fallback:
            fallback = f"首装时 {'、'.join(missing_refs)} 需要 Redis 兜底，已校验唯一候选"
        else:
            fallback = "常规预检不要求 Redis 兜底；首装未声明快照 Redis Ref 时需要唯一候选"
        log_deploy_result("部署预检", settings.DEFAULT_NAMESPACE, "%s：%s。", REDIS_ENV_KEY, fallback)

    def _storage_list(self, env):
        values = _read_json(env, [])
        if not isinstance(values, list):
            raise invalid(env, settings.DEFAULT_NAMESPACE, "root", "存储声明应为 JSON 数组")
        if not values:
            raise invalid(env, settings.DEFAULT_NAMESPACE, "root", "缺少存储声明")
        result = {}
        for value in values:
            if not isinstance(value, dict) or not isinstance(value.get("namespace"), str):
                raise invalid(env, "", "namespace", "每项应为对象，并用字符串标明审计空间")
            space = value["namespace"]
            if space in result:
                raise invalid(env, space, "duplicate namespace", "同一审计空间只能声明一个集群")
            result[space] = value
        for space in self.spaces:
            if space not in result:
                raise invalid(env, space, "namespace", "该审计空间缺少存储声明")
            config = result[space]
            if env == DORIS_ENV_KEY or self.v4:
                if config.get("pre_defined") is not True:
                    raise invalid(env, space, "pre_defined", "当前版本需要预建集群，必须设置为 true")
                extra = config.get("pre_defined_extra_config")
                if (
                    not isinstance(extra, dict)
                    or not isinstance(extra.get("bkbase_cluster_id"), str)
                    or not extra["bkbase_cluster_id"].strip()
                ):
                    raise invalid(env, space, "pre_defined_extra_config.bkbase_cluster_id", "需要非空字符串类型的 BKBase ID")
                if env == ES_ENV_KEY and (type(extra.get("cluster_id")) is not int or extra["cluster_id"] <= 0):
                    raise invalid(env, space, "pre_defined_extra_config.cluster_id", "需要正整数类型的 BKLog ID")
                if env == ES_ENV_KEY:
                    log_deploy_result(
                        "部署预检",
                        space,
                        "%s：预建 ES 已声明 BKLog ID=%s、BKBase ID=%s；正式 Ref 按 BKBase ID 查找。",
                        env,
                        log_identifier(extra["cluster_id"]),
                        log_identifier(extra["bkbase_cluster_id"]),
                    )
                else:
                    log_deploy_result(
                        "部署预检", space, "%s：预建 Doris 已声明 BKBase ID=%s。", env, log_identifier(extra["bkbase_cluster_id"])
                    )
            else:
                log_deploy_result("部署预检", space, "%s：已检查 BKBase V3 的 ES 声明。", env)
        return result

    @staticmethod
    def _validate_consumer():
        env = "BKAPP_INIT_KAFKA_CONFIG"
        config = _read_json(env, {})
        if not isinstance(config, dict):
            raise invalid(env, "", "root", "Kafka 消费端声明应为 JSON 对象")
        brokers = config.get("bootstrap_servers")
        if not (
            (isinstance(brokers, str) and brokers.strip())
            or (
                isinstance(brokers, list)
                and brokers
                and all(isinstance(item, str) and item.strip() for item in brokers)
            )
        ):
            raise invalid(env, "", "bootstrap_servers", "Kafka 消费端需要非空地址或非空地址数组")
        if not isinstance(config.get("group_id"), str) or not config["group_id"].strip():
            raise invalid(env, "", "group_id", "Kafka 消费端需要非空消费组字符串")
        protocol = config.get("security_protocol", "PLAINTEXT")
        if protocol not in ("PLAINTEXT", "SSL", "SASL_PLAINTEXT", "SASL_SSL"):
            raise invalid(env, "", "security_protocol", "Kafka 消费端协议应为 PLAINTEXT、SSL、SASL_PLAINTEXT 或 SASL_SSL")
        if protocol.startswith("SASL"):
            for key in ("sasl_mechanism", "sasl_plain_username", "sasl_plain_password"):
                if not isinstance(config.get(key), str) or not config[key].strip():
                    raise invalid(env, "", key, "Kafka SASL 消费端此字段必填且必须为字符串")
        log_deploy_result(
            "部署预检",
            "实例级",
            "Kafka 消费端声明通过：%s（检查地址、消费组及 %s 所需字段；独立于 Kafka/HDFS 写端）。",
            env,
            protocol,
        )

    @staticmethod
    def _validate_v4_settings():
        if use_multi_tenant_mode():
            if not settings.AUDIT_INSTANCE_TENANT_ID:
                raise invalid("BKAPP_AUDIT_INSTANCE_TENANT_ID", "", "required", "多租户实例必须声明租户")
            if settings.BKBASE_V4_TENANT != settings.AUDIT_INSTANCE_TENANT_ID:
                raise invalid("BKAPP_BKBASE_V4_TENANT", "", "must match instance tenant", "BKBase V4 租户必须与审计实例租户一致")
        if not isinstance(settings.BKBASE_V4_NAMESPACE, str) or not settings.BKBASE_V4_NAMESPACE.strip():
            raise invalid("BKAPP_BKBASE_V4_NAMESPACE", "", "namespace", "BKBase V4 项目需要非空字符串")
        for env, value, name in (
            ("BKAPP_BKBASE_V4_STREAM_CLUSTER", settings.BKBASE_V4_STREAM_CLUSTER, "实时"),
            ("BKAPP_BKBASE_V4_BATCH_CLUSTER", settings.BKBASE_V4_BATCH_CLUSTER, "离线"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise invalid(env, "", "required", f"BKBase V4 {name}计算集群需要非空字符串")
            log_deploy_result("部署预检", "实例级", "%s计算集群已声明：%s。", name, env)

    def _validate_v4(self):
        context = get_bkbase_context()
        if not isinstance(self.v4_config, dict) or set(self.v4_config) - self.spaces:
            raise invalid(V4_ENV_KEY, "", "spaces", "应为按审计空间索引的对象，空间须先声明 Kafka/HDFS 写端")
        for space in self.spaces:
            config = self.v4_config.get(space, {})
            if not isinstance(config, dict) or set(config) - {"storage_refs", "flow_config"}:
                raise invalid(V4_ENV_KEY, space, "fields", "空间配置应为对象，只支持 storage_refs 和 flow_config")
            flow = config.get("flow_config", {})
            if not isinstance(flow, dict) or not isinstance(flow.get("operation_config", {}), dict):
                raise invalid(V4_ENV_KEY, space, "flow_config.operation_config", "Flow 配置和运行参数应为对象")
            refs = config.get("storage_refs", {})
            if not isinstance(refs, dict) or set(refs) - REF_KINDS.keys():
                raise invalid(V4_ENV_KEY, space, "storage_refs", "Ref 映射应为对象，只支持 es、doris、kafka、hdfs")
            for storage_type, mapping in refs.items():
                field = f"storage_refs.{storage_type}"
                if not isinstance(mapping, dict):
                    raise invalid(V4_ENV_KEY, space, field, "应按 BKBase 集群 ID 填写 Ref 对象")
                for cluster_id, ref in mapping.items():
                    if not isinstance(cluster_id, str) or not cluster_id.strip():
                        raise invalid(V4_ENV_KEY, space, field, "映射键需要非空 BKBase 集群 ID")
                    path = f"{field}.{log_identifier(cluster_id)}"
                    if not isinstance(ref, dict):
                        raise invalid(V4_ENV_KEY, space, path, "Ref 应为对象")
                    for key in ("kind", "tenant", "namespace", "name"):
                        if not isinstance(ref.get(key), str) or not ref[key].strip():
                            raise invalid(V4_ENV_KEY, space, f"{path}.{key}", "Ref 字段需要非空字符串")
                    self._check_ref_identity(context, space, path, storage_type, ref)
            log_deploy_result("部署预检", space, "%s：已检查声明中的 Ref 结构及归属；已有本地绑定留待初始化阶段核对。", V4_ENV_KEY)

    @staticmethod
    def _check_ref_identity(context, space, field, storage_type, ref):
        kind = REF_KINDS[storage_type]
        try:
            resource_params(context, ref, kind=kind)
        except BKBaseResourceMappingError:
            # 与 resource_params 的校验顺序一致，只展示期望的标识，不复印未知 Ref 或异常正文。
            if not context.get("tenant"):
                reason = "当前 BKBase 租户未设置，无法核对 Ref 归属"
            elif not ref.get("tenant"):
                reason = "Ref 缺少租户"
            elif ref.get("tenant") != context["tenant"]:
                reason = f"Ref 租户不符；预期 {log_identifier(context['tenant'])}"
            elif not ref.get("namespace") or not ref.get("name"):
                reason = "Ref 缺少项目或名称"
            else:
                reason = f"Ref 类型不符；预期 {kind}"
            raise invalid(V4_ENV_KEY, space, field, reason) from None

    def _declared_refs(self, space):
        """合并专用声明与策略写端；同一集群无需重复填写正式 Ref。"""
        declared = deepcopy(self.v4_config.get(space, {}).get("storage_refs", {}))
        for entry_space, kind, cluster_id, ref in self.entries:
            if entry_space == space and ref is not None:
                refs = declared.setdefault(kind, {})
                if cluster_id in refs and refs[cluster_id] != ref:
                    raise invalid(
                        V4_ENV_KEY,
                        space,
                        f"storage_refs.{kind}.{log_identifier(cluster_id)}",
                        f"正式 Ref 与 {ENV_KEY} 中的同一写端 Ref 冲突",
                    )
                refs[cluster_id] = ref
        return declared

    def _check_required_refs(self, space, mapping, *, first_install=False):
        required = [
            ("es", self.es[space]["pre_defined_extra_config"]["bkbase_cluster_id"]),
            ("doris", self.doris[space]["pre_defined_extra_config"]["bkbase_cluster_id"]),
            ("hdfs", settings.ASSET_RT_STORAGE_CLUSTER),
        ]
        required.extend((kind, cluster_id) for entry_space, kind, cluster_id, _ in self.entries if entry_space == space)
        context = get_bkbase_context()
        checked = []
        for kind, cluster_id in required:
            refs = mapping.get(kind, {})
            ref = refs.get(cluster_id) if isinstance(refs, dict) else None
            field = f"storage_refs.{kind}.{log_identifier(cluster_id)}"
            if not isinstance(ref, dict):
                reason = f"缺少 {STORAGE_LABELS[kind]} Ref 映射"
                if kind == "es":
                    bklog_id = self.es[space]["pre_defined_extra_config"]["cluster_id"]
                    reason += f"；映射键取自 {ES_ENV_KEY} 的 BKBase ID，并非 BKLog ID={log_identifier(bklog_id)}"
                raise invalid(V4_ENV_KEY, space, field, reason)
            self._check_ref_identity(context, space, field, kind, ref)
            identity = "/".join(log_identifier(ref.get(key)) for key in ("kind", "tenant", "namespace", "name"))
            checked.append(f"{field}={identity}")
        log_deploy_result(
            "部署预检" if first_install else "部署导入",
            space,
            "已核对%s的必需存储 Ref：%s。",
            "部署声明" if first_install else "已有绑定和部署声明",
            "、".join(dict.fromkeys(checked)),
        )

    def check_first_install(self):
        """空库前校验正式存储 Ref 和内置实时 Flow 的集群，不查数据库或平台。"""
        self._validate_redis(self.redis, require_fallback=True)
        if self.v4:
            for space in sorted(self.spaces):
                self._check_required_refs(space, self._declared_refs(space), first_install=True)
            space = settings.DEFAULT_NAMESPACE
            self._check_event_database(
                self._declared_refs(space), self.v4_config.get(space, {}).get("flow_config"), first_install=True
            )
            # 复用运行时的选择规则；内置策略不需要离线集群。
            _new_deployment("StreamNode", space)

    def _check_event_database(self, mapping, profile, *, first_install=False, local_profile=False):
        """事件新建仅按真实 Doris Ref.name 解析目标库，不接受本地别名。"""
        space = settings.DEFAULT_NAMESPACE
        cluster_id = self.doris[space]["pre_defined_extra_config"]["bkbase_cluster_id"]
        name = mapping["doris"][cluster_id]["name"]
        databases = profile.get("doris_databases") if isinstance(profile, dict) else None
        database = databases.get(name) if isinstance(databases, dict) else None
        name_label = log_identifier(name)
        source = BKBASE_V4_FLOW_CONFIG if local_profile else V4_ENV_KEY
        if not isinstance(database, str) or not database.strip():
            field = "doris_databases" if local_profile else "flow_config.doris_databases"
            raise invalid(
                source,
                space,
                f"{field}.{name_label}",
                f"按 Doris Ref.name={name_label} 查找时缺少有效库名；不能使用本地集群别名",
            )
        log_deploy_result(
            "部署预检" if first_install else "部署导入",
            space,
            "%s：按 Doris Ref.name=%s 已找到事件库名。",
            source,
            name_label,
        )

    def _check_new_event_database(self, mapping, *, merged_profile=None, local_profile=False):
        """已有物理目标或入库登记不补映射；未知创建意图仍按原登记续跑。"""
        space = settings.DEFAULT_NAMESPACE
        physical = GlobalMetaConfig.get(
            DORIS_EVENT_PHYSICAL_TABLE_NAME_KEY, config_level="namespace", instance_key=space, default=None
        )
        if physical is not None:
            log_deploy_result("部署导入", space, "已有事件 Doris 物理目标配置，保留原记录，不重新选库。")
            return
        event = CollectorPlugin.objects.filter(namespace=space, plugin_scene=PluginSceneChoices.EVENT).first()
        if event is not None:
            resources = event.bkbase_v4_resources or {}
            if (
                event.has_storage
                or (resources.get("storages") or {}).get("main") is not None
                or (resources.get("physical_targets") or {}).get("main") is not None
                or resources.get("event_storage_create_intent") is not None
            ):
                log_deploy_result("部署导入", space, "已有事件入库登记或创建意图，沿用原登记，不重新选库。")
                return
        if merged_profile is not None:
            self._check_event_database(mapping, merged_profile, local_profile=local_profile)
            return
        profile = GlobalMetaConfig.get(
            BKBASE_V4_FLOW_CONFIG, config_level="namespace", instance_key=space, default=None
        )
        if profile is None:
            self._check_event_database(mapping, self.v4_config.get(space, {}).get("flow_config"))
        else:
            self._check_event_database(mapping, profile, local_profile=True)

    @staticmethod
    def _is_empty_config(value):
        return value in (None, "", {})

    @staticmethod
    def _put(key, value, space=None, *, env=V4_ENV_KEY):
        """锁住本地配置，缺失或空值时补写；已有不同非空绑定仍视作冲突，不静默换绑。"""
        row, created = GlobalMetaConfig.objects.select_for_update().get_or_create(
            config_key=key,
            config_level=ConfigLevelChoices.NAMESPACE if space is not None else ConfigLevelChoices.GLOBAL,
            instance_key=space if space is not None else GLOBAL_CONFIG_LEVEL_INSTANCE,
            defaults={"config_value": value},
        )
        if created:
            return True
        if row.config_value == value:
            return False
        if DeployStorage._is_empty_config(row.config_value):
            row.config_value = value
            row.save(update_fields=["config_value"])
            return True
        raise invalid(env, space or "", key, "与已有本地配置冲突；原登记保留")

    @staticmethod
    def _merge_flow_config(space, declared_profile):
        """按键增量补齐 flow_config（如新增 doris_databases）；已有不同非空键仍拒绝覆盖。"""
        row, created = GlobalMetaConfig.objects.select_for_update().get_or_create(
            config_key=BKBASE_V4_FLOW_CONFIG,
            config_level=ConfigLevelChoices.NAMESPACE,
            instance_key=space,
            defaults={"config_value": deepcopy(declared_profile)},
        )
        if created:
            return row.config_value, True, False
        existing = deepcopy(row.config_value)
        if DeployStorage._is_empty_config(existing):
            row.config_value = deepcopy(declared_profile)
            row.save(update_fields=["config_value"])
            return row.config_value, True, False
        if not isinstance(existing, dict):
            raise invalid(V4_ENV_KEY, space, BKBASE_V4_FLOW_CONFIG, "已有 Flow 配置不是对象，不能按键补写")
        changed = False
        for key, value in declared_profile.items():
            if key not in existing or DeployStorage._is_empty_config(existing[key]):
                if not DeployStorage._is_empty_config(value):
                    existing[key] = deepcopy(value)
                    changed = True
                continue
            if existing[key] == value:
                continue
            if isinstance(existing[key], dict) and isinstance(value, dict):
                for sub_key, sub_val in value.items():
                    if sub_key not in existing[key] or DeployStorage._is_empty_config(existing[key][sub_key]):
                        existing[key][sub_key] = deepcopy(sub_val)
                        changed = True
                    elif existing[key][sub_key] != sub_val:
                        raise invalid(
                            V4_ENV_KEY,
                            space,
                            f"{BKBASE_V4_FLOW_CONFIG}.{key}.{log_identifier(sub_key)}",
                            "与已有本地配置冲突；原登记保留",
                        )
                continue
            raise invalid(V4_ENV_KEY, space, f"{BKBASE_V4_FLOW_CONFIG}.{key}", "与已有本地配置冲突；原登记保留")
        if changed:
            row.config_value = existing
            row.save(update_fields=["config_value"])
        return existing, changed, True

    def apply(self):
        """先对照本次声明空间的本地登记，再原子补缺，任一冲突不会留半套配置。"""
        results = {}

        def record(space, key, changed):
            results.setdefault(space, {}).setdefault(changed, []).append(key)

        with transaction.atomic():
            for space in sorted(self.spaces):
                _, created = Namespace.objects.get_or_create(namespace=space, defaults={"name": space})
                record(space, "Namespace", created)
                for entry_space, kind, cluster_id, _ in self.entries:
                    if entry_space == space:
                        key = STORAGE_CONFIG[kind][0]
                        record(space, key, self._put(key, cluster_id, space, env=ENV_KEY))
                if not self.v4:
                    # V3 存储创建和激活仍交给原资源入口。
                    continue
                es_extra = self.es[space]["pre_defined_extra_config"]
                doris_extra = self.doris[space]["pre_defined_extra_config"]
                row, created = GlobalMetaConfig.objects.select_for_update().get_or_create(
                    config_key=BKBASE_V4_STORAGE_CLUSTER_MAP,
                    config_level=ConfigLevelChoices.NAMESPACE,
                    instance_key=space,
                    defaults={"config_value": {}},
                )
                mapping = deepcopy(row.config_value)
                if not isinstance(mapping, dict):
                    raise invalid(V4_ENV_KEY, space, "storage_refs", "已有 Ref 映射不是对象，不能按键补写")
                for kind, refs in self._declared_refs(space).items():
                    saved = mapping.setdefault(kind, {})
                    if not isinstance(saved, dict):
                        raise invalid(V4_ENV_KEY, space, f"storage_refs.{kind}", "已有 Ref 映射不是对象，不能按键补写")
                    for cluster_id, ref in refs.items():
                        if cluster_id in saved:
                            if not isinstance(saved[cluster_id], dict) or any(
                                saved[cluster_id].get(key) != ref.get(key)
                                for key in ("kind", "tenant", "namespace", "name")
                            ):
                                raise invalid(
                                    V4_ENV_KEY,
                                    space,
                                    f"storage_refs.{kind}.{log_identifier(cluster_id)}",
                                    "与已有本地 Ref 的类型、租户、项目或名称不一致；原登记保留",
                                )
                        else:
                            saved[cluster_id] = ref
                self._check_required_refs(space, mapping)
                merged_profile = None
                profile_existed = False
                if profile := self.v4_config.get(space, {}).get("flow_config"):
                    merged_profile, profile_changed, profile_existed = self._merge_flow_config(space, profile)
                    record(space, BKBASE_V4_FLOW_CONFIG, profile_changed)
                if space == settings.DEFAULT_NAMESPACE:
                    self._check_new_event_database(
                        mapping, merged_profile=merged_profile, local_profile=profile_existed
                    )
                record(space, BKBASE_V4_STORAGE_CLUSTER_MAP, created or row.config_value != mapping)
                row.config_value = mapping
                row.save(update_fields=["config_value"])
                record(
                    space,
                    DEFAULT_STORAGE_CONFIG_KEY,
                    self._put(DEFAULT_STORAGE_CONFIG_KEY, es_extra["cluster_id"], space, env=ES_ENV_KEY),
                )
                record(
                    space,
                    DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY,
                    self._put(DEFAULT_REPLICA_WRITE_STORAGE_CONFIG_KEY, doris_extra, space, env=DORIS_ENV_KEY),
                )
            if self.v4:
                default = settings.DEFAULT_NAMESPACE
                record(
                    "实例级",
                    EVENT_ES_CLUSTER_ID_KEY,
                    self._put(
                        EVENT_ES_CLUSTER_ID_KEY,
                        self.es[default]["pre_defined_extra_config"]["cluster_id"],
                        env=ES_ENV_KEY,
                    ),
                )
                record(
                    "实例级",
                    EVENT_DORIS_CLUSTER_ID_KEY,
                    self._put(
                        EVENT_DORIS_CLUSTER_ID_KEY,
                        self.doris[default]["pre_defined_extra_config"]["bkbase_cluster_id"],
                        env=DORIS_ENV_KEY,
                    ),
                )
            transaction.on_commit(lambda: _log_import_commit(results), robust=True)


def validate_deployment(*, allow_unset_init_system=False):
    """按已启用的能力开关校验部署声明；正式入口允许旧开关缺省，但不允许显式禁用。"""
    enabled = os.getenv("BKAPP_INIT_SYSTEM")
    if enabled is None:
        if not allow_unset_init_system:
            raise invalid("BKAPP_INIT_SYSTEM", "", "enabled", "严格预检需要显式开启系统初始化")
        log_deploy_result("部署预检", "实例级", "BKAPP_INIT_SYSTEM 未设置，正式部署入口按缺省允许初始化。")
    else:
        try:
            enabled = strtobool(enabled)
        except ValueError:
            raise invalid("BKAPP_INIT_SYSTEM", "", "enabled", "开关值无效；初始化要求设置为 true") from None
        if not enabled:
            raise invalid("BKAPP_INIT_SYSTEM", "", "enabled", "已显式关闭；严格部署或预检要求开启系统初始化")
        log_deploy_result("部署预检", "实例级", "BKAPP_INIT_SYSTEM 已开启。")
    return DeployStorage()
