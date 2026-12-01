# Procedural Minecraft Pagoda Generator

A Python app that generates traditional Japanese and Chinese towers as Litematica schematics (`.litematic`) for **Minecraft Java 1.20.1** (data version 3465). It uses the [Litemapy](https://github.com/SmylerMC/litemapy) library.

Everything is driven by JSON configs: tiers, widths, heights, roof curve, materials and more. Every block state is checked against the 1.20.1 block-state table, and each exported file is reloaded and compared block by block.

## AI Assistance and My Role

This is an AI-assisted project. **Claude (Anthropic) wrote nearly all of the code**, including the tests, the validation suite and `DESIGN.md`. I did not write the code by hand.

My part was design and direction:

- Wrote the spec for each phase: the original generator, material refinement, structural expansion, interiors and navigation, and the tower style (based on a reference image I found)
- Split the work into phases and required each phase to pass validation before moving on
- Made the design calls: styles, materials, size, which features to include, window designs
- Reviewed the output through previews and screenshots, and gave feedback that drove fixes. For example, I flagged that the first tower windows looked like a modern office building, which led to the traditional window styles.
- Tested the generated schematics in game

The schematics have only been **partly tested in game** so far. More detail is in [AI_USE.md](AI_USE.md).

## Screenshots

| Pagoda | Pagoda cutaway | Tower |
|---|---|---|
| ![Pagoda preview](docs/images/pagoda_preview.png) | ![Pagoda cutaway](docs/images/pagoda_cutaway.png) | ![Tower preview](docs/images/tower_preview.png) |

These are renders from the built-in preview tool.

### In game

<!-- Add in-game screenshots to docs/images/ and update the paths below. -->

| Pagoda in game | Tower in game |
|---|---|
| ![Pagoda in game](docs/images/ingame_pagoda.png) | ![Tower in game](docs/images/ingame_tower.png) |

## Features

- **Two styles**
  - `pagoda`: five-tier Japanese pagoda with furnished interiors, a spiral staircase and a bubble elevator (43 x 42 x 43)
  - `tower`: Chinese storeyed tower with a hip-and-gable top roof, gabled porch wings, a stone terrace with stairs and two side pavilions (51 x 57 x 69)
- **Parametric:** one JSON file controls the whole build. Change `base_width` and everything scales with it.
- **Curved roofs:** built from a half-block height field and turned into stairs, slabs and full blocks, with corner lift and flare
- **Valid block states:** ports of Minecraft's stair-shape and fence/wall connection logic
- **Material palette:** spruce, mangrove, dark oak, a little waxed copper and a stone brick foundation. Any role can be swapped in the config.
- **Pagoda interiors:** 5 furnished floors, a spiral staircase and a bubble-column elevator
- **Walkability checker:** a BFS with a simulated player proves every floor and furniture spot can be reached
- **Validation suite:** overlaps, block states, symmetry, structure and roofs, plus 89 unit tests
- **PNG previews:** isometric views, per-floor plans and cutaways
- **Tower window styles:** glass (default), koshi, shoji and shitomido

## Install

Needs Python 3.11 or newer.

```bash
# Windows
py -m pip install -r requirements.txt
# macOS / Linux
python3 -m pip install -r requirements.txt
```

## Usage

```bash
py main.py                                                  # default pagoda
py main.py --config configs\tower.json --out output\tower\tower.litematic   # Chinese tower
py main.py --config configs\seven_tier_large.json           # bigger pagoda
py main.py --tiers 3 --base-width 21                        # quick overrides
py main.py --height 38                                      # hit an exact total height
py main.py --no-interiors                                   # exterior only
py main.py --interior-stage B                               # interiors up to a stage (A to E)
py main.py --dump-config my_pagoda.json                     # write the full config to edit
```

The console prints the layout, block counts, the validation report and the export check. The exit code is 0 only if both pass.

Output goes to `output/`:

- `pagoda.litematic`: the schematic
- `preview/`: contact sheet, per-floor plans, cutaway and section views
- `pagoda_interior_analysis.md` and `pagoda_connectivity_report.md`: floor space and navigation reports

### Load it in Minecraft

1. Install Fabric for 1.20.1 with **Litematica** and **MaLiLib**.
2. Copy the `.litematic` file into `.minecraft/schematics/`.
3. In game: `M` > Load Schematics > pick it > Load.
4. The origin is the schematic's north-west bottom corner. For the default pagoda, the centre is 23 blocks east and 23 blocks south of it, and y = 0 is the bottom of the stone podium. Put the origin at ground level.
5. Build it with Litematica's Schematic Verifier, or paste it in creative. Keep entity pasting on to get the armor stands and item frames.

### Pagoda floors

| Floor | Room | What's there |
|---|---|---|
| 1 | Entrance and storage | 4 entrances, chests, barrels, crafting tables |
| 2 | Workshop | furnaces, blast furnaces, smokers, anvils, smithing table, grindstones, stonecutter |
| 3 | Enchanting and brewing | enchanting table with 28 bookshelves (level 30), brewing stands, cauldron, lectern |
| 4 | Living quarters | bed, chests, armor stands, tea table |
| 5 | Observation and trophy room | balcony door, map wall with empty item frames, display plinths |

- **Stairs:** half-block steps spiral around the central pillar, so you can walk up without jumping.
- **Elevator:** north-east corner. The spruce door leads to the up shaft (soul sand), the dark oak door to the down shaft (magma). To stop at a middle floor, hold forward toward the door as you pass. Crouch when you land at the bottom of the down shaft.

## Configuration

`configs/default.json` lists every key with its default. Sample configs:

| Config | What it shows |
|---|---|
| `default.json` | the standard five-tier pagoda |
| `tower.json` | the Chinese tower style |
| `seven_tier_large.json` | a taller, wider pagoda |
| `stone_roof.json` | a palette swap to stone roofs |
| `quiet.json` | lower detail and option swaps |

Main keys:

| Key | Effect |
|---|---|
| `style` | `pagoda` or `tower` |
| `tiers` | number of storeys (1 to 9) |
| `base_width` | ground storey width (odd, 9 or more). Everything else scales from it |
| `interior_expansion` | extra blocks per side for every storey (default 2) |
| `target_height` | exact total height, or `null` for natural proportions |
| `roof.curvature` | 1 = straight slope, higher = more concave |
| `roof.corner_lift`, `roof.corner_flare` | how strongly the corners sweep up and out |
| `detail_density` | 0 = bare frame, 1 = full detail |
| `interiors`, `staircase`, `elevator`, `entities` | turn those parts on or off |
| `tower.window_style` | `glass`, `koshi`, `shoji` or `shitomido` |
| `palette` | role to block overrides, e.g. `{"roof_stairs": "minecraft:stone_brick_stairs"}` |

Palette roles are validated. A role that needs stairs must get a stairs block, and copper must be waxed so it doesn't oxidise in game.

### Tower window styles

| Style | Look | Blocks |
|---|---|---|
| `glass` | plain glass panes (default) | `glass_pane` |
| `koshi` | vertical slat grille, see-through | `acacia_trapdoor` |
| `shoji` | pale paper screen with a dark bottom board | `birch_trapdoor`, `spruce_trapdoor` |
| `shitomido` | square wooden lattice shutter, see-through | `oak_trapdoor`, `spruce_trapdoor` |

### Materials

| Material | Used for |
|---|---|
| Spruce | pillars, beams, floors, walls, railings, ridges, rafters |
| Mangrove | roof undersides, corbel bands, friezes, window frames |
| Dark oak | roof surfaces, eave edges, floor edges, finial post |
| Waxed exposed copper | corner tips, ridge ornaments, spire rings (under 1% of blocks) |
| Stone bricks, mossy stone bricks | foundation |

## Tests

```bash
py -m unittest discover -s tests
```

89 tests cover block-state validity, the stair-shape and connection ports, roof shape, parametric scaling, build phases, export round trips, the material scheme, interior navigation and furniture access, and the tower style including window styles.

## Project structure

```
main.py                 CLI entry point and build phases
config.py               dataclass config, JSON load/save, sanity checks
geometry.py             block grid, shapes, stair-shape and connection solvers
roof_generator.py       curved roof height field, stairs and slabs, eave brackets
pagoda_generator.py     pagoda layout and assembly
tower_generator.py      tower style: wings, dormers, hip-and-gable roof, terrace, pavilions
materials.py            palette, block constructors, 1.20.1 block-state checks
schematic_exporter.py   Litemapy export and reload check
preview.py              isometric, elevation and plan renderer
validation.py           geometry and schematic checks
interior_generator.py   room programs per floor
room_layout.py          interior space analysis
transportation.py       spiral staircase and bubble elevator
furniture.py            furniture pieces
interior_validation.py  simulated player and walkability report
data/                   1.20.1 block-state table
configs/                sample configs
tests/                  unit tests
docs/images/            README images
DESIGN.md               coordinate system, roof algorithm, limitations
AI_USE.md               how the project was built with AI
```

## Credits

- Code written by Claude (Anthropic), directed and designed by Kaden Landry. See [AI_USE.md](AI_USE.md).
- Block-state data in `data/blockstates_1.20.1.json` comes from [PrismarineJS minecraft-data](https://github.com/PrismarineJS/minecraft-data) (MIT License).
- Schematic I/O by [Litemapy](https://github.com/SmylerMC/litemapy).
- Minecraft is a trademark of Mojang. This project is not affiliated with Mojang or Microsoft and contains no game assets.

## License

[MIT](LICENSE)
