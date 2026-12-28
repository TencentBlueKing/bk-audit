"""部署命令上下文只用于日志，不参与初始化决策。"""

import re
from contextlib import contextmanager, suppress
from contextvars import ContextVar

from blueapps.utils.logger import logger
from django.conf import settings
from django.core.management.base import CommandError

from core.sensitive import scrub
from core.tenant import use_multi_tenant_mode
from services.web.bkbase.constants import BKBaseVersion
from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.entry.init.v4_wait import BKBaseV4InitTimeout

_ACTIVE = ContextVar("deployment_diagnostics", default=None)
_IDENTIFIER = re.compile(r"[\w./-]{1,128}")


def log_identifier(value):
    """只展示单行短标识；不把连接串或复杂配置误作标识输出。"""
    if value is None or value == "":
        return "未填写"
    text = scrub(value)
    return text if _IDENTIFIER.fullmatch(text) and not text.startswith("//") else "已省略"


def _tenant_scope():
    multi_tenant = use_multi_tenant_mode()
    tenant = settings.AUDIT_INSTANCE_TENANT_ID if multi_tenant else settings.BK_TENANT_ID
    return log_identifier(tenant), "多租户" if multi_tenant else "单租户"


def in_deploy_init() -> bool:
    """区分部署期间的判断和普通资源调用。"""
    return _ACTIVE.get() is not None


def log_deploy_info(message, *args):
    """日志处理器故障不应改变初始化或 Worker 的结果。"""
    with suppress(Exception):
        logger.info(message, *args)


def set_deploy_step(step):
    """记录确实执行到的步骤，供命令失败摘要引用。"""
    if (progress := _ACTIVE.get()) is not None:
        progress.step = step
        progress.detail = None
        log_deploy_info("[%s] 步骤开始｜%s｜%s", progress.label, progress.scope, step)


def set_deploy_failure(detail):
    """记录调用点明知可展示的原因；禁止传异常正文或请求/响应。"""
    if (progress := _ACTIVE.get()) is not None:
        progress.detail = detail


def log_deploy_result(label, space, message, *args):
    """用同一租户、审计空间格式记录声明判断或本地持久化结果。"""
    tenant, _ = _tenant_scope()
    log_deploy_info("[%s] tenant=%s, space=%s｜" + message, label, tenant, log_identifier(space), *args)


class _DeployProgress:
    def __init__(self, stdout, preflight):
        self.stdout = stdout
        tenant, _ = _tenant_scope()
        self.scope = f"tenant={tenant}, space={log_identifier(settings.DEFAULT_NAMESPACE)}"
        self.preflight = preflight
        self.step = "命令参数"
        self.detail = None

    @property
    def label(self):
        return "部署预检" if self.preflight else "部署初始化"

    def start_preflight(self):
        self.preflight = True
        set_deploy_step("校验部署声明")

    def pass_preflight(self):
        self.finish("通过", "仅校验声明，未验证平台资源是否可用。")
        self.preflight = False

    def finish(self, outcome, *details, step=None):
        self.stdout.write(f"[{self.label}] {outcome}｜{self.scope}｜步骤：{step or self.step}")
        for line in details:
            if line:
                self.stdout.write(f"  {line}")

    def fail(self):
        if self.preflight:
            next_step = "未访问平台或数据库；请按字段定位或命令错误修正配置，再执行只读预检。"
        else:
            next_step = "请先按本步骤的日志和命令错误核对失败原因。"
        self.finish("失败", self.detail, next_step)


@contextmanager
def deploy_command(stdout, command, mode, *, preflight=False):
    """为命令输出边界和最后执行步骤，保留原有异常转换与堆栈。"""
    progress = _DeployProgress(stdout, preflight)
    _, tenancy = _tenant_scope()
    version = getattr(settings, "BKBASE_API_VERSION", BKBaseVersion.V3)
    version = version if version in BKBaseVersion.values else "配置无效"
    stdout.write(f"[{progress.label}] 开始｜{progress.scope}｜command={command}，{mode}，{tenancy}，BKBase={version}")
    token = _ACTIVE.set(progress)
    try:
        yield progress
    except BKBaseV4InitTimeout as error:
        progress.finish("等待超时", error.diagnostic_detail, "请先查本步骤日志，核对资源最后一次确认的状态。")
        raise CommandError(str(error)) from None
    except BKBaseResourceMappingError as error:
        progress.fail()
        raise CommandError(str(error)) from None
    except Exception:
        progress.fail()
        raise
    finally:
        _ACTIVE.reset(token)
