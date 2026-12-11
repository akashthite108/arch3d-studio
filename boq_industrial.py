# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
import csv
import html
import io
import math
import re
from datetime import datetime
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

try:
    import openpyxl
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
except ImportError:
    openpyxl = None

SQM_TO_SQFT = 10.7639104

DIM_M_REGEX = re.compile(r"(\d+\.\d{1,3})\s*[xX×]\s*(\d+\.\d{1,3})")
DIM_MM_REGEX = re.compile(r"\b(\d{4,5})\s*[xX×]\s*(\d{4,5})\b")
DIM_FT_REGEX = re.compile(
    r"(\d{1,2}\s*'\s*-?\s*\d{0,2}\s*\"?)\s*[xX×]\s*(\d{1,2}\s*'\s*-?\s*\d{0,2}\s*\"?)"
)

# Illustrative Pune supply+fix baseline rates (INR) — editable in UI & Excel
DEFAULT_RATES = {
    "RCC-01": 6800.0,    # M30 RMC Floor Slab Concrete (cu.m)
    "RCC-02": 7200.0,    # M35 RMC Shear Walls & Columns (cu.m)
    "RCC-03": 78000.0,   # Fe500D Reinforcement Steel (MT)
    "RCC-04": 520.0,     # Shuttering / Formwork (sq.m)
    "RCC-05": 11500.0,   # Drop Beams & Staircase Waist Slab Concrete+Steel Prov. (cu.m)
    "RCC-06": 7600.0,    # RCC Columns M35 RMC (cu.m) — from structural drawings
    "RCC-07": 7400.0,    # RCC Beams M30 RMC, below slab (cu.m) — from structural drawings
    "MSN-01": 1150.0,    # AAC Blockwork Partitions 150mm w/ adhesive (sq.m)
    "FLR-01": 1250.0,    # Main Vitrified Tile Flooring 600x1200 GVT (sq.m)
    "FLR-02": 980.0,     # Anti-Skid Toilet Flooring (sq.m)
    "FLR-03": 1020.0,    # Balcony / Sitout Anti-Skid Flooring (sq.m)
    "FLR-04": 950.0,     # Dry Balcony / Wash / Service Slab Flooring (sq.m)
    "FLR-05": 1100.0,    # Toilet Wall Dado Tiling up to 2.1m (sq.m)
    "FLR-06": 260.0,     # Vitrified Tile Skirting 100mm (RMT)
    "WTP-01": 650.0,     # Wet Area Waterproofing + 300mm turn-up (sq.m)
    "FIN-01": 340.0,     # Internal Gypsum Plaster 12mm avg (sq.m)
    "FIN-02": 240.0,     # Internal Putty (2 coats) + Premium Emulsion (sq.m)
    "FIN-03": 180.0,     # Ceiling Putty + OBD Paint (sq.m)
    "FIN-04": 580.0,     # External Sand-Faced Plaster + Weathercoat (sq.m)
    # Doors, Windows, Railings & Granite Frames (Provisional)
    "DRW-01": 28500.0,   # Main Entrance Veneer/Laminate Door w/ Smart Lock & Frame (Nos)
    "DRW-02": 14500.0,   # Internal Flush Doors w/ Frame & Hardware (Nos)
    "DRW-03": 9500.0,    # Toilet WPC/FRP Waterproof Doors w/ Granite Frame (Nos)
    "DRW-04": 5800.0,    # UPVC / Powder-Coated Aluminium Windows & Sliders (sq.m)
    "DRW-05": 4200.0,    # Balcony Toughened Glass / MS Railing (RMT)
    "DRW-06": 750.0,     # Granite Window Sills & Door Jamb Frames (RMT)
    "DRW-07": 32000.0,   # Fire-Rated Doors (2-hr, with frame & hardware) (Nos)
    # Kitchen Otta & Fixtures (Provisional)
    "KIT-01": 48000.0,   # Granite Kitchen Otta, Dado, SS Sink & Hardware (Per Flat)
    # MEP & Vertical Transport (Provisional)
    "MEP-01": 240.0,     # Internal Electrical, Concealed Wiring, Switches & DB (sq.ft)
    "MEP-02": 115000.0,  # Plumbing, CPVC/UPVC Piping, Sanitaryware & CP Fittings (Per Flat)
    "MEP-03": 65.0,      # Firefighting, Sprinklers & Hydrant Riser Share (sq.ft)
    "MEP-04": 450000.0,  # Passenger & Stretcher Lifts (Provisional Share / Floor)
}


# Built-in specification profiles: item wording + sample rates. A generic sample ships with the code;
# project / client profiles are kept OUT of the code in data/private_profiles.json (never committed),
# so client specifications and rates are not published with the source.
BUILTIN_PROFILES = {
    "Sample — Aluform residential spec (edit for your project)": {
        "rates": {"FLR-02": 1250, "FLR-05": 1300, "FIN-02": 200, "FIN-04": 650, "DRW-01": 32000, "DRW-02": 13500,
                  "DRW-03": 10500, "DRW-04": 5800, "DRW-05": 4200, "KIT-01": 48000, "RCC-04": 520, "RCC-03": 78000},
        "items": {
            "FLR-02": "Toilet Flooring — 600×1200 Matt Anti-Skid Vitrified",
            "FLR-05": "Toilet Wall Dado — 600×1200 Vitrified up to lintel",
            "FLR-03": "Living / Bedroom Balcony Flooring — 600×1200 Vitrified",
            "FLR-04": "Dry Balcony Flooring — 600×1200 Vitrified Matt",
            "FIN-02": "Internal Wall: 1 Primer + 2 Putty + 2 coats OBD Acrylic",
            "FIN-04": "External Plaster + Texture Finish",
            "DRW-01": "Main Door — 40mm Laminated Ply Flush, 2-hr Fire Rated, Laminated Wood Frame + Hardware",
            "DRW-02": "Bedroom Door — 35mm Laminated Flush, Moulded Ply Frame, Cylindrical Lock",
            "DRW-03": "Toilet Door — 32mm Laminated Flush, Full-Body Tile + Marine Ply Frame",
            "DRW-04": "UPVC Windows (3-track bed / 2-track kitchen), Al. Louvre Ventilators, UPVC Sliding Doors",
            "DRW-05": "Balcony / Terrace MS Railing 1200mm high",
            "KIT-01": "Kitchen Platform — Full-Body Vitrified 800×2400 + Sink & Hardware",
            "RCC-04": "Formwork — Aluform system (slab soffit + RCC wall faces)",
            "RCC-03": "Reinforcement Steel Fe500/Fe415 (95 kg/m³ slab, 140 kg/m³ walls) — thumb rule",
        },
        "note": "Generic sample — replace with your project's signed specification and confirmed rates.",
    },
}


def _load_private_profiles():
    """Project / client profiles from data/private_profiles.json (kept local; data/ is git-ignored)."""
    import json as _json
    import os as _os
    path = _os.environ.get("ARCH3D_PROFILES") or _os.path.join(_os.path.dirname(_os.path.abspath(__file__)),
                                                               "data", "private_profiles.json")
    try:
        with open(path, encoding="utf-8") as f:
            extra = _json.load(f)
    except (OSError, ValueError):
        return
    for name, prof in (extra or {}).items():
        if isinstance(prof, dict) and isinstance(prof.get("rates", {}), dict):
            BUILTIN_PROFILES[str(name)[:80]] = {"rates": prof.get("rates", {}), "items": prof.get("items", {}),
                                                "note": prof.get("note", "")}


_load_private_profiles()


def _extract_polys(geom):
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    return [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]


def _safe_union(polys):
    valid = [p.buffer(0) for p in (polys or []) if p is not None and not p.is_empty]
    return unary_union(valid) if valid else Polygon()


def _split_rcc_vs_masonry(walls_union, rcc_min_thick: float = 0.175):
    if walls_union is None or walls_union.is_empty:
        return Polygon(), Polygon()
    half_t = rcc_min_thick / 2.0
    rcc_core = walls_union.buffer(-half_t, join_style=2)
    if rcc_core.is_empty:
        return Polygon(), walls_union
    rcc_geom = rcc_core.buffer(half_t + 0.005, join_style=2).intersection(walls_union)
    masonry_geom = walls_union.difference(rcc_geom)
    return rcc_geom, masonry_geom


def _ft_str_to_m(s: str) -> float:
    m = re.match(r"(\d{1,2})\s*'\s*-?\s*(\d{0,2})", s.strip())
    if not m:
        return 0.0
    ft = float(m.group(1))
    inch = float(m.group(2)) if m.group(2) else 0.0
    return (ft + inch / 12.0) * 0.3048


def _parse_single_dim_m(dim_text: str):
    if not dim_text:
        return None
    m_m = DIM_M_REGEX.search(dim_text)
    if m_m:
        return float(m_m.group(1)), float(m_m.group(2))
    m_mm = DIM_MM_REGEX.search(dim_text)
    if m_mm:
        return float(m_mm.group(1)) / 1000.0, float(m_mm.group(2)) / 1000.0
    m_ft = DIM_FT_REGEX.search(dim_text)
    if m_ft:
        return _ft_str_to_m(m_ft.group(1)), _ft_str_to_m(m_ft.group(2))
    return None


def _parse_label_areas(room_labels):
    total_sqm, matched = 0.0, 0
    labels = room_labels or []
    for lbl in labels:
        dims = _parse_single_dim_m(str(lbl.get("dim", "") or ""))
        if dims:
            total_sqm += dims[0] * dims[1]
            matched += 1
    return round(total_sqm, 2), matched, len(labels)


