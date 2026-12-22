# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import json
import os
from copy import deepcopy
from typing import Dict, Type

from bk_resource import resource
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import transaction
from django.utils.translation import gettext_lazy

from apps.bk_crypto.crypto import asymmetric_cipher
from apps.exceptions import InitSystemDisabled, ParamsNotValid
from apps.itsm.utils import is_itsm_v4_enabled
from apps.meta.models import Field, GlobalMetaConfig, ResourceType, System
from apps.meta.tasks import sync_iam_systems
from apps.meta.utils.builtin_assets import (
    BUILTIN_ASSET_RESOURCE_TYPES,
    get_builtin_asset_system_id,
)
from apps.meta.utils.fields import STANDARD_FIELDS
from apps.notice.constants import ADMIN_NOTICE_GROUP_ID
from apps.notice.models import NoticeGroup
from apps.permission.handlers.resource_types import ResourceEnum, ResourceTypeMeta
from core.kms import (
    INIT_PASSWORD_ENCODING_CIPHERTEXT,
    INIT_PASSWORD_ENCODING_FIELD,
    INIT_PASSWORD_ENCODING_PLAINTEXT,
    get_secret_json,
)
from core.sql.constants import Operator
from core.utils.distutils import strtobool
from services.web.bkbase.common import get_bkbase_context, get_bkbase_version
from services.web.bkbase.constants import (
    BKBASE_V4_REDIS_BINDING,
    BKBaseVersion,
    RedisRegistrationState,
)
from services.web.bkbase.exceptions import (
    BKBaseFlowOperationPending,
    BKBaseResourceMappingError,
    RedisRegistrationPending,
)
from services.web.databus.collector.snapshot.system.base import (
    create_iam_data_link,
    init_itsm_v4,
)
from services.web.databus.collector.snapshot.system.v4 import _explicit_ref
from services.web.databus.constants import (
    CLEAN_CONFIG_JSON_CONF_KEY,
    ClusterMode,
    JoinDataType,
    SnapshotRunningStatus,
    SnapShotStorageChoices,
)
from services.web.databus.models import RedisConfig, Snapshot
from services.web.databus.storage.serializers import (
    CreateRedisRequestSerializer,
    StorageCreateRequestSerializer,
)
from services.web.databus.tasks import create_or_update_plugin_etl
from services.web.entry.constants import (
    AGENT_AUTH_KEY,
    AUDIT_DOC_CONFIG_KEY,
    INIT_AGENT_CONFIG_FINISHED_KEY,
    INIT_ASSET_FINISHED_KEY,
    INIT_DOC_CONFIG_FINISHED_KEY,
    INIT_DORIS_FISHED_KEY,
    INIT_ES_FISHED_KEY,
    INIT_EVENT_FINISHED_KEY,
    INIT_FIELDS_FINISHED_KEY,
    INIT_ITSM_V4_MIGRATE_FINISHED_KEY,
    INIT_REDIS_FISHED_KEY,
    INIT_SDK_CONFIG_FINISHED_KEY,
    INIT_SNAPSHOT_FINISHED_KEY,
    INIT_SYSTEM_FINISHED_KEY,
    INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY,
    INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY,
    RUM_CONFIG_KEY,
    SDK_CONFIG_KEY,
    get_manual_event_strategy_config,
)
from services.web.entry.init.deploy import StrictSystemInit
from services.web.entry.init.deploy_diagnostics import (
    in_deploy_init,
    log_deploy_result,
    log_identifier,
    set_deploy_failure,
    set_deploy_step,
)
from services.web.entry.init.strategy_storage import init_strategy_storage
from services.web.entry.init.v4_wait import V4InitWait
from services.web.entry.serializers import AgentAuthConfigSerializer
from services.web.risk.constants import (
    EVENT_DORIS_CLUSTER_ID_KEY,
    EVENT_ES_CLUSTER_ID_KEY,
)
from services.web.risk.handlers import EventHandler
from services.web.scene.constants import (
    DEFAULT_SCENE_NAME,
    BindingType,
    ResourceVisibilityType,
    SceneStatus,
)
from services.web.scene.models import ResourceBinding, ResourceBindingScene, Scene
from services.web.strategy_v2.constants import (
    StrategySource,
    StrategyStatusChoices,
    StrategyType,
)
from services.web.strategy_v2.models import Strategy
from services.web.strategy_v2.resources import CreateStrategy, RetryStrategy


class SystemInitHelper:
    config_path = os.path.join(os.getcwd(), "support-files", "init-configs")

    def __init__(self):
        self.es_config = self.get_es_config()
        self.redis_config = self.get_redis_config()
        self.doris_config = self.get_doris_config()

    def generate_env(self):
        path = os.path.join(os.getcwd(), "init_env")
        with open(path, "w+") as file:
            file.write(f"BKAPP_INIT_ES_CONFIG={json.dumps(self.es_config)}\n")
            file.write(f"BKAPP_INIT_REDIS_CONFIG={json.dumps(self.redis_config)}\n")
            file.write(f"BKAPP_INIT_DORIS_CONFIG={json.dumps(self.doris_config)}\n")

    def get_es_config(self):
        path = os.path.join(self.config_path, "es.json")
        with open(path, "r") as file:
            config = json.loads(file.read())
        serializer = StorageCreateRequestSerializer(data=config, many=True)
        serializer.is_valid(raise_exception=True)
        return config

    def get_redis_config(self):
        path = os.path.join(self.config_path, "redis.json")
        with open(path, "r") as file:
            config = json.loads(file.read())
        serializer = CreateRedisRequestSerializer(data=config, many=True)
        serializer.is_valid(raise_exception=True)
        return config

    def get_doris_config(self):
        path = os.path.join(self.config_path, "doris.json")
        with open(path, "r") as file:
            config = json.loads(file.read())
        serializer = StorageCreateRequestSerializer(data=config, many=True)
        serializer.is_valid(raise_exception=True)
        return config


