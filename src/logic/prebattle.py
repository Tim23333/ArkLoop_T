"""Read-only campaign reference. Does not import desktop, Timer WS or the simulator."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from src.logic.external_python import external_python
from src.logic.grid import map_indices, timer_indices

RESOURCE = Path(__file__).resolve().parents[2] / "resource"
if getattr(sys, "frozen", False):
    # Follow the same user-installed resource updates as the desktop.
    external = Path(sys.executable).parent / "resource"
    if all((external / name).is_file() for name in
           ("operator_mapping.json", "level_code_mapping.json", "level_name_mapping.json")):
        RESOURCE = external
KINDS = ("stage", "operator", "enemy", "tile", "device", "guide", "search")
IDENTITY = ("stageId", "code", "levelId", "width", "height", "name")
SYMBOLS = {0: ".", 1: "G", 2: "H", 3: "*"}
LEGEND = "S 入口  E 目标  B 入口兼目标  G 地面  H 高台  * 两用  . 不可部署  ? 未知"


def _read(path):
    return json.loads(path.read_bytes())


def _document(kind, query, cli):
    value = cli or os.environ.get("ARKLOOP_KB_CLI")
    if not value:
        raise ValueError("请用 --kb-cli 或 ARKLOOP_KB_CLI 指定 Timer 知识库 cli.py，单看地图可用 --map-only")
    script = Path(value).expanduser().resolve(strict=True)
    if not script.is_file() or script.suffix.lower() != ".py":
        raise ValueError("知识库入口应为本机 Python 脚本")
    result = subprocess.run(
        [external_python(), "-B", "-X", "utf8", str(script), kind, query, "--json"],
        stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        message = (result.stderr or result.stdout).decode("utf-8", errors="replace").strip()
        raise ValueError(message[:1000] or f"知识库查询失败，退出码 {result.returncode}")
    doc = json.loads(result.stdout.decode("utf-8-sig"))
    if not isinstance(doc, dict) or doc.get("schema") != "ark-kb/v1" or doc.get("kind") != kind:
        raise ValueError("知识库返回的协议版本或条目类型不匹配")
    required = ("id", "name", "markdown")
    if kind == "search":
        rows = doc.get("results")
        if not isinstance(rows, list) or not all(
            isinstance(row, dict) and all(row.get(k) for k in ("kind", "id", "name"))
            for row in rows
        ):
            raise ValueError("知识库搜索结果格式不正确")
    elif (not all(isinstance(doc.get(k), str) and doc[k].strip() for k in required)
          or not isinstance(doc.get("links"), list)
          or not all(isinstance(link, str) for link in doc["links"])):
        raise ValueError("知识库文档缺少身份、正文或链接列表")
    return doc


def _stage(query, doc):
    overview = _read(RESOURCE / "map" / "overview.json").values()
    mapping = _read(RESOURCE / "level_code_mapping.json")
    if doc and query == doc["name"] and query not in mapping and query != doc["id"]:
        query = doc.get("code")
    if query in mapping:
        matches = [entry for entry in overview if entry["code"] == query]
        normal = [entry for entry in matches if entry["filename"] == mapping[query]]
        if len(normal) != 1:
            raise ValueError("本地关卡映射与地图索引不一致")
        selected = normal[0]
        # Only a regular map plus its own challenge variant has a known default.
        if len(matches) > 1 and not (
            len(matches) == 2 and not selected["stageId"].endswith("#f#")
            and any(row["stageId"] == selected["stageId"] + "#f#" for row in matches)
        ):
            raise ValueError(f"{query} 对应多张地图，请使用精确 stageId")
    else:
        matches = [entry for entry in overview if entry["stageId"] == query]
        if len(matches) != 1:
            raise ValueError(f"未找到唯一的本地关卡 {query}，请提供关卡代码或精确 stageId")
        selected = matches[0]
    raw = (RESOURCE / "map" / selected["filename"]).read_bytes()
    level = json.loads(raw)
    if doc is not None:
        status = doc.get("mapStatus")
        if status == "地图冲突，禁用格号联动":
            raise ValueError(status)
        if status not in ("双源格位一致", "仅 ArkLoop 地图"):
            raise ValueError(f"知识库地图状态为「{status or '未知'}」，禁用格号联动")
        if doc.get("mapSha256") != hashlib.sha256(raw).hexdigest():
            raise ValueError("知识库地图 SHA-256 与本地文件不一致，禁用格号联动")
    for key in IDENTITY:
        if type(level.get(key)) is not type(selected[key]) or level.get(key) != selected[key]:
            raise ValueError(f"本地地图与索引的 {key} 不一致")
        if doc is not None:
            value = doc.get("id" if key == "stageId" else key)
            if type(value) is not type(selected[key]) or value != selected[key]:
                raise ValueError(f"知识库与本地地图的 {key} 不一致，已拒绝合并")
    if len(level["tiles"]) != level["height"] or any(len(row) != level["width"] for row in level["tiles"]):
        raise ValueError("地图格子数组尺寸与索引不一致")
    if level["height"] > 26 or level["width"] > 99:
        raise ValueError("地图超过当前 ArkLoop 单字母格号范围")
    return level


def _map(level, tiles):
    result = {k: level[k] for k in IDENTITY}
    result.update(origin="bottom_left", legend=LEGEND, rows={}, starts=[], ends=[], cells={})
    for i, row in enumerate(level["tiles"]):
        letter = chr(ord("A") + level["height"] - 1 - i)
        symbols = []
        for j, cell in enumerate(row, 1):
            label = f"{letter}{j}"
            if cell["isStart"]:
                result["starts"].append(label)
            if cell["isEnd"]:
                result["ends"].append(label)
            if cell["isStart"] and cell["isEnd"]:
                symbols.append("B")
            elif cell["isStart"] or cell["isEnd"]:
                symbols.append("S" if cell["isStart"] else "E")
            else:
                symbols.append(SYMBOLS.get(cell["buildableType"], "?"))
        result["rows"][letter] = "".join(symbols)
    for label in tiles:
        i, j = map_indices(level, label)
        row, col = timer_indices(label)
        cell = level["tiles"][i][j]
        result["cells"][label] = dict(
            gridRow=row, gridCol=col, mapRow=i, mapCol=j, tileKey=cell["tileKey"],
            heightType=cell["heightType"], buildableType=cell["buildableType"],
            isStart=cell["isStart"], isEnd=cell["isEnd"],
        )
    return result


def lookup(kind, query, tiles=(), *, cli=None, map_only=False):
    query = query.strip()
    if kind not in KINDS or not query or query.startswith("-"):
        raise ValueError("请指定查询类别和有效关键词")
    if kind != "stage" and (tiles or map_only):
        raise ValueError("只有 stage 支持格号和单看地图")
    doc = None if map_only else _document(kind, query, cli)
    info = _map(_stage(query, doc), tiles) if kind == "stage" else None
    return dict(schema="arkloop/prebattle/v1", kind=kind, knowledge=doc, map=info)


def document_page(result, page):
    """Bound long reverse indexes for the MCP context, keeping CLI JSON lossless."""
    doc = result.get("knowledge") or {}
    text, links = doc.get("markdown", ""), doc.get("links", [])
    chars, count = 8000, 100
    pages = max(1, (len(text) + chars - 1)//chars, (len(links) + count - 1)//count)
    if not 1 <= page <= pages:
        raise ValueError(f"资料页码范围为 1 到 {pages}")
    if pages == 1:
        return result
    excerpt = dict(doc, markdown=text[(page-1)*chars:page*chars], links=links[(page-1)*count:page*count])
    return dict(result, knowledge=excerpt, page=page, pages=pages, total_chars=len(text), total_links=len(links))


def render(result):
    info, doc = result["map"], result["knowledge"]
    lines = []
    if info:
        state = doc["mapStatus"] if doc else "仅本地地图，未核对知识库"
        lines += [f'{info["code"]} {info["name"]}  ·  {info["stageId"]}  ·  {state}',
                  f'{info["width"]} 列 × {info["height"]} 行，A1 在左下角，行向上、列向右',
                  "   " + "".join(f"{i:3}" for i in range(1, info["width"] + 1))]
        for letter, symbols in info["rows"].items():
            lines.append(f"{letter}  " + "".join(f"{s:>3}" for s in symbols))
        lines += [info["legend"], "静态地图，实际可部署性还取决于干员、占位与关卡机制。"]
        for label, cell in info["cells"].items():
            lines.append(f'{label}  {cell["tileKey"]}  buildableType={cell["buildableType"]}  '
                         f'Timer ({cell["gridRow"]},{cell["gridCol"]})  '
                         f'MAA [{cell["mapRow"]}][{cell["mapCol"]}]')
    if doc and doc["kind"] == "search":
        for row in doc["results"]:
            lines.append(f'{row["kind"]}  {row["id"]}  {row.get("code") or ""} {row["name"]}')
    elif doc:
        lines.append(doc["markdown"])
    return "\n".join(lines)
