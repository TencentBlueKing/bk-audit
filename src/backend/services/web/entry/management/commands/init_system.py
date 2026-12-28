# -*- coding: utf-8 -*-
"""
TencentBlueKing is pleased to support the open source community by making
蓝鲸智云 - 审计中心 (BlueKing - Audit Center) available.
Copyright (C) 2023 THL A29 Limited,
a Tencent company. All rights reserved.
Licensed under the MIT License (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at http://opensource.org/licenses/MIT
Unless required by applicable law or agreed to in writing,
software distributed under the License is distributed on
an "AS IS" BASIS, WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND,
either express or implied. See the License for the
specific language governing permissions and limitations under the License.
We undertake not to change the open source license (MIT license) applicable
to the current version of the project delivered to anyone in the future.
"""

from django.core.management.base import BaseCommand, CommandError

from apps.exceptions import InitSystemDisabled
from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy_diagnostics import (
    deploy_command,
    set_deploy_failure,
    set_deploy_step,
)
from services.web.entry.init.deploy_storage import validate_deployment


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument("--strict", action="store_true", help="按部署声明初始化，失败不放行")
        parser.add_argument("--check-only", action="store_true", help="只校验配置，不读数据库或调用平台")
        parser.add_argument("--first-install", action="store_true", help="无已有记录时，预检明确要求首装资源")
        parser.add_argument("--phase", choices=("bootstrap", "finalize"), help="严格初始化阶段")

    def handle(self, **kwargs):
        strict, check_only, first_install, phase = (
            kwargs["strict"],
            kwargs["check_only"],
            kwargs["first_install"],
            kwargs["phase"],
        )
        if check_only:
            mode = "显式首装检查" if first_install else "普通检查"
        else:
            mode = "分阶段严格初始化" if strict else "历史初始化"
        with deploy_command(self.stdout, "init_system", mode, preflight=check_only) as progress:
            if first_install and (not strict or not check_only or phase):
                set_deploy_failure("--first-install 只能与 --strict --check-only 一起使用，不能指定 --phase。")
                raise CommandError("--first-install requires --strict --check-only without --phase")
            if (check_only or phase) and not strict:
                set_deploy_failure("--check-only 或 --phase 需要同时指定 --strict。")
                raise CommandError("--check-only/--phase requires --strict")
            try:
                if strict:
                    progress.start_preflight()
                    deployment = validate_deployment()
                    if check_only and first_install:
                        set_deploy_step("首装资源声明检查")
                        deployment.check_first_install()
                    progress.pass_preflight()
                    if check_only:
                        return
                    if not phase:
                        set_deploy_step("命令参数")
                        set_deploy_failure("严格初始化需要选择 --phase bootstrap 或 --phase finalize。")
                        raise CommandError("--strict requires --phase bootstrap/finalize")
                    stage = "bootstrap" if phase == "bootstrap" else "finalize"
                    set_deploy_step(f"{stage} 阶段")
                    SystemInitHandler().init_strict(phase, deployment)
                    detail = "仅完成 bootstrap，尚未执行 finalize 资源就绪检查。" if stage == "bootstrap" else None
                    progress.finish("通过", detail, step=f"{stage} 阶段")
                    return
                set_deploy_step("历史初始化")
                if not SystemInitHandler().init():
                    # 初始化未完成仍用非零退出码中断 pre_release_hook 的 && 链。
                    set_deploy_failure("系统初始化未完成，禁止发布。")
                    raise CommandError("[InitSystem] Unfinished: 系统初始化未完成，禁止发布")
                progress.finish("通过", "历史初始化命令已结束，未逐项验收平台资源。")
            # 只处理未开启系统初始化的异常情况，其他异常情况直接终止初始化。
            except InitSystemDisabled as err:
                self.stdout.write(str(err))
                progress.finish("跳过", "BKAPP_INIT_SYSTEM 未开启；本次未执行系统初始化。")
