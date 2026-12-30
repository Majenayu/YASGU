/* Director previews: side-by-side players, metadata, independent Approve & Upload / Reject / Regenerate.
   Works from the local dashboard (same origin) and from GitHub Pages (private HTTPS backend chosen at runtime).
   Holds no credentials: the owner token is sent once to /api/auth/login; only a short-lived session token and a CSRF
   token are kept, in sessionStorage. Nothing is uploaded unless the owner confirms the dialog for that one preview. */
(function () {
  "use strict";
  const BASE_KEY = "yasgu.previews.backend", SESSION_KEY = "yasgu.previews.session";
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const onPages = () => /\.github\.io$/.test(location.hostname) || location.protocol === "file:";
  const P = { root: null, data: null, error: "", busy: new Set(), timer: null, dialog: null, tickets: {}, loading: false };

  function base() {
    if (!onPages()) return "";
    return (localStorage.getItem(BASE_KEY) || "").replace(/\/+$/, "");
  }
  function session() { try { return JSON.parse(sessionStorage.getItem(SESSION_KEY) || "null"); } catch (e) { return null; } }
  function cleanBase(v) {
    v = String(v || "").trim().replace(/\/+$/, "");
    let u; try { u = new URL(v); } catch (e) { return ""; }
    const local = ["127.0.0.1", "localhost"].includes(u.hostname);
    if (u.protocol !== "https:" && !(local && u.protocol === "http:")) return "";
    return u.origin;
  }
  async function call(path, method = "GET", body = null, auth = true) {
    const s = session(), h = { "Content-Type": "application/json" };
    if (auth && s) { h["Authorization"] = "Bearer " + s.session; if (method !== "GET") h["X-CSRF-Token"] = s.csrf; }
    let r;
    try { r = await fetch(base() + path, { method, headers: h, cache: "no-store", body: body ? JSON.stringify(body) : null }); }
    catch (e) { throw new Error("Cannot reach the preview backend. Check that it is running and the address is right."); }
    let j = null; try { j = await r.json(); } catch (e) { /* not json */ }
    if (r.status === 401 && auth) { sessionStorage.removeItem(SESSION_KEY); P.data = null; }
    const err = new Error((j && (j.error || j.detail)) || "HTTP " + r.status);
    err.status = r.status; err.body = j;
    if (!r.ok || (j && j.ok === false)) throw err;
    return j;
  }
  function toast(msg, kind) { if (typeof window.toast === "function") window.toast(msg, kind || "info"); else alert(msg); }

  const css = `.pv-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:16px;margin-top:10px}
  .pv-card{border:1px solid var(--line,#2a3142);border-radius:12px;padding:12px;background:rgba(255,255,255,.03)}
  .pv-card video{width:100%;max-height:520px;border-radius:8px;background:#000;aspect-ratio:9/16;object-fit:contain}
  .pv-head{display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:8px}
  .pv-job{margin-bottom:22px}.pv-meta{font-size:13px;margin:8px 0;word-break:break-word}.pv-meta pre{white-space:pre-wrap;max-height:130px;overflow:auto;margin:4px 0;font:inherit;opacity:.85}
  .pv-status{padding:2px 8px;border-radius:99px;font-size:12px;background:#2a3142}.pv-status.ok{background:#1d5f3a}.pv-status.bad{background:#7a2a2a}.pv-status.warn{background:#7a5a1a}
  .pv-actions{display:flex;flex-wrap:wrap;gap:8px;margin-top:8px}.pv-hash{font:11px monospace;word-break:break-all;opacity:.8}
  .pv-dialog{max-width:520px;border-radius:12px;border:1px solid #444;background:#12141f;color:#eee;padding:18px}.pv-dialog::backdrop{background:rgba(0,0,0,.7)}
  .pv-dialog input[type=text],.pv-form input{width:100%;padding:8px;margin:6px 0;box-sizing:border-box}.pv-warn{color:#ffb4b4;font-weight:600}
  .pv-form{max-width:460px}`;
  function injectCss() { if (!document.getElementById("pv-css")) { const s = document.createElement("style"); s.id = "pv-css"; s.textContent = css; document.head.appendChild(s); } }

  const STATUS = {
    preview_ready: ["Ready for review", "warn"], approved: ["Reviewed (not uploaded)", "warn"], rejected: ["Rejected", "bad"],
    failed: ["Render failed", "bad"], regenerating: ["Regenerating…", "warn"], uploading: ["Uploading…", "warn"],
    uploaded: ["Uploaded to YouTube", "ok"], upload_uncertain: ["Upload outcome unknown", "bad"],
  };
  function ytLink(u) {
    const m = /^https:\/\/www\.youtube\.com\/watch\?v=([A-Za-z0-9_-]{11})$/.exec(u || "");
    return m ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : "";
  }

  function loginView() {
    const pages = onPages();
    return `<div class="card pv-form"><h2>Owner sign in</h2>
      <p class="muted">Previews and uploads are private. Sign in with the owner token set on the preview backend.</p>
      ${pages ? `<label>Backend address (https)</label><input id="pv-base" type="text" autocomplete="off" placeholder="https://your-backend.example.com" value="${esc(base())}">` : ""}
      <label>Owner token</label><input id="pv-token" type="password" autocomplete="current-password">
      <div class="pv-actions"><button class="btn primary" data-pv="login">Sign in</button></div>
      <p class="muted">The token is sent once over HTTPS and is never stored. Only a short-lived session is kept in this tab.</p>
      ${P.error ? `<div class="note error">${esc(P.error)}</div>` : ""}</div>`;
  }

  function cardView(job, name, r, budget) {
    const [label, cls] = STATUS[r.status] || [r.status, ""];
    const up = r.upload || {}, m = r.metadata || {}, key = job.job_id + "/" + name;
    const busy = P.busy.has(key), killed = budget && budget.kill_switch;
    const playable = !["failed", "regenerating"].includes(r.status);
    const canUp = r.can_upload && !busy && !killed && !m.error;
    const canRe = !busy && !["uploading", "uploaded", "upload_uncertain", "regenerating"].includes(r.status);
    const canRej = canRe && r.status !== "rejected" && r.status !== "failed";
    let h = `<div class="pv-card" data-key="${esc(key)}"><div class="pv-head"><b>${esc(name)}</b><span class="pv-status ${cls}">${esc(label)}</span></div>`;
    if (playable) h += `<video controls preload="metadata" playsinline data-job="${esc(job.job_id)}" data-dir="${esc(name)}" data-sha="${esc(r.sha256)}"></video>`;
    else h += `<div class="note ${r.status === "failed" ? "error" : "info"}">${esc(r.error || label)}</div>`;
    if (playable) {
      h += `<div class="pv-meta"><b>${esc(m.title || job.topic)}</b>
        <div>${esc(m.channel || "")} · ${esc((m.visibility || "").toUpperCase())} · ${esc(r.duration)}s · ${esc(r.width)}×${esc(r.height)} · voice ${esc(m.voice || job.voice)}</div>
        <pre>${esc(m.description || "")}</pre><div>Tags: ${esc((m.tags || []).join(", "))}</div>
        ${m.error ? `<div class="pv-warn">${esc(m.error)}</div>` : ""}
        <div class="pv-hash">sha256 ${esc(r.sha256)}</div></div>`;
    }
    if (up.state === "uploaded") h += `<div class="note ok">On YouTube: ${ytLink(up.youtube_url) || esc(up.youtube_video_id)}</div>`;
    else if (up.state === "uncertain") h += `<div class="note error">The upload reply was lost. The video may already be on YouTube. Do not upload again. Find it in YouTube Studio and link its id in the local dashboard. ${esc(up.error || "")}</div>`;
    else if (up.state === "failed") h += `<div class="note warn">Last upload failed, nothing reached YouTube: ${esc(up.error || "")}. You can approve again.</div>`;
    if (killed) h += `<div class="note warn">Kill switch is ON. Uploads and re-renders are blocked.</div>`;
    h += `<div class="pv-actions">
      <button class="btn primary" data-pv="upload" data-job="${esc(job.job_id)}" data-dir="${esc(name)}" data-sha="${esc(r.sha256 || "")}" ${canUp ? "" : "disabled"}>Approve &amp; Upload</button>
      <button class="btn ghost" data-pv="reject" data-job="${esc(job.job_id)}" data-dir="${esc(name)}" ${canRej ? "" : "disabled"}>Reject</button>
      <button class="btn ghost" data-pv="regenerate" data-job="${esc(job.job_id)}" data-dir="${esc(name)}" ${canRe ? "" : "disabled"}>Regenerate</button></div></div>`;
    return h;
  }

  function listView() {
    const d = P.data, jobs = d.jobs || [];
    let h = `<div class="card-head" style="display:flex;justify-content:space-between;align-items:center"><h2>Director previews</h2>
      <span><button class="btn ghost sm" data-pv="refresh">Refresh</button> <button class="btn ghost sm" data-pv="logout">Sign out</button></span></div>
      <p class="muted">Each preview is approved on its own. Approving one never uploads another, and nothing uploads without your confirmation of that exact video.</p>`;
    if (P.error) h += `<div class="note error">${esc(P.error)}</div>`;
    if (!jobs.length) h += `<div class="card muted">No preview jobs yet.</div>`;
    for (const j of jobs) {
      h += `<div class="card pv-job"><b>${esc(j.topic)}</b> <code>${esc(j.job_id)}</code>
        <div class="muted" style="font-size:12px">storyboard v${esc(j.storyboard_version)} · narration ${esc(String(j.narration_sha256).slice(0, 12))} · captions ${esc(String(j.captions_sha256).slice(0, 12))} · no music · same narration and captions in every version</div>
        <div class="pv-grid">${Object.entries(j.renders).map(([n, r]) => cardView(j, n, r, d.budget)).join("")}</div></div>`;
    }
    return h;
  }

  function draw() {
    if (!P.root) return;
    const anyPlaying = Array.from(P.root.querySelectorAll("video")).some((v) => !v.paused && !v.ended);
    if (anyPlaying && P.data && !P.forceDraw) return;
    P.forceDraw = false;
    const s = session();
    P.root.innerHTML = (s && P.data) ? listView() : (s ? '<div class="card muted">Loading previews…</div>' : loginView());
    attachMedia();
  }

  async function attachMedia() {
    for (const v of P.root.querySelectorAll("video[data-job]")) {
      try {
        const t = await call(`/api/previews/${encodeURIComponent(v.dataset.job)}/${encodeURIComponent(v.dataset.dir)}/media-ticket`);
        v.src = base() + `/api/previews/${encodeURIComponent(v.dataset.job)}/${encodeURIComponent(v.dataset.dir)}/media?ticket=${encodeURIComponent(t.ticket)}`;
      } catch (e) { v.insertAdjacentHTML("afterend", `<div class="note error">${esc(e.message)}</div>`); }
    }
  }

  async function refresh(force) {
    if (!session() || P.loading) { draw(); return; }
    P.loading = true;
    try {
      const d = await call("/api/previews");
      const changed = JSON.stringify(d) !== JSON.stringify(P.data);
      P.data = d; P.error = "";
      if (changed || force) { P.forceDraw = !!force; draw(); }
    } catch (e) { P.error = e.message; P.forceDraw = true; draw(); }
    finally { P.loading = false; }
  }

  async function act(btn) {
    const a = btn.dataset.pv, job = btn.dataset.job, dir = btn.dataset.dir, key = job + "/" + dir, pre = `/api/previews/${encodeURIComponent(job)}/${encodeURIComponent(dir)}`;
    if (a === "refresh") return refresh(true);
    if (a === "logout") { try { await call("/api/auth/logout", "POST", {}); } catch (e) { /* ignore */ } sessionStorage.removeItem(SESSION_KEY); P.data = null; return draw(); }
    if (a === "login") {
      const tokenEl = document.getElementById("pv-token"), baseEl = document.getElementById("pv-base");
      if (baseEl) { const b = cleanBase(baseEl.value); if (!b) { P.error = "Backend address must be https (or http://localhost)."; return draw(); } localStorage.setItem(BASE_KEY, b); }
      btn.disabled = true;
      try {
        const r = await call("/api/auth/login", "POST", { token: tokenEl.value }, false);
        tokenEl.value = "";
        sessionStorage.setItem(SESSION_KEY, JSON.stringify({ session: r.session, csrf: r.csrf }));
        P.error = ""; P.data = null; draw(); refresh(true);
      } catch (e) { P.error = e.message; btn.disabled = false; draw(); }
      return;
    }
    if (P.busy.has(key)) return;
    if (a === "upload") return openUpload(job, dir, btn.dataset.sha);
    if (a === "reject" && !confirm("Reject this preview? It cannot be uploaded unless you regenerate it.")) return;
    if (a === "regenerate" && !confirm("Render this version again? The current video and any approval are replaced.")) return;
    P.busy.add(key); P.forceDraw = true; draw();
    try { await call(pre + "/" + a, "POST", {}); toast(a === "reject" ? "Rejected." : "Regenerated.", "ok"); }
    catch (e) { toast(e.message, "error"); }
    finally { P.busy.delete(key); await refresh(true); }
  }

  async function openUpload(job, dir, sha) {
    const pre = `/api/previews/${encodeURIComponent(job)}/${encodeURIComponent(dir)}`;
    let it;
    try { it = await call(pre + "/intent", "POST", { sha256: sha }); } catch (e) { toast(e.message, "error"); return refresh(true); }
    const m = it.metadata || {}, dlg = document.createElement("dialog");
    dlg.className = "pv-dialog";
    dlg.innerHTML = `<h2>Approve &amp; Upload</h2>
      <p>You are approving <b>${esc(dir)}</b> only, video <code>${esc(it.sha256.slice(0, 16))}…</code></p>
      <p><b>${esc(m.title)}</b><br>Channel ${esc(m.channel)} · visibility <span class="pv-warn">${esc((m.visibility || "").toUpperCase())}</span></p>
      <label><input type="checkbox" id="pv-rights"> I confirm commercial-use rights for this narration voice and the footage.</label>
      <input type="text" id="pv-evidence" maxlength="200" placeholder="Rights evidence reference (required)">
      <p class="muted" id="pv-timer"></p>
      <div class="pv-actions"><button class="btn primary" id="pv-go" disabled>Upload to YouTube now</button><button class="btn ghost" id="pv-cancel">Cancel</button></div>`;
    document.body.appendChild(dlg);
    const go = dlg.querySelector("#pv-go"), rights = dlg.querySelector("#pv-rights"), ev = dlg.querySelector("#pv-evidence"), timer = dlg.querySelector("#pv-timer");
    let left = it.expires_in, sent = false;
    const sync = () => { go.disabled = sent || left <= 0 || !rights.checked || !ev.value.trim(); };
    rights.addEventListener("change", sync); ev.addEventListener("input", sync);
    const tick = setInterval(() => { left -= 1; timer.textContent = left > 0 ? `This approval expires in ${left}s.` : "Approval expired. Close this and start again."; sync(); }, 1000);
    const close = () => { clearInterval(tick); dlg.close(); dlg.remove(); P.dialog = null; refresh(true); };
    P.dialog = dlg;
    dlg.querySelector("#pv-cancel").addEventListener("click", close);
    go.addEventListener("click", async () => {
      if (sent) return;
      sent = true; go.disabled = true; go.textContent = "Uploading… keep this open"; P.busy.add(job + "/" + dir);
      try {
        const r = await call(pre + "/approve-upload", "POST", { sha256: it.sha256, intent: it.intent, rights: { commercial_use: rights.checked, evidence_reference: ev.value.trim() } });
        toast("Uploaded. " + ((r.upload || {}).youtube_url || ""), "ok");
      } catch (e) { toast(e.message, "error"); }
      finally { P.busy.delete(job + "/" + dir); close(); }
    });
    dlg.showModal(); sync();
  }

  function mount(el) {
    injectCss();
    // GitHub Pages has no backend: decisions go to GitHub Actions (docs/previews-actions.js).
    if (onPages() && window.mountPreviewsActions) { P.root = el; return window.mountPreviewsActions(el); }
    P.root = el;
    el.onclick = (ev) => { const b = ev.target.closest("[data-pv]"); if (b && !b.disabled) act(b); };
    el.onkeydown = (ev) => { if (ev.key === "Enter" && ev.target.id === "pv-token") { const b = el.querySelector('[data-pv="login"]'); if (b) act(b); } };
    P.forceDraw = true; draw();
    if (session()) refresh(true);
    clearInterval(P.timer);
    P.timer = setInterval(() => { if (P.root && document.body.contains(P.root) && !P.dialog) refresh(false); }, 15000);
  }

  window.mountPreviews = mount;
  window.vPreviews = function () { return '<div id="pv-root"></div>'; };
})();
