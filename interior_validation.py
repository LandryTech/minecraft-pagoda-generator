"""Interior and navigation validation (phase 7E).

A simple player-movement model is run over the finished block grid:

* A player is 1.8 blocks tall and fits a 1-block-wide gap.
* Standing needs a solid top surface and clear body space above it.
* Walking steps up at most 0.5 blocks (slabs, half steps) without jumping;
  stairs can be climbed a full block from their low side.
* Drops of up to 3 blocks are allowed (no fall damage).
* Doors, carpets, open trapdoors and water are passable; fences, panes,
  lanterns, chains, pots and furniture are obstacles.

On top of that graph the elevator adds an edge from each landing to every
landing above (up shaft) or below (down shaft), but only if the shaft passes
its structural checks. Connectivity is computed from the ground outside the
building, so "reachable" means a player can walk in from outside.
"""
from __future__ import annotations

import math
from collections import deque, Counter
from dataclasses import dataclass, field

from geometry import BlockGrid, cheb
from materials import DIR_VEC, OPPOSITE, is_full_cube

ERROR, WARNING = "error", "warning"

_PASSABLE_SUFFIX = ("_carpet", "_door", "_sign", "_pressure_plate", "_button", "torch", "rail")
_OBSTACLE_SUFFIX = ("_fence", "_wall", "glass_pane", "iron_bars", "chain", "lantern", "flower_pot", "candle",
                    "brewing_stand", "grindstone", "amethyst_cluster", "_fence_gate")
_SURFACE = {"minecraft:enchanting_table": 0.75, "minecraft:chest": 0.875, "minecraft:soul_sand": 0.875,
            "minecraft:lectern": 0.875, "minecraft:stonecutter": 0.5625}


def passable(b) -> bool:
    if b is None:
        return True
    i = b.id
    if i in ("minecraft:water", "minecraft:bubble_column"):
        return True
    if i.endswith(_PASSABLE_SUFFIX):
        return True
    if i.endswith("_trapdoor") and b.get("open") == "true":
        return True
    return False


def support_height(b):
    """Top surface of a block a player can stand on (relative to its y), or None."""
    if b is None or passable(b):
        return None
    i = b.id
    if i.endswith(_OBSTACLE_SUFFIX) or i.startswith("minecraft:potted_"):
        return None
    if i.endswith("_slab"):
        return 0.5 if b.get("type") == "bottom" else 1.0
    if i.endswith("_bed"):
        return 0.5625
    if i.endswith("_trapdoor"):
        return 0.1875 if b.get("half") == "bottom" else 1.0
    return _SURFACE.get(i, 1.0)


@dataclass
class WalkGraph:
    grid: BlockGrid
    positions: dict = field(default_factory=dict)       # (x, z) -> list of (t, yb)
    blocked: set = field(default_factory=set)           # (x, y, z) supports to ignore (e.g. stair steps)

    def build(self, exclude_owner_prefix: str | None = None):
        g = self.grid
        sx, sy, sz = g.size
        cols = {}
        for (x, y, z), b in g.items():
            cols.setdefault((x, z), []).append(y)
        for x in range(sx):
            for z in range(sz):
                lst = []
                if g.is_air(x, 0, z) or passable(g.get(x, 0, z)):
                    if self._clear(x, z, 0.0, -1):
                        lst.append((0.0, -1))
                for y in sorted(cols.get((x, z), [])):
                    b = g.get(x, y, z)
                    h = support_height(b)
                    if h is None:
                        continue
                    if exclude_owner_prefix and g.owner.get((x, y, z), "").startswith(exclude_owner_prefix):
                        continue
                    t = y + h
                    if self._clear(x, z, t, y):
                        lst.append((t, y))
                if lst:
                    self.positions[(x, z)] = lst
        return self

    def _clear(self, x, z, t, yb) -> bool:
        g = self.grid
        for c in range(int(math.floor(t)), int(math.floor(t + 1.8)) + 1):
            if c == yb:
                continue
            if c < 0:
                continue
            if c >= g.size[1]:
                break
            if not passable(g.get(x, c, z)):
                return False
        return True

    def neighbours(self, pos):
        (x, z), t = pos
        out = []
        for d, (vx, vz) in DIR_VEC.items():
            q = (x + vx, z + vz)
            for (tb, yb) in self.positions.get(q, ()):
                dt = tb - t
                ok = dt <= 0.5 + 1e-6 and dt >= -3.0
                if not ok and 0.5 < dt <= 1.0 + 1e-6 and yb >= 0:
                    b = self.grid.get(q[0], yb, q[1])
                    if b is not None and b.id.endswith("_stairs") and b.get("facing") == d and b.get("half") == "bottom":
                        ok = True
                if ok:
                    out.append((q, tb))
        return out


