# API 工具执行接入协议

接口根路径为 `/api/v1/namespaces/{namespace}/tool`。从 `/swagger/` 查看操作和字段，从 `/api/schema/` 获取 OpenAPI。下文使用虚构命名空间 `sample`、工具 UID `sample-tool` 和场景 ID `17`。

工具广场与管理端可以使用异步任务、共享候选、执行历史和附件。存量同步 JSON 保留原响应形状。三方接口、BKBase 数据源及私有 BKRepo 需要由联调环境提供实际配置。

| 方法和相对路径 | 用途 |
| --- | --- |
| `GET /{uid}/` | 获取工具与渲染配置 |
| `POST /{uid}/execute/` | 广场执行或同步分页 |
| `POST /tool_execute_debug/` | 提交试调、轮询试调或完整调试 |
| `GET /executions/` | 分页查看当前登录人的执行记录 |
| `GET /executions/{execution_id}/` | 查看或恢复一次执行 |
| `GET /execution_attachments/{attachment_id}/` | 下载或预览文件 |
| `GET /data_sources/` | 管理端读取授权数据源目录 |
| `POST /data_sources/query/` | 根据表单依赖查询候选 |

- `scope_type` 可取 `scene`、`system`、`cross_scene`、`cross_system`。具体场景或系统必传 `scope_id`。跨范围记录的 `scope_id` 为空字符串。执行、调试和候选查询 POST 以请求体中的范围为准，查询参数重复传入时须一致。无范围的管理端调试可省略两项。
- 审计 Web JSON 成功均为 HTTP 200。执行和调试保持 `data.tool_type = "api"`。上游 HTTP 状态使用业务结果字段。登录人由服务端识别。
- `execution_id` 和 `attachment_id` 是审计侧 UUID。执行、历史和文件按对应的本地 UUID 关联。上游任务 ID 只在用于选择字段的管理端试调样例里出现。
- 异步执行受理后，前端通过执行详情读取状态。扩展执行、历史、附件和候选接口拒绝 `X-Async-Task` 请求头。
- `time_range_select` 是现有时间范围组件，提交两个绝对时间值。已有的 `time_select` 是单时间组件。范围的 `split_config.output_format` 省略时使用 `epoch_ms`。
- 详情对普通使用者提供 `response_mode` 和渲染配置，旧配置默认为 `sync`。管理端能按现有管理权限读取请求认证、轮询配置和 `last_debug_execution_id`。

## 五步完成前端联调

1. **准备工具**：在工具详情确认 `response_mode`。按返回的渲染配置显示字段；关联候选随依赖变化重新查询。旧工具默认同步。
2. **提交一次**：调用执行入口。同步按原结果渲染。异步只保存审计侧 `execution_id`；HTTP 200 代表审计接口成功返回，不能代替业务状态。
3. **恢复原任务**：切页或刷新后，从当前登录人的工具历史找到原 ID，再读详情。不因为刷新重发 POST；仅 `submitting` / `processing` 继续读详情。
4. **展示结果**：成功时分别判断详情的 `result` 和 `attachments`，有内容就展示，文件用内部 `attachment_id` 走鉴权地址。失败展示错误；超时停止等待；`submit_unknown` 不自动重发，由用户决定是否新建一次执行。
5. **从管理端验证配置**：先分别试调提交、轮询以配置字段；再完整调试验证结果及文件。单步试调不写历史；完整调试写调试历史，不混入广场历史。

