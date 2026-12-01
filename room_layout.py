"""Interior space analysis (phase 7A) and room zoning.

Everything here is measured from the generated exterior grid, not taken from
nominal dimensions: for every column inside each storey we scan upward from
the floor to the first solid block, so roof intrusions, the central pillar
and anything else in the way are found as they really are.

Coordinates: offsets (dx, dz) are relative to the building's centre column;
world-region coordinates are (cx + dx, y, cz + dz).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from geometry import BlockGrid, cheb, face_of

PLAYER_HEIGHT = 1.8
MIN_HEADROOM = 2          # blocks of clear space a player needs to walk


@dataclass
class FloorSpace:
    tier: int                      # 0-based
    name: str
    floor_y: int                   # y of the floor blocks
    walk_y: int                    # y of the first air layer (player feet)
    floor_thickness: int
    body_half: int                 # wall ring
    interior_half: int             # last ring inside the walls
    headroom: dict = field(default_factory=dict)      # (dx, dz) -> clear blocks above the floor
    ceiling_owner: dict = field(default_factory=dict)  # (dx, dz) -> component of the first block above
    obstructions: dict = field(default_factory=dict)   # (dx, dz) -> component of a block standing on the floor
    pillars: list = field(default_factory=list)        # wall pillars, (dx, dz)
    windows: list = field(default_factory=list)        # wall cells holding glass, (dx, dz, y)
    doorways: list = field(default_factory=list)       # wall openings at walk level, (dx, dz)

    @property
    def interior_width(self) -> int:
        return 2 * self.interior_half + 1

    @property
    def usable(self) -> list:
        """Columns a player can stand in (enough headroom, nothing on the floor)."""
        return [c for c, h in self.headroom.items() if h >= MIN_HEADROOM and c not in self.obstructions]

    @property
    def min_headroom(self) -> int:
        return min(self.headroom.values()) if self.headroom else 0

    @property
    def max_headroom(self) -> int:
        return max(self.headroom.values()) if self.headroom else 0

    @property
    def roof_limited(self) -> list:
        return [c for c, o in self.ceiling_owner.items() if o.endswith(".roof")]

    def ascii_map(self) -> str:
        """Plan view: digits = headroom, P = obstruction, # = wall, w = window, D = doorway, X = pillar."""
        h = self.body_half
        rows = []
        pil = set(self.pillars)
        win = {(dx, dz) for dx, _, dz in self.windows}
        doors = set(self.doorways)
        for dz in range(-h, h + 1):
            row = []
            for dx in range(-h, h + 1):
                c = (dx, dz)
                if cheb(dx, dz) == h:
                    ch = "X" if c in pil else "D" if c in doors else "w" if c in win else "#"
                elif c in self.obstructions:
                    ch = "P"
                else:
                    v = self.headroom.get(c, 0)
                    ch = str(min(v, 9))
                row.append(ch)
            rows.append(" ".join(row))
        return "\n".join(rows)


FLOOR_NAMES = ["Ground floor: entrance and storage", "Second floor: workshop", "Third floor: enchanting and brewing",
               "Fourth floor: living quarters", "Fifth floor: observation and trophy room"]


def floor_name(i: int, n: int) -> str:
    if i == n - 1 and n >= 2:
        return FLOOR_NAMES[4] if n >= 5 else "Top floor: observation and trophy room"
    return FLOOR_NAMES[i] if i < 4 else "Floor %d: storage" % (i + 1)


