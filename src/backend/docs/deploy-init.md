# 审计发布统一初始化：后端接入契约

## 状态与边界

单租户 PaaS 继续使用原 `app_desc.yaml`。Helm 实例按实际渲染的 `init.mode` 选择入口。默认 `legacy` 沿用原流程，`post-deploy` 在发布过程中通过后置 Job 执行 `deploy_init`。存量实例沿用原初始化方式时，无需因升级单独新增初始化 Job。

一次后置初始化模式 Helm 发布的顺序：

```text
前置 migrate Job（数据库和缓存表；post-deploy 下自动跳过 migration.iamV4Migrate.enabled）
  → API、Puller、Worker 等 Pod 启动，只等迁移
  → Helm 按原生 readiness 等工作负载就绪
  → 后置 init Job：deploy_init → init_fields → APIGW（单租户或 system 执行 sync_apigw --strict；多租户非 system 执行 fetch_apigw_public_key）
```

Chart MR 仅改三处（由 `init.mode: post-deploy` 控制，默认 `legacy` 保持历史行为零变化）：

1. 把现有业务 init Job 的 Helm hook 改成 `post-install,post-upgrade`；数据库和缓存迁移仍在原前置 hook 执行。`post-deploy` 下会自动跳过 `migration.iamV4Migrate.enabled`，避免各租户重复同步共享模型；**纯 IAM V4 首次安装前须先由平台/system 流程完成一次 `iam_v4_migrate --apply`**，否则 `deploy_init` 的内置资产预检会因缺少本地元数据报错。
2. API、Puller、Worker 等 Pod（含 Web）只等迁移 Job：保留 `check-migrate-job`，移除对后置 init 的 `check-init-job`，否则 Pod 与 Job 会互等。发布用 Helm `--wait` 等现有 readiness：API 用 `/ping/`，Web 保留 `/`，Puller 在 `post-deploy` 下新增 TCP readiness（`http` 端口）。**不要用 `/healthz/` 做 readiness**：它会检查 ES 等业务依赖，空库初始化前可能失败，卡住 post hook。不另写探测或控制器。
3. Job 命令改为 `python manage.py deploy_init && python manage.py init_fields`；两步成功后，校验 `BKPAAS_MULTI_TENANT_MODE` 与 Chart `global.enableMultiTenantMode` 一致（冲突直接失败），再按模式分流：单租户或 `system` 租户执行 `python manage.py sync_apigw --strict`（缺发布配置直接非零退出），多租户非 `system` 租户执行 `python manage.py fetch_apigw_public_key`（同步共享网关公钥到本实例 MySQL，避免重复发布共享网关）。

新入口只检查配置、初始化业务资源并等待资源 Pending 结束，不在 Python 内探测 API 或 Puller 回调。V4 业务初始化的等待预算由 `BKAPP_BKBASE_V4_INIT_TIMEOUT_SECONDS` 控制（默认 300 秒）；Helm 外层超时须为工作负载 readiness 和 Hook 预留足够时间。Helm readiness 和 Job 成功不能替代真实租户回调或数据流验收。共享 IAM V4 模型按既有环境级流程单独维护；新入口不发布共享 IAM/APIGW，不创建或改绑 ITSM 默认套餐，不以 SOPS 模板作为发布门槛。

## AI 入口和报告

单租户优先读取数据库 `FeatureToggle` 中的 `ai_capability`，没有记录时读取 `BKAPP_FEATURE_AI_CAPABILITY`（默认 `available`）。修改数据库开关后重新加载页面即可。

多租户只读取 `BKAPP_FEATURE_AI_CAPABILITY`，未配置或值无效时关闭。设为 `available` 开启、`deny` 关闭；`prod` 仅在生产环境开启，`stag` 仅在开发和预发布环境开启。`is_enable_view` 只控制入口显示。

## 系统诊断入口

仅在国内多租户部署的后端环境变量中设置 `BKAPP_FEATURE_SYSTEM_DIAGNOSIS=deny`。其他部署（包括海外多租户）保留默认值 `available`。单租户忽略此开关。该开关不读取数据库覆盖值，不按租户 ID 或域名推断部署区域。

