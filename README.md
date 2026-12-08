# Arch3D Exact Studio (v2.1 + BOQ)

Deterministic vector PDF/DXF-to-3D architectural studio. Converts CAD-exported vector floor plans into exact-scale 3D models (`.glb`) with room dimension labels, a 3D tape measure, and an IS-1200 aligned Bill of Quantities with cost estimate (Excel / CSV / printable report) — using computational geometry instead of AI approximation.

## Stack
- **Backend:** Python, FastAPI, Uvicorn
- **Vector & Geometry:** PyMuPDF (`fitz`), ezdxf, Shapely, Trimesh, Earcut
- **BOQ export:** openpyxl
- **Frontend & 3D:** HTML5 Canvas (2D Scale Calibrator), Three.js (`OrbitControls`, `GLTFLoader`, `Raycaster`)

## Quick Start
```cmd
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
```
Or double-click `start_arch3d.bat`. Open http://127.0.0.1:8000.

## Drawing conventions the geometry engine understands
- **Walls** as filled polygons, closed polylines, **or double lines** (two parallel edges up to 400 mm apart; open door/window jambs are closed automatically).
- **Slab cut-outs** are removed only where the drawing labels them `DUCT`, `SHAFT`, `OTS`, `CUT OUT` or `VOID`. Unlabelled rooms always stay in the slab.
- **Flats / floor** is auto-detected from Kitchen/Living labels (falls back to 1), or set it in the sidebar.

## Tests
```cmd
pip install pytest
pytest -q
```
The regression suite checks a 10 m × 8 m plan, drawn several ways, gives exactly 80.00 m² gross slab, 8.82 m² walls and façade plaster on the outer face only.
