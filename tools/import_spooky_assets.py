#!/usr/bin/env python3
"""
Local Asset Importer for Spooky's House of Jump Scares -> UCAT Pack 1
---------------------------------------------------------------------
Reads ONLY from the user's locally installed copy of Spooky's House of
Jump Scares (`DATA/` + extracted `SPOOKY.gmk`) and builds:
  - `assets/spooky_pack.npz`   (walls, floors, roofs, RGBA sprites, UI/scares)
  - `assets/spooky_audio/*.wav` (normalized 22050 Hz PCM WAV SFX + ambience)
  - `assets/spooky_manifest.json`

All output artifacts are listed in `.gitignore` so copyrighted game assets
remain local to the user's machine and are never pushed to GitHub.
"""

import argparse
import io
import json
import os
import re
import struct
import wave
import zlib
from typing import Dict, List, Optional, Tuple

import numpy as np
from PIL import Image

try:
    import av
except ImportError:
    av = None


REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(REPO_ROOT, "assets")
AUDIO_OUT_DIR = os.path.join(ASSETS_DIR, "spooky_audio")
PACK_OUT_PATH = os.path.join(ASSETS_DIR, "spooky_pack.npz")
MANIFEST_OUT_PATH = os.path.join(ASSETS_DIR, "spooky_manifest.json")

TARGET_SR = 22050

DEFAULT_GAME_DIRS = [
    r"B:\SteamLibrary\steamapps\common\Spooky's House of Jump Scares",
    r"C:\Program Files (x86)\Steam\steamapps\common\Spooky's House of Jump Scares",
    r"C:\SteamLibrary\steamapps\common\Spooky's House of Jump Scares",
    r"D:\SteamLibrary\steamapps\common\Spooky's House of Jump Scares",
]


def find_game_dir(explicit: Optional[str] = None) -> str:
    if explicit and os.path.isdir(os.path.join(explicit, "DATA")):
        return explicit
    for cand in DEFAULT_GAME_DIRS:
        if os.path.isdir(os.path.join(cand, "DATA")):
            return cand
    raise FileNotFoundError(
        "Could not locate local Spooky's House of Jump Scares folder. Pass --dir <path>."
    )


def find_gmk_path(explicit: Optional[str] = None) -> Optional[str]:
    if explicit and os.path.isfile(explicit):
        return explicit
    cands = [
        os.path.join(os.environ.get("TEMP", ""), "spooky_src", "SPOOKY.gmk"),
        os.path.join(ASSETS_DIR, "spooky_src", "SPOOKY.gmk"),
    ]
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


class _Reader:
    def __init__(self, b: bytes, p: int = 0) -> None:
        self.b = b
        self.p = p

    def u32(self) -> int:
        v = struct.unpack_from("<I", self.b, self.p)[0]
        self.p += 4
        return v

    def i32(self) -> int:
        v = struct.unpack_from("<i", self.b, self.p)[0]
        self.p += 4
        return v

    def f64(self) -> float:
        v = struct.unpack_from("<d", self.b, self.p)[0]
        self.p += 8
        return v

    def s(self) -> bytes:
        n = self.u32()
        v = self.b[self.p:self.p + n]
        self.p += n
        return v

    def str(self) -> str:
        return self.s().decode("latin1", "replace")

    def chunk(self) -> bytes:
        n = self.u32()
        d = self.b[self.p:self.p + n]
        self.p += n
        return zlib.decompress(d)


def load_gmk_tables(gmk_path: str) -> Dict[str, List[bytes]]:
    with open(gmk_path, "rb") as f:
        buf = f.read()
    r = _Reader(buf, 0)
    r.u32()  # magic
    r.u32()  # ver
    r.u32()  # game_id
    r.p += 16  # guid
    r.u32()  # settings ver
    _ = r.chunk()  # settings
    for _ in range(4):  # triggers, constants, extension/unused tables
        r.u32()
        cnt = r.u32()
        for _ in range(cnt):
            r.chunk()
    tables: Dict[str, List[bytes]] = {}
    for name in ("sounds", "sprites", "backgrounds", "paths", "scripts", "fonts", "timelines", "objects", "rooms"):
        _ver = r.u32()
        cnt = r.u32()
        tables[name] = [r.chunk() for _ in range(cnt)]
    return tables


