#!/usr/bin/env python3
"""
UCAT DOOM (v3 HD 1080p + MIDI Jukebox) - Genuine PC Runtime & Live Telemetry
-----------------------------------------------------------------------------
Executes `examples/doom_ti83ce.ucat` natively on x86-64 Silicon (Zero VM, with fallback) with:
  * Widescreen 640x360 HD PPU -> crisp 1280x720 (720p) or 1920x1080 (1080p F11)
    via ImageTk.PhotoImage fast native paste (~40-50 FPS), plus 160x120 Retro
  * Real-time Windows winmm General MIDI Jukebox driven by UCAT `O(#mus)`
    (Freedoom E1M1, E1M8, E2M1, E1M4, MAP01, MAP09 + original 140 BPM thrash)
  * Concurrent winsound SFX mixer (`O(#pwm)`), Mouse-Look aim, and live logs.
"""

import argparse
import ctypes
import io
import math
import os
import re
import struct
import sys
import threading
import time
import wave
from typing import Dict, List, Optional, Tuple

import numpy as np

try:
    import tkinter as tk
    from tkinter import scrolledtext
except ImportError:
    tk = None
    scrolledtext = None

try:
    from PIL import Image, ImageTk
except ImportError:
    Image = None
    ImageTk = None

try:
    import winsound
except ImportError:
    winsound = None

import ucat_tester as ucat
try:
    import ucat_silicon
except ImportError:
    ucat_silicon = None


DISP_W = ucat.UCAT_DISP_W
DISP_H = ucat.UCAT_DISP_H
CDISP_W = ucat.UCAT_DISP_CW
CDISP_H = ucat.UCAT_DISP_CH
HD_W = 640
HD_H = 360

WEAPON_NAMES = {1: "FIST", 2: "PISTOL", 3: "SHOTGUN", 4: "CHAINGUN"}
SFX_NAMES = {
    1: "PISTOL", 2: "SHOTGUN", 3: "PUNCH/CHAIN", 4: "DEMON_HIT",
    5: "FRAG", 6: "PICKUP", 7: "DOOR", 8: "OUCH", 9: "EXPLOSION", 10: "FANFARE",
}

TRACK_FILES = {
    1: ("1: D_E1M1 (Hangar OST)",         "d_e1m1.mid"),
    2: ("2: D_INTER (Victory OST)",       "d_inter.mid"),
    3: ("3: D_VICTOR (Finale OST)",       "d_victor.mid"),
    4: ("4: D_MAP01 (Running-Evil Slot)", "d_map01.mid"),
    5: ("5: D_E1M8 (Sign-of-Evil Slot)",  "d_e1m8.mid"),
    6: ("6: Gate of Iron (140BPM Thrash)","__builtin_thrash__"),
    7: ("7: D_E2M1 (Demons Metal OST)",   "d_e2m1.mid"),
    8: ("8: D_E1M4 (Kitchen Ace Metal)",  "d_e1m4.mid"),
    9: ("9: D_MAP09 (Sandy's City Slot)", "d_map09.mid"),
}
JUKEBOX_ORDER = [1, 6, 4, 5, 7, 8, 9]


