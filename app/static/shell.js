/* Site-wide date & time format: India Standard Time (UTC+5:30, no daylight saving), DD-MM-YYYY.
 * Accepts a Date, epoch milliseconds, or an ISO / "YYYY-MM-DD HH:MM[:SS]" string (no zone = UTC). */
const IST_OFFSET_MS = 330 * 60000;
function toDate(v) {
  if (v == null || v === "") return null;
  if (v instanceof Date) return isNaN(v) ? null : v;
  if (typeof v === "number") return new Date(v);
  let s = String(v).trim().replace(/^(\d{4}-\d\d-\d\d)[ T]/, "$1T");
  if (/^\d{4}-\d\d-\d\d$/.test(s)) s += "T00:00:00Z";
  else if (/^\d{4}-\d\d-\d\dT[\d:.]+$/.test(s)) s += "Z";
  const d = new Date(s);
  return isNaN(d) ? null : d;
}
function istParts(v) {
  const d = toDate(v);
  if (!d) return null;
  const i = new Date(d.getTime() + IST_OFFSET_MS), p = n => String(n).padStart(2, "0");
  return { dd: p(i.getUTCDate()), mm: p(i.getUTCMonth() + 1), yyyy: String(i.getUTCFullYear()),
           HH: p(i.getUTCHours()), MI: p(i.getUTCMinutes()), SS: p(i.getUTCSeconds()), dow: i.getUTCDay() };
}
/** 20-12-2026 */
function fmtDate(v) { const t = istParts(v); return t ? `${t.dd}-${t.mm}-${t.yyyy}` : "–"; }
/** 20-12-2026 13:11 (IST). opts.sec adds seconds, opts.tz appends " IST". */
function fmtDateTime(v, opts = {}) {
  const t = istParts(v);
  return t ? `${t.dd}-${t.mm}-${t.yyyy} ${t.HH}:${t.MI}${opts.sec ? ":" + t.SS : ""}${opts.tz ? " IST" : ""}` : "–";
}
/** 13:11 (IST) */
function fmtTimeIST(v, opts = {}) { const t = istParts(v); return t ? `${t.HH}:${t.MI}${opts.sec ? ":" + t.SS : ""}` : "–"; }
/** YYYY-MM-DD of the IST calendar day (for grouping / keys). */
function istDayKey(v) { const t = istParts(v); return t ? `${t.yyyy}-${t.mm}-${t.dd}` : ""; }
/** "20-12-2026" or "20-12-2026 13:11[:05]" back to epoch ms (IST), for sorting; NaN if not that format. */
function parseDMY(text) {
  const m = String(text).trim().match(/^(\d\d)-(\d\d)-(\d{4})(?:[ ,]+(\d\d):(\d\d)(?::(\d\d))?)?/);
  return m ? Date.UTC(+m[3], +m[2] - 1, +m[1], +(m[4] || 0), +(m[5] || 0), +(m[6] || 0)) - IST_OFFSET_MS : NaN;
}

/* App shell shared by every page: a GitHub-style collapsible left sidebar (as in OptionsDesk)
 * with the page links and, for the current page, links to its sections. The collapsed state
 * is remembered. On narrow screens the sidebar overlays the page and starts closed. */
