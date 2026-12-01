"""Geometry and schematic validation.

Each check returns findings with a severity:
    error   - the schematic is wrong or would look broken in game
    warning - legal, but outside the design targets
"""
from __future__ import annotations

from collections import deque, Counter
from dataclasses import dataclass, field

from geometry import BlockGrid, cheb, face_of, square_ring, axis_along
from materials import (check_state, is_stairs, is_full_cube, is_copper, is_unwaxed_copper, OPPOSITE, DIR_VEC,
                       HORIZONTAL)

ERROR, WARNING, INFO = "error", "warning", "info"


@dataclass
class Finding:
    check: str
    severity: str
    message: str


@dataclass
class ValidationReport:
    findings: list = field(default_factory=list)
    passed: list = field(default_factory=list)

    def add(self, check, severity, message):
        self.findings.append(Finding(check, severity, message))

    def ok(self, check, message=""):
        self.passed.append((check, message))

    @property
    def errors(self):
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def warnings(self):
        return [f for f in self.findings if f.severity == WARNING]

    @property
    def valid(self) -> bool:
        return not self.errors

    def text(self, max_per_check: int = 5) -> str:
        lines = ["Validation: %s (%d passed, %d errors, %d warnings)" %
                 ("PASS" if self.valid else "FAIL", len(self.passed), len(self.errors), len(self.warnings))]
        for check, msg in self.passed:
            lines.append("  [ok] %s%s" % (check, (": " + msg) if msg else ""))
        shown = Counter()
        for f in self.findings:
            shown[f.check] += 1
            if shown[f.check] <= max_per_check:
                lines.append("  [%s] %s: %s" % ("!!" if f.severity == ERROR else "--", f.check, f.message))
        for check, n in shown.items():
            if n > max_per_check:
                lines.append("       ... %d more for %s" % (n - max_per_check, check))
        return "\n".join(lines)


def _solid_support(b) -> bool:
    return b is not None and (is_full_cube(b) or b.id.endswith(("_slab", "_stairs", "_fence", "chain", "_log")))


# ----------------------------------------------------------------------
def check_bounds(grid: BlockGrid, rep: ValidationReport):
    name = "out-of-bounds placement"
    if grid.out_of_bounds:
        for p, comp in grid.out_of_bounds[:20]:
            rep.add(name, ERROR, "%s tried to place at %s outside region %s" % (comp, p, grid.size))
    else:
        rep.ok(name, "all %d blocks inside %s" % (len(grid), "x".join(map(str, grid.size))))


def check_block_states(grid: BlockGrid, rep: ValidationReport):
    name = "block ids and states (1.20.1)"
    bad = 0
    for b in set(grid.blocks.values()):
        probs = check_state(b.id, b.prop_dict)
        for pr in probs:
            rep.add(name, ERROR, pr)
            bad += 1
    if not bad:
        rep.ok(name, "%d distinct states, all valid and complete" % len(set(grid.blocks.values())))


