"""在一次正式发布执行中运行严格初始化。"""
from django.core.management.base import BaseCommand

from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy_diagnostics import deploy_command, set_deploy_step
from services.web.entry.init.deploy_storage import validate_deployment


class Command(BaseCommand):
    help = "Validate deployment declarations, then run strict tenant initialization once."

    def handle(self, **options):
        with deploy_command(self.stdout, "deploy_init", "正式严格部署") as progress:
            progress.start_preflight()
            deployment = validate_deployment(allow_unset_init_system=True)
            progress.pass_preflight()
            set_deploy_step("严格初始化（bootstrap / finalize）")
            SystemInitHandler().init_deployment(deployment)
            progress.finish("通过", "本次正式初始化已完成。", step="严格初始化（bootstrap / finalize）")
