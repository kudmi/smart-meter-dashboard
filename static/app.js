"use strict";

const APP_VERSION = "1.4.0"; // 要和 app/version.py 一致

const $ = (id) => document.getElementById(id);
const api = (path, opts) =>
  fetch(path, opts).then((r) => {
    if (!r.ok) throw new Error(`${r.status}`);
    return r.json();
  });
const fmt = (v, d = 1) => (v == null || Number.isNaN(v) ? "--" : Number(v).toLocaleString("zh-TW", { minimumFractionDigits: d, maximumFractionDigits: d }));
const pad = (n) => String(n).padStart(2, "0");
const isoDate = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const hhmm = (ts) => { const d = new Date(ts * 1000); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
const css = (name) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(name).trim();

/* ---------------- theme ---------------- */
const savedTheme = localStorage.getItem("theme");
if (savedTheme) document.documentElement.dataset.theme = savedTheme;
$("themeBtn").onclick = () => {
  const dark = css("color-scheme") === "dark";
  const next = dark ? "light" : "dark";
  document.documentElement.dataset.theme = next;
  localStorage.setItem("theme", next);
  restyleCharts();
};

/* ---------------- live ---------------- */
let lastPower = null;
async function refreshLive() {
  try {
    const j = await api("api/live");
    const r = j.reading;
    $("dot").className = "dot " + (j.online ? "ok" : "bad");
    $("statusText").textContent = j.online
      ? `在線・${r ? hhmm(r.ts) : ""} 更新`
      : r ? `離線・最後資料 ${new Date(r.ts * 1000).toLocaleString("zh-TW")}` : "尚無資料";
    if (!r) return;
    $("power").textContent = fmt(r.power, 1);
    $("voltage").textContent = fmt(r.voltage, 1);
    $("current").textContent = fmt(r.current, 2);
    $("pf").textContent = fmt(r.pf, 2);
    $("freq").textContent = fmt(r.freq, 1);
    $("energy").textContent = fmt(r.energy, 2);
    const perHour = (r.power / 1000) * (summaryCache?.marginal_rate ?? 0);
    $("powerSub").textContent = summaryCache ? `照這個功率，每小時約 NT$${perHour.toFixed(1)}` : " ";
    lastPower = r.power;
  } catch {
    $("dot").className = "dot bad";
    $("statusText").textContent = "連不到儀表板伺服器";
  }
}

/* ---------------- summary ---------------- */
let summaryCache = null;
function cmp(now, before, unit = "kWh") {
  if (!before) return " ";
  const pct = ((now - before) / before) * 100;
  const cls = pct > 0 ? "up" : "down";
  const arrow = pct > 0 ? "▲" : "▼";
  return `<span class="${cls}">${arrow} ${Math.abs(pct).toFixed(0)}%</span>`;
}
async function refreshSummary() {
  const s = await api("api/summary");
  summaryCache = s;
  $("meterName").textContent = s.meter_name;
  document.title = `${s.meter_name}・智慧電表`;
  $("todayKwh").textContent = fmt(s.today_kwh, 2);
  $("todayCmp").innerHTML = s.yesterday_same_time_kwh ? `${cmp(s.today_kwh, s.yesterday_same_time_kwh)} 比昨天同時段` : " ";
  $("monthKwh").textContent = fmt(s.month_kwh, 1);
  $("monthCmp").textContent = s.last_month_kwh ? `上月共 ${fmt(s.last_month_kwh, 0)} kWh` : " ";
  $("monthBill").textContent = fmt(s.month_bill, 0);
  const kind = s.plan.kind;
  $("rateSub").textContent = kind === "flat" ? `固定每度 NT$${s.marginal_rate}`
    : kind === "tiered" ? `目前級距每度 NT$${s.marginal_rate}`
    : `現在${s.current_period}・每度 NT$${s.marginal_rate.toFixed(2)}`;
  $("projBill").textContent = fmt(s.projected_bill, 0);
  $("projSub").textContent = `預估全月 ${fmt(s.projected_kwh, 0)} kWh`;
  if (s.budget_nt > 0) {
    $("budgetWrap").hidden = false;
    const p = Math.min(100, (s.projected_bill / s.budget_nt) * 100);
    $("budgetFill").style.width = p + "%";
    $("budgetFill").className = s.projected_bill > s.budget_nt ? "over" : "";
    $("budgetText").textContent = `預算 NT$${fmt(s.budget_nt, 0)}・${s.projected_bill > s.budget_nt ? "可能超出" : "在預算內"}`;
  } else $("budgetWrap").hidden = true;
  $("peakW").textContent = s.peak_today ? fmt(s.peak_today.w, 0) : "--";
  $("peakAt").textContent = s.peak_today ? `發生在 ${hhmm(s.peak_today.ts)}` : " ";
  $("baseW").textContent = s.base_load_w != null ? fmt(s.base_load_w, 0) : "--";
  $("baseSub").textContent = s.base_load_w != null ? `一年約 NT$${fmt((s.base_load_w / 1000) * 8760 * s.marginal_rate, 0)} 的常時用電` : " ";
  $("co2").textContent = fmt(s.co2_month_kg, 1);
  $("seasonTag").textContent = s.summer ? "夏月" : "非夏月";
  renderRateTable(s);
  renderCompare(s);
}

/* ---------------- rate plan ---------------- */
const PERIOD_VAR = { off: "--p-off", semi: "--p-semi", peak: "--p-peak" };
function renderRateTable(s) {
  const rt = s.rate_table, t = $("tierTable");
  $("planName").textContent = s.plan.name;
  $("periodNow").hidden = !s.plan.kind.startsWith("tou");
  if (rt.kind === "tiered") {
    t.innerHTML = `<tr><th>每月度數</th><th class="num">每度（元）</th></tr>` +
      rt.tiers.map((x) => {
        const cur = (s.month_kwh > x.from || x.from === 0) && (x.to == null || s.month_kwh <= x.to);
        return `<tr class="${cur ? "current" : ""}"><td>${x.to == null ? `${x.from + 1} 度以上` : `${x.from === 0 ? 0 : x.from + 1}–${x.to} 度`}</td><td class="num">${x.rate.toFixed(2)}</td></tr>`;
      }).join("");
    $("planNote").textContent = "住宅用非時間電價，2026/4/1 起。電費依本月度數估算，實際以台電帳單為準（多數家庭兩個月一期，級距會加倍）。";
  } else if (rt.kind === "flat") {
    t.innerHTML = `<tr><th>計價</th><th class="num">每度（元）</th></tr><tr class="current"><td>固定單價</td><td class="num">${rt.rate.toFixed(2)}</td></tr>`;
    $("planNote").textContent = "依設定的固定單價計算，不分時段與級距。";
  } else {
    $("periodNow").innerHTML = `<span class="muted">現在是</span><b>${s.current_period}</b><span class="muted">每度 NT$${s.marginal_rate.toFixed(2)}</span>`;
    t.innerHTML = `<tr><th>時段</th><th>平日時間</th><th class="num">每度（元）</th></tr>` +
      rt.periods.map((p) => `<tr class="${p.name === s.current_period ? "current" : ""}"><td><span class="swatch" style="background:var(${PERIOD_VAR[p.period]})"></span>${p.name}</td><td>${p.hours.join("<br>")}</td><td class="num">${p.rate.toFixed(2)}</td></tr>`).join("");
    $("planNote").textContent = `基本電費每月 NT$${rt.basic}；週六、週日與離峰日全天離峰；每月超過 ${rt.surcharge.over} 度的部分每度加收 NT$${rt.surcharge.rate}。2025/10/1 起費率，2026 年未調整。`;
  }
}
function renderCompare(s) {
  const rows = s.compare;
  const best = Math.min(...rows.map((r) => r.projected_bill));
  const hasLast = rows.some((r) => r.last_month_bill != null);
  $("compareTable").innerHTML = `<tr><th>方案</th><th class="num">本月預估</th>${hasLast ? `<th class="num">上個月</th>` : ""}</tr>` +
    rows.map((r) => `<tr class="${r.projected_bill === best ? "best" : ""} ${r.kind === s.plan.kind ? "mine" : ""}"><td>${r.name.replace("簡易型時間電價－", "時間電價 ")}${r.kind === s.plan.kind ? "（目前）" : ""}</td><td class="num">NT$${fmt(r.projected_bill, 0)}</td>${hasLast ? `<td class="num">${r.last_month_bill != null ? "NT$" + fmt(r.last_month_bill, 0) : "--"}</td>` : ""}</tr>`).join("");
}

/* ---------------- UPS ---------------- */
let upsEnabled = false;
let upsMinutes = 1440;
const UPS_BAD = ["OB", "LB", "OVER", "FSD", "OFF"];
const UPS_WARN = ["BYPASS", "ALARM", "RB", "CAL", "TEST"];
function duration(sec) {
  if (sec == null) return "--";
  sec = Math.max(0, Math.round(sec));
  const d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
  if (d) return `${d} 天 ${h} 時`;
  if (h) return `${h} 時 ${m} 分`;
  return `${m} 分`;
}
async function refreshUps() {
  if (!upsEnabled) return;
  try {
    const u = await api("api/ups/live");
    if (!u.enabled) { $("upsCard").hidden = true; return; }
    const flags = u.flags ?? [];
    const level = !u.online ? "bad" : flags.some((f) => UPS_BAD.includes(f)) ? "bad" : flags.some((f) => UPS_WARN.includes(f)) ? "warn" : "ok";
    $("upsDot").className = "dot " + level;
    $("upsStatusText").textContent = !u.online
      ? (u.ts ? "讀不到 UPS" : "連線中…")
      : u.status_text;
    $("upsSince").textContent = !u.online
      ? (u.error ? u.error : "")
      : u.status_since ? `已持續 ${duration(Date.now() / 1000 - u.status_since)}` : "";
    const alarmBits = [];
    if (u.online && flags.includes("BYPASS")) alarmBits.push("UPS 在旁路模式：市電直接送到設備，停電時可能無法及時切到電池。請檢查 UPS 面板是否有錯誤代碼，或是否開了 ECO 模式。");
    if (u.online && u.alarm) alarmBits.push(`UPS 警報內容：${u.alarm.replace(/</g, "&lt;")}`);
    if (u.online && flags.includes("OB")) alarmBits.push("目前停電中，UPS 正在用電池供電。");
    if (u.online && flags.includes("RB")) alarmBits.push("UPS 回報電池需要更換。");
    $("upsAlarm").hidden = !alarmBits.length;
    $("upsAlarm").innerHTML = alarmBits.join("<br>");
    $("upsModel").hidden = !u.model;
    $("upsModel").textContent = u.model ?? "";
    $("upsCharge").textContent = fmt(u.charge, 0);
    $("upsLoad").textContent = fmt(u.load, 0);
    $("upsLoadSub").textContent = u.load != null && u.nominal_power ? `約 ${fmt((u.load / 100) * u.nominal_power, 0)} W` : " ";
    $("upsRuntime").textContent = duration(u.runtime);
    $("upsInV").textContent = fmt(u.input_voltage, 1);
    $("upsOutV").textContent = fmt(u.output_voltage, 1);
  } catch {
    $("upsDot").className = "dot bad";
    $("upsStatusText").textContent = "連不到儀表板伺服器";
    $("upsSince").textContent = "";
  }
}
async function refreshUpsChart() {
  if (!upsEnabled || !upsChart) return;
  const { points } = await api(`api/ups/recent?minutes=${upsMinutes}`);
  const label = (ts) => {
    const d = new Date(ts * 1000);
    return upsMinutes > 1440 ? `${d.getMonth() + 1}/${d.getDate()} ${pad(d.getHours())}:00` : hhmm(ts);
  };
  upsChart.data.labels = points.map((p) => label(p.ts));
  upsChart.data.datasets[0].data = points.map((p) => p.charge);
  upsChart.data.datasets[1].data = points.map((p) => p.load);
  upsChart.data.datasets[2].data = points.map((p) => (p.on_battery ? 100 : null));
  upsChart.update();
}

/* ---------------- events ---------------- */
const ICON = {
  high_power: "⚡", budget: "💰", offline: "📴", online: "✅",
  ups_power: "🔋", ups_low: "🪫", ups_bypass: "↪️", ups_alarm: "⚠️", ups_over: "🔥",
  ups_battery: "🔧", ups_fsd: "⛔", ups_offline: "📴", ups_online: "✅", ups_status: "ℹ️",
};
const eventIcon = (kind) => ICON[kind] ?? (kind.endsWith("_clear") ? (kind === "ups_power_clear" ? "🔌" : "✅") : "•");
async function refreshEvents() {
  const ev = await api("api/events");
  $("events").innerHTML = ev.length
    ? ev.map((e) => `<li><span class="ico">${eventIcon(e.kind)}</span><time>${new Date(e.ts * 1000).toLocaleString("zh-TW", { month: "numeric", day: "numeric", hour: "2-digit", minute: "2-digit" })}</time><span>${e.message.replace(/</g, "&lt;")}</span></li>`).join("")
    : `<li class="muted">還沒有提醒</li>`;
}

/* ---------------- charts ---------------- */
let liveChart, usageChart, upsChart;
let liveMinutes = 60;
let period = "day";
let curDate = new Date();

function baseOptions(unit) {
  return {
    responsive: true,
    maintainAspectRatio: false,
    animation: false,
    interaction: { mode: "index", intersect: false },
    plugins: {
      legend: { display: false },
      tooltip: {
        backgroundColor: css("--surface-1"), titleColor: css("--text-primary"), bodyColor: css("--text-primary"),
        borderColor: css("--border"), borderWidth: 1, padding: 10, displayColors: false,
        callbacks: {
          label: (c) => (c.parsed.y == null ? "無資料" : `${fmt(c.parsed.y, unit === "W" ? 0 : 2)} ${unit}`),
          afterLabel: (c) => c.chart.$periods?.[c.dataIndex] ?? "",
        },
      },
    },
    scales: {
      x: { grid: { display: false }, ticks: { color: css("--text-secondary"), maxRotation: 0, autoSkipPadding: 12 }, border: { color: css("--border") } },
      y: { beginAtZero: true, grid: { color: css("--grid") }, ticks: { color: css("--text-secondary") }, border: { display: false },
           title: { display: true, text: unit, color: css("--text-secondary") } },
    },
  };
}

function makeCharts() {
  liveChart = new Chart($("liveChart"), {
    type: "line",
    data: { labels: [], datasets: [{ data: [], borderColor: css("--series-1"), backgroundColor: css("--series-1-soft"), fill: true, borderWidth: 2, pointRadius: 0, pointHoverRadius: 5, tension: 0.25 }] },
    options: baseOptions("W"),
  });
  usageChart = new Chart($("usageChart"), {
    type: "bar",
    data: { labels: [], datasets: [{ data: [], backgroundColor: css("--series-1"), borderRadius: { topLeft: 4, topRight: 4 }, borderSkipped: "bottom", categoryPercentage: 0.85, barPercentage: 0.9 }] },
    options: baseOptions("kWh"),
  });
  if (upsEnabled) makeUpsChart();
}

function makeUpsChart() {
  const opt = baseOptions("%");
  opt.scales.y.max = 100;
  opt.plugins.legend = { display: true, position: "bottom", labels: { color: css("--text-secondary"), boxWidth: 12, boxHeight: 12 } };
  opt.plugins.tooltip.displayColors = true;
  opt.plugins.tooltip.callbacks = {
    label: (c) => (c.datasetIndex === 2 ? (c.parsed.y ? "這段時間曾用電池供電" : null) : `${c.dataset.label} ${c.parsed.y == null ? "無資料" : fmt(c.parsed.y, 0) + " %"}`),
  };
  opt.plugins.tooltip.filter = (c) => c.datasetIndex !== 2 || c.parsed.y != null;
  upsChart = new Chart($("upsChart"), {
    data: {
      labels: [],
      datasets: [
        { type: "line", label: "電池電量", data: [], borderColor: css("--good"), backgroundColor: css("--good"), borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.2, spanGaps: false },
        { type: "line", label: "負載", data: [], borderColor: css("--series-1"), backgroundColor: css("--series-1-soft"), fill: true, borderWidth: 2, pointRadius: 0, pointHoverRadius: 4, tension: 0.2 },
        { type: "bar", label: "用電池供電", data: [], backgroundColor: "rgba(208, 59, 60, 0.18)", barPercentage: 1, categoryPercentage: 1 },
      ],
    },
    options: opt,
  });
}

function restyleCharts() {
  if (!liveChart) return;
  liveChart.destroy(); usageChart.destroy(); upsChart?.destroy(); upsChart = null;
  makeCharts();
  refreshLiveChart(); refreshUsage(); refreshUpsChart();
}

async function refreshLiveChart() {
  const { points } = await api(`api/recent?minutes=${liveMinutes}`);
  liveChart.data.labels = points.map((p) => hhmm(p.ts));
  liveChart.data.datasets[0].data = points.map((p) => p.power);
  liveChart.update();
}

async function refreshUsage() {
  const u = await api(`api/usage?period=${period}&date=${isoDate(curDate)}`);
  usageChart.data.labels = u.buckets.map((b) => b.label);
  usageChart.data.datasets[0].data = u.buckets.map((b) => b.kwh);
  const tou = period === "day" && u.buckets.some((b) => b.period);
  usageChart.data.datasets[0].backgroundColor = tou ? u.buckets.map((b) => css(PERIOD_VAR[b.period])) : css("--series-1");
  usageChart.$periods = tou ? u.buckets.map((b) => b.period_name) : null;
  usageChart.update();
  $("periodLegend").hidden = !tou;
  if (tou) {
    const seen = [...new Map(u.buckets.map((b) => [b.period, b.period_name])).entries()];
    const order = ["off", "semi", "peak"];
    seen.sort((a, b) => order.indexOf(a[0]) - order.indexOf(b[0]));
    $("periodLegend").innerHTML = seen.map(([p, n]) => `<span><span class="swatch" style="background:var(${PERIOD_VAR[p]})"></span>${n}</span>`).join("");
  }
  const name = { day: "昨天", month: "上個月", year: "去年" }[period];
  const diff = u.previous_total ? ` <span class="sub">${cmp(u.total, u.previous_total)} 比${name}${u.partial ? "同期" : ""}</span>` : "";
  $("usageTotal").innerHTML = `合計 <b>${fmt(u.total, 2)}</b> kWh${diff}`;
  const head = period === "year" ? `<tr><th>月份</th><th class="num">kWh</th><th class="num">估算電費</th></tr>` : `<tr><th>${period === "day" ? "時段" : "日期"}</th><th class="num">kWh</th></tr>`;
  $("usageTable").innerHTML = head + u.buckets.filter((b) => b.kwh != null).map((b) =>
    `<tr><td>${b.label}</td><td class="num">${fmt(b.kwh, 2)}</td>${period === "year" ? `<td class="num">NT$${fmt(b.bill, 0)}</td>` : ""}</tr>`).join("");
  $("datePick").value = isoDate(curDate);
}

function shift(dir) {
  const d = new Date(curDate);
  if (period === "day") d.setDate(d.getDate() + dir);
  else if (period === "month") { d.setDate(1); d.setMonth(d.getMonth() + dir); }
  else d.setFullYear(d.getFullYear() + dir);
  curDate = d;
  refreshUsage();
}

function bindSeg(id, attr, onPick) {
  $(id).addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (!b) return;
    [...$(id).children].forEach((x) => x.classList.toggle("on", x === b));
    onPick(b.dataset[attr]);
  });
}
bindSeg("rangeSeg", "min", (v) => { liveMinutes = +v; refreshLiveChart(); });
bindSeg("upsRangeSeg", "min", (v) => { upsMinutes = +v; refreshUpsChart(); });
bindSeg("periodSeg", "p", (v) => { period = v; refreshUsage(); });
$("prevBtn").onclick = () => shift(-1);
$("nextBtn").onclick = () => shift(1);
$("datePick").onchange = (e) => { if (e.target.value) { curDate = new Date(e.target.value + "T12:00"); refreshUsage(); } };

