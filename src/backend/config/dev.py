# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

import os
import sys

from blueapps.conf.log import get_logging_config_dict
from blueapps.conf.validators import EnvValidator

from config import RUN_VER

# KMS 注入的凭据（env 注入关闭时回落进程内缓存）
from core.kms import get_secret

# 环境变量检测
EnvValidator(RUN_VER).validate()

if RUN_VER == "open":
    from blueapps.patch.settings_open_saas import *  # noqa
else:
    from blueapps.patch.settings_paas_services import *  # noqa

# 本地开发环境
RUN_MODE = "DEVELOP"

# 自定义本地环境日志级别
# from blueapps.conf.log import set_log_level # noqa
# LOG_LEVEL = "DEBUG"
# LOGGING = set_log_level(locals())

# APP本地静态资源目录
STATIC_URL = "/static/"

# APP静态资源目录url
REMOTE_STATIC_URL = "%sremote/" % STATIC_URL

# 日常开发 Broker 与真实 Celery 测试 Broker 分离：普通本地任务可继续使用 Redis，
# 集成测试只在受控上下文内临时切换到与生产一致的 RabbitMQ。
BROKER_URL = os.getenv("BKAPP_CELERY_BROKER_URL", "redis://localhost:6379/0")
CELERY_TEST_BROKER_URL = os.getenv(
    "BKAPP_CELERY_TEST_BROKER_URL",
    "amqp://guest:guest@127.0.0.1:5672//",
)
CELERY_TEST_QUEUE_PREFIX = os.getenv(
    "BKAPP_CELERY_TEST_QUEUE_PREFIX",
    f"{APP_CODE}_test",
)
CELERY_TEST_TASK_TIMEOUT = int(os.getenv("BKAPP_CELERY_TEST_TASK_TIMEOUT", "30"))

DEBUG = True

LOGGING["formatters"]["verbose"] = get_logging_config_dict(locals())["formatters"]["verbose"]

if "bk_audit.contrib.bk_audit" in INSTALLED_APPS:
    INSTALLED_APPS = list(INSTALLED_APPS)
    INSTALLED_APPS.remove("bk_audit.contrib.bk_audit")

# 本地开发数据库设置
# USE FOLLOWING SQL TO CREATE THE DATABASE NAMED APP_CODE
# SQL: CREATE DATABASE `bk-cmdb-fast` DEFAULT CHARACTER SET utf8 COLLATE utf8_general_ci; # noqa: E501
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.mysql",
        "NAME": os.getenv("MYSQL_NAME", APP_CODE),
        "USER": get_secret("MYSQL_USER", "root"),
        "PASSWORD": get_secret("MYSQL_PASSWORD", ""),
        "HOST": os.getenv("MYSQL_HOST", "localhost"),
        "PORT": os.getenv("MYSQL_PORT", "3306"),
        "OPTIONS": {
            "charset": "utf8mb4",
        },
        # pytest 会独立创建测试库，不能依赖业务库的字符集配置。
        # 显式指定后可避免 MySQL 5.7 默认 latin1 导致中文迁移数据写入失败。
        "TEST": {
            "CHARSET": "utf8mb4",
            "COLLATION": "utf8mb4_general_ci",
        },
    },
}

# 跨域
CORS_ALLOW_CREDENTIALS = True
CORS_ALLOWED_ORIGINS = [origin for origin in str(os.getenv("BKAPP_CORS_ALLOWED_ORIGINS", "")).split(",") if origin]
CSRF_TRUSTED_ORIGINS = [origin for origin in str(os.getenv("BKAPP_CSRF_TRUSTED_ORIGINS", "")).split(",") if origin]

# 多人开发时，无法共享的本地配置可以放到新建的 local_settings.py 文件中
# 并且把 local_settings.py 加入版本管理忽略文件中
try:
    from config.local_settings import *  # noqa
except ImportError:
    pass


