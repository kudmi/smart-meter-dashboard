"""Simulated meter, shaped like a typical single-circuit load (~1.4 kW, 236 V, 60 Hz)."""
from __future__ import annotations

import math
import random
import time

from . import Reading


def load_profile(ts: float) -> float:
    """Typical watts for a given time: a server-room base load plus an afternoon bump."""
    lt = time.localtime(ts)
    h = lt.tm_hour + lt.tm_min / 60
    base = 900
    day = 450 * math.exp(-((h - 15.5) ** 2) / 8)  # afternoon peak
    evening = 150 * math.exp(-((h - 21) ** 2) / 3)
    return base + day + evening


class MockSource:
    def __init__(self, start_energy: float = 3648.5):
        self.energy = start_energy
        self.last = time.time()

    async def read(self) -> Reading:
        now = time.time()
        power = max(0.0, load_profile(now) * random.uniform(0.93, 1.07))
        self.energy += power * (now - self.last) / 3_600_000
        self.last = now
        voltage = random.gauss(236.5, 0.8)
        pf = min(1.0, random.gauss(0.945, 0.01))
        current = power / (voltage * pf)
        return Reading(
            voltage=round(voltage, 1),
            current=round(current, 2),
            power=round(power, 1),
            pf=round(pf, 2),
            freq=round(random.gauss(60.0, 0.02), 1),
            energy=round(self.energy, 3),
        )
