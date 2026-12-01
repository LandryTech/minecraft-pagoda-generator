"""Curved Japanese roof generation.

The roof is defined as a continuous height field s(x, z) over a square
"hip roof" footprint, then quantised to half-blocks and rendered with
stairs, slabs and full blocks.

For a column at offset (dx, dz) from the centre:
    a = max(|dx|, |dz|)          distance out from the centre (which ring)
    beta = min(|dx|, |dz|) / a   position along the eave: 0 = middle, 1 = corner

Corner weight (how close to the corner, smooth):
    w = clamp((beta - (1 - span)) / span, 0, 1) ** 2

Eave boundary in plan (corners reach further out, "flare"):
    R_b = R + flare * w

Normalised distance from the eave rim toward the wall line:
    u = clamp((R_b - a) / (R_b - profile_half), 0, 1)     profile_half = wall line (0 = peaked)

Eave line (rises toward each corner, "sori"):
    e = eave_y + min(lift * w, rise - 0.5)

Surface height (blend from the lifted eave line up to the wall line):
    s = e + (eave_y + rise - e) * u ** p

p > 1 gives the concave Japanese profile (nearly flat at the eave, steeper
near the wall). Because the curve always runs from the eave line *up* to the
wall line, the slope can never invert, so the lifted corners never leave a
raised lip on the roof. On the diagonals (w = 1) this produces hip ridges that
sweep up to the corner tips. Everything is computed from parameters, nothing
is placed by hand.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from geometry import BlockGrid, face_of, cheb, axis_along, fill_up_until_solid
from materials import (Palette, DIR_VEC, OPPOSITE, stairs, slab, make_block, log)


@dataclass
class RoofSpec:
    cx: int
    cz: int
    wall_half: int          # the tier's actual wall ring (brackets hang from it)
    eave_half: float        # R, eave rim distance before corner flare
    inner_cut: int          # columns with a <= inner_cut are left for the deck above (-1 = none)
    eave_y: float           # surface height at the rim, middle of each side
    rise: float             # height gained from rim to wall line (or peak)
    curvature: float = 1.5
    corner_lift: float = 2.0
    corner_flare: float = 1.5
    corner_span: float = 0.60
    thickness: int = 2
    ridge_raise: int = 1
    rafter_spacing: int = 2
    ornaments: bool = True
    component: str = "roof"
    peaked: bool = False
    profile_half: Optional[int] = None  # ring where u = 1; defaults to wall_half (0 for a peaked roof).
                                        # Kept fixed when walls move, so the roof shape does not change.

    @classmethod
    def from_config(cls, rc, **kw) -> "RoofSpec":
        return cls(curvature=rc.curvature, corner_lift=rc.corner_lift, corner_flare=rc.corner_flare,
                   corner_span=rc.corner_span, thickness=rc.thickness,
                   ridge_raise=rc.ridge_raise, rafter_spacing=rc.rafter_spacing, ornaments=rc.ornaments, **kw)

    @property
    def max_half(self) -> int:
        return int(math.floor(self.eave_half + self.corner_flare)) + 1

    # --- continuous geometry ----------------------------------------
    def corner_weight(self, dx: int, dz: int) -> float:
        a = max(abs(dx), abs(dz))
        if a == 0:
            return 1.0
        beta = min(abs(dx), abs(dz)) / a
        span = max(1e-6, self.corner_span)
        t = min(1.0, max(0.0, (beta - (1.0 - span)) / span))
        return t * t

    def boundary(self, dx: int, dz: int) -> float:
        return self.eave_half + self.corner_flare * self.corner_weight(dx, dz)

    def inside(self, dx: int, dz: int) -> bool:
        a = max(abs(dx), abs(dz))
        return self.inner_cut < a <= self.boundary(dx, dz) + 1e-9

    def u(self, dx: int, dz: int) -> float:
        a = max(abs(dx), abs(dz))
        rb = self.boundary(dx, dz)
        ref = self.wall_half if self.profile_half is None else self.profile_half
        denom = max(1e-6, rb - ref)
        return min(1.0, max(0.0, (rb - a) / denom))

    def eave_line(self, dx: int, dz: int) -> float:
        lift = min(self.corner_lift * self.corner_weight(dx, dz), max(0.0, self.rise - 0.5))
        return self.eave_y + lift

    def surface(self, dx: int, dz: int) -> float:
        u = self.u(dx, dz)
        e = self.eave_line(dx, dz)
        top = self.eave_y + self.rise
        return e + (top - e) * u ** self.curvature

    # --- shape interface (shared with RectRoof and CompositeRoof) ------
    def candidates(self):
        m = self.max_half
        for dx in range(-m, m + 1):
            for dz in range(-m, m + 1):
                yield dx, dz

    def raised(self, dx: int, dz: int) -> bool:
        """Columns lifted by ridge_raise (hip ridges, peak)."""
        return abs(dx) == abs(dz)

    def is_hip(self, dx: int, dz: int) -> bool:
        return abs(dx) == abs(dz)

    def face(self, dx: int, dz: int):
        return face_of(dx, dz)

    def outer(self, p, q) -> bool:
        """q (relative, not part of the roof) lies outside the eave rather than in the inner cut."""
        return cheb(*q) > cheb(*p)

    def in_cut(self, dx: int, dz: int) -> bool:
        return cheb(dx, dz) <= self.inner_cut

    def tip_groups(self, columns):
        """Per corner: (hip columns, outward x-face, centre) for tips and ridge ends."""
        out = []
        for sx in (-1, 1):
            for sz in (-1, 1):
                diag = [(x, z) for (x, z) in columns
                        if self.is_hip(x - self.cx, z - self.cz) and (x - self.cx) * sx > 0 and (z - self.cz) * sz > 0]
                out.append((diag, "east" if sx > 0 else "west", (self.cx, self.cz), True))
        return out


@dataclass
class RectRoof:
    """Rectangular hip roof, or hip-and-gable (irimoya) roof when `setback` is set.

    The ridge runs along `ridge_axis`. In the gable zone (|l| <= Hl - setback)
    only the two long sides slope, rising to a ridge; beyond it the ends are
    hipped. The step between the two forms is the gable triangle, which the
    fill rule closes and `decorate_gables` dresses. The surface uses the same
    concave curve, eave lift and corner flare as RoofSpec.
    """
    cx: int
    cz: int
    hx: float
    hz: float
    eave_y: float
    rise: float
    ridge_axis: str = "x"
    setback: Optional[int] = None
    curvature: float = 1.5
    corner_lift: float = 2.0
    corner_flare: float = 1.5
    corner_span: float = 0.60
    thickness: int = 2
    ridge_raise: int = 1
    rafter_spacing: int = 2
    ornaments: bool = True
    component: str = "roof"
    wall_half: int = 0
    inner_cut: int = -1
    peaked: bool = False
    ridge_end_ornaments: bool = False   # copper on the hip ends (pagoda style); off for gabled roofs
    chiwen: bool = True                 # upturned ornaments on the main ridge ends

    @classmethod
    def from_config(cls, rc, **kw) -> "RectRoof":
        base = dict(curvature=rc.curvature, corner_lift=rc.corner_lift, corner_flare=rc.corner_flare,
                    corner_span=rc.corner_span, thickness=rc.thickness, ridge_raise=rc.ridge_raise,
                    rafter_spacing=rc.rafter_spacing, ornaments=rc.ornaments)
        base.update(kw)
        return cls(**base)

    @property
    def eave_half(self) -> float:
        return min(self.hx, self.hz)

    @property
    def max_half(self) -> int:
        return int(math.floor(max(self.hx, self.hz) + self.corner_flare)) + 1

    def _ls(self, dx, dz):
        if self.ridge_axis == "x":
            return dx, dz, self.hx, self.hz
        return dz, dx, self.hz, self.hx

    @property
    def gable_l(self) -> Optional[int]:
        if self.setback is None:
            return None
        hl = self.hx if self.ridge_axis == "x" else self.hz
        return int(math.floor(hl - self.setback))

    def corner_weight(self, dx, dz) -> float:
        l, s, hl, hs = self._ls(dx, dz)
        a, b = abs(l) / hl, abs(s) / hs
        m = max(a, b)
        if m == 0:
            return 0.0
        beta = min(a, b) / m
        span = max(1e-6, self.corner_span)
        t = min(1.0, max(0.0, (beta - (1.0 - span)) / span))
        return t * t * min(1.0, m)

    def candidates(self):
        m = self.max_half
        for dx in range(-m, m + 1):
            for dz in range(-m, m + 1):
                yield dx, dz

    def inside(self, dx, dz) -> bool:
        l, s, hl, hs = self._ls(dx, dz)
        f = self.corner_flare * self.corner_weight(dx, dz)
        return abs(l) <= hl + f + 1e-9 and abs(s) <= hs + f + 1e-9

    def _gable_zone(self, l) -> bool:
        g = self.gable_l
        return g is not None and abs(l) <= g

    def u(self, dx, dz) -> float:
        l, s, hl, hs = self._ls(dx, dz)
        f = self.corner_flare * self.corner_weight(dx, dz)
        ds = hs + f - abs(s)
        d = ds if self._gable_zone(l) else min(ds, hl + f - abs(l))
        return min(1.0, max(0.0, d / max(1e-6, hs)))

    def surface(self, dx, dz) -> float:
        w = self.corner_weight(dx, dz)
        e = self.eave_y + min(self.corner_lift * w, max(0.0, self.rise - 0.5))
        top = self.eave_y + self.rise
        return e + (top - e) * self.u(dx, dz) ** self.curvature

    def _faces(self):
        return (("east", "west"), ("south", "north")) if self.ridge_axis == "x" else \
            (("south", "north"), ("east", "west"))

    def face(self, dx, dz):
        l, s, hl, hs = self._ls(dx, dz)
        (lp, ln), (sp, sn) = self._faces()
        dl, ds = hl - abs(l), hs - abs(s)
        if s == 0 and (self._gable_zone(l) or dl >= ds):
            return None                      # main ridge
        if self._gable_zone(l) or ds < dl:
            return sp if s > 0 else sn
        return lp if l > 0 else ln

    def is_hip(self, dx, dz) -> bool:
        l, s, hl, hs = self._ls(dx, dz)
        return not self._gable_zone(l) and s != 0 and (hl - abs(l)) == (hs - abs(s))

    def raised(self, dx, dz) -> bool:
        return self.is_hip(dx, dz) or self.face(dx, dz) is None

    def outer(self, p, q) -> bool:
        return True

    def in_cut(self, dx, dz) -> bool:
        return False

    def tip_groups(self, columns):
        out = []
        (lp, ln), _ = self._faces()
        for sl in (-1, 1):
            for ss in (-1, 1):
                cells = []
                for (x, z) in columns:
                    dx, dz = x - self.cx, z - self.cz
                    l, s, _, _ = self._ls(dx, dz)
                    if self.is_hip(dx, dz) and l * sl > 0 and s * ss > 0:
                        cells.append((x, z))
                out.append((cells, lp if sl > 0 else ln, (self.cx, self.cz), self.ridge_end_ornaments))
        return out


class CompositeRoof:
    """Several roofs merged into one surface (highest wins), e.g. a tower's eave
    skirt plus gabled wings. Works in absolute coordinates (cx = cz = 0).
    Columns inside any part's inner cut are left out for every part."""

    def __init__(self, parts, component: str, core: int = 0):
        self.parts = list(parts)
        self.core = self.parts[core]
        self.component = component
        self.cx = self.cz = 0
        for p in self.parts:
            p.component = component
        self.owner = {}

    def __getattr__(self, name):
        # eave_half, eave_y, rise, corner_flare, wall_half, inner_cut, thickness... come from the core roof
        if name in ("parts", "core", "owner"):
            raise AttributeError(name)
        return getattr(self.core, name)

    @property
    def peaked(self):
        return False

    def in_cut_abs(self, x, z) -> bool:
        return any(p.in_cut(x - p.cx, z - p.cz) for p in self.parts)

    def height_field_abs(self) -> dict:
        hf, self.owner = {}, {}
        for p in self.parts:
            for (x, z), h in height_field(p).items():
                if self.in_cut_abs(x, z):
                    continue
                if (x, z) not in hf or h > hf[(x, z)]:
                    hf[(x, z)] = h
                    self.owner[(x, z)] = p
        return hf

    def _own(self, x, z):
        return self.owner.get((x, z), self.core)

    def face(self, x, z):
        p = self._own(x, z)
        return p.face(x - p.cx, z - p.cz)

    def is_hip(self, x, z) -> bool:
        p = self._own(x, z)
        return p.is_hip(x - p.cx, z - p.cz)

    def outer(self, p, q) -> bool:
        return not self.in_cut_abs(*q)

    def tip_groups(self, columns):
        if not self.owner:
            self.height_field_abs()
        out = []
        for part in self.parts:
            mine = [c for c in columns if self.owner.get(c) is part]
            for cells, face, centre, ends in part.tip_groups(mine):
                out.append((cells, face, centre, ends))
        return out


