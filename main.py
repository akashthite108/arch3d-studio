import tempfile
import os
import re
import math
from collections import Counter
import pymupdf
import trimesh
from fastapi import FastAPI, UploadFile, File, Form
from fastapi.responses import HTMLResponse, JSONResponse, Response
from shapely.geometry import Polygon, LineString, box
from shapely.ops import unary_union

app = FastAPI(title="Arch3D Exact Studio v1.9")

LATEST_GLB = {"bytes": None}
LATEST_PREVIEW = {"png": None, "page_w": 0.0, "page_h": 0.0}
PT_TO_METERS = 0.0254 / 72.0  # Exact: 1 PDF point = 1/72 inch

ROOM_KEYWORDS = [
    "LIVING ROOM", "LIVING", "MASTER BEDROOM", "BEDROOM", "KITCHEN",
    "DINING", "TOILET", "WASH AREA", "SITOUT", "BALCONY", "WALK - IN",
    "WALK-IN", "WALK IN", "FOYER", "UTILITY", "STORE", "STUDY",
    "PUJA", "DRESS", "LOBBY", "PASSAGE", "TERRACE", "HALL", "BATH"
]
DIM_REGEX = re.compile(r"(\d+\.\d{1,3})\s*[xX×]\s*(\d+\.\d{1,3})")


def rgb_to_hex(rgb):
    if not rgb:
        return "#ffffff"
    return "#{:02x}{:02x}{:02x}".format(
        int(max(0, min(1, rgb[0])) * 255),
        int(max(0, min(1, rgb[1])) * 255),
        int(max(0, min(1, rgb[2])) * 255),
    )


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


def extract_room_labels(page, scale: float, page_h: float, cx: float, cy: float):
    names = []
    dims = []

    text_dict = page.get_text("dict")
    for block in text_dict.get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            txt = "".join(s.get("text", "") for s in line.get("spans", [])).strip()
            if not txt:
                continue
            upper = " ".join(txt.upper().split())
            x0, y0, x1, y1 = line["bbox"]
            mx = ((x0 + x1) / 2.0) * scale
            my = (page_h - (y0 + y1) / 2.0) * scale

            m = DIM_REGEX.search(upper)
            if m:
                d1, d2 = float(m.group(1)), float(m.group(2))
                if min(d1, d2) >= 0.60 and max(d1, d2) <= 25.0:
                    dims.append({"text": f"{m.group(1)} × {m.group(2)} m", "x": mx, "y": my, "used": False})
                    rem = DIM_REGEX.sub("", upper).strip(" -:")
                    for kw in ROOM_KEYWORDS:
                        if kw in rem:
                            names.append({"name": kw.title(), "x": mx, "y": my})
                            break
                    continue

            if "DUCT" in upper or "WIDE" in upper or "SUNK" in upper:
                continue
            for kw in ROOM_KEYWORDS:
                if kw == upper or (kw in upper and len(upper) <= len(kw) + 6):
                    clean_name = "Walk-In" if "WALK" in kw else kw.title()
                    names.append({"name": clean_name, "x": mx, "y": my})
                    break

    unique_names = []
    for n in names:
        if not any(u["name"] == n["name"] and math.hypot(u["x"] - n["x"], u["y"] - n["y"]) < 0.8 for u in unique_names):
            unique_names.append(n)

    labels = []
    for n in unique_names:
        best_dim = None
        best_dist = 1.6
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


def inspect_pdf(file_bytes: bytes):
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    page = doc[0]
    drawings = page.get_drawings()

    pix = page.get_pixmap(matrix=pymupdf.Matrix(1.5, 1.5), alpha=False)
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
        for k, v in style_counts.most_common(35)
    ]
    return {
        "mode": "pdf",
        "total_paths": len(drawings),
        "page_w_pt": LATEST_PREVIEW["page_w"],
        "page_h_pt": LATEST_PREVIEW["page_h"],
        "layers": layers,
    }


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


