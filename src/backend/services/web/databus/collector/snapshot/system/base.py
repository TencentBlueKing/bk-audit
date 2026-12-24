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
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Union

from bk_resource import api
from bk_resource.exceptions import APIRequestError
from django.conf import settings

from apps.itsm.constants import ITSM_V4_MIGRATION_MAP_KEY
from apps.meta.constants import GLOBAL_CONFIG_LEVEL_INSTANCE, ConfigLevelChoices
from apps.meta.models import GlobalMetaConfig
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.databus.collector.snapshot.system.clean import PullCleanHandler
from services.web.databus.collector.snapshot.system.provision import (
    ensure_system_snapshot,
)
from services.web.databus.collector.snapshot.system.pull import HttpPullHandler
from services.web.databus.collector.snapshot.system.storage import PullStorageHandler
from services.web.databus.collector.snapshot.system.v4 import (
    SYSTEM_SNAPSHOT_KEYS,
    save_v3_config,
)
from services.web.entry.constants import INIT_ITSM_V4_MIGRATE_FINISHED_KEY


def _save_itsm_v4_migration_map(config_key: str, config_value: Union[Dict[str, str], List]) -> None:
    """
    持久化迁移映射：每解析出一个流程就落盘，保证进程中断后仍可恢复到同一个远端流程。
    """

    GlobalMetaConfig.set(
        config_key=config_key,  # ITSM_V4_MIGRATION_MAP_KEY,
        config_value=config_value,
        config_level=ConfigLevelChoices.GLOBAL.value,
        instance_key=GLOBAL_CONFIG_LEVEL_INSTANCE,
    )


def _load_itsm_v4_migration_map() -> Dict[str, str]:
    """
    读取持久化的「V3 服务标识 -> V4 workflow_key」迁移映射。

    该映射是重试幂等的唯一依据：本地已记录的服务直接复用原流程，
    不重新解析名称，因此不受远端返回内容变化的影响。
    """

    migration_map = GlobalMetaConfig.get(ITSM_V4_MIGRATION_MAP_KEY, default={}) or {}
    return migration_map if isinstance(migration_map, dict) else {}


def get_processors(approver: Union[str, list]) -> Union[str, list]:
    """审批人兼容列表和字符串"""
    if isinstance(approver, str):
        return approver.split(",")
    else:
        return approver


def _form_approver(workflow: dict) -> dict | None:
    """带 approver 表单字段的流程，审批人取自单据。"""
    props = workflow.get("version", {}).get("form_canvas_data", {}).get("jsonschema", {}).get("properties", {})
    approver = props.get("approver", {})
    if approver.get("type") != "array":
        return None
    titles = approver.get("translations", {})
    return {
        "id": "DATA_TABLE[approver]",
        "key": "DATA_TABLE",
        "feel": "",
        "name": "审批人",
        "path": "approver",
        "type": "List[User]",
        "default": None,
        "variables": None,
        "jsonschema": None,
        "translations": {
            "title": titles.get("title", "审批人"),
            "title_en": titles.get("title_en", "审批人"),
            "title_zh_hans": titles.get("title_zh_hans", "审批人"),
        },
    }


def patch_migrate_data(file_path: Path, dest_path: Path) -> dict:
    """改写迁移 JSON，不改原文件。"""
    data = json.loads(file_path.read_text(encoding="utf-8"))
    processors_list = get_processors(settings.ITSM_V4_APPROVER)

    # 场景审批人引用单据表单 approver，其余节点用环境变量
    for workflow in data.get("workflows", []):
        field_approver = _form_approver(workflow)
        for activity in workflow.get("version", {}).get("activities", {}).values():
            meta = activity.get("meta", {})
            if "processors" in meta:
                meta["processors"] = [field_approver] if field_approver else processors_list

    dest_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data


