"""Optional preview renderer (Pillow + NumPy, no Minecraft needed).

Each block is converted to a 6x6x6 sub-voxel shape (so stairs, slabs, fences,
panes, trapdoors, lanterns and chains keep their real silhouettes), then the
model is drawn as an isometric image with a z-buffer. Also renders a south
elevation and a top plan.
"""
from __future__ import annotations

import os
from typing import Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from geometry import BlockGrid, CCW, CW
from materials import Block, DIR_VEC

RES = 6          # sub-voxels per block edge
K = 2            # pixels per sub-voxel step in the iso projection

COLORS = {
    "dark_oak_planks": (67, 43, 21), "dark_oak_stairs": (67, 43, 21), "dark_oak_slab": (67, 43, 21),
    "dark_oak_log": (58, 44, 26), "stripped_dark_oak_log": (78, 58, 37),
    "dark_oak_fence": (60, 39, 19), "dark_oak_trapdoor": (80, 54, 26), "dark_oak_door": (76, 50, 25),
    "spruce_planks": (115, 85, 49), "spruce_stairs": (115, 85, 49), "spruce_slab": (115, 85, 49),
    "spruce_log": (58, 37, 16), "stripped_spruce_log": (116, 90, 52),
    "stone_bricks": (122, 121, 122), "stone_brick_stairs": (122, 121, 122), "stone_brick_slab": (122, 121, 122),
    "mossy_stone_bricks": (110, 120, 96), "polished_andesite": (134, 136, 135),
    "glass_pane": (178, 214, 222), "glass": (178, 214, 222),
    "lantern": (236, 178, 84), "chain": (52, 58, 74),
    "spruce_fence": (110, 81, 46), "spruce_trapdoor": (104, 77, 45),
    "mangrove_planks": (117, 54, 48), "mangrove_stairs": (117, 54, 48), "mangrove_slab": (117, 54, 48),
    "mangrove_log": (84, 66, 36), "stripped_mangrove_log": (120, 56, 49), "mangrove_trapdoor": (108, 47, 42),
    "mangrove_fence": (117, 54, 48),
    "waxed_exposed_copper": (161, 125, 103), "waxed_exposed_cut_copper": (154, 121, 101),
    "waxed_exposed_cut_copper_stairs": (154, 121, 101), "waxed_exposed_cut_copper_slab": (154, 121, 101),
    "cracked_stone_bricks": (118, 117, 118),
    # interior
    "barrel": (134, 100, 58), "chest": (163, 116, 48), "crafting_table": (128, 92, 54),
    "furnace": (112, 112, 112), "blast_furnace": (88, 88, 94), "smoker": (98, 84, 70), "anvil": (64, 64, 66),
    "smithing_table": (58, 44, 48), "grindstone": (142, 142, 142), "stonecutter": (124, 124, 124),
    "enchanting_table": (120, 36, 52), "bookshelf": (118, 88, 52), "lectern": (172, 132, 82),
    "brewing_stand": (124, 112, 90), "water_cauldron": (58, 62, 74), "cauldron": (58, 62, 74),
    "cartography_table": (102, 82, 62), "white_bed": (232, 232, 232), "red_bed": (160, 40, 40),
    "red_carpet": (160, 42, 40), "white_carpet": (236, 236, 236), "potted_bamboo": (80, 130, 60),
    "potted_cherry_sapling": (220, 160, 185), "potted_azalea_bush": (90, 120, 60), "flower_pot": (120, 70, 50),
    "candle": (230, 220, 190), "soul_lantern": (90, 190, 210), "soul_sand": (84, 64, 51),
    "magma_block": (142, 62, 30), "bubble_column": (64, 110, 205), "water": (64, 110, 205),
    "spruce_door": (110, 80, 50), "dark_oak_door": (72, 47, 25), "mangrove_door": (118, 50, 45),
    "glass": (200, 226, 236),
    "stone_brick_wall": (118, 117, 118), "polished_andesite_slab": (134, 136, 135),
}
DEFAULT_COLOR = (200, 0, 200)


