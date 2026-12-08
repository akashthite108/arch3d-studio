import base64
import csv
import io
import json
import math
import os
import re
import tempfile
from collections import Counter

import pymupdf
import trimesh
from fastapi import Body, FastAPI, File, Form, UploadFile
from boq_industrial import (
    boq_to_csv_bytes as ind_boq_csv,
    boq_to_printable_html,
    boq_to_xlsx_bytes,
    compute_industrial_boq,
    recalculate_boq_totals,
)
from fastapi.responses import HTMLResponse, JSONResponse, Response
from interiors import plan_interiors
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

try:
    import ezdxf
except ImportError:
    ezdxf = None

app = FastAPI(title="Arch3D Exact Studio v2.1 + BOQ")

INTERIORS_JS = r"""
// ---------------- Automatic interiors (low-poly furniture from the server's room layouts) ----------------
function buildInteriors(THREE, items) {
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
"""

WALK_JS = r"""
// ---------------- First-person walkthrough (shared by studio + client page) ----------------
function createWalkthrough(o) {
  const { THREE, PointerLockControls, camera, renderer, orbit } = o;
  const plc = new PointerLockControls(camera, renderer.domElement);
  const keys = {};
  const EYE = 1.6, SPEED = 1.6, RUN = 3.6, RADIUS = 0.28;
  const ray = new THREE.Raycaster();
  let active = false, saved = null, walls = [], labelsWereVisible = true;

  const hud = document.createElement('div');
  hud.style.cssText = 'position:fixed;bottom:18px;left:50%;transform:translateX(-50%);background:rgba(15,23,42,.88);color:#fff;padding:8px 14px;border-radius:8px;font:13px "Segoe UI",sans-serif;z-index:40;display:none;pointer-events:none;white-space:nowrap';
  hud.innerHTML = '<b>Walkthrough</b> &nbsp;W A S D / arrows: move &middot; mouse: look &middot; Shift: run &middot; Esc: exit';
  const dot = document.createElement('div');
  dot.style.cssText = 'position:fixed;left:50%;top:50%;width:6px;height:6px;margin:-3px 0 0 -3px;border-radius:50%;background:rgba(255,255,255,.85);box-shadow:0 0 2px #000;z-index:40;display:none;pointer-events:none';
  document.body.appendChild(hud); document.body.appendChild(dot);

  window.addEventListener('keydown', (e) => { keys[e.code] = true; });
  window.addEventListener('keyup', (e) => { keys[e.code] = false; });

  function collectWalls() {
    walls = [];
    const m = o.getModel(); if (!m) return;
    m.updateMatrixWorld(true);
    m.traverse((c) => {
      if (!c.isMesh) return;
      const tag = (c.name + ' ' + (c.parent ? c.parent.name : '')).toLowerCase();
      if (tag.includes('walls_plaster')) walls.push(c);   // doors & glass are walk-through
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
    if (o.labelGroup) o.labelGroup.visible = labelsWereVisible;
    if (saved) { camera.position.copy(saved.pos); camera.fov = saved.fov; camera.updateProjectionMatrix(); orbit.target.copy(saved.target); }
    orbit.enabled = true; orbit.update();
    if (o.onExit) o.onExit();
  });

  function start() {
    if (!o.getModel()) { alert('Render a 3D model first.'); return; }
    if (!('pointerLockElement' in document)) { alert('Walkthrough needs a desktop browser with a mouse.'); return; }
    collectWalls();
    saved = { pos: camera.position.clone(), target: orbit.target.clone(), fov: camera.fov };
    const p = startPoint();
    camera.position.copy(p); camera.fov = 70; camera.updateProjectionMatrix();
    camera.lookAt(p.x + 1, EYE, p.z);
    orbit.enabled = false;
    plc.lock();
  }

  function update(dt) {
    if (!active) return;
    const f = (keys.KeyW || keys.ArrowUp ? 1 : 0) - (keys.KeyS || keys.ArrowDown ? 1 : 0);
    const r = (keys.KeyD || keys.ArrowRight ? 1 : 0) - (keys.KeyA || keys.ArrowLeft ? 1 : 0);
    if (f || r) {
      const fwd = new THREE.Vector3(); camera.getWorldDirection(fwd); fwd.y = 0; fwd.normalize();
      const right = new THREE.Vector3().crossVectors(fwd, new THREE.Vector3(0, 1, 0)).normalize();
      const mv = fwd.multiplyScalar(f).add(right.multiplyScalar(r)).normalize()
                  .multiplyScalar(((keys.ShiftLeft || keys.ShiftRight) ? RUN : SPEED) * dt);
      const P = camera.position;
      if (Math.abs(mv.x) > 1e-6 && !blocked(P.x, P.z, Math.sign(mv.x), 0, Math.abs(mv.x))) P.x += mv.x;   // slide along walls
      if (Math.abs(mv.z) > 1e-6 && !blocked(P.x, P.z, 0, Math.sign(mv.z), Math.abs(mv.z))) P.z += mv.z;
    }
    camera.position.y = EYE;
  }
  return { start, update, active: () => active };
}
"""

LATEST_GLB = {"bytes": None, "labels": [], "audit": {}, "boq": None}
LATEST_PREVIEW = {"png": None, "page_w": 0.0, "page_h": 0.0}
PT_TO_METERS = 0.0254 / 72.0  # Exact: 1 PDF point = 1/72 inch
SQM_TO_SQFT = 10.7639104

ROOM_KEYWORDS = [
    "LIVING ROOM", "LIVING", "MASTER BEDROOM", "BEDROOM", "KITCHEN",
    "DINING", "TOILET", "WASH AREA", "SITOUT", "BALCONY", "WALK - IN",
    "WALK-IN", "WALK IN", "FOYER", "UTILITY", "STORE", "STUDY",
    "PUJA", "DRESS", "LOBBY", "PASSAGE", "TERRACE", "HALL", "BATH",
    "DRY BALCONY", "SERVICE SLAB", "TERRACE", "VERANDAH", "DRAWING ROOM", "LOUNGE"
]

# Universal Indian dimension regexes: meters (3.050x3.050), mm (3050x3050), ft-in (10'-6" x 12'-0")
DIM_M_REGEX = re.compile(r"(\d+\.\d{1,3})\s*[xX×]\s*(\d+\.\d{1,3})")
DIM_MM_REGEX = re.compile(r"\b(\d{4,5})\s*[xX×]\s*(\d{4,5})\b")
DIM_FT_REGEX = re.compile(
    r"(\d{1,2}\s*'\s*-?\s*\d{0,2}\s*\"?)\s*[xX×]\s*(\d{1,2}\s*'\s*-?\s*\d{0,2}\s*\"?)"
)


def parse_dimension_text(upper: str):
    """Returns (formatted_dim_string, remaining_text) without rounding off CAD numbers."""
    m = DIM_M_REGEX.search(upper)
    if m:
        d1, d2 = float(m.group(1)), float(m.group(2))
        if min(d1, d2) >= 0.60 and max(d1, d2) <= 25.0:
            return f"{m.group(1)} × {m.group(2)} m", DIM_M_REGEX.sub("", upper).strip(" -:")

    m_ft = DIM_FT_REGEX.search(upper)
    if m_ft:
        p1 = " ".join(m_ft.group(1).split())
        p2 = " ".join(m_ft.group(2).split())
        return f"{p1} × {p2}", DIM_FT_REGEX.sub("", upper).strip(" -:")

    m_mm = DIM_MM_REGEX.search(upper)
    if m_mm:
        d1, d2 = int(m_mm.group(1)), int(m_mm.group(2))
        if min(d1, d2) >= 600 and max(d1, d2) <= 25000:
            return f"{m_mm.group(1)} × {m_mm.group(2)} mm", DIM_MM_REGEX.sub("", upper).strip(" -:")

    return None, upper


def rgb_to_hex(rgb):
    if not rgb:
        return "#ffffff"
    return "#{:02x}{:02x}{:02x}".format(
        int(max(0, min(1, rgb[0])) * 255),
        int(max(0, min(1, rgb[1])) * 255),
        int(max(0, min(1, rgb[2])) * 255),
    )


def aci_to_hex(aci: int):
    palette = {
        1: "#ff0000", 2: "#ffff00", 3: "#00ff00", 4: "#00ffff",
        5: "#0000ff", 6: "#ff00ff", 7: "#e2e8f0", 8: "#808080", 9: "#c0c0c0",
    }
    return palette.get(aci, "#94a3b8")


def pdf_style_key(d):
    has_fill = d.get("fill") is not None
    w = round(float(d.get("width") or 0.0), 2)
    col = rgb_to_hex(d.get("fill") if has_fill else d.get("color"))
    kind = "FILL" if has_fill else "STROKE"
    return f"{kind} | {col} | w={w}pt", col


def extract_polys(geom):
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    return [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]


def is_real_wall(poly: Polygon, max_wall_thick: float) -> bool:
    if max_wall_thick <= 0:
        return True
    eroded = poly.buffer(-max_wall_thick / 2.0)
    return eroded.is_empty or eroded.area < 1e-4


def rect_dims(poly: Polygon):
    mrr = poly.minimum_rotated_rectangle
    if mrr.geom_type != "Polygon":
        return 0.0, 0.0
    coords = list(mrr.exterior.coords)
    if len(coords) < 4:
        return 0.0, 0.0
    d1 = math.hypot(coords[1][0] - coords[0][0], coords[1][1] - coords[0][1])
    d2 = math.hypot(coords[2][0] - coords[1][0], coords[2][1] - coords[1][1])
    return max(d1, d2), min(d1, d2)


def _is_frame_path(d, page_w: float, page_h: float) -> bool:
    """A drawing frame / viewport border: a few long, axis-aligned segments only.

    A floor plan exported as one path has many short segments, so it never matches.
    """
    items = d.get("items") or []
    if not items or len(items) > 16 or d.get("fill") is not None:
        return False
    for it in items:
        if it[0] == "re":
            r = it[1]
            if r.width < page_w * 0.4 or r.height < page_h * 0.4:
                return False
        elif it[0] == "l":
            p1, p2 = it[1], it[2]
            dx, dy = abs(p2.x - p1.x), abs(p2.y - p1.y)
            if dx > 0.5 and dy > 0.5:
                return False  # diagonal -> not a frame
            if max(dx, dy) < min(page_w, page_h) * 0.4:
                return False  # short segment -> part of a drawing
        elif it[0] == "qu":
            q = it[1].rect
            if q.width < page_w * 0.4 or q.height < page_h * 0.4:
                return False
        else:
            return False
    return True


def is_sheet_border_or_titleblock(rect, page_w: float, page_h: float, d=None) -> bool:
    """Filters out A0/A1 outer page frames, inner viewport frames and right-hand CAD title blocks."""
    if rect is None:
        return False
    if page_w > 1200 and rect.x0 > page_w * 0.87:
        return True
    # Anything spanning nearly the whole page in BOTH directions is the sheet frame.
    if rect.width > page_w * 0.85 and rect.height > page_h * 0.85:
        return True
    # A plain rectangle covering most of the page (e.g. a frame that stops above a bottom
    # title strip) is also a frame. Real plans drawn as a single path are kept because they
    # are made of many short segments.
    if d is not None and rect.width > page_w * 0.6 and rect.height > page_h * 0.6 and _is_frame_path(d, page_w, page_h):
        return True
    return False
    if page_w > 1200 and rect.x0 > page_w * 0.87:
        return True
    # A sheet frame spans nearly the whole page in BOTH directions. Large plans drawn as a
    # single path (common in CAD exports) can exceed 75% in one direction, so must be kept.
    if rect.width > page_w * 0.85 and rect.height > page_h * 0.85:
        return True
    return False


# Text that marks a real slab cut-out (shaft / duct / void). Only enclosed regions carrying
# one of these labels are removed from the slab; unlabelled rooms are never cut.
VOID_KEYWORDS = ("DUCT", "SHAFT", "OTS", "CUT OUT", "CUTOUT", "CUT-OUT", "VOID", "OPEN TO SKY")


def is_void_text(upper: str) -> bool:
    return any(k in upper for k in VOID_KEYWORDS)


