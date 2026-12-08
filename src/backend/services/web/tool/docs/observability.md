# API 工具运维与可观测性

MySQL 保存执行状态和下一次到期时间。Celery Beat 定期派发扫描，扫描任务将到期记录逐条投递给轮询 Worker。Worker 按本次受理取得的上游任务 ID 查询，并在数据库事务中发布终态和附件。浏览器通过[执行详情](frontend_integration.md#历史与详情)读取状态。

## 调度与恢复

| 配置 | 默认值 | 作用 |
| --- | --- | --- |
| `BKAPP_API_TOOL_POLL_SCAN_INTERVAL` | 10 秒 | Beat 扫描周期。扫描锁有效期为三个周期，默认 30 秒。 |
| `BKAPP_API_TOOL_POLL_SCAN_BATCH` | 100 条 | 单轮最多派发的到期 `processing` 记录数。到期 `submitting` 回执按批收敛，派发上限不限制该轮收敛总数。 |
| `BKAPP_API_TOOL_SUBMIT_HTTP_TIMEOUT` | 10 秒 | 异步提交和单步试调请求与读体预算。 |
| `BKAPP_API_TOOL_POLL_HTTP_TIMEOUT` | 30 秒 | 单轮上游 HTTP 时限上限，实际取配置值与任务剩余时间的较小值。 |
| `BKAPP_API_TOOL_POLL_TASK_TIME_LIMIT` | 120 秒 | 单条 Celery 轮询的硬时限配置。执行锁为硬时限加 10 秒，默认 130 秒，覆盖 HTTP、附件转存和终态发布。 |

单附件默认最多 500 MiB，单个 Multipart 响应默认最多 20 个附件，可另带一个 JSON 分片。响应整体上限默认按单附件上限乘以附件数量，加 JSON 上限和 4 MiB 的 Multipart 开销计算，也可通过 `BKAPP_API_TOOL_ATTACHMENT_MAX_RESPONSE_BYTES` 单独调整。大文件逐个转存到 BKRepo，超过内存缓冲的部分使用本地临时文件。大文件是否能在一次轮询内完成还取决于上游传输、临时盘、BKRepo 和任务时限。

扫描锁保护一轮数据库扫描和派发，单执行锁保护一次指定执行。进程异常退出后，新扫描可在短扫描锁到期后接管。若旧 Worker 恰在执行轮询，恢复同一条轮询还受单执行锁、下一次扫描及队列等待影响。Beat 节拍也独立于工具配置的轮询间隔，实际执行时刻取决于到期时间和 Worker 调度。

扫描和单条轮询沿用 Celery 默认早 ACK 与共享默认队列。常规 Worker 消费 `celery,default`，与其他常规任务共用容量。扫描本身和指标投递也可能在默认队列等待。扫描投递成功后保留数据库到期时间。投递失败、早 ACK 后 Worker 中断或重复消息出现时，后续扫描仍可重新派发到期记录。执行锁和数据库状态检查避免重复任务再次发布结果或计入终态。到期仍未取得有效回执的提交收敛为 `submit_unknown`，不补发上游提交。

## BKM 指标和事件

共用监控层为 Metric 和 Event 增加 `job` 维度，取当前服务名。上线时以实际上报值划分环境和服务。指标和事件载荷不带工具、用户、执行或上游任务标识，也不带业务正文。监控异步投递是尽力而为，需通过数据库记录确认单次执行状态。

| Metric | 维度 | 口径 |
| --- | --- | --- |
| `api_tool_scan_heartbeat` | `job`、`status` | 进入锁内扫描且正常完成或异常退出，每轮记 `1`。空扫描也发心跳。锁未取得或进程硬退出可能缺点。 |
| `api_tool_scan_duration_ms` | `job`、`status` | 从进入扫描到派发完成或异常退出的耗时，毫秒。 |
| `api_tool_scan_dispatched_count` | `job`、`status` | 本轮 `apply_async` 调用成功的次数，消费与执行结果另行观察。 |
| `api_tool_scan_dispatch_failed_count` | `job`、`status` | 本轮 `apply_async` 抛出异常的次数。单条投递失败可与扫描 `status=success` 同时出现。 |
| `api_tool_scan_oldest_due_ms` | `job`、`status` | 扫描起点时本批最早到期的 `processing` 记录已逾期的毫秒数。成功扫描中无候选记 `0`。异常扫描的零值可能表示尚未读到候选，积压分析取成功样本。 |
| `api_tool_execution_terminal_count` | `job`、`source`、`execution_mode`、`status` | 状态事务提交后上报的持久执行终态记录数。普通状态变更记 `1`，扫描批量收敛可在一条样本里计多条。 |
| `api_tool_execution_total_duration_ms` | `job`、`source`、`execution_mode`、`status` | 同批终态记录从创建到终态的耗时之和，含等待，单位毫秒。 |

扫描 `status` 为 `success` 或 `failed`。执行终态 `status` 为 `succeeded`、`failed`、`timed_out` 或 `submit_unknown`，`source` 为 `square` 或 `debug`，`execution_mode` 为 `sync` 或 `async`。按相同时间窗和维度计算终态均值 `sum(total_duration_ms) / sum(count)`，分母为零时无均值。批量样本的毫秒数是总和，不能直接当作单条耗时或计算单执行 P95。

只统计成功写入终态的持久记录。事务回滚和重复投递不产生额外样本。单步试调和无持久记录的纯同步 JSON 不在终态指标覆盖范围。同步分页如果生成用于鉴权的文件父记录，该记录仍纳入终态指标。统计广场与完整调试时按 `source` 拆分，判断异步结果时再筛 `execution_mode=async`。

`api_tool_scan_failed` 事件只由扫描中的 `DatabaseError` 触发。事件维度为 `job` 和 `error_code=database_error`，不带原始异常正文。单条派发失败走计数和受控警告。普通轮询问题、业务失败和超时走状态指标与日志。

现有公共 Metric 配置使用 `BKAPP_LOG_EXPORT_STATUS_DATA_ID` 和 `BKAPP_LOG_EXPORT_STATUS_ACCESS_TOKEN`，Event 使用 `BKAPP_ALERT_DATA_ID` 和 `BKAPP_ALERT_ACCESS_TOKEN`。各组 ID 与令牌须属于同一数据源。Metric 上报出口由 `BKAPP_BK_MONITOR_METRIC_PROXY_URL` 配置，联调时确认 Worker 到目标出口的连通性。上报任务沿用公共投递逻辑，监控配置缺失或投递失败不回滚已提交的执行状态。

## 告警初始建议

下表以默认 10 秒扫描周期为起点，阈值与窗口均为待联调的评估参数。先确认健康流量、采集周期、数据延迟、队列和 Worker 指标，再按实际负载调整。策略配置、通知接收方和通知结果以目标环境的实际回读及送达记录为准。

| 信号与切分 | 初始触发条件 | 初始恢复条件与排查 |
| --- | --- | --- |
| 心跳缺失，按 `job` 合计两个扫描 `status` | 可从连续 5 分钟无心跳数据起试。实测采集节拍后校准窗口，确保覆盖扫描锁接管和正常采集延迟。 | 连续 3 个采集周期收到心跳。核对 Beat 的调度、常规 Worker 消费、缓存锁与 BKM 投递。 |
| 扫描异常，按 `job` 且 `status=failed` | 1 分钟内至少 3 个失败样本。`api_tool_scan_failed` 事件按 `job,error_code` 用于定位数据库故障。 | 连续 2 分钟有心跳且无失败样本。核对数据库连通、事务阻塞和扫描日志。 |
| 最老到期延迟，按 `job` 且 `status=success` | 连续 3 分钟 `api_tool_scan_oldest_due_ms` 高于 60 秒。 | 连续 2 分钟低于 30 秒且心跳存在。核对扫描耗时、满批派发频率、共享队列等待及 Worker 容量。 |
| 派发失败，按 `job` 合计两个扫描 `status` | 2 分钟内至少 3 次 `api_tool_scan_dispatch_failed_count`。 | 连续 2 分钟有心跳且失败数为 0。核对 RabbitMQ 连接、队列路由及恢复后的到期记录。 |
| 广场异步长等或提交未知，按 `job`，筛 `source=square,execution_mode=async` | 可从 10 分钟至少 20 条终态，且 `timed_out` 与 `submit_unknown` 合计占比高于 10% 起试。分母为同一范围的全部终态。`failed` 单列观察，`source=debug` 单独看。 | 在样本充足的两个连续 10 分钟窗口内异常占比低于 5%。低样本单独检查真实状态与采集，无样本不判定恢复。 |

同时观察 RabbitMQ 的 ready、unacked 和最老消息等待时间，以及常规 Worker 在线数、重启和任务运行耗时。早 ACK 下 unacked 偏低仍可能出现到期积压。心跳正常且到期延迟上升时，先对照队列等待、派发失败和 Worker 负载。心跳缺失但业务仍收敛时，检查监控投递队列和数据源采集。共享队列的整体积压可能来自其他任务，需与 APITool 的扫描和终态指标交叉核对。

## 联调复验

- 在隔离环境启动真实 Beat、RabbitMQ 和常规 Worker，记录实际队列、工作进程池、ACK 方式和扫描配置。空闲时观察成功心跳及零积压。提交合成任务，确认扫描派发、轮询和同一执行 ID 收敛。
- 在隔离环境模拟派发失败和 Worker 中断，记录下一次成功派发、单执行锁接管及终态的实测时间。分别验证短扫描锁和单执行锁。核对终态只写入一次、附件仍可读、提交未知没有重发。
- 核对 `square` 和 `debug`、同步和异步按维度分开。复验回滚不计终态、批量提交未知的计数与总耗时、普通业务失败无 Event、扫描 `DatabaseError` 的事件字段，以及监控投递失败时业务仍可收敛。
- 回读目标 BKM 数据源、采样、`job` 和告警窗口。按目标环境授权验证告警触发、解除和接收方送达，并保留对应证据。隔离环境的测试结果及替身采集样本分别记录。
