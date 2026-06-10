import os
import pytest
from pathlib import Path

from deepseek_worker_mcp.agent_loop import run_agent
from deepseek_worker_mcp.config import Config

pytestmark = pytest.mark.skipif(
    os.getenv("DEEPSEEK_LIVE") != "1" or not os.getenv("DEEPSEEK_API_KEY"),
    reason="set DEEPSEEK_LIVE=1 and DEEPSEEK_API_KEY to run live test",
)


def test_live_write(tmp_path):
    cfg = Config(
        api_key=os.environ["DEEPSEEK_API_KEY"],
        workspace=tmp_path,
        model="deepseek-v4-flash",
        max_turns=8,
    )
    result = run_agent(
        "Create a file named hello.txt containing exactly: hello world",
        cfg,
    )
    assert result["status"] == "ok"
    assert (tmp_path / "hello.txt").exists()
    assert "hello world" in (tmp_path / "hello.txt").read_text()
