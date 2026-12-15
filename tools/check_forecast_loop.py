"""Isolated MCP -> fixture Timer -> scheduler -> Rust round trip. Never opens game control."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import threading
from unittest.mock import Mock, patch
import uuid

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from src.desktop import control_pipe
from src.logic import ws_time_source
from src.runtime.scheduler import BattleRuntime
from src.runtime.session import ControlSession


class Fixture:
    """A synthetic v2 producer. No input backend exists in this test."""
    def __init__(self):
        self.ws = ws_time_source.WSTimeSource()
        self.ws._ws = Mock()
        self.ws._on_open(self.ws._ws)
        self.seq = 0
        self.frame = 100
        self.sent = []
        self.writer = Mock(mode="touch", ownership=threading.RLock(), lock=threading.Lock())
        self.writer.manual_busy.return_value = False
        self.writer.status.return_value = dict(input="touch", enabled=True, helper=True, busy=False)
        self.session = ControlSession(self.writer)
        self.session._runtime = BattleRuntime(self.session.clock, self.execute)

    def execute(self, job, check, phase):
        self.sent.append(job)
        raise AssertionError("this test must never run a physical action")

    def send(self, topic, **data):
        self.seq += 1
        data["meta"] = dict(sessionId="test-only", collectionState="current", sourceFrame=self.frame)
        self.ws._on_message(self.ws._ws, json.dumps(dict(sequence=self.seq, type=topic+".updated",
                            sessionId="test-only",schemaVersion=2,data=data)))

    def publish(self, frame):
        self.frame = frame
        self.send("stage", stage=dict(code="beacon-crossing",stageId="beacon-crossing",
                  levelId="fixture-only",isPractice=True), squad=[])
        self.send("characters",items=[])
        self.send("enemies",items=[])
        self.send("deploy",events=[])
        self.clock()
        self.send("stage_global", runtime={"currentCost":6}, fieldStates={
            "stage_global.currentCost":dict(collectionState="current",sourceFrame=frame)})

    def clock(self):
        self.send("battle",state="playing",clockSource="pc",connected=True,isPaused=True,
                  timeScale=0,frameConsistent=True,fixedFrame=self.frame,gameTime=self.frame/30)


async def run(prefix, root):
    fixture = Fixture()
    pipe = control_pipe.PIPE + ".test-" + uuid.uuid4().hex
    with (patch.object(ws_time_source,"_singleton",fixture.ws),
          patch("src.game_client.TARGET","pc"), patch("src.game_client.get_handle",return_value=12),
          patch("src.runtime.session.win32process.GetWindowThreadProcessId",return_value=(0,99)),
          patch("src.runtime.session.win32gui.GetForegroundWindow",return_value=13),
          patch.object(control_pipe,"PIPE",pipe)):
        fixture.publish(100)
        control_pipe.listen(fixture.session.dispatch)
        env = dict(ARKLOOP_SIM_ROOT=str(root),ARKLOOP_SIM_PACK=str(root/"packs/beacon-crossing.json"),
                   ARKLOOP_SIM_PREFIX=str(prefix))
        bootstrap = (f"from src.desktop import control_pipe; control_pipe.PIPE={pipe!r}; "
                     "from scripts.arkloop_mcp import server;server.run(transport='stdio')")
        params = StdioServerParameters(command=sys.executable,args=["-B","-c",bootstrap],cwd=ROOT,env=env)

        async def heartbeat():
            while True:
                fixture.clock()
                await asyncio.sleep(.08)

        beat = asyncio.create_task(heartbeat())
        try:
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()

                async def call(name, **args):
                    reply = await client.call_tool("simulation."+name,args)
                    if reply.isError:
                        raise RuntimeError(reply.content[0].text)
                    return reply.structuredContent

                async def refresh(history):
                    ctx = await call("context")
                    assert not ctx["missing"], ctx
                    base = json.loads((root/"validation/forecast-beacon-v1.json").read_bytes())
                    data = {k:base[k] for k in ("seed","model","clock","frame_source")}
                    data.update(schema="arkloop/prefix/v1",complete=True,history=history,
                                operator_ids={"sentry":"service-sentry"},metrics=["credits"],
                                start_frame=ctx["frame"],source=ctx["source"],level_id=ctx["level_id"],
                                observation_sha256=ctx["observation_sha256"])
                    prefix.write_text(json.dumps(data),encoding="utf8")

                await refresh([4])
                choices = [
                    dict(id="hold",action={"kind":"wait"},target_frame=103),
                    dict(id="withdraw",target_frame=103,action=dict(kind="retreat",tile="C3",
                         operator="sentry",map_code="beacon-crossing"))]
                proposal = await call("plan",candidates=choices,horizon_ticks=32)
                key = proposal["forecast_id"]
                args = dict(forecast_id=key,candidate_id="withdraw",request_id="only-once")
                ticket = await call("commit",**args)
                assert (await call("commit",**args))["command_id"] == ticket["command_id"]
                # Intentionally skip the target. The isolated runtime must expire it.
                fixture.publish(106)
                for _ in range(50):
                    if not fixture.session.busy():
                        break
                    await asyncio.sleep(.01)
                observed = await call("review",forecast_id=key)
                assert observed["execution"]["command_status"] == "missed", observed
                assert observed["comparison"]["status"] == "diverged", observed
                await refresh([4,0,0,0,0])
                for row in choices:
                    row["target_frame"] = 109
                revised = await call("replan",forecast_id=key,candidates=choices,horizon_ticks=32)
                assert revised["parent"] == key and revised["forecast_id"] != key
                assert not fixture.sent and not fixture.session.busy()
                return dict(origin="synthetic_timer_v2",client_verified=False, original=proposal,
                            ticket=ticket, review=observed, revised=revised, physical_inputs=0)
        finally:
            beat.cancel()
            fixture.session.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=os.getenv("ARKLOOP_SIM_ROOT"))
    args = parser.parse_args()
    if not args.root:
        parser.error("provide --root or ARKLOOP_SIM_ROOT")
    with TemporaryDirectory() as tmp:
        result = asyncio.run(run(Path(tmp)/"prefix.json",args.root.resolve(strict=True)))
    print(json.dumps(result,ensure_ascii=True,indent=2))
