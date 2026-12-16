"""按采集项补跑 API PUSH 清洗创建；默认只读列出清洗未完成的采集项。"""

from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q

from services.web.databus.constants import CustomTypeEnum
from services.web.databus.models import CollectorConfig
from services.web.databus.tasks import create_api_push_etl


class Command(BaseCommand):
    help = "列出/补跑 API PUSH 清洗未完成的采集项"

    def add_arguments(self, parser):
        parser.add_argument("--collector-config-id", type=int, default=None, help="指定要补跑的采集项 ID")
        parser.add_argument("--list", action="store_true", help="仅列出清洗未完成的 API PUSH 采集项")

    @staticmethod
    def _incomplete_collectors():
        # 清洗未完成：API PUSH（OTLP 日志）且 processing_id / bkbase_table_id 为空
        return (
            CollectorConfig.objects.filter(custom_type=CustomTypeEnum.OTLP_LOG.value)
            .filter(
                Q(processing_id__isnull=True)
                | Q(processing_id="")
                | Q(bkbase_table_id__isnull=True)
                | Q(bkbase_table_id="")
            )
            .order_by("collector_config_id")
        )

    def _list(self):
        collectors = list(self._incomplete_collectors())
        if not collectors:
            self.stdout.write("无清洗未完成的 API PUSH 采集项")
            return
        self.stdout.write(
            "system_id\tcollector_config_id\tname\tbk_data_id\tprocessing_id\tbkbase_table_id\tupdated_at"
        )
        for item in collectors:
            self.stdout.write(
                "\t".join(
                    [
                        item.system_id,
                        str(item.collector_config_id),
                        item.collector_config_name,
                        str(item.bk_data_id),
                        str(item.processing_id),
                        str(item.bkbase_table_id),
                        str(item.updated_at or ""),
                    ]
                )
            )
        self.stdout.write(f"共 {len(collectors)} 个待处理采集项")

    def handle(self, *args, **options):
        collector_config_id = options["collector_config_id"]
        if collector_config_id is None or options["list"]:
            self._list()
            if collector_config_id is None:
                return

        collector = CollectorConfig.objects.filter(collector_config_id=collector_config_id).first()
        if not collector:
            raise CommandError(f"采集项 {collector_config_id} 不存在")
        if collector.custom_type != CustomTypeEnum.OTLP_LOG.value:
            raise CommandError(f"采集项 {collector_config_id} 不是 API PUSH（custom_type={collector.custom_type}）")

        # 同步执行创建任务（任务内部自带重试），随后回读校验是否补齐
        create_api_push_etl(collector_config_id)

        collector.refresh_from_db()
        if collector.processing_id and collector.bkbase_table_id:
            self.stdout.write(
                self.style.SUCCESS(
                    f"采集项 {collector_config_id} 清洗已补："
                    f"processing_id={collector.processing_id}, bkbase_table_id={collector.bkbase_table_id}"
                )
            )
            return
        raise CommandError(
            f"采集项 {collector_config_id} 补跑后清洗仍不完整："
            f"processing_id={collector.processing_id}, bkbase_table_id={collector.bkbase_table_id}"
        )
