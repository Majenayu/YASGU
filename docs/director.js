/* Director-only screen for GitHub Pages. Shows the current Stickman and Realistic previews and sends one decision per tap
   to GitHub Actions: Approve (uploads that exact video), Reject (never uploads) or Regenerate (render that version again).
   Also (plan.md 9): New video, the regenerate menu (visuals / voice / script / topic), the thumbnail picker, the
   "Why this video" panel and the needs-attention state from the automatic quality check.
   No server: the decision is a workflow_dispatch from this browser using the device authorization saved by authorize.html.
   The workflows re-check the owner account, hash, rights, kill switch, budget and duplicates before anything is uploaded. */
(function () {
  "use strict";
  const UI_VERSION = "3";
  const DEVICE_KEY = "yasgu.device", PENDING_KEY = "yasgu.pending", VER_KEY = "yasgu.ui", THEME_KEY = "yasgu.theme";
  const API = "https://api.github.com";
  const ORDER = ["stickman", "realistic_footage"];
  const NAMES = { stickman: "Stickman", realistic_footage: "Realistic footage" };
  const WORKFLOW = { approve_upload: "director-review.yml", reject: "director-review.yml", regenerate: "director-regenerate.yml",
    thumbnail: "director-thumbnail.yml", take_voice: "director-make.yml", take_script: "director-make.yml", new_topic: "director-make.yml",
    new_video: "director-make.yml" };
  const MAKE_ACTS = new Set(["take_voice", "take_script", "new_topic", "new_video"]);
  const PEND_MS = 150000;
  const STEPS = {
    new_video: ["Sent to GitHub", "Writing, voicing and rendering", "Ready for your decision"],
    approve_upload: ["Sent to GitHub", "Safety checks and upload", "Finished"],
    reject: ["Sent to GitHub", "Recording your decision", "Finished"],
    regenerate: ["Sent to GitHub", "Rendering a fresh preview", "Finished"],
  };
  const $ = (id) => document.getElementById(id);
  const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const S = { entries: [], runs: [], open: new Set(), openWhy: new Set(), openMore: new Set(), sig: "", fetching: false, deferred: false, active: 0, lost: {}, make: null, health: null };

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

  async function loadHealth() {
    try {
      const r = await gh(`/repos/${repo()}/contents/docs/data/health.json?ref=main`, { headers: { Accept: "application/vnd.github.raw+json" } });
      if (r.ok) { S.health = await r.json(); return; }
    } catch (e) { /* fall back to the deployed copy */ }
    try { const r = await fetch("data/health.json?_=" + Date.now(), { cache: "no-store" }); if (r.ok) S.health = await r.json(); } catch (e) { /* none yet */ }
  }

  /* System strip (T-20): the daily health check, names and ok / down / off only. */
  const SYS_NAMES = { groq: "Groq", gemini: "Gemini", openrouter: "OpenRouter", cloudflare: "Cloudflare", edge_tts: "Voice (Edge)", commons: "Wikimedia Commons", "configured models": "Configured models" };
  function systemHtml(h) {
    const items = ((h && h.items) || []).filter((i) => ["ok", "down", "off"].includes(i.state));
    if (!items.length) return "";
    const down = items.filter((i) => i.state === "down");
    const when = h.time ? new Date(h.time).toLocaleString() : "";
    return `<details class="sys ${down.length ? "red" : "green"}"><summary><span class="sdot ${down.length ? "down" : "ok"}" aria-hidden="true"></span>${down.length
      ? esc("System: " + down.map((i) => SYS_NAMES[i.name] || i.name).join(", ") + " not working") : "System: all working"}</summary>
      <ul class="sys-items">${items.map((i) => `<li class="${esc(i.state)}"><span class="sdot ${esc(i.state)}" aria-hidden="true"></span>${esc(SYS_NAMES[i.name] || i.name)}: ${esc({ ok: "working", down: "not working", off: "not set up" }[i.state])}</li>`).join("")}</ul>
      <p class="hint">Checked ${esc(when)}.</p></details>`;
  }

  async function loadMakeStatus() {
    try {
      const r = await gh(`/repos/${repo()}/contents/docs/data/make_status.json?ref=main`, { headers: { Accept: "application/vnd.github.raw+json" } });
      if (r.ok) { S.make = await r.json(); return; }
    } catch (e) { /* fall back to the deployed copy */ }
    try { const r = await fetch("data/make_status.json?_=" + Date.now(), { cache: "no-store" }); if (r.ok) S.make = await r.json(); } catch (e) { /* none yet */ }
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

  function failureText(run, e) {
    if (run.conclusion === "skipped") return "GitHub refused the request: this account is not an approved owner account. Nothing was uploaded.";
    const n = e && e.notice;
    if (n && String(n.run_id) === String(run.id) && n.message) return n.message;
    const kind = kindOf(run);
    if (kind === "regenerate") return "Regenerate did not complete. The current version is unchanged.";
    if (kind === "reject") return "The rejection was not recorded. This version is still waiting for your decision.";
    if (run.conclusion === "cancelled") return "The run was cancelled. Check the upload status before approving again.";
    return "The upload did not finish and the workflow found no finished YouTube video. Approve again to retry.";
  }

  /* ---------- private inline player ----------
     The Pages site only holds encrypted copies (media/<sha256>.bin). The key is the repository variable DIRECTOR_MEDIA_KEY,
     readable only by collaborators, fetched with this device's token, kept in memory, never stored. The decrypted bytes
     must hash to the exact version on the card before the player gets them. */
  const MEDIA = { key: null, keyState: "", urls: {}, loading: {}, errors: {} };
  const b64u = (s) => Uint8Array.from(atob(s.replace(/-/g, "+").replace(/_/g, "/") + "===".slice((s.length + 3) % 4)), (c) => c.charCodeAt(0));
  const hex = (buf) => Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");

  async function mediaKey() {
    if (MEDIA.key) return MEDIA.key;
    if (!device()) throw new Error("Authorize this device to play previews here.");
    const r = await gh(`/repos/${repo()}/actions/variables/DIRECTOR_MEDIA_KEY`);
    if (r.status === 404) throw new Error("The private player is not set up yet (repository variable DIRECTOR_MEDIA_KEY), or this device's access cannot read it.");
    if (r.status === 401 || r.status === 403) throw new Error("This device's access cannot read the player key. Authorize it again with Variables: read.");
    if (!r.ok) throw new Error("Could not reach GitHub to unlock the preview.");
    const raw = b64u(String((await r.json()).value || "").trim());
    if (raw.length !== 32) throw new Error("The player key is not valid.");
    MEDIA.key = await crypto.subtle.importKey("raw", raw, "AES-GCM", false, ["decrypt"]);
    return MEDIA.key;
  }

  async function loadVideo(sha, type = "video/mp4") {
    if (MEDIA.urls[sha]) return MEDIA.urls[sha];
    if (!MEDIA.loading[sha]) MEDIA.loading[sha] = (async () => {
      const key = await mediaKey();
      const r = await fetch(`media/${sha}.bin`);
      if (r.status === 404) throw new Error("This version is still being prepared for the player. Refresh in a minute.");
      if (!r.ok) throw new Error("Could not download the preview (HTTP " + r.status + ").");
      const buf = new Uint8Array(await r.arrayBuffer());
      if (String.fromCharCode(...buf.slice(0, 4)) !== "YPV1") throw new Error("The preview file is not valid.");
      let plain;
      try { plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv: buf.slice(4, 16), additionalData: new TextEncoder().encode(sha) }, key, buf.slice(16)); }
      catch (x) { throw new Error("The preview could not be unlocked for this version."); }
      if (hex(await crypto.subtle.digest("SHA-256", plain)) !== sha) throw new Error("The preview does not match the version shown. It was not played.");
      MEDIA.urls[sha] = URL.createObjectURL(new Blob([plain], { type }));
      return MEDIA.urls[sha];
    })().catch((x) => { delete MEDIA.loading[sha]; MEDIA.errors[sha] = x.message; throw x; });
    return MEDIA.loading[sha];
  }

  function playerHtml(e, name) {
    const sha = esc(e.sha256);
    return `<div class="player" data-sha="${sha}"><video class="vid" data-sha="${sha}" controls playsinline webkit-playsinline preload="metadata"
      aria-label="${esc(name)} preview" controlslist="nodownload noremoteplayback" disablepictureinpicture></video>
      <div class="player-msg" aria-live="polite">${device() ? "Loading the private preview…" : "Authorize this device to play the preview here."}</div></div>`;
  }

  async function attachPlayers() {
    const keep = new Set(latestPerDirector(S.entries).flatMap((e) => [e.sha256, ...(((e.thumbnails || {}).variants) || []).map((v) => v.sha256)]));
    for (const [sha, url] of Object.entries(MEDIA.urls)) if (!keep.has(sha)) { URL.revokeObjectURL(url); delete MEDIA.urls[sha]; }
    if (!device()) return;
    for (const box of document.querySelectorAll(".player[data-sha]")) {
      const sha = box.dataset.sha, v = box.querySelector("video"), msg = box.querySelector(".player-msg");
      try {
        const url = await loadVideo(sha);
        if (!box.isConnected) continue;
        if (v.src !== url) v.src = url;
        msg.textContent = ""; box.classList.add("ready");
      } catch (x) { if (box.isConnected) { msg.textContent = x.message; box.classList.add("error"); } }
    }
    for (const img of document.querySelectorAll("img.timg[data-tsha]")) {
      const sha = img.dataset.tsha;
      if (!/^[0-9a-f]{64}$/.test(sha) || img.src) continue;
      try { const url = await loadVideo(sha, "image/jpeg"); if (img.isConnected) img.src = url; }
      catch (x) { if (img.isConnected) img.closest(".thumb").classList.add("missing"); }
    }
  }
  const anyPlaying = () => Array.from(document.querySelectorAll("video")).some((v) => !v.paused && !v.ended);

  function runsFor(e) {
    return S.runs.filter((r) => r.display_title.includes(` ${e.job_id} ${e.director} ${e.sha256}`))
      .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  }
  const kindOf = (r) => (/^Director (approve_upload|reject|regenerate) /.exec(r.display_title) || [])[1];

  function thumbPending(e) {
    const p = pend(), k = keyOf(e) + "#thumb", mine = p[k], t = e.thumbnails || {};
    if (!mine) return null;
    if (Date.now() - mine.ts > PEND_MS || (t.chosen === mine.variant && t.chosen_by === "owner")) { delete p[k]; setPend(p); return null; }
    return mine.variant;
  }
  const makeRuns = () => S.runs.filter((r) => /^Director make /.test(r.display_title || "")).sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)));
  function makePending() {
    const p = pend(), mine = p.make, latest = makeRuns()[0];
    if (!mine) return null;
    if (Date.now() - mine.ts > PEND_MS || (latest && Date.parse(latest.created_at) >= mine.ts - 5000)) { delete p.make; setPend(p); return null; }
    return mine;
  }
  function makeState() {
    const latest = makeRuns()[0], mine = makePending(), last = S.make && S.make.last;
    if (latest && latest.status !== "completed") return { kind: "busy", stage: latest.status === "queued" ? 0 : 1, run: latest };
    if (mine) return { kind: "busy", stage: 0 };
    const recent = (t) => t && Date.now() - Date.parse(t) < 2 * 86400000;
    if (latest && ["failure", "timed_out", "cancelled"].includes(latest.conclusion) && recent(latest.created_at))
      return { kind: "failed", run: latest, reason: last && last.status !== "ready" ? last.reason : "" };
    if (last && last.status === "needs_attention" && recent(last.at)) return { kind: "attention", reason: last.reason };
    return null;
  }
  function makeHtml(ms) {
    if (!ms) return "";
    const link = ms.run ? `<p class="hint"><a href="${esc(ms.run.html_url)}" target="_blank" rel="noopener noreferrer">Live progress on GitHub</a></p>` : "";
    if (ms.kind === "busy") return `<div class="result busy" role="status"><strong>Making a new video.</strong>${stepsHtml("new_video", ms.stage)}${link}</div>`;
    if (ms.kind === "failed") return `<div class="result bad" role="alert"><strong>The new video did not finish.</strong><p>${esc(ms.reason || "Nothing was published. Try again, or open the run for details.")}</p>${link}</div>`;
    return `<div class="result warn"><strong>The last new video needs attention.</strong><p>${esc(ms.reason || "")}</p></div>`;
  }

  /* What a card should show right now. */
  function stateOf(e) {
    const runs = runsFor(e), latest = runs[0], p = pend(), k = keyOf(e), mine = p[k];
    if (latest && latest.status !== "completed") return { kind: "busy", action: kindOf(latest), stage: latest.status === "queued" ? 0 : 1, run: latest };
    if (mine && Date.now() - mine.ts < 150000 && !(latest && Date.parse(latest.created_at) >= mine.ts - 5000)) return { kind: "busy", action: mine.action, stage: 0 };
    if (mine) {
      delete p[k]; setPend(p);
      if (!(latest && Date.parse(latest.created_at) >= mine.ts - 5000)) S.lost[k] = "GitHub did not start the " + ({ regenerate: "regenerate", reject: "reject", approve_upload: "upload" }[mine.action] || "request") + " run. Nothing changed. Check that this device is still authorized, then try again.";
    }
    if (e.status === "uploaded") return { kind: "uploaded" };
    if (e.status === "uploading") return { kind: "busy", action: "approve_upload", stage: 1 };
    if (e.status === "uncertain") return { kind: "uncertain" };
    if (latest && latest.conclusion === "success" && kindOf(latest) === "reject" && e.status === "awaiting_review") return { kind: "busy", action: "reject", stage: 2 };
    if (latest && latest.conclusion === "success" && kindOf(latest) === "approve_upload" && e.status === "awaiting_review") return { kind: "busy", action: "approve_upload", stage: 2 };
    if (e.status === "rejected") return { kind: "rejected", lostMsg: S.lost[k] };
    const failed = latest && ["failure", "skipped", "cancelled", "timed_out"].includes(latest.conclusion) ? latest : null;
    return { kind: "pending", failed, lostMsg: S.lost[k] };
  }

  function stepsHtml(action, stage) {
    return `<ol class="steps">${STEPS[action].map((t, i) => `<li class="${i < stage ? "done" : i === stage ? "now" : ""}"><span class="dot"></span>${esc(t)}</li>`).join("")}</ol>`;
  }
  function lostHtml(st) { return st.lostMsg ? `<div class="result bad" role="alert"><strong>That did not start.</strong><p>${esc(st.lostMsg)}</p></div>` : ""; }
  function ytLink(u) { return /^https:\/\/www\.youtube\.com\/watch\?v=[A-Za-z0-9_-]{11}$/.test(u || "") ? u : ""; }

  function qaHtml(e) {
    const q = e.qa;
    if (!q || q.verdict !== "needs_attention") return "";
    return `<div class="result warn" role="note"><strong>Needs attention.</strong><p>The automatic quality check found problems. You can still watch it, regenerate it or approve it.</p>
      <ul class="finds">${(q.findings || []).slice(0, 6).map((f) => `<li>${esc(f)}</li>`).join("")}</ul></div>`;
  }

  function thumbsHtml(e, k) {
    const t = e.thumbnails, vs = ((t && t.variants) || []).filter((v) => /^[a-c]$/.test(v.id) && /^[0-9a-f]{64}$/.test(v.sha256));
    if (!vs.length) return "";
    const want = thumbPending(e), cur = want || t.chosen, judge = t.judge_pick || (t.chosen_by === "judge" ? t.chosen : ""), id = "th-" + esc(e.director);
    const hint = want ? "Saving your pick…" : "Tap the thumbnail YouTube should use. " + (t.chosen_by === "owner" ? "Your pick is saved." : "The judge pick is used if you do nothing.");
    return `<div class="thumbs-wrap"><div class="thumbs" role="group" aria-label="Thumbnail">${vs.map((v) => `<button type="button" class="thumb${v.id === cur ? " on" : ""}" data-act="thumbnail" data-key="${esc(k)}" data-variant="${esc(v.id)}" aria-pressed="${v.id === cur}" aria-describedby="${id}"${want ? " disabled" : ""}>
      <img class="timg" data-tsha="${esc(v.sha256)}" alt="Thumbnail option ${esc(v.id.toUpperCase())}">${v.id === judge ? '<span class="badge">judge pick</span>' : ""}</button>`).join("")}</div>
      <p class="hint" id="${id}">${esc(hint)}</p></div>`;
  }

  function whyHtml(e) {
    const b = e.brief, q = e.qa, tr = e.trace_summary;
    if (!b && !q && !tr) return "";
    const srcs = ((b && b.sources) || []).filter((u) => /^https:\/\/[^\s"'<>]+$/.test(u) && !/^https:\/\/github\.com\//.test(u));
    let h = `<details class="why" data-w="${esc(e.director)}" ${S.openWhy.has(e.director) ? "open" : ""}><summary>Why this video</summary>`;
    if (b && b.angle) h += `<p class="desc"><strong>Angle:</strong> ${esc(b.angle)}</p>`;
    if (srcs.length) h += `<p class="desc"><strong>Sources:</strong></p><ul class="srcs">${srcs.map((u) => `<li><a class="src" href="${esc(u)}" target="_blank" rel="noopener noreferrer">${esc(u.replace(/^https:\/\//, "").slice(0, 70))}</a></li>`).join("")}</ul>`;
    if (q) {
      const sc = Object.entries(q.scores || {}).map(([n, v]) => `${n.replace(/_/g, " ")} ${Math.round(v)}`).join(", ");
      h += `<p class="desc"><strong>Quality check:</strong> ${esc({ pass: "passed", needs_attention: "needs attention", retry: "retrying" }[q.verdict] || q.verdict)}${sc ? " · " + esc(sc) : ""}</p>`;
    }
    if (tr) {
      const ag = Object.entries(tr.agents || {}).map(([slot, a]) => `${slot.replace(/\./, " ")}: ${(a || []).join(", ")}`);
      h += `<p class="desc"><strong>How this was made:</strong> ${esc(ag.join("; ") || "built-in steps")}</p>`;
      if ((tr.degraded || []).length) h += `<p class="desc"><strong>Simplified steps:</strong> ${esc(tr.degraded.map((d) => d.replace(/^degraded:/, "")).join(", "))}</p>`;
    }
    return h + "</details>";
  }

  function moreHtml(e, k) {
    const d = esc(e.director), opts = [
      ["take_voice", "New voice", "Same script and plan, a new voice performance. Comes back as a new video to decide on."],
      ["take_script", "New script", "Same topic and sources, a new script; voice and visuals are made again."],
      ["new_topic", "New topic", "A different topic. This video stays here until you decide."],
    ];
    return `<details class="more" data-m="${d}" ${S.openMore.has(e.director) ? "open" : ""}><summary>More ways to regenerate</summary>${opts.map(([act, label, hint]) =>
      `<div><button class="opt" data-act="${act}" data-key="${esc(k)}" aria-describedby="${act}-${d}">${esc(label)}</button><p class="hint" id="${act}-${d}">${esc(hint)}</p></div>`).join("")}</details>`;
  }

  function cardHtml(e, st) {
    const m = e.meta || {}, name = NAMES[e.director] || e.director, vis = String(m.privacy || "public").toLowerCase();
    const chan = m.channel || "the channel", k = keyOf(e);
    const pill = { busy: ["Working…", "busy"], uploaded: ["Uploaded", "ok"], rejected: ["Rejected", "bad"], uncertain: ["Check YouTube", "warn"], pending: [(e.generation || 1) > 1 ? "New version" : (e.qa && e.qa.verdict === "needs_attention" ? "Needs attention" : "Needs your decision"), "warn"] }[st.kind];
    let h = `<article class="card" data-key="${esc(k)}" aria-labelledby="n-${esc(e.director)}"><div class="head"><h2 class="name" id="n-${esc(e.director)}">${esc(name)}</h2><span class="pill ${pill[1]}">${esc(pill[0])}</span></div>
      <div class="title">${esc(m.title || e.topic)}</div><div class="meta">${esc(e.duration)} seconds${(e.generation || 1) > 1 ? " · version " + esc(e.generation) : ""}</div>
      <div class="chips"><span class="chip">${esc(e.director === "stickman" ? "Stickman" : "Realistic")}</span><span class="chip">9:16 Vertical</span><span class="chip">Take ${esc(e.generation || 1)}</span></div>
      ${st.kind === "uploaded" ? "" : playerHtml(e, name)}
      <details data-d="${esc(e.director)}" ${S.open.has(e.director) ? "open" : ""}><summary>Title, description and tags</summary><p class="desc">${esc(m.description || "")}</p><p class="desc">Tags: ${esc((m.tags || []).join(", "))}</p></details>
      ${whyHtml(e)}`;
    if (st.kind === "busy") {
      h += `<div class="result busy" role="status"><strong>${esc({ approve_upload: "Approved. Uploading this video to YouTube.", reject: "Rejecting this version.", regenerate: "Making a fresh version." }[st.action] || "Working.")}</strong>${stepsHtml(st.action, st.stage)}${st.run ? `<p class="hint"><a href="${esc(st.run.html_url)}" target="_blank" rel="noopener noreferrer">Live progress on GitHub</a></p>` : ""}</div>`;
    } else if (st.kind === "uploaded") {
      const u = ytLink(e.youtube_url);
      h += `<div class="result ok"><strong>Uploaded to YouTube</strong>${u ? `<p><a href="${esc(u)}" target="_blank" rel="noopener noreferrer">Open the video on YouTube</a></p>` : ""}</div>`;
    } else if (st.kind === "uncertain") {
      const why = e.notice && e.notice.message ? `<p>${esc(e.notice.message)}</p>` : "";
      h += `<div class="result warn"><strong>Check YouTube before doing anything else.</strong>${why}<p>This version is locked so it cannot be uploaded twice.</p></div>`;
    } else if (st.kind === "rejected") {
      h += lostHtml(st) + `<div class="result bad"><strong>Rejected.</strong> This version will not be uploaded.</div>
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}"><span class="ico" aria-hidden="true">&#8635;</span> Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only ${esc(name)} again. It comes back as a new version waiting for your decision.</p></div>${moreHtml(e, k)}`;
    } else {
      if (st.lostMsg) h += lostHtml(st);
      if (st.failed) { const why = failureText(st.failed, e); h += `<div class="result bad" id="f-${esc(e.director)}"><strong>That did not go through.</strong><p>${esc(why)}</p></div>`; }
      else if ((e.generation || 1) > 1) h += `<div class="result ok"><strong>Fresh version ready.</strong> Earlier decisions do not apply to it.</div>`;
      h += qaHtml(e) + thumbsHtml(e, k);
      h += `<div><button class="btn approve" data-act="approve_upload" data-key="${esc(k)}" aria-describedby="ap-${esc(e.director)}">Approve &amp; upload</button>
        <p class="hint" id="ap-${esc(e.director)}"><strong>Uploads this exact video to YouTube as ${esc(vis.toUpperCase())} on ${esc(chan)} right away.</strong> No further confirmation.</p></div>
        <div class="row"><div><button class="btn reject" data-act="reject" data-key="${esc(k)}" aria-describedby="rj-${esc(e.director)}">Reject</button><p class="hint" id="rj-${esc(e.director)}">Never uploads this one.</p></div>
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}"><span class="ico" aria-hidden="true">&#8635;</span> Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only this version again.</p></div></div>${moreHtml(e, k)}`;
    }
    return h + "</article>";
  }

  async function draw(force) {
    const shown = latestPerDirector(S.entries), cards = $("cards");
    const states = shown.map((e) => [e, stateOf(e)]);
    const ms = makeState();
    const sig = JSON.stringify([states.map(([e, s]) => [keyOf(e), e.status, s.kind, s.action, s.stage, s.failed && s.failed.id, s.lostMsg, e.notice && e.notice.run_id,
      e.thumbnails && [e.thumbnails.chosen, e.thumbnails.chosen_by], thumbPending(e), e.qa && e.qa.verdict]), !!device(), ms && [ms.kind, ms.stage, ms.run && ms.run.id], S.health && S.health.time]);
    if (sig === S.sig) return;
    if (anyPlaying() && !force) { S.deferred = true; return; } // never interrupt the owner while a preview plays
    S.sig = sig; S.deferred = false;
    cards.setAttribute("aria-busy", "false");
    const mk = $("make");
    mk.hidden = !ms; mk.innerHTML = makeHtml(ms);
    const sysHtml = systemHtml(S.health), sy = $("system");
    if (sy.dataset.h !== sysHtml) { const open = sy.querySelector("details") && sy.querySelector("details").open; sy.innerHTML = sysHtml; sy.dataset.h = sysHtml; if (open && sy.querySelector("details")) sy.querySelector("details").open = true; }
    sy.hidden = !sysHtml;
    cards.innerHTML = shown.length ? states.map(([e, s]) => cardHtml(e, s)).join("") : `<p class="empty">No previews are waiting.</p>`;
    const needSetup = shown.length && !device() && states.some(([, s]) => s.kind === "pending" || s.kind === "rejected");
    const setup = $("setup");
    setup.hidden = !needSetup;
    if (needSetup) setup.innerHTML = `<p><strong>One-time setup.</strong> Let this device send your decisions. You only do this once.</p><a class="btn approve" href="authorize.html">Authorize this device</a>`;
    const d = device();
    $("who").innerHTML = d ? `Decisions are sent as ${esc(d.login)} · <a href="authorize.html#forget">Remove this device</a>` : "";
    const busy = states.some(([, s]) => s.kind === "busy");
    $("status").textContent = busy ? "Working on your decision." : "";
    chrome(shown, states);
    attachPlayers();
  }

  function inputsFor(e, action, extra) {
    if (action === "regenerate") return { director: e.director, job_id: e.job_id, video_sha256: e.sha256, generation: String(e.generation || 1) };
    if (action === "thumbnail") return { director: e.director, job_id: e.job_id, video_sha256: e.sha256, variant: extra.variant };
    if (action === "take_voice" || action === "take_script") return { mode: "new_take", parent_job: e.job_id, take: action === "take_voice" ? "voice" : "script", language: "en" };
    if (action === "new_topic") return { mode: "new_video", language: "en" };
    if (action === "new_video") return { mode: "new_video", language: extra.language, niche: extra.niche, topic: extra.topic };
    return { decision: action, director: e.director, job_id: e.job_id, video_sha256: e.sha256 };
  }

  async function dispatch(e, action, extra = {}) {
    const inputs = inputsFor(e, action, extra);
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
    const k = keyOf(e), pk = action === "thumbnail" ? k + "#thumb" : MAKE_ACTS.has(action) ? "make" : k;
    if (pk === "make" ? makePending() : pk !== k ? thumbPending(e) : pend()[k]) return; // repeated tap: one request at a time
    if (action === "thumbnail" && !/^[a-c]$/.test(b.dataset.variant || "")) return;
    const p = pend();
    b.disabled = true;
    p[pk] = { action, ts: Date.now(), variant: b.dataset.variant };
    setPend(p);
    S.sig = ""; draw(true);
    try { await dispatch(e, action, { variant: b.dataset.variant }); }
    catch (x) {
      const q = pend(); delete q[pk]; setPend(q);
      S.sig = ""; await draw(true);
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
      await Promise.all([loadRuns(), loadMakeStatus(), loadHealth()]);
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


  /* ---------- phone layout: segmented tabs, swipe dots, header line, theme ---------- */
  const SHORT = { stickman: "Stickman", realistic_footage: "Realistic" };
  function chrome(shown, states) {
    const tabs = $("tabs"), cards = $("cards");
    if (S.active >= shown.length) S.active = 0;
    tabs.hidden = shown.length < 2;
    tabs.innerHTML = shown.map((e, i) => `<button class="tab" type="button" role="tab" data-tab="${i}" aria-selected="${i === S.active}">${esc(SHORT[e.director] || e.director)}</button>`).join("");
    $("swipe").hidden = shown.length < 2;
    $("dots").innerHTML = shown.map((e, i) => `<i class="${i === S.active ? "on" : ""}"></i>`).join("");
    const waiting = states.filter(([, s]) => s.kind === "pending" || s.kind === "rejected").length;
    $("sub").textContent = shown.length ? "awesomecontents - " + (shown[0].topic || "") : "Choose which version goes to YouTube.";
    const d = device(), av = $("avatar");
    av.hidden = !d; av.textContent = d ? String(d.login || "?").slice(0, 1) : "";
    if (cards.clientWidth) cards.scrollLeft = S.active * (cards.clientWidth + 12);
    return waiting;
  }
  function goTo(i) {
    const cards = $("cards");
    S.active = i;
    cards.scrollTo({ left: i * (cards.clientWidth + 12), behavior: "smooth" });
    document.querySelectorAll(".tab").forEach((t, n) => t.setAttribute("aria-selected", String(n === i)));
    document.querySelectorAll("#dots i").forEach((d, n) => d.classList.toggle("on", n === i));
  }
  function applyTheme(t) {
    document.documentElement.dataset.theme = t;
    $("theme-light").setAttribute("aria-pressed", String(t === "light"));
    $("theme-dark").setAttribute("aria-pressed", String(t === "dark"));
    const m = document.querySelector('meta[name="theme-color"]');
    if (m) m.content = t === "light" ? "#f6f2ec" : "#0c0b0a";
  }
  (function initTheme() {
    let t = null;
    try { t = localStorage.getItem(THEME_KEY); } catch (e) { /* ignore */ }
    if (t !== "light" && t !== "dark") t = window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    applyTheme(t);
    for (const n of ["light", "dark"]) $("theme-" + n).addEventListener("click", () => { applyTheme(n); localStorage.setItem(THEME_KEY, n); });
  })();
  document.addEventListener("click", (ev) => { const b = ev.target.closest(".tab[data-tab]"); if (b) goTo(Number(b.dataset.tab)); });
  let scrollTimer = null;
  $("cards").addEventListener("scroll", () => {
    clearTimeout(scrollTimer);
    scrollTimer = setTimeout(() => {
      const c = $("cards"), i = Math.round(c.scrollLeft / (c.clientWidth + 12));
      if (c.scrollWidth > c.clientWidth + 4 && i !== S.active && i >= 0) goTo(i);
    }, 90);
  }, { passive: true });

  document.addEventListener("toggle", (ev) => {
    const d = ev.target;
    if (d.tagName !== "DETAILS") return;
    for (const [attr, set] of [["d", S.open], ["w", S.openWhy], ["m", S.openMore]]) if (d.dataset[attr]) { d.open ? set.add(d.dataset[attr]) : set.delete(d.dataset[attr]); }
  }, true);

  /* ---------- New video sheet: dispatches director-make.yml; empty fields = the channel picks ("surprise me") ---------- */
  function sheet(open) { $("sheet").hidden = !open; $("new-video").setAttribute("aria-expanded", String(open)); if (open) $("nv-topic").focus(); }
  $("new-video").addEventListener("click", () => sheet($("sheet").hidden));
  $("nv-cancel").addEventListener("click", () => sheet(false));
  $("nv-send").addEventListener("click", async () => {
    const msg = $("nv-msg");
    if (!device()) { sheet(false); const s = $("setup"); s.hidden = false; s.innerHTML = `<p><strong>One-time setup.</strong> Let this device send your decisions. You only do this once.</p><a class="btn approve" href="authorize.html">Authorize this device</a>`; return; }
    if (makePending()) { msg.textContent = "A new video was just requested. Wait for it to start."; return; }
    const topic = $("nv-topic").value.replace(/\s+/g, " ").trim().slice(0, 70), niche = $("nv-niche").value.toLowerCase().replace(/[^a-z_]/g, "").slice(0, 30);
    const language = $("nv-lang").value === "hi" ? "hi" : "en";
    const p = pend(); p.make = { action: "new_video", ts: Date.now() }; setPend(p);
    $("nv-send").disabled = true;
    try { await dispatch(null, "new_video", { topic, niche, language }); msg.textContent = ""; sheet(false); $("nv-topic").value = ""; $("nv-niche").value = ""; }
    catch (x) { const q = pend(); delete q.make; setPend(q); msg.textContent = x.message; }
    finally { $("nv-send").disabled = false; }
    S.sig = ""; draw(true); schedule(1500);
  });
  document.addEventListener("click", onTap);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  $("refresh").addEventListener("click", () => { S.sig = ""; tick(); });
  document.addEventListener("pause", () => { if (S.deferred) draw(); }, true);
  document.addEventListener("ended", () => { if (S.deferred) draw(); }, true);
  refreshCaches().then((reloading) => { if (!reloading) { tick().then(() => schedule()); } });
})();
