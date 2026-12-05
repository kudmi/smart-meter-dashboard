"""智控電儀 (com.sliexlink.himaster, wzxh.tech cloud) source for the N52-2068 meter.

Worked out from a PCAPdroid capture of the official app:

* Broker: broker1.wzxh.tech:1883, MQTT 3.1 (MQIsdp), plain TCP.
* Login: username = device id (32 hex chars), password = 32 hex chars from the app.
* The app subscribes to  hex/realtime/<MODEL>/<DEVICE_ID>/property/post
  and asks for live data by publishing  {"cmd":"realtime","local":0,"token":""}
  to  <MODEL>/<DEVICE_ID>/property/set  about every 25 s. The meter then pushes
  a frame roughly every 6 s.
* Frame (36 bytes):
    0-5   meter MAC (the Wi-Fi module's MAC, shown as the serial number in the app)
    6-7   02 02 (frame type)
    8-35  7 x float32 little-endian:
          apparent power VA, active power W, current A, voltage V, PF, frequency Hz, total kWh

Settings (.env):
  SOURCE=wzxh
  WZXH_DEVICE_ID=...      WZXH_PASSWORD=...
  WZXH_MODEL=N52-2068-12F-4M   (default)
  WZXH_HOST=broker1.wzxh.tech  WZXH_PORT=1883
"""
from __future__ import annotations

import json
import logging
import os
import struct
import threading
import time
import uuid

import paho.mqtt.client as mqtt

from . import Reading
from .mqtt import RECENT

log = logging.getLogger("meter.wzxh")
REQUEST_EVERY = 25  # seconds, same as the official app
FRAME = struct.Struct("<6s2s7f")


def decode(payload: bytes) -> dict | None:
    if len(payload) < FRAME.size:
        return None
    mac, kind, va, w, a, v, pf, hz, kwh = FRAME.unpack_from(payload)
    if kind != b"\x02\x02":
        return None
    return {"mac": mac.hex().upper(), "apparent": va, "power": w, "current": a,
            "voltage": v, "pf": pf, "freq": hz, "energy": kwh}


class WzxhSource:
    def __init__(self):
        self.device = os.environ["WZXH_DEVICE_ID"].strip()
        self.model = os.getenv("WZXH_MODEL", "N52-2068-12F-4M").strip()
        self.sub_topic = f"hex/realtime/{self.model}/{self.device}/property/post"
        self.set_topic = f"{self.model}/{self.device}/property/set"
        self.latest: dict | None = None
        self.updated = 0.0
        self.returned = 0.0
        self.connected = False
        self.lock = threading.Lock()
        # Don't reuse the phone app's client id, or the broker would kick one of us off.
        cid = os.getenv("WZXH_CLIENT_ID") or f"mobile-{self.device}-{uuid.uuid4().hex[:6]}"
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=cid, protocol=mqtt.MQTTv31)
        self.client.username_pw_set(self.device, os.environ["WZXH_PASSWORD"].strip())
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = self._on_disconnect
        self.client.on_message = self._on_message
        self.client.reconnect_delay_set(2, 120)
        self.client.connect_async(os.getenv("WZXH_HOST", "broker1.wzxh.tech"), int(os.getenv("WZXH_PORT", "1883")), 60)
        self.client.loop_start()
        threading.Thread(target=self._requester, daemon=True).start()

    def _on_connect(self, client, userdata, flags, reason_code, properties):
        if reason_code != 0:
            log.warning("wzxh broker refused login: %s", reason_code)
            return
        self.connected = True
        log.info("wzxh connected, subscribing %s", self.sub_topic)
        client.subscribe(self.sub_topic, qos=1)
        self._request()

    def _on_disconnect(self, client, userdata, flags, reason_code, properties):
        self.connected = False
        log.warning("wzxh disconnected: %s", reason_code)

    def _request(self):
        self.client.publish(self.set_topic, json.dumps({"cmd": "realtime", "local": 0, "token": ""},
                                                       separators=(",", ":")), qos=1)

    def _requester(self):
        while True:
            time.sleep(REQUEST_EVERY)
            if self.connected:
                self._request()

    def _on_message(self, client, userdata, msg):
        RECENT.appendleft({"ts": time.time(), "topic": msg.topic, "payload": msg.payload.hex()})
        d = decode(msg.payload)
        if d:
            with self.lock:
                self.latest, self.updated = d, time.time()

    async def read(self) -> Reading | None:
        with self.lock:
            d, age = self.latest, time.time() - self.updated
        if d is None:
            raise RuntimeError("已連上雲端但還沒收到電表數據" if self.connected else "連不上 broker1.wzxh.tech")
        if age > 60:
            raise RuntimeError(f"電表已 {age:.0f} 秒沒有新數據")
        if self.updated == self.returned:
            return None  # no new frame since last poll; don't store duplicates
        self.returned = self.updated
        return Reading(voltage=round(d["voltage"], 1), current=round(d["current"], 3), power=round(d["power"], 1),
                       pf=round(d["pf"], 3), freq=round(d["freq"], 2), energy=round(d["energy"], 3))
