"""Data sources for the meter.

Each source exposes `async def read() -> Reading | None`.
Pick one with the SOURCE environment variable: mock | wzxh | mqtt | http_json
"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass
class Reading:
    voltage: float  # V
    current: float  # A
    power: float  # W
    pf: float  # power factor 0..1
    freq: float  # Hz
    energy: float  # total kWh shown on the meter


def make_source():
    kind = os.getenv("SOURCE", "mock").lower()
    if kind == "mock":
        from .mock import MockSource

        return MockSource()
    if kind == "wzxh":
        from .wzxh import WzxhSource

        return WzxhSource()
    if kind == "mqtt":
        from .mqtt import MqttSource

        return MqttSource()
    if kind == "http_json":
        from .http_json import HttpJsonSource

        return HttpJsonSource()
    raise ValueError(f"Unknown SOURCE={kind!r}")
