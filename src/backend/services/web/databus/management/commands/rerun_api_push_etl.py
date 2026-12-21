"""按采集项补跑 API PUSH 清洗创建。

V3 用 processing_id / bkbase_table_id 判断完成。
V4 成功时写入 bkbase_v4_resources.clean，不写这两个旧字段。
--list 只列出未完成项。
"""

from django.core.management.base import BaseCommand, CommandError

from services.web.bkbase.clean import (
    V3_CLEAN_START_PENDING_KEY,
    observe_collector_clean,
)
from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig
from services.web.databus.tasks import create_api_push_etl


def _binding(collector):
    resources = collector.bkbase_v4_resources
    return resources if isinstance(resources, dict) else {}


def _v4_clean_created(collector):
    """V4 已确认写入 Clean 引用，且首次创建认领已经结束。"""
    binding = _binding(collector)
    clean = binding.get("clean")
    return (
        isinstance(clean, dict)
        and bool(clean)
        and not binding.get("clean_pending_create")
        and not binding.get("clean_create_rejection")
        and binding.get("pending_action") != "delete"
    )


def _v4_clean_complete(collector):
    """V4 清洗完成：clean 已确认写入、首次认领已结束且任务已运行。"""
    return _v4_clean_created(collector) and _binding(collector).get("clean_ready") is True


def _v3_clean_complete(collector):
    binding = _binding(collector)
    return (
        bool(collector.processing_id)
        and bool(collector.bkbase_table_id)
        and binding.get(V3_CLEAN_START_PENDING_KEY) is not True
    )


def _clean_complete(collector):
    if get_bkbase_version() == BKBaseVersion.V4:
        return _v4_clean_complete(collector)
    return _v3_clean_complete(collector)


def _clean_detail(collector):
    binding = _binding(collector)
    if get_bkbase_version() == BKBaseVersion.V4:
        detail = (
            f"clean={binding.get('clean')}, clean_ready={binding.get('clean_ready')}, "
            f"clean_pending_create={binding.get('clean_pending_create')}"
        )
        if binding.get("clean_message"):
            detail += f", clean_message={binding.get('clean_message')}"
        if binding.get("clean_create_rejection"):
            detail += f", clean_create_rejection={binding.get('clean_create_rejection')}" "；需通过已授权的清洗编辑入口重新保存"
        return detail
    detail = (
        f"processing_id={collector.processing_id}, bkbase_table_id={collector.bkbase_table_id}, "
        f"v3_clean_start_pending={binding.get(V3_CLEAN_START_PENDING_KEY)}"
    )
    if binding.get("v3_clean_start_message"):
        detail += f", v3_clean_start_message={binding.get('v3_clean_start_message')}"
    return detail


class Command(BaseCommand):
    help = "列出/补跑 API PUSH 清洗未完成的采集项"

    def add_arguments(self, parser):
        parser.add_argument("--collector-config-id", type=int, default=None, help="指定要补跑的采集项 ID")
        parser.add_argument("--list", action="store_true", help="仅列出清洗未完成的 API PUSH 采集项")

    @staticmethod
    def _incomplete_collectors():
        # 列表和补跑回读共用同一完成标准，避免 V4 把已写入 clean 的采集项当成未完成。
        return [
            item
            for item in CollectorConfig.objects.filter(custom_type=CustomTypeEnum.OTLP_LOG.value).order_by(
                "collector_config_id"
            )
            if _binding(item).get("pending_action") != "delete" and not _clean_complete(item)
        ]

    def _list(self):
        collectors = self._incomplete_collectors()
        if not collectors:
            self.stdout.write("无清洗未完成的 API PUSH 采集项")
            return
        v4 = get_bkbase_version() == BKBaseVersion.V4
        columns = ["system_id", "collector_config_id", "name", "bk_data_id"]
        columns.extend(
            ["clean", "clean_ready", "clean_pending_create", "clean_create_rejection", "clean_action_hint"]
            if v4
            else ["processing_id", "bkbase_table_id", "v3_clean_start_pending"]
        )
        columns.append("updated_at")
        self.stdout.write("\t".join(columns))
        for item in collectors:
            binding = _binding(item)
            identity = (
                [
                    str(binding.get("clean") or ""),
                    str(binding.get("clean_ready") or ""),
                    str(binding.get("clean_pending_create") or ""),
                    str(binding.get("clean_create_rejection") or ""),
                    ("需通过已授权的清洗编辑入口重新保存" if binding.get("clean_create_rejection") else ""),
                ]
                if v4
                else [
                    str(item.processing_id),
                    str(item.bkbase_table_id),
                    str(binding.get(V3_CLEAN_START_PENDING_KEY) or ""),
                ]
            )
            self.stdout.write(
                "\t".join(
                    [
                        item.system_id,
                        str(item.collector_config_id),
                        item.collector_config_name,
                        str(item.bk_data_id),
                        *identity,
                        str(item.updated_at or ""),
                    ]
                )
            )
        self.stdout.write(f"共 {len(collectors)} 个待处理采集项")

    def handle(self, *args, **options):
        if options["list"] or options["collector_config_id"] is None:
            self._list()
            return

        collector_config_id = options["collector_config_id"]
        collector = CollectorConfig.objects.filter(collector_config_id=collector_config_id).first()
        if not collector:
            raise CommandError(f"采集项 {collector_config_id} 不存在")
        if collector.custom_type != CustomTypeEnum.OTLP_LOG.value:
            raise CommandError(f"采集项 {collector_config_id} 不是 API PUSH（custom_type={collector.custom_type}）")
        binding = _binding(collector)
        if binding.get("pending_action") == "delete":
            raise CommandError(f"采集项 {collector_config_id} 正在删除清洗，不执行补跑或状态确认")
        if _clean_complete(collector):
            self.stdout.write(f"采集项 {collector_config_id} 清洗已完成，跳过补跑：{_clean_detail(collector)}")
            return
        if get_bkbase_version() == BKBaseVersion.V4 and binding.get("clean_create_rejection"):
            raise CommandError(
                f"采集项 {collector_config_id} 清洗创建曾被明确拒绝，自动补跑不会重新发起：" f"{_clean_detail(collector)}；请通过已授权的清洗编辑入口修正后重新保存"
            )
        if get_bkbase_version() == BKBaseVersion.V4 and _v4_clean_created(collector):
            result = observe_collector_clean(collector)
            collector.refresh_from_db()
            if _clean_complete(collector):
                self.stdout.write(self.style.SUCCESS(f"采集项 {collector_config_id} 清洗状态已确认：{_clean_detail(collector)}"))
                return
            message = result.get("message") or ""
            suffix = f"；{message}" if message else ""
            raise CommandError(f"采集项 {collector_config_id} 清洗已创建但尚未就绪：{_clean_detail(collector)}{suffix}")

        # 同步执行创建任务（任务内部自带重试），随后回读校验是否补齐
        create_api_push_etl(collector_config_id)

        collector.refresh_from_db()
        if _clean_complete(collector):
            self.stdout.write(self.style.SUCCESS(f"采集项 {collector_config_id} 清洗已补：{_clean_detail(collector)}"))
            return
        raise CommandError(f"采集项 {collector_config_id} 补跑后清洗仍不完整：{_clean_detail(collector)}")
