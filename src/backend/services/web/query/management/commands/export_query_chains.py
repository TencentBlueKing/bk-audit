"""从静态清单导出查询行为，不连接 BKBase 或 BKLog。"""
import json
from collections.abc import Iterable
from dataclasses import asdict

from django.core.management.base import BaseCommand, CommandParser

from services.web.bkbase.query_registry import QUERY_CHAINS


class Command(BaseCommand):
    help = "导出查询链路的路由、时间、权限和结果处理约定"
    requires_system_checks = []

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument("--format", choices=("markdown", "json"), default="markdown")

    def handle(self, *args, **options) -> str:
        rows = [asdict(spec) for spec in QUERY_CHAINS]
        if options["format"] == "json":
            return json.dumps(rows, indent=2, ensure_ascii=False)

        def line(values: Iterable[object]) -> str:
            cells = ("按场景" if value is None else str(value).replace("|", r"\|") for value in values)
            return "| " + " | ".join(cells) + " |"

        columns = rows[0].keys()
        return "\n".join([line(columns), line(["---"] * len(columns)), *(line(row.values()) for row in rows)])
