"use strict";
// DevPilot console. All untrusted values are rendered with textContent (never innerHTML).
const $ = (id) => document.getElementById(id);
const CAPS = ["fast_classification", "repository_reasoning", "planning", "code_generation",
  "failure_diagnosis", "independent_review"];
const TABS = ["creds", "routing", "team", "account", "help"];
let me = null, orgId = null, catalog = null;

function token() { return sessionStorage.getItem("devpilot_token"); }

async function api(method, path, body, auth = true) {
  const headers = { "content-type": "application/json" };
  if (auth && token()) headers.authorization = "Bearer " + token();
  const r = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (r.status === 204) return null;
  const data = await r.json().catch(() => ({}));
  if (!r.ok) {
    const d = data.detail;
    throw new Error(typeof d === "string" ? d : (Array.isArray(d) ? d.map((e) => e.msg).join("; ") : r.statusText));
  }
  return data;
}

// ---------------------------------------------------------------- DOM helpers
function toast(msg, isError) {
  const t = $("toast");
  t.textContent = msg; t.className = "toast" + (isError ? " err" : ""); t.hidden = false;
  t.setAttribute("role", isError ? "alert" : "status");
  clearTimeout(toast._h); toast._h = setTimeout(() => (t.hidden = true), isError ? 7000 : 4000);
}

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined && text !== null) e.textContent = String(text);
  if (cls) e.className = cls;
  return e;
}
function row(cells) {
  const tr = document.createElement("tr");
  for (const c of cells) { const td = document.createElement("td"); if (c instanceof Node) td.appendChild(c); else td.textContent = c ?? ""; tr.appendChild(td); }
  return tr;
}
function messageRow(tbody, cols, text, cls = "empty") {
  const td = el("td", text, cls); td.colSpan = cols;
  const tr = document.createElement("tr"); tr.appendChild(td); tbody.replaceChildren(tr);
}
function loadingRow(tbody, cols) { messageRow(tbody, cols, "Loading…", "empty loading"); }
function badge(text, tone = "", dot = true) { return el("span", text, `badge ${tone}${dot ? " dot" : ""}`); }
function roleBadge(r) { return el("span", r, `badge role role-${r}`); }
function actions(...items) { const s = el("span", null, "actions"); s.append(...items.filter(Boolean)); return s; }
function fmtDate(s) { return new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }); }

function guard(fn) { return async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } }; }

// A button that shows a spinner and can't be double-clicked while its action runs.
function btn(text, onClick, cls = "btn small secondary") {
  const b = el("button", text, cls); b.type = "button";
  b.onclick = async () => { setBusy(b, true); try { await guard(onClick)(); } finally { setBusy(b, false); } };
  return b;
}
function setBusy(b, on) { if (!b) return; b.disabled = on; b.classList.toggle("busy", on); b.setAttribute("aria-busy", String(on)); }

// Wrap a form submit handler: prevent default, show busy state on the submit button, report errors.
function onSubmit(form, fn) {
  form.onsubmit = async (ev) => {
    ev.preventDefault();
    const b = ev.submitter || form.querySelector("[type=submit]");
    setBusy(b, true);
    try { await guard(fn)(ev); } finally { setBusy(b, false); }
  };
}

// Promise-based confirm using a native <dialog> (no inline script, works under the CSP).
function ask(message, okLabel = "Confirm") {
  const d = $("confirm");
  $("confirm-msg").textContent = message; $("confirm-ok").textContent = okLabel;
  d.returnValue = "";
  d.showModal();
  return new Promise((resolve) => { d.onclose = () => resolve(d.returnValue === "ok"); });
}

function showSecret(id, label, value) {
  const box = $(id);
  const code = el("code", value, "secret-value");
  const copy = el("button", "Copy", "btn small secondary"); copy.type = "button";
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(value); copy.textContent = "Copied ✓"; setTimeout(() => (copy.textContent = "Copy"), 2000); }
    catch { const r = document.createRange(); r.selectNodeContents(code); const s = getSelection(); s.removeAllRanges(); s.addRange(r); toast("Selected — press Ctrl+C to copy"); }
  };
  const line = el("div", null, "secret-line"); line.append(code, copy);
  box.replaceChildren(el("div", label, "secret-label"), line); box.hidden = false;
}