(() => {
  const ME = window.FB_ME || null;
  localStorage.removeItem("apiKey");              // the old shared API key is no longer used
  // Every same-origin write carries the session's CSRF token; an expired session goes back to the login page.
  const nativeFetch = window.fetch.bind(window);
  window.fetch = async (input, init = {}) => {
    const url = new URL(typeof input === "string" ? input : input.url, location.href);
    const method = (init.method || (typeof input !== "string" && input.method) || "GET").toUpperCase();
    if (url.origin === location.origin && !["GET", "HEAD", "OPTIONS"].includes(method) && ME?.csrf) {
      const h = new Headers(init.headers || (typeof input !== "string" ? input.headers : undefined));
      h.set("X-CSRF-Token", ME.csrf);
      init = { ...init, headers: h };
    }
    const r = await nativeFetch(input, init);
    if (r.status === 401 && url.origin === location.origin && !url.pathname.startsWith("/auth/")) {
      location.href = "/login?next=" + encodeURIComponent(location.pathname + location.search);
    }
    return r;
  };
  const ICON = {
    menu: "M1 2.75A.75.75 0 0 1 1.75 2h12.5a.75.75 0 0 1 0 1.5H1.75A.75.75 0 0 1 1 2.75Zm0 5A.75.75 0 0 1 1.75 7h12.5a.75.75 0 0 1 0 1.5H1.75A.75.75 0 0 1 1 7.75ZM1.75 12h12.5a.75.75 0 0 1 0 1.5H1.75a.75.75 0 0 1 0-1.5Z",
    home: "M8 1.2 1 6.6V15h5v-4.5h4V15h5V6.6L8 1.2Zm5.5 12.3H11.5V9h-7v4.5H2.5V7.3L8 3.1l5.5 4.2v6.2Z",
    history: "M8 1.5a6.5 6.5 0 1 1-6.1 8.7.75.75 0 0 1 1.4-.5A5 5 0 1 0 4 4.6L5.5 6H1.5V2l1.4 1.4A6.5 6.5 0 0 1 8 1.5Zm.75 3v3.2l2.1 2.1-1.05 1.05L7.25 8.3V4.5h1.5Z",
    bots: "M5.75 7.5a.75.75 0 0 1 .75.75v1.5a.75.75 0 0 1-1.5 0v-1.5a.75.75 0 0 1 .75-.75Zm5.25.75a.75.75 0 0 0-1.5 0v1.5a.75.75 0 0 0 1.5 0v-1.5ZM7.25.75a.75.75 0 0 1 1.5 0V2h2.5A2.75 2.75 0 0 1 14 4.75V6h.25a.75.75 0 0 1 0 1.5H14v4.75A2.75 2.75 0 0 1 11.25 15h-6.5A2.75 2.75 0 0 1 2 12.25V7.5h-.25a.75.75 0 0 1 0-1.5H2V4.75A2.75 2.75 0 0 1 4.75 2h2.5V.75ZM4.75 3.5c-.69 0-1.25.56-1.25 1.25v7.5c0 .69.56 1.25 1.25 1.25h6.5c.69 0 1.25-.56 1.25-1.25v-7.5c0-.69-.56-1.25-1.25-1.25h-6.5Z",
    plus: "M7.75 2a.75.75 0 0 1 .75.75V7h4.25a.75.75 0 0 1 0 1.5H8.5v4.25a.75.75 0 0 1-1.5 0V8.5H2.75a.75.75 0 0 1 0-1.5H7V2.75A.75.75 0 0 1 7.75 2Z",
    pulse: "M6 2a.75.75 0 0 1 .7.48L9.1 9.1l1.2-2.6A.75.75 0 0 1 11 6h3.25a.75.75 0 0 1 0 1.5h-2.77l-1.8 3.82a.75.75 0 0 1-1.38-.06L6 4.7 4.95 7.52A.75.75 0 0 1 4.25 8H1.75a.75.75 0 0 1 0-1.5h1.98L5.3 2.48A.75.75 0 0 1 6 2Z",
    beaker: "M5 1.75A.75.75 0 0 1 5.75 1h4.5a.75.75 0 0 1 0 1.5H10v3.3l3.8 6.6A1.75 1.75 0 0 1 12.28 15H3.72a1.75 1.75 0 0 1-1.52-2.6L6 5.8V2.5h-.25A.75.75 0 0 1 5 1.75Zm2.5.75v3.5a.75.75 0 0 1-.1.37L5.6 9.5h4.8L8.6 6.37a.75.75 0 0 1-.1-.37V2.5h-1Z",
    log: "M0 2.75C0 1.78.78 1 1.75 1h12.5c.97 0 1.75.78 1.75 1.75v10.5A1.75 1.75 0 0 1 14.25 15H1.75A1.75 1.75 0 0 1 0 13.25V2.75Zm1.75-.25a.25.25 0 0 0-.25.25v10.5c0 .14.11.25.25.25h12.5a.25.25 0 0 0 .25-.25V2.75a.25.25 0 0 0-.25-.25H1.75ZM7.25 8a.75.75 0 0 1-.22.53l-2.25 2.25a.75.75 0 1 1-1.06-1.06L5.44 8 3.72 6.28a.75.75 0 1 1 1.06-1.06l2.25 2.25c.14.14.22.33.22.53Zm1.5 1.5h3a.75.75 0 0 1 0 1.5h-3a.75.75 0 0 1 0-1.5Z",
    filter: "M.75 3h14.5a.75.75 0 0 1 0 1.5H.75a.75.75 0 0 1 0-1.5ZM3 7.75A.75.75 0 0 1 3.75 7h8.5a.75.75 0 0 1 0 1.5h-8.5A.75.75 0 0 1 3 7.75Zm3 4a.75.75 0 0 1 .75-.75h2.5a.75.75 0 0 1 0 1.5h-2.5a.75.75 0 0 1-.75-.75Z",
    graph: "M1.5 1.75V13.5h13.75a.75.75 0 0 1 0 1.5H.75a.75.75 0 0 1-.75-.75V1.75a.75.75 0 0 1 1.5 0Zm14.28 2.53-5.25 5.25a.75.75 0 0 1-1.06 0L7 7.06 4.28 9.78a.75.75 0 0 1-1.06-1.06l3.25-3.25a.75.75 0 0 1 1.06 0L9.5 7.44l4.72-4.72a.75.75 0 1 1 1.06 1.06Z",
    table: "M0 1.75C0 .78.78 0 1.75 0h12.5C15.22 0 16 .78 16 1.75v12.5A1.75 1.75 0 0 1 14.25 16H1.75A1.75 1.75 0 0 1 0 14.25V1.75ZM1.5 6.5v7.75c0 .14.11.25.25.25H5v-8H1.5Zm5 8h7.75a.25.25 0 0 0 .25-.25V6.5h-8v8Zm8-9.5V1.75a.25.25 0 0 0-.25-.25H1.75a.25.25 0 0 0-.25.25V5h13Z",
    strategy: "M2.5 1.75v11.5c0 .14.11.25.25.25h3.5a.75.75 0 0 1 0 1.5h-3.5A1.75 1.75 0 0 1 1 13.25V1.75A.75.75 0 0 1 2.5 1.75ZM15.28 4.22a.75.75 0 0 1 0 1.06l-4.5 4.5a.75.75 0 0 1-1.06 0L7.75 7.81 5.03 10.53a.75.75 0 1 1-1.06-1.06l3.25-3.25a.75.75 0 0 1 1.06 0l1.97 1.97 3.97-3.97a.75.75 0 0 1 1.06 0Z",
    book: "M0 1.75A.75.75 0 0 1 .75 1h4.25c1.15 0 2.18.52 2.87 1.33A3.74 3.74 0 0 1 10.75 1h4.5a.75.75 0 0 1 .75.75v10.5a.75.75 0 0 1-.75.75h-4.5a2.25 2.25 0 0 0-2.25 2.25.75.75 0 0 1-1.5 0A2.25 2.25 0 0 0 4.75 13H.75a.75.75 0 0 1-.75-.75V1.75Zm7.25 3.5a2.25 2.25 0 0 0-2.25-2.25H1.5v8.5h3.25c.92 0 1.77.28 2.5.75V5.25Zm1.5 7a3.74 3.74 0 0 1 2-.75h3.75V2.5h-3.75a2 2 0 0 0-2 2v7.75Z",
    bulb: "M8 1.5c-2.36 0-4.25 1.83-4.25 4.15 0 1.5.75 2.55 1.5 3.4.66.75 1 1.27 1 1.95v.25h3.5V11c0-.68.34-1.2 1-1.95.75-.85 1.5-1.9 1.5-3.4C12.25 3.33 10.36 1.5 8 1.5ZM2.25 5.65C2.25 2.46 4.85 0 8 0s5.75 2.46 5.75 5.65c0 2.03-1.05 3.45-1.87 4.38-.6.68-.63.86-.63.97v1.25a.75.75 0 0 1-.75.75h-5a.75.75 0 0 1-.75-.75V11c0-.11-.03-.29-.63-.97-.82-.93-1.87-2.35-1.87-4.38ZM5.75 14.5h4.5a.75.75 0 0 1 0 1.5h-4.5a.75.75 0 0 1 0-1.5Z",
    settings: "M1 3.25h7v1.5H1Zm11 0h3v1.5h-3ZM8.5 1.5h3v5h-3ZM1 7.25h2v1.5H1Zm5.5 0H15v1.5H6.5ZM3.5 5.5h3v5h-3ZM1 11.25h8v1.5H1Zm12 0h2v1.5h-2ZM9.5 9.5h3v5h-3Z",
    calendar: "M4.75 0a.75.75 0 0 1 .75.75V2h5V.75a.75.75 0 0 1 1.5 0V2h1.25c.97 0 1.75.78 1.75 1.75v10.5A1.75 1.75 0 0 1 13.25 16H2.75A1.75 1.75 0 0 1 1 14.25V3.75C1 2.78 1.78 2 2.75 2H4V.75A.75.75 0 0 1 4.75 0ZM2.5 7.5v6.75c0 .14.11.25.25.25h10.5a.25.25 0 0 0 .25-.25V7.5Zm10.75-4H2.75a.25.25 0 0 0-.25.25V6h11V3.75a.25.25 0 0 0-.25-.25Z",
    collapse: "M6.8 3.2a.75.75 0 0 1 0 1.06L3.06 8l3.74 3.74a.75.75 0 1 1-1.06 1.06L1.47 8.53a.75.75 0 0 1 0-1.06l4.27-4.27a.75.75 0 0 1 1.06 0Zm6 0a.75.75 0 0 1 0 1.06L9.06 8l3.74 3.74a.75.75 0 1 1-1.06 1.06L7.47 8.53a.75.75 0 0 1 0-1.06l4.27-4.27a.75.75 0 0 1 1.06 0Z",
  };
  const svg = (name, size = 16) =>
    `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="currentColor" aria-hidden="true"><path d="${ICON[name]}"/></svg>`;

  const PAGES = [
    { href: "/", label: "Dashboard", icon: "home", sections: [
      ["sec-bots", "Bots", "bots"], ["sec-positions", "Open positions", "pulse"], ["sec-log", "Engine log", "log"]] },
    { href: "/chart", label: "Chart", icon: "graph", sections: [] },
    { href: "/news", label: "News & events", icon: "calendar", sections: [
      ["sec-cal", "Calendar", "calendar"], ["sec-rank", "Impact ranking", "graph"]] },
    { href: "/strategies", label: "Strategies", icon: "strategy", sections: [
      ["sec-pick", "Pick a strategy", "strategy"], ["sec-new", "New bot", "plus"], ["sec-ideas", "Improvement ideas", "bulb"],
      ["sec-details", "Details & trade plan", "book"], ["sec-bots", "Bots", "bots"],
      ["sec-backtest", "Backtest", "beaker"]] },
    { href: "/advisor", label: "Advisor", icon: "bulb", sections: [
      ["sec-status", "Status", "pulse"], ["sec-log", "Recommendations log", "log"], ["sec-skips", "Skipped signals", "filter"]] },
    { href: "/history", label: "Trade history", icon: "history", sections: [
      ["sec-filters", "Filters", "filter"], ["sec-summary", "Summary", "graph"], ["sec-bybot", "By bot", "bots"],
      ["sec-trades", "Closed trades", "table"]] },
    { href: "/accounts", label: "Accounts", icon: "table", sections: [] },
    { href: "/profile", label: "My profile", icon: "bots", sections: [] },
    { href: "/settings", label: "Settings", icon: "settings", sections: [] },
  ];
  if (!ME || ME.role !== "admin") {
    // members: no Advisor / Settings pages, and only Pick a strategy, New bot and Backtest on Strategies
    for (let i = PAGES.length - 1; i >= 0; i--) if (["/advisor", "/settings"].includes(PAGES[i].href)) PAGES.splice(i, 1);
    const st = PAGES.find(p => p.href === "/strategies");
    st.sections = st.sections.filter(([id]) => !["sec-ideas", "sec-details"].includes(id));
  }
  if (ME && ME.role === "admin" && ME.status === "active")
    PAGES.push({ href: "/admin", label: "Admin", icon: "graph", sections: [
      ["sec-overview", "Overview", "pulse"], ["sec-limits", "Trading limits", "settings"], ["sec-approvals", "Approvals", "filter"], ["sec-members", "Members", "bots"],
      ["sec-reports", "Reports", "graph"], ["sec-audit", "Audit log", "log"]] });
  const path = location.pathname.replace(/\/+$/, "") || "/";
  const narrow = () => window.matchMedia("(max-width: 900px)").matches;
  let collapsed = narrow() ? true : localStorage.getItem("sidebarCollapsed") === "1";

  // ---- header: menu button first, page links move into the sidebar
  const header = document.querySelector("header");
  header.querySelector("nav")?.remove();
  const toggle = document.createElement("button");
  toggle.className = "sb-toggle";
  toggle.setAttribute("aria-controls", "sidebar");
  toggle.innerHTML = svg("menu");
  header.prepend(toggle);

  // ---- sidebar
  const sb = document.createElement("aside");
  sb.id = "sidebar";
  sb.className = "sb";
  sb.setAttribute("aria-label", "Main menu");
  const link = (href, label, icon, cls = "") =>
    `<a href="${href}" class="sb-item ${cls}" title="${label}">${svg(icon)}<span class="sb-label">${label}</span></a>`;
  sb.innerHTML = `<nav class="sb-nav">${PAGES.map(p => {
      const active = p.href === path;
      return link(p.href, p.label, p.icon, active ? "active" : "") + (active && p.sections.length
        ? `<div class="sb-sub" aria-label="On this page">${p.sections.map(([id, l, ic]) => link("#" + id, l, ic, "sb-subitem")).join("")}</div>` : "");
    }).join("")}</nav>
    <button class="sb-item sb-collapse" type="button" title="Collapse menu">${svg("collapse")}<span class="sb-label">Collapse</span></button>`;
  document.body.prepend(sb);
  const backdrop = document.createElement("div");
  backdrop.className = "sb-backdrop";
  document.body.prepend(backdrop);
  document.body.classList.add("has-sidebar");

  function apply() {
    document.body.classList.toggle("sb-collapsed", collapsed);
    const label = collapsed ? "Expand menu" : "Collapse menu";
    toggle.setAttribute("aria-label", label); toggle.title = label + " ([)";
    toggle.setAttribute("aria-expanded", String(!collapsed));
    const c = sb.querySelector(".sb-collapse");
    c.title = label; c.querySelector(".sb-label").textContent = collapsed ? "Expand" : "Collapse";
    // section links: smooth scroll, and close the overlay menu on small screens
  }
  function set(v) {
    collapsed = v;
    if (!narrow()) localStorage.setItem("sidebarCollapsed", v ? "1" : "0");
    apply();
    window.dispatchEvent(new Event("resize"));  // charts re-measure their width
  }
  toggle.onclick = () => set(!collapsed);
  sb.querySelector(".sb-collapse").onclick = () => set(!collapsed);
  backdrop.onclick = () => set(true);
  sb.querySelectorAll('a[href^="#"]').forEach(a => a.addEventListener("click", e => {
    const t = document.getElementById(a.getAttribute("href").slice(1));
    if (!t) return;
    e.preventDefault();
    window.fbExpandSection?.(t.closest("section"));
    t.scrollIntoView({ behavior: "smooth", block: "start" });
    history.replaceState(null, "", a.getAttribute("href"));
    if (narrow()) set(true);
  }));
  document.addEventListener("keydown", e => {
    if (e.key === "[" && !/INPUT|TEXTAREA|SELECT/.test(e.target.tagName) && !e.target.closest?.("#pc")) set(!collapsed);
  });
  // highlight the section in view
  const subs = [...sb.querySelectorAll(".sb-subitem")];
  if (subs.length && "IntersectionObserver" in window) {
    const io = new IntersectionObserver(entries => {
      for (const en of entries) if (en.isIntersecting)
        subs.forEach(a => a.classList.toggle("current", a.getAttribute("href") === "#" + en.target.id));
    }, { rootMargin: "-40% 0px -55% 0px" });
    subs.forEach(a => { const t = document.getElementById(a.getAttribute("href").slice(1)); if (t) io.observe(t); });
  }
  apply();

  // ---- header controls on every page: Test Telegram, Resume, Kill switch, then the user menu
  const TIP = {
    tgTest: "Test Telegram: sends a test alert to your Telegram chat to check that notifications arrive.",
    tgOff: "Telegram is off: add your Telegram chat ID on your Profile page to get alerts.",
    resume: "Resume: clears a halt (from the kill switch or the daily loss limit) so trading can continue. Bots stay stopped: start each one again from the Dashboard.",
    resumeIdle: "Resume: nothing to resume, trading is not halted. Use it after the kill switch or the daily loss limit has halted trading.",
    kill: "Kill switch: emergency stop. Stops ALL your bots and closes every position they opened, at market. Asks for confirmation first.",
    locked: "Disabled until an administrator approves your account.",
  };
  async function call(p, method = "GET") {
    const r = await fetch(p, { method, headers: { "Content-Type": "application/json" } });
    const body = await r.json().catch(() => ({ detail: `Server error ${r.status} ${r.statusText}` }));
    if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail || body));
    return body;
  }
  function tip(elm, text) { elm.dataset.tip = text; elm.setAttribute("aria-label", text); elm.removeAttribute("title"); }
  function mkBtn(id, label, cls = "") {
    let b = document.getElementById(id);
    if (!b) { b = document.createElement("button"); b.id = id; b.type = "button"; b.textContent = label; if (cls) b.className = cls; }
    b.classList.add("hdr-btn");
    return b;
  }
  const tgBtn = mkBtn("tgTest", "Test Telegram");
  const resumeBtn = mkBtn("resume", "Resume");
  const killBtn = mkBtn("kill", "Kill switch", "danger");
  header.append(tgBtn, resumeBtn, killBtn);
  tip(tgBtn, TIP.tgTest); tip(resumeBtn, TIP.resume); tip(killBtn, TIP.kill);

  // text size for the whole site (A- / A+ next to the kill switch); remembered in this browser
  const SCALES = [0.8, 0.9, 1, 1.1, 1.2, 1.3, 1.4, 1.5];
  let scale = SCALES.includes(+localStorage.getItem("uiScale")) ? +localStorage.getItem("uiScale") : 1;
  const zoomBox = document.createElement("span");
  zoomBox.className = "hdr-zoom";
  const zBtn = (txt, d, label) => { const b = document.createElement("button"); b.type = "button"; b.textContent = txt;
    b.className = "hdr-btn"; b.setAttribute("aria-label", label); b.dataset.tip = label;
    b.onclick = () => setScale(d === 0 ? 1 : SCALES[Math.max(0, Math.min(SCALES.length - 1, SCALES.indexOf(scale) + d))]); return b; };
  const minus = zBtn("A−", -1, "Smaller text"), pct = zBtn("100%", 0, "Reset text size to 100%"), plus = zBtn("A+", 1, "Larger text");
  function setScale(v) {
    scale = v; localStorage.setItem("uiScale", v);
    document.documentElement.style.zoom = v === 1 ? "" : String(v);
    pct.textContent = Math.round(v * 100) + "%";
    minus.disabled = v === SCALES[0]; plus.disabled = v === SCALES[SCALES.length - 1];
    window.dispatchEvent(new Event("resize"));               // charts re-measure themselves
  }
  // With page zoom the browser's offsetX / offsetY on canvases no longer match the canvas's own pixels:
  // work them out from the pointer and the canvas's on-screen box so chart hover and drag stay under the mouse.
  if (!MouseEvent.prototype.__fbZoomFix) {
    const ox = Object.getOwnPropertyDescriptor(MouseEvent.prototype, "offsetX").get;
    const oy = Object.getOwnPropertyDescriptor(MouseEvent.prototype, "offsetY").get;
    const fixed = (ev, axis) => {
      const t = ev.target;
      if (scale === 1 || !(t instanceof HTMLCanvasElement)) return (axis === "x" ? ox : oy).call(ev);
      const r = t.getBoundingClientRect();
      return axis === "x" ? (ev.clientX - r.left) * t.clientWidth / (r.width || 1) : (ev.clientY - r.top) * t.clientHeight / (r.height || 1);
    };
    Object.defineProperty(MouseEvent.prototype, "offsetX", { configurable: true, get() { return fixed(this, "x"); } });
    Object.defineProperty(MouseEvent.prototype, "offsetY", { configurable: true, get() { return fixed(this, "y"); } });
    MouseEvent.prototype.__fbZoomFix = true;
  }
  zoomBox.append(minus, pct, plus);
  killBtn.after(zoomBox);
  setScale(scale);

  // user menu: photo / initials, name, Profile, Accounts, Admin, Log out
  const um = document.createElement("div");
  um.className = "user-menu";
  const avatar = (u, size) => {
    const a = document.createElement("span");
    a.className = "avatar";
    a.style.width = a.style.height = size + "px";
    if (u.photo_url) { const i = new Image(); i.src = u.photo_url; i.alt = ""; a.append(i); }
    else a.textContent = (u.name || "?").split(/\s+/).map(w => w[0]).slice(0, 2).join("").toUpperCase();
    return a;
  };
  window.fbAvatar = avatar;
  if (ME) {
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "um-btn"; btn.setAttribute("aria-haspopup", "menu"); btn.setAttribute("aria-expanded", "false");
    btn.append(avatar(ME, 28));
    const nm = document.createElement("span"); nm.className = "um-name"; nm.textContent = ME.name; btn.append(nm);
    const dd = document.createElement("div");
    dd.className = "um-dd"; dd.hidden = true; dd.setAttribute("role", "menu");
    const head = document.createElement("div"); head.className = "um-head";
    const hn = document.createElement("b"); hn.textContent = ME.name;
    const he = document.createElement("small"); he.textContent = ME.email;
    const hb = document.createElement("span");
    hb.className = "badge " + (ME.status === "active" ? "on" : "halt");
    hb.textContent = ME.role === "admin" ? "Admin" : ME.status === "pending" ? "Awaiting approval" : "Member";
    head.append(avatar(ME, 40), Object.assign(document.createElement("div"), {}), hb);
    head.children[1].append(hn, he);
    dd.append(head);
    const item = (href, label) => { const a = document.createElement("a"); a.href = href; a.textContent = label; a.setAttribute("role", "menuitem"); dd.append(a); };
    item("/profile", "My profile & password");
    item("/accounts", "Trading accounts");
    if (ME.role === "admin" && ME.status === "active") item("/admin", "Admin dashboard");
    const out = document.createElement("button"); out.type = "button"; out.className = "um-logout"; out.textContent = "Log out";
    out.onclick = async () => { await fetch("/auth/logout", { method: "POST" }).catch(() => {}); location.href = "/login"; };
    dd.append(out);
    btn.onclick = e => { e.stopPropagation(); dd.hidden = !dd.hidden; btn.setAttribute("aria-expanded", String(!dd.hidden)); };
    document.addEventListener("click", e => { if (!um.contains(e.target)) { dd.hidden = true; btn.setAttribute("aria-expanded", "false"); } });
    document.addEventListener("keydown", e => { if (e.key === "Escape") dd.hidden = true; });
    um.append(btn, dd);
    header.append(um);
  }

  // members awaiting approval: everything visible, nothing clickable
  if (ME && ME.status !== "active") {
    document.body.classList.add("fb-locked");
    const bar = document.createElement("div");
    bar.className = "lock-banner";
    bar.setAttribute("role", "status");
    const t = document.createElement("b"); t.textContent = "⏳ Your account is awaiting admin approval.";
    const m = document.createElement("span");
    m.textContent = " You can look around, but every action is disabled until an administrator approves your registration. "
      + "Reload this page once you're approved.";
    bar.append(t, m);
    header.after(bar);
    const lock = root => {
      root.querySelectorAll?.("button, input, select, textarea").forEach(el => {
        if (el.closest(".user-menu") || el.closest("#sidebar") || el.closest(".ntf") || el.matches(".fold-btn")) return;
        if (!el.disabled) { el.disabled = true; el.dataset.locked = "1"; }
        if (el.matches("button") && !el.closest("header")) el.title = TIP.locked;
      });
    };
    const run = () => lock(document);
    run();
    new MutationObserver(run).observe(document.body, { childList: true, subtree: true });
    document.addEventListener("submit", e => e.preventDefault(), true);
    [tgBtn, resumeBtn, killBtn].forEach(b => tip(b, TIP.locked));
  }

  // ---- notifications: prominent cards at the top right, used by every page (window.notify)
  // notify({ type: "success"|"error"|"info", title, message, actions: [{ label, href | onclick }], timeout })
  const stack = document.createElement("div");
  stack.className = "ntf-stack";
  stack.setAttribute("aria-live", "polite");
  document.body.append(stack);
  const NTF_ICON = { success: "✓", error: "!", info: "i" };
  window.notify = ({ type = "success", title = "", message = "", actions = [], timeout } = {}) => {
    const n = document.createElement("div");
    n.className = `ntf ntf-${type}`;
    n.setAttribute("role", type === "error" ? "alert" : "status");
    const icon = Object.assign(document.createElement("span"), { className: "ntf-icon", textContent: NTF_ICON[type] || "i" });
    const body = Object.assign(document.createElement("div"), { className: "ntf-body" });
    if (title) body.append(Object.assign(document.createElement("div"), { className: "ntf-title", textContent: title }));
    if (message) body.append(Object.assign(document.createElement("div"), { className: "ntf-msg", textContent: message }));
    if (actions.length) {
      const row = Object.assign(document.createElement("div"), { className: "ntf-actions" });
      for (const a of actions) {
        const x = document.createElement(a.href ? "a" : "button");
        x.textContent = a.label; x.className = "ntf-act";
        if (a.href) x.href = a.href; else { x.type = "button"; x.onclick = () => { a.onclick?.(); close(); }; }
        row.append(x);
      }
      body.append(row);
    }
    const x = Object.assign(document.createElement("button"), { className: "ntf-close", type: "button", textContent: "×", title: "Dismiss" });
    x.setAttribute("aria-label", "Dismiss notification");
    const bar = Object.assign(document.createElement("div"), { className: "ntf-timer" });
    n.append(icon, body, x, bar);
    stack.prepend(n);
    const ms = timeout ?? (type === "error" ? 12000 : 8000);
    bar.style.animationDuration = ms + "ms";
    let left = ms, started = Date.now(), timer;
    const run = () => { started = Date.now(); timer = setTimeout(close, left); n.classList.remove("paused"); };
    function close() { clearTimeout(timer); n.classList.add("out"); setTimeout(() => n.remove(), 250); }
    n.addEventListener("mouseenter", () => { clearTimeout(timer); left -= Date.now() - started; n.classList.add("paused"); });
    n.addEventListener("mouseleave", run);
    x.onclick = close;
    run();
    return close;
  };
  const toast = (msg, bad = false) => window.notify({ type: bad ? "error" : "success", message: msg });
  const fire = () => { window.dispatchEvent(new Event("header-action")); window.onApiKeyChange?.(); };

  async function syncHeader() {
    try {
      const st = await call("/api/status");
      tgBtn.textContent = st.telegram ? "Test Telegram" : "Telegram: off";
      tip(tgBtn, st.telegram ? TIP.tgTest : TIP.tgOff);
      resumeBtn.classList.toggle("primary", !!st.halted);
      tip(resumeBtn, st.halted ? TIP.resume : TIP.resumeIdle);
    } catch { /* the page shows auth / server errors */ }
  }

  tgBtn.onclick = async () => {
    tgBtn.disabled = true;
    try { await call("/api/telegram/test", "POST"); toast("Test message sent. Check Telegram."); }
    catch (e) { toast(e.message, true); }
    finally { tgBtn.disabled = false; }
  };
  resumeBtn.onclick = async () => {
    try { await call("/api/resume", "POST"); toast("Halt cleared. Start the bots you want from the Dashboard."); }
    catch (e) { toast(e.message, true); }
    syncHeader(); fire();
  };

  // ---- kill switch confirmation dialog
  const dlg = document.createElement("dialog");
  dlg.className = "kill-dlg";
  dlg.innerHTML = `<form method="dialog">
      <h2>⚠ Activate the kill switch?</h2>
      <p class="kill-summary muted">Checking bots and positions…</p>
      <ul>
        <li><b>All bots are stopped.</b> They stay stopped until you start them again.</li>
        <li><b>Every position opened by a bot is closed now, at market price.</b> Manual trades are not touched.</li>
        <li>Trading is <b>halted</b> until you press <b>Resume</b>.</li>
      </ul>
      <p class="neg"><b>Closing positions cannot be undone.</b></p>
      <div class="kill-actions">
        <button value="cancel" class="kill-cancel" autofocus>Cancel</button>
        <button value="ok" class="danger kill-ok">Yes, stop all bots and close positions</button>
      </div></form>`;
  document.body.append(dlg);
  killBtn.onclick = async () => {
    const sum = dlg.querySelector(".kill-summary");
    sum.textContent = "Checking bots and positions…";
    dlg.returnValue = "";
    dlg.showModal();
    dlg.querySelector(".kill-cancel").focus();
    try {
      const [bots, pos] = await Promise.all([call("/api/bots"), call("/api/positions")]);
      const magics = new Set(bots.map(b => b.magic));
      const mine = pos.filter(p => magics.has(p.magic));
      const pl = mine.reduce((s, p) => s + (p.profit || 0), 0);
      sum.textContent = `${bots.filter(b => b.enabled).length} running bot(s) will be stopped and ${mine.length} open position(s) closed`
        + (mine.length ? ` (current floating P/L ${pl >= 0 ? "+" : ""}${pl.toFixed(2)}).` : ".");
    } catch (e) { sum.textContent = "Could not load bots and positions: " + e.message; }
  };
  dlg.addEventListener("close", async () => {
    if (dlg.returnValue !== "ok") return;
    killBtn.disabled = true;
    try { const r = await call("/api/kill", "POST"); toast(`Kill switch done: all bots stopped, ${r.closed} position(s) closed.`); }
    catch (e) { toast("Kill switch failed: " + e.message, true); }
    finally { killBtn.disabled = false; }
    syncHeader(); fire();
  });

  if (ME && ME.status === "active") {
    syncHeader();
    setInterval(syncHeader, 5000);
  }
})();

