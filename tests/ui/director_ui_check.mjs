// Browser check of the Pages director screen against a MOCKED GitHub API (no network, no real decisions).
// usage: node director_ui_check.mjs <chrome> <docsDir> <outDir> <fixture.json>
// fixture.json: {"key": base64url, "clips": {"stickman": [sha_v1, sha_v2], "realistic_footage": [sha_v1, sha_v2]},
//                "thumbs": {"stickman": [sha_a, sha_b, sha_c]}}  (encrypted 1280x720 JPEGs in media/)
// docsDir must contain media/<sha>.bin encrypted with that key (built by tests/test_director_player.py).
// It serves docs/, intercepts every https://api.github.com request in Chrome and simulates what the workflows do.
import { spawn } from "node:child_process";
import http from "node:http";
import fs from "node:fs";
import path from "node:path";
import os from "node:os";

const [CHROME, DOCS, OUT, FIXTURE] = process.argv.slice(2);
const FX = JSON.parse(fs.readFileSync(FIXTURE, "utf-8"));
fs.mkdirSync(OUT, { recursive: true });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// Never hang CI: if Chrome stops answering, fail fast with the last check reached.
let LAST = "start";
const WATCHDOG = setTimeout(() => { console.log("FAIL watchdog: browser check exceeded 6 minutes after: " + LAST); process.exit(3); }, 360000);
const results = [];
const check = (name, ok, extra = "") => { LAST = name; results.push({ name, ok: !!ok, extra: String(extra) }); console.log((ok ? "PASS " : "FAIL ") + name + (ok ? "" : "  " + extra)); };

