"""MQTT source for the 智控電儀 (wzxh.tech) meter.

The app and the meter both talk to broker1.wzxh.tech:1883 (plain MQTT). We subscribe to
the meter's topic and keep the latest value of every field.

  MQTT_HOST=broker1.wzxh.tech   MQTT_PORT=1883
  MQTT_USERNAME=...  MQTT_PASSWORD=...  MQTT_CLIENT_ID=(blank = random)
  MQTT_TOPIC=...      (wildcards ok, e.g. device/<MAC>/#)

Field mapping: MAP_VOLTAGE=path.in.json etc. (dotted paths). Left blank, common key
names are guessed (voltage/v/u, current/i, power/p, pf, freq/hz, energy/kwh/ep ...).
SCALE_<FIELD>=0.01 multiplies a raw value (for meters that send integers).
The last 30 raw messages are kept for /api/debug/mqtt so the mapping can be checked.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
import uuid
from collections import deque

import paho.mqtt.client as mqtt

from . import Reading

log = logging.getLogger("meter.mqtt")
FIELDS = ["voltage", "current", "power", "pf", "freq", "energy"]
GUESS = {
    "voltage": ["voltage", "volt", "v", "u", "ua"],
    "current": ["current", "curr", "i", "ia", "a"],
    "power": ["power", "activepower", "active_power", "p", "pa", "w", "watt"],
    "pf": ["pf", "powerfactor", "power_factor", "cos", "factor"],
    "freq": ["freq", "frequency", "hz", "f"],
    "energy": ["energy", "kwh", "ep", "totalenergy", "total_energy", "e", "electricity", "total"],
}
RECENT: deque = deque(maxlen=30)  # (ts, topic, payload str) for debugging


def flatten(obj, prefix="") -> dict[str, object]:
    out: dict[str, object] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}{k}."))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}{i}."))
    else:
        out[prefix[:-1]] = obj
    return out


def to_float(v) -> float | None:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class MqttSource:
    def __init__(self):
        self.paths = {f: os.getenv(f"MAP_{f.upper()}") for f in FIELDS}
        self.scale = {f: float(os.getenv(f"SCALE_{f.upper()}", "1")) for f in FIELDS}
        self.topic = os.environ["MQTT_TOPIC"]
        self.values: dict[str, float] = {}
        self.updated = 0.0
        self.lock = threading.Lock()
        cid = os.getenv("MQTT_CLIENT_ID") or f"meter-dash-{uuid.uuid4().hex[:8]}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid)
        if os.getenv("MQTT_USERNAME"):
            self.client.username_pw_set(os.getenv("MQTT_USERNAME"), os.getenv("MQTT_PASSWORD") or None)
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(1, 60)
        self.client.connect_async(os.getenv("MQTT_HOST", "broker1.wzxh.tech"), int(os.getenv("MQTT_PORT", "1883")), 60)
        self.client.loop_start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        log.info("mqtt connected (%s), subscribing %s", reason_code, self.topic)
        for t in self.topic.split(","):
            client.subscribe(t.strip())

    def _on_message(self, client, userdata, msg):
        text = msg.payload.decode("utf-8", "replace")
        RECENT.appendleft({"ts": time.time(), "topic": msg.topic, "payload": text[:2000]})
        try:
            data = json.loads(text)
        except ValueError:
            return
        flat = flatten(data) if isinstance(data, (dict, list)) else {msg.topic.rsplit("/", 1)[-1]: data}
        lower = {k.lower(): v for k, v in flat.items()}
        leaf = {k.rsplit(".", 1)[-1]: v for k, v in lower.items()}
        found = {}
        for f in FIELDS:
            if self.paths[f]:
                v = to_float(flat.get(self.paths[f]))
            else:
                v = next((to_float(leaf[n]) for n in GUESS[f] if n in leaf and to_float(leaf[n]) is not None), None)
            if v is not None:
                found[f] = v * self.scale[f]
        if found:
            with self.lock:
                self.values.update(found)
                self.updated = time.time()

    async def read(self) -> Reading | None:
        with self.lock:
            vals, age = dict(self.values), time.time() - self.updated
        if not self.updated:
            raise RuntimeError("還沒收到電表的 MQTT 數據")
        if age > 120:
            raise RuntimeError(f"MQTT 已 {age:.0f} 秒沒有新數據")
        missing = [f for f in FIELDS if f not in vals]
        if "power" in missing or "energy" in missing:
            raise RuntimeError(f"MQTT 數據缺少欄位：{', '.join(missing)}（請到 /api/debug/mqtt 看原始內容）")
        v = vals.get("voltage", 0.0)
        pf = vals.get("pf", 1.0)
        return Reading(
            voltage=v,
            current=vals.get("current", vals["power"] / (v * pf) if v and pf else 0.0),
            power=vals["power"],
            pf=pf,
            freq=vals.get("freq", 60.0),
            energy=vals["energy"],
        )
