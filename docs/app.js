/* awesomecontents · YASGU Studio. Local mode: live /api. Cloud mode (GitHub Pages): read-only data/*.json. */
const VERSION = "6";
const VIEWS = [["home", "⌂", "Today"], ["review", "▶", "Review"], ["queue", "☰", "Queue"], ["previews", "◧", "Previews"], ["stats", "▲", "Stats"], ["settings", "⚙", "Settings"]];
let S = null, VIEW = (location.hash || "#home").slice(1), SEL = null, FILTER = "all", MODE = "local", POLL = null;
const BUSY = new Set();
const $ = (id) => document.getElementById(id);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const STATUS = {
  needs_preview: ["Preview not published", "warn"],
  pending_approval: ["Needs your approval", "pending"], approved: ["Approved · ready to upload", "ok"],
  rejected: ["Rejected", "bad"], needs_regenerate: ["Waiting for re-render", "warn"],
  needs_link_check: ["Link check needed", "link"], uploading: ["Uploading…", "pending"], uploaded_private: ["On YouTube", "done"],
};

function toast(msg, kind = "info", ms = 4500) {
  const t = document.createElement("div");
  t.className = "toast " + kind;
  t.textContent = msg;
  $("toasts").appendChild(t);
  setTimeout(() => t.remove(), kind === "error" ? Math.max(ms, 8000) : ms);
}

async function api(path, method = "GET", body = null) {
  const url = path + (method === "GET" ? (path.includes("?") ? "&" : "?") + "_=" + Date.now() : "");
  const r = await fetch(url, { method, cache: "no-store", headers: { "Content-Type": "application/json" }, body: body ? JSON.stringify(body) : null });
  let j = null;
  try { j = await r.json(); } catch (e) { throw new Error("Server sent an unreadable reply (HTTP " + r.status + ")"); }
  if (j && j.ok === false) throw new Error(j.error || "Request failed");
  if (!r.ok) throw new Error((j && (j.error || j.detail)) || "HTTP " + r.status);
  return j;
}

async function load() {
  const previous = S;
  try {
    if (/\.github\.io$/.test(location.hostname)) throw new Error("GitHub Pages mode");
    S = await api("/api/state");
    MODE = "local";
  } catch (e) {
    try {
      const g = async (n, d) => { try { const r = await fetch("data/" + n + ".json?_=" + Date.now(), { cache: "no-store" }); return r.ok ? await r.json() : d; } catch (x) { return d; } };
      const atomic = await g("state", null);
      if (atomic && Array.isArray(atomic.items)) { S = atomic; MODE = "cloud"; }
      else {
      const [its, budget, niches, config, meta] = await Promise.all([g("queue", null), g("budget", {}), g("niches", []), g("config", {}), g("meta", {})]);
      if (!Array.isArray(its)) throw new Error("no cloud data");
      S = { mode: "cloud", items: its, budget, niches, config, channel: meta.channel || "awesomecontents", updated: meta.updated, repo: meta.repository };
      MODE = "cloud"; }
    } catch (x) { S = null; }
  }
  if (!S) {
    $("view").innerHTML = '<div class="card note error">Dashboard data is unavailable. Check GitHub Pages deployment and press Refresh.</div>';
    throw new Error("Dashboard data unavailable");
  }
  const playing = Array.from(document.querySelectorAll("video")).some(v => !v.paused && !v.ended);
  if (!playing && (!previous || JSON.stringify(previous) !== JSON.stringify(S))) render();
  clearTimeout(POLL);
  if (MODE === "cloud") POLL = setTimeout(() => load().catch(() => {}), 30000);
  else if (items().some((i) => i.status === "uploading")) POLL = setTimeout(() => load().catch(() => {}), 3000);
}

const items = () => (S && S.items) || [];

function pickCurrent() {
  const q = items();
  const chosen = SEL && q.find((i) => i.id === SEL);
  if (chosen) return chosen;
  for (const st of ["uploading", "pending_approval", "approved", "needs_link_check", "needs_regenerate"]) {
    const f = q.find((i) => i.status === st);
    if (f) return f;
  }
  return q[q.length - 1] || null;
}

