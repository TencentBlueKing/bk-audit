# API 工具运维与可观测性

MySQL 保存执行状态和下一次到期时间。Celery Beat 定期派发扫描，扫描任务将到期记录逐条投递给轮询 Worker。Worker 按本次受理取得的上游任务 ID 查询，并在数据库事务中发布终态和附件。浏览器通过[执行详情](frontend_integration.md#历史与详情)读取状态。

## 调度与恢复

多租户按实例部署。上线前确认同一实例的 Web、Beat 和 Worker 使用同一套数据库、Redis 和 RabbitMQ vhost，并与其他租户隔离。轮询消息只携带执行主键，实例间共用队列可能导致其他实例的 Worker 消费消息，混用 Redis 也会让扫描锁相互阻塞。

| 配置 | 默认值 | 作用 |
| --- | --- | --- |
| `BKAPP_API_TOOL_PREVIEW_CONTENT_TYPES` | `text/markdown,text/html,text/plain,application/json,image/png,image/jpeg,image/gif,image/webp` | 逗号分隔的 MIME 类型列表，覆盖默认值，忽略大小写和首尾空格。显式留空关闭全部预览。仅配置前端可渲染且允许浏览器内联打开的类型。 |
| `BKAPP_API_TOOL_HTTP_MAX_JSON_BYTES` | 16 MiB | 普通 JSON 和 Multipart 内联 JSON 的读取上限。超限时不解析部分结果。 |
| `BKAPP_API_TOOL_EXCHANGE_MAX_BYTES` | 1 MiB | 每次调用排查副本的请求与响应正文合计预算。优先保留响应，超限省略正文，业务结果独立处理。 |
| `BKAPP_API_TOOL_EXECUTE_DEFAULT_TIMEOUT` | 120 秒 | 同步执行和完整同步调试的上游 HTTP 请求与读体预算。 |
| `BKAPP_API_TOOL_POLL_SCAN_INTERVAL` | 10 秒 | Beat 扫描周期。Redis 降重键默认保留 9 秒，数据库派发租约最长 30 秒。 |
| `BKAPP_API_TOOL_POLL_SCAN_BATCH` | 100 条 | 单轮派发的候选上限，也是遗留回执与到期执行单次事务的条数上限。 |
| `BKAPP_API_TOOL_SUBMIT_HTTP_TIMEOUT` | 10 秒 | 异步提交和单步试调请求与读体预算。 |
| `BKAPP_API_TOOL_POLL_HTTP_TIMEOUT` | 30 秒 | 单轮上游 HTTP 时限上限，须小于轮询硬时限，实际取配置值与任务剩余时间的较小值。 |
| `BKAPP_API_TOOL_POLL_TASK_TIME_LIMIT` | 120 秒 | 单条 Celery 轮询的硬时限配置。执行锁为硬时限加 10 秒，默认 130 秒，覆盖 HTTP、附件转存和终态发布。 |
| `BKAPP_API_TOOL_POLL_TASK_SOFT_TIME_LIMIT` | 100 秒 | 单条轮询进入清理前的预算，默认比硬时限少 20 秒，最少 1 秒。配置须满足 `0 < soft < hard`。 |
| `BKAPP_API_TOOL_ATTACHMENT_DOWNLOAD_TIMEOUT` | 120 秒 | 已授权附件从 BKRepo 请求到完整缓冲的读取时限。 |
| `BKAPP_API_TOOL_ATTACHMENT_CONCURRENCY` | 4 | 各进程分别允许同时处理的上游文件响应和已授权下载数。 |
| `BKAPP_API_TOOL_CANDIDATE_QUERY_TIMEOUT` | 10 秒 | 共享候选的 Debug Query HTTP 连接与读取预算。 |

单附件默认最多 500 MiB，单个 Multipart 响应默认最多 20 个附件，可另带一个 JSON 分片。响应整体上限默认按单附件上限乘以附件数量，加 JSON 上限和 4 MiB 的 Multipart 开销计算，也可通过 `BKAPP_API_TOOL_ATTACHMENT_MAX_RESPONSE_BYTES` 单独调整。大文件逐个转存到 BKRepo，超过内存缓冲的部分使用本地临时文件。大文件是否能在一次轮询内完成还取决于上游传输、临时盘、BKRepo 和任务时限。

候选服务完整返回 BKBase 响应中的候选。实际传输体积、耗时和上游行限制需通过目标数据源实测。

Redis 降重键到期后自动释放。缓存故障时扫描仍使用 MySQL 原到期时间和状态领取租约。异常投递只回退仍匹配当前租约的记录。Worker 收到仅含执行主键的消息后可立即认领新租约，旧 Worker 在滚动升级中可能跳过提前到达的消息，租约失效后可重派。单执行锁仍限制同一条轮询的并发。

扫描和单条轮询沿用 Celery 默认早 ACK 与共享默认队列。常规 Worker 消费 `celery,default`，扫描本身和指标投递也可能排队。遗留提交在到期后按批收敛为 `submit_unknown`。达到总截止时间仍在处理的记录收敛为 `timed_out`，排队消息由 Worker 检查状态后退出。每次重派仍查询第一次提交返回的上游任务 ID。

## 单次执行排障

在执行详情的 `upstream_response` 中查看首次调用和最后一次轮询。使用执行 ID 在后台执行记录中查看请求参数，认证头、URL 内联查询串和轮询实际地址不展示。加密轮询快照只供 Worker 使用。排查副本仅保留 JSON 正文，文件通过原有附件权限链路读取。调大 JSON 读取上限前应核对 Web、Worker 并发内存和数据库写入容量。

用 `execution_id` 回读执行详情，并按失败请求的 `trace_id` 或 `request_id` 检索应用日志。同步执行异常搜索 `API tool sync failed`，异步提交回执异常搜索 `API tool submit receipt unavailable`。日志正文包含 `execution_uid`、`stage`、`error_type` 和 `upstream_http_status`，凭据、请求参数和异常正文留在日志之外。

- `stage=request` 表示上游请求尚未返回可用响应。`upstream_http_status=-` 表示应用尚未取得上游 HTTP 状态。
- `stage=response` 表示已取得上游 HTTP 状态。结合执行详情的失败信息和附件转存日志区分读体、解析及转存等后续原因。
- `stage=receipt` 表示异步提交已读取响应，异常发生在提取受理字段或保存前生成轮询快照的过程中。

## 附件缓冲与对账

同步执行从父记录创建起，超过 HTTP 超时加 10 分钟仍为 `processing` 时，扫描将其标为 `timed_out`。旧记录缺少截止时间时按创建时间推算。该状态只说明本地未能及时完成，无法判断上游是否成功。扫描不重发请求，也不派发同步轮询。排查时筛选 `execution_mode=sync`，检查 Web 进程退出及附件转存耗时。

轮询在软时限触发时停止本轮操作并清理未登记对象。prefork 使用 Celery 软时限，gevent Worker 使用协作式定时器。gevent 的读体定时器可以打断等待凑满分块的网络读取。线程模式在 HTTP 块返回及 EOF 时检查绝对截止时间，并由 Requests 的 socket 空闲超时约束单次等待。持续滴流可能在线程模式晚于截止时间才交出一个块。

每个上游文件响应逐个转存附件，同一时间保留一个分片缓冲。已授权下载先完整校验长度，再生成 HTTP 文件响应，响应关闭才释放该下载名额。按默认单文件上限估算，同一进程同时用满双向名额时，临时盘应为文件缓冲预留约 4 GiB，再按实际 Web 与 Worker 进程数折算。容量估算仍需在目标环境核对并发、临时盘、BKRepo 吞吐和 120 秒硬时限。

每组上传在首次写入前重新确认 BKRepo 仓库为私有，对账开始前也重新确认一次。这样仓库权限变化能在下一组上传或对账时生效。

从 Django shell 调用以下只读对账入口。选择早于当前在途操作的时间阈值，报告仅包括专用前缀下可确认最后修改时间和大小的未登记对象。已登记附件与仍在途执行的对象会保留，包括软删执行和执行关联为空的附件行。

```python
from datetime import timedelta

from django.utils import timezone

from services.web.tool.attachments import reconcile_attachment_orphans

for orphan in reconcile_attachment_orphans(older_than=timezone.now() - timedelta(days=1)):
    print(orphan.storage_key, orphan.last_modified, orphan.size_bytes)
```

## BKM 指标和事件

共用监控层为 Metric 和 Event 增加 `job` 维度，取当前服务名，默认值为 `bk-audit`。配置告警前先按环境核对接收端的数据源和实际 `job`。多个环境共用数据源时，确认其 `BKAPP_OTEL_SERVICE_NAME` 可区分，并核对已有看板和告警的筛选条件。指标和事件载荷不带工具、用户、执行或上游任务标识，也不带业务正文。监控异步投递是尽力而为，需通过数据库记录确认单次执行状态。

| Metric | 维度 | 口径 |
| --- | --- | --- |
| `api_tool_scan_heartbeat` | `job`、`status` | 进入锁内扫描且正常完成或异常退出，每轮记 `1`。空扫描也发心跳。锁未取得或进程硬退出可能缺点。 |
| `api_tool_scan_duration_ms` | `job`、`status` | 从进入扫描到派发完成或异常退出的耗时，毫秒。 |
| `api_tool_scan_dispatched_count` | `job`、`status` | 本轮 `apply_async` 调用成功的次数，消费与执行结果另行观察。 |
| `api_tool_scan_dispatch_failed_count` | `job`、`status` | 本轮 `apply_async` 抛出异常的次数。单条投递失败可与扫描 `status=success` 同时出现。 |
| `api_tool_scan_oldest_due_ms` | `job`、`status` | 扫描起点时本批最早到期的 `processing` 记录已逾期的毫秒数。成功扫描中无候选记 `0`。异常扫描的零值可能表示尚未读到候选，积压分析取成功样本。 |
| `api_tool_execution_terminal_count` | `job`、`source`、`execution_mode`、`status` | 状态事务提交后上报的持久执行终态记录数。普通状态变更记 `1`，扫描批量收敛可在一条样本里计多条。 |
| `api_tool_execution_total_duration_ms` | `job`、`source`、`execution_mode`、`status` | 同批终态记录从创建到终态的耗时之和，含等待，单位毫秒。 |
| `api_tool_stage_count` | `job`、`stage`、`outcome` | 轮询结果、快照读取故障和附件转存故障按固定阶段与有限结果计数。 |

扫描 `status` 为 `success` 或 `failed`。执行终态 `status` 为 `succeeded`、`failed`、`timed_out` 或 `submit_unknown`，`source` 为 `square` 或 `debug`，`execution_mode` 为 `sync` 或 `async`。按相同时间窗和维度计算终态均值 `sum(total_duration_ms) / sum(count)`，分母为零时无均值。批量样本的毫秒数是总和，不能直接当作单条耗时或计算单执行 P95。

只统计成功写入终态的持久记录。事务回滚和重复投递不产生额外样本。单步试调和无持久记录的纯同步 JSON 不在终态指标覆盖范围。同步分页如果生成用于鉴权的文件父记录，该记录仍纳入终态指标。统计广场与完整调试时按 `source` 拆分，判断异步结果时再筛 `execution_mode=async`。

`api_tool_scan_failed` 事件只由扫描中的 `DatabaseError` 触发。事件维度为 `job` 和 `error_code=database_error`，不带原始异常正文。单条派发失败走计数和受控警告。普通轮询问题、业务失败和超时走状态指标与日志。阶段指标的 `stage` 为 `poll_outcome`、`snapshot_error` 或 `attachment_error`。附件故障按转存尝试计数。

### 单次轮询与执行终态

筛选 `stage=poll_outcome`，按 `outcome` 分组求窗口内的样本之和。一次轮询在成功写入下一次查询时间或终态后计一次。重复投递未推进状态、事务回滚、请求前已到期以及扫描直接收敛均不计入。该指标反映已落库的轮询结果，不能用来精确核算 HTTP 请求量。

| 结果 | 含义 |
|---|---|
| `processing`、`succeeded` | 正常等待、成功完成 |
| `failed`、`protocol_error`、`timed_out` | 明确失败、协议错误、发起请求后到达截止时间 |
| `retryable_upstream_error`、`transport_interrupted`、`result_interrupted`、`task_soft_timeout` | 上游临时异常、网络中断、读取中断、Worker 软超时，已安排下次轮询 |

轮询日志 `API tool poll remains pending` 记录执行 ID、结果分类和本轮收到的 `upstream_http_status`。其中 `processing` 表示收到非终态状态，`retryable_upstream_error` 包括未匹配明确失败状态的非 2xx、网关空响应等。网络中断可能没有状态码。收到 502 后恢复时，先计一次临时异常，后续成功再计一次成功，执行终态只计成功。按阶段告警可提前发现持续的鉴权或网关故障。

排查超时时检查详情的 `upstream_response.poll`，该字段只保留最近一次查询。若上游仅返回 HTTP 500 和错误信息，未按配置返回失败状态，平台会持续查询至原截止时间。明确命中失败状态时即使 HTTP 为 500 也立即结束，不再派发。

临时异常率用最后一行四类次数之和除以同窗口全部轮询结果次数。分母为零时不计算。调试与正式执行共用阶段指标。超时告警取 `api_tool_execution_terminal_count` 的 `status=timed_out`，覆盖扫描和单任务两个入口，勿与阶段次数相加。

每次正常等待或成功完成额外异步投递一条监控消息，无额外业务库查询。按 10 秒间隔、100 个持续轮询任务估算，平均增加约 10 条消息/秒，集中派发时可能出现突发流量。关注监控队列等待时间、Worker 负载与指标采集延迟。

轮询失败写入终态后记录 `API tool poll failed`，通过 `execution_uid` 关联执行记录。检查 `api_tool_stage`、`outcome` 及可用的 `error_type`、`upstream_http_status`。不记录三方请求正文、响应正文或异常原文。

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
