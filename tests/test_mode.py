import pytest

import deepseek_worker_mcp.server as server


@pytest.fixture(autouse=True)
def reset_mode(monkeypatch):
    # Start every test from a clean slate: no runtime override, no env.
    monkeypatch.setattr(server, "_runtime_mode_override", None)
    monkeypatch.delenv("DEEPSEEK_MODE", raising=False)
    yield


def test_default_on():
    assert server._effective_mode() == "on"


def test_env_off():
    import os

    os.environ["DEEPSEEK_MODE"] = "off"
    try:
        assert server._effective_mode() == "off"
    finally:
        del os.environ["DEEPSEEK_MODE"]


def test_set_off():
    out = server.deepseek_set_mode("off")
    assert out.startswith("OK")
    assert "effective now: off" in out.lower()
    assert server._effective_mode() == "off"


def test_set_on_overrides_env_off(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_MODE", "off")
    server.deepseek_set_mode("on")
    # runtime override wins over the env launch default
    assert server._effective_mode() == "on"


def test_auto_reverts_to_env(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_MODE", "off")
    server.deepseek_set_mode("on")
    assert server._effective_mode() == "on"
    server.deepseek_set_mode("auto")
    assert server._effective_mode() == "off"  # back to env default


def test_invalid_mode():
    out = server.deepseek_set_mode("garbage")
    assert out.startswith("ERROR")


def test_delegate_short_circuits_when_off(monkeypatch):
    monkeypatch.setattr(server, "_effective_mode", lambda: "off")
    out = server.delegate_to_deepseek("do something")
    assert "off" in out.lower()
    assert "deepseek_set_mode" in out
