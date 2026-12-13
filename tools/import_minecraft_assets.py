#!/usr/bin/env python3
"""
Local Asset Importer for Minecraft Java Edition -> UCAT Pack 2
---------------------------------------------------------------
Reads ONLY from the user's locally installed copy of Minecraft
(`%APPDATA%/.minecraft/versions/<ver>/<ver>.jar` + `%APPDATA%/.minecraft/assets/indexes/`)
and builds:
  - `assets/minecraft_pack.npz`   (25 voxel blocks [top/side/bot 16x16 RGBA],
                                   crack stages, items, HUD sprites, sky, 4 mobs)
  - `assets/minecraft_audio/*.wav` (22050 Hz stereo PCM WAV SFX + C418 ambience)
  - `assets/minecraft_manifest.json`

All output files stay local to the user's machine (`.gitignore`d) and are
never uploaded to GitHub.
"""

import argparse
import io
import json
import os
import wave
import zipfile
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image

try:
    import av
except ImportError:
    av = None


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(REPO_ROOT, "assets")
AUDIO_OUT_DIR = os.path.join(ASSETS_DIR, "minecraft_audio")
PACK_OUT_PATH = os.path.join(ASSETS_DIR, "minecraft_pack.npz")
MANIFEST_OUT_PATH = os.path.join(ASSETS_DIR, "minecraft_manifest.json")

TARGET_SR = 22050


def find_minecraft_dir(explicit: Optional[str] = None) -> str:
    cands = [
        explicit,
        os.path.expandvars(r"%APPDATA%\.minecraft"),
        os.path.expanduser(r"~/.minecraft"),
    ]
    for c in cands:
        if c and os.path.isdir(os.path.join(c, "versions")):
            return c
    raise FileNotFoundError("Could not locate local .minecraft folder. Pass --dir <path>.")


def find_best_client_jar(mc_dir: str) -> Tuple[str, str]:
    vdir = os.path.join(mc_dir, "versions")
    preferred = ("1.20.2", "1.20.1", "1.20.4", "1.19.4", "1.19.3", "1.19.2")
    for ver in preferred:
        jar = os.path.join(vdir, ver, f"{ver}.jar")
        if os.path.isfile(jar):
            return ver, jar
    for entry in sorted(os.listdir(vdir), reverse=True):
        jar = os.path.join(vdir, entry, f"{entry}.jar")
        if os.path.isfile(jar):
            return entry, jar
    raise FileNotFoundError(f"No client .jar found under {vdir}")


def find_best_asset_index(mc_dir: str) -> Optional[str]:
    idir = os.path.join(mc_dir, "assets", "indexes")
    if not os.path.isdir(idir):
        return None
    best = None
    best_size = -1
    for fn in os.listdir(idir):
        if fn.endswith(".json"):
            fp = os.path.join(idir, fn)
            sz = os.path.getsize(fp)
            if sz > best_size:
                best_size = sz
                best = fp
    return best


def _load_png(zf: zipfile.ZipFile, path: str, size: Optional[Tuple[int, int]] = (16, 16)) -> np.ndarray:
    data = zf.read(path)
    im = Image.open(io.BytesIO(data)).convert("RGBA")
    if im.size[1] > im.size[0] and size == (16, 16) and im.size[0] == 16:
        im = im.crop((0, 0, 16, 16))
    if size is not None and im.size != size:
        im = im.resize(size, Image.Resampling.NEAREST)
    return np.asarray(im, dtype=np.uint8)


def _tint_rgba(arr: np.ndarray, rgb: Tuple[int, int, int]) -> np.ndarray:
    out = arr.astype(np.float32)
    out[:, :, 0] *= rgb[0] / 255.0
    out[:, :, 1] *= rgb[1] / 255.0
    out[:, :, 2] *= rgb[2] / 255.0
    return np.clip(out, 0, 255).astype(np.uint8)