前端对接使用 [BKOP Swagger](https://bkaudit-api.bkop.woa.com/swagger/)。上游提交、轮询及文件约定另见
[员工行为分析 SaaS v9](https://iwiki.woa.com/p/4066841256)。两者是不同接口：
前端不直接访问 SaaS，不把上游 `task_id` 当作 `execution_id`。

## 工具展示用途

工具编辑项「展示用途」读写 `config.output_config.display_purpose`。`query` 对应「数据查询」，
`analysis` 对应「数据分析」。新建或旧配置缺字段时使用 `query`。编辑已有配置时，省略该字段会保留已保存的用途。
管理端复用现有工具创建和编辑接口提交配置。工具详情对管理端和使用者都返回有效值，其他枚举值返回 HTTP 400。
前端用它控制文案。`response_mode` 独立决定同步或异步执行，两种执行方式都可以搭配任一种用途。

## 同步 JSON 与分页

`POST /sample-tool/execute/` 使用已有的 `params.tool_variables`。广场主动查询传 `record_history: true`。分页保留上次提交的实际条件，只覆盖工具声明的分页变量并传 `record_history: false`。存量同步客户端可省略 `record_history`。

### 首次查询

```json
{
  "scope_type": "scene",
  "scope_id": "17",
  "record_history": true,
  "params": {"tool_variables": [
    {"raw_name": "employee", "value": "alice"},
    {"raw_name": "analysis_period", "value": [1793462400000, 1794067200000]},
    {"raw_name": "page", "value": 1},
    {"raw_name": "page_size", "value": 10}
  ]}
}
```

首次查询与翻页沿用相同的结果形状。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "status_code": 200, "result": {"items": [{"employee": "alice"}], "total": 12}, "err_type": "none", "message": ""
  }},
  "message": null, "request_id": "sample-sync", "trace_id": null
}
```

### 请求第二页

```json
{
  "scope_type": "scene",
  "scope_id": "17",
  "record_history": false,
  "params": {"tool_variables": [
    {"raw_name": "employee", "value": "alice"},
    {"raw_name": "analysis_period", "value": [1793462400000, 1794067200000]},
    {"raw_name": "page", "value": 2},
    {"raw_name": "page_size", "value": 10}
  ]}
}
```

同步文件结果返回 `execution_id` 和 `attachments`。纯文件可省略 `result`。混合结果同时提供结构化 `result`。即使分页请求省略个人历史，文件仍有对应的执行记录作为访问依据。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "execution_id": "1c283151-a634-4d0b-baa6-7b77c60c1902", "status_code": 200,
    "attachments": [
      {"attachment_id": "90b2a746-a5cf-4cb0-8750-e801abdb0416", "filename": "report.md", "content_type": "text/markdown", "size_bytes": 128, "previewable": true}
    ]
  }},
  "message": null, "request_id": "sample-files", "trace_id": null
}
```

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "execution_id": "665c8da1-f9cb-4098-a7b3-37da28dfb9f2", "status_code": 200, "result": {"total": 12},
    "attachments": [
      {"attachment_id": "490fa6e2-5b8e-44af-af9b-cb02553eed65", "filename": "details.zip", "content_type": "application/zip", "size_bytes": 2048, "previewable": false}
    ]
  }},
  "message": null, "request_id": "sample-mixed", "trace_id": null
}
```

## 异步广场执行

`POST /sample-tool/execute/` 提交当前范围和实际表单值。工具保存的 `output_config.response_mode` 决定分支。异步任务总是保留执行记录。用户可分别打开多次独立提交的结果。

```json
{
  "scope_type": "scene", "scope_id": "17",
  "params": {"tool_variables": [
    {"raw_name": "employee", "value": "alice"},
    {"raw_name": "game_biz", "value": "590"},
    {"raw_name": "game_openid", "value": "sample-openid"},
    {"raw_name": "analysis_period", "value": [1793462400000, 1794067200000]}
  ]}
}
```

受理后返回 HTTP 200。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "response_mode": "async", "execution_id": "a021f4e2-470b-4569-b9cb-6449490f2ffa", "status": "processing"
  }},
  "message": null, "request_id": "sample-accepted", "trace_id": null
}
```