def get_file_path(base_dir: str, base_path: str) -> Path:
    """获取迁移包路径：可指定JSON 文件绝对路径，或仅含一份 JSON 的绝对目录，或 BASE_DIR 下仅含一份 JSON 的子目录"""
    configured = Path(base_path)
    # 绝对路径（含挂载目录）用配置原值，其余统一按 BASE_DIR 内的相对路径解析
    search_path = configured if configured.is_absolute() else Path(base_dir) / base_path.lstrip("/\\")
    if search_path.is_file():
        return search_path
    json_names = sorted(p.name for p in search_path.glob("*.json"))
    if len(json_names) != 1:
        raise ValueError(f"迁移目录下 JSON 文件数量不为 1: {search_path} => {json_names}")
    return search_path / json_names[0]


def migration_already_applied(data: dict) -> bool:
    """导入异常时核对目标系统下已启用的流程。"""
    expected = {item.get("workflow", {}).get("name") for item in data.get("workflows", [])} - {None, ""}
    system_id = data.get("system", {}).get("code")
    if not expected or not system_id:
        return False
    try:
        result = api.bk_itsm_v4.system_workflow_list(system_id=system_id, page=1, page_size=200, is_enable=True)
    except APIRequestError as err:
        print(f"核对流程失败: {err}")
        return False
    # 只认目标系统下已启用的流程
    remote = {
        item.get("name")
        for item in result.get("results", [])
        if item.get("is_enable") is True and item.get("system_id") in (None, system_id)
    }
    return expected <= remote


def init_itsm_v4() -> bool:
    """导入 itsm_v4 的迁移文件"""
    try:
        file_path = get_file_path(settings.BASE_DIR, settings.ITSM_V4_MIGRATE_FILE_PATH)
    except ValueError as err:
        print(f"找不到唯一的导入文件: {err}")
        return False
    if not file_path.is_file():
        print(f"找不到导入文件: {file_path}")
        return False
    with tempfile.TemporaryDirectory() as tmp_dir:
        patched_path = Path(tmp_dir) / file_path.name
        data = patch_migrate_data(file_path, patched_path)
        with patched_path.open("rb") as file_obj:
            try:
                result = api.bk_itsm_v4.system_migrate(file=file_obj)
                # 成功时 message 为 ok
                if isinstance(result, dict) and result.get("message") == "ok":
                    return True
                else:
                    return False
            except APIRequestError as err:
                print(f"导入失败: {err}")
                print(getattr(err, "data", None))
                if migration_already_applied(data):
                    GlobalMetaConfig.set(INIT_ITSM_V4_MIGRATE_FINISHED_KEY, True)
                    print("[InitItsmV4] 远端流程已存在，复用并写完成标记")
                    return True
                return False


def create_iam_data_link(
    resource_type, migration_binding=None, *, init_redis_fallback: Callable[[dict], dict] | None = None
):
    """Initialize the legacy chain or verify the explicitly mapped V4 chain."""
    if resource_type not in SYSTEM_SNAPSHOT_KEYS:
        raise Exception(f"ResourceType Does Not Support => {resource_type}")
    if get_bkbase_version() == BKBaseVersion.V4:
        if init_redis_fallback is not None:
            return ensure_system_snapshot(resource_type, migration_binding, init_redis_fallback=init_redis_fallback)
        return ensure_system_snapshot(resource_type, migration_binding)
    config_key, rt_key = SYSTEM_SNAPSHOT_KEYS[resource_type]
    print(f"[CreateIAMDataLink] ConfigKey => {config_key}; RTKey => {rt_key}")
    config_name, bkbase_data_id = HttpPullHandler(resource_type).create_data_id()
    print(f"[CreateIAMDataLink] ConfigName => {config_name}; DataID => {bkbase_data_id}")
    clean_resp = PullCleanHandler(bkbase_data_id, config_name, resource_type).create_clean()
    storage_resp = PullStorageHandler(bkbase_data_id, config_name, resource_type).create_storage()
    save_v3_config(
        config_key,
        {
            "config_name": config_name,
            "bkbase_data_id": bkbase_data_id,
            "clean_resp": clean_resp,
            "storage_resp": storage_resp,
        },
    )
    GlobalMetaConfig.set(rt_key, f"{settings.DEFAULT_BK_BIZ_ID}_{config_name}")