// ---------- static server ----------
const MIME = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json", ".png": "image/png" };
const server = http.createServer((req, res) => {
  let p = decodeURIComponent(new URL(req.url, "http://x").pathname); if (p.endsWith("/")) p += "index.html";
  const swap = G && G.policy.swapMedia && /\/media\/([0-9a-f]{64})\.bin$/.exec(p);
  if (swap && swap[1] === FX.clips.stickman[0]) p = "/media/" + FX.clips.stickman[1] + ".bin"; // another version's file
  if (/\/media\//.test(p) && G) G.mediaHits = (G.mediaHits || 0) + 1;
  const f = path.join(DOCS, p);
  if (!f.startsWith(DOCS) || !fs.existsSync(f) || fs.statSync(f).isDirectory()) { res.writeHead(404); return res.end("nf"); }
  res.writeHead(200, { "content-type": MIME[path.extname(f)] || "application/octet-stream", "cache-control": "no-store" }); res.end(fs.readFileSync(f));
});
await new Promise((r) => server.listen(0, "127.0.0.1", r));
const BASE = `http://127.0.0.1:${server.address().port}/`;

// ---------- mocked GitHub ----------
const A = "a".repeat(63), B = "b".repeat(63);
const mk = (dir) => ({ job_id: "5ae6ca41", director: dir, topic: "Why Your Brain Loves Procrastination", sha256: FX.clips[dir][0], duration: 20, voice: "en-US-GuyNeural", generation: 1, status: "awaiting_review",
  meta: { channel: "awesomecontents", title: "Why Your Brain Loves Procrastination #Shorts", description: "Why does your brain love procrastination?\n\n#facts #Shorts", tags: ["facts", "shorts"], privacy: "public" },
  watch_url: "https://github.com/Majenayu/YASGU/releases/tag/untagged-" + dir, published: "2026-12-30T10:00:00" });
const extras = (dir) => dir === "stickman"
  ? { thumbnails: { chosen: "a", chosen_by: "judge", judge_pick: "a", overlay_text: "LOVES DELAY", variants: FX.thumbs.stickman.map((s, i) => ({ id: "abc"[i], sha256: s, scores: { contrast: 12, text_height_pct: 15, legible_small: true, clutter: 0.1 } })) },
      qa: { verdict: "pass", scores: { human_feel: 92, script: 100, thumbnail: 100 }, findings: [] },
      brief: { topic: "Why Your Brain Loves Procrastination", angle: "Your brain trades a future reward for relief right now.", sources: ["https://en.wikipedia.org/wiki/Procrastination"], realistic_feasible: true },
      trace_summary: { agents: { "writer.draft": ["fact_scriptwriter"], "thumbnail.concept": ["rule_concept"] }, degraded: ["degraded:writer.hooks"] } }
  : { qa: { verdict: "needs_attention", scores: { human_feel: 70 }, findings: ["tech: picture frozen for 2.5+ s at [3.0] s"] } };
let G;
function reset(policy = {}) {
  G = { entries: [mk("stickman"), mk("realistic_footage")].map((e) => Object.assign(e, extras(e.director))), runs: [], dispatches: [], annotations: {}, nextId: 1000, policy, now: 0, userLogin: "Majenayush", wf: true };
}
const sha = (e) => e.sha256;
function simulate(workflow, inputs) {
  const id = G.nextId++;
  const kind = workflow === "director-regenerate.yml" ? "regenerate" : workflow === "director-thumbnail.yml" ? "thumbnail" : workflow === "director-make.yml" ? "make" : inputs.decision;
  const title = kind === "make" ? `Director make ${inputs.mode} ${inputs.parent_job || ""} ${inputs.take || ""} ${inputs.topic || ""}`
    : kind === "thumbnail" ? `Director thumbnail ${inputs.job_id} ${inputs.director} ${inputs.variant}` : `Director ${kind} ${inputs.job_id} ${inputs.director} ${inputs.video_sha256}`;
  const run = { id, status: "queued", conclusion: null, created_at: new Date().toISOString(), html_url: "https://github.com/Majenayu/YASGU/actions/runs/" + id,
    display_title: title };
  G.runs.unshift(run);
  const e = G.entries.find((x) => x.job_id === inputs.job_id && x.director === inputs.director);
  setTimeout(() => { run.status = "in_progress"; }, 600);
  setTimeout(() => {
    run.status = "completed"; run.conclusion = "success";
    const fail = (m) => { run.conclusion = "failure"; if (e) e.notice = { run_id: String(id), action: kind, message: /Nothing was uploaded|unchanged/.test(m) ? m : m + (kind === "regenerate" ? " The current version is unchanged." : " Nothing was uploaded.") }; };
    if (G.policy.failSilently) { run.conclusion = "failure"; return; } // old runs: no notice recorded
    if (G.policy.fail) return fail(G.policy.fail);
    if (kind === "make") return; // a new job would appear later as new entries
    if (!e || e.sha256 !== inputs.video_sha256) return fail("No preview with that hash is published for this director (stale approval).");
    if (kind === "thumbnail") { Object.assign(e.thumbnails, { chosen: inputs.variant, chosen_by: "owner" }); return; }
    if (kind === "regenerate") {
      if (String(e.generation) !== inputs.generation) return fail("This preview was already regenerated (stale request).");
      if (["uploaded", "uploading", "uncertain"].includes(e.status)) return fail("Preview is " + e.status + "; it cannot be regenerated.");
      const n = e.generation + 1; Object.assign(e, { generation: n, status: "awaiting_review", sha256: FX.clips[e.director][n - 1] || ("e".repeat(63) + n), regenerated: "2026-12-30T11:00:0" + n });
      delete e.thumbnails; delete e.qa; // bound to the old video (build_entries only attaches them for the exact sha)
    } else if (kind === "reject") {
      if (["uploaded", "uploading", "uncertain"].includes(e.status)) return fail("Preview is " + e.status + "; it can no longer be rejected.");
      e.status = "rejected";
    } else {
      if (e.status !== "awaiting_review") return fail("This preview is " + e.status + ". No second upload.");
      e.status = "uploaded"; e.youtube_url = "https://www.youtube.com/watch?v=ABCDEFGHIJK"; e.youtube_video_id = "ABCDEFGHIJK";
    }
  }, 1800);
}
function api(method, url, body) {
  const u = new URL(url), p = u.pathname;
  const j = (o, s = 200) => ({ status: s, body: JSON.stringify(o) });
  if (method === "GET" && p.endsWith("/contents/docs/data/previews.json")) return j({ schema: 1, entries: G.entries });
  if (method === "GET" && p.endsWith("/actions/runs")) return j({ workflow_runs: G.runs });
  if (method === "GET" && p.endsWith("/contents/docs/data/health.json")) return G.health ? j(G.health) : j({ message: "Not Found" }, 404);
  if (method === "GET" && p.endsWith("/actions/variables/DIRECTOR_MEDIA_KEY")) { G.keyReads = (G.keyReads || 0) + 1; return G.policy.noKey ? j({ message: "Not Found" }, 404) : j({ name: "DIRECTOR_MEDIA_KEY", value: FX.key }); }
  if (method === "GET" && p.endsWith("/actions/variables")) return G.policy.noVars ? j({ message: "Forbidden" }, 403) : j({ total_count: 1, variables: [] });
  if (/check-runs|annotations/.test(p)) { G.checksCalls = (G.checksCalls || 0) + 1; return j({ message: "fine-grained tokens cannot use the Checks API" }, 403); }
  const d = /\/actions\/workflows\/([^/]+)\/dispatches$/.exec(p);
  if (method === "POST" && d) {
    const b = JSON.parse(body || "{}"); G.dispatches.push({ workflow: d[1], ref: b.ref, inputs: b.inputs });
    if (G.policy.dispatchStatus) return { status: G.policy.dispatchStatus, body: "{}" };
    simulate(d[1], b.inputs); return { status: 204, body: "" };
  }
  if (method === "GET" && p === "/user") return j({ login: G.userLogin });
  if (method === "GET" && /\/actions\/workflows\/director-review.yml$/.test(p)) return G.wf ? j({ id: 1 }) : j({ message: "Not Found" }, 404);
  return j({ message: "unmocked " + p }, 404);
}

// ---------- chrome ----------
const prof = fs.mkdtempSync(path.join(os.tmpdir(), "ui-prof-"));
const ch = spawn(CHROME, ["--headless=new", "--remote-debugging-port=9337", "--user-data-dir=" + prof, "--no-first-run", "--disable-gpu", "--no-sandbox", "about:blank"], { stdio: "ignore" });
let list; for (let i = 0; i < 60; i++) { try { list = await (await fetch("http://127.0.0.1:9337/json")).json(); if (list.length) break; } catch (e) {} await sleep(250); }
if (!list || !list.find((x) => x.type === "page")) { console.log("FAIL chrome did not start"); process.exit(4); }
const ws = new WebSocket(list.find((t) => t.type === "page").webSocketDebuggerUrl);
await new Promise((r) => ws.addEventListener("open", r));
let seq = 0; const pend = new Map(); const pageErrors = [];
const send = (method, params = {}) => new Promise((r, j) => { const i = ++seq; const to = setTimeout(() => { pend.delete(i); j(new Error("CDP timeout: " + method)); }, 30000); pend.set(i, (v) => { clearTimeout(to); r(v); }); ws.send(JSON.stringify({ id: i, method, params })); });
ws.addEventListener("message", async (m) => {
  const d = JSON.parse(m.data);
  if (d.id && pend.has(d.id)) { pend.get(d.id)(d); pend.delete(d.id); return; }
  if (d.method === "Runtime.exceptionThrown") pageErrors.push(d.params.exceptionDetails.exception?.description || d.params.exceptionDetails.text);
  if (d.method === "Fetch.requestPaused") {
    const rq = d.params.request, cors = { "access-control-allow-origin": "*", "access-control-allow-headers": "*", "access-control-allow-methods": "*", "content-type": "application/json" };
    const out = rq.method === "OPTIONS" ? { status: 204, body: "" } : api(rq.method, rq.url, rq.postData);
    const hdr = { ...cors }; if (G.lastAuth !== undefined && rq.method !== "OPTIONS") G.lastAuth = rq.headers.Authorization || rq.headers.authorization || "";
    send("Fetch.fulfillRequest", { requestId: d.params.requestId, responseCode: out.status, responseHeaders: Object.entries(hdr).map(([name, value]) => ({ name, value })), body: Buffer.from(out.body).toString("base64") });
  }
});
const ev = async (e) => { const r = await send("Runtime.evaluate", { expression: e, awaitPromise: true, returnByValue: true }); if (r.result.exceptionDetails) throw new Error(JSON.stringify(r.result.exceptionDetails)); return r.result.result.value; };
const until = async (e, ms = 20000) => { const t = Date.now(); while (Date.now() - t < ms) { if (await ev(e)) return true; await sleep(150); } return false; };
await send("Runtime.enable"); await send("Page.enable");
await send("Fetch.enable", { patterns: [{ urlPattern: "https://api.github.com/*" }] });
let injected = null, openCount = 0;
async function open(url, { token = true, w = 390, h = 844, mobile = true } = {}) {
  if (injected) await send("Page.removeScriptToEvaluateOnNewDocument", { identifier: injected });
  const id = ++openCount;
  const src = `try{ if(sessionStorage.getItem('__seeded')!=='${id}'){ sessionStorage.setItem('__seeded','${id}'); sessionStorage.removeItem('yasgu.pending'); localStorage.clear(); ${token ? `localStorage.setItem('yasgu.device', JSON.stringify({token:'ghp_FAKE_TEST_TOKEN',login:'Majenayush'}));` : ""} localStorage.setItem('yasgu.ui','1'); } }catch(e){}`;
  injected = (await send("Page.addScriptToEvaluateOnNewDocument", { source: src })).result.identifier;
  await send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: mobile ? 2 : 1, mobile });
  await send("Page.navigate", { url: "about:blank" }); await sleep(100);
  await send("Page.navigate", { url: BASE + url });
}
const shot = async (name) => { const r = await send("Page.captureScreenshot", { format: "png" }); fs.writeFileSync(path.join(OUT, name + ".png"), Buffer.from(r.result.data, "base64")); };
const card = (dir) => `document.querySelector('[data-key^="5ae6ca41/${dir}/"]')`;
const text = (dir) => ev(`(${card(dir)}||{innerText:''}).innerText`);
const tap = (dir, act) => ev(`(()=>{const b=${card(dir)}.querySelector('[data-act=${act}]'); if(!b||b.disabled) return false; b.click(); return true;})()`);
const ready = () => until(`document.querySelectorAll('.card').length===2`);

