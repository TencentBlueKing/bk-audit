# 审计工具

工具广场与管理端通过该模块执行工具、配置和调试 API 工具。存量同步响应保持原契约，
异步 API 工具用同一入口提交，通过执行历史和详情恢复进度。

## 接入文档

- [API 工具前端联调指南](docs/frontend_integration.md)：提交、状态、恢复、历史、附件、调试和联调验收。
- [BKOP Swagger](https://bkaudit-api.bkop.woa.com/swagger/)：按操作查看字段、响应和错误格式。

## 实现边界

- `resources.py` / `serializers.py` / `openapi.py`：HTTP 协议及兼容入口。
- `async_execution.py` / `tasks.py`：短提交、持久化轮询配置和按原任务 ID 查询。受理未知不补发提交。
- `executions.py`：执行历史、状态写入、结果和附件访问；文件解析由同步、异步共同使用。
- `data_sources.py`：根据授权范围和表单依赖查询共享候选。

一期仅包含广场与管理端手动执行，不向 AI/MCP 或风险自动触发开放异步执行。
