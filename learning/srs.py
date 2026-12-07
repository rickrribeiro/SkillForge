"""Spaced repetition: a small SM-2 variant, pure code and fully deterministic.

Again resets the card to a short relearning delay and lowers its ease; Hard grows
the interval slowly; Good multiplies it by the ease; Easy a bit more. Intervals
are in days; the first successful reviews use fixed steps (1, then 3 days).
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

MIN_EASE = 1.3
RELEARN_DELAY = timedelta(minutes=10)


@dataclass(frozen=True)
class Schedule:
    interval_days: float
    ease: float
    reps: int
    lapses: int
    due_at: datetime


def schedule(*, interval_days: float, ease: float, reps: int, lapses: int, grade: str, now: datetime) -> Schedule:
    if grade == "again":
        ease = max(MIN_EASE, ease - 0.2)
        return Schedule(0, ease, 0, lapses + 1, now + RELEARN_DELAY)
    if grade == "hard":
        ease = max(MIN_EASE, ease - 0.15)
        interval = max(1.0, interval_days * 1.2)
    else:
        if reps == 0:
            interval = 1.0
        elif reps == 1:
            interval = 3.0
        else:
            interval = max(1.0, interval_days) * ease
        if grade == "easy":
            ease += 0.15
            interval *= 1.3
    interval = round(min(interval, 365.0), 2)
    return Schedule(interval, round(ease, 2), reps + 1, lapses, now + timedelta(days=interval))
