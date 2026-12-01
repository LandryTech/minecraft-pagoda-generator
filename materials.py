"""Block palette and block-state definitions.

Every block the generator places goes through `make_block`, which:
  * checks the id exists in Minecraft 1.20.1,
  * checks every property name and value against the 1.20.1 block-state table,
  * fills in every missing property with the vanilla default,
so each block in the schematic is a complete, valid block state.

The table in data/blockstates_1.20.1.json was extracted from
PrismarineJS/minecraft-data (pc/1.20/blocks.json, which 1.20.1 uses).
"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field, fields, asdict
from functools import lru_cache

MC_VERSION = "1.20.1"
DATA_VERSION = 3465

_SCHEMA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "blockstates_1.20.1.json")


@lru_cache(maxsize=1)
def schema() -> dict:
    with open(_SCHEMA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    if data.get("data_version") != DATA_VERSION:
        raise RuntimeError("Block-state table does not match data version %d" % DATA_VERSION)
    return data["blocks"]


class BlockStateError(ValueError):
    pass


@dataclass(frozen=True)
class Block:
    """Immutable, hashable full block state."""
    id: str
    props: tuple = ()  # sorted tuple of (name, value) string pairs

    def get(self, name: str, default=None):
        for k, v in self.props:
            if k == name:
                return v
        return default

    @property
    def prop_dict(self) -> dict:
        return dict(self.props)

    def with_props(self, **changes) -> "Block":
        d = dict(self.props)
        d.update({k: _to_str(v) for k, v in changes.items()})
        return make_block(self.id, **d)

    @property
    def short(self) -> str:
        return self.id.split(":", 1)[1]

    def __str__(self) -> str:
        if not self.props:
            return self.id
        return self.id + "[" + ",".join("%s=%s" % kv for kv in self.props) + "]"


def _to_str(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return str(v)


def _norm_id(block_id: str) -> str:
    return block_id if ":" in block_id else "minecraft:" + block_id


def block_exists(block_id: str) -> bool:
    return _norm_id(block_id) in schema()


def check_state(block_id: str, props: dict) -> list[str]:
    """Return a list of problems with this block state (empty list = valid)."""
    problems = []
    bid = _norm_id(block_id)
    entry = schema().get(bid)
    if entry is None:
        return ["unknown block id %s" % bid]
    allowed = entry["properties"]
    for k, v in props.items():
        if k not in allowed:
            problems.append("%s has no property '%s'" % (bid, k))
        elif v not in allowed[k]:
            problems.append("%s.%s=%s not in %s" % (bid, k, v, allowed[k]))
    for k in allowed:
        if k not in props:
            problems.append("%s missing property '%s'" % (bid, k))
    return problems


@lru_cache(maxsize=4096)
def _make_block_cached(bid: str, items: tuple) -> Block:
    entry = schema().get(bid)
    if entry is None:
        raise BlockStateError("Unknown block id for %s: %s" % (MC_VERSION, bid))
    full = dict(entry["defaults"])
    for k, v in items:
        if k not in entry["properties"]:
            raise BlockStateError("%s has no property '%s' (valid: %s)" % (bid, k, list(entry["properties"])))
        if v not in entry["properties"][k]:
            raise BlockStateError("%s.%s=%s invalid (valid: %s)" % (bid, k, v, entry["properties"][k]))
        full[k] = v
    return Block(bid, tuple(sorted(full.items())))


def make_block(block_id: str, **props) -> Block:
    bid = _norm_id(block_id)
    items = tuple(sorted((k, _to_str(v)) for k, v in props.items()))
    return _make_block_cached(bid, items)


def has_property(block_id: str, name: str) -> bool:
    entry = schema().get(_norm_id(block_id))
    return bool(entry) and name in entry["properties"]


# --------------------------------------------------------------------------
# Block families
# --------------------------------------------------------------------------

def is_stairs(b: Block | None) -> bool:
    return b is not None and b.id.endswith("_stairs")


def is_slab(b: Block | None) -> bool:
    return b is not None and b.id.endswith("_slab")


def is_fence(b: Block | None) -> bool:
    return b is not None and b.id.endswith("_fence")


def is_pane(b: Block | None) -> bool:
    return b is not None and (b.id.endswith("glass_pane") or b.id == "minecraft:iron_bars")


def is_trapdoor(b: Block | None) -> bool:
    return b is not None and b.id.endswith("_trapdoor")


_NON_FULL_SUFFIXES = ("_stairs", "_slab", "_fence", "_fence_gate", "_trapdoor", "_door", "_pane",
                      "_wall", "lantern", "chain", "_button", "_pressure_plate", "torch", "_carpet")


def is_copper(block_id: str) -> bool:
    return "copper" in block_id and not block_id.endswith(("copper_ore", "raw_copper_block"))


def is_unwaxed_copper(block_id: str) -> bool:
    """Copper blocks that oxidise over time (anything copper that is not waxed)."""
    bid = _norm_id(block_id)
    return is_copper(bid) and not bid.startswith("minecraft:waxed_")


_NON_FULL_IDS = {"minecraft:air", "minecraft:glass_pane", "minecraft:chain", "minecraft:lantern",
                 "minecraft:soul_lantern", "minecraft:water", "minecraft:bubble_column", "minecraft:chest",
                 "minecraft:brewing_stand", "minecraft:cauldron", "minecraft:water_cauldron", "minecraft:anvil",
                 "minecraft:grindstone", "minecraft:enchanting_table", "minecraft:lectern", "minecraft:flower_pot",
                 "minecraft:stonecutter", "minecraft:soul_sand"}


def is_full_cube(b: Block | None) -> bool:
    """True for solid full cubes (planks, logs, stone bricks...). Used for connections."""
    if b is None:
        return False
    if b.id in _NON_FULL_IDS or b.id.startswith("minecraft:potted_") or b.id.endswith(("_bed", "candle")):
        return False
    if is_slab(b):
        return b.get("type") == "double"
    return not b.id.endswith(_NON_FULL_SUFFIXES)


# --------------------------------------------------------------------------
# Typed constructors
# --------------------------------------------------------------------------

HORIZONTAL = ("north", "east", "south", "west")
DIR_VEC = {"north": (0, -1), "south": (0, 1), "east": (1, 0), "west": (-1, 0)}
OPPOSITE = {"north": "south", "south": "north", "east": "west", "west": "east"}


def stairs(block_id: str, facing: str, half: str = "bottom", shape: str = "straight") -> Block:
    return make_block(block_id, facing=facing, half=half, shape=shape)


def slab(block_id: str, kind: str = "bottom") -> Block:
    return make_block(block_id, type=kind)


def log(block_id: str, axis: str = "y") -> Block:
    return make_block(block_id, axis=axis)


def trapdoor(block_id: str, facing: str = "north", half: str = "bottom", open_: bool = False) -> Block:
    return make_block(block_id, facing=facing, half=half, open=open_)


def lantern(block_id: str = "minecraft:lantern", hanging: bool = False) -> Block:
    return make_block(block_id, hanging=hanging)


def chain(block_id: str = "minecraft:chain", axis: str = "y") -> Block:
    return make_block(block_id, axis=axis)


def simple(block_id: str) -> Block:
    return make_block(block_id)


# --------------------------------------------------------------------------
# Palette
# --------------------------------------------------------------------------

@dataclass
class Palette:
    """Role -> block id. Change any entry (or pass overrides in the JSON config).

    Default scheme: spruce structure, mangrove warmth at transitions and
    undersides, dark oak roofs and outlines, stone brick foundation, and a few
    waxed exposed copper ornaments.
    """
    # Stone foundation
    foundation: str = "minecraft:stone_bricks"
    foundation_accent: str = "minecraft:mossy_stone_bricks"
    foundation_cap: str = "minecraft:stone_bricks"
    foundation_stairs: str = "minecraft:stone_brick_stairs"
    foundation_slab: str = "minecraft:stone_brick_slab"
    # Timber frame (spruce)
    pillar: str = "minecraft:spruce_log"
    beam: str = "minecraft:stripped_spruce_log"
    bracket: str = "minecraft:stripped_spruce_log"
    bracket_stairs: str = "minecraft:mangrove_stairs"          # corbel band under the eaves
    # Floors and walls
    floor: str = "minecraft:spruce_planks"
    floor_edge: str = "minecraft:stripped_dark_oak_log"         # dark outline of floors and balconies
    wall: str = "minecraft:spruce_planks"
    wall_base: str = "minecraft:dark_oak_planks"
    window_frame: str = "minecraft:stripped_mangrove_log"       # window heads and sills
    frieze: str = "minecraft:stripped_mangrove_log"             # band between wall top and the deck / roof above
    # Roof surface (dark oak)
    roof_block: str = "minecraft:dark_oak_planks"
    roof_stairs: str = "minecraft:dark_oak_stairs"
    roof_slab: str = "minecraft:dark_oak_slab"
    # Eave edge (rim)
    trim_block: str = "minecraft:dark_oak_planks"
    trim_stairs: str = "minecraft:dark_oak_stairs"
    trim_slab: str = "minecraft:dark_oak_slab"
    # Hip ridges
    ridge_block: str = "minecraft:spruce_planks"
    ridge_slab: str = "minecraft:spruce_slab"
    # Roof underside: boards with rafters running outward
    roof_underside: str = "minecraft:mangrove_planks"
    roof_rafter: str = "minecraft:stripped_spruce_log"
    # Copper ornaments (keep waxed so they never oxidise)
    ornament_block: str = "minecraft:waxed_exposed_copper"
    ornament_cut: str = "minecraft:waxed_exposed_cut_copper"
    ornament_stairs: str = "minecraft:waxed_exposed_cut_copper_stairs"
    ornament_slab: str = "minecraft:waxed_exposed_cut_copper_slab"
    # Details
    railing: str = "minecraft:spruce_fence"
    trapdoor: str = "minecraft:mangrove_trapdoor"               # wall panels, entrance transoms
    window: str = "minecraft:glass_pane"
    lantern: str = "minecraft:lantern"
    chain: str = "minecraft:chain"
    finial_base: str = "minecraft:waxed_exposed_copper"
    finial_post: str = "minecraft:dark_oak_fence"
    finial_ring: str = "minecraft:waxed_exposed_cut_copper_slab"
    # Vertical transport
    stair_slab: str = "minecraft:spruce_slab"                   # spiral stair steps
    stair_landing_slab: str = "minecraft:mangrove_slab"         # the step flush with each floor
    stair_railing: str = "minecraft:dark_oak_fence"
    shaft_wall: str = "minecraft:mangrove_planks"
    shaft_frame: str = "minecraft:stripped_spruce_log"
    shaft_window: str = "minecraft:glass"
    elevator_up_base: str = "minecraft:soul_sand"
    elevator_down_base: str = "minecraft:magma_block"
    door_up: str = "minecraft:spruce_door"
    door_down: str = "minecraft:dark_oak_door"
    door_balcony: str = "minecraft:mangrove_door"
    # Interior furniture
    table_slab: str = "minecraft:dark_oak_slab"
    chair_stairs: str = "minecraft:spruce_stairs"
    counter_slab: str = "minecraft:spruce_slab"
    cushion: str = "minecraft:red_carpet"
    runner: str = "minecraft:red_carpet"
    mat: str = "minecraft:white_carpet"
    bed: str = "minecraft:white_bed"
    plinth: str = "minecraft:stripped_mangrove_log"
    panel_trapdoor: str = "minecraft:spruce_trapdoor"
    soul_light: str = "minecraft:soul_lantern"
    # Tower style
    gable_infill: str = "minecraft:mangrove_planks"           # gable triangle boards
    gable_beam: str = "minecraft:stripped_spruce_log"
    terrace_wall: str = "minecraft:stone_brick_wall"          # terrace balustrade and lantern posts
    terrace_top: str = "minecraft:stone_bricks"
    # Traditional window infills (tower window_style)
    window_koshi: str = "minecraft:acacia_trapdoor"           # koshi: vertical slat grille
    window_shoji: str = "minecraft:birch_trapdoor"            # shoji: paper screen with a fine grid
    window_kickboard: str = "minecraft:spruce_trapdoor"       # solid board under a shoji
    window_lattice: str = "minecraft:oak_trapdoor"            # shitomido: square lattice shutter

    _KIND_RULES = {
        "foundation_stairs": "shape", "bracket_stairs": "shape", "roof_stairs": "shape", "trim_stairs": "shape",
        "ornament_stairs": "shape",
        "foundation_slab": "type", "roof_slab": "type", "trim_slab": "type", "ridge_slab": "type",
        "ornament_slab": "type", "finial_ring": "type",
        "pillar": "axis", "beam": "axis", "bracket": "axis", "floor_edge": "axis", "window_frame": "axis",
        "frieze": "axis", "roof_rafter": "axis",
        "trapdoor": "open", "lantern": "hanging", "chain": "axis",
        "railing": "north", "finial_post": "north", "window": "north",
        "stair_slab": "type", "stair_landing_slab": "type", "stair_railing": "north", "shaft_frame": "axis",
        "door_up": "hinge", "door_down": "hinge", "door_balcony": "hinge", "table_slab": "type",
        "chair_stairs": "shape", "counter_slab": "type", "bed": "part", "plinth": "axis", "panel_trapdoor": "open",
        "soul_light": "hanging", "gable_beam": "axis", "terrace_wall": "up",
        "window_koshi": "open", "window_shoji": "open", "window_kickboard": "open", "window_lattice": "open",
    }

    @classmethod
    def from_overrides(cls, overrides: dict | None) -> "Palette":
        p = cls()
        for k, v in (overrides or {}).items():
            if k not in {f.name for f in fields(cls)}:
                raise KeyError("Unknown palette role '%s'" % k)
            setattr(p, k, _norm_id(v))
        p.validate()
        return p

    def validate(self) -> None:
        """Check each role names a real 1.20.1 block of the right kind."""
        errors = []
        for f in fields(self):
            bid = _norm_id(getattr(self, f.name))
            if not block_exists(bid):
                errors.append("%s: unknown block %s" % (f.name, bid))
                continue
            need = self._KIND_RULES.get(f.name)
            if need and not has_property(bid, need):
                errors.append("%s: %s lacks property '%s' required for this role" % (f.name, bid, need))
            if is_unwaxed_copper(bid):
                errors.append("%s: %s would oxidise; use the waxed variant (minecraft:waxed_%s)"
                              % (f.name, bid, bid.split(":", 1)[1]))
        if errors:
            raise BlockStateError("Invalid palette:\n  " + "\n  ".join(errors))

    def as_dict(self) -> dict:
        return asdict(self)
