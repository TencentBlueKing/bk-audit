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
import re
from typing import Dict, List, Optional, Tuple

import nh3
from blueapps.utils.logger import logger
from django.utils import timezone
from jinja2 import TemplateSyntaxError

from apps.notice.builtin_templates import BUILTIN_TEMPLATES
from apps.notice.constants import ConvergeStatus, MsgType, TemplateChannel, TemplateType
from apps.notice.models import NoticePlatformTemplate
from apps.notice.template_variables import DEFAULT_SAMPLE_CONTEXT, get_allowed_variables
from core.render import Jinja2Renderer, VariableUndefined

_VARIABLE_EXPR_RE = re.compile(r"\{\{\s*(.*?)\s*\}\}", re.S)
_VARIABLE_TOKEN_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+$")
_PLACEHOLDER_RE = re.compile(r"__NOTICE_VAR_(\d+)__")

_HTML_TAGS = {"h1", "h2", "h3", "p", "ul", "ol", "li", "a", "strong", "em", "u", "hr", "br"}
_HTML_ATTRIBUTES = {"a": {"href", "title", "target", "rel"}}
_HTML_OPTIONS = {"tags": _HTML_TAGS, "attributes": _HTML_ATTRIBUTES, "strip_comments": True, "link_rel": None}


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
        if not _VARIABLE_TOKEN_RE.match(token):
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


def validate_template(template_type: str, channel: str, title: Optional[str], body: Optional[str]) -> dict:
    title = title or ""
    body = body or ""
    errors: List[str] = []
    if template_type not in TemplateType.values:
        errors.append("不支持的模板类型")
    if channel not in TemplateChannel.values:
        errors.append("不支持的模板渠道")
    if errors:
        return {"title": title, "body": body, "missing_variables": [], "errors": errors}

    allowed = get_allowed_variables(template_type)
    for field_name, value in (("title", title), ("body", body)):
        tokens, token_errors = extract_template_variables(value)
        errors.extend(token_errors)
        for token in tokens:
            if token not in allowed:
                errors.append(f"{field_name} 中的变量 {token} 不适用于 {template_type}")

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
) -> dict:
    mapped_channel = _normalize_channel(channel)
    title_renderer = Jinja2Renderer(undefined=VariableUndefined, autoescape=False)
    body_renderer = Jinja2Renderer(
        undefined=VariableUndefined,
        autoescape=mapped_channel == TemplateChannel.MAIL.value,
    )
    try:
        rendered_title = title_renderer.env.from_string(title or "").render(context) if title else ""
        rendered_body = body_renderer.env.from_string(body or "").render(context)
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
        "updated_at": override.updated_at if override else None,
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
                        "updated_at": override.updated_at,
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
        "updated_at": override.updated_at,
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
        "reminder_count": str(getattr(instance, "reminder_sent_count", 0) + 1),
        "escalation_notice": "该风险已触发升级通知" if getattr(instance, "escalation_at", None) else "",
    }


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
            "event_time": risk.event_time.strftime("%Y-%m-%d %H:%M:%S") if risk.event_time else "",
            "description": risk.event_content or "",
            "hazard": risk.risk_hazard or "",
            "guidance": risk.risk_guidance or "",
            "url": "{}/risk-manage/detail/{}".format(get_saas_url(settings.APP_CODE), risk.risk_id),
            "confirmers": _format_people(risk.confirmer),
            "risk_label": _choice_label(RiskLabel, risk.risk_label),
            "last_operate_time": (
                risk.last_operate_time.strftime("%Y-%m-%d %H:%M:%S") if risk.last_operate_time else ""
            ),
            "rule": rule_name,
        }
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
) -> dict:
    if template_type not in TemplateType.values or channel not in TemplateChannel.values:
        raise TemplateValidationError(["不支持的模板类型或渠道"])
    current, _, _ = _effective_template(template_type, channel)
    effective_title = current.get("title", "") if title is None else title
    effective_body = current.get("body", "") if body is None else body
    validated = validate_template(template_type, channel, effective_title, effective_body)
    if validated["errors"]:
        raise TemplateValidationError(validated["errors"])
    context = get_sample_context(sample_type=sample_type, risk_id=risk_id)
    if template_type in (TemplateType.OVERDUE.value, TemplateType.ESCALATE.value) and sample_type == "risk" and risk_id:
        try:
            context["deadline"] = build_deadline_context(risk_id)
        except TemplateRenderError as error:
            raise TemplateValidationError([str(error)]) from error
    rendered = render_template(
        template_type,
        channel,
        validated["title"],
        validated["body"],
        context,
    )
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
