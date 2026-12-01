# Design Notes

This covers the five pre-implementation items from the spec (section 12): requirements analysis, coordinate system and layout, roof algorithm, limitations, and the implementation plan.

Note: the spec refers to a reference image, but none was attached. The design targets a classic Japanese five-storey pagoda (Horyu-ji / To-ji style): square plan, stone podium, five shrinking storeys, deep concave eaves with upturned corners, balconies on the upper storeys, a central heart pillar and a ringed spire (sorin).

## 1. Requirements analysis

The spec ranks quality as: silhouette, curved roofs, proportions, framing, palette, decoration. That order drove the design:

- **Silhouette** comes from the roofs, not the walls. Each roof is much wider than its storey, and the roofs shrink steadily upward. Upper storeys are short, so the roofs stack closely, as in real pagodas.
- **Roofs** are generated from a continuous height field, then quantised to half blocks. No pyramid steps.
- **Proportions** are ratios of `base_width`, so one number rescales the whole building.
- **Hard constraints:** 5 tiers, foundation about 25x25, footprint about 50x50, height 35 to 42, valid 1.20.1 states, Litematica-readable output.

The spec's targets (about 50 wide, 42 tall) are squatter than a real pagoda (which is roughly twice as tall as it is wide). The defaults land at **43 x 42 x 43** (W x H x L), which keeps both targets and still reads clearly as a pagoda from eye level.

## 2. Coordinate system and dimensional layout

Minecraft's own axes, region-local: **x = east, y = up, z = south**. The region's origin (0, 0, 0) is its north-west bottom corner. y = 0 is the bottom of the stone podium (ground level).

All widths are odd, so there is a true centre column at **(cx, cz) = (23, 23)** in the default 47 x 43 x 47 region. Everything is square-symmetric about it. Distances from the centre use the Chebyshev metric `a = max(|dx|, |dz|)`, so "ring a" is a square outline.

Default layout (from `python main.py`, with `interior_expansion = 2`; the original pre-expansion sizes are in `output/pagoda_expansion_report.md`):

| Part | Width | y range | Notes |
|---|---|---|---|
| Podium | 29 x 29 | 0 to 1 | stone bricks with a light scatter of mossy bricks on the outer faces, 4 stairs, stair-plinth skirt |
| Tier 1 | body 21 | floor 2, walls 3 to 7 | raised floor 23 wide, entrances on 4 sides, roof eave about 41 wide (+ corner flare) |
| Tier 2 | body 19 | floor 9, walls 10 to 13 | balcony deck 23 wide with railing, roof about 37 wide |
| Tier 3 | body 17 | floor 15, walls 16 to 19 | deck 21 wide, roof about 33 wide |
| Tier 4 | body 15 | floor 21, walls 22 to 25 | deck 19 wide, roof about 30 wide |
| Tier 5 | body 13 | floor 27, walls 28 to 30 | deck 17 wide, peaked top roof about 26 wide, peak at y=35 |
| Finial | 3 x 3 | 36 to 41 | waxed copper base and bowl, dark oak post with copper slab rings, lantern jewel |

Dependent geometry, all derived in `pagoda_generator.plan_layout`:

- Body widths interpolate from `base_width` to `base_width * top_width_ratio`, rounded to odd and never increasing.
- Eave overhang = `base_width * lerp(overhang_ratio_base, overhang_ratio_top)`.
- Foundation half = body half + `base_width * foundation_margin_ratio` (+ `interior_expansion` when `expand_foundation` is on).
- Pillar spacing scales with `base_width`, and always uses an odd number of bays so each side has a centre bay (entrance or window).
- Each upper floor is **seated on the roof below it**: the deck height is computed from the roof surface just outside the deck edge. Change the roof curve and the storeys move with it.
- `target_height` scales all vertical sizes, then the finial absorbs any rounding remainder, so any height from about 30 to 55 is hit exactly.

## 3. Roof-generation algorithm

`roof_generator.py`. For a column at offset (dx, dz) from the centre:

```
a    = max(|dx|, |dz|)                    which ring (distance from centre)
beta = min(|dx|, |dz|) / a                position along the eave: 0 middle, 1 corner
w    = clamp((beta - (1 - span)) / span, 0, 1)^2       corner weight

R_b  = R + flare * w                      eave edge in plan (corners reach further out)
u    = clamp((R_b - a) / (R_b - wall_half), 0, 1)       0 at the eave, 1 at the wall line

e    = eave_y + min(lift * w, rise - 0.5)               eave line, rising toward corners
s    = e + (eave_y + rise - e) * u^p                     surface height
```