// ============ 1. layout, accessibility, copy, hidden legacy ============
reset(); await open("");
check("two director cards load", await ready());
const t0 = await ev("document.body.innerText");
check("only Stickman and Realistic shown", /Stickman/.test(t0) && /Realistic footage/.test(t0));
for (const w of ["Today", "Queue", "History", "Review", "Settings", "Stats"]) check("no '" + w + "' nav", !new RegExp("\\b" + w + "\\b").test(t0));
for (const w of ["sha", "SHA", "token", "Token", "workflow", "Workflow", "a".repeat(20), "5ae6ca41"]) check("decision UI hides '" + w.slice(0, 8) + "'", !t0.includes(w));
check("approve consequence is inline", /Uploads this exact video to YouTube as PUBLIC on awesomecontents right away\. No further confirmation/.test(t0));
check("reject and regenerate consequences inline", /Never uploads this one/.test(t0) && /Renders only this version again/.test(t0));
check("no link leaves Pages to watch (only source links in Why this video)", await ev(`document.querySelectorAll('.card a[target=_blank]:not(.src), a.watch').length===0`));
const sizes = await ev(`Array.from(document.querySelectorAll('button.btn,a.btn')).map(b=>Math.round(b.getBoundingClientRect().height))`);
check("every touch target >= 48px (mobile)", sizes.length >= 6 && sizes.every((h) => h >= 48), sizes.join(","));
check("no horizontal scroll on mobile", await ev("document.documentElement.scrollWidth<=window.innerWidth"));
check("buttons are described for screen readers", await ev(`Array.from(document.querySelectorAll('button[data-act]')).every(b=>document.getElementById(b.getAttribute('aria-describedby')))`));
await shot("mobile-pending");
await open("", { w: 1280, h: 900, mobile: false }); await ready(); await shot("desktop-pending");
check("two columns on desktop", await ev(`(()=>{const c=document.querySelectorAll('.card');return Math.abs(c[0].getBoundingClientRect().top-c[1].getBoundingClientRect().top)<4})()`));

