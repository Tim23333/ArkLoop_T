"""Offline checks for MCP installation paths and the desktop handoff."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest
from unittest.mock import Mock, patch

from src.desktop.mcp_guide import render_guide
from src.desktop.pc_helper import helper_command
from src.logic.external_python import external_python

ROOT = Path(__file__).resolve().parents[1]


class McpReleaseTests(unittest.TestCase):
    def config(self, text):
        def snippet(language):
            return text.split("~~~" + language + "\n")[1].split("\n~~~")[0]

        as_json = json.loads(snippet("json"))["mcpServers"]["arkloop"]
        as_toml = tomllib.loads(snippet("toml"))["mcp_servers"]["arkloop"]
        self.assertEqual(as_json, as_toml)
        return as_json

    def test_source_config(self):
        self.assertEqual(self.config(render_guide(ROOT)), {
            "command": Path(sys.executable).with_name("python.exe").as_posix(),
            "args": ["-B", (ROOT / "scripts/arkloop_mcp.py").as_posix()],
        })

    @patch.object(sys, "frozen", True, create=True)
    def test_portable_path_and_helper(self):
        with TemporaryDirectory(prefix="方舟 MCP ") as folder:
            base = Path(folder)
            with patch.object(sys, "executable", str(base / "ArkLoop.exe")):
                self.assertEqual(self.config(render_guide(ROOT)), {
                    "command": (base / "ArkLoopMCP.exe").as_posix(), "args": [],
                })
                with self.assertRaises(RuntimeError):
                    helper_command()
                helper = base / "ArkLoopInputHelper.exe"
                helper.touch()
                self.assertEqual(helper_command(), (str(helper), []))

    @patch.object(sys, "frozen", True, create=True)
    def test_external_tools_cannot_relaunch_adapter(self):
        with patch.dict(os.environ, ARKLOOP_PYTHON=""):
            with self.assertRaises(RuntimeError):
                external_python()
        with patch.dict(os.environ, ARKLOOP_PYTHON=sys.executable):
            self.assertEqual(external_python(), sys.executable)

    def test_save_guide_cancel_and_extension(self):
        from scripts.arkloop_webview import ArkLoopApi

        api = ArkLoopApi.__new__(ArkLoopApi)
        api.window = Mock()
        with TemporaryDirectory() as folder:
            target = Path(folder) / "MCP 接入.md"
            api.window.create_file_dialog.side_effect = [None, str(target.with_suffix(".exe")), (str(target),)]
            self.assertFalse(api.save_mcp_guide())
            with self.assertRaises(ValueError):
                api.save_mcp_guide()
            self.assertFalse(target.with_suffix(".exe").exists())
            self.assertTrue(api.save_mcp_guide())
            self.assertEqual(target.read_text(encoding="utf-8"), api.get_mcp_guide())
