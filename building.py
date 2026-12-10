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


def plan_part(boq, name, floors, flats_total=None, provisional=False):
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
    return {
        "id": uuid.uuid4().hex[:8], "kind": "plan", "name": _name(name, title or "Floor plan"),
        "floors": floors, "status": "provisional" if provisional else "measured",
        "gross_sqm": round(float(s.get("gross_slab_sqm", 0) or 0), 2), "flats_per_floor": flats_pf,
        "flats_total": ft, "confidence": checks,
        "note": ("Provisional — " if provisional else "") + f"measured plan, {flats_pf} flats/floor" + (f", confidence {checks}" if checks else ""),
        "lines": lines,
    }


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
            "floors": 1, "levels": levels, "status": "approx", "gross_sqm": round(area, 2), "flats_total": None,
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