function role() { return me.organizations.find((o) => o.organization_id === orgId)?.role; }
function isAdmin() { return ["admin", "owner"].includes(role()); }

// ---------------------------------------------------------------- tabs
const tabButtons = () => document.querySelectorAll("#sidebar [role=tab]");
function selectTab(name, focus = false) {
  if (!TABS.includes(name)) name = "creds";
  for (const b of tabButtons()) {
    const on = b.dataset.tab === name;
    b.classList.toggle("active", on); b.setAttribute("aria-selected", String(on)); b.tabIndex = on ? 0 : -1;
    if (on && focus) b.focus();
  }
  for (const p of document.querySelectorAll(".panel")) p.hidden = p.id !== "tab-" + name;
  $("tab-help").classList.remove("pre-login");
  if (location.hash !== "#" + name) history.replaceState(null, "", "#" + name);
}
for (const b of tabButtons()) {
  b.onclick = () => selectTab(b.dataset.tab);
  b.onkeydown = (ev) => {
    const i = TABS.indexOf(b.dataset.tab);
    const step = { ArrowDown: 1, ArrowRight: 1, ArrowUp: -1, ArrowLeft: -1 }[ev.key];
    if (step) { ev.preventDefault(); selectTab(TABS[(i + step + TABS.length) % TABS.length], true); }
    else if (ev.key === "Home") { ev.preventDefault(); selectTab(TABS[0], true); }
    else if (ev.key === "End") { ev.preventDefault(); selectTab(TABS[TABS.length - 1], true); }
  };
}
window.addEventListener("hashchange", () => { if (me) selectTab(location.hash.slice(1)); });

// ---------------------------------------------------------------- session
async function start() {
  if (!catalog) { catalog = await api("GET", "/providers", undefined, false); renderCatalog(); }
  if (!token()) {
    me = null;
    document.body.classList.remove("signed-in");
    $("login").hidden = false; $("sidebar").hidden = true; $("session").hidden = true; $("no-org").hidden = true;
    for (const p of document.querySelectorAll(".panel")) p.hidden = true;
    return;
  }
  try { me = await api("GET", "/me"); } catch (e) { sessionStorage.removeItem("devpilot_token"); toast(e.message, true); return start(); }
  document.body.classList.add("signed-in");
  $("login").hidden = true; $("sidebar").hidden = false; $("session").hidden = false;

  $("who").textContent = me.email; $("who").title = me.email;
  $("avatar").textContent = (me.email || "?").charAt(0).toUpperCase();
  const sel = $("org"); sel.replaceChildren();
  for (const o of me.organizations) { const opt = el("option", o.name); opt.value = o.organization_id; sel.appendChild(opt); }
  orgId = orgId && me.organizations.some((o) => o.organization_id === orgId) ? orgId : me.organizations[0]?.organization_id;
  if (orgId) sel.value = orgId;
  sel.disabled = me.organizations.length < 2;
  sel.parentElement.hidden = !orgId;
  selectTab(location.hash.slice(1) || (orgId ? "creds" : "account"));
  await refresh();
}

async function refresh() {
  const r = orgId ? role() : null;
  const rb = $("role"); rb.textContent = r || ""; rb.className = `badge role role-${r}`; rb.hidden = !r;
  $("no-org").hidden = !!orgId;
  if (orgId) {
    const admin = isAdmin();
    $("creds-card").hidden = !admin; $("cred-card").hidden = !admin; $("creds-locked").hidden = admin;
    $("routing-actions").hidden = !admin; $("routing-readonly").hidden = admin;
    $("invite-card").hidden = !admin; $("invite-result").hidden = true;
  }
  await Promise.all([loadTokens(), orgId && loadCreds(), orgId && loadRouting(), orgId && loadTeam()]);
}

// ---------------------------------------------------------------- provider catalog + help
function link(href, text) { const a = el("a", text); a.href = href; a.target = "_blank"; a.rel = "noopener noreferrer"; return a; }
function spec(name) { return catalog.providers.find((p) => p.name === name); }