更新配置并重启后端后刷新页面。核对首页接口 `feature_toggle.system_diagnosis` 为 `false`，系统详情不再展示「系统诊断」，旧的诊断 Tab 链接回到系统信息。移除变量或改回 `available` 可恢复入口。此开关不改变诊断报表的权限或后台推送任务。

## 风险通知和审批链接

在 Helm values 的 `saasUrl.bkAudit` 填用户打开审计页面的前端地址，例如 `https://audit.example.com`。Chart 将它注入为 `BKAPP_BK_AUDIT_SAAS_URL`。后端[优先读取该变量](../apps/meta/utils/saas.py)，为空时才使用服务发现。不要填 API、APIGW 或 Puller 地址。

发布后在发送通知的 Worker 中核对该变量。打开新邮件中的风险链接，确认域名正确，登录后进入对应租户的风险详情。已发邮件中的链接不会更新。

## 系统接入的应用创建地址

新装或升级时，逐实例核对「系统全局配置」（`GlobalMetaConfig`）。保留已有的有效地址。缺失时首屏返回空串，点击「去新建」会打开空白页。

1. 在本环境开发者中心打开「创建应用」，复制实际 HTTPS 地址。
2. 选择全局配置（`config_level=global`），归属 Key 填 `global`，配置 Key 填 `v3_system_create_url`。配置值填 JSON 字符串，保留双引号，例如 `"https://bkpaas.example.com/developer-center/app/create"`。
3. 刷新审计页面，核对首屏 `third_party_system.v3_system_create_url`。点击「接入新系统 → 可访问客户端 → 去新建」，确认进入本环境的应用 ID 表单。

回退时恢复原值。若本次首次新增该配置，只删除本次新增的记录。

## 多租户升级核对

