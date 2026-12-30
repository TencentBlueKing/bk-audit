# API 工具执行接入协议

接口根路径为 `/api/v1/namespaces/{namespace}/tool`。在当前审计后端的 `/swagger/` 按 HTTP 方法和完整接口路径查看字段及响应，或从 `/api/schema/` 获取 OpenAPI。下文使用虚构命名空间 `sample`、工具 UID `sample-tool` 和场景 ID `17`。

工具广场与管理端可以使用异步任务、共享候选、执行历史和附件。存量同步 JSON 保留原响应形状。三方接口、BKBase 数据源及私有 BKRepo 需要由联调环境提供实际配置。

| 方法和相对路径 | 用途 |
| --- | --- |
| `GET /{uid}/` | 获取工具与渲染配置，可按场景或系统读取默认值覆盖 |
| `POST /{uid}/execute/` | 广场执行或同步分页 |
| `POST /tool_execute_debug/` | 提交试调、轮询试调或完整调试 |
| `GET /executions/` | 分页查看当前登录人的执行记录 |
| `GET /executions/{execution_id}/` | 查看或恢复一次执行 |
| `GET /execution_attachments/{attachment_id}/` | 下载或预览文件 |
| `GET /data_sources/` | 管理端读取授权数据源目录 |
| `POST /data_sources/query/` | 根据表单依赖查询候选 |
| `POST /platform/`、`PUT /platform/{id}/` | 创建或编辑平台工具，`{id}` 为工具 UID |
| `POST /scene/`、`PUT /scene/{uid}/` | 创建或编辑场景工具 |

- `scope_type` 可取 `scene`、`system`、`cross_scene`、`cross_system`。具体场景或系统必传 `scope_id`。跨范围请求可以省略 `scope_id`，记录中的 `scope_id` 为空字符串。广场执行和正式候选在请求体中传范围，查询参数重复传入时须一致。管理页的调试和数据源请求只用 `scene_id` 区分入口，不使用页面的 `scope_type` 和 `scope_id`。
- 审计 Web JSON 成功均为 HTTP 200。执行和调试保持 `data.tool_type = "api"`。同步结果通过 `data.data.status_code` 返回上游状态或请求异常状态，单步试调使用 `data.data.http_status`。登录人由服务端识别。
- `execution_id` 和 `attachment_id` 是审计侧 UUID。详情用 `execution_id`，文件用详情或同步响应中的 `attachment_id`。试调可以展示上游样例中的任务 ID。
- 扩展执行、扩展调试、历史、附件及候选接口拒绝 `X-Async-Task` 请求头。
- `time_range_select` 接收 `[开始毫秒时间戳, 结束毫秒时间戳]`，起止均为整数。`split_config` 指定传给上游的两个参数名，上游请求体中的值仍为毫秒整数。`output_format` 默认且仅支持 `epoch_ms`。已有的 `time_select` 是单时间组件。历史的 `submitted_at`、`updated_at`、`finished_at` 是独立的 ISO 8601 字段。
- 工具详情对普通使用者提供 `config.output_config.response_mode` 和渲染配置，旧配置默认为 `sync`。管理端按现有管理权限读取请求认证、轮询配置和 `config.output_config.last_debug_execution_id`。

## 失败提示

上游确认失败时，提示优先使用 `error.message`，其次使用顶层 `message`。没有有效文本或返回 HTML 时使用平台兜底提示。提示默认最多 1000 字符，不改变三方 JSON 正文。前端按纯文本展示，不将三方错误码作为审计权限码。

三方 JSON 及业务提示不会按字段名或请求凭据值过滤。接入方必须避免在响应中回显密钥、令牌和其他不应向执行者公开的数据。

同步执行和单步试调调用三方失败时，审计仍返回 HTTP 200、`result=true`、`code=0`。优先展示**外层 `message`**，不要自行拼接三方原文或根据三方 403 打开审计权限申请。平台自身的请求校验和权限错误沿用原错误处理。异步任务看提交回包、历史或详情里的任务 `status` 和 `message`。

例如轮询试调收到三方空响应时，界面可以直接展示下列提示。

