# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""Whole-building estimate: combine rendered floor plans (each × its number of floors), parking /
basement / podium levels, the foundation and lump-sum allowances into one BOQ & cost estimate.

A building is a plain dict (JSON-safe) kept in the user's session and optionally saved to disk:
  {"name", "contingency_pct", "gst_pct", "parts": [part, ...]}
part = {"id", "kind": plan|parking|foundation|allowance, "name", "floors", "status",
        "gross_sqm" (per floor), "flats_total", "note",
        "lines": [{"code", "item", "unit", "qty", "wastage_pct", "rate", "per_flat", "prov"}]}
Line qty is PER FLOOR for plan parts and the TOTAL for the other kinds (floors = 1).
"""
import io
import re
import uuid

SQM_TO_SQFT = 10.7639

PARKING_RATES = {
    "PRK-01": 8600.0,   # RCC columns / shear walls (M50) at parking levels, per cu.m
    "PRK-02": 78000.0,  # reinforcement, per MT
    "PRK-03": 520.0,    # formwork, per sq.m
    "PRK-04": 6800.0,   # RCC parking slab M30, per cu.m
    "PRK-05": 450.0,    # trimix / concrete flooring, per sq.m
    "PRK-06": 120.0,    # coarse putty + apex paint (soffit, columns), per sq.m
    "PRK-07": 100.0,    # parking electrical + lighting + fire fighting allowance, per sq.ft
}
FOUNDATION_RATES = {
    "FND-01": 5200.0,   # PCC M15, per cu.m
    "FND-02": 7200.0,   # RCC footings / raft M35, per cu.m
    "FND-03": 78000.0,  # reinforcement, per MT
    "FND-04": 450.0,    # formwork to footing sides, per sq.m
    "FND-05": 900.0,    # shahabad box-type waterproofing below raft, per sq.m
}


def _num(v, lo=0.0, hi=1e9, name="value"):
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number")
    if not (lo <= x <= hi):
        raise ValueError(f"{name} out of range ({lo}–{hi})")
    return x


def _name(v, default):
    s = str(v or "").strip()[:80]
    return s or default


def new_building(name="Building"):
    return {"name": _name(name, "Building"), "contingency_pct": 3.0, "gst_pct": 18.0, "parts": []}


def plan_part(boq, name, floors, flats_total=None, provisional=False, height=None):
    """Snapshot of the current rendered plan's BOQ (its items at their current rates / wording)."""
    s = boq["summary"]
    floors = int(_num(floors, 1, 200, "floors"))
    lines = []
    for it in boq["items"]:
        if not it.get("active", True):
            continue
        lines.append({
            "code": it["code"], "item": it["item"], "unit": it["unit"],
            "qty": round(float(it["net_qty"]), 3), "wastage_pct": float(it.get("wastage_pct", 0)),
            "rate": float(it["rate"]), "per_flat": it["unit"] == "Flat",
            "prov": bool(it.get("is_provisional")) or bool(provisional),
            "prov_orig": bool(it.get("is_provisional")),
            "category": it.get("category", ""),
        })
    flats_pf = int(s.get("flats_per_floor") or s.get("detected_flats") or 1)
    ft = None if flats_total in (None, "", 0, "0") else int(_num(flats_total, 1, 5000, "flats"))
    title = (s.get("plan_title") or {}).get("title")
    checks = (s.get("checks") or {}).get("level")
    tl = [int(f) for f in ((s.get("plan_title") or {}).get("floors") or []) if str(f).lstrip("-").isdigit()]
    level_list = sorted(set(tl)) if len(set(tl)) == floors else None
    return {
        "id": uuid.uuid4().hex[:8], "kind": "plan", "name": _name(name, title or "Floor plan"),
        "floors": floors, "status": "provisional" if provisional else "measured",
        "gross_sqm": round(float(s.get("gross_slab_sqm", 0) or 0), 2), "flats_per_floor": flats_pf,
        "flats_total": ft, "confidence": checks,
        "height": round(float(height), 3) if height else 3.0, "level_list": level_list,
        "note": ("Provisional — " if provisional else "") + f"measured plan, {flats_pf} flats/floor" + (f", confidence {checks}" if checks else ""),
        "lines": lines,
    }

