"""在一次正式发布执行中运行严格初始化。"""
from django.core.management.base import BaseCommand, CommandError

from services.web.bkbase.exceptions import BKBaseResourceMappingError
from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy_storage import validate_deployment
from services.web.entry.init.v4_wait import BKBaseV4InitTimeout


class Command(BaseCommand):
    help = "Validate deployment declarations, then run strict tenant initialization once."

    def handle(self, **options):
        try:
            deployment = validate_deployment(allow_unset_init_system=True)
            SystemInitHandler().init_deployment(deployment)
        except (BKBaseV4InitTimeout, BKBaseResourceMappingError) as error:
            raise CommandError(str(error)) from None
