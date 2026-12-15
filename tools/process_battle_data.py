import json
from pathlib import Path

from sync_new_resource import operator_mapping

ROOT = Path(__file__).parent.parent  # project root

with open(ROOT / 'resource/battle_data.json', 'r', encoding='utf-8') as file:
    battle_data = json.load(file)

name_to_filename = operator_mapping(battle_data["chars"])

with open(ROOT / 'resource/operator_mapping.json', 'w', encoding='utf-8') as file:
    json.dump(name_to_filename, file, ensure_ascii=False, indent=4)
