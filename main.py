# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""Arch3D Exact Studio — web server.

The measuring / 3D / BOQ engine lives in engine.py (re-exported here for scripts and tests).
The studio page and its scripts live in web/; Three.js is bundled in web/vendor so the app and the
shared client page work without internet.

Every browser gets its own session (cookie), so several people can use one server at once.
Run on your network:  uvicorn main:app --host 0.0.0.0 --port 8000   (or start_arch3d.bat)
"""
import base64
import json
import os
import re
import secrets
import socket
import threading
import time
from collections import OrderedDict
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from boq_industrial import boq_to_csv_bytes as ind_boq_csv
from boq_industrial import BUILTIN_PROFILES, boq_to_printable_html, boq_to_xlsx_bytes, recalculate_boq_totals
from engine import *  # noqa: F401,F403  (engine API re-exported: parse_pdf_to_3d, inspect_pdf, ...)
from engine import inspect_dxf, inspect_pdf, parse_dxf_to_3d, parse_pdf_to_3d
import building as bld
import cad

WEB = Path(__file__).resolve().parent / "web"
app = FastAPI(title="Arch3D Exact Studio v2.1 + BOQ")
app.mount("/static", StaticFiles(directory=str(WEB)), name="static")


# ===================== PER-USER SESSIONS =====================
SESSION_COOKIE = "arch3d_sid"
SESSION_TTL_S = 8 * 3600
SESSION_MAX = 40
_sessions: "OrderedDict[str, dict]" = OrderedDict()
_lock = threading.Lock()


def _new_session():
    return {"bytes": None, "labels": [], "audit": {}, "boq": None,
            "png": None, "page_w": 0.0, "page_h": 0.0, "t": time.time()}


def session_for(request: Request) -> dict:
    sid = getattr(request.state, "sid", None) or "anon"
    now = time.time()
    with _lock:
        for k in [k for k, v in _sessions.items() if now - v["t"] > SESSION_TTL_S]:
            _sessions.pop(k, None)
        s = _sessions.get(sid)
        if s is None:
            s = _sessions[sid] = _new_session()
            while len(_sessions) > SESSION_MAX:
                _sessions.popitem(last=False)          # drop the least recently used
        s["t"] = now
        _sessions.move_to_end(sid)
        return s


# ===================== ACCESS PASSWORD (optional) =====================
# Set ARCH3D_PASSWORD (e.g. in start_arch3d.bat) so that only people who know it can open the studio
# from another phone / PC on the Wi-Fi. Without it the studio stays open as before (local use).
ACCESS_PASSWORD = os.environ.get("ARCH3D_PASSWORD", "")
AUTH_COOKIE = "arch3d_auth"
_AUTH_KEY = secrets.token_bytes(32)          # new key each start: logins expire when the studio restarts
_login_fails: dict = {}


def _auth_token():
    import hashlib, hmac
    return hmac.new(_AUTH_KEY, ACCESS_PASSWORD.encode("utf-8"), hashlib.sha256).hexdigest()


_LOGIN_PAGE = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Sign in</title><style>body{font-family:Arial,sans-serif;background:#0f172a;color:#e2e8f0;display:flex;align-items:center;
justify-content:center;height:100vh;margin:0}form{background:#1e293b;padding:28px;border-radius:10px;width:280px}
input,button{width:100%;padding:10px;margin-top:10px;border-radius:6px;border:1px solid #334155;box-sizing:border-box}
button{background:#2563eb;color:#fff;border:0;font-weight:bold}p{color:#f87171;font-size:13px}</style></head>
<body><form method="post" action="/login"><b>Studio sign-in</b>{msg}
<input type="password" name="password" placeholder="Password" autofocus required/>
<button type="submit">Sign in</button></form></body></html>"""


@app.middleware("http")
async def access_guard(request: Request, call_next):
    path = request.url.path
    if ACCESS_PASSWORD and path not in ("/login", "/favicon.ico"):
        import hmac
        if not hmac.compare_digest(request.cookies.get(AUTH_COOKIE, ""), _auth_token()):
            if request.method == "GET" and not path.startswith(("/static", "/api", "/building", "/rates", "/boq", "/cad")):
                from fastapi.responses import RedirectResponse
                return RedirectResponse("/login", status_code=303)
            return JSONResponse({"status": "error", "message": "Sign in first."}, status_code=401)
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


