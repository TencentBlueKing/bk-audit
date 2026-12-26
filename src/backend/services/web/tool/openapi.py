# -*- coding: utf-8 -*-

from drf_spectacular.contrib.pydantic import PydanticExtension
from drf_spectacular.plumbing import ResolvedComponent
from drf_spectacular.settings import spectacular_settings
from drf_spectacular.types import OpenApiTypes

from core.utils.spectacular import BKResourceAutoSchema, error_envelope_schema


class ApiToolConfigurationOpenApiExtension(PydanticExtension):
    """将本次 API 工具配置的可空字段转换为 OpenAPI 3.0 形状。"""

    target_class = "services.web.tool.constants.ApiToolRequestConfig"
    match_subclasses = True
    priority = 1

    _CONFIG_COMPONENTS = (
        "ApiDynamicSelectInputVariable",
        "ApiOutputConfiguration",
        "ApiPollResponse",
        "ApiPollingParameter",
        "ApiResultSchema",
        "ApiTrialOutputConfig",
        "ApiTrialPollingConfig",
    )

    def map_serializer(self, auto_schema, direction):
        schema = super().map_serializer(auto_schema, direction)
        if not spectacular_settings.OAS_VERSION.startswith("3.0"):
            return schema

        self._allow_null_fields(schema)
        for name in self._CONFIG_COMPONENTS:
            try:
                component = auto_schema.registry[name, ResolvedComponent.SCHEMA]
            except KeyError:
                # 完整配置与试调草稿会注册不同的子模型。
                continue
            self._allow_null_fields(component.schema)
        return schema

    @staticmethod
    def _allow_null_fields(schema):
        for field in schema.get("properties", {}).values():
            alternatives = field.get("anyOf", [])
            concrete = [alternative for alternative in alternatives if alternative.get("type") != "null"]
            if len(concrete) == len(alternatives):
                continue
            if len(concrete) == 1 and "type" in concrete[0] and "enum" not in concrete[0]:
                field.pop("anyOf")
                field.update(concrete[0], nullable=True)
            else:
                # nullable 需要同层的 type。独立的空值分支保留引用和其他类型的限制。
                field["anyOf"] = [*concrete, {"type": "string", "nullable": True, "enum": [None]}]


_SINGLE_PERSON_GUIDE = "单选人员选择器 single_person_select 非空时只传一个 RTX 字符串，不接受非空数组或逗号分隔的多人值。"


_FORM_INPUT_GUIDE = "表单可直接提交组件原值。缺省、null、空白字符串表示未填，人员、下拉和时间范围还可传空数组。时间范围两端均空表示未填，单端为空报错。必填项在执行时校验，选填空值不回填、不发送。"


