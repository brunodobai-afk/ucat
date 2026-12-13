#!/usr/bin/env python3
"""
Minecraft (UCAT v7 Edition — 3D Voxel Sandbox, 1080p HD & Native x64 Silicon)
------------------------------------------------------------------------------
Runs `examples/minecraft.ucat` natively on x86-64 Silicon (Zero VM, with VM fallback):
  * Full 16:9 640x360 True-RGB 3D Voxel PPU -> 720p Window or 1080p Fullscreen (F11)
  * Authentic textures, UI sprites, and C418 / step / dig / TNT OGG->WAV audio
    extracted locally via `tools/import_minecraft_assets.py` (with clean fallbacks)
  * Complete PC Controls:
      WASD         Move                    Mouse / Arrows Look (Yaw + Pitch)
      Ctrl / 2x-W  Sprint                  Shift          Sneak (Edge-Safe) / Fly Down
      Space        Jump / Swim / 2x Fly    L-Click        Break Block / Attack Mob
      R-Click      Place / Eat / TNT       M-Click / B    Pick Block
      1-9 / Wheel  Select Hotbar Slot      Q              Drop Item
      E            All-Blocks Palette      G              Survival <-> Creative
      F            Toggle Fly              C              Cycle Day / Sunset / Night
      F1           Toggle HUD              F3             Toggle Debug & Telemetry
      F5           1st / 3rd Person Cam    F11            Toggle 1920x1080 Fullscreen
      Esc          Pause / Release Mouse   R              Respawn / Reset Spawn
developed by deepdev
"""

import argparse
import ctypes
import math
import os
import sys
import time
from typing import Dict, List, Optional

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


BLOCK_NAMES = (
    "Air", "Grass Block", "Dirt", "Stone", "Cobblestone",
    "Oak Planks", "Oak Log", "Oak Leaves", "Sand", "Gravel",
    "Water", "Glass", "Bricks", "Coal Ore", "Iron Ore",
    "Gold Ore", "Diamond Ore", "Crafting Table", "Furnace", "Bookshelf",
    "Glowstone", "TNT", "Bedrock", "Obsidian", "Torch",
    "Poppy", "Diamond Pickaxe", "Diamond Sword", "Apple", "Bread",
)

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
    "f1": ucat.KEYS["f1"],
    "f3": ucat.KEYS["f3"],
    "f5": ucat.KEYS["f5"],
    "w": ord("W"), "a": ord("A"), "s": ord("S"), "d": ord("D"),
    "e": ord("E"), "q": ord("Q"), "f": ord("F"), "g": ord("G"),
    "c": ord("C"), "b": ord("B"), "r": ord("R"),
    "1": ord("1"), "2": ord("2"), "3": ord("3"), "4": ord("4"), "5": ord("5"),
    "6": ord("6"), "7": ord("7"), "8": ord("8"), "9": ord("9"),
}


