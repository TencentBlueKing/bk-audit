# 审计中心后端（bk-audit backend）

## 快速导航

| 文档 | 说明 |
|------|------|
| [进程架构设计](docs/app_desc_design.md) | Worker 分层、队列设计、新任务接入和 RabbitMQ 连接规划 |
| [AI 助手可观测性](docs/ai_assistant_observability.md) | AI 助手的监控、日志、指标设计 |
| [API 接口与环境配置](docs/api_endpoints_env.md) | 接口地址、环境变量说明 |
| [测试指南](docs/testing.md) | 单元测试运行方式与规范 |
| [Pre-commit 配置](docs/pre-commit.md) | 代码提交前的检查与格式化 |

## 项目结构

```
src/backend/
├── app_desc.yaml          # 进程部署描述（Worker、Web、Beat 等）
├── settings.py            # Django 项目配置入口
├── config/                # 环境配置（default / dev / stag / prod）
├── apps/                  # Django 业务应用
├── services/              # 服务层（web / puller）
├── api/                   # 外部 API 调用封装
├── core/                  # 公共基础模块（中间件、序列化器、工具等）
├── docs/                  # 后端专用文档
├── tests/                 # 单元测试
├── support-files/         # 部署支撑文件（supervisor、apigw、iam 等）
└── evals/                 # AI 能力评测
```

## 本地开发

```bash
# 安装依赖
pip install -r requirements.txt -r requirements_dev.txt

# 数据库迁移
python manage.py migrate

# 启动开发服务器
python manage.py runserver

# 启动 Celery Worker（本地调试）
python manage.py celery worker -O fair -l info -Q celery,default -P gevent -c 4 -E
```

## 相关配置

- **Python 版本**：见 `runtime.txt`
- **依赖管理**：`pyproject.toml` + `pdm.lock`（生产依赖见 `requirements.txt`）
- **部署描述**：`app_desc.yaml`（详见 [进程架构设计](docs/app_desc_design.md)）

## 浏览器会话与跨域

审计使用 Django 会话保存 CSRF 密钥。页面初始化时调用 `GET /` 获取 `data.csrf_token`，在页面内存中保存令牌。浏览器后续用会话 Cookie 和 `X-CSRFToken` 发送受保护的请求。独立的 CSRF Cookie 不参与这条链路。会话更新后，旧页面遇到 CSRF 校验失败（HTTP 403）时可以刷新页面重新获取令牌。

| 环境变量 | 用途 |
| --- | --- |
| `BKAPP_CORS_ALLOWED_ORIGINS` | 允许哪些 Web 来源从浏览器跨域读取 API 响应，包括携带会话凭据的请求 |
| `BKAPP_CSRF_TRUSTED_ORIGINS` | 允许哪些跨源 Web 页面发起受 CSRF 保护的会话请求，Django 仍会校验令牌 |

两项都用逗号分隔的完整 Origin，包括协议、主机和非默认端口，例如 `https://web.example.com,https://dev.example.com:8082`。跨源发起会话请求的 Web 入口应同时出现在两项配置中。正式环境只配置实际使用的 Web 来源，联调环境可额外配置本地调试来源。

联调环境可单独设置 `BKAPP_TRUSTED_DEV_HOSTS=dev.example.com,local.example.com`。只填写可信的完整主机名，使用英文逗号分隔，不支持通配符或 IP。指定主机的 HTTPS 来源可使用任意端口（1–65535），同时适用于 CORS 和 DRF 会话接口的 CSRF Origin 校验。请确保这些端口上的服务均可信。Token 校验和 Django Admin 的 CSRF 策略保持不变。该配置默认关闭，正式环境请留空。
