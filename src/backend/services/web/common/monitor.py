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

from core.monitor import Event, Metric, MetricDimension, MetricField

__all__ = [
    "LostSceneDetectedEvent",
    "RiskReportRenderFailedEvent",
    "RiskReportContentQualityEvent",
    "RiskExportFailedEvent",
    "NL2RiskFilterFailedEvent",
    "AnalyseReportGenerateFailedEvent",
    "AssetSyncAnomalyEvent",
    "AssetSyncCheckAnomalyEvent",
    "ScenePermissionGrantFailedEvent",
    "BkSecConfigSyncFailedEvent",
    "NoticeSendFailedEvent",
]


class LostSceneDetectedEvent(Event):
    name = "lost_scene_detected"
    documentation = "丢失场景检测"
    labelnames = ["strategy_id", "control_id", "control_version", "strategy_name"]


class RiskReportRenderFailedEvent(Event):
    """风险报告渲染失败事件"""

    name = "risk_report_render_failed"
    documentation = "风险报告渲染失败"
    labelnames = ["risk_id", "task_id"]


class RiskReportContentQualityEvent(Event):
    """风险报告内容质量异常事件

    维度字段:
    - risk_id: 风险ID
    - issue_type: 质量问题类型 (empty/too_short/ai_error/ai_thinking/provider_error/render_error/event_query_failed)
    """

    name = "risk_report_content_quality"
    documentation = "风险报告内容质量异常"
    labelnames = ["risk_id", "issue_type"]


class RiskExportFailedEvent(Event):
    """风险异步导出失败事件

    维度字段:
    - username: 导出发起人
    - risk_count: 本次导出的风险单数量
    """

    name = "risk_export_failed"
    documentation = "风险异步导出失败"
    labelnames = ["username", "risk_count"]


class NL2RiskFilterFailedEvent(Event):
    """自然语言转风险筛选条件失败事件"""

    name = "nl2risk_filter_failed"
    documentation = "自然语言转风险筛选条件失败"
    labelnames = ["status", "scope_type", "error_type"]


class AnalyseReportGenerateFailedEvent(Event):
    """AI 分析报告最终生成失败事件"""

    name = "analyse_report_generate_failed"
    documentation = "AI 分析报告最终生成失败"
    labelnames = ["report_type", "has_scenario", "error_type"]


class AssetSyncAnomalyEvent(Event):
    """资产同步链路异常事件

    由 report_asset_sync_status 上报，关注同步链路本身的健康度。
    维度字段:
    - system_id: 系统ID
    - resource_type_id: 资源类型ID
    - join_data_type: 关联数据类型
    - reason: 异常原因 (status_failed/preparing_timeout)
    """

    name = "asset_sync_status_anomaly"
    documentation = "资产同步状态异常"
    labelnames = ["system_id", "resource_type_id", "join_data_type", "reason"]


class AssetSyncCheckAnomalyEvent(Event):
    """资产同步Check异常事件

    由 report_asset_sync_count 上报，关注源端量与存储量的数据一致性。
    维度字段:
    - system_id: 系统ID
    - resource_type_id: 资源类型ID
    - join_data_type: 关联数据类型
    - reason: 异常原因 (source_pull_failed/storage_query_failed)
    """

    name = "asset_sync_data_anomaly"
    documentation = "资产同步数据异常"
    labelnames = ["system_id", "resource_type_id", "join_data_type", "reason"]


class ScenePermissionGrantFailedEvent(Event):
    """场景权限申请审批通过但授权失败事件
    维度字段:
    - application_id: 申请单ID
    - applicant: 申请人
    - scene_id: 场景ID
    - role: 申请角色
    - grant_error: 授权失败原因
    """

    name = "scene_permission_grant_failed"
    documentation = "场景权限申请审批通过但授权失败（重试已达上限）"
    labelnames = ["application_id", "applicant", "scene_id", "role", "grant_error"]


class NoticeSendFailedEvent(Event):
    """通知发送重试耗尽失败事件

    新链路通知在 3 次重试后仍失败，或遇到不可重试错误时上报，
    供监控平台配置告警策略。测试发送不上报。
    维度字段:
    - event_type: 通知事件类型（6 类业务事件之一）
    - channel: 通知渠道（rtx/mail/sms/voice/wecom_group）
    - error_type: 失败错误类型
    """

    name = "notice_send_failed"
    documentation = "通知发送重试耗尽或遇到不可重试错误"
    labelnames = ["event_type", "channel", "error_type"]


class BkSecConfigSyncFailedEvent(Event):
    """BKSEC 插件配置同步失败事件

    保存策略/测试发送时插件 Config 同步失败时上报

    维度字段:
    - strategy_id: 策略 ID
    - stage: 同步场景
        - strategy_save: 保存策略时的同步（失败会阻断策略保存）
        - test_send: 测试发送时的同步
        - rule_sync: 同步处理规则时需要根据 bksec_config 生成处理套餐参数，但发现发单配置解析不了/不合法，或者规则同步失败
    - fail_reason: 失败原因
        - api_url_missing: 插件配置地址未配置（BKSEC_PLUGIN_CONFIG_API_URL 为空）
        - risk_type_forbidden: 该 risk_type_id 不在当前用户可见范围内（越权，阻断）
        - risk_type_check_failed: 调用 risk_access 列表做可见性校验时异常
        - token_missing: risk_access 列表未返回该 risk_type_id 的 token
        - token_fetch_failed: 调用 risk_access 列表接口异常
        - upsert_rejected: 插件返回 result=false，拒绝写入 Config
        - api_unreachable: 调用插件 Config 同步接口异常（含 5xx）
        - rule_activation_failed: 策略已确认 RUNNING，但启动后同步发单规则失败

    """

    name = "bksec_config_sync_failed"
    documentation = "BKSEC 插件配置同步失败"
    labelnames = ["strategy_id", "stage", "fail_reason"]


