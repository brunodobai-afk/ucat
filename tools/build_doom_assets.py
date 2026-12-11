#!/usr/bin/env python3
"""
Build unified 256-color Doom PLAYPAL + 5-level COLORMAP + textures/sprites/HUD
for both PC (assets/doom_pack.py) and TI-83 CE (ti83ce_doom/src/doom_assets.h).

By default, uses 100% open-source BSD-3-Clause assets from assets/freedoom/.
Optionally accepts `--wad path/to/DOOM.WAD` if the user supplies their own IWAD.
"""

import argparse
import os
import struct
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image


TRANSPARENT_IDX = 255
WALL_SIZE = 32
FLAT_SIZE = 32
SKY_W = 128
SKY_H = 32


def packbits_encode(data: bytes) -> bytes:
    """Simple PackBits RLE encoder (literals 0..127, runs 128..255)."""
    out = bytearray()
    i, n = 0, len(data)
    while i < n:
        run = 1
        while i + run < n and run < 129 and data[i + run] == data[i]:
            run += 1
        if run >= 3:
            out.append(257 - run)
            out.append(data[i])
            i += run
        else:
            lit_start = i
            lit_len = 0
            while i < n and lit_len < 128:
                r = 1
                while i + r < n and r < 3 and data[i + r] == data[i]:
                    r += 1
                if r >= 3 and lit_len > 0:
                    break
                i += 1
                lit_len += 1
            out.append(lit_len - 1)
            out.extend(data[lit_start:lit_start + lit_len])
    return bytes(out)


def load_playpal(freedoom_dir: str, wad_path: Optional[str] = None) -> np.ndarray:
    """Return (256, 3) uint8 palette from Freedoom playpal-base.lmp or user WAD."""
    raw: Optional[bytes] = None
    if wad_path:
        raw = extract_wad_lump(wad_path, "PLAYPAL")
        if raw and len(raw) >= 768:
            raw = raw[:768]
    if raw is None:
        pal_path = os.path.join(freedoom_dir, "lumps", "playpal", "playpal-base.lmp")
        with open(pal_path, "rb") as f:
            raw = f.read(768)
    arr = np.frombuffer(raw, dtype=np.uint8).reshape((256, 3)).copy()
    return arr


def extract_wad_lump(wad_path: str, lump_name: str) -> Optional[bytes]:
    """Minimal IWAD/PWAD lump reader for optional local --wad override."""
    with open(wad_path, "rb") as f:
        header = f.read(12)
        if len(header) < 12 or header[:4] not in (b"IWAD", b"PWAD"):
            return None
        num_lumps, dir_off = struct.unpack("<II", header[4:12])
        f.seek(dir_off)
        target = lump_name.upper().encode("ascii")
        for _ in range(num_lumps):
            entry = f.read(16)
            if len(entry) < 16:
                break
            off, size = struct.unpack("<II", entry[:8])
            name = entry[8:16].split(b"\x00", 1)[0].upper()
            if name == target:
                f.seek(off)
                return f.read(size)
    return None


def decode_wad_picture(data: bytes, pal: np.ndarray) -> Image.Image:
    """Decode classic Doom column-post picture lump into RGBA Image."""
    w, h, _lx, _ty = struct.unpack("<HHHH", data[:8])
    col_offs = struct.unpack(f"<{w}I", data[8:8 + 4 * w])
    rgba = np.zeros((h, w, 4), dtype=np.uint8)
    for x in range(w):
        pos = col_offs[x]
        while pos < len(data):
            top = data[pos]
            if top == 0xFF:
                break
            length = data[pos + 1]
            pos += 3
            for i in range(length):
                cidx = data[pos + i]
                y = top + i
                if 0 <= y < h:
                    rgba[y, x, :3] = pal[cidx]
                    rgba[y, x, 3] = 255
            pos += length + 1
    return Image.fromarray(rgba, mode="RGBA")


def decode_wad_flat(data: bytes, pal: np.ndarray) -> Image.Image:
    """Decode 64x64 Doom flat lump into RGBA Image."""
    idx = np.frombuffer(data[:4096], dtype=np.uint8).reshape((64, 64))
    rgb = pal[idx]
    alpha = np.full((64, 64, 1), 255, dtype=np.uint8)
    return Image.fromarray(np.concatenate([rgb, alpha], axis=2), mode="RGBA")