def analyse_floors(grid: BlockGrid, layout) -> list[FloorSpace]:
    """Measure every storey's usable interior from the actual exterior blocks."""
    cx, cz = layout.cx, layout.cz
    out = []
    n = len(layout.tiers)
    for t in layout.tiers:
        ih = t.body_half - 1
        fs = FloorSpace(t.index, floor_name(t.index, n), t.floor_y, t.floor_y + 1, layout.cfg.floor_thickness,
                        t.body_half, ih)
        top = layout.size[1]
        for dx in range(-ih, ih + 1):
            for dz in range(-ih, ih + 1):
                x, z = cx + dx, cz + dz
                below = grid.get(x, t.floor_y, z)
                first = None
                for y in range(fs.walk_y, top):
                    if not grid.is_air(x, y, z):
                        first = y
                        break
                if first == fs.walk_y:
                    fs.obstructions[(dx, dz)] = grid.owner.get((x, first, z), "?")
                    # headroom above the obstruction is irrelevant for walking
                    fs.headroom[(dx, dz)] = 0
                    continue
                fs.headroom[(dx, dz)] = (first if first is not None else top) - fs.walk_y
                fs.ceiling_owner[(dx, dz)] = grid.owner.get((x, first, z), "") if first is not None else "sky"
                if below is None:
                    fs.obstructions[(dx, dz)] = "hole in floor"
        # wall ring: pillars, windows, doorways
        h = t.body_half
        for dx in range(-h, h + 1):
            for dz in range(-h, h + 1):
                if cheb(dx, dz) != h:
                    continue
                x, z = cx + dx, cz + dz
                comp = grid.owner.get((x, fs.walk_y, z), "")
                if comp.endswith(".pillar"):
                    fs.pillars.append((dx, dz))
                if grid.is_air(x, fs.walk_y, z) and grid.is_air(x, fs.walk_y + 1, z):
                    fs.doorways.append((dx, dz))
                for y in range(fs.walk_y, t.wall_top):
                    b = grid.get(x, y, z)
                    if b is not None and b.id.endswith("glass_pane"):
                        fs.windows.append((dx, y, dz))
        out.append(fs)
    return out


def analysis_report(floors: list[FloorSpace], layout) -> str:
    lines = ["# Interior space analysis (phase 7A)", "",
             "Measured from the generated exterior. Offsets are from the centre column (region x=%d, z=%d)."
             % (layout.cx, layout.cz), "",
             "| Floor | Floor y | Walk y | Usable interior | Usable cells | Headroom min / max | Roof-limited cells "
             "| Obstructions | Windows | Doorways |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    for f in floors:
        obs = sorted(set(f.obstructions.values()))
        lines.append("| %d | %d | %d | %dx%d (offsets -%d..%d) | %d | %d / %d | %d | %s | %d | %d |" % (
            f.tier + 1, f.floor_y, f.walk_y, f.interior_width, f.interior_width, f.interior_half, f.interior_half,
            len(f.usable), f.min_headroom, f.max_headroom, len(f.roof_limited), ", ".join(obs) or "none",
            len(f.windows), len(f.doorways)))
    lines += ["", "Floor thickness: %d block(s). The central heart pillar (`core.pillar`) is the only obstruction "
              "inside the rooms; it runs through every floor, so a spiral stair can use it as its newel post." %
              floors[0].floor_thickness, ""]
    for f in floors:
        lines += ["## %s" % f.name, "",
                  "Walls on ring %d, interior offsets -%d..%d, floor blocks at y=%d, feet at y=%d. "
                  "Digits are headroom in blocks, P = obstruction, X = wall pillar, w = window, D = doorway, # = wall."
                  % (f.body_half, f.interior_half, f.interior_half, f.floor_y, f.walk_y), "", "```",
                  f.ascii_map(), "```", ""]
    return "\n".join(lines)


# ----------------------------------------------------------------------
# Zoning
# ----------------------------------------------------------------------

@dataclass
class Zoning:
    """Cells reserved on one floor before any furniture is placed."""
    floor: FloorSpace
    reserved: dict = field(default_factory=dict)      # (dx, dz) -> reason

    def reserve(self, cells, reason: str):
        for c in cells:
            self.reserved.setdefault(c, reason)

    def free(self, c) -> bool:
        return (c in self.floor.headroom and c not in self.floor.obstructions and c not in self.reserved
                and self.floor.headroom[c] >= MIN_HEADROOM)

    def wall_run(self, side: str, lo: int, hi: int) -> list:
        """Free cells against the inside of one wall, ordered along it (offsets lo..hi)."""
        ih = self.floor.interior_half
        cells = []
        for a in range(lo, hi + 1):
            c = {"north": (a, -ih), "south": (a, ih), "west": (-ih, a), "east": (ih, a)}[side]
            cells.append(c)
        return cells