function badge(st) { const [t, c] = STATUS[st] || [st, "pending"]; return `<span class="badge ${c}">${esc(t)}</span>`; }
function fmtDur(s) { return s ? Math.round(s) + "s" : "-"; }

function copyField(label, value, mono) {
  return `<div class="field"><div class="field-head"><span class="field-label">${esc(label)}</span><button class="copy-btn" data-act="copy" data-val="${esc(value)}">Copy</button></div><div class="field-value ${mono ? "mono" : ""}">${esc(value) || "-"}</div></div>`;
}

function linkForm(i) {
  return `<div class="link-form"><div class="row"><input id="link-${esc(i.id)}" placeholder="YouTube video id or link" autocomplete="off"><button class="btn violet" data-act="link" data-id="${esc(i.id)}">Link</button></div><div class="small">Linking never uploads anything.</div></div>`;
}

function actionsFor(i) {
  const a = (act, label, cls) => `<button class="btn ${cls}" data-act="${act}" data-id="${esc(i.id)}">${label}</button>`;
  const st = i.status;
  if (st === "needs_preview") return '<div class="note warn">Preview not available. Check the daily render workflow; upload is blocked.</div>'+a("regenerate","Retry render","ghost");
  if (st === "pending_approval" && MODE === "cloud") return a("approvepublish", "Approve & publish", "ok") + a("regenerate", "Regenerate", "ghost") + a("reject", "Reject", "danger-soft");
  if (st === "pending_approval") return `<div class="action-grid">${a("approve", "✓ Approve", "ok")}${a("regenerate", "↻ Regenerate", "ghost")}${a("reject", "✕ Reject", "danger-soft")}</div>`;
  if (st === "approved") return `<div class="action-grid">${a("upload", "⬆ Upload public", "primary")}${a("regenerate", "↻ Regenerate", "ghost")}${a("reject", "✕ Reject", "danger-soft")}</div>`;
  if (st === "rejected") return `<div class="action-grid">${a("regenerate", "↻ Regenerate", "ghost")}</div>`;
  if (st === "needs_regenerate") return `<div class="note warn">Waiting for the next render run. Reject it if you do not want it.</div><div class="action-grid">${a("reject", "✕ Reject", "danger-soft")}</div>`;
  if (st === "uploading") {
    const p = S.upload_progress;
    const pct = p && p.percent != null ? p.percent : null;
    return `<div class="note info">Uploading to YouTube${pct != null ? " · " + pct + "%" : ""}. The workflow completes independently. Refresh the dashboard for updates.</div>`
      + (pct != null ? `<div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>` : "");
  }
  if (st === "needs_link_check") return `<div class="note warn">YouTube may already have this video, so uploading again is blocked. Paste the existing video id or link below.</div>${linkForm(i)}`;
  if (st === "uploaded_private") return `<a class="btn ok-soft" target="_blank" rel="noopener" href="${esc(i.youtube_url || "https://www.youtube.com/watch?v=" + i.youtube_video_id)}">Open on YouTube ↗</a>`;
  return "";
}

function alerts(i) {
  let h = "";
  if (i.upload_error) h += `<div class="note error"><b>Upload problem:</b> ${esc(i.upload_error)}</div>`;
  if (i.upload_note && i.status !== "uploaded_private" && i.status !== "approved") h += `<div class="note warn">${esc(i.upload_note)}</div>`;
  if (i.checks && i.checks.failed && i.checks.failed.length) h += `<div class="note error">Quality check failed: ${esc(i.checks.failed.join(", "))}</div>`;
  return h;
}

function player(i) {
  const src = i.preview_url || i.video_url;
  if (src) return `<div class="player-frame"><video src="${esc(src)}" controls playsinline preload="metadata"></video></div>`;
  return `<div class="player-frame"><div class="thumb-fallback"><b>${esc(i.topic)}</b><span>${MODE === "cloud" ? "No preview has been published to GitHub yet." : "Video file not found."}</span></div></div>`;
}

