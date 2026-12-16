"""Render the AI handoff with the paths of this running installation."""
import json
from pathlib import Path
import sys


def render_guide(root: Path) -> str:
    template = (root / "docs" / "ArkLoop-MCP.md").read_text(encoding="utf-8")
    if getattr(sys, "frozen", False):
        command = Path(sys.executable).with_name("ArkLoopMCP.exe")
        args = []
    else:
        command = Path(sys.executable)
        if command.name.lower() == "pythonw.exe":
            command = command.with_name("python.exe")
        args = ["-B", (root / "scripts" / "arkloop_mcp.py").resolve().as_posix()]
    config = {"command": command.as_posix(), "args": args}
    prefix, rest = template.split("<!-- local-config -->")
    _, suffix = rest.split("<!-- /local-config -->")
    as_json = json.dumps({"mcpServers": {"arkloop": config}}, indent=2, ensure_ascii=False)
    as_toml = "\n".join(f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in config.items())
    note = "当前桌面端已填入本机路径。移动目录后请重新生成。"
    if args:
        note += " 当前为源码模式，所列 Python 环境需安装 requirements-mcp.txt。"
    return f"""{prefix}{note}按客户端选择一种格式。

支持 mcpServers 的客户端使用 JSON

~~~json
{as_json}
~~~

Codex 使用 TOML

~~~toml
[mcp_servers.arkloop]
{as_toml}
~~~{suffix}"""
