/* Symbol picker for every Symbol input box: a dropdown of known symbols (defaults + ones you added + ones your
 * bots use) that still accepts typing any other symbol. A newly typed symbol is checked against MT5 (via
 * /api/quote) and, if it exists, added to the list for next time (stored in this browser). */
(() => {
  const DEFAULTS = ["XAUUSD", "EURUSD", "CL-OIL", "BTCUSD", "NG-Cr"];
  const KEY = "symbols.added";
  let fromBots = [];
  const added = () => { try { return JSON.parse(localStorage.getItem(KEY)) || []; } catch { return []; } };
  const norm = s => String(s || "").trim();

  function all() {
    const seen = new Map();
    for (const s of [...DEFAULTS, ...added(), ...fromBots]) {
      const k = norm(s).toUpperCase();
      if (k && !seen.has(k)) seen.set(k, norm(s));
    }
    return [...seen.values()];
  }

  const dl = document.createElement("datalist");
  dl.id = "symbolList";
  document.body.append(dl);
  function render() {
    const mine = new Set(added().map(s => s.toUpperCase()));
    dl.replaceChildren(...all().map(s => {
      const o = document.createElement("option");
      o.value = s;
      o.label = DEFAULTS.includes(s) ? "default" : mine.has(s.toUpperCase()) ? "added by you" : "used by a bot";
      return o;
    }));
  }

  function add(sym) {
    sym = norm(sym);
    if (!sym || all().some(s => s.toUpperCase() === sym.toUpperCase())) return false;
    localStorage.setItem(KEY, JSON.stringify([...added(), sym]));
    render();
    return true;
  }
  function remove(sym) {
    localStorage.setItem(KEY, JSON.stringify(added().filter(s => s.toUpperCase() !== norm(sym).toUpperCase())));
    render();
  }

  async function quote(sym) {
    const r = await fetch("/api/quote/" + encodeURIComponent(sym), { headers: { "X-API-Key": localStorage.getItem("apiKey") || "" } });
    const b = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(b.detail || `HTTP ${r.status}`);
    return b;
  }

  function attach(input) {
    if (input.dataset.symbolPicker) return;
    input.dataset.symbolPicker = "1";
    input.setAttribute("list", "symbolList");
    input.setAttribute("autocomplete", "off");
    input.setAttribute("spellcheck", "false");
    if (!input.placeholder) input.placeholder = "Pick or type a symbol";
    input.title = "Pick from the list or type any MT5 symbol (e.g. GBPUSD, US30). New symbols are checked in MT5 and added to the list.";
    const hint = document.createElement("span");
    hint.className = "sym-hint";
    input.after(hint);
    // show the whole list on click/focus even when the box already holds a symbol
    let keep = "";
    input.addEventListener("mousedown", () => {
      if (document.activeElement !== input && input.value) { keep = input.value; input.value = ""; }
    });
    input.addEventListener("blur", () => { if (!input.value && keep) input.value = keep; keep = ""; });
    input.addEventListener("input", () => { keep = ""; hint.textContent = ""; hint.className = "sym-hint"; });
    input.addEventListener("change", async () => {
      const sym = norm(input.value);
      if (!sym || all().some(s => s.toUpperCase() === sym.toUpperCase())) {
        hint.textContent = ""; return;
      }
      hint.className = "sym-hint"; hint.textContent = "checking…";
      try {
        const q = await quote(sym);
        add(sym);
        hint.className = "sym-hint ok";
        hint.textContent = q.bid > 0 ? `✓ added · bid ${q.bid} · spread ${q.spread_pips} pips`
                                     : "✓ added (no live price yet: market closed or just added to Market Watch)";
      } catch (e) {
        hint.className = "sym-hint bad";
        hint.textContent = "Not found in MT5. Use the exact Market Watch name";
      }
    });
  }

  async function loadBotSymbols() {
    try {
      const r = await fetch("/api/bots", { headers: { "X-API-Key": localStorage.getItem("apiKey") || "" } });
      if (r.ok) { fromBots = (await r.json()).map(b => b.symbol); render(); }
    } catch {}
  }

  function scan() { document.querySelectorAll('input[name="symbol"], input#symbol').forEach(attach); }

  render();
  scan();
  loadBotSymbols();
  window.Symbols = { all, add, remove, scan, defaults: DEFAULTS };
})();