def half_units(s: float) -> int:
    """Quantise a surface height to half blocks (round half up)."""
    return int(math.floor(2.0 * s + 0.5))


def top_block_y(h: int) -> int:
    """y of the block that carries the surface for half-unit height h."""
    return (h - 1) // 2 if h % 2 else h // 2 - 1


@dataclass
class RoofColumn:
    h: int          # surface height in half blocks
    y_top: int      # y of the surface block
    y_bottom: int   # y of the lowest roof block in this column
    rim: bool
    ridge: bool


@dataclass
class RoofResult:
    spec: RoofSpec
    columns: dict = field(default_factory=dict)   # (x, z) -> RoofColumn
    tips: list = field(default_factory=list)      # (x, y_bottom, z, outward_face)
    ridge_ends: list = field(default_factory=list)  # (x, y, z) copper ridge-end ornaments
    peak_y: Optional[int] = None                  # top block y at the centre (peaked roofs)

    def surface_y_max_on_ring(self, a: int) -> Optional[float]:
        vals = [c.h / 2.0 for (x, z), c in self.columns.items()
                if cheb(x - self.spec.cx, z - self.spec.cz) == a]
        return max(vals) if vals else None


def height_field(spec) -> dict:
    """(x, z) -> half-unit surface height for every roof column."""
    if hasattr(spec, "height_field_abs"):
        return spec.height_field_abs()
    hf = {}
    for dx, dz in spec.candidates():
        if spec.inside(dx, dz):
            h = half_units(spec.surface(dx, dz))
            if spec.raised(dx, dz):
                h += spec.ridge_raise
            hf[(spec.cx + dx, spec.cz + dz)] = h
    return hf


