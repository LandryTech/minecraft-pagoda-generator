"""Interior generation: transport, room programs, furniture and decoration.

Stages (phase 7):
    A  analyse the interior (room_layout.analyse_floors), nothing placed
    B  + spiral staircase, bubble elevator, entrance steps
    C  + functional room layouts (storage, workstations, enchanting, bed...)
    D  + furniture and decoration (lighting, seating, shelves, plants, entities)
    E  same blocks as D; main.py validates and exports

Floor programs are written against each floor's measured interior half-width,
so they shrink with smaller builds and skip what does not fit.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from geometry import cheb, CW, CCW
from materials import make_block, slab, lantern, log, DIR_VEC, OPPOSITE
from room_layout import analyse_floors, floor_name, FloorSpace
from transportation import build_transport, TransportPlan
import furniture as F

STAGES = "ABCDE"


@dataclass
class InteriorResult:
    stage: str
    floors: list                      # FloorSpace, measured before interiors
    plan: TransportPlan = None
    names: list = field(default_factory=list)
    access: dict = field(default_factory=dict)        # floor -> [(label, (dx, dz))]
    items: dict = field(default_factory=dict)         # floor -> {label: count}
    entities: list = field(default_factory=list)
    enchanting_power: dict = field(default_factory=dict)  # floor -> bookshelves counted
    notes: list = field(default_factory=list)


def _corridors(ih: int) -> dict:
    """Clear cross axes from the stair core to the middle of every wall."""
    r = {}
    for a in range(3, ih + 1):
        for b in (-1, 0, 1):
            for c in ((b, a), (b, -a), (a, b), (-a, b)):
                r[c] = "corridor"
    return r


def build_interiors(builder, stage: str = "E") -> InteriorResult:
    stage = stage.upper()
    grid, L, pal = builder.grid, builder.L, builder.pal
    floors = analyse_floors(grid, L)
    res = InteriorResult(stage, floors, names=[f.name for f in floors])
    if stage == "A":
        return res
    cfg = L.cfg
    res.plan = build_transport(grid, L, pal, stair=cfg.staircase, elevator=cfg.elevator)
    res.notes += res.plan.notes
    grid.openings = set(res.plan.openings)
    _entrance_steps(builder)
    if stage == "B":
        return res
    decor = stage in "DE"
    programs = [_ground, _workshop, _enchanting, _living, _observation]
    n = len(L.tiers)
    for k, t in enumerate(L.tiers):
        ih = t.body_half - 1
        reserved = dict(res.plan.reserved.get(k, {}))
        for c, why in _corridors(ih).items():
            reserved.setdefault(c, why)
        room = F.Room(grid, pal, L.cx, L.cz, t.floor_y + 1, ih, "interior.f%d" % (k + 1), reserved)
        if k == n - 1 and n >= 2:
            prog = _observation
        elif k < 4:
            prog = programs[k]
        else:
            prog = _storage_floor
        prog(room, builder, k, decor, res)
        res.access[k] = room.access
        res.items[k] = room.items
        res.entities += room.entities
    grid.entities = res.entities
    _prune_unreachable(builder, res)
    return res


def _prune_unreachable(builder, res, rounds: int = 4):
    """Remove any piece of furniture whose use-cell cannot be reached, so furniture
    never blocks access to other furniture (matters on small or unusual builds)."""
    from interior_validation import navigation_reach
    grid, L = builder.grid, builder.L
    cx, cz = L.cx, L.cz
    for _ in range(rounds):
        fwd, back = navigation_reach(grid, L, res.plan)
        removed = []
        for k, lst in res.access.items():
            w = L.tiers[k].floor_y + 1
            comp = "interior.f%d" % (k + 1)
            keep = []
            for entry in lst:
                label, front, cell = entry
                p = ((cx + front[0], cz + front[1]), float(w))
                if (p in fwd and p in back) or cell is None:
                    keep.append(entry)
                    continue
                x, z = cx + cell[0], cz + cell[1]
                for y in range(w, w + 3):
                    if grid.owner.get((x, y, z)) == comp:
                        grid.remove(x, y, z)
                res.entities[:] = [e for e in res.entities
                                   if not (int(e["pos"][0]) == x and int(e["pos"][2]) == z and
                                           w <= e["pos"][1] < w + 3)]
                res.items[k][label] = res.items[k].get(label, 1) - 1
                removed.append("floor %d: removed %s at %s (it could not be reached)" % (k + 1, label, cell))
            res.access[k] = keep
        # a chest that lost its other half becomes a single chest
        for p, b in list(grid.blocks.items()):
            if b.id == "minecraft:chest" and b.get("type") != "single":
                from materials import DIR_VEC as DV
                from geometry import CW as _CW, CCW as _CCW
                d = _CW[b.get("facing")] if b.get("type") == "left" else _CCW[b.get("facing")]
                vx, vz = DV[d]
                o = grid.get(p[0] + vx, p[1], p[2] + vz)
                if o is None or o.id != "minecraft:chest":
                    grid.blocks[p] = b.with_props(type="single")
        res.notes += removed
        if not removed:
            break
    grid.entities = res.entities


def _entrance_steps(builder):
    """Half-slab steps in front of the four ground-floor doorways (podium top to raised floor)."""
    grid, L, pal = builder.grid, builder.L, builder.pal
    t0 = L.tiers[0]
    a = t0.floor_half + 1
    y = L.foundation_height
    if t0.floor_y - y != 0:
        return
    for f, (vx, vz) in DIR_VEC.items():
        for b in (-1, 0, 1):
            px, pz = (b, vz * a) if vx == 0 else (vx * a, b)
            x, z = L.cx + px, L.cz + pz
            if grid.is_air(x, y, z) and not grid.is_air(x, y - 1, z):
                grid.set(x, y, z, slab(pal.foundation_slab, "bottom"), "interior.entrance")


def _wall_cells(ih, side, lo, hi):
    out = []
    for a in range(lo, hi + 1):
        out.append({"north": (a, -ih), "south": (a, ih), "west": (-ih, a), "east": (ih, a)}[side])
    return out


INTO = {"north": "south", "south": "north", "west": "east", "east": "west"}


def _lights(room, cells, min_dy=3, block_id=None):
    for c in cells:
        if room.inside(c) and c not in room.used:
            F.hanging_lantern(room, c, min_dy=min_dy, block_id=block_id)


# ----------------------------------------------------------------------
# Ground floor: entrance and storage
# ----------------------------------------------------------------------

def _ground(room: F.Room, builder, k, decor, res):
    ih = room.interior_half
    pal = room.pal
    for side in ("north", "south"):
        face = INTO[side]
        for s in (-1, 1):
            if side == "north":
                F.barrel(room, _wall_cells(ih, side, s * 2, s * 2)[0], face, 2)
            pairs = [(3, 4), (7, 8)] if ih >= 8 else [(3, 4)]
            for a, b in pairs:
                # LEFT half must sit so its partner (clockwise of facing) is the other cell
                cw = DIR_VEC[CW[face]]
                c1 = _wall_cells(ih, side, s * a, s * a)[0]
                c2 = _wall_cells(ih, side, s * b, s * b)[0]
                left = c1 if (c1[0] + cw[0], c1[1] + cw[1]) == c2 else c2
                F.chest_pair(room, left, face)
            if ih >= 7:
                F.barrel(room, _wall_cells(ih, side, s * 6, s * 6)[0], face, 2)
            if side == "south":
                F.station(room, _wall_cells(ih, side, s * 5, s * 5)[0], "minecraft:crafting_table", None,
                          "crafting table")
                c5 = _wall_cells(ih, side, s * 5, s * 5)[0]
                if room.grid.get(room.cx + c5[0], room.walk_y, room.cz + c5[1]) is not None:
                    room.access.append(("crafting table", _wall_cells(ih - 1, side, s * 5, s * 5)[0], c5))
    # corner barrel stacks
    for sx in (-1, 1):
        for sz in (-1, 1):
            c = (sx * ih, sz * ih)
            F.barrel(room, c, "south" if sz < 0 else "north", 2)
    # west / east: shelving units (barrel cabinets) at the pillar lines
    for side in ("west", "east"):
        face = INTO[side]
        for a in (-6, -2, 2, 6):
            if abs(a) < ih:
                F.barrel(room, _wall_cells(ih, side, a, a)[0], face, 1)
    if not decor:
        return
    # grand entrance: lantern plinths flanking the south doorway, red runner to the stairs
    for s in (-1, 1):
        c = (s * 2, ih)
        if room.free(c):
            room.put(c, log(pal.plinth, "y"), label="entrance plinth")
            F.on_top(room, c, lantern(pal.lantern, False), 1, "lantern")
    for z in range(3, ih + 1):
        F.carpet(room, (0, z), pal.runner)
    # decorative shelving: plants and lanterns on the barrel cabinets
    plants = ["minecraft:potted_bamboo", "minecraft:potted_cherry_sapling"]
    i = 0
    for side in ("west", "east"):
        for a in (-6, -2, 2, 6):
            c = _wall_cells(ih, side, a, a)[0]
            b = room.grid.get(room.cx + c[0], room.walk_y, room.cz + c[1])
            if b is not None and b.id == "minecraft:barrel":
                blk = make_block(plants[i % 2]) if a in (-6, 6) else lantern(pal.lantern, False)
                F.on_top(room, c, blk, 1, "shelf decoration")
                i += 1
    _lights(room, [(-5, -5), (5, 5), (-5, 5), (5, -7), (-7, 0), (7, 0), (0, -6), (0, 6)], min_dy=4)


# ----------------------------------------------------------------------
# Second floor: workshop
# ----------------------------------------------------------------------

def _workshop(room: F.Room, builder, k, decor, res):
    ih = room.interior_half
    n = "north"
    line = [("minecraft:furnace", "furnace"), ("minecraft:furnace", "furnace"),
            ("minecraft:blast_furnace", "blast furnace"), ("minecraft:blast_furnace", "blast furnace"),
            ("minecraft:smoker", "smoker"), ("minecraft:smoker", "smoker")]
    for i, (bid, label) in enumerate(line):
        a = -(2 + i)
        if a < -ih:
            break
        F.station(room, (a, -ih), bid, "south", label, lit=False)
    # fuel and ore storage on the north wall, east half
    F.chest_pair(room, (2, -ih), "south") or None
    for a in range(4, ih + 1):
        F.barrel(room, (a, -ih), "south", 1)
    # smithing corner on the west wall
    smith = [("minecraft:anvil", "anvil", dict(facing="north")), ("minecraft:smithing_table", "smithing table", {}),
             ("minecraft:grindstone", "grindstone", dict(face="floor", facing="north")),
             ("minecraft:stonecutter", "stonecutter", dict(facing="north"))]
    for i, (bid, label, props) in enumerate(smith):
        c = (-ih, -(2 + i))
        if room.free(c):
            room.put(c, make_block(bid, **props), label=label, front=(c[0] + 1, c[1]))
    for i, (bid, label, props) in enumerate([("minecraft:anvil", "anvil", dict(facing="north")),
                                             ("minecraft:grindstone", "grindstone",
                                              dict(face="floor", facing="north"))]):
        c = (-ih, 2 + i)
        if room.free(c):
            room.put(c, make_block(bid, **props), label=label, front=(c[0] + 1, c[1]))
    # crafting stations on the south wall, each flanked by storage
    for s in (-1, 1):
        if F.station(room, (s * 3, ih), "minecraft:crafting_table", None, "crafting table"):
            room.access.append(("crafting table", (s * 3, ih - 1), (s * 3, ih)))
        F.barrel(room, (s * 2, ih), "north", 1)
        F.barrel(room, (s * 4, ih), "north", 1)
        F.chest_pair(room, (s * 6, ih) if s < 0 else (s * 5, ih), "north") if ih >= 6 else None
    # tool storage on the east wall
    for a in (2, 3, 4, 5, 6):
        if a <= ih:
            F.barrel(room, (ih, a), "west", 1)
    if not decor:
        return
    # tool racks above the east-wall barrels and the smithing corner
    for a in (2, 3, 4, 5, 6):
        if a <= ih:
            F.wall_rack(room, (ih, a), "east", 1)
    for a in (-2, -3, -4, -5):
        F.wall_rack(room, (-ih, a), "west", 2)
    _lights(room, [(-4, -5), (4, 5), (-4, 5), (-6, 0), (6, -6), (0, -6), (0, 6)], min_dy=3)


# ----------------------------------------------------------------------
# Third floor: enchanting and brewing
# ----------------------------------------------------------------------

def _enchanting(room: F.Room, builder, k, decor, res):
    ih = room.interior_half
    pal = room.pal
    grid = room.grid
    # enchanting setup in the south-west quadrant, opening toward the room
    if ih >= 7:
        centre = (-(ih - 2), ih - 2)
        shelves = F.enchanting_setup(room, centre, "east", skip=((centre[0] + 2, centre[1] - 2),))
        tx, tz = room.cx + centre[0], room.cz + centre[1]
        res.enchanting_power[k] = F.count_enchanting_power(grid, tx, room.walk_y, tz)
    else:
        res.notes.append("floor %d is too small for a full 15-bookshelf enchanting ring" % (k + 1))
        c = (-(ih - 1), ih - 1)
        F.station(room, c, "minecraft:enchanting_table", None, "enchanting table")
    # brewing bench on the north wall
    bench = [("minecraft:brewing_stand", "brewing stand", {}), ("minecraft:water_cauldron", "cauldron",
                                                                dict(level=3)),
             ("minecraft:brewing_stand", "brewing stand", {})]
    for i, (bid, label, props) in enumerate(bench):
        c = (-(2 + i), -ih)
        if room.free(c):
            room.put(c, make_block(bid, **props), label=label, front=(c[0], c[1] + 1))
    F.barrel(room, (-5, -ih), "south", 1)
    F.chest_pair(room, (-6, -ih), "south") if ih >= 7 else None
    # study corner: lectern between reading shelves on the east wall
    F.station(room, (ih, 4), "minecraft:lectern", "west", "lectern")
    for a in (2, 3, 5, 6):
        c = (ih, a)
        if a <= ih and room.free(c):
            room.put(c, make_block("minecraft:bookshelf"))
            room.put(c, make_block("minecraft:bookshelf"), dy=1, floor_item=False)
    F.chest_pair(room, (3, ih), "north")
    F.barrel(room, (5, ih), "north", 1)
    if not decor:
        return
    if ih >= 7:
        cxx, czz = -(ih - 2), ih - 2
        for c in ((cxx - 2, czz + 2), (cxx + 2, czz + 2), (cxx - 2, czz - 2)):
            b = grid.get(room.cx + c[0], room.walk_y + 1, room.cz + c[1])
            if b is not None and b.id == "minecraft:bookshelf":
                F.on_top(room, c, make_block("minecraft:candle", candles=3, lit=True), 2, "candles")
        F.hanging_lantern(room, (cxx, czz), min_dy=3, block_id=pal.soul_light)
    for c in ((ih, 2), (ih, 6)):
        b = grid.get(room.cx + c[0], room.walk_y + 1, room.cz + c[1])
        if b is not None and b.id == "minecraft:bookshelf":
            F.on_top(room, c, make_block("minecraft:candle", candles=2, lit=True), 2, "candles")
    F.on_top(room, (-5, -ih), make_block("minecraft:potted_azalea_bush"), 1, "plant")
    _lights(room, [(-3, -5), (4, 4), (6, -6), (0, -5), (0, 5), (-5, 0)], min_dy=3)
    _lights(room, [(5, -6)], min_dy=3, block_id=pal.soul_light)


# ----------------------------------------------------------------------
# Fourth floor: living quarters
# ----------------------------------------------------------------------

def _living(room: F.Room, builder, k, decor, res):
    ih = room.interior_half
    pal = room.pal
    F.bed(room, (-ih, 4), "west")
    F.barrel(room, (-ih, 3), "east", 1)                 # nightstand
    # personal storage on the north wall
    F.chest_pair(room, (-2, -ih), "south")
    F.chest_pair(room, (-4, -ih), "south")
    F.barrel(room, (-ih, -ih), "south", 2)
    # wardrobe: armor stands against the south wall
    if decor:
        F.armor_stand(room, (3, ih), "north")
        F.armor_stand(room, (5, ih), "north")
    # shelving on the east wall
    for a in (3, 5):
        F.barrel(room, (ih, a), "west", 1)
    if not decor:
        return
    F.on_top(room, (-ih, 3), lantern(pal.lantern, False), 1, "bedside lantern")
    F.on_top(room, (ih, 3), make_block("minecraft:potted_cherry_sapling"), 1, "plant")
    F.on_top(room, (ih, 5), make_block("minecraft:potted_bamboo"), 1, "plant")
    F.carpet(room, (-ih + 2, 4), pal.mat)
    F.carpet(room, (-ih + 2, 5), pal.mat)
    # low tea table with cushions (chabudai and zabuton)
    tc = (-4, -3)
    if F.low_table(room, tc):
        for c in ((tc[0] - 1, tc[1]), (tc[0] + 1, tc[1]), (tc[0], tc[1] + 1)):
            F.carpet(room, c, pal.cushion)
    _lights(room, [(-4, 4), (4, 4), (-4, -4), (5, -6), (0, 5), (0, -5)], min_dy=3)


# ----------------------------------------------------------------------
# Top floor: observation and trophy room
# ----------------------------------------------------------------------

def _observation(room: F.Room, builder, k, decor, res):
    ih = room.interior_half
    pal = room.pal
    grid, L = room.grid, builder.L
    t = L.tiers[k]
    # balcony door in the south window bay (observation deck outside)
    x, z = L.cx, L.cz + t.body_half
    w = room.walk_y
    outside = grid.get(x, t.floor_y, z + 1)
    if outside is not None and t.wall_rows >= 3:
        for y, half in ((w, "lower"), (w + 1, "upper")):
            grid.set(x, y, z, make_block(pal.door_balcony, facing="south", half=half, hinge="left", open=False),
                     room.component, allow=("tier%d.wall" % (k + 1),))
        room.items["balcony door"] = 1
        room.access.append(("balcony door", (0, ih), None))
    # map wall: cartography table under a 3x2 grid of item frames on the north wall
    if F.station(room, (-3, -ih), "minecraft:cartography_table", None, "cartography table"):
        room.access.append(("map wall", (-3, -ih + 1), (-3, -ih)))
    # display plinths on the west wall
    for a in (-3, 3):
        c = (-ih, a)
        if room.free(c):
            room.put(c, log(pal.plinth, "y"), label="display plinth", front=(c[0] + 1, c[1]))
    if not decor:
        return
    for a in (-4, -3, -2):
        for dy in (1, 2):
            F.item_frame(room, (a, -ih), dy, "south", "map frame")
    for a in (-3, 3):
        F.item_frame(room, (-ih, a), 1, "up", "display frame")
    F.armor_stand(room, (-4, ih), "north")
    # compact seating by the south-east window
    if F.low_table(room, (4, 4), top=True):
        F.chair(room, (3, 4), "west")
        F.chair(room, (5, 4), "east")
    _lights(room, [(-3, 3), (3, -3), (0, -4), (-4, 0), (3, 4)], min_dy=3)


def _storage_floor(room: F.Room, builder, k, decor, res):
    """Extra middle floors (more than 5 tiers): plain storage."""
    ih = room.interior_half
    for side in ("north", "south", "west", "east"):
        face = INTO[side]
        for a in range(2, ih + 1):
            for s in (-1, 1):
                F.barrel(room, _wall_cells(ih, side, s * a, s * a)[0], face, 1)
    if decor:
        _lights(room, [(-4, -4), (4, 4), (-4, 4), (4, -4)], min_dy=3)