// ============ 1b. private inline playback ============
reset(); await open(""); await ready();
check("both players unlock and verify their exact version", await until(`document.querySelectorAll('.player.ready').length===2`, 30000), await ev(`Array.from(document.querySelectorAll('.player-msg')).map(m=>m.textContent).join('|')`));
const pv = await ev(`JSON.stringify(Array.from(document.querySelectorAll('.player')).map(b=>{const v=b.querySelector('video');return {sha:b.dataset.sha, card:b.closest('.card').dataset.key.split('/')[2], src:v.src.slice(0,5), ctl:v.controls, inline:v.playsInline, w:v.videoWidth, h:v.videoHeight, d:Math.round(v.duration)}}))`);
const players = JSON.parse(pv);
check("player shows the version on its own card", players.every((x) => x.sha === x.card) && players[0].sha === FX.clips.stickman[0] && players[1].sha === FX.clips.realistic_footage[0], pv);
check("players are inline blob: videos with native controls", players.every((x) => x.src === "blob:" && x.ctl && x.inline), pv);
check("real decoded video 1080x1920, 20s", players.every((x) => x.w === 1080 && x.h === 1920 && x.d === 20), pv);
const play = await ev(`(async()=>{const v=document.querySelectorAll('.player video')[0]; v.muted=true; v.currentTime=12; await new Promise(r=>{v.onseeked=r;setTimeout(r,4000)}); const seek=v.currentTime; await v.play(); await new Promise(r=>setTimeout(r,1200)); const t=v.currentTime; const playing=!v.paused; v.muted=false; const sound=!v.muted && v.volume>0; v.pause(); return JSON.stringify({seek,t,playing,sound,fs:typeof v.requestFullscreen==='function'||typeof v.webkitEnterFullscreen==='function'})})()`);
const pl = JSON.parse(play);
check("seeking works", Math.abs(pl.seek - 12) < 0.6, play);
check("playback advances after play", pl.playing && pl.t > pl.seek + 0.5, play);
check("sound can be turned on and fullscreen is available", pl.sound && pl.fs, play);
check("player key never stored in the browser", await ev(`!JSON.stringify([localStorage,sessionStorage]).includes(${JSON.stringify(FX.key)})`));
check("no Checks API calls (fine-grained tokens cannot use it)", !G.checksCalls);
await ev(`document.querySelectorAll('.player video')[1].currentTime=8`); await sleep(400);
await shot("mobile-player");
await open("", { w: 1280, h: 900, mobile: false }); await ready();
check("desktop players ready", await until(`document.querySelectorAll('.player.ready').length===2`, 30000));
await shot("desktop-player");
const mediaBefore = G.mediaHits;