def bfs(graph: WalkGraph, starts, extra_edges=None, reverse=False):
    """Positions reachable from `starts`. extra_edges: dict pos -> list(pos) (elevator)."""
    extra = extra_edges or {}
    if reverse:
        # build reverse adjacency lazily over all positions
        radj = {}
        for (xz, lst) in graph.positions.items():
            for (t, _) in lst:
                p = (xz, t)
                for q in graph.neighbours(p):
                    radj.setdefault(q, []).append(p)
        for p, qs in extra.items():
            for q in qs:
                radj.setdefault(q, []).append(p)
        nxt = lambda p: radj.get(p, [])
    else:
        nxt = lambda p: graph.neighbours(p) + extra.get(p, [])
    seen = set(starts)
    dq = deque(starts)
    while dq:
        p = dq.popleft()
        for q in nxt(p):
            if q not in seen:
                seen.add(q)
                dq.append(q)
    return seen


@dataclass
class NavReport:
    rows: list = field(default_factory=list)       # per-floor dicts
    findings: list = field(default_factory=list)   # (severity, check, message)
    passed: list = field(default_factory=list)
    shafts: dict = field(default_factory=dict)
    stair_headroom: float = 0.0
    access_total: int = 0
    access_ok: int = 0

    def add(self, sev, check, msg):
        self.findings.append((sev, check, msg))

    @property
    def errors(self):
        return [f for f in self.findings if f[0] == ERROR]

    @property
    def valid(self):
        return not self.errors

    def text(self) -> str:
        lines = ["Navigation and interior validation: %s (%d passed, %d errors, %d warnings)" % (
            "PASS" if self.valid else "FAIL", len(self.passed), len(self.errors),
            len([f for f in self.findings if f[0] == WARNING]))]
        for c, m in self.passed:
            lines.append("  [ok] %s: %s" % (c, m))
        shown = Counter()
        for sev, c, m in self.findings:
            shown[c] += 1
            if shown[c] <= 6:
                lines.append("  [%s] %s: %s" % ("!!" if sev == ERROR else "--", c, m))
        return "\n".join(lines)

    def table(self) -> str:
        out = ["| Floor | Room | Walk y | Reachable floor cells | Stairs up / back down | Elevator up / back down "
               "| Landings | Furniture access | Min headroom |",
               "|---|---|---|---|---|---|---|---|---|"]
        for r in self.rows:
            yn = lambda v: "n/a" if v is None else ("yes" if v else "**NO**")
            out.append("| %d | %s | %d | %d / %d | %s / %s | %s / %s | %s | %d / %d | %s |" % (
                r["floor"], r["name"], r["walk_y"], r["reachable"], r["usable"], yn(r["stair_up"]),
                yn(r["stair_down"]), yn(r["elev_up"]), yn(r["elev_down"]), r["landings"], r["access_ok"],
                r["access_total"], r["headroom"]))
        return "\n".join(out)


def _shaft_checks(grid, layout, plan, rep):
    cx, cz = layout.cx, layout.cz
    ok_shafts = {}
    for name, s in plan.shafts.items():
        dx, dz = s["cell"]
        x, z = cx + dx, cz + dz
        problems = []
        base = grid.get(x, s["base"], z)
        if base is None or base.id != s["base_block"]:
            problems.append("missing %s under the shaft" % s["base_block"])
        want = "true" if s["drag"] else "false"
        for y in range(s["bottom"], s["top"] + 1):
            b = grid.get(x, y, z)
            if b is None or b.id != "minecraft:bubble_column" or b.get("drag") != want:
                problems.append("missing bubble column source at y=%d" % y)
            for vx, vz in DIR_VEC.values():
                n = grid.get(x + vx, y, z + vz)
                if n is None or not (is_full_cube(n) or n.id.endswith("_door")):
                    problems.append("containment opening at %s next to water y=%d" % ((x + vx, y, z + vz), y))
        # air pocket above the water must be enclosed and capped
        y = s["top"] + 1
        while grid.is_air(x, y, z) and y < grid.size[1]:
            for vx, vz in DIR_VEC.values():
                n = grid.get(x + vx, y, z + vz)
                if n is None or not (is_full_cube(n) or n.id.endswith("_door")):
                    problems.append("open side above the water at %s" % ((x + vx, y, z + vz),))
            y += 1
        if grid.is_air(x, y, z):
            problems.append("shaft has no cap")
        for k, w in enumerate(plan.walk_levels):
            ddx, ddz = s["door"]
            lo, hi = grid.get(cx + ddx, w, cz + ddz), grid.get(cx + ddx, w + 1, cz + ddz)
            if lo is None or not lo.id.endswith("_door") or hi is None or not hi.id.endswith("_door"):
                problems.append("floor %d has no door into the %s shaft" % (k + 1, name))
        ok_shafts[name] = not problems
        rep.shafts[name] = problems
        for p in problems[:5]:
            rep.add(ERROR, "elevator %s shaft" % name, p)
        if not problems:
            rep.passed.append(("elevator %s shaft" % name, "%s base, %d bubble-column sources (y %d-%d), fully "
                               "enclosed, capped, a door on all %d floors" % (
                                   s["base_block"].split(":")[1], s["top"] - s["bottom"] + 1, s["bottom"], s["top"],
                                   len(plan.walk_levels))))
    return ok_shafts


