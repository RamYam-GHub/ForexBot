/* Floating AI assistant: ask about strategies, bots, performance, improvements, recommendations and failures.
 * Talks to POST /api/chat (server-sent events: tool steps, then the answer). Self-contained (works on every page);
 * the conversation is kept in this browser (localStorage) and can be cleared. */
(() => {
  const KEY = "chat.history", OPEN = "chat.open";
  const key = () => localStorage.getItem("apiKey") || "";
  let history = (() => { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; } })();
  let busy = false;

  const h = (tag, attrs = {}, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined) continue;
      k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
    }
    for (const k of kids) e.append(k instanceof Node ? k : String(k ?? ""));
    return e;
  };

  // ---------------------------------------------------------------- tiny, safe markdown renderer
  const esc = s => s.replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const inline = s => esc(s)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[^*])\*([^*\s][^*]*)\*/g, "$1<i>$2</i>");
  function md(text) {
    const lines = text.replace(/\r/g, "").split("\n"), out = [];
    let i = 0;
    while (i < lines.length) {
      const l = lines[i];
      if (/^\s*\|.*\|\s*$/.test(l) && /^\s*\|[\s:|-]+\|\s*$/.test(lines[i + 1] || "")) {      // table
        const row = r => r.trim().replace(/^\||\|$/g, "").split("|").map(c => c.trim());
        const head = row(l); i += 2;
        const body = [];
        while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) body.push(row(lines[i++]));
        out.push(`<table><tr>${head.map(c => `<th>${inline(c)}</th>`).join("")}</tr>${body.map(r =>
          `<tr>${r.map(c => `<td>${inline(c)}</td>`).join("")}</tr>`).join("")}</table>`);
        continue;
      }
      if (/^```/.test(l)) {                                                                    // code block
        const buf = []; i++;
        while (i < lines.length && !/^```/.test(lines[i])) buf.push(lines[i++]);
        i++; out.push(`<pre>${esc(buf.join("\n"))}</pre>`); continue;
      }
      const hm = l.match(/^(#{1,4})\s+(.*)$/);
      if (hm) { out.push(`<h5>${inline(hm[2])}</h5>`); i++; continue; }
      if (/^\s*([-*•]|\d+[.)])\s+/.test(l)) {                                                   // lists
        const ordered = /^\s*\d+[.)]\s+/.test(l), items = [];
        while (i < lines.length && /^\s*([-*•]|\d+[.)])\s+/.test(lines[i]))
          items.push(lines[i++].replace(/^\s*([-*•]|\d+[.)])\s+/, ""));
        out.push(`<${ordered ? "ol" : "ul"}>${items.map(x => `<li>${inline(x)}</li>`).join("")}</${ordered ? "ol" : "ul"}>`);
        continue;
      }
      if (!l.trim()) { i++; continue; }
      const para = [];
      while (i < lines.length && lines[i].trim() && !/^(#{1,4}\s|```|\s*([-*•]|\d+[.)])\s|\s*\|)/.test(lines[i])) para.push(lines[i++]);
      if (!para.length) para.push(lines[i++]);
      out.push(`<p>${para.map(inline).join("<br>")}</p>`);
    }
    return out.join("");
  }

  // ---------------------------------------------------------------- UI
  const TOOL_LABEL = {
    get_account: "Checking the account", list_bots: "Reading your bots", get_open_positions: "Reading open positions",
    get_trade_history: "Reading trade history", list_strategies: "Reading strategy rules & ratings",
    get_improvement_ideas: "Looking up improvement ideas", run_backtest: "Running a backtest", test_ideas: "Backtesting ideas (before vs after)",
    get_recommendations: "Reading the advisor's recommendations", get_skipped_signals: "Checking skipped signals",
    get_engine_log: "Reading the engine log", get_strategy_state: "Checking the strategy's live state",
  };
  const fab = h("button", { type: "button", class: "ai-fab", title: "Ask the AI assistant about your strategies", "aria-label": "Open AI assistant" },
    h("span", { class: "ai-fab-icon" }, "✦"), h("span", { class: "ai-fab-txt" }, "Ask AI"));
  const list = h("div", { class: "ai-list", "aria-live": "polite" });
  const input = h("textarea", { class: "ai-input", rows: "1", placeholder: "Ask about a strategy, a bot, a losing trade…", "aria-label": "Message" });
  const send = h("button", { type: "button", class: "primary sm ai-send", "aria-label": "Send" }, "Send");
  const sub = h("span", { class: "ai-sub" }, "Analyses your bots, trades, backtests and recommendations");
  const panel = h("section", { class: "ai-panel", role: "dialog", "aria-label": "AI assistant", hidden: "" },
    h("header", { class: "ai-head" },
      h("span", { class: "ai-logo" }, "✦"), h("div", { class: "ai-title" }, h("b", {}, "Strategy assistant"), sub),
      h("button", { type: "button", class: "sm ai-clear", title: "Start a new conversation", onclick: clearChat }, "New chat"),
      h("button", { type: "button", class: "sm ai-x", "aria-label": "Close", title: "Close (Esc)", onclick: () => toggle(false) }, "✕")),
    list,
    h("div", { class: "ai-compose" }, input, send),
    h("div", { class: "ai-foot" }, "Read-only: it analyses and recommends. Apply changes from the Strategies / Advisor pages. Not financial advice."));
  // Shown only while "AI assistant" is switched on in Settings (GET /api/chat/status -> enabled)
  let enabled = false;
  function setEnabled(on) {
    enabled = !!on;
    if (enabled) {
      if (!fab.isConnected) document.body.append(fab, panel);
      if (localStorage.getItem(OPEN) === "1") toggle(true);
    } else {
      panel.hidden = true; fab.remove(); panel.remove();
    }
  }

  function toggle(open = panel.hidden) {
    panel.hidden = !open;
    fab.classList.toggle("on", open);
    localStorage.setItem(OPEN, open ? "1" : "0");
    if (open) { render(); setTimeout(() => input.focus(), 50); status(); }
  }
  fab.onclick = () => toggle();
  document.addEventListener("keydown", e => { if (e.key === "Escape" && !panel.hidden && panel.contains(document.activeElement)) toggle(false); });
  input.addEventListener("keydown", e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); ask(); } });
  input.addEventListener("input", () => { input.style.height = "auto"; input.style.height = Math.min(input.scrollHeight, 140) + "px"; });
  send.onclick = () => ask();

  function context() {
    const p = location.pathname, q = new URLSearchParams(location.search), parts = [];
    parts.push(p === "/" ? "Dashboard" : p.replace("/", "") + " page");
    if (q.get("s")) parts.push(`selected strategy ${q.get("s")}`);
    const botName = document.querySelector('#botForm input[name="name"]')?.value;
    if (q.get("edit") && botName) parts.push(`editing bot "${botName}"`);
    if (window.PositionChart?.current) parts.push(`viewing the chart of position #${window.PositionChart.current}`);
    return parts.join(", ");
  }
  function suggestions() {
    const p = location.pathname, s = new URLSearchParams(location.search).get("s");
    if (p.startsWith("/strategies")) return [s ? `What should I improve in ${s}, and which timeframe suits it best?` : "Which strategy fits XAUUSD best?",
      "Compare all strategies on XAUUSD H1", "Explain how the trailing stop works with my settings"];
    if (p.startsWith("/advisor")) return ["Summarise the open recommendations, most important first", "Which recommendation should I apply first and why?", "What did the missed-opportunity study find?"];
    if (p.startsWith("/history")) return ["Why did my losing trades fail this week?", "Which bot has the best profit factor and why?", "Are my stop losses too tight?"];
    return ["How are my bots doing this week?", "Why is my worst bot losing?", "Explain my open positions and their risk"];
  }

  function bubble(m) {
    if (m.role === "user") return h("div", { class: "ai-msg user" }, m.text);
    const b = h("div", { class: "ai-msg bot" + (m.error ? " err" : "") });
    if (m.steps?.length) b.append(h("details", { class: "ai-steps" }, h("summary", {}, `Looked at ${m.steps.length} data source${m.steps.length > 1 ? "s" : ""}`),
      h("ul", {}, ...m.steps.map(s => h("li", {}, s)))));
    const body = h("div", { class: "ai-md" });
    body.innerHTML = md(m.text || "");
    b.append(body);
    return b;
  }
  function render() {
    list.replaceChildren(...(history.length ? history.map(bubble) : [
      h("div", { class: "ai-hello" }, h("b", {}, "Hi! Ask me anything about your trading bots."),
        h("p", {}, "I read your bots, open positions, trade history, backtests, improvement ideas, the advisor's log and the engine log, then explain what's happening and what to change."),
        h("div", { class: "ai-chips" }, ...suggestions().map(s => h("button", { type: "button", class: "ai-chip", onclick: () => ask(s) }, s))))]));
    list.scrollTop = list.scrollHeight;
  }
  function save() {
    history = history.slice(-40);
    localStorage.setItem(KEY, JSON.stringify(history));
  }
  function clearChat() {
    if (history.length && !confirm("Start a new conversation? The current one will be cleared.")) return;
    history = []; save(); render(); input.focus();
  }
  async function status() {
    try {
      const r = await fetch("/api/chat/status", { headers: { "X-API-Key": key() } });
      const s = await r.json();
      sub.textContent = s.configured ? `Claude · ${s.model}` : "Not set up: add ANTHROPIC_API_KEY to .env";
      sub.classList.toggle("warn", !s.configured);
    } catch {}
  }

  async function ask(text) {
    text = (text ?? input.value).trim();
    if (!text || busy) return;
    busy = true; send.disabled = true; input.value = ""; input.style.height = "auto";
    const prior = history.filter(m => !m.error).map(m => ({ role: m.role, text: m.text }));
    history.push({ role: "user", text }); save(); render();
    const live = { role: "assistant", text: "", steps: [] };
    const node = h("div", { class: "ai-msg bot working" }, h("span", { class: "ai-dots" }, h("i"), h("i"), h("i")), h("span", { class: "ai-now" }, "Thinking…"));
    list.append(node); list.scrollTop = list.scrollHeight;
    try {
      const r = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json", "X-API-Key": key() },
                                           body: JSON.stringify({ message: text, history: prior, context: context() }) });
      if (!r.ok) {
        const b = await r.json().catch(() => ({}));
        throw new Error(typeof b.detail === "string" ? b.detail : `Server error ${r.status}`);
      }
      const reader = r.body.getReader(), dec = new TextDecoder();
      let buf = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buf += dec.decode(value, { stream: true });
        let k;
        while ((k = buf.indexOf("\n\n")) >= 0) {
          const chunk = buf.slice(0, k); buf = buf.slice(k + 2);
          const line = chunk.split("\n").find(x => x.startsWith("data: "));
          if (!line) continue;
          const ev = JSON.parse(line.slice(6));
          if (ev.type === "tool") {
            const args = Object.entries(ev.input || {}).filter(([, v]) => v !== "" && v !== 0 && v !== null && !(Array.isArray(v) && !v.length))
              .map(([k2, v]) => `${k2}=${Array.isArray(v) ? v.join(",") : v}`).join(", ");
            const label = (TOOL_LABEL[ev.name] || ev.name) + (args ? ` (${args})` : "");
            live.steps.push(label);
            node.querySelector(".ai-now").textContent = label + "…";
          } else if (ev.type === "answer") {
            live.text = ev.text;
          } else if (ev.type === "error") {
            live.text = "⚠ " + ev.text; live.error = true;
          }
        }
      }
      if (!live.text) { live.text = "⚠ The answer was empty. Try again."; live.error = true; }
    } catch (e) {
      live.text = "⚠ " + e.message; live.error = true;
    } finally {
      node.remove();
      history.push(live); save(); render();
      busy = false; send.disabled = false; input.focus();
    }
  }

  fetch("/api/chat/status", { headers: { "X-API-Key": key() } })
    .then(r => r.ok ? r.json() : {}).then(s => setEnabled(s.enabled)).catch(() => {});
  window.Assistant = { setEnabled, open: () => enabled && toggle(true), ask: q => { if (enabled) { toggle(true); ask(q); } } };
})();
