# -*- coding: utf-8 -*-
import json

import pytest

from services.web.tool.docs.monitoring.render import ROOT, read, render


def test_monitoring_template(tmp_path):
    cfg = read(ROOT / "example.json")
    with pytest.raises(ValueError):
        render(cfg, tmp_path)

    cfg.update(biz_id="-101", group_id=123, datasource_uid="sample", metric_prefix="custom:test:")
    out = render(cfg, tmp_path)
    dashboard = read(out / "dashboard.json")
    request = read(out / "create_dashboard.json")
    assert request["bk_biz_id"] == "-101"
    assert [json.loads(value) for value in request["configs"].values()] == [dashboard]
    assert dashboard["uid"] == "audit-api-tool-test"
    assert len(dashboard["panels"]) == 10
    for panel in dashboard["panels"]:
        assert panel["datasource"]["uid"] == "sample"
        assert "custom:test:api_tool_" in panel["targets"][0]["source"]

    files = sorted(out.glob("create_alarm_strategy_*.json"))
    assert len(files) == 6
    for path in files:
        rule = read(path)
        assert rule["bk_biz_id"] == "-101"
        assert rule["is_enabled"] is False
        assert rule["notice"]["user_groups"] == [123]
        item = rule["items"][0]
        query = item["query_configs"][0]
        assert item["origin_sql"] == query["metric_id"] == query["promql"]
        assert "custom:test:api_tool_" in query["promql"]
        assert "__PREFIX__" not in query["promql"]
