# 审计发布统一初始化：后端接入契约

## 状态与边界

后端提供正式命令 `deploy_init`，默认即严格校验；不需要 `--strict`。这是供发布编排调用的接口，不是运维每次部署后手工执行的步骤。当前仓库没有改 Chart、`app_desc.yaml` 或发布控制器，因此镜像和编排完成验证并接线前，不能宣称正式部署已自动使用该入口。

一次租户发布应由现有发布控制入口安排一个初始化执行者，并在同一次发布结果中等待该执行者退出：

```text
迁移 / system 级 IAM V4 模型与 APIGW 发布
              ↓
启动本次租户服务、API、Puller 和所需 Worker
              ↓
发布控制器独立确认当前 API/Puller 已启动、回调路由可达且 Worker 可支撑回调
              ↓
唯一执行者自动调用 deploy_init → 退出码 0 才继续发布；非 0 阻断发布
```

启动前的 pre-install Job 不能依赖本次 Release 尚未启动的 Pod。接入新入口时，目标环境必须移除 API、Puller 及相关 Worker 对旧业务 init Job 完成结果的 `check-init-job` 等待，仅保留迁移依赖；否则发布会等待一个必须等 API/Puller 可用后才能执行的初始化，形成循环依赖。发布编排需在服务启动后用独立于旧 init Job 的证据确认回调路由可达和 Worker 就绪。`/ping/` 只用于探活，不能替代回调可达性检查。该依赖判断由发布编排统一完成，不能复制进每个 API/Puller 副本、`postStart` 或 Web 启动钩子，也不要再加一个必跑初始化 Job。

将旧 hook 接入新流程时，只替换旧 `init_system` 的业务初始化职责；迁移等待继续保留。`init_fields` 会重置内置字段 marker 以强制刷新，`sync_apigw` 仍由原发布职责维护，不能因替换业务 init 而整段删除。新入口本身不发布共享 IAM/APIGW，也不将 ITSM 套餐或 SOPS 流程作为部署前置条件；ITSM/SOPS 仍按运行时用户选择的套餐使用，不创建或改绑默认套餐。

## 调用与严格校验

发布编排在验证镜像已包含该命令后调用以下契约。`--profile` 由发布配置选择，不由运维临时拼写：

```text
python manage.py deploy_init
python manage.py deploy_init --profile domestic-v4
```

通用入口按当前已配置的多租户、BKBase V3/V4、IAM V3/V4 和 ITSM V3/V4 组合严格分派；缺少必填声明、版本配置冲突或平台明确失败都会非零退出，不回落到旧路径。`BKAPP_INIT_SYSTEM` 缺省不跳过该正式命令；若显式设为 `false`，视为发布配置冲突并失败。旧 `init_system` 命令及未接入环境的历史行为保持原样。

`--profile domestic-v4` 适用于国内多租户 V4 发布，要求 BKBase V4、IAM V4、ITSM V4、有效的实例租户绑定及匹配的 BKBase tenant/namespace；实时和离线计算集群 `BKAPP_BKBASE_V4_STREAM_CLUSTER`、`BKAPP_BKBASE_V4_BATCH_CLUSTER` 均为必填，重复部署也会校验。选 profile 不能代替实际环境配置。

所有正式配置仍由部署配置/密钥管理提供，不放进命令行参数。至少要有：

- 每个部署空间的 `BKAPP_INIT_STRATEGY_STORAGE_CONFIG` 中，Kafka 与 HDFS 写端都声明 `cluster_id`；BKBase V4 还必须带与租户、namespace 和 kind 匹配的正式 Ref。Kafka 消费端连接参数由 `BKAPP_INIT_KAFKA_CONFIG` 独立提供。
- `BKAPP_INIT_ES_CONFIG`、`BKAPP_INIT_DORIS_CONFIG` 和 `BKAPP_ASSET_RT_STORAGE_CLUSTER` 等当前版本所需存储声明。V4 的 `BKAPP_INIT_BKBASE_V4_CONFIG` 为正式 Ref/Flow 配置来源；事件 Doris 首装数据库优先复用已确认 Doris Ref 在 `doris_databases` 中的配置，不要求人工填写物理表名。
- Redis 按实际版本和快照状态处理：V3 保持原有声明校验；已有同租户、同项目的 V4 IAM 快照登记继续使用原 Redis；只有实际新建的类型才需要显式 Redis Ref 或唯一的本地 Redis 候选。显式 `--check-only --first-install` 按空库做静态检查，普通 `--check-only` 不读数据库或平台。
- ITSM V4 启用不要求 `BKAPP_INIT_ITSM_APPROVAL_CONFIG`、审批套餐 UUID、SOPS 模板 ID 或 workflow key；严格初始化不创建/绑定默认套餐。已存在的套餐及 ITSM/SOPS 运行时行为保持原样。仅在环境实际启用对应工单审批或 SOPS 处置动作时，才需在放量前现场验收远端流程、SOPS 执行及真实审批回写；init 不试单。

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

## 谁负责、在哪里配置、失败与续跑

| 责任 | 配置/动作位置 | 缺失或不一致时 | 重跑方式 |
| --- | --- | --- | --- |
| 发布/平台控制面 | 迁移、system 级 IAM/APIGW、工作负载启动及独立的回调路由/Worker 就绪验收；同租户只触发一个执行者 | 不依赖旧业务 init Job 的 `check-init-job`；回调未就绪时不调用新入口 | 由同一发布控制面修复依赖后继续/重跑，不让运维手拼阶段命令 |
| 环境配置负责人 | PaaS/部署声明与密钥配置；按部署空间填写 Kafka/HDFS、存储、V4 Ref 和 profile 要求 | 预检给出变量及字段位置并非零退出，不输出凭据；校验在业务初始化写入前完成 | 修正同一租户配置后由发布控制面重跑；已有一致登记会复用，冲突不自动覆盖 |
| 后端初始化执行者 | 同一次正式发布的唯一执行上下文调用 `deploy_init` | bootstrap/finalize 的明确错误、Pending 超时或配置错误都返回非零，发布不得放行 | 原绑定的已确认失败按安全规则续跑；未知写结果只观察，不重复发送。不要删除登记或换 Ref 来绕过阻断 |
| 运维验收 | 隔离环境及放量前现场验收 | 本地单测不等于 Chart 已接线或平台真实可用 | 验证空库 Doris、原 Ref 失败恢复、API/Puller 回调和 ITSM 审批回写后，再按发布流程放量 |

本仓库只交付后端命令和接入契约；外部发布仓仍须将旧业务 init 与新入口二选一，并在真实镜像/编排验证后自动接入。没有该接线前，不能声称命令会被每次部署自动触发。
