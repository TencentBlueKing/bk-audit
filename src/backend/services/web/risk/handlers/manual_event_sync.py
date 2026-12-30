"""手工事件的同步标志表示对应的事件已经能从事件 Doris 表读取。"""
import logging
from collections import defaultdict

from django.conf import settings

from api.bk_base.constants import StorageType
from core.utils.data import data_chunks
from services.web.bkbase import query as bkbase_query
from services.web.risk.handlers.event_query import RiskEventDorisQueryService
from services.web.risk.models import ManualEvent
from services.web.risk.utils.event_time import event_millis, event_partition_dates

logger = logging.getLogger(__name__)


def _visible_ids(namespace: str, events: list[ManualEvent]) -> set[int]:
    table = RiskEventDorisQueryService._get_event_table(namespace)
    expected = {
        str(e.pk): (e.pk, str(e.strategy_id), e.raw_event_id, str(event_millis(e.event_time))) for e in events
    }
    # 只拼接经表名校验的 RT、主库整数和本地日期。raw_event_id 不进入 SQL。
    ids = ",".join(str(int(e.pk)) for e in events)
    stamps = {event_millis(e.event_time) for e in events}
    dates = sorted({event_partition_dates(ms, ms)[0] for ms in stamps})
    partitions = ",".join(f"'{day}'" for day in dates)
    times = ",".join(map(str, sorted(stamps)))
    sql = (
        "SELECT DISTINCT manual_event_id, strategy_id, raw_event_id, dtEventTimeStamp AS event_ms "
        f"FROM {table} WHERE thedate IN ({partitions}) AND dtEventTimeStamp IN ({times}) "
        f"AND manual_event_id IN ({ids}) LIMIT {len(events)}"
    )
    response = bkbase_query.query_sync(
        sql=sql, prefer_storage=StorageType.DORIS.value, scene="risk_manual_event_status", request_timeout=5
    )
    confirmed = set()
    for row in response["list"]:
        if not isinstance(row, dict):
            continue
        candidate = expected.get(str(row.get("manual_event_id")))
        identity = (str(row.get("strategy_id")), row.get("raw_event_id"), str(row.get("event_ms")))
        if candidate and candidate[1:] == identity:
            confirmed.add(candidate[0])
    return confirmed


def confirm_manual_events(events: list[ManualEvent]) -> set[int]:
    """调用方预取 strategy。查询失败的分组保留本地记录，等待下一轮核对。"""
    groups = defaultdict(list)
    for event in events:
        groups[event.strategy.namespace or settings.DEFAULT_NAMESPACE].append(event)
    confirmed = set()
    for namespace, group in groups.items():
        for batch in data_chunks(group, 100):
            try:
                confirmed.update(_visible_ids(namespace, batch))
            except Exception as exc:  # NOCC:broad-except(外部查询异常时不能清除本地记录)
                logger.warning("Manual event lookup failed namespace=%s error=%s", namespace, type(exc).__name__)
                break
    if confirmed:
        ManualEvent.objects.filter(pk__in=confirmed, manual_synced=False).update(manual_synced=True)
    return confirmed