def _elevator_edges(grid, layout, plan, ok_shafts=None):
    cx, cz = layout.cx, layout.cz
    edges = {}
    if not plan or not plan.elevator:
        return edges
    for name, s in plan.shafts.items():
        if ok_shafts is not None and not ok_shafts.get(name):
            continue
        lx, lz = s["landing"]
        lands = [((cx + lx, cz + lz), float(w)) for w in plan.walk_levels]
        for i, a in enumerate(lands):
            tgt = lands[i + 1:] if name == "up" else lands[:i]
            edges.setdefault(a, []).extend(tgt)
    return edges


def navigation_reach(grid, layout, plan):
    """(reachable from outside, can get back outside) position sets, stairs + elevator."""
    sx, sy, sz = grid.size
    full = WalkGraph(grid).build()
    start = [((layout.cx, sz - 1), 0.0)]
    edges = _elevator_edges(grid, layout, plan)
    return bfs(full, start, edges), bfs(full, start, edges, reverse=True)


def validate_navigation(grid: BlockGrid, layout, plan, interior=None) -> NavReport:
    rep = NavReport()
    cx, cz = layout.cx, layout.cz
    levels = plan.walk_levels
    n = len(layout.tiers)
    sx, sy, sz = grid.size

    full = WalkGraph(grid).build()
    no_stairs = WalkGraph(grid).build(exclude_owner_prefix="transport.stair")
    start = [((cx, sz - 1), 0.0)]   # on the ground, south of the building
    if start[0] not in [((cx, sz - 1), t) for (t, _) in full.positions.get((cx, sz - 1), [])]:
        rep.add(ERROR, "start", "no ground position south of the building")
        return rep

    ok_shafts = _shaft_checks(grid, layout, plan, rep) if plan.elevator else {}
    elev_edges = _elevator_edges(grid, layout, plan, ok_shafts)

    stairs_fwd = bfs(full, start)
    stairs_back = bfs(full, start, reverse=True)
    elev_fwd = bfs(no_stairs, start, elev_edges) if plan.elevator else None
    elev_back = bfs(no_stairs, start, elev_edges, reverse=True) if plan.elevator else None
    all_fwd = bfs(full, start, elev_edges)
    all_back = bfs(full, start, elev_edges, reverse=True)

    # stair headroom: clear space above every step surface
    if plan.steps:
        clear = []
        for st in plan.steps:
            x, z = cx + st.cell[0], cz + st.cell[1]
            y = st.y + 1
            while y < sy and passable(grid.get(x, y, z)):
                y += 1
            clear.append(y - st.s)
        rep.stair_headroom = min(clear)
        if rep.stair_headroom < 1.8:
            rep.add(ERROR, "stair headroom", "only %.1f blocks above the lowest-clearance step" % rep.stair_headroom)
        else:
            rep.passed.append(("stair headroom", "at least %.1f blocks above every one of %d steps (player 1.8)"
                               % (rep.stair_headroom, len(plan.steps))))
        # every step must be walkable in sequence
        breaks = 0
        for a, b in zip(plan.steps, plan.steps[1:]):
            pa = ((cx + a.cell[0], cz + a.cell[1]), a.s)
            pb = ((cx + b.cell[0], cz + b.cell[1]), b.s)
            if pb not in full.neighbours(pa) or pa not in full.neighbours(pb):
                breaks += 1
                if breaks <= 3:
                    rep.add(ERROR, "stair continuity", "cannot walk between steps %d and %d" % (a.n, b.n))
        if not breaks:
            rep.passed.append(("stair continuity", "all %d steps walkable both ways without jumping"
                               % len(plan.steps)))

    access = interior.access if interior is not None else {}
    for k, t in enumerate(layout.tiers):
        w = levels[k]
        ih = t.body_half - 1

        def on_floor(pset):
            return {p for p in pset if p[1] == w and cheb(p[0][0] - cx, p[0][1] - cz) <= ih}
        usable = [((x, z), w) for (x, z), lst in full.positions.items()
                  if cheb(x - cx, z - cz) <= ih and any(tt == w for tt, _ in lst)]
        reach_all = on_floor(all_fwd) & on_floor(all_back)
        row = dict(floor=k + 1, name=(interior.names[k] if interior else "Floor %d" % (k + 1)), walk_y=w,
                   usable=len(usable), reachable=len(reach_all))
        stair_land = plan.stair_exits.get(k)
        if plan.steps and stair_land is not None:
            p = ((cx + stair_land[0], cz + stair_land[1]), float(w))
            row["stair_up"] = p in stairs_fwd
            row["stair_down"] = p in stairs_back
        else:
            row["stair_up"] = row["stair_down"] = None
        if plan.elevator:
            ups = []
            for name, s in plan.shafts.items():
                lx, lz = s["landing"]
                ups.append(((cx + lx, cz + lz), float(w)))
            row["elev_up"] = all(p in elev_fwd for p in ups)
            row["elev_down"] = all(p in elev_back for p in ups)
            row["landings"] = "stair + 2 elevator" if stair_land is not None else "2 elevator"
        else:
            row["elev_up"] = row["elev_down"] = None
            row["landings"] = "stair" if stair_land is not None else "none"
        pts = access.get(k, [])
        okc = 0
        for (label, (dx, dz), _cell) in pts:
            p = ((cx + dx, cz + dz), float(w))
            if p in all_fwd and p in all_back:
                okc += 1
            else:
                rep.add(ERROR, "furniture access", "floor %d: %s at offset %s cannot be reached" % (k + 1, label,
                                                                                                     (dx, dz)))
        row["access_ok"], row["access_total"] = okc, len(pts)
        rep.access_ok += okc
        rep.access_total += len(pts)
        # minimum clear height over the reachable part of the floor
        hs = []
        for ((x, z), tt) in reach_all:
            y = int(tt)
            while y < sy and passable(grid.get(x, y, z)):
                y += 1
            hs.append(y - tt)
        row["headroom"] = "%.0f" % min(hs) if hs else "-"
        rep.rows.append(row)
        if row["stair_up"] is False or row["stair_down"] is False:
            rep.add(ERROR, "staircase connectivity", "floor %d not connected by the stairs" % (k + 1))
        if row["elev_up"] is False or row["elev_down"] is False:
            rep.add(ERROR, "elevator connectivity", "floor %d not connected by the elevator" % (k + 1))
        if row["reachable"] == 0:
            rep.add(ERROR, "floor access", "floor %d cannot be reached at all" % (k + 1))
        elif row["reachable"] < 0.5 * row["usable"]:
            rep.add(WARNING, "floor access", "floor %d: only %d of %d floor cells reachable" % (
                k + 1, row["reachable"], row["usable"]))
    if all(r["reachable"] > 0 for r in rep.rows):
        rep.passed.append(("floor access", "all %d floors reachable from outside and back" % n))
    if plan.steps and all(r["stair_up"] and r["stair_down"] for r in rep.rows):
        rep.passed.append(("staircase connectivity", "every floor up and back down by stairs alone"))
    if plan.elevator and all(r["elev_up"] and r["elev_down"] for r in rep.rows):
        rep.passed.append(("elevator connectivity", "every floor up and back down by elevator alone "
                           "(stairs removed from the graph)"))
    if rep.access_total:
        if rep.access_ok == rep.access_total:
            rep.passed.append(("furniture access", "all %d furniture interaction cells reachable"
                               % rep.access_total))
    # ground entrances
    if layout.tiers:
        t0 = layout.tiers[0]
        doors_ok = 0
        doorways = []
        for f, (vx, vz) in DIR_VEC.items():
            x, z = cx + vx * t0.body_half, cz + vz * t0.body_half
            p = ((x, z), float(levels[0]))
            doorways.append(p)
            if p in all_fwd and p in all_back:
                doors_ok += 1
        if doors_ok == 4:
            rep.passed.append(("entrances", "all 4 ground-floor entrances walkable from outside (with entry steps)"))
        else:
            rep.add(ERROR, "entrances", "%d of 4 ground-floor entrances walkable" % doors_ok)
    # interference with structure
    bad = [o for o in grid.overlaps if o.new_component.startswith(("interior", "transport"))]
    if bad:
        for o in bad[:5]:
            rep.add(ERROR, "structural interference", "%s overwrote %s at %s" % (o.new_component, o.old_component,
                                                                                  o.pos))
    else:
        rep.passed.append(("structural interference", "no interior or transport block replaced a wall, pillar, "
                           "beam, roof or bracket"))
    core = [y for y in range(levels[0], layout.peak_y)
            if grid.owner.get((cx, y, cz), "") not in ("core.pillar",)]
    core = [y for y in core if not grid.owner.get((cx, y, cz), "").endswith(".roof")]
    if layout.cfg.central_pillar and core:
        rep.add(ERROR, "structural interference", "central pillar interrupted at y=%s" % core[:5])
    elif layout.cfg.central_pillar:
        rep.passed.append(("central pillar", "intact from the ground floor to the top roof"))
    return rep
