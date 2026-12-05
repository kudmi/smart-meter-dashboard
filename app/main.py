"""智慧電表儀表板 — collector + API + static web UI in one process."""
from __future__ import annotations

import asyncio
import base64
import csv
import io
import json
import logging
import math
import os
import random
import re
import secrets
import sqlite3
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import tariff, ups
from .version import VERSION
from .sources import Reading, make_source

log = logging.getLogger("meter")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

TZ = ZoneInfo(os.getenv("TZ", "Asia/Taipei"))
DATA_DIR = Path(os.getenv("DATA_DIR", "./data"))
POLL_SECONDS = float(os.getenv("POLL_SECONDS", "5"))
RAW_RETENTION_DAYS = int(os.getenv("RAW_RETENTION_DAYS", "30"))
OFFLINE_AFTER = float(os.getenv("OFFLINE_AFTER_SECONDS", "120"))
CO2_KG_PER_KWH = float(os.getenv("CO2_KG_PER_KWH", "0.474"))  # 經濟部能源署 113 年電力排碳係數
UPS_RETENTION_DAYS = int(os.getenv("UPS_RETENTION_DAYS", "365"))
STATIC_DIR = Path(__file__).resolve().parent.parent / "static"

DEFAULT_SETTINGS = {
    "meter_name": "我的電表",
    "alert_power_w": 3000,  # 功率超過多少 W 要提醒
    "alert_minutes": 2,  # 持續幾分鐘才提醒
    "budget_nt": 0,  # 每月電費預算，0 = 不提醒
    "tariff_plan": "tiered",  # tiered | tou2 | tou3 | flat
    "flat_rate": 0,  # 固定每度單價（tariff_plan=flat 時使用）
    "holidays": tariff.DEFAULT_HOLIDAYS,  # 時間電價的離峰日（MM-DD 或 YYYY-MM-DD）
}
TEXT_SETTINGS = {"meter_name": 40, "tariff_plan": 10, "holidays": 600}

# ---------------------------------------------------------------- database

