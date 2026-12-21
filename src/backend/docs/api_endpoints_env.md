**API Endpoint 环境变量说明**

要申请接口授权或核对调用身份，先看[审计外部 API 与授权清单](api_authorization.md)。

- 目的：支持不同环境相同 API 来源的 `api_name` 不一致，通过环境变量统一覆盖，各服务默认值与当前环境保持兼容。
- 位置：集中定义于 `config/default.py` 的“API Endpoint Names (env overrides)”区块；在 `api/domains.py` 中统一读取
  `settings` 并构造各服务的基础 API URL。

**核心行为**

- 是否使用完整 URL 由各服务的分支决定。部分服务的多租户分支固定使用租户 APIGW，不读取单租户 URL 覆盖项。
- APIGW/ESB 选择：由 `BKAPP_USE_APIGW` 控制（部分服务）。
- 阶段选择：`get_endpoint` 在未显式传入 `stage` 时，会根据是否生产环境自动选择 `stag` 或 `prod`；部分调用点已显式传入
  `stag`（如 `stage`/`stag-new`）或 `stage="prod"`。

**环境变量清单（带默认值）**

- APIGW 名称覆盖
    - `BKAPP_BK_IAM_APIGW_NAME` = `bk-iam`
    - `BKAPP_LOG_APIGW_NAME` = `log-search`
    - `BKAPP_BK_PAAS_APIGW_NAME` = `bkpaas3`
    - `BKAPP_BK_BASE_APIGW_NAME` = `bk-base`
    - `BKAPP_BK_MONITOR_APIGW_NAME` = `bkmonitorv3`
    - `BKAPP_DEVSECOPS_APIGW_NAME` = `devsecops`
    - `BKAPP_BK_SOPS_APIGW_NAME` = `bk-sops`
    - `BKAPP_BK_ITSM_APIGW_NAME` = `bk-itsm`
    - `BKAPP_BK_ITSM_V4_APIGW_NAME` = `bk-itsm4`（单租户）
    - `BKAPP_BK_CW_AITSM_APIGW_NAME` = `cw-aitsm`（多租户 ITSM V4）
    - `BKAPP_BK_USER_APIGW_NAME` = `bk-user`（多租户）
    - `BKAPP_BK_CMSI_APIGW_NAME` = `bk-cmsi`（多租户）
    - `BKAPP_BKIAM_APIGW_NAME` = `bkiam`
    - `BKAPP_BK_VISION_API_NAME` = `bk-vision`

- ESB 组件名称覆盖
    - `BKAPP_BK_LOG_ESB_NAME` = `bk_log`
    - `BKAPP_USERMANAGE_ESB_NAME` = `usermanage`
    - `BKAPP_MONITOR_V3_ESB_NAME` = `monitor_v3`
    - `BKAPP_ITSM_ESB_NAME` = `itsm`
    - `BKAPP_CMSI_ESB_NAME` = `cmsi`

- 直接 URL 覆盖（存在时优先生效）
    - `BKAPP_LOG_API_URL`（仅单租户启用 APIGW 时）
    - `BKAPP_CMSI_URL`（单租户）
    - `BKAPP_BASE_API_URL`（单租户）
    - `BKAPP_BK_VISION_API_URL`（单租户）
    - `BKAPP_BK_IAM_V4_API_URL`
    - `BKAPP_BK_SOPS_API_URL`（单租户）

- 开关/其他
    - `BKAPP_USE_APIGW`：是否优先走 APIGW（部分服务生效）。

**各服务构造逻辑摘要**

- BK IAM（权限中心）：`BK_IAM_API_URL` 用 `BKAPP_BK_IAM_APIGW_NAME` 构造；多租户固定 `prod`，单租户生产 `prod`、非生产 `stage`。
- 日志平台：`BK_LOG_API_URL`：
    - 多租户固定 APIGW `api_name`=`BKAPP_LOG_APIGW_NAME`，`stage="prod"`（忽略 `BKAPP_LOG_API_URL` 和 ESB）
    - 单租户 `BKAPP_USE_APIGW=True` 时，优先使用 `BKAPP_LOG_API_URL`，未填则按 `BKAPP_LOG_APIGW_NAME` 构造 APIGW 地址；关闭 APIGW 时走 `BKAPP_BK_LOG_ESB_NAME`，不读该 URL 覆盖。
