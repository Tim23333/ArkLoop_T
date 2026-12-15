"""Read Timer knowledge documents and ArkLoop maps without starting any service."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.logic.prebattle import KINDS, lookup, render


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=KINDS)
    parser.add_argument("query", help="关卡代码、stageId、干员名、敌人名或关键词")
    parser.add_argument("--tile", action="append", default=[], help="例如 D2，可多次指定")
    parser.add_argument("--kb-cli", type=Path, help="受信任的本地 Timer 知识库 cli.py")
    parser.add_argument("--map-only", action="store_true", help="仅读 ArkLoop 静态地图")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        result = lookup(args.kind, args.query, args.tile, cli=args.kb_cli, map_only=args.map_only)
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    print(json.dumps(result,ensure_ascii=False) if args.json else render(result))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    main()