def _shape(b: Block) -> np.ndarray:
    """Boolean [x, y, z] mask of a block at RES resolution."""
    R, H = RES, RES // 2
    m = np.zeros((R, R, R), dtype=bool)
    sid = b.short
    if sid.endswith("_slab"):
        t = b.get("type")
        if t == "bottom":
            m[:, :H, :] = True
        elif t == "top":
            m[:, H:, :] = True
        else:
            m[:] = True
    elif sid.endswith("_stairs"):
        top = b.get("half") == "top"
        if top:
            m[:, H:, :] = True
        else:
            m[:, :H, :] = True
        ys = slice(0, H) if top else slice(H, R)
        f = b.get("facing")
        shape = b.get("shape")

        def half_mask(d):
            q = np.zeros((R, R), dtype=bool)  # [x, z]
            if d == "east":
                q[H:, :] = True
            elif d == "west":
                q[:H, :] = True
            elif d == "south":
                q[:, H:] = True
            else:
                q[:, :H] = True
            return q

        fm = half_mask(f)
        if shape == "straight":
            q = fm
        elif shape == "outer_left":
            q = fm & half_mask(CCW[f])
        elif shape == "outer_right":
            q = fm & half_mask(CW[f])
        elif shape == "inner_left":
            q = fm | half_mask(CCW[f])
        else:
            q = fm | half_mask(CW[f])
        for yy in range(ys.start, ys.stop):
            m[:, yy, :] |= q
    elif sid.endswith("_fence"):
        m[2:4, :, 2:4] = True
        for d in ("north", "south", "east", "west"):
            if b.get(d) == "true":
                for yy in (2, 4):
                    if d == "east":
                        m[3:, yy, 2:4] = True
                    elif d == "west":
                        m[:3, yy, 2:4] = True
                    elif d == "south":
                        m[2:4, yy, 3:] = True
                    else:
                        m[2:4, yy, :3] = True
    elif sid.endswith("glass_pane"):
        conn = [d for d in ("north", "south", "east", "west") if b.get(d) == "true"]
        m[2:4, :, 2:4] = True
        for d in conn:
            if d == "east":
                m[3:, :, 2:4] = True
            elif d == "west":
                m[:3, :, 2:4] = True
            elif d == "south":
                m[2:4, :, 3:] = True
            else:
                m[2:4, :, :3] = True
    elif sid.endswith("_trapdoor"):
        if b.get("open") == "true":
            f = b.get("facing")  # panel lies on the side opposite the facing
            if f == "north":
                m[:, :, R - 1] = True
            elif f == "south":
                m[:, :, 0] = True
            elif f == "east":
                m[0, :, :] = True
            else:
                m[R - 1, :, :] = True
        elif b.get("half") == "top":
            m[:, R - 1, :] = True
        else:
            m[:, 0, :] = True
    elif sid == "lantern":
        if b.get("hanging") == "true":
            m[2:4, 1:4, 2:4] = True
            m[2:4, 4:, 2:4] = True
        else:
            m[2:4, 0:3, 2:4] = True
    elif sid == "chain":
        ax = b.get("axis")
        if ax == "y":
            m[2:4, :, 2:4] = True
        elif ax == "x":
            m[:, 2:4, 2:4] = True
        else:
            m[2:4, 2:4, :] = True
    else:
        m[:] = True
    return m


def build_subvoxels(grid: BlockGrid):
    """Return (occupancy colour index array [X, Y, Z] uint8, colour table)."""
    sx, sy, sz = grid.size
    vol = np.zeros((sx * RES, sy * RES, sz * RES), dtype=np.uint8)
    table = [(0, 0, 0)]
    cidx = {}
    shape_cache = {}
    for (x, y, z), b in grid.items():
        col = COLORS.get(b.short, DEFAULT_COLOR)
        if col not in cidx:
            cidx[col] = len(table)
            table.append(col)
        m = shape_cache.get(b)
        if m is None:
            m = _shape(b)
            shape_cache[b] = m
        sub = vol[x * RES:(x + 1) * RES, y * RES:(y + 1) * RES, z * RES:(z + 1) * RES]
        sub[m] = cidx[col]
    return vol, np.array(table, dtype=np.float32)


