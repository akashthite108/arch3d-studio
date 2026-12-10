# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""CAD helpers: DWG -> DXF conversion, finding the plans inside a multi-sheet model space, the
real drawing scale from dimension entities, a quick preview, and cropping one plan out to its
own DXF in millimetres (what parse_dxf_to_3d reads).

Architects often send one DWG with every sheet laid out in model space, sometimes scaled
(e.g. 1 unit = 0.5 m). These helpers make such files usable without AutoCAD.
"""
import io
import math
import os
import re
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path

import logging

import ezdxf
from ezdxf import bbox as ezbbox

logging.getLogger("ezdxf").setLevel(logging.ERROR)     # the importer warns once per dimension

TOOLS = Path(__file__).resolve().parent / "tools"
GEOM = ("LINE", "LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "HATCH", "INSERT", "SPLINE", "ELLIPSE", "SOLID")


# ---------------------------------------------------------------- DWG -> DXF
def _oda_converter():
    p = os.environ.get("ODA_CONVERTER")
    if p and Path(p).exists():
        return p
    w = shutil.which("ODAFileConverter")
    if w:
        return w
    for root in (r"C:\Program Files\ODA", r"C:\Program Files (x86)\ODA"):
        for exe in sorted(Path(root).glob("ODAFileConverter*/ODAFileConverter.exe"), reverse=True) if Path(root).exists() else []:
            return str(exe)
    return None


def dwg_to_dxf(dwg: bytes) -> bytes:
    """Converts a DWG with the free ODA File Converter if installed, else with the bundled
    LibreDWG (needs Node.js and `npm install` in tools/). Raises ValueError with what to do."""
    with tempfile.TemporaryDirectory() as td:
        src, out = Path(td) / "in", Path(td) / "out"
        src.mkdir(); out.mkdir()
        (src / "drawing.dwg").write_bytes(dwg)
        oda = _oda_converter()
        if oda:
            try:
                subprocess.run([oda, str(src), str(out), "ACAD2018", "DXF", "0", "1", "*.DWG"],
                               check=True, timeout=300, capture_output=True)
                f = next(out.glob("*.dxf"), None)
                if f and f.stat().st_size > 0:
                    return f.read_bytes()
            except (subprocess.SubprocessError, OSError):
                pass
        node = shutil.which("node")
        script = TOOLS / "dwg2dxf.mjs"
        if node and script.exists() and (TOOLS / "node_modules" / "@mlightcad" / "libredwg-web").exists():
            try:
                subprocess.run([node, str(script), str(src / "drawing.dwg"), str(out / "drawing.dxf")],
                               check=True, timeout=600, capture_output=True, cwd=str(TOOLS))
                f = out / "drawing.dxf"
                if f.exists() and f.stat().st_size > 0:
                    return f.read_bytes()
            except (subprocess.SubprocessError, OSError):
                pass
    raise ValueError("DWG files need a converter on this PC. Either install the free ODA File Converter, "
                     "or install Node.js and run `npm install` in the tools folder (see README → DWG files). "
                     "Or save the drawing as DXF from AutoCAD.")


def read_doc(data: bytes):
    with tempfile.NamedTemporaryFile(suffix=".dxf", delete=False) as t:
        t.write(data)
        p = t.name
    try:
        try:
            return ezdxf.readfile(p)
        except Exception:
            from ezdxf import recover
            doc, _ = recover.readfile(p)
            return doc
    finally:
        os.remove(p)


# ---------------------------------------------------------------- plans in model space
def _text_of(e):
    try:
        return (e.plain_text() if e.dxftype() == "MTEXT" else e.dxf.text) or ""
    except Exception:
        return ""


_PLAN_WORD = re.compile(r"\bPLAN\b")
_NOT_PLAN = re.compile(r"SECTION|ELEVATION|DETAIL|KEY PLAN|LOCATION PLAN|SITE PLAN|LAYOUT PLAN OF")


def _titles(msp):
    out = []
    for e in msp.query("TEXT MTEXT"):
        t = " ".join(_text_of(e).replace("%%U", "").replace("%%u", "").upper().split())
        if 6 <= len(t) <= 160 and _PLAN_WORD.search(t) and not _NOT_PLAN.search(t):
            try:
                p = e.dxf.insert
            except Exception:
                continue
            h = float((e.dxf.get("char_height", 0) if e.dxftype() == "MTEXT" else e.dxf.get("height", 0)) or 0)
            out.append({"text": t, "x": p.x, "y": p.y, "h": h})
    return out


def _frames(msp):
    """Closed rectangles big enough to be sheet frames / viewports."""
    fr = []
    for e in msp.query("LWPOLYLINE"):
        try:
            pts = [(p[0], p[1]) for p in e.get_points()]
        except Exception:
            continue
        if not (e.closed or (len(pts) >= 5 and math.dist(pts[0], pts[-1]) < 1e-6)) or len(pts) not in (4, 5):
            continue
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(xs) - min(xs), max(ys) - min(ys)
        if w > 0 and h > 0 and 0.2 < w / h < 5:
            fr.append((min(xs), min(ys), max(xs), max(ys)))
    return fr


def dimension_scale(msp, region=None):
    """Millimetres per drawing unit, from DIMENSION entities (their measured value / drawn length).
    Returns (mm_per_unit, n) or (None, 0). Handles sheets drawn at 1 unit = 0.5 m, 1 unit = 1 mm ..."""
    rs = []
    for d in msp.query("DIMENSION"):
        try:
            p2, p3 = d.dxf.defpoint2, d.dxf.defpoint3
        except Exception:
            continue
        if region and not (region[0] <= p2.x <= region[2] and region[1] <= p2.y <= region[3]):
            continue
        geo = math.dist((p2.x, p2.y), (p3.x, p3.y))
        if geo < 1e-9:
            continue
        txt = (d.dxf.get("text", "") or "").strip()
        m = re.fullmatch(r"\d{2,6}", txt) if txt and txt != "<>" else None
        val = float(m.group(0)) if m else d.dxf.get("actual_measurement", None)
        if val and val > 0:
            rs.append(val / geo)
    if len(rs) < 5:
        return None, len(rs)
    med = statistics.median(rs)
    good = [r for r in rs if abs(r / med - 1) < 0.02]
    if len(good) < max(5, 0.5 * len(rs)):
        return None, len(rs)
    return statistics.median(good), len(good)


def find_plans(doc):
    """Plans in model space: titled '... FLOOR PLAN' texts and the sheet frame around each.
    One entry per frame (a sheet holding several small key plans is listed once).
    Returns [{id, title, bbox, mm_per_unit, n_dims, plan_title, titles}] ordered by size."""
    from engine import read_plan_title
    msp = doc.modelspace()
    titles = [t for t in _titles(msp) if re.search(r"FLOOR|\bFL\b|\bFLR\b|LEVEL|TERRACE|BASEMENT|PODIUM|STILT|PARKING|FLAT|UNIT|TYPE", t["text"])
              and "REFER" not in t["text"]]
    frames = _frames(msp)
    groups = {}
    for t in titles:
        inside = [f for f in frames if f[0] <= t["x"] <= f[2] and f[1] <= t["y"] <= f[3]]
        if inside:
            f = min(inside, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
        else:
            s = max(t["h"], 1e-6) * 120
            f = (t["x"] - s * 0.6, t["y"], t["x"] + s * 0.6, t["y"] + s * 0.8)
        groups.setdefault(tuple(round(v, 6) for v in f), []).append(t)
    keys = list(groups)
    # a frame that encloses other titled frames is the whole drawing border: skip it
    keys = [k for k in keys if not any(o != k and k[0] <= o[0] and k[1] <= o[1] and k[2] >= o[2] and k[3] >= o[3] for o in keys)]
    # sheets titled ELEVATION / SECTION (in larger text than the plan note) are not plans
    other = []
    for e in msp.query("TEXT MTEXT"):
        t = _text_of(e).upper()
        if re.search(r"ELEVATION|SECTION", t) and len(t) < 60:
            try:
                h = float((e.dxf.get("char_height", 0) if e.dxftype() == "MTEXT" else e.dxf.get("height", 0)) or 0)
                other.append((e.dxf.insert.x, e.dxf.insert.y, h))
            except Exception:
                pass
    def _is_drawing_sheet(k):
        hmax = max(t["h"] for t in groups[k])
        return any(k[0] <= x <= k[2] and k[1] <= y <= k[3] and h >= hmax * 0.99 for x, y, h in other)
    keys = [k for k in keys if not _is_drawing_sheet(k)]

    def _dedupe(ts):
        """Title lines repeated / split across lines ('2ND,3RD ... 25TH FLOOR PLAN' and '24TH,25TH FLOOR PLAN')."""
        info = [(t, read_plan_title(t["text"])) for t in ts]
        keep = []
        for t, pt in sorted(info, key=lambda it: -((it[1] or {}).get("count", 0) * 1000 + len(it[0]["text"]))):
            fl = set((pt or {}).get("floors", []))
            dup = False
            for u, upt in keep:
                ufl = set((upt or {}).get("floors", []))
                if t["text"] in u["text"] or (fl and fl <= ufl) or (not fl and (pt or {}).get("level") and (pt or {}).get("level") == (upt or {}).get("level") and t["text"][-20:] == u["text"][-20:]):
                    dup = True
                    break
            if not dup:
                keep.append((t, pt))
        return [t for t, _ in keep]

    # title-block divider: a vertical line over ~full frame height in the frame's last 20 %
    verts = []
    for e in msp.query("LINE LWPOLYLINE"):
        try:
            pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)] if e.dxftype() == "LINE" else [(p[0], p[1]) for p in e.get_points()]
        except Exception:
            continue
        for a, b in zip(pts, pts[1:]):
            if abs(a[0] - b[0]) < 1e-6 and abs(a[1] - b[1]) > 0:
                verts.append((a[0], min(a[1], b[1]), max(a[1], b[1])))

    def _plan_area(k):
        h = k[3] - k[1]
        xs = [x for x, y0, y1 in verts if k[0] + 0.8 * (k[2] - k[0]) < x < k[2] - 1e-6 and y0 <= k[1] + 0.05 * h and y1 >= k[3] - 0.05 * h]
        return (k[0], k[1], min(xs), k[3]) if xs else k

    out = []
    for k in keys:
        ts = _dedupe(groups[k])
        infos = [(read_plan_title(t["text"]), t) for t in ts]
        best = max(infos, key=lambda it: ((it[0] or {}).get("count", 0), bool(it[0]), it[1]["h"], len(it[1]["text"])))
        mm, n = dimension_scale(msp, k)
        names = [t["text"][:60] for t in ts]
        title = best[1]["text"] if len(names) <= 2 else f"Sheet with {len(names)} plans: " + ", ".join(n[:28] for n in names[:4])
        title = re.sub(r"\b(\w+)(?: \1\b)+", r"\1", title)        # "FLOOR FLOOR PLAN" -> "FLOOR PLAN"
        out.append({"title": title[:110], "bbox": [round(v, 4) for v in k], "plan_bbox": [round(v, 4) for v in _plan_area(k)],
                    "mm_per_unit": mm, "n_dims": n,
                    "plan_title": best[0] if len(names) <= 2 else None, "titles": names})
    out.sort(key=lambda p: (len(p["titles"]) > 2, -p["bbox"][3], p["bbox"][0]))
    for i, p in enumerate(out):
        p["id"] = i
    return out


# ---------------------------------------------------------------- crop + preview
def _center(e):
    t = e.dxftype()
    if t in ("INSERT", "TEXT", "MTEXT"):
        p = e.dxf.insert
        return p.x, p.y, 0.0
    b = ezbbox.extents([e], fast=True)
    if not b.has_data:
        return None
    return b.center.x, b.center.y, max(b.size.x, b.size.y)


def crop_to_dxf(doc, region, mm_per_unit=None, geom_region=None):
    """Entities whose centre lies inside region -> new DXF in millimetres (INSUNITS=4), origin at
    the region's corner. Entities larger than the region (frames) are dropped. With geom_region,
    drawn geometry must lie inside it (e.g. the sheet minus its title block) while texts (the
    opening schedule, room names) are taken from the whole region."""
    from ezdxf.addons import Importer
    from ezdxf.math import Matrix44
    x0, y0, x1, y1 = region
    span = max(x1 - x0, y1 - y0)
    msp = doc.modelspace()
    keep = []
    for e in msp:
        if e.dxftype() not in GEOM + ("TEXT", "MTEXT", "DIMENSION"):
            continue
        try:
            c = _center(e) if e.dxftype() != "DIMENSION" else (e.dxf.defpoint.x, e.dxf.defpoint.y, 0.0)
        except Exception:
            continue
        if not (c and x0 <= c[0] <= x1 and y0 <= c[1] <= y1 and c[2] <= span * 1.05):
            continue
        if geom_region and e.dxftype() not in ("TEXT", "MTEXT", "DIMENSION"):
            gx0, gy0, gx1, gy1 = geom_region
            if not (gx0 <= c[0] <= gx1 and gy0 <= c[1] <= gy1):
                continue
        keep.append(e)
    if not keep:
        raise ValueError("Nothing found inside the selected area.")
    if mm_per_unit is None:
        units = doc.header.get("$INSUNITS", 4)
        mm_per_unit = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}.get(units, 1.0)
    dst = ezdxf.new("R2010")
    dst.header["$INSUNITS"] = 4
    imp = Importer(doc, dst)
    imp.import_entities(keep, dst.modelspace())
    imp.finalize()
    m = Matrix44.chain(Matrix44.translate(-x0, -y0, 0), Matrix44.scale(mm_per_unit, mm_per_unit, mm_per_unit))
    for e in dst.modelspace():
        try:
            e.transform(m)
        except Exception:
            pass
    buf = io.StringIO()
    dst.write(buf)
    return buf.getvalue().encode("utf-8"), len(keep)


def preview_png(doc, region=None, width=1600, max_entities=60000):
    """Fast line preview of the model space (or a region) -> (png bytes, transform dict) so the
    browser can turn a clicked rectangle back into drawing coordinates."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:   # preview only; the estimate works without it
        raise ValueError("Preview needs Pillow: pip install pillow")
    msp = doc.modelspace()
    segs = []

    def take(e, depth=0):
        t = e.dxftype()
        try:
            if t == "LINE":
                segs.append(((e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)))
            elif t in ("LWPOLYLINE", "POLYLINE", "ARC", "CIRCLE", "SPLINE", "ELLIPSE"):
                from ezdxf import path as ezpath
                pts = [(v.x, v.y) for v in ezpath.make_path(e).flattening(0.5)] if t != "LWPOLYLINE" else [(p[0], p[1]) for p in e.get_points()]
                if t == "LWPOLYLINE" and e.closed and pts:
                    pts.append(pts[0])
                segs.extend(zip(pts, pts[1:]))
            elif t == "INSERT" and depth < 2:
                for v in e.virtual_entities():
                    take(v, depth + 1)
        except Exception:
            pass

    for e in msp:
        if len(segs) > max_entities * 4:
            break
        take(e)
    if region:
        x0, y0, x1, y1 = region
        segs = [s for s in segs if x0 <= s[0][0] <= x1 and y0 <= s[0][1] <= y1]
    if not segs:
        raise ValueError("Nothing to preview.")
    xs = sorted(p[0] for s in segs for p in s)
    ys = sorted(p[1] for s in segs for p in s)
    if region:
        x0, y0, x1, y1 = region
    else:                                   # ignore far-away stray entities (1st / 99th percentile)
        k = max(0, len(xs) // 200)
        x0, x1, y0, y1 = xs[k], xs[-1 - k], ys[k], ys[-1 - k]
    w = max(x1 - x0, 1e-9)
    h = max(y1 - y0, 1e-9)
    sc = width / w
    H = max(200, min(4000, int(h * sc)))
    img = Image.new("RGB", (width, H), (11, 17, 32))
    dr = ImageDraw.Draw(img)
    for (a, b) in segs:
        dr.line([((a[0] - x0) * sc, H - (a[1] - y0) * sc), ((b[0] - x0) * sc, H - (b[1] - y0) * sc)], fill=(203, 213, 225), width=1)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue(), {"x0": x0, "y0": y0, "x1": x1, "y1": y1, "px_w": width, "px_h": H}