def _estimate_flats_from_labels(room_labels) -> int:
    kitchens = sum(1 for l in (room_labels or []) if "KITCHEN" in str(l.get("name", "")).upper())
    livings = sum(1 for l in (room_labels or []) if "LIVING" in str(l.get("name", "")).upper())
    est = max(kitchens, livings)
    # No kitchen/living labels found: assume a single unit rather than inventing extra flats.
    return est if est >= 1 else 1


def _external_face_length(walls, footprint, ray_len: float = 3.0, step: float = 0.25) -> float:
    if walls is None or walls.is_empty or footprint is None or footprint.is_empty:
        return 0.0
    from shapely.prepared import prep
    from shapely.strtree import STRtree

    parts = _extract_polys(walls)
    tree = STRtree(parts)
    walls_p = prep(walls.buffer(0.003))
    # Shafts / ducts are holes in the slab but still inside the building: test against the
    # outline with holes filled, so walls facing a shaft are not billed as façade.
    filled = unary_union([Polygon(p.exterior) for p in _extract_polys(footprint)])
    fp_p = prep(filled.buffer(0.003))
    total = 0.0
    rings = []
    for p in parts:
        rings.append(p.exterior)
        rings.extend(p.interiors)
    for ring in rings:
        c = list(ring.coords)
        for (x0, y0), (x1, y1) in zip(c, c[1:]):
            seg_len = math.hypot(x1 - x0, y1 - y0)
            if seg_len < 1e-6:
                continue
            ux, uy = (x1 - x0) / seg_len, (y1 - y0) / seg_len
            nx, ny = -uy, ux
            n_pieces = max(1, int(math.ceil(seg_len / step)))
            piece = seg_len / n_pieces
            for k in range(n_pieces):
                t = (k + 0.5) * piece
                mx, my = x0 + ux * t, y0 + uy * t
                # normal pointing away from the wall material
                if walls_p.contains(Point(mx + nx * 0.01, my + ny * 0.01)):
                    nx_, ny_ = -nx, -ny
                else:
                    nx_, ny_ = nx, ny
                sx, sy = mx + nx_ * 0.01, my + ny_ * 0.01
                ex, ey = mx + nx_ * ray_len, my + ny_ * ray_len
                if fp_p.contains(Point(ex, ey)):
                    continue  # ray ends inside the building -> internal face
                ray = LineString([(sx, sy), (ex, ey)])
                hit = any(parts[j].intersects(ray) for j in tree.query(ray))
                if not hit:
                    total += piece
    return total


def _centreline_length(geom) -> float:
    """Wall centreline length. For each wall piece treat it as the rectangle with the same
    area A and perimeter P: L = (P/2 + sqrt((P/2)^2 - 4A)) / 2. Using P/2 alone overcounts one
    wall thickness per piece, which adds up on plans with hundreds of short wall pieces."""
    total = 0.0
    for p in _extract_polys(geom):
        h, a = p.length / 2.0, p.area
        disc = h * h - 4.0 * a
        total += (h + math.sqrt(disc)) / 2.0 if disc > 0 else h / 2.0
    return total


_TILE = re.compile(r"(\d{3,4})\s*[x×X]\s*(\d{3,4})")


def _tile_spec(name, default):
    """(label, m² per box) from an item's wording, e.g. '600×1200' -> ('600×1200', 1.44)."""
    m = _TILE.search(name or "")
    if not m:
        return default
    a, b = int(m.group(1)), int(m.group(2))
    per_box = {(300, 300): 0.90, (300, 600): 1.08, (600, 600): 1.44, (600, 1200): 1.44, (800, 1600): 2.56,
               (800, 2400): 3.84, (400, 400): 0.96, (200, 1200): 1.44}.get((min(a, b), max(a, b)), round(a * b / 1e6 * 4, 2))
    return f"{a}×{b}", per_box


def _steel_grade(name, default="Fe500D"):
    """Steel grade(s) named in the reinforcement item, e.g. 'Fe415/Fe500' from the signed spec."""
    g = []
    for m in re.findall(r"Fe\s*-?\s*(\d{3})\s*(D?)", name or "", flags=re.I):
        v = "Fe" + m[0] + m[1].upper()
        if v not in g:
            g.append(v)
    return "/".join(g) if g else default


def _build_materials(q, masonry_vol_net, num_floors, openings=None, names=None):
    """Site material takeoff from the CURRENT procurement quantities (q: code -> procure qty),
    plus door / window items from the drawing's Schedule of Openings. Tile sizes, paint systems
    and door types follow the item wording (names: code -> item text), so a spec profile
    carries through to the material list."""
    g = lambda c: float(q.get(c, 0.0) or 0.0)
    nm = lambda c: (names or {}).get(c, "") or ""
    wet_lbl, wet_box = _tile_spec(nm("FLR-02"), ("300×300", 0.90))
    dado_lbl, dado_box = _tile_spec(nm("FLR-05"), ("300×600", 1.08))
    bal_lbl, bal_box = _tile_spec(nm("FLR-03"), ("300×300", 0.90))
    wet_kind = "Matt Anti-Skid Vitrified" if "vitrified" in nm("FLR-02").lower() else "Anti-Skid"
    int_paint = "OBD Acrylic" if "OBD" in nm("FIN-02").upper() else "Emulsion"
    ext_paint = "Texture Finish" if "TEXTURE" in nm("FIN-04").upper() else "Weathercoat"
    toilet_door = "Laminated flush toilet door shutter" if "LAMINATED" in nm("DRW-03").upper() else "WPC / FRP toilet door shutter"
    aac_vol_proc = round(masonry_vol_net * 1.05, 2)
    raw = [
        ("Ready-Mix Concrete (M30/M35 RMC — Slab, Walls, Columns, Beams)", "cu.m", round(g("RCC-01") + g("RCC-02") + g("RCC-06") + g("RCC-07"), 2)),
        (f"Reinforcement Steel ({_steel_grade(nm('RCC-03'))} — Thumb-Rule)", "MT", g("RCC-03")),
        ("AAC Blocks (600×200×150mm equiv.)", "Nos", math.ceil(aac_vol_proc / 0.018) if aac_vol_proc > 0 else 0),
        ("AAC Block Jointing Adhesive (40kg Bags)", "Bags", math.ceil(g("MSN-01") / 12.0) if g("MSN-01") > 0 else 0),
        ("Vitrified Floor Tiles 600×1200 (Boxes @ 1.44 m²)", "Boxes", math.ceil(g("FLR-01") / 1.44)),
        (f"Toilet Floor Tiles {wet_lbl} {wet_kind} (Boxes @ {wet_box:.2f} m²)", "Boxes", math.ceil(g("FLR-02") / wet_box)),
        (f"Balcony / Dry Balcony Anti-Skid Floor Tiles {bal_lbl} (Boxes @ {bal_box:.2f} m²)", "Boxes", math.ceil((g("FLR-03") + g("FLR-04")) / bal_box)),
        (f"Wall Dado Tiles {dado_lbl} (Boxes @ {dado_box:.2f} m²)", "Boxes", math.ceil(g("FLR-05") / dado_box)),
        ("OPC/PPC Cement (50kg Bags — Ext Plaster & Bedding)", "Bags", math.ceil(g("FIN-04") * 0.18 + (g("FLR-01") + g("FLR-02") + g("FLR-03") + g("FLR-04")) * 0.22)),
        ("Gypsum Plaster (25kg Bags @ 2.2 m²/bag)", "Bags", math.ceil(g("FIN-01") / 2.2)),
        ("Wall Putty (40kg Bags @ 22 m²/bag)", "Bags", math.ceil((g("FIN-02") + g("FIN-03")) / 22.0)),
        (f"Interior {int_paint} & Ceiling Paint (2 Coats)", "Liters", math.ceil((g("FIN-02") + g("FIN-03")) / 6.5)),
        (f"Exterior {ext_paint} Paint (2 Coats)", "Liters", math.ceil(g("FIN-04") / 5.5)),
    ]
    # Doors & windows (from the opening schedule: exact sizes x tag counts)
    ops = openings or {}
    doors = sorted(((c, o) for c, o in ops.items() if o.get("kind") in ("door", "fire") and o.get("count")), key=lambda x: -x[1]["w"])
    glazed = [(c, o) for c, o in ops.items() if o.get("kind") in ("window", "slider") and o.get("count")]
    for c, o in doors:
        typ = "Fire-rated door shutter" if o["kind"] == "fire" else ("Main door shutter" if o["w"] >= 1.0 else ("Flush door shutter" if o["w"] >= 0.8 else toilet_door))
        raw.append((f"{typ} {c} ({int(round(o['w'] * 1000))}×{int(round(o['h'] * 1000))} mm)", "Nos", int(o["count"])))
    if doors:
        raw.append(("Door frames (2 jambs + head)", "RMT", round(sum(o["count"] * (2 * o["h"] + o["w"]) for _, o in doors) * 1.05, 2)))
        raw.append(("Door hardware sets (hinges, lock / latch, stopper)", "Sets", int(sum(o["count"] for _, o in doors))))
    if glazed:
        raw.append(("UPVC / aluminium window & slider frames (perimeter)", "RMT", round(sum(o["count"] * 2 * (o["w"] + o["h"]) for _, o in glazed) * 1.03, 2)))
        raw.append(("Glass (toughened / clear, net of frames)", "sq.m", round(sum(o["count"] * o["w"] * o["h"] for _, o in glazed) * 0.88 * 1.05, 2)))
        raw.append(("Window hardware sets (handles, rollers / hinges)", "Sets", int(sum(o["count"] for _, o in glazed))))
    return [{"material": m, "unit": u, "qty_1_flr": qq, "qty_total": round(qq * num_floors, 2)} for m, u, qq in raw]


