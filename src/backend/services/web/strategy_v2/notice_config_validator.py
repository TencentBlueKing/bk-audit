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
from typing import Any, Dict, List, Optional

from blueapps.utils.logger import logger
from django.utils.translation import gettext

VALID_DURATION_UNITS = {"hour", "day"}
VALID_VALUE_TYPES = {"fixed", "field"}
VALID_TEMPLATE_CHANNELS = {"rtx", "mail", "sms", "voice"}
VALID_TEMPLATE_MODES = {"default", "custom"}


class NoticeConfigError(ValueError):
    """通知配置校验失败。"""


def _check_positive_int(value: Any, empty_msg: str, invalid_msg: str) -> None:
    """校验必填正整数；缺失、非整数或非正数均抛 NoticeConfigError。"""
    if value is None:
        raise NoticeConfigError(gettext(empty_msg))
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        raise NoticeConfigError(gettext(invalid_msg))
    if parsed <= 0:
        raise NoticeConfigError(gettext(invalid_msg))


def _validate_numeric_item(item: dict, number_key: str, **kwargs) -> None:
    """
    校验数值项（duration.value / reminder.interval / reminder.max_count / escalation.delay）。

    - value_type=fixed（默认）：number_key 必须为正整数；
    - value_type=field：token 必填（指向事件字段名），解析不到或非法时运行期回退全局默认值。
    兼容旧配置：未传 value_type 且 number_key 为正整数即合法。
    """
    value_type = item.get("value_type") or "fixed"
    if value_type not in VALID_VALUE_TYPES:
        raise NoticeConfigError(gettext("value_type 仅支持 fixed/field"))
    if value_type == "field":
        token = item.get("token")
        if not isinstance(token, str) or not token.strip():
            raise NoticeConfigError(gettext("value_type=field 时必须填写事件字段 token"))
        return
    _check_positive_int(item.get(number_key), kwargs["empty_msg"], kwargs["invalid_msg"])


def _validate_duration(duration: Any) -> None:
    if not isinstance(duration, dict):
        raise NoticeConfigError(gettext("启用时限时必须填写完成时限 duration"))
    _validate_numeric_item(
        duration,
        "value",
        empty_msg="完成时限必须填写 value",
        invalid_msg="完成时限必须为正整数",
    )
    if duration.get("unit") not in VALID_DURATION_UNITS:
        raise NoticeConfigError(gettext("完成时限 unit 仅支持 hour/day"))


def _validate_reminder(reminder: Any) -> None:
    if not isinstance(reminder, dict):
        raise NoticeConfigError(gettext("催单配置必须为对象"))
    _validate_numeric_item(
        reminder,
        "interval",
        empty_msg="催单必须填写间隔 interval",
        invalid_msg="催单间隔必须为正整数",
    )
    if reminder.get("unit") not in VALID_DURATION_UNITS:
        raise NoticeConfigError(gettext("催单单位仅支持 hour/day"))
    if not reminder.get("unlimited"):
        max_count = reminder.get("max_count")
        # 兼容旧配置：max_count 为直接正整数；新配置支持 {"value_type", "value"/"token"}
        if isinstance(max_count, dict):
            _validate_numeric_item(
                max_count,
                "value",
                empty_msg="催单次数上限必须填写 value",
                invalid_msg="催单次数上限必须为正整数",
            )
        elif isinstance(max_count, bool) or not isinstance(max_count, int) or max_count <= 0:
            raise NoticeConfigError(gettext("催单次数上限必须为正整数（不限次时请勾选不限）"))


def _validate_escalation(escalation: Any) -> None:
    if not isinstance(escalation, dict):
        raise NoticeConfigError(gettext("升级配置必须为对象"))
    if not escalation.get("enabled"):
        return
    _validate_numeric_item(
        escalation,
        "delay",
        empty_msg="启用升级时必须填写延迟 delay",
        invalid_msg="升级延迟必须为正整数",
    )
    if escalation.get("unit") not in VALID_DURATION_UNITS:
        raise NoticeConfigError(gettext("升级单位仅支持 hour/day"))
    if escalation.get("user_group_id") is None:
        raise NoticeConfigError(gettext("启用升级时必须提供升级用户组"))