def _composite(base: np.ndarray, over: np.ndarray) -> np.ndarray:
    a = over[:, :, 3:4].astype(np.float32) / 255.0
    rgb = base[:, :, :3].astype(np.float32) * (1.0 - a) + over[:, :, :3].astype(np.float32) * a
    alpha = np.maximum(base[:, :, 3:4], over[:, :, 3:4])
    return np.concatenate([np.clip(rgb, 0, 255).astype(np.uint8), alpha], axis=2)


def _compose_mob_front(zf: zipfile.ZipFile, kind: str) -> np.ndarray:
    """Assemble crisp front-facing 32x48 RGBA mob cutouts from vanilla entity UV sheets."""
    canvas = Image.new("RGBA", (32, 48), (0, 0, 0, 0))
    if kind == "pig":
        tex = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/entity/pig/pig.png"))).convert("RGBA")
        # Pig head (8x8 at UV 8,8), snout (4x3 at UV 17,17), body (10x8 at 36,16), legs (4x6 at 4,20)
        head = tex.crop((8, 8, 16, 16)).resize((14, 14), Image.Resampling.NEAREST)
        snout = tex.crop((17, 17, 21, 20)).resize((8, 6), Image.Resampling.NEAREST)
        body = tex.crop((36, 16, 46, 24)).resize((18, 14), Image.Resampling.NEAREST)
        leg = tex.crop((4, 20, 8, 26)).resize((6, 10), Image.Resampling.NEAREST)
        canvas.paste(body, (7, 22))
        canvas.paste(leg, (7, 36))
        canvas.paste(leg, (19, 36))
        canvas.paste(head, (9, 10))
        canvas.paste(snout, (12, 17))
    elif kind == "sheep":
        skin = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/entity/sheep/sheep.png"))).convert("RGBA")
        fur = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/entity/sheep/sheep_fur.png"))).convert("RGBA")
        body = fur.crop((36, 16, 44, 22)).resize((20, 16), Image.Resampling.NEAREST)
        hood = fur.crop((8, 8, 16, 16)).resize((14, 14), Image.Resampling.NEAREST)
        face = skin.crop((8, 8, 16, 16)).resize((10, 10), Image.Resampling.NEAREST)
        leg = skin.crop((4, 20, 8, 28)).resize((5, 11), Image.Resampling.NEAREST)
        canvas.paste(body, (6, 20))
        canvas.paste(leg, (8, 35))
        canvas.paste(leg, (19, 35))
        canvas.paste(hood, (9, 9))
        canvas.paste(face, (11, 11))
    elif kind == "creeper":
        tex = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/entity/creeper/creeper.png"))).convert("RGBA")
        head = tex.crop((8, 8, 16, 16)).resize((16, 14), Image.Resampling.NEAREST)
        torso = tex.crop((20, 20, 28, 32)).resize((14, 20), Image.Resampling.NEAREST)
        leg = tex.crop((4, 20, 8, 26)).resize((7, 10), Image.Resampling.NEAREST)
        canvas.paste(leg, (7, 36))
        canvas.paste(leg, (18, 36))
        canvas.paste(torso, (9, 17))
        canvas.paste(head, (8, 3))
    else:  # zombie
        tex = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/entity/zombie/zombie.png"))).convert("RGBA")
        head = tex.crop((8, 8, 16, 16)).resize((14, 12), Image.Resampling.NEAREST)
        torso = tex.crop((20, 20, 28, 32)).resize((14, 16), Image.Resampling.NEAREST)
        arm = tex.crop((44, 20, 48, 32)).resize((5, 16), Image.Resampling.NEAREST)
        leg = tex.crop((4, 20, 8, 32)).resize((6, 17), Image.Resampling.NEAREST)
        canvas.paste(leg, (9, 30))
        canvas.paste(leg, (17, 30))
        canvas.paste(arm, (4, 14))
        canvas.paste(arm, (23, 14))
        canvas.paste(torso, (9, 14))
        canvas.paste(head, (9, 2))
    return np.asarray(canvas, dtype=np.uint8)


