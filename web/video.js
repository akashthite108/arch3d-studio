// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.

// Presentation video of the 3D view: a smooth camera move around the floor or the tower, rendered frame by
// frame (never drops frames, whatever the computer's speed) and encoded to MP4 (H.264) in the browser.
// Falls back to WebM recording where the browser has no video encoder.

import { Muxer, ArrayBufferTarget } from './vendor/mp4-muxer/mp4-muxer.mjs';

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);   // ease-in-out cubic
const lerp = (a, b, t) => a + (b - a) * t;

// Camera paths. box = {cx, cy, cz, sx, sy, sz} of the subject; returns pose at t in [0,1].
export const PATHS = {
  orbit: {
    label: 'Orbit 360°',
    pose(t, b, fit) {
      const a = 0.6 + t * Math.PI * 2;
      const r = fit * 1.0, h = b.cy + fit * 0.55;
      return { pos: [b.cx + Math.cos(a) * r, h, b.cz + Math.sin(a) * r], look: [b.cx, b.cy, b.cz] };
    },
  },
  showcase: {
    label: 'Showcase — orbit, then top view',
    pose(t, b, fit) {
      if (t < 0.7) {                                          // 3/4 turn, slowly coming closer
        const u = ease(t / 0.7), a = 0.6 + u * Math.PI * 1.5;
        const r = fit * lerp(1.15, 0.9, u), h = b.cy + fit * lerp(0.6, 0.5, u);
        return { pos: [b.cx + Math.cos(a) * r, h, b.cz + Math.sin(a) * r], look: [b.cx, b.cy, b.cz] };
      }
      const u = ease((t - 0.7) / 0.3), a = 0.6 + Math.PI * 1.5;  // rise to a top-down view
      const r = fit * lerp(0.9, 0.02, u), h = b.cy + fit * lerp(0.5, 1.35, u);
      return { pos: [b.cx + Math.cos(a) * r, h, b.cz + Math.sin(a) * r], look: [b.cx, b.cy, b.cz] };
    },
  },
  flyup: {
    label: 'Fly-up — street level to roof (tower)',
    pose(t, b, fit) {
      const u = ease(t), a = 0.9 + u * Math.PI * 1.1;
      const bottom = b.cy - b.sy / 2, top = b.cy + b.sy / 2;
      const r = fit * lerp(0.75, 1.05, u);
      const h = lerp(bottom + 2, top + fit * 0.35, u);
      const lookY = lerp(bottom + b.sy * 0.35, b.cy, u);
      return { pos: [b.cx + Math.cos(a) * r, h, b.cz + Math.sin(a) * r], look: [b.cx, lookY, b.cz] };
    },
  },
};

function pickCodec(w, h) {
  const big = w * h > 1920 * 1088;
  return big ? ['avc1.640033', 'avc1.640034', 'avc1.4d0033'] : ['avc1.640028', 'avc1.4d0028', 'avc1.42e028', 'avc1.640033'];
}

