import unittest
from unittest.mock import patch

from tools import inspect_pc_background as probe


class TestPCBackground(unittest.TestCase):
    def setUp(self):
        self.gui = self.enterContext(patch.object(probe, "win32gui"))
        self.popup = self.enterContext(patch.object(probe, "overlay_handle", return_value=None))
        self.gui.GetForegroundWindow.return_value = 8
        self.gui.IsWindowVisible.return_value = True
        self.gui.IsIconic.return_value = False
        self.gui.GetClientRect.return_value = (0, 0, 1920, 1080)
        self.gui.ClientToScreen.side_effect = lambda hwnd, point: (point[0]-1920, point[1]+30)

    def test_visible_and_background_are_independent(self):
        self.gui.WindowFromPoint.side_effect = [42, 8]
        result = probe.inspect_window(42, [(0, 0), (1279, 719)])
        self.assertFalse(result["foreground"])
        self.assertEqual(result["exposed"], [True, False])
        self.assertEqual([c.args[0] for c in self.gui.WindowFromPoint.call_args_list],
                         [(-1920, 30), (-1, 1109)])

    def test_block_minimized_or_covered_by_announcement(self):
        self.gui.IsIconic.return_value = True
        self.assertEqual(probe.inspect_window(42, [(10, 20)])["exposed"], [False])
        self.popup.assert_not_called()
        self.gui.IsIconic.return_value = False
        self.popup.return_value = 80
        self.assertEqual(probe.inspect_window(42, [(10, 20)])["exposed"], [False])
        self.gui.WindowFromPoint.assert_not_called()

    def test_no_sampling_outside_the_game(self):
        with self.assertRaises(ValueError):
            probe.exposed(42, (1280, 0))
        self.gui.WindowFromPoint.assert_not_called()

class TestFixedTouch(unittest.TestCase):
    def test_occlusion_before_contact(self):
        from scripts import pc_touch as t
        with patch.object(t, "u") as u, patch.object(t, "_origin", return_value=(0, 0, 800, 450)):
            u.GetForegroundWindow.return_value = 22
            u.IsIconic.return_value = False
            u.WindowFromPoint.return_value = 22
            touch = t.FixedTouch(t.w.HWND(42))
            with self.assertRaises(OSError):
                touch.start(300, 310)
            u.InjectSyntheticPointerInput.assert_not_called()
            u.SetWindowLongW.assert_not_called()

    def test_protect_focus_before_anchor_creation_and_restore_on_timeout(self):
        from scripts import pc_touch as t
        touch = t.FixedTouch(t.w.HWND(42))
        with (patch.object(t, "u") as u, patch.object(t, "_origin", return_value=(5, 7, 800, 450)),
              patch.object(touch.anchor, "open") as opening, patch.object(touch.anchor, "close")):
            u.GetForegroundWindow.return_value = 66
            u.IsIconic.return_value = False
            u.WindowFromPoint.return_value = 42
            u.GetWindowLongW.side_effect = (0x100, 0x100 | t.NO_ACTIVATE, 0x100 | t.NO_ACTIVATE)

            def timeout(_):
                u.SetWindowLongW.assert_called_once_with(touch.hwnd, -20, 0x100 | t.NO_ACTIVATE)
                raise TimeoutError

            opening.side_effect = timeout
            try:
                with self.assertRaises(TimeoutError):
                    touch.start(100, 200)
            finally:
                touch.close()
            u.SetWindowLongW.assert_called_with(touch.hwnd, -20, 0x100)
            u.InjectSyntheticPointerInput.assert_not_called()

    def test_release_only_our_style_even_if_contact_failed(self):
        from scripts import pc_touch as t
        touch = t.FixedTouch(t.w.HWND(42))
        touch.added = True
        touch.device = 1
        touch.last = (40, 50)
        with (patch.object(t, "u") as u, patch.object(touch, "_emit", side_effect=OSError),
              patch.object(touch.anchor, "close")):
            u.GetWindowLongW.return_value = 0x110 | t.NO_ACTIVATE
            with self.assertRaises(OSError):
                touch.close()
            u.SetWindowLongW.assert_called_once_with(touch.hwnd, -20, 0x110)
            u.DestroySyntheticPointerDevice.assert_called_once_with(1)

    def test_reject_shifted_or_blank_client_pixels(self):
        import numpy as np
        from src import pc_client
        image = np.full((90, 160, 3), 64, np.uint8)
        pc_client._check_client_pixels(image)
        image[:, -40:] = 0
        with self.assertRaises(RuntimeError):
            pc_client._check_client_pixels(image)

    def test_never_use_wgc_cache_in_unobstructed_touch_mode(self):
        import numpy as np
        from src import pc_client as pc
        image = np.full((720, 1280, 3), 44, np.uint8)
        with (patch.object(pc, "_helper") as helper, patch.object(pc, "get_handle", return_value=42),
              patch.object(pc, "overlay_handle", return_value=None),
              patch.object(pc, "_size", return_value=(1280, 720)),
              patch.object(pc, "_exposed_frame", return_value=image) as read,
              patch.object(pc, "Win32Controller") as wgc):
            helper.touch = True
            self.assertTrue(np.array_equal(pc.capture_game_window(color=True), image))
            read.assert_called_once_with(42, (1280, 720))
            wgc.assert_not_called()