function qualityList(i) {
  const c = (i.checks && i.checks.checks) || {};
  const rows = Object.keys(c);
  if (!rows.length) return '<div class="muted">No quality data.</div>';
  return `<div class="quality-list">${rows.map((k) => `<div class="q-row"><span>${esc(k.replace(/_/g, " "))}</span><span class="${c[k] ? "q-pass" : "q-fail"}">${c[k] ? "PASS" : "FAIL"}</span></div>`).join("")}</div>`;
}

function reviewCard(i) {
  const m = i.metadata || {};
  const thumb = i.thumb_local_url || i.thumbnail_url;
  return `<div class="review-layout"><div class="review-media">${player(i)}
    <div class="card"><h3>Thumbnail</h3>${thumb
      ? `<div class="thumb-preview"><img src="${esc(thumb)}" alt="thumbnail"></div>`
      : `<div class="thumb-preview"><div class="thumb-fallback"><b>${esc(m.thumbnail_text || i.topic)}</b><span>Thumbnail not rendered yet</span></div></div>`}</div></div>
    <div class="side-stack"><div class="card actions-card"><div class="card-head"><h2>${esc(i.topic)}</h2>${badge(i.status)}</div>
      <div class="chips"><span class="chip niche">${esc(i.niche)}</span><span class="chip">${esc(i.language || "-")}</span><span class="chip">${esc(i.voice || "-")}</span><span class="chip">${fmtDur(i.duration)}</span><span class="chip">Views ${esc(i.views ?? "-")}</span></div>
      ${alerts(i)}${actionsFor(i)}</div>
    <div class="card"><h3>YouTube metadata</h3>${copyField("Title", m.title)}${copyField("Description", m.description, true)}${copyField("Hashtags", (m.hashtags || []).join(" "))}${copyField("Tags", (m.tags || []).join(", "))}${copyField("Thumbnail text", m.thumbnail_text)}${copyField("Watermark", m.watermark)}
      <details class="script-box field"><summary>Script</summary><div class="field-value">${esc(i.script)}</div></details></div>
    <div class="card"><h3>Quality gates</h3>${qualityList(i)}</div></div></div>`;
}

function budgetCard() {
  const b = S.budget || {};
  const used = b.used_minutes ?? 0, left = b.left_minutes ?? 0, tot = used + left || 1;
  return `<div class="card"><div class="card-head"><h2>5-hour budget</h2></div><div class="budget-stats"><div><div class="budget-big">${esc(Math.round(left))} min</div><div class="small">left today</div></div><div class="small">used ${esc(Math.round(used))} min · videos ${esc(b.videos_today ?? 0)}/${esc(b.daily_video_target ?? 1)}</div></div><div class="bar-track"><div class="bar-fill" style="width:${Math.min(100, used / tot * 100)}%"></div></div></div>`;
}

function killCard() {
  const on = !!(S.budget || {}).kill_switch;
  return `<div class="card"><div class="kill-row"><div><h3><span class="dot ${on ? "off" : "on"}"></span>Kill switch ${on ? "ON" : "off"}</h3><div class="small">${on ? "All runs and uploads are blocked." : "Pipeline may run."}</div></div><button class="btn ${on ? "ok" : "danger-soft"}" data-act="killtoggle">${on ? "Resume" : "STOP ALL"}</button></div></div>`;
}

function nichesBars() {
  const n = (S.niches || []).slice();
  if (!n.length) return '<div class="muted">No views synced yet. Upload a video, then press Sync views.</div>';
  const max = Math.max(1, ...n.map((x) => x.total_views));
  return `<div class="bars">${n.map((x, k) => `<div class="bar-row ${k === 0 && x.total_views > 0 ? "winner" : ""}"><span class="bar-name">${esc(x.niche)}</span><div class="bar-track2"><div class="bar-fill2" style="width:${x.total_views / max * 100}%"></div></div><span class="bar-val">${esc(x.total_views)}</span></div>`).join("")}</div>`;
}

