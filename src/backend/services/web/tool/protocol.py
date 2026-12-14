"""判定工具执行协议，供框架分派前和领域执行时复用。"""
from enum import StrEnum

from services.web.common.constants import ScopeQueryField
from services.web.tool.constants import (
    ApiDebugStage,
    ToolExecutionMode,
    ToolTypeEnum,
    api_tool_requires_extended_execution,
    api_tool_response_mode,
)
from services.web.tool.models import Tool


class ExecutionProtocol(StrEnum):
    LEGACY_SYNC = "legacy_sync"
    EXTENDED_SYNC = "extended_sync"
    ASYNC = "async"
    TRIAL = "trial"

    @classmethod
    def resolve(cls, tool_type, config, *, extended=False, debug_stage=None):
        if tool_type != ToolTypeEnum.API:
            return cls.LEGACY_SYNC
        if debug_stage in (ApiDebugStage.SUBMIT, ApiDebugStage.POLL):
            return cls.TRIAL
        if api_tool_response_mode(config) == ToolExecutionMode.ASYNC:
            return cls.ASYNC
        if extended or debug_stage is not None or api_tool_requires_extended_execution(config):
            return cls.EXTENDED_SYNC
        return cls.LEGACY_SYNC

    @classmethod
    def for_debug(cls, data):
        params = data.get("params")
        params = params if isinstance(params, dict) else {}
        return cls.resolve(
            data.get("tool_type"),
            data.get("config"),
            extended="uid" in data or bool(data.get("scope_type")) or "debug_stage" in params,
            debug_stage=params.get("debug_stage"),
        )

    @classmethod
    def blocks_framework_async(cls, data, *, uid=None):
        # 框架在 Resource 校验前派发。显式范围或历史字段须先经过 Web 入口的校验。
        if any(field in data for field in ScopeQueryField.values):
            return True
        if uid is None:
            return cls.for_debug(data) != cls.LEGACY_SYNC
        if "record_history" in data:
            return True
        tool = Tool.last_version_tool(uid)
        return tool is not None and cls.resolve(tool.tool_type, tool.config) != cls.LEGACY_SYNC
