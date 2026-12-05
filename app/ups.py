"""UPS 監控：透過 NUT（Network UPS Tools）讀取 UPS 狀態。

Synology 開啟「網路不斷電系統伺服器」後就是一台 NUT 伺服器（TCP 3493）。
這裡只用最基本的文字協定：送出 `LIST VAR <ups>`，讀回每一行 `VAR <ups> <key> "<value>"`。
"""
from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field

HOST = os.getenv("UPS_HOST", "").strip()
PORT = int(os.getenv("UPS_PORT", "3493"))
NAME = os.getenv("UPS_NAME", "ups").strip() or "ups"
USER = os.getenv("UPS_USERNAME", "").strip()
PASSWORD = os.getenv("UPS_PASSWORD", "").strip()
POLL_SECONDS = max(5.0, float(os.getenv("UPS_POLL_SECONDS", "30")))
TIMEOUT = 8.0

ENABLED = bool(HOST)

# NUT ups.status 的旗標 → 中文
FLAG_NAMES = {
    "OL": "市電供電",
    "OB": "電池供電",
    "LB": "電量低",
    "HB": "電量高",
    "RB": "需更換電池",
    "CHRG": "充電中",
    "DISCHRG": "放電中",
    "BYPASS": "旁路模式",
    "CAL": "校正中",
    "OFF": "輸出關閉",
    "OVER": "過載",
    "TRIM": "降壓穩壓",
    "BOOST": "升壓穩壓",
    "FSD": "強制關機",
    "ALARM": "警報",
    "ECO": "節能模式",
    "TEST": "自我測試中",
}


class NutError(Exception):
    pass


@dataclass
class UpsReading:
    vars: dict[str, str] = field(default_factory=dict)

    def num(self, key: str) -> float | None:
        v = self.vars.get(key)
        try:
            return float(v) if v not in (None, "") else None
        except ValueError:
            return None

    @property
    def flags(self) -> list[str]:
        return self.vars.get("ups.status", "").split()

    @property
    def charge(self) -> float | None:
        return self.num("battery.charge")

    @property
    def load(self) -> float | None:
        return self.num("ups.load")

    @property
    def runtime(self) -> float | None:
        return self.num("battery.runtime")

    @property
    def input_voltage(self) -> float | None:
        return self.num("input.voltage")

    @property
    def output_voltage(self) -> float | None:
        return self.num("output.voltage")

    @property
    def battery_voltage(self) -> float | None:
        return self.num("battery.voltage")

    @property
    def alarm(self) -> str:
        return self.vars.get("ups.alarm", "").strip()


def status_text(flags: list[str]) -> str:
    return "、".join(FLAG_NAMES.get(f, f) for f in flags) or "未知"


def _parse_var(line: str) -> tuple[str, str] | None:
    # VAR ups battery.charge "100"
    parts = line.split(" ", 3)
    if len(parts) < 4 or parts[0] != "VAR":
        return None
    value = parts[3]
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1].replace('\\"', '"').replace("\\\\", "\\")
    return parts[2], value


async def read_ups(host: str = HOST, port: int = PORT, name: str = NAME) -> UpsReading:
    """Connect, (optionally) log in, list all variables of one UPS, disconnect."""
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), TIMEOUT)
    except ConnectionRefusedError as e:
        raise NutError(f"{host}:{port} 拒絕連線（NAS 的網路不斷電系統伺服器沒開？）") from e
    except (asyncio.TimeoutError, TimeoutError) as e:
        raise NutError(f"連到 {host}:{port} 逾時（NAS 關機或網路不通？）") from e
    except OSError as e:
        raise NutError(f"連不到 {host}:{port}：{e.strerror or e}") from e
    try:

        async def send(cmd: str) -> None:
            writer.write((cmd + "\n").encode())
            await writer.drain()

        async def line() -> str:
            try:
                raw = await asyncio.wait_for(reader.readline(), TIMEOUT)
            except (asyncio.TimeoutError, TimeoutError) as e:
                raise NutError("NUT 伺服器沒有回應") from e
            if not raw:
                raise NutError("NUT 伺服器中斷連線")
            return raw.decode(errors="replace").rstrip("\r\n")

        if USER:
            await send(f"USERNAME {USER}")
            if (r := await line()).startswith("ERR"):
                raise NutError(f"登入失敗：{r}")
            await send(f"PASSWORD {PASSWORD}")
            if (r := await line()).startswith("ERR"):
                raise NutError(f"登入失敗：{r}")

        await send(f"LIST VAR {name}")
        first = await line()
        if first.startswith("ERR"):
            hint = {"ERR ACCESS-DENIED": "（NAS 的允許清單裡沒有這台主機的 IP）",
                    "ERR UNKNOWN-UPS": f"（找不到名為 {name} 的 UPS）"}.get(first, "")
            raise NutError(first + hint)
        if not first.startswith("BEGIN LIST VAR"):
            raise NutError(f"NUT 回應看不懂：{first[:60]}")
        out: dict[str, str] = {}
        while True:
            ln = await line()
            if ln.startswith("END LIST VAR"):
                break
            if ln.startswith("ERR"):
                raise NutError(ln)
            if kv := _parse_var(ln):
                out[kv[0]] = kv[1]
        try:
            await send("LOGOUT")
        except Exception:  # noqa: BLE001
            pass
        return UpsReading(out)
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except Exception:  # noqa: BLE001
            pass