TERRACE_RATES = {
    "TRC-01": 8200.0,   # RCC shear / lift walls at this level (M40, Aluform), per cu.m
    "TRC-02": 78000.0,  # reinforcement, per MT
    "TRC-03": 520.0,    # Aluform / formwork to walls and slab, per sq.m
    "TRC-04": 6800.0,   # RCC slab M30, per cu.m
    "TRC-05": 1100.0,   # 150 mm AAC block masonry for enclosed rooms, per sq.m
    "TRC-06": 380.0,    # plaster (gypsum inside / sand-faced outside), per sq.m
    "TRC-07": 1400.0,   # vitrified flooring + skirting in enclosed rooms, per sq.m
    "TRC-08": 1100.0,   # terrace waterproofing (membrane + brickbat coba / screed), per sq.m
    "TRC-09": 900.0,    # amenity-deck finish (pavers / IPS / anti-skid tiles), per sq.m
    "TRC-10": 4500.0,   # parapet 1.2 m + MS railing, per running m
    "TRC-11": 160.0,    # paint — OBD inside, texture outside, per sq.m
    "TRC-12": 250.0,    # electrical, plumbing & fire services in enclosed rooms, per sq.ft
}


def terrace_part(p):
    """Recreational / amenity floor or terrace: mostly open deck with a few enclosed rooms.

    Inputs come from the CAD plan (slab outline, enclosed rooms, shear walls): slab_area, enclosed_area,
    enclosed_perim, height, sw_area, sw_perim, parapet_len, slab (cast a slab above? 0/1), lmr_oht (₹ lump sum)."""
    slab_area = _num(p.get("slab_area", 0), 0, 100000, "slab / deck area")
    if slab_area <= 0:
        raise ValueError("Enter the slab / deck area (m²) before adding a terrace or amenity floor.")
    enc = _num(p.get("enclosed_area", 0), 0, slab_area, "enclosed room area")
    enc_perim = _num(p.get("enclosed_perim", 0), 0, 20000, "enclosed room wall length")
    if enc and not enc_perim:
        enc_perim = 4.0 * enc ** 0.5 * 1.6          # rooms + partitions, ≈1.6 × the perimeter of one square
    h = _num(p.get("height", 3.125), 0, 12, "floor height")
    sw_area = _num(p.get("sw_area", 0), 0, 500, "shear wall cross-section")
    sw_perim = _num(p.get("sw_perim", 0), 0, 5000, "shear wall perimeter")
    parapet = _num(p.get("parapet_len", 0), 0, 5000, "parapet length") or 4.0 * slab_area ** 0.5 * 1.15
    slab = bool(p.get("slab", 1))
    thk = _num(p.get("slab_thk", 0.15), 0.0, 1.0, "slab thickness")
    lmr = _num(p.get("lmr_oht", 0), 0, 1e10, "LMR / OHT amount")
    R = dict(TERRACE_RATES, **{k: _num(v, 0, 1e7, k) for k, v in (p.get("rates") or {}).items() if k in TERRACE_RATES})
    open_area = max(slab_area - enc - sw_area, 0.0)
    wall_sqm = enc_perim * h * 0.85                       # less ≈15 % for doors / windows
    L = []
    add = lambda code, item, unit, q, prov: q > 0 and L.append({"code": code, "item": item, "unit": unit, "qty": round(q, 3),
                                                                "wastage_pct": 0.0, "rate": R[code], "per_flat": False, "prov": prov})
    sw_cum = sw_area * h
    add("TRC-01", "RCC shear / lift walls at this level (M40, Aluform)", "cu.m", sw_cum, False)
    add("TRC-02", "Reinforcement — walls @140 kg/m³" + (", slab @100 kg/m³" if slab else ""), "MT",
        sw_cum * 0.14 + (slab_area * thk * 0.10 if slab else 0), not sw_cum)
    add("TRC-03", "Aluform / formwork — walls" + (" + slab soffit" if slab else ""), "sq.m",
        sw_perim * h + (slab_area if slab else 0), not sw_cum)
    if slab:
        add("TRC-04", f"RCC slab M30, {thk:.2f} m thick", "cu.m", slab_area * thk, True)
    add("TRC-05", "150 mm AAC block masonry — enclosed rooms (less 15 % openings)", "sq.m", wall_sqm, True)
    add("TRC-06", "Plaster both faces of room walls", "sq.m", wall_sqm * 2, True)
    add("TRC-07", "Vitrified flooring + skirting — enclosed rooms", "sq.m", enc, True)
    add("TRC-08", "Terrace waterproofing (membrane + brickbat coba / screed) — open deck", "sq.m", open_area, True)
    add("TRC-09", "Amenity-deck finish (pavers / anti-skid tiles)", "sq.m", open_area, True)
    add("TRC-10", "Parapet 1.2 m high + MS railing", "rm", parapet, True)
    add("TRC-11", "Paint — OBD inside, texture outside", "sq.m", wall_sqm * 2, True)
    add("TRC-12", "Electrical, plumbing & fire services — enclosed rooms", "sq.ft", enc * SQM_TO_SQFT, True)
    if lmr:
        L.append({"code": "TRC-13", "item": "Lift machine room + overhead water tank (lump sum)", "unit": "LS", "qty": 1.0,
                  "wastage_pct": 0.0, "rate": lmr, "per_flat": False, "prov": True})
    return {"id": uuid.uuid4().hex[:8], "kind": "terrace", "name": _name(p.get("name"), "Terrace / amenity floor"),
            "floors": 1, "status": "approx", "gross_sqm": round(slab_area, 2), "flats_total": None,
            "height": round(h, 3), "enclosed_sqm": round(enc, 2),
            "note": f"Deck {slab_area:.0f} m², enclosed rooms {enc:.0f} m², open {open_area:.0f} m²"
                    + ("; shear walls measured" if sw_cum else ""),
            "lines": L}