def adapt_auth_password(config: dict) -> None:
    """按资源层契约适配 auth_info.password 的编码。"""
    auth_info = config.get("auth_info")
    if not isinstance(auth_info, dict):
        return
    encoding = auth_info.pop(INIT_PASSWORD_ENCODING_FIELD, INIT_PASSWORD_ENCODING_CIPHERTEXT)
    if not settings.ENABLE_BKCRYPTO:
        return
    password = auth_info.get("password")
    if not password:
        return
    if encoding == INIT_PASSWORD_ENCODING_PLAINTEXT:
        auth_info["password"] = asymmetric_cipher.encrypt(password)
    elif encoding != INIT_PASSWORD_ENCODING_CIPHERTEXT:
        print("[InitPassword] Unknown password encoding declaration, password kept as is")


def _read_storage_declarations(env: str, kind: str):
    """沿用原配置读取和报错，只报告变量名及缺配置的原因。"""
    try:
        configs = get_secret_json(env)
    except ImproperlyConfigured as error:
        reason = "JSON 声明无法解析" if error.__cause__ else "未找到配置"
        set_deploy_failure(f"{env}：{reason}；请核对部署声明。")
        raise
    if in_deploy_init() and isinstance(configs, list) and not configs:
        log_deploy_result("部署初始化", settings.DEFAULT_NAMESPACE, "%s 没有可选 %s 声明；未执行绑定。", env, kind)
    return configs