function vHome() {
  const i = pickCurrent();
  const state = S.last_render || {};
  const repo = repoUrl();
  const run = repo && /^\d+$/.test(String(state.run_id || "")) ? repo + "/actions/runs/" + state.run_id : null;
  const diag = state.message ? `<div class="card note ${state.status?.startsWith("failed") ? "error" : "info"}"><b>Latest render:</b> ${esc(state.message)} ${run ? `<a href="${esc(run)}" target="_blank" rel="noopener">View run</a>` : ""}</div>` : "";
  if (!i) return `<div class="home-grid"><div class="side-stack"><div class="card empty-state"><div class="big">🎬</div><b>No video ready yet</b><span>GitHub prepares one Short daily at 8:00 AM IST. Nothing publishes until you approve.</span><button class="btn primary" data-act="rendernow">Render a Short now</button></div>${diag}</div><div class="side-stack">${budgetCard()}${killCard()}</div></div>`;
  const hint = { pending_approval: "Watch it, then approve and publish when satisfied.", approved: "Approved. Press Upload public when you are ready.", uploaded_private: "This one is live.", needs_link_check: "Link the existing YouTube video." }[i.status] || "";
  const src = i.preview_url || i.video_url;
  return `<div class="home-grid"><div class="card hero-card"><div class="hero-media">${src ? `<video src="${esc(src)}" controls playsinline preload="metadata"></video>` : `<div class="empty-media thumb-fallback"><b>${esc(i.topic)}</b></div>`}</div>
    <div class="hero-info"><div class="card-head">${badge(i.status)}<span class="chip niche">${esc(i.niche)}</span></div><h2>${esc(i.topic)}</h2><div class="muted">${esc(hint)}</div>${alerts(i)}${actionsFor(i)}
    <button class="btn ghost" data-act="open" data-id="${esc(i.id)}">Full review →</button></div></div>
    <div class="side-stack">${diag}${budgetCard()}${killCard()}<div class="card"><h2>Views per niche</h2>${nichesBars()}</div></div></div>`;
}

function vReview() {
  const q = items();
  if (!q.length) return vHome();
  const cur = pickCurrent();
  return `<div class="selector">${q.map((i) => `<button class="sel-chip ${i.id === cur.id ? "active" : ""}" data-act="open" data-id="${esc(i.id)}">${esc(i.topic)}</button>`).join("")}</div>${reviewCard(cur)}`;
}

function vQueue() {
  const f = ["all", "pending_approval", "approved", "uploading", "needs_link_check", "uploaded_private", "rejected"];
  const q = items().filter((i) => FILTER === "all" || i.status === FILTER);
  const chips = `<div class="filter-row">${f.map((x) => `<button class="sel-chip ${x === FILTER ? "active" : ""}" data-act="filter" data-val="${x}">${esc(x === "all" ? "All" : (STATUS[x] || [x])[0])}</button>`).join("")}</div>`;
  if (!q.length) return chips + '<div class="card empty-state"><div class="big">☰</div><b>Nothing here</b><span>No items match this filter.</span></div>';
  return chips + `<div class="q-grid">${q.map((i) => `<div class="card q-card"><div class="q-thumb">${i.thumb_local_url || i.thumbnail_url ? `<img src="${esc(i.thumb_local_url || i.thumbnail_url)}" alt="">` : `<div class="play-big">▶</div>`}<span class="dur">${fmtDur(i.duration)}</span></div><div class="q-title">${esc(i.topic)}</div><div class="q-meta">${badge(i.status)}<span class="chip niche">${esc(i.niche)}</span></div><div class="row"><button class="btn ghost sm block" data-act="open" data-id="${esc(i.id)}">Open</button></div></div>`).join("")}</div>`;
}

