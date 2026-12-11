// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
import * as THREE from 'three';
import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
import { PointerLockControls } from 'three/addons/controls/PointerLockControls.js';
import { createWalkthrough } from './walk.js';
import { buildInteriors } from './interiors.js';
import { captureHD } from './capture.js';
import { buildTower } from './tower.js';
import { recordVideo } from './video.js';
  const tab2d = document.getElementById('tab2d');
  const tab3d = document.getElementById('tab3d');
  const tabBoq = document.getElementById('tabBoq');
  const view2d = document.getElementById('view2d');
  const view3d = document.getElementById('view3d');
  const viewBoq = document.getElementById('viewBoq');
  const measureHud = document.getElementById('measureHud');

  const tabBld = document.getElementById('tabBld'), viewBld = document.getElementById('viewBld');
  function showTab(mode) {
    [tab2d, tab3d, tabBoq, tabBld].forEach(t => t.classList.remove('active'));
    [view2d, view3d, viewBoq, viewBld].forEach(v => v.style.display = 'none');
    if (mode === 'bld') {
      tabBld.classList.add('active'); viewBld.style.display = 'block';
      if (window.arch3dBuilding) window.arch3dBuilding.open();
    } else if (mode === '2d') {
      tab2d.classList.add('active'); view2d.style.display = 'block';
    } else if (mode === 'boq') {
      tabBoq.classList.add('active'); viewBoq.style.display = 'block';
    } else {
      tab3d.classList.add('active'); view3d.style.display = 'block';
      resize3D();
    }
  }
  tab2d.onclick = () => showTab('2d');
  tab3d.onclick = () => showTab('3d');
  tabBoq.onclick = () => showTab('boq');
  tabBld.onclick = () => showTab('bld');

  function checksHtml(ch, compact) {
    if (!ch || !ch.items) return '';
    const col = { High: '#16a34a', Medium: '#d97706', Low: '#dc2626' }[ch.level] || '#64748b';
    const ic = { ok: '✓', warn: '!', fail: '✕', info: 'i' };
    const ccol = { ok: '#4ade80', warn: '#fbbf24', fail: '#f87171', info: '#93c5fd' };
    const rows = ch.items.filter((i) => !compact || i.status !== 'ok').map((i) =>
      `<div style="display:flex;gap:6px;margin:3px 0;"><b style="color:${ccol[i.status]};min-width:12px;text-align:center;">${ic[i.status]}</b><span>${i.msg}</span></div>`).join('');
    return `<div style="border:1px solid ${col};border-radius:8px;padding:8px 10px;margin:8px 0;background:rgba(15,23,42,.6);font-size:12px;line-height:1.4;">
      <div style="font-weight:700;color:${col};margin-bottom:4px;">Takeoff confidence: ${ch.level}${ch.level === 'High' ? '' : ' — review before use'}</div>${rows}</div>`;
  }

  let lastPlanType = 'floor';
  window.recalcBOQ = () => { const b = document.getElementById('recalcRatesBtn'); if (b) b.click(); };
  function applyPlanTitle(pt) {
    const note = document.getElementById('floorsNote');
    if (!pt) { note.textContent = ''; return; }
    if (pt.count > 1) {
      document.getElementById('numFloors').value = pt.count;
      note.innerHTML = `Read from title: <b>${pt.count} floors</b> (${pt.floors.join(', ')})`;
    } else if (pt.count === 1) {
      document.getElementById('numFloors').value = 1;
      note.innerHTML = `Read from title: floor ${pt.floors[0]}`;
    } else if (pt.level === 'parking') {
      note.innerHTML = 'Parking level — add it in the <b>Building</b> tab';
    } else note.textContent = '';
  }
  let currentBoq = null, pendingItemNames = null;
  function renderBoqPanel(boq) {
    currentBoq = boq;
    if (!boq || !boq.summary) return;
    const s = boq.summary;
    const f = s.financials || {};
    const a = s.assumptions;
    const st = s.structural || {};
    const fmtInr = (v) => '₹' + Math.round(v || 0).toLocaleString('en-IN');

    const rowsHtml = boq.items.filter(it => it.active !== false).map(it => `
      <tr>
        <td style="font-family:monospace;color:#38bdf8;">${it.code}</td>
        <td><span class="cat-pill">${it.category}</span></td>
        <td>${it.item} <span style="font-size:10px;padding:1px 5px;border-radius:3px;background:${it.basis==='Thumb-Rule'?'#78350f':'#14532d'};color:${it.basis==='Thumb-Rule'?'#fde68a':'#bbf7d0'};">${it.basis}</span></td>
        <td>${it.unit}</td>
        <td class="num">${it.net_qty.toLocaleString('en-IN', {minimumFractionDigits: 2})}</td>
        <td class="num">${it.procure_qty.toLocaleString('en-IN', {minimumFractionDigits: 2})}</td>
        <td class="num">${it.total_qty.toLocaleString('en-IN', {minimumFractionDigits: 2})}</td>
        <td class="num"><input type="number" class="rate-inp" data-code="${it.code}" value="${it.rate}" style="width:82px;text-align:right;padding:4px 6px;font-size:12px;border-color:#0284c7;" /></td>
        <td class="num" style="color:#4ade80;">${fmtInr(it.amount_total)}</td>
      </tr>
    `).join('');

    const matRows = (boq.materials || []).map(m => `
      <tr>
        <td>${m.material}</td>
        <td>${m.unit}</td>
        <td class="num">${m.qty_1_flr.toLocaleString('en-IN', {minimumFractionDigits: 2})}</td>
        <td class="num" style="color:#38bdf8;">${m.qty_total.toLocaleString('en-IN', {minimumFractionDigits: 2})}</td>
      </tr>
    `).join('');

    document.getElementById('boqContainer').innerHTML = `
      <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px;margin-bottom:14px;">
        <div>
          <h2 style="margin:0;">Industrial BOQ &amp; Cost Estimation Report</h2>
          <div style="font-size:12px;color:#94a3b8;margin-top:3px;">
            Floors: <b>${s.num_floors}</b> | Height: <b>${a.floor_height_m}m</b> | Slab: <b>${a.slab_thickness_m}m</b> | Cont: <b>${s.contingency_pct}%</b> | GST: <b>${s.gst_pct}%</b> | Rooms Matched: <b>${s.dims_matched}/${s.dims_total}</b>
          </div>
        </div>
        <div style="display:flex;gap:8px;">
          <button id="recalcRatesBtn" style="width:auto;padding:8px 14px;background:#0284c7;">Recalculate</button>
          <a href="/boq.xlsx" download="arch3d_industrial_boq.xlsx" style="background:#16a34a;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">Export Excel (.XLSX)</a>
          <a href="/boq-report.html" target="_blank" style="background:#d97706;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">Executive Report (PDF)</a>
          <a href="/boq.csv" download="arch3d_industrial_boq.csv" style="background:#7c3aed;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">CSV</a>
        </div>
      </div>
      ${checksHtml(s.checks, false)}
      <div class="est-tools">
        <div class="est-box">
          <div class="est-h">Rate &amp; spec library <span>rates + item wording per city / project (★ = built-in)</span></div>
          <div class="est-row">
            <select id="rateSetSel"><option value="">— saved rate sets —</option></select>
            <button id="rateApplyBtn" type="button">Apply</button>
            <button id="rateDelBtn" type="button" class="ghost">Delete</button>
          </div>
          <div class="est-row">
            <input id="rateSetName" type="text" maxlength="60" placeholder="Name, e.g. Pune 2026 - Project A" />
            <button id="rateSaveBtn" type="button">Save current rates</button>
          </div>
          <div id="rateMsg" class="est-msg"></div>
        </div>
        <div class="est-box">
          <div class="est-h">Structure from RCC drawings <span>per floor · leave 0 if not known</span></div>
          <div class="est-grid">
            <label>Columns (nos)<input id="stColN" type="number" min="0" step="1" value="${st.cols_n || 0}"></label>
            <label>Column W × D (mm)<span class="pair"><input id="stColW" type="number" min="0" value="${Math.round((st.col_w || 0) * 1000)}"><input id="stColD" type="number" min="0" value="${Math.round((st.col_d || 0) * 1000)}"></span></label>
            <label>Beams total length (m)<input id="stBeamL" type="number" min="0" step="0.1" value="${st.beam_len || 0}"></label>
            <label>Beam W × D (mm)<span class="pair"><input id="stBeamW" type="number" min="0" value="${Math.round((st.beam_w || 0) * 1000)}"><input id="stBeamD" type="number" min="0" value="${Math.round((st.beam_d || 0) * 1000)}"></span></label>
          </div>
          <div class="est-msg">Beam depth is the full depth; only the part below the slab is added. Steel (180 / 150 kg per m³) and formwork are added to RCC-03 / RCC-04, and the 15% beam allowance drops to 5% (staircase only). Press <b>Recalculate</b>.</div>
        </div>
      </div>
      <div class="kpi-grid">
        <div class="kpi-card">
          <div class="kpi-lbl">Gross Slab Area (1 Flr)</div>
          <div class="kpi-val">${s.gross_slab_sqft.toLocaleString('en-IN')} sq.ft</div>
          <div class="kpi-sub">${s.gross_slab_sqm} m² (Net: ${s.net_carpet_sqm} m²)</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Cost / sq.ft (Gross)</div>
          <div class="kpi-val" style="color:#fbbf24;">${fmtInr(f.cost_per_sqft_gross)}</div>
          <div class="kpi-sub">Incl. Contingency &amp; GST</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">1-Floor Grand Total</div>
          <div class="kpi-val" style="color:#4ade80;">${fmtInr(f.grand_total_1_flr)}</div>
          <div class="kpi-sub">Direct: ${fmtInr(f.direct_cost_1_flr)}</div>
        </div>
        <div class="kpi-card">
          <div class="kpi-lbl">Tower Total (${s.num_floors} Flrs)</div>
          <div class="kpi-val" style="color:#38bdf8;">${fmtInr(f.grand_total_tower)}</div>
          <div class="kpi-sub">GST (${s.gst_pct}%): ${fmtInr((f.gst_1_flr || 0) * s.num_floors)}</div>
        </div>
      </div>
      <table class="boq-tbl" style="margin-bottom:20px;">
        <thead>
          <tr>
            <th>Code</th><th>Category</th><th>BOQ Line Item &amp; Basis</th><th>Unit</th>
            <th class="num">Net (1F)</th><th class="num">Procure (1F)</th><th class="num">Total (${s.num_floors}F)</th>
            <th class="num">Rate (₹)</th><th class="num">Total Amount</th>
          </tr>
        </thead>
        <tbody>${rowsHtml}</tbody>
      </table>
      <h3 style="color:#38bdf8;margin:10px 0 8px 0;">Site Material Procurement Takeoff</h3>
      <table class="boq-tbl">
        <thead>
          <tr><th>Material Description</th><th>Purchase Unit</th><th class="num">Qty (1 Floor)</th><th class="num">Total Tower Qty (${s.num_floors} Flrs)</th></tr>
        </thead>
        <tbody>${matRows}</tbody>
      </table>
    `;

    document.getElementById('recalcRatesBtn').onclick = async () => {
      const rates = {};
      document.querySelectorAll('.rate-inp').forEach(el => { rates[el.dataset.code] = parseFloat(el.value) || 0; });
      const res = await fetch('/boq/recalc', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({
          rates,
          num_floors: parseInt(document.getElementById('numFloors').value) || 1,
          contingency_pct: parseFloat(document.getElementById('contPct').value) || 0,
          gst_pct: parseFloat(document.getElementById('gstPct').value) || 0,
          include_provisional: document.getElementById('boqMode').value !== '0',
          single_unit: document.getElementById('boqMode').value === '2' || document.getElementById('boqMode').value === '3',
          use_labeled_carpet: document.getElementById('boqMode').value === '3',
          structural: readStructural(),
          item_names: pendingItemNames || undefined,
        })
      });
      const d = await res.json();
      pendingItemNames = null;
      if (d.status === 'ok') renderBoqPanel(d.boq);
      else alert(d.message || 'Recalculation failed');
    };
    wireRateLibrary();
  }

  function readStructural() {
    const v = (id) => Math.max(0, parseFloat(document.getElementById(id).value) || 0);
    return { cols_n: Math.round(v('stColN')), col_w: v('stColW') / 1000, col_d: v('stColD') / 1000,
             beam_len: v('stBeamL'), beam_w: v('stBeamW') / 1000, beam_d: v('stBeamD') / 1000 };
  }

  let rateNote = '';
  async function wireRateLibrary() {
    const sel = document.getElementById('rateSetSel'), msg = document.getElementById('rateMsg');
    const say = (t, bad) => { msg.textContent = t; msg.style.color = bad ? '#f87171' : '#4ade80'; };
    if (rateNote) { say(rateNote); rateNote = ''; }
    const esc = (t) => String(t).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
    async function refresh(pick) {
      try {
        const d = await (await fetch('/rates/library')).json();
        sel.innerHTML = '<option value="">— saved rate sets —</option>' + d.sets.map(x =>
          `<option value="${esc(x.name)}">${x.builtin ? '★ ' : ''}${esc(x.name)} (${x.count} rates${x.spec ? ' + spec wording' : ''} · ${esc(x.saved)})</option>`).join('');
        if (pick) sel.value = pick;
      } catch (e) { say('Could not load the rate library', true); }
    }
    document.getElementById('rateSaveBtn').onclick = async () => {
      const name = document.getElementById('rateSetName').value.trim() || sel.value;
      if (!name) return say('Type a name first', true);
      const rates = {};
      document.querySelectorAll('.rate-inp').forEach(el => { rates[el.dataset.code] = parseFloat(el.value) || 0; });
      const items = {};
      ((currentBoq && currentBoq.items) || []).forEach(it => { items[it.code] = it.item; });
      const r = await fetch('/rates/library', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ name, rates, items }) });
      const d = await r.json();
      if (d.status === 'ok') { say(`Saved “${name}” (${d.count} rates)`); refresh(name); } else say(d.message, true);
    };
    document.getElementById('rateApplyBtn').onclick = async () => {
      if (!sel.value) return say('Pick a saved rate set', true);
      const d = await (await fetch('/rates/library/' + encodeURIComponent(sel.value))).json();
      if (!d.rates) return say(d.message || 'Not found', true);
      let n = 0;
      document.querySelectorAll('.rate-inp').forEach(el => { if (el.dataset.code in d.rates) { el.value = d.rates[el.dataset.code]; n++; } });
      pendingItemNames = (d.items && Object.keys(d.items).length) ? d.items : null;
      rateNote = `Applied ${n} rates${pendingItemNames ? ' + spec wording' : ''} from “${sel.value}”`;
      await document.getElementById('recalcRatesBtn').onclick();
    };
    document.getElementById('rateDelBtn').onclick = async () => {
      if (!sel.value) return say('Pick a saved rate set', true);
      const name = sel.value;
      if (!confirm(`Delete rate set “${name}”?`)) return;
      const d = await (await fetch('/rates/library/' + encodeURIComponent(name), { method: 'DELETE' })).json();
      if (d.status === 'ok') { say(`Deleted “${name}”`); refresh(); } else say(d.message, true);
    };
    refresh();
  }

  function makeWoodTexture() {
    const c = document.createElement('canvas'); c.width = 512; c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = '#c8a882'; g.fillRect(0, 0, 512, 512);
    const planks = 8; const ph = 512 / planks;
    for (let i = 0; i < planks; i++) {
      const shade = (i % 3) * 7 - 7;
      g.fillStyle = `rgb(${202 + shade}, ${168 + shade}, ${128 + shade})`;
      g.fillRect(0, i * ph, 512, ph - 2);
      g.strokeStyle = 'rgba(90, 62, 36, 0.22)'; g.lineWidth = 2;
      g.beginPath(); g.moveTo(0, i * ph); g.lineTo(512, i * ph); g.stroke();
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(0.35, 0.35);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  }

  function makeTileTexture(bgHex, groutHex, gridCount) {
    const c = document.createElement('canvas'); c.width = 512; c.height = 512;
    const g = c.getContext('2d');
    g.fillStyle = bgHex; g.fillRect(0, 0, 512, 512);
    const step = 512 / gridCount;
    g.strokeStyle = groutHex; g.lineWidth = 3;
    for (let i = 0; i <= gridCount; i++) {
      g.beginPath(); g.moveTo(i * step, 0); g.lineTo(i * step, 512); g.stroke();
      g.beginPath(); g.moveTo(0, i * step); g.lineTo(512, i * step); g.stroke();
    }
    const tex = new THREE.CanvasTexture(c);
    tex.wrapS = tex.wrapT = THREE.RepeatWrapping;
    tex.repeat.set(0.5, 0.5);
    tex.colorSpace = THREE.SRGBColorSpace;
    return tex;
  }

  function applyWorldUVs(mesh) {
    const geo = mesh.geometry;
    const pos = geo.attributes.position;
    if (!pos) return;
    const uvs = new Float32Array(pos.count * 2);
    for (let i = 0; i < pos.count; i++) {
      uvs[i * 2] = pos.getX(i);
      uvs[i * 2 + 1] = pos.getY(i);
    }
    geo.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
  }

  function makeRoomSprite(name, dim) {
    const c = document.createElement('canvas');
    c.width = 360; c.height = 110;
    const g = c.getContext('2d');
    g.fillStyle = 'rgba(15, 23, 42, 0.84)';
    g.beginPath(); g.roundRect(8, 8, 344, 94, 18); g.fill();
    g.strokeStyle = 'rgba(56, 189, 248, 0.85)'; g.lineWidth = 3; g.stroke();
    g.fillStyle = '#ffffff'; g.font = 'bold 28px Segoe UI, sans-serif';
    g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(name.toUpperCase(), 180, dim ? 40 : 56);
    if (dim) {
      g.fillStyle = '#38bdf8'; g.font = '600 22px Segoe UI, sans-serif';
      g.fillText(dim, 180, 76);
    }
    const tex = new THREE.CanvasTexture(c);
    tex.colorSpace = THREE.SRGBColorSpace;
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({ map: tex, transparent: true, depthTest: false }));
    sp.scale.set(2.15, 0.66, 1);
    sp.renderOrder = 500;
    return sp;
  }

  const woodTex = makeWoodTexture();
  const ivoryTileTex = makeTileTexture('#ebe6dd', '#cfc8bc', 4);
  const marbleTex = makeTileTexture('#f1f3f5', '#dce1e6', 2);
  const wetTileTex = makeTileTexture('#dce6ec', '#b5c4ce', 6);
  const deckTileTex = makeTileTexture('#b8afa4', '#8e857a', 5);

  const canvas = document.getElementById('calCanvas');
  const ctx = canvas.getContext('2d');
  let pdfImg = new Image();
  let pageW_pt = 0, pageH_pt = 0, pts = [], customMPerPt = 0.0;
  const PT_TO_M = 0.0254 / 72.0;

  function drawCanvas() {
    if (!pdfImg.width) return;
    canvas.width = pdfImg.width; canvas.height = pdfImg.height;
    ctx.drawImage(pdfImg, 0, 0);
    if (pts.length >= 1) {
      ctx.fillStyle = '#ef4444'; ctx.beginPath(); ctx.arc(pts[0].x, pts[0].y, 7, 0, Math.PI * 2); ctx.fill();
    }
    if (pts.length === 2 && cadTf) {
      ctx.strokeStyle = '#f59e0b'; ctx.lineWidth = 3;
      ctx.strokeRect(Math.min(pts[0].x, pts[1].x), Math.min(pts[0].y, pts[1].y), Math.abs(pts[1].x - pts[0].x), Math.abs(pts[1].y - pts[0].y));
    } else if (pts.length === 2) {
      ctx.strokeStyle = '#06b6d4'; ctx.lineWidth = 3;
      ctx.beginPath(); ctx.moveTo(pts[0].x, pts[0].y); ctx.lineTo(pts[1].x, pts[1].y); ctx.stroke();
      ctx.fillStyle = '#22c55e'; ctx.beginPath(); ctx.arc(pts[1].x, pts[1].y, 7, 0, Math.PI * 2); ctx.fill();
    }
  }

  canvas.onclick = (e) => {
    const rect = canvas.getBoundingClientRect();
    const x = (e.clientX - rect.left) * (canvas.width / rect.width);
    const y = (e.clientY - rect.top) * (canvas.height / rect.height);
    if (pts.length >= 2) pts = [];
    pts.push({ x, y });
    drawCanvas();
  };

  document.getElementById('clearPtsBtn').onclick = () => {
    pts = []; customMPerPt = 0.0;
    document.getElementById('calStatus').innerText = 'Scale Mode: Manual (1:X)';
    drawCanvas();
  };

  document.getElementById('lockScaleBtn').onclick = () => {
    if (pts.length !== 2) return alert('Click 2 points on a known wall first.');
    const knownM = parseFloat(document.getElementById('knownLen').value);
    if (!knownM || knownM <= 0) return alert('Enter a valid length in meters.');
    const dx_pt = (pts[1].x - pts[0].x) * (pageW_pt / canvas.width);
    const dy_pt = (pts[1].y - pts[0].y) * (pageH_pt / canvas.height);
    const dist_pt = Math.hypot(dx_pt, dy_pt);
    customMPerPt = knownM / dist_pt;
    const equivScale = (customMPerPt / PT_TO_M).toFixed(2);
    document.getElementById('pdfScale').value = equivScale;
    document.getElementById('calStatus').innerHTML = `<span style="color:#4ade80;">LOCKED: ${knownM}m = ${dist_pt.toFixed(1)}pt (1:${equivScale})</span>`;
  };

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xf1f5f9);
  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 1000);
  camera.position.set(22, 26, 24);

  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  view3d.appendChild(renderer.domElement);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;
  controls.dampingFactor = 0.06;

  scene.add(new THREE.HemisphereLight(0xffffff, 0xe2e8f0, 0.95));
  const sunLight = new THREE.DirectionalLight(0xfff8eb, 1.35);
  sunLight.position.set(28, 45, 22);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.width = 2048;
  sunLight.shadow.mapSize.height = 2048;
  sunLight.shadow.camera.near = 2;
  sunLight.shadow.camera.far = 140;
  sunLight.shadow.camera.left = -45;
  sunLight.shadow.camera.right = 45;
  sunLight.shadow.camera.top = 45;
  sunLight.shadow.camera.bottom = -45;
  sunLight.shadow.bias = -0.0002;
  sunLight.shadow.normalBias = 0.04;
  scene.add(sunLight);

  const bounceLight = new THREE.DirectionalLight(0xdbeafe, 0.45);
  bounceLight.position.set(-22, 20, -22);
  scene.add(bounceLight);

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(240, 240),
    new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.95 })
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.26;
  ground.receiveShadow = true;
  scene.add(ground);

  let currentModel = null;
  let modelSpan = 25;
  let isDaylight = true;
  let showLabels = true;
  const labelGroup = new THREE.Group();
  scene.add(labelGroup);
  const loader = new GLTFLoader();

  document.getElementById('labelsBtn').onclick = (e) => {
    showLabels = !showLabels;
    labelGroup.visible = showLabels && !towerOn;
    if (towerGroup) towerGroup.userData.tags.visible = showLabels;
    e.target.innerText = showLabels ? 'Room Labels: ON' : 'Room Labels: OFF';
    e.target.classList.toggle('active-tool', showLabels);
  };

  let measureMode = false;
  let measurePts = [];
  const measureGroup = new THREE.Group();
  scene.add(measureGroup);
  const raycaster = new THREE.Raycaster();
  const pointerDownPos = new THREE.Vector2();

  function clearMeasure() {
    measurePts = [];
    while (measureGroup.children.length) measureGroup.remove(measureGroup.children[0]);
    if (measureMode) {
      measureHud.style.display = 'block';
      measureHud.innerHTML = '<b>3D Tape Measure Active</b><br/>Click <b>Corner A</b> on any wall...';
    } else {
      measureHud.style.display = 'none';
    }
  }

  document.getElementById('measureBtn').onclick = (e) => {
    measureMode = !measureMode;
    e.target.innerText = measureMode ? 'Tape Measure: ON' : 'Tape Measure: OFF';
    e.target.classList.toggle('active-tool', measureMode);
    document.getElementById('clearMeasureBtn').style.display = measureMode ? 'inline-block' : 'none';
    renderer.domElement.style.cursor = measureMode ? 'crosshair' : 'default';
    clearMeasure();
  };
  document.getElementById('clearMeasureBtn').onclick = clearMeasure;

  renderer.domElement.addEventListener('pointerdown', (e) => pointerDownPos.set(e.clientX, e.clientY));
  renderer.domElement.addEventListener('pointerup', (e) => {
    if (!measureMode || !currentModel) return;
    if (Math.hypot(e.clientX - pointerDownPos.x, e.clientY - pointerDownPos.y) > 5) return;
    const rect = renderer.domElement.getBoundingClientRect();
    const ndc = new THREE.Vector2(
      ((e.clientX - rect.left) / rect.width) * 2 - 1,
      -((e.clientY - rect.top) / rect.height) * 2 + 1
    );
    raycaster.setFromCamera(ndc, camera);
    const meshes = [];
    currentModel.traverse((c) => { if (c.isMesh) meshes.push(c); });
    const hits = raycaster.intersectObjects(meshes, false);
    if (!hits.length) return;

    const hit = hits[0];
    let pt = hit.point.clone();
    if (hit.face && hit.object.geometry && hit.object.geometry.attributes.position) {
      const pos = hit.object.geometry.attributes.position;
      let bestDist = 0.22, bestVert = null;
      for (const i of [hit.face.a, hit.face.b, hit.face.c]) {
        const v = new THREE.Vector3().fromBufferAttribute(pos, i).applyMatrix4(hit.object.matrixWorld);
        const d = v.distanceTo(pt);
        if (d < bestDist) { bestDist = d; bestVert = v; }
      }
      if (bestVert) pt = bestVert;
    }

    if (measurePts.length >= 2) clearMeasure();
    measurePts.push(pt);
    const sphere = new THREE.Mesh(
      new THREE.SphereGeometry(0.07, 16, 16),
      new THREE.MeshBasicMaterial({ color: measurePts.length === 1 ? 0xef4444 : 0x22c55e })
    );
    sphere.position.copy(pt);
    measureGroup.add(sphere);

    if (measurePts.length === 1) {
      measureHud.innerHTML = '<b>Point A Set</b><br/>Click <b>Corner B</b> to measure...';
    } else {
      const [a, b] = measurePts;
      const line = new THREE.Line(
        new THREE.BufferGeometry().setFromPoints([a, b]),
        new THREE.LineBasicMaterial({ color: 0xf97316, depthTest: false })
      );
      line.renderOrder = 999;
      measureGroup.add(line);
      const distM = a.distanceTo(b);
      measureHud.innerHTML = `
        <b style="color:#fb923c;font-size:15px;">${distM.toFixed(3)} m</b>
        <span style="color:#94a3b8;">(${Math.round(distM * 1000)} mm | ${(distM * 3.28084).toFixed(2)} ft)</span><br/>
        Plan ΔX: <b>${Math.abs(b.x - a.x).toFixed(3)} m</b> | Plan ΔY: <b>${Math.abs(b.z - a.z).toFixed(3)} m</b>
      `;
    }
  });

  document.getElementById('themeBtn').onclick = (e) => {
    isDaylight = !isDaylight;
    scene.background = new THREE.Color(isDaylight ? 0xf1f5f9 : 0x0f172a);
    ground.material.color.setHex(isDaylight ? 0xe2e8f0 : 0x1e293b);
    e.target.innerText = isDaylight ? 'Sky: Daylight' : 'Sky: Night';
  };
  document.getElementById('topBtn').onclick = () => { camera.position.set(0, modelSpan * 1.25, 0.01); controls.target.set(0, 0, 0); };
  document.getElementById('isoBtn').onclick = () => { camera.position.set(modelSpan * 0.7, modelSpan * 0.85, modelSpan * 0.75); controls.target.set(0, 0, 0); };

  function resize3D() {
    const w = view3d.clientWidth || window.innerWidth - 390;
    const h = view3d.clientHeight || window.innerHeight - 42;
    camera.aspect = w / h; camera.updateProjectionMatrix();
    renderer.setSize(w, h);
  }
  resize3D();
  window.addEventListener('resize', resize3D);
  let roomLabels = [];
  let interiorsGroup = null, showInteriors = true, interiorItems = [];
  const furnSel = document.getElementById('furnStyle');
  try { const fsv = localStorage.getItem('arch3d_furn'); if (fsv) furnSel.value = fsv; } catch (e) {}
  function setInteriors(items) {
    interiorItems = items || [];
    if (interiorsGroup) { scene.remove(interiorsGroup); }
    interiorsGroup = buildInteriors(THREE, interiorItems, furnSel.value);
    interiorsGroup.visible = showInteriors;
    scene.add(interiorsGroup);
    const has = interiorItems.length > 0;
    document.getElementById('interiorsBtn').style.display = has ? 'inline-block' : 'none';
    furnSel.style.display = has && showInteriors ? 'inline-block' : 'none';
  }
  furnSel.onchange = () => {
    try { localStorage.setItem('arch3d_furn', furnSel.value); } catch (e) {}
    setInteriors(interiorItems);
    updateShareLink();
  };
  document.getElementById('interiorsBtn').onclick = (e) => {
    showInteriors = !showInteriors;
    if (interiorsGroup) interiorsGroup.visible = showInteriors;
    e.target.innerText = showInteriors ? 'Interiors: ON' : 'Interiors: OFF';
    e.target.classList.toggle('active-tool', showInteriors);
    furnSel.style.display = showInteriors && interiorItems.length ? 'inline-block' : 'none';
  };
  document.getElementById('interiorsBtn').style.display = 'none';
  const walk = createWalkthrough({ THREE, PointerLockControls, camera, renderer, scene, orbit: controls, labelGroup,
    getModel: () => currentModel, getLabels: () => roomLabels, getInteriors: () => interiorsGroup });
  document.getElementById('walkBtn').onclick = () => { showTab('3d'); walk.start(); };
  window.__arch3d = { scene, camera, controls, walk };

  // ---- HD capture of the current 3D view ----
  let capturing = false;
  const capPanel = document.getElementById('capPanel');
  document.getElementById('captureBtn').onclick = () => {
    showTab('3d');
    capPanel.style.display = capPanel.style.display === 'block' ? 'none' : 'block';
    if (capPanel.style.display === 'block') document.getElementById('vidPanel').style.display = 'none';
  };
  document.getElementById('capClose').onclick = () => { capPanel.style.display = 'none'; };
  document.getElementById('capGo').onclick = async () => {
    if (!currentModel) return alert('Render a 3D model first.');
    if (walk.active()) return alert('Leave the walkthrough first (press Esc), then capture.');
    const width = parseInt(document.getElementById('capRes').value, 10);
    const status = document.getElementById('capStatus');
    const btn = document.getElementById('capGo');
    btn.disabled = true; capturing = true;
    status.textContent = 'Rendering… 0%';
    try {
      const { blob, width: W, height: H } = await captureHD({
        THREE, renderer, scene, camera, sunLight, ground, width,
        transparent: document.getElementById('capTransparent').checked,
        hideGround: document.getElementById('capNoGround').checked,
        onProgress: (f) => { status.textContent = `Rendering… ${Math.round(f * 100)}%`; },
      });
      const a = document.createElement('a');
      const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-');
      a.href = URL.createObjectURL(blob);
      a.download = `3D_view_${W}x${H}_${stamp}.png`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 30000);
      status.textContent = `Saved ${W} × ${H} px (${(blob.size / 1048576).toFixed(1)} MB).`;
    } catch (err) {
      status.textContent = 'Capture failed: ' + (err && err.message ? err.message : err) + ' Try a smaller size.';
    } finally {
      capturing = false; btn.disabled = false;
    }
  };
  // ---- Tower view: whole building stacked from the Building tab ----
  let towerGroup = null, towerOn = false, towerBase = [];
  const towerBtn = document.getElementById('towerBtn');
  const savedSun = { pos: sunLight.position.clone(), l: 0, r: 0, t: 0, b: 0, far: 0 };
  function refreshTowerMaterials() { towerBase.forEach((m) => applyMaterialsTo(m)); }
  function setFloorView(show) {
    if (currentModel) currentModel.visible = show;
    labelGroup.visible = show && showLabels;
    measureGroup.visible = show;
    if (interiorsGroup) interiorsGroup.visible = show && showInteriors;
  }
  function fitTower(h, span) {
    const c = sunLight.shadow.camera;
    Object.assign(savedSun, { l: c.left, r: c.right, t: c.top, b: c.bottom, far: c.far });
    const s = Math.max(span, h) * 0.75;
    c.left = -s; c.right = s; c.top = s; c.bottom = -s; c.far = Math.max(140, h * 4 + span * 2);
    c.updateProjectionMatrix();
    sunLight.position.set(span * 0.9 + 20, h + 40, span * 0.7 + 18);
    // fit the whole tower: bounding-sphere distance for the camera's field of view
    const r = 0.5 * Math.sqrt(h * h + 2 * span * span);
    const fov = THREE.MathUtils.degToRad(camera.fov);
    const fitH = r / Math.sin(fov / 2), fitW = r / Math.sin(Math.atan(Math.tan(fov / 2) * camera.aspect));
    const dist = Math.max(fitH, fitW) * 0.82;
    const dir = new THREE.Vector3(0.62, 0.30, 0.72).normalize();
    controls.target.set(0, h * 0.5, 0);
    camera.position.copy(controls.target).addScaledVector(dir, dist);
    controls.update();
  }
  function restoreSun() {
    const c = sunLight.shadow.camera;
    c.left = savedSun.l; c.right = savedSun.r; c.top = savedSun.t; c.bottom = savedSun.b; c.far = savedSun.far;
    c.updateProjectionMatrix();
    sunLight.position.copy(savedSun.pos);
  }
  async function towerOff() {
    if (towerGroup) { scene.remove(towerGroup); towerGroup = null; towerBase = []; }
    towerOn = false; restoreSun(); setFloorView(true);
    document.getElementById('measureHud').innerText = '';
    towerBtn.innerText = '🏢 Tower view'; towerBtn.classList.remove('active-tool');
    document.getElementById('isoBtn').click();
  }
  towerBtn.onclick = async () => {
    showTab('3d');
    if (towerOn) return towerOff();
    if (walk.active()) return alert('Leave the walkthrough first (press Esc).');
    towerBtn.disabled = true; towerBtn.innerText = '🏢 Building…';
    try {
      const lay = await (await fetch('/building/tower')).json();
      if (lay.status !== 'ok' || !lay.plans) throw new Error('Add the floor plans in the Building Estimate tab first (render a plan → Add plan).');
      const tg = await buildTower({
        THREE, loader, layout: lay, fallback: currentModel,
        applyMaterials: (m) => { towerBase.push(m); applyMaterialsTo(m); },
        makeTag: (a, b) => { const sp = makeRoomSprite(a, b); sp.scale.multiplyScalar(3); return sp; },
        onProgress: (f) => { towerBtn.innerText = `🏢 Loading ${Math.round(f * 100)}%`; },
      });
      // centre on the origin like the floor view
      const bx = new THREE.Box3().setFromObject(tg);
      const ctr = bx.getCenter(new THREE.Vector3());
      tg.position.x -= ctr.x; tg.position.z -= ctr.z;
      tg.userData.tags.visible = showLabels;
      towerGroup = tg; scene.add(tg);
      setFloorView(false);
      towerOn = true;
      const sz = bx.getSize(new THREE.Vector3());
      fitTower(lay.height, Math.max(sz.x, sz.z));
      towerBtn.innerText = '🏢 Floor view'; towerBtn.classList.add('active-tool');
      const miss = tg.userData.missing.length;
      if (miss) document.getElementById('measureHud').innerText = `${miss} plan part(s) have no stored 3D model (added before this update) — shown with the same floor model. Re-add them in the Building tab for their own model.`;
    } catch (err) {
      alert(err && err.message ? err.message : String(err));
      towerBtn.innerText = '🏢 Tower view';
    } finally { towerBtn.disabled = false; }
  };
  window.__arch3d.tower = () => towerGroup;

  // ---- Presentation video ----
  const vidPanel = document.getElementById('vidPanel');
  document.getElementById('videoBtn').onclick = () => {
    showTab('3d');
    const open = vidPanel.style.display !== 'block';
    vidPanel.style.display = open ? 'block' : 'none';
    if (open) { capPanel.style.display = 'none'; document.getElementById('vidPath').value = towerOn ? 'flyup' : 'showcase'; }
  };
  document.getElementById('vidClose').onclick = () => { vidPanel.style.display = 'none'; };
  document.getElementById('vidGo').onclick = async () => {
    const subject = towerOn ? towerGroup : currentModel;
    if (!subject) return alert('Render a 3D model first.');
    if (walk.active()) return alert('Leave the walkthrough first (press Esc).');
    const [W, H] = document.getElementById('vidRes').value.split('x').map(Number);
    const bx = new THREE.Box3().setFromObject(subject);
    const c = bx.getCenter(new THREE.Vector3()), sz = bx.getSize(new THREE.Vector3());
    const status = document.getElementById('vidStatus'), btn = document.getElementById('vidGo');
    btn.disabled = true; capturing = true; status.textContent = 'Rendering… 0%';
    const t0 = performance.now();
    try {
      const out = await recordVideo({
        THREE, renderer, scene, camera,
        box: { cx: c.x, cy: c.y, cz: c.z, sx: sz.x, sy: sz.y, sz: sz.z },
        path: document.getElementById('vidPath').value,
        seconds: parseInt(document.getElementById('vidSecs').value, 10), fps: 30, width: W, height: H,
        title: document.getElementById('vidTitle').value.trim(), subtitle: document.getElementById('vidSub').value.trim(),
        onProgress: (f, phase) => {
          status.textContent = phase === 'finishing'
            ? 'Finishing the MP4 file… (large 4K videos can take 1–3 minutes — keep this page open)'
            : `Rendering… ${Math.round(f * 100)}%`;
        },
      });
      const a = document.createElement('a');
      const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-');
      a.href = URL.createObjectURL(out.blob);
      a.download = `${towerOn ? 'Building' : 'Floor'}_3D_${out.height}p_${stamp}.${out.ext}`;
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 60000);
      status.textContent = `Saved ${out.width}×${out.height}, ${out.seconds.toFixed(0)} s, ${(out.blob.size / 1048576).toFixed(1)} MB ${out.ext.toUpperCase()} (made in ${((performance.now() - t0) / 1000).toFixed(0)} s).`;
    } catch (err) {
      status.textContent = 'Video failed: ' + (err && err.message ? err.message : err);
    } finally {
      capturing = false; btn.disabled = false; controls.update();
    }
  };

  const clock = new THREE.Clock();
  function animate() {
    requestAnimationFrame(animate);
    const dt = Math.min(clock.getDelta(), 0.1);
    if (capturing) return;                     // HD capture is drawing tiles
    if (walk.active()) walk.update(dt); else controls.update();
    renderer.render(scene, camera);
  }
  animate();

  function defaultRole(layerStr, allLayers) {
    const u = layerStr.toUpperCase();
    if (u.startsWith('DXF |')) {
      if (/\bWIN|WINDOW|SLIDER|VENT/.test(u)) return 'window';
      if (/\bDOOR\b|\bDR\b/.test(u)) return 'door';
      if (u.includes('PARAPET')) return 'ignore';
      if (u.includes('WALL') || u.includes('RCC') || u.includes('COL') || u.includes('SHEAR')) return 'wall';
      if (u.includes('TOILET') || u.includes('BATH') || u.includes('WC')) return 'sunk_05';
      if (u.includes('SITOUT') || u.includes('BALC') || u.includes('DECK')) return 'sunk_15';
      if (u.includes('WASH') || u.includes('UTIL')) return 'sunk_20';
      return 'ignore';
    }
    if (layerStr.startsWith('FILL | #007095') || layerStr.startsWith('FILL | #00bfff') ||
        layerStr.startsWith('STROKE | #00dd36') || layerStr.startsWith('STROKE | #7e00ff') ||
        layerStr.startsWith('FILL | #ff00ff') || layerStr.startsWith('STROKE | #ff00ff | w=0.6') ||
        layerStr.startsWith('STROKE | #ff0000') || layerStr.startsWith('STROKE | #b8725b') ||
        layerStr.startsWith('STROKE | #950000') || layerStr.startsWith('STROKE | #00ff00') ||
        layerStr.startsWith('STROKE | #2db800') || layerStr.startsWith('FILL | #b80000')) return 'wall';
    if (layerStr.startsWith('STROKE | #000000')) {
      const m = layerStr.match(/w=([0-9.]+)pt/);
      if (m && parseFloat(m[1]) >= 0.25) return 'wall';
    }
    if (layerStr.startsWith('STROKE | #0000ff') || layerStr.startsWith('STROKE | #dda56e')) return 'window';
    if (layerStr.startsWith('STROKE | #b80000') || layerStr.startsWith('STROKE | #ff007e') ||
        layerStr.startsWith('STROKE | #007095')) return 'door';
    if (layerStr.startsWith('FILL | #dbffb3')) return 'sunk_05';
    if (layerStr.startsWith('FILL | #ffe6ff') || layerStr.startsWith('FILL | #00ffff')) return 'sunk_15';
    if (layerStr.startsWith('FILL | #7edfff')) return 'sunk_20';
    return 'ignore';
  }

  document.getElementById('inspectBtn').onclick = async () => {
    const fileInput = document.getElementById('cadFile');
    if (!fileInput.files.length) return alert('Select a .pdf, .dwg or .dxf file first.');
    const fd = new FormData(); fd.append('file', fileInput.files[0]);
    const boxEl = document.getElementById('layerBox');
    boxEl.style.display = 'block';
    boxEl.innerText = /\.dwg$/i.test(fileInput.files[0].name) ? 'Converting DWG and finding the plans…' : 'Reading…';
    const res = await fetch('/inspect', { method: 'POST', body: fd });
    const data = await res.json();
    if (data.status !== 'ok') { boxEl.innerText = 'Error: ' + data.message; return; }
    showInspect(data.info);
  };

  // ---- CAD (DWG / DXF): pick one plan of a multi-sheet file, or crop an area on the preview ----
  let cadTf = null, cadLastPlan = null;
  async function cadSelect(body) {        // block Render while the server switches plan / crop
    const run = document.getElementById('runBtn');
    run.disabled = true;
    try {
      return await (await fetch('/cad/select', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) })).json();
    } finally { run.disabled = false; }
  }
  function showCadPlans(info) {
    const wrap = document.getElementById('cadPlanWrap'), sel = document.getElementById('cadPlanSel');
    const plans = info.plans || [];
    if (!plans.length) { wrap.style.display = 'none'; return; }
    wrap.style.display = 'block';
    sel.innerHTML = plans.map(p => `<option value="${p.id}">${p.title.replace(/[<>&]/g, '')}${p.floors > 1 ? ' — ' + p.floors + ' floors' : ''}${p.level === 'parking' ? ' (parking)' : ''}</option>`).join('')
      + (info.plan_id === null ? '<option value="" selected>Selected area (cropped)</option>' : '');
    if (info.plan_id !== null && info.plan_id !== undefined) { sel.value = info.plan_id; cadLastPlan = info.plan_id; }
    const mm = info.mm_per_unit, src = info.scale_source || '';
    const ok = src === 'dimensions' || src === 'entered';
    document.getElementById('cadPlanNote').innerHTML = `${plans.length} plan(s) found in the file. ` +
      `<span style="color:${ok ? '#93c5fd' : '#fbbf24'}">Scale (${src}): 1 unit = <b>${mm >= 1 ? +mm.toFixed(1) : +mm.toFixed(4)} mm</b>.</span>` +
      `<span style="display:flex;gap:4px;align-items:center;margin-top:4px;">1 unit = <input id="cadMm" type="number" step="any" value="${+mm.toFixed(4)}" style="width:90px;padding:3px 6px;"/> mm <button id="cadMmBtn" class="sec" type="button" style="width:auto;padding:3px 10px;margin:0;">Apply</button></span>` +
      (ok ? '' : '<span style="color:#fbbf24">No dimension strings in this plan — check one known length (e.g. a 1.0 m door) and enter the scale.</span>');
    document.getElementById('cadMmBtn').onclick = async () => {
      const v = parseFloat(document.getElementById('cadMm').value);
      if (!(v > 0)) return alert('Enter millimetres per drawing unit (e.g. 1, 10, 500, 1000).');
      const d = await cadSelect({ mm_per_unit: v });
      if (d.status !== 'ok') return alert(d.message);
      showInspect(d.info);
    };
  }
  document.getElementById('cadPlanSel').onchange = async (e) => {
    if (e.target.value === '') return;
    const boxEl = document.getElementById('layerBox'); boxEl.innerText = 'Loading plan…';
    const d = await cadSelect({ plan_id: parseInt(e.target.value) });
    if (d.status !== 'ok') { boxEl.innerText = 'Error: ' + d.message; return; }
    showInspect(d.info);
  };
  document.getElementById('cropApplyBtn').onclick = async () => {
    if (!cadTf || pts.length !== 2) return alert('Click two corners on the drawing first.');
    const toW = (p) => [cadTf.x0 + p.x / canvas.width * (cadTf.x1 - cadTf.x0), cadTf.y1 - p.y / canvas.height * (cadTf.y1 - cadTf.y0)];
    const a = toW(pts[0]), b = toW(pts[1]);
    const region = [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]), Math.max(a[1], b[1])];
    const boxEl = document.getElementById('layerBox'); boxEl.innerText = 'Cropping…';
    const d = await cadSelect({ region });
    if (d.status !== 'ok') { boxEl.innerText = 'Error: ' + d.message; return; }
    pts = []; showInspect(d.info);
  };
  document.getElementById('cropResetBtn').onclick = () => {
    const sel = document.getElementById('cadPlanSel');
    if (!sel.options.length) return;
    sel.value = cadLastPlan !== null ? cadLastPlan : sel.options[0].value;
    sel.onchange({ target: sel });
  };

  function showInspect(info) {
    const boxEl = document.getElementById('layerBox');
    const allLayers = info.layers;
    boxEl.innerHTML = '<b>Assign Layer Roles (Auto-Detected):</b><br/>' + allLayers.map(l => {
      let role = defaultRole(l.layer, allLayers);
      // colour list doesn't know this style, but its geometry looks like walls -> suggest Wall
      const auto = role === 'ignore' && l.suggested === 'wall';
      if (auto) role = 'wall';
      return `<div class="layer-row">
        <span class="layer-name" title="${l.layer}">
          <span class="swatch" style="background:${l.color}"></span>${l.layer} (${l.count})${auto ? ' <b style="color:#4ade80" title="' + (l.suggest_reason || '') + '">auto</b>' : ''}
        </span>
        <select class="role-sel" data-layer="${l.layer}">
          <option value="ignore" ${role==='ignore'?'selected':''}>Ignore</option>
          <option value="wall" ${role==='wall'?'selected':''}>Wall</option>
          <option value="window" ${role==='window'?'selected':''}>Window/Slider</option>
          <option value="door" ${role==='door'?'selected':''}>Door</option>
          <option value="sunk_05" ${role==='sunk_05'?'selected':''}>Sunk -0.05m</option>
          <option value="sunk_15" ${role==='sunk_15'?'selected':''}>Sunk -0.15m</option>
          <option value="sunk_20" ${role==='sunk_20'?'selected':''}>Sunk -0.20m</option>
        </select>
      </div>`;
    }).join('');

    const info_ = info, data = { info: info_ };
    document.getElementById('cropBar').style.display = data.info.mode === 'dxf' ? 'block' : 'none';
    document.getElementById('calBar').style.display = data.info.mode === 'dxf' ? 'none' : '';
    if (data.info.mode === 'pdf') {
      document.getElementById('cadPlanWrap').style.display = 'none';
      cadTf = null;
      pageW_pt = data.info.page_w_pt; pageH_pt = data.info.page_h_pt;
      pts = []; customMPerPt = 0.0;
      if (data.info.detected_scale) {
        document.getElementById('pdfScale').value = data.info.detected_scale;
        document.getElementById('calStatus').innerHTML = `<span style="color:#4ade80;">Scale read from ${data.info.detected_scale_n} dimension strings: <b>1:${data.info.detected_scale}</b> (title block may say otherwise — sheets plotted "fit to page" are common). Calibrate in 2D Tab to override.</span>`;
      } else if (pageW_pt > 1800) {
        document.getElementById('pdfScale').value = '100';
        document.getElementById('calStatus').innerHTML = '<span style="color:#fbbf24;">Could not read scale from dimensions — assumed 1:100. Verify with the 2D calibrator.</span>';
      }
      applyPlanTitle(data.info.plan_title);
      pdfImg.onload = () => { showTab('2d'); drawCanvas(); };
      pdfImg.src = '/preview.png?t=' + Date.now();
    } else {
      showCadPlans(data.info);
      applyPlanTitle(data.info.plan_title);
      cadTf = data.info.preview || null; pts = [];
      document.getElementById('calStatus').innerText = 'CAD mode: scale from the drawing\'s dimensions / units. Use the 2D tab to crop one tower or area.';
      if (cadTf) { pdfImg.onload = () => { showTab('2d'); drawCanvas(); }; pdfImg.src = '/preview.png?t=' + Date.now(); }
      else showTab('3d');
    }
  }

  function updateShareLink() {
    const wc = encodeURIComponent(document.getElementById('wallColor').value);
    const fs = encodeURIComponent(document.getElementById('floorStyle').value);
    const fu = encodeURIComponent(document.getElementById('furnStyle').value);
    document.getElementById('shareBtn').href = `/share.html?wall_color=${wc}&floor_style=${fs}&furn_style=${fu}`;
  }

  function applyRealisticMaterials() {
    updateShareLink();
    if (!currentModel) return;
    applyMaterialsTo(currentModel);
    if (towerGroup) refreshTowerMaterials();
  }
  function applyMaterialsTo(root) {
    const wallHex = document.getElementById('wallColor').value;
    const floorType = document.getElementById('floorStyle').value;
    const mainTex = floorType === 'oak' ? woodTex : (floorType === 'tile' ? ivoryTileTex : marbleTex);

    root.traverse((child) => {
      if (!child.isMesh) return;
      child.geometry.computeVertexNormals();
      const tag = (child.name + ' ' + (child.parent ? child.parent.name : '')).toLowerCase();

      if (tag.includes('walls_plaster')) {
        child.material = new THREE.MeshStandardMaterial({ color: wallHex, roughness: 0.88, metalness: 0.02, flatShading: true });
        child.castShadow = true; child.receiveShadow = true;
      } else if (tag.includes('window_frames')) {
        child.material = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.4, metalness: 0.4, flatShading: true });
        child.castShadow = true; child.receiveShadow = true;
      } else if (tag.includes('window_glass')) {
        child.material = new THREE.MeshStandardMaterial({
          color: 0x0ea5e9, transparent: true, opacity: 0.36,
          roughness: 0.08, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide
        });
        child.renderOrder = 200;
      } else if (tag.includes('doors_wood')) {
        child.material = new THREE.MeshStandardMaterial({ color: 0x8b5a2b, roughness: 0.55, flatShading: true });
        child.castShadow = true; child.receiveShadow = true;
      } else if (tag.includes('floor_main')) {
        applyWorldUVs(child);
        child.material = new THREE.MeshStandardMaterial({ map: mainTex, roughness: floorType === 'marble' ? 0.25 : 0.65, metalness: 0.04, flatShading: true });
        child.castShadow = false; child.receiveShadow = true;
      } else if (tag.includes('floor_wet')) {
        applyWorldUVs(child);
        child.material = new THREE.MeshStandardMaterial({ map: wetTileTex, roughness: 0.35, metalness: 0.05, flatShading: true });
        child.castShadow = false; child.receiveShadow = true;
      } else if (tag.includes('floor_sitout')) {
        applyWorldUVs(child);
        child.material = new THREE.MeshStandardMaterial({ map: deckTileTex, roughness: 0.82, metalness: 0.02, flatShading: true });
        child.castShadow = false; child.receiveShadow = true;
      }
    });
  }

  document.getElementById('wallColor').oninput = applyRealisticMaterials;
  document.getElementById('floorStyle').onchange = applyRealisticMaterials;

  document.getElementById('runBtn').onclick = async () => {
    const fileInput = document.getElementById('cadFile');
    if (!fileInput.files.length) return alert('Select a .pdf or .dxf file first.');

    const walls = [], windows = [], doors = [], s05 = [], s15 = [], s20 = [];
    document.querySelectorAll('.role-sel').forEach(sel => {
      if (sel.value === 'wall') walls.push(sel.dataset.layer);
      if (sel.value === 'window') windows.push(sel.dataset.layer);
      if (sel.value === 'door') doors.push(sel.dataset.layer);
      if (sel.value === 'sunk_05') s05.push(sel.dataset.layer);
      if (sel.value === 'sunk_15') s15.push(sel.dataset.layer);
      if (sel.value === 'sunk_20') s20.push(sel.dataset.layer);
    });

    const fd = new FormData();
    fd.append('file', fileInput.files[0]);
    fd.append('wall_height', document.getElementById('wallHeight').value);
    fd.append('pdf_scale', document.getElementById('pdfScale').value);
    fd.append('custom_m_per_pt', customMPerPt);
    fd.append('slab_thickness', document.getElementById('slabThick').value);
    fd.append('ext_opening_pct', document.getElementById('extOpenPct').value);
    fd.append('int_opening_pct', document.getElementById('intOpenPct').value);
    fd.append('num_floors', document.getElementById('numFloors').value);
    fd.append('contingency_pct', document.getElementById('contPct').value);
    fd.append('gst_pct', document.getElementById('gstPct').value);
    fd.append('include_provisional', document.getElementById('boqMode').value);
    fd.append('flats_per_floor', document.getElementById('flatsPerFloor').value || '0');
    fd.append('wall_structure', document.getElementById('wallStructure').value);
    fd.append('rcc_min_thick', (parseFloat(document.getElementById('rccMinMm').value) || 175) / 1000);
    fd.append('selected_walls', walls.join('||'));
    fd.append('selected_windows', windows.join('||'));
    fd.append('selected_doors', doors.join('||'));
    fd.append('selected_sunk_05', s05.join('||'));
    fd.append('selected_sunk_15', s15.join('||'));
    fd.append('selected_sunk_20', s20.join('||'));

    document.getElementById('audit').innerText = 'Extracting layout geometry, room labels & BOQ...';
    const res = await fetch('/convert', { method: 'POST', body: fd });
    const data = await res.json();
    if (data.status !== 'ok') { document.getElementById('audit').innerText = 'Error: ' + data.message; return; }

    const a = data.audit;
    const bs = data.boq ? data.boq.summary : null;
    lastPlanType = a.plan_type || 'floor';
    window.arch3dLastPlan = { type: lastPlanType, title: a.plan_title || null, gross: bs ? bs.gross_slab_sqm : 0,
                              flats: bs ? (bs.flats_per_floor || 1) : 1, floors: parseInt(document.getElementById('numFloors').value) || 1 };
    if (a.plan_type === 'flat' && document.getElementById('boqMode').value === '1') {
      document.getElementById('boqMode').value = '2';      // single flat: no lift / lobby share
      setTimeout(() => window.recalcBOQ(), 0);
    }
    document.getElementById('audit').innerHTML = `
      <b>3D Build &amp; BOQ Complete</b><br/>
      Plan Size: <b>${a.width_m} m × ${a.depth_m} m × ${a.height_m} m</b><br/>
      Rooms Labeled: <b>${a.rooms_labeled}</b> | Scale: <b>1:${a.effective_scale_1_to}</b><br/>
      ${bs ? `Net Floor: <b>${bs.net_carpet_sqm} m²</b> (${bs.net_carpet_sqft} sq.ft)` : ''}
      ${checksHtml(a.checks, true)}
      ${a.wall_structure_reason ? `<br/><span style="color:#93c5fd;">Walls: ${a.wall_structure_reason}</span>` : ''}
      ${(a.recess_removed_sqm || a.void_cut_sqm) ? `<br/><span style="color:#93c5fd;">Slab: −${a.recess_removed_sqm || 0} m² open façade recesses, −${a.void_cut_sqm || 0} m² shafts/ducts.</span>` : ''}
      ${a.rcc_marked_walls ? `<br/><span style="color:#93c5fd;">${a.rcc_marked_walls} X-marked shear / lift-core walls billed as RCC.</span>` : ''}
      ${a.openings_from_schedule && Object.keys(a.openings_from_schedule).length ? `<br/><span style="color:#93c5fd;">Openings from schedule: ${Object.entries(a.openings_from_schedule).map(([k,v]) => k + '×' + v).join(', ')}</span>` : ''}
      ${a.openings_tagged ? `<br/><span style="color:#93c5fd;">3D: ${a.openings_placed_3d} of ${a.openings_tagged} tagged doors/windows placed in their wall openings. Click <b>Walkthrough</b> to walk inside.</span>` : ''}
      ${a.openings_as_gaps ? `<br/><span style="color:#93c5fd;">Openings are drawn as gaps in the walls — opening % deductions not applied again (window allowance uses the gross façade).</span>` : ''}
      ${a.scale_warning ? `<br/><span style="color:#f87171;font-weight:600;">⚠ ${a.scale_warning}</span>` : ''}
    `;
    document.getElementById('dlBtn').style.display = 'block';
    document.getElementById('boqDlBtn').style.display = 'block';
    document.getElementById('shareBtn').style.display = 'block';
    const openBtn = document.getElementById('openClientBtn');
    openBtn.style.display = 'block';
    openBtn.onclick = () => {
      const wc = encodeURIComponent(document.getElementById('wallColor').value);
      const fs = encodeURIComponent(document.getElementById('floorStyle').value);
      const fu = encodeURIComponent(document.getElementById('furnStyle').value);
      window.open('/share.html?inline=1&wall_color=' + wc + '&floor_style=' + fs + '&furn_style=' + fu, '_blank');
    };
    updateShareLink();
    renderBoqPanel(data.boq);
    showTab('3d');
    clearMeasure();

    roomLabels = data.room_labels || [];
    setInteriors((data.audit && data.audit.interiors) || []);
    while (labelGroup.children.length) labelGroup.remove(labelGroup.children[0]);
    (data.room_labels || []).forEach(lbl => {
      const sp = makeRoomSprite(lbl.name, lbl.dim);
      sp.position.set(lbl.x, 1.85, -lbl.y);
      labelGroup.add(sp);
    });
    labelGroup.visible = showLabels;

    loader.load('/model.glb?t=' + Date.now(), (gltf) => {
      if (towerOn) towerOff();
      if (currentModel) scene.remove(currentModel);
      currentModel = gltf.scene;
      currentModel.rotation.x = -Math.PI / 2;
      applyRealisticMaterials();
      scene.add(currentModel);

      const box3 = new THREE.Box3().setFromObject(currentModel);
      const size = box3.getSize(new THREE.Vector3());
      modelSpan = Math.max(size.x, size.z, 15);
      const s = modelSpan * 0.75;
      sunLight.shadow.camera.left = -s; sunLight.shadow.camera.right = s;
      sunLight.shadow.camera.top = s; sunLight.shadow.camera.bottom = -s;
      sunLight.shadow.camera.updateProjectionMatrix();
      camera.position.set(modelSpan * 0.7, modelSpan * 0.85, modelSpan * 0.75);
      controls.target.set(0, 0, 0);
    });
  };

// ---------- Phone access: show this computer's Wi-Fi address(es) ----------
fetch('/api/lan').then((r) => r.json()).then((d) => {
  const el = document.getElementById('lanInfo');
  if (!el) return;
  if (location.hostname !== 'localhost' && location.hostname !== '127.0.0.1') { el.style.display = 'none'; return; }
  if (d.urls && d.urls.length) {
    el.innerHTML = 'Open on your phone (same Wi-Fi): ' + d.urls.map((u) => `<b>${u}</b>`).join(' or ');
  } else { el.style.display = 'none'; }
}).catch(() => {});

// ---------- Phone layout: sidebar becomes a slide-out panel ----------
const menuBtn = document.getElementById('menuBtn');
if (menuBtn) {
  menuBtn.onclick = (e) => { e.stopPropagation(); document.body.classList.toggle('panel-open'); };
  document.getElementById('main').addEventListener('click', () => document.body.classList.remove('panel-open'));
  document.getElementById('closePanel').onclick = () => document.body.classList.remove('panel-open');
  document.getElementById('runBtn').addEventListener('click', () => document.body.classList.remove('panel-open'));
}
