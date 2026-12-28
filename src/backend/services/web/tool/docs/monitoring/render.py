# -*- coding: utf-8 -*-
"""从本地模板生成蓝鲸监控导入参数。只写文件，不连接监控平台。"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def strategy(cfg, rule):
    """不同监控字段引用同一条 PromQL，统一从规则清单填充。"""
    data = read(ROOT / "strategy.json")
    name = f"API 工具 · {cfg['name']} · {rule['name']}"
    query = rule["promql"].replace("__PREFIX__", cfg["metric_prefix"])
    level, count = rule["level"], rule["trigger"]
    data.update(bk_biz_id=str(cfg["biz_id"]), name=name, is_enabled=False)
    data["notice"]["user_groups"] = [int(cfg["group_id"])]
    item = data["items"][0]
    item.update(name=name, origin_sql=query)
    item["no_data_config"].update(level=level, is_enabled=rule["no_data"])
    item["query_configs"][0].update(metric_id=query, promql=query)
    item["algorithms"][0].update(level=level, config=[[{"method": rule["method"], "threshold": rule["threshold"]}]])
    detect = data["detects"][0]
    detect.update(level=level, trigger_config={"count": count, "check_window": count})
    detect["recovery_config"]["check_window"] = rule["recover"]
    return data


def render(cfg, output):
    slug = cfg["slug"]
    if not re.fullmatch(r"[a-z0-9-]{1,24}", slug) or not cfg["name"].strip():
        raise ValueError("请填写环境名称和英文短名")
    if (
        not cfg["biz_id"]
        or int(cfg["group_id"]) <= 0
        or not cfg["datasource_uid"]
        or not cfg["metric_prefix"].endswith(":")
    ):
        raise ValueError("请填写监控空间、通知组、数据源 UID 和以冒号结尾的指标前缀")

    dashboard = read(ROOT / "dashboard.json")
    dashboard["title"] = dashboard["title"].replace("__ENV__", cfg["name"])
    dashboard["tags"] = [cfg["name"] if tag == "__ENV__" else tag for tag in dashboard["tags"]]
    dashboard["uid"] = dashboard["uid"].replace("__SLUG__", slug)
    for panel in dashboard["panels"]:
        panel["datasource"]["uid"] = cfg["datasource_uid"]
        for target in panel["targets"]:
            target["datasource"]["uid"] = cfg["datasource_uid"]
            target["source"] = target["source"].replace("__PREFIX__", cfg["metric_prefix"])

    out = output / slug
    out.mkdir(parents=True, exist_ok=True)
    write(out / "dashboard.json", dashboard)
    path = f"grafana/审计中心可观测性/{dashboard['uid']}.json"
    write(
        out / "create_dashboard.json",
        {"bk_biz_id": str(cfg["biz_id"]), "configs": {path: json.dumps(dashboard, ensure_ascii=False)}},
    )
    for index, rule in enumerate(read(ROOT / "rules.json"), 1):
        write(out / f"create_alarm_strategy_{index}.json", strategy(cfg, rule))
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("config", type=Path, help="目标环境 JSON")
    parser.add_argument("output", type=Path, help="输出根目录")
    args = parser.parse_args()
    print(render(read(args.config), args.output))