def _sprite(points) -> np.ndarray:
    """Pixel offsets covered by a polygon given in projected coordinates."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    ox, oy = int(np.floor(min(xs))), int(np.floor(min(ys)))
    w, h = int(np.ceil(max(xs))) - ox + 1, int(np.ceil(max(ys))) - oy + 1
    im = Image.new("L", (w, h), 0)
    ImageDraw.Draw(im).polygon([(p[0] - ox, p[1] - oy) for p in points], fill=255)
    a = np.array(im) > 0
    py, px = np.nonzero(a)
    return np.stack([px + ox, py + oy], axis=1)


# projection coefficients (screen_x = A*(x - z), screen_y = B*(x + z) - C*y);
# integer coefficients keep every face sprite an exact translation
VIEWS = {"high": (2, 1, 2), "steep": (2, 1, 4)}
_P = list(VIEWS["high"])


def _proj(x, y, z):
    a, b, c = _P
    return a * (x - z), b * (x + z) - c * y


def render_iso(vol: np.ndarray, table: np.ndarray, bg=(232, 236, 240), view: str = "high") -> Image.Image:
    """Axonometric view from the south-east. view='high' (classic isometric) or 'steep' (more of the walls visible)."""
    _P[:] = VIEWS[view]
    occ = vol > 0
    X, Y, Z = occ.shape
    pad = np.zeros((X + 1, Y + 1, Z + 1), dtype=bool)
    pad[:X, :Y, :Z] = occ
    faces = {
        "top": (occ & ~pad[:X, 1:Y + 1, :Z], 1.00, [(0, 1, 0), (1, 1, 0), (1, 1, 1), (0, 1, 1)]),
        "east": (occ & ~pad[1:X + 1, :Y, :Z], 0.76, [(1, 0, 0), (1, 1, 0), (1, 1, 1), (1, 0, 1)]),
        "south": (occ & ~pad[:X, :Y, 1:Z + 1], 0.60, [(0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1)]),
    }
    all_px, all_py, all_d, all_c = [], [], [], []
    for name, (mask, light, quad) in faces.items():
        xs, ys, zs = np.nonzero(mask)
        if len(xs) == 0:
            continue
        spr = _sprite([_proj(*q) for q in quad])
        bx, by = _proj(xs, ys, zs)
        col = table[vol[xs, ys, zs]] * light
        # subtle block-edge shading so individual blocks read
        if name == "top":
            edge = (xs % RES == 0) | (zs % RES == 0)
        elif name == "east":
            edge = (ys % RES == 0) | (zs % RES == 0)
        else:
            edge = (ys % RES == 0) | (xs % RES == 0)
        col = col * np.where(edge, 0.86, 1.0)[:, None]
        depth = (xs + ys + zs).astype(np.int32)
        for ox, oy in spr:
            all_px.append(bx + ox)
            all_py.append(by + oy)
            all_d.append(depth)
            all_c.append(col)
    px = np.concatenate(all_px)
    py = np.concatenate(all_py)
    d = np.concatenate(all_d)
    c = np.concatenate(all_c)
    px -= px.min() - 10
    py -= py.min() - 10
    W, Hh = int(px.max()) + 11, int(py.max()) + 11
    lin = py.astype(np.int64) * W + px
    order = np.lexsort((d, lin))           # by pixel, then depth ascending
    lin_s = lin[order]
    last = np.r_[lin_s[1:] != lin_s[:-1], True]
    sel = order[last]                      # nearest fragment per pixel
    img = np.empty((Hh * W, 3), dtype=np.float32)
    img[:] = bg
    img[lin[sel]] = c[sel]
    return Image.fromarray(np.clip(img.reshape(Hh, W, 3), 0, 255).astype(np.uint8))


def render_elevation(vol: np.ndarray, table: np.ndarray, scale: int = 2, bg=(232, 236, 240)) -> Image.Image:
    """Orthographic south elevation (looking north)."""
    occ = vol > 0
    X, Y, Z = occ.shape
    any_z = occ.any(axis=2)
    # nearest occupied cell from the south (largest z)
    zr = np.argmax(occ[:, :, ::-1], axis=2)
    z_hit = Z - 1 - zr
    col_idx = np.take_along_axis(vol, z_hit[:, :, None], axis=2)[:, :, 0]
    shade = 0.55 + 0.45 * (z_hit / max(1, Z - 1))
    img = table[col_idx] * shade[:, :, None]
    img[~any_z] = bg
    img = np.transpose(img, (1, 0, 2))[::-1]  # rows = y from top
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return im.resize((im.width * scale // 2, im.height * scale // 2), Image.NEAREST)


def render_plan(vol: np.ndarray, table: np.ndarray, scale: int = 2, bg=(232, 236, 240)) -> Image.Image:
    occ = vol > 0
    X, Y, Z = occ.shape
    any_y = occ.any(axis=1)
    yr = np.argmax(occ[:, ::-1, :], axis=1)
    y_hit = Y - 1 - yr
    col_idx = np.take_along_axis(vol, y_hit[:, None, :], axis=1)[:, 0, :]
    shade = 0.5 + 0.5 * (y_hit / max(1, Y - 1))
    img = table[col_idx] * shade[:, :, None]
    img[~any_y] = bg
    img = np.transpose(img, (1, 0, 2))
    im = Image.fromarray(np.clip(img, 0, 255).astype(np.uint8))
    return im.resize((im.width * scale // 2, im.height * scale // 2), Image.NEAREST)


def render_previews(grid: BlockGrid, out_dir: str, prefix: str = "pagoda") -> dict:
    """Write iso views from two corners, a south elevation, a plan and a contact sheet."""
    os.makedirs(out_dir, exist_ok=True)
    vol, table = build_subvoxels(grid)
    paths = {}
    iso_se = render_iso(vol, table)
    # view from the south-west: rotate the model 90 degrees about y
    iso_sw = render_iso(np.rot90(vol, k=1, axes=(0, 2)).copy(), table, view="steep")
    # view from below (eaves, rafters, brackets): mirror the model vertically,
    # render it from above, then flip the image back
    below = render_iso(vol[:, ::-1, :].copy(), table).transpose(Image.FLIP_TOP_BOTTOM)
    elev = render_elevation(vol, table)
    plan = render_plan(vol, table)
    for name, im in (("iso_se", iso_se), ("steep_sw", iso_sw), ("below_se", below),
                     ("elevation_south", elev), ("plan", plan)):
        p = os.path.join(out_dir, "%s_%s.png" % (prefix, name))
        im.save(p)
        paths[name] = p
    # contact sheet: steep view | above + below | elevation + plan
    col2_h = iso_se.height + below.height + 10
    sheet_w = iso_sw.width + max(iso_se.width, below.width) + max(elev.width, plan.width) + 40
    sheet_h = max(iso_sw.height, col2_h, elev.height + plan.height + 10) + 20
    sheet = Image.new("RGB", (sheet_w, sheet_h), (232, 236, 240))
    sheet.paste(iso_sw, (10, 10))
    x2 = 20 + iso_sw.width
    sheet.paste(iso_se, (x2, 10))
    sheet.paste(below, (x2, 20 + iso_se.height))
    x3 = x2 + max(iso_se.width, below.width) + 10
    sheet.paste(elev, (x3, 10))
    sheet.paste(plan, (x3, 20 + elev.height))
    p = os.path.join(out_dir, "%s_preview.png" % prefix)
    sheet.save(p)
    paths["sheet"] = p
    return paths


# ----------------------------------------------------------------------
# Interior-expansion preview (plans per tier + silhouette comparison)
# ----------------------------------------------------------------------

def _font(size: int):
    for name in ("DejaVuSans.ttf", "arial.ttf", "Arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _silhouette(vol: np.ndarray) -> np.ndarray:
    """[row, col] boolean silhouette seen from the south (rows from the top)."""
    return np.transpose(vol.any(axis=2))[::-1]


def render_expansion_preview(base_layout, new_layout, base_grid, new_grid, rows: list, path: str,
                             s: int = 6) -> dict:
    """Plan of every tier (roof eave outline, old and new walls, new pillars, usable
    interior) plus the south silhouette before and after."""
    from dataclasses import replace
    from roof_generator import height_field
    from geometry import cheb
    f_title, f_text, f_small = _font(16), _font(12), _font(11)
    n = len(new_layout.tiers)
    W = new_layout.size[0] * s
    pad, label_h = 14, 96
    cols = min(n, 5)
    panel_w, panel_h = W + pad, W + label_h
    plans_h = ((n + cols - 1) // cols) * (panel_h + pad)

    # silhouette comparison
    vol0, table = build_subvoxels(base_grid)
    vol1, _ = build_subvoxels(new_grid)
    sil0, sil1 = _silhouette(vol0), _silhouette(vol1)
    elev1 = np.array(render_elevation(vol1, table))
    added = sil1 & ~sil0
    removed = sil0 & ~sil1
    podium_rows = new_layout.foundation_height * RES
    above = slice(0, sil1.shape[0] - podium_rows)
    diff_above = int(added[above].sum() + removed[above].sum())
    overlay = elev1.copy()
    overlay[added] = (40, 170, 70)
    overlay[removed] = (220, 40, 160)
    ov_img = Image.fromarray(overlay.astype(np.uint8))
    el0 = render_elevation(vol0, table)
    sil_h = ov_img.height + 60

    # roofs alone, compared voxel for voxel (sub-block shapes included)
    cuts = {"tier%d.roof" % (t.index + 1): t.roof.inner_cut for t in new_layout.tiers}

    def roof_only(g):
        """Exposed roof only: everything outside the (new) deck edge of the storey above."""
        r = BlockGrid(*g.size)
        for p, b in g.items():
            comp = g.owner.get(p, "")
            if comp in cuts and cheb(p[0] - new_layout.cx, p[2] - new_layout.cz) > cuts[comp]:
                r.blocks[p] = b
        return r
    rv0, _ = build_subvoxels(roof_only(base_grid))
    rv1, _ = build_subvoxels(roof_only(new_grid))
    roof_sil_diff = int((_silhouette(rv0) ^ _silhouette(rv1)).sum())
    roof_vox_diff = int(((rv0 > 0) ^ (rv1 > 0)).sum())

    sheet_w = max(cols * panel_w + pad, el0.width + ov_img.width + 3 * pad + 360)
    sheet = Image.new("RGB", (sheet_w, 50 + plans_h + sil_h + pad), (246, 246, 244))
    d = ImageDraw.Draw(sheet)
    d.text((pad, 14), "Interior expansion: +%d blocks per side, roofs unchanged" %
           new_layout.cfg.interior_expansion, fill=(20, 20, 20), font=f_title)

    cx, cz = new_layout.cx, new_layout.cz
    for i, (t0, t) in enumerate(zip(base_layout.tiers, new_layout.tiers)):
        ox = pad + (i % cols) * panel_w
        oy = 50 + (i // cols) * (panel_h + pad)

        def cell(x, z, fill, inset=0):
            d.rectangle([ox + x * s + inset, oy + z * s + inset, ox + (x + 1) * s - 1 - inset,
                         oy + (z + 1) * s - 1 - inset], fill=fill)

        d.rectangle([ox, oy, ox + W - 1, oy + W - 1], fill=(255, 255, 255))
        roof = replace(t.roof, inner_cut=-1)
        foot = {(x, z) for (x, z) in height_field(roof)}
        for (x, z) in foot:
            cell(x, z, (214, 206, 196))
        fh = t.floor_half
        for x in range(cx - fh, cx + fh + 1):
            for z in range(cz - fh, cz + fh + 1):
                cell(x, z, (238, 214, 166))
        bh = t.body_half
        offs = set(t.pillar_offsets)
        for x in range(cx - bh, cx + bh + 1):
            for z in range(cz - bh, cz + bh + 1):
                dx, dz = x - cx, z - cz
                if cheb(dx, dz) == bh:
                    along = dz if abs(dx) == bh and abs(dz) != bh else dx
                    corner = abs(dx) == abs(dz)
                    cell(x, z, (40, 28, 18) if (corner or along in offs) else (150, 60, 50))
        cell(cx, cz, (40, 28, 18))
        # roof eave outline
        for (x, z) in foot:
            for vx, vz in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                if (x + vx, z + vz) not in foot:
                    x0, z0 = ox + x * s, oy + z * s
                    if vx == 1:
                        d.line([x0 + s, z0, x0 + s, z0 + s], fill=(70, 70, 70))
                    elif vx == -1:
                        d.line([x0, z0, x0, z0 + s], fill=(70, 70, 70))
                    elif vz == 1:
                        d.line([x0, z0 + s, x0 + s, z0 + s], fill=(70, 70, 70))
                    else:
                        d.line([x0, z0, x0 + s, z0], fill=(70, 70, 70))
        # old wall outline (dashed red) and old pillars
        b0 = t0.body_half
        x0, y0 = ox + (cx - b0) * s, oy + (cz - b0) * s
        x1, y1 = ox + (cx + b0 + 1) * s - 1, oy + (cz + b0 + 1) * s - 1
        for k in range(x0, x1, 8):
            d.line([k, y0, min(k + 4, x1), y0], fill=(220, 30, 30), width=2)
            d.line([k, y1, min(k + 4, x1), y1], fill=(220, 30, 30), width=2)
        for k in range(y0, y1, 8):
            d.line([x0, k, x0, min(k + 4, y1)], fill=(220, 30, 30), width=2)
            d.line([x1, k, x1, min(k + 4, y1)], fill=(220, 30, 30), width=2)
        for o in t0.pillar_offsets:
            for (px, pz) in ((cx + o, cz - b0), (cx + o, cz + b0), (cx - b0, cz + o), (cx + b0, cz + o)):
                c = (ox + px * s + s // 2, oy + pz * s + s // 2)
                d.ellipse([c[0] - 2, c[1] - 2, c[0] + 2, c[1] + 2], outline=(220, 30, 30))
        r = rows[i]
        ty = oy + W + 6
        d.text((ox, ty), "Tier %d   floor y=%d" % (r["tier"], r["floor_y"]), fill=(20, 20, 20), font=f_text)
        d.text((ox, ty + 17), "Walls %d -> %d   interior %dx%d -> %dx%d" % (
            r["body_old"], r["body_new"], r["interior_old"], r["interior_old"], r["interior_new"],
            r["interior_new"]), fill=(40, 40, 40), font=f_small)
        d.text((ox, ty + 32), "Roof eave %.1f (+%.1f flare), unchanged" % (r["roof_new"], r["flare"]),
               fill=(40, 40, 40), font=f_small)
        d.text((ox, ty + 47), "Overhang past wall %.1f -> %.1f" % (r["overhang_old"], r["overhang_new"]),
               fill=(40, 40, 40), font=f_small)
        d.text((ox, ty + 62), "Pillars/side %d -> %d   rows %d -> %d   clear h %d" % (
            len(r["pillars_old"]), len(r["pillars_new"]), r["rows_old"], r["rows_new"], r["height_new"]),
            fill=(40, 40, 40), font=f_small)
        if r["note"]:
            d.text((ox, ty + 77), r["note"], fill=(170, 60, 20), font=f_small)

    # legend
    ly = 50 + plans_h
    items = [((214, 206, 196), "roof footprint (unchanged)"), ((238, 214, 166), "new floor / deck"),
             ((150, 60, 50), "new wall"), ((40, 28, 18), "new pillar"), ((220, 30, 30), "old wall + pillars (dashed)")]
    lx = pad
    for col, txt in items:
        d.rectangle([lx, ly, lx + 12, ly + 12], fill=col)
        d.text((lx + 18, ly - 1), txt, fill=(30, 30, 30), font=f_small)
        lx += 30 + int(d.textlength(txt, font=f_small))

    sy = ly + 26
    sheet.paste(el0, (pad, sy))
    sheet.paste(ov_img, (2 * pad + el0.width, sy))
    tx = 3 * pad + el0.width + ov_img.width
    d.text((pad, sy + el0.height + 4), "before", fill=(30, 30, 30), font=f_small)
    d.text((2 * pad + el0.width, sy + ov_img.height + 4), "after (green = added, pink = removed)",
           fill=(30, 30, 30), font=f_small)
    d.text((tx, sy), "South silhouette comparison", fill=(20, 20, 20), font=f_text)
    d.text((tx, sy + 20), "Changed silhouette pixels above the podium: %d" % diff_above, fill=(40, 40, 40),
           font=f_small)
    d.text((tx, sy + 36), "Podium: %dx%d -> %dx%d" % (2 * base_layout.foundation_half + 1,
                                                      2 * base_layout.foundation_half + 1,
                                                      2 * new_layout.foundation_half + 1,
                                                      2 * new_layout.foundation_half + 1),
           fill=(40, 40, 40), font=f_small)
    d.text((tx, sy + 52), "Height %d -> %d" % (base_layout.total_height, new_layout.total_height),
           fill=(40, 40, 40), font=f_small)
    d.text((tx, sy + 76), "Exposed roofs only:", fill=(20, 20, 20), font=f_text)
    d.text((tx, sy + 96), "silhouette pixels changed: %d" % roof_sil_diff, fill=(40, 40, 40), font=f_small)
    d.text((tx, sy + 112), "roof volume changed: %d sub-voxels (%.2f blocks)" % (roof_vox_diff, roof_vox_diff / RES ** 3),
           fill=(40, 40, 40), font=f_small)
    d.text((tx, sy + 128), "(exposed roof outside the new deck edges)", fill=(90, 90, 90), font=f_small)
    d.text((tx, sy + 150), "Body silhouette changes are the wider walls,", fill=(90, 90, 90), font=f_small)
    d.text((tx, sy + 166), "railings and deck lanterns between the roofs.", fill=(90, 90, 90), font=f_small)
    sheet.save(path)
    return {"path": path, "silhouette_changed_above_podium": diff_above,
            "roof_silhouette_changed": roof_sil_diff, "roof_subvoxels_changed": roof_vox_diff,
            "silhouette_added": int(added.sum()), "silhouette_removed": int(removed.sum())}


# ----------------------------------------------------------------------
# Interior previews: one sheet per floor and an assembled cutaway
# ----------------------------------------------------------------------

def _subgrid(grid, keep):
    from geometry import BlockGrid as _BG
    g = _BG(*grid.size)
    for p, b in grid.items():
        if keep(p):
            g.blocks[p] = b
    return g


def _crop(im: Image.Image, bg=(232, 236, 240)) -> Image.Image:
    a = np.array(im)
    mask = np.any(np.abs(a.astype(int) - np.array(bg)) > 3, axis=2)
    ys, xs = np.nonzero(mask)
    if len(xs) == 0:
        return im
    return im.crop((max(0, xs.min() - 8), max(0, ys.min() - 8), xs.max() + 9, ys.max() + 9))


PLAN_COLORS = {"stair": (205, 165, 110), "elevator": (90, 150, 210), "wall": (70, 50, 40), "floor": (238, 226, 205),
               "reach": (214, 236, 200)}


def render_floor_previews(grid, layout, interior, nav, out_dir: str, prefix: str = "pagoda") -> list:
    """One image per floor: a cutaway view of the storey and an annotated plan."""
    from geometry import cheb
    from interior_validation import WalkGraph, bfs
    os.makedirs(out_dir, exist_ok=True)
    cx, cz = layout.cx, layout.cz
    f_title, f_text, f_small = _font(16), _font(12), _font(11)
    paths = []
    rows = {r["floor"]: r for r in (nav.rows if nav else [])}
    for k, t in enumerate(layout.tiers):
        fy, w = t.floor_y, t.floor_y + 1
        top = w + 1   # cut the walls 2 blocks up so the room is visible
        bh = t.body_half

        def keep(p, fy=fy, top=top, bh=bh):
            x, y, z = p
            return fy <= y <= top and cheb(x - cx, z - cz) <= bh + 2
        sub = _subgrid(grid, keep)
        vol, table = build_subvoxels(sub)
        iso = _crop(render_iso(vol, table, view="steep"))
        # plan
        s = 16
        ih = bh - 1
        n = 2 * bh + 1
        plan = Image.new("RGB", (n * s, n * s), (255, 255, 255))
        d = ImageDraw.Draw(plan)
        access = {e[1] for e in (interior.access.get(k, []) if interior else [])}
        reach = set()
        if nav is not None:
            pass
        for dx in range(-bh, bh + 1):
            for dz in range(-bh, bh + 1):
                x, z = cx + dx, cz + dz
                px, pz = (dx + bh) * s, (dz + bh) * s
                col = PLAN_COLORS["floor"]
                label = ""
                if cheb(dx, dz) == bh:
                    b = grid.get(x, w + 1, z) or grid.get(x, w, z)
                    col = PLAN_COLORS["wall"] if b is None or not b.id.endswith("glass_pane") else (150, 200, 220)
                    if b is not None and b.id.endswith("_door"):
                        col = (190, 90, 70)
                else:
                    stack = [grid.get(x, y, z) for y in range(w, w + 3)]
                    owner = grid.owner.get((x, w, z), "") or grid.owner.get((x, fy, z), "")
                    first = next((bb for bb in stack if bb is not None), None)
                    floorb = grid.get(x, fy, z)
                    if owner.startswith("transport.stair") or (floorb is None and cheb(dx, dz) <= 1):
                        col = PLAN_COLORS["stair"]
                    elif owner.startswith(("transport.elevator", "transport.door")) or \
                            grid.owner.get((x, w + 1, z), "").startswith("transport.elevator"):
                        b2 = grid.get(x, w, z)
                        col = (70, 130, 220) if b2 is not None and "bubble" in b2.id else PLAN_COLORS["elevator"]
                    elif first is not None:
                        col = COLORS.get(first.short, (180, 180, 180))
                    elif (dx, dz) in access:
                        col = (200, 235, 190)
                d.rectangle([px, pz, px + s - 1, pz + s - 1], fill=col, outline=(225, 225, 225))
                if (dx, dz) in access:
                    d.ellipse([px + 5, pz + 5, px + 10, pz + 10], fill=(40, 140, 60))
        for e in (interior.entities if interior else []):
            ex, ey, ez = e["pos"]
            if w <= ey < w + 3:
                dx, dz = int(ex) - cx, int(ez) - cz
                px, pz = (dx + bh) * s, (dz + bh) * s
                txt = "A" if "armor" in e["id"] else "F"
                d.text((px + 4, pz + 1), txt, fill=(255, 255, 255) if txt == "A" else (20, 20, 20), font=f_small)
        # landings
        if interior and interior.plan:
            pl = interior.plan
            marks = []
            if k in pl.stair_exits:
                marks.append((pl.stair_exits[k], "S"))
            for nm, sh in pl.shafts.items():
                marks.append((sh["landing"], "U" if nm == "up" else "D"))
            for (dx, dz), m in marks:
                px, pz = (dx + bh) * s, (dz + bh) * s
                d.rectangle([px + 1, pz + 1, px + s - 2, pz + s - 2], outline=(200, 30, 30), width=2)
                d.text((px + 4, pz + 1), m, fill=(200, 30, 30), font=f_small)
        # compose
        name = interior.names[k] if interior else "Floor %d" % (k + 1)
        r = rows.get(k + 1, {})
        lines = [name,
                 "Floor blocks y=%d, walk y=%d, interior %dx%d" % (fy, w, 2 * ih + 1, 2 * ih + 1),
                 "Reachable floor cells: %s / %s   furniture access: %s / %s" % (
                     r.get("reachable", "-"), r.get("usable", "-"), r.get("access_ok", "-"),
                     r.get("access_total", "-")),
                 "Stairs up/down: %s/%s   elevator up/down: %s/%s" % tuple(
                     {True: "yes", False: "NO", None: "n/a"}[r.get(key)] for key in
                     ("stair_up", "stair_down", "elev_up", "elev_down"))]
        items = interior.items.get(k, {}) if interior else {}
        inv = ", ".join("%d %s" % (v, kk) for kk, v in items.items() if kk not in ("chest",))
        H = max(iso.height, plan.height) + 120
        W = iso.width + plan.width + 40
        sheet = Image.new("RGB", (W, H), (246, 246, 244))
        sheet.paste(iso, (10, 100))
        sheet.paste(plan, (iso.width + 30, 100))
        dd = ImageDraw.Draw(sheet)
        dd.text((10, 10), lines[0], fill=(20, 20, 20), font=f_title)
        for i, ln in enumerate(lines[1:]):
            dd.text((10, 34 + 16 * i), ln, fill=(50, 50, 50), font=f_text)
        # wrap the inventory line
        words, cur, yy = inv.split(", "), "", 100 + max(iso.height, plan.height) + 6
        for wd in words:
            if dd.textlength(cur + wd, font=f_small) > W - 20:
                dd.text((10, yy), cur, fill=(70, 70, 70), font=f_small)
                yy += 14
                cur = ""
            cur += wd + ", "
        dd.text((10, yy), cur.rstrip(", "), fill=(70, 70, 70), font=f_small)
        legend = "Plan: S stair landing, U/D elevator landings, green dot = furniture use spot, A armor stand, F item frame"
        dd.text((iso.width + 30, 84), legend, fill=(90, 90, 90), font=f_small)
        p = os.path.join(out_dir, "%s_floor%d.png" % (prefix, k + 1))
        sheet.save(p)
        paths.append(p)
    return paths


def render_cutaway(grid, layout, path: str, mode: str = "quarter") -> str:
    """Assembled 3D view. mode='quarter': south-east quarter removed above the podium;
    mode='section': the whole south half removed, showing every floor in section."""
    cx, cz = layout.cx, layout.cz
    fy = layout.tiers[0].floor_y

    def keep(p):
        x, y, z = p
        if y < fy:
            return True
        if mode == "section":
            return z <= cz
        return not (x > cx and z > cz)
    sub = _subgrid(grid, keep)
    vol, table = build_subvoxels(sub)
    im = _crop(render_iso(vol, table, view="steep"))
    im.save(path)
    return path