def parse_pdf_to_3d(
    file_bytes: bytes,
    wall_height: float,
    pdf_scale: float,
    custom_m_per_pt: float,
    line_thickness: float,
    seal_radius: float,
    max_wall_thick: float,
    selected_walls: str,
    selected_windows: str,
    selected_doors: str,
):
    doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    page = doc[0]
    page_h = page.rect.height

    scale = custom_m_per_pt if custom_m_per_pt > 0 else PT_TO_METERS * pdf_scale
    wall_styles = {s.strip() for s in selected_walls.split("||") if s.strip()}
    win_styles = set()  # walls-only
    door_styles = set()  # walls-only

    rcc_polygons = []
    masonry_lines = []
    window_lines = []
    door_leaf_lines = []
    toilet_floors = []
    wash_floors = []
    sitout_floors = []

    for d in page.get_drawings():
        key, col = pdf_style_key(d)
        is_fill = d.get("fill") is not None

        is_toilet_fill = is_fill and col == "#dbffb3"
        is_wash_fill = is_fill and col == "#7edfff"
        is_sitout_fill = is_fill and col in ("#ffe6ff",)

        in_wall = key in wall_styles
        in_win = key in win_styles
        in_door = key in door_styles

        if not (in_wall or in_win or in_door or is_toilet_fill or is_wash_fill or is_sitout_fill):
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

        for item in d["items"]:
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

        if is_fill:
            flush_chain()

    # Exact wall union with only hatch-sealing (no distorting simplify/open)
    wall_polys = list(rcc_polygons)
    if masonry_lines:
        mas_raw = unary_union([ln.buffer(line_thickness / 2.0, cap_style=2, join_style=2) for ln in masonry_lines])
        if not mas_raw.is_empty:
            r = max(seal_radius, 0.11)
            mas_raw = mas_raw.buffer(r, join_style=2).buffer(-r, join_style=2)
            mas_raw = mas_raw.simplify(0.055, preserve_topology=True)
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
        cp = Polygon(p.exterior, holes).simplify(0.02, preserve_topology=True)
        if not cp.is_valid:
            cp = cp.buffer(0)
        clean_walls.extend(extract_polys(cp))
    if clean_walls:
        walls_union = unary_union(clean_walls)

    # Window & slider assemblies (sill, header, frame, glass — placed cleanly without breaking walls)
    win_sills = []
    win_headers = []
    win_frames = []
    win_glass = []
    window_count = 0

    if window_lines:
        win_raw = unary_union([ln.buffer(0.06, cap_style=2, join_style=2) for ln in window_lines])
        for cluster in extract_polys(win_raw):
            length, thick = rect_dims(cluster)
            if 0.55 <= length <= 4.5 and thick <= 0.45:
                mrr = cluster.minimum_rotated_rectangle
                window_count += 1
                is_slider = length > 1.85
                sill_h = 0.0 if is_slider else 0.90
                head_h = 2.15 if is_slider else 2.10

                if sill_h > 0:
                    win_sills.append(mrr)
                win_headers.append((mrr, head_h))

                frame_poly = mrr.buffer(-0.012, join_style=2)
                glass_poly = mrr.buffer(-0.042, join_style=2)
                if not frame_poly.is_empty:
                    win_frames.append((frame_poly, sill_h, head_h))
                if not glass_poly.is_empty:
                    win_glass.append((glass_poly, sill_h + 0.04, head_h - 0.04))

    # Door leaves directly from exact vector segments (deduplicated)
    door_polys = []
    if door_leaf_lines:
        door_raw = unary_union([ln.buffer(0.02, cap_style=2, join_style=2) for ln in door_leaf_lines])
        for dp in extract_polys(door_raw):
            length, thick = rect_dims(dp)
            if 0.62 <= length <= 1.30 and thick <= 0.12:
                door_polys.append(dp.minimum_rotated_rectangle)

    wall_meshes = extrude_list(extract_polys(walls_union), 0.0, wall_height, [242, 238, 230, 255])
    sill_meshes = extrude_list(win_sills, 0.0, 0.90, [242, 238, 230, 255])
    header_meshes = []
    for poly, head_h in win_headers:
        header_meshes.extend(extrude_list(extract_polys(poly), head_h, wall_height, [242, 238, 230, 255]))

    frame_meshes = []
    for poly, z0, z1 in win_frames:
        frame_meshes.extend(extrude_list(extract_polys(poly), z0, z0 + 0.045, [45, 50, 58, 255]))
        frame_meshes.extend(extrude_list(extract_polys(poly), z1 - 0.045, z1, [45, 50, 58, 255]))
        rim = poly.difference(poly.buffer(-0.032, join_style=2))
        frame_meshes.extend(extrude_list(extract_polys(rim), z0, z1, [45, 50, 58, 255]))

    glass_meshes = []
    for poly, z0, z1 in win_glass:
        glass_meshes.extend(extrude_list(extract_polys(poly), z0, z1, [140, 200, 230, 120]))

    door_meshes = extrude_list(door_polys, 0.0, 2.10, [138, 86, 52, 255])

    combined_walls = trimesh.util.concatenate(wall_meshes + sill_meshes + header_meshes)
    bounds = combined_walls.bounds
    min_x, min_y, min_z = bounds[0]
    max_x, max_y, max_z = bounds[1]
    width_m = float(max_x - min_x)
    depth_m = float(max_y - min_y)
    cx, cy = (min_x + max_x) / 2.0, (min_y + max_y) / 2.0

    room_labels = extract_room_labels(page, scale, page_h, cx, cy)

    # Crisp orthogonal main floor slab with recessed sunk zones cut out cleanly
    sunk_all = toilet_floors + wash_floors + sitout_floors
    solid_footprint = box(min_x, min_y, max_x, max_y)
    if sunk_all:
        main_floor_geom = solid_footprint.difference(unary_union(sunk_all))
    else:
        main_floor_geom = solid_footprint

    # Extrude main floor (-0.25m to 0.00m) and physically recessed sunk slabs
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

    add_group(wall_meshes + sill_meshes + header_meshes, "Walls_Plaster")
    add_group(frame_meshes, "Window_Frames")
    add_group(glass_meshes, "Window_Glass")
    add_group(door_meshes, "Doors_Wood")
    add_group(main_floor_meshes, "Floor_Main")
    add_group(wet_floor_meshes, "Floor_Wet")
    add_group(sitout_floor_meshes, "Floor_Sitout")

    glb_bytes = scene.export(file_type="glb")

    audit = {
        "width_m": width_m,
        "depth_m": depth_m,
        "height_m": wall_height,
        "windows_detected": window_count,
        "doors_detected": len(door_polys),
        "rooms_labeled": len(room_labels),
        "effective_scale_1_to": scale / PT_TO_METERS,
    }
    return glb_bytes, audit, room_labels


