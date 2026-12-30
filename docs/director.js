/* Director-only screen for GitHub Pages. Shows the current Stickman and Realistic previews and sends one decision per tap
   to GitHub Actions: Approve (uploads that exact video), Reject (never uploads) or Regenerate (render that version again).
   No server: the decision is a workflow_dispatch from this browser using the device authorization saved by authorize.html.
   The workflows re-check the owner account, hash, rights, kill switch, budget and duplicates before anything is uploaded. */
(function () {
  "use strict";
  const UI_VERSION = "1";
  const DEVICE_KEY = "yasgu.device", PENDING_KEY = "yasgu.pending", VER_KEY = "yasgu.ui";
  const API = "https://api.github.com";
  const ORDER = ["stickman", "realistic_footage"];
  const NAMES = { stickman: "Stickman", realistic_footage: "Realistic footage" };
  const WORKFLOW = { approve_upload: "director-review.yml", reject: "director-review.yml", regenerate: "director-regenerate.yml" };
  const STEPS = {
    approve_upload: ["Sent to GitHub", "Safety checks and upload", "Finished"],
    reject: ["Sent to GitHub", "Recording your decision", "Finished"],
    regenerate: ["Sent to GitHub", "Rendering a fresh preview", "Finished"],
  };
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = { entries: [], runs: [], msgs: {}, open: new Set(), sig: "", fetching: false };

  function repo() {
    const m = /^([^.]+)\.github\.io$/.exec(location.hostname), seg = location.pathname.split("/")[1];
    return m && seg && !seg.includes(".") ? m[1] + "/" + seg : "Majenayu/YASGU";
  }
  function device() { try { const d = JSON.parse(localStorage.getItem(DEVICE_KEY) || "null"); return d && d.token ? d : null; } catch (e) { return null; } }
  function pend() { try { return JSON.parse(sessionStorage.getItem(PENDING_KEY) || "{}"); } catch (e) { return {}; } }
  function setPend(p) { sessionStorage.setItem(PENDING_KEY, JSON.stringify(p)); }
  const keyOf = (e) => [e.job_id, e.director, e.sha256, e.generation || 1].join("/");

  async function gh(path, opts = {}) {
    const h = { Accept: "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28", ...(opts.headers || {}) };
    const d = device();
    if (d) h.Authorization = "Bearer " + d.token;
    return fetch(API + path, { ...opts, headers: h, cache: "no-store" });
  }

  /* Stale caches: old versions of this site registered a service worker and cached pages. Clear them once per UI version. */
  async function refreshCaches() {
    if (localStorage.getItem(VER_KEY) === UI_VERSION) return false;
    let cleared = false;
    try {
      const regs = (navigator.serviceWorker && (await navigator.serviceWorker.getRegistrations())) || [];
      await Promise.all(regs.map((r) => r.unregister()));
      const ks = (window.caches && (await caches.keys())) || [];
      await Promise.all(ks.map((k) => caches.delete(k)));
      cleared = regs.length > 0 || ks.length > 0;
    } catch (e) { /* ignore */ }
    localStorage.setItem(VER_KEY, UI_VERSION);
    if (cleared) { location.reload(); return true; }
    return false;
  }

  async function loadManifest() {
    try {
      const r = await gh(`/repos/${repo()}/contents/docs/data/previews.json?ref=main`, { headers: { Accept: "application/vnd.github.raw+json" } });
      if (r.ok) return await r.json();
    } catch (e) { /* fall back to the deployed copy */ }
    const r = await fetch("data/previews.json?_=" + Date.now(), { cache: "no-store" });
    if (!r.ok) throw new Error("Could not load the previews.");
    return r.json();
  }

  function latestPerDirector(entries) {
    const out = [];
    for (const d of ORDER) {
      const list = entries.filter((e) => e.director === d).sort((a, b) => String(b.regenerated || b.published).localeCompare(String(a.regenerated || a.published)));
      if (list[0]) out.push(list[0]);
    }
    return out;
  }

  async function loadRuns() {
    try {
      const r = await gh(`/repos/${repo()}/actions/runs?event=workflow_dispatch&per_page=40`);
      if (!r.ok) return;
      S.runs = ((await r.json()).workflow_runs || []).filter((x) => /^Director /.test(x.display_title || ""));
    } catch (e) { /* keep the old list */ }
  }

  async function failureText(run) {
    if (S.msgs[run.id]) return S.msgs[run.id];
    let msg = run.conclusion === "skipped" ? "GitHub refused the request: this account is not an approved owner account." : "The workflow stopped. Open the details for the reason.";
    try {
      const jr = await gh(`/repos/${repo()}/actions/runs/${run.id}/jobs`);
      const jobs = jr.ok ? (await jr.json()).jobs || [] : [];
      for (const j of jobs) {
        const ar = await gh(`/repos/${repo()}/check-runs/${j.id}/annotations`);
        const ann = ar.ok ? await ar.json() : [];
        const hit = ann.find((a) => a.annotation_level === "failure" && !/^Process completed/.test(a.message || ""));
        if (hit) { msg = hit.message; break; }
      }
    } catch (e) { /* default message */ }
    S.msgs[run.id] = msg.slice(0, 300);
    return S.msgs[run.id];
  }

  function runsFor(e) {
    return S.runs.filter((r) => r.display_title.includes(` ${e.job_id} ${e.director} ${e.sha256}`))
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  }
  const kindOf = (r) => (/^Director (approve_upload|reject|regenerate) /.exec(r.display_title) || [])[1];

  /* What a card should show right now. */
  function stateOf(e) {
    const runs = runsFor(e), latest = runs[0], p = pend(), k = keyOf(e), mine = p[k];
    if (latest && latest.status !== "completed") return { kind: "busy", action: kindOf(latest), stage: latest.status === "queued" ? 0 : 1, run: latest };
    if (mine && Date.now() - mine.ts < 150000 && !(latest && Date.parse(latest.created_at) >= mine.ts - 5000)) return { kind: "busy", action: mine.action, stage: 0 };
    if (mine) { delete p[k]; setPend(p); }
    if (e.status === "uploaded") return { kind: "uploaded" };
    if (e.status === "uploading") return { kind: "busy", action: "approve_upload", stage: 1 };
    if (e.status === "uncertain") return { kind: "uncertain" };
    if (latest && latest.conclusion === "success" && kindOf(latest) === "reject" && e.status === "awaiting_review") return { kind: "busy", action: "reject", stage: 2 };
    if (latest && latest.conclusion === "success" && kindOf(latest) === "approve_upload" && e.status === "awaiting_review") return { kind: "busy", action: "approve_upload", stage: 2 };
    if (e.status === "rejected") return { kind: "rejected" };
    const failed = latest && ["failure", "skipped", "cancelled", "timed_out"].includes(latest.conclusion) ? latest : null;
    return { kind: "pending", failed };
  }

  function stepsHtml(action, stage) {
    return `<ol class="steps">${STEPS[action].map((t, i) => `<li class="${i < stage ? "done" : i === stage ? "now" : ""}"><span class="dot"></span>${esc(t)}</li>`).join("")}</ol>`;
  }
  function ytLink(u) { return /^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(u || "") ? u : ""; }
  function watchUrl(e) { return /^https:\/\/github\.com\//.test(e.watch_url || "") ? e.watch_url : `https://github.com/${repo()}/releases`; }

  function cardHtml(e, st) {
    const m = e.meta || {}, name = NAMES[e.director] || e.director, vis = String(m.privacy || "public").toLowerCase();
    const chan = m.channel || "the channel", k = keyOf(e);
    const pill = { busy: ["Working…", "busy"], uploaded: ["Uploaded", "ok"], rejected: ["Rejected", "bad"], uncertain: ["Check YouTube", "warn"], pending: [(e.generation || 1) > 1 ? "New version" : "Needs your decision", "warn"] }[st.kind];
    let h = `<article class="card" data-key="${esc(k)}" aria-labelledby="n-${esc(e.director)}"><div class="head"><h2 class="name" id="n-${esc(e.director)}">${esc(name)}</h2><span class="pill ${pill[1]}">${esc(pill[0])}</span></div>
      <div class="title">${esc(m.title || e.topic)}</div><div class="meta">${esc(e.duration)} seconds${(e.generation || 1) > 1 ? " · version " + esc(e.generation) : ""}</div>
      <div><a class="btn watch" href="${esc(watchUrl(e))}" target="_blank" rel="noopener noreferrer">▶ Watch privately</a>
      <p class="hint">Opens on GitHub where you are already signed in. Only you can see it.</p></div>
      <details data-d="${esc(e.director)}" ${S.open.has(e.director) ? "open" : ""}><summary>Title, description and tags</summary><p class="desc">${esc(m.description || "")}</p><p class="desc">Tags: ${esc((m.tags || []).join(", "))}</p></details>`;
    if (st.kind === "busy") {
      h += `<div class="result" role="status"><strong>${esc({ approve_upload: "Approved. Uploading this video to YouTube.", reject: "Rejecting this version.", regenerate: "Making a fresh version." }[st.action] || "Working.")}</strong>${stepsHtml(st.action, st.stage)}${st.run ? `<p class="hint"><a href="${esc(st.run.html_url)}" target="_blank" rel="noopener noreferrer">Live progress on GitHub</a></p>` : ""}</div>`;
    } else if (st.kind === "uploaded") {
      const u = ytLink(e.youtube_url);
      h += `<div class="result ok"><strong>Uploaded to YouTube ✓</strong>${u ? `<p><a href="${esc(u)}" target="_blank" rel="noopener noreferrer">Open the video on YouTube</a></p>` : ""}</div>`;
    } else if (st.kind === "uncertain") {
      h += `<div class="result warn"><strong>The upload may have gone through.</strong><p>Check YouTube Studio before doing anything else. This version is locked so it cannot be uploaded twice.</p></div>`;
    } else if (st.kind === "rejected") {
      h += `<div class="result bad"><strong>Rejected.</strong> This version will not be uploaded.</div>
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}">↻ Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only ${esc(name)} again. It comes back as a new version waiting for your decision.</p></div>`;
    } else {
      if (st.failed) h += `<div class="result bad" id="f-${esc(e.director)}"><strong>That did not go through.</strong><p>${esc(S.msgs[st.failed.id] || "Checking why…")}</p><p class="hint">Nothing was uploaded. <a href="${esc(st.failed.html_url)}" target="_blank" rel="noopener noreferrer">Details</a></p></div>`;
      else if ((e.generation || 1) > 1) h += `<div class="result ok"><strong>Fresh version ready.</strong> Earlier decisions do not apply to it.</div>`;
      h += `<div><button class="btn approve" data-act="approve_upload" data-key="${esc(k)}" aria-describedby="ap-${esc(e.director)}">✓ Approve and upload</button>
        <p class="hint" id="ap-${esc(e.director)}"><strong>Uploads this exact video to YouTube as ${esc(vis.toUpperCase())} on ${esc(chan)} right away.</strong> No further confirmation.</p></div>
        <div class="row"><div><button class="btn reject" data-act="reject" data-key="${esc(k)}" aria-describedby="rj-${esc(e.director)}">✕ Reject</button><p class="hint" id="rj-${esc(e.director)}">Never uploads this one.</p></div>
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}">↻ Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only this version again.</p></div></div>`;
    }
    return h + "</article>";
  }

  async function draw() {
    const shown = latestPerDirector(S.entries), cards = $("cards");
    const states = shown.map((e) => [e, stateOf(e)]);
    for (const [, st] of states) if (st.failed && !S.msgs[st.failed.id]) failureText(st.failed).then(() => { S.sig = ""; draw(); });
    const sig = JSON.stringify([states.map(([e, s]) => [keyOf(e), e.status, s.kind, s.action, s.stage, s.failed && s.failed.id, S.msgs[s.failed && s.failed.id]]), !!device()]);
    if (sig === S.sig) return;
    S.sig = sig;
    cards.setAttribute("aria-busy", "false");
    cards.innerHTML = shown.length ? states.map(([e, s]) => cardHtml(e, s)).join("") : `<p class="empty">No previews are waiting.</p>`;
    const needSetup = shown.length && !device() && states.some(([, s]) => s.kind === "pending" || s.kind === "rejected");
    const setup = $("setup");
    setup.hidden = !needSetup;
    if (needSetup) setup.innerHTML = `<p><strong>One-time setup.</strong> Let this device send your decisions. You only do this once.</p><a class="btn approve" href="authorize.html">Authorize this device</a>`;
    const d = device();
    $("who").innerHTML = d ? `Decisions are sent as ${esc(d.login)} · <a href="authorize.html#forget">Remove this device</a>` : "";
    const busy = states.some(([, s]) => s.kind === "busy");
    $("status").textContent = busy ? "Working on your decision." : "";
  }

  async function dispatch(e, action) {
    const inputs = action === "regenerate"
      ? { director: e.director, job_id: e.job_id, video_sha256: e.sha256, generation: String(e.generation || 1) }
      : { decision: action, director: e.director, job_id: e.job_id, video_sha256: e.sha256 };
    const r = await gh(`/repos/${repo()}/actions/workflows/${WORKFLOW[action]}/dispatches`, {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ ref: "main", inputs }),
    });
    if (r.status === 204) return;
    if (r.status === 401) { localStorage.removeItem(DEVICE_KEY); throw new Error("This device's authorization expired. Authorize it again."); }
    if (r.status === 403 || r.status === 404) throw new Error("This device is not allowed to send decisions. Authorize it again with Actions read and write.");
    throw new Error("GitHub did not accept the decision (HTTP " + r.status + ").");
  }

  async function onTap(ev) {
    const b = ev.target.closest("button[data-act]");
    if (!b || b.disabled) return;
    const e = S.entries.find((x) => keyOf(x) === b.dataset.key), action = b.dataset.act;
    if (!e) return;
    if (!device()) { const s = $("setup"); s.hidden = false; s.scrollIntoView({ block: "center" }); s.querySelector("a") && s.querySelector("a").focus(); return; }
    const p = pend(), k = keyOf(e);
    if (p[k]) return; // repeated tap: one decision per version
    b.disabled = true;
    p[k] = { action, ts: Date.now() };
    setPend(p);
    S.sig = ""; draw();
    try { await dispatch(e, action); }
    catch (x) {
      const q = pend(); delete q[k]; setPend(q);
      S.sig = ""; await draw();
      const card = document.querySelector(`[data-key="${CSS.escape(k)}"]`);
      if (card) card.insertAdjacentHTML("afterbegin", `<div class="result bad" role="alert">${esc(x.message)}</div>`);
      return;
    }
    schedule(1500);
  }

  async function tick() {
    if (S.fetching) return;
    S.fetching = true;
    try {
      const m = await loadManifest();
      S.entries = m.entries || [];
      await loadRuns();
      await draw();
    } catch (x) {
      $("cards").setAttribute("aria-busy", "false");
      if (!S.entries.length) $("cards").innerHTML = `<p class="empty">${esc(x.message)} Pull down to try again.</p>`;
    } finally { S.fetching = false; }
  }

  let timer = null;
  function schedule(ms) {
    clearTimeout(timer);
    const busy = Object.keys(pend()).length > 0 || S.runs.some((r) => r.status !== "completed");
    timer = setTimeout(async () => { if (!document.hidden) await tick(); schedule(busy ? 4000 : 30000); }, ms == null ? (busy ? 4000 : 30000) : ms);
  }

  document.addEventListener("toggle", (ev) => { const d = ev.target; if (d.tagName === "DETAILS" && d.dataset.d) { d.open ? S.open.add(d.dataset.d) : S.open.delete(d.dataset.d); } }, true);
  document.addEventListener("click", onTap);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  $("refresh").addEventListener("click", () => { S.sig = ""; tick(); });
  refreshCaches().then((reloading) => { if (!reloading) { tick().then(() => schedule()); } });
})();
