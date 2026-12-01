"""General geometric construction on Minecraft's integer block grid.

Coordinates: x = east, y = up, z = south (Minecraft convention).
All functions work in region-local coordinates (0 .. size-1).
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional, Union

from materials import (Block, DIR_VEC, OPPOSITE, HORIZONTAL, is_stairs, is_fence, is_pane,
                       is_full_cube, log, stairs, make_block)

Pos = tuple[int, int, int]
BlockSource = Union[Block, Callable[[int, int, int], Optional[Block]]]

# counter-clockwise (seen from above) rotation of horizontal directions
CCW = {"north": "west", "west": "south", "south": "east", "east": "north"}
CW = {v: k for k, v in CCW.items()}


@dataclass
class Overlap:
    pos: Pos
    old_component: str
    new_component: str
    old_block: str
    new_block: str


class BlockGrid:
    """Sparse block store with bounds, component ownership and overlap tracking."""

    def __init__(self, size_x: int, size_y: int, size_z: int):
        self.size = (size_x, size_y, size_z)
        self.blocks: dict[Pos, Block] = {}
        self.owner: dict[Pos, str] = {}
        self.overlaps: list[Overlap] = []
        self.out_of_bounds: list[tuple[Pos, str]] = []
        self.entities: list[dict] = []      # armor stands, item frames (region coordinates)

    # -- basic access ---------------------------------------------------
    def in_bounds(self, x: int, y: int, z: int) -> bool:
        sx, sy, sz = self.size
        return 0 <= x < sx and 0 <= y < sy and 0 <= z < sz

    def get(self, x: int, y: int, z: int) -> Optional[Block]:
        return self.blocks.get((x, y, z))

    def is_air(self, x: int, y: int, z: int) -> bool:
        return (x, y, z) not in self.blocks

    def set(self, x: int, y: int, z: int, block: Optional[Block], component: str,
            mode: str = "replace", allow: Iterable[str] = ()) -> bool:
        """Place a block.

        mode='replace': overwrite; overwriting another component's block is
                        recorded as an overlap unless that component is in `allow`.
        mode='keep':    only place into air (silently skip occupied cells).
        block=None removes the block (air).
        Returns True if the cell changed.
        """
        p = (x, y, z)
        if not self.in_bounds(x, y, z):
            self.out_of_bounds.append((p, component))
            return False
        old = self.blocks.get(p)
        if block is None:
            if old is not None:
                del self.blocks[p]
                self.owner.pop(p, None)
                return True
            return False
        if old is not None:
            if mode == "keep":
                return False
            old_comp = self.owner.get(p, "?")
            if old_comp != component and old_comp not in allow and old != block:
                self.overlaps.append(Overlap(p, old_comp, component, str(old), str(block)))
        self.blocks[p] = block
        self.owner[p] = component
        return True

    def remove(self, x, y, z):
        return self.set(x, y, z, None, "remove")

    def items(self):
        return self.blocks.items()

    def __len__(self):
        return len(self.blocks)

    def component_positions(self, prefix: str) -> list[Pos]:
        return [p for p, c in self.owner.items() if c == prefix or c.startswith(prefix + ".")]

    def bbox(self):
        if not self.blocks:
            return None
        xs, ys, zs = zip(*self.blocks.keys())
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def counts(self) -> Counter:
        return Counter(b.id for b in self.blocks.values())

    def replace(self, predicate: Callable[[Pos, Block], bool], new: Callable[[Pos, Block], Optional[Block]],
                component: Optional[str] = None) -> int:
        """Block replacement pass. `new` may return None to delete."""
        changed = 0
        for p, b in list(self.blocks.items()):
            if predicate(p, b):
                nb = new(p, b)
                if nb is None:
                    del self.blocks[p]
                    self.owner.pop(p, None)
                elif nb != b:
                    self.blocks[p] = nb
                    if component:
                        self.owner[p] = component
                changed += 1
        return changed


def _resolve(src: BlockSource, x: int, y: int, z: int) -> Optional[Block]:
    return src(x, y, z) if callable(src) else src


# ----------------------------------------------------------------------
# Distance helpers for square-symmetric buildings
# ----------------------------------------------------------------------

def cheb(dx: int, dz: int) -> int:
    """Chebyshev distance: rings of a square centred on the origin."""
    return max(abs(dx), abs(dz))


def face_of(dx: float, dz: float) -> Optional[str]:
    """Which side of a square a point lies on ('east', 'west', 'north', 'south').
    Diagonals (|dx| == |dz|) return the x side; centre returns None."""
    if dx == 0 and dz == 0:
        return None
    if abs(dx) >= abs(dz):
        return "east" if dx > 0 else "west"
    return "south" if dz > 0 else "north"


def axis_along(face: str) -> str:
    """Horizontal log axis that runs *along* a wall on this face."""
    return "z" if face in ("east", "west") else "x"


def axis_across(face: str) -> str:
    return "x" if face in ("east", "west") else "z"


def square_ring(cx: int, cz: int, half: int) -> list[tuple[int, int]]:
    """All columns on the ring at Chebyshev distance `half` from (cx, cz)."""
    if half == 0:
        return [(cx, cz)]
    out = []
    for i in range(-half, half + 1):
        out.append((cx + i, cz - half))
        out.append((cx + i, cz + half))
    for i in range(-half + 1, half):
        out.append((cx - half, cz + i))
        out.append((cx + half, cz + i))
    return out


# ----------------------------------------------------------------------
# Primitives
# ----------------------------------------------------------------------

def fill_box(grid: BlockGrid, x0, y0, z0, x1, y1, z1, src: BlockSource, component: str,
             mode: str = "replace", allow=()) -> int:
    n = 0
    for x in range(min(x0, x1), max(x0, x1) + 1):
        for y in range(min(y0, y1), max(y0, y1) + 1):
            for z in range(min(z0, z1), max(z0, z1) + 1):
                b = _resolve(src, x, y, z)
                if b is not None and grid.set(x, y, z, b, component, mode, allow):
                    n += 1
    return n


def rect_floor(grid: BlockGrid, cx: int, cz: int, half_x: int, half_z: int, y: int,
               interior: BlockSource, edge: Optional[str], component: str,
               thickness: int = 1, mode: str = "replace", allow=()) -> int:
    """Rectangular floor centred on (cx, cz). `edge` is a log id laid along the
    perimeter (axis follows the edge) for a defined border, or None."""
    n = 0
    for t in range(thickness):
        yy = y - t
        for x in range(cx - half_x, cx + half_x + 1):
            for z in range(cz - half_z, cz + half_z + 1):
                on_x_edge = abs(x - cx) == half_x
                on_z_edge = abs(z - cz) == half_z
                if edge and t == 0 and (on_x_edge or on_z_edge):
                    b = log(edge, "z" if on_x_edge and not on_z_edge else "x")
                else:
                    b = _resolve(interior, x, yy, z)
                if b is not None and grid.set(x, yy, z, b, component, mode, allow):
                    n += 1
    return n


def point_in_polygon(px: float, pz: float, poly: list[tuple[float, float]]) -> bool:
    inside = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, zi = poly[i]
        xj, zj = poly[j]
        if (zi > pz) != (zj > pz):
            xint = (xj - xi) * (pz - zi) / (zj - zi) + xi
            if px < xint:
                inside = not inside
        j = i
    return inside


def polygon_floor(grid: BlockGrid, poly: list[tuple[float, float]], y: int, src: BlockSource,
                  component: str, mode: str = "replace", allow=()) -> int:
    """Fill every block whose centre lies inside the polygon (x, z vertices)."""
    xs = [p[0] for p in poly]
    zs = [p[1] for p in poly]
    n = 0
    for x in range(int(min(xs)) - 1, int(max(xs)) + 2):
        for z in range(int(min(zs)) - 1, int(max(zs)) + 2):
            if point_in_polygon(x, z, poly):
                b = _resolve(src, x, y, z)
                if b is not None and grid.set(x, y, z, b, component, mode, allow):
                    n += 1
    return n


def regular_polygon(cx: float, cz: float, radius: float, sides: int, rotation: float = 0.0):
    import math
    return [(cx + radius * math.cos(rotation + 2 * math.pi * i / sides),
             cz + radius * math.sin(rotation + 2 * math.pi * i / sides)) for i in range(sides)]


def pillar(grid: BlockGrid, x: int, z: int, y0: int, y1: int, block_id: str, component: str,
           mode: str = "replace", allow=()) -> int:
    """Vertical support (log with axis=y) from y0 to y1 inclusive."""
    b = log(block_id, "y")
    return sum(grid.set(x, y, z, b, component, mode, allow) for y in range(y0, y1 + 1))


def beam(grid: BlockGrid, x0: int, z0: int, x1: int, z1: int, y: int, block_id: str, component: str,
         mode: str = "replace", allow=()) -> int:
    """Horizontal beam along x or z (log axis follows the beam)."""
    if x0 != x1 and z0 != z1:
        raise ValueError("beam must be axis-aligned")
    axis = "x" if z0 == z1 and x0 != x1 else "z"
    b = log(block_id, axis)
    n = 0
    for x in range(min(x0, x1), max(x0, x1) + 1):
        for z in range(min(z0, z1), max(z0, z1) + 1):
            n += grid.set(x, y, z, b, component, mode, allow)
    return n


def staircase(grid: BlockGrid, x: int, y_top: int, z: int, direction: str, width: int, steps: int,
              stairs_id: str, support_id: str, component: str, y_ground: int = 0, cheek_id: Optional[str] = None,
              allow=()) -> int:
    """Flight of stairs descending outward in `direction` from the cell next to
    (x, y_top, z). `width` is centred on the line. Each step is supported down
    to y_ground. Optional cheek walls at both sides."""
    dx, dz = DIR_VEC[direction]
    px, pz = (-dz, dx)  # perpendicular
    facing = OPPOSITE[direction]  # tall side toward the platform
    half_w = width // 2
    n = 0
    for s in range(steps):
        y = y_top - s
        if y < y_ground:
            break
        for w in range(-half_w - (1 if cheek_id else 0), half_w + 1 + (1 if cheek_id else 0)):
            bx = x + dx * (s + 1) + px * w
            bz = z + dz * (s + 1) + pz * w
            is_cheek = abs(w) > half_w
            top = make_block(cheek_id) if is_cheek else stairs(stairs_id, facing)
            n += grid.set(bx, y, bz, top, component, allow=allow)
            for yy in range(y_ground, y):
                n += grid.set(bx, yy, bz, make_block(support_id if not is_cheek else cheek_id), component, allow=allow)
    return n


def railing(grid: BlockGrid, cx: int, cz: int, half: int, y: int, fence_id: str, component: str,
            gaps: Iterable[tuple[int, int]] = (), mode: str = "keep") -> list[tuple[int, int]]:
    """Fence ring at Chebyshev distance `half`. Connections are solved later."""
    gaps = set(gaps)
    placed = []
    for (x, z) in square_ring(cx, cz, half):
        if (x, z) in gaps:
            continue
        if grid.set(x, y, z, make_block(fence_id), component, mode):
            placed.append((x, z))
    return placed


def trim_ring(grid: BlockGrid, cx: int, cz: int, half: int, y: int, src: BlockSource, component: str,
              mode: str = "replace", allow=()) -> int:
    """Decorative ring of blocks (src may depend on position for orientation)."""
    n = 0
    for (x, z) in square_ring(cx, cz, half):
        b = _resolve(src, x, y, z)
        if b is not None:
            n += grid.set(x, y, z, b, component, mode, allow)
    return n


def fill_up_until_solid(grid: BlockGrid, x: int, z: int, y0: int, y_max: int, src: BlockSource,
                        component: str) -> int:
    """Fill a column upward from y0 until the first occupied cell (exclusive).
    Does nothing if no solid block is found before y_max (avoids floating posts)."""
    top = None
    for y in range(y0, y_max + 1):
        if not grid.is_air(x, y, z):
            top = y
            break
    if top is None:
        return 0
    n = 0
    for y in range(y0, top):
        b = _resolve(src, x, y, z)
        if b is not None:
            n += grid.set(x, y, z, b, component, mode="keep")
    return n


# ----------------------------------------------------------------------
# Post-processing: stair shapes and fence / pane connections
# ----------------------------------------------------------------------

def _stair_shape(grid: BlockGrid, p: Pos, b: Block) -> str:
    """Port of Minecraft 1.20's StairBlock.getStairsShape."""
    x, y, z = p
    facing = b.get("facing")
    half = b.get("half")

    def at(d):
        vx, vz = DIR_VEC[d]
        return grid.get(x + vx, y, z + vz)

    def can_take_shape(face):
        nb = at(face)
        return not is_stairs(nb) or nb.get("facing") != facing or nb.get("half") != half

    front = at(facing)
    if is_stairs(front) and front.get("half") == half:
        d1 = front.get("facing")
        if _axis(d1) != _axis(facing) and can_take_shape(OPPOSITE[d1]):
            return "outer_left" if d1 == CCW[facing] else "outer_right"
    back = at(OPPOSITE[facing])
    if is_stairs(back) and back.get("half") == half:
        d2 = back.get("facing")
        if _axis(d2) != _axis(facing) and can_take_shape(d2):
            return "inner_left" if d2 == CCW[facing] else "inner_right"
    return "straight"


