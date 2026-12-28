# 审计工具

工具广场通过该模块执行工具。管理端配置和调试 API 工具。同步 JSON 沿用原响应，
异步 API 工具经同一入口提交，使用审计侧执行 ID 恢复进度和查看结果。

## 接入文档

- [API 工具前端联调指南](docs/frontend_integration.md)涵盖正式执行、历史与附件、管理端调试和动态候选。
- [API 工具运维与可观测性](docs/observability.md)涵盖任务调度、监控口径和告警验收。
- 在当前审计后端的 `/swagger/` 按 HTTP 方法和完整接口路径查看契约，或从 `/api/schema/` 获取 OpenAPI。

## 实现边界

- [`resources/`](resources/) 和 [`serializers/`](serializers/) 由各自的 `__init__.py` 保留原有入口。工具管理、执行、历史附件和共享数据源分别在 `tool.py`、`execution.py`、`history.py`、`data_sources.py` 中维护。接口说明与异常响应随 Resource 声明，`openapi.py` 负责 Pydantic 可空字段兼容。
- `protocol.py` 统一判定旧同步、扩展同步、异步和试调协议。同步执行仅跟随同协议、主机和端口的重定向。
- `async_execution.py` 和 `tasks.py` 处理提交和轮询。受理后持久化本次轮询配置，Worker 按原上游任务 ID 查询。提交未知时停止处理本次提交。
- `executions.py` 编排执行记录和结果，`execution_state.py` 管理状态推进与终态发布，`execution_history.py` 按权限回读历史和附件。同步和异步使用同一文件解析逻辑。
- `data_sources.py` 根据授权范围和表单依赖查询共享候选，并校验所选值。
- `observability.py` 定义扫描与持久执行的监控字段。

一期仅包含广场与管理端手动执行，不向 AI/MCP 或风险自动触发开放异步执行。
