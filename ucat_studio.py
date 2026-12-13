#!/usr/bin/env python3
"""
UCAT Studio — Official IDE, Strict Verifier, Debugger & TI-83 CE Simulator.
Developed by deepdev.

Features:
  - Pixel-art Big-U + Cat logo branding & modern dark IDE
  - Real-time syntax-highlighted UCAT editor with line numbers & error jumping
  - Strict two-pass compiler parity verifier + static analyzer & TI-83 CE limits audit
  - Live interactive TI-83 CE LCD simulator (128x64 mono & 160x120 256-color PPU)
  - Live hardware mock HAL (GPIO / ADC / PWM / WLAN / #IUCAT0 & #IUCAT1 interrupts)
  - Bytecode disassembler synced to active PC, live stack/registers/timers debugger
  - One-click precompiled C header (.h) exporter for TI-83 CE & ESP32

CLI usage:
  python ucat_studio.py                         Launch Studio IDE
  python ucat_studio.py <file.ucat>             Open file in Studio IDE
  python ucat_studio.py --verify <file.ucat>    Run strict verifier & static audit
  python ucat_studio.py --export-c <in> -o <h>  Export precompiled C snapshot header
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import difflib
import json
import os
import re
import sys
import threading
import time
from typing import Dict, List, Optional, Tuple
import urllib.request
import webbrowser

import ucat_tester as ucat
import ucat_silicon

STUDIO_VERSION = "v1.5.1"
GITHUB_RELEASES_API = "https://api.github.com/repos/brunodobai-afk/ucat/releases/latest"
GITHUB_RELEASES_WEB = "https://github.com/brunodobai-afk/ucat/releases"

PRE_RUN_WARNING_MSG = (
    "ALWAYS DOUBLE CHECK YOUR WORK, SAVE YOUR PROGRESS, CRASHES COMPLETELY CORRUPT YOUR WORK."
)

STUDIO_THEMES: Dict[str, Dict[str, str]] = {
    "Obsidian Dark": {
        "root_bg": "#040608", "panel_bg": "#080b10", "bar_bg": "#0b1017", "hdr_bg": "#070a0f",
        "tab_bg": "#080b10", "tab_active": "#0f151e", "tab_fg": "#7d8590", "tab_active_fg": "#f0f6fc",
        "bezel_bg": "#020305", "btn_bg": "#141b26", "btn_fg": "#e6edf3", "btn_active": "#1e293b",
        "accent": "#58a6ff", "accent_fg": "#040608", "fg": "#e6edf3", "text_fg": "#c9d1d9",
        "muted": "#7d8590", "ed_bg": "#040608", "ed_fg": "#e6edf3", "ed_cursor": "#58a6ff",
        "ed_sel": "#1c3b5e", "gutter_bg": "#070a0f", "gutter_fg": "#4d5562",
        "ok_bg": "#09170e", "ok_fg": "#3fb950", "warn_bg": "#1a1407", "warn_fg": "#d29922",
        "err_bg": "#1f0b0e", "err_fg": "#ff7b72", "err_line": "#361116",
        "cur_pc_bg": "#152b44", "cur_pc_fg": "#ffffff", "detail_fg": "#7ee787",
        "syn_comment": "#545d68", "syn_string": "#a5d6ff", "syn_dir": "#d2a8ff",
        "syn_label": "#f2cc60", "syn_kw": "#ff7b72", "syn_reg": "#79c0ff",
        "syn_num": "#7ee787", "syn_loop": "#ffa657", "syn_sys": "#f778ba",
        "trough": "#040608", "is_light": "0",
    },
    "Midnight Synthwave": {
        "root_bg": "#0b0517", "panel_bg": "#130a24", "bar_bg": "#1a0e33", "hdr_bg": "#140929",
        "tab_bg": "#160c2b", "tab_active": "#261447", "tab_fg": "#a78bfa", "tab_active_fg": "#fdf4ff",
        "bezel_bg": "#090412", "btn_bg": "#241342", "btn_fg": "#f5d0fe", "btn_active": "#3b1f69",
        "accent": "#ff7edb", "accent_fg": "#0b0517", "fg": "#f3e8ff", "text_fg": "#e9d5ff",
        "muted": "#a78bfa", "ed_bg": "#0c061a", "ed_fg": "#f5f3ff", "ed_cursor": "#ff7edb",
        "ed_sel": "#3f1d73", "gutter_bg": "#130a24", "gutter_fg": "#7c5bb8",
        "ok_bg": "#0d2622", "ok_fg": "#5eead4", "warn_bg": "#2b1b0a", "warn_fg": "#facc15",
        "err_bg": "#360c24", "err_fg": "#ff5c8a", "err_line": "#42112a",
        "cur_pc_bg": "#3b1c63", "cur_pc_fg": "#ffffff", "detail_fg": "#5eead4",
        "syn_comment": "#7862a8", "syn_string": "#67e8f9", "syn_dir": "#ff7edb",
        "syn_label": "#fde047", "syn_kw": "#fb7185", "syn_reg": "#38bdf8",
        "syn_num": "#5eead4", "syn_loop": "#fdba74", "syn_sys": "#c084fc",
        "trough": "#090412", "is_light": "0",
    },
    "Matrix Terminal": {
        "root_bg": "#020804", "panel_bg": "#051108", "bar_bg": "#081a0c", "hdr_bg": "#040d06",
        "tab_bg": "#061409", "tab_active": "#0e2914", "tab_fg": "#4ade80", "tab_active_fg": "#bbf7d0",
        "bezel_bg": "#010502", "btn_bg": "#0c2411", "btn_fg": "#86efac", "btn_active": "#143d1d",
        "accent": "#22c55e", "accent_fg": "#020804", "fg": "#bbf7d0", "text_fg": "#86efac",
        "muted": "#3a8f54", "ed_bg": "#020804", "ed_fg": "#4ade80", "ed_cursor": "#39ff14",
        "ed_sel": "#144522", "gutter_bg": "#040d06", "gutter_fg": "#246636",
        "ok_bg": "#072410", "ok_fg": "#39ff14", "warn_bg": "#1f1d06", "warn_fg": "#facc15",
        "err_bg": "#2b0909", "err_fg": "#ff6b6b", "err_line": "#360d0d",
        "cur_pc_bg": "#144522", "cur_pc_fg": "#ffffff", "detail_fg": "#39ff14",
        "syn_comment": "#2e6b3f", "syn_string": "#bef264", "syn_dir": "#39ff14",
        "syn_label": "#fde047", "syn_kw": "#2dd4bf", "syn_reg": "#86efac",
        "syn_num": "#a3e635", "syn_loop": "#fbbf24", "syn_sys": "#4ade80",
        "trough": "#010502", "is_light": "0",
    },
    "TI-83 Classic Light": {
        "root_bg": "#f3f5ef", "panel_bg": "#e7ece0", "bar_bg": "#dce3d3", "hdr_bg": "#dfe7d6",
        "tab_bg": "#d5ddcb", "tab_active": "#f8faf5", "tab_fg": "#475569", "tab_active_fg": "#0f172a",
        "bezel_bg": "#cbd5c0", "btn_bg": "#cfd9c3", "btn_fg": "#0f172a", "btn_active": "#b8c7a8",
        "accent": "#0369a1", "accent_fg": "#ffffff", "fg": "#0f172a", "text_fg": "#1e293b",
        "muted": "#4b5563", "ed_bg": "#fcfdf9", "ed_fg": "#111827", "ed_cursor": "#0369a1",
        "ed_sel": "#bae6fd", "gutter_bg": "#e7ece0", "gutter_fg": "#64748b",
        "ok_bg": "#dcfce7", "ok_fg": "#166534", "warn_bg": "#fef3c7", "warn_fg": "#92400e",
        "err_bg": "#fee2e2", "err_fg": "#991b1b", "err_line": "#fecaca",
        "cur_pc_bg": "#bae6fd", "cur_pc_fg": "#0f172a", "detail_fg": "#047857",
        "syn_comment": "#6b7280", "syn_string": "#047857", "syn_dir": "#6d28d9",
        "syn_label": "#b45309", "syn_kw": "#be123c", "syn_reg": "#0369a1",
        "syn_num": "#0f766e", "syn_loop": "#c2410c", "syn_sys": "#a21caf",
        "trough": "#d5ddcb", "is_light": "1",
    },
    "Solarized Slate": {
        "root_bg": "#002b36", "panel_bg": "#073642", "bar_bg": "#0b414f", "hdr_bg": "#04252e",
        "tab_bg": "#073642", "tab_active": "#104c5c", "tab_fg": "#93a1a1", "tab_active_fg": "#fdf6e3",
        "bezel_bg": "#002029", "btn_bg": "#0f4957", "btn_fg": "#eee8d5", "btn_active": "#195c6e",
        "accent": "#268bd2", "accent_fg": "#fdf6e3", "fg": "#eee8d5", "text_fg": "#93a1a1",
        "muted": "#657b83", "ed_bg": "#002b36", "ed_fg": "#eee8d5", "ed_cursor": "#2aa198",
        "ed_sel": "#144f5e", "gutter_bg": "#04252e", "gutter_fg": "#586e75",
        "ok_bg": "#073828", "ok_fg": "#859900", "warn_bg": "#362b07", "warn_fg": "#b58900",
        "err_bg": "#3b1012", "err_fg": "#dc322f", "err_line": "#421518",
        "cur_pc_bg": "#155161", "cur_pc_fg": "#fdf6e3", "detail_fg": "#2aa198",
        "syn_comment": "#586e75", "syn_string": "#2aa198", "syn_dir": "#6c71c4",
        "syn_label": "#b58900", "syn_kw": "#cb4b16", "syn_reg": "#268bd2",
        "syn_num": "#859900", "syn_loop": "#d33682", "syn_sys": "#2aa198",
        "trough": "#002029", "is_light": "0",
    },
}


def confirm_pre_run_warning(root, save_cb=None, theme: Optional[Dict[str, str]] = None) -> bool:
    """Modal safety confirmation shown before running any UCAT program."""
    import tkinter as tk

    th = theme or STUDIO_THEMES["Obsidian Dark"]
    result = {"ok": False}
    dlg = tk.Toplevel(root)
    dlg.title("UCAT Pre-Run Safety Check — developed by deepdev")
    dlg.geometry("560x215")
    dlg.resizable(False, False)
    dlg.configure(bg=th["panel_bg"])
    dlg.transient(root)

    ico = os.path.join(ASSETS_DIR, "ucat_logo.ico")
    if os.path.exists(ico):
        try:
            dlg.iconbitmap(ico)
        except Exception:
            pass

    tk.Label(
        dlg, text="PRE-RUN SAFETY WARNING", bg=th["err_bg"], fg=th["err_fg"],
        font=("Consolas", 11, "bold"), pady=6,
    ).pack(fill=tk.X)

    tk.Label(
        dlg, text=PRE_RUN_WARNING_MSG, bg=th["panel_bg"], fg=th["warn_fg"],
        font=("Consolas", 10, "bold"), wraplength=520, justify=tk.CENTER, padx=16, pady=18,
    ).pack(fill=tk.BOTH, expand=True)

    btn_row = tk.Frame(dlg, bg=th["bar_bg"], pady=10, padx=12)
    btn_row.pack(fill=tk.X)

    def _save_run() -> None:
        if save_cb is not None:
            try:
                save_cb()
            except Exception:
                pass
        result["ok"] = True
        dlg.destroy()

    def _cont() -> None:
        result["ok"] = True
        dlg.destroy()

    def _cancel() -> None:
        result["ok"] = False
        dlg.destroy()

    if save_cb is not None:
        tk.Button(
            btn_row, text="Save & Run", command=_save_run, bg="#12386b", fg="#ffffff",
            relief=tk.FLAT, font=("Segoe UI", 9, "bold"), padx=12, pady=5, takefocus=0,
        ).pack(side=tk.LEFT, padx=4)
    tk.Button(
        btn_row, text="Continue & Run", command=_cont, bg="#164e27", fg="#ffffff",
        relief=tk.FLAT, font=("Segoe UI", 9, "bold"), padx=14, pady=5, takefocus=0,
    ).pack(side=tk.LEFT, padx=4)
    tk.Button(
        btn_row, text="Cancel", command=_cancel, bg=th["btn_bg"], fg=th["btn_fg"],
        relief=tk.FLAT, font=("Segoe UI", 9, "bold"), padx=12, pady=5, takefocus=0,
    ).pack(side=tk.RIGHT, padx=4)

    dlg.bind("<Return>", lambda _e: _cont())
    dlg.bind("<Escape>", lambda _e: _cancel())
    dlg.protocol("WM_DELETE_WINDOW", _cancel)
    try:
        dlg.grab_set()
        root.wait_window(dlg)
    except Exception:
        result["ok"] = True
    return bool(result["ok"])

ROOT_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
ASSETS_DIR = os.path.join(ROOT_DIR, "assets")
EXAMPLES_DIR = os.path.join(ROOT_DIR, "examples")

try:
    from PIL import Image, ImageTk
except Exception:
    Image = None
    ImageTk = None


# ---------------------------------------------------------------------------
# Built-in Starter Templates & Quick Reference
# ---------------------------------------------------------------------------

TEMPLATES: Dict[str, str] = {
    "Starter Blink & Math": (
        "_ UCAT Starter Demo — developed by deepdev _\n"
        "#ARY(mem) X=V(8) Y=V(1)\n"
        "#De(ticks, mem[0])\n"
        "\n"
        "X = V(16)\n"
        "Y = V(32)\n"
        "ticks = V(0)\n"
        "#screen E(UCAT STUDIO READY!)\n"
        "\n"
        "((\n"
        "    ticks = ticks W V(1)\n"
        "    DSP(X=X Y=Y)\n"
        "    UH(X=X W V(12) Y=Y)\n"
        "    UV(X=X W V(12) Y=Y W V(12))\n"
        "    IUC(Right) If( X = (X W V(2)) Mo V(110) )\n"
        "    IUC(Left)  If( (X Bt V(2)) If( X = X A V(2) ) )\n"
        "    U\n"
        "    UCW(40)\n"
        "    CRA\n"
        "))\n"
    ),
    "Bouncing Ball (TI-83 LCD)": (
        "_ Bouncing Pixel Box on 128x64 TI-83 LCD _\n"
        "#ARY(ball) X=V(4) Y=V(1)\n"
        "#De(bx, ball[0])\n"
        "#De(by, ball[1])\n"
        "#De(vx, ball[2])\n"
        "#De(vy, ball[3])\n"
        "\n"
        "bx = V(20)  by = V(20)\n"
        "vx = V(2)   vy = V(1.5)\n"
        "\n"
        "((\n"
        "    CRA\n"
        "    _ Arena Box _\n"
        "    DSP(X=V(2) Y=V(2))     UH(X=V(125) Y=V(2))\n"
        "    DSP(X=V(2) Y=V(61))    UH(X=V(125) Y=V(61))\n"
        "    DSP(X=V(2) Y=V(2))     UV(X=V(2) Y=V(61))\n"
        "    DSP(X=V(125) Y=V(2))   UV(X=V(125) Y=V(61))\n"
        "\n"
        "    bx = bx W vx\n"
        "    by = by W vy\n"
        "    (bx St V(5) Or bx Bt V(120)) If( vx = -vx )\n"
        "    (by St V(5) Or by Bt V(56))  If( vy = -vy )\n"
        "\n"
        "    X = Fl(bx) Y = Fl(by)\n"
        "    DSP(X=X Y=Y)     UH(X=X W V(3) Y=Y)\n"
        "    DSP(X=X Y=Y W V(1)) UH(X=X W V(3) Y=Y W V(1))\n"
        "    U\n"
        "    UCW(30)\n"
        "))\n"
    ),
    "ESP32 Hardware & UWC Timer": (
        "_ Hardware GPIO / ADC + #IUCAT0 Interrupt + UWC Timer Demo _\n"
        "N = V(0)\n"
        "X = V(2)\n"
        "UWC(1000) E J(heartbeat)\n"
        "#screen E(HARDWARE TEST RUNNING)\n"
        "\n"
        "#IUCAT0\n"
        "    #screen E(IRQ0 TRIGGERED!)\n"
        "    N = V(1)\n"
        "    O(#gpio)\n"
        "@end\n"
        "\n"
        "((\n"
        "    O(#adc)\n"
        "    DSP(X=V(64) Y=V(32))\n"
        "    U\n"
        "    UCW(200)\n"
        "))\n"
        "\n"
        "@heartbeat\n"
        "    #screen E(1S UWC TIMER TICK)\n"
        "    Z = Z W V(1)\n"
        "    UWC(1000) E J(heartbeat)\n"
        "@end\n"
    ),
}

QUICK_REF_TEXT = """UCAT LANGUAGE COMPLETE REFERENCE (v7) — developed by deepdev
========================================================================