def surface_at_ring(spec: RoofSpec, a: int) -> float:
    """Highest quantised surface (in blocks) on ring a, ignoring ridges.
    Used by the layout to seat the next floor on this roof."""
    best = -1e9
    for i in range(-a, a + 1):
        for (dx, dz) in ((i, -a), (i, a), (-a, i), (a, i)):
            if abs(dx) == abs(dz):
                continue
            best = max(best, half_units(spec.surface(dx, dz)) / 2.0)
    return best


def column_extents(spec: RoofSpec) -> dict:
    """(x, z) -> RoofColumn: surface height, top block y, lowest block y, rim/ridge flags.
    Used both to build the roof and to plan around it (wall clearance) without building."""
    hf = height_field(spec)
    ytop = {p: top_block_y(h) for p, h in hf.items()}
    cols = {}
    for (x, z), h in hf.items():
        dx, dz = x - spec.cx, z - spec.cz
        ridge = spec.is_hip(dx, dz)
        rim = False
        for vx, vz in DIR_VEC.values():
            q = (x + vx, z + vz)
            if q not in hf and spec.outer((dx, dz), (q[0] - spec.cx, q[1] - spec.cz)):
                rim = True
                break
        y = ytop[(x, z)]
        # Fill below: the shell thickness, extended down beside any lower
        # neighbour. Going down to the neighbour's own surface level (not one
        # above it) means every step riser on top of the roof is roof material,
        # and the underside wood only ever faces downward.
        if rim:
            y_bot = y
        else:
            y_bot = y - (spec.thickness - 1)
            for vx, vz in DIR_VEC.values():
                q = (x + vx, z + vz)
                if q in ytop and ytop[q] < y:
                    # a bottom-slab neighbour only covers half its block, so go one deeper
                    y_bot = min(y_bot, ytop[q] - (1 if hf[q] % 2 == 1 else 0))
            y_bot = min(y_bot, y)
        cols[(x, z)] = RoofColumn(h, y, y_bot, rim, ridge)
    return cols