// playing a video is not interrupted by background refreshes
await ev(`(async()=>{const v=document.querySelectorAll('.player video')[0]; v.muted=true; await v.play();})()`);
G.entries[1].status = "rejected";
await ev(`document.getElementById('refresh').click()`); await sleep(1500);
check("refresh does not interrupt a playing preview", await ev(`!document.querySelectorAll('.player video')[0].paused`));
await ev(`document.querySelectorAll('.player video')[0].pause()`);
check("deferred update applies after pause", await until(`/Rejected/.test(${card("realistic_footage")}.innerText)`, 8000));

// a swapped or tampered file is never played
reset({ swapMedia: true }); await open(""); await ready();
check("a file for another version is refused", await until(`/could not be unlocked/.test(${card("stickman")}.innerText)`, 30000) && await ev(`!${card("stickman")}.querySelector('video').src`), await text("stickman"));
check("the other card still plays", await until(`${card("realistic_footage")}.querySelector('.player.ready')!==null`, 30000));

// key missing or not readable
reset({ noKey: true }); await open(""); await ready();
check("missing key explained, nothing played", await until(`/not set up yet/.test(${card("stickman")}.innerText)`, 15000) && await ev(`!document.querySelector('.player.ready')`));
reset(); await open("", { token: false }); await ready();
check("unauthorized device: player asks for authorization and fetches no media", /Authorize this device to play/.test(await text("stickman")) && !G.mediaHits && !G.keyReads);

// ============ 1c. plan.md 9: thumbnail picker, why panel, needs attention, regenerate menu, new video ============
reset(); await open(""); await ready();
check("thumbnail picker shows 3 decrypted 1280x720 variants", await until(`(()=>{const i=${card("stickman")}.querySelectorAll('img.timg');return i.length===3 && Array.from(i).every(x=>x.src.startsWith('blob:') && x.naturalWidth===1280 && x.naturalHeight===720)})()`, 30000));
check("judge pick badge and current choice shown", await ev(`${card("stickman")}.querySelector('.thumb[data-variant=a] .badge')!==null && ${card("stickman")}.querySelector('.thumb[data-variant=a]').getAttribute('aria-pressed')==='true'`));
check("no picker when a preview has no thumbnails", await ev(`${card("realistic_footage")}.querySelectorAll('.thumb').length===0`));
check("needs attention shown with findings, approve still offered", /Needs attention/.test(await text("realistic_footage")) && /picture frozen/.test(await text("realistic_footage")) && await ev(`!!${card("realistic_footage")}.querySelector('[data-act=approve_upload]')`));
await ev(`${card("stickman")}.querySelector('details.why').open=true`); await sleep(200);
const why = await text("stickman");
check("why this video: angle, sources, quality check and how it was made", /Angle:/.test(why) && /Sources:/.test(why) && /Quality check: passed/.test(why) && /How this was made:/.test(why) && /Simplified steps: writer.hooks/.test(why), why);
check("source links are https and leave GitHub alone", await ev(`Array.from(document.querySelectorAll('a.src')).every(a=>a.href.startsWith('https://') && !a.href.includes('github.com') && a.rel.includes('noopener'))`));
await shot("mobile-why");
await ev(`${card("stickman")}.querySelector('.thumb[data-variant=c]').click()`); await ev(`${card("stickman")}.querySelector('.thumb[data-variant=c]') && ${card("stickman")}.querySelector('.thumb[data-variant=c]').click()`); await sleep(600);
const td = G.dispatches.filter((d) => d.workflow === "director-thumbnail.yml");
check("thumbnail tap dispatches once with the exact video and variant", td.length === 1 && td[0].inputs.variant === "c" && td[0].inputs.video_sha256 === G.entries[0].sha256 && td[0].inputs.director === "stickman", JSON.stringify(td));
check("owner pick is shown as saved", await until(`/Your pick is saved/.test(${card("stickman")}.innerText) && ${card("stickman")}.querySelector('.thumb[data-variant=c]').getAttribute('aria-pressed')==='true'`, 30000), await text("stickman"));
await ev(`${card("stickman")}.querySelector('details.more').open=true`); await sleep(200);
check("regenerate menu offers voice, script and topic, each explained", await ev(`['take_voice','take_script','new_topic'].every(a=>{const b=${card("stickman")}.querySelector('[data-act='+a+']'); return b && document.getElementById(b.getAttribute('aria-describedby'))})`));
await tap("stickman", "take_voice"); await sleep(500); await tap("stickman", "new_topic"); await sleep(500);
const md = G.dispatches.filter((d) => d.workflow === "director-make.yml");
check("new voice take dispatches director-make once (second request waits)", md.length === 1 && md[0].inputs.mode === "new_take" && md[0].inputs.take === "voice" && md[0].inputs.parent_job === "5ae6ca41", JSON.stringify(md));
check("make progress strip shown", await until(`!document.getElementById('make').hidden && /Making a new video/.test(document.getElementById('make').innerText)`, 8000));
check("no review decision was sent by these taps", G.dispatches.every((d) => d.workflow !== "director-review.yml"));
await shot("mobile-make");
reset(); await open(""); await ready();
await ev(`document.getElementById('new-video').click()`); await sleep(200);
check("new video sheet opens", await ev(`!document.getElementById('sheet').hidden`));
check("no horizontal scroll with the sheet open (mobile)", await ev("document.documentElement.scrollWidth<=window.innerWidth"));
await shot("mobile-new-video");
await ev(`document.getElementById('nv-topic').value='How bees  vote'; document.getElementById('nv-niche').value='Science!'; document.getElementById('nv-send').click(); document.getElementById('nv-send').click()`); await sleep(700);
const nv = G.dispatches.filter((d) => d.workflow === "director-make.yml");
check("new video dispatches director-make once with cleaned inputs", nv.length === 1 && nv[0].inputs.mode === "new_video" && nv[0].inputs.topic === "How bees vote" && nv[0].inputs.niche === "science" && nv[0].inputs.language === "en" && nv[0].ref === "main", JSON.stringify(nv));
check("sheet closes after sending", await ev(`document.getElementById('sheet').hidden`));
await open("", { w: 1280, h: 900, mobile: false }); await ready();
check("desktop: picker and menu render without overflow", await until(`${card("stickman")}.querySelectorAll('.thumb').length===3`) && await ev("document.documentElement.scrollWidth<=window.innerWidth"));
await shot("desktop-plan9");
reset(); await open("", { token: false }); await ready();
await ev(`document.getElementById('new-video').click(); document.getElementById('nv-send').click()`); await sleep(400);
check("new video without authorization sends nothing", G.dispatches.length === 0 && await ev(`!document.getElementById('setup').hidden`));