def parse_midi_events(path: str) -> Tuple[List[Tuple[float, int]], float]:
    """Parse a Standard MIDI File into timed (delta_sec, win32_short_msg) tuples."""
    with open(path, "rb") as f:
        data = f.read()
    if len(data) < 14:
        return [], 0.0
    hdr, hlen, _fmt, ntrks, div = struct.unpack(">4sIHHH", data[:14])
    if hdr != b"MThd" or (div & 0x8000):
        return [], 0.0

    pos = 8 + hlen
    raw_events: List[Tuple[int, int, str, int]] = []
    for trk in range(ntrks):
        if pos + 8 > len(data):
            break
        thdr, tlen = struct.unpack(">4sI", data[pos:pos + 8])
        pos += 8
        end = min(len(data), pos + tlen)
        if thdr != b"MTrk":
            pos = end
            continue
        tick = 0
        running = 0
        while pos < end:
            dt = 0
            while pos < end:
                b = data[pos]
                pos += 1
                dt = (dt << 7) | (b & 0x7F)
                if not (b & 0x80):
                    break
            tick += dt
            if pos >= end:
                break
            st = data[pos]
            if st < 0x80:
                st = running
            else:
                pos += 1
                if st < 0xF0:
                    running = st
            if st == 0xFF:
                if pos >= end:
                    break
                mtype = data[pos]
                pos += 1
                mlen = 0
                while pos < end:
                    b = data[pos]
                    pos += 1
                    mlen = (mlen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                mdata = data[pos:pos + mlen]
                pos += mlen
                if mtype == 0x51 and len(mdata) == 3:
                    tempo = (mdata[0] << 16) | (mdata[1] << 8) | mdata[2]
                    raw_events.append((tick, trk, "tempo", tempo))
                elif mtype == 0x2F:
                    break
            elif st in (0xF0, 0xF7):
                slen = 0
                while pos < end:
                    b = data[pos]
                    pos += 1
                    slen = (slen << 7) | (b & 0x7F)
                    if not (b & 0x80):
                        break
                pos += slen
            elif st >= 0x80:
                cmd = st & 0xF0
                if pos >= end:
                    break
                d1 = data[pos]
                pos += 1
                if cmd in (0xC0, 0xD0):
                    d2 = 0
                else:
                    if pos >= end:
                        break
                    d2 = data[pos]
                    pos += 1
                msg = st | (d1 << 8) | (d2 << 16)
                raw_events.append((tick, trk, "msg", msg))
        pos = end

    raw_events.sort(key=lambda x: (x[0], 0 if x[2] == "tempo" else 1, x[1]))
    tempo_us = 500000
    last_tick = 0
    timed: List[Tuple[float, int]] = []
    total_s = 0.0
    for tick, _trk, kind, val in raw_events:
        if tick > last_tick:
            dt_s = ((tick - last_tick) * tempo_us) / (div * 1000000.0)
            total_s += dt_s
            last_tick = tick
        else:
            dt_s = 0.0
        if kind == "tempo":
            tempo_us = max(100000, val)
            if dt_s > 0.0:
                timed.append((dt_s, 0))
        else:
            timed.append((dt_s, val))
    return timed, total_s


def build_thrash_homage_midi() -> Tuple[List[Tuple[float, int]], float]:
    """Generate an original 140 BPM E-Phrygian heavy metal General MIDI riff."""
    step_s = 60.0 / (140.0 * 4.0)  # 16th-note grid (~107 ms)
    # Program changes: ch0 Distortion Guitar(30), ch1 Overdriven(29), ch2 Picked Bass(34)
    setup = [
        (0, 0xC0 | (30 << 8)),
        (0, 0xC1 | (29 << 8)),
        (0, 0xC2 | (34 << 8)),
        (0, 0xB0 | (7 << 8) | (118 << 16)),
        (0, 0xB1 | (7 << 8) | (95 << 16)),
        (0, 0xB2 | (7 << 8) | (115 << 16)),
        (0, 0xB9 | (7 << 8) | (115 << 16)),
    ]
    # Classic E-pedal chromatic metal pattern (step, note_on, duration_steps)
    # Roots: E2=40, F2=41, G2=43, G#2=44, A2=45, Bb2=46, C3=48, D3=50, E3=52
    bar_a = [40, 40, 52, 40, 40, 50, 40, 40, 48, 40, 40, 46, 40, 40, 47, 48]
    bar_b = [40, 40, 52, 40, 40, 50, 40, 40, 48, 40, 40, 46, 45, 43, 41, 40]
    bar_c = [45, 45, 57, 45, 45, 55, 45, 45, 53, 45, 45, 52, 45, 45, 53, 55]
    bar_d = [41, 41, 53, 41, 41, 52, 41, 41, 50, 41, 48, 46, 45, 43, 41, 40]
    riff = bar_a + bar_b + bar_a + bar_b + bar_c + bar_b + bar_d + bar_b  # 128 16th steps

    sched: Dict[int, List[int]] = {0: [m for _, m in setup]}
    for idx, note in enumerate(riff):
        t_on = idx * 2  # 8th-note pace at 280 8ths/min
        t_off = t_on + 1
        vel = 115 if (note != 40) else 98
        sched.setdefault(t_on, []).append(0x90 | (note << 8) | (vel << 16))
        sched.setdefault(t_on, []).append(0x91 | ((note + 7) << 8) | (86 << 16))
        sched.setdefault(t_on, []).append(0x92 | ((note - 12) << 8) | (105 << 16))
        sched.setdefault(t_off, []).append(0x80 | (note << 8))
        sched.setdefault(t_off, []).append(0x81 | ((note + 7) << 8))
        sched.setdefault(t_off, []).append(0x82 | ((note - 12) << 8))

        # Thrash beat drums on Ch 9
        beat = idx % 8
        if beat in (0, 2, 4, 5, 6):
            sched[t_on].append(0x99 | (36 << 8) | (118 << 16))
        if beat in (2, 6):
            sched[t_on].append(0x99 | (38 << 8) | (115 << 16))
        sched[t_on].append(0x99 | ((49 if idx % 32 == 0 else 42) << 8) | (92 << 16))

    total_ticks = len(riff) * 2
    timed: List[Tuple[float, int]] = []
    last_t = 0
    for tick in sorted(sched.keys()):
        dt = (tick - last_t) * step_s * 0.5
        last_t = tick
        for i, msg in enumerate(sched[tick]):
            timed.append((dt if i == 0 else 0.0, msg))
    end_dt = max(0.05, (total_ticks - last_t) * step_s * 0.5)
    timed.append((end_dt, 0))
    return timed, total_ticks * step_s * 0.5


class DoomMidiPlayer:
    """Real-time Windows winmm General MIDI sequencer for UCAT O(#mus)."""

    def __init__(self, music_dir: str, custom_e1m1: Optional[str] = None, enabled: bool = True):
        self.enabled = enabled and (sys.platform == "win32")
        self.muted = not self.enabled
        self.paused = False
        self.current_track_id = 0
        self.tracks: Dict[int, Tuple[str, List[Tuple[float, int]], float]] = {}

        self._winmm = None
        self._handle = None
        self._stop_flag = False
        self._generation = 0
        self._wake_evt = threading.Event()
        self._thread: Optional[threading.Thread] = None

        if not self.enabled:
            return

        for tid, (label, fname) in TRACK_FILES.items():
            if fname == "__builtin_thrash__" and not (tid == 1 and custom_e1m1):
                ev, dur = build_thrash_homage_midi()
                self.tracks[tid] = (label, ev, dur)
                continue
            fpath = custom_e1m1 if (tid == 1 and custom_e1m1) else os.path.join(music_dir, fname)
            if os.path.exists(fpath):
                events, dur = parse_midi_events(fpath)
                if events:
                    self.tracks[tid] = (os.path.basename(fpath) if (tid == 1 and custom_e1m1) else label, events, dur)

        if not self.tracks:
            self.enabled = False
            self.muted = True
            return

        try:
            winmm = ctypes.windll.winmm
            h = ctypes.c_void_p()
            if winmm.midiOutOpen(ctypes.byref(h), ctypes.c_uint(0xFFFFFFFF), 0, 0, 0) == 0:
                self._winmm = winmm
                self._handle = h
                self._thread = threading.Thread(target=self._run_loop, name="UCATDoomMIDI", daemon=True)
                self._thread.start()
            else:
                self.enabled = False
                self.muted = True
        except Exception:
            self.enabled = False
            self.muted = True

    def _reset_synth(self) -> None:
        if self._winmm is not None and self._handle is not None:
            try:
                self._winmm.midiOutReset(self._handle)
            except Exception:
                pass

    def play_track(self, track_id: int) -> Optional[Tuple[str, int, float]]:
        self.current_track_id = track_id
        self._generation += 1
        self._reset_synth()
        self._wake_evt.set()
        if track_id in self.tracks:
            label, events, dur = self.tracks[track_id]
            return label, len(events), dur
        return None

    def set_muted(self, muted: bool) -> None:
        self.muted = muted
        if muted:
            self._reset_synth()
        else:
            self._generation += 1
        self._wake_evt.set()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if paused:
            self._reset_synth()
        self._wake_evt.set()

    def close(self) -> None:
        self._stop_flag = True
        self._generation += 1
        self._wake_evt.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.4)
        self._reset_synth()
        if self._winmm is not None and self._handle is not None:
            try:
                self._winmm.midiOutClose(self._handle)
            except Exception:
                pass
            self._handle = None

    def _run_loop(self) -> None:
        while not self._stop_flag:
            tid = self.current_track_id
            if self.muted or self.paused or tid not in self.tracks:
                self._wake_evt.clear()
                self._wake_evt.wait(timeout=0.1)
                continue

            gen = self._generation
            _label, events, _dur = self.tracks[tid]
            next_t = time.perf_counter()
            for dt_s, msg in events:
                if self._stop_flag or self._generation != gen or self.muted or self.paused:
                    break
                if dt_s > 0.0:
                    next_t += dt_s
                    rem = next_t - time.perf_counter()
                    if rem > 0.001:
                        self._wake_evt.clear()
                        self._wake_evt.wait(timeout=rem)
                        if self._stop_flag or self._generation != gen or self.muted or self.paused:
                            break
                if msg != 0 and self._winmm is not None and self._handle is not None:
                    self._winmm.midiOutShortMsg(self._handle, ctypes.c_uint(msg))
            if self._generation == gen and not (self._stop_flag or self.muted or self.paused):
                self._reset_synth()


