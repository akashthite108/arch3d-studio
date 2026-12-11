# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""Arch3D engine: reads vector PDF / DXF floor plans, measures them, builds the 3D model and BOQ.

No web code here — main.py serves it.
"""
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
from boq_industrial import compute_industrial_boq, recalculate_boq_totals  # noqa: F401 (re-exported)
from interiors import plan_interiors
from shapely.geometry import LineString, Point, Polygon, box
from shapely.ops import unary_union

try:
    import ezdxf
except ImportError:
    ezdxf = None

PT_TO_METERS = 0.0254 / 72.0  # Exact: 1 PDF point = 1/72 inch
SQM_TO_SQFT = 10.7639104

ROOM_KEYWORDS = [
    "LIVING ROOM", "LIVING", "MASTER BEDROOM", "BEDROOM", "KITCHEN",
    "DINING", "TOILET", "WASH AREA", "SITOUT", "BALCONY", "WALK - IN",
    "WALK-IN", "WALK IN", "FOYER", "UTILITY", "STORE", "STUDY",
    "PUJA", "DRESS", "LOBBY", "PASSAGE", "TERRACE", "HALL", "BATH",
    "DRY BALCONY", "SERVICE SLAB", "TERRACE", "VERANDAH", "DRAWING ROOM", "LOUNGE"
]

# Abbreviations seen on Indian drawings -> canonical room name (matched as the WHOLE label, after
# dots / slashes / dashes become spaces and a trailing number like "2" in "BED-2" is dropped).
# Single letters (D, T, K, W, V) are deliberately absent: they clash with door / window tags.
ROOM_ALIASES = {
    "Master Bedroom": ["M BED", "MBED", "M BEDROOM", "MASTER BED", "MBR", "M BR", "M B R", "MSTR BED", "MASTER BED ROOM", "M BED ROOM"],
    "Bedroom": ["BED", "BED RM", "BEDRM", "BED ROOM", "BR", "B R", "KIDS BED", "KIDS ROOM", "GUEST BED", "GUEST ROOM", "CHILDREN BED", "CHILD BED"],
    "Kitchen": ["KIT", "KITCH", "KITCHN", "KTN"],
    "Toilet": ["WC", "W C", "TOI", "TLT", "T AND B", "T B", "BATHROOM", "C TOILET", "COMMON TOILET", "ATT TOILET", "ATTACHED TOILET", "POWDER", "POWDER ROOM"],
    "Dining": ["DIN", "DINE", "DINNING", "DINING AREA"],
    "Living": ["LIV", "LIVING AREA", "FAMILY", "FAMILY ROOM"],
    "Dry Balcony": ["DB", "D B", "DRY BAL", "DRY BALC", "DRY BALCNY", "DRY BALCONY"],
    "Balcony": ["BAL", "BALC", "BALCO", "BALCNY", "DECK"],
    "Sitout": ["SIT OUT", "SITTING OUT"],
    "Utility": ["UTIL", "UTY", "UTILITY AREA"],
    "Passage": ["PASS", "PSG", "CORRIDOR", "CORR"],
    "Store": ["STR", "STORE ROOM"],
    "Puja": ["POOJA", "POOJA ROOM", "PRAYER", "PRAYER ROOM", "MANDIR"],
    "Foyer": ["ENTRY", "ENTRANCE", "ENTRANCE LOBBY"],
    "Wash Area": ["WASH", "WASH AREA"],
    "Terrace": ["TERR", "TERRACE GARDEN"],
    "Study": ["STUDY ROOM", "OFFICE", "HOME OFFICE", "WORK"],
}
_ALIAS_LOOKUP = {a: canon for canon, al in ROOM_ALIASES.items() for a in al}


def _norm_label(text: str) -> str:
    t = re.sub(r"[./\\\-_&()]+", " ", str(text or "").upper())
    t = " ".join(t.split())
    t = re.sub(r"(\s*\d+[A-Z]?)+$", "", t).strip()          # "BED 2", "TOILET-1A" -> "BED", "TOILET"
    t = re.sub(r"^(\d+\s*)+", "", t).strip()
    return t


def canonical_room_name(text: str, loose: bool = False):
    """Room name from a label (handles abbreviations). loose=True: label also carried a size
    ("M.BED 3000X3600") so the keyword may sit among other words."""
    t = _norm_label(text)
    if not t:
        return None
    if t in _ALIAS_LOOKUP:
        return _ALIAS_LOOKUP[t]
    for kw in ROOM_KEYWORDS:
        k = " ".join(re.sub(r"[-]+", " ", kw).split())
        if k == t or (k in t and (loose or len(t) <= len(k) + 6)):
            return "Walk-In" if "WALK" in k else kw.title()
    if loose:
        toks = t.split()
        for n in (3, 2, 1):
            if len(toks) >= n and " ".join(toks[:n]) in _ALIAS_LOOKUP:
                return _ALIAS_LOOKUP[" ".join(toks[:n])]
    return None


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


def find_sheet_frame(page, drawings=None):
    """Sheet frame of a plot whose page is larger than the sheet (e.g. an A1 sheet printed on a
    portrait letter page: the frame spans the full page width but not its height, so the
    'covers most of the page' tests miss it). Returns (frame_rect, title_block_x0) or None.
    Lines that run from frame edge to frame edge (title-block dividers) and everything right of
    a full-height divider in the last 20% of the frame (the title block) are not plan content."""
    pw, ph = page.rect.width, page.rect.height
    best = None
    for d in drawings if drawings is not None else page.get_drawings():
        r = d.get("rect")
        if r is None or d.get("fill") is not None:
            continue
        if (r.width > pw * 0.85 or r.height > ph * 0.85) and r.width * r.height > pw * ph * 0.25:
            if len(d.get("items", [])) <= 5 and (best is None or r.width * r.height > best.width * best.height):
                best = r
    if best is None:
        return None
    tb_x0 = None
    for d in drawings if drawings is not None else page.get_drawings():
        r = d.get("rect")
        if r is None or r.width > 2 or r.height < best.height * 0.9:
            continue
        if best.x0 + best.width * 0.8 < r.x0 < best.x1 - 2:
            tb_x0 = r.x0 if tb_x0 is None else min(tb_x0, r.x0)
    return best, tb_x0


_ORD = r"(\d{1,2})\s*(?:ST|ND|RD|TH)\.?"
_LEVEL_WORDS = {"BASEMENT": "parking", "PARKING": "parking", "PODIUM": "parking", "STILT": "parking",
                "TERRACE": "terrace", "RECREATION": "amenity", "CLUB": "amenity", "REFUGE": "refuge"}


def read_plan_title(text: str):
    """Reads which floors a plan is drawn for, from its title, e.g.
    '2ND,3RD,4TH,5TH,8TH ... FLOOR PLAN' -> [2, 3, 4, 5, 8 ...]; '2ND TO 25TH FLOOR PLAN' -> 2..25;
    'BASEMENT 1 FLOOR PLAN' -> level 'parking'. Returns {floors, count, title, level} or None."""
    up = " ".join(text.upper().split())
    best = None
    pat = re.compile(r"((?:\d{1,2}\s*(?:ST|ND|RD|TH)\b\.?\s*(?:,|&|AND|TO|-|–)?\s*)*)"
                     r"((?:[A-Z0-9]+\s+){0,2}?)(?:FLOOR\s+)?(?:FLOOR|FLR|FL)\.?\s*PLAN\b")
    for m in pat.finditer(up):
        ords, words = m.group(1), m.group(2) or ""
        floors = []
        rng = re.search(_ORD + r"\s*(?:TO|-|–)\s*" + _ORD, ords)
        if rng:
            a, b = int(rng.group(1)), int(rng.group(2))
            if 0 < a <= b <= 99:
                floors = list(range(a, b + 1))
        if not floors:
            floors = sorted(set(int(n) for n in re.findall(_ORD, ords) if 0 < int(n) <= 99))
        level = next((v for k, v in _LEVEL_WORDS.items() if k in words), None)
        if level is None and "GROUND" in words:
            level = "parking"
        if level is None and "TYPICAL" in words:
            level = "typical"
        if not floors and level is None:
            continue
        title = (ords + words).strip() + " FLOOR PLAN"
        cand = {"floors": floors, "count": len(floors), "title": " ".join(title.split()), "level": level}
        if best is None or cand["count"] > best["count"]:
            best = cand
    return best


def _attach_plan_kind(result, title):
    audit, boq = result[1], result[3]
    s = boq["summary"]
    kind = classify_plan(title, float(s.get("gross_slab_sqm", 0) or 0), int(s.get("detected_flats", s.get("flats_per_floor", 1)) or 1), result[2])
    audit["plan_title"] = title
    audit["plan_type"] = kind
    s["plan_title"] = title
    s["plan_type"] = kind


def classify_plan(title_info, gross_sqm: float, flats: int, labels) -> str:
    """'parking' | 'flat' | 'floor' — which kind of plan this is, to pick a sensible BOQ mode."""
    if title_info and title_info.get("level") == "parking":
        return "parking"
    names = " ".join(str(l.get("name", "")) for l in (labels or [])).upper()
    if names.count("PARKING") + names.count("CAR") >= 6:
        return "parking"
    if flats <= 1 and 0 < gross_sqm < 260:
        return "flat"
    return "floor"


def drop_stray_geometry(rcc_polygons, masonry_lines, gap=2.0):
    """Keep the plan, drop wall-layer pieces lying away from it (legend swatches, key plans,
    title-block marks drawn on a wall layer). Clusters further than `gap` m from the largest
    cluster and smaller than 15 % of it are removed."""
    geoms = [g for g in list(rcc_polygons) + list(masonry_lines) if g is not None and not g.is_empty]
    if len(geoms) < 4:
        return rcc_polygons, masonry_lines
    blob = unary_union([g.buffer(gap / 2.0) for g in geoms])
    parts = sorted(extract_polys(blob), key=lambda p: -p.area)
    if len(parts) < 2:
        return rcc_polygons, masonry_lines
    keep = [p for p in parts if p.area >= 0.15 * parts[0].area]
    zone = unary_union(keep)
    from shapely.prepared import prep
    zp = prep(zone)
    return [g for g in rcc_polygons if zp.intersects(g)], [g for g in masonry_lines if zp.intersects(g)]


def is_frame_junk(d, frame) -> bool:
    if not frame:
        return False
    fr, tb_x0 = frame
    r = d.get("rect")
    if r is None:
        return False
    if abs(r.x0 - fr.x0) < 2 and abs(r.y0 - fr.y0) < 2 and abs(r.x1 - fr.x1) < 2 and abs(r.y1 - fr.y1) < 2:
        return True
    if (r.width < 2 and r.height > fr.height * 0.9) or (r.height < 2 and r.width > fr.width * 0.9):
        return True                                   # edge-to-edge divider line
    if tb_x0 is not None and r.x0 >= tb_x0 - 1:
        return True                                   # inside the title block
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
                nm = canonical_room_name(rem, loose=True)
                if nm:
                    names.append({"name": nm, "x": mx, "y": my})
                continue

            if "DUCT" in upper or "WIDE" in upper or "SUNK" in upper:
                continue
            nm = canonical_room_name(upper)
            if nm:
                names.append({"name": nm, "x": mx, "y": my})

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


def suggest_layer_roles(page, scale: float):
    """Role suggestion per line style from what it DRAWS (independent of the office's colours):
    thin long filled shapes / parallel line pairs 75-350 mm apart -> wall; mostly short diagonal
    strokes -> hatch (ignore). Returns {style_key: ("wall"|"hatch", reason)}."""
    from shapely.strtree import STRtree

    page_w = page.rect.width
    stats = {}
    for d in page.get_drawings():
        r = d.get("rect")
        if r is not None and page_w > 1200 and r.x0 > page_w * 0.87:
            continue
        key, _ = pdf_style_key(d)
        st = stats.setdefault(key, {"fill_wall": 0, "fill_n": 0, "segs": [], "diag_short": 0, "n_lines": 0})
        if d.get("fill") is not None:
            for it in d.get("items", []):
                if it[0] in ("re", "qu"):
                    rr = it[1] if it[0] == "re" else it[1].rect
                    L, T = max(rr.width, rr.height) * scale, min(rr.width, rr.height) * scale
                    st["fill_n"] += 1
                    if 0.06 <= T <= 0.45 and L >= 0.3:
                        st["fill_wall"] += 1
            continue
        for it in d.get("items", []):
            if it[0] != "l":
                continue
            a, b = it[1], it[2]
            x1, y1, x2, y2 = a.x * scale, a.y * scale, b.x * scale, b.y * scale
            L = math.hypot(x2 - x1, y2 - y1)
            st["n_lines"] += 1
            ang = math.degrees(math.atan2(abs(y2 - y1), abs(x2 - x1)))
            if 15 < ang < 75 and L < 0.65:
                st["diag_short"] += 1
            elif L >= 0.3 and (ang < 1.0 or ang > 89.0):
                st["segs"].append(LineString([(x1, y1), (x2, y2)]))
    out = {}
    for key, st in stats.items():
        if st["fill_n"] >= 5 and st["fill_wall"] >= 0.6 * st["fill_n"]:
            out[key] = ("wall", f"{st['fill_wall']} thin filled wall strips")
            continue
        if st["n_lines"] >= 30 and st["diag_short"] >= 0.7 * st["n_lines"]:
            out[key] = ("hatch", "hatching")
            continue
        segs = st["segs"][:4000]
        if len(segs) >= 20:
            tree = STRtree(segs)
            paired = both = 0
            for i, sgm in enumerate(segs):
                c = list(sgm.coords)
                horiz = abs(c[1][1] - c[0][1]) < abs(c[1][0] - c[0][0])
                mid = sgm.interpolate(0.5, normalized=True)
                sides = set()
                for j in tree.query(sgm.buffer(0.36)):
                    if j == i:
                        continue
                    o = segs[j]
                    oc = list(o.coords)
                    if horiz != (abs(oc[1][1] - oc[0][1]) < abs(oc[1][0] - oc[0][0])):
                        continue
                    gap = sgm.distance(o)
                    if 0.075 <= gap <= 0.35:
                        ov = sgm.buffer(gap + 0.01, cap_style=2).intersection(o).length
                        if ov >= 0.5 * min(sgm.length, o.length):
                            om = o.interpolate(o.project(mid))
                            sides.add((om.y > mid.y) if horiz else (om.x > mid.x))
                if sides:
                    paired += 1
                    if len(sides) == 2:
                        both += 1
            # A wall edge has ONE partner (the wall's other face); stair treads / stripes have
            # neighbours on both sides -> a pattern, not walls.
            if paired >= 20 and paired >= 0.4 * len(segs):
                if both >= 0.5 * paired:
                    out[key] = ("pattern", "evenly spaced parallel lines (stairs / stripes)")
                else:
                    out[key] = ("wall", f"{paired} parallel double-line wall edges")
    return out


def inspect_pdf(file_bytes: bytes):
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    page = doc[0]
    drawings = page.get_drawings()

    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.25, 1.25), alpha=False)
    preview_png = pix.tobytes("png")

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
    try:
        sug = suggest_layer_roles(page, PT_TO_METERS * (det_scale or 100.0))
    except Exception:
        sug = {}
    for l in layers:
        if l["layer"] in sug:
            l["suggested"], l["suggest_reason"] = sug[l["layer"]]
    return {
        "mode": "pdf",
        "wall_structure": ws,
        "wall_structure_reason": ws_reason,
        "detected_scale": det_scale,
        "detected_scale_n": det_n,
        "plan_title": read_plan_title(page.get_text()),
        "total_paths": len(drawings),
        "page_w_pt": float(page.rect.width),
        "page_h_pt": float(page.rect.height),
        "_preview_png": preview_png,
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


def _gap_sides(g, fp_p, w_p):
    """external: a 3 m sight line square to the opening leaves the slab on one side without hitting
    a wall (windows look OUT). door_ok: 0.6 m of open floor on BOTH sides (a doorway)."""
    (cx, cy), (ux, uy), t = g["c"], g["u"], g["t"]
    vx, vy = -uy, ux
    ext, clear = False, True
    for sgn in (1, -1):
        sx, sy = cx + sgn * vx * (t / 2 + 0.02), cy + sgn * vy * (t / 2 + 0.02)
        ray = LineString([(sx, sy), (cx + sgn * vx * 3.0, cy + sgn * vy * 3.0)])
        if not w_p.intersects(ray) and not fp_p.contains(ray):
            ext = True
        near = LineString([(sx, sy), (cx + sgn * vx * (t / 2 + 0.6), cy + sgn * vy * (t / 2 + 0.6))])
        if w_p.intersects(near):
            clear = False
    g["external"], g["door_ok"] = ext, clear


def _strip(c, u, along, half_u, half_v):
    (cx, cy), (ux, uy) = c, u
    vx, vy = -uy, ux
    px, py = cx + ux * along, cy + uy * along
    return Polygon([(px - ux * half_u - vx * half_v, py - uy * half_u - vy * half_v),
                    (px + ux * half_u - vx * half_v, py + uy * half_u - vy * half_v),
                    (px + ux * half_u + vx * half_v, py + uy * half_u + vy * half_v),
                    (px - ux * half_u + vx * half_v, py - uy * half_u + vy * half_v)])


def _wall_cut_at(walls_union, tx, ty, width, max_dist=0.3):
    """For a tag drawn ON a wall that has no gap (opening drawn through the wall, common for
    windows / ventilators): find the wall under the tag and a straight run long enough for the
    schedule width. Returns a gap-like dict or None."""
    from shapely.ops import nearest_points
    T = Point(tx, ty)
    if walls_union.distance(T) > max_dist:
        return None
    p = T if walls_union.contains(T) else nearest_points(walls_union, T)[0]
    local = walls_union.intersection(p.buffer(max(1.2, width)))
    best, bd = None, 1e9
    for poly in extract_polys(local):
        for ring in [poly.exterior] + list(poly.interiors):
            cs = list(ring.coords)
            for a, b in zip(cs[:-1], cs[1:]):
                L = math.hypot(b[0] - a[0], b[1] - a[1])
                if L < 0.3:
                    continue
                d = LineString([a, b]).distance(p)
                if d < bd:
                    bd, best = d, ((b[0] - a[0]) / L, (b[1] - a[1]) / L)
    if best is None:
        return None
    ux, uy = best
    vx, vy = -uy, ux
    chord = LineString([(p.x - vx * 0.6, p.y - vy * 0.6), (p.x + vx * 0.6, p.y + vy * 0.6)]).intersection(walls_union.buffer(0.002))
    pieces = [g for g in getattr(chord, "geoms", [chord]) if g.length > 0]
    if not pieces:
        return None
    piece = min(pieces, key=lambda g: g.distance(p))
    t = piece.length
    if not (0.07 <= t <= 0.42):
        return None
    m = piece.interpolate(0.5, normalized=True)
    wall_ok = walls_union.buffer(0.015)
    for shift in (0.0, 0.1, -0.1, 0.2, -0.2, 0.3, -0.3, 0.45, -0.45, 0.6, -0.6):
        c = (m.x + ux * shift, m.y + uy * shift)
        rect = _strip(c, (ux, uy), 0.0, width / 2, t / 2 + 0.005)
        if rect.difference(wall_ok).area < 0.04 * rect.area:
            return {"c": c, "u": (ux, uy), "w": width, "t": t, "poly": rect, "cut": True}
    return None


def _build_opening(out, o, g, wall_height):
    WALL, FRAME, GLASS, WOOD = [242, 238, 230, 255], [45, 55, 68, 255], [14, 165, 233, 120], [139, 90, 43, 255]
    (cx, cy), (ux, uy), w = g["c"], g["u"], g["w"]
    vx, vy = -uy, ux
    rect, kind = g["poly"], o["kind"]
    if kind in ("door", "fire"):
        head = min(o["h"], wall_height - 0.05)
        out["walls"] += extrude_list([rect], head, wall_height, WALL)               # wall above the door
        lw = min(w, o["w"] + 0.1) * 0.95                                            # leaf: schedule width
        hx, hy = cx - ux * w / 2.0, cy - uy * w / 2.0                               # hinged on one jamb, open 90°
        leaf = Polygon([(hx, hy), (hx + ux * 0.045, hy + uy * 0.045),
                        (hx + ux * 0.045 + vx * lw, hy + uy * 0.045 + vy * lw), (hx + vx * lw, hy + vy * lw)])
        out["doors"] += extrude_list([leaf], 0.0, min(head, 2.4), WOOD)
        out["frames"] += extrude_list([_strip(g["c"], g["u"], -w / 2 + 0.02, 0.02, g["t"] / 2 + 0.01),
                                       _strip(g["c"], g["u"], w / 2 - 0.02, 0.02, g["t"] / 2 + 0.01)], 0.0, head, FRAME)
        out["frames"] += extrude_list([_strip(g["c"], g["u"], 0.0, w / 2, g["t"] / 2 + 0.01)], head - 0.04, head, FRAME)
        return
    if kind == "vent" or (o["w"] <= 0.9 and o["h"] <= 0.75):
        head = min(2.1, wall_height - 0.3)                                          # ventilator: high, small
    else:
        head = min(max(o["h"], 2.1), wall_height - 0.05) if kind == "slider" or o["h"] >= 2.0 else 2.1
    sill = max(0.0, head - o["h"])
    if sill > 0.01:
        out["walls"] += extrude_list([rect], 0.0, sill, WALL)                      # wall below the sill
    out["walls"] += extrude_list([rect], head, wall_height, WALL)                  # lintel above
    S = lambda along, hu, hv: _strip(g["c"], g["u"], along, hu, hv)
    fw = 0.04
    out["frames"] += extrude_list([S(-w / 2 + fw / 2, fw / 2, 0.03), S(w / 2 - fw / 2, fw / 2, 0.03)], sill, head, FRAME)
    out["frames"] += extrude_list([S(0.0, w / 2, 0.03)], sill, sill + fw, FRAME)
    out["frames"] += extrude_list([S(0.0, w / 2, 0.03)], head - fw, head, FRAME)
    out["glass"] += extrude_list([S(0.0, w / 2 - fw, 0.01)], sill + fw, head - fw, GLASS)
    n_mull = int(w // 1.2)                                                         # mullions every ~1.2 m
    for k in range(1, n_mull + 1):
        out["frames"] += extrude_list([S(-w / 2 + w * k / (n_mull + 1), 0.02, 0.03)], sill + fw, head - fw, FRAME)


def place_openings_3d(walls_union, openings, wall_height: float, footprint=None):
    """Matches every schedule tag (D, W4, SD2 ...) to a wall opening and builds its 3D parts.
    Pass 1: nearest gap of the schedule width. Pass 2: a wider gap close by (drawn openings often
    include jambs / fins). Pass 3: a window / ventilator tag drawn ON a wall with no gap -> the
    opening is cut into that wall (out["cuts"]: polygons to remove from the wall solid).
    Returns dict of mesh lists + placement counts."""
    out = {"walls": [], "frames": [], "glass": [], "doors": [], "placed": 0, "tagged": 0, "cuts": [], "cut_placed": 0}
    if not openings:
        return out
    gaps = find_wall_gaps(walls_union)
    out["gaps"] = gaps
    sides = footprint is not None and not footprint.is_empty
    if sides:
        from shapely.prepared import prep
        fp_p, w_p = prep(footprint.buffer(0.01)), prep(walls_union.buffer(-0.005))
        for g in gaps:
            _gap_sides(g, fp_p, w_p)
    jobs = []
    for code, o in openings.items():
        if o.get("kind") == "lift":
            continue
        for tx, ty in o.get("tags_m", []):
            jobs.append((o, tx, ty))
    out["tagged"] = len(jobs)

    def fits_side(o, g):
        if o["kind"] in ("door", "fire"):
            return g.get("door_ok") is not False
        if o["kind"] == "slider":                    # sliders open to balconies: outward view OR walk-through
            return g.get("external") is not False or g.get("door_ok") is True
        return g.get("external") is not False

    taken, done = set(), set()

    def match(slack_door, slack_win, max_d):
        pairs = []
        for k, (o, tx, ty) in enumerate(jobs):
            if k in done:
                continue
            slack = slack_door if o["kind"] in ("door", "fire") else slack_win
            for g_i, g in enumerate(gaps):
                if g_i in taken or not fits_side(o, g):
                    continue
                if not (0.75 * o["w"] <= g["w"] <= o["w"] + slack) or g["t"] < 0.04:
                    continue
                d = math.hypot(g["c"][0] - tx, g["c"][1] - ty)
                if d <= max_d:
                    pairs.append((d + 1.5 * abs(g["w"] - o["w"]), k, g_i))
        for _, k, g_i in sorted(pairs):
            if k in done or g_i in taken:
                continue
            done.add(k)
            taken.add(g_i)
            o, g = jobs[k][0], gaps[g_i]
            out["placed"] += 1
            out.setdefault("matches", []).append((o["kind"], (jobs[k][1], jobs[k][2]), g["poly"]))
            _build_opening(out, o, g, wall_height)

    # schedule sizes are frame sizes; the drawn opening is often larger -> generous upward
    match(0.35, 0.7, 4.0)
    match(0.7, 1.3, 2.5)
    # pass 3: tags sitting on a wall with no opening drawn -> cut the opening into the wall
    used = unary_union([gaps[i]["poly"] for i in taken]) if taken else Polygon()
    for k, (o, tx, ty) in enumerate(jobs):
        if k in done or o["kind"] in ("door", "fire"):        # doors are always drawn as gaps
            continue
        g = _wall_cut_at(walls_union, tx, ty, o["w"])
        if g is None or (not used.is_empty and g["poly"].buffer(0.05).intersects(used)):
            continue
        if sides:
            _gap_sides(g, fp_p, w_p)
            if not g["external"] and not (o["kind"] == "slider" and g["door_ok"]):
                continue
        done.add(k)
        used = used.union(g["poly"])
        out["cuts"].append(g["poly"])
        out["placed"] += 1
        out["cut_placed"] += 1
        out.setdefault("matches", []).append((o["kind"], (tx, ty), g["poly"]))
        _build_opening(out, o, g, wall_height)
    out["unplaced"] = [(jobs[k][0]["kind"], (jobs[k][1], jobs[k][2])) for k in range(len(jobs)) if k not in done]
    return out


def quality_checks(audit: dict, boq: dict) -> dict:
    """Sanity checks on a finished takeoff -> {"level": High/Medium/Low, "items": [...]}.
    Each item: {"status": ok|warn|fail|info, "msg": ...}. Shown in the studio, BOQ and report."""
    s = (boq or {}).get("summary", {})
    items = []
    add = lambda st, msg: items.append({"status": st, "msg": msg})
    gross = float(s.get("gross_slab_sqm") or 0.0)
    net = float(s.get("net_carpet_sqm") or 0.0)
    walls = float(s.get("wall_footprint_sqm") or 0.0)

    det, warn = audit.get("detected_scale_1_to"), audit.get("scale_warning")
    if warn:
        add("fail", "Scale: " + warn)
    elif det:
        add("ok", f"Scale 1:{det:g} confirmed by the drawing's dimension strings.")
    elif "detected_scale_1_to" in audit:
        add("warn", "Scale could not be checked against dimension text — verify one known length in the 2D calibrator.")

    w, d = float(audit.get("width_m") or 0), float(audit.get("depth_m") or 0)
    if max(w, d) > 150:
        add("fail", f"Plan is {max(w, d):.0f} m long — wrong scale or a sheet frame taken as a wall.")

    if gross > 0:
        r = walls / gross
        if 0.06 <= r <= 0.16:
            add("ok", f"Walls are {r * 100:.1f}% of the slab (typical 6–16%).")
        elif 0.04 <= r <= 0.22:
            add("warn", f"Walls are {r * 100:.1f}% of the slab (typical 6–16%) — check the Wall layer roles.")
        else:
            add("fail", f"Walls are {r * 100:.1f}% of the slab (typical 6–16%) — Wall layer roles are probably wrong.")

    lab, n_m, n_t = float(s.get("parsed_cad_text_sqm") or 0), int(s.get("dims_matched") or 0), int(s.get("dims_total") or 0)
    if n_m >= 3 and net > 0:
        q = lab / net
        if 0.55 <= q <= 1.05:
            add("ok", f"Printed room sizes ({lab:.0f} m², {n_m} rooms) agree with the measured floor ({net:.0f} m²).")
        elif q > 1.05:
            add("fail" if q > 1.25 else "warn",
                f"Printed room sizes ({lab:.0f} m²) exceed the measured floor ({net:.0f} m²) — scale too small or walls / floor missing.")
        else:
            add("fail" if q < 0.4 else "warn",
                f"Measured floor ({net:.0f} m²) is much larger than the labelled rooms ({lab:.0f} m²) — scale too large, extra geometry or unlabelled areas.")
    if n_t < 3:
        add("warn", f"Only {n_t} room label(s) read — toilets, flats and interiors fall back to defaults. Labels in English (BEDROOM, TOILET…) work best.")

    pieces = audit.get("slab_pieces_sqm") or []
    tot = sum(pieces) or 1.0
    big = [a for a in pieces if a > 0.05 * tot]
    if len(big) > 1:
        add("warn", f"Slab has {len(big)} separate parts ({', '.join(f'{a:.0f}' for a in big[:4])} m²) — the sheet may hold several plans; keep one floor plan per sheet.")

    tagged, placed = int(audit.get("openings_tagged") or 0), int(audit.get("openings_placed_3d") or 0)
    if tagged:
        add("info", f"Doors/windows: {tagged} counted from the schedule; {placed} placed in 3D.")
    if audit.get("wall_structure") == "marked" and not audit.get("rcc_marked_walls"):
        add("info", "Legend says walls are non-structural and no X-marked shear walls were found — RCC walls billed as 0.")

    pt = audit.get("plan_title") or {}
    if pt.get("count", 0) > 1:
        fl = pt["floors"]
        add("info", f"Drawing title: this plan is for {pt['count']} floors ({', '.join(str(x) for x in fl[:16])}) — use Typical Floors = {pt['count']}.")
    elif pt.get("count") == 1:
        add("info", f"Drawing title: floor {pt['floors'][0]} only.")
    if audit.get("plan_type") == "parking":
        add("warn", "This is a parking / basement / podium level — apartment items (flooring, doors, kitchen, plumbing) don't apply. Add it as a Parking level in the Building tab.")
    elif audit.get("plan_type") == "flat":
        add("info", "Looks like a single flat plan — 'Single Flat' estimate mode suits it (no lift / lobby share).")
    fails = sum(1 for i in items if i["status"] == "fail")
    warns = sum(1 for i in items if i["status"] == "warn")
    level = "Low" if fails else ("Medium" if warns >= 2 else ("High" if warns == 0 else "Medium"))
    return {"level": level, "items": items}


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
        # round joins: mitred closing breaks down on curved walls made of many short segments
        tight = foot_src.buffer(1.5, join_style=1).buffer(-1.5, join_style=1).buffer(0)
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
            if op3d.get("cuts"):
                wall_meshes = extrude_list(extract_polys(walls_union.difference(unary_union(op3d["cuts"]))),
                                           0.0, wall_height, [242, 238, 230, 255])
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
        "openings_cut_3d": op3d.get("cut_placed", 0),
        "openings_tagged": op3d.get("tagged", 0),
        "interiors": interiors,
        "void_cut_sqm": round(unary_union(void_cuts).area, 2) if void_cuts else 0.0,
        "slab_pieces_sqm": sorted([round(p.area, 2) for p in extract_polys(solid_footprint)], reverse=True),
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

    all_drawings = page.get_drawings()
    frame = find_sheet_frame(page, all_drawings)
    for d in all_drawings:
        if is_sheet_border_or_titleblock(d.get("rect"), page_w, page_h, d) or is_frame_junk(d, frame):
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
    _attach_plan_kind(result, read_plan_title(page.get_text()))
    result[1]["checks"] = quality_checks(result[1], result[3])
    result[3]["summary"]["checks"] = result[1]["checks"]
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


def _block_openings(block_openings):
    """Door / window blocks counted when the DXF has no Schedule of Openings."""
    out = {}
    for name, o in block_openings.items():
        is_win = bool(re.search(r"WIN|WDW|VENT|\bWN\b", name))
        is_sld = "SLID" in name
        kind = "slider" if is_sld else ("window" if is_win else "door")
        h = 2.1 if kind == "door" else (2.1 if kind == "slider" else 1.2)
        out[name] = {"w": o["w"], "h": h, "count": o["count"], "kind": kind, "tags": [], "tags_m": o["tags_m"]}
    return out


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

        flat_tol = 0.005 / unit_scale             # curve flattening tolerance: 5 mm, in drawing units
        block_openings = {}

        def add_text(upper, mx, my, hgt):
            all_text.append(upper)
            dxf_words.append((mx, -my - hgt, mx + 0.6 * hgt * len(upper), -my, upper))
            if is_void_text(upper):
                void_markers.append((mx, my))
            dim_str, rem = parse_dimension_text(upper)
            if dim_str:
                dims.append({"text": dim_str, "x": mx, "y": my, "used": False})
                nm = canonical_room_name(rem, loose=True)
                if nm:
                    names.append({"name": nm, "x": mx, "y": my})
                return
            if "DUCT" in upper or "WIDE" in upper or "SUNK" in upper:
                return
            nm = canonical_room_name(upper)
            if nm:
                names.append({"name": nm, "x": mx, "y": my})

        def pts_of(e):
            """Any line-like entity -> (points in metres, closed). Curves are flattened."""
            from ezdxf import path as ezpath
            try:
                pth = ezpath.make_path(e)
            except Exception:
                return None, False
            pts = [(v.x * unit_scale, v.y * unit_scale) for v in pth.flattening(flat_tol)]
            closed = bool(getattr(e, "closed", False) or getattr(e, "is_closed", False) or e.dxftype() == "CIRCLE")
            return pts, closed

        def handle(e, lyr):
            etype = e.dxftype()
            if etype in ("TEXT", "MTEXT", "ATTRIB"):
                raw = e.plain_text() if etype == "MTEXT" else e.dxf.text
                upper = " ".join(str(raw).upper().split())
                if upper:
                    pos = e.dxf.insert
                    hgt = float(getattr(e.dxf, "height", 0.0) or getattr(e.dxf, "char_height", 0.0) or 0.0) * unit_scale or 0.2
                    add_text(upper, pos.x * unit_scale, pos.y * unit_scale, hgt)
                return
            in_wall = lyr in wall_layers
            in_s05, in_s15, in_s20 = lyr in sunk05_layers, lyr in sunk15_layers, lyr in sunk20_layers
            if not (in_wall or in_s05 or in_s15 or in_s20):
                return
            if etype == "HATCH":
                # solid hatch = filled region; even-odd rule handles islands
                from ezdxf import path as ezpath
                polys = []
                for pth in ezpath.from_hatch(e):
                    ring = [(v.x * unit_scale, v.y * unit_scale) for v in pth.flattening(flat_tol)]
                    if len(ring) >= 3:
                        pg = Polygon(ring)
                        polys.append(pg if pg.is_valid else pg.buffer(0))
                if not polys:
                    return
                geom = polys[0]
                for pg in polys[1:]:
                    geom = geom.symmetric_difference(pg)
                for pg in extract_polys(geom):
                    if in_s05 and pg.area > 0.4:
                        toilet_floors.append(pg)
                    elif in_s15 and pg.area > 0.4:
                        sitout_floors.append(pg)
                    elif in_s20 and pg.area > 0.4:
                        wash_floors.append(pg)
                    elif in_wall and pg.area > 1e-4 and is_real_wall(pg, max_wall_thick):
                        rcc_polygons.append(pg)
                return
            if etype == "LINE":
                p1, p2 = e.dxf.start, e.dxf.end
                ln = LineString([(p1.x * unit_scale, p1.y * unit_scale), (p2.x * unit_scale, p2.y * unit_scale)])
                if in_wall and ln.length >= 0.08:
                    masonry_lines.append(ln)
                return
            if etype in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "ELLIPSE", "SPLINE"):
                pts, closed = pts_of(e)
                if not pts or len(pts) < 2:
                    return
                if closed and len(pts) >= 3:
                    poly = Polygon(pts)
                    if not poly.is_valid:
                        poly = poly.buffer(0)
                    for pg in extract_polys(poly):
                        if in_s05 and pg.area > 0.4:
                            toilet_floors.append(pg)
                        elif in_s15 and pg.area > 0.4:
                            sitout_floors.append(pg)
                        elif in_s20 and pg.area > 0.4:
                            wash_floors.append(pg)
                        elif in_wall:
                            if is_real_wall(pg, max_wall_thick):
                                rcc_polygons.append(pg)
                            else:
                                masonry_lines.append(LineString(list(pg.exterior.coords)))
                elif in_wall:
                    ln = LineString(pts)
                    if ln.length >= 0.08:
                        masonry_lines.append(ln)

        OPENING_BLOCK = re.compile(r"(DOOR|\bDR\b|^D\d|WINDOW|\bWIN|WDW|SLID|VENT|\bWN\b)", re.I)

        def walk(entities, parent_layer=None, depth=0):
            for e in entities:
                etype = e.dxftype()
                lyr = e.dxf.layer
                if parent_layer is not None and lyr == "0":
                    lyr = parent_layer                  # CAD convention: layer 0 inside a block inherits
                if etype == "INSERT":
                    bname = str(getattr(e.dxf, "name", "") or "")
                    for a in getattr(e, "attribs", []):
                        handle(a, lyr)
                    if OPENING_BLOCK.search(bname) and not bname.startswith("*"):
                        try:
                            from ezdxf import bbox as ezbbox
                            bb = ezbbox.extents(e.virtual_entities())
                            wdt = max(bb.size.x, bb.size.y) * unit_scale if bb.has_data else 0.0
                        except Exception:
                            wdt = 0.0
                        if 0.4 <= wdt <= 4.0:
                            ins = e.dxf.insert
                            o = block_openings.setdefault(bname.upper(), {"w": round(wdt, 2), "count": 0, "tags": [], "tags_m": []})
                            o["count"] += 1
                            o["tags_m"].append((ins.x * unit_scale, ins.y * unit_scale))
                    if depth < 6:
                        try:
                            walk(e.virtual_entities(), lyr, depth + 1)
                        except Exception:
                            pass
                    continue
                handle(e, lyr)

        walk(msp)

        dxf_ws, dxf_reason = detect_wall_structure("\n".join(all_text))
        if wall_structure != "auto":
            dxf_reason = "Set manually."
        rcc_polygons, masonry_lines = drop_stray_geometry(rcc_polygons, masonry_lines)
        result = build_3d_scene_from_geometry(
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
            openings=(_dxf_openings(dxf_words) or _block_openings(block_openings)),
            flats_per_floor=flats_per_floor,
            wall_structure=(dxf_ws if wall_structure == "auto" else wall_structure),
            rcc_min_thick=rcc_min_thick,
            structure_note=dxf_reason,
        )
        _attach_plan_kind(result, read_plan_title(" ".join(all_text)))
        result[1]["checks"] = quality_checks(result[1], result[3])
        result[3]["summary"]["checks"] = result[1]["checks"]
        return result
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)


# ===================== API ROUTES =====================
