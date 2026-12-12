#!/usr/bin/env python3
"""
Spooky's Jump Scare Mansion (UCAT Edition - 1080p HD & True-RGB Horror Audio)
------------------------------------------------------------------------------
Runs `examples/spooky_mansion.ucat` natively on x86-64 Silicon (Zero VM, with fallback) with:
  * Full 16:9 640x360 True-RGB PPU -> 1280x720 (720p) or 1920x1080 (F11)
    or classic 160x120 Retro (`--retro`)
  * Authentic textures, silhouettes, HUD, note parchment, jump scare portraits,
    and multi-voice 22050 Hz stereo PCM audio + MP3 ambients extracted locally
    via `tools/import_spooky_assets.py` (or procedural fallback on clean clones)
  * Relative Mouse-Look, Flashlight (`F`), Sprint (`Shift`), Door Interact (`E`),
    First-Person Axe (`Space`/Click), and live Zone/Specimen telemetry.
developed by deepdev
"""

import argparse
import ctypes
import math
import os
import sys
import time
from typing import Dict, List, Optional, Tuple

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

import ucat_tester as ucat
try:
    import ucat_silicon
except ImportError:
    ucat_silicon = None


ZONE_NAMES = {
    0: "Rosewood Manor (Walls 01)",
    1: "Abandoned Facility (Walls 02)",
    2: "Old Schoolhouse / Clinic (Walls 03)",
    3: "Bab's Cathedral (Walls 04)",
    4: "Flesh & Torture Halls (Walls 05)",
    5: "Endless Woods (Walls 06)",
    6: "Deep Basement (Walls 07)",
    7: "Catacombs (Walls 08)",
    8: "Rotten Restaurant (Walls 09)",
    9: "Clockwork / Butcher (Walls 10)",
    10: "Taker Core Finale (Walls 11)",
    11: "Endless Mode (Zone A)",
    12: "Endless Mode (Zone B)",
    13: "Endless Mode (Zone C)",
    14: "Endless Mode (Zone D)",
    15: "Endless Mode (Zone E)",
}

SPECIMEN_NAMES = {
    0: "None",
    1: "Specimen 2 (Slime)",
    2: "Specimen 3 (Centipede)",
    3: "Specimen 4 (Ringu)",
    4: "Specimen 5 (Bab)",
    5: "Specimen 6 (Ben)",
    6: "Specimen 7 (Wall of Flesh)",
    7: "Specimen 8 (Deer Lord)",
    8: "Specimen 9 (Taker)",
    9: "Specimen 10 (Parasite)",
    10: "Specimen 11 (Food Demon)",
    11: "Specimen 12 (Possessor)",
    12: "Specimen 13 (Siren)",
    13: "Endless / Spooper Ghost",
}

TK_KEY_MAP = {
    "up": ucat.KEYS["up"],
    "down": ucat.KEYS["down"],
    "left": ucat.KEYS["left"],
    "right": ucat.KEYS["right"],
    "return": ucat.KEYS["enter"],
    "kp_enter": ucat.KEYS["enter"],
    "space": ucat.KEYS["space"],
    "escape": ucat.KEYS["esc"],
    "backspace": ucat.KEYS["back"],
    "tab": ucat.KEYS["tab"],
    "shift_l": ucat.KEYS["shift"],
    "shift_r": ucat.KEYS["shift"],
    "control_l": ucat.KEYS["ctrl"],
    "control_r": ucat.KEYS["ctrl"],
    "alt_l": ucat.KEYS["alt"],
    "alt_r": ucat.KEYS["alt"],
    "w": ord("W"), "a": ord("A"), "s": ord("S"), "d": ord("D"),
    "e": ord("E"), "f": ord("F"), "n": ord("N"), "r": ord("R"),
}