def check_directional(grid: BlockGrid, layout, rep: ValidationReport):
    name = "directional properties"
    n_err = 0
    cx, cz = layout.cx, layout.cz
    roof_specs = {getattr(t.roof, "component", ""): t.roof for t in layout.tiers}
    roof_specs.update(getattr(layout, "extra_roofs", {}))
    for (x, y, z), b in grid.items():
        comp = grid.owner.get((x, y, z), "")
        sid = b.id
        if is_stairs(b) and comp.endswith(".roof"):
            spec = roof_specs.get(comp)
            facing = b.get("facing")
            if spec is None:
                f = face_of(x - cx, z - cz)
                hip = abs(x - cx) == abs(z - cz)
            else:
                if hasattr(spec, "height_field_abs") and not spec.owner:
                    spec.height_field_abs()
                f = spec.face(x - spec.cx, z - spec.cz)
                hip = spec.is_hip(x - spec.cx, z - spec.cz)
            # upturned corner tips and ridge-end ornaments point outward
            ok = f is None or facing == OPPOSITE[f] or hip or not grid.owner.get((x, y - 1, z), "") == comp
            if not ok:
                n_err += 1
                rep.add(name, ERROR, "roof stair at %s faces %s, expected %s" % ((x, y, z), facing, OPPOSITE[f]))
        elif sid.endswith("_log") and (".pillar" in comp or comp == "core.pillar"):
            if b.get("axis") != "y":
                n_err += 1
                rep.add(name, ERROR, "pillar at %s has axis=%s" % ((x, y, z), b.get("axis")))
        elif sid.endswith("_log") and comp.endswith(".beam") and comp.startswith("tier"):
            f = face_of(x - cx, z - cz)
            if b.get("axis") != axis_along(f):
                n_err += 1
                rep.add(name, ERROR, "beam at %s runs across the wall (axis=%s)" % ((x, y, z), b.get("axis")))
        elif sid == "minecraft:lantern":
            if b.get("hanging") == "true":
                above = grid.get(x, y + 1, z)
                if not _solid_support(above):
                    n_err += 1
                    rep.add(name, ERROR, "hanging lantern at %s has nothing above" % ((x, y, z),))
            else:
                below = grid.get(x, y - 1, z)
                if below is None or below.id.endswith("_stairs") or (below.id.endswith("_slab") and below.get("type") == "bottom"):
                    n_err += 1
                    rep.add(name, ERROR, "standing lantern at %s lacks a full top face below" % ((x, y, z),))
        elif sid == "minecraft:chain" and b.get("axis") == "y":
            if grid.get(x, y + 1, z) is None:
                n_err += 1
                rep.add(name, ERROR, "chain at %s is not attached above" % ((x, y, z),))
        elif sid.endswith("_trapdoor") and b.get("open") == "true":
            vx, vz = DIR_VEC[OPPOSITE[b.get("facing")]]
            behind = grid.get(x + vx, y, z + vz)
            # a window screen panel stands in the wall plane, held by its neighbours in that plane
            px, pz = (1, 0) if vx == 0 else (0, 1)
            in_screen = grid.get(x + px, y, z + pz) is not None and grid.get(x - px, y, z - pz) is not None
            if behind is None and not in_screen:
                n_err += 1
                rep.add(name, ERROR, "open trapdoor at %s is not against a block" % ((x, y, z),))
    if not n_err:
        rep.ok(name, "stairs, logs, lanterns, chains and trapdoors oriented correctly")


def check_overlaps(grid: BlockGrid, rep: ValidationReport):
    name = "overlapping components"
    if grid.overlaps:
        for o in grid.overlaps[:20]:
            rep.add(name, ERROR, "%s overwrote %s at %s (%s -> %s)" % (o.new_component, o.old_component, o.pos,
                                                                         o.old_block, o.new_block))
        if len(grid.overlaps) > 20:
            rep.add(name, ERROR, "... %d overlaps total" % len(grid.overlaps))
    else:
        rep.ok(name, "no component overwrote another unexpectedly")


def check_floors(grid: BlockGrid, layout, rep: ValidationReport):
    name = "floor alignment"
    n_err = 0
    prev = None
    for t in layout.tiers:
        y = t.floor_y
        missing = 0
        for x in range(layout.cx - t.floor_half, layout.cx + t.floor_half + 1):
            for z in range(layout.cz - t.floor_half, layout.cz + t.floor_half + 1):
                if grid.get(x, y, z) is None and (x, y, z) not in getattr(grid, "openings", set()):
                    missing += 1
        if missing:
            n_err += 1
            rep.add(name, ERROR, "tier %d floor at y=%d has %d holes" % (t.index + 1, y, missing))
        if prev is not None:
            if y <= prev.wall_top:
                n_err += 1
                rep.add(name, ERROR, "tier %d floor (y=%d) is not above tier %d walls (top y=%d)" %
                        (t.index + 1, y, prev.index + 1, prev.wall_top))
            # the lower roof just outside this deck must not rise above the deck surface
            res_ring = t.floor_half + 1
            for (x, z) in square_ring(layout.cx, layout.cz, res_ring):
                if abs(x - layout.cx) == abs(z - layout.cz):
                    continue  # hip ridges end against the deck corner by design (ridge-end tile)
                own = getattr(prev.roof, "owner", None)
                if own and own.get((x, z)) is not getattr(prev.roof, "core", None):
                    continue  # a gabled wing or dormer ridge may meet the deck edge
                lower_roof = "tier%d.roof" % (prev.index + 1)
                top = max((yy for yy in range(y - 8, y + 4) if grid.owner.get((x, yy, z), "") == lower_roof),
                          default=None)
                if top is not None and top > y:
                    n_err += 1
                    rep.add(name, ERROR, "tier %d roof pokes above the tier %d deck at %s" %
                            (prev.index + 1, t.index + 1, (x, top, z)))
                    break
            if t.floor_half > prev.roof.eave_half:
                n_err += 1
                rep.add(name, ERROR, "tier %d deck wider than the roof below" % (t.index + 1))
        prev = t
    if not n_err:
        rep.ok(name, "%d floors complete, level, centred and stacked" % len(layout.tiers))