@app.post("/inspect")
async def inspect_file(file: UploadFile = File(...)):
    try:
        content = await file.read()
        info = inspect_pdf(content)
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
    pdf_scale: float = Form(34.09),
    custom_m_per_pt: float = Form(0.0),
    line_thickness: float = Form(0.04),
    seal_radius: float = Form(0.045),
    max_wall_thick: float = Form(0.55),
    selected_walls: str = Form(""),
    selected_windows: str = Form(""),
    selected_doors: str = Form(""),
):
    try:
        content = await file.read()
        glb_bytes, audit, room_labels = parse_pdf_to_3d(
            content, wall_height, pdf_scale, custom_m_per_pt,
            line_thickness, seal_radius, max_wall_thick,
            selected_walls, selected_windows, selected_doors
        )
        LATEST_GLB["bytes"] = glb_bytes
        return JSONResponse({"status": "ok", "audit": audit, "room_labels": room_labels})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/model.glb")
def get_model():
    if not LATEST_GLB["bytes"]:
        return Response(status_code=404)
    return Response(content=LATEST_GLB["bytes"], media_type="model/gltf-binary")


@app.get("/", response_class=HTMLResponse)
def index():
    return """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<title>Arch3D Exact Studio v1.9</title>
<style>
  body { margin: 0; font-family: 'Segoe UI', system-ui, sans-serif; background: #0f172a; color: #e2e8f0; display: flex; height: 100vh; overflow: hidden; }
  #sidebar { width: 380px; padding: 16px; background: #1e293b; border-right: 1px solid #334155; display: flex; flex-direction: column; gap: 10px; overflow-y: auto; }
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
  #main { flex: 1; display: flex; flex-direction: column; position: relative; }
  #tabs { display: flex; justify-content: space-between; align-items: center; background: #1e293b; border-bottom: 1px solid #334155; padding-right: 12px; }
  .tab-group { display: flex; }
  .tab { padding: 11px 18px; cursor: pointer; font-size: 13px; font-weight: 600; color: #94a3b8; border-bottom: 2px solid transparent; }
  .tab.active { color: #38bdf8; border-bottom-color: #38bdf8; background: #0f172a; }
  .view-tools { display: flex; gap: 6px; }
  .view-tools button { width: auto; padding: 5px 10px; font-size: 11px; background: #334155; }
  #view2d, #view3d { flex: 1; position: relative; overflow: auto; }
  #view2d { display: none; background: #0b1120; text-align: center; padding: 10px; }
  #calCanvas { cursor: crosshair; border: 1px solid #334155; max-width: 100%; }
  #calBar { background: #1e293b; padding: 8px 12px; border-radius: 6px; margin-bottom: 8px; display: inline-flex; gap: 10px; align-items: center; font-size: 12px; }
  #calBar input { width: 85px; padding: 5px; }
  #calBar button { width: auto; padding: 6px 12px; }
  #measureHud { display: none; position: absolute; top: 14px; left: 14px; background: rgba(15, 23, 42, 0.92); color: #f8fafc; padding: 10px 14px; border-radius: 8px; border: 1px solid #f97316; font-size: 13px; line-height: 1.5; z-index: 20; pointer-events: none; box-shadow: 0 4px 14px rgba(0,0,0,0.3); }
  a.dl { display: none; text-align: center; background: #16a34a; color: #fff; text-decoration: none; padding: 9px; border-radius: 6px; font-weight: 600; font-size: 13px; }
  .layer-row { display: flex; align-items: center; justify-content: space-between; gap: 6px; margin-bottom: 5px; font-family: monospace; font-size: 11px; border-bottom: 1px solid #1e293b; padding-bottom: 4px; }
  .layer-name { display: flex; align-items: center; gap: 5px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; max-width: 225px; }
  .role-sel { width: 88px; padding: 3px 4px; font-size: 11px; background: #1e293b; border: 1px solid #475569; border-radius: 4px; color: #e2e8f0; }
  .swatch { width: 11px; height: 11px; border-radius: 2px; border: 1px solid #64748b; display: inline-block; flex-shrink: 0; }
  .row { display: flex; gap: 8px; }
  .row > div { flex: 1; }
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
    <h2>Arch3D Exact Studio v1.9</h2>
    <div>
      <label>Upload Vector Layout PDF</label>
      <input type="file" id="cadFile" accept=".pdf" />
    </div>
    <button class="sec" id="inspectBtn">1. Inspect Layers &amp; 2D Preview</button>
    <div id="layerBox" style="display:none;"></div>
    <div class="row">
      <div>
        <label>PDF Scale (1:X)</label>
        <input type="number" id="pdfScale" value="34.09" step="0.01" />
      </div>
      <div>
        <label>Wall Height (m)</label>
        <input type="number" id="wallHeight" value="3.0" step="0.1" />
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
    <div id="calStatus" style="font-size:11px;color:#4ade80;">Exact Scale Ready (1:34.09) — or re-calibrate in 2D Tab.</div>
    <button id="runBtn">2. Render Exact 3D Apartment</button>
    <a id="dlBtn" class="dl" href="/model.glb" download="exact_apartment.glb">Download Exact .GLB</a>
    <div id="audit">Upload <b>unit plan.pdf</b> → Click <b>1. Inspect</b> → Click <b>2. Render Exact 3D Apartment</b>.</div>
  </div>

  <div id="main">
    <div id="tabs">
      <div class="tab-group">
        <div class="tab" id="tab2d">2D PDF Scale Calibrator</div>
        <div class="tab active" id="tab3d">3D Exact Studio</div>
      </div>
      <div class="view-tools">
        <button id="labelsBtn" class="active-tool">Room Labels: ON</button>
        <button id="measureBtn">Tape Measure: OFF</button>
        <button id="clearMeasureBtn" style="display:none;">Clear Tape</button>
        <button id="themeBtn">Sky: Daylight</button>
        <button id="topBtn">Top View</button>
        <button id="isoBtn">3D Iso</button>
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
  </div>

<script type="module">
  import * as THREE from 'three';
  import { OrbitControls } from 'three/addons/controls/OrbitControls.js';
  import { GLTFLoader } from 'three/addons/loaders/GLTFLoader.js';

  const tab2d = document.getElementById('tab2d');
  const tab3d = document.getElementById('tab3d');
  const view2d = document.getElementById('view2d');
  const view3d = document.getElementById('view3d');
  const measureHud = document.getElementById('measureHud');

  function showTab(mode) {
    if (mode === '2d') {
      tab2d.classList.add('active'); tab3d.classList.remove('active');
      view2d.style.display = 'block'; view3d.style.display = 'none';
    } else {
      tab3d.classList.add('active'); tab2d.classList.remove('active');
      view3d.style.display = 'block'; view2d.style.display = 'none';
      resize3D();
    }
  }
  tab2d.onclick = () => showTab('2d');
  tab3d.onclick = () => showTab('3d');

  // --- Procedural Architectural Textures ---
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

  // --- 2D Calibration ---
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

  // --- Three.js Studio ---
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(0xf1f5f9);

  const camera = new THREE.PerspectiveCamera(38, 1, 0.1, 1000);
  camera.position.set(14, 17, 15);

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
  sunLight.position.set(16, 28, 12);
  sunLight.castShadow = true;
  sunLight.shadow.mapSize.width = 2048;
  sunLight.shadow.mapSize.height = 2048;
  sunLight.shadow.camera.near = 2;
  sunLight.shadow.camera.far = 75;
  sunLight.shadow.camera.left = -16;
  sunLight.shadow.camera.right = 16;
  sunLight.shadow.camera.top = 16;
  sunLight.shadow.camera.bottom = -16;
  sunLight.shadow.bias = -0.0002;
  sunLight.shadow.normalBias = 0.04;
  scene.add(sunLight);

  const bounceLight = new THREE.DirectionalLight(0xdbeafe, 0.45);
  bounceLight.position.set(-14, 14, -14);
  scene.add(bounceLight);

  const ground = new THREE.Mesh(
    new THREE.PlaneGeometry(120, 120),
    new THREE.MeshStandardMaterial({ color: 0xe2e8f0, roughness: 0.95 })
  );
  ground.rotation.x = -Math.PI / 2;
  ground.position.y = -0.26;
  ground.receiveShadow = true;
  scene.add(ground);

  let currentModel = null;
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

  // --- 3D Tape Measure ---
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
  document.getElementById('topBtn').onclick = () => { camera.position.set(0, 25, 0.01); controls.target.set(0, 0, 0); };
  document.getElementById('isoBtn').onclick = () => { camera.position.set(14, 17, 15); controls.target.set(0, 0, 0); };

  function resize3D() {
    const w = view3d.clientWidth || window.innerWidth - 380;
    const h = view3d.clientHeight || window.innerHeight - 42;
    camera.aspect = w / h; camera.updateProjectionMatrix();
    renderer.setSize(w, h);
  }
  resize3D();
  window.addEventListener('resize', resize3D);
  function animate() { requestAnimationFrame(animate); controls.update(); renderer.render(scene, camera); }
  animate();

  function defaultRole(layerStr) {
    if (layerStr.startsWith('FILL | #007095') || layerStr.startsWith('FILL | #00bfff') ||
        layerStr.startsWith('STROKE | #00dd36') || layerStr.startsWith('STROKE | #7e00ff')) return 'wall';
    if (layerStr.startsWith('STROKE | #00ffff | w=0.72') || layerStr.startsWith('STROKE | #0000ff')) return 'ignore';
    if (layerStr.startsWith('STROKE | #ff007e') || layerStr.startsWith('STROKE | #bf00ff') ||
        layerStr.startsWith('STROKE | #007095')) return 'ignore';
    return 'ignore';
  }

  document.getElementById('inspectBtn').onclick = async () => {
    const fileInput = document.getElementById('cadFile');
    if (!fileInput.files.length) return alert('Select your unit plan .pdf first.');
    const fd = new FormData(); fd.append('file', fileInput.files[0]);
    const res = await fetch('/inspect', { method: 'POST', body: fd });
    const data = await res.json();
    const box = document.getElementById('layerBox');
    box.style.display = 'block';
    if (data.status !== 'ok') { box.innerText = 'Error: ' + data.message; return; }

    box.innerHTML = '<b>Assign Layer Roles (Auto-Detected):</b><br/>' + data.info.layers.map(l => {
      const role = defaultRole(l.layer);
      return `<div class="layer-row">
        <span class="layer-name" title="${l.layer}">
          <span class="swatch" style="background:${l.color}"></span>${l.layer} (${l.count})
        </span>
        <select class="role-sel" data-layer="${l.layer}">
          <option value="ignore" ${role==='ignore'?'selected':''}>Ignore</option>
          <option value="wall" ${role==='wall'?'selected':''}>Wall</option>
          <option value="window" ${role==='window'?'selected':''}>Window</option>
          <option value="door" ${role==='door'?'selected':''}>Door</option>
        </select>
      </div>`;
    }).join('');

    pageW_pt = data.info.page_w_pt; pageH_pt = data.info.page_h_pt;
    pts = []; customMPerPt = 0.0;
    pdfImg.onload = () => { showTab('2d'); drawCanvas(); };
    pdfImg.src = '/preview.png?t=' + Date.now();
  };

  function applyRealisticMaterials() {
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
        child.material = new THREE.MeshStandardMaterial({ color: 0x334155, roughness: 0.4, metalness: 0.5, flatShading: true });
        child.castShadow = true; child.receiveShadow = true;
      } else if (tag.includes('window_glass')) {
        // MeshStandardMaterial with depthWrite:false avoids the black transmission pass artifact
        child.material = new THREE.MeshStandardMaterial({
          color: 0x7dd3fc, transparent: true, opacity: 0.35,
          roughness: 0.15, metalness: 0.1, depthWrite: false, side: THREE.DoubleSide, flatShading: true
        });
        child.castShadow = false; child.receiveShadow = false;
      } else if (tag.includes('doors_wood')) {
        child.material = new THREE.MeshStandardMaterial({ color: 0x8b5a2b, roughness: 0.55, metalness: 0.05, flatShading: true });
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
    if (!fileInput.files.length) return alert('Select a .pdf file first.');

    const walls = [], windows = [], doors = [];
    document.querySelectorAll('.role-sel').forEach(sel => {
      if (sel.value === 'wall') walls.push(sel.dataset.layer);
      if (sel.value === 'window') windows.push(sel.dataset.layer);
      if (sel.value === 'door') doors.push(sel.dataset.layer);
    });

    const fd = new FormData();
    fd.append('file', fileInput.files[0]);
    fd.append('wall_height', document.getElementById('wallHeight').value);
    fd.append('pdf_scale', document.getElementById('pdfScale').value);
    fd.append('custom_m_per_pt', customMPerPt);
    fd.append('selected_walls', walls.join('||'));
    fd.append('selected_windows', windows.join('||'));
    fd.append('selected_doors', doors.join('||'));

    document.getElementById('audit').innerText = 'Extracting exact layout geometry & room labels...';
    const res = await fetch('/convert', { method: 'POST', body: fd });
    const data = await res.json();
    if (data.status !== 'ok') { document.getElementById('audit').innerText = 'Error: ' + data.message; return; }

    const a = data.audit;
    document.getElementById('audit').innerHTML = `
      <b>Exact 3D Build Complete</b><br/>
      Plan Size: <b>${a.width_m} m × ${a.depth_m} m × ${a.height_m} m</b><br/>
      Windows: <b>${a.windows_detected}</b> | Doors: <b>${a.doors_detected}</b> | Rooms Labeled: <b>${a.rooms_labeled}</b><br/>
      Scale: <b>1:${a.effective_scale_1_to}</b>
    `;
    document.getElementById('dlBtn').style.display = 'block';
    showTab('3d');
    clearMeasure();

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
    });
  };
</script>
</body>
</html>"""