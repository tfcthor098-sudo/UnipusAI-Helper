from __future__ import annotations

import re


_READING_UNITS = re.compile(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*|[\u3400-\u4dbf\u4e00-\u9fff]")


def estimate_reading_seconds(text: str, units_per_minute: float) -> float:
    speed = float(units_per_minute)
    if speed <= 0:
        raise ValueError("阅读速度必须大于 0")
    units = len(_READING_UNITS.findall(text or ""))
    return units * 60.0 / speed


def typing_interval_seconds(characters_per_minute: float) -> float:
    speed = float(characters_per_minute)
    if speed <= 0:
        raise ValueError("输入速度必须大于 0")
    return 60.0 / speed