提交结果未知时也返回本地 ID。已记录的受理失败使用同形状与状态 `failed`。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "response_mode": "async", "execution_id": "9e4b4ba3-0bc4-44c3-ba74-7e774881849c", "status": "submit_unknown"
  }},
  "message": null, "request_id": "sample-submit-unknown", "trace_id": null
}
```

## 历史与详情

广场查询 `GET /executions/?source=square&tool_uid=sample-tool&scope_type=scene&scope_id=17&page=1&page_size=10`。已有工具编辑页用 `source=debug`、当前工具 UID 和范围。平台无范围调试记录显式传 `scope_type=`。省略某项表示不限该项。模式可用 `execution_mode=sync` 或 `async` 过滤，默认每页十条。

```json
{
  "result": true, "code": 0,
  "data": {"page": 1, "num_pages": 1, "total": 1, "results": [
    {
      "execution_id": "a021f4e2-470b-4569-b9cb-6449490f2ffa", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "processing",
      "submitted_at": "2026-12-01T09:00:00+08:00", "duration_ms": 15000,
      "input_summary": [
        {"raw_name": "employee", "display_name": "员工", "hidden": false, "refillable": true, "value": "alice"},
        {"raw_name": "private_value", "display_name": "隐藏条件", "hidden": true, "refillable": false}
      ]
    }
  ]},
  "message": null, "request_id": "sample-history", "trace_id": null
}
```

`GET /executions/{execution_id}/` 从记录本身确定访问权限。打开历史或刷新页面时，用本地 ID 恢复一次执行。可回填条件来自 `input_summary` 中 `refillable` 为 true 的可见值。隐藏条件显示「已隐藏」。

| 状态 | 界面行为 |
| --- | --- |
| `submitting`、`processing` | 显示进度，继续刷新同一个 ID 的详情 |
| `succeeded` | 展示已保存的 JSON、文件或混合产物 |
| `failed` | 显示 `message` |
| `timed_out` | 显示等待超时 |
| `submit_unknown` | 显示提交结果未知，由用户决定是否重新提交 |

下面每个键对应一套完整 HTTP 200 响应，可选其中一个作为详情 Mock。无保存结构化结果时用 `result: null`，无文件用 `attachments: []`。耗时以毫秒计，处理中按查询时刻计算。

```json
{
  "processing": {
    "result": true, "code": 0,
    "data": {
      "execution_id": "a021f4e2-470b-4569-b9cb-6449490f2ffa", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "processing",
      "submitted_at": "2026-12-01T09:00:00+08:00", "updated_at": "2026-12-01T09:00:10+08:00",
      "finished_at": null, "duration_ms": 15000, "input_summary": [], "message": "", "result": null, "attachments": []
    },
    "message": null, "request_id": "sample-detail-processing", "trace_id": null
  },
  "succeeded": {
    "result": true, "code": 0,
    "data": {
      "execution_id": "a021f4e2-470b-4569-b9cb-6449490f2ffa", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "succeeded",
      "submitted_at": "2026-12-01T09:00:00+08:00", "updated_at": "2026-12-01T09:00:30+08:00",
      "finished_at": "2026-12-01T09:00:30+08:00", "duration_ms": 30000, "input_summary": [], "message": "", "result": {"total": 12},
      "attachments": [
        {"attachment_id": "90b2a746-a5cf-4cb0-8750-e801abdb0416", "filename": "report.md", "content_type": "text/markdown", "size_bytes": 128, "previewable": true}
      ]
    },
    "message": null, "request_id": "sample-detail-succeeded", "trace_id": null
  },
  "failed": {
    "result": true, "code": 0,
    "data": {
      "execution_id": "7adcc565-dfe3-48bc-835d-078e09e18e4f", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "failed",
      "submitted_at": "2026-12-01T09:00:00+08:00", "updated_at": "2026-12-01T09:00:10+08:00",
      "finished_at": "2026-12-01T09:00:10+08:00", "duration_ms": 10000, "input_summary": [],
      "message": "上游任务执行失败", "result": null, "attachments": []
    },
    "message": null, "request_id": "sample-detail-failed", "trace_id": null
  },
  "timed_out": {
    "result": true, "code": 0,
    "data": {
      "execution_id": "8e3fa93e-b56d-411a-b722-5dc9c66ebc4d", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "timed_out",
      "submitted_at": "2026-12-01T09:00:00+08:00", "updated_at": "2026-12-01T10:00:00+08:00",
      "finished_at": "2026-12-01T10:00:00+08:00", "duration_ms": 3600000, "input_summary": [],
      "message": "超过任务等待上限", "result": null, "attachments": []
    },
    "message": null, "request_id": "sample-detail-timeout", "trace_id": null
  },
  "submit_unknown": {
    "result": true, "code": 0,
    "data": {
      "execution_id": "9e4b4ba3-0bc4-44c3-ba74-7e774881849c", "source": "square", "tool_uid": "sample-tool",
      "scope_type": "scene", "scope_id": "17", "execution_mode": "async", "status": "submit_unknown",
      "submitted_at": "2026-12-01T09:00:00+08:00", "updated_at": "2026-12-01T09:00:10+08:00",
      "finished_at": "2026-12-01T09:00:10+08:00", "duration_ms": 10000, "input_summary": [],
      "message": "上游未返回任务回执，提交结果未知", "result": null, "attachments": []
    },
    "message": null, "request_id": "sample-detail-unknown", "trace_id": null
  }
}
```

## 管理端调试

三种调试共用 `POST /tool_execute_debug/`。草稿提供 `tool_type`、`config` 和 `params`。场景调试由顶层 `scope_type`、`scope_id` 决定范围，编辑已有工具可在顶层附 `uid`。新建平台工具允许省略 UID 和范围。

`params.debug_stage` 可取 `submit`、`poll`、`full`，默认 `full`。试调单独返回 `data.data.debug_stage`、上游 `http_status`、`result` 和 `attachments`。文件元信息用于判断响应格式，可下载的文件由完整调试取得。

### 试调提交

配置提交接口和输入字段，输出映射可后填。

```json
{
  "tool_type": "api",
  "config": {
    "api_config": {"url": "https://api.example.com/v1/tasks", "method": "POST", "auth_config": {"method": "none"}, "headers": []},
    "input_variable": []
  },
  "params": {"debug_stage": "submit", "tool_variables": []}
}
```

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "debug_stage": "submit", "http_status": 202, "result": {"data": {"task_id": "sample-upstream-task"}}, "attachments": []
  }},
  "message": null, "request_id": "sample-debug-submit", "trace_id": null
}
```

