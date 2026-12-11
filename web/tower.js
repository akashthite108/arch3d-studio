// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.

// Tower view: stacks the building's parts in 3D — parking / podium levels, every floor plan at its floor
// number (each floor is the rendered 3D model of that plan), a roof slab, and terrace / amenity floors.

function loadGLB(loader, url) {
  return new Promise((res, rej) => loader.load(url, (g) => res(g.scene), undefined, rej));
}

export async function buildTower({ THREE, loader, layout, applyMaterials, fallback, makeTag, onProgress = () => {} }) {
  const group = new THREE.Group();
  group.name = 'Tower';
  const tags = new THREE.Group();
  tags.name = 'TowerTags';

  // ---- load each plan part's model once ----
  const models = {};
  const planParts = [...new Set(layout.levels.filter((l) => l.type === 'plan').map((l) => l.part))];
  let i = 0;
  for (const pid of planParts) {
    const lv = layout.levels.find((l) => l.part === pid);
    if (lv.model) {
      try {
        const m = await loadGLB(loader, `/building/model/${pid}.glb?t=${Date.now()}`);
        m.rotation.x = -Math.PI / 2;
        applyMaterials(m);
        models[pid] = m;
      } catch (e) { /* use the stand-in below */ }
    }
    onProgress(++i / Math.max(planParts.length, 1));
  }
  const firstModel = Object.values(models)[0] || fallback || null;
  if (!firstModel) throw new Error('No floor model available — render a floor plan, then add it in the Building tab.');
  const missing = planParts.filter((p) => !models[p]);

  // reference footprint (from the first floor model)
  firstModel.updateMatrixWorld(true);
  const refBox = new THREE.Box3().setFromObject(firstModel);
  const refSize = refBox.getSize(new THREE.Vector3());
  const refCenter = refBox.getCenter(new THREE.Vector3());
  const aspect = refSize.x / Math.max(refSize.z, 0.1);

  const concrete = new THREE.MeshStandardMaterial({ color: 0xb8bcc2, roughness: 0.9 });
  const darkConcrete = new THREE.MeshStandardMaterial({ color: 0x6b7280, roughness: 0.95 });
  const glassDark = new THREE.MeshStandardMaterial({ color: 0x1f2937, roughness: 0.6, transparent: true, opacity: 0.55 });
  const parapetMat = new THREE.MeshStandardMaterial({ color: 0xe5e7eb, roughness: 0.85 });
  const roomMat = new THREE.MeshStandardMaterial({ color: 0xf1f5f9, roughness: 0.8 });

  const rectFor = (area) => {
    const a = Math.max(area || refSize.x * refSize.z, 1);
    const w = Math.sqrt(a * aspect), d = a / w;
    return { w, d };
  };
  const box = (w, h, d, mat, x, y, z) => {
    const m = new THREE.Mesh(new THREE.BoxGeometry(w, h, d), mat);
    m.position.set(x, y + h / 2, z); m.castShadow = true; m.receiveShadow = true;
    return m;
  };
  // roof / deck slab using the floor meshes of a model, so it follows the real outline
  const slabFrom = (model, y, mat) => {
    const slab = new THREE.Group();
    model.traverse((c) => {
      if (!c.isMesh) return;
      const tag = (c.name + ' ' + (c.parent ? c.parent.name : '')).toLowerCase();
      if (tag.includes('floor_')) {
        const m = new THREE.Mesh(c.geometry, mat);
        c.updateMatrixWorld(true);
        m.applyMatrix4(c.matrixWorld);
        m.castShadow = true; m.receiveShadow = true;
        slab.add(m);
      }
    });
    slab.position.y = y;
    return slab;
  };

  let lastPlanModel = null, lastPlanTop = 0, runStart = null;
  const lv = layout.levels;
  for (let k = 0; k < lv.length; k++) {
    const L = lv[k];
    if (L.type === 'parking') {
      const { w, d } = rectFor(L.area);
      const slabT = 0.25;
      group.add(box(w, slabT, d, concrete, refCenter.x, L.y, refCenter.z));
      group.add(box(w * 0.985, L.height - slabT, d * 0.985, glassDark, refCenter.x, L.y + slabT, refCenter.z));
      // columns around the edge
      const nx = Math.max(2, Math.round(w / 8)), nz = Math.max(2, Math.round(d / 8));
      for (let a = 0; a <= nx; a++) for (const zz of [-d / 2, d / 2]) {
        group.add(box(0.6, L.height - slabT, 0.6, darkConcrete, refCenter.x - w / 2 + (a * w) / nx, L.y + slabT, refCenter.z + zz * 0.97));
      }
      for (let a = 1; a < nz; a++) for (const xx of [-w / 2, w / 2]) {
        group.add(box(0.6, L.height - slabT, 0.6, darkConcrete, refCenter.x + xx * 0.97, L.y + slabT, refCenter.z - d / 2 + (a * d) / nz));
      }
    } else if (L.type === 'plan') {
      const base = models[L.part] || firstModel;
      const fl = base.clone();
      fl.position.y = L.y;
      group.add(fl);
      lastPlanModel = base; lastPlanTop = L.y + L.height;
    } else if (L.type === 'terrace') {
      const deck = slabFrom(lastPlanModel || firstModel, L.y, concrete);
      group.add(deck);
      const { w, d } = rectFor(L.area);
      // parapet ring
      const ph = 1.2, t = 0.2;
      group.add(box(w, ph, t, parapetMat, refCenter.x, L.y, refCenter.z - d / 2));
      group.add(box(w, ph, t, parapetMat, refCenter.x, L.y, refCenter.z + d / 2));
      group.add(box(t, ph, d, parapetMat, refCenter.x - w / 2, L.y, refCenter.z));
      group.add(box(t, ph, d, parapetMat, refCenter.x + w / 2, L.y, refCenter.z));
      if (L.enclosed > 0) {
        const r = rectFor(L.enclosed);
        group.add(box(r.w, Math.max(L.height - 0.3, 2.4), r.d, roomMat, refCenter.x, L.y + 0.15, refCenter.z));
      }
      lastPlanTop = L.y + L.height;
    }
    // tags: one per run of consecutive levels of the same part
    const next = lv[k + 1];
    if (runStart === null) runStart = L;
    if (!next || next.part !== L.part) {
      const count = lv.slice(lv.indexOf(runStart), k + 1).length;
      const top = L.y + L.height, mid = (runStart.y + top) / 2;
      const what = L.type === 'plan'
        ? (count > 1 ? `Floors ${runStart.floor}–${L.floor}` : `Floor ${L.floor}`)
        : (L.type === 'parking' ? `${count} level${count > 1 ? 's' : ''}` : 'Top');
      if (makeTag) {
        const sp = makeTag(L.name.slice(0, 28), what);
        sp.position.set(refBox.min.x - 4, mid, refCenter.z);
        tags.add(sp);
      }
      runStart = null;
    }
  }
  // roof slab on the top floor when no terrace part is on top
  if (lv.length && lv[lv.length - 1].type === 'plan' && lastPlanModel) {
    group.add(slabFrom(lastPlanModel, lastPlanTop, concrete));
  }
  group.add(tags);
  group.userData = { height: layout.height, missing, tags };
  return group;
}
