# 审计 API 网关配置

本目录维护审计服务的 API 网关资源、发布定义与接口文档。

- `definition.yaml`：网关基本信息、发布版本、环境后端地址和 MCP Server 的工具集合。
- `resources.yaml`：对外路径、operationId、请求响应协议、后端映射和鉴权要求。
- `docs/`：接口使用文档。

资源变更通过项目的网关同步发布流程生效；修改定义文件不会立即更新运行中的网关。更新资源时应同步发布版本、后端实现和调用方的接口描述。

## MCP 用户身份与权限

用户态 MCP 工具要求应用认证、用户认证及资源授权，并在后端按当前用户执行数据权限检查。调用方不得通过请求体指定其他用户身份。MCP Server 仅暴露 `resource_names` 声明的工具，工具描述以网关实际发布的 schema 为准。

`audit-log-analysis`、`audit-meta` 和 `audit-risk` 开启个人 token（`oauth2_personal_client_enabled`）与 OAuth2 公开客户端（`oauth2_public_client_enabled`），用户无需应用 code/secret 即可用本人身份调用：个人 token 在 bkauth 签发后以 `Authorization: Bearer <token>` 携带；OAuth2 由 IDE 按 MCP 返回的 401 跳转登录授权。网关分别以 `bk_app_code=personal`/`public` 通过应用认证，因此后端不能依赖 app_code 做白名单或限流，权限只按 JWT 用户校验。只有全部工具均为用户态资源的 MCP Server 才能开启；MCP 开关需写在本文件中，部署同步可能覆盖网关页面上的手动修改；资源级 `oauth2PersonalClientEnabled` 未开启，个人 token 不能绕过 MCP 直接调用 API。

## 日志分析工具

| operationId | 方法与路径 | 用途 |
| --- | --- | --- |
| `mcp_get_log_field_metadata` | `POST /mcp/logs/field_metadata/` | 探索可查询字段和 JSON 子字段 |
| `mcp_search_logs` | `POST /mcp/logs/search/` | 分页查询已脱敏的日志证据 |
| `mcp_aggregate_logs` | `POST /mcp/logs/aggregate/` | 执行受控统计和分组聚合 |

日志分析工具固定使用默认空间，调用方无需提供 namespace。请求体结构、字段限制及错误码见资源 schema；不要在请求体补入 namespace。升级时调用方应刷新工具定义，原带 namespace 的网关路径不再支持。

明细默认返回包含 event_id 的紧凑证据字段；完整日志和 JSON 字段通过显式投影按需查询。字段探索结果只代表采样，分页明细不能代替总体统计。

## 场景和风险只读分析

从 `audit-meta` 的 `mcp_list_audit_scenes` 选择当前用户可访问的启用场景，再用 `mcp_get_audit_scene_details` 查看系统、数据表和策略。场景目录包含零风险场景。场景活跃风险数按绑定的有效策略统计近六个月的活跃风险，不能用来代替当前用户有权查看的风险总数。

使用 `event_filters` 时仅统计实际匹配事件的风险，未同步的手工风险不会作为占位项进入列表。字符串值保留首尾空格，基本事件字段 `event_time` 按 `YYYY-MM-DD HH:mm:ss` 传入，`IN` 和 `NOT IN` 逐项校验。

先用概览的 `include_event_fields_for_strategy_ids` 查询可用字段。把返回的 `field_name` 原样填入 `field`，同时传入对应的 `display_name` 和 `type`。例如 `operator` 省略类型或传 `basic_event_field` 时查询责任人，传 `event_data_field` 时查询同名扩展字段。普通扩展字段仍可省略类型。

`audit-risk` 的六个工具均为用户态 JSON POST。请求中不传空间、用户、索引或集群参数。

| 工具 | 用途 |
| --- | --- |
| `mcp_get_risk_overview` | 获取风险总数、各视图计数、筛选口径和可选的策略事件字段 |
| `mcp_list_risks` | 按场景、策略、人员或事件条件分页查询。投影保留 `risk_id`，实际列见 `returned_fields` |
| `mcp_get_risk_details` | 查看命中事实、展示字段、流转摘要、经验与报告状态及原文字符总长 |
| `mcp_get_risk_reports` | 按字符偏移分段读取已有报告原文 |
| `mcp_list_risk_events` | 按风险时间窗独立分页。同一策略和原始事件 ID 下，同场景共享事件，跨场景或场景未知时排除重叠时段。发现规则 ID 不参与匹配 |
| `mcp_get_risk_strategy_contexts` | 读取策略摘要、字段释义和工具绑定，按策略和场景去重 |

例如用 `{"view_type":"scene","scene_ids":[1],"fields":["status","risk_level"]}` 调用列表，再把选中的 ID 传给详情工具。默认 `all` 只含 IAM 授权风险，`scene` 另需场景查看权限并排除待确认。个人分派请分别查询 `todo`、`confirm`、`watch`、`processed`，视图可能重叠。按 ID 读取时同时校验 IAM 和本地票据。单查无法访问的对象返回 404，批量响应统一列出缺失或无权访问的 ID。

策略信息沿用风险详情页的权限口径。已删除的策略保留关联标识和删除状态，不返回策略内容。风险详情不再返回 `strategy_rule_name`，策略摘要不再返回顶层 `description`，各字段仍保留说明。

风险基本信息（`risk_meta_field_config`）、事件基础信息、事件数据和事件证据四类字段的 `drill_config` 仅列出风险所属场景可见的绑定，包含下钻名称、工具名称（`tool_name`）、类型（`tool_type`）、工具标识与版本及参数映射。查看绑定不代表拥有执行权限，`audit-risk` 不提供工具执行能力。

风险等级取自风险快照。列表与详情将历史小写等级统一为大写，缺失或无法识别的等级返回 `null`。

概览未指定起止时间时，按首次发现时间统计最近六个自然月的滚动窗口，起点含、终点不含。指定任一端时只使用传入的边界。列表的默认时间范围保持不变，需要对齐时将概览返回的 `applied_filters` 传给列表。

升级至网关 0.0.32 后，请刷新工具定义。概览只保留当前视图的 `summary.total_risks` 和可选的 `summary.view_counts` 及其说明。只查当前视图可传 `include_view_counts=false`。原有报告数量、时间极值、各项分布和排行已移除，旧参数 `top_n` 不再生效。需要按条件统计时可使用列表工具的 `total`。

报告从 `offset=0` 开始，默认每份读取 12000 个字符，`limit=0` 读取剩余全文，仍受响应大小限制。按每份报告的 `next_offset` 分别续读，读至末尾时该值为 `null`。详情的 `include_report_outline` 和报告的 `include_outline` 默认关闭。旧 Markdown 大纲和 `section_indices` 仅供兼容，按章节读取时不能同时指定字符范围。

截断标记用于判断是否需要续读。字段长度、时间线条数、枚举映射数和报告读取长度可传 0 关闭相应截断。业务数据默认最多 3 MiB，可用 Django 设置 `MCP_MAX_RESPONSE_BYTES` 调整。发生 413 时减少页大小、风险数或展开字段。

### 更新网关契约

在后端目录运行 `.venv/bin/python manage.py generate_mcp_resources`，提交 Pydantic 模型和生成的 YAML 片段。使用 `.venv/bin/python manage.py generate_mcp_resources --check` 检查同步状态。命令只更新 `resources.yaml` 的两段生成区，新增工具时另需维护 `definition.yaml` 的服务清单和发布版本。