/* ---------------- settings ---------------- */
async function openSettings() {
  const s = await api("api/settings");
  const f = $("settingsForm");
  for (const k of ["meter_name", "alert_power_w", "alert_minutes", "budget_nt", "flat_rate", "tariff_plan", "holidays"]) f.elements[k].value = s[k];
  syncPlanFields();
  const ch = [s.notify.ntfy && "ntfy", s.notify.telegram && "Telegram"].filter(Boolean);
  $("notifyState").textContent = ch.length ? `手機通知管道：${ch.join("、")}` : "尚未設定手機通知（在 NAS 的 .env 填 NTFY_URL 或 Telegram），提醒仍會記在「提醒紀錄」。";
  $("settingsDlg").showModal();
}
$("settingsBtn").onclick = openSettings;
function syncPlanFields() {
  const v = $("planSelect").value;
  $("flatRow").hidden = v !== "flat";
  $("holidayRow").hidden = !v.startsWith("tou");
}
$("planSelect").onchange = syncPlanFields;
$("settingsForm").addEventListener("submit", async (e) => {
  if (e.submitter?.value !== "default") return;
  e.preventDefault();
  const f = new FormData(e.target);
  if (f.get("tariff_plan") === "flat" && !(+f.get("flat_rate") > 0)) {
    $("notifyState").textContent = "選固定單價時，請填每度多少錢。";
    return;
  }
  try {
    await api("api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(Object.fromEntries(f)) });
    $("settingsDlg").close();
    refreshSummary(); refreshUsage();
  } catch (err) { $("notifyState").textContent = "儲存失敗：" + err.message; }
});
$("testNotify").onclick = async () => {
  await api("api/test-notify", { method: "POST" });
  $("notifyState").textContent = "已送出測試通知，看看手機有沒有收到。";
};

/* ---------------- import history ---------------- */
function renderImports(j) {
  $("importInfo").textContent = j.items.length
    ? `共 ${j.items.length} 筆（同一個月同時有月和日的資料時，日的優先，月份扣掉日的度數後再分攤）。` + (j.real_data_from ? `電表實際讀數從 ${j.real_data_from} 開始，匯入的資料只用在這之前。` : "")
    : "還沒有匯入資料。";
  $("importList").innerHTML = j.items.map((x) =>
    `<li><span>${x.key.length === 7 ? x.key.replace("-", " 年 ") + " 月" : x.key}</span><span>${fmt(x.kwh, 2)} kWh <button type="button" data-key="${x.key}">刪除</button></span></li>`).join("");
}
$("importBtn").onclick = async () => {
  $("importMsg").textContent = "";
  renderImports(await api("api/imports"));
  $("importDlg").showModal();
};
$("importList").addEventListener("click", async (e) => {
  const k = e.target.dataset?.key;
  if (!k) return;
  renderImports(await api(`api/imports/${encodeURIComponent(k)}`, { method: "DELETE" }));
  refreshAfterImport();
});
$("importForm").addEventListener("submit", async (e) => {
  if (e.submitter?.value !== "default") return;
  e.preventDefault();
  const j = await api("api/imports", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ text: $("importText").value }) });
  renderImports(j);
  $("importMsg").innerHTML = `已匯入 ${j.added} 筆。` + (j.errors.length ? `<br>${j.errors.map((x) => x.replace(/</g, "&lt;")).join("<br>")}` : "");
  if (j.added) { $("importText").value = ""; refreshAfterImport(); }
});
function refreshAfterImport() { refreshSummary(); refreshUsage(); }

