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
either express or implied. See the License for the specific language
governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""
from typing import Any, Dict, Optional

from blueapps.utils.logger import logger
from django.conf import settings
from django.db import transaction

from apps.meta.constants import ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from apps.meta.utils.fields import START_TIME
from core.constants import DEFAULT_JSON_EXPAND_SEPARATOR
from services.web.bkbase import clean as bkbase_clean
from services.web.databus.constants import CustomTypeEnum, SourcePlatformChoices

WATERMARK_RECEIVE_TIME = "receive_time"
WATERMARK_PROCESS_TIME = "process_time"
WATERMARK_EVENT_TIME = "event_time"
WATERMARK_TYPES = (WATERMARK_RECEIVE_TIME, WATERMARK_PROCESS_TIME, WATERMARK_EVENT_TIME)
TRACE_CUSTOM_TYPE = CustomTypeEnum.OTLP_TRACE.value

# 模式契约整表存成一个 JSON 配置值。
LOG_FLOW_MODE_CONTRACT_KEY = "log_flow_mode_contract"


def load_mode_contracts() -> Dict[str, Dict[str, Any]]:
    """整轮只读一次契约表。"""
    contracts = GlobalMetaConfig.get(
        config_key=LOG_FLOW_MODE_CONTRACT_KEY,
        config_level=ConfigLevelChoices.NAMESPACE.value,
        instance_key=settings.DEFAULT_NAMESPACE,
        default={},
    )
    return contracts if isinstance(contracts, dict) else {}


def load_mode_contract(collector, contracts: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """按采集项 ID 查契约，没登记就返回空字典。"""
    table = load_mode_contracts() if contracts is None else contracts
    contract = table.get(str(collector.collector_config_id)) or {}
    return contract if isinstance(contract, dict) else {}


def confirm_watermark_types(detected: Dict[str, str]):
    """只补还没指定模式的项，人工配置和其他字段都保留。"""
    if not detected:
        return
    with transaction.atomic():
        config, _ = GlobalMetaConfig.objects.select_for_update().get_or_create(
            config_key=LOG_FLOW_MODE_CONTRACT_KEY,
            config_level=ConfigLevelChoices.NAMESPACE.value,
            instance_key=settings.DEFAULT_NAMESPACE,
            defaults={"config_value": {}},
        )
        contracts = dict(config.config_value) if isinstance(config.config_value, dict) else {}
        changed = False
        for collector_id, mode in detected.items():
            contract = dict(contracts.get(collector_id) or {})
            if contract.get("watermark_type") in WATERMARK_TYPES:
                continue
            contract["watermark_type"] = mode
            contracts[collector_id] = contract
            changed = True
        if changed:
            config.config_value = contracts
            config.save()


def clean_status_of(collector) -> str:
    """取当前接入状态，出错记 failed。"""
    try:
        status, msg = bkbase_clean.clean_state(collector)
    except Exception:  # NOCC:broad-except(状态异常也要上报)
        status, msg = bkbase_clean.CLEAN_STATUS_FAILED, "clean_state projection failed"
        logger.exception("[LogFlowCleanStatusFailed] CollectorConfigID => %s", collector.collector_config_id)
    if msg:
        logger.warning(
            "[LogFlowCleanStatus] CollectorConfigID => %s; Status => %s; Reason => %s",
            collector.collector_config_id,
            status,
            str(msg)[:200],
        )
    return status


def watermark_type_of(collector, mode_contract: Dict[str, Any]) -> Optional[str]:
    """只按契约定模式；BKLog 固定 receive_time，直连没登记就返回 None。"""
    if collector.source_platform == SourcePlatformChoices.BKLOG.value:
        return WATERMARK_RECEIVE_TIME
    mode = (mode_contract or {}).get("watermark_type")
    return mode if mode in WATERMARK_TYPES else None


def start_time_source_path(collector, contract: Dict[str, Any], binding: Dict[str, Any]) -> str:
    """照清洗规则读标准字段的原文路径；没映射就用同名字段。"""
    explicit = contract.get("start_time_source_path")
    if explicit:
        return explicit
    for field in getattr(collector, "fields", None) or []:
        if not isinstance(field, dict) or field.get("field_name") != START_TIME.field_name:
            continue
        path = (field.get("option") or {}).get("path")
        if isinstance(path, (list, tuple)):
            return DEFAULT_JSON_EXPAND_SEPARATOR.join(str(key) for key in path)
        return path if isinstance(path, str) and path else START_TIME.field_name
    return binding.get("start_time_source_path") or START_TIME.field_name


def classify_collector(collector, mode_contract: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """一个采集项一轮读一次配置。"""
    binding = collector.bkbase_v4_resources or {}
    if not isinstance(binding, dict):
        binding = {}
    contract = mode_contract or {}
    created_at = getattr(collector, "created_at", None)
    return {
        "source_platform": collector.source_platform or "",
        "custom_type": collector.custom_type or "",
        "clean_status": clean_status_of(collector),
        "watermark_type": watermark_type_of(collector, contract),
        "created_at": int(created_at.timestamp()) if created_at else None,
        # event_time 的原文路径和这个采集项写入的结果表。
        "start_time_source_path": start_time_source_path(collector, contract, binding),
        "storage_result_table_id": contract.get("storage_result_table_id"),
    }
