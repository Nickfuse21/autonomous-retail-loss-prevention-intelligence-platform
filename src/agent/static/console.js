// RetailGuard console. Plain ES modules, no build step; served by the agent API.

const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

const state = {
  view: "queue",
  tab: "open",
  queue: [],
  recent: [],
  selected: null,
  store: localStorage.getItem("rg-store") || "",
  summary: null,
  caseId: null,
  sla: 15,
};

// ---------- api ----------
function headers(extra = {}) {
  const h = { "content-type": "application/json", "X-Actor-Role": $("#role").value, ...extra };
  const token = localStorage.getItem("rg-token");
  if (token) h["X-API-Token"] = token;
  return h;
}

async function api(path, opts = {}) {
  const res = await fetch(path, { ...opts, headers: headers(opts.headers) });
  if (res.status === 401) {
    const token = prompt("This server requires an API token.");
    if (token) { localStorage.setItem("rg-token", token.trim()); return api(path, opts); }
  }
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body.detail || `HTTP ${res.status}`);
    err.status = res.status;
    throw err;
  }
  const type = res.headers.get("content-type") || "";
  return type.includes("json") ? res.json() : res.text();
}

// Links cannot send the token and role headers, so files are fetched like any other request.
async function download(path, fallbackName, opts = {}) {
  const res = await fetch(path, { ...opts, headers: headers() });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    throw new Error(errorText(body.detail || `HTTP ${res.status}`));
  }
  const name = /filename="?([^";]+)/.exec(res.headers.get("content-disposition") || "")?.[1] || fallbackName;
  const url = URL.createObjectURL(await res.blob());
  const a = el("a");
  a.href = url;
  a.download = name;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
  return name;
}

const ERRORS = {
  insufficient_role: "Your role does not allow this",
  invalid_api_token: "The API token was not accepted",
  case_closed: "This case is closed. Reopen it to make changes",
  case_empty: "Add an incident before making a report",
  incident_in_other_case: "Already in another case",
  incident_not_confirmed: "Only confirmed incidents can be added",
};
const errorText = (code) => ERRORS[code] || String(code).replace(/_/g, " ");

function toast(msg) {
  const t = $("#toast");
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast.t);
  toast.t = setTimeout(() => { t.hidden = true; }, 2600);
}

