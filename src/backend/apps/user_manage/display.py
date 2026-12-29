"""仅在输出边界转换租户用户标识，不改变鉴权及通知投递使用的账号。"""

import logging
from time import monotonic
from typing import Iterable

from bk_resource import api

from core.tenant import use_multi_tenant_mode
from core.utils.data import data_chunks

logger = logging.getLogger(__name__)
DISPLAY_BATCH_SIZE = 100
DISPLAY_LOOKUP_BUDGET_SECONDS = 5


def user_display_names(usernames: Iterable[str]) -> dict[str, str]:
    """按本次调用去重。批次不可用时让调用方保留原标识。"""
    if not use_multi_tenant_mode():
        return {}
    unique = list(dict.fromkeys(u for u in usernames if isinstance(u, str) and u.strip() and "," not in u))
    names = {}
    # 姓名只用于展示，服务异常或延迟过高时不再为剩余批次等待。
    deadline = monotonic() + DISPLAY_LOOKUP_BUDGET_SECONDS
    for batch in data_chunks(unique, DISPLAY_BATCH_SIZE):
        if monotonic() >= deadline:
            break
        try:
            rows = api.user_manage.batch_query_user_display_info(bk_usernames=",".join(batch))
        except Exception as exc:
            logger.warning("BKUser display query failed: %s, count=%d", type(exc).__name__, len(batch))
            break
        if not isinstance(rows, list):
            break
        for row in rows:
            if not isinstance(row, dict):
                continue
            key, name = row.get("bk_username"), row.get("display_name")
            if key in batch and isinstance(name, str) and name.strip():
                names[key] = name
    return names


def format_users(users, names: dict[str, str], separator: str = ",") -> str:
    if not isinstance(users, list):
        return str(users)
    return separator.join(names.get(str(user), str(user)) for user in users)
