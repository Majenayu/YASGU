'use strict';
// Generic stickman templates for any topic (plan.md 6.5, T-07 and T-14). Drawn only from S (ctx, W, H, T, t, scene,
// since(id), cueT(id)) with no unseeded randomness. A missing cue never throws: since() returns -1 for it.
// Text comes from scene.visual (title, bullets, label, prop, left, right, items, values) or falls back to the narration.
const R = require('./rig');
const { clamp, lerp, easeOut, easeOutBack, drawBram, roundRect, star } = R;

const INK = '#1b1f3b';
const FLOOR = 1250;
const PROPS = ['laptop', 'phone', 'coin', 'clock', 'book', 'plant'];

function visual(S) { return (S.scene && S.scene.visual) || {}; }
function words(S, n) { return String((S.scene && S.scene.narration) || '').replace(/[.,!?;:]/g, '').split(/\s+/).filter(Boolean).slice(0, n); }
function appear(S, id, dur = 0.35) { const s = S.since(id); return s < 0 ? 0 : easeOutBack(clamp(s / dur, 0, 1)); }

function background(ctx, S, top, bottom) {
  const g = ctx.createLinearGradient(0, 0, 0, FLOOR);
  g.addColorStop(0, top); g.addColorStop(1, bottom);
  ctx.fillStyle = g; ctx.fillRect(0, 0, S.W, FLOOR);
  ctx.fillStyle = '#c99a6b'; ctx.fillRect(0, FLOOR, S.W, S.H - FLOOR);
  ctx.fillStyle = '#b5845a'; ctx.fillRect(0, FLOOR, S.W, 10);
}

function wrap(ctx, text, maxW) {
  const out = []; let line = '';
  for (const w of String(text).split(/\s+/).filter(Boolean)) {
    const test = line ? line + ' ' + w : w;
    if (ctx.measureText(test).width > maxW && line) { out.push(line); line = w; } else line = test;
  }
  if (line) out.push(line);
  return out;
}

function text(ctx, s, x, y, size, o = {}) {
  ctx.font = `bold ${size}px Arial`; ctx.fillStyle = o.color || INK; ctx.textAlign = o.align || 'center'; ctx.textBaseline = 'middle';
  const lines = wrap(ctx, s, o.maxW || 860).slice(0, o.maxLines || 3);
  lines.forEach((l, i) => ctx.fillText(l, x, y + i * size * 1.2));
  return lines.length;
}