def parking_part(p):
    """Parking / basement / podium levels: structure from areas + column/shear-wall sizes."""
    levels = int(_num(p.get("levels", 1), 1, 10, "levels"))
    area = _num(p.get("area_sqm", 0), 0, 200000, "area per level")
    slabs = int(_num(p.get("slabs", levels), 0, 10, "slabs"))
    thk = _num(p.get("slab_thk", 0.2), 0.0, 1.0, "slab thickness")
    height = _num(p.get("height_total", 3.3 * levels), 0, 60, "total height")
    cols_n = _num(p.get("cols_n", 0), 0, 1000, "columns")
    col_w, col_d = _num(p.get("col_w", 0), 0, 3, "column width"), _num(p.get("col_d", 0), 0, 3, "column depth")
    sw_area = _num(p.get("sw_area", 0), 0, 500, "shear wall cross-section")
    sw_perim = _num(p.get("sw_perim", 0), 0, 5000, "shear wall perimeter")
    R = dict(PARKING_RATES, **{k: _num(v, 0, 1e7, k) for k, v in (p.get("rates") or {}).items() if k in PARKING_RATES})
    if area <= 0 and not (cols_n and col_w and col_d) and sw_area <= 0:
        raise ValueError("Enter the area per level (m²), or the columns / shear walls, before adding parking.")
    col_cum = cols_n * col_w * col_d * height
    sw_cum = sw_area * height
    form_v = (cols_n * 2 * (col_w + col_d) + sw_perim) * height
    slab_area = area * slabs
    L = []
    add = lambda code, item, unit, q, prov: L.append({"code": code, "item": item, "unit": unit, "qty": round(q, 3),
                                                      "wastage_pct": 0.0, "rate": R[code], "per_flat": False, "prov": prov})
    if col_cum or sw_cum:
        add("PRK-01", "RCC columns & shear walls at parking levels (M50 RMC)", "cu.m", col_cum + sw_cum, False)
        add("PRK-02", "Reinforcement — columns @180 kg/m³, shear walls @140 kg/m³", "MT", col_cum * 0.18 + sw_cum * 0.14, False)
        if form_v:
            add("PRK-03", "Formwork to columns & shear walls", "sq.m", form_v, False)
    if slab_area and thk:
        add("PRK-04", f"RCC parking slabs M30 ({slabs} nos, {thk:.2f} m thick)", "cu.m", slab_area * thk, True)
        add("PRK-02", "Reinforcement in parking slabs @100 kg/m³", "MT", slab_area * thk * 0.10, True)
        add("PRK-03", "Slab soffit formwork", "sq.m", slab_area, True)
    if area:
        add("PRK-05", "Trimix / concrete flooring", "sq.m", area * levels, True)
        add("PRK-06", "Coarse putty + apex paint — soffits, columns, walls", "sq.m", slab_area + form_v, True)
        add("PRK-07", "Parking electrical, lighting & fire-fighting allowance", "sq.ft", area * levels * SQM_TO_SQFT, True)
    measured = bool(col_cum or sw_cum)
    return {"id": uuid.uuid4().hex[:8], "kind": "parking", "name": _name(p.get("name"), f"Parking levels ({levels})"),
            "floors": 1, "levels": levels, "height_total": round(height, 3), "status": "approx", "gross_sqm": round(area, 2), "flats_total": None,
            "note": ("Columns / shear walls measured; " if measured else "") + "slabs & finishes approximate (area × assumed thickness)",
            "lines": L}


