"""回归检查 Worker 部署默认值和 Flower 启动认证配置。"""

import os
import shlex
from pathlib import Path
from runpy import run_path
from unittest.mock import patch

import pytest
import yaml
from flower.options import DEFAULT_CONFIG_FILE

BACKEND = Path(__file__).resolve().parents[2]
USERNAME_KEY = "BKAPP_FLOWER_USERNAME"
PASSWORD_KEY = "BKAPP_FLOWER_PASSWARD"
CREDENTIALS = {USERNAME_KEY: "fixture-flower-operator", PASSWORD_KEY: "fixture:flower-password"}


@pytest.fixture(scope="module")
def deployment_modules():
    return yaml.safe_load((BACKEND / "app_desc.yaml").read_text(encoding="utf-8"))["modules"]


@pytest.fixture(scope="module")
def flower_config_path(deployment_modules):
    command = deployment_modules["flower"]["processes"]["web"]["command"]
    args = shlex.split(command)
    config_paths = [arg.split("=", 1)[1] for arg in args if arg.startswith("--conf=")]
    assert len(config_paths) == 1
    assert not any(arg.split("=", 1)[0] == "--basic-auth" for arg in args)
    return BACKEND / config_paths[0]


def test_worker_deployment_does_not_enable_rdb(deployment_modules):
    env_variables = deployment_modules["api"].get("env_variables") or []
    assert "CELERY_RDBSIG" not in {item["key"] for item in env_variables}


def test_flower_uses_packaged_config(flower_config_path):
    assert flower_config_path.is_file()
    # Flower 忽略缺失的默认配置文件。显式配置文件缺失时应阻止启动。
    assert flower_config_path.name != DEFAULT_CONFIG_FILE


@pytest.mark.parametrize("key", [USERNAME_KEY, PASSWORD_KEY])
@pytest.mark.parametrize("value", [None, "", " \t"], ids=["missing", "empty", "blank"])
def test_flower_rejects_missing_or_blank_credentials(flower_config_path, key, value, capsys):
    env = CREDENTIALS.copy()
    if value is None:
        del env[key]
    else:
        env[key] = value

    with patch.dict(os.environ, env, clear=True), pytest.raises(SystemExit) as error:
        run_path(str(flower_config_path))

    assert "Flower requires non-empty" in str(error.value)
    captured = capsys.readouterr()
    error_output = f"{error.value}\n{captured.out}\n{captured.err}"
    for credential in CREDENTIALS.values():
        assert credential not in error_output


def test_flower_accepts_legacy_password_variable(flower_config_path):
    with patch.dict(os.environ, CREDENTIALS, clear=True):
        config = run_path(str(flower_config_path))

    assert config["basic_auth"] == [f"{CREDENTIALS[USERNAME_KEY]}:{CREDENTIALS[PASSWORD_KEY]}"]