def _components(cells: set, diag: bool = True) -> list:
    if diag:
        nbrs = [(dx, dy, dz) for dx in (-1, 0, 1) for dy in (-1, 0, 1) for dz in (-1, 0, 1) if (dx, dy, dz) != (0, 0, 0)]
    else:
        nbrs = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    seen, comps = set(), []
    for s in cells:
        if s in seen:
            continue
        comp, q = [], deque([s])
        seen.add(s)
        while q:
            p = q.popleft()
            comp.append(p)
            for d in nbrs:
                n = (p[0] + d[0], p[1] + d[1], p[2] + d[2])
                if n in cells and n not in seen:
                    seen.add(n)
                    q.append(n)
        comps.append(comp)
    return comps


def check_roofs(grid: BlockGrid, layout, rep: ValidationReport):
    name = "roof sections"
    n_err = 0
    for t in layout.tiers:
        comp = "tier%d.roof" % (t.index + 1)
        cells = {p for p, c in grid.owner.items() if c == comp}
        if not cells:
            n_err += 1
            rep.add(name, ERROR, "tier %d has no roof" % (t.index + 1))
            continue
        parts = _components(cells)
        if len(parts) != 1:
            n_err += 1
            rep.add(name, ERROR, "tier %d roof is split into %d disconnected pieces" % (t.index + 1, len(parts)))
        xs = [p[0] for p in cells]
        span = (max(xs) - min(xs) + 1)
        floor_w = 2 * t.floor_half + 1
        if span <= floor_w:
            n_err += 1
            rep.add(name, ERROR, "tier %d roof (%d) does not overhang its floor (%d)" % (t.index + 1, span, floor_w))
        past_deck = t.roof.eave_half - t.floor_half
        if past_deck < getattr(layout, "min_overhang_past_deck", 4.0):
            rep.add(name, WARNING, "tier %d eave reaches only %.1f blocks past its floor/deck edge "
                                   "(under 4 starts to look shallow)" % (t.index + 1, past_deck))
        # roof must touch the building (deck above or the tier's own wall / frieze / brackets)
        touching = False
        for (x, y, z) in cells:
            for dx, dy, dz in ((1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)):
                o = grid.owner.get((x + dx, y + dy, z + dz), "")
                if o and o != comp and not o.startswith(comp):
                    touching = True
                    break
            if touching:
                break
        if not touching:
            n_err += 1
            rep.add(name, ERROR, "tier %d roof floats free of the structure" % (t.index + 1))
    if not n_err:
        rep.ok(name, "%d roofs, each one connected piece, overhanging and attached" % len(layout.tiers))


def check_pillars(grid: BlockGrid, layout, rep: ValidationReport):
    name = "support pillars"
    missing = 0
    total = 0
    for t in layout.tiers:
        offs = set(t.pillar_offsets)
        for (x, z) in square_ring(layout.cx, layout.cz, t.body_half):
            dx, dz = x - layout.cx, z - layout.cz
            f = face_of(dx, dz)
            along = dz if f in ("east", "west") else dx
            if not (abs(dx) == abs(dz) or along in offs):
                continue
            total += 1
            for y in range(t.floor_y + 1, t.wall_top + 1):
                b = grid.get(x, y, z)
                if b is None or not b.id.endswith("_log") or b.get("axis") != "y":
                    missing += 1
                    rep.add(name, ERROR, "tier %d pillar at (%d, %d) broken at y=%d" % (t.index + 1, x, z, y))
                    break
    if not missing:
        rep.ok(name, "%d pillars continuous from floor to beam" % total)


