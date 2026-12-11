# Arch3D Exact Studio (v2.1 + BOQ)

> **Proprietary & confidential.** Copyright © 2026 Akash Thite. All rights reserved. No use, copying or distribution without written permission — see [LICENSE](LICENSE).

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

### Use it on your phone
`start_arch3d.bat` listens on your Wi-Fi. On the computer, the studio sidebar shows the address to open on a phone on the same Wi-Fi (e.g. `http://192.168.1.20:8000`). If the phone cannot connect, allow Python through Windows Firewall for Private networks. On a phone the settings open from the ☰ button; the walkthrough uses an on-screen joystick (left) and drag-to-look. The downloaded client HTML (Share Client 3D) also works on phones, fully offline.

### Project layout
- `engine.py` — reads PDF/DXF, measures, builds the 3D model (no web code)
- `boq_industrial.py` — BOQ quantities, rates, Excel / CSV / printable report
- `interiors.py` — automatic furniture layouts
- `main.py` — web server: per-browser sessions and the API
- `web/` — studio page (`index.html`, `app.js`, `style.css`), `walk.js`, `interiors.js`, client page template, and a bundled copy of Three.js (`web/vendor`, MIT) so everything works offline
- Several people can use one server at the same time; each browser has its own model and BOQ.

## Drawing conventions the geometry engine understands
- **Walls** as filled polygons, closed polylines, **or double lines** (two parallel edges up to 400 mm apart; open door/window jambs are closed automatically).
- **Slab cut-outs** are removed only where the drawing labels them `DUCT`, `SHAFT`, `OTS`, `CUT OUT` or `VOID`. Unlabelled rooms always stay in the slab.
- **Scale** is read from the drawing's own dimension strings on Inspect (sheets plotted "fit to page" often say 1:100 but aren't). A red warning appears if the scale used disagrees by more than 3%.
- **Wall structure** is read from the legend: if every wall type is "NON STRUCTURAL" (and nothing mentions RCC / shear walls / columns), all walls are billed as AAC and RCC walls are excluded (take them from the structural drawings). Override in the sidebar, with an editable RCC thickness.
- **Openings drawn as gaps** (normal CAD practice) are detected from the façade; the % opening deductions are then not applied a second time, and the lintel strip above façade openings is added back.
- **Doors & windows** are counted from the drawing's own **Schedule of Openings** (e.g. `W4 - 1800 x 2125`) and the opening tags in the plan; the BOQ marks them "CAD Schedule". Without a schedule they fall back to allowances.
- **Shear / lift-core walls** drawn with an X inside the wall outline (often tagged SW / LW) are filled as walls and billed as RCC.
- **Shafts** drawn with a big X (solid or dashed, any layer) and labelled DUCT / SHAFT / OTS are cut from the slab exactly.
- **Open façade recesses** bridged by the slab outline are removed unless they hold a room label (balconies stay; service-slab ledges keep a 0.75 m strip).
- **Wall clean-up**: near-rectangular wall pieces become exact rectangles, jagged edges are straightened, and revision clouds / symbol line work thinner than 6 cm are removed — smoother 3D walls and true wall-face lengths.
- **Flats / floor** is auto-detected from Kitchen/Living labels (falls back to 1), or set it in the sidebar.

## Accuracy aids
- **Takeoff confidence (High / Medium / Low)** after every render — in the sidebar, at the top of the BOQ and in the printable report. Checks: scale vs dimension text, walls 6–16 % of the slab, printed room sizes vs measured floor, number of room labels read, several separate plans on one sheet, plan size, doors/windows placed, legend vs walls found.
- **Room-name abbreviations**: M.BED, MBR, BED-2, KIT, W.C., TOI, D/B, BALC, SIT-OUT, POOJA, UTIL … (single letters like D / T / K are ignored — they clash with door tags).
- **Auto layer roles**: besides the colour list, each line style is judged by what it draws — thin filled wall strips or parallel line pairs 75–350 mm apart → Wall (marked "auto"); evenly spaced stripes (stairs) and hatching are not walls.
- **DXF**: blocks (INSERT, nested, layer-0 inheritance), block attributes, ARC / CIRCLE / ELLIPSE / SPLINE, polyline bulges, old POLYLINE and solid HATCH on wall layers are read. Without a Schedule of Openings, DOOR / WIN / SLIDER blocks are counted with their real width.