def validate_deadline_config(config: Dict[str, Any]) -> None:
    """校验时限配置结构；空配置表示不启用。启用时限时 duration 必填。"""
    if not config:
        return
    if not isinstance(config, dict):
        raise NoticeConfigError(gettext("时限配置必须为对象"))
    if "enabled" in config and not isinstance(config["enabled"], bool):
        raise NoticeConfigError(gettext("时限配置 enabled 必须为布尔值"))
    if not config.get("enabled"):
        return

    _validate_duration(config.get("duration"))
    if config.get("reminder") is not None:
        _validate_reminder(config["reminder"])
    if config.get("escalation") is not None:
        _validate_escalation(config["escalation"])


def validate_notice_template_config(
    config: Dict[str, Any],
    extra_allowed_variables: Optional[set] = None,
    strategy_data: Optional[Dict[str, Any]] = None,
) -> None:
    """校验策略模板配置；mode=custom 需完整四渠道快照并复用 A 侧模板校验（变量白名单/Jinja 语法/邮件主题）。"""
    if not config:
        return
    if not isinstance(config, dict):
        raise NoticeConfigError(gettext("通知模板配置必须为对象"))
    mode = config.get("mode")
    if mode not in VALID_TEMPLATE_MODES:
        raise NoticeConfigError(gettext("通知模板 mode 仅支持 default/custom"))
    if mode == "custom":
        templates = config.get("templates")
        if not isinstance(templates, dict):
            raise NoticeConfigError(gettext("自定义模板必须提供 templates"))
        missing = VALID_TEMPLATE_CHANNELS - set(templates.keys())
        if missing:
            raise NoticeConfigError(gettext("自定义模板缺少渠道：%s") % ", ".join(sorted(missing)))
        for channel, item in templates.items():
            if channel not in VALID_TEMPLATE_CHANNELS:
                raise NoticeConfigError(gettext("自定义模板渠道不合法：%s") % channel)
            if not isinstance(item, dict) or not item.get("body"):
                raise NoticeConfigError(gettext("模板渠道 %s 缺少正文") % channel)
            validate_custom_template(
                channel,
                item.get("title", ""),
                item.get("body", ""),
                extra_allowed_variables=extra_allowed_variables,
                strategy_data=strategy_data,
            )


def validate_custom_template(
    channel: str,
    title: str,
    body: str,
    extra_allowed_variables: Optional[set] = None,
    strategy_data: Optional[Dict[str, Any]] = None,
) -> None:
    """复用 A 侧模板引擎校验自定义模板（变量白名单、Jinja 语法、邮件主题必填）。"""
    from apps.notice.constants import TemplateType
    from apps.notice.template_engine import TemplateValidationError, validate_template

    try:
        validated = validate_template(
            TemplateType.RISK_PROCESS.value,
            channel,
            title,
            body,
            extra_allowed_variables=extra_allowed_variables,
            strategy=strategy_data,
        )
    except TemplateValidationError as error:
        raise NoticeConfigError("；".join(error.errors)) from None
    except Exception:  # NOCC:broad-except(模板引擎未知异常只记录日志，对外返回脱敏信息)
        logger.exception("[NoticeConfig] validate custom template failed channel=%s", channel)
        raise NoticeConfigError(gettext("模板渠道 %s 校验失败") % channel) from None
    errors = validated.get("errors") or []
    if errors:
        raise NoticeConfigError(gettext("模板渠道 %s 校验失败：%s") % (channel, "；".join(errors)))


def validate_rule_notice_configs(
    rule_data: Dict[str, Any],
    extra_allowed_variables: Optional[set] = None,
    strategy_data: Optional[Dict[str, Any]] = None,
) -> None:
    """校验单条规则的两个通知配置字段。"""
    validate_deadline_config(rule_data.get("deadline_config") or {})
    validate_notice_template_config(
        rule_data.get("notice_template_config") or {},
        extra_allowed_variables=extra_allowed_variables,
        strategy_data=strategy_data,
    )


def validate_all_notice_configs(
    rules: List[Dict],
    dispatch_rules: List[Dict],
    strategy_data: Optional[Dict[str, Any]] = None,
) -> None:
    from apps.notice.template_variables import collect_strategy_event_variables

    extra_allowed_variables = collect_strategy_event_variables(strategy_data)
    for rule in rules or []:
        validate_rule_notice_configs(rule, extra_allowed_variables=extra_allowed_variables, strategy_data=strategy_data)
    for rule in dispatch_rules or []:
        validate_rule_notice_configs(rule, extra_allowed_variables=extra_allowed_variables, strategy_data=strategy_data)
