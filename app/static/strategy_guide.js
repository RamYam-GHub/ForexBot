/* Strategy details & trade plan panel + form tooltips.
   Uses globals from index.html: $, el, api, formData, strategies. */
(() => {
  // ------------------------------------------------------------------ tooltips
  const TIPS = {
    name: "Your label for this bot. It appears in Telegram alerts, /status and the trade history.",
    symbol: "MT5 symbol, e.g. EURUSD or XAUUSD. Upper/lower case doesn't matter, and broker suffixes (EURUSD+, EURUSD.r) are found automatically when unambiguous.",
    timeframe: "Candle size. The strategy is checked once each time a candle closes: M15 = every 15 minutes, H1 = every hour.",
    strategy: "The entry logic that decides BUY or SELL. Open 'Strategy details & trade plan' to see its exact rules and a live chart.",
    lots: "Fixed order size. 1.00 lot = 100,000 units; 0.01 = micro lot (about $0.10 per pip on EURUSD). Ignored when Risk % is filled in.",
    risk_percent: "Optional. Sizes every trade so that hitting the SL loses this % of your current equity. Example: 1% of $10,000 with a 20-pip SL = $100 risk = 0.50 lots. Leave empty to use fixed Lots.",
    sl_pips: "Stop loss distance from the entry price, in pips. It is sent with the order and held by the broker, so it triggers even if this app is offline.",
    tp_pips: "Take profit distance from the entry price, in pips. Leave empty for no TP: the trade then exits only by SL, trailing stop or an opposite signal.",
    trail_pips: "Trailing stop distance. Once active, the SL follows the price at this distance and only ever moves in your favour. Leave empty to turn trailing off.",
    trail_activation_pips: "Profit (in pips) the trade must reach before the trailing stop starts moving the SL. 0 = start trailing immediately.",
    trail_step_pips: "Minimum improvement (in pips) before the SL is modified again, so the broker isn't sent tiny changes every few seconds.",
    max_positions: "Maximum open positions this bot may hold at the same time, BUY and SELL counted together. Signals beyond this are skipped.",
    close_on_opposite: "Yes: an opposite signal closes this bot's open trade(s), then opens the new direction (stop and reverse). No: open trades are left to SL/TP/trailing, and the new signal only opens if Max positions allows.",
    trade_hours: "Optional. Only OPEN new trades inside this UTC window, e.g. 07:00-20:00 (London + New York) = 12:30-01:30 IST. Open trades are still managed outside it. Empty = any time.",
    max_hold_bars: "Optional time stop: close a trade after this many candles if neither SL nor TP was hit. Empty = off.",
    breakeven_r: "Optional: once the trade is in profit by this multiple of its initial risk (1 = as much as the SL distance), move the SL to the entry price. Empty = off.",
    params: "Strategy settings as JSON. The defaults are filled in when you pick a strategy. See 'Strategy details' for what each one means.",
  };
  const BT_TIPS = {
    source: "Broker history = candles downloaded from MT5 (or the paper simulator). CSV = a file you placed in the data/ folder.",
    bars: "How many candles of history to test on. 5,000 M15 candles ≈ 7 weeks.",
    csv_file: "File name inside the data/ folder, e.g. EURUSD_M15.csv (columns time,open,high,low,close).",
    spread_pips: "Spread charged on every trade, in pips. Leave empty to use the symbol's live spread (≈1 pip on EURUSD, ≈20–30 on XAUUSD). Too small a value makes results look far better than real trading.",
    commission_pips: "Round-turn commission expressed in pips (e.g. $7 per lot on EURUSD ≈ 0.7 pips). 0 for commission-free accounts.",
    lots: "Lot size used to convert pips into money in the backtest results.",
    trail_activation_pips: "Profit (in pips) required before the trailing stop starts moving.",
  };

  function applyTips() {
    document.querySelectorAll("form").forEach(f => {
      f.querySelectorAll("label").forEach(lbl => {
        const ctl = lbl.querySelector("input, select, textarea");
        if (!ctl) return;
        const tip = (f.id === "btForm" && BT_TIPS[ctl.name]) || TIPS[ctl.name];
        if (!tip) return;
        lbl.dataset.tip = tip;
        ctl.setAttribute("aria-description", tip);
        const txt = [...lbl.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
        if (txt && !lbl.querySelector(".ti")) {
          // labels are flex columns: keep caption + icon together on one line
          txt.replaceWith(el("span", {}, txt.textContent.trim(), el("span", { class: "ti", "aria-hidden": "true" }, "ⓘ")));
        }
      });
    });
  }
  applyTips();

  // ------------------------------------------------------------------ state
  const form = $("#botForm"), guide = $("#guide"), btn = $("#guideBtn");
  // Without a toggle button (Strategies page) the panel is always open.
  const G = { open: !btn, tab: localStorage.getItem("guideTab") || "strategy", quote: null, qErr: "", quoteKey: "", quoteAt: 0,
              preview: null, pErr: "", previewKey: "", previewAt: 0, seq: 0 };

  if (btn) btn.onclick = () => {
    G.open = !G.open;
    guide.hidden = !G.open;
    btn.setAttribute("aria-expanded", String(G.open));
    btn.textContent = G.open ? "📘 Hide strategy details" : "📘 Strategy details & trade plan";
    if (G.open) update(true);
  };
  let timer;
  const soon = () => { clearTimeout(timer); timer = setTimeout(() => G.open && update(false), 350); };
  form.addEventListener("input", soon);
  form.addEventListener("change", soon);
  setInterval(() => G.open && update(false), 10000);
  // the dashboard's Edit button fills the form programmatically (no input events), so hook it
  const origEdit = window.editBot;
  if (origEdit) window.editBot = bot => { origEdit(bot); soon(); };

  window.StrategyGuide = { refresh: () => G.open && update(true) };

  function readForm() {
    try { return formData(form); }
    catch (e) { return { _err: "Strategy params are not valid JSON: " + e.message }; }
  }

  async function update(force) {
    const d = readForm();
    if (d._err) { guide.replaceChildren(warn(d._err)); return; }
    const seq = ++G.seq;
    const pKey = JSON.stringify([d.strategy, d.params, d.symbol, d.timeframe]);
    const now = Date.now();
    const jobs = [];
    if (force || d.symbol !== G.quoteKey || now - G.quoteAt > 8000) {
      jobs.push(api("/api/quote/" + encodeURIComponent(d.symbol || ""))
        .then(q => { G.quote = q; G.qErr = ""; }, e => { G.quote = null; G.qErr = e.message; })
        .finally(() => { G.quoteKey = d.symbol; G.quoteAt = Date.now(); }));
    }
    if (force || pKey !== G.previewKey || now - G.previewAt > 60000) {
      jobs.push(api("/api/strategies/preview", { method: "POST", body: JSON.stringify(
        { strategy: d.strategy, params: d.params, symbol: d.symbol, timeframe: d.timeframe }) })
        .then(p => { G.preview = p; G.pErr = ""; }, e => { G.preview = null; G.pErr = e.message; })
        .finally(() => { G.previewKey = pKey; G.previewAt = Date.now(); }));
    }
    if (d.stop_mode === "atr") {               // ATR stops: their pip equivalents at the current ATR
      const k = [d.symbol, d.timeframe, d.atr_period || 14].join("|");
      if (force || k !== G.atrKey || now - G.atrAt > 60000)
        jobs.push(api(`/api/atr/${encodeURIComponent(d.symbol || "")}?timeframe=${d.timeframe}&period=${d.atr_period || 14}`)
          .then(r => { G.atrNow = r.atr_pips; }, () => { G.atrNow = null; })
          .finally(() => { G.atrKey = k; G.atrAt = Date.now(); }));
    }
    await Promise.all(jobs);
    if (seq === G.seq) render(pipStops(d.stop_mode === "atr" ? atrStops(d, G.atrNow) : d, G.quote));   // $ / ATR stops shown as pips
  }

  // ------------------------------------------------------------------ helpers
  const warn = t => el("div", { class: "g-warn" }, "⚠ ", t);
  const ok = t => el("div", { class: "g-ok" }, t);
  const card = (title, ...kids) => el("div", { class: "g-card" }, el("h3", {}, title), ...kids);
  const p = (...kids) => el("p", {}, ...kids);
  const b = t => el("b", {}, t);
  const ul = (items, tag = "ul") => el(tag, {}, ...items.map(i => el("li", {}, ...[].concat(i))));
  const formula = t => el("div", { class: "g-formula" }, t);
  const money = v => (v ?? 0).toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const fmtT = iso => new Date(iso).toLocaleString(undefined,
    { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
  // overlay colours: semantic for level lines (TP blue, SL red, entries orange), otherwise a cycle
  const PALETTE = ["#0969da", "#d97706", "#7c3aed", "#0891b2", "#db2777"];
  const colorFor = (name, k) => /^TP/.test(name) ? "#0969da" : /^SL/.test(name) ? "#cf222e"
    : /^(BUY|SELL)/.test(name) ? "#d97706" : PALETTE[k % PALETTE.length];
  // banner for strategies that set their own SL/TP levels
  const ownStops = d => strategies.find(x => x.name === d.strategy)?.sets_own_stops;
  const ownStopsNote = () => el("div", { class: "g-ok" }, "ℹ This strategy sets its own SL and TP prices for every trade " +
    "(see 1 · Strategy). The SL pips / TP pips fields are ignored. The examples below show how pip-based stops work for other strategies. " +
    "Lots, Risk %, Max positions and Close on opposite still apply, and Risk % uses each trade's real SL distance.");
  // `code` inside backticks -> <code>
  const rich = text => text.split(/(`[^`]+`|\*\*[^*]+\*\*)/).map(s =>
    s.startsWith("`") ? el("code", {}, s.slice(1, -1)) : s.startsWith("**") ? el("b", {}, s.slice(2, -2)) : s);
  function table(head, rows, opts = {}) {
    return el("table", { class: "g-table" },
      el("tr", {}, ...head.map((h, i) => el("th", { class: opts.num?.includes(i) ? "num" : "" }, h))),
      ...rows.map(r => el("tr", { class: r.hl ? "g-hl" : "" },
        ...r.cells.map((c, i) => el("td", { class: opts.num?.includes(i) ? "num" : "" }, ...[].concat(c))))));
  }

  /** All numbers the examples need, from live quote + form values. */
  function plan(d) {
    const Q = G.quote;
    if (!Q) return null;
    d = pipStops(d, Q);                      // stops in $: work with their pip equivalents at the bot's lots
    const pip = Q.pip, dg = Q.digits, pv = Q.pip_value_per_lot || 10, cur = Q.currency || "";
    const step = Q.volume_step || 0.01;
    const stepDec = Math.max(0, Math.round(-Math.log10(step)));
    const norm = v => Math.min(Q.volume_max, Math.max(Q.volume_min, Math.floor(v / step + 1e-9) * step));
    const slP = Math.max(d.sl_pips || 0, Q.stops_level_pips);
    const tpP = d.tp_pips ? Math.max(d.tp_pips, Q.stops_level_pips) : null;
    const rawLots = d.risk_percent ? Q.equity * d.risk_percent / 100 / (slP * pv) : null;
    const lots = +norm(d.risk_percent ? rawLots : (d.lots || 0)).toFixed(stepDec);
    const perPip = lots * pv;
    const px = v => v.toFixed(dg);
    return {
      Q, pip, dg, pv, cur, step, stepDec, slP, tpP, rawLots, lots, perPip, px,
      buy: { entry: Q.ask, sl: Q.ask - slP * pip, tp: tpP ? Q.ask + tpP * pip : null },
      sell: { entry: Q.bid, sl: Q.bid + slP * pip, tp: tpP ? Q.bid - tpP * pip : null },
      lossAtSL: slP * perPip, gainAtTP: tpP ? tpP * perPip : null, spreadCost: Q.spread_pips * perPip,
    };
  }
  const needQuote = () => card("Live price unavailable",
    warn(`Could not load a price for this symbol${G.qErr ? ": " + G.qErr : ""}. Check the Symbol field (it must match MT5 Market Watch exactly).`));

  // ------------------------------------------------------------------ render
  const TABS = [["strategy", "1 · Strategy"], ["orders", "2 · Order, SL & TP"], ["size", "3 · Lots & Risk %"],
                ["trail", "4 · Trailing stop"], ["positions", "5 · Max positions & Close on opposite"],
                ["tf", "6 · Timeframe tips"]];

  // sections a strategy hides from its details (Strategy.guide_hide): tab keys, or "sltp_calc" for the SL/TP card
  const hidden = d => strategies.find(x => x.name === d.strategy)?.guide_hide || [];

  function render(d) {
    const tabs = TABS.filter(([k]) => !hidden(d).includes(k)).map(([k, label], i) => [k, label.replace(/^\d+/, String(i + 1))]);
    if (!tabs.some(([k]) => k === G.tab)) G.tab = "strategy";
    guide.replaceChildren(
      el("div", { class: "g-tabs", role: "tablist" }, ...tabs.map(([k, label]) =>
        el("button", { type: "button", role: "tab", "aria-selected": String(G.tab === k),
                       class: G.tab === k ? "active" : "", onclick: () => { G.tab = k; localStorage.setItem("guideTab", k); render(d); } }, label))),
      ...[].concat((VIEWS[G.tab] || VIEWS[(G.tab = "strategy")])(d)));
  }

  const VIEWS = {
    // ---------------------------------------------------------------- 1. strategy
    strategy(d) {
      const s = strategies.find(x => x.name === d.strategy);
      if (!s) return [warn("Unknown strategy")];
      const P = G.preview;
      const tfWarn = s.timeframes && !s.timeframes.includes(d.timeframe)
        ? warn(`This strategy only works on ${s.timeframes.join("/")} candles. Set Timeframe to ${s.timeframes[0]}, or the bot can't be saved.`) : "";
      const out = [card(`${s.name} — ${s.description}`, tfWarn,
        el("p", { class: "g-note" }, "How the BUY / SELL signals are produced:"),
        ul(s.rules.map(rich), "ol"))];

      const keys = [...new Set([...Object.keys(s.default_params), ...Object.keys(d.params || {})])];
      out.push(card("Parameters",
        table(["Parameter", "Your value", "Default", "Meaning"], keys.map(k => ({
          hl: d.params?.[k] !== undefined && d.params[k] !== s.default_params[k],
          cells: [el("code", {}, k), String(d.params?.[k] ?? s.default_params[k]), String(s.default_params[k] ?? "–"),
                  s.param_info?.[k] || "Unknown parameter. It will be rejected when saving."]
        }))),
        el("p", { class: "g-note" }, "Edit the values in the Strategy params JSON box above. Highlighted rows differ from the defaults.")));

      if (G.pErr) out.push(card("Live view", warn(G.pErr)));
      else if (P) {
        const names = Object.keys(P.overlays);
        out.push(card(`Live view · ${d.symbol} ${d.timeframe} · last ${P.close.length} candles`,
          el("div", { class: "g-legend" },
            el("span", {}, el("i", { style: "background:#1f2328" }), "Close price"),
            ...names.map((n, k) => el("span", {}, el("i", { style: `background:${colorFor(n, k)}` }), n)),
            el("span", {}, el("b", { style: "color:#1a7f37" }, "▲"), " BUY signal"),
            el("span", {}, el("b", { style: "color:#d1242f" }, "▼"), " SELL signal")),
          drawChart(P),
          el("p", {}, b("Right now: ")), ul(P.state),
          p(b("Next check: "), `when the current candle closes at ${fmtT(P.next_evaluation)} (${P.time_note}). ` +
            `If that candle produces a signal, the order is sent within about ${G.quote?.poll_seconds ?? 5} seconds.`),
          p(b("Signal frequency: "), `${P.signals_per_day} signals/day on average over the last ${P.history_days} days of ${d.timeframe} data.`),
          P.recent.length ? el("div", {}, p(b("Most recent signals "), el("span", { class: "g-note" }, `(${P.time_note})`)),
            ul(P.recent.map(r => [el("b", { style: `color:${r.side === "buy" ? "#1a7f37" : "#d1242f"}` }, r.side.toUpperCase()),
                                  ` at the close of the ${fmtT(r.time)} candle`]))) : ""));
      } else out.push(card("Live view", el("p", { class: "g-note" }, "Loading…")));

      if (s.notes?.length) out.push(card("When it works / tuning tips", ul(s.notes.map(rich))));
      return out;
    },

    // ---------------------------------------------------------------- 2. orders
    orders(d) {
      const X = plan(d);
      if (!X) return [needQuote()];
      const { Q, px, cur } = X;
      const tfMin = G.preview?.timeframe_minutes;
      const out = [ownStops(d) ? ownStopsNote() : "", card("When is an order placed?", ul([
        ...(() => {
          const SEC = { M1: 60, M5: 300, M15: 900, M30: 1800, H1: 3600, H4: 14400, D1: 86400 };
          const WORD = { M1: "every minute", M5: "every 5 minutes", M15: "every 15 minutes", M30: "every 30 minutes", H1: "every hour", H4: "every 4 hours" };
          const at = tfMin === 15 ? " (at :00, :15, :30 and :45)" : "";
          if (d.run_every && SEC[d.run_every] < SEC[d.timeframe]) return [
            ["The strategy runs ", b(WORD[d.run_every]), " (Run every) on the ", b(d.timeframe), " candles, ",
             b("including the candle that is still forming"), ", and again when each ", b(d.timeframe), " candle closes", at, "."],
            ["If it gives ", b("BUY"), " or ", b("SELL"), ", a ", b("market order"), " is sent straight away, so a trade can open ",
             "before the candle closes. The same signal on the same candle is traded only once."],
            [b("Note:"), " a signal on a forming candle can disappear by the time the candle closes (e.g. the EMAs cross and uncross). ",
             "Backtests only see closed candles, so live entries can differ from the backtest. Choose ", b("Candle close only"), " to match the backtest exactly."]];
          return [
            [`Every ${Q.poll_seconds} s the engine checks this bot, but the strategy only runs when a new `, b(d.timeframe),
             " candle has closed", at, d.run_every ? ` (Run every ${WORD[d.run_every] || d.run_every} is not shorter than the candle, so it changes nothing)` : "", "."],
            ["If the strategy gives ", b("BUY"), " or ", b("SELL"), " on that closed candle, a ", b("market order"),
             " is sent straight away, usually within a few seconds of the candle close."]];
        })(),
        ["Before sending, these checks run in order: ", b("Close on opposite"), " → ", b("Max positions"),
         ` (this bot) → global limit of ${Q.max_open_positions} open positions → trading not halted by the daily loss limit (${Q.max_daily_loss_pct}%).`],
        ["The first candle that closes after you press ", b("Start"), " (or save an edit) is only observed, never traded, so the bot never acts on an old signal."],
        G.preview ? [d.run_every && d.run_every !== d.timeframe && ({ M1: 1, M5: 5, M15: 15, M30: 30, H1: 60, H4: 240 }[d.run_every] || 1e9) < tfMin
          ? "Next candle-close check: " : "Next check: ", b(fmtT(G.preview.next_evaluation)), ` (${G.preview.time_note}).`] : "",
      ].filter(Boolean), "ol"))];

      out.push(card("Entry price",
        p("A ", b("BUY"), " is filled at the ", b("ASK"), ` (now ${px(Q.ask)}). A `, b("SELL"), " is filled at the ", b("BID"),
          ` (now ${px(Q.bid)}).`),
        p(`The spread is ${Q.spread_pips} pips right now, which costs ${money(X.spreadCost)} ${cur} on ${X.lots} lots the moment the trade opens. ` +
          "A market order may fill slightly differently if the price moves while it's being sent (up to 2 pips of slippage is allowed).")));

      const rr = X.tpP ? (X.tpP / X.slP).toFixed(2) : null;
      if (!hidden(d).includes("sltp_calc")) out.push(card("How SL and TP are calculated",
        formula(`pip size for ${d.symbol} = ${X.pip}\n\n` +
          `BUY :  SL = entry − ${X.slP} pips × ${X.pip}     TP = entry + ${X.tpP ?? "–"} pips × ${X.pip}\n` +
          `SELL:  SL = entry + ${X.slP} pips × ${X.pip}     TP = entry − ${X.tpP ?? "–"} pips × ${X.pip}`),
        p(b("Example with the live price"), ` and your settings (${X.lots} lots, ${money(X.perPip)} ${cur} per pip):`),
        table(["", "Entry", "Stop loss", "Take profit", "Loss if SL hit", "Profit if TP hit"], [
          { cells: [b("BUY"), px(X.buy.entry), px(X.buy.sl), X.buy.tp ? px(X.buy.tp) : "none",
                    `−${money(X.lossAtSL)} ${cur}`, X.gainAtTP ? `+${money(X.gainAtTP)} ${cur}` : "–"] },
          { cells: [b("SELL"), px(X.sell.entry), px(X.sell.sl), X.sell.tp ? px(X.sell.tp) : "none",
                    `−${money(X.lossAtSL)} ${cur}`, X.gainAtTP ? `+${money(X.gainAtTP)} ${cur}` : "–"] },
        ], { num: [1, 2, 3, 4, 5] }),
        rr ? p(b("Reward : risk = "), `${X.tpP} : ${X.slP} = ${rr}. You need to win more than ${(100 / (1 + +rr)).toFixed(0)}% of trades to be profitable before costs.`) : "",
        ul([
          ["SL and TP are ", b("attached to the order"), " and stored on Vantage's server, so they trigger even if this app or your PC is off."],
          "A BUY closes when the BID reaches the SL or TP. A SELL closes when the ASK reaches them. That's why the distance is measured from the entry price on the same side.",
          X.Q.stops_level_pips ? `The broker's minimum distance for ${d.symbol} is ${X.Q.stops_level_pips} pips. Smaller values are widened to this automatically.`
                               : `${d.symbol} has no broker minimum SL/TP distance right now.`,
          "Leaving TP empty means no take profit: the trade then exits by SL, trailing stop, opposite signal or manually.",
        ]),
        d.sl_pips && d.sl_pips < Q.spread_pips * 3 ? warn(`An SL of ${d.sl_pips} pips is very tight compared with the ${Q.spread_pips}-pip spread, so normal noise will often stop you out.`) : ""));
      return out;
    },

    // ---------------------------------------------------------------- 3. lot size / risk
    size(d) {
      const X = plan(d);
      if (!X) return [needQuote()];
      const { Q, cur } = X;
      const pctOfEq = v => (100 * v / Q.equity).toFixed(2);
      const out = [ownStops(d) ? ownStopsNote() : "", card("Pip value",
        p(`For ${d.symbol}, 1.00 lot moves ${money(X.pv)} ${cur} per pip. Your order size of `,
          b(`${X.lots} lots`), " → ", b(`${money(X.perPip)} ${cur} per pip`), "."),
        el("p", { class: "g-note" }, `Lot limits: min ${Q.volume_min}, max ${Q.volume_max}, step ${Q.volume_step}. Equity now: ${money(Q.equity)} ${cur}.`))];

      if (!d.risk_percent) {
        out.push(card("Mode: fixed lots (Risk % is empty)",
          p("Every trade uses the same ", b(`${X.lots} lots`), ", no matter how big or small the account becomes."),
          formula(`Loss if SL hit = SL pips × pip value × lots\n               = ${X.slP} × ${money(X.pv)} × ${X.lots} = ${money(X.lossAtSL)} ${cur}  (${pctOfEq(X.lossAtSL)}% of equity)` +
            (X.gainAtTP ? `\nProfit if TP hit = ${X.tpP} × ${money(X.pv)} × ${X.lots} = ${money(X.gainAtTP)} ${cur}` : "")),
          p("To size trades by risk instead, fill in ", b("Risk %"), ". The Lots value is then ignored.")));
      } else {
        const actual = X.lossAtSL;
        out.push(card(`Mode: Risk % = ${d.risk_percent}% (the Lots field is ignored)`,
          p("At every new trade the lot size is recalculated from your ", b("current equity"),
            ", so the money at risk grows and shrinks with the account."),
          formula(`lots = equity × risk% ÷ (SL pips × pip value per lot)\n` +
            `     = ${money(Q.equity)} × ${d.risk_percent}% ÷ (${X.slP} × ${money(X.pv)})\n` +
            `     = ${(Math.floor(X.rawLots * 1e4) / 1e4).toFixed(4)}…  → rounded DOWN to the ${Q.volume_step} step → ${X.lots} lots\n\n` +
            `actual risk = ${X.lots} × ${X.slP} × ${money(X.pv)} = ${money(actual)} ${cur} (${pctOfEq(actual)}% of equity)`),
          X.rawLots < Q.volume_min ? warn(`The calculated size (${X.rawLots.toFixed(4)}) is below the broker minimum of ${Q.volume_min}, ` +
            `so ${Q.volume_min} lots is used and the real risk (${pctOfEq(actual)}%) is HIGHER than ${d.risk_percent}%. Use a smaller SL, a bigger account, or accept it.`) : "",
          p("Because the SL distance is part of the formula, a wider SL automatically gives a smaller position. The money lost at SL stays the same.")));
      }
      const rows = [0.5, 1, 2, 3].map(r => {
        const raw = Q.equity * r / 100 / (X.slP * X.pv);
        const l = +Math.min(Q.volume_max, Math.max(Q.volume_min, Math.floor(raw / X.step + 1e-9) * X.step)).toFixed(X.stepDec);
        return { hl: +d.risk_percent === r, cells: [`${r}%`, String(l), `${money(l * X.slP * X.pv)} ${cur}`,
          X.tpP ? `${money(l * X.tpP * X.pv)} ${cur}` : "–"] };
      });
      out.push(card(`Risk table for your ${X.slP}-pip SL`,
        table(["Risk %", "Lots", "Loss if SL hit", "Profit if TP hit"], rows, { num: [1, 2, 3] }),
        el("p", { class: "g-note" }, "Many traders risk 0.5–2% per trade. Also remember the daily loss limit (" +
          `${Q.max_daily_loss_pct}% of start-of-day equity), which stops all bots when it is reached.`)));
      return out;
    },

    // ---------------------------------------------------------------- 4. trailing
    trail(d) {
      const X = plan(d);
      if (!X) return [needQuote()];
      const { Q, px, pip } = X;
      if (!d.trail_pips) {
        return [card("Trailing stop is OFF",
          p("Trailing pips is empty, so the SL stays where it was placed when the order was opened, e.g. ",
            b(px(X.buy.sl)), " for a BUY at ", px(X.buy.entry), "."),
          p("Fill in ", b("Trailing pips"), " to let the SL follow the price and lock in profit."))];
      }
      const T = d.trail_pips, A = d.trail_activation_pips || 0, S = d.trail_step_pips || 0;
      const e = X.buy.entry, tp = X.tpP;
      const top = tp ?? Math.max(A + 40, T + 20);
      const levels = [...new Set([0, A, T, ...Array.from({ length: 30 }, (_, k) => A + 5 * (k + 1)), top]
        .filter(L => L >= 0 && L <= top).map(L => +L.toFixed(1)))].sort((a, c) => a - c).slice(0, 12);
      if (!levels.includes(top)) levels.push(top);
      let sl = X.buy.sl;
      const rows = levels.map(L => {
        const price = e + L * pip;
        let action;
        if (tp && L >= tp) action = b(`TP hit → trade closed at +${tp} pips`);
        else if (L < A) action = `not active yet (needs +${A} pips)`;
        else {
          const cand = price - T * pip;
          if (cand >= sl + S * pip - 1e-12) { sl = cand; action = "SL moved up"; } else action = "no change (would not improve the SL by " + S + " pips)";
        }
        const locked = (sl - e) / pip;
        return { hl: Math.abs(L - T) < 1e-9, cells: [`+${L}`, px(price), px(sl),
          locked >= 0 ? el("span", { style: "color:#1a7f37" }, `+${locked.toFixed(1)} locked`) : el("span", { style: "color:#d1242f" }, `${locked.toFixed(1)} at risk`), action] };
      });

      const out = [card("How the trailing stop works",
        ul([
          [`Every ${Q.poll_seconds} s the engine looks at each open position of this bot.`],
          ["Nothing happens until the trade is at least ", b(`${A} pips in profit`), " (Trail activation)."],
          ["After that, the new SL would be ", b(`price − ${T} pips`), " for a BUY (", b(`price + ${T} pips`), " for a SELL)."],
          ["The SL is only moved if that improves it by at least ", b(`${S} pips`), " (Trail step). It ", b("never moves backwards"), "."],
          ["The new SL is sent to the broker, so it stays in place even if the app goes offline. Trailing simply pauses until the app is back."],
          ["Stopping a bot (dashboard or Telegram /stop) keeps trailing its open positions. Only new entries stop."],
        ]),
        formula(`BUY : new SL = BID − ${T} × ${pip}   (only if it is ≥ current SL + ${S} pips)\n` +
                `SELL: new SL = ASK + ${T} × ${pip}   (only if it is ≤ current SL − ${S} pips)\n\n` +
                `Break-even: once the trade reaches +${T} pips, the SL sits at the entry price. Every pip beyond that is locked profit.`)),
        card(`Example: BUY at ${px(e)}, initial SL ${px(X.buy.sl)} (−${X.slP} pips)${tp ? `, TP ${px(X.buy.tp)}` : ""}`,
          el("p", { class: "g-note" }, "Assumes the price rises step by step. If it then falls back, the trade closes at the last SL shown."),
          table(["Profit (pips)", "Price (bid)", "Stop loss", "SL vs entry", "What happens"], rows, { num: [0, 1, 2] }),
          p("A SELL works the same way, mirrored: the SL moves ", b("down"), " behind the falling ASK."))];

      const warns = [];
      if (tp && A >= tp) warns.push(`Trail activation (${A}) is not below TP (${tp}), so the TP is reached before trailing ever starts. Trailing has no effect.`);
      if (T < Q.spread_pips * 3) warns.push(`A trailing distance of ${T} pips is very tight compared with the ${Q.spread_pips}-pip spread, so normal noise will stop the trade out early.`);
      if (A < T) warns.push(`Activation (${A}) is smaller than the trailing distance (${T}). The first moves only reduce the loss; profit is locked only after +${T} pips.`);
      if (T > X.slP) warns.push(`The trailing distance (${T}) is wider than the SL (${X.slP}), so the SL first moves only after +${(T - X.slP).toFixed(1)} pips beyond activation.`);
      warns.forEach(w => out[0].append(warn(w)));
      return out;
    },

    // ---------------------------------------------------------------- 5. positions / opposite
    positions(d) {
      const X = plan(d);
      if (!X) return [needQuote()];
      const { Q, cur, px } = X;
      const N = d.max_positions || 1;
      const yes = d.close_on_opposite !== false;
      const gain = 12, gainMoney = gain * X.perPip;

      const out = [card(`Max positions = ${N}`,
        p("This bot can hold at most ", b(`${N} open position${N > 1 ? "s" : ""}`), " at the same time, ",
          b("BUY and SELL counted together"), ". A signal that would go over this limit is ", b("skipped"),
          " and the engine log shows “Max positions … signal skipped”."),
        p(`There is also a global limit of ${Q.max_open_positions} open positions across all bots and manual trades (MAX_OPEN_POSITIONS in .env).`),
        b("Example timeline"),
        N === 1
          ? ul([["10:00  BUY signal → ", b("BUY opened"), " (1/1)."],
                ["10:15  BUY signal again → ", b("skipped"), " (already 1/1)."],
                ["11:30  the BUY hits its TP → 0/1 open."],
                ["12:00  BUY signal → ", b("new BUY opened"), " (1/1)."]])
          : ul([["10:00  BUY signal → BUY #1 opened (1/" + N + ")."],
                ["10:15  BUY signal → ", b("BUY #2 added"), ` (2/${N}). Each position has its own SL, TP and trailing stop.`],
                [`… up to ${N} positions; after that, further signals are skipped until one closes.`]]),
        N > 1 ? warn(`With ${N} positions open, the worst case if all SLs are hit is ${N} × ${money(X.lossAtSL)} = ${money(N * X.lossAtSL)} ${cur}.`) : "")];

      out.push(card("Close on opposite: what happens when the signal flips",
        p(b("Situation: "), `the bot holds a BUY of ${X.lots} lots opened at ${px(X.buy.entry)}, now +${gain} pips ` +
          `(≈ +${money(gainMoney)} ${cur}), and the strategy gives a SELL signal.`),
        el("div", { class: "g-two" },
          el("div", { class: "g-opt" + (yes ? " selected" : "") },
            el("h4", {}, "Yes", yes ? el("span", { class: "g-tag" }, "your setting") : ""),
            ul([["The BUY is ", b("closed at market"), ` (BID) → profit ≈ +${gain} pips / +${money(gainMoney)} ${cur} is realised.`],
                ["The bot now has 0 positions, so the ", b("SELL is opened"), " with its own SL, TP and trailing stop."],
                ["Result: ", b("stop and reverse"), ". The bot always follows the latest signal and never holds both directions at once."]], "ol"),
            el("p", { class: "g-note" }, "Good for trend-following strategies such as sma_cross, where an opposite cross means the trend has turned.")),
          el("div", { class: "g-opt" + (!yes ? " selected" : "") },
            el("h4", {}, "No", !yes ? el("span", { class: "g-tag" }, "your setting") : ""),
            ul([["The BUY ", b("stays open"), ". Only its SL, TP, the trailing stop or you can close it."],
                N > 1
                  ? ["The bot has 1 of ", b(String(N)), " positions, so the ", b("SELL is also opened"),
                     ". BUY and SELL are both open (a hedge): the net exposure is about zero, you pay two spreads, and each leg exits on its own SL/TP. This needs a hedging account, which Vantage MT5 accounts normally are."]
                  : ["Max positions is 1 and the bot already holds the BUY, so the ", b("SELL signal is skipped"), "."],
                ["Result: each trade is managed only by its exits, and an opposite signal never cuts a winner short."]], "ol"),
            el("p", { class: "g-note" }, "Good when your SL/TP/trailing is the exit plan, e.g. a mean-reversion strategy with a fixed TP."))),
        p(b("Same-direction signals"), " (BUY while already in a BUY) are not affected by this setting. Max positions alone decides whether another BUY is added.")));
      return out;
    },

    // ---------------------------------------------------------------- 6. recommendations per timeframe
    tf(d) {
      const s = strategies.find(x => x.name === d.strategy);
      if (!s) return [warn("Unknown strategy")];
      const TA = tfAdvice(s, d.symbol), A = TA.tf;
      const TFS = ["M1", "M5", "M15", "M30", "H1", "H4", "D1"].filter(t => !s.timeframes || s.timeframes.includes(t));
      const atr = atrPips();
      const RATING = { good: ["Good", "g-r-good"], ok: ["OK", "g-r-ok"], weak: ["Weak", "g-r-weak"], avoid: ["Avoid", "g-r-avoid"] };
      const badge = r => { const [t, c] = RATING[r] || ["–", ""]; return el("span", { class: "g-rate " + c }, t); };
      const params = o => o ? Object.entries(o).map(([k, v]) => `${k}=${v}`).join(", ") : "defaults";
      const stops = a => a.own_stops ? "strategy levels" : a.atr_stops ? `SL ${a.atr_stops.sl_atr}× ATR · TP 1:${a.atr_stops.rr ?? "–"} · ` +
        `BE +${a.atr_stops.breakeven_r ?? "–"}R · trail ${a.atr_stops.trail_atr ? a.atr_stops.trail_atr + "× ATR" : "off"}` :
        `SL ${a.sl_atr}× · TP ${a.tp_atr ?? "–"}× · trail ${a.trail_atr ? a.trail_atr + "×" : "off"}`;
      const out = [card(`${s.name}: what to change on each timeframe`,
        el("p", { class: "g-note" }, TA.symbol ? `Tips for ${TA.symbol}. ` : "", TA.source || "Based on backtests."),
        table(["TF", "Rating", "Suggested params", "Stops (× ATR)", "In short"], TFS.map(t => {
          const a = A[t] || {};
          return { hl: t === d.timeframe, cells: [b(t), badge(a.rating), params(a.params), a.rating ? stops(a) : "–", a.summary || "Not analysed"] };
        })),
        el("p", { class: "g-note" }, "ATR = the median candle range (high–low, including gaps) of the last 150 candles of the chosen timeframe. " +
          "Stops in ATR multiples scale automatically with the market's volatility; the selected timeframe is highlighted."))];

      const a = A[d.timeframe];
      if (!a) out.push(card(`${d.timeframe}`, warn(s.timeframes && !s.timeframes.includes(d.timeframe)
        ? `This strategy only runs on ${s.timeframes.join("/")}.` : "No recommendation for this timeframe yet.")));
      else {
        const pipsOf = m => m && atr ? Math.round(m * atr * 10) / 10 : null;
        const as = a.atr_stops;                // tips given as ATR stops: fill the ATR fields as they are
        const sug = a.own_stops || as ? null : { sl: pipsOf(a.sl_atr), tp: pipsOf(a.tp_atr), trail: pipsOf(a.trail_atr), act: pipsOf(a.act_atr ?? a.trail_atr) };
        const apply = () => {
          const f = form.elements;
          f.params.value = JSON.stringify({ ...s.default_params, ...(a.params || {}) });
          if (sug) {
            if (sug.sl) f.sl_pips.value = sug.sl;
            f.tp_pips.value = sug.tp ?? "";
            f.trail_pips.value = sug.trail ?? "";
            if (sug.act) f.trail_activation_pips.value = sug.act;
            if (sug.trail) f.trail_step_pips.value = Math.max(0.1, Math.round(sug.trail / 10 * 10) / 10);
          }
          if (as) {
            f.stop_mode.value = "atr";
            for (const k of ["atr_period", "sl_atr", "rr", "trail_atr", "trail_start_r", "breakeven_r"])
              if (f[k]) f[k].value = as[k] ?? (k === "atr_period" ? 14 : "");
            if ("max_hold_bars" in as) f.max_hold_bars.value = as.max_hold_bars ?? "";
          }
          if (a.close_on_opposite !== undefined) f.close_on_opposite.value = String(a.close_on_opposite);
          form.dispatchEvent(new Event("change"));
          $("#formMsg").textContent = `Applied the ${d.timeframe} recommendation. Review it, then press Save bot.`;
        };
        out.push(card(el("span", {}, `${d.timeframe} on ${d.symbol}: `, badge(a.rating)),
          a.rating === "avoid" ? warn(a.summary) : p(a.summary),
          a.details?.length ? ul(a.details.map(rich)) : "",
          a.evidence ? el("p", { class: "g-note" }, "Backtest evidence: ", a.evidence) : "",
          sug ? table(["Setting", "Suggested", "Your value"], [
            { cells: ["Strategy params", params(a.params), JSON.stringify(d.params)] },
            { cells: ["SL pips", sug.sl ? `${sug.sl} (${a.sl_atr} × ATR ${atr?.toFixed(1)})` : "–", String(d.sl_pips ?? "–")] },
            { cells: ["TP pips", sug.tp ? `${sug.tp} (${a.tp_atr} × ATR)` : "none", String(d.tp_pips ?? "–")] },
            { cells: ["Trailing pips", sug.trail ? `${sug.trail} (${a.trail_atr} × ATR)` : "off", String(d.trail_pips ?? "off")] },
            { cells: ["Close on opposite", a.close_on_opposite === undefined ? "either" : a.close_on_opposite ? "Yes" : "No",
                      d.close_on_opposite ? "Yes" : "No"] }]) : "",
          as ? table(["Setting", "Suggested", "Your value"], [
            { cells: ["Strategy params", params(a.params), JSON.stringify(d.params)] },
            { cells: ["Stops in", "ATR", d.stop_mode === "atr" ? "ATR" : d.stop_mode === "money" ? "Dollars" : "Pips"] },
            { cells: ["SL", `${as.sl_atr} × ATR(${as.atr_period || 14})`, d.stop_mode === "atr" ? `${d.sl_atr} × ATR` : "–"] },
            { cells: ["TP", as.rr ? `1 : ${as.rr}` : "none", d.stop_mode === "atr" ? (d.rr ? `1 : ${d.rr}` : "none") : "–"] },
            { cells: ["Break-even", as.breakeven_r ? `+${as.breakeven_r}R` : "off", d.breakeven_r ? `+${d.breakeven_r}R` : "off"] },
            { cells: ["Trailing", as.trail_atr ? `${as.trail_atr} × ATR from +${as.trail_start_r}R` : "off",
                      d.stop_mode === "atr" && d.trail_atr ? `${d.trail_atr} × ATR from +${d.trail_start_r}R` : "off"] },
            ...("max_hold_bars" in as ? [{ cells: ["Time stop", as.max_hold_bars ? `${as.max_hold_bars} candles` : "off",
                                                    d.max_hold_bars ? `${d.max_hold_bars} candles` : "off"] }] : []),
            { cells: ["Close on opposite", a.close_on_opposite ? "Yes" : "No", d.close_on_opposite ? "Yes" : "No"] }]) : "",
          !atr && !a.own_stops && !as ? warn("Live candles unavailable, so pips can't be calculated from ATR right now.") : "",
          el("div", { class: "row" }, el("button", { type: "button", class: "primary", onclick: apply },
            "Apply to the form"), el("span", { class: "g-note" }, "Fills params, SL/TP/trailing and Close on opposite. Nothing is saved until you press Save bot."))));
      }
      if (s.improvements?.length) out.push(card("Ideas to improve this strategy further",
        $("#sec-ideas") ? el("p", {}, "See the ", el("a", { href: "#sec-ideas" }, "💡 Improvement ideas"),
          " section: tick ideas, backtest them on your bot, and apply them with one click.") : ul(s.improvements.map(rich))));
      return out;
    },
  };

  /** Median true range (pips) of the preview candles = a robust ATR for sizing stops. */
  function atrPips() {
    const P = G.preview, Q = G.quote;
    if (!P || !Q || P.close.length < 20) return null;
    const tr = [];
    for (let i = 1; i < P.close.length; i++) {
      const h = P.high[i], l = P.low[i], pc = P.close[i - 1];
      if (h == null || l == null || pc == null) continue;
      tr.push(Math.max(h - l, Math.abs(h - pc), Math.abs(l - pc)));
    }
    tr.sort((x, y) => x - y);
    return tr.length ? tr[Math.floor(tr.length / 2)] / Q.pip : null;
  }

  // ------------------------------------------------------------------ chart (inline SVG)
  function drawChart(P) {
    const ns = "http://www.w3.org/2000/svg";
    const mk = (t, a = {}, text) => { const e = document.createElementNS(ns, t); for (const [k, v] of Object.entries(a)) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
    const n = P.close.length, panels = Object.entries(P.panels);
    const W = 860, L = 8, R = 70, PH = 240, RH = 100, GAP = 22, H = PH + panels.length * (RH + GAP) + 22;
    const dg = G.quote?.digits ?? 5;
    const x = i => L + i * (W - L - R) / Math.max(n - 1, 1);
    const vals = [...P.high, ...P.low, ...Object.values(P.overlays).flat()].filter(v => v != null);
    const lo = Math.min(...vals), hi = Math.max(...vals), pad = (hi - lo) * 0.06 || 0.0001;
    const y = v => 10 + (hi + pad - v) * (PH - 20) / (hi - lo + 2 * pad);
    const poly = (arr, yf, color, w) => {   // one path, broken where values are missing
      let d = "", pen = false;
      arr.forEach((v, i) => {
        if (v == null) { pen = false; return; }
        d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${yf(v).toFixed(1)} `; pen = true;
      });
      return mk("path", { d: d || "M0,0", fill: "none", stroke: color, "stroke-width": w, "stroke-linejoin": "round" });
    };
    const svg = mk("svg", { viewBox: `0 0 ${W} ${H}`, class: "g-chart", role: "img",
                            "aria-label": "Recent candles with strategy indicators and signals" });
    for (let k = 0; k <= 4; k++) {
      const v = lo + (hi - lo) * k / 4;
      svg.append(mk("line", { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: "#eef0f3" }),
                 mk("text", { x: W - R + 6, y: y(v) + 4, "font-size": 11, fill: "#656d76" }, v.toFixed(dg)));
    }
    P.high.forEach((h, i) => svg.append(mk("line", { x1: x(i), x2: x(i), y1: y(h), y2: y(P.low[i]), stroke: "#d1d5db" })));
    svg.append(poly(P.close, y, "#1f2328", 1.4));
    Object.entries(P.overlays).forEach(([name, s], k) => svg.append(poly(s, y, colorFor(name, k), 1.8)));
    P.signals.forEach(s => {
      const cx = x(s.i), buy = s.side === "buy";
      const cy = buy ? y(P.low[s.i]) + 11 : y(P.high[s.i]) - 11;
      const pts = buy ? `${cx},${cy - 6} ${cx - 6},${cy + 5} ${cx + 6},${cy + 5}` : `${cx},${cy + 6} ${cx - 6},${cy - 5} ${cx + 6},${cy - 5}`;
      const tri = mk("polygon", { points: pts, fill: buy ? "#1a7f37" : "#d1242f" });
      tri.append(mk("title", {}, `${s.side.toUpperCase()} signal at the close of the ${fmtT(s.time)} candle (close ${s.price})`));
      svg.append(tri);
    });
    panels.forEach(([name, pnl], k) => {
      const top = PH + GAP + k * (RH + GAP);
      const pv = pnl.values.filter(v => v != null);
      const [a, c] = pnl.range || [Math.min(...pv), Math.max(...pv)];
      const yy = v => top + (c - v) * RH / ((c - a) || 1);
      svg.append(mk("rect", { x: L, y: top, width: W - L - R, height: RH, fill: "#fafafa", stroke: "#eef0f3" }),
                 mk("text", { x: L + 6, y: top - 6, "font-size": 11, fill: "#656d76" }, name));
      (pnl.levels || []).forEach(l => svg.append(
        mk("line", { x1: L, x2: W - R, y1: yy(l), y2: yy(l), stroke: "#8c959f", "stroke-dasharray": "4 3" }),
        mk("text", { x: W - R + 6, y: yy(l) + 4, "font-size": 11, fill: "#656d76" }, String(l))));
      svg.append(poly(pnl.values, yy, "#7c3aed", 1.5));
      P.signals.forEach(s => svg.append(mk("line", { x1: x(s.i), x2: x(s.i), y1: top, y2: top + RH,
        stroke: s.side === "buy" ? "#1a7f37" : "#d1242f", "stroke-opacity": .35 })));
    });
    svg.append(mk("text", { x: L, y: H - 6, "font-size": 11, fill: "#656d76" }, fmtT(P.times[0])),
               mk("text", { x: W - R, y: H - 6, "font-size": 11, fill: "#656d76", "text-anchor": "end" }, fmtT(P.times[n - 1])));
    return svg;
  }
})();
