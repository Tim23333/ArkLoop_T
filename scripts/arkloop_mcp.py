"""ArkLoop stdio adapter. Only the desktop process owns the game and enables control."""
import json
from pathlib import Path
import sys
from typing import Annotated, Any, Literal

import anyio
from mcp.server.fastmcp import FastMCP
from mcp.server.stdio import stdio_server
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import BaseModel, ConfigDict, Field

if getattr(sys, "frozen", False):
    ROOT = Path(sys._MEIPASS)
else:
    ROOT = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(ROOT))

from src.desktop.control_pipe import request
from src.runtime.decision import Decisions, context, review_ticket
from src.logic.forecast_bridge import invoke_model
from src.logic.prebattle import document_page, lookup

decisions = Decisions(request)

server = FastMCP("ArkLoop", instructions=(
    "Use simulation.context before planning. Only simulation.commit can enqueue a chosen branch. "
    "Review results before replanning. Fixture rehearsal is offline. "
    "Use battle.state to bind live commands. Use game.observe before coordinate input. "
    "Coordinates are absolute pixels on the "
    "1280x720 game canvas, even when looking at a region. Inspect the returned image "
    "to verify the effect. Never repeat uncertain inputs blindly. game.stop revokes control."
))
server._mcp_server.version = json.loads((ROOT / "ui" / "package.json").read_bytes())["version"]
READ = ToolAnnotations(readOnlyHint=True)
WRITE = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True)
X = Annotated[int, Field(strict=True, ge=0, lt=1280)]
Y = Annotated[int, Field(strict=True, ge=0, lt=720)]
Duration = Annotated[int, Field(strict=True, ge=30, le=3000)]
Settle = Annotated[int, Field(strict=True, ge=0, le=5000)]
Region = tuple[int, int, int, int]


async def invoke(command, args):
    data = await anyio.to_thread.run_sync(request, command, args)
    image = data.pop("image", None)
    content = [TextContent(type="text", text=json.dumps(data, ensure_ascii=False))]
    if image:
        content.append(ImageContent(type="image", mimeType="image/jpeg", data=image))
    return CallToolResult(content=content, structuredContent=data)


@server.tool(name="knowledge.lookup", annotations=READ)
async def knowledge_lookup(kind: Literal["stage", "operator", "enemy", "tile", "device", "guide", "search"], query: str,
                           tiles: list[str] | None = None, map_only: bool = False,
                           page: Annotated[int, Field(strict=True, ge=1)] = 1) -> dict[str, Any]:
    """Read static Timer KB entries, or a local map with map_only. A1 is bottom left.
    Read pages 1..pages when a long document is split. No game connection.
    The local CLI path comes only from ARKLOOP_KB_CLI."""
    result = await anyio.to_thread.run_sync(lambda: lookup(kind, query, tiles or (), map_only=map_only))
    return document_page(result, page)


@server.tool(name="game.status", annotations=READ)
async def status() -> CallToolResult:
    """Check the desktop control switch, target client, canvas and input mode."""
    return await invoke("status", {})


@server.tool(name="game.observe", annotations=READ)
async def observe(region: Region | None = None) -> CallToolResult:
    """Capture the complete game or [x,y,width,height] and issue a fresh observation_id."""
    return await invoke("observe", locals())


@server.tool(name="game.click", annotations=WRITE)
async def click(observation_id: str, request_id: str, x: X, y: Y,
                duration_ms: Duration = 80, settle_ms: Settle = 600, method: Literal["send", "post"] | None = None) -> CallToolResult:
    """Click once with a unique request_id. Returns a new full screenshot after settling."""
    return await invoke("click", locals())


@server.tool(name="game.drag", annotations=WRITE)
async def drag(observation_id: str, request_id: str, x: X, y: Y, end_x: X, end_y: Y,
               duration_ms: Duration = 450, settle_ms: Settle = 600, method: Literal["send", "post"] | None = None) -> CallToolResult:
    """Drag in the game from x,y to end_x,end_y. Inspect the new full screenshot."""
    return await invoke("drag", locals())


@server.tool(name="game.wait", annotations=READ)
async def wait(timeout_ms: Annotated[int, Field(ge=0, le=15000)] = 1000,
               observation_id: str | None = None, region: Region | None = None) -> CallToolResult:
    """Wait for a visual change from observation_id in an optional region, or delay then capture."""
    return await invoke("wait", locals())


@server.tool(name="game.stop", annotations=WRITE)
async def stop() -> CallToolResult:
    """Interrupt MCP input, release any held drag and revoke control until manually re-enabled."""
    return await invoke("stop", {})


@server.tool(name="game.shortcut", annotations=WRITE)
async def shortcut(session_id: str, request_id: str, key: Literal["pause", "speed", "skill", "retreat"],
                   method: Literal["post", "send"] = "post") -> CallToolResult:
    """Send the PC battle key to the verified game window only. Check the returned clock and image."""
    return await invoke("shortcut", locals())


@server.tool(name="battle.observe", annotations=READ)
async def battle_observe() -> CallToolResult:
    """Return the current game image and valid Timer battle, stage and unit samples."""
    return await invoke("battle.observe", {})