class ToolExecutionAutoSchema(BKResourceAutoSchema):
    """描述工具执行的 HTTP 错误及文件响应。"""

    _OPERATION_GUIDES = {
        "WebExecuteTool": (
            "执行工具（同步或异步）",
            "广场扩展执行在请求体顶层传 scope_type，具体场景或系统还须传 scope_id。仅在页面 URL 携带范围无效。"
            "同步保留原结果。异步返回审计侧 execution_id、业务状态和即时失败说明 message。"
            "HTTP 200 不表示任务完成。用原 ID 查询执行详情，不因提交结果未知而自动重发。"
            f"成功后按 attachments 逐个预览或下载文件。{_FORM_INPUT_GUIDE}{_SINGLE_PERSON_GUIDE}",
        ),
        "ToolExecuteDebug": (
            "调试 API 工具",
            "管理页显式传 params.debug_stage，编辑时传 uid。场景管理传顶层 scene_id，平台管理省略，不使用浏览范围。"
            "提交试调、轮询试调各发一次请求且不记历史。轮询试调用 poll_params 数组按 position 和 name 各填写一次。"
            "IEOP 认证的 GET 提交和轮询地址不能自带 app_code、app_secret 或 operator 查询参数。"
            "完整调试复用执行协议并记录结果。同步完整调试返回 execution_id 时，通过执行详情的 status 和 message 判断最终结果。"
            f"{_FORM_INPUT_GUIDE}{_SINGLE_PERSON_GUIDE}",
        ),
        "ListToolExecutions": (
            "查询执行历史",
            "仅返回当前登录人的可访问记录。按 source、工具和范围筛选。默认按提交时间倒序。用 sort=-duration_ms,-submitted_at 按耗时倒序，再按提交时间倒序。",
        ),
        "GetToolExecution": (
            "查看或恢复一次执行",
            "切页或刷新后读同一个 execution_id。提交中或处理中继续读取；成功展示结果和附件；"
            "失败、超时或提交结果未知不自动重发。"
            "异步成功默认保留完整 JSON，显式配置 result_path 时仅提取展示结果。upstream_response 保留预算内的提交及最近轮询原文。",
        ),
        "DownloadToolExecutionAttachment": (
            "下载或预览执行附件",
            "按执行归属和当前权限校验。成功返回文件字节，缺省为下载，错误仍为 JSON。export_formats 包含 pdf 时可传 export_format=pdf 下载 PDF。",
        ),
        "ListToolDataSources": ("列出可用共享数据源", "场景管理传 scene_id，平台管理省略。返回有权使用的数据源及依赖声明。"),
        "QueryToolDataSource": (
            "按表单依赖查询候选",
            "params 仅传 parameter_schema 声明的参数名，无依赖传空对象。依赖类型由 source 声明，value_type 仅作兼容。按依赖的 required 校验，选填空值不绑定 SQL。"
            "正式查询仅支持可见的动态选择器。先校验父选项，隐藏依赖遵循执行时的默认值权限。若上级候选另需可见字段，按工具 raw_name 通过 parent_values 补充，不能覆盖 params 或隐藏字段。"
            "传当前表单的依赖值，返回 items 候选列表。后续查询依赖与执行均回传 value 的原始 JSON 标量。"
            "新建和编辑使用 data_source_uid，场景管理另传 scene_id。正式使用已保存工具时传 uid、raw_name 和当前 scope_type，具体范围还需 scope_id。"
            f"{_SINGLE_PERSON_GUIDE}",
        ),
    }

    def get_response_serializers(self):
        route = self._get_matched_route()
        if route and route.pk_field == "attachment_id":
            return {
                (200, "application/octet-stream"): OpenApiTypes.BINARY,
                (200, "application/pdf"): OpenApiTypes.BINARY,
            }
        return super().get_response_serializers()

    def get_operation(self, *args, **kwargs):
        operation = super().get_operation(*args, **kwargs)
        if self.view.action not in self.view.execution_contract_actions:
            return operation
        route = self._get_matched_route()
        guide = self._OPERATION_GUIDES.get(route.resource_class.__name__) if route else None
        if guide:
            operation["summary"], operation["description"] = guide
        if route and route.resource_class.__name__ in ("WebExecuteTool", "ToolExecuteDebug"):
            operation["description"] += (
                "三方 JSON 默认原样返回，接入方须避免回显凭据。同步和单步调试的三方失败仍返回 HTTP 200、result=true、code=0，"
                "外层 message 优先取 error.message，其次取 message。异步任务失败见执行记录 message。"
            )
        errors = {
            "400": "请求参数无效",
            "403": "需要登录或当前用户没有访问权限",
            "404": "工具、执行记录、文件或数据源不存在或不可见",
            "501": "当前调用入口不支持所请求的扩展执行能力",
        }
        if route and route.pk_field == "attachment_id":
            errors["500"] = "读取或校验已授权的附件失败"
            response = operation["responses"]["200"]
            response["description"] = "鉴权后的文件字节流，Content-Type 根据实际文件设置"
            response["headers"] = {
                "Content-Disposition": {
                    "description": "inline 或 attachment，含安全编码的文件名",
                    "schema": {"type": "string"},
                },
                "Content-Type": {"description": "实际文件媒体类型", "schema": {"type": "string"}},
            }
            for parameter in operation.get("parameters", []):
                if parameter["name"] == "disposition":
                    parameter["schema"]["default"] = "attachment"
        operation["responses"].update(
            {
                code: {
                    "description": description,
                    "content": {"application/json": {"schema": error_envelope_schema()}},
                }
                for code, description in errors.items()
            }
        )
        return operation
