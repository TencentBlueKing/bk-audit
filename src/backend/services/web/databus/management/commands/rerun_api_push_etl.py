"""按采集项补跑 API PUSH 清洗创建。

V3 用 processing_id / bkbase_table_id 判断完成。
V4 成功时写入 bkbase_v4_resources.clean，不写这两个旧字段。
--list 只列出未完成项。
"""

from django.core.management.base import BaseCommand, CommandError

from services.web.bkbase.common import get_bkbase_version
from services.web.bkbase.constants import BKBaseVersion
from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig
from services.web.databus.tasks import create_api_push_etl


def _binding(collector):
    resources = collector.bkbase_v4_resources
    return resources if isinstance(resources, dict) else {}


def _v4_clean_complete(collector):
    """V4 清洗完成：已写入非空 clean，且首次创建认领已经确认。"""
    binding = _binding(collector)
    clean = binding.get("clean")
    return isinstance(clean, dict) and bool(clean) and not binding.get("clean_pending_create")


def _clean_complete(collector):
    if get_bkbase_version() == BKBaseVersion.V4:
        return _v4_clean_complete(collector)
    return bool(collector.processing_id) and bool(collector.bkbase_table_id)


def _clean_detail(collector):
    if get_bkbase_version() == BKBaseVersion.V4:
        binding = _binding(collector)
        return f"clean={binding.get('clean')}, clean_pending_create={binding.get('clean_pending_create')}"
    return f"processing_id={collector.processing_id}, bkbase_table_id={collector.bkbase_table_id}"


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
            if not _clean_complete(item)
        ]

    def _list(self):
        collectors = self._incomplete_collectors()
        if not collectors:
            self.stdout.write("无清洗未完成的 API PUSH 采集项")
            return
        v4 = get_bkbase_version() == BKBaseVersion.V4
        columns = ["system_id", "collector_config_id", "name", "bk_data_id"]
        columns.extend(["clean", "clean_pending_create"] if v4 else ["processing_id", "bkbase_table_id"])
        columns.append("updated_at")
        self.stdout.write("\t".join(columns))
        for item in collectors:
            binding = _binding(item)
            identity = (
                [str(binding.get("clean") or ""), str(binding.get("clean_pending_create") or "")]
                if v4
                else [str(item.processing_id), str(item.bkbase_table_id)]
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

        # 同步执行创建任务（任务内部自带重试），随后回读校验是否补齐
        create_api_push_etl(collector_config_id)

        collector.refresh_from_db()
        if _clean_complete(collector):
            self.stdout.write(self.style.SUCCESS(f"采集项 {collector_config_id} 清洗已补：{_clean_detail(collector)}"))
            return
        raise CommandError(f"采集项 {collector_config_id} 补跑后清洗仍不完整：{_clean_detail(collector)}")
