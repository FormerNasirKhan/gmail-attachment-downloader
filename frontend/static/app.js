"use strict";
const TOKEN = document.querySelector('meta[name=app-token]').content;
const ICONS = {
  home: '<path d="m3 9 9-7 9 7v11a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/><polyline points="9 22 9 12 15 12 15 22"/>',
  plug: '<path d="M12 22v-5"/><path d="M9 8V2"/><path d="M15 8V2"/><path d="M18 8v5a4 4 0 0 1-4 4h-4a4 4 0 0 1-4-4V8Z"/>',
  inbox: '<polyline points="22 12 16 12 14 15 10 15 8 12 2 12"/><path d="M5.45 5.11 2 12v6a2 2 0 0 0 2 2h16a2 2 0 0 0 2-2v-6l-3.45-6.89A2 2 0 0 0 16.76 4H7.24a2 2 0 0 0-1.79 1.11z"/>',
  download: '<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" x2="12" y1="15" y2="3"/>',
  history: '<path d="M3 12a9 9 0 1 0 9-9 9.75 9.75 0 0 0-6.74 2.74L3 8"/><path d="M3 3v5h5"/><path d="M12 7v5l4 2"/>',
  sliders: '<line x1="4" x2="4" y1="21" y2="14"/><line x1="4" x2="4" y1="10" y2="3"/><line x1="12" x2="12" y1="21" y2="12"/><line x1="12" x2="12" y1="8" y2="3"/><line x1="20" x2="20" y1="21" y2="16"/><line x1="20" x2="20" y1="12" y2="3"/><line x1="2" x2="6" y1="14" y2="14"/><line x1="10" x2="14" y1="8" y2="8"/><line x1="18" x2="22" y1="16" y2="16"/>'
};
const icon = n => `<svg class="i" viewBox="0 0 24 24">${ICONS[n]}</svg>`;
const PAGES = [["dashboard","Dashboard","home"],["connect","Connect Gmail","plug"],["scan","Scan & Search","inbox"],
               ["download","Download","download"],["history","Download History","history"],["settings","Settings","sliders"]];
const S = {settings:null, types:[], auth:null, scan:{status:"idle"}, dl:{status:"idle"}, lastScan:null};
const H = {q:"", sender:"", ext:"", status:"", page:1};

const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const $ = id => document.getElementById(id);
const fmtBytes = n => { n = +n || 0; const u = ["B","KB","MB","GB"]; let i = 0; while (n >= 1024 && i < 3) { n /= 1024; i++; } return (i ? n.toFixed(1) : n) + " " + u[i]; };
const fmtDur = s => s == null ? "-" : s < 60 ? s + "s" : s < 3600 ? Math.floor(s/60) + "m " + (s%60) + "s" : Math.floor(s/3600) + "h " + Math.floor(s%3600/60) + "m";
const fmtDate = s => s ? new Date(/Z|[+-]\d\d:?\d\d$/.test(s) ? s : s + "Z").toLocaleString() : "-";

async function api(path, method = "GET", body) {
  const r = await fetch("/api" + path, {method, headers: {"X-App-Token": TOKEN, "Content-Type": "application/json"},
                                         body: body === undefined ? undefined : JSON.stringify(body)});
  if (!r.ok) {
    let d; try { d = (await r.json()).detail; } catch (_) {}
    throw new Error(typeof d === "string" ? d : r.status === 403 ? "Session expired. Reload the page." : `Request failed (${r.status})`);
  }
  return (r.headers.get("content-type") || "").includes("json") ? r.json() : r.text();
}
function toast(msg, bad) { const t = document.createElement("div"); t.className = "toast" + (bad ? " bad" : ""); t.textContent = msg;
  $("toasts").appendChild(t); setTimeout(() => t.remove(), bad ? 7000 : 3500); }
const guard = fn => async (...a) => { try { await fn(...a); } catch (e) { toast(e.message, true); } };

