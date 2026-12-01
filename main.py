"""Procedural Japanese pagoda generator: command-line entry point.

Examples:
    python main.py                               # full build -> output/pagoda.litematic + previews
    python main.py --config configs/default.json
    python main.py --phase 3                     # foundation, ground floor and one roof only
    python main.py --tiers 7 --base-width 21     # quick overrides
    python main.py --dump-config my.json         # write the default config to edit
"""
from __future__ import annotations

import argparse
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from config import PagodaConfig, default_config          # noqa: E402
from pagoda_generator import PagodaBuilder, plan_layout, compare_layouts, expansion_table, make_builder  # noqa: E402
from schematic_exporter import export_litematic, verify_litematic, export_test_schematic  # noqa: E402
from validation import validate                           # noqa: E402

PHASES = {
    1: "project structure + Litemapy export test",
    2: "foundation, ground floor, structural pillars",
    3: "+ one complete curved roof",
    4: "+ all tiers (floors, frames, walls, roofs)",
    5: "+ details (windows, entrances, railings, brackets, lanterns, finial)",
    6: "+ previews and validation",
    7: "+ interiors (stages A-E) and final export with reload check",
}


def parse_args(argv=None):
    ap = argparse.ArgumentParser(description="Generate a Japanese pagoda as a Litematica schematic (MC 1.20.1).")
    ap.add_argument("--config", help="JSON config file (see configs/default.json)")
    ap.add_argument("--out", default=os.path.join(HERE, "output", "pagoda.litematic"), help="output .litematic path")
    ap.add_argument("--phase", type=int, default=7, choices=sorted(PHASES), help="build up to this phase")
    ap.add_argument("--tiers", type=int, help="override number of tiers")
    ap.add_argument("--base-width", type=int, help="override ground-floor body width (odd)")
    ap.add_argument("--height", type=int, help="target total height in blocks")
    ap.add_argument("--detail", type=float, help="override detail density 0..1")
    ap.add_argument("--seed", type=int, help="override random seed (moss pattern)")
    ap.add_argument("--expansion", type=int, help="override interior_expansion (extra blocks per side)")
    ap.add_argument("--interior-stage", choices=list("ABCDE"), help="interior phase: A analyse, B transport, "
                    "C rooms, D furniture, E everything (default)")
    ap.add_argument("--no-interiors", action="store_true", help="exterior only")
    ap.add_argument("--style", choices=["pagoda", "tower"], help="building style (tower: use configs/tower.json)")
    ap.add_argument("--no-preview", action="store_true", help="skip PNG previews")
    ap.add_argument("--dump-config", metavar="PATH", help="write the effective config as JSON and exit")
    return ap.parse_args(argv)


def load_config(args) -> PagodaConfig:
    cfg = PagodaConfig.load(args.config) if args.config else default_config()
    if args.tiers is not None:
        cfg.tiers = args.tiers
    if args.base_width is not None:
        cfg.base_width = args.base_width
    if args.height is not None:
        cfg.target_height = args.height
    if args.detail is not None:
        cfg.detail_density = args.detail
    if args.seed is not None:
        cfg.seed = args.seed
    if args.expansion is not None:
        cfg.interior_expansion = args.expansion
    if args.interior_stage:
        cfg.interior_stage = args.interior_stage
    if args.no_interiors:
        cfg.interiors = False
    if args.style:
        cfg.style = args.style
    cfg.validate()
    return cfg


