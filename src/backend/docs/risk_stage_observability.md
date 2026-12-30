# 风险单阶段耗时监控与告警配置指南

## 1. 接入与验收

风险单耗时复用蓝鲸监控（BKM）的共享自定义指标数据源。核对以下[环境变量](../config/default.py#L938)。

- `BKAPP_LOG_EXPORT_STATUS_DATA_ID` 和 `BKAPP_LOG_EXPORT_STATUS_ACCESS_TOKEN` 分别为同一数据源的 ID 和访问令牌。
- `BKAPP_BK_MONITOR_METRIC_PROXY_URL` 为指标上报代理地址。

Celery Beat 每天北京时间 00:15 调度 `risk` 队列的 [report_risk_stage_timings](../services/web/risk/tasks.py#L1758)，按策略上报前一天结束的阶段。跨天阶段的完整耗时归入结束日，数据点时间戳为该日 23:59:59.999。

首次验收时，选一个昨天有风险单完成派发的策略，在 BKM 查询**昨天全天**的 `risk_stage_duration_count`，按 `strategy_id` 和 `stage=dispatch` 过滤，确认有样本，再核对同组的三个分位数。

## 2. 指标口径

每个策略、阶段分别统计有效样本。同步延迟再按首次确认方式 `sync_method` 分组，取值为 `callback`（回调）、`poll`（轮询）、`direct`（主动查询）或 `unknown`（未知）。其他阶段该维度为空字符串。

- `risk_stage_duration_count` 是有效时间段的数量。同一张单先后两次独立审批计为两个样本。
- `risk_stage_duration_p50_seconds`、`risk_stage_duration_p90_seconds`、`risk_stage_duration_p95_seconds` 分别是 P50、P90、P95，单位为秒。应用按耗时升序排列，取样本数乘以对应百分比后向上取整的那一项。

| `stage` | 统计区间 |
| --- | --- |
| `dispatch` | 事件发生到实际派发，包含待确认时间 |
| `new_risk` | 派发到首次审批、自动处理或直接关单 |
| `approval` | 审批节点到下一有效流转节点或关单 |
| `approval_external` | ITSM 工单创建到结束 |
| `approval_sync` | ITSM 工单结束到审计中心首次确认结果 |
| `auto` | 自动处理节点到下一有效流转节点或关单 |
| `execution` | SOPS 实际执行，重试只取最新一轮 |
| `sync` | SOPS 任务结束到审计中心首次确认结果 |
| `wait_close` | 首次确认 SOPS 结果到关单 |

[统计逻辑](../services/web/risk/utils/stage_timings.py#L179)排除测试节点、未结束或中断的区间以及起止时间缺失或倒序的样本。外部时间缺失时，仍可统计有效的阶段总停留。无有效样本的分组跳过上报。

## 3. 仪表盘

- **阶段趋势**。按 `strategy_id` 筛选，按 `stage` 展示每日 P95 和样本数。总停留与细分耗时有重叠，分别展示。
- **审批瓶颈**。对比 `approval_external` 和 `approval_sync`，判断延迟主要来自审批还是结果同步。
- **回调效果**。同一策略下筛选 `stage=sync`，按 `sync_method` 对比回调和轮询的样本数及 P50、P90、P95。

直接展示[已上报的每日分位数](../services/web/risk/observability.py#L37)。各阶段 P95 相加无法得到整单 P95，对每日 P95 再取分位数也无法得到多日原始样本的分位数。

## 4. 告警示例

以 SOPS 轮询同步延迟为例，筛选 `stage=sync`、`sync_method=poll`，按 `strategy_id` 分组。

- **触发**。当日样本数达到最低要求，且 P95 连续多个统计日超过告警线。
- **恢复**。有效样本充足，且 P95 连续多个统计日回落到恢复线以内。

最低样本数、阈值和持续天数由运维结合各策略的历史分布确定。按日上报适合发现持续变慢的策略，无法实时发现正在卡住的单据。缺失数据不能按零秒处理。

## 5. 排查

- **查不到数据**。先核对查询日期、策略和有效样本，再检查数据源配置、Beat 调度和 `risk` Worker。上报失败最多尝试三次，仍失败时按日志关键字 `[ReportRiskStageTimings]`、日期和策略 ID 定位。
- **同步延迟升高**。先按 `sync_method` 定位。回调检查外部通知送达和消费时间，轮询检查 `sync_auto_result` 调度间隔和队列积压。对照外部结束时间与节点的 `first_confirmed_at` 核实延迟。
