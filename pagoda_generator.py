"""Assembly of the pagoda: layout planning plus the builders for each part.

Build phases (match the development plan):
    2  foundation, ground floor, structural pillars
    3  + one complete roof (the ground-floor roof)
    4  + all tiers: floors, frames, walls, roofs
    5+ + details: windows, entrances, railings, brackets, lanterns, finial
"""
from __future__ import annotations

import math
import random
import zlib
from dataclasses import dataclass, field, replace
from typing import Optional

from config import PagodaConfig, REFERENCE_WIDTH
from geometry import (BlockGrid, fill_box, rect_floor, pillar, beam, staircase, railing, trim_ring,
                      square_ring, cheb, face_of, axis_along, fill_up_until_solid,
                      resolve_connections, resolve_stair_shapes)
from materials import Palette, DIR_VEC, OPPOSITE, make_block, stairs, slab, log, trapdoor, lantern, chain
from roof_generator import (RoofSpec, RoofResult, build_roof, build_eave_brackets, surface_at_ring,
                            height_field, top_block_y, half_units, column_extents)


# ----------------------------------------------------------------------
# Layout
# ----------------------------------------------------------------------

@dataclass
class TierLayout:
    index: int
    body_width: int
    body_half: int
    floor_y: int
    wall_rows: int
    wall_top: int
    floor_half: int
    pillar_offsets: list
    roof: RoofSpec
    is_top: bool
    # values before the interior expansion (for reports and comparison)
    base_body_width: int = 0
    base_floor_half: int = 0
    base_wall_rows: int = 0
    base_pillar_offsets: list = None
    expansion: int = 0
    expansion_note: str = ""

    @property
    def interior_width(self) -> int:
        """Clear width inside the walls."""
        return self.body_width - 2

    @property
    def base_interior_width(self) -> int:
        return self.base_body_width - 2

    @property
    def centre_bay(self) -> tuple[int, int]:
        """Along-wall offsets (exclusive of pillars) of the centre bay."""
        offs = self.pillar_offsets
        k = (len(offs) - 1) // 2
        return offs[k] + 1, offs[k + 1] - 1

    def bay_of(self, along: int) -> Optional[int]:
        offs = self.pillar_offsets
        for k in range(len(offs) - 1):
            if offs[k] < along < offs[k + 1]:
                return k
        return None


@dataclass
class Layout:
    cfg: PagodaConfig
    size: tuple
    cx: int
    cz: int
    foundation_half: int
    foundation_height: int
    stair_width: int
    tiers: list
    peak_y: int
    finial_top: int
    vertical_scale: float

    @property
    def total_height(self) -> int:
        return self.finial_top + 1

    @property
    def max_roof_width(self) -> int:
        return 2 * self.tiers[0].roof.max_half + 1

    def summary(self) -> str:
        lines = ["Region size (x, y, z): %d x %d x %d" % self.size,
                 "Centre column: x=%d z=%d" % (self.cx, self.cz),
                 "Foundation: %d x %d, %d high" % (2 * self.foundation_half + 1, 2 * self.foundation_half + 1,
                                                   self.foundation_height),
                 "Building height: %d blocks (finial top at y=%d)" % (self.total_height, self.finial_top)]
        for t in self.tiers:
            r = t.roof
            lines.append("  Tier %d: body %2dx%-2d floor y=%2d walls %d rows (top y=%2d)  roof eave %.1f (+%.1f flare), "
                         "rise %.1f, eave y=%.1f%s" % (t.index + 1, t.body_width, t.body_width, t.floor_y, t.wall_rows,
                                                       t.wall_top, 2 * r.eave_half + 1, r.corner_flare, r.rise,
                                                       r.eave_y, "  [top]" if t.is_top else ""))
        return "\n".join(lines)


def _odd(v: float) -> int:
    return int(round((v - 1) / 2.0)) * 2 + 1


