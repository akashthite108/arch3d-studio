"""Regression tests: a 10.000 m x 8.000 m plan with 230 mm external walls and a
115 mm partition must give exact slab, wall and façade quantities, however it is drafted.

Run:  pip install pytest  &&  pytest -q
"""
import os
import sys

import ezdxf
import pymupdf
import pytest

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


@pytest.mark.parametrize("x_symbol,separate_frame", [(False, True), (True, True), (False, False)],
                         ids=["frame_own_path", "x_symbol_in_opening", "frame_merged_into_wall_path"])
def test_pdf_sheet_frame_in_wall_style_is_ignored(x_symbol, separate_frame):
    b = _a1_sheet_with_frame(x_symbol, separate_frame)
    layer = main.inspect_pdf(b)["layers"][0]["layer"]
    audit, s, items = _boq(main.parse_pdf_to_3d(b, 3.0, 100, 0, 0.04, 0.045, 1.5, layer, "", "", ""))
    assert (audit["width_m"], audit["depth_m"]) == (10.0, 8.0)       # frame not taken as a wall
    assert s["gross_slab_sqm"] == pytest.approx(GROSS, abs=0.05)
    assert s["wall_footprint_sqm"] == pytest.approx(WALLS, abs=0.05)  # X symbol adds no wall
    assert items["FIN-04"] == pytest.approx(EXT_PLASTER, abs=0.5)