@server.tool(name="battle.pause", annotations=WRITE)
async def battle_pause(session_id: str, request_id: str) -> CallToolResult:
    """Pause this battle immediately. Verify the play icon, never toggle if already paused."""
    return await invoke("battle.pause", locals())


@server.tool(name="battle.resume", annotations=WRITE)
async def battle_resume(session_id: str, request_id: str) -> CallToolResult:
    """Resume this battle once. Verify the running HUD and return the new frame."""
    return await invoke("battle.resume", locals())


@server.tool(name="battle.deploy", annotations=WRITE)
async def deploy(session_id: str, request_id: str, map_code: str, operator: str, tile: str,
                 direction: Literal["左", "右", "上", "下"]) -> CallToolResult:
    """Pause, find an operator by name, drag to a tile and choose facing. Stays paused.
    input_sent is not proof of deployment. Observe again after resuming."""
    return await invoke("battle.deploy", locals())


@server.tool(name="battle.skill", annotations=WRITE)
async def skill(session_id: str, request_id: str, map_code: str, tile: str) -> CallToolResult:
    """Briefly run to select a ready unit, pause and use its skill. Check the returned event."""
    return await invoke("battle.skill", locals())


@server.tool(name="battle.retreat", annotations=WRITE)
async def retreat(session_id: str, request_id: str, map_code: str, tile: str) -> CallToolResult:
    """Briefly run to select the unit, pause and retreat it. Check the returned event."""
    return await invoke("battle.retreat", locals())


Frame = Annotated[int, Field(strict=True, ge=0)]
Id = Annotated[str, Field(min_length=1, max_length=128)]
Tile = Annotated[str, Field(pattern=r"^[A-Z][1-9][0-9]?$")]


class BattleAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["pause", "resume", "deploy", "skill", "retreat"]
    map_code: Id | None = None
    operator: Id | None = None
    tile: Tile | None = None
    direction: Literal["左", "右", "上", "下"] | None = None
    slow_tile: Tile | None = None
    slow_operator: Id | None = None


@server.tool(name="battle.state", annotations=READ)
async def battle_state() -> CallToolResult:
    """Read live Timer state, generation, stage, units and queue without waiting for input or an image.
    Bind all queued commands to the returned session_id and generation. Missing paused means unknown."""
    return await invoke("battle.state", {})


@server.tool(name="battle.submit", annotations=WRITE)
async def submit(session_id: Id, generation: Id, request_id: Id, action: BattleAction,
                 target_frame: Frame | None = None, early_frames: Frame = 0, late_frames: Frame = 0,
                 after: Literal["hold", "resume"] = "hold", practice_only: bool = True) -> CallToolResult:
    """Queue a command asynchronously. No target means now. A future target does not unpause.
    Use map_code and tile for deploy/skill/retreat, plus operator and direction for deploy.
    For pause/deploy optionally set slow_tile with map_code OR slow_operator for a card.
    Aim to select at target-10 and pause/step from target-5. Exact timing is not guaranteed.
    Check command_id with battle.commands or battle.events. Use a unique request_id per change."""
    args = locals()
    args["action"] = action.model_dump(exclude_none=True)
    return await invoke("battle.submit", args)


@server.tool(name="battle.run_until", annotations=WRITE)
async def run_until(session_id: Id, generation: Id, request_id: Id, target_frame: Frame,
                    map_code: Id | None = None, slow_tile: Tile | None = None,
                    slow_operator: Id | None = None, early_frames: Frame = 0,
                    late_frames: Frame = 0, practice_only: bool = True) -> CallToolResult:
    """Register a pause before resuming this battle. Returns a ticket immediately.
    The scheduler may resume once from pause, then attempts to hold at the target.
    An early hold or missed window is possible. Query the ticket before any dependent action."""
    return await invoke("battle.run_until", locals())


@server.tool(name="battle.update", annotations=WRITE)
async def update_command(session_id: Id, generation: Id, request_id: Id, command_id: Id,
                         expected_revision: Frame, target_frame: Frame) -> CallToolResult:
    """Retime one queued command using its current command revision and a fresh request_id."""
    return await invoke("battle.update", locals())


@server.tool(name="battle.cancel", annotations=WRITE)
async def cancel_command(session_id: Id, generation: Id, request_id: Id, command_id: Id,
                         expected_revision: Frame) -> CallToolResult:
    """Cancel queued work or request interruption. Cannot undo inputs already delivered to the game."""
    return await invoke("battle.cancel", locals())


@server.tool(name="battle.commands", annotations=READ)
async def commands(command_id: Id | None = None) -> CallToolResult:
    """List outstanding and recent commands or read a ticket with its revision, result and evidence."""
    return await invoke("battle.commands", locals())


@server.tool(name="battle.events", annotations=READ)
async def events(cursor: Frame = 0, limit: Annotated[int, Field(strict=True, ge=1, le=100)] = 50,
                 timeout_ms: Annotated[int, Field(strict=True, ge=0, le=5000)] = 0) -> CallToolResult:
    """Read scheduler events after cursor. Use the returned cursor next. On truncation reread commands."""
    return await invoke("battle.events", locals())


