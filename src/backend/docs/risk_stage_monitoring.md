# 风险阶段耗时监控

风险阶段耗时使用蓝鲸监控（BKM）的自定义指标数据源。运维需要确认共享数据源、调度进程和接收端收数情况。首次上线可先观察样本量、覆盖率和在途积压，再根据实际负载设定告警阈值。

## 部署配置

先应用风险模块迁移至 `0079_ticketnode_external_timing`，再启动使用新字段的进程。部署定义中，`beat` 负责调度，`risk-worker` 消费 `risk` 队列。复用现有进程和 Redis 缓存即可。

在 API 模块的部署环境检查以下配置。已有日志导出或 AI 助手自定义指标时，先核对共享数据源，避免更换配置影响其他模块。

| 环境变量 | 配置说明 | 默认值 |
| --- | --- | --- |
| `BKAPP_BK_MONITOR_METRIC_PROXY_URL` | BKM 自定义指标代理的基础地址，应用会拼接 `/v2/push/` 并发送 POST 请求。确认风险 Worker 能访问该地址。 | 空 |
| `BKAPP_LOG_EXPORT_STATUS_DATA_ID` | 共享自定义指标数据源 ID，填写正整数。 | `0` |
| `BKAPP_LOG_EXPORT_STATUS_ACCESS_TOKEN` | 与数据源 ID 配对的令牌，通过部署凭据注入。 | 空 |
| `BKAPP_OTEL_SERVICE_NAME` | 可选，决定指标的 `job` 维度。未配置时按项目服务名规则取值。 | 见[服务名解析](../core/utils/service.py) |

启用 KMS 时，令牌优先使用进程内的解密值，缺失时回退到环境变量。凭据包中的 `tokens.log_export_status.token` 映射到上述令牌。数据源 ID 仍由环境变量提供。配置变更后重新加载相关进程。

在与 `risk-worker` 使用相同配置的运行环境执行以下检查。命令只输出配置是否就绪和服务名，不输出令牌。

```bash
python manage.py shell -c '
from django.conf import settings
from core.utils.service import get_service_name
from services.web.risk.tasks import report_risk_stage_duration
print("proxy_ready", bool(settings.BK_MONITOR_METRIC_PROXY_URL))
print("data_id_ready", settings.LOG_EXPORT_STATUS_DATA_ID > 0)
print("token_ready", bool(settings.LOG_EXPORT_STATUS_ACCESS_TOKEN))
print("job", get_service_name())
print("task", report_risk_stage_duration.name, "queue", report_risk_stage_duration.queue)
'
```

前三项应为 `True`，队列应为 `risk`。ID 为 0 或令牌为空时，公共指标组件会跳过投递。代理地址为空时，投递会报错。检查结果只说明配置已加载，接收端验收见下文。

配置来源见 [Django 设置](../config/default.py)、[KMS 凭据映射](../core/kms.py)、[监控代理](../api/bk_monitor/default.py)、[进程定义](../app_desc.yaml) 和 [风险 Worker](../support-files/supervisor/risk_worker.conf)。

## 调度与统计窗口

- `services.web.risk.tasks.report_risk_stage_duration` 每 10 分钟执行一次。将实际执行时间向下对齐到 10 分钟边界，统计前一个左闭右开窗口。例如 10:20 执行时统计 `[10:10, 10:20)`，10:20 恰好完成的阶段计入下一窗口。指标时间戳为窗口结束时刻的 Unix 毫秒值。
- 完成样本按阶段退出时间归窗，跨窗口的长任务在退出窗口计入一次。历史审批已离开但缺少退出时间时，按首次确认离开的时刻计入缺失样本。在途快照取窗口结束前仍未离开的阶段。
- 统计排除测试节点和缺少首次建单记录的风险单。监控按完成窗口统计，内部漏斗查询按首次建单批次统计。对账时要统一样本范围。
- 上报在 `risk` 队列内同步执行，每批最多 500 条。任务时限和窗口锁共用 `BKAPP_DEFAULT_CACHE_LOCK_TIMEOUT`，默认 3600 秒。调度间隔和窗口长度均为代码中的 10 分钟。异步指标任务的超时和过期配置对本任务无效。
- 每个窗口使用缓存锁和成功标记，已确认的批次在同窗重试时跳过。成功标记无过期时间。任务按执行时刻选择窗口，错过窗口后不会自动补报。

## BKM 查询与面板

在共享自定义指标数据源中查询 `risk_stage_*`，来源 `target` 为 `bk_audit`。先查看实际收到的 `job` 值，再设置筛选。维度以字符串上报。

