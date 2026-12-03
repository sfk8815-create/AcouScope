# SPDX-License-Identifier: GPL-3.0-only
"""打包版 MCP 入口：`AcouScope --mcp-server` 分派与 Host 配置。"""

from __future__ import annotations

import sys

import acouscope.__main__ as entry
from acouscope.mcp import service


def test_flag_constant():
    assert entry.MCP_SERVER_FLAG == "--mcp-server"


def test_main_dispatches_to_mcp_server_before_gui(monkeypatch):
    called = {}

    def fake_mcp_main():
        called["mcp"] = True

    import acouscope.mcp_server as mcp_server

    monkeypatch.setattr(mcp_server, "main", fake_mcp_main)
    monkeypatch.setattr(sys, "argv", ["AcouScope", "--mcp-server"])

    # 单实例守卫与 GUI 不得被触达
    import acouscope.utils.single_instance as si

    def boom():
        raise AssertionError("MCP 模式不应获取单实例锁")

    monkeypatch.setattr(si, "try_acquire", boom)

    entry.main()
    assert called == {"mcp": True}


def test_host_config_frozen(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", "/Applications/AcouScope.app/Contents/MacOS/AcouScope")
    server = service.build_host_config()["mcpServers"]["acouscope"]
    assert server == {
        "command": "/Applications/AcouScope.app/Contents/MacOS/AcouScope",
        "args": ["--mcp-server"],
    }


def test_host_config_source_unchanged(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    server = service.build_host_config()["mcpServers"]["acouscope"]
    assert server["args"] == ["-m", "acouscope.mcp_server"]
    assert "PYTHONPATH" in server["env"]