def foundation_part(p):
    area = _num(p.get("footing_area", 0), 0, 100000, "footing area")
    if area <= 0:
        raise ValueError("Enter the footing / raft plan area (m²) before adding the foundation.")
    vol = p.get("concrete_cum")
    vol = _num(vol, 0, 200000, "concrete volume") if vol not in (None, "", 0, "0") else area * _num(p.get("avg_depth", 1.2), 0.2, 5, "depth")
    R = dict(FOUNDATION_RATES, **{k: _num(v, 0, 1e7, k) for k, v in (p.get("rates") or {}).items() if k in FOUNDATION_RATES})
    L = []
    add = lambda code, item, unit, q: L.append({"code": code, "item": item, "unit": unit, "qty": round(q, 3),
                                                "wastage_pct": 0.0, "rate": R[code], "per_flat": False, "prov": True})
    add("FND-01", "PCC M15 below footings, 100 mm (area +15%)", "cu.m", area * 1.15 * 0.10)
    add("FND-02", "RCC footings / raft M35", "cu.m", vol)
    add("FND-03", "Reinforcement in footings @80 kg/m³", "MT", vol * 0.08)
    add("FND-04", "Formwork to footing sides (≈0.6 m² per m³)", "sq.m", vol * 0.6)
    add("FND-05", "Waterproofing below raft / footings (box type)", "sq.m", area * 1.15)
    return {"id": uuid.uuid4().hex[:8], "kind": "foundation", "name": _name(p.get("name"), "Foundation"),
            "floors": 1, "status": "approx", "gross_sqm": None, "flats_total": None,
            "note": f"Footing area {area:.0f} m², concrete {vol:.0f} m³ (from footing layout)", "lines": L}


def allowance_part(p):
    amt = _num(p.get("amount", 0), 0, 1e11, "amount")
    if amt <= 0:
        raise ValueError("Enter the allowance amount (₹).")
    return {"id": uuid.uuid4().hex[:8], "kind": "allowance", "name": _name(p.get("name"), "Allowance"),
            "floors": 1, "status": "allowance", "gross_sqm": None, "flats_total": None,
            "note": str(p.get("note", ""))[:200] or "Lump-sum allowance (drawing pending)",
            "lines": [{"code": "ALW-01", "item": _name(p.get("name"), "Allowance"), "unit": "LS", "qty": 1.0,
                       "wastage_pct": 0.0, "rate": amt, "per_flat": False, "prov": True}]}


