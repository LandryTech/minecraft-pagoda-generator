"""Tower style tests. Run with: python -m unittest discover -s tests -v"""
import os
import sys
import tempfile
import unittest
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import PagodaConfig, default_config                       # noqa: E402
from geometry import cheb                                              # noqa: E402
from materials import DIR_VEC, is_copper, check_state                  # noqa: E402
from pagoda_generator import generate, plan_layout                     # noqa: E402
from roof_generator import RectRoof, CompositeRoof, RoofSpec, height_field  # noqa: E402
from validation import validate                                        # noqa: E402
from schematic_exporter import export_litematic, verify_litematic      # noqa: E402

TOWER_JSON = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "configs", "tower.json")


def tower_cfg(**kw):
    cfg = PagodaConfig.load(TOWER_JSON)
    for k, v in kw.items():
        if k.startswith("tower_"):
            setattr(cfg.tower, k[6:], v)
        else:
            setattr(cfg, k, v)
    return cfg


class TestRectRoof(unittest.TestCase):
    def roof(self, **kw):
        base = dict(cx=0, cz=0, hx=9.5, hz=9.5, eave_y=10.5, rise=9.0, ridge_axis="x", setback=4)
        base.update(kw)
        return RectRoof(**base)

    def test_ridge_and_gable_zone(self):
        r = self.roof()
        self.assertEqual(r.gable_l, 5)
        self.assertIsNone(r.face(0, 0))
        self.assertIsNone(r.face(5, 0))           # ridge runs to the gable
        self.assertEqual(r.face(0, 4), "south")
        self.assertEqual(r.face(8, 1), "east")     # hipped end beyond the gable
        self.assertTrue(r.is_hip(8, 8))
        self.assertFalse(r.is_hip(3, 3))           # no hips inside the gable zone

    def test_slope_never_inverts(self):
        r = self.roof()
        hf = height_field(r)
        for (x, z), h in hf.items():
            f = r.face(x, z)
            if f is None or r.is_hip(x, z):
                continue
            vx, vz = DIR_VEC[f]
            inner = hf.get((x - vx, z - vz))
            if inner is not None and not r.is_hip(x - vx, z - vz):
                self.assertGreaterEqual(inner, h, (x, z))

    def test_gable_step_exists(self):
        r = self.roof()
        hf = height_field(r)
        # at the ridge the gable column is much higher than the hipped column beyond it
        self.assertGreaterEqual(hf[(5, 0)] - hf[(6, 0)], 4)