1. REGISTERS, ARRAYS, #DATA TABLES, STRUCTS, ENUMS & LOCALS (v7)
  N, X, Y, Z               4 fast CPU-register scalar variables (stored in registers)
  V(12.5) / -V(4) / 10     Numeric literals (32-bit float or Q16.16/int in #fixed mode)
  #ARY(name) X=V(w) Y=V(h) Allocate static 1D/2D array (access name[i] or name[x, y])
  #DATA(tbl) [X=w Y=h] { } Static compile-time ROM table (0 init bytecode instructions!)
  #STRUCT(T) { a, b, c }   Named struct fields (#ARY(objs) X=V(8) as T -> objs[i].a)
  #ENUM(E) { A, B = 10 }   Named integer constants (use A or E.A anywhere)
  #loc(a, b)               Function-local scratch variables (up to 12 params+locals)
  #De(alias, expr)         Compile-time macro alias (0 bytes runtime RAM)
  CRA / #cls / CR(name)    Clear All / Clear display only / Wipe function block
  _comment text_           Comment between underscores (no '_' inside comment text)

2. MATH, BITWISE & EXTENDED MATH (v7)
  W / A / M / R / Mo       Add (+) / Subtract (-) / Multiply (*) / Divide (/) / Modulo (%)
  R(x) / Sq(x) / I(x)      Square root (negative domain guarded) / Truncate to integer
  Si Co Ta / As Ac At At2  Trig & Inverse Trig (radians; At2(y, x) 2-arg arctan)
  Pw(b,e) Ln(x) Lg(x) Ex   Power / Natural log / Base-10 log / e^x
  Fl RND CEL Ab SGN        Floor, Round, Ceil, Abs, Sign (-1/0/+1)
  MIN(a,b) MAX CLP LRP     Min, Max, Clamp(x,lo,hi), Lerp(a,b,t)
  AND OR NOR XOR SHL SHR BNT NOT   32-bit bitwise ops + logical NOT(x)
  #fixed / #qmul / #qdiv / #imul / #idiv   Fixed-point Q16.16 & fast int ops
  #rand(max) / #time / #dt Random number / Elapsed ms / Frame delta ms

3. CONTROL FLOW, FUNCTIONS, ARRAYS & PREPROCESSOR (v7)
  E / Ne / St / Bt / An / Or   Comparisons & logical operators
  If(...) Elf(...) Els(...)    If / Elif / Else blocks (also Else / Elif)
  For(v, start, end[, st])(..) Counted loop (supports Brk / Cnt)
  RUL(cond)(...)               Repeat-Until loop (runs body until cond != 0)
  Swt(e)( Cas(v)(...) Def(...)) Switch/Case/Default dispatch (Brk supported)
  @fn(a, b) ... Ret(v) @end    Subroutine (up to 8 args; J(fn(1,2)) usable in exprs)
  FILL(a,v) COPY(d,s,n) LENGTH(a) FIND(a,v) SORT(a)   Fast array utilities
  TRY(...) CATCH(Z)(...) / #throw(code)               Structured error handling
  (( ... )) / #halt            Main infinite loop scope / clean stop
  #define / #undef / #if / #ifdef / #ifndef / #elif / #else / #endif   Preprocessor

4. TIMERS, STORAGE, STRINGS, NETWORK & HARDWARE COMM (v7)
  UCW(ms) / #wait(ms)      Sleep ms (services timers & IRQs in <=10ms slices)
  UWC(ms) E J(name)        Non-blocking one-shot timer (returns immediately!)
  #every(ms, fn) / #stoptimer(fn)   Repeating interval timer start / stop
  #STR(s) [= "txt{X}"]     Declare string (16x128B) + STRCAT STRLEN SUBSTR STRFIND STRCMP
                           CHR ORD TOSTR TONUM FMT INPUT(s[, prompt]) + {expr} interpolation
  #fopen #fread #fwrite #fclose #fexists #fdelete     File & "appvar:name" I/O
  #pack8 #pack16 #pack32 / #unpack8 #unpack16 #unpack32   Binary integer packing
  #tcp / #http / #json / #net / #ser / O(#cmd)        Sockets, HTTP, JSON & HAL bridge
  IUC(Key) / #mousex / #mousey / #lastkey / #clock / #argc / #argv   Input & clock
  #IUCAT0 / #IUCAT1        Hardware interrupt handlers (#IUCAT0 J(fn) or inline @end)

5. SCREEN, 2D TILEMAP/SPRITES, TRUE RGB & MML MUSIC
  #screen E(text or var)   Print to BOTH TI-83 & PC console outputs
  #screenti83 E(text/var)  Print EXCLUSIVELY to the TI-83 CE screen
  #screenpc E(text/var)    Print EXCLUSIVELY to the PC screen
  #w("TEXT") / #w(x,y,val) Write crisp 5x7 bitmap text or numbers right onto pixel screen!
  DSP(X= Y=) / UH / UV / U Pixel, H-line, V-line, Display Until (flush frame)
  #line(x0, y0, x1, y1)    Draw arbitrary-angle Bresenham line
  #rect(x,y,w,h) / #box()  Draw filled rectangle / outline box
  #circle(cx,cy,r) / #disc Draw outline circle / filled disc
  #tilemap(m,t,cx,cy,s,f)  Fast 2D scrolling hardware tilemap blit
  #sprite2d(sh,id,x,y,s,f) Flipped/scaled 2D sprite blit (flags: 1=HFlip, 2=VFlip)
  #rgb(r, g, b)            True 24-bit color (16.7M RGB on PC + PLAYPAL mapped on TI-83)
  #color(name)             Named colors: red green blue cyan yellow orange purple pink lime gold...
  #mml("t140 o4 c e ; ...") Polyphonic MML chiptune sequencer (; separates voices, ""=stop)
  #sfx(1..8) / #mus(track) Arcade synth SFX (1..8) / Preset chiptune track (0=stop)
  #beep(f, ms) / #tone(f,ms,w) Play synth wave (0=Square 1=Saw 2=Tri 3=Sine 4=Noise)
  Cf / Cl / Bg / Rc / Sp / Bl  256-color Doom PLAYPAL PPU & raycaster
"""

# ---------------------------------------------------------------------------
# Corrector, Autocomplete, GitHub Updater & Input Utilities (Shared with Game Studio)
# ---------------------------------------------------------------------------

ALL_DIRECTIVE_SUGGESTIONS: List[Tuple[str, str, int, str]] = [
    ("screenti83", "#screenti83 E()", 1, "Print exclusively on TI-83 CE screen"),
    ("screenpc", "#screenpc E()", 1, "Print exclusively on PC screen"),
    ("#screen E()", "#screen E()", 1, "Print on both PC and TI-83 screens"),
    ('#w("...")', '#w("")', 2, "Write bitmap 5x7 text onto screen"),
    ("#w(x,y,val)", "#w(10, 10, X)", 0, "Write text/value at pixel coordinates"),
    ("#cls", "#cls", 0, "Clear pixels (preserves N, X, Y, Z)"),
    ("#rgb(r,g,b)", "#rgb(56, 189, 248)", 0, "True 24-bit RGB color (16.7M on PC)"),
    ("#color(name)", "#color(cyan)", 1, "Named color (cyan, red, gold, lime...)"),
    ("#rect(x,y,w,h)", "#rect(10, 10, 24, 16)", 0, "Draw filled rectangle"),
    ("#box(x,y,w,h)", "#box(10, 10, 24, 16)", 0, "Draw outline box"),
    ("#line(...)", "#line(0, 0, 80, 50)", 0, "Draw line from (x0,y0) to (x1,y1)"),
    ("#circle(...)", "#circle(64, 32, 14)", 0, "Draw outline circle"),
    ("#disc(...)", "#disc(64, 32, 12)", 0, "Draw filled disc"),
    ("#sfx(id)", "#sfx(1)", 1, "Arcade SFX (1=Laser 2=Coin 3=Jump 4=Boom)"),
    ("#beep(f,ms)", "#beep(440, 120)", 0, "Retro square beep tone"),
    ("#tone(f,ms,w)", "#tone(660, 140, 2)", 0, "Synth tone (wave 0..4)"),
    ("#mus(track)", "#mus(1)", 1, "Background music track (0=stop)"),
    ("#pack(id)", "#pack(1)", 1, "Select PPU asset pack (0=DOOM, 1=Spooky Mansion)"),
    ("#fog(d,r,g,b)", "#fog(-4.5, 8, 6, 12)", 0, "Depth fog + flashlight cone (neg d=beam)"),
    ("#scare(id,x,y,o)", "#scare(5, 18, 17, 100)", 0, "Draw true-color jump scare / HUD / FX overlay"),
    ("#rand(max)", "#rand(10)", 1, "Random integer 0..max-1"),
    ("#time", "#time", 0, "Elapsed milliseconds"),
    ("#mousex", "#mousex", 0, "Mouse cursor X coordinate"),
    ("#mousey", "#mousey", 0, "Mouse cursor Y coordinate"),
    ("#lastkey", "#lastkey", 0, "Most recent key pressed"),
    ("#ARY(...)", "#ARY(arr) X=V(16) Y=V(1)", 0, "Declare 1D/2D array"),
    ("#DATA(...)", "#DATA(tbl) X=V(4) Y=V(1) {\n  1, 2, 3, 4\n}", 0, "Static compile-time ROM data table (zero init code)"),
    ("#fixed(on)", "#fixed(on)", 0, "Enable integer / Q16.16 fast math mode"),
    ("#qmul(a,b)", "#qmul(X, Y)", 0, "Q16.16 fixed-point multiply"),
    ("#qdiv(a,b)", "#qdiv(X, Y)", 0, "Q16.16 fixed-point divide"),
    ("#imul(a,b)", "#imul(X, Y)", 0, "Fast exact integer multiply"),
    ("#idiv(a,b)", "#idiv(X, Y)", 0, "Fast exact integer divide"),
    ("#tilemap(...)", "#tilemap(lvl, 0, 0, 0, 16, 0)", 0, "Scrollable 2D tilemap blitter"),
    ("#sprite2d(...)", "#sprite2d(0, 1, 64, 64, 16, 0)", 0, "2D sprite blitter (flags: 1=HFlip, 2=VFlip)"),
    ("#mml(\"...\")", "#mml(\"t140 o4 c e g\")", 2, "Polyphonic MML chiptune music sequence"),
    ("#net(...)", "#net(1, pkt, 4, 17777)", 0, "UDP/WLAN packet buffer I/O (0=bind,1=send,2=recv)"),
    ("#ser(...)", "#ser(1, pkt, 4, 0)", 0, "UART/Serial packet buffer I/O"),
    ("#De(...)", "#De(name, arr[0])", 0, "Compile-time macro alias"),
    ("#STR(...)", '#STR(msg) = "hello {X}"', 1, "Declare string variable with optional {expr} formatting"),
    ("#STRUCT(...)", "#STRUCT(Obj) { x, y, hp }", 0, "Declare structured record fields (use with #ARY ... as Obj)"),
    ("#ENUM(...)", "#ENUM(State) { IDLE, RUN = 10 }", 0, "Declare named constant enumeration"),
    ("#loc(...)", "#loc(tmp, acc)", 0, "Declare local scratch variable(s) inside @func"),
    ("#every(...)", "#every(1000, tick)", 0, "Start repeating non-blocking millisecond timer"),
    ("#stoptimer(...)", "#stoptimer(tick)", 0, "Stop repeating millisecond timer"),
    ("#dt", "#dt", 0, "Milliseconds elapsed since previous frame flush (U)"),
    ("#fopen(...)", '#fopen(0, "appvar:save", "w")', 0, "Open file or TI AppVar stream (handles 0..3)"),
    ("#pack16(...)", "#pack16(buf, 0, X)", 0, "Pack 16-bit integer into array element"),
    ("#json(...)", '#json(src, "key", dst)', 0, "Extract field value from JSON string"),
    ("#http(...)", '#http(0, "http://...", res)', 0, "HTTP GET/POST into string var"),
    ("#throw(...)", "#throw(1)", 0, "Raise structured exception caught by TRY/CATCH"),
    ("#clock(n)", "#clock(0)", 0, "Read clock part (0=Yr..5=Sec, 6=EpochLo)"),
    ("#IUCAT0", "#IUCAT0\n    \n@end", 5, "Hardware interrupt vector 0"),
    ("#IUCAT1", "#IUCAT1\n    \n@end", 5, "Hardware interrupt vector 1"),
    ("#halt", "#halt", 0, "Stop program execution cleanly"),
]

ALL_KEY_NAMES = [
    "Up", "Down", "Left", "Right", "Space", "Enter", "Esc", "Back", "Clear", "Del",
    "Shift", "Ctrl", "Alt", "Tab", "Caps", "Ins", "Home", "End", "PgUp", "PgDn",
    "Click", "RClick", "MClick", "WheelUp", "WheelDown", "Any", "2nd", "Alpha", "Mode",
    "W", "A", "S", "D", "E", "F", "G", "Q", "C", "B", "N", "1", "2", "3", "4", "5", "6", "7", "8", "9",
    "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
]


def _damerau_levenshtein(a: str, b: str) -> int:
    la, lb = len(a), len(b)
    if a == b:
        return 0
    if la == 0:
        return lb
    if lb == 0:
        return la
    d = [[i + j if (i == 0 or j == 0) else 0 for j in range(lb + 1)] for i in range(la + 1)]
    for i in range(1, la + 1):
        for j in range(1, lb + 1):
            cost = 0 if a[i - 1] == b[j - 1] else 1
            d[i][j] = min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + cost)
            if i > 1 and j > 1 and a[i - 1] == b[j - 2] and a[i - 2] == b[j - 1]:
                d[i][j] = min(d[i][j], d[i - 2][j - 2] + cost)
    return d[la][lb]


COMMAND_CATALOG: List[Dict[str, object]] = [
    {"name": "#screen E(...)", "category": "Output", "syntax": '#screen E("TEXT {X}")',
     "expected_output": 'Logs "TEXT 42" (with X=42) to BOTH PC & TI-83 screens',
     "description": "Prints formatted text or variable value to both TI-83 CE and PC output consoles.",
     "example": 'X = V(42)\n#screen E("SCORE={X}")', "insert": '#screen E("")', "back": 2,
     "aliases": ["print", "println", "log", "output", "console", "echo", "text", "display"]},
    {"name": "#screenti83 E(...)", "category": "Output", "syntax": "#screenti83 E(MSG)",
     "expected_output": "Prints exclusively on the TI-83 CE screen banner/log (PC ignores it)",
     "description": "Targets only the TI-83 Premium CE screen log.",
     "example": "#screenti83 E(TI-83 READY)", "insert": "#screenti83 E()", "back": 1,
     "aliases": ["ti83", "calc", "print", "screen"]},
    {"name": "#screenpc E(...)", "category": "Output", "syntax": '#screenpc E("PC LOG {N}")',
     "expected_output": 'Prints "PC LOG ..." exclusively to the PC screen/console',
     "description": "Targets only the desktop PC output display.",
     "example": '#screenpc E("FPS OK N={N}")', "insert": '#screenpc E("")', "back": 2,
     "aliases": ["pc", "desktop", "print", "console", "screen"]},
    {"name": "#w(...)", "category": "Output & LCD", "syntax": '#w(x, y, "HI {N}")',
     "expected_output": "Draws crisp 5x7 bitmap pixels at LCD pixel (x, y) shown on U flush",
     "description": "Renders bitmap text or numeric expression directly into the pixel framebuffer.",
     "example": '#color(cyan)\n#w(4, 10, "HP={X}")\nU', "insert": '#w(4, 4, "")', "back": 2,
     "aliases": ["write", "drawtext", "font", "lcd", "bitmap", "hud"]},
    {"name": "DSP(X= Y=)", "category": "Graphics", "syntax": "DSP(X=V(10) Y=V(20))",
     "expected_output": "Plots 1 pixel at (10, 20) & sets cursor for UH/UV",
     "description": "Draws a single pixel and updates last_x / last_y cursor coordinates.",
     "example": "DSP(X=V(64) Y=V(32))\nU", "insert": "DSP(X=V(0) Y=V(0))", "back": 1,
     "aliases": ["pixel", "dot", "plot", "point", "draw"]},
    {"name": "UH(X= Y=)", "category": "Graphics", "syntax": "UH(X=V(80) Y=V(20))",
     "expected_output": "Draws a horizontal pixel span from (last_x, last_y) to (X, Y)",
     "description": "Draws a horizontal line from last DSP/line endpoint and updates cursor.",
     "example": "DSP(X=V(10) Y=V(20))\nUH(X=V(80) Y=V(20))\nU", "insert": "UH(X=V(0) Y=V(0))", "back": 1,
     "aliases": ["hline", "line", "horizontal", "span"]},
    {"name": "UV(X= Y=)", "category": "Graphics", "syntax": "UV(X=V(80) Y=V(60))",
     "expected_output": "Draws a vertical pixel span from (last_x, last_y) to (X, Y)",
     "description": "Draws a vertical line from last DSP/line endpoint and updates cursor.",
     "example": "DSP(X=V(80) Y=V(20))\nUV(X=V(80) Y=V(60))\nU", "insert": "UV(X=V(0) Y=V(0))", "back": 1,
     "aliases": ["vline", "line", "vertical"]},
    {"name": "U", "category": "Graphics", "syntax": "U",
     "expected_output": "Flushes pixel/color framebuffer to screen, increments FRAMES & updates #dt",
     "description": "Display Until: presents the drawn frame and services active UWC/#every timers.",
     "example": "#disc(64, 32, 8)\nU", "insert": "U", "back": 0,
     "aliases": ["flush", "present", "flip", "render", "swap", "frame", "display"]},
    {"name": "CRA / #cls", "category": "Graphics & Memory", "syntax": "CRA   or   #cls",
     "expected_output": "CRA zeroes N,X,Y,Z + screen; #cls clears pixels ONLY (keeps registers)",
     "description": "Use #cls inside loops so coordinates in N, X, Y, Z are not wiped; use CRA for full reset.",
     "example": "#cls\n#disc(X, Y, V(6))\nU", "insert": "#cls", "back": 0,
     "aliases": ["clear", "cls", "reset", "wipe"]},
    {"name": "CR(label)", "category": "Memory", "syntax": "CR(boot_init)",
     "expected_output": "Replaces @boot_init...@end bytecode with OP_CLEARED + OP_NOP",
     "description": "Wipes a single subroutine block from VM bytecode memory once no longer needed.",
     "example": "CR(boot_init)", "insert": "CR()", "back": 1,
     "aliases": ["clearblock", "free", "unload"]},
    {"name": "#rgb / #color", "category": "24-Bit Color", "syntax": "#rgb(56, 189, 248)  /  #color(cyan)",
     "expected_output": "Sets active drawing color (#rgb true 16.7M RGB on PC + PLAYPAL on TI-83)",
     "description": "Controls drawing color for #rect, #box, #line, #circle, #disc, and #w.",
     "example": "#color(gold)\n#rect(8, 8, 40, 20)\nU", "insert": "#color(cyan)", "back": 1,
     "aliases": ["color", "rgb", "palette", "cyan", "red", "gold"]},
    {"name": "#line / #rect / #box / #circle / #disc", "category": "2D Shapes",
     "syntax": "#rect(x, y, w, h)  #box(x, y, w, h)  #line(x0,y0,x1,y1)  #circle(x,y,r)  #disc(x,y,r)",
     "expected_output": "Rasterizes crisp geometric shapes directly onto framebuffer",
     "description": "Hardware-accelerated 2D primitives drawn in current #rgb / #color.",
     "example": "#color(cyan)\n#rect(10, 10, 30, 20)\n#color(red)\n#disc(80, 40, 12)\nU",
     "insert": "#rect(10, 10, 24, 16)", "back": 0,
     "aliases": ["rect", "box", "line", "circle", "disc", "shape", "draw"]},
    {"name": "#tilemap / #sprite2d", "category": "2D Engine (v6)",
     "syntax": "#tilemap(map, tiles, cx, cy, sz, flags)  /  #sprite2d(sheet, id, x, y, sz, flags)",
     "expected_output": "Blits scrolling tile level / scaled+flipped sprite (flags: 1=HFlip, 2=VFlip)",
     "description": "Fast 2D tilemap and sprite renderer for platformers and top-down RPGs.",
     "example": "#sprite2d(sheet, V(0), X, Y, V(16), V(1))\nU", "insert": "#tilemap(lvl, 0, 0, 0, 16, 0)", "back": 0,
     "aliases": ["tile", "tilemap", "sprite", "sprite2d", "blit"]},
    {"name": "UCW(ms) / #wait(ms)", "category": "Timing", "syntax": "UCW(125)",
     "expected_output": "Pauses execution for ms milliseconds (yields & services timers every <=10ms)",
     "description": "Controls game frame pacing (e.g., UCW(125) runs Snake at 8 cells/sec).",
     "example": "((\n  U\n  UCW(125)\n))", "insert": "UCW(100)", "back": 1,
     "aliases": ["sleep", "wait", "delay", "pause", "speed", "fps"]},
    {"name": "UWC(ms) E J(label)", "category": "Timing (Non-Blocking)", "syntax": "UWC(500) E J(heartbeat)",
     "expected_output": "Returns immediately; invokes @heartbeat non-blockingly after 500 ms",
     "description": "Until Wait Clock: non-blocking one-shot timer (requires 'E' or 'F' before J(...)).",
     "example": "@heartbeat\n  Z = Z W V(1)\n  UWC(500) E J(heartbeat)\n@end\nUWC(500) E J(heartbeat)",
     "insert": "UWC(500) E J()", "back": 1,
     "aliases": ["timer", "uwc", "schedule", "timeout", "async", "clock"]},
    {"name": "#every(ms, fn) / #stoptimer(fn)", "category": "Timing (v7)",
     "syntax": "#every(1000, tick_fn)  ...  #stoptimer(tick_fn)",
     "expected_output": "Calls @tick_fn repeatedly every ms ms (returns 1 on start/stop)",
     "description": "Starts or stops a repeating non-blocking millisecond timer.",
     "example": "@sec\n  Y = Y W V(1)\n@end\n#every(1000, sec)", "insert": "#every(1000, )", "back": 1,
     "aliases": ["interval", "every", "timer", "stoptimer", "repeat", "tick"]},
    {"name": "#dt / #time / #clock(part)", "category": "Timing & Clock (v7)",
     "syntax": "#dt   #time   #clock(0..6)",
     "expected_output": "#dt->frame ms; #time->elapsed VM ms; #clock(0..6)->Yr,Mo,Day,Hr,Min,Sec,Epoch",
     "description": "Reads frame delta time for smooth physics, VM uptime, and real wall clock.",
     "example": '#screen E("YR={#clock(0)} DT={#dt}ms")', "insert": "#dt", "back": 0,
     "aliases": ["delta", "dt", "time", "clock", "date", "year", "hour"]},
    {"name": "IUC(Key)", "category": "Input", "syntax": "IUC(Right) If( X = X W V(2) )",
     "expected_output": "Pushes 1 if key is pressed/latched, else 0 (and updates #lastkey)",
     "description": "Reads keys: Up/Down/Left/Right/Enter/Space/Esc/Back/Del/Shift/Ctrl/Alt/F1-F12/2nd/Alpha/Mode/Clear/Click/RClick/Any/A-Z/0-9.",
     "example": "IUC(Space) If( #sfx(3) )", "insert": "IUC(Right)", "back": 1,
     "aliases": ["key", "input", "keyboard", "mouse", "click", "press", "button"]},
    {"name": "#mousex / #mousey / #lastkey", "category": "Input", "syntax": "X = #mousex  Y = #mousey",
     "expected_output": "Pushes logical cursor X, Y inside screen canvas, or last key ID",
     "description": "Tracks mouse pointer position and latest key pressed.",
     "example": "#disc(#mousex, #mousey, V(4))\nU", "insert": "#mousex", "back": 0,
     "aliases": ["mouse", "pointer", "cursor", "key", "lastkey"]},
    {"name": "#IUCAT0 / #IUCAT1", "category": "Interrupts", "syntax": "#IUCAT0\n  Z = Z W V(1)\n@end",
     "expected_output": "Hardware ISR vector called asynchronously on IRQ0 / IRQ1 trigger",
     "description": "Defines hardware interrupt routines (can also use #IUCAT0 J(fn)).",
     "example": "#IUCAT0\n  #screen E(IRQ0 FIRED)\n@end", "insert": "#IUCAT0\n    \n@end", "back": 5,
     "aliases": ["irq", "interrupt", "isr", "iucat0", "iucat1"]},
    {"name": "V(x)", "category": "Math", "syntax": "V(12.5)  or  -V(4)",
     "expected_output": "Pushes literal numeric constant onto evaluation stack",
     "description": "Literal number wrapper (bare integers like 10 also work in expressions).",
     "example": "N = V(3.5) M V(2)", "insert": "V()", "back": 1,
     "aliases": ["value", "number", "const", "literal"]},
    {"name": "W / A / M / R / Mo", "category": "Math", "syntax": "N = (X W Y) M V(2) A Z R V(4) Mo V(10)",
     "expected_output": "W:Add(+), A:Sub(-), M:Mul(*), R:Div(/), Mo:Mod(%) — returns numeric result",
     "description": "Core arithmetic operators using standard precedence + parentheses ( ).",
     "example": "X = (V(2) W V(3)) M V(4)", "insert": " W ", "back": 0,
     "aliases": ["add", "sub", "mul", "div", "mod", "math", "plus", "minus", "divide", "multiply"]},
    {"name": "R(x) / Sq(x) / I(x) / Fl / Ab", "category": "Math",
     "syntax": "Sq(V(81))  I(V(3.9))  Fl(V(2.8))  Ab(-V(5))",
     "expected_output": "Sq(81)->9, I(3.9)->3, Fl(2.8)->2, Ab(-5)->5 (Sq/R traps negative domain)",
     "description": "Square root, integer truncation, floor, and absolute value.",
     "example": "N = Sq(V(25)) W Ab(-V(4))", "insert": "Sq()", "back": 1,
     "aliases": ["sqrt", "root", "int", "trunc", "floor", "abs", "math"]},
    {"name": "Si / Co / Ta / As / Ac / At / At2", "category": "Trigonometry (v7)",
     "syntax": "Si(x)  Co(x)  Ta(x)  As(x)  Ac(x)  At(x)  At2(y, x)",
     "expected_output": "Returns trig / inverse-trig value in radians (As/Ac trap |x|>1 in TRY)",
     "description": "Full sine/cosine/tangent and arcsin/arccos/arctan/atan2 math functions.",
     "example": "N = At2(V(1), V(1))", "insert": "Si()", "back": 1,
     "aliases": ["sin", "cos", "tan", "asin", "acos", "atan", "atan2", "trig"]},
    {"name": "Pw / Ln / Lg / Ex / RND / CEL / SGN", "category": "Extended Math (v7)",
     "syntax": "Pw(b, e)  Ln(x)  Lg(x)  Ex(x)  RND(x)  CEL(x)  SGN(x)",
     "expected_output": "Pw(2,3)->8, Ln->ln, Lg->log10, Ex->e^x, RND(2.6)->3, CEL(2.1)->3, SGN(-5)->-1",
     "description": "Power, logarithms, exponential, round, ceil, and signum.",
     "example": "N = Pw(V(2), V(8)) W RND(V(3.6))", "insert": "Pw(V(2), V(3))", "back": 0,
     "aliases": ["pow", "power", "exp", "log", "ln", "round", "ceil", "sign"]},
    {"name": "MIN / MAX / CLP / LRP", "category": "Extended Math (v7)",
     "syntax": "MIN(a, b)  MAX(a, b)  CLP(x, lo, hi)  LRP(a, b, t)",
     "expected_output": "CLP(15,0,10)->10, LRP(0,10,0.5)->5, MIN(9,4)->4, MAX(9,4)->9",
     "description": "Minimum, maximum, range clamp, and linear interpolation.",
     "example": "X = CLP(X W V(5), V(0), V(120))", "insert": "CLP(X, V(0), V(100))", "back": 0,
     "aliases": ["min", "max", "clamp", "lerp", "mix", "bound"]},
    {"name": "AND / OR / NOR / XOR / SHL / SHR / BNT / NOT", "category": "Bitwise & Logic (v7)",
     "syntax": "V(6) AND V(3)   V(5) XOR V(3)   V(1) SHL V(2)   BNT(x)   NOT(x)",
     "expected_output": "6 AND 3->2, 5 XOR 3->6, 1 SHL 2->4, BNT(0)->-1, NOT(0)->1",
     "description": "32-bit signed bitwise operators plus logical NOT(x) (complementing E/Ne/St/Bt/An/Or).",
     "example": "Z = (V(6) AND V(3)) W (V(1) SHL V(2))", "insert": " AND ", "back": 0,
     "aliases": ["bitwise", "and", "or", "nor", "xor", "shift", "shl", "shr", "not", "bnt"]},
    {"name": "E / Ne / St / Bt / An / Or", "category": "Comparisons",
     "syntax": "(X E V(10))  (X Ne V(0))  (X St V(5))  (X Bt V(1))  An  Or",
     "expected_output": "Pushes 1.0 when comparison holds, else 0.0",
     "description": "Equal (==), Not Equal (!=), Smaller (<), Bigger (>), Logical AND (&&), OR (||).",
     "example": "(X Bt V(0) An Y St V(64)) If( X = X A V(1) )", "insert": " E ", "back": 0,
     "aliases": ["equal", "neq", "lt", "gt", "less", "greater", "compare", "logic"]},
    {"name": "If / Elf / Els", "category": "Control Flow (v7)",
     "syntax": "If(cond)( ... ) Elf(cond2)( ... ) Els( ... )   or   (cond) If( ... )",
     "expected_output": "Executes only the first branch whose condition evaluates non-zero",
     "description": "Conditional if / else-if / else blocks (Else / Elif aliases also supported).",
     "example": "If(X St V(10))(\n  N = V(1)\n) Elf(X E V(10))(\n  N = V(2)\n) Els(\n  N = V(3)\n)",
     "insert": "If(X E V(0))(\n    \n)", "back": 2,
     "aliases": ["if", "else", "elif", "branch", "condition"]},
    {"name": "For(v, start, end[, step])(...)", "category": "Control Flow (v7)",
     "syntax": "For(Y, V(0), V(10))( ... )",
     "expected_output": "Loops Y = 0..9 (step defaults to 1); stops cleanly on Brk, skips on Cnt",
     "description": "Counted loop. Counter MUST be N/X/Y/Z or a #loc variable (not array element).",
     "example": "X = V(0)\nFor(Y, V(0), V(5))(\n  X = X W Y\n)", "insert": "For(Y, V(0), V(5))(\n    \n)", "back": 2,
     "aliases": ["for", "loop", "iterate", "range", "counter"]},
    {"name": "RUL(cond)(...)", "category": "Control Flow (v7)",
     "syntax": "RUL(Y E V(5))( Y = Y W V(1) )",
     "expected_output": "Runs body repeatedly UNTIL cond becomes non-zero (always >=1 pass)",
     "description": "Repeat-Until Loop (stops early with Brk, restarts condition check with Cnt).",
     "example": "Y = V(0)\nRUL(Y E V(3))( Y = Y W V(1) )", "insert": "RUL(Y E V(5))(\n    \n)", "back": 2,
     "aliases": ["while", "until", "repeat", "loop", "do"]},
    {"name": "Swt(expr)( Cas(...) Def(...) )", "category": "Control Flow (v7)",
     "syntax": "Swt(X)( Cas(V(1))( ... ) Cas(V(2))( ... ) Def( ... ) )",
     "expected_output": "Jumps directly to matching Cas(...) branch or Def(...) without fallthrough",
     "description": "Switch/Case/Default multi-way branch statement.",
     "example": "Swt(N)(\n  Cas(V(1))( X = V(10) )\n  Def( X = V(0) )\n)",
     "insert": "Swt(N)(\n    Cas(V(1))(  )\n    Def(  )\n)", "back": 10,
     "aliases": ["switch", "case", "default", "match", "dispatch"]},
    {"name": "Brk / Cnt", "category": "Control Flow (v7)",
     "syntax": "(X E V(4)) If( Brk )   or   (X E V(2)) If( Cnt )",
     "expected_output": "Brk exits innermost For/RUL/Swt/((; Cnt skips to next loop iteration",
     "description": "Loop break and continue control keywords.",
     "example": "For(Y, V(0), V(10))( (Y E V(5)) If( Brk ) )", "insert": "Brk", "back": 0,
     "aliases": ["break", "continue", "exit", "skip"]},
    {"name": "@fn(args) ... Ret(v) @end / J(...)", "category": "Subroutines",
     "syntax": "@add2(a, b)\n  #loc(tmp)\n  tmp = a W b\n  Ret(tmp)\n@end\nN = J(add2(V(3), V(4)))",
     "expected_output": "Pushes return value from Ret(v) when called as J(fn(...)) in expression",
     "description": "Defines parameterized subroutines (up to 8 args + #loc up to 12 total locals).",
     "example": "@sq(a)\n  Ret(a M a)\n@end\nN = J(sq(V(5)))",
     "insert": "@myfunc(a, b)\n    Ret(a W b)\n@end\n", "back": 0,
     "aliases": ["func", "function", "def", "sub", "call", "return", "jump", "label"]},
    {"name": "(( ... )) / #halt", "category": "Control Flow",
     "syntax": "((\n  _ game loop _\n  IUC(Esc) If( #halt )\n))",
     "expected_output": "(( )) loops forever cleanly until #halt terminates program with UCAT_OK",
     "description": "Main infinite execution scope and clean stop directive.",
     "example": "#screen E(DONE)\n#halt", "insert": "((\n    U\n    UCW(30)\n))\n", "back": 0,
     "aliases": ["loop", "main", "forever", "halt", "stop", "exit"]},
    {"name": "#ARY / #DATA / #De", "category": "Memory & Tables",
     "syntax": "#ARY(arr) X=V(16) Y=V(1)   #DATA(tbl) X=V(3) Y=V(1) { 10, 20, 30 }",
     "expected_output": "Allocates arr[0..15] in RAM or packs #DATA ROM table into init_data",
     "description": "Static array allocation, compile-time ROM lookup tables, and zero-RAM #De aliases.",
     "example": "#DATA(t) X=V(3) Y=V(1) { 10, 20, 30 }\nN = t[1]", "insert": "#ARY(arr) X=V(16) Y=V(1)", "back": 0,
     "aliases": ["array", "list", "table", "data", "rom", "alias"]},
    {"name": "#STRUCT(T) { ... }", "category": "Structs & Enums (v7)",
     "syntax": "#STRUCT(Hero) { x, y, hp }\n#ARY(h) X=V(4) as Hero\nh[0].hp = V(100)",
     "expected_output": "Maps named dot fields (.x, .y, .hp) cleanly onto 2D array stride",
     "description": "Structured record fields accessed via arr[idx].field syntax.",
     "example": "#STRUCT(Pt) { x, y }\n#ARY(pts) X=V(2) as Pt\npts[0].x = V(9)",
     "insert": "#STRUCT(Obj) { x, y, hp }\n#ARY(objs) X=V(8) as Obj", "back": 0,
     "aliases": ["struct", "record", "object", "class", "field"]},
    {"name": "#ENUM(E) { ... }", "category": "Structs & Enums (v7)",
     "syntax": "#ENUM(State) { IDLE, RUN = 10, DEAD }",
     "expected_output": "Defines integer constants IDLE=0, RUN=10, DEAD=11 (or State.RUN)",
     "description": "Compile-time named integer constants usable qualified or unqualified.",
     "example": "#ENUM(St) { BOOT, OK = 10 }\nN = St.OK", "insert": "#ENUM(State) { IDLE, RUN = 10 }", "back": 0,
     "aliases": ["enum", "constant", "state", "flag"]},
    {"name": "#loc(...)", "category": "Subroutines (v7)",
     "syntax": "#loc(tmp, acc = V(1))",
     "expected_output": "Declares frame-local scratch variables (up to 12 params + locals total)",
     "description": "Recursive-safe local variables scoped inside an @fn...@end subroutine.",
     "example": "@sum2(a, b)\n  #loc(s = V(0))\n  s = a W b\n  Ret(s)\n@end", "insert": "#loc(tmp)", "back": 0,
     "aliases": ["local", "var", "let", "scratch"]},
    {"name": "FILL / COPY / LENGTH / FIND / SORT", "category": "Array Utilities (v7)",
     "syntax": "FILL(a, V(0))  SORT(a)  COPY(dst, src, n)  FIND(a, val)  LENGTH(a)",
     "expected_output": "LENGTH->size; FIND->index or -1; SORT sorts ascending in-place; FILL/COPY->count",
     "description": "Built-in C-speed array manipulation utilities.",
     "example": "FILL(a, V(5))\na[0] = V(1)\nSORT(a)\nN = FIND(a, V(5))", "insert": "SORT(arr)", "back": 0,
     "aliases": ["fill", "copy", "length", "len", "find", "search", "sort"]},
    {"name": "#STR(s) / FMT / INPUT / {expr}", "category": "Strings (v7)",
     "syntax": '#STR(s) = "UCAT"  FMT(dst, "{s} X={X}")  INPUT(dst, "NAME?")',
     "expected_output": 'Formats "UCAT X=42" into dst (16 str vars x 128 chars)',
     "description": "String declaration, {expr} interpolation formatting, and interactive console input.",
     "example": '#STR(s) = "HP"\n#screen E("{s}={X}")', "insert": '#STR(msg) = ""', "back": 1,
     "aliases": ["string", "str", "format", "fmt", "interpolate", "input", "prompt"]},
    {"name": "STRCAT / STRLEN / SUBSTR / STRFIND / STRCMP / CHR / ORD / TOSTR / TONUM",
     "category": "Strings (v7)",
     "syntax": 'STRCAT(s, "!")  STRLEN(s)  SUBSTR(dst, src, i, n)  TOSTR(s, X)  TONUM(s)',
     "expected_output": "Returns string length / comparison (-1,0,1) / char code / parsed float",
     "description": "Complete string manipulation, substring slicing, char/code & number conversion.",
     "example": '#STR(a) = "42"\nN = TONUM(a) W STRLEN(a)', "insert": 'STRCAT(s, "")', "back": 2,
     "aliases": ["concat", "strlen", "substr", "strfind", "strcmp", "chr", "ord", "tostr", "tonum"]},
    {"name": "#define / #if / #elif / #else / #endif", "category": "Preprocessor (v7)",
     "syntax": "#if TI83\n  UCW(80)\n#else\n  UCW(30)\n#endif",
     "expected_output": "Compiles only the matching target branch (TI83 / PC / user #define)",
     "description": "Conditional compilation for TI-83 CE vs PC vs custom flags.",
     "example": "#define DEBUG\n#ifdef DEBUG\n  #screen E(DBG)\n#endif", "insert": "#if PC\n    \n#else\n    \n#endif", "back": 0,
     "aliases": ["define", "undef", "if", "ifdef", "ifndef", "elif", "else", "endif", "macro"]},
    {"name": "TRY / CATCH / #throw", "category": "Error Handling (v7)",
     "syntax": "TRY( X = V(10) R V(0) ) CATCH(Z)( #screen E(ERR={Z}) )",
     "expected_output": "Catches div/0 (20), domain error (21), or #throw(code) into var Z without crashing",
     "description": "Structured exception recovery up to 8 nested TRY levels.",
     "example": "TRY( #throw(7) ) CATCH(Z)( N = Z )", "insert": "TRY(\n    \n) CATCH(Z)(\n    \n)", "back": 0,
     "aliases": ["try", "catch", "throw", "error", "exception"]},
    {"name": "#fopen / #fread / #fwrite / #fclose / #fexists / #fdelete", "category": "File & AppVar I/O (v7)",
     "syntax": '#fopen(0, "appvar:save", "w")  #fwrite(0, s, V(32))  #fclose(0)',
     "expected_output": "Returns 1 on open/close/exists/delete, bytes count on read/write (handles 0..3)",
     "description": 'Persistent storage supporting real host files and virtual TI "appvar:name" slots.',
     "example": '#fopen(0, "appvar:hi", "w")\n#fwrite(0, s, V(8))\n#fclose(0)',
     "insert": '#fopen(0, "appvar:save", "w")', "back": 0,
     "aliases": ["file", "fopen", "fread", "fwrite", "fclose", "fexists", "fdelete", "appvar", "save", "load"]},
    {"name": "#pack8 / #pack16 / #pack32 / #unpack8 / #unpack16 / #unpack32", "category": "Binary Packing (v7)",
     "syntax": "#pack16(buf, V(0), V(2026))   N = #unpack16(buf, V(0))",
     "expected_output": "Packs little-endian bytes into buf[off..] (#pack->1, #unpack->restored int)",
     "description": "Compact byte/16-bit/32-bit packing for files & network packets.",
     "example": "#pack16(pkt, V(0), V(1234))\nN = #unpack16(pkt, V(0))", "insert": "#pack16(pkt, V(0), X)", "back": 0,
     "aliases": ["pack", "unpack", "binary", "bytes", "packet"]},
    {"name": "#tcp / #http / #json / #net / #ser / O(#cmd)", "category": "Network & Hardware",
     "syntax": '#http(2, req, path)  #json(src, "key", dst)  O(#gpio)',
     "expected_output": "#json returns parsed num/1 & copies value to dst; O(#cmd) calls C/HAL hook",
     "description": "Sockets, HTTP parsing, JSON field extraction, UDP/UART packet buffers, and hardware bridge.",
     "example": '#json(cfg, "score", val)', "insert": '#json(src, "key", dst)', "back": 0,
     "aliases": ["tcp", "http", "json", "net", "ser", "wlan", "gpio", "adc", "uart", "hardware", "syscall"]},
    {"name": "#fixed / #qmul / #qdiv / #imul / #idiv / #rand / #argc / #argv", "category": "System & Fixed-Point",
     "syntax": "#fixed(on)  #imul(X, Y)  #rand(100)  #argc  #argv(0, s)",
     "expected_output": "#rand(n)->0..n-1 (or 0..1 float if n=0); #argc->CLI arg count",
     "description": "Fast integer/Q16.16 fixed-point mode, PRNG, and command-line argument access.",
     "example": "N = #rand(V(100))", "insert": "#rand(100)", "back": 0,
     "aliases": ["fixed", "qmul", "qdiv", "imul", "idiv", "rand", "random", "argc", "argv", "cli"]},
    {"name": "#mml / #sfx / #beep / #tone / #mus", "category": "Audio & Chiptune",
     "syntax": '#mml("t140 o4 c e g")  #sfx(1)  #beep(440, 120)  #tone(660, 140, 2)  #mus(1)',
     "expected_output": "Plays synthesized sound effects, waveforms (0..4), MML tracks, or MIDI OST",
     "description": "In-engine synth SFX (1..8), multi-voice MML chiptune tracker, and looping tracks.",
     "example": '#mml("t140 o4 c e g")\n#sfx(2)', "insert": "#sfx(1)", "back": 0,
     "aliases": ["sound", "audio", "sfx", "music", "mml", "beep", "tone", "mus"]},
    {"name": "Cf / Cl / Bg / Rc / Sp / Bl / #pack / #fog / #scare", "category": "256-Color PPU & 3D",
     "syntax": "Cf(c)  Cl(x,y,h,tex,l)  Bg(pa,mode,tint)  Rc(map,zb,px,py,pa,anim)  Sp(...)  Bl(...)",
     "expected_output": "Renders 256-color Doom PLAYPAL sky/walls/raycast/3D sprites onto 160x120 / 640x360 PPU",
     "description": "Hardware-style raycaster PPU + atmospheric flashlight fog & true-color overlays.",
     "example": "Bg(A, V(1), V(0))\nRc(map, zb, X, Y, A, V(0))\nU", "insert": "Rc(map, zb, X, Y, N, V(0))", "back": 0,
     "aliases": ["doom", "raycast", "3d", "ppu", "fog", "scare", "sprite3d", "blit"]},
]


def search_command_catalog(query: str) -> Tuple[Optional[str], List[Dict[str, object]]]:
    """Search UCAT commands by name, alias, output, or description (with 'Did you mean' fuzzy fallback)."""
    q = (query or "").strip()
    if not q:
        return None, list(COMMAND_CATALOG)
    ql = q.lower().lstrip("#")
    q_words = [w for w in re.split(r"[\s_()]+", q.lower()) if w]
    scored: List[Tuple[int, Dict[str, object]]] = []
    fuzzy_best: Optional[Tuple[int, str]] = None

    for item in COMMAND_CATALOG:
        name = str(item["name"])
        nl = name.lower()
        nl_bare = re.split(r"[\s(/]", nl.lstrip("#"))[0]
        syn_l = str(item["syntax"]).lower()
        aliases = [str(a).lower() for a in item["aliases"]]  # type: ignore[arg-type]
        blob = " ".join([nl, syn_l, str(item["category"]).lower(), str(item["expected_output"]).lower(), str(item["description"]).lower(), " ".join(aliases)])

        score = 0
        if ql == nl_bare or q.lower() == nl:
            score += 200
        elif nl_bare.startswith(ql) or nl.startswith(q.lower()):
            score += 140
        if ql in aliases:
            score += 130
        elif any(a.startswith(ql) for a in aliases):
            score += 95
        if q.lower() in blob:
            score += 75
        if q_words and all(w in blob for w in q_words):
            score += 65

        best_dist = min(
            [_damerau_levenshtein(ql, tok) for tok in ([nl_bare] + aliases) if tok] or [99]
        )
        max_allow = 1 if len(ql) <= 3 else (2 if len(ql) <= 7 else 3)
        if best_dist <= max_allow:
            fscore = max(20, 90 - best_dist * 24)
            score = max(score, fscore)
            if fuzzy_best is None or best_dist < fuzzy_best[0]:
                fuzzy_best = (best_dist, name)

        if score > 0:
            scored.append((score, item))

    scored.sort(key=lambda pair: (-pair[0], len(str(pair[1]["name"]))))
    results = [it for _sc, it in scored]
    did_you_mean = None
    if fuzzy_best is not None and results and not any(
        str(r["name"]).lower().lstrip("#").startswith(ql) or ql in [str(a).lower() for a in r["aliases"]]  # type: ignore[arg-type]
        for r in results[:2]
    ):
        did_you_mean = fuzzy_best[1]
    return did_you_mean, results


ALL_UCAT_KEYWORDS = [
    "CRA", "CR", "DSP", "UH", "UV", "UCW", "UWC", "IUC", "Mo", "Si", "Co", "Ta",
    "Sq", "Fl", "Ab", "Ne", "St", "Bt", "An", "Or", "If", "Else", "Elif", "Els", "Elf",
    "RUL", "For", "Brk", "Cnt", "Swt", "Cas", "Def", "Ret", "AND", "OR", "NOR", "XOR",
    "SHL", "SHR", "BNT", "NOT", "Pw", "As", "Ac", "At", "At2", "Ln", "Lg", "Ex", "RND",
    "CEL", "SGN", "MIN", "MAX", "CLP", "LRP", "STRCAT", "STRLEN", "SUBSTR", "STRFIND",
    "STRCMP", "CHR", "ORD", "TOSTR", "TONUM", "FMT", "INPUT", "FILL", "COPY", "LENGTH",
    "FIND", "SORT", "TRY", "CATCH", "Cf", "Cl", "Bg", "Rc", "Sp", "Bl", "V", "W", "A", "M", "R", "E", "U", "J", "O",
]

ALL_DIRECTIVE_NAMES = [
    "ARY", "DATA", "De", "STR", "STRUCT", "ENUM", "loc", "define", "undef", "ifdef", "ifndef",
    "if", "elif", "else", "endif", "screen", "screenti83", "screenpc", "IUCAT0", "IUCAT1",
    "w", "cls", "rgb", "color", "rect", "box", "line", "circle", "disc", "tilemap", "sprite2d",
    "mml", "net", "ser", "sfx", "beep", "tone", "mus", "fixed", "qmul", "qdiv", "imul", "idiv",
    "rand", "time", "mousex", "mousey", "lastkey", "halt", "stop", "wait", "pack8", "pack16",
    "pack32", "pack", "unpack8", "unpack16", "unpack32", "fog", "scare", "fopen", "fread",
    "fwrite", "fclose", "fexists", "fdelete", "tcp", "http", "json", "throw", "every",
    "stoptimer", "dt", "clock", "argc", "argv",
]

# Maps common C/Python/English terms -> UCAT idiomatic equivalents ("Did you mean ...?")
CODE_HABIT_MAP: Dict[str, Tuple[str, str, int, str]] = {
    "print": ("#screen E()", '#screen E("")', 2, "Print text/variables to screen in UCAT"),
    "println": ("#screen E()", '#screen E("")', 2, "Print line to screen in UCAT"),
    "printf": ("#screen E()", '#screen E("{X}")', 1, "Formatted print using {expr} inside quotes"),
    "echo": ("#screen E()", '#screen E("")', 2, "Print output to BOTH PC & TI-83"),
    "while": ("RUL(cond)(...)", "RUL( )(\n    \n)", 7, "Repeat-Until loop (UCAT runs until cond is true) or (( ... ))"),
    "repeat": ("RUL(cond)(...)", "RUL( )(\n    \n)", 7, "Repeat-Until loop in UCAT"),
    "for": ("For(v, start, end)(...)", "For(Y, V(0), V(5))(\n    \n)", 2, "Counted loop (counter must be N/X/Y/Z or #loc)"),
    "else": ("Els(...)", "Els(\n    \n)", 2, "Else branch (also accepts Else(...))"),
    "elif": ("Elf(cond)(...)", "Elf( )(\n    \n)", 7, "Else-If branch (also accepts Elif(...))"),
    "switch": ("Swt(e)( Cas(...) Def(...) )", "Swt(N)(\n    Cas(V(1))(  )\n    Def(  )\n)", 10, "Multi-way switch/case dispatch"),
    "case": ("Cas(v)(...)", "Cas(V(1))(  )", 2, "Case arm inside Swt(...)"),
    "default": ("Def(...)", "Def(  )", 2, "Fallback arm inside Swt(...)"),
    "return": ("Ret(expr)", "Ret()", 1, "Return value from @fn(...) back to J(fn(...))"),
    "break": ("Brk", "Brk", 0, "Exit innermost For / RUL / Swt / (( loop"),
    "continue": ("Cnt", "Cnt", 0, "Jump to next iteration of For / RUL / (("),
    "sqrt": ("Sq(x)", "Sq()", 1, "Square root (or R(x))"),
    "pow": ("Pw(b, e)", "Pw(V(2), V(3))", 0, "Exponentiation b^e"),
    "power": ("Pw(b, e)", "Pw(V(2), V(3))", 0, "Exponentiation b^e"),
    "round": ("RND(x)", "RND()", 1, "Round float to nearest integer"),
    "ceil": ("CEL(x)", "CEL()", 1, "Round up to ceiling integer"),
    "floor": ("Fl(x)", "Fl()", 1, "Round down to floor integer"),
    "abs": ("Ab(x)", "Ab()", 1, "Absolute value |x|"),
    "sign": ("SGN(x)", "SGN()", 1, "Sign (-1, 0, or +1)"),
    "clamp": ("CLP(x, lo, hi)", "CLP(X, V(0), V(100))", 0, "Clamp x into [lo, hi]"),
    "lerp": ("LRP(a, b, t)", "LRP(V(0), V(100), V(0.5))", 0, "Linear blend a + (b-a)*t"),
    "min": ("MIN(a, b)", "MIN(X, Y)", 0, "Smaller of a and b"),
    "max": ("MAX(a, b)", "MAX(X, Y)", 0, "Larger of a and b"),
    "sleep": ("UCW(ms)", "UCW(100)", 1, "Sleep ms milliseconds (non-blocking timer-safe)"),
    "delay": ("UCW(ms)", "UCW(100)", 1, "Delay execution by ms milliseconds"),
    "wait": ("UCW(ms)", "UCW(100)", 1, "Wait ms milliseconds"),
    "timer": ("UWC(ms) E J(fn)", "UWC(500) E J()", 1, "Schedule non-blocking timed call (or #every(ms, fn))"),
    "interval": ("#every(ms, fn)", "#every(1000, tick)", 0, "Run @fn repeatedly every ms"),
    "string": ('#STR(s) = ""', '#STR(s) = ""', 1, "Declare string variable (up to 16 vars x 128B)"),
    "format": ('FMT(s, "{X}")', 'FMT(s, "{X}")', 1, "Format interpolated string into s"),
    "struct": ("#STRUCT(T) { ... }", "#STRUCT(Obj) { x, y, hp }", 0, "Define named struct fields"),
    "enum": ("#ENUM(E) { ... }", "#ENUM(State) { IDLE, RUN = 10 }", 0, "Define named integer constants"),
    "array": ("#ARY(name) X=V(w) Y=V(1)", "#ARY(arr) X=V(16) Y=V(1)", 0, "Declare 1D/2D array"),
    "local": ("#loc(name)", "#loc(tmp)", 0, "Declare local scratch variables inside @func"),
    "pixel": ("DSP(X= Y=)", "DSP(X=V(64) Y=V(32))", 0, "Plot single pixel on screen"),
    "hline": ("UH(X= Y=)", "UH(X=V(100) Y=V(32))", 0, "Draw horizontal line from last point"),
    "vline": ("UV(X= Y=)", "UV(X=V(64) Y=V(50))", 0, "Draw vertical line from last point"),
    "flush": ("U", "U", 0, "Display Until: flush graphics buffer to LCD/PC"),
    "clear": ("#cls / CRA", "#cls", 0, "#cls clears screen only; CRA resets N,X,Y,Z too"),
    "halt": ("#halt", "#halt", 0, "Stop program execution cleanly"),
    "try": ("TRY(...) CATCH(Z)(...)", "TRY(\n    \n) CATCH(Z)(\n    \n)", 0, "Catch runtime errors / #throw(code) into Z"),
    "catch": ("CATCH(Z)(...)", "CATCH(Z)(\n    \n)", 2, "Handle error code caught from TRY(...)"),
    "throw": ("#throw(code)", "#throw(1)", 1, "Raise structured exception caught by TRY/CATCH"),
    "fopen": ('#fopen(0, "appvar:s", "w")', '#fopen(0, "appvar:save", "w")', 0, "Open host file or TI AppVar stream"),
    "len": ("LENGTH(arr) / STRLEN(s)", "LENGTH(arr)", 0, "Array length or string length (STRLEN)"),
    "sizeof": ("LENGTH(arr)", "LENGTH(arr)", 0, "Return declared array size"),
    "not": ("NOT(x)", "NOT()", 1, "Logical NOT (1 if x==0 else 0)"),
    "sin": ("Si(x)", "Si()", 1, "Sine in radians"),
    "cos": ("Co(x)", "Co()", 1, "Cosine in radians"),
    "tan": ("Ta(x)", "Ta()", 1, "Tangent in radians"),
    "atan2": ("At2(y, x)", "At2(Y, X)", 0, "2-argument arctangent in radians"),
    "random": ("#rand(max)", "#rand(10)", 1, "Random integer 0..max-1 (0..1 float if max=0)"),
    "rand": ("#rand(max)", "#rand(10)", 1, "Random integer 0..max-1 (0..1 float if max=0)"),
    "input": ('INPUT(s, "PROMPT?")', 'INPUT(s, "?")', 2, "Prompt user for string input into #STR var s"),
}

CONSTRUCT_GUIDANCE: List[Tuple[str, str, str]] = [
    (r"For\(\s*$", "For(var, start, end[, step])( body )",
     "1st arg must be scalar N/X/Y/Z or #loc variable (not arr[i]). Supports Brk and Cnt inside body."),
    (r"RUL\(\s*$", "RUL(stop_condition)( body )",
     "Repeat-Until loop: runs body at least once until stop_condition != 0. Example: RUL(Y E V(5))( Y = Y W V(1) )."),
    (r"UWC\([^()]*\)\s*$", "UWC(ms) E J(label)",
     "Non-blocking timer! Always put 'E' (or 'F') before J(target): e.g. UWC(500) E J(heartbeat)."),
    (r"#every\([^()]*$", "#every(ms, fn_name)",
     "Starts repeating timer calling @fn_name every ms ms without blocking. Stop with #stoptimer(fn_name)."),
    (r"Swt\([^()]*$", "Swt(expr)( Cas(v)(...) Def(...) )",
     "Switch value with Cas(V(1))( ... ) arms and optional Def( ... ) fallback. No fallthrough!"),
    (r"TRY\(\s*$", "TRY( ... ) CATCH(Z)( ... )",
     "Catches div/0 (err=20), bad Sq/Ln/As domain (err=21), or #throw(code) into var Z without crashing."),
    (r"#fopen\([^()]*$", '#fopen(handle_0_to_3, path_str, "w"|"r"|"a")',
     'Opens real file or virtual "appvar:name". Returns 1 on success, 0 on failure.'),
    (r"#json\([^()]*$", '#json(src_str, "key", dst_str)',
     'Extracts JSON field "key" into dst_str and returns its numeric value (or 1 for string/true).'),
    (r"#STRUCT\([^()]*$", "#STRUCT(TypeName) { f1, f2, ... }",
     "Define record fields, then allocate with #ARY(objs) X=V(8) as TypeName and access objs[0].f1."),
    (r"#ENUM\([^()]*$", "#ENUM(EnumName) { A, B = 10 }",
     "Defines named constants (use A or EnumName.A anywhere in expressions)."),
    (r"#tilemap\([^()]*$", "#tilemap(map_ary, tiles, cam_x, cam_y, tile_sz, flags)",
     "Blits scrolling 2D tilemap using map array values and palette colors."),
    (r"#sprite2d\([^()]*$", "#sprite2d(sheet_ary, id, x, y, size_px, flags)",
     "Blits 2D sprite centered at (x,y); flags: 1=HFlip, 2=VFlip."),
]


def _strip_ucat_comments(src: str) -> str:
    """Strip _comment_ blocks without misinterpreting '_' inside identifiers or strings."""
    out: List[str] = []
    i, n = 0, len(src)
    while i < n:
        ch = src[i]
        if ch == '"':
            j = i + 1
            while j < n:
                if src[j] == "\\" and j + 1 < n:
                    j += 2
                    continue
                if src[j] == '"':
                    j += 1
                    break
                j += 1
            out.append(src[i:j])
            i = j
        elif ch.isalpha() or ch.isdigit():
            j = i + 1
            while j < n and (src[j].isalnum() or src[j] == "_"):
                j += 1
            out.append(src[i:j])
            i = j
        elif ch == "_":
            end = src.find("_", i + 1)
            if end < 0:
                break
            out.append(" ")
            i = end + 1
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def extract_program_symbols(src: str) -> Dict[str, object]:
    """Scan partial or complete UCAT source to discover declared user symbols."""
    clean = _strip_ucat_comments(src or "")
    labels: List[str] = []
    funcs: Dict[str, List[str]] = {}
    for m in re.finditer(r"@([A-Za-z][A-Za-z0-9_]*)(?:\(([^)]*)\))?", clean):
        nm = m.group(1)
        if nm == "end":
            continue
        if nm not in labels:
            labels.append(nm)
        if m.group(2) is not None and nm not in funcs:
            funcs[nm] = [a.strip() for a in m.group(2).split(",") if a.strip()]

    structs: Dict[str, List[str]] = {}
    for m in re.finditer(r"#STRUCT\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)\s*\{([^}]*)\}", clean):
        structs[m.group(1)] = [f.strip() for f in m.group(2).split(",") if f.strip()]

    arrays: Dict[str, Optional[str]] = {}
    for m in re.finditer(
        r"#ARY\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)(?:[^\n]*?\bas\s+([A-Za-z][A-Za-z0-9_]*))?", clean
    ):
        arrays[m.group(1)] = m.group(2)
    for m in re.finditer(r"#DATA\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)", clean):
        arrays.setdefault(m.group(1), None)

    enums: Dict[str, List[str]] = {}
    enum_members: List[str] = []
    for m in re.finditer(r"#ENUM\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)\s*\{([^}]*)\}", clean):
        members: List[str] = []
        for raw_m in m.group(2).split(","):
            mn = raw_m.split("=", 1)[0].strip()
            if mn:
                members.append(mn)
                if mn not in enum_members:
                    enum_members.append(mn)
        enums[m.group(1)] = members

    strings = re.findall(r"#STR\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)", clean)
    aliases = re.findall(r"#De\(\s*([A-Za-z][A-Za-z0-9_]*)\s*,", clean)
    defines = re.findall(r"#define\s+([A-Za-z][A-Za-z0-9_]*)", clean)
    locals_l: List[str] = []
    for m in re.finditer(r"#loc\(([^)]*)\)", clean):
        for raw_l in m.group(1).split(","):
            lnm = raw_l.split("=", 1)[0].strip()
            if lnm and lnm not in locals_l:
                locals_l.append(lnm)

    return {
        "labels": labels,
        "funcs": funcs,
        "structs": structs,
        "arrays": arrays,
        "enums": enums,
        "enum_members": enum_members,
        "strings": list(dict.fromkeys(strings)),
        "aliases": list(dict.fromkeys(aliases)),
        "defines": list(dict.fromkeys(defines)),
        "locals": locals_l,
    }


def _best_fuzzy_matches(token: str, candidates: List[str], limit: int = 5) -> List[str]:
    tl = token.lower()
    if not tl:
        return candidates[:limit]
    scored: List[Tuple[int, str]] = []
    for cand in candidates:
        cl = cand.lower()
        if cl == tl:
            scored.append((0, cand))
            continue
        if cl.startswith(tl):
            scored.append((1, cand))
            continue
        dist = _damerau_levenshtein(tl, cl)
        max_d = 1 if len(tl) <= 3 else (2 if len(tl) <= 7 else 3)
        if dist <= max_d:
            scored.append((2 + dist, cand))
        elif len(tl) >= 3 and tl in cl:
            scored.append((6, cand))
    scored.sort(key=lambda x: (x[0], len(x[1]), x[1].lower()))
    out: List[str] = []
    for _, c in scored:
        if c not in out:
            out.append(c)
        if len(out) >= limit:
            break
    return out


def _catalog_hint_for_token(tok: str) -> str:
    _, res = search_command_catalog(tok)
    if res:
        top = res[0]
        return f"{top['syntax']}  ->  {top['expected_output']}  ({top['description']})"
    return ""


def suggest_code_help(
    line_before_cursor: str,
    source_context: str = "",
    error: Optional[ucat.UcatError] = None,
    full_line: str = "",
) -> Dict[str, object]:
    """
    Thorough UCAT code helper providing 'Did you mean ...?' fuzzy corrections,
    symbol-aware completions (@labels, #ARY, #STRUCT fields, #ENUM members), and syntax help.
    """
    syms = extract_program_symbols(source_context)
    labels: List[str] = syms["labels"]  # type: ignore[assignment]
    funcs: Dict[str, List[str]] = syms["funcs"]  # type: ignore[assignment]
    structs: Dict[str, List[str]] = syms["structs"]  # type: ignore[assignment]
    arrays: Dict[str, Optional[str]] = syms["arrays"]  # type: ignore[assignment]
    enums: Dict[str, List[str]] = syms["enums"]  # type: ignore[assignment]

    # 1. IUC(Key) key completion + fuzzy "Did you mean?"
    m_iuc = re.search(r"IUC\(\s*([A-Za-z0-9_]*)$", line_before_cursor)
    if m_iuc:
        frag = m_iuc.group(1)
        fl = frag.lower()
        picks = [k for k in ALL_KEY_NAMES if k.lower().startswith(fl)]
        banner = "Keyboard / Mouse Key (IUC):"
        if not picks and frag:
            picks = _best_fuzzy_matches(frag, ALL_KEY_NAMES, limit=8)
            if picks:
                banner = f"Did you mean IUC({picks[0]})?"
        if not picks:
            picks = ALL_KEY_NAMES
        items = [(k, f"{k})", len(frag), 0, f"Insert key IUC({k})") for k in picks[:9]]
        return {
            "banner": banner,
            "detail": "IUC(Key) evaluates to 1 while pressed/latched, else 0. Supports Arrows, WASD, Enter, Space, Esc, 2nd, Clear, Click, Any.",
            "did_you_mean": f"IUC({picks[0]})" if ("Did you mean" in banner and picks) else None,
            "pills": items,
        }

    # 2. #color(name) completion + fuzzy "Did you mean?"
    m_col = re.search(r"#color\(\s*([A-Za-z]*)$", line_before_cursor)
    if m_col:
        frag = m_col.group(1)
        fl = frag.lower()
        all_cols = sorted(ucat.COLOR_PRESETS)
        names = [c for c in all_cols if c.startswith(fl)]
        banner = "Named Color (#color):"
        if not names and frag:
            names = _best_fuzzy_matches(frag, all_cols, limit=8)
            if names:
                banner = f"Did you mean #color({names[0]})?"
        if not names:
            names = all_cols
        items = [(c, f"{c})", len(frag), 0, f"RGB {ucat.COLOR_PRESETS[c]}") for c in names[:9]]
        return {
            "banner": banner,
            "detail": "Sets active true-RGB / TI-83 PLAYPAL color for #rect, #box, #line, #circle, #disc, and #w.",
            "did_you_mean": f"#color({names[0]})" if ("Did you mean" in banner and names) else None,
            "pills": items,
        }

    # 3. Hardware bridge O(#cmd)
    m_sys = re.search(r"O\(#([A-Za-z0-9_]*)$", line_before_cursor)
    if m_sys:
        frag = m_sys.group(1)
        cmds_all = ["gpio", "adc", "pwm", "mus", "wlan", "i2c", "spi", "uart", "ble"]
        cmds = [c for c in cmds_all if c.startswith(frag.lower())] or _best_fuzzy_matches(frag, cmds_all, 6) or cmds_all
        items = [(f"#{c}", f"{c})", len(frag), 0, f"Hardware syscall O(#{c})") for c in cmds]
        return {
            "banner": f"Did you mean O(#{cmds[0]})?" if (frag and cmds and not cmds[0].startswith(frag.lower())) else "Hardware Bridge O(#cmd):",
            "detail": "Passes N, X, Y, Z registers to HAL / hardware driver callback O(#cmd).",
            "did_you_mean": None,
            "pills": items,
        }

    # 4. Dot completion: Struct field (arr[i].fld) or Enum member (EN.MEM)
    m_dot = re.search(r"([A-Za-z][A-Za-z0-9_]*)(?:\[[^\]]*\])?\.([A-Za-z0-9_]*)$", line_before_cursor)
    if m_dot:
        base, frag = m_dot.group(1), m_dot.group(2)
        cands: List[str] = []
        kind_desc = "Member"
        if base in enums:
            cands = enums[base]
            kind_desc = f"#ENUM({base}) constant"
        elif base in arrays and arrays[base] in structs:
            cands = structs[arrays[base]]  # type: ignore[index]
            kind_desc = f"#STRUCT({arrays[base]}) field on {base}[]"
        else:
            for fl in structs.values():
                for fnm in fl:
                    if fnm not in cands:
                        cands.append(fnm)
        if cands:
            picks = [c for c in cands if c.lower().startswith(frag.lower())]
            banner = f"{kind_desc} completion:"
            if not picks and frag:
                picks = _best_fuzzy_matches(frag, cands, 7)
                if picks:
                    banner = f"Did you mean '{base}.{picks[0]}'?" if base in enums else f"Did you mean '.{picks[0]}'?"
            if not picks:
                picks = cands
            items = [(p, p, len(frag), 0, f"Insert {kind_desc} '{p}'") for p in picks[:8]]
            return {
                "banner": banner,
                "detail": f"Valid fields/constants for '{base}': {', '.join(cands[:12])}",
                "did_you_mean": picks[0] if picks else None,
                "pills": items,
            }

    # 5. Label/Function completion inside J(...), #every(..., ), #stoptimer(...)
    m_jmp = re.search(r"(?:J\(|#every\([^,]+,\s*|#stoptimer\(\s*)([A-Za-z0-9_]*)$", line_before_cursor)
    if m_jmp and labels:
        frag = m_jmp.group(1)
        picks = [lb for lb in labels if lb.lower().startswith(frag.lower())]
        banner = "Jump / Subroutine Target:"
        if not picks and frag:
            picks = _best_fuzzy_matches(frag, labels, 7)
            if picks:
                banner = f"Did you mean '{picks[0]}'?"
        if not picks:
            picks = labels
        items = []
        for lb in picks[:8]:
            if lb in funcs and "(" in line_before_cursor.split()[-1] and "J(" in line_before_cursor:
                args_s = ", ".join(funcs[lb])
                lbl_s = f"{lb}({args_s})"
                rep_s = f"{lb}()" if line_before_cursor.endswith("J(" + frag) else lb
                items.append((lbl_s, rep_s if line_before_cursor.endswith("J(" + frag) else lb, len(frag), 0, f"Call @{lbl_s}"))
            else:
                items.append((lb, lb, len(frag), 0, f"Target @{lb}"))
        return {
            "banner": banner,
            "detail": f"Declared @labels in file: {', '.join('@' + x for x in labels[:12])}",
            "did_you_mean": picks[0] if ("Did you mean" in banner and picks) else None,
            "pills": items,
        }

    # 5b. Closed J(unknown_label) right before cursor (e.g. "J(gam_ovr)" with auto-closed paren)
    m_jmp_done = re.search(r"J\(\s*([A-Za-z][A-Za-z0-9_]*)\s*\)$", line_before_cursor)
    if m_jmp_done and labels:
        frag = m_jmp_done.group(1)
        if frag not in labels:
            picks = [lb for lb in labels if lb.lower() == frag.lower()] or _best_fuzzy_matches(frag, labels, 7)
            if picks:
                return {
                    "banner": f"Did you mean '{picks[0]}' in J({picks[0]})?",
                    "detail": f"@{frag} is not declared. Declared @labels: {', '.join('@' + x for x in labels[:12])}",
                    "did_you_mean": picks[0],
                    "pills": [(f"-> J({p})", f"J({p})", len(m_jmp_done.group(0)), 0, f"Fix jump target -> @{p}") for p in picks[:6]],
                }

    # 6. Directive completion & fuzzy "Did you mean #...?"
    m_hash = re.search(r"(#[A-Za-z0-9_]*)$", line_before_cursor)
    if m_hash:
        typed = m_hash.group(1)
        low = typed.lower()
        bare = low.lstrip("#")
        if low.startswith("#scr"):
            items = [
                ("screenti83", "#screenti83 E()", len(typed), 1, "Output to TI-83 CE Screen only"),
                ("screenpc", "#screenpc E()", len(typed), 1, "Output to PC Screen only"),
                ("#screen E()", "#screen E()", len(typed), 1, "Output to BOTH screens"),
                ("#screen #w()", "#w()", len(typed), 1, "Draw 5x7 text directly on LCD"),
            ]
            return {
                "banner": "Choose target screen (#screen -> screenti83 or screenpc):",
                "detail": "#screen E(...) prints to BOTH PC & TI-83; #screenti83 targets calculator only; #screenpc targets desktop only.",
                "did_you_mean": None,
                "pills": items,
            }
        matched = [
            it for it in ALL_DIRECTIVE_SUGGESTIONS
            if it[0].lower().lstrip("#").startswith(bare) or it[1].lower().startswith(low)
        ]
        banner = "Directives (#):"
        did = None
        if not matched and bare:
            # Fuzzy match directives AND check if user typed a keyword like #for or #while with '#'
            if bare in CODE_HABIT_MAP:
                cname, rep, bk, desc = CODE_HABIT_MAP[bare]
                did = cname
                banner = f"Did you mean '{cname}'? (no '#' needed)"
                items = [(cname, rep, len(typed), bk, desc)]
                return {"banner": banner, "detail": desc, "did_you_mean": did, "pills": items}
            fdirs = _best_fuzzy_matches(bare, ALL_DIRECTIVE_NAMES, 6)
            if fdirs:
                did = "#" + fdirs[0]
                banner = f"Did you mean '#{fdirs[0]}'?"
                for fd in fdirs:
                    for it in ALL_DIRECTIVE_SUGGESTIONS:
                        if it[0].lower().lstrip("#").startswith(fd.lower()) and it not in matched:
                            matched.append(it)
                            break
                    else:
                        matched.append((f"#{fd}", f"#{fd}()", 1, f"Directive #{fd}"))
        if not matched:
            matched = ALL_DIRECTIVE_SUGGESTIONS
        items = [(lbl, ins, len(typed), back, desc) for lbl, ins, back, desc in matched[:8]]
        top_hint = _catalog_hint_for_token(matched[0][0]) if matched else ""
        return {
            "banner": banner,
            "detail": top_hint or "Use # for built-in directives (#screen, #w, #ARY, #STR, #STRUCT, #ENUM, #fopen, #every).",
            "did_you_mean": did,
            "pills": items,
        }

    # 7. Check construct guidance when typing inside For(, RUL(, UWC(, #every(, Swt(, TRY(, #fopen(, etc.
    for pat, syn_title, guide_txt in CONSTRUCT_GUIDANCE:
        if re.search(pat, line_before_cursor):
            return {"banner": f"Syntax: {syn_title}", "detail": guide_txt, "did_you_mean": None, "pills": []}

    # 8. Word at cursor: detect C/Python habits, lowercase/typo keywords, or mistyped user symbols!
    m_word = re.search(r"([A-Za-z][A-Za-z0-9_]*)$", line_before_cursor)
    if m_word:
        w = m_word.group(1)
        wl = w.lower()
        exact_known = set(ALL_UCAT_KEYWORDS) | {"N", "X", "Y", "Z", "as"} | set(labels) | set(arrays) | set(syms["strings"]) | set(syms["aliases"]) | set(syms["defines"]) | set(syms["locals"]) | set(syms["enum_members"]) | set(enums) | set(structs)  # type: ignore[arg-type]
        if wl in CODE_HABIT_MAP and w not in exact_known:
            cname, rep, bk, desc = CODE_HABIT_MAP[wl]
            return {
                "banner": f"Did you mean '{cname}'?",
                "detail": f"Instead of '{w}', UCAT uses {cname}: {desc}.",
                "did_you_mean": cname,
                "pills": [(f"Did you mean {cname}", rep, len(w), bk, desc)],
            }
        if w not in exact_known and len(w) >= 2:
            # Bare directive written without '#'? (e.g. screenti83, screen, every, fopen, cls)
            if wl in [d.lower() for d in ALL_DIRECTIVE_NAMES]:
                dname = next(d for d in ALL_DIRECTIVE_NAMES if d.lower() == wl)
                rep = f"#{dname} E()" if dname in ("screen", "screenti83", "screenpc") else f"#{dname}()"
                bk = 1
                if dname in ("cls", "halt", "stop", "dt", "argc", "time", "mousex", "mousey", "lastkey"):
                    rep, bk = f"#{dname}", 0
                return {
                    "banner": f"Did you mean '#{dname}'? (missing '#')",
                    "detail": f"Add '#' before '{dname}' in UCAT. {_catalog_hint_for_token(dname)}",
                    "did_you_mean": f"#{dname}",
                    "pills": [(f"-> #{dname}", rep, len(w), bk, f"Insert missing '#' -> #{dname}")],
                }
            # Lowercase UCAT keyword?
            lc_hit = next((k for k in ALL_UCAT_KEYWORDS if k.lower() == wl and k != w), None)
            if lc_hit:
                rep = f"{lc_hit}()" if lc_hit in ("DSP", "UH", "UV", "UCW", "UWC", "IUC", "If", "Else", "Elif", "Els", "Elf", "For", "RUL", "Swt", "Cas", "Def", "Ret", "TRY", "CATCH", "V", "J", "O", "Sq", "Fl", "Ab", "Si", "Co", "Ta", "Pw", "As", "Ac", "At", "At2", "Ln", "Lg", "Ex", "RND", "CEL", "SGN", "MIN", "MAX", "CLP", "LRP", "FILL", "COPY", "LENGTH", "FIND", "SORT", "STRCAT", "STRLEN", "SUBSTR", "STRFIND", "STRCMP", "CHR", "ORD", "TOSTR", "TONUM", "FMT", "INPUT", "NOT", "BNT") else lc_hit
                bk = 1 if rep.endswith("()") else 0
                return {
                    "banner": f"Did you mean '{lc_hit}'? (UCAT is case-sensitive)",
                    "detail": _catalog_hint_for_token(lc_hit) or f"UCAT keywords are case-sensitive: write '{lc_hit}' instead of '{w}'.",
                    "did_you_mean": lc_hit,
                    "pills": [(f"-> {rep}", rep, len(w), bk, f"Fix casing -> {lc_hit}")],
                }
            # Fuzzy search across UCAT keywords + directives + user symbols!
            user_syms = list(dict.fromkeys(list(arrays.keys()) + syms["strings"] + syms["aliases"] + syms["locals"] + syms["enum_members"] + labels))  # type: ignore[arg-type]
            f_user = _best_fuzzy_matches(w, user_syms, 3)
            f_kw = _best_fuzzy_matches(w, ALL_UCAT_KEYWORDS, 3)
            f_all = f_user + [k for k in f_kw if k not in f_user]
            if f_all:
                pills = []
                for c in f_all[:4]:
                    is_fn = c in ALL_UCAT_KEYWORDS and c not in ("CRA", "Brk", "Cnt", "U", "W", "A", "M", "R", "E", "Mo", "Ne", "St", "Bt", "An", "Or", "AND", "OR", "NOR", "XOR", "SHL", "SHR")
                    rep = f"{c}()" if (is_fn and len(c) >= 2) else c
                    pills.append((f"-> {rep}", rep, len(w), 1 if rep.endswith("()") else 0, f"Replace '{w}' with '{c}'"))
                return {
                    "banner": f"Did you mean '{f_all[0]}'?",
                    "detail": _catalog_hint_for_token(f_all[0]) or f"Replace unknown '{w}' with closest match '{f_all[0]}'.",
                    "did_you_mean": f_all[0],
                    "pills": pills,
                }

    # 9. Active error guidance fallback
    if error is not None:
        exp = explain_error_thoroughly(source_context, error)
        return {
            "banner": exp["short_title"],
            "detail": exp["detail"],
            "did_you_mean": exp.get("did_you_mean"),
            "pills": [
                ("screenti83", "#screenti83 E()", 0, 1, "Print on TI-83 screen"),
                ("screenpc", "#screenpc E()", 0, 1, "Print on PC screen"),
                ("For(...)", "For(Y, V(0), V(5))(\n    \n)", 0, 2, "Counted loop template"),
                ("UWC Timer", "UWC(500) E J()", 0, 1, "Non-blocking timer"),
            ],
        }

    return {
        "banner": "Helper Ready: type #screen, For(, RUL(, UWC(, or mistype any command for 'Did you mean?'",
        "detail": "Shortcuts: Ctrl+Space or Tab accepts top pill; use Search Cmd above to check any command's output & syntax.",
        "did_you_mean": None,
        "pills": [
            ("screenti83", "#screenti83 E()", 0, 1, "Print on TI-83 screen"),
            ("screenpc", "#screenpc E()", 0, 1, "Print on PC screen"),
            ('#w("")', '#w("")', 0, 2, "Write text onto pixel canvas"),
            ("#color(cyan)", "#color(cyan)", 0, 0, "Set RGB color"),
            ("#sfx(1)", "#sfx(1)", 0, 1, "Play arcade SFX"),
        ],
    }


def suggest_corrector_items(line_before_cursor: str, source_context: str = "") -> Tuple[str, List[Tuple[str, str, int, int, str]]]:
    """
    Analyze text immediately before the cursor and return:
      (hint_banner, [(pill_label, replacement_text, replace_len, cursor_back, tooltip), ...])
    """
    res = suggest_code_help(line_before_cursor, source_context=source_context)
    return str(res["banner"]), list(res["pills"])  # type: ignore[arg-type]


def explain_error_thoroughly(src: str, err: Optional[ucat.UcatError]) -> Dict[str, Optional[str]]:
    """Produce a plain-English 'Did you mean ...?' + explanation + fix example for a compile error."""
    if err is None:
        return {"short_title": "Ready", "detail": "", "did_you_mean": None, "example": ""}
    lines = src.splitlines()
    ln = lines[err.line - 1] if 1 <= err.line <= len(lines) else ""
    syms = extract_program_symbols(src)
    labels: List[str] = syms["labels"]  # type: ignore[assignment]
    arrays: Dict[str, Optional[str]] = syms["arrays"]  # type: ignore[assignment]
    fix = compute_autofix(src, err)
    did: Optional[str] = None
    detail = err.message
    example = ""

    if "Expected 'E'" in err.message and "UWC(" in ln:
        did = "UWC(ms) E J(label)"
        detail = "UWC requires 'E' (or 'F') between UWC(ms) and J(target). UWC schedules the timer without blocking."
        example = "UWC(500) E J(heartbeat)"
    elif "Expected 'E'" in err.message and re.search(r"#screen", ln):
        did = "#screen E(...)"
        detail = "Screen print directives need 'E(...)' around the text or variable to output."
        example = '#screen E("HELLO {X}")'
    elif err.code == "UCAT_ERR_UNDEFINED_LABEL":
        m = re.search(r"(?:J\(|CR\(|#every\([^,]+,\s*|#stoptimer\(\s*)([A-Za-z][A-Za-z0-9_]*)", ln)
        bad = m.group(1) if m else ""
        cands = _best_fuzzy_matches(bad, labels, 3) if bad and labels else []
        if cands:
            did = f"@{cands[0]}"
            detail = f"Label '{bad}' is not defined. Did you mean '@{cands[0]}'?"
        else:
            detail = f"Jump/Call target '{bad or '?'}' has no matching '@name' definition in this file."
        example = "@my_target\n  #screen E(HIT)\n@end"
    elif err.code == "UCAT_ERR_UNDEFINED_ARRAY":
        m = re.search(r"([A-Za-z][A-Za-z0-9_]*)\s*\[", ln)
        bad = m.group(1) if m else ""
        cands = _best_fuzzy_matches(bad, list(arrays.keys()), 3) if bad and arrays else []
        if cands:
            did = cands[0]
            detail = f"Array '{bad}' is not declared. Did you mean '{cands[0]}'?"
        else:
            detail = f"Declare arrays with #ARY(name) X=V(size) Y=V(1) before indexing with [...]."
        example = "#ARY(arr) X=V(16) Y=V(1)\narr[0] = V(42)"
    elif "Use N/X/Y/Z or #loc variable as For loop counter" in err.message:
        did = "For(Y, V(0), V(5))(...)"
        detail = "For() loop counter must be a fast scalar register (N, X, Y, Z) or #loc variable — not an array element."
        example = "For(Y, V(0), V(5))( X = X W Y )"
    elif err.code == "UCAT_ERR_UNCLOSED_COMMENT":
        did = "_comment_"
        detail = "Comments start and end with '_' (underscores). Make sure there isn't a stray '_' without a closing partner."
        example = "_ this is a comment _"
    elif err.code == "UCAT_ERR_UNCLOSED_LOOP":
        did = "))"
        detail = "You opened a main loop with '((' without a matching closing '))'."
        example = "((\n  U\n  UCW(30)\n))"
    elif err.code == "UCAT_ERR_UNCLOSED_BLOCK":
        did = "@end"
        detail = "Subroutine block '@name' or '#IUCAT0' needs a closing '@end'."
        example = "@tick\n  Z = Z W V(1)\n@end"
    elif fix is not None:
        did = fix[0]
        detail = f"Suggested auto-repair: {fix[0]}"

    short = f"Did you mean '{did}'?" if did else f"[{err.code}] {err.message}"
    return {"short_title": short, "detail": detail, "did_you_mean": did, "example": example}


def compute_autofix(src: str, err: Optional[ucat.UcatError]) -> Optional[Tuple[str, str]]:
    """Suggest a concrete 1-click full-source repair when a syntax/compile/symbol error occurs."""
    if err is None:
        return None
    lines = src.splitlines()
    idx = err.line - 1
    if not (0 <= idx < len(lines)):
        return None
    ln = lines[idx]

    if err.code == "UCAT_ERR_UNCLOSED_COMMENT":
        return ("Close unclosed comment with '_'", src.rstrip() + " _\n")
    if err.code == "UCAT_ERR_UNCLOSED_STRING":
        return ('Append closing " on error line', "\n".join(lines[:idx] + [ln + '"'] + lines[idx + 1:]))
    if err.code == "UCAT_ERR_UNCLOSED_LOOP":
        return ("Append closing '))' loop end", src.rstrip() + "\n))\n")
    if err.code == "UCAT_ERR_UNCLOSED_BLOCK":
        return ("Append closing '@end'", src.rstrip() + "\n@end\n")
    if err.code == "UCAT_ERR_UNCLOSED_PAREN":
        return ("Add missing ')' on line", "\n".join(lines[:idx] + [ln + ")"] + lines[idx + 1:]))
    if "Unclosed '#if'" in err.message:
        return ("Append missing '#endif'", src.rstrip() + "\n#endif\n")

    fixed_ln = ln
    syms = extract_program_symbols(src)
    labels: List[str] = syms["labels"]  # type: ignore[assignment]
    arrays: Dict[str, Optional[str]] = syms["arrays"]  # type: ignore[assignment]

    # 0. Undefined label / timer target -> fuzzy "Did you mean @label?"
    if err.code == "UCAT_ERR_UNDEFINED_LABEL" and labels:
        m_lbl = re.search(r"(J\(|CR\(|#every\([^,]+,\s*|#stoptimer\(\s*)([A-Za-z][A-Za-z0-9_]*)", fixed_ln)
        if m_lbl:
            close = _best_fuzzy_matches(m_lbl.group(2), labels, 1)
            if close:
                rep = fixed_ln[:m_lbl.start(2)] + close[0] + fixed_ln[m_lbl.end(2):]
                return (f"Did you mean '@{close[0]}'?", "\n".join(lines[:idx] + [rep] + lines[idx + 1:]))

    # 0b. Undefined array -> fuzzy "Did you mean arr?"
    if err.code == "UCAT_ERR_UNDEFINED_ARRAY" and arrays:
        m_ar = re.search(r"\b([A-Za-z][A-Za-z0-9_]*)\s*\[", fixed_ln)
        if m_ar:
            close = _best_fuzzy_matches(m_ar.group(1), list(arrays.keys()), 1)
            if close:
                rep = fixed_ln[:m_ar.start(1)] + close[0] + fixed_ln[m_ar.end(1):]
                return (f"Did you mean '{close[0]}'?", "\n".join(lines[:idx] + [rep] + lines[idx + 1:]))

    # 0c. Struct field or Enum member typo after '.'
    if "field" in err.message.lower() or "enum" in err.message.lower():
        m_dot = re.search(r"([A-Za-z][A-Za-z0-9_]*)(?:\[[^\]]*\])?\.([A-Za-z][A-Za-z0-9_]*)", fixed_ln)
        if m_dot:
            base, fld = m_dot.group(1), m_dot.group(2)
            structs: Dict[str, List[str]] = syms["structs"]  # type: ignore[assignment]
            enums: Dict[str, List[str]] = syms["enums"]  # type: ignore[assignment]
            pool = enums.get(base) or (structs.get(arrays.get(base) or "", [])) or [f for fl in structs.values() for f in fl]
            close = _best_fuzzy_matches(fld, pool, 1)
            if close:
                rep = fixed_ln[:m_dot.start(2)] + close[0] + fixed_ln[m_dot.end(2):]
                return (f"Did you mean '.{close[0]}'?", "\n".join(lines[:idx] + [rep] + lines[idx + 1:]))

    # 1. `UWC(ms) J(...)` missing `E` or `F`
    m_uwc = re.sub(r"\bUWC\(([^()]*)\)\s+(?=J\()", r"UWC(\1) E ", fixed_ln)
    if m_uwc != fixed_ln:
        return ("Insert 'E' in UWC(ms) E J(label)", "\n".join(lines[:idx] + [m_uwc] + lines[idx + 1:]))

    # 1b. `#screen(...)` / `#screenti83(...)` / `#screenpc(...)` missing `E`
    m_scr = re.sub(r"(?<!\w)#(screen|screenti83|screenpc)\s*\(", r"#\1 E(", fixed_ln)
    if m_scr != fixed_ln:
        return ("Insert missing 'E' in #screen E(...)", "\n".join(lines[:idx] + [m_scr] + lines[idx + 1:]))

    # 2. Fuzzy directive typo `#scren` -> `#screen` or `#for` -> `For` before assuming `# comment`
    m_hdir = re.match(r"^(\s*)#([A-Za-z][A-Za-z0-9_]*)\b(.*)$", fixed_ln)
    if m_hdir:
        d_raw, tail = m_hdir.group(2), m_hdir.group(3)
        if d_raw.lower() in CODE_HABIT_MAP and d_raw not in ALL_DIRECTIVE_NAMES:
            cname, _, _, _ = CODE_HABIT_MAP[d_raw.lower()]
            base_kw = cname.split("(")[0]
            rep_k = f"{m_hdir.group(1)}{base_kw}{tail}"
            return (f"Did you mean '{base_kw}' (no '#')?", "\n".join(lines[:idx] + [rep_k] + lines[idx + 1:]))
        if d_raw not in ALL_DIRECTIVE_NAMES:
            close_d = _best_fuzzy_matches(d_raw, ALL_DIRECTIVE_NAMES, 1)
            if close_d and _damerau_levenshtein(d_raw.lower(), close_d[0].lower()) <= 2:
                fix_tail = f" E{tail}" if (close_d[0] in ("screen", "screenti83", "screenpc") and tail.lstrip().startswith("(")) else tail
                rep_d = f"{m_hdir.group(1)}#{close_d[0]}{fix_tail}"
                return (f"Did you mean '#{close_d[0]}'?", "\n".join(lines[:idx] + [rep_d] + lines[idx + 1:]))

    # 3. Python-style `# comment` line -> `_comment_`
    m_hash_c = re.match(
        r"^(\s*)#(?!ARY|DATA|De|screen|screenti83|screenpc|IUCAT0|IUCAT1|w\b|cls\b|rgb|color|rect|box|line|circle|disc|"
        r"tilemap|sprite2d|mml|net|ser|sfx|beep|tone|mus|fixed|qmul|qdiv|imul|idiv|rand|time|mousex|mousey|lastkey|"
        r"halt|stop|wait|STR\b|STRUCT\b|ENUM\b|loc\b|define\b|undef\b|ifdef\b|ifndef\b|if\b|elif\b|else\b|endif\b|"
        r"fopen\b|fread\b|fwrite\b|fclose\b|fexists\b|fdelete\b|pack8\b|pack16\b|pack32\b|unpack8\b|unpack16\b|"
        r"unpack32\b|tcp\b|http\b|json\b|throw\b|every\b|stoptimer\b|dt\b|clock\b|argc\b|argv\b)(.+)$",
        fixed_ln,
    )
    if m_hash_c:
        rep_c = f"{m_hash_c.group(1)}_ {m_hash_c.group(2).strip().replace('_', '-')} _"
        return ("Convert '#' comment to UCAT _comment_", "\n".join(lines[:idx] + [rep_c] + lines[idx + 1:]))

    # 4. Unknown key typo inside IUC(...)
    m_ik = re.search(r"IUC\(\s*([A-Za-z0-9_]+)\s*\)", fixed_ln)
    if m_ik and "Unknown key" in err.message:
        close = _best_fuzzy_matches(m_ik.group(1), ALL_KEY_NAMES, 1)
        if close:
            rep_k = fixed_ln[:m_ik.start(1)] + close[0] + fixed_ln[m_ik.end(1):]
            return (f"Did you mean IUC({close[0]})?", "\n".join(lines[:idx] + [rep_k] + lines[idx + 1:]))

    # 5. Missing '#' before bare directive name (e.g. `screen E(...)`, `every(...)`)
    bare_dir_re = r"(?<![#\w\.])(screen|screenti83|screenpc|every|stoptimer|fopen|fread|fwrite|fclose|fexists|fdelete|pack8|pack16|pack32|unpack8|unpack16|unpack32|json|http|tcp|throw|rgb|color|rect|box|line|circle|disc|tilemap|sprite2d|mml|sfx|beep|tone|mus|cls|halt|ARY|DATA|STRUCT|ENUM|STR|loc)\b"
    m_bd = re.search(bare_dir_re, fixed_ln)
    if m_bd:
        rep_bd = fixed_ln[:m_bd.start(1)] + "#" + fixed_ln[m_bd.start(1):]
        return (f"Add missing '#' -> #{m_bd.group(1)}", "\n".join(lines[:idx] + [rep_bd] + lines[idx + 1:]))

    # 6. C/Python keywords -> UCAT equivalents
    habit_pairs = [
        (r"\bwhile\s*\(", "RUL("), (r"\bprint\s*\(", "#screen E("),
        (r"\bsqrt\s*\(", "Sq("), (r"\bpow\s*\(", "Pw("),
        (r"\bround\s*\(", "RND("), (r"\bclamp\s*\(", "CLP("),
        (r"\blerp\s*\(", "LRP("), (r"\bbreak\b", "Brk"),
        (r"\bcontinue\b", "Cnt"), (r"\breturn\s*\(", "Ret("),
        (r"\bswitch\s*\(", "Swt("), (r"\bcase\s+", "Cas("),
    ]
    fixed_hb = fixed_ln
    for pat, rep in habit_pairs:
        fixed_hb = re.sub(pat, rep, fixed_hb)
    if fixed_hb != fixed_ln:
        return ("Did you mean UCAT syntax? Convert C/Python keyword", "\n".join(lines[:idx] + [fixed_hb] + lines[idx + 1:]))

    # 7. Lowercase built-in command keywords
    kw_pairs = [
        (r"\bdsp\b", "DSP"), (r"\buh\b", "UH"), (r"\buv\b", "UV"),
        (r"\bcra\b", "CRA"), (r"\bucw\b", "UCW"), (r"\buwc\b", "UWC"),
        (r"\biuc\b", "IUC"), (r"\bif\(", "If("), (r"\belf\(", "Elf("),
        (r"\bels\(", "Els("), (r"\bfor\(", "For("), (r"\brul\(", "RUL("),
        (r"\bswt\(", "Swt("), (r"\bret\(", "Ret("), (r"\btry\(", "TRY("),
        (r"\bcatch\(", "CATCH("), (r"\bbrk\b", "Brk"), (r"\bcnt\b", "Cnt"),
        (r"\bj\(", "J("), (r"\bo\(", "O("), (r"\bv\(", "V("), (r"\bu\b", "U"),
    ]
    fixed_kw = fixed_ln
    for pat, rep in kw_pairs:
        fixed_kw = re.sub(pat, rep, fixed_kw)
    if fixed_kw != fixed_ln:
        return ("Fix lowercase UCAT keyword(s)", "\n".join(lines[:idx] + [fixed_kw] + lines[idx + 1:]))

    return None


def build_full_tk_keymap() -> Dict[str, int]:
    k = ucat.KEYS
    return {
        "Up": k["up"], "Down": k["down"], "Left": k["left"], "Right": k["right"],
        "Return": k["enter"], "KP_Enter": k["enter"], "space": k["space"],
        "Escape": k["esc"], "BackSpace": k["back"], "Delete": k["del"], "Clear": k["clear"],
        "Tab": k["tab"], "Caps_Lock": k["caps"],
        "Shift_L": k["shift"], "Shift_R": k["shift"],
        "Control_L": k["ctrl"], "Control_R": k["ctrl"],
        "Alt_L": k["alt"], "Alt_R": k["alt"],
        "Insert": k["ins"], "Home": k["home"], "End": k["end"],
        "Prior": k["pgup"], "Next": k["pgdn"],
        "F1": k["f1"], "F2": k["f2"], "F3": k["f3"], "F4": k["f4"],
        "F5": k["f5"], "F6": k["f6"], "F7": k["f7"], "F8": k["f8"],
        "F9": k["f9"], "F10": k["f10"], "F11": k["f11"], "F12": k["f12"],
    }


def resolve_tk_key_id(ev, tk_keymap: Dict[str, int]) -> Optional[int]:
    ks = getattr(ev, "keysym", "")
    kid = tk_keymap.get(ks)
    if kid is not None:
        return kid
    if len(ks) == 1 and 33 <= ord(ks) <= 126:
        return ord(ks.upper())
    ch = getattr(ev, "char", "")
    if ch and len(ch) == 1 and 33 <= ord(ch) <= 126:
        return ord(ch.upper())
    return None


def make_tk_input_prompt(root):
    """Create a Tkinter modal string-input callback for UCAT INPUT() statements."""
    from tkinter import simpledialog

    def _prompt(prompt_text: str) -> str:
        res = simpledialog.askstring("UCAT INPUT", prompt_text or "Enter value:", parent=root)
        return "" if res is None else str(res)

    return _prompt


def open_update_dialog(root, app_label: str, asset_name: str, filedialog_mod=None) -> None:
    """Open non-blocking GitHub latest-release updater window."""
    import tkinter as tk
    from tkinter import messagebox

    dlg = tk.Toplevel(root)
    dlg.title(f"Update {app_label}")
    dlg.geometry("500x310")
    dlg.configure(bg="#040608")
    dlg.transient(root)

    ico = os.path.join(ASSETS_DIR, "ucat_logo.ico")
    if os.path.exists(ico):
        try:
            dlg.iconbitmap(ico)
        except Exception:
            pass

    tk.Label(
        dlg, text=f"{app_label} Updater — developed by deepdev",
        bg="#040608", fg="#58a6ff", font=("Consolas", 11, "bold"),
    ).pack(anchor="w", padx=14, pady=(12, 4))
    tk.Label(
        dlg, text=f"Installed version: {STUDIO_VERSION}  |  Target package: {asset_name}",
        bg="#040608", fg="#7d8590", font=("Consolas", 9),
    ).pack(anchor="w", padx=14)

    status_var = tk.StringVar(value="Checking GitHub for the latest release...")
    tk.Label(dlg, textvariable=status_var, bg="#040608", fg="#7ee787", font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=14, pady=(8, 4))

    notes_txt = tk.Text(dlg, height=8, bg="#080b10", fg="#c9d1d9", font=("Consolas", 9), border=0, padx=8, pady=6)
    notes_txt.pack(fill=tk.BOTH, expand=True, padx=14, pady=4)
    notes_txt.insert("1.0", "Connecting to GitHub API...\n")
    notes_txt.configure(state=tk.DISABLED)

    btn_row = tk.Frame(dlg, bg="#040608")
    btn_row.pack(fill=tk.X, padx=14, pady=(4, 12))

    dl_url_holder = {"url": "", "tag": STUDIO_VERSION}

    def do_download() -> None:
        url = dl_url_holder["url"]
        if not url:
            webbrowser.open(GITHUB_RELEASES_WEB)
            return
        init_name = f"{os.path.splitext(asset_name)[0]}_{dl_url_holder['tag']}.exe"
        downloads = os.path.join(os.path.expanduser("~"), "Downloads")
        if filedialog_mod is not None:
            dest = filedialog_mod.asksaveasfilename(
                parent=dlg,
                initialdir=downloads if os.path.isdir(downloads) else os.path.expanduser("~"),
                initialfile=init_name,
                defaultextension=".exe",
                filetypes=[("Windows Executable", "*.exe")],
            )
        else:
            dest = os.path.join(downloads, init_name)
        if not dest:
            return
        btn_dl.configure(state=tk.DISABLED)
        status_var.set(f"Downloading {asset_name} ({dl_url_holder['tag']})...")

        def _worker_dl() -> None:
            try:
                req = urllib.request.Request(url, headers={"User-Agent": "UCATStudio-Updater"})
                with urllib.request.urlopen(req, timeout=45) as resp, open(dest, "wb") as out:
                    while True:
                        chunk = resp.read(65536)
                        if not chunk:
                            break
                        out.write(chunk)
                root.after(0, lambda: (
                    status_var.set(f"Saved latest release to {dest}"),
                    btn_dl.configure(state=tk.NORMAL),
                    messagebox.showinfo("UCAT Update Downloaded", f"Downloaded {dl_url_holder['tag']} to:\n{dest}", parent=dlg),
                ))
            except Exception as exc:
                root.after(0, lambda e=exc: (
                    status_var.set(f"Download error: {e}"),
                    btn_dl.configure(state=tk.NORMAL),
                ))

        threading.Thread(target=_worker_dl, daemon=True).start()

    btn_dl = tk.Button(
        btn_row, text=f"Download {asset_name}", command=do_download, state=tk.DISABLED,
        bg="#164e27", fg="#ffffff", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9, "bold"),
    )
    btn_dl.pack(side=tk.LEFT)

    tk.Button(
        btn_row, text="Open Releases in Browser", command=lambda: webbrowser.open(GITHUB_RELEASES_WEB),
        bg="#12386b", fg="#ffffff", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9, "bold"),
    ).pack(side=tk.LEFT, padx=8)

    tk.Button(
        btn_row, text="Close", command=dlg.destroy,
        bg="#141b26", fg="#c9d1d9", relief=tk.FLAT, padx=10, pady=5, font=("Segoe UI", 9),
    ).pack(side=tk.RIGHT)

    def _fetch() -> None:
        try:
            req = urllib.request.Request(GITHUB_RELEASES_API, headers={"User-Agent": "UCATStudio-Updater"})
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            tag = str(data.get("tag_name", "?"))
            body = str(data.get("body", "")).strip()
            match_url = ""
            for a in data.get("assets", []):
                if str(a.get("name", "")).lower() == asset_name.lower():
                    match_url = str(a.get("browser_download_url", ""))
                    break
            if not match_url and data.get("assets"):
                for a in data["assets"]:
                    if str(a.get("name", "")).lower().endswith(".exe"):
                        match_url = str(a.get("browser_download_url", ""))
                        break
            dl_url_holder["url"] = match_url
            dl_url_holder["tag"] = tag
            up_msg = f"Up to date ({tag})" if tag == STUDIO_VERSION else f"New release available: {tag} (installed: {STUDIO_VERSION})"

            def _apply_ui() -> None:
                if not dlg.winfo_exists():
                    return
                status_var.set(up_msg)
                notes_txt.configure(state=tk.NORMAL)
                notes_txt.delete("1.0", tk.END)
                notes_txt.insert("1.0", body or f"Release {tag} available on GitHub.")
                notes_txt.configure(state=tk.DISABLED)
                if match_url:
                    btn_dl.configure(state=tk.NORMAL, text=f"Download {asset_name} ({tag})")

            root.after(0, _apply_ui)
        except Exception as exc:
            def _err_ui() -> None:
                if not dlg.winfo_exists():
                    return
                status_var.set("Offline / GitHub unreachable — click Open Releases in Browser")
                notes_txt.configure(state=tk.NORMAL)
                notes_txt.delete("1.0", tk.END)
                notes_txt.insert("1.0", f"Could not reach GitHub API ({exc}).\nURL: {GITHUB_RELEASES_WEB}\n")
                notes_txt.configure(state=tk.DISABLED)

            root.after(0, _err_ui)

    threading.Thread(target=_fetch, daemon=True).start()


def open_silicon_dialog(
    root,
    get_source_fn,
    filedialog_mod=None,
    default_stem: str = "ucat_program",
) -> None:
    """Open Direct-to-Silicon Zero-VM Compiler dialog (PE64 .exe, JIT, x64-asm, eZ80, C99 AOT)."""
    import tkinter as tk
    from tkinter import messagebox

    dlg = tk.Toplevel(root)
    dlg.title("Direct-to-Silicon Compiler (No VM) — developed by deepdev")
    dlg.geometry("760x540")
    dlg.configure(bg="#040608")
    dlg.transient(root)

    ico = os.path.join(ASSETS_DIR, "ucat_logo.ico")
    if os.path.exists(ico):
        try:
            dlg.iconbitmap(ico)
        except Exception:
            pass

    tk.Label(
        dlg,
        text="UCAT Direct-to-Silicon Compiler (Zero VM / Direct Hardware Instructions)",
        fg="#f59e0b", bg="#040608", font=("Consolas", 11, "bold"),
    ).pack(anchor="w", padx=14, pady=(12, 2))
    tk.Label(
        dlg,
        text="Pins N, X, Y, Z to XMM12..XMM15 | Uses x87 FSIN/FCOS/FPTAN, RDTSC, and native PE64/eZ80/C99.",
        fg="#8b949e", bg="#040608", font=("Segoe UI", 9),
    ).pack(anchor="w", padx=14, pady=(0, 8))

    ctrl = tk.Frame(dlg, bg="#080b10", padx=10, pady=8)
    ctrl.pack(fill=tk.X, padx=14, pady=4)

    gui_only_var = tk.BooleanVar(value=False)
    status_var = tk.StringVar(value="Select an action or inspect bare-silicon code below.")

    out_txt = tk.Text(
        dlg, bg="#0d1117", fg="#c9d1d9", font=("Consolas", 9),
        relief=tk.FLAT, wrap=tk.NONE, state=tk.NORMAL,
    )
    current_target = ["x64-asm"]

    def show_target(tgt: str) -> None:
        current_target[0] = tgt
        src = get_source_fn()
        out_txt.configure(state=tk.NORMAL)
        out_txt.delete("1.0", tk.END)
        try:
            b = ucat_silicon.compile_to_silicon(src, target=tgt)
            txt = b.format_disassembly() if tgt == "x64-asm" else b.source_text
            out_txt.insert("1.0", txt)
            status_var.set(f"Translated to {tgt} cleanly ({len(txt)} chars, 0 VM overhead).")
        except Exception as exc:
            out_txt.insert("1.0", f"Silicon compilation error:\n{exc}\n")
            status_var.set(f"Compile error: {exc}")
        out_txt.configure(state=tk.DISABLED)

    def build_native_exe() -> None:
        src = get_source_fn()
        try:
            subsys = 2 if gui_only_var.get() else 3
            build = ucat_silicon.compile_to_silicon(src, target="x64-exe", subsystem=subsys)
        except Exception as exc:
            messagebox.showerror("Silicon Build Failed", str(exc), parent=dlg)
            return
        if filedialog_mod is None:
            return
        save_p = filedialog_mod.asksaveasfilename(
            parent=dlg,
            defaultextension=".exe",
            initialfile=f"{default_stem}_silicon.exe",
            filetypes=[("Windows PE64 Executable", "*.exe")],
            title="Save Standalone Zero-VM Windows Executable",
        )
        if not save_p:
            return
        with open(save_p, "wb") as f:
            f.write(build.output_bytes)
        status_var.set(
            f"Built {os.path.basename(save_p)} ({len(build.output_bytes)} bytes, "
            f"{len(build.native_bytes)}B x64 machine code — ZERO VM!)"
        )
        messagebox.showinfo(
            "Native Executable Ready",
            f"Compiled straight to x86-64 PE64 silicon executable:\n\n{save_p}\n"
            f"Size: {len(build.output_bytes)} bytes ({len(build.native_bytes)} bytes machine code)\n"
            "Runtime dependencies: Windows OS DLLs only (No Python, No UCAT VM).",
            parent=dlg,
        )

    def run_live_jit() -> None:
        src = get_source_fn()
        try:
            prog = ucat.compile_ucat(src)
            res = ucat_silicon.run_x64_jit(prog, max_ticks=60, no_sleep=True)
        except Exception as exc:
            out_txt.configure(state=tk.NORMAL)
            out_txt.delete("1.0", tk.END)
            out_txt.insert("1.0", f"Silicon JIT notice:\n{exc}\n")
            out_txt.configure(state=tk.DISABLED)
            status_var.set(str(exc))
            return
        logs = "\n".join(res["logs"]) if res["logs"] else "(no text output)"
        r = res["regs"]
        summary = (
            f"=== EXECUTED DIRECTLY ON HOST x86-64 CPU SILICON (NO VM) ===\n"
            f"Machine Code : {res['code_bytes']} bytes\n"
            f"Elapsed Time : {res['elapsed_ms']:.4f} ms | U Flushes: {res['flushes']}\n"
            f"Hardware Regs: N(XMM12)={r['N']:g}  X(XMM13)={r['X']:g}  Y(XMM14)={r['Y']:g}  Z(XMM15)={r['Z']:g}\n\n"
            f"--- Console Output ---\n{logs}\n"
        )
        out_txt.configure(state=tk.NORMAL)
        out_txt.delete("1.0", tk.END)
        out_txt.insert("1.0", summary)
        out_txt.configure(state=tk.DISABLED)
        status_var.set(f"Executed {res['code_bytes']}B native machine code in {res['elapsed_ms']:.3f} ms.")

    def save_listing() -> None:
        tgt = current_target[0]
        ext = ".c" if tgt == "c-aot" else ".asm"
        if filedialog_mod is None:
            return
        save_p = filedialog_mod.asksaveasfilename(
            parent=dlg,
            defaultextension=ext,
            initialfile=f"{default_stem}_{tgt}{ext}",
            filetypes=[("Source / Assembly", f"*{ext}"), ("All Files", "*.*")],
        )
        if save_p:
            with open(save_p, "w", encoding="utf-8") as f:
                f.write(out_txt.get("1.0", "end-1c"))
            status_var.set(f"Saved {tgt} output to {os.path.basename(save_p)}")

    for text, cmd, bg, fg in [
        ("Build Native .EXE", build_native_exe, "#9a3412", "#ffffff"),
        ("Run Live JIT", run_live_jit, "#164e27", "#ffffff"),
        ("x86-64 Machine Code", lambda: show_target("x64-asm"), "#141b26", "#79c0ff"),
        ("TI-83 CE eZ80", lambda: show_target("ez80"), "#141b26", "#d2a8ff"),
        ("Zero-VM C99", lambda: show_target("c-aot"), "#141b26", "#7ee787"),
        ("Save Listing", save_listing, "#1f2937", "#e6edf3"),
    ]:
        tk.Button(
            ctrl, text=text, command=cmd, bg=bg, fg=fg, relief=tk.FLAT,
            padx=8, pady=4, font=("Segoe UI", 9, "bold"), takefocus=0,
        ).pack(side=tk.LEFT, padx=3)

    tk.Checkbutton(
        dlg, text="Windowed-only .EXE (hide console terminal)", variable=gui_only_var,
        bg="#040608", fg="#8b949e", selectcolor="#0d1117", activebackground="#040608",
        font=("Segoe UI", 8),
    ).pack(anchor="w", padx=14, pady=(2, 2))

    tk.Label(
        dlg, textvariable=status_var, fg="#38bdf8", bg="#040608", font=("Consolas", 9),
    ).pack(anchor="w", padx=14, pady=(0, 4))

    out_txt.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 12))
    show_target("x64-asm")


# ---------------------------------------------------------------------------
# Strict Verifier & Static Analyzer
# ---------------------------------------------------------------------------

@dataclass
class VerificationFinding:
    level: str  # "ERROR" | "WARN" | "INFO"
    line: int
    col: int
    code: str
    message: str


@dataclass
class VerificationReport:
    ok: bool
    prog: Optional[ucat.UcatProgram]
    error: Optional[ucat.UcatError] = None
    findings: List[VerificationFinding] = field(default_factory=list)
    stats: Dict[str, object] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, object]:
        return {
            "ok": self.ok,
            "error": (
                {
                    "code": self.error.code,
                    "line": self.error.line,
                    "col": self.error.col,
                    "message": self.error.message,
                }
                if self.error
                else None
            ),
            "findings": [
                {"level": f.level, "line": f.line, "col": f.col, "code": f.code, "message": f.message}
                for f in self.findings
            ],
            "stats": self.stats,
        }


def _strip_comments_preserve_lines(source: str) -> str:
    out: List[str] = []
    in_c = False
    in_q = False
    for ch in source:
        if in_c:
            out.append("\n" if ch == "\n" else " ")
            if ch == "_":
                in_c = False
        elif in_q:
            out.append(ch)
            if ch == '"':
                in_q = False
        else:
            if ch == '"':
                in_q = True
                out.append(ch)
            elif ch == "_":
                in_c = True
                out.append(" ")
            else:
                out.append(ch)
    return "".join(out)


def verify_ucat_program(source: str) -> VerificationReport:
    """
    Verify UCAT source using exact two-pass compiler parity with ucat.c plus
    a static analyzer auditing reachability, TI-83 CE limits, CR() hazards,
    display flushes, and graphics usage.
    """
    findings: List[VerificationFinding] = []
    try:
        prog = ucat.compile_ucat(source)
    except ucat.UcatError as exc:
        findings.append(VerificationFinding("ERROR", exc.line, exc.col, exc.code, exc.message))
        return VerificationReport(ok=False, prog=None, error=exc, findings=findings, stats={})

    # Inspect decoded instructions & structural health
    code = prog.code
    n = len(code)
    pc = 0
    has_display_flush = False
    has_draw_cmd = False
    has_color_ppu = False
    uses_pc_pack = False
    has_loop = False
    called_or_jumped_pcs = set()
    cleared_pcs = []  # (pc, lid)
    jumps_after_pc: List[Tuple[int, int]] = []  # (inst_pc, target_pc)
    op_count = 0

    TWO_BYTE_OPS = {
        ucat.OP_PUSH_I8, ucat.OP_ARY_LOAD, ucat.OP_ARY_STORE, ucat.OP_ARY_LOAD2D,
        ucat.OP_ARY_STORE2D, ucat.OP_CR_BLOCK, ucat.OP_PRINT_VAR, ucat.OP_KEY,
        ucat.OP_SCREEN_TARGET, ucat.OP_WPRINT_VAL, ucat.OP_CIRCLE, ucat.OP_SOUND, ucat.OP_INPUT_VAL,
        ucat.OP_ENTER_ARGS, ucat.OP_LOAD_LOCAL, ucat.OP_STORE_LOCAL, ucat.OP_SPRITE2D,
        ucat.OP_BITWISE, ucat.OP_MATH_EXT,
    }
    THREE_BYTE_OPS = {
        ucat.OP_PRINT_STR, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_JMP,
        ucat.OP_JZ, ucat.OP_CALL, ucat.OP_RAYCAST, ucat.OP_TILEMAP, ucat.OP_COMM_BUF, ucat.OP_MML,
        ucat.OP_TRY_BEGIN,
    }
    FOUR_BYTE_OPS = {
        ucat.OP_WPRINT_STR, ucat.OP_SYSCALL, ucat.OP_STR_OP, ucat.OP_ARY_UTIL, ucat.OP_SYS_IO,
    }
    FIVE_BYTE_OPS = {
        ucat.OP_PUSH_F32, ucat.OP_STR_LIT, ucat.OP_FMT,
    }

    while pc < n:
        op = code[pc]
        op_count += 1
        if op == ucat.OP_DISPLAY_UNTIL:
            has_display_flush = True
        elif op in (ucat.OP_DSP, ucat.OP_UH, ucat.OP_UV, ucat.OP_LINE, ucat.OP_RECT, ucat.OP_BOX):
            has_draw_cmd = True
        elif op in (ucat.OP_CLR_COLOR, ucat.OP_SET_COLOR, ucat.OP_SET_RGB, ucat.OP_BG, ucat.OP_RAYCAST, ucat.OP_SPRITE3D, ucat.OP_BLIT2D, ucat.OP_SET_PACK, ucat.OP_SET_FOG, ucat.OP_SCARE):
            has_color_ppu = True
            has_draw_cmd = True
            if op in (ucat.OP_SET_PACK, ucat.OP_SCARE):
                uses_pc_pack = True
        elif op in FIVE_BYTE_OPS:
            if op == ucat.OP_FMT and pc + 1 < n and code[pc + 1] == 5:
                has_draw_cmd = True
            pc += 5
            continue
        elif op in FOUR_BYTE_OPS:
            if op == ucat.OP_WPRINT_STR or (op == ucat.OP_STR_OP and pc + 1 < n and code[pc + 1] == 11):
                has_draw_cmd = True
            if op == ucat.OP_SYS_IO and pc + 2 < n and code[pc + 1] == 11:
                lid = code[pc + 2]
                if lid < len(prog.labels):
                    called_or_jumped_pcs.add(prog.labels[lid].start_pc)
            pc += 4
            continue
        elif op in TWO_BYTE_OPS:
            if op in (ucat.OP_WPRINT_VAL, ucat.OP_CIRCLE, ucat.OP_SPRITE2D):
                has_draw_cmd = True
                if op == ucat.OP_SPRITE2D:
                    has_color_ppu = True
            if op == ucat.OP_CR_BLOCK and pc + 1 < n:
                cleared_pcs.append((pc, code[pc + 1]))
            pc += 2
            continue
        elif op in THREE_BYTE_OPS:
            if op == ucat.OP_TILEMAP:
                has_draw_cmd = True
                has_color_ppu = True
            if op in (ucat.OP_JMP, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_CALL, ucat.OP_TRY_BEGIN) and pc + 2 < n:
                tgt = int.from_bytes(code[pc + 1:pc + 3], "little")
                called_or_jumped_pcs.add(tgt)
                if op == ucat.OP_JMP and tgt < pc:
                    has_loop = True
                jumps_after_pc.append((pc, tgt))
            pc += 3
            continue
        pc += 1

    # Check ISR references as used targets
    for irq_i in range(2):
        if prog.isr_pc[irq_i] != ucat.UCAT_INVALID_PC:
            called_or_jumped_pcs.add(prog.isr_pc[irq_i])

    clean_src = _strip_comments_preserve_lines(source)
    label_lines: Dict[str, int] = {}
    for lnum, raw_line in enumerate(clean_src.splitlines(), start=1):
        for m in re.finditer(r"@([A-Za-z][A-Za-z0-9_]*)", raw_line):
            nm = m.group(1)
            if nm != "end" and nm not in label_lines:
                label_lines[nm] = lnum

    # Check unused function blocks (@func...@end never referenced)
    for lbl in prog.labels:
        if lbl.is_func and lbl.start_pc not in called_or_jumped_pcs:
            ln = label_lines.get(lbl.name, 1)
            findings.append(
                VerificationFinding(
                    "WARN", ln, 1, "UNUSED_FUNC",
                    f"Subroutine @{lbl.name} is never jumped to or called via J({lbl.name}).",
                )
            )

    # Check CR() calls on blocks that might still be targeted later in bytecode order
    for cr_pc, lid in cleared_pcs:
        if 0 <= lid < len(prog.labels):
            tgt_lbl = prog.labels[lid]
            for j_pc, tgt in jumps_after_pc:
                if j_pc > cr_pc and tgt == tgt_lbl.start_pc:
                    ln = label_lines.get(tgt_lbl.name, 1)
                    findings.append(
                        VerificationFinding(
                            "WARN", ln, 1, "CR_HAZARD",
                            f"J({tgt_lbl.name}) appears after CR({tgt_lbl.name}); executing it at runtime will trap with UCAT_ERR_CLEARED_FUNC.",
                        )
                    )
                    break

    if has_draw_cmd and not has_display_flush:
        findings.append(
            VerificationFinding(
                "WARN", 1, 1, "NO_DISPLAY_FLUSH",
                "Graphics commands detected without 'U' (OP_DISPLAY_UNTIL); LCD buffer will not refresh.",
            )
        )

    if len(prog.string_bytes) > 1024 and not uses_pc_pack:
        findings.append(
            VerificationFinding(
                "WARN", 1, 1, "TI_DOOM_STR_LIMIT",
                f"String table is {len(prog.string_bytes)}B (>1024B TI-83 CE Doom build cap).",
            )
        )
    if prog.array_pool_used > 1024 and not uses_pc_pack:
        findings.append(
            VerificationFinding(
                "WARN", 1, 1, "TI_DOOM_POOL_LIMIT",
                f"Array pool uses {prog.array_pool_used} floats (>1024 TI-83 CE Doom build cap).",
            )
        )

    if not has_loop and op_count > 0:
        findings.append(
            VerificationFinding(
                "INFO", 1, 1, "SINGLE_SHOT",
                "Program has no backwards loop (( )) and will run once then halt cleanly.",
            )
        )

    stats: Dict[str, object] = {
        "code_bytes": len(prog.code),
        "max_code_bytes": ucat.UCAT_MAX_CODE_SIZE,
        "strings_bytes": len(prog.string_bytes),
        "max_strings_bytes": ucat.UCAT_MAX_STRINGS_SIZE,
        "labels": len(prog.labels),
        "max_labels": ucat.UCAT_MAX_LABELS,
        "funcs": sum(1 for l in prog.labels if l.is_func),
        "arrays": len(prog.arrays),
        "max_arrays": ucat.UCAT_MAX_ARRAYS,
        "array_pool_used": prog.array_pool_used,
        "max_array_pool": ucat.UCAT_MAX_ARRAY_POOL,
        "instructions": op_count,
        "isr0": prog.isr_pc[0] != ucat.UCAT_INVALID_PC,
        "isr1": prog.isr_pc[1] != ucat.UCAT_INVALID_PC,
        "color_ppu": has_color_ppu,
        "warnings": sum(1 for f in findings if f.level == "WARN"),
    }
    return VerificationReport(ok=True, prog=prog, error=None, findings=findings, stats=stats)


def export_precompiled_header(prog: ucat.UcatProgram, prefix: str = "ucat_app") -> str:
    """Generate a ready-to-compile C snapshot header compatible with ucat.h."""
    code = bytes(prog.code)
    strs = bytes(prog.string_bytes) if prog.string_bytes else b"\x00"
    guard = re.sub(r"[^A-Za-z0-9_]", "_", prefix).upper() + "_PRECOMPILED_H"
    lines = [
        f"/* Auto-generated precompiled UCAT binary snapshot — developed by deepdev */",
        f"#ifndef {guard}",
        f"#define {guard}",
        "",
        "#include <string.h>",
        '#include "ucat.h"',
        "",
        f"static const uint8_t k_{prefix}_bc[{len(code)}] = {{",
    ]
    for i in range(0, len(code), 16):
        lines.append("    " + ", ".join(str(b) for b in code[i:i + 16]) + ",")
    lines.extend(["};", "", f"static const char k_{prefix}_strs[{len(strs)}] = {{"])
    for i in range(0, len(strs), 16):
        lines.append("    " + ", ".join(str(b) for b in strs[i:i + 16]) + ",")
    lines.extend([
        "};",
        "",
        f"typedef struct {prefix}_ary_snap {{ uint16_t base, size, dim_x, dim_y, init_off, init_count; }} {prefix}_ary_snap_t;",
    ])
    init_vals = []
    ary_snaps = []
    for a in prog.arrays:
        idata = list(getattr(a, "init_data", []) or [])
        if idata:
            off = len(init_vals)
            init_vals.extend(idata)
            ary_snaps.append((a.base, a.size, a.dim_x, a.dim_y, off, len(idata)))
        else:
            ary_snaps.append((a.base, a.size, a.dim_x, a.dim_y, 0, 0))
    if ary_snaps:
        lines.append(f"static const {prefix}_ary_snap_t k_{prefix}_arys[{len(ary_snaps)}] = {{")
        for base, sz, dx, dy, ioff, icnt in ary_snaps:
            lines.append(f"    {{ {base}U, {sz}U, {dx}U, {dy}U, {ioff}U, {icnt}U }},")
        lines.append("};")
    if init_vals:
        lines.append(f"static const ucat_num_t k_{prefix}_init_data[{len(init_vals)}] = {{")
        for i in range(0, len(init_vals), 12):
            chunk = ", ".join(
                f"(ucat_num_t){int(v)}" if float(v).is_integer() else f"(ucat_num_t){float(v):.9g}f"
                for v in init_vals[i:i + 12]
            )
            lines.append("    " + chunk + ",")
        lines.append("};")
    lines.extend([
        "",
        f"static void {prefix}_load_precompiled(ucat_program_t *prog) {{",
        "    memset(prog, 0, sizeof(*prog));",
        f"    memcpy(prog->code, k_{prefix}_bc, sizeof(k_{prefix}_bc));",
        f"    prog->code_len = (uint16_t)sizeof(k_{prefix}_bc);",
        f"    memcpy(prog->strings, k_{prefix}_strs, sizeof(k_{prefix}_strs));",
        f"    prog->strings_len = (uint16_t){len(prog.string_bytes)}U;",
        f"    prog->array_count = {len(prog.arrays)}U;",
        f"    prog->array_pool_used = {prog.array_pool_used}U;",
    ])
    if ary_snaps:
        lines.extend([
            "    uint8_t i;",
            f"    for (i = 0U; i < {len(ary_snaps)}U; i++) {{",
            f"        prog->arrays[i].base       = k_{prefix}_arys[i].base;",
            f"        prog->arrays[i].size       = k_{prefix}_arys[i].size;",
            f"        prog->arrays[i].dim_x      = k_{prefix}_arys[i].dim_x;",
            f"        prog->arrays[i].dim_y      = k_{prefix}_arys[i].dim_y;",
            f"        prog->arrays[i].init_off   = k_{prefix}_arys[i].init_off;",
            f"        prog->arrays[i].init_count = k_{prefix}_arys[i].init_count;",
            "    }",
        ])
    if init_vals:
        lines.extend([
            f"    memcpy(prog->init_data, k_{prefix}_init_data, sizeof(k_{prefix}_init_data));",
            f"    prog->init_data_used = (uint16_t){len(init_vals)}U;",
        ])
    lines.extend([
        f"    prog->isr_pc[0] = 0x{prog.isr_pc[0]:04X}U;",
        f"    prog->isr_pc[1] = 0x{prog.isr_pc[1]:04X}U;",
        "    prog->valid = 1U;",
        "}",
        "",
        f"#endif /* {guard} */",
    ])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# UCAT Studio IDE & Debugger GUI
# ---------------------------------------------------------------------------

class UcatStudioApp:
    """Full-featured UCAT Editor, Verifier, Simulator & Debugger (developed by deepdev)."""

    SYNTAX_DIR = (
        r"#(?:ARY|DATA|De|STR|STRUCT|ENUM|loc|define|undef|ifdef|ifndef|elif|else|endif|if|"
        r"screenti83|screenpc|screen|IUCAT0|IUCAT1|w|cls|rgb|color|rect|box|line|circle|disc|"
        r"tilemap|sprite2d|mml|net|ser|sfx|beep|tone|mus|fixed|qmul|qdiv|imul|idiv|rand|time|"
        r"mousex|mousey|lastkey|halt|stop|wait|pack8|pack16|pack32|pack|unpack8|unpack16|"
        r"unpack32|fog|scare|fopen|fread|fwrite|fclose|fexists|fdelete|tcp|http|json|throw|"
        r"every|stoptimer|dt|clock|argc|argv)\b"
    )
    SYNTAX_KW = (
        r"\b(?:CRA|CR|DSP|UH|UV|UCW|UWC|IUC|Mo|Si|Co|Ta|Sq|Fl|Ab|Ne|St|Bt|An|Or|If|Else|Elif|"
        r"Els|Elf|RUL|For|Brk|Cnt|Swt|Cas|Def|Ret|AND|OR|NOR|XOR|SHL|SHR|BNT|NOT|Pw|As|Ac|"
        r"At2|At|Ln|Lg|Ex|RND|CEL|SGN|MIN|MAX|CLP|LRP|STRCAT|STRLEN|SUBSTR|STRFIND|STRCMP|"
        r"CHR|ORD|TOSTR|TONUM|FMT|INPUT|FILL|COPY|LENGTH|FIND|SORT|TRY|CATCH|as|"
        r"Cf|Cl|Bg|Rc|Sp|Bl|I|V|W|A|M|R|E|U|J|O)\b"
    )

    def __init__(self, root, initial_file: Optional[str] = None):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = root

        self.root.title("UCAT Studio — Native x64 Compiler, Verifier & TI-83 CE Emulator | developed by deepdev")
        self.root.geometry("1380x850")
        self.root.minsize(1140, 700)
        self.root.configure(bg="#040608")

        self.file_path: Optional[str] = initial_file
        self.vm: Optional[ucat.UcatVM] = None
        self.prog: Optional[ucat.UcatProgram] = None
        self.last_report: Optional[VerificationReport] = None
        self.running = False
        self.tick_job = None
        self.check_job = None
        self.play_focus = False
        self.log_cursor = 0
        self.sys_cursor = 0
        self.show_pc = True
        self.show_ti = True
        self.screen_route = "BOTH"  # "BOTH" | "TI-83" | "PC"
        self.show_which_overlay = False
        self.audio = ucat.UcatAudioEngine(enabled=not bool(os.environ.get("UCAT_HEADLESS")))
        self.adc_value = tk.DoubleVar(value=512.0)
        self.gpio_in = tk.IntVar(value=1)
        self.current_theme = "Obsidian Dark"
        self.editor_font_size = 11
        self.theme_var = tk.StringVar(value=self.current_theme)
        self.font_size_var = tk.IntVar(value=self.editor_font_size)
        self.warn_before_run_var = tk.BooleanVar(value=True)
        self.cmd_search_var = tk.StringVar(value="")
        self.meow_count = 0
        self._meow_job = None
        self._theme_menus: List[object] = []
        self._theme_targets: List[Tuple[object, str]] = []

        self._logo_photo = None
        self._icon_photo = None
        self._load_branding()
        self._configure_ttk_style()
        self._build_menu()
        self._build_header()
        self._build_workspace()
        self._bind_events()

        if not initial_file:
            candidate = os.path.join(EXAMPLES_DIR, "snake_ti83ce.ucat")
            if os.path.exists(candidate):
                self.load_file(candidate)
            else:
                self.load_template("Starter Blink & Math")
        elif os.path.exists(initial_file):
            self.load_file(initial_file)
        else:
            self.load_template("Starter Blink & Math")

    def _load_branding(self) -> None:
        if sys.platform == "win32":
            try:
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("deepdev.ucat.studio.1")
            except Exception:
                pass
        ico = os.path.join(ASSETS_DIR, "ucat_logo.ico")
        png = os.path.join(ASSETS_DIR, "ucat_logo.png")
        png64 = os.path.join(ASSETS_DIR, "ucat_logo_64.png")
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
                self._logo_photo = ImageTk.PhotoImage(im.resize((42, 42), Image.Resampling.NEAREST))
            except Exception:
                pass
        elif os.path.exists(png64):
            try:
                self._logo_photo = self.tk.PhotoImage(file=png64).subsample(2, 2)
                self.root.iconphoto(True, self._logo_photo)
            except Exception:
                pass

    def _configure_ttk_style(self) -> None:
        th = STUDIO_THEMES.get(getattr(self, "current_theme", "Obsidian Dark"), STUDIO_THEMES["Obsidian Dark"])
        style = self.ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background=th["root_bg"], borderwidth=0)
        style.configure("TNotebook.Tab", background=th["tab_bg"], foreground=th["tab_fg"], padding=[10, 5], font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", th["tab_active"])], foreground=[("selected", th["tab_active_fg"])])
        style.configure("Green.Horizontal.TProgressbar", troughcolor=th["panel_bg"], background="#2ea043", bordercolor=th["bar_bg"])
        style.configure("Amber.Horizontal.TProgressbar", troughcolor=th["panel_bg"], background="#d29922", bordercolor=th["bar_bg"])
        style.configure("Red.Horizontal.TProgressbar", troughcolor=th["panel_bg"], background="#da3633", bordercolor=th["bar_bg"])

    def _reg_theme(self, widget, role: str):
        self._theme_targets.append((widget, role))
        return widget

    def _build_menu(self) -> None:
        tk = self.tk
        mb = tk.Menu(self.root, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")

        m_file = tk.Menu(mb, tearoff=0, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")
        for tname in TEMPLATES:
            m_file.add_command(label=f"New: {tname}", command=lambda n=tname: self.load_template(n))
        m_file.add_separator()
        m_file.add_command(label="Open .ucat File...  (Ctrl+O)", command=self.open_file)
        m_file.add_command(label="Save                (Ctrl+S)", command=self.save_file)
        m_file.add_command(label="Save As...", command=lambda: self.save_file(save_as=True))
        m_file.add_separator()
        m_file.add_command(label="Export C Snapshot (.h)...", command=self.export_c_dialog)
        m_file.add_separator()
        m_file.add_command(label="Exit", command=self.on_close)
        mb.add_cascade(label="File", menu=m_file)

        m_ex = tk.Menu(mb, tearoff=0, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")
        snake_p = os.path.join(EXAMPLES_DIR, "snake_ti83ce.ucat")
        doom_p = os.path.join(EXAMPLES_DIR, "doom_ti83ce.ucat")
        spooky_p = os.path.join(EXAMPLES_DIR, "spooky_mansion.ucat")
        plat_p = os.path.join(EXAMPLES_DIR, "platformer_v6.ucat")
        v7_p = os.path.join(EXAMPLES_DIR, "v7_showcase.ucat")
        if os.path.exists(snake_p):
            m_ex.add_command(label="TI-83 CE Snake (128x64)", command=lambda: self.load_file(snake_p))
        if os.path.exists(doom_p):
            m_ex.add_command(label="TI-83 CE DOOM E1M1 (256-Color PPU)", command=lambda: self.load_file(doom_p))
        if os.path.exists(spooky_p):
            m_ex.add_command(label="Spooky's Jump Scare Mansion (True-RGB)", command=lambda: self.load_file(spooky_p))
        if os.path.exists(plat_p):
            m_ex.add_command(label="Pixel Cat 2D Platformer (v6 Tilemap + MML)", command=lambda: self.load_file(plat_p))
        if os.path.exists(v7_p):
            m_ex.add_command(label="UCAT v7 Showcase (Timers, Structs, FMT, TRY)", command=lambda: self.load_file(v7_p))
        mb.add_cascade(label="Examples", menu=m_ex)

        m_run = tk.Menu(mb, tearoff=0, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")
        m_run.add_command(label="Verify Code        (F7)", command=lambda: self.verify_now(True))
        m_run.add_command(label="Compile & Run      (F5)", command=self.run_with_safety_check)
        m_run.add_command(label="Pause / Resume     (F6)", command=self.toggle_pause)
        m_run.add_command(label="Step 1 Instruction (F10)", command=self.step_vm)
        m_run.add_separator()
        m_run.add_command(
            label="Silicon Compiler (.EXE / No VM)",
            command=lambda: open_silicon_dialog(self.root, lambda: self.editor.get("1.0", "end-1c"), self.filedialog),
        )
        mb.add_cascade(label="Run", menu=m_run)

        m_help = tk.Menu(mb, tearoff=0, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")
        m_help.add_command(label="Open Command Search & Docs", command=lambda: self.nb.select(self.tab_docs))
        m_help.add_command(label="Settings & Themes...", command=lambda: self.nb.select(self.tab_settings))
        m_help.add_command(label="About UCAT Studio (deepdev)", command=self.show_about)
        mb.add_cascade(label="Help", menu=m_help)

        self._theme_menus = [mb, m_file, m_ex, m_run, m_help]
        self.root.config(menu=mb)

    def _build_header(self) -> None:
        tk = self.tk
        hdr = self._reg_theme(tk.Frame(self.root, bg="#070a0f", padx=12, pady=7), "hdr")
        hdr.pack(fill=tk.X)

        if self._logo_photo is not None:
            self.logo_lbl = self._reg_theme(
                tk.Label(hdr, image=self._logo_photo, bg="#070a0f", cursor="hand2"), "hdr"
            )
        else:
            self.logo_lbl = self._reg_theme(
                tk.Label(hdr, text="=^._.^=", fg="#58a6ff", bg="#070a0f", font=("Consolas", 12, "bold"), cursor="hand2", padx=4),
                "hdr_accent",
            )
        self.logo_lbl.pack(side=tk.LEFT, padx=(0, 8))
        self.logo_lbl.bind("<Button-1>", lambda _e: self.on_cat_touch())

        self.meow_lbl = tk.Label(
            hdr, text="", fg="#f2cc60", bg="#070a0f", font=("Consolas", 9, "bold"), padx=0, pady=2,
        )
        self.meow_lbl.pack(side=tk.LEFT, padx=(0, 6))

        title_col = self._reg_theme(tk.Frame(hdr, bg="#070a0f"), "hdr")
        title_col.pack(side=tk.LEFT)
        self._reg_theme(tk.Label(
            title_col, text="UCAT STUDIO", fg="#58a6ff", bg="#070a0f",
            font=("Consolas", 14, "bold"),
        ), "hdr_accent").pack(anchor="w")
        self._reg_theme(tk.Label(
            title_col, text="IDE, Strict Verifier, Disassembler & TI-83 Premium CE Emulator",
            fg="#7d8590", bg="#070a0f", font=("Segoe UI", 9),
        ), "hdr_muted").pack(anchor="w")

        self.brand_lbl = self._reg_theme(tk.Label(
            hdr, text="  developed by deepdev  ", fg="#040608", bg="#38bdf8",
            font=("Consolas", 9, "bold"), padx=6, pady=3,
        ), "brand_badge")
        self.brand_lbl.pack(side=tk.RIGHT, padx=(8, 0))

        self.btn_update = tk.Button(
            hdr, text="Update",
            command=lambda: open_update_dialog(self.root, "UCAT Studio", "UCATStudio.exe", self.filedialog),
            bg="#12386b", fg="#79c0ff", activebackground="#1f4f94", activeforeground="#ffffff",
            relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=9, pady=3, takefocus=0,
        )
        self.btn_update.pack(side=tk.RIGHT, padx=(6, 0))

        self.audio_var = tk.StringVar(value="Sound: ON")
        self.btn_audio = tk.Button(
            hdr, textvariable=self.audio_var, command=self.toggle_audio,
            bg="#10331c", fg="#7ee787", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=8, pady=3, takefocus=0,
        )
        self.btn_audio.pack(side=tk.RIGHT, padx=4)

        self.file_badge_var = tk.StringVar(value="Untitled.ucat")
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
        paned.add(left, minsize=520)
        paned.add(right, minsize=610)

        # ---- Left Toolbar & Code Editor ----
        tb = self._reg_theme(tk.Frame(left, bg="#0b1017", padx=6, pady=5), "bar")
        tb.pack(fill=tk.X)

        buttons = [
            ("Open", self.open_file, "#141b26", "#e6edf3", "btn_neutral"),
            ("Save", self.save_file, "#141b26", "#e6edf3", "btn_neutral"),
            ("Verify (F7)", lambda: self.verify_now(True), "#12386b", "#ffffff", "fixed"),
            ("Run (F5)", self.run_with_safety_check, "#164e27", "#ffffff", "fixed"),
            ("Pause (F6)", self.toggle_pause, "#4d3308", "#ffffff", "fixed"),
            ("Step (F10)", self.step_vm, "#141b26", "#79c0ff", "btn_neutral"),
            ("Export .h", self.export_c_dialog, "#3b2069", "#ffffff", "fixed"),
        ]
        for lbl, cmd, bg, fg, trole in buttons:
            btn = tk.Button(
                tb, text=lbl, command=cmd, bg=bg, fg=fg, relief=tk.FLAT,
                activebackground="#1e293b", activeforeground="#ffffff",
                padx=8, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
            )
            btn.pack(side=tk.LEFT, padx=2)
            if trole != "fixed":
                self._reg_theme(btn, trole)
        self.btn_silicon = tk.Button(
            tb, text="Silicon .EXE",
            command=lambda: open_silicon_dialog(self.root, lambda: self.editor.get("1.0", "end-1c"), self.filedialog),
            bg="#9a3412", fg="#ffffff", relief=tk.FLAT,
            activebackground="#c2410c", activeforeground="#ffffff",
            padx=8, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
        )
        self.btn_silicon.pack(side=tk.LEFT, padx=2)

        self.cursor_var = tk.StringVar(value="Ln 1, Col 1")
        self._reg_theme(tk.Label(tb, textvariable=self.cursor_var, bg="#0b1017", fg="#7d8590", font=("Consolas", 9)), "bar_muted").pack(side=tk.RIGHT, padx=6)

        ed_wrap = self._reg_theme(tk.Frame(left, bg="#040608"), "root")
        ed_wrap.pack(fill=tk.BOTH, expand=True)

        self.line_nums = tk.Text(
            ed_wrap, width=5, padx=6, pady=6, takefocus=0, border=0,
            bg="#070a0f", fg="#4d5562", state=tk.DISABLED, font=("Consolas", 11),
        )
        self.line_nums.pack(side=tk.LEFT, fill=tk.Y)

        self.editor = tk.Text(
            ed_wrap, wrap=tk.NONE, undo=True, border=0, padx=8, pady=6,
            bg="#040608", fg="#e6edf3", insertbackground="#58a6ff",
            selectbackground="#1c3b5e", font=("Consolas", 11),
        )
        self.sc_y = tk.Scrollbar(ed_wrap, orient=tk.VERTICAL, bg="#080b10", troughcolor="#040608", command=lambda *a: (self.editor.yview(*a), self.line_nums.yview(*a)))
        self.sc_x = tk.Scrollbar(left, orient=tk.HORIZONTAL, bg="#080b10", troughcolor="#040608", command=self.editor.xview)
        self.editor.configure(
            yscrollcommand=lambda *a: (self.sc_y.set(*a), self.line_nums.yview_moveto(a[0])),
            xscrollcommand=self.sc_x.set,
        )
        self.sc_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        self.sc_x.pack(fill=tk.X)

        # Syntax highlight tags
        self.editor.tag_configure("syn_comment", foreground="#545d68")
        self.editor.tag_configure("syn_string", foreground="#a5d6ff")
        self.editor.tag_configure("syn_dir", foreground="#d2a8ff", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_label", foreground="#f2cc60", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_kw", foreground="#ff7b72", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_reg", foreground="#79c0ff", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_num", foreground="#7ee787")
        self.editor.tag_configure("syn_loop", foreground="#ffa657", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_sys", foreground="#f778ba", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("err_line", background="#361116")

        # Live Thorough Code Helper & Corrector ("Did you mean ...?")
        self.corrector_bar = self._reg_theme(tk.Frame(left, bg="#0b1017", padx=6, pady=4), "bar")
        self.corrector_bar.pack(fill=tk.X)
        tk.Label(
            self.corrector_bar, text="Helper", bg="#3b2069", fg="#f0f6fc",
            font=("Consolas", 8, "bold"), padx=5, pady=1,
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_hint_var = tk.StringVar(value="Type #screen -> screenti83 or screenpc")
        self._reg_theme(tk.Label(
            self.corrector_bar, textvariable=self.corrector_hint_var,
            bg="#0b1017", fg="#79c0ff", font=("Segoe UI", 8, "bold"),
        ), "bar_accent").pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_pills = self._reg_theme(tk.Frame(self.corrector_bar, bg="#0b1017"), "bar")
        self.corrector_pills.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.autofix_payload: Optional[Tuple[str, str]] = None
        self.btn_autofix = tk.Button(
            self.corrector_bar, text="Auto-Fix", command=self.apply_autofix,
            bg="#631b21", fg="#ffffff", relief=tk.FLAT, padx=7, pady=1,
            font=("Consolas", 8, "bold"), takefocus=0,
        )

        self.corrector_detail_bar = self._reg_theme(tk.Frame(left, bg="#080b10", padx=8, pady=2), "panel")
        self.corrector_detail_bar.pack(fill=tk.X)
        self.corrector_detail_var = tk.StringVar(
            value="Tip: Mistyped commands, @labels, #ARY, or .fields show 'Did you mean ...?' + syntax help."
        )
        self._reg_theme(tk.Label(
            self.corrector_detail_bar, textvariable=self.corrector_detail_var,
            bg="#080b10", fg="#7ee787", font=("Segoe UI", 8), anchor="w", justify=tk.LEFT, wraplength=640,
        ), "panel_detail").pack(fill=tk.X)

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(
            left, textvariable=self.status_var, anchor="w", padx=10, pady=6,
            bg="#080b10", fg="#3fb950", font=("Consolas", 10, "bold"),
        )
        self.status_lbl.pack(fill=tk.X)

        # ---- Right Pane: Output Control Bar + Dual PC / TI-83 Screens + Keypad + Search + Notebook ----
        out_bar = self._reg_theme(tk.Frame(right, bg="#0b1017", padx=6, pady=4), "bar")
        out_bar.pack(fill=tk.X, padx=6, pady=(4, 2))

        self.btn_toggle_pc = tk.Button(
            out_bar, text="PC Screen", command=lambda: self.set_screen_visible("pc", not self.show_pc),
            bg="#0e2c44", fg="#38bdf8", relief=tk.FLAT, padx=7, pady=2,
            font=("Consolas", 9, "bold"), takefocus=0,
        )
        self.btn_toggle_pc.pack(side=tk.LEFT, padx=(0, 3))

        self.btn_toggle_ti = tk.Button(
            out_bar, text="TI-83 Screen", command=lambda: self.set_screen_visible("ti", not self.show_ti),
            bg="#10331c", fg="#7ee787", relief=tk.FLAT, padx=7, pady=2,
            font=("Consolas", 9, "bold"), takefocus=0,
        )
        self.btn_toggle_ti.pack(side=tk.LEFT, padx=3)

        self.btn_which_screen = tk.Button(
            out_bar, text="? Which #screen", command=self.toggle_which_screen,
            bg="#3b2069", fg="#f0f6fc", relief=tk.FLAT, padx=7, pady=2,
            font=("Consolas", 9, "bold"), takefocus=0,
        )
        self.btn_which_screen.pack(side=tk.RIGHT, padx=(3, 0))

        self.btn_screen_route = tk.Button(
            out_bar, text="#screen -> BOTH", command=self.cycle_screen_route,
            bg="#12386b", fg="#79c0ff", relief=tk.FLAT, padx=7, pady=2,
            font=("Consolas", 9, "bold"), takefocus=0,
        )
        self.btn_screen_route.pack(side=tk.RIGHT, padx=3)

        self.which_bar = tk.Frame(right, bg="#0e1624", padx=8, pady=4)
        self.which_bar_lbl = tk.Label(
            self.which_bar,
            text=(
                "PC SCREEN (Left): Desktop OLED display (#screen console + cyan/color PPU)   |   "
                "TI-83 SCREEN (Right): Calculator LCD (#97ad86 / 160x120 PLAYPAL)\n"
                "Click ✕ on either screen to use 1 at a time  •  "
                "Click [#screen -> ...] to choose where #screen E(...) prints."
            ),
            bg="#0e1624", fg="#c9d1d9", font=("Segoe UI", 8), justify=tk.LEFT, anchor="w",
        )
        self.which_bar_lbl.pack(fill=tk.X)

        self.screens_row = self._reg_theme(tk.Frame(right, bg="#080b10"), "panel")
        self.screens_row.pack(fill=tk.X, padx=6, pady=2)

        self.SCALE = 2
        self.LCD_BG = "#97ad86"
        self.PC_BG = "#05080d"

        self.pc_panel = self._build_screen_panel(
            self.screens_row, target="pc",
            badge_text="PC SCREEN", badge_bg="#0e2c44", badge_fg="#38bdf8",
            title_init="PC OUTPUT (#screen)", caption_text="(PC Output — Desktop Display)",
            caption_fg="#38bdf8", canvas_bg=self.PC_BG, fps_fg="#38bdf8", banner_fg="#7ee787",
        )
        self.ti_panel = self._build_screen_panel(
            self.screens_row, target="ti",
            badge_text="TI-83 CE", badge_bg="#164e27", badge_fg="#7ee787",
            title_init="128x64 MONO LCD", caption_text="(TI-83 Premium CE Emulator)",
            caption_fg="#79c0ff", canvas_bg=self.LCD_BG, fps_fg="#3fb950", banner_fg="#7ee787",
        )

        # Compatibility aliases expected across methods/tests
        self.pc_bezel = self.pc_panel["bezel"]
        self.pc_canvas = self.pc_panel["canvas"]
        self.pc_canvas_img_id = self.pc_panel["img_id"]
        self.pc_img_ref = None
        self.ti_bezel = self.ti_panel["bezel"]
        self.canvas = self.ti_panel["canvas"]
        self.canvas_img_id = self.ti_panel["img_id"]
        self.img_ref = None
        self.lcd_title_var = self.ti_panel["title_var"]
        self.fps_var = self.ti_panel["fps_var"]
        self.screen_banner_var = self.ti_panel["banner_var"]

        self.no_screens_lbl = tk.Label(
            self.screens_row,
            text="Both outputs closed (✕). Click [PC Screen] or [TI-83 Screen] above to open one.",
            bg="#040608", fg="#7d8590", font=("Consolas", 9), pady=22,
        )

        self.mode_var = tk.StringVar(value="Editor Focus (Press F5 or click a screen to send keys)")
        self._reg_theme(tk.Label(right, textvariable=self.mode_var, bg="#080b10", fg="#58a6ff", font=("Segoe UI", 9)), "panel_accent").pack(anchor="w", padx=8)

        self._sync_screen_layout(render=False)

        # Keypad & Hardware Interrupt Strip
        kpad = self._reg_theme(tk.Frame(right, bg="#0b1017", padx=6, pady=5), "bar")
        kpad.pack(fill=tk.X, padx=6, pady=2)

        def bind_btn(btn, kid: int) -> None:
            def down(_e=None) -> None:
                if self.vm:
                    self.vm.keys[kid] = True
                    self.vm.latched_keys[kid] = True
                self.set_play_focus(True)

            def up(_e=None) -> None:
                if self.vm:
                    self.vm.keys[kid] = False

            btn.bind("<ButtonPress-1>", down)
            btn.bind("<ButtonRelease-1>", up)

        dpad = tk.Frame(kpad, bg="#0b1017")
        dpad.pack(side=tk.LEFT, padx=(2, 10))
        for txt, r_i, c_i, kid in [
            ("▲", 0, 1, ucat.KEYS["up"]),
            ("◀", 1, 0, ucat.KEYS["left"]),
            ("▼", 1, 1, ucat.KEYS["down"]),
            ("▶", 1, 2, ucat.KEYS["right"]),
        ]:
            b = tk.Button(dpad, text=txt, width=3, bg="#161e2b", fg="#ffffff", relief=tk.FLAT, takefocus=0)
            b.grid(row=r_i, column=c_i, padx=1, pady=1)
            bind_btn(b, kid)

        fn = tk.Frame(kpad, bg="#0b1017")
        fn.pack(side=tk.LEFT, padx=4)
        for col_i, (lbl, kid, col_bg) in enumerate([
            ("2nd", ucat.KEYS["2nd"], "#12386b"),
            ("Enter", ucat.KEYS["enter"], "#164e27"),
            ("Space", ucat.KEYS["space"], "#161e2b"),
            ("Clear", ucat.KEYS["clear"], "#631b21"),
        ]):
            b = tk.Button(fn, text=lbl, width=6, bg=col_bg, fg="#ffffff", relief=tk.FLAT, takefocus=0)
            b.grid(row=0, column=col_i, padx=2, pady=2)
            bind_btn(b, kid)

        tk.Button(
            fn, text="IRQ0 (#IUCAT0)", bg="#3b2069", fg="#ffffff", relief=tk.FLAT, takefocus=0,
            command=lambda: self.vm and self.vm.trigger_irq(0),
        ).grid(row=1, column=0, columnspan=2, padx=2, pady=2, sticky="ew")
        tk.Button(
            fn, text="IRQ1 (#IUCAT1)", bg="#3b2069", fg="#ffffff", relief=tk.FLAT, takefocus=0,
            command=lambda: self.vm and self.vm.trigger_irq(1),
        ).grid(row=1, column=2, columnspan=2, padx=2, pady=2, sticky="ew")

        tk.Button(
            kpad, text="Run", bg="#164e27", fg="#ffffff", relief=tk.FLAT,
            activebackground="#1f6f37", activeforeground="#ffffff",
            font=("Consolas", 10, "bold"), padx=16, pady=10, takefocus=0, command=self.run_with_safety_check,
        ).pack(side=tk.RIGHT, padx=4)

        # ---- Command Search Bar (live search commands by name -> shows exact output + what it does) ----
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
        btn_clr_s = self._reg_theme(tk.Button(
            search_bar, text="Clear", command=lambda: (self.cmd_search_var.set(""), self.render_cmd_search(focus_tab=True)),
            bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 8), padx=7, pady=2, takefocus=0,
        ), "btn_neutral")
        btn_clr_s.pack(side=tk.LEFT)

        # ---- Inspector Notebook Tabs ----
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

        self.tab_verify = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_console = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_regs = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_disasm = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_docs = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")
        self.tab_settings = self._reg_theme(tk.Frame(self.nb, bg="#040608"), "root")

        self.nb.add(self.tab_verify, text="Verifier & Audit")
        self.nb.add(self.tab_console, text="#screen & HAL")
        self.nb.add(self.tab_regs, text="Registers & Silicon")
        self.nb.add(self.tab_disasm, text="Disassembler")
        self.nb.add(self.tab_docs, text="Cmd Search & Docs")
        self.nb.add(self.tab_settings, text="Settings")

        # Tab 1: Verifier Meters & Report
        meters = self._reg_theme(tk.Frame(self.tab_verify, bg="#080b10", padx=8, pady=6), "panel")
        meters.pack(fill=tk.X, padx=4, pady=4)
        self.code_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_CODE_SIZE, style="Green.Horizontal.TProgressbar")
        self.pool_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_ARRAY_POOL, style="Green.Horizontal.TProgressbar")
        self.code_lbl = tk.StringVar(value=f"Code: 0 / {ucat.UCAT_MAX_CODE_SIZE} B")
        self.pool_lbl = tk.StringVar(value=f"Pool: 0 / {ucat.UCAT_MAX_ARRAY_POOL} floats")
        self._reg_theme(tk.Label(meters, textvariable=self.code_lbl, bg="#080b10", fg="#c9d1d9", font=("Consolas", 9)), "panel_text").grid(row=0, column=0, sticky="w")
        self.code_bar.grid(row=0, column=1, sticky="ew", padx=8)
        self._reg_theme(tk.Label(meters, textvariable=self.pool_lbl, bg="#080b10", fg="#c9d1d9", font=("Consolas", 9)), "panel_text").grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.pool_bar.grid(row=1, column=1, sticky="ew", padx=8, pady=(4, 0))
        meters.columnconfigure(1, weight=1)

        self.verify_txt = tk.Text(self.tab_verify, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.verify_txt.pack(fill=tk.BOTH, expand=True)
        self.verify_txt.tag_configure("PASS", foreground="#3fb950", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("ERROR", foreground="#ff7b72", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("WARN", foreground="#d29922")
        self.verify_txt.tag_configure("INFO", foreground="#79c0ff")

        # Tab 2: Console & Simulated HAL Controls
        hal_bar = self._reg_theme(tk.Frame(self.tab_console, bg="#080b10", padx=8, pady=4), "panel")
        hal_bar.pack(fill=tk.X)
        self._reg_theme(tk.Label(hal_bar, text="Mock ADC (#adc):", bg="#080b10", fg="#7d8590", font=("Consolas", 9)), "panel_muted").pack(side=tk.LEFT)
        tk.Scale(
            hal_bar, from_=0, to=4095, orient=tk.HORIZONTAL, variable=self.adc_value,
            bg="#080b10", fg="#7ee787", troughcolor="#040608", highlightthickness=0, length=120,
        ).pack(side=tk.LEFT, padx=(4, 12))
        tk.Checkbutton(
            hal_bar, text="Mock GPIO IN=1 (#gpio)", variable=self.gpio_in,
            bg="#080b10", fg="#d2a8ff", selectcolor="#040608", activebackground="#080b10", font=("Consolas", 9),
        ).pack(side=tk.LEFT)

        self.console_txt = tk.Text(self.tab_console, bg="#040608", fg="#e6edf3", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.console_txt.pack(fill=tk.BOTH, expand=True)
        self.console_txt.tag_configure("SCREEN", foreground="#7ee787")
        self.console_txt.tag_configure("SYS", foreground="#d2a8ff")
        self.console_txt.tag_configure("ERR", foreground="#ff7b72")

        # Tab 3: Registers & Debugger
        self.regs_txt = tk.Text(self.tab_regs, bg="#040608", fg="#79c0ff", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.regs_txt.pack(fill=tk.BOTH, expand=True)

        # Tab 4: Disassembler
        self.disasm_txt = tk.Text(self.tab_disasm, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.disasm_txt.pack(fill=tk.BOTH, expand=True)
        self.disasm_txt.tag_configure("cur_pc", background="#152b44", foreground="#ffffff")

        # Tab 5: Command Search Results & Docs
        search_hdr = self._reg_theme(tk.Frame(self.tab_docs, bg="#080b10", padx=8, pady=4), "panel")
        search_hdr.pack(fill=tk.X)
        self.search_summary_var = tk.StringVar(value=f"All {len(COMMAND_CATALOG)} UCAT Commands (type in Search Cmd above to filter)")
        self._reg_theme(tk.Label(
            search_hdr, textvariable=self.search_summary_var, bg="#080b10", fg="#7ee787", font=("Consolas", 9, "bold"), anchor="w",
        ), "panel_detail").pack(fill=tk.X)
        self.search_insert_bar = self._reg_theme(tk.Frame(search_hdr, bg="#080b10"), "panel")
        self.search_insert_bar.pack(fill=tk.X, pady=(3, 0))

        self.docs_txt = tk.Text(self.tab_docs, bg="#040608", fg="#c9d1d9", font=("Consolas", 9), border=0, padx=8, pady=6, wrap=tk.WORD)
        self.docs_txt.pack(fill=tk.BOTH, expand=True)
        self.docs_txt.tag_configure("CMD_HDR", foreground="#58a6ff", font=("Consolas", 10, "bold"))
        self.docs_txt.tag_configure("CMD_SYN", foreground="#d2a8ff", font=("Consolas", 9, "bold"))
        self.docs_txt.tag_configure("CMD_OUT", foreground="#7ee787", font=("Consolas", 9, "bold"))
        self.docs_txt.tag_configure("CMD_DESC", foreground="#c9d1d9", font=("Consolas", 9))
        self.docs_txt.tag_configure("CMD_EX", foreground="#f2cc60", font=("Consolas", 9))
        self.docs_txt.tag_configure("CMD_DID", foreground="#ffa657", font=("Consolas", 10, "bold"))
        self.render_cmd_search(focus_tab=False)

        # Tab 6: Settings & Theme Switcher
        self.settings_box = self._reg_theme(tk.Frame(self.tab_settings, bg="#080b10", padx=12, pady=10), "panel")
        self.settings_box.pack(fill=tk.BOTH, expand=True, padx=6, pady=6)
        self._reg_theme(tk.Label(
            self.settings_box, text="Appearance & Theme", bg="#080b10", fg="#58a6ff", font=("Consolas", 11, "bold"),
        ), "panel_accent").pack(anchor="w", pady=(0, 6))

        th_grid = self._reg_theme(tk.Frame(self.settings_box, bg="#080b10"), "panel")
        th_grid.pack(fill=tk.X, pady=(0, 10))
        self.theme_buttons: Dict[str, object] = {}
        for ti, (tname, tpalette) in enumerate(STUDIO_THEMES.items()):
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
            b_f = self._reg_theme(tk.Button(
                fnt_row, text=lbl_s, command=lambda d=delta: self.set_font_size(self.editor_font_size + d),
                bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 9, "bold"), padx=9, pady=2, takefocus=0,
            ), "btn_neutral")
            b_f.pack(side=tk.LEFT, padx=3)
        self._reg_theme(tk.Label(
            fnt_row, textvariable=self.font_size_var, bg="#080b10", fg="#7ee787", font=("Consolas", 9, "bold"), padx=6,
        ), "panel_detail").pack(side=tk.LEFT)

        self._reg_theme(tk.Label(
            self.settings_box, text="Safety & Interactive Controls", bg="#080b10", fg="#58a6ff", font=("Consolas", 11, "bold"),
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
        btn_rst = self._reg_theme(tk.Button(
            fun_row, text="Reset Defaults", command=lambda: (self.apply_theme("Obsidian Dark"), self.set_font_size(11), self.warn_before_run_var.set(True)),
            bg="#141b26", fg="#e6edf3", relief=tk.FLAT, font=("Consolas", 9), padx=10, pady=4, takefocus=0,
        ), "btn_neutral")
        btn_rst.pack(side=tk.LEFT)

        # Lookup LUTs for TI-83 monochrome LCD and PC OLED screen rendering
        self.PPM_MONO_HDR = f"P6\n{ucat.UCAT_DISP_W} {ucat.UCAT_DISP_H}\n255\n".encode("ascii")
        self.MONO_LUT = self._build_mono_lut((151, 173, 134), (14, 22, 16))
        self.PC_MONO_LUT = self._build_mono_lut((5, 8, 13), (56, 189, 248))

    @staticmethod
    def _build_mono_lut(bg: Tuple[int, int, int], fg: Tuple[int, int, int]) -> List[bytes]:
        bg_b, fg_b = bytes(bg), bytes(fg)
        lut: List[bytes] = []
        for bv in range(256):
            row = bytearray()
            for bit in range(8):
                row.extend(fg_b if ((bv >> bit) & 1) else bg_b)
            lut.append(bytes(row))
        return lut

    def _build_screen_panel(
        self, parent, target: str, badge_text: str, badge_bg: str, badge_fg: str,
        title_init: str, caption_text: str, caption_fg: str, canvas_bg: str,
        fps_fg: str, banner_fg: str,
    ) -> Dict[str, object]:
        tk = self.tk
        bezel = tk.Frame(parent, bg="#020305", bd=2, relief=tk.RIDGE, padx=6, pady=5)
        top = tk.Frame(bezel, bg="#020305")
        top.pack(fill=tk.X)

        tk.Label(
            top, text=badge_text, bg=badge_bg, fg=badge_fg,
            font=("Consolas", 8, "bold"), padx=5, pady=1,
        ).pack(side=tk.LEFT, padx=(0, 5))

        title_var = tk.StringVar(value=title_init)
        tk.Label(top, textvariable=title_var, bg="#020305", fg="#7d8590", font=("Consolas", 8, "bold")).pack(side=tk.LEFT)

        tk.Button(
            top, text="✕", bg="#1f0e13", fg="#ff7b72",
            activebackground="#631b21", activeforeground="#ffffff",
            relief=tk.FLAT, font=("Segoe UI", 8, "bold"), padx=5, pady=0, takefocus=0,
            command=lambda t=target: self.set_screen_visible(t, False),
        ).pack(side=tk.RIGHT, padx=(4, 0))

        fps_var = tk.StringVar(value="FRAMES: 0")
        tk.Label(top, textvariable=fps_var, bg="#020305", fg=fps_fg, font=("Consolas", 8, "bold")).pack(side=tk.RIGHT)

        canvas = tk.Canvas(
            bezel, width=ucat.UCAT_DISP_W * 2, height=ucat.UCAT_DISP_H * 2,
            bg=canvas_bg, highlightthickness=2, highlightbackground="#161f2c",
        )
        canvas.pack(pady=(3, 2))
        img_id = canvas.create_image(0, 0, anchor=tk.NW)

        tk.Label(
            bezel, text=caption_text, bg="#020305", fg=caption_fg, font=("Consolas", 9, "bold"),
        ).pack(pady=(0, 1))

        banner_var = tk.StringVar(value="")
        tk.Label(
            bezel, textvariable=banner_var, bg="#020305", fg=banner_fg, font=("Consolas", 8), anchor="w",
        ).pack(fill=tk.X)

        return {
            "target": target,
            "bezel": bezel,
            "canvas": canvas,
            "img_id": img_id,
            "img_ref": None,
            "canvas_bg": canvas_bg,
            "title_var": title_var,
            "fps_var": fps_var,
            "banner_var": banner_var,
        }

    def _screen_allows(self, target: str) -> bool:
        if self.screen_route == "BOTH":
            return True
        if self.screen_route == "PC":
            return target == "pc"
        return target == "ti"

    def _compute_display_dims(self, has_color: bool) -> Tuple[int, int, int]:
        both = self.show_pc and self.show_ti
        scale = 2 if both else 3
        if has_color:
            return (scale, 256, 192) if both else (scale, 480, 360)
        return scale, ucat.UCAT_DISP_W * scale, ucat.UCAT_DISP_H * scale

    def _sync_screen_layout(self, render: bool = True) -> None:
        self.pc_bezel.grid_forget()
        self.ti_bezel.grid_forget()
        self.no_screens_lbl.grid_forget()

        if self.show_pc and self.show_ti:
            self.screens_row.columnconfigure(0, weight=1, uniform="screens")
            self.screens_row.columnconfigure(1, weight=1, uniform="screens")
            self.pc_bezel.grid(row=0, column=0, sticky="nsew", padx=(0, 3))
            self.ti_bezel.grid(row=0, column=1, sticky="nsew", padx=(3, 0))
        elif self.show_pc:
            self.screens_row.columnconfigure(0, weight=1, uniform="")
            self.screens_row.columnconfigure(1, weight=0, uniform="")
            self.pc_bezel.grid(row=0, column=0, columnspan=2, sticky="nsew")
        elif self.show_ti:
            self.screens_row.columnconfigure(0, weight=1, uniform="")
            self.screens_row.columnconfigure(1, weight=0, uniform="")
            self.ti_bezel.grid(row=0, column=0, columnspan=2, sticky="nsew")
        else:
            self.screens_row.columnconfigure(0, weight=1, uniform="")
            self.screens_row.columnconfigure(1, weight=0, uniform="")
            self.no_screens_lbl.grid(row=0, column=0, columnspan=2, sticky="ew")

        self.btn_toggle_pc.configure(
            text="● PC Screen" if self.show_pc else "+ PC Screen",
            bg="#0e2c44" if self.show_pc else "#141b26",
            fg="#38bdf8" if self.show_pc else "#7d8590",
        )
        self.btn_toggle_ti.configure(
            text="● TI-83 Screen" if self.show_ti else "+ TI-83 Screen",
            bg="#10331c" if self.show_ti else "#141b26",
            fg="#7ee787" if self.show_ti else "#7d8590",
        )

        route_styles = {
            "BOTH": ("#screen -> BOTH", "#12386b", "#79c0ff"),
            "TI-83": ("#screen -> TI-83", "#10331c", "#7ee787"),
            "PC": ("#screen -> PC", "#0e2c44", "#38bdf8"),
        }
        rtxt, rbg, rfg = route_styles[self.screen_route]
        self.btn_screen_route.configure(text=rtxt, bg=rbg, fg=rfg)
        self.btn_which_screen.configure(
            bg="#563196" if self.show_which_overlay else "#3b2069",
            text="✓ Which #screen" if self.show_which_overlay else "? Which #screen",
        )

        self.SCALE = 2 if (self.show_pc and self.show_ti) else 3
        has_color = bool(self.vm and self.vm.color_mode and self.vm.display_cfb is not None)
        _, cw, ch = self._compute_display_dims(has_color)
        for panel in (self.pc_panel, self.ti_panel):
            panel["canvas"].configure(width=cw, height=ch)

        if render and self.vm is not None:
            self.render_vm_ui()
        else:
            for panel in (self.pc_panel, self.ti_panel):
                self._draw_which_badge(panel)

    def set_screen_visible(self, target: str, visible: bool) -> None:
        if target == "pc":
            self.show_pc = bool(visible)
        else:
            self.show_ti = bool(visible)
        # Keep #screen printing on the remaining screen if exclusive route matched hidden screen
        if not self.show_pc and self.show_ti and self.screen_route == "PC":
            self.screen_route = "TI-83"
        elif not self.show_ti and self.show_pc and self.screen_route == "TI-83":
            self.screen_route = "PC"
        self._sync_screen_layout(render=True)

    def cycle_screen_route(self) -> None:
        order = ["BOTH", "TI-83", "PC"]
        self.screen_route = order[(order.index(self.screen_route) + 1) % len(order)]
        self._sync_screen_layout(render=True)

    def toggle_which_screen(self) -> None:
        self.show_which_overlay = not self.show_which_overlay
        if self.show_which_overlay:
            self.which_bar.pack(fill=self.tk.X, padx=6, pady=(0, 2), before=self.screens_row)
        else:
            self.which_bar.pack_forget()
        self._sync_screen_layout(render=(self.vm is not None))

    def _draw_which_badge(self, panel: Dict[str, object]) -> None:
        canvas = panel["canvas"]
        canvas.delete("which_tag")
        if not self.show_which_overlay:
            return
        w = int(canvas.cget("width"))
        is_pc = panel["target"] == "pc"
        bg = "#0e2c44" if is_pc else "#10331c"
        fg = "#38bdf8" if is_pc else "#7ee787"
        lbl = "THIS IS: PC #screen" if is_pc else "THIS IS: TI-83 #screen"
        canvas.create_rectangle(4, 4, min(w - 4, 212), 24, fill=bg, outline=fg, width=1, tags=("which_tag",))
        canvas.create_text(10, 14, anchor="w", text=lbl, fill=fg, font=("Consolas", 9, "bold"), tags=("which_tag",))

    def _bind_events(self) -> None:
        self.corrector_first_item: Optional[Tuple[str, str, int, int, str]] = None
        self._bind_canvas_pointer(self.canvas, "ti")
        self._bind_canvas_pointer(self.pc_canvas, "pc")
        self.editor.bind("<Button-1>", lambda _e: self.set_play_focus(False))
        self.editor.bind("<KeyRelease>", self._on_editor_change)
        self.editor.bind("<ButtonRelease-1>", lambda _e: (self._update_cursor_pos(), self._update_corrector()))
        self.editor.bind("<Tab>", self._on_editor_tab)
        self.root.bind("<Control-space>", lambda _e: (self._accept_first_suggestion(), "break")[1])
        self.root.bind("<Control-o>", lambda _e: (self.open_file(), "break")[1])
        self.root.bind("<Control-s>", lambda _e: (self.save_file(), "break")[1])

        self.tk_keymap = build_full_tk_keymap()
        self.root.bind_all("<KeyPress>", self._on_key_down)
        self.root.bind_all("<KeyRelease>", self._on_key_up)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def _bind_canvas_pointer(self, canvas, target: str) -> None:
        def _update_xy(ev) -> None:
            if self.vm is None:
                return
            w = max(1, int(canvas.cget("width")))
            h = max(1, int(canvas.cget("height")))
            lw = ucat.UCAT_DISP_CW if self.vm.color_mode else ucat.UCAT_DISP_W
            lh = ucat.UCAT_DISP_CH if self.vm.color_mode else ucat.UCAT_DISP_H
            self.vm.mouse_x = max(0, min(lw - 1, int(ev.x * lw / w)))
            self.vm.mouse_y = max(0, min(lh - 1, int(ev.y * lh / h)))

        def _press(ev, kid: int) -> None:
            self.set_play_focus(True)
            _update_xy(ev)
            if self.vm is not None:
                self.vm.keys[kid] = True
                self.vm.latched_keys[kid] = True
                self.vm.last_key = kid

        def _release(ev, kid: int) -> None:
            _update_xy(ev)
            if self.vm is not None:
                self.vm.keys[kid] = False

        canvas.bind("<Motion>", _update_xy)
        canvas.bind("<ButtonPress-1>", lambda e: _press(e, ucat.KEYS["click"]))
        canvas.bind("<ButtonRelease-1>", lambda e: _release(e, ucat.KEYS["click"]))
        canvas.bind("<ButtonPress-3>", lambda e: _press(e, ucat.KEYS["rclick"]))
        canvas.bind("<ButtonRelease-3>", lambda e: _release(e, ucat.KEYS["rclick"]))

    def toggle_audio(self) -> None:
        self.audio.muted = not self.audio.muted
        if self.audio.muted:
            self.audio.stop_music()
        self.audio_var.set("Sound: MUTE" if self.audio.muted else "Sound: ON")
        self.btn_audio.configure(
            bg="#4d1f24" if self.audio.muted else "#10331c",
            fg="#ff7b72" if self.audio.muted else "#7ee787",
        )

    def on_cat_touch(self) -> None:
        self.meow_count += 1
        self.audio.play_meow()
        th = STUDIO_THEMES.get(self.current_theme, STUDIO_THEMES["Obsidian Dark"])
        self.meow_lbl.configure(
            text="Meow! =^._.^=", bg="#3b2069", fg="#f2cc60", padx=8, pady=2,
        )
        if self._meow_job is not None:
            try:
                self.root.after_cancel(self._meow_job)
            except Exception:
                pass
        def _clear_meow() -> None:
            self._meow_job = None
            try:
                t = STUDIO_THEMES.get(self.current_theme, STUDIO_THEMES["Obsidian Dark"])
                self.meow_lbl.configure(text="", bg=t["hdr_bg"], padx=0)
            except Exception:
                pass
        self._meow_job = self.root.after(1500, _clear_meow)

    def render_cmd_search(self, focus_tab: bool = False) -> None:
        tk = self.tk
        q = self.cmd_search_var.get()
        did, hits = search_command_catalog(q)
        for ch in self.search_insert_bar.winfo_children():
            ch.destroy()
        th = STUDIO_THEMES.get(self.current_theme, STUDIO_THEMES["Obsidian Dark"])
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
            msg = f"All {len(COMMAND_CATALOG)} UCAT Commands (type in Search Cmd above to filter)"
        self.search_summary_var.set(msg)

        self.docs_txt.configure(state=tk.NORMAL)
        self.docs_txt.delete("1.0", tk.END)
        if did:
            self.docs_txt.insert(tk.END, f"Did you mean: {did} ?\n\n", "CMD_DID")
        if not hits:
            self.docs_txt.insert(tk.END, f"No commands matched '{q}'. Try keywords like: screen, timer, uwc, for, sort, rgb, appvar, try.\n\n", "CMD_DESC")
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
            self.docs_txt.insert(tk.END, "\n" + QUICK_REF_TEXT, "CMD_DESC")
        self.docs_txt.configure(state=tk.DISABLED)
        if focus_tab:
            self.nb.select(self.tab_docs)

    def apply_theme(self, theme_name: str) -> None:
        if theme_name not in STUDIO_THEMES:
            return
        self.current_theme = theme_name
        self.theme_var.set(theme_name)
        th = STUDIO_THEMES[theme_name]
        fs = self.editor_font_size
        self.root.configure(bg=th["root_bg"])
        self._configure_ttk_style()

        role_bg = {
            "root": th["root_bg"], "panel": th["panel_bg"], "panel_text": th["panel_bg"],
            "panel_muted": th["panel_bg"], "panel_accent": th["panel_bg"], "panel_detail": th["panel_bg"],
            "bar": th["bar_bg"], "bar_muted": th["bar_bg"], "bar_accent": th["bar_bg"],
            "hdr": th["hdr_bg"], "hdr_accent": th["hdr_bg"], "hdr_muted": th["hdr_bg"],
            "brand_badge": th["accent"], "badge": th["btn_bg"],
            "btn_neutral": th["btn_bg"], "editor_box": th["ed_bg"],
        }
        role_fg = {
            "panel_text": th["text_fg"], "panel_muted": th["muted"], "panel_accent": th["accent"],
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
            ("syn_num", "syn_num", False), ("syn_loop", "syn_loop", True),
            ("syn_sys", "syn_sys", True),
        ]:
            self.editor.tag_configure(tag, foreground=th[key], font=("Consolas", fs, "bold" if bold else "normal"))
        self.editor.tag_configure("err_line", background=th["err_line"])

        for tw in (self.verify_txt, self.console_txt, self.regs_txt, self.disasm_txt, self.docs_txt):
            tw.configure(bg=th["ed_bg"], fg=th["text_fg"])
        self.regs_txt.configure(fg=th["accent"])
        self.verify_txt.tag_configure("PASS", foreground=th["ok_fg"])
        self.verify_txt.tag_configure("ERROR", foreground=th["err_fg"])
        self.verify_txt.tag_configure("WARN", foreground=th["warn_fg"])
        self.verify_txt.tag_configure("INFO", foreground=th["accent"])
        self.console_txt.tag_configure("SCREEN", foreground=th["detail_fg"])
        self.console_txt.tag_configure("ERR", foreground=th["err_fg"])
        self.disasm_txt.tag_configure("cur_pc", background=th["cur_pc_bg"], foreground=th["cur_pc_fg"])
        self.docs_txt.tag_configure("CMD_HDR", foreground=th["accent"])
        self.docs_txt.tag_configure("CMD_SYN", foreground=th["syn_dir"])
        self.docs_txt.tag_configure("CMD_OUT", foreground=th["detail_fg"])
        self.docs_txt.tag_configure("CMD_DESC", foreground=th["text_fg"])
        self.docs_txt.tag_configure("CMD_EX", foreground=th["syn_label"])
        self.docs_txt.tag_configure("CMD_DID", foreground=th["syn_loop"])

        try:
            self.chk_warn_run.configure(bg=th["panel_bg"], fg=th["fg"], selectcolor=th["ed_bg"], activebackground=th["panel_bg"])
            self.no_screens_lbl.configure(bg=th["ed_bg"], fg=th["muted"])
            if not self._meow_job:
                self.meow_lbl.configure(bg=th["hdr_bg"])
            for tname, btn in self.theme_buttons.items():
                btn.configure(relief=tk.SUNKEN if tname == theme_name else tk.RIDGE, bd=3 if tname == theme_name else 1)
        except Exception:
            pass
        self._update_corrector()
        self.render_cmd_search(focus_tab=False)

    def set_font_size(self, size: int) -> None:
        fs = max(9, min(16, int(size)))
        self.editor_font_size = fs
        self.font_size_var.set(fs)
        self.apply_theme(self.current_theme)

    def run_with_safety_check(self) -> None:
        if self.warn_before_run_var.get():
            th = STUDIO_THEMES.get(self.current_theme, STUDIO_THEMES["Obsidian Dark"])
            if not confirm_pre_run_warning(self.root, save_cb=self.save_file, theme=th):
                return
        self.compile_and_run()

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

    def _on_editor_tab(self, _ev=None) -> Optional[str]:
        line_before = self.editor.get("insert linestart", "insert")
        if self.corrector_first_item is not None and re.search(
            r"(?:#[A-Za-z0-9_]*|IUC\(\s*[A-Za-z0-9_]*|#color\(\s*[A-Za-z]*|O\(#[A-Za-z0-9_]*|\.[A-Za-z0-9_]*|J\([A-Za-z0-9_]*)$",
            line_before,
        ):
            self._accept_first_suggestion()
            return "break"
        return None

    def _update_corrector(self) -> None:
        tk = self.tk
        line_before = self.editor.get("insert linestart", "insert")
        full_src = self.editor.get("1.0", "end-1c")
        err = self.last_report.error if (self.last_report and not self.last_report.ok) else None
        res = suggest_code_help(line_before, source_context=full_src, error=err)
        hint = str(res["banner"])
        detail = str(res["detail"])
        items: List[Tuple[str, str, int, int, str]] = list(res["pills"])  # type: ignore[arg-type]
        self.corrector_hint_var.set(hint)
        self.corrector_detail_var.set(detail)
        self.corrector_first_item = items[0] if items else None
        for child in self.corrector_pills.winfo_children():
            child.destroy()
        th = STUDIO_THEMES.get(self.current_theme, STUDIO_THEMES["Obsidian Dark"])
        for lbl, rep, rlen, back, _desc in items[:6]:
            is_target = lbl in ("screenti83", "screenpc") or lbl.startswith("Did you mean") or lbl.startswith("-> ")
            tk.Button(
                self.corrector_pills, text=lbl,
                bg="#12386b" if is_target else th["btn_bg"],
                fg="#7ee787" if is_target else th["btn_fg"],
                activebackground="#1e4f96", activeforeground="#ffffff",
                relief=tk.FLAT, padx=6, pady=1, font=("Consolas", 8, "bold"), takefocus=0,
                command=lambda r=rep, rl=rlen, bk=back: self._apply_suggestion(r, rl, bk),
            ).pack(side=tk.LEFT, padx=2)

    def apply_autofix(self) -> None:
        if not self.autofix_payload:
            return
        _lbl, patched = self.autofix_payload
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", patched)
        self._refresh_lines_and_highlight()
        self.verify_now(False)
        self._update_corrector()

    def set_play_focus(self, active: bool) -> None:
        self.play_focus = bool(active)
        if self.play_focus:
            focus_canvas = self.canvas if self.show_ti else self.pc_canvas
            focus_canvas.focus_set()
            self.canvas.configure(highlightbackground="#58a6ff")
            self.pc_canvas.configure(highlightbackground="#58a6ff")
            self.mode_var.set("Screen Keys ACTIVE (Arrows/WASD/Enter/Space/2nd | Click code editor to type)")
        else:
            self.canvas.configure(highlightbackground="#161f2c")
            self.pc_canvas.configure(highlightbackground="#161f2c")
            self.mode_var.set("Editor Focus (Press F5 or click a screen to play)")

    def _update_cursor_pos(self) -> None:
        idx = self.editor.index("insert")
        ln, col = idx.split(".")
        self.cursor_var.set(f"Ln {ln}, Col {int(col) + 1}")

    def _refresh_lines_and_highlight(self) -> None:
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
            ("syn_dir", self.SYNTAX_DIR),
            ("syn_sys", r"#[A-Za-z_][A-Za-z0-9_]*"),
            ("syn_label", r"@(?:end|[A-Za-z][A-Za-z0-9_]*)\b"),
            ("syn_reg", r"\b[NXYZ]\b"),
            ("syn_kw", self.SYNTAX_KW),
            ("syn_num", r"\b\d+(?:\.\d+)?\b"),
            ("syn_string", r'"(?:\\.|[^"\\])*"'),
            ("syn_comment", r"_[^_]*_"),
        ]
        for tag, pat in rules:
            for m in re.finditer(pat, txt):
                s_idx = f"1.0+{m.start()}c"
                e_idx = f"1.0+{m.end()}c"
                self.editor.tag_add(tag, s_idx, e_idx)

    def _on_editor_change(self, _ev=None) -> None:
        self._update_cursor_pos()
        self._refresh_lines_and_highlight()
        self._update_corrector()
        if self.check_job is not None:
            self.root.after_cancel(self.check_job)
        self.check_job = self.root.after(260, lambda: self.verify_now(False))

    def verify_now(self, focus_tab: bool = True) -> Optional[ucat.UcatProgram]:
        tk = self.tk
        self._update_corrector()
        self.editor.tag_remove("err_line", "1.0", tk.END)
        src = self.editor.get("1.0", "end-1c")
        rep = verify_ucat_program(src)
        self.last_report = rep

        self.verify_txt.configure(state=tk.NORMAL)
        self.verify_txt.delete("1.0", tk.END)

        if not rep.ok and rep.error is not None:
            e = rep.error
            self.autofix_payload = compute_autofix(src, e)
            if self.autofix_payload:
                self.btn_autofix.configure(text=f"Fix: {self.autofix_payload[0]}")
                self.btn_autofix.pack(side=tk.RIGHT, padx=(6, 0))
            else:
                self.btn_autofix.pack_forget()
            self.status_lbl.configure(fg="#ff7b72", bg="#1f0b0e")
            self.status_var.set(f"FAIL [Line {e.line}, Col {e.col}] {e.code}: {e.message}")
            self.editor.tag_add("err_line", f"{e.line}.0", f"{e.line}.end+1c")
            self.verify_txt.insert(tk.END, f"FAIL  [{e.code}]\n", "ERROR")
            self.verify_txt.insert(tk.END, f"Location : Line {e.line}, Column {e.col}\n")
            self.verify_txt.insert(tk.END, f"Details  : {e.message}\n")
            exp = explain_error_thoroughly(src, e)
            self.verify_txt.insert(tk.END, f"\nHelper   : {exp['short_title']}\n", "INFO")
            if exp["detail"]:
                self.verify_txt.insert(tk.END, f"Guide    : {exp['detail']}\n")
            if exp["example"]:
                self.verify_txt.insert(tk.END, f"Example  :\n  {str(exp['example']).replace(chr(10), chr(10) + '  ')}\n", "WARN")
            self.code_bar["value"] = 0
            self.pool_bar["value"] = 0
            self.code_lbl.set(f"Code: ERR / {ucat.UCAT_MAX_CODE_SIZE} B")
            self.pool_lbl.set(f"Pool: ERR / {ucat.UCAT_MAX_ARRAY_POOL}")
            self.verify_txt.configure(state=tk.DISABLED)
            if focus_tab:
                self.nb.select(self.tab_verify)
                self.editor.mark_set("insert", f"{e.line}.{max(0, e.col - 1)}")
                self.editor.see("insert")
            return None

        self.autofix_payload = None
        self.btn_autofix.pack_forget()

        prog = rep.prog
        st = rep.stats
        wcount = int(st.get("warnings", 0))
        if wcount > 0:
            self.status_lbl.configure(fg="#d29922", bg="#1a1407")
            self.status_var.set(
                f"PASS ({wcount} warning{'s' if wcount != 1 else ''}) | "
                f"{st['code_bytes']}/{st['max_code_bytes']} B | Labels: {st['labels']} | Pool: {st['array_pool_used']}"
            )
        else:
            self.status_lbl.configure(fg="#3fb950", bg="#09170e")
            self.status_var.set(
                f"PERFECT PASS | Code: {st['code_bytes']}/{st['max_code_bytes']} B | "
                f"Labels: {st['labels']} ({st['funcs']} funcs) | Arrays: {st['arrays']} ({st['array_pool_used']} vals)"
            )

        self.code_bar["value"] = int(st["code_bytes"])
        self.pool_bar["value"] = int(st["array_pool_used"])
        self.code_lbl.set(f"Code: {st['code_bytes']} / {st['max_code_bytes']} B")
        self.pool_lbl.set(f"Pool: {st['array_pool_used']} / {st['max_array_pool']} floats")

        self.verify_txt.insert(tk.END, "VERIFICATION PASSED (Two-Pass Compiler Parity OK)\n\n", "PASS")
        self.verify_txt.insert(
            tk.END,
            f"Bytecode    : {st['code_bytes']} B ({st['instructions']} instructions)\n"
            f"String Pool : {st['strings_bytes']} / {st['max_strings_bytes']} B\n"
            f"Array Pool  : {st['array_pool_used']} / {st['max_array_pool']} floats across {st['arrays']} arrays\n"
            f"Labels/Funcs: {st['labels']} total ({st['funcs']} @end subroutines)\n"
            f"Interrupts  : #IUCAT0={'ON' if st['isr0'] else 'OFF'} | #IUCAT1={'ON' if st['isr1'] else 'OFF'}\n"
            f"Display Mode: {'256-Color PPU (160x120 / HD)' if st['color_ppu'] else 'TI-83 Classic Mono (128x64)'}\n\n",
        )
        if rep.findings:
            self.verify_txt.insert(tk.END, "Static Audit Findings:\n", "INFO")
            for f in rep.findings:
                self.verify_txt.insert(tk.END, f"  [{f.level}] L{f.line}:{f.col} {f.code} — {f.message}\n", f.level)
        else:
            self.verify_txt.insert(tk.END, "Static Audit: 0 warnings — clean for PC, ESP32 & TI-83 CE!\n", "PASS")

        if prog.labels:
            self.verify_txt.insert(tk.END, "\nSymbol Table:\n", "INFO")
            for lbl in prog.labels:
                kind = "SUB(@end)" if lbl.is_func else "LABEL    "
                self.verify_txt.insert(tk.END, f"  @{lbl.name:20s} {kind} PC=0x{lbl.start_pc:04X}\n")

        self.verify_txt.configure(state=tk.DISABLED)

        self.disasm_txt.configure(state=tk.NORMAL)
        self.disasm_txt.delete("1.0", tk.END)
        self.disasm_txt.insert("1.0", ucat.disassemble_ucat(prog))
        self.disasm_txt.configure(state=tk.DISABLED)
        return prog

    def _visible_logs_for(self, vm: ucat.UcatVM, target: str) -> List[str]:
        if not self._screen_allows(target):
            return []
        bit = 2 if target == "pc" else 1
        tgs = getattr(vm, "log_targets", None)
        if tgs and len(tgs) == len(vm.logs):
            return [m for m, tm in zip(vm.logs, tgs) if (tm & bit)]
        return list(vm.logs)

    def _render_single_screen(
        self, panel: Dict[str, object], vm: ucat.UcatVM,
        has_color: bool, has_mono_px: bool, scale: int, cw: int, ch: int,
    ) -> None:
        tk = self.tk
        target = str(panel["target"])
        is_pc = (target == "pc")
        canvas = panel["canvas"]
        canvas.delete("screen_text")
        routed = self._screen_allows(target)
        t_logs = self._visible_logs_for(vm, target)

        if has_color:
            use_true_rgb = is_pc and getattr(vm, "pc_rgb_mode", False) and getattr(vm, "display_rgb_fb", None) is not None
            panel["title_var"].set(
                f"{'PC TRUE-RGB' if use_true_rgb else ('PC PPU' if is_pc else '160x120 PLAYPAL')} ({cw}x{ch})"
            )
            rgb_arr = vm.display_rgb_fb if use_true_rgb else vm._pack.PLAYPAL_RGB[vm.display_cfb]
            if Image is not None and ImageTk is not None:
                im = Image.fromarray(rgb_arr).resize((cw, ch), Image.Resampling.NEAREST)
                ph = ImageTk.PhotoImage(im)
                panel["img_ref"] = ph
            else:
                ppm = f"P6\n{ucat.UCAT_DISP_CW} {ucat.UCAT_DISP_CH}\n255\n".encode("ascii") + rgb_arr.tobytes()
                raw = tk.PhotoImage(data=ppm)
                ph = raw.zoom(scale) if cw >= ucat.UCAT_DISP_CW * scale else raw.zoom(3).subsample(2)
                panel["img_ref"] = (raw, ph)
            canvas.configure(width=cw, height=ch, bg="#020305")
            canvas.itemconfigure(panel["img_id"], image=ph)
        else:
            lut = self.PC_MONO_LUT if is_pc else self.MONO_LUT
            if t_logs and not has_mono_px:
                panel["title_var"].set("PC CONSOLE (#screenpc)" if is_pc else "128x64 #screenti83")
            else:
                panel["title_var"].set(f"{'PC DISPLAY' if is_pc else '128x64 MONO'} ({cw}x{ch})")
            canvas.configure(width=cw, height=ch, bg=panel["canvas_bg"])
            rgb = bytearray(self.PPM_MONO_HDR)
            for bv in vm.display_fb:
                rgb.extend(lut[bv])
            raw = tk.PhotoImage(data=bytes(rgb))
            ph = raw.zoom(scale)
            panel["img_ref"] = (raw, ph)
            canvas.itemconfigure(panel["img_id"], image=ph)

            if vm.logs and not has_mono_px:
                top_y = 28 if self.show_which_overlay else 10
                row_step = max(16, (ch - top_y - 8) // 7)
                font_sz = 11 if scale >= 3 else 9
                max_chars = 34 if scale >= 3 else 28
                if t_logs:
                    ink = "#7ee787" if is_pc else "#0e1610"
                    prefix = "> " if is_pc else ""
                    for row_i, line_txt in enumerate(t_logs[-7:]):
                        canvas.create_text(
                            10, top_y + row_i * row_step, anchor="nw",
                            text=(prefix + line_txt)[:max_chars], fill=ink,
                            font=("Consolas", font_sz, "bold"), tags=("screen_text",),
                        )
                elif not routed:
                    other = "TI-83" if is_pc else "PC"
                    canvas.create_text(
                        cw // 2, ch // 2, anchor="center",
                        text=f"(#screen routed to {other} only)",
                        fill="#7d8590" if is_pc else "#2d3b2e",
                        font=("Consolas", 9, "bold"), tags=("screen_text",),
                    )

        if is_pc:
            self.pc_img_ref = panel["img_ref"]
        else:
            self.img_ref = panel["img_ref"]

        if t_logs:
            panel["banner_var"].set(f"[#screen -> {target.upper()}] {t_logs[-1][:34]}")
        elif vm.logs and not routed:
            panel["banner_var"].set(f"[#screen muted: {self.screen_route} only]")
        elif vm.logs:
            panel["banner_var"].set(f"[#screen: targeted other display]")
        else:
            panel["banner_var"].set("")

        panel["fps_var"].set(f"FRAMES: {vm.frames}")
        self._draw_which_badge(panel)

    def render_vm_ui(self) -> None:
        tk = self.tk
        vm = self.vm
        if vm is None:
            return

        self.audio.handle_vm_audio(vm)
        has_color = bool(vm.color_mode and vm.display_cfb is not None)
        has_mono_px = any(vm.display_fb)
        scale, cw, ch = self._compute_display_dims(has_color)

        if self.show_pc:
            self._render_single_screen(self.pc_panel, vm, has_color, has_mono_px, scale, cw, ch)
        if self.show_ti:
            self._render_single_screen(self.ti_panel, vm, has_color, has_mono_px, scale, cw, ch)

        # Drain #screen & HAL syscalls
        if self.log_cursor < len(vm.logs) or self.sys_cursor < len(vm.syscalls):
            self.console_txt.configure(state=tk.NORMAL)
            while self.log_cursor < len(vm.logs):
                self.console_txt.insert(tk.END, f"[#screen] {vm.logs[self.log_cursor]}\n", "SCREEN")
                self.log_cursor += 1
            while self.sys_cursor < len(vm.syscalls):
                sc = vm.syscalls[self.sys_cursor]
                self.sys_cursor += 1
                if "#adc" in sc:
                    vm.regs[0] = float(self.adc_value.get())
                elif "#gpio" in sc:
                    vm.regs[0] = float(self.gpio_in.get())
                self.console_txt.insert(tk.END, f"[HAL] {sc}\n", "SYS")
            self.console_txt.see(tk.END)
            self.console_txt.configure(state=tk.DISABLED)

        self.regs_txt.configure(state=tk.NORMAL)
        self.regs_txt.delete("1.0", tk.END)
        if getattr(vm, "is_native", False):
            self.regs_txt.insert(
                "1.0",
                f"CPU Register Variables (XMM12..XMM15 Native x64):\n"
                f"  N = {vm.regs[0]:<12g}  X = {vm.regs[1]:<12g}\n"
                f"  Y = {vm.regs[2]:<12g}  Z = {vm.regs[3]:<12g}\n\n"
                f"Native x64 Silicon Engine (Zero VM):\n"
                f"  Machine Code = {getattr(vm, 'native_code_bytes', 0)} B | Status = {vm.last_err}\n"
                f"  Frames = {vm.frames} | Last DSP = ({vm.last_x}, {vm.last_y}) | Halted = {vm.halted}\n",
            )
        else:
            timers_active = [f"0x{t['target_pc']:04X}" for t in vm.timers if t["active"]]
            self.regs_txt.insert(
                "1.0",
                f"CPU Register Variables:\n"
                f"  N = {vm.regs[0]:<12g}  X = {vm.regs[1]:<12g}\n"
                f"  Y = {vm.regs[2]:<12g}  Z = {vm.regs[3]:<12g}\n\n"
                f"VM Internals (Single-Step / Fallback):\n"
                f"  PC = 0x{vm.pc:04X} | SP = {len(vm.stack)} | CSP = {len(vm.call_stack)} | Status = {vm.last_err}\n"
                f"  Frames = {vm.frames} | Last DSP = ({vm.last_x}, {vm.last_y}) | Halted = {vm.halted}\n"
                f"  Operand Stack : {[round(v, 4) for v in vm.stack[-10:]]}\n"
                f"  Active Timers : {timers_active}\n",
            )
        if vm.prog.arrays:
            self.regs_txt.insert(tk.END, "\nArray Memory Pool:\n")
            for a in vm.prog.arrays:
                preview = ", ".join(f"{v:g}" for v in vm.ary_pool[a.base:a.base + min(a.size, 10)])
                more = " ..." if a.size > 10 else ""
                self.regs_txt.insert(tk.END, f"  {a.name}[{a.dim_x}x{a.dim_y}]: [{preview}{more}]\n")
        self.regs_txt.configure(state=tk.DISABLED)

        # Highlight current PC in Disassembler when paused/stepping
        self.disasm_txt.tag_remove("cur_pc", "1.0", tk.END)
        pc_tag = f"0x{vm.pc:04X}:"
        pos = self.disasm_txt.search(pc_tag, "1.0", stopindex=tk.END)
        if pos:
            self.disasm_txt.tag_add("cur_pc", pos, f"{pos} lineend+1c")
            if not self.running:
                self.disasm_txt.see(pos)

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
            return
        if self.running:
            self.stop_vm()
            self.render_vm_ui()
        else:
            self.running = True
            self._vm_tick()

    def _flush_unbuffered_preview(self) -> bool:
        if self.vm is None or self.vm.frames > 0:
            return False
        if hasattr(self.vm, "sync_unbuffered_fb"):
            self.vm.sync_unbuffered_fb()
        if self.vm.color_mode and self.vm.cfb is not None and self.vm.display_cfb is not None:
            self.vm._np.copyto(self.vm.display_cfb, self.vm.cfb)
            if self.vm.pc_rgb_mode and self.vm.rgb_fb is not None and self.vm.display_rgb_fb is not None:
                self.vm._np.copyto(self.vm.display_rgb_fb, self.vm.rgb_fb)
            return True
        if any(self.vm.fb):
            self.vm.display_fb[:] = self.vm.fb
            return True
        return False

    def _vm_tick(self) -> None:
        if not self.running or self.vm is None:
            return
        res = self.vm.run(40000, yield_on_frame=True)
        auto_flushed = False
        if res in ("OK", "STEP_LIMIT"):
            auto_flushed = self._flush_unbuffered_preview()
        self.render_vm_ui()
        if res == "FRAME":
            dly = 1
            if getattr(self.vm, "wait_remaining_ms", 0) > 0:
                dly = max(1, min(int(self.vm.wait_remaining_ms), 1000))
                self.vm.wait_remaining_ms = 0
            self.tick_job = self.root.after(dly, self._vm_tick)
        elif res == "WAIT":
            dly = max(1, min(int(self.vm.wait_remaining_ms), 1000))
            self.vm.wait_remaining_ms = 0
            self.tick_job = self.root.after(dly, self._vm_tick)
        elif res == "STEP_LIMIT":
            self.tick_job = self.root.after(1, self._vm_tick)
        else:
            self.running = False
            if res == "OK":
                if self.vm.logs and self.vm.frames == 0 and not auto_flushed:
                    self.nb.select(self.tab_console)
                if auto_flushed:
                    self.status_lbl.configure(fg="#3fb950", bg="#09170e")
                    self.status_var.set("Program finished OK (LCD updated — add 'U' after drawing in loops)")
            else:
                self.status_lbl.configure(fg="#ff7b72", bg="#1f0b0e")
                self.status_var.set(f"RUNTIME ERROR: {res} at PC=0x{self.vm.pc:04X}")

    def _reset_screen_preview(self) -> None:
        _, cw, ch = self._compute_display_dims(False)
        for panel in (self.pc_panel, self.ti_panel):
            panel["banner_var"].set("")
            panel["fps_var"].set("FRAMES: 0")
            panel["img_ref"] = None
            c = panel["canvas"]
            c.delete("screen_text")
            c.configure(width=cw, height=ch, bg=panel["canvas_bg"])
            c.itemconfigure(panel["img_id"], image="")
            self._draw_which_badge(panel)
        self.img_ref = None
        self.pc_img_ref = None

    def compile_and_run(self) -> None:
        self._dispose_vm()
        prog = self.verify_now(False)
        if prog is None:
            self.nb.select(self.tab_verify)
            return
        self.prog = prog
        if ucat_silicon.is_native_silicon_supported():
            self.vm = ucat_silicon.NativeSiliconRunner(prog, no_sleep=True)
            self.vm.host.input_prompt_fn = make_tk_input_prompt(self.root)
            self.status_var.set(
                f"NATIVE x64 (0 VM, {self.vm.native_code_bytes} B) | Code: {len(prog.code)} B"
            )
        else:
            self.vm = ucat.UcatVM(prog)
            self.vm.input_prompt_fn = make_tk_input_prompt(self.root)
        self.log_cursor = 0
        self.sys_cursor = 0
        self._reset_screen_preview()
        self.console_txt.configure(state=self.tk.NORMAL)
        self.console_txt.delete("1.0", self.tk.END)
        self.console_txt.insert(self.tk.END, f"[SAFETY] {PRE_RUN_WARNING_MSG}\n", "ERR")
        self.console_txt.configure(state=self.tk.DISABLED)
        self.running = True
        self.set_play_focus(True)
        self._vm_tick()

    def step_vm(self) -> None:
        self.stop_vm()
        if self.vm is None or getattr(self.vm, "is_native", False):
            self._dispose_vm()
            prog = self.verify_now(False)
            if prog is None:
                return
            self.prog = prog
            self.vm = ucat.UcatVM(prog)
            self.vm.input_prompt_fn = make_tk_input_prompt(self.root)
            self.log_cursor = 0
            self.sys_cursor = 0
            self._reset_screen_preview()
        self.vm.run(1, yield_on_frame=False)
        self.nb.select(self.tab_disasm)
        self.render_vm_ui()

    def load_template(self, name: str) -> None:
        self._dispose_vm()
        self.vm = None
        self._reset_screen_preview()
        self.file_path = None
        self.file_badge_var.set(f"{name} (Template)")
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", TEMPLATES[name])
        self._refresh_lines_and_highlight()
        self.verify_now(False)

    def load_file(self, path: str) -> None:
        self._dispose_vm()
        self.vm = None
        self._reset_screen_preview()
        self.file_path = os.path.abspath(path)
        self.file_badge_var.set(os.path.basename(path))
        with open(path, "r", encoding="utf-8") as f:
            txt = f.read()
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", txt)
        self._refresh_lines_and_highlight()
        self.verify_now(False)

    def open_file(self) -> None:
        p = self.filedialog.askopenfilename(filetypes=[("UCAT Source", "*.ucat"), ("All files", "*.*")])
        if p:
            self.load_file(p)

    def save_file(self, save_as: bool = False) -> None:
        p = None if save_as else self.file_path
        if not p:
            p = self.filedialog.asksaveasfilename(defaultextension=".ucat", filetypes=[("UCAT Source", "*.ucat")])
        if p:
            self.file_path = os.path.abspath(p)
            self.file_badge_var.set(os.path.basename(p))
            with open(p, "w", encoding="utf-8") as f:
                f.write(self.editor.get("1.0", "end-1c"))
            self.verify_now(False)

    def export_c_dialog(self) -> None:
        prog = self.verify_now(False)
        if prog is None:
            self.messagebox.showerror("UCAT Studio", "Fix compile errors before exporting C snapshot.")
            return
        base = os.path.splitext(os.path.basename(self.file_path or "ucat_app"))[0]
        out_p = self.filedialog.asksaveasfilename(
            initialfile=f"{base}_precompiled.h", defaultextension=".h",
            filetypes=[("C Header", "*.h")],
        )
        if out_p:
            hdr = export_precompiled_header(prog, prefix=base)
            with open(out_p, "w", encoding="utf-8") as f:
                f.write(hdr)
            self.messagebox.showinfo("UCAT Studio", f"Exported precompiled C snapshot ({len(prog.code)}B bytecode) to:\n{out_p}")

    def show_about(self) -> None:
        self.messagebox.showinfo(
            "About UCAT Studio",
            "UCAT Studio IDE, Verifier & TI-83 CE Simulator\n"
            "Developed by deepdev (bruno)\n\n"
            "• Zero-malloc 2-pass compiler & VM (62 opcodes)\n"
            "• Full TI-83 CE mono (128x64) & PPU color (160x120) support\n"
            "• Static code audit & C precompiled header export\n",
        )

    def _on_key_down(self, ev) -> Optional[str]:
        ks = ev.keysym
        if ks == "F5":
            self.run_with_safety_check()
            return "break"
        if ks == "F6":
            self.toggle_pause()
            return "break"
        if ks == "F7":
            self.verify_now(True)
            return "break"
        if ks == "F10":
            self.step_vm()
            return "break"
        if not self.play_focus or self.vm is None:
            return None
        kid = resolve_tk_key_id(ev, self.tk_keymap)
        if kid is not None:
            self.vm.keys[kid] = True
            self.vm.latched_keys[kid] = True
            self.vm.last_key = kid
            return "break"
        return None

    def _on_key_up(self, ev) -> Optional[str]:
        if not self.play_focus or self.vm is None:
            return None
        kid = resolve_tk_key_id(ev, self.tk_keymap)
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
    parser = argparse.ArgumentParser(description="UCAT Studio — Official IDE, Strict Verifier & Simulator (developed by deepdev)")
    parser.add_argument("file", nargs="?", help="Optional .ucat file to open or verify")
    parser.add_argument("--verify", metavar="FILE", help="Verify .ucat file headlessly with full static audit")
    parser.add_argument("--strict", action="store_true", help="Treat verifier warnings as failures")
    parser.add_argument("--json", action="store_true", help="Emit verification report as JSON")
    parser.add_argument("--asm", action="store_true", help="Print compiled bytecode disassembly")
    parser.add_argument("--export-c", metavar="FILE", help="Export precompiled C header (.h) for TI-83 CE / ESP32")
    parser.add_argument("-o", "--output", help="Output .h path for --export-c")
    parser.add_argument("--smoke-test", action="store_true", help="Verify bundled assets & UI initialization then exit")
    args = parser.parse_args()

    if args.smoke_test:
        import tkinter as tk
        plat_prog = None
        for fname in ("snake_ti83ce.ucat", "doom_ti83ce.ucat", "platformer_v6.ucat", "v7_showcase.ucat"):
            fp = os.path.join(EXAMPLES_DIR, fname)
            with open(fp, "r", encoding="utf-8") as f:
                rep = verify_ucat_program(f.read())
            assert rep.ok and rep.prog is not None, f"{fname} verify failed: {rep.error}"
            if fname == "platformer_v6.ucat":
                plat_prog = rep.prog
            if fname == "v7_showcase.ucat":
                assert rep.stats.get("warnings", 0) == 0, f"v7_showcase warnings: {rep.findings}"
        plat_hdr = export_precompiled_header(plat_prog, prefix="plat_v6")
        assert "init_data" in plat_hdr and "init_count" in plat_hdr
        assert os.path.exists(os.path.join(ASSETS_DIR, "ucat_logo.ico"))
        root = tk.Tk()
        root.withdraw()
        app = UcatStudioApp(root, initial_file=os.path.join(EXAMPLES_DIR, "doom_ti83ce.ucat"))
        app.vm = ucat.UcatVM(app.verify_now(False))
        assert app.vm.run(100000, yield_on_frame=True) == "FRAME"
        app.render_vm_ui()
        assert app.show_pc and app.show_ti
        # Verify #screen renders onto BOTH PC & TI-83 canvases when route is BOTH, and can target 1 at a time
        app.editor.delete("1.0", tk.END)
        app.editor.insert("1.0", "#screen E(SCREEN OK)")
        app.compile_and_run()
        app.stop_vm()
        assert len(app.canvas.find_withtag("screen_text")) == 1
        assert len(app.pc_canvas.find_withtag("screen_text")) == 1
        app.toggle_which_screen()
        assert app.show_which_overlay and len(app.canvas.find_withtag("which_tag")) >= 1 and len(app.pc_canvas.find_withtag("which_tag")) >= 1
        app.toggle_which_screen()
        app.cycle_screen_route()  # BOTH -> TI-83
        assert app.screen_route == "TI-83"
        assert "[#screen -> TI]" in app.screen_banner_var.get()
        app.set_screen_visible("pc", False)  # close PC with X -> TI-83 scales up to 3x
        assert not app.show_pc and app.show_ti and int(app.canvas.cget("width")) == ucat.UCAT_DISP_W * 3
        app.set_screen_visible("pc", True)
        app.cycle_screen_route()  # TI-83 -> PC
        app.cycle_screen_route()  # PC -> BOTH
        app.editor.delete("1.0", tk.END)
        app.editor.insert("1.0", "DSP(X=10 Y=10) UH(X=20 Y=10)")
        app.compile_and_run()
        app.stop_vm()
        assert any(app.vm.display_fb)
        assert not app.canvas.find_withtag("screen_text")
        assert not app.pc_canvas.find_withtag("screen_text")
        # Verify v4 Corrector suggestions (#screen -> screenti83 / screenpc), Autofix, Update button & target routing
        _h, items = suggest_corrector_items("#screen")
        lbls = [it[0] for it in items]
        assert "screenti83" in lbls and "screenpc" in lbls, lbls
        fix = compute_autofix("#screen(HI)", ucat.UcatError("UCAT_ERR_SYNTAX", 1, 8, "Expected 'E'"))
        assert fix is not None and "#screen E(HI)" in fix[1], fix
        assert app.btn_update.cget("text") == "Update"
        app.editor.delete("1.0", tk.END)
        app.editor.insert("1.0", '#screenti83 E(TI ONLY)\n#screenpc E(PC ONLY)\n#color(cyan)\n#rect(4,4,10,10)\n#w(4, 20, "HI")\n#sfx(1)\nU')
        app.compile_and_run()
        app.stop_vm()
        if ucat_silicon.is_native_silicon_supported():
            assert getattr(app.vm, "is_native", False)
        assert app._visible_logs_for(app.vm, "ti") == ["TI ONLY"]
        assert app._visible_logs_for(app.vm, "pc") == ["PC ONLY"]
        assert app.vm.pc_rgb_mode and len(app.vm.audio_events) >= 0
        assert app.btn_silicon.cget("text") == "Silicon .EXE"
        pe_chk = ucat_silicon.compile_to_silicon("N = V(7) W V(5)\n#screen E(N)\n#halt\n", target="x64-exe")
        assert pe_chk.output_bytes[:2] == b"MZ" and len(pe_chk.native_bytes) > 64
        v6_src = '#DATA(t) X=V(3) Y=V(1) { 10, 20, 30 }\n@add2(a, b)\nN = a W b\n@end\nJ(add2(t[1], V(5)))\n#screen E(N)\n#halt\n'
        assert verify_ucat_program(v6_src).ok
        fix_uwc = compute_autofix(
            "UWC(500) J(hb)" + chr(10) + "@hb" + chr(10) + "@end",
            ucat.UcatError("UCAT_ERR_SYNTAX", 1, 10, "Expected 'E'"),
        )
        assert fix_uwc is not None and "UWC(500) E J(hb)" in fix_uwc[1], fix_uwc
        # Verify non-blocking UWC timer template + v7_showcase execution in Studio UI
        app.load_template("ESP32 Hardware & UWC Timer")
        t0 = time.perf_counter()
        app.compile_and_run()
        app.stop_vm()
        assert (time.perf_counter() - t0) < 0.8
        assert "HARDWARE TEST RUNNING" in app._visible_logs_for(app.vm, "pc")
        app.load_file(os.path.join(EXAMPLES_DIR, "v7_showcase.ucat"))
        app.compile_and_run()
        app.stop_vm()
        v7_logs = chr(10).join(app._visible_logs_for(app.vm, "pc"))
        assert "BOOT: UCAT v7 SILICON" in v7_logs, v7_logs
        # Verify Pre-Run Safety Notice, Snake speed UCW(125) timing, Cat Meow, Settings Theme Switch, Command Search & Code Helper
        assert PRE_RUN_WARNING_MSG in app.console_txt.get("1.0", tk.END)
        assert len(app.audio.build_meow()) > 1000
        app.on_cat_touch()
        assert app.meow_count == 1 and "Meow" in app.meow_lbl.cget("text")
        app.apply_theme("TI-83 Classic Light")
        assert app.current_theme == "TI-83 Classic Light" and app.editor.cget("bg") == STUDIO_THEMES["TI-83 Classic Light"]["ed_bg"]
        app.apply_theme("Matrix Terminal")
        app.apply_theme("Obsidian Dark")
        did_s, res_s = search_command_catalog("scren")
        assert res_s and (did_s is not None or "#screen" in str(res_s[0]["name"]).lower())
        assert "Logs" in str(res_s[0]["expected_output"])
        app.cmd_search_var.set("uwc")
        app.render_cmd_search(focus_tab=True)
        assert "Until Wait Clock" in app.docs_txt.get("1.0", tk.END)
        h_lbl = suggest_code_help("J(gam_ovr)", "@game_over\nN=V(1)\n@end\n")
        assert h_lbl["did_you_mean"] == "game_over", h_lbl
        h_hab = suggest_code_help("while", "")
        assert "RUL" in str(h_hab["did_you_mean"]), h_hab
        fix_lbl = compute_autofix("J(gam_ovr)\n@game_over\n@end", ucat.UcatError("UCAT_ERR_UNDEFINED_LABEL", 1, 3, "Undefined"))
        assert fix_lbl is not None and "game_over" in fix_lbl[1], fix_lbl
        app.load_file(os.path.join(EXAMPLES_DIR, "snake_ti83ce.ucat"))
        snk_p = app.verify_now(False)
        assert snk_p is not None and len(snk_p.code) == 1079
        app.compile_and_run()
        app.stop_vm()
        if getattr(app.vm, "is_native", False):
            # Advance frame 2 so UCW(125) runs after initial U flush and sets wait_remaining_ms >= 100
            r2 = app.vm.run(40000, yield_on_frame=True)
            assert r2 == "FRAME" and app.vm.wait_remaining_ms >= 100, (r2, app.vm.wait_remaining_ms)
        root.update_idletasks()
        app.on_close()
        return 0

    if args.verify:
        with open(args.verify, "r", encoding="utf-8") as f:
            src = f.read()
        rep = verify_ucat_program(src)
        failed = (not rep.ok) or (args.strict and rep.stats.get("warnings", 0) > 0)
        if args.json:
            print(json.dumps(rep.to_dict(), indent=2))
        else:
            if not rep.ok and rep.error is not None:
                e = rep.error
                print(f"FAIL {args.verify}:{e.line}:{e.col} [{e.code}] {e.message}", file=sys.stderr)
            else:
                st = rep.stats
                print(
                    f"PASS {args.verify} | bytecode={st['code_bytes']}/{st['max_code_bytes']}B | "
                    f"labels={st['labels']} | pool={st['array_pool_used']}/{st['max_array_pool']} | "
                    f"warnings={st['warnings']}"
                )
                for fnd in rep.findings:
                    print(f"  [{fnd.level}] L{fnd.line}:{fnd.col} {fnd.code}: {fnd.message}")
                if args.asm and rep.prog is not None:
                    print(ucat.disassemble_ucat(rep.prog))
        return 1 if failed else 0

    if args.export_c:
        with open(args.export_c, "r", encoding="utf-8") as f:
            src = f.read()
        rep = verify_ucat_program(src)
        if not rep.ok or rep.prog is None:
            e = rep.error
            print(f"FAIL {args.export_c}:{e.line}:{e.col} [{e.code}] {e.message}", file=sys.stderr)
            return 1
        prefix = os.path.splitext(os.path.basename(args.export_c))[0]
        hdr = export_precompiled_header(rep.prog, prefix=prefix)
        if args.output:
            with open(args.output, "w", encoding="utf-8") as out:
                out.write(hdr)
            print(f"Exported {args.output} ({len(rep.prog.code)}B bytecode)")
        else:
            print(hdr)
        return 0

    import tkinter as tk
    root = tk.Tk()
    UcatStudioApp(root, initial_file=args.file)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