def compute_industrial_boq(
    walls_union,
    solid_footprint,
    toilet_floors=None,
    sitout_floors=None,
    wash_floors=None,
    room_labels=None,
    floor_height: float = 3.00,
    slab_thickness: float = 0.15,
    dado_height: float = 2.10,
    ext_opening_pct: float = 18.0,
    int_opening_pct: float = 12.0,
    rcc_min_thick: float = 0.175,
    wall_structure: str = "thickness",
    structure_note: str = "",
    openings_as_gaps: bool = False,
    rcc_marked=None,
    openings=None,
    cx: float = 0.0,
    cy: float = 0.0,
    num_floors: int = 1,
    contingency_pct: float = 3.0,
    gst_pct: float = 18.0,
    rates_override=None,
    project_name: str = "Architectural Typical Floor",
    include_provisional: bool = True,
    flats_per_floor: int = 0,
):
    toilet_floors = toilet_floors or []
    sitout_floors = sitout_floors or []
    wash_floors = wash_floors or []
    room_labels = room_labels or []
    num_floors = max(1, int(num_floors))
    flats_n = int(flats_per_floor) if flats_per_floor and int(flats_per_floor) > 0 else _estimate_flats_from_labels(room_labels)

    rates = dict(DEFAULT_RATES)
    if rates_override:
        for k, v in rates_override.items():
            try:
                rates[k] = float(v)
            except Exception:
                pass

    clear_height = max(floor_height - slab_thickness, 2.10)
    _ext_pct, _int_pct = ext_opening_pct, int_opening_pct  # factors set once wall faces are known

    # 1. Footprint & Flooring Breakdown
    gross_slab_sqm = solid_footprint.area if solid_footprint and not solid_footprint.is_empty else 0.0
    gross_slab_sqft = gross_slab_sqm * SQM_TO_SQFT
    walls_in_slab = walls_union.intersection(solid_footprint) if (walls_union and not walls_union.is_empty) else Polygon()
    wall_footprint_sqm = walls_in_slab.area
    net_floor_geom = solid_footprint.difference(walls_union) if (solid_footprint and not solid_footprint.is_empty) else Polygon()
    net_carpet_sqm = net_floor_geom.area

    toilet_u = _safe_union(toilet_floors).intersection(net_floor_geom)
    sitout_u = _safe_union(sitout_floors).intersection(net_floor_geom)
    wash_u = _safe_union(wash_floors).intersection(net_floor_geom)

    # Label-driven fallback when PDF has no sunk-slab fills
    room_cells = [p for p in _extract_polys(solid_footprint.difference(walls_union.buffer(0.08))) if 0.8 <= p.area <= 28.0]
    fb_toilet_sqm, fb_toilet_perim, toilet_count = 0.0, 0.0, 0
    fb_sitout_sqm, balcony_count = 0.0, 0
    fb_wash_sqm, fb_wash_perim = 0.0, 0.0
    bed_count = 0

    for lbl in room_labels:
        nm = str(lbl.get("name", "")).upper()
        pt = Point(lbl["x"] + cx, lbl["y"] + cy)
        cell = next((c for c in room_cells if c.contains(pt)), None)
        dims = _parse_single_dim_m(str(lbl.get("dim", "") or ""))
        # Printed room size (e.g. "1450x2450") is the architect's exact figure -> use it first.
        # A measured cell can leak through a door gap into the next room, so it is only used
        # when no size is printed, and only if it is a plausible single-room size.
        if dims:
            area_est, perim_est = dims[0] * dims[1], 2.0 * (dims[0] + dims[1])
        elif cell is not None and cell.area <= 12.0:
            area_est, perim_est = cell.area, cell.length
        else:
            area_est, perim_est = 0.0, 0.0
        if "BEDROOM" in nm:
            bed_count += 1
        if any(k in nm for k in ("TOILET", "BATH", "WC")):
            toilet_count += 1
            if toilet_u.is_empty:
                fb_toilet_sqm += area_est if area_est > 0 else 3.2
                fb_toilet_perim += perim_est if perim_est > 0 else 7.2
        elif any(k in nm for k in ("DRY BALCONY", "WASH", "UTILITY", "SERVICE SLAB")):
            if wash_u.is_empty:
                fb_wash_sqm += area_est if area_est > 0 else 3.5
                fb_wash_perim += perim_est if perim_est > 0 else 7.5
        elif any(k in nm for k in ("BALCONY", "SITOUT", "TERRACE", "VERANDAH")):
            balcony_count += 1
            if sitout_u.is_empty:
                fb_sitout_sqm += area_est if area_est > 0 else 5.0

    toilet_sqm = toilet_u.area if not toilet_u.is_empty else fb_toilet_sqm
    sitout_sqm = sitout_u.area if not sitout_u.is_empty else fb_sitout_sqm
    wash_sqm = wash_u.area if not wash_u.is_empty else fb_wash_sqm
    wet_total_sqm = toilet_sqm + sitout_sqm + wash_sqm
    main_vitrified_sqm = max(0.0, net_carpet_sqm - wet_total_sqm)

    # 2. Structural RCC vs. AAC Partition Masonry
    # External wall face (ray-cast) and the gross façade (slab outline). A continuous façade has
    # ext face ~ outline; when doors/windows are drawn as gaps in the walls (normal CAD practice)
    # the measured faces already exclude the openings, so the % deductions must not be applied again.
    ext_wall_face_m = _external_face_length(walls_in_slab, solid_footprint)
    facade_outline_m = sum(p.exterior.length for p in _extract_polys(solid_footprint))
    facade_wall_ratio = ext_wall_face_m / facade_outline_m if facade_outline_m > 0 else 1.0
    openings_as_gaps = bool(openings_as_gaps or facade_wall_ratio < 0.90)
    ext_factor = 1.0 if openings_as_gaps else max(0.0, 1.0 - (_ext_pct / 100.0))
    int_factor = 1.0 if openings_as_gaps else max(0.0, 1.0 - (_int_pct / 100.0))

    # wall_structure: "thickness" -> walls >= rcc_min_thick are RCC; "none" -> the drawing's walls
    # are all non-structural masonry (RCC walls/columns come from the structural drawings).
    # "marked": only walls the drawing marks as RCC (X inside the outline); "none": no RCC walls.
    marked = _safe_union(rcc_marked or []).intersection(walls_in_slab) if rcc_marked else Polygon()
    if wall_structure == "none":
        rcc_geom = Polygon()
    elif wall_structure == "marked":
        rcc_geom = marked
    else:
        rcc_geom, _ = _split_rcc_vs_masonry(walls_in_slab, rcc_min_thick=rcc_min_thick)
        if not marked.is_empty:
            rcc_geom = unary_union([rcc_geom, marked])
    masonry_geom = walls_in_slab.difference(rcc_geom) if not rcc_geom.is_empty else walls_in_slab
    # RCC walls run slab-soffit to slab-top: clear height (the slab depth is in RCC-01), and
    # shear walls are not reduced by window openings.
    rcc_wall_cum = rcc_geom.area * clear_height
    rcc_slab_cum = gross_slab_sqm * slab_thickness
    beams_stair_cum = rcc_slab_cum * 0.15  # Provisional 15% for drop beams & staircase waist slab

    rebar_net_mt = (rcc_slab_cum * 0.095) + (rcc_wall_cum * 0.140)
    shuttering_sqm = gross_slab_sqm + (rcc_geom.length * clear_height)

    masonry_area_sqm = _centreline_length(masonry_geom) * clear_height * int_factor
    masonry_vol_cum = masonry_geom.area * clear_height * int_factor

    # 3. External vs. Internal Wall Faces
    total_wall_face_m = walls_in_slab.length
    # (ext_wall_face_m computed above: ray-cast faces that look out of the building)
    int_wall_face_m = max(0.0, total_wall_face_m - ext_wall_face_m)

    # 4. Wet Area Dado, Waterproofing & Skirting
    toilet_perim_m = toilet_u.length if not toilet_u.is_empty else fb_toilet_perim
    toilet_dado_sqm = max(0.0, toilet_perim_m * dado_height * 0.88)
    wet_perim_m = toilet_perim_m + (wash_u.length if not wash_u.is_empty else fb_wash_perim)
    waterproofing_sqm = wet_total_sqm + (wet_perim_m * 0.30)
    skirting_rmt = max(0.0, (int_wall_face_m - toilet_perim_m) * int_factor)

    # 5. Plaster & Painting
    int_plaster_sqm = max(0.0, (int_wall_face_m * clear_height * int_factor) - toilet_dado_sqm)
    ext_plaster_sqm = ext_wall_face_m * floor_height * ext_factor
    if openings_as_gaps:
        # Gap-drawn façade openings still have wall above them (lintel + slab edge, from the
        # 2.10 m head height up to the next floor), which a plan cut never shows.
        ext_plaster_sqm += max(0.0, facade_outline_m - ext_wall_face_m) * max(0.0, floor_height - 2.10)
    ceiling_paint_sqm = net_carpet_sqm

    # 6. Doors, Windows, Railings, Kitchen & MEP quantities
    n_main_doors = flats_n
    n_int_doors = max(bed_count, flats_n * 2)
    n_toilet_doors = max(toilet_count, flats_n * 2)
    n_fire_doors = 0
    # Window allowance = opening % of the GROSS façade. With gap-drawn openings the measured wall
    # faces are already net of windows, so use the slab outline as the gross façade length.
    facade_gross_m = facade_outline_m if openings_as_gaps else ext_wall_face_m
    win_slider_sqm = facade_gross_m * floor_height * (ext_opening_pct / 100.0)
    railing_rmt = max(balcony_count * 3.5, flats_n * 4.0)
    granite_frame_rmt = (n_toilet_doors * 5.2) + (win_slider_sqm * 1.4)
    # Drawing has a Schedule of Openings + tags -> exact counts and sizes replace the allowances.
    opening_basis = "Provisional"
    ops = {c: o for c, o in (openings or {}).items() if o.get("count", 0) > 0}
    if ops:
        opening_basis = "CAD Schedule"
        doors = [o for o in ops.values() if o["kind"] == "door"]
        n_main_doors = sum(o["count"] for o in doors if o["w"] >= 1.0)
        n_int_doors = sum(o["count"] for o in doors if 0.8 <= o["w"] < 1.0)
        n_toilet_doors = sum(o["count"] for o in doors if o["w"] < 0.8)
        n_fire_doors = sum(o["count"] for o in ops.values() if o["kind"] == "fire")
        glazed = [o for o in ops.values() if o["kind"] in ("window", "slider")]
        win_slider_sqm = sum(o["count"] * o["w"] * o["h"] for o in glazed)
        # granite: toilet-door frames (2 jambs + head) + window sills
        granite_frame_rmt = sum(o["count"] * (2 * o["h"] + o["w"]) for o in doors if o["w"] < 0.8) + \
            sum(o["count"] * o["w"] for o in ops.values() if o["kind"] == "window")

    parsed_text_sqm, dims_matched, dims_total = _parse_label_areas(room_labels)
    # Keep labeled-room carpet area available for single-flat layouts that include external passages/shafts
    labeled_carpet_sqm = parsed_text_sqm if parsed_text_sqm > 0 else net_carpet_sqm

    # Core Civil & Finishes Items (always active)
    raw_items = [
        ("RCC-01", "Structure (RCC)", "RCC Floor Slab Concrete (M30 RMC, pumped & vibrated)", "CAD Measured", "cu.m", rcc_slab_cum, 3.0, False),
        ("RCC-02", "Structure (RCC)", {
            "none": "RCC Shear Walls & Columns — none billed (set as all non-structural)",
            "marked": f"RCC Shear & Lift-Core Walls — X-marked in drawing ({len(rcc_marked or [])} walls, M35 RMC); columns per structural drg.",
        }.get(wall_structure, f"RCC Shear Walls & Columns (>= {int(rcc_min_thick*1000)}mm, M35 RMC)"), "CAD Measured", "cu.m", rcc_wall_cum, 3.0, False),
        ("RCC-03", "Structure (RCC)", "Reinforcement Steel Fe500D (95 kg/m³ slab, 140 kg/m³ walls)", "Thumb-Rule", "MT", rebar_net_mt, 4.0, False),
        ("RCC-04", "Structure (RCC)", "Centering & Shuttering (Slab Soffit + RCC Wall Faces)", "CAD Measured", "sq.m", shuttering_sqm, 2.0, False),
        ("RCC-05", "Structure (RCC)", "Drop Beams & Staircase Waist Slab Allowance (15% of slab, incl. steel)", "Provisional", "cu.m", beams_stair_cum, 3.0, True),
        ("MSN-01", "Masonry", (f"AAC Blockwork Partitions (< {int(rcc_min_thick*1000)}mm, w/ block adhesive)" if wall_structure == "thickness" else "AAC Blockwork Walls — all non-structural walls, 100–200mm (w/ block adhesive)"), "CAD Measured", "sq.m", masonry_area_sqm, 5.0, False),
        ("FLR-01", "Flooring", "Main Vitrified Tile Flooring (600×1200 GVT, Living/Bed/Kitchen/Lobby)", "CAD Measured", "sq.m", main_vitrified_sqm, 7.0, False),
        ("FLR-02", "Flooring", "Anti-Skid Ceramic Toilet Flooring (300×300mm)", "CAD Measured", "sq.m", toilet_sqm, 8.0, False),
        ("FLR-03", "Flooring", "Balcony / Sitout Anti-Skid Flooring", "CAD Measured", "sq.m", sitout_sqm, 7.0, False),
        ("FLR-04", "Flooring", "Dry Balcony / Wash / Service Slab Flooring", "CAD Measured", "sq.m", wash_sqm, 8.0, False),
        ("FLR-05", "Flooring", f"Toilet Wall Dado Tiling (300×600mm, up to {dado_height:.1f}m)", "CAD Measured", "sq.m", toilet_dado_sqm, 10.0, False),
        ("FLR-06", "Flooring", "Vitrified Tile Skirting (100mm high)", "CAD Measured", "RMT", skirting_rmt, 7.0, False),
        ("WTP-01", "Waterproofing", "Wet Area Waterproofing (2-coat chemical + 300mm vertical turn-up)", "CAD Measured", "sq.m", waterproofing_sqm, 5.0, False),
        ("FIN-01", "Finishes", "Internal Gypsum Plaster (12mm avg, net of dado & openings)", "CAD Measured", "sq.m", int_plaster_sqm, 5.0, False),
        ("FIN-02", "Finishes", "Internal Wall Putty (2 coats) + Primer + Emulsion Paint", "CAD Measured", "sq.m", int_plaster_sqm, 5.0, False),
        ("FIN-03", "Finishes", "Ceiling Putty + Primer + OBD Paint", "CAD Measured", "sq.m", ceiling_paint_sqm, 5.0, False),
        ("FIN-04", "Finishes", "External Sand-Faced Plaster + Acrylic Weathercoat Paint", "CAD Measured", "sq.m", ext_plaster_sqm, 5.0, False),
        # Provisional Turnkey Additions
        ("DRW-01", "Doors & Windows", ("Main Entrance Doors w/ Veneer, Frame & Hardware (≥1000mm, per opening schedule)" if ops else f"Main Entrance Doors w/ Veneer, Frame & Hardware ({flats_n} flats/flr)"), opening_basis, "Nos", n_main_doors, 0.0, True),
        ("DRW-02", "Doors & Windows", ("Internal Flush Doors w/ Frame & Hardware (800–999mm, per schedule)" if ops else "Internal Bedroom Flush Doors w/ Frame & Hardware"), opening_basis, "Nos", n_int_doors, 0.0, True),
        ("DRW-03", "Doors & Windows", ("Toilet WPC/FRP Waterproof Doors w/ Granite Frame (<800mm, per schedule)" if ops else "Toilet WPC/FRP Waterproof Doors w/ Granite Frame"), opening_basis, "Nos", n_toilet_doors, 0.0, True),
        ("DRW-04", "Doors & Windows", ("UPVC / Aluminium Windows, Ventilators & Sliding Doors (sizes × tag counts from schedule)" if ops else f"UPVC / Aluminium Sliding Doors & Windows ({ext_opening_pct:.0f}% ext. openings)"), opening_basis, "sq.m", win_slider_sqm, 3.0, True),
        ("DRW-05", "Doors & Windows", "Balcony Toughened Glass / MS Safety Railings", "Provisional", "RMT", railing_rmt, 2.0, True),
        ("DRW-06", "Doors & Windows", "Granite Window Sills & Door Jamb Frames", opening_basis, "RMT", granite_frame_rmt, 5.0, True),
        ("DRW-07", "Doors & Windows", "Fire-Rated Doors (2-hr, frame & panic hardware)", opening_basis, "Nos", n_fire_doors, 0.0, True),
        ("KIT-01", "Kitchen & Fixtures", "Granite Kitchen Otta, Dado, SS Sink & Hardware", "Provisional", "Flat", flats_n, 0.0, True),
        ("MEP-01", "MEP & Lifts (Prov.)", "Internal Electrical, Concealed Wiring, Switches & DB Allowance", "Provisional", "sq.ft", gross_slab_sqft, 0.0, True),
        ("MEP-02", "MEP & Lifts (Prov.)", "Plumbing, CPVC/UPVC Piping, Sanitaryware & CP Fittings Allowance", "Provisional", "Flat", flats_n, 0.0, True),
        ("MEP-03", "MEP & Lifts (Prov.)", "Firefighting, Sprinklers & Hydrant Riser Share Allowance", "Provisional", "sq.ft", gross_slab_sqft, 0.0, True),
        ("MEP-04", "MEP & Lifts (Prov.)", "Passenger & Stretcher Lifts (Provisional Share per Floor)", "Provisional", "Floor", 1.0, 0.0, True),
    ]

    items = []
    qty_map = {}
    for code, cat, desc, basis, unit, net_q, wast, is_prov in raw_items:
        net_q = round(net_q, 2)
        proc_q = round(net_q * (1.0 + wast / 100.0), 2)
        qty_map[code] = proc_q
        items.append({
            "code": code,
            "category": cat,
            "item": desc,
            "basis": basis,
            "unit": unit,
            "net_qty": net_q,
            "base_net_qty": net_q,
            "wastage_pct": wast,
            "procure_qty": proc_q,
            "total_qty": round(proc_q * num_floors, 2),
            "rate": float(rates.get(code, 0.0)),
            "is_provisional": is_prov,
            "active": True if (not is_prov or include_provisional) else False,
            "amount_1_flr": 0.0,
            "amount_total": 0.0,
        })

    materials = _build_materials({it["code"]: it["procure_qty"] for it in items}, masonry_vol_cum, num_floors,
                                 {c: o for c, o in ops.items()})

    return recalculate_boq_totals(
        {
            "meta": {
                "project_name": project_name,
                "generated_at": datetime.now().strftime("%d %b %Y, %I:%M %p"),
            },
            "summary": {
                "gross_slab_sqm": round(gross_slab_sqm, 2),
                "gross_slab_sqft": round(gross_slab_sqft, 1),
                "net_carpet_sqm": round(net_carpet_sqm, 2),
                "net_carpet_sqft": round(net_carpet_sqm * SQM_TO_SQFT, 1),
                "wall_footprint_sqm": round(wall_footprint_sqm, 2),
                "rcc_wall_footprint_sqm": round(rcc_geom.area, 2),
                "masonry_vol_net_cum": round(masonry_vol_cum, 3),
                "wall_structure": wall_structure,
                "openings_as_gaps": bool(openings_as_gaps),
                "openings_schedule": {c: {"w": o["w"], "h": o["h"], "count": o["count"], "kind": o["kind"]} for c, o in ops.items()},
                "facade_wall_ratio": round(facade_wall_ratio, 3),
                "structure_note": structure_note,
                "parsed_cad_text_sqm": parsed_text_sqm,
                "dims_matched": dims_matched,
                "dims_total": dims_total,
                "num_floors": num_floors,
                "flats_per_floor": flats_n,
                "detected_flats": flats_n,
                "include_provisional": bool(include_provisional),
                "single_unit": False,
                "use_labeled_carpet": False,
                "labeled_carpet_sqm": round(labeled_carpet_sqm, 2),
                "contingency_pct": float(contingency_pct),
                "gst_pct": float(gst_pct),
                "assumptions": {
                    "floor_height_m": floor_height,
                    "slab_thickness_m": slab_thickness,
                    "clear_height_m": round(clear_height, 2),
                    "ext_opening_deduction_pct": ext_opening_pct,
                    "int_opening_deduction_pct": int_opening_pct,
                },
            },
            "items": items,
            "materials": materials,
        }
    )