def _make_wav_bytes(samples: np.ndarray, sr: int = 22050) -> bytes:
    pcm = np.clip(samples * 32767.0, -32768, 32767).astype(np.int16)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def build_sfx_bank() -> Dict[int, bytes]:
    """Synthesize crisp retro Doom-like PCM sound effects in memory (zero files)."""
    sr = 22050
    rng = np.random.default_rng(1993)

    def tone(dur: float, f0: float, f1: float, noise: float = 0.0, vol: float = 0.45) -> bytes:
        n = int(sr * dur)
        t = np.linspace(0.0, dur, n, endpoint=False)
        freqs = np.linspace(f0, f1, n)
        phase = 2.0 * math.pi * np.cumsum(freqs) / sr
        sig = np.sin(phase) * (1.0 - noise)
        if noise > 0.0:
            sig += rng.uniform(-1.0, 1.0, n) * noise
        env = np.exp(-5.0 * t / max(0.02, dur))
        return _make_wav_bytes(np.tanh(sig * 1.8) * env * vol, sr)

    return {
        1: tone(0.11, 480, 110, noise=0.55, vol=0.45),
        2: tone(0.24, 320, 65,  noise=0.78, vol=0.55),
        3: tone(0.07, 260, 140, noise=0.40, vol=0.35),
        4: tone(0.14, 180, 95,  noise=0.30, vol=0.40),
        5: tone(0.22, 220, 58,  noise=0.35, vol=0.48),
        6: tone(0.14, 520, 980, noise=0.05, vol=0.35),
        7: tone(0.28, 120, 175, noise=0.45, vol=0.32),
        8: tone(0.18, 210, 95,  noise=0.25, vol=0.50),
        9: tone(0.45, 160, 38,  noise=0.88, vol=0.65),
        10: tone(0.40, 330, 660, noise=0.05, vol=0.45),
    }


def build_mono_lut() -> List[bytes]:
    c0, c1 = bytes((10, 20, 14)), bytes((118, 255, 148))
    lut: List[bytes] = []
    for byte_val in range(256):
        row = bytearray()
        for bit in range(8):
            row.extend(c1 if ((byte_val >> bit) & 1) else c0)
        lut.append(bytes(row))
    return lut