| 维度 | 取值与用途 |
| --- | --- |
| `strategy_id` | 策略 ID。全局窗口记录为空字符串。 |
| `stage` | `new` 建单、`for_approve` 审批、`dispatch_pending` 待派发、`auto_process` 套餐执行、`await_deal` 待处理。关单是阶段终点。 |
| `metric` | `window` 全局窗口、`duration` 阶段停留、`external_duration` 外部审批或执行、`sync_delay` 外部结束到本地首次完成。 |
| `sync_source` | 仅 `sync_delay` 分组。常见值为 `poll` 轮询、`callback` 回调、`compensation_poll` 补偿轮询、`active` 主动同步、`creation` 创建即完成、`revoke` 撤销、`close` 关单、`governance` 治理、`unknown` 未知。其他指标为空字符串。 |

| 面板 | 筛选与分组 | 指标 |
| --- | --- | --- |
| 任务收数 | `metric=window`，按时间查看原始点 | `risk_stage_applicable_count` 为窗口内结束的阶段次数。每次成功上报均有窗口记录，空窗口为 0。 |
| 阶段瓶颈 | `metric=duration`，按 `strategy_id, stage` 分组 | `risk_stage_p50_seconds`、`risk_stage_p90_seconds`、`risk_stage_p95_seconds`，单位秒。 |
| 同步延迟 | `metric=sync_delay`，按 `strategy_id, stage, sync_source` 分组 | 同上，比较轮询、回调及补偿轮询的延迟。结合 `metric=external_duration` 判断外部任务耗时变化。 |
| 在途积压 | `metric=duration`，按 `strategy_id, stage` 分组 | `risk_stage_in_progress_count` 为在途阶段次数，`risk_stage_max_elapsed_seconds` 为最长有效停留秒数。 |
| 数据质量 | 与耗时面板使用相同维度 | `risk_stage_valid_count`、`risk_stage_missing_count`、`risk_stage_applicable_count` 和 `risk_stage_coverage`。覆盖率为有效数除以适用数，范围 0 至 1。 |

分位数已经按窗口计算，建议按 10 分钟原始点展示。跨窗口或跨策略的分位数需要从原始样本重算，不能直接平均各窗口的 P95。跨窗口覆盖率可用有效数之和除以适用数之和。在途数是快照，查看最新值或趋势。

没有有效样本时，分位数会缺席。适用数为 0 时，覆盖率也会缺席。先看样本量再判断耗时变化。监控不带风险单 ID、套餐 ID 或任务 ID，单据级排查和建单延迟可通过内部 `resource.risk.get_risk_stage_duration.request(risk_id=...)` 查询。

## 上线验收与排障

1. 检查 `beat` 和 `risk-worker` 日志，确认任务按周期触发且由 `risk` 队列消费。等待一个完整窗口，在 BKM 查看 `metric=window` 的最新点。
2. 选一张非测试风险单，记录策略、执行节点和实际阶段退出时间。在对应完成窗口核对 `metric=duration` 的样本量，核对 `metric=sync_delay` 的来源及延迟。只有一个有效样本时，三个分位数相同。
3. 比较改造前后相同策略、相近负载下的延迟和覆盖率。无回调凭证的节点归入 `poll`，回调触发的首次完成归入 `callback`，有凭证但超时未同步的节点由周期任务补查，归入 `compensation_poll`。仅有轮询样本时无法验证回调收益。

| 现象 | 检查顺序 |
| --- | --- |
| 所有指标都没有数据 | 检查配置就绪状态、任务调度和队列消费，再查 `[MonitorMetric] report failed` 日志、代理连通性及数据源授权。核对 BKM 查询时间范围、数据源和 `job`。 |
| 有窗口点，某策略无耗时分位数 | 核对窗口内是否有阶段退出、是否为测试单、是否缺少建单节点。若有效样本数为 0，检查外部起止时间和本地首次完成时间。 |
| 任务成功但接收端缺点 | 上报失败会记录日志并返回空结果，Celery 成功状态不能单独证明收数。排查代理响应和数据源，确认是否已跨过窗口。 |
| 重复上报或同窗重跑无新增点 | 检查共享缓存的窗口成功标记和锁。已确认批次会跳过，缓存丢失或接收端确认丢失可能导致重复。 |

指标定义及调度以[风险阶段监控](../services/web/risk/stage_monitor.py)、[统计口径](../services/web/risk/stage_statistics.py)、[周期任务](../services/web/risk/tasks.py)及[公共上报组件](../core/monitor.py)为准。
