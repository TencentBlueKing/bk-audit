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

import sys

from bk_audit.constants.utils import LOGGER_NAME
from bkcrypto.constants import AsymmetricCipherType, SymmetricCipherType
from blueapps.conf.default_settings import *  # noqa
from blueapps.conf.log import get_logging_config_dict
from client_throttler import ThrottlerConfig, setup
from client_throttler.constants import TimeDurationUnit
from django.core.exceptions import ImproperlyConfigured
from django.utils.translation import gettext_lazy
from redis.client import Redis

from api.ai_agent_codes import AIAgentCode
from core.csrf import parse_trusted_dev_hosts, trusted_dev_origin_regexes
from core.kms import DEFAULT_PLATFORM_AUTH_ACCESS_USERNAME, get_secret, get_secret_json
from core.log_flow_config import resolve_log_flow_budget
from core.observability import BKResourceAPIInstrumentor
from core.utils.distutils import strtobool
from core.utils.environ import get_env_or_raise

# 请在这里加入你的自定义 APP

INSTALLED_APPS = ("simpleui",) + INSTALLED_APPS
INSTALLED_APPS += (
    "corsheaders",
    "sslserver",
    "apps.audit",
    "apps.meta",
    "apps.permission",
    "apps.notice",
    "apps.feature",
    "apps.bk_crypto",
    "apps.sops",
    "apps.itsm",
    "apps.user_manage",
    "bk_resource",
    "rest_framework",
    "drf_yasg",
    "drf_spectacular",
    "drf_spectacular_sidecar",
    "blueapps.opentelemetry.instrument_app",
    "apigw_manager.apigw",
    "bk_notice_sdk",
    "bk_audit.contrib.bk_audit",
)

# SEC-012 临时观测请求声明长度，默认开启。
LOG_LARGE_REQUEST_BODY = os.getenv("BKAPP_LOG_LARGE_REQUEST_BODY", "true").strip().lower() in ("true", "1", "yes", "on")
TRUSTED_DEV_HOSTS = parse_trusted_dev_hosts(os.getenv("BKAPP_TRUSTED_DEV_HOSTS", ""))
TRUSTED_DEV_ORIGIN_REGEXES = trusted_dev_origin_regexes(TRUSTED_DEV_HOSTS)
CORS_ALLOWED_ORIGIN_REGEXES = [
    *globals().get("CORS_ALLOWED_ORIGIN_REGEXES", ()),
    *TRUSTED_DEV_ORIGIN_REGEXES,
]

MIDDLEWARE = (
    "core.middleware.request_size.RequestSizeLoggingMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "core.middleware.login_exempt.LoginExemptMiddleware",
) + MIDDLEWARE
MIDDLEWARE += (
    "apigw_manager.apigw.authentication.ApiGatewayJWTGenericMiddleware",  # JWT 认证
    "apigw_manager.apigw.authentication.ApiGatewayJWTAppMiddleware",  # JWT 透传的应用信息
    "apigw_manager.apigw.authentication.ApiGatewayJWTUserMiddleware",  # JWT 透传的用户信息
    "core.middleware.tenant_router.TenantCookieMiddleware",  # 用于验证租户id的中间件
)

# 默认数据库自增字段
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# 所有环境的日志级别可以在这里配置
LOG_LEVEL = "INFO"

# 静态资源文件(js,css等）在APP上线更新后, 由于浏览器有缓存,
# 可能会造成没更新的情况. 所以在引用静态资源的地方，都把这个加上
# Django 模板中：<script src="/a.js?v=${STATIC_VERSION}"></script>
# 如果静态资源修改了以后，上线前改这个版本号即可
STATIC_VERSION = "1.0"

if strtobool(os.getenv("BKAPP_IS_KUBERNETES", "False")):
    STATIC_ROOT = "static"
else:
    STATICFILES_DIRS = [os.path.join(BASE_DIR, "static")]  # noqa

# CELERY 开关，使用时请改为 True，修改项目目录下的 Procfile 文件，添加以下两行命令：
# worker: python manage.py celery worker -l info
# beat: python manage.py celery beat -l info
# 不使用时，请修改为 False，并删除项目目录下的 Procfile 文件中 celery 配置
IS_USE_CELERY = True

# CELERY 并发数，默认为 2，可以通过环境变量或者 Procfile 设置
CELERYD_CONCURRENCY = os.getenv("BK_CELERYD_CONCURRENCY", 2)  # noqa

# Celery 生产者 Broker 连接池上限（每个进程），避免 Web/Worker 大量进程打满 RabbitMQ 连接数
BROKER_POOL_LIMIT = int(os.getenv("BKAPP_CELERY_BROKER_POOL_LIMIT", 10))

# CELERY 配置，申明任务的文件路径，即包含有 @task 装饰器的函数文件
CELERY_IMPORTS = ()

# 允许传递对象给任务
CELERY_TASK_SERIALIZER = "pickle"
CELERY_ACCEPT_CONTENT = ["pickle", "json"]

# 最大任务数
SELF_MANAGED_MAX_TASKS = int(os.getenv("BKAPP_SELF_MANAGED_MAX_TASKS", 10000))

# load logging settings
LOGGING = get_logging_config_dict(locals())
# 日志使用json格式
LOGGING["formatters"]["verbose"] = {"()": "core.log.JsonLogFormatter"}
# 添加额外的logger
LOGGING["loggers"]["bk_resource"] = LOGGING["loggers"]["app"]
LOGGING["loggers"][LOGGER_NAME] = LOGGING["loggers"]["app"]
# 避免多次输出
for _l in LOGGING["loggers"].values():
    _l["propagate"] = False
# 容器使用标准输出
if strtobool(os.getenv("BKAPP_IS_KUBERNETES", "False")):
    LOGGING["formatters"]["json"] = {"()": "core.log.JsonLogFormatter"}
    LOGGING["handlers"] = {
        "stdout": {"level": LOG_LEVEL, "class": "logging.StreamHandler", "formatter": "json", "stream": sys.stdout}
    }
    for _l in LOGGING["loggers"].values():
        _l["handlers"] = ["stdout"]

# 初始化管理员列表，列表中的人员将拥有预发布环境和正式环境的管理员权限
# 注意：请在首次提测和上线前修改，之后的修改将不会生效
INIT_SUPERUSER = []

# BKUI是否使用了history模式
IS_BKUI_HISTORY_MODE = False

# 是否需要对AJAX弹窗登录强行打开
IS_AJAX_PLAIN_MODE = True

# 国际化配置
LOCALE_PATHS = (os.path.join(BASE_DIR, "locale"),)  # noqa

USE_TZ = True
TIME_ZONE = "Asia/Shanghai"
LANGUAGE_CODE = os.getenv("BKAPP_LANGUAGE_CODE", "zh-cn")

LANGUAGES = (
    ("en", "English"),
    ("zh-cn", "简体中文"),
)
LANGUAGE_COOKIE_NAME = os.getenv("BKAPP_LANGUAGE_COOKIE_NAME", "blueking_language")

REST_FRAMEWORK = {
    "EXCEPTION_HANDLER": "core.exception_handler.exception_handler",
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    "DEFAULT_PAGINATION_CLASS": "blueapps.contrib.drf.utils.pagination.CustomPageNumberPagination",
    "PAGE_SIZE": 100,
    "TEST_REQUEST_DEFAULT_FORMAT": "json",
    "DEFAULT_AUTHENTICATION_CLASSES": ("core.authentication.SessionAuthentication",),
    "DEFAULT_FILTER_BACKENDS": ("django_filters.rest_framework.DjangoFilterBackend",),
    "DATETIME_FORMAT": "%Y-%m-%d %H:%M:%S",
    "NON_FIELD_ERRORS_KEY": "params_error",
    "DEFAULT_PARSER_CLASSES": (
        "core.parsers.JSONObjectJSONParser",
        "rest_framework.parsers.FormParser",
        "rest_framework.parsers.MultiPartParser",
    ),
    "DEFAULT_RENDERER_CLASSES": ("core.utils.renderers.APIRenderer",),
    # 版本管理
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.URLPathVersioning",
    "DEFAULT_VERSION": "v1",
    "ALLOWED_VERSIONS": ["v1"],
    "VERSION_PARAM": "api_version",
    "DEFAULT_SCHEMA_CLASS": "core.utils.spectacular.BKResourceAutoSchema",
}

# 平台错误代码: 7位整数，前两位表示产品代号，后5为各产品自行分配
PLATFORM_CODE = "29"

# APIGW配置
BK_APIGW_NAME = os.getenv("BKAPP_BK_APIGW_NAME", "bk-audit")
BK_API_URL_TMPL = os.getenv("BK_API_URL_TMPL", "")
APIGW_DEFINITION_SETTINGS = {"BK_APIGW_NAME": BK_APIGW_NAME}
USE_APIGW = strtobool(os.getenv("BKAPP_USE_APIGW", "False"))

# ESB配置
BK_COMPONENT_API_URL = os.getenv("BKAPP_BK_COMPONENT_API_URL", os.getenv("BK_COMPONENT_API_URL"))