class DoomPCSession:
    """Wraps UCAT compilation, Native x64 Silicon (or fallback) execution, telemetry, and MIDI."""

    _PWM_RE = re.compile(r"O\(#pwm\).*?N=([-\d.]+)")
    _MUS_RE = re.compile(r"O\(#mus\).*?N=([-\d.]+)")

    def __init__(
        self,
        ucat_path: str,
        verbose: bool = False,
        enable_audio: bool = True,
        enable_music: bool = True,
        custom_midi: Optional[str] = None,
        hd_mode: bool = True,
        default_track: int = 1,
        use_native: bool = True,
    ):
        self.ucat_path = ucat_path
        self.verbose = verbose
        self.enable_audio = enable_audio and (winsound is not None)
        self.t_start = time.perf_counter()
        self.sfx_bank = build_sfx_bank() if self.enable_audio else {}
        music_dir = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "assets", "freedoom", "musics")
        self.midi = DoomMidiPlayer(music_dir, custom_e1m1=custom_midi, enabled=enable_music)
        self.enable_music = self.midi.enabled
        self.default_track = default_track
        self.current_track = 0

        with open(ucat_path, "r", encoding="utf-8") as f:
            self.source = f.read()

        self.prog = ucat.compile_ucat(self.source)
        self.native_active = bool(
            use_native and ucat_silicon is not None and ucat_silicon.is_native_silicon_supported()
        )
        if self.native_active:
            self.vm = ucat_silicon.NativeSiliconRunner(self.prog, hd_mode=hd_mode, no_sleep=True)
        else:
            self.vm = ucat.UcatVM(self.prog, hd_mode=hd_mode)
            self.vm.now_ms_fn = lambda: int((time.perf_counter() - self.t_start) * 1000.0)
            self.vm.sleep_ms_fn = lambda _ms: None

        self.v_base = self._find_array_base("v")
        self.log_cursor = 0
        self.sys_cursor = 0
        self.last_state = None
        self.paused = False
        self.last_sfx_ms = 0.0
        self.last_msg_banner = "UCAT DOOM READY"

    def close(self) -> None:
        self.midi.close()
        if hasattr(self.vm, "close"):
            self.vm.close()

    def _find_array_base(self, name: str) -> int:
        for a in self.prog.arrays:
            if a.name == name:
                return a.base
        return 0

    def compile_summary(self) -> str:
        base_dir = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        try:
            rel = os.path.relpath(self.ucat_path, base_dir)
        except ValueError:
            rel = self.ucat_path
        res_mode = "640x360 HD (1080p-ready)" if self.vm.hd_mode else "160x120 Retro"
        eng = (
            f"Native x64 Silicon (0 VM, {getattr(self.vm, 'native_code_bytes', 0)}B)"
            if getattr(self.vm, "is_native", False)
            else "UCAT Bytecode Fallback"
        )
        return (
            f"Compiled {rel} | bytecode={len(self.prog.code)}B, "
            f"labels={len(self.prog.labels)}, strings={len(self.prog.string_bytes)}B | "
            f"PPU={res_mode} | Engine={eng}"
        )

    def read_telemetry(self) -> Dict[str, float]:
        pool = self.vm.ary_pool
        vb = self.v_base
        if vb + 20 >= len(pool):
            return {"px": 0, "py": 0, "pa": 0, "hp": 0, "ar": 0, "wp": 2, "am": 0, "kl": 0, "bk": 0, "rd": 0, "gm": 0}
        wp = int(pool[vb + 5])
        am = pool[vb + 9] if wp == 3 else (pool[vb + 8] if wp in (2, 4) else 0.0)
        return {
            "px": pool[vb + 0],
            "py": pool[vb + 1],
            "pa": pool[vb + 2],
            "hp": pool[vb + 3],
            "ar": pool[vb + 4],
            "wp": float(wp),
            "am": am,
            "kl": pool[vb + 10],
            "bk": pool[vb + 11],
            "rd": pool[vb + 17],
            "gm": pool[vb + 19],
        }

    def step_frame(self) -> str:
        return self.vm.run(250000, yield_on_frame=True)

    def select_music_track(self, tid: int) -> str:
        self.current_track = tid
        info = self.midi.play_track(tid)
        if info:
            lbl, n_ev, dur_s = info
            return f"{lbl} ({n_ev} events, {dur_s:.0f}s)"
        return TRACK_FILES.get(tid, (f"TRACK_{tid}", ""))[0]

    def _play_sfx(self, sfx_id: int) -> None:
        if not self.enable_audio or sfx_id not in self.sfx_bank:
            return
        now = time.perf_counter()
        if (now - self.last_sfx_ms) < 0.035:
            return
        self.last_sfx_ms = now
        try:
            winsound.PlaySound(self.sfx_bank[sfx_id], winsound.SND_MEMORY | winsound.SND_ASYNC)
        except Exception:
            pass

    def drain_events(self) -> List[tuple]:
        events: List[tuple] = []
        ts = time.perf_counter() - self.t_start
        frm = self.vm.frames

        while self.log_cursor < len(self.vm.logs):
            msg = self.vm.logs[self.log_cursor]
            self.log_cursor += 1
            self.last_msg_banner = msg
            tag = "SCREEN"
            upper = msg.upper()
            if "FRAGGED" in upper or "COMPLETE" in upper or "CHAINGUN" in upper or "KEYCARD" in upper or "KABOOM" in upper:
                tag = "GOLD"
            elif "DIED" in upper or "SCORCHED" in upper or "CLAWED" in upper or "BURNS" in upper or "SHOT YOU" in upper:
                tag = "ALERT"
            events.append((tag, f"[{ts:6.2f}s | F{frm:04d}] #screen: {msg}"))

        while self.sys_cursor < len(self.vm.syscalls):
            sc = self.vm.syscalls[self.sys_cursor]
            self.sys_cursor += 1
            m = self._PWM_RE.search(sc)
            if m:
                sfx_id = int(float(m.group(1)))
                self._play_sfx(sfx_id)
                if self.verbose:
                    sname = SFX_NAMES.get(sfx_id, f"SFX_{sfx_id}")
                    events.append(("SYS", f"[{ts:6.2f}s | F{frm:04d}] AUDIO O(#pwm): {sname}"))
            else:
                mm = self._MUS_RE.search(sc)
                if mm:
                    trk_id = int(float(mm.group(1)))
                    if trk_id == 1 and self.default_track != 1:
                        trk_id = self.default_track
                    desc = self.select_music_track(trk_id)
                    events.append(("SYS", f"[{ts:6.2f}s | F{frm:04d}] MUSIC O(#mus): {desc}"))
                elif self.verbose or "wlan" in sc:
                    events.append(("SYS", f"[{ts:6.2f}s | F{frm:04d}] HAL: {sc}"))

        st = self.read_telemetry()
        if st["gm"] != self.last_state:
            self.last_state = st["gm"]
            if st["gm"] == 1:
                events.append(("GOLD", f"[{ts:6.2f}s | F{frm:04d}] STATE -> E1M1 VICTORY!"))
            elif st["gm"] == 2:
                events.append(("ALERT", f"[{ts:6.2f}s | F{frm:04d}] STATE -> PLAYER DEAD"))

        if self.verbose and frm > 0 and frm % 90 == 0:
            deg = math.degrees(st["pa"]) % 360.0
            wname = WEAPON_NAMES.get(int(st["wp"]), "GUN")
            events.append((
                "INFO",
                f"[{ts:6.2f}s | F{frm:04d}] TELEM pos=({st['px']:.2f},{st['py']:.2f}) "
                f"yaw={deg:.0f}deg hp={st['hp']:.0f} ar={st['ar']:.0f} {wname}:{st['am']:.0f} kl={st['kl']:.0f}",
            ))

        return events