def extract_pack(jar_path: str) -> Dict[str, np.ndarray]:
    with zipfile.ZipFile(jar_path) as zf:
        def blk(name: str, tint: Optional[Tuple[int, int, int]] = None) -> np.ndarray:
            arr = _load_png(zf, f"assets/minecraft/textures/block/{name}.png", (16, 16))
            return _tint_rgba(arr, tint) if tint is not None else arr

        grass_tint = (124, 189, 89)
        leaf_tint = (92, 166, 54)
        water_tint = (63, 118, 228)

        dirt = blk("dirt")
        grass_top = blk("grass_block_top", grass_tint)
        grass_side = _composite(blk("grass_block_side"), blk("grass_block_side_overlay", grass_tint))
        oak_planks = blk("oak_planks")
        oak_log = blk("oak_log")
        oak_log_top = blk("oak_log_top")
        leaves = blk("oak_leaves", leaf_tint)
        # Fill transparent leaf texels with deep dark green interior so leaf blocks feel full 3D
        leaf_dark = leaves.copy()
        trans_m = leaf_dark[:, :, 3] < 128
        leaf_dark[trans_m] = [24, 52, 18, 255]
        water = blk("water_still", water_tint)
        water[:, :, 3] = 175
        furnace_top = blk("furnace_top")
        tnt_side = blk("tnt_side")

        # 26 block definitions [0..25], each (top, side, bottom) -> shape (26, 3, 16, 16, 4)
        blocks = np.zeros((26, 3, 16, 16, 4), dtype=np.uint8)
        specs: Dict[int, Tuple[np.ndarray, np.ndarray, np.ndarray]] = {
            1: (grass_top, grass_side, dirt),
            2: (dirt, dirt, dirt),
            3: (blk("stone"),) * 3,
            4: (blk("cobblestone"),) * 3,
            5: (oak_planks, oak_planks, oak_planks),
            6: (oak_log_top, oak_log, oak_log_top),
            7: (leaf_dark, leaf_dark, leaf_dark),
            8: (blk("sand"),) * 3,
            9: (blk("gravel"),) * 3,
            10: (water, water, water),
            11: (blk("glass"),) * 3,
            12: (blk("bricks"),) * 3,
            13: (blk("coal_ore"),) * 3,
            14: (blk("iron_ore"),) * 3,
            15: (blk("gold_ore"),) * 3,
            16: (blk("diamond_ore"),) * 3,
            17: (blk("crafting_table_top"), blk("crafting_table_front"), oak_planks),
            18: (furnace_top, blk("furnace_front"), furnace_top),
            19: (oak_planks, blk("bookshelf"), oak_planks),
            20: (blk("glowstone"),) * 3,
            21: (blk("tnt_top"), tnt_side, blk("tnt_bottom")),
            22: (blk("bedrock"),) * 3,
            23: (blk("obsidian"),) * 3,
            24: (blk("torch"),) * 3,
            25: (blk("poppy"),) * 3,
        }
        for bid, (tp, sd, bt) in specs.items():
            blocks[bid, 0] = tp
            blocks[bid, 1] = sd
            blocks[bid, 2] = bt

        cracks = np.stack([blk(f"destroy_stage_{i}") for i in range(10)], axis=0)

        # Item/Block Hotbar icons (0..29): [0]=air, [1..25]=block side/top icons, [26..29]=tools/food
        items = np.zeros((30, 16, 16, 4), dtype=np.uint8)
        for bid in range(1, 26):
            items[bid] = blocks[bid, 1] if bid not in (1, 17, 19) else blocks[bid, 0 if bid == 1 else 1]
            if bid == 1:
                items[1] = grass_side
        items[26] = _load_png(zf, "assets/minecraft/textures/item/diamond_pickaxe.png", (16, 16))
        items[27] = _load_png(zf, "assets/minecraft/textures/item/diamond_sword.png", (16, 16))
        items[28] = _load_png(zf, "assets/minecraft/textures/item/apple.png", (16, 16))
        items[29] = _load_png(zf, "assets/minecraft/textures/item/bread.png", (16, 16))

        hotbar = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/hotbar.png", (182, 22))
        hotbar_sel = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/hotbar_selection.png", (24, 23))
        crosshair = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/crosshair.png", (15, 15))
        heart_full = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/heart/full.png", (9, 9))
        heart_half = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/heart/half.png", (9, 9))
        heart_bg = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/heart/container.png", (9, 9))
        food_full = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/food_full.png", (9, 9))
        food_half = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/food_half.png", (9, 9))
        food_bg = _load_png(zf, "assets/minecraft/textures/gui/sprites/hud/food_empty.png", (9, 9))
        sun = _load_png(zf, "assets/minecraft/textures/environment/sun.png", (32, 32))
        moon_sheet = Image.open(io.BytesIO(zf.read("assets/minecraft/textures/environment/moon_phases.png"))).convert("RGBA")
        moon = np.asarray(moon_sheet.crop((0, 0, 32, 32)), dtype=np.uint8)

        mobs = np.stack([
            _compose_mob_front(zf, "pig"),
            _compose_mob_front(zf, "sheep"),
            _compose_mob_front(zf, "creeper"),
            _compose_mob_front(zf, "zombie"),
        ], axis=0)

    return {
        "blocks": blocks,
        "cracks": cracks,
        "items": items,
        "hotbar": hotbar,
        "hotbar_sel": hotbar_sel,
        "crosshair": crosshair,
        "heart_full": heart_full,
        "heart_half": heart_half,
        "heart_bg": heart_bg,
        "food_full": food_full,
        "food_half": food_half,
        "food_bg": food_bg,
        "sun": sun,
        "moon": moon,
        "mobs": mobs,
    }