```json
{
  "result": true, "code": 0,
  "message": "轮询接口返回 404，请检查任务 ID 及轮询地址",
  "data": {"tool_type": "api", "data": {"debug_stage": "poll", "http_status": 404, "result": null, "attachments": []}}
}
```

## 表单空值与默认值

前端可以直接提交组件原值。可省略整个未填变量。传入变量对象时仍须提供 `raw_name` 和 `value`。所有组件都将 `null`、空串和纯空白字符串视为未填。

| 组件 | 其他未填形式 |
| --- | --- |
| `input`、`number_input`、`time_select` | 无，空数组仍按组件类型处理 |
| `person_select`、`single_person_select`、`multiselect`、`dynamic_select` | `[]` |
| `time_range_select` | `[]` 或两个端点都空，如 `[null, ""]`。只填一端会报错 |

任意组件的 `default_value` 都可以留空，保存后为空值。提交试调、完整调试和正式执行按字段的 `required` 判断是否必填。选填空值不重查该字段的候选、不自动回填、不发往上游，也不写入历史条件摘要。隐藏参数仍须通过默认值权限检查。固定配置、分页及 `poll_params` 沿用各自协议。

`0`、`false`、`"null"`、`{}`、`[""]` 和 `[null]` 都不是空值，是否有效由组件决定。动态单选仅引用平台数据源，候选值为非空白字符串、有限数字或布尔值。原样回传，数字 `0` 与布尔值 `false` 不通用。

## 从正式执行到结果

```mermaid
sequenceDiagram
    participant UI as 前端
    participant API as 审计 API
    UI->>API: POST /{uid}/execute/ 提交一次
    alt 同步 JSON
        API-->>UI: 原响应，直接渲染 result
    else 同步文件或混合结果
        API-->>UI: execution_id、attachments 及可用 result
    else 异步提交
        API-->>UI: response_mode、execution_id、status
    end
    opt 刷新或从历史打开
        UI->>API: GET /executions/ 按工具及范围查原记录
        API-->>UI: 当前用户可访问的 execution_id
    end
    opt 读取带执行 ID 的详情
        UI->>API: GET /executions/{execution_id}/
        API-->>UI: status、result、attachments、message
        loop 仅 submitting 或 processing
            UI->>API: GET 同一 execution_id
            API-->>UI: 本次执行的最新状态
        end
    end
    opt 结果含文件
        UI->>API: GET /execution_attachments/{attachment_id}/
        API-->>UI: 鉴权后的文件字节
    end
```

收到执行 ID 后按本次提交保存。页面切换或请求结果未知时先从历史找回记录，避免重复提交。`submit_unknown`、`failed` 和 `timed_out` 都是终态。HTTP 200 表示审计 API 已返回业务响应，界面按 `status` 或同步结果字段判断任务成败。

## 工具展示用途

平台和场景的工具创建、编辑接口都在请求体顶层接收 `display_purpose`。`query` 对应「数据查询」，
`analysis` 对应「数据分析」。新建缺省为 `query`，编辑时省略会保留当前用途，提交其他值返回 HTTP 400。
工具列表和详情都在顶层返回有效用途。存量记录的新字段为空时显示为「数据查询」，用途可在工具编辑时显式设置。
用 `display_purpose` 控制文案和展示，用 `config.output_config.response_mode` 识别同步或异步，两种执行方式均可搭配任一种用途。

## 同步 JSON 与分页

`POST /sample-tool/execute/` 使用已有的 `params.tool_variables`。广场主动查询传 `record_history: true`。分页保留上次提交的范围和实际条件，只覆盖工具声明的分页变量并传 `record_history: false`。存量同步客户端可省略 `record_history`。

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

首次查询与翻页沿用相同的结果形状。纯 JSON 的直接响应沿用旧契约，历史 ID 从执行列表取得。正式同步纯 JSON 的历史保存状态和输入摘要，详情的 `result` 为 `null`，页面应直接渲染当次提交返回的结果。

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

同步执行或完整调试返回 `err_type=request_error` 时，按失败处理并展示外层 `message`。例如三方返回 HTTP 200 但附件转存失败，`status_code` 仍为 200，完整调试保留 `execution_id`，附件列表为空。

