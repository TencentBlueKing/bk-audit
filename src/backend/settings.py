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

# V3判断环境的环境变量为BKPAAS_ENVIRONMENT
import sys
from warnings import warn

import environ
import pymysql

from core.kms import inject_kms_secrets
from core.sensitive import install_redacted_excepthook

# 读取环境变量文件
# 配置优先级 环境变量 -> .env文件 -> settings.py
environ.Env.read_env()

# 所有入口（web / celery / beat / manage.py）都会加载 settings，
# 在这里兜底安装脱敏版异常出口：详细堆栈保留，但不输出敏感局部变量与已登记明文
install_redacted_excepthook()

# [KMS] 在 config 加载前注入解密后的密钥类环境变量
# 开关关闭时此调用零副作用；开关开启但解密失败时直接报错退出（fail-fast）

inject_kms_secrets()

if "BKPAAS_ENVIRONMENT" in os.environ:
    ENVIRONMENT = os.getenv("BKPAAS_ENVIRONMENT", "dev")
# V2判断环境的环境变量为BK_ENV
else:
    PAAS_V2_ENVIRONMENT = os.environ.get("BK_ENV", "development")
    ENVIRONMENT = {
        "development": "dev",
        "testing": "stag",
        "production": "prod",
    }.get(PAAS_V2_ENVIRONMENT)
DJANGO_CONF_MODULE = "config.{env}".format(env=ENVIRONMENT)

# 模块化
DEPLOY_SERVICE = os.getenv("BKAPP_DEPLOY_SERVICE")
if DEPLOY_SERVICE not in os.listdir("services"):
    raise SystemError("Deploy Service Unknown => %s" % DEPLOY_SERVICE)
# 添加代码源
sys.path.append(os.path.join(os.getcwd(), f"services/{DEPLOY_SERVICE}"))
sys.path.append(os.path.join(os.getcwd(), "apps"))

# pysql 初始化
pymysql.install_as_MySQLdb()


def load_settings(module_path: str, raise_exception: bool = True):
    try:
        module = __import__(module_path, globals(), locals(), ["*"])
    except ImportError as err:
        msg = "Could not import config '{}' (Is it on sys.path?): {}".format(module_path, err)
        if raise_exception:
            raise ImportError(msg)
        warn(msg)
        return
    for setting in dir(module):
        if setting == "INSTALLED_APPS" and setting in globals():
            globals()[setting] = (*globals()[setting], *getattr(module, setting))
        elif setting == setting.upper():
            globals()[setting] = getattr(module, setting)


load_settings(module_path=DJANGO_CONF_MODULE)
load_settings(module_path=f"services.{DEPLOY_SERVICE}.settings", raise_exception=False)

# blueapps.patch.settings_open_saas 会用 BK_COMPONENT_API_URL 覆盖 config.default 的值，
# 这里在加载完成后恢复应用级覆盖优先级。
BK_COMPONENT_API_URL = os.getenv(
    "BKAPP_BK_COMPONENT_API_URL", os.getenv("BK_COMPONENT_API_URL", "https://bkapi.bkop.woa.com")
)

# 历史 IAM 模型迁移只读取环境变量。V4 由独立命令发布模型，避免新装时连接 V3。
if globals().get("IAM_PERMISSION_BACKEND") == "v4":
    os.environ["BKAPP_SKIP_IAM_MIGRATION"] = "True"

# 环境配置常整份替换 DATABASES 且不带 charset，PyMySQL 会退回 utf8（3 字节）。
# emoji 写入 utf8 列时，非严格模式下会从该字符起把后续文本静默截掉。
globals()["DATABASES"]["default"].setdefault("OPTIONS", {})["charset"] = "utf8mb4"


def _ensure_project_templates() -> None:
    """
    将项目根目录下的 templates 文件夹加入 Django 搜索路径，
    并强制使用 settings-aware form renderer（以便加载自定义表单模板）。
    """

    templates = globals().get("TEMPLATES")
    if not templates:
        return

    project_templates_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "templates")
    templates[0].setdefault("DIRS", [])
    if project_templates_dir not in templates[0]["DIRS"]:
        templates[0]["DIRS"].append(project_templates_dir)

    globals()["FORM_RENDERER"] = "django.forms.renderers.TemplatesSetting"
    installed_apps = list(globals().get("INSTALLED_APPS", []))
    if "django.forms" not in installed_apps:
        installed_apps.append("django.forms")
        globals()["INSTALLED_APPS"] = tuple(installed_apps)


_ensure_project_templates()


# 屏蔽DRF新版本路由注册的不兼容逻辑
def is_already_registered(self, new_basename):
    return False


from bk_resource.routers import ResourceRouter  # noqa

ResourceRouter.is_already_registered = is_already_registered

# 目前 Django 仅是对 5.7 做了软性的不兼容改动，在没有使用 8.0 特异的功能时，对 5.7 版本的使用无影响，这边做个patch兼容5.7
from django.db.backends.mysql.features import DatabaseFeatures  # noqa
from django.utils.functional import cached_property  # noqa


class PatchFeatures:
    @cached_property
    def minimum_database_version(self):
        if self.connection.mysql_is_mariadb:
            return (10, 4)
        else:
            return (5, 7)


DatabaseFeatures.minimum_database_version = PatchFeatures.minimum_database_version