// ============ 1d. T-20 System strip: a forced provider outage shows red ============
reset(); G.health = { time: "2026-12-31T04:41:00+00:00", ok: true, items: [{ name: "groq", state: "ok", ok: true }, { name: "gemini", state: "off", ok: true }, { name: "edge_tts", state: "ok", ok: true }, { name: "commons", state: "ok", ok: true }] };
await open(""); await ready();
check("system strip green when everything works", await until(`!document.getElementById('system').hidden && /System: all working/.test(document.getElementById('system').innerText) && !!document.querySelector('.sys.green')`, 10000));
G.health = { time: "2026-12-31T05:41:00+00:00", ok: false, items: [{ name: "groq", state: "down", ok: false }, { name: "gemini", state: "off", ok: true }, { name: "edge_tts", state: "ok", ok: true }, { name: "commons", state: "ok", ok: true }] };
await ev(`document.getElementById('refresh').click()`);
check("forced provider outage shows red with its name", await until(`!!document.querySelector('.sys.red') && /Groq not working/.test(document.getElementById('system').innerText)`, 10000), await ev(`document.getElementById('system').innerText`));
await ev(`document.querySelector('.sys').open=true`); await sleep(150);
check("system details list every service", /Gemini: not set up/.test(await ev(`document.getElementById('system').innerText`)));
await shot("mobile-system-red");
check("touch targets still >= 48px with the strip", (await ev(`Array.from(document.querySelectorAll('button.btn,a.btn')).map(b=>Math.round(b.getBoundingClientRect().height))`)).every((h) => h >= 48));

// ============ 2. no device authorization: one-time setup, nothing dispatched ============
reset(); await open("", { token: false }); await ready();
check("setup banner shown when device not authorized", await until(`!document.getElementById('setup').hidden`));
await tap("stickman", "approve_upload"); await sleep(400);
check("approve without authorization sends nothing", G.dispatches.length === 0);
await shot("mobile-setup");

