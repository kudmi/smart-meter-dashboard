"""Generic JSON-over-HTTP source.

Placeholder until we know what the 智能儀表 app talks to. Point METER_URL at any
endpoint returning JSON and map each field with a dotted path, e.g.

  METER_URL=http://192.168.1.50/status
  METER_HEADERS={"Authorization": "Bearer xxx"}
  MAP_VOLTAGE=data.voltage  MAP_CURRENT=data.current  MAP_POWER=data.power
  MAP_PF=data.pf  MAP_FREQ=data.freq  MAP_ENERGY=data.energy
  SCALE_CURRENT=0.01   (optional multiplier per field)
"""
from __future__ import annotations

import json
import os

import httpx

from . import Reading

FIELDS = ["voltage", "current", "power", "pf", "freq", "energy"]


def dig(obj, path: str):
    for part in path.split("."):
        obj = obj[int(part)] if isinstance(obj, list) else obj[part]
    return obj


class HttpJsonSource:
    def __init__(self):
        self.url = os.environ["METER_URL"]
        self.headers = json.loads(os.getenv("METER_HEADERS", "{}"))
        self.paths = {f: os.getenv(f"MAP_{f.upper()}", f) for f in FIELDS}
        self.scale = {f: float(os.getenv(f"SCALE_{f.upper()}", "1")) for f in FIELDS}
        self.client = httpx.AsyncClient(timeout=8)

    async def read(self) -> Reading | None:
        r = await self.client.get(self.url, headers=self.headers)
        r.raise_for_status()
        data = r.json()
        vals = {f: float(dig(data, self.paths[f])) * self.scale[f] for f in FIELDS}
        return Reading(**vals)
