/* DataTable: per-column filters (Filter button), sorting, pagination and column show/hide for plain tables.
 *
 *   <div class="scroll"><table id="bots" data-dt="bots" data-page-size="10"></table></div>
 *
 * The page keeps rendering rows as before (first <tr> = header, the rest = data rows). A MutationObserver
 * re-applies the user's view after every re-render (the dashboard refreshes every 3 s), so sorting,
 * filters, page and hidden columns survive refreshes. State is remembered per table (localStorage).
 * Filters: text = contains (case-insensitive); numbers support >, <, >=, <=, = (e.g. ">0", "<=-10").
 * Sort values: a cell's data-sort attribute if present, else a number, else a date, else text.
 * Group by: pick a column to group rows under collapsible headers with counts and totals of the columns
 * listed in the table's data-dt-sum attribute (e.g. data-dt-sum="Lots,Profit"); data-dt-group sets a default.
 * Totals: a "Total" row at the bottom counts the rows that match the filters (all pages, not just the one shown)
 * and adds up the data-dt-sum columns over them.
 * The Filter button shows/hides the filter row. The Columns button hides/shows columns (it turns
 * yellow when the table is wider than the screen).
 */
(() => {
  const PAGE_SIZES = [10, 25, 50, 100, 0];   // 0 = all
  const tables = new Map();

  const load = key => { try { return JSON.parse(localStorage.getItem("dt:" + key)) || {}; } catch { return {}; } };
  const h = (tag, attrs = {}, ...kids) => {
    const e = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs)) {
      if (v === null || v === undefined) continue;
      k.startsWith("on") ? e.addEventListener(k.slice(2), v) : e.setAttribute(k, v);
    }
    for (const k of kids) e.append(k instanceof Node ? k : String(k ?? ""));
    return e;
  };

  function num(text) {
    const t = String(text).replace(/[\s,%$€£₹]|USD|pips?|lots?/gi, "").replace(/^\+/, "").replace(/[–—]/g, "");
    return t !== "" && /^-?\d*\.?\d+(e-?\d+)?$/i.test(t) ? Number(t) : null;
  }
  function sortValue(cell) {
    if (!cell) return { t: 2, v: "" };
    if (cell.dataset.sort !== undefined) {
      const n = Number(cell.dataset.sort);
      return isNaN(n) ? { t: 2, v: cell.dataset.sort.toLowerCase() } : { t: 0, v: n };
    }
    const text = cell.textContent.trim();
    const dmy = typeof parseDMY === "function" ? parseDMY(text) : NaN;   // DD-MM-YYYY [HH:MM] (site format)
    if (!isNaN(dmy)) return { t: 1, v: dmy };
    const n = num(text);
    if (n !== null) return { t: 0, v: n };
    if (/\d/.test(text) && /[:\/-]/.test(text) && text.length >= 8) {
      const d = Date.parse(text.replace(/,/g, ""));
      if (!isNaN(d)) return { t: 1, v: d };
    }
    return { t: 2, v: text.toLowerCase() };
  }
  function matches(cell, f) {
    if (!f) return true;
    const text = (cell?.textContent || "").trim();
    const m = f.match(/^\s*(>=|<=|>|<|=)\s*(-?[\d.]+)\s*$/);
    if (m) {
      const n = cell?.dataset.sort !== undefined && !isNaN(Number(cell.dataset.sort)) ? Number(cell.dataset.sort) : num(text);
      if (n === null) return false;
      const x = Number(m[2]);
      return { ">": n > x, "<": n < x, ">=": n >= x, "<=": n <= x, "=": n === x }[m[1]];
    }
    return text.toLowerCase().includes(f.toLowerCase());
  }

  const signed = l => /profit|p\/l|pips|net|comm|swap/i.test(l);
  /** Sum of column i over rows, formatted like its cells (decimals, thousands separators, +/− for P&L columns). */
  function sumCell(rows, i, label) {
    const v = rows.reduce((a, r) => a + (num(r.children[i]?.textContent) || 0), 0);
    const dec = Math.min(5, Math.max(0, ...rows.map(r => ((r.children[i]?.textContent || "").split(".")[1] || "").replace(/\D/g, "").length)));
    const txt = v.toLocaleString(undefined, { minimumFractionDigits: dec, maximumFractionDigits: dec });
    return { v, text: (v > 0 && signed(label) ? "+" : "") + txt, cls: signed(label) ? (v > 0 ? "pos" : v < 0 ? "neg" : "") : "" };
  }

  function enhance(table) {
    if (tables.has(table)) return tables.get(table);
    const key = table.dataset.dt || table.id;
    const saved = load(key);
    const S = {
      key, table, page: 0, applying: false, focusCol: null, caret: 0,
      size: saved.size ?? Number(table.dataset.pageSize || 25),
      sort: saved.sort || null,                // {col: header label, dir: 1|-1}
      hidden: new Set(saved.hidden || []),     // header labels
      filters: {}, showFilters: !!saved.showFilters,
      groupBy: saved.groupBy !== undefined ? saved.groupBy : (table.dataset.dtGroup || ""),
      collapsed: new Set(saved.collapsed || []),
    };
    const save = () => localStorage.setItem("dt:" + key, JSON.stringify({ size: S.size, sort: S.sort, hidden: [...S.hidden],
                                                                         showFilters: S.showFilters, groupBy: S.groupBy,
                                                                         collapsed: [...S.collapsed] }));
    const sums = (table.dataset.dtSum || "").split(",").map(x => x.trim()).filter(Boolean);
    const scroller = table.closest(".scroll") || table.parentElement;

    // ---- toolbar (above) and pager (below)
    const filterBtn = h("button", { type: "button", class: "sm dt-filterbtn", "aria-pressed": "false",
                                    title: "Show or hide a filter box under each column" }, "Filter");
    const colBtn = h("button", { type: "button", class: "sm dt-colbtn", "aria-haspopup": "true", "aria-expanded": "false",
                                 title: "Show or hide columns" }, "Columns ▾");
    const colMenu = h("div", { class: "dt-colmenu", hidden: "" });
    const clearBtn = h("button", { type: "button", class: "sm dt-clear", hidden: "" }, "Clear filters");
    const info = h("span", { class: "dt-info muted" });
    const groupSel = h("select", { class: "dt-group", "aria-label": "Group rows by", title: "Group rows by a column" });
    groupSel.onchange = () => { S.groupBy = groupSel.value; S.page = 0; save(); apply(); };
    const tools = h("div", { class: "dt-tools" }, filterBtn, clearBtn, groupSel, h("span", { class: "dt-spacer" }), info,
                    h("span", { class: "dt-colwrap" }, colBtn, colMenu));
    const sizeSel = h("select", { class: "dt-size", "aria-label": "Rows per page" },
      ...PAGE_SIZES.map(n => h("option", { value: n }, n ? `${n} / page` : "All rows")));
    sizeSel.value = String(S.size);
    const pager = h("div", { class: "dt-pager" });
    const foot = h("div", { class: "dt-foot" }, sizeSel, pager);
    scroller.before(tools);
    scroller.after(foot);

    filterBtn.onclick = () => {
      S.showFilters = !S.showFilters;
      if (!S.showFilters) S.focusCol = null;
      save(); apply();
      if (S.showFilters) table.querySelector("tr.dt-filters input")?.focus();
    };
    clearBtn.onclick = () => { S.filters = {}; S.page = 0; apply(); };
    sizeSel.onchange = () => { S.size = Number(sizeSel.value); S.page = 0; save(); apply(); };
    colBtn.onclick = e => {
      e.stopPropagation();
      colMenu.hidden = !colMenu.hidden;
      colBtn.setAttribute("aria-expanded", String(!colMenu.hidden));
      if (!colMenu.hidden) {   // open towards the side with room
        const r = colBtn.getBoundingClientRect();
        colMenu.style.left = r.right < colMenu.offsetWidth + 8 ? "0" : "auto";
        colMenu.style.right = r.right < colMenu.offsetWidth + 8 ? "auto" : "0";
      }
    };
    document.addEventListener("click", e => { if (!colMenu.hidden && !colMenu.contains(e.target)) { colMenu.hidden = true; colBtn.setAttribute("aria-expanded", "false"); } });

    // ---- header click = sort (delegated, headers are re-created on every render)
    table.addEventListener("click", e => {
      const th = e.target.closest("tr:first-child > th");
      if (!th || !table.contains(th) || th.dataset.dtNosort !== undefined) return;
      const label = th.dataset.dtLabel;
      if (!label) return;
      S.sort = !S.sort || S.sort.col !== label ? { col: label, dir: 1 } : S.sort.dir === 1 ? { col: label, dir: -1 } : null;
      S.page = 0; save(); apply();
    });

    const obs = new MutationObserver(() => { if (!S.applying) queueMicrotask(apply); });
    obs.observe(table, { childList: true });
    new ResizeObserver(() => updateColBtn()).observe(scroller);

    function headerCells() {
      const hr = table.querySelector("tr");
      return hr ? [...hr.children].filter(c => c.tagName === "TH") : [];
    }

    function apply() {
      if (S.applying) return;
      S.applying = true;
      try { render(); } finally { obs.takeRecords(); S.applying = false; }
    }

    function render() {
      const ths = headerCells();
      const rows = [...table.querySelectorAll(":scope > tr, :scope > tbody > tr")];
      if (!ths.length) { tools.hidden = foot.hidden = true; return; }
      const labels = ths.map((th, i) => (th.dataset.dtLabel = th.dataset.dtLabel || th.textContent.replace(/[▴▾↕]/g, "").trim() || `#${i + 1}`));
      const blank = ths.map(th => !th.textContent.replace(/[▴▾↕]/g, "").trim());   // action columns: no sort / filter
      const headRow = ths[0].parentElement;
      // data rows: skip the header, our filter row, and placeholder rows ("No open positions" with colspan)
      table.querySelectorAll("tr.dt-grouprow, tr.dt-total").forEach(r => r.remove());
      let data = rows.filter(r => r !== headRow && !r.classList.contains("dt-filters") && !r.classList.contains("dt-grouprow")
                                  && !r.classList.contains("dt-total") && !r.classList.contains("dt-none"));
      const placeholders = data.filter(r => r.children.length === 1 && Number(r.children[0].colSpan) > 1);
      data = data.filter(r => !placeholders.includes(r));
      data.forEach((r, i) => { if (r.dataset.dtIdx === undefined) r.dataset.dtIdx = i; });

      // header decorations
      ths.forEach((th, i) => {
        th.classList.toggle("dt-sortable", !blank[i]);
        th.querySelector(".dt-arrow")?.remove();
        if (blank[i]) { th.dataset.dtNosort = ""; return; }
        const on = S.sort?.col === labels[i];
        th.setAttribute("aria-sort", on ? (S.sort.dir === 1 ? "ascending" : "descending") : "none");
        th.append(h("span", { class: "dt-arrow" + (on ? " on" : "") }, on ? (S.sort.dir === 1 ? " ▴" : " ▾") : " ↕"));
      });

      // filter row (re-inserted after each render; keeps values and focus)
      let fr = table.querySelector("tr.dt-filters");
      if (!fr) {
        fr = h("tr", { class: "dt-filters" });
        headRow.after(fr);
      }
      fr.replaceChildren(...ths.map((th, i) => {
        const td = h("td", {});
        if (!blank[i]) {
          const inp = h("input", { type: "text", placeholder: "filter", "aria-label": `Filter ${labels[i]}`, value: S.filters[labels[i]] || "" });
          inp.addEventListener("input", () => { S.filters[labels[i]] = inp.value; S.caret = inp.selectionStart; S.page = 0; apply(); });
          inp.addEventListener("focus", () => { S.focusCol = labels[i]; });
          inp.addEventListener("blur", () => setTimeout(() => { if (inp.isConnected && document.activeElement !== inp) S.focusCol = null; }, 0));
          td.append(inp);
        }
        return td;
      }));
      if (S.focusCol) {
        const i = labels.indexOf(S.focusCol), inp = fr.children[i]?.querySelector("input");
        if (inp && document.activeElement !== inp) { inp.focus(); const c = Math.min(S.caret ?? inp.value.length, inp.value.length); inp.setSelectionRange(c, c); }
      }

      // column filters
      const q = "";
      const active = Object.entries(S.filters).filter(([, v]) => v && v.trim());
      let view = data.filter(r => {
        if (q && !r.textContent.toLowerCase().includes(q)) return false;
        return active.every(([lab, f]) => matches(r.children[labels.indexOf(lab)], f.trim()));
      });
      // sort (stable; unsorted = original order)
      const si = S.sort ? labels.indexOf(S.sort.col) : -1;
      if (S.sort && si < 0) S.sort = null;
      view.sort((a, b) => {
        if (si >= 0) {
          const x = sortValue(a.children[si]), y = sortValue(b.children[si]);
          const c = x.t !== y.t ? x.t - y.t : x.v < y.v ? -1 : x.v > y.v ? 1 : 0;
          if (c) return c * S.sort.dir;
        }
        return a.dataset.dtIdx - b.dataset.dtIdx;
      });

      // grouping (pagination is off while grouped: groups are usually small and must stay whole)
      const gi = S.groupBy ? labels.indexOf(S.groupBy) : -1;
      if (S.groupBy && gi < 0 && ths.length) S.groupBy = "";
      groupSel.replaceChildren(h("option", { value: "" }, "No grouping"),
        ...labels.map((l, i) => blank[i] ? "" : h("option", { value: l }, "Group by " + l)));
      groupSel.value = gi >= 0 ? S.groupBy : "";
      groupSel.classList.toggle("on", gi >= 0);
      if (gi >= 0) {
        const groups = new Map();
        view.forEach(r => {
          const k = (r.children[gi]?.textContent || "").trim() || "(empty)";
          if (!groups.has(k)) groups.set(k, []);
          groups.get(k).push(r);
        });
        const frag = document.createDocumentFragment();
        const visible = new Set();
        const sumIdx = sums.map(l => [l, labels.indexOf(l)]).filter(([, i]) => i >= 0);
        for (const [k, rs] of [...groups.entries()].sort((a, b) => a[0].localeCompare(b[0]))) {
          const closed = S.collapsed.has(k);
          const totals = sumIdx.map(([l, i]) => {
            const t = sumCell(rs, i, l);
            return h("span", { class: "dt-gsum" }, l + " ", h("b", { class: t.cls }, t.text));
          });
          const hdr = h("tr", { class: "dt-grouprow" + (closed ? " closed" : ""), tabindex: "0", role: "button", "aria-expanded": String(!closed),
                                onclick: () => { closed ? S.collapsed.delete(k) : S.collapsed.add(k); save(); apply(); },
                                onkeydown: e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); e.currentTarget.click(); } } },
            h("td", { colspan: ths.length }, h("span", { class: "dt-caret" }, closed ? "▸" : "▾"), h("b", {}, k),
              h("span", { class: "dt-gcount" }, `${rs.length} ${rs.length === 1 ? "row" : "rows"}`), ...totals));
          frag.append(hdr);
          rs.forEach(r => { frag.append(r); if (!closed) visible.add(r); });
        }
        data.filter(r => !view.includes(r)).forEach(r => frag.append(r));
        placeholders.forEach(r => frag.append(r));
        (headRow.parentElement === table ? table : headRow.parentElement).append(frag);
        data.forEach(r => { r.hidden = !visible.has(r); });
        placeholders.forEach(r => { r.hidden = data.length > 0; });
        fr.hidden = data.length === 0 || !S.showFilters;
        table.querySelector("tr.dt-none")?.remove();
        finish(ths, labels, blank, data, view, q, active, 1, 0, view.length || 1, true);
        return;
      }

      // pagination
      const size = S.size || view.length || 1;
      const pages = Math.max(1, Math.ceil(view.length / size));
      S.page = Math.min(S.page, pages - 1);
      const from = S.page * size, shown = new Set(view.slice(from, from + size));
      const frag = document.createDocumentFragment();
      view.forEach(r => frag.append(r));
      data.filter(r => !view.includes(r)).forEach(r => frag.append(r));
      placeholders.forEach(r => frag.append(r));
      (headRow.parentElement === table ? table : headRow.parentElement).append(frag);
      data.forEach(r => { r.hidden = !shown.has(r); });
      placeholders.forEach(r => { r.hidden = data.length > 0; });
      fr.hidden = data.length === 0 || !S.showFilters;
      if (data.length && !view.length) {
        const nr = h("tr", { class: "dt-none" }, h("td", { colspan: ths.length, class: "muted" }, "No rows match the filters."));
        table.querySelector("tr.dt-none")?.remove();
        fr.after(nr);
      } else table.querySelector("tr.dt-none")?.remove();

      finish(ths, labels, blank, data, view, q, active, pages, from, size, false);
    }

    function totalRow(ths, labels, blank, data, view) {
      if (!data.length || !view.length) return;
      const first = blank.findIndex(b => !b);
      const cells = ths.map((th, i) => {
        if (i === first) return h("td", {}, h("b", {}, "Total"), h("span", { class: "dt-tcount" }, ` ${view.length} ${view.length === 1 ? "row" : "rows"}`));
        if (!sums.includes(labels[i])) return h("td", {});
        const t = sumCell(view, i, labels[i]);
        return h("td", { class: "num" }, h("b", { class: t.cls }, t.text));
      });
      const tr = h("tr", { class: "dt-total", title: view.length === data.length ? "Totals of all rows"
                                                                          : "Totals of the rows that match the filters (all pages)" }, ...cells);
      (ths[0].parentElement.parentElement === table ? table : ths[0].parentElement.parentElement).append(tr);
    }

    function finish(ths, labels, blank, data, view, q, active, pages, from, size, grouped) {
      totalRow(ths, labels, blank, data, view);
      // hidden columns
      const hid = labels.map(l => S.hidden.has(l));
      for (const r of table.querySelectorAll("tr")) {
        if (r.children.length !== ths.length) continue;   // colspan rows
        [...r.children].forEach((c, i) => c.classList.toggle("dt-hide", hid[i]));
      }

      // toolbar / pager
      const filtering = q || active.length;
      clearBtn.hidden = !filtering;
      filterBtn.classList.toggle("on", S.showFilters);
      filterBtn.setAttribute("aria-pressed", String(S.showFilters));
      filterBtn.textContent = active.length ? `Filter (${active.length})` : "Filter";
      info.textContent = data.length
        ? (view.length === data.length ? `${data.length} rows` : `${view.length} of ${data.length} rows`)
          + (pages > 1 ? ` · ${from + 1}–${Math.min(from + size, view.length)}` : "") + (grouped ? " · grouped" : "")
        : "";
      tools.hidden = data.length === 0 && !filtering && !S.hidden.size;
      foot.hidden = grouped || (data.length <= Math.min(...PAGE_SIZES.filter(Boolean)) && pages === 1);
      pager.replaceChildren(
        h("button", { type: "button", class: "sm", disabled: S.page === 0 ? "" : null, onclick: () => { S.page = 0; apply(); }, "aria-label": "First page" }, "«"),
        h("button", { type: "button", class: "sm", disabled: S.page === 0 ? "" : null, onclick: () => { S.page--; apply(); }, "aria-label": "Previous page" }, "‹"),
        h("span", { class: "dt-page" }, `Page ${S.page + 1} of ${pages}`),
        h("button", { type: "button", class: "sm", disabled: S.page >= pages - 1 ? "" : null, onclick: () => { S.page++; apply(); }, "aria-label": "Next page" }, "›"),
        h("button", { type: "button", class: "sm", disabled: S.page >= pages - 1 ? "" : null, onclick: () => { S.page = pages - 1; apply(); }, "aria-label": "Last page" }, "»"));

      // column menu
      colMenu.replaceChildren(h("div", { class: "dt-colhead" }, "Show columns"),
        ...labels.map((l, i) => {
          if (blank[i]) return "";
          const cb = h("input", { type: "checkbox" });
          cb.checked = !S.hidden.has(l);
          cb.onchange = () => { cb.checked ? S.hidden.delete(l) : S.hidden.add(l); save(); apply(); };
          return h("label", { class: "dt-colopt" }, cb, l);
        }),
        h("button", { type: "button", class: "sm", onclick: () => { S.hidden.clear(); save(); apply(); } }, "Show all"));
      updateColBtn();
    }

    function updateColBtn() {
      const overflow = scroller.scrollWidth > scroller.clientWidth + 2;
      colBtn.parentElement.hidden = false;
      colBtn.textContent = S.hidden.size ? `Columns (${S.hidden.size} hidden) ▾` : "Columns ▾";
      colBtn.classList.toggle("warn", overflow && !S.hidden.size);
      colBtn.title = overflow ? "The table is wider than the screen: hide columns you don't need" : "Show or hide columns";
    }

    tables.set(table, { apply, state: S });
    apply();
    return tables.get(table);
  }

  function auto() { document.querySelectorAll("table[data-dt]").forEach(enhance); }
  window.DataTable = { enhance, auto };
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", auto); else auto();
})();