同步文件结果返回 `execution_id` 和 `attachments`。纯文件的 `result` 示例为 `null`，混合结果同时提供结构化 `result`。分页设置 `record_history: false` 时不新增用户可见历史。若该页返回文件，仍为该次文件生成独立的父执行记录，通过该页响应返回的 ID 访问。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "execution_id": "1c283151-a634-4d0b-baa6-7b77c60c1902", "status_code": 200, "result": null,
    "attachments": [
      {"attachment_id": "90b2a746-a5cf-4cb0-8750-e801abdb0416", "filename": "report.md", "content_type": "text/markdown", "size_bytes": 128, "previewable": true, "export_formats": ["pdf"]}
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
      {"attachment_id": "490fa6e2-5b8e-44af-af9b-cb02553eed65", "filename": "details.zip", "content_type": "application/zip", "size_bytes": 2048, "previewable": false, "export_formats": []}
    ]
  }},
  "message": null, "request_id": "sample-mixed", "trace_id": null
}
```

## 异步广场执行

`POST /sample-tool/execute/` 提交当前范围和实际表单值。工具保存的 `output_config.response_mode` 决定分支。异步任务总是保留执行记录。用户可分别打开多次独立提交的结果。页面恢复时可以立即读取一次详情，后续刷新建议结合工具配置的轮询节拍，避免持续以高于后台轮询频率的周期请求。工具使用者拿不到轮询配置时，可从每 10 秒刷新一次起试，终态即停止。

```json
{
  "scope_type": "scene", "scope_id": "17",
  "params": {"tool_variables": [
    {"raw_name": "employee", "value": "alice"},
    {"raw_name": "project", "value": "sample-project"},
    {"raw_name": "account", "value": "sample-account"},
    {"raw_name": "analysis_period", "value": [1793462400000, 1794067200000]}
  ]}
}
```

受理后返回 HTTP 200。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "response_mode": "async", "execution_id": "a021f4e2-470b-4569-b9cb-6449490f2ffa", "status": "processing", "message": ""
  }},
  "message": null, "request_id": "sample-accepted", "trace_id": null
}
```

异步提交返回本地 ID 和当前状态。`submitting` 或 `processing` 的 `data.data.message` 为空字符串。即时进入 `failed` 或 `submit_unknown` 时，可以直接展示该字段中的失败说明。

```json
{
  "result": true, "code": 0,
  "data": {"tool_type": "api", "data": {
    "response_mode": "async", "execution_id": "9e4b4ba3-0bc4-44c3-ba74-7e774881849c", "status": "submit_unknown",
    "message": "没有取得可用于轮询的受理回执"
  }},
  "message": null, "request_id": "sample-submit-unknown", "trace_id": null
}
```

完整调试和正式执行取得上游任务 ID 后，前端只需用原 `execution_id` 查看状态。后端按以下顺序处理每次查询，无需配置 HTTP 重试码。

1. 到达原截止时间后以 `timed_out` 结束。
2. 即便 HTTP 非 2xx，也读取 JSON 的 `status_path`。命中 `failure_values` 才表示上游任务明确失败，优先于附件。例如配置失败值为 `FAILURE` 时，HTTP 500 携带 `{"data":{"status":"FAILURE"}}` 且路径为 `data.status`，任务结束为 `failed`。
3. 其余非 2xx（包括携带成功状态的响应）、网关空响应、网络中断保持 `processing`。后端按原间隔继续查同一个任务，不重新提交、不延长时限。仅返回错误信息而未给出失败状态的非 2xx 可能持续查询至超时。
4. HTTP 2xx 命中 `success_values`、返回有效纯文件或未带状态的混合结果时，发布成功后完成。其他未匹配的状态继续等待。2xx 常规 JSON 缺少状态字段、结果解析或大小限制等不可恢复的协议错误仍会结束执行。

单步试调仍只请求一次。常见 Word、Excel 和 PowerPoint 报告可直接按媒体类型识别。HTML 须明确声明为附件。

## 历史与详情

上游通过 `multipart` 返回多个文件时，详情的 `attachments` 每项对应一个文件。按各自的 `attachment_id` 下载，只有 `previewable=true` 时展示预览入口。上游直接返回 ZIP 时按一个附件展示。

附件菜单按每个文件的 `export_formats` 显示。字段缺失或为空数组时只提供源文件下载。