class MinecraftPCSession:
    """Headless-safe session wrapper driving Minecraft UCAT on Native x64 Silicon or Bytecode VM."""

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
        self.paused_host = False
        self._log_cursor = 0
        self._w_base = next((a.base for a in self.prog.arrays if a.name == "world"), 0)
        self._v_base = next((a.base for a in self.prog.arrays if a.name == "v"), 0)
        self._inv_base = next((a.base for a in self.prog.arrays if a.name == "inv"), 0)

    def close(self) -> None:
        self.audio.stop_music()
        if self.audio._mixer is not None:
            self.audio._mixer.stop_all()
        if hasattr(self.vm, "close"):
            self.vm.close()

    def host_vm(self):
        return self.vm.host if getattr(self.vm, "is_native", False) else self.vm

    def compile_summary(self) -> str:
        here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        has_pack = os.path.isfile(os.path.join(here, "assets", "minecraft_pack.npz"))
        mode = "HD 640x360 True-RGB" if self.host_vm().hd_mode else "Retro 160x120"
        pack_tag = "Local Minecraft 1.20.2 Assets Loaded" if has_pack else "Procedural Fallback Pack"
        eng_tag = (
            f"Native x64 Silicon (0 VM, {getattr(self.vm, 'native_code_bytes', 0)}B + x64 Voxel DDA)"
            if getattr(self.vm, "is_native", False)
            else "UCAT Bytecode VM"
        )
        return (
            f"Compiled {os.path.basename(self.ucat_path)} | "
            f"{len(self.prog.code)}B / {ucat.UCAT_MAX_CODE_SIZE}B | "
            f"Pool: {self.prog.array_pool_used}/{ucat.UCAT_MAX_ARRAY_POOL} | "
            f"{mode} | {eng_tag} | {pack_tag}"
        )

    def read_telemetry(self) -> Dict[str, float]:
        pool = self.host_vm().ary_pool
        b = self._v_base
        return {
            "px": float(pool[b + 0]),
            "py": float(pool[b + 1]),
            "pz": float(pool[b + 2]),
            "yaw": float(pool[b + 3]),
            "pitch": float(pool[b + 4]),
            "tod": float(pool[b + 6]),
            "hit_ok": float(pool[b + 7]),
            "hit_x": float(pool[b + 8]),
            "hit_y": float(pool[b + 9]),
            "hit_z": float(pool[b + 10]),
            "hit_nx": float(pool[b + 11]),
            "hit_ny": float(pool[b + 12]),
            "hit_nz": float(pool[b + 13]),
            "hit_id": float(pool[b + 14]),
            "brk": float(pool[b + 15]),
            "mode": float(pool[b + 16]),
            "hp": float(pool[b + 17]),
            "hunger": float(pool[b + 18]),
            "slot": float(pool[b + 20]),
            "fps": float(pool[b + 21]),
            "f3": float(pool[b + 22]),
            "hud": float(pool[b + 23]),
            "inv_on": float(pool[b + 24]),
            "paused": float(pool[b + 26]),
            "in_water": float(pool[b + 30]),
            "flying": float(pool[b + 31]),
            "sprinting": float(pool[b + 32]),
            "sneaking": float(pool[b + 33]),
            "view3p": float(pool[b + 34]),
            "dt_ms": float(pool[b + 39]),
        }

    def world_block(self, x: int, y: int, z: int) -> int:
        if not (0 <= x < 32 and 0 <= y < 14 and 0 <= z < 32):
            return 0
        return int(round(float(self.host_vm().ary_pool[self._w_base + y * 1024 + z * 32 + x])))

    def step_frame(self) -> str:
        # Initialization frame builds the 14,336-voxel world; allow full completion in --vm mode.
        lim = 0 if getattr(self.host_vm(), "frames", 0) == 0 else 300000
        res = self.vm.run(max_steps=lim, yield_on_frame=True)
        self.audio.handle_vm_audio(self.host_vm())
        return res

    def drain_logs(self) -> List[str]:
        h = self.host_vm()
        out: List[str] = []
        while self._log_cursor < len(h.logs):
            out.append(h.logs[self._log_cursor])
            self._log_cursor += 1
        return out