DATA_DIR.mkdir(parents=True, exist_ok=True)
db = sqlite3.connect(DATA_DIR / "meter.db", check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript(
    """
    PRAGMA journal_mode=WAL;
    CREATE TABLE IF NOT EXISTS samples (
        ts INTEGER NOT NULL, voltage REAL, current REAL, power REAL,
        pf REAL, freq REAL, energy REAL);
    CREATE INDEX IF NOT EXISTS samples_ts ON samples(ts);
    CREATE TABLE IF NOT EXISTS hourly (
        hour INTEGER PRIMARY KEY, e_first REAL, e_last REAL,
        p_sum REAL, p_max REAL, p_max_ts INTEGER, n INTEGER, v_min REAL, v_max REAL);
    CREATE TABLE IF NOT EXISTS events (
        ts INTEGER NOT NULL, kind TEXT, message TEXT);
    CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
    CREATE TABLE IF NOT EXISTS imports (key TEXT PRIMARY KEY, kwh REAL NOT NULL);
    CREATE TABLE IF NOT EXISTS ups_samples (
        ts INTEGER NOT NULL, status TEXT, charge REAL, load REAL, runtime REAL,
        input_v REAL, output_v REAL, battery_v REAL);
    CREATE INDEX IF NOT EXISTS ups_samples_ts ON ups_samples(ts);
    """
)


def get_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    for row in db.execute("SELECT key, value FROM settings WHERE key NOT LIKE '\\_%' ESCAPE '\\'"):
        s[row["key"]] = json.loads(row["value"])
    return s


def hour_start(ts: float) -> int:
    dt = datetime.fromtimestamp(ts, TZ).replace(minute=0, second=0, microsecond=0)
    return int(dt.timestamp())


def store(ts: int, r: Reading) -> None:
    db.execute(
        "INSERT INTO samples VALUES (?,?,?,?,?,?,?)",
        (ts, r.voltage, r.current, r.power, r.pf, r.freq, r.energy),
    )
    h = hour_start(ts)
    db.execute(
        """
        INSERT INTO hourly VALUES (?,?,?,?,?,?,1,?,?)
        ON CONFLICT(hour) DO UPDATE SET
          e_last=excluded.e_last,
          p_sum=p_sum+excluded.p_sum,
          p_max_ts=CASE WHEN excluded.p_max>p_max THEN excluded.p_max_ts ELSE p_max_ts END,
          p_max=MAX(p_max, excluded.p_max),
          n=n+1,
          v_min=MIN(v_min, excluded.v_min),
          v_max=MAX(v_max, excluded.v_max)
        """,
        (h, r.energy, r.energy, r.power, r.power, ts, r.voltage, r.voltage),
    )


def first_real_hour() -> int | None:
    row = db.execute("SELECT MIN(hour) AS h FROM hourly").fetchone()
    return row["h"] if row else None


def imported_hours(start: int, end: int) -> list[dict]:
    """Hand-entered daily/monthly totals (from the 智控電儀 app), spread evenly over their hours.
    They only fill time before the meter's first real reading, and a day beats its month."""
    cutoff = first_real_hour()
    stop = min(end, cutoff) if cutoff is not None else end
    if stop <= start:
        return []
    rows = {r["key"]: r["kwh"] for r in db.execute("SELECT key, kwh FROM imports")}
    if not rows:
        return []
    out: list[dict] = []
    s_date = datetime.fromtimestamp(start, TZ).date()
    e_date = datetime.fromtimestamp(stop - 1, TZ).date()
    for key, kwh in rows.items():
        if len(key) == 10:  # YYYY-MM-DD
            d = date.fromisoformat(key)
            if not (s_date <= d <= e_date):
                continue
            h0, h1 = local_midnight(d), local_midnight(d + timedelta(days=1))
            total = kwh
        else:  # YYYY-MM: what the days of that month didn't already cover
            y, m = map(int, key.split("-"))
            h0, h1 = month_bounds(y, m)
            if h1 <= start or h0 >= stop:
                continue
            days = [k for k in rows if len(k) == 10 and k.startswith(key + "-")]
            total = max(0.0, kwh - sum(rows[k] for k in days))
            skip = {local_midnight(date.fromisoformat(k)) for k in days}
        hours = [h for h in range(h0, h1, 3600) if cutoff is None or h < cutoff]
        if len(key) == 7:
            hours = [h for h in hours if local_midnight(datetime.fromtimestamp(h, TZ).date()) not in skip]
        if cutoff is not None and h0 <= cutoff < h1:
            # the period the meter started in: the app's total already includes what the meter has recorded
            real = sum(x["kwh"] for x in real_hourly_usage(cutoff, h1)
                       if len(key) == 10 or local_midnight(datetime.fromtimestamp(x["hour"], TZ).date()) not in skip)
            total = max(0.0, total - real)
        if not hours:
            continue
        per = total / len(hours)
        for h in hours:
            if start <= h < stop:
                out.append({"hour": h, "kwh": per, "avg_w": per * 1000, "max_w": None, "max_ts": None,
                            "v_min": None, "v_max": None, "imported": True})
    return out


def hourly_usage(start: int, end: int) -> list[dict]:
    """kWh used in each hour in [start, end): imported history first, then real readings."""
    out = imported_hours(start, end) + real_hourly_usage(start, end)
    out.sort(key=lambda h: h["hour"])
    return out


def real_hourly_usage(start: int, end: int) -> list[dict]:
    """kWh used in each stored hour in [start, end). Energy between two stored hours is
    credited to the later one; a drop in the counter (meter reset) restarts from e_first."""
    prev = db.execute(
        "SELECT e_last FROM hourly WHERE hour < ? ORDER BY hour DESC LIMIT 1", (start,)
    ).fetchone()
    prev_e = prev["e_last"] if prev else None
    out = []
    for row in db.execute(
        "SELECT * FROM hourly WHERE hour >= ? AND hour < ? ORDER BY hour", (start, end)
    ):
        base = prev_e if prev_e is not None and prev_e <= row["e_last"] else row["e_first"]
        out.append(
            {
                "hour": row["hour"],
                "kwh": max(0.0, row["e_last"] - base),
                "avg_w": row["p_sum"] / row["n"],
                "max_w": row["p_max"],
                "max_ts": row["p_max_ts"],
                "v_min": row["v_min"],
                "v_max": row["v_max"],
            }
        )
        prev_e = row["e_last"]
    return out


def local_midnight(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=TZ).timestamp())


def month_bounds(y: int, m: int) -> tuple[int, int]:
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return local_midnight(date(y, m, 1)), local_midnight(date(ny, nm, 1))


def kwh_between(start: int, end: int) -> float:
    return sum(h["kwh"] for h in hourly_usage(start, end))


def add_event(kind: str, message: str) -> None:
    db.execute("INSERT INTO events VALUES (?,?,?)", (int(time.time()), kind, message))
    log.info("event %s: %s", kind, message)


# ---------------------------------------------------------------- notifications