- **导出源文件**直接请求 `GET /execution_attachments/{attachment_id}/`。预览仍传 `disposition=inline`。
- **导出 PDF** 仅当列表包含 `pdf` 时显示，使用同一地址加 `?export_format=pdf`。该参数始终下载 PDF，按响应头取文件名。Markdown、HTML 正文默认最多 1 MiB，原生 PDF 直接下载。转换失败时按 JSON 错误提示，保留源文件下载入口。

历史列表支持 `sort=submitted_at`（提交时间升序）、`sort=-duration_ms`（耗时降序）和组合排序 `sort=-duration_ms,-submitted_at`。默认按提交时间倒序，在途记录的耗时计算到查询时刻。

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

`GET /executions/{execution_id}/` 从记录本身确定访问权限，详情和附件请求只需对应的 ID。历史按登录人、命名空间及对原范围的当前权限过滤。其他用户的记录、越界 ID 或已失去权限的记录在详情与附件入口按不可见处理。可回填条件来自 `input_summary` 中 `refillable` 为 true 的可见值。隐藏条件显示「已隐藏」，不含 `value`。工具更新后，历史和详情也遮蔽后来改为隐藏的字段，并将已删除字段标记为不可回填。附件只在成功终态可读。

| 状态 | 界面行为 |
| --- | --- |
| `submitting`、`processing` | 显示进度，继续刷新同一个 ID 的详情 |
| `succeeded` | 分别判断 `result` 和 `attachments`，展示已保存的内容 |
| `failed` | 显示 `message` |
| `timed_out` | 异步任务等待超时，或同步执行未能及时写入终态。展示 `message`，上游结果可能未知，避免自动重提 |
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
        {"attachment_id": "90b2a746-a5cf-4cb0-8750-e801abdb0416", "filename": "report.md", "content_type": "text/markdown", "size_bytes": 128, "previewable": true, "export_formats": ["pdf"]}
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

保存异步配置和完整调试时，`poll_interval_seconds` 必须小于 `timeout_minutes × 60`。截止时刻不再发起轮询。

三种调试共用 `POST /tool_execute_debug/`。请求体提供 `tool_type`、`config` 和 `params`。管理页按下表传参。场景 ID 示例为 17，编辑已有工具时调试须传该工具的 `uid`。平台管理需平台管理权限，场景管理需所属场景管理权限。

| 请求 | 平台管理 | 场景管理 |
| --- | --- | --- |
| 数据源目录 GET | 无范围 | 查询参数 `scene_id=17` |
| 草稿候选 POST | `data_source_uid` 和 `params` | 另传顶层 `scene_id: 17` |
| 提交、轮询、完整调试 POST | 无范围 | 顶层 `scene_id: 17` |
| 新建或编辑 | `/platform/`，通过 `visibility` 配置可见范围 | `/scene/`，顶层 `scene_id: 17` |
| 调试历史 GET | `source=debug&scope_type=` | `source=debug&scope_type=scene&scope_id=17` |

历史列表按需追加 `tool_uid`。查询执行详情或附件时只传相应 ID，后端按记录归属鉴权。

排查失败时，查看执行详情的 `upstream_response.submit`（同步调用或异步提交）和 `upstream_response.poll`（最近一次轮询）。例如上游拒绝提交时，详情中可以看到更多字段错误。

```json
{
  "upstream_response": {
    "submit": {
      "http_status": 400,
      "response": {"error": {"message": "参数错误", "details": [{"field": "start_time"}]}},
      "response_truncated": false
    }
  }
}
```

旧记录返回 `{}`，未发生的阶段不返回。未收到 HTTP 响应时 `http_status` 为空。排查快照保留三方原始 JSON，包括任务 ID、状态及错误详情。后台请求和轮询配置不通过详情接口返回。超出排查预算时仅返回状态码、原始字节数 `response_bytes` 和 `response_truncated: true`。文件不在此重复返回。界面继续按 `status`、`message`、`result`、`attachments` 展示，无需解析三方字段。

`params.debug_stage` 可取 `submit`、`poll`、`full`，默认 `full`。管理界面应显式传阶段。单步各发一次上游请求，返回 `data.data.debug_stage`、上游 `http_status`、`result` 和 `attachments`。单步附件仅有文件元信息。单步、同步完整调试和混合附件的 JSON 均按原样返回。完整调试记录在 `source=debug` 的个人历史，供回读和采纳。

