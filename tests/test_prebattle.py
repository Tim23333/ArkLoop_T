"""Offline map checks and a temporary CLI implementing the Timer document contract."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from src.logic.prebattle import document_page, lookup, render

ROOT = Path(__file__).resolve().parents[1]


class PrebattleTests(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.cli = Path(directory) / "只读 数据.py"
        map_file = ROOT/"resource/map/main_01-07-obt-main-level_main_01-07.json"
        self.cli.write_text("""
import json,sys
kind, key, flag = sys.argv[1:]
assert flag == "--json" and sys.dont_write_bytecode
if key == "ambiguous":
    sys.exit("条目有歧义")
result = dict(schema="ark-kb/v1", kind=kind, id="main_01-07", code="1-7", name="暴君",
              levelId="obt/main/level_main_01-07", height=7, width=11, mapStatus="双源格位一致",
              mapSha256="MAP_DIGEST",markdown="# 暴君", links=["../enemy/a.md"])
if kind != "stage":
    result.update(id="item",name=key,markdown="# " + key)
if kind == "search":
    result = dict(schema="ark-kb/v1",kind="search",results=[dict(kind="enemy",id="enemy_a",name=key)])
print(json.dumps(result,ensure_ascii=False))
""".replace("MAP_DIGEST",hashlib.sha256(map_file.read_bytes()).hexdigest()),encoding="utf-8")

    def test_static_map_and_coordinates(self):
        first = lookup("stage","1-7",["D2","D1","E2","F11"],map_only=True)
        self.assertIsNone(first["knowledge"])
        info = first["map"]
        self.assertEqual((info["stageId"],info["width"],info["height"]),("main_01-07",11,7))
        self.assertEqual(set(info["starts"]),{"B11","D11","F11"})
        self.assertEqual(info["ends"],["D1"])
        self.assertEqual(info["cells"]["D2"]["buildableType"],1)
        self.assertEqual(info["cells"]["E2"]["buildableType"],2)
        self.assertTrue(info["cells"]["F11"]["isStart"])
        self.assertIn("仅本地地图",render(first))

    def test_even_height_and_multi_digit_column(self):
        info = lookup("stage","0-1",["D3","C9"],map_only=True)["map"]
        self.assertEqual(info["stageId"],"main_00-01")
        self.assertEqual(info["starts"],["C9"])
        self.assertEqual([info["cells"]["D3"][k] for k in ("gridRow","gridCol","mapRow","mapCol")],
                         [3,2,2,2])
        self.assertEqual(info["rows"]["D"][2],"H")
        self.assertEqual(lookup("stage","1-7",["D11"],map_only=True)["map"]["cells"]["D11"]["gridCol"],10)

    def test_cross_check_all_identity_fields(self):
        doc = lookup("stage","1-7",cli=self.cli)["knowledge"]
        self.assertEqual(doc["links"],["../enemy/a.md"])
        for field, value in (("id","main_01-07#f#"), ("name","wrong"), ("width",12), ("height",6),
                             ("code","0-1"), ("levelId","OBT/MAIN/level_main_01-07")):
            with self.subTest(field=field), patch("src.logic.prebattle._document",return_value={**doc,field:value}):
                with self.assertRaisesRegex(ValueError,"不一致"):
                    lookup("stage","1-7")

    def test_conflicts_do_not_expose_tiles(self):
        doc = lookup("stage","1-7",cli=self.cli)["knowledge"]
        for status in (None,"地图冲突，禁用格号联动","关卡解包","未提供","未知"):
            with self.subTest(status=status), patch("src.logic.prebattle._document",return_value={**doc,"mapStatus":status}):
                with self.assertRaisesRegex(ValueError,"禁用格号联动"):
                    lookup("stage","1-7",["D2"])
        with patch("src.logic.prebattle._document",return_value={**doc,"mapSha256":"0"*64}):
            with self.assertRaisesRegex(ValueError,"SHA-256"):
                lookup("stage","1-7")
        with patch("src.logic.prebattle._document",return_value={**doc,"mapStatus":"仅 ArkLoop 地图"}):
            self.assertIn("仅 ArkLoop 地图",render(lookup("stage","1-7")))

    def test_variants_and_ambiguous_codes(self):
        info = lookup("stage","main_01-07#f#",map_only=True)["map"]
        self.assertEqual(info["stageId"],"main_01-07#f#")
        with self.assertRaisesRegex(ValueError,"多张"):
            lookup("stage","PM-1",map_only=True)
        with self.assertRaisesRegex(ValueError,"未找到"):
            lookup("stage","../fake",map_only=True)
        with self.assertRaisesRegex(ValueError,"歧义"):
            lookup("stage","ambiguous",cli=self.cli)

    def test_invalid_tile_and_kind(self):
        for tile in ("A0","D12","H1","AA1","E02","D2/"):
            with self.subTest(tile=tile), self.assertRaises(ValueError):
                lookup("stage","1-7",[tile],map_only=True)
        for kind,query in (("deploy","1-7"),("search","--help"),("stage"," ")):
            with self.assertRaises(ValueError):
                lookup(kind,query,cli=self.cli)
        with self.assertRaises(ValueError):
            lookup("enemy","源石虫",["D2"],cli=self.cli)

    def test_read_only_queries_and_utf8(self):
        with patch.dict(os.environ,ARKLOOP_KB_CLI=str(self.cli)):
            for kind,query in (("operator","风笛"),("enemy","源石虫"),("tile","地面"),
                               ("device","装置"),("guide","机制")):
                result = lookup(kind,query)
                self.assertIsNone(result["map"])
                self.assertEqual(render(result),"# "+query)
            self.assertIn("enemy_a",render(lookup("search","源石虫 & 费用")))
            self.assertEqual(lookup("stage","暴君")["map"]["code"],"1-7")

    def test_failure_does_not_fall_back(self):
        with patch.dict(os.environ,ARKLOOP_KB_CLI=""):
            with self.assertRaisesRegex(ValueError,"ARKLOOP_KB_CLI"):
                lookup("stage","1-7")
        for value in ("{}",'{"schema":"ark-kb/v1","kind":"enemy"}',"not-json"):
            self.cli.write_text(f"print({value!r})",encoding="utf-8")
            with self.assertRaises(ValueError):
                lookup("stage","1-7",cli=self.cli)

    def test_cli_in_separate_working_directory(self):
        result = subprocess.run([sys.executable,"-B",str(ROOT/"tools/prebattle.py"),"stage","1-7",
                                 "--tile","D2","--kb-cli",str(self.cli),"--json"],
                                capture_output=True,check=True,cwd=self.cli.parent)
        self.assertEqual(json.loads(result.stdout)["knowledge"]["name"],"暴君")

    def test_long_documents_can_be_reassembled(self):
        doc = {"markdown": "资料"*8100, "links": [f"{i}.md" for i in range(350)]}
        result = {"knowledge":doc}
        pages = [document_page(result,i) for i in range(1,5)]
        self.assertEqual(pages[0]["pages"],4)
        self.assertEqual("".join(p["knowledge"]["markdown"] for p in pages),doc["markdown"])
        self.assertEqual([url for p in pages for url in p["knowledge"]["links"]],doc["links"])
        with self.assertRaises(ValueError):
            document_page(result,5)

    def test_mcp_handler_does_not_contact_desktop(self):
        from scripts.arkloop_mcp import knowledge_lookup
        with patch.dict(os.environ,ARKLOOP_KB_CLI=str(self.cli)), patch("scripts.arkloop_mcp.request") as rpc:
            result = asyncio.run(knowledge_lookup("stage","1-7",["D2"]))
            self.assertEqual(result["map"]["cells"]["D2"]["tileKey"],"tile_road")
            rpc.assert_not_called()