def load_rgba_image(
    freedoom_dir: str,
    rel_path: str,
    wad_path: Optional[str],
    pal: np.ndarray,
    wad_lump: Optional[str] = None,
    is_flat: bool = False,
) -> Image.Image:
    if wad_path and wad_lump:
        raw = extract_wad_lump(wad_path, wad_lump)
        if raw:
            try:
                if is_flat and len(raw) >= 4096:
                    return decode_wad_flat(raw, pal)
                if wad_lump == "STBAR" or len(raw) > 12:
                    return decode_wad_picture(raw, pal)
            except Exception:
                pass
    im = Image.open(os.path.join(freedoom_dir, rel_path.replace("/", os.sep)))
    return im.convert("RGBA")


def quantize_rgba(im: Image.Image, pal: np.ndarray, col_major: bool = False, allow_trans: bool = True) -> np.ndarray:
    """Quantize RGBA image to indices 0..254, using 255 for transparent pixels."""
    arr = np.array(im, dtype=np.uint8)
    rgb = arr[:, :, :3].astype(np.int32)
    alpha = arr[:, :, 3]
    pal255 = pal[:255].astype(np.int32)

    flat_rgb = rgb.reshape((-1, 3))
    diff = flat_rgb[:, None, :] - pal255[None, :, :]
    # Perceptual luminance-weighted squared RGB distance
    w = np.array([3, 6, 1], dtype=np.int32)
    dist = np.sum(diff * diff * w, axis=2)
    idx = np.argmin(dist, axis=1).astype(np.uint8).reshape(rgb.shape[:2])

    if allow_trans:
        idx = np.where(alpha < 128, np.uint8(TRANSPARENT_IDX), idx)

    if col_major:
        idx = idx.T.copy()
    return idx


def quantize_palette_map(target_rgb: np.ndarray, pal: np.ndarray) -> np.ndarray:
    """Map (256, 3) target colors back to closest indices in pal[0..254]."""
    pal255 = pal[:255].astype(np.int32)
    t = target_rgb.astype(np.int32)
    diff = t[:, None, :] - pal255[None, :, :]
    w = np.array([3, 6, 1], dtype=np.int32)
    idx = np.argmin(np.sum(diff * diff * w, axis=2), axis=1).astype(np.uint8)
    idx[TRANSPARENT_IDX] = TRANSPARENT_IDX
    return idx