// ============ 3. all four approve/reject combinations, independent, with repeated taps ============
const combos = [["approve_upload", "approve_upload"], ["approve_upload", "reject"], ["reject", "approve_upload"], ["reject", "reject"]];
for (const [a, b] of combos) {
  reset(); await open(""); await ready();
  const dirs = ["stickman", "realistic_footage"];
  for (const [i, act] of [a, b].entries()) {
    await tap(dirs[i], act); await tap(dirs[i], act); await tap(dirs[i], act); // repeated taps
  }
  await sleep(700);
  check(`combo ${a}+${b}: one dispatch per director despite repeated taps`, G.dispatches.length === 2, JSON.stringify(G.dispatches.map((d) => d.inputs.decision)));
  check(`combo ${a}+${b}: dispatch targets exact video`, G.dispatches.every((d) => d.workflow === "director-review.yml" && d.ref === "main" && d.inputs.video_sha256 === G.entries.find((e) => e.director === d.inputs.director).sha256 && !("commercial_use" in d.inputs) && !("rights_evidence" in d.inputs)));
  check(`combo ${a}+${b}: decisions independent`, G.dispatches.find((d) => d.inputs.director === "stickman").inputs.decision === a && G.dispatches.find((d) => d.inputs.director === "realistic_footage").inputs.decision === b);
  check(`combo ${a}+${b}: progress visible`, await until(`/Uploading|Rejecting/.test(document.body.innerText)`, 5000));
  if (a === "approve_upload" && b === "approve_upload") await shot("mobile-progress");
  const want = (act) => (act === "reject" ? "Rejected" : "Uploaded to YouTube");
  check(`combo ${a}+${b}: results shown`, await until(`/${want(a)}/.test(${card("stickman")}.innerText) && /${want(b)}/.test(${card("realistic_footage")}.innerText)`, 30000), await text("stickman"));
  check(`combo ${a}+${b}: server state matches`, G.entries[0].status === (a === "reject" ? "rejected" : "uploaded") && G.entries[1].status === (b === "reject" ? "rejected" : "uploaded"));
  if (a === "approve_upload" && b === "reject") { await shot("mobile-results"); check("youtube link shown", await ev(`!!${card("stickman")}.querySelector('a[href="https://www.youtube.com/watch?v=ABCDEFGHIJK"]')`)); }
  check(`combo ${a}+${b}: no stray dispatches after finishing`, G.dispatches.length === 2);
}

// ============ 4. reject blocks upload; rejected card offers only Regenerate ============
check("rejected card has no approve button", await ev(`!${card("realistic_footage")}.querySelector('[data-act=approve_upload]') && !!${card("realistic_footage")}.querySelector('[data-act=regenerate]')`));

// ============ 5. regenerate only that director, new pending version needs new approval ============
reset(); await open(""); await ready();
const oldB = G.entries[1].sha256;
await tap("stickman", "regenerate"); await tap("stickman", "regenerate");
await sleep(600);
check("regenerate dispatches once to the regenerate workflow for that director only", G.dispatches.length === 1 && G.dispatches[0].workflow === "director-regenerate.yml" && G.dispatches[0].inputs.director === "stickman" && G.dispatches[0].inputs.generation === "1");
check("regenerate shows progress", await until(`/Making a fresh version/.test(${card("stickman")}.innerText)`, 5000));
check("fresh version appears pending (version 2)", await until(`/New version/.test(${card("stickman")}.innerText) && /Fresh version ready/.test(${card("stickman")}.innerText)`, 30000), await text("stickman"));
check("other director untouched", G.entries[1].sha256 === oldB && /Needs your decision|Needs attention/.test(await text("realistic_footage")));
check("player switches to the fresh version", await until(`${card("stickman")}.querySelector('.player.ready') && ${card("stickman")}.querySelector('.player').dataset.sha===${JSON.stringify(FX.clips.stickman[1])}`, 30000), await text("stickman"));
await shot("mobile-regenerated");
await tap("stickman", "approve_upload"); await sleep(600);
check("approval after regenerate targets the NEW video", G.dispatches.at(-1).inputs.video_sha256 === G.entries[0].sha256 && G.dispatches.at(-1).inputs.video_sha256 !== "a".repeat(63) + "1");
await until(`/Uploaded to YouTube/.test(${card("stickman")}.innerText)`, 30000);

// ============ 6. stale approval (page loaded before another device regenerated) ============
reset(); await open(""); await ready();
const stale = G.entries[0].sha256;
G.entries[0].sha256 = "c".repeat(63) + "9"; G.entries[0].generation = 2; // changed elsewhere, page still shows the old one
await tap("stickman", "approve_upload");
check("stale approval is refused and explained", await until(`/did not go through/.test(${card("stickman")}.innerText) && /stale approval/.test(${card("stickman")}.innerText) && /Nothing was uploaded/.test(${card("stickman")}.innerText)`, 30000) || await until(`/Fresh version ready|New version/.test(${card("stickman")}.innerText)`, 15000), await text("stickman"));
check("stale approval sent the old hash (server refused it)", G.dispatches[0].inputs.video_sha256 === stale && G.entries[0].status === "awaiting_review");