BK_CW_AITSM_APIGW_NAME = os.getenv("BKAPP_BK_CW_AITSM_APIGW_NAME", "cw-aitsm")
BK_USER_APIGW_NAME = os.getenv("BKAPP_BK_USER_APIGW_NAME", "bk-user")
BK_CMSI_APIGW_NAME = os.getenv("BKAPP_BK_CMSI_APIGW_NAME", "bk-cmsi")
BK_IAM_APIGW_NAME = os.getenv("BKAPP_BK_IAM_APIGW_NAME", "bk-iam")
LOG_APIGW_NAME = os.getenv("BKAPP_LOG_APIGW_NAME", "log-search")
BK_PAAS_APIGW_NAME = os.getenv("BKAPP_BK_PAAS_APIGW_NAME", "bkpaas3")
BK_BASE_APIGW_NAME = os.getenv("BKAPP_BK_BASE_APIGW_NAME", "bk-base")
BK_MONITOR_APIGW_NAME = os.getenv("BKAPP_BK_MONITOR_APIGW_NAME", "bkmonitorv3")
DEVSECOPS_APIGW_NAME = os.getenv("BKAPP_DEVSECOPS_APIGW_NAME", "devsecops")
BK_LOG_API_URL = os.getenv("BKAPP_LOG_API_URL")
BK_BASE_API_URL = os.getenv("BKAPP_BASE_API_URL")
BK_BASE_DEBUG_API_URL = os.getenv("BKAPP_BASE_DEBUG_API_URL", BK_BASE_API_URL or "")
BK_CMSI_API_URL = os.getenv("BKAPP_CMSI_URL")
BK_SOPS_API_URL = os.getenv("BKAPP_BK_SOPS_API_URL")
BK_SOPS_APIGW_NAME = os.getenv("BKAPP_BK_SOPS_APIGW_NAME", "bk-sops")
# BKSEC 安全工单（风险类型接入 / 事件上报）
BKSEC_API_URL = os.getenv("BKAPP_BKSEC_API_URL")
BKSEC_APIGW_NAME = os.getenv("BKAPP_BKSEC_APIGW_NAME", "bksec")
BKSEC_API_RATE_LIMIT = os.getenv("BKAPP_BKSEC_API_RATE_LIMIT", "10/s")
# 预置 BKSEC 发单套餐指向的标准运维流程模板
BKSEC_SOPS_TEMPLATE_ID = os.getenv("BKAPP_BKSEC_SOPS_TEMPLATE_ID")
# BKSEC 发单插件 Config 同步 API 地址
BKSEC_PLUGIN_CONFIG_API_URL = os.getenv("BKAPP_BKSEC_PLUGIN_CONFIG_API_URL")
# BKSEC Mock 模式开关（bkop 测试环境用，开启后 WeSec API 请求走本地 Mock）
BKSEC_MOCK_ENABLED = strtobool(os.getenv("BKAPP_BKSEC_MOCK_ENABLED", "False"))
BK_ITSM_APIGW_NAME = os.getenv("BKAPP_BK_ITSM_APIGW_NAME", "bk-itsm")
BKIAM_APIGW_NAME = os.getenv("BKAPP_BKIAM_APIGW_NAME", "bkiam")
# IAM V4 业务接口和模型同步命令共用的可选网关覆盖地址。
BK_IAM_V4_API_URL = os.getenv("BKAPP_BK_IAM_V4_API_URL", "")
# 尚未切换到 rbac 的 IAM V4 网关可通过环境变量指定旧路由。
BK_IAM_V4_SYSTEM_DETAIL_ACTION = os.getenv(
    "BKAPP_BK_IAM_V4_SYSTEM_DETAIL_ACTION", "/api/v1/open/rbac/share/model/systems/{system_id}/"
)
BK_ITSM_V4_APIGW_NAME = os.getenv("BKAPP_BK_ITSM_V4_APIGW_NAME", "bk-itsm4")
# ITSM V4 接入系统标识与系统 token（仅 system_workflow_list 服务列表接口需要）。
# 二者均为接入系统级凭据，由后端配置读取，前端不感知。
BK_ITSM_V4_SYSTEM_ID = os.getenv("BKAPP_BK_ITSM_V4_SYSTEM_ID", "")
BK_ITSM_V4_SYSTEM_TOKEN = os.getenv("BKAPP_BK_ITSM_V4_SYSTEM_TOKEN", os.getenv("SYSTEM_TOKEN", ""))

# 通知外部渠道配置（凭证走环境变量/密钥，不写死）
OFFICIAL_WECOM_BOT_KEY = get_secret("BKAPP_OFFICIAL_WECOM_BOT_KEY", "")
TOF4_PAASID = os.getenv("BKAPP_TOF4_PAASID", "bk_audit")
TOF4_TOKEN = get_secret("BKAPP_TOF4_TOKEN", "")
TOF_MAIL_SENDER = os.getenv("BKAPP_TOF_MAIL_SENDER", "blueking@tencent.com")
BK_TOF_API_URL = os.getenv("BKAPP_TOF_API_URL", "")
# ITSM V4 工单所属门户 ID，建单与受理（审批/驳回/终止）需保持一致，
# 未配置时使用 ITSM 默认门户 DEFAULT。
ITSM_V4_WORKFLOW_PORTAL_ID = os.getenv("BKAPP_ITSM_V4_WORKFLOW_PORTAL_ID", "DEFAULT")
# 部署级 ITSM 版本选择：一套代码下，未升级 ITSM V4 的部署环境保留 V3 接口契约
# （服务列表/详情、新建单据、节点版本记录、初始化均读取该开关）。
# 默认保留 V3：现有部署无需任何升级配置即沿用旧契约；
# 仅明确设置 BKAPP_ENABLE_ITSM_V4=True 的目标环境才升级 ITSM4（单租户、国内/海外多租户均可显式启用）。
BKAPP_ENABLE_ITSM_V4 = os.getenv("BKAPP_ENABLE_ITSM_V4", "False").strip().lower() in ("true", "1", "yes", "on")
# 首装导入开关：默认关闭，仅首装环境显式开启。
BKAPP_ENABLE_ITSM_V4_MIGRATE = os.getenv("BKAPP_ENABLE_ITSM_V4_MIGRATE", "False").strip().lower() in (
    "true",
    "1",
    "yes",
    "on",
)
# 迁移包路径：JSON 文件绝对路径，或仅含一份 JSON 的绝对目录，或 BASE_DIR 下仅含一份 JSON 的子目录
ITSM_V4_MIGRATE_FILE_PATH = os.getenv("ITSM_V4_MIGRATE_FILE_PATH", "support-files/migrate_files")
ITSM_V4_APPROVER = os.getenv("ITSM_V4_APPROVER", "admin")  # 仅固定审批节点的审批人
BK_VISION_API_NAME = os.getenv("BKAPP_BK_VISION_API_NAME", "bk-vision")
BK_VISION_API_URL = os.getenv("BKAPP_BK_VISION_API_URL")

# AI 智能体：AIAgentCode.value 为默认 APIGW 网关名，新增 Agent 只需在枚举中加一行。
# 枚举 name 对应以下自动生效的环境变量：
#   BKAPP_AI_{name}_API_URL       完整 URL（优先级最高）
#   BKAPP_AI_{name}_APIGW_NAME    覆盖网关名
#   BKAPP_AI_{name}_APP_CODE      per-agent 应用凭证，作用域与 URL 路由一致
#   BKAPP_AI_{name}_SECRET_KEY    per-agent 应用密钥
# URL 路由由 get_agent_base_url() 根据 AIAgentCode 枚举自动解析，优先级：
#   1. BKAPP_AI_{AGENT_CODE}_API_URL     — 完整 URL 直接使用
#   2. BKAPP_AI_{AGENT_CODE}_APIGW_NAME  — 覆盖 APIGW 网关名（默认取枚举 value）
#   3. get_endpoint(apigw_name, APIGW, stage="prod") — 自动生成
# 认证配置：per-agent 应用凭证 BKAPP_AI_{AGENT}_APP_CODE / _SECRET_KEY 优先级最高，
# 仅对该 agent 生效（如上云版的 BKAPP_AI_AUDIT_ANALYSE_APP_CODE），未配置时走下方全局链。
# 全局 BKAPP_AI_AGENT_APP_CODE/_SECRET_KEY 为原有逻辑（所有 agent 共用，历史上早于日志检索迭代存在），
# 注意：若配置的凭证与其网关环境不匹配会导致凭证错配，跨平台 agent 请一律使用 per-agent 变量。
AI_AGENT_APP_CODE = os.getenv("BKAPP_AI_AGENT_APP_CODE", "")
AI_AGENT_SECRET_KEY = get_secret("BKAPP_AI_AGENT_SECRET_KEY", "")
AI_AUDIT_REPORT_APP_CODE = os.getenv("BKAPP_AI_AUDIT_REPORT_APP_CODE", "")
AI_AUDIT_REPORT_SECRET_KEY = get_secret("BKAPP_AI_AUDIT_REPORT_SECRET_KEY", "")
# 意图识别智能体环境路由开关（值为 AIAgentCode 枚举名，默认专属智能体）：
# - 生产（上云）：默认 USER_INTENT，BK_API_URL_TMPL 独立域名模板默认链路直接跑通，零额外配置
# - bkop：PaaS 注入的统一域名模板下 bp-ai-user-intent 未注册（404），配置
#   BKAPP_AI_USER_INTENT_API_URL 指向该网关的独立域名完整 URL
#   （第 1 层优先级最高）；
#   凭证走全局 bk-audit（网关已授权）
AI_USER_INTENT_AGENT_CODE = os.getenv("BKAPP_AI_USER_INTENT_AGENT_CODE", "USER_INTENT")
# 单次智能体调用超时（秒）：默认 300 保持历史行为；NL 检索链路建议收紧到 60
# （重试预算 deadline 无法中断进行中的调用，单次超时是链路总时长的实际闸门）
AI_AGENT_API_TIMEOUT_SECONDS = int(os.getenv("BKAPP_AI_AGENT_API_TIMEOUT_SECONDS", "300"))

# AI Audit Analyse (分析智能体)
AI_AUDIT_ANALYSE_APIGW_NAME = os.getenv("BKAPP_AI_AUDIT_ANALYSE_APIGW_NAME", "bp-ai-audit-analyse")
AI_AUDIT_ANALYSE_API_URL = os.getenv("BKAPP_AI_AUDIT_ANALYSE_API_URL", "")
ANALYSE_REPORT_RISK_LIMIT = int(os.getenv("BKAPP_ANALYSE_REPORT_RISK_LIMIT", 100))
ANALYSE_REPORT_APIGW_CHECK_REPORT_OWNER = strtobool(os.getenv("BKAPP_ANALYSE_REPORT_APIGW_CHECK_REPORT_OWNER", "True"))

