import unittest
from unittest.mock import Mock, patch

import numpy as np

from src import pc_client
from src.cache import _avatar_index, get_avatars, load_mapping, OPERATOR_MAPPING
from src.logic import perform_action
from tools.sync_new_resource import operator_mapping


class AvatarTests(unittest.TestCase):
    def test_character_wins_name_collision_in_either_order(self):
        entries = {"trap_x": {"name": "佩佩"}, "char_x": {"name": "佩佩"}}
        for chars in (entries, dict(reversed(entries.items()))):
            self.assertEqual(operator_mapping(chars)["佩佩"], "char_x")

    def test_playable_ids_have_matching_templates(self):
        index = _avatar_index()
        for key, row in load_mapping("battle_data.json")["chars"].items():
            if key.startswith("char_"):
                self.assertTrue(any(key in path for path in index[row["name"]]), key)
        self.assertEqual(OPERATOR_MAPPING["塔露拉"], "char_4247_oxi")
        self.assertGreaterEqual(len(get_avatars("塔露拉")), 2)
        self.assertTrue(OPERATOR_MAPPING["阿米娅"].startswith("char_"))


class PcClientTests(unittest.TestCase):
    def test_capture_normalizes_bgr_and_region(self):
        controller = Mock()
        controller.cached_image = np.zeros((1001, 1918, 3), dtype=np.uint8)
        with (patch.object(pc_client, "get_handle", return_value=123),
              patch.object(pc_client, "_size", return_value=(1918, 1001)),
              patch.object(pc_client, "overlay_handle", return_value=None),
              patch.object(pc_client, "_capture", controller),
              patch.object(pc_client, "_capture_hwnd", 123)):
            self.assertEqual(pc_client.capture_game_window(color=True).shape, (720, 1280, 3))
            self.assertEqual(pc_client.capture_game_window((0, .8, 1, 1)).shape, (144, 1280))

    def test_timeline_uses_client_messages_only(self):
        with (patch.object(pc_client, "get_handle", return_value=123),
              patch.object(pc_client, "_size", return_value=(1600, 900)),
              patch.object(pc_client, "overlay_handle", return_value=None),
              patch.object(pc_client, "_helper", None),
              patch.object(pc_client, "win32api") as api):
            with self.assertRaises(RuntimeError):
                pc_client.mousedown((.5, .25))
            with patch.object(pc_client, "_helper") as helper:
                pc_client.mousedown((.5, .25))
                pc_client.mouseup((.5, .25))
                self.assertEqual(helper.send.call_args.args[-2:], (800, 225))
                self.assertEqual(helper.send.call_count, 3)
            api.SetCursorPos.assert_not_called()
            api.mouse_event.assert_not_called()
            self.assertFalse(pc_client._held)

    def test_drag_releases_on_interrupted_move(self):
        with (patch.object(perform_action, "_begin_drag"),
              patch.object(perform_action, "_move_drag", side_effect=RuntimeError),
              patch.object(perform_action, "_end_drag") as release):
            with self.assertRaises(RuntimeError):
                perform_action._drag_mouse((0, 0), (.5, .2))
            release.assert_called_once()
