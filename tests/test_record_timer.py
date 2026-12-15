import gzip
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from tools.record_timer import record, PracticeStart


def packet(name, session, **data):
    return dict(type=name+".updated", schemaVersion=2, sessionId=session,
                data=dict(meta=dict(sessionId=session,collectionState="current"),**data))


def clock(session, frame=0):
    return packet("battle",session,fixedFrame=frame,clockSource="pc",state="playing",connected=True)


class RecordingTests(unittest.TestCase):
    def test_practice_opening_is_bound_to_one_session(self):
        sock = Mock()
        source = [dict(type="game.ready",sessionId="old"),
                  clock("old"),packet("stage","old",stage=dict(code="1-7",isPractice=False)),
                  clock("new"),packet("stage_global","new",runtime=dict(currentCost=0)),
                  packet("stage","new",stage=dict(code="1-7",isPractice=True)),
                  dict(type="subscription.updated"),clock("new",1),
                  packet("battle","new",fixedFrame=2,state="finished"),clock("another")]
        sock.recv.side_effect = map(json.dumps,source)
        with tempfile.TemporaryDirectory() as tmp, patch("tools.record_timer.websocket.create_connection",return_value=sock):
            path = Path(tmp)/"sample.gz"
            record("ws://test",None,path,30,wait_practice="1-7")
            with gzip.open(path, "rt") as f:
                rows = [json.loads(line)["packet"] for line in f]
        self.assertEqual({p["sessionId"] for p in rows},{"new"})
        self.assertEqual([p["data"]["fixedFrame"] for p in rows if p["type"]=="battle.updated"],[0,1,2])
        self.assertIn("stage_global",json.loads(sock.send.call_args.args[0])["topics"])
        sock.close.assert_called_once()

    def test_nonpractice_or_wrong_session_never_arms(self):
        start = PracticeStart("1-7")
        self.assertIsNone(start.feed(clock("a"),1))
        for stage in (dict(code="1-7"),dict(code="1-7",isPractice=False),dict(code="0-1",isPractice=True)):
            self.assertIsNone(start.feed(packet("stage","a",stage=stage),2))
        self.assertIsNone(start.feed(packet("stage","b",stage=dict(code="1-7",isPractice=True)),3))
        self.assertIsNone(start.feed(clock("a",1),4))