- **p > 1** gives the concave Japanese profile: almost flat at the eave, steeper near the wall.
- **lift** raises the eave toward each corner (sori). **flare** pushes the corners outward in plan. Together they produce the swept-up corners.
- The surface always blends *up* from the eave line to the wall line, so the slope can never invert. (An earlier version added a decaying lift term, which left a raised lip along the eaves near the corners. The test suite now checks for that.)
- On the diagonals (w = 1) the same formula produces hip ridges that sweep up to the corner tips.

Rendering the height field:

1. Quantise s to half blocks: `h = round(2s)`.
2. Odd h: bottom slab. Even h: a stair facing the centre if the next block outward is lower, otherwise a full block.
3. Eave rim: thin top or bottom dark oak slabs. Hip ridges (diagonals): raised half a block, in spruce.
4. Below the surface: `thickness` blocks, extended down beside any lower neighbour to that neighbour's own surface level (one more beside a bottom slab). Every step riser on top is therefore roof material, and the lowest block, the soffit, only faces down. Soffits alternate mangrove boards and stripped-spruce rafters running outward (`rafter_spacing`).
5. Corner tips get an upturned waxed copper stair facing outward and a chain-hung lantern (wind bell). Each lower roof also gets a copper ridge-end ornament where its hip meets the balcony corner.
6. Under the eaves: a continuous corbel band of upside-down mangrove stairs, plus stepped bracket arms in line with each pillar and at the corners. Bracket columns only grow until they meet the roof, so nothing floats.
7. After all placement, a port of Minecraft's `StairBlock.getStairsShape` sets inner and outer corner shapes. Fence and pane connections are solved the same way.

The top roof is the same function with `wall_half = 0`, which makes a concave pyramid with a peak. The layout steepens it automatically if it would cut into the top-storey walls (this happens on narrow builds).

## Material refinement (v2)

Changes are material-only: the geometry, layout and export pipeline are unchanged, and every block still comes from a `Palette` role, so any material can be swapped in config without touching the algorithms.

- **Spruce (structure):** spruce log pillars run continuously from floor to beam and up through the frieze. Beams, bracket arms, floors, wall infill and railings are spruce.
- **Mangrove (warmth at transitions):** the soffits, the corbel band where the wall meets the eave, the frieze band between each wall and the deck above, window heads and sills, and trapdoor wall panels. It shows mostly from below and at storey transitions, so it adds warmth without dominating.
- **Dark oak (contrast):** roof surfaces and eave edges, floor and balcony edges, and the wall base row.
- **Waxed exposed copper (ornament):** corner tips, ridge ends, and the spire base and rings. The palette rejects unwaxed copper, and validation flags any copper in the grid that is not waxed or that goes over 1% of blocks.
- **Foundation:** stone bricks only, with mossy bricks on the outer faces at about 15% density. The polished andesite cap is gone.
- **Roof transition fix:** the fill rule change in step 4 above. Before it, half-block slivers of underside wood showed on top of the roofs beside bottom slabs. A validation check now enforces it.

## Interior expansion (v3)

`interior_expansion` (default 2) widens every storey by that many blocks per side, so the walls, floors, decks and pillar layout grow while **every roof stays where it is**.

How it works (`pagoda_generator._apply_expansion`):

1. The building is first planned with no expansion. That fixes every roof (eave line, flare, curve, rise, eave height) and every floor height.
2. Each roof's curve is pinned with `profile_half`, the ring where the slope reaches the wall line, at its original value. Moving `wall_half` outward therefore only moves the brackets, not the roof shape.
3. Each storey's walls move out by `e`. Its deck grows by the same amount, and the roof below now stops at the wider deck edge. Only the inner roof ring hidden under the deck is removed, plus the 4 copper ridge-end ornaments, which move to where each hip now meets the deck.
4. Wherever a roof sits right over its own walls (only the top storey by default), the planner builds that roof's columns in memory (`roof_generator.column_extents`) and checks them block by block. If the roof would cut into the wall, the wall is shortened by a row (the frieze fills the gap up to the roof). Only if even the minimum wall height (3 rows upper, 4 ground) does not fit is that storey's expansion reduced. Every adjustment is reported.
5. Pillar spacing is recalculated for the new widths (still an odd bay count with a centre bay), and so are stair width and railing rings. The podium widens by `e` too, so the stone lanterns keep their room (`expand_foundation`).

