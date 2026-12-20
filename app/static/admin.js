/* Admin dashboard. Everything members typed (names, bot names, ...) is rendered as text, never as HTML. */
(() => {
  const fmt = v => v == null ? "–" : money(v);
  const plCell = v => el("td", { class: "num " + (v > 0 ? "pos" : v < 0 ? "neg" : "") }, v == null ? "–" : (v > 0 ? "+" : "") + money(v));
  const dt = s => s ? fmtDateTime(s) : "–";
  const pill = (c, t) => el("span", { class: "pill " + c }, t);
  const STATUS = { active: ["green", "Active"], pending: ["amber", "Pending"], inactive: ["red", "Inactive"] };
  const SVC = { running: "green", starting: "blue", error: "red", crashed: "red", failed: "red", stopped: "grey" };
  const svcPill = s => s ? pill(SVC[s.status] || "grey", s.status) : pill("grey", "not running");
  const who = u => el("div", { class: "who" }, window.fbAvatar(u, 30), el("div", {}, el("b", {}, u.name), el("small", {}, u.email)));
  const notify = (o) => window.notify?.(o);
  const fail = (title, e) => notify({ type: "error", title, message: e.message || String(e) });
  let users = [], lastReport = null;

  // ---------------------------------------------------------------- confirm dialog
  function confirmBox({ title, text, ok = "Confirm", danger = true, input = null }) {
    return new Promise(resolve => {
      const d = $("#confirmDlg");
      $("#cfTitle").textContent = title;
      $("#cfText").replaceChildren(...(Array.isArray(text) ? text : [text]).map(t => typeof t === "string" ? el("p", {}, t) : t));
      $("#cfOk").textContent = ok; $("#cfOk").className = danger ? "danger" : "primary";
      $("#cfInputWrap").hidden = !input;
      $("#cfInput").value = ""; $("#cfInput").type = input?.type || "text";
      if (input) $("#cfInputLabel").textContent = input.label;
      d.returnValue = "";
      d.onclose = () => resolve(d.returnValue === "ok" ? (input ? $("#cfInput").value : true) : null);
      d.showModal();
      (input ? $("#cfInput") : d.querySelector("button[value=cancel]")).focus();
    });
  }

  // ---------------------------------------------------------------- overview (live)
  async function overview() {
    let o;
    try { o = await api("/admin/overview"); } catch (e) { $("#warnings").replaceChildren(el("li", { class: "critical" }, e.message)); return; }
    const s = o.resources.system, c = o.counts;
    const ramCls = s.percent >= 90 ? "crit" : s.percent >= 80 ? "warn" : "";
    const kpi = (label, value, extra) => el("div", { class: "kpi" }, el("small", {}, label), el("b", {}, value), extra || "");
    $("#kpis").replaceChildren(
      kpi("Members", String(c.total), el("div", { class: "hint" }, `${c.active} active · ${c.pending} pending · ${c.inactive} inactive`)),
      kpi("Trading services running", `${c.running_services} / ${o.resources.workers.length}`,
          el("div", { class: "hint" }, `${c.live_accounts} on live MT5 accounts`)),
      kpi("Server RAM used", `${s.percent}%`, el("div", {},
          el("div", { class: "meter " + ramCls }, el("i", { style: `width:${Math.min(100, s.percent)}%` })),
          el("div", { class: "hint" }, `${(s.used_mb / 1024).toFixed(1)} of ${(s.total_mb / 1024).toFixed(1)} GB · ${s.available_mb} MB free`))),
      kpi("RAM used by trading", `${o.resources.workers_mb} MB`, el("div", { class: "hint" }, `gateway ${o.resources.gateway_mb} MB · CPU ${s.cpu_pct}%`)),
      kpi("Price feed for paper accounts", o.feed.ok ? "Live" : "Down",
          el("div", { class: "hint" }, o.feed.ok ? `${o.feed.user} · ${o.feed.account}` : "Needs an admin's running MT5 account")));
    $("#warnings").replaceChildren(...(o.warnings.length ? o.warnings : [{ level: "info", text: "✓ No warnings. Everything is running normally." }])
      .map(w => el("li", { class: w.level }, (w.level === "critical" ? "⛔ " : w.level === "warning" ? "⚠ " : "ℹ ") + w.text)));
    const rows = o.resources.workers.sort((a, b) => b.total_mb - a.total_mb);
    table($("#svcTable"), ["Member", "Account", "Type", "Service", "Python MB", "MT5 MB", "Total MB", "CPU %", "Uptime", "Restarts", ""],
      rows.map(w => el("tr", {},
        el("td", {}, w.name), el("td", {}, w.label), el("td", {}, w.kind === "mt5" ? "MT5" : "Paper"),
        el("td", { title: w.error || "" }, svcPill(w), w.error ? el("div", { class: "hint", style: "max-width:320px" }, w.error.slice(0, 160)) : ""),
        el("td", { class: "num" }, w.python_mb), el("td", { class: "num" }, w.kind === "mt5" ? w.terminal_mb : "–"),
        el("td", { class: "num" }, el("b", {}, w.total_mb)), el("td", { class: "num" }, w.cpu_pct),
        el("td", {}, w.uptime_s ? `${Math.floor(w.uptime_s / 3600)}h ${Math.floor(w.uptime_s / 60) % 60}m` : "–"),
        el("td", { class: "num" }, w.restarts),
        el("td", {}, el("button", { class: "sm", onclick: () => restartSvc(w.user_id, w.name) }, "Restart")))));
    if (!rows.length) $("#svcTable").append(el("tr", {}, el("td", { colspan: 11, class: "muted empty" }, "No trading services running")));
  }

  async function restartSvc(uid, name) {
    if (!await confirmBox({ title: "Restart trading service?", ok: "Restart", danger: false,
      text: `Restart ${name}'s trading service? Their bots pause for a few seconds and continue after the restart.` })) return;
    try { await api(`/admin/users/${uid}/service/restart`, { method: "POST" }); notify({ type: "info", title: "Restarting", message: name }); }
    catch (e) { fail("Restart failed", e); }
  }

  // ---------------------------------------------------------------- members
  async function loadUsers() {
    try { users = await api("/admin/users"); } catch (e) { return fail("Could not load members", e); }
    renderPending(); renderMembers();
  }

  function renderPending() {
    const p = users.filter(u => u.status === "pending");
    $("#pendingCount").textContent = p.length ? `· ${p.length}` : "";
    table($("#pendingTable"), ["Member", "Contact number", "Registered", ""], p.map(u => el("tr", {},
      el("td", {}, who(u)), el("td", {}, u.phone), el("td", {}, dt(u.created_at)),
      el("td", {}, el("div", { class: "actions-row" },
        el("button", { class: "sm primary", onclick: () => approve(u) }, "✓ Approve"),
        el("button", { class: "sm danger", onclick: () => removeUser(u, true) }, "Reject"))))));
    if (!p.length) $("#pendingTable").append(el("tr", {}, el("td", { colspan: 4, class: "muted empty" }, "No one is waiting for approval")));
  }

  function renderMembers() {
    const f = $("#memberFilter").value, q = $("#memberSearch").value.trim().toLowerCase();
    const list = users.filter(u => (!f || u.status === f) && (!q || `${u.name} ${u.email} ${u.phone}`.toLowerCase().includes(q)));
    table($("#memberTable"), ["Member", "Contact", "Role", "Status", "Active account", "Service", "Registered", "Last login", ""],
      list.map(u => el("tr", { class: u.status === "inactive" ? "muted-row" : "" },
        el("td", {}, who(u)), el("td", {}, u.phone), el("td", {}, u.role === "admin" ? pill("blue", "Admin") : "Member"),
        el("td", {}, pill(...STATUS[u.status])),
        el("td", {}, u.active_account ? `${u.active_account.label} (${u.active_account.kind === "mt5" ? "MT5" : "paper"})` : "–"),
        el("td", {}, u.status === "active" ? svcPill(u.service) : "–"),
        el("td", {}, dt(u.created_at)), el("td", {}, dt(u.last_login)),
        el("td", {}, el("div", { class: "actions-row" },
          el("button", { class: "sm primary", onclick: () => openMember(u.id) }, "View / manage"),
          u.status === "pending" ? el("button", { class: "sm", onclick: () => approve(u) }, "Approve")
            : u.status === "active" ? (u.id === FB_ME.id ? "" : el("button", { class: "sm", onclick: () => setActive(u, false) }, "Deactivate"))
            : el("button", { class: "sm", onclick: () => setActive(u, true) }, "Activate"),
          u.id === FB_ME.id ? "" : el("button", { class: "sm danger", onclick: () => removeUser(u) }, "Delete"))))));
    if (!list.length) $("#memberTable").append(el("tr", {}, el("td", { colspan: 9, class: "muted empty" }, "No members match")));
  }
  $("#memberFilter").onchange = renderMembers;
  $("#memberSearch").oninput = renderMembers;

  async function approve(u) {
    try { await api(`/admin/users/${u.id}/approve`, { method: "POST" });
          notify({ title: "Member approved", message: `${u.name} can now trade. A paper account was created and started for them.` }); }
    catch (e) { fail("Approval failed", e); }
    loadUsers();
  }

  async function setActive(u, on) {
    if (!on && !await confirmBox({ title: `Deactivate ${u.name}?`, ok: "Deactivate", text: [
        "They are signed out everywhere and can't log in until you activate them again.",
        "Their trading service stops: bots stop trading. Open positions stay at the broker with their stop loss and take profit, but nothing trails or manages them."] })) return;
    try { await api(`/admin/users/${u.id}/${on ? "activate" : "deactivate"}`, { method: "POST" });
          notify({ title: on ? "Member activated" : "Member deactivated", message: u.name }); }
    catch (e) { fail("Not changed", e); }
    loadUsers();
  }

  async function removeUser(u, rejecting = false) {
    const typed = await confirmBox({ title: rejecting ? `Reject ${u.name}?` : `Delete ${u.name} permanently?`, ok: "Delete permanently",
      text: [rejecting ? "The registration is removed. They can register again later."
                       : "This removes the member, their bots, settings, saved MT5 logins, terminal copies and photo. It cannot be undone.",
             "Open positions on their MT5 accounts are NOT closed: they stay at the broker."],
      input: { label: `Type ${u.email} to confirm` } });
    if (typed == null) return;
    try { await api(`/admin/users/${u.id}`, { method: "DELETE", body: JSON.stringify({ confirm_email: typed }) });
          notify({ title: rejecting ? "Registration rejected" : "Member deleted", message: `${u.name} <${u.email}>` });
          $("#memberDlg").open && $("#memberDlg").close(); }
    catch (e) { fail("Not deleted", e); }
    loadUsers();
  }

  // ---------------------------------------------------------------- member dialog
  let md = null, mdTab = "profile";
  async function openMember(uid, tab = "profile") {
    mdTab = tab;
    try { md = await api(`/admin/users/${uid}?days=${$("#period").value}`); } catch (e) { return fail("Could not load member", e); }
    $("#mdAvatar").replaceChildren(window.fbAvatar(md.user, 36));
    $("#mdTitle").textContent = md.user.name;
    $("#mdStatus").replaceChildren(pill(...STATUS[md.user.status]), " ", md.user.role === "admin" ? pill("blue", "Admin") : "");
    if (!$("#memberDlg").open) $("#memberDlg").showModal();
    renderTab();
  }
  $("#mdClose").onclick = () => $("#memberDlg").close();
  $("#mdTabs").onclick = e => { const b = e.target.closest("button[data-tab]"); if (b) { mdTab = b.dataset.tab; renderTab(); } };

  function renderTab() {
    document.querySelectorAll("#mdTabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === mdTab));
    const body = $("#mdBody");
    body.replaceChildren(el("p", { class: "muted" }, "Loading…"));
    ({ profile: tabProfile, accounts: tabAccounts, bots: tabBots, orders: tabOrders, pl: tabPL, activity: tabActivity })[mdTab](body);
  }

  function limitBox(u) {
    const L = md.limits || {};
    const inp = el("input", { type: "number", min: "1", max: "500", step: "1", style: "width:90px",
                              placeholder: `default (${LIM?.default ?? L.max_open_positions})` });
    inp.value = L.override ?? "";
    const save = async n => {
      try {
        const r = await api(`/admin/users/${u.id}/limits`, { method: "PUT", body: JSON.stringify({ max_open_positions: n }) });
        notify({ type: r.error ? "error" : "success", title: "Trading limit saved",
                 message: `${u.name}: max ${r.max_open_positions} open positions` + (r.error ? ` (applies after their service restarts: ${r.error})` : "") });
        openMember(u.id, "profile"); loadLimits();
      } catch (e) { fail("Not saved", e); }
    };
    return el("div", {}, el("h3", {}, "Trading limits"),
      el("div", { class: "row" },
        el("label", { class: "row", style: "gap:8px" }, "Max open positions", inp),
        el("button", { class: "sm primary", onclick: () => save(inp.value ? +inp.value : null) }, "Save"),
        L.override ? el("button", { class: "sm", onclick: () => save(null) }, "Use default") : "",
        el("span", { class: "hint" }, L.override ? `Own limit: ${L.override} (default for everyone else: ${LIM?.default ?? "–"})`
                                                 : `Uses the default: ${L.max_open_positions}`)));
  }

  function tabProfile(body) {
    const u = md.user;
    const form = el("form", { class: "form-grid" },
      el("label", {}, el("span", { class: "req" }, "Full name"), el("input", { name: "name", required: "", maxlength: "80" })),
      el("label", {}, el("span", { class: "req" }, "Email"), el("input", { name: "email", type: "email", required: "", maxlength: "254" })),
      el("label", {}, el("span", { class: "req" }, "Contact number"), el("input", { name: "phone", required: "", maxlength: "20" })),
      el("label", {}, "Telegram chat ID", el("input", { name: "telegram_chat_id", maxlength: "20" })),
      el("label", {}, "Role", el("select", { name: "role" }, el("option", { value: "member" }, "Member"), el("option", { value: "admin" }, "Admin"))),
      el("div", { style: "grid-column:1/-1", class: "row" }, el("button", { class: "primary", type: "submit" }, "Save details")));
    form.elements.name.value = u.name; form.elements.email.value = u.email; form.elements.phone.value = u.phone;
    form.elements.telegram_chat_id.value = u.telegram_chat_id || ""; form.elements.role.value = u.role;
    form.onsubmit = async e => {
      e.preventDefault();
      try { await api(`/admin/users/${u.id}`, { method: "PUT", body: JSON.stringify(Object.fromEntries(new FormData(form))) });
            notify({ title: "Member updated", message: form.elements.name.value }); openMember(u.id, "profile"); loadUsers(); }
      catch (err) { fail("Not saved", err); }
    };
    const file = el("input", { type: "file", accept: "image/jpeg,image/png,image/webp,image/gif", hidden: "" });
    file.onchange = async () => {
      if (!file.files[0]) return;
      const fd = new FormData(); fd.append("file", file.files[0]);
      const r = await fetch(`/admin/users/${u.id}/photo`, { method: "POST", body: fd });
      const b = await r.json().catch(() => ({}));
      if (!r.ok) return fail("Photo not saved", new Error(b.detail || "Upload failed"));
      notify({ title: "Photo updated", message: u.name }); openMember(u.id, "profile"); loadUsers();
    };
    const statusBtn = u.id === FB_ME.id ? "" : u.status === "pending"
      ? el("button", { class: "primary", onclick: () => approve(u).then(() => openMember(u.id)) }, "✓ Approve")
      : u.status === "active" ? el("button", { onclick: () => setActive(u, false).then(() => openMember(u.id)) }, "Deactivate")
      : el("button", { class: "primary", onclick: () => setActive(u, true).then(() => openMember(u.id)) }, "Activate");
    body.replaceChildren(
      el("div", { class: "row", style: "gap:16px;align-items:flex-start;flex-wrap:wrap" },
        el("div", { style: "text-align:center" }, window.fbAvatar(u, 110), el("div", { class: "row", style: "justify-content:center;margin-top:8px" },
          file, el("button", { class: "sm", onclick: () => file.click() }, "Upload photo"),
          u.photo_url ? el("button", { class: "sm", onclick: async () => {
            try { await api(`/admin/users/${u.id}/photo`, { method: "DELETE" }); openMember(u.id); loadUsers(); } catch (e) { fail("Not removed", e); } } }, "Remove") : "")),
        el("div", { style: "flex:1;min-width:280px" }, form)),
      limitBox(u),
      el("h3", {}, "Account actions"),
      el("div", { class: "row" }, statusBtn,
        el("button", { onclick: async () => {
          const pw = await confirmBox({ title: `Set a new password for ${u.name}`, ok: "Set password", danger: false,
            text: "They are signed out everywhere and must log in with the new password. Tell them the password privately.",
            input: { label: "New password (8+ characters, a letter and a number)", type: "password" } });
          if (pw == null) return;
          try { await api(`/admin/users/${u.id}/password`, { method: "POST", body: JSON.stringify({ new_password: pw }) });
                notify({ title: "Password changed", message: `${u.name} must use the new password.` }); }
          catch (e) { fail("Password not changed", e); } } }, "Reset password"),
        u.id === FB_ME.id ? "" : el("button", { class: "danger", onclick: () => removeUser(u) }, "Delete permanently")),
      el("p", { class: "hint" }, `Registered ${dt(u.created_at)} · approved ${dt(u.approved_at)} · last login ${dt(u.last_login)}`));
  }

  function tabAccounts(body) {
    const svc = md.report.service;
    body.replaceChildren(
      el("div", { class: "msg-box " + (svc?.status === "running" ? "ok" : svc ? "bad" : "info") },
        "Trading service: ", svcPill(svc), svc?.error ? el("div", {}, "⚠ " + svc.error) : "",
        md.user.status === "active" ? el("div", { class: "row", style: "margin-top:6px" },
          el("button", { class: "sm", onclick: () => restartSvc(md.user.id, md.user.name) }, "Restart service")) : ""),
      md.accounts.length ? (() => { const t = el("table");
        table(t, ["Account", "Type", "Login / server", "Active", "Added"], md.accounts.map(a => el("tr", {},
          el("td", {}, a.label), el("td", {}, a.kind === "mt5" ? "MT5" : "Paper"),
          el("td", {}, a.kind === "mt5" ? `${a.mt5_login} · ${a.mt5_server}` : "–"),
          el("td", {}, a.is_active ? pill("green", "Active") : ""), el("td", {}, dt(a.created_at)))));
        return t; })() : el("p", { class: "muted" }, "No accounts yet (created when the member is approved)."),
      el("p", { class: "hint" }, "Saved MT5 passwords are encrypted and never shown, not even to admins."));
  }

  async function tabBots(body) {
    let bots;
    try { bots = await api(`/admin/users/${md.user.id}/bots`); } catch (e) { body.replaceChildren(el("p", { class: "neg" }, e.message)); return; }
    const checks = [];
    const t = el("table");
    table(t, ["", "Bot", "Strategy", "Symbol / TF", "Size", "SL / TP / trail", "Rules", "Parameters", "Status"],
      bots.map(b => { const c = el("input", { type: "checkbox", value: b.id }); checks.push(c);
        return el("tr", {}, el("td", {}, c), el("td", {}, el("b", {}, b.name)), el("td", {}, b.strategy),
          el("td", {}, `${b.symbol} ${b.timeframe}`), el("td", {}, b.risk_percent ? `${b.risk_percent}% risk` : `${b.lots} lot`),
          el("td", {}, stopsText(b)),
          el("td", { class: "hint" }, [b.trade_hours && `hours ${b.trade_hours} UTC (${istHours(b.trade_hours)})`, b.max_hold_bars && `time stop ${b.max_hold_bars}`,
                                       b.breakeven_r && `BE at ${b.breakeven_r}R`, `max ${b.max_positions} pos`].filter(Boolean).join(" · ")),
          el("td", { class: "params" }, JSON.stringify(b.params)),
          el("td", {}, b.enabled ? pill("green", "running") : pill("grey", "stopped"))); }));
    if (!bots.length) t.append(el("tr", {}, el("td", { colspan: 9, class: "muted empty" }, "This member has no bots yet")));
    const targets = users.filter(u => u.id !== md.user.id && u.status !== "pending");
    const tBoxes = targets.map(u => el("label", {}, el("input", { type: "checkbox", value: u.id }), u.name, el("span", { class: "hint" }, u.email)));
    const allBots = el("input", { type: "checkbox" }); allBots.onchange = () => checks.forEach(c => c.checked = allBots.checked);
    const go = el("button", { class: "primary" }, "Copy selected bots");
    go.onclick = async () => {
      const bot_ids = checks.filter(c => c.checked).map(c => c.value);
      const target_user_ids = tBoxes.map(l => l.querySelector("input")).filter(c => c.checked).map(c => Number(c.value));
      if (!bot_ids.length || !target_user_ids.length) return fail("Nothing to copy", new Error("Tick at least one bot and one member."));
      if (!await confirmBox({ title: "Copy bots?", ok: "Copy", danger: false, text:
          `Copy ${bot_ids.length} bot(s) to ${target_user_ids.length} member(s)? The copies are created STOPPED; each member decides when to start them.` })) return;
      try {
        const r = await api("/admin/clone", { method: "POST", body: JSON.stringify({ source_user_id: md.user.id, bot_ids, target_user_ids }) });
        const okN = r.results.reduce((n, x) => n + (x.created?.length || 0), 0);
        const errs = r.results.flatMap(x => (x.errors || []).map(e => `${x.name}: ${e}`).concat(x.error ? [`${x.name || x.user_id}: ${x.error}`] : []));
        notify({ type: errs.length ? "error" : "success", title: `Copied ${okN} bot(s)`,
                 message: errs.length ? errs.join("\n") : r.results.map(x => `${x.name}: ${x.created.join(", ")}`).join("\n"), timeout: 12000 });
      } catch (e) { fail("Copy failed", e); }
    };
    body.replaceChildren(
      el("p", { class: "muted" }, `${bots.length} bot(s), ${bots.filter(b => b.enabled).length} running.`),
      el("div", { class: "scroll" }, t),
      bots.length ? el("div", {}, el("h3", {}, "Copy (clone) to other members"),
        el("label", { class: "row", style: "font-weight:400" }, allBots, "Select all bots above"),
        targets.length ? el("div", { class: "targets" }, ...tBoxes) : el("p", { class: "muted" }, "No other approved members yet."),
        el("div", { class: "row", style: "margin-top:8px" }, go)) : "");
  }

  async function tabOrders(body) {
    const days = $("#period").value;
    let pos = [], hist = null, err = "";
    try { [pos, hist] = await Promise.all([api(`/admin/users/${md.user.id}/positions`), api(`/admin/users/${md.user.id}/history?days=${days}`)]); }
    catch (e) { err = e.message; }
    if (err) { body.replaceChildren(el("div", { class: "msg-box warn" }, "Live data unavailable: " + err)); return; }
    const tp = el("table"), th = el("table");
    table(tp, ["Ticket", "Symbol", "Side", "Lots", "Open", "SL", "TP", "Opened", "Profit"], pos.map(p => el("tr", {},
      el("td", {}, p.ticket), el("td", {}, p.symbol), el("td", {}, p.side), el("td", {}, p.volume), el("td", {}, p.open_price),
      el("td", {}, p.sl ?? "–"), el("td", {}, p.tp ?? "–"), el("td", {}, dt(p.open_time)), plCell(p.profit))));
    if (!pos.length) tp.append(el("tr", {}, el("td", { colspan: 9, class: "muted empty" }, "No open orders")));
    const trades = (hist.trades || []).slice().reverse();
    table(th, ["Closed", "Bot", "Symbol", "Side", "Lots", "Open → close", "Reason", "Pips", "Profit"], trades.slice(0, 300).map(t => el("tr", {},
      el("td", {}, dt(t.close_time)), el("td", {}, t.bot_name), el("td", {}, t.symbol), el("td", {}, t.side), el("td", {}, t.volume),
      el("td", {}, `${t.open_price} → ${t.close_price}`), el("td", {}, t.reason), el("td", { class: "num" }, t.pips), plCell(t.profit))));
    if (!trades.length) th.append(el("tr", {}, el("td", { colspan: 9, class: "muted empty" }, "No closed orders in this period")));
    body.replaceChildren(el("h3", {}, `Active orders (${pos.length})`), el("div", { class: "scroll" }, tp),
      el("h3", {}, `Closed orders (${trades.length}, last ${$("#period").selectedOptions[0].text.toLowerCase()})`),
      el("div", { class: "scroll", style: "max-height:380px" }, th));
  }

  function tabPL(body) {
    const r = md.report;
    if (!r.online) { body.replaceChildren(el("div", { class: "msg-box warn" }, "The member's trading service is not running, so P&L can't be read right now.")); return; }
    const kpi = (l, v, cls = "") => el("div", { class: "kpi" }, el("small", {}, l), el("b", { class: cls }, v));
    const t = el("table");
    table(t, ["Bot", "Trades", "Win %", "Net P/L", "Pips", "PF", "Max DD"], (r.by_bot || []).map(b => el("tr", {},
      el("td", {}, b.bot_name), el("td", { class: "num" }, b.trades), el("td", { class: "num" }, b.win_rate_pct ?? "–"),
      plCell(b.net_profit), el("td", { class: "num" }, b.net_pips ?? "–"), el("td", { class: "num" }, b.profit_factor ?? "–"),
      el("td", { class: "num" }, b.max_drawdown ?? "–"))));
    if (!(r.by_bot || []).length) t.append(el("tr", {}, el("td", { colspan: 7, class: "muted empty" }, "No closed trades in this period")));
    body.replaceChildren(el("div", { class: "cards" },
        kpi("Balance", `${fmt(r.balance)} ${r.currency}`), kpi("Equity", fmt(r.equity)),
        kpi("Floating P/L", fmt(r.floating_pl), r.floating_pl > 0 ? "pos" : r.floating_pl < 0 ? "neg" : ""),
        kpi(`Net P/L (${$("#period").selectedOptions[0].text})`, fmt(r.net_pl), r.net_pl > 0 ? "pos" : r.net_pl < 0 ? "neg" : ""),
        kpi("Closed orders", String(r.closed_orders ?? "–")), kpi("Win rate", r.win_rate_pct != null ? r.win_rate_pct + "%" : "–")),
      el("h3", {}, "P&L by bot"), el("div", { class: "scroll" }, t));
  }

  function tabActivity(body) {
    const t = el("table");
    table(t, ["Time", "By", "Action", "Detail", "IP"], md.audit.map(a => el("tr", {},
      el("td", {}, dt(a.time)), el("td", {}, a.actor_name || "–"), el("td", {}, a.action), el("td", {}, a.detail), el("td", {}, a.ip || ""))));
    body.replaceChildren(el("div", { class: "scroll", style: "max-height:420px" }, t));
  }

  // ---------------------------------------------------------------- reports
  async function reports() {
    $("#reportMsg").textContent = "Loading…";
    try { lastReport = await api(`/admin/reports?days=${$("#period").value}`); }
    catch (e) { $("#reportMsg").textContent = e.message; return; }
    $("#reportMsg").textContent = "Updated " + fmtTimeIST(new Date(), { sec: true }) + " IST";
    const r = lastReport, T = r.totals;
    const kpi = (l, v, cls = "") => el("div", { class: "kpi" }, el("small", {}, l), el("b", { class: cls }, v));
    $("#reportKpis").replaceChildren(kpi("Members", String(T.members)), kpi("Bots (running)", `${T.bots} (${T.running_bots})`),
      kpi("Active orders", String(T.open_orders)), kpi("Closed orders", String(T.closed_orders)),
      kpi("Floating P/L", fmt(T.floating_pl), T.floating_pl > 0 ? "pos" : T.floating_pl < 0 ? "neg" : ""),
      kpi("Net P/L", fmt(T.net_pl), T.net_pl > 0 ? "pos" : T.net_pl < 0 ? "neg" : ""));
    table($("#reportTable"), ["Member", "Account", "Balance", "Equity", "Bots", "Strategies", "Active orders", "Floating P/L",
                               "Closed orders", "Net P/L", "Win %", "PF", ""],
      r.rows.map(x => el("tr", { class: x.status === "inactive" ? "muted-row" : "" },
        el("td", {}, who(x)),
        el("td", {}, x.account ? `${x.account.label}` : "–", el("div", { class: "hint" }, x.online ? "online" : "offline")),
        el("td", { class: "num" }, fmt(x.balance)), el("td", { class: "num" }, fmt(x.equity)),
        el("td", { class: "num" }, `${x.running_bots} / ${x.bots}`),
        el("td", { class: "hint" }, Object.entries(x.strategies).map(([k, v]) => `${k} ×${v.bots}`).join(", ") || "–"),
        el("td", { class: "num" }, x.open_orders ?? "–"), plCell(x.floating_pl), el("td", { class: "num" }, x.closed_orders ?? "–"),
        plCell(x.net_pl), el("td", { class: "num" }, x.win_rate_pct ?? "–"), el("td", { class: "num" }, x.profit_factor ?? "–"),
        el("td", {}, el("button", { class: "sm", onclick: () => openMember(x.user_id, "pl") }, "Details")))));
    if (!r.rows.length) $("#reportTable").append(el("tr", {}, el("td", { colspan: 13, class: "muted empty" }, "No approved members yet")));
    table($("#strategyTable"), ["Strategy", "Members using it", "Bots", "Running"], r.strategies.map(s => el("tr", {},
      el("td", {}, s.strategy), el("td", { class: "num" }, s.members), el("td", { class: "num" }, s.bots), el("td", { class: "num" }, s.running))));
    if (!r.strategies.length) $("#strategyTable").append(el("tr", {}, el("td", { colspan: 4, class: "muted empty" }, "No bots yet")));
  }
  $("#period").onchange = reports;
  $("#reportRefresh").onclick = reports;
  $("#reportCsv").onclick = () => {
    if (!lastReport) return;
    const q = v => `"${String(v ?? "").replace(/"/g, '""')}"`;
    const head = ["Member", "Email", "Status", "Account", "Balance", "Equity", "Bots", "Running bots", "Strategies", "Active orders",
                  "Floating P/L", "Closed orders", "Net P/L", "Win %", "PF"];
    const lines = lastReport.rows.map(x => [x.name, x.email, x.status, x.account?.label, x.balance, x.equity, x.bots, x.running_bots,
      Object.keys(x.strategies).join(" "), x.open_orders, x.floating_pl, x.closed_orders, x.net_pl, x.win_rate_pct, x.profit_factor]
      // a leading = + - @ would run as a formula in Excel: prefix it
      .map(v => q(typeof v === "string" && /^[=+\-@]/.test(v) ? "'" + v : v)).join(","));
    const blob = new Blob([[head.map(q).join(","), ...lines].join("\r\n")], { type: "text/csv" });
    const a = el("a", { href: URL.createObjectURL(blob), download: `member-report-${lastReport.days}d.csv` });
    a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
  };

  // ---------------------------------------------------------------- audit
  async function audit() {
    let rows;
    try { rows = await api("/admin/audit?limit=300"); } catch (e) { return; }
    table($("#auditTable"), ["Time", "By", "Action", "Member", "Detail", "IP"], rows.map(a => el("tr", {},
      el("td", {}, dt(a.time)), el("td", {}, a.actor_name || "–"), el("td", {}, a.action), el("td", {}, a.target_name || "–"),
      el("td", {}, a.detail), el("td", {}, a.ip || ""))));
  }

  // ---------------------------------------------------------------- trading limits
  let LIM = null;
  async function loadLimits() {
    try { LIM = await api("/admin/limits"); } catch (e) { $("#limitMsg").textContent = e.message; return; }
    if (document.activeElement !== $("#limitDefault")) $("#limitDefault").value = LIM.default;
    $("#limitMsg").textContent = LIM.default_from === ".env" ? `from .env (MAX_OPEN_POSITIONS=${LIM.env_default})` : "set here";
    $("#limitReset").hidden = LIM.default_from === ".env";
    const own = Object.entries(LIM.members);
    table($("#limitTable"), ["Member with their own limit", "Max open positions", ""],
      own.map(([uid, n]) => el("tr", {}, el("td", {}, users.find(u => String(u.id) === uid)?.name || `#${uid}`),
        el("td", { class: "num" }, n),
        el("td", {}, el("button", { class: "sm", onclick: () => openMember(+uid, "profile") }, "Change")))));
    if (!own.length) $("#limitTable").append(el("tr", {}, el("td", { colspan: 3, class: "muted empty" }, "Every member uses the value above")));
  }
  async function saveDefault(n) {
    try {
      const r = await api("/admin/limits", { method: "PUT", body: JSON.stringify({ max_open_positions: n }) });
      const bad = Object.keys(r.errors || {}).length;
      notify({ type: bad ? "error" : "success", title: "Max open positions saved",
               message: `Every account: ${r.default}` + (bad ? ` · ${bad} running service(s) could not be updated now; they use it after their next restart.` : " · applied to running bots.") });
      loadLimits();
    } catch (e) { fail("Not saved", e); }
  }
  $("#limitForm").onsubmit = e => { e.preventDefault(); saveDefault(+$("#limitDefault").value); };
  $("#limitReset").onclick = () => saveDefault(null);

  overview(); loadLimits(); loadUsers().then(loadLimits); reports(); audit();
  setInterval(overview, 3000);
  setInterval(loadUsers, 15000);
  setInterval(audit, 30000);
})();