## Estimation tools (BOQ tab)
- **Rate library** — save the current rate column under a name (city, project, year) and apply it to any later drawing. Saved on the PC running the studio (`data/rate_library.json`, not in git), so the office PC and phones share it. Set `ARCH3D_DATA` to keep it elsewhere.
- **Structure from RCC drawings** — type columns (count, W × D) and total beam length (W × D) per floor. Adds RCC-06 Columns and RCC-07 Beams (only the part below the slab), their steel (180 / 150 kg per m³) and formwork; the 15 % provisional beam allowance drops to 5 % (staircase only).
- **Door & window materials** — from the drawing's Schedule of Openings: shutters by type and size, door frame running metres, hardware sets, window/slider frame running metres and glass area.

## Building estimate (whole building from several plans)
Open the **Building Estimate** tab:
1. Render a plan (e.g. the typical floor), set your rates / spec set in the BOQ tab, then **Add the current plan** with the number of floors it is used on. The floor count is pre-filled from the drawing title (e.g. "2ND,3RD,4TH … 25TH FLOOR PLAN" → 14).
2. Repeat for every plan (1st floor, refuge floors …). Tick **provisional** for a stand-in while a plan is pending; per-flat items can use the true flat count.
3. **Add parking levels** (area per level, slabs, height, columns, shear-wall cross-section), **Add foundation** (footing area + concrete volume), **Add a terrace / recreational floor** (deck area, enclosed rooms, height, shear walls, parapet, LMR + OHT lump sum) and **lump-sum allowances** for parts still without drawings.
4. **Save** the building (kept on the studio PC under `data/buildings/`) and **Export Excel** — one sheet per part plus a Summary, all with live formulas.

## CAD files (DWG / DXF with many plans)
Architects often share only the **.dwg**, with every plan of the building drawn side by side in model space. The studio handles that:
- Upload the **.dwg** (or .dxf) and press *Inspect*. Every sheet titled "… PLAN" is found (sections / elevations skipped) and listed in **Plan in this CAD file**; the plan used on the most floors is selected first.
- **Scale is read from the drawing's own dimension strings** (e.g. 1 unit = 500 mm), so no calibration is needed.
- On the 2D tab, click two corners and **Use this area** to estimate only one tower of a combined drawing (e.g. Building B of a B + D recreational floor).
- DWG needs one converter on the studio PC (DXF needs none):
  - **ODA File Converter** (free, from opendesign.com) — found automatically, or set `ODA_CONVERTER` to its path; or
  - **Node.js**, then once: `cd tools && npm install` (uses libredwg-web, GPL-3.0, run as a separate program).
- **Accuracy note:** walls drawn in external reference files (xrefs) are *not* inside the .dwg. If the shear walls come from an xref, ask for the file with *xrefs bound*, or plot it to PDF — the PDF then gives the more accurate result.

## Plan types
- **Floor plan** (several flats): the normal mode; floors read from the title.
- **Single flat plan**: detected automatically (one flat, < 260 m²) and switched to *Single Flat* mode — no lift / lobby share; windows from the schedule are not halved.
- **Parking / basement / podium plan**: detected from the title; the checks tell you to add it as a parking level in the Building tab.
- Small prints (A1 sheet printed on A4 / letter): the sheet frame and title block are ignored automatically.

## Rate & spec library
Saved sets now keep **item wording** as well as rates, so a project's signed specification (tile sizes, paint system, door types …) is applied in one click. A generic sample profile (★) ships with the code. Project / client profiles live in `data/private_profiles.json` on the studio PC — they are never committed, so client specifications and rates stay private.