# AI 助手平台
# 消息历史接口的默认窗口与最大窗口，限制单次响应的数据量。
AI_ASSISTANT_MESSAGE_HISTORY_DEFAULT_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_MESSAGE_HISTORY_DEFAULT_LIMIT", 20))
AI_ASSISTANT_MESSAGE_HISTORY_MAX_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_MESSAGE_HISTORY_MAX_LIMIT", 100))
# AI 分析附件实时导出上限，按 UTF-8 字节数限制，避免多字节内容绕过同步资源控制。
AI_ASSISTANT_ATTACHMENT_MARKDOWN_MAX_BYTES = int(
    os.getenv("BKAPP_AI_ASSISTANT_ATTACHMENT_MARKDOWN_MAX_BYTES", 10 * 1024 * 1024)
)
# AI 助手日志检索：L2 字段采样开关 / D3 操作榜单开关
# （L2 采样默认开启：设计稿已确认「最近一条数据」与「拓展字段动态获取」需求，
#   SYSTEM_SELECTION 每次多一次 Doris 采样查询（30 天窗口分区裁剪，多行融合拓展字段）且失败自动降级；
#   若线上延迟或样例质量异常，可设 BKAPP_AI_ASSISTANT_FIELD_SAMPLE_ENABLED=false 关闭；
#   操作上下文由平台层 services/web/ai_assistant/services/operation.py 统一管控）
AI_ASSISTANT_FIELD_SAMPLE_ENABLED = strtobool(os.getenv("BKAPP_AI_ASSISTANT_FIELD_SAMPLE_ENABLED", "True"))
AI_ASSISTANT_FIELD_SAMPLE_ROWS = int(os.getenv("BKAPP_AI_ASSISTANT_FIELD_SAMPLE_ROWS", "100"))
AI_ASSISTANT_OPERATION_RANKING_ENABLED = strtobool(os.getenv("BKAPP_AI_ASSISTANT_OPERATION_RANKING_ENABLED", "True"))
# AI 助手会话标题生成（一期复刻 risk generate_analyse_report_title 调用方式，共用智能体 ALS_TITLE_SUM）
AI_CONVERSATION_TITLE_MAX_LENGTH = int(os.getenv("BKAPP_AI_CONVERSATION_TITLE_MAX_LENGTH", "35"))
# AI 助手常见/历史操作（常见操作走 Redis 缓存 + 定时任务刷新，历史操作直查最近 NL 消息）
AI_ASSISTANT_COMMON_QUERY_STORE_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_COMMON_QUERY_STORE_LIMIT", 50))
AI_ASSISTANT_COMMON_QUERY_RETURN_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_COMMON_QUERY_RETURN_LIMIT", 10))
AI_ASSISTANT_COMMON_QUERY_REFRESH_SCAN_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_COMMON_QUERY_REFRESH_SCAN_LIMIT", 500))
# 常用操作高频化：滑动统计窗口（天）；桶 TTL = 窗口 + 2 天由代码推导，无需单独配置
AI_ASSISTANT_COMMON_QUERY_WINDOW_DAYS = int(os.getenv("BKAPP_AI_ASSISTANT_COMMON_QUERY_WINDOW_DAYS", 14))
AI_ASSISTANT_HISTORICAL_QUERY_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_HISTORICAL_QUERY_LIMIT", 10))
AI_ASSISTANT_HISTORICAL_QUERY_SCAN_LIMIT = int(os.getenv("BKAPP_AI_ASSISTANT_HISTORICAL_QUERY_SCAN_LIMIT", 50))
# 风险报告和 AI 附件默认共用腾讯体 W3 正文、W7 粗体；资源回调仅放行配置字体。
PDF_CJK_FONT_PATH = os.getenv(
    "BKAPP_PDF_CJK_FONT_PATH",
    os.path.join(BASE_DIR, "support-files", "fonts", "TencentSans-W3.ttf"),
)
PDF_CJK_BOLD_FONT_PATH = os.getenv(
    "BKAPP_PDF_CJK_BOLD_FONT_PATH",
    os.path.join(BASE_DIR, "support-files", "fonts", "TencentSans-W7.ttf"),
)
# 报告导出远程图片资源策略（xhtml2pdf ResourceAccessPolicy）：
# 外网地址按 DNS 解析结果放行；非外网地址仅精确白名单放行（默认包含 BKRepo 图片上传域名）。
REPORT_EXPORT_REMOTE_IMAGE_ALLOWED_HOSTS = frozenset(
    host.strip().lower().rstrip(".")
    for host in os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_ALLOWED_HOSTS", "").split(",")
    if host.strip()
)
# 非外网白名单域名允许解析到的内网 IP/CIDR 范围；空表示不额外限制解析地址段，仅按精确域名白名单放行。
REPORT_EXPORT_REMOTE_IMAGE_INTERNAL_ALLOWED_CIDRS = tuple(
    cidr.strip()
    for cidr in os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_INTERNAL_ALLOWED_CIDRS", "").split(",")
    if cidr.strip()
)
REPORT_EXPORT_REMOTE_IMAGE_ALLOW_REMOTE = strtobool(os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_ALLOW_REMOTE", "True"))
REPORT_EXPORT_REMOTE_IMAGE_MAX_BYTES = int(os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_MAX_BYTES", 2 * 1024 * 1024))
REPORT_EXPORT_REMOTE_IMAGE_MAX_FETCH_SECONDS = float(
    os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_MAX_FETCH_SECONDS", "10")
)
REPORT_EXPORT_REMOTE_IMAGE_MAX_RESOURCES = int(os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_MAX_RESOURCES", 20))
REPORT_EXPORT_REMOTE_IMAGE_MAX_TOTAL_BYTES = int(
    os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_MAX_TOTAL_BYTES", 20 * 1024 * 1024)
)
REPORT_EXPORT_REMOTE_IMAGE_MAX_IMAGE_PIXELS = int(
    os.getenv("BKAPP_REPORT_EXPORT_REMOTE_IMAGE_MAX_IMAGE_PIXELS", 25_000_000)
)
# AI 助手消息或附件反馈说明的最大字符数，环境变量未配置时默认允许 2000 字符。
AI_ASSISTANT_FEEDBACK_COMMENT_MAX_LENGTH = int(os.getenv("BKAPP_AI_ASSISTANT_FEEDBACK_COMMENT_MAX_LENGTH", 2000))
# 分批删除侧栏节点时，每批交给 Django Collector 处理的最大行数。
AI_ASSISTANT_SIDEBAR_NODE_DELETE_BATCH_SIZE = int(os.getenv("BKAPP_AI_ASSISTANT_SIDEBAR_NODE_DELETE_BATCH_SIZE", 500))
# 侧栏拖拽遇到 MySQL 死锁时的事务重试次数和线性退避基数（秒）。
AI_ASSISTANT_SIDEBAR_MOVE_DEADLOCK_MAX_RETRIES = int(
    os.getenv("BKAPP_AI_ASSISTANT_SIDEBAR_MOVE_DEADLOCK_MAX_RETRIES", 2)
)
AI_ASSISTANT_SIDEBAR_MOVE_DEADLOCK_RETRY_INTERVAL_SECONDS = float(
    os.getenv("BKAPP_AI_ASSISTANT_SIDEBAR_MOVE_DEADLOCK_RETRY_INTERVAL_SECONDS", 0.05)
)

# ESB component names
BK_LOG_ESB_NAME = os.getenv("BKAPP_BK_LOG_ESB_NAME", "bk_log")
USERMANAGE_ESB_NAME = os.getenv("BKAPP_USERMANAGE_ESB_NAME", "usermanage")
MONITOR_V3_ESB_NAME = os.getenv("BKAPP_MONITOR_V3_ESB_NAME", "monitor_v3")
ITSM_ESB_NAME = os.getenv("BKAPP_ITSM_ESB_NAME", "itsm")
CMSI_ESB_NAME = os.getenv("BKAPP_CMSI_ESB_NAME", "cmsi")

SWAGGER_SETTINGS = {
    "DEFAULT_INFO": "urls.info",
    "DEFAULT_GENERATOR_CLASS": "bk_resource.utils.generators.BKResourceOpenAPISchemaGenerator",
}

DEFAULT_REDIS_TAGS = [
    tag for tag in os.getenv("BKAPP_DEFAULT_REDIS_TAGS", "Bk-Audit,inland,enable,usr").split(",") if tag
]

SPECTACULAR_SETTINGS = {
    'TITLE': 'Audit',
    'DESCRIPTION': '审计中心 API',
    'VERSION': 'v1',
    'SERVE_INCLUDE_SCHEMA': False,
    'COMPONENT_SPLIT_REQUEST': True,
    'ENABLE_PYDANTIC_V2': True,
    'SWAGGER_UI_DIST': 'SIDECAR',
    'SWAGGER_UI_FAVICON_HREF': 'SIDECAR',
    'REDOC_DIST': 'SIDECAR',
}

DEFAULT_NAMESPACE = os.getenv("BKAPP_DEFAULT_NAMESPACE", "default")
DEFAULT_BK_BIZ_ID = int(os.getenv("BKAPP_DEFAULT_BK_BIZ_ID", 2))

SESSION_COOKIE_DOMAIN = os.getenv("BKAPP_SESSION_COOKIE_DOMAIN", os.getenv("BKPAAS_BK_DOMAIN"))
CSRF_USE_SESSIONS = True
LANGUAGE_COOKIE_DOMAIN = SESSION_COOKIE_DOMAIN

BK_RESOURCE = {
    "REQUEST_VERIFY": strtobool(os.getenv("BKAPP_API_REQUEST_VERIFY", "True")),
    "REQUEST_LOG_SPLIT_LENGTH": int(os.getenv("BKAPP_REQUEST_LOG_SPLIT_LENGTH", 1024)),
    "PLATFORM_AUTH_ENABLED": strtobool(os.getenv("BKAPP_PLATFORM_AUTH_ENABLED", "True")),
    "PLATFORM_AUTH_ACCESS_TOKEN": get_secret("BKAPP_PLATFORM_AUTH_ACCESS_TOKEN"),
    "PLATFORM_AUTH_ACCESS_USERNAME": get_secret(
        "BKAPP_PLATFORM_AUTH_ACCESS_USERNAME", DEFAULT_PLATFORM_AUTH_ACCESS_USERNAME
    ),
}

APPEND_SLASH = False

FETCH_INSTANCE_USERNAME = os.getenv("BKAPP_FETCH_INSTANCE_USERNAME", "bk_iam")

DATABASES["default"]["ENGINE"] = "dj_db_conn_pool.backends.mysql"
DATABASES["default"]['POOL_OPTIONS'] = {
    'POOL_SIZE': int(os.getenv("BKAPP_DB_POOL_SIZE", 64)),
    'MAX_OVERFLOW': int(os.getenv("BKAPP_DB_MAX_OVERFLOW", 64)),
    'RECYCLE': 60 * 60,
}


def _pytest_xdist_worker_index(worker_id: str) -> int:
    """gw0、gw1… 映射到互不重叠的 Redis 逻辑库。未并行时偏移为 0。"""
    if worker_id.startswith("gw") and worker_id[2:].isdigit():
        return int(worker_id[2:])
    return 0


def _resolve_redis_db(worker_id: str) -> str:
    """单进程直接用 REDIS_DB；xdist 并行必须显式声明各 worker 专享的 Redis 逻辑库，避免越界撞上其他 worktree。"""
    if not worker_id:
        return os.getenv("REDIS_DB", "0")
    worker_index = _pytest_xdist_worker_index(worker_id)
    raw = os.getenv("BKAPP_PYTEST_XDIST_REDIS_DBS", "")
    reserved = [item.strip() for item in raw.split(",") if item.strip()]
    if len(reserved) <= worker_index or len(set(reserved)) != len(reserved):
        raise RuntimeError(
            f"xdist worker {worker_id} 缺少独立的 Redis DB 分配。"
            "请显式设置互不重复的 BKAPP_PYTEST_XDIST_REDIS_DBS（例如 0,1），"
            "且不要与其他 worktree 的 REDIS_DB 重叠。"
        )
    selected = reserved[worker_index]
    if not selected.isdigit() or not 0 <= int(selected) <= 15:
        raise RuntimeError(f"BKAPP_PYTEST_XDIST_REDIS_DBS 包含非法 Redis DB：{selected!r}（需为 0-15 的整数）")
    return selected


# pytest-xdist 的每个 worker 是独立进程，会在导入 settings 前设置该变量。
# 直接 Redis 客户端不走 cache key prefix，必须换显式分配的逻辑库；前缀只作额外隔离。
_PYTEST_XDIST_WORKER = os.getenv("PYTEST_XDIST_WORKER", "")

REDIS_HOST = get_env_or_raise("REDIS_HOST")
REDIS_PORT = os.getenv("REDIS_PORT", "6379")
REDIS_PASSWORD = get_secret("REDIS_PASSWORD", "")
REDIS_DB = _resolve_redis_db(_PYTEST_XDIST_WORKER)
_REDIS_KEY_PREFIX = os.getenv("REDIS_KEY_PREFIX", "")
if _PYTEST_XDIST_WORKER:
    _REDIS_KEY_PREFIX = f"{_REDIS_KEY_PREFIX}:{_PYTEST_XDIST_WORKER}" if _REDIS_KEY_PREFIX else _PYTEST_XDIST_WORKER

CACHES["db"] = {
    "BACKEND": "django.core.cache.backends.db.DatabaseCache",
    "LOCATION": "django_cache",
    "OPTIONS": {"MAX_ENTRIES": 100000, "CULL_FREQUENCY": 10},
    "TIMEOUT": 3600,
}
CACHES["redis"] = {
    "BACKEND": "django_redis.cache.RedisCache",
    "LOCATION": f"redis://{REDIS_HOST}:{REDIS_PORT}/{REDIS_DB}",
    "OPTIONS": {"CLIENT_CLASS": "django_redis.client.DefaultClient", "PASSWORD": REDIS_PASSWORD},
    "KEY_PREFIX": _REDIS_KEY_PREFIX,
    "TIMEOUT": 3600,
}
CACHES["default"] = CACHES["redis"]
CACHES["login_db"] = CACHES["redis"]

# BkBase
BK_BASE_ACCESS_URL = os.getenv("BKAPP_BK_BASE_ACCESS_URL", "/#/data-hub-detail/index/")
HTTP_PULL_REDIS_TIMEOUT = os.getenv("BKAPP_HTTP_PULL_REDIS_TIMEOUT", "360d")

# IAM
BK_IAM_SYSTEM_ID = os.getenv("BKAPP_IAM_SYSTEM_ID", "bk-audit")
# 本地内置资产身份与 IAM 后端解耦；仅纯 V4 新装显式使用 iam_v4_bk-audit。
BUILTIN_ASSET_SYSTEM_ID = os.getenv("BKAPP_BUILTIN_ASSET_SYSTEM_ID", "")
BK_IAM_SYSTEM_NAME = os.getenv("BKAPP_IAM_SYSTEM_NAME", "审计中心")
BK_IAM_USE_APIGATEWAY = True
BK_IAM_APIGATEWAY_URL = os.getenv("BKAPP_BK_IAM_APIGATEWAY_URL", "").strip()
BK_IAM_RESOURCE_API_HOST = (os.getenv("BKAPP_BK_IAM_RESOURCE_API_HOST") or "").strip()
# 显式指定完整回调地址时，模型注册和运行时的自有端点校验使用同一配置。
IAM_V4_CALLBACK_URL = os.getenv("BKAPP_IAM_V4_CALLBACK_URL", "").strip()
# 权限主链路后端：v3 使用现有 IAM V3 SDK，v4 使用审计中心 IAM V4 兼容层。
IAM_PERMISSION_BACKEND = os.getenv("BKAPP_IAM_PERMISSION_BACKEND", "v3")
# V3 主链路下是否额外执行 V4 影子鉴权对比；仅记录差异，不影响线上返回结果。
IAM_V4_SHADOW_COMPARE = strtobool(os.getenv("BKAPP_IAM_V4_SHADOW_COMPARE", "False"))
# V4 影子鉴权采样率，取值 0-100；0 表示关闭采样，100 表示全量对比。
IAM_V4_SHADOW_SAMPLE_RATE = int(os.getenv("BKAPP_IAM_V4_SHADOW_SAMPLE_RATE", "0"))
# IAM V4 场景成员授权有效期，接口要求最多 365 天。
IAM_V4_AUTHORIZATION_EXPIRED_DAYS = int(os.getenv("BKAPP_IAM_V4_AUTHORIZATION_EXPIRED_DAYS", "365"))
# IAM V4 批量鉴权接口单次请求大小，避免大候选集触发网关/接口 payload 限制。
IAM_V4_BATCH_AUTH_CHUNK_SIZE = int(os.getenv("BKAPP_IAM_V4_BATCH_AUTH_CHUNK_SIZE", "20"))
# IAM V4 Role 成员分页拉取大小。
IAM_V4_LIST_ROLE_SUBJECTS_PAGE_SIZE = int(os.getenv("BKAPP_IAM_V4_LIST_ROLE_SUBJECTS_PAGE_SIZE", "100"))

# Version
VERSION_MD_DIR = "version_md"

# UserCookie
AUTH_BACKEND_DOMAIN = SESSION_COOKIE_DOMAIN

# Trace
ENABLE_OTEL_TRACE = strtobool(os.getenv("BKAPP_ENABLE_OTEL_TRACE", "False"))
BK_APP_OTEL_INSTRUMENT_DB_API = strtobool(os.getenv("BKAPP_OTEL_INSTRUMENT_DB_API", "False"))
BKAPP_OTEL_SERVICE_NAME = os.getenv("BKAPP_OTEL_SERVICE_NAME", "bk-audit")
BK_APP_OTEL_ADDTIONAL_INSTRUMENTORS = [BKResourceAPIInstrumentor()]

# TAM
AEGIS_ID = os.getenv("BKAPP_AEGIS_ID")

# 蓝鲸 RUM。非凭证由 init_system 同步到 GlobalMetaConfig；BKAPP_RUM_TOKEN 只在首页响应中下发。
try:
    BKAPP_RUM_ENABLED = strtobool(os.getenv("BKAPP_RUM_ENABLED", "False"))
except ValueError:
    BKAPP_RUM_ENABLED = False
BKAPP_RUM_APPLICATION_NAME = os.getenv("BKAPP_RUM_APPLICATION_NAME", "")
BKAPP_RUM_ENVIRONMENT = os.getenv("BKAPP_RUM_ENVIRONMENT", "")
BKAPP_RUM_ENDPOINT = os.getenv("BKAPP_RUM_ENDPOINT", "")
BKAPP_RUM_SAMPLE_RATE = os.getenv("BKAPP_RUM_SAMPLE_RATE", "")
BKAPP_RUM_TOKEN = os.getenv("BKAPP_RUM_TOKEN", "")

# FeatureToggle
# 单租户沿用原有默认值；多租户需要区分显式配置与默认值。
AI_CAPABILITY_FEATURE_OVERRIDE = os.getenv("BKAPP_FEATURE_AI_CAPABILITY")
FEATURE_TOGGLE = {
    "bkbase_aiops": os.getenv("BKAPP_FEATURE_BKBASE_AIOPS", "deny"),
    "bklog_otlp": os.getenv("BKAPP_FEATURE_BKLOG_OTLP", "on"),
    "watermark": os.getenv("BKAPP_FEATURE_WATERMARK", "deny"),
    "bkvision": os.getenv("BKAPP_FEATURE_BKVISION", "deny"),
    "bknotice": os.getenv("BKAPP_FEATURE_BKNOTICE", "deny"),
    "bkbase_data_source": os.getenv("BKAPP_FEATURE_BKBASE_DATA_SOURCE", "on"),
    "storage_edit": os.getenv("BKAPP_FEATURE_STORAGE_EDIT", "deny"),
    "enable_doris": os.getenv("BKAPP_FEATURE_ENABLE_DORIS", "on"),
    "check_bkvision_share_permission": os.getenv("BKAPP_FEATURE_CHECK_BKVISION_SHARE_PERMISSION", "on"),
    "ai_capability": "available" if AI_CAPABILITY_FEATURE_OVERRIDE is None else AI_CAPABILITY_FEATURE_OVERRIDE,
    "bksec": os.getenv("BKAPP_FEATURE_BKSEC", "on"),
    "notice_wecom_group": os.getenv("BKAPP_FEATURE_NOTICE_WECOM_GROUP", "deny"),
    "notice_external_email": os.getenv("BKAPP_FEATURE_NOTICE_EXTERNAL_EMAIL", "deny"),
}

# BkLog
BKLOG_PERMISSION_VERSION = os.getenv("BKAPP_BKLOG_PERMISSION_VERSION", "2")

# Index
INDEX_VERSION_NUMBER = os.getenv("BKAPP_INDEX_VERSION_NUMBER", "v1")

# Event
BK_MONITOR_METRIC_PROXY_URL = os.getenv("BKAPP_BK_MONITOR_METRIC_PROXY_URL", "")

# BkBase
BKBASE_GEOG_AREA_CODE = os.getenv("BKAPP_BKBASE_GEOG_AREA_CODE", "inland")
BKBASE_QUERY_SYNC_ACTION = os.getenv("BKAPP_BKBASE_QUERY_SYNC_ACTION", "/v3/queryengine/query_sync/")
BKBASE_PROJECT_ID = os.getenv("BKAPP_BKBASE_PROJECT_ID")
BKBASE_PROJECT_NAME = os.getenv("BKAPP_BKBASE_PROJECT_NAME", gettext_lazy("审计中心"))
BKBASE_STREAM_RESOURCE_SET_ID = os.getenv("BKAPP_BKBASE_STREAM_RESOURCE", "default_stream")
BKBASE_BATCH_RESOURCE_SET_ID = os.getenv("BKAPP_BKBASE_BATCH_RESOURCE", "default_batch")
BKBASE_UDF_JSON_EXTRACT_FUNC = os.getenv("BKAPP_BKBASE_UDF_JSON_EXTRACT_FUNC", "udf_json_extract_one")
BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC = os.getenv("BKAPP_BKBASE_UDF_BUILD_ORIGIN_DATA_FUNC", "udf_build_origin_data")
BKBASE_BUILD_ORIGIN_DATA_SEPERATOR = os.getenv("BKAPP_BKBASE_BUILD_ORIGIN_DATA_SEPERATOR", "|!@#$%^&*|")
BKBASE_DATA_TOKEN = get_secret("BKAPP_BKBASE_DATA_TOKEN", "")

# BKBase协议版本独立于多租户开关，默认保留V3。
BKBASE_API_VERSION = os.getenv("BKAPP_BKBASE_API_VERSION", "v3")
BKBASE_V4_INIT_TIMEOUT_SECONDS = os.getenv("BKAPP_BKBASE_V4_INIT_TIMEOUT_SECONDS", "300")
BKBASE_V4_FLOW_OBSERVE_TIMEOUT_SECONDS = os.getenv("BKAPP_BKBASE_V4_FLOW_OBSERVE_TIMEOUT_SECONDS", "600")
BKBASE_V4_SYSTEM_SNAPSHOT_CREATE = os.getenv("BKAPP_BKBASE_V4_SYSTEM_SNAPSHOT_CREATE", "{}")
BKBASE_V4_NAMESPACE = os.getenv("BKAPP_BKBASE_V4_NAMESPACE", "")
BKBASE_V4_DATA_SOURCE_NAMESPACE = os.getenv("BKAPP_BKBASE_V4_DATA_SOURCE_NAMESPACE", "").strip() or BKBASE_V4_NAMESPACE
# BKLog 普通日志、API Push / 默认插件 DataID 默认按「审计数据源项目 → 审计 Flow 项目 → bklog → 环境变量追加」优先级查找。
BKBASE_V4_API_PUSH_SOURCE_PROJECTS = tuple(
    dict.fromkeys(
        project.strip()
        for project in (
            BKBASE_V4_DATA_SOURCE_NAMESPACE,
            BKBASE_V4_NAMESPACE,
            "bklog",
            *os.getenv("BKAPP_BKBASE_V4_API_PUSH_SOURCE_PROJECTS", "").split(","),
        )
        if project.strip()
    )
)
BKBASE_V4_MCP_PROJECT_ID = os.getenv("BKAPP_BKBASE_V4_MCP_PROJECT_ID", "")
BKBASE_V4_RESULT_TABLE_NAMESPACES = os.getenv("BKAPP_BKBASE_V4_RESULT_TABLE_NAMESPACES", "{}")
BKBASE_V4_LIST_READ_WORKERS = int(os.getenv("BKAPP_BKBASE_V4_LIST_READ_WORKERS", "16"))
BKBASE_V4_STREAM_CLUSTER = os.getenv("BKAPP_BKBASE_V4_STREAM_CLUSTER", "")
BKBASE_V4_BATCH_CLUSTER = os.getenv("BKAPP_BKBASE_V4_BATCH_CLUSTER", "")
# V3迁移的Doris物理列为小写；迁移环境显式开启，仅用于新建V4 Flow存储节点。
BKBASE_V4_DORIS_USE_LOWERCASE_FIELD = strtobool(os.getenv("BKAPP_BKBASE_V4_DORIS_USE_LOWERCASE_FIELD", "False"))

# Auth
AUTHENTICATION_BACKENDS += ("apigw_manager.apigw.authentication.UserModelBackend",)

# SnapshotUserInfo
SNAPSHOT_USERINFO_RESOURCE_URL = os.getenv("BKAPP_FETCH_USER_INFO_URL", "")
SNAPSHOT_USERINFO_RESOURCE_TOKEN = get_secret("BKAPP_FETCH_USER_INFO_TOKEN", "")

# Notice
NOTICE_AGG_MINUTES = int(os.getenv("BKAPP_NOTICE_AGG_MINUTES", 30))

# Asset
ASSET_RT_STORAGE_CLUSTER = os.getenv("BKAPP_ASSET_RT_STORAGE_CLUSTER", "")
ASSET_RT_EXPIRE_TIME = os.getenv("BKAPP_ASSET_RT_EXPIRE_TIME", "-1")

# Metadata
CLUSTER_REGISTRY_APP = os.getenv("BKAPP_CLUSTER_REGISTRY_APP", "log-search-4")

# BKCrypto
ENABLE_BKCRYPTO = strtobool(os.getenv("BKAPP_ENABLE_BKCRYPTO", "False"))
BKCRYPTO = {
    "ASYMMETRIC_CIPHER_TYPE": AsymmetricCipherType.SM2.value,
    "SYMMETRIC_CIPHER_TYPE": SymmetricCipherType.SM4.value,
}

# 初始化安全接口人，首次 Migrate 执行后，需要前往 DB 修改
INIT_SECURITY_PERSON = [p for p in os.getenv("BKAPP_INIT_SECURITY_PERSON", "admin").split(",") if p]

# SAAS Code
BKBASE_APP_CODE = os.getenv("BKAPP_BKBASE_APP_CODE", "bk_dataweb")
BK_ITSM_APP_CODE = os.getenv("BKAPP_BK_ITSM_APP_CODE", "bk_itsm")
BK_SOPS_APP_CODE = os.getenv("BKAPP_BK_SOPS_APP_CODE", "bk_sops")

# Risk
ENABLE_PROCESS_RISK_TASK = strtobool(os.getenv("BKAPP_ENABLE_PROCESS_RISK_TASK", "True"))
PROCESS_RISK_MAX_RETRY = int(os.getenv("BKAPP_PROCESS_RISK_MAX_RETRY", 3))
ENABLE_MULTI_PROCESS_RISK = strtobool(os.getenv("BKAPP_ENABLE_MULTI_PROCESS_RISK", "True"))

# cache lock
DEFAULT_CACHE_LOCK_TIMEOUT = int(os.getenv("BKAPP_DEFAULT_CACHE_LOCK_TIMEOUT", 60 * 60))

# Event 异步上报 Celery Task 的硬时限（秒），只限制 BKM 事件 API 投递任务，
# 不是产生 Event 的 AI 助手或其他业务任务执行超时。
MONITOR_EVENT_TASK_TIMEOUT = int(os.getenv("BKAPP_MONITOR_EVENT_TASK_TIMEOUT", 60))
# Event 异步上报消息过期时间（秒），防止消费异常时过期事件长期堆积默认队列。
MONITOR_EVENT_TASK_EXPIRES = int(os.getenv("BKAPP_MONITOR_EVENT_TASK_EXPIRES", 600))

# Throttler
throttler_config = ThrottlerConfig(
    redis_client=Redis(host=REDIS_HOST, port=int(REDIS_PORT), password=REDIS_PASSWORD, db=int(REDIS_DB)),
    placeholder_offset=int(os.getenv("BKAPP_THROTTLER_PLACEHOLDER_OFFSET", TimeDurationUnit.MINUTE.value)),
)
setup(throttler_config)
# AI Agent 出站请求的跨进程全局限流。Web 与 Celery Worker 共用该 Redis Client，
# 并以 AIAgentCode 为隔离维度；它是历史 Celery task rate_limit 之外的补充保护。
AI_AGENT_RATE_LIMIT_REDIS_CLIENT = throttler_config.redis_client
# 所有 Agent 的默认请求速率，格式与 client_throttler 一致（如 30/m）。默认 10/m，
# 确保新增 Agent 即使遗漏部署变量也不会绕过全局限流；单个 Agent 仍可显式配置空值关闭。
AI_AGENT_DEFAULT_RATE_LIMIT = os.getenv("BKAPP_AI_AGENT_DEFAULT_RATE_LIMIT", "").strip() or "10/m"
# Client 在单次 HTTP 请求前等待全局配额的最长秒数；启用 rate 时必须严格大于 0。
AI_AGENT_RATE_LIMIT_DEFAULT_MAX_WAIT_SECONDS = float(
    os.getenv("BKAPP_AI_AGENT_RATE_LIMIT_DEFAULT_MAX_WAIT_SECONDS", "2")
)
# 已迁移 Agent 继续读取原环境变量；未配置时按历史 5/m × 2 Worker 副本折算为全局 10/m，
# 避免跨实例限流上线后默认吞吐减半。
_AI_AGENT_LEGACY_RATE_LIMIT_ENV_NAMES = {
    AIAgentCode.AUDIT_REPORT: "BKAPP_RENDER_TASK_RATE_LIMIT",
    AIAgentCode.ALS_TITLE_SUM: "BKAPP_AI_TITLE_TASK_RATE_LIMIT",
    AIAgentCode.AUDIT_ANALYSE: "BKAPP_RISK_MULTI_ANALYSE_TASK_RATE_LIMIT",
}


def _resolve_ai_agent_rate_limit(agent_code: AIAgentCode) -> str:
    """按单 Agent、全局、历史变量和安全默认值的顺序解析速率。"""

    agent_env_name = f"BKAPP_AI_{agent_code.name}_RATE_LIMIT"
    if agent_env_name in os.environ:
        return os.environ[agent_env_name].strip()
    global_override = os.getenv("BKAPP_AI_AGENT_DEFAULT_RATE_LIMIT", "").strip()
    if global_override:
        return global_override
    legacy_override = os.getenv(_AI_AGENT_LEGACY_RATE_LIMIT_ENV_NAMES.get(agent_code, ""), "").strip()
    return legacy_override or AI_AGENT_DEFAULT_RATE_LIMIT


# 每个 Agent 可通过 BKAPP_AI_<枚举名>_RATE_LIMIT 及对应 MAX_WAIT_SECONDS 独立覆盖；
# 显式全局值优先于历史变量，均未配置时使用安全默认值。
# AUDIT_REPORT 固定 client 默认启用全局限流，避免报告模板内多 AI 变量并发打满下游连接；
# 普通 AI 任务同样默认启用，仍可通过 _enable_agent_rate_limit 为历史调用显式开启。
AI_AGENT_RATE_LIMITS = {
    code.value: {
        "rate": _resolve_ai_agent_rate_limit(code),
        "max_wait_seconds": float(
            os.getenv(
                f"BKAPP_AI_{code.name}_RATE_LIMIT_MAX_WAIT_SECONDS",
                str(AI_AGENT_RATE_LIMIT_DEFAULT_MAX_WAIT_SECONDS),
            )
        ),
    }
    for code in AIAgentCode
}
# 异步任务遇到 AgentRateLimited 后由 Broker 延迟重投，避免 Worker 原地等待或忙循环。
# 最大重试次数不含首次执行；默认 10 次，耗尽后由具体任务收敛业务终态。
AI_AGENT_TASK_MAX_RETRIES = int(os.getenv("BKAPP_AI_AGENT_TASK_MAX_RETRIES", "10"))
# 指数退避的起始秒数，第 N 次重试以 base * 2^N 计算。
AI_AGENT_TASK_RETRY_BASE_SECONDS = float(os.getenv("BKAPP_AI_AGENT_TASK_RETRY_BASE_SECONDS", "5"))
# 单次重试延迟的秒数上限，防止指数退避无限增长。
AI_AGENT_TASK_RETRY_MAX_SECONDS = float(os.getenv("BKAPP_AI_AGENT_TASK_RETRY_MAX_SECONDS", "60"))
# 在退避时间上追加的随机抖动上限（秒），用于降低并发任务同时重试的概率。
AI_AGENT_TASK_RETRY_JITTER_SECONDS = float(os.getenv("BKAPP_AI_AGENT_TASK_RETRY_JITTER_SECONDS", "1"))
# 从首次限流开始计算的总重试时间预算（秒）；下一次投递超出预算时直接结束重试。
AI_AGENT_TASK_RETRY_DEADLINE_SECONDS = float(os.getenv("BKAPP_AI_AGENT_TASK_RETRY_DEADLINE_SECONDS", "600"))
SOPS_API_RATE_LIMIT = os.getenv("BKAPP_SOPS_API_RATE_LIMIT", "10/s")
SOPS_OPERATE_API_RATE_LIMIT = os.getenv("BKAPP_SOPS_OPERATE_API_RATE_LIMIT", "10/s")
ITSM_API_RATE_LIMIT = os.getenv("BKAPP_ITSM_API_RATE_LIMIT", "10/s")

# Retry
DEFAULT_MAX_RETRY = int(os.getenv("BKAPP_DEFAULT_MAX_RETRY", 3))
DEFAULT_RETRY_SLEEP_TIME = float(os.getenv("BKAPP_DEFAULT_RETRY_SLEEP_TIME", 0.5))
DEFAULT_MAX_RETRY_SLEEP_TIME = float(os.getenv("BKAPP_DEFAULT_MAX_RETRY_SLEEP_TIME", 1))
if DEFAULT_RETRY_SLEEP_TIME >= DEFAULT_MAX_RETRY_SLEEP_TIME:
    raise SystemError()

# BK Notice
BK_NOTICE = {
    "STAGE": {"dev": "stage", "stag": "stage", "prod": "prod"}[os.getenv("BKPAAS_ENVIRONMENT", "dev")],
    "ENTRANCE_URL": "bk-notice/",
    "DEFAULT_LANGUAGE": LANGUAGE_CODE,
}

# APIGW
# 用于网关Host
BKAUDIT_API_HOST = os.getenv("BKAPP_BKAUDIT_API_HOST", "")
# 用于网关 Stag Host
BKAUDIT_API_STAG_HOST = os.getenv("BKAPP_BKAUDIT_API_STAG_HOST", "")
# 用于网关发布环境
BKAUDIT_API_RELEASE_STAGES = [stag for stag in os.getenv("BKAPP_BKAUDIT_API_RELEASE_STAGES", "").split(",") if stag]
# 用于网关资源文档
BK_APIGW_RESOURCE_DOCS_BASE_DIR = os.getenv("BKAPP_APIGW_RESOURCE_DOCS_BASE_DIR", "support-files/apigw/docs")

# ITSM 回调地址前缀（API gateway地址，供 ITSM 回调使用）
BKAUDIT_CALLBACK_URL_PREFIX = os.getenv("BKAPP_BKAUDIT_CALLBACK_URL_PREFIX", "")

# BK Audit
BK_AUDIT_SETTINGS = {
    "formatter": "apps.audit.formatters.AuditFormatter",
}

# 全局配置
BK_SHARED_RES_URL = os.getenv("BKAPP_BK_SHARED_RES_URL", os.getenv("BKPAAS_SHARED_RES_URL", ""))

# 多租户配置
# 多租户模式总开关（取值 1/true/yes/on 视为开启）
BKPAAS_MULTI_TENANT_MODE = str(os.getenv("BKPAAS_MULTI_TENANT_MODE", "False")).lower() in ("1", "true", "yes", "on")

# 全租户应用注册所在的租户，与审计实例绑定的租户无关。
SYSTEM_TENANT_ID = os.getenv("BKAPP_SYSTEM_TENANT_ID", "").strip() or "system"

# 实例绑定租户：由部署控制面注入，只读、非空
# 多租户开启时必须设置；关闭时可留空（兼容模式）
AUDIT_INSTANCE_TENANT_ID = os.getenv("BKAPP_AUDIT_INSTANCE_TENANT_ID", "").strip().lower()

# 启动期 fail-fast：多租户模式下实例必须绑定目标租户
if BKPAAS_MULTI_TENANT_MODE and not AUDIT_INSTANCE_TENANT_ID:
    raise RuntimeError(
        "多租户模式已开启（BKPAAS_MULTI_TENANT_MODE=true），但实例绑定租户未设置。"
        "请在部署控制面注入 BKAPP_AUDIT_INSTANCE_TENANT_ID 后启动，"
        "禁止回退到应用归属租户或默认值，以免破坏租户隔离。"
    )

# 外部调用 X-Bk-Tenant-Id Header 取值
# 多租户模式 = AUDIT_INSTANCE_TENANT_ID（不可为空，已 fail-fast 校验）
# 非多租户模式保留原有 PaaS 租户及 tencent 缺省值，忽略实例绑定配置。
BK_TENANT_ID = (
    AUDIT_INSTANCE_TENANT_ID if BKPAAS_MULTI_TENANT_MODE else (os.getenv("BKPAAS_APP_TENANT_ID") or "tencent")
)
BKBASE_V4_TENANT = os.getenv("BKAPP_BKBASE_V4_TENANT", BK_TENANT_ID if BKPAAS_MULTI_TENANT_MODE else "default")

# 多租户模式下前置 AuditTokenBackend 补齐存量管理员 tenant_id 落库，同时保留原后端以兼容旧 Session。
if BKPAAS_MULTI_TENANT_MODE and "blueapps.account.backends.UserBackend" in AUTHENTICATION_BACKENDS:
    _user_backend_idx = AUTHENTICATION_BACKENDS.index("blueapps.account.backends.UserBackend")
    AUTHENTICATION_BACKENDS = (
        AUTHENTICATION_BACKENDS[:_user_backend_idx]
        + ("core.backends.AuditTokenBackend",)
        + AUTHENTICATION_BACKENDS[_user_backend_idx:]
    )

# 非多租户模式下的应用态默认用户名（get_admin_username 回退）
COMMON_USERNAME = os.getenv("BKAPP_COMMON_USERNAME", "admin")

# APP_ID
APP_ID = os.getenv("APP_ID", "")

# APP_TOKEN
APP_TOKEN = get_secret("APP_TOKEN", "")

# CORS 允许的 header
CORS_ALLOW_HEADERS = [
    "x-requested-with",
    "content-type",
    "accept,origin",
    "authorization",
    "x-csrftoken",
    "user-agent",
    "accept-encoding",
    "time-zone",
    *os.getenv("BKAPP_CORS_ALLOW_HEADERS", "").split(","),
]

SECURE_CROSS_ORIGIN_OPENER_POLICY = "unsafe-none"

# 队列存储时长(天)
DEFAULT_QUEUE_STORAGE_EXPIRES = int(os.getenv("BKAPP_DEFAULT_QUEUE_STORAGE_EXPIRES", 1))
# HDFS存储时长(天) -1 表示不限制
DEFAULT_HDFS_STORAGE_EXPIRES = int(os.getenv("BKAPP_DEFAULT_HDFS_STORAGE_EXPIRES", -1))
# 审计 kafka 配置（KMS 注入的 JSON 型凭据，回落默认空配置）
KAFKA_CONFIG = get_secret_json("BKAPP_INIT_KAFKA_CONFIG", {})
# 事件 kafka 拉取超时时长
EVENT_KAFKA_TIMEOUT_MS = int(os.getenv("BKAPP_EVENT_KAFKA_TIMEOUT_MS", 1000))
# 事件 kafka 最大拉取记录数
EVENT_KAFKA_MAX_RECORDS = int(os.getenv("BKAPP_EVENT_KAFKA_MAX_RECORDS", 10))
# 事件 kafka 拉取间隔时间
EVENT_KAFKA_SLEEP_TIME = float(os.getenv("BKAPP_EVENT_KAFKA_SLEEP_TIME", 0.5))

# 系统访问地址(用作 swagger 访问返回)
BK_BACKEND_URL = os.getenv("BKAPP_BACKEND_URL", BK_IAM_RESOURCE_API_HOST)

# [在Django5.x将去除]设置为true在Django 4.x发行周期中继续使用Pytz Tzinfo对象
USE_DEPRECATED_PYTZ = True

# 处理风险定时任务调度周期(分)
PROCESS_ONE_RISK_PERIODIC_TASK_MINUTE = os.getenv("BKAPP_PROCESS_ONE_RISK_PERIODIC_TASK_MINUTE", "*/10")

# 同步处理套餐结果定时任务调度周期(分)
SYNC_AUTO_RESULT_PERIODIC_TASK_MINUTE = os.getenv("BKAPP_SYNC_AUTO_RESULT_PERIODIC_TASK_MINUTE", "*/10")

# sync_auto_result 扇出：按候选数在排空窗口内自适应计算速率，避免单轮瞬间打满 SOPS 配额。
# 目标速率 = 候选数 / (排空窗口秒 × 安全系数)，再夹在 [MIN, MAX]（MAX 应低于网关配额）。
SOPS_SYNC_FANOUT_WINDOW_SECONDS = int(os.getenv("BKAPP_SOPS_SYNC_FANOUT_WINDOW_SECONDS", "600"))
SOPS_SYNC_FANOUT_SAFETY = float(os.getenv("BKAPP_SOPS_SYNC_FANOUT_SAFETY", "0.8"))
SOPS_SYNC_FANOUT_RATE_MIN = int(os.getenv("BKAPP_SOPS_SYNC_FANOUT_RATE_MIN", "1"))
SOPS_SYNC_FANOUT_RATE_MAX = int(os.getenv("BKAPP_SOPS_SYNC_FANOUT_RATE_MAX", "40"))
# 每个任务额外加 0~JITTER 秒随机抖动，避免整齐同步
SOPS_SYNC_FANOUT_JITTER = float(os.getenv("BKAPP_SOPS_SYNC_FANOUT_JITTER", "1"))

# 图表结果缓存时间(秒)
VISION_CACHE_TIMEOUT = int(os.getenv("BKAPP_VISION_CACHE_TIMEOUT", "86400"))

# 处理日志导出任务定时任务调度周期(分)
PROCESS_LOG_EXPORT_TASK_MINUTE = os.getenv("BKAPP_PROCESS_LOG_EXPORT_TASK_MINUTE", "*/5")

# 处理日志导出任务缓存锁超时时间(秒)
PROCESS_LOG_EXPORT_TASK_LOCK_TIMEOUT = int(os.getenv("BKAPP_PROCESS_LOG_EXPORT_TASK_LOCK_TIMEOUT", 60 * 60 * 24 * 2))

# 处理日志导出任务最大重试次数
PROCESS_LOG_EXPORT_TASK_MAX_REPEAT_TIMES = int(os.getenv("BKAPP_PROCESS_LOG_EXPORT_TASK_MAX_REPEAT_TIMES", 3))

# 日志导出任务调度最大时间周期(秒)
LOG_EXPORT_TASK_MAX_PERIODIC_TIME = int(os.getenv("BKAPP_LOG_EXPORT_TASK_MAX_PERIODIC_TIME", 60 * 60 * 24 * 7))

# 日志导出任务分页大小
LOG_EXPORT_TASK_PAGE_SIZE = int(os.getenv("BKAPP_LOG_EXPORT_TASK_PAGE_SIZE", 100))

# AI 助手全量导出同步直出开关：关闭时全量导出 100% 走既有异步链路（行为与历史一致）
AI_EXPORT_SYNC_ENABLED = strtobool(os.getenv("BKAPP_AI_EXPORT_SYNC_ENABLED", "True"))
# AI 助手全量导出同步直出条数上限：count 复检超过则直接创建异步导出任务（不发起同步尝试）
AI_EXPORT_SYNC_MAX_COUNT = int(os.getenv("BKAPP_AI_EXPORT_SYNC_MAX_COUNT", 10000))
# AI 助手全量导出同步直出软超时预算（秒）：每批拉取前守卫检查，超预算中止并降级异步；
# 预算预留 ~5s 给 XLSX 收尾、文件传输与网关缓冲，对齐产品端到端 30s 承诺
AI_EXPORT_SYNC_DEADLINE_SECONDS = int(os.getenv("BKAPP_AI_EXPORT_SYNC_DEADLINE_SECONDS", 25))
# AI 助手全量导出同步直出硬超时（秒）：数据拉完后允许收尾超额完成的绝对上界，超过果断降级
AI_EXPORT_SYNC_HARD_LIMIT_SECONDS = int(os.getenv("BKAPP_AI_EXPORT_SYNC_HARD_LIMIT_SECONDS", 35))
# AI 助手全量导出同步直出分页大小：异步链路 LOG_EXPORT_TASK_PAGE_SIZE(100) 过小不适用同步路径
AI_EXPORT_SYNC_PAGE_SIZE = int(os.getenv("BKAPP_AI_EXPORT_SYNC_PAGE_SIZE", 1000))
# AI 助手全量导出同步直出全局并发槽上限（Redis 租约）：满槽直接降级异步，不排队
AI_EXPORT_SYNC_CONCURRENCY = int(os.getenv("BKAPP_AI_EXPORT_SYNC_CONCURRENCY", 2))
# AI 助手全量导出同步直出首批行均成本预估（毫秒/行）：首批拉取前按 total 外推预算，基准标定后修正
AI_EXPORT_SYNC_ROW_COST_BUDGET_MS = float(os.getenv("BKAPP_AI_EXPORT_SYNC_ROW_COST_BUDGET_MS", 1.5))
# AI 助手全量导出同步直出 count 复检最长时间（秒）：超过视为集群慢，直接降级异步
AI_EXPORT_SYNC_COUNT_MAX_SECONDS = int(os.getenv("BKAPP_AI_EXPORT_SYNC_COUNT_MAX_SECONDS", 3))

# 风险导出同步阈值
RISK_EXPORT_SYNC_MAX_COUNT = int(os.getenv("BKAPP_RISK_EXPORT_SYNC_MAX_COUNT", 300))

# 风险导出异步最大风险数
RISK_EXPORT_ASYNC_MAX_COUNT = int(os.getenv("BKAPP_RISK_EXPORT_ASYNC_MAX_COUNT", 10000))

# 单个风险导出时最多拉取的关联事件数
RISK_EXPORT_EVENT_LIMIT_PER_RISK = int(os.getenv("BKAPP_RISK_EXPORT_EVENT_LIMIT_PER_RISK", 10))

# 风险导出拉取关联事件的批量大小
RISK_EXPORT_EVENT_FETCH_BATCH_SIZE = int(os.getenv("BKAPP_RISK_EXPORT_EVENT_FETCH_BATCH_SIZE", 100))

# 风险导出异步任务最大重试次数
RISK_EXPORT_TASK_MAX_RETRY = int(os.getenv("BKAPP_RISK_EXPORT_TASK_MAX_RETRY", 3))

# 风险导出异步任务重试延迟，单位秒
RISK_EXPORT_TASK_RETRY_DELAY = int(os.getenv("BKAPP_RISK_EXPORT_TASK_RETRY_DELAY", 60))

# 风险导出异步任务超时时间，默认 2 小时
RISK_EXPORT_TASK_TIME_LIMIT = int(os.getenv("BKAPP_RISK_EXPORT_TASK_TIME_LIMIT", 60 * 60 * 2))

# 初始化系统管理员
SYSTEM_ADMIN = [p for p in os.getenv("BKAPP_SYSTEM_ADMIN", "admin").split(",") if p]

# 日志字段清除时间周期(秒)
LOG_FIELD_CLEAR_PERIODIC_TIME = int(os.getenv("BKAPP_LOG_FIELD_CLEAR_PERIODIC_TIME", 60 * 60 * 24))

# 日志导出最大条数
LOG_EXPORT_MAX_COUNT = int(os.getenv("BKAPP_LOG_EXPORT_MAX_COUNT", 100000))

# 日志导出任务过期时间(天)
LOG_EXPORT_MAX_DURATION = int(os.getenv("BKAPP_LOG_EXPORT_MAX_DURATION", 30))

# 处理过期导出任务调度周期(小时)
PROCESS_EXPIRED_LOG_TASK_HOUR = os.getenv("BKAPP_PROCESS_EXPIRED_LOG_TASK_HOUR", "*/24")

# 处理过期任务最大调度时间(天)
PROCESS_EXPIRED_LOG_TASK_MAX_DURATION = int(
    os.getenv("BKAPP_PROCESS_EXPIRED_LOG_TASK_MAX_DURATION", LOG_EXPORT_MAX_DURATION + 60)
)

# 日志导出任务时卡住任务的最大查询时间范围（天）
STUCK_TASK_SEARCH_DAYS = int(os.getenv("BKAPP_STUCK_TASK_SEARCH_DAYS", 7))

# 处理状态为运行中且卡住的日志导出任务调度周期(小时)
PROCESS_STUCK_LOG_TASK_HOUR = os.getenv("BKAPP_PROCESS_STUCK_LOG_TASK_HOUR", "*/1")

# BKM 自定义事件数据源 ID。与 ACCESS_TOKEN 配对使用；未配置时事件任务
# 仍会按公共 Event 逻辑尝试投递，由 BKM 接口返回配置错误，不影响业务流程。
ALERT_DATA_ID = int(os.getenv("BKAPP_ALERT_DATA_ID", 0))

# BKM 自定义事件数据源访问令牌，必须与 ALERT_DATA_ID 属于同一数据源。
ALERT_ACCESS_TOKEN = get_secret("BKAPP_ALERT_ACCESS_TOKEN", "")

# Metric 异步上报 Celery Task 的硬时限（秒），只限制 BKM 指标 API 投递任务，
# 不是 Message、Attachment 或其他业务任务的执行超时。
MONITOR_METRIC_TASK_TIMEOUT = int(os.getenv("BKAPP_MONITOR_METRIC_TASK_TIMEOUT", 60))
# Metric 异步上报消息过期时间（秒），防止消费抖动时过期点位无限堆积默认队列。
MONITOR_METRIC_TASK_EXPIRES = int(os.getenv("BKAPP_MONITOR_METRIC_TASK_EXPIRES", 300))

# 共享 BKM 自定义 Metric 数据源 ID。配置名保留历史“日志导出状态”命名，
# 当前同时供 AI 助手等模块的自定义 Metric 复用；为 0 或 token 为空时 Metric 不投递。
LOG_EXPORT_STATUS_DATA_ID = int(os.getenv("BKAPP_LOG_EXPORT_STATUS_DATA_ID", 0))

# 共享 BKM 自定义 Metric 数据源访问令牌，必须与 LOG_EXPORT_STATUS_DATA_ID 配对使用。
LOG_EXPORT_STATUS_ACCESS_TOKEN = get_secret("BKAPP_LOG_EXPORT_STATUS_ACCESS_TOKEN", "")

# BK Log -> Doris 水位采样周期（分钟）
LOG_FLOW_PERIOD_MINUTES = max(int(os.getenv("BKAPP_LOG_FLOW_PERIOD_MINUTES", 10)), 1)
# 最近 N 个 thedate 分区日（含今天）
LOG_FLOW_STORAGE_LOOKBACK_DAYS = int(os.getenv("BKAPP_LOG_FLOW_STORAGE_LOOKBACK_DAYS", 7))
# 整轮 Doris 聚合查询 HTTP 预算（秒），上限 300s
LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT = int(os.getenv("BKAPP_LOG_FLOW_STORAGE_AGGREGATE_TIMEOUT", 120))
# 单次聚合 IN 的 ID 上限
LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH = max(int(os.getenv("BKAPP_LOG_FLOW_STORAGE_AGGREGATE_ID_BATCH", 500)), 1)
# 单批指标上报上限，运行时再按 BKM 上限裁剪
LOG_FLOW_METRIC_CHUNK_SIZE = int(os.getenv("BKAPP_LOG_FLOW_METRIC_CHUNK_SIZE", 500))
# 单轮耗时上限（秒），默认 0.75 × 采样周期
LOG_FLOW_TIME_LIMIT = int(os.getenv("BKAPP_LOG_FLOW_TIME_LIMIT", LOG_FLOW_PERIOD_MINUTES * 60 * 3 // 4))
# 防重入锁 TTL（秒），默认与 time_limit 对齐
LOG_FLOW_LOCK_TIMEOUT = int(os.getenv("BKAPP_LOG_FLOW_LOCK_TIMEOUT", LOG_FLOW_TIME_LIMIT))
LOG_FLOW_TIME_LIMIT, LOG_FLOW_LOCK_TIMEOUT = resolve_log_flow_budget(
    LOG_FLOW_PERIOD_MINUTES,
    LOG_FLOW_TIME_LIMIT,
    LOG_FLOW_LOCK_TIMEOUT,
)
# 单次 BK Log tail HTTP 预算（秒）
LOG_FLOW_SOURCE_QUERY_TIMEOUT = int(os.getenv("BKAPP_LOG_FLOW_SOURCE_QUERY_TIMEOUT", 60))

# Asset Observability（资产可观测性）
# 卡在启动中超过该时长（秒）视为异常，默认 6 小时
ASSET_SYNC_PREPARING_TIMEOUT = int(os.getenv("BKAPP_ASSET_SYNC_PREPARING_TIMEOUT", 6 * 3600))

# metric report
METRIC_REPORT_TRACE_URL = os.getenv("BKAPP_METRIC_REPORT_TRACE_URL", "")
# bkvision是否更新
BKVISION_UPDATE_CRON_MINUTE = os.getenv("BKAPP_BKVISION_UPDATE_CRON_MINUTE", "*/5")
# bkvision是否更新任务超时时间
BKVISION_UPDATE_TASK_TIMEOUT = int(os.getenv("BKAPP_BKVISION_UPDATE_TASK_TIMEOUT", 60 * 10))

# 资源类型 schema 拉取请求超时（秒）：默认 300 对齐项目对外调用档位（bk_base/bk_monitor/AI agent），
# 保持历史兼容；如需收紧可经环境变量调整（参照 AI_AGENT_API_TIMEOUT_SECONDS 模式）
FETCH_INSTANCE_SCHEMA_TIMEOUT = int(os.getenv("BKAPP_FETCH_INSTANCE_SCHEMA_TIMEOUT", "300"))

# 反向拉取需要屏蔽的高危端口
HIGH_RISK_PORTS = {
    int(port)
    for port in os.getenv(
        "BKAPP_HIGH_RISK_PORTS",
        "21,22,23,25,69,135,137,138,139,161,162,389,465,514,587,636,873,1099,2181,2375,2376,27017,3306,3389,36000,4848,50070,50075,5432,56000,5900,5901,6379,7001,7002,9200,9300,10050,10051,10250,10255,11211",  # noqa
    ).split(
        ","
    )  # noqa
}

# 检查丢失场景的间隔时间
CHECK_LOST_SCENE_INTERVAL = int(os.getenv("BKAPP_CHECK_LOST_SCENE_INTERVAL", 10))

# 1 年过期，单位秒
RECENT_USED_TTL = int(os.getenv("BKAPP_RECENT_USED_TTL", 60 * 60 * 24 * 365))

# CORS 允许的 header
CORS_EXPOSE_HEADERS = ['Content-Disposition']

# Doris 事件表入库配置
EVENT_DORIS_EXPIRES = os.getenv("BKAPP_EVENT_DORIS_EXPIRES", "1080d")

# 普通日志 BKBase V4 Doris 副本新建时的可选保留期；空值沿用平台默认。
LOG_DORIS_EXPIRES = os.getenv("BKAPP_LOG_DORIS_EXPIRES", "")

# 日志订阅查询最大时间范围（毫秒），默认 30 天
LOG_SUBSCRIPTION_MAX_TIME_RANGE = int(os.getenv("BKAPP_LOG_SUBSCRIPTION_MAX_TIME_RANGE", 30 * 24 * 60 * 60 * 1000))

# 同步上游请求和流式响应体读取的默认时限，单位秒。
API_TOOL_EXECUTE_DEFAULT_TIMEOUT = int(os.getenv("BKAPP_API_TOOL_EXECUTE_DEFAULT_TIMEOUT", 120))
# 非 JSON 摘录和异步上游错误提示的最大字符数。
API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR = int(os.getenv("BKAPP_API_TOOL_EXECUTE_DEFAULT_MAX_RETURN_CHAR", 1000))
# 普通 JSON 或单个 Multipart JSON 部分的上限，单位字节，限制解析时的内存占用。
API_TOOL_HTTP_MAX_JSON_BYTES = int(os.getenv("BKAPP_API_TOOL_HTTP_MAX_JSON_BYTES", 16 * 1024 * 1024))
# 单次调用额外留存的请求与响应正文预算，单位字节。超限仅省略排查副本，不截断业务结果。
API_TOOL_EXCHANGE_MAX_BYTES = int(os.getenv("BKAPP_API_TOOL_EXCHANGE_MAX_BYTES", 1024 * 1024))
# 单附件的读取上限，默认 500 MiB。大文件分片读入临时文件。
API_TOOL_ATTACHMENT_MAX_FILE_BYTES = int(os.getenv("BKAPP_API_TOOL_ATTACHMENT_MAX_FILE_BYTES", 500 * 1024 * 1024))
# API 工具附件按 MIME 类型决定是否允许内联预览。显式留空可关闭预览，不影响源文件下载和 PDF 导出。
API_TOOL_PREVIEW_CONTENT_TYPES = {
    item.strip().lower()
    for item in os.getenv(
        "BKAPP_API_TOOL_PREVIEW_CONTENT_TYPES",
        "text/markdown,text/html,text/plain,application/json,image/png,image/jpeg,image/gif,image/webp",
    ).split(",")
    if item.strip()
}
# PDF 排版会在 Web 进程展开整篇正文，转换上限独立于源文件下载上限。
API_TOOL_PDF_MAX_SOURCE_BYTES = int(os.getenv("BKAPP_API_TOOL_PDF_MAX_SOURCE_BYTES", 1024 * 1024))
# 单个 Multipart 响应最多包含 20 个附件，另可携带一个 JSON 分片。
API_TOOL_ATTACHMENT_MAX_FILES = int(os.getenv("BKAPP_API_TOOL_ATTACHMENT_MAX_FILES", 20))
# 流式响应体总量上限，单位字节。默认容纳所有附件和 JSON，并为 Multipart 头与边界预留 4 MiB。
API_TOOL_ATTACHMENT_MAX_RESPONSE_BYTES = int(
    os.getenv(
        "BKAPP_API_TOOL_ATTACHMENT_MAX_RESPONSE_BYTES",
        API_TOOL_ATTACHMENT_MAX_FILE_BYTES * API_TOOL_ATTACHMENT_MAX_FILES
        + API_TOOL_HTTP_MAX_JSON_BYTES
        + 4 * 1024 * 1024,
    )
)
# 单进程并行处理的文件类响应数量，限制临时文件和存储并发。
API_TOOL_ATTACHMENT_CONCURRENCY = int(os.getenv("BKAPP_API_TOOL_ATTACHMENT_CONCURRENCY", 4))
if API_TOOL_ATTACHMENT_CONCURRENCY <= 0:
    raise ImproperlyConfigured("API tool attachment concurrency must be positive")
# 异步受理和单步试调的 HTTP 请求及流式读体时限，单位秒。
API_TOOL_SUBMIT_HTTP_TIMEOUT = int(os.getenv("BKAPP_API_TOOL_SUBMIT_HTTP_TIMEOUT", 10))
# Beat 的扫描周期，单位秒。每条记录的轮询时刻还取决于任务配置和队列等待。
API_TOOL_POLL_SCAN_INTERVAL = int(os.getenv("BKAPP_API_TOOL_POLL_SCAN_INTERVAL", 10))
# 一轮最多派发的到期 processing 记录数。
API_TOOL_POLL_SCAN_BATCH = int(os.getenv("BKAPP_API_TOOL_POLL_SCAN_BATCH", 100))
if min(API_TOOL_POLL_SCAN_INTERVAL, API_TOOL_POLL_SCAN_BATCH) <= 0:
    raise ImproperlyConfigured("API tool poll scan interval and batch size must be positive")
# 单轮上游 HTTP 的时限上限，单位秒，实际值受任务剩余时间约束。
API_TOOL_POLL_HTTP_TIMEOUT = int(os.getenv("BKAPP_API_TOOL_POLL_HTTP_TIMEOUT", 30))
# 单次 Celery 轮询的执行预算，单位秒，涵盖 HTTP、附件转存和结果发布。
API_TOOL_POLL_TASK_TIME_LIMIT = int(os.getenv("BKAPP_API_TOOL_POLL_TASK_TIME_LIMIT", 120))
# 软时限为本轮未发布附件腾出清理窗口。缩短旧硬时限时，默认值也随之缩短。
API_TOOL_POLL_TASK_SOFT_TIME_LIMIT = int(
    os.getenv("BKAPP_API_TOOL_POLL_TASK_SOFT_TIME_LIMIT", max(1, API_TOOL_POLL_TASK_TIME_LIMIT - 20))
)
if not 0 < API_TOOL_POLL_TASK_SOFT_TIME_LIMIT < API_TOOL_POLL_TASK_TIME_LIMIT:
    raise ImproperlyConfigured("API tool poll task time limits must satisfy 0 < soft < hard")
if not 0 < API_TOOL_POLL_HTTP_TIMEOUT < API_TOOL_POLL_TASK_TIME_LIMIT:
    raise ImproperlyConfigured("API tool poll time limits must satisfy 0 < HTTP < task hard limit")

# 下载已发布附件从请求存储到校验完读体的时间预算，单位秒。
API_TOOL_ATTACHMENT_DOWNLOAD_TIMEOUT = int(os.getenv("BKAPP_API_TOOL_ATTACHMENT_DOWNLOAD_TIMEOUT", 120))
if API_TOOL_ATTACHMENT_DOWNLOAD_TIMEOUT <= 0:
    raise ImproperlyConfigured("API tool attachment download timeout must be positive")

# 共享候选通过 Debug Query 请求 BKBase 的 HTTP 预算，单位秒。
API_TOOL_CANDIDATE_QUERY_TIMEOUT = float(os.getenv("BKAPP_API_TOOL_CANDIDATE_QUERY_TIMEOUT", 10))
if not 0.001 <= API_TOOL_CANDIDATE_QUERY_TIMEOUT < 300:
    raise ImproperlyConfigured("API tool candidate query timeout must be at least 0.001s and below 300s")


# SDK 配置
BKAPP_GO_SDK_CONFIG = os.getenv("BKAPP_GO_SDK_CONFIG", "")
BKAPP_JAVA_SDK_CONFIG = os.getenv("BKAPP_JAVA_SDK_CONFIG", "")
BKAPP_PYTHON_SDK_CONFIG = os.getenv("BKAPP_PYTHON_SDK_CONFIG", "")

# 审计文档配置
BKAPP_AUDIT_ACCESS_GUIDE = os.getenv("BKAPP_AUDIT_ACCESS_GUIDE", "")
BKAPP_AUDIT_OPERATION_LOG_RECORD_STANDARDS = os.getenv("BKAPP_AUDIT_OPERATION_LOG_RECORD_STANDARDS", "")

# Agent 用户态授权 ping 配置，完整 JSON 在系统初始化时写入 GlobalMetaConfig。
BKAPP_AGENT_AUTH_CONFIG = os.getenv("BKAPP_AGENT_AUTH_CONFIG", "{}")

# 申请场景权限企业微信UIN
BKAPP_IEGSEC_HELPER = os.getenv("BKAPP_IEGSEC_HELPER", "")

# 审计中心场景的iwiki链接
BKAPP_SCENE_IWIKI_URL = os.getenv("BKAPP_SCENE_IWIKI_URL", "")

"""
以下为框架代码 请勿修改
"""
# celery settings
if IS_USE_CELERY:
    INSTALLED_APPS = locals().get("INSTALLED_APPS", [])
    INSTALLED_APPS += (
        "django_celery_beat",
        "django_celery_results",
    )
    CELERY_ENABLE_UTC = True
    CELERYBEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
    CELERY_RESULT_BACKEND = 'django-db'

# remove disabled apps
if locals().get("DISABLED_APPS"):
    INSTALLED_APPS = locals().get("INSTALLED_APPS", [])
    DISABLED_APPS = locals().get("DISABLED_APPS", [])

    INSTALLED_APPS = [_app for _app in INSTALLED_APPS if _app not in DISABLED_APPS]

    _keys = (
        "AUTHENTICATION_BACKENDS",
        "DATABASE_ROUTERS",
        "FILE_UPLOAD_HANDLERS",
        "MIDDLEWARE",
        "PASSWORD_HASHERS",
        "TEMPLATE_LOADERS",
        "STATICFILES_FINDERS",
        "TEMPLATE_CONTEXT_PROCESSORS",
    )

    import itertools

    for _app, _key in itertools.product(DISABLED_APPS, _keys):
        if locals().get(_key) is None:
            continue
        locals()[_key] = tuple([_item for _item in locals()[_key] if not _item.startswith(_app + ".")])
