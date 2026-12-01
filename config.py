"""Building dimensions and configuration.

All values are plain numbers so the whole config can live in JSON.
Geometric values are mostly *ratios of the base body width*, so changing
`base_width` rescales the overhangs, upper tiers, foundation and pillar
spacing automatically. Heights are given for the reference width (17) and are
scaled by base_width / 17 when `scale_heights` is true.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, fields, asdict, is_dataclass
from typing import Optional

REFERENCE_WIDTH = 17


@dataclass
class RoofConfig:
    overhang_ratio_base: float = 0.70   # eave overhang / base_width, bottom roof
    overhang_ratio_top: float = 0.50    # eave overhang / base_width, top roof
    rise_base: float = 3.0              # height gained from eave rim to wall line, bottom roof
    rise_upper: float = 3.0             # same, for middle roofs
    rise_top: float = 4.0               # eave rim to peak, top roof
    curvature: float = 1.5              # profile exponent: 1 = straight, >1 = concave (Japanese)
    corner_lift: float = 2.0            # extra height at the eave corners (sori)
    corner_flare: float = 1.5           # corners reach this much further out in plan
    corner_span: float = 0.60           # fraction of each eave affected by lift and flare
    thickness: int = 2                  # roof shell thickness (rim is always 1)
    eave_offset: float = -0.5           # rim surface height relative to top of the wall beam
    bracket_depth: int = 2              # rings of bracket blocks under the eaves
    ridge_raise: int = 1                # hip ridges sit this many half-blocks above the slope
    rafter_spacing: int = 2             # underside rafter every N blocks along the eave (0 = plain soffit)
    ornaments: bool = True              # copper corner tips and ridge-end ornaments


WINDOW_STYLES = ("glass", "koshi", "shoji", "shitomido")


@dataclass
class TowerConfig:
    """Extras for style = "tower" (Chinese-style storeyed tower, see configs/tower.json)."""
    wing_half_width: int = 5            # gabled porch wings on the ground floor (11 wide)
    wing_depth: int = 8                 # how far each wing projects beyond the core wall
    wing_wall_drop: int = 3             # wing walls are this many rows lower than the main hall
    wing_overhang: float = 2.5
    wing_rise: float = 5.5
    wing_setback: int = 2               # gable set back from the wing's outer eave
    top_overhang: float = 4.5           # top hip-and-gable roof beyond the top walls
    top_rise: float = 10.0
    top_setback: int = 4
    dormers: bool = True                # small gables in the middle of each face, tier below the top
    dormer_half_width: int = 3
    dormer_rise: float = 4.0
    terrace_margin: int = 3             # stone terrace beyond the wing floors
    front_stair_width: int = 9
    side_stair_width: int = 5
    pavilions: bool = True              # two detached pavilions flanking the approach
    pavilion_half: int = 3              # 7 x 7 pavilion body
    pavilion_x: int = 13                # offset either side of the centre line
    pavilion_gap: int = 6               # distance in front of the terrace stairs
    window_lights: bool = True          # lanterns hung behind the window bays
    window_style: str = "glass"         # glass | koshi | shoji | shitomido
    eave_lanterns: bool = True          # lanterns under the eaves at every pillar


@dataclass
class PagodaConfig:
    # Massing
    style: str = "pagoda"               # "pagoda" (Japanese five-storey) or "tower" (Chinese storeyed tower)
    tiers: int = 5
    base_width: int = 17                # ground-floor body width (odd number of blocks)
    top_width_ratio: float = 0.53       # top body width / base width
    foundation_margin_ratio: float = 0.24  # podium margin each side / base_width (17 -> 4 -> 25x25)
    foundation_height: int = 2
    interior_expansion: int = 2         # extra blocks per side for every storey; roofs stay unchanged
    expand_foundation: bool = True      # widen the podium by the same amount
    ground_floor_margin: int = 1        # raised wooden floor margin beyond ground walls
    deck_margin: int = 2                # upper balcony width beyond the walls (railing on outer ring)
    floor_thickness: int = 1
    ground_wall_height: int = 5         # rows incl. top beam
    upper_wall_height: int = 4          # rows incl. top beam
    pillar_spacing: float = 4.0         # target bay width; odd bay count keeps a centre bay
    scale_heights: bool = True
    target_height: Optional[int] = None  # if set, vertical sizes are tuned to hit this total

    # Roof
    roof: RoofConfig = field(default_factory=RoofConfig)
    tower: TowerConfig = field(default_factory=TowerConfig)

    # Details
    detail_density: float = 1.0         # 0 = bare frame, 1 = full detail
    finial_height: int = 6
    central_pillar: bool = True
    seed: int = 1027

    # Interiors (phase 7)
    interiors: bool = True              # furnished rooms, stairs and elevator
    interior_stage: str = "E"           # A analyse, B transport, C rooms, D furniture, E all
    staircase: bool = True              # spiral staircase around the heart pillar
    elevator: bool = True               # two-shaft bubble-column elevator
    entities: bool = True               # armor stands and item frames

    # Materials: role -> block id overrides (see materials.Palette)
    palette: dict = field(default_factory=dict)

    # Export
    name: str = "Five-Tier Pagoda"
    author: str = "LandryTech pagoda generator"
    description: str = "Procedurally generated Japanese five-tier pagoda (Minecraft 1.20.1)"
    margin: int = 1                     # empty border around the build inside the region

    # ------------------------------------------------------------------
    def validate(self) -> None:
        errs = []
        if self.tiers < 1 or self.tiers > 9:
            errs.append("tiers must be 1..9")
        if self.base_width < 9:
            errs.append("base_width must be >= 9 (smaller bodies leave no room for walls and roofs)")
        if self.base_width % 2 == 0:
            errs.append("base_width must be odd so the pagoda has a centre column")
        if not (0.2 <= self.top_width_ratio <= 1.0):
            errs.append("top_width_ratio must be in 0.2..1.0")
        if not (0 <= self.interior_expansion <= 6):
            errs.append("interior_expansion must be 0..6")
        if self.tower.window_style not in WINDOW_STYLES:
            errs.append("tower.window_style must be one of " + ", ".join(WINDOW_STYLES))
        if self.style not in ("pagoda", "tower"):
            errs.append("style must be 'pagoda' or 'tower'")
        if str(self.interior_stage).upper() not in ("A", "B", "C", "D", "E"):
            errs.append("interior_stage must be one of A, B, C, D, E")
        if self.deck_margin < 1:
            errs.append("deck_margin must be >= 1")
        if self.ground_wall_height < 3 or self.upper_wall_height < 2:
            errs.append("wall heights too small")
        if self.floor_thickness < 1:
            errs.append("floor_thickness must be >= 1")
        if self.roof.curvature <= 0:
            errs.append("roof.curvature must be > 0")
        if self.roof.thickness < 1:
            errs.append("roof.thickness must be >= 1")
        if not (0.0 <= self.detail_density <= 1.0):
            errs.append("detail_density must be in 0..1")
        if errs:
            raise ValueError("Invalid config: " + "; ".join(errs))

    def to_dict(self) -> dict:
        return asdict(self)

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_dict(), f, indent=2)

    @classmethod
    def from_dict(cls, d: dict) -> "PagodaConfig":
        d = dict(d)
        roof = RoofConfig(**_known(RoofConfig, d.pop("roof", {}) or {}))
        tower = TowerConfig(**_known(TowerConfig, d.pop("tower", {}) or {}))
        cfg = cls(roof=roof, tower=tower, **_known(cls, d))
        cfg.validate()
        return cfg

    @classmethod
    def load(cls, path: str) -> "PagodaConfig":
        with open(path, "r", encoding="utf-8") as f:
            return cls.from_dict(json.load(f))


def _known(dc, d: dict) -> dict:
    names = {f.name for f in fields(dc)}
    unknown = set(d) - names
    if unknown:
        raise KeyError("Unknown config keys for %s: %s" % (dc.__name__, sorted(unknown)))
    return {k: v for k, v in d.items() if k in names and k not in ("roof", "tower")}


def default_config() -> PagodaConfig:
    cfg = PagodaConfig()
    cfg.validate()
    return cfg