def _build_scope_notes(include_provisional: bool, single_unit: bool = False, names=None):
    notes = _build_scope_notes_raw(include_provisional, single_unit)
    nm = lambda c: (names or {}).get(c, "") or ""
    steel = _steel_grade(nm("RCC-03"))
    wet = nm("FLR-02").lower()
    floor_word = "vitrified" if ("vitrified" in wet and "anti" not in wet) else "vitrified/anti-skid"
    fix = lambda t: t.replace("Fe500D", steel).replace("vitrified/anti-skid", floor_word)
    return {k: ([fix(t) for t in v] if isinstance(v, list) else v) for k, v in notes.items()}


def _build_scope_notes_raw(include_provisional: bool, single_unit: bool = False):
    if single_unit:
        return {
            "inclusions": [
                "Single-unit RCC slab/walls, AAC partitions, flooring, toilet dado, skirting, waterproofing & internal plaster/paint (CAD Measured).",
                "Provisional allowances for 1 main door, internal/toilet doors, kitchen otta, electrical & plumbing (locked to 1 flat).",
                "External plaster & UPVC windows adjusted to 50% exposed facade (accounting for shared party/corridor walls).",
            ],
            "exclusions": [
                "Vertical transport (lifts), common lobbies, corridors & staircases.",
                "Substructure (piling/foundation), podium/basement parking, refuge floors, OHT/LMR & terrace waterproofing.",
                "External site development, STP/WTP, DG sets, solar, approvals & consultant fees.",
            ],
        }
    if include_provisional:
        inclusions = [
            "Typical-floor RCC slab, RCC walls shown in the plan, shuttering & thumb-rule Fe500D rebar (columns only when entered from the structural drawings).",
            "AAC blockwork partitions, vitrified/anti-skid flooring, dado, skirting, waterproofing, plaster & painting (CAD Measured).",
            "Provisional allowances for drop beams/staircases, doors, windows, balcony railings, granite frames, kitchen otta, MEP & lifts.",
        ]
        exclusions = [
            "Substructure: excavation, piling, footings, plinth beams & underground water tanks.",
            "Non-typical floors: basement/podium parking, ground entrance lobby, refuge floors, OHT, LMR & terrace waterproofing.",
            "External site development, STP/WTP, DG sets, solar, approvals/liasoning & architect/consultant fees.",
        ]
    else:
        inclusions = [
            "Typical-floor RCC slab, RCC walls shown in the plan, shuttering & thumb-rule Fe500D rebar (columns only when entered from the structural drawings).",
            "AAC blockwork partitions, vitrified/anti-skid flooring, toilet dado, skirting, wet-area waterproofing, internal/external plaster & paint.",
        ]
        exclusions = [
            "Doors, windows, sliders, balcony railings, granite frames & kitchen otta/fixtures (toggle Turnkey Mode to include).",
            "MEP & Vertical Transport: electrical, plumbing, sanitaryware/CP fittings, firefighting & lifts.",
            "Substructure (piling/foundation), drop beams/staircases, podium/basement parking, refuge floors, lobby, OHT/LMR & terrace.",
        ]
    return {"inclusions": inclusions, "exclusions": exclusions}


