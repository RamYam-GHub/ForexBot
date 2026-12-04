/* Login and registration pages (no session yet, so no CSRF token: the server checks the Origin instead). */
(() => {
  const $ = s => document.querySelector(s);
  const form = $("form");
  const msg = $("#msg");
  const show = (text, kind = "bad") => { msg.hidden = !text; msg.className = "msg-box " + kind; msg.textContent = text; };

  document.querySelectorAll(".pw-wrap button").forEach(b => b.onclick = () => {
    const i = b.previousElementSibling;
    i.type = i.type === "password" ? "text" : "password";
    b.textContent = i.type === "password" ? "Show" : "Hide";
  });

  // only same-site paths are allowed after login (no open redirect)
  const next = (() => {
    const n = new URLSearchParams(location.search).get("next") || "/";
    return /^\/(?!\/)[^\s\\]*$/.test(n) ? n : "/";
  })();

  const pw = $("#password"), rules = $("#pwRules");
  const checks = [[/.{8,}/, "At least 8 characters"], [/[A-Za-z]/, "A letter"], [/\d/, "A number"]];
  if (rules) {
    rules.replaceChildren(...checks.map(([, t]) => Object.assign(document.createElement("li"), { textContent: t })));
    pw.addEventListener("input", () => checks.forEach(([re], i) => rules.children[i].classList.toggle("ok", re.test(pw.value))));
  }

  form.onsubmit = async e => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(form));
    const register = form.dataset.mode === "register";
    if (register && d.password !== d.confirm) return show("The two passwords don't match.");
    delete d.confirm;
    const btn = form.querySelector("button.primary");
    btn.disabled = true; show("");
    try {
      const r = await fetch(register ? "/auth/register" : "/auth/login",
        { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(d) });
      const body = await r.json().catch(() => ({}));
      if (!r.ok) throw new Error(typeof body.detail === "string" ? body.detail : "Please check the form and try again.");
      if (register) {
        form.reset(); form.hidden = true;
        show(body.message, "ok");
        $("#after").hidden = false;
      } else {
        location.href = next;
      }
    } catch (err) { show(err.message); }
    finally { btn.disabled = false; }
  };
})();