Default result: usable floor area across all five floors goes from 640 to 1,160 blocks (+81%). The roofs are unchanged, the height stays at 42, and the region stays at 47 x 43 x 47. The only adjustment is the top storey's wall dropping from 4 to 3 rows; its headroom is still 4 blocks because the roof was already the limit. From `e = 3` up, the top roofs reach less than 4 blocks past their balconies, and validation warns about it.

`python main.py` writes `output/pagoda_expansion_report.md` (old vs new dimensions per tier) and `output/preview/pagoda_expansion.png` (per-tier plans and a silhouette comparison).

## Interiors and navigation (phase 7)

### 7A: measured interior space

Measured from the built exterior by scanning every column from the floor to the first solid block (`room_layout.analyse_floors`). Full maps are in `output/pagoda_interior_analysis.md`.

| Floor | Floor y / feet y | Usable interior | Clear height | Notes |
|---|---|---|---|---|
| 1 | 2 / 3 | 19x19 | 6 | 4 doorways, 16 window bays |
| 2 | 9 / 10 | 17x17 | 5 | |
| 3 | 15 / 16 | 15x15 | 5 | |
| 4 | 21 / 22 | 13x13 | 5 | |
| 5 | 27 / 28 | 11x11 | 4 to 5 | ceiling is the roof underside |

Floors are 1 block thick. The only thing standing inside any room is the central pillar. It doesn't block transport; it becomes the stair's newel post. The analysis also found the four old hanging lanterns around the pillar on the ground floor, which would have blocked the stairs; they are no longer built when interiors are on.

### 7B: transport (both systems fit)

- **Spiral staircase:** 8 cells around the pillar, alternating bottom and top slabs, rising 0.5 per cell. Minecraft auto-steps 0.6, so it is walkable without jumping in both directions. One turn rises 4 blocks, so there are 3.5 blocks of headroom under the turn above. Floor exits fall on even step numbers, which are always side cells, and the exit step is flush with the floor. Floor blocks are removed only where a step needs headroom. Railings go around those openings, a rising balustrade follows the steps, and lanterns sit on the balustrade.
- **Bubble elevator:** a 3x5 timber enclosure in the north-east corner, the only place that fits inside the 11x11 top floor. Two 1x1 shafts with a divider: soul sand under the up shaft, magma under the down shaft, and bubble-column source blocks the full height (26 each). Each floor has an open door into each shaft. Doors cannot hold water, so the shafts stay sealed. There is an air pocket and a cap above the water.

### 7C/7D: rooms

Each room program places furniture only in free cells. That excludes the stair core and the ring around it, the elevator and its landings, and clear cross corridors to every wall centre (entrances and windows). Every functional block records the cell a player must stand in to use it. After furnishing, a pruning pass runs the walk model and removes anything whose use cell is unreachable, and notes it. The default build needs no pruning; on unusual sizes this keeps furniture from walling in other furniture.

### 7E: validation model (`interior_validation.py`)

The model is a player 1.8 tall that fits a 1-block gap. It steps up at most 0.5 without jumping, can climb stairs from their low side, and can fall at most 3 blocks. It uses real collision heights (slabs 0.5, beds 0.5625, chests 0.875, fences and panes not walkable; doors, carpets, open trapdoors and water passable). Search starts on the ground outside and runs forward and in reverse, so "connected" means you can get there and back.

It checks each floor by stairs alone, and by elevator alone with the stair steps removed from the graph. Elevator edges count only if the shaft passes its structural checks: base block, every source block, a sealed side on every water cell, an enclosed air pocket and cap, and a door on every floor. It also checks headroom over every step, every use spot, the 4 entrances, no interior block replacing structure, and the central pillar intact.

## Tower style (v5)

Built from a reference image of a Chinese storeyed tower (Yellow Crane Tower style). What sets it apart from the pagoda, and how each part is made:

