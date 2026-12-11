# Copyright (c) 2026 Akash Thite. All rights reserved.
# Proprietary and confidential. Unauthorised copying, use or distribution is prohibited. See LICENSE.
"""Automatic interiors: furnishes every labelled room with simple, correctly sized furniture.

Everything is generated from the drawing itself (no downloaded models):
  1. Room rectangle: from the room label, sight lines to the surrounding walls give the room's
     extent along the plan's main wall direction; the printed room size ("3050x3650") fixes the
     exact width/depth (a sight line escaping through a doorway is ignored by anchoring on the
     nearer wall).
  2. Door / slider / window positions on each side of the room are taken from the wall openings.
  3. A per-room-type layout places items against walls, never in front of a door, tall items never
     in front of a window, and any item that would cut into a wall or leave the slab is dropped.

Output items are plain boxes described in plan coordinates (metres):
  {"kind", "x", "y", "rot", "w", "d", "h", "room"}
x / y = centre (already shifted by cx / cy like the room labels), rot = plan angle (rad) of the
item's local x axis, w = size along local x, d = along local y (local -y is the back, against a
wall), h = height. The viewer turns each kind into a small low-poly model.
"""
import math

from shapely.affinity import rotate as _rotate
from shapely.geometry import LineString, Point, Polygon, box
from shapely.prepared import prep
from shapely.strtree import STRtree


def _polys(geom):
    if geom is None or geom.is_empty:
        return []
    if geom.geom_type == "Polygon":
        return [geom]
    return [g for g in getattr(geom, "geoms", []) if g.geom_type == "Polygon"]


def dominant_angle(walls_union) -> float:
    hist = {}
    for p in _polys(walls_union):
        c = list(p.exterior.coords)
        for (x0, y0), (x1, y1) in zip(c, c[1:]):
            L = math.hypot(x1 - x0, y1 - y0)
            if L > 0.3:
                a = int(round(math.degrees(math.atan2(y1 - y0, x1 - x0)) % 90.0)) % 90
                hist[a] = hist.get(a, 0.0) + L
    return math.radians(max(hist, key=hist.get)) if hist else 0.0


class _Room:
    """A room rectangle in its own frame: local x along ux (0..W), local y along uy (0..H)."""

    def __init__(self, name, origin, theta, W, H):
        self.name, self.ox, self.oy, self.t, self.W, self.H = name, origin[0], origin[1], theta, W, H
        self.ux, self.uy = (math.cos(theta), math.sin(theta)), (-math.sin(theta), math.cos(theta))
        self.doors = {"S": [], "N": [], "W": [], "E": []}     # intervals along each side
        self.windows = {"S": [], "N": [], "W": [], "E": []}

    def to_world(self, lx, ly):
        return (self.ox + self.ux[0] * lx + self.uy[0] * ly, self.oy + self.ux[1] * lx + self.uy[1] * ly)

    def to_local(self, x, y):
        dx, dy = x - self.ox, y - self.oy
        return (dx * self.ux[0] + dy * self.ux[1], dx * self.uy[0] + dy * self.uy[1])

    def side_len(self, s):
        return self.W if s in ("S", "N") else self.H

    def depth(self, s):
        return self.H if s in ("S", "N") else self.W

    def add_opening(self, x, y, width, is_window):
        lx, ly = self.to_local(x, y)
        tol = 0.45
        for s, along, off in (("S", lx, ly), ("N", lx, ly - self.H), ("W", ly, lx), ("E", ly, lx - self.W)):
            if abs(off) <= tol and -0.3 <= along <= self.side_len(s) + 0.3:
                iv = (along - width / 2 - 0.15, along + width / 2 + 0.15)
                (self.windows if is_window else self.doors)[s].append(iv)

    def free(self, s, a, b, tall=False):
        ivs = self.doors[s] + (self.windows[s] if tall else [])
        return all(b <= lo or a >= hi for lo, hi in ivs)

    def slot(self, s, w, prefer="center", tall=False):
        """Best start position along side s for an item of width w, or None."""
        L = self.side_len(s)
        if w > L - 0.05:
            return None
        starts = [i * 0.05 for i in range(int((L - w) / 0.05) + 1)]
        target = {"center": (L - w) / 2, "start": 0.05, "end": L - w - 0.05}[prefer]
        for st in sorted(starts, key=lambda v: abs(v - target)):
            if self.free(s, st, st + w, tall):
                return st
        return None

    def against(self, s, start, w, d, gap=0.0):
        """Centre (local) + local rotation for an item backed onto side s."""
        a = start + w / 2
        if s == "S":
            return (a, gap + d / 2), 0.0
        if s == "N":
            return (a, self.H - gap - d / 2), math.pi
        if s == "W":
            return (gap + d / 2, a), -math.pi / 2
        return (self.W - gap - d / 2, a), math.pi / 2