配置校验失败时先看错误消息里的字段路径。例如 `input_variable.0.time_range_select.split_config.start_field` 表示第一个时间范围字段缺少有效的开始参数名，应检查组件配置。实际时间值由 `params.tool_variables` 提交，修改时间值不能修复参数名错误。

```mermaid
sequenceDiagram
    participant UI as 管理界面
    participant API as 审计 API
    UI->>API: POST debug_stage=submit
    API-->>UI: 提交样例，供配置受理字段
    UI->>API: POST debug_stage=poll 携带 poll_params
    API-->>UI: 查询样例或文件元信息
    UI->>API: POST debug_stage=full 携带完整草稿，场景管理带 scene_id
    API-->>UI: 完整调试的 execution_id
    UI->>API: GET /executions/{execution_id}/
    API-->>UI: 调试状态、结果和可访问附件
    opt 完整调试成功并采纳
        UI->>API: 保存工具，采纳样例时带 last_debug_execution_id
        API-->>UI: 校验归属、范围及配置后保存
    end
```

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

轮询 URL 路径仅支持已声明的 `{参数名}` 占位符，不支持转义花括号、格式说明符或转换标记。IEOP POST 的 `body.data` 会尝试按 JSON 解包，因此不能绑定轮询映射、动态选值及其依赖；普通输入仍沿用原有解包行为。

`params.poll_params` 是对象数组。每项必填 `position`、`name` 和非 `null` 的 `value`。`position` 可取 `path`、`query` 或 `body`。保存配置时的固定路径值与试调路径值均须是非空字符串或整数，且不能为 `.` 或 `..`。Query 和 Body 值仍按各自位置接收 JSON 值。按 `poll_request.parameters` 的位置和名称组合各填一项。不同位置的同名参数可填不同值。轮询 Query 参数、提交时的动态选值及其依赖的 Query 参数都不能与各自 URL 中已有的查询参数重名，即使 URL 中的值为空。使用 IEOP 认证时，提交和轮询的 GET 地址中不能直接填写 `app_code`、`app_secret`、`operator`。轮询的 GET Query 或 POST Body 中不能映射 `app_code`、`app_secret`、`operator`，这些参数由认证组件写入。缺项、多项、重复组合或非法值均返回 400。没有轮询参数时传空数组。可先省略任务 ID 提取、状态和结果映射。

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
  "params": {"debug_stage": "poll", "poll_params": [
    {"position": "path", "name": "task_id", "value": "sample-upstream-task"}
  ]}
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

完整调试使用正式配置。轮询复用提交认证，URL 必须同源。配置界面的轮询间隔最小 10 秒，最大 3600 秒，默认 10 秒。等待上限为 1 至 10080 分钟。参数位置为 `path`、`query`、`body`。参数来源为 `task_id`、`submit_response` 或 `literal`。提交响应字段使用 `path`，固定值使用 `value`。GET 轮询使用路径和查询参数。

异步成功时，默认将完整的轮询 JSON 写入 `result`，包括任务 ID 和状态。已有工具显式配置 `poll_response.result_path` 时，仍按路径提取展示结果，`upstream_response.poll.response` 保留完整回包。显式路径缺失会使 JSON 或混合响应失败，路径值为 JSON `null` 可以成功。纯文件响应不依赖结果路径。

```json
{
  "tool_type": "api", "uid": "sample-tool", "scene_id": 17,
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
          "status_path": "data.status", "success_values": ["SUCCESS"], "failure_values": ["FAILED"], "result_path": "data.result"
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
    "response_mode": "async", "execution_id": "32d74c6a-3efc-4905-a52c-ff47897ea5b9", "status": "processing", "message": ""
  }},
  "message": null, "request_id": "sample-debug-full", "trace_id": null
}
```

异步完整调试用提交响应中的 `status` 和 `message` 处理即时终态，进行中则按原 ID 查询详情。扩展同步完整调试返回当次结果和 `execution_id`，用执行详情的 `status` 和 `message` 判断本次调试是否成功，并据此启用样例采纳。`status_code` 记录已取得的上游 HTTP 状态，未取得响应时为 500。上游返回 200 后，读体或附件转存仍可能失败；成功的 JSON 结果也可能是 `null`。