class SystemInitHandler:
    def init_deployment(self, deployment):
        """由单次发布执行者顺序执行严格初始化的两个内部阶段。"""
        wait = V4InitWait.from_settings() if get_bkbase_version() == BKBaseVersion.V4 else None
        runner = StrictSystemInit(self, deployment, wait=wait, allow_default_plugin_data_id_binding=True)
        runner.bootstrap()
        runner.finalize()

    def init_strict(self, phase, deployment):
        """显式两段入口不改变无标志的历史初始化流程。"""
        runner = StrictSystemInit(self, deployment)
        if phase == "bootstrap":
            runner.bootstrap()
        else:
            runner.finalize()

    def init(self):
        """
        执行系统初始化。

        返回 True 表示允许继续发布，不代表默认策略已就绪。快照或 ITSM V4 迁移未完成时返回 False，
        调用方必须据此返回非零退出码，否则 pre_release_hook 的 && 链会把未完成的迁移当作发布成功。
        """
        print("[Main] Init Start")
        self.pre_init()
        self.init_standard_fields()
        self.init_es()
        self.init_doris()
        init_strategy_storage()
        if get_bkbase_version() == BKBaseVersion.V4:
            wait = V4InitWait.from_settings()
            self.init_redis(v4_wait=wait, strict=False)
            snapshot_ready = self.init_snapshot(v4_wait=wait)
        else:
            self.init_redis()
            snapshot_ready = self.init_snapshot()
        if snapshot_ready is False:
            return False
        self.init_event()
        self.create_or_update_plugin_etl()
        self.init_system()
        self.init_asset()
        self.init_system_rule_audit(strict=False)
        self.init_global_meta_config()
        if not self.init_itsm_v4():
            return False
        print("[Main] Init Finished")
        return True

    def init_itsm_v4(self):
        """返回 True 表示迁移包已导入；未完成时返回 False，由调用方阻断发布"""
        if not is_itsm_v4_enabled():
            # 未升级 ITSM V4 的部署环境：不导入迁移包，也不写完成标记，保留 V3 接口契约
            print("[InitItsmV4] Disabled by BKAPP_ENABLE_ITSM_V4, Skip")
            return True
        if not settings.BKAPP_ENABLE_ITSM_V4_MIGRATE:
            # 未开启首装导入时跳过
            print("[InitItsmV4] Disabled by BKAPP_ENABLE_ITSM_V4_MIGRATE, Skip")
            return True
        if self.pre_check(INIT_ITSM_V4_MIGRATE_FINISHED_KEY):
            print("[InitItsmV4] Already Finished, Skip")
            return True
        result = init_itsm_v4()
        if result:
            self.post_init(INIT_ITSM_V4_MIGRATE_FINISHED_KEY)
            return True
        # 迁移包未导入时 ITSM V4 流程缺失，放行发布会让审批失败，故传播未完成状态阻断发布。
        print("[InitItsmV4] Unfinished: 迁移包未导入，下一轮初始化会继续导入")
        print("[Main] Init Unfinished: ITSM V4 迁移包导入未完成，阻断发布；请排查后重试初始化")
        return False

    def pre_init(self):
        enable_system_init = strtobool(os.getenv("BKAPP_INIT_SYSTEM", "False"))
        print(f"[PreInit] Env BKAPP_INIT_SYSTEM => {enable_system_init}")
        if not enable_system_init:
            raise InitSystemDisabled()

    def pre_check(self, key):
        print(f"[PreCheck] {key}")
        inited = GlobalMetaConfig.get(key, default=False)
        print(f"[PreCheck] {key} {inited}")
        return inited

    def post_init(self, key):
        GlobalMetaConfig.set(key, True)
        print(f"[PostInit] {key} Finished")

    def _init_es(self, es_config: dict):
        # 不打印 es_config：其内容来自 get_secret()，含集群账号密码
        print("[InitEs] Start")
        adapt_auth_password(es_config)
        # 创建默认ES集群的时候，已经创建了默认namespace的collector plugin。
        cluster_id = resource.databus.storage.create_storage(es_config)
        print(f"[InitEs] Resp => {cluster_id}")
        if in_deploy_init():
            space = es_config.get("namespace", settings.DEFAULT_NAMESPACE)
            if es_config.get("pre_defined") is True:
                extra = es_config.get("pre_defined_extra_config") or {}
                log_deploy_result(
                    "InitEs",
                    space,
                    "选用预建 ES：BKLog ID=%s，声明 BKBase ID=%s。",
                    log_identifier(cluster_id),
                    log_identifier(extra.get("bkbase_cluster_id")),
                )
            else:
                log_deploy_result("InitEs", space, "存储登记返回 BKLog ID=%s。", log_identifier(cluster_id))
        GlobalMetaConfig.set(EVENT_ES_CLUSTER_ID_KEY, cluster_id)
        print("InitEs GlobalMetaConfig Set Success")
        resource.databus.storage.storage_activate(namespace=settings.DEFAULT_NAMESPACE, cluster_id=cluster_id)
        print(f"[InitEs] Default => {cluster_id}")
        if in_deploy_init():
            transaction.on_commit(
                lambda: log_deploy_result(
                    "InitEs",
                    settings.DEFAULT_NAMESPACE,
                    "本地默认绑定已保存：BKLog ID=%s。",
                    log_identifier(cluster_id),
                ),
                robust=True,
            )

    def init_es(self):
        set_deploy_step("ES 存储绑定")
        if self.pre_check(INIT_ES_FISHED_KEY):
            if in_deploy_init():
                log_deploy_result("InitEs", settings.DEFAULT_NAMESPACE, "已有初始化标记，沿用原绑定；本次未重新核验集群。")
            return
        es_configs = _read_storage_declarations("BKAPP_INIT_ES_CONFIG", "ES")
        for es_config in es_configs:
            self._init_es(es_config)
        self.post_init(INIT_ES_FISHED_KEY)

    def init_doris(self):
        set_deploy_step("Doris 存储绑定")
        if self.pre_check(INIT_DORIS_FISHED_KEY):
            if in_deploy_init():
                log_deploy_result("InitDoris", settings.DEFAULT_NAMESPACE, "已有初始化标记，沿用原绑定；本次未重新核验集群。")
            return
        doris_configs = _read_storage_declarations("BKAPP_INIT_DORIS_CONFIG", "Doris")
        for doris_config in doris_configs:
            self._init_doris(doris_config)
        self.post_init(INIT_DORIS_FISHED_KEY)

    def _init_doris(self, doris_config: dict):
        # 不打印 doris_config：其内容来自 get_secret()，含集群账号密码
        print("[InitDoris] Start")
        if not doris_config.get('pre_defined', False):
            set_deploy_failure("BKAPP_INIT_DORIS_CONFIG.pre_defined：Doris 必须使用预建集群。")
            raise ParamsNotValid(message=gettext_lazy("Doris必须是预定义的"))
        adapt_auth_password(doris_config)
        cluster_id = resource.databus.storage.create_storage(doris_config)
        print(f"[InitDoris] Resp => {cluster_id}")
        if in_deploy_init():
            extra = doris_config.get("pre_defined_extra_config") or {}
            log_deploy_result(
                "InitDoris",
                doris_config.get("namespace", settings.DEFAULT_NAMESPACE),
                "选用预建 Doris：声明 BKBase ID=%s，本地集群绑定值=%s。",
                log_identifier(extra.get("bkbase_cluster_id")),
                log_identifier(cluster_id),
            )
        GlobalMetaConfig.set(EVENT_DORIS_CLUSTER_ID_KEY, cluster_id)
        print("InitDoris GlobalMetaConfig Set Success")
        resource.databus.storage.storage_activate(
            namespace=settings.DEFAULT_NAMESPACE,
            cluster_id=cluster_id,
            cluster_mode=ClusterMode.REPLICA,
            config=doris_config['pre_defined_extra_config'],
        )
        print(f"[InitDoris] Default => {cluster_id}")
        if in_deploy_init():
            transaction.on_commit(
                lambda: log_deploy_result(
                    "InitDoris",
                    settings.DEFAULT_NAMESPACE,
                    "本地默认绑定已保存：集群绑定值=%s。",
                    log_identifier(cluster_id),
                ),
                robust=True,
            )

    def _init_redis(self, redis_config: dict):
        # 不打印 redis_config / resp：前者来自 get_secret() 含密码，后者可能回显连接信息
        print("[InitRedis] Start")
        resource.databus.storage.create_or_update_redis(redis_config)
        print("[InitRedis] Finished")

    def _v4_redis_all_bound(self, redis_configs: list) -> bool:
        """V4 声明中的每项 Redis 必须已真实 BOUND 且含有效 Ref，不能只信全局完成标记。"""
        if not redis_configs:
            return True
        context = get_bkbase_context()
        for item in redis_configs:
            if not isinstance(item, dict):
                return False
            space = item.get("namespace") or settings.DEFAULT_NAMESPACE
            name = item.get("redis_name_en")
            if not isinstance(name, str) or not name.strip():
                return False
            config = RedisConfig.objects.filter(namespace=space, redis_name_en=name, is_deleted=False).first()
            saved = (
                (config.extra or {}).get(BKBASE_V4_REDIS_BINDING) if config and isinstance(config.extra, dict) else None
            )
            if not isinstance(saved, dict) or saved.get("registration_state") != RedisRegistrationState.BOUND:
                return False
            try:
                _explicit_ref(context, saved.get("resource_ref"), "Redis", in_project=False)
            except BKBaseResourceMappingError:
                return False
        return True

    def init_redis(self, *, v4_wait: V4InitWait | None = None, strict: bool = True) -> None:
        set_deploy_step("Redis 登记")
        is_v4 = get_bkbase_version() == BKBaseVersion.V4
        finished = self.pre_check(INIT_REDIS_FISHED_KEY)
        # 单租户旧入口沿用 main：完成后不再读取首装凭据。V4 严格部署和多租户仍核对真实绑定。
        legacy_single_tenant = not strict and not settings.BKPAAS_MULTI_TENANT_MODE
        if finished and (not is_v4 or legacy_single_tenant):
            if in_deploy_init():
                log_deploy_result("InitRedis", settings.DEFAULT_NAMESPACE, "已有初始化标记，沿用原登记；本次未重新回读。")
            return
        redis_configs = _read_storage_declarations("BKAPP_INIT_REDIS_CONFIG", "Redis")
        if is_v4 and finished and self._v4_redis_all_bound(redis_configs):
            if in_deploy_init():
                log_deploy_result("InitRedis", settings.DEFAULT_NAMESPACE, "已有初始化标记且声明项均已 BOUND，沿用原登记。")
            return
        if v4_wait is None:
            for redis_config in redis_configs:
                self._init_redis(redis_config)
        else:
            unfinished = list(redis_configs)

            def advance():
                pending = {}
                for config in unfinished[:]:
                    # 初始化转换可能写入连接配置；原声明留给后续同配置续跑。
                    try:
                        self._init_redis(deepcopy(config))
                    except RedisRegistrationPending as error:
                        pending[error.asset_name] = "已受理，等待正式 Redis Ref"
                    else:
                        unfinished.remove(config)
                return pending

            v4_wait.until_ready("Redis registration", advance)
        self.post_init(INIT_REDIS_FISHED_KEY)

    def init_snapshot(self, *, v4_wait: V4InitWait | None = None):
        if get_bkbase_version() == BKBaseVersion.V4:
            kinds = ["action", "resource_type"]
            if settings.SNAPSHOT_USERINFO_RESOURCE_URL:
                kinds.append("user")
            if v4_wait is not None:

                def advance():
                    pending = {}
                    for kind in kinds[:]:
                        waiting_for = create_iam_data_link(kind, init_redis_fallback=self._resolve_snapshot_redis)
                        if waiting_for == "migration binding":
                            set_deploy_failure(f"IAM 系统快照 {kind} 缺少迁移绑定；请核对原快照声明。")
                            raise BKBaseResourceMappingError(message=f"IAM V4 {kind} requires a migration binding")
                        if waiting_for is None:
                            kinds.remove(kind)
                            if in_deploy_init():
                                log_deploy_result("InitSnapshot", settings.DEFAULT_NAMESPACE, "%s 已确认就绪。", kind)
                        else:
                            pending[kind] = waiting_for
                    return pending

                v4_wait.until_ready("IAM system snapshot", advance)
                return True
            ready = True
            for kind in kinds:
                waiting_for = create_iam_data_link(kind, init_redis_fallback=self._resolve_snapshot_redis)
                if waiting_for is not None:
                    print(f"[InitSnapshot] V4 {kind} pending: {waiting_for}")
                    ready = False
            return ready
        if self.pre_check(INIT_SNAPSHOT_FINISHED_KEY):
            return
        print("[InitSnapshot] Type => Action")
        create_iam_data_link("action")
        print("[InitSnapshot] Type => ResourceType")
        create_iam_data_link("resource_type")
        print("[InitSnapshot] Type => User")
        if settings.SNAPSHOT_USERINFO_RESOURCE_URL:
            create_iam_data_link("user")
        self.post_init(INIT_SNAPSHOT_FINISHED_KEY)

    def _resolve_snapshot_redis(self, context: dict) -> dict:
        """仅复用本审计空间唯一且已登记的同租户 Redis，允许 Redis 在其他项目。"""
        message = (
            "BKAPP_INIT_REDIS_CONFIG requires exactly one registered Redis in the snapshot space; "
            "set BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE for an explicit Redis reference"
        )
        declarations = get_secret_json("BKAPP_INIT_REDIS_CONFIG", [])
        if not isinstance(declarations, list) or any(not isinstance(item, dict) for item in declarations):
            raise BKBaseResourceMappingError(message=message)
        names = set()
        for item in declarations:
            if item.get("namespace") != settings.DEFAULT_NAMESPACE:
                continue
            name = item.get("redis_name_en")
            if not isinstance(name, str) or not name.strip():
                raise BKBaseResourceMappingError(message=message)
            names.add(name)
        # 必须先判断声明数量，不能将尚未登记的另一候选过滤掉后误选唯一项。
        if len(names) != 1:
            raise BKBaseResourceMappingError(message=message)
        config = RedisConfig.objects.filter(
            namespace=settings.DEFAULT_NAMESPACE, redis_name_en=next(iter(names)), is_deleted=False
        ).first()
        saved = (config.extra or {}).get(BKBASE_V4_REDIS_BINDING) if config and isinstance(config.extra, dict) else None
        if not isinstance(saved, dict) or saved.get("registration_state") != RedisRegistrationState.BOUND:
            raise BKBaseResourceMappingError(message=message)
        try:
            return _explicit_ref(context, saved.get("resource_ref"), "Redis", in_project=False)
        except BKBaseResourceMappingError:
            raise BKBaseResourceMappingError(message=message) from None

    def init_standard_fields(self):
        if self.pre_check(INIT_FIELDS_FINISHED_KEY):
            if in_deploy_init():
                log_deploy_result("InitStandardFields", settings.DEFAULT_NAMESPACE, "已有标记，沿用审计本地标准字段。")
            return
        print("[InitStandardFields] Start")
        with transaction.atomic():
            Field.objects.filter(is_built_in=True).delete()
            fields = Field.objects.bulk_create(STANDARD_FIELDS)
            self.post_init(INIT_FIELDS_FINISHED_KEY)
            if in_deploy_init():
                transaction.on_commit(
                    lambda: log_deploy_result(
                        "InitStandardFields",
                        settings.DEFAULT_NAMESPACE,
                        "已写入审计本地标准字段：%s 项。",
                        len(fields),
                    ),
                    robust=True,
                )
        print(
            "[InitStandardFields] Count => {}; FieldNames => {};".format(
                len(fields), ", ".join([field.field_name for field in fields])
            )
        )
        print("[InitStandardFields] End")

    def init_event(self):
        if self.pre_check(INIT_EVENT_FINISHED_KEY):
            return
        print("[InitEvent] Start")
        EventHandler().update_or_create_rt()
        print("[InitEvent] Stop")
        self.post_init(INIT_EVENT_FINISHED_KEY)

    def _builtin_asset_models_ready(self, system_id: str) -> bool:
        """核对本租户内置资产所需的 System 与六类 ResourceType 是否已实际落库。"""
        if not System.objects.filter(system_id=system_id).exists():
            return False
        required = {asset.id for asset in BUILTIN_ASSET_RESOURCE_TYPES}
        available = set(
            ResourceType.objects.filter(system_id=system_id, resource_type_id__in=required).values_list(
                "resource_type_id", flat=True
            )
        )
        return required <= available

    def init_system(self, *, strict: bool = False):
        system_id = get_builtin_asset_system_id()
        if self.pre_check(INIT_SYSTEM_FINISHED_KEY):
            if not strict or self._builtin_asset_models_ready(system_id):
                return
            print(f"[InitSystem] 已有完成标记但内置系统 {system_id} 模型不全，重新执行同步恢复")
        print("[InitSystem] Start")
        if not strict:
            sync_iam_systems()
            print("[InitSystem] Finished")
            self.post_init(INIT_SYSTEM_FINISHED_KEY)
            return
        from apps.meta.tasks import run_iam_system_sync

        acquired = run_iam_system_sync(strict=True)
        if not self._builtin_asset_models_ready(system_id):
            if not acquired:
                message = f"IAM 系统同步锁被其他进程占用，且内置系统 {system_id} 元数据尚未就绪，请稍后重试"
            else:
                message = f"IAM 系统同步已完成，但未同步到内置系统 {system_id} 及六类内置资产资源类型"
            set_deploy_failure(message)
            raise ParamsNotValid(message=message)
        print("[InitSystem] Finished")
        self.post_init(INIT_SYSTEM_FINISHED_KEY)

    def init_global_meta_config(self):
        """
        初始化配置
        从 settings 读取配置信息并存储到全局配置中。
        """

        self.init_doc_config()
        self.init_sdk_config()
        self.init_agent_config()
        if in_deploy_init():
            transaction.on_commit(
                lambda: log_deploy_result(
                    "InitGlobalMeta",
                    settings.DEFAULT_NAMESPACE,
                    "审计本地基础元数据步骤完成；沿用已有登记，空 Agent 配置不写入，本步骤不探测平台。",
                ),
                robust=True,
            )
        self.init_rum_config()

    def init_sdk_config(self):
        """
        初始化 SDK 配置

        从 settings 读取各语言 SDK 的配置信息并存储到全局配置中。

        配置说明:
            - BKAPP_GO_SDK_CONFIG: Go SDK 配置信息，通常为 JSON 格式字符串，包含 SDK 文档链接、示例代码等
            - BKAPP_JAVA_SDK_CONFIG: Java SDK 配置信息，通常为 JSON 格式字符串，包含 SDK 文档链接、示例代码等
            - BKAPP_PYTHON_SDK_CONFIG: Python SDK 配置信息，通常为 JSON 格式字符串，包含 SDK 文档链接、示例代码等

        默认值: 空字符串
        """
        if self.pre_check(INIT_SDK_CONFIG_FINISHED_KEY):
            return

        sdk_config = {
            "go_sdk": settings.BKAPP_GO_SDK_CONFIG,
            "java_sdk": settings.BKAPP_JAVA_SDK_CONFIG,
            "python_sdk": settings.BKAPP_PYTHON_SDK_CONFIG,
        }
        GlobalMetaConfig.set(SDK_CONFIG_KEY, sdk_config)
        self.post_init(INIT_SDK_CONFIG_FINISHED_KEY)

    def init_doc_config(self):
        """
        初始化文档配置

        从 settings 读取审计相关文档链接配置并存储到全局配置中。

        配置说明:
            - BKAPP_AUDIT_ACCESS_GUIDE: 审计接入指南文档链接，用于指导用户如何接入审计中心
            - BKAPP_AUDIT_OPERATION_LOG_RECORD_STANDARDS: 审计操作日志记录规范文档链接，
              用于说明操作日志的记录标准和格式要求

        默认值: 空字符串
        """
        if self.pre_check(INIT_DOC_CONFIG_FINISHED_KEY):
            return

        audit_doc_config = {
            "audit_access_guide": settings.BKAPP_AUDIT_ACCESS_GUIDE,
            "audit_operation_log_record_standards": settings.BKAPP_AUDIT_OPERATION_LOG_RECORD_STANDARDS,
        }
        GlobalMetaConfig.set(AUDIT_DOC_CONFIG_KEY, audit_doc_config)
        self.post_init(INIT_DOC_CONFIG_FINISHED_KEY)

    def init_agent_config(self):
        """首次将环境中的 Agent ping 配置写入全局配置。"""
        if self.pre_check(INIT_AGENT_CONFIG_FINISHED_KEY):
            return

        agent_config = json.loads(settings.BKAPP_AGENT_AUTH_CONFIG)
        if not agent_config:
            return

        serializer = AgentAuthConfigSerializer(data=agent_config)
        serializer.is_valid(raise_exception=True)
        GlobalMetaConfig.set(AGENT_AUTH_KEY, serializer.validated_data)
        self.post_init(INIT_AGENT_CONFIG_FINISHED_KEY)

    def init_rum_config(self):
        """
        每次初始化都覆盖 rum_config。

        不写完成标记，这样重新执行可以更新采样率和地址，也能把已开启的环境切回关闭。
        配置不完整或格式非法时写入 enabled=false，不中断 init_system。token 只留在环境变量里。
        """
        from services.web.entry.handler.entry import EntryHandler
        from services.web.entry.rum import build_rum_meta_config

        try:
            config, notes = build_rum_meta_config(version=EntryHandler.get_version())
        except Exception as err:  # NOCC:broad-except(配置构建失败时降级为关闭，避免阻断发布)
            print(f"[InitRumConfig] BuildFailed type={type(err).__name__}")
            config = {"enabled": False}
            notes = ["build_failed"]
        GlobalMetaConfig.set(RUM_CONFIG_KEY, config)
        token_configured = bool(str(getattr(settings, "BKAPP_RUM_TOKEN", "") or "").strip())
        print(
            "[InitRumConfig] enabled={} token_configured={} notes={}".format(
                config.get("enabled"), token_configured, ",".join(notes)
            )
        )

    def create_or_update_plugin_etl(self):
        """创建或更新采集入库"""
        print("[CreateOrUpdatePluginEtl] Start")
        create_or_update_plugin_etl()
        print("[CreateOrUpdatePluginEtl] Stop")

    def _precheck_builtin_assets(self, system_id: str) -> None:
        """切换本地资产身份前阻止自动迁移，并确认六类本地元数据已同步。"""
        if system_id == settings.BK_IAM_SYSTEM_ID:
            return
        resource_type_ids = {asset.id for asset in BUILTIN_ASSET_RESOURCE_TYPES}
        legacy_assets = list(
            Snapshot.objects.filter(
                system_id=settings.BK_IAM_SYSTEM_ID,
                resource_type_id__in=resource_type_ids,
                join_data_type=JoinDataType.ASSET.value,
            ).values_list("resource_type_id", flat=True)
        )
        if legacy_assets:
            raise ParamsNotValid(
                message=(
                    f"内置资产系统 ID 切换冲突：{settings.BK_IAM_SYSTEM_ID} 已登记资产 "
                    f"{', '.join(sorted(legacy_assets))}，保留原快照和 RT；不自动迁移到 {system_id}"
                )
            )
        if not System.objects.filter(system_id=system_id).exists():
            raise ParamsNotValid(message=f"内置资产本地 System 缺失：{system_id}，请等待元数据同步后重试")
        available = set(
            ResourceType.objects.filter(system_id=system_id, resource_type_id__in=resource_type_ids).values_list(
                "resource_type_id", flat=True
            )
        )
        if missing := resource_type_ids - available:
            raise ParamsNotValid(
                message=f"内置资产本地 ResourceType 缺失：{system_id} [{', '.join(sorted(missing))}]，请等待元数据同步后重试"
            )

    def init_asset(self, *, strict=False):
        """
        初始化资产
        """

        print("[InitAsset] Start")
        system_id = get_builtin_asset_system_id()
        self._precheck_builtin_assets(system_id)
        status_map = GlobalMetaConfig.get(INIT_ASSET_FINISHED_KEY, default={})
        assets: Dict[Type[ResourceTypeMeta], Dict] = {
            ResourceEnum.RISK: {},
            ResourceEnum.STRATEGY: {},
            ResourceEnum.STRATEGY_TAG: {},
            ResourceEnum.TICKET_PERMISSION: {},
            ResourceEnum.TICKET_NODE: {},
            ResourceEnum.MANUAL_EVENT: {
                CLEAN_CONFIG_JSON_CONF_KEY: {
                    "time_format": "Unix Time Stamp(milliseconds)",
                    "timestamp_len": 13,
                    "timezone": 0,
                    "time_field_name": "event_time_timestamp",
                }
            },
        }
        for asset, config in assets.items():
            resource_type_id = asset.id
            map_key = f"{system_id}-{resource_type_id}"
            if strict:
                # 上轮可能在后续资产失败，尚未来得及保存整份完成标记；以已落库的原资产为准。
                if Snapshot.objects.filter(
                    system_id=system_id,
                    resource_type_id=resource_type_id,
                    join_data_type=JoinDataType.ASSET,
                    status__in=[SnapshotRunningStatus.PREPARING, SnapshotRunningStatus.RUNNING],
                ).exists():
                    if in_deploy_init():
                        log_deploy_result(
                            "InitAsset",
                            settings.DEFAULT_NAMESPACE,
                            "asset=%s 沿用本地快照，未重复提交；运行状态另行确认。",
                            resource_type_id,
                        )
                    continue
            elif status_map.get(map_key):
                continue
            try:
                toggle_params = {
                    "system_id": system_id,
                    "resource_type_id": resource_type_id,
                    "is_enabled": True,
                    "join_data_type": JoinDataType.ASSET.value,
                    "storage_type": [
                        SnapShotStorageChoices.HDFS.value,
                        SnapShotStorageChoices.DORIS.value,
                    ],
                }
                if config:
                    toggle_params["custom_config"] = config
                result = resource.databus.collector.toggle_join_data(toggle_params)
                status_map[map_key] = True
                if strict and in_deploy_init():
                    status = result.get("status") if isinstance(result, dict) else None
                    log_deploy_result(
                        "InitAsset",
                        settings.DEFAULT_NAMESPACE,
                        "asset=%s 启用请求已返回，本地状态=%s；最终就绪另行确认。",
                        resource_type_id,
                        status if status in SnapshotRunningStatus.values else "未确认",
                    )
            except Exception as err:  # pylint: disable=broad-except
                if strict:
                    set_deploy_failure(f"[InitAsset] Failed｜asset={resource_type_id} 的启用请求未确认；请核对本轮该资产日志。")
                    raise
                print(f"[InitAsset] Failed => {system_id}-{resource_type_id}: {err}")
                status_map[map_key] = False
        GlobalMetaConfig.set(INIT_ASSET_FINISHED_KEY, status_map)
        print("[InitAsset] Finished")

    def _build_manual_event_rule(self, rt_id: str, config: dict) -> dict:
        """
        构造系统默认规则审计策略的发现规则。

        将原手写 SQL 中的 WHERE `{rt_id}`.manual_synced = 'false' 迁移为规则级 where 条件，
        并将风险信息（risk_*）下沉到规则级，交由系统根据 rules 自动生成 SQL。
        """
        return {
            "rule_name": "默认发现规则",
            "conditions": {
                "where": {
                    "connector": "and",
                    "condition": {
                        "field": {
                            "table": rt_id,
                            "raw_name": "manual_synced",
                            "display_name": "manual_synced",
                            "field_type": "string",
                        },
                        "operator": Operator.EQ.value,
                        "filter": "false",
                    },
                },
                "having": None,
            },
            "risk_title": config.get("risk_title"),
            "risk_level": config.get("risk_level"),
            "risk_hazard": config.get("risk_hazard"),
            "risk_guidance": config.get("risk_guidance"),
            "processor": config.get("processor_groups") or [],
            "follower": config.get("notice_groups") or [],
        }

    @staticmethod
    def _get_default_scene():
        """按内置名称查找已启用的系统默认场景。"""
        return Scene.objects.filter(name=DEFAULT_SCENE_NAME, status=SceneStatus.ENABLED).order_by("scene_id").first()

    def _build_system_rule_audit_params(self, rt_id: str) -> dict:
        """
        使用 quick_run.py 的模板生成系统默认规则审计参数。
        仅保留 create_strategy 接口需要的字段。
        """
        config = get_manual_event_strategy_config(rt_id)
        required_fields = [
            "namespace",
            "strategy_name",
            "control_id",
            "control_version",
            "strategy_type",
            "configs",
            "tags",
            "notice_groups",
            "description",
            "processor_groups",
            "event_basic_field_configs",
            "event_data_field_configs",
            "event_evidence_field_configs",
            "risk_meta_field_config",
            "source",
        ]
        params = {field: config.get(field) for field in required_fields if field in config}
        params.setdefault("namespace", settings.DEFAULT_NAMESPACE)
        params["control_id"] = params.get("control_id") or None
        params.setdefault("control_version", None)
        params.setdefault("tags", [])
        params.setdefault("notice_groups", [])
        params.setdefault("processor_groups", [])
        default_scene = self._get_default_scene()
        if not default_scene:
            return {}
        params["binding_type"] = BindingType.SCENE_BINDING
        params["scene_id"] = default_scene.scene_id
        configs = params.get("configs")
        if not configs:
            return {}
        data_source = configs.setdefault("data_source", {})
        data_source["rt_id"] = rt_id
        data_source.setdefault("display_name", rt_id)
        params["rules"] = [self._build_manual_event_rule(rt_id, config)]
        return params

    @staticmethod
    def _ensure_default_admin_notice_binding() -> None:
        """为迁移后创建的内置管理员通知组补齐系统默认场景绑定（已有绑定保持不变）。"""
        if not NoticeGroup.objects.filter(pk=ADMIN_NOTICE_GROUP_ID).exists():
            return

        existing = ResourceBinding.objects.filter(
            resource_type=ResourceVisibilityType.NOTICE_GROUP,
            resource_id=str(ADMIN_NOTICE_GROUP_ID),
        ).first()
        if existing is not None and (
            existing.binding_type != BindingType.SCENE_BINDING
            or existing.binding_scenes.exists()
            or existing.binding_systems.exists()
        ):
            return

        scene = SystemInitHandler._get_default_scene()
        if scene is None:
            print(f"[InitSystemRuleAudit] 未找到已启用的默认场景 {DEFAULT_SCENE_NAME}，跳过内置管理员通知组补绑")
            return

        with transaction.atomic():
            binding, _ = ResourceBinding.objects.select_for_update().get_or_create(
                resource_type=ResourceVisibilityType.NOTICE_GROUP,
                resource_id=str(ADMIN_NOTICE_GROUP_ID),
                defaults={"binding_type": BindingType.SCENE_BINDING},
            )
            # 即使原场景已软删除，也保留原归属，由策略创建按原规则校验。
            if (
                binding.binding_type != BindingType.SCENE_BINDING
                or binding.binding_scenes.exists()
                or binding.binding_systems.exists()
            ):
                return
            ResourceBindingScene.objects.get_or_create(binding=binding, scene=scene)

    def init_system_rule_audit(self, *, strict: bool = True):
        """
        基于手工事件快照创建默认策略。旧入口仅记录创建或重试失败，严格部署则向上抛出。
        """

        self._ensure_default_admin_notice_binding()
        if self.pre_check(INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY):
            return
        print("[InitSystemRuleAudit] Start")
        snapshot = (
            Snapshot.objects.filter(
                system_id=get_builtin_asset_system_id(),
                resource_type_id=ResourceEnum.MANUAL_EVENT.id,
                bkbase_table_id__isnull=False,
                join_data_type=JoinDataType.ASSET.value,
                status__in=[SnapshotRunningStatus.RUNNING.value],
            )
            .order_by("-updated_at")
            .first()
        )
        if not snapshot or not snapshot.bkbase_table_id.strip():
            print("[InitSystemRuleAudit] Snapshot Not Ready, Skip")
            return

        params = self._build_system_rule_audit_params(snapshot.bkbase_table_id)
        if not params:
            print("[InitSystemRuleAudit] Params Build Failed")
            return

        namespace = params.get("namespace", settings.DEFAULT_NAMESPACE)
        strategy_name = params.get("strategy_name")
        if not strategy_name:
            print("[InitSystemRuleAudit] Strategy Name Missing")
            return
        strategy_id = GlobalMetaConfig.get(INIT_SYSTEM_RULE_AUDIT_STRATEGY_ID_KEY, default=None)
        created = False
        if strategy_id is None:
            if Strategy.objects.filter(strategy_name=strategy_name).exists():
                print(f"[InitSystemRuleAudit] 同名策略未登记初始化归属，拒绝认领 => {strategy_name}")
                return
            try:
                strategy_id = CreateStrategy().request_for_init(params)["strategy_id"]
            except Exception as error:
                if not strict:
                    print(f"[InitSystemRuleAudit] 默认策略创建失败，保留未完成状态：{type(error).__name__}")
                    return
                set_deploy_step("finalize / 默认 Flow")
                set_deploy_failure("默认策略登记或部署调度未确认完成；请核对本轮 [InitSystemRuleAudit] 日志。")
                raise
            created = True
        strategy = None
        if type(strategy_id) is int and strategy_id > 0:
            strategy = Strategy.objects.filter(
                strategy_id=strategy_id,
                namespace=namespace,
                strategy_type=StrategyType.RULE,
                source=StrategySource.SYSTEM,
            ).first()
        if strategy is None:
            print("[InitSystemRuleAudit] 已登记策略缺失或归属不匹配，保留记录，禁止另建")
            return
        data_source = (strategy.configs or {}).get("data_source") or {}
        if data_source.get("rt_id") != snapshot.bkbase_table_id:
            print(f"[InitSystemRuleAudit] Strategy {strategy.strategy_id} 输入 RT 已变化，保留现状，禁止自动部署")
            return
        if created and in_deploy_init():
            log_deploy_result(
                "InitSystemRuleAudit",
                namespace,
                "已确认默认策略本地登记，strategy_id=%s；Flow 状态另行确认。",
                strategy.strategy_id,
            )
        if not created and strategy.status in (
            StrategyStatusChoices.START_FAILED,
            StrategyStatusChoices.UPDATE_FAILED,
            StrategyStatusChoices.FAILED,
        ):
            try:
                RetryStrategy().retry_existing(strategy, allow_create=False)
            except BKBaseFlowOperationPending as error:
                print(f"[InitSystemRuleAudit] Pending => {error}")
                return
            except Exception as error:
                if strict:
                    raise
                print(f"[InitSystemRuleAudit] 策略 {strategy.strategy_id} 重试失败，保留未完成状态：{type(error).__name__}")
                return
            strategy.refresh_from_db()
        if strategy.status == StrategyStatusChoices.RUNNING:
            self.post_init(INIT_SYSTEM_RULE_AUDIT_FINISHED_KEY)
            print("[InitSystemRuleAudit] Finished")
        elif strategy.status == StrategyStatusChoices.STARTING:
            print(f"[InitSystemRuleAudit] Strategy {strategy.strategy_id} 仍在启动；若长期未就绪，请按策略 ID 核对队列任务和原 Flow，不自动补投")
        else:
            print(f"[InitSystemRuleAudit] Strategy {strategy.strategy_id} pending: {strategy.status}")