class _Planner:
    def __init__(self, walls_union, footprint, cx, cy):
        self.walls = walls_union
        self.wp = prep(walls_union.buffer(-0.01))
        self.fp = prep(footprint.buffer(0.05)) if footprint is not None and not footprint.is_empty else None
        self.parts = _polys(walls_union)
        self.tree = STRtree(self.parts) if self.parts else None
        self.cx, self.cy = cx, cy
        self.items = []
        self.taken = []          # footprints already used (no overlaps between items)
        self.rugs = []           # rugs go under other furniture, so they are added last without overlap checks
        self.foreign = []        # outlines of smaller labelled spaces the current room must not spill into

    def ray(self, x, y, dx, dy, max_d=7.0):
        line = LineString([(x, y), (x + dx * max_d, y + dy * max_d)])
        best = max_d
        if self.tree is None:
            return best
        for k in self.tree.query(line):
            hit = self.parts[k].intersection(line)
            if not hit.is_empty:
                best = min(best, Point(x, y).distance(hit))
        return best

    def add(self, room, kind, local_c, local_rot, w, d, h):
        x, y = room.to_world(*local_c)
        rot = room.t + local_rot
        fp = _rotate(box(-w / 2, -d / 2, w / 2, d / 2), rot, origin=(0, 0), use_radians=True)
        fp = Polygon([(px + x, py + y) for px, py in fp.exterior.coords])
        if self.wp.intersects(fp.buffer(-0.02)):
            return False                                   # would cut into a wall
        if self.fp is not None and not self.fp.contains(fp):
            return False                                   # would leave the slab
        if any(fp.buffer(-0.01).intersects(t) for t in self.taken):
            return False
        if any(fp.intersection(f).area > 0.2 * fp.area for f in self.foreign):
            return False                                   # belongs to a neighbouring labelled space
        self.taken.append(fp)
        self.items.append({"kind": kind, "x": round(x - self.cx, 3), "y": round(y - self.cy, 3), "rot": round(rot, 4),
                           "w": round(w, 3), "d": round(d, 3), "h": round(h, 3), "room": room.name})
        return True


ROOM_TYPES = [
    ("TOILET", "toilet"), ("BATH", "toilet"), ("WC", "toilet"),
    ("DRY BALCONY", "utility"), ("WASH", "utility"), ("UTILITY", "utility"),
    ("SERVICE SLAB", None), ("DUCT", None), ("PASSAGE", None),
    ("BALCONY", "balcony"), ("SITOUT", "balcony"), ("TERRACE", "balcony"), ("VERANDAH", "balcony"),
    ("BEDROOM", "bedroom"), ("KITCHEN", "kitchen"), ("DINING", "dining"),
    ("LIVING", "living"), ("DRAWING", "living"), ("LOUNGE", "living"), ("HALL", "living"),
    ("LOBBY", "lobby"), ("FOYER", "lobby"), ("STUDY", "study"), ("PUJA", "puja"),
    ("WALK", "dress"), ("DRESS", "dress"), ("STORE", None),
]


