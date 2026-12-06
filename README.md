# Arch3D Exact Studio (v1.9)

Deterministic vector PDF-to-3D architectural studio. Converts CAD-exported vector floor plans into exact-scale 3D models (`.glb`) with room dimension labels and a 3D tape measure—using computational geometry instead of AI approximation.

## Stack
- **Backend:** Python, FastAPI, Uvicorn
- **Vector & Geometry:** PyMuPDF (`fitz`), Shapely, Trimesh, Earcut
- **Frontend & 3D:** HTML5 Canvas (2D Scale Calibrator), Three.js (`OrbitControls`, `GLTFLoader`, `Raycaster`)

## Quick Start
```cmd
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
uvicorn main:app --reload