function vStats() {
  const q = items(), up = q.filter((i) => i.youtube_video_id), views = up.reduce((a, i) => a + (i.views || 0), 0);
  const top = (S.niches || [])[0];
  return `<div class="stats-row"><div class="card stat-card"><div class="stat-label">Videos</div><div class="stat-value">${q.length}</div></div><div class="card stat-card"><div class="stat-label">On YouTube</div><div class="stat-value">${up.length}</div></div><div class="card stat-card"><div class="stat-label">Views</div><div class="stat-value">${views}</div></div><div class="card stat-card"><div class="stat-label">Best niche</div><div class="stat-value">${esc(top && top.total_views > 0 ? top.niche : "-")}</div></div></div>
  <div class="card"><div class="card-head"><h2>Views per niche</h2><button class="btn violet sm" data-act="sync">Sync views</button></div>${nichesBars()}<div class="small">The niche with the most views wins and gets more videos.</div></div>`;
}

function repoUrl() {
  if (S && /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(S.repo || "")) return "https://github.com/" + S.repo;
  const m = location.hostname.match(/^(.+)\.github\.io$/);
  const p = location.pathname.split("/")[1];
  return m && p ? `https://github.com/${m[1]}/${p}` : null;
}

function vSettings() {
  const c = S.config || {}, up = c.upload || {}, v = c.video || {};
  const kv = (k, val) => `<div class="kv-row"><span class="kv-key">${esc(k)}</span><span class="kv-val">${esc(val)}</span></div>`;
  const repo = repoUrl();
  return `<div class="card"><h2>Channel and pipeline</h2><div class="kv">${kv("Channel", S.channel)}${kv("Mode", MODE === "local" ? "Local (live)" : "GitHub-hosted (actions via GitHub)")}${kv("Upload privacy", up.mode)}${kv("Approval required", up.require_approval)}${kv("Videos per day", c.daily_video_target)}${kv("Daily limit (hours)", c.daily_run_limit_hours)}${kv("Video length", (v.min_seconds || "") + "-" + (v.max_seconds || "") + " s")}${kv("Languages", (c.languages || []).join(", "))}${kv("Niches (test)", (c.niches_test || []).join(", "))}${kv("Watermark", v.watermark_text)}${kv("Version", "app " + VERSION + (S.app_version ? " · server " + S.app_version : ""))}</div></div>
  <div class="card"><h2>Actions</h2><div class="action-grid"><button class="btn primary" data-act="rendernow">Render a Short</button><button class="btn ghost" data-act="verifyconnection">Check YouTube connection</button><button class="btn violet" data-act="sync">Sync views</button><button class="btn ghost" data-act="refresh">Refresh</button><button class="btn danger-soft" data-act="killtoggle">${(S.budget || {}).kill_switch ? "Resume" : "STOP ALL"}</button></div>
  ${repo ? `<div class="link-grid"><a class="btn ghost" target="_blank" rel="noopener" href="${repo}/actions/workflows/director-make.yml">New video ↗</a><a class="btn ghost" target="_blank" rel="noopener" href="${repo}/actions/workflows/upload-approved.yml">Upload approved ↗</a></div>` : ""}</div>${budgetCard()}`;
}