STRUCT_STEEL_MT_PER_CUM = {"RCC-06": 0.180, "RCC-07": 0.150}   # thumb rules: columns, beams


def _apply_structural(boq_data):
    """Columns & beams typed in from the structural drawings (per floor) -> RCC-06 / RCC-07, plus their
    steel (RCC-03) and formwork (RCC-04). With beams entered, RCC-05 drops to a 5 % staircase allowance."""
    s, items = boq_data["summary"], boq_data["items"]
    st = s.get("structural") or {}
    a = s.get("assumptions", {}) or {}
    clear_h = float(a.get("clear_height_m") or s.get("clear_height_m") or 2.85)
    slab_t = float(a.get("slab_thickness_m") or s.get("slab_thickness_m") or 0.15)
    g = lambda k: float(st.get(k, 0) or 0)
    col_cum = g("cols_n") * g("col_w") * g("col_d") * clear_h
    beam_drop = max(0.0, g("beam_d") - slab_t)
    beam_cum = g("beam_len") * g("beam_w") * beam_drop
    col_form = g("cols_n") * 2 * (g("col_w") + g("col_d")) * clear_h
    beam_form = g("beam_len") * (2 * beam_drop + g("beam_w"))
    for it in items:
        it.setdefault("orig_base", it.get("base_net_qty", it["net_qty"]))
    by = {it["code"]: it for it in items}
    if col_cum > 0 or beam_cum > 0:
        idx = next((i for i, it in enumerate(items) if it["code"] == "RCC-05"), 4) + 1
        for code, desc in (("RCC-07", "RCC Beams below slab (M30 RMC) — from structural drawings"),
                           ("RCC-06", "RCC Columns (M35 RMC) — from structural drawings")):
            if code not in by:
                it = {"code": code, "category": "Structure (RCC)", "item": desc, "basis": "Structural Input", "unit": "cu.m",
                      "net_qty": 0.0, "base_net_qty": 0.0, "orig_base": 0.0, "wastage_pct": 3.0, "procure_qty": 0.0,
                      "total_qty": 0.0, "rate": float(DEFAULT_RATES[code]), "is_provisional": False, "active": True,
                      "amount_1_flr": 0.0, "amount_total": 0.0}
                items.insert(idx, it)
                by[code] = it
    if "RCC-06" in by: by["RCC-06"]["base_net_qty"] = round(col_cum, 3)
    if "RCC-07" in by: by["RCC-07"]["base_net_qty"] = round(beam_cum, 3)
    if "RCC-03" in by:
        by["RCC-03"]["base_net_qty"] = round(by["RCC-03"]["orig_base"] + col_cum * STRUCT_STEEL_MT_PER_CUM["RCC-06"]
                                             + beam_cum * STRUCT_STEEL_MT_PER_CUM["RCC-07"], 3)
    if "RCC-04" in by:
        by["RCC-04"]["base_net_qty"] = round(by["RCC-04"]["orig_base"] + col_form + beam_form, 2)
    if "RCC-05" in by:
        r5 = by["RCC-05"]
        if beam_cum > 0:
            r5["base_net_qty"] = round(r5["orig_base"] / 3.0, 3)
            r5["item"] = "Staircase Waist Slab & Landing Allowance (5% of slab, incl. steel)"
        else:
            r5["base_net_qty"] = r5["orig_base"]
            r5["item"] = "Drop Beams & Staircase Waist Slab Allowance (15% of slab, incl. steel)"