class CandidateAction(BattleAction):
    kind: Literal["wait", "deploy", "skill", "retreat"]


class Candidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: Id
    action: CandidateAction
    target_frame: Frame


Candidates = Annotated[list[Candidate], Field(min_length=1, max_length=16)]
Horizon = Annotated[int, Field(strict=True, ge=1, le=3000)]


@server.tool(name="battle.metrics", annotations=READ)
async def metrics(session_id: Id, generation: Id, after_frame: Frame = 0) -> CallToolResult:
    """Timer stage_global observations after a source frame, scoped to one generation.
    Only current numeric evidence is included. Gaps and contradictory values stay absent."""
    return await invoke("battle.metrics", locals())


@server.tool(name="simulation.context", annotations=READ)
async def simulation_context() -> dict[str, Any]:
    """Read Timer v2 binding, per-topic alignment and missing prerequisites. No screenshots."""
    return context(await anyio.to_thread.run_sync(request, "battle.state", {}))


@server.tool(name="battle.review", annotations=READ)
async def battle_review(command_id: Id) -> dict[str, Any]:
    """Check a ticket against newer Timer events. Never retries an input."""
    job = (await anyio.to_thread.run_sync(request, "battle.commands", {"command_id": command_id}))["commands"][0]
    state = await anyio.to_thread.run_sync(request, "battle.state", {})
    if any(job[k] != state.get(k) for k in ("session_id", "generation")):
        raise RuntimeError("战局或代次已变化")
    return review_ticket(job, state.get("battle_events", []))


@server.tool(name="simulation.plan", annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def simulation_plan(candidates: Candidates, horizon_ticks: Horizon = 120) -> dict[str, Any]:
    """Predict mutually exclusive branches at a paused practice using a trusted local replay prefix.
    Use named operators and map_code. This replaces the previous plan in this MCP connection.
    No game input. A fixture cannot become a live plan."""
    return await anyio.to_thread.run_sync(decisions.plan, [r.model_dump(exclude_none=True) for r in candidates],
                                          horizon_ticks)


@server.tool(name="simulation.commit", annotations=WRITE)
async def simulation_commit(forecast_id: Id, candidate_id: Id, request_id: Id) -> dict[str, Any]:
    """Enqueue one explicitly chosen, still-current branch. Never resumes a paused game.
    For a future command, submit resume separately. No automatic retry after uncertain effects."""
    return await anyio.to_thread.run_sync(decisions.commit, forecast_id, candidate_id, request_id)


@server.tool(name="simulation.review", annotations=READ)
async def simulation_review(forecast_id: Id) -> dict[str, Any]:
    """Compare the ticket and normalized Timer observations. no_overlap is not a match."""
    return await anyio.to_thread.run_sync(decisions.review, forecast_id)


@server.tool(name="simulation.replan", annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
async def simulation_replan(forecast_id: Id, candidates: Candidates, horizon_ticks: Horizon = 120) -> dict[str, Any]:
    """Review previous execution then fork new choices from a refreshed exact prefix. Never auto-commit."""
    return await anyio.to_thread.run_sync(decisions.plan, [r.model_dump(exclude_none=True) for r in candidates],
                                          horizon_ticks, forecast_id)


@server.tool(name="simulation.rehearse", annotations=READ)
async def simulation_rehearse(candidate_id: Literal["deploy", "wait", "retreat"]="deploy",
                              drop_first: bool=True) -> dict[str, Any]:
    """Run the isolated Rust beacon fixture with optional missed action and replanning. Never touches the game."""
    return await anyio.to_thread.run_sync(lambda: invoke_model("rehearse", candidate_id=candidate_id, drop_first=drop_first))


@server.tool(name="simulation.compare", annotations=READ)
async def simulate(stage_id: str, seed: int, history: list[int], alternatives: list[int],
                   ticks: int = 60) -> dict[str, Any]:
    """Model only, never a live game. Replay one action ID per tick, then try each alternative
    once from a shared checkpoint and advance up to ticks. Action 0 waits. The configured
    beacon-crossing example accepts seed=43, history=[4], alternatives=[0,1,7], ticks=119.
    Never interpret those results as a forecast for an unrelated stage such as 1-7.
    """
    from src.logic.forecast import compare
    return await anyio.to_thread.run_sync(compare, stage_id, seed, history, alternatives, ticks)


async def run_stdio():
    # PyInstaller flushes the original stdout on exit. Let the SDK borrow
    # the streams instead of wrapping (and closing) their binary buffers.
    sys.stdin.reconfigure(encoding="utf-8", errors="replace")
    sys.stdout.reconfigure(encoding="utf-8")
    async with stdio_server(anyio.wrap_file(sys.stdin), anyio.wrap_file(sys.stdout)) as streams:
        protocol = server._mcp_server
        await protocol.run(*streams, protocol.create_initialization_options())


if __name__ == "__main__":
    anyio.run(run_stdio)
