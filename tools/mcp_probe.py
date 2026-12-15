"""Issue one real MCP stdio call. The latest observation stays in ArkLoop desktop."""
import argparse
import asyncio
import base64
import json
from pathlib import Path
import sys
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("tool")
    parser.add_argument("args", nargs="?", default="{}")
    parser.add_argument("--image", type=Path)
    options = parser.parse_args()
    args = json.loads(options.args)
    if options.tool in ("game.click", "game.drag", "game.shortcut", "battle.pause", "battle.resume",
                         "battle.deploy", "battle.skill", "battle.retreat", "battle.submit",
                         "battle.run_until", "battle.update", "battle.cancel", "simulation.commit"):
        args.setdefault("request_id", uuid.uuid4().hex)
    import os
    keys = ("ARKLOOP_SIM_PACK", "ARKLOOP_SIM_ROOT", "ARKLOOP_SIM_PREFIX", "ARKLOOP_KB_CLI")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    server = StdioServerParameters(command=sys.executable, args=[str(ROOT/"scripts/arkloop_mcp.py")], env=env)
    async with stdio_client(server) as streams, ClientSession(*streams) as session:
        await session.initialize()
        if options.tool == "list":
            print([tool.name for tool in (await session.list_tools()).tools])
            return
        result = await session.call_tool(options.tool, args)
        for item in result.content:
            if item.type == "text":
                print(item.text)
            elif item.type == "image" and options.image:
                options.image.write_bytes(base64.b64decode(item.data))
        return int(result.isError)


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
