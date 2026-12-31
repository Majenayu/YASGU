#!/usr/bin/env node
'use strict';
// Usage: node render.js <storyboard.json> <out.mp4> <ffmpeg path> [--frames <dir> t1,t2,...]
// Draws the storyboard's scenes frame by frame with Node Canvas and pipes raw RGBA frames into ffmpeg.
// Captions and audio are added later by the shared compose stage, so both directors share them.
const fs = require('fs');
const path = require('path');
const { spawn } = require('child_process');
const { createCanvas } = require('@napi-rs/canvas');
const scenes = require('./scenes');

const [, , boardPath, outPath, ffmpeg, ...rest] = process.argv;
if (!boardPath || !outPath || !ffmpeg) {
  console.error('usage: node render.js <storyboard.json> <out.mp4> <ffmpeg> [--frames <dir> t1,t2,...]');
  process.exit(2);
}
const board = JSON.parse(fs.readFileSync(boardPath, 'utf8'));
if (board.version !== 1 && board.version !== 2) { console.error(`unsupported storyboard version ${board.version}`); process.exit(2); }
const { width: W, height: H, fps } = board.canvas;
const total = Math.round(board.duration * fps);
const canvas = createCanvas(W, H);
const ctx = canvas.getContext('2d');

const warned = new Set();

function sceneFor(T) {
  for (const sc of board.scenes) if (T >= sc.start && T < sc.end) return sc;
  return board.scenes[board.scenes.length - 1];
}

function drawFrame(T) {
  const sc = sceneFor(T);
  // An unknown template falls back to `reaction` so a bad Planner output never kills a job (plan.md 6.5).
  const fn = scenes[sc.stickman.template] || scenes.reaction;
  if (!scenes[sc.stickman.template] && !warned.has(sc.stickman.template)) { warned.add(sc.stickman.template); console.error(`unknown template ${sc.stickman.template}; using reaction`); }
  const cues = Object.fromEntries(sc.stickman.cues.map((c) => [c.id, c.t]));
  const S = {
    ctx, W, H, T, t: T - sc.start, start: sc.start, scene: sc,
    since: (id) => (id in cues && T >= cues[id] ? T - cues[id] : -1),
    cueT: (id) => cues[id],
  };
  ctx.save();
  ctx.clearRect(0, 0, W, H);
  const p = (T - sc.start) / (sc.end - sc.start);
  const zoom = 1 + 0.035 * p;                       // slow push-in, restarts every scene
  ctx.translate(W / 2, H / 2 - 120); ctx.scale(zoom, zoom); ctx.translate(-W / 2, -(H / 2 - 120));
  fn(S);
  ctx.restore();
  const fade = Math.max(0, 1 - S.t / 0.18);          // short white flash on scene cut
  if (fade > 0 && sc !== board.scenes[0]) { ctx.fillStyle = `rgba(255,255,255,${fade * 0.8})`; ctx.fillRect(0, 0, W, H); }
}

async function main() {
  const framesIdx = rest.indexOf('--frames');
  if (framesIdx >= 0) {
    const dir = rest[framesIdx + 1];
    fs.mkdirSync(dir, { recursive: true });
    for (const t of rest[framesIdx + 2].split(',').map(Number)) {
      drawFrame(t);
      fs.writeFileSync(path.join(dir, `t${t.toFixed(2)}.png`), canvas.toBuffer('image/png'));
    }
    return;
  }
  // --range a,b renders only [a, b) seconds (used for a stickman card inside the realistic director)
  const rangeIdx = rest.indexOf('--range');
  const [r0, r1] = rangeIdx >= 0 ? rest[rangeIdx + 1].split(',').map(Number) : [0, board.duration];
  const first = Math.round(r0 * fps), last = Math.min(total, Math.round(r1 * fps));
  fs.mkdirSync(path.dirname(outPath), { recursive: true });
  const ff = spawn(ffmpeg, ['-hide_banner', '-loglevel', 'error', '-y', '-f', 'rawvideo', '-pix_fmt', 'rgba', '-s', `${W}x${H}`,
    '-r', String(fps), '-i', '-', '-an', '-c:v', 'libx264', '-preset', 'medium', '-crf', '16', '-pix_fmt', 'yuv420p', outPath],
    { stdio: ['pipe', 'inherit', 'inherit'] });
  const done = new Promise((res, rej) => { ff.on('close', (c) => (c === 0 ? res() : rej(new Error(`ffmpeg exited ${c}`)))); ff.on('error', rej); });
  ff.stdin.on('error', () => {});
  for (let i = first; i < last; i++) {
    drawFrame(i / fps);
    const ok = ff.stdin.write(canvas.data());
    if (!ok) await new Promise((r) => ff.stdin.once('drain', r));
  }
  ff.stdin.end();
  await done;
}

main().catch((e) => { console.error(e.stack || e); process.exit(1); });