def build_roof(grid: BlockGrid, spec: RoofSpec, pal: Palette, decorate_tips: bool = True) -> RoofResult:
    cols = column_extents(spec)
    hf = {p: c.h for p, c in cols.items()}
    res = RoofResult(spec)
    comp = spec.component

    for (x, z), col in cols.items():
        h, y, rim, ridge = col.h, col.y_top, col.rim, col.ridge
        dx, dz = x - spec.cx, z - spec.cz
        f = spec.face(dx, dz)

        if f is None:  # peak column / main ridge
            top = make_block(pal.ridge_block) if h % 2 == 0 else slab(pal.ridge_slab, "bottom")
        elif ridge:
            # hip ridge: its own material, full blocks and slabs so both faces read the same
            top = make_block(pal.ridge_block) if h % 2 == 0 else slab(pal.ridge_slab, "bottom")
        elif rim:
            # thin eave edge: a slab sitting in the lower or upper half of the block
            top = slab(pal.trim_slab, "bottom" if h % 2 == 1 else "top")
        elif h % 2 == 1:
            top = slab(pal.roof_slab, "bottom")
        else:
            vx, vz = DIR_VEC[f]
            h_out = hf.get((x + vx, z + vz))
            if h_out is None or h_out < h:
                top = stairs(pal.roof_stairs, OPPOSITE[f], "bottom")
            else:
                top = make_block(pal.roof_block)
        grid.set(x, y, z, top, comp)

        y_bot = col.y_bottom
        for yy in range(y_bot, y):
            if yy == y_bot:
                b = _underside_block(pal, f, dx, dz, ridge, spec.rafter_spacing)
            else:
                b = make_block(pal.roof_block)
            grid.set(x, yy, z, b, comp)
        res.columns[(x, z)] = col

    if spec.peaked:
        c = res.columns.get((spec.cx, spec.cz))
        res.peak_y = c.y_top if c else None

    # corner tips (outermost hip column) and ridge ends (innermost hip column)
    for diag, face, (ccx, ccz), ends_ok in spec.tip_groups(res.columns):
            if not diag:
                continue
            key = lambda p: abs(p[0] - ccx) + abs(p[1] - ccz)
            tip = max(diag, key=key)
            end = min(diag, key=key)
            col = res.columns[tip]
            if decorate_tips:
                # upturned tip: the corner piece becomes a stair rising outward (copper by default)
                tip_mat = pal.ornament_stairs if spec.ornaments else pal.trim_stairs
                grid.set(tip[0], col.y_top, tip[1], stairs(tip_mat, face, "bottom"), comp)
                if spec.ornaments and ends_ok and not spec.peaked and end != tip:
                    # ridge-end ornament where the hip meets the balcony corner
                    ec = res.columns[end]
                    cur = grid.get(end[0], ec.y_top, end[1])
                    orn = slab(pal.ornament_slab, cur.get("type")) if cur is not None and cur.get("type") \
                        else make_block(pal.ornament_cut)
                    grid.set(end[0], ec.y_top, end[1], orn, comp)
                    res.ridge_ends.append((end[0], ec.y_top, end[1]))
            res.tips.append((tip[0], col.y_bottom, tip[1], face))
    return res


