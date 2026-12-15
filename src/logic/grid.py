"""ArkLoop cells use A1 at bottom left. Timer rows grow up, MAA array rows grow down."""
import re


def timer_indices(tile: str) -> tuple[int, int]:
    if not re.fullmatch("[A-Z][1-9][0-9]?", tile):
        raise ValueError("请使用 D3 形式的格子坐标")
    return ord(tile[0]) - ord("A"), int(tile[1:]) - 1


def map_indices(level: dict, tile: str) -> tuple[int, int]:
    row, col = timer_indices(tile)
    if not (0 <= row < level["height"] and 0 <= col < level["width"]):
        raise ValueError("格子超出地图")
    return level["height"] - 1 - row, col
