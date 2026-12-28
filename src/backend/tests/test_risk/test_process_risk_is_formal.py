# -*- coding: utf-8 -*-
"""
Tests for filtering risk processing by Strategy.is_formal.
"""

import datetime
from unittest import mock

from bk_resource.settings import bk_resource_settings
from django.conf import settings

from services.web.risk.constants import RiskStatus
from services.web.risk.models import Risk
from services.web.risk.tasks import process_one_risk, process_risk_ticket
from services.web.strategy_v2.models import Strategy
from tests.base import TestCase


class TestProcessRiskIsFormalFilter(TestCase):
    def test_only_process_formal_strategies(self):
        # Create strategies
        s_formal = Strategy.objects.create(namespace=settings.DEFAULT_NAMESPACE, strategy_name="formal", is_formal=True)
        s_non_formal = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE, strategy_name="non-formal", is_formal=False
        )

        now = datetime.datetime.now()
        # Create risks for both strategies in NEW status
        r1 = Risk.objects.create(
            strategy=s_formal,
            raw_event_id="raw-1",
            event_time=now,
            event_data={},
            event_type=[],
        )
        Risk.objects.create(
            strategy=s_non_formal,
            raw_event_id="raw-2",
            event_time=now,
            event_data={},
            event_type=[],
        )

        # Ensure synchronous processing path and intercept process_one_risk
        with (
            mock.patch("services.web.risk.tasks.settings.ENABLE_MULTI_PROCESS_RISK", False),
            mock.patch("services.web.risk.tasks.process_one_risk") as mocked_process,
        ):
            process_risk_ticket()

            # Only the formal strategy risk should be processed
            mocked_process.assert_called_once()
            called_kwargs = mocked_process.call_args.kwargs
            assert called_kwargs["risk_id"] == r1.risk_id


class TestProcessOneRiskMaxRetry(TestCase):
    def test_trans_operator_uses_local_system_operator_and_clears_cache_after_success(self):
        strategy = Strategy.objects.create(
            namespace=settings.DEFAULT_NAMESPACE,
            strategy_name="max-retry-formal",
            is_formal=True,
        )
        risk = Risk.objects.create(
            strategy=strategy,
            raw_event_id="raw-max-retry",
            event_time=datetime.datetime.now(),
            event_data={},
            event_type=[],
            status=RiskStatus.NEW,
        )
        cache_key = f"process_one_risk:fail:{risk.risk_id}"
        system_operator = "local-system-operator"
        error = ValueError("user manage unavailable")
        mocked_process_class = mock.Mock()

        with (
            mock.patch("services.web.risk.tasks.cache") as mocked_cache,
            mock.patch(
                "services.web.risk.tasks.get_platform_operator",
                side_effect=error,
            ) as mocked_get_operator,
            mock.patch("services.web.risk.tasks.AUTO_FLOW_HANDLERS", (mocked_process_class,)),
            mock.patch("services.web.risk.tasks.TransOperator") as mocked_trans_operator,
            mock.patch("services.web.risk.tasks.ErrorMsgHandler"),
            mock.patch.object(
                bk_resource_settings,
                "PLATFORM_AUTH_ACCESS_USERNAME",
                system_operator,
            ),
        ):
            mocked_process_class.__name__ = "NewRisk"
            mocked_cache.get.return_value = settings.PROCESS_RISK_MAX_RETRY
            mocked_process_class.return_value.run.side_effect = error
            mocked_trans_operator.load_security_person.return_value = ["sec_admin"]

            process_one_risk(risk_id=risk.risk_id)

            mocked_get_operator.assert_called_once_with()
            mocked_process_class.return_value.run.assert_not_called()
            mocked_trans_operator.assert_called_once_with(risk_id=risk.risk_id, operator=system_operator)
            mocked_trans_operator.return_value.run.assert_called_once()
            self.assertEqual(
                mocked_cache.delete.call_args_list,
                [mock.call(f"process_one_risk:lock_retry:{risk.risk_id}"), mock.call(key=cache_key)],
            )
