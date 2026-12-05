"""台電住宅電價：累進費率、簡易型時間電價（二段式／三段式）、固定單價。

費率來源（2026 年仍適用）：
- 累進費率：2026-03-27 電價審議結果，2026-04-01 起（TVBS 整理）。
- 簡易型時間電價：2025-10-01 起，2026 年 4 月、10 月審議皆未調整（de-power、電費喵整理）。
  基本電費每月 75 元；每月超過 2000 度的部分每度加收 1.04 元；
  週六、週日及離峰日全天離峰。
夏月：6/1–9/30。實際以台電公告與帳單為準。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime

PLANS = {
    "tiered": "累進費率（一般住家）",
    "tou2": "簡易型時間電價－二段式",
    "tou3": "簡易型時間電價－三段式",
    "flat": "固定每度單價",
}
SUMMER_MONTHS = {6, 7, 8, 9}
PERIOD_NAMES = {"peak": "尖峰", "semi": "半尖峰", "off": "離峰", "tier": "累進", "flat": "固定"}

# ---- 累進：(月用電上限, 非夏月, 夏月)
TIERS = [
    (120, 1.78, 1.78),
    (330, 2.26, 2.55),
    (500, 3.13, 3.80),
    (700, 4.24, 5.14),
    (1000, 5.27, 6.44),
    (float("inf"), 7.03, 8.86),
]

# ---- 簡易型時間電價
TOU_BASIC_FEE = 75.0
TOU_SURCHARGE_OVER = 2000
TOU_SURCHARGE_RATE = 1.04
TOU_RATES = {  # plan -> season -> period -> NT$/kWh
    "tou2": {"summer": {"peak": 5.16, "off": 2.06}, "nonsummer": {"peak": 4.93, "off": 1.99}},
    "tou3": {"summer": {"peak": 7.13, "semi": 4.69, "off": 2.06}, "nonsummer": {"semi": 4.48, "off": 1.99}},
}


def _hours(spec: list[tuple[str, list[int]]]) -> list[str]:
    """[(period, [hours...])] -> period name for each hour 0..23"""
    out = [""] * 24
    for p, hs in spec:
        for h in hs:
            out[h] = p
    assert all(out), "every hour needs a period"
    return out


_R = lambda a, b: list(range(a, b))  # noqa: E731
# 平日各小時屬於哪個時段
TOU_HOURS = {
    "tou2": {
        "summer": _hours([("peak", _R(9, 24)), ("off", _R(0, 9))]),
        "nonsummer": _hours([("peak", _R(6, 11) + _R(14, 24)), ("off", _R(0, 6) + _R(11, 14))]),
    },
    "tou3": {
        "summer": _hours([("peak", _R(16, 22)), ("semi", _R(9, 16) + [22, 23]), ("off", _R(0, 9))]),
        "nonsummer": _hours([("semi", _R(6, 11) + _R(14, 24)), ("off", _R(0, 6) + _R(11, 14))]),
    },
}
# 固定日期的國定假日（離峰日）。農曆節日每年日期不同，請在設定頁自行加入（YYYY-MM-DD）。
DEFAULT_HOLIDAYS = "01-01, 02-28, 04-04, 04-05, 05-01, 10-10"


def is_summer(month: int) -> bool:
    return month in SUMMER_MONTHS


def season(month: int) -> str:
    return "summer" if is_summer(month) else "nonsummer"


def parse_holidays(text: str | None) -> set[str]:
    """'01-01, 2027-02-05' -> {'01-01', '2027-02-05'}"""
    out = set()
    for part in str(text or "").replace("，", ",").replace("、", ",").replace("\n", ",").split(","):
        p = part.strip().replace("/", "-")
        if len(p) in (5, 10):
            out.add(p)
    return out


def is_offpeak_day(d: date, holidays: set[str]) -> bool:
    return d.weekday() >= 5 or d.strftime("%m-%d") in holidays or d.isoformat() in holidays


@dataclass
class Plan:
    kind: str = "tiered"
    flat_rate: float = 0.0
    holidays: set[str] = field(default_factory=set)

    @classmethod
    def from_settings(cls, s: dict, kind: str | None = None) -> "Plan":
        kind = kind or s.get("tariff_plan") or "tiered"
        if kind not in PLANS:
            kind = "tiered"
        return cls(kind, float(s.get("flat_rate") or 0), parse_holidays(s.get("holidays")))

    @property
    def name(self) -> str:
        return PLANS[self.kind]

    def period(self, dt: datetime) -> str:
        if self.kind in ("tiered", "flat"):
            return "tier" if self.kind == "tiered" else "flat"
        if is_offpeak_day(dt.date(), self.holidays):
            return "off"
        return TOU_HOURS[self.kind][season(dt.month)][dt.hour]

    def rate_now(self, dt: datetime, month_kwh: float) -> float:
        """NT$ for the next kWh used right now."""
        if self.kind == "flat":
            return self.flat_rate
        if self.kind == "tiered":
            col = 2 if is_summer(dt.month) else 1
            return next(t[col] for t in TIERS if month_kwh < t[0])
        r = TOU_RATES[self.kind][season(dt.month)][self.period(dt)]
        return r + (TOU_SURCHARGE_RATE if month_kwh >= TOU_SURCHARGE_OVER else 0)

    def bill(self, hours: list[tuple[datetime, float]], month: int) -> dict:
        """Bill for one calendar month from (hour start, kWh) pairs."""
        total_kwh = sum(k for _, k in hours)
        if self.kind == "tiered":
            col = 2 if is_summer(month) else 1
            energy, lower = 0.0, 0.0
            for t in TIERS:
                if total_kwh <= lower:
                    break
                energy += (min(total_kwh, t[0]) - lower) * t[col]
                lower = t[0]
            return {"total": round(energy), "energy": energy, "basic": 0.0, "surcharge": 0.0,
                    "kwh": total_kwh, "by_period": {"tier": total_kwh}}
        if self.kind == "flat":
            e = total_kwh * self.flat_rate
            return {"total": round(e), "energy": e, "basic": 0.0, "surcharge": 0.0,
                    "kwh": total_kwh, "by_period": {"flat": total_kwh}}
        energy, by_period = 0.0, {}
        for dt, k in hours:
            p = self.period(dt)
            by_period[p] = by_period.get(p, 0) + k
            energy += k * TOU_RATES[self.kind][season(dt.month)][p]
        surcharge = max(0.0, total_kwh - TOU_SURCHARGE_OVER) * TOU_SURCHARGE_RATE
        basic = TOU_BASIC_FEE if hours else 0.0
        return {"total": round(basic + energy + surcharge), "energy": energy, "basic": basic,
                "surcharge": surcharge, "kwh": total_kwh, "by_period": by_period}

    def rate_table(self, month: int) -> dict:
        """What the UI shows for this plan in this month."""
        sea = season(month)
        if self.kind == "tiered":
            col = 2 if sea == "summer" else 1
            rows, lower = [], 0
            for t in TIERS:
                rows.append({"from": lower, "to": None if t[0] == float("inf") else t[0], "rate": t[col]})
                lower = t[0]
            return {"kind": "tiered", "tiers": rows}
        if self.kind == "flat":
            return {"kind": "flat", "rate": self.flat_rate}
        hours = TOU_HOURS[self.kind][sea]
        spans: list[dict] = []
        for h, p in enumerate(hours):
            if spans and spans[-1]["period"] == p and spans[-1]["to"] == h:
                spans[-1]["to"] = h + 1
            else:
                spans.append({"period": p, "from": h, "to": h + 1})
        periods = [{"period": p, "name": PERIOD_NAMES[p], "rate": r,
                    "hours": [f"{x['from']:02d}:00–{x['to']:02d}:00" for x in spans if x["period"] == p]}
                   for p, r in TOU_RATES[self.kind][sea].items()]
        return {"kind": self.kind, "periods": periods, "basic": TOU_BASIC_FEE,
                "surcharge": {"over": TOU_SURCHARGE_OVER, "rate": TOU_SURCHARGE_RATE},
                "weekday_hours": hours}
