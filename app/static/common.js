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