// ---------------------------------------------------------------- expand / collapse each section
// Every <section> in <main> whose first element is an <h2> gets a ▾ button; clicking it (or a blank part of the
// header) folds the section down to its header. The choice is remembered per page in this browser.
(() => {
  const KEY = "collapsed:" + location.pathname;
  let saved;
  try { saved = new Set(JSON.parse(localStorage.getItem(KEY) || "[]")); } catch { saved = new Set(); }
  const save = () => localStorage.setItem(KEY, JSON.stringify([...saved]));

  function setup(sec) {
    const h = sec.firstElementChild;
    if (!sec.id || !h || h.tagName !== "H2" || sec.dataset.fold) return;
    sec.dataset.fold = "1";
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "fold-btn";
    btn.setAttribute("aria-controls", sec.id);
    h.prepend(btn);
    const set = (folded, remember = true) => {
      sec.classList.toggle("fb-collapsed", folded);
      btn.setAttribute("aria-expanded", String(!folded));
      btn.title = folded ? "Expand this section" : "Collapse this section";
      btn.setAttribute("aria-label", btn.title);
      if (remember) { folded ? saved.add(sec.id) : saved.delete(sec.id); save(); }
      if (!folded) window.dispatchEvent(new Event("resize"));     // charts inside re-measure their width
    };
    sec._fold = set;
    btn.addEventListener("click", e => { e.stopPropagation(); set(!sec.classList.contains("fb-collapsed")); });
    h.addEventListener("click", e => {
      if (e.target.closest("button, a, input, select, textarea, label, summary, [role=group]")) return;
      if (String(getSelection?.() || "")) return;                // selecting text, not toggling
      set(!sec.classList.contains("fb-collapsed"));
    });
    set(saved.has(sec.id) && location.hash !== "#" + sec.id, false);
  }

  window.fbExpandSection = sec => { if (sec?._fold && sec.classList.contains("fb-collapsed")) sec._fold(false); };
  // anything the page scrolls to (e.g. "Edit bot" jumping to the form) opens its section first
  const scrollTo = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function (...a) {
    window.fbExpandSection(this.closest?.("section.fb-collapsed"));
    return scrollTo.apply(this, a);
  };
  const run = () => document.querySelectorAll("main section").forEach(setup);
  document.readyState === "loading" ? document.addEventListener("DOMContentLoaded", run) : run();
})();