@app.get("/login")
def login_page():
    from fastapi.responses import HTMLResponse
    return HTMLResponse(_LOGIN_PAGE.replace("{msg}", ""))


@app.post("/login")
async def login_submit(request: Request):
    import hmac
    from fastapi.responses import HTMLResponse, RedirectResponse
    ip = request.client.host if request.client else "?"
    now = time.time()
    fails = [t for t in _login_fails.get(ip, []) if now - t < 300]
    if len(fails) >= 5:
        return HTMLResponse(_LOGIN_PAGE.replace("{msg}", "<p>Too many attempts — wait 5 minutes.</p>"), status_code=429)
    form = await request.form()
    if ACCESS_PASSWORD and hmac.compare_digest(str(form.get("password", "")), ACCESS_PASSWORD):
        _login_fails.pop(ip, None)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie(AUTH_COOKIE, _auth_token(), max_age=12 * 3600, httponly=True, samesite="strict")
        return r
    fails.append(now)
    _login_fails[ip] = fails
    return HTMLResponse(_LOGIN_PAGE.replace("{msg}", "<p>Wrong password.</p>"), status_code=401)


@app.middleware("http")
async def session_cookie(request: Request, call_next):
    sid = request.cookies.get(SESSION_COOKIE)
    fresh = not (sid and re.fullmatch(r"[A-Za-z0-9_-]{16,64}", sid))
    if fresh:
        sid = secrets.token_urlsafe(18)
    request.state.sid = sid
    response = await call_next(request)
    if fresh:
        response.set_cookie(SESSION_COOKIE, sid, max_age=SESSION_TTL_S, httponly=True, samesite="lax")
    return response


# ===================== OFFLINE CLIENT PAGE =====================
_SHARE_IMPORTMAP = None


def _data_url(text: str) -> str:
    return "data:text/javascript;base64," + base64.b64encode(text.encode("utf-8")).decode("ascii")


def share_importmap() -> str:
    """Import map with Three.js + Arch3D modules inlined as data: URLs, so the downloaded client
    page opens offline (phone or PC). Relative imports inside modules are rewritten to bare names."""
    global _SHARE_IMPORTMAP
    if _SHARE_IMPORTMAP is None:
        v = WEB / "vendor" / "three"
        ex = v / "examples" / "jsm"
        fix = lambda t: t.replace("'../utils/BufferGeometryUtils.js'", "'three/addons/utils/BufferGeometryUtils.js'")
        mods = {
            "three": (v / "build" / "three.module.js").read_text(encoding="utf-8"),
            "three/addons/controls/OrbitControls.js": (ex / "controls" / "OrbitControls.js").read_text(encoding="utf-8"),
            "three/addons/controls/PointerLockControls.js": (ex / "controls" / "PointerLockControls.js").read_text(encoding="utf-8"),
            "three/addons/loaders/GLTFLoader.js": fix((ex / "loaders" / "GLTFLoader.js").read_text(encoding="utf-8")),
            "three/addons/utils/BufferGeometryUtils.js": (ex / "utils" / "BufferGeometryUtils.js").read_text(encoding="utf-8"),
            "arch3d/walk": (WEB / "walk.js").read_text(encoding="utf-8"),
            "arch3d/interiors": (WEB / "interiors.js").read_text(encoding="utf-8"),
        }
        _SHARE_IMPORTMAP = json.dumps({"imports": {k: _data_url(t) for k, t in mods.items()}})
    return _SHARE_IMPORTMAP


# ===================== API ROUTES =====================
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(str(WEB / "index.html"), media_type="text/html")