def _axis(d: str) -> str:
    return "x" if d in ("east", "west") else "z"


def resolve_stair_shapes(grid: BlockGrid) -> int:
    changed = 0
    updates = {}
    for p, b in grid.items():
        if is_stairs(b):
            shape = _stair_shape(grid, p, b)
            if shape != b.get("shape"):
                updates[p] = b.with_props(shape=shape)
    for p, nb in updates.items():
        grid.blocks[p] = nb
        changed += 1
    return changed


def _connects(self_b: Block, other: Optional[Block], side: str) -> bool:
    if other is None:
        return False
    if is_fence(self_b):
        if is_fence(other):
            # wooden fences connect to each other; nether brick only to itself
            nether = "nether_brick" in self_b.id
            return nether == ("nether_brick" in other.id)
        if other.id.endswith("_fence_gate"):
            return True
        return is_full_cube(other)
    if is_pane(self_b):
        return is_pane(other) or other.id.endswith("_wall") or is_full_cube(other)
    return False


def _is_wall(b) -> bool:
    return b is not None and b.id.endswith("_wall") and b.get("up") is not None


def _wall_connects(other) -> bool:
    if other is None:
        return False
    return _is_wall(other) or other.id.endswith("_fence_gate") or is_pane(other) or is_full_cube(other)


def resolve_connections(grid: BlockGrid) -> int:
    """Set north/south/east/west on fences and glass panes from their neighbours,
    matching what Minecraft computes when the block is placed."""
    updates = {}
    for p, b in grid.items():
        if is_fence(b) or is_pane(b):
            x, y, z = p
            props = {}
            for d in HORIZONTAL:
                vx, vz = DIR_VEC[d]
                props[d] = _connects(b, grid.get(x + vx, y, z + vz), d)
            nb = b.with_props(**props)
            if nb != b:
                updates[p] = nb
        elif _is_wall(b):
            x, y, z = p
            c = {d: _wall_connects(grid.get(x + DIR_VEC[d][0], y, z + DIR_VEC[d][1])) for d in HORIZONTAL}
            straight = (c["north"] and c["south"] and not c["east"] and not c["west"]) or \
                       (c["east"] and c["west"] and not c["north"] and not c["south"])
            above = grid.get(x, y + 1, z)
            up = (not straight) or (above is not None)
            nb = b.with_props(up=up, **{d: ("low" if c[d] else "none") for d in HORIZONTAL})
            if nb != b:
                updates[p] = nb
    for p, nb in updates.items():
        grid.blocks[p] = nb
    return len(updates)
