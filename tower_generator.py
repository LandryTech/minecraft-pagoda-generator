"""Tower style: a Chinese storeyed tower (in the spirit of the Yellow Crane Tower).

Built on the pagoda engine. It reuses the same floors, timber frame, eave skirts,
brackets, balconies, materials, export and validation, and adds:

* gabled porch wings on all four sides of the ground floor (cross-shaped base),
  whose hip-and-gable roofs merge into the first eave skirt,
* small dormer gables in the middle of each face of the storey below the top,
* a hip-and-gable (xieshan / irimoya) top roof with copper ridge-end ornaments
  instead of the pagoda's pyramid and spire,
* window rows on every storey lit by lanterns hung behind the glass, and
  lanterns under the eaves at every pillar,
* a stone terrace with a balustrade, stairs on all four sides and stone lanterns,
* two detached pavilions flanking the approach in front of the terrace.

Front = south (+z). The building is mirror-symmetric left/right.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from geometry import (BlockGrid, cheb, face_of, axis_along, pillar, beam, staircase, square_ring,
                      fill_up_until_solid, resolve_connections, resolve_stair_shapes)
from materials import (DIR_VEC, OPPOSITE, make_block, slab, stairs, log, trapdoor, lantern, chain)
from roof_generator import (RoofSpec, RectRoof, CompositeRoof, build_roof, decorate_gables,
                            build_eave_brackets, column_extents, height_field, top_block_y)

PERP = {"south": (1, 0), "north": (1, 0), "east": (0, 1), "west": (0, 1)}


def _cell(cx, cz, side, along, a):
    vx, vz = DIR_VEC[side]
    px, pz = PERP[side]
    return cx + along * px + a * vx, cz + along * pz + a * vz


def _bay(offsets, along):
    """(lo, hi) along-range of the bay between the pillars around `along`."""
    lo = max(o for o in offsets if o < along) + 1
    hi = min(o for o in offsets if o > along) - 1
    return lo, hi


def _clears(spec, cx, cz, body_half, wall_top) -> bool:
    for (x, z), col in column_extents(spec).items():
        if cheb(x - cx, z - cz) <= body_half and col.y_bottom <= wall_top:
            return False
    return True


def _wing_clear(spec, cx, cz, side, ww, bh, outer, wall_top) -> bool:
    """No block of the wing roof at or below the wing wall top over the wing footprint."""
    for (x, z), col in column_extents(spec).items():
        vx, vz = DIR_VEC[side]
        px, pz = PERP[side]
        a = (x - cx) * vx + (z - cz) * vz
        b = (x - cx) * px + (z - cz) * pz
        if bh < a <= outer and abs(b) <= ww and col.y_bottom <= wall_top:
            return False
    return True


def plan_tower(cfg):
    from pagoda_generator import plan_pagoda_layout
    tc, rc = cfg.tower, cfg.roof
    L = plan_pagoda_layout(cfg)
    tiers = L.tiers
    n = len(tiers)
    t0 = tiers[0]
    bh0 = t0.body_half
    ww, D = tc.wing_half_width, tc.wing_depth
    wing_outer = bh0 + D
    T = wing_outer + 1 + tc.terrace_margin
    fh = L.foundation_height
    x_half = T + fh
    z_back = T + fh
    z_front = T + fh
    pav = []
    if tc.pavilions:
        ph = tc.pavilion_half
        plat = ph + 2
        pz_rel = T + fh + tc.pavilion_gap + plat
        reach = ph + 2.5 + rc.corner_flare + 1
        z_front = max(z_front, int(math.ceil(pz_rel + reach)) + 1)
        x_half = max(x_half, int(math.ceil(tc.pavilion_x + reach)) + 1)
        for sx in (-1, 1):
            pav.append(dict(rel=(sx * tc.pavilion_x, pz_rel), half=ph, plat=plat))
    for t in tiers:
        x_half = max(x_half, t.roof.max_half + 1)
    z_back = max(z_back, tiers[0].roof.max_half + 1)
    m = cfg.margin
    cx, cz = x_half + m, z_back + m
    L.cx, L.cz = cx, cz
    for t in tiers:
        t.roof.cx, t.roof.cz = cx, cz

    # ---- top: hip-and-gable roof instead of the pyramid
    top = tiers[-1]
    spec = RectRoof.from_config(rc, cx=cx, cz=cz, hx=top.body_half + tc.top_overhang,
                                hz=top.body_half + tc.top_overhang, eave_y=top.wall_top + 1 + rc.eave_offset,
                                rise=tc.top_rise, ridge_axis="x", setback=tc.top_setback,
                                component="tier%d.roof" % n, wall_half=top.body_half)
    while not _clears(spec, cx, cz, top.body_half, top.wall_top) and spec.rise < 30:
        spec.rise += 0.5
    top.roof = spec
    top.is_top = True

    # ---- ground storey: eave skirt + four gabled wings, merged
    if n >= 2:
        f2 = tiers[1].floor_y
        skirt = t0.roof
        wing_top = t0.wall_top - max(0, tc.wing_wall_drop)
        wing_eave = wing_top + 1 + rc.eave_offset
        rise_w = max(2.0, min(tc.wing_rise, f2 + 1 - wing_eave - 0.5))
        parts = [skirt]
        z_lo, z_hi = bh0 - 2.5, wing_outer + tc.wing_overhang
        c_rel = int(round((z_lo + z_hi) / 2.0))
        hl = z_hi - c_rel
        for side in ("south", "north", "east", "west"):
            wx, wz = _cell(cx, cz, side, 0, c_rel)
            axis = "z" if side in ("south", "north") else "x"
            hx_, hz_ = (ww + tc.wing_overhang, hl) if axis == "z" else (hl, ww + tc.wing_overhang)
            wing = RectRoof.from_config(rc, cx=wx, cz=wz, hx=hx_, hz=hz_, eave_y=wing_eave, rise=rise_w,
                                        ridge_axis=axis, setback=tc.wing_setback,
                                        component=skirt.component, wall_half=ww)
            # lift the wing eave until no roof block sits on the wing walls
            while not _wing_clear(wing, cx, cz, side, ww, bh0, wing_outer, wing_top) and wing.eave_y < wing_top + 5:
                wing.eave_y += 0.5
            parts.append(wing)
        t0.roof = CompositeRoof(parts, skirt.component)
    # ---- storey below the top: dormer gables on each face
    if tc.dormers and n >= 3:
        t = tiers[-2]
        nxt = tiers[-1]
        skirt = t.roof
        rise_d = max(1.5, min(tc.dormer_rise, nxt.floor_y + 1 - skirt.eave_y - 0.5))
        z_lo, z_hi = t.body_half - 1.5, skirt.eave_half
        c_rel = int(round((z_lo + z_hi) / 2.0))
        hl = z_hi - c_rel
        parts = [skirt]
        for side in ("south", "north", "east", "west"):
            wx, wz = _cell(cx, cz, side, 0, c_rel)
            axis = "z" if side in ("south", "north") else "x"
            hw = tc.dormer_half_width + 1.0
            hx_, hz_ = (hw, hl) if axis == "z" else (hl, hw)
            parts.append(RectRoof.from_config(rc, cx=wx, cz=wz, hx=hx_, hz=hz_, eave_y=skirt.eave_y, rise=rise_d,
                                              ridge_axis=axis, setback=1, component=skirt.component,
                                              wall_half=tc.dormer_half_width, corner_flare=0.5,
                                              corner_lift=1.0, chiwen=False))
        t.roof = CompositeRoof(parts, skirt.component)

    # ---- pavilions
    pav_wall_top = 1 + 4                      # floor at y=1, posts y=2..5
    for i, p in enumerate(pav):
        pcx, pcz = cx + p["rel"][0], cz + p["rel"][1]
        p["centre"] = (pcx, pcz)
        p["floor_y"] = 1
        p["wall_top"] = pav_wall_top
        p["roof"] = RectRoof.from_config(rc, cx=pcx, cz=pcz, hx=p["half"] + 2.5, hz=p["half"] + 2.5,
                                         eave_y=pav_wall_top + 1 + rc.eave_offset, rise=4.5, ridge_axis="z",
                                         setback=2, component="pavilion%d.roof" % (i + 1), wall_half=p["half"])
        p["entrance"] = "east" if p["rel"][0] < 0 else "west"   # open toward the approach path
        while not _clears(p["roof"], pcx, pcz, p["half"], pav_wall_top) and p["roof"].eave_y < pav_wall_top + 6:
            p["roof"].eave_y += 0.5

    if cfg.target_height:
        # no spire here: let the top roof's rise absorb the last few blocks
        for _ in range(40):
            total = top_block_y(height_field(spec)[(cx, cz)]) + 2
            if total == cfg.target_height:
                break
            step = 0.5 if total < cfg.target_height else -0.5
            if spec.rise + step < 3:
                break
            spec.rise += step
            if step < 0 and not _clears(spec, cx, cz, top.body_half, top.wall_top):
                spec.rise -= step
                break
    peak_h = height_field(spec)[(cx, cz)]
    L.peak_y = top_block_y(peak_h)
    L.finial_top = L.peak_y + 1                 # ridge-end ornaments sit one above the ridge
    L.size = (2 * x_half + 1 + 2 * m, L.finial_top + 1 + m, z_back + z_front + 1 + 2 * m)
    L.foundation_half = T
    L.style = "tower"
    L.symmetry = ("mirror_x",)
    L.min_overhang_past_deck = 2.0          # Chinese towers have tighter eaves than pagodas
    L.wings = dict(half_width=ww, outer=wing_outer, depth=D,
                   wall_top=t0.wall_top - max(0, tc.wing_wall_drop))
    L.pavilions = pav
    L.terrace = dict(half=T, height=fh)
    L.extra_roofs = {p["roof"].component: p["roof"] for p in pav}
    return L


class TowerBuilder:
    """Mixed into PagodaBuilder at import time (see make_builder)."""


def make_tower_builder_class(PagodaBuilder):
    class _TowerBuilder(PagodaBuilder):

        # ------------------------------------------------------------- walls
        def _wall_cell(self, t, f, along, row, centre, details):
            p = self.pal
            rows = t.wall_rows
            if t.index == 0 and centre and details:
                if row <= min(3, rows - 2):
                    return None
                if row == min(3, rows - 2) + 1:
                    return trapdoor(p.trapdoor, f, "top", False)
                return make_block(p.wall)
            if row == 1:
                return make_block(p.wall_base)
            if not details:
                return make_block(p.wall)
            if row == rows - 1:
                return log(p.window_frame, axis_along(f))
            if 2 <= row <= rows - 2:
                lo, hi = _bay(t.pillar_offsets, along)
                return self._window_cell(f, along - lo, hi - lo + 1, row - 2, rows - 3)
            return make_block(p.wall)

        def _window_cell(self, f, col, width, row, height):
            """Infill of one cell of a window opening.

            f: outward face of the wall; col/row: 0-based position inside the
            opening (col counts from the west end on north/south walls and from
            the north end on east/west walls); width/height: opening size.
            Panels are open trapdoors flush with the outer face of the wall.
            """
            p = self.pal
            style = self.cfg.tower.window_style
            flush = OPPOSITE[f]                      # open trapdoor panel lies opposite its facing
            if style == "koshi":
                return trapdoor(p.window_koshi, flush, "bottom", True)
            if style == "shoji":
                if row == 0 and height >= 4:
                    return trapdoor(p.window_kickboard, flush, "bottom", True)
                return trapdoor(p.window_shoji, flush, "bottom", True)
            if style == "shitomido":
                if row == 0 and height >= 4:
                    return trapdoor(p.window_kickboard, flush, "bottom", True)
                return trapdoor(p.window_lattice, flush, "bottom", True)
            return make_block(p.window)

        def _wall_detail(self, *a, **k):
            return

        # --------------------------------------------------------- foundation
        def build_foundation(self):
            g, p, L = self.grid, self.pal, self.L
            tc = self.cfg.tower
            cx, cz, T, fh = L.cx, L.cz, L.terrace["half"], L.terrace["height"]
            comp = "terrace"
            for y in range(fh):
                for x in range(cx - T, cx + T + 1):
                    for z in range(cz - T, cz + T + 1):
                        a = cheb(x - cx, z - cz)
                        if a == T and y < fh - 1 and self._chance(0.12 * self.d, "moss", x, y, z):
                            b = make_block(p.foundation_accent)
                        elif y == fh - 1:
                            b = make_block(p.terrace_top)
                        else:
                            b = make_block(p.foundation)
                        g.set(x, y, z, b, comp)
            widths = {"south": tc.front_stair_width, "north": tc.side_stair_width,
                      "east": tc.side_stair_width, "west": tc.side_stair_width}
            for f, (vx, vz) in DIR_VEC.items():
                staircase(g, cx + vx * T, fh - 1, cz + vz * T, f, widths[f], fh, p.foundation_stairs, p.foundation,
                          comp + ".stairs", cheek_id=p.foundation, allow=(comp,))
            # balustrade with stone lanterns at the corners and beside every stair
            gaps = set()
            for f, w in widths.items():
                for b in range(-(w // 2) - 1, w // 2 + 2):
                    gaps.add(_cell(cx, cz, f, b, T)[0:2])
            posts = set()
            for f, w in widths.items():
                for s in (-1, 1):
                    posts.add(_cell(cx, cz, f, s * (w // 2 + 2), T))
            for sx in (-1, 1):
                for sz in (-1, 1):
                    posts.add((cx + sx * T, cz + sz * T))
            for (x, z) in square_ring(cx, cz, T):
                if (x, z) in gaps:
                    continue
                g.set(x, fh, z, make_block(p.terrace_wall), comp + ".balustrade")
                if (x, z) in posts and self.d >= 0.3:
                    g.set(x, fh + 1, z, make_block(p.terrace_wall), comp + ".balustrade")
                    g.set(x, fh + 2, z, lantern(p.lantern, False), comp + ".lantern")

        # --------------------------------------------------------------- wings
        def build_wings(self, details):
            g, p, L = self.grid, self.pal, self.L
            if len(L.tiers) < 2:
                return
            t0 = L.tiers[0]
            ww, wo, bh = L.wings["half_width"], L.wings["outer"], t0.body_half
            fy = t0.floor_y
            wtop = L.wings["wall_top"]
            rows = wtop - fy
            cx, cz = L.cx, L.cz
            front_pillars = {-ww, -2, 2, ww}
            for side in ("south", "north", "east", "west"):
                comp = "wing.%s" % side
                # floor with a defined edge
                for b in range(-ww - 1, ww + 2):
                    for a in range(bh + 1, wo + 2):
                        x, z = _cell(cx, cz, side, b, a)
                        edge = abs(b) == ww + 1 or a == wo + 1
                        blk = log(p.floor_edge, axis_along(side) if a == wo + 1 else
                                  ("x" if side in ("east", "west") else "z")) if edge else make_block(p.floor)
                        g.set(x, fy, z, blk, comp + ".floor", mode="keep")
                # walls
                cells = [(b, wo) for b in range(-ww, ww + 1)] + [(s * ww, a) for s in (-1, 1)
                                                                  for a in range(bh + 1, wo)]
                for (b, a) in cells:
                    x, z = _cell(cx, cz, side, b, a)
                    on_front = a == wo
                    if on_front:
                        wall_face = side
                    elif side in ("south", "north"):
                        wall_face = "east" if b > 0 else "west"
                    else:
                        wall_face = "south" if b > 0 else "north"
                    is_pillar = (on_front and b in front_pillars) or (not on_front and a in (bh + 1, wo)) or \
                        (abs(b) == ww and a == wo)
                    if is_pillar:
                        pillar(g, x, z, fy + 1, wtop, p.pillar, comp + ".pillar")
                        continue
                    g.set(x, wtop, z, log(p.beam, axis_along(wall_face)), comp + ".beam")
                    door = on_front and abs(b) <= 1
                    for y in range(fy + 1, wtop):
                        row = y - fy
                        if door and details:
                            if row <= 3:
                                continue
                            blk = trapdoor(p.trapdoor, side, "top", False) if row == 4 else make_block(p.wall)
                        elif row == 1:
                            blk = make_block(p.wall_base)
                        elif not details:
                            blk = make_block(p.wall)
                        elif row == rows - 1:
                            blk = log(p.window_frame, axis_along(wall_face))
                        elif 2 <= row <= rows - 2:
                            if on_front:
                                lo, hi = _bay(sorted(front_pillars), b)
                                col, width = b - lo, hi - lo + 1
                            else:
                                col, width = a - (bh + 2), (wo - 1) - (bh + 2) + 1
                                # side walls run outward; count from the low end of the world axis
                                lo_world = _cell(cx, cz, side, b, bh + 2)
                                hi_world = _cell(cx, cz, side, b, wo - 1)
                                axis_i = 0 if wall_face in ("north", "south") else 1
                                if hi_world[axis_i] < lo_world[axis_i]:
                                    col = width - 1 - col
                            blk = self._window_cell(wall_face, col, width, row - 2, rows - 3)
                        else:
                            blk = make_block(p.wall)
                        g.set(x, y, z, blk, comp + ".wall")
                self._wing_cells = getattr(self, "_wing_cells", {})
                self._wing_cells[side] = cells

        def close_wing_friezes(self):
            g, p, L = self.grid, self.pal, self.L
            t0 = L.tiers[0]
            wtop = L.wings["wall_top"]
            for side, cells in getattr(self, "_wing_cells", {}).items():
                for (b, a) in cells:
                    x, z = _cell(L.cx, L.cz, side, b, a)
                    owner = g.owner.get((x, wtop, z), "")
                    src = log(p.pillar, "y") if owner.endswith(".pillar") else make_block(p.frieze) \
                        if not p.frieze.endswith("_log") else log(p.frieze, "y")
                    fill_up_until_solid(g, x, z, wtop + 1, wtop + 12, src, "wing.%s.frieze" % side)

        def build_wing_brackets(self):
            g, p, L = self.grid, self.pal, self.L
            t0 = L.tiers[0]
            ww, wo, bh = L.wings["half_width"], L.wings["outer"], t0.body_half
            for side in ("south", "north", "east", "west"):
                ring = [(b, wo + 1, OPPOSITE[side]) for b in range(-ww - 1, ww + 2)]
                for s in (-1, 1):
                    inward = None
                    for a in range(bh + 1, wo + 1):
                        x0, z0 = _cell(L.cx, L.cz, side, s * (ww + 1), a)
                        xi, zi = _cell(L.cx, L.cz, side, s * ww, a)
                        d = (xi - x0, zi - z0)
                        inward = [k for k, v in DIR_VEC.items() if v == d][0]
                        ring.append((s * (ww + 1), a, inward))
                for (b, a, facing) in ring:
                    x, z = _cell(L.cx, L.cz, side, b, a)
                    first = [True]

                    def src(xx, yy, zz, facing=facing, first=first):
                        if first[0]:
                            first[0] = False
                            return stairs(p.bracket_stairs, facing, "top")
                        return make_block(p.wall)
                    fill_up_until_solid(g, x, z, L.wings["wall_top"], L.wings["wall_top"] + 12, src,
                                        "wing.%s.bracket" % side)

        def entry_steps(self):
            g, p, L = self.grid, self.pal, self.L
            t0 = L.tiers[0]
            y = t0.floor_y
            a = L.wings["outer"] + 2
            for side in ("south", "north", "east", "west"):
                for b in (-1, 0, 1):
                    x, z = _cell(L.cx, L.cz, side, b, a)
                    if g.is_air(x, y, z) and not g.is_air(x, y - 1, z):
                        g.set(x, y, z, slab(p.foundation_slab, "bottom"), "wing.%s.steps" % side)

        # ---------------------------------------------------------------- roofs
        def build_roof(self, t):
            res = build_roof(self.grid, t.roof, self.pal, decorate_tips=self.d > 0)
            decorate_gables(self.grid, t.roof, res, self.pal)
            self.roofs[t.index] = res
            return res

        def build_brackets(self, t):
            spec = getattr(t.roof, "core", t.roof)
            depth = max(1, self.cfg.roof.bracket_depth if self.d >= 0.3 else 1)
            build_eave_brackets(self.grid, spec, t.wall_top, t.pillar_offsets, self.pal, depth,
                                "tier%d.bracket" % (t.index + 1))

        # --------------------------------------------------------------- lights
        def build_tower_lights(self):
            g, p, L = self.grid, self.pal, self.L
            tc = self.cfg.tower
            cx, cz = L.cx, L.cz
            for t in L.tiers:
                offs = t.pillar_offsets
                comp = "tier%d.light" % (t.index + 1)
                for side in ("south", "north", "east", "west"):
                    # lanterns hung behind the middle of every window bay
                    if tc.window_lights:
                        for k in range(len(offs) - 1):
                            mid = (offs[k] + offs[k + 1]) // 2
                            if t.index == 0 and abs(mid) <= 1:
                                continue
                            x, z = _cell(cx, cz, side, mid, t.body_half - 1)
                            target = t.floor_y + max(3, t.wall_rows // 2 + 1)
                            self._hang_from_above(x, target, z, comp)
                    # lanterns under the eave in front of every pillar
                    if tc.eave_lanterns:
                        for o in offs[1:-1]:
                            x, z = _cell(cx, cz, side, o, t.body_half + 1)
                            if not g.is_air(x, t.wall_top, z) and g.is_air(x, t.wall_top - 1, z):
                                g.set(x, t.wall_top - 1, z, lantern(p.lantern, True), comp)

        def _hang_from_above(self, x, y_lantern, z, comp):
            g, p = self.grid, self.pal
            top = None
            for y in range(y_lantern + 1, self.grid.size[1]):
                if not g.is_air(x, y, z):
                    top = y
                    break
            if top is None or any(not g.is_air(x, y, z) for y in range(y_lantern, top)):
                return False
            for y in range(y_lantern + 1, top):
                g.set(x, y, z, chain(p.chain, "y"), comp)
            g.set(x, y_lantern, z, lantern(p.lantern, True), comp)
            return True

        # ------------------------------------------------------------ pavilions
        def build_pavilions(self, details):
            g, p, L = self.grid, self.pal, self.L
            for i, pv in enumerate(L.pavilions):
                comp = "pavilion%d" % (i + 1)
                pcx, pcz = pv["centre"]
                h, plat, fy, wt = pv["half"], pv["plat"], pv["floor_y"], pv["wall_top"]
                for x in range(pcx - plat, pcx + plat + 1):
                    for z in range(pcz - plat, pcz + plat + 1):
                        a = cheb(x - pcx, z - pcz)
                        g.set(x, 0, z, make_block(p.foundation), comp + ".base")
                        if a <= h + 1:
                            edge = a == h + 1
                            blk = log(p.floor_edge, "x" if abs(z - pcz) == h + 1 and abs(x - pcx) != h + 1 else "z") \
                                if edge else make_block(p.floor)
                        else:
                            blk = make_block(p.terrace_top)
                        g.set(x, fy, z, blk, comp + ".floor")
                ent = pv["entrance"]
                staircase(g, pcx + DIR_VEC[ent][0] * plat, fy, pcz + DIR_VEC[ent][1] * plat, ent, 3, 2,
                          p.foundation_stairs, p.foundation, comp + ".stairs", allow=(comp + ".base",))
                posts = [(sx * h, sz * h) for sx in (-1, 1) for sz in (-1, 1)] + \
                        [(0, h), (0, -h), (h, 0), (-h, 0)]
                for (dx, dz) in posts:
                    pillar(g, pcx + dx, pcz + dz, fy + 1, wt, p.pillar, comp + ".pillar")
                # beams between the posts, low railings except on the entrance side
                for (x, z) in square_ring(pcx, pcz, h):
                    dx, dz = x - pcx, z - pcz
                    if (dx, dz) in posts:
                        continue
                    f = face_of(dx, dz)
                    g.set(x, wt, z, log(p.beam, axis_along(f)), comp + ".beam")
                    if f != ent:
                        g.set(x, fy + 1, z, make_block(p.railing), comp + ".railing")
                res = build_roof(g, pv["roof"], p, decorate_tips=self.d > 0)
                decorate_gables(g, pv["roof"], res, p)
                spec = pv["roof"]
                build_eave_brackets(g, spec, wt, [-h, 0, h], p, 1, comp + ".bracket")
                for (x, z) in square_ring(pcx, pcz, h):
                    fill_up_until_solid(g, x, z, wt + 1, wt + 10, log(p.frieze, "y") if p.frieze.endswith("_log")
                                        else make_block(p.frieze), comp + ".frieze")
                if details and self.d >= 0.2:
                    for (x, yb, z, face) in res.tips:
                        self.hang_lantern(x, yb, z, 2, comp + ".lantern")
                    self._hang_from_above(pcx, wt - 1, pcz, comp + ".lantern")

        # ------------------------------------------------------------- assembly
        def build(self, phase: int = 7):
            L = self.L
            details = phase >= 5
            tiers = L.tiers if phase >= 4 else L.tiers[:1]
            self.build_foundation()
            for t in tiers:
                self.build_floor(t)
                self.build_frame(t, details)
            self.build_wings(details)
            if phase >= 3:
                for t in tiers:
                    self.build_roof(t)
            if phase >= 4:
                for t in tiers:
                    self.close_frieze(t)
                self.close_wing_friezes()
                self.build_central_pillar()
            if details:
                for t in tiers:
                    self.build_brackets(t)
                    self.build_railing(t)
                self.build_wing_brackets()
                self.build_lanterns()
                self.build_tower_lights()
                self.entry_steps()
            if phase >= 3 and self.cfg.tower.pavilions:
                self.build_pavilions(details)
            self.interior = None
            resolve_connections(self.grid)
            resolve_stair_shapes(self.grid)
            return self.grid

    return _TowerBuilder
