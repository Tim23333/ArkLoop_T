"""Immediate actions use the same projected tiles as the timeline and fresh Timer data."""
import time
import uuid

import cv2
from src import game_client
from src.cache import OPERATOR_MAPPING, get_avatars, get_map_by_code
from src.config import GameRatioConfig
from src.logic.calc_view import transform_map_to_view
from src.logic.grid import map_indices, timer_indices
from src.logic.ws_time_source import get_ws_time_source
from src.runtime import pause_evidence


def skill_state(unit):
    """Keep Timer's skill signals independent of the displayed SP gauge."""
    skill = unit.get("skill") or {}
    runtime = skill.get("runtime") or {}
    result = {k: skill[k] for k in ("name", "skill_id", "current_sp", "max_sp", "ready") if k in skill}
    if isinstance(runtime.get("casting"), bool):
        result["casting"] = runtime["casting"]
    return result


def skill_ready(unit):
    skill = skill_state(unit)
    if skill.get("ready") is False or skill.get("casting") is True:
        return False
    sp = unit.get("sp", skill.get("current_sp"))
    maximum = unit.get("maxSp", skill.get("max_sp"))
    return (type(sp) in (int, float) and type(maximum) in (int, float)
            and maximum > 0 and sp >= maximum)


def snapshot():
    ws = get_ws_time_source()
    sample = ws.sample()
    if not sample:
        return {"clock_valid": False}
    result = {"clock_valid": True, "session_id": sample.session, "frame": sample.frame,
              "source": sample.source, "seconds": sample.seconds, "paused": sample.paused,
              "state": sample.state, "real_play_time": sample.real_play_time, "time_scale": sample.time_scale, "speed_level": sample.speed_level}
    result["metrics"] = ws.metrics.at(sample)
    result["metrics_frame"] = sample.frame
    for topic in ("stage", "characters", "enemies", "deploy"):
        packet = ws.topic(topic, sample)
        if not packet:
            continue
        result[topic + "_frame"] = (packet.get("meta") or {}).get("sourceFrame")
        if topic == "stage":
            result[topic] = packet.get("stage")
            result["squad"] = [{k: row[k] for k in ("charId", "charName", "level", "skillId", "skillLvl",
                                                    "phase", "potentialRank") if k in row}
                               for row in (packet.get("squad") or [])]
        elif topic == "deploy":
            result["events"] = (packet.get("events") or [])[-8:]
        else:
            rows = []
            for item in (packet.get("items") or [])[:64]:
                if not isinstance(item, dict):
                    continue
                row = {k: item[k] for k in ("id", "name", "position", "hp", "maxHp", "lifecycle",
                                           "direction", "alive", "sp", "maxSp", "characterId", "enemyId") if k in item}
                if isinstance(item.get("skill"), dict):
                    row["skill"] = skill_state(item)
                rows.append(row)
            result[topic] = rows
    return result


