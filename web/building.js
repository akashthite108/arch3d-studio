// Copyright (c) 2026 Akash Thite. All rights reserved.
// Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
// Building Estimate tab: combine rendered plans (x floors), parking levels, foundation and allowances.
const root = () => document.getElementById('bldContainer');
const esc = (t) => String(t ?? '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const inr = (v) => '₹' + Math.round(v || 0).toLocaleString('en-IN');
const cr = (v) => '₹' + ((v || 0) / 1e7).toFixed(2) + ' Cr';
let B = null, saved = [], msg = '', msgBad = false;

async function api(url, method = 'GET', body) {
  const r = await fetch(url, { method, headers: body ? { 'Content-Type': 'application/json' } : {}, body: body ? JSON.stringify(body) : undefined });
  const d = await r.json().catch(() => ({ status: 'error', message: 'Server error' }));
  if (d.status === 'ok' && d.building) B = d.building;
  return d;
}
function say(t, bad) { msg = t; msgBad = !!bad; }

function planDefaults() {
  const p = window.arch3dLastPlan;
  if (!p) return null;
  const t = p.title || {};
  let name = 'Floor plan';
  if (t.count > 1) name = `Floors ${t.floors.join(', ')}`;
  else if (t.count === 1) name = `Floor ${t.floors[0]}`;
  else if (t.title) name = t.title.replace(/ FLOOR PLAN$/, '').slice(0, 60) || name;
  return { ...p, name, floors: t.count || p.floors || 1 };
}

function render() {
  const el = root(); if (!el || !B) return;
  const T = B.totals, P = planDefaults();
  const rows = B.parts.map(p => `
    <tr class="${p.status !== 'measured' ? 'prov' : ''}">
      <td><input class="nm" data-id="${p.id}" value="${esc(p.name)}" style="width:100%;min-width:180px;padding:3px 5px;"/>
          <div style="color:#94a3b8;font-size:10px;margin-top:2px;">${esc(p.note)}</div></td>
      <td><span class="bld-badge ${p.status}">${p.status}</span></td>
      <td>${p.kind === 'plan' ? `<input class="fl" type="number" min="1" max="200" data-id="${p.id}" value="${p.floors}"/>` : (p.levels ? p.levels + ' lvl' : '—')}</td>
      <td class="num">${p.gross_sqm ? p.gross_sqm.toLocaleString('en-IN') + ' m²' : '—'}</td>
      <td class="num">${p.area_sqm ? Math.round(p.area_sqm * 10.7639).toLocaleString('en-IN') : '—'}</td>
      <td class="num">${p.flats || '—'}</td>
      <td class="num">${inr(p.direct)}</td>
      <td class="num"><b>${inr(p.total)}</b></td>
      <td style="white-space:nowrap;">${p.kind === 'plan' ? `<label title="Mark as provisional (stand-in for a missing plan)" style="display:inline-flex;align-items:center;gap:4px;font-size:10px;white-space:nowrap;text-transform:none;letter-spacing:0;margin:0 6px 0 0;color:#cbd5e1;"><input type="checkbox" class="pv" data-id="${p.id}" style="width:auto;margin:0;" ${p.status === 'provisional' ? 'checked' : ''}/>prov.</label>` : ''}
          <button class="del" data-id="${p.id}" style="width:auto;padding:2px 8px;font-size:11px;background:#7f1d1d;">✕</button></td>
    </tr>`).join('');
  el.innerHTML = `
    <div class="bld-h">
      <h2>Building Estimate</h2>
      <label style="font-size:11px;color:#94a3b8;">Name<input id="bName" value="${esc(B.name)}" maxlength="60" style="width:200px;"/></label>
      <label style="font-size:11px;color:#94a3b8;">Contingency %<input id="bCont" type="number" step="0.5" value="${B.contingency_pct}" style="width:70px;"/></label>
      <label style="font-size:11px;color:#94a3b8;">GST %<input id="bGst" type="number" step="1" value="${B.gst_pct}" style="width:70px;"/></label>
      <button id="bSave" type="button" style="width:auto;">Save</button>
      <select id="bLoadSel" style="width:auto;"><option value="">Open saved…</option>${saved.map(n => `<option>${esc(n)}</option>`).join('')}</select>
      <button id="bNew" type="button" class="ghost" style="width:auto;background:transparent;border:1px solid #475569;">New</button>
      <a id="bXlsx" href="/building.xlsx" style="margin-left:auto;"><button type="button" style="width:auto;background:#16a34a;">Export Excel (.XLSX)</button></a>
    </div>
    <div class="bld-msg" style="color:${msgBad ? '#f87171' : '#4ade80'}">${esc(msg)}</div>
    <div class="bld-kpis">
      <div class="bld-kpi"><span>Total incl. GST</span><b>${cr(T.total)}</b><span>${inr(T.total)}</span></div>
      <div class="bld-kpi"><span>Floor area (plans)</span><b>${(T.area_sqft || 0).toLocaleString('en-IN')} sq.ft</b><span>${Math.round(T.area_sqm || 0).toLocaleString('en-IN')} m²</span></div>
      <div class="bld-kpi"><span>Cost / sq.ft</span><b>${T.cost_per_sqft ? '₹' + T.cost_per_sqft.toLocaleString('en-IN') : '—'}</b><span>all parts ÷ plan floor area</span></div>
      <div class="bld-kpi"><span>Flats</span><b>${T.flats || 0}</b><span>from the plans added</span></div>
      <div class="bld-kpi"><span>Measured from drawings</span><b>${T.measured_pct || 0}%</b><span>of the total cost</span></div>
    </div>
    <div style="overflow:auto;">
    <table class="bld-tbl"><thead><tr><th>Part</th><th>Status</th><th>Floors</th><th>Area / floor</th><th>Total sq.ft</th><th>Flats</th><th>Direct</th><th>Total incl. GST</th><th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="9" style="color:#94a3b8;padding:14px;">No parts yet. Render a plan, then use <b>Add the current plan</b> below. Repeat for each plan of the building.</td></tr>'}</tbody></table></div>

    <div class="bld-forms">
      <div class="est-box">
        <div class="est-h">Add the current plan <span>${P ? (P.type === 'parking' ? 'this is a parking level — use the parking form' : 'last rendered plan × floors') : 'render a plan first'}</span></div>
        <div class="g2">
          <label>Name<input id="pName" value="${esc(P ? P.name : '')}"/></label>
          <label>Floors this plan is used on<input id="pFloors" type="number" min="1" value="${P ? P.floors : 1}"/></label>
          <label>Total flats on these floors (optional)<input id="pFlats" type="number" min="0" placeholder="auto: flats/floor × floors"/></label>
          <label style="flex-direction:row;align-items:center;gap:6px;margin-top:14px;"><input id="pProv" type="checkbox" style="width:auto;"/> provisional (stand-in for a missing plan)</label>
        </div>
        <button id="pAdd" type="button" ${P ? '' : 'disabled'}>Add plan</button>
      </div>
      <div class="est-box">
        <div class="est-h">Add parking / basement / podium levels <span>structure from areas & column sizes</span></div>
        <div class="g2">
          <label>Name<input id="kName" value="Parking levels"/></label>
          <label>Levels<input id="kLv" type="number" min="1" max="10" value="1"/></label>
          <label>Area per level (m²)<input id="kArea" type="number" min="0" value="${P && P.type === 'parking' ? Math.round(P.gross) : ''}"/></label>
          <label>Slabs to cast / thickness (m)<span style="display:flex;gap:4px;"><input id="kSlabs" type="number" min="0" value="1" style="width:50%;"/><input id="kThk" type="number" step="0.01" value="0.20" style="width:50%;"/></span></label>
          <label>Total height of these levels (m)<input id="kH" type="number" step="0.05" value="3.3"/></label>
          <label>Columns (nos) / W × D (mm)<span style="display:flex;gap:4px;"><input id="kCn" type="number" min="0" value="0" style="width:34%;"/><input id="kCw" type="number" value="0" style="width:33%;"/><input id="kCd" type="number" value="0" style="width:33%;"/></span></label>
          <label>Shear-wall cross-section total (m²)<input id="kSw" type="number" step="0.01" min="0" value="0"/></label>
          <label>Shear-wall perimeter total (m)<input id="kSwP" type="number" step="0.1" min="0" value="0"/></label>
        </div>
        <button id="kAdd" type="button">Add parking levels</button>
      </div>
      <div class="est-box">
        <div class="est-h">Add foundation <span>from the footing layout</span></div>
        <div class="g2">
          <label>Footing / raft plan area (m²)<input id="fArea" type="number" min="0" value=""/></label>
          <label>Concrete volume (m³) — or leave 0<input id="fVol" type="number" min="0" value="0"/></label>
          <label>Average depth if no volume (m)<input id="fDep" type="number" step="0.05" value="1.2"/></label>
        </div>
        <button id="fAdd" type="button">Add foundation</button>
      </div>
      <div class="est-box">
        <div class="est-h">Add a terrace / recreational (amenity) floor <span>open deck + a few enclosed rooms</span></div>
        <div class="g2">
          <label>Name<input id="tName" value="Recreational floor"/></label>
          <label>Slab / deck area (m²)<input id="tArea" type="number" min="0" value="${P && P.type !== 'parking' ? Math.round(P.gross) : ''}"/></label>
          <label>Enclosed room area (m²)<input id="tEnc" type="number" min="0" value="0"/></label>
          <label>Room wall length (m) — or leave 0<input id="tPer" type="number" min="0" value="0"/></label>
          <label>Floor height (m)<input id="tH" type="number" step="0.05" value="4.5"/></label>
          <label>Shear-wall cross-section / perimeter<span style="display:flex;gap:4px;"><input id="tSw" type="number" step="0.01" min="0" value="0" style="width:50%;" title="m²"/><input id="tSwP" type="number" step="0.1" min="0" value="0" style="width:50%;" title="m"/></span></label>
          <label>Parapet length (m) — or leave 0<input id="tPar" type="number" min="0" value="0"/></label>
          <label>LMR + OHT lump sum (₹)<input id="tLmr" type="number" min="0" value="0"/></label>
          <label style="flex-direction:row;align-items:center;gap:6px;margin-top:14px;"><input id="tSlab" type="checkbox" checked style="width:auto;"/> cast a slab at this level</label>
        </div>
        <button id="tAdd" type="button">Add terrace / amenity floor</button>
      </div>
      <div class="est-box">
        <div class="est-h">Add a lump-sum allowance <span>for parts whose drawings are pending</span></div>
        <div class="g2">
          <label>Name<input id="aName" placeholder="e.g. Terrace + LMR / OHWT"/></label>
          <label>Amount (₹, before contingency & GST)<input id="aAmt" type="number" min="0"/></label>
        </div>
        <button id="aAdd" type="button">Add allowance</button>
      </div>
    </div>
    <p style="color:#94a3b8;font-size:11px;margin-top:14px;">Each plan is added with its current rates and item wording (apply your rate / spec set in the BOQ tab first). Orange rows are provisional or approximate. Excel keeps live formulas — change floors or rates there and totals update.</p>`;
  wire();
}

function wire() {
  const $ = (id) => document.getElementById(id);
  const num = (id) => parseFloat($(id).value) || 0;
  const after = async (d, ok) => { if (d.status === 'ok') say(ok); else say(d.message || 'Failed', true); render(); };
  $('bName').onchange = async () => after(await api('/building/settings', 'POST', { name: $('bName').value }), 'Renamed');
  $('bCont').onchange = async () => after(await api('/building/settings', 'POST', { contingency_pct: num('bCont') }), 'Updated');
  $('bGst').onchange = async () => after(await api('/building/settings', 'POST', { gst_pct: num('bGst') }), 'Updated');
  $('bSave').onclick = async () => { const d = await api('/building/save', 'POST', { name: $('bName').value }); if (d.status === 'ok') await loadSaved(); after(d, `Saved “${d.saved || ''}”`); };
  $('bLoadSel').onchange = async () => { if ($('bLoadSel').value) after(await api('/building/load', 'POST', { name: $('bLoadSel').value }), 'Opened'); };
  $('bNew').onclick = async () => { if (!B.parts.length || confirm('Start a new building? Unsaved parts are cleared.')) after(await api('/building/new', 'POST', {}), 'New building'); };
  $('pAdd').onclick = async () => after(await api('/building/add', 'POST', { kind: 'plan', name: $('pName').value, floors: num('pFloors'), flats_total: num('pFlats') || null, provisional: $('pProv').checked }), 'Plan added');
  $('kAdd').onclick = async () => after(await api('/building/add', 'POST', { kind: 'parking', name: $('kName').value, levels: num('kLv'), area_sqm: num('kArea'), slabs: num('kSlabs'), slab_thk: num('kThk'), height_total: num('kH'), cols_n: num('kCn'), col_w: num('kCw') / 1000, col_d: num('kCd') / 1000, sw_area: num('kSw'), sw_perim: num('kSwP') }), 'Parking added');
  $('fAdd').onclick = async () => after(await api('/building/add', 'POST', { kind: 'foundation', footing_area: num('fArea'), concrete_cum: num('fVol') || null, avg_depth: num('fDep') }), 'Foundation added');
  $('tAdd').onclick = async () => after(await api('/building/add', 'POST', { kind: 'terrace', name: $('tName').value, slab_area: num('tArea'), enclosed_area: num('tEnc'), enclosed_perim: num('tPer'), height: num('tH'), sw_area: num('tSw'), sw_perim: num('tSwP'), parapet_len: num('tPar'), lmr_oht: num('tLmr'), slab: $('tSlab').checked ? 1 : 0 }), 'Terrace / amenity floor added');
  $('aAdd').onclick = async () => after(await api('/building/add', 'POST', { kind: 'allowance', name: $('aName').value, amount: num('aAmt') }), 'Allowance added');
  document.querySelectorAll('#bldContainer input.fl').forEach(i => i.onchange = async () => after(await api('/building/update', 'POST', { id: i.dataset.id, floors: parseInt(i.value) || 1 }), 'Floors updated'));
  document.querySelectorAll('#bldContainer input.nm').forEach(i => i.onchange = async () => after(await api('/building/update', 'POST', { id: i.dataset.id, name: i.value }), 'Renamed'));
  document.querySelectorAll('#bldContainer input.pv').forEach(i => i.onchange = async () => after(await api('/building/update', 'POST', { id: i.dataset.id, provisional: i.checked }), 'Updated'));
  document.querySelectorAll('#bldContainer button.del').forEach(b => b.onclick = async () => { if (confirm('Remove this part?')) after(await api('/building/part/' + b.dataset.id, 'DELETE'), 'Removed'); });
}

async function loadSaved() { try { saved = (await (await fetch('/building/saved')).json()).names || []; } catch (e) { saved = []; } }

window.arch3dBuilding = { open: async () => { await loadSaved(); await api('/building'); msg = ''; render(); } };
