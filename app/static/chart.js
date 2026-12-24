/* Market chart page: candles for any symbol and timeframe, live price, a time-range slider, and on the right a
 * volume profile (visible range) and the broker's order book. Highlights liquidity pools and sweeps, absorption,
 * exhaustion and order-book liquidity walls. Plain canvas, no libraries. Uses common.js's api() and el(). */
(() => {
  const $ = s => document.querySelector(s);
  const C = { up: "#1a7f37", down: "#cf222e", grid: "#eef1f4", axis: "#656d76", text: "#1f2328", line: "#d0d7de",
              cross: "#8c959f", abs: "#bf8700", exh: "#8250df", liq: "#0969da", ssl: "#bf3989", swept: "#8c959f",
              bid: "#1a7f37", ask: "#cf222e", poc: "#0969da", va: "rgba(9,105,218,.07)", colBg: "#f6f8fa" };
  const TFS = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];
  const Z = { sup: "#1a7f37", res: "#cf222e", dem: "#0a7f8c", sply: "#bc4c00" };
  const LAYERS = [["liq", "Buyside / sellside liquidity", C.liq], ["sr", "Support / resistance", Z.sup], ["sd", "Demand / supply", Z.dem],
                  ["abs", "Absorption", C.abs], ["exh", "Exhaustion", C.exh],
                  ["walls", "Liquidity walls", C.ask], ["prof", "Volume profile", "#6e7781"], ["book", "Order book", C.bid],
                  ["delta", "Delta (buy / sell)", "#8250df"], ["foot", "Footprint (zoom in)", "#0a7f8c"],
                  ["lpool", "Liquidity pools", "#0550ae"], ["lswing", "Liquidity swings", "#9a6700"], ["lvoid", "Liquidity voids", "#6e7781"],
                  ["ldp", "Liquidity delta profile", "#1b7c83"], ["lsweep", "Liquidity sweeps", C.down]];
  const OFF_BY_DEFAULT = new Set(["lpool", "lswing", "lvoid", "ldp", "lsweep"]);
  const SWEEP_MODES = { both: "wicks + retests", wick: "wicks only", retest: "breakout + retest only" };
  const AX = 74, TOP = 22, VOL_H = 96, TIME_H = 22, GAP = 6, MIN_N = 4, FP_MIN_BW = 54, CVD_H = 130, POLL_MS = 2000, IND_H = 64;
  const NEWS_COL = { High: "#cf222e", Medium: "#bf8700", Low: "#0969da", Holiday: "#8c959f" };
  const NEWS_RANK = { High: 3, Medium: 2, Low: 1, Holiday: 0 };
  const TF_SEC = { M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400 };
  const W_AVG = 20;                                        // bars in the volume / range averages

  const get = k => localStorage.getItem("mk." + k);
  const put = (k, v) => localStorage.setItem("mk." + k, v);
  const qs = new URLSearchParams(location.search);
  let sym = (qs.get("symbol") || get("symbol") || "XAUUSD").trim();
  let tf = qs.get("tf") || get("tf") || "M15";
  if (!TFS.includes(tf)) tf = "M15";
  let nbars = [300, 1000, 2000, 5000].includes(+get("nbars")) ? +get("nbars") : 1000;
  const on = Object.fromEntries(LAYERS.map(([k]) => [k, OFF_BY_DEFAULT.has(k) ? get("layer." + k) === "1" : get("layer." + k) !== "0"]));
  let sweepMode = SWEEP_MODES[get("sweepMode")] ? get("sweepMode") : "both";
  // liquidity tool settings: [key, label, default, min, max, help]
  const LQ_SET = [["pool", "Pools: swing length", 3, 1, 50, "candles each side of a swing that seeds a pool"],
    ["poolHits", "Pools: touches needed", 2, 2, 10, "wick contacts before a wick area counts as a pool"],
    ["poolGap", "Pools: candles between touches", 3, 1, 50, "touches closer together than this count once"],
    ["swing", "Swings: swing length", 14, 2, 100, "candles each side of a liquidity swing"],
    ["ldp", "Delta profile: swing length", 10, 2, 100, "candles each side of a swing that seeds a BSL / SSL zone"],
    ["ldpCap", "Delta profile: zone capacity", 5, 1, 50, "average candles of volume a zone absorbs before health reaches 0%"],
    ["sweep", "Sweeps: swing length", 5, 1, 50, "candles each side of the swing a sweep takes out"],
    ["sweepBars", "Sweeps: max candles", 50, 5, 500, "how long a breakout waits for its retest, and how far a sweep box extends"]];
  const LQ = Object.fromEntries(LQ_SET.map(([k, , d]) => [k, d]));
  try { const sv = JSON.parse(get("lq") || "{}");
    LQ_SET.forEach(([k, , , lo, hi]) => { const x = Math.round(+sv[k]); if (x >= lo && x <= hi) LQ[k] = x; }); } catch { }

  // strategy applied to the chart: its lines (EMA, SMA, levels, ...) and BUY / SELL signals with SL / TP
  const OV_COLS = ["#1f4fd8", "#d4a017", "#8250df", "#0a7f8c", "#bf3989", "#57606a", "#fb8500"];
  let strat = qs.get("strategy") ?? get("strategy") ?? "", strategies = [];
  let SD = null, sKey = "", sSeq = 0, sErr = "";

  let D = null, B = null, A = null, seq = 0, timer = null, mouse = null, drag = null, navDrag = null, raf = 0;
  let pinned = true, lastEvSig = "", lastErr = "";
  const view = { s: 0, n: 150 };
  const len = () => (B ? B.t.length : 0);

  // ------------------------------------------------------------------ controls
  $("#symbol").value = sym;
  $("#nbars").value = String(nbars);
  $("#tfs").replaceChildren(...TFS.map(t => el("button", { type: "button", "data-tf": t, class: t === tf ? "on" : "",
    title: `${t} candles`, onclick: () => { tf = t; put("tf", t); markTf(); load(true); } }, t)));
  const markTf = () => document.querySelectorAll("#tfs button").forEach(b => b.classList.toggle("on", b.dataset.tf === tf));
  $("#layers").replaceChildren(...LAYERS.map(([k, label, col]) => {
    const box = el("input", { type: "checkbox", onchange: e => { on[k] = e.target.checked; put("layer." + k, on[k] ? "1" : "0");
      lastEvSig = ""; if ((k === "delta" || k === "ldp") && needFlow()) loadFlow(); if (k === "foot") FP.key = ""; draw(); renderEvents(); } });
    box.checked = on[k];
    return el("label", { class: "chip", title: "Show / hide " + label.toLowerCase() }, box, el("i", { style: "background:" + col }), label);
  }), (() => { const sel = el("select", { title: "Which liquidity sweeps to mark", "aria-label": "Liquidity sweep type",
      onchange: e => { sweepMode = e.target.value; put("sweepMode", sweepMode); lastEvSig = ""; draw(); renderEvents(); } },
      ...Object.entries(SWEEP_MODES).map(([k, t]) => el("option", { value: k }, "Sweeps: " + t)));
    sel.value = sweepMode; return el("label", { class: "chip" }, sel); })(), lqPanel());
  $("#nbars").onchange = e => { nbars = +e.target.value; put("nbars", nbars); load(true); };
  $("#strat").onchange = e => { strat = e.target.value; put("strategy", strat); SD = null; sKey = ""; sErr = "";
    history.replaceState(null, "", url()); loadStrategy(); };
  api("/api/strategies").then(list => {
    strategies = list || [];
    $("#strat").append(...strategies.map(s => el("option", { value: s.name, title: s.description }, s.name)));
    if (strat && !strategies.some(s => s.name === strat)) strat = "";
    $("#strat").value = strat;
    loadStrategy();
  }).catch(() => {});
  const url = () => `/chart?symbol=${encodeURIComponent(sym)}&tf=${tf}` + (strat ? `&strategy=${encodeURIComponent(strat)}` : "");

  // strategy overlay: fetched again only when the symbol, timeframe, history or the newest candle changes
  async function loadStrategy() {
    if (!strat || !B || !len()) { if (!strat) { SD = null; sErr = ""; } renderStrat(); draw(); renderEvents(); return; }
    const key = `${sym}|${tf}|${nbars}|${strat}|${B.t[len() - 1]}`;
    if (key === sKey) return;
    sKey = key;
    const my = ++sSeq;
    try {
      const d = await api(`/api/market/${encodeURIComponent(sym)}/strategy?strategy=${encodeURIComponent(strat)}&timeframe=${tf}&bars=${nbars}`);
      if (my !== sSeq) return;
      d.at = new Map(d.t.map((t, k) => [t, k]));
      SD = d; sErr = "";
    } catch (e) {
      if (my !== sSeq) return;
      SD = null; sErr = e.message; sKey = "";
    }
    lastEvSig = "";
    renderStrat(); draw(); renderEvents();
  }
  const sIdx = t => { const m = new Map(); B.t.forEach((x, i) => m.set(x, i)); return m; };
  let barIdx = { k: "", m: null };
  const idxOf = t => { const k = `${len()}|${B.t[0]}|${B.t[len() - 1]}`; if (barIdx.k !== k) barIdx = { k, m: sIdx() }; return barIdx.m.get(t); };
  const sigs = () => (SD ? SD.signals.map(s => ({ ...s, i: idxOf(s.t) })).filter(s => s.i != null) : []);

  function renderStrat() {
    const box = $("#stratBox");
    if (!strat) { box.hidden = true; return; }
    box.hidden = false;
    box.classList.toggle("err", !!sErr);
    if (sErr) { box.replaceChildren(`${strat}: ${sErr}`); return; }
    if (!SD) { box.replaceChildren(`Loading ${strat}…`); return; }
    const all = sigs(), e = view.s + view.n, vis = all.filter(s => s.i >= view.s && s.i < e);
    const nb = vis.filter(s => s.side === "buy").length;
    box.replaceChildren(
      el("div", { class: "sb-head" }, `Strategy: ${SD.strategy}`,
        ...Object.keys(SD.overlays).map((k, j) => el("span", {}, el("i", { style: "background:" + OV_COLS[j % OV_COLS.length] }), k)),
        el("span", {}, `${vis.length} signals in view (${nb} buy, ${vis.length - nb} sell)`),
        SD.sets_own_stops ? el("span", {}, "dashed lines = the signal's SL (red) and TP (green)") : "",
        SD.map ? el("span", {}, "right of the last candle: price map and two hypothetical paths") : "",
        el("a", { href: `/strategies?s=${encodeURIComponent(SD.strategy)}` }, "Strategy details →")),
      el("ul", {}, ...(SD.state || []).map(t => el("li", {}, t)),
        SD.map?.note ? el("li", {}, SD.map.note) : "",
        el("li", {}, "A signal is decided on the close of the marked candle; a bot would enter at the next candle's open.")));
  }
  $("#symForm").onsubmit = e => {
    e.preventDefault();
    const v = $("#symbol").value.trim();
    if (!/^[A-Za-z0-9._#+\-]{1,32}$/.test(v)) { msg("Enter a valid symbol, e.g. EURUSD", true); return; }
    sym = v; put("symbol", sym); load(true);
  };

  // ------------------------------------------------------------------ order flow: buy / sell volume per candle
  // Crypto: real taker buy / sell volume from Binance. Others: estimated from tick volume by where the candle
  // closed in its range (close at the high = all buying, at the low = all selling).
  let FLOW = null, flowKey = "", flowT = 0, flowSeq = 0;
  async function loadFlow() {
    if (!B || !len()) return;
    const key = `${sym}|${tf}|${nbars}`;
    if (key === flowKey && Date.now() - flowT < 15000) return;
    flowKey = key; flowT = Date.now();
    const my = ++flowSeq;
    let d = null;
    try { d = await api(`/api/market/${encodeURIComponent(sym)}/flow?timeframe=${tf}&bars=${nbars}`); } catch { d = null; }
    if (my !== flowSeq) return;
    FLOW = d && d.source ? { real: true, source: d.source, t: d.t, buy: d.buy, sell: d.sell } : { real: false };
    flowCache = { key: "" };
    draw();
  }
  let flowCache = { key: "" };
  function flowAt(i) {
    if (!B || i == null || i < 0 || i >= len()) return null;
    if (!FLOW?.real) {
      const v = B.v[i], r = B.h[i] - B.l[i], f = r > 0 ? (B.c[i] - B.l[i]) / r : .5;
      return { buy: v * f, sell: v * (1 - f), real: false };
    }
    const k = `${len()}|${B.t[0]}|${B.t[len() - 1]}|${FLOW.t.length}|${FLOW.t[FLOW.t.length - 1]}|${FLOW.buy[FLOW.buy.length - 1]}`;
    if (flowCache.key !== k) {                                // sum Binance klines into the chart's candles
      const n = len(), buy = new Array(n).fill(null), sell = new Array(n).fill(null), step = TF_SEC[tf];
      let i0 = 0;
      FLOW.t.forEach((t, j) => {
        while (i0 + 1 < n && B.t[i0 + 1] <= t) i0++;
        if (t < B.t[i0] || t >= B.t[i0] + step) return;
        buy[i0] = (buy[i0] || 0) + FLOW.buy[j]; sell[i0] = (sell[i0] || 0) + FLOW.sell[j];
      });
      flowCache = { key: k, buy, sell };
    }
    return flowCache.buy[i] == null ? null : { buy: flowCache.buy[i], sell: flowCache.sell[i], real: true };
  }
  // ------------------------------------------------------------------ footprint: buy / sell volume by price inside each candle
  // Shown once the candles are wide enough (zoomed in). Crypto: Binance 1-second / 1-minute taker volume.
  // Forex and gold: MT5 ticks, buy when the bid ticked up, sell when it ticked down (an estimate).
  const FP = { key: "", t0: 0, data: null, seq: 0, timer: null, err: "" };
  function wantFoot(start, end) {
    const key = `${sym}|${tf}|${start}|${end}`, forming = end > B.t[len() - 1];
    if (key === FP.key && !(forming && Date.now() - FP.t0 > 5000)) return;
    clearTimeout(FP.timer);
    FP.timer = setTimeout(async () => {                       // wait until scrolling / zooming stops
      FP.key = key; FP.t0 = Date.now();
      const my = ++FP.seq;
      let d = null;
      try { d = await api(`/api/market/${encodeURIComponent(sym)}/footprint?timeframe=${tf}&start=${start}&end=${end}`); }
      catch (e) { d = { source: null, error: e.message }; }
      if (my !== FP.seq) return;
      FP.data = d && d.source ? d : null; FP.err = d?.source ? "" : (d?.error || "no data");
      draw();
    }, key === FP.key ? 0 : 250);
  }
  // one candle's footprint in rows of `step`: {k0, buy[], sell[]} where row j covers (k0 + j) * step .. + step
  function footRows(i, step) {
    const d = FP.data, t0 = B.t[i], t1 = t0 + TF_SEC[tf];
    if (!d || !d.t.length) return null;
    let a = 0, b = d.t.length;
    while (a < b) { const m = (a + b) >> 1; d.t[m] < t0 ? a = m + 1 : b = m; }
    let z = a; while (z < d.t.length && d.t[z] < t1) z++;
    if (z === a) return null;
    const shift = d.real ? B.c[i] - d.c[z - 1] : 0;          // Binance prices moved onto the broker's quote
    const rows = new Map();
    const add = (k, bu, se) => { const r = rows.get(k) || [0, 0]; r[0] += bu; r[1] += se; rows.set(k, r); };
    for (let j = a; j < z; j++) {
      const lo = d.l[j] + shift, hi = d.h[j] + shift, k0 = Math.floor(lo / step), k1 = Math.floor(hi / step);
      if (k0 === k1 || hi <= lo) { add(Math.floor((lo + hi) / 2 / step), d.buy[j], d.sell[j]); continue; }
      for (let k = k0; k <= k1; k++) {
        const ov = Math.min(hi, (k + 1) * step) - Math.max(lo, k * step);
        if (ov > 0) add(k, d.buy[j] * ov / (hi - lo), d.sell[j] * ov / (hi - lo));
      }
    }
    return rows;
  }
  const fx = x => x >= 1000 ? Math.round(x).toLocaleString("en-US") : x >= 10 ? x.toFixed(1) : x >= 1 ? x.toFixed(2) : x > 0 ? x.toPrecision(3) : "0";
  const fq = x => x >= 1e4 ? fmtVol(x) : x >= 100 ? String(Math.round(x)) : x >= 10 ? x.toFixed(1).replace(/\.0$/, "") : x >= 1 ? x.toFixed(1).replace(/\.0$/, "") : x >= .01 ? x.toFixed(2) : x > 0 ? "<0.01" : "0";
  let fpHits = [], lsHits = [];

  // buy and sell volume per price row over candles s..e, each candle's volume spread over its high-low range
  function deltaProfile(s, e, rows) {
    let lo = Infinity, hi = -Infinity;
    for (let i = s; i < e; i++) { if (B.l[i] < lo) lo = B.l[i]; if (B.h[i] > hi) hi = B.h[i]; }
    if (!(hi > lo)) return null;
    const step = (hi - lo) / rows, buy = new Array(rows).fill(0), sell = new Array(rows).fill(0);
    let totBuy = 0, totSell = 0;
    for (let i = s; i < e; i++) {
      const f = flowAt(i);
      if (!f) continue;
      totBuy += f.buy; totSell += f.sell;
      const L = B.l[i], H = B.h[i];
      if (H <= L) { const k = Math.min(rows - 1, Math.floor((B.c[i] - lo) / step)); buy[k] += f.buy; sell[k] += f.sell; continue; }
      const b0 = Math.max(0, Math.floor((L - lo) / step)), b1 = Math.min(rows - 1, Math.floor((H - lo) / step));
      for (let k = b0; k <= b1; k++) {
        const ov = Math.min(H, lo + (k + 1) * step) - Math.max(L, lo + k * step);
        if (ov > 0) { buy[k] += f.buy * ov / (H - L); sell[k] += f.sell * ov / (H - L); }
      }
    }
    const maxAbs = Math.max(1e-9, ...buy.map((b, k) => Math.abs(b - sell[k])));
    return { lo, hi, step, rows, buy, sell, maxAbs, totBuy, totSell };
  }

  function lqPanel() {
    const save = () => { put("lq", JSON.stringify(LQ)); lastEvSig = ""; draw(); renderEvents(); };
    const inputs = LQ_SET.map(([k, label, d, lo, hi, help]) => {
      const inp = el("input", { type: "number", min: lo, max: hi, step: 1, value: LQ[k], title: `${help} (${lo}–${hi}, default ${d})`,
        "aria-label": label,
        onchange: e => { const x = Math.round(+e.target.value);
          LQ[k] = x >= lo && x <= hi ? x : d; e.target.value = LQ[k]; save(); } });
      return el("label", { title: `${help} (default ${d})` }, label, inp);
    });
    const reset = el("button", { type: "button", class: "btn", style: "margin-top:6px",
      onclick: () => { LQ_SET.forEach(([k, , d], j) => { LQ[k] = d; inputs[j].querySelector("input").value = d; }); save(); } }, "Reset to defaults");
    const box = el("details", { class: "lq-set" },
      el("summary", { title: "Lengths and thresholds of the liquidity tools" }, "⚙ Liquidity settings"),
      el("div", { class: "lq-pop" },
        ...inputs, reset, el("div", { class: "muted", style: "margin-top:6px;font-size:11px" },
          "Swing length = candles on each side of the high / low. Bigger = fewer, longer-term levels; a swing is only confirmed that many candles later.")));
    document.addEventListener("click", e => { if (box.open && !box.contains(e.target)) box.open = false; });
    return box;
  }

  // ------------------------------------------------------------------ liquidity suite (LuxAlgo-style tools, written from their public descriptions)
  // Liquidity pools: wick areas price keeps coming back to. Liquidity swings: swing areas with visit count + volume.
  // Liquidity voids: price jumps left by runs of strong one-way candles. Liquidity delta profile: buy-side / sell-side
  // zones at swings, split into 4 slices coloured by delta, with a health % and ABS / EXH / REJ signals.
  // Liquidity sweeps: a single swing taken out by a wick (closed back) or broken then retested.
  const LIQ_NEW = ["lpool", "lswing", "lvoid", "ldp", "lsweep"];
  let LS = null, lsKey = "";
  function pivots(K) {
    const n = len(), { h, l } = B, hi = [], lo = [];
    for (let i = K; i + K < n - 1; i++) {                    // the forming candle never confirms a swing
      let isH = true, isL = true;
      for (let k = 1; k <= K && (isH || isL); k++) {
        if (!(h[i] > h[i - k] && h[i] >= h[i + k])) isH = false;
        if (!(l[i] < l[i - k] && l[i] <= l[i + k])) isL = false;
      }
      if (isH) hi.push(i); if (isL) lo.push(i);
    }
    return { hi, lo };
  }
  function liqSuite() {
    const n = len();
    if (!n || !A || !LIQ_NEW.some(k => on[k])) return null;
    const fk = FLOW?.real ? `${FLOW.t.length}|${FLOW.t[FLOW.t.length - 1]}|${FLOW.buy[FLOW.buy.length - 1]}` : "est";
    const key = `${sym}|${tf}|${n}|${B.t[0]}|${B.t[n - 1]}|${B.h[n - 1]}|${B.l[n - 1]}|${B.c[n - 1]}|${B.v[n - 1]}|${fk}|${sweepMode}|${Object.values(LQ).join(",")}`;
    if (key === lsKey) return LS;
    const { o, h, l, c, v } = B, avgR = A.avgR, avgV = A.avgV;
    const R = i => avgR[i] || (h[i] - l[i]) || D?.pip || 1, V = i => avgV[i] || v[i] || 1;
    const top = i => Math.max(o[i], c[i]), bot = i => Math.min(o[i], c[i]);
    const events = [];

    // pools: wick area of a 3-candle swing; a contact = a later wick back into it that doesn't close beyond (3+ candles apart)
    const pools = [], p3 = pivots(LQ.pool);
    for (const [side, list] of [["high", p3.hi], ["low", p3.lo]]) for (const i of list) {
      const hiS = side === "high";
      let zt = hiS ? h[i] : bot(i), zb = hiS ? top(i) : l[i];
      const minH = R(i) * 0.15;
      if (zt - zb < minH) { if (hiS) zb = zt - minH; else zt = zb + minH; }
      if (pools.some(p => p.side === side && (p.end == null || p.end > i) && p.start < i && zb <= p.top && zt >= p.bot)) continue;
      const p = { side, top: zt, bot: zb, start: i, end: null, contacts: [i], vol: v[i] };
      let last = i;
      for (let j = i + 1; j < n; j++) {
        if (hiS ? c[j] > zt : c[j] < zb) { p.end = j; break; }
        if ((hiS ? h[j] >= zb : l[j] <= zt) && j - last >= LQ.poolGap) { p.contacts.push(j); p.vol += v[j]; last = j; }
      }
      if (p.contacts.length >= LQ.poolHits) pools.push(p);
    }

    // swings: 14-candle swing, area = the wick (high to body top / body bottom to low), followed until a close beyond it.
    // A visit = price leaving the area and coming back (candles in a row inside it are one visit; staying in it right after
    // the swing is not a visit). Volume = each overlapping candle's volume times the share of its range inside the area.
    const swings = [], p14 = pivots(LQ.swing);
    for (const [side, list] of [["high", p14.hi], ["low", p14.lo]]) for (const i of list) {
      const hiS = side === "high", zt = hiS ? h[i] : bot(i), zb = hiS ? top(i) : l[i];
      const s = { side, top: zt, bot: zb, level: hiS ? h[i] : l[i], start: i, end: null, count: 0, vol: 0 };
      let inside = true;                                       // the swing candle itself is in the area
      for (let j = i + 1; j < n; j++) {
        const touch = l[j] <= zt && h[j] >= zb;
        if (touch && !inside) s.count++;
        inside = touch;
        if (touch) s.vol += h[j] > l[j] ? v[j] * Math.max(0, Math.min(h[j], zt) - Math.max(l[j], zb)) / (h[j] - l[j]) : v[j];
        if (hiS ? c[j] > zt : c[j] < zb) { s.end = j; break; }
      }
      swings.push(s);
    }

    // voids: a run of strong one-way candles (body >= 60% of a range >= 1.2x average) leaving a gap between the candle
    // before the run and the candle after it. Filled as price trades back into it.
    const voids = [];
    for (let a = W_AVG; a < n - 2; a++) {
      const strong = (i, up) => (up ? c[i] > o[i] : c[i] < o[i]) && Math.abs(c[i] - o[i]) >= 0.6 * (h[i] - l[i]) && h[i] - l[i] >= 1.2 * R(i);
      for (const up of [true, false]) {
        if (!strong(a, up) || strong(a - 1, up)) continue;
        let b = a; while (b + 1 < n - 1 && strong(b + 1, up)) b++;
        if (b + 1 >= n) continue;
        const vt = up ? l[b + 1] : l[a - 1], vb = up ? h[a - 1] : h[b + 1];
        if (!(vt > vb)) continue;
        const vd = { up, top: vt, bot: vb, start: a, endRun: b, end: null, remTop: vt, remBot: vb };
        for (let j = b + 2; j < n; j++) {
          if (up) { if (l[j] < vd.remTop) vd.remTop = Math.max(vb, l[j]); if (vd.remTop <= vb) { vd.end = j; break; } }
          else { if (h[j] > vd.remBot) vd.remBot = Math.min(vt, h[j]); if (vd.remBot >= vt) { vd.end = j; break; } }
        }
        voids.push(vd);
      }
    }

    // delta profile: 10-candle swing zones split into 4 slices (slice 0 = the outer edge), buy / sell volume by overlap
    const ldp = [], p10 = pivots(LQ.ldp), CAP = LQ.ldpCap;
    const fl = i => flowAt(i) || { buy: v[i] / 2, sell: v[i] / 2 };
    const avgFlow = i => { let t = 0, k = 0; for (let j = Math.max(0, i - W_AVG); j <= i; j++) { const f = fl(j); t += f.buy + f.sell; k++; } return t / k || 1; };
    for (const [side, list] of [["high", p10.hi], ["low", p10.lo]]) for (const i of list) {
      const bsl = side === "high";
      let zt = bsl ? h[i] : bot(i), zb = bsl ? top(i) : l[i];
      const minH = R(i) * 0.3;
      if (zt - zb < minH) { if (bsl) zb = zt - minH; else zt = zb + minH; }
      const clash = ldp.find(z => z.side === side && !z.gone && (z.end == null || z.end > i) && zb <= z.top && zt >= z.bot);
      if (clash) {                                              // overlapping zones: keep the more extreme one
        if (bsl ? zt <= clash.top : zb >= clash.bot) continue;
        clash.gone = true;
      }
      const z = { side, top: zt, bot: zb, start: i, end: null, buy: [0, 0, 0, 0], sell: [0, 0, 0, 0], used: 0, cap: CAP * avgFlow(i), sig: [] };
      const qh = (zt - zb) / 4;
      for (let j = i; j < n; j++) {
        const L = l[j], H = h[j];
        if (L <= zt && H >= zb) {
          const f = fl(j), rng = Math.max(H - L, 1e-12);
          for (let q = 0; q < 4; q++) {
            const qt = bsl ? zt - q * qh : zb + (q + 1) * qh, qb = qt - qh;
            const ov = H > L ? Math.max(0, Math.min(H, qt) - Math.max(L, qb)) / rng : (L <= qt && L >= qb ? 1 : 0);
            z.buy[q] += f.buy * ov; z.sell[q] += f.sell * ov;
            if (j > i) z.used += (f.buy + f.sell) * ov;
          }
        }
        if (j <= i + LQ.ldp) continue;                              // the zone only exists once its swing is confirmed
        const f = fl(j), dl = f.buy - f.sell;
        const pierced = bsl ? H > zt : L < zb, closedIn = bsl ? c[j] <= zt : c[j] >= zb;
        if (pierced && closedIn) {
          const tot = z.buy.reduce((s, x, q) => s + Math.abs(x - z.sell[q]), 0), outer = Math.abs(z.buy[0] - z.sell[0]);
          if (bsl ? dl < 0 : dl > 0) z.sig.push({ i: j, kind: "REJ", text: `swept the ${bsl ? "buy" : "sell"}-side zone and closed back inside with ${bsl ? "selling" : "buying"} delta: rejection` });
          else if (tot > 0 && outer < tot * 0.1) z.sig.push({ i: j, kind: "EXH", text: `dry sweep: the zone's outer slice holds only ${Math.round(outer / tot * 100)}% of its delta (exhaustion)` });
        } else if ((bsl ? H >= zb : L <= zt) && closedIn && v[j] >= 1.8 * V(j) && (bsl ? dl > 0 && c[j] < (H + L) / 2 : dl < 0 && c[j] > (H + L) / 2))
          z.sig.push({ i: j, kind: "ABS", text: `${(v[j] / V(j)).toFixed(1)}× volume of ${bsl ? "buying" : "selling"} into the zone, closed ${bsl ? "low" : "high"}: absorbed` });
        if (bsl ? c[j] > zt : c[j] < zb) { z.end = j; break; }
      }
      z.health = Math.max(0, 1 - z.used / z.cap);
      ldp.push(z);
    }
    const ldpShow = [];
    for (const side of ["high", "low"]) {
      const live = ldp.filter(z => z.side === side && !z.gone);
      ldpShow.push(...live.filter(z => z.end == null).slice(-4), ...live.filter(z => z.end != null).slice(-3));
    }
    ldpShow.forEach(z => z.sig.forEach(s => events.push({ i: s.i, type: "ldp", kind: s.kind, side: z.side === "high" ? "sell" : "buy",
      price: z.side === "high" ? z.top : z.bot, text: `${s.kind}: ${s.text}` })));

    // sweeps: 5-candle swings. Wick: the next candle beyond the level closes back inside. Retest: a close beyond it,
    // then within 50 candles a wick back through that closes on the breakout side again.
    const sweeps = [], p5 = pivots(LQ.sweep);
    for (const [side, list] of [["high", p5.hi], ["low", p5.lo]]) for (const i of list) {
      const hiS = side === "high", L = hiS ? h[i] : l[i];
      let broke = null;
      for (let j = i + LQ.sweep + 1; j < n; j++) {
        if (broke == null) {
          if (!(hiS ? h[j] > L : l[j] < L)) continue;
          if (hiS ? c[j] < L : c[j] > L) {
            if (sweepMode !== "retest") sweeps.push({ side, kind: "wick", level: L, start: i, i: j, tip: hiS ? h[j] : l[j], bull: !hiS });
            break;
          }
          if (sweepMode === "wick") break;
          broke = j; continue;
        }
        if (hiS ? c[j] < L : c[j] > L) break;                   // fell back through: the breakout failed
        if (hiS ? l[j] < L : h[j] > L) { sweeps.push({ side, kind: "retest", level: L, start: i, i: j, tip: hiS ? l[j] : h[j], bull: hiS, broke }); break; }
        if (j - broke >= LQ.sweepBars) break;
      }
    }
    sweeps.forEach(s => {                                     // the sweep box lasts until a close beyond the wick tip, or 50 candles
      s.end = null;
      for (let j = s.i + 1; j < n && j <= s.i + LQ.sweepBars; j++) {
        if (s.bull ? c[j] < Math.min(s.tip, s.level) : c[j] > Math.max(s.tip, s.level)) { s.end = j; break; }
      }
      if (s.end == null && s.i + LQ.sweepBars < n) s.end = s.i + LQ.sweepBars;
      events.push({ i: s.i, type: "lsweep", side: s.bull ? "buy" : "sell", price: s.level,
        text: s.kind === "wick" ? `wick ran the swing ${s.side} ${fmt(s.level)} to ${fmt(s.tip)} and closed back ${s.side === "high" ? "below" : "above"}`
                                : `broke the swing ${s.side} ${fmt(s.level)}, then retested it (wick to ${fmt(s.tip)}) and closed ${s.side === "high" ? "above" : "below"} again` });
    });
    LS = { pools, swings, voids, ldp: ldpShow, sweeps, events };
    lsKey = key;
    return LS;
  }

  // ------------------------------------------------------------------ indicators: VWAP + two EMAs
  const EMA_LENS = [5, 8, 9, 10, 12, 13, 20, 21, 26, 34, 50, 55, 89, 100, 144, 200];
  const IND_COL = { vwap: "#bf3989", ema1: "#e07000", ema2: "#6639ba", cvd: "#0969da" };
  const ind = { vwap: get("ind.vwap") !== "0", ema1: get("ind.ema1") !== "0", ema2: get("ind.ema2") !== "0",
                len1: EMA_LENS.includes(+get("ind.len1")) ? +get("ind.len1") : 9,
                len2: EMA_LENS.includes(+get("ind.len2")) ? +get("ind.len2") : 21,
                cvd: get("ind.cvd") === "1", cvdReset: ["day", "week", "view"].includes(get("ind.cvdReset")) ? get("ind.cvdReset") : "day" };
  let IV = null, ivKey = "";
  function indChips() {
    const box = (k, title) => { const b = el("input", { type: "checkbox", title,
      onchange: e => { ind[k] = e.target.checked; put("ind." + k, ind[k] ? "1" : "0"); draw(); } }); b.checked = ind[k]; return b; };
    const pick = (k) => { const sel = el("select", { title: "EMA period (candles)", "aria-label": "EMA period",
      onchange: e => { ind[k] = +e.target.value; put("ind." + k, ind[k]); draw(); } },
      ...EMA_LENS.map(n => el("option", { value: n }, n))); sel.value = String(ind[k]); return sel; };
    $("#inds").replaceChildren(
      el("label", { class: "chip", title: "Volume-weighted average price, restarting each day at 05:30 IST = 00:00 UTC (each month on D1)" },
        box("vwap", "Show / hide VWAP"), el("i", { class: "dash", style: "border-color:" + IND_COL.vwap }), "VWAP"),
      el("label", { class: "chip", title: "Exponential moving average of the close" },
        box("ema1", "Show / hide the first EMA"), el("i", { style: "background:" + IND_COL.ema1 }), "EMA", pick("len1")),
      el("label", { class: "chip", title: "Exponential moving average of the close" },
        box("ema2", "Show / hide the second EMA"), el("i", { style: "background:" + IND_COL.ema2 }), "EMA", pick("len2")),
      el("label", { class: "chip", title: "Cumulative volume delta: running total of buy − sell volume, in its own panel under the candles" },
        box("cvd", "Show / hide the cumulative volume delta panel"), el("i", { style: "background:" + IND_COL.cvd }), "CVD",
        (() => { const sel = el("select", { title: "When the running total restarts", "aria-label": "CVD restart",
          onchange: e => { ind.cvdReset = e.target.value; put("ind.cvdReset", ind.cvdReset); draw(); } },
          el("option", { value: "day" }, "daily"), el("option", { value: "week" }, "weekly"), el("option", { value: "view" }, "visible"));
          sel.value = ind.cvdReset; return sel; })()));
    $("#inds").addEventListener("change", e => { if (e.target.type === "checkbox" && e.target.closest(".chip")?.textContent.includes("CVD")) { sizeCanvas(); draw(); if (needFlow()) loadFlow(); } });
  }
  indChips();
  function ema(c, n) {
    const out = new Array(c.length).fill(null), k = 2 / (n + 1);
    if (c.length < n) return out;
    let v = 0; for (let i = 0; i < n; i++) v += c[i];
    v /= n; out[n - 1] = v;                                  // seeded with the simple average of the first n closes
    for (let i = n; i < c.length; i++) { v = c[i] * k + v * (1 - k); out[i] = v; }
    return out;
  }
  // VWAP session: the UTC day (the month on D1 charts)
  const sessKey = i => { const d = new Date(B.t[i] * 1000); return tf === "D1" ? d.getUTCFullYear() * 12 + d.getUTCMonth() : Math.floor(B.t[i] / 86400); };
  const sessionStart = i => i > 0 && sessKey(i) !== sessKey(i - 1);
  function vwap() {
    const n = len(), out = new Array(n).fill(null);
    let pv = 0, vv = 0, cur = null;
    for (let i = 0; i < n; i++) {
      const key = sessKey(i);
      if (key !== cur) { cur = key; pv = 0; vv = 0; }
      const v = B.v[i] || 1, tp = (B.h[i] + B.l[i] + B.c[i]) / 3;
      pv += tp * v; vv += v; out[i] = pv / vv;
    }
    return out;
  }
  function indVals() {                                        // recomputed only when the candles or periods change
    const n = len();
    const k = `${n}|${B.t[0]}|${B.t[n - 1]}|${B.c[n - 1]}|${B.v[n - 1]}|${ind.len1}|${ind.len2}|${tf}`;
    if (k !== ivKey) { ivKey = k; IV = { vwap: vwap(), ema1: ema(B.c, ind.len1), ema2: ema(B.c, ind.len2) }; }
    return IV;
  }
  // cumulative volume delta: running sum of (buy − sell) per candle, restarting each UTC day / week or at the left edge
  const cvdKey = i => ind.cvdReset === "week" ? Math.floor((B.t[i] / 86400 + 3) / 7) : Math.floor(B.t[i] / 86400);
  function cvdVals(s, e) {
    const out = new Array(len()).fill(null), from = ind.cvdReset === "view" ? s : 0;
    let sum = 0, cur = null, any = false;
    for (let i = from; i < e; i++) {
      if (ind.cvdReset !== "view") { const k = cvdKey(i); if (k !== cur) { cur = k; sum = 0; } }
      const f = flowAt(i);
      if (!f) { out[i] = null; continue; }
      sum += f.buy - f.sell; out[i] = sum; any = true;
    }
    return any ? out : null;
  }
  const cvdRestart = i => ind.cvdReset !== "view" && i > 0 && cvdKey(i) !== cvdKey(i - 1);
  const indName = k => k === "vwap" ? "VWAP" : `EMA ${k === "ema1" ? ind.len1 : ind.len2}`;
  const indOn = () => ["ema2", "ema1", "vwap"].filter(k => ind[k]);

  // ------------------------------------------------------------------ economic news markers
  let newsLvl = get("news") ?? "Medium", NEWS = [], newsKey = "", newsT = 0, newsSeq = 0, newsHits = [], newsTimer = null;
  $("#newsLvl").value = newsLvl;
  $("#newsLvl").onchange = e => { newsLvl = e.target.value; put("news", newsLvl); newsKey = ""; loadNews(); };
  // currencies whose news moves this symbol: its two halves; gold, crypto and indices trade against USD
  const CURS = ["USD", "EUR", "GBP", "JPY", "AUD", "NZD", "CAD", "CHF", "CNY"];
  const symCurs = () => { const u = sym.toUpperCase().replace(/[^A-Z]/g, ""), a = [u.slice(0, 3), u.slice(3, 6)].filter(c => CURS.includes(c));
    return a.length ? [...new Set(a)] : ["USD"]; };
  async function loadNews() {
    clearTimeout(newsTimer);
    if (!newsLvl || !B || !len()) { NEWS = []; draw(); return; }
    const end = Math.max(B.t[len() - 1] + TF_SEC[tf], Date.now() / 1000);
    const key = `${sym}|${tf}|${B.t[0]}|${newsLvl}`;
    if (key === newsKey && Date.now() - newsT < 5 * 60e3) return;     // re-read every 5 minutes for new results
    newsKey = key; newsT = Date.now();
    const my = ++newsSeq;
    try {
      const d = await api(`/api/news/markers?start=${B.t[0]}&end=${Math.ceil(end)}&currencies=${symCurs().join(",")}`);
      if (my !== newsSeq) return;
      NEWS = d.items;
      if (d.building) { newsKey = ""; newsTimer = setTimeout(loadNews, 10000); }   // past releases still being collected
    } catch (e) { NEWS = []; newsKey = ""; }
    draw();
  }
  // releases grouped per candle; a release falls in the candle that contains its time
  function newsGroups() {
    if (!newsLvl || !NEWS.length || !B) return [];
    const min = NEWS_RANK[newsLvl], step = TF_SEC[tf], n = len(), groups = new Map();
    for (const m of NEWS) {
      if ((NEWS_RANK[m.impact] ?? 0) < min) continue;
      const t = Date.parse(m.time) / 1000;
      let lo = 0, hi = n - 1;
      if (t < B.t[0]) continue;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (B.t[mid] <= t) lo = mid; else hi = mid - 1; }
      if (t >= B.t[lo] + step) continue;            // in a gap (weekend, market closed) or after the last candle
      if (!groups.has(lo)) groups.set(lo, []);
      groups.get(lo).push(m);
    }
    return [...groups].map(([i, list]) => ({ i, list: list.sort((a, b) => (NEWS_RANK[b.impact] ?? 0) - (NEWS_RANK[a.impact] ?? 0)) }));
  }
  const tipFmt = iso => fmtDateTime(iso, { tz: true });
  const numU = (v, ref) => v == null || v === "" ? "–" : typeof v === "number" ? v + ((String(ref || "").match(/[%KMBT]$/) || [""])[0]) : v;
  // price change from the candle before the release to one hour later (only on charts of 1 hour or less)
  function moveAfter(i, iso) {
    if (TF_SEC[tf] > 3600 || i < 1) return null;
    const t = Date.parse(iso) / 1000 + 3600;
    if (t > B.t[len() - 1] + TF_SEC[tf]) return null;
    let j = i; while (j + 1 < len() && B.t[j + 1] + TF_SEC[tf] <= t) j++;
    const p0 = B.c[i - 1], p1 = B.c[j];
    return { pct: (p1 - p0) / p0 * 100, abs: p1 - p0, hi: Math.max(...B.h.slice(i, j + 1)), lo: Math.min(...B.l.slice(i, j + 1)), p0 };
  }
  const RES = { better: ["green", "Better"], worse: ["red", "Worse"], inline: ["grey", "As expected"] };
  function showNewsTip(hit, mx, my) {
    const tip = $("#newsTip");
    if (!hit) { tip.hidden = true; return; }
    const now = Date.now(), first = hit.list[0];
    const mv = Date.parse(first.time) <= now ? moveAfter(hit.i, first.time) : null;
    tip.replaceChildren(...hit.list.map(m => {
      const up = Date.parse(m.time) > now, ref = m.forecast || m.previous;
      const r = m.result && RES[m.result];
      return el("div", { class: "nt" },
        el("div", { class: "nh" }, el("span", { class: "nl", style: `background:${NEWS_COL[m.impact] || "#8c959f"}` }, (m.impact || "?")[0]),
          `${m.currency} · ${m.title}`),
        el("div", { class: "nm" }, tipFmt(m.time), up ? " · upcoming" : ""),
        m.basis ? "" : el("div", { class: "nv" },
          el("span", {}, "Forecast ", el("b", {}, numU(m.forecast, ref))), el("span", {}, "Previous ", el("b", {}, numU(m.previous, ref))),
          up ? "" : el("span", {}, "Actual ", el("b", {}, numU(m.actual, ref))),
          r ? el("span", { class: `pill ${r[0]}`, title: `For the ${m.currency}, actual vs ${m.vs}` }, `${r[1]} for ${m.currency}`) : ""));
    }),
      mv ? el("div", { class: "nf" }, `${sym} in the hour after: ${mv.pct >= 0 ? "+" : ""}${mv.pct.toFixed(2)}% (${mv.abs >= 0 ? "+" : ""}${fmt(mv.abs)}), ` +
           `range ${fmt(mv.lo)} – ${fmt(mv.hi)}`) : "",
      el("div", { class: "nf" }, "Click the flag for past results and how the market reacted →"));
    tip.hidden = false;
    const W = cv.clientWidth, w = tip.offsetWidth, h = tip.offsetHeight;
    tip.style.left = `${mx + 16 + w > W ? Math.max(4, mx - 16 - w) : mx + 16}px`;
    tip.style.top = `${Math.max(4, Math.min(my - 10, cv.clientHeight - h - 4))}px`;
  }
  const newsHitAt = (x, y) => newsHits.find(h => x >= h.x0 && x <= h.x1 && y >= h.y0 && y <= h.y1);

  // ------------------------------------------------------------------ data
  async function load(reset) {
    const my = ++seq;
    clearTimeout(timer);
    if (reset) { msg("Loading " + sym + " " + tf + "…"); lastEvSig = ""; yMan.on = false; }
    history.replaceState(null, "", url());
    if (reset) { SD = null; sKey = ""; sErr = ""; }
    try {
      const d = await api(`/api/market/${encodeURIComponent(sym)}/chart?timeframe=${tf}&bars=${nbars}`);
      if (my !== seq) return;
      const keepT = !reset && B && B.t[view.s];
      D = d; B = d.bars;
      const n = len();
      if (reset || !keepT) { view.n = Math.min(150, n); view.s = Math.max(0, n - view.n); pinned = true; }
      else if (pinned) view.s = n - view.n;
      else { const i = B.t.indexOf(keepT); view.s = i >= 0 ? i : n - view.n; }
      clampView();
      A = analyse(B, d);
      lastErr = "";
      msg(n ? "" : "No candles for " + sym + " " + tf);
      renderTop(); draw(); renderEvents(); renderBook();
      if (ORD.open) { if (reset) { ORD.info = null; oLoad(true); } else oRender(); }
      if (strat) loadStrategy();
      loadNews();
      if (needFlow()) loadFlow();
    } catch (e) {
      if (my !== seq) return;
      if (reset || !D) { D = B = A = null; msg(e.message, true); renderTop(); renderBook(); draw(); }
      lastErr = e.message;
      renderRange();
    }
    if (my === seq) timer = setTimeout(() => load(false), document.hidden ? 10000 : POLL_MS);
  }
  document.addEventListener("visibilitychange", () => { if (!document.hidden) load(false); });

  function msg(text, err = false) {
    const m = $("#mkMsg");
    m.hidden = !text;
    m.textContent = text || "";
    m.classList.toggle("err", err);
  }

  // ------------------------------------------------------------------ analysis
  function analyse(b, d) {
    const n = b.t.length, { o, h, l, c, v } = b;
    const avgV = new Array(n).fill(0), avgR = new Array(n).fill(0);
    let sv = 0, sr = 0, cnt = 0;
    for (let i = 0; i < n; i++) {
      avgV[i] = cnt ? sv / cnt : 0; avgR[i] = cnt ? sr / cnt : 0;
      sv += v[i]; sr += h[i] - l[i]; cnt++;
      if (cnt > W_AVG) { sv -= v[i - W_AVG]; sr -= h[i - W_AVG] - l[i - W_AVG]; cnt--; }
    }
    const events = [];
    const last = n - 2;                                    // the last candle is still forming: no volume signals on it
    for (let i = W_AVG; i <= last; i++) {
      const r = h[i] - l[i];
      if (r <= 0 || !avgV[i] || !avgR[i]) continue;
      const body = Math.abs(c[i] - o[i]), uw = h[i] - Math.max(o[i], c[i]), lw = Math.min(o[i], c[i]) - l[i];
      const vx = v[i] / avgV[i];
      if (vx >= 1.8 && r <= 0.8 * avgR[i] && body <= 0.4 * r) {
        const side = lw >= uw ? "buy" : "sell";
        events.push({ i, type: "abs", side, price: side === "buy" ? l[i] : h[i],
          text: `${vx.toFixed(1)}× average volume on a ${Math.round(r / avgR[i] * 100)}% range: ` +
                (side === "buy" ? "selling absorbed by buyers" : "buying absorbed by sellers") });
      }
      if (vx >= 2) {
        let hh = -Infinity, ll = Infinity;
        for (let k = i - W_AVG; k < i; k++) { if (h[k] > hh) hh = h[k]; if (l[k] < ll) ll = l[k]; }
        const ref = c[Math.max(0, i - 10)];
        if (h[i] >= hh && c[i - 1] > ref && uw >= 0.45 * r && c[i] < (h[i] + l[i]) / 2)
          events.push({ i, type: "exh", side: "sell", price: h[i],
            text: `new ${W_AVG}-candle high on ${vx.toFixed(1)}× volume, closed off the high: buying climax` });
        else if (l[i] <= ll && c[i - 1] < ref && lw >= 0.45 * r && c[i] > (h[i] + l[i]) / 2)
          events.push({ i, type: "exh", side: "buy", price: l[i],
            text: `new ${W_AVG}-candle low on ${vx.toFixed(1)}× volume, closed off the low: selling climax` });
      }
    }

    // liquidity pools: swing highs / lows (3 candles each side) at about the same price, until price runs through them
    const ranges = h.map((x, i) => x - l[i]).filter(x => x > 0).sort((a, b) => a - b);
    const tol = Math.max((ranges[Math.floor(ranges.length / 2)] || d.pip) * 0.3, d.pip * 0.2);
    const K = 3, pools = [], active = [];
    for (let j = 0; j < n; j++) {
      for (let a = active.length - 1; a >= 0; a--) {
        const p = active[a];
        const hit = p.side === "high" ? h[j] > p.price + tol * 0.5 : l[j] < p.price - tol * 0.5;
        if (!hit) continue;
        p.end = j;
        p.result = (p.side === "high" ? c[j] < p.price : c[j] > p.price) ? "sweep" : "break";
        active.splice(a, 1);
        if (p.touches.length >= 2)
          events.push({ i: j, type: p.result, side: p.side === "high" ? (p.result === "sweep" ? "sell" : "buy")
                                                                     : (p.result === "sweep" ? "buy" : "sell"),
            price: p.price, pool: p,
            text: `${p.result === "sweep" ? "ran the stops beyond" : "broke through"} ${p.touches.length} equal ` +
                  `${p.side === "high" ? "highs" : "lows"} and closed ${p.result === "sweep" ? "back inside" : "beyond"}` });
      }
      const i = j - K;
      if (i < K) continue;
      let isH = true, isL = true;
      for (let k = 1; k <= K; k++) {
        if (!(h[i] > h[i - k] && h[i] >= h[i + k])) isH = false;
        if (!(l[i] < l[i - k] && l[i] <= l[i + k])) isL = false;
      }
      for (const [ok, side, px] of [[isH, "high", h[i]], [isL, "low", l[i]]]) {
        if (!ok) continue;
        const p = active.find(p => p.side === side && Math.abs(p.price - px) <= tol);
        if (p) { p.touches.push(i); p.price = side === "high" ? Math.max(p.price, px) : Math.min(p.price, px); }
        else { const np = { side, price: px, touches: [i], start: i, end: null, result: null }; pools.push(np); active.push(np); }
      }
    }

    // order-book walls: levels with at least 3x the typical size
    let walls = [];
    const book = Array.isArray(d.book) ? d.book : null;
    if (book && book.length >= 4) {
      const sizes = book.map(x => x.volume).sort((a, b) => a - b);
      const med = sizes[Math.floor(sizes.length / 2)] || 0;
      // biggest first; skip a level right next to a bigger wall (grouped books put walls side by side)
      const ps = [...new Set(book.map(x => x.price))].sort((a, b) => a - b);
      let gap = Infinity; for (let k = 1; k < ps.length; k++) gap = Math.min(gap, ps[k] - ps[k - 1]);
      const near = isFinite(gap) ? gap * 2.5 : 0;
      book.filter(x => med > 0 && x.volume >= 3 * med).sort((a, b) => b.volume - a.volume).forEach(x => {
        if (walls.length < 6 && !walls.some(w => Math.abs(w.price - x.price) <= near)) walls.push(x);
      });
    }
    const srZ = srZones(b, ranges, d), sdZ = sdZones(b, avgR, events);
    events.sort((a, b) => a.i - b.i);
    return { avgV, avgR, events, pools, walls, tol, sr: srZ, sd: sdZ };
  }

  // support / resistance zones: swing highs and lows (5 candles each side) that cluster at about the same price.
  // A zone below the price is support, above it resistance (a broken one flips role). Strongest = most touches.
  function srZones(b, ranges, d) {
    const n = b.t.length, { h, l, c } = b, K = 5;
    const med = ranges[Math.floor(ranges.length / 2)] || d.pip;
    const tol = Math.max(med * 0.8, d.pip);
    const zones = [];
    for (let i = K; i < n - K - 1; i++) {
      let isH = true, isL = true;
      for (let k = 1; k <= K; k++) {
        if (!(h[i] >= h[i - k] && h[i] >= h[i + k])) isH = false;
        if (!(l[i] <= l[i - k] && l[i] <= l[i + k])) isL = false;
      }
      for (const [ok, px] of [[isH, h[i]], [isL, l[i]]]) {
        if (!ok) continue;
        const z = zones.find(z => px >= z.lo - tol && px <= z.hi + tol && (z.hi - z.lo) < 2.5 * tol);
        if (z) { z.lo = Math.min(z.lo, px); z.hi = Math.max(z.hi, px); z.touches.push(i); z.last = i; }
        else zones.push({ lo: px, hi: px, touches: [i], start: i, last: i });
      }
    }
    const px = c[n - 1], pad = tol * 0.25;
    const strong = zones.filter(z => z.touches.length >= 2).map(z => ({ ...z, lo: z.lo - pad, hi: z.hi + pad }));
    strong.forEach(z => { z.kind = z.lo > px ? "res" : z.hi < px ? "sup" : "at"; });
    const near = (arr, f) => arr.sort(f).slice(0, 4);
    return [...near(strong.filter(z => z.kind === "sup"), (a, b) => b.hi - a.hi),
            ...near(strong.filter(z => z.kind === "res"), (a, b) => a.lo - b.lo),
            ...strong.filter(z => z.kind === "at")];
  }

  // demand / supply zones: the base candle right before an impulsive move (body >= 60% of a range >= 1.8x average).
  // Demand = base low to base body top before a strong rally; supply = base high to base body bottom before a strong
  // drop. A zone is fresh until price returns to it (tested), and gone once a candle closes through it.
  function sdZones(b, avgR, events) {
    const n = b.t.length, { o, h, l, c } = b, out = [];
    for (let i = W_AVG; i < n - 1; i++) {
      const r = h[i] - l[i], body = Math.abs(c[i] - o[i]);
      if (!avgR[i] || r < 1.8 * avgR[i] || body < 0.6 * r) continue;
      const k = i - 1, up = c[i] > o[i];
      let lo = up ? l[k] : Math.min(o[k], c[k]), hi = up ? Math.max(o[k], c[k]) : h[k];
      if (hi - lo < avgR[i] * 0.15) { lo = l[k]; hi = h[k]; }
      if (out.some(z => z.kind === (up ? "dem" : "sply") && z.end == null && lo <= z.hi && hi >= z.lo)) continue;
      const z = { kind: up ? "dem" : "sply", lo, hi, start: k, impulse: i, tests: 0, end: null };
      for (let j = i + 1; j < n; j++) {
        if (up ? c[j] < lo : c[j] > hi) { z.end = j; break; }
        if (j > i + 1 && (up ? l[j] <= hi : h[j] >= lo) && !(up ? l[j - 1] <= hi : h[j - 1] >= lo)) z.tests++;
      }
      out.push(z);
      events.push({ i, type: "zone", side: up ? "buy" : "sell", price: up ? hi : lo,
        text: `${up ? "Demand" : "Supply"} zone ${fmt(lo)}–${fmt(hi)} left behind by a ${(r / avgR[i]).toFixed(1)}× range candle` +
              (z.end != null ? ` · broken ${fmtTime(b.t[z.end], true)}` : z.tests ? ` · tested ${z.tests}×` : " · fresh") });
    }
    // keep the zones still standing (the 6 newest of each kind) and the ones broken recently
    const live = k => out.filter(z => z.kind === k && z.end == null).slice(-6);
    return [...live("dem"), ...live("sply"), ...out.filter(z => z.end != null).slice(-8)];
  }

  let profCache = { key: "", p: null };
  function profile(s, e, rows) {
    const key = `${s}|${e}|${rows}|${len()}|${B.c[len() - 1]}|${B.v[len() - 1]}`;
    if (profCache.key === key) return profCache.p;
    let lo = Infinity, hi = -Infinity;
    for (let i = s; i < e; i++) { if (B.l[i] < lo) lo = B.l[i]; if (B.h[i] > hi) hi = B.h[i]; }
    if (!(hi > lo)) return null;
    const step = (hi - lo) / rows, up = new Array(rows).fill(0), dn = new Array(rows).fill(0);
    for (let i = s; i < e; i++) {
      const L = B.l[i], H = B.h[i], vol = B.v[i], arr = B.c[i] >= B.o[i] ? up : dn;
      if (H <= L) { arr[Math.min(rows - 1, Math.floor((B.c[i] - lo) / step))] += vol; continue; }
      const b0 = Math.max(0, Math.floor((L - lo) / step)), b1 = Math.min(rows - 1, Math.floor((H - lo) / step));
      for (let k = b0; k <= b1; k++) {
        const ov = Math.min(H, lo + (k + 1) * step) - Math.max(L, lo + k * step);
        if (ov > 0) arr[k] += vol * ov / (H - L);
      }
    }
    const tot = up.map((x, k) => x + dn[k]), sum = tot.reduce((a, b) => a + b, 0);
    let poc = 0;
    tot.forEach((x, k) => { if (x > tot[poc]) poc = k; });
    let a = poc, z = poc, acc = tot[poc];
    while (acc < sum * 0.7 && (a > 0 || z < rows - 1)) {
      const dnv = a > 0 ? tot[a - 1] : -1, upv = z < rows - 1 ? tot[z + 1] : -1;
      if (upv >= dnv) acc += tot[++z]; else acc += tot[--a];
    }
    const p = { lo, hi, step, rows, up, dn, tot, sum, max: Math.max(...tot), poc, a, z,
                pocPx: lo + (poc + 0.5) * step, vah: lo + (z + 1) * step, val: lo + a * step };
    profCache = { key, p };
    return p;
  }

  // ------------------------------------------------------------------ formatting
  const fmt = p => (p == null || isNaN(p) ? "–" : Number(p).toFixed(D?.digits ?? 5));
  const fmtVol = x => x >= 1e6 ? (x / 1e6).toFixed(1) + "M" : x >= 1e4 ? Math.round(x / 1e3) + "k" : x >= 100 ? Math.round(x) : +x.toFixed(2);
  const MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const pad = x => String(x).padStart(2, "0");
  // candle times (epoch seconds) in IST, DD-MM-YYYY; the axis shows the date only where the day changes
  function fmtTime(t, full = false, prev = null) {
    if (tf === "D1" || tf === "W1" || tf === "MN1") return fmtDate(t * 1000);
    if (full) return fmtDateTime(t * 1000);
    return prev == null || istDayKey(prev * 1000) !== istDayKey(t * 1000) ? fmtDate(t * 1000) : fmtTimeIST(t * 1000);
  }
  const signed = x => (x > 0 ? "+" : x < 0 ? "−" : "") + fmt(Math.abs(x));

  function renderTop() {
    $("#mkTitle").textContent = D ? `· ${D.symbol} · ${tf}` : "";
    document.title = D ? `${D.symbol} ${fmt(D.bid)} · Chart · Forex Bot` : "Chart · Forex Bot";
    $("#pxBid").textContent = D ? fmt(D.bid) : "–";
    $("#pxAsk").textContent = D ? fmt(D.ask) : "–";
    $("#pxSpread").textContent = D ? `${((D.ask - D.bid) / D.pip).toFixed(1)} pips` : "–";
    const day = D?.day;
    $("#pxOpen").textContent = fmt(day?.open); $("#pxHigh").textContent = fmt(day?.high); $("#pxLow").textContent = fmt(day?.low);
    const chg = $("#pxChg");
    const ref = day?.prev_close ?? day?.open;
    if (D && ref) {
      const dx = D.bid - ref, pct = dx / ref * 100;
      chg.textContent = `${dx >= 0 ? "▲" : "▼"} ${signed(dx)} (${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(2)}%) today`;
      chg.className = "mk-chg " + (dx >= 0 ? "up" : "down");
      chg.title = day?.prev_close ? "Change since the previous day's close" : "Change since today's open";
    } else chg.textContent = "";
    $("#pxTime").textContent = D ? "updated " + fmtTimeIST(new Date(), { sec: true }) + " IST" : "";
    renderRange();
  }

  function renderRange() {
    const r = $("#pxRange"), t = $("#rangeTxt");
    if (!B || !len()) { r.textContent = "–"; t.textContent = lastErr; return; }
    const s = view.s, e = view.s + view.n - 1, dx = B.c[e] - B.o[s], pct = dx / B.o[s] * 100;
    r.textContent = `${signed(dx)} (${pct >= 0 ? "+" : "−"}${Math.abs(pct).toFixed(2)}%)`;
    r.style.color = dx >= 0 ? "var(--green)" : "var(--red-emphasis)";
    t.textContent = `${fmtTime(B.t[s], true)} → ${fmtTime(B.t[e], true)} · ${view.n} of ${len()} candles` +
                    (pinned ? " · following live" : "") + (lastErr ? ` · ⚠ ${lastErr}` : "");
    t.style.color = lastErr ? "var(--red-emphasis)" : "";
  }

  // ------------------------------------------------------------------ chart geometry
  const cv = $("#mk"), nav = $("#nav");
  function geom() {
    const W = cv.clientWidth, H = cv.clientHeight;
    const PW = on.prof ? Math.round(Math.min(150, Math.max(90, W * 0.12))) : 0;
    const BW = on.book ? Math.round(Math.min(140, Math.max(90, W * 0.11))) : 0;
    const DW = on.delta ? Math.round(Math.min(140, Math.max(90, W * 0.11))) : 0;
    const PJ = SD?.map?.paths?.length ? Math.round(Math.min(230, Math.max(130, W * 0.15))) : 0;   // strategy projection area
    const x1 = Math.max(100, W - AX - PW - BW - DW - PJ);
    const ind = indPanels(), k = ind.length + (cvdOn() ? 1 : 0);   // strategy indicator panels (score, ADX, RSI ...) + CVD
    const mainB = H - TIME_H - VOL_H - GAP - panelsH();
    let top = mainB + GAP;
    const panels = (cvdOn() ? [...ind, CVD_PANEL] : ind).map(name => {
      const h = name === CVD_PANEL ? CVD_H : IND_H, P = { name, top, bot: top + h }; top += h + GAP; return P; });
    const volT = mainB + GAP + panelsH();
    const axX = x1 + PJ;
    return { W, H, PW, BW, DW, PJ, x1, axX, profX: axX + AX, bookX: axX + AX + PW, deltaX: axX + AX + PW + BW, mainT: TOP, mainB, panels, volT, volB: volT + VOL_H };
  }
  function clampView() {
    const n = len();
    view.n = Math.max(Math.min(MIN_N, n), Math.min(view.n, n));
    view.s = Math.max(0, Math.min(view.s, n - view.n));
  }
  const setPinned = () => { pinned = view.s + view.n >= len(); };
  const indPanels = () => Object.keys(SD?.panels || {});
  const CVD_PANEL = "\u0000cvd", cvdOn = () => ind.cvd;
  const needFlow = () => on.delta || on.ldp || ind.cvd;
  const panelsH = () => indPanels().length * (IND_H + GAP) + (cvdOn() ? CVD_H + GAP : 0);
  function sizeCanvas() {                                     // taller chart when the strategy has indicator panels
    let base = 560;
    const fsEl = document.fullscreenElement || document.querySelector("#sec-chart.mk-max");
    if (fsEl) {                                                // full screen: fill the screen below the toolbar
      const z = parseFloat(document.documentElement.style.zoom) || 1;
      const top = (cv.getBoundingClientRect().top - fsEl.getBoundingClientRect().top) / (z === 1 ? 1 : z) + fsEl.scrollTop;
      base = Math.max(420, window.innerHeight / z - top - nav.clientHeight - 40 - panelsH());
    }
    const h = base + panelsH() + "px";
    if (cv.style.height !== h) cv.style.height = h;
  }
  // price scale: automatic (fits the visible candles) or manual after dragging / scrolling the price axis
  const yMan = { on: false, lo: 0, hi: 0 };
  let lastS = null, axDrag = null;
  const onAxis = (x, y, g) => x >= g.axX && x < g.axX + AX && y >= g.mainT && y <= g.mainB;
  const autoBtn = g => ({ x0: g.axX + 6, x1: g.axX + AX - 6, y0: g.mainB - 22, y1: g.mainB - 4 });
  function scaleY(g) {
    if (yMan.on && yMan.hi > yMan.lo) { const { lo, hi } = yMan;
      return { lo, hi, y: p => g.mainT + (hi - p) / (hi - lo) * (g.mainB - g.mainT), p: y => hi - (y - g.mainT) / (g.mainB - g.mainT) * (hi - lo) }; }
    let lo = Infinity, hi = -Infinity;
    for (let i = view.s; i < view.s + view.n; i++) { if (B.l[i] < lo) lo = B.l[i]; if (B.h[i] > hi) hi = B.h[i]; }
    if (pinned && D) { lo = Math.min(lo, D.bid); hi = Math.max(hi, D.ask); }
    if (pinned && SD?.map) SD.map.paths.forEach(P => P.pts.forEach(([, v]) => { lo = Math.min(lo, v); hi = Math.max(hi, v); }));
    if (!(hi > lo)) { hi = lo + (D?.pip || 1); }
    const padP = (hi - lo) * 0.06;
    lo -= padP; hi += padP;
    return { lo, hi, y: p => g.mainT + (hi - p) / (hi - lo) * (g.mainB - g.mainT), p: y => hi - (y - g.mainT) / (g.mainB - g.mainT) * (hi - lo) };
  }
  function niceStep(range, target) {
    const raw = range / target, mag = Math.pow(10, Math.floor(Math.log10(raw)));
    return [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || 10 * mag;
  }
  function fit(c) {
    const dpr = window.devicePixelRatio || 1, w = c.clientWidth, h = c.clientHeight;
    if (c.width !== Math.round(w * dpr) || c.height !== Math.round(h * dpr)) { c.width = Math.round(w * dpr); c.height = Math.round(h * dpr); }
    const ctx = c.getContext("2d");
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    return ctx;
  }

  // ------------------------------------------------------------------ drawing
  const draw = () => { cancelAnimationFrame(raf); raf = requestAnimationFrame(paint); };
  function paint() {
    sizeCanvas();
    const ctx = fit(cv), g = geom();
    ctx.clearRect(0, 0, g.W, g.H);
    ctx.fillStyle = "#fff"; ctx.fillRect(0, 0, g.W, g.H);
    paintNav();
    if (!B || !len()) return;
    const S = lastS = scaleY(g), bw = g.x1 / view.n, X = i => (i - view.s + 0.5) * bw, e = view.s + view.n;
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;

    // grid + price labels
    const step = niceStep(S.hi - S.lo, Math.max(3, Math.floor((g.mainB - g.mainT) / 55)));
    const ticks = [];
    for (let p = Math.ceil(S.lo / step) * step; p <= S.hi; p += step) ticks.push(p);
    ctx.strokeStyle = C.grid; ctx.lineWidth = 1;
    ticks.forEach(p => { const y = Math.round(S.y(p)) + .5; line(ctx, 0, y, g.x1, y); });
    const tStep = Math.max(1, Math.ceil(95 / bw));
    const tIdx = [];
    for (let i = view.s; i < e; i++) if (i % tStep === 0) tIdx.push(i);
    tIdx.forEach(i => { const x = Math.round(X(i)) + .5; line(ctx, x, g.mainT, x, g.volB); });

    const clipMain = () => { ctx.save(); ctx.beginPath(); ctx.rect(0, 0, g.x1, g.mainB); ctx.clip(); };
    clipMain();                                                  // a dragged price scale can push things past the price area
    // value area + POC
    const prof = on.prof ? profile(view.s, e, Math.max(24, Math.min(64, Math.floor((g.mainB - g.mainT) / 8)))) : null;
    if (prof) {
      ctx.fillStyle = C.va;
      ctx.fillRect(0, S.y(prof.vah), g.x1, S.y(prof.val) - S.y(prof.vah));
      ctx.setLineDash([5, 4]); ctx.strokeStyle = C.poc; ctx.globalAlpha = .7;
      line(ctx, 0, S.y(prof.pocPx), g.x1, S.y(prof.pocPx));
      ctx.setLineDash([]); ctx.globalAlpha = 1;
    }

    // order-book walls across the chart
    if (on.walls && A.walls.length) {
      A.walls.forEach(w => {
        const y = S.y(w.price);
        if (y < g.mainT || y > g.mainB) return;
        ctx.fillStyle = w.side === "buy" ? "rgba(26,127,55,.28)" : "rgba(207,34,46,.28)";
        ctx.fillRect(0, y - 3, g.x1, 6);
        tag(ctx, 4, y - 5, `${w.side === "buy" ? "Bid" : "Ask"} wall ${fmtVol(w.volume)} @ ${fmt(w.price)}`,
            w.side === "buy" ? C.bid : C.ask, "left", "bottom");
      });
    }

    // support / resistance and demand / supply zones (behind the candles)
    const band = (x0, x1, lo, hi, fill, stroke, dash) => {
      const y0 = Math.max(g.mainT, S.y(hi)), y1 = Math.min(g.mainB, S.y(lo));
      if (y1 <= g.mainT || y0 >= g.mainB || x1 <= x0) return null;
      ctx.fillStyle = fill; ctx.fillRect(x0, y0, x1 - x0, Math.max(2, y1 - y0));
      if (stroke) { ctx.strokeStyle = stroke; ctx.setLineDash(dash || []); ctx.strokeRect(x0 + .5, y0 + .5, x1 - x0 - 1, Math.max(2, y1 - y0) - 1); ctx.setLineDash([]); }
      return [y0, y1];
    };
    const zLabels = [];
    const zTag = (x, y, text, col, align) => {
      if (zLabels.some(u => Math.abs(u - y) < 13)) return;
      zLabels.push(y); tag(ctx, x, y, text, col, align, "middle");
    };
    if (on.sr) A.sr.forEach(z => {
      const col = z.kind === "res" ? Z.res : z.kind === "sup" ? Z.sup : "#57606a";
      const xa = Math.max(0, X(z.start) - bw / 2);
      const yy = band(xa, g.x1, z.lo, z.hi, z.kind === "res" ? "rgba(207,34,46,.10)" : z.kind === "sup" ? "rgba(26,127,55,.11)" : "rgba(87,96,106,.10)", col + "88", [2, 3]);
      if (yy) zTag(g.x1 - 4, (yy[0] + yy[1]) / 2, `${z.kind === "res" ? "Resistance" : z.kind === "sup" ? "Support" : "S/R at price"} ×${z.touches.length}`, col, "right");
    });
    if (on.sd) A.sd.forEach(z => {
      if (z.end != null && z.end < view.s) return;
      const col = z.kind === "dem" ? Z.dem : Z.sply, broken = z.end != null;
      const xa = Math.max(0, X(z.start) - bw / 2), xb = broken ? Math.min(g.x1, X(z.end)) : g.x1;
      const fill = z.kind === "dem" ? `rgba(10,127,140,${broken ? .07 : .2})` : `rgba(188,76,0,${broken ? .07 : .18})`;
      const yy = band(xa, xb, z.lo, z.hi, fill, broken ? null : col, []);
      if (yy && !broken && xa < g.x1 - 60) zTag(Math.max(xa + 4, 4), (yy[0] + yy[1]) / 2,
        `${z.kind === "dem" ? "Demand" : "Supply"} ${z.tests ? "tested " + z.tests + "×" : "fresh"}`, col, "left");
    });

    // liquidity pools
    if (on.liq) {
      const singles = { high: 0, low: 0 }, usedY = [];
      [...A.pools].reverse().forEach(p => {
        const strong = p.touches.length >= 2;
        if (!strong && (p.end != null || singles[p.side]++ >= 2)) return;   // single swings: only the 2 latest still resting
        const endI = p.end ?? len() - 1;
        if (endI < view.s || p.start >= e) return;
        const y = Math.round(S.y(p.price)) + .5;
        if (y < g.mainT || y > g.mainB) return;
        const xa = Math.max(0, X(p.start)), xb = p.end != null ? Math.min(g.x1, X(p.end)) : g.x1;
        const col = p.end != null ? C.swept : p.side === "high" ? C.liq : C.ssl;
        if (strong && p.end == null) {     // the zone where the resting stops sit
          const half = A.tol * 0.6, y0 = S.y(p.price + half), y1 = S.y(p.price - half);
          ctx.fillStyle = p.side === "high" ? "rgba(9,105,218,.10)" : "rgba(191,57,137,.10)";
          ctx.fillRect(xa, y0, xb - xa, Math.max(3, y1 - y0));
        }
        ctx.strokeStyle = col; ctx.lineWidth = strong ? 1.6 : 1;
        ctx.globalAlpha = strong ? 1 : .55;
        ctx.setLineDash(p.end != null ? [] : [6, 4]);
        line(ctx, xa, y, xb, y);
        ctx.setLineDash([]); ctx.lineWidth = 1;
        if (strong) p.touches.forEach(i => { if (i >= view.s && i < e) { ctx.fillStyle = col; ctx.beginPath(); ctx.arc(X(i), y, 2.5, 0, 7); ctx.fill(); } });
        ctx.globalAlpha = 1;
        if (p.end == null) {
          const ly = p.side === "high" ? y - 10 : y + 10;
          if (usedY.some(u => Math.abs(u - ly) < 14)) return;       // don't stack labels of nearby pools
          usedY.push(ly);
          const lbl = `${p.side === "high" ? "Buy-side" : "Sell-side"} liquidity${strong ? " ×" + p.touches.length : ""}`;
          tag(ctx, g.x1 - 4, p.side === "high" ? y - 3 : y + 3, lbl, col, "right", p.side === "high" ? "bottom" : "top");
        } else if (strong && p.end >= view.s && p.end < e) {
          cross(ctx, X(p.end), y, 4.5, p.result === "sweep" ? "#57606a" : col);
          tag(ctx, X(p.end) + 7, y, p.result === "sweep" ? "sweep" : "break", "#57606a", "left", "middle");
        }
      });
    }

    // liquidity tools: pools, swings, voids, delta profile zones, sweeps (behind the candles; markers come later)
    const LSd = liqSuite();
    lsHits = [];
    if (LSd) {
      const xL = i => Math.max(0, X(i) - bw / 2), xR = j => j == null ? g.x1 : Math.min(g.x1, X(j));
      const seen = (s, en) => (en ?? len() - 1) >= view.s && s < e;
      const hit = (x0, x1, yy, lines) => { if (yy) lsHits.push({ x0, x1, y0: yy[0] - 1, y1: yy[1] + 1, lines }); };
      const sideList = (arr, side, nLive, nDone) => { const a = arr.filter(z => z.side === side);
        return [...a.filter(z => z.end == null).slice(-nLive), ...a.filter(z => z.end != null && seen(z.start, z.end)).slice(-nDone)]; };
      if (on.lvoid) {
        const vs = LSd.voids;
        [...vs.filter(z => z.end == null).slice(-8), ...vs.filter(z => z.end != null && seen(z.start, z.end)).slice(-6)].forEach(z => {
          if (!seen(z.start, z.end)) return;
          const rgb = z.up ? "26,127,55" : "207,34,46", x0 = xL(z.start), x1 = xR(z.end);
          const all = band(x0, x1, z.bot, z.top, `rgba(${rgb},.05)`, `rgba(${rgb},.35)`, [1, 3]);
          const rt = z.up ? z.remTop : z.top, rb = z.up ? z.bot : z.remBot, open = (rt - rb) / (z.top - z.bot);
          const yy = z.end == null && rt > rb ? band(x0, x1, rb, rt, `rgba(${rgb},.16)`, null) : null;
          if (yy && x1 - x0 > 50) zTag(x1 - 4, (yy[0] + yy[1]) / 2, `${z.up ? "Bullish" : "Bearish"} void ${Math.round(open * 100)}% open`, z.up ? C.up : C.down, "right");
          hit(x0, x1, all, [`Liquidity void (${z.up ? "bullish" : "bearish"}) ${fmt(z.bot)} – ${fmt(z.top)}`,
            z.end == null ? `${Math.round(open * 100)}% still unfilled: ${fmt(rb)} – ${fmt(rt)}` : `filled ${fmtTime(B.t[z.end], true)}`,
            `left by ${z.endRun - z.start + 1} strong candle${z.endRun > z.start ? "s" : ""} from ${fmtTime(B.t[z.start], true)}`]);
        });
      }
      if (on.lpool) ["high", "low"].forEach(side => sideList(LSd.pools, side, 5, 4).forEach(p => {
        if (!seen(p.start, p.end)) return;
        const col = side === "high" ? C.liq : C.ssl, rgb = side === "high" ? "9,105,218" : "191,57,137", x0 = xL(p.start), x1 = xR(p.end);
        const yy = band(x0, x1, p.bot, p.top, `rgba(${rgb},${p.end == null ? .16 : .06})`, p.end == null ? col : null, [3, 2]);
        if (!yy) return;
        ctx.fillStyle = col;
        p.contacts.forEach(i => { if (i >= view.s && i < e) { ctx.beginPath(); ctx.arc(X(i), side === "high" ? yy[0] : yy[1], 2.5, 0, 7); ctx.fill(); } });
        const txt = `Pool ×${p.contacts.length} · vol ${fmtVol(p.vol)}`;
        if (p.end == null) zTag(g.x1 - 4, (yy[0] + yy[1]) / 2, txt, col, "right");
        hit(x0, x1, yy, [`Liquidity pool (${side === "high" ? "highs: buy-side" : "lows: sell-side"}) ${fmt(p.bot)} – ${fmt(p.top)}`,
          `${p.contacts.length} wick contacts · volume ${fmtVol(p.vol)}`,
          p.end == null ? "still resting (no close beyond it yet)" : `closed through ${fmtTime(B.t[p.end], true)}`]);
      }));
      if (on.lswing) ["high", "low"].forEach(side => sideList(LSd.swings, side, 6, 4).forEach(s => {
        if (!seen(s.start, s.end)) return;
        const col = side === "high" ? C.down : C.up, rgb = side === "high" ? "207,34,46" : "26,127,55", x0 = X(s.start), x1 = xR(s.end);
        const yy = band(x0, x1, s.bot, s.top, `rgba(${rgb},${s.end == null ? .10 : .04})`, null);
        const y = Math.round(S.y(s.level)) + .5;
        if (y > g.mainT && y < g.mainB) {
          ctx.strokeStyle = col; ctx.lineWidth = s.end == null ? 1.4 : 1; ctx.setLineDash(s.end == null ? [] : [5, 4]);
          line(ctx, x0, y, x1, y); ctx.setLineDash([]); ctx.lineWidth = 1;
          if (s.start >= view.s) tag(ctx, x0, side === "high" ? y - 4 : y + 4, `${s.count} · ${fmtVol(s.vol)}`, col, "center", side === "high" ? "bottom" : "top");
        }
        hit(x0, x1, yy, [`Liquidity swing ${side} ${fmt(s.level)} (${fmtTime(B.t[s.start], true)})`,
          `price came back into the swing area ${s.count}× (separate visits)`,
          `volume traded inside the area ≈ ${fx(s.vol)} (each candle's share of its range inside it)`,
          s.end == null ? "not broken yet" : `broken ${fmtTime(B.t[s.end], true)} (${side === "high" ? "bullish" : "bearish"})`]);
      }));
      if (on.ldp) LSd.ldp.forEach(z => {
        if (!seen(z.start, z.end)) return;
        const bsl = z.side === "high", col = bsl ? C.liq : C.ssl, x0 = xL(z.start), x1 = xR(z.end), qh = (z.top - z.bot) / 4, swept = z.end != null;
        const ds = z.buy.map((b, q) => b - z.sell[q]), mx = Math.max(1e-12, ...ds.map(Math.abs));
        ds.forEach((d, q) => {
          const qt = bsl ? z.top - q * qh : z.bot + (q + 1) * qh;
          band(x0, x1, qt - qh, qt, `rgba(${d >= 0 ? "26,127,55" : "207,34,46"},${((swept ? .04 : .08) + Math.abs(d) / mx * (swept ? .12 : .32)).toFixed(3)})`, null);
        });
        const yy = band(x0, x1, z.bot, z.top, "rgba(0,0,0,0)", col, swept ? [4, 3] : []);
        const net = ds.reduce((s, x) => s + x, 0), sgn = x => (x >= 0 ? "+" : "−") + fmtVol(Math.abs(x));
        if (yy && !swept) zTag(x1 - 4, (yy[0] + yy[1]) / 2, `${bsl ? "BSL" : "SSL"} ${Math.round(z.health * 100)}% · Δ ${sgn(net)}`, col, "right");
        hit(x0, x1, yy, [`${bsl ? "Buy-side" : "Sell-side"} liquidity zone ${fmt(z.bot)} – ${fmt(z.top)}`,
          `health ${Math.round(z.health * 100)}% (volume used ${fmtVol(z.used)} of ${fmtVol(z.cap)})${swept ? " · swept " + fmtTime(B.t[z.end], true) : ""}`,
          ...ds.map((d, q) => `slice ${q + 1}${q === 0 ? " (outer edge)" : q === 3 ? " (inner)" : ""}: buy ${fmtVol(z.buy[q])} · sell ${fmtVol(z.sell[q])} · Δ ${sgn(d)}`),
          FLOW?.real ? "delta from Binance taker volume" : "delta estimated from tick volume"]);
      });
      if (on.lsweep) LSd.sweeps.forEach(s => {
        if (!seen(s.start, s.end ?? s.i)) return;
        const col = s.bull ? C.up : C.down, rgb = s.bull ? "26,127,55" : "207,34,46", y = Math.round(S.y(s.level)) + .5;
        if (y > g.mainT && y < g.mainB) {
          ctx.strokeStyle = col; ctx.setLineDash(s.kind === "wick" ? [2, 3] : [6, 4]);
          line(ctx, X(s.start), y, Math.min(g.x1, X(s.i)), y); ctx.setLineDash([]);
        }
        if (s.i >= e) return;
        const yy = band(X(s.i), xR(s.end), Math.min(s.level, s.tip), Math.max(s.level, s.tip), `rgba(${rgb},.15)`, null);
        hit(X(s.i), xR(s.end), yy, [`Liquidity sweep (${s.bull ? "bullish" : "bearish"}, ${s.kind === "wick" ? "wick" : "breakout + retest"})`,
          `swing ${s.side} ${fmt(s.level)} → wick ${fmt(s.tip)} on ${fmtTime(B.t[s.i], true)}`]);
      });
    }

    // candles (zoomed in with the footprint layer on: each candle becomes a column of buy × sell volume by price)
    const cw = Math.max(1, Math.min(18, bw * 0.68));
    const foot = on.foot && bw >= FP_MIN_BW;
    fpHits = [];
    if (on.foot) {
      ctx.fillStyle = C.axis; ctx.textAlign = "left"; ctx.textBaseline = "top";
      if (!foot) ctx.fillText(`Footprint: zoom in to about ${Math.floor(g.x1 / FP_MIN_BW)} candles or fewer (mouse wheel)`, 4, 4);
      else {
        wantFoot(B.t[view.s], B.t[e - 1] + TF_SEC[tf]);
        ctx.fillText(FP.data ? `Footprint · ${FP.data.source}: ${FP.data.detail} · sell × buy${FP.data.proxy ? " (proxy for gold)" : FP.data.real ? "" : " (estimated)"}`
                             : FP.err ? `Footprint unavailable: ${FP.err}` : "Footprint · loading…", 4, 4);
      }
    }
    if (foot && FP.data) {
      const step = niceStep(15 * (S.hi - S.lo) / (g.mainB - g.mainT), 1);
      ctx.save(); ctx.beginPath(); ctx.rect(0, g.mainT - 4, g.x1, g.mainB - g.mainT + 8); ctx.clip();
      for (let i = view.s; i < e; i++) {
        const rows = footRows(i, step), up = B.c[i] >= B.o[i], xc = X(i), col = up ? C.up : C.down;
        const x0 = xc - bw * .47, x1 = xc + bw * .47, cx0 = x0 + 7;
        // thin candle at the left edge of the column
        ctx.strokeStyle = col; ctx.fillStyle = col; line(ctx, x0 + 2.5, S.y(B.h[i]), x0 + 2.5, S.y(B.l[i]));
        const by0 = S.y(Math.max(B.o[i], B.c[i])), by1 = S.y(Math.min(B.o[i], B.c[i]));
        ctx.fillRect(x0 + .5, by0, 4, Math.max(1, by1 - by0));
        if (!rows || !rows.size) continue;
        const ks = [...rows.keys()].sort((a, b) => a - b);
        let maxD = 1e-9, poc = ks[0], tb = 0, ts = 0;
        ks.forEach(k => { const [bu, se] = rows.get(k); maxD = Math.max(maxD, Math.abs(bu - se)); tb += bu; ts += se;
                          const [pb, ps] = rows.get(poc); if (bu + se > pb + ps) poc = k; });
        const w = x1 - cx0, mid = cx0 + w / 2;
        ks.forEach(k => {
          const [bu, se] = rows.get(k), yT = S.y((k + 1) * step), yB = S.y(k * step), h = yB - yT, d = bu - se;
          ctx.globalAlpha = .1 + .45 * Math.abs(d) / maxD;
          ctx.fillStyle = d >= 0 ? C.up : C.down; ctx.fillRect(cx0, yT + .5, w, h - 1);
          ctx.globalAlpha = 1;
          if (k === poc) { ctx.strokeStyle = C.poc; ctx.lineWidth = 1.5; ctx.strokeRect(cx0 + .5, yT + 1, w - 1, h - 2); ctx.lineWidth = 1; }
          fpHits.push({ i, x0: cx0, x1, y0: yT, y1: yB, lo: k * step, hi: (k + 1) * step, buy: bu, sell: se });
          if (h < 9) return;
          // diagonal imbalance: buying here vs selling one row lower (and the reverse) at 3 : 1 or more
          const below = rows.get(k - 1), above = rows.get(k + 1);
          const bImb = bu > 0 && below && bu >= 3 * below[1], sImb = se > 0 && above && se >= 3 * above[0];
          ctx.textBaseline = "middle"; ctx.font = `${Math.min(11, h - 2)}px ${getComputedStyle(document.body).fontFamily}`;
          const ym = yT + h / 2;
          if (w >= 62) {
            ctx.textAlign = "right"; ctx.fillStyle = sImb ? "#a40e26" : "#24292f"; ctx.font = (sImb ? "bold " : "") + ctx.font.replace(/^bold /, "");
            ctx.fillText(fq(se), mid - 5, ym);
            ctx.textAlign = "center"; ctx.fillStyle = "#8c959f"; ctx.font = ctx.font.replace(/^bold /, ""); ctx.fillText("×", mid, ym);
            ctx.textAlign = "left"; ctx.fillStyle = bImb ? "#116329" : "#24292f"; ctx.font = (bImb ? "bold " : "") + ctx.font;
            ctx.fillText(fq(bu), mid + 5, ym);
          } else {
            ctx.textAlign = "center"; ctx.fillStyle = "#24292f"; ctx.fillText((d >= 0 ? "+" : "−") + fq(Math.abs(d)), mid, ym);
          }
          ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
        });
        // candle delta under the column
        const dd = tb - ts, yl = S.y(ks[0] * step) + 3;
        ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.font = "bold 11px " + getComputedStyle(document.body).fontFamily;
        ctx.fillStyle = dd >= 0 ? "#116329" : "#a40e26";
        ctx.fillText(`Δ ${dd >= 0 ? "+" : "−"}${fq(Math.abs(dd))}`, mid, yl);
        ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
      }
      ctx.restore();
    }
    if (!(foot && FP.data)) for (let i = view.s; i < e; i++) {
      const up = B.c[i] >= B.o[i], x = Math.round(X(i)) + .5, col = up ? C.up : C.down;
      ctx.strokeStyle = col; ctx.fillStyle = col;
      line(ctx, x, S.y(B.h[i]), x, S.y(B.l[i]));
      const y0 = S.y(Math.max(B.o[i], B.c[i])), y1 = S.y(Math.min(B.o[i], B.c[i]));
      ctx.globalAlpha = i === len() - 1 ? .65 : 1;
      ctx.fillRect(x - cw / 2, y0, cw, Math.max(1, y1 - y0));
      ctx.globalAlpha = 1;
    }

    // indicators: VWAP (dashed) and the two EMAs, each labelled at the right edge
    if (len() && indOn().length) {
      const iv = indVals(), labels = [];
      ctx.save(); ctx.beginPath(); ctx.rect(0, g.mainT - 4, g.x1, g.mainB - g.mainT + 8); ctx.clip();
      indOn().forEach(k => {
        const vals = iv[k];
        ctx.strokeStyle = IND_COL[k]; ctx.lineWidth = k === "vwap" ? 1.6 : 1.8; ctx.setLineDash(k === "vwap" ? [6, 4] : []);
        ctx.beginPath();
        let pen = false, last = null;
        for (let i = Math.max(0, view.s - 1); i < Math.min(len(), e + 1); i++) {
          const v = vals[i];
          if (v == null) { pen = false; continue; }
          // VWAP restarts each session: don't join the old session's line to the new one
          if (k === "vwap" && pen && sessionStart(i)) pen = false;
          pen ? ctx.lineTo(X(i), S.y(v)) : ctx.moveTo(X(i), S.y(v));
          pen = true; if (i < e) last = v;
        }
        ctx.stroke(); ctx.setLineDash([]);
        if (last != null) labels.push([k, last]);
      });
      ctx.restore(); ctx.lineWidth = 1;
      labels.sort((a, b) => S.y(a[1]) - S.y(b[1]));
      let prevY = -Infinity;
      labels.forEach(([k, v]) => {
        const y = Math.max(S.y(v), prevY + 14); prevY = y;
        if (y > g.mainT && y < g.mainB) tag(ctx, g.x1 - 4, y, `${indName(k)} ${fmt(v)}`, IND_COL[k], "right", "middle", true);
      });
    }

    // strategy lines + signals
    if (SD) {
      ctx.save();
      ctx.beginPath(); ctx.rect(0, g.mainT - 4, g.x1, g.mainB - g.mainT + 8); ctx.clip();
      Object.values(SD.overlays).forEach((vals, j) => {
        ctx.strokeStyle = OV_COLS[j % OV_COLS.length]; ctx.lineWidth = 1.8; ctx.beginPath();
        let pen = false;
        SD.t.forEach((t, k) => {
          const i = idxOf(t), v = vals[k];
          if (i == null || v == null || i < view.s - 1 || i > e) { pen = false; return; }
          const x = X(i);
          pen ? ctx.lineTo(x, S.y(v)) : ctx.moveTo(x, S.y(v));
          pen = true;
        });
        ctx.stroke();
      });
      ctx.lineWidth = 1;
      sigs().forEach(s => {
        if (s.i < view.s - 12 || s.i >= e) return;
        const x = X(s.i), buy = s.side === "buy", col = buy ? C.up : C.down;
        if (s.sl != null || s.tp != null) {
          const xb = Math.min(g.x1, X(Math.min(s.i + 10, len() - 1)) + bw / 2);
          ctx.setLineDash([4, 3]);
          if (s.sl != null) { ctx.strokeStyle = C.down; line(ctx, x, S.y(s.sl), xb, S.y(s.sl)); }
          if (s.tp != null) { ctx.strokeStyle = C.up; line(ctx, x, S.y(s.tp), xb, S.y(s.tp)); }
          ctx.setLineDash([]);
        }
        if (s.i < view.s) return;
        const y = buy ? S.y(B.l[s.i]) + 10 : S.y(B.h[s.i]) - 10;
        tri(ctx, x, y, 6, col, !buy);
        tag(ctx, x, buy ? y + 8 : y - 8, buy ? "BUY" : "SELL", col, "center", buy ? "top" : "bottom");
      });
      ctx.restore();
    }

    ctx.restore();
    // strategy indicator panels (between the candles and the volume)
    const panelAxis = [];
    g.panels.forEach((P, j) => {
      if (P.name === CVD_PANEL) return drawCvd(P);
      const d = SD.panels[P.name], vals = d.values;
      let lo = d.range?.[0], hi = d.range?.[1];
      if (lo == null || hi == null) {
        lo = Infinity; hi = -Infinity;
        SD.t.forEach((t, k) => { const i = idxOf(t), v = vals[k]; if (i != null && i >= view.s && i < e && v != null) { lo = Math.min(lo, v); hi = Math.max(hi, v); } });
        if (!(hi > lo)) { lo = (isFinite(lo) ? lo : 0) - 1; hi = lo + 2; }
      }
      const PY = v => P.bot - (v - lo) / (hi - lo) * (P.bot - P.top - 4) - 2;
      ctx.fillStyle = "#fbfcfd"; ctx.fillRect(0, P.top, g.x1, IND_H);
      ctx.strokeStyle = C.line; line(ctx, 0, P.top - GAP / 2 + .5, g.x1, P.top - GAP / 2 + .5);
      ctx.setLineDash([3, 3]); ctx.strokeStyle = "#8c959f";
      (d.levels || []).forEach(v => { if (v >= lo && v <= hi) { line(ctx, 0, PY(v), g.x1, PY(v)); } });
      ctx.setLineDash([]);
      ctx.save(); ctx.beginPath(); ctx.rect(0, P.top, g.x1, IND_H); ctx.clip();
      ctx.strokeStyle = OV_COLS[(Object.keys(SD.overlays).length + j) % OV_COLS.length]; ctx.lineWidth = 1.6; ctx.beginPath();
      let pen = false, last = null;
      SD.t.forEach((t, k) => {
        const i = idxOf(t), v = vals[k];
        if (i == null || v == null || i < view.s - 1 || i > e) { pen = false; return; }
        pen ? ctx.lineTo(X(i), PY(v)) : ctx.moveTo(X(i), PY(v)); pen = true; last = v;
      });
      ctx.stroke(); ctx.restore(); ctx.lineWidth = 1;
      ctx.fillStyle = C.axis; ctx.textAlign = "left"; ctx.textBaseline = "top";
      ctx.fillText(`${P.name}${last != null ? "  " + (+last.toFixed(2)) : ""}${(d.levels || []).length ? "  · lines " + d.levels.join(" / ") : ""}`, 4, P.top + 2);
      panelAxis.push([P, hi, lo]);
    });

    // CVD panel: dark card, glowing line over a fading area fill, hover dot with a value card
    function drawCvd(P) {
      const cv = cvdVals(view.s, e), H = P.bot - P.top, MINT = "#3fe0b0", font = getComputedStyle(document.body).fontFamily;
      const bg = ctx.createLinearGradient(0, P.top, 0, P.bot);
      bg.addColorStop(0, "#12323a"); bg.addColorStop(1, "#0a1b1f");
      ctx.fillStyle = bg; ctx.beginPath(); ctx.roundRect(1, P.top, g.x1 - 2, H, 8); ctx.fill();
      ctx.textBaseline = "top"; ctx.textAlign = "left";
      if (!cv) { ctx.fillStyle = "rgba(255,255,255,.6)"; ctx.font = "11px " + font;
                 ctx.fillText("CVD · no buy/sell volume for these candles", 12, P.top + 8); return; }
      let lo = 0, hi = 0, last = null;
      for (let i = view.s; i < e; i++) if (cv[i] != null) { lo = Math.min(lo, cv[i]); hi = Math.max(hi, cv[i]); last = cv[i]; }
      if (!(hi > lo)) hi = lo + 1;
      const pT = P.top + 30, pB = P.bot - 10;                  // plot area under the title row
      const pad = (hi - lo) * .06; lo -= pad; hi += pad;
      const PY = v => pB - (v - lo) / (hi - lo) * (pB - pT);
      const sv = v => (v < 0 ? "−" : v > 0 ? "+" : "") + fmtVol(Math.abs(v));
      ctx.save(); ctx.beginPath(); ctx.roundRect(1, P.top, g.x1 - 2, H, 8); ctx.clip();
      // faint grid: 4 value lines labelled on the left, time lines from the main chart
      ctx.strokeStyle = "rgba(255,255,255,.06)"; ctx.lineWidth = 1;
      tIdx.forEach(i => { const x = Math.round(X(i)) + .5; line(ctx, x, pT, x, pB); });
      ctx.font = "10px " + font; ctx.textBaseline = "middle"; ctx.fillStyle = "rgba(255,255,255,.45)";
      const gs = niceStep(hi - lo, 4);
      for (let v = Math.ceil(lo / gs) * gs; v <= hi; v += gs) {
        const y = Math.round(PY(v)) + .5;
        ctx.strokeStyle = v === 0 ? "rgba(255,255,255,.22)" : "rgba(255,255,255,.06)";
        ctx.setLineDash(v === 0 ? [4, 4] : []); line(ctx, 44, y, g.x1, y); ctx.setLineDash([]);
        ctx.fillText(Math.abs(v) < gs / 2 ? "0" : sv(v), 10, y);
      }
      // segments between restarts: area fill fading to the bottom, then the glowing line
      const segs = []; let cur = null;
      for (let i = view.s; i < e; i++) {
        if (cv[i] == null || cvdRestart(i)) cur = null;
        if (cv[i] == null) continue;
        if (!cur) segs.push(cur = []);
        cur.push([X(i), PY(cv[i])]);
      }
      const area = ctx.createLinearGradient(0, pT, 0, pB);
      area.addColorStop(0, "rgba(63,224,176,.32)"); area.addColorStop(1, "rgba(63,224,176,0)");
      segs.forEach(sg => {
        ctx.beginPath(); sg.forEach(([x, y], k) => k ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
        ctx.lineTo(sg[sg.length - 1][0], P.bot); ctx.lineTo(sg[0][0], P.bot); ctx.closePath();
        ctx.fillStyle = area; ctx.fill();
      });
      ctx.strokeStyle = MINT; ctx.lineWidth = 2; ctx.lineJoin = "round";
      ctx.shadowColor = "rgba(63,224,176,.8)"; ctx.shadowBlur = 8;
      segs.forEach(sg => { ctx.beginPath(); sg.forEach(([x, y], k) => k ? ctx.lineTo(x, y) : ctx.moveTo(x, y)); ctx.stroke(); });
      ctx.shadowBlur = 0; ctx.lineWidth = 1;
      // hover: glowing dot on the line, dashed guide to the left, value card
      const hv = mouse && !drag && mouse.x < g.x1 && mouse.y < g.volB
        ? Math.max(view.s, Math.min(e - 1, view.s + Math.floor(mouse.x / bw))) : null;
      if (hv != null && cv[hv] != null) {
        const x = X(hv), y = PY(cv[hv]);
        ctx.setLineDash([3, 4]); ctx.strokeStyle = "rgba(255,255,255,.35)"; line(ctx, 44, Math.round(y) + .5, x, Math.round(y) + .5); ctx.setLineDash([]);
        ctx.fillStyle = "rgba(63,224,176,.25)"; ctx.beginPath(); ctx.arc(x, y, 9, 0, Math.PI * 2); ctx.fill();
        ctx.shadowColor = MINT; ctx.shadowBlur = 12; ctx.fillStyle = "#eafff8";
        ctx.beginPath(); ctx.arc(x, y, 4, 0, Math.PI * 2); ctx.fill(); ctx.shadowBlur = 0;
        const t1 = "CVD " + sv(cv[hv]), t2 = fmtTime(B.t[hv], true);
        ctx.font = "bold 12px " + font; const w1 = ctx.measureText(t1).width;
        ctx.font = "10px " + font; const w2 = ctx.measureText(t2).width;
        const cw_ = Math.max(w1, w2) + 20, ch = 38;
        let bx = x + 14, by = Math.max(P.top + 4, Math.min(y - ch - 6, P.bot - ch - 4));
        if (bx + cw_ > g.x1 - 4) bx = x - 14 - cw_;
        ctx.fillStyle = "rgba(14,44,48,.94)"; ctx.strokeStyle = "rgba(63,224,176,.55)";
        ctx.beginPath(); ctx.roundRect(bx, by, cw_, ch, 6); ctx.fill(); ctx.stroke();
        ctx.textAlign = "left"; ctx.textBaseline = "top";
        ctx.font = "bold 12px " + font; ctx.fillStyle = "#ffffff"; ctx.fillText(t1, bx + 10, by + 6);
        ctx.font = "10px " + font; ctx.fillStyle = "rgba(255,255,255,.55)"; ctx.fillText(t2, bx + 10, by + 22);
      }
      ctx.restore();
      // title row: name, current value, then what it is
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.font = "600 12px " + font; ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.fillText("CVD", 12, P.top + 15);
      ctx.font = "bold 15px " + font; ctx.fillStyle = "#ffffff";
      const vt = last != null ? sv(last) : "–"; ctx.fillText(vt, 44, P.top + 15);
      const vw = ctx.measureText(vt).width;
      const rs = { day: "restarts 05:30 IST (00:00 UTC)", week: "restarts Monday 05:30 IST (00:00 UTC)", view: "from the left edge" }[ind.cvdReset];
      ctx.font = "10px " + font; ctx.fillStyle = "rgba(255,255,255,.5)";
      ctx.fillText(`${rs} · ${FLOW?.real ? "Binance taker volume" : "estimated from tick volume"}`, 44 + vw + 10, P.top + 15);
      ctx.font = "11px " + font;
    }

    // volume panel: gradient bars (full colour at or above the average, faded below), smooth average line over a soft fill,
    // a dot over spikes (2x average), header with the hovered (or last) candle's volume against its average
    let vmax = 0;
    for (let i = view.s; i < e; i++) vmax = Math.max(vmax, B.v[i], A.avgV[i] || 0);
    const vTop = g.volT + 20, VY = x => g.volB - (vmax ? x / vmax : 0) * (g.volB - vTop);
    ctx.fillStyle = "#fafbfc"; ctx.fillRect(0, g.volT, g.x1, g.volB - g.volT);
    ctx.strokeStyle = C.grid; [0.5, 1].forEach(f => { const y = Math.round(VY(vmax * f)) + .5; line(ctx, 0, y, g.x1, y); });
    const flag = {};
    A.events.forEach(ev => { if ((ev.type === "abs" && on.abs) || (ev.type === "exh" && on.exh)) flag[ev.i] = ev.type; });
    const vg = (rgb, a0, a1) => { const gr = ctx.createLinearGradient(0, vTop, 0, g.volB); gr.addColorStop(0, `rgba(${rgb},${a0})`); gr.addColorStop(1, `rgba(${rgb},${a1})`); return gr; };
    const VG = { upHi: vg("26,127,55", .95, .5), upLo: vg("26,127,55", .38, .12), dnHi: vg("207,34,46", .95, .5), dnLo: vg("207,34,46", .38, .12) };
    const vHov = mouse && !drag && !axDrag && mouse.x < g.x1 && mouse.y > g.mainT && mouse.y < g.volB
      ? Math.max(view.s, Math.min(e - 1, view.s + Math.floor(mouse.x / bw))) : null;
    const vbw = Math.max(1, Math.min(cw, bw - 1));
    for (let i = view.s; i < e; i++) {
      const up = B.c[i] >= B.o[i], big = A.avgV[i] && B.v[i] >= A.avgV[i], y = VY(B.v[i]), hgt = g.volB - y;
      if (hgt < .5) continue;
      ctx.fillStyle = flag[i] === "abs" ? C.abs : flag[i] === "exh" ? C.exh : VG[(up ? "up" : "dn") + (big ? "Hi" : "Lo")];
      ctx.beginPath(); ctx.roundRect(X(i) - vbw / 2, y, vbw, hgt, vbw >= 4 ? [2, 2, 0, 0] : 0); ctx.fill();
      if (i === vHov) { ctx.strokeStyle = "rgba(31,35,40,.55)"; ctx.stroke(); }
      if (A.avgV[i] && B.v[i] >= 2 * A.avgV[i] && i < len() - 1) {
        ctx.fillStyle = up ? C.up : C.down; ctx.beginPath(); ctx.arc(X(i), Math.max(vTop - 4, y - 4), 2.2, 0, 7); ctx.fill();
      }
    }
    const vpts = [];
    for (let i = view.s; i < e; i++) if (A.avgV[i]) vpts.push([X(i), VY(A.avgV[i])]);
    if (vpts.length > 1) {
      const trace = () => { ctx.moveTo(vpts[0][0], vpts[0][1]);
        for (let k = 1; k < vpts.length - 1; k++) ctx.quadraticCurveTo(vpts[k][0], vpts[k][1], (vpts[k][0] + vpts[k + 1][0]) / 2, (vpts[k][1] + vpts[k + 1][1]) / 2);
        ctx.lineTo(vpts[vpts.length - 1][0], vpts[vpts.length - 1][1]); };
      const af = ctx.createLinearGradient(0, vTop, 0, g.volB); af.addColorStop(0, "rgba(191,135,0,.20)"); af.addColorStop(1, "rgba(191,135,0,0)");
      ctx.beginPath(); trace(); ctx.lineTo(vpts[vpts.length - 1][0], g.volB); ctx.lineTo(vpts[0][0], g.volB); ctx.closePath();
      ctx.fillStyle = af; ctx.fill();
      ctx.beginPath(); trace(); ctx.strokeStyle = "#bf8700"; ctx.lineWidth = 2; ctx.lineJoin = "round"; ctx.stroke(); ctx.lineWidth = 1;
      const [lx, ly] = vpts[vpts.length - 1];
      ctx.fillStyle = "#fff"; ctx.strokeStyle = "#bf8700"; ctx.lineWidth = 2; ctx.beginPath(); ctx.arc(lx, ly, 3, 0, 7); ctx.fill(); ctx.stroke(); ctx.lineWidth = 1;
    }
    {                                                            // header
      const k = vHov ?? e - 1, vk = B.v[k], ak = A.avgV[k], ff = getComputedStyle(document.body).fontFamily;
      let x = 6; const y = g.volT + 10;
      ctx.textAlign = "left"; ctx.textBaseline = "middle";
      ctx.font = "600 11px " + ff; ctx.fillStyle = C.text; ctx.fillText("Tick volume", x, y); x += ctx.measureText("Tick volume").width + 8;
      ctx.font = "700 12px " + ff; ctx.fillText(fmtVol(vk), x, y); x += ctx.measureText(fmtVol(vk)).width + 6;
      if (ak) {
        const r = vk / ak, txt = `${r.toFixed(1)}× avg`;
        ctx.font = "600 10.5px " + ff; const w = ctx.measureText(txt).width + 10;
        ctx.fillStyle = r >= 2 ? "#fff8c5" : r >= 1 ? "#dafbe1" : "#eaeef2";
        ctx.beginPath(); ctx.roundRect(x, y - 8, w, 16, 8); ctx.fill();
        ctx.fillStyle = r >= 2 ? "#7d4e00" : r >= 1 ? "#116329" : "#57606a"; ctx.fillText(txt, x + 5, y + .5); x += w + 8;
      }
      ctx.font = "11px " + ff; ctx.fillStyle = C.axis;
      ctx.fillText(`${vHov != null ? fmtTime(B.t[k], true) : "last candle"} · avg ${ak ? fmtVol(ak) : "–"} · max ${fmtVol(vmax)}`, x, y);
      const key = `${W_AVG}-candle average   ● 2× spike   faded = below average`;
      const kw = ctx.measureText(key).width;
      if (x + ctx.measureText("x".repeat(40)).width + kw < g.x1) {
        const kx = g.x1 - kw - 6;
        ctx.strokeStyle = "#bf8700"; ctx.lineWidth = 2; line(ctx, kx - 18, y, kx - 4, y); ctx.lineWidth = 1;
        ctx.fillText(key, kx, y);
      }
    }
    ctx.strokeStyle = C.line; line(ctx, 0, g.volT - GAP / 2 + .5, g.x1, g.volT - GAP / 2 + .5);

    // markers
    clipMain();
    A.events.forEach(ev => {
      if (ev.i < view.s || ev.i >= e) return;
      const x = X(ev.i), above = ev.side === "sell";
      const base = above ? S.y(B.h[ev.i]) - 8 : S.y(B.l[ev.i]) + 8;
      if (ev.type === "abs" && on.abs) diamond(ctx, x, base, 5, C.abs);
      if (ev.type === "exh" && on.exh) tri(ctx, x, base + (above ? -12 : 12), 6, C.exh, above);
    });

    // liquidity tool markers: a thick line on each sweep candle, ABS / EXH / REJ bubbles on delta zones
    if (LSd) {
      if (on.lsweep) LSd.sweeps.forEach(s => {
        if (s.i < view.s || s.i >= e) return;
        ctx.strokeStyle = s.bull ? C.up : C.down; ctx.lineWidth = 3;
        line(ctx, X(s.i), S.y(s.level), X(s.i), S.y(s.tip)); ctx.lineWidth = 1;
      });
      if (on.ldp) LSd.events.forEach(ev => {
        if (ev.type !== "ldp" || ev.i < view.s || ev.i >= e) return;
        const above = ev.side === "sell", y = above ? S.y(B.h[ev.i]) - 14 : S.y(B.l[ev.i]) + 14;
        ctx.font = "600 10px " + getComputedStyle(document.body).fontFamily;
        const w = ctx.measureText(ev.kind).width + 8, col = ev.kind === "REJ" ? (above ? C.down : C.up) : ev.kind === "ABS" ? C.abs : C.exh;
        ctx.fillStyle = col; ctx.beginPath(); ctx.roundRect(X(ev.i) - w / 2, y - 7, w, 14, 7); ctx.fill();
        ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(ev.kind, X(ev.i), y + .5);
        ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
      });
    }

    ctx.restore();
    // economic news: a dashed line through the release candle and a flag at the top (hover = details)
    newsHits = [];
    newsGroups().forEach(gp => {
      if (gp.i < view.s || gp.i >= e) return;
      const x = Math.round(X(gp.i)) + .5, top = gp.list[0], col = NEWS_COL[top.impact] || "#8c959f";
      const up = Date.parse(top.time) > Date.now();
      ctx.strokeStyle = col; ctx.globalAlpha = up ? .9 : .45; ctx.setLineDash([2, 3]);
      line(ctx, x, g.mainT + 16, x, g.volB); ctx.setLineDash([]); ctx.globalAlpha = 1;
      const txt = top.impact[0] + (gp.list.length > 1 ? gp.list.length : "");
      ctx.font = "700 10px " + getComputedStyle(document.body).fontFamily;
      const w = Math.max(15, ctx.measureText(txt).width + 7), y0 = g.mainT;
      ctx.fillStyle = col; ctx.fillRect(x - w / 2, y0, w, 15);
      if (up) { ctx.strokeStyle = "#fff"; ctx.setLineDash([2, 2]); ctx.strokeRect(x - w / 2 + 1.5, y0 + 1.5, w - 3, 12); ctx.setLineDash([]); }
      ctx.fillStyle = "#fff"; ctx.textAlign = "center"; ctx.textBaseline = "middle"; ctx.fillText(txt, x, y0 + 8);
      ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
      newsHits.push({ x0: x - Math.max(w / 2, 6), x1: x + Math.max(w / 2, 6), y0: y0 - 2, y1: y0 + 17, line: x, ...gp });
    });

    paintMap(ctx, g, S, X);                                      // strategy price map + projected paths
    if (SD?.map || !$("#pmCard").hidden) paintPM();
    // live price
    if (D) {
      clipMain();
      ctx.setLineDash([3, 3]);
      ctx.strokeStyle = C.ask; ctx.globalAlpha = .35; line(ctx, 0, S.y(D.ask), g.x1, S.y(D.ask)); ctx.globalAlpha = 1;
      const up = B.c[len() - 1] >= B.o[len() - 1];
      ctx.strokeStyle = up ? C.up : C.down; line(ctx, 0, S.y(D.bid), g.x1, S.y(D.bid));
      ctx.setLineDash([]);
      ctx.restore();
    }

    // price axis
    ctx.fillStyle = "#fff"; ctx.fillRect(g.axX, 0, AX, g.H);
    ctx.strokeStyle = C.line; line(ctx, g.axX + .5, 0, g.axX + .5, g.H);
    ctx.fillStyle = C.axis; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    panelAxis.forEach(([P, hi, lo, vol]) => { const f = v => vol ? (v < 0 ? "−" : "") + fmtVol(Math.abs(v)) : String(+v.toFixed(2));
      ctx.fillText(f(hi), g.axX + 6, P.top + 8); ctx.fillText(f(lo), g.axX + 6, P.bot - 8); });
    ticks.forEach(p => { const y = S.y(p); if (y > g.mainT - 4 && y < g.mainB + 4) ctx.fillText(fmt(p), g.axX + 6, y); });
    if (D) {
      const up = B.c[len() - 1] >= B.o[len() - 1], yb = S.y(D.bid);
      if (yb >= g.mainT && yb <= g.mainB) axisTag(ctx, g, yb, fmt(D.bid), up ? C.up : C.down);
      else {                                                     // live price off-screen: pin it to the edge with an arrow
        const ye = yb < g.mainT ? g.mainT + 8 : g.mainB - 8;
        axisTag(ctx, g, ye, (yb < g.mainT ? "▲ " : "▼ ") + fmt(D.bid), up ? C.up : C.down);
      }
    }
    paintOrder(ctx, g, S);                                       // order panel: entry / SL / TP lines
    if (yMan.on) {                                               // manual price scale: an "Auto" button resets it
      const b = autoBtn(g), hov = mouse && mouse.x >= b.x0 && mouse.x <= b.x1 && mouse.y >= b.y0 && mouse.y <= b.y1;
      ctx.fillStyle = hov ? "#0969da" : "#ddf4ff"; ctx.strokeStyle = "#0969da";
      ctx.beginPath(); ctx.roundRect(b.x0, b.y0, b.x1 - b.x0, b.y1 - b.y0, 4); ctx.fill(); ctx.stroke();
      ctx.fillStyle = hov ? "#fff" : "#0969da"; ctx.textAlign = "center"; ctx.textBaseline = "middle";
      ctx.font = "600 10.5px " + getComputedStyle(document.body).fontFamily;
      ctx.fillText("↺ Auto", (b.x0 + b.x1) / 2, (b.y0 + b.y1) / 2 + .5);
      ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
    }
    ctx.fillStyle = C.axis; ctx.textAlign = "center"; ctx.textBaseline = "top";
    tIdx.forEach((i, k) => ctx.fillText(fmtTime(B.t[i], false, k ? B.t[tIdx[k - 1]] : null), X(i), g.volB + 5));

    // right side: volume profile
    if (on.prof) {
      const x0 = g.profX, w = g.PW;
      ctx.fillStyle = C.colBg; ctx.fillRect(x0, 0, w, g.H);
      ctx.strokeStyle = C.line; line(ctx, x0 + w + .5, 0, x0 + w + .5, g.H);
      caption(ctx, x0 + w / 2, "Volume profile");
      if (prof) {
        const maxW = w - 10;
        for (let k = 0; k < prof.rows; k++) {
          const yTop = S.y(prof.lo + (k + 1) * prof.step), yBot = S.y(prof.lo + k * prof.step);
          if (yBot < g.mainT || yTop > g.mainB) continue;
          const hgt = Math.max(1, yBot - yTop - 1), inVA = k >= prof.a && k <= prof.z;
          const wu = prof.up[k] / prof.max * maxW, wd = prof.dn[k] / prof.max * maxW;
          ctx.globalAlpha = inVA ? .85 : .4;
          ctx.fillStyle = k === prof.poc ? C.poc : C.up; ctx.fillRect(x0 + 4, yTop, wu, hgt);
          ctx.fillStyle = k === prof.poc ? "#0550ae" : C.down; ctx.fillRect(x0 + 4 + wu, yTop, wd, hgt);
        }
        ctx.globalAlpha = 1;
        [["POC", prof.pocPx, C.poc], ["VAH", prof.vah, "#57606a"], ["VAL", prof.val, "#57606a"]].forEach(([t, p, col]) => {
          const y = S.y(p);
          if (y > g.mainT && y < g.mainB) tag(ctx, x0 + w - 4, y, `${t} ${fmt(p)}`, col, "right", "middle", true);
        });
      }
      ctx.fillStyle = C.axis; ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.fillText("visible range", x0 + w / 2, g.volT + 4);
    }

    // right side: order book
    if (on.book) {
      const x0 = g.bookX, w = g.BW;
      ctx.fillStyle = "#fbfcfd"; ctx.fillRect(x0, 0, w, g.H);
      caption(ctx, x0 + w / 2, D?.book_src?.source?.startsWith("Binance") ? "Order book · Binance" : "Order book");
      const book = D?.book;
      if (!Array.isArray(book) || !book.length) {
        ctx.fillStyle = C.axis; ctx.textAlign = "center"; ctx.textBaseline = "middle";
        wrap(ctx, !Array.isArray(book) ? "No market depth from your broker for this symbol" : "Order book is empty right now",
             x0 + w / 2, (g.mainT + g.mainB) / 2, w - 14, 14);
      } else {
        const vmaxB = Math.max(...book.map(b => b.volume)), wallSet = new Set(A.walls);
        const prices = book.map(b => b.price).sort((a, b) => a - b);
        let minGap = Infinity;
        for (let k = 1; k < prices.length; k++) if (prices[k] > prices[k - 1]) minGap = Math.min(minGap, prices[k] - prices[k - 1]);
        const hgt = isFinite(minGap) ? Math.max(2, Math.min(12, Math.abs(S.y(0) - S.y(minGap)) - 1)) : 4;
        let hidden = 0;
        book.forEach(b => {
          const y = S.y(b.price);
          if (y < g.mainT || y > g.mainB) { hidden++; return; }
          const bwid = Math.max(2, b.volume / vmaxB * (w - 12)), wall = wallSet.has(b);
          ctx.fillStyle = b.side === "buy" ? C.bid : C.ask;
          ctx.globalAlpha = wall ? 1 : .5;
          ctx.fillRect(x0 + 6, y - hgt / 2, bwid, hgt);
          ctx.globalAlpha = 1;
          if (wall) {
            ctx.strokeStyle = "#1f2328"; ctx.strokeRect(x0 + 6.5, y - hgt / 2 + .5, bwid - 1, hgt - 1);
            tag(ctx, x0 + w - 4, y, fmtVol(b.volume), b.side === "buy" ? C.bid : C.ask, "right", "middle", true);
          }
        });
        ctx.fillStyle = C.axis; ctx.textAlign = "center"; ctx.textBaseline = "top";
        ctx.fillText(`${book.length} levels${hidden ? ` · ${hidden} off-screen` : ""}`, x0 + w / 2, g.volT + 4);
      }
    }

    let dpV = null;
    // right side: delta = buy volume - sell volume per price row over the visible range
    if (on.delta) {
      const x0 = g.deltaX, w = g.DW;
      ctx.fillStyle = C.colBg; ctx.fillRect(x0, 0, w, g.H);
      ctx.strokeStyle = C.line; line(ctx, x0 + .5, 0, x0 + .5, g.H);
      caption(ctx, x0 + w / 2, "Delta (buy − sell)");
      const dp = dpV = deltaProfile(view.s, e, Math.max(24, Math.min(64, Math.floor((g.mainB - g.mainT) / 8))));
      if (dp) {
        const cx = x0 + w / 2, half = w / 2 - 6;
        ctx.strokeStyle = C.line; line(ctx, cx + .5, g.mainT, cx + .5, g.mainB);
        for (let k = 0; k < dp.rows; k++) {
          const yTop = S.y(dp.lo + (k + 1) * dp.step), yBot = S.y(dp.lo + k * dp.step);
          if (yBot < g.mainT || yTop > g.mainB) continue;
          const net = dp.buy[k] - dp.sell[k], wd = Math.abs(net) / dp.maxAbs * half, hgt = Math.max(1, yBot - yTop - 1);
          ctx.fillStyle = net >= 0 ? C.up : C.down; ctx.globalAlpha = .75;
          ctx.fillRect(net >= 0 ? cx : cx - wd, yTop, wd, hgt);
        }
        ctx.globalAlpha = 1;
        const tb = dp.totBuy, ts = dp.totSell, nd = tb - ts;
        ctx.textAlign = "center"; ctx.textBaseline = "top"; ctx.fillStyle = C.axis;
        ctx.fillText(`Buy ${fmtVol(tb)} · Sell ${fmtVol(ts)}`, x0 + w / 2, g.volT + 4);
        ctx.font = "600 12px " + getComputedStyle(document.body).fontFamily;
        ctx.fillStyle = nd >= 0 ? C.up : C.down;
        ctx.fillText(`Δ ${nd >= 0 ? "+" : "−"}${fmtVol(Math.abs(nd))} (${tb + ts ? (nd / (tb + ts) * 100).toFixed(0) : 0}%)`, x0 + w / 2, g.volT + 20);
        ctx.font = "11px " + getComputedStyle(document.body).fontFamily; ctx.fillStyle = C.axis;
        ctx.fillText(FLOW?.real ? "Binance taker volume" : "estimated from tick vol.", x0 + w / 2, g.volT + 38);
      }
    }

    // hover on the volume profile / delta columns: that row's numbers
    if (mouse && !drag && mouse.y > g.mainT && mouse.y < g.mainB && mouse.x >= g.axX + AX) {
      const px = S.p(mouse.y), rowOf = P => { const k = Math.floor((px - P.lo) / P.step); return k >= 0 && k < P.rows ? k : null; };
      const pc = (x, t) => t > 0 ? (x / t * 100).toFixed(1) + "%" : "–";
      let rows = null, P = null, k = null, x0 = 0, w = 0;
      if (prof && on.prof && mouse.x >= g.profX && mouse.x < g.profX + g.PW && (k = rowOf(prof)) != null) {
        P = prof; x0 = g.profX; w = g.PW;
        rows = [`Volume profile ${fmt(P.lo + k * P.step)} – ${fmt(P.lo + (k + 1) * P.step)}`,
          `Volume ${fx(P.tot[k])}  (${pc(P.tot[k], P.sum)} of the visible range)`,
          `Up candles ${fx(P.up[k])}  ·  down candles ${fx(P.dn[k])}`,
          k === P.poc ? "Point of control: the busiest row" : k >= P.a && k <= P.z ? "Inside the 70% value area" : "Outside the value area",
          `Visible range total ${fx(P.sum)}`];
      } else if (dpV && on.delta && mouse.x >= g.deltaX && mouse.x < g.deltaX + g.DW && (k = rowOf(dpV)) != null) {
        P = dpV; x0 = g.deltaX; w = g.DW;
        const b = P.buy[k], sl = P.sell[k], d = b - sl;
        rows = [`Delta ${fmt(P.lo + k * P.step)} – ${fmt(P.lo + (k + 1) * P.step)}`,
          `Buy ${fx(b)}  ·  sell ${fx(sl)}`,
          `Δ ${d >= 0 ? "+" : "−"}${fx(Math.abs(d))}  (${b + sl ? (d / (b + sl) * 100).toFixed(1) : "0"}% of this row)`,
          `Row = ${pc(b + sl, P.totBuy + P.totSell)} of the visible volume`,
          FLOW?.real ? `Binance taker volume${FLOW.source && /PAXG/.test(FLOW.source) ? " (PAXG)" : ""}` : "estimated from tick volume"];
      }
      if (rows) {
        const yTop = S.y(P.lo + (k + 1) * P.step), yBot = S.y(P.lo + k * P.step);
        ctx.strokeStyle = "#1f2328"; ctx.lineWidth = 1; ctx.strokeRect(x0 + 2.5, yTop + .5, w - 5, Math.max(2, yBot - yTop - 1));
        ctx.strokeStyle = C.cross; ctx.setLineDash([4, 4]); line(ctx, 0, (yTop + yBot) / 2, g.x1, (yTop + yBot) / 2); ctx.setLineDash([]);
        tooltip(ctx, g, x0, mouse.y, rows);
      }
    }

    // news popup: over a flag, or right on a news line
    const nh = mouse && !drag ? (newsHitAt(mouse.x, mouse.y) ||
      (mouse.y > g.mainT && mouse.y < g.volB ? newsHits.find(h => Math.abs(mouse.x - h.line) <= 3) : null)) : null;
    showNewsTip(nh, mouse?.x, mouse?.y);
    cv.style.cursor = axDrag ? "ns-resize" : drag ? "grabbing" : nh && newsHitAt(mouse.x, mouse.y) ? "pointer"
      : mouse && onAxis(mouse.x, mouse.y, g) ? (yMan.on && (b => mouse.y >= b.y0 && mouse.y <= b.y1)(autoBtn(g)) ? "pointer" : "ns-resize") : "";
    if (ORD.drag || ORD.hover) cv.style.cursor = "ns-resize";
    // crosshair + tooltip
    if (mouse && !drag && !nh && mouse.x < g.x1 && mouse.y < g.volB) {
      const i = Math.max(view.s, Math.min(e - 1, view.s + Math.floor(mouse.x / bw)));
      ctx.strokeStyle = C.cross; ctx.setLineDash([4, 4]);
      line(ctx, Math.round(X(i)) + .5, g.mainT, Math.round(X(i)) + .5, g.volB);
      if (mouse.y < g.mainB) line(ctx, 0, Math.round(mouse.y) + .5, g.x1, Math.round(mouse.y) + .5);
      ctx.setLineDash([]);
      if (mouse.y < g.mainB) axisTag(ctx, g, mouse.y, fmt(S.p(mouse.y)), "#57606a");
      const lines = [fmtTime(B.t[i], true) + (i === len() - 1 ? "  (forming)" : ""),
        `O ${fmt(B.o[i])}   H ${fmt(B.h[i])}`, `L ${fmt(B.l[i])}   C ${fmt(B.c[i])}`,
        `Volume ${fmtVol(B.v[i])}` + (A.avgV[i] ? ` (${(B.v[i] / A.avgV[i]).toFixed(1)}× avg)` : "")];
      const fl = flowAt(i);
      if (fl) lines.push(`Delta ${fl.buy - fl.sell >= 0 ? "+" : "−"}${fmtVol(Math.abs(fl.buy - fl.sell))}  (buy ${fmtVol(fl.buy)} / sell ${fmtVol(fl.sell)})` +
                         (fl.real ? "" : " est."));
      const fh = fpHits.find(h => h.i === i && mouse.y >= h.y0 && mouse.y < h.y1);
      if (fh) lines.push(`Footprint ${fmt(fh.lo)} – ${fmt(fh.hi)}: sell ${fq(fh.sell)} × buy ${fq(fh.buy)}  (Δ ${fh.buy - fh.sell >= 0 ? "+" : "−"}${fq(Math.abs(fh.buy - fh.sell))}${FP.data?.unit ? " " + FP.data.unit : ""})`);
      if (cvdOn()) { const c = cvdVals(view.s, view.s + view.n)?.[i]; if (c != null) lines.push(`CVD ${c >= 0 ? "+" : "−"}${fmtVol(Math.abs(c))}`); }
      if (indOn().length) { const iv = indVals();
        lines.push(["vwap", "ema1", "ema2"].filter(k => ind[k] && iv[k][i] != null).map(k => `${indName(k)} ${fmt(iv[k][i])}`).join("   ")); }
      allEvents().filter(ev => ev.i === i && shown(ev)).forEach(ev => lines.push("• " + label(ev)));
      lsHits.filter(h => mouse.x >= h.x0 && mouse.x <= h.x1 && mouse.y >= h.y0 && mouse.y <= h.y1).slice(-2)
        .forEach(h => { lines.push(""); h.lines.forEach((t, k) => lines.push(k ? "   " + t : "▸ " + t)); });
      sigs().filter(s => s.i === i).forEach(s => lines.push(`• ${SD.strategy}: ${s.side.toUpperCase()} signal` +
        (s.sl != null ? ` · SL ${fmt(s.sl)}` : "") + (s.tp != null ? ` · TP ${fmt(s.tp)}` : "")));
      tooltip(ctx, g, X(i), mouse.y, lines);
    }
  }

  function paintNav() {
    const ctx = fit(nav), W = nav.clientWidth, H = nav.clientHeight;
    ctx.clearRect(0, 0, W, H);
    ctx.fillStyle = "#fbfcfd"; ctx.fillRect(0, 0, W, H);
    const n = len();
    if (!n) return;
    let lo = Infinity, hi = -Infinity;
    for (let i = 0; i < n; i++) { if (B.c[i] < lo) lo = B.c[i]; if (B.c[i] > hi) hi = B.c[i]; }
    const NX = i => n > 1 ? i / (n - 1) * (W - 2) + 1 : W / 2, NY = p => 6 + (hi - p) / ((hi - lo) || 1) * (H - 20);
    ctx.beginPath();
    for (let i = 0; i < n; i++) i ? ctx.lineTo(NX(i), NY(B.c[i])) : ctx.moveTo(NX(i), NY(B.c[i]));
    ctx.strokeStyle = "#57606a"; ctx.lineWidth = 1; ctx.stroke();
    ctx.lineTo(NX(n - 1), H); ctx.lineTo(NX(0), H); ctx.closePath();
    ctx.fillStyle = "rgba(87,96,106,.08)"; ctx.fill();
    const a = NX(view.s), b = NX(view.s + view.n - 1);
    ctx.fillStyle = "rgba(31,35,40,.12)";
    ctx.fillRect(0, 0, a, H); ctx.fillRect(b, 0, W - b, H);
    ctx.fillStyle = "rgba(9,105,218,.10)"; ctx.fillRect(a, 0, b - a, H);
    ctx.strokeStyle = C.liq; ctx.lineWidth = 1.5; ctx.strokeRect(a + .5, .5, b - a, H - 1);
    ctx.fillStyle = C.liq;
    [a, b].forEach(x => { ctx.fillRect(x - 3, H / 2 - 12, 6, 24); });
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
    ctx.fillStyle = C.axis; ctx.textBaseline = "bottom";
    ctx.textAlign = "left"; ctx.fillText(fmtTime(B.t[0], true), 4, H - 2);
    ctx.textAlign = "right"; ctx.fillText(fmtTime(B.t[n - 1], true), W - 4, H - 2);
    nav._map = { NX, W, n };
  }

  // ------------------------------------------------------------------ drawing helpers
  function line(ctx, x0, y0, x1, y1) { ctx.beginPath(); ctx.moveTo(x0, y0); ctx.lineTo(x1, y1); ctx.stroke(); }
  function diamond(ctx, x, y, r, col) {
    ctx.fillStyle = col; ctx.beginPath(); ctx.moveTo(x, y - r); ctx.lineTo(x + r, y); ctx.lineTo(x, y + r); ctx.lineTo(x - r, y); ctx.closePath(); ctx.fill();
    ctx.strokeStyle = "#fff"; ctx.stroke();
  }
  function tri(ctx, x, y, r, col, down) {
    ctx.fillStyle = col; ctx.beginPath();
    if (down) { ctx.moveTo(x - r, y - r); ctx.lineTo(x + r, y - r); ctx.lineTo(x, y + r); }
    else { ctx.moveTo(x - r, y + r); ctx.lineTo(x + r, y + r); ctx.lineTo(x, y - r); }
    ctx.closePath(); ctx.fill(); ctx.strokeStyle = "#fff"; ctx.stroke();
  }
  function cross(ctx, x, y, r, col) {
    ctx.strokeStyle = col; ctx.lineWidth = 2;
    line(ctx, x - r, y - r, x + r, y + r); line(ctx, x - r, y + r, x + r, y - r); ctx.lineWidth = 1;
  }
  function tag(ctx, x, y, text, col, align = "left", base = "middle", boxed = false) {
    ctx.font = "600 10.5px " + getComputedStyle(document.body).fontFamily;
    ctx.textAlign = align; ctx.textBaseline = base;
    const w = ctx.measureText(text).width + 6, h = 14;      // light backing box keeps labels readable over candles
    const bx = align === "right" ? x - w + 3 : x - 3, by = base === "bottom" ? y - h : base === "top" ? y : y - h / 2;
    ctx.fillStyle = boxed ? "rgba(255,255,255,.92)" : "rgba(255,255,255,.8)"; ctx.fillRect(bx, by, w, h);
    ctx.fillStyle = col; ctx.fillText(text, x, base === "bottom" ? y - 2 : base === "top" ? y + 2 : y);
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
  }
  function axisTag(ctx, g, y, text, col) {
    ctx.fillStyle = col; ctx.fillRect(g.axX + 1, y - 9, AX - 2, 18);
    ctx.fillStyle = "#fff"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.font = "600 11px " + getComputedStyle(document.body).fontFamily;
    ctx.fillText(text, g.axX + 6, y);
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
  }
  function caption(ctx, x, text) {
    ctx.fillStyle = C.axis; ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.font = "600 11px " + getComputedStyle(document.body).fontFamily;
    ctx.fillText(text, x, 5);
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
  }
  function wrap(ctx, text, x, y, maxW, lh) {
    const words = text.split(" "), rows = [];
    let cur = "";
    words.forEach(wd => { const t = cur ? cur + " " + wd : wd; if (ctx.measureText(t).width > maxW && cur) { rows.push(cur); cur = wd; } else cur = t; });
    if (cur) rows.push(cur);
    rows.forEach((r, k) => ctx.fillText(r, x, y + (k - (rows.length - 1) / 2) * lh));
  }
  function tooltip(ctx, g, x, y, lines) {
    ctx.font = "11.5px " + getComputedStyle(document.body).fontFamily;
    const w = Math.max(...lines.map(t => ctx.measureText(t).width)) + 16, h = lines.length * 16 + 10;
    let bx = x + 14, by = Math.max(g.mainT, Math.min(y - h / 2, g.volB - h));
    if (bx + w > g.x1) bx = x - 14 - w;
    ctx.fillStyle = "rgba(255,255,255,.96)"; ctx.strokeStyle = C.line;
    ctx.fillRect(bx, by, w, h); ctx.strokeRect(bx + .5, by + .5, w, h);
    ctx.fillStyle = C.text; ctx.textAlign = "left"; ctx.textBaseline = "top";
    lines.forEach((t, k) => { ctx.font = (k === 0 ? "600 " : "") + "11.5px " + getComputedStyle(document.body).fontFamily; ctx.fillText(t, bx + 8, by + 6 + k * 16); });
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
  }

  // ------------------------------------------------------------------ events table + order book summary
  const NAMES = { abs: "Absorption", exh: "Exhaustion", sweep: "Liquidity sweep", break: "Liquidity break", sig: "Strategy signal",
                  lsweep: "Liquidity sweep (swing)", ldp: "Delta zone signal",
                  zone: "Demand / supply zone" };
  const shown = ev => (ev.type === "abs" && on.abs) || (ev.type === "exh" && on.exh) || ((ev.type === "sweep" || ev.type === "break") && on.liq)
                      || (ev.type === "zone" && on.sd)
                      || (ev.type === "lsweep" && on.lsweep) || (ev.type === "ldp" && on.ldp);
  const allEvents = () => { const L = liqSuite(); return L ? [...A.events, ...L.events] : A.events; };
  const label = ev => ev.type === "ldp" ? `${ev.kind} on ${ev.side === "sell" ? "buy" : "sell"}-side zone (${ev.side === "buy" ? "bullish" : "bearish"})` : ev.type === "zone" ? (ev.side === "buy" ? "Demand zone formed" : "Supply zone formed")
                                         : `${NAMES[ev.type]} (${ev.side === "buy" ? "bullish" : "bearish"})`;
  function renderEvents() {
    if (!B || !A) { $("#events").replaceChildren(); $("#evCount").textContent = ""; return; }
    const e = view.s + view.n;
    const sList = sigs().filter(s => s.i >= view.s && s.i < e).map(s => ({ i: s.i, type: "sig", side: s.side, price: s.price,
      text: `${SD.strategy} ${s.side.toUpperCase()} on this candle's close` +
            (s.sl != null ? ` · SL ${fmt(s.sl)}` : "") + (s.tp != null ? ` · TP ${fmt(s.tp)}` : "") }));
    const list = [...allEvents().filter(ev => ev.i >= view.s && ev.i < e && shown(ev)), ...sList].sort((a, b) => b.i - a.i);
    const sig = `${view.s}|${view.n}|${len()}|${B.t[len() - 1]}|${list.length}|${list[0]?.i}|${Object.values(on).join()}|${sKey}|${sList.length}`;
    if (sig === lastEvSig) return;
    lastEvSig = sig;
    $("#evCount").textContent = `· ${list.length}`;
    table($("#events"), ["Time", "Event", "Direction", "Price", "Detail"], list.map(ev => el("tr", {},
      el("td", { "data-sort": B.t[ev.i] }, fmtTime(B.t[ev.i], true)), el("td", {}, ev.type === "zone" ? (ev.side === "buy" ? "Demand zone" : "Supply zone") : ev.type === "ldp" ? `${NAMES.ldp} · ${ev.kind}` : NAMES[ev.type]),
      el("td", { class: ev.side === "buy" ? "ev-buy" : "ev-sell" }, ev.type === "sig" ? ev.side.toUpperCase() : ev.type === "zone" ? (ev.side === "buy" ? "Demand" : "Supply") : ev.side === "buy" ? "Bullish" : "Bearish"),
      el("td", {}, fmt(ev.price)), el("td", {}, ev.text))));
    if (!list.length) $("#events").append(el("tr", {}, el("td", { colspan: 5, class: "muted empty" },
      "Nothing detected in the visible range. Widen it with the slider, or switch timeframe.")));
  }

  function renderBook() {
    const note = $("#bookNote"), sum = $("#bookSum");
    const book = D?.book;
    if (!D) { note.textContent = ""; sum.replaceChildren(); return; }
    if (!Array.isArray(book)) {
      note.textContent = `Your broker doesn't publish market depth (the order book) for ${D.symbol}, so resting limit orders and ` +
        "liquidity walls can't be shown. Most retail forex and CFD accounts only stream the best bid and ask. The volume profile, " +
        "liquidity pools, absorption and exhaustion still work: they come from price and volume.";
      sum.replaceChildren();
      return;
    }
    if (!book.length) { note.textContent = "Subscribed to the order book; it has no levels right now."; sum.replaceChildren(); return; }
    const bids = book.filter(b => b.side === "buy").sort((a, b) => b.price - a.price);
    const asks = book.filter(b => b.side === "sell").sort((a, b) => a.price - b.price);
    const bv = bids.reduce((s, b) => s + b.volume, 0), av = asks.reduce((s, b) => s + b.volume, 0);
    const imb = bv + av ? (bv - av) / (bv + av) * 100 : 0;
    const src = D.book_src;
    note.textContent = src?.source?.startsWith("Binance")
      ? `Your broker has no market depth for ${D.symbol}, so this is ${src.source}'s free public order book (1,000 levels each side, ` +
        `refreshed every few seconds), grouped into ${src.step} steps and moved by ${src.shift >= 0 ? "+" : ""}${src.shift} so it lines up ` +
        "with your broker's price. Volumes are in coins. Walls are levels with at least 3× the typical size."
      : `${book.length} price levels from the broker's market depth, refreshed every ${POLL_MS / 1000} s. ` +
        "Walls are levels with at least 3× the typical size.";
    const card = (t, v, cls = "") => el("div", {}, t, el("b", { class: cls }, v));
    sum.replaceChildren(
      card("Best bid", bids[0] ? `${fmt(bids[0].price)} · ${fmtVol(bids[0].volume)}` : "–", "ev-buy"),
      card("Best ask", asks[0] ? `${fmt(asks[0].price)} · ${fmtVol(asks[0].volume)}` : "–", "ev-sell"),
      card("Bid volume (all levels)", fmtVol(bv)), card("Ask volume (all levels)", fmtVol(av)),
      card("Imbalance", `${imb >= 0 ? "+" : "−"}${Math.abs(imb).toFixed(0)}% ${imb >= 0 ? "bids" : "asks"}`, imb >= 0 ? "ev-buy" : "ev-sell"),
      ...A.walls.map(w => card(`${w.side === "buy" ? "Bid" : "Ask"} wall`, `${fmt(w.price)} · ${fmtVol(w.volume)}`, w.side === "buy" ? "ev-buy" : "ev-sell")));
  }

  // ------------------------------------------------------------------ interaction: chart
  const after = () => { setPinned(); renderRange(); draw(); renderEvents(); if (SD) renderStrat(); };
  const startMan = () => { if (!yMan.on && lastS) { yMan.lo = lastS.lo; yMan.hi = lastS.hi; } yMan.on = true; };
  cv.addEventListener("wheel", ev => {
    if (!B) return;
    ev.preventDefault();
    if (onAxis(ev.offsetX, ev.offsetY, geom())) {                // wheel on the price axis: move prices up / down
      startMan();
      const step = (yMan.hi - yMan.lo) * 0.08 * Math.sign(ev.deltaY);
      yMan.lo -= step; yMan.hi -= step; draw(); return;
    }
    const g = geom(), mx = Math.min(ev.offsetX, g.x1), f = ev.deltaY > 0 ? 1.15 : 1 / 1.15;
    const anchor = view.s + mx / g.x1 * view.n, n = Math.round(view.n * f);
    view.n = Math.max(MIN_N, Math.min(len(), n));
    view.s = Math.round(anchor - mx / g.x1 * view.n);
    clampView(); after();
  }, { passive: false });
  cv.addEventListener("pointerdown", ev => {
    const hit = newsHitAt(ev.offsetX, ev.offsetY);
    if (hit) { location.href = `/news?event=${encodeURIComponent(hit.list[0].id)}`; return; }   // flag: open its history
    if (!B) return;
    if (ORD.pick && lastS) {                                     // order panel ⌖: this click sets the price
      const g1 = geom();
      if (ev.offsetX < g1.x1 && ev.offsetY > g1.mainT && ev.offsetY < g1.mainB) {
        const k = ORD.pick; ORD.pick = null;
        if (k === "entry") ORD.type = "pending";
        oSet(k, lastS.p(ev.offsetY)); return;
      }
    }
    const oh = oHit(ev.offsetX, ev.offsetY);
    if (oh) { ORD.drag = oh; cv.setPointerCapture(ev.pointerId); draw(); return; }   // drag an Entry / SL / TP line
    const g0 = geom();
    if (yMan.on) { const b = autoBtn(g0);
      if (ev.offsetX >= b.x0 && ev.offsetX <= b.x1 && ev.offsetY >= b.y0 && ev.offsetY <= b.y1) { yMan.on = false; draw(); return; } }
    if (onAxis(ev.offsetX, ev.offsetY, g0)) {                    // drag the price axis: stretch / squeeze the price scale
      startMan();
      axDrag = { y: ev.clientY, lo: yMan.lo, hi: yMan.hi };
      cv.setPointerCapture(ev.pointerId); draw(); return;
    }
    if (ev.offsetX > g0.x1) return;
    drag = { x: ev.clientX, s: view.s, y: ev.clientY, lo: yMan.lo, hi: yMan.hi };
    cv.setPointerCapture(ev.pointerId);
    cv.style.cursor = "grabbing";
  });
  cv.addEventListener("pointermove", ev => {
    mouse = { x: ev.offsetX, y: ev.offsetY };
    if (ORD.drag) {
      if (lastS) { oIn[ORD.drag].value = String(rp(lastS.p(ev.offsetY))); ORD.plan = null; $("#ordConfirm").hidden = true; oRender(); }
      draw(); return;
    }
    ORD.hover = drag || axDrag ? null : oHit(ev.offsetX, ev.offsetY);
    if (axDrag) {                                                // down = squeeze (more prices), up = stretch
      const f = Math.exp((ev.clientY - axDrag.y) * 0.006), mid = (axDrag.lo + axDrag.hi) / 2, half = (axDrag.hi - axDrag.lo) / 2 * f;
      yMan.lo = mid - half; yMan.hi = mid + half; draw(); return;
    }
    if (drag) {
      const g = geom(), bw = g.x1 / view.n;
      view.s = drag.s - Math.round((ev.clientX - drag.x) / bw);
      if (yMan.on) {                                             // manual price scale: dragging the chart also moves it up / down
        const sh = (ev.clientY - drag.y) * (drag.hi - drag.lo) / (g.mainB - g.mainT);
        yMan.lo = drag.lo + sh; yMan.hi = drag.hi + sh;
      }
      clampView(); after();
    } else draw();
  });
  const endDrag = () => { if (ORD.drag) { ORD.drag = null; draw(); } if (axDrag) { axDrag = null; draw(); } if (drag) { drag = null; cv.style.cursor = ""; renderEvents(); } };
  cv.addEventListener("pointerup", endDrag);
  cv.addEventListener("pointercancel", endDrag);
  cv.addEventListener("pointerleave", () => { mouse = null; ORD.hover = null; $("#newsTip").hidden = true; draw(); });
  cv.addEventListener("dblclick", ev => {
    if (onAxis(ev.offsetX, ev.offsetY, geom())) { yMan.on = false; draw(); return; }   // double-click the price axis: automatic again
    view.n = Math.min(150, len()); view.s = len() - view.n; clampView(); after(); });

  // ------------------------------------------------------------------ interaction: time range slider
  const navIdx = x => { const m = nav._map; return m ? Math.round((x - 1) / (m.W - 2) * (m.n - 1)) : 0; };
  nav.addEventListener("pointerdown", ev => {
    const m = nav._map;
    if (!m) return;
    const a = m.NX(view.s), b = m.NX(view.s + view.n - 1), x = ev.offsetX;
    if (Math.abs(x - a) <= 7) navDrag = { mode: "l" };
    else if (Math.abs(x - b) <= 7) navDrag = { mode: "r" };
    else if (x > a && x < b) navDrag = { mode: "m", off: navIdx(x) - view.s };
    else { view.s = navIdx(x) - Math.floor(view.n / 2); clampView(); navDrag = { mode: "m", off: navIdx(x) - view.s }; after(); }
    nav.setPointerCapture(ev.pointerId);
  });
  nav.addEventListener("pointermove", ev => {
    const m = nav._map;
    if (!m) return;
    if (!navDrag) {
      const a = m.NX(view.s), b = m.NX(view.s + view.n - 1), x = ev.offsetX;
      nav.style.cursor = Math.abs(x - a) <= 7 || Math.abs(x - b) <= 7 ? "ew-resize" : x > a && x < b ? "grab" : "pointer";
      return;
    }
    const i = Math.max(0, Math.min(len() - 1, navIdx(ev.offsetX))), end = view.s + view.n - 1;
    if (navDrag.mode === "l") { const s = Math.min(i, end - MIN_N + 1); view.n = end - s + 1; view.s = s; }
    else if (navDrag.mode === "r") { const r = Math.max(i, view.s + MIN_N - 1); view.n = r - view.s + 1; }
    else view.s = i - navDrag.off;
    clampView(); after();
  });
  const endNav = () => { navDrag = null; };
  nav.addEventListener("pointerup", endNav);
  nav.addEventListener("pointercancel", endNav);

  // ------------------------------------------------------------------ strategy price map (e.g. PIPTrix)
  // Zones and liquidity levels from the last candles to the price axis; the two conditional paths start at the last
  // candle and run across the projection area (only while the latest candle is on screen).
  function paintMap(ctx, g, S, X) {
    const M = SD?.map;
    if (!M || !B || !len()) return;
    const last = len() - 1, lastVis = last < view.s + view.n && last >= view.s;
    const xs = lastVis ? X(last) : g.x1, x0 = Math.max(0, X(Math.max(view.s, len() - 40))), xe = g.axX - 2;
    const font = "11px " + getComputedStyle(document.body).fontFamily;
    ctx.save(); ctx.beginPath(); ctx.rect(0, g.mainT, g.axX, g.mainB - g.mainT); ctx.clip();
    if (g.PJ) {                                                  // projection area: shaded, with a caption
      ctx.fillStyle = "#f6f8fa"; ctx.fillRect(g.x1, g.mainT, g.PJ, g.mainB - g.mainT);
      ctx.strokeStyle = C.line; ctx.setLineDash([3, 3]); line(ctx, g.x1 + .5, g.mainT, g.x1 + .5, g.mainB); ctx.setLineDash([]);
      ctx.fillStyle = C.axis; ctx.font = "600 " + font; ctx.textAlign = "center"; ctx.textBaseline = "top";
      ctx.fillText("Projection (hypothetical)", g.x1 + g.PJ / 2, g.mainT + 3);
    }
    const hex = (c, a) => c + Math.round(a * 255).toString(16).padStart(2, "0");
    const labels = [];                                           // [y, text, color]: spaced apart below
    M.zones.forEach(z => {
      const y0 = S.y(z.hi), y1 = S.y(z.lo);
      ctx.fillStyle = hex(z.color, .14); ctx.fillRect(x0, y0, xe - x0, Math.max(2, y1 - y0));
      ctx.strokeStyle = hex(z.color, .45); ctx.strokeRect(x0 + .5, y0 + .5, xe - x0 - 1, Math.max(2, y1 - y0) - 1);
      labels.push([(y0 + y1) / 2, `${z.label} ${fmt(z.lo)}–${fmt(z.hi)}`, z.color]);
    });
    M.levels.forEach(v => {
      const y = Math.round(S.y(v.price)) + .5;
      ctx.strokeStyle = v.color; ctx.globalAlpha = .8; ctx.setLineDash([5, 4]); line(ctx, x0, y, xe, y); ctx.setLineDash([]); ctx.globalAlpha = 1;
      labels.push([y, `${fmt(v.price)} · ${v.label}`, v.color]);
    });
    labels.sort((a, b) => a[0] - b[0]);
    let prev = -Infinity;
    ctx.font = "600 " + font; ctx.textAlign = "right"; ctx.textBaseline = "middle";
    labels.forEach(([y, t, col]) => {
      const yy = Math.max(y, prev + 14); prev = yy;
      const w = ctx.measureText(t).width + 8;
      ctx.fillStyle = "rgba(255,255,255,.85)"; ctx.fillRect(xe - 2 - w, yy - 7, w, 14);
      if (Math.abs(yy - y) > 2) { ctx.strokeStyle = hex(col, .5); line(ctx, xe - 2 - w, yy, xe - 2 - w - 8, y); }
      ctx.fillStyle = col; ctx.fillText(t, xe - 6, yy);
    });
    if (lastVis) {
      const span = Math.max(30, xe - 12 - xs);
      M.paths.forEach(P => {
        ctx.strokeStyle = P.color; ctx.lineWidth = 2.2; ctx.setLineDash([7, 5]); ctx.beginPath();
        P.pts.forEach(([k, v], j) => { const x = xs + k / M.bars * span, y = S.y(v); j ? ctx.lineTo(x, y) : ctx.moveTo(x, y); });
        ctx.stroke(); ctx.setLineDash([]); ctx.lineWidth = 1;
        const [k, v] = P.pts[P.pts.length - 1];
        diamond(ctx, xs + k / M.bars * span, S.y(v), 4, P.color);
      });
      const y = S.y(B.c[last]);
      ctx.fillStyle = "#d4a017"; ctx.beginPath(); ctx.arc(xs, y, 5, 0, 7); ctx.fill(); ctx.strokeStyle = "#fff"; ctx.stroke();
      ctx.font = "600 " + font; ctx.textAlign = "left"; ctx.textBaseline = "top";   // path legend
      M.paths.forEach((P, j) => { ctx.fillStyle = P.color; ctx.fillText("- - " + P.label, g.x1 + 6, g.mainT + 20 + j * 15); });
    }
    ctx.restore(); ctx.font = font;
  }

  // ------------------------------------------------------------------ institutional price map card (dark schematic)
  // Recent closes as a white line up to a gold dot (now), then the two conditional paths; zones as labelled bands and
  // liquidity levels as dashed lines across the whole card. Hover shows the price under the pointer.
  const pmc = $("#pm");
  let pmMouse = null;
  function paintPM() {
    const M = SD?.map, card = $("#pmCard");
    if (!M || !B || !len()) { card.hidden = true; return; }
    card.hidden = false;
    const ctx = fit(pmc), W = pmc.clientWidth, H = pmc.clientHeight;
    const font = f => `${f} ${getComputedStyle(document.body).fontFamily}`;
    ctx.fillStyle = "#2a2b30"; ctx.fillRect(0, 0, W, H);
    const N = Math.min(40, len()), c0 = len() - N, closes = B.c.slice(c0);
    const PL = 26, PR = 26, PT = 46, PB = 26;
    const xNow = PL + (W - PL - PR) * 0.46, xEnd = W - PR - 150;
    // schematic (not to scale) price axis: the key prices keep their order, but each gap gets at least a readable
    // share of the height, so a far-away level doesn't squash the rest
    const keys = [Math.min(...closes), Math.max(...closes)];
    M.zones.forEach(z => keys.push(z.lo, z.hi));
    M.levels.forEach(v => keys.push(v.price));
    M.paths.forEach(P => P.pts.forEach(([, v]) => keys.push(v)));
    const A = [...new Set(keys.map(v => +v))].sort((a, b) => a - b);
    const T = (A[A.length - 1] - A[0]) || 1, inZone = (a, b) => M.zones.some(z => a >= z.lo - 1e-12 && b <= z.hi + 1e-12);
    const wts = A.slice(1).map((v, i) => { const f = (v - A[i]) / T; return inZone(A[i], v) ? Math.max(f, .05) : Math.max(f, .065); });
    const tw = wts.reduce((a, b) => a + b, 0), cum = [0];
    wts.forEach(w => cum.push(cum[cum.length - 1] + w / tw));
    const lo = A[0], hi = A[A.length - 1];
    const Y = p => {                                             // piecewise-linear between the key prices
      let f;
      if (p <= A[0]) f = (p - A[0]) / T;
      else if (p >= A[A.length - 1]) f = 1 + (p - A[A.length - 1]) / T;
      else { let i = 0; while (A[i + 1] < p) i++; f = cum[i] + (p - A[i]) / ((A[i + 1] - A[i]) || 1) * (cum[i + 1] - cum[i]); }
      return PT + (1 - f) * (H - PT - PB);
    };
    const Pof = y => {                                           // inverse, for the hover readout
      const f = 1 - (y - PT) / (H - PT - PB);
      if (f <= 0) return A[0] + f * T;
      if (f >= 1) return A[A.length - 1] + (f - 1) * T;
      let i = 0; while (cum[i + 1] < f) i++;
      return A[i] + (f - cum[i]) / ((cum[i + 1] - cum[i]) || 1) * (A[i + 1] - A[i]);
    };
    const hex = (col, a) => col + Math.round(a * 255).toString(16).padStart(2, "0");
    const zoneCol = { "#cf222e": "#e5534b", "#bf8700": "#d4a72c", "#1a7f37": "#3fb950" };
    // zones: full-width bands, range right-aligned inside, name (upper case for the top one) above or below
    const zs = [...M.zones].sort((a, b) => b.hi - a.hi), RT = [];   // RT: right-hand texts [y, text, colour, font]
    zs.forEach((z, j) => {
      const col = zoneCol[z.color] || z.color, y0 = Y(z.hi), y1 = Y(z.lo), h = Math.max(22, y1 - y0), yc = (y0 + y1) / 2;
      ctx.fillStyle = hex(col, .22); ctx.beginPath(); ctx.roundRect(PL - 8, yc - h / 2, W - PL - PR + 16, h, 6); ctx.fill();
      RT.push([yc, `${fmt(z.lo)}–${fmt(z.hi)}`, col, "700 17px"]);
      if (j === 0) { ctx.fillStyle = col; ctx.font = font("700 13px"); ctx.textAlign = "left"; ctx.textBaseline = "bottom";
        ctx.fillText(z.label.toUpperCase(), PL, yc - h / 2 - 6); }
      else RT.push([yc + 15, z.label, col, "600 12px"]);
    });
    // liquidity levels: dashed lines with "price · name"
    M.levels.forEach(v => {
      const ref = /Reference/.test(v.label), col = ref ? "#d4a72c" : v.color === "#cf222e" ? "#e5534b" : v.color === "#1a7f37" ? "#3fb950" : "#c9cbd1";
      const y = Math.round(Y(v.price)) + .5;
      ctx.strokeStyle = hex(col, ref ? .9 : .65); ctx.lineWidth = 1.4; ctx.setLineDash([6, 5]);
      ctx.beginPath(); ctx.moveTo(PL, y); ctx.lineTo(W - PR, y); ctx.stroke(); ctx.setLineDash([]); ctx.lineWidth = 1;
      RT.push([y - 10, ref ? `-${fmt(v.price)}-` : `${fmt(v.price)} · ${v.label.replace(" (sell-side liquidity)", "").replace(" (buy-side liquidity)", "")}`,
        col, "700 14px"]);
    });
    RT.sort((a, b) => a[0] - b[0]);
    let prevY = -Infinity;
    ctx.textAlign = "right"; ctx.textBaseline = "middle";
    RT.forEach(([y, t, col, f]) => { const yy = Math.max(y, prevY + 17); prevY = yy;
      ctx.font = font(f); const w = ctx.measureText(t).width + 10;
      ctx.fillStyle = "rgba(42,43,48,.82)"; ctx.fillRect(W - PR - 2 - w, yy - 9, w, 18);
      ctx.fillStyle = col; ctx.fillText(t, W - PR - 6, yy); });
    // recent price: white line up to now
    ctx.strokeStyle = "#f5f5f5"; ctx.lineWidth = 3; ctx.lineJoin = "round"; ctx.beginPath();
    closes.forEach((v, k) => { const x = PL + k / (N - 1) * (xNow - PL); k ? ctx.lineTo(x, Y(v)) : ctx.moveTo(x, Y(v)); });
    ctx.stroke(); ctx.lineWidth = 1;
    // conditional paths
    M.paths.forEach(P => {
      const col = P.color === "#1a7f37" ? "#56d364" : "#f47067";
      ctx.strokeStyle = col; ctx.lineWidth = 3; ctx.setLineDash([9, 7]); ctx.beginPath();
      P.pts.forEach(([k, v], j) => { const x = xNow + k / M.bars * (xEnd - xNow); j ? ctx.lineTo(x, Y(v)) : ctx.moveTo(x, Y(v)); });
      ctx.stroke(); ctx.setLineDash([]); ctx.lineWidth = 1;
    });
    const yNow = Y(closes[N - 1]);
    ctx.fillStyle = "#d4a017"; ctx.beginPath(); ctx.arc(xNow, yNow, 7, 0, 7); ctx.fill();
    ctx.strokeStyle = "#2a2b30"; ctx.lineWidth = 2; ctx.stroke(); ctx.lineWidth = 1;
    // hover: price under the pointer
    if (pmMouse && pmMouse.y > PT - 10 && pmMouse.y < H - PB + 10) {
      const p = Pof(pmMouse.y);
      ctx.strokeStyle = "rgba(255,255,255,.35)"; ctx.setLineDash([3, 4]); ctx.beginPath(); ctx.moveTo(0, pmMouse.y); ctx.lineTo(W, pmMouse.y); ctx.stroke(); ctx.setLineDash([]);
      ctx.font = font("600 12px");
      const t = fmt(p), w = ctx.measureText(t).width + 14;
      ctx.fillStyle = "#f0f0f0"; ctx.fillRect(4, pmMouse.y - 10, Math.max(w, 70), 20);
      ctx.fillStyle = "#1c1d21"; ctx.textAlign = "left"; ctx.textBaseline = "middle"; ctx.fillText(t, 10, pmMouse.y);
    }
    $("#pmSub").textContent = `· ${sym} ${tf} · bias ${M.bias > 0 ? "bullish" : M.bias < 0 ? "bearish" : "neutral"}`;
    $("#pmLeg").replaceChildren(...M.paths.map(P => el("span", { style: `margin-right:22px;color:${P.color === "#1a7f37" ? "#56d364" : "#f47067"}` },
      el("i", { style: `border-color:${P.color === "#1a7f37" ? "#56d364" : "#f47067"}` }), P.label)));
    $("#pmNote").textContent = "Schematic (not to scale) based on the latest swings and fair value gaps. Dashed paths represent hypothetical future scenarios, not predictions.";
  }
  pmc.addEventListener("pointermove", ev => { pmMouse = { x: ev.offsetX, y: ev.offsetY }; paintPM(); });
  pmc.addEventListener("pointerleave", () => { pmMouse = null; paintPM(); });
  new ResizeObserver(() => { if (SD?.map) paintPM(); }).observe(pmc);

  // ------------------------------------------------------------------ manual order panel (admins)
  // Entry / SL / TP are typed, picked on the chart (⌖ then click) or set by dragging their lines. The order goes to the
  // account this login is on (the default / active account); the server checks it again before placing it.
  const ORD = { open: false, side: "buy", type: "market", info: null, orders: [], positions: [], halted: false,
                pick: null, drag: null, hover: null, plan: null, busy: false, acct: "", seq: 0 };
  const isAdmin = !window.FB_ME || window.FB_ME.role === "admin";
  const oIn = { entry: $("#ordEntry"), sl: $("#ordSl"), tp: $("#ordTp"), lots: $("#ordLots") };
  const OCOL = { entry: "#0969da", sl: "#cf222e", tp: "#1a7f37", pend: "#8250df", pos: "#57606a" };
  const num = v => (v === "" || v == null || isNaN(+v) ? null : +v);
  const rp = p => +(+p).toFixed(D?.digits ?? 5);
  const oBuy = () => ORD.side === "buy";
  const oEntry = () => ORD.type === "market" ? (D ? (oBuy() ? D.ask : D.bid) : null) : num(oIn.entry.value);
  const oLvl = k => k === "entry" ? oEntry() : num(oIn[k].value);
  function oCalc() {
    const e = oEntry(), sl = num(oIn.sl.value), tp = num(oIn.tp.value), lots = num(oIn.lots.value) || 0, i = ORD.info;
    const pip = i?.pip || D?.pip, ppl = i ? i.pip_value_per_lot * lots : null, bad = [];
    if (e == null) return { bad: ORD.type === "pending" ? ["set the entry price"] : [] };
    const buy = oBuy();
    if (sl != null && (buy ? sl >= e : sl <= e)) bad.push(`stop loss must be ${buy ? "below" : "above"} the entry`);
    if (tp != null && (buy ? tp <= e : tp >= e)) bad.push(`take profit must be ${buy ? "above" : "below"} the entry`);
    let kind = null;
    if (ORD.type === "pending" && D) { const m = buy ? D.ask : D.bid;
      kind = buy ? (e < m ? "limit" : "stop") : (e > m ? "limit" : "stop"); }
    const slP = sl != null ? Math.abs(e - sl) / pip : null, tpP = tp != null ? Math.abs(tp - e) / pip : null;
    return { e, sl, tp, lots, kind, slP, tpP, risk: slP != null && ppl != null ? slP * ppl : null,
             reward: tpP != null && ppl != null ? tpP * ppl : null, rr: slP && tpP ? tpP / slP : null, bad };
  }
  const usd = v => "$" + v.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  function oRender() {
    if (!ORD.open) return;
    document.querySelectorAll("#ordSide button").forEach(b => b.classList.toggle("on", b.dataset.v === ORD.side));
    document.querySelectorAll("[data-pick]").forEach(b => b.classList.toggle("on", ORD.pick === b.dataset.pick));
    $("#ordType").value = ORD.type;
    oIn.entry.disabled = ORD.type === "market";
    if (ORD.type === "market") oIn.entry.value = "";
    oIn.entry.placeholder = ORD.type === "market" ? (D ? "market ≈ " + fmt(oEntry()) : "market") : "price";
    $("#ordReview").textContent = `Review ${oBuy() ? "BUY" : "SELL"} order…`;
    $("#ordReview").disabled = ORD.busy || ORD.halted || !ORD.info;
    const c = oCalc(), s = $("#ordSum");
    const kids = [];
    if (ORD.halted) kids.push(el("span", { class: "bad" }, "Trading is halted (kill switch / daily loss limit): resume it on the Dashboard first."));
    if (c.e != null) kids.push(el("span", {}, ORD.type === "market" ? "Market " : `${(c.kind || "").toUpperCase()} at `, el("b", {}, fmt(c.e))));
    kids.push(el("span", {}, "SL ", el("b", {}, c.sl != null ? `${fmt(c.sl)} · ${c.slP.toFixed(1)} pips` : "none"),
      c.risk != null ? el("b", { style: "color:var(--red-emphasis)" }, ` −${usd(c.risk)}`) : ""));
    kids.push(el("span", {}, "TP ", el("b", {}, c.tp != null ? `${fmt(c.tp)} · ${c.tpP.toFixed(1)} pips` : "none"),
      c.reward != null ? el("b", { style: "color:var(--green)" }, ` +${usd(c.reward)}`) : ""));
    if (c.rr) kids.push(el("span", {}, "Risk : reward ", el("b", {}, `1 : ${c.rr.toFixed(2)}`)));
    if (ORD.info) kids.push(el("span", {}, `Lots ${ORD.info.volume_min}–${ORD.info.volume_max}, step ${ORD.info.volume_step}` +
      (ORD.info.stops_level_pips ? ` · min SL/TP distance ${ORD.info.stops_level_pips} pips` : "")));
    (c.bad || []).forEach(b => kids.push(el("span", { class: "bad" }, "⚠ " + b)));
    s.replaceChildren(...kids);
    oList();
  }
  function oMsg(t, cls = "") { const m = $("#ordMsg"); m.textContent = t || ""; m.className = "ord-msg " + cls; }
  function oList() {
    const t = $("#ordList"), rows = [];
    ORD.orders.forEach(o => {
      const b = el("button", { type: "button", class: "danger", onclick: async ev => {
        if (b.dataset.sure !== "1") { b.dataset.sure = "1"; b.textContent = "Confirm cancel"; return; }
        b.disabled = true;
        try { await api(`/api/manual/orders/${o.ticket}`, { method: "DELETE" }); oMsg(`Pending order #${o.ticket} cancelled.`, "ok"); }
        catch (e) { oMsg(e.message, "err"); }
        oLoad(); } }, "Cancel");
      rows.push(el("tr", {}, el("td", {}, "Pending " + o.kind), el("td", {}, o.symbol),
        el("td", { class: o.side === "buy" ? "ev-buy" : "ev-sell" }, o.side.toUpperCase()), el("td", {}, o.volume),
        el("td", {}, o.price), el("td", {}, o.sl ?? "–"), el("td", {}, o.tp ?? "–"), el("td", {}, "–"),
        el("td", {}, fmtDateTime(o.time)), el("td", {}, `#${o.ticket}`, " ", b)));
    });
    ORD.positions.forEach(p => rows.push(el("tr", {}, el("td", {}, "Open"), el("td", {}, p.symbol),
      el("td", { class: p.side === "buy" ? "ev-buy" : "ev-sell" }, p.side.toUpperCase()), el("td", {}, p.volume),
      el("td", {}, p.open_price), el("td", {}, p.sl ?? "–"), el("td", {}, p.tp ?? "–"),
      el("td", { class: p.profit >= 0 ? "pos" : "neg" }, money(p.profit)), el("td", {}, fmtDateTime(p.open_time)),
      el("td", { class: "muted" }, `#${p.ticket} · close it on the Dashboard`))));
    if (!rows.length) { t.replaceChildren(el("caption", { class: "muted", style: "text-align:left" }, "No manual orders or positions on this account.")); return; }
    table(t, ["Status", "Symbol", "Side", "Lots", "Entry", "SL", "TP", "P/L", "Time (IST)", ""], rows);
  }
  async function oLoad(withInfo = false) {
    if (!ORD.open) return;
    const my = ++ORD.seq;
    try {
      const d = await api(`/api/manual${withInfo || !ORD.info || ORD.info.sym !== sym ? "?symbol=" + encodeURIComponent(sym) : ""}`);
      if (my !== ORD.seq) return;
      if (d.symbol) { ORD.info = { ...d.symbol, sym };
        const st = d.symbol.volume_step; oIn.lots.step = st; oIn.lots.min = d.symbol.volume_min;
        const pstep = (10 ** -d.symbol.digits).toFixed(d.symbol.digits);
        ["entry", "sl", "tp"].forEach(k => oIn[k].step = pstep); }
      ORD.orders = d.orders; ORD.positions = d.positions; ORD.halted = d.halted;
      if (!ORD.acct) ORD.acct = d.broker === "paper" ? "paper account" : `MT5 account${d.account?.login ? " #" + d.account.login : ""}`;
      $("#ordAcct").textContent = "Default account: " + ORD.acct;
    } catch (e) { if (my === ORD.seq) oMsg(e.message, "err"); }
    oRender(); draw();
  }
  async function oAcct() {          // the account label from the gateway (absent on a direct worker)
    try { const s = await api("/me/service"); const a = s.account;
      if (a) ORD.acct = `${a.label} (${a.kind === "paper" ? "paper" : "MT5" + (a.mt5_login ? " #" + a.mt5_login : "")})`; } catch { }
    if (ORD.acct) $("#ordAcct").textContent = "Default account: " + ORD.acct;
  }
  function oSet(k, p) { oIn[k].value = p == null ? "" : String(rp(p)); ORD.plan = null; $("#ordConfirm").hidden = true; oRender(); draw(); }
  function oToggle(v) {
    ORD.open = v; put("order", v ? "1" : "0");
    $("#ordPanel").hidden = !v; $("#ordToggle").classList.toggle("primary", v);
    if (v) { oAcct(); oLoad(true); } else { ORD.pick = null; }
    draw();
  }
  if (isAdmin) {
    $("#ordToggle").hidden = false;
    $("#ordToggle").onclick = () => oToggle(!ORD.open);
    document.querySelectorAll("#ordSide button").forEach(b => b.onclick = () => { ORD.side = b.dataset.v; oSet("sl", num(oIn.sl.value)); });
    $("#ordType").onchange = e => { ORD.type = e.target.value;
      if (ORD.type === "pending" && !num(oIn.entry.value) && D) oIn.entry.value = String(rp(oBuy() ? D.ask : D.bid));
      oSet("sl", num(oIn.sl.value)); };
    Object.values(oIn).forEach(i => i.addEventListener("input", () => { ORD.plan = null; $("#ordConfirm").hidden = true; oRender(); draw(); }));
    document.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => {
      const k = b.dataset.pick;
      if (k === "entry" && ORD.type === "market") { ORD.type = "pending"; }
      ORD.pick = ORD.pick === k ? null : k; oRender(); });
    $("#ordAtr").onclick = () => {
      const e = oEntry();
      if (e == null || !B || len() < 16) { oMsg("Set the entry first (or choose Market).", "err"); return; }
      let s = 0; for (let i = len() - 15; i < len() - 1; i++) s += Math.max(B.h[i], B.c[i - 1]) - Math.min(B.l[i], B.c[i - 1]);
      const a = s / 14, d = oBuy() ? 1 : -1;
      oIn.sl.value = String(rp(e - d * a)); oSet("tp", e + d * 2 * a);
      oMsg(`ATR(14) on ${tf} = ${fmt(a)}: SL 1 × ATR, TP 2 × ATR.`);
    };
    $("#ordClear").onclick = () => { oIn.entry.value = oIn.sl.value = oIn.tp.value = ""; ORD.pick = null; oMsg(""); oSet("sl", null); };
    $("#ordReview").onclick = async () => {
      const c = oCalc();
      if (c.bad?.length) { oMsg("Fix: " + c.bad.join("; "), "err"); return; }
      const body = { symbol: sym, side: ORD.side, type: ORD.type, entry: ORD.type === "pending" ? c.e : null,
                     sl: c.sl, tp: c.tp, volume: c.lots };
      ORD.busy = true; oRender(); oMsg("Checking…");
      try {
        const p = await api("/api/manual/order", { method: "POST", body: JSON.stringify({ ...body, check_only: true }) });
        ORD.plan = body; oMsg("");
        const box = $("#ordConfirm"), what = p.type === "market" ? `at market (about ${p.entry})` : `${p.kind.toUpperCase()} at ${p.entry}`;
        box.replaceChildren(
          el("p", {}, el("b", {}, `${p.side.toUpperCase()} ${p.volume} lot ${p.symbol} ${what}`), ` on ${ORD.acct || "your default account"}.`),
          el("p", {}, `Stop loss ${p.sl ?? "none"}${p.sl != null ? ` (${p.sl_pips} pips, −${usd(p.risk)})` : ""} · ` +
                      `Take profit ${p.tp ?? "none"}${p.tp != null ? ` (${p.tp_pips} pips, +${usd(p.reward)})` : ""}` +
                      (p.rr ? ` · risk : reward 1 : ${p.rr}` : "")),
          p.sl == null ? el("p", { class: "warn" }, "⚠ No stop loss: the loss on this trade is not limited.") : "",
          p.type === "market" ? el("p", { class: "muted" }, "A market order fills at the price when you confirm, which may differ slightly.") : "",
          el("div", { style: "display:flex;gap:8px" },
            el("button", { type: "button", class: "primary", onclick: oPlace }, `Place ${p.side.toUpperCase()} order`),
            el("button", { type: "button", onclick: () => { box.hidden = true; ORD.plan = null; } }, "Back")));
        box.hidden = false;
      } catch (e) { oMsg(e.message, "err"); }
      ORD.busy = false; oRender();
    };
    if (get("order") === "1") oToggle(true);
    setInterval(() => { if (ORD.open && !document.hidden) oLoad(); }, 5000);
    document.addEventListener("keydown", ev => { if (ev.key === "Escape" && ORD.pick) { ORD.pick = null; oRender(); } });
  }
  async function oPlace(ev) {
    if (!ORD.plan) return;
    ev.target.disabled = true;
    try {
      const r = await api("/api/manual/order", { method: "POST", body: JSON.stringify(ORD.plan) });
      $("#ordConfirm").hidden = true; ORD.plan = null;
      oMsg(r.type === "market" ? `Order #${r.ticket} filled at ${r.price ?? r.entry}.` : `Pending ${r.kind} order #${r.ticket} placed at ${r.entry}.`, "ok");
    } catch (e) { oMsg(e.message, "err"); ev.target.disabled = false; }
    oLoad();
  }
  // chart drawing: the order's lines (draggable), plus this symbol's pending manual orders and open manual positions
  function paintOrder(ctx, g, S) {
    if (!ORD.open) return;
    const same = s => (s || "").toUpperCase() === sym.toUpperCase() || (ORD.info && s === ORD.info.name);
    const marks = [];
    ORD.orders.filter(o => same(o.symbol)).forEach(o => marks.push([o.price, OCOL.pend, `${o.side.toUpperCase()} ${o.kind.toUpperCase()} ${o.volume} #${o.ticket}`, [2, 3]]));
    ORD.positions.filter(p => same(p.symbol)).forEach(p => marks.push([p.open_price, OCOL.pos, `${p.side.toUpperCase()} ${p.volume} #${p.ticket} ${p.profit >= 0 ? "+" : ""}${money(p.profit)}`, [2, 3]]));
    const c = oCalc();
    const mine = [["entry", c.e, ORD.type === "market" ? "Entry (market)" : `Entry ${(c.kind || "").toUpperCase()}`],
                  ["sl", c.sl, "SL" + (c.risk != null ? " −" + usd(c.risk) : "")], ["tp", c.tp, "TP" + (c.reward != null ? " +" + usd(c.reward) : "")]];
    ctx.save(); ctx.beginPath(); ctx.rect(0, g.mainT, g.x1, g.mainB - g.mainT); ctx.clip();
    ctx.font = "600 11px " + getComputedStyle(document.body).fontFamily; ctx.textBaseline = "bottom"; ctx.textAlign = "left";
    const label = (y, t, col) => { const w = ctx.measureText(t).width + 10; ctx.fillStyle = "rgba(255,255,255,.9)"; ctx.fillRect(6, y - 16, w, 15);
      ctx.fillStyle = col; ctx.fillText(t, 11, y - 3); };
    marks.forEach(([p, col, t, dash]) => { const y = Math.round(S.y(p)) + .5; ctx.strokeStyle = col; ctx.setLineDash(dash); line(ctx, 0, y, g.x1, y); ctx.setLineDash([]); label(y, t, col); });
    if (c.e != null && c.sl != null) { ctx.fillStyle = "rgba(207,34,46,.07)"; const a = S.y(c.e), b = S.y(c.sl); ctx.fillRect(0, Math.min(a, b), g.x1, Math.abs(a - b)); }
    if (c.e != null && c.tp != null) { ctx.fillStyle = "rgba(26,127,55,.07)"; const a = S.y(c.e), b = S.y(c.tp); ctx.fillRect(0, Math.min(a, b), g.x1, Math.abs(a - b)); }
    mine.forEach(([k, p, t]) => { if (p == null) return; const y = Math.round(S.y(p)) + .5, act = ORD.drag === k || ORD.hover === k;
      ctx.strokeStyle = OCOL[k]; ctx.lineWidth = act ? 2.5 : 1.5; ctx.setLineDash(k === "entry" && ORD.type === "market" ? [6, 4] : []);
      line(ctx, 0, y, g.x1, y); ctx.setLineDash([]); ctx.lineWidth = 1; label(y, t + (k !== "entry" || ORD.type === "pending" ? "  ⇕ drag" : ""), OCOL[k]); });
    ctx.restore();
    mine.forEach(([k, p]) => { if (p == null) return; const y = S.y(p); if (y >= g.mainT && y <= g.mainB) axisTag(ctx, g, y, fmt(p), OCOL[k]); });
    if (ORD.pick && mouse && mouse.x < g.x1 && mouse.y > g.mainT && mouse.y < g.mainB) {
      ctx.fillStyle = OCOL[ORD.pick]; ctx.font = "600 11px " + getComputedStyle(document.body).fontFamily; ctx.textAlign = "left"; ctx.textBaseline = "bottom";
      ctx.fillText(`Click to set ${ORD.pick === "sl" ? "stop loss" : ORD.pick === "tp" ? "take profit" : "entry"} at ${fmt(S.p(mouse.y))}  (Esc = cancel)`, mouse.x + 12, mouse.y - 6);
    }
  }
  // which of the order's lines (entry only when pending) is under the pointer
  function oHit(x, y) {
    if (!ORD.open || !lastS) return null;
    const g = geom();
    if (x > g.axX + AX || y < g.mainT || y > g.mainB) return null;
    let best = null, bd = 8;
    for (const k of ["sl", "tp", "entry"]) {
      if (k === "entry" && ORD.type === "market") continue;
      const p = oLvl(k); if (p == null) continue;
      const d = Math.abs(lastS.y(p) - y); if (d <= bd) { bd = d; best = k; }
    }
    return best;
  }

  // full screen: the whole Market chart section
  // Real full screen when the browser allows it; otherwise the section fills the browser window (Esc leaves).
  const sec = $("#sec-chart"), fsBtn = $("#fullscreen");
  const isMax = () => document.fullscreenElement === sec || sec.classList.contains("mk-max");
  const fsLabel = () => { fsBtn.textContent = isMax() ? "⤡ Exit full screen" : "⛶ Full screen"; draw(); };
  const setMax = v => { sec.classList.toggle("mk-max", v); document.body.style.overflow = v ? "hidden" : ""; fsLabel(); };
  fsBtn.onclick = () => {
    if (document.fullscreenElement) { document.exitFullscreen(); return; }
    if (sec.classList.contains("mk-max")) { setMax(false); return; }
    if (sec.requestFullscreen) sec.requestFullscreen().catch(() => setMax(true)); else setMax(true);
  };
  document.addEventListener("fullscreenchange", fsLabel);
  document.addEventListener("keydown", ev => { if (ev.key === "Escape" && sec.classList.contains("mk-max")) setMax(false); });

  new ResizeObserver(draw).observe(cv);
  window.addEventListener("resize", draw);
  refreshHeader?.().catch?.(() => {});
  setInterval(() => refreshHeader?.().catch?.(() => {}), 5000);
  load(true);
})();
