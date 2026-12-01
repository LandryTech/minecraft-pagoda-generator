"""Litematica (.litematic) export and post-export verification via Litemapy.

Litemapy API used (checked against litemapy 0.11.0b0 source):
    Region(x, y, z, width, height, length)
    region[x, y, z] = BlockState(block_id, **properties)
    Region.as_schematic(name, author, description, mc_version)
    Schematic.save(path)            (writes Litematica format v6.1 by default)
    Schematic.load(path)
    Schematic.mc_version / lm_version / lm_subversion / regions / name / author / description
    Region.width / height / length / x / y / z / count_blocks() / palette

Litematica builds for Minecraft 1.20.4 and older read schematic format up to
version 6, which is what Litemapy writes by default.
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field

from litemapy import Schematic, Region, BlockState
from litemapy.minecraft import Entity
from nbtlib.tag import Compound, List, Double, Float, Byte, Int, String

from geometry import BlockGrid
from materials import DATA_VERSION

LITEMATIC_VERSION = 6
AIR = "minecraft:air"


@dataclass
class ExportReport:
    path: str
    ok: bool
    checks: list = field(default_factory=list)   # (name, passed, detail)

    def text(self) -> str:
        lines = ["Export verification: %s" % ("PASS" if self.ok else "FAIL"), "  file: %s" % self.path]
        for name, passed, detail in self.checks:
            lines.append("  [%s] %s: %s" % ("ok" if passed else "!!", name, detail))
        return "\n".join(lines)


def grid_to_region(grid: BlockGrid, region_name: str = "pagoda") -> Region:
    sx, sy, sz = grid.size
    reg = Region(0, 0, 0, sx, sy, sz)
    cache: dict = {}
    for (x, y, z), b in grid.items():
        bs = cache.get(b)
        if bs is None:
            bs = BlockState(b.id, **dict(b.props))
            cache[b] = bs
        reg[x, y, z] = bs
    for ent in getattr(grid, "entities", []):
        reg.entities.append(entity_from_dict(ent))
    return reg


_TAGS = {"byte": Byte, "int": Int, "float": Float, "double": Double, "string": String}


def entity_from_dict(ent: dict) -> Entity:
    """Entity NBT as Minecraft 1.20 reads it. Pos is relative to the region (Litematica
    adds the placement origin); Rotation must be a list of floats, not doubles."""
    x, y, z = ent["pos"]
    data = Compound({
        "id": String(ent["id"]),
        "Pos": List[Double]([Double(x), Double(y), Double(z)]),
        "Rotation": List[Float]([Float(ent.get("yaw", 0.0)), Float(ent.get("pitch", 0.0))]),
        "Motion": List[Double]([Double(0.0), Double(0.0), Double(0.0)]),
    })
    for k, (kind, v) in ent.get("extra", {}).items():
        data[k] = _TAGS[kind](v)
    return Entity(data)


def export_litematic(grid: BlockGrid, path: str, name: str, author: str, description: str) -> Schematic:
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    reg = grid_to_region(grid)
    schem = reg.as_schematic(name=name, author=author, description=description, mc_version=DATA_VERSION)
    schem.save(path)
    return schem


def verify_litematic(path: str, grid: BlockGrid, name: str) -> ExportReport:
    """Reload the file and compare it to the in-memory grid."""
    checks = []
    schem = Schematic.load(path)
    checks.append(("data version", schem.mc_version == DATA_VERSION,
                   "%d (expected %d, Minecraft 1.20.1)" % (int(schem.mc_version), DATA_VERSION)))
    checks.append(("litematic format", schem.lm_version == LITEMATIC_VERSION,
                   "v%d.%d (Litematica for 1.20.1 reads up to v6)" % (int(schem.lm_version), int(schem.lm_subversion))))
    checks.append(("metadata name", schem.name == name, repr(schem.name)))
    checks.append(("metadata author/description", bool(schem.author) and bool(schem.description),
                   "%r / %r" % (schem.author, schem.description[:50])))
    checks.append(("region count", len(schem.regions) == 1, str(len(schem.regions))))
    reg = list(schem.regions.values())[0]
    dims = (reg.width, reg.height, reg.length)
    checks.append(("region dimensions", dims == grid.size, "%s (expected %s)" % (dims, grid.size)))
    checks.append(("region origin", (reg.x, reg.y, reg.z) == (0, 0, 0), str((reg.x, reg.y, reg.z))))
    checks.append(("enclosing size", (schem.width, schem.height, schem.length) == grid.size,
                   str((schem.width, schem.height, schem.length))))

    expected = Counter(b.id for b in grid.blocks.values())
    expected_states = Counter(str(b) for b in grid.blocks.values())
    found = Counter()
    found_states = Counter()
    mismatches = 0
    for x in reg.range_x():
        for y in reg.range_y():
            for z in reg.range_z():
                bs = reg[x, y, z]
                if bs.id == AIR:
                    if (x, y, z) in grid.blocks:
                        mismatches += 1
                    continue
                found[bs.id] += 1
                props = dict(bs.properties())
                found_states[bs.id + ("[" + ",".join("%s=%s" % kv for kv in sorted(props.items())) + "]"
                                      if props else "")] += 1
                gb = grid.blocks.get((x, y, z))
                if gb is None or gb.id != bs.id or dict(gb.props) != props:
                    mismatches += 1
    checks.append(("non-air block count", reg.count_blocks() == len(grid),
                   "%d (expected %d)" % (reg.count_blocks(), len(grid))))
    checks.append(("block counts by id", found == expected, "%d ids match" % len(expected)
                   if found == expected else "differences: %s" % dict((found - expected) + (expected - found))))
    checks.append(("block states", found_states == expected_states and mismatches == 0,
                   "%d distinct states, %d position mismatches" % (len(found_states), mismatches)))
    want_ents = Counter(ent["id"] for ent in getattr(grid, "entities", []))
    got_ents = Counter(str(en.id) for en in reg.entities)
    rot_ok = all(en.to_nbt()["Rotation"].subtype is Float for en in reg.entities) if reg.entities else True
    checks.append(("entities", got_ents == want_ents and rot_ok,
                   ", ".join("%d %s" % (n, i.split(":")[1]) for i, n in sorted(got_ents.items())) or "none"))
    air_in_palette = any(b.id == AIR for b in reg.palette)
    checks.append(("air handling", air_in_palette and AIR not in found,
                   "air is palette entry 0; empty cells stored as air, never placed explicitly"))
    ok = all(c[1] for c in checks)
    return ExportReport(path, ok, checks)


def export_test_schematic(path: str) -> ExportReport:
    """Phase 1 test: a tiny region with directional blocks, saved and reloaded."""
    from materials import stairs, log, lantern, make_block, slab, trapdoor
    g = BlockGrid(4, 3, 4)
    g.set(0, 0, 0, make_block("minecraft:stone_bricks"), "test")
    g.set(1, 0, 0, stairs("minecraft:dark_oak_stairs", "east", "bottom"), "test")
    g.set(2, 0, 0, slab("minecraft:spruce_slab", "top"), "test")
    g.set(3, 0, 0, log("minecraft:stripped_dark_oak_log", "x"), "test")
    g.set(0, 1, 0, lantern(hanging=False), "test")
    g.set(1, 1, 1, trapdoor("minecraft:dark_oak_trapdoor", "south", "top", True), "test")
    g.set(3, 2, 3, make_block("minecraft:glass_pane"), "test")
    export_litematic(g, path, "phase1-test", "pagoda generator", "Litemapy export test")
    return verify_litematic(path, g, "phase1-test")
