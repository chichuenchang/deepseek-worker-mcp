import json
import pytest
from pathlib import Path

from deepseek_worker_mcp.config import Config, FILES_ONLY_TOOLS


def write_cfg(tmp_path, data):
    p = tmp_path / "config.json"
    p.write_text(json.dumps(data), encoding="utf-8")
    return p


def test_load_basic(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("DEEPSEEK_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    p = write_cfg(tmp_path, {"api_key": "sk-abc"})
    cfg = Config.load(config_path=p)
    assert cfg.api_key == "sk-abc"
    assert cfg.model == "deepseek-v4-pro"
    assert cfg.allowed_tools == FILES_ONLY_TOOLS
    assert cfg.workspace == Path.cwd()


def test_env_key_override(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-env")
    p = write_cfg(tmp_path, {"api_key": "sk-file"})
    assert Config.load(config_path=p).api_key == "sk-env"


def test_missing_key_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"model": "x"})
    with pytest.raises(RuntimeError):
        Config.load(config_path=p)


def test_bad_json_raises(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = tmp_path / "config.json"
    p.write_text("{not json", encoding="utf-8")
    with pytest.raises(RuntimeError):
        Config.load(config_path=p)


def test_allowed_tools_sanitized(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "allowed_tools": ["Read", "Bash", "Write"]})
    cfg = Config.load(config_path=p)
    assert "Bash" not in cfg.allowed_tools
    assert cfg.allowed_tools == ["Read", "Write"]


def test_thinking_defaults_on_max(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"api_key": "sk-x"})
    cfg = Config.load(config_path=p)
    assert cfg.thinking is True
    assert cfg.reasoning_effort == "max"


def test_thinking_parsed(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "thinking": False, "reasoning_effort": "low"})
    cfg = Config.load(config_path=p)
    assert cfg.thinking is False
    assert cfg.reasoning_effort == "low"


def test_bad_reasoning_effort_falls_back(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "reasoning_effort": "bogus"})
    assert Config.load(config_path=p).reasoning_effort == "max"


def test_workspace_missing_falls_back_to_cwd(tmp_path, monkeypatch):
    monkeypatch.delenv("DEEPSEEK_WORKSPACE", raising=False)
    monkeypatch.chdir(tmp_path)
    p = write_cfg(tmp_path, {"api_key": "sk-x", "workspace": str(tmp_path / "nope")})
    assert Config.load(config_path=p).workspace == Path.cwd()