def extract_gmk_sprites(tables: Dict[str, List[bytes]], want_names: List[str]) -> Dict[str, List[Image.Image]]:
    wanted = {w.lower(): w for w in want_names}
    out: Dict[str, List[Image.Image]] = {}
    for d in tables.get("sprites", []):
        sr = _Reader(d)
        if not sr.u32():
            continue
        nm = sr.str()
        key = wanted.get(nm.lower())
        if not key:
            continue
        sr.f64()
        sr.u32()  # ver
        _ox = sr.i32()
        _oy = sr.i32()
        scnt = sr.u32()
        frames: List[Image.Image] = []
        for _ in range(scnt):
            _sver = sr.u32()
            w = sr.u32()
            h = sr.u32()
            raw = sr.s()  # GM8 stores raw BGRA
            if len(raw) == w * h * 4 and w > 0 and h > 0:
                arr = np.frombuffer(raw, dtype=np.uint8).reshape((h, w, 4)).copy()
                # Convert BGRA -> RGBA
                rgba = arr[:, :, [2, 1, 0, 3]]
                frames.append(Image.fromarray(rgba, mode="RGBA"))
        if frames:
            out[key] = frames
    return out


def extract_gmk_sounds(tables: Dict[str, List[bytes]]) -> Dict[str, Tuple[str, bytes]]:
    out: Dict[str, Tuple[str, bytes]] = {}
    for d in tables.get("sounds", []):
        sr = _Reader(d)
        if not sr.u32():
            continue
        nm = sr.str()
        sr.f64()
        sr.u32()  # ver
        _kind = sr.u32()
        ext = sr.str().lower()
        orig = os.path.basename(sr.str())
        has_d = sr.u32()
        if not has_d:
            continue
        raw = sr.s()
        if raw:
            out[nm.lower()] = (ext or os.path.splitext(orig)[1].lower(), raw)
    return out


def load_rgb_tile(path: str, size: int = 128) -> np.ndarray:
    im = Image.open(path).convert("RGB")
    if im.size != (size, size):
        im = im.resize((size, size), Image.Resampling.BILINEAR)
    return np.array(im, dtype=np.uint8)