首次调试可由实际响应识别文件，`config.output_config.result_schema.kind` 可以先省略。采纳时使用实际结果类型 `json`、`files` 或 `mixed`，JSON 字段树保存到 `config.output_config.result_schema.tree_data`。存量调用在省略调试阶段、范围及工具 UID 且使用普通同步配置时，继续返回旧同步 JSON。

保存工具时可用 `config.output_config.last_debug_execution_id` 引用本人的成功完整调试。创建时使用未关联工具的草稿样例，编辑时新选样例须属于当前工具。样例须与工具的命名空间、管理归属及产物类型相符。修改输出分组等配置无需重新调试。

协作编辑时可以沿用工具已采纳的样例 ID。其他管理员可以维护工具配置，但不能通过这个 ID 读取原调试人的个人记录或下载附件。

平台工具保存不传范围，`visibility` 决定工具对谁可见。场景工具保存传所属 `scene_id`。工具和引用的数据源须在启用场景中具有共同的可见范围。

## 共享数据源

平台侧先登记启用的数据源，通过场景绑定授予使用范围。`GET /data_sources/?scene_id=17` 供管理表单读取已授权且启用的数据源及依赖，仅返回 `uid`、`name` 和 `parameter_schema`。依赖的 `value_type` 是可选兼容元数据，声明时原样返回，省略时不补齐。它不决定校验或 SQL 绑定类型。

- 内置依赖按 `source.field_category` 解析。`number_input` 传数字，`time_select` 传毫秒整数。`time_range_select` 用参数声明中的 `split_config` 拆分 SQL 绑定名，工具输入字段里的同名配置独立指定上游参数名。
- `single_person_select` 传单个 RTX。`person_select` 的 `source.multiple=true` 表示列表，每个 RTX 去除首尾空白后，SQL 接收人员列表，上游 API 接收逗号串。存量单人声明继续支持单人值。多选下拉仅兼容存量配置。
- 平台依赖只声明 `source.kind=platform` 和 `uid`，按父候选实际类型绑定，工具引用和平台依赖均不配置多选。当前平台数据源组件为单选。
- 候选查询按每个依赖自己的 `required` 判断是否必填。选填空值不生成 SQL 绑定，模板应按变量是否存在决定是否拼接对应条件。

工具的动态单选定义使用 `field_category: "dynamic_select"`。`data_source.uid` 引用数据源 UID，`data_source.param_bindings` 的键为 `parameter_schema[].name`，值为工具配置内对应字段的 `raw_name`。候选请求的 `params` 使用依赖名作键，取绑定字段的当前表单值。已保存工具只允许查询可见的动态选择器，仅接受实际绑定的依赖。直接查询隐藏字段返回 404。隐藏依赖与正式执行共用默认值权限校验，不能通过省略或清空参数绕过限制。正式执行和完整调试提交 `params.tool_variables`，由后端按绑定再次查询并校验所选值。

动态单选提交到上游的参数由 `position` 和 `var_name` 共同确定。同一位置内，动态字段及其绑定的前置条件均不能与其他输入、时间拆分字段、启用的分页参数或 IEOP 自动写入的认证参数同名。时间范围按拆分后的起止参数名分别检查。不同位置可同名。执行时每个 `tool_variables` 元素都需要 `raw_name` 和 `value`，缺失时返回 400 并标出字段路径。

共享数据源使用场景授权。正式候选仅支持 `scene` 和 `cross_scene`。通过工具权限校验后，数据源在当前范围不可见时返回 404，系统或跨系统范围没有可用的场景数据源。没有动态字段的存量工具仍可沿用已授权的系统范围。平台管理员可以在管理草稿省略范围，候选仍须关联有效场景。

带动态单选字段的平台工具仅支持 `all_scenes` 或 `specific_scenes`。创建、修改 API 执行配置或调整 `visibility` 时，工具、各动态字段引用的数据源及其依赖须至少共享一个启用场景。范围类型不符返回 400。无交集时保存失败并回滚本次改动。

候选数据包含 `value` 和 `label`。单选人员非空时只接受一个 RTX 字符串。存量 `person_select` 单人依赖仍兼容单元素列表，多人依赖也兼容逗号分隔的人员值。