def extract_void_markers_pdf(page, scale: float, page_w: float, page_h: float):
    pts = []
    for block in page.get_text("dict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            txt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            x0, y0, x1, y1 = line["bbox"]
            if not txt or (page_w > 1200 and x0 > page_w * 0.87):
                continue
            if is_void_text(" ".join(txt.upper().split())):
                pts.append((((x0 + x1) / 2.0) * scale, (page_h - (y0 + y1) / 2.0) * scale))
    return pts


# ===================== LABEL & FILE PARSERS =====================
def match_names_and_dims(names, dims, cx: float, cy: float):
    unique_names = []
    for n in names:
        if not any(
            u["name"] == n["name"] and math.hypot(u["x"] - n["x"], u["y"] - n["y"]) < 0.8
            for u in unique_names
        ):
            unique_names.append(n)

    labels = []
    for n in unique_names:
        best_dim = None
        best_dist = 1.8
        for d in dims:
            if d["used"]:
                continue
            dist = math.hypot(d["x"] - n["x"], d["y"] - n["y"])
            if dist < best_dist:
                best_dist = dist
                best_dim = d
        dim_str = ""
        if best_dim:
            best_dim["used"] = True
            dim_str = best_dim["text"]
        labels.append({
            "name": n["name"],
            "dim": dim_str,
            "x": n["x"] - cx,
            "y": n["y"] - cy,
        })
    return labels


def extract_room_labels(page, scale: float, page_w: float, page_h: float, cx: float, cy: float):
    names, dims = [], []
    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            txt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            if not txt:
                continue
            x0, y0, x1, y1 = line["bbox"]
            if page_w > 1200 and x0 > page_w * 0.87:
                continue
            upper = " ".join(txt.upper().split())
            mx = ((x0 + x1) / 2.0) * scale
            my = (page_h - (y0 + y1) / 2.0) * scale

            dim_str, rem = parse_dimension_text(upper)
            if dim_str:
                dims.append({"text": dim_str, "x": mx, "y": my, "used": False})
                for kw in ROOM_KEYWORDS:
                    if kw in rem:
                        names.append({"name": "Walk-In" if "WALK" in kw else kw.title(), "x": mx, "y": my})
                        break
                continue

            if "DUCT" in upper or "WIDE" in upper or "SUNK" in upper:
                continue
            for kw in ROOM_KEYWORDS:
                if kw == upper or (kw in upper and len(upper) <= len(kw) + 6):
                    clean_name = "Walk-In" if "WALK" in kw else kw.title()
                    names.append({"name": clean_name, "x": mx, "y": my})
                    break

    return match_names_and_dims(names, dims, cx, cy)


def extract_marked_voids_pdf(page, scale: float, page_w: float, page_h: float, markers):
    """Shafts drawn with a big X corner-to-corner (any layer, solid or dashed) and labelled
    DUCT / SHAFT / OTS: the outline through the X's endpoints is the void. Returns model polygons.

    Diagonal pieces are clustered; a cluster is an X when both diagonals of its minimum
    rectangle are covered by line work, the rectangle is mostly empty (thin lines, not hatch),
    it is at least 0.5 m wide and a void label sits inside."""
    if not markers:
        return []
    pieces = []   # (style, line)
    for d in page.get_drawings():
        r = d.get("rect")
        if r is not None and page_w > 1200 and r.x0 > page_w * 0.87:
            continue
        style = pdf_style_key(d)[0]
        for it in d.get("items", []):
            if it[0] != "l":
                continue
            p1, p2 = it[1], it[2]
            x1, y1, x2, y2 = p1.x * scale, (page_h - p1.y) * scale, p2.x * scale, (page_h - p2.y) * scale
            L = math.hypot(x2 - x1, y2 - y1)
            if L < 1e-6 or L > 15.0:
                continue
            ang = math.degrees(math.atan2(abs(y2 - y1), abs(x2 - x1)))
            if 8.0 < ang < 82.0:                          # diagonal
                pieces.append((style, LineString([(x1, y1), (x2, y2)])))
    if len(pieces) < 2:
        return []
    mk = [Point(m) for m in markers]
    # only bother with line work near a void label
    near = unary_union([m.buffer(12.0) for m in mk])
    by_style = {}
    for st, pc in pieces:
        if pc.intersects(near):
            by_style.setdefault(st, []).append(pc)
    clusters = []   # an X is drawn in one line style; never mix it with a neighbouring hatch
    for grp in by_style.values():
        clusters.extend(extract_polys(unary_union([pc.buffer(0.08, cap_style=3) for pc in grp])))
    voids = []
    for cl in clusters:
        rect = cl.minimum_rotated_rectangle
        if rect.geom_type != "Polygon":
            continue
        L, T = rect_dims(rect)
        if T < 0.5 or cl.area > 0.25 * rect.area:
            continue
        c = list(rect.exterior.coords)
        d1, d2 = LineString([c[0], c[2]]), LineString([c[1], c[3]])
        cov = lambda dg: dg.intersection(cl.buffer(0.05)).length / dg.length
        c1, c2 = cov(d1), cov(d2)
        # an X: one diagonal runs corner to corner; the other at least crosses (an L-shaped
        # shaft has its second diagonal ending short of the bounding-rectangle corner)
        if max(c1, c2) < 0.9 or min(c1, c2) < 0.25:
            continue
        shape = cl.convex_hull.buffer(-0.08, join_style=2)   # X endpoints = shaft corners
        if shape.is_empty or shape.geom_type != "Polygon":
            continue
        if any(shape.contains(m) for m in mk):
            voids.append(shape)
    return voids


OPENING_ROW = re.compile(r"\b([A-Z]{1,3}\d{0,2}[A-Z]?)\s*[-–:=]\s*(\d{3,4})\s*[xX×*]\s*(\d{3,4})\b")


def parse_openings(words, plan_xmax=None):
    """Doors / windows from the drawing's own Schedule of Openings + opening tags.

    words: [(x0, y0, x1, y1, text)] with y growing downward. The schedule rows look like
    'D - 1200 x 2425' / 'W4 - 1800 x 2125'; every tag in the plan ('D', 'W4' ...) is one opening.
    Returns {code: {"w": m, "h": m, "count": n, "kind": ...}} or {}."""
    rows = {}
    for w in words:
        rows.setdefault(round(((w[1] + w[3]) / 2.0) / 3.0), []).append(w)
    sched, sched_boxes = {}, []
    for k in sorted(rows):
        line_words = sorted(rows[k], key=lambda w: w[0])
        line = " ".join(w[4] for w in line_words).upper()
        for m in OPENING_ROW.finditer(line):
            code, wmm, hmm = m.group(1), int(m.group(2)), int(m.group(3))
            if 300 <= wmm <= 6000 and 300 <= hmm <= 3500:
                sched[code] = {"w": wmm / 1000.0, "h": hmm / 1000.0, "count": 0, "tags": []}
                for w in line_words:
                    if w[4].upper() == code:
                        sched_boxes.append((w[0], w[1]))
    if not sched:
        return {}
    for w in words:
        t = w[4].upper().strip()
        if t in sched and (w[0], w[1]) not in sched_boxes and (plan_xmax is None or w[0] <= plan_xmax):
            sched[t]["count"] += 1
            sched[t]["tags"].append(((w[0] + w[2]) / 2.0, (w[1] + w[3]) / 2.0))   # word coords, y down
    for code, o in sched.items():
        if code.startswith("LD"):
            o["kind"] = "lift"              # lift doors: by lift manufacturer
        elif code.startswith("FD"):
            o["kind"] = "fire"
        elif code.startswith("SD"):
            o["kind"] = "slider"            # glazed sliding door
        elif code.startswith(("W", "SW", "V", "KW", "BW")) or (o["h"] < 2.0 and not code.startswith("D")):
            o["kind"] = "window"
        else:
            o["kind"] = "door"
    return {c: o for c, o in sched.items() if o["count"] > 0}


def detect_dimension_scale(page):
    """Reads the drawing's own dimension strings (e.g. '3250' written on a dimension line)
    and fits paper length = value / scale + overshoot. Returns (scale_1_to, n_used) or
    (None, n). Catches PDFs plotted 'fit to sheet' whose title block still says 1:100."""
    import numpy as np

    words = [w for w in page.get_text("words") if re.fullmatch(r"\d{3,6}", w[4])]
    if len(words) < 12:
        return None, len(words)
    hz, vt = [], []
    for dr in page.get_drawings():
        for it in dr.get("items", []):
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            if abs(a.y - b.y) < 0.3 and abs(a.x - b.x) > 3:
                hz.append((min(a.x, b.x), max(a.x, b.x), a.y))
            elif abs(a.x - b.x) < 0.3 and abs(a.y - b.y) > 3:
                vt.append((min(a.y, b.y), max(a.y, b.y), a.x))
    vals, lens = [], []
    for w in words:
        v = int(w[4])
        if not 100 <= v <= 200000:
            continue
        cx, cy = (w[0] + w[2]) / 2.0, (w[1] + w[3]) / 2.0
        tw, th = w[2] - w[0], w[3] - w[1]
        if tw >= th:   # horizontal text sits just above its dimension line, centred on it
            cand = [x1 - x0 for x0, x1, y in hz if 0 < y - cy < th * 1.6 and abs((x0 + x1) / 2 - cx) < th]
        else:          # vertical text sits beside its dimension line
            cand = [y1 - y0 for y0, y1, x in vt if 0 < abs(x - cx) < tw * 1.6 and abs((y0 + y1) / 2 - cy) < tw]
        if cand:
            vals.append(v)
            lens.append(min(cand) / 72.0 * 25.4)  # paper mm
    if len(vals) < 12:
        return None, len(vals)
    v, mm = np.array(vals, float), np.array(lens, float)
    keep = np.ones(len(v), bool)
    k = c = 0.0
    for _ in range(6):  # robust weighted fit; long dimensions weigh more (less tick overshoot error)
        wts = np.sqrt(v[keep])
        A = np.vstack([v[keep], np.ones(keep.sum())]).T * wts[:, None]
        k, c = np.linalg.lstsq(A, mm[keep] * wts, rcond=None)[0]
        res = mm - (k * v + c)
        sig = np.median(np.abs(res[keep])) * 1.4826 + 1e-6
        keep = np.abs(res) < 3 * sig
    if k <= 0 or keep.sum() < 12 or keep.sum() < 0.6 * len(v):
        return None, int(keep.sum())
    return round(1.0 / k, 2), int(keep.sum())


def detect_wall_structure(text: str):
    """Reads the wall legend. Returns ("none", reason) when every wall type is labelled
    NON STRUCTURAL and nothing mentions RCC / shear walls / columns; else ("thickness", reason)."""
    # Work line by line: a legend entry can wrap ("100MM THK. PARAPET NON" / "STRUCTURAL WALLS"),
    # and PDF reading order may put other text between the two halves.
    lines = [" ".join(l.upper().replace("\xa0", " ").split()) for l in str(text or "").splitlines()]
    lines = [l for l in lines if l]
    t = " ".join(lines)
    orphan_non = sum(1 for l in lines if re.search(r"\bNON[\s-]*$", l))
    neg = pos = 0
    for l in lines:
        for m in re.finditer(r"(NON[\s-]*)?STRUCTURAL\s+WALL", l):
            if m.group(1):
                neg += 1
            elif m.start() == 0 and orphan_non > 0:   # continuation of a wrapped "... NON" line
                orphan_non -= 1
                neg += 1
            else:
                pos += 1
    rcc = re.search(r"SHEAR\s*WALL|R\.?\s?C\.?\s?C\.?\s*(WALL|COLUMN)|\bCOLUMNS?\b|\bMIVAN\b", t)
    if neg and not pos and not rcc:
        return "none", f"Legend lists {neg} wall type(s), all NON STRUCTURAL — those are billed as AAC; walls drawn with an X (shear / lift-core walls) are billed as RCC; columns come from the structural drawings."
    if rcc or pos:
        return "thickness", "Legend mentions structural/RCC walls — walls at or above the RCC thickness are billed as RCC."
    return "thickness", "No wall legend found — walls at or above the RCC thickness are billed as RCC."


def inspect_pdf(file_bytes: bytes):
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    page = doc[0]
    drawings = page.get_drawings()

    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False)
    LATEST_PREVIEW["png"] = pix.tobytes("png")
    LATEST_PREVIEW["page_w"] = float(page.rect.width)
    LATEST_PREVIEW["page_h"] = float(page.rect.height)

    style_counts = Counter()
    style_colors = {}
    for d in drawings:
        key, col = pdf_style_key(d)
        style_counts[key] += 1
        style_colors[key] = col

    layers = [
        {"layer": k, "count": v, "color": style_colors[k]}
        for k, v in style_counts.most_common(40)
    ]
    try:
        det_scale, det_n = detect_dimension_scale(page)
    except Exception:
        det_scale, det_n = None, 0
    ws, ws_reason = detect_wall_structure(page.get_text())
    return {
        "mode": "pdf",
        "wall_structure": ws,
        "wall_structure_reason": ws_reason,
        "detected_scale": det_scale,
        "detected_scale_n": det_n,
        "total_paths": len(drawings),
        "page_w_pt": LATEST_PREVIEW["page_w"],
        "page_h_pt": LATEST_PREVIEW["page_h"],
        "layers": layers,
    }


def inspect_dxf(file_bytes: bytes):
    if ezdxf is None:
        raise ValueError("ezdxf is not installed. Run: pip install ezdxf")
    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as tmp:
        tmp.write(file_bytes)
        tmp_path = tmp.name
    try:
        doc = ezdxf.readfile(tmp_path)
        msp = doc.modelspace()
        counts = Counter()
        colors = {}
        for e in msp:
            if e.dxftype() in ("LINE", "LWPOLYLINE", "POLYLINE", "HATCH"):
                lyr = e.dxf.layer
                counts[lyr] += 1
                if lyr not in colors:
                    layer_obj = doc.layers.get(lyr) if lyr in doc.layers else None
                    aci = getattr(layer_obj.dxf, "color", 7) if layer_obj else 7
                    colors[lyr] = aci_to_hex(aci)
        layers = [
            {"layer": f"DXF | {k}", "count": v, "color": colors[k]}
            for k, v in counts.most_common(45)
        ]
        LATEST_PREVIEW["png"] = None
        return {
            "mode": "dxf",
            "total_paths": sum(counts.values()),
            "page_w_pt": 0.0,
            "page_h_pt": 0.0,
            "layers": layers,
        }
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


def extrude_list(polys, z_bottom: float, z_top: float, rgba):
    meshes = []
    h = z_top - z_bottom
    if h <= 1e-4:
        return meshes
    for poly in polys:
        if poly.is_empty or poly.area < 1e-5:
            continue
        try:
            m = trimesh.creation.extrude_polygon(poly, height=h, engine="earcut")
            if z_bottom != 0.0:
                m.apply_translation([0.0, 0.0, z_bottom])
            m.visual.face_colors = rgba
            meshes.append(m)
        except Exception:
            continue
    return meshes


DOUBLE_LINE_MAX_WALL = 0.40  # widest gap between two parallel lines still treated as one wall (m)


def double_line_wall_faces(lines, max_wall_thick: float = DOUBLE_LINE_MAX_WALL):
    """Turns double-line wall drafting (two parallel edges) into solid wall polygons.

    1. Caps open wall ends: dangling line endpoints are paired with the nearest other
       dangling endpoint within one wall thickness (door / window jambs drawn open).
    2. Polygonizes the noded line network and keeps only the thin faces (wall cores);
       wide faces are rooms and are discarded.
    """
    from shapely.ops import polygonize
    from shapely.strtree import STRtree

    lines = [ln for ln in lines if ln.length > 1e-6]
    if not lines:
        return []
    tree = STRtree(lines)
    snap = 0.003
    dangles = []
    for i, ln in enumerate(lines):
        coords = list(ln.coords)
        if coords[0] == coords[-1]:
            continue
        for c in (coords[0], coords[-1]):
            p = Point(c)
            touching = [j for j in tree.query(p.buffer(snap)) if j != i and lines[j].distance(p) <= snap]
            if not touching:
                dangles.append(p)

    caps, used = [], set()
    pairs = []
    for i, p in enumerate(dangles):
        for j in range(i + 1, len(dangles)):
            d = p.distance(dangles[j])
            if 0.03 <= d <= max_wall_thick:
                pairs.append((d, i, j))
    for d, i, j in sorted(pairs):
        if i in used or j in used:
            continue
        used.update((i, j))
        caps.append(LineString([dangles[i], dangles[j]]))
    # Unpaired loose ends: close onto the nearest opposite wall line within one wall thickness.
    from shapely.ops import nearest_points
    for i, p in enumerate(dangles):
        if i in used:
            continue
        best, best_d = None, max_wall_thick
        for j in tree.query(p.buffer(max_wall_thick)):
            ln = lines[j]
            d = ln.distance(p)
            if 0.03 <= d <= best_d:
                best, best_d = ln, d
        if best is not None:
            caps.append(LineString([p, nearest_points(best, p)[0]]))

    thin = []
    for f in polygonize(unary_union(lines + caps)):
        if f.area > 1e-4 and is_real_wall(f, max_wall_thick) and _min_corner_angle(f) >= 20.0:
            thin.append(f)
    if len(thin) < 2:
        return thin
    # A real wall has rooms / outside on its long sides. Stair treads and stripe patterns are
    # thin faces stacked against OTHER thin faces along their long sides -> not walls.
    ttree = STRtree(thin)
    faces = []
    for i, f in enumerate(thin):
        shared = 0.0
        fb = f.boundary
        for j in ttree.query(f.buffer(0.002)):
            if j != i:
                shared += fb.intersection(thin[j].buffer(0.002)).length
        if shared / max(fb.length, 1e-9) <= 0.45:
            faces.append(f)
    return faces