### 试调轮询

在 `params.poll_params` 手填此次需要的全部轮询参数，以配置里的 `name` 为键。可先省略任务 ID 提取、状态和结果映射。正式轮询按位置分别取值，轮询试调对不同位置的同名参数使用同一个试调值。

```json
{
  "tool_type": "api",
  "config": {
    "api_config": {"url": "https://api.example.com/v1/tasks", "method": "POST", "auth_config": {"method": "none"}, "headers": []},
    "input_variable": [],
    "output_config": {"response_mode": "async", "polling": {"poll_request": {
      "url": "https://api.example.com/v1/tasks/{task_id}", "method": "GET",
      "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}]
    }}}
  },
  "params": {"debug_stage": "poll", "poll_params": {"task_id": "sample-upstream-task"}}
}
```

按上游结果从下方选择轮询 JSON 或文件样例。

```json
{
  "json": {
    "result": true, "code": 0,
    "data": {"tool_type": "api", "data": {
      "debug_stage": "poll", "http_status": 200, "result": {"data": {"status": "SUCCESS", "result": {"total": 12}}}, "attachments": []
    }},
    "message": null, "request_id": "sample-debug-poll-json", "trace_id": null
  },
  "files": {
    "result": true, "code": 0,
    "data": {"tool_type": "api", "data": {
      "debug_stage": "poll", "http_status": 200, "result": null,
      "attachments": [{"filename": "report.md", "content_type": "text/markdown", "size_bytes": 128}]
    }},
    "message": null, "request_id": "sample-debug-poll-files", "trace_id": null
  }
}
```

### 完整调试

完整调试使用正式配置。轮询复用提交认证，URL 必须同源。轮询间隔为 10 至 3600 秒，默认十秒。等待上限为 1 至 10080 分钟。参数位置为 `path`、`query`、`body`。参数来源为 `task_id`、`submit_response` 或 `literal`。提交响应字段使用 `path`，固定值使用 `value`。GET 轮询使用路径和查询参数。

`poll_response.result_path` 指定成功时写入执行详情的 JSON 字段。省略时使用整个轮询 JSON，并去掉 `status_path` 对应字段。写入前去除匹配的任务 ID 和请求认证回显，并遮蔽已知凭据字段和值。业务字段如 `token_count`、`authorization_status` 及嵌套内容按原值返回。