class SpookyPCSession:
    """Headless-safe session wrapper driving Native x64 Silicon (or fallback) + audio."""

    def __init__(
        self,
        ucat_path: str,
        enable_audio: bool = True,
        hd_mode: bool = True,
        verbose: bool = False,
        use_native: bool = True,
    ) -> None:
        self.ucat_path = ucat_path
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
        self.audio = ucat.UcatAudioEngine(enabled=enable_audio)
        self.verbose = verbose
        self.paused = False
        self._log_cursor = 0
        self._last_room = -1
        self._last_spec = 0

    def close(self) -> None:
        self.audio.stop_music()
        if self.audio._mixer is not None:
            self.audio._mixer.stop_all()
        if hasattr(self.vm, "close"):
            self.vm.close()

    def compile_summary(self) -> str:
        here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        has_real_pack = os.path.isfile(os.path.join(here, "assets", "spooky_pack.npz"))
        mode = "HD 640x360 True-RGB" if self.vm.hd_mode else "Retro 160x120"
        pack_tag = "Local Steam Assets Loaded" if has_real_pack else "Procedural Fallback Pack"
        eng_tag = (
            f"Native x64 Silicon (0 VM, {getattr(self.vm, 'native_code_bytes', 0)}B)"
            if getattr(self.vm, "is_native", False)
            else "UCAT Bytecode Fallback"
        )
        return (
            f"Compiled {os.path.basename(self.ucat_path)} | "
            f"{len(self.prog.code)}B / {ucat.UCAT_MAX_CODE_SIZE}B | "
            f"Labels: {len(self.prog.labels)} | Pool: {self.prog.array_pool_used} | "
            f"{mode} | {eng_tag} | {pack_tag}"
        )

    def read_telemetry(self) -> Dict[str, float]:
        pool = self.vm.ary_pool
        v_ary = next((a for a in self.prog.arrays if a.name == "v"), None)
        base = v_ary.base if v_ary else 0
        return {
            "px": float(pool[base + 0]),
            "py": float(pool[base + 1]),
            "pa": float(pool[base + 2]),
            "hp": float(pool[base + 3]),
            "stam": float(pool[base + 4]),
            "rn": float(pool[base + 5]),
            "svrn": float(pool[base + 6]),
            "zone": float(pool[base + 7]),
            "gm": float(pool[base + 8]),
            "dark": float(pool[base + 16]),
            "flash": float(pool[base + 17]),
            "bat": float(pool[base + 18]),
            "hasaxe": float(pool[base + 19]),
            "spid": float(pool[base + 27]),
        }

    def step_frame(self) -> str:
        res = self.vm.run(max_steps=160000, yield_on_frame=True)
        self.audio.handle_vm_audio(self.vm)
        if res == "WAIT" and self.vm.wait_remaining_ms > 0:
            self.vm.wait_remaining_ms = 0
            res = self.vm.run(max_steps=160000, yield_on_frame=True)
            self.audio.handle_vm_audio(self.vm)
        return res

    def drain_events(self) -> List[Tuple[str, str]]:
        out: List[Tuple[str, str]] = []
        while self._log_cursor < len(self.vm.logs):
            out.append(("LOG", self.vm.logs[self._log_cursor]))
            self._log_cursor += 1
        st = self.read_telemetry()
        rn_i = int(st["rn"])
        sp_i = int(st["spid"])
        if rn_i != self._last_room and int(st["gm"]) == 1:
            self._last_room = rn_i
            zname = ZONE_NAMES.get(int(st["zone"]), f"Zone {int(st['zone'])}")
            dark_tag = " [L0 DARK]" if st["dark"] > 0.5 else ""
            out.append(("ROOM", f"Entered Room {rn_i:03d} | {zname}{dark_tag}"))
        if sp_i != self._last_spec:
            self._last_spec = sp_i
            if sp_i > 0:
                sname = SPECIMEN_NAMES.get(sp_i, f"Specimen #{sp_i}")
                out.append(("ALERT", f"WARNING: {sname} is chasing you!"))
            elif int(st["gm"]) == 1 and rn_i > 0:
                out.append(("INFO", "Specimen lost your scent."))
        return out