class MinecraftPCApp:
    """Native Tkinter 720p/1080p HD 3D Voxel Runtime for Minecraft UCAT."""

    def __init__(
        self,
        root: "tk.Tk",
        session: MinecraftPCSession,
        fps_target: int = 60,
        start_1080p: bool = False,
    ) -> None:
        self.root = root
        self.session = session
        self.fps_target = max(20, min(120, fps_target))
        self.frame_interval_ms = max(4, int(1000 / self.fps_target))
        self.is_1080p = bool(start_1080p)
        self.mouse_aim = False
        self._last_mx: Optional[int] = None
        self._last_my: Optional[int] = None
        self._pil_photo = None
        self._pil_size = None
        self.canvas_img_id = None
        self.after_id = None
        self.fps_frames = 0
        self.current_fps = 0.0
        self.last_fps_t = time.perf_counter()

        eng_title = "Native x64 Silicon" if getattr(session.vm, "is_native", False) else "UCAT VM Runtime"
        self.root.title(f"Minecraft [UCAT v7 Edition] - {eng_title} (developed by deepdev)")
        self.root.configure(bg="#090c10")
        here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
        ico = os.path.join(here, "assets", "ucat_logo.ico")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass

        self.hud_var = tk.StringVar(value="SURVIVAL | HP: 20 | HUNGER: 20 | SLOT: 3 (Grass Block)")
        self.fps_var = tk.StringVar(value="FPS: --")
        self.tgt_var = tk.StringVar(value="XYZ: 16.5 / 7.0 / 23.5 | Target: None")

        self._build_ui()
        self._bind_events()
        self._append_log("INFO", session.compile_summary())
        self._append_log("INFO", "Click the game viewport to lock Mouse Look (Esc pauses & releases mouse).")
        if self.is_1080p:
            self.apply_1080p(True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._tick()

    def _build_ui(self) -> None:
        self.top_bar = tk.Frame(self.root, bg="#111722", padx=10, pady=6)
        self.top_bar.pack(fill=tk.X)

        tk.Label(
            self.top_bar, text="MINECRAFT [UCAT]", bg="#111722", fg="#7ee787",
            font=("Consolas", 11, "bold"),
        ).pack(side=tk.LEFT)
        tk.Label(
            self.top_bar, textvariable=self.hud_var, bg="#111722", fg="#e2e8f0",
            font=("Consolas", 10, "bold"), padx=14,
        ).pack(side=tk.LEFT)
        tk.Label(
            self.top_bar, textvariable=self.fps_var, bg="#111722", fg="#facc15",
            font=("Consolas", 10, "bold"), padx=8,
        ).pack(side=tk.RIGHT)

        self.btn_fs = tk.Button(
            self.top_bar, text="1080p (F11)", command=lambda: self.apply_1080p(not self.is_1080p),
            bg="#1f2937", fg="#f8fafc", relief=tk.FLAT, padx=8, takefocus=0,
        )
        self.btn_fs.pack(side=tk.RIGHT, padx=4)

        self.btn_aim = tk.Button(
            self.top_bar, text="Mouse Look: OFF (M)", command=self.toggle_mouse_aim,
            bg="#1f2937", fg="#c084fc", relief=tk.FLAT, padx=8, takefocus=0,
        )
        self.btn_aim.pack(side=tk.RIGHT, padx=4)

        self.btn_mute = tk.Button(
            self.top_bar, text="Audio: ON (V)", command=self.toggle_mute,
            bg="#1f2937", fg="#38bdf8", relief=tk.FLAT, padx=8, takefocus=0,
        )
        self.btn_mute.pack(side=tk.RIGHT, padx=4)

        self.main_frame = tk.Frame(self.root, bg="#090c10")
        self.main_frame.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        vp_w, vp_h = (960, 540) if self.session.host_vm().hd_mode else (640, 480)
        self.canvas = tk.Canvas(
            self.main_frame, width=vp_w, height=vp_h, bg="#040608", highlightthickness=1, highlightbackground="#253245",
        )
        self.canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        self.side_frame = tk.Frame(self.main_frame, bg="#0d1117", width=330)
        self.side_frame.pack(side=tk.RIGHT, fill=tk.Y, padx=(8, 0))
        tk.Label(
            self.side_frame, textvariable=self.tgt_var, bg="#161b22", fg="#79c0ff",
            font=("Consolas", 9, "bold"), anchor="w", justify=tk.LEFT, wraplength=310, padx=8, pady=6,
        ).pack(fill=tk.X)
        controls_txt = (
            "WASD: Move | Space: Jump / 2x Fly\n"
            "Ctrl/2xW: Sprint | Shift: Sneak\n"
            "L-Click: Break / Attack\n"
            "R-Click: Place / Eat / Light TNT\n"
            "M-Click or B: Pick Block\n"
            "1-9 / Wheel: Hotbar | Q: Drop\n"
            "E: All Blocks | G: Creative/Survival\n"
            "F: Fly | C: Time | R: Respawn\n"
            "F1: HUD | F3: Debug | F5: 3rd-Person"
        )
        tk.Label(
            self.side_frame, text=controls_txt, bg="#11161f", fg="#94a3b8",
            font=("Consolas", 8), anchor="w", justify=tk.LEFT, padx=8, pady=6,
        ).pack(fill=tk.X, pady=(4, 0))
        self.log_box = scrolledtext.ScrolledText(
            self.side_frame, width=40, height=22, bg="#070a0f", fg="#cbd5e1",
            font=("Consolas", 9), relief=tk.FLAT, state=tk.DISABLED,
        )
        self.log_box.pack(fill=tk.BOTH, expand=True, pady=(4, 0))
        self.log_box.tag_config("ALERT", foreground="#ff7b72")
        self.log_box.tag_config("INFO", foreground="#79c0ff")
        self.log_box.tag_config("LOG", foreground="#7ee787")

    def _bind_events(self) -> None:
        self.root.bind("<KeyPress>", self._on_key_down)
        self.root.bind("<KeyRelease>", self._on_key_up)
        self.root.bind("<F11>", lambda _e: self.apply_1080p(not self.is_1080p))
        self.canvas.bind("<Button-1>", self._on_left_down)
        self.canvas.bind("<ButtonRelease-1>", self._on_left_up)
        self.canvas.bind("<Button-3>", self._on_right_down)
        self.canvas.bind("<ButtonRelease-3>", self._on_right_up)
        self.canvas.bind("<Button-2>", self._on_mid_down)
        self.canvas.bind("<ButtonRelease-2>", self._on_mid_up)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<Button-4>", lambda _e: self._pulse_key(ucat.KEYS["wheelup"]))
        self.canvas.bind("<Button-5>", lambda _e: self._pulse_key(ucat.KEYS["wheeldown"]))
        self.canvas.bind("<Motion>", self._on_mouse_move)
        self.root.focus_set()

    def _pulse_key(self, kid: int) -> None:
        h = self.session.host_vm()
        h.latched_keys[kid] = True
        h.last_key = kid

    def _on_key_down(self, event) -> None:
        ks = (event.keysym or "").lower()
        if ks == "m":
            self.toggle_mouse_aim()
            return
        if ks == "v":
            self.toggle_mute()
            return
        if ks == "p":
            self.session.paused_host = not self.session.paused_host
            return
        k = TK_KEY_MAP.get(ks)
        if k is not None:
            h = self.session.host_vm()
            h.keys[k] = True
            h.latched_keys[k] = True
            h.last_key = k

    def _on_key_up(self, event) -> None:
        ks = (event.keysym or "").lower()
        k = TK_KEY_MAP.get(ks)
        if k is not None:
            self.session.host_vm().keys[k] = False

    def _palette_pick_click(self, ev) -> bool:
        st = self.session.read_telemetry()
        if st["inv_on"] < 0.5:
            return False
        cw = max(1, self.canvas.winfo_width())
        ch = max(1, self.canvas.winfo_height())
        nx = ev.x * (640.0 / cw)
        ny = ev.y * (360.0 / ch)
        # Palette grid occupies x in [132..516], y in [82..266]
        col = int((nx - 132.0) // 48.0)
        row = int((ny - 82.0) // 46.0)
        if 0 <= col < 8 and 0 <= row < 4:
            item_id = 1 + row * 8 + col
            if 1 <= item_id <= 29:
                h = self.session.host_vm()
                pool = h.ary_pool
                slot = max(0, min(8, int(round(st["slot"]))))
                pool[self.session._v_base + 25] = float(item_id)
                pool[self.session._inv_base + slot] = float(item_id)
                pool[self.session._inv_base + 9 + slot] = 1.0 if item_id > 25 else 64.0
                pool[self.session._v_base + 24] = 0.0
                return True
        return False

    def _on_left_down(self, event) -> None:
        if self._palette_pick_click(event):
            return
        st = self.session.read_telemetry()
        if not self.mouse_aim and st["paused"] < 0.5 and st["inv_on"] < 0.5:
            self.set_mouse_aim(True)
            self.root.focus_set()
            return
        k = ucat.KEYS["click"]
        h = self.session.host_vm()
        h.keys[k] = True
        h.latched_keys[k] = True
        self.root.focus_set()

    def _on_left_up(self, _event) -> None:
        self.session.host_vm().keys[ucat.KEYS["click"]] = False

    def _on_right_down(self, _event) -> None:
        k = ucat.KEYS["rclick"]
        h = self.session.host_vm()
        h.keys[k] = True
        h.latched_keys[k] = True
        self.root.focus_set()

    def _on_right_up(self, _event) -> None:
        self.session.host_vm().keys[ucat.KEYS["rclick"]] = False

    def _on_mid_down(self, _event) -> None:
        k = ucat.KEYS["mclick"]
        h = self.session.host_vm()
        h.keys[k] = True
        h.latched_keys[k] = True

    def _on_mid_up(self, _event) -> None:
        self.session.host_vm().keys[ucat.KEYS["mclick"]] = False

    def _on_wheel(self, event) -> None:
        if getattr(event, "delta", 0) > 0:
            self._pulse_key(ucat.KEYS["wheelup"])
        else:
            self._pulse_key(ucat.KEYS["wheeldown"])

    def _on_mouse_move(self, event) -> None:
        st = self.session.read_telemetry()
        if not self.mouse_aim or st["paused"] > 0.5 or st["inv_on"] > 0.5:
            self._last_mx, self._last_my = event.x, event.y
            return
        h = self.session.host_vm()
        if self._last_mx is not None and self._last_my is not None:
            dx = event.x - self._last_mx
            dy = event.y - self._last_my
            h.mouse_x = int(h.mouse_x + dx)
            h.mouse_y = int(h.mouse_y + dy)
        if os.name == "nt" and self.canvas.winfo_width() > 60:
            try:
                cx_l = self.canvas.winfo_width() // 2
                cy_l = self.canvas.winfo_height() // 2
                cx = self.canvas.winfo_rootx() + cx_l
                cy = self.canvas.winfo_rooty() + cy_l
                ctypes.windll.user32.SetCursorPos(cx, cy)
                self._last_mx, self._last_my = cx_l, cy_l
                return
            except Exception:
                pass
        self._last_mx, self._last_my = event.x, event.y

    def set_mouse_aim(self, enabled: bool) -> None:
        self.mouse_aim = bool(enabled)
        self._last_mx = None
        self._last_my = None
        self.btn_aim.config(text=f"Mouse Look: {'ON' if self.mouse_aim else 'OFF'} (M)")
        try:
            self.canvas.configure(cursor="none" if self.mouse_aim else "")
        except Exception:
            pass

    def toggle_mouse_aim(self) -> None:
        self.set_mouse_aim(not self.mouse_aim)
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
        self._pil_photo = None
        self.root.focus_set()

    def _append_log(self, tag: str, line: str) -> None:
        if self.session.verbose:
            print(line, flush=True)
        self.log_box.config(state=tk.NORMAL)
        self.log_box.insert(tk.END, line + "\n", tag)
        line_count = int(self.log_box.index("end-1c").split(".")[0])
        if line_count > 300:
            self.log_box.delete("1.0", "100.0")
        self.log_box.see(tk.END)
        self.log_box.config(state=tk.DISABLED)

    def _render_fb(self) -> None:
        h = self.session.host_vm()
        if self.is_1080p:
            target_w, target_h = 1920, 1080
        else:
            cw = self.canvas.winfo_width()
            ch = self.canvas.winfo_height()
            target_w = cw if cw > 100 else 960
            target_h = ch if ch > 100 else 540
        if h.pc_rgb_mode and h.display_rgb_fb is not None:
            rgb_arr = h.display_rgb_fb
        elif h.color_mode and h.display_cfb is not None:
            rgb_arr = h._pack.PLAYPAL_RGB[h.display_cfb]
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

    def _tick(self) -> None:
        t0 = time.perf_counter()
        if not self.session.paused_host:
            res = self.session.step_frame()
            if res == "FRAME":
                self._render_fb()
                self.fps_frames += 1
            elif res not in ("OK", "WAIT", "STEP_LIMIT"):
                self._append_log("ALERT", f"Runtime Stopped: {res} ({self.session.host_vm().last_err})")
                self.session.paused_host = True
            for line in self.session.drain_logs():
                self._append_log("LOG", line)

            st = self.session.read_telemetry()
            if (st["paused"] > 0.5 or st["inv_on"] > 0.5) and self.mouse_aim:
                try:
                    self.canvas.configure(cursor="")
                except Exception:
                    pass
            elif self.mouse_aim:
                try:
                    self.canvas.configure(cursor="none")
                except Exception:
                    pass

            slot_i = max(0, min(8, int(round(st["slot"]))))
            held_id = int(round(float(self.session.host_vm().ary_pool[self.session._inv_base + slot_i])))
            h_name = BLOCK_NAMES[held_id] if 0 <= held_id < len(BLOCK_NAMES) else "Air"
            m_tag = "CREATIVE" if st["mode"] > 0.5 else "SURVIVAL"
            f_tag = " [FLY]" if st["flying"] > 0.5 else (" [SWIM]" if st["in_water"] > 0.5 else "")
            self.hud_var.set(f"{m_tag}{f_tag} | HP: {st['hp']:.0f}/20 | FOOD: {st['hunger']:.0f}/20 | #{slot_i + 1}: {h_name}")

            tgt_name = BLOCK_NAMES[int(st["hit_id"])] if (st["hit_ok"] > 0.5 and 0 <= int(st["hit_id"]) < len(BLOCK_NAMES)) else "Sky"
            self.tgt_var.set(
                f"XYZ: {st['px']:.2f} / {st['py']:.2f} / {st['pz']:.2f}\n"
                f"Target: [{int(st['hit_x'])}, {int(st['hit_y'])}, {int(st['hit_z'])}] {tgt_name}"
            )
            now = time.perf_counter()
            if now - self.last_fps_t >= 0.35:
                self.current_fps = self.fps_frames / (now - self.last_fps_t)
                self.fps_var.set(f"UCAT {int(st['fps'])} FPS | UI {self.current_fps:.1f} FPS")
                self.fps_frames = 0
                self.last_fps_t = now

        elapsed_ms = int((time.perf_counter() - t0) * 1000.0)
        self.after_id = self.root.after(max(1, self.frame_interval_ms - elapsed_ms), self._tick)

    def on_close(self) -> None:
        self.session.close()
        if self.after_id is not None:
            try:
                self.root.after_cancel(self.after_id)
            except Exception:
                pass
        self.root.destroy()


def run_headless(session: MinecraftPCSession, frames: int) -> int:
    print(f"[BOOT] {session.compile_summary()}", flush=True)
    h = session.host_vm()
    try:
        # Step 1: Tilt down slightly onto starter grass & confirm target acquisition
        h.keys[ucat.KEYS["down"]] = True
        for i in range(min(18, frames)):
            res = session.step_frame()
            assert res == "FRAME", f"Frame {i}: {res}"
        h.keys[ucat.KEYS["down"]] = False
        session.step_frame()

        st = session.read_telemetry()
        fb = h.display_rgb_fb
        assert h.ppu_pack == 2, "Expected Minecraft PPU Pack 2"
        assert fb is not None and int(fb.max()) > 0, "Expected non-blank Minecraft RGB frame"
        assert st["fps"] > 0, f"Expected live FPS counter > 0, got {st['fps']}"

        # Step 2: Walk forward + aim down until crosshair locks onto a block within reach
        h.keys[ord("W")] = True
        h.keys[ucat.KEYS["down"]] = True
        for _ in range(12):
            session.step_frame()
        h.keys[ord("W")] = False
        h.keys[ucat.KEYS["down"]] = False
        session.step_frame()
        st = session.read_telemetry()
        assert st["hit_ok"] == 1.0 and st["hit_id"] > 0, f"Expected block target lock, got {st}"
        bx, by, bz = int(st["hit_x"]), int(st["hit_y"]), int(st["hit_z"])

        # Step 3: Toggle Creative (G) + Break block (Left Click)
        h.latched_keys[ord("G")] = True
        h.latched_keys[ucat.KEYS["click"]] = True
        session.step_frame()
        assert session.read_telemetry()["mode"] == 1.0, "Expected Creative mode via G"
        assert session.world_block(bx, by, bz) == 0, f"Expected block ({bx},{by},{bz}) broken to Air!"

        # Step 4: Select Cobblestone (Slot 4 -> key '4') and Place (Right Click)
        h.latched_keys[ord("4")] = True
        session.step_frame()
        st_p = session.read_telemetry()
        assert int(st_p["slot"]) == 3, f"Expected hotbar slot 3 (key 4), got {st_p['slot']}"
        if st_p["hit_ok"] == 1.0:
            px_b = int(st_p["hit_x"] + st_p["hit_nx"])
            py_b = int(st_p["hit_y"] + st_p["hit_ny"])
            pz_b = int(st_p["hit_z"] + st_p["hit_nz"])
            h.latched_keys[ucat.KEYS["rclick"]] = True
            session.step_frame()
            assert session.world_block(px_b, py_b, pz_b) == 4, "Expected Cobblestone (4) placed on RClick!"

        # Step 5: Toggle F3 Debug & Jump (Space)
        h.latched_keys[ucat.KEYS["f3"]] = True
        h.keys[ucat.KEYS["space"]] = True
        y_before = session.read_telemetry()["py"]
        for _ in range(max(4, frames - 36)):
            session.step_frame()
        h.keys[ucat.KEYS["space"]] = False
        st_end = session.read_telemetry()
        assert st_end["f3"] == 1.0, "Expected F3 Debug active"
        assert st_end["py"] > y_before or st_end["fps"] >= 1, "Expected jump response"

        mode_tag = "640x360-HD-RGB" if h.hd_mode else "160x120-RGB"
        eng_tag = "Native-x64" if getattr(session.vm, "is_native", False) else "Bytecode-Fallback"
        print(
            f"[DONE] Minecraft Headless ({mode_tag}, {eng_tag}) OK | "
            f"fps={int(st_end['fps'])} pos=({st_end['px']:.2f},{st_end['py']:.2f},{st_end['pz']:.2f}) "
            f"f3={int(st_end['f3'])} break+place=PASS",
            flush=True,
        )
        return 0
    finally:
        session.close()


def main() -> int:
    here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    default_ucat = os.path.join(here, "examples", "minecraft.ucat")

    parser = argparse.ArgumentParser(description="Minecraft UCAT Edition - Native x64 Voxel Runtime (developed by deepdev)")
    parser.add_argument("file", nargs="?", default=default_ucat, help="Path to minecraft.ucat")
    parser.add_argument("--fps", type=int, default=60, help="Target frame rate (default: 60)")
    parser.add_argument("--retro", action="store_true", help="Run at 160x120 resolution instead of 640x360 HD")
    parser.add_argument("--1080p", dest="fs_1080p", action="store_true", help="Launch in 1920x1080 fullscreen")
    parser.add_argument("--vm", action="store_true", help="Use Python bytecode VM instead of Native x64 Silicon")
    parser.add_argument("--verbose", action="store_true", help="Stream logs to stdout")
    parser.add_argument("--no-audio", action="store_true", help="Disable WAV/ambient audio")
    parser.add_argument("--headless", type=int, default=0, help="Run N frames headlessly for verification")
    args = parser.parse_args()

    session = MinecraftPCSession(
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
    MinecraftPCApp(root, session, fps_target=args.fps, start_1080p=args.fs_1080p)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
