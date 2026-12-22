"""Single source for auxiliary workflow display thresholds (the main bot API uses its existing passport rules).

Keep these values in parity with the current bot. New surfaces (API/Mini App)
import these functions instead of re-implementing rank math.
"""
from __future__ import annotations

XP_LEVELS = (100, 300, 800, 2000, 4000, 7000)
XP_RANKS = (
    (100, "Гость города"),
    (300, "Житель"),
    (800, "Исследователь"),
    (2000, "Проводник"),
    (4000, "Амбассадор"),
    (7000, "Легенда города"),
)


def calculate_level(xp: int) -> int:
    value = max(0, int(xp or 0))
    return sum(value >= threshold for threshold in XP_LEVELS)


def get_rank(xp: int) -> str:
    value = max(0, int(xp or 0))
    for threshold, rank in XP_RANKS:
        if value < threshold:
            return rank
    return "City Code"


def progress_for_xp(xp: int) -> dict:
    value=max(0,int(xp or 0))
    previous=0
    for threshold in XP_LEVELS:
        if value<threshold:
            span=threshold-previous
            return {"next_threshold":threshold,"remaining":threshold-value,
                    "percent":max(0,min(100,round((value-previous)*100/span)))}
        previous=threshold
    return {"next_threshold":None,"remaining":0,"percent":100}
