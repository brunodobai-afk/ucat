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
import json
import os
import re
import subprocess
import sys
import time
from typing import Dict, List, Optional, Tuple

import ucat_tester as ucat

ROOT_DIR = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.dirname(os.path.abspath(sys.executable)) if getattr(sys, "frozen", False) else ROOT_DIR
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

QUICK_REF_TEXT = """UCAT LANGUAGE COMPLETE REFERENCE (v3) — developed by deepdev
========================================================================

1. REGISTERS, ARRAYS & ALIASES
  N, X, Y, Z               4 fast CPU-register scalar variables (stored in registers)
  V(12.5) / -V(4) / 10     Numeric literals (32-bit float; small ints pack to 1 byte)
  #ARY(name) X=V(w) Y=V(h) Allocate static 1D/2D array (access name[i] or name[x, y])
  #De(alias, expr)         Compile-time macro alias (0 bytes runtime RAM)
  CRA                      Clear All: resets N,X,Y,Z = 0 & clears graphics buffers
  CR(name) / CR(J_name)    Wipe function block from bytecode RAM (OP_CLEARED + OP_NOP)
  _comment text_           Comment between underscores (ignored everywhere)

2. MATH & OPERATORS (Precedence: *,/,Mo  >  +,-  >  E,Ne,St,Bt  >  An  >  Or)
  W / A / M / R / Mo       Add (+) / Subtract (-) / Multiply (*) / Divide (/) / Modulo (%)
  R(x) / Sq(x)             Square root (negative domain guarded at runtime)
  Si(x) Co(x) Ta(x)        Sine, Cosine, Tangent (radians)
  Fl(x) Ab(x) -x           Floor, Absolute value, Unary negation

3. LOGIC & CONTROL FLOW
  E / Ne / St / Bt         Equal (==) / Not Equal (!=) / Smaller (<) / Bigger (>)
  An / Or                  Logical AND / Logical OR
  (cond) If( ... )         Conditional block (or E(...) / If J(lbl) / E J(lbl))
  @name ... @end           Subroutine block (J(name) emits OP_CALL and returns via @end)
  @label                   Jump label (J(label) emits OP_JMP)
  (( ... ))                Main infinite loop scope

4. TIMING, KEYS & HARDWARE INTERRUPTS
  UCW(ms)                  Sleep ms (services timers & IRQs in <=10ms slices)
  UWC(ms) E J(name)        Schedule non-blocking timed jump or call
  IUC(Key)                 1 if pressed: Up, Down, Left, Right, Enter, Space, Esc,
                           Back, Clear, 2nd, Alpha, Mode, Del, F1..F4, A..Z, 0..9
  #IUCAT0 / #IUCAT1        Hardware interrupt handlers (#IUCAT0 J(fn) or inline @end)
  O(#cmd)                  Hardware C/HAL bridge (#wlan #gpio #i2c #spi #uart #adc #pwm #ble #mus)

5. OUTPUT & COLOR PPU (128x64 Monochrome & 160x120 / HD Color)
  #screen E(text or var)   Print text, register, array element, or alias expression
  DSP(X= Y=)               Draw pixel (omitting RHS after '=' reuses register X/Y)
  UH(X= [Y=]) / UV(X= Y=)  Horizontal / vertical line from last point
  U                        Display Until (flush framebuffer frame & yield)
  Cf(c) Cl(c)              Clear 256-color buffer / set active draw color index
  Bg(pa, mode, tint)       Sky parallax fill or red/gold LUT screen tint
  Rc(map, zb, px,py,pa,tk) Textured Doom visplanes + DDA walls + depth buffer zb[]
  Sp(id, wx, wy, shade)    Z-buffered 3D sprite projection
  Bl(id, sx, sy, opt)      2D HUD/weapon blit (id=-1 draws right-aligned red digits)
"""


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
    has_loop = False
    called_or_jumped_pcs = set()
    cleared_pcs = []  # (pc, lid)
    jumps_after_pc: List[Tuple[int, int]] = []  # (inst_pc, target_pc)
    op_count = 0

    TWO_BYTE_OPS = {ucat.OP_PUSH_I8, ucat.OP_ARY_LOAD, ucat.OP_ARY_STORE, ucat.OP_ARY_LOAD2D,
                    ucat.OP_ARY_STORE2D, ucat.OP_CR_BLOCK, ucat.OP_PRINT_VAR, ucat.OP_KEY}
    THREE_BYTE_OPS = {ucat.OP_PRINT_STR, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_JMP,
                      ucat.OP_JZ, ucat.OP_CALL, ucat.OP_RAYCAST}

    while pc < n:
        op = code[pc]
        op_count += 1
        if op == ucat.OP_DISPLAY_UNTIL:
            has_display_flush = True
        elif op in (ucat.OP_DSP, ucat.OP_UH, ucat.OP_UV):
            has_draw_cmd = True
        elif op in (ucat.OP_CLR_COLOR, ucat.OP_SET_COLOR, ucat.OP_BG, ucat.OP_RAYCAST, ucat.OP_SPRITE3D, ucat.OP_BLIT2D):
            has_color_ppu = True
            has_draw_cmd = True
        elif op == ucat.OP_PUSH_F32:
            pc += 5
            continue
        elif op == ucat.OP_SYSCALL:
            pc += 4
            continue
        elif op in TWO_BYTE_OPS:
            if op == ucat.OP_CR_BLOCK and pc + 1 < n:
                cleared_pcs.append((pc, code[pc + 1]))
            pc += 2
            continue
        elif op in THREE_BYTE_OPS:
            if op in (ucat.OP_JMP, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_CALL) and pc + 2 < n:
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

    if len(prog.string_bytes) > 1024:
        findings.append(
            VerificationFinding(
                "WARN", 1, 1, "TI_DOOM_STR_LIMIT",
                f"String table is {len(prog.string_bytes)}B (>1024B TI-83 CE Doom build cap).",
            )
        )
    if prog.array_pool_used > 1024:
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
        f"typedef struct {prefix}_ary_snap {{ uint16_t base, size, dim_x, dim_y; }} {prefix}_ary_snap_t;",
    ])
    if prog.arrays:
        lines.append(f"static const {prefix}_ary_snap_t k_{prefix}_arys[{len(prog.arrays)}] = {{")
        for a in prog.arrays:
            lines.append(f"    {{ {a.base}U, {a.size}U, {a.dim_x}U, {a.dim_y}U }},")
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
    if prog.arrays:
        lines.extend([
            "    uint8_t i;",
            f"    for (i = 0U; i < {len(prog.arrays)}U; i++) {{",
            f"        prog->arrays[i].base  = k_{prefix}_arys[i].base;",
            f"        prog->arrays[i].size  = k_{prefix}_arys[i].size;",
            f"        prog->arrays[i].dim_x = k_{prefix}_arys[i].dim_x;",
            f"        prog->arrays[i].dim_y = k_{prefix}_arys[i].dim_y;",
            "    }",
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

    SYNTAX_KW = (
        r"\b(?:CRA|CR|DSP|UH|UV|UCW|UWC|IUC|Mo|Si|Co|Ta|Sq|Fl|Ab|Ne|St|Bt|An|Or|If|"
        r"Cf|Cl|Bg|Rc|Sp|Bl|V|W|A|M|R|E|U|J|O)\b"
    )

    def __init__(self, root, initial_file: Optional[str] = None):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox

        self.tk = tk
        self.ttk = ttk
        self.filedialog = filedialog
        self.messagebox = messagebox
        self.root = root

        self.root.title("UCAT Studio — Compiler, Verifier & TI-83 CE Simulator | developed by deepdev")
        self.root.geometry("1340x840")
        self.root.minsize(1100, 700)
        self.root.configure(bg="#0d1117")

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
        style.configure("TNotebook", background="#0d1117", borderwidth=0)
        style.configure("TNotebook.Tab", background="#161b22", foreground="#8b949e", padding=[10, 5], font=("Segoe UI", 9, "bold"))
        style.map("TNotebook.Tab", background=[("selected", "#21262d")], foreground=[("selected", "#f0f6fc")])
        style.configure("Green.Horizontal.TProgressbar", troughcolor="#161b22", background="#3fb950", bordercolor="#30363d")
        style.configure("Amber.Horizontal.TProgressbar", troughcolor="#161b22", background="#d29922", bordercolor="#30363d")
        style.configure("Red.Horizontal.TProgressbar", troughcolor="#161b22", background="#f85149", bordercolor="#30363d")

    def _build_menu(self) -> None:
        tk = self.tk
        mb = tk.Menu(self.root, bg="#161b22", fg="#c9d1d9")

        m_file = tk.Menu(mb, tearoff=0, bg="#161b22", fg="#c9d1d9")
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

        m_ex = tk.Menu(mb, tearoff=0, bg="#161b22", fg="#c9d1d9")
        snake_p = os.path.join(EXAMPLES_DIR, "snake_ti83ce.ucat")
        doom_p = os.path.join(EXAMPLES_DIR, "doom_ti83ce.ucat")
        if os.path.exists(snake_p):
            m_ex.add_command(label="TI-83 CE Snake (128x64)", command=lambda: self.load_file(snake_p))
        if os.path.exists(doom_p):
            m_ex.add_command(label="TI-83 CE DOOM E1M1 (256-Color PPU)", command=lambda: self.load_file(doom_p))
        m_ex.add_separator()
        m_ex.add_command(label="Launch Standalone 1080p PC Doom", command=self.launch_pc_doom)
        mb.add_cascade(label="Examples", menu=m_ex)

        m_run = tk.Menu(mb, tearoff=0, bg="#161b22", fg="#c9d1d9")
        m_run.add_command(label="Verify Code        (F7)", command=lambda: self.verify_now(True))
        m_run.add_command(label="Compile & Run      (F5)", command=self.compile_and_run)
        m_run.add_command(label="Pause / Resume     (F6)", command=self.toggle_pause)
        m_run.add_command(label="Step 1 Instruction (F10)", command=self.step_vm)
        mb.add_cascade(label="Run", menu=m_run)

        m_help = tk.Menu(mb, tearoff=0, bg="#161b22", fg="#c9d1d9")
        m_help.add_command(label="Open Language Quick Reference", command=lambda: self.nb.select(self.tab_docs))
        m_help.add_command(label="About UCAT Studio (deepdev)", command=self.show_about)
        mb.add_cascade(label="Help", menu=m_help)

        self.root.config(menu=mb)

    def _build_header(self) -> None:
        tk = self.tk
        hdr = tk.Frame(self.root, bg="#161b22", padx=12, pady=7)
        hdr.pack(fill=tk.X)

        if self._logo_photo is not None:
            tk.Label(hdr, image=self._logo_photo, bg="#161b22").pack(side=tk.LEFT, padx=(0, 10))

        title_col = tk.Frame(hdr, bg="#161b22")
        title_col.pack(side=tk.LEFT)
        tk.Label(
            title_col, text="UCAT STUDIO", fg="#58a6ff", bg="#161b22",
            font=("Consolas", 14, "bold"),
        ).pack(anchor="w")
        tk.Label(
            title_col, text="IDE, Strict Verifier, Disassembler & TI-83 CE Simulator",
            fg="#8b949e", bg="#161b22", font=("Segoe UI", 9),
        ).pack(anchor="w")

        self.brand_lbl = tk.Label(
            hdr, text="  developed by deepdev  ", fg="#0d1117", bg="#38bdf8",
            font=("Consolas", 9, "bold"), padx=6, pady=3,
        )
        self.brand_lbl.pack(side=tk.RIGHT, padx=(8, 0))

        self.file_badge_var = tk.StringVar(value="Untitled.ucat")
        tk.Label(
            hdr, textvariable=self.file_badge_var, fg="#f0f6fc", bg="#21262d",
            font=("Consolas", 9), padx=10, pady=4,
        ).pack(side=tk.RIGHT, padx=6)

    def _build_workspace(self) -> None:
        tk = self.tk
        ttk = self.ttk

        paned = tk.PanedWindow(self.root, orient=tk.HORIZONTAL, bg="#0d1117", sashwidth=6, relief=tk.FLAT)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(4, 8))

        left = tk.Frame(paned, bg="#161b22")
        right = tk.Frame(paned, bg="#161b22")
        paned.add(left, minsize=560)
        paned.add(right, minsize=560)

        # ---- Left Toolbar & Code Editor ----
        tb = tk.Frame(left, bg="#21262d", padx=6, pady=5)
        tb.pack(fill=tk.X)

        buttons = [
            ("Open", self.open_file, "#30363d", "#f0f6fc"),
            ("Save", self.save_file, "#30363d", "#f0f6fc"),
            ("Verify (F7)", lambda: self.verify_now(True), "#1f6feb", "#ffffff"),
            ("Run (F5)", self.compile_and_run, "#238636", "#ffffff"),
            ("Pause (F6)", self.toggle_pause, "#9e6a03", "#ffffff"),
            ("Step (F10)", self.step_vm, "#30363d", "#79c0ff"),
            ("Export .h", self.export_c_dialog, "#6e40c9", "#ffffff"),
        ]
        for lbl, cmd, bg, fg in buttons:
            tk.Button(
                tb, text=lbl, command=cmd, bg=bg, fg=fg, relief=tk.FLAT,
                padx=8, pady=3, font=("Segoe UI", 9, "bold"), takefocus=0,
            ).pack(side=tk.LEFT, padx=2)

        self.cursor_var = tk.StringVar(value="Ln 1, Col 1")
        tk.Label(tb, textvariable=self.cursor_var, bg="#21262d", fg="#8b949e", font=("Consolas", 9)).pack(side=tk.RIGHT, padx=6)

        ed_wrap = tk.Frame(left, bg="#0d1117")
        ed_wrap.pack(fill=tk.BOTH, expand=True)

        self.line_nums = tk.Text(
            ed_wrap, width=5, padx=6, pady=6, takefocus=0, border=0,
            bg="#161b22", fg="#6e7681", state=tk.DISABLED, font=("Consolas", 11),
        )
        self.line_nums.pack(side=tk.LEFT, fill=tk.Y)

        self.editor = tk.Text(
            ed_wrap, wrap=tk.NONE, undo=True, border=0, padx=8, pady=6,
            bg="#0d1117", fg="#e6edf3", insertbackground="#58a6ff",
            selectbackground="#264f78", font=("Consolas", 11),
        )
        sc_y = tk.Scrollbar(ed_wrap, orient=tk.VERTICAL, command=lambda *a: (self.editor.yview(*a), self.line_nums.yview(*a)))
        sc_x = tk.Scrollbar(left, orient=tk.HORIZONTAL, command=self.editor.xview)
        self.editor.configure(
            yscrollcommand=lambda *a: (sc_y.set(*a), self.line_nums.yview_moveto(a[0])),
            xscrollcommand=sc_x.set,
        )
        sc_y.pack(side=tk.RIGHT, fill=tk.Y)
        self.editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        sc_x.pack(fill=tk.X)

        # Syntax highlight tags
        self.editor.tag_configure("syn_comment", foreground="#6e7681")
        self.editor.tag_configure("syn_string", foreground="#a5d6ff")
        self.editor.tag_configure("syn_dir", foreground="#d2a8ff", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_label", foreground="#f2cc60", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_kw", foreground="#ff7b72", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_reg", foreground="#79c0ff", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_num", foreground="#7ee787")
        self.editor.tag_configure("syn_loop", foreground="#ffa657", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("syn_sys", foreground="#f778ba", font=("Consolas", 11, "bold"))
        self.editor.tag_configure("err_line", background="#491d22")

        self.status_var = tk.StringVar(value="Ready")
        self.status_lbl = tk.Label(
            left, textvariable=self.status_var, anchor="w", padx=10, pady=6,
            bg="#161b22", fg="#3fb950", font=("Consolas", 10, "bold"),
        )
        self.status_lbl.pack(fill=tk.X)

        # ---- Right Pane: Virtual Calculator LCD + Keypad + Notebook ----
        bezel = tk.Frame(right, bg="#090c10", bd=3, relief=tk.RIDGE, padx=10, pady=8)
        bezel.pack(fill=tk.X, padx=6, pady=(4, 2))

        lcd_top = tk.Frame(bezel, bg="#090c10")
        lcd_top.pack(fill=tk.X)
        self.lcd_title_var = tk.StringVar(value="UCAT VIRTUAL LCD (128x64 MONO)")
        tk.Label(lcd_top, textvariable=self.lcd_title_var, bg="#090c10", fg="#8b949e", font=("Consolas", 9, "bold")).pack(side=tk.LEFT)
        self.fps_var = tk.StringVar(value="FRAMES: 0")
        tk.Label(lcd_top, textvariable=self.fps_var, bg="#090c10", fg="#3fb950", font=("Consolas", 9, "bold")).pack(side=tk.RIGHT)

        self.SCALE = 3
        self.LCD_BG = "#c7d6b5"
        self.canvas = tk.Canvas(
            bezel, width=ucat.UCAT_DISP_W * self.SCALE, height=ucat.UCAT_DISP_H * self.SCALE,
            bg=self.LCD_BG, highlightthickness=2, highlightbackground="#30363d",
        )
        self.canvas.pack(pady=4)
        self.canvas_img_id = self.canvas.create_image(0, 0, anchor=tk.NW)
        self.img_ref = None

        self.mode_var = tk.StringVar(value="Editor Focus (Press F5 or click LCD to send keys)")
        tk.Label(bezel, textvariable=self.mode_var, bg="#090c10", fg="#58a6ff", font=("Segoe UI", 9)).pack(anchor="w")

        # Keypad & Hardware Interrupt Strip
        kpad = tk.Frame(right, bg="#21262d", padx=6, pady=5)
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

        dpad = tk.Frame(kpad, bg="#21262d")
        dpad.pack(side=tk.LEFT, padx=(2, 10))
        for txt, r_i, c_i, kid in [
            ("▲", 0, 1, ucat.KEYS["up"]),
            ("◀", 1, 0, ucat.KEYS["left"]),
            ("▼", 1, 1, ucat.KEYS["down"]),
            ("▶", 1, 2, ucat.KEYS["right"]),
        ]:
            b = tk.Button(dpad, text=txt, width=3, bg="#30363d", fg="#ffffff", relief=tk.FLAT, takefocus=0)
            b.grid(row=r_i, column=c_i, padx=1, pady=1)
            bind_btn(b, kid)

        fn = tk.Frame(kpad, bg="#21262d")
        fn.pack(side=tk.LEFT, padx=4)
        for col_i, (lbl, kid, col_bg) in enumerate([
            ("2nd", ucat.KEYS["2nd"], "#1f6feb"),
            ("Enter", ucat.KEYS["enter"], "#238636"),
            ("Space", ucat.KEYS["space"], "#30363d"),
            ("Clear", ucat.KEYS["clear"], "#da3633"),
        ]):
            b = tk.Button(fn, text=lbl, width=6, bg=col_bg, fg="#ffffff", relief=tk.FLAT, takefocus=0)
            b.grid(row=0, column=col_i, padx=2, pady=2)
            bind_btn(b, kid)

        tk.Button(
            fn, text="IRQ0 (#IUCAT0)", bg="#6e40c9", fg="#ffffff", relief=tk.FLAT, takefocus=0,
            command=lambda: self.vm and self.vm.trigger_irq(0),
        ).grid(row=1, column=0, columnspan=2, padx=2, pady=2, sticky="ew")
        tk.Button(
            fn, text="IRQ1 (#IUCAT1)", bg="#6e40c9", fg="#ffffff", relief=tk.FLAT, takefocus=0,
            command=lambda: self.vm and self.vm.trigger_irq(1),
        ).grid(row=1, column=2, columnspan=2, padx=2, pady=2, sticky="ew")

        tk.Button(
            kpad, text="Launch\n1080p Doom", bg="#da3633", fg="#ffffff", relief=tk.FLAT,
            font=("Consolas", 8, "bold"), takefocus=0, command=self.launch_pc_doom,
        ).pack(side=tk.RIGHT, padx=4)

        # ---- Inspector Notebook Tabs ----
        self.nb = ttk.Notebook(right)
        self.nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

        self.tab_verify = tk.Frame(self.nb, bg="#0d1117")
        self.tab_console = tk.Frame(self.nb, bg="#0d1117")
        self.tab_regs = tk.Frame(self.nb, bg="#0d1117")
        self.tab_disasm = tk.Frame(self.nb, bg="#0d1117")
        self.tab_docs = tk.Frame(self.nb, bg="#0d1117")

        self.nb.add(self.tab_verify, text="Verifier & Audit")
        self.nb.add(self.tab_console, text="#screen & HAL")
        self.nb.add(self.tab_regs, text="Registers & VM")
        self.nb.add(self.tab_disasm, text="Disassembler")
        self.nb.add(self.tab_docs, text="UCAT Docs")

        # Tab 1: Verifier Meters & Report
        meters = tk.Frame(self.tab_verify, bg="#161b22", padx=8, pady=6)
        meters.pack(fill=tk.X, padx=4, pady=4)
        self.code_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_CODE_SIZE, style="Green.Horizontal.TProgressbar")
        self.pool_bar = ttk.Progressbar(meters, maximum=ucat.UCAT_MAX_ARRAY_POOL, style="Green.Horizontal.TProgressbar")
        self.code_lbl = tk.StringVar(value="Code: 0 / 8192 B")
        self.pool_lbl = tk.StringVar(value="Pool: 0 / 2048 floats")
        tk.Label(meters, textvariable=self.code_lbl, bg="#161b22", fg="#c9d1d9", font=("Consolas", 9)).grid(row=0, column=0, sticky="w")
        self.code_bar.grid(row=0, column=1, sticky="ew", padx=8)
        tk.Label(meters, textvariable=self.pool_lbl, bg="#161b22", fg="#c9d1d9", font=("Consolas", 9)).grid(row=1, column=0, sticky="w", pady=(4, 0))
        self.pool_bar.grid(row=1, column=1, sticky="ew", padx=8, pady=(4, 0))
        meters.columnconfigure(1, weight=1)

        self.verify_txt = tk.Text(self.tab_verify, bg="#0d1117", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.verify_txt.pack(fill=tk.BOTH, expand=True)
        self.verify_txt.tag_configure("PASS", foreground="#3fb950", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("ERROR", foreground="#ff7b72", font=("Consolas", 10, "bold"))
        self.verify_txt.tag_configure("WARN", foreground="#d29922")
        self.verify_txt.tag_configure("INFO", foreground="#79c0ff")

        # Tab 2: Console & Simulated HAL Controls
        hal_bar = tk.Frame(self.tab_console, bg="#161b22", padx=8, pady=4)
        hal_bar.pack(fill=tk.X)
        tk.Label(hal_bar, text="Mock ADC (#adc):", bg="#161b22", fg="#8b949e", font=("Consolas", 9)).pack(side=tk.LEFT)
        tk.Scale(
            hal_bar, from_=0, to=4095, orient=tk.HORIZONTAL, variable=self.adc_value,
            bg="#161b22", fg="#7ee787", highlightthickness=0, length=120,
        ).pack(side=tk.LEFT, padx=(4, 12))
        tk.Checkbutton(
            hal_bar, text="Mock GPIO IN=1 (#gpio)", variable=self.gpio_in,
            bg="#161b22", fg="#d2a8ff", selectcolor="#0d1117", font=("Consolas", 9),
        ).pack(side=tk.LEFT)

        self.console_txt = tk.Text(self.tab_console, bg="#0d1117", fg="#e6edf3", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.console_txt.pack(fill=tk.BOTH, expand=True)
        self.console_txt.tag_configure("SCREEN", foreground="#7ee787")
        self.console_txt.tag_configure("SYS", foreground="#d2a8ff")
        self.console_txt.tag_configure("ERR", foreground="#ff7b72")

        # Tab 3: Registers & Debugger
        self.regs_txt = tk.Text(self.tab_regs, bg="#0d1117", fg="#79c0ff", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.regs_txt.pack(fill=tk.BOTH, expand=True)

        # Tab 4: Disassembler
        self.disasm_txt = tk.Text(self.tab_disasm, bg="#0d1117", fg="#c9d1d9", font=("Consolas", 10), state=tk.DISABLED, border=0, padx=8, pady=6)
        self.disasm_txt.pack(fill=tk.BOTH, expand=True)
        self.disasm_txt.tag_configure("cur_pc", background="#1f3b5c", foreground="#ffffff")

        # Tab 5: Reference Docs
        self.docs_txt = tk.Text(self.tab_docs, bg="#0d1117", fg="#c9d1d9", font=("Consolas", 10), border=0, padx=8, pady=6)
        self.docs_txt.insert("1.0", QUICK_REF_TEXT)
        self.docs_txt.configure(state=tk.DISABLED)
        self.docs_txt.pack(fill=tk.BOTH, expand=True)

        # Lookup LUT for monochrome LCD rendering
        self.PPM_MONO_HDR = f"P6\n{ucat.UCAT_DISP_W} {ucat.UCAT_DISP_H}\n255\n".encode("ascii")
        bg_rgb = bytes((199, 214, 181))
        fg_rgb = bytes((24, 36, 22))
        self.MONO_LUT = []
        for bv in range(256):
            row = bytearray()
            for bit in range(8):
                row.extend(fg_rgb if ((bv >> bit) & 1) else bg_rgb)
            self.MONO_LUT.append(bytes(row))

    def _bind_events(self) -> None:
        self.canvas.bind("<Button-1>", lambda _e: self.set_play_focus(True))
        self.editor.bind("<Button-1>", lambda _e: self.set_play_focus(False))
        self.editor.bind("<KeyRelease>", self._on_editor_change)
        self.editor.bind("<ButtonRelease-1>", lambda _e: self._update_cursor_pos())
        self.root.bind("<Control-o>", lambda _e: (self.open_file(), "break")[1])
        self.root.bind("<Control-s>", lambda _e: (self.save_file(), "break")[1])

        self.tk_keymap = {
            "Up": ucat.KEYS["up"], "Down": ucat.KEYS["down"],
            "Left": ucat.KEYS["left"], "Right": ucat.KEYS["right"],
            "Return": ucat.KEYS["enter"], "space": ucat.KEYS["space"],
            "Escape": ucat.KEYS["esc"], "BackSpace": ucat.KEYS["clear"],
            "Delete": ucat.KEYS["del"],
            "F1": ucat.KEYS["f1"], "F2": ucat.KEYS["f2"],
            "F3": ucat.KEYS["f3"], "F4": ucat.KEYS["f4"],
            "Shift_L": ucat.KEYS["2nd"], "Control_L": ucat.KEYS["2nd"],
        }
        self.root.bind_all("<KeyPress>", self._on_key_down)
        self.root.bind_all("<KeyRelease>", self._on_key_up)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

    def set_play_focus(self, active: bool) -> None:
        self.play_focus = bool(active)
        if self.play_focus:
            self.canvas.focus_set()
            self.canvas.configure(highlightbackground="#58a6ff")
            self.mode_var.set("LCD Keys ACTIVE (Arrows/WASD/Enter/Space/2nd | Click code editor to type)")
        else:
            self.canvas.configure(highlightbackground="#30363d")
            self.mode_var.set("Editor Focus (Press F5 or click LCD to play)")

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
            ("syn_dir", r"#(?:ARY|De|screen|IUCAT0|IUCAT1)\b"),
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
        if self.check_job is not None:
            self.root.after_cancel(self.check_job)
        self.check_job = self.root.after(260, lambda: self.verify_now(False))

    def verify_now(self, focus_tab: bool = True) -> Optional[ucat.UcatProgram]:
        tk = self.tk
        self.editor.tag_remove("err_line", "1.0", tk.END)
        src = self.editor.get("1.0", "end-1c")
        rep = verify_ucat_program(src)
        self.last_report = rep

        self.verify_txt.configure(state=tk.NORMAL)
        self.verify_txt.delete("1.0", tk.END)

        if not rep.ok and rep.error is not None:
            e = rep.error
            self.status_lbl.configure(fg="#ff7b72", bg="#34191e")
            self.status_var.set(f"FAIL [Line {e.line}, Col {e.col}] {e.code}: {e.message}")
            self.editor.tag_add("err_line", f"{e.line}.0", f"{e.line}.end+1c")
            self.verify_txt.insert(tk.END, f"FAIL  [{e.code}]\n", "ERROR")
            self.verify_txt.insert(tk.END, f"Location : Line {e.line}, Column {e.col}\n")
            self.verify_txt.insert(tk.END, f"Details  : {e.message}\n")
            self.code_bar["value"] = 0
            self.pool_bar["value"] = 0
            self.code_lbl.set("Code: ERR / 8192 B")
            self.pool_lbl.set("Pool: ERR / 2048")
            self.verify_txt.configure(state=tk.DISABLED)
            if focus_tab:
                self.nb.select(self.tab_verify)
                self.editor.mark_set("insert", f"{e.line}.{max(0, e.col - 1)}")
                self.editor.see("insert")
            return None

        prog = rep.prog
        st = rep.stats
        wcount = int(st.get("warnings", 0))
        if wcount > 0:
            self.status_lbl.configure(fg="#d29922", bg="#2c2414")
            self.status_var.set(
                f"PASS ({wcount} warning{'s' if wcount != 1 else ''}) | "
                f"{st['code_bytes']}/{st['max_code_bytes']} B | Labels: {st['labels']} | Pool: {st['array_pool_used']}"
            )
        else:
            self.status_lbl.configure(fg="#3fb950", bg="#13291b")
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

    def render_vm_ui(self) -> None:
        tk = self.tk
        vm = self.vm
        if vm is None:
            return

        if vm.color_mode and vm.display_cfb is not None:
            self.lcd_title_var.set("UCAT COLOR PPU (160x120 PLAYPAL -> 480x360)")
            rgb_arr = vm._pack.PLAYPAL_RGB[vm.display_cfb]
            if Image is not None and ImageTk is not None:
                im = Image.fromarray(rgb_arr).resize((480, 360), Image.Resampling.NEAREST)
                ph = ImageTk.PhotoImage(im)
                self.img_ref = ph
            else:
                ppm = f"P6\n{ucat.UCAT_DISP_CW} {ucat.UCAT_DISP_CH}\n255\n".encode("ascii") + rgb_arr.tobytes()
                raw = tk.PhotoImage(data=ppm)
                ph = raw.zoom(3)
                self.img_ref = (raw, ph)
            self.canvas.configure(width=480, height=360, bg="#080a0c")
            self.canvas.itemconfigure(self.canvas_img_id, image=ph)
        else:
            self.lcd_title_var.set("UCAT VIRTUAL LCD (128x64 MONO)")
            w, h = ucat.UCAT_DISP_W * self.SCALE, ucat.UCAT_DISP_H * self.SCALE
            self.canvas.configure(width=w, height=h, bg=self.LCD_BG)
            rgb = bytearray(self.PPM_MONO_HDR)
            for bv in vm.display_fb:
                rgb.extend(self.MONO_LUT[bv])
            raw = tk.PhotoImage(data=bytes(rgb))
            ph = raw.zoom(self.SCALE)
            self.img_ref = (raw, ph)
            self.canvas.itemconfigure(self.canvas_img_id, image=ph)

        self.fps_var.set(f"FRAMES: {vm.frames}")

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
        timers_active = [f"0x{t['target_pc']:04X}" for t in vm.timers if t["active"]]
        self.regs_txt.insert(
            "1.0",
            f"CPU Register Variables:\n"
            f"  N = {vm.regs[0]:<12g}  X = {vm.regs[1]:<12g}\n"
            f"  Y = {vm.regs[2]:<12g}  Z = {vm.regs[3]:<12g}\n\n"
            f"VM Internals:\n"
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

    def _vm_tick(self) -> None:
        if not self.running or self.vm is None:
            return
        res = self.vm.run(40000, yield_on_frame=True)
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
            if res != "OK":
                self.status_lbl.configure(fg="#ff7b72", bg="#34191e")
                self.status_var.set(f"RUNTIME ERROR: {res} at PC=0x{self.vm.pc:04X}")

    def compile_and_run(self) -> None:
        self.stop_vm()
        prog = self.verify_now(False)
        if prog is None:
            self.nb.select(self.tab_verify)
            return
        self.prog = prog
        self.vm = ucat.UcatVM(prog)
        self.log_cursor = 0
        self.sys_cursor = 0
        self.console_txt.configure(state=self.tk.NORMAL)
        self.console_txt.delete("1.0", self.tk.END)
        self.console_txt.configure(state=self.tk.DISABLED)
        self.running = True
        self.set_play_focus(True)
        self._vm_tick()

    def step_vm(self) -> None:
        self.stop_vm()
        if self.vm is None:
            prog = self.verify_now(False)
            if prog is None:
                return
            self.prog = prog
            self.vm = ucat.UcatVM(prog)
            self.log_cursor = 0
            self.sys_cursor = 0
        self.vm.run(1, yield_on_frame=False)
        self.nb.select(self.tab_disasm)
        self.render_vm_ui()

    def load_template(self, name: str) -> None:
        self.stop_vm()
        self.vm = None
        self.file_path = None
        self.file_badge_var.set(f"{name} (Template)")
        self.editor.delete("1.0", self.tk.END)
        self.editor.insert("1.0", TEMPLATES[name])
        self._refresh_lines_and_highlight()
        self.verify_now(False)

    def load_file(self, path: str) -> None:
        self.stop_vm()
        self.vm = None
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

    def launch_pc_doom(self) -> None:
        if getattr(sys, "frozen", False):
            subprocess.Popen([sys.executable, "--doom-pc"], cwd=APP_DIR)
            return
        doom_py = os.path.join(ROOT_DIR, "doom_pc.py")
        if os.path.exists(doom_py):
            subprocess.Popen([sys.executable, doom_py, "--verbose"], cwd=ROOT_DIR)
        else:
            self.messagebox.showinfo("UCAT Studio", "doom_pc.py was not found next to ucat_studio.py.")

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
        kid = self.tk_keymap.get(ks)
        if kid is None and len(ks) == 1 and ks.isalnum():
            kid = ord(ks.upper())
        if kid is not None:
            self.vm.keys[kid] = True
            self.vm.latched_keys[kid] = True
            return "break"
        return None

    def _on_key_up(self, ev) -> Optional[str]:
        if not self.play_focus or self.vm is None:
            return None
        ks = ev.keysym
        kid = self.tk_keymap.get(ks)
        if kid is None and len(ks) == 1 and ks.isalnum():
            kid = ord(ks.upper())
        if kid is not None:
            self.vm.keys[kid] = False
            return "break"
        return None

    def on_close(self) -> None:
        self.stop_vm()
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
    parser.add_argument("--doom-pc", action="store_true", help="Launch bundled 1080p PC Doom runtime")
    parser.add_argument("--smoke-test", action="store_true", help="Verify bundled assets & UI initialization then exit")
    args = parser.parse_args()

    if args.doom_pc:
        import doom_pc
        sys.argv = ["doom_pc.py", "--verbose"]
        return doom_pc.main()

    if args.smoke_test:
        import tkinter as tk
        import doom_pc
        for fname in ("snake_ti83ce.ucat", "doom_ti83ce.ucat"):
            fp = os.path.join(EXAMPLES_DIR, fname)
            with open(fp, "r", encoding="utf-8") as f:
                rep = verify_ucat_program(f.read())
            assert rep.ok and rep.prog is not None
        assert os.path.exists(os.path.join(ASSETS_DIR, "ucat_logo.ico"))
        assert os.path.exists(os.path.join(ASSETS_DIR, "doom_hd.npz"))
        assert os.path.exists(os.path.join(ASSETS_DIR, "freedoom", "musics", "d_e1m1.mid"))
        _ = doom_pc.TRACK_FILES
        root = tk.Tk()
        root.withdraw()
        app = UcatStudioApp(root, initial_file=os.path.join(EXAMPLES_DIR, "doom_ti83ce.ucat"))
        app.vm = ucat.UcatVM(app.verify_now(False))
        assert app.vm.run(100000, yield_on_frame=True) == "FRAME"
        app.render_vm_ui()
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
