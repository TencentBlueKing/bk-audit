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

import copy
import json
import re
from typing import Dict, List, Optional, Tuple

import nh3
from blueapps.utils.logger import logger
from django.utils import timezone
from jinja2 import TemplateSyntaxError

from apps.notice.builtin_templates import BUILTIN_TEMPLATES
from apps.notice.constants import ConvergeStatus, MsgType, TemplateChannel, TemplateType
from apps.notice.event_aggregation import (
    apply_event_aggregations,
    build_event_aggregate_token,
    collect_event_aggregate_tokens,
    parse_event_aggregate_token,
    validate_event_aggregate_types,
)
from apps.notice.models import NoticePlatformTemplate
from apps.notice.template_variables import (
    DEFAULT_SAMPLE_CONTEXT,
    EVENT_FIELD_IDENTIFIER_PATTERN,
    EVENT_FIELD_IDENTIFIER_RE,
    build_event_variable_token,
    get_allowed_variables,
)
from core.render import Jinja2Renderer, VariableUndefined

_VARIABLE_EXPR_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}", re.S)
_IDENTIFIER_RE = rf"(?:{EVENT_FIELD_IDENTIFIER_PATTERN})"
_VARIABLE_TOKEN_RE = re.compile(
    r"^(?:" + _IDENTIFIER_RE + r"(?:\." + _IDENTIFIER_RE + r")+|event_data\[\s*['\"][^'\"]+['\"]\s*\])$"
)
_EVENT_DATA_BRACKET_TOKEN_RE = re.compile(r"^event_data\[\s*['\"]([^'\"]+)['\"]\s*\]$")
_PLACEHOLDER_RE = re.compile(r"__NOTICE_VAR_(\d+)__")

_HTML_TAGS = {"h1", "h2", "h3", "p", "ul", "ol", "li", "a", "strong", "em", "u", "hr", "br"}
_HTML_ATTRIBUTES = {"a": {"href", "title", "target", "rel"}}
_HTML_OPTIONS = {"tags": _HTML_TAGS, "attributes": _HTML_ATTRIBUTES, "strip_comments": True, "link_rel": None}


class TemplateNamespace:
    """模板安全命名空间：属性/下标取值优先字段，避免 items/keys 等 dict 方法冲突。"""

    def __init__(self, data: Optional[dict] = None):
        object.__setattr__(self, "_data", data or {})

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        return object.__getattribute__(self, "_data").get(name, "")

    def __getitem__(self, key):
        return object.__getattribute__(self, "_data").get(key, "")

    def __iter__(self):
        return iter(object.__getattribute__(self, "_data"))

    def __len__(self):
        return len(object.__getattribute__(self, "_data"))

    def __bool__(self):
        return True

    def __str__(self):
        return json.dumps(object.__getattribute__(self, "_data"), ensure_ascii=False, default=str)


def _wrap_template_value(value):
    if isinstance(value, TemplateNamespace):
        return value
    if isinstance(value, dict):
        return TemplateNamespace({key: _wrap_template_value(item) for key, item in value.items()})
    if isinstance(value, list):
        return [_wrap_template_value(item) for item in value]
    return value


def _normalize_variable_token(token: str) -> str:
    """把 event_data['字段'] / event.字段 统一为事件字段标准变量写法。"""
    match = _EVENT_DATA_BRACKET_TOKEN_RE.match(token)
    if match:
        return build_event_variable_token(match.group(1))
    if token.startswith("event_data."):
        return build_event_variable_token(token[len("event_data.") :])
    if token.startswith("event."):
        field_name = token[len("event.") :]
        if EVENT_FIELD_IDENTIFIER_RE.match(field_name):
            return token
    return token


class TemplateRenderError(Exception):
    pass


class TemplateValidationError(Exception):
    def __init__(self, errors: List[str]):
        self.errors = errors
        super().__init__("; ".join(errors))


def _normalize_channel(channel: str) -> str:
    if channel == MsgType.WECOM_GROUP.value:
        return TemplateChannel.RTX.value
    return channel


