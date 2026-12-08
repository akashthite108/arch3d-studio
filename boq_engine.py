import csv
import io
import re
from typing import Dict, List, Any
from shapely.geometry import Polygon, MultiPolygon
from shapely.ops import unary_union


SQM_TO_SQFT = 10.7639104


def _safe_union(polys: List[Any]):
    valid = [p.buffer(0) for p in polys if p is not None and not p.is_empty]
    return unary_union(valid) if valid else Polygon()


def _split_rcc_vs_masonry(walls_union, rcc_min_thick: float = 0.175):
    """
    Separates thick structural/RCC walls & columns (>= 175mm) from
    thin AAC/brick partitions (< 175mm) using morphological opening.
    """
    if walls_union is None or walls_union.is_empty:
        return Polygon(), Polygon()
    half_t = rcc_min_thick / 2.0
    rcc_core = walls_union.buffer(-half_t, join_style=2)
    if rcc_core.is_empty:
        return Polygon(), walls_union
    rcc_geom = rcc_core.buffer(half_t + 0.005, join_style=2).intersection(walls_union)
    masonry_geom = walls_union.difference(rcc_geom)
    return rcc_geom, masonry_geom


def _parse_label_areas(room_labels: List[Dict[str, Any]]) -> float:
    """
    Cross-checks printed CAD room dimensions (e.g., '3125x3700' in mm or '3.12x3.70' in m)
    to audit geometric scale accuracy.
    """
    total_sqm = 0.0
    pat = re.compile(r"(\d{3,4}(?:\.\d+)?)\s*[xX×]\s*(\d{3,4}(?:\.\d+)?)")
    for lbl in room_labels or []:
        text = str(lbl.get("text", "") or lbl.get("name", ""))
        m = pat.search(text)
        if m:
            a, b = float(m.group(1)), float(m.group(2))
            if a > 50 and b > 50:  # millimeters -> meters
                a, b = a / 1000.0, b / 1000.0
            total_sqm += a * b
    return round(total_sqm, 2)