def _decode_ogg_to_wav(src_path: str, dst_path: str, max_secs: float = 4.0, gain: float = 0.85) -> bool:
    if av is None or not os.path.isfile(src_path):
        return False
    try:
        container = av.open(src_path)
        resampler = av.audio.resampler.AudioResampler(format="s16", layout="stereo", rate=TARGET_SR)
        chunks: List[np.ndarray] = []
        max_samples = int(TARGET_SR * max_secs)
        got = 0
        for frame in container.decode(audio=0):
            for rframe in resampler.resample(frame):
                arr = rframe.to_ndarray()
                if arr.ndim == 2 and arr.shape[0] != 2:
                    arr = arr.reshape(-1, 2)
                elif arr.ndim == 2 and arr.shape[0] == 2 and arr.shape[1] != 2:
                    arr = arr.T
                elif arr.ndim == 1:
                    arr = arr.reshape(-1, 2)
                chunks.append(arr.astype(np.int16))
                got += arr.shape[0]
                if got >= max_samples:
                    break
            if got >= max_samples:
                break
        if not chunks:
            return False
        pcm = np.concatenate(chunks, axis=0)[:max_samples]
        peak = float(np.max(np.abs(pcm)))
        if peak > 1.0:
            pcm = np.clip(pcm.astype(np.float32) * min(2.2, (30000.0 * gain) / peak), -32767.0, 32767.0).astype(np.int16)
        with wave.open(dst_path, "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(TARGET_SR)
            wf.writeframes(pcm.tobytes())
        return True
    except Exception:
        return False


def extract_audio(mc_dir: str, idx_path: Optional[str]) -> Dict[str, str]:
    os.makedirs(AUDIO_OUT_DIR, exist_ok=True)
    if not idx_path or not os.path.isfile(idx_path):
        return {}
    objects = json.load(open(idx_path, "r", encoding="utf-8")).get("objects", {})

    def obj_file(cands: Sequence[str]) -> Optional[str]:
        for k in cands:
            info = objects.get(k)
            if info and "hash" in info:
                h = info["hash"]
                p = os.path.join(mc_dir, "assets", "objects", h[:2], h)
                if os.path.isfile(p):
                    return p
        return None

    sound_map: Dict[str, Tuple[Sequence[str], float, float]] = {
        "sfx_1": (("minecraft/sounds/step/grass1.ogg", "minecraft/sounds/step/grass2.ogg"), 0.8, 0.75),
        "sfx_2": (("minecraft/sounds/step/stone1.ogg", "minecraft/sounds/step/stone2.ogg"), 0.8, 0.75),
        "sfx_3": (("minecraft/sounds/step/wood1.ogg", "minecraft/sounds/step/wood2.ogg"), 0.8, 0.75),
        "sfx_4": (("minecraft/sounds/step/sand1.ogg", "minecraft/sounds/step/sand2.ogg"), 0.8, 0.75),
        "sfx_5": (("minecraft/sounds/dig/grass1.ogg", "minecraft/sounds/dig/grass2.ogg"), 1.0, 0.85),
        "sfx_6": (("minecraft/sounds/dig/stone1.ogg", "minecraft/sounds/dig/stone2.ogg"), 1.0, 0.85),
        "sfx_7": (("minecraft/sounds/dig/wood1.ogg", "minecraft/sounds/dig/wood2.ogg"), 1.0, 0.85),
        "sfx_8": (("minecraft/sounds/random/pop.ogg",), 0.7, 0.88),
        "sfx_9": (("minecraft/sounds/random/explode1.ogg", "minecraft/sounds/random/explode2.ogg"), 2.2, 0.90),
        "sfx_10": (("minecraft/sounds/random/eat1.ogg", "minecraft/sounds/random/eat2.ogg"), 0.9, 0.85),
        "sfx_11": (("minecraft/sounds/damage/hit1.ogg", "minecraft/sounds/damage/hit2.ogg", "minecraft/sounds/random/classic_hurt.ogg"), 0.9, 0.88),
        "sfx_12": (("minecraft/sounds/random/click.ogg",), 0.6, 0.80),
        "sfx_13": (("minecraft/sounds/random/splash.ogg", "minecraft/sounds/liquid/splash.ogg"), 1.2, 0.82),
        "mus_1": (("minecraft/sounds/music/game/calm1.ogg",), 45.0, 0.45),
        "mus_2": (("minecraft/sounds/music/game/hal1.ogg",), 45.0, 0.45),
        "mus_3": (("minecraft/sounds/music/game/piano1.ogg",), 45.0, 0.45),
    }
    extracted: Dict[str, str] = {}
    for out_key, (cands, max_s, gain) in sound_map.items():
        src = obj_file(cands)
        dst = os.path.join(AUDIO_OUT_DIR, f"{out_key}.wav")
        if src and _decode_ogg_to_wav(src, dst, max_secs=max_s, gain=gain):
            extracted[out_key] = os.path.basename(dst)
    return extracted


def main() -> int:
    parser = argparse.ArgumentParser(description="Import local Minecraft textures & sounds into UCAT Pack 2")
    parser.add_argument("--dir", help="Explicit .minecraft path")
    args = parser.parse_args()

    mc_dir = find_minecraft_dir(args.dir)
    ver, jar_path = find_best_client_jar(mc_dir)
    idx_path = find_best_asset_index(mc_dir)
    print(f"Found local Minecraft {ver}: {jar_path}")

    os.makedirs(ASSETS_DIR, exist_ok=True)
    pack = extract_pack(jar_path)
    np.savez_compressed(PACK_OUT_PATH, **pack)
    print(f"Saved Minecraft visual pack -> {PACK_OUT_PATH} ({os.path.getsize(PACK_OUT_PATH)} bytes)")

    snds = extract_audio(mc_dir, idx_path)
    print(f"Extracted {len(snds)} audio WAVs -> {AUDIO_OUT_DIR}")

    manifest = {
        "source_version": ver,
        "jar_path": jar_path,
        "blocks": 25,
        "items": 29,
        "mobs": ["Pig", "Sheep", "Creeper", "Zombie"],
        "audio_files": snds,
    }
    with open(MANIFEST_OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