def room_type(name):
    n = str(name or "").upper()
    for key, t in ROOM_TYPES:
        if key in n:
            return t
    return None


def _room_rect(pl, label_xy, dims, theta, rtype):
    """Room rectangle around a label: sight lines to walls along the main axes + printed size."""
    x, y = label_xy
    ux, uy = (math.cos(theta), math.sin(theta)), (-math.sin(theta), math.cos(theta))
    R = pl.ray(x, y, ux[0], ux[1]); L = pl.ray(x, y, -ux[0], -ux[1])
    U = pl.ray(x, y, uy[0], uy[1]); D = pl.ray(x, y, -uy[0], -uy[1])
    ext_x, ext_y = L + R, D + U
    if dims:
        a, b = dims
        sizes = [(a, b), (b, a)]
    else:
        cap = 2.6 if rtype in ("toilet", "utility", "puja", "lobby") else 5.0
        sizes = [(min(ext_x, cap), min(ext_y, cap))]
    # Try both orientations of the printed size and every anchoring (on either wall, or centred on
    # the label); keep the outline that cuts least into walls. Open-plan rooms (dining open to
    # living) make single sight lines unreliable, so the walls decide.
    best = None
    for wx, wy in sizes:
        if wx < 0.9 or wy < 0.9:
            continue
        xs = {-L, R - wx, -wx / 2}
        ys = {-D, U - wy, -wy / 2}
        for x0 in xs:
            if not (x0 <= 0.0 <= x0 + wx):
                continue
            for y0 in ys:
                if not (y0 <= 0.0 <= y0 + wy):
                    continue
                o = (x + ux[0] * x0 + uy[0] * y0, y + ux[1] * x0 + uy[1] * y0)
                corners = [(o[0] + ux[0] * px + uy[0] * py, o[1] + ux[1] * px + uy[1] * py) for px, py in ((0, 0), (wx, 0), (wx, wy), (0, wy))]
                poly = Polygon(corners).buffer(-0.08, join_style=2)
                cut = sum(pl.parts[k].intersection(poly).area for k in pl.tree.query(poly)) if pl.tree is not None else 0.0
                fit = abs(wx - ext_x) + abs(wy - ext_y)          # tie-break: agree with the sight lines
                key = (round(cut, 2), fit)
                if best is None or key < best[0]:
                    best = (key, o, wx, wy)
    if best is None:
        return None
    _, origin, wx, wy = best
    return origin, wx, wy