```json
{
  "result": true, "code": 0,
  "data": [
    {
      "uid": "350a143e-09fa-4b08-87b8-01e444024d91", "name": "示例项目账号",
      "parameter_schema": [
        {"name": "operator", "required": true, "source": {"kind": "builtin", "field_category": "single_person_select"}},
        {"name": "project_id", "required": true, "source": {"kind": "platform", "uid": "62fa0e20-650f-4069-b5e4-5056608cf0c6"}},
        {"name": "time_range", "required": true, "source": {"kind": "builtin", "field_category": "time_range_select"}, "split_config": {"start_field": "start_time", "end_field": "end_time"}}
      ]
    }
  ],
  "message": null, "request_id": "sample-data-sources", "trace_id": null
}
```

上例可将 `data_source.param_bindings` 配为 `{"operator": "employee", "project_id": "project", "time_range": "analysis_period"}`。

`POST /data_sources/query/` 有两种互斥的定位方式。管理表单在新建和编辑时都使用 `data_source_uid`，正式使用时传 `uid`、`raw_name` 和当前范围。两种请求均把依赖值放在 `params`。查询成功时完整返回 BKBase 返回的候选，SQL 可按业务配置 `LIMIT`。

只把当前数据源声明的参数放入 `params`。例如「游戏业务」的 `parameter_schema=[]`，即便表单选了人员，也只传 `{"data_source_uid":"<业务源 UID>","params":{}}`。当「业务账号」声明 `rtx`、`gameid` 两项依赖时，若工具绑定关系为 `{"rtx":"user4","gameid":"cc_id"}`，候选请求传 `"params":{"rtx":"alice","gameid":820}`。工具字段名 `user4` 仅用于读取表单值，不能当作依赖名发送。

例如，依赖 `operator` 绑定到单选人员字段 `rtx` 时，候选查询传 `params.operator = "alice"`。完整调试和正式执行传 `{"raw_name":"rtx","value":"alice"}`，选定的账号另传 `{"raw_name":"openid","value":"account-1"}`。这两个值都用字符串。

正式查询下级候选前，后端会按依赖顺序检查上级选值是否仍然有效。当前 `params` 已绑定的字段会自动复用。若上级查询还需要其他可见字段，用 `parent_values` 按工具字段的 `raw_name` 补充。没有额外依赖时省略该对象。

例如账号只依赖业务，业务又依赖表单里的负责人 `employee`。负责人可见时，查询账号传 `{"params":{"cc_id":"590"},"parent_values":{"employee":"alice"}}`，其余定位和范围字段照常传入。若负责人隐藏，后端按工具和依赖数据源共同可见的场景读取默认值。跨场景取值一致时使用该值，存在分歧时仅尝试原始默认值。如果原始值无权使用，请切换到具体场景查询。不能用 `parent_values` 指定隐藏字段、覆盖直接依赖或传入无关字段。草稿查询仍只用 `params`。

平台数据源 SQL 可以用 `{{ date_format(-1, '%Y%m%d', 'int') }}` 生成昨天的整数分区值，也可以用 `{{ date_format(-1, 'epoch_ms') }}` 生成昨天零点的毫秒时间戳。偏移以服务时区的自然日为单位，同一次渲染共用一个日期基准。格式使用 Python `strftime`，默认 `%Y%m%d`。默认输出类型自动推断，日期字符串会自动加 SQL 引号，`epoch_ms` 默认输出整数。由该函数生成的日期无需在参数声明和候选请求中传递。

```mermaid
flowchart TD
    A[人员、时间范围或上游选项变化] --> B[清空依赖这些值的下游选项]
    B --> C{当前必填依赖齐全}
    C -->|是| D[按当前表单值查询候选]
    C -->|否| E[等待填写依赖]
    E --> C
    D --> F[仅使用对应当前条件的响应]
    F --> G[选取候选，继续刷新依赖它的下游字段]
    G --> H[提交整组表单值]
    H --> I[后端按依赖顺序重查并校验已选值]
    I -->|有效| J[执行或完整调试]
    I -->|已失效| K[按错误字段清空并重新选择]
```