// ---------------------------------------------------------------- routing
const route = () => (location.hash.slice(2).split("?")[0]) || "dashboard";
const query = () => new URLSearchParams(location.hash.split("?")[1] || "");
function renderNav() { $("nav").innerHTML = PAGES.map(([id,l,ic]) => `<a href="#/${id}" class="${route()===id?"active":""}">${icon(ic)}${l}</a>`).join(""); }
async function render() {
  renderNav();
  const pages = {dashboard, connect, scan, download, history, settings};
  const fn = pages[route()] || dashboard;
  try { await fn(); } catch (e) { $("view").innerHTML = `<div class="notice bad">${esc(e.message)}</div>`; }
  updateLive();
}
window.addEventListener("hashchange", render);

// ---------------------------------------------------------------- pages
async function dashboard() {
  const d = await api("/dashboard");
  const card = (n, l) => `<div class="stat"><div class="n">${n}</div><div class="l">${l}</div></div>`;
  $("view").innerHTML = `<h1>Dashboard</h1><p class="sub">Everything runs on this computer. Nothing is uploaded anywhere.</p>
  <div class="grid">${card(esc(d.account || "Not connected"), "Connected Gmail")}${card(d.emails_scanned, "Emails scanned (last scan)")}
  ${card(d.attachments_found, "Attachments found")}${card(d.downloaded, "Files downloaded")}
  ${card(d.duplicates_skipped, "Duplicates skipped")}${card(d.failed, "Failed downloads")}</div>
  <div class="card" style="margin-top:16px"><h2>Current activity</h2><div id="dashLive"></div></div>`;
}
async function connect() {
  S.auth = await api("/auth/status");
  const q = query(), a = S.auth;
  const msg = q.get("ok") ? `<div class="notice ok">${esc(q.get("ok"))}</div>` : q.get("error") ? `<div class="notice bad">${esc(q.get("error"))}</div>` : "";
  $("view").innerHTML = `<h1>Connect Gmail</h1><p class="sub">Sign in on Google's own page. This app never sees your password and only requests <b>read-only</b> access.</p>${msg}
  <div class="card">${a.connected ? `<div class="row space"><div><span class="pill ok">Connected</span> <b>${esc(a.email || "")}</b></div>
      <button class="btn ghost" data-action="disconnect">Disconnect Gmail</button></div>
      <p class="muted">Disconnecting revokes access at Google and deletes the token stored on this computer.</p>`
    : `${a.message ? `<div class="notice bad">${esc(a.message)}</div>` : ""}
      ${a.has_client_secrets ? "" : `<div class="notice bad">Google OAuth credentials file not found:<br><span class="mono">${esc(a.credentials_path)}</span><br>See the README, section "Google Cloud setup".</div>`}
      <button class="btn" data-action="connect" ${a.has_client_secrets ? "" : "disabled"}>${icon("plug")} Connect Gmail Account</button>`}</div>`;
}
async function scan() {
  [S.settings] = [S.settings || await api("/settings")];
  $("view").innerHTML = `<h1>Scan & Search Inbox</h1><p class="sub">Scans the Inbox only, read-only. Nothing is downloaded until you press Download.</p>
  <div class="card"><div class="row"><input id="q" type="text" class="wide" placeholder='Search subject, body, sender… e.g. Invoice, "Bank Statement"'>
   <select id="field"><option value="all">Everywhere</option><option value="subject">Subject only</option><option value="sender">Sender only</option></select>
   <button class="btn" data-action="scan">${icon("inbox")} Scan Inbox</button>
   <button class="btn ghost" data-action="scan-cancel">Stop</button></div>
   <p class="muted" style="margin:8px 0 0">Leave the search empty to scan every Inbox email that has an attachment.</p></div>
  <div id="scanLive"></div><div id="scanResults"></div>`;
  S.lastScan = null; await loadScanResults();
}
async function loadScanResults() {
  const sc = S.scan; if (!$("scanResults") || !sc.scan_id) return;
  const sum = await api(`/scans/${sc.scan_id}/summary`);
  const exts = S.settings.extensions.join(",");
  const res = await api(`/scans/${sc.scan_id}/emails?ext=${encodeURIComponent(exts)}&include_inline=${S.settings.include_inline}&size=100`);
  const cat = Object.entries(sum.by_category).map(([k,v]) => `<span class="pill">${esc(k)}: ${v}</span>`).join(" ");
  const ext = Object.entries(sum.by_extension).sort((a,b) => b[1]-a[1]).map(([k,v]) => `<span class="pill">.${esc(k)} ${v}</span>`).join(" ");
  $("scanResults").innerHTML = `<div class="card"><h2>Scan summary</h2><div class="grid">
    <div class="stat"><div class="n">${sum.scanned}</div><div class="l">Emails scanned</div></div>
    <div class="stat"><div class="n">${sum.emails_with_attachments}</div><div class="l">With attachments</div></div>
    <div class="stat"><div class="n">${sum.attachments_found}</div><div class="l">Attachments</div></div>
    <div class="stat"><div class="n">${sum.senders}</div><div class="l">Senders</div></div></div>
    <p>${cat}</p><p>${ext}</p>${sum.inline_attachments ? `<p class="muted">${sum.inline_attachments} inline images (signatures/logos) are excluded by default.</p>` : ""}
    ${sum.errors ? `<div class="notice bad">${sum.errors} emails could not be read. See the log file.</div>` : ""}</div>
   <div class="card"><div class="row space"><h2>Matching emails (${res.total_emails}) - selected types: ${S.settings.extensions.map(e => "." + esc(e)).join(" ") || "none"}</h2>
    <a class="btn" href="#/download">Continue to download →</a></div>
    <div class="scroll"><table><tr><th>Received</th><th>Sender</th><th>Subject</th><th>Attachments</th></tr>
    ${res.items.map(e => `<tr><td>${fmtDate(e.received_at)}</td><td>${esc(e.sender_name)}<br><span class="muted">${esc(e.sender_email)}</span></td>
      <td>${esc(e.subject)}</td><td>${e.attachments.map(a => `${esc(a.filename)} <span class="muted">(${fmtBytes(a.size)})</span>`).join("<br>")}</td></tr>`).join("") || `<tr><td colspan="4" class="muted">No matching emails.</td></tr>`}
    </table></div>${res.total_emails > res.items.length ? `<p class="muted">Showing the first ${res.items.length}. All matches are downloaded regardless.</p>` : ""}</div>`;
}
function typeBoxes() {
  const sel = new Set(S.settings.extensions), groups = {};
  S.types.forEach(t => (groups[t.group] = groups[t.group] || []).push(t));
  const known = new Set(S.types.flatMap(t => t.extensions)), custom = S.settings.extensions.filter(e => !known.has(e));
  return Object.entries(groups).map(([g, ts]) => `<div class="group-title">${esc(g)}</div><div class="chips">${ts.map(t =>
    `<label class="chip"><input type="checkbox" data-change="type" data-ext="${t.extensions.join(",")}" ${t.extensions.every(e => sel.has(e)) ? "checked" : ""}>${esc(t.label)}</label>`).join("")}</div>`).join("")
    + (custom.length ? `<div class="group-title">Custom</div><div class="chips">${custom.map(e => `<label class="chip"><input type="checkbox" checked data-change="type" data-ext="${esc(e)}">.${esc(e)}</label>`).join("")}</div>` : "");
}
async function download() {
  S.settings = await api("/settings"); S.types = await api("/file-types");
  const s = S.settings;
  $("view").innerHTML = `<h1>Download Attachments</h1><p class="sub">Choose file types and a folder, then start. Files are grouped into one folder per sender.</p>
  <div class="card"><div class="row space"><h2>File types</h2><div class="row"><button class="btn ghost small" data-action="types-all">Select All</button>
    <button class="btn ghost small" data-action="types-none">Deselect All</button></div></div><div id="types">${typeBoxes()}</div>
    <div class="row" style="margin-top:14px"><input id="custom" type="text" placeholder="Custom extensions: epub, odt">
    <button class="btn ghost" data-action="add-custom">Add</button>
    <label class="chip"><input type="checkbox" id="inline" data-change="inline" ${s.include_inline ? "checked" : ""}>Include inline images</label></div>
    <p id="preview" class="muted" style="margin-bottom:0"></p></div>
  <div class="card"><h2>Destination folder</h2><div class="row"><input id="dir" type="text" class="wide" value="${esc(s.download_dir)}">
    <button class="btn ghost" data-action="pick">Choose Download Folder</button><button class="btn ghost" data-action="check-dir">Check</button></div>
    <p id="dirinfo" class="muted" style="margin-bottom:0"></p></div>
  <div class="card"><h2>Download</h2><div id="dlLive"></div></div><div id="dupes"></div>`;
  refreshPreview(); loadDupes();
}
async function refreshPreview() {
  const el = $("preview"); if (!el) return;
  if (!S.scan.scan_id) { el.textContent = "Run a scan first (Scan & Search)."; return; }
  if (!S.settings.extensions.length) { el.textContent = "No file types selected."; return; }
  const p = await api(`/scans/${S.scan.scan_id}/preview`, "POST", {extensions: S.settings.extensions, include_inline: S.settings.include_inline});
  el.textContent = `${p.attachments} attachments in ${p.emails} emails from ${p.senders} senders (about ${fmtBytes(p.bytes)}) match your selection.`;
}
async function loadDupes() {
  const d = await api("/duplicates"); if (!$("dupes")) return;
  $("dupes").innerHTML = `<div class="card"><h2>Duplicates skipped: ${d.total_duplicates}</h2>${d.items.length ? `<div class="scroll"><table><tr><th>File</th><th>Sender</th><th>Original location</th></tr>
   ${d.items.map(i => `<tr><td>${esc(i.filename)}</td><td>${esc(i.sender_email)}</td><td class="mono">${esc(i.original_location || "")}</td></tr>`).join("")}</table></div>` : `<p class="muted">None yet.</p>`}</div>`;
}
async function history() {
  $("view").innerHTML = `<h1>Download History</h1><p class="sub">Every file, including duplicates and failures.</p>
  <div class="card"><div class="row"><input id="hq" type="text" placeholder="Search file, subject, sender" value="${esc(H.q)}">
   <select id="hsender"></select><select id="hext"></select>
   <select id="hstatus"><option value="">All statuses</option>${["Successfully Downloaded","Skipped Duplicate","Failed","Pending"].map(s => `<option ${H.status===s?"selected":""}>${s}</option>`).join("")}</select>
   <button class="btn ghost" data-action="export">Export CSV</button></div></div>
  <div class="card"><h2>Sessions</h2><div id="sessions"></div></div><div class="card"><div id="hist"></div></div>`;
  await Promise.all([loadHistory(), loadSessions()]);
}
const statusPill = s => `<span class="pill ${{"Successfully Downloaded":"ok","Skipped Duplicate":"warn",Failed:"bad",Pending:"run"}[s] || ""}">${esc(s)}</span>`;
async function loadHistory() {
  const p = new URLSearchParams({q: H.q, sender: H.sender, ext: H.ext, status: H.status, page: H.page});
  const d = await api("/history?" + p); if (!$("hist")) return;
  const opts = (arr, cur, all) => `<option value="">${all}</option>` + arr.map(v => `<option ${v===cur?"selected":""}>${esc(v)}</option>`).join("");
  $("hsender").innerHTML = opts(d.senders, H.sender, "All senders"); $("hext").innerHTML = opts(d.extensions, H.ext, "All types");
  $("hist").innerHTML = `<div class="scroll"><table><tr><th>When</th><th>Sender</th><th>Subject</th><th>File</th><th>Size</th><th>Status</th><th>Details</th></tr>
  ${d.items.map(r => `<tr><td>${fmtDate(r.timestamp)}</td><td>${esc(r.sender_email)}</td><td>${esc(r.subject)}</td><td>${esc(r.filename)}</td><td>${fmtBytes(r.size)}</td>
   <td>${statusPill(r.status)}</td><td>${r.status === "Failed" ? `<span style="color:var(--bad)">${esc(r.error)}</span><br><button class="btn small ghost" data-action="retry-one" data-id="${r.id}">Retry</button>`
     : r.status === "Skipped Duplicate" ? `<span class="muted">Same as:</span> <span class="mono">${esc(r.duplicate_of)}</span>` : `<span class="mono">${esc(r.dest_path || "")}</span>`}
   ${r.retry_status ? `<br><span class="muted">${esc(r.retry_status)}</span>` : ""}</td></tr>`).join("") || `<tr><td colspan="7" class="muted">No history yet.</td></tr>`}</table></div>
  <div class="row space" style="margin-top:10px"><span class="muted">${d.total} records</span><div class="row">
   <button class="btn ghost small" data-action="hprev" ${H.page<=1?"disabled":""}>Previous</button><span>Page ${H.page}</span>
   <button class="btn ghost small" data-action="hnext" ${H.page*d.size>=d.total?"disabled":""}>Next</button></div></div>`;
}
async function loadSessions() {
  const ss = await api("/sessions"); if (!$("sessions")) return;
  $("sessions").innerHTML = `<div class="scroll"><table><tr><th>#</th><th>Started</th><th>Status</th><th>Folder</th><th>Done</th><th>Duplicates</th><th>Failed</th><th></th></tr>
  ${ss.map(x => `<tr><td>${x.id}</td><td>${fmtDate(x.created_at)}</td><td><span class="pill">${esc(x.status)}</span></td><td class="mono">${esc(x.dest_dir)}</td>
   <td>${x.downloaded}/${x.total}</td><td>${x.skipped}</td><td>${x.failed}</td><td>${x.failed ? `<button class="btn small ghost" data-action="retry-session" data-id="${x.id}">Retry failed</button>` : ""}</td></tr>`).join("") || `<tr><td colspan="8" class="muted">No sessions yet.</td></tr>`}</table></div>`;
}
async function settings() {
  const s = S.settings = await api("/settings");
  const sw = (k, label, help) => `<label class="set"><span><b>${label}</b><br><span class="muted">${help}</span></span><input type="checkbox" data-change="setting" data-key="${k}" ${s[k] ? "checked" : ""}></label>`;
  $("view").innerHTML = `<h1>Settings</h1><p class="sub">Saved on this computer.</p><div class="card">
   <label class="set"><span><b>Default download folder</b><br><span class="muted">Change it on the Download page.</span></span><span class="mono">${esc(s.download_dir)}</span></label>
   <label class="set"><span><b>Maximum concurrent downloads</b><br><span class="muted">Higher is faster but may hit Gmail rate limits.</span></span>
     <select data-change="setting" data-key="max_concurrent" data-num="1">${[1,2,3,4,5,6,8].map(n => `<option ${s.max_concurrent===n?"selected":""}>${n}</option>`).join("")}</select></label>
   ${sw("include_inline", "Include inline images", "Signature logos and embedded pictures.")}
   ${sw("detect_duplicates", "Duplicate detection (SHA-256)", "Skip files whose content was already downloaded.")}
   ${sw("organize_by_sender", "Organize into sender folders", "One folder per sender email address.")}
   ${sw("validate_content", "Verify file content matches extension", "Rejects e.g. an .exe renamed to .pdf. Not a virus scan.")}
   ${sw("auto_recover", "Automatic session recovery", "Restore interrupted downloads as Paused after a restart.")}
   <label class="set"><span><b>Dark theme</b></span><input type="checkbox" data-change="theme" ${s.theme === "dark" ? "checked" : ""}></label></div>`;
}