def extract_template_variables(text: str) -> Tuple[List[str], List[str]]:
    """提取模板变量 token，并返回非法表达式错误。"""
    tokens: List[str] = []
    errors: List[str] = []
    for match in _VARIABLE_EXPR_RE.finditer(text or ""):
        expression = match.group(1).strip()
        token = expression.split("|", 1)[0].strip()
        parsed_aggregate = parse_event_aggregate_token(token)
        if parsed_aggregate:
            token = build_event_aggregate_token(parsed_aggregate[0], parsed_aggregate[1], source=parsed_aggregate[2])
        elif not _VARIABLE_TOKEN_RE.match(token):
            errors.append(f"非法模板变量表达式: {expression}")
            continue
        if token not in tokens:
            tokens.append(token)
    return tokens, errors


def _protect_variables(text: str) -> Tuple[str, Dict[str, str]]:
    placeholders: Dict[str, str] = {}

    def _replace(match):
        key = f"__NOTICE_VAR_{len(placeholders)}__"
        placeholders[key] = match.group(0)
        return key

    return _VARIABLE_EXPR_RE.sub(_replace, text or ""), placeholders


def _restore_variables(text: str, placeholders: Dict[str, str]) -> str:
    def _replace(match):
        return placeholders.get(match.group(0), match.group(0))

    return _PLACEHOLDER_RE.sub(_replace, text)


def sanitize_mail_body(body: str) -> str:
    protected, placeholders = _protect_variables(body or "")
    cleaned = nh3.clean(protected, **_HTML_OPTIONS)
    return _restore_variables(cleaned, placeholders)


def validate_template(
    template_type: str,
    channel: str,
    title: Optional[str],
    body: Optional[str],
    extra_allowed_variables: Optional[set] = None,
    strategy=None,
) -> dict:
    title = title or ""
    body = body or ""
    errors: List[str] = []
    if template_type not in TemplateType.values:
        errors.append("不支持的模板类型")
    if channel not in TemplateChannel.values:
        errors.append("不支持的模板渠道")
    if errors:
        return {"title": title, "body": body, "missing_variables": [], "errors": errors}

    allowed = get_allowed_variables(template_type, extra_variables=extra_allowed_variables)
    for field_name, value in (("title", title), ("body", body)):
        tokens, token_errors = extract_template_variables(value)
        errors.extend(token_errors)
        for token in tokens:
            parsed_aggregate = parse_event_aggregate_token(token)
            if parsed_aggregate:
                if parsed_aggregate[2] == "event_data":
                    field_token = build_event_variable_token(parsed_aggregate[1])
                else:
                    field_token = f"event.{parsed_aggregate[1]}"
                if template_type == TemplateType.CONVERGENCE.value or field_token not in allowed:
                    errors.append(f"{field_name} 中的变量 {token} 不适用于 {template_type}")
                continue
            if _normalize_variable_token(token) not in allowed:
                errors.append(f"{field_name} 中的变量 {token} 不适用于 {template_type}")

    errors.extend(validate_event_aggregate_types(collect_event_aggregate_tokens(title, body), strategy=strategy))

    if channel == TemplateChannel.MAIL.value and not title.strip():
        errors.append("邮件主题不能为空")

    renderer = Jinja2Renderer(undefined=VariableUndefined, autoescape=channel == TemplateChannel.MAIL.value)
    for field_name, value in (("title", title), ("body", body)):
        if not value:
            continue
        try:
            renderer.env.parse(value)
        except TemplateSyntaxError as error:
            errors.append(f"{field_name} 模板语法错误: {error.message}")

    cleaned_body = sanitize_mail_body(body) if channel == TemplateChannel.MAIL.value else body
    if channel == TemplateChannel.MAIL.value and not cleaned_body:
        errors.append("邮件正文不能为空")

    return {"title": title, "body": cleaned_body, "missing_variables": [], "errors": errors}


