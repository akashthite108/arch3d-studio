// ---------------- Automatic interiors (low-poly furniture from the server's room layouts) ----------------
export function buildInteriors(THREE, items) {
  const G = new THREE.Group(); G.name = 'Interiors';
  const M = (c, o = {}) => new THREE.MeshStandardMaterial(Object.assign({ color: c, roughness: 0.75, metalness: 0.02 }, o));
  const mat = {
    wood: M(0x9a6b45), woodLight: M(0xc8a27a), woodDark: M(0x5b3a26), white: M(0xf3f1ec, { roughness: 0.45 }),
    fabric: M(0x6f86a6, { roughness: 0.95 }), fabric2: M(0xb8a48c, { roughness: 0.95 }), linen: M(0xf7f4ee, { roughness: 0.9 }),
    blanket: M(0x8a5a6b, { roughness: 0.95 }), black: M(0x1c1f24, { roughness: 0.4 }), steel: M(0xb9c0c7, { metalness: 0.6, roughness: 0.3 }),
    granite: M(0x2f3236, { roughness: 0.3 }), ceramic: M(0xffffff, { roughness: 0.2 }), glass: M(0xbfe6ff, { transparent: true, opacity: 0.25, roughness: 0.05 }),
    terracotta: M(0xb5643c), leaf: M(0x3f7d3a, { roughness: 0.9 }), rug: M(0xd9cbb0, { roughness: 1 }), rug2: M(0x9c6b5a, { roughness: 1 }),
    lamp: M(0xfff1c9, { emissive: 0x806a3a, emissiveIntensity: 0.4 }),
  };
  // group space: X = item width, Y = up, Z = back(+)/front(-) (item back is against the wall)
  function box(g, sx, sy, sz, x, y, z, m, shadow = true) {
    const me = new THREE.Mesh(new THREE.BoxGeometry(sx, sy, sz), m);
    me.position.set(x, y, z); me.castShadow = shadow; me.receiveShadow = true; g.add(me); return me;
  }
  function cyl(g, rt, rb, h, x, y, z, m, seg = 16) {
    const me = new THREE.Mesh(new THREE.CylinderGeometry(rt, rb, h, seg), m);
    me.position.set(x, y, z); me.castShadow = true; me.receiveShadow = true; g.add(me); return me;
  }
  function legs(g, w, d, h, t = 0.04, m = mat.woodDark) {
    for (const sx of [-1, 1]) for (const sz of [-1, 1]) box(g, t, h, t, sx * (w / 2 - t), h / 2, sz * (d / 2 - t), m);
  }
  const B = {
    bed(g, w, d) {
      box(g, w, 0.28, d, 0, 0.14, 0, mat.wood);
      box(g, w - 0.06, 0.22, d - 0.08, 0, 0.39, -0.01, mat.linen);
      box(g, w - 0.04, 0.06, d * 0.55, 0, 0.52, -d * 0.2, mat.blanket);
      box(g, w + 0.04, 1.0, 0.07, 0, 0.5, d / 2 - 0.035, mat.woodDark);
      const pw = (w - 0.3) / 2;
      for (const sx of [-1, 1]) box(g, pw, 0.12, 0.35, sx * (pw / 2 + 0.05), 0.56, d / 2 - 0.3, mat.white);
    },
    side_table(g, w, d, h) {
      box(g, w, h, d, 0, h / 2, 0, mat.woodLight);
      cyl(g, 0.05, 0.07, 0.25, 0, h + 0.125, 0, mat.steel);
      cyl(g, 0.1, 0.16, 0.18, 0, h + 0.33, 0, mat.lamp);
    },
    wardrobe(g, w, d, h) {
      box(g, w, h, d, 0, h / 2, 0, mat.woodLight);
      const n = Math.max(2, Math.round(w / 0.6));
      for (let i = 1; i < n; i++) box(g, 0.012, h - 0.1, 0.01, -w / 2 + (w * i) / n, h / 2, -d / 2 - 0.004, mat.woodDark, false);
      for (let i = 0; i < n; i++) box(g, 0.02, 0.25, 0.03, -w / 2 + (w * (i + 0.5)) / n + (i % 2 ? -0.06 : 0.06), 1.05, -d / 2 - 0.02, mat.steel, false);
    },
    sofa(g, w, d) {
      box(g, w, 0.42, d, 0, 0.21, 0, mat.fabric);
      box(g, w, 0.45, 0.2, 0, 0.6, d / 2 - 0.1, mat.fabric);
      for (const sx of [-1, 1]) box(g, 0.18, 0.62, d, sx * (w / 2 - 0.09), 0.31, 0, mat.fabric);
      const n = Math.max(2, Math.round((w - 0.36) / 0.6));
      const cw = (w - 0.36) / n;
      for (let i = 0; i < n; i++) box(g, cw - 0.03, 0.12, d - 0.28, -w / 2 + 0.18 + cw * (i + 0.5), 0.48, -0.08, mat.fabric2);
    },
    coffee_table(g, w, d, h) { box(g, w, 0.05, d, 0, h - 0.025, 0, mat.woodDark); legs(g, w, d, h - 0.05); },
    tv_unit(g, w, d, h) {
      box(g, w, h, d, 0, h / 2, 0, mat.woodDark);
      box(g, Math.min(1.4, w - 0.2), 0.78, 0.05, 0, h + 0.62, d / 2 - 0.08, mat.black);
    },
    rug(g, w, d) { box(g, w, 0.012, d, 0, 0.006, 0, mat.rug2, false); box(g, w - 0.2, 0.014, d - 0.2, 0, 0.007, 0, mat.rug, false); },
    dining_table(g, w, d, h) { box(g, w, 0.05, d, 0, h - 0.025, 0, mat.wood); legs(g, w, d, h - 0.05, 0.06); },
    chair(g, w, d) {
      box(g, w, 0.05, d, 0, 0.45, 0, mat.wood); legs(g, w, d, 0.43, 0.035);
      box(g, w, 0.45, 0.04, 0, 0.7, d / 2 - 0.02, mat.wood);
    },
    round_table(g, w, d, h) { cyl(g, w / 2, w / 2, 0.04, 0, h - 0.02, 0, mat.woodLight, 24); cyl(g, 0.04, 0.04, h - 0.04, 0, (h - 0.04) / 2, 0, mat.steel); cyl(g, 0.2, 0.2, 0.02, 0, 0.01, 0, mat.steel); },
    counter(g, w, d) {
      box(g, w, 0.82, d - 0.02, 0, 0.41, 0.01, mat.white);
      box(g, w, 0.04, d + 0.02, 0, 0.84, 0, mat.granite);
      if (w >= 1.0) box(g, 0.55, 0.012, 0.4, -w / 2 + Math.min(0.9, w * 0.3), 0.866, -0.03, mat.steel, false);
      if (w >= 1.6) { box(g, 0.6, 0.012, 0.5, w / 2 - 0.6, 0.866, -0.02, mat.black, false); }
      box(g, w, 0.6, 0.35, 0, 1.75, d / 2 - 0.175, mat.white);       // wall cabinets
    },
    fridge(g, w, d, h) { box(g, w, h, d, 0, h / 2, 0, mat.steel); box(g, 0.03, 0.5, 0.04, w / 2 - 0.08, h * 0.62, -d / 2 - 0.02, mat.black, false); box(g, w - 0.02, 0.01, 0.01, 0, h * 0.35, -d / 2 - 0.005, mat.black, false); },
    wc(g, w, d) {
      const bowl = cyl(g, 0.19, 0.16, 0.4, 0, 0.2, -0.08, mat.ceramic, 20); bowl.scale.z = 1.25;
      box(g, w - 0.02, 0.38, 0.17, 0, 0.62, d / 2 - 0.09, mat.ceramic);
    },
    basin(g, w, d, h) {
      box(g, w, h - 0.15, d, 0, (h - 0.15) / 2, 0, mat.woodLight);
      const b = cyl(g, w * 0.42, w * 0.36, 0.15, 0, h - 0.075, -0.02, mat.ceramic, 20); b.scale.z = 0.8;
      box(g, w, 0.6, 0.02, 0, 1.45, d / 2 - 0.01, mat.glass, false);
    },
    shower(g, w, d, h) {
      box(g, w, 0.05, d, 0, 0.025, 0, mat.ceramic);
      box(g, w, h, 0.012, 0, h / 2, -d / 2, mat.glass, false);
      box(g, 0.012, h, d, -w / 2, h / 2, 0, mat.glass, false);
      cyl(g, 0.1, 0.1, 0.02, w / 2 - 0.2, 2.0, d / 2 - 0.2, mat.steel);
    },
    plant(g, w, d, h) { cyl(g, 0.16, 0.12, 0.35, 0, 0.175, 0, mat.terracotta); const f = new THREE.Mesh(new THREE.IcosahedronGeometry(0.32, 1), mat.leaf); f.position.set(0, Math.max(0.65, h - 0.3), 0); f.castShadow = true; g.add(f); },
    shoe_cabinet(g, w, d, h) { box(g, w, h, d, 0, h / 2, 0, mat.woodLight); box(g, w - 0.04, 0.01, 0.01, 0, h / 2, -d / 2 - 0.005, mat.woodDark, false); },
    desk(g, w, d, h) { box(g, w, 0.04, d, 0, h - 0.02, 0, mat.woodLight); legs(g, w, d, h - 0.04); const c = new THREE.Group(); B.chair(c, 0.45, 0.45); c.position.set(0, 0, -d / 2 - 0.3); c.rotation.y = Math.PI; g.add(c); },
    washer(g, w, d, h) { box(g, w, h, d, 0, h / 2, 0, mat.white); const door = cyl(g, 0.19, 0.19, 0.03, 0, h * 0.45, -d / 2 - 0.01, mat.glass, 24); door.rotation.x = Math.PI / 2; },
    puja_unit(g, w, d, h) { box(g, w, h, d, 0, h / 2, 0, mat.woodLight); box(g, w * 0.7, 0.4, 0.02, 0, h + 0.2, d / 2 - 0.05, mat.woodDark); },
  };
  for (const it of items || []) {
    const fn = B[it.kind]; if (!fn) continue;
    const g = new THREE.Group();
    fn(g, it.w, it.d, it.h);
    g.position.set(it.x, 0, -it.y);
    g.rotation.y = it.rot;
    g.userData = { kind: it.kind, room: it.room };
    G.add(g);
  }
  return G;
}
