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

STUDIO_VERSION = "v1.5.0"
GITHUB_RELEASES_API = "https://api.github.com/repos/brunodobai-afk/ucat/releases/latest"
GITHUB_RELEASES_WEB = "https://github.com/brunodobai-afk/ucat/releases"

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
    "Click", "RClick", "Any", "2nd", "Alpha", "Mode",
    "W", "A", "S", "D", "E", "F", "N", "F1", "F2", "F3", "F4", "F5", "F6", "F7", "F8", "F9", "F10", "F11", "F12",
]


def suggest_corrector_items(line_before_cursor: str) -> Tuple[str, List[Tuple[str, str, int, int, str]]]:
    """
    Analyze text immediately before the cursor and return:
      (hint_banner, [(pill_label, replacement_text, replace_len, cursor_back, tooltip), ...])
    """
    m_iuc = re.search(r"IUC\(\s*([A-Za-z0-9_]*)$", line_before_cursor)
    if m_iuc:
        frag = m_iuc.group(1).lower()
        picks = [k for k in ALL_KEY_NAMES if k.lower().startswith(frag)] or ALL_KEY_NAMES
        items = [(k, f"{k})", len(m_iuc.group(1)), 0, f"Insert key IUC({k})") for k in picks[:10]]
        return "Keyboard / Mouse Key (IUC):", items

    m_col = re.search(r"#color\(\s*([A-Za-z]*)$", line_before_cursor)
    if m_col:
        frag = m_col.group(1).lower()
        names = [c for c in sorted(ucat.COLOR_PRESETS) if c.startswith(frag)] or sorted(ucat.COLOR_PRESETS)
        items = [(c, f"{c})", len(m_col.group(1)), 0, f"RGB {ucat.COLOR_PRESETS[c]}") for c in names[:10]]
        return "Named Color (#color):", items

    m_sys = re.search(r"O\(#([A-Za-z0-9_]*)$", line_before_cursor)
    if m_sys:
        frag = m_sys.group(1).lower()
        cmds = [c for c in ("gpio", "adc", "pwm", "mus", "wlan", "i2c", "spi", "uart", "ble") if c.startswith(frag)]
        items = [(f"#{c}", f"{c})", len(m_sys.group(1)), 0, f"Hardware syscall O(#{c})") for c in cmds]
        return "Hardware Bridge O(#cmd):", items

    m_hash = re.search(r"(#[A-Za-z0-9_]*)$", line_before_cursor)
    if m_hash:
        typed = m_hash.group(1)
        low = typed.lower()
        if low.startswith("#scr"):
            items = [
                ("screenti83", "#screenti83 E()", len(typed), 1, "Output to TI-83 CE Screen only"),
                ("screenpc", "#screenpc E()", len(typed), 1, "Output to PC Screen only"),
                ("#screen E()", "#screen E()", len(typed), 1, "Output to BOTH screens"),
                ("#screen #w()", "#w()", len(typed), 1, "Draw 5x7 text directly on LCD"),
            ]
            return "Choose target screen (#screen -> screenti83 or screenpc):", items
        matched = [
            it for it in ALL_DIRECTIVE_SUGGESTIONS
            if it[0].lower().startswith(low.lstrip("#")) or it[1].lower().startswith(low)
        ]
        if not matched:
            matched = ALL_DIRECTIVE_SUGGESTIONS
        items = [(lbl, ins, len(typed), back, desc) for lbl, ins, back, desc in matched[:9]]
        return "Directives (#):", items

    return (
        "Tip: Type #screen for screenti83/screenpc, #w for bitmap text, #color/#rgb, #sfx, IUC(Any)",
        [
            ("screenti83", "#screenti83 E()", 0, 1, "Print on TI-83 screen"),
            ("screenpc", "#screenpc E()", 0, 1, "Print on PC screen"),
            ('#w("")', '#w("")', 0, 2, "Write text onto pixel canvas"),
            ("#color(cyan)", "#color(cyan)", 0, 0, "Set RGB color"),
            ("#sfx(1)", "#sfx(1)", 0, 1, "Play arcade SFX"),
        ],
    )