def render_template(
    template_type: str,
    channel: str,
    title: Optional[str],
    body: Optional[str],
    context: dict,
    risk_id: Optional[str] = None,
) -> dict:
    mapped_channel = _normalize_channel(channel)
    title_renderer = Jinja2Renderer(undefined=VariableUndefined, autoescape=False)
    body_renderer = Jinja2Renderer(
        undefined=VariableUndefined,
        autoescape=mapped_channel == TemplateChannel.MAIL.value,
    )
    try:
        title, body, render_context = apply_event_aggregations(title, body, context, risk_id=risk_id)
    except Exception as error:  # NOCC:broad-except(事件聚合查询失败需阻断渲染，不能回退样例)
        raise TemplateRenderError(str(error)) from error
    for namespace_key in ("event", "event_data"):
        if namespace_key in render_context:
            render_context[namespace_key] = _wrap_template_value(render_context[namespace_key])
    try:
        rendered_title = title_renderer.env.from_string(title or "").render(render_context) if title else ""
        rendered_body = body_renderer.env.from_string(body or "").render(render_context)
    except Exception as error:  # NOCC:broad-except(模板渲染失败需统一转 TemplateRenderError)
        raise TemplateRenderError(str(error)) from error

    if mapped_channel == TemplateChannel.MAIL.value:
        rendered_body = nh3.clean(rendered_body, **_HTML_OPTIONS)
    return {"title": rendered_title, "body": rendered_body}


def get_builtin_template(template_type: str, channel: str) -> Optional[dict]:
    return copy.deepcopy(BUILTIN_TEMPLATES.get(template_type, {}).get(_normalize_channel(channel)))


def _get_override(template_type: str, channel: str) -> Optional[NoticePlatformTemplate]:
    return NoticePlatformTemplate.objects.filter(
        template_type=template_type,
        channel=_normalize_channel(channel),
    ).first()


def _effective_template(template_type: str, channel: str) -> Tuple[dict, str, Optional[NoticePlatformTemplate]]:
    mapped_channel = _normalize_channel(channel)
    override = _get_override(template_type, mapped_channel)
    if override:
        return (
            {"title": override.title or "", "body": override.body or ""},
            "platform",
            override,
        )
    builtin = get_builtin_template(template_type, mapped_channel) or {"title": "", "body": ""}
    return builtin, "builtin", None


def get_template(template_type: str, channel: str) -> dict:
    mapped_channel = _normalize_channel(channel)
    if template_type not in TemplateType.values or mapped_channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])
    template, source, override = _effective_template(template_type, mapped_channel)
    return {
        "template_type": template_type,
        "channel": mapped_channel,
        "title": template.get("title", ""),
        "body": template.get("body", ""),
        "source": source,
        "updated_by": override.updated_by if override else "",
        "updated_at": _format_template_datetime(override.updated_at) if override else None,
    }


def list_platform_templates(template_type: Optional[str] = None, channel: Optional[str] = None) -> List[dict]:
    types = [template_type] if template_type else list(TemplateType.values)
    channels = [channel] if channel else list(TemplateChannel.values)
    if any(item not in TemplateType.values for item in types) or any(
        item not in TemplateChannel.values for item in channels
    ):
        raise TemplateValidationError(["不支持的模板类型或渠道"])

    overrides = {
        (item.template_type, item.channel): item
        for item in NoticePlatformTemplate.objects.filter(template_type__in=types, channel__in=channels)
    }
    result = []
    for item_type in types:
        for item_channel in channels:
            override = overrides.get((item_type, item_channel))
            if override:
                result.append(
                    {
                        "template_type": item_type,
                        "channel": item_channel,
                        "title": override.title or "",
                        "body": override.body or "",
                        "source": "platform",
                        "updated_by": override.updated_by,
                        "updated_at": _format_template_datetime(override.updated_at),
                    }
                )
                continue
            builtin = get_builtin_template(item_type, item_channel) or {"title": "", "body": ""}
            result.append(
                {
                    "template_type": item_type,
                    "channel": item_channel,
                    "title": builtin.get("title", ""),
                    "body": builtin.get("body", ""),
                    "source": "builtin",
                    "updated_by": "",
                    "updated_at": None,
                }
            )
    return result


def save_platform_template(
    template_type: str,
    channel: str,
    title: Optional[str] = None,
    body: Optional[str] = None,
) -> dict:
    if template_type not in TemplateType.values or channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])
    current, _, _ = _effective_template(template_type, channel)
    effective_title = current.get("title", "") if title is None else title
    effective_body = current.get("body", "") if body is None else body
    validated = validate_template(template_type, channel, effective_title, effective_body)
    if validated["errors"]:
        raise TemplateValidationError(validated["errors"])
    override = _get_override(template_type, channel)
    if override:
        override.title = validated["title"]
        override.body = validated["body"]
        override.save(update_fields=["title", "body", "updated_at", "updated_by"])
    else:
        override = NoticePlatformTemplate.objects.create(
            template_type=template_type,
            channel=channel,
            title=validated["title"],
            body=validated["body"],
        )
    return {
        "template_type": template_type,
        "channel": channel,
        "title": override.title,
        "body": override.body,
        "source": "platform",
        "updated_by": override.updated_by,
        "updated_at": _format_template_datetime(override.updated_at),
    }


