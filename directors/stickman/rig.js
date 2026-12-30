'use strict';
// Skeletal rig and drawing helpers. Angles are degrees: 0 = hanging straight down, positive = toward the facing side.
// Poses are interpolated with easing, the way a keyframed animation timeline does it.

const RAD = Math.PI / 180;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const lerp = (a, b, t) => a + (b - a) * t;
const easeInOut = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
const easeOutBack = (t) => { const c1 = 1.70158, c3 = c1 + 1; return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2); };
const easeOut = (t) => 1 - Math.pow(1 - t, 3);

const SIZE = { torso: 130, upperArm: 78, foreArm: 72, thigh: 92, shin: 92, head: 46 };

// lean/head: torso lean and head tilt. a/e = shoulder angle and elbow bend; t/k = thigh angle and knee bend.
const POSES = {
  sit_idle:  { lean: 4,  head: 0,   aN: 25, eN: 25, aF: 20, eF: 20, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_type:  { lean: 10, head: 6,   aN: 48, eN: 42, aF: 40, eF: 50, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_wince: { lean: 24, head: 26,  aN: 20, eN: 70, aF: 16, eF: 80, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_look:  { lean: -4, head: -14, aN: 30, eN: 30, aF: 24, eF: 30, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_phone: { lean: 14, head: 22,  aN: 62, eN: 78, aF: 40, eF: 62, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_cheer: { lean: -6, head: -10, aN: 160, eN: 12, aF: 150, eF: 14, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_throw: { lean: -10, head: -8, aN: 140, eN: 20, aF: 30, eF: 40, tN: 90, kN: -90, tF: 90, kF: -90 },
  sit_slump: { lean: 30, head: 34,  aN: 12, eN: 20, aF: 8, eF: 16, tN: 90, kN: -90, tF: 90, kF: -90 },
};

function mixPose(a, b, t) {
  const out = {};
  for (const k of Object.keys(a)) out[k] = lerp(a[k], b[k], t);
  return out;
}

// A pose track is [{t, pose, dur}] sorted by time. Returns the eased pose at time `now`.
function poseAt(track, now) {
  let cur = POSES[track[0].pose];
  let prev = cur;
  for (const key of track) {
    const target = POSES[key.pose];
    if (now < key.t) break;
    const dur = key.dur || 0.45;
    const p = clamp((now - key.t) / dur, 0, 1);
    cur = mixPose(prev, target, easeInOut(p));
    if (p >= 1) prev = target; else break;
  }
  return cur;
}

const pt = (o, len, ang, f) => ({ x: o.x + Math.sin(ang * RAD) * len * f, y: o.y + Math.cos(ang * RAD) * len });

// Forward kinematics for Mia. Returns every joint in canvas space.
function solve(char, pose) {
  const s = char.scale, f = char.facing;
  const hip = { x: char.x, y: char.y };
  const up = (a, len) => ({ x: hip.x + Math.sin(a * RAD) * len * s * f, y: hip.y - Math.cos(a * RAD) * len * s });
  const neck = up(pose.lean, SIZE.torso);
  const headC = { x: neck.x + Math.sin((pose.lean + pose.head) * RAD) * (SIZE.head + 10) * s * f,
                  y: neck.y - Math.cos((pose.lean + pose.head) * RAD) * (SIZE.head + 10) * s };
  const shoulder = { x: neck.x - Math.sin(pose.lean * RAD) * 10 * s * f, y: neck.y + Math.cos(pose.lean * RAD) * 10 * s };
  const limb = (origin, l1, a1, l2, a2) => {
    const mid = pt(origin, l1 * s, a1, f);
    return [origin, mid, pt(mid, l2 * s, a1 + a2, f)];
  };
  return {
    hip, neck, headC, shoulder,
    armN: limb(shoulder, SIZE.upperArm, pose.aN, SIZE.foreArm, pose.eN),
    armF: limb(shoulder, SIZE.upperArm, pose.aF, SIZE.foreArm, pose.eF),
    legN: limb(hip, SIZE.thigh, pose.tN, SIZE.shin, pose.kN),
    legF: limb(hip, SIZE.thigh, pose.tF, SIZE.shin, pose.kF),
  };
}

function strokePath(ctx, pts, color, width) {
  ctx.strokeStyle = color; ctx.lineWidth = width; ctx.lineCap = 'round'; ctx.lineJoin = 'round';
  ctx.beginPath(); ctx.moveTo(pts[0].x, pts[0].y);
  for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i].x, pts[i].y);
  ctx.stroke();
}

// Draw Mia: ink-line stickman with scarf, hair tuft and expressive face. Same design in every scene.
function drawMia(ctx, char, pose, face, theme) {
  const J = solve(char, pose);
  const s = char.scale, f = char.facing, ink = theme.ink, w = 11 * s;
  strokePath(ctx, J.legF, '#2d3358', w);
  strokePath(ctx, J.armF, '#2d3358', w);
  strokePath(ctx, [J.hip, J.neck], ink, w);
  strokePath(ctx, J.legN, ink, w);
  // shoes
  for (const leg of [J.legF, J.legN]) {
    const foot = leg[2];
    strokePath(ctx, [foot, { x: foot.x + 26 * s * f, y: foot.y + 2 * s }], ink, w * 1.1);
  }
  // scarf wrap and tail
  const sc = theme.scarf;
  ctx.strokeStyle = sc; ctx.lineWidth = 15 * s; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(J.neck.x - 14 * s * f, J.neck.y + 6 * s); ctx.lineTo(J.neck.x + 14 * s * f, J.neck.y + 2 * s); ctx.stroke();
  const flutter = Math.sin(char.t * 5) * 6 * s;
  ctx.beginPath(); ctx.moveTo(J.neck.x - 10 * s * f, J.neck.y + 8 * s);
  ctx.quadraticCurveTo(J.neck.x - 44 * s * f, J.neck.y + 26 * s + flutter, J.neck.x - 66 * s * f, J.neck.y + 52 * s + flutter);
  ctx.stroke();
  strokePath(ctx, J.armN, ink, w);
  // head
  ctx.fillStyle = '#fff6ea'; ctx.strokeStyle = ink; ctx.lineWidth = 9 * s;
  ctx.beginPath(); ctx.arc(J.headC.x, J.headC.y, SIZE.head * s, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  // hair tuft: three strokes
  const hx = J.headC.x, hy = J.headC.y - SIZE.head * s;
  ctx.lineWidth = 7 * s; ctx.strokeStyle = ink;
  for (const [dx, dy] of [[-10, -22], [2, -28], [14, -20]]) {
    ctx.beginPath(); ctx.moveTo(hx + dx * 0.4 * s * f, hy + 2 * s); ctx.lineTo(hx + dx * s * f, hy + dy * s); ctx.stroke();
  }
  drawFace(ctx, J.headC, s, f, face, ink, pose.head);
  return J;
}

function drawFace(ctx, c, s, f, face, ink, tilt) {
  const ex = c.x + 14 * s * f, ey = c.y - 6 * s;
  const eye = (x, y, r) => {
    ctx.fillStyle = '#fff'; ctx.strokeStyle = ink; ctx.lineWidth = 3 * s;
    ctx.beginPath(); ctx.arc(x, y, r * s, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = ink; ctx.beginPath(); ctx.arc(x + (face.lookX || 0) * 3 * s * f, y + (face.lookY || 0) * 3 * s, r * 0.5 * s, 0, Math.PI * 2); ctx.fill();
  };
  if (face.eyes === 'closed') {
    ctx.strokeStyle = ink; ctx.lineWidth = 4 * s; ctx.lineCap = 'round';
    for (const x of [ex, ex - 24 * s * f]) { ctx.beginPath(); ctx.moveTo(x - 7 * s, ey); ctx.lineTo(x + 7 * s, ey); ctx.stroke(); }
  } else {
    eye(ex, ey, face.eyes === 'wide' ? 10 : 8); eye(ex - 24 * s * f, ey, face.eyes === 'wide' ? 10 : 8);
  }
  ctx.strokeStyle = ink; ctx.lineWidth = 4 * s; ctx.lineCap = 'round';
  const mx = c.x + 12 * s * f, my = c.y + 20 * s;
  ctx.beginPath();
  if (face.mouth === 'smile') { ctx.arc(mx, my - 6 * s, 11 * s, 0.15 * Math.PI, 0.85 * Math.PI); }
  else if (face.mouth === 'grin') { ctx.fillStyle = '#fff'; ctx.arc(mx, my - 5 * s, 13 * s, 0, Math.PI); ctx.closePath(); ctx.fill(); }
  else if (face.mouth === 'worry') { ctx.arc(mx, my + 8 * s, 10 * s, 1.15 * Math.PI, 1.85 * Math.PI); }
  else if (face.mouth === 'o') { ctx.arc(mx, my, 6 * s, 0, Math.PI * 2); }
  else { ctx.moveTo(mx - 9 * s, my); ctx.lineTo(mx + 9 * s, my); }
  ctx.stroke();
  if (face.brows) {
    const up = face.brows === 'worry' ? -1 : 1;
    ctx.lineWidth = 4 * s;
    for (const [x, d] of [[ex, 1], [ex - 24 * s * f, -1]]) {
      ctx.beginPath(); ctx.moveTo(x - 9 * s, ey - 16 * s + up * d * 4 * s * f); ctx.lineTo(x + 9 * s, ey - 16 * s - up * d * 4 * s * f); ctx.stroke();
    }
  }
  // cheeks
  ctx.fillStyle = 'rgba(255,120,120,0.35)';
  ctx.beginPath(); ctx.arc(c.x + 24 * s * f, c.y + 14 * s, 7 * s, 0, Math.PI * 2); ctx.fill();
}

// Bram, the brain companion: two-lobed body, face, tiny arms and legs. Same design in every scene.
function drawBram(ctx, b, theme) {
  const s = b.scale, x = b.x, y = b.y; // y = feet line
  const hop = b.hop || 0, sq = 1 + (b.squash || 0), t = b.t;
  const baseY = y - hop;
  const legSwing = Math.sin(t * 8) * (b.walk ? 10 : 2);
  ctx.strokeStyle = theme.ink; ctx.lineWidth = 9 * s; ctx.lineCap = 'round';
  ctx.beginPath(); ctx.moveTo(x - 20 * s, baseY - 50 * s); ctx.lineTo(x - 26 * s + legSwing, baseY); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x + 20 * s, baseY - 50 * s); ctx.lineTo(x + 26 * s - legSwing, baseY); ctx.stroke();
  ctx.lineWidth = 11 * s;
  ctx.beginPath(); ctx.moveTo(x - 26 * s + legSwing - 8 * s, baseY); ctx.lineTo(x - 26 * s + legSwing + 12 * s, baseY); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(x + 26 * s - legSwing - 12 * s, baseY); ctx.lineTo(x + 26 * s - legSwing + 8 * s, baseY); ctx.stroke();
  // arms
  const armA = b.armL ?? 40, armB = b.armR ?? 40;
  ctx.lineWidth = 9 * s;
  for (const [side, ang] of [[-1, armA], [1, armB]]) {
    const sx = x + side * 62 * s * sq, sy = baseY - 100 * s;
    const ex = sx + side * Math.cos(ang * RAD) * 44 * s, ey = sy - Math.sin(ang * RAD) * 44 * s;
    ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(ex, ey); ctx.stroke();
    b['hand' + (side < 0 ? 'L' : 'R')] = { x: ex, y: ey };
  }
  // body: two lobes
  ctx.save();
  ctx.translate(x, baseY - 110 * s); ctx.scale(sq, 1 / sq);
  ctx.fillStyle = theme.brain; ctx.strokeStyle = theme.ink; ctx.lineWidth = 8 * s;
  ctx.beginPath(); ctx.ellipse(-30 * s, -2 * s, 56 * s, 60 * s, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.beginPath(); ctx.ellipse(30 * s, -2 * s, 56 * s, 60 * s, 0, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
  ctx.fillStyle = theme.brain;
  ctx.beginPath(); ctx.ellipse(0, 0, 52 * s, 56 * s, 0, 0, Math.PI * 2); ctx.fill();
  ctx.strokeStyle = theme.brainDark; ctx.lineWidth = 5 * s;
  for (const [x1, y1, x2, y2] of [[-44, -40, -20, -30], [18, -44, 44, -30], [-52, 6, -34, -4], [38, 8, 56, -2], [-8, -52, -2, -34]]) {
    ctx.beginPath(); ctx.moveTo(x1 * s, y1 * s); ctx.quadraticCurveTo((x1 + x2) / 2 * s, (y1 - 10) * s, x2 * s, y2 * s); ctx.stroke();
  }
  // face
  const look = b.look || 0;
  for (const ex of [-20, 20]) {
    ctx.fillStyle = '#fff'; ctx.strokeStyle = theme.ink; ctx.lineWidth = 4 * s;
    ctx.beginPath(); ctx.arc(ex * s, 4 * s, 13 * s, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
    ctx.fillStyle = theme.ink;
    if (b.mood === 'love') {
      ctx.fillStyle = '#e8365d'; heart(ctx, ex * s, 4 * s, 9 * s);
    } else {
      ctx.beginPath(); ctx.arc((ex + look * 5) * s, 5 * s, 6 * s, 0, Math.PI * 2); ctx.fill();
    }
  }
  ctx.strokeStyle = theme.ink; ctx.lineWidth = 4.5 * s; ctx.beginPath();
  if (b.mood === 'worry') { ctx.arc(0, 38 * s, 10 * s, 1.15 * Math.PI, 1.85 * Math.PI); }
  else if (b.mood === 'sly') { ctx.moveTo(-14 * s, 30 * s); ctx.quadraticCurveTo(2 * s, 40 * s, 18 * s, 24 * s); }
  else { ctx.arc(0, 26 * s, 15 * s, 0.1 * Math.PI, 0.9 * Math.PI); }
  ctx.stroke();
  ctx.restore();
}

function heart(ctx, x, y, r) {
  ctx.beginPath();
  ctx.moveTo(x, y + r * 0.9);
  ctx.bezierCurveTo(x - r * 1.5, y - r * 0.2, x - r * 0.6, y - r * 1.1, x, y - r * 0.35);
  ctx.bezierCurveTo(x + r * 0.6, y - r * 1.1, x + r * 1.5, y - r * 0.2, x, y + r * 0.9);
  ctx.fill();
}

function star(ctx, x, y, r, rot) {
  ctx.beginPath();
  for (let i = 0; i < 10; i++) {
    const a = rot + (i * Math.PI) / 5, rr = i % 2 ? r * 0.45 : r;
    ctx.lineTo(x + Math.cos(a) * rr, y + Math.sin(a) * rr);
  }
  ctx.closePath(); ctx.fill();
}

function roundRect(ctx, x, y, w, h, r) {
  ctx.beginPath(); ctx.moveTo(x + r, y); ctx.arcTo(x + w, y, x + w, y + h, r); ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r); ctx.arcTo(x, y, x + w, y, r); ctx.closePath();
}

module.exports = { RAD, clamp, lerp, easeInOut, easeOutBack, easeOut, POSES, poseAt, solve, drawMia, drawBram, heart, star, roundRect, strokePath, SIZE };
