"""Exercise the shipped stdio server without a desktop, a game or Timer."""
import asyncio
import json
from pathlib import Path
import re
import sys
import tempfile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(folder: Path, version: str):
    guide = (folder / "ArkLoop-MCP.md").read_text(encoding="utf-8")
    if guide != (folder / "_internal/docs/ArkLoop-MCP.md").read_text(encoding="utf-8"):
        raise ValueError("Desktop and standalone guides differ")
    for entry in ("README.md", "AGENTS.md"):
        text = (folder / entry).read_text(encoding="utf-8")
        if "ArkLoopMCP.exe" not in text or "./ArkLoop-MCP.md" not in text:
            raise ValueError(f"Missing AI startup instructions in {entry}")
    params = StdioServerParameters(command=str(folder / "ArkLoopMCP.exe"))
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", errors="replace") as log:
        try:
            await check_tools(params, version, guide, log)
        finally:
            log.seek(0)
            diagnostics = log.read()
            if diagnostics:
                print(diagnostics, file=sys.stderr)
        if "Traceback (most recent call last)" in diagnostics:
            raise RuntimeError("Error in packaged MCP process")


async def check_tools(params, version, guide, log):
    async with stdio_client(params, errlog=log) as streams, ClientSession(*streams) as client:
        info = (await client.initialize()).serverInfo
        if info.name != "ArkLoop" or info.version != version or f"v{version}" not in guide:
            raise ValueError(f"MCP release version mismatch: {info}")
        names = {tool.name for tool in (await client.list_tools()).tools}
        documented = set(re.findall(r"\b(?:battle|game|knowledge|simulation)\.[a-z_]+", guide))
        if names != documented:
            raise ValueError(f"MCP guide/tool mismatch: {names ^ documented}")
        result = await client.call_tool("knowledge.lookup", {
            "kind": "stage", "query": "1-7", "tiles": ["D2"], "map_only": True,
        })
        if result.isError:
            raise ValueError(result.content)
        stage = result.structuredContent["map"]
        if stage["code"] != "1-7" or "D2" not in stage["cells"]:
            raise ValueError("Unexpected packaged map")
        print(f"ArkLoop v{info.version}: {len(names)} MCP tools, {stage['stageId']} D2 OK")


if __name__ == "__main__":
    root = Path(__file__).resolve().parents[1]
    package = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else root / "dist/ArkLoop"
    expected = json.loads((root / "ui/package.json").read_bytes())["version"]
    asyncio.run(asyncio.wait_for(check(package, expected), timeout=35))