def check_connectivity(grid: BlockGrid, rep: ValidationReport):
    name = "structural connectivity"
    cells = set(grid.blocks)
    parts = _components(cells)
    grounded = [p for p in parts if min(c[1] for c in p) == 0]
    floating = [p for p in parts if min(c[1] for c in p) > 0]
    if floating:
        for p in floating[:10]:
            rep.add(name, ERROR, "%d floating block(s) near %s (%s)" % (len(p), p[0], grid.owner.get(p[0])))
    else:
        rep.ok(name, "every block connects to the ground (%d grounded piece%s)" % (len(grounded),
                                                                                   "" if len(grounded) == 1 else "s"))


def check_dimensions(grid: BlockGrid, layout, rep: ValidationReport, complete: bool = True):
    name = "schematic dimensions"
    if grid.size != layout.size:
        rep.add(name, ERROR, "grid %s != layout %s" % (grid.size, layout.size))
        return
    bb = grid.bbox()
    (x0, y0, z0), (x1, y1, z1) = bb
    w, h, l = x1 - x0 + 1, y1 + 1, z1 - z0 + 1
    if y0 != 0:
        rep.add(name, ERROR, "build does not start at y=0 (lowest block y=%d)" % y0)
    if complete and h != layout.total_height:
        rep.add(name, ERROR, "height %d != planned %d" % (h, layout.total_height))
    cfg = layout.cfg
    if complete and cfg.tiers == 5 and cfg.base_width == 17:
        if not (35 <= h <= 42):
            rep.add(name, WARNING, "height %d outside the 35-42 target" % h)
        if max(w, l) > 52:
            rep.add(name, WARNING, "footprint %dx%d larger than ~50x50" % (w, l))
    fw = 2 * layout.foundation_half + 1
    rep.ok(name, "region %s, build %dx%dx%d (W x H x L), foundation %dx%d" %
           ("x".join(map(str, grid.size)), w, h, l, fw, fw))


def _is_interior(layout, x, y, z) -> bool:
    """Inside a storey's walls (rooms, stairs, elevator): excluded from the exterior symmetry checks."""
    for i, t in enumerate(layout.tiers):
        top = layout.tiers[i + 1].floor_y if i + 1 < len(layout.tiers) else layout.peak_y
        if t.floor_y <= y < top:
            return cheb(x - layout.cx, z - layout.cz) < t.body_half
    return False


def _exterior_cells(grid, layout):
    return {p for p, c in grid.owner.items()
            if not c.startswith(("interior", "transport")) and not _is_interior(layout, *p)}


def check_symmetry(grid: BlockGrid, layout, rep: ValidationReport):
    name = "symmetry"
    cells = _exterior_cells(grid, layout)
    cx, cz = layout.cx, layout.cz
    rot = {(cx - (z - cz), y, cz + (x - cx)) for (x, y, z) in cells}
    mirror = {(2 * cx - x, y, z) for (x, y, z) in cells}
    m = len(cells & mirror) / len(cells)
    if getattr(layout, "symmetry", ("rot90", "mirror_x")) == ("mirror_x",):
        if m < 0.99:
            rep.add(name, WARNING, "left/right mirror symmetry %.1f%%" % (100 * m))
        else:
            rep.ok(name, "left/right mirror symmetry %.1f%% (tower style is symmetric left/right)" % (100 * m))
        return
    r = len(cells & rot) / len(cells)
    if r < 0.99 or m < 0.99:
        rep.add(name, WARNING, "shape symmetry rot90 %.1f%%, mirror %.1f%%" % (100 * r, 100 * m))
    else:
        rep.ok(name, "shape symmetry rot90 %.1f%%, mirror %.1f%%" % (100 * r, 100 * m))


def _roof_columns(grid: BlockGrid, comp: str) -> dict:
    """(x, z) -> sorted list of y owned by one roof component."""
    cols = {}
    for (x, y, z), c in grid.owner.items():
        if c == comp:
            cols.setdefault((x, z), []).append(y)
    for v in cols.values():
        v.sort()
    return cols


