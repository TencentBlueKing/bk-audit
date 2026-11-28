# 审计发布统一初始化：后端接入契约

## 状态与边界

单租户 PaaS 继续使用原 `app_desc.yaml`，不切换入口。国内多租户 Helm 在现有发布过程内自动执行 `deploy_init`，无需另建 Job 或发布控制器。本仓只交付后端和接入说明；Chart 接线、制品发布和现场验收尚未完成。

一次租户 Helm 发布的顺序：

```text
前置 migrate Job（数据库和缓存表）
  → API、Puller、Worker 启动，Pod 只等迁移
  → Helm 按原生 readiness 等工作负载就绪
  → 后置 init Job：deploy_init → init_fields → 仅 system 执行 sync_apigw
```

Chart MR 只改三处：

1. 把现有业务 init Job 的 Helm hook 改成 `post-install,post-upgrade`；数据库和缓存迁移仍在原前置 hook 执行。
2. API、Puller、Worker 等 Pod（含 Web）只等迁移 Job：保留 `check-migrate-job`，移除对后置 init 的 `check-init-job`，否则 Pod 与 Job 会互等。发布用 Helm `--wait` 等现有 readiness：API 用 `/ping/`，Web 保留 `/`，Puller 只在 `domestic-v4` 下新增 TCP readiness（`http` 端口）。**不要用 `/healthz/` 做 readiness**：它会检查 ES 等业务依赖，空库初始化前可能失败，卡住 post hook。不另写探测或控制器。
3. Job 命令改为 `python manage.py deploy_init --profile domestic-v4 && python manage.py init_fields`；仅 system 实例在两步成功后执行 `python manage.py sync_apigw`。不同租户不能重复发布共享网关。

新入口只检查配置、初始化业务资源并等待资源 Pending 结束，不在 Python 内探测 API 或 Puller 回调。V4 业务初始化的等待预算由 `BKAPP_BKBASE_V4_INIT_TIMEOUT_SECONDS` 控制（默认 300 秒）；Helm 外层超时须为工作负载 readiness 和 Hook 预留足够时间。Helm readiness 和 Job 成功不能替代真实租户回调或数据流验收。共享 IAM V4 模型按既有环境级流程单独维护；新入口不发布共享 IAM/APIGW，不创建或改绑 ITSM 默认套餐，不以 SOPS 模板作为发布门槛。

## 调用与严格校验

发布编排在验证镜像已包含该命令后调用以下契约。`--profile` 由发布配置选择，不由运维临时拼写：

```text
python manage.py deploy_init
python manage.py deploy_init --profile domestic-v4
```

通用入口按当前已配置的多租户、BKBase V3/V4、IAM V3/V4 和 ITSM V3/V4 组合严格分派；缺少必填声明、版本配置冲突或平台明确失败都会非零退出，不回落到旧路径。`BKAPP_INIT_SYSTEM` 缺省不跳过该正式命令；若显式设为 `false`，视为发布配置冲突并失败。旧 `init_system` 命令及未接入环境的历史行为保持原样。

`--profile domestic-v4` 适用于国内多租户 V4 发布，要求 BKBase V4、IAM V4、ITSM V4、有效的实例租户绑定及匹配的 BKBase tenant/namespace；实时和离线计算集群 `BKAPP_BKBASE_V4_STREAM_CLUSTER`、`BKAPP_BKBASE_V4_BATCH_CLUSTER` 均为必填，重复部署也会校验。选 profile 不能代替实际环境配置。

所有正式配置仍由部署配置/密钥管理提供，不放进命令行参数。Chart 中业务 Pod 和 Job 共用的环境变量填在目标租户 values 的顶层 `extraEnvVars`，不要只填 `api.extraEnvVars`；发布前渲染确认两个 Job 都拿到所需变量和实例租户 ID。至少要有：

- 每个部署空间的 `BKAPP_INIT_STRATEGY_STORAGE_CONFIG` 中，Kafka 与 HDFS 写端都声明 `cluster_id`；BKBase V4 还必须带与租户、namespace 和 kind 匹配的正式 Ref。Kafka 消费端连接参数由 `BKAPP_INIT_KAFKA_CONFIG` 独立提供。
- `BKAPP_INIT_ES_CONFIG`、`BKAPP_INIT_DORIS_CONFIG` 和 `BKAPP_ASSET_RT_STORAGE_CLUSTER` 等当前版本所需存储声明。V4 的 `BKAPP_INIT_BKBASE_V4_CONFIG` 为正式 Ref/Flow 配置来源；事件 Doris 首装数据库优先复用已确认 Doris Ref 在 `doris_databases` 中的配置，不要求人工填写物理表名。
- Redis 按实际版本和快照状态处理：V3 保持原有声明校验；已有同租户、同项目的 V4 IAM 快照登记继续使用原 Redis；只有实际新建的类型才需要显式 Redis Ref 或唯一的本地 Redis 候选。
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

如需只看配置，用 `python manage.py init_system --strict --check-only`，不读库、不访问平台；显式按空库检查时再加 `--first-install`。这两个参数只属于 `init_system --strict`，不是 `deploy_init` 参数。

## 谁负责、在哪里配置、失败与续跑

| 责任 | 配置/动作位置 | 缺失或不一致时 | 重跑方式 |
| --- | --- | --- | --- |
| Helm | 前置迁移、工作负载启动、现有业务 Job 改成后置；system 执行共享发布 | Pod 不等后置业务 Job；初始化超时或失败算本次发布失败 | 修复本租户配置或平台依赖后重跑同一 Helm 发布，不手拼阶段命令 |
| 环境配置负责人 | PaaS/部署声明与密钥配置；按部署空间填写 Kafka/HDFS、存储、V4 Ref 和 profile 要求 | 预检给出变量及字段位置并非零退出，不输出凭据；校验在业务初始化写入前完成 | 修正同一租户配置后重跑同一 Helm 发布；已有一致登记会复用，冲突不自动覆盖 |
| 审计初始化 | 本租户现有 Helm Job 调用 `deploy_init`，统一检查配置、初始化资源并按原登记续跑 | 明确错误、业务资源等待超时或配置错误均非零退出 | 原绑定的已确认失败按安全规则续跑；未知结果只观察，不删除登记或换 Ref |
| 运维验收 | 隔离环境及放量前现场验收 | 本地单测不等于 Chart 已接线或平台真实可用 | 验证空库 Doris、原 Ref 失败恢复、API/Puller 回调（及实际启用审批时的 ITSM 审批回写）后，再按发布流程放量 |

本仓库只交付后端命令和接入契约；外部发布仓仍须将旧业务 init 与新入口二选一，并在真实镜像/编排验证后自动接入。没有该接线前，不能声称命令会被每次部署自动触发。
