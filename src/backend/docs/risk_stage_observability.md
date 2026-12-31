# 风险单阶段耗时监控与告警配置指南

## 1. 接入与验收

风险单耗时复用蓝鲸监控（BKM）的共享自定义指标数据源。核对以下[环境变量](../config/default.py#L938)。

- `BKAPP_LOG_EXPORT_STATUS_DATA_ID` 和 `BKAPP_LOG_EXPORT_STATUS_ACCESS_TOKEN` 分别为同一数据源的 ID 和访问令牌。
- `BKAPP_BK_MONITOR_METRIC_PROXY_URL` 为指标上报代理地址。

Celery Beat 每天北京时间 01:00 调度 `risk` 队列的 [report_risk_stage_timings](../services/web/risk/tasks.py#L1808)，按策略上报前一天结束的阶段。跨天阶段的完整耗时归入结束日，统计日期写入 `stat_date`，数据点时间戳为实际发送时间。

每次日报也会检查前一天 01:00（含）至当天 01:00（不含）之间更新的节点。若 SOPS 或 ITSM 详情补齐后能算出更早日期的耗时，任务会按策略和结束日重新汇总当天的全部有效样本。若某天日报未运行，次日任务仍只检查这个 24 小时窗口。

**查询示例**。周二 01:00 上报周一的 SOPS 执行样本数为 1。周二 01:05 补齐另一条周一结束的任务详情，周三 01:00 重新上报周一的样本数为 2。

- 在 BKM 选择周二 01:00 至周三补算完成后的时间范围，按 `strategy_id`、周一的 `stat_date`（`YYYY-MM-DD`）和 `stage=execution` 筛选。
- 查看 `risk_stage_duration_count`，按上报时间取最新值 **2**。两次上报都是当天的完整统计，求和会误算为 3。P50、P90、P95、P99 也取最新值。

首次验收时，选一个昨天有风险单完成派发的策略，查询今天 01:00 以后的数据，筛选该策略的 `strategy_id`、昨天的 `stat_date` 和 `stage=dispatch`，核对样本数和四个分位数。

## 2. 指标口径

每个策略、阶段分别统计有效样本。同步延迟再按首次确认方式 `sync_method` 分组，取值为 `callback`（回调）、`poll`（轮询）、`direct`（主动查询）或 `unknown`（未知）。其他阶段该维度为空字符串。

- `risk_stage_duration_count` 是有效时间段的数量。同一张单先后两次独立审批计为两个样本。
- `risk_stage_duration_p50_seconds`、`risk_stage_duration_p90_seconds`、`risk_stage_duration_p95_seconds`、`risk_stage_duration_p99_seconds` 分别是 P50、P90、P95、P99，单位为秒。应用按耗时升序排列，取样本数乘以对应百分比后向上取整的那一项。

| `stage` | 统计区间 |
| --- | --- |
| `dispatch` | 事件发生到实际派发，包含待确认时间 |
| `new_risk` | 派发到首次审批、自动处理或直接关单 |
| `approval` | 审批节点到下一有效流转节点或关单 |
| `approval_external` | ITSM 工单创建到结束 |
| `approval_sync` | ITSM 工单结束到审计中心首次确认结果 |
| `auto` | 自动处理节点到转人工、下一有效流转节点或关单 |
| `execution` | SOPS 实际执行，重试只取最新一轮 |
| `sync` | SOPS 任务结束到审计中心首次确认结果 |
| `wait_close` | 首次确认 SOPS 结果到自动关单 |
| `auto_close` | SOPS 实际结束到自动关单，包含同步延迟和确认后等待 |
| `wait_handoff` | 首次确认 SOPS 结果到风险单实际转人工 |
| `manual_wait` | 套餐结束转人工或风险单重开，到重试、下一有效流转节点或人工关单 |

[统计逻辑](../services/web/risk/utils/stage_timings.py#L193)排除测试节点、未结束或中断的区间以及起止时间缺失或倒序的样本。外部时间缺失时，仍可统计有效的阶段总停留。无有效样本的分组跳过上报。风险单重开后继续统计，关闭期间不计时，首次派发只计一次。

### 当前异常存量

[异常扫描任务](../services/web/risk/tasks.py#L1858)默认每 10 分钟上报一次，使用与同步任务相同的调度间隔。只统计正式策略中处于审批或自动处理的风险单，排除测试节点。

按 `reason` 查看 `risk_flow_anomaly_node_count`（节点数）和 `risk_flow_anomaly_risk_count`（去重风险单数）。同一风险单的两个异常节点计为 2 个节点、1 张风险单。

- `sync_failed` 统计连续至少两次查询 ITSM 或 SOPS 失败的运行中节点。成功同步或重试后重新计数，失败记录从首次失败起保留 24 小时。
- `sync_stale` 统计至少 30 分钟未同步的运行中节点。没有最近同步时间时从节点创建时间算起。
- `flow_pending` 统计最新审批或套餐节点已写入外部终态、风险单仍停留在对应阶段的情况。正常推进中的短暂等待也可能出现，结合连续多次扫描判断是否积压。

各类异常可能重叠，分别查看最新值。扫描完成后没有异常时上报 0，缺少上报时不能判定已恢复。

例如，收到“套餐已完成但风险未关闭”告警后，在本次扫描的时间范围内搜索 Worker 日志 `[RiskFlowAnomaly] reason=flow_pending`。每条日志最多列出 100 对 `risk_id` 和 `node_id`。用这两个 ID 搜索 `[RiskFlowTask]`，查看执行轮次和任务耗时。同一节点持续异常时，每次扫描都会记录。

### 任务投递与执行

[任务追溯](../services/web/risk/observability.py#L198)覆盖风险推进、状态同步、SOPS 回调和两类详情补查。各实例把计数和耗时汇总到共享 Redis，随异常扫描批量上报。直接调用不产生队列样本。上报前会取出并清空本批计数，上报失败时该批数据不会自动补发。

按 `task`、`source`、`phase`、`schedule` 和 `outcome` 分组。对同一组的 `risk_flow_task_count` 求和得到次数，累计 `risk_flow_task_duration_ms` 除以次数得到平均耗时。每个阶段按实际发生时间统计，跨批次任务的投递和完成可能落在不同批次。

- `published` 记录投递次数和投递耗时。`started` 记录启动次数和等待时间。即时任务从投递时算起，延迟任务只计超过计划启动时间的部分。
- `completed` 记录完成次数和执行耗时。`sync_failed` 表示查询失败，`execution_failed` 表示已确认套餐执行失败。
- 排查时按风险单号搜索 `[RiskFlowTask]`，用 `node_id`、`execution_round`、`task_id` 和 `external_id` 关联节点、执行轮次、Celery 任务和外部任务或工单。没有节点的任务只记录已知标识。

### 缺报识别

按调度时间搜索 Worker 的 [`[RiskFlowBatch]` 日志](../services/web/risk/observability.py#L56)，用 `task_id` 关联同一次执行。按 `batch` 筛选阶段耗时（`stage_timing`）、异常存量（`flow_anomaly`）或任务追溯（`flow_task`）。

- **正常空批次**。日志包含 `scan complete` 和 `samples=0`。阶段耗时和任务追溯跳过发送（`report=skipped`），异常存量仍发送三组零值。
- **扫描中断**。搜索 `scan interrupted` 并查看异常堆栈。若缺少本轮日志，检查 Beat 调度、队列积压和 Worker 退出记录。
- **上报失败**。搜索 `report=failed`，对比生成的分组数 `groups` 和接口确认的分组数 `accepted`。若 `report=accepted` 但蓝鲸查不到数据，核对查询时间、维度和数据源。

例如，判断“套餐已完成但风险未推进”是否恢复时，查看本轮 `reason=flow_pending` 的风险单数。只有扫描完整且蓝鲸查到本轮明确的零值才能判定恢复。缺失数据保留为空。

## 3. 仪表盘

阶段耗时看板和告警按策略、统计日、阶段和同步方式分组，每组取最新上报值。查询时间范围需覆盖首次上报和后续补算。

- **阶段趋势**。按策略筛选，按统计日和阶段展示每日 P95、P99 和样本数。总停留与细分耗时有重叠，分别展示。
- **V3 审批耗时缺失**。首次确认后补查工单详情。查询失败、状态滞后或时间缺失时，依次等待 5、15、30 秒重试。工单号或终态冲突时停止。按 `[RiskApproval]`、节点 ID 和工单号排查。
- **审批瓶颈**。对比 `approval_external` 和 `approval_sync`，判断延迟主要来自审批还是结果同步。
- **回调效果**。同一策略下筛选 `stage=sync`，按 `sync_method` 对比回调和轮询的样本数及 P50、P90、P95、P99。

直接展示[已上报的每日分位数](../services/web/risk/observability.py#L96)。各阶段 P95 相加无法得到整单 P95，对每日 P95 再取分位数也无法得到多日原始样本的分位数。

## 4. 告警示例

以 SOPS 轮询同步延迟为例，筛选 `stage=sync`、`sync_method=poll`，按 `strategy_id` 分组。

- **触发**。当日样本数达到最低要求，且 P95 连续多个统计日超过告警线。
- **恢复**。有效样本充足，且 P95 连续多个统计日回落到恢复线以内。

最低样本数、阈值和持续天数由运维结合各策略的历史分布确定。按日上报适合发现持续变慢的策略，无法实时发现正在卡住的单据。缺失数据不能按零秒处理。

## 5. 排查

- **查不到数据**。先核对上报时间范围、统计日期、策略和有效样本，再检查数据源配置、Beat 调度和 `risk` Worker。上报失败最多尝试三次，仍失败时按日志关键字 `[ReportRiskStageTimings]`、日期和策略 ID 定位。
- **同步延迟升高**。先按 `sync_method` 定位。回调检查外部通知送达和消费时间，轮询检查 `sync_auto_result` 调度间隔和队列积压。对照外部结束时间与节点的 `first_confirmed_at` 核实延迟。
- **外部调用慢或失败**。在 APM 中按[ITSM 接口](../api/docs/identity-and-workflow.md#bk_itsm)和 [SOPS 接口](../api/docs/identity-and-workflow.md#bk_sops)路径查看调用耗时和错误。SOPS 查询失败可在日志中按 `[SyncAutoResult] Error` 筛选 `error_type=rate_limited` 或 `error_type=transient`，再核对状态码和超时信息。