def _split_crossing_symbols(lines, max_cross_deg: float = 35.0, max_wall_thick: float = 0.45):
    """Finds X symbols drawn on wall layers: two straight lines crossing in their interiors at a
    shallow angle (wall edges never do that).

    An X spanning a thin rectangle (<= 0.45 m wide) is the usual mark for an RCC shear / lift-core
    wall (often tagged SW / LW): it becomes a solid wall rectangle, flagged as RCC.
    A wide X (duct, cut-out, opening symbol) is dropped. Returns (remaining_lines, rcc_rects)."""
    from shapely.geometry import MultiPoint
    from shapely.strtree import STRtree

    two_pt = [i for i, ln in enumerate(lines) if len(ln.coords) == 2 and ln.length > 0.3]
    if len(two_pt) < 2:
        return lines, []
    sub = [lines[i] for i in two_pt]
    tree = STRtree(sub)
    drop, rects = set(), []
    for a_i, a in enumerate(sub):
        (ax0, ay0), (ax1, ay1) = a.coords
        for b_i in tree.query(a):
            if b_i <= a_i or two_pt[a_i] in drop or two_pt[b_i] in drop:
                continue
            bb = sub[b_i]
            if not a.crosses(bb):
                continue
            x = a.intersection(bb)
            if x.geom_type != "Point":
                continue
            if min(x.distance(Point(c)) for c in list(a.coords) + list(bb.coords)) < 0.05:
                continue
            (bx0, by0), (bx1, by1) = bb.coords
            ang = abs(math.degrees(math.atan2(ay1 - ay0, ax1 - ax0) - math.atan2(by1 - by0, bx1 - bx0))) % 180.0
            ang = min(ang, 180.0 - ang)
            if ang > max_cross_deg:
                continue
            drop.update((two_pt[a_i], two_pt[b_i]))
            hull = MultiPoint(list(a.coords) + list(bb.coords)).convex_hull
            if hull.geom_type == "Polygon":
                L, T = rect_dims(hull)
                if T <= max_wall_thick and L >= 0.3:
                    rects.append(hull.minimum_rotated_rectangle)
    return [ln for i, ln in enumerate(lines) if i not in drop], rects


def _drop_opening_symbols(lines, faces_u, tol_deg: float = 1.5):
    """Removes diagonal symbol lines (e.g. an X across a wall opening) that only connect
    two solid wall faces. Lines aligned with the plan grid (single-line walls) are kept."""
    if not lines or faces_u.is_empty:
        return lines
    # Dominant plan orientation from the solid wall faces' edges (angle mod 90, length-weighted)
    hist = {}
    for p in extract_polys(faces_u):
        c = list(p.exterior.coords)
        for a, b in zip(c, c[1:]):
            L = math.hypot(b[0] - a[0], b[1] - a[1])
            if L > 0.3:
                ang = round(math.degrees(math.atan2(b[1] - a[1], b[0] - a[0])) % 90.0, 1) % 90.0
                hist[ang] = hist.get(ang, 0.0) + L
    if not hist:
        return lines
    dom = max(hist, key=hist.get)
    edge = faces_u.buffer(0.005)
    kept = []
    for ln in lines:
        c = list(ln.coords)
        if len(c) == 2 and edge.contains(Point(c[0])) and edge.contains(Point(c[-1])):
            ang = math.degrees(math.atan2(c[1][1] - c[0][1], c[1][0] - c[0][0])) % 90.0
            dev = min(abs(ang - dom), 90.0 - abs(ang - dom))
            if dev > tol_deg:
                continue  # diagonal connector between wall faces -> opening symbol, not a wall
        kept.append(ln)
    return kept


def _min_corner_angle(poly: Polygon) -> float:
    """Sharpest corner of a polygon in degrees. Real wall faces have ~90° (or 45°) corners;
    slivers between crossing symbol lines (an X across an opening) have very acute tips."""
    best = 180.0
    for ring in [poly.exterior] + list(poly.interiors):
        c = list(ring.simplify(0.003).coords)[:-1]
        n = len(c)
        if n < 3:
            continue
        for i in range(n):
            ax, ay = c[i - 1][0] - c[i][0], c[i - 1][1] - c[i][1]
            bx, by = c[(i + 1) % n][0] - c[i][0], c[(i + 1) % n][1] - c[i][1]
            la, lb = math.hypot(ax, ay), math.hypot(bx, by)
            if la < 1e-9 or lb < 1e-9:
                continue
            cosv = max(-1.0, min(1.0, (ax * bx + ay * by) / (la * lb)))
            best = min(best, math.degrees(math.acos(cosv)))
    return best


def regularize_walls(walls_union):
    """Cleans wall solids so the 3D walls are smooth and wall faces are measured on true edges.

    - crumbs (< 0.02 m²) and slivers are dropped
    - revision clouds / symbols (compact, many-vertex outlines) and small wedges are dropped
    - pieces that are essentially rectangles become exact rectangles
    - other pieces (L / T / rings) get jagged edges straightened (2 cm tolerance)
    Jagged edges also inflate wall perimeters, i.e. plaster, skirting and masonry lengths.
    """
    out = []
    for p in extract_polys(walls_union):
        if p.area < 0.02:
            continue
        mrr = p.minimum_rotated_rectangle
        L, T = rect_dims(p)
        fill = p.area / mrr.area if mrr.area > 0 else 0.0
        simp = p.simplify(0.02, preserve_topology=True)
        n_vert = len(simp.exterior.coords) + sum(len(r.coords) for r in simp.interiors)
        aspect = L / T if T > 1e-6 else 99.0
        # revision cloud / symbol: compact, lots of vertices, mostly empty bounding rectangle
        if L < 2.0 and aspect < 2.5 and n_vert > 40 and fill < 0.5:
            continue
        # small sharp wedge (left from symbol lines)
        if p.area < 0.6 and _min_corner_angle(simp) < 20.0:
            continue
        if fill >= 0.9 and not p.interiors:
            out.append(mrr)               # essentially a rectangle -> exact rectangle
        else:
            cp = simp if simp.is_valid else simp.buffer(0)
            out.extend(extract_polys(cp))
    if not out:
        return walls_union
    merged = unary_union(out)
    merged = merged if merged.is_valid else merged.buffer(0)
    # Opening (erode + dilate, 3 cm): removes ribbons thinner than 6 cm that are glued to walls
    # (revision clouds, leader / symbol line work). Real walls are >= 75 mm and survive intact.
    opened = merged.buffer(-0.03, join_style=2).buffer(0.03, join_style=2)
    if not opened.is_empty and opened.area > 0.9 * merged.area:
        merged = unary_union([p for p in extract_polys(opened) if p.area >= 0.02])
    return merged


def find_wall_gaps(walls_union, min_w: float = 0.45, max_w: float = 3.2, max_thick: float = 0.45):
    """Wall openings = pairs of wall-end faces (jambs) that face each other across a gap.

    Each jamb is a short edge (<= max_thick) of a wall solid. Two jambs form an opening when they
    are parallel, face each other, line up (lateral offset < 8 cm) and the gap between is clear.
    Returns [{"c": (x, y), "u": (ux, uy) along the wall, "w": width, "t": wall thickness, "poly": rect}]."""
    from shapely.prepared import prep

    jambs = []
    for p in extract_polys(walls_union):
        pp = prep(p)
        for ring in [p.exterior] + list(p.interiors):
            c = list(ring.coords)
            for (x0, y0), (x1, y1) in zip(c, c[1:]):
                L = math.hypot(x1 - x0, y1 - y0)
                if not 0.05 <= L <= max_thick:
                    continue
                ex, ey = (x1 - x0) / L, (y1 - y0) / L
                mx, my = (x0 + x1) / 2.0, (y0 + y1) / 2.0
                nx, ny = -ey, ex
                if pp.contains(Point(mx + nx * 0.01, my + ny * 0.01)):
                    nx, ny = -nx, -ny                  # normal points out of the wall, into the gap
                jambs.append((mx, my, nx, ny, ex, ey, L))
    from shapely.strtree import STRtree

    parts = extract_polys(walls_union)
    tree = STRtree(parts)
    walls_p = prep(walls_union.buffer(-0.005))

    def hit_dist(ox, oy, nx, ny):
        ray = LineString([(ox + nx * 0.004, oy + ny * 0.004), (ox + nx * max_w, oy + ny * max_w)])
        best = None
        for k in tree.query(ray):
            x = parts[k].intersection(ray)
            if x.is_empty:
                continue
            d = Point(ox, oy).distance(x)
            best = d if best is None or d < best else best
        return best

    # Wall directions that matter in this plan (angle mod 180, length-weighted, >= 3% of edges).
    hist = {}
    tot = 0.0
    for p in parts:
        c = list(p.exterior.coords)
        for (x0, y0), (x1, y1) in zip(c, c[1:]):
            Lg = math.hypot(x1 - x0, y1 - y0)
            if Lg > 0.2:
                a = int(round(math.degrees(math.atan2(y1 - y0, x1 - x0)) % 180.0)) % 180
                hist[a] = hist.get(a, 0.0) + Lg
                tot += Lg
    wall_dirs = [a for a, v in hist.items() if tot > 0 and v >= 0.03 * tot]

    def along_walls(ux, uy):
        a = math.degrees(math.atan2(uy, ux)) % 180.0
        return not wall_dirs or any(min(abs(a - d), 180 - abs(a - d)) <= 2.0 for d in wall_dirs)

    gaps = []
    seen = []
    for mx, my, nx, ny, ex, ey, L in jambs:
        if not along_walls(nx, ny):
            continue                                   # stray odd-angled bit, not a wall end
        # three parallel sight lines across the gap from this wall end; an opening is where all
        # three hit a wall at the same distance (works against a corner wall face too)
        ds = [hit_dist(mx + ex * s_ * L, my + ey * s_ * L, nx, ny) for s_ in (-0.35, 0.0, 0.35)]
        if any(d is None for d in ds):
            continue
        w = sorted(ds)[1]
        if not min_w <= w <= max_w or max(ds) - min(ds) > 0.06:
            continue
        cx, cy = mx + nx * w / 2.0, my + ny * w / 2.0
        if any(math.hypot(cx - sx, cy - sy) < 0.25 for sx, sy in seen):
            continue                                   # same opening seen from its other jamb
        ux, uy = nx, ny
        vx, vy = -uy, ux
        hw, ht = w / 2.0, L / 2.0
        rect = Polygon([(cx - ux * hw - vx * ht, cy - uy * hw - vy * ht), (cx + ux * hw - vx * ht, cy + uy * hw - vy * ht),
                        (cx + ux * hw + vx * ht, cy + uy * hw + vy * ht), (cx - ux * hw + vx * ht, cy - uy * hw + vy * ht)])
        if walls_p.intersects(rect.buffer(-0.02)):
            continue
        seen.append((cx, cy))
        gaps.append({"c": (cx, cy), "u": (ux, uy), "w": w, "t": L, "poly": rect})
    return gaps