def _furnish(pl, r, t):
    S = ["S", "N", "W", "E"]
    by_len = sorted(S, key=lambda s: -r.side_len(s))

    def put(kind, s, w, d, h, prefer="center", tall=False, gap=0.0):
        # printed room sizes don't land exactly on wall faces: retry a little off the wall and a
        # little shorter before giving up
        for shrink in (0.0, 0.15, 0.3):
            ww = w - shrink
            if ww < 0.35:
                break
            st = r.slot(s, ww, prefer, tall)
            if st is None:
                continue
            for g in (gap, gap + 0.06, gap + 0.12, gap + 0.2):
                c, rot = r.against(s, st, ww, d, g)
                if pl.add(r, kind, c, rot, ww, d, h):
                    return (s, st, c, rot)
        return None

    def first(kind, sides, w, d, h, **kw):
        for s in sides:
            got = put(kind, s, w, d, h, **kw)
            if got:
                return got
        return None

    if t == "bedroom":
        short = min(r.W, r.H)
        bw, bl = (1.8, 2.0) if short >= 3.3 else (1.6, 2.0) if short >= 2.9 else (1.4, 1.95)
        bed_sides = [s for s in by_len if r.depth(s) >= bl + 0.7 and r.side_len(s) >= bw + 1.0] or by_len
        bed = None
        for s in bed_sides:
            bed = put("bed", s, bw, bl, 0.55, "center", tall=True)
            if bed:
                break
        if bed:
            s, st, c, rot = bed
            for off in (-0.55, bw + 0.1):                         # bedside tables
                a = st + off
                if 0 <= a and a + 0.45 <= r.side_len(s) and r.free(s, a, a + 0.45):
                    cc, rr = r.against(s, a, 0.45, 0.4)
                    pl.add(r, "side_table", cc, rr, 0.45, 0.4, 0.5)
        others = [x for x in by_len if not bed or x != bed[0]]
        wl = min(2.4, max(1.2, max(r.side_len(x) for x in others) - 0.8))
        for wlen in (wl, 1.8, 1.2):
            if first("wardrobe", others, wlen, 0.6, 2.1, prefer="start", tall=True):
                break
    elif t == "living":
        sofa, sofa_w = None, 0.0
        for w in (2.2, 1.9, 1.6):
            sofa = first("sofa", by_len, w, 0.9, 0.85, tall=True)
            if sofa:
                sofa_w = w
                break
        if sofa:
            s, st, c, rot = sofa
            opp = {"S": "N", "N": "S", "W": "E", "E": "W"}[s]
            # coffee table in front of the sofa, rug under it
            cc, rr = r.against(s, st + (sofa_w - 1.1) / 2, 1.1, 0.6, gap=1.3)
            pl.add(r, "coffee_table", cc, rr, 1.1, 0.6, 0.42)
            if r.depth(s) >= 2.6:
                cc, rr = r.against(s, st + (sofa_w - 2.0) / 2, 2.0, 1.4, gap=0.95)
                pl.rugs.append((r, cc, rr))
            first("tv_unit", [opp] + [x for x in by_len if x not in (s, opp)], 1.8, 0.42, 0.5)
        first("plant", S, 0.4, 0.4, 1.1, prefer="end")
    elif t == "dining":
        short, long_ = min(r.W, r.H), max(r.W, r.H)
        tw, td, seats = (1.6, 0.9, 6) if (long_ >= 2.9 and short >= 2.4) else (1.2, 0.8, 4)
        if long_ < 2.2 or short < 1.9:
            tw, td, seats = 0.9, 0.9, 4
        along_x = r.W >= r.H
        c = (r.W / 2, r.H / 2)
        rot = 0.0 if along_x else math.pi / 2
        if pl.add(r, "dining_table", c, rot, tw, td, 0.76):
            per_side = 3 if seats == 6 else 2
            for k in range(per_side):
                off = (k - (per_side - 1) / 2) * (tw / per_side)
                for sgn, rr in ((1, math.pi), (-1, 0.0)):
                    lx, ly = (c[0] + off, c[1] + sgn * (td / 2 + 0.28)) if along_x else (c[0] + sgn * (td / 2 + 0.28), c[1] + off)
                    pl.add(r, "chair", (lx, ly), rot + rr, 0.45, 0.45, 0.9)
    elif t == "kitchen":
        main = None
        for s in by_len:
            Ls = r.side_len(s)
            for w in (Ls - 0.1, Ls - 0.8, Ls * 0.6):
                if w >= 1.2:
                    main = put("counter", s, w, 0.6, 0.85, "start")
                    if main:
                        break
            if main:
                break
        if main:
            s, st, c, rot = main
            adj = [x for x in S if x not in (s, {"S": "N", "N": "S", "W": "E", "E": "W"}[s])]
            for a in adj:
                if put("counter", a, max(1.0, min(r.side_len(a) - 1.0, 1.8)), 0.6, 0.85, "start"):
                    break
            first("fridge", [x for x in S if x != s], 0.7, 0.7, 1.8, prefer="end", tall=True)
    elif t == "toilet":
        first("wc", by_len[::-1] + by_len, 0.4, 0.68, 0.8, prefer="end")
        first("basin", by_len, 0.55, 0.45, 0.85, prefer="start")
        if r.W * r.H >= 2.6:
            # shower tray in the corner furthest from the door
            for s in by_len:
                got = put("shower", s, 0.9, 0.9, 2.0, "end")
                if got:
                    break
    elif t == "balcony":
        if min(r.W, r.H) >= 1.2:
            c = (r.W / 2, r.H / 2)
            if pl.add(r, "round_table", c, 0.0, 0.6, 0.6, 0.72):
                along_x = r.W >= r.H
                for sgn in (1, -1):
                    lc = (c[0] + sgn * 0.6, c[1]) if along_x else (c[0], c[1] + sgn * 0.6)
                    pl.add(r, "chair", lc, (0.0 if along_x else math.pi / 2) + (math.pi / 2 if sgn > 0 else -math.pi / 2), 0.45, 0.45, 0.9)
        for s in by_len[:2]:
            put("plant", s, 0.4, 0.4, 1.0, "end")
    elif t == "lobby":
        first("shoe_cabinet", by_len, 0.9, 0.35, 0.9, prefer="start")
    elif t == "study":
        first("desk", by_len, 1.2, 0.6, 0.75)
    elif t == "utility":
        first("washer", by_len, 0.6, 0.6, 0.85, prefer="start")
    elif t == "puja":
        first("puja_unit", by_len, 0.6, 0.45, 1.2)
    elif t == "dress":
        first("wardrobe", by_len, min(1.8, max(1.0, r.side_len(by_len[0]) - 0.3)), 0.6, 2.1, prefer="start", tall=True)