def build_colormaps(pal: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Build 5-level distance darkness COLORMAP + red pain + gold pickup LUTs."""
    levels = [1.0, 0.78, 0.58, 0.40, 0.24]
    cmap = np.zeros((len(levels), 256), dtype=np.uint8)
    for li, scale in enumerate(levels):
        if li == 0:
            cmap[li] = np.arange(256, dtype=np.uint8)
        else:
            scaled = np.clip((pal.astype(np.float32) * scale), 0, 255).astype(np.uint8)
            cmap[li] = quantize_palette_map(scaled, pal)

    # Damage pain red tint (blend 45% toward crimson)
    red_t = np.clip(pal.astype(np.float32) * 0.55 + np.array([115.0, 8.0, 8.0]), 0, 255).astype(np.uint8)
    tint_red = quantize_palette_map(red_t, pal)

    # Pickup bonus gold tint (blend 35% toward warm gold)
    gold_t = np.clip(pal.astype(np.float32) * 0.65 + np.array([92.0, 76.0, 12.0]), 0, 255).astype(np.uint8)
    tint_gold = quantize_palette_map(gold_t, pal)

    return cmap, tint_red, tint_gold


def crop_and_fit(im: Image.Image, target_w: int, target_h: int, anchor_bottom: bool = False) -> Image.Image:
    """Trim transparent margins while preserving aspect ratio inside (target_w, target_h)."""
    alpha = im.getchannel("A")
    bbox = alpha.getbbox()
    if bbox:
        im = im.crop(bbox)
    sw, sh = im.size
    scale = min(target_w / max(1, sw), target_h / max(1, sh))
    nw = max(1, int(round(sw * scale)))
    nh = max(1, int(round(sh * scale)))
    resized = im.resize((nw, nh), Image.Resampling.NEAREST)
    canvas = Image.new("RGBA", (target_w, target_h), (0, 0, 0, 0))
    ox = (target_w - nw) // 2
    oy = (target_h - nh) if anchor_bottom else (target_h - nh) // 2
    canvas.paste(resized, (ox, oy))
    return canvas


def composite_weapon_flash(base: Image.Image, flash: Image.Image, y_offset: int = 0) -> Image.Image:
    """Composite weapon muzzle flash cleanly onto top-center barrel mouth."""
    bw, bh = base.size
    fw, fh = flash.size
    pad_top = max(0, fh // 2)
    canvas = Image.new("RGBA", (max(bw, fw), bh + pad_top), (0, 0, 0, 0))
    canvas.paste(base, ((canvas.width - bw) // 2, pad_top))
    fx = (canvas.width - fw) // 2
    fy = max(0, y_offset)
    canvas.alpha_composite(flash, (fx, fy))
    return canvas


def pad_weapon_same_height(base: Image.Image, flash_comp: Image.Image) -> Tuple[Image.Image, Image.Image]:
    """Ensure base and flash variants share vertical height so barrel doesn't jump down."""
    if base.height == flash_comp.height and base.width == flash_comp.width:
        return base, flash_comp
    w = max(base.width, flash_comp.width)
    h = max(base.height, flash_comp.height)
    b_out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    b_out.paste(base, ((w - base.width) // 2, h - base.height))
    f_out = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    f_out.paste(flash_comp, ((w - flash_comp.width) // 2, h - flash_comp.height))
    return b_out, f_out


def main() -> int:
    parser = argparse.ArgumentParser(description="Build UCAT DOOM 256-color asset headers & Python packs.")
    parser.add_argument("--wad", default=None, help="Optional user-owned DOOM.WAD / DOOM1.WAD path")
    args = parser.parse_args()

    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    freedoom_dir = os.path.join(root, "assets", "freedoom")

    pal = load_playpal(freedoom_dir, args.wad)
    cmap, tint_red, tint_gold = build_colormaps(pal)

    # 1. 8 Wall Textures (32x32 column-major)
    wall_specs = [
        ("TEX_BROWN",  "patches/brown1.png",   "BROWN1"),
        ("TEX_COMP",   "patches/comp01_1.png", "COMP01"),
        ("TEX_GRAY",   "patches/shawn01.png",  "SHAWN2"),
        ("TEX_BRICK",  "patches/brbrick.png",  "STARTAN2"),
        ("TEX_DOOR",   "patches/door2_1.png",  "BIGDOOR2"),
        ("TEX_BDOOR",  "patches/door12_1.png", "BIGDOOR4"),
        ("TEX_EXIT",   "patches/exit1.png",    "EXITSIGN"),
        ("TEX_LITE",   "patches/aqlite01.png", "LITE3"),
    ]
    walls = []
    shawn_bg = load_rgba_image(freedoom_dir, "patches/shawn01.png", args.wad, pal, "SHAWN2")
    for name, rel, lump in wall_specs:
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump)
        if name == "TEX_EXIT":
            bg = shawn_bg.resize((WALL_SIZE, WALL_SIZE), Image.Resampling.NEAREST)
            fg = im.resize((28, 14), Image.Resampling.NEAREST)
            bg.alpha_composite(fg, (2, 9))
            im = bg
        else:
            im = im.resize((WALL_SIZE, WALL_SIZE), Image.Resampling.NEAREST)
        walls.append((name, quantize_rgba(im, pal, col_major=True, allow_trans=False)))

    # 2. 3 Floor/Ceiling Flats (32x32 row-major)
    flat_specs = [
        ("FLAT_FLOOR",  "flats/floor0_1.png", "FLOOR0_1"),
        ("FLAT_CEIL",   "flats/ceil1_1.png",  "CEIL3_5"),
        ("FLAT_NUKAGE", "flats/nukage1.png",  "NUKAGE1"),
    ]
    flats = []
    for name, rel, lump in flat_specs:
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump, is_flat=True)
        im = im.resize((FLAT_SIZE, FLAT_SIZE), Image.Resampling.NEAREST)
        flats.append((name, quantize_rgba(im, pal, col_major=False, allow_trans=False)))

    # 3. Sky Panorama (160x56 column-major)
    sky_im = load_rgba_image(freedoom_dir, "patches/rsky1.png", args.wad, pal, "RSKY1")
    sky_im = sky_im.resize((SKY_W, SKY_H), Image.Resampling.NEAREST)
    sky_idx = quantize_rgba(sky_im, pal, col_major=True, allow_trans=False)

    # 4. 3D Sprites (row-major, variable compact size, index 255 = transparent)
    sprite_specs = [
        # Trooper (0..4)
        ("SPR_POSS_IDLE",  "sprites/possa1.png", "POSSA1", (20, 26)),
        ("SPR_POSS_WALK",  "sprites/possb1.png", "POSSB1", (20, 26)),
        ("SPR_POSS_ATK",   "sprites/posse1.png", "POSSE1", (20, 26)),
        ("SPR_POSS_PAIN",  "sprites/possh0.png", "POSSH0", (20, 26)),
        ("SPR_POSS_DIE",   "sprites/possj0.png", "POSSJ0", (20, 20)),
        # Imp (5..9)
        ("SPR_IMP_IDLE",   "sprites/trooa1.png", "TROOA1", (20, 26)),
        ("SPR_IMP_WALK",   "sprites/troob1.png", "TROOB1", (20, 26)),
        ("SPR_IMP_ATK",    "sprites/trooe1.png", "TROOE1", (20, 26)),
        ("SPR_IMP_PAIN",   "sprites/trooi0.png", "TROOI0", (20, 26)),
        ("SPR_IMP_DIE",    "sprites/troom0.png", "TROOM0", (20, 18)),
        # Imp Fireball (10)
        ("SPR_FIREBALL",   "sprites/bal1a0.png", "BAL1A0", (10, 10)),
        # Pinky Demon (11..15)
        ("SPR_DEMON_IDLE", "sprites/sarga1.png", "SARGA1", (24, 24)),
        ("SPR_DEMON_WALK", "sprites/sargb1.png", "SARGB1", (24, 24)),
        ("SPR_DEMON_ATK",  "sprites/sarge1.png", "SARGE1", (24, 24)),
        ("SPR_DEMON_PAIN", "sprites/sargi0.png", "SARGI0", (24, 24)),
        ("SPR_DEMON_DIE",  "sprites/sargk0.png", "SARGK0", (24, 18)),
        # Explosive Barrel & Explosion (16..19)
        ("SPR_BARREL",     "sprites/bar1a0.png", "BAR1A0", (16, 22)),
        ("SPR_EXP0",       "sprites/bexpa0.png", "BEXPA0", (20, 22)),
        ("SPR_EXP1",       "sprites/bexpb0.png", "BEXPB0", (24, 24)),
        ("SPR_EXP2",       "sprites/bexpc0.png", "BEXPC0", (26, 26)),
        # Pickups (20..26)
        ("SPR_STIM",       "sprites/stima0.png", "STIMA0", (14, 10)),
        ("SPR_MEDI",       "sprites/media0.png", "MEDIA0", (16, 12)),
        ("SPR_ARMOR",      "sprites/arm1a0.png", "ARM1A0", (18, 14)),
        ("SPR_CLIP",       "sprites/ammoa0.png", "AMMOA0", (10, 10)),
        ("SPR_SHELLS",     "sprites/sboxa0.png", "SBOXA0", (16, 10)),
        ("SPR_SHOTGUN",    "sprites/shota0.png", "SHOTA0", (22, 10)),
        ("SPR_BKEY",       "sprites/bkeya0.png", "BKEYA0", (12, 14)),
    ]
    sprites = []
    for name, rel, lump, (sw, sh) in sprite_specs:
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump)
        fitted = crop_and_fit(im, sw, sh, anchor_bottom=True)
        sprites.append((name, sw, sh, quantize_rgba(fitted, pal, col_major=False, allow_trans=True)))

    # 5. 2D HUD Weapons, Status Bar, Mugshots, Digits & Logo
    def load_s(rel, lump):
        return load_rgba_image(freedoom_dir, rel, args.wad, pal, lump)

    fist_idle = crop_and_fit(load_s("sprites/punga0.png", "PUNGA0"), 40, 30, anchor_bottom=True)
    fist_atk = crop_and_fit(load_s("sprites/pungc0.png", "PUNGC0"), 40, 30, anchor_bottom=True)

    pis_b = load_s("sprites/pisga0.png", "PISGA0")
    pis_f = load_s("sprites/pisfa0.png", "PISFA0")
    pis_comp = composite_weapon_flash(pis_b, pis_f, y_offset=0)
    pis_b_p, pis_f_p = pad_weapon_same_height(pis_b, pis_comp)
    pis_idle = crop_and_fit(pis_b_p, 36, 34, anchor_bottom=True)
    pis_fire = crop_and_fit(pis_f_p, 36, 34, anchor_bottom=True)

    sht_b = load_s("sprites/shtga0.png", "SHTGA0")
    sht_f = load_s("sprites/shtfa0.png", "SHTFA0")
    sht_comp = composite_weapon_flash(sht_b, sht_f, y_offset=2)
    sht_b_p, sht_f_p = pad_weapon_same_height(sht_b, sht_comp)
    sht_idle = crop_and_fit(sht_b_p, 40, 36, anchor_bottom=True)
    sht_fire = crop_and_fit(sht_f_p, 40, 36, anchor_bottom=True)
    sht_pump1 = crop_and_fit(load_s("sprites/shtgb0.png", "SHTGB0"), 40, 36, anchor_bottom=True)
    sht_pump2 = crop_and_fit(load_s("sprites/shtgc0.png", "SHTGC0"), 40, 36, anchor_bottom=True)

    chg_b = load_s("sprites/chgga0.png", "CHGGA0")
    chg_f = load_s("sprites/chgfb0.png", "CHGFB0")
    chg_comp = composite_weapon_flash(chg_b, chg_f, y_offset=0)
    chg_b_p, chg_f_p = pad_weapon_same_height(chg_b, chg_comp)
    chg_idle = crop_and_fit(chg_b_p, 44, 32, anchor_bottom=True)
    chg_fire = crop_and_fit(chg_f_p, 44, 32, anchor_bottom=True)

    stbar_im = load_s("graphics/stbar.png", "STBAR").resize((160, 20), Image.Resampling.NEAREST)
    face_calm = load_s("graphics/stfst00.png", "STFST00").resize((16, 18), Image.Resampling.NEAREST)
    face_mid = load_s("graphics/stfst20.png", "STFST20").resize((16, 18), Image.Resampling.NEAREST)
    face_low = load_s("graphics/stfst40.png", "STFST40").resize((16, 18), Image.Resampling.NEAREST)
    face_grin = load_s("graphics/stfkill0.png", "STFKILL0").resize((16, 18), Image.Resampling.NEAREST)
    face_ouch = load_s("graphics/stfouch0.png", "STFOUCH0").resize((16, 18), Image.Resampling.NEAREST)
    face_dead = load_s("graphics/stfdead0.png", "STFDEAD0").resize((16, 18), Image.Resampling.NEAREST)
    bkey_hud = load_s("graphics/stkeys0.png", "STKEYS0").resize((6, 5), Image.Resampling.NEAREST)
    pct_hud = load_s("graphics/sttprcnt.png", "STTPRCNT").resize((6, 8), Image.Resampling.NEAREST)
    logo_hud = load_s("graphics/m_doom.png", "M_DOOM").resize((80, 18), Image.Resampling.NEAREST)

    hud_specs: List[Tuple[str, Image.Image, bool]] = [
        ("HUD_FIST_IDLE",  fist_idle, True),
        ("HUD_FIST_ATK",   fist_atk,  True),
        ("HUD_PIS_IDLE",   pis_idle,  True),
        ("HUD_PIS_FIRE",   pis_fire,  True),
        ("HUD_SHT_IDLE",   sht_idle,  True),
        ("HUD_SHT_FIRE",   sht_fire,  True),
        ("HUD_SHT_PUMP1",  sht_pump1, True),
        ("HUD_SHT_PUMP2",  sht_pump2, True),
        ("HUD_CHG_IDLE",   chg_idle,  True),
        ("HUD_CHG_FIRE",   chg_fire,  True),
        ("HUD_STBAR",      stbar_im,  False),
        ("HUD_FACE_CALM",  face_calm, False),
        ("HUD_FACE_MID",   face_mid,  False),
        ("HUD_FACE_LOW",   face_low,  False),
        ("HUD_FACE_GRIN",  face_grin, False),
        ("HUD_FACE_OUCH",  face_ouch, False),
        ("HUD_FACE_DEAD",  face_dead, False),
        ("HUD_KEY_BLUE",   bkey_hud,  True),
        ("HUD_PERCENT",    pct_hud,   True),
        ("HUD_LOGO",       logo_hud,  True),
    ]
    for d in range(10):
        dim = load_s(f"graphics/sttnum{d}.png", f"STTNUM{d}").resize((6, 8), Image.Resampling.NEAREST)
        hud_specs.append((f"HUD_NUM_{d}", dim, True))

    huds = []
    for name, im, trans in hud_specs:
        huds.append((name, im.width, im.height, quantize_rgba(im, pal, col_major=False, allow_trans=trans)))

    # Write uncompressed blobs for Python, and PackBits RLE blobs for TI-83 CE C header
    spr_pb_blob = bytearray()
    spr_pb_meta = []
    for name, w, h, data in sprites:
        spr_pb_meta.append((name, w, h, len(spr_pb_blob)))
        spr_pb_blob.extend(packbits_encode(data.tobytes()))

    hud_pb_blob = bytearray()
    hud_pb_meta = []
    for name, w, h, data in huds:
        hud_pb_meta.append((name, w, h, len(hud_pb_blob)))
        hud_pb_blob.extend(packbits_encode(data.tobytes()))

    wall_blob = b"".join(warr.tobytes() for _, warr in walls)
    flat_blob = b"".join(farr.tobytes() for _, farr in flats)
    sky_blob = sky_idx.tobytes()

    # Output 1: Python assets/doom_pack.py
    py_out = os.path.join(root, "assets", "doom_pack.py")
    with open(py_out, "w", encoding="utf-8") as f:
        f.write('"""Auto-generated UCAT DOOM 256-color asset pack (Freedoom BSD-3-Clause)."""\n')
        f.write("import numpy as np\n\n")
        f.write(f"TRANSPARENT_IDX = {TRANSPARENT_IDX}\n")
        f.write(f"WALL_SIZE = {WALL_SIZE}\n")
        f.write(f"FLAT_SIZE = {FLAT_SIZE}\n")
        f.write(f"SKY_W = {SKY_W}\n")
        f.write(f"SKY_H = {SKY_H}\n")
        f.write(f"PLAYPAL_RGB = np.frombuffer({pal.tobytes()!r}, dtype=np.uint8).reshape((256, 3))\n")
        f.write(f"COLORMAP = np.frombuffer({cmap.tobytes()!r}, dtype=np.uint8).reshape((5, 256))\n")
        f.write(f"TINT_RED = np.frombuffer({tint_red.tobytes()!r}, dtype=np.uint8)\n")
        f.write(f"TINT_GOLD = np.frombuffer({tint_gold.tobytes()!r}, dtype=np.uint8)\n")
        f.write(f"WALLS = np.frombuffer({wall_blob!r}, dtype=np.uint8).reshape(({len(walls)}, {WALL_SIZE}, {WALL_SIZE}))\n")
        f.write(f"FLATS = np.frombuffer({flat_blob!r}, dtype=np.uint8).reshape(({len(flats)}, {FLAT_SIZE}, {FLAT_SIZE}))\n")
        f.write(f"SKY = np.frombuffer({sky_blob!r}, dtype=np.uint8).reshape(({SKY_W}, {SKY_H}))\n")
        f.write("SPRITES = [\n")
        for (_n, _w, _h, d) in sprites:
            f.write(f"    np.frombuffer({d.tobytes()!r}, dtype=np.uint8).reshape(({_h}, {_w})),\n")
        f.write("]\n")
        f.write("HUDS = [\n")
        for (_, hw, hh, d) in huds:
            f.write(f"    np.frombuffer({d.tobytes()!r}, dtype=np.uint8).reshape(({hh}, {hw})),\n")
        f.write("]\n")

    # Output 2: C header ti83ce_doom/src/doom_assets.h
    c_out = os.path.join(root, "ti83ce_doom", "src", "doom_assets.h")
    os.makedirs(os.path.dirname(c_out), exist_ok=True)

    def emit_c_array(fp, ctype: str, cname: str, data: bytes) -> None:
        fp.write(f"static const {ctype} {cname}[{len(data)}] = {{\n")
        for i in range(0, len(data), 16):
            row = ", ".join(str(b) for b in data[i:i + 16])
            fp.write(f"    {row},\n")
        fp.write("};\n\n")

    with open(c_out, "w", encoding="utf-8") as f:
        f.write("/* Auto-generated UCAT DOOM 256-color asset header (Freedoom BSD-3-Clause) */\n")
        f.write("#ifndef DOOM_ASSETS_H\n#define DOOM_ASSETS_H\n\n#include <stdint.h>\n\n")
        f.write("#define DOOM_ASSET_PACKBITS  1\n")
        f.write(f"#define DOOM_TRANSPARENT_IDX {TRANSPARENT_IDX}U\n")
        f.write(f"#define DOOM_WALL_COUNT      {len(walls)}U\n")
        f.write(f"#define DOOM_WALL_SIZE       {WALL_SIZE}U\n")
        f.write(f"#define DOOM_FLAT_COUNT      {len(flats)}U\n")
        f.write(f"#define DOOM_FLAT_SIZE       {FLAT_SIZE}U\n")
        f.write(f"#define DOOM_SKY_W           {SKY_W}U\n")
        f.write(f"#define DOOM_SKY_H           {SKY_H}U\n")
        f.write(f"#define DOOM_SPR_COUNT       {len(sprites)}U\n")
        f.write(f"#define DOOM_HUD_COUNT       {len(huds)}U\n\n")

        f.write("typedef struct doom_img_desc {\n")
        f.write("    uint8_t  w;\n")
        f.write("    uint8_t  h;\n")
        f.write("    uint16_t off;\n")
        f.write("} doom_img_desc_t;\n\n")

        emit_c_array(f, "uint8_t", "g_doom_playpal_rgb", pal.tobytes())
        emit_c_array(f, "uint8_t", "g_doom_colormap", cmap.tobytes())
        emit_c_array(f, "uint8_t", "g_doom_tint_red", tint_red.tobytes())
        emit_c_array(f, "uint8_t", "g_doom_tint_gold", tint_gold.tobytes())
        emit_c_array(f, "uint8_t", "g_doom_walls", wall_blob)
        emit_c_array(f, "uint8_t", "g_doom_flats", flat_blob)
        emit_c_array(f, "uint8_t", "g_doom_sky", sky_blob)

        f.write(f"static const doom_img_desc_t g_doom_spr_desc[{len(spr_pb_meta)}] = {{\n")
        for name, w, h, off in spr_pb_meta:
            f.write(f"    {{ {w}U, {h}U, {off}U }}, /* {name} */\n")
        f.write("};\n\n")
        emit_c_array(f, "uint8_t", "g_doom_spr_pixels", bytes(spr_pb_blob))

        f.write(f"static const doom_img_desc_t g_doom_hud_desc[{len(hud_pb_meta)}] = {{\n")
        for name, w, h, off in hud_pb_meta:
            f.write(f"    {{ {w}U, {h}U, {off}U }}, /* {name} */\n")
        f.write("};\n\n")
        emit_c_array(f, "uint8_t", "g_doom_hud_pixels", bytes(hud_pb_blob))

        f.write("#endif /* DOOM_ASSETS_H */\n")

    total_c_bytes = (
        len(pal.tobytes()) + len(cmap.tobytes()) + len(tint_red.tobytes()) + len(tint_gold.tobytes())
        + len(wall_blob) + len(flat_blob) + len(sky_blob) + len(spr_pb_blob) + len(hud_pb_blob)
    )
    print("Built UCAT DOOM assets cleanly!")
    print(f"  Walls:   {len(walls)} textures = {len(wall_blob)} B")
    print(f"  Flats:   {len(flats)} flats    = {len(flat_blob)} B")
    print(f"  Sky:     {SKY_W}x{SKY_H}      = {len(sky_blob)} B")
    print(f"  Sprites: {len(sprites)} frames   = {len(spr_pb_blob)} B (PackBits)")
    print(f"  HUD:     {len(huds)} frames   = {len(hud_pb_blob)} B (PackBits)")
    print(f"  TOTAL C asset payload = {total_c_bytes} bytes ({total_c_bytes/1024:.1f} KB)")
    print(f"  Wrote {py_out}")
    print(f"  Wrote {c_out}")

    # Output 3: High-Resolution 1080p PC pack (assets/doom_hd.npz) using native crisp PNG sizes
    hd_walls = []
    for name, rel, lump in wall_specs:
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump)
        if name == "TEX_EXIT":
            bg = shawn_bg.resize((64, 64), Image.Resampling.NEAREST)
            fg = im.resize((56, 28), Image.Resampling.NEAREST)
            bg.alpha_composite(fg, (4, 18))
            im = bg
        else:
            im = im.resize((64, 64), Image.Resampling.NEAREST)
        hd_walls.append(quantize_rgba(im, pal, col_major=True, allow_trans=False))

    hd_flats = []
    for _name, rel, lump in flat_specs:
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump, is_flat=True).resize((64, 64), Image.Resampling.NEAREST)
        hd_flats.append(quantize_rgba(im, pal, col_major=False, allow_trans=False))

    sky_hd_im = load_rgba_image(freedoom_dir, "patches/rsky1.png", args.wad, pal, "RSKY1").resize((256, 128), Image.Resampling.NEAREST)
    sky_hd = quantize_rgba(sky_hd_im, pal, col_major=True, allow_trans=False)

    hd_spr_sizes = [
        (48, 60), (48, 60), (48, 60), (48, 60), (48, 46),  # Trooper
        (48, 60), (48, 60), (48, 60), (48, 60), (48, 42),  # Imp
        (24, 24),                                          # Fireball
        (56, 56), (56, 56), (56, 56), (56, 56), (56, 42),  # Demon
        (36, 48), (44, 48), (52, 52), (56, 56),            # Barrel + explosions
        (28, 22), (34, 26), (40, 32), (24, 22), (36, 24), (48, 20), (24, 28),  # Pickups
    ]
    hd_spr_dict = {}
    for idx_s, ((_name, rel, lump, _), (hsw, hsh)) in enumerate(zip(sprite_specs, hd_spr_sizes)):
        im = load_rgba_image(freedoom_dir, rel, args.wad, pal, lump)
        fitted = crop_and_fit(im, hsw, hsh, anchor_bottom=True)
        hd_spr_dict[f"spr_{idx_s}"] = quantize_rgba(fitted, pal, col_major=False, allow_trans=True)

    # Full crisp HD weapons, STBAR (640x60), mugshots, digits & logo
    hd_huds_imgs = [
        crop_and_fit(load_s("sprites/punga0.png", "PUNGA0"), 144, 100, anchor_bottom=True),
        crop_and_fit(load_s("sprites/pungc0.png", "PUNGC0"), 144, 100, anchor_bottom=True),
        crop_and_fit(pis_b_p, 120, 114, anchor_bottom=True),
        crop_and_fit(pis_f_p, 120, 114, anchor_bottom=True),
        crop_and_fit(sht_b_p, 140, 126, anchor_bottom=True),
        crop_and_fit(sht_f_p, 140, 126, anchor_bottom=True),
        crop_and_fit(load_s("sprites/shtgb0.png", "SHTGB0"), 140, 126, anchor_bottom=True),
        crop_and_fit(load_s("sprites/shtgc0.png", "SHTGC0"), 140, 126, anchor_bottom=True),
        crop_and_fit(chg_b_p, 168, 108, anchor_bottom=True),
        crop_and_fit(chg_f_p, 168, 108, anchor_bottom=True),
        load_s("graphics/stbar.png", "STBAR").resize((640, 60), Image.Resampling.NEAREST),
        load_s("graphics/stfst00.png", "STFST00").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stfst20.png", "STFST20").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stfst40.png", "STFST40").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stfkill0.png", "STFKILL0").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stfouch0.png", "STFOUCH0").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stfdead0.png", "STFDEAD0").resize((52, 54), Image.Resampling.NEAREST),
        load_s("graphics/stkeys0.png", "STKEYS0").resize((20, 15), Image.Resampling.NEAREST),
        load_s("graphics/sttprcnt.png", "STTPRCNT").resize((22, 26), Image.Resampling.NEAREST),
        load_s("graphics/m_doom.png", "M_DOOM").resize((320, 74), Image.Resampling.NEAREST),
    ]
    for d in range(10):
        hd_huds_imgs.append(load_s(f"graphics/sttnum{d}.png", f"STTNUM{d}").resize((22, 26), Image.Resampling.NEAREST))

    hd_hud_dict = {
        f"hud_{i}": quantize_rgba(im, pal, col_major=False, allow_trans=(i != 10 and not (11 <= i <= 16)))
        for i, im in enumerate(hd_huds_imgs)
    }

    hd_out = os.path.join(root, "assets", "doom_hd.npz")
    np.savez_compressed(
        hd_out,
        walls=np.stack(hd_walls, axis=0),
        flats=np.stack(hd_flats, axis=0),
        sky=sky_hd,
        **hd_spr_dict,
        **hd_hud_dict,
    )
    print(f"  Wrote {hd_out} ({os.path.getsize(hd_out)/1024:.1f} KB compressed HD pack)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