function renderCatalog() {
  const sel = $("cred-provider"); sel.replaceChildren();
  for (const p of catalog.providers) { const o = el("option", p.label); o.value = p.name; sel.appendChild(o); }
  const dl = $("model-suggestions"); dl.replaceChildren();
  for (const p of catalog.providers) for (const m of p.example_models) { const o = el("option"); o.value = `${p.name}:${m}`; dl.appendChild(o); }
  const hp = $("help-providers"); hp.replaceChildren();
  for (const p of catalog.providers) {
    const key = el("span"); key.append(link(p.key_url, "Get a key"), el("div", p.key_format, "cell-sub"));
    const models = el("span", null, "chips"); models.append(...p.example_models.map((m) => el("code", `${p.name}:${m}`)));
    hp.appendChild(row([el("span", p.label, "cell-title"), el("code", p.name), key, models]));
  }
  const hc = $("help-caps"); hc.replaceChildren();
  for (const [cap, text] of Object.entries(catalog.capabilities)) { const r = row([el("code", cap), text]); r.lastChild.className = "desc"; hc.appendChild(r); }
  updateCredHelp();
}

function updateCredHelp() {
  const p = spec($("cred-provider").value); if (!p) return;
  const base = $("cred-base"); base.replaceChildren();
  const d = el("option", "Default endpoint"); d.value = ""; base.appendChild(d);
  for (const u of p.allowed_base_urls) if (u !== p.default_base_url) { const o = el("option", u); o.value = u; base.appendChild(o); }
  $("cred-base-field").hidden = base.options.length < 2;
  $("cred-key").placeholder = p.key_format ? `Paste key (${p.key_format})` : "Paste key";
  const box = $("cred-help"); box.replaceChildren();
  const l1 = el("div"); l1.append(el("b", p.label + ": "), "create a key at ", link(p.key_url, p.key_url), el("span", ` — ${p.key_format}.`, "muted"));
  const l2 = el("div", `Then route steps to models like ${p.example_models.map((m) => p.name + ":" + m).join(", ")} in Model routing.`, "muted");
  box.append(l1, l2);
  if (p.notes) box.append(el("div", p.notes, "muted"));
}
$("cred-provider").onchange = updateCredHelp;

// ---------------------------------------------------------------- credentials
async function loadCreds() {
  const body = $("creds-body");
  if (!isAdmin()) { body.replaceChildren(); $("creds-alert").hidden = true; return; }
  loadingRow(body, 6);
  const list = await api("GET", `/organizations/${orgId}/credentials`);
  body.replaceChildren();
  if (!list.length) messageRow(body, 6, "No providers are available.");
  const missing = [];
  for (const c of list) {
    const label = spec(c.provider)?.label || c.provider;
    const tone = !c.configured ? "" : c.status === "verified" ? "ok" : c.status === "failed" ? "bad" : "warn";
    const status = badge(c.configured ? c.status : "not set", tone);
    let src;
    if (c.effective_source === "organization") src = badge("your key", "ok", false);
    else if (c.effective_source) src = badge("platform key", "info", false);
    else if (c.required_by_routing) { src = badge("missing", "bad"); missing.push(label); }
    else src = el("span", "—", "muted");
    const act = c.configured ? actions(
      btn("Verify", async () => { await api("POST", `/organizations/${orgId}/credentials/${c.provider}/verify`); toast(`${label} key verified`); await loadCreds(); }),
      btn("Remove", async () => {
        if (!(await ask(`Remove the ${label} key? Tasks routed to ${label} will stop until a key is added again.`, "Remove key"))) return;
        await api("DELETE", `/organizations/${orgId}/credentials/${c.provider}`); toast(`${label} key removed`); await loadCreds();
      }, "btn small danger")) : actions();
    body.appendChild(row([el("span", label, "cell-title"), c.key_hint ? el("code", c.key_hint) : el("span", "—", "muted"), status,
      c.required_by_routing ? "Yes" : el("span", "No", "muted"), src, act]));
  }
  const a = $("creds-alert");
  a.textContent = missing.length ? `Model routing uses ${missing.join(", ")} but no key is configured — tasks will stop. Add a key below or change Model routing.` : "";
  a.hidden = !missing.length;
}

onSubmit($("cred-form"), async () => {
  const provider = $("cred-provider").value;
  const payload = { api_key: $("cred-key").value, verify: $("cred-verify").checked };
  if ($("cred-base").value) payload.base_url = $("cred-base").value;
  try { await api("PUT", `/organizations/${orgId}/credentials/${provider}`, payload); }
  finally { $("cred-key").value = ""; }  // never keep the key in the DOM
  const routed = Object.values((await api("GET", `/organizations/${orgId}/model-routing`)).effective).some((t) => t.startsWith(provider + ":"));
  toast(routed ? `${spec(provider).label} key saved` : `${spec(provider).label} key saved — now choose its models in Model routing`);
  await loadCreds();
});