def _underside_block(pal: Palette, face, dx: int, dz: int, ridge: bool, spacing: int = 2):
    """Soffit pattern: rafters run outward on every other line along the eave,
    with boards between them. Diagonals (hip rafters) use the board material."""
    if face is None or ridge or spacing <= 0:
        return make_block(pal.roof_underside)
    along = dz if face in ("east", "west") else dx
    if along % spacing == 0:
        return log(pal.roof_rafter, "x" if face in ("east", "west") else "z")
    return make_block(pal.roof_underside)


def build_eave_brackets(grid: BlockGrid, spec: RoofSpec, wall_top: int, pillar_offsets: list[int],
                        pal: Palette, depth: int, component: str, search: int = 14) -> int:
    """Stepped bracket sets (tokyo) between the wall top and the roof soffit.

    Ring 1 (just outside the wall) is a continuous corbel band. Rings 2..depth
    only appear in line with the pillars and at the corners, each one block
    higher, so they read as stacked bracket arms carrying the eave.
    Bracket columns only grow until they meet the roof; they never float.
    """
    n = 0
    cx, cz, h = spec.cx, spec.cz, spec.wall_half
    offs = set(pillar_offsets)
    for j in range(1, depth + 1):
        a = h + j
        base = wall_top + (j - 1)
        for i in range(-a, a + 1):
            for (dx, dz) in ((i, -a), (i, a), (-a, i), (a, i)):
                along = dz if abs(dx) == a and abs(dz) != a else dx
                corner = abs(dx) == abs(dz) == a
                if j > 1 and not corner and along not in offs:
                    continue
                x, z = cx + dx, cz + dz
                f = face_of(dx, dz)
                inward = OPPOSITE[f]
                first = [True]

                def src(xx, yy, zz, f=f, inward=inward, first=first):
                    if first[0]:
                        first[0] = False
                        return stairs(pal.bracket_stairs, inward, "top")
                    return log(pal.bracket, "x" if f in ("east", "west") else "z") if j > 1 \
                        else log(pal.bracket, axis_along(f))
                n += fill_up_until_solid(grid, x, z, base, base + search, src, component)
    return n