def load_sheet_frames(path: str, n_frames: int, target_h: int = 128) -> List[np.ndarray]:
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    nf = max(1, n_frames)
    fw = max(1, w // nf)
    frames: List[np.ndarray] = []
    for i in range(nf):
        x0 = i * fw
        x1 = min(w, (i + 1) * fw) if i + 1 < nf else w
        sub = im.crop((x0, 0, x1, h))
        bbox = sub.getbbox()
        if bbox and (bbox[2] - bbox[0]) > 4 and (bbox[3] - bbox[1]) > 4:
            # Preserve vertical bottom-anchor alignment while tightening horizontal Slack
            sub = sub.crop((bbox[0], 0, bbox[2], h))
        sw, sh = sub.size
        nh = target_h
        nw = max(16, int(round(sw * (nh / float(max(1, sh))))))
        sub = sub.resize((nw, nh), Image.Resampling.BILINEAR)
        frames.append(np.array(sub, dtype=np.uint8))
    return frames


def load_rgba_fit(path_or_img, max_w: int, max_h: int, stretch: bool = False) -> np.ndarray:
    if isinstance(path_or_img, Image.Image):
        im = path_or_img.convert("RGBA")
    else:
        im = Image.open(path_or_img).convert("RGBA")
    if stretch:
        im = im.resize((max_w, max_h), Image.Resampling.BILINEAR)
    else:
        w, h = im.size
        scale = min(max_w / float(max(1, w)), max_h / float(max(1, h)))
        nw = max(1, int(round(w * scale)))
        nh = max(1, int(round(h * scale)))
        if (nw, nh) != (w, h):
            im = im.resize((nw, nh), Image.Resampling.BILINEAR)
    return np.array(im, dtype=np.uint8)


def decode_audio_to_stereo_pcm(raw_or_path, sample_rate: int = TARGET_SR, max_sec: Optional[float] = None) -> Optional[np.ndarray]:
    """Decode WAV/MP3 bytes or file path into int16 shape (N, 2) at sample_rate."""
    if av is not None:
        try:
            src = io.BytesIO(raw_or_path) if isinstance(raw_or_path, (bytes, bytearray)) else raw_or_path
            container = av.open(src)
            stream = container.streams.audio[0]
            resampler = av.audio.resampler.AudioResampler(format="s16", layout="stereo", rate=sample_rate)
            chunks: List[np.ndarray] = []
            max_samples = int(max_sec * sample_rate) if max_sec else 0
            total = 0
            for packet in container.demux(stream):
                for frame in packet.decode():
                    out_frames = resampler.resample(frame)
                    if not isinstance(out_frames, list):
                        out_frames = [out_frames]
                    for of in out_frames:
                        if of is None:
                            continue
                        arr = of.to_ndarray()
                        # interleaved s16 packed arrives as (1, samples*2) or (samples, 2)
                        if arr.ndim == 2 and arr.shape[0] == 1:
                            arr = arr.reshape(-1, 2)
                        elif arr.ndim == 2 and arr.shape[0] == 2:
                            arr = arr.T
                        else:
                            arr = arr.reshape(-1, 2)
                        chunks.append(arr.astype(np.int16, copy=False))
                        total += len(arr)
                        if max_samples and total >= max_samples:
                            break
                if max_samples and total >= max_samples:
                    break
            container.close()
            if chunks:
                pcm = np.concatenate(chunks, axis=0)
                if max_samples and len(pcm) > max_samples:
                    pcm = pcm[:max_samples]
                return pcm
        except Exception:
            pass

    # Fallback pure-stdlib wave reader for uncompressed PCM WAVs
    try:
        bio = io.BytesIO(raw_or_path) if isinstance(raw_or_path, (bytes, bytearray)) else open(raw_or_path, "rb")
        with bio:
            with wave.open(bio, "rb") as wf:
                ch = wf.getnchannels()
                sw = wf.getsampwidth()
                sr = wf.getframerate()
                frames = wf.readframes(wf.getnframes())
        if sw != 2:
            return None
        arr = np.frombuffer(frames, dtype=np.int16)
        if ch == 1:
            arr = np.stack([arr, arr], axis=1)
        else:
            arr = arr.reshape(-1, ch)[:, :2]
        if sr != sample_rate and len(arr) > 4:
            new_len = max(1, int(round(len(arr) * (sample_rate / float(sr)))))
            xi = np.linspace(0, len(arr) - 1, new_len, dtype=np.float32)
            idx0 = np.floor(xi).astype(np.int32)
            frac = (xi - idx0)[:, None]
            idx1 = np.minimum(len(arr) - 1, idx0 + 1)
            arr = np.clip(arr[idx0] * (1.0 - frac) + arr[idx1] * frac, -32767, 32767).astype(np.int16)
        if max_sec:
            arr = arr[:int(max_sec * sample_rate)]
        return arr
    except Exception:
        return None


def write_wav(path: str, pcm: np.ndarray, sample_rate: int = TARGET_SR) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(np.ascontiguousarray(pcm, dtype=np.int16).tobytes())


def extract_all(game_dir: str, gmk_path: Optional[str] = None) -> Dict[str, object]:
    data_dir = os.path.join(game_dir, "DATA")
    tex_dir = os.path.join(data_dir, "TEX")
    em_dir = os.path.join(data_dir, "EM", "TEX")
    mat_dir = os.path.join(data_dir, "MAT")
    spr_dir = os.path.join(tex_dir, "sprites")
    menu_dir = os.path.join(tex_dir, "menu")
    rare_dir = os.path.join(tex_dir, "rare")
    snd_dir = os.path.join(data_dir, "SND")
    amb_dir = os.path.join(snd_dir, "AMB")

    os.makedirs(ASSETS_DIR, exist_ok=True)
    os.makedirs(AUDIO_OUT_DIR, exist_ok=True)

    tables: Dict[str, List[bytes]] = {}
    if gmk_path:
        print(f"Loading GMK asset tables from: {gmk_path}")
        tables = load_gmk_tables(gmk_path)

    # ------------------------------------------------------------------
    # 1. Walls (32 x 128 x 128 x 3)
    # ------------------------------------------------------------------
    walls = np.zeros((32, 128, 128, 3), dtype=np.uint8)
    for i in range(11):
        walls[i] = load_rgb_tile(os.path.join(tex_dir, f"WALL_{i + 1:02d}.png"), 128)
    for i in range(5):
        walls[11 + i] = load_rgb_tile(os.path.join(em_dir, f"EM_WALL_{i + 1:02d}.png"), 128)

    door_specs = [
        (16, os.path.join(mat_dir, "DOOR_01.png")),
        (17, os.path.join(mat_dir, "DOOR_02.png")),
        (18, os.path.join(mat_dir, "DOOR_03.png")),
        (19, os.path.join(mat_dir, "DOOR_01B.png")),
        (20, os.path.join(mat_dir, "DOOR_03_alt.png")),
    ]
    for slot, p in door_specs:
        walls[slot] = load_rgb_tile(p, 128)

    for i in range(5):
        p = os.path.join(tex_dir, f"WALL_{i + 1:02d}L0.png")
        im = Image.open(p).convert("RGB")
        # Crop first lighting half (2 frames wide)
        w, h = im.size
        if w >= h * 1.5:
            im = im.crop((0, 0, w // 2, h))
        walls[21 + i] = np.array(im.resize((128, 128), Image.Resampling.BILINEAR), dtype=np.uint8)

    extra_walls = [
        (26, os.path.join(mat_dir, "WOOD_01.png")),
        (27, os.path.join(mat_dir, "METAL_01.png")),
        (28, os.path.join(rare_dir, "WALLPAPER_01.png")),
        (29, os.path.join(rare_dir, "WINDOW_01.png")),
        (30, os.path.join(rare_dir, "ELE_01.png")),
        (31, os.path.join(mat_dir, "ART", "ART_01.png")),
    ]
    for slot, p in extra_walls:
        walls[slot] = load_rgb_tile(p, 128)

    # ------------------------------------------------------------------
    # 2. Floors & Roofs (16 x 128 x 128 x 3 each)
    # ------------------------------------------------------------------
    floors = np.zeros((16, 128, 128, 3), dtype=np.uint8)
    roofs = np.zeros((16, 128, 128, 3), dtype=np.uint8)
    for i in range(11):
        floors[i] = load_rgb_tile(os.path.join(tex_dir, f"FLOOR_{i + 1:02d}.png"), 128)
        roofs[i] = load_rgb_tile(os.path.join(tex_dir, f"ROOF_{i + 1:02d}.png"), 128)
    for i in range(5):
        floors[11 + i] = load_rgb_tile(os.path.join(em_dir, f"EM_FLOOR_{i + 1:02d}.png"), 128)
        roofs[11 + i] = load_rgb_tile(os.path.join(em_dir, f"EM_ROOF_{i + 1:02d}.png"), 128)

    # ------------------------------------------------------------------
    # 3. 3D Billboard Sprites (0..89)
    # ------------------------------------------------------------------
    spr_list: List[np.ndarray] = [np.zeros((16, 16, 4), dtype=np.uint8) for _ in range(90)]

    def put_sheet(base_id: int, count: int, rel_dir: str, fname: str, total_frames: int, h: int = 128) -> None:
        base_dir = os.path.join(data_dir, "3D") if rel_dir == "3D" else (
            os.path.join(tex_dir, rel_dir) if rel_dir else tex_dir
        )
        full = os.path.join(base_dir, fname)
        fr = load_sheet_frames(full, total_frames, h)
        for k in range(count):
            src_i = min(len(fr) - 1, (k * len(fr)) // max(1, count))
            spr_list[base_id + k] = fr[src_i]

    # Spooky (0..3)
    put_sheet(0, 4, "sprites", "spooky_spr.png", 9, 128)
    # Cardboard cutouts SCARE_01..11 (4..14)
    for k in range(11):
        p = os.path.join(tex_dir, f"SCARE_{k + 1:02d}.png")
        spr_list[4 + k] = load_sheet_frames(p, 1, 128)[0]

    # Specimens (actual Steam frame counts!)
    put_sheet(15, 5, "sprites", "MS_01_spr.png", 5, 128)     # 15..19: Spec 2 (Slime)
    put_sheet(20, 6, "sprites", "MS2_01_spr.png", 8, 112)    # 20..25: Spec 3 (Centipede)
    put_sheet(26, 6, "sprites", "MS3_01_spr.png", 6, 136)    # 26..31: Spec 4 (Ringu)
    put_sheet(32, 6, "sprites", "MS4_01_spr.png", 16, 136)   # 32..37: Spec 5 (Bab)
    put_sheet(38, 4, "sprites", "MS5_01_spr.png", 2, 128)    # 38..41: Spec 6 (Puppet Ben)
    put_sheet(42, 4, "sprites", "MS6_01_spr.png", 9, 136)    # 42..45: Spec 7 (Wall of Flesh)
    put_sheet(46, 4, "sprites", "MS7_01_spr.png", 4, 152)    # 46..49: Spec 8 (Deer Lord)
    put_sheet(50, 4, "sprites", "MS8_01_spr.png", 6, 144)    # 50..53: Spec 9 (Taker)
    put_sheet(54, 4, "sprites", "MS9_01_spr.png", 12, 144)   # 54..57: Spec 10 (Parasite)
    put_sheet(58, 4, "sprites", "MS10_01_spr.png", 10, 144)  # 58..61: Spec 11 (Beef / Food Demon)
    put_sheet(62, 4, "sprites", "MS11_01_spr.png", 11, 136)  # 62..65: Spec 12 (Possessor / Killer)
    put_sheet(66, 4, "sprites", "MS12_03_spr.png", 2, 136)   # 66..69: Spec 13 (Siren / Monster)

    # Endless & Special entities (70..73)
    put_sheet(70, 1, "3D", "spooper_tex.png", 6, 128)
    put_sheet(71, 1, "sprites", "FACE_02_spr.png", 1, 136)
    put_sheet(72, 1, "sprites", "taker_spr.png", 8, 136)
    put_sheet(73, 1, "sprites", "MS21_01_spr.png", 14, 136)

    # Props, Posters, Save Station, Tank, Note Pedestal (74..89)
    for k in range(6):
        spr_list[74 + k] = load_sheet_frames(os.path.join(spr_dir, f"POS_{k + 1:02d}_spr.png"), 1, 96)[0]
    spr_list[80] = load_sheet_frames(os.path.join(mat_dir, "SAVE_01.png"), 1, 96)[0]
    spr_list[81] = load_sheet_frames(os.path.join(mat_dir, "DESK_01.png"), 1, 88)[0]
    spr_list[82] = load_sheet_frames(os.path.join(mat_dir, "TANK_01.png"), 1, 128)[0]
    spr_list[83] = load_sheet_frames(os.path.join(mat_dir, "ART", "ART_03.png"), 1, 96)[0]
    spr_list[84] = load_sheet_frames(os.path.join(mat_dir, "RUG.png"), 1, 48)[0]
    spr_list[85] = load_sheet_frames(os.path.join(spr_dir, "LOCK_01_spr.png"), 1, 72)[0]
    spr_list[86] = load_sheet_frames(os.path.join(spr_dir, "EFF_01_spr.png"), 3, 96)[0]

    # ------------------------------------------------------------------
    # 4. Embedded GMK Sprites + Fullscreen / Jump Scare UI Overlays (0..43)
    # ------------------------------------------------------------------
    gmk_sprs = {}
    if tables:
        gmk_sprs = extract_gmk_sprites(
            tables,
            ["hud_01_spr", "hud_02_spr", "hud_03_spr", "hud_04_spr", "Paper_spr", "axe_1_spr", "axe_w_spr"],
        )

    if "Paper_spr" in gmk_sprs:
        spr_list[87] = load_rgba_fit(gmk_sprs["Paper_spr"][0], 96, 96)
    if "axe_w_spr" in gmk_sprs:
        spr_list[88] = load_rgba_fit(gmk_sprs["axe_w_spr"][0], 96, 96)

    ui_list: List[np.ndarray] = [np.zeros((16, 16, 4), dtype=np.uint8) for _ in range(44)]
    ui_list[0] = load_rgba_fit(os.path.join(menu_dir, "menu_tex.png"), 640, 360, stretch=True)
    ui_list[1] = load_rgba_fit(os.path.join(menu_dir, "warning_spr.png"), 560, 320, stretch=False)
    ui_list[2] = load_sheet_frames(os.path.join(menu_dir, "gameover_spr.png"), 6, 80)[0]
    ui_list[3] = load_rgba_fit(os.path.join(menu_dir, "logo_spr.png"), 240, 240, stretch=False)
    ui_list[4] = load_rgba_fit(os.path.join(menu_dir, "menu5_tex.png"), 640, 360, stretch=True)

    # Embedded HUD icons & bars from SPOOKY.gmk
    ui_list[5] = load_rgba_fit(gmk_sprs["hud_01_spr"][0], 42, 60) if "hud_01_spr" in gmk_sprs else spr_list[0]
    ui_list[6] = load_rgba_fit(gmk_sprs["hud_02_spr"][0], 190, 42) if "hud_02_spr" in gmk_sprs else np.full((32, 160, 4), 200, np.uint8)
    ui_list[7] = load_rgba_fit(gmk_sprs["hud_03_spr"][0], 141, 13) if "hud_03_spr" in gmk_sprs else np.full((12, 140, 4), [60, 170, 255, 255], np.uint8)
    ui_list[8] = load_rgba_fit(gmk_sprs["hud_04_spr"][0], 181, 17) if "hud_04_spr" in gmk_sprs else np.full((16, 180, 4), [220, 40, 40, 255], np.uint8)
    ui_list[9] = load_rgba_fit(gmk_sprs["Paper_spr"][0], 300, 330) if "Paper_spr" in gmk_sprs else np.full((320, 280, 4), [240, 228, 196, 255], np.uint8)

    # First-person axe frames (10..15)
    axe_frames = gmk_sprs.get("axe_1_spr", [])
    for k in range(6):
        if k < len(axe_frames):
            ui_list[10 + k] = load_rgba_fit(axe_frames[k], 280, 200)
        elif axe_frames:
            ui_list[10 + k] = load_rgba_fit(axe_frames[-1], 280, 200)

    # Full-screen Jump Scares JS_01..19 -> ui_16..34
    for k in range(19):
        p = os.path.join(em_dir, f"JS_{k + 1:02d}.png")
        ui_list[16 + k] = load_rgba_fit(p, 380, 340, stretch=False)

    # Cutout closeup scares (35..43): SCARE_01..06 + FACE_02..04
    for k in range(6):
        ui_list[35 + k] = load_rgba_fit(os.path.join(tex_dir, f"SCARE_{k + 1:02d}.png"), 380, 340)
    ui_list[41] = load_rgba_fit(os.path.join(spr_dir, "FACE_02_spr.png"), 420, 340)
    ui_list[42] = load_rgba_fit(os.path.join(spr_dir, "FACE_03_spr.png"), 420, 340)
    ui_list[43] = load_rgba_fit(os.path.join(spr_dir, "FACE_04_spr.png"), 420, 340)

    save_dict: Dict[str, np.ndarray] = {
        "walls": walls,
        "floors": floors,
        "roofs": roofs,
    }
    for idx, arr in enumerate(spr_list):
        save_dict[f"spr_{idx}"] = arr
    for idx, arr in enumerate(ui_list):
        save_dict[f"ui_{idx}"] = arr
    np.savez_compressed(PACK_OUT_PATH, **save_dict)

    # ------------------------------------------------------------------
    # 5. Extract Real Audio SFX & Looping Ambience into assets/spooky_audio/
    # ------------------------------------------------------------------
    gmk_snds = extract_gmk_sounds(tables) if tables else {}
    exported_audio: Dict[str, str] = {}

    def save_sound_entry(slot_key: str, data_or_path, max_sec: Optional[float] = None) -> None:
        pcm = decode_audio_to_stereo_pcm(data_or_path, TARGET_SR, max_sec=max_sec)
        if pcm is None or len(pcm) < 64:
            return
        fname = f"{slot_key}.wav"
        write_wav(os.path.join(AUDIO_OUT_DIR, fname), pcm, TARGET_SR)
        exported_audio[slot_key] = fname

    # SFX from GMK embedded table
    sfx_gmk_map = {
        "sfx_1": "door_0_snd",
        "sfx_2": "door_1_snd",
        "sfx_3": "door_2_snd",
        "sfx_4": "door_3_snd",
        "sfx_5": "door_4_snd",
        "sfx_6": "ft_01_snd",
        "sfx_7": "ft_02_snd",
        "sfx_8": "ft_03_snd",
        "sfx_9": "ft_04_snd",
        "sfx_18": "paper1_snd",
        "sfx_19": "paper2_snd",
        "sfx_20": "paper3_snd",
        "sfx_21": "paper4_snd",
        "sfx_22": "spooky_01_snd",
        "sfx_23": "spooky_02_snd",
        "sfx_24": "spooky_03_snd",
        "sfx_25": "axe_01_snd",
        "sfx_26": "swing_01_snd",
        "sfx_27": "axe_02_snd",
        "sfx_28": "swing_02_snd",
        "sfx_29": "axe_hit_01_snd",
        "sfx_30": "axe_hit_02_snd",
        "sfx_31": "gel_wake_snd",
        "sfx_32": "gel_01_snd",
        "sfx_33": "bug_click_snd",
        "sfx_34": "bug_01_snd",
        "sfx_35": "ring_wake_snd",
        "sfx_36": "ring_01_snd",
        "sfx_37": "bab_01_snd",
        "sfx_38": "bab_03_snd",
        "sfx_39": "ben_01_snd",
        "sfx_40": "ben_06_snd",
        "sfx_41": "deer_01_snd",
        "sfx_42": "deer_02_snd",
        "sfx_43": "fd_01_snd",
        "sfx_44": "fd_02_snd",
        "sfx_45": "dl_01_snd",
        "sfx_46": "mad_cat_pop_snd",
        "sfx_47": "amb_eff_01_snd",
        "sfx_48": "amb_eff_02_snd",
        "sfx_49": "amb_eff_03_snd",
        "sfx_50": "amb_eff_04_snd",
        "sfx_51": "lightning_01_snd",
        "sfx_52": "card_01_snd",
        "sfx_53": "menu1_snd",
        "sfx_54": "menu2_snd",
        "sfx_55": "menu3_snd",
        "sfx_56": "gameover_snd",
        "sfx_57": "door_m_snd",
        "sfx_58": "elevator_snd",
    }
    for slot_key, gname in sfx_gmk_map.items():
        if gname in gmk_snds:
            save_sound_entry(slot_key, gmk_snds[gname][1], max_sec=6.0)

    # STAB_01..08 directly from DATA/SND/
    for i in range(8):
        p = os.path.join(snd_dir, f"STAB_{i + 1:02d}.wav")
        if os.path.isfile(p):
            save_sound_entry(f"sfx_{10 + i}", p, max_sec=5.0)

    # Looping music & ambience (cap gracefully at 45s loop for compact RAM footprint)
    if "menu_music" in gmk_snds:
        save_sound_entry("mus_1", gmk_snds["menu_music"][1], max_sec=45.0)
    if "menu_theme" in gmk_snds:
        save_sound_entry("mus_2", gmk_snds["menu_theme"][1], max_sec=45.0)
    for i in range(12):
        p = os.path.join(amb_dir, f"AMB_{i + 1:02d}.mp3")
        if os.path.isfile(p):
            save_sound_entry(f"mus_{3 + i}", p, max_sec=45.0)
    chase_amb_map = {
        "mus_15": ("gmk", "sh_amb_snd"),
        "mus_16": ("file", os.path.join(amb_dir, "RINGU_AMB.mp3")),
        "mus_17": ("gmk", "ben_amb_snd"),
        "mus_18": ("file", os.path.join(amb_dir, "DL_AMB.mp3")),
        "mus_19": ("file", os.path.join(amb_dir, "FD_AMB.mp3")),
        "mus_20": ("file", os.path.join(amb_dir, "SPOOPER_AMB.mp3")),
        "mus_21": ("file", os.path.join(amb_dir, "TIRSIAK_AMB.mp3")),
        "mus_22": ("file", os.path.join(amb_dir, "LISA_AMB.mp3")),
        "mus_23": ("file", os.path.join(amb_dir, "WF_AMB.mp3")),
        "mus_24": ("file", os.path.join(amb_dir, "GAMEOVER_AMB.mp3")),
    }
    for slot_key, (kind, ref) in chase_amb_map.items():
        if kind == "gmk" and ref in gmk_snds:
            save_sound_entry(slot_key, gmk_snds[ref][1], max_sec=45.0)
        elif kind == "file" and os.path.isfile(ref):
            save_sound_entry(slot_key, ref, max_sec=45.0)

    manifest = {
        "source_dir": game_dir,
        "gmk_used": bool(gmk_path),
        "sample_rate": TARGET_SR,
        "walls": int(walls.shape[0]),
        "floors": int(floors.shape[0]),
        "roofs": int(roofs.shape[0]),
        "sprites": len(spr_list),
        "ui_overlays": len(ui_list),
        "audio_files": exported_audio,
    }
    with open(MANIFEST_OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)
    return manifest


def main() -> int:
    ap = argparse.ArgumentParser(description="Import local Spooky's House of Jump Scares assets into UCAT.")
    ap.add_argument("--dir", dest="game_dir", default=None, help="Path to local Spooky's House of Jump Scares install.")
    ap.add_argument("--gmk", dest="gmk_path", default=None, help="Path to extracted SPOOKY.gmk.")
    args = ap.parse_args()

    game_dir = find_game_dir(args.game_dir)
    gmk_path = find_gmk_path(args.gmk_path)
    manifest = extract_all(game_dir, gmk_path)
    pack_mb = os.path.getsize(PACK_OUT_PATH) / (1024.0 * 1024.0)
    aud_mb = sum(
        os.path.getsize(os.path.join(AUDIO_OUT_DIR, fn))
        for fn in os.listdir(AUDIO_OUT_DIR)
        if fn.endswith(".wav")
    ) / (1024.0 * 1024.0)
    print(
        f"Imported local Spooky's assets cleanly!\n"
        f"  Pack : {PACK_OUT_PATH} ({pack_mb:.2f} MB) "
        f"[{manifest['walls']} walls, {manifest['floors']} floors, {manifest['roofs']} roofs, "
        f"{manifest['sprites']} sprites, {manifest['ui_overlays']} UI/scares]\n"
        f"  Audio: {AUDIO_OUT_DIR} ({aud_mb:.2f} MB, {len(manifest['audio_files'])} WAV files @ {TARGET_SR} Hz)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
