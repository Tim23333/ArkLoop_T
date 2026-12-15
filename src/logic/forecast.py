"""Offline what-if comparisons against an operator-configured Rust BattlePack."""
from importlib.metadata import version
import os
from pathlib import Path


def compare(stage_id: str, seed: int, history: list[int], alternatives: list[int], ticks: int):
    """Replay a model prefix then fork at the same checkpoint for every alternative."""
    location = os.environ.get("ARKLOOP_SIM_PACK")
    if not location:
        raise RuntimeError("未指定本地推演包 ARKLOOP_SIM_PACK")
    if (not 1 <= len(alternatives) <= 16 or len(history) > 2000 or
            not 1 <= ticks <= 3000 or not 0 <= seed < 2**64):
        raise ValueError("推演参数超出范围")
    if any(type(i) is not int or i < 0 for i in history + alternatives):
        raise ValueError("动作编码必须是非负整数")
    try:
        from ark_emulator import BattleBatch
    except ImportError as exc:
        raise RuntimeError("请在 MCP 虚拟环境安装 Ark_emulator 的 PyO3 扩展") from exc
    path = Path(location).resolve(strict=True)
    batch = BattleBatch(path, [seed] * len(alternatives), workers=min(len(alternatives), 4))
    if batch.pack_id != stage_id:
        raise ValueError(f"当前仅加载了 {batch.pack_id}，无法推演 {stage_id}")

    def legal(obs, action):
        return (obs.outcome == "running" and action < len(obs.legal_actions)
                and obs.legal_actions[action])

    current = batch.observe()[0]
    for action in history:
        if not legal(current, action):
            raise ValueError(f"第 {current.tick} 刻无法执行历史动作 {action}")
        current = batch.step([action] * len(alternatives))[0].observation
    checkpoint = batch.checkpoint(0)
    origin = batch.state_digest(0)
    for i, action in enumerate(alternatives):
        if not legal(current, action):
            raise ValueError(f"第 {current.tick} 刻无法执行候选动作 {action}")
        if i:
            batch.restore(i, checkpoint)
            if batch.state_digest(i) != origin:
                raise RuntimeError("恢复检查点后状态不一致")

    results = []
    for i, transition in enumerate(batch.step(alternatives, ticks)):
        obs = transition.observation
        results.append({"action": alternatives[i], "tick": obs.tick, "outcome": obs.outcome,
                        "kills": obs.kills, "leaks": obs.leaks, "integrity": obs.integrity,
                        "credits": obs.credits, "state_digest": batch.state_digest(i)})
    return {
        "origin": "simulation", "client_verified": False,
        "engine": version("ark-emulator"), "stage_id": stage_id, "pack_sha256": batch.fingerprint,
        "seed": seed, "ticks_per_second": batch.ticks_per_second, "tick": current.tick,
        "checkpoint_digest": origin, "history": history,
        "legal_actions": [i for i, allowed in enumerate(current.legal_actions) if allowed],
        "unit_ids": batch.unit_ids, "slot_tiles": batch.slot_tiles, "results": results,
    }
