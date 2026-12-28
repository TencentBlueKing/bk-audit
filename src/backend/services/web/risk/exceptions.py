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

from django.utils.translation import gettext_lazy

from apps.exceptions import CoreException


class RiskException(CoreException):
    MODULE_CODE = CoreException.Modules.RISK


class ExportRiskNoPermission(RiskException):
    MESSAGE = gettext_lazy("您没有权限导出风险:{risk_ids}")
    STATUS_CODE = 400
    ERROR_CODE = "001"

    def __init__(self, risk_ids: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(risk_ids=risk_ids)
        super().__init__(*args, **kwargs)


class RiskEventSubscriptionNotFound(RiskException):
    MESSAGE = gettext_lazy("订阅 Token 不存在或未启用")
    STATUS_CODE = 404
    ERROR_CODE = "002"


class NL2RiskFilterServiceError(RiskException):
    MESSAGE = gettext_lazy("AI 服务暂时不可用，请使用手动筛选")
    STATUS_CODE = 503
    ERROR_CODE = "003"


class ReportConfigError(Exception):
    """风险报告配置无法解析，属于确定性错误，重试整份报告无效。"""


class AnalyseReportTitleGenerationError(RiskException):
    MESSAGE = gettext_lazy("AI 分析报告标题生成失败")
    STATUS_CODE = 500
    ERROR_CODE = "004"


class AnalyseReportExportFailed(RiskException):
    """报告渲染失败，不能将 HTML 当作成功的 PDF 下载。"""

    MESSAGE = gettext_lazy("分析报告导出失败，请稍后重试")
    STATUS_CODE = 500
    ERROR_CODE = "006"


class AutoProcessParamsError(RiskException):
    MESSAGE = gettext_lazy("处理套餐参数不完整，缺少模板变量: {keys}")
    STATUS_CODE = 400
    ERROR_CODE = "005"

    def __init__(self, keys: str, *args, **kwargs):
        self.MESSAGE = self.MESSAGE.format(keys=keys)
        super().__init__(*args, **kwargs)


class BulkSelectionOverLimit(RiskException):
    """确认、关单、转单、误报超过 500 条，或处理套餐超过 100 条。"""

    MESSAGE = gettext_lazy("所选风险数量超过上限，请缩小范围")
    STATUS_CODE = 400
    ERROR_CODE = "006"


class RiskConfirmPermissionDenied(RiskException):
    """确认风险只允许确认人或平台管理员；非授权身份按普通业务错误返回，不引导申请平台管理权限。"""

    MESSAGE = gettext_lazy("当前用户不是确认人或平台管理员")
    STATUS_CODE = 400
    ERROR_CODE = "007"


class RiskEventRuleMismatch(RiskException):
    MESSAGE = gettext_lazy("事件与风险的命中规则不一致，请刷新后重试")
    STATUS_CODE = 409
    ERROR_CODE = "008"
