'use strict';
// Story scenes for the stickman director. Every scene reuses the same two characters (Mia and Bram),
// the same room and the same palette. Actions are driven by cues that the storyboard anchors to spoken words.
const R = require('./rig');
const { clamp, lerp, easeOut, easeOutBack, easeInOut, poseAt, drawMia, drawBram, heart, star, roundRect, strokePath } = R;

const THEME = { ink: '#1b1f3b', scarf: '#ff7a45', brain: '#f4a6c0', brainDark: '#d9769b' };
const FLOOR = 1250;
const MIA = { x: 300, scale: 1.55, facing: 1 };
const HIP_Y = FLOOR - 92 * MIA.scale;
const DESK_Y = 1040;

const mix = (a, b, t) => {
  const pa = a.match(/\w\w/g).map((h) => parseInt(h, 16)), pb = b.match(/\w\w/g).map((h) => parseInt(h, 16));
  return `rgb(${pa.map((v, i) => Math.round(lerp(v, pb[i], t))).join(',')})`;
};

function room(ctx, S, o = {}) {
  const { W } = S;
  const g = ctx.createLinearGradient(0, 0, 0, FLOOR);
  g.addColorStop(0, o.top || '#fdeedd'); g.addColorStop(1, o.bottom || '#f9d9bd');
  ctx.fillStyle = g; ctx.fillRect(0, 0, W, FLOOR);
  // window with sky and sun
  const wx = 690, wy = 230, ww = 290, wh = 330;
  const sky = ctx.createLinearGradient(0, wy, 0, wy + wh);
  sky.addColorStop(0, o.skyTop || '#8fc8f0'); sky.addColorStop(1, o.skyBottom || '#d9f0ff');
  ctx.fillStyle = sky; roundRect(ctx, wx, wy, ww, wh, 14); ctx.fill();
  ctx.save(); roundRect(ctx, wx, wy, ww, wh, 14); ctx.clip();
  const sunY = o.sunY ?? 0.35;
  ctx.fillStyle = '#ffd35a'; ctx.beginPath(); ctx.arc(wx + ww * 0.5, wy + wh * (0.2 + (1 - sunY) * 0.7), 46, 0, Math.PI * 2); ctx.fill();
  ctx.fillStyle = 'rgba(255,255,255,0.85)';
  const cx = (S.T * 8) % 400;
  for (const [ox, oy, r] of [[40, 90, 30], [70, 80, 38], [110, 92, 28]]) { ctx.beginPath(); ctx.arc(wx - 100 + ((ox + cx) % 460), wy + oy, r, 0, Math.PI * 2); ctx.fill(); }
  ctx.restore();
  ctx.strokeStyle = THEME.ink; ctx.lineWidth = 9; roundRect(ctx, wx, wy, ww, wh, 14); ctx.stroke();
  ctx.lineWidth = 6; ctx.beginPath(); ctx.moveTo(wx + ww / 2, wy); ctx.lineTo(wx + ww / 2, wy + wh); ctx.moveTo(wx, wy + wh / 2); ctx.lineTo(wx + ww, wy + wh / 2); ctx.stroke();
  // floor and rug
  ctx.fillStyle = '#c99a6b'; ctx.fillRect(0, FLOOR, W, S.H - FLOOR);
  ctx.fillStyle = '#b5845a'; ctx.fillRect(0, FLOOR, W, 10);
  ctx.fillStyle = 'rgba(70,40,30,0.18)';
  ctx.beginPath(); ctx.ellipse(540, FLOOR + 90, 420, 50, 0, 0, Math.PI * 2); ctx.fill();
  // wall clock
  if (o.clock !== false) {
    const cxk = 150, cyk = 300, r = 70;
    ctx.fillStyle = '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 8;
    ctx.beginPath(); ctx.arc(cxk, cyk, r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    const speed = o.clockSpeed ?? 0.1;
    const a = S.T * speed * Math.PI * 2;
    ctx.lineWidth = 7; ctx.lineCap = 'round';
    ctx.beginPath(); ctx.moveTo(cxk, cyk); ctx.lineTo(cxk + Math.sin(a) * 50, cyk - Math.cos(a) * 50); ctx.stroke();
    ctx.beginPath(); ctx.moveTo(cxk, cyk); ctx.lineTo(cxk + Math.sin(a / 12 + 1) * 34, cyk - Math.cos(a / 12 + 1) * 34); ctx.stroke();
  }
}

function desk(ctx, S, o = {}) {
  ctx.fillStyle = '#8a5a3a'; roundRect(ctx, 430, DESK_Y, 400, 26, 8); ctx.fill();
  ctx.fillStyle = '#6e4529'; ctx.fillRect(450, DESK_Y + 26, 18, FLOOR - DESK_Y - 26); ctx.fillRect(792, DESK_Y + 26, 18, FLOOR - DESK_Y - 26);
  // laptop
  const lx = 520, lw = 250;
  ctx.fillStyle = '#c8ccd8'; roundRect(ctx, lx - 10, DESK_Y - 14, lw + 20, 14, 5); ctx.fill();
  ctx.fillStyle = '#2b2f4a'; roundRect(ctx, lx, DESK_Y - 200, lw, 188, 12); ctx.fill();
  ctx.fillStyle = o.screen || '#f4f7ff'; roundRect(ctx, lx + 12, DESK_Y - 188, lw - 24, 164, 6); ctx.fill();
  if (o.doc !== false) {
    const lines = o.lines ?? 3;
    ctx.fillStyle = '#9aa3c7';
    for (let i = 0; i < lines; i++) ctx.fillRect(lx + 28, DESK_Y - 168 + i * 24, (lw - 70) * (i % 2 ? 0.7 : 0.95), 10);
    if (Math.floor(S.T * 2) % 2 === 0) { ctx.fillStyle = THEME.ink; ctx.fillRect(lx + 28 + (lines ? 60 : 0), DESK_Y - 168 + lines * 24, 4, 16); }
  }
}

function chair(ctx) {
  ctx.fillStyle = '#4a5aa8'; roundRect(ctx, MIA.x - 150, HIP_Y - 10, 190, 22, 8); ctx.fill();
  roundRect(ctx, MIA.x - 168, HIP_Y - 230, 24, 240, 10); ctx.fill();
  ctx.fillStyle = '#39467f'; ctx.fillRect(MIA.x - 60, HIP_Y + 12, 14, FLOOR - HIP_Y - 12);
  ctx.fillRect(MIA.x - 100, FLOOR - 10, 100, 10);
}

function bubble(ctx, x, y, text, S, o = {}) {
  ctx.font = `bold ${o.size || 44}px Arial`;
  const w = ctx.measureText(text).width + 56, h = (o.size || 44) + 40;
  ctx.save(); ctx.translate(x, y); ctx.scale(o.k ?? 1, o.k ?? 1);
  ctx.fillStyle = o.fill || '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 6;
  roundRect(ctx, -w / 2, -h / 2, w, h, 26); ctx.fill(); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(o.tail === 'left' ? -w / 2 + 40 : w / 2 - 70, h / 2 - 2); ctx.lineTo(o.tail === 'left' ? -w / 2 + 20 : w / 2 - 40, h / 2 + 34); ctx.lineTo(o.tail === 'left' ? -w / 2 + 80 : w / 2 - 20, h / 2 - 2); ctx.closePath();
  ctx.fillStyle = o.fill || '#fff'; ctx.fill(); ctx.stroke();
  ctx.fillStyle = o.color || THEME.ink; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText(text, 0, 2);
  ctx.restore();
}

function phone(ctx, x, y, S, rot = 0, scroll = true, scale = 1) {
  ctx.save(); ctx.translate(x, y); ctx.rotate(rot); ctx.scale(scale, scale);
  ctx.fillStyle = '#20243d'; roundRect(ctx, -34, -64, 68, 120, 12); ctx.fill();
  ctx.save(); roundRect(ctx, -29, -56, 58, 104, 8); ctx.clip();
  ctx.fillStyle = '#dff1ff'; ctx.fillRect(-29, -56, 58, 104);
  const off = scroll ? (S.T * 90) % 40 : 0;
  const cols = ['#ff9bb5', '#ffd36b', '#8fd6a8', '#9bb8ff'];
  for (let i = -1; i < 5; i++) { ctx.fillStyle = cols[(i + 4) % 4]; roundRect(ctx, -24, -56 + i * 40 + off, 48, 30, 6); ctx.fill(); }
  ctx.restore(); ctx.restore();
}

function particles(ctx, x, y, since, kind, count, S, o = {}) {
  if (since < 0 || since > (o.life || 1.6)) return;
  for (let i = 0; i < count; i++) {
    const seed = i * 12.9898, ang = (i / count) * Math.PI * 2 + Math.sin(seed) * 0.4;
    const sp = (o.speed || 260) * (0.6 + 0.4 * ((Math.sin(seed * 3.1) + 1) / 2));
    const px = x + Math.cos(ang) * sp * since * (o.spreadX ?? 1), py = y + Math.sin(ang) * sp * since + 120 * since * since * (o.gravity ?? 1) - (o.rise || 0) * since;
    const life = clamp(1 - since / (o.life || 1.6), 0, 1);
    ctx.globalAlpha = life; ctx.fillStyle = kind === 'heart' ? '#ec3a64' : kind === 'coin' ? '#ffc933' : o.color || '#ffb347';
    if (kind === 'heart') heart(ctx, px, py, 16 + (i % 3) * 5); else star(ctx, px, py, 14 + (i % 3) * 5, since * 3 + i);
  }
  ctx.globalAlpha = 1;
}

function miaFor(S, track, face, extra = {}) {
  const pose = poseAt(track, S.t);
  const bob = Math.sin(S.T * 2.2) * 1.5;
  const type = extra.typing ? Math.sin(S.T * 22) * 7 : 0;
  const p = { ...pose, eN: pose.eN + type, eF: pose.eF - type * 0.8, lean: pose.lean + bob * 0.3 };
  const char = { x: MIA.x, y: HIP_Y, scale: MIA.scale, facing: MIA.facing, t: S.T };
  return drawMia(S.ctx, char, p, face, THEME);
}

function bramState(S, o = {}) {
  return { x: o.x ?? 900, y: FLOOR + 6, scale: 1.35, t: S.T, hop: o.hop || 0, squash: o.squash || 0, armL: o.armL, armR: o.armR, mood: o.mood, look: o.look, walk: o.walk };
}

function hopAt(since, h = 60, dur = 0.7) { if (since < 0 || since > dur) return 0; return Math.sin((since / dur) * Math.PI) * h; }
function squashAt(since) { if (since < 0 || since > 0.5) return 0; return Math.sin(since * 12) * 0.14 * (1 - since / 0.5); }

// ---------------- scenes ----------------

function hook(S) {
  const { ctx, t, since } = S;
  room(ctx, S, { top: '#fff1de', bottom: '#fbdcc0' });
  chair(ctx); desk(ctx, S, { lines: 2 });
  const lookB = since('brain_pop') >= 0;
  const shrug = since('later_note') >= 0;
  const track = [{ t: 0, pose: 'sit_type' }, { t: 0.4, pose: 'sit_idle', dur: 0.3 }, { t: S.cueT('brain_pop') - S.start, pose: 'sit_look', dur: 0.4 }, { t: S.cueT('later_note') - S.start, pose: 'sit_slump', dur: 0.5 }];
  const J = miaFor(S, track, { eyes: shrug ? 'wide' : 'open', mouth: since('love') >= 0 ? 'o' : 'smile', brows: shrug ? 'worry' : null, lookX: lookB ? 1 : 0 }, { typing: t < 0.4 });
  // Bram runs in from the right, then hops on "brain"
  const enter = easeOut(clamp(t / 0.6, 0, 1));
  const bx = lerp(1300, 900, enter);
  const sb = since('brain_pop');
  const b = bramState(S, { x: bx, hop: t < 0.6 ? Math.abs(Math.sin(t * 14)) * 24 : hopAt(sb, 90), squash: squashAt(sb), armL: sb >= 0 ? 150 : 40, armR: sb >= 0 ? 60 : 40, walk: t < 0.6, mood: since('love') >= 0 ? 'love' : 'smile' });
  drawBram(ctx, b, THEME);
  if (t < 1.0) { const k = easeOutBack(clamp((t - 0.1) / 0.3, 0, 1)); bubble(ctx, 380, 600, '?', S, { k, size: 64, tail: 'left' }); }
  particles(ctx, b.x, FLOOR - 270, since('love'), 'heart', 9, S, { speed: 300, life: 1.4, rise: 220, gravity: 0.2 });
  // LATER sticky note lands on the laptop
  const sn = since('later_note');
  if (sn >= 0) {
    const k = easeOutBack(clamp(sn / 0.35, 0, 1));
    ctx.save(); ctx.translate(645, DESK_Y - 100); ctx.rotate(-0.12); ctx.scale(k, k);
    ctx.fillStyle = '#ffe66d'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 5; roundRect(ctx, -90, -60, 180, 120, 8); ctx.fill(); ctx.stroke();
    ctx.fillStyle = THEME.ink; ctx.font = 'bold 54px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('LATER', 0, 4);
    ctx.restore();
  }
}

function task(S) {
  const { ctx, t, since } = S;
  room(ctx, S, { top: '#f6efe6', bottom: '#eed9c3', clockSpeed: 0.05 });
  chair(ctx);
  const drop = since('task_drop');
  const shake = drop > 0.35 && drop < 0.9 ? Math.sin(drop * 90) * 10 * (1 - (drop - 0.35) / 0.55) : 0;
  ctx.save(); ctx.translate(shake, shake * 0.4);
  desk(ctx, S, { lines: 5 });
  ctx.restore();
  const wince = since('wince') >= 0, offer = since('offer_phone');
  const tr = [{ t: 0, pose: 'sit_type' }];
  if (since('wince') >= 0) tr.push({ t: S.cueT('wince') - S.start, pose: 'sit_wince', dur: 0.35 });
  if (offer >= 0) tr.push({ t: S.cueT('offer_phone') - S.start, pose: 'sit_look', dur: 0.4 });
  const J = miaFor(S, tr, { eyes: wince ? 'wide' : 'open', mouth: offer >= 0 ? 'o' : wince ? 'worry' : 'smile', brows: wince ? 'worry' : null, lookX: offer >= 0 ? 1 : 0 }, { typing: !wince });
  if (wince && offer < 0 || (wince && offer >= 0)) {
    const hc = J.headC;
    for (let i = 0; i < 3; i++) { const ph = (S.T * 1.6 + i / 3) % 1; ctx.fillStyle = `rgba(80,170,240,${1 - ph})`; ctx.beginPath(); ctx.ellipse(hc.x - 56 + i * 12, hc.y - 20 + ph * 70, 7, 11, 0, 0, Math.PI * 2); ctx.fill(); }
  }
  // heavy block drops on the desk
  if (drop >= 0) {
    const fall = clamp(drop / 0.35, 0, 1);
    const bounce = drop > 0.35 ? Math.abs(Math.sin((drop - 0.35) * 12)) * 26 * Math.exp(-(drop - 0.35) * 5) : 0;
    const y = lerp(-200, DESK_Y - 105, fall * fall) - bounce;
    ctx.save(); ctx.translate(620, y);
    ctx.fillStyle = '#3d3f5c'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 6; roundRect(ctx, -130, -75, 260, 150, 16); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#fff'; ctx.font = 'bold 50px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('HARD', 0, -18); ctx.fillText('TASK', 0, 32);
    ctx.restore();
    if (drop > 0.33 && drop < 0.9) { ctx.fillStyle = `rgba(120,100,90,${0.5 - (drop - 0.33) * 0.8})`; for (let i = 0; i < 6; i++) { ctx.beginPath(); ctx.arc(480 + i * 52 + (drop - 0.33) * (i < 3 ? -140 : 140), DESK_Y - 10 - (drop - 0.33) * 60, 14 + (drop - 0.33) * 30, 0, Math.PI * 2); ctx.fill(); } }
  }
  // Bram offers the phone
  const mood = offer >= 0 ? 'sly' : since('wince') >= 0 ? 'worry' : 'smile';
  const b = bramState(S, { x: 920, armR: offer >= 0 ? 110 + Math.sin(S.T * 8) * 18 : 40, armL: 40, mood, look: -1, squash: squashAt(offer) });
  drawBram(ctx, b, THEME);
  if (offer >= 0) {
    phone(ctx, b.handR.x - 6, b.handR.y - 40, S, Math.sin(S.T * 8) * 0.12, true, 0.9);
    bubble(ctx, 780, 700, 'relief?', S, { k: easeOutBack(clamp(offer / 0.3, 0, 1)), size: 54, tail: 'right', fill: '#fff4fa' });
  }
}

function scroll(S) {
  const { ctx, t, since } = S;
  room(ctx, S, { top: '#eaf3ff', bottom: '#d5e6fa', clockSpeed: 0.03 });
  chair(ctx); desk(ctx, S, { lines: 5, screen: '#dfe6f7' });
  const grab = since('grab_phone'), rw = since('reward'), dl = since('deadline'), later = since('later');
  const tr = [{ t: 0, pose: 'sit_idle' }];
  if (grab >= 0) tr.push({ t: S.cueT('grab_phone') - S.start, pose: 'sit_phone', dur: 0.4 });
  const J = miaFor(S, tr, { eyes: rw >= 0 ? 'wide' : 'open', mouth: rw >= 0 ? 'grin' : 'smile', brows: null, lookX: 0.5, lookY: 0.5 });
  const hand = J.armN[2];
  if (grab >= 0) phone(ctx, hand.x + 10, hand.y - 36, S, 0.1, true, 1.0);
  // reward burst + dopamine meter
  particles(ctx, hand.x + 20, hand.y - 90, rw, 'coin', 12, S, { speed: 380, life: 1.2, rise: 260 });
  if (rw >= 0) {
    ctx.fillStyle = '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 5; roundRect(ctx, 80, 560, 130, 250, 20); ctx.fill(); ctx.stroke();
    const fill = easeOut(clamp(rw / 0.5, 0, 1));
    ctx.fillStyle = '#ffb02e'; roundRect(ctx, 94, 796 - 220 * fill, 102, 220 * fill, 12); ctx.fill();
    ctx.fillStyle = THEME.ink; ctx.font = 'bold 40px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('NOW!', 145, 530);
  }
  // Bram cheers the reward
  const b = bramState(S, { x: 920, hop: hopAt(rw, 80, 0.6), squash: squashAt(rw), armL: rw >= 0 ? 150 : 40, armR: rw >= 0 ? 150 : 40, mood: rw >= 0 ? 'smile' : 'sly', look: -1 });
  drawBram(ctx, b, THEME);
  // deadline calendar far away on the wall, with tiny countdown
  if (dl >= 0) {
    const k = easeOutBack(clamp(dl / 0.4, 0, 1));
    ctx.save(); ctx.translate(540, 250); ctx.scale(k, k);
    ctx.fillStyle = '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 6; roundRect(ctx, -150, -110, 300, 230, 14); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#e03a3a'; roundRect(ctx, -150, -110, 300, 56, 14); ctx.fill(); ctx.strokeStyle = THEME.ink; ctx.stroke();
    ctx.fillStyle = '#fff'; ctx.font = 'bold 36px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle'; ctx.fillText('DEADLINE', 0, -80);
    ctx.fillStyle = THEME.ink; ctx.font = 'bold 84px Arial'; ctx.fillText('7', 0, 24);
    ctx.font = 'bold 30px Arial'; ctx.fillStyle = '#6b6f8d'; ctx.fillText('days away', 0, 84);
    ctx.restore();
  }
  if (later >= 0) bubble(ctx, 330, 560, 'later...', S, { k: easeOutBack(clamp(later / 0.35, 0, 1)), size: 54, tail: 'left', fill: '#fff' });
}

function loop(S) {
  const { ctx, t, since } = S;
  room(ctx, S, { top: '#f1ecff', bottom: '#dcd2f4', clockSpeed: 0.4, skyTop: '#f0a56b', skyBottom: '#ffd9a8', sunY: 0.2 });
  chair(ctx); desk(ctx, S, { lines: 1, screen: '#dfe3f3' });
  const ls = since('loop_start'), fg = since('feels_good'), hg = since('habit_grows');
  const tr = [{ t: 0, pose: 'sit_phone', dur: 0.01 }];
  const J = miaFor(S, tr, { eyes: 'open', mouth: fg >= 0 ? 'grin' : 'smile', lookX: 0.5, lookY: 0.5 });
  const hand = J.armN[2];
  phone(ctx, hand.x + 10, hand.y - 36, S, 0.1, true, 1.0);
  // looping arrows around Mia, thicker as the habit grows
  if (ls >= 0) {
    const grow = easeOut(clamp(ls / 0.6, 0, 1));
    const thick = 10 + (hg >= 0 ? easeOut(clamp(hg / 1.2, 0, 1)) * 18 : 0);
    const cx = 480, cy = 920, r = 360;
    ctx.save(); ctx.strokeStyle = '#7a4fd8'; ctx.lineWidth = thick; ctx.lineCap = 'round';
    for (let k = 0; k < 2; k++) {
      const a0 = S.T * 1.4 + k * Math.PI;
      ctx.beginPath(); ctx.arc(cx, cy, r, a0, a0 + Math.PI * 0.8 * grow); ctx.stroke();
      const ae = a0 + Math.PI * 0.8 * grow;
      const hx = cx + Math.cos(ae) * r, hy = cy + Math.sin(ae) * r;
      ctx.fillStyle = '#7a4fd8'; ctx.beginPath();
      ctx.save(); ctx.translate(hx, hy); ctx.rotate(ae + Math.PI / 2); ctx.moveTo(0, -26); ctx.lineTo(24, 14); ctx.lineTo(-24, 14); ctx.closePath(); ctx.fill(); ctx.restore();
    }
    ctx.restore();
  }
  if (fg >= 0) { for (let i = 0; i < 3; i++) particles(ctx, hand.x + 30, hand.y - 80, fg - i * 0.35, 'heart', 5, S, { speed: 160, life: 1.1, rise: 200, gravity: 0.1 }); }
  // habit plant on the right grows with the word "habit"
  const pk = hg >= 0 ? easeOutBack(clamp(hg / 1.1, 0, 1.0)) : 0.12;
  const px = 930, py = FLOOR;
  ctx.fillStyle = '#c0663a'; ctx.beginPath(); ctx.moveTo(px - 60, py - 80); ctx.lineTo(px + 60, py - 80); ctx.lineTo(px + 42, py); ctx.lineTo(px - 42, py); ctx.closePath(); ctx.fill();
  ctx.strokeStyle = '#2f8f4e'; ctx.lineWidth = 12; ctx.lineCap = 'round';
  const hgt = 70 + pk * 360;
  ctx.beginPath(); ctx.moveTo(px, py - 80); ctx.quadraticCurveTo(px + Math.sin(S.T * 2) * 14, py - 80 - hgt / 2, px, py - 80 - hgt); ctx.stroke();
  ctx.fillStyle = '#3fb865';
  for (let i = 1; i <= 4; i++) { const ly = py - 80 - hgt * i / 5, sz = 40 * pk * (1 - i * 0.1) + 8; for (const sd of [-1, 1]) { ctx.beginPath(); ctx.ellipse(px + sd * (sz * 0.9), ly, sz, sz * 0.45, sd * -0.4, 0, Math.PI * 2); ctx.fill(); } }
  if (hg >= 0) { ctx.fillStyle = THEME.ink; ctx.font = 'bold 52px Arial'; ctx.textAlign = 'center'; ctx.fillText('HABIT', px, py - 80 - hgt - 40); }
  // Bram encourages the loop
  const b = bramState(S, { x: 730, hop: Math.abs(Math.sin(S.T * 3)) * 18, mood: 'love', armL: 120, armR: 120 });
  drawBram(ctx, b, THEME);
}

function start(S) {
  const { ctx, t, since } = S;
  const mo = since('momentum');
  room(ctx, S, { top: '#fff4d6', bottom: '#ffe3b0', clockSpeed: 0.02, skyTop: '#ffb870', skyBottom: '#ffe6a8', sunY: 0.35 + clamp(mo, 0, 1.5) * 0.3 });
  chair(ctx);
  const br = since('break'), tm = since('timer');
  desk(ctx, S, { lines: tm >= 0 ? 3 + Math.min(4, Math.floor(tm * 1.2)) : 2, screen: '#f4f7ff' });
  const tr = [{ t: 0, pose: 'sit_phone', dur: 0.01 }];
  const throwT = S.cueT('break') - S.start;
  tr.push({ t: throwT, pose: 'sit_throw', dur: 0.25 });
  tr.push({ t: throwT + 0.55, pose: 'sit_type', dur: 0.4 });
  const J = miaFor(S, tr, { eyes: 'open', mouth: mo >= 0 ? 'grin' : 'smile', brows: br >= 0 && mo < 0 ? 'determined' : null, lookX: 0.2 }, { typing: br > 0.8 });
  const hand = J.armN[2];
  // broken loop shards
  if (br >= 0 && br < 1.6) {
    ctx.save(); ctx.strokeStyle = '#7a4fd8'; ctx.lineWidth = 24; ctx.lineCap = 'round';
    for (let i = 0; i < 8; i++) {
      const a = (i / 8) * Math.PI * 2, d = 360 + br * 520, al = clamp(1 - br / 1.5, 0, 1);
      ctx.globalAlpha = al; ctx.beginPath(); ctx.arc(480 + Math.cos(a) * (d - 360), 920 + Math.sin(a) * (d - 360) + br * br * 120, 360, a, a + 0.5); ctx.stroke();
    }
    ctx.restore(); ctx.globalAlpha = 1;
  }
  // phone flies away
  if (br < 0) phone(ctx, hand.x + 10, hand.y - 36, S, 0.1, true, 1.0);
  else if (br < 0.9) { const k = br / 0.9; phone(ctx, lerp(hand.x, -120, k), lerp(hand.y - 36, 500, k) - Math.sin(k * Math.PI) * 360, S, k * 14, false, 1.0); }
  // 2:00 timer
  if (tm >= 0) {
    const k = easeOutBack(clamp(tm / 0.35, 0, 1));
    ctx.save(); ctx.translate(540, 330); ctx.scale(k, k);
    ctx.fillStyle = '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 8;
    ctx.beginPath(); ctx.arc(0, 0, 150, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#ffd1d1'; ctx.beginPath(); ctx.moveTo(0, 0); ctx.arc(0, 0, 130, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * clamp(tm / 6.5, 0, 0.95)); ctx.closePath(); ctx.fill();
    ctx.fillStyle = THEME.ink; ctx.font = 'bold 84px Arial'; ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
    const secs = Math.max(0, 120 - Math.floor(tm * 18));
    ctx.fillText(`${Math.floor(secs / 60)}:${String(secs % 60).padStart(2, '0')}`, 0, 4);
    ctx.fillStyle = '#e03a3a'; roundRect(ctx, -26, -184, 52, 28, 8); ctx.fill();
    ctx.restore();
  }
  // momentum progress bar + stars
  if (mo >= 0) {
    const fill = easeOut(clamp(mo / 1.0, 0, 1));
    ctx.fillStyle = '#fff'; ctx.strokeStyle = THEME.ink; ctx.lineWidth = 6; roundRect(ctx, 130, 620, 820, 50, 25); ctx.fill(); ctx.stroke();
    ctx.fillStyle = '#35c47a'; roundRect(ctx, 136, 626, 808 * fill, 38, 19); ctx.fill();
    ctx.fillStyle = THEME.ink; ctx.font = 'bold 44px Arial'; ctx.textAlign = 'left'; ctx.fillText('MOMENTUM', 136, 592);
    particles(ctx, 136 + 808 * fill, 645, mo, 'star', 8, S, { speed: 240, life: 1.4, rise: 160, gravity: 0.2 });
  }
  const b = bramState(S, { x: 920, hop: hopAt(mo, 90, 0.7), squash: squashAt(mo), mood: mo >= 0 ? 'love' : 'smile', armL: 40, armR: mo >= 0 ? 160 : 90 });
  drawBram(ctx, b, THEME);
}

// Generic templates for any topic (T-07, T-14). The five story templates above stay for old jobs (I6).
const generic = require('./generic');
module.exports = { hook, task, scroll, loop, start, THEME, ...Object.fromEntries(Object.entries(generic).filter(([k]) => typeof generic[k] === 'function')) };