class LogCollectFlowMetric(Metric):
    """每个采集项报源端、存储、接入状态三条；每轮再报心跳和三条模式记录。"""

    documentation = "审计日志接入状态、源端与存储可用性、数据存在性、水位及两端进度差"

    metric_fields = {
        "log_collect_source_receive_time": MetricField(
            documentation="receive_time 模式的源端最大有效 origin.time（兼容旧序列，Unix 秒）", unit="s"
        ),
        "log_collect_source_age_seconds": MetricField(documentation="源端停滞秒数 = 当前时间 - 源端水位", unit="s"),
        "log_collect_source_query_ok": MetricField(documentation="本轮源端查询结果：1 成功（含成功但无有效水位），0 失败", unit="count"),
        "log_collect_storage_receive_time": MetricField(
            documentation="receive_time 模式的 Doris 窗口内 MAX(bk_receive_time)（兼容旧序列，Unix 秒）", unit="s"
        ),
        "log_collect_storage_query_ok": MetricField(
            documentation="本轮该采集项所在模式组 Doris 查询结果：1 成功（含成功但无水位），0 失败", unit="count"
        ),
        "log_collect_storage_round_query_ok": MetricField(
            documentation="整轮 Doris 聚合状态：三组 mode_query_ok 全 1 才为 1，任一为 0 报 0；空轮不报", unit="count"
        ),
        "log_collect_storage_has_watermark": MetricField(documentation="本模式窗口内是否有有效水位：1 有，0 无", unit="count"),
        "log_collect_lag_seconds": MetricField(documentation="两端进度差 = 源端水位 - 存储水位；同轮同模式且两侧均有水位才算，负值原样上报", unit="s"),
        "log_collect_lag_source_receive_time": MetricField(
            documentation="receive_time 模式算出该延迟所用的源端水位（兼容旧序列）", unit="s"
        ),
        "log_collect_check_heartbeat": MetricField(documentation="一轮采样结束的心跳样本，固定为 1；缺失代表任务未运行", unit="count"),
        "log_collect_check_duration_seconds": MetricField(documentation="本轮任务总耗时", unit="s"),
        "log_collect_collector_total": MetricField(documentation="本轮纳入采样的全部未删除日志采集项数量（排除 Trace）", unit="count"),
        "log_collect_collector_failed": MetricField(documentation="本轮采样异常的采集项数量", unit="count"),
        "log_collect_source_query_executed": MetricField(
            documentation="本轮是否发起源端查询：1 发起，0 未执行（能力不支持或预算耗尽）", unit="count"
        ),
        "log_collect_source_has_data": MetricField(documentation="源端取样是否有记录（含有效时间全空）：1 有，0 无；查询失败时不报", unit="count"),
        "log_collect_source_has_watermark": MetricField(
            documentation="源端是否有有效水位：1 有，0 无；无水位仍保留 has_data", unit="count"
        ),
        "log_collect_source_watermark": MetricField(
            documentation="该模式源端水位（origin.time / value.localTime / 映射的 start_time），Unix 秒", unit="s"
        ),
        "log_collect_storage_query_executed": MetricField(
            documentation="该采集项所在模式组本轮是否执行 Doris 查询：1 执行，0 未执行", unit="count"
        ),
        "log_collect_storage_has_data": MetricField(
            documentation="Doris 分组返回是否有该采集项记录（过滤无效 MAX 前判定）：1 有，0 无", unit="count"
        ),
        "log_collect_storage_watermark": MetricField(documentation="该模式 Doris 水位，Unix 秒", unit="s"),
        "log_collect_storage_age_seconds": MetricField(documentation="存储停滞秒数 = 当前时间 - 存储水位", unit="s"),
        "log_collect_lag_source_watermark": MetricField(documentation="计算 lag_seconds 所用的源端水位，供事后校验口径", unit="s"),
        "log_collect_access_state": MetricField(documentation="接入状态样本，固定 1；配合 clean_status 维度，旧状态序列停止上报", unit="count"),
        "log_collect_collector_created_at": MetricField(documentation="采集项创建时间（Unix 秒），供接入治理使用", unit="s"),
        "log_collect_storage_mode_duration_seconds": MetricField(
            documentation="该 watermark_type 组本轮 Doris 查询耗时", unit="s"
        ),
        "log_collect_storage_mode_query_ok": MetricField(
            documentation="该 watermark_type 组本轮查询成功状态：1 全成功，0 有批次失败", unit="count"
        ),
        "log_collect_metric_report_failed": MetricField(documentation="本轮指标上报失败批次数，必有（含 0）", unit="count"),
    }

    dimension_fields = {
        "system_id": MetricDimension(documentation="审计系统 ID，来自 CollectorConfig.system_id"),
        "collector_config_id": MetricDimension(documentation="采集项 ID，定位到具体采集项；直连为负数"),
        "bk_data_id": MetricDimension(documentation="BkBase RawData 入口 ID，未接入时为空字符串"),
        "storage_type": MetricDimension(documentation="存储类型：固定 doris；源端记录不带该维度"),
        "stage": MetricDimension(documentation="记录类型：round 轮次心跳 / access 接入状态 / mode 按模式记录"),
        "source_platform": MetricDimension(documentation="数据来源：bk_log / bk_base / 空串"),
        "custom_type": MetricDimension(documentation="采集项类型：log / otlp_log / data_scenario 的具体场景值"),
        "clean_status": MetricDimension(documentation="接入状态：unconfigured / configuring / ready / failed"),
        "watermark_type": MetricDimension(documentation="水位模式：receive_time / process_time / event_time"),
    }