async def notify(title: str, message: str) -> None:
    """Push to ntfy and/or Telegram if configured."""
    async with httpx.AsyncClient(timeout=10) as c:
        if url := os.getenv("NTFY_URL"):
            try:
                # ntfy accepts title/tags as query params, which avoids non-ASCII headers
                await c.post(url, content=message.encode(), params={"title": title, "tags": "zap"})
            except Exception as e:  # noqa: BLE001
                log.warning("ntfy failed: %s", e)
        token, chat = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
        if token and chat:
            try:
                await c.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": chat, "text": f"⚡ {title}\n{message}"},
                )
            except Exception as e:  # noqa: BLE001
                log.warning("telegram failed: %s", e)


class Alerts:
    COOLDOWN = 30 * 60

    def __init__(self):
        self.high_since: float | None = None
        self.last_sent: dict[str, float] = {}
        self.offline_reported = False
        self.budget_month: str | None = None
        self.last_budget_check = 0.0

    async def fire(self, kind: str, title: str, msg: str) -> None:
        now = time.time()
        if now - self.last_sent.get(kind, 0) < self.COOLDOWN:
            return
        self.last_sent[kind] = now
        add_event(kind, f"{title}：{msg}")
        await notify(title, msg)

    async def on_reading(self, r: Reading) -> None:
        s = get_settings()
        now = time.time()
        if self.offline_reported:
            self.offline_reported = False
            add_event("online", "電表恢復連線")
        limit = float(s["alert_power_w"] or 0)
        if limit and r.power >= limit:
            self.high_since = self.high_since or now
            if now - self.high_since >= float(s["alert_minutes"]) * 60:
                await self.fire("high_power", "用電過高", f"目前 {r.power:.0f} W，超過設定的 {limit:.0f} W")
        else:
            self.high_since = None
        budget = float(s["budget_nt"] or 0)
        if budget and now - self.last_budget_check > 600:
            self.last_budget_check = now
            today = datetime.now(TZ).date()
            key = f"{today.year}-{today.month}"
            if self.budget_month != key:
                proj = projection(today, s)
                if proj["projected_bill"] > budget:
                    self.budget_month = key
                    await self.fire(
                        "budget",
                        "本月電費可能超過預算",
                        f"預估 NT${proj['projected_bill']:.0f}，預算 NT${budget:.0f}",
                    )

    async def on_failure(self, since: float) -> None:
        if not self.offline_reported and time.time() - since > OFFLINE_AFTER:
            self.offline_reported = True
            await self.fire("offline", "電表離線", f"已超過 {OFFLINE_AFTER / 60:.0f} 分鐘讀不到數據")


alerts = Alerts()

# ---------------------------------------------------------------- collector

state = {"last_ok": 0.0, "last_error": None}


async def collector() -> None:
    source = make_source()
    last_prune = 0.0
    while True:
        t0 = time.time()
        try:
            r = await source.read()
            if r is not None:
                store(int(t0), r)
                state["last_ok"], state["last_error"] = t0, None
                await alerts.on_reading(r)
        except Exception as e:  # noqa: BLE001
            state["last_error"] = str(e)
            log.warning("read failed: %s", e)
            await alerts.on_failure(state["last_ok"] or t0)
        if t0 - last_prune > 3600:
            db.execute("DELETE FROM samples WHERE ts < ?", (int(t0 - RAW_RETENTION_DAYS * 86400),))
            last_prune = t0
        await asyncio.sleep(max(0.5, POLL_SECONDS - (time.time() - t0)))


# ---------------------------------------------------------------- UPS (NUT)

ups_state: dict = {"last_ok": 0.0, "last_error": None, "reading": None}
UPS_OFFLINE_AFTER = max(3 * ups.POLL_SECONDS, 120.0)

# 狀態旗標出現／消失時要記錄並通知：旗標 → (事件種類, 出現時的訊息, 消失時的訊息)
UPS_WATCH = {
    "OB": ("ups_power", "停電：UPS 改用電池供電", "復電：UPS 回到市電供電"),
    "LB": ("ups_low", "UPS 電池電量低，設備即將關機", "UPS 電池電量恢復"),
    "BYPASS": ("ups_bypass", "UPS 進入旁路模式（市電直通設備，沒有經過 UPS 保護）", "UPS 離開旁路模式"),
    "ALARM": ("ups_alarm", "UPS 發出警報", "UPS 警報解除"),
    "OVER": ("ups_over", "UPS 過載", "UPS 過載解除"),
    "RB": ("ups_battery", "UPS 回報需要更換電池", "UPS 不再要求更換電池"),
    "FSD": ("ups_fsd", "UPS 發出強制關機訊號", None),
}


def store_ups(ts: int, r: ups.UpsReading) -> None:
    db.execute(
        "INSERT INTO ups_samples VALUES (?,?,?,?,?,?,?,?)",
        (ts, r.vars.get("ups.status", ""), r.charge, r.load, r.runtime,
         r.input_voltage, r.output_voltage, r.battery_voltage),
    )