- PaaS：`BK_PAAS_API_URL` = APIGW，`api_name`=`BKAPP_BK_PAAS_APIGW_NAME`，`stage="prod"`
- 用户管理、CMSI、SOPS、ITSM V4 和 BKSEC：见下表的租户选路。
- BkBase：`BK_BASE_API_URL`：
    - 多租户固定 APIGW `api_name`=`BKAPP_BK_BASE_APIGW_NAME`，`stage="prod"`（忽略 `BKAPP_BASE_API_URL`）
    - 多租户 V4 应用态通常走 `/system/v4/...`。以下四项走 `/v4/...`：按资源名查 DataID、按资源名查结果表、读取 DataID 最新数据（`tail_kafka`）、权限核验（`direct_auth_by_resources`）。见 [BKBase V4 路径表](../api/docs/data-platform.md#bk_base_v4)。
    - 单租户优先 `BKAPP_BASE_API_URL`；否则 APIGW `api_name`=`BKAPP_BK_BASE_APIGW_NAME`，`stag="test"`
- 监控：`BK_MONITOR_API_URL`：
    - 多租户固定 APIGW `api_name`=`BKAPP_BK_MONITOR_APIGW_NAME`，`stage="prod"`（不走 ESB）
    - 单租户按 `BKAPP_USE_APIGW` 选择 APIGW（`api_name`=`BKAPP_BK_MONITOR_APIGW_NAME`，`stag="stage"`）或 ESB（`api_name`=`BKAPP_MONITOR_V3_ESB_NAME`）
- 水印（DevSecOps）：`WATERMARK_API_URL` = APIGW，`api_name`=`BKAPP_DEVSECOPS_APIGW_NAME`
- ITSM：`BK_ITSM_API_URL`：
    - ITSM V3 多租户固定 APIGW `prod`；单租户按 `BKAPP_USE_APIGW` 选择 APIGW（生产 `prod`、非生产 `stag`）或 ESB。对应名称为 `BKAPP_BK_ITSM_APIGW_NAME`、`BKAPP_ITSM_ESB_NAME`。
- Vision：`BK_VISION_API_URL`：
    - 多租户固定 APIGW `api_name`=`BKAPP_BK_VISION_API_NAME`，`stage="prod"`（忽略 `BKAPP_BK_VISION_API_URL`）
    - 单租户优先 `BKAPP_BK_VISION_API_URL`；否则 APIGW `api_name`=`BKAPP_BK_VISION_API_NAME`，`stag="stag-new"`
- IAM V4：`BK_IAM_V4_API_URL` 优先使用 `BKAPP_BK_IAM_V4_API_URL`；未填则按 `BKAPP_BKIAM_APIGW_NAME` 构造 APIGW 地址。
    - 多租户用 `prod`；单租户生产用 `prod`，非生产用 `stage`。
    - 启用 IAM V4 时，在加载配置时校验最终地址：必须是带 stage 路径的 HTTPS URL，不允许包含账号密码、查询参数或片段。不合法直接报错。
    - 系统详情与回调取 token 共用 `BKAPP_BK_IAM_V4_SYSTEM_DETAIL_ACTION`，按[网关实际发布的详情路径](../api/docs/identity-and-workflow.md#bk_iam_v4)配置。模型同步命令必须显式设置 `BKAPP_BK_IAM_V4_API_URL`，不会使用默认地址。
    - 多租户 IAM V4 调用 `POST /api/v1/iam/resources/` 时，请求头 `X-Bk-Tenant-Id` 必须等于接收实例的 `BKAPP_AUDIT_INSTANCE_TENANT_ID`。例如发给 `demo` 实例就带 `demo`；Basic token 正确但租户头缺失或错误仍返回 403。审计出站取共享 token 时仍使用 system 租户。

## 相关网关的租户选路

接口路径和鉴权见 [权限、用户、流程与通知 API](../api/docs/identity-and-workflow.md)。`stage` 和 `stag` 是不同的字面值；ESB 不使用 stage；完整 URL 由提供方确认是否已包含 stage。

| 服务 | 多租户 | 单租户 |
| --- | --- | --- |
| ITSM V4 | `BKAPP_BK_CW_AITSM_APIGW_NAME`（`cw-aitsm`），固定 `prod` | `BKAPP_BK_ITSM_V4_APIGW_NAME`（`bk-itsm4`），生产 `prod`、非生产 `stag` |
| 用户管理 | `BKAPP_BK_USER_APIGW_NAME`（`bk-user`），固定 `prod` | 常规用户查询走 `BKAPP_USERMANAGE_ESB_NAME`，无 stage；用户快照 Schema 是独立地址 |
| CMSI | `BKAPP_BK_CMSI_APIGW_NAME`（`bk-cmsi`），固定 `prod` | 优先 `BKAPP_CMSI_URL`，否则 `BKAPP_CMSI_ESB_NAME`，无 stage |
| SOPS | `BKAPP_BK_SOPS_APIGW_NAME`（`bk-sops`），固定 `prod`，不读 `BKAPP_BK_SOPS_API_URL` | 优先 `BKAPP_BK_SOPS_API_URL`，未填时用 `BKAPP_BK_SOPS_APIGW_NAME`，生产 `prod`、非生产 `stage` |
| BKSEC | 优先 `BKAPP_BKSEC_API_URL`，否则 `BKAPP_BKSEC_APIGW_NAME`（`bksec`），生产 `prod`、非生产 `stag` | 相同；BKSEC 客户端不按多租户固定 `prod` |
| BKSEC 发单插件 | 直接使用 `BKAPP_BKSEC_PLUGIN_CONFIG_API_URL`，不单独拼 stage；按需配置 `BKAPP_BKSEC_PLUGIN_APP_CODE`、`BKAPP_BKSEC_PLUGIN_APP_SECRET` | 相同 |

`BKAPP_BKSEC_API_RATE_LIMIT` 默认 `10/s`；`BKAPP_BKSEC_SOPS_TEMPLATE_ID` 只配置给启用 BKSEC 预置发单套餐的环境；`BKAPP_BKSEC_MOCK_ENABLED` 默认关闭，只供测试。它们不改变网关 stage，不是多租户部署必填项。插件密钥走受控配置。

- IAM V4：`BK_IAM_V4_API_URL` 优先使用 `BKAPP_BK_IAM_V4_API_URL`；未填则按 `BKAPP_BKIAM_APIGW_NAME` 构造 APIGW 地址。
    - 多租户用 `prod`；单租户生产用 `prod`，非生产用 `stage`。
    - 启用 IAM V4 时，在加载配置时校验最终地址：必须是带 stage 路径的 HTTPS URL，不允许包含账号密码、查询参数或片段。不合法直接报错。
    - V4 回调取 token 和模型同步命令共用上述网关解析规则。模型同步在 V3 模式下也会校验最终地址。

**示例：仅覆盖 APIGW 名称**

- 需求：在自建环境中 APIGW 名称不同，但网关域名/Stage 规则一致。
- 配置：
    - `BKAPP_BK_PAAS_APIGW_NAME=my-paas-gw`
    - `BKAPP_BK_IAM_APIGW_NAME=my-iam-gw`
    - `BKAPP_LOG_APIGW_NAME=my-log-gw`

**示例：直接指定完整 URL**

- 需求：网关域名或路径不一致，且无法通过 `api_name` 规则构造。
- 配置：
    - `BKAPP_LOG_API_URL=https://gw.example.com/api/log-search/prod/`
    - `BKAPP_BASE_API_URL=https://gw.example.com/api/bk-base/test/`

**示例：切换至 ESB**

- 需求：某些环境不开放 APIGW，使用 ESB。
- 配置：
    - `BKAPP_USE_APIGW=False`
    - 如需调整 ESB 组件名：`BKAPP_BK_LOG_ESB_NAME=my_bk_log`、`BKAPP_MONITOR_V3_ESB_NAME=my_monitor_v3`
