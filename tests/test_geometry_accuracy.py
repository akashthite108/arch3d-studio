# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""Regression tests: a 10.000 m x 8.000 m plan with 230 mm external walls and a
115 mm partition must give exact slab, wall and façade quantities, however it is drafted.

Run:  pip install pytest  &&  pytest -q
"""
import os
import sys

import math

import ezdxf
import pymupdf
import pytest
from shapely.ops import unary_union

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import main  # noqa: E402

GROSS = 80.00          # 10 x 8
WALLS = 8.82           # 2*10*0.23 + 2*7.54*0.23 + 0.115*(3.27+3.27)
EXT_PLASTER = 88.56    # 36 m perimeter x 3.0 m x (1 - 18% openings)


def _dxf_bytes(build, tmp_path):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 4
    build(doc.modelspace())
    p = tmp_path / "plan.dxf"
    doc.saveas(p)
    return p.read_bytes()


def _filled_rects(msp):
    def r(x1, y1, x2, y2):
        msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
    r(0, 0, 10000, 230); r(0, 7770, 10000, 8000); r(0, 230, 230, 7770); r(9770, 230, 10000, 7770)
    r(5000, 230, 5115, 3500); r(5000, 4500, 5115, 7770)


def _double_lines(msp):
    L = lambda a, b: msp.add_line(a, b, dxfattribs={"layer": "WALLS"})
    for x0, y0, x1, y1 in [(0, 0, 10000, 8000), (230, 230, 9770, 7770)]:
        L((x0, y0), (x1, y0)); L((x1, y0), (x1, y1)); L((x1, y1), (x0, y1)); L((x0, y1), (x0, y0))
    for x in (5000, 5115):
        L((x, 230), (x, 3500)); L((x, 4500), (x, 7770))
    L((5000, 3500), (5115, 3500)); L((5000, 4500), (5115, 4500))


def _boq(res):
    _, audit, _, boq = res
    items = {i["code"]: i["net_qty"] for i in boq["items"]}
    return audit, boq["summary"], items


@pytest.mark.parametrize("builder", [_filled_rects, _double_lines], ids=["filled_polylines", "double_lines"])
def test_dxf_exact_quantities(builder, tmp_path):
    audit, s, items = _boq(main.parse_dxf_to_3d(_dxf_bytes(builder, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert (audit["width_m"], audit["depth_m"]) == (10.0, 8.0)
    assert s["gross_slab_sqm"] == pytest.approx(GROSS, abs=0.05)          # unlabelled rooms are NOT cut out
    assert s["wall_footprint_sqm"] == pytest.approx(WALLS, abs=0.05)      # double-line walls are solid
    assert s["net_carpet_sqm"] == pytest.approx(GROSS - WALLS, abs=0.1)
    assert items["FIN-04"] == pytest.approx(EXT_PLASTER, abs=0.5)         # outer face only, not both faces
    assert s["flats_per_floor"] == 1                                       # no labels -> 1 flat, not 4


def test_labelled_duct_is_cut_from_slab(tmp_path):
    def build(msp):
        _filled_rects(msp)
        for x1, y1, x2, y2 in [(8000, 6000, 8830, 6115), (8000, 6715, 8830, 6830), (8000, 6115, 8115, 6715), (8715, 6115, 8830, 6715)]:
            msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
        msp.add_text("DUCT", dxfattribs={"insert": (8415, 6415), "height": 100})
    _, s, _ = _boq(main.parse_dxf_to_3d(_dxf_bytes(build, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert s["gross_slab_sqm"] == pytest.approx(GROSS - 0.36, abs=0.05)


def test_pdf_plan_taller_than_75pct_of_page_is_kept():
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)       # A3 landscape, plan at 1:50 fills 76% of height
    k = 72 / 25.4 / 50 * 1000
    sh = pg.new_shape()
    for x0, y0, x1, y1 in [(0, 0, 10, .23), (0, 7.77, 10, 8), (0, .23, .23, 7.77), (9.77, .23, 10, 7.77), (5, .23, 5.115, 3.5), (5, 4.5, 5.115, 7.77)]:
        sh.draw_rect(pymupdf.Rect(100 + x0 * k, 60 + y0 * k, 100 + x1 * k, 60 + y1 * k))
    sh.finish(color=None, fill=(0, 0.44, 0.58))
    sh.commit()
    layer = main.inspect_pdf(doc.tobytes())["layers"][0]["layer"]
    audit, s, _ = _boq(main.parse_pdf_to_3d(doc.tobytes(), 3.0, 50, 0, 0.04, 0.045, 1.5, layer, "", "", ""))
    assert (audit["width_m"], audit["depth_m"]) == (10.0, 8.0)
    assert s["gross_slab_sqm"] == pytest.approx(GROSS, abs=0.05)


def _a1_sheet_with_frame(x_symbol=False, separate_frame=True):
    """A1 sheet (1:100) whose frame stops above a bottom title strip: 97% wide, 82% tall,
    drawn in the SAME stroke style as the double-line walls (worst case)."""
    W, H = 2384, 1684
    doc = pymupdf.open()
    pg = doc.new_page(width=W, height=H)
    k = 72 / 25.4 / 100 * 1000          # pt per metre at 1:100
    if separate_frame:
        fr = pg.new_shape()
        fr.draw_rect(pymupdf.Rect(W * 0.015, H * 0.02, W * 0.985, H * 0.84))
        fr.finish(color=(0, 0, 0), width=0.5)
        fr.commit()
    sh = pg.new_shape()
    if not separate_frame:   # frame merged into the same path as the walls
        sh.draw_rect(pymupdf.Rect(W * 0.015, H * 0.02, W * 0.985, H * 0.84))
    ox, oy = 700, 400
    P = lambda x, y: (ox + x * k, oy + (8 - y) * k)
    segs = [((0, 0), (10, 0)), ((10, 0), (10, 8)), ((10, 8), (0, 8)), ((0, 8), (0, 0)),
            ((.23, .23), (9.77, .23)), ((9.77, .23), (9.77, 7.77)), ((9.77, 7.77), (.23, 7.77)), ((.23, 7.77), (.23, .23)),
            ((5, .23), (5, 3.5)), ((5.115, .23), (5.115, 3.5)), ((5, 4.5), (5, 7.77)), ((5.115, 4.5), (5.115, 7.77)),
            ((5, 3.5), (5.115, 3.5)), ((5, 4.5), (5.115, 4.5))]
    if x_symbol:   # X drawn across the 1 m partition opening (opening / beam symbol)
        segs += [((5, 3.5), (5.115, 4.5)), ((5.115, 3.5), (5, 4.5))]
    for a, b in segs:
        sh.draw_line(P(*a), P(*b))
    sh.finish(color=(0, 0, 0), width=0.5)
    sh.commit()
    return doc.tobytes()


@pytest.mark.parametrize("x_symbol,separate_frame", [(False, True), (False, False)],
                         ids=["frame_own_path", "frame_merged_into_wall_path"])
def test_pdf_sheet_frame_in_wall_style_is_ignored(x_symbol, separate_frame):
    b = _a1_sheet_with_frame(x_symbol, separate_frame)
    layer = main.inspect_pdf(b)["layers"][0]["layer"]
    audit, s, items = _boq(main.parse_pdf_to_3d(b, 3.0, 100, 0, 0.04, 0.045, 1.5, layer, "", "", ""))
    assert (audit["width_m"], audit["depth_m"]) == (10.0, 8.0)       # frame not taken as a wall
    assert s["gross_slab_sqm"] == pytest.approx(GROSS, abs=0.05)
    assert s["wall_footprint_sqm"] == pytest.approx(WALLS, abs=0.05)  # X symbol adds no wall
    assert items["FIN-04"] == pytest.approx(EXT_PLASTER, abs=0.5)


# ---------------- structural walls, façade openings, materials ----------------

def test_legend_wrapped_non_structural_is_detected():
    text = ("LEGEND:-\n100MM THK. PARAPET NON\n200MM THK. NON STRUCTURAL WALLS\nSTRUCTURAL WALLS\n"
            "150MM THK. NON STRUCTURAL WALLS\n* FOR STRUCTURAL DETAILS REFER R.C.C. CONSULTANT'S DRAWING")
    assert main.detect_wall_structure(text)[0] == "none"
    assert main.detect_wall_structure("230MM THK. STRUCTURAL WALLS\n115MM NON STRUCTURAL WALLS")[0] == "thickness"
    assert main.detect_wall_structure("200MM RCC SHEAR WALL\n100MM NON STRUCTURAL WALLS")[0] == "thickness"
    assert main.detect_wall_structure("LIVING ROOM\nKITCHEN")[0] == "thickness"


def test_non_structural_mode_bills_all_walls_as_masonry(tmp_path):
    b = _dxf_bytes(_filled_rects, tmp_path)
    _, s_t, it_t = _boq(main.parse_dxf_to_3d(b, 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", "", wall_structure="thickness"))
    _, s_n, it_n = _boq(main.parse_dxf_to_3d(b, 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", "", wall_structure="none"))
    assert it_t["RCC-02"] > 0 and it_n["RCC-02"] == 0
    assert it_n["MSN-01"] > it_t["MSN-01"]
    assert s_n["wall_structure"] == "none"
    # RCC walls use clear height (slab depth is in RCC-01) and no window deduction
    rcc_area = s_t["rcc_wall_footprint_sqm"]
    assert it_t["RCC-02"] == pytest.approx(rcc_area * (3.0 - 0.15), abs=0.05)


def test_continuous_facade_keeps_opening_allowance_but_gap_facade_does_not(tmp_path):
    # Continuous outer walls (no openings drawn) -> the 18% assumption still applies.
    _, s, items = _boq(main.parse_dxf_to_3d(_dxf_bytes(_filled_rects, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert s["openings_as_gaps"] is False and items["FIN-04"] == pytest.approx(EXT_PLASTER, abs=0.5)

    # Same plan with 2 window gaps of 2 m (top and bottom walls) -> openings already excluded.
    def gaps(msp):
        r = lambda x1, y1, x2, y2: msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
        r(0, 0, 4000, 230); r(6000, 0, 10000, 230); r(0, 7770, 4000, 8000); r(6000, 7770, 10000, 8000)
        r(0, 230, 230, 7770); r(9770, 230, 10000, 7770)
        r(5000, 230, 5115, 3500); r(5000, 4500, 5115, 7770)
    _, s2, it2 = _boq(main.parse_dxf_to_3d(_dxf_bytes(gaps, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert s2["openings_as_gaps"] is True
    solid_face = 36.0 - 2 * 2.0                       # 32 m of external wall face
    expected = solid_face * 3.0 + 4.0 * (3.0 - 2.10)  # + lintel/slab-edge strip over the 4 m of openings
    assert it2["FIN-04"] == pytest.approx(expected, abs=1.0)


def test_material_takeoff_follows_mode(tmp_path):
    _, _, _, boq = main.parse_dxf_to_3d(_dxf_bytes(_filled_rects, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", "")
    mats = lambda: {m["material"]: m["qty_1_flr"] for m in boq["materials"]}
    before = mats()["Exterior Weathercoat Paint (2 Coats)"]
    main.recalculate_boq_totals(boq, single_unit=True)   # single flat: façade halved
    after = mats()["Exterior Weathercoat Paint (2 Coats)"]
    assert after < before


def test_x_marked_wall_becomes_rcc_wall():
    """An X spanning a thin wall rectangle is the RCC shear / lift-core wall mark (e.g. 'B-SW17')."""
    def run(xs):
        b = _a1_sheet_with_frame(x_symbol=xs)
        layer = main.inspect_pdf(b)["layers"][0]["layer"]
        return _boq(main.parse_pdf_to_3d(b, 3.0, 100, 0, 0.04, 0.045, 1.5, layer, "", "", ""))
    a0, s0, _ = run(False)
    a1, s1, _ = run(True)
    assert a1["rcc_marked_walls"] == 1
    assert s1["wall_footprint_sqm"] == pytest.approx(WALLS + 0.115 * 1.0, abs=0.03)       # X filled as wall
    assert s1["rcc_wall_footprint_sqm"] - s0["rcc_wall_footprint_sqm"] == pytest.approx(0.115, abs=0.02)
    assert s1["gross_slab_sqm"] == pytest.approx(GROSS, abs=0.05)


# ---------------- openings schedule, recesses, shafts, smooth walls ----------------

def test_opening_schedule_and_tags():
    W = [(900, 100, 960, 110, "D"), (965, 100, 970, 110, "-"), (975, 100, 1000, 110, "1200"), (1005, 100, 1010, 110, "x"), (1015, 100, 1040, 110, "2425"),
         (900, 120, 920, 130, "W4"), (925, 120, 930, 130, "-"), (935, 120, 960, 130, "1800"), (965, 120, 970, 130, "x"), (975, 120, 1000, 130, "2125")]
    W += [(100 + i * 30, 400, 110 + i * 30, 410, "D") for i in range(3)] + [(100, 500 + i * 20, 115, 510 + i * 20, "W4") for i in range(5)]
    o = main.parse_openings(W)
    assert o["D"]["count"] == 3 and o["D"]["kind"] == "door" and o["D"]["w"] == 1.2
    assert o["W4"]["count"] == 5 and o["W4"]["kind"] == "window" and o["W4"]["h"] == 2.125


def test_open_facade_recess_is_not_slab(tmp_path):
    """12 x 10 m block with a 4 m wide x 3 m deep open recess in the left façade."""
    def build(msp):
        r = lambda x1, y1, x2, y2: msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
        r(0, 0, 12000, 230); r(0, 9770, 12000, 10000); r(11770, 230, 12000, 9770)      # bottom, top, right
        r(0, 230, 230, 3000); r(0, 7000, 230, 9770)                                       # left wall, open 3..7 m
        r(230, 2770, 3000, 3000); r(230, 7000, 3000, 7230); r(2770, 3000, 3000, 7000)     # recess walls (3 m deep)
    audit, s, _ = _boq(main.parse_dxf_to_3d(_dxf_bytes(build, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert audit["recess_removed_sqm"] > 10.0
    assert s["gross_slab_sqm"] == pytest.approx(120.0 - 4.0 * 2.77, abs=1.5)


def test_dashed_x_duct_is_cut_from_slab():
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    k = 72 / 25.4 / 100 * 1000
    P = lambda x, y: (150 + x * k, 60 + (16 - y) * k)
    sh = pg.new_shape()
    for x0, y0, x1, y1 in [(0, 0, 16, .23), (0, 15.77, 16, 16), (0, .23, .23, 15.77), (15.77, .23, 16, 15.77),
                           (5, 5, 9, 5.2), (5, 8.8, 9, 9), (5, 5.2, 5.2, 8.8), (8.8, 5.2, 9, 8.8)]:     # outer walls + duct walls
        a, b = P(x0, y1), P(x1, y0)
        sh.draw_rect(pymupdf.Rect(a[0], a[1], b[0], b[1]))
    sh.finish(color=None, fill=(0, 0.44, 0.58)); sh.commit()
    dx = pg.new_shape()
    for (xa, ya), (xb, yb) in [((5.2, 5.2), (8.8, 8.8)), ((5.2, 8.8), (8.8, 5.2))]:            # dashed X
        n = 40
        for i in range(n):
            t0, t1 = i / n, (i + 0.6) / n
            dx.draw_line(P(xa + (xb - xa) * t0, ya + (yb - ya) * t0), P(xa + (xb - xa) * t1, ya + (yb - ya) * t1))
    dx.finish(color=(0.5, 0.5, 0.5), width=0.4); dx.commit()
    pg.insert_text(P(6.6, 7.2), "DUCT", fontsize=6)
    b = doc.tobytes()
    layer = [l["layer"] for l in main.inspect_pdf(b)["layers"] if l["layer"].startswith("FILL")][0]
    audit, s, _ = _boq(main.parse_pdf_to_3d(b, 3.0, 100, 0, 0.04, 0.045, 1.5, layer, "", "", ""))
    assert audit["void_cut_sqm"] == pytest.approx(3.6 * 3.6, abs=0.6)
    assert s["gross_slab_sqm"] == pytest.approx(256.0 - 3.6 * 3.6, abs=1.0)


def test_regularize_walls_squares_jagged_rectangle_and_drops_cloud():
    from shapely.geometry import Polygon, Point
    jag = Polygon([(0, 0)] + [(x / 10, 0.2 + (0.01 if i % 2 else -0.01)) for i, x in enumerate(range(0, 41))] + [(4, 0)])
    cloud = unary_union([Point(10 + 0.3 * math.cos(a), 0.3 * math.sin(a)).buffer(0.12).exterior.buffer(0.01) for a in [i * 0.5 for i in range(13)]])
    out = main.extract_polys(main.regularize_walls(unary_union([jag, cloud])))
    assert len(out) == 1
    assert len(out[0].exterior.coords) == 5        # exact rectangle


def test_schedule_openings_are_placed_in_their_wall_gaps(tmp_path):
    """10 x 8 m flat: a 1.8 m window gap in the bottom wall (tag W1) and a 0.9 m door gap in the
    partition (tag D1), plus a schedule. Both must be placed in 3D in the right gap."""
    def build(msp):
        r = lambda x1, y1, x2, y2: msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
        r(0, 0, 2000, 230); r(3800, 0, 10000, 230)                     # bottom wall, window gap x = 2.0..3.8
        r(0, 7770, 10000, 8000); r(0, 230, 230, 7770); r(9770, 230, 10000, 7770)
        r(5000, 230, 5115, 3500); r(5000, 4400, 5115, 7770)             # partition, door gap y = 3.5..4.4
        t = lambda s, x, y: msp.add_text(s, dxfattribs={"insert": (x, y), "height": 150})
        t("W1", 2800, -400); t("D1", 5300, 3900)
        t("W1 - 1800 x 1200", 20000, 1000); t("D1 - 900 x 2100", 20000, 600)   # schedule (outside the plan)
    _, audit, _, boq = main.parse_dxf_to_3d(_dxf_bytes(build, tmp_path), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", "")
    assert audit["openings_tagged"] == 2
    assert audit["openings_placed_3d"] == 2
    sched = boq["summary"]["openings_schedule"]
    assert sched["W1"]["kind"] == "window" and sched["D1"]["kind"] == "door"


def test_find_wall_gaps_against_a_corner():
    """Door next to a corner: one side is a wall end, the other a perpendicular wall face."""
    from shapely.geometry import box as sbox
    walls = unary_union([sbox(0, 0, 0.15, 5), sbox(0, 5, 6, 5.15), sbox(1.05, 2.0, 4.0, 2.15)])   # gap 0.15..1.05 at y~2
    gaps = main.find_wall_gaps(walls)
    assert any(abs(g["w"] - 0.9) < 0.03 for g in gaps)


def test_auto_interiors_furnish_rooms_without_touching_walls(tmp_path):
    """Two rooms: a bedroom (3.0 x 3.6) and a toilet (1.5 x 2.4), with labels + printed sizes."""
    from shapely.geometry import box as sbox
    from shapely.affinity import rotate
    def build(msp):
        r = lambda x1, y1, x2, y2: msp.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "WALLS"})
        r(0, 0, 5000, 150); r(0, 3750, 5000, 3900); r(0, 150, 150, 3750); r(4850, 150, 5000, 3750)
        r(3150, 150, 3300, 2600); r(3150, 3500, 3300, 3750)           # partition with a 0.9 m door gap
        t = lambda s, x, y: msp.add_text(s, dxfattribs={"insert": (x, y), "height": 120})
        t("BEDROOM", 1300, 2000); t("3000X3600", 1300, 1800); t("TOILET", 3800, 2000); t("1550X2400", 3800, 1800)
    b = _dxf_bytes(build, tmp_path)
    _, audit, labels, _ = main.parse_dxf_to_3d(b, 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", "")
    kinds = [i["kind"] for i in audit["interiors"]]
    assert "bed" in kinds and "wardrobe" in kinds
    assert "wc" in kinds and "basin" in kinds
    # no item may cut into a wall (rebuild walls from the file, in label-centred coords)
    import ezdxf
    doc = ezdxf.readfile(str(tmp_path / "plan.dxf"))
    walls = unary_union([sbox(*[v / 1000 for v in (min(p[0] for p in e.get_points()), min(p[1] for p in e.get_points()),
                                                   max(p[0] for p in e.get_points()), max(p[1] for p in e.get_points()))])
                         for e in doc.modelspace().query("LWPOLYLINE")])
    cx = (walls.bounds[0] + walls.bounds[2]) / 2; cy = (walls.bounds[1] + walls.bounds[3]) / 2
    for it in audit["interiors"]:
        if it["kind"] == "rug":
            continue
        fp = rotate(sbox(-it["w"] / 2, -it["d"] / 2, it["w"] / 2, it["d"] / 2), it["rot"], origin=(0, 0), use_radians=True)
        from shapely.affinity import translate
        fp = translate(fp, it["x"] + cx, it["y"] + cy)
        assert walls.intersection(fp).area < 0.01, it


# ---------------- phase 2: names, confidence, layer roles, DXF blocks / arcs / hatch ----------------

@pytest.mark.parametrize("text,name", [("M.BED", "Master Bedroom"), ("BED-2", "Bedroom"), ("W.C.", "Toilet"), ("TOI-1", "Toilet"),
                                       ("D/B", "Dry Balcony"), ("KIT.", "Kitchen"), ("SIT-OUT", "Sitout"), ("POOJA", "Puja"),
                                       ("D", None), ("T", None), ("FIRE LIFT 1", None), ("DUCT", None)])
def test_room_name_abbreviations(text, name):
    assert main.canonical_room_name(text) == name


def test_quality_checks_grade_wrong_scale_low():
    good = main.quality_checks({"detected_scale_1_to": 66.43, "scale_warning": "", "width_m": 37.7, "depth_m": 23.6},
                               {"summary": {"gross_slab_sqm": 767, "net_carpet_sqm": 682, "wall_footprint_sqm": 85,
                                            "parsed_cad_text_sqm": 452, "dims_matched": 60, "dims_total": 76}})
    bad = main.quality_checks({"detected_scale_1_to": 66.43, "scale_warning": "Dimension text says 1:66.43, but 1:100 was used",
                               "width_m": 56.9, "depth_m": 35.5},
                              {"summary": {"gross_slab_sqm": 1700, "net_carpet_sqm": 1535, "wall_footprint_sqm": 165,
                                           "parsed_cad_text_sqm": 452, "dims_matched": 60, "dims_total": 76}})
    assert good["level"] == "High"
    assert bad["level"] == "Low"


def test_layer_role_suggestions_from_geometry():
    doc = pymupdf.open()
    pg = doc.new_page(width=842, height=595)
    k = 72 / 25.4 / 100 * 1000
    P = lambda x, y: (100 + x * k, 60 + (12 - y) * k)
    def lines(segs, color):
        sh = pg.new_shape()
        for a, b in segs:
            sh.draw_line(P(*a), P(*b))
        sh.finish(color=color, width=0.5); sh.commit()
    # double-line walls (unknown colour): 230 mm walls, 22 wall runs
    walls = []
    for i in range(11):
        y = i * 1.0
        walls += [((0, y), (6, y)), ((0, y + 0.23), (6, y + 0.23))]
    lines(walls, (0.07, 0.2, 0.34))
    # stair treads: 15 evenly spaced lines 0.28 m apart
    lines([((8, j * 0.28), (9.2, j * 0.28)) for j in range(25)], (0.87, 0.43, 0.43))
    # hatching: short 45-degree strokes
    lines([((10 + j * 0.1, 0), (10.3 + j * 0.1, 0.3)) for j in range(40)], (0.5, 0.5, 0.5))
    sug = main.suggest_layer_roles(pg, main.PT_TO_METERS * 100)
    roles = sorted(v[0] for v in sug.values())
    assert roles == ["hatch", "pattern", "wall"]       # walls, stair treads, hatching each recognised


def test_dxf_blocks_arcs_and_hatch_walls(tmp_path):
    """Walls inside a block (layer 0 inherits WALLS), a curved wall drawn as two ARCs, a solid-hatched
    wall, and door blocks counted without a schedule."""
    doc = ezdxf.new("R2018"); doc.header["$INSUNITS"] = 4
    blk = doc.blocks.new("WALLSET")
    for x1, y1, x2, y2 in [(0, 0, 10000, 230), (0, 7770, 10000, 8000), (0, 230, 230, 7770)]:
        blk.add_lwpolyline([(x1, y1), (x2, y1), (x2, y2), (x1, y2)], close=True, dxfattribs={"layer": "0"})
    msp = doc.modelspace()
    msp.add_blockref("WALLSET", (0, 0), dxfattribs={"layer": "WALLS"})
    h = msp.add_hatch(dxfattribs={"layer": "WALLS"})                  # right wall as a solid hatch
    h.paths.add_polyline_path([(9770, 230), (10000, 230), (10000, 7770), (9770, 7770)], is_closed=True)
    msp.add_arc((5000, 4000), radius=1500, start_angle=0, end_angle=180, dxfattribs={"layer": "WALLS"})   # curved wall faces
    msp.add_arc((5000, 4000), radius=1615, start_angle=0, end_angle=180, dxfattribs={"layer": "WALLS"})
    door = doc.blocks.new("DOOR-900")
    door.add_line((0, 0), (900, 0)); door.add_arc((0, 0), 900, 0, 90)
    msp.add_blockref("DOOR-900", (3000, 230)); msp.add_blockref("DOOR-900", (6000, 230))
    p = tmp_path / "blocks.dxf"; doc.saveas(p)
    audit, s, _ = _boq(main.parse_dxf_to_3d(p.read_bytes(), 3.0, 0.04, 0.045, 1.5, "DXF | WALLS", "", "", ""))
    assert (audit["width_m"], audit["depth_m"]) == (10.0, 8.0)                   # block walls + hatch wall found
    assert s["gross_slab_sqm"] == pytest.approx(80.0, abs=0.3)
    assert audit["doors_detected"] == 2                                          # DOOR-900 blocks counted


# ---------------- Phase 3: estimation ----------------
def _simple_boq(openings=None):
    from shapely.geometry import box
    from boq_industrial import compute_industrial_boq
    outer = box(0, 0, 10, 8)
    walls = outer.difference(box(0.23, 0.23, 9.77, 7.77))
    return compute_industrial_boq(walls, outer, floor_height=3.0, slab_thickness=0.15, openings=openings)


def test_structural_columns_and_beams_are_added():
    from boq_industrial import recalculate_boq_totals
    boq = _simple_boq()
    by0 = {it["code"]: dict(it) for it in boq["items"]}
    total0 = boq["summary"]["financials"]["direct_cost_1_flr"]
    recalculate_boq_totals(boq, structural={"cols_n": 10, "col_w": 0.23, "col_d": 0.6,
                                            "beam_len": 40, "beam_w": 0.23, "beam_d": 0.45})
    by = {it["code"]: it for it in boq["items"]}
    clear = boq["summary"]["assumptions"]["clear_height_m"]
    assert by["RCC-06"]["net_qty"] == pytest.approx(10 * 0.23 * 0.6 * clear, abs=0.01)
    assert by["RCC-07"]["net_qty"] == pytest.approx(40 * 0.23 * 0.30, abs=0.01)     # only below the slab
    steel_add = by["RCC-06"]["net_qty"] * 0.18 + by["RCC-07"]["net_qty"] * 0.15
    assert by["RCC-03"]["net_qty"] == pytest.approx(by0["RCC-03"]["net_qty"] + steel_add, abs=0.01)
    assert by["RCC-04"]["net_qty"] > by0["RCC-04"]["net_qty"]
    assert by["RCC-05"]["net_qty"] == pytest.approx(by0["RCC-05"]["net_qty"] / 3, abs=0.01)
    assert any("RMC" in m["material"] and m["qty_1_flr"] > 0 for m in boq["materials"])
    # clearing the input restores the original estimate
    recalculate_boq_totals(boq, structural={})
    assert boq["summary"]["financials"]["direct_cost_1_flr"] == pytest.approx(total0, abs=1)
    with pytest.raises(ValueError):
        recalculate_boq_totals(boq, structural={"cols_n": -1})


def test_door_and_window_material_takeoff():
    ops = {"D1": {"w": 0.9, "h": 2.1, "count": 6, "kind": "door"},
           "D2": {"w": 0.75, "h": 2.1, "count": 4, "kind": "door"},
           "W1": {"w": 1.5, "h": 1.2, "count": 5, "kind": "window"},
           "SL1": {"w": 2.4, "h": 2.1, "count": 2, "kind": "slider"}}
    mats = {m["material"]: m["qty_1_flr"] for m in _simple_boq(ops)["materials"]}
    assert mats["Flush door shutter D1 (900×2100 mm)"] == 6
    assert mats["WPC / FRP toilet door shutter D2 (750×2100 mm)"] == 4
    assert mats["Door hardware sets (hinges, lock / latch, stopper)"] == 10
    assert mats["Door frames (2 jambs + head)"] == pytest.approx((6 * 5.1 + 4 * 4.95) * 1.05, abs=0.01)
    glass = (5 * 1.8 + 2 * 5.04) * 0.88 * 1.05
    assert mats["Glass (toughened / clear, net of frames)"] == pytest.approx(glass, abs=0.01)
    assert mats["Window hardware sets (handles, rollers / hinges)"] == 7


def test_rate_library_roundtrip(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "RATE_LIB", tmp_path / "lib.json")
    c = TestClient(main.app)
    assert [s for s in c.get("/rates/library").json()["sets"] if not s.get("builtin")] == []
    r = c.post("/rates/library", json={"name": "Pune 2026", "rates": {"RCC-01": 7000, "MSN-01": "6100", "bad": 5, "FIN-01": -3}})
    assert r.json() == {"status": "ok", "name": "Pune 2026", "count": 2}
    assert c.get("/rates/library/Pune 2026").json()["rates"] == {"RCC-01": 7000.0, "MSN-01": 6100.0}
    assert c.post("/rates/library", json={"name": "../x<script>", "rates": {"RCC-01": 1}}).status_code == 400
    assert c.delete("/rates/library/Pune 2026").json()["status"] == "ok"
    assert c.get("/rates/library/Pune 2026").status_code == 404


# ---------------- Phase 4: 3D extras ----------------
def test_window_tag_on_a_solid_wall_is_cut_into_it():
    from shapely.geometry import box
    from engine import place_openings_3d
    outer = box(0, 0, 6, 5)
    walls = outer.difference(box(0.2, 0.2, 5.8, 4.8))
    ops = {"W1": {"w": 1.5, "h": 1.2, "count": 1, "kind": "window", "tags_m": [(3.0, 0.1)]},
           "D1": {"w": 0.9, "h": 2.1, "count": 1, "kind": "door", "tags_m": [(0.1, 2.5)]}}
    out = place_openings_3d(walls, ops, 3.0, outer)
    assert out["placed"] == 1 and out["cut_placed"] == 1          # window cut; doors are never cut
    cut = out["cuts"][0]
    minx, miny, maxx, maxy = cut.bounds
    assert maxx - minx == pytest.approx(1.5, abs=0.01) and maxy - miny == pytest.approx(0.21, abs=0.02)
    assert cut.centroid.x == pytest.approx(3.0, abs=0.05) and cut.centroid.y == pytest.approx(0.1, abs=0.02)
    assert out["glass"] and out["frames"]
    # a tag far from any wall is not placed
    ops2 = {"W1": {"w": 1.5, "h": 1.2, "count": 1, "kind": "window", "tags_m": [(3.0, 2.5)]}}
    assert place_openings_3d(walls, ops2, 3.0, outer)["placed"] == 0


# ---------------- Building estimate, plan titles, frames, spec profiles ----------------
@pytest.mark.parametrize("text,count,level", [
    ("2ND,3RD,4TH,5TH,8TH,9TH,12TH,13TH,16TH,17TH,20TH,21TH,24TH,25TH. FLOOR FLOOR PLAN", 14, None),
    ("2ND TO 12TH FLOOR PLAN", 11, None),
    ("1ST & 2ND FLR. PLAN", 2, None),
    ("BASEMENT 1 FLOOR PLAN", 0, "parking"),
    ("PODIUM FLOOR PLAN", 0, "parking"),
    ("TYPICAL FLOOR PLAN", 0, "typical"),
])
def test_plan_title_floors(text, count, level):
    from engine import read_plan_title
    r = read_plan_title("SOME NOTES 1500X3550 " + text + " 1700 BEDROOM")
    assert r["count"] == count and r["level"] == level


def test_sheet_frame_on_portrait_page_is_ignored():
    """An A1 sheet printed on a portrait page: its frame spans the page width only, and the
    title-block divider runs frame edge to frame edge. Neither may become a wall."""
    import pymupdf
    from engine import find_sheet_frame, is_frame_junk
    doc = pymupdf.open(); pg = doc.new_page(width=612, height=792)
    pg.draw_rect(pymupdf.Rect(0, 213, 612, 579), color=(0, 0, 0), width=0.72)
    pg.draw_line((548, 213), (548, 579), color=(0, 0, 0), width=0.72)
    pg.draw_rect(pymupdf.Rect(100, 300, 300, 400), color=(0, 0, 0), width=0.72)      # a room
    pg.draw_line((560, 300), (600, 300), color=(1, 0, 0), width=0.72)                 # title-block line
    pg = doc.load_page(0) if False else pg
    dr = pg.get_drawings()
    fr = find_sheet_frame(pg, dr)
    assert fr is not None and abs(fr[1] - 548) < 1
    junk = [is_frame_junk(d, fr) for d in dr]
    rooms = [d for d, j in zip(dr, junk) if not j]
    assert len(rooms) == 1 and abs(rooms[0]["rect"].width - 200) < 1


def _bq():
    from shapely.geometry import box
    from boq_industrial import compute_industrial_boq
    outer = box(0, 0, 10, 8)
    return compute_industrial_boq(outer.difference(box(0.23, 0.23, 9.77, 7.77)), outer, floor_height=3.0, slab_thickness=0.15)


def test_building_combines_parts_and_exports_formulas():
    import io, building as bld
    from openpyxl import load_workbook
    b = bld.new_building("Test Tower")
    boq = _bq()
    one = boq["summary"]["financials"]["direct_cost_1_flr"]
    b["parts"].append(bld.plan_part(boq, "Typical", 10))
    b["parts"].append(bld.plan_part(boq, "Refuge (prov)", 2, flats_total=1, provisional=True))
    b["parts"].append(bld.parking_part({"levels": 2, "area_sqm": 1000, "slabs": 2, "slab_thk": 0.2, "height_total": 6.6,
                                        "cols_n": 10, "col_w": 0.45, "col_d": 0.9}))
    b["parts"].append(bld.foundation_part({"footing_area": 500, "concrete_cum": 600}))
    b["parts"].append(bld.allowance_part({"name": "Terrace", "amount": 1000000}))
    s = bld.summarize(b)
    rows = {r["name"]: r for r in s["parts"]}
    assert rows["Typical"]["direct"] == pytest.approx(one * 10, rel=0.002)
    assert rows["Refuge (prov)"]["status"] == "provisional" and rows["Refuge (prov)"]["direct"] < one * 2
    prk = b["parts"][2]
    col = next(l for l in prk["lines"] if l["code"] == "PRK-01")
    assert col["qty"] == pytest.approx(10 * 0.45 * 0.9 * 6.6, abs=0.01)
    assert rows["Terrace"]["direct"] == 1000000
    assert s["totals"]["total"] == pytest.approx(s["totals"]["direct"] * 1.03 * 1.18, rel=1e-6)
    assert 0 < s["totals"]["measured_pct"] < 100
    wb = load_workbook(io.BytesIO(bld.to_xlsx_bytes(b)))
    assert wb.sheetnames[0] == "Summary" and len(wb.sheetnames) == 6
    assert str(wb["Summary"]["F7"].value).startswith("='Typical'!")
    bld.update_part(b, b["parts"][0]["id"], {"floors": 12})
    assert bld.summarize(b)["parts"][0]["floors"] == 12
    with pytest.raises(ValueError):
        bld.parking_part({"levels": 99})
    for bad in (lambda: bld.parking_part({"levels": 1}), lambda: bld.foundation_part({}), lambda: bld.allowance_part({"name": "x"})):
        with pytest.raises(ValueError):
            bad()          # empty forms are refused instead of adding a ₹0 part


def test_building_api_and_spec_profiles(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "RATE_LIB", tmp_path / "lib.json")
    monkeypatch.setattr(main, "BUILDINGS_DIR", tmp_path / "buildings")
    c = TestClient(main.app)
    assert c.post("/building/add", json={"kind": "plan", "floors": 3}).status_code == 400   # nothing rendered yet
    main.session_for.__globals__["_sessions"].clear()
    r = c.get("/building"); assert r.json()["building"]["parts"] == []
    sid = next(iter(main._sessions))
    main._sessions[sid]["boq"] = _bq()
    d = c.post("/building/add", json={"kind": "plan", "name": "Typ", "floors": 5}).json()
    assert d["status"] == "ok" and d["building"]["parts"][0]["floors"] == 5
    d = c.post("/building/add", json={"kind": "parking", "levels": 1, "area_sqm": 800}).json()
    assert len(d["building"]["parts"]) == 2
    assert c.post("/building/save", json={"name": "My Tower"}).json()["saved"] == "My Tower"
    assert c.post("/building/new", json={}).json()["building"]["parts"] == []
    assert len(c.post("/building/load", json={"name": "My Tower"}).json()["building"]["parts"]) == 2
    assert c.get("/building.xlsx").headers["content-type"].startswith("application/vnd.openxml")
    assert c.post("/building/save", json={"name": "../x"}).status_code == 400
    # built-in spec profile: listed, readable, not deletable; item wording applied by recalc
    sets = c.get("/rates/library").json()["sets"]
    bi_name = next(s["name"] for s in sets if s.get("builtin"))
    prof = c.get("/rates/library/" + bi_name).json()
    assert prof["items"]["FLR-02"].startswith("Toilet Flooring")
    assert c.delete("/rates/library/" + bi_name).status_code == 400
    from boq_industrial import recalculate_boq_totals
    bq = _bq(); recalculate_boq_totals(bq, rates_override=prof["rates"], item_names=prof["items"])
    it = next(i for i in bq["items"] if i["code"] == "FIN-04")
    assert it["item"] == prof["items"]["FIN-04"] and it["rate"] == 650


def test_material_list_follows_spec_wording():
    from boq_industrial import recalculate_boq_totals, BUILTIN_PROFILES
    b = _bq()
    b["summary"]["openings_schedule"] = {"D3": {"w": 0.75, "h": 2.1, "count": 2, "kind": "door"}}
    recalculate_boq_totals(b)
    mats = " | ".join(m["material"] for m in b["materials"])
    assert "300×300" in mats and "Emulsion" in mats and "WPC" in mats            # software defaults
    P = next(iter(BUILTIN_PROFILES.values()))
    recalculate_boq_totals(b, rates_override=P["rates"], item_names=P["items"])
    mats = " | ".join(m["material"] for m in b["materials"])
    assert "Toilet Floor Tiles 600×1200" in mats and "Wall Dado Tiles 600×1200" in mats
    assert "OBD Acrylic" in mats and "Texture Finish" in mats and "Laminated flush toilet door" in mats
    assert "300×300" not in mats and "Emulsion" not in mats and "WPC" not in mats


# ---------------- CAD files with several sheets (architect's DWG → DXF) ----------------
def _two_sheet_dxf():
    """Two sheets in model space at 1 unit = 500 mm: a 10 m × 8 m typical floor and a parking plan."""
    doc = ezdxf.new("R2018")
    msp = doc.modelspace()
    for ox, title in ((0, "2ND,3RD,4TH,5TH FLOOR PLAN"), (100, "BASEMENT 1 FLOOR PLAN")):
        msp.add_lwpolyline([(ox, 0), (ox + 60, 0), (ox + 60, 42), (ox, 42)], close=True, dxfattribs={"layer": "FRAME"})
        msp.add_text(title, height=0.8, dxfattribs={"layer": "TXT", "insert": (ox + 20, 3)})
        x0, y0 = ox + 15, 15                                   # 20 × 16 units = 10 m × 8 m
        for a, b in (((0, 0), (20, 0)), ((20, 0), (20, 16)), ((20, 16), (0, 16)), ((0, 16), (0, 0))):
            msp.add_line((x0 + a[0], y0 + a[1]), (x0 + b[0], y0 + b[1]), dxfattribs={"layer": "WALL"})
        for k in range(6):                                     # 6 dimension strings: 10 m, 8 m … (≥5 needed)
            L = 20 - 2 * k
            d = msp.add_linear_dim(base=(x0, y0 - 2 - k), p1=(x0, y0), p2=(x0 + L, y0), dxfattribs={"layer": "DIM"})
            d.dimension.dxf.text = str(L * 500)
            d.render()
    import io as _io
    s = _io.StringIO(); doc.write(s)
    return s.getvalue().encode("utf-8")


def test_cad_finds_each_plan_and_its_scale():
    import cad
    doc = cad.read_doc(_two_sheet_dxf())
    plans = cad.find_plans(doc)
    titles = [p["title"] for p in plans]
    assert any("2ND" in t for t in titles) and any("BASEMENT" in t for t in titles)
    typ = next(p for p in plans if "2ND" in p["title"])
    assert typ["plan_title"]["count"] == 4
    assert typ["mm_per_unit"] == pytest.approx(500, rel=0.02)
    dxf, n = cad.crop_to_dxf(doc, typ["bbox"], typ["mm_per_unit"], typ.get("plan_bbox"))
    out = ezdxf.read(__import__("io").StringIO(dxf.decode("utf-8")))
    xs = [v for e in out.modelspace().query("LINE[layer=='WALL']") for v in (e.dxf.start.x, e.dxf.end.x)]
    assert max(xs) - min(xs) == pytest.approx(10000, rel=0.01)          # 10 m, in mm, only this sheet's walls
    assert len(out.modelspace().query("LINE[layer=='WALL']")) == 4


def test_cad_api_picks_plan_and_crop():
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    d = c.post("/inspect", files={"file": ("tower.dxf", _two_sheet_dxf())}).json()
    assert d["status"] == "ok"
    info = d["info"]
    assert len(info["plans"]) == 2
    first = next(p for p in info["plans"] if p["id"] == info["plan_id"])
    assert "2ND" in first["title"]                                    # default: the plan used on most floors
    other = next(p for p in info["plans"] if p["id"] != info["plan_id"])
    d2 = c.post("/cad/select", json={"plan_id": other["id"]}).json()
    assert d2["status"] == "ok" and d2["info"]["plan_title"]["level"] == "parking"
    bad = c.post("/cad/select", json={"region": [5, 5, 1, 1]})
    assert bad.status_code == 400
    r = c.post("/convert", files={"file": ("tower.dxf", _two_sheet_dxf())}, data={"selected_walls": "DXF | WALL"})
    assert r.json()["status"] == "ok"


def test_dwg_without_converter_gives_clear_message(monkeypatch):
    import cad
    monkeypatch.setattr(cad, "_oda_converter", lambda: None)
    monkeypatch.setattr(cad.shutil, "which", lambda *_: None)
    with pytest.raises(ValueError) as e:
        cad.dwg_to_dxf(b"AC1032" + b"\0" * 100)
    assert "ODA" in str(e.value) or "DXF" in str(e.value)


def test_terrace_amenity_part():
    import building as bld
    with pytest.raises(ValueError):
        bld.terrace_part({"slab_area": 0})
    p = bld.terrace_part({"slab_area": 767, "enclosed_area": 226, "height": 4.5, "sw_area": 22, "sw_perim": 160,
                          "lmr_oht": 2500000})
    q = {ln["code"]: ln["qty"] for ln in p["lines"]}
    assert q["TRC-01"] == pytest.approx(99.0)                 # 22 m² × 4.5 m
    assert q["TRC-08"] == pytest.approx(767 - 226 - 22)       # open deck waterproofed
    assert q["TRC-13"] == 1.0
    no_slab = bld.terrace_part({"slab_area": 767, "slab": 0})
    assert "TRC-04" not in {ln["code"] for ln in no_slab["lines"]}
    b = bld.new_building("T"); b["parts"].append(p)
    assert bld.summarize(b)["totals"]["direct"] > 0
    assert bld.to_xlsx_bytes(b)[:2] == b"PK"


def test_steel_grade_follows_spec():
    from boq_industrial import recalculate_boq_totals, BUILTIN_PROFILES, _steel_grade
    assert _steel_grade("TMT Fe415 / Fe-500") == "Fe415/Fe500" and _steel_grade("") == "Fe500D"
    b = _bq()
    P = next(iter(BUILTIN_PROFILES.values()))
    recalculate_boq_totals(b, rates_override=P["rates"], item_names=P["items"])
    mats = " | ".join(m["material"] for m in b["materials"])
    assert "Fe500/Fe415" in mats and "Fe500D" not in mats
    scope = " ".join(b["summary"]["scope"]["inclusions"])
    assert "Fe500D" not in scope


def test_cad_scale_fallback_and_override():
    """A plan with no dimension strings borrows the scale of the other plans; the user can override it."""
    from fastapi.testclient import TestClient
    doc = ezdxf.read(__import__("io").StringIO(_two_sheet_dxf().decode("utf-8")))
    for d in list(doc.modelspace().query("DIMENSION")):
        if d.dxf.defpoint2.x > 100:                       # strip the basement sheet's dimensions
            doc.modelspace().delete_entity(d)
    s = __import__("io").StringIO(); doc.write(s)
    c = TestClient(main.app)
    info = c.post("/inspect", files={"file": ("t.dxf", s.getvalue().encode())}).json()["info"]
    base = next(p for p in info["plans"] if "BASEMENT" in p["title"])
    i2 = c.post("/cad/select", json={"plan_id": base["id"]}).json()["info"]
    assert i2["scale_source"] == "other plans in this file" and i2["mm_per_unit"] == pytest.approx(500, rel=0.02)
    i3 = c.post("/cad/select", json={"mm_per_unit": 250}).json()["info"]
    assert i3["scale_source"] == "entered" and i3["mm_per_unit"] == 250 and i3["plan_id"] == base["id"]
    assert c.post("/cad/select", json={"mm_per_unit": -5}).status_code == 400


def test_access_password_guard(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "ACCESS_PASSWORD", "s3cret-pass")
    c = TestClient(main.app)
    r = c.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/login"
    assert c.get("/building").status_code == 401
    assert c.post("/login", data={"password": "wrong"}).status_code == 401
    r = c.post("/login", data={"password": "s3cret-pass"}, follow_redirects=False)
    assert r.status_code == 303
    assert c.get("/building").status_code == 200
    assert c.get("/").headers.get("x-content-type-options") == "nosniff"
    c2 = TestClient(main.app)
    for _ in range(5):
        c2.post("/login", data={"password": "nope"})
    assert c2.post("/login", data={"password": "s3cret-pass"}).status_code == 429   # locked out


def test_no_password_keeps_studio_open(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(main, "ACCESS_PASSWORD", "")
    assert TestClient(main.app).get("/building").status_code == 200


def test_private_profiles_load_from_data_file(tmp_path, monkeypatch):
    import json as _json
    import boq_industrial as bi
    f = tmp_path / "p.json"
    f.write_text(_json.dumps({"Client X spec": {"rates": {"FLR-02": 1400}, "items": {"FLR-02": "Toilet floor X"}}}), encoding="utf-8")
    monkeypatch.setenv("ARCH3D_PROFILES", str(f))
    saved = dict(bi.BUILTIN_PROFILES)
    try:
        bi._load_private_profiles()
        assert bi.BUILTIN_PROFILES["Client X spec"]["rates"]["FLR-02"] == 1400
    finally:
        bi.BUILTIN_PROFILES.clear(); bi.BUILTIN_PROFILES.update(saved)
    src = open(bi.__file__, encoding="utf-8").read()
    assert "Oriana" not in src                      # client specs are not in the code


def test_tower_layout_orders_floors():
    import building as bld
    b = bld.new_building("T")
    typ = {"id": "aaaaaaaa", "kind": "plan", "name": "Typical", "floors": 4, "height": 3.125, "level_list": [2, 3, 5, 6], "lines": []}
    ref = {"id": "bbbbbbbb", "kind": "plan", "name": "Refuge", "floors": 2, "height": 3.125, "level_list": None, "lines": []}
    first = {"id": "cccccccc", "kind": "plan", "name": "1st", "floors": 1, "height": 3.125, "level_list": [1], "lines": []}
    park = {"id": "dddddddd", "kind": "parking", "name": "Parking", "floors": 1, "levels": 2, "height_total": 6.6, "gross_sqm": 1500, "lines": []}
    terr = {"id": "eeeeeeee", "kind": "terrace", "name": "Terrace", "floors": 1, "height": 3.0, "gross_sqm": 767, "enclosed_sqm": 162, "lines": []}
    b["parts"] = [ref, park, typ, terr, first]
    lay = bld.tower_layout(b)
    kinds = [lv["type"] for lv in lay["levels"]]
    assert kinds == ["parking", "parking"] + ["plan"] * 7 + ["terrace"]
    floors = {lv["floor"]: lv["name"] for lv in lay["levels"] if lv["type"] == "plan"}
    assert floors == {1: "1st", 2: "Typical", 3: "Typical", 4: "Refuge", 5: "Typical", 6: "Typical", 7: "Refuge"}
    assert lay["levels"][2]["y"] == pytest.approx(6.6)                 # first floor sits on the parking levels
    assert lay["height"] == pytest.approx(6.6 + 7 * 3.125 + 3.0)


def test_tower_api_stores_floor_model():
    from fastapi.testclient import TestClient
    c = TestClient(main.app)
    c.post("/building/new", json={})
    assert c.get("/building/tower").json()["plans"] == 0
    dxf = _two_sheet_dxf()
    c.post("/inspect", files={"file": ("t.dxf", dxf)})
    r = c.post("/convert", files={"file": ("t.dxf", dxf)}, data={"selected_walls": "DXF | WALL", "wall_height": 3.125})
    assert r.json()["status"] == "ok"
    pid = c.post("/building/add", json={"kind": "plan", "name": "Typical", "floors": 4}).json()["added"]
    lay = c.get("/building/tower").json()
    assert lay["plans"] == 1 and all(lv["model"] for lv in lay["levels"])
    assert lay["levels"][0]["height"] == pytest.approx(3.125)
    g = c.get(f"/building/model/{pid}.glb")
    assert g.status_code == 200 and g.content[:4] == b"glTF"
    assert c.get("/building/model/../x.glb").status_code == 404