function render() {
  if (!VIEWS.find((v) => v[0] === VIEW)) VIEW = "home";
  const pend = items().filter((i) => i.status === "pending_approval").length;
  $("nav-side").innerHTML = VIEWS.map((v) => `<button class="nav-item ${v[0] === VIEW ? "active" : ""}" data-act="nav" data-val="${v[0]}"><span class="nav-ico">${v[1]}</span>${v[2]}${v[0] === "review" && pend ? `<span class="nav-badge">${pend}</span>` : ""}</button>`).join("");
  $("nav-bottom").innerHTML = VIEWS.map((v) => `<button class="bnav-item ${v[0] === VIEW ? "active" : ""}" data-act="nav" data-val="${v[0]}"><span class="bnav-ico">${v[1]}</span><span>${v[2]}</span></button>`).join("");
  const titles = { home: "Today", review: "Review", queue: "Queue", previews: "Director previews", stats: "Analytics", settings: "Settings" };
  $("page-title").textContent = titles[VIEW];
  $("page-sub").textContent = "Channel " + (S.channel || "awesomecontents") + " · " + (MODE === "local" ? "live" : "cloud view");
  const b = S.budget || {};
  $("side-budget").innerHTML = `<b>${esc(Math.round(b.left_minutes ?? 0))} min</b> left today<br>${b.kill_switch ? "Kill switch ON" : "Kill switch off"}`;
  const pill = $("mode-pill");
  pill.textContent = MODE === "local" ? "● Live local" : "GitHub cloud · secure actions";
  pill.className = "mode-pill" + (MODE === "local" ? " live" : "");
  $("btn-kill").textContent = b.kill_switch ? "▶ RESUME" : "■ STOP ALL";
  $("ver").textContent = "v" + VERSION;
  const fn = { home: vHome, review: vReview, queue: vQueue, previews: window.vPreviews || (() => ""), stats: vStats, settings: vSettings }[VIEW];
  $("view").innerHTML = fn();
  if (VIEW === "previews" && window.mountPreviews) window.mountPreviews($("pv-root"));
}

/* Run one action: disable the button, show loading text, toast the result or the error, refresh state. */
async function run(btn, loadingText, fn, okMsg) {
  const key = (btn.dataset.act || "x") + (btn.dataset.id || "");
  if (BUSY.has(key)) return;
  BUSY.add(key);
  const old = btn.innerHTML;
  btn.disabled = true;
  btn.innerHTML = "⏳ " + loadingText;
  try {
    const r = await fn();
    if (okMsg) toast(typeof okMsg === "function" ? okMsg(r) : okMsg, "ok");
  } catch (e) {
    toast(e.message || String(e), "error");
  } finally {
    BUSY.delete(key);
    try { await load(); } catch (e) {} finally { btn.disabled = false; btn.innerHTML = old; }
  }
}

/* Cloud (GitHub Pages) has no server and no secrets. Actions open the matching GitHub Actions workflow instead. */
function cloudRedirect(workflow, msg, fields = {}) {
  if (MODE !== "cloud") return false;
  const repo = repoUrl();
  if (!repo) { toast("Repository not detected. Open GitHub Actions in your repository.", "error"); return true; }
  const dialog = document.createElement("dialog");
  dialog.className = "workflow-dialog";
  const title = document.createElement("h2"); title.textContent = "Continue in GitHub"; dialog.append(title);
  const p = document.createElement("p"); p.textContent = msg; dialog.append(p);
  Object.entries(fields).forEach(([key, val]) => {
    const row = document.createElement("div"); row.className = "workflow-field";
    const label = document.createElement("label"); label.textContent = key;
    const input = document.createElement("input"); input.value = val; input.readOnly = true;
    const copy = document.createElement("button"); copy.className = "btn ghost"; copy.textContent = "Copy";
    copy.addEventListener("click", () => navigator.clipboard.writeText(val).then(() => toast("Copied", "ok"), () => input.select()));
    row.append(label, input, copy); dialog.append(row);
  });
  const help = document.createElement("p"); help.textContent = "Open Run workflow, use the values above, and confirm. GitHub handles authentication; this website stores no write tokens."; dialog.append(help);
  const link = document.createElement("a"); link.className = "btn primary"; link.href = repo + "/actions/workflows/" + workflow; link.target = "_blank"; link.rel = "noopener"; link.textContent = "Open workflow";
  const close = document.createElement("button"); close.className = "btn ghost"; close.textContent = "Close"; close.addEventListener("click", () => dialog.close());
  dialog.append(link, close); document.body.append(dialog); dialog.addEventListener("close", () => dialog.remove()); dialog.showModal(); return true;
}