```json
{
  "tool_type": "api", "uid": "sample-tool", "scope_type": "scene", "scope_id": "17",
  "config": {
    "api_config": {"url": "https://api.example.com/v1/tasks", "method": "POST", "auth_config": {"method": "none"}, "headers": []},
    "input_variable": [],
    "output_config": {
      "enable_grouping": false, "response_mode": "async",
      "polling": {
        "task_id_path": "data.task_id", "poll_interval_seconds": 10, "timeout_minutes": 60,
        "poll_request": {
          "url": "https://api.example.com/v1/tasks/{task_id}", "method": "GET",
          "parameters": [{"name": "task_id", "position": "path", "source": "task_id"}]
        },
        "poll_response": {
          "status_path": "data.status", "success_values": ["SUCCESS"], "failure_values": [], "result_path": "data.result",
          "retryable_errors": [{"http_status": 500, "error_code": "INTERNAL", "detail_code": "RESULT_UNAVAILABLE"}]
        }
      }
    }
  },
  "params": {"debug_stage": "full", "tool_variables": []}
}
```

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "response_mode": "async", "execution_id": "32d74c6a-3efc-4905-a52c-ff47897ea5b9", "status": "processing"
  }},
  "message": null, "request_id": "sample-debug-full", "trace_id": null
}
```

完整调试返回执行 ID 后，用详情中的 `status` 和 `message` 判断是否成功。异步调试按原 ID 查询到终态。同步调试还返回当次结果，其中的 `status_code` 是上游 HTTP 状态。记录的 `source` 为 `debug`。完整调试成功后，编辑器设置 `output_config.result_schema.kind` 为 `json`、`files` 或 `mixed`。JSON 字段树继续保存到 `result_schema.tree_data`。保存工具时用 `output_config.last_debug_execution_id` 引用采纳的完整调试。存量客户端在未指定调试阶段、范围和工具 UID，且使用普通同步配置时，仍收到旧同步 JSON。管理端完整调试显式传 `debug_stage=full`，首次调试可以由实际 HTTP 响应识别文件，无需预填 `result_schema.kind`。

平台管理员通过 `POST /platform/` 创建工具或通过 `PUT /platform/{uid}/` 编辑工具。采纳带范围的完整调试时，在保存请求体顶层传该次调试的 `scope_type` 和 `scope_id`。跨范围传 `scope_type` 即可，无范围时省略两项。服务端核对调试成功记录的创建人、命名空间、工具 UID、范围和执行配置。创建时使用未关联工具的草稿样例，编辑时使用该工具的调试样例。保存中的 `scope_*` 用于匹配调试样例，`visibility` 决定工具可见范围。样例采纳后保留原调试范围。

## 共享数据源

`GET /data_sources/?scope_type=scene&scope_id=17` 供管理表单读取授权数据源及依赖。API 工具配置的动态单选使用 `field_category: "dynamic_select"`。在 `data_source.uid` 保存数据源 UID，`data_source.param_bindings` 的键为依赖名，值为当前工具字段 `raw_name`。

共享数据源使用场景授权。正式候选仅支持 `scene` 和 `cross_scene`。在系统或跨系统范围查询场景数据源会返回 404。没有动态字段的存量工具仍可沿用已授权的系统范围。平台管理员可以在管理草稿省略范围，候选仍须关联有效场景。配置 SQL 时，根据声明的依赖值和允许访问的数据范围约束返回行。正式执行按完整依赖关系核验每个动态字段的选中值。

平台工具创建、修改 API 执行配置或调整 `visibility` 时，工具、各动态字段引用的数据源及其依赖须至少共享一个启用场景。无有效交集时，保存失败并回滚本次改动。

平台 SQL 模板用 `column = {{ bind('rtx') }}` 绑定字符串，候选服务会生成带引号的 SQL 字面量。多值可用 `column IN ({{ bind_in('values') }})`。日期区间按 `split_config` 拆成毫秒起止值，拆分后的名字不得与其他 SQL 绑定重复。查询只接受一条只读 SQL。

```json
{
  "result": true, "code": 0,
  "data": [
    {
      "uid": "350a143e-09fa-4b08-87b8-01e444024d91", "name": "示例游戏账号",
      "parameter_schema": [
        {"name": "rtx", "value_type": "string", "required": true, "source": {"kind": "builtin", "field_category": "person_select", "multiple": false}},
        {"name": "cc_id", "value_type": "string", "required": true, "source": {"kind": "platform", "uid": "62fa0e20-650f-4069-b5e4-5056608cf0c6"}},
        {"name": "time_range", "value_type": "time_range", "required": true, "source": {"kind": "builtin", "field_category": "time_range_select"}, "split_config": {"start_field": "start_time", "end_field": "end_time"}}
      ]
    }
  ],
  "message": null, "request_id": "sample-data-sources", "trace_id": null
}
```

`POST /data_sources/query/` 有两种互斥的定位方式。管理草稿使用 `data_source_uid`，已保存工具使用 `uid` 和 `raw_name`。依赖值放在 `params`。前置条件发生变化时，重新查询受影响的下游字段。

### 已保存工具

```json
{
  "uid": "sample-tool", "raw_name": "game_openid", "scope_type": "scene", "scope_id": "17",
  "params": {"rtx": "alice", "cc_id": "590", "time_range": [1793462400000, 1794067200000]}
}
```

### 管理草稿

```json
{
  "data_source_uid": "350a143e-09fa-4b08-87b8-01e444024d91", "scope_type": "scene", "scope_id": "17",
  "params": {"rtx": "alice", "cc_id": "590", "time_range": [1793462400000, 1794067200000]}
}
```

两类请求使用同一个结果结构。没有匹配候选时 `items` 为空数组。

```json
{
  "result": true, "code": 0,
  "data": {"items": [{"value": "sample-openid", "label": "示例账号"}]},
  "message": null, "request_id": "sample-candidates", "trace_id": null
}
```

## 文件与错误

`GET /execution_attachments/90b2a746-a5cf-4cb0-8750-e801abdb0416/?disposition=inline` 读取可预览文件。默认 `disposition=attachment`。成功时直接返回文件字节及实际 `Content-Type` 和 `Content-Disposition`。

```http
HTTP/1.1 200 OK
Content-Type: text/markdown
Content-Disposition: inline; filename="report.md"