def line_total_qty(part, ln):
    procure = ln["qty"] * (1 + ln["wastage_pct"] / 100.0)
    if part["kind"] != "plan":
        return procure
    if ln.get("per_flat") and part.get("flats_total"):
        return part["flats_total"] * (1 + ln["wastage_pct"] / 100.0)
    return procure * part["floors"]


def summarize(b):
    cont, gst = b.get("contingency_pct", 3.0) / 100.0, b.get("gst_pct", 18.0) / 100.0
    rows, tot = [], {"direct": 0.0, "cont": 0.0, "gst": 0.0, "total": 0.0, "area_sqm": 0.0, "measured": 0.0, "other": 0.0}
    for p in b["parts"]:
        direct = sum(line_total_qty(p, ln) * ln["rate"] for ln in p["lines"])
        c = direct * cont
        g = (direct + c) * gst
        total = direct + c + g
        area = (p["gross_sqm"] or 0) * p["floors"] if p["kind"] == "plan" else 0.0
        flats = (p.get("flats_total") or (p.get("flats_per_floor", 0) * p["floors"])) if p["kind"] == "plan" else 0
        rows.append({"id": p["id"], "kind": p["kind"], "name": p["name"], "floors": p["floors"], "levels": p.get("levels"),
                     "status": p["status"], "gross_sqm": p["gross_sqm"], "area_sqm": round(area, 2),
                     "flats": flats, "direct": round(direct), "contingency": round(c), "gst": round(g), "total": round(total),
                     "note": p.get("note", "")})
        tot["direct"] += direct; tot["cont"] += c; tot["gst"] += g; tot["total"] += total; tot["area_sqm"] += area
        tot["measured" if p["status"] == "measured" else "other"] += total
    tot = {k: round(v, 2) for k, v in tot.items()}
    tot["area_sqft"] = round(tot["area_sqm"] * SQM_TO_SQFT)
    tot["flats"] = sum(r["flats"] for r in rows)
    tot["cost_per_sqft"] = round(tot["total"] / tot["area_sqft"]) if tot["area_sqft"] else None
    tot["measured_pct"] = round(100 * tot["measured"] / tot["total"]) if tot["total"] else 0
    return {"name": b["name"], "contingency_pct": b["contingency_pct"], "gst_pct": b["gst_pct"], "parts": rows, "totals": tot}


def update_part(b, pid, p):
    for part in b["parts"]:
        if part["id"] != pid:
            continue
        if "name" in p:
            part["name"] = _name(p["name"], part["name"])
        if "floors" in p and part["kind"] == "plan":
            part["floors"] = int(_num(p["floors"], 1, 200, "floors"))
        if "flats_total" in p and part["kind"] == "plan":
            v = p["flats_total"]
            part["flats_total"] = None if v in (None, "", 0, "0") else int(_num(v, 1, 5000, "flats"))
        if "provisional" in p and part["kind"] == "plan":
            part["status"] = "provisional" if p["provisional"] else "measured"
            for ln in part["lines"]:
                ln["prov"] = bool(p["provisional"]) or ln.get("prov_orig", ln["prov"])
        return part
    raise KeyError(pid)


SAFE_NAME = re.compile(r"^[\w .,()&+-]{1,60}$")


