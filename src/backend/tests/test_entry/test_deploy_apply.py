"""正式部署只导入一次声明；独立严格阶段仍分别导入。"""
from unittest import mock

from django.test import SimpleTestCase, override_settings

from services.web.entry.init.base import SystemInitHandler
from services.web.entry.init.deploy import StrictSystemInit


@override_settings(BKBASE_API_VERSION="v4")
class StrictDeployApplyTests(SimpleTestCase):
    def runner(self):
        """隔离数据库与平台边界，保留真实两阶段调度。"""
        handler = mock.Mock()
        deployment = mock.Mock(redis=[])
        wait = mock.Mock()
        wait.until_ready.side_effect = lambda stage, check: check()
        runner = StrictSystemInit(handler, deployment, wait=wait)
        for name in ("ensure_plugins", "plugin_retry_candidates"):
            self.enterContext(mock.patch.object(runner, name, return_value=[]))
        for name in ("plugins_pending", "assets_pending", "rule_pending"):
            self.enterContext(mock.patch.object(runner, name, return_value={}))
        return runner

    def test_single_release_execution_applies_declarations_once(self):
        runner = self.runner()
        with mock.patch("services.web.entry.init.base.StrictSystemInit", return_value=runner), mock.patch(
            "services.web.entry.init.base.V4InitWait.from_settings", return_value=runner.wait
        ):
            SystemInitHandler().init_deployment(runner.deployment)
        runner.deployment.apply.assert_called_once_with()

    def test_independent_stages_each_apply_declarations(self):
        runner = self.runner()
        runner.bootstrap()
        runner.deployment.apply.assert_called_once_with()
        runner = self.runner()
        runner.finalize()
        runner.deployment.apply.assert_called_once_with()