def restore_platform_template(template_type: str, channel: str) -> dict:
    if template_type not in TemplateType.values or channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])
    override = _get_override(template_type, channel)
    if override:
        override.delete()
    builtin = get_builtin_template(template_type, channel) or {"title": "", "body": ""}
    return {
        "template_type": template_type,
        "channel": channel,
        "title": builtin.get("title", ""),
        "body": builtin.get("body", ""),
        "source": "builtin",
        "updated_by": "",
        "updated_at": None,
    }


def _format_template_datetime(value) -> Optional[str]:
    """格式化模板更新时间：本地时区、无时区后缀。"""
    if not value:
        return None
    if isinstance(value, str):
        return value
    if timezone.is_naive(value):
        value = timezone.make_aware(value)
    return timezone.localtime(value).strftime("%Y-%m-%d %H:%M:%S")


def _format_people(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(item) for item in value if item not in (None, ""))
    return str(value)


def _choice_label(choices_cls, value) -> str:
    if value in (None, ""):
        return ""
    try:
        return str(choices_cls.get_label(value))
    except Exception:
        return str(value)


def _format_overdue(inst) -> str:
    if not inst or not getattr(inst, "due_at", None):
        return ""
    delta_seconds = max(0, int((timezone.now() - inst.due_at).total_seconds()))
    hours = delta_seconds // 3600
    minutes = (delta_seconds % 3600) // 60
    if hours >= 24:
        return f"{hours // 24}天{hours % 24}小时"
    return f"{hours}小时{minutes}分钟"


def _format_limit(inst) -> str:
    if not inst:
        return ""
    resolved = getattr(inst, "resolved_duration", None) or {}
    if isinstance(resolved, dict):
        value = resolved.get("display") or resolved.get("value") or resolved.get("duration")
        unit = resolved.get("unit")
        if value is not None:
            return f"{value}{unit or ''}"
    return str(resolved or "")


def build_deadline_context(risk_id: str) -> dict:
    """真实时限上下文；缺失或查询异常必须报错，禁止回退样例值。"""
    try:
        from services.web.risk.models import RiskDeadlineInstance

        instance = RiskDeadlineInstance.objects.filter(risk_id=risk_id).order_by("-cycle_no").first()
    except Exception as error:  # NOCC:broad-except(时限上下文错误需暴露，不能伪装发送成功)
        logger.exception("[NoticeDeadlineContext] query failed, risk_id=%s, error=%s", risk_id, error)
        raise TemplateRenderError(f"获取风险时限实例失败: {risk_id}") from error
    if not instance:
        raise TemplateRenderError(f"风险缺少时限实例: {risk_id}")
    return {
        "limit": _format_limit(instance),
        "overdue": _format_overdue(instance),
        "reminder_count": str(getattr(instance, "reminder_sent_count", 0) or 0),
        "escalation_notice": "该风险已触发升级通知" if getattr(instance, "escalation_sent_at", None) else "",
    }