从历史回填条件时也走同样的依赖顺序。请求若并发返回，只使用当前依赖值对应的候选结果。后端校验会先检查上游选中的动态值，即使旧的下游值仍能查出，也不能继续使用已失效的父候选。

### 正式使用

通过 `uid + raw_name` 按已保存工具的实际绑定查询。上下架只影响广场展示，不切换候选查询权限。用户须有当前范围的使用权限，工具和数据源须在所选范围内共享一个启用场景。

```json
{
  "uid": "sample-tool", "raw_name": "account", "scope_type": "scene", "scope_id": "17",
  "params": {"operator": "alice", "project_id": "sample-project", "time_range": [1793462400000, 1794067200000]}
}
```

### 管理草稿

```json
{
  "data_source_uid": "350a143e-09fa-4b08-87b8-01e444024d91", "scene_id": 17,
  "params": {"operator": "alice", "project_id": "sample-project", "time_range": [1793462400000, 1794067200000]}
}
```

两类请求使用同一个结果结构。没有匹配候选时 `items` 为空数组。`label` 用于展示，数据源返回空字符串、纯空白或 `NULL` 时，后端用 `value` 的文本形式补齐。`value` 由数据源给出，可以是字符串、数字或布尔值。查询下游候选和提交执行时都回传 `value` 原值，例如数字 `590` 直接传 `590`。后端按当前授权范围和依赖重查候选。通过后，JSON 请求体保留该值的原类型，路径和查询参数按 HTTP 规则编码。

```json
{
  "result": true, "code": 0,
  "data": {"items": [{"value": "sample-account", "label": "示例账号"}, {"value": 590, "label": "示例数字账号"}]},
  "message": null, "request_id": "sample-candidates", "trace_id": null
}
```

## 文件与错误

`GET /execution_attachments/90b2a746-a5cf-4cb0-8750-e801abdb0416/?disposition=inline` 读取可预览文件。默认 `disposition=attachment`。预览和下载返回同一份源文件，响应头 `Content-Disposition` 决定内联展示或下载。

默认允许预览 Markdown、HTML、纯文本、JSON 及 PNG、JPEG、GIF、WebP 图片。CSV、原生 PDF 和 ZIP 默认仅下载。环境配置可以调整，前端以附件的 `previewable` 和自身渲染能力决定是否显示预览入口。`previewable=false` 时，即使请求 `inline`，响应仍为 `attachment`。是否提供 PDF 导出单独看 `export_formats`。

```http
HTTP/1.1 200 OK
Content-Type: text/markdown
Content-Disposition: inline; filename="report.md"

# 示例报告
```

未登录的请求会被拦截。权限变化、父记录软删除及未知文件均按归属校验。请求的 `Accept` 可以使用 `application/octet-stream` 或文件媒体类型。读取成功时 `Content-Type` 为实际文件类型。文件读取异常返回 HTTP 500 和平台 JSON 错误信封。使用文件响应前先判断 HTTP 状态。附件存放于已确认私有的 BKRepo，审计鉴权并校验长度后按块返回文件。所有内联附件响应均带有 `Content-Security-Policy: sandbox`，ZIP 只提供下载。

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
| 异步工具 | 使用配置中的候选依赖和时间范围提交；离开或刷新后通过原执行恢复；从结果打开报告并下载文件。 |
| 旧同步查询 | 旧客户端的响应形状不变；主动查询写历史，分页不新增历史，历史可回填可见参数。 |
| 管理端调试 | 单步不写历史，完整调试记一条。平台不传范围，场景带 `scene_id`。其他编辑者可沿用已采纳样例，不能新采纳他人的样例。 |
| 动态候选 | 依赖变化会清除下游值，候选只返回当前范围内的 `value` 和 `label`；后端拒绝已失效的父选项。 |
| 展示用途 | `query` 和 `analysis` 均可搭配 `sync` 和 `async`。新建缺省 `query`，编辑省略用途保持原值，非法枚举返回 400。 |
| 失败与权限 | 提交未知不自动重发；超时、失败不会展示为成功。其他用户及无当前权限的用户不可读取执行或附件。 |

首次业务联调按工具实际配置核对上游调用权限、候选数据源及附件读取权限。
风险自动触发和 AI/MCP 异步不在一期范围。
