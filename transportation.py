"""Vertical transportation: a spiral staircase around the heart pillar and a
two-shaft bubble-column elevator (phase 7B).

Spiral staircase
    A one-block-wide helix on the 8 cells around the central pillar (the
    pillar is the newel post). Every step rises half a block, made of
    alternating bottom and top slabs, so a player walks up and down without
    jumping (Minecraft auto-steps 0.6 blocks). One turn rises 4 blocks, which
    leaves 3.5 blocks of headroom under the turn above. Each floor is reached
    at a step that is flush with it (always a side cell, never a corner),
    and the floor around that exit stays open. Floor blocks are removed only
    where a step needs headroom; railings go around those openings and a
    rising balustrade follows the steps on the outer side.

Bubble elevator
    Two 1x1 water columns side by side in a 3x5 timber enclosure: soul sand
    under the "up" shaft, magma under the "down" shaft. Every cell is a
    bubble-column source block. Each floor has an open door into each shaft;
    doors are not waterloggable, so the water stays inside.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional

from geometry import BlockGrid, cheb, face_of
from materials import make_block, slab, log, lantern, Block

RING1 = [(0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1), (1, 0), (1, 1)]   # starts south, turns clockwise
PLAYER_HEIGHT = 1.8

# elevator footprint (offsets from the centre): enclosure x 3..5, z -5..-1
ELEV_UP = (4, -2)
ELEV_DOWN = (4, -4)
ELEV_UP_DOOR, ELEV_UP_DOOR_FACING, ELEV_UP_LANDING = (4, -1), "north", (4, 0)
ELEV_DOWN_DOOR, ELEV_DOWN_DOOR_FACING, ELEV_DOWN_LANDING = (3, -4), "east", (2, -4)
ELEV_BOX = [(x, z) for x in range(3, 6) for z in range(-5, 0)]
ELEV_REACH = 5   # the enclosure needs interior offsets up to 5 on every floor


@dataclass
class Step:
    n: int
    cell: tuple          # (dx, dz)
    s: float             # walking surface height
    y: int               # block y
    kind: str            # "bottom" / "top" slab


@dataclass
class TransportPlan:
    walk_levels: list                      # feet y of every floor
    steps: list = field(default_factory=list)
    stair_exits: dict = field(default_factory=dict)     # floor -> (dx, dz) ring-2 landing cell
    stair_exit_steps: dict = field(default_factory=dict)  # floor -> Step
    openings: set = field(default_factory=set)          # removed floor blocks (world coords)
    railing: list = field(default_factory=list)
    elevator: bool = False
    shafts: dict = field(default_factory=dict)          # "up"/"down" -> dict(cell, door, landing, base, top, drag)
    reserved: dict = field(default_factory=dict)        # floor -> {(dx, dz): reason}
    notes: list = field(default_factory=list)

    @property
    def stair(self) -> bool:
        return bool(self.steps)


def _floor_for_height(levels: list, s: float) -> int:
    k = 0
    for i, w in enumerate(levels):
        if w <= s + 1e-9:
            k = i
    return k


def build_transport(grid: BlockGrid, layout, pal, stair: bool = True, elevator: bool = True) -> TransportPlan:
    cx, cz = layout.cx, layout.cz
    tiers = layout.tiers
    levels = [t.floor_y + 1 for t in tiers]
    plan = TransportPlan(levels)
    for i in range(len(tiers)):
        plan.reserved[i] = {}
    if len(tiers) < 2:
        plan.notes.append("single storey: no vertical transport needed")
        return plan
    min_ih = min(t.body_half - 1 for t in tiers)
    floor_comps = {"tier%d.floor" % (t.index + 1) for t in tiers}

    # ------------------------------------------------------------------ stairs
    if stair and min_ih >= 3:
        s0 = levels[0]
        total = 2 * (levels[-1] - s0)
        exits_n = {2 * (w - s0): k for k, w in enumerate(levels)}
        for n in range(1, total + 1):
            cell = RING1[n % 8]
            s = s0 + n / 2.0
            if n % 2:
                y, kind = s0 + (n - 1) // 2, "bottom"
            else:
                y, kind = s0 + n // 2 - 1, "top"
            plan.steps.append(Step(n, cell, s, y, kind))
        # headroom: clear everything a walking player needs above every step
        for st in plan.steps:
            x, z = cx + st.cell[0], cz + st.cell[1]
            for y in range(st.y + 1, int(math.floor(st.s + PLAYER_HEIGHT)) + 1):
                owner = grid.owner.get((x, y, z), "")
                if owner in floor_comps:
                    grid.remove(x, y, z)
                    plan.openings.add((x, y, z))
                elif not grid.is_air(x, y, z) and not owner.startswith("transport"):
                    plan.notes.append("headroom blocked by %s at %s" % (owner, (x, y, z)))
        exit_set = set()
        for st in plan.steps:
            x, z = cx + st.cell[0], cz + st.cell[1]
            k = exits_n.get(st.n)
            mat = pal.stair_landing_slab if k is not None else pal.stair_slab
            grid.set(x, st.y, z, slab(mat, st.kind), "transport.stair", allow=floor_comps)
            plan.openings.discard((x, st.y, z))
            if k is not None:
                ux, uz = st.cell
                plan.stair_exits[k] = (2 * ux, 2 * uz)
                plan.stair_exit_steps[k] = st
                exit_set.add(((2 * ux, 2 * uz), levels[k]))
        plan.stair_exits[0] = (2 * RING1[0][0], 2 * RING1[0][1])
        exit_set.add((plan.stair_exits[0], levels[0]))

        def protected(c, y):
            return any(c == ec and y in (lv, lv + 1) for ec, lv in exit_set)

        # rising balustrade on the outer side of the steps
        for st in plan.steps:
            local = levels[_floor_for_height(levels, st.s)]
            if st.s - local < 1.5:
                continue
            ux, uz = st.cell
            outs = [(2 * ux, 2 * uz)] if ux == 0 or uz == 0 else [(2 * ux, uz), (ux, 2 * uz), (2 * ux, 2 * uz)]
            y = int(math.ceil(st.s))
            for c in outs:
                if protected(c, y):
                    continue
                if grid.set(cx + c[0], y, cz + c[1], make_block(pal.stair_railing), "transport.railing", mode="keep"):
                    plan.railing.append((c, y))
            if st.n % 8 == 4 and outs:
                c = outs[0]
                if (c, y) in plan.railing and grid.is_air(cx + c[0], y + 1, cz + c[1]):
                    grid.set(cx + c[0], y + 1, cz + c[1], lantern(pal.lantern, False), "transport.lantern")
        # guard rails around the stair openings on every upper floor
        for k in range(1, len(tiers)):
            w, fy = levels[k], tiers[k].floor_y
            for dx in range(-2, 3):
                for dz in range(-2, 3):
                    if cheb(dx, dz) != 2 or protected((dx, dz), w):
                        continue
                    hazard = False
                    for ax in (-1, 0, 1):
                        for az in (-1, 0, 1):
                            c1 = (dx + ax, dz + az)
                            if cheb(*c1) != 1:
                                continue
                            x1, z1 = cx + c1[0], cz + c1[1]
                            if grid.is_air(x1, fy, z1):
                                # how far would you fall?
                                surf = max((st.s for st in plan.steps if st.cell == c1 and st.s <= w + 0.01),
                                           default=-99)
                                if w - surf > 0.5:
                                    hazard = True
                    if hazard and grid.set(cx + dx, w, cz + dz, make_block(pal.stair_railing), "transport.railing",
                                           mode="keep"):
                        plan.railing.append(((dx, dz), w))
        for k in range(len(tiers)):
            r = plan.reserved[k]
            for dx in range(-2, 3):
                for dz in range(-2, 3):
                    r[(dx, dz)] = "staircase"
            # keep the landing and the ring around the stair free
            for dx in range(-3, 4):
                for dz in range(-3, 4):
                    if cheb(dx, dz) == 3:
                        r.setdefault((dx, dz), "stair circulation")
    elif stair:
        plan.notes.append("spiral staircase skipped: the smallest floor (interior offsets up to %d) "
                          "cannot fit the 5x5 stair core plus a circulation ring" % min_ih)

    # --------------------------------------------------------------- elevator
    if elevator and min_ih >= ELEV_REACH:
        _build_elevator(grid, layout, pal, plan, levels, floor_comps)
    elif elevator:
        plan.notes.append("bubble elevator skipped: the smallest floor (interior offsets up to %d) "
                          "cannot hold the 3x5 shaft enclosure" % min_ih)
    return plan


def _build_elevator(grid, layout, pal, plan, levels, floor_comps):
    cx, cz = layout.cx, layout.cz
    tiers = layout.tiers
    base_y = tiers[0].floor_y
    top_w = levels[-1]
    top_wall = top_w + 2
    shafts = {
        "up": dict(cell=ELEV_UP, door=ELEV_UP_DOOR, facing=ELEV_UP_DOOR_FACING, landing=ELEV_UP_LANDING,
                   base_block=pal.elevator_up_base, drag=False, door_block=pal.door_up),
        "down": dict(cell=ELEV_DOWN, door=ELEV_DOWN_DOOR, facing=ELEV_DOWN_DOOR_FACING, landing=ELEV_DOWN_LANDING,
                     base_block=pal.elevator_down_base, drag=True, door_block=pal.door_down),
    }
    floor_levels = {t.floor_y for t in tiers[1:]}
    water = {s["cell"] for s in shafts.values()}
    doors = {s["door"] for s in shafts.values()}
    corners = {(3, -5), (5, -5), (3, -1), (5, -1)}
    windows = {(3, -2), (4, -5)}
    allow = floor_comps
    # enclosure walls
    for (dx, dz) in ELEV_BOX:
        if (dx, dz) in water:
            continue
        x, z = cx + dx, cz + dz
        for y in range(levels[0], top_wall + 1):
            if y in floor_levels:
                continue  # the floor slab itself closes the shaft here
            k = _floor_for_height(levels, y)
            if (dx, dz) in doors and y in (levels[k], levels[k] + 1):
                continue
            if (dx, dz) in corners:
                b = log(pal.shaft_frame, "y")
            elif (dx, dz) in windows and y == levels[k] + 1:
                b = make_block(pal.shaft_window)
            else:
                b = make_block(pal.shaft_wall)
            grid.set(x, y, z, b, "transport.elevator", allow=allow)
        # cap one block above the enclosure (only where nothing is there yet)
        grid.set(x, top_wall + 1, z, make_block(pal.shaft_wall), "transport.elevator", mode="keep")
    for name, s in shafts.items():
        dx, dz = s["cell"]
        x, z = cx + dx, cz + dz
        grid.set(x, base_y, z, make_block(s["base_block"]), "transport.elevator", allow=allow)
        for y in range(levels[0], top_w + 1):
            grid.set(x, y, z, make_block("minecraft:bubble_column", drag=s["drag"]), "transport.elevator",
                     allow=allow)
        # air pocket above the water, inside the enclosure, then the cap
        for y in range(top_w + 1, top_wall + 1):
            grid.remove(x, y, z)
        grid.set(x, top_wall + 1, z, make_block(pal.shaft_wall), "transport.elevator", mode="keep")
        ddx, ddz = s["door"]
        for k, w in enumerate(levels):
            grid.set(cx + ddx, w, cz + ddz, make_block(s["door_block"], facing=s["facing"], half="lower",
                                                        hinge="left", open=True), "transport.door", allow=allow)
            grid.set(cx + ddx, w + 1, cz + ddz, make_block(s["door_block"], facing=s["facing"], half="upper",
                                                            hinge="left", open=True), "transport.door", allow=allow)
        plan.shafts[name] = dict(cell=s["cell"], door=s["door"], landing=s["landing"], base=base_y,
                                 bottom=levels[0], top=top_w, drag=s["drag"], base_block=s["base_block"])
    plan.elevator = True
    for k in range(len(tiers)):
        r = plan.reserved[k]
        for c in ELEV_BOX:
            r[c] = "elevator"
        for s in shafts.values():
            r[s["landing"]] = "elevator landing"
            lx, lz = s["landing"]
            # one more free cell in front of the landing so it joins the room
            fx, fz = (lx, lz + 1) if s["facing"] == "north" else (lx - 1, lz)
            r.setdefault((fx, fz), "elevator approach")