class DoomPCApp:
    """Standalone UCAT v3 HD/1080p Doom window + live log console & Jukebox."""

    def __init__(self, root: "tk.Tk", session: DoomPCSession, fps_target: int = 35, start_1080p: bool = False):
        self.root = root
        self.session = session
        self.frame_interval_ms = max(10, int(1000 / max(1, fps_target)))

        eng_title = "Native x64 Silicon" if getattr(session.vm, "is_native", False) else "PC Runtime"
        self.root.title(f"UCAT DOOM E1M1 ({eng_title}) — HD 1080p & Classic MIDI Jukebox")
        self.root.configure(bg="#0d1117")
        self.root.resizable(False, False)

        self.mono_lut = build_mono_lut()
        self.fb_photo: Optional["tk.PhotoImage"] = None
        self.zoomed_photo: Optional["tk.PhotoImage"] = None
        self._pil_photo = None
        self._pil_size = (0, 0)

        self.down_keys = set()
        self.last_fps_t = time.perf_counter()
        self.fps_frames = 0
        self.current_fps = 0.0
        self.after_id = None
        self.mouse_aim = False
        self.is_1080p = bool(start_1080p)

        self._build_ui()
        self._bind_keys()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        if self.is_1080p:
            self.set_1080p_fullscreen(True)

        self._append_log("BOOT", self.session.compile_summary())
        self._append_log("INFO", "Controls: Move=WASD/Up/Down | Turn=Arrows/Q/E/J/L or Click View | Fire=Space/Ctrl/LMB | 1-4=Guns | N=Next Track | F11=1080p")

        self.after_id = self.root.after(10, self._tick)

    def _windowed_canvas_dims(self) -> Tuple[int, int]:
        if self.session.vm.hd_mode:
            # 1280x720 crisp 2x windowed HD cleanly fits 1080p desktop alongside logs
            return 1280, 720
        return CDISP_W * 4, CDISP_H * 4

    def _build_ui(self) -> None:
        self.top_bar = tk.Frame(self.root, bg="#161b22", padx=10, pady=4)
        self.top_bar.pack(fill=tk.X)

        tk.Label(
            self.top_bar, text="UCAT DOOM E1M1", fg="#f85149", bg="#161b22",
            font=("Consolas", 11, "bold"),
        ).pack(side=tk.LEFT, padx=(0, 12))

        self.hud_var = tk.StringVar(value="HP: 100  ARM: 0  |  PISTOL: 50  |  KILLS: 0  |  MAP: OFF")
        tk.Label(
            self.top_bar, textvariable=self.hud_var, fg="#3fb950", bg="#161b22",
            font=("Consolas", 10, "bold"),
        ).pack(side=tk.LEFT, fill=tk.X, expand=True)

        self.fps_var = tk.StringVar(value="0.0 FPS")
        tk.Label(
            self.top_bar, textvariable=self.fps_var, fg="#8b949e", bg="#161b22",
            font=("Consolas", 10),
        ).pack(side=tk.RIGHT, padx=(8, 0))

        self.ctrl_bar = tk.Frame(self.root, bg="#0d1117", padx=10, pady=3)
        self.ctrl_bar.pack(fill=tk.X)

        self.pause_btn = tk.Button(
            self.ctrl_bar, text="Pause (P)", command=self.toggle_pause, takefocus=0,
            bg="#21262d", fg="#c9d1d9", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.pause_btn.pack(side=tk.LEFT, padx=(0, 5))

        tk.Button(
            self.ctrl_bar, text="Automap (M)", command=self.trigger_radar, takefocus=0,
            bg="#21262d", fg="#79c0ff", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        ).pack(side=tk.LEFT, padx=(0, 5))

        tk.Button(
            self.ctrl_bar, text="Restart (R)", command=self.trigger_restart, takefocus=0,
            bg="#21262d", fg="#ffa657", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        ).pack(side=tk.LEFT, padx=(0, 5))

        self.mute_btn = tk.Button(
            self.ctrl_bar, text="SFX: ON (V)" if self.session.enable_audio else "SFX: OFF (V)",
            command=self.toggle_audio, takefocus=0,
            bg="#21262d", fg="#d2a8ff", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.mute_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.mus_btn = tk.Button(
            self.ctrl_bar, text="OST: ON (B)" if self.session.enable_music else "OST: OFF (B)",
            command=self.toggle_music, takefocus=0,
            bg="#21262d", fg="#79c0ff", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.mus_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.track_btn = tk.Button(
            self.ctrl_bar, text="Next Track (N)", command=self.next_track, takefocus=0,
            bg="#21262d", fg="#f2cc60", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.track_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.hd_btn = tk.Button(
            self.ctrl_bar, text="1080p Full (F11)", command=lambda: self.set_1080p_fullscreen(not self.is_1080p), takefocus=0,
            bg="#21262d", fg="#58a6ff", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.hd_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.res_btn = tk.Button(
            self.ctrl_bar, text="Res: HD" if self.session.vm.hd_mode else "Res: Retro",
            command=self.toggle_hd_render, takefocus=0,
            bg="#21262d", fg="#c9d1d9", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.res_btn.pack(side=tk.LEFT, padx=(0, 5))

        self.mouse_btn = tk.Button(
            self.ctrl_bar, text="Mouse: FREE", command=lambda: self.set_mouse_aim(not self.mouse_aim), takefocus=0,
            bg="#21262d", fg="#7ee787", relief=tk.FLAT, padx=7, font=("Consolas", 9),
        )
        self.mouse_btn.pack(side=tk.LEFT, padx=(0, 8))

        self.pos_var = tk.StringVar(value="POS (2.50, 3.50)")
        tk.Label(self.ctrl_bar, textvariable=self.pos_var, bg="#0d1117", fg="#8b949e", font=("Consolas", 9)).pack(side=tk.RIGHT)

        cw, ch = self._windowed_canvas_dims()
        self.lcd_frame = tk.Frame(self.root, bg="#000000", padx=0, pady=0)
        self.lcd_frame.pack()
        self.canvas = tk.Canvas(
            self.lcd_frame, width=cw, height=ch,
            bg="#000000", highlightthickness=0,
        )
        self.canvas.pack()
        self.canvas_img_id = None
        self.fs_overlay_id = self.canvas.create_text(
            14, 12, anchor=tk.NW, text="", fill="#f2cc60", font=("Consolas", 11, "bold"),
        )

        self.log_panel = tk.Frame(self.root, bg="#0d1117")
        self.log_panel.pack(fill=tk.BOTH)
        log_hdr = tk.Frame(self.log_panel, bg="#161b22", padx=10, pady=2)
        log_hdr.pack(fill=tk.X, pady=(2, 0))
        self.track_var = tk.StringVar(value="LIVE UCAT LOGS (#screen / O(#mus) OST / O(#pwm) SFX)")
        tk.Label(
            log_hdr, textvariable=self.track_var,
            bg="#161b22", fg="#8b949e", font=("Consolas", 9, "bold"),
        ).pack(side=tk.LEFT)

        self.log_box = scrolledtext.ScrolledText(
            self.log_panel, height=7, width=120, bg="#010409", fg="#c9d1d9",
            font=("Consolas", 9), relief=tk.FLAT, padx=8, pady=4, state=tk.DISABLED, takefocus=0,
        )
        self.log_box.pack(fill=tk.BOTH, padx=8, pady=(0, 6))
        self.log_box.tag_config("BOOT", foreground="#58a6ff")
        self.log_box.tag_config("SCREEN", foreground="#7ee787")
        self.log_box.tag_config("SYS", foreground="#d2a8ff")
        self.log_box.tag_config("GOLD", foreground="#f2cc60")
        self.log_box.tag_config("ALERT", foreground="#ff7b72")
        self.log_box.tag_config("INFO", foreground="#8b949e")

    def set_1080p_fullscreen(self, enabled: bool) -> None:
        self.is_1080p = bool(enabled)
        if self.is_1080p:
            if not self.session.vm.hd_mode:
                self.session.vm.set_hd_mode(True)
                self.res_btn.config(text="Res: HD")
            self.top_bar.pack_forget()
            self.ctrl_bar.pack_forget()
            self.log_panel.pack_forget()
            self.canvas.configure(width=1920, height=1080)
            self.root.attributes("-fullscreen", True)
            self.hd_btn.config(text="Windowed (F11)")
        else:
            self.root.attributes("-fullscreen", False)
            self.lcd_frame.pack_forget()
            self.top_bar.pack(fill=tk.X)
            self.ctrl_bar.pack(fill=tk.X)
            cw, ch = self._windowed_canvas_dims()
            self.canvas.configure(width=cw, height=ch)
            self.lcd_frame.pack()
            self.log_panel.pack(fill=tk.BOTH)
            self.canvas.itemconfigure(self.fs_overlay_id, text="")
            self.hd_btn.config(text="1080p Full (F11)")
        self._render_fb()
        self.root.focus_set()

    def toggle_hd_render(self) -> None:
        new_hd = not self.session.vm.hd_mode
        self.session.vm.set_hd_mode(new_hd)
        self.res_btn.config(text="Res: HD" if new_hd else "Res: Retro")
        if not self.is_1080p:
            cw, ch = self._windowed_canvas_dims()
            self.canvas.configure(width=cw, height=ch)
        res = self.session.step_frame()
        if res == "FRAME":
            self._render_fb()
        self._append_log("INFO", f"Display Resolution -> {'640x360 HD (1080p)' if new_hd else '160x120 Classic'}")
        self.root.focus_set()

    def next_track(self) -> None:
        if not self.session.midi.enabled:
            return
        cur = self.session.current_track
        avail = [t for t in JUKEBOX_ORDER if t in self.session.midi.tracks]
        if not avail:
            return
        idx = (avail.index(cur) + 1) % len(avail) if cur in avail else 0
        nxt = avail[idx]
        desc = self.session.select_music_track(nxt)
        self._append_log("SYS", f"[Jukebox O(#mus)] Switched to -> {desc}")
        self.root.focus_set()

    def _map_keysym(self, keysym: str) -> Optional[int]:
        ks = keysym.lower()
        keymap = {
            "up": ucat.KEYS["up"],
            "down": ucat.KEYS["down"],
            "left": ucat.KEYS["left"],
            "right": ucat.KEYS["right"],
            "q": ucat.KEYS["left"],
            "e": ucat.KEYS["right"],
            "j": ucat.KEYS["left"],
            "l": ucat.KEYS["right"],
            "w": ord("W"),
            "s": ord("S"),
            "a": ord("A"),
            "d": ord("D"),
            "1": ord("1"),
            "2": ord("2"),
            "3": ord("3"),
            "4": ord("4"),
            "space": ucat.KEYS["space"],
            "return": ucat.KEYS["enter"],
            "shift_l": ucat.KEYS["2nd"],
            "control_l": ucat.KEYS["2nd"],
            "backspace": ucat.KEYS["clear"],
            "r": ucat.KEYS["clear"],
        }
        return keymap.get(ks)

    def _bind_keys(self) -> None:
        self.root.bind_all("<KeyPress>", self._on_key_press)
        self.root.bind_all("<KeyRelease>", self._on_key_release)
        self.root.bind("<FocusOut>", self._on_focus_out)
        self.canvas.bind("<ButtonPress-1>", self._on_canvas_lmb_down)
        self.canvas.bind("<ButtonRelease-1>", self._on_canvas_lmb_up)
        self.canvas.bind("<ButtonPress-3>", lambda _e: self.set_mouse_aim(False))
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.root.focus_set()

    def set_mouse_aim(self, enabled: bool) -> None:
        self.mouse_aim = bool(enabled)
        if self.mouse_aim:
            self.canvas.config(cursor="none")
            self.mouse_btn.config(text="Mouse: LOCK (Esc)", fg="#f2cc60")
            cx = max(1, self.canvas.winfo_width() // 2)
            cy = max(1, self.canvas.winfo_height() // 2)
            self.canvas.event_generate("<Motion>", warp=True, x=cx, y=cy)
        else:
            self.canvas.config(cursor="")
            self.mouse_btn.config(text="Mouse: FREE", fg="#7ee787")
            self.session.vm.keys[ucat.KEYS["space"]] = False
        self.root.focus_set()

    def _on_canvas_lmb_down(self, _event) -> None:
        self.root.focus_set()
        if not self.mouse_aim:
            self.set_mouse_aim(True)
            return
        sp = ucat.KEYS["space"]
        self.session.vm.keys[sp] = True
        self.session.vm.latched_keys[sp] = True

    def _on_canvas_lmb_up(self, _event) -> None:
        self.session.vm.keys[ucat.KEYS["space"]] = False

    def _on_mouse_move(self, event) -> None:
        if not self.mouse_aim or self.session.paused:
            return
        cx = max(1, self.canvas.winfo_width() // 2)
        cy = max(1, self.canvas.winfo_height() // 2)
        dx = event.x - cx
        if dx == 0 and event.y == cy:
            return
        if dx != 0:
            vb = self.session.v_base
            self.session.vm.ary_pool[vb + 2] = float(self.session.vm.ary_pool[vb + 2] + dx * 0.005)
        self.canvas.event_generate("<Motion>", warp=True, x=cx, y=cy)

    def _on_key_press(self, event) -> None:
        ks = event.keysym.lower()
        if ks == "escape":
            if self.mouse_aim:
                self.set_mouse_aim(False)
            elif self.is_1080p:
                self.set_1080p_fullscreen(False)
            return
        if ks == "f11" and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.set_1080p_fullscreen(not self.is_1080p)
            return
        if ks in ("m", "tab") and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.trigger_radar()
            return
        if ks == "n" and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.next_track()
            return
        if ks == "p" and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.toggle_pause()
            return
        if ks == "v" and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.toggle_audio()
            return
        if ks == "b" and ks not in self.down_keys:
            self.down_keys.add(ks)
            self.toggle_music()
            return
        self.down_keys.add(ks)
        code = self._map_keysym(ks)
        if code is not None:
            self.session.vm.keys[code] = True
            self.session.vm.latched_keys[code] = True

    def _on_key_release(self, event) -> None:
        ks = event.keysym.lower()
        self.down_keys.discard(ks)
        code = self._map_keysym(ks)
        if code is not None:
            self.session.vm.keys[code] = False

    def _on_focus_out(self, _event) -> None:
        if self.mouse_aim:
            self.set_mouse_aim(False)
        self.down_keys.clear()
        for i in range(len(self.session.vm.keys)):
            self.session.vm.keys[i] = False

    def trigger_radar(self) -> None:
        self.session.vm.trigger_irq(0)
        self.root.focus_set()

    def trigger_restart(self) -> None:
        k = ucat.KEYS["clear"]
        self.session.vm.keys[k] = True
        self.session.vm.latched_keys[k] = True
        self.root.after(80, lambda: self.session.vm.keys.__setitem__(k, False))
        self.root.focus_set()

    def toggle_pause(self) -> None:
        self.session.paused = not self.session.paused
        self.session.midi.set_paused(self.session.paused)
        if self.session.paused and self.mouse_aim:
            self.set_mouse_aim(False)
        self.pause_btn.config(text="Resume (P)" if self.session.paused else "Pause (P)")
        self._append_log("INFO", "Simulation PAUSED" if self.session.paused else "Simulation RESUMED")
        self.root.focus_set()

    def toggle_audio(self) -> None:
        if winsound is None:
            return
        if not self.session.sfx_bank:
            self.session.sfx_bank = build_sfx_bank()
        self.session.enable_audio = not self.session.enable_audio
        self.mute_btn.config(text="SFX: ON (V)" if self.session.enable_audio else "SFX: OFF (V)")
        self.root.focus_set()

    def toggle_music(self) -> None:
        if not self.session.midi.enabled:
            return
        self.session.enable_music = not self.session.enable_music
        self.session.midi.set_muted(not self.session.enable_music)
        self.mus_btn.config(text="OST: ON (B)" if self.session.enable_music else "OST: OFF (B)")
        self.root.focus_set()

    def _append_log(self, tag: str, line: str) -> None:
        print(line, flush=True)
        self.log_box.config(state=tk.NORMAL)
        self.log_box.insert(tk.END, line + "\n", tag)
        line_count = int(self.log_box.index("end-1c").split(".")[0])
        if line_count > 400:
            self.log_box.delete("1.0", "100.0")
        self.log_box.see(tk.END)
        self.log_box.config(state=tk.DISABLED)

    def _render_fb(self) -> None:
        vm = self.session.vm
        target_w, target_h = (1920, 1080) if self.is_1080p else self._windowed_canvas_dims()
        if vm.color_mode and vm.display_cfb is not None:
            rgb_arr = vm._pack.PLAYPAL_RGB[vm.display_cfb]
            if Image is not None and ImageTk is not None:
                im = Image.fromarray(rgb_arr).resize((target_w, target_h), Image.Resampling.NEAREST)
                if self._pil_photo is None or self._pil_size != (target_w, target_h):
                    self._pil_photo = ImageTk.PhotoImage(im)
                    self._pil_size = (target_w, target_h)
                    if self.canvas_img_id is None:
                        self.canvas_img_id = self.canvas.create_image(0, 0, anchor=tk.NW, image=self._pil_photo)
                    else:
                        self.canvas.itemconfigure(self.canvas_img_id, image=self._pil_photo)
                else:
                    self._pil_photo.paste(im)
                self.canvas.tag_raise(self.fs_overlay_id)
                return
            sh, sw = vm.display_cfb.shape
            ppm = f"P6\n{sw} {sh}\n255\n".encode("ascii") + rgb_arr.tobytes()
            img = tk.PhotoImage(data=ppm)
            zoomed = img.zoom(max(1, target_w // sw))
        else:
            ppm = b"P6\n128 64\n255\n" + b"".join(self.mono_lut[b] for b in vm.display_fb)
            img = tk.PhotoImage(data=ppm)
            zoomed = img.zoom(5)
        self.fb_photo = img
        self.zoomed_photo = zoomed
        if self.canvas_img_id is None:
            self.canvas_img_id = self.canvas.create_image(0, 0, anchor=tk.NW, image=zoomed)
        else:
            self.canvas.itemconfigure(self.canvas_img_id, image=zoomed)
        self.canvas.tag_raise(self.fs_overlay_id)

    def on_close(self) -> None:
        self.session.close()
        if self.after_id is not None:
            try:
                self.root.after_cancel(self.after_id)
            except Exception:
                pass
            self.after_id = None
        self.root.destroy()

    def _tick(self) -> None:
        t0 = time.perf_counter()
        if not self.session.paused:
            res = self.session.step_frame()
            if res == "FRAME":
                self._render_fb()
                self.fps_frames += 1
            elif res not in ("OK", "WAIT", "STEP_LIMIT"):
                self._append_log("ALERT", f"Runtime Stopped: {res} ({self.session.vm.last_err})")
                self.session.paused = True

            for tag, line in self.session.drain_events():
                self._append_log(tag, line)

            st = self.session.read_telemetry()
            wname = WEAPON_NAMES.get(int(st["wp"]), "GUN")
            map_txt = "ON" if st["rd"] > 0.5 else "OFF"
            key_txt = " [BLUE KEY]" if st["bk"] > 0.5 else ""
            state_txt = " | VICTORY!" if st["gm"] == 1 else (" | DEAD!" if st["gm"] == 2 else "")
            self.hud_var.set(
                f"HP: {st['hp']:.0f}  ARM: {st['ar']:.0f}  |  {wname}: {st['am']:.0f}  |  KILLS: {st['kl']:.0f}  |  MAP: {map_txt}{key_txt}{state_txt}"
            )
            deg = math.degrees(st["pa"]) % 360.0
            self.pos_var.set(f"POS ({st['px']:.2f}, {st['py']:.2f}) {deg:.0f}deg")
            tname = TRACK_FILES.get(self.session.current_track, ("D_E1M1", ""))[0]
            self.track_var.set(f"OST: {tname}  |  N=Next Track  B=Mute  F11=1080p Fullscreen")

            if self.is_1080p:
                self.canvas.itemconfigure(
                    self.fs_overlay_id,
                    text=f"1080p | {self.current_fps:.0f} FPS | {tname} | {self.session.last_msg_banner}  [F11=Windowed]",
                )

            now = time.perf_counter()
            if now - self.last_fps_t >= 0.5:
                self.current_fps = self.fps_frames / (now - self.last_fps_t)
                self.fps_var.set(f"{self.current_fps:.1f} FPS")
                self.fps_frames = 0
                self.last_fps_t = now

        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        delay = max(2, self.frame_interval_ms - elapsed_ms)
        self.after_id = self.root.after(delay, self._tick)


def run_headless(session: DoomPCSession, frames: int) -> int:
    print(f"[BOOT] {session.compile_summary()}", flush=True)
    try:
        for i in range(frames):
            session.vm.keys[ord("3")] = (i == 1)
            session.vm.keys[ucat.KEYS["space"]] = i in (3, 19)
            if i == 19:
                session.vm.trigger_irq(0)
            if i >= 22:
                session.vm.keys[ord("W")] = True
            res = session.step_frame()
            if res != "FRAME":
                print(f"[ERR] Frame {i}: {res} {session.vm.last_err}", flush=True)
                return 1
            for _tag, line in session.drain_events():
                print(line, flush=True)
        st = session.read_telemetry()
        mode_tag = "640x360-HD" if session.vm.hd_mode else "160x120"
        eng_tag = "Native-x64" if getattr(session.vm, "is_native", False) else "Bytecode-Fallback"
        print(
            f"[DONE] Headless {frames} frames ({mode_tag}, {eng_tag}) OK | pos=({st['px']:.2f},{st['py']:.2f}) "
            f"hp={st['hp']:.0f} ar={st['ar']:.0f} wp={int(st['wp'])} am={st['am']:.0f} kills={st['kl']:.0f}",
            flush=True,
        )
        return 0
    finally:
        session.close()


def main() -> int:
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    default_doom = os.path.join(here, "examples", "doom_ti83ce.ucat")

    parser = argparse.ArgumentParser(description="UCAT DOOM v3 - Native x64 Runtime, Classic MIDI Jukebox & Live Logs")
    parser.add_argument("file", nargs="?", default=default_doom, help="Path to .ucat program")
    parser.add_argument("--fps", type=int, default=40, help="Target frame rate (default: 40)")
    parser.add_argument("--retro", action="store_true", help="Use classic 160x120 render mode instead of 640x360 HD")
    parser.add_argument("--1080p", dest="fs_1080p", action="store_true", help="Launch directly in 1920x1080 borderless fullscreen HD")
    parser.add_argument("--vm", action="store_true", help="Use bytecode fallback instead of Zero-VM Native x64 Silicon")
    parser.add_argument("--track", type=int, default=1, help="Initial OST track ID (1=D_E1M1, 4=D_MAP01, 5=D_E1M8, 6=Gate Thrash, 7=D_E2M1, 8=D_E1M4, 9=D_MAP09)")
    parser.add_argument("--verbose", action="store_true", help="Stream telemetry and O(#pwm) SFX logs")
    parser.add_argument("--no-audio", action="store_true", help="Disable winsound SFX playback")
    parser.add_argument("--no-music", action="store_true", help="Disable O(#mus) MIDI soundtrack")
    parser.add_argument("--midi", default=None, help="Optional custom .mid soundtrack file for Track 1")
    parser.add_argument("--headless", type=int, default=0, help="Run N simulated frames headlessly with live stdout logs")
    args = parser.parse_args()

    session = DoomPCSession(
        args.file,
        verbose=args.verbose or args.headless > 0,
        enable_audio=(not args.no_audio) and (args.headless == 0),
        enable_music=(not args.no_music) and (args.headless == 0),
        custom_midi=args.midi,
        hd_mode=(not args.retro) or args.fs_1080p,
        default_track=args.track,
        use_native=not args.vm,
    )

    if args.headless > 0:
        return run_headless(session, args.headless)

    if tk is None:
        print("Error: Tkinter is not installed; run with --headless N instead.", file=sys.stderr)
        return 1

    root = tk.Tk()
    DoomPCApp(root, session, fps_target=args.fps, start_1080p=args.fs_1080p)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