def pillar_offsets(width: int, spacing: float) -> list[int]:
    """Symmetric pillar positions along a wall (offsets from the centre).
    Uses an odd number of bays so there is always a centre bay."""
    half = (width - 1) // 2
    length = width - 1
    n = max(1, int(round(length / max(1.0, spacing))))
    if n % 2 == 0:
        lo, hi = n - 1, n + 1
        n = lo if abs(length / lo - spacing) <= abs(length / hi - spacing) else hi
    n = max(1, min(n, length // 2 if length >= 2 else 1))
    if n % 2 == 0:
        n -= 1
    pos = [0] * (n + 1)
    for i in range(n + 1):
        if i <= n // 2:
            pos[i] = int(math.floor(i * length / n + 0.5))
        else:
            pos[i] = length - int(math.floor((n - i) * length / n + 0.5))
    return [p - half for p in pos]


def _roof_clears_walls(spec: RoofSpec, body_half: int, wall_top: int) -> bool:
    """True if every roof column over or just outside the walls sits above the wall top
    (including the roof's thickness), so the roof never cuts into the frame."""
    need = wall_top + spec.thickness
    for a in (body_half, body_half + 1):
        for i in range(-a, a + 1):
            for (dx, dz) in ((i, -a), (i, a), (-a, i), (a, i)):
                if top_block_y(half_units(spec.surface(dx, dz))) < need:
                    return False
    return True


def _plan(cfg: PagodaConfig, vscale: float, finial_extra: int = 0) -> Layout:
    rc = cfg.roof
    n = cfg.tiers
    W1 = cfg.base_width
    g = W1 / REFERENCE_WIDTH                 # geometric scale
    sh = g if cfg.scale_heights else 1.0
    v = sh * vscale                          # vertical scale

    # body widths, odd and non-increasing
    widths = []
    for i in range(n):
        t = i / (n - 1) if n > 1 else 0.0
        w = _odd(W1 + (W1 * cfg.top_width_ratio - W1) * t)
        w = max(5, w)
        if widths:
            w = min(w, widths[-1])
        widths.append(w)

    fh = max(1, int(round(cfg.foundation_height * sh)))
    f_half = (W1 - 1) // 2 + max(2, int(round(W1 * cfg.foundation_margin_ratio)))
    ground_rows = max(3, int(round(cfg.ground_wall_height * v)))
    upper_rows = max(2, int(round(cfg.upper_wall_height * v)))
    spacing = cfg.pillar_spacing * g

    tiers = []
    floor_y = fh
    for i in range(n):
        t = i / (n - 1) if n > 1 else 0.0
        bw = widths[i]
        bh = (bw - 1) // 2
        is_top = i == n - 1
        rows = ground_rows if i == 0 else upper_rows
        wall_top = floor_y + rows
        overhang = W1 * (rc.overhang_ratio_base + (rc.overhang_ratio_top - rc.overhang_ratio_base) * t)
        eave_half = bh + overhang
        if tiers:
            eave_half = min(eave_half, tiers[-1].roof.eave_half - 1)
        floor_half = bh + (cfg.ground_floor_margin if i == 0 else cfg.deck_margin)
        if is_top:
            spec = RoofSpec.from_config(rc, cx=0, cz=0, wall_half=0, eave_half=eave_half, inner_cut=-1,
                                        eave_y=wall_top + 1 + rc.eave_offset, rise=rc.rise_top * v,
                                        component="tier%d.roof" % (i + 1), peaked=True)
            # a peaked roof must clear the top-tier walls: steepen until it does
            while not _roof_clears_walls(spec, bh, wall_top) and spec.rise < 40:
                spec.rise += 0.5
        else:
            next_half = (widths[i + 1] - 1) // 2 + cfg.deck_margin
            rise = (rc.rise_base if i == 0 else rc.rise_upper) * v
            spec = RoofSpec.from_config(rc, cx=0, cz=0, wall_half=bh, eave_half=eave_half, inner_cut=next_half,
                                        eave_y=wall_top + 1 + rc.eave_offset, rise=rise,
                                        component="tier%d.roof" % (i + 1))
        tiers.append(TierLayout(i, bw, bh, floor_y, rows, wall_top, floor_half,
                                pillar_offsets(bw, spacing), spec, is_top))
        if not is_top:
            # seat the next floor on this roof: deck top flush with the highest roof
            # block just outside the deck edge
            s_ring = surface_at_ring(spec, spec.inner_cut + 1)
            floor_y = max(wall_top + 2, int(math.ceil(s_ring - 1e-9)) - 1)

    for t in tiers:
        t.base_body_width, t.base_floor_half = t.body_width, t.floor_half
        t.base_wall_rows, t.base_pillar_offsets = t.wall_rows, list(t.pillar_offsets)
        if t.is_top:
            t.roof.profile_half = 0
        else:
            t.roof.profile_half = t.body_half
    if cfg.interior_expansion > 0:
        _apply_expansion(cfg, tiers, cfg.interior_expansion, spacing)
        if cfg.expand_foundation:
            f_half += cfg.interior_expansion

    top = tiers[-1].roof
    peak_h = height_field(top)[(0, 0)]
    peak_y = top_block_y(peak_h)
    finial_h = max(3, int(round(cfg.finial_height * v)) + finial_extra) if cfg.detail_density > 0 else 0
    finial_top = peak_y + finial_h

    stair_w = max(3, (tiers[0].centre_bay[1] - tiers[0].centre_bay[0] + 1) + 2)
    half_extent = max(tiers[0].roof.max_half, f_half + fh + 1)
    c = half_extent + cfg.margin
    size_xz = 2 * c + 1
    size_y = finial_top + 1 + cfg.margin
    for t in tiers:
        t.roof.cx = c
        t.roof.cz = c
    return Layout(cfg, (size_xz, size_y, size_xz), c, c, f_half, fh, stair_w, tiers, peak_y, finial_top, vscale)


MIN_ROWS_GROUND = 4   # entrance 2 high + transom + beam
MIN_ROWS_UPPER = 3    # sill row (behind the railing) + window + beam


def _roof_clears(spec: RoofSpec, body_half: int, wall_top: int) -> bool:
    """True if no block of this roof sits at or below the wall top over the walls."""
    for (x, z), col in column_extents(spec).items():
        if cheb(x - spec.cx, z - spec.cz) <= body_half and col.y_bottom <= wall_top:
            return False
    return True


def _apply_expansion(cfg: PagodaConfig, tiers: list, e: int, spacing: float) -> None:
    """Widen every storey by `e` blocks per side while every roof stays exactly
    where it is.

    Roofs keep their eave line, flare, curve (via profile_half) and height. Floor
    heights are unchanged. Each roof's inner edge moves out to the wider deck
    above it, and its brackets move out with the wall. A storey whose roof sits
    right over its walls (normally only the top one) is checked block by block:
    its wall is shortened a row if needed (the frieze fills the gap), and only if
    that is not enough is its expansion reduced. Works top-down because each
    roof's inner edge depends on the storey above it.
    """
    above = None
    for t in reversed(tiers):
        min_rows = MIN_ROWS_GROUND if t.index == 0 else MIN_ROWS_UPPER
        margin = cfg.ground_floor_margin if t.index == 0 else cfg.deck_margin
        inner_cut = -1 if t.is_top else above.floor_half
        chosen = None
        for ei in range(e, -1, -1):
            bh = (t.base_body_width - 1) // 2 + ei
            for rows in range(t.base_wall_rows, min_rows - 1, -1):
                spec = replace(t.roof, wall_half=bh, inner_cut=inner_cut)
                if _roof_clears(spec, bh, t.floor_y + rows):
                    chosen = (ei, bh, rows, spec)
                    break
            if chosen:
                break
        if chosen is None:  # cannot happen for ei = 0 with the original rows, but stay safe
            chosen = (0, (t.base_body_width - 1) // 2, t.base_wall_rows, replace(t.roof, inner_cut=inner_cut))
        ei, bh, rows, spec = chosen
        notes = []
        if rows < t.base_wall_rows:
            notes.append("wall %d->%d rows to stay under the roof" % (t.base_wall_rows, rows))
        if ei < e:
            notes.append("expansion limited to %d by the roof" % ei)
        t.expansion = ei
        t.body_half = bh
        t.body_width = 2 * bh + 1
        t.floor_half = bh + margin
        t.wall_rows = rows
        t.wall_top = t.floor_y + rows
        t.roof = spec
        t.pillar_offsets = pillar_offsets(t.body_width, spacing)
        t.expansion_note = "; ".join(notes)
        above = t


def plan_layout(cfg: PagodaConfig) -> Layout:
    """Plan the building for the configured style."""
    cfg.validate()
    if cfg.style == "tower":
        from tower_generator import plan_tower
        return plan_tower(cfg)
    return plan_pagoda_layout(cfg)


def plan_pagoda_layout(cfg: PagodaConfig) -> Layout:
    cfg.validate()
    if cfg.target_height is None:
        return _plan(cfg, 1.0)
    # 1) scale the vertical proportions, 2) let the finial absorb the last few blocks
    # The expansion never changes heights, so search on the unexpanded plan (fast)
    # and build the final layout once.
    import copy
    probe = copy.deepcopy(cfg)
    probe.interior_expansion = 0
    best = None
    for k in range(0, 121):
        vs = 0.4 + k * 0.01
        for extra in range(-3, 4):
            lay = _plan(probe, vs, extra)
            score = (abs(lay.total_height - cfg.target_height), abs(extra), abs(vs - 1.0))
            if best is None or score < best[0]:
                best = (score, vs, extra)
    return _plan(cfg, best[1], best[2])


# ----------------------------------------------------------------------
# Builders
# ----------------------------------------------------------------------

class PagodaBuilder:
    def __init__(self, cfg: PagodaConfig, layout: Optional[Layout] = None):
        self.cfg = cfg
        self.L = layout or plan_layout(cfg)
        self.pal = Palette.from_overrides(cfg.palette)
        self.grid = BlockGrid(*self.L.size)
        self.rng = random.Random(cfg.seed)
        self.roofs: dict[int, RoofResult] = {}
        self.d = cfg.detail_density

    # -- helpers ----------------------------------------------------------
    def _chance(self, p: float, *key) -> bool:
        """Deterministic per-position randomness (same result for every run and phase)."""
        h = zlib.crc32(repr((self.cfg.seed,) + key).encode()) & 0xFFFFFFFF
        return (h / 0xFFFFFFFF) < p

    def _ring_cells(self, half: int):
        """Yield (x, z, face, along, corner) for each column on a ring."""
        cx, cz = self.L.cx, self.L.cz
        for (x, z) in square_ring(cx, cz, half):
            dx, dz = x - cx, z - cz
            corner = abs(dx) == abs(dz)
            f = face_of(dx, dz)
            along = dz if f in ("east", "west") else dx
            yield x, z, f, along, corner

    # -- foundation -------------------------------------------------------
    def build_foundation(self):
        g, p, L = self.grid, self.pal, self.L
        cx, cz, fh, fhalf = L.cx, L.cz, L.foundation_height, L.foundation_half
        comp = "foundation"
        for y in range(fh):
            for x in range(cx - fhalf, cx + fhalf + 1):
                for z in range(cz - fhalf, cz + fhalf + 1):
                    a = cheb(x - cx, z - cz)
                    if y == fh - 1 and a == fhalf:
                        b = make_block(p.foundation_cap)
                    elif a == fhalf and y < fh - 1 and self._chance(0.15 * self.d, "moss", x, y, z):
                        b = make_block(p.foundation_accent)
                    else:
                        b = make_block(p.foundation)
                    g.set(x, y, z, b, comp)
        # approach stairs on all four sides
        half_w = L.stair_width // 2
        for f, (vx, vz) in DIR_VEC.items():
            sx, sz = cx + vx * fhalf, cz + vz * fhalf
            staircase(g, sx, fh - 1, sz, f, L.stair_width, fh, p.foundation_stairs, p.foundation, comp + ".stairs",
                      cheek_id=p.foundation_cap, allow=(comp,))
        # chamfered plinth: a skirt of stairs around the podium base
        if fh >= 2:
            for x, z, f, along, corner in self._ring_cells(fhalf + 1):
                if abs(along) <= half_w + 1 and not corner:
                    continue
                g.set(x, 0, z, stairs(p.foundation_stairs, OPPOSITE[f], "bottom"), comp + ".plinth", mode="keep")
        # stone lanterns (toro) on the podium corners
        if self.d >= 0.3 and fhalf - 1 > L.tiers[0].floor_half + 1:
            k = fhalf - 1
            for sx in (-1, 1):
                for sz in (-1, 1):
                    x, z = cx + sx * k, cz + sz * k
                    g.set(x, fh, z, make_block(p.foundation_cap), comp + ".toro")
                    g.set(x, fh + 1, z, slab(p.foundation_slab, "top"), comp + ".toro")
                    g.set(x, fh + 2, z, lantern(p.lantern, False), comp + ".toro")

    # -- floors -----------------------------------------------------------
    def build_floor(self, t: TierLayout):
        L, p = self.L, self.pal
        comp = "tier%d.floor" % (t.index + 1)
        rect_floor(self.grid, L.cx, L.cz, t.floor_half, t.floor_half, t.floor_y,
                   make_block(p.floor), p.floor_edge, comp, thickness=self.cfg.floor_thickness,
                   allow=("foundation",))

    # -- frame and walls ----------------------------------------------------
    def build_frame(self, t: TierLayout, details: bool):
        g, p, L = self.grid, self.pal, self.L
        comp = "tier%d" % (t.index + 1)
        offs = set(t.pillar_offsets)
        y0, y1 = t.floor_y + 1, t.wall_top
        cb_lo, cb_hi = t.centre_bay
        for x, z, f, along, corner in self._ring_cells(t.body_half):
            if corner or along in offs:
                pillar(g, x, z, y0, y1, p.pillar, comp + ".pillar")
                continue
            # top beam
            g.set(x, y1, z, log(p.beam, axis_along(f)), comp + ".beam")
            centre = cb_lo <= along <= cb_hi
            for y in range(y0, y1):
                row = y - t.floor_y  # 1-based
                b = self._wall_cell(t, f, along, row, centre, details)
                if b is not None:
                    g.set(x, y, z, b, comp + ".wall")
                if details:
                    self._wall_detail(t, x, y, z, f, along, row, centre)

    def _wall_cell(self, t: TierLayout, f: str, along: int, row: int, centre: bool, details: bool):
        p = self.pal
        rows = t.wall_rows            # last row (== rows) is the beam
        if row == 1 and not (details and centre):
            return make_block(p.wall_base)
        if not details:
            return make_block(p.wall)
        if t.index == 0:
            door_h = min(3, rows - 2)
            if centre:
                if row <= door_h:
                    return None                                    # entrance opening
                return trapdoor(p.trapdoor, f, "top", False)       # transom lip
            if rows >= 5 and row == rows - 1:
                return log(p.window_frame, axis_along(f))          # window head / tie beam
            if 2 <= row <= rows - 2:
                return make_block(p.window)
            return make_block(p.wall)
        # upper tiers
        if centre and 2 <= row <= max(2, rows - 1):
            return make_block(p.window)
        if centre and row == 1:
            return log(p.window_frame, axis_along(f))              # window sill
        return make_block(p.wall)

    def _wall_detail(self, t, x, y, z, f, along, row, centre):
        """Trapdoor panelling on the outer face of plain wall cells."""
        p, g = self.pal, self.grid
        if self.d < 0.5 or t.index == 0 or centre:
            return
        if row == 2 or (t.wall_rows > 3 and 2 <= row < t.wall_rows):
            vx, vz = DIR_VEC[f]
            # open trapdoor lying flat against the wall: panel sits opposite its facing
            g.set(x + vx, y, z + vz, trapdoor(p.trapdoor, f, "bottom", True), "tier%d.panel" % (t.index + 1),
                  mode="keep")

    def close_frieze(self, t: TierLayout):
        """Close the wall line between the top beam and whatever sits above
        (next deck, or the top roof soffit)."""
        p = self.pal
        comp = "tier%d.frieze" % (t.index + 1)
        offs = set(t.pillar_offsets)
        for x, z, f, along, corner in self._ring_cells(t.body_half):
            src = log(p.pillar, "y") if (corner or along in offs) else log(p.frieze, axis_along(f))
            fill_up_until_solid(self.grid, x, z, t.wall_top + 1, t.wall_top + 16, src, comp)

    # -- roof ---------------------------------------------------------------
    def build_roof(self, t: TierLayout):
        res = build_roof(self.grid, t.roof, self.pal, decorate_tips=self.d > 0)
        self.roofs[t.index] = res
        return res

    # -- details ----------------------------------------------------------
    def build_railing(self, t: TierLayout):
        if t.index == 0:
            return
        p, L = self.pal, self.L
        comp = "tier%d.railing" % (t.index + 1)
        railing(self.grid, L.cx, L.cz, t.floor_half, t.floor_y + 1, p.railing, comp)
        if self.d >= 0.6:
            for sx in (-1, 1):
                for sz in (-1, 1):
                    x, z = L.cx + sx * t.floor_half, L.cz + sz * t.floor_half
                    if self.grid.is_air(x, t.floor_y + 2, z) and self.grid.is_air(x, t.floor_y + 3, z):
                        self.grid.set(x, t.floor_y + 2, z, lantern(p.lantern, False), comp + ".lantern")

    def build_brackets(self, t: TierLayout):
        depth = max(1, self.cfg.roof.bracket_depth if self.d >= 0.3 else 1)
        build_eave_brackets(self.grid, t.roof, t.wall_top, t.pillar_offsets, self.pal, depth,
                            "tier%d.bracket" % (t.index + 1))

    def hang_lantern(self, x: int, y_support: int, z: int, drop: int, comp: str) -> bool:
        """Hang a lantern `drop` blocks below the support (chains in between)."""
        g, p = self.grid, self.pal
        if g.is_air(x, y_support, z):
            return False
        cells = [y_support - k for k in range(1, drop + 1)]
        if any(not g.is_air(x, y, z) for y in cells) or min(cells) < 0:
            return False
        for y in cells[:-1]:
            g.set(x, y, z, chain(p.chain, "y"), comp)
        g.set(x, cells[-1], z, lantern(p.lantern, True), comp)
        return True

    def build_lanterns(self):
        if self.d < 0.2:
            return
        L = self.L
        # wind-bell lanterns under every eave corner
        for i, res in self.roofs.items():
            for (x, yb, z, face) in res.tips:
                self.hang_lantern(x, yb, z, 2, "tier%d.lantern" % (i + 1))
        # lanterns in front of the ground-floor entrances, hung from the corbel band
        t0 = L.tiers[0]
        for f, (vx, vz) in DIR_VEC.items():
            x, z = L.cx + vx * (t0.body_half + 1), L.cz + vz * (t0.body_half + 1)
            self.hang_lantern(x, t0.wall_top, z, 1, "tier1.lantern")
        # interior lanterns around the heart pillar (ground floor)
        if len(L.tiers) > 1 and self.d >= 0.5 and not self.cfg.interiors:
            ceiling = L.tiers[1].floor_y - self.cfg.floor_thickness + 1
            for sx in (-1, 1):
                for sz in (-1, 1):
                    x, z = L.cx + 2 * sx, L.cz + 2 * sz
                    drop = max(1, ceiling - (t0.wall_top - 1))
                    self.hang_lantern(x, ceiling, z, drop, "tier1.lantern")

    def build_central_pillar(self):
        """Shinbashira: the heart pillar from the ground floor to the top roof."""
        if not self.cfg.central_pillar:
            return
        g, p, L = self.grid, self.pal, self.L
        x, z = L.cx, L.cz
        for y in range(L.tiers[0].floor_y + 1, L.peak_y):
            owner = g.owner.get((x, y, z), "")
            if owner.endswith(".roof"):
                break
            if g.is_air(x, y, z) or owner.endswith(".floor"):
                g.set(x, y, z, log(p.pillar, "y"), "core.pillar", allow=[owner])

    def build_finial(self):
        """Sorin: base, a post with stacked rings, and a lantern jewel on top."""
        if self.d <= 0:
            return
        g, p, L = self.grid, self.pal, self.L
        x, z = L.cx, L.cz
        y = L.peak_y + 1
        top = L.finial_top
        comp = "finial"
        g.set(x, y, z, make_block(p.finial_base), comp)                    # roban (dew basin)
        g.set(x, y + 1, z, slab(p.ornament_slab, "top"), comp)             # fukubachi
        post_top = top - 1
        for yy in range(y + 2, post_top + 1):
            g.set(x, yy, z, make_block(p.finial_post), comp)
            ring = yy < post_top                                        # kurin (stacked rings)
            if ring:
                for dx in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        if dx == 0 and dz == 0:
                            continue
                        g.set(x + dx, yy, z + dz, slab(p.finial_ring, "top"), comp + ".ring")
        g.set(x, top, z, lantern(p.lantern, False), comp)                  # hoju (jewel)

    # -- assembly -----------------------------------------------------------
    def build(self, phase: int = 7) -> BlockGrid:
        L = self.L
        details = phase >= 5
        if self.cfg.interiors and phase >= 7:
            pass  # interiors are added after the exterior is complete
        tiers = L.tiers if phase >= 4 else L.tiers[:1]
        self.build_foundation()
        for t in tiers:
            self.build_floor(t)
            self.build_frame(t, details)
        if phase >= 3:
            for t in tiers:
                self.build_roof(t)
        if phase >= 4:
            for t in tiers:
                self.close_frieze(t)
            self.build_central_pillar()
        if details:
            for t in tiers:
                self.build_brackets(t)
                self.build_railing(t)
            self.build_lanterns()
            self.build_finial()
        self.interior = None
        if phase >= 7 and self.cfg.interiors:
            from interior_generator import build_interiors
            self.interior = build_interiors(self, self.cfg.interior_stage)
            if not self.cfg.entities:
                self.grid.entities = []
        resolve_connections(self.grid)
        resolve_stair_shapes(self.grid)
        return self.grid


def make_builder(cfg: PagodaConfig, layout: Optional[Layout] = None):
    if cfg.style == "tower":
        from tower_generator import make_tower_builder_class
        return make_tower_builder_class(PagodaBuilder)(cfg, layout)
    return PagodaBuilder(cfg, layout)


def generate(cfg: PagodaConfig, phase: int = 7):
    b = make_builder(cfg)
    grid = b.build(phase)
    return b, grid


# ----------------------------------------------------------------------
# Expansion report
# ----------------------------------------------------------------------

def _clear_height(layout: Layout, t: TierLayout, roofs: Optional[dict], cfg: PagodaConfig) -> int:
    """Blocks of headroom from the floor surface to the ceiling, inside the walls."""
    if not t.is_top:
        nxt = layout.tiers[t.index + 1]
        return (nxt.floor_y - cfg.floor_thickness + 1) - (t.floor_y + 1)
    spec = t.roof
    lowest = min((c.y_bottom for (x, z), c in column_extents(spec).items()
                  if cheb(x - spec.cx, z - spec.cz) < t.body_half), default=None)
    return (lowest - (t.floor_y + 1)) if lowest is not None else 0


def compare_layouts(base: Layout, new: Layout) -> list[dict]:
    """Per-tier old vs new dimensions (base = interior_expansion 0)."""
    rows = []
    for t0, t in zip(base.tiers, new.tiers):
        eave_w = 2 * t.roof.eave_half + 1
        pillar_core = 1 if new.cfg.central_pillar else 0
        rows.append({
            "tier": t.index + 1,
            "body_old": t0.body_width, "body_new": t.body_width,
            "interior_old": t0.interior_width, "interior_new": t.interior_width,
            "area_old": t0.interior_width ** 2 - pillar_core, "area_new": t.interior_width ** 2 - pillar_core,
            "floor_old": 2 * t0.floor_half + 1, "floor_new": 2 * t.floor_half + 1,
            "roof_old": 2 * t0.roof.eave_half + 1, "roof_new": eave_w,
            "flare": t.roof.corner_flare,
            "overhang_old": t0.roof.eave_half - t0.body_half, "overhang_new": t.roof.eave_half - t.body_half,
            "beyond_floor_old": t0.roof.eave_half - t0.floor_half, "beyond_floor_new": t.roof.eave_half - t.floor_half,
            "rows_old": t0.wall_rows, "rows_new": t.wall_rows,
            "height_old": _clear_height(base, t0, None, base.cfg), "height_new": _clear_height(new, t, None, new.cfg),
            "pillars_old": t0.pillar_offsets, "pillars_new": t.pillar_offsets,
            "floor_y": t.floor_y, "expansion": t.expansion, "note": t.expansion_note,
        })
    return rows


def expansion_table(rows: list[dict], base: Layout, new: Layout) -> str:
    out = ["| Tier | Body (outer walls) | Usable interior | Floor area* | Floor / deck | Roof eave (unchanged) "
           "| Overhang past wall | Overhang past deck | Wall rows | Clear height | Pillars per side |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append("| %d | %d -> **%d** | %dx%d -> **%dx%d** | %d -> **%d** | %d -> **%d** | %.1f + %.1f flare | %.1f -> %.1f "
                   "| %.1f -> %.1f | %d -> %d | %d -> %d | %d -> %d |" % (
                       r["tier"], r["body_old"], r["body_new"], r["interior_old"], r["interior_old"],
                       r["interior_new"], r["interior_new"], r["area_old"], r["area_new"], r["floor_old"],
                       r["floor_new"], r["roof_new"], r["flare"], r["overhang_old"], r["overhang_new"],
                       r["beyond_floor_old"], r["beyond_floor_new"], r["rows_old"], r["rows_new"],
                       r["height_old"], r["height_new"], len(r["pillars_old"]), len(r["pillars_new"])))
    tot0 = sum(r["area_old"] for r in rows)
    tot1 = sum(r["area_new"] for r in rows)
    out.append("")
    out.append("*Usable floor area inside the walls, minus the central pillar. Total: %d -> %d blocks (+%d%%)." %
               (tot0, tot1, round(100 * (tot1 - tot0) / max(1, tot0))))
    out.append("Foundation: %dx%d -> %dx%d. Building height: %d -> %d. Region: %s -> %s." % (
        2 * base.foundation_half + 1, 2 * base.foundation_half + 1, 2 * new.foundation_half + 1,
        2 * new.foundation_half + 1, base.total_height, new.total_height,
        "x".join(map(str, base.size)), "x".join(map(str, new.size))))
    out.append("")
    out.append("Pillar positions (offsets from the centre line, same on all four sides):")
    for r in rows:
        out.append("- Tier %d: %s -> %s" % (r["tier"], r["pillars_old"], r["pillars_new"]))
    notes = [(r["tier"], r["note"]) for r in rows if r["note"]]
    if notes:
        out.append("")
        out.append("Adjustments made to keep every roof unchanged:")
        for tier, n in notes:
            out.append("- Tier %d: %s" % (tier, n))
    return "\n".join(out)