def place_openings_3d(walls_union, openings, wall_height: float, footprint=None):
    """Matches every schedule tag (D, W4, SD2 ...) to the nearest wall opening of the right width
    and builds its 3D parts. Returns dict of mesh lists + placement counts."""
    out = {"walls": [], "frames": [], "glass": [], "doors": [], "placed": 0, "tagged": 0}
    if not openings:
        return out
    gaps = find_wall_gaps(walls_union)
    out["gaps"] = gaps
    # Windows / sliders must look OUT: a 3 m sight line square to the opening, on at least one
    # side, leaves the slab (façade, service slab, shaft) without hitting a wall.
    if footprint is not None and not footprint.is_empty:
        from shapely.prepared import prep
        fp_p, w_p = prep(footprint.buffer(0.01)), prep(walls_union.buffer(-0.005))
        for g in gaps:
            (cx, cy), (ux, uy), t = g["c"], g["u"], g["t"]
            vx, vy = -uy, ux
            ext = False
            for sgn in (1, -1):
                sx, sy = cx + sgn * vx * (t / 2 + 0.02), cy + sgn * vy * (t / 2 + 0.02)
                ex_, ey_ = cx + sgn * vx * 3.0, cy + sgn * vy * 3.0
                ray = LineString([(sx, sy), (ex_, ey_)])
                if not w_p.intersects(ray) and not fp_p.contains(ray):
                    ext = True
            g["external"] = ext
            # a doorway needs open floor on BOTH sides (0.6 m clear, inside the slab)
            clear = True
            for sgn in (1, -1):
                sx, sy = cx + sgn * vx * (t / 2 + 0.02), cy + sgn * vy * (t / 2 + 0.02)
                ray = LineString([(sx, sy), (cx + sgn * vx * (t / 2 + 0.6), cy + sgn * vy * (t / 2 + 0.6))])
                if w_p.intersects(ray):
                    clear = False
            g["door_ok"] = clear
    taken = set()
    WALL, FRAME, GLASS, WOOD = [242, 238, 230, 255], [45, 55, 68, 255], [14, 165, 233, 120], [139, 90, 43, 255]
    jobs = []
    for code, o in openings.items():
        if o.get("kind") == "lift":
            continue
        for tx, ty in o.get("tags_m", []):
            jobs.append((o, tx, ty))
    out["unplaced"] = []
    out["tagged"] = len(jobs)
    # match tags to gaps: nearest gap of compatible width, closest pairs first
    pairs = []
    for k, (o, tx, ty) in enumerate(jobs):
        for g_i, g in enumerate(gaps):
            # schedule sizes are frame sizes; the opening drawn in the wall is often larger
            # (fins, jambs, frame allowances) -> generous upward, tighter downward
            slack = 0.35 if o["kind"] in ("door", "fire") else 0.7
            if o["kind"] in ("window", "slider") and g.get("external") is False:
                continue
            if o["kind"] in ("door", "fire") and g.get("door_ok") is False:
                continue
            if not (0.75 * o["w"] <= g["w"] <= o["w"] + slack) or g["t"] < 0.04:
                continue
            d = math.hypot(g["c"][0] - tx, g["c"][1] - ty)
            if d <= 4.0:
                # nearest opening whose size fits: every 10 cm of width mismatch costs 15 cm
                pairs.append((d + 1.5 * abs(g["w"] - o["w"]), k, g_i))
    done = set()
    for d, k, g_i in sorted(pairs):
        if k in done or g_i in taken:
            continue
        done.add(k)
        taken.add(g_i)
        o, g = jobs[k][0], gaps[g_i]
        out["placed"] += 1
        out.setdefault("matches", []).append((o["kind"], (jobs[k][1], jobs[k][2]), g["poly"]))
        (cx, cy), (ux, uy), w, t = g["c"], g["u"], g["w"], g["t"]
        vx, vy = -uy, ux
        rect = g["poly"]
        kind = o["kind"]
        if kind in ("door", "fire"):
            head = min(o["h"], wall_height - 0.05)
            out["walls"] += extrude_list([rect], head, wall_height, WALL)               # lintel / wall above door
            # open leaf at 90°, hinged on one jamb, swung to the +v side
            hx, hy = cx - ux * w / 2.0, cy - uy * w / 2.0
            lw = w * 0.95
            leaf = Polygon([(hx, hy), (hx + ux * 0.045, hy + uy * 0.045),
                            (hx + ux * 0.045 + vx * lw, hy + uy * 0.045 + vy * lw), (hx + vx * lw, hy + vy * lw)])
            out["doors"] += extrude_list([leaf], 0.0, min(head, 2.4), WOOD)
            if kind == "fire":
                out["frames"] += extrude_list([rect.difference(rect.buffer(-0.035, join_style=2))], 0.0, head, FRAME)
        else:
            head = min(max(o["h"], 2.1), wall_height - 0.05) if kind == "slider" or o["h"] >= 2.0 else 2.1
            sill = max(0.0, head - o["h"])
            if sill > 0.01:
                out["walls"] += extrude_list([rect], 0.0, sill, WALL)                  # wall below the sill
            out["walls"] += extrude_list([rect], head, wall_height, WALL)              # lintel above
            def strip(c_u, half_u, half_v):
                """rectangle centred at offset c_u along the wall, half sizes along u / v"""
                px, py = cx + ux * c_u, cy + uy * c_u
                return Polygon([(px - ux * half_u - vx * half_v, py - uy * half_u - vy * half_v),
                                (px + ux * half_u - vx * half_v, py + uy * half_u - vy * half_v),
                                (px + ux * half_u + vx * half_v, py + uy * half_u + vy * half_v),
                                (px - ux * half_u + vx * half_v, py - uy * half_u + vy * half_v)])
            fw = 0.04                                                                  # frame section
            out["frames"] += extrude_list([strip(-w / 2 + fw / 2, fw / 2, 0.03), strip(w / 2 - fw / 2, fw / 2, 0.03)], sill, head, FRAME)   # jambs
            out["frames"] += extrude_list([strip(0.0, w / 2, 0.03)], sill, sill + fw, FRAME)        # bottom rail
            out["frames"] += extrude_list([strip(0.0, w / 2, 0.03)], head - fw, head, FRAME)        # top rail
            out["glass"] += extrude_list([strip(0.0, w / 2 - fw, 0.01)], sill + fw, head - fw, GLASS)
            n_mull = int(w // 1.2)                                                    # mullions every ~1.2 m
            for m in range(1, n_mull + 1):
                out["frames"] += extrude_list([strip(-w / 2 + w * m / (n_mull + 1), 0.02, 0.03)], sill + fw, head - fw, FRAME)
    out["unplaced"] = [(jobs[k][0]["kind"], (jobs[k][1], jobs[k][2])) for k in range(len(jobs)) if k not in done]
    return out


def build_3d_scene_from_geometry(
    rcc_polygons,
    masonry_lines,
    toilet_floors,
    wash_floors,
    sitout_floors,
    wall_height: float,
    line_thickness: float,
    seal_radius: float,
    effective_scale: float,
    label_builder,
    window_lines=None,
    door_leaf_lines=None,
    slab_thickness: float = 0.15,
    ext_opening_pct: float = 18.0,
    int_opening_pct: float = 12.0,
    void_markers=None,
    void_polys=None,
    openings=None,
    flats_per_floor: int = 0,
    wall_structure: str = "thickness",
    rcc_min_thick: float = 0.175,
    structure_note: str = "",
):
    window_lines = window_lines or []
    door_leaf_lines = door_leaf_lines or []
    wall_polys = list(rcc_polygons)
    rcc_marked = []   # walls the drawing marks as RCC (X inside the wall outline)
    if masonry_lines:
        hatch_lines, straight_lines = [], []
        for ln in masonry_lines:
            coords = list(ln.coords)
            is_hatch = False
            if len(coords) == 2:
                dx = abs(coords[1][0] - coords[0][0])
                dy = abs(coords[1][1] - coords[0][1])
                ang = math.degrees(math.atan2(dy, dx)) if (dx + dy) > 1e-6 else 0.0
                if 15.0 <= ang <= 75.0 and ln.length < 0.65:
                    is_hatch = True
            if is_hatch:
                hatch_lines.append(ln)
            else:
                straight_lines.append(ln)

        if hatch_lines:
            hatch_raw = unary_union([ln.buffer(0.06, cap_style=2, join_style=2) for ln in hatch_lines])
            for cluster in extract_polys(hatch_raw):
                length, thick = rect_dims(cluster)
                if length >= 0.30 and thick <= 0.60:
                    wall_polys.append(cluster.minimum_rotated_rectangle)
                elif cluster.area >= 0.05:
                    wall_polys.append(cluster.simplify(0.05, preserve_topology=True))

        if straight_lines:
            straight_lines, x_walls = _split_crossing_symbols(straight_lines)
            if x_walls:
                rcc_marked.extend(x_walls)
                wall_polys.extend(x_walls)
        if straight_lines:
            # Double-line walls -> exact solid faces; their edge lines need no thin strip.
            dl_faces = double_line_wall_faces(straight_lines)
            if dl_faces:
                wall_polys.extend(dl_faces)
                faces_u = unary_union(dl_faces)
                covered = faces_u.buffer(0.003)
                straight_lines = [ln for ln in straight_lines if not covered.contains(ln)]
                straight_lines = _drop_opening_symbols(straight_lines, faces_u)
        if straight_lines:
            # Remaining single-line walls / near-miss linework: legacy thin-strip + seal.
            mas_raw = unary_union([ln.buffer(line_thickness / 2.0, cap_style=2, join_style=2) for ln in straight_lines])
            if not mas_raw.is_empty:
                r = max(seal_radius, 0.09)
                mas_raw = mas_raw.buffer(r, join_style=2).buffer(-r, join_style=2)
                mas_raw = mas_raw.simplify(0.005, preserve_topology=True)
                if not mas_raw.is_valid:
                    mas_raw = mas_raw.buffer(0)
            wall_polys.extend(extract_polys(mas_raw))

    if not wall_polys:
        raise ValueError("No valid wall geometry extracted. Assign at least one Wall layer.")

    walls_union = unary_union(wall_polys)
    if not walls_union.is_valid:
        walls_union = walls_union.buffer(0)
    clean_walls = []
    for p in extract_polys(walls_union):
        holes = [r for r in p.interiors if Polygon(r).area >= 0.05]
        cp = Polygon(p.exterior, holes).simplify(0.005, preserve_topology=True)
        if not cp.is_valid:
            cp = cp.buffer(0)
        clean_walls.extend(extract_polys(cp))
    if clean_walls:
        walls_union = unary_union(clean_walls)
    walls_union = regularize_walls(walls_union)

    win_sills, win_headers, win_frames, win_glass = [], [], [], []
    window_count = 0
    if window_lines:
        wbox = box(*walls_union.bounds).buffer(0.5)
        window_lines = [ln for ln in window_lines if wbox.intersects(ln)]
        win_raw = unary_union([ln.buffer(0.055, cap_style=2, join_style=2) for ln in window_lines])
        for cluster in extract_polys(win_raw):
            length, thick = rect_dims(cluster)
            if length >= 0.25:
                mrr = cluster.minimum_rotated_rectangle
                window_count += 1
                is_slider = length > 1.85
                sill_h = 0.0 if is_slider else 0.90
                head_h = 2.15 if is_slider else 2.10
                if sill_h > 0:
                    win_sills.append(mrr)
                win_headers.append((mrr, head_h))

                frame_poly = mrr.buffer(-0.015, join_style=2)
                glass_poly = mrr.buffer(-0.045, join_style=2)
                if not frame_poly.is_empty:
                    win_frames.append((frame_poly, sill_h, head_h))
                if not glass_poly.is_empty:
                    win_glass.append((glass_poly, sill_h + 0.04, head_h - 0.04))

    door_polys = []
    if door_leaf_lines:
        door_raw = unary_union([ln.buffer(0.022, cap_style=2, join_style=2) for ln in door_leaf_lines])
        for dp in extract_polys(door_raw):
            length, thick = rect_dims(dp)
            if 0.62 <= length <= 1.30 and thick <= 0.14:
                door_polys.append(dp.minimum_rotated_rectangle)

    wall_meshes = extrude_list(extract_polys(walls_union), 0.0, wall_height, [242, 238, 230, 255])
    sill_meshes = extrude_list(win_sills, 0.0, 0.90, [242, 238, 230, 255])
    header_meshes = []
    for poly, head_h in win_headers:
        header_meshes.extend(extrude_list(extract_polys(poly), head_h, wall_height, [242, 238, 230, 255]))

    frame_meshes = []
    for poly, z0, z1 in win_frames:
        frame_meshes.extend(extrude_list(extract_polys(poly), z0, z0 + 0.04, [45, 55, 68, 255]))
        frame_meshes.extend(extrude_list(extract_polys(poly), z1 - 0.04, z1, [45, 55, 68, 255]))
        rim = poly.difference(poly.buffer(-0.03, join_style=2))
        frame_meshes.extend(extrude_list(extract_polys(rim), z0, z1, [45, 55, 68, 255]))

    glass_meshes = []
    for poly, z0, z1 in win_glass:
        glass_meshes.extend(extrude_list(extract_polys(poly), z0, z1, [14, 165, 233, 120]))
        minx, miny, maxx, maxy = poly.bounds
        span_x, span_y = maxx - minx, maxy - miny
        if max(span_x, span_y) > 1.85:
            if span_x >= span_y:
                mid_x = (minx + maxx) / 2.0
                mullion = box(mid_x - 0.02, miny, mid_x + 0.02, maxy)
            else:
                mid_y = (miny + maxy) / 2.0
                mullion = box(minx, mid_y - 0.02, maxx, mid_y + 0.02)
            frame_meshes.extend(extrude_list([mullion], z0, z1, [45, 55, 68, 255]))

    door_meshes = extrude_list(door_polys, 0.0, 2.10, [139, 90, 43, 255])
    if openings:
        # schedule-placed openings (below) replace the layer-guessed window / door meshes
        sill_meshes, header_meshes = [], []
    combined_walls = trimesh.util.concatenate(wall_meshes + sill_meshes + header_meshes)
    bounds = combined_walls.bounds
    min_x, min_y, _ = bounds[0]
    max_x, max_y, _ = bounds[1]
    width_m = float(max_x - min_x)
    depth_m = float(max_y - min_y)
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0

    room_labels = label_builder(cx, cy)

    try:
        # Morphological closing with the SAME radius out and back, so the slab edge sits
        # exactly on the outer wall faces (an asymmetric closing inflates the slab).
        foot_src = unary_union([walls_union] + [ln.buffer(0.02, cap_style=2) for ln in window_lines]) if window_lines else walls_union
        close_r = 4.8
        solid_footprint = foot_src.buffer(close_r, cap_style=3, join_style=2).buffer(-close_r, cap_style=3, join_style=2).simplify(0.005, preserve_topology=True)
        if solid_footprint.is_empty or not solid_footprint.is_valid:
            solid_footprint = box(min_x, min_y, max_x, max_y)
    except Exception:
        solid_footprint = box(min_x, min_y, max_x, max_y)

    # Remove façade recesses the big closing bridged over. A tighter closing (gaps <= 3 m: windows,
    # sliders, balcony fronts) shows what is really enclosed; what only the big closing adds is a
    # recess candidate. Candidates holding a room label (balcony, bedroom ...) or a floor fill stay.
    # Candidates labelled only "Service Slab" keep a 0.75 m ledge strip along the walls (typical service slab 600–750 mm).
    LEDGE_NAMES = ("SERVICE SLAB",)
    recess_area = 0.0
    try:
        tight = foot_src.buffer(1.5, cap_style=3, join_style=2).buffer(-1.5, cap_style=3, join_style=2)
        tight = unary_union([Polygon(p.exterior) for p in extract_polys(tight)])
        fills = [p for p in (toilet_floors + wash_floors + sitout_floors) if p is not None and not p.is_empty]
        floor_fills = unary_union(fills) if fills else Polygon()
        outer = unary_union([LineString(p.exterior.coords) for p in extract_polys(solid_footprint)]).buffer(0.05)
        cuts = []
        for r in extract_polys(solid_footprint.difference(tight)):
            if r.area < 1.5 or not r.intersects(outer):
                continue
            if not floor_fills.is_empty and r.intersection(floor_fills).area >= 0.2 * r.area:
                continue
            names = [str(l["name"]).upper() for l in room_labels if r.contains(Point(l["x"] + cx, l["y"] + cy))]
            if any(n not in LEDGE_NAMES for n in names):
                continue                      # a real room / balcony
            if names:
                # keep a ledge strip along the walls set back from the façade (fins / elevation
                # features on the façade line do not carry a service slab)
                inner_walls = walls_union.difference(outer.buffer(0.6))
                cut = r.difference(inner_walls.buffer(0.75, cap_style=2, join_style=2))
            else:
                cut = r
            cut = unary_union([c for c in extract_polys(cut) if c.area >= 1.5 and c.intersects(outer)])
            if not cut.is_empty:
                cuts.append(cut)
        if cuts:
            recess_area = sum(c.area for c in cuts)
            solid_footprint = solid_footprint.difference(unary_union(cuts).buffer(0.001))
            solid_footprint = unary_union([p for p in extract_polys(solid_footprint) if p.area > 0.5])
    except Exception:
        pass

    # Cut slab voids ONLY where the drawing labels a shaft / duct / OTS / cut-out.
    # Unlabelled enclosed regions are rooms and must stay part of the slab.
    lbl_pts = [Point(l["x"] + cx, l["y"] + cy) for l in room_labels]
    markers = [Point(p) for p in (void_markers or [])]
    void_cuts = []
    if markers:
        for v in extract_polys(solid_footprint.difference(walls_union)):
            if (
                0.1 < v.area <= 25.0
                and any(v.contains(m) for m in markers)
                and not any(v.contains(p) for p in lbl_pts)
            ):
                void_cuts.append(v)
    # Shafts marked with a big X + DUCT/SHAFT/OTS label: exact rectangles from the X.
    for v in (void_polys or []):
        if not v.intersects(solid_footprint) or any(v.contains(p) for p in lbl_pts):
            continue
        done = unary_union(void_cuts) if void_cuts else Polygon()
        if not done.is_empty and v.intersection(done).area > 0.5 * v.area:
            continue                                   # already cut via its enclosing walls
        void_cuts.append(v.intersection(solid_footprint))
    if void_cuts:
        solid_footprint = solid_footprint.difference(unary_union(void_cuts))

    # Doors & windows from the Schedule of Openings, placed in their wall gaps.
    op3d = {"placed": 0, "tagged": 0}
    if openings:
        try:
            op3d = place_openings_3d(walls_union, openings, wall_height, solid_footprint)
            header_meshes = op3d["walls"]
        except Exception:
            op3d = {"placed": 0, "tagged": 0}

    # Automatic interiors: furniture for every labelled room (viewer can switch it on / off).
    interiors = []
    try:
        open_list, used = [], set()
        for kind, _tag, poly in op3d.get("matches", []):
            c = poly.centroid
            Lr, _ = rect_dims(poly)
            open_list.append((c.x, c.y, Lr, kind == "window"))
            used.add((round(c.x, 2), round(c.y, 2)))
        for g in (op3d.get("gaps") if op3d.get("gaps") is not None else find_wall_gaps(walls_union)):
            key = (round(g["c"][0], 2), round(g["c"][1], 2))
            if key not in used and 0.55 <= g["w"] <= 2.6:
                open_list.append((g["c"][0], g["c"][1], g["w"], False))   # untagged opening: keep clear
        interiors = plan_interiors(room_labels, cx, cy, walls_union, solid_footprint, open_list)
    except Exception:
        interiors = []

    # Compute BOQ from exact verified Shapely polygons
    boq_report = compute_industrial_boq(
        walls_union=walls_union,
        solid_footprint=solid_footprint,
        toilet_floors=toilet_floors,
        sitout_floors=sitout_floors,
        wash_floors=wash_floors,
        room_labels=room_labels,
        floor_height=wall_height,
        slab_thickness=slab_thickness,
        ext_opening_pct=ext_opening_pct,
        int_opening_pct=int_opening_pct,
        cx=cx,
        cy=cy,
        flats_per_floor=flats_per_floor,
        wall_structure=wall_structure,
        rcc_min_thick=rcc_min_thick,
        structure_note=structure_note,
        rcc_marked=rcc_marked,
        openings=openings,
    )

    sunk_all = toilet_floors + wash_floors + sitout_floors
    if sunk_all:
        main_floor_geom = solid_footprint.difference(unary_union(sunk_all))
    else:
        main_floor_geom = solid_footprint

    main_floor_meshes = extrude_list(extract_polys(main_floor_geom), -0.25, 0.0, [214, 192, 162, 255])
    toilet_meshes = extrude_list(toilet_floors, -0.25, -0.05, [218, 226, 232, 255])
    wash_meshes = extrude_list(wash_floors, -0.25, -0.20, [202, 218, 228, 255])
    wet_floor_meshes = toilet_meshes + wash_meshes
    sitout_floor_meshes = extrude_list(sitout_floors, -0.25, -0.15, [190, 185, 178, 255])

    scene = trimesh.Scene()

    def add_group(meshes, name):
        if not meshes:
            return
        comb = trimesh.util.concatenate(meshes)
        comb.apply_translation([-cx, -cy, 0.0])
        scene.add_geometry(comb, node_name=name)

    if openings:
        frame_meshes, glass_meshes, door_meshes = op3d.get("frames", []), op3d.get("glass", []), op3d.get("doors", [])
    add_group(wall_meshes + sill_meshes + header_meshes, "Walls_Plaster")
    add_group(frame_meshes, "Window_Frames")
    add_group(glass_meshes, "Window_Glass")
    add_group(door_meshes, "Doors_Wood")
    add_group(main_floor_meshes, "Floor_Main")
    add_group(wet_floor_meshes, "Floor_Wet")
    add_group(sitout_floor_meshes, "Floor_Sitout")

    glb_bytes = scene.export(file_type="glb")
    audit = {
        "width_m": round(width_m, 2),
        "depth_m": round(depth_m, 2),
        "height_m": round(wall_height, 2),
        "windows_detected": sum(o["count"] for o in (openings or {}).values() if o["kind"] in ("window", "slider")) or window_count,
        "doors_detected": sum(o["count"] for o in (openings or {}).values() if o["kind"] in ("door", "fire")) or len(door_polys),
        "rooms_labeled": len(room_labels),
        "effective_scale_1_to": round(effective_scale, 2),
        "openings_as_gaps": boq_report["summary"].get("openings_as_gaps", False),
        "recess_removed_sqm": round(recess_area, 2),
        "rcc_marked_walls": len(rcc_marked),
        "openings_placed_3d": op3d.get("placed", 0),
        "openings_tagged": op3d.get("tagged", 0),
        "interiors": interiors,
        "void_cut_sqm": round(unary_union(void_cuts).area, 2) if void_cuts else 0.0,
        "openings_from_schedule": {c: o["count"] for c, o in (openings or {}).items()},
    }
    return glb_bytes, audit, room_labels, boq_report


def parse_pdf_to_3d(
    file_bytes: bytes,
    wall_height: float,
    pdf_scale: float,
    custom_m_per_pt: float,
    line_thickness: float,
    seal_radius: float,
    max_wall_thick: float,
    selected_walls: str,
    selected_sunk_05: str,
    selected_sunk_15: str,
    selected_sunk_20: str,
    selected_windows: str = "",
    selected_doors: str = "",
    slab_thickness: float = 0.15,
    ext_opening_pct: float = 18.0,
    int_opening_pct: float = 12.0,
    flats_per_floor: int = 0,
    wall_structure: str = "auto",
    rcc_min_thick: float = 0.175,
):
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    page = doc[0]
    page_w = page.rect.width
    page_h = page.rect.height

    scale = custom_m_per_pt if custom_m_per_pt > 0 else PT_TO_METERS * pdf_scale
    try:
        det_scale, det_n = detect_dimension_scale(page)
    except Exception:
        det_scale, det_n = None, 0
    ws_auto, ws_reason = detect_wall_structure(page.get_text())
    ws_used = ws_auto if wall_structure == "auto" else wall_structure
    if wall_structure != "auto":
        ws_reason = "Set manually: " + ("all walls non-structural (AAC)." if ws_used == "none" else f"walls >= {int(rcc_min_thick*1000)}mm (and X-marked walls) billed as RCC.")
    elif ws_used == "none":
        ws_used = "marked"   # legend: hatched walls are masonry; X-marked walls are RCC
    used_scale = scale / PT_TO_METERS
    scale_warning = ""
    if det_scale and abs(used_scale / det_scale - 1.0) > 0.03:
        scale_warning = (f"Dimension text ({det_n} dims) says this sheet is 1:{det_scale:g}, "
                         f"but 1:{used_scale:.2f} was used — areas are off by {((used_scale / det_scale) ** 2 - 1) * 100:+.0f}%.")
    wall_styles = {s.strip() for s in selected_walls.split("||") if s.strip()}
    sunk05_styles = {s.strip() for s in selected_sunk_05.split("||") if s.strip()}
    sunk15_styles = {s.strip() for s in selected_sunk_15.split("||") if s.strip()}
    sunk20_styles = {s.strip() for s in selected_sunk_20.split("||") if s.strip()}
    win_styles = {s.strip() for s in selected_windows.split("||") if s.strip()}
    door_styles = {s.strip() for s in selected_doors.split("||") if s.strip()}

    rcc_polygons, masonry_lines, window_lines, door_leaf_lines = [], [], [], []
    toilet_floors, wash_floors, sitout_floors = [], [], []

    for d in page.get_drawings():
        if is_sheet_border_or_titleblock(d.get("rect"), page_w, page_h, d):
            continue

        key, col = pdf_style_key(d)
        is_fill = d.get("fill") is not None

        in_wall = key in wall_styles
        in_win = key in win_styles
        in_door = key in door_styles
        is_toilet_fill = key in sunk05_styles or (is_fill and col == "#dbffb3")
        is_sitout_fill = key in sunk15_styles or (is_fill and col == "#ffe6ff")
        is_wash_fill = key in sunk20_styles or (is_fill and col == "#7edfff")

        if not (in_wall or in_win or in_door or is_toilet_fill or is_wash_fill or is_sitout_fill):
            continue

        items = d.get("items", [])
        if in_wall and col == "#ff00ff" and (
            any(it[0] == "c" for it in items)
            or len(items) > 12
            or (d.get("rect") and min(d["rect"].width, d["rect"].height) * scale > 0.35 and max(d["rect"].width, d["rect"].height) * scale < 3.5)
        ):
            continue

        current_chain = []

        def flush_chain():
            nonlocal current_chain
            if len(current_chain) >= 3:
                poly = Polygon(current_chain)
                if not poly.is_valid:
                    poly = poly.buffer(0)
                for p in extract_polys(poly):
                    if p.area < 1e-5:
                        continue
                    if is_toilet_fill and p.area > 0.4:
                        toilet_floors.append(p)
                    elif is_wash_fill and p.area > 0.4:
                        wash_floors.append(p)
                    elif is_sitout_fill and p.area > 0.4:
                        sitout_floors.append(p)
                    elif in_wall and is_real_wall(p, max_wall_thick):
                        rcc_polygons.append(p)
            current_chain = []

        for item in items:
            op = item[0]
            if op == "l":
                p1, p2 = item[1], item[2]
                x1, y1 = p1.x * scale, (page_h - p1.y) * scale
                x2, y2 = p2.x * scale, (page_h - p2.y) * scale
                if is_fill:
                    if current_chain:
                        lx, ly = current_chain[-1]
                        if math.hypot(x1 - lx, y1 - ly) > 1e-3:
                            flush_chain()
                    if not current_chain:
                        current_chain.append((x1, y1))
                    current_chain.append((x2, y2))
                else:
                    ln = LineString([(x1, y1), (x2, y2)])
                    if in_wall and ln.length >= 0.08:
                        masonry_lines.append(ln)
                    elif in_win and 0.25 <= ln.length <= 4.5:
                        window_lines.append(ln)
                    elif in_door and 0.62 <= ln.length <= 1.30:
                        door_leaf_lines.append(ln)
            elif op == "re":
                r = item[1]
                if not is_fill and r.width > page_w * 0.6 and r.height > page_h * 0.6:
                    continue  # frame rectangle merged into a drawing path; no wall is this shape
                x1, y1 = r.x0 * scale, (page_h - r.y1) * scale
                x2, y2 = r.x1 * scale, (page_h - r.y0) * scale
                poly = Polygon([(x1, y1), (x2, y1), (x2, y2), (x1, y2)])
                if is_fill:
                    flush_chain()
                    if poly.is_valid and poly.area > 1e-5:
                        if is_toilet_fill and poly.area > 0.4:
                            toilet_floors.append(poly)
                        elif is_wash_fill and poly.area > 0.4:
                            wash_floors.append(poly)
                        elif is_sitout_fill and poly.area > 0.4:
                            sitout_floors.append(poly)
                        elif in_wall and is_real_wall(poly, max_wall_thick):
                            rcc_polygons.append(poly)
                else:
                    span = max(abs(x2 - x1), abs(y2 - y1))
                    if in_wall and span >= 0.08:
                        masonry_lines.append(LineString([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]))
                    elif in_win and 0.25 <= span <= 4.5:
                        window_lines.append(LineString([(x1, y1), (x2, y1), (x2, y2), (x1, y2), (x1, y1)]))
            elif op == "qu":
                q = item[1]
                pts = [
                    (q.ul.x * scale, (page_h - q.ul.y) * scale),
                    (q.ur.x * scale, (page_h - q.ur.y) * scale),
                    (q.lr.x * scale, (page_h - q.lr.y) * scale),
                    (q.ll.x * scale, (page_h - q.ll.y) * scale),
                ]
                if not is_fill:
                    # Stroked quad = four outline edges (PyMuPDF merges closed line loops into
                    # 'qu'); treat like stroked 're', never as a solid block.
                    q_span = max(math.dist(pts[0], pts[1]), math.dist(pts[1], pts[2]))
                    if in_wall and q_span >= 0.08:
                        masonry_lines.append(LineString(pts + [pts[0]]))
                    elif in_win and 0.25 <= q_span <= 4.5:
                        window_lines.append(LineString(pts + [pts[0]]))
                    continue
                poly = Polygon(pts)
                if poly.is_valid and poly.area > 1e-5:
                    if in_wall and is_real_wall(poly, max_wall_thick):
                        rcc_polygons.append(poly)

        if is_fill:
            flush_chain()

    _vm = extract_void_markers_pdf(page, scale, page_w, page_h)
    try:
        openings = parse_openings(page.get_text("words"), plan_xmax=page_w * 0.87 if page_w > 1200 else None)
        for o in openings.values():
            o["tags_m"] = [(x * scale, (page_h - y) * scale) for x, y in o.get("tags", [])]
    except Exception:
        openings = {}
    result = build_3d_scene_from_geometry(
        rcc_polygons,
        masonry_lines,
        toilet_floors,
        wash_floors,
        sitout_floors,
        wall_height,
        line_thickness,
        seal_radius,
        scale / PT_TO_METERS,
        lambda cx, cy: extract_room_labels(page, scale, page_w, page_h, cx, cy),
        window_lines=window_lines,
        door_leaf_lines=door_leaf_lines,
        slab_thickness=slab_thickness,
        ext_opening_pct=ext_opening_pct,
        int_opening_pct=int_opening_pct,
        void_markers=_vm,
        void_polys=extract_marked_voids_pdf(page, scale, page_w, page_h, _vm),
        openings=openings,
        flats_per_floor=flats_per_floor,
        wall_structure=ws_used,
        rcc_min_thick=rcc_min_thick,
        structure_note=ws_reason,
    )
    result[1]["wall_structure"] = ws_used
    result[1]["wall_structure_reason"] = ws_reason
    result[1]["detected_scale_1_to"] = det_scale
    result[1]["scale_warning"] = scale_warning
    return result


def _dxf_openings(dxf_words):
    """DXF text -> openings. Each TEXT is one 'word'; schedule rows are grouped by y."""
    if not dxf_words:
        return {}
    # split multi-token texts ('D - 1200 x 2425') into one row entry, keep tags as single words
    ops = parse_openings([(w[0] * 100, w[1] * 100, w[2] * 100, w[3] * 100, w[4]) for w in dxf_words])
    for o in ops.values():
        o["tags_m"] = [(x / 100.0, -y / 100.0) for x, y in o.get("tags", [])]
    return ops


def parse_dxf_to_3d(
    file_bytes: bytes,
    wall_height: float,
    line_thickness: float,
    seal_radius: float,
    max_wall_thick: float,
    selected_walls: str,
    selected_sunk_05: str,
    selected_sunk_15: str,
    selected_sunk_20: str,
    selected_windows: str = "",
    selected_doors: str = "",
    slab_thickness: float = 0.15,
    ext_opening_pct: float = 18.0,
    int_opening_pct: float = 12.0,
    flats_per_floor: int = 0,
    wall_structure: str = "auto",
    rcc_min_thick: float = 0.175,
):
    if ezdxf is None:
        raise ValueError("ezdxf is not installed. Run: pip install ezdxf")

    def clean_lyr_set(s):
        return {x.replace("DXF | ", "").strip() for x in s.split("||") if x.strip()}

    wall_layers = clean_lyr_set(selected_walls)
    sunk05_layers = clean_lyr_set(selected_sunk_05)
    sunk15_layers = clean_lyr_set(selected_sunk_15)
    sunk20_layers = clean_lyr_set(selected_sunk_20)

    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as tmp:
        tmp.write(file_bytes)
        tmp_path = tmp.name

    try:
        doc = ezdxf.readfile(tmp_path)
        msp = doc.modelspace()

        insunits = doc.header.get("$INSUNITS", 0)
        unit_scale = {1: 0.0254, 2: 0.3048, 4: 0.001, 5: 0.01, 6: 1.0}.get(insunits, 0.001)

        rcc_polygons, masonry_lines = [], []
        toilet_floors, wash_floors, sitout_floors = [], [], []
        names, dims, void_markers = [], [], []
        all_text, dxf_words = [], []

        for e in msp:
            etype = e.dxftype()
            lyr = e.dxf.layer

            if etype in ("TEXT", "MTEXT"):
                raw = e.dxf.text if etype == "TEXT" else e.plain_text()
                upper = " ".join(raw.upper().split())
                if not upper:
                    continue
                pos = e.dxf.insert
                mx, my = pos.x * unit_scale, pos.y * unit_scale
                all_text.append(upper)
                hgt = float(getattr(e.dxf, "height", 0.0) or getattr(e.dxf, "char_height", 0.0) or 0.0) * unit_scale or 0.2
                dxf_words.append((mx, -my - hgt, mx + 0.6 * hgt * len(upper), -my, upper))
                if is_void_text(upper):
                    void_markers.append((mx, my))
                dim_str, rem = parse_dimension_text(upper)
                if dim_str:
                    dims.append({"text": dim_str, "x": mx, "y": my, "used": False})
                    for kw in ROOM_KEYWORDS:
                        if kw in rem:
                            names.append({"name": "Walk-In" if "WALK" in kw else kw.title(), "x": mx, "y": my})
                            break
                    continue
                if "DUCT" in upper or "WIDE" in upper or "SUNK" in upper:
                    continue
                for kw in ROOM_KEYWORDS:
                    if kw == upper or (kw in upper and len(upper) <= len(kw) + 6):
                        names.append({"name": "Walk-In" if "WALK" in kw else kw.title(), "x": mx, "y": my})
                        break
                continue

            in_wall = lyr in wall_layers
            in_s05 = lyr in sunk05_layers
            in_s15 = lyr in sunk15_layers
            in_s20 = lyr in sunk20_layers
            if not (in_wall or in_s05 or in_s15 or in_s20):
                continue

            if etype == "LINE":
                p1, p2 = e.dxf.start, e.dxf.end
                ln = LineString([(p1.x * unit_scale, p1.y * unit_scale), (p2.x * unit_scale, p2.y * unit_scale)])
                if in_wall and ln.length >= 0.08:
                    masonry_lines.append(ln)
            elif etype == "LWPOLYLINE":
                pts = [(p[0] * unit_scale, p[1] * unit_scale) for p in e.get_points()]
                if len(pts) < 2:
                    continue
                if e.closed and len(pts) >= 3:
                    poly = Polygon(pts)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    for p in extract_polys(poly):
                        if in_s05 and p.area > 0.4:
                            toilet_floors.append(p)
                        elif in_s15 and p.area > 0.4:
                            sitout_floors.append(p)
                        elif in_s20 and p.area > 0.4:
                            wash_floors.append(p)
                        elif in_wall:
                            if is_real_wall(p, max_wall_thick):
                                rcc_polygons.append(p)
                            else:
                                masonry_lines.append(LineString(list(p.exterior.coords)))
                elif in_wall:
                    ln = LineString(pts)
                    if ln.length >= 0.08:
                        masonry_lines.append(ln)

        dxf_ws, dxf_reason = detect_wall_structure("\n".join(all_text))
        if wall_structure != "auto":
            dxf_reason = "Set manually."
        return build_3d_scene_from_geometry(
            rcc_polygons,
            masonry_lines,
            toilet_floors,
            wash_floors,
            sitout_floors,
            wall_height,
            line_thickness,
            seal_radius,
            1.0 / unit_scale,
            lambda cx, cy: match_names_and_dims(names, dims, cx, cy),
            slab_thickness=slab_thickness,
            ext_opening_pct=ext_opening_pct,
            int_opening_pct=int_opening_pct,
            void_markers=void_markers,
            openings=_dxf_openings(dxf_words),
            flats_per_floor=flats_per_floor,
            wall_structure=(dxf_ws if wall_structure == "auto" else wall_structure),
            rcc_min_thick=rcc_min_thick,
            structure_note=dxf_reason,
        )
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


# ===================== API ROUTES =====================
@app.post("/inspect")
async def inspect_file(file: UploadFile = File(...)):
    try:
        content = await file.read()
        fname = (file.filename or "").lower()
        info = inspect_dxf(content) if fname.endswith(".dxf") else inspect_pdf(content)
        return JSONResponse({"status": "ok", "info": info})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/preview.png")
def get_preview():
    if not LATEST_PREVIEW["png"]:
        return Response(status_code=404)
    return Response(content=LATEST_PREVIEW["png"], media_type="image/png")


@app.post("/convert")
async def convert_file(
    file: UploadFile = File(...),
    wall_height: float = Form(3.0),
    pdf_scale: float = Form(100.0),
    custom_m_per_pt: float = Form(0.0),
    line_thickness: float = Form(0.04),
    seal_radius: float = Form(0.045),
    max_wall_thick: float = Form(1.50),
    slab_thickness: float = Form(0.15),
    ext_opening_pct: float = Form(18.0),
    int_opening_pct: float = Form(12.0),
    num_floors: int = Form(1),
    contingency_pct: float = Form(3.0),
    gst_pct: float = Form(18.0),
    include_provisional: int = Form(1),
    flats_per_floor: int = Form(0),
    wall_structure: str = Form("auto"),
    rcc_min_thick: float = Form(0.175),
    selected_walls: str = Form(""),
    selected_windows: str = Form(""),
    selected_doors: str = Form(""),
    selected_sunk_05: str = Form(""),
    selected_sunk_15: str = Form(""),
    selected_sunk_20: str = Form(""),
):
    try:
        content = await file.read()
        fname = (file.filename or "").lower()
        if fname.endswith(".dxf"):
            glb_bytes, audit, room_labels, boq_report = parse_dxf_to_3d(
                content, wall_height, line_thickness, seal_radius, max_wall_thick,
                selected_walls, selected_sunk_05, selected_sunk_15, selected_sunk_20,
                selected_windows, selected_doors,
                slab_thickness, ext_opening_pct, int_opening_pct,
                flats_per_floor=flats_per_floor,
                wall_structure=wall_structure if wall_structure in ("auto", "thickness", "none") else "auto",
                rcc_min_thick=max(0.05, min(rcc_min_thick, 1.0)),
            )
        else:
            glb_bytes, audit, room_labels, boq_report = parse_pdf_to_3d(
                content, wall_height, pdf_scale, custom_m_per_pt,
                line_thickness, seal_radius, max_wall_thick,
                selected_walls, selected_sunk_05, selected_sunk_15, selected_sunk_20,
                selected_windows, selected_doors,
                slab_thickness, ext_opening_pct, int_opening_pct,
                flats_per_floor=flats_per_floor,
                wall_structure=wall_structure if wall_structure in ("auto", "thickness", "none") else "auto",
                rcc_min_thick=max(0.05, min(rcc_min_thick, 1.0)),
            )
        LATEST_GLB["bytes"] = glb_bytes
        LATEST_GLB["labels"] = room_labels
        LATEST_GLB["audit"] = audit
        # BOQ mode: 0 = civil only, 1 = full floor turnkey, 2 = single flat, 3 = single flat on labelled-room carpet
        recalculate_boq_totals(
            boq_report,
            num_floors=num_floors,
            contingency_pct=contingency_pct,
            gst_pct=gst_pct,
            include_provisional=(include_provisional != 0),
            single_unit=(include_provisional in (2, 3)),
            use_labeled_carpet=(include_provisional == 3),
        )
        boq_report["meta"]["project_name"] = os.path.splitext(file.filename or "Typical Floor")[0]
        LATEST_GLB["boq"] = boq_report
        return JSONResponse({
            "status": "ok",
            "audit": audit,
            "room_labels": room_labels,
            "boq": boq_report,
        })
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/model.glb")
def get_model():
    if not LATEST_GLB["bytes"]:
        return Response(status_code=404)
    return Response(content=LATEST_GLB["bytes"], media_type="model/gltf-binary")


@app.get("/boq.csv")
def get_boq_csv():
    if not LATEST_GLB.get("boq"):
        return Response(content="Render a 3D model first to generate BOQ.", status_code=404)
    return Response(
        content=ind_boq_csv(LATEST_GLB["boq"]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="arch3d_industrial_boq.csv"'},
    )


@app.get("/boq.xlsx")
def get_boq_xlsx():
    if not LATEST_GLB.get("boq"):
        return Response(content="Render a 3D model first to generate BOQ.", status_code=404)
    try:
        return Response(
            content=boq_to_xlsx_bytes(LATEST_GLB["boq"]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="arch3d_industrial_boq.xlsx"'},
        )
    except Exception as e:
        return Response(content=str(e), status_code=500)


@app.get("/boq-report.html", response_class=HTMLResponse)
def get_boq_printable():
    if not LATEST_GLB.get("boq"):
        return HTMLResponse("<h3>Render a 3D model first to generate the BOQ report.</h3>", status_code=404)
    return HTMLResponse(boq_to_printable_html(LATEST_GLB["boq"]))


@app.post("/boq/recalc")
def recalc_boq(payload: dict = Body(...)):
    if not LATEST_GLB.get("boq"):
        return JSONResponse({"status": "error", "message": "No BOQ generated yet."}, status_code=404)
    updated = recalculate_boq_totals(
        LATEST_GLB["boq"],
        rates_override=payload.get("rates"),
        num_floors=payload.get("num_floors"),
        contingency_pct=payload.get("contingency_pct"),
        gst_pct=payload.get("gst_pct"),
        include_provisional=payload.get("include_provisional"),
        single_unit=payload.get("single_unit"),
        use_labeled_carpet=payload.get("use_labeled_carpet"),
    )
    LATEST_GLB["boq"] = updated
    return JSONResponse({"status": "ok", "boq": updated})


@app.get("/share.html")
def export_client_html(wall_color: str = "#f5f1e8", floor_style: str = "oak"):
    if not LATEST_GLB["bytes"]:
        return Response(content="Render a 3D model first.", status_code=404)

    glb_b64 = base64.b64encode(LATEST_GLB["bytes"]).decode("ascii")
    labels_json = json.dumps(LATEST_GLB.get("labels", []))
    interiors_json = json.dumps((LATEST_GLB.get("audit") or {}).get("interiors", []))
    safe_wall = wall_color if re.match(r"^#[0-9a-fA-F]{6}$", wall_color) else "#f5f1e8"
    safe_floor = floor_style if floor_style in ("oak", "tile", "marble") else "oak"

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>Interactive 3D Apartment Walkthrough</title>
<style>
  body {{ margin: 0; overflow: hidden; font-family: 'Segoe UI', system-ui, sans-serif; background: #f1f5f9; }}
  #bar {{ position: fixed; top: 12px; left: 50%; transform: translateX(-50%); display: flex; gap: 8px; background: rgba(15,23,42,0.88); padding: 8px 12px; border-radius: 10px; z-index: 10; box-shadow: 0 6px 20px rgba(0,0,0,0.25); }}
  button {{ background: #334155; color: #fff; border: none; padding: 7px 12px; border-radius: 6px; font-size: 12px; font-weight: 600; cursor: pointer; }}
  button:hover {{ background: #0284c7; }}
  button.on {{ background: #0284c7; }}
</style>
<script type="importmap">
{{
  "imports": {{
    "three": "https://unpkg.com/three@0.170.0/build/three.module.js",
    "three/addons/": "https://unpkg.com/three@0.170.0/examples/jsm/"
  }}
}}
</script>
</head>
<body>
<div id="bar">
  <button id="lblBtn" class="on">Labels: ON</button>
  <button id="topBtn">Top View</button>
  <button id="isoBtn">3D Iso</button>
  <button id="skyBtn">Sky: Daylight</button>
  <button id="intBtn" class="on">Interiors: ON</button>
  <button id="walkBtn" style="background:#16a34a;">Walkthrough</button>
</div>
<script type="module">
  import * as THREE from 'three';
  import {{ OrbitControls }} from 'three/addons/controls/OrbitControls.js';
  import {{ GLTFLoader }} from 'three/addons/loaders/GLTFLoader.js';
  import {{ PointerLockControls }} from 'three/addons/controls/PointerLockControls.js';
{WALK_JS}
{INTERIORS_JS}
  const GLB_B64 = "{glb_b64}";
  const ROOM_LABELS = {labels_json};
  const INTERIORS = {interiors_json};
  const WALL_COLOR = "{safe_wall}";
  const FLOOR_STYLE = "{safe_floor}";

  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xf1f5f9);
  const camera = new THREE.PerspectiveCamera(38, window.innerWidth / window.innerHeight, 0.1, 1000);
  camera.position.set(22, 26, 24);
  const renderer = new THREE.WebGLRenderer({{ antialias: true }});
  renderer.setSize(window.innerWidth, window.innerHeight);
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFSoftShadowMap;
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 1.08;
  document.body.appendChild(renderer.domElement);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.enableDamping = true;

  scene.add(new THREE.HemisphereLight(0xffffff, 0xe2e8f0, 0.95));
  const sun = new THREE.DirectionalLight(0xfff8eb, 1.35);
  sun.position.set(28, 45, 22); sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.camera.left = -45; sun.shadow.camera.right = 45;
  sun.shadow.camera.top = 45; sun.shadow.camera.bottom = -45;
  sun.shadow.bias = -0.0002; sun.shadow.normalBias = 0.04;
  scene.add(sun);

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(240, 240),
    new THREE.MeshStandardMaterial({{ color: 0xe2e8f0, roughness: 0.95 }})
  );
  ground.rotation.x = -Math.PI / 2; ground.position.y = -0.26; ground.receiveShadow = true;
  scene.add(ground);

  function makeWoodTexture() {{
    const c = document.createElement('canvas'); c.width = 512; c.height = 512;
    const g = c.getContext('2d'); g.fillStyle = '#c8a882'; g.fillRect(0, 0, 512, 512);
    for (let i = 0; i < 8; i++) {{
      const s = (i % 3) * 7 - 7;
      g.fillStyle = `rgb(${{202+s}},${{168+s}},${{128+s}})`;
      g.fillRect(0, i * 64, 512, 62);
    }}
    const t = new THREE.CanvasTexture(c);
    t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(0.35, 0.35); t.colorSpace = THREE.SRGBColorSpace;
    return t;
  }}
  function makeTileTexture(bg, grout, n) {{
    const c = document.createElement('canvas'); c.width = 512; c.height = 512;
    const g = c.getContext('2d'); g.fillStyle = bg; g.fillRect(0, 0, 512, 512);
    g.strokeStyle = grout; g.lineWidth = 3;
    for (let i = 0; i <= n; i++) {{
      const p = i * (512 / n);
      g.beginPath(); g.moveTo(p, 0); g.lineTo(p, 512); g.stroke();
      g.beginPath(); g.moveTo(0, p); g.lineTo(512, p); g.stroke();
    }}
    const t = new THREE.CanvasTexture(c);
    t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(0.5, 0.5); t.colorSpace = THREE.SRGBColorSpace;
    return t;
  }}
  function applyWorldUVs(mesh) {{
    const pos = mesh.geometry.attributes.position; if (!pos) return;
    const uvs = new Float32Array(pos.count * 2);
    for (let i = 0; i < pos.count; i++) {{ uvs[i*2] = pos.getX(i); uvs[i*2+1] = pos.getY(i); }}
    mesh.geometry.setAttribute('uv', new THREE.BufferAttribute(uvs, 2));
  }}

  const mainTex = FLOOR_STYLE === 'oak' ? makeWoodTexture() : (FLOOR_STYLE === 'tile' ? makeTileTexture('#ebe6dd','#cfc8bc',4) : makeTileTexture('#f1f3f5','#dce1e6',2));
  const wetTex = makeTileTexture('#dce6ec', '#b5c4ce', 6);
  const deckTex = makeTileTexture('#b8afa4', '#8e857a', 5);

  const labelGroup = new THREE.Group();
  ROOM_LABELS.forEach(l => {{
    const c = document.createElement('canvas'); c.width = 360; c.height = 110;
    const g = c.getContext('2d');
    g.fillStyle = 'rgba(15,23,42,0.84)'; g.beginPath(); g.roundRect(8,8,344,94,18); g.fill();
    g.strokeStyle = 'rgba(56,189,248,0.85)'; g.lineWidth = 3; g.stroke();
    g.fillStyle = '#fff'; g.font = 'bold 28px Segoe UI, sans-serif'; g.textAlign = 'center'; g.textBaseline = 'middle';
    g.fillText(l.name.toUpperCase(), 180, l.dim ? 40 : 56);
    if (l.dim) {{ g.fillStyle = '#38bdf8'; g.font = '600 22px Segoe UI, sans-serif'; g.fillText(l.dim, 180, 76); }}
    const tex = new THREE.CanvasTexture(c); tex.colorSpace = THREE.SRGBColorSpace;
    const sp = new THREE.Sprite(new THREE.SpriteMaterial({{ map: tex, transparent: true, depthTest: false }}));
    sp.scale.set(2.15, 0.66, 1); sp.position.set(l.x, 1.85, -l.y); sp.renderOrder = 500;
    labelGroup.add(sp);
  }});
  scene.add(labelGroup);

  const binStr = atob(GLB_B64);
  const bytes = new Uint8Array(binStr.length);
  for (let i = 0; i < binStr.length; i++) bytes[i] = binStr.charCodeAt(i);

  let modelSpan = 25;
  let shareModel = null;
  new GLTFLoader().parse(bytes.buffer, '', (gltf) => {{
    const m = gltf.scene; m.rotation.x = -Math.PI / 2;
    m.traverse((c) => {{
      if (!c.isMesh) return;
      c.geometry.computeVertexNormals();
      const tag = (c.name + ' ' + (c.parent ? c.parent.name : '')).toLowerCase();
      if (tag.includes('walls_plaster')) {{
        c.material = new THREE.MeshStandardMaterial({{ color: WALL_COLOR, roughness: 0.88, metalness: 0.02, flatShading: true }});
        c.castShadow = true; c.receiveShadow = true;
      }} else if (tag.includes('window_frames')) {{
        c.material = new THREE.MeshStandardMaterial({{ color: 0x334155, roughness: 0.4, metalness: 0.4, flatShading: true }});
        c.castShadow = true; c.receiveShadow = true;
      }} else if (tag.includes('window_glass')) {{
        c.material = new THREE.MeshStandardMaterial({{
          color: 0x0ea5e9, transparent: true, opacity: 0.36,
          roughness: 0.08, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide
        }});
        c.renderOrder = 200;
      }} else if (tag.includes('doors_wood')) {{
        c.material = new THREE.MeshStandardMaterial({{ color: 0x8b5a2b, roughness: 0.55, flatShading: true }});
        c.castShadow = true; c.receiveShadow = true;
      }} else if (tag.includes('floor_main')) {{
        applyWorldUVs(c);
        c.material = new THREE.MeshStandardMaterial({{ map: mainTex, roughness: 0.65, flatShading: true }});
        c.receiveShadow = true;
      }} else if (tag.includes('floor_wet')) {{
        applyWorldUVs(c);
        c.material = new THREE.MeshStandardMaterial({{ map: wetTex, roughness: 0.35, flatShading: true }});
        c.receiveShadow = true;
      }} else if (tag.includes('floor_sitout')) {{
        applyWorldUVs(c);
        c.material = new THREE.MeshStandardMaterial({{ map: deckTex, roughness: 0.82, flatShading: true }});
        c.receiveShadow = true;
      }}
    }});
    scene.add(m);
    shareModel = m;
    const box3 = new THREE.Box3().setFromObject(m);
    const size = box3.getSize(new THREE.Vector3());
    modelSpan = Math.max(size.x, size.z, 15);
    camera.position.set(modelSpan * 0.7, modelSpan * 0.85, modelSpan * 0.75);
    controls.target.set(0, 0, 0);
  }});

  let showL = true, day = true;
  document.getElementById('lblBtn').onclick = (e) => {{ showL = !showL; labelGroup.visible = showL; e.target.innerText = showL ? 'Labels: ON' : 'Labels: OFF'; e.target.classList.toggle('on', showL); }};
  document.getElementById('topBtn').onclick = () => {{ camera.position.set(0, modelSpan * 1.25, 0.01); controls.target.set(0, 0, 0); }};
  document.getElementById('isoBtn').onclick = () => {{ camera.position.set(modelSpan * 0.7, modelSpan * 0.85, modelSpan * 0.75); controls.target.set(0, 0, 0); }};
  document.getElementById('skyBtn').onclick = (e) => {{ day = !day; scene.background = new THREE.Color(day ? 0xf1f5f9 : 0x0f172a); ground.material.color.setHex(day ? 0xe2e8f0 : 0x1e293b); e.target.innerText = day ? 'Sky: Daylight' : 'Sky: Night'; }};
  window.addEventListener('resize', () => {{ camera.aspect = window.innerWidth / window.innerHeight; camera.updateProjectionMatrix(); renderer.setSize(window.innerWidth, window.innerHeight); }});
  const interiorsGroup = buildInteriors(THREE, INTERIORS);
  scene.add(interiorsGroup);
  const intBtn = document.getElementById('intBtn');
  if (!INTERIORS.length) intBtn.style.display = 'none';
  intBtn.onclick = (e) => {{ interiorsGroup.visible = !interiorsGroup.visible; e.target.innerText = interiorsGroup.visible ? 'Interiors: ON' : 'Interiors: OFF'; e.target.classList.toggle('on', interiorsGroup.visible); }};
  const walk = createWalkthrough({{ THREE, PointerLockControls, camera, renderer, orbit: controls, labelGroup,
    getModel: () => shareModel, getLabels: () => ROOM_LABELS, getInteriors: () => interiorsGroup }});
  window.__arch3d = {{ scene, camera, controls, walk }};
  document.getElementById('walkBtn').onclick = () => walk.start();
  const clock = new THREE.Clock();
  (function anim() {{
    requestAnimationFrame(anim);
    const dt = Math.min(clock.getDelta(), 0.1);
    if (walk.active()) walk.update(dt); else controls.update();
    renderer.render(scene, camera);
  }})();
</script>
</body>
</html>"""

    return Response(
        content=html,
        media_type="text/html",
        headers={"Content-Disposition": 'attachment; filename="client_3d_view.html"'},
    )


@app.get("/", response_class=HTMLResponse)
def index():
    return _INDEX_HTML.replace("/*WALK_JS*/", WALK_JS).replace("/*INTERIORS_JS*/", INTERIORS_JS)


_INDEX_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Arch3D Exact Studio v2.1 + BOQ</title>
<style>
  body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; background: #0f172a; color: #e2e8f0; display: flex; height: 100vh; overflow: hidden; }
  #sidebar { width: 390px; padding: 16px; background: #1e293b; border-right: 1px solid #334155; display: flex; flex-direction: column; gap: 10px; overflow-y: auto; }
  h2 { margin: 0; font-size: 18px; color: #38bdf8; }
  label { font-size: 11px; color: #94a3b8; display: block; margin-bottom: 3px; text-transform: uppercase; letter-spacing: 0.4px; }
  input, select, button { width: 100%; padding: 7px 9px; border-radius: 6px; border: 1px solid #475569; background: #0f172a; color: #fff; box-sizing: border-box; font-size: 13px; }
  button { background: #0284c7; border: none; font-weight: 600; cursor: pointer; padding: 9px; transition: 0.15s; }
  button:hover { background: #0369a1; }
  button.sec { background: #334155; }
  button.sec:hover { background: #475569; }
  button.warn { background: #d97706; }
  button.active-tool { background: #ea580c !important; color: #fff; }
  #audit, #layerBox { background: #0f172a; padding: 10px; border-radius: 6px; font-size: 12px; line-height: 1.5; border: 1px solid #334155; max-height: 220px; overflow-y: auto; }
  #main { flex: 1; display: flex; flex-direction: column; position: relative; min-width: 0; }
  #tabs { display: flex; justify-content: space-between; align-items: center; background: #1e293b; border-bottom: 1px solid #334155; padding-right: 12px; }
  .tab-group { display: flex; }
  .tab { padding: 11px 18px; cursor: pointer; font-size: 13px; font-weight: 600; color: #94a3b8; border-bottom: 2px solid transparent; }
  .tab.active { color: #38bdf8; border-bottom-color: #38bdf8; background: #0f172a; }
  .view-tools { display: flex; gap: 6px; }
  .view-tools button { width: auto; padding: 5px 10px; font-size: 11px; background: #334155; }
  #view2d, #view3d, #viewBoq { flex: 1; position: relative; overflow: auto; }
  #view2d, #viewBoq { display: none; background: #0b1120; padding: 16px; }
  #view2d { text-align: center; }
  #calCanvas { cursor: crosshair; border: 1px solid #334155; max-width: 100%; }
  #calBar { background: #1e293b; padding: 8px 12px; border-radius: 6px; margin-bottom: 8px; display: inline-flex; gap: 10px; align-items: center; font-size: 12px; }
  #calBar input { width: 85px; padding: 5px; }
  #calBar button { width: auto; padding: 6px 12px; }
  #measureHud { display: none; position: absolute; top: 14px; left: 14px; background: rgba(15, 23, 42, 0.92); color: #f8fafc; padding: 10px 14px; border-radius: 8px; border: 1px solid #f97316; font-size: 13px; line-height: 1.5; z-index: 20; pointer-events: none; box-shadow: 0 4px 14px rgba(0,0,0,0.3); }
  a.dl { display: none; text-align: center; background: #16a34a; color: #fff; text-decoration: none; padding: 9px; border-radius: 6px; font-weight: 600; font-size: 13px; }
  a.share { display: none; text-align: center; background: #0d9488; color: #fff; text-decoration: none; padding: 9px; border-radius: 6px; font-weight: 600; font-size: 13px; }
  a.share:hover { background: #0f766e; }
  a.boq-dl { display: none; text-align: center; background: #7c3aed; color: #fff; text-decoration: none; padding: 9px; border-radius: 6px; font-weight: 600; font-size: 13px; }
  a.boq-dl:hover { background: #6d28d9; }
  .layer-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 5px; font-family: monospace; font-size: 11px; border-bottom: 1px solid #1e293b; padding-bottom: 4px; }
  .layer-name { display: flex; align-items: center; gap: 5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 215px; }
  .role-sel { width: 108px; padding: 3px 4px; font-size: 11px; background: #1e293b; border: 1px solid #475569; border-radius: 4px; color: #e2e8f0; }
  .swatch { width: 11px; height: 11px; border-radius: 2px; border: 1px solid #64748b; display: inline-block; flex-shrink: 0; }
  .row { display: flex; gap: 8px; }
  .row > div { flex: 1; }
  .kpi-grid { display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 16px; }
  .kpi-card { background: #1e293b; border: 1px solid #334155; border-radius: 8px; padding: 12px; }
  .kpi-lbl { font-size: 11px; color: #94a3b8; text-transform: uppercase; }
  .kpi-val { font-size: 20px; font-weight: 700; color: #38bdf8; margin-top: 4px; }
  .kpi-sub { font-size: 11px; color: #cbd5e1; margin-top: 2px; }
  table.boq-tbl { width: 100%; border-collapse: collapse; background: #1e293b; border-radius: 8px; overflow: hidden; font-size: 13px; }
  table.boq-tbl th { background: #0f172a; color: #38bdf8; text-align: left; padding: 10px 12px; border-bottom: 1px solid #334155; font-size: 12px; text-transform: uppercase; }
  table.boq-tbl td { padding: 9px 12px; border-bottom: 1px solid #334155; color: #e2e8f0; }
  table.boq-tbl tr:hover td { background: #26354d; }
  .num { text-align: right; font-variant-numeric: tabular-nums; font-weight: 600; }
  .cat-pill { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: 600; background: #334155; color: #f8fafc; }
</style>
<script type="importmap">
{
  "imports": {
    "three": "https://unpkg.com/three@0.170.0/build/three.module.js",
    "three/addons/": "https://unpkg.com/three@0.170.0/examples/jsm/"
  }
}
</script>
</head>
<body>
  <div id="sidebar">
    <h2>Arch3D Exact Studio v2.1</h2>
    <div>
      <label>Upload Vector Layout (.PDF or .DXF)</label>
      <input type="file" id="cadFile" accept=".pdf,.dxf" />
    </div>
    <button class="sec" id="inspectBtn">1. Inspect Layers &amp; 2D Preview</button>
    <div id="layerBox" style="display:none;"></div>
    <div class="row">
      <div>
        <label>PDF Scale (1:X)</label>
        <input type="number" id="pdfScale" value="100" step="0.01" />
      </div>
      <div>
        <label>Wall Height (m)</label>
        <input type="number" id="wallHeight" value="3.0" step="0.1" />
      </div>
    </div>
    <div class="row">
      <div>
        <label>Slab Thick (m)</label>
        <input type="number" id="slabThick" value="0.15" step="0.01" />
      </div>
      <div>
        <label>Ext Open Ded (%)</label>
        <input type="number" id="extOpenPct" value="18" step="1" />
      </div>
      <div>
        <label>Int Open Ded (%)</label>
        <input type="number" id="intOpenPct" value="12" step="1" />
      </div>
    </div>
    <div class="row">
      <div>
        <label>Typical Floors</label>
        <input type="number" id="numFloors" value="1" min="1" step="1" />
      </div>
      <div>
        <label>Contingency (%)</label>
        <input type="number" id="contPct" value="3" step="0.5" />
      </div>
      <div>
        <label>GST (%)</label>
        <input type="number" id="gstPct" value="18" step="1" />
      </div>
    </div>
    <div class="row" id="boqModeWrap">
      <div>
        <label>BOQ Estimate Mode</label>
        <select id="boqMode" onchange="if(typeof recalcBOQ==='function') recalcBOQ();">
          <option value="1" selected>Full Floor Plan (Turnkey: Civil + Doors/MEP)</option>
          <option value="2">Single Flat / Unit (No Lifts, 50% Facade)</option>
          <option value="3">Single Flat (Labeled Rooms Carpet, No Lifts)</option>
          <option value="0">Civil &amp; Core Finishes Only</option>
        </select>
      </div>
      <div style="flex:0 0 95px;">
        <label>Flats / Floor</label>
        <input type="number" id="flatsPerFloor" value="0" min="0" step="1" title="0 = auto-detect from Kitchen/Living labels (falls back to 1)" />
      </div>
    </div>
    <div class="row">
      <div>
        <label>Wall Structure</label>
        <select id="wallStructure">
          <option value="auto" selected>Auto (read drawing legend)</option>
          <option value="none">All walls non-structural (AAC)</option>
          <option value="thickness">Walls ≥ threshold are RCC</option>
        </select>
      </div>
      <div style="flex:0 0 95px;">
        <label>RCC ≥ (mm)</label>
        <input type="number" id="rccMinMm" value="175" min="50" max="1000" step="5" />
      </div>
    </div>
    <div class="row">
      <div>
        <label>Wall Color</label>
        <input type="color" id="wallColor" value="#f5f1e8" style="height:34px;padding:2px;" />
      </div>
      <div>
        <label>Floor Style</label>
        <select id="floorStyle">
          <option value="oak">Warm Oak Wood</option>
          <option value="tile">Matte Ivory Tile</option>
          <option value="marble">Light Marble</option>
        </select>
      </div>
    </div>
    <div id="calStatus" style="font-size:11px;color:#4ade80;">Ready — calibrate exact scale in 2D Tab if needed.</div>
    <button id="runBtn">2. Render 3D &amp; Generate BOQ</button>
    <div class="row">
      <a id="dlBtn" class="dl" href="/model.glb" download="exact_apartment.glb">Download .GLB</a>
      <a id="boqDlBtn" class="boq-dl" href="/boq.csv" download="arch3d_boq_report.csv">Download BOQ (.CSV)</a>
    </div>
    <div class="row">
      <a id="shareBtn" class="share" href="/share.html" download="client_3d_view.html">Share Client 3D (.HTML)</a>
      <button class="sec" id="openClientBtn" style="display:none;">Open Client 3D Tab</button>
    </div>
    <div id="audit">Upload <b>.pdf</b> or <b>.dxf</b> → Click <b>1. Inspect</b> → Click <b>2. Render 3D &amp; Generate BOQ</b>.</div>
  </div>

  <div id="main">
    <div id="tabs">
      <div class="tab-group">
        <div class="tab" id="tab2d">2D PDF Scale Calibrator</div>
        <div class="tab active" id="tab3d">3D Exact Studio</div>
        <div class="tab" id="tabBoq">BOQ Estimation Report</div>
      </div>
      <div class="view-tools">
        <button id="labelsBtn" class="active-tool">Room Labels: ON</button>
        <button id="measureBtn">Tape Measure: OFF</button>
        <button id="clearMeasureBtn" style="display:none;">Clear Tape</button>
        <button id="themeBtn">Sky: Daylight</button>
        <button id="topBtn">Top View</button>
        <button id="isoBtn">3D Iso</button>
        <button id="interiorsBtn" class="active-tool">Interiors: ON</button>
        <button id="walkBtn" style="background:#16a34a;">Walkthrough</button>
      </div>
    </div>
    <div id="view2d">
      <div id="calBar">
        <span>Click <b>Point A</b> &amp; <b>Point B</b> on any known wall:</span>
        <input type="number" id="knownLen" value="4.55" step="0.01" />
        <span>meters</span>
        <button id="lockScaleBtn" class="warn">Lock Scale</button>
        <button id="clearPtsBtn" class="sec">Clear</button>
      </div><br/>
      <canvas id="calCanvas"></canvas>
    </div>
    <div id="view3d">
      <div id="measureHud"></div>
    </div>
    <div id="viewBoq">
      <div id="boqContainer" style="max-width:1100px;margin:0 auto;">
        <p style="color:#94a3b8;">Render a 3D model first to view the automated BOQ report here.</p>
      </div>
    </div>
  </div>

<script type="module">
  import * as THREE from 'three';
  import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
  import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';
  import { PointerLockControls } from 'three/addons/controls/PointerLockControls.js';
/*WALK_JS*/
/*INTERIORS_JS*/
  const tab2d = document.getElementById('tab2d');
  const tab3d = document.getElementById('tab3d');
  const tabBoq = document.getElementById('tabBoq');
  const view2d = document.getElementById('view2d');
  const view3d = document.getElementById('view3d');
  const viewBoq = document.getElementById('viewBoq');
  const measureHud = document.getElementById('measureHud');

  function showTab(mode) {
    [tab2d, tab3d, tabBoq].forEach(t => t.classList.remove('active'));
    [view2d, view3d, viewBoq].forEach(v => v.style.display = 'none');
    if (mode === '2d') {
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

  function renderBoqPanel(boq) {
    if (!boq || !boq.summary) return;
    const s = boq.summary;
    const f = s.financials || {};
    const a = s.assumptions;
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
          <button id="recalcRatesBtn" style="width:auto;padding:8px 14px;background:#0284c7;">Recalculate Rates</button>
          <a href="/boq.xlsx" download="arch3d_industrial_boq.xlsx" style="background:#16a34a;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">Export Excel (.XLSX)</a>
          <a href="/boq-report.html" target="_blank" style="background:#d97706;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">Executive Report (PDF)</a>
          <a href="/boq.csv" download="arch3d_industrial_boq.csv" style="background:#7c3aed;color:#fff;padding:8px 14px;border-radius:6px;text-decoration:none;font-weight:600;font-size:13px;">CSV</a>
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
        })
      });
      const d = await res.json();
      if (d.status === 'ok') renderBoqPanel(d.boq);
    };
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
    if (pts.length === 2) {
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

  const renderer = new THREE.WebGLRenderer({ antialias: true });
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
    labelGroup.visible = showLabels;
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
  let interiorsGroup = null, showInteriors = true;
  function setInteriors(items) {
    if (interiorsGroup) { scene.remove(interiorsGroup); }
    interiorsGroup = buildInteriors(THREE, items || []);
    interiorsGroup.visible = showInteriors;
    scene.add(interiorsGroup);
    const b = document.getElementById('interiorsBtn');
    b.style.display = (items && items.length) ? 'inline-block' : 'none';
  }
  document.getElementById('interiorsBtn').onclick = (e) => {
    showInteriors = !showInteriors;
    if (interiorsGroup) interiorsGroup.visible = showInteriors;
    e.target.innerText = showInteriors ? 'Interiors: ON' : 'Interiors: OFF';
    e.target.classList.toggle('active-tool', showInteriors);
  };
  document.getElementById('interiorsBtn').style.display = 'none';
  const walk = createWalkthrough({ THREE, PointerLockControls, camera, renderer, orbit: controls, labelGroup,
    getModel: () => currentModel, getLabels: () => roomLabels, getInteriors: () => interiorsGroup });
  document.getElementById('walkBtn').onclick = () => { showTab('3d'); walk.start(); };
  window.__arch3d = { scene, camera, controls, walk };
  const clock = new THREE.Clock();
  function animate() {
    requestAnimationFrame(animate);
    const dt = Math.min(clock.getDelta(), 0.1);
    if (walk.active()) walk.update(dt); else controls.update();
    renderer.render(scene, camera);
  }
  animate();

  function defaultRole(layerStr, allLayers) {
    const u = layerStr.toUpperCase();
    if (u.startsWith('DXF |')) {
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
    if (!fileInput.files.length) return alert('Select a .pdf or .dxf file first.');
    const fd = new FormData(); fd.append('file', fileInput.files[0]);
    const res = await fetch('/inspect', { method: 'POST', body: fd });
    const data = await res.json();
    const boxEl = document.getElementById('layerBox');
    boxEl.style.display = 'block';
    if (data.status !== 'ok') { boxEl.innerText = 'Error: ' + data.message; return; }

    const allLayers = data.info.layers;
    boxEl.innerHTML = '<b>Assign Layer Roles (Auto-Detected):</b><br/>' + allLayers.map(l => {
      const role = defaultRole(l.layer, allLayers);
      return `<div class="layer-row">
        <span class="layer-name" title="${l.layer}">
          <span class="swatch" style="background:${l.color}"></span>${l.layer} (${l.count})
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

    if (data.info.mode === 'pdf') {
      pageW_pt = data.info.page_w_pt; pageH_pt = data.info.page_h_pt;
      pts = []; customMPerPt = 0.0;
      if (data.info.detected_scale) {
        document.getElementById('pdfScale').value = data.info.detected_scale;
        document.getElementById('calStatus').innerHTML = `<span style="color:#4ade80;">Scale read from ${data.info.detected_scale_n} dimension strings: <b>1:${data.info.detected_scale}</b> (title block may say otherwise — sheets plotted "fit to page" are common). Calibrate in 2D Tab to override.</span>`;
      } else if (pageW_pt > 1800) {
        document.getElementById('pdfScale').value = '100';
        document.getElementById('calStatus').innerHTML = '<span style="color:#fbbf24;">Could not read scale from dimensions — assumed 1:100. Verify with the 2D calibrator.</span>';
      }
      pdfImg.onload = () => { showTab('2d'); drawCanvas(); };
      pdfImg.src = '/preview.png?t=' + Date.now();
    } else {
      document.getElementById('calStatus').innerText = 'DXF Mode: Auto-scaled from CAD units.';
      showTab('3d');
    }
  };

  function updateShareLink() {
    const wc = encodeURIComponent(document.getElementById('wallColor').value);
    const fs = encodeURIComponent(document.getElementById('floorStyle').value);
    document.getElementById('shareBtn').href = `/share.html?wall_color=${wc}&floor_style=${fs}`;
  }

  function applyRealisticMaterials() {
    updateShareLink();
    if (!currentModel) return;
    const wallHex = document.getElementById('wallColor').value;
    const floorType = document.getElementById('floorStyle').value;
    const mainTex = floorType === 'oak' ? woodTex : (floorType === 'tile' ? ivoryTileTex : marbleTex);

    currentModel.traverse((child) => {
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
    document.getElementById('audit').innerHTML = `
      <b>3D Build &amp; BOQ Complete</b><br/>
      Plan Size: <b>${a.width_m} m × ${a.depth_m} m × ${a.height_m} m</b><br/>
      Rooms Labeled: <b>${a.rooms_labeled}</b> | Scale: <b>1:${a.effective_scale_1_to}</b><br/>
      ${bs ? `Net Floor: <b>${bs.net_carpet_sqm} m²</b> (${bs.net_carpet_sqft} sq.ft)` : ''}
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
      window.open('/share.html?wall_color=' + wc + '&floor_style=' + fs, '_blank');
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
</script>
</body>
</html>"""