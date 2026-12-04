/* Rendering of advisor recommendations (shared by the Advisor and Strategies pages). Uses el() and api(). */
const REC_SOURCE = {
  research: ["Research", "src-research"], backtest: ["Backtest", "src-backtest"], trade_review: ["Trade review", "src-review"],
  missed: ["Missed opportunity", "src-missed"], new_strategy: ["New strategy", "src-new"], manual: ["Applied by you", "src-manual"],
};
const REC_STATUS = { new: "Open", applied: "Applied", dismissed: "Dismissed", expired: "Expired", reverted: "Undone" };

function fmtWhen(iso) {
  return iso ? new Date(iso).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" }) : "";
}

function metricTable(m) {
  if (!m || !(m.before || m.after)) return "";
  const rows = [["Trades", "trades"], ["Profit factor", "profit_factor"], ["Net pips", "net_pips"], ["Win %", "win_rate_pct"],
                ["Max drawdown (pips)", "max_drawdown_pips"]];
  const better = (k, b, a) => k === "max_drawdown_pips" ? a < b : a > b;
  return el("table", { class: "rec-metrics" },
    el("tr", {}, el("th", {}, ""), el("th", {}, "Now"), ...(m.after ? [el("th", {}, "With change")] : [])),
    ...rows.map(([label, k]) => el("tr", {}, el("td", {}, label), el("td", {}, String(m.before?.[k] ?? "–")),
      ...(m.after ? [el("td", { class: m.before && m.after[k] != null && m.before[k] != null
        ? (better(k, m.before[k], m.after[k]) ? "pos" : m.after[k] === m.before[k] ? "" : "neg") : "" }, String(m.after[k] ?? "–"))] : []))),
    m.before?.period ? el("tr", {}, el("td", { colspan: 3, class: "muted" }, `Backtest period ${m.before.period[0]} → ${m.before.period[1]}`)) : "");
}

function changeList(changes) {
  const ent = Object.entries(changes || {});
  if (!ent.length) return "";
  const v = x => x === null || x === undefined ? "off" : typeof x === "object" ? JSON.stringify(x) : String(x);
  return el("ul", { class: "rec-changes" }, ...ent.map(([k, c]) => el("li", {}, el("code", {}, k), ": ", v(c.from), " → ", el("b", {}, v(c.to)))));
}

/** One recommendation card. onDone() is called after an action so the caller can refresh. */
function renderRec(it, onDone, { compact = false } = {}) {
  const [srcLabel, srcCls] = REC_SOURCE[it.source] || [it.source, ""];
  const act = it.action || {};
  const actionable = !!act.new_bot || (!!act.bot_id && !!(act.ideas?.length || Object.keys(act.changes || {}).length));
  const msg = el("span", { class: "rec-msg muted" });
  const run = async (path, confirmText) => {
    if (confirmText && !confirm(confirmText)) return;
    try { await api(path, { method: "POST" }); onDone?.(); }
    catch (e) { msg.textContent = e.message; msg.className = "rec-msg neg"; }
  };
  const buttons = [];
  if (it.status === "new" || it.status === "expired") {
    if (actionable) buttons.push(el("button", { type: "button", class: "sm primary",
      onclick: () => run(`/api/recommendations/${it.id}/apply`, act.new_bot
        ? `Create a new STOPPED bot "${act.new_bot.name}"?` : `Apply to "${it.bot_name}"? The bot's settings will change (you can undo).`) },
      act.new_bot ? "Create bot" : "Apply"));
    buttons.push(el("button", { type: "button", class: "sm", onclick: () => run(`/api/recommendations/${it.id}/dismiss`) }, "Dismiss"));
  }
  if (it.status === "applied" && it.applied) buttons.push(el("button", { type: "button", class: "sm",
    onclick: () => run(`/api/recommendations/${it.id}/revert`, "Undo this change and restore the previous settings?") }, "Undo"));

  const card = el("article", { class: `rec rec-${it.severity || "info"} rec-st-${it.status}` },
    el("div", { class: "rec-head" },
      el("span", { class: "rec-src " + srcCls }, srcLabel),
      el("b", { class: "rec-title" }, it.title),
      el("span", { class: "rec-status st-" + it.status }, REC_STATUS[it.status] || it.status),
      el("span", { class: "muted rec-when", title: `created ${it.created}` }, fmtWhen(it.updated || it.created))),
    it.detail ? el("p", { class: "rec-detail" }, it.detail) : "",
    ...(compact ? [] : (it.evidence || []).filter(Boolean).map(e => el("div", { class: "rec-ev" }, "▸ ", e))),
    compact ? "" : metricTable(it.metrics),
    changeList(it.applied?.changes || act.changes),
    it.refs?.length ? el("div", { class: "rec-refs" }, "Sources: ", ...it.refs.flatMap((r, i) =>
      [i ? " · " : "", el("a", { href: r.url, target: r.url.startsWith("/") ? "_self" : "_blank", rel: "noopener" }, r.title)])) : "",
    el("div", { class: "rec-actions" }, ...buttons, msg),
    compact ? "" : el("details", { class: "rec-hist" }, el("summary", {}, `History (${it.history?.length || 0})`),
      el("ul", {}, ...(it.history || []).slice().reverse().map(h => el("li", {}, el("span", { class: "muted" }, fmtWhen(h.time)), " ",
        el("b", {}, h.event), h.note ? " · " + h.note : "")))));
  return card;
}