// ---------------------------------------------------------------- routing
async function loadRouting() {
  const body = $("routing-body");
  loadingRow(body, 3);
  const r = await api("GET", `/organizations/${orgId}/model-routing`);
  body.replaceChildren();
  for (const cap of CAPS) {
    const inp = el("input"); inp.type = "text"; inp.name = cap; inp.placeholder = "Platform default"; inp.value = r.overrides[cap] || "";
    inp.disabled = !isAdmin(); inp.spellcheck = false; inp.autocomplete = "off";
    inp.setAttribute("list", "model-suggestions"); inp.setAttribute("aria-label", `Override for ${cap}`);
    const name = el("div"); name.append(el("code", cap), el("div", catalog?.capabilities[cap] || "", "cell-sub"));
    const used = el("div"); used.append(el("code", r.effective[cap]));
    if (r.overrides[cap]) used.append(el("div", "override", "cell-sub"));
    body.appendChild(row([name, inp, used]));
  }
  const w = $("routing-warnings"); w.replaceChildren(...r.warnings.map((m) => el("li", m))); w.hidden = !r.warnings.length;
}
onSubmit($("routing-form"), async () => {
  const routing = {};
  for (const inp of $("routing-body").querySelectorAll("input")) if (inp.value.trim()) routing[inp.name] = inp.value.trim();
  await api("PUT", `/organizations/${orgId}/model-routing`, { routing }); toast("Routing saved");
  await Promise.all([loadRouting(), loadCreds()]);
});
$("routing-reset").onclick = async () => {
  if (!(await ask("Reset every step to the platform default model?", "Reset routing"))) return;
  const b = $("routing-reset"); setBusy(b, true);
  try {
    await guard(async () => {
      await api("PUT", `/organizations/${orgId}/model-routing`, { routing: null }); toast("Routing reset to defaults");
      await Promise.all([loadRouting(), loadCreds()]);
    })();
  } finally { setBusy(b, false); }
};

// ---------------------------------------------------------------- team
async function loadTeam() {
  const mb = $("members-body");
  loadingRow(mb, 3);
  const members = await api("GET", `/organizations/${orgId}/members`);
  mb.replaceChildren();
  if (!members.length) messageRow(mb, 3, "No members yet.");
  for (const m of members) {
    const self = m.user_id === me.id;
    const who = el("div");
    const title = el("span", m.display_name || m.email, "cell-title"); who.append(title);
    if (self) who.append(badge("you", "info you", false));
    if (m.display_name) who.append(el("div", m.email, "cell-sub"));
    let roleCell = roleBadge(m.role);
    if (isAdmin() && !self) {
      const s = el("select"); s.setAttribute("aria-label", `Role for ${m.email}`);
      for (const r of ["viewer", "member", "admin", "owner"]) s.appendChild(el("option", r));
      s.value = m.role;
      s.onchange = guard(async () => {
        try { await api("PUT", `/organizations/${orgId}/members/${m.user_id}`, { role: s.value }); toast(`${m.email} is now ${s.value}`); }
        finally { await loadTeam(); }
      });
      roleCell = s;
    }
    const act = (isAdmin() || self) ? btn(self ? "Leave" : "Remove", async () => {
      const msg = self ? "Leave this organization? You will lose access until someone invites you again." : `Remove ${m.email} from this organization?`;
      if (!(await ask(msg, self ? "Leave" : "Remove"))) return;
      await api("DELETE", `/organizations/${orgId}/members/${m.user_id}`); toast(self ? "You left the organization" : "Member removed");
      if (self) { orgId = null; return start(); }
      await loadTeam();
    }, "btn small danger") : null;
    mb.appendChild(row([who, roleCell, actions(act)]));
  }
  const ib = $("invites-body");
  if (!isAdmin()) { ib.replaceChildren(); return; }
  loadingRow(ib, 4);
  const invites = await api("GET", `/organizations/${orgId}/invites`);
  ib.replaceChildren();
  if (!invites.length) messageRow(ib, 4, "No invites yet.");
  for (const i of invites) {
    const st = i.accepted_at ? "accepted" : i.revoked_at ? "revoked" : (new Date(i.expires_at) < new Date() ? "expired" : "pending");
    const tone = { accepted: "ok", pending: "warn", revoked: "", expired: "" }[st];
    const act = st === "pending" ? btn("Revoke", async () => {
      if (!(await ask(`Revoke the invite for ${i.email}? The code will stop working.`, "Revoke invite"))) return;
      await api("DELETE", `/organizations/${orgId}/invites/${i.id}`); toast("Invite revoked"); await loadTeam();
    }, "btn small danger") : null;
    ib.appendChild(row([i.email, roleBadge(i.role), badge(st, tone), actions(act)]));
  }
}
onSubmit($("invite-form"), async () => {
  const r = await api("POST", `/organizations/${orgId}/invites`, { email: $("invite-email").value, role: $("invite-role").value });
  showSecret("invite-result", `Invite code for ${r.email} — shown once, expires ${new Date(r.expires_at).toLocaleDateString()}. Send it privately; they redeem it on this console.`, r.code);
  $("invite-email").value = ""; await loadTeam();
});

