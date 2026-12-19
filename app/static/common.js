/* Helpers shared by the Dashboard and Strategies pages (classic script: these become globals
 * used by strategy_guide.js and position_chart.js). */
const $ = s => document.querySelector(s);
const keyBox = $("#apikey");
if (keyBox) {
  keyBox.value = localStorage.getItem("apiKey") || "";
  keyBox.addEventListener("change", () => { localStorage.setItem("apiKey", keyBox.value); window.onApiKeyChange?.(); });
}
let strategies = [];

async function api(path, opts = {}) {
  const r = await fetch(path, { ...opts, headers: { "Content-Type": "application/json", "X-API-Key": keyBox?.value || "", ...(opts.headers || {}) } });
  const body = await r.json().catch(() => ({ detail: `Server error ${r.status} ${r.statusText}` }));
  if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body));
  return body;
}
function el(tag, attrs = {}, ...kids) {
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
  for (const k of kids) e.append(k instanceof Node ? k : String(k ?? ""));
  return e;
}
function table(t, headers, rows) {
  t.replaceChildren(el("tr", {}, ...headers.map(h => el("th", {}, h))), ...rows);
}
const money = v => (v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const signCls = v => v > 0 ? "pos" : v < 0 ? "neg" : "";

function formData(form) {
  const d = {};
  for (const [k, v] of new FormData(form)) {
    if (k === "params") d[k] = JSON.parse(v || "{}");
    else if (v === "") d[k] = null;
    else if (v === "true" || v === "false") d[k] = v === "true";
    else if (form.elements[k].type === "number") d[k] = Number(v);
    else d[k] = v;
  }
  return d;
}

/** "07:00-20:00" (UTC trading hours) -> "12:30-01:30 IST (next day)". India Standard Time = UTC+5:30, no daylight saving. */
function istHours(spec) {
  const m = /^\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*$/.exec(spec || "");
  if (!m) return "";
  const conv = (h, mi) => { const t = (+h * 60 + +mi + 330) % 1440; return { s: `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`, t }; };
  const a = conv(m[1], m[2]), b = conv(m[3], m[4]);
  return `${a.s}-${b.s} IST${b.t <= a.t ? " (ends next day)" : ""}`;
}
/** Short SL / TP / trailing text for a bot, in pips or in $ (stop_mode "money"). */
function stopsText(b) {
  const n = v => +Number(v).toFixed(2);
  if (b.stop_mode === "atr")
    return `SL ${n(b.sl_atr)}×ATR(${b.atr_period || 14}) / TP ${b.rr ? "1:" + n(b.rr) : "–"}` +
      (b.breakeven_r ? ` / BE +${n(b.breakeven_r)}R` : "") +
      ` / trail ${b.trail_atr && b.trail_start_r != null ? n(b.trail_atr) + "×ATR from +" + n(b.trail_start_r) + "R" : "–"}`;
  if (b.trail_atr) {
    const base = stopsText({ ...b, trail_atr: null, trail_pips: null, trail_start_money: null });
    return base.replace(/ \/ trail (–|– pips)$/, "") + ` / trail ${n(b.trail_atr)}×ATR from +${n(b.trail_atr_start ?? 1)} ATR`;
  }
  if (b.stop_mode === "money")
    return `SL $${n(b.sl_money)} / TP ${b.tp_money ? "$" + n(b.tp_money) : "–"} / trail ` +
      (b.trail_start_money ? `from +$${n(b.trail_start_money)} (lock $${n(b.trail_lock_money || 0)}, step $${n(b.trail_step_money || 0)})` : "–");
  return `SL ${b.sl_pips} / TP ${b.tp_pips ?? "–"} / trail ${b.trail_pips ?? "–"} pips`;
}

/** Form values with the $ stops converted to pip fields (same rule as the server's resolve_stops), so pip-based
 *  previews work for both modes. q = /api/quote result (pip_value_per_lot); lots = the trade's lot size. */
function pipStops(d, q, lots) {
  if (!d || d.stop_mode !== "money" || !q) return d;
  const perPip = (q.pip_value_per_lot || 0) * (lots ?? d.lots ?? 0);
  if (!(perPip > 0)) return d;
  const p = m => Math.round(m / perPip * 100) / 100, st = d.trail_start_money;
  return { ...d, sl_pips: p(d.sl_money || 0), tp_pips: d.tp_money ? p(d.tp_money) : null,
           trail_pips: st ? p(st - (d.trail_lock_money || 0)) : null, trail_activation_pips: st ? p(st) : 0,
           trail_step_pips: st ? p(d.trail_step_money || 0) : 0, risk_percent: null };
}

/** Timeframe tips for a symbol: the strategy's own tips for it if any (broker suffixes still match), else its general ones. */
function tfAdvice(s, symbol) {
  const sym = String(symbol || "").trim().toUpperCase();
  for (const [k, v] of Object.entries(s?.tf_advice_by_symbol || {}))
    if (sym.startsWith(k.toUpperCase())) return { tf: v.tf || {}, source: v.source || "", symbol: k };
  return { tf: s?.tf_advice || {}, source: s?.tf_advice_source || "", symbol: null };
}

/** Form values with ATR stops (stop_mode "atr") converted to pip fields at an ATR of atrP pips (same rule as the
 *  server's atr_stops): SL = sl_atr x ATR, TP = rr x SL, trailing trail_atr x ATR starting at trail_start_r x SL. */
function atrStops(d, atrP) {
  if (!d || d.stop_mode !== "atr" || !(atrP > 0)) return d;
  const sl = (d.sl_atr || 1.5) * atrP, trail = d.trail_atr && d.trail_start_r != null;
  return { ...d, sl_pips: +sl.toFixed(1), tp_pips: d.rr ? +(d.rr * sl).toFixed(1) : null,
           trail_pips: trail ? +(d.trail_atr * atrP).toFixed(1) : null, trail_activation_pips: trail ? +(d.trail_start_r * sl).toFixed(1) : 0,
           trail_step_pips: trail ? +(0.1 * atrP).toFixed(1) : 0, atr_pips_now: atrP };
}

/** Broker badge, balance and equity in the header. Returns the status object. */
async function refreshHeader() {
  try {
    const st = await api("/api/status");
    $("#broker").textContent = st.broker.toUpperCase() + (st.halted ? " · HALTED" : "");
    $("#broker").className = "badge " + (st.halted ? "halt" : "on");
    $("#balance").textContent = money(st.account.balance) + " " + st.account.currency;
    $("#equity").textContent = money(st.account.equity);
    return st;
  } catch (e) {
    const pending = window.FB_ME && window.FB_ME.status !== "active";
    $("#broker").textContent = pending ? "Awaiting approval" : "Error: " + e.message;
    $("#broker").className = "badge halt";
    $("#broker").title = e.message;
    throw e;
  }
}

async function loadStrategies() {
  strategies = await api("/api/strategies");
  return strategies;
}