/* ---------------- boot ---------------- */
async function boot() {
  const settings = await api("api/settings").catch(() => null);
  upsEnabled = !!settings?.ups;
  $("upsCard").hidden = !upsEnabled;
  Promise.resolve(settings).then((s) => {
    if (!s) return;
    $("demoBanner").hidden = s.source !== "mock";
    const server = s.version || "1.0.0";
    $("verText").textContent = server === APP_VERSION ? `v${APP_VERSION}` : `網頁 v${APP_VERSION}・伺服器 v${server}`;
    if (s.link) $("verText").textContent += `・資料來源：${s.link}`;
    if (server !== APP_VERSION) {
      $("updateBanner").hidden = false;
      $("updateBanner").innerHTML = `網頁（v${APP_VERSION}）和伺服器（v${server}）版本不一致：請確認 NAS 上的 <b>app</b> 資料夾也已更新，並重新啟動專案。`;
    }
  }).catch(() => {});
  makeCharts();
  await refreshSummary().catch(() => {});
  refreshLive(); refreshLiveChart(); refreshUsage(); refreshEvents();
  refreshUps(); refreshUpsChart();
  setInterval(refreshUps, 15000);
  setInterval(refreshUpsChart, 60000);
  setInterval(refreshLive, 3000);
  setInterval(refreshLiveChart, 15000);
  setInterval(() => { refreshSummary(); refreshEvents(); }, 60000);
  setInterval(() => { if (isoDate(curDate) === isoDate(new Date())) refreshUsage(); }, 5 * 60000);
}
if (window.Chart) boot(); else window.addEventListener("load", boot);
