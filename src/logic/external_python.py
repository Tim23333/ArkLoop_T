"""Select the interpreter for optional, locally configured Python tools."""
import os
from pathlib import Path
import sys


def external_python():
    if not getattr(sys, "frozen", False):
        return sys.executable
    # In a frozen adapter sys.executable is the MCP server, not Python.
    path = Path(os.environ.get("ARKLOOP_PYTHON", ""))
    if not path.is_absolute() or path.name.lower() != "python.exe" or not path.is_file():
        raise RuntimeError("外部知识库或推演需要将 ARKLOOP_PYTHON 设为 python.exe 的绝对路径")
    return str(path)