def recalculate_boq_totals(
    boq_data: dict,
    rates_override=None,
    num_floors=None,
    contingency_pct=None,
    gst_pct=None,
    include_provisional=None,
    single_unit=None,
    use_labeled_carpet=None,
    structural=None,
    item_names=None,
):
    s = boq_data["summary"]
    if num_floors is not None:
        s["num_floors"] = max(1, int(num_floors))
    if contingency_pct is not None:
        s["contingency_pct"] = float(contingency_pct)
    if gst_pct is not None:
        s["gst_pct"] = float(gst_pct)
    if include_provisional is not None:
        s["include_provisional"] = bool(include_provisional)
    if single_unit is not None:
        s["single_unit"] = bool(single_unit)
    if use_labeled_carpet is not None:
        s["use_labeled_carpet"] = bool(use_labeled_carpet)

    if structural is not None:
        st = {}
        for k in ("cols_n", "col_w", "col_d", "beam_len", "beam_w", "beam_d"):
            v = float(structural.get(k) or 0.0)
            if v < 0 or v > 1e5:
                raise ValueError(f"{k} out of range")
            st[k] = v
        s["structural"] = st
    _apply_structural(boq_data)
    n = s["num_floors"]
    cont_p = s["contingency_pct"]
    gst_p = s["gst_pct"]
    inc_prov = s.get("include_provisional", True)
    is_single = s.get("single_unit", False)
    use_lbl = bool(is_single and s.get("use_labeled_carpet", False) and s.get("labeled_carpet_sqm", 0.0) > 0)

    eff_net_sqm = s["labeled_carpet_sqm"] if use_lbl else s["net_carpet_sqm"]
    eff_net_sqft = round(eff_net_sqm * SQM_TO_SQFT, 1)
    s["active_net_carpet_sqm"] = round(eff_net_sqm, 2)
    s["active_net_carpet_sqft"] = eff_net_sqft

    s["flats_per_floor"] = 1 if is_single else s.get("detected_flats", s.get("flats_per_floor", 1))
    if is_single:
        s["mode_label"] = "Single Flat / Unit Turnkey Estimate (50% Exposed Facade, Excl. Lifts)"
    elif inc_prov:
        s["mode_label"] = "Full Turnkey Typical-Floor Estimate (Civil + Provisional MEP/Doors)"
    else:
        s["mode_label"] = "Typical-Floor Civil & Core Finishes Only"
    _nm0 = {it["code"]: (item_names or {}).get(it["code"]) or it["item"] for it in boq_data["items"]}
    s["scope"] = _build_scope_notes(inc_prov, single_unit=is_single, names=_nm0)
    if s.get("wall_structure") == "none":
        s["scope"]["exclusions"] = s["scope"]["exclusions"] + [
            "RCC shear walls & columns: set as not in this plan — all drawn walls billed as AAC; add structural RCC from the R.C.C. consultant's drawings."
        ]
    elif s.get("wall_structure") == "marked":
        s["scope"]["exclusions"] = s["scope"]["exclusions"] + [
            "RCC columns & beams: not shown in this architectural plan — take from the R.C.C. consultant's drawings (X-marked shear / lift-core walls ARE included in RCC-02)."
        ]

    st_in = s.get("structural") or {}
    if (st_in.get("cols_n", 0) and st_in.get("col_w", 0)) or (st_in.get("beam_len", 0) and st_in.get("beam_w", 0)):
        s["scope"]["inclusions"] = s["scope"].get("inclusions", []) + [
            "RCC columns / beams: quantities typed in from the structural drawings (RCC-06 / RCC-07), with their steel and formwork added to RCC-03 / RCC-04."
        ]
        s["scope"]["exclusions"] = [e for e in s["scope"]["exclusions"] if not e.startswith("RCC columns & beams")]

    if item_names:
        for it in boq_data["items"]:
            nm = item_names.get(it["code"])
            if isinstance(nm, str) and 3 <= len(nm.strip()) <= 200:
                it["item"] = nm.strip()
    trade_totals = {}
    direct_1 = 0.0
    for it in boq_data["items"]:
        if rates_override and it["code"] in rates_override:
            it["rate"] = float(rates_override[it["code"]])
        base_q = it.get("base_net_qty", it["net_qty"])
        if is_single:
            if it["code"] in ("DRW-01", "KIT-01", "MEP-02"):
                it["net_qty"] = 1.0
            elif it["code"] == "FIN-04" or (it["code"] == "DRW-04" and not s.get("openings_schedule")):
                it["net_qty"] = round(base_q * 0.50, 2)   # schedule-counted windows are exact: not halved
            elif use_lbl and it["code"] == "FIN-03":
                it["net_qty"] = round(eff_net_sqm, 2)
            elif use_lbl and it["code"] == "FLR-01":
                wet_items_sqm = sum(
                    x["net_qty"] for x in boq_data["items"] if x["code"] in ("FLR-02", "FLR-03", "FLR-04")
                )
                it["net_qty"] = round(max(0.0, eff_net_sqm - wet_items_sqm), 2)
            else:
                it["net_qty"] = base_q
            it["active"] = False if it["code"] == "MEP-04" else True
        else:
            it["net_qty"] = base_q
            it["active"] = True if (not it.get("is_provisional") or inc_prov) else False
        it["procure_qty"] = round(it["net_qty"] * (1.0 + it["wastage_pct"] / 100.0), 2)
        it["total_qty"] = round(it["procure_qty"] * n, 2)
        if it["active"]:
            it["amount_1_flr"] = round(it["procure_qty"] * it["rate"], 2)
            it["amount_total"] = round(it["total_qty"] * it["rate"], 2)
            direct_1 += it["amount_1_flr"]
            cat = it["category"]
            trade_totals[cat] = round(trade_totals.get(cat, 0.0) + it["amount_1_flr"], 2)
        else:
            it["amount_1_flr"] = 0.0
            it["amount_total"] = 0.0

    if "masonry_vol_net_cum" in s:
        boq_data["materials"] = _build_materials(
            {it["code"]: it["procure_qty"] for it in boq_data["items"]}, s["masonry_vol_net_cum"], n,
            s.get("openings_schedule"), {it["code"]: it["item"] for it in boq_data["items"]},
        )
    else:
        for mat in boq_data.get("materials", []):
            mat["qty_total"] = round(mat["qty_1_flr"] * n, 2)

    cont_1 = round(direct_1 * cont_p / 100.0, 2)
    sub_1 = round(direct_1 + cont_1, 2)
    gst_1 = round(sub_1 * gst_p / 100.0, 2)
    grand_1 = round(sub_1 + gst_1, 2)
    grand_all = round(grand_1 * n, 2)
    cost_sqft = round(grand_1 / s["gross_slab_sqft"], 2) if s["gross_slab_sqft"] > 0 else 0.0

    s["financials"] = {
        "direct_cost_1_flr": round(direct_1, 2),
        "contingency_1_flr": cont_1,
        "gst_1_flr": gst_1,
        "grand_total_1_flr": grand_1,
        "grand_total_tower": grand_all,
        "cost_per_sqft_gross": cost_sqft,
        "trade_breakdown_1_flr": trade_totals,
    }
    return boq_data


def boq_to_csv_bytes(boq_data: dict) -> bytes:
    buf = io.StringIO()
    w = csv.writer(buf)
    s = boq_data["summary"]
    f = s["financials"]
    w.writerow(["ARCH3D STUDIO - INDUSTRIAL BOQ & COST ESTIMATION REPORT"])
    w.writerow(["Estimate Scope", s["mode_label"], "Flats/Floor", s["flats_per_floor"], "Typical Floors", s["num_floors"]])
    w.writerow(["Gross Slab Area (sq.m)", s["gross_slab_sqm"], "Gross Slab Area (sq.ft)", s["gross_slab_sqft"], "Cost/sq.ft (Gross, INR)", f["cost_per_sqft_gross"]])
    w.writerow(["1-Floor Grand Total (INR)", f["grand_total_1_flr"], f"Tower Total ({s['num_floors']} Flrs, INR)", f["grand_total_tower"], "Contingency / GST", f"{s['contingency_pct']}% / {s['gst_pct']}%"])
    w.writerow([])
    w.writerow(["Code", "Category", "BOQ Line Item", "Basis", "Unit", "Net Qty (1 Flr)", "Wastage %", "Procure Qty (1 Flr)", f"Total Qty ({s['num_floors']} Flrs)", "Rate (INR)", "Amount 1 Flr (INR)", "Total Amount (INR)"])
    for r in boq_data["items"]:
        if not r.get("active", True):
            continue
        w.writerow([r["code"], r["category"], r["item"], r["basis"], r["unit"], r["net_qty"], r["wastage_pct"], r["procure_qty"], r["total_qty"], r["rate"], r["amount_1_flr"], r["amount_total"]])
    return buf.getvalue().encode("utf-8-sig")