// ---------------------------------------------------------------- account
async function loadTokens() {
  const tb = $("tokens-body");
  loadingRow(tb, 4);
  const tokens = await api("GET", "/me/tokens");
  tb.replaceChildren();
  if (!tokens.length) messageRow(tb, 4, "No tokens yet.");
  for (const t of tokens) {
    const act = t.revoked_at ? null : btn("Revoke", async () => {
      if (!(await ask(`Revoke token "${t.name}"? Anything using it will stop working.`, "Revoke token"))) return;
      await api("DELETE", `/me/tokens/${t.id}`); toast("Token revoked"); await loadTokens();
    }, "btn small danger");
    tb.appendChild(row([el("span", t.name, "cell-title"), el("span", fmtDate(t.created_at), "muted"),
      t.revoked_at ? badge("revoked") : badge("active", "ok"), actions(act)]));
  }
}
onSubmit($("token-form"), async () => {
  const r = await api("POST", "/me/tokens", { name: $("token-name").value });
  showSecret("token-result", "New token — shown once. Copy it now and store it somewhere safe.", r.token);
  $("token-name").value = ""; await loadTokens();
});

async function acceptInvite(code, name, authed) {
  const r = await api("POST", "/invites/accept", { code, display_name: name || null }, authed);
  if (r.token) sessionStorage.setItem("devpilot_token", r.token);
  orgId = r.organization_id;
  toast(r.token ? "Welcome! Your API token is active in this tab — create a named token under Account to keep one." : "Invite accepted");
  await start();
}
onSubmit($("accept-form"), async () => { const c = $("accept-code"); try { await acceptInvite(c.value.trim(), $("accept-name").value.trim(), false); } finally { c.value = ""; } });
onSubmit($("accept-form-2"), async () => { const c = $("accept-code-2"); try { await acceptInvite(c.value.trim(), null, true); } finally { c.value = ""; } });

// ---------------------------------------------------------------- sign in / out
onSubmit($("login-form"), async () => {
  sessionStorage.setItem("devpilot_token", $("login-token").value.trim()); $("login-token").value = "";
  await start();
});
for (const b of document.querySelectorAll("[data-auth]")) {
  b.onclick = () => {
    for (const x of document.querySelectorAll("[data-auth]")) { const on = x === b; x.classList.toggle("active", on); x.setAttribute("aria-selected", String(on)); }
    for (const f of document.querySelectorAll("[data-auth-panel]")) f.hidden = f.dataset.authPanel !== b.dataset.auth;
    document.querySelector(`[data-auth-panel="${b.dataset.auth}"] input`)?.focus();
  };
}
$("login-help").onclick = () => {
  const h = $("tab-help"); h.hidden = !h.hidden; h.classList.add("pre-login");
  if (!h.hidden) h.scrollIntoView({ behavior: "smooth" });
};
$("logout").onclick = () => { sessionStorage.removeItem("devpilot_token"); me = null; orgId = null; history.replaceState(null, "", location.pathname); guard(start)(); };
$("org").onchange = guard(async () => { orgId = $("org").value; await refresh(); });

guard(start)();
