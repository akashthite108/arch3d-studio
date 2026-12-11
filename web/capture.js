// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.

// High-resolution capture of the current 3D view.
// The picture is rendered in tiles (camera view offsets), so it can be far larger than the screen or the
// GPU's own size limit (e.g. 8K), with sharper shadows while capturing. Exactly the current camera view.

export async function captureHD({ THREE, renderer, scene, camera, sunLight, ground, width, transparent = false,
                                  hideGround = false, shadowRes = 8192, onProgress = () => {} }) {
  const gl = renderer.getContext();
  const aspect = camera.aspect || 16 / 9;
  const W = Math.max(256, Math.round(width));
  const H = Math.max(256, Math.round(W / aspect));
  const maxRb = Math.min(gl.getParameter(gl.MAX_RENDERBUFFER_SIZE) || 4096, gl.getParameter(gl.MAX_VIEWPORT_DIMS)?.[0] || 4096);
  const tile = Math.min(2048, maxRb);

  // ---- save state ----
  const prev = {
    size: renderer.getSize(new THREE.Vector2()),
    pr: renderer.getPixelRatio(),
    bg: scene.background,
    clearColor: renderer.getClearColor(new THREE.Color()),
    clearAlpha: renderer.getClearAlpha(),
    groundVisible: ground ? ground.visible : true,
    shadow: sunLight ? sunLight.shadow.mapSize.clone() : null,
  };
  const maxTex = renderer.capabilities.maxTextureSize || 4096;
  const setShadow = (n) => {
    if (!sunLight) return;
    sunLight.shadow.mapSize.set(n, n);
    if (sunLight.shadow.map) { sunLight.shadow.map.dispose(); sunLight.shadow.map = null; }
  };

  const out = document.createElement('canvas');
  out.width = W; out.height = H;
  const octx = out.getContext('2d');
  if (!octx) throw new Error('This browser cannot hold a picture that large — choose a smaller size.');

  try {
    setShadow(Math.min(shadowRes, maxTex));
    if (transparent) { scene.background = null; renderer.setClearColor(0x000000, 0); }
    if (hideGround && ground) ground.visible = false;
    renderer.setPixelRatio(1);

    const tilesX = Math.ceil(W / tile), tilesY = Math.ceil(H / tile);
    const total = tilesX * tilesY;
    let done = 0;
    for (let ty = 0; ty < tilesY; ty++) {
      for (let tx = 0; tx < tilesX; tx++) {
        const x = tx * tile, y = ty * tile;
        const tw = Math.min(tile, W - x), th = Math.min(tile, H - y);
        renderer.setSize(tw, th, false);
        camera.setViewOffset(W, H, x, y, tw, th);
        renderer.render(scene, camera);
        const px = new Uint8Array(tw * th * 4);
        gl.readPixels(0, 0, tw, th, gl.RGBA, gl.UNSIGNED_BYTE, px);
        if (transparent) {                          // canvas pixels are premultiplied; PNG needs straight alpha
          for (let i = 0; i < px.length; i += 4) {
            const a = px[i + 3];
            if (a && a < 255) { px[i] = Math.min(255, px[i] * 255 / a); px[i + 1] = Math.min(255, px[i + 1] * 255 / a); px[i + 2] = Math.min(255, px[i + 2] * 255 / a); }
          }
        }
        const img = octx.createImageData(tw, th);
        const row = tw * 4;
        for (let r = 0; r < th; r++) {            // WebGL rows are bottom-up
          img.data.set(px.subarray((th - 1 - r) * row, (th - r) * row), r * row);
        }
        octx.putImageData(img, x, y);
        done++;
        onProgress(done / total);
        await new Promise((res) => setTimeout(res, 0));   // keep the page responsive between tiles
      }
    }
  } finally {
    // ---- restore ----
    camera.clearViewOffset();
    camera.aspect = aspect; camera.updateProjectionMatrix();
    scene.background = prev.bg;
    renderer.setClearColor(prev.clearColor, prev.clearAlpha);
    if (ground) ground.visible = prev.groundVisible;
    if (prev.shadow) setShadow(prev.shadow.x);
    renderer.setPixelRatio(prev.pr);
    renderer.setSize(prev.size.x, prev.size.y);
  }

  const blob = await new Promise((res, rej) => out.toBlob((b) => (b ? res(b) : rej(new Error('Could not encode the picture.'))), 'image/png'));
  return { blob, width: W, height: H };
}