| Reference feature | Implementation |
|---|---|
| Hip-and-gable top roof (xieshan / irimoya) with ridge ornaments | `RectRoof` with a gable setback: in the gable zone only the long sides slope up to a ridge, the ends are hipped, and the step between them is the gable triangle. `decorate_gables` dresses it with mangrove boards, a spruce tie beam, a copper apex ornament and upturned copper ridge-end ornaments (chiwen). |
| Cross-shaped base with gabled porches | Four lower, deeper wings (walls 3 rows below the hall, 8 blocks deep) with their own hip-and-gable roofs. They merge with the first eave skirt through `CompositeRoof` (highest surface wins), so the gables break out below and through the main eave. |
| Gable in the middle of a middle roof | Small dormer `RectRoof`s merged into the skirt of the storey below the top. |
| Tall storeys, rows of lit windows, many lanterns | A window in every bay (glass, or a traditional koshi, shoji or shitomido screen made of open trapdoors flush with the wall face; validation accepts a trapdoor held by its neighbours in the wall plane), a window-head beam, lanterns hung behind each bay, and lanterns under the eaves at every pillar. |
| Stone terrace with stairs and lanterns | 45 x 45 terrace, stone-brick-wall balustrade (connections solved like fences), stairs on all four sides (front 9 wide), stone lanterns at corners and stair heads. |
| Side pavilions | Two open pavilions on low platforms flanking the approach, each with its own hip-and-gable roof, brackets and lanterns. |

Engine changes: the roof renderer now works on a shape interface (`face`, `is_hip`, `raised`, `outer`, `tip_groups`). `RoofSpec` implements it with exactly its old behaviour (the pagoda output was checked byte-for-byte before and after). `RectRoof` and `CompositeRoof` are the new shapes. Every gabled roof gets the same clearance search as the pagoda's top roof: its eave or rise is raised until no roof block touches the walls below.

Validation adapts to the style. The tower is checked for left/right mirror symmetry (its front stairs, ridge direction and pavilions are not 4-fold), roof stairs are checked against their own roof's geometry, and gabled wings and dormers may meet a balcony edge.

## 4. Technical limitations and risks

- **Half-block resolution.** Curves are approximated in 0.5-block steps, so gentle curves show as visible steps. The concave profile and corner lift are tuned to read well at this resolution.
- **Stairs only face 4 ways.** On the diagonals, stair facing is a compromise, so hip ridges use slabs and full blocks instead.
- **Spec proportions vs. real pagodas.** A 42-block height over a 43-block footprint forces short upper storeys (4 rows, the lowest hidden by the railing).
- **Block updates.** Litematica pastes states as stored. Fence, pane and stair-corner states are precomputed to match what the game would compute, so pasting doesn't leave broken connections.
- **Litematica format.** Litematica for 1.20.4 and older reads format v6. Litemapy writes v6.1 by default, verified on reload. Format v7 (1.20.5+) is not used.
- **Litemapy is beta (0.11.0b0).** Only the stable core API is used (Region, BlockState, as_schematic, save, load), checked against its source.
- **Block-state table.** Taken from PrismarineJS minecraft-data (pc/1.20, which 1.20.1 maps to), bundled in `data/` so validation works offline.
- **Preview.** It's an approximation (flat colours, no textures). Use Litematica in game for the real look.
- **Entities.** Armor stands and item frames are written as Minecraft 1.20 NBT. Positions are relative to the region, as Litematica's 1.20 source expects, and rotation uses floats. The file round trip is verified, but entity placement can only be fully confirmed in game.
- **Bubble elevator in practice.** Getting off at a middle floor needs a well-timed push toward the door. Landing on the magma does a little damage unless you crouch. The stairs are the precise alternative.
- **Block entities.** Chests, barrels, furnaces and the like are pasted empty; Minecraft creates their block entities. The item frames are empty, since maps cannot be pre-made in a schematic.
- **Tower interiors.** The tower's floors are open and lit but not furnished, and its target height is met to within one block (the top roof absorbs the rounding, but never dips into the walls).
- **Small builds.** The elevator needs every floor to reach interior offset 5, and the stairs need offset 3. Smaller builds skip them and say so in the report.

## 5. Implementation plan (as built)

| Phase | Command | Adds |
|---|---|---|
| 1 | `python main.py --phase 1` | Litemapy export test: directional blocks saved, reloaded and compared |
| 2 | `--phase 2` | Podium, stairs, raised ground floor, pillars, beams, walls |
| 3 | `--phase 3` | First full curved roof |
| 4 | `--phase 4` | All tiers, decks seated on roofs, frieze closure, heart pillar |
| 5 | `--phase 5` | Entrances, windows, trapdoor panels, railings, brackets, lanterns, finial |
| 6 | `--phase 6` | Preview PNGs and full validation |
| 7 | default | Interiors (stages A-E with `--interior-stage`), final export and reload verification |

Every phase writes its own `.litematic` (for example `output/pagoda_phase3.litematic`), so each stage can be checked in game on its own.