## 3D viewer
- **🏢 Tower view**: the whole building in 3D from the Building Estimate tab — parking / podium levels, every floor at its floor number (each plan part keeps its own 3D model when added), roof slab, 26th / terrace floors, with floor tags (Room Labels button). Use 📷 HD Capture to save it.
- **🎬 Video**: presentation MP4 of the floor or the whole tower — camera moves *Showcase* (orbit then top view), *Orbit 360°* or *Fly-up* (street level to roof), 10–30 s, 720p to 4K, optional title and second line, fades in and out. Rendered frame by frame (smooth on any computer) and encoded in the browser (Chrome / Edge).
- **📷 HD Capture**: saves the current 3D view as a PNG at Full HD, 2K, 4K, 6K or 8K (rendered in tiles, so larger than the screen), with sharper shadows while capturing. Options: transparent background, hide ground plane. Labels, interiors and sky follow the current buttons.
- **Doors & windows in 3D**: every opening tag from the schedule is matched to its wall opening (two wall ends facing each other, or a wall end and a corner face) of a fitting width; doors get an open leaf and the wall above, windows get sill wall, frame, glass and lintel, sliders full-height glass. Windows must face outside; doors need clear floor on both sides. The sidebar shows how many tags were placed.
- **Walkthrough**: click **Walkthrough** (studio and the shared client HTML). W A S D / arrow keys move, mouse looks, Shift runs, Esc exits. Eye height 1.6 m; walls block you (window sills too), doors don't. Needs a desktop browser with a mouse.


### Walkthrough extras
- **Ceiling + room lights** appear only while walking: a ceiling over every floor area, a light fitting in each labelled room and the six nearest lamps switched on as you move. Toggle with **C** / **L** on a PC, or the Ceiling / Lights buttons on a phone.
- The walk starts facing the longest open view (not the nearest wall).
- **Furniture styles**: Modern, Minimal (white), Warm wood, Classic (dark), Scandinavian — chosen next to Interiors ON/OFF; the client page opens in the same style and can switch too.
- **More doors & windows placed**: a second, looser match for drawn openings wider than the schedule size, sliders accepted onto balconies, and window / ventilator tags drawn on a solid wall are cut into that wall (test tower: 64 of 82 tags, was 41).

## Automatic interiors
Every labelled room is furnished automatically (generated from the drawing — no downloaded models), and **Interiors: ON / OFF** shows or hides it in the studio and the client page:
- Bedroom: bed (size by room width), bedside tables, wardrobe · Living: sofa, coffee table, rug, TV unit, plant · Dining: 4- or 6-seat table with chairs · Kitchen: L-counter with sink, hob, wall cabinets, fridge · Toilet: WC, basin with mirror, shower · Balcony: table, chairs, plants · Lobby: shoe cabinet · Study: desk · Utility: washing machine.
- Room outlines come from the label, the surrounding walls and the printed room size; items never block a door, tall items never stand in front of a window, and anything that would cut into a wall is dropped. Furniture blocks you in the walkthrough.
- The furniture is for visualisation only — it does not change the BOQ.

## Tests
```cmd
pip install pytest
pytest -q
```
The regression suite checks a 10 m × 8 m plan, drawn several ways, gives exactly 80.00 m² gross slab, 8.82 m² walls and façade plaster on the outer face only.

## Security & privacy
- **Access password (recommended when using the phone / Wi-Fi link):** set it before starting the studio:
  `set ARCH3D_PASSWORD=your-strong-password` then `uvicorn main:app --host 0.0.0.0 --port 8000`. Everyone opening the studio must then sign in; 5 wrong tries block that device for 5 minutes. Logins end when the studio restarts.
- **Client data stays local:** drawings, saved buildings, rate sets and `data/private_profiles.json` are in `data/` (git-ignored). Drawings (`.pdf .dwg .dxf`), exports and archives are git-ignored too — never commit client files.
- **No secrets in code:** keep passwords / keys in environment variables or a `.env` file (git-ignored).

## Third-party components
Python and JavaScript libraries keep their own licences (see `requirements.txt`, `tools/package.json`, `web/vendor` — Three.js MIT, mp4-muxer MIT). Before selling or hosting the studio commercially, check in particular **PyMuPDF (AGPL-3.0 / commercial licence from Artifex)** and **libredwg-web (GPL-3.0)**; the ODA File Converter has its own terms.