def plan_interiors(room_labels, cx, cy, walls_union, footprint, openings=None):
    """room_labels: dicts with name / dim / x / y (x, y already minus cx, cy).
    openings: [(x, y, width, is_window)] in absolute plan coords."""
    from boq_industrial import _parse_single_dim_m

    if walls_union is None or walls_union.is_empty:
        return []
    theta = dominant_angle(walls_union)
    pl = _Planner(walls_union, footprint, cx, cy)
    done_pts, rooms = [], []
    for lbl in room_labels or []:
        t = room_type(lbl.get("name"))
        if not t:
            continue
        x, y = lbl["x"] + cx, lbl["y"] + cy
        if any(math.hypot(x - px, y - py) < 0.8 for px, py in done_pts):
            continue                                              # duplicate label
        if pl.wp.contains(Point(x, y)) or (pl.fp is not None and not pl.fp.contains(Point(x, y))):
            continue
        dims = _parse_single_dim_m(str(lbl.get("dim") or ""))
        rect = _room_rect(pl, (x, y), dims, theta, t)
        if not rect:
            continue
        origin, W, H = rect
        room = _Room(str(lbl.get("name")), origin, theta, W, H)
        for ox, oy, ow, is_win in openings or []:
            room.add_opening(ox, oy, ow, is_win)
        done_pts.append((x, y))
        c = [room.to_world(0, 0), room.to_world(W, 0), room.to_world(W, H), room.to_world(0, H)]
        rooms.append((W * H, room, t, Polygon(c)))
    # Open plans: printed room sizes overlap (a living room's size often runs over the dining /
    # lobby). Furnish small spaces first; a bigger room may not spill into a smaller labelled one.
    rooms.sort(key=lambda r: r[0])
    for area, room, t, poly in rooms:
        pl.foreign = [p2.buffer(-0.05) for a2, r2, t2, p2 in rooms if r2 is not room and a2 < area and p2.intersects(poly)]
        _furnish(pl, room, t)
    pl.foreign = []
    for r, c, rot in pl.rugs:
        x, y = r.to_world(*c)
        pl.items.append({"kind": "rug", "x": round(x - cx, 3), "y": round(y - cy, 3), "rot": round(r.t + rot, 4),
                         "w": 2.0, "d": 1.4, "h": 0.012, "room": r.name})
    return pl.items