def write_expansion_report(cfg, layout, grid, phase, out, preview=True):
    """Old vs new dimensions per tier (markdown) and the architectural preview image."""
    import copy
    base_cfg = copy.deepcopy(cfg)
    base_cfg.interior_expansion = 0
    base_layout = plan_layout(base_cfg)
    rows = compare_layouts(base_layout, layout)
    table = expansion_table(rows, base_layout, layout)
    print("\nInterior expansion (+%d per side):" % cfg.interior_expansion)
    print(table)
    out_dir = os.path.dirname(os.path.abspath(out))
    stem = os.path.splitext(os.path.basename(out))[0]
    md = os.path.join(out_dir, "%s_expansion_report.md" % stem)
    lines = ["# Interior expansion report", "",
             "`interior_expansion = %d`: every storey widened by %d blocks per side. Roof eaves, overhang "
             "geometry, corner flare and floor heights are unchanged." % (cfg.interior_expansion,
                                                                          cfg.interior_expansion), "", table]
    if preview:
        from preview import render_expansion_preview
        base_grid = PagodaBuilder(base_cfg, base_layout).build(phase)
        img = os.path.join(out_dir, "preview", "%s_expansion.png" % stem)
        os.makedirs(os.path.dirname(img), exist_ok=True)
        res = render_expansion_preview(base_layout, layout, base_grid, grid, rows, img)
        lines += ["", "## Exterior check", "",
                  "- Exposed roofs (outside the new deck edges): %d silhouette pixels and %d sub-voxels changed."
                  % (res["roof_silhouette_changed"], res["roof_subvoxels_changed"]),
                  "- Whole-building south silhouette above the podium: %d sub-voxel pixels changed (the wider "
                  "walls, railings and deck lanterns between the roofs)." % res["silhouette_changed_above_podium"],
                  "", "Preview: `preview/%s_expansion.png`" % stem]
        print("  expansion preview: %s" % img)
    with open(md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("  expansion report:  %s" % md)


def write_interior_reports(builder, grid, out, preview=True) -> bool:
    """Phase 7 reports: interior analysis (7A), connectivity report (7E), floor previews."""
    from room_layout import analysis_report
    from interior_validation import validate_navigation
    I, L = builder.interior, builder.L
    out_dir = os.path.dirname(os.path.abspath(out))
    stem = os.path.splitext(os.path.basename(out))[0]
    with open(os.path.join(out_dir, "%s_interior_analysis.md" % stem), "w", encoding="utf-8") as f:
        f.write(analysis_report(I.floors, L) + "\n")
    print("\nInterior stage %s" % I.stage)
    if I.plan is None:
        print("  analysis only: %s_interior_analysis.md" % stem)
        return True
    nav = validate_navigation(grid, L, I.plan, I)
    print(nav.text())
    print(nav.table())
    lines = ["# Floor-by-floor connectivity report", "",
             "Interior stage %s. %s" % (I.stage, "PASS: every check below passed." if nav.valid
                                        else "FAIL: see the findings below."), "",
             nav.table(), "",
             "Min headroom is the lowest clear space anywhere a player can stand on that floor: 2 blocks at the "
             "elevator doorways and under the stair's lowest turn (a player is 1.8 tall); rooms are 5-6 high "
             "(4-5 under the top roof).", "",
             "- Spiral staircase: %d half-block steps around the heart pillar, at least %.1f blocks of headroom, "
             "exits at every floor." % (len(I.plan.steps), nav.stair_headroom) if I.plan.steps else
             "- Spiral staircase: not built.",
             ("- Bubble elevator: up shaft (soul sand) and down shaft (magma), %d source blocks each, a door on every "
              "floor." % (I.plan.shafts["up"]["top"] - I.plan.shafts["up"]["bottom"] + 1)) if I.plan.elevator else
             "- Bubble elevator: not built.",
             "- Enchanting: %s" % (", ".join("floor %d table sees %d bookshelves (15 = level 30)" % (k + 1, v)
                                             for k, v in I.enchanting_power.items()) or "none"),
             "", "## Checks", "", "```", nav.text(), "```", ""]
    lines += ["## Contents per floor", ""]
    for k, items in I.items.items():
        inv = ", ".join("%d %s" % (v, kk) for kk, v in items.items() if v > 0 and kk != "chest")
        lines.append("- **%s**: %s" % (I.names[k], inv))
    if I.notes:
        lines += ["", "## Notes", ""] + ["- %s" % n for n in I.notes]
    md = os.path.join(out_dir, "%s_connectivity_report.md" % stem)
    with open(md, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print("  interior analysis:    %s" % os.path.join(out_dir, "%s_interior_analysis.md" % stem))
    print("  connectivity report:  %s" % md)
    if preview:
        from preview import render_floor_previews, render_cutaway
        pdir = os.path.join(out_dir, "preview")
        for p in render_floor_previews(grid, L, I, nav, pdir, stem):
            print("  floor preview:        %s" % p)
        print("  cutaway:              %s" % render_cutaway(grid, L, os.path.join(pdir, "%s_cutaway.png" % stem)))
        print("  section:              %s" % render_cutaway(grid, L, os.path.join(pdir, "%s_section.png" % stem),
                                                            mode="section"))
    return nav.valid


def main(argv=None) -> int:
    args = parse_args(argv)
    cfg = load_config(args)
    if args.dump_config:
        cfg.save(args.dump_config)
        print("Wrote config to", args.dump_config)
        return 0

    print("Phase %d: %s" % (args.phase, PHASES[args.phase]))
    if args.phase == 1:
        path = os.path.splitext(args.out)[0] + "_phase1_test.litematic"
        rep = export_test_schematic(path)
        print(rep.text())
        return 0 if rep.ok else 1

    t0 = time.time()
    layout = plan_layout(cfg)
    print(layout.summary())
    builder = make_builder(cfg, layout)
    grid = builder.build(args.phase)
    counts = grid.counts()
    print("\nPlaced %d blocks (%d block types) in %.2fs" % (len(grid), len(counts), time.time() - t0))
    for bid, n in counts.most_common():
        print("  %6d  %s" % (n, bid))

    rep = validate(grid, layout, full=args.phase >= 4, complete=args.phase >= 5, palette=builder.pal)
    print()
    print(rep.text())

    out = args.out
    os.makedirs(os.path.dirname(os.path.abspath(out)) or ".", exist_ok=True)
    if args.phase < 7:
        root, ext = os.path.splitext(out)
        out = "%s_phase%d%s" % (root, args.phase, ext or ".litematic")

    if args.phase >= 6 and not args.no_preview:
        from preview import render_previews
        prefix = os.path.splitext(os.path.basename(out))[0]
        paths = render_previews(grid, os.path.join(os.path.dirname(os.path.abspath(out)), "preview"), prefix)
        print("\nPreviews:")
        for k, p in paths.items():
            print("  %-16s %s" % (k, p))

    if cfg.interior_expansion > 0 and args.phase >= 4:
        write_expansion_report(cfg, layout, grid, args.phase, out, preview=not args.no_preview)

    nav_ok = True
    if builder.interior is not None:
        nav_ok = write_interior_reports(builder, grid, out, preview=not args.no_preview)

    export_litematic(grid, out, cfg.name, cfg.author,
                     "%s | %d tiers | %dx%dx%d" % (cfg.description, cfg.tiers, *grid.size))
    ver = verify_litematic(out, grid, cfg.name)
    print()
    print(ver.text())
    if not rep.valid:
        print("\nWARNING: geometry validation reported errors (schematic still written).")
    if not nav_ok:
        print("\nWARNING: navigation / interior validation reported errors.")
    return 0 if (ver.ok and rep.valid and nav_ok) else 1


if __name__ == "__main__":
    sys.exit(main())
