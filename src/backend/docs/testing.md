# 单元测试与本地中间件

## 推荐流程

以下启停命令适用于独占的本地测试栈。多个 worktree 共用中间件时，先用 `make test-deps-status` 核对现状，使用已有服务，按[共享 MySQL 排队](#共享-mysql-排队)运行重型测试。收尾只回收本任务的资源。

```bash
make test-deps-up
make test
make test-deps-down
```

`make test` 运行不带 `special` 标记的常规测试，不收集覆盖率，仍包括真实 RabbitMQ/Celery 集成用例。`make test-cov` 同样运行常规测试，并写出终端缺失行和 `coverage.xml`。CI 的 regular 套件使用 `make test-cov`，并加上 `-n 2 --dist loadfile`：同一个文件留在同一个 worker，Celery 集成测试不会被拆开。使用 `-n` 并行时，必须显式通过 `BKAPP_PYTEST_XDIST_REDIS_DBS`（如 `0,1`）为各 worker 分配互不重叠且不与其他 worktree 冲突的 Redis 逻辑库，同时按 worker 自动追加 key 前缀和 `CELERY_TEST_QUEUE_PREFIX`。`make test-special` 只运行专项测试，完整验证使用 `make test-all`，顺序运行常规与专项。缺少所需中间件时测试会失败，不会静默跳过。

本地 `pytest` 和 `manage.py test` 在加载 `config/local_settings.py` 后统一使用 MySQL 的 `read committed` 隔离级别，关闭 Celery eager 和 eager 异常传播。普通任务留在进程内队列，不投递到开发 Broker。需要立即执行的用例可在测试内显式开启并恢复 eager，真实 Worker 用例仍通过 `CELERY_TEST_BROKER_URL` 切换到测试 RabbitMQ。日常开发服务沿用个人配置。

本地已有结构与种子数据完整的专属测试库时，日常回归优先用 `--reuse-db` 减少重复建库。

```bash
make test TEST_ARGS=--reuse-db
```

迁移或表结构变化、跑过未恢复种子的全库或局部 `flush`、或上次测试中途异常中断后，复用库可能缺失数据迁移种子，使用 `--create-db` 重建一次测试库：

```bash
make test TEST_ARGS="--reuse-db --create-db"
```

### 事务测试

普通用例使用 `TestCase` 或 `@pytest.mark.django_db` 回滚数据。需要真实提交、行锁或 `assert_detached()` 时，测试类继承 `tests.base.FastTransactionTestCase`，pytest 函数使用 `@pytest.mark.usefixtures("fast_transactional_db")`。两者都在清库时跳过重复的 `post_migrate`，并按快照恢复迁移种子。

函数夹具独立管理数据库生命周期。不要和模块级或函数级 `django_db` 标记、`db` 或 `transactional_db` 夹具叠用。只有在写入范围明确且不涉及种子表时才用 `available_apps` 限制清库范围。

确实需要重放 `post_migrate` 副作用的用例，在测试类上设置 `fast_flush = False` 或继续使用原生 `TransactionTestCase`。若新增 `RunPython` 数据迁移向新表写入了其他测试共同依赖的种子行，需将该模型同步补入 `src/backend/tests/base.py` 的 `_seed_models()`。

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

可自行部署 MySQL 5.7、Redis 6 和 RabbitMQ 3.7.18，并在 `config/local_settings.py` 中设置独立测试库、`CELERY_TEST_BROKER_URL` 和 `CELERY_TEST_QUEUE_PREFIX`。

## Worktree 隔离

建树时为后续运行和测试准备配置与依赖。先核对已有配置，再从用户确认的本地开发环境补齐。需要 `.env` 或 `config/local_settings.py` 时，核对目标环境，准备受 Git 忽略的独立文件。先根据当前分支的 Python 版本、依赖文件和环境实际安装情况核对 `.venv`，一致时可复用，需要更新依赖时在当前 worktree 准备独立环境。来源或资源不明确时，在交接中说明具体缺口。

每个 worktree 必须使用不同的 `DATABASES["default"]["TEST"]["NAME"]` 和 `CELERY_TEST_QUEUE_PREFIX`。Redis 使用本 worktree 独立的 `REDIS_DB`；`REDIS_KEY_PREFIX` 仅作额外命名隔离，不能替代 DB 隔离。项目同时存在直接 Redis 客户端，不能假定所有访问都经过 Django cache 的 key prefix。

多个 worktree 可以共享同一个 RabbitMQ Broker，但不能共享 `CELERY_TEST_QUEUE_PREFIX`，否则并发测试可能消费其他 worktree 的任务。

开始有状态验证前，核对本次进程使用的测试库、队列前缀，以及缓存、直接 Redis 客户端和普通开发 Broker（如使用 Redis）的实际实例与 DB。部分 Redis 客户端在设置导入时按环境变量初始化，需在启动前设置独立的 `REDIS_DB`，并核对 `.env`、进程环境变量和 `local_settings.py` 的覆盖关系。本地使用 `-n` 并行时，通过 `BKAPP_PYTEST_XDIST_REDIS_DBS` 分配本 worktree 专享的空闲逻辑库，不要在 `config/local_settings.py` 中硬覆盖 `REDIS_DB` 或 `CACHES` 的 Redis DB，避免覆盖 `config/default.py` 按 worker 分配的逻辑库。检查 DB 是否可用时以对应实例和当前占用为准，记录时省略密码和完整连接串。

在 `src/backend` 运行以下只读自检。参数 `test` 让配置按单进程测试入口加载，不启动测试或建库。

```bash
DJANGO_SETTINGS_MODULE=settings .venv/bin/python - test <<'PY'
from urllib.parse import urlsplit
from django.conf import settings as s

db = s.DATABASES["default"]
cache = urlsplit(s.CACHES["default"]["LOCATION"])
print("MySQL", db["HOST"], db["PORT"], db["TEST"].get("NAME") or "test_" + db["NAME"], db["OPTIONS"]["isolation_level"])
print("Redis", s.REDIS_HOST, s.REDIS_PORT, s.REDIS_DB, "cache", cache.hostname, cache.port, cache.path)
print("Celery", urlsplit(s.BROKER_URL).scheme, "eager", s.CELERY_ALWAYS_EAGER, "queue", s.CELERY_TEST_QUEUE_PREFIX)
PY
```

核对测试库、Redis 实例与逻辑库、队列前缀和其他 worktree 没有冲突。普通测试应显示 `read committed`、`memory` 和 `eager False`。并行测试还需核对各 worker 的资源分配。

在随专题保留的本地记录中登记实际分配结果，避免唯一清单随临时树消失。复用、切换实例、变更并行度时同步更新。每项记录包含以下信息，省略密码和完整连接串。

| 归属 | MySQL | Redis | RabbitMQ | 回收条件与结果 |
| --- | --- | --- | --- | --- |
| 专题、worktree 路径、分支或提交 | 本地实例、实际测试库名及各 worker 库名 | 实例、逻辑 DB、专属键范围 | 实例、vhost、实际队列及 worker 前缀 | 哪次验证结束后可回收，保留原因或回读结果 |

### 共享 MySQL 排队

不同库名仍会竞争同一 MySQL 进程的内存。多人或多个 Agent 共用本机实例时，将全量测试、首次建库、`--create-db` 和大批迁移错开。macOS / Linux 上可让参与的 worktree 在各自的测试命令中指定同一把文件锁。以默认端口、同一用户为例，选择下面一条命令执行。

```bash
TEST_MYSQL_LOCK="$HOME/.bk-audit-mysql-3357.lock" make test-all
TEST_MYSQL_LOCK="$HOME/.bk-audit-mysql-3357.lock" make test TEST_ARGS="--reuse-db --create-db"
```

- 每个实例使用一个各参与者均可写的本地绝对路径。先核对实际实例和已有任务。直接运行 pytest、未指定同一路径的任务、其他主机上的进程都不会自动排队。
- `test`、`test-cov`、`test-special` 各自持锁到 pytest 退出，`test-all` 分两段排队。退出或中断会释放锁，保留空文件以免并发任务锁住不同文件。未设置变量时原命令不变。
- 锁不限制一次测试内部的 xdist 并行度。实例内存紧张时先用单进程，每个 worker 仍须独立分配测试资源。出现断连时先核对实例运行时间和容器日志，待服务恢复后再检查本树的迁移和种子数据，避免多个任务同时重建。

### 测试资源回收

临时验证结束、切换到另一套资源、移除 worktree 前，都要核对资源。长期专题仍需复用的资源登记保留原因和复核时机。移除 Git 工作树不会自动删除中间件里的资源。

1. **核对归属**。用 `git worktree list --porcelain` 对照登记、各树实际配置和历史运行记录。核查 xdist 派生资源、嵌套树和共享服务。名称含 `test`、长时间未更新、没有当前连接或目录消失，都不足以单独判定可删除。
2. **确认空闲**。检查本机测试、迁移、Celery worker 和其他客户端，再检查 MySQL 会话与事务、Redis 客户端、队列消费者和待处理消息。先结束自己的任务。发现其他使用者、未交接数据或归属不明时保留并记录。
3. **按清单逐项回收**。在授权范围内操作，执行前复核实例与精确名称。可重建的临时测试数据按需备份，需保留现场时先归档并校验。遇到并发变化或异常立即停止受影响项。

   | 资源 | 回收范围与复核 |
   | --- | --- |
   | MySQL | 只删除已确认退役的测试库，按实际名称逐个核对 worker 库。回查目标消失、其他库仍在。删除失败时保留错误与现场，不直接删除数据目录。 |
   | Redis | 仅删除可确认属于本任务的键。无法区分时保留，禁止清空共享 DB 或实例。回查目标键及其他使用者的占用。 |
   | RabbitMQ / Celery | 确认专属队列没有消费者、待投递或未确认消息，再按 vhost 和完整队列名回收。回查队列清单。 |
   | 专用容器 | 确认没有其他依赖，优先正常停止。删除容器和卷分别核对授权及数据保留要求。 |

4. **更新交接**。记录已回收项、回读结果、保留项及原因。对仍有待处理资源的工作树，先将记录放到树外可持续访问的位置。

## 重置中间件

`make test-deps-reset` 会删除 Compose 的 MySQL 测试卷并重新创建中间件。仅在确认整套本地环境独占且数据可丢弃时使用。多个 worktree 默认使用同一个 Compose 项目，回收单棵树时不要对共享栈执行 `test-deps-down` 或 `test-deps-reset`。

## 默认端口

| 服务 | 端口 | 覆盖变量 |
| --- | --- | --- |
| MySQL | 3357 | `TEST_MYSQL_PORT` |
| Redis | 7963 | `TEST_REDIS_PORT` |
| RabbitMQ AMQP | 5672 | `TEST_RABBITMQ_PORT` |
| RabbitMQ 管理端 | 15672 | `TEST_RABBITMQ_MANAGEMENT_PORT` |

MySQL 镜像和平台分别通过 `TEST_MYSQL_IMAGE`、`TEST_MYSQL_PLATFORM` 覆盖。
Compose 会统一将 MySQL server 字符集设置为 `utf8mb4`，避免不同架构镜像的默认字符集差异影响数据迁移和单元测试。