def compute_autofix(src: str, err: Optional[ucat.UcatError]) -> Optional[Tuple[str, str]]:
    """Suggest a concrete 1-click full-source repair when a syntax/compile error occurs."""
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

    # Check common typos on the offending line
    fixed_ln = ln
    # 0. `UWC(ms) J(...)` missing `E` or `F`
    m_uwc = re.sub(r"\bUWC\(([^()]*)\)\s+(?=J\()", r"UWC(\1) E ", fixed_ln)
    if m_uwc != fixed_ln:
        return ("Insert 'E' in UWC(ms) E J(label)", chr(10).join(lines[:idx] + [m_uwc] + lines[idx + 1:]))
    # 1. `#screen(...)` / `#screenti83(...)` / `#screenpc(...)` missing `E`
    m_scr = re.sub(r"(?<!\w)#(screen|screenti83|screenpc)\s*\(", r"#\1 E(", fixed_ln)
    if m_scr != fixed_ln:
        return ("Insert missing 'E' in #screen E(...)", "\n".join(lines[:idx] + [m_scr] + lines[idx + 1:]))

    # 2. Python-style `# comment` line -> `_comment_`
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

    # 3. Unknown key typo inside IUC(...)
    m_ik = re.search(r"IUC\(\s*([A-Za-z0-9_]+)\s*\)", fixed_ln)
    if m_ik and "Unknown key" in err.message:
        close = difflib.get_close_matches(m_ik.group(1), ALL_KEY_NAMES, n=1, cutoff=0.45)
        if close:
            rep_k = fixed_ln[:m_ik.start(1)] + close[0] + fixed_ln[m_ik.end(1):]
            return (f"Fix key typo -> IUC({close[0]})", "\n".join(lines[:idx] + [rep_k] + lines[idx + 1:]))

    # 4. Lowercase built-in command keywords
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
        style = self.ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure("TNotebook", background="#040608", borderwidth=0)
        style.configure("TNotebook.Tab", background="#080b10", foreground="#7d8590", padding=[10, 5], font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#0f151e")], foreground=[("selected", "#f0f6fc")])
        style.configure("Green.Horizontal.TProgressbar", troughcolor="#080b10", background="#2ea043", bordercolor="#161e29")
        style.configure("Amber.Horizontal.TProgressbar", troughcolor="#080b10", background="#d29922", bordercolor="#161e29")
        style.configure("Red.Horizontal.TProgressbar", troughcolor="#080b10", background="#da3633", bordercolor="#161e29")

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
        m_run.add_command(label="Compile & Run      (F5)", command=self.compile_and_run)
        m_run.add_command(label="Pause / Resume     (F6)", command=self.toggle_pause)
        m_run.add_command(label="Step 1 Instruction (F10)", command=self.step_vm)
        m_run.add_separator()
        m_run.add_command(
            label="Silicon Compiler (.EXE / No VM)",
            command=lambda: open_silicon_dialog(self.root, lambda: self.editor.get("1.0", "end-1c"), self.filedialog),
        )
        mb.add_cascade(label="Run", menu=m_run)

        m_help = tk.Menu(mb, tearoff=0, bg="#080b10", fg="#c9d1d9", activebackground="#141b26", activeforeground="#ffffff")
        m_help.add_command(label="Open Language Quick Reference", command=lambda: self.nb.select(self.tab_docs))
        m_help.add_command(label="About UCAT Studio (deepdev)", command=self.show_about)
        mb.add_cascade(label="Help", menu=m_help)

        self.root.config(menu=mb)

    def _build_header(self) -> None:
        tk = self.tk
        hdr = tk.Frame(self.root, bg="#070a0f", padx=12, pady=7)
        hdr.pack(fill=tk.X)

        if self._logo_photo is not None:
            tk.Label(hdr, image=self._logo_photo, bg="#070a0f").pack(side=tk.LEFT, padx=(0, 10))

        title_col = tk.Frame(hdr, bg="#070a0f")
        title_col.pack(side=tk.LEFT)
        tk.Label(
            title_col, text="UCAT STUDIO", fg="#58a6ff", bg="#070a0f",
            font=("Consolas", 14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_col, text="IDE, Strict Verifier, Disassembler & TI-83 Premium CE Emulator",
            fg="#7d8590", bg="#070a0f", font=("Segoe UI", 9),
        ).pack(anchor="w")

        self.brand_lbl = tk.Label(
            hdr, text="  developed by deepdev  ", fg="#040608", bg="#38bdf8",
            font=("Consolas", 9, "bold"), padx=6, pady=3,
        )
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
        tk.Label(
            hdr, textvariable=self.file_badge_var, fg="#e6edf3", bg="#0e131b",
            font=("Consolas", 9), padx=10, pady=4,
        ).pack(side=tk.RIGHT, padx=6)

    def _build_workspace(self) -> None:
        tk = self.tk
        ttk = self.ttk

        paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg="#040608", sashwidth=6, relief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        left = tk.Frame(paned, bg="#080b10")
        right = tk.Frame(paned, bg="#080b10")
        paned.add(left, minsize=520)
        paned.add(right, minsize=610)

        # ---- Left Toolbar & Code Editor ----
        tb = tk.Frame(left, bg="#0b1017", padx=6, pady=5)
        tb.pack(fill=tk.X)

        buttons = [
            ("Open", self.open_file, "#141b26", "#e6edf3"),
            ("Save", self.save_file, "#141b26", "#e6edf3"),
            ("Verify (F7)", lambda: self.verify_now(True), "#12386b", "#ffffff"),
            ("Run (F5)", self.compile_and_run, "#164e27", "#ffffff"),
            ("Pause (F6)", self.toggle_pause, "#4d3308", "#ffffff"),
            ("Step (F10)", self.step_vm, "#141b26", "#79c0ff"),
            ("Export .h", self.export_c_dialog, "#3b2069", "#ffffff"),
        ]
        for lbl, cmd, bg, fg in buttons:
            tk.Button(
                tb, text=lbl, command=cmd, bg=bg, fg=fg, relief=tk.FLAT,
                activebackground="#1e293b", activeforeground="#ffffff",
                padx=8, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
            ).pack(side=tk.LEFT, padx=2)
        self.btn_silicon = tk.Button(
            tb, text="Silicon .EXE",
            command=lambda: open_silicon_dialog(self.root, lambda: self.editor.get("1.0", "end-1c"), self.filedialog),
            bg="#9a3412", fg="#ffffff", relief=tk.FLAT,
            activebackground="#c2410c", activeforeground="#ffffff",
            padx=8, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
        )
        self.btn_silicon.pack(side=tk.LEFT, padx=2)

        self.cursor_var = tk.StringVar(value="Ln 1, Col 1")
        tk.Label(tb, textvariable=self.cursor_var, bg="#0b1017", fg="#7d8590", font=("Consolas", 9)).pack(side=tk.RIGHT, padx=6)

        ed_wrap = tk.Frame(left, bg="#040608")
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
        sc_y = tk.Scrollbar(ed_wrap, orient=tk.VERTICAL, bg="#080b10", troughcolor="#040608", command=lambda *a: (self.editor.yview(*a), self.line_nums.yview(*a)))
        sc_x = tk.Scrollbar(left, orient=tk.HORIZONTAL, bg="#080b10", troughcolor="#040608", command=self.editor.xview)
        self.editor.configure(
            yscrollcommand=lambda *a: (sc_y.set(*a), self.line_nums.yview_moveto(a[0])),
            xscrollcommand=sc_x.set,
        )
        sc_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc_x.pack(fill=tk.X)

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

        # Live Corrector & Autocomplete Bar (#screen -> screenti83 / screenpc + quick fixes)
        self.corrector_bar = tk.Frame(left, bg="#0b1017", padx=6, pady=4)
        self.corrector_bar.pack(fill=tk.X)
        tk.Label(
            self.corrector_bar, text="Corrector", bg="#3b2069", fg="#f0f6fc",
            font=("Consolas", 8, "bold"), padx=5, pady=1,
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_hint_var = tk.StringVar(value="Type #screen -> screenti83 or screenpc")
        tk.Label(
            self.corrector_bar, textvariable=self.corrector_hint_var,
            bg="#0b1017", fg="#79c0ff", font=("Segoe UI", 8),
        ).pack(side=tk.LEFT, padx=(0, 6))
        self.corrector_pills = tk.Frame(self.corrector_bar, bg="#0b1017")
        self.corrector_pills.pack(side=tk.LEFT, fill=tk.X, expand=True)
        self.autofix_payload: Optional[Tuple[str, str]] = None
        self.btn_autofix = tk.Button(
            self.corrector_bar, text="Auto-Fix", command=self.apply_autofix,
            bg="#631b21", fg="#ffffff", relief=tk.FLAT, padx=7, pady=1,
            font=("Consolas", 8, "bold"), takefocus=0,
        )

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(
            left, textvariable=self.status_var, anchor="w", padx=10, pady=6,
            bg="#080b10", fg="#3fb950", font=("Consolas", 10, "bold"),
        )
        self.status_lbl.pack(fill=tk.X)

        # ---- Right Pane: Output Control Bar + Dual PC / TI-83 Screens + Keypad + Notebook ----
        out_bar = tk.Frame(right, bg="#0b1017", padx=6, pady=4)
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

        self.screens_row = tk.Frame(right, bg="#080b10")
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
        tk.Label(right, textvariable=self.mode_var, bg="#080b10", fg="#58a6ff", font=("Segoe UI", 9)).pack(anchor="w", padx=8)

        self._sync_screen_layout(render=False)

        # Keypad & Hardware Interrupt Strip
        kpad = tk.Frame(right, bg="#0b1017", padx=6, pady=5)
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
            font=("Consolas", 10, "bold"), padx=16, pady=10, takefocus=0, command=self.compile_and_run,
        ).pack(side=tk.RIGHT, padx=4)

        # ---- Inspector Notebook Tabs ----
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

        self.tab_verify = tk.Frame(self.nb, bg="#040608")
        self.tab_console = tk.Frame(self.nb, bg="#040608")
        self.tab_regs = tk.Frame(self.nb, bg="#040608")
        self.tab_disasm = tk.Frame(self.nb, bg="#040608")
        self.tab_docs = tk.Frame(self.nb, bg="#040608")

        self.nb.add(self.tab_verify, text="Verifier & Audit")
        self.nb.add(self.tab_console, text="#screen & HAL")
        self.nb.add(self.tab_regs, text="Registers & Silicon")
        self.nb.add(self.tab_disasm, text="Disassembler")
        self.nb.add(self.tab_docs, text="UCAT Docs")

        # Tab 1: Verifier Meters & Report
        meters = tk.Frame(self.tab_verify, bg="#080b10", padx=8, pady=6)
        meters.pack(fill=tk.X, padx=4, pady=4)
        self.code_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_CODE_SIZE, style="Green.Horizontal.TProgressbar")
        self.pool_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_ARRAY_POOL, style="Green.Horizontal.TProgressbar")
        self.code_lbl = tk.StringVar(value=f"Code: 0 / {ucat.UCAT_MAX_CODE_SIZE} B")
        self.pool_lbl = tk.StringVar(value=f"Pool: 0 / {ucat.UCAT_MAX_ARRAY_POOL} floats")
        tk.Label(meters, textvariable=self.code_lbl, bg="#080b10", fg="#c9d1d9", font=("Consolas", 9)).grid(row=0, column=0, sticky="w")
        self.code_bar.grid(row=0, column=1, sticky="ew", padx=8)
        tk.Label(meters, textvariable=self.pool_lbl, bg="#080b10", fg="#c9d1d9", font=("Consolas", 9)).grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.pool_bar.grid(row=1, column=1, sticky="ew", padx=8, pady=(4, 0))
        meters.columnconfigure(1, weight=1)

        self.verify_txt = tk.Text(self.tab_verify, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.verify_txt.pack(fill=tk.BOTH, expand=True)
        self.verify_txt.tag_configure("PASS", foreground="#3fb950", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("ERROR", foreground="#ff7b72", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("WARN", foreground="#d29922")
        self.verify_txt.tag_configure("INFO", foreground="#79c0ff")

        # Tab 2: Console & Simulated HAL Controls
        hal_bar = tk.Frame(self.tab_console, bg="#080b10", padx=8, pady=4)
        hal_bar.pack(fill=tk.X)
        tk.Label(hal_bar, text="Mock ADC (#adc):", bg="#080b10", fg="#7d8590", font=("Consolas", 9)).pack(side=tk.LEFT)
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

        # Tab 5: Reference Docs
        self.docs_txt = tk.Text(self.tab_docs, bg="#040608", fg="#c9d1d9", font=("Consolas", 10), border=0, padx=8, pady=6)
        self.docs_txt.insert("1.0", QUICK_REF_TEXT)
        self.docs_txt.configure(state=tk.DISABLED)
        self.docs_txt.pack(fill=tk.BOTH, expand=True)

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
        if re.search(r"(?:#[A-Za-z0-9_]*|IUC\(\s*[A-Za-z0-9_]*|#color\(\s*[A-Za-z]*|O\(#[A-Za-z0-9_]*)$", line_before):
            self._accept_first_suggestion()
            return "break"
        return None

    def _update_corrector(self) -> None:
        tk = self.tk
        line_before = self.editor.get("insert linestart", "insert")
        hint, items = suggest_corrector_items(line_before)
        self.corrector_hint_var.set(hint)
        self.corrector_first_item = items[0] if items else None
        for child in self.corrector_pills.winfo_children():
            child.destroy()
        for lbl, rep, rlen, back, _desc in items[:6]:
            is_target = lbl in ("screenti83", "screenpc")
            tk.Button(
                self.corrector_pills, text=lbl,
                bg="#12386b" if is_target else "#141b26",
                fg="#7ee787" if is_target else "#c9d1d9",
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
            self.tick_job = self.root.after(1, self._vm_tick)
        elif res == "WAIT":
            dly = max(1, min(self.vm.wait_remaining_ms, 200))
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
            self.compile_and_run()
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