def _normalize_event_value(value):
    """事件字段值归一：空值为空串，列表逗号拼接，字典保留结构继续可下标访问。"""
    if value is None:
        return ""
    if isinstance(value, dict):
        return {str(key): _normalize_event_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        parts = []
        for item in value:
            normalized = _normalize_event_value(item)
            if isinstance(normalized, (dict, list)):
                parts.append(json.dumps(normalized, ensure_ascii=False, default=str))
            elif normalized != "":
                parts.append(str(normalized))
        return ",".join(parts)
    if isinstance(value, (int, float, bool)):
        return value
    return str(value)


def _format_event_value(value) -> str:
    normalized = _normalize_event_value(value)
    if isinstance(normalized, (dict, list)):
        return json.dumps(normalized, ensure_ascii=False, default=str)
    return str(normalized)


def _format_datetime(value) -> str:
    if not value:
        return ""
    try:
        return value.strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return str(value)


def _parse_event_data(value) -> dict:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            value = {}
    return value if isinstance(value, dict) else {}


def _parse_event_evidence(value):
    if not value:
        return {}
    try:
        evidence = json.loads(value) if isinstance(value, str) else value
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    if isinstance(evidence, list):
        evidence = evidence[0] if evidence else {}
    return evidence if isinstance(evidence, dict) else {}


def collect_risk_event_field_names(risk) -> set:
    """收集风险事件数据/证据中的字段名，兼容 JSON 字符串和列表证据。"""
    names = set()
    event_data = _parse_event_data(getattr(risk, "event_data", None))
    event_evidence = _parse_event_evidence(getattr(risk, "event_evidence", None))
    for key in event_data.keys():
        if key:
            names.add(str(key))
    for key in event_evidence.keys():
        # 证据字段暂不支持非标识符写法，避免生成指向 event_data 的错误变量/聚合候选
        if isinstance(key, str) and EVENT_FIELD_IDENTIFIER_RE.match(key):
            names.add(key)
    return names


def build_event_context(risk) -> dict:
    """构建事件字段上下文：事件基础字段 + 事件扩展字段（event_data / event_evidence）。"""
    event_data = _normalize_event_value(_parse_event_data(getattr(risk, "event_data", None)))
    event_evidence = _normalize_event_value(_parse_event_evidence(getattr(risk, "event_evidence", None)))
    event_context = {
        "raw_event_id": _format_event_value(getattr(risk, "raw_event_id", "")),
        "operator": _format_people(getattr(risk, "operator", None)),
        "event_time": _format_datetime(getattr(risk, "event_time", None)),
        "event_source": _format_event_value(getattr(risk, "event_source", "")),
        "strategy_id": _format_event_value(getattr(risk, "strategy_id", "")),
        "strategy_rule_id": _format_event_value(getattr(risk, "strategy_rule_id", "")),
        "event_content": _format_event_value(getattr(risk, "event_content", "")),
        "event_type": _format_event_value(getattr(risk, "event_type", None)),
        "event_data": event_data,
        "event_evidence": event_evidence,
    }
    for key, value in (event_data or {}).items():
        if isinstance(key, str) and key and key not in event_context:
            event_context[key] = value
    for key, value in (event_evidence or {}).items():
        if isinstance(key, str) and key and key not in event_context:
            event_context[key] = value
    return event_context


def get_sample_context(sample_type: str = "default", risk_id: Optional[str] = None) -> dict:
    context = copy.deepcopy(DEFAULT_SAMPLE_CONTEXT)
    if sample_type != "risk" or not risk_id:
        return context
    try:
        from django.conf import settings

        from apps.meta.utils.saas import get_saas_url
        from services.web.risk.constants import RiskDisplayStatus, RiskLabel
        from services.web.risk.models import Risk, RiskRule
        from services.web.scene.models import Scene
        from services.web.strategy_v2.constants import RiskLevel

        risk = Risk.objects.filter(risk_id=risk_id).first()
        if not risk:
            raise TemplateValidationError([f"风险样例不存在: {risk_id}"])
        rule_name = ""
        if risk.rule_id is not None:
            rule_qs = RiskRule.objects.filter(rule_id=risk.rule_id)
            rule = (
                rule_qs.filter(version=risk.rule_version).only("name").first()
                if risk.rule_version is not None
                else rule_qs.order_by("-version").only("name").first()
            )
            rule_name = rule.name if rule else ""
        scene_name = ""
        if risk.scene_id:
            scene_name = Scene.objects.filter(scene_id=risk.scene_id).values_list("name", flat=True).first() or ""
        strategy_name = str(risk.strategy.strategy_name) if getattr(risk, "strategy", None) else ""
        risk_tags = ""
        if hasattr(risk, "get_tag_names"):
            try:
                risk_tags = _format_people(risk.get_tag_names())
            except Exception:
                risk_tags = ""
        event_type = _format_event_value(getattr(risk, "event_type", None))
        followers = _format_people(getattr(risk, "notice_users", None))
        context["risk"] = {
            **context["risk"],
            "title": risk.title or "",
            "id": risk.risk_id,
            "level": _choice_label(RiskLevel, risk.risk_level),
            "status": _choice_label(RiskDisplayStatus, risk.display_status or risk.status),
            "strategy": strategy_name,
            "scene": scene_name,
            "processors": _format_people(risk.current_operator),
            "responsible": _format_people(risk.operator),
            "event_time": _format_datetime(getattr(risk, "event_time", None)),
            "event_end_time": _format_datetime(getattr(risk, "event_end_time", None)),
            "description": risk.event_content or "",
            "hazard": risk.risk_hazard or "",
            "guidance": risk.risk_guidance or "",
            "url": "{}/risk-manage/detail/{}".format(get_saas_url(settings.APP_CODE), risk.risk_id),
            "confirmers": _format_people(risk.confirmer),
            "risk_label": _choice_label(RiskLabel, risk.risk_label),
            "last_operate_time": _format_datetime(getattr(risk, "last_operate_time", None)),
            "rule": rule_name,
            "tags": risk_tags,
            "risk_type": event_type,
            "event_type": event_type,
            "followers": followers,
            "notice_users": followers,
        }
        event_context = build_event_context(risk)
        context["event"] = event_context
        context["event_data"] = event_context.get("event_data") or {}
        return context
    except TemplateValidationError:
        raise
    except Exception as error:  # NOCC:broad-except(真实风险样例失败必须暴露错误，不能伪装系统样例)
        logger.exception("[PreviewRiskSample] build risk sample failed, risk_id=%s, error=%s", risk_id, error)
        raise TemplateValidationError([f"获取真实风险样例失败: {risk_id}"]) from error


def preview_platform_template(
    template_type: str,
    channel: str,
    title: Optional[str] = None,
    body: Optional[str] = None,
    sample_type: str = "default",
    risk_id: Optional[str] = None,
    extra_allowed_variables: Optional[set] = None,
    strategy=None,
) -> dict:
    if template_type not in TemplateType.values or channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])
    if risk_id and (not sample_type or sample_type == "default"):
        sample_type = "risk"
    current, _, _ = _effective_template(template_type, channel)
    effective_title = current.get("title", "") if title is None else title
    effective_body = current.get("body", "") if body is None else body
    validated = validate_template(
        template_type,
        channel,
        effective_title,
        effective_body,
        extra_allowed_variables=extra_allowed_variables,
        strategy=strategy,
    )
    if validated["errors"]:
        raise TemplateValidationError(validated["errors"])
    context = get_sample_context(sample_type=sample_type, risk_id=risk_id)
    if template_type in (TemplateType.OVERDUE.value, TemplateType.ESCALATE.value) and sample_type == "risk" and risk_id:
        try:
            context["deadline"] = build_deadline_context(risk_id)
        except TemplateRenderError as error:
            raise TemplateValidationError([str(error)]) from error
    try:
        rendered = render_template(
            template_type,
            channel,
            validated["title"],
            validated["body"],
            context,
            risk_id=risk_id if sample_type == "risk" else None,
        )
    except TemplateRenderError as error:
        raise TemplateValidationError([str(error)]) from error
    sample_source = "risk" if sample_type == "risk" and risk_id else "system"
    return {
        "title": rendered["title"],
        "body": rendered["body"],
        "missing_variables": validated.get("missing_variables", []),
        "errors": [],
        "sample_source": sample_source,
    }


def resolve_template(
    rule=None,
    event_type: Optional[str] = None,
    channel: str = TemplateChannel.RTX.value,
    converge_status: str = ConvergeStatus.NORMAL.value,
) -> dict:
    template_type = TemplateType.CONVERGENCE.value if converge_status == ConvergeStatus.SUMMARY.value else event_type
    mapped_channel = _normalize_channel(channel)
    if template_type not in TemplateType.values or mapped_channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])

    if (
        template_type == TemplateType.RISK_PROCESS.value
        and converge_status != ConvergeStatus.SUMMARY.value
        and rule is not None
    ):
        config = getattr(rule, "notice_template_config", None) or {}
        if config.get("mode") == "custom":
            custom = (config.get("templates") or {}).get(mapped_channel) or {}
            if custom.get("body"):
                return {
                    "title": custom.get("title", ""),
                    "body": custom.get("body", ""),
                    "source": "strategy_custom",
                }

    template, source, _ = _effective_template(template_type, mapped_channel)
    return {
        "title": template.get("title", ""),
        "body": template.get("body", ""),
        "source": source,
    }