1. 前后端配套升级。若 Web 和 API 跨域，在后端 `BKAPP_CORS_ALLOWED_ORIGINS` 和 `BKAPP_CSRF_TRUSTED_ORIGINS` 均加入页面 Origin，例如 `https://audit.example.com`（不带路径或尾斜杠，多个用逗号分隔）。同源无需补。登录后检查页面加载和保存。
2. 核对 [IAM V4、BKBase V4 和 ITSM 授权](api_authorization.md#多租户升级时核对)。自检用租户管理员读取项目第一页结果表；用户态 POST 需在策略编辑页选择项目，核对普通用户可见的表。
3. 启用风险白名单时，配 ITSM V4 门户 ID `BKAPP_ITSM_V4_WORKFLOW_PORTAL_ID`、已发布的白名单流程 Key `BKAPP_RISK_WHITELIST_WORKFLOW_KEY` 和审计网关前缀 `BKAPP_BKAUDIT_CALLBACK_URL_PREFIX`（例如 `https://gateway.example.com/api/bk-audit/prod`）。场景审批仍用 `BKAPP_SCENE_PERMISSION_WORKFLOW_KEY`。
4. 审计网关定义自 `0.0.24` 增加 `POST /risk_whitelist_callback/callback/`。共享网关由发布实例（默认 system）同步一次。已有发布流程覆盖时不用手跑；仅发布 prod 时，在两个回源 Host 已配置的发布实例执行 `BKAPP_BKAUDIT_API_RELEASE_STAGES=prod python manage.py sync_apigw --strict`。其他租户只拉公钥。确认 prod 已发布并给 ITSM 应用授权，再用测试单确认审批回写。
5. 场景和白名单审批回调由审计网关主动授权与 `APIGWPermission` 完成应用认证（多租户同时核对目标租户头），结合逐单 token 与服务端工单详情/日志回查确认结果，不再要求在业务侧额外比对 `BKAPP_BK_ITSM_APP_CODE`（仅用于拼接 ITSM SaaS 地址）。场景审批轮询默认周期为 `*/10`（可用 `BKAPP_SYNC_SCENE_PERMISSION_MINUTE` 调整）。按[授权清单](api_authorization.md#多租户升级时核对)验证真实回调、审批人及生效结果。首次从 ITSM V3 切换到 V4 时，另核对存量套餐的 `ProcessApplication.approve_service_id` 是否已映射到已发布的 V4 `workflow_key`。首装导入只处理流程包。

## 发布后只读自检（独立 Job）

多租户、IAM V4 和 BKBase V4 同时开启时，发布成功后再运行。Job 复用当前租户 API 的镜像、环境变量、数据库和网络配置。不要串进 `deploy_init`、Helm Hook 或发布成功条件。建议设置 `restartPolicy: Never`、`backoffLimit: 0`，避免接口异常时整轮重跑。

```bash
python manage.py deploy_check                                        # 全部检查，结果看 Job 日志
python manage.py deploy_check --scope local                          # 只查本地配置和登记
python manage.py deploy_check --scope external                       # 用本地登记检查三方接口
python manage.py deploy_check --output /reports/deploy-check.jsonl    # 另存逐项报告，使用新文件名
```

- 本地核对默认场景、通知组、采集和事件插件、资产快照、默认策略、存储、网关与审批配置。外部检查只读接口及返回内容，不创建资源、不发起审批、不修复数据。
- 默认或 `--scope local` 时，`local.notification.saas_url` 展示当前进程解析的前端地址和风险链接示例（优先 `BKAPP_BK_AUDIT_SAAS_URL`，其次服务发现）。请确认域名属于本环境，并在发送通知的 Worker 核对生效值。仅供人工确认，不计入通过或异常，不发通知。
- 多租户 V4 规则审计需将 `BKAPP_BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC` 配为本租户在 BKBase 注册的函数名。本地检查还会核对审计系统 Action 与内置资源类型登记。IAM 探测使用本租户已登录活跃用户、审计系统和默认场景，调用只读授权查询及鉴权接口；空授权和正常拒绝均为有效响应，无用户或场景样本则跳过，不代表已验证权限。
- 用户管理：检查租户虚拟管理员；用本租户最近登录且仍启用的用户检查所属部门和直属上级。无样本时这两项标记为 `SKIPPED / NO_TEST_SAMPLE`。多租户人员搜索和无快照操作人的姓名、组织路径由浏览器登录态调用 `bk-user-web`，在页面验收。单租户仍通过审计后端查询，[接口清单](../api/docs/identity-and-workflow.md#user_manage)不变。
- `iam.system` 用实例租户核对审计系统 ID，`iam_callback_token` 用注册租户检查令牌；`paas.app` 按当前应用编码查询并核对返回的 `code`。无需另填样本。普通采集下发状态、个人可见项目和分享列表等需登录页面验证。
- 退出码 `1` 表示有异常或命令执行失败，只影响自检 Job。退出码 `0` 表示未发现异常；跳过、需浏览器验证、不适用和仅本地组包都不代表线上验证通过。
- 排查接口异常时，按检查项查看请求地址、返回码、原因和请求追踪 ID。需要留存报告时，把输出目录挂载到可持久化的卷；报告按内部诊断资料保管。

自检 Job 可复用前端的 `AUDIT_AJAX_URL_PREFIX`（浏览器实际 API 前缀）。未提供时只提示核对，跨域时检查两项 Origin。配置白名单 Key 后自动检查门户、回调和镜像内资源定义，按 Key 查询 ITSM 启用流程。要求开通白名单的环境请给 Job 加 `AUDIT_PROBE_RISK_WHITELIST=1`，以便漏配 Key 时也能报错。自检不发单、不验证线上发布或回调授权。

要补查以下样本，只在自检 Job 中提供已有记录的标识：

| 检查项 | 可选环境变量 |
| --- | --- |
| BKLog 上报凭据是否可取（不输出凭据） | `AUDIT_PROBE_BKLOG_COLLECTOR_ID`，默认从本地 APIPush 采集项选取 |
| ITSM 工单详情、日志 | `AUDIT_PROBE_ITSM_TICKET_ID` |
| SOPS 模板、任务状态、节点数据 | `AUDIT_PROBE_SOPS_BIZ_ID`（默认审计业务）、`AUDIT_PROBE_SOPS_TEMPLATE_ID`（默认从列表选取）、`AUDIT_PROBE_SOPS_TASK_ID`、`AUDIT_PROBE_SOPS_NODE_ID` |
| BKVision 分享配置、用户权限 | `AUDIT_PROBE_VISION_SHARE_UID`、`AUDIT_PROBE_VISION_USERNAME` |

### 可选：开启 APM 链路追踪

在目标租户的 Helm values 配置 `trace`，滚动更新后端即可，不需要重新初始化业务。向蓝鲸监控 APM 管理员获取 OTLP gRPC 地址、端口和 Trace Token。

```yaml
trace:
  enabled: true                  # 默认 false
  serviceName: "bk-audit-lingxi" # 示例；默认 bk-audit，按环境命名
  sampler: "always_on"           # 联调全采样，正式按容量调整
  otlp:
    host: "otel-collector.example.internal" # 换成接入域名，不带协议
    port: 4317                   # 按实际接入端口修改
    token: "<通过受控方式注入>"   # 不提交明文
  instrument:
    dbApi: false                 # 获取请求 trace_id 无需开启数据库埋点
```

Chart 将以上字段映射为 `BKAPP_ENABLE_OTEL_TRACE`、`BKAPP_OTEL_SERVICE_NAME`、`BKAPP_OTEL_SAMPLER`、`BKAPP_OTEL_GRPC_HOST`（模板拼成 `http://host:port`）、`BKAPP_OTEL_BK_DATA_TOKEN` 和 `BKAPP_OTEL_INSTRUMENT_DB_API`。已通过 KMS 的 `telemetry.trace.token` 注入时，核对实际生效来源，不重复配置明文。Trace Token 与审计日志 Token 不同。

验收：登录场景列表，从标准 API 响应复制非空的 `trace_id`，到对应 APM 服务按时间和该 ID 查到同一请求。ID 为空先查 API 进程开关与埋点；有 ID 但查不到再核对采样、接入地址和 Token。该 ID 不是第三方网关的请求编号。

## 调用与严格校验

发布编排在验证镜像已包含该命令后调用统一入口，不区分环境名或地域 profile：

```text
python manage.py deploy_init
```

命令完全按当前已启用的环境变量与能力开关（多租户、BKBase V3/V4、IAM V3/V4、ITSM V3/V4）严格分派校验；缺少必填声明、租户/版本配置冲突或平台明确失败都会非零退出，不回落到旧路径。`BKAPP_INIT_SYSTEM` 缺省不跳过该正式命令；若显式设为 `false`，视为发布配置冲突并失败。

旧入口 `init_system`（不带 `--strict`）保留两项兼容行为：

- 单租户已有 Redis 初始化完成标记时，不再读取 `BKAPP_INIT_REDIS_CONFIG`。新建快照仍需可用的 Redis 资源。
- 默认策略创建或重试失败时记录错误，保留未完成状态，继续后续步骤。ITSM V4 迁移未完成仍会阻断发布。

`deploy_init` 和 `init_system --strict` 不使用上述豁免。严格初始化等待资产或 Flow 时，已就绪的 V3 插件在本轮不再重复停启。

旧环境切换严格初始化时，如果已有默认策略完成标记但未登记 ID，系统会核对当前空间内的「手动新建风险」系统规则、手工事件结果表和默认场景绑定。唯一匹配时只补登记原策略 ID；缺失或冲突时直接报错，请核对原绑定，不要重建策略。

启用 BKBase V4 时，实时和离线计算集群 `BKAPP_BKBASE_V4_STREAM_CLUSTER`、`BKAPP_BKBASE_V4_BATCH_CLUSTER` 及默认/Flow 项目 `BKAPP_BKBASE_V4_NAMESPACE` 均为必填（重复部署也会校验）；如需将数据源/接入资源拆分到独立项目，可按需配置 `BKAPP_BKBASE_V4_DATA_SOURCE_NAMESPACE`（缺省沿用 `BKAPP_BKBASE_V4_NAMESPACE`）。若同时开启多租户，还强制要求 `BKAPP_AUDIT_INSTANCE_TENANT_ID` 有效且与 `BKAPP_BKBASE_V4_TENANT` 一致。各环境需开启哪些能力版本由对应环境的部署配置声明，不在代码里硬编码地域组合。

国内多租户的实时计算集群填写 BKBase 的完整资源引用 `StreamCluster/<租户ID>/<BKBase项目名>/<实时集群名>`；离线计算集群仍填 BKBase 提供的集群 ID，不套用实时格式。新建 Flow 或切换计算类型时，审计直接将对应变量值传给 BKBase，不补齐引用；已有 Flow 不会因修改环境变量自动换集群。

V4 策略 Flow 的启停、重启及配置观察默认按 5 秒轮询，观察预算约 600 秒，可用 `BKAPP_BKBASE_V4_FLOW_OBSERVE_TIMEOUT_SECONDS` 调整。预算按轮询次数计算，不含队列及请求耗时；超时表示结果未确认，应先核实 Flow 状态再决定是否重试。该配置不影响其他资源的等待预算或 V3。

所有正式配置仍由部署配置/密钥管理提供，不放进命令行参数。Chart 中业务 Pod 和 Job 共用的环境变量填在目标租户 values 的顶层 `extraEnvVars`，不要只填 `api.extraEnvVars`；发布前渲染确认两个 Job 都拿到所需变量和实例租户 ID。至少要有：

- 每个部署空间的 `BKAPP_INIT_STRATEGY_STORAGE_CONFIG` 中，Kafka 与 HDFS 写端都声明 `cluster_id`；BKBase V4 还必须带与租户、namespace 和 kind 匹配的正式 Ref。Kafka 消费端连接参数由 `BKAPP_INIT_KAFKA_CONFIG` 独立提供。
- `BKAPP_INIT_ES_CONFIG`、`BKAPP_INIT_DORIS_CONFIG` 和 `BKAPP_ASSET_RT_STORAGE_CLUSTER` 等当前版本所需存储声明。V4 的 `BKAPP_INIT_BKBASE_V4_CONFIG` 为正式 Ref/Flow 配置来源；事件 Doris 首装数据库优先复用已确认 Doris Ref 在 `doris_databases` 中的配置，不要求人工填写物理表名。
- Redis 按实际版本和快照状态处理：V3 保持原有声明校验；已有同租户、同项目的 V4 IAM 快照登记继续使用原 Redis；只有实际新建的类型才需要显式 Redis Ref，或复用本审计空间唯一且已登记的同租户 Redis 候选（允许该 Redis 位于同租户的其他 BKBase 项目）。
- ITSM V4 启用不要求 `BKAPP_INIT_ITSM_APPROVAL_CONFIG`、审批套餐 UUID、SOPS 模板 ID 或 workflow key；严格初始化不创建/绑定默认套餐。首装[迁移包导入](#itsm-v4-首装迁移包导入)由独立开关控制，不属于这些配置声明。已存在的套餐及 ITSM/SOPS 运行时行为保持原样。仅在环境实际启用对应工单审批或 SOPS 处置动作时，才需在放量前现场验收远端流程、SOPS 执行及真实审批回写；init 不试单。

以下 JSON 仅展示 Kafka/HDFS 写端的最小结构，值均为占位符，不能直接用于环境：

```json
{
  "default": {
    "kafka": {
      "cluster_id": "<audit-kafka-cluster>",
      "ref": {"kind": "Kafka", "tenant": "<tenant>", "namespace": "<clusters-namespace>", "name": "<kafka-resource>"}
    },
    "hdfs": {
      "cluster_id": "<audit-hdfs-cluster>",
      "ref": {"kind": "Hdfs", "tenant": "<tenant>", "namespace": "<clusters-namespace>", "name": "<hdfs-resource>"}
    }
  }
}
```

Doris 首装示例（`BKAPP_INIT_BKBASE_V4_CONFIG` 的片段）。`storage_refs.doris` 的键是 **BKBase 集群 ID**；`doris_databases` 的键是 Doris Ref 的 **`name`**。库名由 BKBase / 存储负责人提供，物理表名由审计生成。已有入库绑定不追填或换绑。

```json
{
  "default": {
    "storage_refs": {
      "doris": {
        "doris-cluster-01": {"kind": "Doris", "tenant": "demo", "namespace": "example_project", "name": "audit-doris"}
      }
    },
    "flow_config": {"doris_databases": {"audit-doris": "audit_db"}}
  }
}
```

普通日志插件的 BKBase V4 Doris 副本首次创建可通过 `BKAPP_LOG_DORIS_EXPIRES` 声明保留期，例如 `365d`。变量默认空值（未设置或显式为空）时，创建请求不发送 `expire`，由平台采用默认值；该配置只影响新建的普通日志 Doris 副本，不改写已有副本保留期，也不会在未配置 Doris 副本时创建副本。BKBase V3 与事件 Doris 沿用原有逻辑。

### BKBase V4 默认插件 DataID 临时续跑

这两个变量只由支持此能力的 `deploy_init` 在 BKBase V4 finalize 阶段读取。旧镜像、V3 和 `init_system --strict` 不读取。它们用于绑定 BKLog 已同步的数据源，不会新建 DataSource 或 DataId。

| 默认插件 | 临时环境变量 |
| --- | --- |
| 普通采集 | `BKAPP_INIT_BKBASE_V4_COLLECTOR_DATA_ID` |
| 事件 | `BKAPP_INIT_BKBASE_V4_EVENT_DATA_ID` |

仅当按原插件英文名发现 **0 个**候选时，部署失败摘要才会建议设置对应变量。多候选、权限错误、网络错误和其他平台错误继续报告原失败，不提示用 DataID 绕过。每个值必须是 ASCII 正十进制整数。由 BKLog 确认插件与 DataID 的配对后再填；不能交换两个插件的 ID，也不能让两项相同。

首次不填时，`deploy_init` 仍先登记普通采集和事件插件，再沿原规则按插件英文名查找。BKLog 确认同步完成后，在该租户的部署环境变量中填入对应的 DataID，再重跑同一 `deploy_init`。已有插件登记会复用。

填了 DataID 后，初始化只在当前租户内按数字 ID 查找 DataSource。项目优先级为：审计数据源项目 `BKAPP_BKBASE_V4_DATA_SOURCE_NAMESPACE`（未配置则沿用 Flow 项目）→ 审计 Flow 项目 `BKAPP_BKBASE_V4_NAMESPACE` → `bklog` → `BKAPP_BKBASE_V4_API_PUSH_SOURCE_PROJECTS` 按逗号追加的项目。候选项目按此顺序去重。某个项目的列表接口报错，不妨碍其他项目命中；如果没有任何命中，则报告查询错误或未找到。多个项目命中时，按上述顺序取首个命中项目；该项目有多条候选就报歧义，不换项目。

选中候选后，按正式 Ref 回读 DataSource 和 DataId，核对租户、实际引用、数字 ID 和来源业务。DataSource 的 `raw_data_id` 标签支持正整数和十进制字符串。首次绑定时，经过身份核对的资源若返回 `Pending` 或 `Reconciling`，复用本轮 `BKAPP_BKBASE_V4_INIT_TIMEOUT_SECONDS` 等待预算；超时退出，不回退到按名称查找。回读错误或身份冲突直接失败。同一 ID 已绑定时由原 ETL 路径回读，不改写；ID 不同、引用不完整或两个插件冲突时不自动换绑。

放量前应在隔离租户用已确认的两组配对验证：首轮无配置能完成插件登记并给出准确变量提示；补配后重跑仍使用同一插件登记 ID，只绑定各自 DataID，随后 Clean/入库按原链路完成。首次绑定已保存且 Clean/入库确认后，当前租户也可移除这两个变量；下次重跑会直接读取已保存引用。此仓库回归不等于 BKBase 现场验证或 Chart 已接线。BKLog 自动回传稳定插件标识后，新部署可取消手工配置；届时再评估删除兼容代码。

如需只看配置，设置 `BKAPP_INIT_SYSTEM=true` 后执行 `python manage.py init_system --strict --check-only`，不读库、不访问平台；显式按空库检查时再加 `--first-install`。这两个参数只属于 `init_system --strict`，不是 `deploy_init` 参数。

## ITSM V4 首装迁移包导入

适用于多租户、单租户的**新环境首装**；V3 存量数据迁移环境不需要开启。启用前按[初始化接口授权要求](../api/docs/identity-and-workflow.md#初始化导入接口与授权)申请 `system_migrate` 上传权限和 `system_workflow_list` 查询权限，并核对[内置流程模板](../support-files/migrate_files/README.md)。

| 环境变量 | 默认值 | 作用 |
| --- | --- | --- |
| `BKAPP_ENABLE_ITSM_V4` | `False` | 部署级 ITSM 版本开关，仅 `True` 走 V4 接口契约；单租户和多租户均可显式启用 |
| `BKAPP_ENABLE_ITSM_V4_MIGRATE` | `False` | 首装导入开关，仅 `True` 才上传迁移包；前一开关关闭时无效 |
| `ITSM_V4_MIGRATE_FILE_PATH` | `support-files/migrate_files` | 迁移包：单个 JSON 文件路径，或仅含一份 JSON 的目录；相对路径按 `BASE_DIR` 解析，绝对路径按配置原值使用 |
| `ITSM_V4_APPROVER` | `admin` | 固定审批节点的审批人；环境变量用英文逗号分隔字符串，例如 `alice,bob`，不加空格、不填 JSON 列表 |

配置示例：

```dotenv
BKAPP_ENABLE_ITSM_V4=True
BKAPP_ENABLE_ITSM_V4_MIGRATE=True
ITSM_V4_MIGRATE_FILE_PATH=support-files/migrate_files
ITSM_V4_APPROVER=alice,bob
```

`ITSM_V4_APPROVER` 由 `os.getenv` 读取，字符串分支按英文逗号拆分；`alice, bob` 会把空格带到第二个人名上，JSON 列表也不会被解析成列表。两个开关只把 `true/1/yes/on`（忽略大小写和首尾空格）识别为开启。目录下 `*.json` 必须恰好一份，其他文件忽略；文件缺失或多份 JSON 时不会调用网关。

执行时机：`init.mode: post-deploy` 的后置 init Job 中，`deploy_init` 在严格初始化 finalize 的资源就绪等待之后调用 `SystemInitHandler.init_itsm_v4()`；旧入口 `python manage.py init_system` 在 `init_global_meta_config` 之后、初始化结束前调用同一方法。方法依次检查 `BKAPP_ENABLE_ITSM_V4`、`BKAPP_ENABLE_ITSM_V4_MIGRATE` 和 `GlobalMetaConfig` 完成标记 `init_itsm_v4_migrate_finished_check`：开关关闭时保留原有 ITSM 契约、不视为失败；开关都启用时，**命中本地完成标记才跳过上传**（不上传、不写标记）。无标记时先改写临时副本并调用 `system_migrate` 上传，只有遇到 `APIRequestError` 后才核对远端流程，不会用远端核对代替上传。

导入时 `patch_migrate_data` 在临时目录生成副本，只改写 `workflows[].version.activities[].meta.processors`：带 `approver` 数组表单字段的流程改为 `DATA_TABLE[approver]` 取值规则（审批人来自建单的 `form_data["approver"]`），其余用 `ITSM_V4_APPROVER`。仓库内原文件不变，`portal_id` 保持 `DEFAULT`，不受 `BKAPP_ITSM_V4_WORKFLOW_PORTAL_ID` 影响。随后用 multipart `file` 调用 `api.bk_itsm_v4.system_migrate`，只有 `data.message == "ok"` 算导入成功，成功后写完成标记。

重复部署：完成标记按实例保存于本租户 `GlobalMetaConfig`，命中后日志打印 `[InitItsmV4] Already Finished, Skip`，后续部署不再上传，也不会因为模板文件或 `ITSM_V4_APPROVER` 变化而重新导入或改写远端流程。已导入过的 V4 升级和 V3 存量迁移保持 `BKAPP_ENABLE_ITSM_V4_MIGRATE=False`；要更新已有环境的流程须走 ITSM 侧流程维护，不要用清除标记或删登记的方式强制重导。

失败与重试：找不到唯一文件、`message` 不是 `ok`，或 `APIRequestError` 后远端流程核对未通过，`init_itsm_v4()` 都返回未完成；`deploy_init` 在 finalize 抛 `CommandError`，`init_system` 抛「禁止发布」，均以非零退出阻断本轮发布（不适用[旧入口默认策略失败继续](#调用与严格校验)的豁免）。完成标记不写，排查后重跑同一 Helm 发布或同一命令即可续跑，无需手拼阶段命令。

仅当上传抛出 `APIRequestError` 时，才用 `system_workflow_list(system_id=模板 system.code, page=1, page_size=200, is_enable=True)` 核对目标系统下已启用流程是否覆盖模板全部 `workflows[].workflow.name`；全部命中视为远端已导入，写完成标记并放行（典型触发是「表单模型名称不唯一」等重复导入报错）。流程未启用、属于其他系统、只部分命中或核对接口失败，仍保持失败。排查看初始化日志的 `导入失败:`、`核对流程失败:`、`[InitItsmV4]` 与网关 `err.data`，先核对 API 授权、模板文件和审批人配置；`deploy_check --scope local` 只核对本地审批配置，不验证远端流程是否已导入。

## 谁负责、在哪里配置、失败与续跑

| 责任 | 配置/动作位置 | 缺失或不一致时 | 重跑方式 |
| --- | --- | --- | --- |
| Helm | 前置迁移、工作负载启动、现有业务 Job 按 `init.mode: post-deploy` 改为后置；单租户/system 跑 `sync_apigw --strict`，多租户非 system 跑 `fetch_apigw_public_key` | Pod 不等后置业务 Job；初始化超时或失败算本次发布失败 | 修复本租户配置或平台依赖后重跑同一 Helm 发布，不手拼阶段命令 |
| 环境配置负责人 | PaaS/部署声明与密钥配置；按部署空间与已启用能力填写 Kafka/HDFS、存储、V4 Ref 与计算集群 | 预检给出变量及字段位置并非零退出，不输出凭据；校验在业务初始化写入前完成 | 修正同一租户配置后重跑同一 Helm 发布；已有一致登记会复用，冲突不自动覆盖 |
| 审计初始化 | 本租户现有 Helm Job 调用 `deploy_init`，统一检查配置、初始化资源并按原登记续跑 | 明确错误、业务资源等待超时或配置错误均非零退出 | 重跑同一命令，由初始化按资源状态续跑；不要手动删除登记或更换 Ref |
| ITSM V4 首装导入 | 目标租户 values 配 `BKAPP_ENABLE_ITSM_V4_MIGRATE`、`ITSM_V4_APPROVER`，镜像带[内置模板](../support-files/migrate_files/README.md)；网关侧核对 `system_migrate`、`system_workflow_list` | 未导入或远端核对不通过阻断发布，完成标记不写 | 修复授权、模板或审批人后重跑同一 Helm 发布；命中完成标记才跳过上传，无标记先上传、仅 `APIRequestError` 后核对远端已启用流程，核对通过则写标记放行 |
| 运维验收 | 隔离环境及放量前现场验收 | 本地单测不等于 Chart 已接线或平台真实可用 | 验证空库 Doris、原 Ref 失败恢复、API/Puller 回调（及实际启用审批时的 ITSM 审批回写）后，再按发布流程放量 |

验收时核对目标版本渲染出的 Hook 和实际执行日志，确保旧业务 init 和后置入口只执行其一。后置模式分别保留业务初始化、字段刷新、网关步骤和 Job `Complete` 回执。运行期验收另行记录。