// A simple standing stick figure so generic scenes work without the desk.
function stickFigure(ctx, x, y, s, pose, T) {
  const bob = Math.sin(T * 2.4) * 3;
  ctx.strokeStyle = INK; ctx.lineWidth = 11 * s; ctx.lineCap = 'round';
  const hip = { x, y: y - 120 * s + bob }, neck = { x, y: y - 260 * s + bob };
  ctx.beginPath(); ctx.moveTo(hip.x, hip.y); ctx.lineTo(neck.x, neck.y); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(hip.x, hip.y); ctx.lineTo(x - 40 * s, y); ctx.moveTo(hip.x, hip.y); ctx.lineTo(x + 40 * s, y); ctx.stroke();
  const armUp = pose === 'wow' || pose === 'wave' ? 1 : 0, point = pose === 'point' ? 1 : 0;
  const wave = pose === 'wave' ? Math.sin(T * 10) * 25 : 0;
  ctx.beginPath(); ctx.moveTo(neck.x, neck.y + 20 * s);
  ctx.lineTo(x + (70 + point * 60) * s, neck.y + (armUp ? -90 + wave : point ? -10 : 90) * s); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(neck.x, neck.y + 20 * s); ctx.lineTo(x - 70 * s, neck.y + (armUp ? -90 : 90) * s); ctx.stroke();
  ctx.fillStyle = '#fff'; ctx.lineWidth = 8 * s;
  ctx.beginPath(); ctx.arc(x, neck.y - 55 * s, 55 * s, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.fillStyle = INK;
  const er = pose === 'wow' ? 9 : 7;
  ctx.beginPath(); ctx.arc(x - 18 * s, neck.y - 62 * s, er * s, 0, Math.PI * 2); ctx.arc(x + 18 * s, neck.y - 62 * s, er * s, 0, Math.PI * 2); ctx.fill();
  ctx.lineWidth = 6 * s; ctx.beginPath();
  if (pose === 'wow') ctx.arc(x, neck.y - 32 * s, 10 * s, 0, Math.PI * 2); else ctx.arc(x, neck.y - 40 * s, 16 * s, 0.15 * Math.PI, 0.85 * Math.PI);
  ctx.stroke();
  ctx.strokeStyle = '#ff7a45'; ctx.lineWidth = 14 * s; ctx.beginPath(); ctx.moveTo(x - 30 * s, neck.y + 8 * s); ctx.lineTo(x + 34 * s, neck.y + 2 * s); ctx.stroke();
}

function prop(ctx, name, x, y, k, T) {
  ctx.save(); ctx.translate(x, y); ctx.scale(k, k); ctx.strokeStyle = INK; ctx.lineWidth = 8;
  switch (name) {
    case 'phone': ctx.fillStyle = '#20243d'; roundRect(ctx, -70, -130, 140, 260, 22); ctx.fill(); ctx.fillStyle = '#dff1ff'; roundRect(ctx, -58, -112, 116, 214, 12); ctx.fill(); break;
    case 'coin': ctx.fillStyle = '#ffc933'; ctx.beginPath(); ctx.arc(0, 0, 120, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); ctx.fillStyle = INK; ctx.font = 'bold 120px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('$', 0, 8); break;
    case 'clock': ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(0, 0, 130, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); ctx.lineWidth = 10; ctx.beginPath(); ctx.moveTo(0, 0); ctx.lineTo(Math.sin(T * 2) * 95, -Math.cos(T * 2) * 95); ctx.moveTo(0, 0); ctx.lineTo(60, 0); ctx.stroke(); break;
    case 'plant': ctx.fillStyle = '#c96b4a'; roundRect(ctx, -80, 20, 160, 120, 16); ctx.fill(); ctx.stroke(); ctx.fillStyle = '#3fa66a';
      for (const [a, r] of [[-0.6, 1], [0, 1.2], [0.6, 1]]) { ctx.save(); ctx.rotate(a + Math.sin(T * 1.5) * 0.05); ctx.beginPath(); ctx.ellipse(0, -90 * r, 40, 90 * r, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke(); ctx.restore(); } break;
    case 'laptop': ctx.fillStyle = '#2b2f4a'; roundRect(ctx, -160, -150, 320, 200, 14); ctx.fill(); ctx.fillStyle = '#f4f7ff'; roundRect(ctx, -144, -134, 288, 168, 8); ctx.fill(); ctx.fillStyle = '#c8ccd8'; roundRect(ctx, -190, 50, 380, 22, 8); ctx.fill(); break;
    default: ctx.fillStyle = '#4a7bd0'; roundRect(ctx, -120, -150, 240, 300, 14); ctx.fill(); ctx.stroke(); ctx.fillStyle = '#fff'; roundRect(ctx, -96, -120, 192, 240, 8); ctx.fill(); ctx.fillStyle = '#9aa3c7';
      for (let i = 0; i < 5; i++) ctx.fillRect(-80, -100 + i * 44, 160 * (i % 2 ? 0.7 : 1), 12);
  }
  ctx.restore();
}

function board(ctx, x, y, w, h) {
  ctx.fillStyle = '#ffffff'; ctx.strokeStyle = INK; ctx.lineWidth = 10; roundRect(ctx, x, y, w, h, 24); ctx.fill(); ctx.stroke();
  ctx.fillStyle = '#9aa3c7'; ctx.fillRect(x + w / 2 - 6, y + h, 12, 60);
}

// ---------------- templates ----------------

function reaction(S) {
  const { ctx, T, since } = S;
  background(ctx, S, '#fff1de', '#fbdcc0');
  const pose = since('wow') >= 0 ? 'wow' : since('think') >= 0 ? 'point' : 'idle';
  stickFigure(ctx, 330, FLOOR - 10, 1.6, pose, T);
  const sp = since('pop');
  drawBram(ctx, { x: 820, y: FLOOR + 6, scale: 1.35, t: T, hop: sp >= 0 && sp < 0.7 ? Math.sin(sp / 0.7 * Math.PI) * 90 : 0,
    squash: 0, armL: sp >= 0 ? 150 : 40, armR: sp >= 0 ? 60 : 40, mood: since('wow') >= 0 ? 'love' : 'smile' }, { ink: INK, brain: '#f4a6c0', brainDark: '#d9769b' });
  const kq = appear(S, 'think');
  if (kq > 0) { ctx.save(); ctx.translate(560, 560); ctx.scale(kq, kq); text(ctx, '?', 0, 0, 220, { color: '#4a5aa8' }); ctx.restore(); }
  const kw = appear(S, 'wow');
  if (kw > 0) { ctx.save(); ctx.translate(540, 360); ctx.scale(kw, kw); text(ctx, visual(S).label || '!', 0, 0, visual(S).label ? 110 : 240, { color: '#ec3a64', maxW: 900 }); ctx.restore();
    for (let i = 0; i < 8; i++) { const a = i / 8 * Math.PI * 2, d = 200 + since('wow') * 120; ctx.fillStyle = '#ffb347'; star(ctx, 540 + Math.cos(a) * d, 360 + Math.sin(a) * d * 0.6, 18, T * 3 + i); } }
}

function explain_board(S) {
  const { ctx, T, since } = S;
  background(ctx, S, '#eaf3ff', '#d5e6fa');
  board(ctx, 90, 160, 900, 700);
  const v = visual(S);
  const title = v.title || words(S, 5).join(' ');
  const kt = since('title') >= 0 ? appear(S, 'title') : clamp(S.t / 0.4, 0, 1);
  ctx.save(); ctx.globalAlpha = clamp(kt, 0, 1); text(ctx, title.toUpperCase(), 540, 250, 64, { maxW: 820, maxLines: 2 }); ctx.restore();
  const bullets = (v.bullets && v.bullets.length ? v.bullets : [words(S, 12).slice(5, 9).join(' ')]).slice(0, 3);
  bullets.forEach((b, i) => {
    const k = clamp(appear(S, `bullet${i + 1}`), 0, 1);
    if (k <= 0) return;
    ctx.save(); ctx.globalAlpha = k; ctx.translate(lerp(-60, 0, k), 0);
    ctx.fillStyle = '#35c47a'; ctx.beginPath(); ctx.arc(170, 430 + i * 150, 22, 0, Math.PI * 2); ctx.fill();
    text(ctx, b, 210, 430 + i * 150, 48, { align: 'left', maxW: 720, maxLines: 2 });
    ctx.restore();
  });
  stickFigure(ctx, 880, FLOOR - 10, 1.2, since('bullet1') >= 0 ? 'point' : 'idle', T);
}

function object_zoom(S) {
  const { ctx, T, since } = S;
  background(ctx, S, '#f1ecff', '#dcd2f4');
  const v = visual(S);
  const name = PROPS.includes(v.prop) ? v.prop : 'book';
  const so = since('object');
  const slide = so < 0 ? (S.t < 0.3 ? 0 : 1) : easeOut(clamp(so / 0.5, 0, 1));
  const zoom = since('zoom') >= 0 ? 1 + 0.6 * easeOut(clamp(since('zoom') / 0.6, 0, 1)) : 1;
  if (slide > 0) prop(ctx, name, lerp(1400, 540, slide), 720, zoom, T);
  const kl = appear(S, 'label');
  if (kl > 0) {
    ctx.save(); ctx.translate(540, 1080); ctx.scale(kl, kl);
    const label = v.label || words(S, 3).join(' ');
    ctx.font = 'bold 72px Arial'; const w = Math.min(980, ctx.measureText(label).width + 80);
    ctx.fillStyle = '#ffe66d'; ctx.strokeStyle = INK; ctx.lineWidth = 6; roundRect(ctx, -w / 2, -60, w, 120, 20); ctx.fill(); ctx.stroke();
    text(ctx, label, 0, 0, 64, { maxW: 940, maxLines: 1 });
    ctx.restore();
  }
  stickFigure(ctx, 180, FLOOR - 10, 1.0, since('zoom') >= 0 ? 'wow' : 'idle', T);
}

function compare(S) {
  const { ctx, T, since } = S;
  background(ctx, S, '#fff4d6', '#ffe3b0');
  const v = visual(S), w = words(S, 6);
  const left = v.left || w[0] || 'this', right = v.right || w[w.length - 1] || 'that';
  for (const [side, x, id, col] of [[left, 290, 'left', '#4a7bd0'], [right, 790, 'right', '#ec7a45']]) {
    const k = since(id) >= 0 ? clamp(appear(S, id), 0, 1.2) : (S.t > 0.3 ? 1 : 0);
    if (k <= 0) continue;
    ctx.save(); ctx.translate(x, 620); ctx.scale(k, k);
    ctx.fillStyle = col; ctx.strokeStyle = INK; ctx.lineWidth = 8; roundRect(ctx, -220, -220, 440, 440, 30); ctx.fill(); ctx.stroke();
    text(ctx, String(side).toUpperCase(), 0, 0, 60, { color: '#fff', maxW: 380, maxLines: 3 });
    ctx.restore();
  }
  const kv = appear(S, 'vs');
  if (kv > 0) { ctx.save(); ctx.translate(540, 620); ctx.scale(kv, kv); ctx.fillStyle = '#fff'; ctx.beginPath(); ctx.arc(0, 0, 80, 0, Math.PI * 2); ctx.fill(); ctx.strokeStyle = INK; ctx.lineWidth = 8; ctx.stroke(); text(ctx, 'VS', 0, 4, 64); ctx.restore(); }
  const sw = since('winner');
  if (sw >= 0) { const x = (v.winner === 'left' ? 290 : 790); ctx.fillStyle = '#ffc933'; star(ctx, x, 360 - Math.min(sw, 0.5) * 60, 70, T * 2); }
  stickFigure(ctx, 540, FLOOR - 10, 1.1, sw >= 0 ? 'wow' : 'point', T);
}

function list_reveal(S) {
  const { ctx, T } = S;
  background(ctx, S, '#eafaf1', '#cfeedd');
  const v = visual(S);
  const items = (v.items && v.items.length ? v.items : (v.bullets || [])).slice(0, 4);
  const shown = items.length ? items : [words(S, 3).join(' ')];
  text(ctx, (v.title || words(S, 4).join(' ')).toUpperCase(), 540, 200, 64, { maxW: 920, maxLines: 2 });
  shown.forEach((it, i) => {
    const k = S.since(`item${i + 1}`) >= 0 ? clamp(appear(S, `item${i + 1}`), 0, 1) : (S.t > 0.4 + i * 0.6 ? 1 : 0);
    if (k <= 0) return;
    const y = 400 + i * 190;
    ctx.save(); ctx.globalAlpha = k; ctx.translate(lerp(200, 0, k), 0);
    ctx.fillStyle = '#35c47a'; ctx.beginPath(); ctx.arc(170, y, 60, 0, Math.PI * 2); ctx.fill(); ctx.strokeStyle = INK; ctx.lineWidth = 6; ctx.stroke();
    text(ctx, String(i + 1), 170, y + 4, 64, { color: '#fff' });
    text(ctx, it, 260, y, 52, { align: 'left', maxW: 740, maxLines: 2 });
    ctx.restore();
  });
  stickFigure(ctx, 900, FLOOR - 10, 1.0, 'point', T);
}

function timeline_(S) {
  const { ctx, T } = S;
  background(ctx, S, '#f1f4ff', '#dde3fb');
  const v = visual(S);
  const marks = (v.items && v.items.length ? v.items : (v.bullets || words(S, 8).filter((_, i) => i % 2 === 0))).slice(0, 4);
  const y = 760;
  const prog = clamp(S.t / Math.max(0.5, (S.scene.end - S.scene.start) * 0.8), 0, 1);
  ctx.strokeStyle = INK; ctx.lineWidth = 12; ctx.beginPath(); ctx.moveTo(120, y); ctx.lineTo(120 + 840 * easeOut(prog), y); ctx.stroke();
  marks.forEach((m, i) => {
    const x = 160 + i * (760 / Math.max(1, marks.length - 1 || 1));
    const k = S.since(`t${i + 1}`) >= 0 ? clamp(appear(S, `t${i + 1}`), 0, 1) : (prog * marks.length > i ? 1 : 0);
    if (k <= 0) return;
    ctx.fillStyle = '#ec7a45'; ctx.beginPath(); ctx.arc(x, y, 34 * k, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    text(ctx, m, x, y + (i % 2 ? 140 : -140), 44, { maxW: 260, maxLines: 2 });
  });
  stickFigure(ctx, 540, FLOOR - 10, 1.0, 'idle', T);
}

function chart_bar(S) {
  const { ctx, T } = S;
  background(ctx, S, '#fdf2ff', '#f0d9f7');
  const v = visual(S);
  const vals = (v.values && v.values.length ? v.values : [3, 5, 8]).slice(0, 3).map(Number);
  const labels = (v.items || v.bullets || ['A', 'B', 'C']).slice(0, 3);
  const max = Math.max(...vals, 1);
  ctx.strokeStyle = INK; ctx.lineWidth = 8; ctx.beginPath(); ctx.moveTo(140, 1050); ctx.lineTo(960, 1050); ctx.stroke();
  vals.forEach((val, i) => {
    const s = S.since(`bar${i + 1}`);
    const grow = s >= 0 ? easeOut(clamp(s / 0.8, 0, 1)) : easeOut(clamp((S.t - i * 0.4) / 0.8, 0, 1));
    const h = 700 * (val / max) * grow, x = 220 + i * 260;
    ctx.fillStyle = ['#4a7bd0', '#35c47a', '#ec7a45'][i]; roundRect(ctx, x, 1050 - h, 180, h, 16); ctx.fill(); ctx.stroke();
    if (grow > 0.9) text(ctx, String(labels[i] || ''), x + 90, 1110, 40, { maxW: 240, maxLines: 2 });
  });
  text(ctx, (v.title || words(S, 4).join(' ')).toUpperCase(), 540, 220, 60, { maxW: 920, maxLines: 2 });
}

function story_scene(S) {
  const { ctx, T, since } = S;
  const v = visual(S), place = v.place || 'street';
  const sky = { street: ['#cfe8ff', '#f7fbff'], kitchen: ['#fff1de', '#fbdcc0'], space: ['#0b1030', '#1b2560'] }[place] || ['#cfe8ff', '#f7fbff'];
  background(ctx, S, sky[0], sky[1]);
  if (place === 'space') { ctx.fillStyle = '#fff'; for (let i = 0; i < 40; i++) ctx.fillRect((i * 263) % S.W, (i * 151) % 1100, 4, 4); }
  if (place === 'street') { ctx.fillStyle = '#9aa3c7'; for (let i = 0; i < 4; i++) roundRect(ctx, 40 + i * 270, 600 - (i % 2) * 120, 220, 650 + (i % 2) * 120, 10), ctx.fill(); }
  if (place === 'kitchen') { ctx.fillStyle = '#8a5a3a'; roundRect(ctx, 80, 980, 920, 40, 10); ctx.fill(); }
  const enter = since('enter') >= 0 ? easeOut(clamp(since('enter') / 0.6, 0, 1)) : clamp(S.t / 0.6, 0, 1);
  stickFigure(ctx, lerp(-150, 380, enter), FLOOR - 10, 1.4, since('react') >= 0 ? 'wow' : since('act') >= 0 ? 'point' : 'idle', T);
  if (v.prop) prop(ctx, PROPS.includes(v.prop) ? v.prop : 'book', 760, 820, since('act') >= 0 ? 1 : 0.8, T);
}

function cta_wave(S) {
  const { ctx, T, since } = S;
  background(ctx, S, '#fff1de', '#ffd6b8');
  stickFigure(ctx, 540, FLOOR - 10, 1.8, 'wave', T);
  const k = since('name') >= 0 ? appear(S, 'name') : clamp(S.t / 0.5, 0, 1);
  ctx.save(); ctx.globalAlpha = clamp(k, 0, 1); text(ctx, (visual(S).label || 'awesomecontents').toString(), 540, 360, 84, { color: '#ec3a64', maxW: 960, maxLines: 1 }); ctx.restore();
  for (let i = 0; i < 6; i++) { const a = T * 1.5 + i; ctx.fillStyle = '#ffb347'; star(ctx, 540 + Math.cos(a) * 380, 600 + Math.sin(a) * 120, 16, a); }
}

function thumb_hero(S) {
  // Thumbnail hero frame (T-15): one big expressive mascot, one prop, flat bright background.
  const { ctx, T } = S;
  const v = visual(S);
  ctx.fillStyle = v.bg || '#ffb000'; ctx.fillRect(0, 0, S.W, S.H);
  stickFigure(ctx, 360, 1500, 2.6, 'wow', T);
  drawBram(ctx, { x: 820, y: 1500, scale: 2.0, t: T, hop: 40, squash: 0, armL: 150, armR: 150, mood: 'love' }, { ink: INK, brain: '#f4a6c0', brainDark: '#d9769b' });
  if (v.prop) prop(ctx, PROPS.includes(v.prop) ? v.prop : 'book', 760, 700, 1.4, T);
}

module.exports = { reaction, explain_board, object_zoom, compare, list_reveal, timeline: timeline_, chart_bar, story_scene, cta_wave, thumb_hero,
  PROPS, _helpers: { background, text, stickFigure, prop, board, appear, words, visual, INK, FLOOR } };