def _running_under_test_runner():
    """pytest 与 manage.py test 都走这里。开发服务进程不要套用测试配置。"""
    if os.getenv("PYTEST_CURRENT_TEST") or os.getenv("PYTEST_XDIST_WORKER"):
        return True
    argv0 = sys.argv[0] if sys.argv else ""
    if os.path.basename(argv0) in {"pytest", "py.test"} or argv0.endswith(f"{os.sep}pytest{os.sep}__main__.py"):
        return True
    return len(sys.argv) > 1 and sys.argv[1] == "test"


def _disable_test_trace_export():
    """测试期不要向 Jaeger / OTLP 发 span。

    dev 下只要 settings 里有 BKAPP_OTEL_BK_DATA_TOKEN，blueapps 就会打开 UDP Jaeger。
    大 span 会刷 OSError: Message too long。ENABLE_TRACE 设成字符串 "False" 在 Python 里仍为真，
    所以这里直接删掉环境变量，并清掉已经缓存的 blueapps 配置。
    """
    global ENABLE_OTEL_TRACE, ENABLE_OTEL_METRICS, BKAPP_OTEL_BK_DATA_TOKEN
    ENABLE_OTEL_TRACE = False
    ENABLE_OTEL_METRICS = False
    BKAPP_OTEL_BK_DATA_TOKEN = ""
    os.environ.pop("ENABLE_TRACE", None)
    os.environ.pop("ENABLE_METRICS", None)
    os.environ["BKAPP_OTEL_BK_DATA_TOKEN"] = ""
    os.environ["BKAPP_ENABLE_OTEL_TRACE"] = "False"
    blueapps_settings_module = sys.modules.get("blueapps.settings")
    blueapps_settings = getattr(blueapps_settings_module, "blueapps_settings", None)
    if blueapps_settings is None:
        return
    blueapps_settings.project_settings["ENABLE_OTEL_TRACE"] = False
    blueapps_settings.project_settings["ENABLE_OTEL_METRICS"] = False
    blueapps_settings.project_settings["BKAPP_OTEL_BK_DATA_TOKEN"] = ""
    for key in ("ENABLE_OTEL_TRACE", "ENABLE_OTEL_METRICS", "BKAPP_OTEL_BK_DATA_TOKEN"):
        blueapps_settings.__dict__.pop(key, None)


def _apply_test_runtime_settings():
    """在个人开发配置之后统一测试运行方式，保留各工作树的独立资源。"""
    global PASSWORD_HASHERS, CELERY_TEST_QUEUE_PREFIX
    global BROKER_URL, BROKER_READ_URL, BROKER_WRITE_URL, CELERY_ALWAYS_EAGER, CELERY_EAGER_PROPAGATES_EXCEPTIONS

    # 普通测试只入进程内队列，真实 Worker 用例会显式切换到测试 RabbitMQ。
    # Celery 直接读取的环境变量优先于 Django 配置，也会阻止用例切换 Broker。
    for key in ("CELERY_BROKER_URL", "CELERY_BROKER_READ_URL", "CELERY_BROKER_WRITE_URL"):
        os.environ.pop(key, None)
    BROKER_READ_URL = BROKER_WRITE_URL = None
    BROKER_URL = "memory://"
    CELERY_ALWAYS_EAGER = False
    CELERY_EAGER_PROPAGATES_EXCEPTIONS = False

    database = DATABASES["default"]
    if database["ENGINE"] == "django.db.backends.mysql":
        database.setdefault("OPTIONS", {})["isolation_level"] = "read committed"

    _disable_test_trace_export()
    PASSWORD_HASHERS = ["django.contrib.auth.hashers.MD5PasswordHasher"]
    worker = os.getenv("PYTEST_XDIST_WORKER", "")
    if worker and not CELERY_TEST_QUEUE_PREFIX.endswith(f"_{worker}"):
        CELERY_TEST_QUEUE_PREFIX = f"{CELERY_TEST_QUEUE_PREFIX}_{worker}"


if _running_under_test_runner():
    _apply_test_runtime_settings()