# 示例报告
```

未登录的请求会被拦截。权限变化、父记录软删除及未知文件均按归属校验。请求的 `Accept` 可以使用 `application/octet-stream` 或文件媒体类型。读取成功时 `Content-Type` 为实际文件类型。文件读取异常返回 HTTP 500 和平台 JSON 错误信封。使用文件响应前先判断 HTTP 状态。附件存放于已确认私有的 BKRepo，审计鉴权并校验长度后按块返回文件。HTML 预览受浏览器沙箱限制，ZIP 只提供下载。

```json
{
  "result": false, "code": 403, "data": null,
  "message": "身份认证信息未提供。", "request_id": "sample-attachment-forbidden", "trace_id": null,
  "errors": {"detail": "身份认证信息未提供。"}
}
```

风险下钻、MCP 和 APIGW 保持原同步入口契约。通过这些入口调用仅支持扩展执行的配置时，返回 HTTP 501。

```json
{
  "result": false, "code": "2905027", "data": null,
  "message": "工具执行扩展功能尚未开放", "request_id": "sample-unavailable", "trace_id": null,
  "errors": null
}
```

## 首接验收

| 场景 | 通过标准 |
| --- | --- |
| 员工行为分析 | 使用真实选择器依赖和时间范围提交；离开或刷新后通过原执行恢复；从结果打开真实报告并下载文件。 |
| 旧同步查询 | 旧客户端的响应形状不变；主动查询写历史，分页不新增历史，历史可回填可见参数。 |
| 管理端调试 | 提交试调、轮询试调均不写历史；完整调试只记一条，可从编辑态按工具及范围找回。 |
| 失败与权限 | 提交未知不自动重发；超时、失败不会展示为成功。其他用户及无当前权限的用户不可读取执行或附件。 |

BKOP 的接口与附件技术回执不能代替上述真实业务及前端验收。首次业务联调同时核对 APIGW 授权、
BKBase 结果表及读取权限。首接联调还应抓取一次脱敏的 SaaS 提交请求：
前端继续传工具配置要求的两个绝对时间值；上游 v9 要求顶层 `start_time` 和 `end_time`
为带 `+08:00` 的 RFC 3339。两侧是不同契约，联调需确认中间转换的位置及算法确实按选择的区间取数。
风险自动触发和 AI/MCP 异步不在一期范围。
