"""Bounded local IPC to the simulator. The MCP caller never supplies paths or code."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess

from src.logic.external_python import external_python

WORKER = Path(__file__).resolve().parents[2] / "tools" / "forecast_worker.py"


def invoke_model(mode, **data):
    pack = os.getenv("ARKLOOP_SIM_PACK")
    root = os.getenv("ARKLOOP_SIM_ROOT")
    if not root or not pack:
        raise RuntimeError("请在 MCP 环境设置 ARKLOOP_SIM_ROOT 和 ARKLOOP_SIM_PACK")
    base = Path(root).resolve(strict=True)
    path = Path(pack).resolve(strict=True)
    if not (base / "tools" / "battle_forecast.py").is_file() or not path.is_file():
        raise ValueError("缺少模拟器预测工具或关卡包")
    if mode == "rehearse":
        path = (base / "packs" / "beacon-crossing.json").resolve(strict=True)
    proc = subprocess.run([external_python(), "-I", "-B", str(WORKER), str(base), str(path)],
                          input=json.dumps(dict(mode=mode, **data), allow_nan=False).encode(),
                          capture_output=True, timeout=60, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if proc.returncode:
        raise RuntimeError(proc.stderr.decode(errors="replace").strip().splitlines()[-1] if proc.stderr
                           else f"模拟器退出 {proc.returncode}")
    return json.loads(proc.stdout)


def local_prefix():
    """Read a trusted reconstruction made outside the game control process."""
    path = os.getenv("ARKLOOP_SIM_PREFIX")
    if not path:
        raise RuntimeError("缺少可核验的局中重建数据 ARKLOOP_SIM_PREFIX，不能用示例关卡替代实机")
    data = json.loads(Path(path).read_bytes())
    if data.get("schema") != "arkloop/prefix/v1" or data.get("complete") is not True:
        raise ValueError("需要完整、已校准的模型历史")
    return data
