#!/usr/bin/env python3
"""
UCAT Game Studio — Native x64 PC 2D/3D Game IDE, True-RGB Renderer & Synth Engine.
Developed by deepdev.

Features:
  - Large PC Game Viewport supporting True 24-bit RGB (#rgb / #color), 5x7 bitmap
    text (#w), geometry (#rect / #box / #line / #circle / #disc), and 640x360 HD DOOM
  - Full PC Keyboard (WASD, Arrows, Shift, Ctrl, Alt, Tab, F1..F12, Any) & Mouse X/Y/Click
  - Built-in Palette & Synth Pad (20 named RGB swatches, custom RGB slider, 8 SFX presets)
  - Live Corrector bar (#screen -> screenti83/screenpc, IUC keys, auto-fix)
  - Built-in GitHub Update downloader button

CLI usage:
  python ucat_game_studio.py                    Launch PC Game Studio
  python ucat_game_studio.py <file.ucat>        Open a UCAT game script
  python ucat_game_studio.py --smoke-test       Verify templates, viewport & controls
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from typing import Dict, Optional, Tuple

import ucat_tester as ucat
import ucat_studio as studio
import ucat_silicon

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None

ROOT_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(ROOT_DIR, "assets")
EXAMPLES_DIR = os.path.join(ROOT_DIR, "examples")


GAME_TEMPLATES: Dict[str, str] = {
    "Starship Defender (RGB + SFX + Mouse/Keys)": (
        "_ Starship Defender PC Game — developed by deepdev _\n"
        "_ Move: A/D or Left/Right (or Mouse Click) | Fire: Space | Reset: Clear _\n"
        "#ARY(g) X=V(16) Y=V(1)\n"
        "#De(px, g[0])   #De(bx, g[1])   #De(by, g[2])   #De(bact, g[3])\n"
        "#De(mx, g[4])   #De(my, g[5])   #De(sx, g[6])   #De(sy, g[7])\n"
        "#De(score, g[8]) #De(lives, g[9]) #De(cool, g[10]) #De(tick, g[11])\n"
        "\n"
        "J(reset_game)\n"
        "#screenpc E(STARSHIP DEFENDER LOADED! PRESS SPACE OR CLICK TO FIRE)\n"
        "#mus(2)\n"
        "\n"
        "((\n"
        "    IUC(Clear) If( J(reset_game) )\n"
        "    tick = tick W V(1)\n"
        "    (cool Bt V(0)) If( cool = cool A V(1) )\n"
        "\n"
        "    (lives Bt V(0)) If(\n"
        "        _ Ship Controls: Keyboard + Mouse _\n"
        "        (IUC(Left) Or IUC(A))  If( (px Bt V(10))  If( px = px A V(3) ) )\n"
        "        (IUC(Right) Or IUC(D)) If( (px St V(148)) If( px = px W V(3) ) )\n"
        "        IUC(Click) If( px = #mousex )\n"
        "        (px St V(10))  If( px = V(10) )\n"
        "        (px Bt V(148)) If( px = V(148) )\n"
        "\n"
        "        _ Fire Laser _\n"
        "        (IUC(Space) Or IUC(Click)) If(\n"
        "            (bact E V(0) An cool E V(0)) If(\n"
        "                bact = V(1)  bx = px  by = V(98)  cool = V(6)\n"
        "                #sfx(1)\n"
        "            )\n"
        "        )\n"
        "\n"
        "        _ Move Bullet _\n"
        "        (bact E V(1)) If(\n"
        "            by = by A V(5)\n"
        "            (by St V(6)) If( bact = V(0) )\n"
        "            (Ab(bx A mx) St V(8) An Ab(by A my) St V(8)) If(\n"
        "                bact = V(0)\n"
        "                score = score W V(10)\n"
        "                #sfx(4)\n"
        "                mx = V(12) W #rand(136)\n"
        "                my = V(14)\n"
        "            )\n"
        "        )\n"
        "\n"
        "        _ Move Meteor & Collectible Star _\n"
        "        my = my W V(1.6) W (score R V(120))\n"
        "        (my Bt V(112)) If(\n"
        "            lives = lives A V(1)\n"
        "            #sfx(5)\n"
        "            mx = V(12) W #rand(136)\n"
        "            my = V(14)\n"
        "            (lives E V(0)) If( #screenpc E(GAME OVER! PRESS CLEAR) #sfx(4) #mus(0) )\n"
        "        )\n"
        "        sy = sy W V(1.3)\n"
        "        (Ab(sx A px) St V(10) An sy Bt V(96)) If(\n"
        "            score = score W V(25)\n"
        "            #sfx(2)\n"
        "            sx = V(12) W #rand(136)\n"
        "            sy = V(12)\n"
        "        )\n"
        "        (sy Bt V(116)) If( sx = V(12) W #rand(136) sy = V(12) )\n"
        "    )\n"
        "\n"
        "    J(draw_frame)\n"
        "    U\n"
        "    UCW(28)\n"
        "))\n"
        "\n"
        "@reset_game\n"
        "    px = V(80)  bact = V(0)  score = V(0)  lives = V(3)  cool = V(0)\n"
        "    mx = V(32) W #rand(96)  my = V(16)\n"
        "    sx = V(20) W #rand(120) sy = V(28)\n"
        "@end\n"
        "\n"
        "@draw_frame\n"
        "    #cls\n"
        "    #rgb(8, 12, 24)\n"
        "    #rect(0, 0, 160, 120)\n"
        "\n"
        "    _ Twinkling starfield _\n"
        "    #rgb(60, 80, 120)\n"
        "    DSP(X=V(20) Y=(tick M V(2)) Mo V(118))\n"
        "    DSP(X=V(75) Y=(tick W V(40)) Mo V(118))\n"
        "    DSP(X=V(132) Y=(tick M V(3) W V(15)) Mo V(118))\n"
        "\n"
        "    _ Collectible Star (Gold) _\n"
        "    #color(gold)\n"
        "    #disc(sx, sy, 3)\n"
        "    #color(yellow)\n"
        "    #circle(sx, sy, 4)\n"
        "\n"
        "    _ Falling Meteor (Crimson/Orange) _\n"
        "    #color(crimson)\n"
        "    #disc(mx, my, 6)\n"
        "    #color(orange)\n"
        "    #circle(mx, my, 6)\n"
        "\n"
        "    _ Laser Bolt _\n"
        "    (bact E V(1)) If(\n"
        "        #color(lime)\n"
        "        #rect(bx A V(1), by A V(4), 2, 7)\n"
        "    )\n"
        "\n"
        "    _ Player Starship _\n"
        "    #color(cyan)\n"
        "    #line(px, 100, px A V(8), 112)\n"
        "    #line(px, 100, px W V(8), 112)\n"
        "    #line(px A V(8), 112, px W V(8), 112)\n"
        "    #color(white)\n"
        "    #rect(px A V(1), 103, 3, 7)\n"
        "\n"
        "    _ Live HUD Overlay _\n"
        "    #color(white)\n"
        "    #w(4, 4, \"SCORE\")\n"
        "    #color(gold)\n"
        "    #w(38, 4, score)\n"
        "    #color(pink)\n"
        "    #w(114, 4, \"HP\")\n"
        "    #w(130, 4, lives)\n"
        "    (lives E V(0)) If(\n"
        "        #color(red)\n"
        "        #box(28, 46, 104, 24)\n"
        "        #w(44, 54, \"GAME OVER\")\n"
        "    )\n"
        "@end\n"
    ),
    "Neon Paint & Synth Sandbox (Mouse + RGB + Tone)": (
        "_ Hold Click to Paint in True RGB | 1-5 Change Color/Synth | C Clear _\n"
        "#ARY(p) X=V(4) Y=V(1)\n"
        "#De(hue, p[0])  #De(brush, p[1])  #De(rval, p[2])  #De(gval, p[3])\n"
        "hue = V(0)  brush = V(4)\n"
        "#rgb(8, 10, 18)\n"
        "#rect(0, 0, 160, 120)\n"
        "#color(cyan)\n"
        "#w(6, 6, \"CLICK TO PAINT\")\n"
        "U\n"
        "\n"
        "((\n"
        "    IUC(C) If( #rgb(8, 10, 18) #rect(0, 0, 160, 120) #sfx(8) )\n"
        "    IUC(1) If( hue = V(0) #tone(262, 70, 2) )\n"
        "    IUC(2) If( hue = V(1) #tone(330, 70, 2) )\n"
        "    IUC(3) If( hue = V(2) #tone(392, 70, 2) )\n"
        "    IUC(4) If( hue = V(3) #tone(523, 70, 2) )\n"
        "    IUC(5) If( hue = V(4) #tone(659, 70, 1) )\n"
        "\n"
        "    (hue E V(0)) If( #color(cyan) )\n"
        "    (hue E V(1)) If( #color(magenta) )\n"
        "    (hue E V(2)) If( #color(lime) )\n"
        "    (hue E V(3)) If( #color(gold) )\n"
        "    (hue E V(4)) If( #color(orange) )\n"
        "\n"
        "    IUC(Click) If(\n"
        "        X = #mousex  Y = #mousey\n"
        "        #disc(X, Y, brush)\n"
        "        #tone(V(240) W (X M V(4)), 25, 3)\n"
        "    )\n"
        "    IUC(RClick) If(\n"
        "        #color(white)\n"
        "        #circle(#mousex, #mousey, 7)\n"
        "    )\n"
        "    U\n"
        "    UCW(20)\n"
        "))\n"
    ),
}


class UcatGameStudioApp:
    """PC Game Studio for UCAT — True-RGB viewport, Palette & Synth Pad, Full Keyboard/Mouse."""

    def __init__(self, root, initial_file: Optional[str] = None):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = root

        self.root.title("UCAT Game Studio — Native x64 Game Engine, RGB & Synth | developed by deepdev")
        self.root.geometry("1400x860")
        self.root.minsize(1160, 720)
        self.root.configure(bg="#040608")

        self.file_path: Optional[str] = initial_file
        self.vm: Optional[ucat.UcatVM] = None
        self.prog: Optional[ucat.UcatProgram] = None
        self.last_report: Optional[studio.VerificationReport] = None
        self.running = False
        self.tick_job = None
        self.check_job = None
        self.play_focus = False
        self.hd_doom = tk.BooleanVar(value=True)
        self.log_cursor = 0
        self.sys_cursor = 0
        self.img_ref = None
        self.audio = ucat.UcatAudioEngine(enabled=not bool(os.environ.get("UCAT_HEADLESS")))

        self.rgb_r = tk.IntVar(value=56)
        self.rgb_g = tk.IntVar(value=189)
        self.rgb_b = tk.IntVar(value=248)
        self.autofix_payload: Optional[Tuple[str, str]] = None
        self.corrector_first_item = None
        self.last_help: Dict[str, object] = {}

        self.current_theme = "Obsidian Dark"
        self.theme_var = tk.StringVar(value=self.current_theme)
        self.editor_font_size = 11
        self.font_size_var = tk.StringVar(value="11 pt")
        self.warn_before_run_var = tk.BooleanVar(value=True)
        self.cmd_search_var = tk.StringVar(value="")
        self.search_summary_var = tk.StringVar(value="")
        self.meow_count = 0
        self._meow_job = None
        self._theme_targets: List[Tuple[object, str]] = []
        self._theme_menus: List[object] = []
        self.theme_buttons: Dict[str, object] = {}

        self._logo_photo = None
        self._icon_photo = None
        self._load_branding()
        self._configure_styles()
        self._build_header()
        self._build_workspace()
        self._bind_events()
        self.apply_theme(self.current_theme)

        if initial_file and os.path.exists(initial_file):
            self.load_file(initial_file)
        else:
            self.load_template("Starship Defender (RGB + SFX + Mouse/Keys)")

    def _load_branding(self) -> None:
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deepdev.ucat.gamestudio.1")
            except Exception:
                pass
        ico = os.path.join(ASSETS_DIR, "ucat_logo.ico")
        png = os.path.join(ASSETS_DIR, "ucat_logo.png")
        if os.path.exists(ico):
            try:
                self.root.iconbitmap(ico)
            except Exception:
                pass
        if Image is not None and ImageTk is not None and os.path.exists(png):
            try:
                im = Image.open(png).convert("RGBA")
                self._icon_photo = ImageTk.PhotoImage(im.resize((64, 64), Image.Resampling.NEAREST))
                self.root.iconphoto(True, self._icon_photo)
                self._logo_photo = ImageTk.PhotoImage(im.resize((40, 40), Image.Resampling.NEAREST))
            except Exception:
                pass

    def _reg_theme(self, widget, role: str):
        self._theme_targets.append((widget, role))
        return widget

    def _configure_styles(self) -> None:
        th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
        s = self.ttk.Style()
        try:
            s.theme_use("clam")
        except Exception:
            pass
        s.configure("TNotebook", background=th["root_bg"], borderwidth=0)
        s.configure("TNotebook.Tab", background=th["tab_bg"], foreground=th["tab_fg"], padding=[10, 5], font=("Segoe UI", 9, "bold"))
        s.map("TNotebook.Tab", background=[("selected", th["tab_active"])], foreground=[("selected", th["tab_active_fg"])])

    def _build_header(self) -> None:
        tk = self.tk
        hdr = self._reg_theme(tk.Frame(self.root, bg="#070a0f", padx=12, pady=7), "hdr")
        hdr.pack(fill=tk.X)
        if self._logo_photo is not None:
            self.logo_lbl = tk.Label(hdr, image=self._logo_photo, bg="#070a0f", cursor="hand2")
        else:
            self.logo_lbl = tk.Label(hdr, text="=^._.^=", fg="#38bdf8", bg="#070a0f", font=("Consolas", 11, "bold"), cursor="hand2", padx=6)
        self._reg_theme(self.logo_lbl, "hdr")
        self.logo_lbl.bind("<Button-1>", lambda _e: self.on_cat_touch())
        self.logo_lbl.pack(side=tk.LEFT, padx=(0, 8))

        self.meow_lbl = tk.Label(hdr, text="", fg="#f2cc60", bg="#070a0f", font=("Consolas", 10, "bold"), padx=0)
        self.meow_lbl.pack(side=tk.LEFT, padx=(0, 6))

        tcol = self._reg_theme(tk.Frame(hdr, bg="#070a0f"), "hdr")
        tcol.pack(side=tk.LEFT)
        self._reg_theme(tk.Label(tcol, text="UCAT GAME STUDIO", fg="#38bdf8", bg="#070a0f", font=("Consolas", 14, "bold")), "hdr_accent").pack(anchor="w")
        self._reg_theme(tk.Label(
            tcol, text="Native x64 Silicon Engine (Zero VM) · v7 Language + UWC · Tilemap & MML · True-RGB Color",
            fg="#7d8590", bg="#070a0f", font=("Segoe UI", 9),
        ), "hdr_muted").pack(anchor="w")

        self._reg_theme(tk.Label(
            hdr, text="  developed by deepdev  ", fg="#040608", bg="#38bdf8",
            font=("Consolas", 9, "bold"), padx=6, pady=3,
        ), "brand_badge").pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_update = tk.Button(
            hdr, text="Update",
            command=lambda: studio.open_update_dialog(self.root, "UCAT Game Studio", "UCATGameStudio.exe", self.filedialog),
            bg="#12386b", fg="#79c0ff", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=9, pady=3, takefocus=0,
        )
        self.btn_update.pack(side=tk.RIGHT, padx=(6, 0))

        self.audio_var = tk.StringVar(value="Sound: ON")
        self.btn_audio = tk.Button(
            hdr, textvariable=self.audio_var, command=self.toggle_audio,
            bg="#10331c", fg="#7ee787", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=8, pady=3, takefocus=0,
        )
        self.btn_audio.pack(side=tk.RIGHT, padx=4)

        self.file_badge_var = tk.StringVar(value="Starship Defender")
        self._reg_theme(tk.Label(
            hdr, textvariable=self.file_badge_var, fg="#e6edf3", bg="#0e131b",
            font=("Consolas", 9), padx=10, pady=4,
        ), "badge").pack(side=tk.RIGHT, padx=6)

    def _build_workspace(self) -> None:
        tk = self.tk
        ttk = self.ttk

        paned = self._reg_theme(tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg="#040608", sashwidth=6, relief=tk.FLAT), "root")
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))
        left = self._reg_theme(tk.Frame(paned, bg="#080b10"), "panel")
        right = self._reg_theme(tk.Frame(paned, bg="#080b10"), "panel")
        paned.add(left, minsize=500)
        paned.add(right, minsize=620)

        # ---- Left Toolbar + Editor + Corrector ----
        tb = self._reg_theme(tk.Frame(left, bg="#0b1017", padx=6, pady=5), "bar")
        tb.pack(fill=tk.X)

        tpl_mb = self._reg_theme(tk.Menubutton(tb, text="Games ▾", bg="#141b26", fg="#e6edf3", relief=tk.FLAT, padx=8, pady=3, font=("Segoe UI", 9, "bold")), "btn_neutral")
        tpl_menu = tk.Menu(tpl_mb, tearoff=0, bg="#080b10", fg="#c9d1d9")
        self._theme_menus.append(tpl_menu)
        for tname in GAME_TEMPLATES:
            tpl_menu.add_command(label=tname, command=lambda n=tname: self.load_template(n))
        tpl_menu.add_separator()
        for label, fname in (
            ("Minecraft (3D Voxel Sandbox + All Controls + FPS)", "minecraft.ucat"),
            ("UCAT v7 Showcase (Structs/Timers/FMT/TRY)", "v7_showcase.ucat"),
            ("Pixel Cat 2D Platformer (v6 Tilemap + MML)", "platformer_v6.ucat"),
            ("Spooky's Mansion (Horror HD)", "spooky_mansion.ucat"),
            ("DOOM E1M1 HD", "doom_ti83ce.ucat"),
            ("TI-83 Snake", "snake_ti83ce.ucat"),
        ):
            fpath = os.path.join(EXAMPLES_DIR, fname)
            if os.path.exists(fpath):
                tpl_menu.add_command(label=label, command=lambda p=fpath: self.load_file(p))
        tpl_mb.configure(menu=tpl_menu)
        tpl_mb.pack(side=tk.LEFT, padx=2)

        for lbl, cmd, bg, fg, role in [
            ("Open", self.open_file, "#141b26", "#e6edf3", "btn_neutral"),
            ("Save", self.save_file, "#141b26", "#e6edf3", "btn_neutral"),
            ("Verify", lambda: self.verify_now(True), "#12386b", "#ffffff", None),
            ("Play (F5)", self.run_with_safety_check, "#164e27", "#ffffff", None),
            ("Pause (F6)", self.toggle_pause, "#4d3308", "#ffffff", None),
            ("Stop", self.stop_vm, "#631b21", "#ffffff", None),
        ]:
            btn_w = tk.Button(
                tb, text=lbl, command=cmd, bg=bg, fg=fg, relief=tk.FLAT,
                padx=7, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
            )
            if role:
                self._reg_theme(btn_w, role)
            btn_w.pack(side=tk.LEFT, padx=2)
        self.btn_silicon = tk.Button(
            tb, text="Native .EXE",
            command=lambda: studio.open_silicon_dialog(
                self.root, lambda: self.editor.get("1.0", "end-1c"), self.filedialog, default_stem="ucat_game"
            ),
            bg="#9a3412", fg="#ffffff", relief=tk.FLAT,
            padx=7, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
        )
        self.btn_silicon.pack(side=tk.LEFT, padx=2)

        self.cursor_var = tk.StringVar(value="Ln 1, Col 1")
        self._reg_theme(tk.Label(tb, textvariable=self.cursor_var, bg="#0b1017", fg="#7d8590", font=("Consolas", 9)), "bar_muted").pack(side=tk.RIGHT, padx=4)

        ed_wrap = self._reg_theme(tk.Frame(left, bg="#040608"), "root")
        ed_wrap.pack(fill=tk.BOTH, expand=True)
        self.line_nums = tk.Text(ed_wrap, width=5, padx=6, pady=6, takefocus=0, border=0, bg="#070a0f", fg="#4d5562", state=tk.DISABLED, font=("Consolas", 11))
        self.line_nums.pack(side=tk.LEFT, fill=tk.Y)
        self.editor = tk.Text(
            ed_wrap, wrap=tk.NONE, undo=True, border=0, padx=8, pady=6,
            bg="#040608", fg="#e6edf3", insertbackground="#38bdf8", selectbackground="#1c3b5e", font=("Consolas", 11),
        )
        self.sc_y = tk.Scrollbar(ed_wrap, orient=tk.VERTICAL, bg="#080b10", command=lambda *a: (self.editor.yview(*a), self.line_nums.yview(*a)))
        self.sc_x = tk.Scrollbar(left, orient=tk.HORIZONTAL, bg="#080b10", command=self.editor.xview)
        self.editor.configure(yscrollcommand=lambda *a: (self.sc_y.set(*a), self.line_nums.yview_moveto(a[0])), xscrollcommand=self.sc_x.set)
        self.sc_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.sc_x.pack(fill=tk.X)

        for tag, col, bold in [
            ("syn_comment", "#545d68", False), ("syn_string", "#a5d6ff", False),
            ("syn_dir", "#d2a8ff", True), ("syn_label", "#f2cc60", True),
            ("syn_kw", "#ff7b72", True), ("syn_reg", "#79c0ff", True),
            ("syn_num", "#7ee787", False), ("syn_loop", "#ffa657", True), ("syn_sys", "#f778ba", True),
        ]:
            self.editor.tag_configure(tag, foreground=col, font=("Consolas", 11, "bold" if bold else "normal"))
        self.editor.tag_configure("err_line", background="#361116")

        self.corrector_bar = self._reg_theme(tk.Frame(left, bg="#0b1017", padx=6, pady=4), "bar")
        self.corrector_bar.pack(fill=tk.X)
        corr_top = self._reg_theme(tk.Frame(self.corrector_bar, bg="#0b1017"), "bar")
        corr_top.pack(fill=tk.X)
        tk.Label(corr_top, text="Helper", bg="#3b2069", fg="#f0f6fc", font=("Consolas", 8, "bold"), padx=5, pady=1).pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_hint_var = tk.StringVar(value="")
        self._reg_theme(tk.Label(corr_top, textvariable=self.corrector_hint_var, bg="#0b1017", fg="#79c0ff", font=("Segoe UI", 8, "bold")), "bar_accent").pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_pills = self._reg_theme(tk.Frame(corr_top, bg="#0b1017"), "bar")
        self.corrector_pills.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.btn_autofix = tk.Button(corr_top, text="Auto-Fix", command=self.apply_autofix, bg="#631b21", fg="#ffffff", relief=tk.FLAT, padx=7, pady=1, font=("Consolas", 8, "bold"), takefocus=0)
        self.corrector_detail_var = tk.StringVar(value="Shortcuts: Ctrl+Space or Tab accepts top pill; use Search Cmd on right.")
        self._reg_theme(tk.Label(
            self.corrector_bar, textvariable=self.corrector_detail_var, bg="#0b1017", fg="#7d8590",
            font=("Segoe UI", 8), anchor="w", justify=tk.LEFT, wraplength=600,
        ), "bar_muted").pack(fill=tk.X, pady=(2, 0))

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(left, textvariable=self.status_var, anchor="w", padx=10, pady=6, bg="#080b10", fg="#3fb950", font=("Consolas", 10, "bold"))
        self.status_lbl.pack(fill=tk.X)

        # ---- Right Pane: Large PC Game Viewport + Studio Tabs ----
        vp_box = tk.Frame(right, bg="#020305", bd=2, relief=tk.RIDGE, padx=8, pady=6)
        vp_box.pack(fill=tk.X, padx=6, pady=(4, 2))

        vp_top = tk.Frame(vp_box, bg="#020305")
        vp_top.pack(fill=tk.X)
        self.vp_title_var = tk.StringVar(value="PC TRUE-RGB VIEWPORT (480x360)")
        tk.Label(vp_top, text="PC GAME", bg="#0e2c44", fg="#38bdf8", font=("Consolas", 8, "bold"), padx=6, pady=1).pack(side=tk.LEFT, padx=(0, 6))
        tk.Label(vp_top, textvariable=self.vp_title_var, bg="#020305", fg="#c9d1d9", font=("Consolas", 9, "bold")).pack(side=tk.LEFT)
        self.fps_var = tk.StringVar(value="FRAMES: 0")
        tk.Label(vp_top, textvariable=self.fps_var, bg="#020305", fg="#3fb950", font=("Consolas", 9, "bold")).pack(side=tk.RIGHT)
        tk.Checkbutton(
            vp_top, text="HD 640x360 DOOM", variable=self.hd_doom,
            bg="#020305", fg="#f2cc60", selectcolor="#080b10", activebackground="#020305", font=("Consolas", 8),
        ).pack(side=tk.RIGHT, padx=8)

        self.canvas = tk.Canvas(
            vp_box, width=480, height=360, bg="#05080d",
            highlightthickness=2, highlightbackground="#161f2c",
        )
        self.canvas.pack(pady=(4, 2))
        self.canvas_img_id = self.canvas.create_image(0, 0, anchor=tk.NW)

        self.input_hud_var = tk.StringVar(value="Click game viewport to capture Full Keyboard + Mouse X/Y/Click (F5 to Play)")
        tk.Label(vp_box, textvariable=self.input_hud_var, bg="#020305", fg="#58a6ff", font=("Consolas", 8, "bold")).pack(anchor="w")

        self.banner_var = tk.StringVar(value="")
        tk.Label(vp_box, textvariable=self.banner_var, bg="#020305", fg="#7ee787", font=("Consolas", 8)).pack(anchor="w")

        # Studio Bottom Notebook
        # ---- Command Search Bar ----
        search_bar = self._reg_theme(tk.Frame(right, bg="#0b1017", padx=6, pady=4), "bar")
        search_bar.pack(fill=tk.X, padx=6, pady=(2, 0))
        self._reg_theme(tk.Label(
            search_bar, text="Search Cmd:", bg="#0b1017", fg="#58a6ff", font=("Consolas", 9, "bold"),
        ), "bar_accent").pack(side=tk.LEFT, padx=(0, 6))
        self.cmd_search_entry = tk.Entry(
            search_bar, textvariable=self.cmd_search_var, bg="#040608", fg="#e6edf3",
            insertbackground="#58a6ff", relief=tk.FLAT, font=("Consolas", 9),
        )
        self.cmd_search_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, ipady=3)
        self.cmd_search_entry.bind("<KeyRelease>", lambda _e: self.render_cmd_search(focus_tab=True))
        self.cmd_search_entry.bind("<Return>", lambda _e: self.render_cmd_search(focus_tab=True))
        self._reg_theme(self.cmd_search_entry, "editor_box")
        tk.Button(
            search_bar, text="Find", command=lambda: self.render_cmd_search(focus_tab=True),
            bg="#12386b", fg="#ffffff", relief=tk.FLAT, font=("Consolas", 8, "bold"), padx=8, pady=2, takefocus=0,
        ).pack(side=tk.LEFT, padx=(6, 2))
        self._reg_theme(tk.Button(
            search_bar, text="Clear", command=lambda: (self.cmd_search_var.set(""), self.render_cmd_search(focus_tab=True)),
            bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 8), padx=7, pady=2, takefocus=0,
        ), "btn_neutral").pack(side=tk.LEFT)

        self.nb = ttk.Notebook(right)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)
        self.tab_studio = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_console = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_verify = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_docs = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_settings = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.nb.add(self.tab_studio, text="Palette & Synth")
        self.nb.add(self.tab_console, text="#screen & Keys")
        self.nb.add(self.tab_verify, text="Verifier & Stats")
        self.nb.add(self.tab_docs, text="Cmd Search & Docs")
        self.nb.add(self.tab_settings, text="Settings")

        # Tab 1: Palette Swatches + Custom RGB + Sound FX Pad
        pal_frm = self._reg_theme(tk.Frame(self.tab_studio, bg="#080b10", padx=8, pady=6), "panel")
        pal_frm.pack(fill=tk.X, padx=4, pady=4)
        self._reg_theme(tk.Label(pal_frm, text="Click any Color Swatch to insert #color(name) at cursor:", bg="#080b10", fg="#c9d1d9", font=("Segoe UI", 9, "bold")), "panel_text").pack(anchor="w", pady=(0, 4))
        sw_grid = self._reg_theme(tk.Frame(pal_frm, bg="#080b10"), "panel")
        sw_grid.pack(fill=tk.X)
        col_i = 0
        row_i = 0
        for cname, rgb in ucat.COLOR_PRESETS.items():
            if cname == "grey":
                continue
            hexc = f"#{rgb[0]:02x}{rgb[1]:02x}{rgb[2]:02x}"
            lum = 0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]
            fg_t = "#000000" if lum > 135 else "#ffffff"
            tk.Button(
                sw_grid, text=cname, width=8, bg=hexc, fg=fg_t, relief=tk.FLAT,
                font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda n=cname: self._insert_snippet(f"#color({n})\n"),
            ).grid(row=row_i, column=col_i, padx=2, pady=2)
            col_i += 1
            if col_i >= 9:
                col_i = 0
                row_i += 1

        rgb_row = tk.Frame(pal_frm, bg="#080b10", pady=4)
        rgb_row.pack(fill=tk.X)
        self.rgb_preview = tk.Label(rgb_row, text=" RGB ", bg="#38bdf8", fg="#000000", font=("Consolas", 9, "bold"), padx=8)
        self.rgb_preview.pack(side=tk.LEFT, padx=(0, 6))
        for ch_lbl, var, col_fg in (("R", self.rgb_r, "#ff7b72"), ("G", self.rgb_g, "#7ee787"), ("B", self.rgb_b, "#79c0ff")):
            tk.Label(rgb_row, text=ch_lbl, bg="#080b10", fg=col_fg, font=("Consolas", 9, "bold")).pack(side=tk.LEFT)
            tk.Scale(
                rgb_row, from_=0, to=255, orient=tk.HORIZONTAL, variable=var, length=85,
                showvalue=False, bg="#080b10", troughcolor="#040608", highlightthickness=0,
                command=lambda _v: self._refresh_rgb_preview(),
            ).pack(side=tk.LEFT, padx=(2, 6))
        tk.Button(
            rgb_row, text="Insert #rgb()",
            command=lambda: self._insert_snippet(f"#rgb({self.rgb_r.get()}, {self.rgb_g.get()}, {self.rgb_b.get()})\n"),
            bg="#12386b", fg="#ffffff", relief=tk.FLAT, font=("Consolas", 8, "bold"), padx=8, takefocus=0,
        ).pack(side=tk.LEFT, padx=4)

        sfx_frm = tk.Frame(self.tab_studio, bg="#080b10", padx=8, pady=6)
        sfx_frm.pack(fill=tk.BOTH, expand=True, padx=4, pady=(0, 4))
        tk.Label(sfx_frm, text="Synth Audio Studio (Audition SFX & Insert #sfx / #mus):", bg="#080b10", fg="#c9d1d9", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(0, 4))
        sfx_grid = tk.Frame(sfx_frm, bg="#080b10")
        sfx_grid.pack(fill=tk.X)
        for idx, (sid, sname) in enumerate(ucat.UcatAudioEngine.SFX_NAMES.items()):
            tk.Button(
                sfx_grid, text=f"{sid}:{sname.split('/')[0].strip()}", width=13, bg="#141b26", fg="#f2cc60",
                relief=tk.FLAT, font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda i=sid: (self.audio.play_sfx(i), self._insert_snippet(f"#sfx({i})\n")),
            ).grid(row=idx // 4, column=idx % 4, padx=2, pady=2)
        mus_row = tk.Frame(sfx_frm, bg="#080b10", pady=4)
        mus_row.pack(fill=tk.X)
        for tid in (1, 2, 3):
            tk.Button(
                mus_row, text=f"Music #{tid}", bg="#3b2069", fg="#ffffff", relief=tk.FLAT, padx=8,
                font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda t=tid: (self.audio.play_music(t), self._insert_snippet(f"#mus({t})\n")),
            ).pack(side=tk.LEFT, padx=2)
        tk.Button(
            mus_row, text="Stop Music (#mus(0))", bg="#631b21", fg="#ffffff", relief=tk.FLAT, padx=8,
            font=("Consolas", 8, "bold"), takefocus=0, command=self.audio.stop_music,
        ).pack(side=tk.LEFT, padx=4)

        # Tab 2: Console & Keys
        self.console_txt = tk.Text(self.tab_console, bg="#040608", fg="#7ee787", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.console_txt.pack(fill=tk.BOTH, expand=True)
        self.console_txt.tag_configure("SCREEN", foreground="#7ee787")
        self.console_txt.tag_configure("SYS", foreground="#d2a8ff")
        self.console_txt.tag_configure("WARN", foreground="#d29922", font=("Consolas", 10, "bold"))
        self.console_txt.tag_configure("ERR", foreground="#ff7b72")

        # Tab 3: Verifier
        self.verify_txt = tk.Text(self.tab_verify, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.verify_txt.pack(fill=tk.BOTH, expand=True)
        self.verify_txt.tag_configure("PASS", foreground="#3fb950", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("ERROR", foreground="#ff7b72", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("WARN", foreground="#d29922")
        self.verify_txt.tag_configure("INFO", foreground="#79c0ff")

        # Tab 4: Command Search & Quick Reference
        doc_hdr = self._reg_theme(tk.Frame(self.tab_docs, bg="#080b10", padx=8, pady=5), "panel")
        doc_hdr.pack(fill=tk.X)
        self._reg_theme(tk.Label(
            doc_hdr, textvariable=self.search_summary_var, bg="#080b10", fg="#7ee787", font=("Consolas", 9, "bold"),
        ), "panel_detail").pack(anchor="w")
        self.search_insert_bar = self._reg_theme(tk.Frame(doc_hdr, bg="#080b10"), "panel")
        self.search_insert_bar.pack(fill=tk.X, pady=(4, 0))
        self.docs_txt = tk.Text(self.tab_docs, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6, wrap=tk.WORD)
        self.docs_txt.pack(fill=tk.BOTH, expand=True)
        self.docs_txt.tag_configure("CMD_HDR", foreground="#58a6ff", font=("Consolas", 10, "bold"))
        self.docs_txt.tag_configure("CMD_SYN", foreground="#d2a8ff", font=("Consolas", 9, "bold"))
        self.docs_txt.tag_configure("CMD_OUT", foreground="#7ee787", font=("Consolas", 9, "bold"))
        self.docs_txt.tag_configure("CMD_DESC", foreground="#c9d1d9", font=("Segoe UI", 9))
        self.docs_txt.tag_configure("CMD_EX", foreground="#f2cc60", font=("Consolas", 9))
        self.docs_txt.tag_configure("CMD_DID", foreground="#ffa657", font=("Consolas", 10, "bold"))
        self.render_cmd_search(focus_tab=False)

        # Tab 5: Settings & Theme Switcher
        self.settings_box = self._reg_theme(tk.Frame(self.tab_settings, bg="#080b10", padx=12, pady=10), "panel")
        self.settings_box.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self._reg_theme(tk.Label(
            self.settings_box, text="Appearance & Theme", bg="#080b10", fg="#38bdf8", font=("Consolas", 11, "bold"),
        ), "panel_accent").pack(anchor="w", pady=(0, 6))

        th_grid = self._reg_theme(tk.Frame(self.settings_box, bg="#080b10"), "panel")
        th_grid.pack(fill=tk.X, pady=(0, 10))
        for ti, (tname, tpalette) in enumerate(studio.STUDIO_THEMES.items()):
            tb_btn = tk.Button(
                th_grid, text=tname, width=19,
                bg=tpalette["btn_bg"], fg=tpalette["accent"],
                activebackground=tpalette["btn_active"], activeforeground=tpalette["fg"],
                relief=tk.RIDGE, bd=2, font=("Consolas", 9, "bold"), takefocus=0,
                command=lambda tn=tname: self.apply_theme(tn),
            )
            tb_btn.grid(row=ti // 3, column=ti % 3, padx=4, pady=4, sticky="ew")
            self.theme_buttons[tname] = tb_btn

        fnt_row = self._reg_theme(tk.Frame(self.settings_box, bg="#080b10"), "panel")
        fnt_row.pack(fill=tk.X, pady=(4, 10))
        self._reg_theme(tk.Label(
            fnt_row, text="Editor Font Size:", bg="#080b10", fg="#c9d1d9", font=("Consolas", 9, "bold"),
        ), "panel_text").pack(side=tk.LEFT, padx=(0, 8))
        for lbl_s, delta in (("A-", -1), ("A+", 1)):
            self._reg_theme(tk.Button(
                fnt_row, text=lbl_s, command=lambda d=delta: self.set_font_size(self.editor_font_size + d),
                bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=9, pady=2, takefocus=0,
            ), "btn_neutral").pack(side=tk.LEFT, padx=3)
        self._reg_theme(tk.Label(
            fnt_row, textvariable=self.font_size_var, bg="#080b10", fg="#7ee787", font=("Consolas", 9, "bold"), padx=6,
        ), "panel_detail").pack(side=tk.LEFT)

        self._reg_theme(tk.Label(
            self.settings_box, text="Safety & Interactive Controls", bg="#080b10", fg="#38bdf8", font=("Consolas", 11, "bold"),
        ), "panel_accent").pack(anchor="w", pady=(4, 4))
        self.chk_warn_run = tk.Checkbutton(
            self.settings_box,
            text="Warn before running ('ALWAYS DOUBLE CHECK YOUR WORK, SAVE YOUR PROGRESS...')",
            variable=self.warn_before_run_var,
            bg="#080b10", fg="#e6edf3", selectcolor="#040608", activebackground="#080b10",
            font=("Segoe UI", 9),
        )
        self.chk_warn_run.pack(anchor="w", pady=3)

        fun_row = self._reg_theme(tk.Frame(self.settings_box, bg="#080b10"), "panel")
        fun_row.pack(fill=tk.X, pady=(8, 4))
        tk.Button(
            fun_row, text="Touch Cat Logo (Meow!)", command=self.on_cat_touch,
            bg="#3b2069", fg="#f2cc60", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=10, pady=4, takefocus=0,
        ).pack(side=tk.LEFT, padx=(0, 8))
        self._reg_theme(tk.Button(
            fun_row, text="Reset Defaults", command=lambda: (self.apply_theme("Obsidian Dark"), self.set_font_size(11), self.warn_before_run_var.set(True)),
            bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 9), padx=10, pady=4, takefocus=0,
        ), "btn_neutral").pack(side=tk.LEFT)

        self.PPM_MONO_HDR = f"P6\n{ucat.UCAT_DISP_W} {ucat.UCAT_DISP_H}\n255\n".encode("ascii")
        self.PC_MONO_LUT = studio.UcatStudioApp._build_mono_lut((5, 8, 13), (56, 189, 248))

    def _refresh_rgb_preview(self) -> None:
        r, g, b = self.rgb_r.get(), self.rgb_g.get(), self.rgb_b.get()
        hexc = f"#{r:02x}{g:02x}{b:02x}"
        fg = "#000000" if (0.299 * r + 0.587 * g + 0.114 * b) > 135 else "#ffffff"
        self.rgb_preview.configure(bg=hexc, fg=fg, text=f"{r},{g},{b}")

    def _insert_snippet(self, text: str) -> None:
        self.editor.insert("insert", text)
        self.editor.focus_set()
        self._on_editor_change()

    def toggle_audio(self) -> None:
        self.audio.muted = not self.audio.muted
        if self.audio.muted:
            self.audio.stop_music()
        self.audio_var.set("Sound: MUTE" if self.audio.muted else "Sound: ON")
        self.btn_audio.configure(bg="#4d1f24" if self.audio.muted else "#10331c", fg="#ff7b72" if self.audio.muted else "#7ee787")

    def _bind_events(self) -> None:
        self.editor.bind("<Button-1>", lambda _e: self.set_play_focus(False))
        self.editor.bind("<KeyRelease>", self._on_editor_change)
        self.editor.bind("<ButtonRelease-1>", lambda _e: self._update_corrector())
        self.editor.bind("<Tab>", self._on_editor_tab)
        self.editor.bind("<Control-space>", lambda _e: (self._accept_first_suggestion(), "break")[1])
        self.editor.bind("<Tab>", self._on_editor_tab)
        self.root.bind("<Control-space>", lambda _e: (self._accept_first_suggestion(), "break")[1])

        def _update_ptr(ev) -> None:
            if self.vm is None:
                return
            cw = max(1, int(self.canvas.cget("width")))
            ch = max(1, int(self.canvas.cget("height")))
            lw = ucat.UCAT_DISP_CW if self.vm.color_mode else ucat.UCAT_DISP_W
            lh = ucat.UCAT_DISP_CH if self.vm.color_mode else ucat.UCAT_DISP_H
            self.vm.mouse_x = max(0, min(lw - 1, int(ev.x * lw / cw)))
            self.vm.mouse_y = max(0, min(lh - 1, int(ev.y * lh / ch)))

        def _press(ev, kid: int) -> None:
            self.set_play_focus(True)
            _update_ptr(ev)
            if self.vm is not None:
                self.vm.keys[kid] = True
                self.vm.latched_keys[kid] = True
                self.vm.last_key = kid

        def _rel(ev, kid: int) -> None:
            _update_ptr(ev)
            if self.vm is not None:
                self.vm.keys[kid] = False

        self.canvas.bind("<Motion>", _update_ptr)
        self.canvas.bind("<ButtonPress-1>", lambda e: _press(e, ucat.KEYS["click"]))
        self.canvas.bind("<ButtonRelease-1>", lambda e: _rel(e, ucat.KEYS["click"]))
        self.canvas.bind("<ButtonPress-2>", lambda e: _press(e, ucat.KEYS["mclick"]))
        self.canvas.bind("<ButtonRelease-2>", lambda e: _rel(e, ucat.KEYS["mclick"]))
        self.canvas.bind("<ButtonPress-3>", lambda e: _press(e, ucat.KEYS["rclick"]))
        self.canvas.bind("<ButtonRelease-3>", lambda e: _rel(e, ucat.KEYS["rclick"]))
        self.canvas.bind("<MouseWheel>", lambda e: _press(e, ucat.KEYS["wheelup"] if getattr(e, "delta", 0) > 0 else ucat.KEYS["wheeldown"]))
        self.canvas.bind("<Button-4>", lambda e: _press(e, ucat.KEYS["wheelup"]))
        self.canvas.bind("<Button-5>", lambda e: _press(e, ucat.KEYS["wheeldown"]))

        self.tk_keymap = studio.build_full_tk_keymap()
        self.root.bind_all("<KeyPress>", self._on_key_down)
        self.root.bind_all("<KeyRelease>", self._on_key_up)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def set_play_focus(self, active: bool) -> None:
        self.play_focus = bool(active)
        if self.play_focus:
            self.canvas.focus_set()
            self.canvas.configure(highlightbackground="#38bdf8")
        else:
            self.canvas.configure(highlightbackground="#161f2c")

    def _apply_suggestion(self, replacement: str, replace_len: int, cursor_back: int) -> None:
        if replace_len > 0:
            self.editor.delete(f"insert-{replace_len}c", "insert")
        self.editor.insert("insert", replacement)
        if cursor_back > 0:
            self.editor.mark_set("insert", f"insert-{cursor_back}c")
        self.editor.focus_set()
        self._on_editor_change()

    def _accept_first_suggestion(self) -> None:
        if self.corrector_first_item is not None:
            _lbl, rep, rlen, back, _desc = self.corrector_first_item
            self._apply_suggestion(rep, rlen, back)

    def on_cat_touch(self) -> None:
        self.meow_count += 1
        self.audio.play_meow()
        self.meow_lbl.configure(text="Meow! =^._.^=", bg="#3b2069", fg="#f2cc60", padx=8, pady=2)
        if self._meow_job is not None:
            try:
                self.root.after_cancel(self._meow_job)
            except Exception:
                pass
        def _clear_meow() -> None:
            self._meow_job = None
            try:
                t = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
                self.meow_lbl.configure(text="", bg=t["hdr_bg"], padx=0)
            except Exception:
                pass
        self._meow_job = self.root.after(1500, _clear_meow)

    def render_cmd_search(self, focus_tab: bool = False) -> None:
        tk = self.tk
        q = self.cmd_search_var.get()
        did, hits = studio.search_command_catalog(q)
        for ch in self.search_insert_bar.winfo_children():
            ch.destroy()
        th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
        for it in hits[:5]:
            tk.Button(
                self.search_insert_bar,
                text=f"+ {str(it['name']).split('/')[0].strip()[:20]}",
                bg=th["btn_bg"], fg=th["accent"], activebackground=th["btn_active"], activeforeground=th["fg"],
                relief=tk.FLAT, padx=6, pady=1, font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda ins=str(it["insert"]), bk=int(it["back"]): self._apply_suggestion(ins, 0, bk),  # type: ignore[arg-type]
            ).pack(side=tk.LEFT, padx=2)
        if q.strip():
            msg = f"Found {len(hits)} command(s) for '{q.strip()}'"
            if did:
                msg = f"Did you mean '{did}'?  |  {msg}"
        else:
            msg = f"All {len(studio.COMMAND_CATALOG)} UCAT Commands (type in Search Cmd above to filter)"
        self.search_summary_var.set(msg)

        self.docs_txt.configure(state=tk.NORMAL)
        self.docs_txt.delete("1.0", tk.END)
        if did:
            self.docs_txt.insert(tk.END, f"Did you mean: {did} ?\n\n", "CMD_DID")
        if not hits:
            self.docs_txt.insert(tk.END, f"No commands matched '{q}'. Try keywords like: screen, sprite, tilemap, uwc, for, rgb, sound.\n\n", "CMD_DESC")
        else:
            for item in hits[:18]:
                self.docs_txt.insert(tk.END, f"{item['name']}   ", "CMD_HDR")
                self.docs_txt.insert(tk.END, f"[{item['category']}]\n", "CMD_DESC")
                self.docs_txt.insert(tk.END, f"  Syntax : {item['syntax']}\n", "CMD_SYN")
                self.docs_txt.insert(tk.END, f"  Output : {item['expected_output']}\n", "CMD_OUT")
                self.docs_txt.insert(tk.END, f"  Does   : {item['description']}\n", "CMD_DESC")
                ex = str(item["example"]).replace("\n", "   ")
                self.docs_txt.insert(tk.END, f"  Example: {ex}\n\n", "CMD_EX")
        if not q.strip():
            self.docs_txt.insert(tk.END, "\n" + studio.QUICK_REF_TEXT, "CMD_DESC")
        self.docs_txt.configure(state=tk.DISABLED)
        if focus_tab:
            self.nb.select(self.tab_docs)

    def apply_theme(self, theme_name: str) -> None:
        if theme_name not in studio.STUDIO_THEMES:
            return
        self.current_theme = theme_name
        self.theme_var.set(theme_name)
        th = studio.STUDIO_THEMES[theme_name]
        fs = self.editor_font_size
        self.font_size_var.set(f"{fs} pt")
        self.root.configure(bg=th["root_bg"])
        self._configure_styles()

        role_bg = {
            "root": th["root_bg"], "panel": th["panel_bg"], "panel_text": th["panel_bg"],
            "panel_accent": th["panel_bg"], "panel_detail": th["panel_bg"],
            "bar": th["bar_bg"], "bar_muted": th["bar_bg"], "bar_accent": th["bar_bg"],
            "hdr": th["hdr_bg"], "hdr_accent": th["hdr_bg"], "hdr_muted": th["hdr_bg"],
            "brand_badge": th["accent"], "badge": th["btn_bg"],
            "btn_neutral": th["btn_bg"], "editor_box": th["ed_bg"],
        }
        role_fg = {
            "panel_text": th["text_fg"], "panel_accent": th["accent"],
            "panel_detail": th["detail_fg"], "bar_muted": th["muted"], "bar_accent": th["accent"],
            "hdr_accent": th["accent"], "hdr_muted": th["muted"], "brand_badge": th["accent_fg"],
            "badge": th["fg"], "btn_neutral": th["btn_fg"], "editor_box": th["ed_fg"],
        }
        for w, role in self._theme_targets:
            try:
                if role in role_bg:
                    w.configure(bg=role_bg[role])
                if role in role_fg:
                    w.configure(fg=role_fg[role])
                if role == "btn_neutral":
                    w.configure(activebackground=th["btn_active"], activeforeground=th["fg"])
                if role == "editor_box":
                    w.configure(insertbackground=th["ed_cursor"])
            except Exception:
                pass
        for m in self._theme_menus:
            try:
                m.configure(bg=th["panel_bg"], fg=th["text_fg"], activebackground=th["btn_active"], activeforeground=th["fg"])
            except Exception:
                pass

        self.line_nums.configure(bg=th["gutter_bg"], fg=th["gutter_fg"], font=("Consolas", fs))
        self.editor.configure(
            bg=th["ed_bg"], fg=th["ed_fg"], insertbackground=th["ed_cursor"],
            selectbackground=th["ed_sel"], font=("Consolas", fs),
        )
        self.sc_y.configure(bg=th["panel_bg"], troughcolor=th["trough"])
        self.sc_x.configure(bg=th["panel_bg"], troughcolor=th["trough"])
        for tag, key, bold in [
            ("syn_comment", "syn_comment", False), ("syn_string", "syn_string", False),
            ("syn_dir", "syn_dir", True), ("syn_label", "syn_label", True),
            ("syn_kw", "syn_kw", True), ("syn_reg", "syn_reg", True),
            ("syn_num", "syn_num", False), ("syn_loop", "syn_loop", True), ("syn_sys", "syn_sys", True),
        ]:
            self.editor.tag_configure(tag, foreground=th[key], font=("Consolas", fs, "bold" if bold else "normal"))
        self.editor.tag_configure("err_line", background=th["err_line"])

        for tw in (self.console_txt, self.verify_txt, self.docs_txt):
            tw.configure(bg=th["ed_bg"], fg=th["text_fg"])
        self.verify_txt.tag_configure("PASS", foreground=th["ok_fg"])
        self.verify_txt.tag_configure("ERROR", foreground=th["err_fg"])
        self.verify_txt.tag_configure("WARN", foreground=th["warn_fg"])
        self.verify_txt.tag_configure("INFO", foreground=th["accent"])
        self.console_txt.tag_configure("SCREEN", foreground=th["detail_fg"])
        self.console_txt.tag_configure("WARN", foreground=th["warn_fg"])
        self.console_txt.tag_configure("ERR", foreground=th["err_fg"])
        self.docs_txt.tag_configure("CMD_HDR", foreground=th["accent"])
        self.docs_txt.tag_configure("CMD_SYN", foreground=th["syn_dir"])
        self.docs_txt.tag_configure("CMD_OUT", foreground=th["detail_fg"])
        self.docs_txt.tag_configure("CMD_DESC", foreground=th["text_fg"])
        self.docs_txt.tag_configure("CMD_EX", foreground=th["syn_label"])
        self.docs_txt.tag_configure("CMD_DID", foreground=th["syn_loop"])

        try:
            self.chk_warn_run.configure(bg=th["panel_bg"], fg=th["fg"], selectcolor=th["ed_bg"], activebackground=th["panel_bg"])
            if not self._meow_job:
                self.meow_lbl.configure(bg=th["hdr_bg"])
            for tname, btn in self.theme_buttons.items():
                btn.configure(relief=self.tk.SUNKEN if tname == theme_name else self.tk.RIDGE, bd=3 if tname == theme_name else 1)
        except Exception:
            pass
        self._update_corrector()
        self.render_cmd_search(focus_tab=False)

    def set_font_size(self, size: int) -> None:
        fs = max(9, min(16, int(size)))
        self.editor_font_size = fs
        self.font_size_var.set(f"{fs} pt")
        self.apply_theme(self.current_theme)

    def run_with_safety_check(self) -> None:
        if self.warn_before_run_var.get():
            th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
            if not studio.confirm_pre_run_warning(self.root, save_cb=self.save_file, theme=th):
                return
        self.compile_and_run()

    def _on_editor_tab(self, _ev=None) -> Optional[str]:
        import re
        lb = self.editor.get("insert linestart", "insert")
        if self.last_help.get("did_you_mean") or re.search(
            r"(?:#[A-Za-z0-9_]*|IUC\(\s*[A-Za-z0-9_]*|#color\(\s*[A-Za-z]*|J\(\s*[A-Za-z0-9_]*|[A-Za-z0-9_]\.[A-Za-z0-9_]*)$",
            lb,
        ):
            self._accept_first_suggestion()
            return "break"
        return None

    def _update_corrector(self) -> None:
        tk = self.tk
        lb = self.editor.get("insert linestart", "insert")
        full_ln = self.editor.get("insert linestart", "insert lineend")
        src = self.editor.get("1.0", "end-1c")
        err = self.last_report.error if (self.last_report is not None and not self.last_report.ok) else None
        help_res = studio.suggest_code_help(lb, src, error=err, full_line=full_ln)
        self.last_help = help_res
        hint = str(help_res.get("banner") or "")
        detail = str(help_res.get("detail") or "")
        items = list(help_res.get("pills") or [])
        self.corrector_hint_var.set(hint)
        self.corrector_detail_var.set(detail)
        self.corrector_first_item = items[0] if items else None
        for ch in self.corrector_pills.winfo_children():
            ch.destroy()
        th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
        did = help_res.get("did_you_mean")
        for idx_p, (lbl, rep, rlen, back, _desc) in enumerate(items[:6]):
            hi = (idx_p == 0 and bool(did)) or (lbl in ("screenti83", "screenpc"))
            tk.Button(
                self.corrector_pills, text=lbl,
                bg="#12386b" if hi else th["btn_bg"],
                fg="#7ee787" if hi else th["btn_fg"],
                relief=tk.FLAT, padx=6, pady=1, font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda r=rep, rl=rlen, bk=back: self._apply_suggestion(r, rl, bk),
            ).pack(side=tk.LEFT, padx=2)

    def apply_autofix(self) -> None:
        if not self.autofix_payload:
            return
        _lbl, patched = self.autofix_payload
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", patched)
        self._refresh_lines()
        self.verify_now(False)

    def _refresh_lines(self) -> None:
        import re
        tk = self.tk
        txt = self.editor.get("1.0", "end-1c")
        total = max(1, txt.count("\n") + 1)
        self.line_nums.configure(state=tk.NORMAL)
        self.line_nums.delete("1.0", tk.END)
        self.line_nums.insert("1.0", "\n".join(str(i) for i in range(1, total + 1)))
        self.line_nums.configure(state=tk.DISABLED)
        for tag in ("syn_comment", "syn_string", "syn_dir", "syn_label", "syn_kw", "syn_reg", "syn_num", "syn_loop", "syn_sys"):
            self.editor.tag_remove(tag, "1.0", tk.END)
        rules = [
            ("syn_loop", r"\(\(|\)\)"),
            ("syn_dir", studio.UcatStudioApp.SYNTAX_DIR),
            ("syn_sys", r"#[A-Za-z_][A-Za-z0-9_]*"),
            ("syn_label", r"@(?:end|[A-Za-z][A-Za-z0-9_]*)\b"),
            ("syn_reg", r"\b[NXYZ]\b"),
            ("syn_kw", studio.UcatStudioApp.SYNTAX_KW),
            ("syn_num", r"\b\d+(?:\.\d+)?\b"),
            ("syn_string", r'"(?:\\.|[^"\\])*"'),
            ("syn_comment", r"_[^_]*_"),
        ]
        for tag, pat in rules:
            for m in re.finditer(pat, txt):
                self.editor.tag_add(tag, f"1.0+{m.start()}c", f"1.0+{m.end()}c")

    def _on_editor_change(self, _ev=None) -> None:
        ln, col = self.editor.index("insert").split(".")
        self.cursor_var.set(f"Ln {ln}, Col {int(col) + 1}")
        self._refresh_lines()
        self._update_corrector()
        if self.check_job is not None:
            self.root.after_cancel(self.check_job)
        self.check_job = self.root.after(260, lambda: self.verify_now(False))

    def verify_now(self, focus_tab: bool = True) -> Optional[ucat.UcatProgram]:
        tk = self.tk
        self.editor.tag_remove("err_line", "1.0", tk.END)
        src = self.editor.get("1.0", "end-1c")
        rep = studio.verify_ucat_program(src)
        self.last_report = rep
        self._update_corrector()
        th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
        self.verify_txt.configure(state=tk.NORMAL)
        self.verify_txt.delete("1.0", tk.END)
        if not rep.ok and rep.error is not None:
            e = rep.error
            exp = studio.explain_error_thoroughly(src, e)
            self.autofix_payload = studio.compute_autofix(src, e)
            if self.autofix_payload:
                self.btn_autofix.configure(text=f"Fix: {self.autofix_payload[0]}")
                self.btn_autofix.pack(side=tk.RIGHT, padx=(6, 0))
            else:
                self.btn_autofix.pack_forget()
            self.status_lbl.configure(fg=th["err_fg"], bg=th["err_bg"])
            dym = f" -> Did you mean '{exp['did_you_mean']}'?" if exp.get("did_you_mean") else ""
            self.status_var.set(f"FAIL [Line {e.line}, Col {e.col}] {e.code}: {e.message}{dym}")
            self.editor.tag_add("err_line", f"{e.line}.0", f"{e.line}.end+1c")
            self.verify_txt.insert(tk.END, f"FAIL [{e.code}] L{e.line}:{e.col}\n{e.message}\n\n", "ERROR")
            self.verify_txt.insert(tk.END, f"HELPER: {exp['short_title']}\n{exp['detail']}\n", "WARN")
            self.verify_txt.configure(state=tk.DISABLED)
            if focus_tab:
                self.nb.select(self.tab_verify)
            return None
        self.autofix_payload = None
        self.btn_autofix.pack_forget()
        st = rep.stats
        self.status_lbl.configure(fg=th["ok_fg"], bg=th["ok_bg"])
        self.status_var.set(f"GAME READY | Code: {st['code_bytes']} B | Arrays: {st['array_pool_used']} floats | Labels: {st['labels']}")
        self.verify_txt.insert(tk.END, f"VERIFIED OK ({st['code_bytes']} bytes bytecode, {st['instructions']} ops)\n", "PASS")
        self.verify_txt.configure(state=tk.DISABLED)
        return rep.prog

    def render_vm_ui(self) -> None:
        tk = self.tk
        vm = self.vm
        if vm is None:
            return
        self.audio.handle_vm_audio(vm)
        self.canvas.delete("screen_text")

        has_color = bool(vm.color_mode and vm.display_cfb is not None)
        has_mono_px = any(vm.display_fb)
        if has_color:
            use_true_rgb = vm.pc_rgb_mode and (vm.display_rgb_fb is not None)
            if vm.hd_mode:
                arr = vm.display_rgb_fb if use_true_rgb else vm._pack.PLAYPAL_RGB[vm.display_cfb]
                cw, ch = 560, 315
                title = "PC HD TRUE-RGB PPU" if getattr(vm, "ppu_pack", 0) >= 1 else "PC HD DOOM WIDESCREEN"
                self.vp_title_var.set(f"{title} ({arr.shape[1]}x{arr.shape[0]} -> {cw}x{ch})")
            elif use_true_rgb:
                arr = vm.display_rgb_fb
                cw, ch = 480, 360
                self.vp_title_var.set(f"PC TRUE-RGB 16.7M ({arr.shape[1]}x{arr.shape[0]} -> {cw}x{ch})")
            else:
                arr = vm._pack.PLAYPAL_RGB[vm.display_cfb]
                cw, ch = 480, 360
                self.vp_title_var.set(f"PC 256-COLOR PPU ({arr.shape[1]}x{arr.shape[0]} -> {cw}x{ch})")
            if Image is not None and ImageTk is not None:
                ph = ImageTk.PhotoImage(Image.fromarray(arr).resize((cw, ch), Image.Resampling.NEAREST))
                self.img_ref = ph
            else:
                ppm = f"P6\n{arr.shape[1]} {arr.shape[0]}\n255\n".encode("ascii") + arr.tobytes()
                raw = tk.PhotoImage(data=ppm)
                ph = raw.zoom(3)
                self.img_ref = (raw, ph)
            self.canvas.configure(width=cw, height=ch, bg="#020305")
            self.canvas.itemconfigure(self.canvas_img_id, image=ph)
        else:
            cw, ch = ucat.UCAT_DISP_W * 3, ucat.UCAT_DISP_H * 3
            self.vp_title_var.set(f"PC MONO GAME VIEWPORT ({cw}x{ch})")
            self.canvas.configure(width=cw, height=ch, bg="#05080d")
            rgb = bytearray(self.PPM_MONO_HDR)
            for bv in vm.display_fb:
                rgb.extend(self.PC_MONO_LUT[bv])
            raw = tk.PhotoImage(data=bytes(rgb))
            ph = raw.zoom(3)
            self.img_ref = (raw, ph)
            self.canvas.itemconfigure(self.canvas_img_id, image=ph)
            pc_logs = [m for m, tm in zip(vm.logs, vm.log_targets) if tm & 2] if len(vm.log_targets) == len(vm.logs) else vm.logs
            if pc_logs and not has_mono_px:
                for row_i, ln_txt in enumerate(pc_logs[-8:]):
                    self.canvas.create_text(12, 12 + row_i * 22, anchor="nw", text=f"> {ln_txt[:42]}", fill="#7ee787", font=("Consolas", 11, "bold"), tags=("screen_text",))

        self.fps_var.set(f"FRAMES: {vm.frames}")
        self.input_hud_var.set(f"Pointer: ({vm.mouse_x}, {vm.mouse_y}) | LastKey: {vm.last_key} | Focus: {'GAME' if self.play_focus else 'EDITOR'}")
        pc_logs = [m for m, tm in zip(vm.logs, vm.log_targets) if tm & 2] if len(vm.log_targets) == len(vm.logs) else vm.logs
        self.banner_var.set(f"[#screenpc] {pc_logs[-1][:60]}" if pc_logs else "")

        if self.log_cursor < len(vm.logs) or self.sys_cursor < len(vm.syscalls):
            self.console_txt.configure(state=tk.NORMAL)
            while self.log_cursor < len(vm.logs):
                self.console_txt.insert(tk.END, f"[#screen] {vm.logs[self.log_cursor]}\n")
                self.log_cursor += 1
            while self.sys_cursor < len(vm.syscalls):
                self.console_txt.insert(tk.END, f"[HAL] {vm.syscalls[self.sys_cursor]}\n")
                self.sys_cursor += 1
            self.console_txt.see(tk.END)
            self.console_txt.configure(state=tk.DISABLED)

    def stop_vm(self) -> None:
        self.running = False
        if self.tick_job is not None:
            self.root.after_cancel(self.tick_job)
            self.tick_job = None
        self.audio.stop_music()

    def _dispose_vm(self) -> None:
        self.stop_vm()
        if self.vm is not None and hasattr(self.vm, "close"):
            self.vm.close()

    def toggle_pause(self) -> None:
        if self.vm is None:
            self.compile_and_run()
        elif self.running:
            self.stop_vm()
            self.render_vm_ui()
        else:
            self.running = True
            self._vm_tick()

    def _vm_tick(self) -> None:
        if not self.running or self.vm is None:
            return
        max_st = 0 if (not getattr(self.vm, "is_native", False) and getattr(self.vm, "frames", 0) == 0) else 60000
        res = self.vm.run(max_st, yield_on_frame=True)
        if res in ("OK", "STEP_LIMIT") and self.vm.frames == 0:
            if self.vm.color_mode and self.vm.cfb is not None and self.vm.display_cfb is not None:
                self.vm._np.copyto(self.vm.display_cfb, self.vm.cfb)
                if self.vm.pc_rgb_mode and self.vm.rgb_fb is not None and self.vm.display_rgb_fb is not None:
                    self.vm._np.copyto(self.vm.display_rgb_fb, self.vm.rgb_fb)
            elif any(self.vm.fb):
                self.vm.display_fb[:] = self.vm.fb
        self.render_vm_ui()
        if res == "FRAME":
            dly = max(1, min(int(getattr(self.vm, "wait_remaining_ms", 0) or 0), 200))
            if hasattr(self.vm, "wait_remaining_ms"):
                self.vm.wait_remaining_ms = 0
            self.tick_job = self.root.after(dly, self._vm_tick)
        elif res == "WAIT":
            dly = max(1, min(self.vm.wait_remaining_ms, 200))
            self.vm.wait_remaining_ms = 0
            self.tick_job = self.root.after(dly, self._vm_tick)
        elif res == "STEP_LIMIT":
            self.tick_job = self.root.after(1, self._vm_tick)
        else:
            self.running = False
            if res != "OK":
                th = studio.STUDIO_THEMES.get(self.current_theme, studio.STUDIO_THEMES["Obsidian Dark"])
                self.status_lbl.configure(fg=th["err_fg"], bg=th["err_bg"])
                self.status_var.set(f"RUNTIME ERROR: {res}")

    def compile_and_run(self) -> None:
        self._dispose_vm()
        prog = self.verify_now(False)
        if prog is None:
            return
        use_hd = bool(self.hd_doom.get()) and (
            "doom_ti83ce" in (self.file_path or "").lower()
            or "minecraft" in (self.file_path or "").lower()
            or "Rc(" in self.editor.get("1.0", "end-1c")
        )
        self.prog = prog
        if ucat_silicon.is_native_silicon_supported():
            self.vm = ucat_silicon.NativeSiliconRunner(prog, hd_mode=use_hd, no_sleep=True)
            self.vm.host.input_prompt_fn = studio.make_tk_input_prompt(self.root)
            self.status_var.set(
                f"NATIVE x64 (0 VM, {self.vm.native_code_bytes} B) | Code: {len(prog.code)} B | Pool: {prog.array_pool_used} floats"
            )
        else:
            self.vm = ucat.UcatVM(prog, hd_mode=use_hd)
            self.vm.input_prompt_fn = studio.make_tk_input_prompt(self.root)
        self.log_cursor = 0
        self.sys_cursor = 0
        self.console_txt.configure(state=self.tk.NORMAL)
        self.console_txt.delete("1.0", self.tk.END)
        self.console_txt.insert(self.tk.END, f"[SAFETY] {studio.PRE_RUN_WARNING_MSG}\n", "WARN")
        self.console_txt.configure(state=self.tk.DISABLED)
        self.running = True
        self.set_play_focus(True)
        self._vm_tick()

    def load_template(self, name: str) -> None:
        self._dispose_vm()
        self.vm = None
        self.file_path = None
        self.file_badge_var.set(name.split("(")[0].strip())
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", GAME_TEMPLATES[name])
        self._refresh_lines()
        self.verify_now(False)

    def load_file(self, path: str) -> None:
        self._dispose_vm()
        self.vm = None
        self.file_path = os.path.abspath(path)
        self.file_badge_var.set(os.path.basename(path))
        with open(path, "r", encoding="utf-8") as f:
            txt = f.read()
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", txt)
        self._refresh_lines()
        self.verify_now(False)

    def open_file(self) -> None:
        p = self.filedialog.askopenfilename(filetypes=[("UCAT Game", "*.ucat"), ("All files", "*.*")])
        if p:
            self.load_file(p)

    def save_file(self) -> None:
        p = self.file_path or self.filedialog.asksaveasfilename(defaultextension=".ucat", filetypes=[("UCAT Game", "*.ucat")])
        if p:
            self.file_path = os.path.abspath(p)
            self.file_badge_var.set(os.path.basename(p))
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.editor.get("1.0", "end-1c"))
            self.verify_now(False)

    def _on_key_down(self, ev) -> Optional[str]:
        ks = ev.keysym
        if ks == "F5":
            self.run_with_safety_check()
            return "break"
        if ks == "F6":
            self.toggle_pause()
            return "break"
        if not self.play_focus or self.vm is None:
            return None
        kid = studio.resolve_tk_key_id(ev, self.tk_keymap)
        if kid is not None:
            self.vm.keys[kid] = True
            self.vm.latched_keys[kid] = True
            self.vm.last_key = kid
            return "break"
        return None

    def _on_key_up(self, ev) -> Optional[str]:
        if not self.play_focus or self.vm is None:
            return None
        kid = studio.resolve_tk_key_id(ev, self.tk_keymap)
        if kid is not None:
            self.vm.keys[kid] = False
            return "break"
        return None

    def on_close(self) -> None:
        self._dispose_vm()
        if self.check_job is not None:
            try:
                self.root.after_cancel(self.check_job)
            except Exception:
                pass
            self.check_job = None
        self.root.destroy()


def main() -> int:
    parser = argparse.ArgumentParser(description="UCAT Game Studio — PC Game Engine & IDE (developed by deepdev)")
    parser.add_argument("file", nargs="?", help="Optional .ucat game file")
    parser.add_argument("--smoke-test", action="store_true", help="Verify Game Studio templates, viewport & controls")
    args = parser.parse_args()

    if args.smoke_test:
        import tkinter as tk
        os.environ["UCAT_HEADLESS"] = "1"
        for tname, tsrc in GAME_TEMPLATES.items():
            rep = studio.verify_ucat_program(tsrc)
            assert rep.ok and rep.prog is not None, f"Template {tname} failed: {rep.error}"
        v7_p = os.path.join(EXAMPLES_DIR, "v7_showcase.ucat")
        if os.path.exists(v7_p):
            v7_rep = studio.verify_ucat_program(open(v7_p, encoding="utf-8").read())
            assert v7_rep.ok and v7_rep.stats.get("warnings", 0) == 0, v7_rep.findings
        root = tk.Tk()
        root.withdraw()
        app = UcatGameStudioApp(root)
        app.compile_and_run()
        app.stop_vm()
        assert app.vm is not None and app.vm.frames >= 1 and app.vm.pc_rgb_mode
        if ucat_silicon.is_native_silicon_supported():
            assert getattr(app.vm, "is_native", False)
        assert app.btn_update.cget("text") == "Update"
        assert app.btn_silicon.cget("text") == "Native .EXE"
        assert studio.PRE_RUN_WARNING_MSG in app.console_txt.get("1.0", tk.END)
        app.on_cat_touch()
        assert app.meow_count == 1 and "Meow" in app.meow_lbl.cget("text")
        app.apply_theme("TI-83 Classic Light")
        assert app.current_theme == "TI-83 Classic Light" and app.editor.cget("bg") == studio.STUDIO_THEMES["TI-83 Classic Light"]["ed_bg"]
        app.apply_theme("Obsidian Dark")
        app.cmd_search_var.set("sprite2d")
        app.render_cmd_search(focus_tab=True)
        assert "#sprite2d" in app.docs_txt.get("1.0", tk.END)
        gb = ucat_silicon.compile_to_silicon(GAME_TEMPLATES[next(iter(GAME_TEMPLATES))], target="x64-exe", subsystem=2)
        assert gb.output_bytes[:2] == b"MZ" and len(gb.native_bytes) > 256
        root.update_idletasks()
        app.on_close()
        return 0

    import tkinter as tk
    root = tk.Tk()
    UcatGameStudioApp(root, initial_file=args.file)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