def check_materials(grid: BlockGrid, layout, rep: ValidationReport, palette=None):
    """Material rules: waxed copper only, copper used sparingly, dark roof surfaces."""
    name = "materials"
    n_err = 0
    counts = grid.counts()
    for bid, n in counts.items():
        if is_unwaxed_copper(bid):
            n_err += 1
            rep.add(name, ERROR, "%d x %s will oxidise in game; use the waxed variant" % (n, bid))
    copper = sum(n for bid, n in counts.items() if is_copper(bid))
    share = copper / max(1, len(grid))
    if share > 0.01:
        rep.add(name, WARNING, "copper is %.1f%% of all blocks (aim for under 1%%)" % (100 * share))
    msg = ["copper %d blocks (%.2f%%)" % (copper, 100 * share)]
    if palette is not None:
        surface_ids = {palette.roof_block, palette.roof_stairs, palette.roof_slab,
                       palette.trim_block, palette.trim_stairs, palette.trim_slab}
        tops = Counter()
        for t in layout.tiers:
            for (x, z), ys in _roof_columns(grid, "tier%d.roof" % (t.index + 1)).items():
                tops[grid.get(x, ys[-1], z).id] += 1
        total = sum(tops.values())
        main = sum(n for bid, n in tops.items() if bid in surface_ids)
        frac = main / max(1, total)
        if total and frac < 0.7:
            rep.add(name, WARNING, "roof surface material is only %.0f%% of roof tops" % (100 * frac))
        msg.append("roof surface material %.0f%% of roof tops" % (100 * frac))
    if not n_err:
        rep.ok(name, ", ".join(msg))


def check_undersides(grid: BlockGrid, layout, rep: ValidationReport):
    """The lowest block of each roof column (the soffit) must only be visible from
    below, never as a step riser on top of the roof."""
    name = "roof undersides"
    exposed = 0
    for t in layout.tiers:
        comp = "tier%d.roof" % (t.index + 1)
        cols = _roof_columns(grid, comp)
        for (x, z), ys in cols.items():
            if len(ys) < 2:
                continue  # thin eave rim: no separate underside block
            yb = ys[0]
            for vx, vz in DIR_VEC.values():
                n = cols.get((x + vx, z + vz))
                if not n or n[-1] > yb:
                    continue
                nb = grid.get(x + vx, yb, z + vz)
                if nb is None or (nb.id.endswith("_slab") and nb.get("type") == "bottom"):
                    exposed += 1
                    if exposed <= 5:
                        rep.add(name, ERROR, "%s underside at %s shows above the roof surface" % (comp, (x, yb, z)))
    if not exposed:
        rep.ok(name, "soffit blocks face downward only")


def check_material_symmetry(grid: BlockGrid, layout, rep: ValidationReport):
    """Decorative and structural materials match under 90-degree rotation (pagoda) or
    left/right mirroring (tower). The foundation / terrace is skipped: its moss
    scatter is random by design."""
    name = "material symmetry"
    cx, cz = layout.cx, layout.cz
    same = total = 0
    ext = _exterior_cells(grid, layout)
    for (x, y, z), b in grid.items():
        if grid.owner.get((x, y, z), "").startswith(("foundation", "terrace")) or (x, y, z) not in ext:
            continue
        total += 1
        if getattr(layout, "symmetry", None) == ("mirror_x",):
            o = grid.get(2 * cx - x, y, z)
        else:
            o = grid.get(cx - (z - cz), y, cz + (x - cx))
        if o is not None and o.id == b.id:
            same += 1
    r = same / max(1, total)
    if r < 0.995:
        rep.add(name, WARNING, "materials match under rotation for only %.1f%% of blocks" % (100 * r))
    else:
        rep.ok(name, "%.1f%% of blocks match under %s" % (100 * r, "left/right mirroring" if getattr(
            layout, "symmetry", None) == ("mirror_x",) else "90-degree rotation"))


def validate(grid: BlockGrid, layout, full: bool = True, complete: bool = True, palette=None) -> ValidationReport:
    """full: run the whole-building checks (needs all tiers).
    complete: the build includes the finial, so total height can be checked."""
    rep = ValidationReport()
    check_bounds(grid, rep)
    check_block_states(grid, rep)
    check_directional(grid, layout, rep)
    check_overlaps(grid, rep)
    check_materials(grid, layout, rep, palette)
    check_dimensions(grid, layout, rep, complete)
    if full:
        check_floors(grid, layout, rep)
        check_roofs(grid, layout, rep)
        check_pillars(grid, layout, rep)
        check_connectivity(grid, rep)
        check_symmetry(grid, layout, rep)
        check_material_symmetry(grid, layout, rep)
    if full or layout.tiers:
        check_undersides(grid, layout, rep)
    return rep