class TestBoundCapture(unittest.TestCase):
    def test_reject_foreign_handle_and_pid_before_io(self):
        from src.desktop.pc_helper import MessageHelper
        channel = object.__new__(MessageHelper)
        channel.touch, channel.hwnd, channel.pid = True, 25, 44
        with patch("src.desktop.pc_helper.win32process.GetWindowThreadProcessId", return_value=(2, 33)):
            for hwnd in (51, 25):
                with self.assertRaises(RuntimeError):
                    channel.print_client(hwnd, (320, 180))

    def test_read_partial_bytes_from_client_pipe(self):
        import struct
        import threading
        from src.desktop.pc_helper import MessageHelper
        channel = object.__new__(MessageHelper)
        channel.touch, channel.hwnd, channel.pid = True, 25, 44
        channel._io = threading.Lock()
        channel.pipe = object()
        with (patch("src.desktop.pc_helper.win32process.GetWindowThreadProcessId", return_value=(2, 44)),
              patch("src.desktop.pc_helper.win32file") as api):
            api.ReadFile.side_effect = [(0, bytes(4)), (0, b"123"), (0, b"45678")]
            self.assertEqual(channel.print_client(25, (2, 1)), b"12345678")
            api.WriteFile.assert_called_once_with(channel.pipe, struct.pack("<6i", 25, 3, 0, 0, 2, 1))

    def test_never_capture_when_covered(self):
        from src import pc_client as pc
        with (patch.object(pc, "_helper") as helper,
              patch.object(pc, "_check_exposed", side_effect=RuntimeError("covered")),
              patch.object(pc, "_window_pixels") as read):
            with self.assertRaises(RuntimeError):
                pc._exposed_frame(42, (60, 40))
            helper.print_client.assert_not_called()
            read.assert_not_called()

    def test_prefer_game_print_over_screen_pixels(self):
        import numpy as np
        from src import pc_client as pc
        with (patch.object(pc, "_helper") as helper,
              patch.object(pc, "_check_exposed", return_value=(5, 7, 0, 0, 60, 40)),
              patch.object(pc, "_window_pixels") as read):
            helper.print_client.return_value = np.full((40, 60, 4), 87, np.uint8).tobytes()
            frame = pc._exposed_frame(42, (60, 40))
            self.assertEqual(frame.shape, (40, 60, 3))
            self.assertTrue((frame == 87).all())
            helper.print_client.assert_called_once_with(42, (60, 40))
            read.assert_not_called()

    def test_locked_session_rejected_before_print(self):
        from src import pc_client as pc
        with (patch.object(pc, "_helper") as helper,
              patch.object(pc, "_size", return_value=(800, 450)),
              patch.object(pc, "win32api") as api, patch.object(pc, "win32gui") as gui):
            gui.ClientToScreen.return_value = (20, 30)
            api.GetMonitorInfo.return_value = {"Work": (0, 0, 1920, 1080)}
            gui.WindowFromPoint.return_value = 77
            gui.GetClassName.return_value = "LockScreenInputOcclusionFrame"
            with self.assertRaisesRegex(RuntimeError, "锁屏"):
                pc._exposed_frame(42, (800, 450))
            helper.print_client.assert_not_called()