class SpookyPCApp:
    """Native Tkinter 720p/1080p HD Horror Runtime for Spooky's Mansion UCAT."""

    def __init__(
        self,
        root: "tk.Tk",
        session: SpookyPCSession,
        fps_target: int = 40,
        start_1080p: bool = False,
    ) -> None:
        self.root = root
        self.session = session
        self.fps_target = max(15, min(60, fps_target))
        self.frame_interval_ms = max(12, int(1000 / self.fps_target))
        self.is_1080p = bool(start_1080p)
        self.mouse_aim = False
        self._last_mx: Optional[int] = None
        self._pil_photo = None
        self._pil_size = None
        self.canvas_img_id = None
        self.after_id = None
        self.fps_frames = 0
        self.current_fps = 0.0
        self.last_fps_t = time.perf_counter()

        eng_title = "Native x64 Silicon" if getattr(session.vm, "is_native", False) else "UCAT 1080p PC Runtime"
        self.root.title(f"Spooky's Jump Scare Mansion - {eng_title} (developed by deepdev)")
        self.root.configure(bg="#07060b")
        here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(here, "assets", "ucat_logo.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass

        self.hud_var = tk.StringVar(value="ROOM: 0 | HP: 100 | STAMINA: 100")
        self.spec_var = tk.StringVar(value="Zone: Rosewood Manor | Specimen: None")
        self.fps_var = tk.StringVar(value="0.0 FPS")

        self._build_ui()
        self._bind_events()
        self._append_log("INFO", session.compile_summary())
        if self.is_1080p:
            self.apply_1080p(True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._tick()

    def _build_ui(self) -> None:
        self.top_bar = tk.Frame(self.root, bg="#100d18", padx=10, pady=6)
        self.top_bar.pack(fill=tk.X)

        tk.Label(
            self.top_bar, text="SPOOKY'S HOUSE [UCAT]", bg="#100d18", fg="#facc15",
            font=("Consolas", 11, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            self.top_bar, textvariable=self.hud_var, bg="#100d18", fg="#e2e8f0",
            font=("Consolas", 10, "bold"), padx=14,
        ).pack(side=tk.LEFT)
        tk.Label(
            self.top_bar, textvariable=self.fps_var, bg="#100d18", fg="#7ee787",
            font=("Consolas", 10, "bold"),
        ).pack(side=tk.RIGHT)

        self.btn_fs = tk.Button(
            self.top_bar, text="1080p (F11)", command=lambda: self.apply_1080p(not self.is_1080p),
            bg="#1f1a2e", fg="#f8fafc", relief=tk.FLAT, padx=8,
        )
        self.btn_fs.pack(side=tk.RIGHT, padx=4)

        self.btn_aim = tk.Button(
            self.top_bar, text="Mouse Look: OFF (M)", command=self.toggle_mouse_aim,
            bg="#1f1a2e", fg="#c084fc", relief=tk.FLAT, padx=8,
        )
        self.btn_aim.pack(side=tk.RIGHT, padx=4)

        self.btn_mute = tk.Button(
            self.top_bar, text="Audio: ON (V)", command=self.toggle_mute,
            bg="#1f1a2e", fg="#38bdf8", relief=tk.FLAT, padx=8,
        )
        self.btn_mute.pack(side=tk.RIGHT, padx=4)

        self.main_frame = tk.Frame(self.root, bg="#07060b")
        self.main_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        vp_w, vp_h = (960, 540) if self.session.vm.hd_mode else (640, 480)
        self.canvas = tk.Canvas(
            self.main_frame, width=vp_w, height=vp_h, bg="#020204", highlightthickness=1, highlightbackground="#2b213d",
        )
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.fs_overlay_id = self.canvas.create_text(
            16, 14, anchor=tk.NW, text="", fill="#facc15", font=("Consolas", 11, "bold"),
        )

        self.side_frame = tk.Frame(self.main_frame, bg="#0d0b14", width=340)
        self.side_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        tk.Label(
            self.side_frame, textvariable=self.spec_var, bg="#161124", fg="#fca5a5",
            font=("Consolas", 9, "bold"), anchor="w", justify=tk.LEFT, wraplength=320, padx=8, pady=6,
        ).pack(fill=tk.X)
        self.log_box = scrolledtext.ScrolledText(
            self.side_frame, width=42, height=30, bg="#07060b", fg="#cbd5e1",
            font=("Consolas", 9), relief=tk.FLAT, state=tk.DISABLED,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self.log_box.tag_config("ALERT", foreground="#ff7b72")
        self.log_box.tag_config("ROOM", foreground="#facc15")
        self.log_box.tag_config("INFO", foreground="#79c0ff")
        self.log_box.tag_config("LOG", foreground="#7ee787")

    def _bind_events(self) -> None:
        self.root.bind("<KeyPress>", self._on_key_down)
        self.root.bind("<KeyRelease>", self._on_key_up)
        self.root.bind("<F11>", lambda _e: self.apply_1080p(not self.is_1080p))
        self.canvas.bind("<Button-1>", self._on_mouse_down)
        self.canvas.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.root.focus_set()

    def _on_key_down(self, event) -> None:
        ks = (event.keysym or "").lower()
        if ks == "m":
            self.toggle_mouse_aim()
            return
        if ks == "v":
            self.toggle_mute()
            return
        if ks == "p":
            self.session.paused = not self.session.paused
            return
        k = TK_KEY_MAP.get(ks)
        if k is not None:
            self.session.vm.keys[k] = True
            self.session.vm.latched_keys[k] = True
            self.session.vm.last_key = k

    def _on_key_up(self, event) -> None:
        ks = (event.keysym or "").lower()
        k = TK_KEY_MAP.get(ks)
        if k is not None:
            self.session.vm.keys[k] = False

    def _on_mouse_down(self, _event) -> None:
        k = ucat.KEYS["click"]
        self.session.vm.keys[k] = True
        self.session.vm.latched_keys[k] = True
        self.root.focus_set()

    def _on_mouse_up(self, _event) -> None:
        self.session.vm.keys[ucat.KEYS["click"]] = False

    def _on_mouse_move(self, event) -> None:
        if not self.mouse_aim:
            self._last_mx = event.x
            return
        if self._last_mx is not None:
            dx = event.x - self._last_mx
            self.session.vm.mouse_x = int(self.session.vm.mouse_x + dx)
        if os.name == "nt" and self.canvas.winfo_width() > 60:
            try:
                cx = self.canvas.winfo_rootx() + self.canvas.winfo_width() // 2
                cy = self.canvas.winfo_rooty() + self.canvas.winfo_height() // 2
                ctypes.windll.user32.SetCursorPos(cx, cy)
                self._last_mx = self.canvas.winfo_width() // 2
                return
            except Exception:
                pass
        self._last_mx = event.x

    def toggle_mouse_aim(self) -> None:
        self.mouse_aim = not self.mouse_aim
        self._last_mx = None
        self.btn_aim.config(text=f"Mouse Look: {'ON' if self.mouse_aim else 'OFF'} (M)")
        try:
            self.canvas.configure(cursor="none" if self.mouse_aim else "")
        except Exception:
            pass
        self.root.focus_set()

    def toggle_mute(self) -> None:
        self.session.audio.muted = not self.session.audio.muted
        if self.session.audio.muted:
            self.session.audio.stop_music()
        self.btn_mute.config(text="Audio: OFF (V)" if self.session.audio.muted else "Audio: ON (V)")
        self.root.focus_set()

    def apply_1080p(self, enabled: bool) -> None:
        self.is_1080p = bool(enabled)
        try:
            self.root.attributes("-fullscreen", self.is_1080p)
        except Exception:
            pass
        if self.is_1080p:
            self.top_bar.pack_forget()
            self.side_frame.pack_forget()
            self.canvas.configure(width=1920, height=1080)
        else:
            self.top_bar.pack(fill=tk.X, before=self.main_frame)
            self.side_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
            self.canvas.configure(width=960, height=540)
            self.canvas.itemconfigure(self.fs_overlay_id, text="")
        self._pil_photo = None
        self.root.focus_set()

    def _append_log(self, tag: str, line: str) -> None:
        if self.session.verbose:
            print(line, flush=True)
        self.log_box.config(state=tk.NORMAL)
        self.log_box.insert(tk.END, line + "\n", tag)
        line_count = int(self.log_box.index("end-1c").split(".")[0])
        if line_count > 350:
            self.log_box.delete("1.0", "100.0")
        self.log_box.see(tk.END)
        self.log_box.config(state=tk.DISABLED)

    def _render_fb(self) -> None:
        vm = self.session.vm
        if self.is_1080p:
            target_w, target_h = 1920, 1080
        else:
            cw = self.canvas.winfo_width()
            ch = self.canvas.winfo_height()
            target_w = cw if cw > 100 else 960
            target_h = ch if ch > 100 else 540
        if vm.pc_rgb_mode and vm.display_rgb_fb is not None:
            rgb_arr = vm.display_rgb_fb
        elif vm.color_mode and vm.display_cfb is not None:
            rgb_arr = vm._pack.PLAYPAL_RGB[vm.display_cfb]
        else:
            return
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
            rn_i = int(st["rn"])
            sp_i = int(st["spid"])
            z_name = ZONE_NAMES.get(int(st["zone"]), f"Zone {int(st['zone'])}")
            s_name = SPECIMEN_NAMES.get(sp_i, f"Specimen #{sp_i}")
            axe_tag = " | AXE" if st["hasaxe"] > 0.5 else ""
            lit_tag = f" | LIGHT {'ON' if st['flash'] > 0.5 else 'OFF'} ({st['bat']:.0f}%)" if st["dark"] > 0.5 else ""
            self.hud_var.set(f"ROOM: {rn_i} | HP: {st['hp']:.0f} | STAMINA: {st['stam']:.0f}{axe_tag}{lit_tag}")
            self.spec_var.set(f"Zone: {z_name}\nActive Specimen: {s_name}")

            if self.is_1080p:
                self.canvas.itemconfigure(
                    self.fs_overlay_id,
                    text=f"ROOM {rn_i} | {self.current_fps:.0f} FPS | {s_name} | [F11=Windowed]",
                )
            now = time.perf_counter()
            if now - self.last_fps_t >= 0.5:
                self.current_fps = self.fps_frames / (now - self.last_fps_t)
                self.fps_var.set(f"{self.current_fps:.1f} FPS")
                self.fps_frames = 0
                self.last_fps_t = now

        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        self.after_id = self.root.after(max(2, self.frame_interval_ms - elapsed_ms), self._tick)

    def on_close(self) -> None:
        self.session.close()
        if self.after_id is not None:
            try:
                self.root.after_cancel(self.after_id)
            except Exception:
                pass
        self.root.destroy()


def run_headless(session: SpookyPCSession, frames: int) -> int:
    print(f"[BOOT] {session.compile_summary()}", flush=True)
    try:
        for i in range(frames):
            # Press Enter on frame 2 to start New Run from Title Screen
            session.vm.keys[ucat.KEYS["enter"]] = (i == 2)
            if i >= 6:
                session.vm.keys[ord("W")] = True
                session.vm.keys[ucat.KEYS["shift"]] = (i % 10 < 5)
                session.vm.keys[ord("E")] = (i % 15 == 0)
            if i == 25:
                session.vm.keys[ord("F")] = True
            else:
                session.vm.keys[ord("F")] = False
            res = session.step_frame()
            if res != "FRAME":
                print(f"[ERR] Frame {i}: {res} ({session.vm.last_err})", flush=True)
                return 1
            for _tag, line in session.drain_events():
                print(line, flush=True)

        st = session.read_telemetry()
        fb = session.vm.display_rgb_fb
        assert session.vm.ppu_pack == 1, "Expected PPU Pack 1"
        assert fb is not None and int(fb.max()) > 0, "Expected non-blank RGB framebuffer"
        assert int(st["gm"]) >= 1, f"Expected active game mode, got {st['gm']}"
        mode_tag = "640x360-HD-RGB" if session.vm.hd_mode else "160x120-RGB"
        eng_tag = "Native-x64" if getattr(session.vm, "is_native", False) else "Bytecode-Fallback"
        print(
            f"[DONE] Headless {frames} frames ({mode_tag}, {eng_tag}) OK | "
            f"room={int(st['rn'])} gm={int(st['gm'])} pos=({st['px']:.2f},{st['py']:.2f}) "
            f"hp={st['hp']:.0f} stam={st['stam']:.0f}",
            flush=True,
        )
        return 0
    finally:
        session.close()


def main() -> int:
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    default_ucat = os.path.join(here, "examples", "spooky_mansion.ucat")

    parser = argparse.ArgumentParser(description="Spooky's Jump Scare Mansion - UCAT Native x64 Runtime (developed by deepdev)")
    parser.add_argument("file", nargs="?", default=default_ucat, help="Path to spooky_mansion.ucat")
    parser.add_argument("--fps", type=int, default=40, help="Target frame rate (default: 40)")
    parser.add_argument("--retro", action="store_true", help="Run at classic 160x120 resolution instead of 640x360 HD")
    parser.add_argument("--1080p", dest="fs_1080p", action="store_true", help="Launch in 1920x1080 fullscreen")
    parser.add_argument("--vm", action="store_true", help="Use bytecode fallback instead of Zero-VM Native x64 Silicon")
    parser.add_argument("--verbose", action="store_true", help="Stream logs to stdout")
    parser.add_argument("--no-audio", action="store_true", help="Disable multi-voice PCM/ambient audio")
    parser.add_argument("--headless", type=int, default=0, help="Run N frames headlessly for verification")
    args = parser.parse_args()

    session = SpookyPCSession(
        args.file,
        enable_audio=(not args.no_audio) and (args.headless == 0),
        hd_mode=(not args.retro) or args.fs_1080p,
        verbose=args.verbose or args.headless > 0,
        use_native=not args.vm,
    )

    if args.headless > 0:
        return run_headless(session, args.headless)

    if tk is None:
        print("Error: Tkinter unavailable; use --headless N.", file=sys.stderr)
        return 1

    root = tk.Tk()
    SpookyPCApp(root, session, fps_target=args.fps, start_1080p=args.fs_1080p)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
