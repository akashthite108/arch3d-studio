// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
// First-person walkthrough: desktop (pointer lock + WASD) and phone (touch joystick + drag to look).
// ---------------- First-person walkthrough (shared by studio + client page) ----------------
export function createWalkthrough(o) {
  const { THREE, PointerLockControls, camera, renderer, orbit } = o;   // o.scene: where the ceiling / lights go
  const plc = new PointerLockControls(camera, renderer.domElement);
  const keys = {};
  const EYE = 1.6, SPEED = 1.6, RUN = 3.6, RADIUS = 0.28;
  const ray = new THREE.Raycaster();
  let active = false, saved = null, walls = [], glass = [], labelsWereVisible = true;
  // Phones / tablets: no pointer lock -> on-screen joystick (left) + drag anywhere else to look.
  const touchMode = () => window.matchMedia('(pointer: coarse)').matches || !('pointerLockElement' in document);
  let touch = false, yaw = 0, pitch = 0, joy = { x: 0, y: 0, id: null, cx: 0, cy: 0 }, look = { id: null, x: 0, y: 0 };

  const hud = document.createElement('div');
  hud.style.cssText = 'position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:rgba(15,23,42,.88);color:#fff;padding:8px 14px;border-radius:8px;font:13px "Segoe UI",sans-serif;z-index:40;display:none;pointer-events:none;white-space:nowrap';
  const DESK_HUD = '<b>Walkthrough</b> &nbsp;W A S D / arrows: move &middot; mouse: look &middot; Shift: run &middot; C: ceiling &middot; L: lights &middot; Esc: exit';
  hud.innerHTML = DESK_HUD;
  const dot = document.createElement('div');
  dot.style.cssText = 'position:fixed;left:50%;top:50%;width:6px;height:6px;margin:-3px 0 0 -3px;border-radius:50%;background:rgba(255,255,255,.85);box-shadow:0 0 2px #000;z-index:40;display:none;pointer-events:none';
  document.body.appendChild(hud); document.body.appendChild(dot);
  const pad = document.createElement('div');
  pad.style.cssText = 'position:fixed;left:22px;bottom:calc(26px + env(safe-area-inset-bottom));width:120px;height:120px;border-radius:50%;background:rgba(15,23,42,.35);border:2px solid rgba(255,255,255,.55);z-index:41;display:none;touch-action:none';
  const knob = document.createElement('div');
  knob.style.cssText = 'position:absolute;left:38px;top:38px;width:44px;height:44px;border-radius:50%;background:rgba(255,255,255,.85)';
  pad.appendChild(knob);
  const exitBtn = document.createElement('button');
  exitBtn.textContent = 'Exit walk';
  exitBtn.style.cssText = 'position:fixed;right:16px;bottom:calc(26px + env(safe-area-inset-bottom));z-index:42;display:none;width:auto;padding:10px 16px;border-radius:8px;border:none;background:#dc2626;color:#fff;font-weight:700;font-size:14px';
  document.body.appendChild(pad); document.body.appendChild(exitBtn);
  // Ceiling + room lights (walkthrough only): C / L keys, or the buttons on phones.
  const tools = document.createElement('div');
  tools.style.cssText = 'position:fixed;right:16px;bottom:calc(80px + env(safe-area-inset-bottom));z-index:42;display:none;flex-direction:column;gap:8px';
  const mkBtn = (t) => { const b = document.createElement('button'); b.textContent = t; b.style.cssText = 'width:auto;padding:9px 14px;border-radius:8px;border:none;background:rgba(15,23,42,.85);color:#fff;font-weight:600;font-size:13px'; tools.appendChild(b); return b; };
  const ceilBtn = mkBtn('Ceiling: ON'), lightBtn = mkBtn('Lights: ON');
  document.body.appendChild(tools);
  let indoor = null, wantCeil = o.ceiling !== false, wantLights = o.ceiling !== false, lightClock = 0;
  const POOL = 6;
  function buildIndoor() {
    const m = o.getModel(); if (!m) return null;
    m.updateMatrixWorld(true);
    let H = 0; const floors = [];
    m.traverse((c) => {
      if (!c.isMesh) return;
      const tag = (c.name + ' ' + (c.parent ? c.parent.name : '')).toLowerCase();
      if (tag.includes('walls_plaster')) { c.geometry.computeBoundingBox(); const b = c.geometry.boundingBox.clone().applyMatrix4(c.matrixWorld); H = Math.max(H, b.max.y); }
      else if (tag.includes('floor_')) floors.push(c);
    });
    if (!H || !floors.length) return null;
    const g = new THREE.Group(); g.name = 'Walk_Indoor';
    const ceilMat = new THREE.MeshStandardMaterial({ color: 0xf7f5f0, roughness: 0.95, side: THREE.DoubleSide });
    const ceil = new THREE.Group(); g.add(ceil);
    for (const f of floors) {
      const geo = f.geometry.clone().applyMatrix4(f.matrixWorld); geo.computeBoundingBox();
      geo.translate(0, H - geo.boundingBox.min.y + 0.001, 0);
      const me = new THREE.Mesh(geo, ceilMat); me.castShadow = false; me.receiveShadow = false; ceil.add(me);
    }
    const fixMat = new THREE.MeshStandardMaterial({ color: 0xffffff, emissive: 0xfff1d0, emissiveIntensity: 1.6 });
    const fixGeo = new THREE.CylinderGeometry(0.17, 0.17, 0.03, 20);
    const fixtures = [];
    for (const l of (o.getLabels() || [])) {
      if (insideWall(l.x, -l.y)) continue;
      const me = new THREE.Mesh(fixGeo, fixMat); me.position.set(l.x, H - 0.016, -l.y); g.add(me); fixtures.push(me);
    }
    const lights = new THREE.Group(); g.add(lights);
    for (let i = 0; i < POOL; i++) { const L = new THREE.PointLight(0xffe7c2, 5, 9, 2); L.castShadow = false; L.visible = false; lights.add(L); }
    const amb = new THREE.AmbientLight(0xfff4e0, 0.35); lights.add(amb);
    return { g, ceil, fixtures, lights, amb, H, fixMat };
  }
  function applyIndoor() {
    if (!indoor) return;
    indoor.ceil.visible = wantCeil;
    indoor.lights.visible = wantLights;
    indoor.fixMat.emissiveIntensity = wantLights ? 1.6 : 0.0;
    ceilBtn.textContent = 'Ceiling: ' + (wantCeil ? 'ON' : 'OFF');
    lightBtn.textContent = 'Lights: ' + (wantLights ? 'ON' : 'OFF');
    updateLights(true);
  }
  function updateLights(force) {
    if (!indoor || !wantLights) return;
    const P = camera.position;
    const near = indoor.fixtures.map((f) => [f.position.distanceToSquared(P), f]).sort((a, b) => a[0] - b[0]).slice(0, POOL);
    indoor.lights.children.forEach((L, i) => {
      if (!L.isPointLight) return;
      const n = near[i]; L.visible = !!n;
      if (n) L.position.set(n[1].position.x, indoor.H - 0.25, n[1].position.z);
    });
  }
  function enterIndoor() {
    if (o.ceiling === false) return;
    if (!indoor) indoor = buildIndoor();
    if (!indoor) return;
    (o.scene || o.getModel().parent).add(indoor.g);
    tools.style.display = touch ? 'flex' : 'none';
    applyIndoor();
  }
  function leaveIndoor() {
    tools.style.display = 'none';
    if (indoor && indoor.g.parent) indoor.g.parent.remove(indoor.g);
    indoor = null;                    // rebuilt next time (the model may have changed)
  }
  ceilBtn.onclick = () => { wantCeil = !wantCeil; applyIndoor(); };
  lightBtn.onclick = () => { wantLights = !wantLights; applyIndoor(); };
  const canvas = renderer.domElement;
  pad.addEventListener('touchstart', (e) => { const t = e.changedTouches[0]; const r = pad.getBoundingClientRect(); joy.id = t.identifier; joy.cx = r.left + r.width / 2; joy.cy = r.top + r.height / 2; e.preventDefault(); }, { passive: false });
  window.addEventListener('touchmove', (e) => {
    if (!touch) return;
    for (const t of e.changedTouches) {
      if (t.identifier === joy.id) {
        let dx = t.clientX - joy.cx, dy = t.clientY - joy.cy; const m = Math.hypot(dx, dy), R = 50;
        if (m > R) { dx *= R / m; dy *= R / m; }
        joy.x = dx / R; joy.y = dy / R; knob.style.left = (38 + dx) + 'px'; knob.style.top = (38 + dy) + 'px';
      } else if (t.identifier === look.id) {
        yaw -= (t.clientX - look.x) * 0.005; pitch -= (t.clientY - look.y) * 0.005;
        pitch = Math.max(-1.2, Math.min(1.2, pitch)); look.x = t.clientX; look.y = t.clientY;
      }
    }
    e.preventDefault();
  }, { passive: false });
  canvas.addEventListener('touchstart', (e) => { if (!touch) return; const t = e.changedTouches[0]; if (look.id === null) { look.id = t.identifier; look.x = t.clientX; look.y = t.clientY; } e.preventDefault(); }, { passive: false });
  window.addEventListener('touchend', (e) => {
    for (const t of e.changedTouches) {
      if (t.identifier === joy.id) { joy.id = null; joy.x = 0; joy.y = 0; knob.style.left = '38px'; knob.style.top = '38px'; }
      if (t.identifier === look.id) look.id = null;
    }
  });
  exitBtn.onclick = () => stopTouch();

  window.addEventListener('keydown', (e) => {
    keys[e.code] = true;
    if (active && e.code === 'KeyC') { wantCeil = !wantCeil; applyIndoor(); }
    if (active && e.code === 'KeyL') { wantLights = !wantLights; applyIndoor(); }
  });
  window.addEventListener('keyup', (e) => { keys[e.code] = false; });

  function collectWalls() {
    walls = []; glass = [];
    const m = o.getModel(); if (!m) return;
    m.updateMatrixWorld(true);
    m.traverse((c) => {
      if (!c.isMesh) return;
      const tag = (c.name + ' ' + (c.parent ? c.parent.name : '')).toLowerCase();
      if (tag.includes('walls_plaster')) walls.push(c);   // doors & glass are walk-through
      else if (tag.includes('window_glass') || tag.includes('window_frames')) glass.push(c);
    });
    const inter = o.getInteriors ? o.getInteriors() : null;   // furniture blocks you too (rugs are too low to hit)
    if (inter && inter.visible) inter.traverse((c) => { if (c.isMesh && c.material && !c.material.transparent) walls.push(c); });
  }
  function insideWall(x, z) {
    ray.set(new THREE.Vector3(x, 20, z), new THREE.Vector3(0, -1, 0)); ray.far = 40;
    return ray.intersectObjects(walls, false).some((h) => h.point.y > 1.0);
  }
  function startPoint() {
    const L = o.getLabels() || [];
    for (const k of ['LIVING', 'LOBBY', 'DINING', 'BEDROOM', 'KITCHEN', 'HALL']) {
      for (const l of L) {
        if (String(l.name || '').toUpperCase().includes(k) && !insideWall(l.x, -l.y)) return new THREE.Vector3(l.x, EYE, -l.y);
      }
    }
    return new THREE.Vector3(0, EYE, 0);
  }
  function blocked(px, pz, dx, dz, dist) {
    const d = new THREE.Vector3(dx, 0, dz).normalize();
    for (const h of [0.45, 1.3]) {               // knee + chest: window sills stop you, lintels don't
      ray.set(new THREE.Vector3(px, h, pz), d); ray.far = dist + RADIUS;
      if (ray.intersectObjects(walls, false).length) return true;
    }
    return false;
  }

  plc.addEventListener('lock', () => {
    active = true; hud.style.display = 'block'; dot.style.display = 'block';
    if (o.labelGroup) { labelsWereVisible = o.labelGroup.visible; o.labelGroup.visible = false; }
  });
  plc.addEventListener('unlock', () => {
    active = false; hud.style.display = 'none'; dot.style.display = 'none';
    leaveIndoor();
    if (o.labelGroup) o.labelGroup.visible = labelsWereVisible;
    if (saved) { camera.position.copy(saved.pos); camera.fov = saved.fov; camera.updateProjectionMatrix(); orbit.target.copy(saved.target); }
    orbit.enabled = true; orbit.update();
    if (o.onExit) o.onExit();
  });

  function start() {
    if (!o.getModel()) { alert('Render a 3D model first.'); return; }
    collectWalls();
    saved = { pos: camera.position.clone(), target: orbit.target.clone(), fov: camera.fov };
    const p = startPoint();
    camera.position.copy(p); camera.fov = 70; camera.updateProjectionMatrix();
    let best = 0, bestA = 0;                    // face the longest open view, not the nearest wall
    for (let k = 0; k < 16; k++) {
      const a = (k / 16) * Math.PI * 2, d = new THREE.Vector3(Math.cos(a), 0, Math.sin(a));
      ray.set(new THREE.Vector3(p.x, 1.2, p.z), d); ray.far = 30;
      const h = ray.intersectObjects(walls.concat(glass), false)[0]; const dist = h ? h.distance : 30;
      if (dist > best) { best = dist; bestA = a; }
    }
    camera.lookAt(p.x + Math.cos(bestA), EYE, p.z + Math.sin(bestA));
    orbit.enabled = false;
    if (touchMode()) { startTouch(); enterIndoor(); return; }
    enterIndoor();
    plc.lock();
  }

  function startTouch() {
    touch = true; active = true;
    const e = new THREE.Euler().setFromQuaternion(camera.quaternion, 'YXZ'); yaw = e.y; pitch = e.x;
    pad.style.display = 'block'; exitBtn.style.display = 'block';
    hud.innerHTML = '<b>Walkthrough</b> &nbsp;left pad: move &middot; drag: look';
    hud.style.display = 'block';
    if (o.labelGroup) { labelsWereVisible = o.labelGroup.visible; o.labelGroup.visible = false; }
    setTimeout(() => { hud.style.display = 'none'; }, 3500);
  }
  function stopTouch() {
    touch = false; active = false;
    pad.style.display = 'none'; exitBtn.style.display = 'none'; hud.style.display = 'none';
    hud.innerHTML = DESK_HUD;
    leaveIndoor();
    if (o.labelGroup) o.labelGroup.visible = labelsWereVisible;
    if (saved) { camera.position.copy(saved.pos); camera.fov = saved.fov; camera.updateProjectionMatrix(); orbit.target.copy(saved.target); }
    orbit.enabled = true; orbit.update();
    if (o.onExit) o.onExit();
  }

  function update(dt) {
    if (!active) return;
    let f = (keys.KeyW || keys.ArrowUp ? 1 : 0) - (keys.KeyS || keys.ArrowDown ? 1 : 0);
    let r = (keys.KeyD || keys.ArrowRight ? 1 : 0) - (keys.KeyA || keys.ArrowLeft ? 1 : 0);
    if (touch) {
      camera.quaternion.setFromEuler(new THREE.Euler(pitch, yaw, 0, 'YXZ'));
      if (Math.hypot(joy.x, joy.y) > 0.15) { f = -joy.y; r = joy.x; }
    }
    if (f || r) {
      const fwd = new THREE.Vector3(); camera.getWorldDirection(fwd); fwd.y = 0; fwd.normalize();
      const right = new THREE.Vector3().crossVectors(fwd, new THREE.Vector3(0, 1, 0)).normalize();
      const mv = fwd.multiplyScalar(f).add(right.multiplyScalar(r));
      if (mv.length() > 1) mv.normalize();
      mv.multiplyScalar(((keys.ShiftLeft || keys.ShiftRight) ? RUN : SPEED) * dt);
      const P = camera.position;
      if (Math.abs(mv.x) > 1e-6 && !blocked(P.x, P.z, Math.sign(mv.x), 0, Math.abs(mv.x))) P.x += mv.x;   // slide along walls
      if (Math.abs(mv.z) > 1e-6 && !blocked(P.x, P.z, 0, Math.sign(mv.z), Math.abs(mv.z))) P.z += mv.z;
    }
    camera.position.y = EYE;
    lightClock += dt;
    if (lightClock > 0.4) { lightClock = 0; updateLights(); }
  }
  return { start, update, active: () => active };
}
