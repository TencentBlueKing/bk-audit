"""风险 MCP 的稳定领域错误，避免通过底层异常回显查询及内部配置。"""

from django.utils.translation import gettext_lazy

from apps.exceptions import CoreException


class RiskToolError(CoreException):
    MODULE_CODE = "28"


class InvalidRiskQuery(RiskToolError):
    ERROR_CODE = "001"
    STATUS_CODE = 400
    MESSAGE = gettext_lazy("查询参数或筛选条件不合法，请检查字段、类型和取值范围")


class RiskNotAccessible(RiskToolError):
    ERROR_CODE = "002"
    STATUS_CODE = 404
    MESSAGE = gettext_lazy("目标风险不存在或无查看权限")


class RiskResponseTooLarge(RiskToolError):
    ERROR_CODE = "003"
    STATUS_CODE = 413
    MESSAGE = gettext_lazy("查询结果过大，请减少风险数或分页大小、使用 fields 投影或设置单字段上限")


class RiskQueryTimeout(RiskToolError):
    ERROR_CODE = "004"
    STATUS_CODE = 504
    MESSAGE = gettext_lazy("风险查询超时，请缩小范围或稍后重试")


class RiskQueryFailed(RiskToolError):
    ERROR_CODE = "005"
    STATUS_CODE = 502
    MESSAGE = gettext_lazy("风险查询服务异常，请稍后重试")
