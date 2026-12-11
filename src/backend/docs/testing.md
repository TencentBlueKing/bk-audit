# 单元测试与本地中间件

## 推荐流程

```bash
make test-deps-up
make test
make test-deps-down
```

`make test` 运行不带 `special` 标记的常规测试，不收集覆盖率，仍包括真实 RabbitMQ/Celery 集成用例。`make test-cov` 同样运行常规测试，并写出终端缺失行和 `coverage.xml`。CI 的 regular 套件使用 `make test-cov`，并加上 `-n 2 --dist loadfile`：同一个文件留在同一个 worker，Celery 集成测试不会被拆开。使用 `-n` 并行时，必须显式通过 `BKAPP_PYTEST_XDIST_REDIS_DBS`（如 `0,1`）为各 worker 分配互不重叠且不与其他 worktree 冲突的 Redis 逻辑库，同时按 worker 自动追加 key 前缀和 `CELERY_TEST_QUEUE_PREFIX`。`make test-special` 只运行专项测试，完整验证使用 `make test-all`，顺序运行常规与专项。缺少所需中间件时测试会失败，不会静默跳过。

本地已经建过测试库时，加上 `--reuse-db` 可跳过建库和迁移：

```bash
make test TEST_ARGS=--reuse-db
```

迁移或表结构变化、跑过全库 `flush` 的原生 `TransactionTestCase`（如 `special` 套件）、或上次测试中途异常中断后，复用库可能缺失数据迁移种子，使用 `--create-db` 重建一次测试库：

```bash
make test TEST_ARGS="--reuse-db --create-db"
```

### 事务测试基类

常规测试若因 `assert_detached()`、真实提交或行锁必须脱离外层事务，优先继承 `tests.base.FastTransactionTestCase`。它在 `flush` 时跳过重复的 `post_migrate` 信号，并按迁移完成时的快照插回种子表。确实需要重放 `post_migrate` 副作用的用例，在测试类上设置 `fast_flush = False` 或继续使用原生 `TransactionTestCase`。若新增 `RunPython` 数据迁移向新表写入了其他测试共同依赖的种子行，需将该模型同步补入 `src/backend/tests/base.py` 的 `_seed_models()`。

测试中间件使用 `restart: unless-stopped`。首次执行 `make test-deps-up` 后，Docker daemon 重启时会自动恢复容器；Docker Desktop 本身仍需配置为登录后启动。执行 `make test-deps-down` 会删除容器，之后需要重新执行 `make test-deps-up`。

## ARM 环境

官方 MySQL 5.7 镜像仅提供 amd64 架构。Apple Silicon 或其他 arm64 Docker 环境无法运行 amd64 模拟时，使用 ARM MySQL 5.7 镜像：

```bash
TEST_MYSQL_IMAGE=biarms/mysql:5.7 \
TEST_MYSQL_PLATFORM=linux/arm64 \
make test-deps-up
```

GitHub Actions 使用 x86 runner 和官方 `mysql:5.7.44` service，不受本地 Compose 镜像配置影响。

## 不使用 Docker

可自行部署 MySQL 5.7、Redis 6 和 RabbitMQ 3.7.18，并在 `config/local_settings.py` 中设置独立测试库、`CELERY_TEST_BROKER_URL` 和 `CELERY_TEST_QUEUE_PREFIX`。普通 `BROKER_URL` 与真实测试 Broker 相互独立。

## Worktree 隔离

建树时为后续运行和测试准备配置与依赖。先核对已有配置，再从用户确认的本地开发环境补齐。需要 `.env` 或 `config/local_settings.py` 时，核对目标环境，准备受 Git 忽略的独立文件。先根据当前分支的 Python 版本、依赖文件和环境实际安装情况核对 `.venv`，一致时可复用，需要更新依赖时在当前 worktree 准备独立环境。来源或资源不明确时，在交接中说明具体缺口。

每个 worktree 必须使用不同的 `DATABASES["default"]["TEST"]["NAME"]` 和 `CELERY_TEST_QUEUE_PREFIX`。Redis 使用本 worktree 独立的 `REDIS_DB`；`REDIS_KEY_PREFIX` 仅作额外命名隔离，不能替代 DB 隔离。项目同时存在直接 Redis 客户端，不能假定所有访问都经过 Django cache 的 key prefix。

多个 worktree 可以共享同一个 RabbitMQ Broker，但不能共享 `CELERY_TEST_QUEUE_PREFIX`，否则并发测试可能消费其他 worktree 的任务。

开始有状态验证前，核对本次进程使用的测试库、队列前缀，以及缓存、直接 Redis 客户端和普通开发 Broker（如使用 Redis）的实际实例与 DB。部分 Redis 客户端在设置导入时按环境变量初始化，需在启动前设置独立的 `REDIS_DB`，并核对 `.env`、进程环境变量和 `local_settings.py` 的覆盖关系。本地使用 `-n` 并行时，通过 `BKAPP_PYTEST_XDIST_REDIS_DBS` 分配本 worktree 专享的空闲逻辑库，不要在 `config/local_settings.py` 中硬覆盖 `REDIS_DB` 或 `CACHES` 的 Redis DB，避免覆盖 `config/default.py` 按 worker 分配的逻辑库。检查 DB 是否可用时以对应实例和当前占用为准，记录时省略密码和完整连接串。

## 重置中间件

`make test-deps-reset` 会删除 Compose 的 MySQL 测试卷并重新创建中间件，只能用于本地测试环境。

## 默认端口

| 服务 | 端口 | 覆盖变量 |
| --- | --- | --- |
| MySQL | 3357 | `TEST_MYSQL_PORT` |
| Redis | 7963 | `TEST_REDIS_PORT` |
| RabbitMQ AMQP | 5672 | `TEST_RABBITMQ_PORT` |
| RabbitMQ 管理端 | 15672 | `TEST_RABBITMQ_MANAGEMENT_PORT` |

MySQL 镜像和平台分别通过 `TEST_MYSQL_IMAGE`、`TEST_MYSQL_PLATFORM` 覆盖。
Compose 会统一将 MySQL server 字符集设置为 `utf8mb4`，避免不同架构镜像的默认字符集差异影响数据迁移和单元测试。
