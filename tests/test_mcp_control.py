import unittest
from unittest.mock import patch

import numpy as np

from src import game_client, pc_client
from src.desktop.game_control import GameControl
from src.axis.live_battle import LiveBattle
from src.logic.ws_time_source import WSTimeSource


class TestGameControl(unittest.TestCase):
    def setUp(self):
        self.image = np.zeros((720, 1280, 3), np.uint8)
        self.control = GameControl()
        self.control.enable()
        self.geom = (100, 10, 0, 0, 1920, 1080)
        self.enterContext(patch.object(game_client, "TARGET", "pc"))
        self.enterContext(patch.object(game_client, "get_handle", return_value=100))
        self.enterContext(patch.object(self.control, "_capture", side_effect=lambda: (self.geom, self.image)))
        self.direct_gesture = pc_client.window_gesture
        self.gesture = self.enterContext(patch.object(pc_client, "window_gesture"))

    def test_observation_and_deduplication(self):
        obs = self.control.observe([100, 200, 40, 50])
        self.assertEqual(obs["region"], (100, 200, 40, 50))
        args = dict(observation_id=obs["observation_id"], request_id="click", x=120, y=230, settle_ms=0)
        result = self.control.dispatch("click", **args)
        self.assertTrue(result["input_sent"])
        with self.assertRaises(RuntimeError):
            self.control.dispatch("click", **args)
        self.gesture.assert_called_once()

    def test_reject_moved_or_changed_target(self):
        obs = self.control.observe()
        args = dict(observation_id=obs["observation_id"], request_id="1", x=40, y=30)
        self.image = np.full_like(self.image, 255)
        with self.assertRaises(RuntimeError):
            self.control.dispatch("click", **args)
        self.geom = (200, 20, 0, 0, 1920, 1080)
        self.image = np.zeros_like(self.image)
        with self.assertRaises(RuntimeError):
            self.control.dispatch("click", **args)
        self.gesture.assert_not_called()

    def test_cancel_and_out_of_range(self):
        obs = self.control.observe()
        with self.assertRaises(ValueError):
            self.control.dispatch("drag", observation_id=obs["observation_id"], request_id="2",
                                  x=10, y=10, end_x=1280, end_y=360)
        with patch.object(pc_client, "close_helper"):
            self.control.dispatch("stop")
        with self.assertRaises(RuntimeError):
            self.control.dispatch("wait", timeout_ms=0)
        self.gesture.assert_not_called()

    def test_manual_ownership(self):
        self.control.manual_busy = lambda: True
        with self.assertRaises(RuntimeError):
            self.control.dispatch("click")
        self.gesture.assert_not_called()

    def test_layered_composition(self):
        layer = np.array([[[0, 0, 0, 0], [10, 15, 20, 255], [40, 40, 40, 128]]], np.uint8)
        bg = np.full((1, 3, 3), 100, np.uint8)
        self.assertEqual(pc_client.composite_overlay(bg, layer).tolist(),
                         [[[100, 100, 100], [10, 15, 20], [90, 90, 90]]])

    def test_timer_origin_and_current_event(self):
        live = LiveBattle(self.control, "session", "1-7")
        self.assertEqual(live.target("E2"), (4, 1))
        event = dict(uniqueId=1, op=0, timestamp=10, opName="SPAWN", directionName="RIGHT",
                     gridRow=4, gridCol=1, charName="新约能天使")
        live.events = lambda: [event]
        action = dict(tile="E2", kind="deploy", direction="右")
        self.assertIs(live.confirm(action, "新约能天使", []), event)
        with patch.object(self.control, "_check"):
            self.assertIsNone(live.confirm(action, "新约能天使", [event]))

    def test_pc_first_and_fallback(self):
        with (patch.object(game_client, "PREFERENCE", "auto"),
              patch.object(pc_client, "get_handle", return_value=100) as find):
            self.assertEqual(game_client._choose(), "pc")
            find.side_effect = RuntimeError("not running")
            self.assertEqual(game_client._choose(), "mumu")

    def test_direct_shortcut_targets_game_only(self):
        with (patch.object(pc_client, "_size", return_value=(1920,1080)),
              patch.object(pc_client, "overlay_handle", return_value=None),
              patch.object(pc_client, "input_handle", return_value=100),
              patch.object(pc_client, "_helper") as helper,
              patch.object(pc_client, "win32api") as api,
              patch.object(pc_client, "win32gui") as gui,
              patch.object(pc_client, "get_handle", return_value=100)):
            pc_client.battle_key("pause")
            self.assertEqual([c.args[2:4] for c in helper.send.call_args_list], [(256, 32), (257, 32)])
            gui.SetForegroundWindow.assert_not_called()
            gui.SetWindowPos.assert_not_called()
            api.SetCursorPos.assert_not_called()
            api.mouse_event.assert_not_called()

    def test_reject_untrusted_transport_command(self):
        with self.assertRaises(ValueError):
            self.control.dispatch("execute")

    def test_direct_gesture_never_moves_game_or_cursor(self):
        with (patch.object(pc_client, "get_handle", return_value=100),
              patch.object(pc_client, "input_handle", return_value=100),
              patch.object(pc_client, "_size", return_value=(1920, 1080)),
              patch.object(pc_client, "win32process") as process,
              patch.object(pc_client, "_helper") as helper,
              patch.object(pc_client, "win32gui") as gui,
              patch.object(pc_client, "win32api") as api):
            gui.ClientToScreen.return_value = (0, 0)
            process.GetWindowThreadProcessId.return_value = (1, 10)
            self.direct_gesture(self.geom, (10, 20), (60, 40), 100, "post", lambda *args: None)
            self.assertEqual(helper.send.call_args.args[-2:], (90, 60))
            gui.SetWindowPos.assert_not_called()
            gui.ShowWindow.assert_not_called()
            gui.SetForegroundWindow.assert_not_called()
            api.SetCursorPos.assert_not_called()

    def test_no_desktop_input_in_helper(self):
        from pathlib import Path
        helper = Path(__file__).resolve().parents[1] / "scripts" / "pc_message_helper.py"
        source = helper.read_text(encoding="utf-8")
        for forbidden in ("SetWindowPos", "ShowWindow", "SetWindowRgn", "SetCursorPos",
                          "SetForegroundWindow", "mouse_event", "SendInput"):
            self.assertNotIn(forbidden, source)

    def test_fixed_window_messages_reach_only_private_receiver(self):
        """Exercise real Win32 delivery without showing or targeting a game window."""
        import os
        import uuid
        import win32con as con
        import win32gui as gui

        received = []
        def receive(hwnd, msg, wparam, lparam):
            if msg in (con.WM_KEYDOWN, con.WM_KEYUP, con.WM_MOUSEMOVE,
                       con.WM_LBUTTONDOWN, con.WM_LBUTTONUP):
                received.append((msg, wparam, lparam & 0xffffffff))
                return 0
            return gui.DefWindowProc(hwnd, msg, wparam, lparam)

        wc = gui.WNDCLASS()
        wc.lpszClassName = "ArkLoopTest" + uuid.uuid4().hex
        wc.lpfnWndProc = receive
        wc.hInstance = gui.GetModuleHandle(None)
        atom = gui.RegisterClass(wc)
        self.addCleanup(gui.UnregisterClass, atom, wc.hInstance)
        hwnd = gui.CreateWindow(atom, "", con.WS_POPUP, 0, 0, 1280, 720,
                                0, 0, wc.hInstance, None)
        self.addCleanup(gui.DestroyWindow, hwnd)
        rect = gui.GetWindowRect(hwnd)
        geom = (hwnd, os.getpid(), *gui.ClientToScreen(hwnd, (0, 0)), *pc_client._size(hwnd))
        with (patch.object(pc_client, "get_handle", return_value=hwnd),
              patch.object(pc_client, "input_handle", return_value=hwnd),
              patch.object(pc_client, "overlay_handle", return_value=None),
              patch.object(pc_client, "_helper", None)):
            for method in ("post", "send"):
                with self.subTest(method=method):
                    received.clear()
                    self.direct_gesture(geom, (10, 20), (60, 40), 32, method, lambda *args: None)
                    pc_client.battle_key("pause", method)
                    gui.PumpWaitingMessages()
                    self.assertEqual([msg for msg, _, _ in received], [
                        con.WM_MOUSEMOVE, con.WM_LBUTTONDOWN, con.WM_MOUSEMOVE,
                        con.WM_MOUSEMOVE, con.WM_LBUTTONUP, con.WM_KEYDOWN, con.WM_KEYUP])
                    self.assertEqual(received[1][2], (20 << 16) | 10)
                    self.assertEqual(received[4][2], (40 << 16) | 60)
                    self.assertEqual(received[-1][1], con.VK_SPACE)
                    self.assertEqual(received[-1][2], received[-2][2] | 0xc0000000)
                    self.assertFalse(gui.IsWindowVisible(hwnd))
                    self.assertEqual(gui.GetWindowRect(hwnd), rect)

    def test_pause_waits_for_fresh_timer_before_capturing_hud(self):
        from types import SimpleNamespace
        live = LiveBattle(self.control, "session", "1-7")
        before = SimpleNamespace(frame=561, paused=False, received=10.)
        stale = SimpleNamespace(frame=561, paused=True, received=10.)
        missing = SimpleNamespace(frame=561, paused=None, received=10.1)
        after = SimpleNamespace(frame=561, paused=True, received=10.2)
        reads = []
        with patch.object(live, "check", side_effect=[before, stale, missing, after]):
            result = live.confirm_toggle(before, True, lambda: reads.append(True) or True)
        self.assertEqual(result, "verified")
        self.assertEqual(len(reads), 1)
        self.gesture.assert_not_called()

    def test_delayed_hud_never_toggles_a_running_game_twice(self):
        from types import SimpleNamespace
        live = LiveBattle(self.control, "session", "1-7")
        before = SimpleNamespace(frame=2852, paused=True)
        after = SimpleNamespace(frame=2861, paused=False)
        with patch.object(live, "check", return_value=after):
            self.assertEqual(live.confirm_toggle(before, False, lambda: True, allow_clock_only=True),
                             "timer_verified")
            self.assertEqual(live.confirm_toggle(before, False, lambda: False), "verified")
        self.gesture.assert_not_called()
