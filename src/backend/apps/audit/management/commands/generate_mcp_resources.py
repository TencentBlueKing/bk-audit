"""只维护已接入生成器的 MCP 路径和错误定义，保留其余网关 YAML 原文。"""

import textwrap
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand, CommandError
from django.urls import path, resolve
from django.utils.translation import override
from drf_spectacular.generators import SchemaGenerator

from core.mcp.schema_adapter import swagger_schema
from services.web.risk.mcp_views import MCPRiskAnalysisViewSet
from services.web.scene.mcp_views import MCPUserSceneViewSet

RESOURCES = Path(__file__).resolve().parents[4] / "support-files/apigw/resources.yaml"
TOOL_SETS = (
    ("meta", "meta", MCPUserSceneViewSet),
    ("risk", "risks", MCPRiskAnalysisViewSet),
)


def gateway_operation(operation, backend_path, error_ref):
    config = {
        "isPublic": True,
        "allowApplyPermission": True,
        "matchSubpath": False,
        "backend": {
            "type": "HTTP",
            "method": "post",
            "path": backend_path,
            "matchSubpath": False,
            "timeout": 0,
            "upstreams": {},
            "transformHeaders": {},
        },
        "authConfig": {"appVerifiedRequired": True, "userVerifiedRequired": True, "resourcePermissionRequired": True},
        "disabledStages": [],
        "descriptionEn": None,
    }
    responses = {}
    for code, response in operation["responses"].items():
        schema = response["content"]["application/json"]["schema"]
        responses[code] = {
            "description": "查询成功" if code == "200" else response["description"],
            "schema": swagger_schema(schema) if code == "200" else {"$ref": error_ref},
        }
    return {
        "operationId": operation["operationId"],
        "description": " ".join(operation["description"].split()),
        "tags": [],
        "parameters": [
            {
                "in": "body",
                "name": "body",
                "required": True,
                "schema": swagger_schema(operation["requestBody"]["content"]["application/json"]["schema"]),
            }
        ],
        "responses": responses,
        "x-bk-apigateway-resource": config,
    }


def generate_sections():
    routes = {}
    patterns = []
    for group, prefix, view in TOOL_SETS:
        for route in view.resource_routes:
            backend = f"/api/v1/mcp_user/{prefix}/{route.endpoint}/"
            match = resolve(backend)
            if match.func.cls is not view or match.func.actions.get("post") != route.endpoint:
                raise CommandError(f"用户态 MCP 路由不匹配 {backend}")
            patterns.append(path(backend.lstrip("/"), match.func))
            routes[backend] = (group, route.endpoint)
    # 对实际路由执行与 /api/schema/ 相同的生成流程，固定语言使产物可复现。
    with override("zh-hans"):
        operations = SchemaGenerator(patterns=patterns).get_schema(public=True)["paths"]
    paths, definitions = {}, {}
    for backend, (group, endpoint) in routes.items():
        operation = operations[backend]["post"]
        error_name = f"mcp_{group}_query_error"
        definitions[error_name] = swagger_schema(operation["responses"]["400"]["content"]["application/json"]["schema"])
        paths[f"/mcp/{group}/{endpoint}/"] = {
            "post": gateway_operation(operation, backend, f"#/definitions/{error_name}")
        }
    return {"definitions": definitions, "paths": paths}


def render_resources(content):
    for section, entries in generate_sections().items():
        begin = f"  # BEGIN generated MCP {section}\n"
        end = f"  # END generated MCP {section}\n"
        if begin in content:
            before, block = content.split(begin, 1)
            _, after = block.split(end, 1)
        else:
            anchor = f"\n{section}:\n"
            before, after = content.split(anchor, 1)
            before += anchor
        if entries.keys() & yaml.safe_load(before + after)[section].keys():
            raise CommandError(f"{section} 中存在同名手写条目，已停止生成")
        body = yaml.safe_dump(entries, allow_unicode=True, sort_keys=False, width=115)
        content = before + begin + textwrap.indent(body, "  ") + end + after
    return content


class Command(BaseCommand):
    help = "更新审计场景和风险 MCP 的网关定义。--check 仅检查是否已同步。"

    def add_arguments(self, parser):
        parser.add_argument("--check", action="store_true")

    def handle(self, *args, **options):
        original = RESOURCES.read_text(encoding="utf-8")
        rendered = render_resources(original)
        if rendered != original:
            if options["check"]:
                raise CommandError("MCP 网关契约未同步，请运行 manage.py generate_mcp_resources")
            RESOURCES.write_text(rendered, encoding="utf-8")
        self.stdout.write(self.style.SUCCESS("MCP 网关契约已同步"))
