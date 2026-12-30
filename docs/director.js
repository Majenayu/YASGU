/* Director-only screen for GitHub Pages. Shows the current Stickman and Realistic previews and sends one decision per tap
   to GitHub Actions: Approve (uploads that exact video), Reject (never uploads) or Regenerate (render that version again).
   No server: the decision is a workflow_dispatch from this browser using the device authorization saved by authorize.html.
   The workflows re-check the owner account, hash, rights, kill switch, budget and duplicates before anything is uploaded. */
(function () {
  "use strict";
  const UI_VERSION = "3";
  const DEVICE_KEY = "yasgu.device", PENDING_KEY = "yasgu.pending", VER_KEY = "yasgu.ui", THEME_KEY = "yasgu.theme";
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
  const S = { entries: [], runs: [], open: new Set(), sig: "", fetching: false, deferred: false, active: 0, lost: {} };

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

  async function loadVideo(sha) {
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
      MEDIA.urls[sha] = URL.createObjectURL(new Blob([plain], { type: "video/mp4" }));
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
    const keep = new Set(latestPerDirector(S.entries).map((e) => e.sha256));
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
  }
  const anyPlaying = () => Array.from(document.querySelectorAll("video")).some((v) => !v.paused && !v.ended);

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

  function cardHtml(e, st) {
    const m = e.meta || {}, name = NAMES[e.director] || e.director, vis = String(m.privacy || "public").toLowerCase();
    const chan = m.channel || "the channel", k = keyOf(e);
    const pill = { busy: ["Working…", "busy"], uploaded: ["Uploaded", "ok"], rejected: ["Rejected", "bad"], uncertain: ["Check YouTube", "warn"], pending: [(e.generation || 1) > 1 ? "New version" : "Needs your decision", "warn"] }[st.kind];
    let h = `<article class="card" data-key="${esc(k)}" aria-labelledby="n-${esc(e.director)}"><div class="head"><h2 class="name" id="n-${esc(e.director)}">${esc(name)}</h2><span class="pill ${pill[1]}">${esc(pill[0])}</span></div>
      <div class="title">${esc(m.title || e.topic)}</div><div class="meta">${esc(e.duration)} seconds${(e.generation || 1) > 1 ? " · version " + esc(e.generation) : ""}</div>
      <div class="chips"><span class="chip">${esc(e.director === "stickman" ? "Stickman" : "Realistic")}</span><span class="chip">9:16 Vertical</span><span class="chip">Take ${esc(e.generation || 1)}</span></div>
      ${st.kind === "uploaded" ? "" : playerHtml(e, name)}
      <details data-d="${esc(e.director)}" ${S.open.has(e.director) ? "open" : ""}><summary>Title, description and tags</summary><p class="desc">${esc(m.description || "")}</p><p class="desc">Tags: ${esc((m.tags || []).join(", "))}</p></details>`;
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
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}"><span class="ico" aria-hidden="true">&#8635;</span> Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only ${esc(name)} again. It comes back as a new version waiting for your decision.</p></div>`;
    } else {
      if (st.lostMsg) h += lostHtml(st);
      if (st.failed) { const why = failureText(st.failed, e); h += `<div class="result bad" id="f-${esc(e.director)}"><strong>That did not go through.</strong><p>${esc(why)}</p></div>`; }
      else if ((e.generation || 1) > 1) h += `<div class="result ok"><strong>Fresh version ready.</strong> Earlier decisions do not apply to it.</div>`;
      h += `<div><button class="btn approve" data-act="approve_upload" data-key="${esc(k)}" aria-describedby="ap-${esc(e.director)}">Approve &amp; upload</button>
        <p class="hint" id="ap-${esc(e.director)}"><strong>Uploads this exact video to YouTube as ${esc(vis.toUpperCase())} on ${esc(chan)} right away.</strong> No further confirmation.</p></div>
        <div class="row"><div><button class="btn reject" data-act="reject" data-key="${esc(k)}" aria-describedby="rj-${esc(e.director)}">Reject</button><p class="hint" id="rj-${esc(e.director)}">Never uploads this one.</p></div>
        <div><button class="btn" data-act="regenerate" data-key="${esc(k)}" aria-describedby="rg-${esc(e.director)}"><span class="ico" aria-hidden="true">&#8635;</span> Regenerate</button><p class="hint" id="rg-${esc(e.director)}">Renders only this version again.</p></div></div>`;
    }
    return h + "</article>";
  }

  async function draw(force) {
    const shown = latestPerDirector(S.entries), cards = $("cards");
    const states = shown.map((e) => [e, stateOf(e)]);
    const sig = JSON.stringify([states.map(([e, s]) => [keyOf(e), e.status, s.kind, s.action, s.stage, s.failed && s.failed.id, s.lostMsg, e.notice && e.notice.run_id]), !!device()]);
    if (sig === S.sig) return;
    if (anyPlaying() && !force) { S.deferred = true; return; } // never interrupt the owner while a preview plays
    S.sig = sig; S.deferred = false;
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
    chrome(shown, states);
    attachPlayers();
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
    S.sig = ""; draw(true);
    try { await dispatch(e, action); }
    catch (x) {
      const q = pend(); delete q[k]; setPend(q);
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

  document.addEventListener("toggle", (ev) => { const d = ev.target; if (d.tagName === "DETAILS" && d.dataset.d) { d.open ? S.open.add(d.dataset.d) : S.open.delete(d.dataset.d); } }, true);
  document.addEventListener("click", onTap);
  document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
  $("refresh").addEventListener("click", () => { S.sig = ""; tick(); });
  document.addEventListener("pause", () => { if (S.deferred) draw(); }, true);
  document.addEventListener("ended", () => { if (S.deferred) draw(); }, true);
  refreshCaches().then((reloading) => { if (!reloading) { tick().then(() => schedule()); } });
})();