def ups_detail(r: ups.UpsReading) -> str:
    bits = []
    if r.charge is not None:
        bits.append(f"電量 {r.charge:.0f}%")
    if r.load is not None:
        bits.append(f"負載 {r.load:.0f}%")
    if r.alarm:
        bits.append(f"警報內容：{r.alarm}")
    return "，".join(bits)


async def ups_event(kind: str, title: str, r: ups.UpsReading | None = None) -> None:
    detail = ups_detail(r) if r else ""
    add_event(kind, f"{title}（{detail}）" if detail else title)
    await notify(title, detail or title)


async def on_ups_reading(r: ups.UpsReading) -> None:
    """Compare status flags with the last poll (kept in the DB so a restart doesn't re-alert)."""
    row = db.execute("SELECT value FROM settings WHERE key='_ups_flags'").fetchone()
    now_flags = set(r.flags)
    changes: list[tuple[str, str]] = []  # (event kind, message)
    if row is None:  # first run ever: report anything unusual once
        if any(f in UPS_WATCH for f in r.flags):
            changes.append(("ups_status", f"UPS 目前狀態：{ups.status_text(r.flags)}"))
    else:
        before = set(json.loads(row["value"]))
        for flag, (kind, on_msg, off_msg) in UPS_WATCH.items():
            if flag in now_flags and flag not in before:
                changes.append((kind, on_msg))
            elif flag in before and flag not in now_flags and off_msg:
                changes.append((kind + "_clear", off_msg))
        # 警報內容變了（例如換成另一種警報），也記一筆
        if "ALARM" in now_flags and "ALARM" in before:
            prev = db.execute("SELECT value FROM settings WHERE key='_ups_alarm'").fetchone()
            if prev and r.alarm and json.loads(prev["value"]) != r.alarm:
                changes.append(("ups_alarm", "UPS 警報內容改變"))
    if changes:
        detail = ups_detail(r)
        for kind, msg in changes:
            add_event(kind, f"{msg}（{detail}）" if detail else msg)
        # 同一次讀取發生的變化合併成一則通知，例如「警報」和「旁路」同時出現
        title = changes[0][1] if len(changes) == 1 else "UPS 狀態改變"
        lines = [m for _, m in changes] if len(changes) > 1 else []
        await notify(title, "\n".join(lines + [f"目前：{ups.status_text(r.flags)}", detail]).strip())
    db.execute("INSERT INTO settings VALUES ('_ups_flags', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps(sorted(now_flags)),))
    db.execute("INSERT INTO settings VALUES ('_ups_alarm', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps(r.alarm),))


async def ups_collector() -> None:
    log.info("UPS 監控啟動：%s@%s:%d，每 %.0f 秒讀一次", ups.NAME, ups.HOST, ups.PORT, ups.POLL_SECONDS)
    last_prune = 0.0
    fail_since: float | None = None
    offline = False
    while True:
        t0 = time.time()
        try:
            r = await ups.read_ups()
            status = r.vars.get("ups.status", "")
            if "status_since" not in ups_state:
                # 剛啟動：從歷史資料找出目前這個狀態是從什麼時候開始的（只查一次）
                ups_state["status_since"] = db.execute(
                    "SELECT MIN(ts) AS t FROM ups_samples WHERE ts > "
                    "(SELECT COALESCE(MAX(ts), 0) FROM ups_samples WHERE status != ?)", (status,)
                ).fetchone()["t"] or int(t0)
            elif ups_state["reading"] is not None and ups_state["reading"].vars.get("ups.status", "") != status:
                ups_state["status_since"] = int(t0)
            store_ups(int(t0), r)
            ups_state.update(last_ok=t0, last_error=None, reading=r)
            fail_since = None
            if offline:
                offline = False
                await ups_event("ups_online", "UPS 恢復連線", r)
            await on_ups_reading(r)
        except Exception as e:  # noqa: BLE001
            ups_state["last_error"] = str(e) or e.__class__.__name__
            log.warning("UPS read failed: %s", ups_state["last_error"])
            fail_since = fail_since or t0
            if not offline and t0 - fail_since >= UPS_OFFLINE_AFTER:
                offline = True
                await ups_event("ups_offline", f"讀不到 UPS 狀態（{ups_state['last_error']}）")
        if t0 - last_prune > 3600:
            db.execute("DELETE FROM ups_samples WHERE ts < ?", (int(t0 - UPS_RETENTION_DAYS * 86400),))
            last_prune = t0
        await asyncio.sleep(max(1.0, ups.POLL_SECONDS - (time.time() - t0)))


def backfill_mock_history(days: int = 120) -> None:
    """Give the demo something to chart: fake hourly history ending now."""
    if os.getenv("SOURCE", "mock") != "mock" or db.execute("SELECT 1 FROM hourly LIMIT 1").fetchone():
        return
    from .sources.mock import load_profile

    now = time.time()
    start = hour_start(now - days * 86400)
    hours = list(range(start, hour_start(now), 3600))
    kwh = [load_profile(h + 1800) * random.uniform(0.85, 1.15) / 1000 for h in hours]
    e = 3648.5 - sum(kwh)
    rows = []
    for h, k in zip(hours, kwh):
        avg = k * 1000
        rows.append((h, e, e + k, avg * 720, avg * random.uniform(1.1, 1.35), h + random.randint(0, 3599), 720,
                     round(random.uniform(232, 235), 1), round(random.uniform(237, 240), 1)))
        e += k
    db.executemany("INSERT INTO hourly VALUES (?,?,?,?,?,?,?,?,?)", rows)
    log.info("mock: backfilled %d hours of history", len(rows))


def drop_mock_data_if_switched() -> None:
    """Moving from the demo (mock) to a real meter: throw away the fake history."""
    source = os.getenv("SOURCE", "mock")
    row = db.execute("SELECT value FROM settings WHERE key='_source'").fetchone()
    prev = json.loads(row["value"]) if row else None
    if prev == "mock" and source != "mock":
        db.executescript("DELETE FROM samples; DELETE FROM hourly; DELETE FROM events;")
        log.info("switched from mock to %s: cleared demo data", source)
    db.execute("INSERT INTO settings VALUES ('_source', ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (json.dumps(source),))


@asynccontextmanager
async def lifespan(app: FastAPI):
    log.info("智慧電表儀表板 v%s 啟動（SOURCE=%s）", VERSION, os.getenv("SOURCE", "mock"))
    drop_mock_data_if_switched()
    backfill_mock_history()
    tasks = [asyncio.create_task(collector())]
    if ups.ENABLED:
        tasks.append(asyncio.create_task(ups_collector()))
    yield
    for t in tasks:
        t.cancel()


app = FastAPI(title="智慧電表儀表板", version=VERSION, lifespan=lifespan)

# ---------------------------------------------------------------- optional password

PASSWORD = os.getenv("DASHBOARD_PASSWORD")


@app.middleware("http")
async def no_stale_cache(request: Request, call_next):
    """Make browsers re-check the page and its JS/CSS, so an update shows up right away."""
    resp = await call_next(request)
    if not request.url.path.startswith("/api/") and "/vendor/" not in request.url.path:
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.middleware("http")
async def basic_auth(request: Request, call_next):
    if PASSWORD:
        hdr = request.headers.get("authorization", "")
        ok = False
        if hdr.startswith("Basic "):
            try:
                _, _, pw = base64.b64decode(hdr[6:]).decode().partition(":")
                ok = secrets.compare_digest(pw, PASSWORD)
            except Exception:  # noqa: BLE001
                ok = False
        if not ok:
            return Response(status_code=401, headers={"WWW-Authenticate": 'Basic realm="meter"'})
    return await call_next(request)


# ---------------------------------------------------------------- API


def month_hours(y: int, m: int) -> list[tuple[datetime, float]]:
    """(local hour start, kWh) for every stored hour of a calendar month."""
    return [(datetime.fromtimestamp(h["hour"], TZ), h["kwh"]) for h in hourly_usage(*month_bounds(y, m))]


def projection(today: date, s: dict, plan: tariff.Plan | None = None) -> dict:
    """This month so far, and the whole month extrapolated at the same pace and time-of-day mix."""
    plan = plan or tariff.Plan.from_settings(s)
    m_start, m_end = month_bounds(today.year, today.month)
    now = time.time()
    hours = month_hours(today.year, today.month)
    factor = (m_end - m_start) / max(now - m_start, 3600)
    so_far = plan.bill(hours, today.month)
    proj = plan.bill([(dt, k * factor) for dt, k in hours], today.month)
    now_dt = datetime.now(TZ)
    return {
        "month_kwh": so_far["kwh"],
        "month_bill": so_far["total"],
        "month_bill_detail": so_far,
        "projected_kwh": proj["kwh"],
        "projected_bill": proj["total"],
        "marginal_rate": plan.rate_now(now_dt, so_far["kwh"]),
        "current_period": tariff.PERIOD_NAMES[plan.period(now_dt)],
    }


@app.get("/api/live")
def live():
    row = db.execute("SELECT * FROM samples ORDER BY ts DESC LIMIT 1").fetchone()
    if not row:
        return {"online": False, "reading": None, "error": state["last_error"]}
    age = time.time() - row["ts"]
    return {"online": age < OFFLINE_AFTER, "age": age, "reading": dict(row), "error": state["last_error"]}


@app.get("/api/recent")
def recent(minutes: int = 60):
    minutes = max(1, min(minutes, 60 * 24 * 7))
    since = int(time.time() - minutes * 60)
    rows = db.execute(
        "SELECT ts, power, voltage, current FROM samples WHERE ts >= ? ORDER BY ts", (since,)
    ).fetchall()
    step = max(1, math.ceil(len(rows) / 400))
    pts = []
    for i in range(0, len(rows), step):
        chunk = rows[i : i + step]
        pts.append(
            {
                "ts": chunk[-1]["ts"],
                "power": sum(r["power"] for r in chunk) / len(chunk),
                "voltage": sum(r["voltage"] for r in chunk) / len(chunk),
                "current": sum(r["current"] for r in chunk) / len(chunk),
            }
        )
    return {"points": pts}


def parse_date(s: str | None) -> date:
    if not s:
        return datetime.now(TZ).date()
    try:
        return date.fromisoformat(s)
    except ValueError as e:
        raise HTTPException(400, "date 格式應為 YYYY-MM-DD") from e


def usage_buckets(period: str, d: date) -> dict:
    if period == "day":
        start = local_midnight(d)
        end = local_midnight(d + timedelta(days=1))
        hours = {h["hour"]: h for h in hourly_usage(start, end)}
        plan = tariff.Plan.from_settings(get_settings())
        buckets = []
        for i in range(24):
            dt = datetime(d.year, d.month, d.day, i, tzinfo=TZ)
            x = hours.get(int(dt.timestamp()))
            p = plan.period(dt)
            buckets.append({"label": f"{i:02d}:00", "kwh": x["kwh"] if x else None,
                            "max_w": x["max_w"] if x else None,
                            "period": p if plan.kind.startswith("tou") else None,
                            "period_name": tariff.PERIOD_NAMES[p]})
        prev_start, prev_end = local_midnight(d - timedelta(days=1)), start
    elif period == "month":
        start, end = month_bounds(d.year, d.month)
        per_day: dict[date, float] = {}
        for h in hourly_usage(start, end):
            k = datetime.fromtimestamp(h["hour"], TZ).date()
            per_day[k] = per_day.get(k, 0) + h["kwh"]
        n_days = (datetime.fromtimestamp(end, TZ).date() - datetime.fromtimestamp(start, TZ).date()).days
        buckets = []
        for i in range(n_days):
            k = date(d.year, d.month, 1) + timedelta(days=i)
            buckets.append({"label": f"{k.month}/{k.day}", "kwh": per_day.get(k)})
        py, pm = (d.year - 1, 12) if d.month == 1 else (d.year, d.month - 1)
        prev_start, prev_end = month_bounds(py, pm)
    elif period == "year":
        start, end = local_midnight(date(d.year, 1, 1)), local_midnight(date(d.year + 1, 1, 1))
        per_m: dict[int, float] = {}
        for h in hourly_usage(start, end):
            m = datetime.fromtimestamp(h["hour"], TZ).month
            per_m[m] = per_m.get(m, 0) + h["kwh"]
        plan = tariff.Plan.from_settings(get_settings())
        buckets = [{"label": f"{m}月", "kwh": per_m.get(m),
                    "bill": plan.bill(month_hours(d.year, m), m)["total"] if m in per_m else None}
                   for m in range(1, 13)]
        prev_start, prev_end = local_midnight(date(d.year - 1, 1, 1)), start
    else:
        raise HTTPException(400, "period 應為 day / month / year")
    total = sum(b["kwh"] or 0 for b in buckets)
    now = time.time()
    partial = start <= now < end
    if partial:  # compare like with like: previous period up to the same point (rounded up to the hour)
        prev_end = min(prev_end, prev_start + (hour_start(now) + 3600 - start))
    return {"partial": partial,"period": period, "date": d.isoformat(), "buckets": buckets, "total": total,
            "previous_total": kwh_between(prev_start, prev_end)}


@app.get("/api/usage")
def usage(period: str = "day", date: str | None = None):  # noqa: A002
    return usage_buckets(period, parse_date(date))


@app.get("/api/summary")
def summary():
    s = get_settings()
    today = datetime.now(TZ).date()
    t0 = local_midnight(today)
    y0 = local_midnight(today - timedelta(days=1))
    now = time.time()
    today_h = hourly_usage(t0, t0 + 86400)
    today_kwh = sum(h["kwh"] for h in today_h)
    # yesterday up to the same time of day, for a fair comparison
    yday_same = kwh_between(y0, hour_start(now - 86400) + 3600)
    peak = max((h for h in today_h if h["max_w"] is not None), key=lambda h: h["max_w"], default=None)
    week = real_hourly_usage(int(now - 7 * 86400), int(now))
    base_load = min((h["avg_w"] for h in week), default=None)
    py, pm = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    last_month_kwh = kwh_between(*month_bounds(py, pm))
    plan = tariff.Plan.from_settings(s)
    proj = projection(today, s, plan)
    # 同樣的用電，換成其他方案大概要付多少（本月預估、上個月實際）
    last_hours = month_hours(py, pm)
    compare = []
    for kind in ("tiered", "tou2", "tou3"):
        alt = tariff.Plan.from_settings(s, kind)
        compare.append({"kind": kind, "name": alt.name,
                        "projected_bill": projection(today, s, alt)["projected_bill"],
                        "last_month_bill": alt.bill(last_hours, pm)["total"] if last_hours else None})
    return {
        "today_kwh": today_kwh,
        "yesterday_same_time_kwh": yday_same,
        "yesterday_kwh": kwh_between(y0, t0),
        "peak_today": {"w": peak["max_w"], "ts": peak["max_ts"]} if peak else None,
        "base_load_w": base_load,
        "last_month_kwh": last_month_kwh,
        "last_month_bill": plan.bill(last_hours, pm)["total"],
        **proj,
        "summer": tariff.is_summer(today.month),
        "plan": {"kind": plan.kind, "name": plan.name},
        "rate_table": plan.rate_table(today.month),
        "compare": compare,
        "co2_month_kg": proj["month_kwh"] * CO2_KG_PER_KWH,
        "budget_nt": s["budget_nt"],
        "meter_name": s["meter_name"],
    }


@app.get("/api/events")
def events(limit: int = 30):
    return [dict(r) for r in db.execute("SELECT * FROM events ORDER BY ts DESC, rowid DESC LIMIT ?", (min(limit, 200),))]


@app.get("/api/ups/live")
def ups_live():
    if not ups.ENABLED:
        return {"enabled": False}
    r: ups.UpsReading | None = ups_state["reading"]
    last_ok = ups_state["last_ok"]
    out = {
        "enabled": True,
        "online": bool(r) and time.time() - last_ok < UPS_OFFLINE_AFTER,
        "ts": int(last_ok) if last_ok else None,
        "error": ups_state["last_error"],
        "source": f"{ups.NAME}@{ups.HOST}",
    }
    if r is None:
        return out
    out.update(
        status=r.vars.get("ups.status", ""),
        flags=r.flags,
        status_text=ups.status_text(r.flags),
        status_since=ups_state.get("status_since"),
        on_battery="OB" in r.flags,
        charge=r.charge,
        load=r.load,
        runtime=r.runtime,
        input_voltage=r.input_voltage,
        output_voltage=r.output_voltage,
        battery_voltage=r.battery_voltage,
        alarm=r.alarm,
        model=" ".join(x for x in (r.vars.get("device.mfr") or r.vars.get("ups.mfr"),
                                   r.vars.get("device.model") or r.vars.get("ups.model")) if x).strip(),
        nominal_power=r.num("ups.realpower.nominal") or r.num("ups.power.nominal"),
    )
    return out


@app.get("/api/ups/recent")
def ups_recent(minutes: int = 1440):
    minutes = max(5, min(minutes, 60 * 24 * 90))
    since = int(time.time() - minutes * 60)
    rows = db.execute(
        "SELECT ts, status, charge, load, input_v FROM ups_samples WHERE ts >= ? ORDER BY ts", (since,)
    ).fetchall()
    step = max(1, math.ceil(len(rows) / 400))

    def avg(chunk, key):
        vals = [r[key] for r in chunk if r[key] is not None]
        return sum(vals) / len(vals) if vals else None

    pts = []
    for i in range(0, len(rows), step):
        chunk = rows[i : i + step]
        pts.append({
            "ts": chunk[-1]["ts"],
            "charge": avg(chunk, "charge"),
            "load": avg(chunk, "load"),
            "input_v": avg(chunk, "input_v"),
            # 這段時間只要有一筆在用電池，就標出來
            "on_battery": any("OB" in (r["status"] or "").split() for r in chunk),
        })
    return {"points": pts}


@app.get("/api/settings")
def read_settings():
    return {**get_settings(), "version": VERSION, "plans": tariff.PLANS, "notify": {"ntfy": bool(os.getenv("NTFY_URL")),
                                         "telegram": bool(os.getenv("TELEGRAM_BOT_TOKEN"))},
            "source": os.getenv("SOURCE", "mock"), "link": data_link(), "ups": ups.ENABLED}


@app.put("/api/settings")
async def write_settings(request: Request):
    body = await request.json()
    for k, v in body.items():
        if k not in DEFAULT_SETTINGS:
            continue
        if k == "tariff_plan":
            if v not in tariff.PLANS:
                raise HTTPException(400, "tariff_plan 不正確")
        elif k in TEXT_SETTINGS:
            v = str(v)[: TEXT_SETTINGS[k]]
        else:
            try:
                v = float(v)
            except (TypeError, ValueError) as e:
                raise HTTPException(400, f"{k} 必須是數字") from e
            if v < 0:
                raise HTTPException(400, f"{k} 不能是負數")
        db.execute("INSERT INTO settings VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                   (k, json.dumps(v)))
    return read_settings()


@app.post("/api/test-notify")
async def test_notify():
    await notify("測試通知", "智慧電表儀表板的通知設定正常 ✅")
    return {"ok": True}


@app.get("/api/export.csv")
def export_csv(start: str | None = None, end: str | None = None):
    d1 = parse_date(start) if start else datetime.now(TZ).date() - timedelta(days=30)
    d2 = parse_date(end) if end else datetime.now(TZ).date()
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["時間", "用電(kWh)", "平均功率(W)", "最高功率(W)", "最低電壓(V)", "最高電壓(V)", "來源"])
    for h in hourly_usage(local_midnight(d1), local_midnight(d2 + timedelta(days=1))):
        imp = h.get("imported")
        w.writerow([datetime.fromtimestamp(h["hour"], TZ).strftime("%Y-%m-%d %H:%M"), f"{h['kwh']:.3f}",
                    f"{h['avg_w']:.0f}", "" if imp else f"{h['max_w']:.0f}", h["v_min"] or "", h["v_max"] or "",
                    "手動匯入（平均分攤）" if imp else "電表"])
    return Response("﻿" + buf.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="meter_{d1}_{d2}.csv"'})


@app.get("/api/debug/mqtt")
def debug_mqtt():
    """Last raw MQTT messages, to check the field mapping."""
    from .sources.mqtt import RECENT

    return {"latest_parsed": state.get("last_error"), "messages": list(RECENT)}


IMPORT_LINE = re.compile(r"^\s*(\d{4})[-/.年](\d{1,2})(?:[-/.月](\d{1,2})日?)?月?[\s,，:：=\t]+([\d.]+)\s*(?:kwh|度)?\s*$", re.I)


@app.get("/api/imports")
def list_imports():
    cutoff = first_real_hour()
    rows = [dict(r) for r in db.execute("SELECT key, kwh FROM imports ORDER BY key")]
    return {"items": rows, "total_kwh": sum(r["kwh"] for r in rows),
            "real_data_from": datetime.fromtimestamp(cutoff, TZ).strftime("%Y-%m-%d %H:%M") if cutoff else None}


@app.post("/api/imports")
async def add_imports(request: Request):
    """Body: {"text": "2026-11 730.5\n2026-12-01 24.3"} — one month or day per line."""
    body = await request.json()
    added, errors = [], []
    for n, line in enumerate(str(body.get("text", "")).splitlines(), 1):
        if not line.strip():
            continue
        m = IMPORT_LINE.match(line)
        try:
            if not m:
                raise ValueError
            y, mo, d, kwh = int(m[1]), int(m[2]), m[3], float(m[4])
            key = date(y, mo, int(d)).isoformat() if d else f"{date(y, mo, 1):%Y-%m}"
            if not 0 <= kwh < 100000:
                raise ValueError
        except ValueError:
            errors.append(f"第 {n} 行看不懂：{line.strip()[:40]}")
            continue
        db.execute("INSERT INTO imports VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET kwh=excluded.kwh", (key, kwh))
        added.append(key)
    return {"added": len(added), "errors": errors, **list_imports()}


@app.delete("/api/imports/{key}")
def delete_import(key: str):
    db.execute("DELETE FROM imports WHERE key = ?", (key,))
    return list_imports()


def data_link() -> str:
    """畫面頁尾顯示的資料路徑：本機 MQTT 或廠商雲端。"""
    src = os.getenv("SOURCE", "mock")
    if src != "wzxh":
        return src
    host = os.getenv("WZXH_HOST", "broker1.wzxh.tech").strip()
    return f"雲端 {host}" if host.endswith("wzxh.tech") else f"本機 MQTT {host}"


@app.get("/api/version")
def version():
    return {"version": VERSION, "source": os.getenv("SOURCE", "mock")}


@app.get("/healthz")
def healthz():
    return JSONResponse({"ok": True, "version": VERSION, "last_ok": state["last_ok"]})


app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