def lan_addresses():
    ips = set()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))          # no packet is sent; picks the LAN interface
        ips.add(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except Exception:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


@app.get("/api/lan")
def api_lan(request: Request):
    port = request.url.port or 8000
    return {"urls": [f"http://{ip}:{port}/" for ip in lan_addresses()]}


def _cad_load(S, content, fname):
    """DWG/DXF upload -> DXF bytes + parsed doc + plans found in model space (cached by content)."""
    key = (fname, len(content), hash(content[:4096]), hash(content[-4096:]))
    if S.get("cad_key") == key and S.get("cad_doc") is not None:
        return
    dxf = cad.dwg_to_dxf(content) if fname.endswith(".dwg") else content
    doc = cad.read_doc(dxf)
    S.update(cad_key=key, cad_doc=doc, cad_plans=cad.find_plans(doc), cad_region=None, cad_crop=None, cad_mm_user=None)


_UNIT_MM = {1: 25.4, 2: 304.8, 4: 1.0, 5: 10.0, 6: 1000.0}


def _cad_scale(doc, plans, p, region):
    """mm per drawing unit and where it came from: the plan's own dimension strings, other plans
    of the same file, dimensions inside a drawn area, or (last resort) the file's unit setting."""
    if p and p.get("mm_per_unit"):
        return p["mm_per_unit"], "dimensions"
    if region:
        mm, n = cad.dimension_scale(doc.modelspace(), region)
        if mm:
            return mm, "dimensions"
    others = sorted(q["mm_per_unit"] for q in plans if q.get("mm_per_unit"))
    if others:
        return others[len(others) // 2], "other plans in this file"
    return _UNIT_MM.get(doc.header.get("$INSUNITS", 4), 1.0), "file units (no dimensions found — check!)"


def _cad_info(S, plan_id=None, region=None, mm_override=None):
    """Layers + preview for one plan (or a user-drawn area) of the loaded CAD file."""
    doc, plans = S["cad_doc"], S.get("cad_plans") or []
    if plan_id is not None:
        p = next((q for q in plans if q["id"] == plan_id), None)
    else:   # default: the plan that serves the most floors (the typical floor), else the first
        p = max(plans, key=lambda q: ((q.get("plan_title") or {}).get("count", 0), -q["id"])) if plans else None
    if mm_override:
        mm, src = mm_override, "entered"
        S["cad_mm_user"] = mm
    else:
        mm, src = _cad_scale(doc, plans, None if region else p, region)
        if src != "dimensions" and S.get("cad_mm_user"):
            mm, src = S["cad_mm_user"], "entered"
    if region:
        S["cad_region"] = {"bbox": region, "geom": region, "mm": mm, "title": None}
    elif p:
        S["cad_region"] = {"bbox": p["bbox"], "geom": p.get("plan_bbox") or p["bbox"], "mm": mm, "title": p.get("plan_title")}
    else:
        S["cad_region"] = {"bbox": None, "geom": None, "mm": mm, "title": None}
    R = S["cad_region"]
    if R["bbox"]:
        dxf, n = cad.crop_to_dxf(doc, R["bbox"], R["mm"], R["geom"])
    else:   # no sheets found: the whole drawing, scaled to mm
        from ezdxf import bbox as _bb
        ext = _bb.extents(doc.modelspace(), fast=True)
        if not ext.has_data:
            raise ValueError("The CAD file has no drawing in model space.")
        box = [ext.extmin.x - 1, ext.extmin.y - 1, ext.extmax.x + 1, ext.extmax.y + 1]
        R["bbox"] = R["geom"] = box
        dxf, n = cad.crop_to_dxf(doc, box, R["mm"], None)
    S["cad_crop"] = dxf
    info = inspect_dxf(dxf)
    try:
        png, tf = cad.preview_png(doc, R["geom"])
        S["png"] = png
        info["preview"] = tf
    except ValueError:
        S["png"] = None
    info["plans"] = [{"id": q["id"], "title": q["title"], "floors": (q.get("plan_title") or {}).get("count", 0),
                      "level": (q.get("plan_title") or {}).get("level"), "mm_per_unit": q["mm_per_unit"]} for q in plans]
    info["plan_id"] = p["id"] if (p and not region) else None
    S["cad_plan_id"] = info["plan_id"]
    info["plan_title"] = R["title"]
    info["mm_per_unit"] = R["mm"]
    info["scale_source"] = src
    return info


@app.post("/inspect")
async def inspect_file(request: Request, file: UploadFile = File(...)):
    S = session_for(request)
    try:
        content = await file.read()
        fname = (file.filename or "").lower()
        if fname.endswith((".dxf", ".dwg")):
            _cad_load(S, content, fname)
            info = _cad_info(S)
        else:
            S["cad_doc"] = None
            info = inspect_pdf(content)
            S["png"] = info.pop("_preview_png", None)
        S["page_w"], S["page_h"] = info.get("page_w_pt", 0.0), info.get("page_h_pt", 0.0)
        return JSONResponse({"status": "ok", "info": info})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.post("/cad/select")
def cad_select(request: Request, payload: dict = Body(...)):
    """Pick another plan of the loaded CAD file, or a rectangle drawn on the preview."""
    S = session_for(request)
    if S.get("cad_doc") is None:
        return JSONResponse({"status": "error", "message": "Inspect a DWG / DXF first."}, status_code=400)
    try:
        region = payload.get("region")
        if region is not None:
            region = [float(v) for v in region]
            if len(region) != 4 or region[2] <= region[0] or region[3] <= region[1]:
                raise ValueError("Bad area.")
        pid = payload.get("plan_id")
        mm = payload.get("mm_per_unit")
        mm = float(mm) if mm not in (None, "", 0, "0") else None
        if mm is not None and not (0.001 <= mm <= 100000):
            raise ValueError("Scale must be between 0.001 and 100000 mm per unit.")
        if region is None and pid in (None, "") and S.get("cad_region") and mm:   # re-scale the current selection
            R = S["cad_region"]
            if R["title"] is None and R["bbox"]:
                region = R["bbox"]
            else:
                pid = S.get("cad_plan_id")
        info = _cad_info(S, int(pid) if pid not in (None, "") else None, region, mm)
        return {"status": "ok", "info": info}
    except (ValueError, TypeError) as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/preview.png")
def get_preview(request: Request):
    S = session_for(request)
    if not S["png"]:
        return Response(status_code=404)
    return Response(content=S["png"], media_type="image/png")


@app.post("/convert")
async def convert_file(
    request: Request,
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
    S = session_for(request)
    try:
        content = await file.read()
        fname = (file.filename or "").lower()
        ws = wall_structure if wall_structure in ("auto", "thickness", "none") else "auto"
        rmt = max(0.05, min(rcc_min_thick, 1.0))
        if fname.endswith((".dxf", ".dwg")):
            _cad_load(S, content, fname)          # cached: same file as inspected -> no reconversion
            if S.get("cad_crop") is None:
                _cad_info(S)
            content = S["cad_crop"]
            glb_bytes, audit, room_labels, boq_report = parse_dxf_to_3d(
                content, wall_height, line_thickness, seal_radius, max_wall_thick,
                selected_walls, selected_sunk_05, selected_sunk_15, selected_sunk_20,
                selected_windows, selected_doors,
                slab_thickness, ext_opening_pct, int_opening_pct,
                flats_per_floor=flats_per_floor, wall_structure=ws, rcc_min_thick=rmt,
            )
        else:
            glb_bytes, audit, room_labels, boq_report = parse_pdf_to_3d(
                content, wall_height, pdf_scale, custom_m_per_pt,
                line_thickness, seal_radius, max_wall_thick,
                selected_walls, selected_sunk_05, selected_sunk_15, selected_sunk_20,
                selected_windows, selected_doors,
                slab_thickness, ext_opening_pct, int_opening_pct,
                flats_per_floor=flats_per_floor, wall_structure=ws, rcc_min_thick=rmt,
            )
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
        S.update({"bytes": glb_bytes, "labels": room_labels, "audit": audit, "boq": boq_report})
        return JSONResponse({"status": "ok", "audit": audit, "room_labels": room_labels, "boq": boq_report})
    except Exception as e:
        return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/model.glb")
def get_model(request: Request):
    S = session_for(request)
    if not S["bytes"]:
        return Response(status_code=404)
    return Response(content=S["bytes"], media_type="model/gltf-binary")


@app.get("/boq.csv")
def get_boq_csv(request: Request):
    S = session_for(request)
    if not S.get("boq"):
        return Response(content="Render a 3D model first to generate BOQ.", status_code=404)
    return Response(
        content=ind_boq_csv(S["boq"]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="arch3d_industrial_boq.csv"'},
    )


@app.get("/boq.xlsx")
def get_boq_xlsx(request: Request):
    S = session_for(request)
    if not S.get("boq"):
        return Response(content="Render a 3D model first to generate BOQ.", status_code=404)
    try:
        return Response(
            content=boq_to_xlsx_bytes(S["boq"]),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": 'attachment; filename="arch3d_industrial_boq.xlsx"'},
        )
    except Exception as e:
        return Response(content=str(e), status_code=500)


@app.get("/boq-report.html", response_class=HTMLResponse)
def get_boq_printable(request: Request):
    S = session_for(request)
    if not S.get("boq"):
        return HTMLResponse("<h3>Render a 3D model first to generate the BOQ report.</h3>", status_code=404)
    return HTMLResponse(boq_to_printable_html(S["boq"]))


@app.post("/boq/recalc")
def recalc_boq(request: Request, payload: dict = Body(...)):
    S = session_for(request)
    if not S.get("boq"):
        return JSONResponse({"status": "error", "message": "No BOQ generated yet."}, status_code=404)
    try:
        updated = recalculate_boq_totals(
            S["boq"],
            rates_override=payload.get("rates"),
            num_floors=payload.get("num_floors"),
            contingency_pct=payload.get("contingency_pct"),
            gst_pct=payload.get("gst_pct"),
            include_provisional=payload.get("include_provisional"),
            single_unit=payload.get("single_unit"),
            use_labeled_carpet=payload.get("use_labeled_carpet"),
            structural=payload.get("structural"),
            item_names=payload.get("item_names") if isinstance(payload.get("item_names"), dict) else None,
        )
    except (TypeError, ValueError, AttributeError) as e:
        return JSONResponse({"status": "error", "message": f"Invalid value: {e}"}, status_code=400)
    S["boq"] = updated
    return JSONResponse({"status": "ok", "boq": updated})


# ---------------- Rate library: named rate sets (city / project), saved on this PC ----------------
RATE_LIB = Path(os.environ.get("ARCH3D_DATA", Path(__file__).resolve().parent / "data")) / "rate_library.json"
_rate_lock = threading.Lock()
_RATE_NAME = re.compile(r"^[\w .,()&+-]{1,60}$")
_RATE_CODE = re.compile(r"^[A-Z]{2,4}-\d{2}$")


def _load_rate_lib() -> dict:
    try:
        d = json.loads(RATE_LIB.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_rate_lib(d: dict):
    RATE_LIB.parent.mkdir(parents=True, exist_ok=True)
    tmp = RATE_LIB.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, RATE_LIB)


@app.get("/rates/library")
def rate_library_list():
    lib = _load_rate_lib()
    sets = [{"name": k, "count": len(v.get("rates", {})), "saved": "built-in", "builtin": True, "spec": True}
            for k, v in BUILTIN_PROFILES.items()]
    sets += [{"name": k, "count": len(v.get("rates", {})), "saved": v.get("saved", ""), "spec": bool(v.get("items"))}
             for k, v in sorted(lib.items())]
    return {"sets": sets}


@app.get("/rates/library/{name}")
def rate_library_get(name: str):
    if name in BUILTIN_PROFILES:
        b = BUILTIN_PROFILES[name]
        return {"name": name, "rates": b["rates"], "items": b.get("items", {}), "saved": "built-in", "builtin": True}
    v = _load_rate_lib().get(name)
    if not v:
        return JSONResponse({"status": "error", "message": "No such rate set."}, status_code=404)
    return {"name": name, "rates": v.get("rates", {}), "items": v.get("items", {}), "saved": v.get("saved", "")}


@app.post("/rates/library")
def rate_library_save(payload: dict = Body(...)):
    name = str(payload.get("name", "")).strip()
    if not _RATE_NAME.match(name):
        return JSONResponse({"status": "error", "message": "Name: 1-60 letters, digits, spaces or . , ( ) & + -"}, status_code=400)
    rates = {}
    for code, val in (payload.get("rates") or {}).items():
        try:
            v = float(val)
        except (TypeError, ValueError):
            continue
        if _RATE_CODE.match(str(code)) and 0 <= v <= 1e8:
            rates[str(code)] = v
    if not rates:
        return JSONResponse({"status": "error", "message": "No valid rates to save."}, status_code=400)
    if name in BUILTIN_PROFILES:
        return JSONResponse({"status": "error", "message": "That name is a built-in profile — use another name."}, status_code=400)
    items = {}
    for code, txt in (payload.get("items") or {}).items():
        if _RATE_CODE.match(str(code)) and isinstance(txt, str) and 3 <= len(txt.strip()) <= 200:
            items[str(code)] = txt.strip()
    with _rate_lock:
        lib = _load_rate_lib()
        if name not in lib and len(lib) >= 200:
            return JSONResponse({"status": "error", "message": "Library full (200 sets)."}, status_code=400)
        lib[name] = {"rates": rates, "items": items, "saved": time.strftime("%Y-%m-%d %H:%M")}
        _save_rate_lib(lib)
    return {"status": "ok", "name": name, "count": len(rates)}


@app.delete("/rates/library/{name}")
def rate_library_delete(name: str):
    if name in BUILTIN_PROFILES:
        return JSONResponse({"status": "error", "message": "Built-in profiles can't be deleted."}, status_code=400)
    with _rate_lock:
        lib = _load_rate_lib()
        if lib.pop(name, None) is None:
            return JSONResponse({"status": "error", "message": "No such rate set."}, status_code=404)
        _save_rate_lib(lib)
    return {"status": "ok"}


# ---------------- Building estimate: plans × floors + parking + foundation + allowances ----------------
BUILDINGS_DIR = RATE_LIB.parent / "buildings"


def _bld(S):
    if not S.get("building"):
        S["building"] = bld.new_building()
    return S["building"]


def _bld_reply(S, **extra):
    return dict({"status": "ok", "building": bld.summarize(_bld(S))}, **extra)


def _bad(e):
    return JSONResponse({"status": "error", "message": str(e)}, status_code=400)


@app.get("/building")
def building_get(request: Request):
    return _bld_reply(session_for(request))


@app.post("/building/settings")
def building_settings(request: Request, payload: dict = Body(...)):
    S = session_for(request)
    b = _bld(S)
    try:
        if "name" in payload:
            b["name"] = bld._name(payload["name"], b["name"])
        if "contingency_pct" in payload:
            b["contingency_pct"] = bld._num(payload["contingency_pct"], 0, 50, "contingency")
        if "gst_pct" in payload:
            b["gst_pct"] = bld._num(payload["gst_pct"], 0, 50, "GST")
    except ValueError as e:
        return _bad(e)
    return _bld_reply(S)


@app.post("/building/add")
def building_add(request: Request, payload: dict = Body(...)):
    S = session_for(request)
    kind = payload.get("kind")
    try:
        if kind == "plan":
            if not S.get("boq"):
                return _bad("Render a floor plan first, then add it.")
            part = bld.plan_part(S["boq"], payload.get("name"), payload.get("floors", 1),
                                 payload.get("flats_total"), bool(payload.get("provisional")),
                                 height=(S.get("audit") or {}).get("height_m"))
            if S.get("bytes"):                      # keep this floor's 3D model for the tower view
                MODELS_DIR.mkdir(parents=True, exist_ok=True)
                (MODELS_DIR / (part["id"] + ".glb")).write_bytes(S["bytes"])
        elif kind == "parking":
            part = bld.parking_part(payload)
        elif kind == "foundation":
            part = bld.foundation_part(payload)
        elif kind == "allowance":
            part = bld.allowance_part(payload)
        elif kind == "terrace":
            part = bld.terrace_part(payload)
        else:
            return _bad("Unknown part type.")
    except ValueError as e:
        return _bad(e)
    b = _bld(S)
    if len(b["parts"]) >= 60:
        return _bad("A building can hold 60 parts.")
    b["parts"].append(part)
    return _bld_reply(S, added=part["id"])


@app.post("/building/update")
def building_update(request: Request, payload: dict = Body(...)):
    S = session_for(request)
    try:
        bld.update_part(_bld(S), str(payload.get("id", "")), payload)
    except KeyError:
        return JSONResponse({"status": "error", "message": "No such part."}, status_code=404)
    except ValueError as e:
        return _bad(e)
    return _bld_reply(S)


MODELS_DIR = BUILDINGS_DIR / "_models"
PID_RE = re.compile(r"^[0-9a-f]{8}$")


@app.get("/building/tower")
def building_tower(request: Request):
    lay = bld.tower_layout(_bld(session_for(request)))
    for lv in lay["levels"]:
        if lv["type"] == "plan":
            lv["model"] = (MODELS_DIR / (lv["part"] + ".glb")).exists()
    return {"status": "ok", **lay}


@app.get("/building/model/{pid}.glb")
def building_model(pid: str):
    f = MODELS_DIR / (pid + ".glb")
    if not PID_RE.match(pid) or not f.exists():
        return JSONResponse({"status": "error", "message": "No 3D model stored for this part."}, status_code=404)
    return FileResponse(str(f), media_type="model/gltf-binary")


@app.delete("/building/part/{pid}")
def building_delete_part(pid: str, request: Request):
    S = session_for(request)
    b = _bld(S)
    n = len(b["parts"])
    b["parts"] = [p for p in b["parts"] if p["id"] != pid]
    if len(b["parts"]) == n:
        return JSONResponse({"status": "error", "message": "No such part."}, status_code=404)
    return _bld_reply(S)


@app.post("/building/new")
def building_new(request: Request, payload: dict = Body(default={})):
    S = session_for(request)
    S["building"] = bld.new_building(payload.get("name") or "Building")
    return _bld_reply(S)


@app.get("/building/saved")
def building_saved():
    if not BUILDINGS_DIR.exists():
        return {"names": []}
    return {"names": sorted(p.stem for p in BUILDINGS_DIR.glob("*.json"))}


@app.post("/building/save")
def building_save(request: Request, payload: dict = Body(default={})):
    S = session_for(request)
    b = _bld(S)
    name = str(payload.get("name") or b["name"]).strip()
    if not bld.SAFE_NAME.match(name):
        return _bad("Name: 1-60 letters, digits, spaces or . , ( ) & + -")
    b["name"] = name
    BUILDINGS_DIR.mkdir(parents=True, exist_ok=True)
    tmp = BUILDINGS_DIR / (name + ".tmp")
    tmp.write_text(json.dumps(b, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, BUILDINGS_DIR / (name + ".json"))
    return _bld_reply(S, saved=name)


@app.post("/building/load")
def building_load(request: Request, payload: dict = Body(...)):
    S = session_for(request)
    name = str(payload.get("name", ""))
    f = BUILDINGS_DIR / (name + ".json")
    if not bld.SAFE_NAME.match(name) or not f.exists():
        return JSONResponse({"status": "error", "message": "No such saved building."}, status_code=404)
    try:
        b = json.loads(f.read_text(encoding="utf-8"))
        assert isinstance(b, dict) and isinstance(b.get("parts"), list)
    except (OSError, ValueError, AssertionError):
        return _bad("Saved building file is damaged.")
    S["building"] = b
    return _bld_reply(S)


@app.get("/building.xlsx")
def building_xlsx(request: Request):
    b = _bld(session_for(request))
    fn = re.sub(r"[^\w .-]", "", b["name"]).strip().replace(" ", "_") or "Building"
    return Response(content=bld.to_xlsx_bytes(b), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{fn}_BOQ_Estimate.xlsx"'})


@app.get("/share.html")
def export_client_html(request: Request, wall_color: str = "#f5f1e8", floor_style: str = "oak", inline: int = 0,
                       furn_style: str = "modern"):
    S = session_for(request)
    if not S["bytes"]:
        return Response(content="Render a 3D model first.", status_code=404)
    safe_wall = wall_color if re.match(r"^#[0-9a-fA-F]{6}$", wall_color) else "#f5f1e8"
    safe_floor = floor_style if floor_style in ("oak", "tile", "marble") else "oak"
    safe_furn = furn_style if furn_style in ("modern", "minimal", "warm", "classic", "scandi") else "modern"
    esc = lambda o: json.dumps(o).replace("</", "<\\/")      # safe inside <script>
    html = (WEB / "share_template.html").read_text(encoding="utf-8")
    html = (html.replace("__IMPORTMAP__", share_importmap())
                .replace("__GLB_B64__", base64.b64encode(S["bytes"]).decode("ascii"))
                .replace("__LABELS_JSON__", esc(S.get("labels", [])))
                .replace("__INTERIORS_JSON__", esc((S.get("audit") or {}).get("interiors", [])))
                .replace("__WALL_COLOR__", safe_wall)
                .replace("__FLOOR_STYLE__", safe_floor)
                .replace("__FURN_STYLE__", safe_furn))
    headers = {} if inline else {"Content-Disposition": 'attachment; filename="client_3d_view.html"'}
    return Response(content=html, media_type="text/html", headers=headers)
