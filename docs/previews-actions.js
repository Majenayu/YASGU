/* Director previews on GitHub Pages (no backend). Shows docs/data/previews.json (hashes + metadata, no media) and sends the owner's
   decision for ONE director to GitHub Actions (director-review.yml). The video is watched through GitHub (draft release, sign-in
   required). The optional GitHub token is a fine-grained personal access token kept in this tab's sessionStorage only; without it the
   page opens the workflow form in GitHub with the values filled in for you to copy. Nothing uploads from this page. */
(function () {
  "use strict";
  const TOKEN_KEY = "yasgu.gh.token";
  const WORKFLOW = "director-review.yml";
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const A = { root: null, manifest: null, runs: [], error: "", busy: new Set(), sent: {} };

  function repo() {
    const m = /^([^.]+)\.github\.io$/.exec(location.hostname), seg = location.pathname.split("/")[1];
    return m && seg && !seg.includes(".") ? m[1] + "/" + seg : "Majenayu/YASGU";
  }
  const token = () => sessionStorage.getItem(TOKEN_KEY) || "";
  const toast = (m, k) => (typeof window.toast === "function" ? window.toast(m, k || "info") : alert(m));
  const STATUS = {
    awaiting_review: ["Waiting for your decision", "warn"], uploading: ["Uploading…", "warn"], uploaded: ["Uploaded to YouTube", "ok"],
    uncertain: ["Upload outcome unknown", "bad"], rejected: ["Rejected", "bad"],
  };
  const ytLink = (u) => (/^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(u || "") ? `<a href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u)}</a>` : "");

  async function loadAll() {
    try {
      const r = await fetch("data/previews.json?_=" + Date.now(), { cache: "no-store" });
      A.manifest = r.ok ? await r.json() : { entries: [] };
    } catch (e) { A.manifest = { entries: [] }; }
    try {
      const r = await fetch(`https://api.github.com/repos/${repo()}/actions/workflows/${WORKFLOW}/runs?per_page=10`, { headers: { Accept: "application/vnd.github+json" } });
      A.runs = r.ok ? (await r.json()).workflow_runs || [] : [];
    } catch (e) { A.runs = []; }
    draw();
  }

  function cardHtml(e) {
    const [label, cls] = STATUS[e.status] || [e.status, ""], m = e.meta || {}, key = e.job_id + "/" + e.director;
    const open = e.status === "awaiting_review" && !A.busy.has(key) && !A.sent[key];
    const run = A.runs.find((x) => (x.display_title || "").includes(e.sha256));
    return `<div class="pv-card"><div class="pv-head"><b>${esc(e.director)}</b><span class="pv-status ${cls}">${esc(label)}</span></div>
      <div class="pv-meta"><b>${esc(m.title || e.topic)}</b>
      <div>${esc((e.sha256 || "").slice(0, 12))}… · ${esc(e.duration)}s · voice ${esc(e.voice)} · visibility ${esc(String(m.privacy || "public").toUpperCase())}</div>
      <pre>${esc(m.description || "")}</pre><div>Tags: ${esc((m.tags || []).join(", "))}</div>
      <div class="pv-hash">sha256 ${esc(e.sha256)}</div>
      <div><a href="https://github.com/${esc(repo())}/releases" target="_blank" rel="noopener noreferrer">Watch this video on GitHub (sign-in required)</a></div></div>
      ${e.status === "uploaded" ? `<div class="note ok">On YouTube: ${ytLink(e.youtube_url) || esc(e.youtube_video_id)}</div>` : ""}
      ${e.status === "uncertain" ? `<div class="note error">The reply was lost. The video may already be on YouTube. Do not upload again. Link its id with the upload-approved workflow (link_youtube_id).</div>` : ""}
      ${e.error ? `<div class="note warn">Last attempt: ${esc(e.error)}</div>` : ""}
      ${run ? `<div class="muted" style="font-size:12px">Latest run: ${esc(run.status)}${run.conclusion ? " / " + esc(run.conclusion) : ""} · <a href="${esc(run.html_url)}" target="_blank" rel="noopener noreferrer">open</a></div>` : ""}
      ${A.sent[key] ? `<div class="note info">Decision sent. The card updates when the workflow finishes (refresh in a minute).</div>` : ""}
      <div class="pv-actions"><button class="btn primary" data-pa="upload" data-key="${esc(key)}" ${open ? "" : "disabled"}>Approve &amp; Upload</button>
      <button class="btn ghost" data-pa="reject" data-key="${esc(key)}" ${open ? "" : "disabled"}>Reject</button></div></div>`;
  }

  function draw() {
    if (!A.root) return;
    const jobs = {};
    for (const e of (A.manifest || { entries: [] }).entries) (jobs[e.job_id] = jobs[e.job_id] || []).push(e);
    const has = !!token();
    let h = `<div style="display:flex;justify-content:space-between;align-items:center"><h2>Director previews</h2><button class="btn ghost sm" data-pa="refresh">Refresh</button></div>
      <p class="muted">Each version is decided on its own. Approve &amp; Upload sends one request to GitHub Actions for that exact video hash. The workflow re-checks the hash, rights, kill switch and daily budget, and refuses duplicates.</p>
      <div class="card"><b>GitHub access</b> <span class="muted">${has ? "token loaded for this tab" : "no token: decisions open the GitHub form instead"}</span>
      <div class="pv-actions"><input type="password" id="pa-token" class="pv-form" style="max-width:340px" placeholder="Fine-grained token (this repo only, Actions: read and write)" autocomplete="off">
      <button class="btn ghost sm" data-pa="settoken">Use for this tab</button>${has ? '<button class="btn ghost sm" data-pa="forget">Forget</button>' : ""}</div>
      <p class="muted" style="font-size:12px">The token stays in this browser tab (sessionStorage), is sent only to api.github.com, and is gone when the tab closes.</p></div>`;
    if (A.error) h += `<div class="note error">${esc(A.error)}</div>`;
    const ids = Object.keys(jobs);
    if (!ids.length) h += `<div class="card muted">No previews published yet. Run scripts/director_publish.py and push docs/data/previews.json.</div>`;
    for (const id of ids) {
      h += `<div class="card pv-job"><b>${esc(jobs[id][0].topic)}</b> <code>${esc(id)}</code><div class="pv-grid">${jobs[id].map(cardHtml).join("")}</div></div>`;
    }
    A.root.innerHTML = h;
  }

  function entryByKey(key) { return A.manifest.entries.find((e) => e.job_id + "/" + e.director === key); }

  async function dispatch(e, decision, rights) {
    const inputs = { decision, director: e.director, job_id: e.job_id, video_sha256: e.sha256, commercial_use: rights ? "true" : "false", rights_evidence: rights || "" };
    if (!token()) {
      const lines = Object.entries(inputs).map(([k, v]) => `${k}: ${v}`).join("\n");
      try { await navigator.clipboard.writeText(lines); } catch (x) { /* ignore */ }
      window.open(`https://github.com/${repo()}/actions/workflows/${WORKFLOW}`, "_blank", "noopener");
      toast("Opened the GitHub form. The values were copied; use Run workflow on main.", "ok");
      return false;
    }
    const r = await fetch(`https://api.github.com/repos/${repo()}/actions/workflows/${WORKFLOW}/dispatches`, {
      method: "POST", headers: { Accept: "application/vnd.github+json", Authorization: "Bearer " + token(), "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json" },
      body: JSON.stringify({ ref: "main", inputs }),
    });
    if (r.status !== 204) {
      const m = r.status === 401 || r.status === 403 || r.status === 404 ? "GitHub refused the token (needs Actions: read and write on this repository)." : "GitHub returned HTTP " + r.status + ".";
      throw new Error(m);
    }
    return true;
  }

  function confirmDialog(e) {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog"); dlg.className = "pv-dialog";
      const m = e.meta || {};
      dlg.innerHTML = `<h2>Approve &amp; Upload</h2><p>You are approving <b>${esc(e.director)}</b> only, video <code>${esc(e.sha256.slice(0, 16))}…</code></p>
        <p><b>${esc(m.title)}</b><br>Visibility <span class="pv-warn">${esc(String(m.privacy || "public").toUpperCase())}</span> on the configured channel.</p>
        <label><input type="checkbox" id="pa-rights"> I confirm commercial-use rights for this narration voice and the footage.</label>
        <input type="text" id="pa-evidence" maxlength="200" placeholder="Rights evidence reference (required)">
        <input type="text" id="pa-typed" maxlength="8" placeholder="Type the first 8 characters of the hash: ${esc(e.sha256.slice(0, 8))}">
        <div class="pv-actions"><button class="btn primary" id="pa-go" disabled>Send to GitHub Actions</button><button class="btn ghost" id="pa-cancel">Cancel</button></div>`;
      document.body.appendChild(dlg);
      const go = dlg.querySelector("#pa-go"), r = dlg.querySelector("#pa-rights"), ev = dlg.querySelector("#pa-evidence"), t = dlg.querySelector("#pa-typed");
      const sync = () => { go.disabled = !(r.checked && ev.value.trim() && t.value.trim().toLowerCase() === e.sha256.slice(0, 8)); };
      [r, ev, t].forEach((x) => { x.addEventListener("input", sync); x.addEventListener("change", sync); });
      const done = (v) => { dlg.close(); dlg.remove(); resolve(v); };
      dlg.querySelector("#pa-cancel").addEventListener("click", () => done(null));
      go.addEventListener("click", () => { go.disabled = true; done(ev.value.trim()); });
      dlg.showModal();
    });
  }

  async function onClick(ev) {
    const b = ev.target.closest("[data-pa]");
    if (!b || b.disabled) return;
    const a = b.dataset.pa;
    if (a === "refresh") return loadAll();
    if (a === "settoken") { const v = (document.getElementById("pa-token").value || "").trim(); if (v) sessionStorage.setItem(TOKEN_KEY, v); return draw(); }
    if (a === "forget") { sessionStorage.removeItem(TOKEN_KEY); return draw(); }
    const key = b.dataset.key, e = entryByKey(key);
    if (!e || A.busy.has(key) || A.sent[key]) return;
    A.busy.add(key);
    try {
      let rights = "";
      if (a === "upload") { rights = await confirmDialog(e); if (!rights) return; }
      else if (!confirm("Reject this version? It will not be uploaded.")) return;
      b.disabled = true;
      if (await dispatch(e, a === "upload" ? "approve_upload" : "reject", rights)) { A.sent[key] = true; toast("Decision sent to GitHub Actions.", "ok"); }
    } catch (x) { toast(x.message, "error"); }
    finally { A.busy.delete(key); draw(); }
  }

  window.mountPreviewsActions = function (el) {
    A.root = el; el.onclick = onClick; draw(); loadAll();
  };
})();
