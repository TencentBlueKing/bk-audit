"""独立只读检查，不接入部署初始化。"""
import json
import logging
import os
from contextlib import nullcontext

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.utils.timezone import now

from core.tenant import use_multi_tenant_mode
from services.web.entry.deploy_checks.diagnostics import identifier
from services.web.entry.deploy_checks.probe import NON_ERRORS, Probe


def sections(scope):
    # 按需加载：不适用模式不加载部署检查依赖。
    if scope != "external":
        from services.web.entry.deploy_checks.local import local

        yield local
    if scope != "local":
        from services.web.entry.deploy_checks import external

        yield from (
            external.dependencies,
            external.user_checks,
            external.itsm_checks,
            external.sops_checks,
            external.vision_checks,
            external.platform,
            external.cmsi_checks,
        )


class Command(BaseCommand):
    help = "只读核对当前多租户 V4 实例本地登记和外部依赖，不执行修复"
    requires_system_checks = []

    def add_arguments(self, parser):
        parser.add_argument(
            "--scope", choices=("all", "local", "external"), default="all", help="默认检查全部；local 仅本地，external 仅外部依赖"
        )
        parser.add_argument("--output", help="新建 JSONL 报告，不覆盖已有文件")

    def handle(self, *args, scope, output, **options):
        try:
            report = (
                open(output, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600))
                if output
                else nullcontext()
            )
        except OSError as exc:
            raise CommandError("无法新建报告，请检查路径、权限及文件是否已存在") from exc
        with report as stream:
            # SDK 在失败时记录响应原文和 traceback；独立命令只输出脱敏证据，结束即恢复。
            previous = logging.root.manager.disable
            try:
                logging.disable(logging.CRITICAL)
                self.check_instance(scope, stream)
            finally:
                logging.disable(previous)

    def check_instance(self, scope, stream):
        tenant = identifier(settings.BK_TENANT_ID)
        probe = Probe(self.stdout, stream)
        self.stdout.write(f"部署只读检查：租户={tenant or '未配置'}，范围={scope}")
        if stream:
            print(
                json.dumps(dict(event="context", tenant=tenant, time=now().isoformat(), scope=scope, read_only=True)),
                file=stream,
            )
        if (
            not use_multi_tenant_mode()
            or settings.BKBASE_API_VERSION != "v4"
            or settings.IAM_PERMISSION_BACKEND != "v4"
        ):
            probe.emit("instance", "NA", detail="仅支持多租户 IAM V4、BKBase V4 实例")
        elif not tenant or settings.BKBASE_V4_TENANT != tenant:
            probe.emit("instance", "MISMATCH", detail="租户未配置或 BKBase 租户与当前实例不一致")
        else:
            for section in sections(scope):
                try:
                    section(probe)
                except Exception as exc:
                    probe.emit(section.__name__, "FAILED", reason="检查组未完成", error_type=type(exc).__name__)
        counts = probe.results
        failures = sum(n for k, n in counts.items() if k not in NON_ERRORS)
        if stream:
            print(json.dumps(dict(event="summary", counts=counts, errors=failures)), file=stream)
        self.stdout.write(
            f"通过 {counts['OK']}，异常 {failures}，跳过 {counts['SKIPPED']}，"
            f"需浏览器 {counts['BROWSER_REQUIRED']}，不适用 {counts['NA']}，仅本地组包 {counts['LOCAL_ONLY']}"
        )
        if failures:
            raise CommandError(f"部署检查发现 {failures} 项异常")
