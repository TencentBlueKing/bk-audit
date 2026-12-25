"""日志工具共享的敏感字段访问校验。

明细返回值和字段探索样本复用 SearchDataParser，按行判断敏感规则后再遮罩。
原始日志列因此可以查询。条件和聚合结果无法事后补救，这些入口仍在查询前校验，
并把原始日志视为可能携带敏感正文的字段。
"""

from typing import Iterable, Protocol

from django.db.models import Q

from apps.meta.constants import SensitiveUserData
from apps.meta.models import SensitiveObject
from apps.meta.utils.fields import LOG
from apps.permission.handlers.service import PermissionService
from services.web.query.ai_assistant.exceptions import SensitiveFieldPermissionDenied
from services.web.query.ai_assistant.log_tools.schemas import LogFieldRef
from services.web.query.utils.formatter import protects_raw_log


def prepare_sensitive_query_fields(fields: Iterable[LogFieldRef]) -> tuple[LogFieldRef, ...]:
    """将请求字段转换为脱敏所需的根投影，并补齐规则匹配身份列。

    Args:
        fields: 调用方请求的字段，可包含 JSON 子路径；不会修改输入字段。
    Returns:
        按首次出现顺序保留、按根列去重的字段元组，末尾补齐缺失的身份列。
    """

    # 子路径必须从脱敏后的根对象裁剪，避免独立投影绕过整行规则处理。
    required = [LogFieldRef(raw_name=field.raw_name) if field.keys else field for field in fields]
    required.extend(LogFieldRef(raw_name=name) for name in ("system_id", "resource_type_id", "action_id"))
    unique_fields = []
    seen = set()
    for field in required:
        if field.raw_name not in seen:
            seen.add(field.raw_name)
            unique_fields.append(field)
    return tuple(unique_fields)


class _FieldPathRef(Protocol):
    """日志条件、投影和聚合字段共同具备的最小路径协议。"""

    raw_name: str
    keys: Iterable[str]


class SensitiveLogFieldPermissionService:
    """校验日志工具是否可以读取或使用指定字段路径。"""

    @classmethod
    def ensure_access(cls, *, username: str, system_id: str, fields: set[str]) -> None:
        """拒绝条件、排序和聚合中与无权或私密规则重叠的字段。

        这些入口的命中数和分组值无法靠返回行遮罩补救。原始日志用作这类入口时，
        仍按系统上的敏感规则预拒绝。
        """

        if not all(
            cls.get_access(
                username=username,
                system_id=system_id,
                fields=fields,
                include_raw_log=True,
            ).values()
        ):
            raise SensitiveFieldPermissionDenied()

    @classmethod
    def get_access(
        cls,
        *,
        username: str,
        system_id: str,
        fields: set[str],
        include_raw_log: bool = False,
    ) -> dict[str, bool]:
        """批量返回字段可读性，一次请求内共用规则和权限快照。

        目录和明细返回不把原始日志整列预拒绝，返回值由按行脱敏处理。
        ``include_raw_log`` 仅供条件和聚合入口使用。

        Args:
            username: 认证链取得的用户。
            system_id: 实际查询系统。
            fields: 完整字段路径集合，保留原始路径段。
            include_raw_log: 为真时，原始日志按明细脱敏时会遮罩原文的规则预检。
        Returns:
            每条请求路径的可读状态；私密规则无条件拒绝。
        """
        if not fields:
            return {}
        # _objects 包含私密规则；不能使用会排除私密字段的 objects。
        sensitive_objects = list(
            SensitiveObject._objects.filter(
                Q(system_id=system_id)
                | Q(system_id=SensitiveUserData.SYSTEM_ID, resource_id=SensitiveUserData.RESOURCE_ID)
            )
        )
        matched_by_path = {
            path: [
                rule
                for rule in sensitive_objects
                if (include_raw_log and path == LOG.field_name and protects_raw_log(rule))
                or any(
                    cls._field_paths_overlap(sensitive_path, path)
                    for sensitive_path in cls._sensitive_field_names(rule)
                )
            ]
            for path in fields
        }
        rule_ids = sorted({rule.id for rules in matched_by_path.values() for rule in rules if not rule.is_private})
        permissions = (
            PermissionService(username=username).get_sensitive_object_permissions(rule_ids) if rule_ids else {}
        )
        return {
            path: all(not rule.is_private and permissions.get(str(rule.id), False) for rule in rules)
            for path, rules in matched_by_path.items()
        }

    @staticmethod
    def collect_field_paths(fields: Iterable[_FieldPathRef | None]) -> set[str]:
        """统一收集参与查询语义的字段路径，避免不同 Doris 入口遗漏条件字段。"""

        return {".".join((field.raw_name, *field.keys)) for field in fields if field is not None}

    @staticmethod
    def _sensitive_field_names(sensitive_object: SensitiveObject) -> set[str]:
        """从兼容 JSON 配置中提取合法字段路径。"""

        return {
            item["field_name"]
            for item in sensitive_object.fields
            if isinstance(item, dict) and isinstance(item.get("field_name"), str)
        }

    @staticmethod
    def _field_paths_overlap(left: str, right: str) -> bool:
        """按路径段判断祖先/后代关系，避免普通字符串前缀误判。"""

        left_parts = tuple(left.split("."))
        right_parts = tuple(right.split("."))
        shared_length = min(len(left_parts), len(right_parts))
        return left_parts[:shared_length] == right_parts[:shared_length]
