"""Phase 7 tests: interior analysis, transport, rooms, furniture, navigation.
Run with: python -m unittest discover -s tests -v
"""
import os
import sys
import tempfile
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import default_config                                   # noqa: E402
from geometry import cheb, CW, CCW                                   # noqa: E402
from materials import DIR_VEC, check_state, is_full_cube             # noqa: E402
from pagoda_generator import generate                                # noqa: E402
from validation import validate                                      # noqa: E402
from interior_validation import validate_navigation, WalkGraph, passable  # noqa: E402
from furniture import count_enchanting_power                         # noqa: E402
from room_layout import analyse_floors                               # noqa: E402
from schematic_exporter import export_litematic, verify_litematic    # noqa: E402


def build(**kw):
    cfg = default_config()
    for k, v in kw.items():
        setattr(cfg, k, v)
    b, g = generate(cfg)
    return b, g


class TestAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b, cls.g = build()
        cls.floors = cls.b.interior.floors

    def test_measured_interiors(self):
        self.assertEqual([f.interior_width for f in self.floors], [19, 17, 15, 13, 11])
        self.assertEqual([f.walk_y for f in self.floors], [t.floor_y + 1 for t in self.b.L.tiers])

    def test_headroom_and_obstructions(self):
        for f in self.floors:
            self.assertGreaterEqual(f.min_headroom if not f.obstructions else
                                    min(h for c, h in f.headroom.items() if c not in f.obstructions), 4)
            self.assertEqual(set(f.obstructions.values()), {"core.pillar"}, f.name)
            self.assertEqual(list(f.obstructions), [(0, 0)])

    def test_roof_limits_only_the_top_floor(self):
        self.assertTrue(self.floors[-1].roof_limited)
        for f in self.floors[:-1]:
            self.assertFalse(f.roof_limited)

    def test_stage_a_places_nothing(self):
        b, g = build(interior_stage="A")
        self.assertFalse([p for p, c in g.owner.items() if c.startswith(("interior", "transport"))])


class TestTransport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b, cls.g = build()
        cls.I = cls.b.interior
        cls.plan = cls.I.plan
        cls.L = cls.b.L

    def test_stair_rises_half_a_block_per_step(self):
        steps = self.plan.steps
        self.assertEqual(len(steps), 2 * (self.L.tiers[-1].floor_y - self.L.tiers[0].floor_y))
        for a, b in zip(steps, steps[1:]):
            self.assertAlmostEqual(b.s - a.s, 0.5)
            self.assertEqual(cheb(*b.cell), 1)

    def test_exits_are_flush_side_cells(self):
        for k, t in enumerate(self.L.tiers[1:], start=1):
            st = self.plan.stair_exit_steps[k]
            self.assertEqual(st.s, t.floor_y + 1)
            self.assertEqual(st.y, t.floor_y)
            self.assertIn(0, st.cell)  # side cell, not a corner

    def test_openings_only_in_the_stairwell(self):
        for (x, y, z) in self.plan.openings:
            self.assertEqual(cheb(x - self.L.cx, z - self.L.cz), 1)

    def test_elevator_shafts(self):
        cx, cz = self.L.cx, self.L.cz
        for name, base in (("up", "minecraft:soul_sand"), ("down", "minecraft:magma_block")):
            s = self.plan.shafts[name]
            x, z = cx + s["cell"][0], cz + s["cell"][1]
            self.assertEqual(self.g.get(x, s["base"], z).id, base)
            for y in range(s["bottom"], s["top"] + 1):
                b = self.g.get(x, y, z)
                self.assertEqual(b.id, "minecraft:bubble_column")
                self.assertEqual(b.get("drag"), "true" if name == "down" else "false")
                for vx, vz in DIR_VEC.values():
                    n = self.g.get(x + vx, y, z + vz)
                    self.assertTrue(n is not None and (is_full_cube(n) or n.id.endswith("_door")), (name, y))

    def test_doors_paired_on_every_floor(self):
        cx, cz = self.L.cx, self.L.cz
        for s in self.plan.shafts.values():
            dx, dz = s["door"]
            for w in self.plan.walk_levels:
                lo, hi = self.g.get(cx + dx, w, cz + dz), self.g.get(cx + dx, w + 1, cz + dz)
                self.assertEqual((lo.get("half"), hi.get("half")), ("lower", "upper"))
                self.assertEqual(lo.get("facing"), hi.get("facing"))

    def test_transport_fits_in_every_floor(self):
        for k, t in enumerate(self.L.tiers):
            for (x, y, z), c in self.g.owner.items():
                if c.startswith("transport") and t.floor_y < y <= t.floor_y + t.wall_rows:
                    self.assertLess(cheb(x - self.L.cx, z - self.L.cz), t.body_half, c)


class TestRoomsAndNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b, cls.g = build()
        cls.I = cls.b.interior
        cls.L = cls.b.L
        cls.nav = validate_navigation(cls.g, cls.L, cls.I.plan, cls.I)

    def test_navigation_passes(self):
        self.assertTrue(self.nav.valid, self.nav.text())
        for r in self.nav.rows:
            self.assertTrue(r["stair_up"] and r["stair_down"], r)
            self.assertTrue(r["elev_up"] and r["elev_down"], r)
            self.assertGreater(r["reachable"], 0)
            self.assertEqual(r["access_ok"], r["access_total"])
        self.assertGreaterEqual(self.nav.stair_headroom, 1.8)

    def test_exterior_still_valid(self):
        rep = validate(self.g, self.L, palette=self.b.pal)
        self.assertTrue(rep.valid, rep.text())
        self.assertFalse(rep.warnings, rep.text())

    def test_required_contents(self):
        need = {
            0: {"chest", "barrel", "crafting table", "hanging lantern", "shelf decoration"},
            1: {"furnace", "blast furnace", "smoker", "anvil", "smithing table", "grindstone", "crafting table"},
            2: {"enchanting table", "bookshelf", "brewing stand", "cauldron"},
            3: {"bed", "armor stand", "chest", "hanging lantern", "plant"},
            4: {"map frame", "display plinth", "armor stand", "chair", "table", "hanging lantern", "balcony door"},
        }
        for k, items in need.items():
            have = {n for n, v in self.I.items[k].items() if v > 0}
            self.assertTrue(items <= have, (k, items - have))

    def test_enchanting_has_full_power(self):
        cx, cz = self.L.cx, self.L.cz
        t = self.L.tiers[2]
        tables = [p for p, b in self.g.items() if b.id == "minecraft:enchanting_table"]
        self.assertEqual(len(tables), 1)
        x, y, z = tables[0]
        self.assertGreaterEqual(count_enchanting_power(self.g, x, y, z), 15)
        for dx in (-1, 0, 1):
            for dz in (-1, 0, 1):
                for dy in (0, 1):
                    if dx or dz:
                        self.assertTrue(self.g.is_air(x + dx, y + dy, z + dz))

    def test_double_chests_are_paired(self):
        for (x, y, z), b in self.g.items():
            if b.id == "minecraft:chest" and b.get("type") != "single":
                d = CW[b.get("facing")] if b.get("type") == "left" else CCW[b.get("facing")]
                vx, vz = DIR_VEC[d]
                o = self.g.get(x + vx, y, z + vz)
                self.assertEqual(o.id, "minecraft:chest")
                self.assertEqual(o.get("facing"), b.get("facing"))
                self.assertNotEqual(o.get("type"), b.get("type"))

    def test_beds_are_whole(self):
        for (x, y, z), b in self.g.items():
            if b.id.endswith("_bed") and b.get("part") == "foot":
                vx, vz = DIR_VEC[b.get("facing")]
                h = self.g.get(x + vx, y, z + vz)
                self.assertEqual((h.id, h.get("part"), h.get("facing")), (b.id, "head", b.get("facing")))

    def test_interior_never_touches_structure(self):
        bad = [o for o in self.g.overlaps if o.new_component.startswith(("interior", "transport"))]
        self.assertEqual(bad, [])
        for (x, y, z), c in self.g.owner.items():
            if c.startswith("interior.f"):
                k = int(c.split(".f")[1]) - 1
                t = self.L.tiers[k]
                if c != "interior.f%d" % (k + 1) or y >= t.floor_y + t.wall_rows + 1:
                    continue
                self.assertLessEqual(cheb(x - self.L.cx, z - self.L.cz), t.body_half)

    def test_lanterns_clear_of_heads(self):
        for (x, y, z), b in self.g.items():
            if b.id.endswith("lantern") and b.get("hanging") == "true" and \
                    self.g.owner.get((x, y, z), "").startswith("interior"):
                k = int(self.g.owner[(x, y, z)].split(".f")[1]) - 1
                self.assertGreaterEqual(y - (self.L.tiers[k].floor_y + 1), 2)

    def test_entities(self):
        ents = self.g.entities
        c = Counter(e["id"] for e in ents)
        self.assertEqual(c["minecraft:armor_stand"], 3)
        self.assertEqual(c["minecraft:item_frame"], 8)
        for e in ents:
            x, y, z = e["pos"]
            self.assertTrue(0 <= x < self.g.size[0] and 0 <= y < self.g.size[1] and 0 <= z < self.g.size[2])
            if e["id"] == "minecraft:item_frame":
                fx, fy, fz = e["cell"]
                self.assertTrue(self.g.is_air(fx, fy, fz))
                vx, vz = DIR_VEC.get(e["facing"], (0, 0))
                vy = 1 if e["facing"] == "up" else 0
                self.assertIsNotNone(self.g.get(fx - vx, fy - vy, fz - vz))

    def test_export_with_entities(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.litematic")
            export_litematic(self.g, p, "T", "a", "d")
            rep = verify_litematic(p, self.g, "T")
            self.assertTrue(rep.ok, rep.text())

    def test_all_states_valid(self):
        for b in set(self.g.blocks.values()):
            self.assertEqual(check_state(b.id, b.prop_dict), [], str(b))


class TestStagesAndVariants(unittest.TestCase):
    def test_stages(self):
        counts = {}
        for st in "BCD":
            b, g = build(interior_stage=st)
            nav = validate_navigation(g, b.L, b.interior.plan, b.interior)
            self.assertTrue(nav.valid, "stage %s\n%s" % (st, nav.text()))
            counts[st] = len([p for p, c in g.owner.items() if c.startswith("interior.f")])
        self.assertEqual(counts["B"], 0)
        self.assertLess(counts["C"], counts["D"])

    def test_variants_navigate(self):
        for kw in ({"tiers": 3}, {"tiers": 7}, {"base_width": 13}, {"base_width": 21}, {"interior_expansion": 0},
                   {"elevator": False}, {"staircase": False}, {"target_height": 38}):
            b, g = build(**kw)
            rep = validate(g, b.L, palette=b.pal)
            self.assertTrue(rep.valid, "%s\n%s" % (kw, rep.text()))
            nav = validate_navigation(g, b.L, b.interior.plan, b.interior)
            self.assertTrue(nav.valid, "%s\n%s" % (kw, nav.text()))

    def test_exterior_only(self):
        b, g = build(interiors=False)
        self.assertIsNone(b.interior)
        self.assertFalse([p for p, c in g.owner.items() if c.startswith(("interior", "transport"))])


class TestWalkModel(unittest.TestCase):
    def test_half_step_ok_full_step_needs_stairs(self):
        from geometry import BlockGrid
        from materials import make_block, slab, stairs
        g = BlockGrid(5, 5, 1)
        for x in range(5):
            g.set(x, 0, 0, make_block("stone_bricks"), "t")
        g.set(1, 1, 0, slab("minecraft:spruce_slab", "bottom"), "t")
        g.set(2, 1, 0, make_block("stone_bricks"), "t")
        wg = WalkGraph(g).build()
        nb = wg.neighbours(((0, 0), 1.0))
        self.assertIn(((1, 0), 1.5), nb)          # half step up: fine
        self.assertNotIn(((2, 0), 2.0), wg.neighbours(((0, 0), 1.0)))
        nb2 = wg.neighbours(((1, 0), 1.5))
        self.assertIn(((2, 0), 2.0), nb2)          # second half step
        self.assertTrue(passable(None))
        self.assertFalse(passable(make_block("minecraft:dark_oak_fence")))


if __name__ == "__main__":
    unittest.main()