def compute_boq(
    walls_union,
    solid_footprint,
    toilet_floors: List[Any] = None,
    sitout_floors: List[Any] = None,
    wash_floors: List[Any] = None,
    room_labels: List[Dict[str, Any]] = None,
    floor_height: float = 3.00,
    slab_thickness: float = 0.15,
    dado_height: float = 2.10,
    ext_opening_pct: float = 18.0,
    int_opening_pct: float = 12.0,
    rcc_min_thick: float = 0.175,
) -> Dict[str, Any]:
    """
    Computes an IS-1200 aligned Bill of Quantities from extracted 2D CAD Shapely geometry.
    All input geometries must be in meters.
    """
    toilet_floors = toilet_floors or []
    sitout_floors = sitout_floors or []
    wash_floors = wash_floors or []
    room_labels = room_labels or []

    clear_height = max(floor_height - slab_thickness, 2.10)
    ext_factor = max(0.0, 1.0 - (ext_opening_pct / 100.0))
    int_factor = max(0.0, 1.0 - (int_opening_pct / 100.0))

    # 1. Footprint & Flooring Breakdown
    gross_slab_sqm = solid_footprint.area if solid_footprint and not solid_footprint.is_empty else 0.0
    walls_in_slab = walls_union.intersection(solid_footprint) if (walls_union and not walls_union.is_empty) else Polygon()
    wall_footprint_sqm = walls_in_slab.area
    net_floor_geom = solid_footprint.difference(walls_union) if (solid_footprint and not solid_footprint.is_empty) else Polygon()
    net_carpet_sqm = net_floor_geom.area

    toilet_u = _safe_union(toilet_floors).intersection(net_floor_geom)
    sitout_u = _safe_union(sitout_floors).intersection(net_floor_geom)
    wash_u = _safe_union(wash_floors).intersection(net_floor_geom)

    toilet_sqm = toilet_u.area
    sitout_sqm = sitout_u.area
    wash_sqm = wash_u.area
    wet_total_sqm = toilet_sqm + sitout_sqm + wash_sqm
    main_vitrified_sqm = max(0.0, net_carpet_sqm - wet_total_sqm)

    # 2. Structural RCC vs. AAC Partition Masonry
    rcc_geom, masonry_geom = _split_rcc_vs_masonry(walls_in_slab, rcc_min_thick=rcc_min_thick)
    rcc_footprint_sqm = rcc_geom.area
    masonry_footprint_sqm = masonry_geom.area

    # RCC volume (full floor-to-floor height, adjusted slightly for openings on shear walls)
    rcc_wall_cum = rcc_footprint_sqm * floor_height * ext_factor
    rcc_slab_cum = gross_slab_sqm * slab_thickness

    # Masonry: estimate average partition thickness to derive wall face sq.m & block volume
    masonry_perim = masonry_geom.length
    masonry_centerline_m = masonry_perim / 2.0
    masonry_area_sqm = masonry_centerline_m * clear_height * int_factor
    masonry_vol_cum = masonry_footprint_sqm * clear_height * int_factor

    # 3. External vs. Internal Wall Faces
    total_wall_face_m = walls_in_slab.length
    ext_boundary_band = solid_footprint.boundary.buffer(0.25)
    ext_wall_face_m = walls_in_slab.boundary.intersection(ext_boundary_band).length
    int_wall_face_m = max(0.0, total_wall_face_m - ext_wall_face_m)

    # 4. Wet Area Dado, Waterproofing & Skirting
    toilet_perim_m = toilet_u.length if not toilet_u.is_empty else 0.0
    toilet_dado_sqm = max(0.0, toilet_perim_m * dado_height * 0.88)  # ~12% deduction for toilet door

    wet_perim_m = (toilet_u.length if not toilet_u.is_empty else 0.0) + (wash_u.length if not wash_u.is_empty else 0.0)
    waterproofing_sqm = wet_total_sqm + (wet_perim_m * 0.30)  # 300mm vertical turn-up

    skirting_rmt = max(0.0, (int_wall_face_m - toilet_perim_m) * int_factor)

    # 5. Plaster & Painting
    int_plaster_sqm = max(0.0, (int_wall_face_m * clear_height * int_factor) - toilet_dado_sqm)
    ext_plaster_sqm = ext_wall_face_m * floor_height * ext_factor
    ceiling_paint_sqm = net_carpet_sqm

    # 6. Audit Cross-Check against CAD Text Dimensions
    parsed_text_sqm = _parse_label_areas(room_labels)

    items = [
        # Structure
        {"category": "Structure (RCC)", "item": "RCC Floor Slab Concrete", "unit": "cu.m", "net_qty": round(rcc_slab_cum, 2), "wastage_pct": 3.0, "procure_qty": round(rcc_slab_cum * 1.03, 2)},
        {"category": "Structure (RCC)", "item": f"RCC Shear Walls & Columns (>= {int(rcc_min_thick*1000)}mm)", "unit": "cu.m", "net_qty": round(rcc_wall_cum, 2), "wastage_pct": 3.0, "procure_qty": round(rcc_wall_cum * 1.03, 2)},
        # Masonry
        {"category": "Masonry", "item": f"AAC Blockwork Partitions (< {int(rcc_min_thick*1000)}mm)", "unit": "sq.m", "net_qty": round(masonry_area_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(masonry_area_sqm * 1.05, 2)},
        {"category": "Masonry", "item": "AAC Blockwork Volume", "unit": "cu.m", "net_qty": round(masonry_vol_cum, 2), "wastage_pct": 5.0, "procure_qty": round(masonry_vol_cum * 1.05, 2)},
        # Flooring
        {"category": "Flooring", "item": "Main Vitrified Tile Flooring (Living/Bed/Kitchen/Lobby)", "unit": "sq.m", "net_qty": round(main_vitrified_sqm, 2), "wastage_pct": 7.0, "procure_qty": round(main_vitrified_sqm * 1.07, 2)},
        {"category": "Flooring", "item": "Anti-Skid Toilet Flooring", "unit": "sq.m", "net_qty": round(toilet_sqm, 2), "wastage_pct": 8.0, "procure_qty": round(toilet_sqm * 1.08, 2)},
        {"category": "Flooring", "item": "Balcony / Sitout Anti-Skid Flooring", "unit": "sq.m", "net_qty": round(sitout_sqm, 2), "wastage_pct": 7.0, "procure_qty": round(sitout_sqm * 1.07, 2)},
        {"category": "Flooring", "item": "Dry Balcony / Wash Area Flooring", "unit": "sq.m", "net_qty": round(wash_sqm, 2), "wastage_pct": 8.0, "procure_qty": round(wash_sqm * 1.08, 2)},
        {"category": "Flooring", "item": f"Toilet Wall Dado Tiling (up to {dado_height:.1f}m)", "unit": "sq.m", "net_qty": round(toilet_dado_sqm, 2), "wastage_pct": 10.0, "procure_qty": round(toilet_dado_sqm * 1.10, 2)},
        {"category": "Flooring", "item": "Vitrified Tile Skirting (100mm)", "unit": "RMT", "net_qty": round(skirting_rmt, 2), "wastage_pct": 7.0, "procure_qty": round(skirting_rmt * 1.07, 2)},
        # Waterproofing
        {"category": "Waterproofing", "item": "Wet Area Waterproofing (Floor + 300mm Turn-up)", "unit": "sq.m", "net_qty": round(waterproofing_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(waterproofing_sqm * 1.05, 2)},
        # Plaster & Painting
        {"category": "Finishes", "item": "Internal Gypsum / Plaster (Net of Dado & Openings)", "unit": "sq.m", "net_qty": round(int_plaster_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(int_plaster_sqm * 1.05, 2)},
        {"category": "Finishes", "item": "Internal Wall Putty & Emulsion Paint", "unit": "sq.m", "net_qty": round(int_plaster_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(int_plaster_sqm * 1.05, 2)},
        {"category": "Finishes", "item": "Ceiling Putty & OBD Paint", "unit": "sq.m", "net_qty": round(ceiling_paint_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(ceiling_paint_sqm * 1.05, 2)},
        {"category": "Finishes", "item": "External Sand-Faced Plaster & Weathercoat Paint", "unit": "sq.m", "net_qty": round(ext_plaster_sqm, 2), "wastage_pct": 5.0, "procure_qty": round(ext_plaster_sqm * 1.05, 2)},
    ]

    return {
        "summary": {
            "gross_slab_sqm": round(gross_slab_sqm, 2),
            "gross_slab_sqft": round(gross_slab_sqm * SQM_TO_SQFT, 1),
            "net_carpet_sqm": round(net_carpet_sqm, 2),
            "net_carpet_sqft": round(net_carpet_sqm * SQM_TO_SQFT, 1),
            "wall_footprint_sqm": round(wall_footprint_sqm, 2),
            "parsed_cad_text_sqm": parsed_text_sqm,
            "assumptions": {
                "floor_height_m": floor_height,
                "slab_thickness_m": slab_thickness,
                "clear_height_m": round(clear_height, 2),
                "ext_opening_deduction_pct": ext_opening_pct,
                "int_opening_deduction_pct": int_opening_pct,
            },
        },
        "items": items,
    }


def boq_to_csv_bytes(boq_data: Dict[str, Any]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    s = boq_data["summary"]
    writer.writerow(["ARCH3D STUDIO - AUTOMATED BOQ ESTIMATION REPORT"])
    writer.writerow(["Gross Slab Area (sq.m)", s["gross_slab_sqm"], "Gross Slab Area (sq.ft)", s["gross_slab_sqft"]])
    writer.writerow(["Net Clear Floor Area (sq.m)", s["net_carpet_sqm"], "Net Clear Floor Area (sq.ft)", s["net_carpet_sqft"]])
    writer.writerow(["Wall Footprint Area (sq.m)", s["wall_footprint_sqm"], "CAD Text Audit Area (sq.m)", s["parsed_cad_text_sqm"]])
    writer.writerow([])
    writer.writerow(["Category", "BOQ Line Item", "Unit", "Net Measured Qty", "Wastage %", "Procurement Qty"])
    for row in boq_data["items"]:
        writer.writerow([
            row["category"],
            row["item"],
            row["unit"],
            row["net_qty"],
            row["wastage_pct"],
            row["procure_qty"],
        ])
    return buf.getvalue().encode("utf-8-sig")