// ---------------------------------------------------------------- live blocks
function scanLive() {
  const s = S.scan; if (!s.scan_id) return `<p class="muted">No scan yet.</p>`;
  const pct = s.total ? Math.round(100 * s.scanned / s.total) : (s.status === "completed" ? 100 : 0), run = s.status === "running";
  return `<div class="card"><div class="row space"><h2>${run ? (s.phase === "listing" ? "Finding emails…" : "Scanning…") : "Scan " + esc(s.status)}</h2><span class="pill ${run ? "run" : s.status === "completed" ? "ok" : "bad"}">${esc(s.status)}</span></div>
   <div class="bar ${run ? "live" : ""}"><div style="width:${pct}%"></div></div>
   <div class="row"><span>Found <b>${s.total}</b></span><span>Scanned <b>${s.scanned}</b></span><span>Remaining <b>${s.remaining}</b></span>
   <span>With attachments <b>${s.emails_with_attachments}</b></span><span>Attachments <b>${s.attachments_found}</b></span></div>
   ${s.error ? `<div class="notice bad" style="margin-top:10px">${esc(s.error)}</div>` : ""}</div>`;
}
function dlLive() {
  const d = S.dl; if (!d.session_id) return `<p class="muted">No download session yet. Choose file types and press Start.</p>${btns(d)}`;
  const cls = {running:"run", paused:"warn", completed:"ok", cancelled:"bad", failed:"bad"}[d.status] || "";
  return `<div class="row space"><b>Session #${d.session_id}</b><span class="pill ${cls}">${esc(d.status)}${d.pausing ? " (finishing current file)" : ""}</span></div>
   <div class="bar ${d.status === "running" && d.active ? "live" : ""}"><div style="width:${d.percent}%"></div></div>
   <div class="row"><b>${d.percent}%</b><span>Downloaded <b>${d.downloaded}</b> / ${d.total}</span><span>Skipped <b>${d.skipped}</b></span>
   <span>Failed <b style="color:${d.failed ? "var(--bad)" : "inherit"}">${d.failed}</b></span><span>Remaining <b>${d.remaining}</b></span></div>
   <p class="muted" style="margin:8px 0">${d.current_file ? `Current: <b>${esc(d.current_file)}</b> from ${esc(d.current_sender)} · ` : ""}Speed ${fmtBytes(d.speed_bps)}/s · ETA ${fmtDur(d.eta_seconds)}</p>
   ${d.error ? `<div class="notice bad">${esc(d.error)}</div>` : ""}${btns(d)}`;
}
function btns(d) {
  const run = d.status === "running", pau = d.status === "paused", act = d.active || run || pau;
  return `<div class="row"><button class="btn ok" data-action="start" ${d.active ? "disabled" : ""}>Start Download</button>
   <button class="btn warn" data-action="pause" ${d.active && run ? "" : "disabled"}>Pause</button>
   <button class="btn" data-action="resume" ${pau ? "" : "disabled"}>Resume</button>
   <button class="btn danger" data-action="cancel" ${act ? "" : "disabled"}>Cancel</button>
   ${d.failed && !d.active ? `<button class="btn ghost" data-action="retry-session" data-id="${d.session_id}">Retry ${d.failed} failed</button>` : ""}</div>`;
}
function updateLive() {
  if ($("scanLive")) $("scanLive").innerHTML = scanLive();
  if ($("dlLive")) $("dlLive").innerHTML = dlLive();
  if ($("dashLive")) $("dashLive").innerHTML = `${S.dl.session_id ? `<p>Download session #${S.dl.session_id}: <b>${esc(S.dl.status)}</b> - ${S.dl.downloaded}/${S.dl.total} files</p>` : ""}
    ${S.scan.scan_id ? `<p>Last scan: <b>${esc(S.scan.status)}</b> - ${S.scan.scanned}/${S.scan.total} emails, ${S.scan.attachments_found} attachments</p>` : `<p class="muted">Nothing has run yet.</p>`}`;
}
function connectEvents() {
  const es = new EventSource("/api/events?token=" + encodeURIComponent(TOKEN));
  es.onmessage = ev => {
    const d = JSON.parse(ev.data), prev = S.scan.status, prevId = S.scan.scan_id;
    S.scan = d.scan; S.dl = d.download; updateLive();
    if ((prev === "running" && S.scan.status !== "running") || prevId !== S.scan.scan_id && S.scan.status !== "running") {
      if (route() === "scan") guard(loadScanResults)();
    }
  };
}

// ---------------------------------------------------------------- actions
const saveSettings = patch => api("/settings", "PUT", patch).then(s => { S.settings = s; return s; });
const actions = {
  "toggle-theme": guard(async () => { const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark"; await saveSettings({theme: t}); applyTheme(t); }),
  connect: guard(async () => { const r = await api("/auth/login", "POST"); location.href = r.auth_url; }),
  disconnect: guard(async () => { if (!confirm("Disconnect Gmail and delete the stored token?")) return; await api("/auth/disconnect", "POST"); toast("Disconnected"); render(); }),
  scan: guard(async () => { await api("/scans", "POST", {text: $("q").value, field: $("field").value}); $("scanResults").innerHTML = ""; toast("Scan started"); }),
  "scan-cancel": guard(() => api("/scans/cancel", "POST")),
  "types-all": guard(async () => { await saveSettings({extensions: S.types.flatMap(t => t.extensions).concat(customExts())}); $("types").innerHTML = typeBoxes(); refreshPreview(); }),
  "types-none": guard(async () => { await saveSettings({extensions: []}); $("types").innerHTML = typeBoxes(); refreshPreview(); }),
  "add-custom": guard(async () => { const v = $("custom").value.split(/[,\s]+/).filter(Boolean);
    await saveSettings({extensions: [...S.settings.extensions, ...v]}); $("custom").value = ""; $("types").innerHTML = typeBoxes(); refreshPreview(); }),
  pick: guard(async () => { const r = await api("/folder/pick", "POST"); if (r.path) { $("dir").value = r.path; await actions["check-dir"](); } }),
  "check-dir": guard(async () => { const r = await api("/folder/validate", "POST", {path: $("dir").value});
    await saveSettings({download_dir: r.path}); $("dirinfo").textContent = `OK - writable, ${fmtBytes(r.free_bytes)} free.`; }),
  start: guard(async () => {
    if (!S.scan.scan_id) throw new Error("Run a scan first.");
    await saveSettings({download_dir: $("dir").value});
    await api("/downloads/start", "POST", {scan_id: S.scan.scan_id}); toast("Download started"); }),
  pause: guard(() => api("/downloads/pause", "POST")),
  resume: guard(() => api("/downloads/resume", "POST", {session_id: S.dl.session_id})),
  cancel: guard(async () => { if (confirm("Cancel the download? Files already saved are kept.")) await api("/downloads/cancel", "POST", {session_id: S.dl.session_id}); }),
  "retry-session": guard(async el => { await api(`/downloads/${el.dataset.id}/retry-failed`, "POST"); toast("Retrying failed downloads"); }),
  "retry-one": guard(async el => { await api(`/history/${el.dataset.id}/retry`, "POST"); toast("Retrying"); }),
  export: guard(async () => { const p = new URLSearchParams({q: H.q, sender: H.sender, ext: H.ext, status: H.status});
    const r = await fetch("/api/history/export.csv?" + p, {headers: {"X-App-Token": TOKEN}}); if (!r.ok) throw new Error("Export failed");
    const a = document.createElement("a"); a.href = URL.createObjectURL(await r.blob()); a.download = "download_history.csv"; a.click(); URL.revokeObjectURL(a.href); }),
  hprev: guard(() => { H.page--; return loadHistory(); }), hnext: guard(() => { H.page++; return loadHistory(); }),
};
const customExts = () => { const known = new Set(S.types.flatMap(t => t.extensions)); return S.settings.extensions.filter(e => !known.has(e)); };
document.addEventListener("click", e => { const el = e.target.closest("[data-action]"); if (el && actions[el.dataset.action]) { e.preventDefault(); actions[el.dataset.action](el); } });
document.addEventListener("change", guard(async e => {
  const el = e.target, kind = el.dataset.change;
  if (el.id === "hsender") { H.sender = el.value; H.page = 1; return loadHistory(); }
  if (el.id === "hext") { H.ext = el.value; H.page = 1; return loadHistory(); }
  if (el.id === "hstatus") { H.status = el.value; H.page = 1; return loadHistory(); }
  if (kind === "type") { const set = new Set(S.settings.extensions);
    el.dataset.ext.split(",").forEach(x => el.checked ? set.add(x) : set.delete(x));
    await saveSettings({extensions: [...set]}); $("types").innerHTML = typeBoxes(); refreshPreview(); }
  else if (kind === "inline") { await saveSettings({include_inline: el.checked}); refreshPreview(); }
  else if (kind === "setting") { await saveSettings({[el.dataset.key]: el.dataset.num ? +el.value : el.checked}); toast("Saved"); }
  else if (kind === "theme") { const t = el.checked ? "dark" : "light"; await saveSettings({theme: t}); applyTheme(t); }
}));
let hTimer; document.addEventListener("input", e => { if (e.target.id === "hq") { clearTimeout(hTimer); hTimer = setTimeout(guard(() => { H.q = e.target.value; H.page = 1; return loadHistory(); }), 300); } });
function applyTheme(t) { document.documentElement.dataset.theme = t; $("themeBtn").textContent = t === "dark" ? "Light mode" : "Dark mode"; }

(async function init() {
  try { S.settings = await api("/settings"); S.types = await api("/file-types"); applyTheme(S.settings.theme);
        S.scan = await api("/scans/latest"); S.dl = await api("/downloads/current"); } catch (e) { toast(e.message, true); }
  connectEvents(); render();
})();