// ============ 7. safety refusal from the workflow is shown, buttons usable again ============
reset({ fail: "Owner rights attestation is not set up (repository variable DIRECTOR_RIGHTS_EVIDENCE). Nothing was uploaded." }); await open(""); await ready();
await tap("realistic_footage", "approve_upload");
check("refusal reason shown", await until(`/rights attestation/.test(${card("realistic_footage")}.innerText) && /Nothing was uploaded/.test(${card("realistic_footage")}.innerText)`, 30000), await text("realistic_footage"));
check("approve button available again after refusal", await ev(`!${card("realistic_footage")}.querySelector('[data-act=approve_upload]').disabled`));
await shot("mobile-refused");

// ============ 7b. failed runs without a recorded reason never claim "nothing was uploaded" ============
reset({ failSilently: true }); await open(""); await ready();
await tap("stickman", "approve_upload");
check("failed upload without reason: accurate default text", await until(`/did not finish and the workflow found no finished YouTube video/.test(${card("stickman")}.innerText)`, 30000), await text("stickman"));
check("failed upload never says nothing was uploaded", !/Nothing was uploaded/.test(await text("stickman")));
await tap("realistic_footage", "regenerate");
check("failed regenerate says the current version is unchanged", await until(`/Regenerate did not complete\. The current version is unchanged/.test(${card("realistic_footage")}.innerText)`, 30000), await text("realistic_footage"));
check("current version still playable after a failed regenerate", await until(`${card("realistic_footage")}.querySelector('.player.ready')!==null && ${card("realistic_footage")}.querySelector('.player').dataset.sha===${JSON.stringify(FX.clips.realistic_footage[0])}`, 30000));

// ============ 8. expired authorization ============
reset({ dispatchStatus: 401 }); await open(""); await ready();
await tap("stickman", "reject");
check("expired authorization explained and device cleared", await until(`/authorization expired/.test(document.body.innerText)`, 8000) && await ev("!localStorage.getItem('yasgu.device')"));
check("no pending lock left after a failed dispatch", await ev(`Object.keys(JSON.parse(sessionStorage.getItem('yasgu.pending')||'{}')).length===0`));

// ============ 9. authorize page ============
reset(); await open("authorize.html", { token: false }); await until("!!document.getElementById('go') && document.readyState==='complete'"); await sleep(200);
await ev("document.getElementById('tok').value='ghp_FAKE'; document.getElementById('go').click()");
check("authorize prefill asks for Actions write and Variables read", await ev(`/actions=write&variables=read/.test(document.getElementById('create').href) && /target_name=Majenayu/.test(document.getElementById('create').href)`));
check("authorize saves the token only after GitHub checks", await until("!!localStorage.getItem('yasgu.device')") && JSON.parse(await ev("localStorage.getItem('yasgu.device')")).login === "Majenayush");
reset(); G.userLogin = "someone-else"; await open("authorize.html", { token: false }); await until("!!document.getElementById('go') && document.readyState==='complete'"); await sleep(200);
await ev("document.getElementById('tok').value='ghp_FAKE'; document.getElementById('go').click()"); await sleep(1200);
check("authorize refuses a non-owner account", await ev("!localStorage.getItem('yasgu.device')") && /not an approved owner/.test(await ev("document.getElementById('msg').textContent")));
reset(); G.wf = false; await open("authorize.html", { token: false }); await until("!!document.getElementById('go') && document.readyState==='complete'"); await sleep(200);
await ev("document.getElementById('tok').value='ghp_FAKE'; document.getElementById('go').click()"); await sleep(1200);
check("authorize refuses a token without Actions access", await ev("!localStorage.getItem('yasgu.device')"));
await shot("mobile-authorize");

// ============ 10. stale caches and old entrypoints ============
reset(); await open("previews.html", { token: false });
check("old previews.html leads to the director screen", await until(`location.pathname.endsWith('/') && !!document.getElementById('cards')`, 8000));
check("page errors", pageErrors.length === 0, pageErrors.join(" | "));

fs.writeFileSync(path.join(OUT, "ui-results.json"), JSON.stringify(results, null, 1));
const failed = results.filter((r) => !r.ok);
console.log(`\n${results.length - failed.length}/${results.length} checks passed`);
ch.kill(); server.close();
clearTimeout(WATCHDOG);
process.exit(failed.length ? 1 : 0);