def decorate_gables(grid: BlockGrid, roof, res: RoofResult, pal: Palette) -> int:
    """Dress the gable triangles of hip-and-gable roofs: wooden gable boards, a tie
    beam along the bottom, a copper ornament at the apex, and upturned ornaments
    (chiwen) on the main ridge ends."""
    parts = roof.parts if isinstance(roof, CompositeRoof) else [roof]
    owner = roof.owner if isinstance(roof, CompositeRoof) else None
    comp = roof.component
    n = 0
    for p in parts:
        if not isinstance(p, RectRoof) or p.gable_l is None:
            continue
        g = p.gable_l
        hs = p.hz if p.ridge_axis == "x" else p.hx
        (lp, ln), _ = p._faces()
        for sign in (-1, 1):
            for s_ in range(-int(hs) - 3, int(hs) + 4):
                rel = (sign * g, s_) if p.ridge_axis == "x" else (s_, sign * g)
                rel_o = (sign * (g + 1), s_) if p.ridge_axis == "x" else (s_, sign * (g + 1))
                x, z = p.cx + rel[0], p.cz + rel[1]
                xo, zo = p.cx + rel_o[0], p.cz + rel_o[1]
                col = res.columns.get((x, z))
                if col is None or (owner is not None and owner.get((x, z)) is not p):
                    continue
                out = res.columns.get((xo, zo))
                lo = out.y_top + 1 if out is not None else col.y_bottom + 1
                for y in range(lo, col.y_top):
                    if grid.owner.get((x, y, z)) != comp:
                        continue
                    if y == lo:
                        b = log(pal.gable_beam, "z" if p.ridge_axis == "x" else "x")
                    elif s_ == 0 and y == col.y_top - 1 and p.ornaments:
                        b = make_block(pal.ornament_cut)
                    else:
                        b = make_block(pal.gable_infill)
                    grid.set(x, y, z, b, comp)
                    n += 1
            if p.chiwen:
                rel = (sign * g, 0) if p.ridge_axis == "x" else (0, sign * g)
                x, z = p.cx + rel[0], p.cz + rel[1]
                col = res.columns.get((x, z))
                if col is not None and grid.is_air(x, col.y_top + 1, z) and \
                        (owner is None or owner.get((x, z)) is p):
                    mat = pal.ornament_stairs if p.ornaments else pal.trim_stairs
                    grid.set(x, col.y_top + 1, z, stairs(mat, lp if sign > 0 else ln, "bottom"), comp)
                    res.ridge_ends.append((x, col.y_top + 1, z))
    return n
