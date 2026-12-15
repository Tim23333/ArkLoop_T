import time
from typing import Callable

from src.logger import logger
from src.config import GameRatioConfig as ratioconfig
from src.config import PerformActionConfig as actionconfig
from src.logic.analyze_time import get_game_time
from src.game_client import mouseclick


def auto_enter() -> None:
    logger.info("Auto enter started")
    # First click the start button
    mouseclick(ratioconfig.START_BUTTON_RATIO)
    time.sleep(actionconfig.GENERAL_WAITTIME)

    # Try to pause as long as the time started to flow
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        try:
            frame = get_game_time()
            if frame > 0:
                break
        except RuntimeError:
            pass
        time.sleep(0.01)
    else:
        raise TimeoutError("自动进图等待 Timer 战斗帧超时")

    # Now pause
    mouseclick(ratioconfig.PAUSE_BUTTON_RATIO)
    logger.info(f"Sent pause signal at frame {frame}")
    time.sleep(actionconfig.GENERAL_WAITTIME)
    logger.info(f"Successfully paused at frame {get_game_time()}")

    # Switch game speed to 2x
    mouseclick(ratioconfig.SPEED_BUTTON_RATIO)
    time.sleep(actionconfig.GENERAL_WAITTIME)
    logger.info(f"Switched game speed to 2x")

if __name__ == "__main__":
    auto_enter()