class TestTower(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.b, cls.g = generate(tower_cfg())
        cls.L = cls.b.L

    def test_validates_cleanly(self):
        rep = validate(self.g, self.L, palette=self.b.pal)
        self.assertTrue(rep.valid, rep.text())
        self.assertFalse(rep.warnings, rep.text())
        self.assertEqual(self.g.overlaps, [])

    def test_proportions(self):
        self.assertEqual(len(self.L.tiers), 4)
        self.assertTrue(55 <= self.L.total_height <= 60, self.L.total_height)
        widths = [t.body_width for t in self.L.tiers]
        self.assertEqual(widths, sorted(widths, reverse=True))
        top = self.L.tiers[-1].roof
        bottom = self.L.tiers[0].roof
        self.assertLess(2 * top.eave_half + 1, 0.75 * (2 * bottom.eave_half + 1))

    def test_hip_and_gable_top(self):
        top = self.L.tiers[-1].roof
        self.assertIsInstance(top, RectRoof)
        self.assertIsNotNone(top.setback)
        res = self.b.roofs[len(self.L.tiers) - 1]
        self.assertEqual(len(res.ridge_ends), 2)
        for (x, y, z) in res.ridge_ends:
            self.assertTrue(is_copper(self.g.get(x, y, z).id))
        infill = [p for p, b in self.g.items() if b.id == self.b.pal.gable_infill
                  and self.g.owner[p] == top.component]
        self.assertGreater(len(infill), 20)

    def test_wings_and_dormers(self):
        t0 = self.L.tiers[0].roof
        self.assertIsInstance(t0, CompositeRoof)
        self.assertEqual(len(t0.parts), 5)
        self.assertIsInstance(self.L.tiers[-2].roof, CompositeRoof)
        wing_walls = [c for c in set(self.g.owner.values()) if c.startswith("wing.") and c.endswith(".wall")]
        self.assertEqual(len(wing_walls), 4)
        self.assertLess(self.L.wings["wall_top"], self.L.tiers[0].wall_top)
        # gable boards on every wing (above the wing walls, owned by the merged roof)
        cx, cz = self.L.cx, self.L.cz
        for side, (vx, vz) in DIR_VEC.items():
            boards = [p for p, b in self.g.items() if b.id == self.b.pal.gable_infill
                      and self.g.owner[p] == t0.component and ((p[0] - cx) * vx + (p[2] - cz) * vz) > 12]
            self.assertTrue(boards, side)

    def test_entrances_open_with_steps(self):
        cx, cz = self.L.cx, self.L.cz
        fy = self.L.tiers[0].floor_y
        a = self.L.wings["outer"]
        for side, (vx, vz) in DIR_VEC.items():
            x, z = cx + vx * a, cz + vz * a
            self.assertTrue(self.g.is_air(x, fy + 1, z) and self.g.is_air(x, fy + 2, z), side)
            step = self.g.get(cx + vx * (a + 2), fy, cz + vz * (a + 2))
            self.assertTrue(step is not None and step.id.endswith("_slab"), side)

    def test_terrace(self):
        cx, cz, T = self.L.cx, self.L.cz, self.L.terrace["half"]
        fh = self.L.terrace["height"]
        walls = [b for p, b in self.g.items() if b.id == self.b.pal.terrace_wall and p[1] == fh]
        self.assertGreater(len(walls), 50)
        self.assertTrue(any("low" in (b.get("east"), b.get("north")) for b in walls))
        stairs = Counter(c for c in self.g.owner.values() if c == "terrace.stairs")
        self.assertTrue(stairs)
        front = [p for p, c in self.g.owner.items() if c == "terrace.stairs" and p[2] > cz + T]
        back = [p for p, c in self.g.owner.items() if c == "terrace.stairs" and p[2] < cz - T]
        self.assertGreater(len(front), len(back))

    def test_pavilions(self):
        self.assertEqual(len(self.L.pavilions), 2)
        (x1, z1), (x2, z2) = (p["centre"] for p in self.L.pavilions)
        self.assertEqual(z1, z2)
        self.assertEqual(x1 + x2, 2 * self.L.cx)
        for i in (1, 2):
            roof = [p for p, c in self.g.owner.items() if c == "pavilion%d.roof" % i]
            self.assertTrue(roof)
            self.assertTrue([p for p, c in self.g.owner.items() if c == "pavilion%d.pillar" % i])

    def test_lit_windows(self):
        lights = [p for p, c in self.g.owner.items() if c.endswith(".light")]
        self.assertGreater(len(lights), 40)
        panes = sum(1 for b in self.g.blocks.values() if b.id == "minecraft:glass_pane")
        self.assertGreater(panes, 300)

    def test_states_and_export(self):
        for b in set(self.g.blocks.values()):
            self.assertEqual(check_state(b.id, b.prop_dict), [], str(b))
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "t.litematic")
            export_litematic(self.g, p, "Tower", "a", "d")
            rep = verify_litematic(p, self.g, "Tower")
            self.assertTrue(rep.ok, rep.text())

    def test_variants(self):
        for kw in ({"tiers": 3}, {"tiers": 5}, {"base_width": 17}, {"base_width": 25},
                   {"tower_pavilions": False}, {"tower_dormers": False}, {"detail_density": 0.0}):
            b, g = generate(tower_cfg(**kw))
            rep = validate(g, b.L, palette=b.pal)
            self.assertTrue(rep.valid, "%s\n%s" % (kw, rep.text()))

    def test_target_height(self):
        # the top roof absorbs the remainder; it never dips into the walls, so allow one block
        for h in (55, 58, 60):
            self.assertLessEqual(abs(plan_layout(tower_cfg(target_height=h)).total_height - h), 1)

    def test_build_phases(self):
        for phase in (2, 3, 4, 5):
            b, g = generate(tower_cfg(), phase)
            rep = validate(g, b.L, full=phase >= 4, complete=phase >= 5, palette=b.pal)
            self.assertTrue(rep.valid, "phase %d\n%s" % (phase, rep.text()))

    def test_pagoda_style_untouched(self):
        cfg = default_config()
        self.assertEqual(cfg.style, "pagoda")
        L = plan_layout(cfg)
        self.assertIsInstance(L.tiers[-1].roof, RoofSpec)
        self.assertFalse(hasattr(L, "wings"))


if __name__ == "__main__":
    unittest.main()



# ---------------------------------------------------------------- window styles
class TestWindowStyles(unittest.TestCase):
    STYLES = {
        "koshi": {"minecraft:acacia_trapdoor"},
        "shoji": {"minecraft:birch_trapdoor", "minecraft:spruce_trapdoor"},
        "shitomido": {"minecraft:oak_trapdoor", "minecraft:spruce_trapdoor"},
    }

    def _cfg(self, style):
        import json
        d = json.load(open(TOWER_JSON))
        d["tower"]["window_style"] = style
        return PagodaConfig.from_dict(d)

    def test_styles_validate(self):
        for style, ids in self.STYLES.items():
            with self.subTest(style=style):
                b, g = generate(self._cfg(style))
                rep = validate(g, b.L, palette=b.pal)
                self.assertEqual(rep.findings, [])
                used = {blk.id for _, blk in g.items()}
                self.assertNotIn("minecraft:glass_pane", used)
                self.assertTrue(ids <= used)
                # every window panel is an open trapdoor standing in the wall plane
                for (x, y, z), blk in g.items():
                    if blk.id in ids and g.owner.get((x, y, z), "").endswith(".wall"):
                        self.assertEqual(blk.get("open"), "true")

    def test_glass_is_default(self):
        b, g = generate(PagodaConfig.from_dict(__import__("json").load(open(TOWER_JSON))))
        self.assertIn("minecraft:glass_pane", {blk.id for _, blk in g.items()})

    def test_bad_style_rejected(self):
        with self.assertRaises(ValueError):
            self._cfg("stained")
