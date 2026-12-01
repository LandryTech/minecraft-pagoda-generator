"""Test suite. Run from the project folder with:
    python -m unittest discover -s tests -v
(pytest also works: python -m pytest tests)
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import PagodaConfig, default_config                       # noqa: E402
from geometry import BlockGrid, resolve_stair_shapes, resolve_connections, cheb, face_of  # noqa: E402
from materials import (make_block, stairs, BlockStateError, Palette, check_state, DATA_VERSION,
                       DIR_VEC)                                        # noqa: E402
from pagoda_generator import generate, plan_layout, pillar_offsets, compare_layouts, expansion_table  # noqa: E402
from roof_generator import RoofSpec, height_field                     # noqa: E402
from schematic_exporter import export_litematic, verify_litematic, export_test_schematic  # noqa: E402
from validation import validate, check_materials, check_undersides, ValidationReport  # noqa: E402
from materials import is_copper, is_unwaxed_copper                    # noqa: E402
from dataclasses import fields                                        # noqa: E402
from types import SimpleNamespace                                     # noqa: E402


class TestMaterials(unittest.TestCase):
    def test_full_state_defaults(self):
        b = make_block("dark_oak_stairs", facing="east")
        self.assertEqual(b.prop_dict, {"facing": "east", "half": "bottom", "shape": "straight",
                                       "waterlogged": "false"})

    def test_invalid_states_rejected(self):
        with self.assertRaises(BlockStateError):
            make_block("minecraft:dark_oak_stairs", facing="up")
        with self.assertRaises(BlockStateError):
            make_block("minecraft:not_a_block")
        with self.assertRaises(BlockStateError):
            make_block("minecraft:lantern", lit="true")

    def test_palette_validation(self):
        Palette().validate()
        with self.assertRaises(BlockStateError):
            Palette.from_overrides({"roof_stairs": "minecraft:dark_oak_planks"})  # not a stair

    def test_check_state_reports_missing(self):
        self.assertTrue(check_state("minecraft:dark_oak_log", {}))


class TestGeometry(unittest.TestCase):
    def test_outer_corner_stair_shape(self):
        g = BlockGrid(4, 2, 4)
        g.set(1, 0, 1, stairs("minecraft:dark_oak_stairs", "west"), "t")
        g.set(0, 0, 1, stairs("minecraft:dark_oak_stairs", "south"), "t")
        resolve_stair_shapes(g)
        self.assertEqual(g.get(1, 0, 1).get("shape"), "outer_left")

    def test_fence_connections(self):
        g = BlockGrid(3, 1, 1)
        for x in range(3):
            g.set(x, 0, 0, make_block("minecraft:dark_oak_fence"), "t")
        resolve_connections(g)
        mid = g.get(1, 0, 0)
        self.assertEqual((mid.get("east"), mid.get("west"), mid.get("north")), ("true", "true", "false"))

    def test_overlap_tracking(self):
        g = BlockGrid(2, 2, 2)
        g.set(0, 0, 0, make_block("stone_bricks"), "a")
        g.set(0, 0, 0, make_block("dark_oak_planks"), "b")
        self.assertEqual(len(g.overlaps), 1)
        g.set(1, 1, 1, make_block("stone_bricks"), "a")
        g.set(5, 5, 5, make_block("stone_bricks"), "a")
        self.assertEqual(len(g.out_of_bounds), 1)

    def test_pillar_offsets_symmetric_odd_bays(self):
        for w in (9, 11, 13, 15, 17, 21, 25):
            offs = pillar_offsets(w, 4.0)
            self.assertEqual(offs, [-o for o in reversed(offs)])
            self.assertEqual(offs[0], -(w - 1) // 2)
            self.assertEqual((len(offs) - 1) % 2, 1)


class TestRoof(unittest.TestCase):
    def spec(self):
        return RoofSpec(cx=0, cz=0, wall_half=8, eave_half=20.0, inner_cut=9, eave_y=7.5, rise=3.0)

    def test_profile_rises_toward_wall(self):
        s = self.spec()
        hf = height_field(s)
        for (x, z), h in hf.items():
            if abs(x) == abs(z):
                continue  # hip ridges are raised on purpose
            vx, vz = DIR_VEC[face_of(x, z)]
            inner = hf.get((x - vx, z - vz))
            if inner is not None:
                self.assertGreaterEqual(inner, h, "slope inverts at %s" % ((x, z),))

    def test_corners_are_raised_and_flared(self):
        s = self.spec()
        self.assertGreater(s.surface(20, 20), s.surface(20, 0))
        self.assertTrue(s.inside(21, 21))
        self.assertFalse(s.inside(21, 0))

    def test_concave_profile(self):
        s = self.spec()
        mid = s.surface(14, 0)
        straight = s.eave_y + s.rise * s.u(14, 0)
        self.assertLess(mid, straight)


class TestPagoda(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.builder, cls.grid = generate(default_config())

    def test_validation_passes(self):
        rep = validate(self.grid, self.builder.L)
        self.assertTrue(rep.valid, rep.text())
        self.assertFalse(rep.warnings, rep.text())

    def test_spec_dimensions(self):
        L = self.builder.L
        self.assertEqual(len(L.tiers), 5)
        self.assertTrue(35 <= L.total_height <= 42, L.total_height)
        # 25x25 podium from the original spec, widened with the interior expansion
        self.assertEqual(2 * L.foundation_half + 1, 25 + 2 * L.cfg.interior_expansion)
        (x0, _, z0), (x1, _, z1) = self.grid.bbox()
        self.assertLessEqual(max(x1 - x0 + 1, z1 - z0 + 1), 50)
        for t in L.tiers:
            self.assertGreater(2 * t.roof.eave_half + 1, 2 * t.floor_half + 1)

    def test_tiers_shrink(self):
        L = self.builder.L
        widths = [t.body_width for t in L.tiers]
        eaves = [t.roof.eave_half for t in L.tiers]
        self.assertEqual(widths, sorted(widths, reverse=True))
        self.assertEqual(eaves, sorted(eaves, reverse=True))

    def test_deterministic(self):
        _, g2 = generate(default_config())
        self.assertEqual(self.grid.blocks, g2.blocks)

    def test_parametric_scaling(self):
        cfg = default_config()
        cfg.base_width = 21
        L = plan_layout(cfg)
        L0 = self.builder.L
        self.assertGreater(L.tiers[0].roof.eave_half, L0.tiers[0].roof.eave_half)
        self.assertGreater(L.foundation_half, L0.foundation_half)
        self.assertGreater(L.total_height, L0.total_height)

    def test_variants_validate(self):
        for kw in ({"tiers": 3}, {"tiers": 7}, {"base_width": 13}, {"base_width": 25},
                   {"target_height": 36}, {"detail_density": 0.0}):
            cfg = default_config()
            for k, v in kw.items():
                setattr(cfg, k, v)
            b, g = generate(cfg)
            rep = validate(g, b.L)
            self.assertTrue(rep.valid, "%s\n%s" % (kw, rep.text()))

    def test_target_height(self):
        cfg = default_config()
        cfg.target_height = 38
        self.assertEqual(plan_layout(cfg).total_height, 38)

    def test_phases_build(self):
        for phase in (2, 3, 4, 5):
            b, g = generate(default_config(), phase)
            rep = validate(g, b.L, full=phase >= 4, complete=phase >= 5)
            self.assertTrue(rep.valid, "phase %d\n%s" % (phase, rep.text()))


class TestExport(unittest.TestCase):
    def test_phase1_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            rep = export_test_schematic(os.path.join(d, "t.litematic"))
            self.assertTrue(rep.ok, rep.text())

    def test_full_export_roundtrip(self):
        b, g = generate(default_config())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "pagoda.litematic")
            export_litematic(g, p, "Test", "tester", "desc")
            rep = verify_litematic(p, g, "Test")
            self.assertTrue(rep.ok, rep.text())

    def test_config_json_roundtrip(self):
        cfg = default_config()
        cfg.tiers = 4
        cfg.roof.curvature = 1.3
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            cfg.save(p)
            c2 = PagodaConfig.load(p)
        self.assertEqual(c2.to_dict(), cfg.to_dict())
        self.assertEqual(DATA_VERSION, 3465)


class TestMaterialRefinement(unittest.TestCase):
    """Spruce / mangrove / dark oak / waxed copper scheme."""

    @classmethod
    def setUpClass(cls):
        cls.builder, cls.grid = generate(default_config())
        cls.pal = cls.builder.pal

    def test_default_scheme(self):
        p = self.pal
        self.assertIn("spruce", p.pillar)
        self.assertIn("spruce", p.beam)
        self.assertIn("spruce", p.floor)
        self.assertIn("spruce", p.railing)
        for role in (p.roof_block, p.roof_stairs, p.roof_slab, p.trim_slab):
            self.assertIn("dark_oak", role)
        for role in (p.roof_underside, p.frieze, p.window_frame, p.bracket_stairs, p.trapdoor):
            self.assertIn("mangrove", role)
        self.assertEqual(p.foundation, "minecraft:stone_bricks")
        self.assertEqual(p.foundation_accent, "minecraft:mossy_stone_bricks")

    def test_every_role_is_valid_120_block(self):
        from materials import block_exists
        for f in fields(self.pal):
            self.assertTrue(block_exists(getattr(self.pal, f.name)), f.name)

    def test_copper_roles_are_waxed(self):
        for f in fields(self.pal):
            bid = getattr(self.pal, f.name)
            if is_copper(bid):
                self.assertTrue(bid.startswith("minecraft:waxed_exposed_"), (f.name, bid))
        with self.assertRaises(BlockStateError):
            Palette.from_overrides({"finial_base": "minecraft:exposed_copper"})
        with self.assertRaises(BlockStateError):
            Palette.from_overrides({"ornament_stairs": "minecraft:cut_copper_stairs"})

    def test_new_block_states_in_grid(self):
        for b in set(self.grid.blocks.values()):
            if "mangrove" in b.id or "copper" in b.id or "spruce" in b.id:
                self.assertEqual(check_state(b.id, b.prop_dict), [], str(b))

    def test_copper_is_sparse_and_placed(self):
        counts = self.grid.counts()
        copper = sum(n for bid, n in counts.items() if is_copper(bid))
        self.assertGreater(copper, 0)
        self.assertLess(copper / len(self.grid), 0.01)
        self.assertFalse(any(is_unwaxed_copper(bid) for bid in counts))
        L = self.builder.L
        # corner tips of every roof and the finial base are copper
        for res in self.builder.roofs.values():
            for (x, yb, z, face) in res.tips:
                self.assertTrue(is_copper(self.grid.get(x, yb, z).id))
            for (x, y, z) in res.ridge_ends:
                self.assertTrue(is_copper(self.grid.get(x, y, z).id))
        self.assertTrue(is_copper(self.grid.get(L.cx, L.peak_y + 1, L.cz).id))

    def test_roofs_predominantly_dark_oak(self):
        tops = []
        for res in self.builder.roofs.values():
            for (x, z), col in res.columns.items():
                tops.append(self.grid.get(x, col.y_top, z).id)
        dark = sum(1 for t in tops if "dark_oak" in t)
        self.assertGreater(dark / len(tops), 0.85)

    def test_undersides_visible_only_from_below(self):
        for res in self.builder.roofs.values():
            for (x, z), col in res.columns.items():
                if col.y_bottom < col.y_top:
                    b = self.grid.get(x, col.y_bottom, z)
                    self.assertTrue("mangrove" in b.id or "spruce" in b.id, str(b))
                    # it is the lowest roof block in its column
                    self.assertFalse(self.grid.owner.get((x, col.y_bottom - 1, z), "").endswith(".roof"))
        rep = ValidationReport()
        check_undersides(self.grid, self.builder.L, rep)
        self.assertFalse(rep.errors, rep.text())

    def test_underside_check_catches_exposure(self):
        g = BlockGrid(4, 4, 1)
        layout = SimpleNamespace(tiers=[SimpleNamespace(index=0)])
        g.set(1, 2, 0, make_block("dark_oak_planks"), "tier1.roof")
        g.set(1, 1, 0, make_block("mangrove_planks"), "tier1.roof")
        g.set(2, 1, 0, make_block("dark_oak_slab", type="bottom"), "tier1.roof")  # half covers the soffit
        rep = ValidationReport()
        check_undersides(g, layout, rep)
        self.assertTrue(rep.errors)

    def test_unwaxed_copper_flagged_in_grid(self):
        g = BlockGrid(2, 2, 2)
        g.set(0, 0, 0, make_block("minecraft:exposed_cut_copper"), "x")
        rep = ValidationReport()
        check_materials(g, SimpleNamespace(tiers=[]), rep)
        self.assertTrue(rep.errors)

    def test_materials_swap_without_changing_geometry(self):
        cfg = default_config()
        cfg.palette = {"roof_underside": "minecraft:spruce_planks", "frieze": "minecraft:stripped_dark_oak_log",
                       "ornament_stairs": "minecraft:dark_oak_stairs", "finial_ring": "minecraft:dark_oak_slab"}
        _, g2 = generate(cfg)
        self.assertEqual(set(g2.blocks), set(self.grid.blocks))
        self.assertTrue(validate(g2, plan_layout(cfg)).valid)

    def test_rafter_spacing_and_ornament_options(self):
        cfg = default_config()
        cfg.roof.rafter_spacing = 0
        cfg.roof.ornaments = False
        b, g = generate(cfg)
        self.assertNotIn("minecraft:stripped_spruce_log",
                         {g.get(x, c.y_bottom, z).id for r in b.roofs.values() for (x, z), c in r.columns.items()
                          if c.y_bottom < c.y_top})
        roof_copper = [p for p, c in g.owner.items() if c.endswith(".roof") and is_copper(g.blocks[p].id)]
        self.assertEqual(roof_copper, [])
        self.assertTrue(validate(g, b.L).valid)

    def test_moss_is_restrained(self):
        counts = self.grid.counts()
        stone = counts["minecraft:stone_bricks"] + counts["minecraft:mossy_stone_bricks"]
        self.assertLess(counts["minecraft:mossy_stone_bricks"] / stone, 0.05)
        self.assertNotIn("minecraft:polished_andesite", counts)


class TestInteriorExpansion(unittest.TestCase):
    """interior_expansion widens every storey while every roof stays where it is."""

    @classmethod
    def setUpClass(cls):
        c0 = default_config()
        c0.interior_expansion = 0
        cls.b0, cls.g0 = generate(c0)
        cls.b2, cls.g2 = generate(default_config())
        cls.L0, cls.L2 = cls.b0.L, cls.b2.L

    def test_default_is_two(self):
        self.assertEqual(default_config().interior_expansion, 2)

    def test_every_tier_gains_two_per_side(self):
        for t0, t in zip(self.L0.tiers, self.L2.tiers):
            self.assertEqual(t.body_width, t0.body_width + 4, t.index)
            self.assertEqual(t.floor_half, t0.floor_half + 2)
            self.assertEqual(t.interior_width, t0.interior_width + 4)
            self.assertEqual(t.expansion, 2)

    def test_roofs_and_heights_unchanged(self):
        self.assertEqual(self.L0.total_height, self.L2.total_height)
        self.assertEqual(self.L0.size, self.L2.size)
        self.assertEqual(self.L0.peak_y, self.L2.peak_y)
        for t0, t in zip(self.L0.tiers, self.L2.tiers):
            self.assertEqual(t.floor_y, t0.floor_y)
            self.assertEqual(t.roof.eave_half, t0.roof.eave_half)
            self.assertEqual(t.roof.eave_y, t0.roof.eave_y)
            self.assertEqual(t.roof.rise, t0.roof.rise)
            self.assertEqual(t.roof.corner_flare, t0.roof.corner_flare)

    def test_exposed_roof_blocks_identical(self):
        L = self.L2
        for t in L.tiers:
            comp = "tier%d.roof" % (t.index + 1)
            cut = t.roof.inner_cut

            def shapes(b, g):
                return {p: (g.blocks[p].props) for p, c in g.owner.items()
                        if c == comp and cheb(p[0] - L.cx, p[2] - L.cz) > cut}
            old, new = shapes(self.b0, self.g0), shapes(self.b2, self.g2)
            self.assertEqual(set(old), set(new), comp)
            changed = [p for p in new if self.g0.blocks[p].id != self.g2.blocks[p].id]
            # only the copper ridge-end ornaments move (to where the hips meet the wider decks)
            self.assertTrue(all(is_copper(self.g2.blocks[p].id) for p in changed), changed)
            self.assertLessEqual(len(changed), 4)

    def test_overhangs_remain_substantial(self):
        for t in self.L2.tiers:
            self.assertGreaterEqual(t.roof.eave_half - t.floor_half, 4.0, t.index)

    def test_top_wall_shortened_not_roof(self):
        top = self.L2.tiers[-1]
        self.assertLess(top.wall_rows, self.L0.tiers[-1].wall_rows)
        self.assertIn("rows", top.expansion_note)

    def test_pillars_recalculated_and_supported(self):
        for t0, t in zip(self.L0.tiers, self.L2.tiers):
            self.assertEqual(t.pillar_offsets[0], -t.body_half)
            self.assertEqual(t.pillar_offsets, [-o for o in reversed(t.pillar_offsets)])
        rep = validate(self.g2, self.L2, palette=self.b2.pal)
        self.assertTrue(rep.valid, rep.text())
        self.assertFalse(rep.warnings, rep.text())

    def test_decks_sit_flush_on_roofs(self):
        L = self.L2
        for t in L.tiers[1:]:
            prev = L.tiers[t.index - 1]
            for (x, z) in __import__("geometry").square_ring(L.cx, L.cz, t.floor_half):
                for y in range(prev.wall_top + 1, t.floor_y):
                    self.assertIsNotNone(self.g2.get(x, y, z), (t.index, x, y, z))

    def test_brackets_hang_from_expanded_walls(self):
        L = self.L2
        for t in L.tiers:
            cells = [p for p, c in self.g2.owner.items() if c == "tier%d.bracket" % (t.index + 1)]
            self.assertTrue(cells, t.index)
            for (x, y, z) in cells:
                self.assertGreater(cheb(x - L.cx, z - L.cz), t.body_half)

    def test_other_expansion_values(self):
        for e in (0, 1, 3, 4):
            cfg = default_config()
            cfg.interior_expansion = e
            b, g = generate(cfg)
            rep = validate(g, b.L, palette=b.pal)
            self.assertTrue(rep.valid, "e=%d\n%s" % (e, rep.text()))
            shallow = [f for f in rep.warnings if "past its floor" in f.message]
            self.assertEqual(bool(shallow), e >= 3, "e=%d" % e)
            self.assertEqual(b.L.total_height, self.L0.total_height)

    def test_report(self):
        rows = compare_layouts(self.L0, self.L2)
        self.assertEqual(len(rows), 5)
        text = expansion_table(rows, self.L0, self.L2)
        for t in self.L2.tiers:
            self.assertIn("| %d |" % (t.index + 1), text)
        self.assertGreater(sum(r["area_new"] for r in rows), sum(r["area_old"] for r in rows))


if __name__ == "__main__":
    unittest.main()
