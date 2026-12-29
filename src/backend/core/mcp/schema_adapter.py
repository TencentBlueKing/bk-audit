"""MCP 的 Pydantic 模型适配。保留可组合字段，仅对封闭枚举补充业务说明。"""

from copy import deepcopy


def inline_schema(schema, definitions=None):
    """展开本地引用，并转换 OpenAPI 3.0 的可空字段、常量和数值边界。"""
    definitions = definitions or schema.get("$defs", {})
    result = {}
    if "$ref" in schema:
        result.update(inline_schema(definitions[schema["$ref"].rsplit("/", 1)[-1]], definitions))
    for key, value in schema.items():
        if key in ("$defs", "$ref"):
            continue
        if key == "properties":
            result[key] = {name: inline_schema(field, definitions) for name, field in value.items()}
        elif key == "const":
            result["enum"] = [value]
        elif key in ("exclusiveMinimum", "exclusiveMaximum") and type(value) in (int, float):
            result["minimum" if key == "exclusiveMinimum" else "maximum"] = value
            result[key] = True
        elif key in ("anyOf", "oneOf"):
            branches = [inline_schema(item, definitions) for item in value if item.get("type") != "null"]
            if len(branches) != len(value):
                result["nullable"] = True
                # OpenAPI 3.0 仅在声明 type 的同层识别 nullable。联合类型只放开一个分支，避免 oneOf 重复匹配。
                for branch in branches:
                    if "type" in branch:
                        branch["nullable"] = True
                        # nullable 只放宽类型，枚举约束仍需显式允许 null。
                        if "enum" in branch and None not in branch["enum"]:
                            branch["enum"].append(None)
                        break
            if len(branches) == 1:
                result.update(branches[0])
            else:
                result[key] = branches
        elif isinstance(value, dict):
            result[key] = inline_schema(value, definitions)
        elif isinstance(value, list):
            result[key] = [inline_schema(item, definitions) if isinstance(item, dict) else item for item in value]
        else:
            result[key] = value
    return result


def describe_enums(schema, descriptions):
    """枚举保持机器可读，同时让工具调用者能直接看到每个值的中文口径。"""
    for name, field in schema.get("properties", {}).items():
        options = field.get("items", field).get("enum", [])
        mapping = descriptions.get(name, {})
        labels = [f"{code}({mapping[code]})" for code in options if code in mapping]
        if labels:
            field["description"] = " ".join([field.get("description", ""), "、".join(labels)]).strip()
        describe_enums(field, descriptions)
    if "items" in schema:
        describe_enums(schema["items"], descriptions)


def swagger_schema(schema):
    """转换已内联的 OpenAPI Schema。Swagger 2.0 不支持联合类型，校验仍由服务端执行。"""
    result = {}
    for key, value in schema.items():
        if key in ("title", "examples", "writeOnly", "deprecated") or (key == "default" and value is None):
            continue
        if key == "properties":
            result[key] = {name: swagger_schema(field) for name, field in value.items()}
        elif key == "nullable":
            result["x-nullable"] = value
        elif key == "enum" and schema.get("nullable"):
            # 网关沿用 x-nullable 表达可空性，枚举只列业务值。
            result[key] = [item for item in value if item is not None]
        elif key not in ("anyOf", "oneOf"):
            result[key] = swagger_schema(value) if isinstance(value, dict) else deepcopy(value)
    union = schema.get("anyOf") or schema.get("oneOf")
    if union:
        types = "、".join(dict.fromkeys(field.get("type", "JSON") for field in union))
        result["description"] = f'{result.get("description", "")} 允许 {types}，由服务端严格校验。'.strip()
    return result