def boq_to_xlsx_bytes(boq_data: dict) -> bytes:
    if openpyxl is None:
        raise RuntimeError("openpyxl is not installed. Run: .venv\\Scripts\\pip.exe install openpyxl")

    wb = openpyxl.Workbook()
    s = boq_data["summary"]
    a = s["assumptions"]
    active_items = [it for it in boq_data["items"] if it.get("active", True)]

    navy_fill = PatternFill("solid", fgColor="1E293B")
    slate_fill = PatternFill("solid", fgColor="334155")
    zebra_fill = PatternFill("solid", fgColor="F8FAFC")
    accent_fill = PatternFill("solid", fgColor="E0F2FE")
    total_fill = PatternFill("solid", fgColor="DCFCE7")
    warn_fill = PatternFill("solid", fgColor="FEF3C7")
    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    h_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
    t_font = Font(name="Calibri", size=14, bold=True, color="0F172A")
    b_font = Font(name="Calibri", size=10, bold=True, color="0F172A")
    r_font = Font(name="Calibri", size=10, color="1E293B")
    inr_fmt = '₹#,##0'
    qty_fmt = '#,##0.00'

    # ---- Sheet 1: Executive Summary ----
    ws1 = wb.active
    ws1.title = "Executive Summary"
    ws1["A1"] = "ARCH3D STUDIO — INDUSTRIAL BOQ & COST SUMMARY"
    ws1["A1"].font = t_font
    ws1["A2"] = f"Project: {boq_data['meta']['project_name']}  |  Scope: {s['mode_label']}  |  Generated: {boq_data['meta']['generated_at']}"
    ws1["A2"].font = Font(name="Calibri", size=10, italic=True, color="475569")

    params = [
        ("Typical Floors (Editable)", s["num_floors"], "#,##0"),
        ("Gross Slab Area / Floor (sq.ft)", s["gross_slab_sqft"], qty_fmt),
        ("Net Clear Floor Area / Floor (sq.ft)", s["net_carpet_sqft"], qty_fmt),
        ("Contingency (%)", s["contingency_pct"], "0.0"),
        ("GST (%)", s["gst_pct"], "0.0"),
        ("Flats / Floor & Floor Height", f"{s['flats_per_floor']} flats  |  {a['floor_height_m']}m (clear {a['clear_height_m']}m)", "@"),
        ("CAD Dimension Audit Coverage", f"{s['parsed_cad_text_sqm']} m² ({s['dims_matched']}/{s['dims_total']} rooms)", "@"),
    ]
    ws1["A4"], ws1["C4"] = "Project Parameter", "Value"
    for col in ("A", "B", "C"):
        ws1[f"{col}4"].fill = navy_fill
        ws1[f"{col}4"].font = h_font
    for idx, (lbl, val, fmt) in enumerate(params, start=5):
        ws1[f"A{idx}"] = lbl
        ws1[f"A{idx}"].font = b_font
        ws1[f"C{idx}"] = val
        ws1[f"C{idx}"].number_format = fmt
        if idx in (5, 8, 9):
            ws1[f"C{idx}"].fill = accent_fill
            ws1[f"C{idx}"].font = b_font
        for col in ("A", "B", "C"):
            ws1[f"{col}{idx}"].border = border

    # ---- Sheet 2: Detailed BOQ (IS-1200) ----
    ws2 = wb.create_sheet("Detailed BOQ (IS-1200)")
    ws2["A1"] = f"DETAILED BILL OF QUANTITIES — {s['mode_label'].upper()}"
    ws2["A1"].font = t_font
    ws2["A2"] = "Edit Rates (Col J) or Floors ('Executive Summary'!C5) — all totals recalculate automatically."
    ws2["A2"].font = Font(name="Calibri", size=10, italic=True, color="475569")

    headers2 = [
        "Code", "Category", "BOQ Line Item & Specification", "Basis", "Unit",
        "Net Qty (1 Flr)", "Wastage %", "Procure Qty (1 Flr)", "Total Qty (Tower)",
        "Rate (INR)", "Amount 1 Flr (INR)", "Total Amount (INR)"
    ]
    for ci, h in enumerate(headers2, start=1):
        cell = ws2.cell(row=4, column=ci, value=h)
        cell.fill = navy_fill
        cell.font = h_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    start_r = 5
    for idx, it in enumerate(active_items):
        r = start_r + idx
        vals = [
            it["code"], it["category"], it["item"], it["basis"], it["unit"],
            it["net_qty"], it["wastage_pct"],
            f"=ROUND(F{r}*(1+G{r}/100),2)",
            f"=ROUND(H{r}*'Executive Summary'!$C$5,2)",
            it["rate"],
            f"=ROUND(H{r}*J{r},2)",
            f"=ROUND(I{r}*J{r},2)",
        ]
        for ci, v in enumerate(vals, start=1):
            c = ws2.cell(row=r, column=ci, value=v)
            c.font = r_font
            c.border = border
            if idx % 2 == 1:
                c.fill = zebra_fill
            if ci == 4 and v in ("Thumb-Rule", "Provisional"):
                c.fill = warn_fill
            if ci in (6, 8, 9):
                c.number_format = qty_fmt
            elif ci == 7:
                c.number_format = "0.0"
            elif ci in (10, 11, 12):
                c.number_format = inr_fmt
            if ci == 10:
                c.fill = accent_fill
                c.font = b_font
    last_r = start_r + len(active_items) - 1
    tot_r = last_r + 1
    ws2[f"C{tot_r}"] = "DIRECT CONSTRUCTION COST SUBTOTAL"
    ws2[f"C{tot_r}"].font = b_font
    ws2[f"K{tot_r}"] = f"=SUM(K{start_r}:K{last_r})"
    ws2[f"L{tot_r}"] = f"=SUM(L{start_r}:L{last_r})"
    for ci in range(1, 13):
        c = ws2.cell(row=tot_r, column=ci)
        c.fill = total_fill
        c.font = b_font
        c.border = border
    ws2[f"K{tot_r}"].number_format = inr_fmt
    ws2[f"L{tot_r}"].number_format = inr_fmt
    ws2.freeze_panes = "A5"
    ws2.auto_filter.ref = f"A4:L{last_r}"

    # Trade-wise Summary Table on Sheet 1
    ws1["A14"] = "Trade / Category"
    ws1["B14"] = "1-Floor Cost (INR)"
    ws1["C14"] = "Tower Cost (INR)"
    ws1["D14"] = "% Share"
    for col in ("A", "B", "C", "D"):
        ws1[f"{col}14"].fill = slate_fill
        ws1[f"{col}14"].font = h_font

    trades = []
    for it in active_items:
        if it["category"] not in trades:
            trades.append(it["category"])

    tr_start = 15
    for i, tr in enumerate(trades):
        r = tr_start + i
        ws1[f"A{r}"] = tr
        ws1[f"B{r}"] = f"=SUMIF('Detailed BOQ (IS-1200)'!$B$5:$B${last_r}, A{r}, 'Detailed BOQ (IS-1200)'!$K$5:$K${last_r})"
        ws1[f"C{r}"] = f"=SUMIF('Detailed BOQ (IS-1200)'!$B$5:$B${last_r}, A{r}, 'Detailed BOQ (IS-1200)'!$L$5:$L${last_r})"
        ws1[f"B{r}"].number_format = inr_fmt
        ws1[f"C{r}"].number_format = inr_fmt
        ws1[f"D{r}"].number_format = "0.0%"
        for col in ("A", "B", "C", "D"):
            ws1[f"{col}{r}"].border = border
    tr_end = tr_start + len(trades) - 1
    sub_r = tr_end + 1
    for r in range(tr_start, tr_end + 1):
        ws1[f"D{r}"] = f"=IF($B${sub_r}>0, B{r}/$B${sub_r}, 0)"

    summary_rows = [
        (sub_r, "Direct Cost Subtotal", f"=SUM(B{tr_start}:B{tr_end})", f"=SUM(C{tr_start}:C{tr_end})"),
        (sub_r + 1, "Contingency", f"=ROUND(B{sub_r}*C8/100,2)", f"=ROUND(C{sub_r}*C8/100,2)"),
        (sub_r + 2, "GST", f"=ROUND((B{sub_r}+B{sub_r+1})*C9/100,2)", f"=ROUND((C{sub_r}+C{sub_r+1})*C9/100,2)"),
        (sub_r + 3, "GRAND TOTAL (INCL. GST)", f"=B{sub_r}+B{sub_r+1}+B{sub_r+2}", f"=C{sub_r}+C{sub_r+1}+C{sub_r+2}"),
        (sub_r + 4, "Cost per sq.ft (Gross Slab Area)", f"=IF(C6>0, ROUND(B{sub_r+3}/C6, 2), 0)", f"=IF(C6*C5>0, ROUND(C{sub_r+3}/(C6*C5), 2), 0)"),
    ]
    for r, lbl, f1, f2 in summary_rows:
        ws1[f"A{r}"] = lbl
        ws1[f"B{r}"] = f1
        ws1[f"C{r}"] = f2
        ws1[f"B{r}"].number_format = inr_fmt
        ws1[f"C{r}"].number_format = inr_fmt
        for col in ("A", "B", "C", "D"):
            ws1[f"{col}{r}"].border = border
            if r in (sub_r, sub_r + 3):
                ws1[f"{col}{r}"].fill = total_fill if r == sub_r + 3 else zebra_fill
                ws1[f"{col}{r}"].font = b_font
            elif r == sub_r + 4:
                ws1[f"{col}{r}"].fill = accent_fill
                ws1[f"{col}{r}"].font = b_font

    # Scope, Inclusions & Exclusions block on Sheet 1
    sc_r = sub_r + 6
    ws1[f"A{sc_r}"] = "SCOPE, INCLUSIONS & COMMERCIAL EXCLUSIONS"
    ws1[f"A{sc_r}"].font = h_font
    for col in ("A", "B", "C", "D"):
        ws1[f"{col}{sc_r}"].fill = navy_fill
    cur = sc_r + 1
    for inc in s["scope"]["inclusions"]:
        ws1[f"A{cur}"] = f"INCLUDED: {inc}"
        ws1[f"A{cur}"].font = r_font
        cur += 1
    for exc in s["scope"]["exclusions"]:
        ws1[f"A{cur}"] = f"EXCLUDED: {exc}"
        ws1[f"A{cur}"].font = Font(name="Calibri", size=10, color="92400E")
        cur += 1

    # ---- Sheet 3: Material Procurement Takeoff ----
    ws3 = wb.create_sheet("Material Takeoff")
    ws3["A1"] = "SITE MATERIAL PROCUREMENT TAKEOFF SCHEDULE (CIVIL & CORE FINISHES)"
    ws3["A1"].font = t_font
    for ci, h in enumerate(["Material Description", "Purchase Unit", "Qty (1 Floor)", "Total Tower Qty"], start=1):
        c = ws3.cell(row=3, column=ci, value=h)
        c.fill = navy_fill
        c.font = h_font
    for idx, m in enumerate(boq_data.get("materials", []), start=4):
        ws3.cell(row=idx, column=1, value=m["material"]).border = border
        ws3.cell(row=idx, column=2, value=m["unit"]).border = border
        c3 = ws3.cell(row=idx, column=3, value=m["qty_1_flr"])
        c4 = ws3.cell(row=idx, column=4, value=f"=ROUND(C{idx}*'Executive Summary'!$C$5,2)")
        c3.number_format = qty_fmt
        c4.number_format = qty_fmt
        c3.border = border
        c4.border = border
    ws3.freeze_panes = "A4"

    for ws in (ws1, ws2, ws3):
        for col in ws.columns:
            max_len = max((len(str(cell.value or "")) for cell in col), default=10)
            ws.column_dimensions[get_column_letter(col[0].column)].width = min(max(max_len + 4, 13), 54)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def boq_to_printable_html(boq_data: dict) -> str:
    esc = html.escape
    project = esc(str(boq_data["meta"]["project_name"]))
    s = boq_data["summary"]
    f = s["financials"]
    a = s["assumptions"]
    active_items = [it for it in boq_data["items"] if it.get("active", True)]

    def inr(val):
        return f"₹{val:,.0f}"

    def tag_cls(basis):
        if basis == "CAD Measured":
            return "cad"
        return "prov" if basis == "Provisional" else "tr"

    item_rows = "".join(
        f"<tr><td>{r['code']}</td><td>{r['category']}</td><td>{r['item']}</td><td><span class='tag {tag_cls(r['basis'])}'>{r['basis']}</span></td>"
        f"<td>{r['unit']}</td><td class='n'>{r['net_qty']:,.2f}</td><td class='n'>{r['wastage_pct']}%</td>"
        f"<td class='n'>{r['procure_qty']:,.2f}</td><td class='n'>{r['total_qty']:,.2f}</td>"
        f"<td class='n'>{inr(r['rate'])}</td><td class='n'><b>{inr(r['amount_total'])}</b></td></tr>"
        for r in active_items
    )
    mat_rows = "".join(
        f"<tr><td>{m['material']}</td><td>{m['unit']}</td><td class='n'>{m['qty_1_flr']:,.2f}</td><td class='n'><b>{m['qty_total']:,.2f}</b></td></tr>"
        for m in boq_data.get("materials", [])
    )
    ch = s.get("checks") or {}
    if ch.get("items"):
        mark = {"ok": "&#10003;", "warn": "!", "fail": "&#10005;", "info": "i"}
        colr = {"High": "#166534", "Medium": "#92400e", "Low": "#991b1b"}.get(ch.get("level"), "#334155")
        li = "".join(f"<li><b>{mark.get(i['status'], '')}</b> {esc(i['msg'])}</li>" for i in ch["items"])
        checks_html = (f"<div style='border:1px solid {colr};border-radius:6px;padding:8px 12px;margin-bottom:14px;font-size:11px;'>"
                       f"<b style='color:{colr}'>TAKEOFF CONFIDENCE: {esc(str(ch.get('level')).upper())}</b><ul style='margin:4px 0 0 16px;padding:0;'>{li}</ul></div>")
    else:
        checks_html = ""
    inc_li = "".join(f"<li>{x}</li>" for x in s["scope"]["inclusions"])
    exc_li = "".join(f"<li>{x}</li>" for x in s["scope"]["exclusions"])

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Industrial BOQ Report — {project}</title>
<style>
  body {{ font-family: 'Segoe UI', system-ui, sans-serif; color: #0f172a; margin: 26px; background: #fff; }}
  .hdr {{ display: flex; justify-content: space-between; align-items: flex-end; border-bottom: 3px solid #0f172a; padding-bottom: 10px; margin-bottom: 16px; }}
  .hdr h1 {{ margin: 0; font-size: 21px; }}
  .sub {{ font-size: 11.5px; color: #475569; margin-top: 4px; }}
  .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 14px; }}
  .kpi {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 9px 11px; background: #f8fafc; }}
  .kpi .l {{ font-size: 9.5px; text-transform: uppercase; color: #64748b; font-weight: 700; }}
  .kpi .v {{ font-size: 17px; font-weight: 800; color: #0f172a; margin-top: 2px; }}
  .scope-grid {{ display: grid; grid-template-columns: 1fr 1fr; gap: 12px; margin-bottom: 16px; font-size: 11px; }}
  .scope-box {{ border: 1px solid #cbd5e1; border-radius: 6px; padding: 8px 12px; }}
  .scope-box.inc {{ background: #f0fdf4; border-color: #86efac; }}
  .scope-box.exc {{ background: #fffbeb; border-color: #fcd34d; }}
  .scope-box ul {{ margin: 4px 0 0 16px; padding: 0; line-height: 1.45; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 11px; margin-bottom: 18px; }}
  th {{ background: #1e293b; color: #fff; padding: 6px 7px; text-align: left; }}
  td {{ padding: 5.5px 7px; border-bottom: 1px solid #e2e8f0; }}
  tr:nth-child(even) td {{ background: #f8fafc; }}
  .n {{ text-align: right; font-variant-numeric: tabular-nums; }}
  .tag {{ font-size: 9px; padding: 2px 5px; border-radius: 3px; font-weight: 700; white-space: nowrap; }}
  .cad {{ background: #dcfce7; color: #166534; }}
  .tr {{ background: #fef3c7; color: #92400e; }}
  .prov {{ background: #e0f2fe; color: #075985; }}
  .totals {{ width: 380px; margin-left: auto; border: 1px solid #cbd5e1; border-radius: 6px; overflow: hidden; }}
  .totals td {{ font-size: 12px; padding: 6px 12px; }}
  .grand td {{ background: #0f172a !important; color: #fff; font-weight: 800; font-size: 13.5px; }}
  .print-btn {{ background: #0284c7; color: #fff; border: none; padding: 9px 16px; border-radius: 6px; font-weight: 700; cursor: pointer; }}
  @media print {{ .no-print {{ display: none; }} body {{ margin: 10mm; }} }}
</style>
</head>
<body>
<div class="hdr">
  <div>
    <h1>INDUSTRIAL BILL OF QUANTITIES &amp; COST REPORT</h1>
    <div class="sub">Project: <b>{project}</b> | Scope: <b>{s['mode_label']}</b> | Floors: <b>{s['num_floors']}</b> | Flats/Flr: <b>{s['flats_per_floor']}</b> | Height: {a['floor_height_m']}m</div>
  </div>
  <button class="print-btn no-print" onclick="window.print()">Print / Save as PDF</button>
</div>
<div class="kpis">
  <div class="kpi"><div class="l">Gross Slab Area (1 Flr)</div><div class="v">{s['gross_slab_sqft']:,.1f} sq.ft</div><div class="sub">{s['gross_slab_sqm']:,.2f} m²</div></div>
  <div class="kpi"><div class="l">Net Clear Floor (1 Flr)</div><div class="v">{s['net_carpet_sqft']:,.1f} sq.ft</div><div class="sub">{s['net_carpet_sqm']:,.2f} m²</div></div>
  <div class="kpi"><div class="l">Cost / sq.ft (Gross)</div><div class="v">{inr(f['cost_per_sqft_gross'])}</div><div class="sub">Incl. {s['contingency_pct']}% cont. &amp; {s['gst_pct']}% GST</div></div>
  <div class="kpi"><div class="l">Tower Total ({s['num_floors']} Flrs)</div><div class="v">{inr(f['grand_total_tower'])}</div><div class="sub">1 Flr: {inr(f['grand_total_1_flr'])}</div></div>
</div>
{checks_html}
<div class="scope-grid">
  <div class="scope-box inc"><b>SCOPE &amp; INCLUSIONS</b><ul>{inc_li}</ul></div>
  <div class="scope-box exc"><b>COMMERCIAL EXCLUSIONS</b><ul>{exc_li}</ul></div>
</div>
<h3>1. Detailed BOQ Schedule (IS-1200 Aligned)</h3>
<table>
  <thead><tr><th>Code</th><th>Category</th><th>Description</th><th>Basis</th><th>Unit</th><th class="n">Net (1F)</th><th class="n">Wast.</th><th class="n">Procure (1F)</th><th class="n">Total ({s['num_floors']}F)</th><th class="n">Rate</th><th class="n">Total Amt</th></tr></thead>
  <tbody>{item_rows}</tbody>
</table>
<table class="totals">
  <tr><td>Direct Cost (1 Floor)</td><td class="n">{inr(f['direct_cost_1_flr'])}</td></tr>
  <tr><td>Contingency ({s['contingency_pct']}%)</td><td class="n">{inr(f['contingency_1_flr'])}</td></tr>
  <tr><td>GST ({s['gst_pct']}%)</td><td class="n">{inr(f['gst_1_flr'])}</td></tr>
  <tr><td><b>Grand Total (1 Floor)</b></td><td class="n"><b>{inr(f['grand_total_1_flr'])}</b></td></tr>
  <tr class="grand"><td>TOWER TOTAL ({s['num_floors']} FLOORS)</td><td class="n">{inr(f['grand_total_tower'])}</td></tr>
</table>
<h3>2. Material Procurement Takeoff Schedule (Civil &amp; Core Finishes)</h3>
<table>
  <thead><tr><th>Material Description</th><th>Purchase Unit</th><th class="n">Qty (1 Floor)</th><th class="n">Total Tower Qty ({s['num_floors']} Flrs)</th></tr></thead>
  <tbody>{mat_rows}</tbody>
</table>
</body>
</html>"""