export async function recordVideo({ THREE, renderer, scene, camera, box, path = 'showcase', seconds = 15, fps = 30,
                                    width = 1920, height = 1080, title = '', subtitle = '', onProgress = () => {} }) {
  const W = width - (width % 2), H = height - (height % 2);
  const P = PATHS[path] || PATHS.showcase;
  const frames = Math.max(2, Math.round(seconds * fps));

  // ---- save state ----
  const prev = {
    size: renderer.getSize(new THREE.Vector2()), pr: renderer.getPixelRatio(),
    pos: camera.position.clone(), quat: camera.quaternion.clone(), aspect: camera.aspect,
  };
  // field-of-view fit distance for the subject (bounding sphere)
  const radius = 0.5 * Math.sqrt(box.sx * box.sx + box.sy * box.sy + box.sz * box.sz);
  const vfov = THREE.MathUtils.degToRad(camera.fov);
  const hfov = 2 * Math.atan(Math.tan(vfov / 2) * (W / H));
  const fit = radius / Math.sin(Math.min(vfov, hfov) / 2) * 0.62;

  // compositing canvas: 3D frame + title + fades
  const comp = document.createElement('canvas');
  comp.width = W; comp.height = H;
  const ctx = comp.getContext('2d');
  const drawOverlay = (t) => {
    if (title) {
      const a = Math.min(1, t / 0.08) * Math.min(1, (1 - t) / 0.08);
      const fs = Math.round(H * 0.042), pad = Math.round(H * 0.045);
      ctx.save();
      ctx.globalAlpha = 0.9 * a;
      const g = ctx.createLinearGradient(0, H * 0.72, 0, H);
      g.addColorStop(0, 'rgba(15,23,42,0)'); g.addColorStop(1, 'rgba(15,23,42,0.75)');
      ctx.fillStyle = g; ctx.fillRect(0, H * 0.72, W, H * 0.28);
      ctx.globalAlpha = a;
      ctx.fillStyle = '#ffffff';
      ctx.font = `bold ${fs}px Arial, sans-serif`;
      ctx.fillText(title, pad, H - pad - (subtitle ? fs * 0.95 : 0));
      if (subtitle) {
        ctx.font = `${Math.round(fs * 0.58)}px Arial, sans-serif`;
        ctx.fillStyle = '#cbd5e1';
        ctx.fillText(subtitle, pad, H - pad);
      }
      ctx.restore();
    }
    const fade = Math.max(0, 1 - t / 0.04, 1 - (1 - t) / 0.04);   // short fade from / to black
    if (fade > 0) { ctx.fillStyle = `rgba(0,0,0,${Math.min(1, fade)})`; ctx.fillRect(0, 0, W, H); }
  };

  const renderFrame = (i) => {
    const t = i / (frames - 1);
    const { pos, look } = P.pose(t, box, fit);
    camera.position.set(pos[0], pos[1], pos[2]);
    camera.lookAt(look[0], look[1], look[2]);
    renderer.render(scene, camera);
    ctx.drawImage(renderer.domElement, 0, 0, W, H);
    drawOverlay(t);
    return t;
  };

  renderer.setPixelRatio(1);
  renderer.setSize(W, H, false);
  camera.aspect = W / H; camera.updateProjectionMatrix();

  try {
    if (typeof VideoEncoder !== 'undefined') {
      let codec = null;
      for (const c of pickCodec(W, H)) {
        const ok = await VideoEncoder.isConfigSupported({ codec: c, width: W, height: H, bitrate: 8e6, framerate: fps }).catch(() => ({}));
        if (ok && ok.supported) { codec = c; break; }
      }
      if (codec) {
        const target = new ArrayBufferTarget();
        const muxer = new Muxer({ target, video: { codec: 'avc', width: W, height: H, frameRate: fps }, fastStart: 'in-memory' });
        let failure = null;
        const enc = new VideoEncoder({ output: (chunk, meta) => muxer.addVideoChunk(chunk, meta), error: (e) => { failure = e; } });
        const bitrate = Math.round(W * H * fps * 0.18);       // ≈ 11 Mbps at 1080p30, 45 Mbps at 4K30
        enc.configure({ codec, width: W, height: H, bitrate, framerate: fps, latencyMode: 'quality' });
        for (let i = 0; i < frames; i++) {
          if (failure) throw failure;
          renderFrame(i);
          const vf = new VideoFrame(comp, { timestamp: Math.round((i * 1e6) / fps), duration: Math.round(1e6 / fps) });
          enc.encode(vf, { keyFrame: i % (fps * 2) === 0 });
          vf.close();
          while (enc.encodeQueueSize > 4) await new Promise((r) => setTimeout(r, 10));   // keep memory low (4K)
          onProgress((i + 1) / frames);
          if (i % 3 === 0) await new Promise((r) => setTimeout(r, 0));
        }
        onProgress(1, 'finishing');
        await enc.flush();
        if (failure) throw failure;
        muxer.finalize();
        return { blob: new Blob([target.buffer], { type: 'video/mp4' }), ext: 'mp4', width: W, height: H, seconds: frames / fps };
      }
    }
    // ---- fallback: MediaRecorder (WebM), frames pushed one by one ----
    const stream = comp.captureStream(0);
    const track = stream.getVideoTracks()[0];
    const mime = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'].find((m) => MediaRecorder.isTypeSupported(m));
    if (!mime) throw new Error('This browser cannot make videos — use Google Chrome or Edge.');
    const rec = new MediaRecorder(stream, { mimeType: mime, videoBitsPerSecond: Math.round(W * H * fps * 0.15) });
    const parts = [];
    rec.ondataavailable = (e) => e.data.size && parts.push(e.data);
    const done = new Promise((r) => { rec.onstop = r; });
    rec.start();
    for (let i = 0; i < frames; i++) {
      renderFrame(i);
      track.requestFrame && track.requestFrame();
      onProgress((i + 1) / frames);
      await new Promise((r) => setTimeout(r, 1000 / fps));
    }
    rec.stop(); await done;
    return { blob: new Blob(parts, { type: 'video/webm' }), ext: 'webm', width: W, height: H, seconds: frames / fps };
  } finally {
    renderer.setPixelRatio(prev.pr);
    renderer.setSize(prev.size.x, prev.size.y);
    camera.aspect = prev.aspect; camera.updateProjectionMatrix();
    camera.position.copy(prev.pos); camera.quaternion.copy(prev.quat);
  }
}