def find_card(frame, operator):
    if operator not in OPERATOR_MAPPING:
        raise ValueError("干员名不在当前资源表中")
    bar = cv2.cvtColor(frame[588:, :], cv2.COLOR_BGR2GRAY)
    aspect = game_client.projection_ratio() * 16 / 9
    best = (0, None)
    for patch in get_avatars(operator):
        for scale, stretch in ((1., 1.), (.9, 1.), (.8, 1.), (.85, 1.), (.9, aspect), (.92, aspect), (1., aspect)):
            template = cv2.resize(patch, None, fx=scale*stretch, fy=scale)
            _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(bar, template, cv2.TM_CCOEFF_NORMED))
            if score > best[0]:
                best = score, (x + template.shape[1]//2, 588 + y + template.shape[0]//2)
    if best[0] < .75:
        raise RuntimeError(f"待部署区未可靠识别到 {operator}（{best[0]:.3f}）")
    return best[1]


def project(map_code, tile, side):
    level = get_map_by_code(map_code)
    row, col = map_indices(level, tile)
    if side and not level["tiles"][row][col]["buildableType"]:
        raise ValueError("不可部署格子")
    x, y = transform_map_to_view(level, side)[row][col]
    return int(x*1280), int(y*720)


class LiveBattle:
    """Scoped I/O for PlaybackController. Every gesture uses a new observation."""
    def __init__(self, control, session_id, map_code, *, checkpoint=None, practice_only=False):
        self.control = control
        self.client = game_client.TARGET
        self.checkpoint = checkpoint
        self.practice_only = practice_only
        self.expected_pause = None
        self.pause_guard = None
        self.ws = get_ws_time_source()
        self.session_id = session_id
        self.map_code = map_code
        self.geometry = None
        self._recent = None
        self.operations = []

    def check(self):
        self.control._check()
        if self.checkpoint:
            self.checkpoint()
        if self.client != game_client.TARGET:
            raise RuntimeError("战斗客户端已变化")
        sample = self.ws.target_sample(self.client)
        if (sample.session != self.session_id or sample.state in ("idle", "finished", "unavailable")
                or sample.frame <= 0):
            raise RuntimeError("无有效战斗或战局已切换")
        if self.map_code or self.practice_only:
            data = self.ws.topic("stage", sample)
            stage = (data or {}).get("stage") or {}
            if self.practice_only and stage.get("isPractice") is not True:
                raise RuntimeError("Timer 未确认当前战斗为演习")
            if self.map_code:
                level = get_map_by_code(self.map_code)
                if str(stage.get("levelId", "")).lower() != level["levelId"].lower():
                    raise RuntimeError("Timer 关卡身份与地图不一致或当前无关卡信息")
        return sample

    def frame(self):
        self.check()
        geom, frame = self.control._capture()
        if game_client.TARGET == "pc" and geom[0] != game_client.get_handle():
            raise RuntimeError("有弹窗遮挡战斗")
        if self.geometry and geom != self.geometry:
            raise RuntimeError("战斗窗口已变化")
        self.geometry = geom
        self._recent = time.monotonic(), frame
        return frame

    def before_input(self):
        sample = self.check()
        if self.pause_guard is not None:
            self.pause_guard.verify(sample)
        # Timer throttles updates at rest. Only allow the longer interval for
        # an explicitly paused sample, still checking the same frame at commit.
        budget = .65 if sample.paused is True else .3
        if self.checkpoint and (sample.frame_consistent is False or time.monotonic() - sample.received > budget):
            raise RuntimeError("输入前 Timer 样本已失效")
        if self.expected_pause is not None:
            if (sample.frame != self.expected_pause or sample.paused is not True
                    or sample.time_scale != 0 or sample.frame_consistent is not True):
                raise RuntimeError("输入前暂停状态或目标帧已变化")

    def timer_toggle(self, point, before):
        """Use the fixed pause button only within a verified slow-motion sequence."""
        if not self.checkpoint or self.client != "pc" or self.control.mode != "touch":
            return False

        def validate():
            self.before_input()
            current = self.check()
            if (current.frame_consistent is not True or current.paused is not before.paused
                    or current.time_scale is None or abs(current.time_scale-before.time_scale) > .01
                    or (before.paused and pause_evidence.difference(before, current))):
                raise RuntimeError("步进前时钟或倍率发生变化")

        self._recent = None
        self.control._timer_pause_tap(self.geometry, point, validate)
        self.operations.append({"start": point, "end": None, "requested_frame": before.frame,
                                "frame": self.check().frame, "clock_guard": True})
        return True

    def gesture(self, start, end=None, duration=80, settle=180, *, fast=False):
        if not (fast and self._recent and time.monotonic()-self._recent[0] < .05):
            self.frame()
        stamp, frame = self._recent
        self._recent = None
        key = uuid.uuid4().hex
        self.control.observation = key, stamp, self.geometry, frame
        before = self.check()
        self.control._gesture(key, uuid.uuid4().hex, *start, *(end or (None, None)),
                              duration_ms=duration, settle_ms=settle, fast=fast,
                              checkpoint=self.before_input)
        self.operations.append({"start": start, "end": end, "requested_frame": before.frame,
                                "frame": self.check().frame})

    def click(self, ratio):
        if (game_client.TARGET == "pc" and self.control.mode != "touch"
                and ratio == GameRatioConfig.PAUSE_BUTTON_RATIO):
            self.check()
            game_client.pc_client.battle_key("pause")
            self.control._check(.2)
            self.operations.append({"key": "Space", "frame": self.check().frame})
            return
        self.gesture((round(ratio[0]*1280), round(ratio[1]*720)))

    def confirm_toggle(self, before, desired, read_icon, *, allow_clock_only=False):
        """Poll the original action. A lagging frame must never trigger a second tap."""
        deadline = time.monotonic() + .85
        while True:
            now = self.check()
            running = now.frame > before.frame and now.paused is not True
            # No need to capture the same HUD while Timer still reports the
            # pre-toggle state. Require fresh evidence before checking the icon.
            if desired and now.paused is True and now.received > before.received:
                if read_icon():
                    return "verified"
            if not desired and running:
                if not read_icon():
                    return "verified"
                if allow_clock_only and now.paused is False and now.frame - before.frame >= 3:
                    return "timer_verified"
            if time.monotonic() >= deadline:
                raise RuntimeError("切换后未确认目标状态，未重复点击")
            self.control._check(.04)

    def target(self, tile):
        project(self.map_code, tile, False)
        return timer_indices(tile)

    def unit_at(self, tile):
        row, col = self.target(tile)
        sample = self.check()
        data = self.ws.topic("characters", sample)
        if not data:
            raise RuntimeError("Timer 尚未提供场上单位")
        for unit in data.get("items", []):
            pos = unit.get("position") or {}
            if (pos.get("row"), pos.get("col")) == (row, col) and unit.get("alive") is True:
                return unit
        raise RuntimeError("指定位置没有可核实的在场单位")

    def preselect(self, tile):
        pos = project(self.map_code, tile, False)
        self.gesture(pos, settle=90)

    def events(self):
        data = self.ws.topic("deploy", self.check())
        return (data or {}).get("events") or []

    def confirm(self, action, name, before):
        row, col = self.target(action["tile"])
        kind = action["kind"]
        expected = {"deploy": "SPAWN", "skill": "SKILL", "retreat": "WITHDRAW"}[kind]
        def identity(event):
            return tuple(event.get(k) for k in ("uniqueId", "timestamp", "op", "gridRow", "gridCol"))
        known = {identity(e) for e in before}
        for _ in range(10):
            for event in reversed(self.events()):
                if identity(event) in known or event.get("charName") != name:
                    continue
                if (event.get("gridRow"), event.get("gridCol")) != (row, col):
                    continue
                if event.get("opName") == expected:
                    if kind == "deploy" and event.get("directionName") != {
                            "左": "LEFT", "右": "RIGHT", "上": "UP", "下": "DOWN"}[action["direction"]]:
                        continue
                    return event
            self.control._check(.075)
        return None

    def dispatch_action(self, action, verify_pause):
        tile = action["tile"]
        deploy = action["kind"] == "deploy"
        pos = project(self.map_code, tile, deploy)
        if deploy:
            dx, dy = {"左": (-145, 0), "右": (145, 0), "上": (0, -145),
                      "下": (0, 145)}[action["direction"]]
            direction = (pos[0]+dx, pos[1]+dy)
            if not (0 <= direction[0] < 1280 and 0 <= direction[1] < 720):
                raise ValueError("方向拖动超出屏幕")
            if self.client == "pc":
                current = self.check()
                units = self.ws.topic("characters", current) or {}
                if any(u.get("name") == action["operator"] and u.get("alive") is True
                       for u in (units.get("items") or [])):
                    raise RuntimeError("该干员已在场，拒绝重复部署")
            card = find_card(self.frame(), action["operator"])
            verify_pause()
            self.gesture(card, (pos[0], pos[1]+14), 420)
            verify_pause()
            self.gesture(pos, direction, 220)
        else:
            verify_pause()
            if game_client.TARGET == "pc":
                self.click((.672, .587) if action["kind"] == "skill" else (.473, .296))
            else:
                self.click(GameRatioConfig.SKILL_RATIO if action["kind"] == "skill"
                           else GameRatioConfig.RETREAT_RATIO)
