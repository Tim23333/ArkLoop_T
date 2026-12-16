"""Windows PE version resources shared by the PyInstaller targets."""
import json
from pathlib import Path

from PyInstaller.utils.win32.versioninfo import (
    FixedFileInfo, StringFileInfo, StringStruct, StringTable, VarFileInfo, VarStruct, VSVersionInfo,
)


def windows_version(name):
    version = json.loads(Path("ui/package.json").read_bytes())["version"]
    numbers = (*map(int, version.split(".")), 0)
    strings = {
        "ProductName": "ArkLoop", "FileDescription": name, "OriginalFilename": name + ".exe",
        "InternalName": name, "FileVersion": version, "ProductVersion": version,
    }
    return VSVersionInfo(
        ffi=FixedFileInfo(filevers=numbers, prodvers=numbers, flags=0, fileType=1),
        kids=[
            StringFileInfo([StringTable("040904B0", [StringStruct(k, v) for k, v in strings.items()])]),
            VarFileInfo([VarStruct("Translation", [1033, 1200])]),
        ],
    )