# ---------------- Excel export (live formulas) ----------------
def to_xlsx_bytes(b):
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

    wb = Workbook()
    A = lambda **k: Font(name="Arial", size=k.pop("size", 10), **k)
    HEAD, BOLD, BLUE, GREEN = A(bold=True, color="FFFFFF"), A(bold=True), A(color="0000FF"), A(color="008000")
    HF, PROV, SUBF = PatternFill("solid", fgColor="1F3864"), PatternFill("solid", fgColor="FCE4D6"), PatternFill("solid", fgColor="D9E1F2")
    th = Side(style="thin", color="BFBFBF")
    BOX = Border(left=th, right=th, top=th, bottom=th)
    INR, QTY, PCT = "₹#,##0;(₹#,##0);-", "#,##0.00;(#,##0.00);-", "0.0%"

    def header(ws, r, cols, widths):
        for i, (h, w) in enumerate(zip(cols, widths), 1):
            c = ws.cell(r, i, h)
            c.font, c.fill, c.border = HEAD, HF, BOX
            c.alignment = Alignment(wrap_text=True, vertical="center")
            ws.column_dimensions[c.column_letter].width = w

    S = wb.active
    S.title = "Summary"
    S["A1"] = f"{b['name']} — Building BOQ & Cost Estimate"
    S["A1"].font = A(bold=True, size=14)
    S["A2"] = "Blue cells are inputs (floors, rates, %). Orange rows are provisional / approximate. Amounts in INR."
    S["A2"].font = A(italic=True, color="595959")
    S["A3"], S["B3"] = "Contingency %", b["contingency_pct"] / 100.0
    S["A4"], S["B4"] = "GST %", b["gst_pct"] / 100.0
    for c in ("B3", "B4"):
        S[c].font, S[c].number_format = BLUE, PCT
    header(S, 6, ["Part", "Type", "Floors / levels", "Gross area / floor (m²)", "Total area (sq.ft)", "Direct cost (₹)",
                  "Contingency (₹)", "GST (₹)", "Total incl. GST (₹)", "Status / note"], [46, 11, 10, 14, 15, 17, 15, 15, 18, 60])
    used = set()
    r0 = 7
    for i, p in enumerate(b["parts"]):
        base = re.sub(r"[\[\]\*\?/\\:']", "", p["name"])[:26].strip() or p["kind"]
        nm, k = base, 2
        while nm.lower() in used:
            nm, k = f"{base[:23]} {k}", k + 1
        used.add(nm.lower())
        ws = wb.create_sheet(nm)
        ws["A1"] = p["name"]
        ws["A1"].font = A(bold=True, size=13)
        ws["A2"] = p.get("note", "")
        ws["A2"].font = A(italic=True, color="C00000" if p["status"] != "measured" else "595959")
        ws["A3"] = "Floors:" if p["kind"] == "plan" else "Quantities are totals for this part."
        if p["kind"] == "plan":
            ws["B3"] = f"=Summary!$C${r0 + i}"
            ws["B3"].font = GREEN
            ws["C3"] = "Flats (total, for per-flat items):"
            ws["D3"] = p.get("flats_total") or p.get("flats_per_floor", 1) * p["floors"]
            ws["D3"].font = BLUE
        header(ws, 5, ["Code", "Item", "Unit", "Qty / floor" if p["kind"] == "plan" else "Qty", "Wastage %",
                       "Procure qty", "Total qty", "Rate (₹)", "Amount (₹)"], [9, 66, 8, 13, 10, 13, 14, 12, 16])
        r = 6
        for ln in p["lines"]:
            ws.cell(r, 1, ln["code"]); ws.cell(r, 2, ln["item"]); ws.cell(r, 3, ln["unit"])
            ws.cell(r, 4, ln["qty"]).number_format = QTY
            ws.cell(r, 5, ln["wastage_pct"] / 100.0).number_format = PCT
            ws.cell(r, 6, f"=D{r}*(1+E{r})").number_format = QTY
            if p["kind"] != "plan":
                f = f"=F{r}"
            elif ln.get("per_flat"):
                f = f"=$D$3*(1+E{r})"
            else:
                f = f"=F{r}*$B$3"
            ws.cell(r, 7, f).number_format = QTY
            rc = ws.cell(r, 8, ln["rate"])
            rc.font, rc.number_format = BLUE, INR
            ws.cell(r, 9, f"=G{r}*H{r}").number_format = INR
            for cc in range(1, 10):
                ws.cell(r, cc).border = BOX
                if ln.get("prov"):
                    ws.cell(r, cc).fill = PROV
            r += 1
        ws.cell(r, 8, "Direct cost").font = BOLD
        dc = ws.cell(r, 9, f"=SUM(I6:I{r - 1})" if r > 6 else 0)
        dc.font, dc.number_format = BOLD, INR
        ws.freeze_panes = "A6"
        q = f"'{nm}'!$I${r}"
        sr = r0 + i
        S.cell(sr, 1, p["name"]); S.cell(sr, 2, p["kind"])
        fl = S.cell(sr, 3, p["floors"] if p["kind"] == "plan" else (p.get("levels") or 1))
        fl.font = BLUE
        if p["kind"] == "plan" and p.get("gross_sqm"):
            S.cell(sr, 4, p["gross_sqm"]).number_format = "#,##0.00"
            S.cell(sr, 5, f"=C{sr}*D{sr}*{SQM_TO_SQFT}").number_format = "#,##0"
        d = S.cell(sr, 6, f"={q}")
        d.font, d.number_format = GREEN, INR
        S.cell(sr, 7, f"=F{sr}*$B$3").number_format = INR
        S.cell(sr, 8, f"=(F{sr}+G{sr})*$B$4").number_format = INR
        S.cell(sr, 9, f"=F{sr}+G{sr}+H{sr}").number_format = INR
        S.cell(sr, 10, f"{p['status'].upper()} — {p.get('note', '')}")
        for cc in range(1, 11):
            S.cell(sr, cc).border = BOX
            if p["status"] != "measured":
                S.cell(sr, cc).fill = PROV
    tr = r0 + len(b["parts"])
    S.cell(tr, 1, "TOTAL").font = BOLD
    for col in "EFGHI":
        c = S[f"{col}{tr}"]
        c.value = f"=SUM({col}{r0}:{col}{tr - 1})" if b["parts"] else 0
        c.font, c.number_format = BOLD, ("#,##0" if col == "E" else INR)
    for cc in range(1, 11):
        S.cell(tr, cc).fill, S.cell(tr, cc).border = SUBF, BOX
    S.cell(tr + 1, 1, "Cost per sq.ft of measured floor area (₹)")
    c = S.cell(tr + 1, 9, f"=IF(E{tr}>0,I{tr}/E{tr},0)")
    c.number_format = "₹#,##0"
    S.freeze_panes = "A7"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def tower_layout(b):
    """Vertical stacking of the building's parts for the 3D tower view (bottom to top).

    Parking / basement / podium levels first, then the floor plans in floor-number order (a plan whose
    title lists its floors takes those numbers; the others fill the remaining numbers in the order they
    were added), then terrace / amenity floors. Foundation and allowances are not drawn."""
    out, y = [], 0.0
    for p in b.get("parts", []):
        if p.get("kind") == "parking":
            n = int(p.get("levels") or 1)
            h = float(p.get("height_total") or 3.3 * n) / max(n, 1)
            for i in range(n):
                out.append({"type": "parking", "part": p["id"], "name": p["name"], "label": f"{p['name']} — level {i + 1}",
                            "y": round(y, 3), "height": round(h, 3), "area": p.get("gross_sqm", 0)})
                y += h
    plans = [p for p in b.get("parts", []) if p.get("kind") == "plan"]
    total = sum(int(p.get("floors") or 1) for p in plans)
    slot = {}
    for p in plans:
        for f in p.get("level_list") or []:
            if 1 <= f <= max(total, f) and f not in slot:
                slot[f] = p
    free = (f for f in range(1, total * 2 + 2) if f not in slot)
    for p in plans:
        need = int(p.get("floors") or 1) - sum(1 for v in slot.values() if v is p)
        for _ in range(max(need, 0)):
            slot[next(free)] = p
    for f in sorted(slot):
        p = slot[f]
        h = float(p.get("height") or 3.0)
        out.append({"type": "plan", "part": p["id"], "name": p["name"], "label": f"Floor {f} — {p['name']}",
                    "floor": f, "y": round(y, 3), "height": round(h, 3)})
        y += h
    for p in b.get("parts", []):
        if p.get("kind") == "terrace":
            h = float(p.get("height") or 3.0)
            out.append({"type": "terrace", "part": p["id"], "name": p["name"], "label": p["name"], "y": round(y, 3),
                        "height": round(h, 3), "area": p.get("gross_sqm", 0), "enclosed": p.get("enclosed_sqm", 0)})
            y += h
    return {"levels": out, "height": round(y, 3), "plans": len(plans)}
