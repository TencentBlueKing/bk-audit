"""为同一次 BKBase V4 初始化提供共享的有界等待。"""

from collections.abc import Callable, Mapping
from time import monotonic, sleep

from bk_resource.exceptions import APIRequestError
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

from api.bk_base_v4.default import (
    INIT_DEADLINE,
    InitDeadlineBeforeSend,
    is_init_deadline_before_send,
)
from core.sensitive import scrub

POLL_INTERVAL_SECONDS = 5
STAGE_LABELS = {
    "Redis registration": "Redis 登记",
    "IAM system snapshot": "IAM 系统快照",
    "deployment finalize": "finalize 资源就绪检查",
}


class BKBaseV4InitTimeout(Exception):
    """本轮观察超时，不代表远端已进入失败态。"""

    diagnostic_detail = None


class V4InitWait:
    def __init__(self, seconds: int):
        self.started = monotonic()
        self.deadline = self.started + seconds

    @classmethod
    def from_settings(cls) -> "V4InitWait":
        value = str(settings.BKBASE_V4_INIT_TIMEOUT_SECONDS).strip()
        if not value.isascii() or not value.isdecimal() or int(value) <= 0:
            raise ImproperlyConfigured("BKAPP_BKBASE_V4_INIT_TIMEOUT_SECONDS must be a positive integer")
        return cls(int(value))

    def until_ready(self, stage: str, check: Callable[[], Mapping[str, str]]) -> None:
        """只重跑一步推进函数，绝不吞掉明确业务错误。"""
        pending = {}
        observed = 0
        last_reported = None
        before_send = False
        label = STAGE_LABELS.get(stage, stage)
        token = INIT_DEADLINE.set(self.deadline)
        try:
            while self.deadline > monotonic():
                try:
                    pending = check()
                except (APIRequestError, InitDeadlineBeforeSend) as error:
                    if not is_init_deadline_before_send(error):
                        raise
                    before_send = True
                    break
                observed += 1
                remaining = self.deadline - monotonic()
                if remaining <= 0:
                    break
                if not pending:
                    elapsed = (self.deadline - self.started) - remaining
                    print(f"[InitBKBaseV4] {label} 已确认就绪，本阶段观察 {observed} 次；本轮共耗时 {elapsed:.0f} 秒。")
                    return
                observation = self._describe(pending)
                if observation != last_reported:
                    print(f"[InitBKBaseV4] {label} 尚未就绪，第 {observed} 次观察：{observation}")
                    last_reported = observation
                sleep(min(POLL_INTERVAL_SECONDS, remaining))
        finally:
            INIT_DEADLINE.reset(token)
        detail = f"本轮共耗时 {monotonic() - self.started:.0f} 秒"
        if observed:
            state = self._describe(pending) if pending else "检查未返回待办，但结果未在时限内确认"
            detail += f"；本阶段观察 {observed} 次；最后观察：{state}"
        else:
            detail += "；本阶段未取得观察结果"
        if before_send:
            detail += "；下一请求因等待预算耗尽未发送"
        error = BKBaseV4InitTimeout(f"[InitBKBaseV4] {stage} 等待超时：{detail}")
        error.diagnostic_detail = f"{label}，{detail}"
        raise error

    @staticmethod
    def _describe(pending: Mapping[str, str]) -> str:
        return ", ".join(" ".join(scrub(f"{key}={reason}").splitlines()) for key, reason in pending.items())
