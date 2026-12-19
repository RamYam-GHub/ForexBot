/* Live trade-plan preview for the New bot form: entry, SL, TP, trailing start, break-even trigger and the
 * trailing-SL steps along an example price path, drawn at today's price. Redraws as the form changes.
 * Uses the page's api(), el(), formData(), strategies and the form #botForm. */
(() => {
  const form = document.getElementById("botForm");
  if (!form) return;
  const box = el("details", { class: "tp-box", open: "" },
    el("summary", {}, "📈 Trade plan preview ", el("span", { class: "muted" }, "· what the SL, TP and trailing stop will do, at today's price")),
    el("div", { class: "tp-head" },
      el("span", { class: "tp-tabs", role: "group", "aria-label": "Side" },
        el("button", { type: "button", class: "sm on", "data-side": "buy" }, "BUY example"),
        el("button", { type: "button", class: "sm", "data-side": "sell" }, "SELL example")),
      el("span", { class: "tp-msg muted" })),
    el("div", { class: "tp-body" }, el("div", { class: "tp-chart" }), el("div", { class: "tp-facts" })));
  form.querySelector(".row").before(box);
  const chart = box.querySelector(".tp-chart"), facts = box.querySelector(".tp-facts"), msg = box.querySelector(".tp-msg");
  let side = "buy", Q = null, qSym = "", qAt = 0, timer = 0;
  box.querySelectorAll("[data-side]").forEach(b => b.onclick = () => {
    side = b.dataset.side;
    box.querySelectorAll("[data-side]").forEach(x => x.classList.toggle("on", x === b));
    draw();
  });

  const C = { entry: "#0969da", sl: "#cf222e", tp: "#1a7f37", act: "#9a6700", be: "#bc4c00", trail: "#8250df", path: "#8c959f" };
  const ns = "http://www.w3.org/2000/svg";
  const mk = (t, a = {}) => { const e = document.createElementNS(ns, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
  const money = v => (v < 0 ? "−" : "") + Math.abs(v).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });

  async function quote(sym) {
    if (!sym) return null;
    if (Q && qSym === sym.toUpperCase() && Date.now() - qAt < 15000) return Q;
    try { Q = await api("/api/quote/" + encodeURIComponent(sym)); qSym = sym.toUpperCase(); qAt = Date.now(); msg.textContent = ""; }
    catch (e) { Q = null; msg.textContent = "No live price for " + sym + ": " + e.message; }
    return Q;
  }

  /** Example path + trailing simulation. All distances in price units. */
  function simulate(d, q, buy) {
    const pip = q.pip, s = buy ? 1 : -1;
    const entry = buy ? q.ask : q.bid;
    const slD = Math.max(d.sl_pips || 0, q.stops_level_pips || 0) * pip;
    const tpD = d.tp_pips ? Math.max(d.tp_pips, q.stops_level_pips || 0) * pip : null;
    const trD = d.trail_pips ? d.trail_pips * pip : null;
    const actD = (d.trail_activation_pips || 0) * pip, stepD = (d.trail_step_pips || 0) * pip;
    const beR = d.breakeven_r || null;
    const sl0 = entry - s * slD, tp = tpD ? entry + s * tpD : null;
    // peak of the example move: just short of TP when something can protect profit first, else to TP
    let peakD = tpD ? tpD : Math.max(actD + 3 * (trD || slD), 2 * slD);
    const protects = (trD && actD < (tpD || Infinity) * 0.85) || (beR && beR * slD < (tpD || Infinity) * 0.85);
    if (tpD && protects) peakD = tpD * 0.85;
    const up = 70, down = 50, path = [];
    for (let i = 0; i <= up; i++) {
      const f = i / up, wig = Math.sin(i * 0.9) * 0.06 * peakD * (1 - f);
      path.push(entry + s * (peakD * (f * f * (3 - 2 * f)) + wig));
    }
    for (let i = 1; i <= down; i++) path.push(entry + s * (peakD - (peakD + slD) * (i / down) * 1.1));
    // walk the path
    let sl = sl0, exit = null, steps = [], beAt = null;
    const slLine = [];
    for (let i = 0; i < path.length; i++) {
      const p = path[i], prof = s * (p - entry);
      if (beR && beAt === null && prof >= beR * slD && s * (sl - entry) < 0) { sl = entry; beAt = i; steps.push({ i, sl, be: true }); }
      if (trD && prof >= actD) {
        const cand = p - s * trD;
        if (s * (cand - sl) >= (stepD || 0) && s * (cand - sl) > 0) { sl = cand; steps.push({ i, sl }); }
      }
      slLine.push(sl);
      if (tp !== null && s * (p - tp) >= 0) { exit = { i, price: tp, why: "tp" }; break; }
      if (s * (p - sl) <= 0) { exit = { i, price: sl, why: steps.length ? (beAt !== null && steps.length === 1 ? "be" : "trail") : "sl" }; break; }
    }
    return { entry, sl0, tp, slD, tpD, trD, actD, stepD, beR, path: path.slice(0, (exit?.i ?? path.length - 1) + 1), slLine, steps, exit, s,
             act: trD ? entry + s * actD : null, beLevel: beR ? entry + s * beR * slD : null };
  }

  function lotsFor(d, q, slPips) {
    const step = q.volume_step || 0.01, dec = Math.max(0, Math.round(-Math.log10(step)));
    let lots = d.lots || 0.01;
    if (d.risk_percent) lots = q.equity * d.risk_percent / 100 / (slPips * (q.pip_value_per_lot || 10));
    lots = Math.min(q.volume_max || 100, Math.max(q.volume_min || 0.01, Math.floor(lots / step + 1e-9) * step));
    return +lots.toFixed(dec);
  }

  let AT = null, atKey = "", atAt = 0;
  async function atrPips(d) {               // ATR stops: ATR(period) of the bot's timeframe, in pips
    const key = [d.symbol, d.timeframe, d.atr_period || 14].join("|");
    if (key === atKey && Date.now() - atAt < 60000) return AT;
    try { AT = (await api(`/api/atr/${encodeURIComponent((d.symbol || "").trim())}?timeframe=${d.timeframe}&period=${d.atr_period || 14}`)).atr_pips; }
    catch { AT = null; }
    atKey = key; atAt = Date.now();
    return AT;
  }
  let OS = null, osKey = "", osAt = 0;
  async function ownStops(d) {             // the SL / TP the strategy itself would set for a trade entered now
    const key = JSON.stringify([d.strategy, d.params, d.symbol, d.timeframe]);
    if (key === osKey && Date.now() - osAt < 60000) return OS;
    try { OS = await api("/api/strategies/stops", { method: "POST", body: JSON.stringify({ strategy: d.strategy, params: d.params || {}, symbol: (d.symbol || "").trim(), timeframe: d.timeframe }) }); }
    catch { OS = null; }
    osKey = key; osAt = Date.now();
    return OS;
  }

  async function draw() {
    let d;
    try { d = formData(form); } catch { return; }
    const st = (typeof strategies !== "undefined" ? strategies : []).find(s => s.name === d.strategy);
    const q = await quote((d.symbol || "").trim());
    if (!q) { chart.replaceChildren(); facts.replaceChildren(); return; }
    const inMoney = d.stop_mode === "money";
    d = pipStops(d, q);                      // $ stops -> pips at the bot's lots, then the same preview as pips
    const inAtr = d.stop_mode === "atr", atrP = inAtr ? await atrPips(d) : null;
    d = atrStops(d, atrP);                   // same rule as the server's atr_stops()
    const os = st?.sets_own_stops ? await ownStops(d) : null;
    if (os?.available) d = { ...d, sl_pips: os.sl_pips, tp_pips: os.tp_pips };  // the strategy's own levels replace the pip fields
    const buy = side === "buy", S = simulate(d, q, buy), dg = q.digits, pip = q.pip;
    const px = v => v.toFixed(dg), P = v => (v / pip).toFixed(1);
    const lots = lotsFor(d, q, S.slD / pip), perPip = lots * (q.pip_value_per_lot || 10), cur = q.currency || "";

    // ---------------- chart
    const W = 760, H = 270, L = 8, R = 210, T = 14, B = 22;
    const ys = [S.sl0, S.entry, ...S.path, ...(S.tp !== null ? [S.tp] : []), ...S.slLine];
    let lo = Math.min(...ys), hi = Math.max(...ys); const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    const n = Math.max(S.path.length - 1, 1);
    const x = i => L + 40 + i / n * (W - L - R - 40), y = v => T + (hi - v) / (hi - lo) * (H - T - B);
    const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "tp-svg", role: "img", "aria-label": "Trade plan preview" });
    // zones
    if (S.tp !== null) svg.append(mk("rect", { x: x(0), y: Math.min(y(S.tp), y(S.entry)), width: W - R - x(0), height: Math.abs(y(S.tp) - y(S.entry)), fill: "rgba(26,127,55,.07)" }));
    svg.append(mk("rect", { x: x(0), y: Math.min(y(S.sl0), y(S.entry)), width: W - R - x(0), height: Math.abs(y(S.sl0) - y(S.entry)), fill: "rgba(207,34,46,.07)" }));
    const hline = (v, col, dash, label, sub) => {
      if (v === null || v === undefined) return;
      svg.append(mk("line", { x1: L, x2: W - R + 4, y1: y(v), y2: y(v), stroke: col, "stroke-width": dash ? 1 : 1.6, "stroke-dasharray": dash || "" }));
      const t = mk("text", { x: W - R + 10, y: y(v) - 1, fill: col, "font-size": 11.5, "font-weight": 600 }); t.textContent = label; svg.append(t);
      if (sub) { const u = mk("text", { x: W - R + 10, y: y(v) + 12, fill: "#656d76", "font-size": 10.5 }); u.textContent = sub; svg.append(u); }
    };
    hline(S.tp, C.tp, "", `TP ${px(S.tp ?? 0)}`, S.tp !== null ? `+${P(S.tpD)} pips · +${money(S.tpD / pip * perPip)} ${cur}` : "");
    hline(S.act, C.act, "3 3", `Trail starts ${S.act !== null ? px(S.act) : ""}`, S.act !== null ? `+${P(S.actD)} pips` : "");
    hline(S.beLevel, C.be, "2 4", `Break-even at ${S.beLevel !== null ? px(S.beLevel) : ""}`, S.beR ? `+${S.beR}R` : "");
    hline(S.entry, C.entry, "6 4", `${buy ? "BUY" : "SELL"} ${px(S.entry)}`, `${lots} lot · ${money(perPip)} ${cur}/pip`);
    hline(S.sl0, C.sl, "", `SL ${px(S.sl0)}`, `−${P(S.slD)} pips · −${money(S.slD / pip * perPip)} ${cur}`);
    // price path (example)
    svg.append(mk("polyline", { points: S.path.map((v, i) => `${x(i)},${y(v)}`).join(" "), fill: "none", stroke: C.path, "stroke-width": 1.6, "stroke-dasharray": "5 3" }));
    // trailing / break-even SL as a step line
    if (S.steps.length) {
      let pts = `${x(0)},${y(S.sl0)}`, prev = S.sl0;
      S.slLine.forEach((v, i) => { if (v !== prev) { pts += ` ${x(i)},${y(prev)} ${x(i)},${y(v)}`; prev = v; } });
      pts += ` ${x(S.slLine.length - 1)},${y(prev)}`;
      svg.append(mk("polyline", { points: pts, fill: "none", stroke: C.trail, "stroke-width": 2.2 }));
      const showDots = S.steps.length <= 30;
      S.steps.forEach((st, k) => {
        if (!showDots && k !== S.steps.length - 1 && !st.be) return;
        svg.append(mk("circle", { cx: x(st.i), cy: y(st.sl), r: st.be ? 4.5 : 3, fill: st.be ? C.be : C.trail, stroke: "#fff", "stroke-width": 1 }));
      });
      const last = S.steps[S.steps.length - 1];
      const t = mk("text", { x: x(last.i) + 6, y: y(last.sl) + (buy ? 15 : -7), fill: C.trail, "font-size": 11, "text-anchor": "start", "font-weight": 600 });
      t.textContent = `SL moved ${S.steps.length}× → ${px(last.sl)}`;
      svg.append(t);
    }
    // entry + exit markers
    svg.append(mk("circle", { cx: x(0), cy: y(S.entry), r: 5, fill: C.entry, stroke: "#fff", "stroke-width": 1.5 }));
    if (S.exit) {
      const col = S.exit.why === "tp" ? C.tp : S.exit.why === "sl" ? C.sl : C.trail;
      svg.append(mk("path", { d: `M${x(S.exit.i) - 6},${y(S.exit.price) - 6} l12,12 m0,-12 l-12,12`, stroke: col, "stroke-width": 2.4 }));
    }
    const cap = mk("text", { x: L + 40, y: H - 6, fill: "#656d76", "font-size": 10.5 });
    cap.textContent = "Example path only (dashed): price first moves your way, then reverses. Spread not drawn.";
    svg.append(cap);
    chart.replaceChildren(svg);

    // ---------------- facts
    const exitPips = S.exit ? S.s * (S.exit.price - S.entry) / pip : null;
    const why = { tp: "take profit hit", sl: "stop loss hit", trail: "trailing SL hit", be: "break-even SL hit" }[S.exit?.why] || "";
    const rr = S.tpD ? (S.tpD / S.slD).toFixed(2) : null;
    const li = (k, v, cls = "") => el("div", { class: "tp-fact" }, el("span", {}, k), el("b", { class: cls }, v));
    facts.replaceChildren(
      inMoney ? el("div", { class: "tp-note" }, `Stops in dollars at ${d.lots} lot (${money(perPip)} ${cur} per pip): SL $${d.sl_money} = ${d.sl_pips} pips` +
        (d.tp_money ? `, TP $${d.tp_money} = ${d.tp_pips} pips` : ", no TP") +
        (d.trail_start_money ? `, trailing starts at +$${d.trail_start_money} (${d.trail_activation_pips} pips), locks $${d.trail_lock_money || 0}, then moves $${d.trail_step_money || 0} (${d.trail_step_pips} pips) at a time.` : ", no trailing.")) : "",
      st?.exit_at_bar_close && (d.params || {}).exit_at_candle_close !== false ? el("div", { class: "tp-warn" }, `${st.name} closes every trade at the close of the candle it opened in, so most trades end before reaching the SL, TP or trailing levels shown here.`) : "",
      inAtr ? el("div", { class: atrP ? "tp-note" : "tp-warn" }, atrP
        ? `ATR stops at the current ${d.timeframe} ATR(${d.atr_period || 14}) of ${atrP} pips: SL ${d.sl_atr} × ATR = ${d.sl_pips} pips, ` +
          (d.tp_pips ? `TP 1:${d.rr} = ${d.tp_pips} pips` : "no TP") +
          (d.breakeven_r ? `, break-even at +${d.breakeven_r}R` : "") +
          (d.trail_pips ? `, then a ${d.trail_atr} × ATR (${d.trail_pips} pips) trailing stop from +${d.trail_start_r}R (${d.trail_activation_pips} pips).` : ", no trailing.") +
          " The distances change with volatility."
        : "No ATR available for this symbol / timeframe right now, so the ATR stops can't be previewed.") : "",
      st?.sets_own_stops && os?.available ? el("div", { class: "tp-note" }, `${st.name} sets its own stops: ${os.how}. At the current ${os.timeframe} ATR(14) of ${os.atr_pips} pips that is SL ${os.sl_pips} pips` +
        (os.tp_pips ? ` and TP ${os.tp_pips} pips` : "") + `, shown here. The form's SL / TP pip fields are ignored; the distances change with volatility.`) :
      st?.sets_own_stops ? el("div", { class: "tp-warn" }, `${st.name} sets its own SL/TP from price levels, so these pip values are not used for its trades. The picture shows the trailing / break-even rules only.`) : "",
      li("Risk at SL", `−${P(S.slD)} pips · −${money(S.slD / pip * perPip)} ${cur}`, "neg"),
      li("Target", S.tpD ? `+${P(S.tpD)} pips · +${money(S.tpD / pip * perPip)} ${cur}` : "none (exits by SL / trailing / opposite signal)", S.tpD ? "pos" : ""),
      li("Reward : risk", rr ? `${rr} : 1` : "–"),
      li("Trailing", S.trD ? `starts at +${P(S.actD)} pips, follows ${P(S.trD)} pips behind, moves ≥ ${P(S.stepD)} pips each time` : "off"),
      S.beR ? li("Break-even", `SL to entry at +${S.beR}R (+${P(S.beR * S.slD)} pips)`) : "",
      S.steps.length ? li("In this example", `SL moved ${S.steps.length}× from ${px(S.sl0)} to ${px(S.steps.at(-1).sl)}`) : "",
      S.exit ? li("Example exit", `${why}: ${exitPips >= 0 ? "+" : ""}${exitPips.toFixed(1)} pips · ${money(exitPips * perPip)} ${cur}`, exitPips >= 0 ? "pos" : "neg") : "",
      (d.sl_pips || 0) < (q.stops_level_pips || 0) ? el("div", { class: "tp-warn" }, `SL ${d.sl_pips} pips is inside the broker's minimum (${q.stops_level_pips} pips): it will be widened.`) : "",
      S.slD / pip < (q.spread_pips || 0) * 1.5 ? el("div", { class: "tp-warn" }, `The SL is barely wider than the spread (${q.spread_pips} pips), so it will be hit by noise. Consider a wider SL or the ATR stops idea.`) : "");
  }

  const soon = () => { clearTimeout(timer); timer = setTimeout(draw, 250); };
  form.addEventListener("input", soon);
  form.addEventListener("change", soon);
  setInterval(() => { if (box.open && !document.hidden) { qAt = 0; draw(); } }, 15000);
  box.addEventListener("toggle", () => box.open && draw());
  window.TradePlan = { draw };
  setTimeout(draw, 600);
})();
