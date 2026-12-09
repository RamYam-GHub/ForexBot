/* Live position chart: a right-hand panel that opens when an open position is clicked.
 * Candles + strategy indicators + entry / SL / TP / trailing-stop levels, a crosshair with
 * bar details on hover, wheel zoom, drag to pan, and a time slider (navigator) at the bottom.
 * Plain canvas, no libraries. Uses the dashboard's global api() and el() helpers. */
(() => {
  const C = { up: "#1a7f37", down: "#d1242f", grid: "#eaeef2", axis: "#656d76", text: "#1f2328", line: "#d0d7de",
              entry: "#0969da", sl: "#cf222e", tp: "#1a7f37", trail: "#8250df", act: "#9a6700", bid: "#57606a",
              cross: "#8c959f", buy: "#1a7f37", sell: "#d1242f", exit: "#bc4c00" };
  const PALETTE = ["#0969da", "#bc4c00", "#8250df", "#1b7c83", "#bf3989", "#953800", "#0550ae"];
  const AXIS_W = 74, TIME_H = 24, PANEL_H = 70, MAIN_H = 330, RIGHT_PAD = 6, MIN_BARS = 15, POLL_MS = 3000;
  const TFS = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"];

  let D = null, bars = [], ticket = null, tf = null, timer = null, closed = false, loading = false;
  let mode = "open", closeTime = null;             // "closed" = a finished trade from Trade history (no live updates)
  let btReq = null;                                // mode "backtest": the backtest request + the trade row
  const isClosed = () => mode !== "open";         // closed and backtest trades: finished, no live updates
  const isBt = () => mode === "backtest";
  const view = { s: 0, n: 120 }, hidden = new Set();
  const yz = { scale: 1, off: 0 };                 // manual price zoom (scale < 1 = zoomed in), off = price shift
  let maximized = localStorage.getItem("pcMax") === "1";
  let mouse = null, drag = null, navDrag = null;

  // ---------------------------------------------------------------- DOM
  const panel = el("aside", { id: "pc", class: "pc", "aria-hidden": "true", "aria-label": "Position chart", tabindex: "-1" });
  panel.innerHTML = `
    <div class="pc-head">
      <div class="pc-title"><b class="pc-name">Position</b><span class="pc-sub muted"></span></div>
      <span class="pc-live" title="Refreshes every ${POLL_MS / 1000}s"><i></i>Live</span>
      <span class="pc-done" hidden title="A finished trade: the chart does not update">Closed trade</span>
      <label class="pc-tf">Timeframe <select></select></label>
      <span class="pc-zoom" role="group" aria-label="Chart zoom">
        <button class="sm pc-zout" title="Zoom out: more candles (−, or mouse wheel down)" aria-label="Zoom out">−</button>
        <button class="sm pc-zin" title="Zoom in: fewer candles (+, or mouse wheel up)" aria-label="Zoom in">+</button>
        <button class="sm pc-yin" title="Stretch the price scale (Ctrl + wheel, or drag the price axis)" aria-label="Zoom price in">↕+</button>
        <button class="sm pc-yout" title="Compress the price scale" aria-label="Zoom price out">↕−</button>
        <button class="sm pc-yauto" title="Auto-fit the price scale to the visible candles (double-click the price axis)">Auto</button>
      </span>
      <button class="sm pc-reset" title="Show the trade from entry to now (double-click the chart does the same)">Reset</button>
      <button class="sm pc-max" title="Maximize (M)" aria-label="Maximize chart" aria-pressed="false">⤢</button>
      <button class="sm pc-x" aria-label="Close chart" title="Close (Esc)">✕</button>
    </div>
    <div class="pc-body">
      <div class="pc-banner" hidden></div>
      <div class="pc-stats"></div>
      <div class="pc-legend"></div>
      <div class="pc-chartwrap"><canvas class="pc-main"></canvas><div class="pc-tip" hidden></div></div>
      <div class="pc-navwrap"><canvas class="pc-nav" title="Time slider: drag the window to scroll, drag its edges to zoom"></canvas></div>
      <div class="pc-range muted"></div>
      <div class="pc-info"></div>
      <div class="pc-trail"></div>
    </div>`;
  document.body.append(panel);
  const q = s => panel.querySelector(s);
  const cv = q(".pc-main"), nav = q(".pc-nav"), tip = q(".pc-tip"), tfSel = q(".pc-tf select");
  tfSel.append(...TFS.map(t => el("option", { value: t }, t)));

  // ---------------------------------------------------------------- formatting
  const dg = () => D?.digits ?? 5;
  const fp = v => v == null ? "–" : Number(v).toFixed(dg());
  const money = v => (v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const sgn = v => (v > 0 ? "+" : "") + v;
  const pipsOf = d => d / D.pip;
  const fmtFull = ms => new Date(ms).toLocaleString(undefined, { weekday: "short", day: "2-digit", month: "short",
                                                                   hour: "2-digit", minute: "2-digit" });
  const fmtHM = ms => new Date(ms).toLocaleTimeString(undefined, { hour: "2-digit", minute: "2-digit" });
  const fmtDay = ms => new Date(ms).toLocaleDateString(undefined, { day: "2-digit", month: "short" });
  const colorFor = (name, k) => /^TP/i.test(name) ? "#2da44e" : /^SL/i.test(name) ? "#e16f24" : PALETTE[k % PALETTE.length];

  // ---------------------------------------------------------------- open / close / load
  function open(t, opts = {}) {
    const m = opts.backtest ? "backtest" : opts.closed ? "closed" : "open";
    if (ticket !== t || mode !== m) { ticket = t; tf = null; D = null; bars = []; hidden.clear(); closed = false; yz.scale = 1; yz.off = 0; }
    mode = m; closeTime = opts.closeTime || null; btReq = opts.backtest || null;
    if (isBt()) openFolds.add("review");
    q(".pc-live").hidden = isClosed(); q(".pc-done").hidden = !isClosed();
    q(".pc-reset").title = isClosed() ? "Show the trade from entry to exit (double-click the chart does the same)"
                                      : "Show the trade from entry to now (double-click the chart does the same)";
    panel.setAttribute("aria-label", isBt() ? "Backtest trade chart" : isClosed() ? "Closed trade chart" : "Position chart");
    q(".pc-done").textContent = isBt() ? "Backtest trade" : "Closed trade";
    panel.classList.add("open"); panel.setAttribute("aria-hidden", "false");
    document.body.classList.add("pc-open");
    document.body.classList.toggle("pc-max-open", maximized);
    markRow();
    clearInterval(timer);
    load(true);
    if (!isClosed()) timer = setInterval(() => !document.hidden && load(false), POLL_MS);
    panel.focus({ preventScroll: true });
  }
  function close() {
    clearInterval(timer); timer = null; ticket = null;
    panel.classList.remove("open"); panel.setAttribute("aria-hidden", "true");
    document.body.classList.remove("pc-open", "pc-max-open");
    markRow();
  }
  function markRow() {
    document.querySelectorAll("tr[data-ticket]").forEach(r =>
      r.classList.toggle("selected", Number(r.dataset.ticket) === ticket));
    document.querySelectorAll("tr[data-bt]").forEach(r => r.classList.toggle("selected", isBt() && r.dataset.bt === String(ticket)));
  }

  async function load(reset) {
    if (loading || ticket == null) return;
    loading = true;
    const t = ticket;
    try {
      const qs = new URLSearchParams();
      if (tf) qs.set("timeframe", tf);
      if (isClosed() && closeTime) qs.set("close_time", closeTime);
      const d = isBt()
        ? await api("/api/backtest/trade-chart", { method: "POST", body: JSON.stringify({ ...btReq, chart_timeframe: tf }) })
        : await api(`/api/${isClosed() ? "history" : "positions"}/${t}/chart${qs.size ? "?" + qs : ""}`);
      if (t !== ticket) return;
      const follow = !D || view.s + view.n >= bars.length - 0.5;
      const prevLen = bars.length;
      D = d; tf = d.timeframe; tfSel.value = tf; closed = false;
      bars = d.times.map((ts, i) => ({ t: Date.parse(ts), o: d.open[i], h: d.high[i], l: d.low[i], c: d.close[i] }));
      const f = d.forming, ft = f && Date.parse(f.time);
      if (f && ft > bars.at(-1).t) bars.push({ t: ft, o: f.open, h: f.high, l: f.low, c: f.close, forming: true });
      if (reset || !prevLen) resetView();
      else if (follow) view.s = Math.max(0, bars.length - view.n);
      banner("");
      renderStats(); renderLegend(); renderInfo(); draw();
    } catch (e) {
      if (t !== ticket) return;
      if (/not found/i.test(e.message) && !isClosed()) {
        closed = true; clearInterval(timer);
        banner(`Position #${t} is closed. Live updates stopped. See <a href="/history">Trade history</a> for the result.`);
      } else if (e.message === "Not Found") {   // FastAPI's own 404: the running server predates this endpoint
        banner("The server is running an older version without this chart. Restart the Forex Bot server, then click the trade again.");
      } else banner("Chart update failed: " + escapeHtml(e.message));
      if (!D) q(".pc-name").textContent = isBt() ? "Backtest trade" : `#${t}`;
    } finally { loading = false; }
  }
  function banner(html) { const b = q(".pc-banner"); b.hidden = !html; b.innerHTML = html; }
  const escapeHtml = s => String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function entryIndex() {
    const t = Date.parse(D.position.open_time);
    let i = bars.findIndex(b => b.t > t) - 1;
    if (i < -1) i = bars.length - 1;
    return i;  // -1 = entry is before the loaded history
  }
  function exitIndex() { return isClosed() && D?.closed ? Math.min(D.closed.exit_index, bars.length - 1) : bars.length - 1; }
  function resetView() {
    const N = bars.length, ei = entryIndex();
    if (isClosed()) {   // entry - 30 candles ... exit + 20 candles
      const from = Math.max(0, (ei >= 0 ? ei : 0) - 30), to = Math.min(N, exitIndex() + 21);
      view.n = Math.max(MIN_BARS * 2, Math.min(N, to - from)); view.s = Math.max(0, Math.min(from, N - view.n));
      return;
    }
    const from = ei >= 0 ? Math.max(0, ei - 30) : 0;
    view.n = Math.max(MIN_BARS * 4, Math.min(N, Math.max(120, N - from)));
    view.s = Math.max(0, N - view.n);
  }

  // ---------------------------------------------------------------- stats strip & text
  function stat(label, value, sub, cls = "") {
    return el("div", { class: "pc-stat" }, el("span", {}, label), el("b", { class: cls }, value), sub ? el("small", {}, sub) : "");
  }
  function renderStats() {
    const p = D.position, buy = p.side === "buy", sign = buy ? 1 : -1, vpp = D.pip_value_per_lot * p.volume;
    const bot = D.bot;
    q(".pc-name").textContent = isBt() ? `Backtest ${p.side.toUpperCase()} ${p.volume} ${D.symbol}`
                                       : `#${p.ticket} ${p.side.toUpperCase()} ${p.volume} ${D.symbol}`;
    q(".pc-sub").textContent = bot ? ` · ${bot.name} · ${bot.strategy} · ${D.timeframe}` : ` · manual / no bot · ${D.timeframe}`;
    const slP = p.sl ? sign * (p.sl - p.open_price) / D.pip : null;
    const tpP = p.tp ? sign * (p.tp - p.open_price) / D.pip : null;
    const rr = slP && tpP && slP < 0 ? (tpP / -slP).toFixed(2) : null;
    const tr = D.trail;
    let trTxt = "Off", trSub = "";
    if (tr) {
      if (tr.active) { trTxt = "Active"; trSub = tr.next_sl ? `next ${fp(tr.next_sl)}` : `${tr.pips}p behind`; }
      else { trTxt = "Waiting"; trSub = `${(tr.activation_pips - p.pips).toFixed(1)}p to go`; }
    }
    q(".pc-stats").style.removeProperty("--pc-cols");
    const held = (isClosed() ? Date.parse(D.closed.close_time) : Date.now()) - Date.parse(p.open_time);
    const hh = Math.floor(held / 3.6e6), mm = Math.floor(held / 6e4) % 60;
    if (isClosed()) {
      const c = D.closed, tr2 = D.trail;
      const moved = p.initial_sl != null && p.sl != null && Math.abs(p.initial_sl - p.sl) > D.pip / 10;
      q(".pc-stats").style.setProperty("--pc-cols", tr2 ? 7 : 6);
      q(".pc-stats").replaceChildren(
        stat("Entry", fp(p.open_price), fmtFull(Date.parse(p.open_time))),
        stat("Exit", fp(c.close_price), `${REASON[c.reason] || c.reason} · ${hh}h${String(mm).padStart(2, "0")}m`),
        stat("P/L " + D.currency, money(p.profit), `${sgn(p.pips)}p${c.commission || c.swap ? " · fees " + money(c.commission + c.swap) : ""}`,
             p.profit > 0 ? "pos" : p.profit < 0 ? "neg" : ""),
        stat("SL (final)", fp(p.sl), slP == null ? "none" : `${sgn(slP.toFixed(1))}p${moved ? ` · from ${p.initial_sl_actual ? "" : "~"}${fp(p.initial_sl)}` : ""}`,
             slP == null ? "" : slP >= 0 ? "pos" : ""),
        stat("TP", fp(p.tp), tpP == null ? "none" : `${sgn(tpP.toFixed(1))}p${rr ? " · 1:" + rr : ""}`),
        stat("Best / worst", c.mfe_pips == null ? "–" : `${sgn(c.mfe_pips)}p`, c.mae_pips == null ? "" : `worst ${c.mae_pips}p`,
             c.mfe_pips > 0 ? "pos" : ""),
        ...(tr2 ? [stat("Trail", tr2.active ? "Reached" : "Not reached", tr2.active ? "SL trailed" : `needed +${tr2.activation_pips}p`,
                        tr2.active ? "pos" : "")] : []));
      return;
    }
    q(".pc-stats").replaceChildren(
      stat("Entry", fp(p.open_price), `${fmtHM(Date.parse(p.open_time))} · ${hh}h${String(mm).padStart(2, "0")}m`),
      stat(buy ? "Bid" : "Ask", fp(p.current_price), `spr ${((D.tick.ask - D.tick.bid) / D.pip).toFixed(1)}p`),
      stat("P/L " + D.currency, money(p.profit), `${sgn(p.pips)}p`, p.profit > 0 ? "pos" : p.profit < 0 ? "neg" : ""),
      stat("SL", fp(p.sl), slP == null ? "none!" : `${sgn(slP.toFixed(1))}p · ${money(slP * vpp)}`,
           slP == null ? "neg" : slP >= 0 ? "pos" : ""),
      stat("TP", fp(p.tp), tpP == null ? "none" : `${sgn(tpP.toFixed(1))}p${rr ? " · 1:" + rr : ""}`),
      stat("Trail", trTxt, trSub, tr?.active ? "pos" : ""));
  }

  function renderLegend() {
    const items = [
      ["Entry", C.entry, "dash"], ["Stop loss", C.sl, "solid"], ["Take profit", C.tp, "solid"],
      ...(D.trail ? [["Trail start", C.act, "dot"], ["Trailing SL", C.trail, "solid"]] : []),
      isClosed() ? ["Exit", C.exit, "dash"] : ["Live price", C.bid, "dash"],
      ...Object.keys(D.overlays).map((k, i) => [k, colorFor(k, i), "solid", true]),
    ];
    q(".pc-legend").replaceChildren(...items.map(([name, col, style, toggle]) => {
      const b = el("button", { class: "pc-key" + (hidden.has(name) ? " off" : ""), type: "button",
                               title: "Click to show / hide", "aria-pressed": String(!hidden.has(name)) },
        el("i", { class: style, style: `border-color:${col}` }), name);
      b.onclick = () => { hidden.has(name) ? hidden.delete(name) : hidden.add(name); renderLegend(); draw(); };
      return b;
    }), ...(D.signals.length ? [el("span", { class: "pc-keytxt" }, el("b", { style: `color:${C.buy}` }, "▲"), " buy / ",
                                   el("b", { style: `color:${C.sell}` }, "▼"), " sell signal")] : []));
  }

  function renderInfo() {
    const p = D.position, bot = D.bot, tr = D.trail, buy = p.side === "buy";
    const parts = [];
    if (D.review) parts.push(fold("review", D.position.pips > 0 ? "Trade review: what worked and what to improve"
                                                                : "Why this trade lost, and how to fix it", reviewBox()));
    if (isClosed()) parts.push(fold("result", "How this trade ended", el("ul", {}, ...closedNotes().map(s => el("li", {}, s)))));
    if (D.state?.length)
      parts.push(fold("state", "Strategy right now", el("ul", {}, ...D.state.map(s => el("li", {}, s)))));
    const how = [];
    if (!bot) how.push("This position was not opened by a bot (or its bot was deleted): no trailing, no strategy indicators. SL/TP stay as set.");
    else {
      how.push(D.sets_own_stops
        ? `SL and TP were set by the ${bot.strategy} strategy from its price levels (the bot's SL/TP pips are not used).`
        : `SL ${bot.sl_pips} pips and TP ${bot.tp_pips ?? "none"} pips from the entry price, set by the bot when it opened the trade.`);
      if (tr) how.push(`Trailing: once the ${buy ? "bid" : "ask"} is ${tr.activation_pips} pips in profit (${fp(tr.activation_price)}), ` +
        `the SL follows ${tr.pips} pips behind it, moving in steps of at least ${tr.step_pips} pips and never backwards. ` +
        `The purple line shows the trailing SL: ${D.sl_log.some(x => x.reason === "trail") ? "actual moves made by the engine" :
        "an estimate replayed on candle closes (the engine checks every few seconds, so the real SL can be slightly tighter)"}.`);
      else how.push("Trailing is off for this bot, so the SL stays where it is until hit (or you edit the bot and add Trailing pips).");
      how.push(bot.close_on_opposite ? "Close on opposite = Yes: an opposite signal closes this position."
                                     : "Close on opposite = No: only SL, TP, the trailing stop or you close it.");
    }
    parts.push(fold("how", "How this trade is managed", el("ul", {}, ...how.map(s => el("li", {}, s)))));
    parts.push(el("p", { class: "pc-help muted" },
      "Wheel / + − : zoom time · Ctrl+wheel, ↑↓ or drag the price axis: zoom price · drag: pan · double-click: reset · M: maximize · slider: drag window / edges · local time"));
    q(".pc-info").replaceChildren(...parts);
    renderTrail();
  }
  function reviewBox() {
    const r = D.review, ICON = { loss: "✖", warn: "⚠", good: "✔", info: "ℹ" };
    return el("div", { class: "pc-review" },
      el("p", { class: "pc-rv-head" }, r.headline,
        r.risk_pips != null ? ` Risk ${r.risk_pips} pips` : "", r.atr_pips != null ? ` · ATR ${r.atr_pips} pips at entry` : "",
        D.spread_pips != null ? ` · spread ${D.spread_pips} pips` : ""),
      ...r.findings.map(f => el("div", { class: "pc-rv pc-rv-" + f.level },
        el("b", {}, `${ICON[f.level] || ""} ${f.title}`),
        f.why ? el("p", {}, f.why) : "",
        f.fix ? el("p", { class: "pc-rv-fix" }, el("span", {}, "How to fix: "), f.fix) : "")),
      el("p", { class: "muted pc-small" }, "Judge a strategy on many trades: change one setting at a time and re-run the backtest to compare."));
  }
  const REASON = { trail: "trailing stop", opposite: "opposite signal", time: "time stop", end: "end of test data",
                   sl: "stop loss", tp: "take profit", manual: "closed by you", client: "closed by you", expert: "closed by the bot",
                   mobile: "closed (mobile)", web: "closed (web)", stop_out: "margin stop-out",
                   "candle close": "candle close", "opposite signal": "opposite signal", "time stop": "time stop",
                   "kill switch": "kill switch", "daily loss limit": "daily loss limit" };
  function closedNotes() {
    const p = D.position, c = D.closed, out = [], buy = p.side === "buy";
    const moved = p.initial_sl != null && p.sl != null && Math.abs(p.initial_sl - p.sl) > D.pip / 10;
    const tightened = moved && (buy ? p.sl > p.initial_sl : p.sl < p.initial_sl);
    const why = {
      sl: `The stop loss at ${fp(p.sl)} was hit` + (moved ? ` (it had moved from ${p.initial_sl_actual ? "" : "about "}${fp(p.initial_sl)}: ${tightened
            ? "the trailing stop / breakeven locked in part of the move" : "it was widened"})` : "") + ".",
      tp: `The take profit at ${fp(p.tp)} was hit.`,
      trail: `The trailing stop at ${fp(p.sl)} was hit after it had moved from ${fp(p.initial_sl)}.`,
      opposite: "The strategy signalled the other direction, so the backtest closed it (Close on opposite = Yes).",
      time: "It reached the time stop (maximum candles open).",
      end: "It was still open when the test data ended, so it was closed at the last price.",
      expert: "The bot closed it (opposite signal, time stop, kill switch or another rule).",
      manual: "It was closed manually.", client: "It was closed manually.", stop_out: "The broker closed it on a margin stop-out.",
      "candle close": "The bot closed it when its candle closed (the strategy exits every trade at the candle close).",
      "opposite signal": "The bot closed it because the strategy signalled the other direction (Close on opposite = Yes).",
      "time stop": "The bot closed it because it reached the time stop (maximum candles open).",
      "kill switch": "It was closed by the kill switch.", "daily loss limit": "It was closed because the daily loss limit was hit." };
    out.push(why[c.reason] || `Closed (${c.reason}).`);
    out.push(`Result ${sgn(p.pips)} pips, ${money(p.profit)} ${D.currency} after commission and swap.`);
    if (c.mfe_pips != null) {
      out.push(`While it was open, price reached ${sgn(c.mfe_pips)} pips in favour and ${c.mae_pips} pips against ` +
               "(from candle highs / lows, so the entry and exit candles can exaggerate this).");
      if (p.pips < 0 && c.mfe_pips > Math.abs(p.pips))
        out.push("It was in profit by more than it finally lost: a trailing stop or a breakeven rule could have saved this trade.");
      if (c.reason === "tp" && c.mfe_pips > p.pips * 1.5)
        out.push("Price kept going well past the take profit: a wider TP or a trailing exit would have captured more.");
    }
    return out;
  }
  const openFolds = new Set();
  function fold(key, title, body) {
    const d = el("details", { class: "pc-card pc-fold" }, el("summary", {}, title), body);
    d.open = openFolds.has(key);
    d.addEventListener("toggle", () => d.open ? openFolds.add(key) : openFolds.delete(key));
    return d;
  }

  // ---------------------------------------------------------------- trailing-stop movement (bottom)
  function trailMoves() {
    const p = D.position, sign = p.side === "buy" ? 1 : -1, path = trailPath(), moves = [];
    const locked = sl => sl == null ? null : sign * (sl - p.open_price) / D.pip;
    if (path.actual) {
      let prev = null;
      for (const e of D.sl_log) {
        if (e.sl == null) continue;
        if (e.reason === "trail" && prev != null) {
          const t = Date.parse(e.time), i = Math.max(0, bars.findIndex(b => b.t > t) - 1);
          moves.push({ t, price: bars[i]?.c, from: prev, to: e.sl, locked: locked(e.sl), actual: true });
        }
        prev = e.sl;
      }
    } else {
      let prev = path[0]?.sl ?? null;
      for (const s of path.slice(1)) {
        if (s.sl != null && prev != null && s.sl !== prev)
          moves.push({ t: bars[s.i].t, price: bars[s.i].c, from: prev, to: s.sl, locked: locked(s.sl), actual: false });
        prev = s.sl ?? prev;
      }
    }
    const initial = path.actual ? (D.sl_log.find(e => e.sl != null)?.sl ?? D.position.sl) : (path[0]?.sl ?? D.position.sl);
    return { moves, path, initial, locked };
  }
  function renderTrail() {
    const box = q(".pc-trail"), p = D.position, tr = D.trail, sign = p.side === "buy" ? 1 : -1;
    if (!tr) {
      box.replaceChildren(el("div", { class: "pc-card" }, el("h4", {}, "Trailing stop movement"),
        el("p", { class: "muted pc-small" }, D.bot ? "Trailing is off for this bot: the SL does not move. Add Trailing pips to the bot to enable it."
                                                   : "Not a bot position: nothing trails it.")));
      return;
    }
    const { moves, path, initial, locked } = trailMoves();
    const cur = p.sl, lk = locked(cur) ?? 0;
    const total = initial != null && cur != null ? sign * (cur - initial) / D.pip : 0;
    const chip = (k, v, cls = "") => el("span", { class: "pc-chip" }, el("span", {}, k), el("b", { class: cls }, v));
    const head = el("div", { class: "pc-chips" },
      chip("Status", isClosed() ? (tr.active ? "trailed" : "never started") : tr.active ? "trailing" : "waiting", tr.active ? "pos" : ""),
      chip("Starts at", `${fp(tr.activation_price)} (+${tr.activation_pips}p)`),
      chip("Distance / step", `${tr.pips}p / ${tr.step_pips}p`),
      chip("Initial SL", fp(initial)), chip(isClosed() ? "Final SL" : "Current SL", fp(cur)),
      chip("Moved", `${moves.length}× · ${sgn(total.toFixed(1))}p`),
      chip(lk >= 0 ? "Locked" : "At risk", `${sgn(lk.toFixed(1))}p · ${money(lk * D.pip_value_per_lot * p.volume)}`,
           lk > 0 ? "pos" : lk < 0 ? "neg" : ""),
      ...(tr.next_sl != null ? [chip("Next SL now", fp(tr.next_sl), "pos")] : []));
    const rows = moves.slice().reverse().slice(0, 50).map((m, k) => el("tr", {},
      el("td", {}, moves.length - k), el("td", {}, fmtFull(m.t)), el("td", {}, fp(m.price)),
      el("td", {}, `${fp(m.from)} → ${fp(m.to)}`), el("td", { class: "pos" }, sgn((sign * (m.to - m.from) / D.pip).toFixed(1)) + "p"),
      el("td", { class: m.locked >= 0 ? "pos" : "neg" }, sgn(m.locked.toFixed(1)) + "p")));
    const src = !moves.length ? "" : moves[0].actual ? "· actual engine moves" : "· estimated from candle closes";
    box.replaceChildren(el("div", { class: "pc-card" },
      el("h4", {}, "Trailing stop movement ", el("span", { class: "muted" }, src)),
      head, trailSvg(path),
      moves.length ? el("div", { class: "pc-trail-tbl" }, el("table", {},
        el("tr", {}, ...["#", "Time", "Price", "SL", "Moved", "SL vs entry"].map(h => el("th", {}, h))), ...rows))
        : el("p", { class: "muted pc-small" }, isClosed()
              ? (tr.active ? (Math.abs(total) >= 0.1
                    ? `The SL moved ${sgn(total.toFixed(1))}p (${fp(initial)} → ${fp(cur)}) on live ticks between candle closes, so the candle-close replay shows no step.`
                    : "Trailing started but the SL never needed to move before the trade closed.")
                           : `The SL never trailed: price did not reach the trail start ${fp(tr.activation_price)} before the trade closed.`)
              : tr.active ? "Trailing is active; the SL has not needed to move yet."
              : `No moves yet. The SL starts trailing when the ${p.side === "buy" ? "bid" : "ask"} reaches ${fp(tr.activation_price)}.`)));
  }
  function trailSvg(path) {
    const ns = "http://www.w3.org/2000/svg", W = 600, H = 110, L = 4, R = 40, T = 6, B = 6;
    const mk = (t, a) => { const e = document.createElementNS(ns, t); for (const k in a) e.setAttribute(k, a[k]); return e; };
    const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "pc-trail-svg", preserveAspectRatio: "none" });
    const ei = Math.max(0, entryIndex()), idx = [];
    for (let i = ei; i <= exitIndex(); i++) idx.push(i);
    if (idx.length < 2) return svg;
    const p = D.position, vals = [p.open_price, D.trail.activation_price];
    idx.forEach(i => vals.push(bars[i].c)); path.forEach(s => s.sl != null && vals.push(s.sl)); if (p.sl) vals.push(p.sl);
    let lo = Math.min(...vals), hi = Math.max(...vals); const pad = (hi - lo) * .08 || D.pip; lo -= pad; hi += pad;
    const x = i => L + (i - ei) / (exitIndex() - ei) * (W - L - R), y = v => T + (hi - v) / (hi - lo) * (H - T - B);
    const label = (v, col, txt) => { const t = mk("text", { x: W - R + 4, y: y(v) + 3, fill: col, "font-size": 9 }); t.textContent = txt; svg.append(t); };
    const line = (v, col, dash, txt) => { svg.append(mk("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: col, "stroke-dasharray": dash, "vector-effect": "non-scaling-stroke" })); label(v, col, txt); };
    line(p.open_price, C.entry, "4 3", "Entry");
    line(D.trail.activation_price, C.act, "2 2", "Start");
    svg.append(mk("polyline", { points: idx.map(i => `${x(i)},${y(bars[i].c)}`).join(" "), fill: "none", stroke: "#8c959f",
                                "stroke-width": 1.2, "vector-effect": "non-scaling-stroke" }));
    const pts = []; let prev = null;
    for (const s of path) {
      if (s.sl == null) continue;
      if (prev != null && prev !== s.sl) pts.push(`${x(s.i)},${y(prev)}`);
      pts.push(`${x(s.i)},${y(s.sl)}`); prev = s.sl;
    }
    if (prev != null) { pts.push(`${W - R},${y(prev)}`); label(prev, C.trail, "SL"); }
    svg.append(mk("polyline", { points: pts.join(" "), fill: "none", stroke: C.trail, "stroke-width": 2, "vector-effect": "non-scaling-stroke",
                                "stroke-dasharray": path.actual ? "" : "5 3" }));
    return svg;
  }

  // ---------------------------------------------------------------- geometry
  function layout() {
    const panels = Object.keys(D?.panels || {});
    const W = cv.parentElement.clientWidth;
    const mainH = maximized
      ? Math.max(MAIN_H, window.innerHeight - panel.getBoundingClientRect().top - (cv.parentElement.offsetTop - q(".pc-body").offsetTop)
                   - panels.length * PANEL_H - TIME_H - 100)
      : MAIN_H;
    const H = mainH + panels.length * PANEL_H + TIME_H;
    return { W, H, plotW: W - AXIS_W, mainH, panels, slots: view.n + RIGHT_PAD };
  }
  function clampView() {
    const N = bars.length;
    view.n = Math.max(Math.min(MIN_BARS, N), Math.min(view.n, N));
    view.s = Math.max(0, Math.min(view.s, N - view.n + RIGHT_PAD - 1));
  }
  function setupCanvas(c, W, H) {
    const r = window.devicePixelRatio || 1;
    if (c.width !== Math.round(W * r) || c.height !== Math.round(H * r)) {
      c.width = Math.round(W * r); c.height = Math.round(H * r);
      c.style.width = W + "px"; c.style.height = H + "px";
    }
    const ctx = c.getContext("2d");
    ctx.setTransform(r, 0, 0, r, 0, 0);
    return ctx;
  }
  function niceStep(span, target) {
    const raw = span / target, mag = 10 ** Math.floor(Math.log10(raw)), n = raw / mag;
    return (n < 1.5 ? 1 : n < 3 ? 2 : n < 7 ? 5 : 10) * mag;
  }
  const idxSeries = (arr, i) => (bars[i]?.forming ? null : arr?.[i] ?? null);

  /** Lines drawn on the price pane: [{key, price, color, label, style}] */
  function priceLines() {
    const p = D.position, L = [];
    const add = (key, price, color, label, style) => price != null && !hidden.has(key) && L.push({ key, price, color, label, style });
    add("Entry", p.open_price, C.entry, "Entry", "dash");
    add("Stop loss", p.sl, C.sl, "SL", "solid");
    add("Take profit", p.tp, C.tp, "TP", "solid");
    if (D.trail) {
      add("Trail start", D.trail.activation_price, C.act, "Trail start", "dot");
      if (D.trail.next_sl != null) add("Trailing SL", D.trail.next_sl, C.trail, "Next SL", "dot");
    }
    if (isClosed()) add("Exit", p.current_price, C.exit, "Exit", "dash");
    else add("Live price", p.current_price, C.bid, p.side === "buy" ? "Bid" : "Ask", "dash");
    return L;
  }

  // ---------------------------------------------------------------- main draw
  function draw() {
    if (!D || !bars.length || !panel.classList.contains("open")) return;
    clampView();
    const G = layout(), ctx = setupCanvas(cv, G.W, G.H);
    const { plotW, mainH } = G, bw = plotW / G.slots;
    const x = i => (i - view.s + 0.5) * bw;
    const i0 = Math.max(0, Math.floor(view.s)), i1 = Math.min(bars.length - 1, Math.ceil(view.s + G.slots));
    ctx.clearRect(0, 0, G.W, G.H);
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;

    // price range: visible candles (+ position levels when they are not too far away)
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i <= i1; i++) { lo = Math.min(lo, bars[i].l); hi = Math.max(hi, bars[i].h); }
    if (!isFinite(lo)) { lo = bars.at(-1).l; hi = bars.at(-1).h; }
    const base = Math.max(hi - lo, D.pip * 5);
    for (const l of priceLines()) if (l.price > lo - base * 1.5 && l.price < hi + base * 1.5) { lo = Math.min(lo, l.price); hi = Math.max(hi, l.price); }
    const est = trailPath();
    for (const s of est) if (s.i >= i0 && s.i <= i1 && s.sl != null && s.sl > lo - base * 1.5 && s.sl < hi + base * 1.5) { lo = Math.min(lo, s.sl); hi = Math.max(hi, s.sl); }
    const pad = (hi - lo) * 0.08; lo -= pad; hi += pad;
    if (yz.scale !== 1 || yz.off !== 0) {
      const mid = (lo + hi) / 2 + yz.off, half = (hi - lo) / 2 * yz.scale;
      lo = mid - half; hi = mid + half;
    }
    const y = v => 8 + (hi - v) / (hi - lo) * (mainH - 16);
    q(".pc-yauto").classList.toggle("on", yz.scale !== 1 || yz.off !== 0);
    G.y = y; G.lo = lo; G.hi = hi; G.x = x; G.bw = bw; G.i0 = i0; G.i1 = i1;

    // grid + price axis
    const step = niceStep(hi - lo, 7);
    ctx.textAlign = "left"; ctx.textBaseline = "middle";
    for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) {
      ctx.strokeStyle = C.grid; ctx.lineWidth = 1; hline(ctx, 0, plotW, y(v));
      ctx.fillStyle = C.axis; ctx.fillText(v.toFixed(dg()), plotW + 6, y(v));
    }
    // time grid
    const tStep = Math.max(1, Math.round(90 / bw));
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    for (let i = Math.ceil(i0 / tStep) * tStep; i <= i1; i += tStep) {
      ctx.strokeStyle = C.grid; vline(ctx, x(i), 0, G.H - TIME_H);
      const prev = bars[i - tStep], b = bars[i];
      const label = !prev || fmtDay(prev.t) !== fmtDay(b.t) ? fmtDay(b.t) + " " + fmtHM(b.t) : fmtHM(b.t);
      ctx.fillStyle = C.axis; ctx.fillText(label, x(i), G.H - TIME_H + 6);
    }
    ctx.strokeStyle = C.line; vline(ctx, plotW + .5, 0, G.H - TIME_H); hline(ctx, 0, G.W, G.H - TIME_H + .5);

    ctx.save(); ctx.beginPath(); ctx.rect(0, 0, plotW, mainH); ctx.clip();
    drawZones(ctx, G);
    // strategy overlays
    Object.entries(D.overlays).forEach(([name, vals], k) => {
      if (hidden.has(name)) return;
      ctx.strokeStyle = colorFor(name, k); ctx.lineWidth = 1.4; ctx.setLineDash([]);
      polyline(ctx, i0, i1, i => idxSeries(vals, i), x, y);
    });
    // candles
    const cw = Math.max(1, Math.min(bw * 0.7, 14));
    for (let i = i0; i <= i1; i++) {
      const b = bars[i], up = b.c >= b.o, col = up ? C.up : C.down, xc = Math.round(x(i)) + .5;
      ctx.strokeStyle = col; ctx.fillStyle = col; ctx.globalAlpha = b.forming ? .55 : 1;
      vline(ctx, xc, y(b.h), y(b.l));
      const top = y(Math.max(b.o, b.c)), h = Math.max(1, Math.abs(y(b.o) - y(b.c)));
      if (cw > 3 && up) { ctx.fillStyle = "#fff"; ctx.fillRect(xc - cw / 2, top, cw, h); ctx.strokeRect(xc - cw / 2, top, cw, h); }
      else ctx.fillRect(xc - cw / 2, top, cw, h);
      ctx.globalAlpha = 1;
    }
    // trailing SL path (step line)
    if (D.trail && !hidden.has("Trailing SL") && est.length) {
      ctx.strokeStyle = C.trail; ctx.lineWidth = 2; ctx.setLineDash(est.actual ? [] : [6, 3]);
      ctx.beginPath(); let started = false, prev = null;
      for (const s of est) {
        if (s.sl == null) continue;
        const xa = x(s.i) - bw / 2, xb = x(s.i) + bw / 2;
        if (!started) { ctx.moveTo(xa, y(s.sl)); started = true; } else if (prev !== s.sl) ctx.lineTo(xa, y(s.sl));
        ctx.lineTo(xb, y(s.sl)); prev = s.sl;
      }
      ctx.stroke(); ctx.setLineDash([]);
    }
    // signals
    for (const s of D.signals) {
      if (s.i < i0 || s.i > i1 || hidden.has("signals")) continue;
      const b = bars[s.i], buy = s.side === "buy", yy = buy ? y(b.l) + 12 : y(b.h) - 12;
      tri(ctx, x(s.i), yy, buy, buy ? C.buy : C.sell, 6);
    }
    // entry marker
    const ei = entryIndex();
    if (ei >= i0 && ei <= i1) {
      const buy = D.position.side === "buy";
      ctx.strokeStyle = C.entry; ctx.setLineDash([2, 3]); vline(ctx, x(ei), 0, mainH); ctx.setLineDash([]);
      const yy = y(D.position.open_price);
      ctx.fillStyle = C.entry; ctx.beginPath(); ctx.arc(x(ei), yy, 4.5, 0, 7); ctx.fill();
      ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.stroke(); ctx.lineWidth = 1;
      tag(ctx, x(ei) + 8, yy + (buy ? 14 : -14), `${buy ? "BUY" : "SELL"} ${D.position.volume}`, buy ? C.buy : C.sell, "left");
    }
    // exit marker (closed trades)
    if (isClosed()) {
      const xi = exitIndex();
      if (xi >= i0 && xi <= i1) {
        const yy = y(D.closed.close_price), win = D.position.profit >= 0;
        ctx.strokeStyle = C.exit; ctx.setLineDash([2, 3]); vline(ctx, x(xi), 0, mainH); ctx.setLineDash([]);
        ctx.fillStyle = C.exit; ctx.beginPath(); ctx.rect(x(xi) - 4.5, yy - 4.5, 9, 9); ctx.fill();
        ctx.strokeStyle = "#fff"; ctx.lineWidth = 1.5; ctx.stroke(); ctx.lineWidth = 1;
        tag(ctx, x(xi) + 8, yy + (D.position.side === "buy" ? -14 : 14),
            `EXIT ${String(D.closed.reason).toUpperCase()} ${sgn(D.position.pips)}p`, win ? C.up : C.down, "left");
      }
    }
    // horizontal position lines
    for (const l of priceLines()) {
      if (l.price < lo || l.price > hi) continue;
      ctx.strokeStyle = l.color; ctx.lineWidth = l.key === "Stop loss" || l.key === "Take profit" ? 1.5 : 1;
      ctx.setLineDash(l.style === "dash" ? [6, 4] : l.style === "dot" ? [2, 3] : []);
      hline(ctx, 0, plotW, Math.round(y(l.price)) + .5); ctx.setLineDash([]);
    }
    ctx.restore();

    // axis tags (pinned to the edge when off-screen)
    for (const l of priceLines()) {
      const off = l.price > hi ? -1 : l.price < lo ? 1 : 0;
      const yy = off < 0 ? 10 : off > 0 ? mainH - 10 : y(l.price);
      tag(ctx, plotW + 2, yy, (off < 0 ? "▲ " : off > 0 ? "▼ " : "") + fp(l.price), l.color, "axis");
      if (!off) { ctx.textAlign = "right"; ctx.textBaseline = "bottom"; ctx.fillStyle = l.color; ctx.fillText(l.label, plotW - 4, yy - 2); }
      else tag(ctx, plotW - 4, yy, `${l.label} ${off < 0 ? "above" : "below"}`, l.color, "right", true);
    }

    // indicator panels
    G.panelBox = [];
    G.panels.forEach((name, k) => {
      const P = D.panels[name], top = mainH + k * PANEL_H, h = PANEL_H;
      const vals = []; for (let i = i0; i <= i1; i++) { const v = idxSeries(P.values, i); if (v != null) vals.push(v); }
      let [a, b] = P.range || [Math.min(...vals), Math.max(...vals)];
      if (!isFinite(a) || !isFinite(b) || a === b) { a = (a || 0) - 1; b = (b || 0) + 1; }
      const yy = v => top + 6 + (b - v) / (b - a) * (h - 12);
      G.panelBox.push({ name, top, h, a, b, yy });
      ctx.strokeStyle = C.line; hline(ctx, 0, G.W, top + .5);
      ctx.fillStyle = C.axis; ctx.textAlign = "left"; ctx.textBaseline = "top"; ctx.fillText(name, 6, top + 4);
      for (const lv of P.levels || []) {
        ctx.strokeStyle = C.cross; ctx.setLineDash([4, 3]); hline(ctx, 0, plotW, yy(lv)); ctx.setLineDash([]);
        ctx.fillStyle = C.axis; ctx.textBaseline = "middle"; ctx.fillText(String(lv), plotW + 6, yy(lv));
      }
      ctx.save(); ctx.beginPath(); ctx.rect(0, top, plotW, h); ctx.clip();
      ctx.strokeStyle = PALETTE[(k + 2) % PALETTE.length]; ctx.lineWidth = 1.4;
      polyline(ctx, i0, i1, i => idxSeries(P.values, i), x, yy);
      ctx.restore();
    });

    drawCrosshair(ctx, G);
    lastG = G;
    drawNav();
  }
  let lastG = null;

  function trailPath() {
    if (!D.trail) return [];
    const log = D.sl_log.filter(e => e.sl != null);
    if (log.some(e => e.reason === "trail")) {  // real SL moves: map each to the bar it happened in
      const out = []; out.actual = true;
      const ei = Math.max(0, entryIndex());
      let k = 0, sl = log[0].sl;
      for (let i = ei; i <= exitIndex(); i++) {
        const end = bars[i + 1]?.t ?? Infinity;
        while (k < log.length && Date.parse(log[k].time) < end) sl = log[k++].sl;
        out.push({ i, sl });
      }
      if (out.length) out.at(-1).sl = D.position.sl ?? out.at(-1).sl;
      return out;
    }
    const out = D.trail.estimate.map(e => ({ i: e.i, sl: e.sl }));
    return out;
  }

  function drawZones(ctx, G) {
    const p = D.position, ei = Math.max(entryIndex(), 0), x0 = G.x(ei) - G.bw / 2;
    const x1 = isClosed() ? Math.min(G.plotW, G.x(exitIndex()) + G.bw / 2) : G.plotW;
    if (x0 > x1) return;
    const band = (a, b, col) => { if (a == null || b == null) return; ctx.fillStyle = col;
      ctx.fillRect(x0, Math.min(G.y(a), G.y(b)), x1 - x0, Math.abs(G.y(a) - G.y(b))); };
    if (!hidden.has("Stop loss")) band(p.open_price, p.sl, "rgba(207,34,46,.07)");
    if (!hidden.has("Take profit")) band(p.open_price, p.tp, "rgba(26,127,55,.07)");
  }

  function drawCrosshair(ctx, G) {
    tip.hidden = true;
    if (!mouse || drag || mouse.x > G.plotW || mouse.y > G.H - TIME_H) return;
    const i = Math.round(mouse.x / G.bw - 0.5 + view.s);
    if (i < 0 || i >= bars.length) return;
    const b = bars[i], xc = Math.round(G.x(i)) + .5;
    ctx.strokeStyle = C.cross; ctx.setLineDash([4, 4]); ctx.lineWidth = 1;
    vline(ctx, xc, 0, G.H - TIME_H); hline(ctx, 0, G.plotW, Math.round(mouse.y) + .5); ctx.setLineDash([]);
    // price / value label on the axis
    let val = null;
    if (mouse.y < G.mainH) val = fp(G.hi - (mouse.y - 8) / (G.mainH - 16) * (G.hi - G.lo));
    else { const pb = G.panelBox.find(p => mouse.y >= p.top && mouse.y < p.top + p.h);
           if (pb) val = (pb.b - (mouse.y - pb.top - 6) / (pb.h - 12) * (pb.b - pb.a)).toFixed(2); }
    if (val) tag(ctx, G.plotW + 2, mouse.y, val, C.text, "axis");
    tag(ctx, xc, G.H - TIME_H + 12, fmtFull(b.t), C.text, "center");

    // tooltip
    const p = D.position, sign = p.side === "buy" ? 1 : -1, ch = b.c - b.o;
    const row = (k, v, col) => `<div><span>${escapeHtml(k)}</span><b${col ? ` style="color:${col}"` : ""}>${v}</b></div>`;
    let h = `<div class="pc-tip-t">${escapeHtml(fmtFull(b.t))}${b.forming ? " · forming" : ""}</div>`;
    h += `<div class="pc-ohlc">${row("O", fp(b.o)) + row("H", fp(b.h)) + row("L", fp(b.l)) + row("C", fp(b.c), ch >= 0 ? C.up : C.down)}</div>`;
    h += row("Chg / range", `${sgn(pipsOf(ch).toFixed(1))}p / ${pipsOf(b.h - b.l).toFixed(1)}p`, ch >= 0 ? C.up : C.down);
    const ov = Object.entries(D.overlays).filter(([k]) => !hidden.has(k));
    if (ov.length || G.panels.length) h += `<hr>`;
    ov.forEach(([k, v]) => { const val = idxSeries(v, i); if (val != null) h += row(k, fp(val), colorFor(k, Object.keys(D.overlays).indexOf(k))); });
    G.panels.forEach(k => { const val = idxSeries(D.panels[k].values, i); if (val != null) h += row(k, val.toFixed(2)); });
    const ei = entryIndex();
    if (i >= ei && ei >= 0 && i <= exitIndex()) {
      h += `<hr>` + row("vs entry", `${sgn((sign * pipsOf(b.c - p.open_price)).toFixed(1))}p`,
                        sign * (b.c - p.open_price) >= 0 ? C.up : C.down);
      const tp = trailPath().find(s => s.i === i);
      if (tp?.sl != null) h += row(trailPath().actual ? "Trail SL" : "Trail SL ~", fp(tp.sl), C.trail);
    }
    if (i === ei) h += row("Entry", `${p.side.toUpperCase()} @ ${fp(p.open_price)}`, C.entry);
    if (isClosed() && i === exitIndex()) h += row("Exit", `${fp(D.closed.close_price)} · ${D.closed.reason} · ${sgn(p.pips)}p`, C.exit);
    const s = D.signals.find(s => s.i === i);
    if (s) h += row("Signal", s.side.toUpperCase(), s.side === "buy" ? C.buy : C.sell);
    tip.innerHTML = h; tip.hidden = false;
    const tw = tip.offsetWidth, th = tip.offsetHeight;
    let tx = mouse.x + 16; if (tx + tw > G.plotW) tx = mouse.x - tw - 16;
    let ty = mouse.y + 16; if (ty + th > G.H) ty = Math.max(0, mouse.y - th - 16);
    tip.style.transform = `translate(${Math.max(0, tx)}px, ${ty}px)`;
  }

  // ---------------------------------------------------------------- navigator (time slider)
  function drawNav() {
    const W = nav.parentElement.clientWidth - AXIS_W, H = 54, ctx = setupCanvas(nav, W, H), N = bars.length;
    ctx.clearRect(0, 0, W, H);
    if (N < 2) return;
    let lo = Infinity, hi = -Infinity; for (const b of bars) { lo = Math.min(lo, b.c); hi = Math.max(hi, b.c); }
    const X = i => i / (N - 1) * W, Y = v => 4 + (hi - v) / (hi - lo || 1) * (H - 8);
    ctx.beginPath(); ctx.moveTo(0, H);
    bars.forEach((b, i) => ctx.lineTo(X(i), Y(b.c))); ctx.lineTo(W, H); ctx.closePath();
    ctx.fillStyle = "rgba(9,105,218,.08)"; ctx.fill();
    ctx.beginPath(); bars.forEach((b, i) => i ? ctx.lineTo(X(i), Y(b.c)) : ctx.moveTo(X(i), Y(b.c)));
    ctx.strokeStyle = "#54aeff"; ctx.lineWidth = 1; ctx.stroke();
    const ei = entryIndex();
    if (ei >= 0) { ctx.strokeStyle = C.entry; ctx.setLineDash([2, 2]); vline(ctx, X(ei), 0, H); ctx.setLineDash([]); }
    const [a, b] = navWindow(W);
    ctx.fillStyle = "rgba(9,105,218,.12)"; ctx.fillRect(a, 0, b - a, H);
    ctx.fillStyle = "rgba(255,255,255,.55)"; ctx.fillRect(0, 0, a, H); ctx.fillRect(b, 0, W - b, H);
    ctx.strokeStyle = C.entry; ctx.lineWidth = 1.5; ctx.strokeRect(a + .5, .5, b - a - 1, H - 1);
    for (const hx of [a, b]) { ctx.fillStyle = "#fff"; ctx.fillRect(hx - 4, H / 2 - 10, 8, 20); ctx.strokeRect(hx - 4, H / 2 - 10, 8, 20); }
    const vs = Math.max(0, Math.floor(view.s)), ve = Math.min(N - 1, Math.ceil(view.s + view.n) - 1);
    q(".pc-range").textContent = `${fmtFull(bars[vs].t)} → ${fmtFull(bars[ve].t)} · ${ve - vs + 1} of ${N} candles`;
  }
  function navWindow(W) {
    const N = bars.length;
    return [Math.max(0, view.s / (N - 1) * W), Math.min(W, (view.s + view.n - 1) / (N - 1) * W)];
  }
  nav.addEventListener("pointerdown", e => {
    if (!D) return;
    const W = nav.clientWidth, [a, b] = navWindow(W), mx = e.offsetX, N = bars.length;
    const mode = Math.abs(mx - a) < 8 ? "l" : Math.abs(mx - b) < 8 ? "r" : mx > a && mx < b ? "m" : "jump";
    if (mode === "jump") { view.s = mx / W * (N - 1) - view.n / 2; draw(); navDrag = { mode: "m", x: mx, s: view.s, n: view.n }; }
    else navDrag = { mode, x: mx, s: view.s, n: view.n };
    nav.setPointerCapture(e.pointerId);
  });
  nav.addEventListener("pointermove", e => {
    const W = nav.clientWidth, [a, b] = D ? navWindow(W) : [0, 0];
    nav.style.cursor = navDrag ? (navDrag.mode === "m" ? "grabbing" : "ew-resize")
      : Math.abs(e.offsetX - a) < 8 || Math.abs(e.offsetX - b) < 8 ? "ew-resize" : e.offsetX > a && e.offsetX < b ? "grab" : "pointer";
    if (!navDrag) return;
    const d = (e.offsetX - navDrag.x) / W * (bars.length - 1);
    if (navDrag.mode === "m") view.s = navDrag.s + d;
    else if (navDrag.mode === "l") { const end = navDrag.s + navDrag.n; view.s = Math.min(navDrag.s + d, end - MIN_BARS); view.n = end - view.s; }
    else view.n = Math.max(MIN_BARS, navDrag.n + d);
    draw();
  });
  nav.addEventListener("pointerup", () => { navDrag = null; });

  // ---------------------------------------------------------------- chart interaction
  cv.addEventListener("pointermove", e => {
    mouse = { x: e.offsetX, y: e.offsetY };
    if (drag && lastG) {
      if (drag.axis) yz.scale = Math.min(20, Math.max(0.02, drag.scale * Math.exp((e.offsetY - drag.y) / 150)));
      else {
        view.s = drag.s - (e.offsetX - drag.x) / lastG.bw;
        if (drag.inMain && (yz.scale !== 1 || yz.off !== 0))
          yz.off = drag.off + (e.offsetY - drag.y) / (lastG.mainH - 16) * (drag.hi - drag.lo);
      }
    }
    cv.style.cursor = drag ? (drag.axis ? "ns-resize" : "grabbing")
      : lastG && e.offsetX > lastG.plotW && e.offsetY < lastG.mainH ? "ns-resize" : "crosshair";
    draw();
  });
  cv.addEventListener("pointerleave", () => { mouse = null; draw(); });
  cv.addEventListener("pointerdown", e => {
    if (!lastG) return;
    const axis = e.offsetX > lastG.plotW && e.offsetY < lastG.mainH;
    drag = { x: e.offsetX, y: e.offsetY, s: view.s, axis, scale: yz.scale, off: yz.off,
             inMain: e.offsetY < lastG.mainH, lo: lastG.lo, hi: lastG.hi };
    cv.setPointerCapture(e.pointerId);
  });
  cv.addEventListener("pointerup", () => { drag = null; cv.style.cursor = "crosshair"; draw(); });
  cv.addEventListener("dblclick", e => {
    if (lastG && e.offsetX > lastG.plotW) yAuto(); else { resetView(); yAuto(); }
  });
  cv.addEventListener("wheel", e => {
    if (!lastG) return;
    e.preventDefault();
    if (e.ctrlKey || e.metaKey || e.offsetX > lastG.plotW) {   // price zoom
      yz.scale = Math.min(20, Math.max(0.02, yz.scale * (e.deltaY > 0 ? 1.12 : 1 / 1.12))); draw(); return;
    }
    const anchor = view.s + e.offsetX / lastG.bw;           // bar under the cursor stays put
    const n = Math.max(MIN_BARS, Math.min(bars.length, view.n * (e.deltaY > 0 ? 1.15 : 1 / 1.15)));
    view.s = anchor - (anchor - view.s) * n / view.n; view.n = n;
    draw();
  }, { passive: false });
  panel.addEventListener("keydown", e => {
    if (e.target.tagName === "SELECT" || e.target.tagName === "INPUT") return;
    if (e.key === "Escape") maximized ? setMax(false) : close();
    else if (e.key === "m" || e.key === "M") setMax(!maximized);
    else if (e.key === "+" || e.key === "=") zoomTime(1 / 1.3);
    else if (e.key === "-" || e.key === "_") zoomTime(1.3);
    else if (e.key === "0") { resetView(); yAuto(); }
    else if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); yz.scale *= e.key === "ArrowUp" ? 1 / 1.12 : 1.12; draw(); }
    else if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      if (e.target.tagName === "SELECT") return;
      view.s += (e.key === "ArrowLeft" ? -1 : 1) * Math.max(1, view.n / 10); draw();
    }
  });
  document.addEventListener("keydown", e => { if (e.key === "Escape" && ticket != null && !panel.contains(e.target)) close(); });
  q(".pc-x").onclick = close;
  q(".pc-reset").onclick = () => { resetView(); yAuto(); };
  q(".pc-zin").onclick = () => zoomTime(1 / 1.3);
  q(".pc-zout").onclick = () => zoomTime(1.3);
  q(".pc-yin").onclick = () => { yz.scale = Math.max(0.02, yz.scale / 1.25); draw(); };
  q(".pc-yout").onclick = () => { yz.scale = Math.min(20, yz.scale * 1.25); draw(); };
  q(".pc-yauto").onclick = () => yAuto();
  q(".pc-max").onclick = () => setMax(!maximized);
  window.addEventListener("resize", () => maximized && draw());

  /** Time zoom keeping the right edge (latest candles) in place. */
  function zoomTime(f) {
    if (!bars.length) return;
    const right = view.s + view.n;
    view.n = Math.max(MIN_BARS, Math.min(bars.length, view.n * f));
    view.s = right - view.n;
    draw();
  }
  function yAuto() { yz.scale = 1; yz.off = 0; draw(); }
  function setMax(on) {
    maximized = on;
    localStorage.setItem("pcMax", on ? "1" : "0");
    panel.classList.toggle("max", on);
    // Only lock page scrolling while the panel is actually open (the saved "maximized" choice is applied on page load too)
    document.body.classList.toggle("pc-max-open", on && panel.classList.contains("open"));
    const b = q(".pc-max");
    b.textContent = on ? "⤡" : "⤢";
    b.title = on ? "Restore panel size (M or Esc)" : "Maximize (M)";
    b.setAttribute("aria-label", on ? "Restore chart size" : "Maximize chart");
    b.setAttribute("aria-pressed", String(on));
    requestAnimationFrame(draw);
  }
  setMax(maximized);
  tfSel.onchange = () => { tf = tfSel.value; bars = []; load(true); };
  new ResizeObserver(() => draw()).observe(q(".pc-chartwrap"));

  // ---------------------------------------------------------------- canvas helpers
  function hline(ctx, x0, x1, yy) { ctx.beginPath(); ctx.moveTo(x0, yy); ctx.lineTo(x1, yy); ctx.stroke(); }
  function vline(ctx, xx, y0, y1) { ctx.beginPath(); ctx.moveTo(xx, y0); ctx.lineTo(xx, y1); ctx.stroke(); }
  function polyline(ctx, i0, i1, get, x, y) {
    ctx.beginPath(); let pen = false;
    for (let i = i0; i <= i1; i++) {
      const v = get(i);
      if (v == null) { pen = false; continue; }
      pen ? ctx.lineTo(x(i), y(v)) : ctx.moveTo(x(i), y(v)); pen = true;
    }
    ctx.stroke();
  }
  function tri(ctx, xx, yy, up, col, s) {
    ctx.fillStyle = col; ctx.beginPath();
    if (up) { ctx.moveTo(xx, yy - s); ctx.lineTo(xx - s, yy + s); ctx.lineTo(xx + s, yy + s); }
    else { ctx.moveTo(xx, yy + s); ctx.lineTo(xx - s, yy - s); ctx.lineTo(xx + s, yy - s); }
    ctx.fill();
  }
  function tag(ctx, xx, yy, text, col, align, ghost) {
    ctx.font = "11px " + getComputedStyle(document.body).fontFamily;
    const w = ctx.measureText(text).width + 10, h = 18;
    let x0 = align === "axis" || align === "left" ? xx : align === "right" ? xx - w : xx - w / 2;
    x0 = Math.max(0, x0);
    ctx.fillStyle = ghost ? "#ffffff" : col; ctx.strokeStyle = col;
    roundRect(ctx, x0, yy - h / 2, w, h, 3); ctx.fill(); if (ghost) ctx.stroke();
    ctx.fillStyle = ghost ? col : "#fff"; ctx.textAlign = "left"; ctx.textBaseline = "middle";
    ctx.fillText(text, x0 + 5, yy + .5);
  }
  function roundRect(ctx, x0, y0, w, h, r) {
    ctx.beginPath(); ctx.moveTo(x0 + r, y0); ctx.arcTo(x0 + w, y0, x0 + w, y0 + h, r); ctx.arcTo(x0 + w, y0 + h, x0, y0 + h, r);
    ctx.arcTo(x0, y0 + h, x0, y0, r); ctx.arcTo(x0, y0, x0 + w, y0, r); ctx.closePath();
  }

  window.PositionChart = { open, close, openClosed: (id, closeTime) => open(id, { closed: true, closeTime }),
                           openBacktest: (key, request) => open(key, { backtest: request }),
                           get current() { return ticket; }, get mode() { return mode; } };
})();
