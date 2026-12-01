"""Furniture primitives for the interiors (phases 7C/7D).

Everything is placed through a `Room`, which knows the floor height, the
centre column and which cells are reserved, and which records an "access
cell" (where a player must stand to use the item) for every functional
block. Validation later checks every access cell is reachable.

Offsets (dx, dz) are relative to the building centre; dy is relative to the
walking level (dy=0 is the layer the player's feet are in).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from geometry import BlockGrid, cheb, CW
from materials import (Palette, DIR_VEC, OPPOSITE, make_block, slab, stairs, trapdoor, lantern, chain, log)


@dataclass
class Room:
    grid: BlockGrid
    pal: Palette
    cx: int
    cz: int
    walk_y: int
    interior_half: int
    component: str
    reserved: dict
    access: list = field(default_factory=list)       # (label, use-cell (dx, dz), item cell (dx, dz) or None)
    used: set = field(default_factory=set)            # (dx, dz) cells with something standing on the floor
    items: dict = field(default_factory=dict)         # label -> count
    entities: list = field(default_factory=list)
    allow: tuple = ()

    # -- helpers ------------------------------------------------------------
    def inside(self, c) -> bool:
        return cheb(*c) <= self.interior_half

    def free(self, c) -> bool:
        return self.inside(c) and c not in self.reserved and c not in self.used and \
            self.grid.is_air(self.cx + c[0], self.walk_y, self.cz + c[1])

    def put(self, c, block, dy: int = 0, label: Optional[str] = None, front=None, floor_item: bool = True,
            mode: str = "replace") -> bool:
        x, y, z = self.cx + c[0], self.walk_y + dy, self.cz + c[1]
        if not self.grid.is_air(x, y, z) and mode == "keep":
            return False
        ok = self.grid.set(x, y, z, block, self.component, mode=mode, allow=self.allow)
        if ok and dy == 0 and floor_item:
            self.used.add(c)
        if ok and label:
            self.items[label] = self.items.get(label, 0) + 1
            if front is not None:
                self.access.append((label, front, c))
        return ok

    def ceiling(self, c) -> Optional[int]:
        x, z = self.cx + c[0], self.cz + c[1]
        for y in range(self.walk_y + 2, self.grid.size[1]):
            if not self.grid.is_air(x, y, z):
                return y
        return None


def front_of(c, facing):
    vx, vz = DIR_VEC[facing]
    return (c[0] + vx, c[1] + vz)


def facing_into_room(c, ih) -> str:
    """Direction pointing away from the nearest wall."""
    dx, dz = c
    if abs(dz) >= abs(dx):
        return "south" if dz < 0 else "north"
    return "east" if dx < 0 else "west"


# ----------------------------------------------------------------------
# Storage
# ----------------------------------------------------------------------

def chest_pair(room: Room, c, facing: str) -> bool:
    """Double chest: the LEFT half at c, the RIGHT half beside it (Minecraft pairs
    a LEFT chest with the chest in its facing's clockwise direction)."""
    vx, vz = DIR_VEC[CW[facing]]
    c2 = (c[0] + vx, c[1] + vz)
    if not (room.free(c) and room.free(c2)):
        return False
    room.put(c, make_block("minecraft:chest", facing=facing, type="left"), label="chest", front=front_of(c, facing))
    room.put(c2, make_block("minecraft:chest", facing=facing, type="right"), front=front_of(c2, facing))
    room.items["double chest"] = room.items.get("double chest", 0) + 1
    return True


def barrel(room: Room, c, facing: str, height: int = 1) -> bool:
    if not room.free(c):
        return False
    for dy in range(height):
        room.put(c, make_block("minecraft:barrel", facing=facing), dy=dy, label="barrel",
                 front=front_of(c, facing) if dy == 0 else None)
    return True


def station(room: Room, c, block_id: str, facing: Optional[str], label: str, **props) -> bool:
    """A single functional block (furnace, crafting table, anvil...)."""
    if not room.free(c):
        return False
    if facing is not None and "facing" not in props:
        props["facing"] = facing
    fr = front_of(c, facing) if facing else None
    room.put(c, make_block(block_id, **props), label=label, front=fr)
    return True


# ----------------------------------------------------------------------
# Enchanting
# ----------------------------------------------------------------------

def enchanting_setup(room: Room, centre, opening: str, skip: tuple = ()) -> int:
    """Enchanting table with bookshelves on the ring two blocks out, two layers
    high, leaving the ring between empty (Minecraft requires the block between
    table and shelf to be air). One gap on the `opening` side lets the player in.
    Returns the number of bookshelves that count (vanilla caps the bonus at 15)."""
    tx, tz = centre
    ox, oz = DIR_VEC[opening]
    gap = (tx + 2 * ox, tz + 2 * oz)
    shelves = 0
    for dx in range(-2, 3):
        for dz in range(-2, 3):
            c = (tx + dx, tz + dz)
            if cheb(dx, dz) == 1:
                room.reserved.setdefault(c, "enchanting clearance")
                continue
            if cheb(dx, dz) != 2 or c == gap or c in skip:
                continue
            if not room.free(c):
                continue
            for dy in (0, 1):
                room.put(c, make_block("minecraft:bookshelf"), dy=dy)
            shelves += 2
    room.put(centre, make_block("minecraft:enchanting_table"), label="enchanting table",
             front=(tx + ox, tz + oz))
    room.reserved[(tx + ox, tz + oz)] = "enchanting position"
    room.items["bookshelf"] = room.items.get("bookshelf", 0) + shelves
    return shelves


def count_enchanting_power(grid: BlockGrid, x: int, y: int, z: int) -> int:
    """Port of 1.20 EnchantmentTableBlock bookshelf counting (BOOKSHELF_OFFSETS
    and the 'air in between' rule)."""
    n = 0
    for dx in range(-2, 3):
        for dz in range(-2, 3):
            if abs(dx) != 2 and abs(dz) != 2:
                continue
            for dy in range(0, 2):
                b = grid.get(x + dx, y + dy, z + dz)
                mid = grid.get(x + dx // 2, y + dy, z + dz // 2)
                if b is not None and b.id == "minecraft:bookshelf" and mid is None:
                    n += 1
    return n


# ----------------------------------------------------------------------
# Living
# ----------------------------------------------------------------------

def bed(room: Room, head, facing: str) -> bool:
    """Bed with its head at `head`; `facing` points from foot to head."""
    vx, vz = DIR_VEC[facing]
    foot = (head[0] - vx, head[1] - vz)
    if not (room.free(head) and room.free(foot)):
        return False
    room.put(foot, make_block(room.pal.bed, facing=facing, part="foot"), label="bed",
             front=(foot[0] - vx, foot[1] - vz))
    room.put(head, make_block(room.pal.bed, facing=facing, part="head"))
    return True


def chair(room: Room, c, back_facing: str) -> bool:
    """Stair chair: the tall back faces `back_facing` (away from the table)."""
    if not room.free(c):
        return False
    room.put(c, stairs(room.pal.chair_stairs, back_facing, "bottom"), label="chair")
    return True


def low_table(room: Room, c, top: bool = False) -> bool:
    if not room.free(c):
        return False
    room.put(c, slab(room.pal.table_slab, "top" if top else "bottom"), label="table")
    return True


def carpet(room: Room, c, block_id: str) -> bool:
    x, y, z = room.cx + c[0], room.walk_y, room.cz + c[1]
    if c in room.reserved and room.reserved[c] not in ("corridor", "stair circulation", "entrance"):
        return False
    if not room.grid.is_air(x, y, z):
        return False
    room.put(c, make_block(block_id), label="carpet", floor_item=False)
    return True


# ----------------------------------------------------------------------
# Decoration and light
# ----------------------------------------------------------------------

def on_top(room: Room, c, block, dy: int, label: str) -> bool:
    """Something small standing on top of furniture (plant, lantern, candle)."""
    return room.put(c, block, dy=dy, label=label, floor_item=False, mode="keep")


def hanging_lantern(room: Room, c, min_dy: int = 2, block_id: Optional[str] = None) -> bool:
    """Lantern hung from the ceiling on a chain so it hangs at least `min_dy`
    above the floor (well clear of a player's head)."""
    top = room.ceiling(c)
    if top is None:
        return False
    x, z = room.cx + c[0], room.cz + c[1]
    low = room.walk_y + max(min_dy, 2)
    lan_y = max(low, top - 2)          # one chain link where there is room
    if lan_y >= top:
        return False
    for y in range(lan_y, top):
        if not room.grid.is_air(x, y, z):
            return False
    for y in range(lan_y + 1, top):
        room.grid.set(x, y, z, chain(room.pal.chain, "y"), room.component)
    room.grid.set(x, lan_y, z, lantern(block_id or room.pal.lantern, True), room.component)
    room.items["hanging lantern"] = room.items.get("hanging lantern", 0) + 1
    return True


def wall_rack(room: Room, c, wall_dir: str, dy: int) -> bool:
    """Open trapdoor lying flat against the wall (tool rack / panel)."""
    x, y, z = room.cx + c[0], room.walk_y + dy, room.cz + c[1]
    if not room.grid.is_air(x, y, z):
        return False
    room.grid.set(x, y, z, trapdoor(room.pal.panel_trapdoor, OPPOSITE[wall_dir], "bottom", True), room.component)
    room.items["wall panel"] = room.items.get("wall panel", 0) + 1
    return True


# ----------------------------------------------------------------------
# Entities (armor stands, item frames)
# ----------------------------------------------------------------------

YAW = {"south": 0.0, "west": 90.0, "north": 180.0, "east": -90.0}
FACING_ID = {"down": 0, "up": 1, "north": 2, "south": 3, "west": 4, "east": 5}


def armor_stand(room: Room, c, facing: str) -> bool:
    if not room.free(c):
        return False
    room.entities.append(dict(id="minecraft:armor_stand",
                              pos=(room.cx + c[0] + 0.5, float(room.walk_y), room.cz + c[1] + 0.5),
                              yaw=YAW[facing], extra={"ShowArms": ("byte", 1)}))
    room.used.add(c)
    room.items["armor stand"] = room.items.get("armor stand", 0) + 1
    room.access.append(("armor stand", front_of(c, facing), c))
    return True


def item_frame(room: Room, c, dy: int, facing: str, label: str = "item frame") -> bool:
    """Empty item frame in cell c (facing away from the block it hangs on).
    That supporting block must be solid."""
    x, y, z = room.cx + c[0], room.walk_y + dy, room.cz + c[1]
    if not room.grid.is_air(x, y, z):
        return False
    vx, vz = DIR_VEC.get(facing, (0, 0))
    vy = 1 if facing == "up" else -1 if facing == "down" else 0
    back = room.grid.get(x - vx, y - vy, z - vz)
    if back is None:
        return False
    room.entities.append(dict(id="minecraft:item_frame", pos=(x + 0.5, y + 0.5, z + 0.5), yaw=0.0,
                              extra={"Facing": ("byte", FACING_ID[facing]), "TileX": ("int", x),
                                     "TileY": ("int", y), "TileZ": ("int", z)}, cell=(x, y, z),
                              facing=facing))
    room.items[label] = room.items.get(label, 0) + 1
    return True