// ---------- formatting ----------
const money = (v) => v == null ? "n/a" : v.toLocaleString(undefined, { style: "currency", currency: "USD", maximumFractionDigits: v >= 100 ? 0 : 2 });
const pct = (v) => v == null ? "n/a" : `${Math.round(v * 100)}%`;
function ago(minutes) {
  if (minutes < 1) return "now";
  if (minutes < 60) return `${Math.round(minutes)}m`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)}h ${Math.round(minutes % 60)}m`;
  return `${Math.floor(minutes / 1440)}d`;
}
const minutesSince = (iso) => (Date.now() - new Date(iso).getTime()) / 60000;
const riskColor = (c) => c >= 0.8 ? "var(--risk-hi)" : c >= 0.6 ? "var(--risk-md)" : "var(--risk-lo)";
const skuName = (sku) => sku.replace(/^sku-/, "").replace(/-\d+$/, "").replace(/-/g, " ");
const statusTag = (s) => ({ escalated: ["Escalated", "hi"], needs_review: ["Needs review", "warn"], resolved: ["Resolved", "ok"] }[s] || [s, ""]);
const CONFIRMED = new Set(["approved", "escalated_security"]);
const reviewTag = (s) => ({ approved: ["Theft confirmed", "hi"], escalated_security: ["With security", "hi"], dismissed: ["False alarm", "ok"], reviewed: ["Reviewed", ""] }[s] || null);

// ---------- theme ----------
function applyTheme(t) {
  document.documentElement.dataset.theme = t;
  $("#themeBtn").textContent = t === "light" ? "Dark theme" : "Light theme";
}
applyTheme(localStorage.getItem("rg-theme") || "dark");
$("#themeBtn").addEventListener("click", () => {
  const next = document.documentElement.dataset.theme === "light" ? "dark" : "light";
  localStorage.setItem("rg-theme", next);
  applyTheme(next);
});
$("#role").value = localStorage.getItem("rg-role") || "manager";
$("#role").addEventListener("change", (e) => {
  localStorage.setItem("rg-role", e.target.value);
  renderDecision();
  if (state.view === "cases") loadCases().catch(caseListError);
});

// ---------- routing ----------
function show(view) {
  state.view = view;
  $$(".view").forEach((v) => { v.hidden = v.id !== `view-${view}`; });
  $$(".nav a").forEach((a) => a.classList.toggle("on", a.dataset.view === view));
  if (view === "insights") loadInsights();
  if (view === "live") loadZones();
  if (view === "cases") loadCases().catch(caseListError);
}
window.addEventListener("hashchange", () => show(location.hash.slice(1) || "queue"));

// ---------- queue ----------
const inStore = (i) => !state.store || i.store_id === state.store;

async function loadQueue() {
  const [q, summary, all] = await Promise.all([
    api("/incidents/queue?limit=200"),
    api("/analytics/summary?days=30"),
    api("/incidents?limit=300"),
  ]);
  state.sla = q.sla_minutes;
  state.queue = q.items;
  state.summary = summary;
  state.recent = all.filter((i) => i.review_status !== "unreviewed")
    .sort((a, b) => (b.reviewed_at_utc || "").localeCompare(a.reviewed_at_utc || ""))
    .slice(0, 60);
  fillStores([...q.items, ...all]);
  renderKpis();
  renderQueue();
}

function fillStores(items) {
  const sel = $("#storeFilter");
  const stores = [...new Set(items.map((i) => i.store_id))].sort();
  const have = new Set($$("option", sel).map((o) => o.value));
  stores.filter((s) => !have.has(s)).forEach((s) => sel.append(new Option(s, s)));
  sel.value = state.store;
}
$("#storeFilter").addEventListener("change", (e) => {
  state.store = e.target.value;
  localStorage.setItem("rg-store", state.store);
  renderKpis();
  renderQueue();
});

function renderKpis() {
  const open = state.queue.filter(inStore);
  const late = open.filter((i) => i.sla_breached);
  const s = state.summary || {};
  const atRisk = open.reduce((a, i) => a + (i.item_value || 0), 0);
  $("#slaMin").textContent = state.sla;
  $("#kOpen").textContent = open.length;
  $("#kOpenSub").textContent = `${money(atRisk)} of stock at risk`;
  $("#kSla").textContent = late.length;
  $("#kSla").parentElement.classList.toggle("alert", late.length > 0);
  $("#kSlaSub").textContent = late.length ? `oldest ${ago(Math.max(...late.map((i) => i.age_minutes)))}` : "all within SLA";
  $("#kPrec").textContent = pct(s.alert_precision);
  $("#kPrecSub").textContent = s.confirmed != null ? `${s.confirmed} confirmed · ${s.dismissed} false alarms` : "";
  $("#kVal").textContent = money(s.confirmed_value || 0);
  $("#kValSub").textContent = s.median_minutes_to_review != null ? `median ${s.median_minutes_to_review} min to review` : "no reviews yet";
  const nav = $("#navQueue");
  nav.textContent = open.length || "";
  nav.classList.toggle("zero", !open.length);
}

function rowsForTab() {
  if (state.tab === "recent") return state.recent.filter(inStore);
  const open = state.queue.filter(inStore);
  return state.tab === "unverified" ? open.filter((i) => !i.pos_available) : open;
}

function renderQueue() {
  const body = $("#queueBody");
  const rows = rowsForTab();
  body.replaceChildren();
  $("#queueEmpty").hidden = rows.length > 0;
  rows.forEach((i, n) => {
    const tr = el("tr", "enter");
    tr.style.animationDelay = `${Math.min(n, 12) * 25}ms`;
    tr.dataset.id = i.incident_id;
    if (state.selected === i.incident_id) tr.classList.add("sel");

    const risk = el("td");
    const r = el("span", "risk");
    const bar = el("i");
    bar.style.setProperty("--w", `${Math.round(i.confidence * 100)}%`);
    bar.style.setProperty("--c", riskColor(i.confidence));
    r.append(bar, document.createTextNode(i.confidence.toFixed(2)));
    risk.append(r);

    const item = el("td", "item");
    item.append(el("b", null, skuName(i.observed_sku)), el("small", null, money(i.item_value)));

    const where = el("td", "where");
    where.append(document.createTextNode(i.store_id), el("small", null, i.camera_id));

    const pat = el("td");
    if (state.tab === "recent") {
      const [label, cls] = reviewTag(i.review_status) || ["", ""];
      pat.append(el("span", `tag ${cls}`, label));
    } else if (!i.pos_available) {
      pat.append(el("span", "tag warn", "POS unverified"));
    } else {
      pat.append(el("span", "tag", i.behavior_pattern || "Baseline"));
    }

    const ageMin = state.tab === "recent" ? minutesSince(i.reviewed_at_utc) : i.age_minutes;
    const age = el("td", `r age${i.sla_breached && state.tab !== "recent" ? " late" : ""}`, ago(ageMin));
    tr.append(risk, item, where, pat, age);
    tr.addEventListener("click", () => select(i.incident_id));
    body.append(tr);
  });
  if (!state.selected && rows.length && matchMedia("(min-width: 1181px)").matches) select(rows[0].incident_id);
}

$$(".tabs button").forEach((b) => b.addEventListener("click", () => {
  $$(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  state.tab = b.dataset.tab;
  renderQueue();
}));

// ---------- detail ----------
let current = null;

async function select(id) {
  state.selected = id;
  $$("#queueBody tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.id === id));
  try {
    current = await api(`/incidents/${encodeURIComponent(id)}`);
  } catch (e) {
    toast(`Could not load ${id}: ${e.message}`);
    return;
  }
  renderDetail();
}

function renderDetail() {
  const i = current;
  $("#detailEmpty").hidden = !!i;
  $("#detailBody").hidden = !i;
  if (!i) return;
  const body = $("#detailBody");
  body.style.animation = "none"; void body.offsetWidth; body.style.animation = "";

  $("#dId").textContent = i.incident_id;
  $("#dTitle").textContent = `${skuName(i.observed_sku)} · ${money(i.item_value)}`;
  $("#dMeta").textContent = `${i.store_id} / ${i.camera_id} · ${new Date(i.observed_at_utc).toLocaleString()} · ${ago(minutesSince(i.observed_at_utc))} ago`;
  $("#dConf").textContent = i.confidence.toFixed(2);
  const ring = $("#dRing");
  ring.style.setProperty("--c", riskColor(i.confidence));
  ring.style.strokeDashoffset = 106.8;
  requestAnimationFrame(() => requestAnimationFrame(() => { ring.style.strokeDashoffset = 106.8 * (1 - i.confidence); }));

  const chips = $("#dChips");
  chips.replaceChildren();
  const [st, stc] = statusTag(i.status);
  chips.append(el("span", `tag ${stc}`, st));
  if (i.behavior_pattern) chips.append(el("span", "tag", i.behavior_pattern));
  if (i.zone_heading) chips.append(el("span", `tag ${i.zone_heading === "exit" ? "hi" : ""}`, `Heading to ${i.zone_heading}${i.zone_exit_probability != null ? ` · ${pct(i.zone_exit_probability)}` : ""}`));
  const rv = reviewTag(i.review_status);
  if (rv) chips.append(el("span", `tag ${rv[1]}`, rv[0]));

  // reasoning chain
  const chain = $("#dChain");
  chain.replaceChildren();
  const links = i.reasoning_chain?.links || [];
  if (!links.length) chain.append(el("li", null, i.decision_reason));
  links.forEach((l, n) => {
    const li = el("li");
    li.style.animationDelay = `${n * 60}ms`;
    if (l.step === "verdict") li.classList.add("verdict");
    if (l.step === "pos_validation" && l.data && l.data.pos_available !== false && !l.data.pos_matched) li.classList.add("flag");
    li.append(el("b", null, l.step.replace(/_/g, " ")), document.createTextNode(l.description));
    chain.append(li);
  });

  // POS + evidence
  const pos = $("#dPos");
  pos.replaceChildren(el("h4", null, "Point of sale"));
  if (!i.pos_available) {
    pos.append(el("p", null, "POS could not be reached, so whether the item was paid for is unknown."), el("p", "muted", "Check the till log before acting."));
  } else if (i.pos_match) {
    pos.append(el("p", null, "Matching scan found in the window."), el("p", "mono", i.transaction_id || ""));
  } else {
    pos.append(el("p", null, "No scan of this item within ±60 s of the event."));
  }
  const ev = $("#dEvidence");
  ev.replaceChildren(el("h4", null, "Evidence"));
  const snap = i.evidence_package?.detector_snapshot || {};
  ev.append(el("p", null, `Detector ${snap.detector_confidence != null ? Number(snap.detector_confidence).toFixed(2) : "n/a"} · frame ${snap.source_frame_index ?? "n/a"}`));
  ev.append(el("p", "mono", (i.clip_path || "").split(/[\\/]/).pop()));

  // audit
  const audit = $("#dAudit");
  audit.replaceChildren();
  (i.audit_timeline || []).slice().reverse().forEach((a) => {
    const li = el("li");
    const t = el("time", null, new Date(a.timestamp_utc).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" }));
    const d = a.details || {};
    const what = a.event_type.replace(/_/g, " ");
    const extra = d.review_status ? ` → ${d.review_status.replace(/_/g, " ")}` : d.status ? ` (${d.status.replace(/_/g, " ")})` : d.delivery ? ` via ${d.delivery}` : "";
    li.append(t, el("span", null, `${what}${extra}${a.actor && a.actor !== "system" ? ` · ${a.actor}` : ""}${d.notes ? ` · “${d.notes}”` : ""}`));
    audit.append(li);
  });
  renderDecision();
}

function renderDecision() {
  if (!current) return;
  const decided = current.review_status !== "unreviewed";
  const canReview = $("#role").value === "manager";
  $$("#decide [data-action]").forEach((b) => { b.disabled = decided || !canReview; });
  const note = $("#dDecided");
  note.hidden = !(decided || !canReview);
  note.textContent = decided
    ? `Decided: ${reviewTag(current.review_status)?.[0] || current.review_status}${current.review_notes ? ` · “${current.review_notes}”` : ""}`
    : "Switch to Store manager to record a decision.";
  $("#dNotes").value = "";
  renderCasePicker();
}

$("#dBundle").addEventListener("click", async () => {
  if (!current) return;
  const id = current.incident_id;
  try {
    await download(`/incidents/${encodeURIComponent(id)}/evidence`, `${id}.json`);
  } catch (e) { toast(`Could not download: ${e.message}`); }
});

// Under a confirmed incident: the case it is in, or a way to put it in one.
async function renderCasePicker() {
  const box = $("#dCase");
  box.hidden = true;
  const incident = current;
  if (!incident || !CONFIRMED.has(incident.review_status)) return;
  let cases;
  try { cases = await api("/cases"); } catch { return; }
  if (current !== incident) return;
  const inCase = cases.assigned[incident.incident_id];
  box.replaceChildren();
  if (inCase) {
    const c = cases.items.find((x) => x.case_id === inCase);
    const open = el("button", "btn", `In case: ${c ? c.title : inCase}`);
    open.type = "button";
    open.addEventListener("click", () => { state.caseId = inCase; location.hash = "cases"; });
    box.append(open);
  } else {
    const openCases = cases.items.filter((c) => c.status === "open");
    if ($("#role").value !== "manager" || !openCases.length) return;
    const sel = el("select", "btn");
    sel.setAttribute("aria-label", "Case");
    openCases.forEach((c) => sel.append(new Option(c.title, c.case_id)));
    const add = el("button", "btn", "Add to case");
    add.type = "button";
    add.addEventListener("click", async () => {
      add.disabled = true;
      try {
        await addToCase(sel.value, [incident.incident_id]);
        toast(`Added to ${sel.selectedOptions[0].text}`);
      } catch (e) { toast(errorText(e.message)); }
      renderCasePicker();
    });
    box.append(sel, add);
  }
  box.hidden = false;
}

async function decide(action) {
  if (!current || current.review_status !== "unreviewed") return;
  const id = current.incident_id;
  const notes = $("#dNotes").value.trim() || null;
  try {
    const out = await api(`/incidents/${encodeURIComponent(id)}/review`, {
      method: "POST",
      body: JSON.stringify({ action, notes, reviewer: $("#role").selectedOptions[0].text }),
    });
    current = out.incident;
    toast({ approve: "Theft confirmed", false_positive: "Marked as false alarm", escalate_security: "Escalated to security" }[action]);
    const idx = rowsForTab().findIndex((r) => r.incident_id === id);
    state.selected = null;
    await loadQueue();
    const rows = rowsForTab();
    const next = rows[Math.min(idx, rows.length - 1)];
    if (next) select(next.incident_id); else { current = null; renderDetail(); }
  } catch (e) {
    toast(e.status === 409 ? "Someone already decided this alert" : `Could not save: ${e.message}`);
  }
}
$$("#decide [data-action]").forEach((b) => b.addEventListener("click", () => decide(b.dataset.action)));

document.addEventListener("keydown", (e) => {
  if (state.view !== "queue" || e.target.matches("input, textarea, select")) return;
  const rows = rowsForTab();
  const idx = rows.findIndex((r) => r.incident_id === state.selected);
  const k = e.key.toLowerCase();
  if (k === "j" || k === "arrowdown") { e.preventDefault(); const n = rows[Math.min(idx + 1, rows.length - 1)]; if (n) select(n.incident_id); }
  if (k === "k" || k === "arrowup") { e.preventDefault(); const n = rows[Math.max(idx - 1, 0)]; if (n) select(n.incident_id); }
  if (k === "c") decide("approve");
  if (k === "f") decide("false_positive");
  if (k === "e") decide("escalate_security");
});

$("#seedBtn").addEventListener("click", async () => {
  try {
    const r = await api("/demo/seed", { method: "POST" });
    toast(`Loaded ${r.seeded} sample incidents`);
    await loadQueue();
  } catch (e) { toast(e.status === 403 ? "Sample data is disabled on this server" : e.message); }
});
$("#simBtn").addEventListener("click", async () => {
  try {
    const r = await api("/demo/run", { method: "POST" });
    toast(r.incidents_created ? "Simulated concealment raised an alert" : "Scenario ran, no alert raised");
    state.selected = null;
    await loadQueue();
  } catch (e) { toast(e.status === 403 ? "Simulation is disabled on this server" : e.message); }
});
$("#exportBtn").addEventListener("click", async () => {
  try { await download("/incidents/export.csv", "incidents_export.csv"); }
  catch (e) { toast(`Could not export: ${e.message}`); }
});

// ---------- cases ----------
const actorName = () => $("#role").selectedOptions[0].text;
const casePath = (id, rest = "") => `/cases/${encodeURIComponent(id)}${rest}`;
const addToCase = (id, incidentIds) => api(casePath(id, "/incidents"), {
  method: "POST", body: JSON.stringify({ incident_ids: incidentIds, actor: actorName() }),
});
const shortDate = (iso) => iso ? new Date(iso).toLocaleDateString([], { day: "numeric", month: "short" }) : "";
const button = (label, cls, onClick) => {
  const b = el("button", `btn ${cls}`.trim(), label);
  b.type = "button";
  b.addEventListener("click", onClick);
  return b;
};

function caseListError(e) {
  $("#newCase").hidden = $("#role").value !== "manager";
  $("#caseBody").replaceChildren();
  $("#caseEmpty").hidden = false;
  $("#caseEmpty strong").textContent = "Cases could not be loaded";
  $("#caseEmpty p").textContent = errorText(e.message);
  const note = el("div", "empty");
  note.append(el("strong", null, "Nothing to show"));
  $("#caseDetail").replaceChildren(note);
}

async function loadCases() {
  const { items } = await api("/cases");
  const body = $("#caseBody");
  body.replaceChildren();
  $("#caseEmpty").hidden = items.length > 0;
  $("#caseEmpty strong").textContent = "No cases yet";
  $("#caseEmpty p").textContent = "Open one above, then add incidents your team has confirmed.";
  const canEdit = $("#role").value === "manager";
  $("#newCase").hidden = !canEdit;
  if (!items.some((c) => c.case_id === state.caseId)) state.caseId = items[0]?.case_id || null;
  items.forEach((c) => {
    const tr = el("tr");
    tr.dataset.id = c.case_id;
    tr.classList.toggle("sel", c.case_id === state.caseId);
    const name = el("td", "item casename");
    const span = c.incident_count
      ? `${[...new Set([shortDate(c.first_incident_utc), shortDate(c.last_incident_utc)])].join(" to ")} · ${c.stores.join(", ")}`
      : "No incidents yet";
    name.append(el("b", null, c.title), el("small", null, span));
    const st = el("td");
    st.append(el("span", `tag ${c.status === "open" ? "warn" : ""}`, c.status === "open" ? "Open" : "Closed"));
    tr.append(name, el("td", "r mono", String(c.incident_count)), el("td", "r mono", money(c.total_value)), st);
    tr.addEventListener("click", () => openCase(c.case_id));
    body.append(tr);
  });
  if (state.caseId) await openCase(state.caseId);
}

async function openCase(id) {
  state.caseId = id;
  $$("#caseBody tr").forEach((tr) => tr.classList.toggle("sel", tr.dataset.id === id));
  try { renderCase(await api(casePath(id))); }
  catch (e) { toast(errorText(e.message)); }
}

// Runs one change, then shows the case as the server now has it.
async function changeCase(fn, done) {
  try {
    await fn();
    if (done) toast(done);
    await loadCases();
  } catch (e) { toast(errorText(e.message)); }
}

function renderCase(c) {
  const box = $("#caseDetail");
  const open = c.status === "open";
  const canEdit = $("#role").value === "manager";
  const patch = (body) => api(casePath(c.case_id), { method: "PATCH", body: JSON.stringify({ ...body, actor: actorName() }) });
  box.replaceChildren();

  const head = el("header", "d-head");
  const title = el("div");
  title.append(el("p", "d-id mono", c.case_id), el("h2", null, c.title),
    el("p", "d-meta", `${c.incident_count} incident${c.incident_count === 1 ? "" : "s"} · ${money(c.total_value)}${c.stores.length ? ` · ${c.stores.join(", ")}` : ""}`));
  head.append(title, el("span", `tag ${open ? "warn" : ""}`, open ? "Open" : "Closed"));
  box.append(head);

  const row = el("div", "decide-row");
  const report = button("Download report", "primary", async () => {
    report.disabled = true;
    try {
      toast(`Saved ${await download(casePath(c.case_id, "/report"), `${c.case_id}.html`, { method: "POST" })}`);
      await openCase(c.case_id);
    } catch (e) { toast(e.message); report.disabled = false; }
  });
  report.disabled = !c.incident_count || $("#role").value === "analyst";
  row.append(report);
  if (canEdit) {
    row.append(open
      ? button("Close case", "", () => changeCase(() => patch({ status: "closed" }), "Case closed"))
      : button("Reopen case", "", () => changeCase(() => patch({ status: "open" }), "Case reopened")));
  }
  box.append(row);
  if (c.last_report_at_utc) {
    box.append(el("p", `decided${c.changed_since_report ? " changed" : ""}`, c.changed_since_report
      ? `The case or its evidence changed after the last report (${new Date(c.last_report_at_utc).toLocaleString()}).`
      : `Nothing has changed since the last report (${new Date(c.last_report_at_utc).toLocaleString()}).`));
  }

  // details
  box.append(el("h3", null, "Details"));
  if (open && canEdit) {
    const form = el("form", "caseform");
    const field = (label, node, name, value, max) => {
      const l = el("label");
      node.name = name; node.value = value || ""; node.maxLength = max;
      l.append(el("span", null, label), node);
      form.append(l);
    };
    field("Title", el("input"), "title", c.title, 120);
    field("Police or ticket reference", el("input"), "reference", c.reference, 120);
    field("Notes", el("textarea"), "notes", c.notes, 5000);
    form.elements.title.required = true;
    const save = el("button", "btn", "Save details");
    form.append(save);
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      changeCase(() => patch(Object.fromEntries(new FormData(form))), "Saved");
    });
    box.append(form);
  } else {
    box.append(el("p", null, `Reference: ${c.reference || "none"}`), el("p", "prewrap", c.notes || "No notes."));
  }

  // incidents
  box.append(el("h3", null, "Incidents"));
  const list = el("ul", "caselist");
  c.incidents.forEach((i) => {
    const li = el("li");
    const what = el("div");
    what.append(el("b", null, `${skuName(i.observed_sku)} · ${money(i.item_value)}`),
      el("small", null, `${new Date(i.observed_at_utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} · ${i.store_id} / ${i.camera_id}${i.pos_available ? "" : " · POS unverified"}`));
    li.append(what);
    if (open && canEdit) {
      const rm = button("Remove", "ghost", () => changeCase(
        () => api(casePath(c.case_id, `/incidents/${encodeURIComponent(i.incident_id)}`), { method: "DELETE" }), "Removed"));
      li.append(rm);
    }
    list.append(li);
  });
  if (!c.incidents.length) list.append(el("li", "muted", "No incidents in this case yet."));
  box.append(list);
  if (open && canEdit) {
    const add = button("Add confirmed incidents", "", () => showCandidates(c.case_id, add));
    box.append(add);
  }

  // history
  box.append(el("h3", null, "History"));
  const audit = el("ol", "audit");
  c.audit_timeline.slice().reverse().forEach((a) => {
    const li = el("li");
    const n = a.details.incidents;
    const count = Array.isArray(n) ? n.length : n;
    const extra = a.event_type === "report_exported" ? ` · SHA-256 ${a.details.manifest_sha256.slice(0, 12)}…` : "";
    li.append(el("time", null, new Date(a.timestamp_utc).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })),
      el("span", null, `${a.event_type.replace(/_/g, " ")}${count ? ` (${count})` : ""}${extra} · ${a.actor}`));
    audit.append(li);
  });
  box.append(audit);
}

async function showCandidates(caseId, anchor) {
  anchor.disabled = true;
  let free;
  try {
    const [incidents, cases] = await Promise.all([api("/incidents?limit=1000"), api("/cases")]);
    free = incidents.filter((i) => CONFIRMED.has(i.review_status) && !cases.assigned[i.incident_id]).reverse();
  } catch (e) { toast(errorText(e.message)); anchor.disabled = false; return; }
  if (state.caseId !== caseId || !anchor.isConnected) return;
  const form = el("form", "candidates");
  const list = el("ul", "caselist");
  free.forEach((i) => {
    const li = el("li");
    const label = el("label");
    const check = el("input");
    check.type = "checkbox"; check.name = "id"; check.value = i.incident_id;
    const what = el("div");
    what.append(el("b", null, `${skuName(i.observed_sku)} · ${money(i.item_value)}`),
      el("small", null, `${new Date(i.observed_at_utc).toLocaleString([], { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })} · ${i.store_id} / ${i.camera_id}${i.review_notes ? ` · “${i.review_notes}”` : ""}`));
    label.append(check, what);
    li.append(label);
    list.append(li);
  });
  if (!free.length) list.append(el("li", "muted", "Every confirmed incident is already in a case."));
  const submit = el("button", "btn primary", "Add selected");
  submit.disabled = true;
  const row = el("div", "decide-row");
  row.append(submit, button("Cancel", "ghost", () => { form.replaceWith(anchor); anchor.disabled = false; }));
  form.addEventListener("change", () => {
    const n = new FormData(form).getAll("id").length;
    submit.disabled = !n;
    submit.textContent = n ? `Add ${n} incident${n === 1 ? "" : "s"}` : "Add selected";
  });
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    changeCase(() => addToCase(caseId, new FormData(form).getAll("id")), "Added to the case");
  });
  form.append(list, row);
  anchor.replaceWith(form);
}

$("#newCase").addEventListener("submit", (e) => {
  e.preventDefault();
  const input = $("#newCaseTitle");
  changeCase(async () => {
    const c = await api("/cases", { method: "POST", body: JSON.stringify({ title: input.value, actor: actorName() }) });
    state.caseId = c.case_id;
    input.value = "";
  }, "Case opened");
});

// ---------- health ----------
async function loadHealth() {
  const set = (dep, cls) => { const n = $(`[data-dep="${dep}"]`); n.className = cls; };
  try {
    const h = await api("/health/dependencies");
    set("api", "ok");
    const d = h.dependencies || {};
    set("pos", d.pos?.status === "ok" ? "ok" : "down");
    const det = d.detector || {};
    set("detector", det.loaded_models?.length ? "ok" : Object.keys(det.load_errors || {}).length ? "down" : "warn");
    set("copilot", d.copilot?.mode === "live" ? "ok" : "warn");
  } catch {
    ["api", "pos", "detector", "copilot"].forEach((x) => set(x, "down"));
  }
}

// ---------- insights ----------
async function loadInsights() {
  const days = $("#daysSel").value;
  const s = await api(`/analytics/summary?days=${days}`);
  const adv = $("#advice");
  adv.replaceChildren();
  const rec = s.threshold_recommendation;
  if (rec) {
    adv.append(el("strong", null, rec.threshold.toFixed(2)));
    const p1 = el("p");
    p1.innerHTML = `Raising the alert threshold to <b>${rec.threshold.toFixed(2)}</b> would have removed <b>${rec.false_alarms_removed} of ${rec.false_alarms_total}</b> false alarms while keeping <b>${rec.confirmed_total - rec.confirmed_lost} of ${rec.confirmed_total}</b> confirmed thefts.`;
    const p2 = el("p", null, `Precision ${pct(rec.precision_now)} → ${pct(rec.precision_after)}, based on ${rec.false_alarms_total + rec.confirmed_total} reviewed alerts in the last ${days} days.`);
    adv.append(p1, p2);
  } else {
    adv.append(el("strong", null, "–"), el("p", null, "Not enough reviewed alerts yet to recommend a threshold."), el("p", "muted", "Advice appears once the team has confirmed and dismissed a few alerts."));
  }

  const body = $("#camBody");
  body.replaceChildren();
  s.cameras.forEach((c) => {
    const tr = el("tr");
    const name = el("td");
    name.append(el("b", null, c.camera_id), el("div", "muted", c.store_id));
    const prec = el("td");
    const pb = el("div", "pbar");
    const track = el("i");
    const fill = el("span");
    track.append(fill);
    const p = c.precision;
    fill.style.background = p == null ? "var(--line-2)" : p >= 0.6 ? "var(--ok)" : p >= 0.4 ? "var(--risk-md)" : "var(--risk-hi)";
    pb.append(track, el("output", null, pct(p)));
    prec.append(pb);
    requestAnimationFrame(() => requestAnimationFrame(() => { fill.style.width = `${Math.round((p || 0) * 100)}%`; }));
    const tune = el("td", "tune");
    const r = c.threshold_recommendation;
    tune.textContent = r
      ? (r.false_alarms_removed ? `Raise to ${r.threshold.toFixed(2)}: −${r.false_alarms_removed} false alarms, −${r.confirmed_lost} confirmed` : "Threshold is well placed")
      : "Needs more reviews";
    tr.append(name, el("td", "r mono", String(c.incidents)), prec, el("td", "r mono", money(c.confirmed_value)), tune);
    body.append(tr);
  });

  const stats = $("#respStats");
  stats.replaceChildren();
  [["Median time to review", s.median_minutes_to_review != null ? `${s.median_minutes_to_review} min` : "n/a"],
   ["Review SLA", `${s.sla_minutes} min`],
   ["Open alerts over SLA", String(s.sla_breached)],
   ["Open value at risk", money(s.open_value_at_risk)],
   ["Alerts with POS unverified", String(s.needs_review_pos_unverified)]].forEach(([k, v]) => {
    const d = el("div");
    d.append(el("span", null, k), el("b", null, v));
    stats.append(d);
  });

  api("/copilot/brief").then((b) => {
    const box = $("#brief");
    box.classList.remove("muted");
    box.replaceChildren(el("p", null, b.narrative), el("p", "muted", `Risk ${b.risk_level} · ${b.recommended_action}`));
  }).catch(() => { $("#brief").textContent = "Copilot unavailable."; });
}
$("#daysSel").addEventListener("change", loadInsights);
$("#askForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const q = $("#askInput").value.trim();
  if (!q) return;
  const out = $("#askAnswer");
  out.hidden = false;
  out.textContent = "Thinking…";
  try {
    const r = await api("/copilot/chat", { method: "POST", body: JSON.stringify({ question: q }) });
    out.replaceChildren(el("p", null, r.answer), el("p", "muted", r.recommended_action));
  } catch (err) { out.textContent = err.message; }
});

// ---------- live ----------
let zones = [];
async function loadZones() {
  zones = await api("/zones");
  drawZones();
  loadBehaviour();
}
function zoneCenter(label) {
  const z = zones.find((x) => x.label === label);
  return z ? [(z.x_min + z.x_max) * 50, (z.y_min + z.y_max) * 35] : null;
}
function drawZones(active) {
  const svg = $("#zoneMap");
  const ns = "http://www.w3.org/2000/svg";
  svg.replaceChildren();
  zones.forEach((z) => {
    const r = document.createElementNS(ns, "rect");
    r.setAttribute("x", z.x_min * 100 + 0.6); r.setAttribute("y", z.y_min * 70 + 0.6);
    r.setAttribute("width", (z.x_max - z.x_min) * 100 - 1.2); r.setAttribute("height", (z.y_max - z.y_min) * 70 - 1.2);
    r.setAttribute("rx", 1.5);
    r.setAttribute("class", `${z.zone_type === "exit" ? "z-exit" : z.zone_type === "checkout" ? "z-checkout" : "z-other"}${active === z.label ? " z-hot" : ""}`);
    const t = document.createElementNS(ns, "text");
    t.setAttribute("x", z.x_min * 100 + 2.2); t.setAttribute("y", z.y_min * 70 + 4.6);
    z.label.split(/\s+-\s+|(?<=-Value)\s+/).forEach((part, i) => {
      const span = document.createElementNS(ns, "tspan");
      span.setAttribute("x", z.x_min * 100 + 2.2);
      if (i) span.setAttribute("dy", 3.2);
      span.textContent = part;
      t.append(span);
    });
    svg.append(r, t);
  });
  const c = active && zoneCenter(active);
  if (c) {
    const dot = document.createElementNS(ns, "circle");
    dot.setAttribute("cx", c[0]); dot.setAttribute("cy", c[1]); dot.setAttribute("r", 2.2);
    svg.append(dot);
  }
}
async function loadBehaviour() {
  const items = await api("/behavior/history");
  const list = $("#behList");
  list.replaceChildren();
  if (!items.length) { list.append(el("li", "muted", "No observations yet.")); return; }
  items.slice(-14).reverse().forEach((b) => {
    const cls = b.behavior.includes("conceal") ? "b-concealed" : b.behavior.includes("exit") ? "b-exit" : "";
    const li = el("li", cls);
    li.append(el("span", null, b.behavior.replace(/_/g, " ")), el("span", "muted", b.zone));
    list.append(li);
  });
  drawZones(items[items.length - 1]?.zone);
}

$("#scenarioBtn").addEventListener("click", async () => {
  const btn = $("#scenarioBtn");
  btn.disabled = true;
  try {
    const r = await api("/demo/run", { method: "POST" });
    const items = await api("/behavior/history");
    const steps = items.slice(-r.observations_processed);
    const list = $("#behList");
    list.replaceChildren();
    for (const b of steps) {
      const cls = b.behavior.includes("conceal") ? "b-concealed" : b.behavior.includes("exit") ? "b-exit" : "";
      const li = el("li", cls);
      li.append(el("span", null, b.behavior.replace(/_/g, " ")), el("span", "muted", b.zone));
      list.prepend(li);
      drawZones(b.zone);
      await new Promise((res) => setTimeout(res, 420));
    }
    toast(r.incidents_created ? "Alert raised and added to the review queue" : "No alert raised");
    loadQueue();
  } catch (e) { toast(e.status === 403 ? "Simulation is disabled on this server" : e.message); }
  btn.disabled = false;
});

let stream = null;
let detecting = false;
$("#confRange").addEventListener("input", (e) => { $("#confVal").textContent = Number(e.target.value).toFixed(2); });
$("#camBtn").addEventListener("click", async () => {
  if (stream) { stopCamera(); return; }
  try {
    stream = await navigator.mediaDevices.getUserMedia({ video: { width: 1280, height: 720 }, audio: false });
  } catch (e) { toast(`Camera unavailable: ${e.message}`); return; }
  const v = $("#video");
  v.srcObject = stream;
  await v.play();
  $("#stageEmpty").hidden = true;
  $("#camBtn").textContent = "Stop camera";
  detecting = true;
  detectLoop();
});
function stopCamera() {
  detecting = false;
  stream.getTracks().forEach((t) => t.stop());
  stream = null;
  $("#camBtn").textContent = "Start camera";
  $("#stageEmpty").hidden = false;
  const c = $("#overlay"); c.getContext("2d").clearRect(0, 0, c.width, c.height);
  $("#feedStatus").textContent = "idle";
}
async function detectLoop() {
  const v = $("#video");
  const grab = document.createElement("canvas");
  while (detecting) {
    const t0 = performance.now();
    grab.width = 640; grab.height = Math.round(640 * v.videoHeight / v.videoWidth) || 360;
    grab.getContext("2d").drawImage(v, 0, 0, grab.width, grab.height);
    const b64 = grab.toDataURL("image/jpeg", 0.7).split(",")[1];
    try {
      const r = await api("/vision/detect-frame", { method: "POST", body: JSON.stringify({ image_base64: b64, conf_threshold: Number($("#confRange").value) }) });
      drawBoxes(r.detections || [], grab.width, grab.height);
      $("#feedStatus").textContent = r.model_ready ? `${r.detections.length} objects · ${Math.round(performance.now() - t0)} ms · ${r.device}` : r.message;
    } catch (e) {
      $("#feedStatus").textContent = e.status === 429 ? "rate limited, slowing down" : e.message;
      await new Promise((res) => setTimeout(res, 1500));
    }
    await new Promise((res) => setTimeout(res, 350));
  }
}
function drawBoxes(dets, w, h) {
  const c = $("#overlay");
  const stage = $("#stage").getBoundingClientRect();
  c.width = stage.width * devicePixelRatio; c.height = stage.height * devicePixelRatio;
  const ctx = c.getContext("2d");
  ctx.clearRect(0, 0, c.width, c.height);
  const scale = Math.min(c.width / w, c.height / h);
  const ox = (c.width - w * scale) / 2, oy = (c.height - h * scale) / 2;
  ctx.font = `${12 * devicePixelRatio}px Inter, sans-serif`;
  dets.forEach((d) => {
    const col = d.confidence >= 0.6 ? "#4cbf86" : "#e8a33d";
    const x = ox + d.x1 * scale, y = oy + d.y1 * scale, bw = (d.x2 - d.x1) * scale, bh = (d.y2 - d.y1) * scale;
    ctx.strokeStyle = col; ctx.lineWidth = 2 * devicePixelRatio; ctx.strokeRect(x, y, bw, bh);
    const label = `${d.label} ${d.confidence.toFixed(2)}`;
    const tw = ctx.measureText(label).width + 10 * devicePixelRatio;
    ctx.fillStyle = col; ctx.fillRect(x, y - 18 * devicePixelRatio, tw, 18 * devicePixelRatio);
    ctx.fillStyle = "#111316"; ctx.fillText(label, x + 5 * devicePixelRatio, y - 5 * devicePixelRatio);
  });
}

// ---------- boot ----------
show(location.hash.slice(1) || "queue");
loadHealth();
loadQueue().catch((e) => toast(e.message));
setInterval(() => { if (state.view === "queue") loadQueue().catch(() => {}); loadHealth(); }, 20000);