document.addEventListener("click", (ev) => {
  const btn = ev.target.closest("[data-act]");
  if (!btn) return;
  const act = btn.dataset.act, id = btn.dataset.id, val = btn.dataset.val;
  if (act === "nav") { VIEW = val; location.hash = val; render(); window.scrollTo(0, 0); }
  else if (act === "open") { SEL = id; VIEW = "review"; location.hash = "review"; render(); window.scrollTo(0, 0); }
  else if (act === "filter") { FILTER = val; render(); }
  else if (act === "refresh") run(btn, "Refreshing…", async () => {}, "Refreshed");
  else if (act === "copy") { navigator.clipboard.writeText(val).then(() => toast("Copied", "ok", 1500), () => toast("Copy blocked by the browser", "error")); }
  else if (act === "kill" || act === "killtoggle") {
    if (MODE === "cloud") { const action=(S.budget||{}).kill_switch ? "resume" : "stop"; cloudRedirect("cloud-control.yml", "Choose action " + action + ". To stop an active job, cancel it in GitHub Actions.", {"action": action}); return; }
    const on = !((S.budget || {}).kill_switch);
    run(btn, on ? "Stopping…" : "Resuming…", () => api("/api/kill", "POST", { on }), on ? "STOP ALL is ON. Nothing runs or uploads." : "Kill switch off. Pipeline may run.");
  }
  else if (act === "verifyconnection") { cloudRedirect("verify-connection.yml", "Verify your YouTube channel. Nothing will upload."); }
  else if (act === "rendernow") {
    cloudRedirect("director-make.yml", "Run workflow to make a new video for review. No upload will happen.");
  }
  else if (act === "approvepublish") {
    if (MODE === "cloud") cloudRedirect("upload-approved.yml", "Confirm that you watched the preview, then tick approve_reviewed.", {"item_id": id, "approve_reviewed": "true"});
  }
  else if (act === "sync") {
    if (cloudRedirect("sync-views.yml", "Run the Sync YouTube Views workflow.")) return;
    run(btn, "Syncing…", () => api("/api/sync_views", "POST", {}), (r) => "Views synced for " + ((r.result || {}).updated || 0) + " video(s)");
  }
  else if (["approve", "reject", "regenerate"].includes(act)) {
    if (MODE === "cloud") { location.href = "./"; return; } // decisions now happen on the director screen (queue-action.yml retired)
    run(btn, "Working…", () => api(`/api/items/${id}/${act}`, "POST", {}), { approve: "Approved. Upload is now unlocked.", reject: "Rejected.", regenerate: "Marked for re-render." }[act]);
  }
  else if (act === "upload") {
    if (cloudRedirect("upload-approved.yml", "Upload the previously approved item.", {"item_id": id})) return;
    if (!confirm("Upload this video PUBLIC to awesomecontents on YouTube now?")) return;
    run(btn, "Uploading… keep this open", () => api(`/api/items/${id}/upload`, "POST", {}), (r) => "Uploaded. " + ((r.result && r.result.url) || ""));
  }
  else if (act === "link") {
    if (MODE === "cloud") {
      const value = (($("link-" + id) || {}).value || "").trim();
      if (!value) { toast("Paste the existing YouTube ID or URL first.", "error"); return; }
      cloudRedirect("upload-approved.yml", "Link an existing YouTube video. No new upload.", {"item_id": id, "link_youtube_id": value});
      return;
    }
    const inp = $("link-" + id), v = inp && inp.value.trim();
    if (!v) { toast("Paste a YouTube video id or link first.", "error"); if (inp) inp.focus(); return; }
    run(btn, "Linking…", () => api(`/api/items/${id}/link`, "POST", { youtube_id: v }), "Linked to YouTube. Nothing was uploaded.");
  }
});

window.addEventListener("hashchange", () => {
  const h = location.hash.slice(1);
  if (h && h !== VIEW && VIEWS.find((v) => v[0] === h)) { VIEW = h; if (S) render(); }
});
if ("serviceWorker" in navigator && /\.github\.io$/.test(location.hostname)) navigator.serviceWorker.register("sw.js").catch(() => {});
load().catch((e) => toast(e.message, "error"));
