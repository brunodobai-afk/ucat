#!/usr/bin/env python3
"""
ucat_silicon.py — Direct-to-Silicon Ahead-of-Time (AOT) Compiler for UCAT.
developed by deepdev

Translates validated UCAT programs straight into bare silicon WITHOUT a bytecode
interpreter / VM loop at runtime:

  1. x64-exe  : Direct UCAT -> native AMD64/x86-64 machine code + standalone
                Windows PE32+ executable (.exe) using hardware SSE2 registers
                (XMM12=N, XMM13=X, XMM14=Y, XMM15=Z), x87 silicon trig
                (FSIN/FCOS/FPTAN), RDTSC PRNG, and Win32 GDI/Audio imports
                (zero external compiler, zero Python runtime, zero VM).
  2. x64-jit  : Direct UCAT -> live native x86-64 machine code executed directly
                on host CPU silicon via VirtualAlloc (PAGE_EXECUTE_READWRITE).
  3. x64-asm  : Annotated native x86-64 machine-code hex + silicon disassembly.
  4. ez80     : Direct UCAT -> bare-metal TI-83 Premium CE Zilog eZ80 ADL
                24-bit assembly (.asm), zero bytecode VM.
  5. c-aot    : Direct UCAT -> zero-VM static C99 source (.c) with CPU-register
                globals, direct goto/call flow, and optional Doom PPU support.

Usage:
    python ucat_silicon.py build game.ucat -o game.exe
    python ucat_silicon.py run prog.ucat
    python ucat_silicon.py asm prog.ucat --target ez80 -o prog.asm
    python ucat_silicon.py asm prog.ucat --target c-aot -o prog_native.c
    python ucat_silicon.py --self-test
"""

from __future__ import annotations

import argparse
import ctypes
import math
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

import ucat_tester as ucat

# ---------------------------------------------------------------------------
# x86-64 Register Constants
# ---------------------------------------------------------------------------

RAX, RCX, RDX, RBX, RSP, RBP, RSI, RDI = 0, 1, 2, 3, 4, 5, 6, 7
R8, R9, R10, R11, R12, R13, R14, R15 = 8, 9, 10, 11, 12, 13, 14, 15

XMM0, XMM1, XMM2, XMM3, XMM4, XMM5, XMM6, XMM7 = range(8)
XMM8, XMM9, XMM10, XMM11, XMM12, XMM13, XMM14, XMM15 = range(8, 16)

# UCAT architectural global variables permanently pinned to non-volatile CPU registers:
UCAT_XMM_REGS = (XMM12, XMM13, XMM14, XMM15)  # N, X, Y, Z

# ---------------------------------------------------------------------------
# Color & Keyboard Tables for Native Win32 Silicon Runtime
# ---------------------------------------------------------------------------

COLOR_ORDER: Tuple[str, ...] = tuple(ucat.COLOR_PRESETS.keys())


def build_vk_table() -> bytes:
    """Build 256-byte LUT mapping UCAT key IDs to Windows Virtual-Key codes."""
    tbl = bytearray(256)
    k = ucat.KEYS
    # Core directions & keys
    tbl[k["up"]] = 0x26       # VK_UP
    tbl[k["down"]] = 0x28     # VK_DOWN
    tbl[k["left"]] = 0x25     # VK_LEFT
    tbl[k["right"]] = 0x27    # VK_RIGHT
    tbl[k["enter"]] = 0x0D    # VK_RETURN
    tbl[k["space"]] = 0x20    # VK_SPACE
    tbl[k["esc"]] = 0x1B      # VK_ESCAPE
    tbl[k["back"]] = 0x08     # VK_BACK
    tbl[k["clear"]] = ord("C")
    tbl[k["2nd"]] = 0x10      # VK_SHIFT
    tbl[k["alpha"]] = ord("X")
    tbl[k["mode"]] = ord("M")
    tbl[k["del"]] = 0x2E      # VK_DELETE
    tbl[k["f1"]] = 0x70
    tbl[k["f2"]] = 0x71
    tbl[k["f3"]] = 0x72
    tbl[k["f4"]] = 0x73
    tbl[k["shift"]] = 0x10
    tbl[k["ctrl"]] = 0x11
    tbl[k["alt"]] = 0x12
    tbl[k["tab"]] = 0x09
    tbl[k["caps"]] = 0x14
    tbl[k["f5"]] = 0x74
    tbl[k["f6"]] = 0x75
    tbl[k["f7"]] = 0x76
    tbl[k["f8"]] = 0x77
    tbl[k["f9"]] = 0x78
    tbl[k["f10"]] = 0x79
    tbl[k["f11"]] = 0x7A
    tbl[k["f12"]] = 0x7B
    tbl[k["ins"]] = 0x2D
    tbl[k["home"]] = 0x24
    tbl[k["end"]] = 0x23
    tbl[k["pgup"]] = 0x21
    tbl[k["pgdn"]] = 0x22
    tbl[k["click"]] = 0x01    # VK_LBUTTON
    tbl[k["rclick"]] = 0x02   # VK_RBUTTON
    for ch in range(ord("0"), ord("9") + 1):
        tbl[ch] = ch
    for ch in range(ord("A"), ord("Z") + 1):
        tbl[ch] = ch
        if ch + 32 < 128:
            tbl[ch + 32] = ch
    return bytes(tbl)


def build_font_5x7_bytes() -> bytes:
    """Pack UCAT 64-char 5x7 font table into 320 bytes."""
    buf = bytearray()
    for cols in ucat.FONT_5X7[:64]:
        for c in cols[:5]:
            buf.append(int(c) & 0x7F)
    while len(buf) < 64 * 5:
        buf.append(0)
    return bytes(buf[:320])


def build_color_bgra_lut() -> bytes:
    """Pack 256-entry BGRA palette (0..19 presets + rainbow/doom fallback)."""
    lut = bytearray(256 * 4)
    for idx in range(256):
        if idx < len(COLOR_ORDER):
            r, g, b = ucat.COLOR_PRESETS[COLOR_ORDER[idx]]
        elif hasattr(ucat, "_playpal_rgb"):
            r, g, b = ucat._playpal_rgb(idx)
        else:
            r, g, b = (idx * 73) & 255, (idx * 151) & 255, (idx * 211) & 255
        struct.pack_into("<I", lut, idx * 4, (0xFF << 24) | (r << 16) | (g << 8) | b)
    return bytes(lut)


# ---------------------------------------------------------------------------
# Symbolic x86-64 Machine-Code Assembler
# ---------------------------------------------------------------------------

class X64Asm:
    """Clean symbolic AMD64/x86-64 assembler with label & RIP-relative patching."""

    def __init__(self) -> None:
        self.buf = bytearray()
        self.labels: Dict[str, int] = {}
        self.rel32_fixups: List[Tuple[int, str]] = []
        # Annotated (offset, length, text) records for silicon inspection
        self.notes: List[Tuple[int, int, str]] = []

    @property
    def pos(self) -> int:
        return len(self.buf)

    def emit(self, raw: bytes) -> None:
        self.buf.extend(raw)

    def u8(self, v: int) -> None:
        self.buf.append(v & 0xFF)

    def u32(self, v: int) -> None:
        self.buf.extend(struct.pack("<I", v & 0xFFFFFFFF))

    def i32(self, v: int) -> None:
        self.buf.extend(struct.pack("<i", int(v)))

    def f32(self, v: float) -> None:
        self.buf.extend(struct.pack("<f", float(v)))

    def u64(self, v: int) -> None:
        self.buf.extend(struct.pack("<Q", v & 0xFFFFFFFFFFFFFFFF))

    def label(self, name: str) -> None:
        self.labels[name] = self.pos

    def align(self, boundary: int, fill: int = 0xCC) -> None:
        rem = self.pos % boundary
        if rem:
            self.buf.extend(bytes([fill]) * (boundary - rem))

    def note(self, start_pos: int, text: str) -> None:
        self.notes.append((start_pos, self.pos - start_pos, text))

    @staticmethod
    def _rex(w: int, r: int, x: int, b: int, force: bool = False) -> Optional[int]:
        v = 0x40 | ((w & 1) << 3) | (((r >> 3) & 1) << 2) | (((x >> 3) & 1) << 1) | ((b >> 3) & 1)
        if v != 0x40 or force:
            return v
        return None

    def _emit_rex(self, w: int, r: int, x: int, b: int, force: bool = False) -> None:
        rx = self._rex(w, r, x, b, force=force)
        if rx is not None:
            self.u8(rx)

    def _modrm_reg_reg(self, reg: int, rm: int) -> None:
        self.u8(0xC0 | ((reg & 7) << 3) | (rm & 7))

    def _modrm_mem(self, reg: int, base: int, disp: int = 0) -> None:
        r3 = reg & 7
        b3 = base & 7
        if disp == 0 and b3 != 5:
            self.u8((0 << 6) | (r3 << 3) | b3)
            if b3 == 4:
                self.u8(0x24)
        elif -128 <= disp <= 127:
            self.u8((1 << 6) | (r3 << 3) | b3)
            if b3 == 4:
                self.u8(0x24)
            self.u8(disp & 0xFF)
        else:
            self.u8((2 << 6) | (r3 << 3) | b3)
            if b3 == 4:
                self.u8(0x24)
            self.i32(disp)

    def _modrm_sib_index(self, reg: int, base: int, index: int, scale: int = 4, disp: int = 0) -> None:
        ss = {1: 0, 2: 1, 4: 2, 8: 3}[scale]
        r3 = reg & 7
        b3 = base & 7
        i3 = index & 7
        assert index != RSP, "RSP cannot be scaled index"
        sib = (ss << 6) | (i3 << 3) | b3
        if disp == 0 and b3 != 5:
            self.u8((0 << 6) | (r3 << 3) | 4)
            self.u8(sib)
        elif -128 <= disp <= 127:
            self.u8((1 << 6) | (r3 << 3) | 4)
            self.u8(sib)
            self.u8(disp & 0xFF)
        else:
            self.u8((2 << 6) | (r3 << 3) | 4)
            self.u8(sib)
            self.i32(disp)

    # ---- Basic stack / flow / moves ----

    def nop(self) -> None:
        self.u8(0x90)

    def ret(self) -> None:
        self.u8(0xC3)

    def push_r64(self, r: int) -> None:
        if r >= 8:
            self.u8(0x41)
        self.u8(0x50 + (r & 7))

    def pop_r64(self, r: int) -> None:
        if r >= 8:
            self.u8(0x41)
        self.u8(0x58 + (r & 7))

    def mov_r64_r64(self, dst: int, src: int) -> None:
        self._emit_rex(1, src, 0, dst)
        self.u8(0x89)
        self._modrm_reg_reg(src, dst)

    def mov_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x89)
        self._modrm_reg_reg(src, dst)

    def mov_r32_i32(self, dst: int, imm: int) -> None:
        if imm == 0:
            self.xor_r32_r32(dst, dst)
            return
        if dst >= 8:
            self.u8(0x41)
        self.u8(0xB8 + (dst & 7))
        self.u32(imm & 0xFFFFFFFF)

    def mov_r64_i64(self, dst: int, imm: int) -> None:
        if 0 <= imm <= 0xFFFFFFFF:
            self.mov_r32_i32(dst, imm)
            return
        self._emit_rex(1, 0, 0, dst)
        self.u8(0xB8 + (dst & 7))
        self.u64(imm)

    def mov_r64_mem(self, dst: int, base: int, disp: int = 0) -> None:
        self._emit_rex(1, dst, 0, base)
        self.u8(0x8B)
        self._modrm_mem(dst, base, disp)

    def mov_mem_r64(self, base: int, disp: int, src: int) -> None:
        self._emit_rex(1, src, 0, base)
        self.u8(0x89)
        self._modrm_mem(src, base, disp)

    def mov_r32_mem(self, dst: int, base: int, disp: int = 0) -> None:
        self._emit_rex(0, dst, 0, base)
        self.u8(0x8B)
        self._modrm_mem(dst, base, disp)

    def mov_mem_r32(self, base: int, disp: int, src: int) -> None:
        self._emit_rex(0, src, 0, base)
        self.u8(0x89)
        self._modrm_mem(src, base, disp)

    def mov_mem32_i32(self, base: int, disp: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, base)
        self.u8(0xC7)
        self._modrm_mem(0, base, disp)
        self.i32(imm)

    def mov_mem64_i32(self, base: int, disp: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, base)
        self.u8(0xC7)
        self._modrm_mem(0, base, disp)
        self.i32(imm)

    def mov_r32_idx4(self, dst: int, base: int, idx: int, disp: int = 0) -> None:
        self._emit_rex(0, dst, idx, base)
        self.u8(0x8B)
        self._modrm_sib_index(dst, base, idx, 4, disp)

    def mov_idx4_r32(self, base: int, idx: int, disp: int, src: int) -> None:
        self._emit_rex(0, src, idx, base)
        self.u8(0x89)
        self._modrm_sib_index(src, base, idx, 4, disp)

    def movzx_r32_mem8_idx1(self, dst: int, base: int, idx: int, disp: int = 0) -> None:
        self._emit_rex(0, dst, idx, base)
        self.emit(b"\x0F\xB6")
        self._modrm_sib_index(dst, base, idx, 1, disp)

    def movzx_r32_mem8(self, dst: int, base: int, disp: int = 0) -> None:
        self._emit_rex(0, dst, 0, base)
        self.emit(b"\x0F\xB6")
        self._modrm_mem(dst, base, disp)

    def mov_mem8_r8(self, base: int, disp: int, src: int) -> None:
        force = src in (4, 5, 6, 7)
        self._emit_rex(0, src, 0, base, force=force)
        self.u8(0x88)
        self._modrm_mem(src, base, disp)

    def mov_mem8_i8(self, base: int, disp: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, base)
        self.u8(0xC6)
        self._modrm_mem(0, base, disp)
        self.u8(imm & 0xFF)

    def lea_r64_mem(self, dst: int, base: int, disp: int = 0) -> None:
        self._emit_rex(1, dst, 0, base)
        self.u8(0x8D)
        self._modrm_mem(dst, base, disp)

    # ---- RIP-relative helpers ----

    def lea_r64_rip(self, dst: int, target_label: str) -> None:
        self._emit_rex(1, dst, 0, 0)
        self.u8(0x8D)
        self.u8(((dst & 7) << 3) | 5)
        self.rel32_fixups.append((self.pos, target_label))
        self.i32(0)

    def mov_r64_rip(self, dst: int, target_label: str) -> None:
        self._emit_rex(1, dst, 0, 0)
        self.u8(0x8B)
        self.u8(((dst & 7) << 3) | 5)
        self.rel32_fixups.append((self.pos, target_label))
        self.i32(0)

    def call_rip(self, iat_label: str) -> None:
        self.emit(b"\xFF\x15")
        self.rel32_fixups.append((self.pos, iat_label))
        self.i32(0)

    def jmp_rip(self, iat_label: str) -> None:
        self.emit(b"\xFF\x25")
        self.rel32_fixups.append((self.pos, iat_label))
        self.i32(0)

    # ---- Integer ALU ----

    def xor_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x31)
        self._modrm_reg_reg(src, dst)

    def add_r64_i32(self, dst: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, dst)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(0, dst)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(0, dst)
            self.i32(imm)

    def sub_r64_i32(self, dst: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, dst)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(5, dst)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(5, dst)
            self.i32(imm)

    def and_r64_i8(self, dst: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, dst)
        self.u8(0x83)
        self._modrm_reg_reg(4, dst)
        self.u8(imm & 0xFF)

    def add_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x01)
        self._modrm_reg_reg(src, dst)

    def add_r32_i32(self, dst: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, dst)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(0, dst)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(0, dst)
            self.i32(imm)

    def sub_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x29)
        self._modrm_reg_reg(src, dst)

    def sub_r32_i32(self, dst: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, dst)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(5, dst)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(5, dst)
            self.i32(imm)

    def imul_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, dst, 0, src)
        self.emit(b"\x0F\xAF")
        self._modrm_reg_reg(dst, src)

    def imul_r64_r64(self, dst: int, src: int) -> None:
        self._emit_rex(1, dst, 0, src)
        self.emit(b"\x0F\xAF")
        self._modrm_reg_reg(dst, src)

    def imul_r32_r32_i32(self, dst: int, src: int, imm: int) -> None:
        self._emit_rex(0, dst, 0, src)
        if -128 <= imm <= 127:
            self.u8(0x6B)
            self._modrm_reg_reg(dst, src)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x69)
            self._modrm_reg_reg(dst, src)
            self.i32(imm)

    def neg_r32(self, r: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xF7)
        self._modrm_reg_reg(3, r)

    def not_r32(self, r: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xF7)
        self._modrm_reg_reg(2, r)

    def and_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x21)
        self._modrm_reg_reg(src, dst)

    def add_r64_r64(self, dst: int, src: int) -> None:
        self._emit_rex(1, src, 0, dst)
        self.u8(0x01)
        self._modrm_reg_reg(src, dst)

    def movzx_r32_mem16(self, dst: int, base: int, disp: int = 0) -> None:
        self._emit_rex(0, dst, 0, base)
        self.emit(b"\x0F\xB7")
        self._modrm_mem(dst, base, disp)

    def cdq(self) -> None:
        self.u8(0x99)

    def cqo(self) -> None:
        self.emit(b"\x48\x99")

    def idiv_r32(self, r: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xF7)
        self._modrm_reg_reg(7, r)

    def idiv_r64(self, r: int) -> None:
        self._emit_rex(1, 0, 0, r)
        self.u8(0xF7)
        self._modrm_reg_reg(7, r)

    def and_r32_i32(self, dst: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, dst)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(4, dst)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(4, dst)
            self.i32(imm)

    def or_r32_r32(self, dst: int, src: int) -> None:
        self._emit_rex(0, src, 0, dst)
        self.u8(0x09)
        self._modrm_reg_reg(src, dst)

    def shl_r32_i8(self, r: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xC1)
        self._modrm_reg_reg(4, r)
        self.u8(imm & 0x1F)

    def shr_r32_i8(self, r: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xC1)
        self._modrm_reg_reg(5, r)
        self.u8(imm & 0x1F)

    def shl_r32_cl(self, r: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xD3)
        self._modrm_reg_reg(4, r)

    def shr_r32_cl(self, r: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xD3)
        self._modrm_reg_reg(5, r)

    def sar_r32_i8(self, r: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, r)
        self.u8(0xC1)
        self._modrm_reg_reg(7, r)
        self.u8(imm & 0x1F)

    def shl_r64_i8(self, r: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, r)
        self.u8(0xC1)
        self._modrm_reg_reg(4, r)
        self.u8(imm & 0x3F)

    def sar_r64_i8(self, r: int, imm: int) -> None:
        self._emit_rex(1, 0, 0, r)
        self.u8(0xC1)
        self._modrm_reg_reg(7, r)
        self.u8(imm & 0x3F)

    def xor_r32_shl_r32(self, r: int, tmp: int, shift: int) -> None:
        self.mov_r32_r32(tmp, r)
        self.shl_r32_i8(tmp, shift)
        self._emit_rex(0, tmp, 0, r)
        self.u8(0x31)
        self._modrm_reg_reg(tmp, r)

    def xor_r32_shr_r32(self, r: int, tmp: int, shift: int) -> None:
        self.mov_r32_r32(tmp, r)
        self.shr_r32_i8(tmp, shift)
        self._emit_rex(0, tmp, 0, r)
        self.u8(0x31)
        self._modrm_reg_reg(tmp, r)

    def cmp_r32_r32(self, a: int, b: int) -> None:
        self._emit_rex(0, b, 0, a)
        self.u8(0x39)
        self._modrm_reg_reg(b, a)

    def cmp_r32_i32(self, a: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, a)
        if -128 <= imm <= 127:
            self.u8(0x83)
            self._modrm_reg_reg(7, a)
            self.u8(imm & 0xFF)
        else:
            self.u8(0x81)
            self._modrm_reg_reg(7, a)
            self.i32(imm)

    def cmp_r64_r64(self, a: int, b: int) -> None:
        self._emit_rex(1, b, 0, a)
        self.u8(0x39)
        self._modrm_reg_reg(b, a)

    def test_r32_r32(self, a: int, b: int) -> None:
        self._emit_rex(0, b, 0, a)
        self.u8(0x85)
        self._modrm_reg_reg(b, a)

    def test_r64_r64(self, a: int, b: int) -> None:
        self._emit_rex(1, b, 0, a)
        self.u8(0x85)
        self._modrm_reg_reg(b, a)

    def test_r32_i32(self, a: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, a)
        self.u8(0xF7)
        self._modrm_reg_reg(0, a)
        self.u32(imm)

    def test_mem8_i8(self, base: int, disp: int, imm: int) -> None:
        self._emit_rex(0, 0, 0, base)
        self.u8(0xF6)
        self._modrm_mem(0, base, disp)
        self.u8(imm & 0xFF)

    def bt_mem32_i8(self, base: int, disp: int, bit: int) -> None:
        self._emit_rex(0, 0, 0, base)
        self.emit(b"\x0F\xBA")
        self._modrm_mem(4, base, disp)
        self.u8(bit & 0x1F)

    def bts_mem32_i8(self, base: int, disp: int, bit: int) -> None:
        self._emit_rex(0, 0, 0, base)
        self.emit(b"\x0F\xBA")
        self._modrm_mem(5, base, disp)
        self.u8(bit & 0x1F)

    def rep_stosd(self) -> None:
        self.emit(b"\xF3\xAB")

    def rep_movsb(self) -> None:
        self.emit(b"\xF3\xA4")

    def rdtsc(self) -> None:
        self.emit(b"\x0F\x31")

    # ---- Branches & Calls ----

    def jmp(self, label: str) -> None:
        self.u8(0xE9)
        self.rel32_fixups.append((self.pos, label))
        self.i32(0)

    def jcc(self, cc: int, label: str) -> None:
        # cc: 0x84=je, 0x85=jne, 0x82=jb, 0x83=jae, 0x86=jbe, 0x87=ja,
        #     0x8A=jp, 0x8B=jnp, 0x8C=jl, 0x8D=jge, 0x8E=jle, 0x8F=jg
        self.u8(0x0F)
        self.u8(cc)
        self.rel32_fixups.append((self.pos, label))
        self.i32(0)

    def je(self, label: str) -> None:
        self.jcc(0x84, label)

    def jne(self, label: str) -> None:
        self.jcc(0x85, label)

    def jb(self, label: str) -> None:
        self.jcc(0x82, label)

    def jae(self, label: str) -> None:
        self.jcc(0x83, label)

    def jbe(self, label: str) -> None:
        self.jcc(0x86, label)

    def ja(self, label: str) -> None:
        self.jcc(0x87, label)

    def jp(self, label: str) -> None:
        self.jcc(0x8A, label)

    def jnp(self, label: str) -> None:
        self.jcc(0x8B, label)

    def jl(self, label: str) -> None:
        self.jcc(0x8C, label)

    def jge(self, label: str) -> None:
        self.jcc(0x8D, label)

    def jle(self, label: str) -> None:
        self.jcc(0x8E, label)

    def jg(self, label: str) -> None:
        self.jcc(0x8F, label)

    def jc(self, label: str) -> None:
        self.jb(label)

    def call(self, label: str) -> None:
        self.u8(0xE8)
        self.rel32_fixups.append((self.pos, label))
        self.i32(0)

    def call_reg(self, r: int) -> None:
        if r >= 8:
            self.u8(0x41)
        self.u8(0xFF)
        self._modrm_reg_reg(2, r)

    def jmp_reg(self, r: int) -> None:
        if r >= 8:
            self.u8(0x41)
        self.u8(0xFF)
        self._modrm_reg_reg(4, r)

    # ---- SSE2 Scalar Float & x87 Silicon Math ----

    def movss_xmm_xmm(self, dst: int, src: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst, 0, src)
        self.emit(b"\x0F\x10")
        self._modrm_reg_reg(dst, src)

    def movss_xmm_mem(self, dst: int, base: int, disp: int = 0) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst, 0, base)
        self.emit(b"\x0F\x10")
        self._modrm_mem(dst, base, disp)

    def movss_mem_xmm(self, base: int, disp: int, src: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, src, 0, base)
        self.emit(b"\x0F\x11")
        self._modrm_mem(src, base, disp)

    def movss_xmm_idx4(self, dst: int, base: int, idx: int, disp: int = 0) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst, idx, base)
        self.emit(b"\x0F\x10")
        self._modrm_sib_index(dst, base, idx, 4, disp)

    def movss_idx4_xmm(self, base: int, idx: int, disp: int, src: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, src, idx, base)
        self.emit(b"\x0F\x11")
        self._modrm_sib_index(src, base, idx, 4, disp)

    def movdqu_mem_xmm(self, base: int, disp: int, src: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, src, 0, base)
        self.emit(b"\x0F\x7F")
        self._modrm_mem(src, base, disp)

    def movdqu_xmm_mem(self, dst: int, base: int, disp: int = 0) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst, 0, base)
        self.emit(b"\x0F\x6F")
        self._modrm_mem(dst, base, disp)

    def _sse_ss_op(self, op: int, dst: int, src: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst, 0, src)
        self.u8(0x0F)
        self.u8(op)
        self._modrm_reg_reg(dst, src)

    def addss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x58, dst, src)

    def subss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x5C, dst, src)

    def mulss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x59, dst, src)

    def divss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x5E, dst, src)

    def sqrtss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x51, dst, src)

    def minss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x5D, dst, src)

    def maxss(self, dst: int, src: int) -> None:
        self._sse_ss_op(0x5F, dst, src)

    def ucomiss(self, a: int, b: int) -> None:
        self._emit_rex(0, a, 0, b)
        self.emit(b"\x0F\x2E")
        self._modrm_reg_reg(a, b)

    def andps(self, dst: int, src: int) -> None:
        self._emit_rex(0, dst, 0, src)
        self.emit(b"\x0F\x54")
        self._modrm_reg_reg(dst, src)

    def xorps(self, dst: int, src: int) -> None:
        self._emit_rex(0, dst, 0, src)
        self.emit(b"\x0F\x57")
        self._modrm_reg_reg(dst, src)

    def movd_xmm_r32(self, dst_xmm: int, src_gpr: int) -> None:
        self.u8(0x66)
        self._emit_rex(0, dst_xmm, 0, src_gpr)
        self.emit(b"\x0F\x6E")
        self._modrm_reg_reg(dst_xmm, src_gpr)

    def movd_r32_xmm(self, dst_gpr: int, src_xmm: int) -> None:
        self.u8(0x66)
        self._emit_rex(0, src_xmm, 0, dst_gpr)
        self.emit(b"\x0F\x7E")
        self._modrm_reg_reg(src_xmm, dst_gpr)

    def cvtsi2ss(self, dst_xmm: int, src_gpr: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst_xmm, 0, src_gpr)
        self.emit(b"\x0F\x2A")
        self._modrm_reg_reg(dst_xmm, src_gpr)

    def cvttss2si(self, dst_gpr: int, src_xmm: int) -> None:
        self.u8(0xF3)
        self._emit_rex(0, dst_gpr, 0, src_xmm)
        self.emit(b"\x0F\x2C")
        self._modrm_reg_reg(dst_gpr, src_xmm)

    def cvtsi2ss_r64(self, dst_xmm: int, src_gpr: int) -> None:
        self.u8(0xF3)
        self._emit_rex(1, dst_xmm, 0, src_gpr)
        self.emit(b"\x0F\x2A")
        self._modrm_reg_reg(dst_xmm, src_gpr)

    def cvttss2si_r64(self, dst_gpr: int, src_xmm: int) -> None:
        self.u8(0xF3)
        self._emit_rex(1, dst_gpr, 0, src_xmm)
        self.emit(b"\x0F\x2C")
        self._modrm_reg_reg(dst_gpr, src_xmm)

    def mov_xmm_f32(self, dst_xmm: int, val: float, scratch_gpr: int = RAX) -> None:
        bits = struct.unpack("<I", struct.pack("<f", float(val)))[0]
        if bits == 0:
            self.xorps(dst_xmm, dst_xmm)
        else:
            self.mov_r32_i32(scratch_gpr, bits)
            self.movd_xmm_r32(dst_xmm, scratch_gpr)

    # Hardware operand stack push/pop via R14
    def ucat_push_xmm(self, xmm: int) -> None:
        self.movss_mem_xmm(R14, 0, xmm)
        self.add_r64_i32(R14, 4)

    def ucat_pop_xmm(self, xmm: int) -> None:
        self.sub_r64_i32(R14, 4)
        self.movss_xmm_mem(xmm, R14, 0)

    def ucat_push_f32(self, val: float) -> None:
        bits = struct.unpack("<I", struct.pack("<f", float(val)))[0]
        self.mov_mem32_i32(R14, 0, struct.unpack("<i", struct.pack("<I", bits))[0])
        self.add_r64_i32(R14, 4)

    # Hardware x87 silicon trigonometry
    def x87_trig_xmm0(self, kind: str) -> None:
        self.sub_r64_i32(RSP, 8)
        self.movss_mem_xmm(RSP, 0, XMM0)
        self.emit(b"\xD9\x04\x24")  # fld dword ptr [rsp]
        if kind == "sin":
            self.emit(b"\xD9\xFE")  # fsin
        elif kind == "cos":
            self.emit(b"\xD9\xFF")  # fcos
        elif kind == "tan":
            self.emit(b"\xD9\xF2")  # fptan -> pushes 1.0 on top
            self.emit(b"\xDD\xD8")  # fstp st(0)
        else:
            raise ValueError(f"Unknown x87 op: {kind}")
        self.emit(b"\xD9\x1C\x24")  # fstp dword ptr [rsp]
        self.movss_xmm_mem(XMM0, RSP, 0)
        self.add_r64_i32(RSP, 8)

    def resolve_fixups(self, extra_labels: Optional[Dict[str, int]] = None) -> bytes:
        all_labels = dict(self.labels)
        if extra_labels:
            all_labels.update(extra_labels)
        out = bytearray(self.buf)
        for off, lbl in self.rel32_fixups:
            if lbl not in all_labels:
                raise KeyError(f"Unresolved silicon label: {lbl}")
            rel = all_labels[lbl] - (off + 4)
            struct.pack_into("<i", out, off, rel)
        return bytes(out)


# ---------------------------------------------------------------------------
# Runtime State Struct Layout (pointed to by R15)
# ---------------------------------------------------------------------------

RT_DISP_W = 128
RT_DISP_H = 64
RT_DISP_CW = 160
RT_DISP_CH = 120
RT_MAX_FB_PIXELS = RT_DISP_CW * RT_DISP_CH  # 19200 BGRA pixels = 76800 bytes
RT_MAX_TIMERS = 8

# Offsets inside RT_STATE (8-byte aligned cleanly)
OFF_OP_STACK_PTR = 0      # u64: saved base of operand stack
OFF_STRINGS_PTR = 8       # u64: pointer to prog strings pool
OFF_ARY_PTR = 16          # u64: pointer to float ary_pool[2048]
OFF_FB_PTR = 24           # u64: pointer to uint32 fb[19200]
OFF_HWND = 32             # u64: HWND (Win32 window handle or 0)
OFF_STDOUT = 40           # u64: HANDLE stdout
OFF_START_MS = 48         # u64: GetTickCount64() at startup
OFF_COLOR_MODE = 56       # i32: 0 = 128x64, 1 = 160x120
OFF_DISP_W = 60           # i32
OFF_DISP_H = 64           # i32
OFF_LAST_X = 68           # i32
OFF_LAST_Y = 72           # i32
OFF_TEXT_X = 76           # i32
OFF_TEXT_Y = 80           # i32
OFF_DRAW_ARGB = 84        # u32 (0xFFRRGGBB)
OFF_BG_ARGB = 88          # u32 (0xFF000000)
OFF_SCREEN_TARGET = 92    # i32 (1=TI, 2=PC, 3=both)
OFF_RNG_STATE = 96        # u32 (xorshift32)
OFF_LAST_KEY = 100        # i32
OFF_MOUSE_X = 104         # i32
OFF_MOUSE_Y = 108         # i32
OFF_QUIT_FLAG = 112       # i32
OFF_PREV_F1 = 116         # i32 (edge trigger for #IUCAT0)
OFF_PRINT_COUNT = 120     # u32
OFF_FLUSH_COUNT = 124     # u32
# Mode-specific callback/handler pointers (used by JIT; EXE calls Win32 directly)
OFF_IS_JIT = 128          # i32 (1=JIT, 0=PE64)
OFF_HAS_ISR0 = 132        # i32
OFF_ISR0_ADDR = 136       # u64
OFF_JIT_PRINT_STR = 144   # u64 (void (*)(void *ctx, const char *s))
OFF_JIT_PRINT_NUM = 152   # u64 (void (*)(void *ctx, float v))
OFF_JIT_KEY_FN = 160      # u64 (int (*)(void *ctx, int key))
OFF_JIT_FLUSH_FN = 168    # u64 (void (*)(void *ctx, uint32_t *fb, int w, int h))
OFF_JIT_TIME_FN = 176     # u64 (uint32_t (*)(void *ctx))
OFF_JIT_DELAY_FN = 184    # u64 (void (*)(void *ctx, uint32_t ms))
OFF_JIT_SOUND_FN = 192    # u64 (void (*)(void *ctx, int mode, int a, int b, int c))
OFF_JIT_CTX = 200         # u64 (void *user_ctx)
OFF_TEMP_REGS = 208       # 4 floats (16 bytes: mirror N, X, Y, Z)
OFF_CLEARED_BITS = 224    # 16 bytes (128 bits for CR(J_block))
OFF_TIMERS = 240          # 8 timers * 16 bytes = 128 bytes: {u64 addr, u32 fire_ms, u8 is_call, u8 active, u16 pad}
OFF_TEXT_BUF = 368        # 128 bytes scratch formatting buffer
OFF_LOG_LAST = 496        # 128 bytes last #screen message
OFF_SAVED_RSP = 624       # u64: saved RSP for clean JIT exit from OP_HALT
OFF_MAX_FLUSHES = 632     # i32: clean frame budget limit in JIT mode
OFF_JIT_PPU_FN = 640      # u64 (void (*)(void *ctx, int cmd, const float *args, int packed_i0_i1))
OFF_JIT_DRAW_FN = 648     # u64 (void (*)(void *ctx, int op, const int32_t *args, const void *ptr))
OFF_JIT_SYS_FN = 656      # u64 (void (*)(void *ctx, int sys_id, int str_off))
OFF_PPU_ARGS = 664        # 16 bytes (4 x float32 or 4 x int32 scratch for PPU/draw thunks)
OFF_CLEARED_BITS_HI = 680 # 16 bytes (CR labels 128..255)
OFF_JIT_V7_FN = 696       # u64 (int (*)(void *ctx, int kind, int sub, int arg0, int arg1))
OFF_JIT_V7_SP = 704       # u64 (synced R14 operand stack pointer across JIT v7 callback)
RT_STATE_SIZE = 720

# Shared array offsets in .data (PE64) or Python buffers (JIT)
# Also Win32 structs packed inside .data after RT_STATE:
# - MSG struct: 48 bytes
# - POINT struct: 8 bytes
# - RECT struct: 16 bytes
# - BITMAPINFOHEADER: 40 bytes (we put writable BMI inside RT_EXTRA!)
OFF_WIN_MSG = RT_STATE_SIZE               # 48B
OFF_WIN_PT = OFF_WIN_MSG + 48             # 8B
OFF_WIN_RECT = OFF_WIN_PT + 8             # 16B
OFF_WIN_WRITTEN = OFF_WIN_RECT + 16       # 8B
OFF_WIN_BMI = OFF_WIN_WRITTEN + 8         # 40B
OFF_WIN_WNDCLASS = OFF_WIN_BMI + 40       # 80B
RT_DATA_BASE_END = OFF_WIN_WNDCLASS + 80
OFF_FIXED_MODE = RT_DATA_BASE_END + 0
OFF_CSP_DEPTH = RT_DATA_BASE_END + 4
OFF_FRAME_DT_MS = RT_DATA_BASE_END + 8
OFF_RET_VAL = RT_DATA_BASE_END + 12
OFF_PREV_FLUSH_MS = RT_DATA_BASE_END + 16
OFF_TIMERS_ACTIVE = RT_DATA_BASE_END + 20
OFF_TIMER_SPIN = RT_DATA_BASE_END + 24
OFF_LAST_ERR_CODE = RT_DATA_BASE_END + 28
OFF_MAIN_RSP = RT_DATA_BASE_END + 32
OFF_TRY_DEPTH = RT_DATA_BASE_END + 40
OFF_TIMER_PERIODS = RT_DATA_BASE_END + 48     # 8 * 4 = 32B (32-bit #every periods)
OFF_TRY_STACK = RT_DATA_BASE_END + 80         # 8 * 32 = 256B ({catch_addr, r14, rsp, csp})
OFF_FILE_HANDLES = RT_DATA_BASE_END + 336     # 4 * 8 = 32B
OFF_LOCALTIME_BUF = RT_DATA_BASE_END + 368    # 16B (Win32 SYSTEMTIME)
OFF_FMT_BUF = RT_DATA_BASE_END + 384          # 128B (PE64 format staging buffer)
OFF_STR_VARS = RT_DATA_BASE_END + 512         # 16 * 128 = 2048B (PE64 string vars)
OFF_LOCALS = RT_DATA_BASE_END + 2560          # 32 frames * 12 locals * 4B = 1536B
RT_DATA_TOTAL_FIXED = OFF_LOCALS + 1536


# ---------------------------------------------------------------------------
# Silicon Compilation Result
# ---------------------------------------------------------------------------

@dataclass
class SiliconBuild:
    target: str
    program: ucat.UcatProgram
    native_bytes: bytes = b""
    output_bytes: bytes = b""
    source_text: str = ""
    entry_offset: int = 0
    color_mode_hint: bool = False
    warnings: List[str] = field(default_factory=list)
    notes: List[Tuple[int, int, str]] = field(default_factory=list)

    def format_disassembly(self) -> str:
        lines = [
            f"; UCAT Native x86-64 Silicon Listing — developed by deepdev",
            f"; Target: {self.target} | Code bytes: {len(self.native_bytes)}B | "
            f"Registers: XMM12=N, XMM13=X, XMM14=Y, XMM15=Z",
            "",
        ]
        for off, length, desc in self.notes:
            chunk = self.native_bytes[off:off + min(length, 12)]
            hex_str = " ".join(f"{b:02X}" for b in chunk)
            if length > 12:
                hex_str += " ..."
            lines.append(f"{off:04X}  {hex_str:<40}  ; {desc}")
        return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Native x86-64 Silicon Compiler (Bytecode IR -> x86-64 Machine Code)
# ---------------------------------------------------------------------------

def _detect_color_hint(prog: ucat.UcatProgram) -> bool:
    code = prog.code
    pc = 0
    while pc < len(code):
        op = code[pc]
        if op in (
            ucat.OP_CLR_COLOR, ucat.OP_SET_COLOR, ucat.OP_BG,
            ucat.OP_SET_RGB, ucat.OP_RECT, ucat.OP_BOX,
            ucat.OP_LINE, ucat.OP_CIRCLE, ucat.OP_WPRINT_STR, ucat.OP_WPRINT_VAL,
            ucat.OP_CLS, ucat.OP_SET_PACK, ucat.OP_SET_FOG, ucat.OP_SCARE,
            ucat.OP_TILEMAP, ucat.OP_SPRITE2D,
        ):
            return True
        pc = _next_bc_pc(code, pc)
    return False


def _next_bc_pc(code: bytes, pc: int) -> int:
    op = code[pc]
    if op in (
        ucat.OP_PUSH_I8,
        ucat.OP_ARY_LOAD, ucat.OP_ARY_STORE, ucat.OP_ARY_LOAD2D, ucat.OP_ARY_STORE2D,
        ucat.OP_CR_BLOCK, ucat.OP_PRINT_VAR, ucat.OP_KEY, ucat.OP_SCREEN_TARGET,
        ucat.OP_WPRINT_VAL, ucat.OP_CIRCLE, ucat.OP_SOUND, ucat.OP_INPUT_VAL,
        ucat.OP_ENTER_ARGS, ucat.OP_LOAD_LOCAL, ucat.OP_STORE_LOCAL, ucat.OP_SPRITE2D,
        ucat.OP_BITWISE, ucat.OP_MATH_EXT,
    ):
        return pc + 2
    if op in (
        ucat.OP_PRINT_STR, ucat.OP_JMP, ucat.OP_JZ, ucat.OP_CALL,
        ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_RAYCAST,
        ucat.OP_TILEMAP, ucat.OP_MML, ucat.OP_COMM_BUF, ucat.OP_TRY_BEGIN,
    ):
        return pc + 3
    if op in (ucat.OP_SYSCALL, ucat.OP_WPRINT_STR, ucat.OP_STR_OP, ucat.OP_ARY_UTIL, ucat.OP_SYS_IO):
        return pc + 4
    if op in (ucat.OP_PUSH_F32, ucat.OP_STR_LIT, ucat.OP_FMT):
        return pc + 5
    return pc + 1


def _collect_cr_labels(code: bytes) -> set:
    s = set()
    pc = 0
    while pc < len(code):
        if code[pc] == ucat.OP_CR_BLOCK and pc + 1 < len(code):
            s.add(code[pc + 1])
        pc = _next_bc_pc(code, pc)
    return s


def _collect_sfx_used(code: bytes) -> bool:
    pc = 0
    while pc < len(code):
        if code[pc] in (ucat.OP_SOUND, ucat.OP_MUSIC):
            return True
        pc = _next_bc_pc(code, pc)
    return False


def _emit_win32_pe_helpers(a: X64Asm, color_hint: bool, sfx_wav_labels: Dict[int, str],
                           has_isr0: bool, is_pe_exe: bool = True) -> None:
    """
    Emit standalone Win32 x86-64 HAL helpers directly into .text.
    All helpers use dynamic stack-aligning prologues (`push rbp; mov rbp, rsp; and rsp, -16`)
    so callers may invoke them from any call nesting parity cleanly.
    """
    a.align(16, 0x90)

    # Helper macro for self-aligning prologue/epilogue preserving non-volatile regs used
    def enter_aligned(extra: int = 0x50) -> None:
        a.push_r64(RBP)
        a.mov_r64_r64(RBP, RSP)
        a.and_r64_i8(RSP, -16)
        a.sub_r64_i32(RSP, extra)

    def leave_aligned() -> None:
        a.mov_r64_r64(RSP, RBP)
        a.pop_r64(RBP)
        a.ret()

    def save_xmm_regs() -> None:
        for ri in range(4):
            a.movss_mem_xmm(R15, OFF_TEMP_REGS + ri * 4, UCAT_XMM_REGS[ri])

    def load_xmm_regs() -> None:
        for ri in range(4):
            a.movss_xmm_mem(UCAT_XMM_REGS[ri], R15, OFF_TEMP_REGS + ri * 4)

    if not is_pe_exe:
        # rt_jit_ppu(ecx=cmd, r8d=i0, r9d=i1): invokes OFF_JIT_PPU_FN(ctx, cmd, &OFF_PPU_ARGS, i0|(i1<<16))
        a.align(16, 0x90)
        a.label("rt_jit_ppu")
        a.mov_r64_mem(RAX, R15, OFF_JIT_PPU_FN)
        a.test_r64_r64(RAX, RAX)
        a.jne("rt_jppu_go")
        a.ret()
        a.label("rt_jppu_go")
        enter_aligned(0x40)
        save_xmm_regs()
        a.shl_r32_i8(R9, 16)
        a.and_r32_i32(R8, 0xFFFF)
        a.or_r32_r32(R9, R8)
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.lea_r64_mem(R8, R15, OFF_PPU_ARGS)
        a.call_reg(RAX)
        load_xmm_regs()
        leave_aligned()

        # rt_jit_draw(edx=op, r9=ptr): calls OFF_JIT_DRAW_FN(ctx, op, &OFF_PPU_ARGS, ptr)
        a.align(16, 0x90)
        a.label("rt_jit_draw")
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.jne("rt_jdrw_go")
        a.ret()
        a.label("rt_jdrw_go")
        enter_aligned(0x40)
        save_xmm_regs()
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.lea_r64_mem(R8, R15, OFF_PPU_ARGS)
        a.call_reg(RAX)
        load_xmm_regs()
        leave_aligned()

        # rt_jit_sys(edx=sys_id, r8d=str_off): aligned syscall bridge
        a.align(16, 0x90)
        a.label("rt_jit_sys")
        enter_aligned(0x40)
        save_xmm_regs()
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_SYS_FN)
        a.call_reg(RAX)
        load_xmm_regs()
        leave_aligned()

        # rt_jit_v7(ecx=kind, edx=sub, r8d=arg0, r9d=arg1): aligned v7 host bridge with trap support
        a.align(16, 0x90)
        a.label("rt_jit_v7")
        a.mov_mem_r64(R15, OFF_JIT_V7_SP, R14)
        a.mov_r64_mem(RAX, R15, OFF_JIT_V7_FN)
        a.test_r64_r64(RAX, RAX)
        a.jne("rt_jv7_go")
        a.xor_r32_r32(RAX, RAX)
        a.ret()
        a.label("rt_jv7_go")
        enter_aligned(0x40)
        save_xmm_regs()
        a.mov_mem_r32(RSP, 0x20, R9)
        a.mov_r32_r32(R9, R8)
        a.mov_r32_r32(R8, RDX)
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_V7_FN)
        a.call_reg(RAX)
        a.mov_r64_mem(R14, R15, OFF_JIT_V7_SP)
        load_xmm_regs()
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_jv7_trap")
        leave_aligned()
        a.label("rt_jv7_trap")
        a.neg_r32(RAX)
        a.mov_r32_r32(RCX, RAX)
        a.mov_r64_r64(RSP, RBP)
        a.pop_r64(RBP)
        a.jmp("rt_trap_err")

    # ------------------------------------------------------------------
    # rt_check_jit_or_win32 conventions:
    # When is_pe_exe=True, emit native Win32 PE64 GDI/Audio/Console handlers.
    # When is_pe_exe=False, emit clean JIT callback shims (zero PE IAT refs).
    # ------------------------------------------------------------------

    if is_pe_exe:
        # 1) rt_wndproc(hwnd=rcx, msg=edx, wparam=r8, lparam=r9)
        a.label("rt_wndproc")
        a.cmp_r32_i32(RDX, 0x0010)  # WM_CLOSE
        a.je("rt_wndproc_close")
        a.cmp_r32_i32(RDX, 0x0002)  # WM_DESTROY
        a.je("rt_wndproc_close")
        a.jmp_rip("IAT_DefWindowProcA")
        a.label("rt_wndproc_close")
        a.sub_r64_i32(RSP, 0x28)
        a.xor_r32_r32(RCX, RCX)
        a.call_rip("IAT_PostQuitMessage")
        a.xor_r32_r32(RAX, RAX)
        a.add_r64_i32(RSP, 0x28)
        a.ret()

        # 2) rt_ensure_window(): creates native 640x480 Win32 window if EXE mode & hwnd==0
        a.align(16, 0x90)
        a.label("rt_ensure_window")
        a.mov_r64_mem(RAX, R15, OFF_HWND)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_ew_create")
        a.ret()
        a.label("rt_ew_create")
        enter_aligned(0x80)
        a.push_r64(RBX)
        a.push_r64(RSI)
        a.sub_r64_i32(RSP, 0x10)
        a.xor_r32_r32(RCX, RCX)
        a.call_rip("IAT_GetModuleHandleA")
        a.mov_r64_r64(RBX, RAX)
        a.lea_r64_mem(RSI, R15, OFF_WIN_WNDCLASS)
        for off in range(0, 80, 4):
            a.mov_mem32_i32(RSI, off, 0)
        a.mov_mem32_i32(RSI, 0, 80)
        a.mov_mem32_i32(RSI, 4, 0x0023)
        a.lea_r64_rip(RAX, "rt_wndproc")
        a.mov_mem_r64(RSI, 8, RAX)
        a.mov_mem_r64(RSI, 24, RBX)
        a.xor_r32_r32(RCX, RCX)
        a.mov_r32_i32(RDX, 32512)
        a.call_rip("IAT_LoadCursorA")
        a.mov_mem_r64(RSI, 40, RAX)
        a.mov_mem64_i32(RSI, 48, 6)
        a.lea_r64_rip(RAX, "DATA_WND_CLASS")
        a.mov_mem_r64(RSI, 64, RAX)
        a.mov_r64_r64(RCX, RSI)
        a.call_rip("IAT_RegisterClassExA")
        a.lea_r64_mem(RCX, R15, OFF_WIN_RECT)
        a.mov_mem32_i32(RCX, 0, 0)
        a.mov_mem32_i32(RCX, 4, 0)
        a.mov_mem32_i32(RCX, 8, 640)
        a.mov_mem32_i32(RCX, 12, 480)
        a.mov_r32_i32(RDX, 0x00CF0000)
        a.xor_r32_r32(R8, R8)
        a.call_rip("IAT_AdjustWindowRect")
        a.lea_r64_mem(R10, R15, OFF_WIN_RECT)
        a.mov_r32_mem(R11, R10, 8)
        a.mov_r32_mem(RAX, R10, 0)
        a.sub_r32_r32(R11, RAX)
        a.mov_r32_mem(RDX, R10, 12)
        a.mov_r32_mem(RAX, R10, 4)
        a.sub_r32_r32(RDX, RAX)
        a.xor_r32_r32(RCX, RCX)
        a.mov_mem64_i32(RSP, 0x20, -2147483648)
        a.mov_mem64_i32(RSP, 0x28, -2147483648)
        a.mov_mem_r64(RSP, 0x30, R11)
        a.mov_mem_r64(RSP, 0x38, RDX)
        a.mov_mem64_i32(RSP, 0x40, 0)
        a.mov_mem64_i32(RSP, 0x48, 0)
        a.mov_mem_r64(RSP, 0x50, RBX)
        a.mov_mem64_i32(RSP, 0x58, 0)
        a.lea_r64_rip(RDX, "DATA_WND_CLASS")
        a.lea_r64_rip(R8, "DATA_WND_TITLE")
        a.mov_r32_i32(R9, 0x10CF0000)
        a.call_rip("IAT_CreateWindowExA")
        a.mov_mem_r64(R15, OFF_HWND, RAX)
        a.mov_r64_r64(RCX, RAX)
        a.mov_r32_i32(RDX, 5)
        a.call_rip("IAT_ShowWindow")
        a.add_r64_i32(RSP, 0x10)
        a.pop_r64(RSI)
        a.pop_r64(RBX)
        leave_aligned()

        # 3) rt_pump_events(): pumps Win32 message queue & checks F1/#IUCAT0
        a.align(16, 0x90)
        a.label("rt_pump_events")
        enter_aligned(0x50)
        a.label("rt_pump_loop")
        a.lea_r64_mem(RCX, R15, OFF_WIN_MSG)
        a.xor_r32_r32(RDX, RDX)
        a.xor_r32_r32(R8, R8)
        a.xor_r32_r32(R9, R9)
        a.mov_mem32_i32(RSP, 0x20, 1)
        a.call_rip("IAT_PeekMessageA")
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pump_done")
        a.lea_r64_mem(RAX, R15, OFF_WIN_MSG)
        a.mov_r32_mem(RCX, RAX, 8)
        a.cmp_r32_i32(RCX, 0x0012)
        a.je("rt_pump_quit")
        a.mov_r64_r64(RCX, RAX)
        a.call_rip("IAT_TranslateMessage")
        a.lea_r64_mem(RCX, R15, OFF_WIN_MSG)
        a.call_rip("IAT_DispatchMessageA")
        a.jmp("rt_pump_loop")
        a.label("rt_pump_quit")
        a.xor_r32_r32(RCX, RCX)
        a.call_rip("IAT_ExitProcess")
        a.label("rt_pump_done")
        if has_isr0:
            a.mov_r32_i32(RCX, 0x70)
            a.call_rip("IAT_GetAsyncKeyState")
            a.test_r32_i32(RAX, 0x8000)
            a.je("rt_f1_up")
            a.mov_r32_mem(RDX, R15, OFF_PREV_F1)
            a.test_r32_r32(RDX, RDX)
            a.jne("rt_f1_done")
            a.mov_mem32_i32(R15, OFF_PREV_F1, 1)
            a.mov_r64_mem(RAX, R15, OFF_ISR0_ADDR)
            a.test_r32_r32(RAX, RAX)
            a.je("rt_f1_done")
            a.call_reg(RAX)
            a.jmp("rt_f1_done")
            a.label("rt_f1_up")
            a.mov_mem32_i32(R15, OFF_PREV_F1, 0)
            a.label("rt_f1_done")
        leave_aligned()

    # 4) rt_cls(): clears fb with bg_argb, resets cursors (no N,X,Y,Z reset)
    a.align(16, 0x90)
    a.label("rt_cls")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_cls_native")
        a.xor_r32_r32(RDX, RDX)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_cls_native")
    a.push_r64(RDI)
    a.mov_mem32_i32(R15, OFF_TEXT_X, 2)
    a.mov_mem32_i32(R15, OFF_TEXT_Y, 2)
    a.mov_mem32_i32(R15, OFF_LAST_X, 0)
    a.mov_mem32_i32(R15, OFF_LAST_Y, 0)
    a.mov_r64_mem(RDI, R15, OFF_FB_PTR)
    a.mov_r32_mem(RAX, R15, OFF_BG_ARGB)
    a.mov_r32_i32(RCX, RT_MAX_FB_PIXELS)
    a.rep_stosd()
    a.pop_r64(RDI)
    a.ret()

    # 5) rt_cra(): reset N,X,Y,Z = 0, last_x=0, last_y=0, clear fb
    a.align(16, 0x90)
    a.label("rt_cra")
    a.xorps(XMM12, XMM12)
    a.xorps(XMM13, XMM13)
    a.xorps(XMM14, XMM14)
    a.xorps(XMM15, XMM15)
    a.mov_mem32_i32(R15, OFF_BG_ARGB, -16777216)  # 0xFF000000
    a.mov_mem32_i32(R15, OFF_DRAW_ARGB, -1)       # 0xFFFFFFFF
    a.jmp("rt_cls")

    # 6) rt_pixel(ecx=x, edx=y): clip against [0, disp_w) x [0, disp_h) and store draw_argb
    a.align(16, 0x90)
    a.label("rt_pixel")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_px_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_r32_i32(RDX, 5)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_px_native")
    a.cmp_r32_i32(RCX, 0)
    a.jl("rt_px_skip")
    a.cmp_r32_i32(RDX, 0)
    a.jl("rt_px_skip")
    a.mov_r32_mem(RAX, R15, OFF_DISP_W)
    a.cmp_r32_r32(RCX, RAX)
    a.jge("rt_px_skip")
    a.mov_r32_mem(R8, R15, OFF_DISP_H)
    a.cmp_r32_r32(RDX, R8)
    a.jge("rt_px_skip")
    # offset = y * disp_w + x
    a.imul_r32_r32(RAX, RDX)
    a.add_r32_r32(RAX, RCX)
    a.mov_r64_mem(R8, R15, OFF_FB_PTR)
    a.mov_r32_mem(R9, R15, OFF_DRAW_ARGB)
    a.mov_idx4_r32(R8, RAX, 0, R9)
    a.label("rt_px_skip")
    a.ret()

    # 7) rt_hline(ecx=x0, edx=x1, r8d=y)
    a.align(16, 0x90)
    a.label("rt_hline")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_hl_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_r32_i32(RDX, 10)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_hl_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.mov_r32_r32(RBX, RCX)
    a.mov_r32_r32(RSI, RDX)
    a.mov_r32_r32(RDI, R8)
    a.cmp_r32_r32(RBX, RSI)
    a.jle("rt_hl_ord")
    a.mov_r32_r32(RAX, RBX)
    a.mov_r32_r32(RBX, RSI)
    a.mov_r32_r32(RSI, RAX)
    a.label("rt_hl_ord")
    a.label("rt_hl_loop")
    a.cmp_r32_r32(RBX, RSI)
    a.jg("rt_hl_done")
    a.mov_r32_r32(RCX, RBX)
    a.mov_r32_r32(RDX, RDI)
    a.call("rt_pixel")
    a.add_r32_i32(RBX, 1)
    a.jmp("rt_hl_loop")
    a.label("rt_hl_done")
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 8) rt_vline(ecx=x, edx=y0, r8d=y1)
    a.align(16, 0x90)
    a.label("rt_vline")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_vl_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_r32_i32(RDX, 11)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_vl_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.mov_r32_r32(RDI, RCX)
    a.mov_r32_r32(RBX, RDX)
    a.mov_r32_r32(RSI, R8)
    a.cmp_r32_r32(RBX, RSI)
    a.jle("rt_vl_ord")
    a.mov_r32_r32(RAX, RBX)
    a.mov_r32_r32(RBX, RSI)
    a.mov_r32_r32(RSI, RAX)
    a.label("rt_vl_ord")
    a.label("rt_vl_loop")
    a.cmp_r32_r32(RBX, RSI)
    a.jg("rt_vl_done")
    a.mov_r32_r32(RCX, RDI)
    a.mov_r32_r32(RDX, RBX)
    a.call("rt_pixel")
    a.add_r32_i32(RBX, 1)
    a.jmp("rt_vl_loop")
    a.label("rt_vl_done")
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 9) rt_rect(ecx=x, edx=y, r8d=w, r9d=h) — filled rectangle
    a.align(16, 0x90)
    a.label("rt_rect")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_rc_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 12, R9)
        a.mov_r32_i32(RDX, 2)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_rc_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.push_r64(R12)
    a.cmp_r32_i32(R8, 0)
    a.jle("rt_rect_done")
    a.cmp_r32_i32(R9, 0)
    a.jle("rt_rect_done")
    a.mov_r32_r32(RBX, RCX)             # x0
    a.mov_r32_r32(RSI, RCX)
    a.add_r32_r32(RSI, R8)
    a.sub_r32_i32(RSI, 1)               # x1 = x0 + w - 1
    a.mov_r32_r32(RDI, RDX)             # y_cur = y
    a.mov_r32_r32(R12, RDX)
    a.add_r32_r32(R12, R9)              # y_end = y + h
    a.label("rt_rect_loop")
    a.cmp_r32_r32(RDI, R12)
    a.jge("rt_rect_done")
    a.mov_r32_r32(RCX, RBX)
    a.mov_r32_r32(RDX, RSI)
    a.mov_r32_r32(R8, RDI)
    a.call("rt_hline")
    a.add_r32_i32(RDI, 1)
    a.jmp("rt_rect_loop")
    a.label("rt_rect_done")
    a.pop_r64(R12)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 10) rt_box(ecx=x, edx=y, r8d=w, r9d=h) — outline
    a.align(16, 0x90)
    a.label("rt_box")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_bx_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 12, R9)
        a.mov_r32_i32(RDX, 3)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_bx_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.push_r64(R12)
    a.cmp_r32_i32(R8, 0)
    a.jle("rt_box_done")
    a.cmp_r32_i32(R9, 0)
    a.jle("rt_box_done")
    a.mov_r32_r32(RBX, RCX)             # x0
    a.mov_r32_r32(RSI, RCX)
    a.add_r32_r32(RSI, R8)
    a.sub_r32_i32(RSI, 1)               # x1
    a.mov_r32_r32(RDI, RDX)             # y0
    a.mov_r32_r32(R12, RDX)
    a.add_r32_r32(R12, R9)
    a.sub_r32_i32(R12, 1)               # y1
    a.mov_r32_r32(RCX, RBX)
    a.mov_r32_r32(RDX, RSI)
    a.mov_r32_r32(R8, RDI)
    a.call("rt_hline")
    a.mov_r32_r32(RCX, RBX)
    a.mov_r32_r32(RDX, RSI)
    a.mov_r32_r32(R8, R12)
    a.call("rt_hline")
    a.mov_r32_r32(RCX, RBX)
    a.mov_r32_r32(RDX, RDI)
    a.mov_r32_r32(R8, R12)
    a.call("rt_vline")
    a.mov_r32_r32(RCX, RSI)
    a.mov_r32_r32(RDX, RDI)
    a.mov_r32_r32(R8, R12)
    a.call("rt_vline")
    a.label("rt_box_done")
    a.pop_r64(R12)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 11) rt_line(ecx=x0, edx=y0, r8d=x1, r9d=y1) — Bresenham integer line
    a.align(16, 0x90)
    a.label("rt_line")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_ln_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 12, R9)
        a.mov_r32_i32(RDX, 4)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_ln_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.push_r64(R12)
    a.push_r64(R13)
    a.sub_r64_i32(RSP, 48)
    # Local stack: [rsp+0]=x0, [rsp+4]=y0, [rsp+8]=x1, [rsp+12]=y1, [rsp+16]=dx, [rsp+20]=dy, [rsp+24]=sx, [rsp+28]=sy, [rsp+32]=err
    a.mov_mem_r32(RSP, 0, RCX)
    a.mov_mem_r32(RSP, 4, RDX)
    a.mov_mem_r32(RSP, 8, R8)
    a.mov_mem_r32(RSP, 12, R9)
    # dx = abs(x1 - x0), sx = x0 < x1 ? 1 : -1
    a.mov_r32_r32(RAX, R8)
    a.sub_r32_r32(RAX, RCX)
    a.mov_r32_i32(RBX, 1)
    a.cmp_r32_i32(RAX, 0)
    a.jge("rt_ln_dxp")
    a.neg_r32(RAX)
    a.mov_r32_i32(RBX, -1)
    a.label("rt_ln_dxp")
    a.mov_mem_r32(RSP, 16, RAX)
    a.mov_mem_r32(RSP, 24, RBX)
    # dy = -abs(y1 - y0), sy = y0 < y1 ? 1 : -1
    a.mov_r32_r32(RAX, R9)
    a.sub_r32_r32(RAX, RDX)
    a.mov_r32_i32(RBX, 1)
    a.cmp_r32_i32(RAX, 0)
    a.jge("rt_ln_dyp")
    a.neg_r32(RAX)
    a.mov_r32_i32(RBX, -1)
    a.label("rt_ln_dyp")
    a.neg_r32(RAX)
    a.mov_mem_r32(RSP, 20, RAX)
    a.mov_mem_r32(RSP, 28, RBX)
    # err = dx + dy
    a.mov_r32_mem(RCX, RSP, 16)
    a.add_r32_r32(RCX, RAX)
    a.mov_mem_r32(RSP, 32, RCX)
    a.label("rt_ln_loop")
    a.mov_r32_mem(RCX, RSP, 0)
    a.mov_r32_mem(RDX, RSP, 4)
    a.call("rt_pixel")
    a.mov_r32_mem(RCX, RSP, 0)
    a.mov_r32_mem(RAX, RSP, 8)
    a.cmp_r32_r32(RCX, RAX)
    a.jne("rt_ln_step")
    a.mov_r32_mem(RDX, RSP, 4)
    a.mov_r32_mem(RAX, RSP, 12)
    a.cmp_r32_r32(RDX, RAX)
    a.je("rt_ln_done")
    a.label("rt_ln_step")
    a.mov_r32_mem(R12, RSP, 32)
    a.add_r32_r32(R12, R12)              # e2 = 2 * err
    a.mov_r32_mem(RAX, RSP, 20)          # dy (<= 0)
    a.cmp_r32_r32(R12, RAX)
    a.jl("rt_ln_chk_y")
    a.mov_r32_mem(R13, RSP, 32)
    a.add_r32_r32(R13, RAX)
    a.mov_mem_r32(RSP, 32, R13)
    a.mov_r32_mem(RAX, RSP, 0)
    a.mov_r32_mem(RBX, RSP, 24)
    a.add_r32_r32(RAX, RBX)
    a.mov_mem_r32(RSP, 0, RAX)
    a.label("rt_ln_chk_y")
    a.mov_r32_mem(RAX, RSP, 16)          # dx (>= 0)
    a.cmp_r32_r32(R12, RAX)
    a.jg("rt_ln_loop")
    a.mov_r32_mem(R13, RSP, 32)
    a.add_r32_r32(R13, RAX)
    a.mov_mem_r32(RSP, 32, R13)
    a.mov_r32_mem(RAX, RSP, 4)
    a.mov_r32_mem(RBX, RSP, 28)
    a.add_r32_r32(RAX, RBX)
    a.mov_mem_r32(RSP, 4, RAX)
    a.jmp("rt_ln_loop")
    a.label("rt_ln_done")
    a.add_r64_i32(RSP, 48)
    a.pop_r64(R13)
    a.pop_r64(R12)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 12) rt_circle(ecx=cx, edx=cy, r8d=r, r9d=filled)
    a.align(16, 0x90)
    a.label("rt_circle")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_ci_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RCX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R8)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 12, R9)
        a.mov_r32_i32(RDX, 6)
        a.xor_r32_r32(R9, R9)
        a.jmp("rt_jit_draw")
        a.label("rt_ci_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.push_r64(R12)
    a.push_r64(R13)
    a.sub_r64_i32(RSP, 32)
    # [rsp+0]=cx, [rsp+4]=cy, [rsp+8]=r, [rsp+12]=filled
    a.cmp_r32_i32(R8, 0)
    a.jge("rt_cir_ok")
    a.jmp("rt_cir_done")
    a.label("rt_cir_ok")
    a.mov_mem_r32(RSP, 0, RCX)
    a.mov_mem_r32(RSP, 4, RDX)
    a.mov_mem_r32(RSP, 8, R8)
    a.mov_mem_r32(RSP, 12, R9)
    a.test_r32_r32(R9, R9)
    a.je("rt_cir_outline")
    # Filled disc: for dy = -r..r, dx = -r..r if dx^2+dy^2 <= r^2: pixel(cx+dx, cy+dy)
    a.mov_r32_r32(R12, R8)
    a.imul_r32_r32(R12, R8)              # r^2
    a.mov_mem_r32(RSP, 16, R12)
    a.mov_r32_r32(RBX, R8)
    a.neg_r32(RBX)                       # dy = -r
    a.label("rt_disc_y")
    a.mov_r32_mem(RAX, RSP, 8)
    a.cmp_r32_r32(RBX, RAX)
    a.jg("rt_cir_done")
    a.mov_r32_r32(RSI, RAX)
    a.neg_r32(RSI)                       # dx = -r
    a.label("rt_disc_x")
    a.mov_r32_mem(RAX, RSP, 8)
    a.cmp_r32_r32(RSI, RAX)
    a.jg("rt_disc_ny")
    a.mov_r32_r32(RAX, RSI)
    a.imul_r32_r32(RAX, RSI)
    a.mov_r32_r32(R13, RBX)
    a.imul_r32_r32(R13, RBX)
    a.add_r32_r32(RAX, R13)
    a.cmp_r32_r32(RAX, R12)
    a.jg("rt_disc_nx")
    a.mov_r32_mem(RCX, RSP, 0)
    a.add_r32_r32(RCX, RSI)
    a.mov_r32_mem(RDX, RSP, 4)
    a.add_r32_r32(RDX, RBX)
    a.call("rt_pixel")
    a.label("rt_disc_nx")
    a.add_r32_i32(RSI, 1)
    a.jmp("rt_disc_x")
    a.label("rt_disc_ny")
    a.add_r32_i32(RBX, 1)
    a.jmp("rt_disc_y")

    # Outline midpoint Bresenham circle: x=r, y=0, err=1-x
    a.label("rt_cir_outline")
    a.mov_r32_r32(RBX, R8)               # x = r
    a.xor_r32_r32(RSI, RSI)              # y = 0
    a.mov_r32_i32(R12, 1)
    a.sub_r32_r32(R12, RBX)              # err = 1 - r
    a.label("rt_out_loop")
    a.cmp_r32_r32(RBX, RSI)
    a.jl("rt_cir_done")
    # 8 symmetric points
    for sx_reg, sx_neg, sy_reg, sy_neg in [
        (RBX, False, RSI, False), (RSI, False, RBX, False),
        (RBX, True, RSI, False),  (RSI, True, RBX, False),
        (RBX, True, RSI, True),   (RSI, True, RBX, True),
        (RBX, False, RSI, True),  (RSI, False, RBX, True),
    ]:
        a.mov_r32_mem(RCX, RSP, 0)
        if sx_neg:
            a.sub_r32_r32(RCX, sx_reg)
        else:
            a.add_r32_r32(RCX, sx_reg)
        a.mov_r32_mem(RDX, RSP, 4)
        if sy_neg:
            a.sub_r32_r32(RDX, sy_reg)
        else:
            a.add_r32_r32(RDX, sy_reg)
        a.call("rt_pixel")
    a.add_r32_i32(RSI, 1)
    a.cmp_r32_i32(R12, 0)
    a.jge("rt_out_ege")
    # err += 2*y + 1
    a.mov_r32_r32(RAX, RSI)
    a.add_r32_r32(RAX, RAX)
    a.add_r32_i32(RAX, 1)
    a.add_r32_r32(R12, RAX)
    a.jmp("rt_out_loop")
    a.label("rt_out_ege")
    a.sub_r32_i32(RBX, 1)
    a.mov_r32_r32(RAX, RSI)
    a.sub_r32_r32(RAX, RBX)
    a.add_r32_r32(RAX, RAX)
    a.add_r32_i32(RAX, 1)
    a.add_r32_r32(R12, RAX)
    a.jmp("rt_out_loop")

    a.label("rt_cir_done")
    a.add_r64_i32(RSP, 32)
    a.pop_r64(R13)
    a.pop_r64(R12)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 13) rt_wprint_str(rcx=str_ptr, edx=has_xy, r8d=x, r9d=y) — 5x7 bitmap text
    a.align(16, 0x90)
    a.label("rt_wprint_str")
    if not is_pe_exe:
        a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_wp_native")
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RDX)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, R8)
        a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, R9)
        a.mov_r64_r64(R9, RCX)
        a.mov_r32_i32(RDX, 1)
        a.jmp("rt_jit_draw")
        a.label("rt_wp_native")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.push_r64(R12)
    a.push_r64(R13)
    a.sub_r64_i32(RSP, 32)
    a.mov_r64_r64(RBX, RCX)              # str_ptr
    a.test_r32_r32(RDX, RDX)
    a.jne("rt_wp_hasxy")
    a.mov_r32_mem(R8, R15, OFF_TEXT_X)
    a.mov_r32_mem(R9, R15, OFF_TEXT_Y)
    a.label("rt_wp_hasxy")
    a.mov_mem_r32(RSP, 0, R8)            # cx
    a.mov_mem_r32(RSP, 4, R9)            # cy
    a.mov_mem_r32(RSP, 8, RDX)           # has_xy
    a.label("rt_wp_char")
    a.movzx_r32_mem8(RAX, RBX, 0)
    a.test_r32_r32(RAX, RAX)
    a.je("rt_wp_done")
    # Convert ASCII to font index: if 'a'..'z', -= 32; then index -= 32, clamp [0..63]
    a.cmp_r32_i32(RAX, 97)
    a.jl("rt_wp_noup")
    a.cmp_r32_i32(RAX, 122)
    a.jg("rt_wp_noup")
    a.sub_r32_i32(RAX, 32)
    a.label("rt_wp_noup")
    a.sub_r32_i32(RAX, 32)
    a.cmp_r32_i32(RAX, 0)
    a.jge("rt_wp_cl0")
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_wp_cl0")
    a.cmp_r32_i32(RAX, 63)
    a.jle("rt_wp_cl63")
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_wp_cl63")
    # glyph_ptr = DATA_FONT_5X7 + idx * 5 -> RSI
    a.imul_r32_r32_i32(RAX, RAX, 5)
    a.lea_r64_rip(RSI, "DATA_FONT_5X7")
    # Note: zero-extended EAX added to RSI via 64-bit add
    a._emit_rex(1, RAX, 0, RSI)
    a.u8(0x01)
    a._modrm_reg_reg(RAX, RSI)
    a.xor_r32_r32(R12, R12)              # col = 0..4
    a.label("rt_wp_col")
    a.cmp_r32_i32(R12, 5)
    a.jge("rt_wp_nextc")
    a.movzx_r32_mem8_idx1(R13, RSI, R12, 0)  # column bits
    a.xor_r32_r32(RDI, RDI)              # row = 0..6
    a.label("rt_wp_row")
    a.cmp_r32_i32(RDI, 7)
    a.jge("rt_wp_col_n")
    a.mov_r32_r32(RAX, R13)
    a.and_r32_i32(RAX, 1)
    a.je("rt_wp_row_n")
    a.mov_r32_mem(RCX, RSP, 0)
    a.add_r32_r32(RCX, R12)
    a.mov_r32_mem(RDX, RSP, 4)
    a.add_r32_r32(RDX, RDI)
    a.call("rt_pixel")
    a.label("rt_wp_row_n")
    a.shr_r32_i8(R13, 1)
    a.add_r32_i32(RDI, 1)
    a.jmp("rt_wp_row")
    a.label("rt_wp_col_n")
    a.add_r32_i32(R12, 1)
    a.jmp("rt_wp_col")
    a.label("rt_wp_nextc")
    a.mov_r32_mem(RAX, RSP, 0)
    a.add_r32_i32(RAX, 6)
    a.mov_mem_r32(RSP, 0, RAX)
    a.add_r64_i32(RBX, 1)
    a.jmp("rt_wp_char")
    a.label("rt_wp_done")
    # If !has_xy: advance cursor text_y += 9 (wrapping text_x=2 if overflow)
    a.mov_r32_mem(RDX, RSP, 8)
    a.test_r32_r32(RDX, RDX)
    a.jne("rt_wp_ret")
    a.mov_r32_mem(RAX, R15, OFF_TEXT_Y)
    a.add_r32_i32(RAX, 9)
    a.mov_r32_mem(RCX, R15, OFF_DISP_H)
    a.sub_r32_i32(RCX, 8)
    a.cmp_r32_r32(RAX, RCX)
    a.jle("rt_wp_sy")
    a.mov_r32_i32(RAX, 2)
    a.label("rt_wp_sy")
    a.mov_mem_r32(R15, OFF_TEXT_Y, RAX)
    a.label("rt_wp_ret")
    a.add_r64_i32(RSP, 32)
    a.pop_r64(R13)
    a.pop_r64(R12)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 14) rt_fmt_float(xmm0 -> writes null-terminated ASCII into R15+OFF_TEXT_BUF, returns len in RAX)
    a.align(16, 0x90)
    a.label("rt_fmt_float")
    a.push_r64(RBX)
    a.push_r64(RSI)
    a.push_r64(RDI)
    a.sub_r64_i32(RSP, 48)
    a.lea_r64_mem(RDI, R15, OFF_TEXT_BUF)
    a.movd_r32_xmm(RAX, XMM0)
    # Check sign bit
    a.test_r32_i32(RAX, 0x80000000)
    a.je("rt_ff_pos")
    # Check if -0.0f (0x80000000)
    a.cmp_r32_i32(RAX, -2147483648)
    a.je("rt_ff_pos")
    a.mov_mem8_i8(RDI, 0, ord("-"))
    a.add_r64_i32(RDI, 1)
    a.mov_r32_i32(RCX, 0x7FFFFFFF)
    a.movd_xmm_r32(XMM1, RCX)
    a.andps(XMM0, XMM1)
    a.label("rt_ff_pos")
    # int_part in RBX, frac*1000+0.5 in R12? Let's use RSI/RBX
    a.cvttss2si(RBX, XMM0)               # int_part
    a.cvtsi2ss(XMM1, RBX)
    a.movss_xmm_xmm(XMM2, XMM0)
    a.subss(XMM2, XMM1)                  # frac
    a.mov_xmm_f32(XMM3, 1000.0)
    a.mulss(XMM2, XMM3)
    a.mov_xmm_f32(XMM3, 0.5)
    a.addss(XMM2, XMM3)
    a.cvttss2si(RSI, XMM2)               # millis (0..1000)
    a.cmp_r32_i32(RSI, 1000)
    a.jl("rt_ff_noc")
    a.add_r32_i32(RBX, 1)
    a.xor_r32_r32(RSI, RSI)
    a.label("rt_ff_noc")
    # Format integer RBX onto stack temp [rsp+0..31] backwards
    a.xor_r32_r32(RCX, RCX)              # digit count
    a.mov_r32_r32(RAX, RBX)
    a.mov_r32_i32(R8, 10)
    a.label("rt_ff_dloop")
    a.xor_r32_r32(RDX, RDX)
    a.idiv_r32(R8)
    a.add_r32_i32(RDX, ord("0"))
    a.mov_r64_r64(R9, RSP)
    a._emit_rex(1, RCX, 0, R9)
    a.u8(0x01)
    a._modrm_reg_reg(RCX, R9)
    a.mov_mem8_r8(R9, 0, RDX)
    a.add_r32_i32(RCX, 1)
    a.test_r32_r32(RAX, RAX)
    a.jne("rt_ff_dloop")
    a.label("rt_ff_rev")
    a.sub_r32_i32(RCX, 1)
    a.mov_r64_r64(R9, RSP)
    a._emit_rex(1, RCX, 0, R9)
    a.u8(0x01)
    a._modrm_reg_reg(RCX, R9)
    a.movzx_r32_mem8(RAX, R9, 0)
    a.mov_mem8_r8(RDI, 0, RAX)
    a.add_r64_i32(RDI, 1)
    a.test_r32_r32(RCX, RCX)
    a.jne("rt_ff_rev")
    # If RSI > 0: append '.' + 3 fractional digits
    a.test_r32_r32(RSI, RSI)
    a.je("rt_ff_term")
    a.mov_mem8_i8(RDI, 0, ord("."))
    a.add_r64_i32(RDI, 1)
    a.mov_r32_r32(RAX, RSI)
    a.xor_r32_r32(RDX, RDX)
    a.mov_r32_i32(R8, 100)
    a.idiv_r32(R8)
    a.add_r32_i32(RAX, ord("0"))
    a.mov_mem8_r8(RDI, 0, RAX)
    a.mov_r32_r32(RAX, RDX)
    a.xor_r32_r32(RDX, RDX)
    a.mov_r32_i32(R8, 10)
    a.idiv_r32(R8)
    a.add_r32_i32(RAX, ord("0"))
    a.mov_mem8_r8(RDI, 1, RAX)
    a.add_r32_i32(RDX, ord("0"))
    a.mov_mem8_r8(RDI, 2, RDX)
    a.add_r64_i32(RDI, 3)
    a.label("rt_ff_term")
    a.mov_mem8_i8(RDI, 0, 0)
    a.lea_r64_mem(RAX, R15, OFF_TEXT_BUF)
    a.mov_r64_r64(RCX, RDI)
    a._emit_rex(1, RAX, 0, RCX)
    a.u8(0x29)
    a._modrm_reg_reg(RAX, RCX)
    a.mov_r64_r64(RAX, RCX)
    a.add_r64_i32(RSP, 48)
    a.pop_r64(RDI)
    a.pop_r64(RSI)
    a.pop_r64(RBX)
    a.ret()

    # 15) rt_print_str(rcx=str_ptr)
    a.align(16, 0x90)
    a.label("rt_print_str")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_r64_r64(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_PRINT_STR)
        a.call_reg(RAX)
        leave_aligned()
    else:
        enter_aligned(0x50)
        a.push_r64(RBX)
        a.push_r64(RSI)
        a.mov_r64_r64(RBX, RCX)
        a.xor_r32_r32(RSI, RSI)
        a.lea_r64_mem(R8, R15, OFF_TEXT_BUF)
        a.label("rt_ps_cpy")
        a.movzx_r32_mem8(RAX, RBX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_ps_nl")
        a.mov_r64_r64(R9, R8)
        a._emit_rex(1, RSI, 0, R9)
        a.u8(0x01)
        a._modrm_reg_reg(RSI, R9)
        a.mov_mem8_r8(R9, 0, RAX)
        a.add_r64_i32(RBX, 1)
        a.add_r32_i32(RSI, 1)
        a.cmp_r32_i32(RSI, 120)
        a.jl("rt_ps_cpy")
        a.label("rt_ps_nl")
        a.mov_r64_r64(R9, R8)
        a._emit_rex(1, RSI, 0, R9)
        a.u8(0x01)
        a._modrm_reg_reg(RSI, R9)
        a.mov_mem8_i8(R9, 0, 10)
        a.mov_mem8_i8(R9, 1, 0)
        a.mov_r32_r32(R10, RSI)
        a.add_r32_i32(R10, 1)
        a.mov_r64_mem(RCX, R15, OFF_STDOUT)
        a.test_r32_r32(RCX, RCX)
        a.je("rt_ps_win")
        a.mov_r64_r64(RDX, R8)
        a.mov_r32_r32(R8, R10)
        a.lea_r64_mem(R9, R15, OFF_WIN_WRITTEN)
        a.mov_mem64_i32(RSP, 0x20, 0)
        a.call_rip("IAT_WriteFile")
        a.label("rt_ps_win")
        a.mov_r64_mem(RCX, R15, OFF_HWND)
        a.test_r32_r32(RCX, RCX)
        a.je("rt_ps_done")
        a.lea_r64_mem(RDX, R15, OFF_TEXT_BUF)
        a.call_rip("IAT_SetWindowTextA")
        a.label("rt_ps_done")
        a.mov_mem32_i32(R15, OFF_SCREEN_TARGET, 3)
        a.pop_r64(RSI)
        a.pop_r64(RBX)
        leave_aligned()

    # 16) rt_print_num(xmm0)
    a.align(16, 0x90)
    a.label("rt_print_num")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.movss_xmm_xmm(XMM1, XMM0)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_PRINT_NUM)
        a.call_reg(RAX)
        leave_aligned()
    else:
        enter_aligned(0x40)
        a.call("rt_fmt_float")
        a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
        a.call("rt_print_str")
        leave_aligned()

    # 17) rt_flush_u()
    a.align(16, 0x90)
    a.label("rt_flush_u")
    a.mov_r32_mem(RAX, R15, OFF_FLUSH_COUNT)
    a.add_r32_i32(RAX, 1)
    a.mov_mem_r32(R15, OFF_FLUSH_COUNT, RAX)
    if not is_pe_exe:
        enter_aligned(0x40)
        save_xmm_regs()
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RDX, R15, OFF_FB_PTR)
        a.mov_r32_mem(R8, R15, OFF_DISP_W)
        a.mov_r32_mem(R9, R15, OFF_DISP_H)
        a.mov_r64_mem(RAX, R15, OFF_JIT_FLUSH_FN)
        a.call_reg(RAX)
        load_xmm_regs()
        a.call("rt_update_dt")
        a.mov_r64_r64(RSP, RBP)
        a.pop_r64(RBP)
        a.mov_r32_mem(RAX, R15, OFF_QUIT_FLAG)
        a.test_r32_r32(RAX, RAX)
        a.jne("jit_exit_clean")
        a.mov_r32_mem(RAX, R15, OFF_FLUSH_COUNT)
        a.mov_r32_mem(RCX, R15, OFF_MAX_FLUSHES)
        a.test_r32_r32(RCX, RCX)
        a.jle("rt_fl_jit_irq")
        a.cmp_r32_r32(RAX, RCX)
        a.jl("rt_fl_jit_irq")
        a.jmp("jit_exit_clean")
        a.label("rt_fl_jit_irq")
        a.mov_r32_mem(RAX, R15, OFF_PREV_F1)
        a.cmp_r32_i32(RAX, 2)
        a.jne("rt_fl_jit_ret")
        a.mov_mem32_i32(R15, OFF_PREV_F1, 0)
        a.mov_r64_mem(RAX, R15, OFF_ISR0_ADDR)
        a.test_r64_r64(RAX, RAX)
        a.je("rt_fl_jit_ret")
        a.call_reg(RAX)
        a.label("rt_fl_jit_ret")
        a.jmp("rt_check_timers")
    else:
        enter_aligned(0x80)
        a.call("rt_ensure_window")
        a.call("rt_pump_events")
        a.call("rt_update_dt")
        a.lea_r64_mem(R8, R15, OFF_WIN_BMI)
        a.mov_mem32_i32(R8, 0, 40)
        a.mov_r32_mem(RAX, R15, OFF_DISP_W)
        a.mov_mem_r32(R8, 4, RAX)
        a.mov_r32_mem(RDX, R15, OFF_DISP_H)
        a.neg_r32(RDX)
        a.mov_mem_r32(R8, 8, RDX)
        a.mov_mem32_i32(R8, 12, (32 << 16) | 1)
        a.mov_mem32_i32(R8, 16, 0)
        for off in range(20, 40, 4):
            a.mov_mem32_i32(R8, off, 0)
        a.mov_r64_mem(RCX, R15, OFF_HWND)
        a.call_rip("IAT_GetDC")
        a.test_r32_r32(RAX, RAX)
        a.je("rt_fl_done")
        a.push_r64(RAX)
        a.sub_r64_i32(RSP, 8)
        a.mov_r64_r64(RCX, RAX)
        a.xor_r32_r32(RDX, RDX)
        a.xor_r32_r32(R8, R8)
        a.mov_r32_i32(R9, 640)
        a.mov_mem64_i32(RSP, 0x20, 480)
        a.mov_mem64_i32(RSP, 0x28, 0)
        a.mov_mem64_i32(RSP, 0x30, 0)
        a.mov_r32_mem(R10, R15, OFF_DISP_W)
        a.mov_mem_r64(RSP, 0x38, R10)
        a.mov_r32_mem(R11, R15, OFF_DISP_H)
        a.mov_mem_r64(RSP, 0x40, R11)
        a.mov_r64_mem(R10, R15, OFF_FB_PTR)
        a.mov_mem_r64(RSP, 0x48, R10)
        a.lea_r64_mem(R11, R15, OFF_WIN_BMI)
        a.mov_mem_r64(RSP, 0x50, R11)
        a.mov_mem64_i32(RSP, 0x58, 0)
        a.mov_mem64_i32(RSP, 0x60, 0x00CC0020)
        a.call_rip("IAT_StretchDIBits")
        a.add_r64_i32(RSP, 8)
        a.pop_r64(RDX)
        a.mov_r64_mem(RCX, R15, OFF_HWND)
        a.call_rip("IAT_ReleaseDC")
        a.label("rt_fl_done")
        a.mov_r64_r64(RSP, RBP)
        a.pop_r64(RBP)
        a.jmp("rt_check_timers")

    # 18) rt_delay_ms(ecx=ms) — non-blocking timer-polling wait
    a.align(16, 0x90)
    a.label("rt_delay_ms")
    a.cmp_r32_i32(RCX, 0)
    a.jg("rt_dl_go")
    a.jmp("rt_check_timers")
    a.label("rt_dl_go")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_r32_mem(RAX, R15, OFF_TIMERS_ACTIVE)
        a.test_r32_r32(RAX, RAX)
        a.jg("rt_dl_jchunked")
        save_xmm_regs()
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_DELAY_FN)
        a.call_reg(RAX)
        load_xmm_regs()
        leave_aligned()
        a.label("rt_dl_jchunked")
        a.mov_mem_r32(RSP, 0x20, RCX)
        a.label("rt_dl_jloop")
        a.mov_r32_mem(RAX, R15, OFF_QUIT_FLAG)
        a.test_r32_r32(RAX, RAX)
        a.jne("rt_dl_jdone")
        a.mov_r32_mem(RCX, RSP, 0x20)
        a.cmp_r32_i32(RCX, 0)
        a.jle("rt_dl_jdone")
        a.cmp_r32_i32(RCX, 10)
        a.jle("rt_dl_jsl")
        a.mov_r32_i32(RCX, 10)
        a.label("rt_dl_jsl")
        a.mov_r32_mem(RAX, RSP, 0x20)
        a.sub_r32_r32(RAX, RCX)
        a.mov_mem_r32(RSP, 0x20, RAX)
        save_xmm_regs()
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_DELAY_FN)
        a.call_reg(RAX)
        load_xmm_regs()
        a.call("rt_check_timers")
        a.jmp("rt_dl_jloop")
        a.label("rt_dl_jdone")
        leave_aligned()
    else:
        enter_aligned(0x40)
        a.push_r64(RBX)
        a.sub_r64_i32(RSP, 8)
        a.mov_r32_r32(RBX, RCX)
        a.label("rt_dl_loop")
        a.cmp_r32_i32(RBX, 0)
        a.jle("rt_dl_done")
        a.mov_r32_r32(RCX, RBX)
        a.cmp_r32_i32(RCX, 10)
        a.jle("rt_dl_sl")
        a.mov_r32_i32(RCX, 10)
        a.label("rt_dl_sl")
        a.sub_r32_r32(RBX, RCX)
        a.call_rip("IAT_Sleep")
        a.call("rt_pump_events")
        a.call("rt_check_timers")
        a.jmp("rt_dl_loop")
        a.label("rt_dl_done")
        a.add_r64_i32(RSP, 8)
        a.pop_r64(RBX)
        leave_aligned()

    # 19) rt_get_time_ms() -> EAX elapsed ms since startup
    a.align(16, 0x90)
    a.label("rt_get_time_ms")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_TIME_FN)
        a.call_reg(RAX)
        leave_aligned()
    else:
        enter_aligned(0x40)
        a.call_rip("IAT_GetTickCount64")
        a.mov_r64_mem(RCX, R15, OFF_START_MS)
        a._emit_rex(1, RCX, 0, RAX)
        a.u8(0x29)
        a._modrm_reg_reg(RCX, RAX)
        leave_aligned()

    # 20) rt_key_pressed(ecx=ucat_key) -> EAX (0 or 1)
    a.align(16, 0x90)
    a.label("rt_key_pressed")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_KEY_FN)
        a.call_reg(RAX)
        leave_aligned()
    else:
        enter_aligned(0x40)
        a.push_r64(RBX)
        a.push_r64(RSI)
        a.mov_r32_r32(RBX, RCX)
        a.cmp_r32_i32(RBX, 255)
        a.je("rt_kp_any")
        a.and_r32_i32(RBX, 255)
        a.lea_r64_rip(RSI, "DATA_VK_MAP")
        a.movzx_r32_mem8_idx1(RCX, RSI, RBX, 0)
        a.test_r32_r32(RCX, RCX)
        a.je("rt_kp_zero")
        a.call_rip("IAT_GetAsyncKeyState")
        a.test_r32_i32(RAX, 0x8000)
        a.je("rt_kp_zero")
        a.mov_mem_r32(R15, OFF_LAST_KEY, RBX)
        a.mov_r32_i32(RAX, 1)
        a.jmp("rt_kp_done")
        a.label("rt_kp_any")
        a.mov_r32_i32(RBX, 1)
        a.lea_r64_rip(RSI, "DATA_VK_MAP")
        a.label("rt_kp_any_lp")
        a.cmp_r32_i32(RBX, 128)
        a.jge("rt_kp_zero")
        a.movzx_r32_mem8_idx1(RCX, RSI, RBX, 0)
        a.test_r32_r32(RCX, RCX)
        a.je("rt_kp_any_nx")
        a.call_rip("IAT_GetAsyncKeyState")
        a.test_r32_i32(RAX, 0x8000)
        a.je("rt_kp_any_nx")
        a.mov_mem_r32(R15, OFF_LAST_KEY, RBX)
        a.mov_r32_i32(RAX, 1)
        a.jmp("rt_kp_done")
        a.label("rt_kp_any_nx")
        a.add_r32_i32(RBX, 1)
        a.jmp("rt_kp_any_lp")
        a.label("rt_kp_zero")
        a.xor_r32_r32(RAX, RAX)
        a.label("rt_kp_done")
        a.pop_r64(RSI)
        a.pop_r64(RBX)
        leave_aligned()

    # 21) rt_update_mouse() -> refreshes OFF_MOUSE_X / OFF_MOUSE_Y
    a.align(16, 0x90)
    a.label("rt_update_mouse")
    if not is_pe_exe:
        a.ret()
    else:
        a.mov_r64_mem(RAX, R15, OFF_HWND)
        a.test_r32_r32(RAX, RAX)
        a.jne("rt_ms_go")
        a.ret()
        a.label("rt_ms_go")
        enter_aligned(0x40)
        a.lea_r64_mem(RCX, R15, OFF_WIN_PT)
        a.call_rip("IAT_GetCursorPos")
        a.mov_r64_mem(RCX, R15, OFF_HWND)
        a.lea_r64_mem(RDX, R15, OFF_WIN_PT)
        a.call_rip("IAT_ScreenToClient")
        a.mov_r32_mem(RAX, R15, OFF_WIN_PT)
        a.mov_r32_mem(RCX, R15, OFF_DISP_W)
        a.imul_r32_r32(RAX, RCX)
        a.cdq()
        a.mov_r32_i32(R8, 640)
        a.idiv_r32(R8)
        a.cmp_r32_i32(RAX, 0)
        a.jge("rt_ms_x0")
        a.xor_r32_r32(RAX, RAX)
        a.label("rt_ms_x0")
        a.sub_r32_i32(RCX, 1)
        a.cmp_r32_r32(RAX, RCX)
        a.jle("rt_ms_x1")
        a.mov_r32_r32(RAX, RCX)
        a.label("rt_ms_x1")
        a.mov_mem_r32(R15, OFF_MOUSE_X, RAX)
        a.mov_r32_mem(RAX, R15, OFF_WIN_PT + 4)
        a.mov_r32_mem(RCX, R15, OFF_DISP_H)
        a.imul_r32_r32(RAX, RCX)
        a.cdq()
        a.mov_r32_i32(R8, 480)
        a.idiv_r32(R8)
        a.cmp_r32_i32(RAX, 0)
        a.jge("rt_ms_y0")
        a.xor_r32_r32(RAX, RAX)
        a.label("rt_ms_y0")
        a.sub_r32_i32(RCX, 1)
        a.cmp_r32_r32(RAX, RCX)
        a.jle("rt_ms_y1")
        a.mov_r32_r32(RAX, RCX)
        a.label("rt_ms_y1")
        a.mov_mem_r32(R15, OFF_MOUSE_Y, RAX)
        leave_aligned()

    # 22) rt_sound(ecx=mode, edx=a, r8d=b, r9d=c)
    a.align(16, 0x90)
    a.label("rt_sound")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_mem_r32(RSP, 0x20, R9)
        a.mov_r32_r32(R9, R8)
        a.mov_r32_r32(R8, RDX)
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_SOUND_FN)
        a.call_reg(RAX)
        leave_aligned()
    else:
        enter_aligned(0x40)
        a.cmp_r32_i32(RCX, 0)
        a.jne("rt_snd_tone")
        if sfx_wav_labels:
            for sid in range(1, 9):
                lbl = sfx_wav_labels.get(sid)
                if not lbl:
                    continue
                a.cmp_r32_i32(RDX, sid)
                a.jne(f"rt_snd_n{sid}")
                a.lea_r64_rip(RCX, lbl)
                a.xor_r32_r32(RDX, RDX)
                a.mov_r32_i32(R8, 0x0005)
                a.call_rip("IAT_PlaySoundA")
                a.jmp("rt_snd_done")
                a.label(f"rt_snd_n{sid}")
        a.jmp("rt_snd_done")
        a.label("rt_snd_tone")
        a.cmp_r32_i32(RDX, 37)
        a.jl("rt_snd_done")
        a.cmp_r32_i32(RDX, 32767)
        a.jg("rt_snd_done")
        a.cmp_r32_i32(R8, 1)
        a.jl("rt_snd_done")
        a.cmp_r32_i32(R8, 120)
        a.jle("rt_snd_bp")
        a.mov_r32_i32(R8, 120)
        a.label("rt_snd_bp")
        a.mov_r32_r32(RCX, RDX)
        a.mov_r32_r32(RDX, R8)
        a.call_rip("IAT_Beep")
        a.label("rt_snd_done")
        leave_aligned()

    # 23) rt_rand(xmm0=max) -> xmm0 random float
    a.align(16, 0x90)
    a.label("rt_rand")
    a.mov_r32_mem(RAX, R15, OFF_RNG_STATE)
    a.test_r32_r32(RAX, RAX)
    a.jne("rt_rn_nz")
    a.mov_r32_i32(RAX, 0x13579BDF)
    a.label("rt_rn_nz")
    a.xor_r32_shl_r32(RAX, RCX, 13)
    a.xor_r32_shr_r32(RAX, RCX, 17)
    a.xor_r32_shl_r32(RAX, RCX, 5)
    a.mov_mem_r32(R15, OFF_RNG_STATE, RAX)
    a.cvttss2si(RCX, XMM0)               # lim = (int)max
    a.cmp_r32_i32(RCX, 1)
    a.jl("rt_rn_unit")
    # Unsigned EAX % ECX
    a.xor_r32_r32(RDX, RDX)
    a._emit_rex(0, 0, 0, RCX)
    a.u8(0xF7)
    a._modrm_reg_reg(6, RCX)             # div ecx (unsigned)
    a.cvtsi2ss(XMM0, RDX)
    a.ret()
    a.label("rt_rn_unit")
    a.and_r32_i32(RAX, 0xFFFF)
    a.cvtsi2ss(XMM0, RAX)
    a.mov_xmm_f32(XMM1, 1.0 / 65536.0)
    a.mulss(XMM0, XMM1)
    a.ret()

    # 24) rt_update_dt() — compute frame #dt (ms) cleanly preserving XMM12..15
    a.align(16, 0x90)
    a.label("rt_update_dt")
    enter_aligned(0x40)
    save_xmm_regs()
    a.call("rt_get_time_ms")
    load_xmm_regs()
    a.mov_r32_mem(RCX, R15, OFF_FLUSH_COUNT)
    a.cmp_r32_i32(RCX, 1)
    a.jg("rt_dt_sub")
    a.xor_r32_r32(RDX, RDX)
    a.jmp("rt_dt_st")
    a.label("rt_dt_sub")
    a.mov_r32_r32(RDX, RAX)
    a.mov_r32_mem(RCX, R15, OFF_PREV_FLUSH_MS)
    a.sub_r32_r32(RDX, RCX)
    a.cmp_r32_i32(RDX, 0)
    a.jge("rt_dt_st")
    a.xor_r32_r32(RDX, RDX)
    a.label("rt_dt_st")
    a.mov_mem_r32(R15, OFF_PREV_FLUSH_MS, RAX)
    a.cvtsi2ss(XMM0, RDX)
    a.movss_mem_xmm(R15, OFF_FRAME_DT_MS, XMM0)
    leave_aligned()

    # 25) rt_arm_timer(rcx=target_addr, edx=delay_ms, r8d=is_call, r9d=repeat) -> eax
    a.align(16, 0x90)
    a.label("rt_arm_timer")
    enter_aligned(0x50)
    a.mov_mem_r64(RSP, 0x20, RCX)
    a.mov_mem_r32(RSP, 0x28, RDX)
    a.mov_mem_r32(RSP, 0x2C, R8)
    a.mov_mem_r32(RSP, 0x30, R9)
    save_xmm_regs()
    a.call("rt_get_time_ms")
    load_xmm_regs()
    a.mov_r32_mem(RDX, RSP, 0x28)
    a.cmp_r32_i32(RDX, 0)
    a.jge("rt_at_d0")
    a.xor_r32_r32(RDX, RDX)
    a.label("rt_at_d0")
    a.mov_r32_mem(R9, RSP, 0x30)
    a.test_r32_r32(R9, R9)
    a.je("rt_at_d1")
    a.cmp_r32_i32(RDX, 1)
    a.jge("rt_at_d1")
    a.mov_r32_i32(RDX, 1)
    a.label("rt_at_d1")
    a.mov_mem_r32(RSP, 0x28, RDX)
    a.add_r32_r32(RAX, RDX)
    a.mov_mem_r32(RSP, 0x34, RAX)        # fire_ms
    a.mov_r64_mem(RCX, RSP, 0x20)        # target_addr
    # Pass 1: update existing active slot with same target_addr
    a.xor_r32_r32(R8, R8)
    a.lea_r64_mem(R9, R15, OFF_TIMERS)
    a.label("rt_at_p1")
    a.cmp_r32_i32(R8, RT_MAX_TIMERS)
    a.jge("rt_at_p2_init")
    a.movzx_r32_mem8(RAX, R9, 13)
    a.test_r32_r32(RAX, RAX)
    a.je("rt_at_p1_nx")
    a.mov_r64_mem(RDX, R9, 0)
    a.cmp_r64_r64(RDX, RCX)
    a.je("rt_at_write_exist")
    a.label("rt_at_p1_nx")
    a.add_r64_i32(R9, 16)
    a.add_r32_i32(R8, 1)
    a.jmp("rt_at_p1")
    a.label("rt_at_p2_init")
    # Pass 2: claim first inactive slot
    a.xor_r32_r32(R8, R8)
    a.lea_r64_mem(R9, R15, OFF_TIMERS)
    a.label("rt_at_p2")
    a.cmp_r32_i32(R8, RT_MAX_TIMERS)
    a.jge("rt_at_full")
    a.movzx_r32_mem8(RAX, R9, 13)
    a.test_r32_r32(RAX, RAX)
    a.je("rt_at_write_new")
    a.add_r64_i32(R9, 16)
    a.add_r32_i32(R8, 1)
    a.jmp("rt_at_p2")
    a.label("rt_at_write_new")
    a.mov_r32_mem(RAX, R15, OFF_TIMERS_ACTIVE)
    a.add_r32_i32(RAX, 1)
    a.mov_mem_r32(R15, OFF_TIMERS_ACTIVE, RAX)
    a.label("rt_at_write_exist")
    a.mov_mem_r64(R9, 0, RCX)
    a.mov_r32_mem(RAX, RSP, 0x34)
    a.mov_mem_r32(R9, 8, RAX)
    a.mov_r32_mem(RAX, RSP, 0x2C)
    a.mov_mem8_r8(R9, 12, RAX)
    a.mov_mem8_i8(R9, 13, 1)
    a.mov_r32_mem(RAX, RSP, 0x30)
    a.mov_mem8_r8(R9, 14, RAX)
    a.mov_r32_mem(RDX, RSP, 0x28)
    a.mov_idx4_r32(R15, R8, OFF_TIMER_PERIODS, RDX)
    a.mov_r32_i32(RAX, 1)
    leave_aligned()
    a.label("rt_at_full")
    a.xor_r32_r32(RAX, RAX)
    leave_aligned()

    # 26) rt_cancel_timer(rcx=target_addr) -> eax (1 if stopped, 0 otherwise)
    a.align(16, 0x90)
    a.label("rt_cancel_timer")
    a.xor_r32_r32(RAX, RAX)
    a.xor_r32_r32(R8, R8)
    a.lea_r64_mem(R9, R15, OFF_TIMERS)
    a.label("rt_ct_lp")
    a.cmp_r32_i32(R8, RT_MAX_TIMERS)
    a.jge("rt_ct_done")
    a.movzx_r32_mem8(RDX, R9, 13)
    a.test_r32_r32(RDX, RDX)
    a.je("rt_ct_nx")
    a.mov_r64_mem(RDX, R9, 0)
    a.cmp_r64_r64(RDX, RCX)
    a.jne("rt_ct_nx")
    a.mov_mem8_i8(R9, 13, 0)
    a.mov_mem8_i8(R9, 14, 0)
    a.mov_r32_mem(R10, R15, OFF_TIMERS_ACTIVE)
    a.sub_r32_i32(R10, 1)
    a.cmp_r32_i32(R10, 0)
    a.jge("rt_ct_act")
    a.xor_r32_r32(R10, R10)
    a.label("rt_ct_act")
    a.mov_mem_r32(R15, OFF_TIMERS_ACTIVE, R10)
    a.mov_r32_i32(RAX, 1)
    a.label("rt_ct_nx")
    a.add_r64_i32(R9, 16)
    a.add_r32_i32(R8, 1)
    a.jmp("rt_ct_lp")
    a.label("rt_ct_done")
    a.ret()

    # 27) rt_check_timers() — non-blocking UWC & #every scheduler
    a.align(16, 0x90)
    a.label("rt_check_timers")
    a.mov_r32_mem(RAX, R15, OFF_TIMERS_ACTIVE)
    a.test_r32_r32(RAX, RAX)
    a.jg("rt_tm_chk_d")
    a.ret()
    a.label("rt_tm_chk_d")
    a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
    a.cmp_r32_i32(RAX, 28)
    a.jl("rt_tm_go")
    a.ret()
    a.label("rt_tm_go")
    enter_aligned(0x60)
    save_xmm_regs()
    a.call("rt_get_time_ms")
    load_xmm_regs()
    a.mov_mem_r32(RSP, 0x24, RAX)        # now_ms
    a.mov_mem32_i32(RSP, 0x20, 0)        # i = 0
    a.label("rt_tm_lp")
    a.mov_r32_mem(RAX, RSP, 0x20)
    a.cmp_r32_i32(RAX, RT_MAX_TIMERS)
    a.jge("rt_tm_done")
    a.shl_r32_i8(RAX, 4)
    a.lea_r64_mem(RCX, R15, OFF_TIMERS)
    a.add_r64_r64(RCX, RAX)
    a.movzx_r32_mem8(RAX, RCX, 13)       # active
    a.test_r32_r32(RAX, RAX)
    a.je("rt_tm_nx")
    a.mov_r32_mem(RAX, RSP, 0x24)
    a.mov_r32_mem(RDX, RCX, 8)           # fire_ms
    a.sub_r32_r32(RAX, RDX)
    a.cmp_r32_i32(RAX, 0)
    a.jl("rt_tm_nx")
    # Due! Capture target_addr & is_call before clearing/rescheduling
    a.mov_r64_mem(RDX, RCX, 0)
    a.mov_mem_r64(RSP, 0x28, RDX)
    a.movzx_r32_mem8(R8, RCX, 12)        # is_call
    a.mov_mem_r32(RSP, 0x30, R8)
    a.movzx_r32_mem8(R9, RCX, 14)        # repeat
    a.test_r32_r32(R9, R9)
    a.jne("rt_tm_rep")
    a.mov_mem8_i8(RCX, 13, 0)
    a.mov_mem8_i8(RCX, 14, 0)
    a.mov_r32_mem(RAX, R15, OFF_TIMERS_ACTIVE)
    a.sub_r32_i32(RAX, 1)
    a.cmp_r32_i32(RAX, 0)
    a.jge("rt_tm_act")
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_tm_act")
    a.mov_mem_r32(R15, OFF_TIMERS_ACTIVE, RAX)
    a.jmp("rt_tm_fire")
    a.label("rt_tm_rep")
    a.mov_r32_mem(RAX, RSP, 0x20)
    a.mov_r32_idx4(RDX, R15, RAX, OFF_TIMER_PERIODS)
    a.mov_r32_mem(RAX, RSP, 0x24)
    a.add_r32_r32(RAX, RDX)
    a.mov_mem_r32(RCX, 8, RAX)
    a.label("rt_tm_fire")
    a.mov_r32_mem(R8, RSP, 0x30)
    a.test_r32_r32(R8, R8)
    a.je("rt_tm_jmp")
    a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
    a.add_r32_i32(RAX, 1)
    a.mov_mem_r32(R15, OFF_CSP_DEPTH, RAX)
    a.mov_r64_mem(RAX, RSP, 0x28)
    a.call_reg(RAX)
    a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
    a.sub_r32_i32(RAX, 1)
    a.mov_mem_r32(R15, OFF_CSP_DEPTH, RAX)
    a.mov_r32_mem(RAX, R15, OFF_QUIT_FLAG)
    a.test_r32_r32(RAX, RAX)
    a.jne("rt_tm_done")
    a.jmp("rt_tm_nx")
    a.label("rt_tm_jmp")
    a.mov_r64_mem(RAX, RSP, 0x28)
    a.mov_r64_mem(RDX, R15, OFF_MAIN_RSP)
    a.test_r64_r64(RDX, RDX)
    a.je("rt_tm_done")
    a.mov_r64_r64(RSP, RDX)
    a.jmp_reg(RAX)
    a.label("rt_tm_nx")
    a.mov_r32_mem(RAX, RSP, 0x20)
    a.add_r32_i32(RAX, 1)
    a.mov_mem_r32(RSP, 0x20, RAX)
    a.jmp("rt_tm_lp")
    a.label("rt_tm_done")
    leave_aligned()

    # 28) rt_trap_err(ecx=err_code) — unwind TRY/CATCH frame or cleanly halt
    a.align(16, 0x90)
    a.label("rt_trap_err")
    a.mov_r32_mem(RAX, R15, OFF_TRY_DEPTH)
    a.cmp_r32_i32(RAX, 0)
    a.jg("rt_tr_catch")
    a.mov_mem_r32(R15, OFF_LAST_ERR_CODE, RCX)
    if is_pe_exe:
        a.jmp("pe_exit_process")
    else:
        a.jmp("jit_exit_clean")
    a.label("rt_tr_catch")
    a.sub_r32_i32(RAX, 1)
    a.mov_mem_r32(R15, OFF_TRY_DEPTH, RAX)
    a.shl_r32_i8(RAX, 5)
    a.lea_r64_mem(RDX, R15, OFF_TRY_STACK)
    a.add_r64_r64(RDX, RAX)
    a.mov_r64_mem(R14, RDX, 8)           # restore operand SP
    a.cvtsi2ss(XMM0, RCX)
    a.ucat_push_xmm(XMM0)
    a.mov_r32_mem(RAX, RDX, 24)
    a.mov_mem_r32(R15, OFF_CSP_DEPTH, RAX)
    a.mov_r64_mem(RAX, RDX, 0)           # catch_addr
    a.mov_r64_mem(RSP, RDX, 16)          # saved_rsp
    a.jmp_reg(RAX)

    # 29) Hardware x87/SSE2 Extended Math Helpers (Pw, As, Ac, At, At2, Ln, Lg, Ex)
    # rt_pow_xmm(xmm0=a, xmm1=b) -> xmm0 = a^b
    a.align(16, 0x90)
    a.label("rt_pow_xmm")
    a.xorps(XMM2, XMM2)
    a.ucomiss(XMM1, XMM2)
    a.jne("rt_pw_bnz")
    a.mov_xmm_f32(XMM0, 1.0)
    a.ret()
    a.label("rt_pw_bnz")
    a.ucomiss(XMM0, XMM2)
    a.jne("rt_pw_anz")
    a.ucomiss(XMM1, XMM2)
    a.ja("rt_pw_ret0")
    a.mov_xmm_f32(XMM0, 0.0)
    a.ret()
    a.label("rt_pw_ret0")
    a.xorps(XMM0, XMM0)
    a.ret()
    a.label("rt_pw_anz")
    a.xor_r32_r32(R8, R8)                # neg_res flag = 0
    a.ucomiss(XMM0, XMM2)
    a.jae("rt_pw_pos")
    # Check b is integer and record parity
    a.cvttss2si(RAX, XMM1)
    a.cvtsi2ss(XMM3, RAX)
    a.ucomiss(XMM1, XMM3)
    a.je("rt_pw_neg_int")
    a.mov_r32_i32(RCX, 21)
    a.jmp("rt_trap_err")
    a.label("rt_pw_neg_int")
    a.mov_r32_r32(R8, RAX)
    a.and_r32_i32(R8, 1)
    a.mov_r32_i32(RAX, 0x7FFFFFFF)
    a.movd_xmm_r32(XMM3, RAX)
    a.andps(XMM0, XMM3)
    a.label("rt_pw_pos")
    a.sub_r64_i32(RSP, 16)
    a.movss_mem_xmm(RSP, 0, XMM0)
    a.movss_mem_xmm(RSP, 4, XMM1)
    a.emit(b"\xD9\x44\x24\x04")          # fld dword [rsp+4] (b)
    a.emit(b"\xD9\x04\x24")              # fld dword [rsp]   (|a|)
    a.emit(b"\xD9\xF1")                  # fyl2x -> st0 = b * log2(|a|)
    a.emit(b"\xD9\xC0\xD9\xFC\xD9\xC9\xD8\xE1\xD9\xF0\xD9\xE8\xDE\xC1\xD9\xFD\xDD\xD9\xD9\x1C\x24")
    a.movss_xmm_mem(XMM0, RSP, 0)
    a.add_r64_i32(RSP, 16)
    a.test_r32_r32(R8, R8)
    a.je("rt_pw_done")
    a.mov_r32_i32(RAX, 0x80000000)
    a.movd_xmm_r32(XMM3, RAX)
    a.xorps(XMM0, XMM3)
    a.label("rt_pw_done")
    a.ret()

    # rt_asin_acos_xmm(xmm0=x, ecx=is_acos) -> xmm0
    a.align(16, 0x90)
    a.label("rt_asin_acos_xmm")
    a.mov_xmm_f32(XMM2, 1.0001)
    a.movss_xmm_xmm(XMM1, XMM0)
    a.mov_r32_i32(RAX, 0x7FFFFFFF)
    a.movd_xmm_r32(XMM3, RAX)
    a.andps(XMM1, XMM3)
    a.ucomiss(XMM1, XMM2)
    a.jbe("rt_as_ok")
    a.mov_r32_i32(RCX, 21)
    a.jmp("rt_trap_err")
    a.label("rt_as_ok")
    a.mov_xmm_f32(XMM2, 1.0)
    a.minss(XMM0, XMM2)
    a.mov_xmm_f32(XMM3, -1.0)
    a.maxss(XMM0, XMM3)
    a.movss_xmm_xmm(XMM1, XMM0)
    a.mulss(XMM1, XMM1)
    a.subss(XMM2, XMM1)
    a.xorps(XMM3, XMM3)
    a.maxss(XMM2, XMM3)
    a.sqrtss(XMM2, XMM2)                 # XMM2 = sqrt(1 - x*x)
    a.sub_r64_i32(RSP, 16)
    a.test_r32_r32(RCX, RCX)
    a.jne("rt_as_cos")
    a.movss_mem_xmm(RSP, 0, XMM0)        # y = x
    a.movss_mem_xmm(RSP, 4, XMM2)        # x = sqrt(1-x*x)
    a.jmp("rt_as_atan")
    a.label("rt_as_cos")
    a.movss_mem_xmm(RSP, 0, XMM2)        # y = sqrt(1-x*x)
    a.movss_mem_xmm(RSP, 4, XMM0)        # x = x
    a.label("rt_as_atan")
    a.emit(b"\xD9\x04\x24\xD9\x44\x24\x04\xD9\xF3\xD9\x1C\x24")
    a.movss_xmm_mem(XMM0, RSP, 0)
    a.add_r64_i32(RSP, 16)
    a.ret()

    # rt_atan2_xmm(xmm0=y, xmm1=x) -> xmm0
    a.align(16, 0x90)
    a.label("rt_atan2_xmm")
    a.sub_r64_i32(RSP, 16)
    a.movss_mem_xmm(RSP, 0, XMM0)
    a.movss_mem_xmm(RSP, 4, XMM1)
    a.emit(b"\xD9\x04\x24\xD9\x44\x24\x04\xD9\xF3\xD9\x1C\x24")
    a.movss_xmm_mem(XMM0, RSP, 0)
    a.add_r64_i32(RSP, 16)
    a.ret()

    # rt_ln_xmm(xmm0=x, ecx=is_log10) -> xmm0
    a.align(16, 0x90)
    a.label("rt_ln_xmm")
    a.xorps(XMM1, XMM1)
    a.ucomiss(XMM0, XMM1)
    a.ja("rt_ln_ok")
    a.mov_r32_i32(RCX, 21)
    a.jmp("rt_trap_err")
    a.label("rt_ln_ok")
    a.sub_r64_i32(RSP, 16)
    a.movss_mem_xmm(RSP, 0, XMM0)
    a.test_r32_r32(RCX, RCX)
    a.jne("rt_ln_10")
    a.emit(b"\xD9\xED")                  # fldln2
    a.jmp("rt_ln_go")
    a.label("rt_ln_10")
    a.emit(b"\xD9\xEC")                  # fldlg2
    a.label("rt_ln_go")
    a.emit(b"\xD9\x04\x24\xD9\xF1\xD9\x1C\x24")  # fld [rsp]; fyl2x; fstp [rsp]
    a.movss_xmm_mem(XMM0, RSP, 0)
    a.add_r64_i32(RSP, 16)
    a.ret()

    # rt_exp_xmm(xmm0=x) -> xmm0
    a.align(16, 0x90)
    a.label("rt_exp_xmm")
    a.sub_r64_i32(RSP, 16)
    a.movss_mem_xmm(RSP, 0, XMM0)
    a.emit(b"\xD9\x04\x24\xD9\xEA\xDE\xC9")  # fld [rsp]; fldl2e; fmulp
    a.emit(b"\xD9\xC0\xD9\xFC\xD9\xC9\xD8\xE1\xD9\xF0\xD9\xE8\xDE\xC1\xD9\xFD\xDD\xD9\xD9\x1C\x24")
    a.movss_xmm_mem(XMM0, RSP, 0)
    a.add_r64_i32(RSP, 16)
    a.ret()

    # 30) rt_pack_bits(ecx=base, edx=size, r8d=width, xmm0=off, xmm1=val) -> xmm0 (1.0/0.0)
    a.align(16, 0x90)
    a.label("rt_pack_bits")
    a.cvttss2si(R9, XMM0)                # off
    a.cvttss2si(R10, XMM1)               # val (32-bit int)
    a.cmp_r32_i32(R9, 0)
    a.jl("rt_pk_bad")
    a.mov_r32_r32(RAX, R9)
    a.add_r32_r32(RAX, R8)
    a.cmp_r32_r32(RAX, RDX)
    a.jg("rt_pk_bad")
    a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
    a.add_r32_r32(RCX, R9)               # base + off
    a.xor_r32_r32(R9, R9)                # wi = 0
    a.label("rt_pk_lp")
    a.cmp_r32_r32(R9, R8)
    a.jge("rt_pk_ok")
    a.mov_r32_r32(RAX, R10)
    a.and_r32_i32(RAX, 0xFF)
    a.cvtsi2ss(XMM0, RAX)
    a.movss_idx4_xmm(RDX, RCX, 0, XMM0)
    a.shr_r32_i8(R10, 8)
    a.add_r32_i32(RCX, 1)
    a.add_r32_i32(R9, 1)
    a.jmp("rt_pk_lp")
    a.label("rt_pk_ok")
    a.mov_xmm_f32(XMM0, 1.0)
    a.ret()
    a.label("rt_pk_bad")
    a.xorps(XMM0, XMM0)
    a.ret()

    # 31) rt_unpack_bits(ecx=base, edx=size, r8d=width, xmm0=off) -> xmm0
    a.align(16, 0x90)
    a.label("rt_unpack_bits")
    a.cvttss2si(R9, XMM0)                # off
    a.cmp_r32_i32(R9, 0)
    a.jl("rt_up_bad")
    a.mov_r32_r32(RAX, R9)
    a.add_r32_r32(RAX, R8)
    a.cmp_r32_r32(RAX, RDX)
    a.jg("rt_up_bad")
    a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
    a.add_r32_r32(RCX, R9)               # base + off
    a.xor_r32_r32(R10, R10)              # acc = 0
    a.xor_r32_r32(R9, R9)                # wi = 0
    a.label("rt_up_lp")
    a.cmp_r32_r32(R9, R8)
    a.jge("rt_up_sx")
    a.movss_xmm_idx4(XMM0, RDX, RCX, 0)
    a.cvttss2si(RAX, XMM0)
    a.and_r32_i32(RAX, 0xFF)
    a.push_r64(RCX)
    a.mov_r32_r32(RCX, R9)
    a.shl_r32_i8(RCX, 3)
    a.shl_r32_cl(RAX)
    a.pop_r64(RCX)
    a.or_r32_r32(R10, RAX)
    a.add_r32_i32(RCX, 1)
    a.add_r32_i32(R9, 1)
    a.jmp("rt_up_lp")
    a.label("rt_up_sx")
    a.cmp_r32_i32(R8, 2)
    a.jne("rt_up_done")
    a.test_r32_i32(R10, 0x8000)
    a.je("rt_up_done")
    a.or_r32_r32(R10, R10)
    a.mov_r32_i32(RAX, -0x10000)
    a.or_r32_r32(R10, RAX)
    a.label("rt_up_done")
    a.cvtsi2ss(XMM0, R10)
    a.ret()
    a.label("rt_up_bad")
    a.xorps(XMM0, XMM0)
    a.ret()

    # 32) rt_ary_util(ecx=sub, edx=base0, r8d=size0, r9d=extra_or_cnt) — stack top popped by caller or xmm0 arg
    # sub: 0=FILL(xmm0=val), 1=COPY(r9d=cnt, PPU[0]=base1, PPU[4]=size1), 3=FIND(xmm0=val), 4=SORT()
    a.align(16, 0x90)
    a.label("rt_ary_util")
    a.mov_r64_mem(R10, R15, OFF_ARY_PTR)
    a.cmp_r32_i32(RCX, 0)
    a.je("rt_au_fill")
    a.cmp_r32_i32(RCX, 1)
    a.je("rt_au_copy")
    a.cmp_r32_i32(RCX, 3)
    a.je("rt_au_find")
    a.cmp_r32_i32(RCX, 4)
    a.je("rt_au_sort")
    a.xorps(XMM0, XMM0)
    a.ret()
    a.label("rt_au_fill")
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_auf_lp")
    a.cmp_r32_r32(RAX, R8)
    a.jge("rt_auf_dn")
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, RAX)
    a.movss_idx4_xmm(R10, RCX, 0, XMM0)
    a.add_r32_i32(RAX, 1)
    a.jmp("rt_auf_lp")
    a.label("rt_auf_dn")
    a.cvtsi2ss(XMM0, R8)
    a.ret()
    a.label("rt_au_copy")
    # cnt = min(r9d, size0, PPU[4]), copy PPU[0] -> edx
    a.cmp_r32_i32(R9, 0)
    a.jge("rt_auc_c0")
    a.xor_r32_r32(R9, R9)
    a.label("rt_auc_c0")
    a.cmp_r32_r32(R9, R8)
    a.jle("rt_auc_c1")
    a.mov_r32_r32(R9, R8)
    a.label("rt_auc_c1")
    a.mov_r32_mem(RAX, R15, OFF_PPU_ARGS + 4)
    a.cmp_r32_r32(R9, RAX)
    a.jle("rt_auc_c2")
    a.mov_r32_r32(R9, RAX)
    a.label("rt_auc_c2")
    a.mov_r32_mem(R8, R15, OFF_PPU_ARGS + 0)  # base1
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_auc_lp")
    a.cmp_r32_r32(RAX, R9)
    a.jge("rt_auc_dn")
    a.mov_r32_r32(RCX, R8)
    a.add_r32_r32(RCX, RAX)
    a.movss_xmm_idx4(XMM0, R10, RCX, 0)
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, RAX)
    a.movss_idx4_xmm(R10, RCX, 0, XMM0)
    a.add_r32_i32(RAX, 1)
    a.jmp("rt_auc_lp")
    a.label("rt_auc_dn")
    a.cvtsi2ss(XMM0, R9)
    a.ret()
    a.label("rt_au_find")
    a.xor_r32_r32(RAX, RAX)
    a.label("rt_aufnd_lp")
    a.cmp_r32_r32(RAX, R8)
    a.jge("rt_aufnd_no")
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, RAX)
    a.movss_xmm_idx4(XMM1, R10, RCX, 0)
    a.ucomiss(XMM1, XMM0)
    a.je("rt_aufnd_yes")
    a.add_r32_i32(RAX, 1)
    a.jmp("rt_aufnd_lp")
    a.label("rt_aufnd_yes")
    a.cvtsi2ss(XMM0, RAX)
    a.ret()
    a.label("rt_aufnd_no")
    a.mov_xmm_f32(XMM0, -1.0)
    a.ret()
    a.label("rt_au_sort")
    # Insertion sort ascending on ary_pool[edx .. edx+r8d-1]
    a.mov_r32_i32(RAX, 1)                # i = 1
    a.label("rt_aus_outer")
    a.cmp_r32_r32(RAX, R8)
    a.jge("rt_aus_done")
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, RAX)
    a.movss_xmm_idx4(XMM0, R10, RCX, 0)  # key = a[i]
    a.mov_r32_r32(R9, RAX)
    a.sub_r32_i32(R9, 1)                 # j = i - 1
    a.label("rt_aus_inner")
    a.cmp_r32_i32(R9, 0)
    a.jl("rt_aus_ins")
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, R9)
    a.movss_xmm_idx4(XMM1, R10, RCX, 0)  # a[j]
    a.ucomiss(XMM1, XMM0)
    a.jbe("rt_aus_ins")
    a.add_r32_i32(RCX, 1)
    a.movss_idx4_xmm(R10, RCX, 0, XMM1)  # a[j+1] = a[j]
    a.sub_r32_i32(R9, 1)
    a.jmp("rt_aus_inner")
    a.label("rt_aus_ins")
    a.mov_r32_r32(RCX, RDX)
    a.add_r32_r32(RCX, R9)
    a.add_r32_i32(RCX, 1)
    a.movss_idx4_xmm(R10, RCX, 0, XMM0)  # a[j+1] = key
    a.add_r32_i32(RAX, 1)
    a.jmp("rt_aus_outer")
    a.label("rt_aus_done")
    a.cvtsi2ss(XMM0, R8)
    a.ret()

    if is_pe_exe:
        # 33) PE64 standalone string, fmt, file I/O, clock, CLI & JSON helpers
        a.align(16, 0x90)
        a.label("rt_pe_cstrcpy")
        # rcx=dst, rdx=src -> eax=len (max 127 chars)
        a.xor_r32_r32(R8, R8)
        a.label("rt_pcs_lp")
        a.cmp_r32_i32(R8, 127)
        a.jge("rt_pcs_nul")
        a.movzx_r32_mem8(RAX, RDX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pcs_nul")
        a.mov_mem8_r8(RCX, 0, RAX)
        a.add_r64_i32(RCX, 1)
        a.add_r64_i32(RDX, 1)
        a.add_r32_i32(R8, 1)
        a.jmp("rt_pcs_lp")
        a.label("rt_pcs_nul")
        a.mov_mem8_i8(RCX, 0, 0)
        a.mov_r32_r32(RAX, R8)
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_cstrcat")
        # rcx=dst, rdx=src -> eax=new_len (max 127 chars)
        a.xor_r32_r32(R8, R8)
        a.label("rt_pcc_sk")
        a.cmp_r32_i32(R8, 127)
        a.jge("rt_pcc_go")
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pcc_go")
        a.add_r64_i32(RCX, 1)
        a.add_r32_i32(R8, 1)
        a.jmp("rt_pcc_sk")
        a.label("rt_pcc_go")
        a.cmp_r32_i32(R8, 127)
        a.jge("rt_pcc_dn")
        a.movzx_r32_mem8(RAX, RDX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pcc_dn")
        a.mov_mem8_r8(RCX, 0, RAX)
        a.add_r64_i32(RCX, 1)
        a.add_r64_i32(RDX, 1)
        a.add_r32_i32(R8, 1)
        a.jmp("rt_pcc_go")
        a.label("rt_pcc_dn")
        a.mov_mem8_i8(RCX, 0, 0)
        a.mov_r32_r32(RAX, R8)
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_strptr")
        # ecx=sid -> rax = pointer to 128B buffer (R15+OFF_FMT_BUF if sid>=16)
        a.cmp_r32_i32(RCX, 16)
        a.jae("rt_psp_fmt")
        a.and_r32_i32(RCX, 15)
        a.shl_r32_i8(RCX, 7)
        a.lea_r64_mem(RAX, R15, OFF_STR_VARS)
        a.add_r64_r64(RAX, RCX)
        a.ret()
        a.label("rt_psp_fmt")
        a.lea_r64_mem(RAX, R15, OFF_FMT_BUF)
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_strlen")
        a.xor_r32_r32(RAX, RAX)
        a.label("rt_psl_lp")
        a.movzx_r32_mem8(RDX, RCX, 0)
        a.test_r32_r32(RDX, RDX)
        a.je("rt_psl_dn")
        a.add_r64_i32(RCX, 1)
        a.add_r32_i32(RAX, 1)
        a.jmp("rt_psl_lp")
        a.label("rt_psl_dn")
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_resolve_path")
        # rcx=src_path -> rax = R15+OFF_TEXT_BUF (maps "appvar:X" -> "%TEMP%ucat_apv_X.bin", else returns rcx)
        enter_aligned(0x40)
        a.mov_mem_r64(RSP, 0x20, RCX)
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.cmp_r32_i32(RAX, ord("a"))
        a.jne("rt_prp_raw")
        a.movzx_r32_mem8(RAX, RCX, 6)
        a.cmp_r32_i32(RAX, ord(":"))
        a.jne("rt_prp_raw")
        a.movzx_r32_mem8(RAX, RCX, 1)
        a.cmp_r32_i32(RAX, ord("p"))
        a.jne("rt_prp_raw")
        a.movzx_r32_mem8(RAX, RCX, 5)
        a.cmp_r32_i32(RAX, ord("r"))
        a.jne("rt_prp_raw")
        a.mov_r32_i32(RCX, 96)
        a.lea_r64_mem(RDX, R15, OFF_TEXT_BUF)
        a.call_rip("IAT_GetTempPathA")
        a.test_r32_r32(RAX, RAX)
        a.jne("rt_prp_cat")
        a.mov_mem8_i8(R15, OFF_TEXT_BUF, 0)
        a.label("rt_prp_cat")
        a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
        a.mov_r64_mem(RDX, RSP, 0x20)
        a.add_r64_i32(RDX, 7)
        a.call("rt_pe_cstrcat")
        a.lea_r64_mem(RAX, R15, OFF_TEXT_BUF)
        leave_aligned()
        a.label("rt_prp_raw")
        a.mov_r64_mem(RAX, RSP, 0x20)
        leave_aligned()

        a.align(16, 0x90)
        a.label("rt_pe_str_lit")
        # ecx=mode, edx=sid, r8d=soff
        enter_aligned(0x40)
        a.mov_mem_r32(RSP, 0x20, RCX)
        a.mov_mem_r32(RSP, 0x24, RDX)
        a.mov_mem_r32(RSP, 0x28, R8)
        a.cmp_r32_i32(RDX, 16)
        a.jge("rt_pslt_oob")
        a.mov_r32_r32(RCX, RDX)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.mov_r64_mem(RDX, R15, OFF_STRINGS_PTR)
        a.mov_r32_mem(R8, RSP, 0x28)
        a.add_r64_r64(RDX, R8)
        a.mov_r32_mem(R9, RSP, 0x20)
        a.test_r32_r32(R9, R9)
        a.jne("rt_pslt_cat")
        a.call("rt_pe_cstrcpy")
        leave_aligned()
        a.label("rt_pslt_cat")
        a.call("rt_pe_cstrcat")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pslt_oob")
        a.mov_r32_mem(R9, RSP, 0x20)
        a.test_r32_r32(R9, R9)
        a.je("rt_pslt_dn")
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        a.label("rt_pslt_dn")
        leave_aligned()

        a.align(16, 0x90)
        a.label("rt_pe_fmt")
        # ecx=sub, edx=arg, r8d=soff (PPU_ARGS+0..4 hold x,y for sub=5 if arg!=0)
        enter_aligned(0x50)
        a.mov_mem_r32(RSP, 0x20, RCX)
        a.mov_mem_r32(RSP, 0x24, RDX)
        a.mov_mem_r32(RSP, 0x28, R8)
        a.cmp_r32_i32(RCX, 0)
        a.jne("rt_pf_n0")
        a.mov_mem8_i8(R15, OFF_FMT_BUF, 0)
        leave_aligned()
        a.label("rt_pf_n0")
        a.cmp_r32_i32(RCX, 1)
        a.jne("rt_pf_n1")
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.mov_r64_mem(RDX, R15, OFF_STRINGS_PTR)
        a.add_r64_r64(RDX, R8)
        a.call("rt_pe_cstrcat")
        leave_aligned()
        a.label("rt_pf_n1")
        a.cmp_r32_i32(RCX, 2)
        a.jne("rt_pf_n2")
        a.ucat_pop_xmm(XMM0)
        a.call("rt_fmt_float")
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.lea_r64_mem(RDX, R15, OFF_TEXT_BUF)
        a.call("rt_pe_cstrcat")
        leave_aligned()
        a.label("rt_pf_n2")
        a.cmp_r32_i32(RCX, 3)
        a.jne("rt_pf_n3")
        a.cmp_r32_i32(RDX, 16)
        a.jge("rt_pf_ret")
        a.mov_r32_r32(RCX, RDX)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RDX, RAX)
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.call("rt_pe_cstrcat")
        leave_aligned()
        a.label("rt_pf_n3")
        a.cmp_r32_i32(RCX, 4)
        a.jne("rt_pf_n4")
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.call("rt_print_str")
        leave_aligned()
        a.label("rt_pf_n4")
        a.cmp_r32_i32(RCX, 5)
        a.jne("rt_pf_n5")
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.mov_r32_mem(R8, R15, OFF_PPU_ARGS + 0)
        a.mov_r32_mem(R9, R15, OFF_PPU_ARGS + 4)
        a.call("rt_wprint_str")
        leave_aligned()
        a.label("rt_pf_n5")
        a.cmp_r32_i32(RCX, 6)
        a.jne("rt_pf_ret")
        a.cmp_r32_i32(RDX, 16)
        a.jge("rt_pf_0")
        a.mov_r32_r32(RCX, RDX)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.lea_r64_mem(RDX, R15, OFF_FMT_BUF)
        a.call("rt_pe_cstrcpy")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pf_0")
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        a.label("rt_pf_ret")
        leave_aligned()

        a.align(16, 0x90)
        a.label("rt_pe_parse_f32")
        # rcx=ptr -> xmm0
        a.xorps(XMM0, XMM0)
        a.label("rt_ppf_sk")
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.cmp_r32_i32(RAX, 32)
        a.je("rt_ppf_nxw")
        a.cmp_r32_i32(RAX, 9)
        a.jne("rt_ppf_sgn")
        a.label("rt_ppf_nxw")
        a.add_r64_i32(RCX, 1)
        a.jmp("rt_ppf_sk")
        a.label("rt_ppf_sgn")
        a.mov_r32_i32(R8, 1)
        a.cmp_r32_i32(RAX, ord("-"))
        a.jne("rt_ppf_pos")
        a.mov_r32_i32(R8, -1)
        a.add_r64_i32(RCX, 1)
        a.jmp("rt_ppf_dig")
        a.label("rt_ppf_pos")
        a.cmp_r32_i32(RAX, ord("+"))
        a.jne("rt_ppf_dig")
        a.add_r64_i32(RCX, 1)
        a.label("rt_ppf_dig")
        a.xor_r32_r32(RDX, RDX)
        a.mov_r32_i32(R9, 1)
        a.xor_r32_r32(R10, R10)
        a.label("rt_ppf_lp")
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.cmp_r32_i32(RAX, ord("."))
        a.jne("rt_ppf_chk")
        a.test_r32_r32(R10, R10)
        a.jne("rt_ppf_fin")
        a.mov_r32_i32(R10, 1)
        a.add_r64_i32(RCX, 1)
        a.jmp("rt_ppf_lp")
        a.label("rt_ppf_chk")
        a.cmp_r32_i32(RAX, ord("0"))
        a.jl("rt_ppf_fin")
        a.cmp_r32_i32(RAX, ord("9"))
        a.jg("rt_ppf_fin")
        a.sub_r32_i32(RAX, ord("0"))
        a.imul_r32_r32_i32(RDX, RDX, 10)
        a.add_r32_r32(RDX, RAX)
        a.test_r32_r32(R10, R10)
        a.je("rt_ppf_nfr")
        a.imul_r32_r32_i32(R9, R9, 10)
        a.label("rt_ppf_nfr")
        a.add_r64_i32(RCX, 1)
        a.jmp("rt_ppf_lp")
        a.label("rt_ppf_fin")
        a.imul_r32_r32(RDX, R8)
        a.cvtsi2ss(XMM0, RDX)
        a.cvtsi2ss(XMM1, R9)
        a.divss(XMM0, XMM1)
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_strstr")
        # rcx=hay, rdx=ndl -> eax=index or -1
        a.xor_r32_r32(R8, R8)
        a.movzx_r32_mem8(RAX, RDX, 0)
        a.test_r32_r32(RAX, RAX)
        a.jne("rt_pess_outer")
        a.xor_r32_r32(RAX, RAX)
        a.ret()
        a.label("rt_pess_outer")
        a.mov_r64_r64(R9, RCX)
        a.add_r64_r64(R9, R8)
        a.movzx_r32_mem8(RAX, R9, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pess_no")
        a.xor_r32_r32(R10, R10)
        a.label("rt_pess_in")
        a.mov_r64_r64(RAX, RDX)
        a.add_r64_r64(RAX, R10)
        a.movzx_r32_mem8(RAX, RAX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pess_yes")
        a.mov_r64_r64(R11, R9)
        a.add_r64_r64(R11, R10)
        a.movzx_r32_mem8(R11, R11, 0)
        a.cmp_r32_r32(RAX, R11)
        a.jne("rt_pess_nx")
        a.add_r32_i32(R10, 1)
        a.jmp("rt_pess_in")
        a.label("rt_pess_nx")
        a.add_r32_i32(R8, 1)
        a.jmp("rt_pess_outer")
        a.label("rt_pess_yes")
        a.mov_r32_r32(RAX, R8)
        a.ret()
        a.label("rt_pess_no")
        a.mov_r32_i32(RAX, -1)
        a.ret()

        a.align(16, 0x90)
        a.label("rt_pe_str_op")
        # ecx=sub, edx=asid, r8d=bsid
        enter_aligned(0x60)
        a.mov_mem_r32(RSP, 0x20, RCX)
        a.mov_mem_r32(RSP, 0x24, RDX)
        a.mov_mem_r32(RSP, 0x28, R8)
        a.mov_r32_r32(RCX, RDX)
        a.call("rt_pe_strptr")
        a.mov_mem_r64(RSP, 0x30, RAX)        # ptr_a
        a.mov_r32_mem(RCX, RSP, 0x28)
        a.call("rt_pe_strptr")
        a.mov_mem_r64(RSP, 0x38, RAX)        # ptr_b
        a.mov_r32_mem(RCX, RSP, 0x20)
        a.cmp_r32_i32(RCX, 0)                # copy
        a.jne("rt_pso_n0")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_r64_mem(RDX, RSP, 0x38)
        a.call("rt_pe_cstrcpy")
        leave_aligned()
        a.label("rt_pso_n0")
        a.cmp_r32_i32(RCX, 1)                # cat
        a.jne("rt_pso_n1")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_r64_mem(RDX, RSP, 0x38)
        a.call("rt_pe_cstrcat")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n1")
        a.cmp_r32_i32(RCX, 2)                # len
        a.jne("rt_pso_n2")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.call("rt_pe_strlen")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n2")
        a.cmp_r32_i32(RCX, 3)                # substr
        a.jne("rt_pso_n3")
        a.ucat_pop_xmm(XMM1)                 # cnt
        a.ucat_pop_xmm(XMM0)                 # st
        a.cvttss2si(R8, XMM0)
        a.cvttss2si(R9, XMM1)
        a.cmp_r32_i32(R8, 0)
        a.jge("rt_psub_s0")
        a.xor_r32_r32(R8, R8)
        a.label("rt_psub_s0")
        a.mov_r64_mem(RCX, RSP, 0x38)
        a.call("rt_pe_strlen")
        a.mov_r64_mem(RDX, RSP, 0x30)
        a.cmp_r32_r32(R8, RAX)
        a.jge("rt_psub_empty")
        a.cmp_r32_i32(R9, 0)
        a.jle("rt_psub_empty")
        a.sub_r32_r32(RAX, R8)
        a.cmp_r32_r32(R9, RAX)
        a.jle("rt_psub_c0")
        a.mov_r32_r32(R9, RAX)
        a.label("rt_psub_c0")
        a.cmp_r32_i32(R9, 127)
        a.jle("rt_psub_c1")
        a.mov_r32_i32(R9, 127)
        a.label("rt_psub_c1")
        a.mov_r64_mem(RSI, RSP, 0x38)
        a.add_r64_r64(RSI, R8)
        a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
        a.xor_r32_r32(R10, R10)
        a.label("rt_psub_lp")
        a.cmp_r32_r32(R10, R9)
        a.jge("rt_psub_cp2")
        a.movzx_r32_mem8(RAX, RSI, 0)
        a.mov_mem8_r8(RCX, 0, RAX)
        a.add_r64_i32(RSI, 1)
        a.add_r64_i32(RCX, 1)
        a.add_r32_i32(R10, 1)
        a.jmp("rt_psub_lp")
        a.label("rt_psub_cp2")
        a.mov_mem8_i8(RCX, 0, 0)
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.lea_r64_mem(RDX, R15, OFF_TEXT_BUF)
        a.call("rt_pe_cstrcpy")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psub_empty")
        a.mov_mem8_i8(RDX, 0, 0)
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n3")
        a.cmp_r32_i32(RCX, 4)                # strfind
        a.jne("rt_pso_n4")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_r64_mem(RDX, RSP, 0x38)
        a.call("rt_pe_strstr")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n4")
        a.cmp_r32_i32(RCX, 5)                # strcmp
        a.jne("rt_pso_n5")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_r64_mem(RDX, RSP, 0x38)
        a.label("rt_pscm_lp")
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.movzx_r32_mem8(R8, RDX, 0)
        a.cmp_r32_r32(RAX, R8)
        a.jl("rt_pscm_lt")
        a.jg("rt_pscm_gt")
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pscm_eq")
        a.add_r64_i32(RCX, 1)
        a.add_r64_i32(RDX, 1)
        a.jmp("rt_pscm_lp")
        a.label("rt_pscm_lt")
        a.mov_xmm_f32(XMM0, -1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pscm_gt")
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pscm_eq")
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n5")
        a.cmp_r32_i32(RCX, 6)                # chr
        a.jne("rt_pso_n6")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_mem8_r8(RCX, 0, RAX)
        a.mov_mem8_i8(RCX, 1, 0)
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n6")
        a.cmp_r32_i32(RCX, 7)                # ord
        a.jne("rt_pso_n7")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RDX, XMM0)
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.call("rt_pe_strlen")
        a.cmp_r32_i32(RDX, 0)
        a.jl("rt_pord_no")
        a.cmp_r32_r32(RDX, RAX)
        a.jge("rt_pord_no")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.add_r64_r64(RCX, RDX)
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pord_no")
        a.mov_xmm_f32(XMM0, -1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n7")
        a.cmp_r32_i32(RCX, 8)                # tostr
        a.jne("rt_pso_n8")
        a.ucat_pop_xmm(XMM0)
        a.call("rt_fmt_float")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.lea_r64_mem(RDX, R15, OFF_TEXT_BUF)
        a.call("rt_pe_cstrcpy")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n8")
        a.cmp_r32_i32(RCX, 9)                # tonum
        a.jne("rt_pso_n9")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.call("rt_pe_parse_f32")
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pso_n9")
        a.cmp_r32_i32(RCX, 10)               # print_str
        a.jne("rt_pso_n10")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.call("rt_print_str")
        leave_aligned()
        a.label("rt_pso_n10")
        a.cmp_r32_i32(RCX, 11)               # wprint_str
        a.jne("rt_pso_in")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_r32_mem(RDX, RSP, 0x28)
        a.mov_r32_mem(R8, R15, OFF_PPU_ARGS + 0)
        a.mov_r32_mem(R9, R15, OFF_PPU_ARGS + 4)
        a.call("rt_wprint_str")
        leave_aligned()
        a.label("rt_pso_in")
        # 12/13 INPUT
        a.cmp_r32_i32(RCX, 13)
        a.jne("rt_pin_rd")
        a.mov_r64_mem(RCX, RSP, 0x38)
        a.movzx_r32_mem8(RAX, RCX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pin_rd")
        a.call("rt_print_str")
        a.label("rt_pin_rd")
        a.mov_r32_i32(RCX, -10)              # STD_INPUT_HANDLE
        a.call_rip("IAT_GetStdHandle")
        a.test_r64_r64(RAX, RAX)
        a.je("rt_pin_0")
        a.cmp_r32_i32(RAX, -1)
        a.je("rt_pin_0")
        a.mov_r64_r64(RCX, RAX)
        a.mov_r64_mem(RDX, RSP, 0x30)
        a.mov_r32_i32(R8, 120)
        a.lea_r64_mem(R9, R15, OFF_WIN_WRITTEN)
        a.mov_mem64_i32(RSP, 0x20, 0)
        a.call_rip("IAT_ReadFile")
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pin_0")
        a.mov_r32_mem(R8, R15, OFF_WIN_WRITTEN)
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.add_r64_r64(RCX, R8)
        a.mov_mem8_i8(RCX, 0, 0)
        a.label("rt_pin_trim")
        a.cmp_r32_i32(R8, 0)
        a.jle("rt_pin_dn")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.add_r64_r64(RCX, R8)
        a.movzx_r32_mem8(RAX, RCX, -1)
        a.cmp_r32_i32(RAX, 10)
        a.je("rt_pin_pop")
        a.cmp_r32_i32(RAX, 13)
        a.jne("rt_pin_dn")
        a.label("rt_pin_pop")
        a.sub_r32_i32(R8, 1)
        a.mov_mem8_i8(RCX, -1, 0)
        a.jmp("rt_pin_trim")
        a.label("rt_pin_dn")
        a.cvtsi2ss(XMM0, R8)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pin_0")
        a.mov_r64_mem(RCX, RSP, 0x30)
        a.mov_mem8_i8(RCX, 0, 0)
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()

        a.align(16, 0x90)
        a.label("rt_pe_sys_io")
        # ecx=sub (0..5, 10, 13, 14, 15), edx=arg0, r8d=arg1
        enter_aligned(0x70)
        a.mov_mem_r32(RSP, 0x38, RCX)
        a.mov_mem_r32(RSP, 0x3C, RDX)
        a.mov_mem_r32(RSP, 0x40, R8)
        a.cmp_r32_i32(RCX, 13)               # #clock
        a.jne("rt_psio_n13")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.mov_mem_r32(RSP, 0x44, RAX)
        a.lea_r64_mem(RCX, R15, OFF_LOCALTIME_BUF)
        a.call_rip("IAT_GetLocalTime")
        a.mov_r32_mem(RAX, RSP, 0x44)
        a.xor_r32_r32(RCX, RCX)
        for pi, st_off in ((0, 0), (1, 2), (2, 6), (3, 8), (4, 10), (5, 12)):
            a.cmp_r32_i32(RAX, pi)
            a.jne(f"rt_clk_nx_{pi}")
            a.movzx_r32_mem16(RCX, R15, OFF_LOCALTIME_BUF + st_off)
            a.jmp("rt_clk_done")
            a.label(f"rt_clk_nx_{pi}")
        a.label("rt_clk_done")
        a.cvtsi2ss(XMM0, RCX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n13")
        a.cmp_r32_i32(RCX, 0)                # #fopen
        a.jne("rt_psio_n0")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_psio_0")
        a.cmp_r32_i32(RAX, 4)
        a.jge("rt_psio_0")
        a.mov_mem_r32(RSP, 0x44, RAX)
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.call("rt_pe_resolve_path")
        a.mov_mem_r64(RSP, 0x48, RAX)
        a.mov_r32_mem(RAX, RSP, 0x40)
        a.and_r32_i32(RAX, 3)                # 0=r, 1=w, 2=a, 3=r+
        a.mov_r32_i32(RDX, -0x80000000)      # GENERIC_READ
        a.mov_r32_i32(RCX, 3)                # OPEN_EXISTING
        a.cmp_r32_i32(RAX, 1)
        a.jne("rt_pfo_ma")
        a.mov_r32_i32(RDX, 0x40000000)       # GENERIC_WRITE
        a.mov_r32_i32(RCX, 2)                # CREATE_ALWAYS
        a.jmp("rt_pfo_cr")
        a.label("rt_pfo_ma")
        a.cmp_r32_i32(RAX, 2)
        a.jne("rt_pfo_mp")
        a.mov_r32_i32(RDX, 4)                # FILE_APPEND_DATA
        a.mov_r32_i32(RCX, 4)                # OPEN_ALWAYS
        a.jmp("rt_pfo_cr")
        a.label("rt_pfo_mp")
        a.cmp_r32_i32(RAX, 3)
        a.jne("rt_pfo_cr")
        a.mov_r32_i32(RDX, -0x40000000)      # GENERIC_READ | GENERIC_WRITE
        a.mov_r32_i32(RCX, 3)                # OPEN_EXISTING
        a.label("rt_pfo_cr")
        a.mov_mem_r32(RSP, 0x20, RCX)
        a.mov_mem32_i32(RSP, 0x28, 0x80)
        a.mov_mem64_i32(RSP, 0x30, 0)
        a.mov_r64_mem(RCX, RSP, 0x48)
        a.mov_r32_i32(R8, 3)
        a.xor_r32_r32(R9, R9)
        a.call_rip("IAT_CreateFileA")
        a.cmp_r32_i32(RAX, -1)
        a.je("rt_psio_0")
        a.mov_r32_mem(RCX, RSP, 0x44)
        a.shl_r32_i8(RCX, 3)
        a.lea_r64_mem(RDX, R15, OFF_FILE_HANDLES)
        a.add_r64_r64(RDX, RCX)
        a.mov_mem_r64(RDX, 0, RAX)
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n0")
        a.cmp_r32_i32(RCX, 1)                # #fread
        a.jne("rt_psio_n1")
        a.ucat_pop_xmm(XMM1)
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.cvttss2si(R8, XMM1)
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_psio_0")
        a.cmp_r32_i32(RAX, 4)
        a.jge("rt_psio_0")
        a.cmp_r32_i32(R8, 0)
        a.jle("rt_psio_0")
        a.shl_r32_i8(RAX, 3)
        a.lea_r64_mem(RDX, R15, OFF_FILE_HANDLES)
        a.add_r64_r64(RDX, RAX)
        a.mov_r64_mem(RCX, RDX, 0)
        a.test_r64_r64(RCX, RCX)
        a.je("rt_psio_0")
        a.cmp_r32_i32(R8, 127)
        a.jle("rt_pfr_c")
        a.mov_r32_i32(R8, 127)
        a.label("rt_pfr_c")
        a.mov_mem_r32(RSP, 0x44, R8)
        a.mov_mem_r64(RSP, 0x48, RCX)
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_mem_r64(RSP, 0x50, RAX)
        a.mov_r64_mem(RCX, RSP, 0x48)
        a.mov_r64_r64(RDX, RAX)
        a.mov_r32_mem(R8, RSP, 0x44)
        a.lea_r64_mem(R9, R15, OFF_WIN_WRITTEN)
        a.mov_mem64_i32(RSP, 0x20, 0)
        a.call_rip("IAT_ReadFile")
        a.mov_r32_mem(RAX, R15, OFF_WIN_WRITTEN)
        a.mov_r64_mem(RCX, RSP, 0x50)
        a.add_r64_r64(RCX, RAX)
        a.mov_mem8_i8(RCX, 0, 0)
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n1")
        a.cmp_r32_i32(RCX, 2)                # #fwrite
        a.jne("rt_psio_n2")
        a.ucat_pop_xmm(XMM1)
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.cvttss2si(R8, XMM1)
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_psio_0")
        a.cmp_r32_i32(RAX, 4)
        a.jge("rt_psio_0")
        a.cmp_r32_i32(R8, 0)
        a.jle("rt_psio_0")
        a.shl_r32_i8(RAX, 3)
        a.lea_r64_mem(RDX, R15, OFF_FILE_HANDLES)
        a.add_r64_r64(RDX, RAX)
        a.mov_r64_mem(RCX, RDX, 0)
        a.test_r64_r64(RCX, RCX)
        a.je("rt_psio_0")
        a.mov_mem_r32(RSP, 0x44, R8)
        a.mov_mem_r64(RSP, 0x48, RCX)
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RDX, RAX)
        a.mov_r64_mem(RCX, RSP, 0x48)
        a.mov_r32_mem(R8, RSP, 0x44)
        a.lea_r64_mem(R9, R15, OFF_WIN_WRITTEN)
        a.mov_mem64_i32(RSP, 0x20, 0)
        a.call_rip("IAT_WriteFile")
        a.mov_r32_mem(RAX, R15, OFF_WIN_WRITTEN)
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n2")
        a.cmp_r32_i32(RCX, 3)                # #fclose
        a.jne("rt_psio_n3")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_psio_0")
        a.cmp_r32_i32(RAX, 4)
        a.jge("rt_psio_0")
        a.shl_r32_i8(RAX, 3)
        a.lea_r64_mem(RDX, R15, OFF_FILE_HANDLES)
        a.add_r64_r64(RDX, RAX)
        a.mov_r64_mem(RCX, RDX, 0)
        a.test_r64_r64(RCX, RCX)
        a.je("rt_psio_0")
        a.mov_mem64_i32(RDX, 0, 0)
        a.call_rip("IAT_CloseHandle")
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n3")
        a.cmp_r32_i32(RCX, 4)                # #fexists
        a.jne("rt_psio_n4")
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.call("rt_pe_resolve_path")
        a.mov_r64_r64(RCX, RAX)
        a.call_rip("IAT_GetFileAttributesA")
        a.cmp_r32_i32(RAX, -1)
        a.je("rt_psio_0")
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n4")
        a.cmp_r32_i32(RCX, 5)                # #fdelete
        a.jne("rt_psio_n5")
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.call("rt_pe_resolve_path")
        a.mov_r64_r64(RCX, RAX)
        a.call_rip("IAT_DeleteFileA")
        a.test_r32_r32(RAX, RAX)
        a.je("rt_psio_0")
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n5")
        a.cmp_r32_i32(RCX, 14)               # #argc
        a.jne("rt_psio_n14")
        a.mov_xmm_f32(XMM0, 1.0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_n14")
        a.cmp_r32_i32(RCX, 15)               # #argv
        a.jne("rt_psio_n15")
        a.ucat_pop_xmm(XMM0)
        a.cvttss2si(RAX, XMM0)
        a.mov_mem_r32(RSP, 0x44, RAX)
        a.call_rip("IAT_GetCommandLineA")
        a.mov_mem_r64(RSP, 0x48, RAX)
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r32_mem(R8, RSP, 0x44)
        a.test_r32_r32(R8, R8)
        a.jne("rt_pargv_0")
        a.mov_r64_r64(RCX, RAX)
        a.mov_r64_mem(RDX, RSP, 0x48)
        a.call("rt_pe_cstrcpy")
        a.cvtsi2ss(XMM0, RAX)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pargv_0")
        a.mov_mem8_i8(RAX, 0, 0)
        a.jmp("rt_psio_0")
        a.label("rt_psio_n15")
        a.cmp_r32_i32(RCX, 10)               # #json(src=arg0, key=fmt_buf, dst=arg1)
        a.jne("rt_psio_0")
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.lea_r64_mem(RDX, R15, OFF_FMT_BUF)
        a.call("rt_pe_strstr")
        a.cmp_r32_i32(RAX, 0)
        a.jl("rt_psio_0")
        a.mov_mem_r32(RSP, 0x44, RAX)
        a.lea_r64_mem(RCX, R15, OFF_FMT_BUF)
        a.call("rt_pe_strlen")
        a.mov_mem_r32(RSP, 0x48, RAX)
        a.mov_r32_mem(RCX, RSP, 0x3C)
        a.call("rt_pe_strptr")
        a.mov_r32_mem(RCX, RSP, 0x44)
        a.add_r64_r64(RAX, RCX)
        a.mov_r32_mem(RCX, RSP, 0x48)
        a.add_r64_r64(RAX, RCX)
        a.label("rt_pjs_col")
        a.movzx_r32_mem8(RCX, RAX, 0)
        a.test_r32_r32(RCX, RCX)
        a.je("rt_psio_0")
        a.cmp_r32_i32(RCX, ord(":"))
        a.je("rt_pjs_val")
        a.add_r64_i32(RAX, 1)
        a.jmp("rt_pjs_col")
        a.label("rt_pjs_val")
        a.add_r64_i32(RAX, 1)
        a.movzx_r32_mem8(RCX, RAX, 0)
        a.cmp_r32_i32(RCX, 32)
        a.je("rt_pjs_val")
        a.cmp_r32_i32(RCX, 9)
        a.je("rt_pjs_val")
        a.cmp_r32_i32(RCX, ord('"'))
        a.jne("rt_pjs_num")
        a.add_r64_i32(RAX, 1)
        a.mov_mem_r64(RSP, 0x50, RAX)
        a.mov_r32_mem(RCX, RSP, 0x40)
        a.call("rt_pe_strptr")
        a.mov_r64_r64(RCX, RAX)
        a.mov_r64_mem(RDX, RSP, 0x50)
        a.xor_r32_r32(R8, R8)
        a.label("rt_pjs_strlp")
        a.cmp_r32_i32(R8, 127)
        a.jge("rt_pjs_strdn")
        a.movzx_r32_mem8(RAX, RDX, 0)
        a.test_r32_r32(RAX, RAX)
        a.je("rt_pjs_strdn")
        a.cmp_r32_i32(RAX, ord('"'))
        a.je("rt_pjs_strdn")
        a.mov_mem8_r8(RCX, 0, RAX)
        a.add_r64_i32(RCX, 1)
        a.add_r64_i32(RDX, 1)
        a.add_r32_i32(R8, 1)
        a.jmp("rt_pjs_strlp")
        a.label("rt_pjs_strdn")
        a.mov_mem8_i8(RCX, 0, 0)
        a.cvtsi2ss(XMM0, R8)
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_pjs_num")
        a.mov_r64_r64(RCX, RAX)
        a.call("rt_pe_parse_f32")
        a.ucat_push_xmm(XMM0)
        leave_aligned()
        a.label("rt_psio_0")
        a.xorps(XMM0, XMM0)
        a.ucat_push_xmm(XMM0)
        leave_aligned()


def _emit_program_x64(
    a: X64Asm,
    prog: ucat.UcatProgram,
    *,
    is_pe_exe: bool,
    sfx_wav_labels: Dict[int, str],
) -> Tuple[int, List[str]]:
    """
    Emit bare-silicon x86-64 machine code for the entire compiled UCAT program.
    Every UCAT bytecode pc translates directly to native x86-64 instructions at
    label `uc_<pc>`, with zero VM switch loop at runtime.
    Returns (entry_offset, warnings).
    """
    code = bytes(prog.code)
    warnings: List[str] = []
    color_hint = _detect_color_hint(prog)
    cr_labels = _collect_cr_labels(code)
    has_isr0 = prog.isr_pc[0] != ucat.UCAT_INVALID_PC

    # Validate supported opcodes upfront
    pc_scan = 0
    while pc_scan < len(code):
        op_scan = code[pc_scan]
        if is_pe_exe and op_scan in (
            ucat.OP_RAYCAST, ucat.OP_SPRITE3D, ucat.OP_BLIT2D,
            ucat.OP_SET_PACK, ucat.OP_SET_FOG, ucat.OP_SCARE,
            ucat.OP_TILEMAP, ucat.OP_SPRITE2D,
        ):
            raise ucat.UcatCompileError(
                "2D/2.5D PPU / Asset Pack opcodes (Rc/Sp/Bl/#pack/#fog/#scare/#tilemap/#sprite2d) require JIT / NativeSiliconRunner or `--target c-aot`",
                1, 1,
            )
        if is_pe_exe and op_scan == ucat.OP_SYS_IO and pc_scan + 1 < len(code) and code[pc_scan + 1] in (8, 9):
            raise ucat.UcatCompileError(
                "#tcp / #http socket ops require NativeSiliconRunner (JIT) or `--target c-aot` when building standalone PE64 EXEs",
                1, 1,
            )
        pc_scan = _next_bc_pc(code, pc_scan)

    # 1) Emit runtime HAL helpers first
    _emit_win32_pe_helpers(a, color_hint, sfx_wav_labels, has_isr0, is_pe_exe=is_pe_exe)

    # 2) Startup CRT entry point (PE entry OR JIT entry)
    a.align(16, 0x90)
    entry_offset = a.pos
    if is_pe_exe:
        a.label("pe_main_entry")
        note_s = a.pos
        a.sub_r64_i32(RSP, 0x48)
        a.lea_r64_rip(R15, "DATA_RT_STATE")
        a.lea_r64_rip(R14, "DATA_OP_STACK")
        a.mov_mem_r64(R15, OFF_OP_STACK_PTR, R14)
        a.lea_r64_rip(RAX, "DATA_PROG_STRINGS")
        a.mov_mem_r64(R15, OFF_STRINGS_PTR, RAX)
        a.lea_r64_rip(RAX, "DATA_ARY_POOL")
        a.mov_mem_r64(R15, OFF_ARY_PTR, RAX)
        for ary in prog.arrays:
            for d_i, dv in enumerate(ary.init_data):
                ibits = struct.unpack("<i", struct.pack("<f", float(dv)))[0]
                if ibits != 0:
                    a.mov_mem32_i32(RAX, (ary.base + d_i) * 4, ibits)
        a.mov_mem32_i32(R15, OFF_FIXED_MODE, 0)
        a.mov_mem32_i32(R15, OFF_CSP_DEPTH, 0)
        a.lea_r64_rip(RAX, "DATA_FB")
        a.mov_mem_r64(R15, OFF_FB_PTR, RAX)
        a.mov_mem32_i32(R15, OFF_IS_JIT, 0)
        a.mov_mem32_i32(R15, OFF_DISP_W, RT_DISP_CW if color_hint else RT_DISP_W)
        a.mov_mem32_i32(R15, OFF_DISP_H, RT_DISP_CH if color_hint else RT_DISP_H)
        a.mov_mem32_i32(R15, OFF_COLOR_MODE, 1 if color_hint else 0)
        a.mov_mem32_i32(R15, OFF_TEXT_X, 2)
        a.mov_mem32_i32(R15, OFF_TEXT_Y, 2)
        a.mov_mem32_i32(R15, OFF_DRAW_ARGB, -1)
        a.mov_mem32_i32(R15, OFF_BG_ARGB, -16777216)
        a.mov_mem32_i32(R15, OFF_SCREEN_TARGET, 3)
        a.mov_mem32_i32(R15, OFF_FIXED_MODE, 0)
        a.mov_mem32_i32(R15, OFF_CSP_DEPTH, 0)
        # Seed RNG from hardware RDTSC
        a.rdtsc()
        a.or_r32_r32(RAX, RAX)
        a.mov_mem_r32(R15, OFF_RNG_STATE, RAX)
        # Stdout + StartMs
        a.mov_r32_i32(RCX, -11)  # STD_OUTPUT_HANDLE
        a.call_rip("IAT_GetStdHandle")
        a.mov_mem_r64(R15, OFF_STDOUT, RAX)
        a.call_rip("IAT_GetTickCount64")
        a.mov_mem_r64(R15, OFF_START_MS, RAX)
        if has_isr0:
            a.mov_mem32_i32(R15, OFF_HAS_ISR0, 1)
            a.lea_r64_rip(RAX, f"uc_{prog.isr_pc[0]}")
            a.mov_mem_r64(R15, OFF_ISR0_ADDR, RAX)
        a.xorps(XMM12, XMM12)
        a.xorps(XMM13, XMM13)
        a.xorps(XMM14, XMM14)
        a.xorps(XMM15, XMM15)
        a.mov_mem32_i32(R15, OFF_TIMERS_ACTIVE, 0)
        a.mov_mem32_i32(R15, OFF_TRY_DEPTH, 0)
        a.mov_mem32_i32(R15, OFF_LAST_ERR_CODE, 0)
        a.lea_r64_mem(RAX, RSP, -8)
        a.mov_mem_r64(R15, OFF_MAIN_RSP, RAX)
        a.note(note_s, "CRT init: bind XMM12..15=(N,X,Y,Z), seed RDTSC PRNG")
        a.call("uc_0")
        # Keep GUI window alive briefly? If program ended cleanly (#halt), exit 0 cleanly!
        a.xor_r32_r32(RCX, RCX)
        a.call_rip("IAT_ExitProcess")
    else:
        a.label("jit_main_entry")
        note_s = a.pos
        # Win64 ABI: RCX = RT_STATE*
        a.push_r64(RBX)
        a.push_r64(RSI)
        a.push_r64(RDI)
        a.push_r64(RBP)
        a.push_r64(R12)
        a.push_r64(R13)
        a.push_r64(R14)
        a.push_r64(R15)
        a.sub_r64_i32(RSP, 0x28)
        a.mov_r64_r64(R15, RCX)
        a.mov_mem_r64(R15, OFF_SAVED_RSP, RSP)
        a.mov_r64_mem(R14, R15, OFF_OP_STACK_PTR)
        a.mov_mem32_i32(R15, OFF_DISP_W, RT_DISP_CW if color_hint else RT_DISP_W)
        a.mov_mem32_i32(R15, OFF_DISP_H, RT_DISP_CH if color_hint else RT_DISP_H)
        a.mov_mem32_i32(R15, OFF_COLOR_MODE, 1 if color_hint else 0)
        a.mov_mem32_i32(R15, OFF_TEXT_X, 2)
        a.mov_mem32_i32(R15, OFF_TEXT_Y, 2)
        a.mov_mem32_i32(R15, OFF_DRAW_ARGB, -1)
        a.mov_mem32_i32(R15, OFF_BG_ARGB, -16777216)
        a.mov_mem32_i32(R15, OFF_SCREEN_TARGET, 3)
        a.mov_mem32_i32(R15, OFF_FIXED_MODE, 0)
        a.mov_mem32_i32(R15, OFF_CSP_DEPTH, 0)
        a.rdtsc()
        a.mov_mem_r32(R15, OFF_RNG_STATE, RAX)
        a.xorps(XMM12, XMM12)
        a.xorps(XMM13, XMM13)
        a.xorps(XMM14, XMM14)
        a.xorps(XMM15, XMM15)
        a.mov_mem32_i32(R15, OFF_TIMERS_ACTIVE, 0)
        a.mov_mem32_i32(R15, OFF_TRY_DEPTH, 0)
        a.mov_mem32_i32(R15, OFF_LAST_ERR_CODE, 0)
        if has_isr0:
            a.mov_mem32_i32(R15, OFF_HAS_ISR0, 1)
            a.lea_r64_rip(RAX, f"uc_{prog.isr_pc[0]}")
            a.mov_mem_r64(R15, OFF_ISR0_ADDR, RAX)
        a.lea_r64_mem(RAX, RSP, -8)
        a.mov_mem_r64(R15, OFF_MAIN_RSP, RAX)
        a.note(note_s, "JIT init: save callee-saved regs, load R14=stack R15=state, zero XMM12..15")
        a.call("uc_0")
        a.label("jit_exit_clean")
        a.mov_r64_mem(RSP, R15, OFF_SAVED_RSP)
        a.movss_mem_xmm(R15, OFF_TEMP_REGS + 0, XMM12)
        a.movss_mem_xmm(R15, OFF_TEMP_REGS + 4, XMM13)
        a.movss_mem_xmm(R15, OFF_TEMP_REGS + 8, XMM14)
        a.movss_mem_xmm(R15, OFF_TEMP_REGS + 12, XMM15)
        a.add_r64_i32(RSP, 0x28)
        a.pop_r64(R15)
        a.pop_r64(R14)
        a.pop_r64(R13)
        a.pop_r64(R12)
        a.pop_r64(RBP)
        a.pop_r64(RDI)
        a.pop_r64(RSI)
        a.pop_r64(RBX)
        a.ret()

    # Clean Win64-aligned exit & cleared-block trap
    if is_pe_exe:
        a.label("pe_exit_process")
        a.and_r64_i8(RSP, -16)
        a.sub_r64_i32(RSP, 0x20)
        a.call_rip("IAT_ExitProcess")
    a.label("uc_cleared_trap")
    if is_pe_exe:
        a.mov_r32_i32(RCX, 1)
        a.jmp("pe_exit_process")
    else:
        a.jmp("jit_exit_clean")

    # Map label start_pcs to label IDs for CR() checks
    pc_to_cr_lid: Dict[int, int] = {}
    for lid, lbl in enumerate(prog.labels):
        if lid in cr_labels and lbl.start_pc != ucat.UCAT_INVALID_PC:
            pc_to_cr_lid[lbl.start_pc] = lid

    # 3) Translate each UCAT instruction linearly -> native x86-64 instructions
    pc = 0
    while pc < len(code):
        a.label(f"uc_{pc}")
        if pc in pc_to_cr_lid:
            lid = pc_to_cr_lid[pc]
            base_off = OFF_CLEARED_BITS if lid < 128 else OFF_CLEARED_BITS_HI
            adj_lid = lid if lid < 128 else (lid - 128)
            a.bt_mem32_i8(R15, base_off + (adj_lid >> 5) * 4, adj_lid & 31)
            a.jc("uc_cleared_trap")

        op = code[pc]
        ns = a.pos

        if op == ucat.OP_NOP:
            a.nop()
            a.note(ns, f"@{pc:04X} NOP")
            pc += 1

        elif op == ucat.OP_HALT:
            if is_pe_exe:
                a.xor_r32_r32(RCX, RCX)
                a.jmp("pe_exit_process")
            else:
                a.jmp("jit_exit_clean")
            a.note(ns, f"@{pc:04X} HALT -> native exit")
            pc += 1

        elif op == ucat.OP_CLEARED:
            a.jmp("uc_cleared_trap")
            pc += 1

        elif op == ucat.OP_PUSH_0:
            a.ucat_push_f32(0.0)
            a.note(ns, f"@{pc:04X} PUSH 0.0f")
            pc += 1

        elif op == ucat.OP_PUSH_1:
            a.ucat_push_f32(1.0)
            a.note(ns, f"@{pc:04X} PUSH 1.0f")
            pc += 1

        elif op == ucat.OP_PUSH_I8:
            imm = struct.unpack("b", code[pc + 1:pc + 2])[0]
            a.ucat_push_f32(float(imm))
            a.note(ns, f"@{pc:04X} PUSH_I8 {imm}")
            pc += 2

        elif op == ucat.OP_PUSH_F32:
            val = struct.unpack_from("<f", code, pc + 1)[0]
            a.ucat_push_f32(val)
            a.note(ns, f"@{pc:04X} PUSH_F32 {val:g}")
            pc += 5

        elif op == ucat.OP_POP:
            a.sub_r64_i32(R14, 4)
            pc += 1

        elif op in (ucat.OP_LOAD_N, ucat.OP_LOAD_X, ucat.OP_LOAD_Y, ucat.OP_LOAD_Z):
            ridx = op - ucat.OP_LOAD_N
            a.ucat_push_xmm(UCAT_XMM_REGS[ridx])
            a.note(ns, f"@{pc:04X} LOAD {'NXYZ'[ridx]} (XMM{12 + ridx})")
            pc += 1

        elif op in (ucat.OP_STORE_N, ucat.OP_STORE_X, ucat.OP_STORE_Y, ucat.OP_STORE_Z):
            ridx = op - ucat.OP_STORE_N
            a.ucat_pop_xmm(UCAT_XMM_REGS[ridx])
            a.note(ns, f"@{pc:04X} STORE {'NXYZ'[ridx]} <- XMM{12 + ridx}")
            pc += 1

        elif op == ucat.OP_ARY_LOAD:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            # Clamp bounds cleanly [0, ary.size - 1]
            a.cmp_r32_i32(RAX, 0)
            a.jge(f"al0_{pc}")
            a.xor_r32_r32(RAX, RAX)
            a.label(f"al0_{pc}")
            a.cmp_r32_i32(RAX, ary.size)
            a.jl(f"al1_{pc}")
            a.mov_r32_i32(RAX, max(0, ary.size - 1))
            a.label(f"al1_{pc}")
            a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
            a.movss_xmm_idx4(XMM0, RDX, RAX, ary.base * 4)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} ARY_LOAD {ary.name}[idx]")
            pc += 2

        elif op == ucat.OP_ARY_STORE:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            a.ucat_pop_xmm(XMM0)  # val
            a.ucat_pop_xmm(XMM1)  # idx
            a.cvttss2si(RAX, XMM1)
            a.cmp_r32_i32(RAX, 0)
            a.jl(f"as_{pc}")
            a.cmp_r32_i32(RAX, ary.size)
            a.jge(f"as_{pc}")
            a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
            a.movss_idx4_xmm(RDX, RAX, ary.base * 4, XMM0)
            a.label(f"as_{pc}")
            a.note(ns, f"@{pc:04X} ARY_STORE {ary.name}[idx] = val")
            pc += 2

        elif op == ucat.OP_ARY_LOAD2D:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            a.ucat_pop_xmm(XMM1)  # iy
            a.ucat_pop_xmm(XMM0)  # ix
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.cmp_r32_i32(RCX, 0)
            a.jl(f"al2z_{pc}")
            a.cmp_r32_i32(RDX, 0)
            a.jl(f"al2z_{pc}")
            a.cmp_r32_i32(RCX, ary.dim_x)
            a.jge(f"al2z_{pc}")
            a.cmp_r32_i32(RDX, ary.dim_y)
            a.jge(f"al2z_{pc}")
            a.mov_r32_r32(RAX, RDX)
            a.imul_r32_r32_i32(RAX, RAX, ary.dim_x)
            a.add_r32_r32(RAX, RCX)
            a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
            a.movss_xmm_idx4(XMM0, RDX, RAX, ary.base * 4)
            a.jmp(f"al2p_{pc}")
            a.label(f"al2z_{pc}")
            a.xorps(XMM0, XMM0)
            a.label(f"al2p_{pc}")
            a.ucat_push_xmm(XMM0)
            pc += 2

        elif op == ucat.OP_ARY_STORE2D:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            a.ucat_pop_xmm(XMM2)  # val
            a.ucat_pop_xmm(XMM1)  # iy
            a.ucat_pop_xmm(XMM0)  # ix
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.cmp_r32_i32(RCX, 0)
            a.jl(f"as2e_{pc}")
            a.cmp_r32_i32(RDX, 0)
            a.jl(f"as2e_{pc}")
            a.cmp_r32_i32(RCX, ary.dim_x)
            a.jge(f"as2e_{pc}")
            a.cmp_r32_i32(RDX, ary.dim_y)
            a.jge(f"as2e_{pc}")
            a.mov_r32_r32(RAX, RDX)
            a.imul_r32_r32_i32(RAX, RAX, ary.dim_x)
            a.add_r32_r32(RAX, RCX)
            a.mov_r64_mem(RDX, R15, OFF_ARY_PTR)
            a.movss_idx4_xmm(RDX, RAX, ary.base * 4, XMM2)
            a.label(f"as2e_{pc}")
            pc += 2

        elif op == ucat.OP_CRA:
            a.call("rt_cra")
            a.note(ns, f"@{pc:04X} CRA (zero XMM12..15 & clear FB)")
            pc += 1

        elif op == ucat.OP_CR_BLOCK:
            lid = code[pc + 1]
            base_off = OFF_CLEARED_BITS if lid < 128 else OFF_CLEARED_BITS_HI
            adj_lid = lid if lid < 128 else (lid - 128)
            a.bts_mem32_i8(R15, base_off + (adj_lid >> 5) * 4, adj_lid & 31)
            pc += 2

        elif op == ucat.OP_ADD:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.addss(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} ADD (addss)")
            pc += 1

        elif op == ucat.OP_SUB:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.subss(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} SUB (subss)")
            pc += 1

        elif op == ucat.OP_MUL:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.mulss(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} MUL (mulss)")
            pc += 1

        elif op == ucat.OP_DIV:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.mov_r32_mem(RAX, R15, OFF_TRY_DEPTH)
            a.cmp_r32_i32(RAX, 0)
            a.jle(f"div_ok_{pc}")
            a.xorps(XMM2, XMM2)
            a.ucomiss(XMM1, XMM2)
            a.jne(f"div_ok_{pc}")
            a.mov_r32_i32(RCX, 20)  # UCAT_ERR_DIV_ZERO
            a.jmp("rt_trap_err")
            a.label(f"div_ok_{pc}")
            a.divss(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} DIV (divss)")
            pc += 1

        elif op == ucat.OP_NEG:
            a.ucat_pop_xmm(XMM0)
            a.mov_r32_i32(RAX, 0x80000000)
            a.movd_xmm_r32(XMM1, RAX)
            a.xorps(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_SQRT:
            a.ucat_pop_xmm(XMM0)
            a.sqrtss(XMM0, XMM0)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} SQRT (sqrtss)")
            pc += 1

        elif op == ucat.OP_ABS:
            a.ucat_pop_xmm(XMM0)
            a.mov_r32_i32(RAX, 0x7FFFFFFF)
            a.movd_xmm_r32(XMM1, RAX)
            a.andps(XMM0, XMM1)
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_FLOOR:
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            a.cvtsi2ss(XMM1, RAX)
            a.ucomiss(XMM1, XMM0)
            a.jbe(f"fl_ok_{pc}")
            a.sub_r32_i32(RAX, 1)
            a.cvtsi2ss(XMM1, RAX)
            a.label(f"fl_ok_{pc}")
            a.ucat_push_xmm(XMM1)
            pc += 1

        elif op == ucat.OP_MOD:
            a.ucat_pop_xmm(XMM1)  # b
            a.ucat_pop_xmm(XMM0)  # a
            a.movss_xmm_xmm(XMM2, XMM0)
            a.divss(XMM2, XMM1)
            a.cvttss2si(RAX, XMM2)
            a.cvtsi2ss(XMM2, RAX)
            a.mulss(XMM2, XMM1)
            a.subss(XMM0, XMM2)
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_SIN:
            a.ucat_pop_xmm(XMM0)
            a.x87_trig_xmm0("sin")
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} SIN (x87 fsin)")
            pc += 1

        elif op == ucat.OP_COS:
            a.ucat_pop_xmm(XMM0)
            a.x87_trig_xmm0("cos")
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} COS (x87 fcos)")
            pc += 1

        elif op == ucat.OP_TAN:
            a.ucat_pop_xmm(XMM0)
            a.x87_trig_xmm0("tan")
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} TAN (x87 fptan)")
            pc += 1

        elif op == ucat.OP_EQ:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.ucomiss(XMM0, XMM1)
            a.jp(f"eq0_{pc}")
            a.jne(f"eq0_{pc}")
            a.ucat_push_f32(1.0)
            a.jmp(f"eqe_{pc}")
            a.label(f"eq0_{pc}")
            a.ucat_push_f32(0.0)
            a.label(f"eqe_{pc}")
            pc += 1

        elif op == ucat.OP_NEQ:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.ucomiss(XMM0, XMM1)
            a.jp(f"ne1_{pc}")
            a.jne(f"ne1_{pc}")
            a.ucat_push_f32(0.0)
            a.jmp(f"nee_{pc}")
            a.label(f"ne1_{pc}")
            a.ucat_push_f32(1.0)
            a.label(f"nee_{pc}")
            pc += 1

        elif op == ucat.OP_LT:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.ucomiss(XMM1, XMM0)  # XMM1 > XMM0 <=> XMM0 < XMM1
            a.ja(f"lt1_{pc}")
            a.ucat_push_f32(0.0)
            a.jmp(f"lte_{pc}")
            a.label(f"lt1_{pc}")
            a.ucat_push_f32(1.0)
            a.label(f"lte_{pc}")
            pc += 1

        elif op == ucat.OP_GT:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.ucomiss(XMM0, XMM1)
            a.ja(f"gt1_{pc}")
            a.ucat_push_f32(0.0)
            a.jmp(f"gte_{pc}")
            a.label(f"gt1_{pc}")
            a.ucat_push_f32(1.0)
            a.label(f"gte_{pc}")
            pc += 1

        elif op == ucat.OP_AND:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.xorps(XMM2, XMM2)
            a.ucomiss(XMM0, XMM2)
            a.je(f"an0_{pc}")
            a.ucomiss(XMM1, XMM2)
            a.je(f"an0_{pc}")
            a.ucat_push_f32(1.0)
            a.jmp(f"ane_{pc}")
            a.label(f"an0_{pc}")
            a.ucat_push_f32(0.0)
            a.label(f"ane_{pc}")
            pc += 1

        elif op == ucat.OP_OR:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.xorps(XMM2, XMM2)
            a.ucomiss(XMM0, XMM2)
            a.jne(f"or1_{pc}")
            a.ucomiss(XMM1, XMM2)
            a.jne(f"or1_{pc}")
            a.ucat_push_f32(0.0)
            a.jmp(f"ore_{pc}")
            a.label(f"or1_{pc}")
            a.ucat_push_f32(1.0)
            a.label(f"ore_{pc}")
            pc += 1

        elif op == ucat.OP_JMP:
            target = struct.unpack_from("<H", code, pc + 1)[0]
            if target <= pc:
                a.mov_r32_mem(RAX, R15, OFF_TIMERS_ACTIVE)
                a.test_r32_r32(RAX, RAX)
                a.jle(f"jt_sk_{pc}")
                a.mov_r32_mem(RAX, R15, OFF_TIMER_SPIN)
                a.add_r32_i32(RAX, 1)
                a.mov_mem_r32(R15, OFF_TIMER_SPIN, RAX)
                a.and_r32_i32(RAX, 255)
                a.test_r32_r32(RAX, RAX)
                a.jne(f"jt_sk_{pc}")
                a.call("rt_check_timers")
                a.label(f"jt_sk_{pc}")
            a.jmp(f"uc_{target}")
            a.note(ns, f"@{pc:04X} JMP -> {target:04X}")
            pc += 3

        elif op == ucat.OP_JZ:
            target = struct.unpack_from("<H", code, pc + 1)[0]
            a.ucat_pop_xmm(XMM0)
            a.xorps(XMM1, XMM1)
            a.ucomiss(XMM0, XMM1)
            a.je(f"uc_{target}")
            a.note(ns, f"@{pc:04X} JZ -> {target:04X}")
            pc += 3

        elif op == ucat.OP_CALL:
            target = struct.unpack_from("<H", code, pc + 1)[0]
            a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
            a.add_r64_i32(RAX, 1)
            a.mov_mem_r32(R15, OFF_CSP_DEPTH, RAX)
            a.call(f"uc_{target}")
            a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
            a.sub_r64_i32(RAX, 1)
            a.mov_mem_r32(R15, OFF_CSP_DEPTH, RAX)
            a.note(ns, f"@{pc:04X} CALL -> {target:04X}")
            pc += 3

        elif op == ucat.OP_RET:
            a.ret()
            a.note(ns, f"@{pc:04X} RET")
            pc += 1

        elif op == ucat.OP_ENTER_ARGS:
            argc = min(12, code[pc + 1])
            if argc > 0:
                a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
                a.and_r32_i32(RAX, 31)
                a.imul_r32_r32_i32(RAX, RAX, 12)
                for ai in range(argc - 1, -1, -1):
                    a.ucat_pop_xmm(XMM0)
                    a.movss_idx4_xmm(R15, RAX, OFF_LOCALS + ai * 4, XMM0)
            a.note(ns, f"@{pc:04X} ENTER_ARGS {argc}")
            pc += 2

        elif op == ucat.OP_LOAD_LOCAL:
            slot = code[pc + 1]
            if slot < 12:
                a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
                a.and_r32_i32(RAX, 31)
                a.imul_r32_r32_i32(RAX, RAX, 12)
                a.movss_xmm_idx4(XMM0, R15, RAX, OFF_LOCALS + slot * 4)
            else:
                a.xorps(XMM0, XMM0)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} LOAD_LOCAL #{slot}")
            pc += 2

        elif op == ucat.OP_STORE_LOCAL:
            slot = code[pc + 1]
            a.ucat_pop_xmm(XMM0)
            if slot < 12:
                a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
                a.and_r32_i32(RAX, 31)
                a.imul_r32_r32_i32(RAX, RAX, 12)
                a.movss_idx4_xmm(R15, RAX, OFF_LOCALS + slot * 4, XMM0)
            a.note(ns, f"@{pc:04X} STORE_LOCAL #{slot}")
            pc += 2

        elif op == ucat.OP_SET_FIXED:
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            a.mov_mem_r32(R15, OFF_FIXED_MODE, RAX)
            a.note(ns, f"@{pc:04X} SET_FIXED")
            pc += 1

        elif op == ucat.OP_TO_INT:
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            a.cvtsi2ss(XMM0, RAX)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} I() int32 trunc")
            pc += 1

        elif op == ucat.OP_IMUL:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            a.cvttss2si(RCX, XMM1)
            a.imul_r32_r32(RAX, RCX)
            a.cvtsi2ss(XMM0, RAX)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} IMUL (i32*i32)")
            pc += 1

        elif op == ucat.OP_IDIV:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RCX, XMM1)
            a.cmp_r32_i32(RCX, 0)
            a.jne(f"idiv_ok_{pc}")
            a.xorps(XMM0, XMM0)
            a.jmp(f"idiv_dn_{pc}")
            a.label(f"idiv_ok_{pc}")
            a.cvttss2si(RAX, XMM0)
            a.cdq()
            a.idiv_r32(RCX)
            a.cvtsi2ss(XMM0, RAX)
            a.label(f"idiv_dn_{pc}")
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} IDIV (i32/i32)")
            pc += 1

        elif op == ucat.OP_QMUL:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.mov_xmm_f32(XMM2, 65536.0, RAX)
            a.mulss(XMM0, XMM2)
            a.mulss(XMM1, XMM2)
            a.cvttss2si_r64(RAX, XMM0)
            a.cvttss2si_r64(RCX, XMM1)
            a.imul_r64_r64(RAX, RCX)
            a.sar_r64_i8(RAX, 16)
            a.cvtsi2ss_r64(XMM0, RAX)
            a.divss(XMM0, XMM2)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} QMUL (Q16.16 imul64+sar16)")
            pc += 1

        elif op == ucat.OP_QDIV:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.mov_xmm_f32(XMM2, 65536.0, RAX)
            a.mulss(XMM0, XMM2)
            a.mulss(XMM1, XMM2)
            a.cvttss2si_r64(RCX, XMM1)
            a.test_r64_r64(RCX, RCX)
            a.jne(f"qdiv_ok_{pc}")
            a.xorps(XMM0, XMM0)
            a.jmp(f"qdiv_dn_{pc}")
            a.label(f"qdiv_ok_{pc}")
            a.cvttss2si_r64(RAX, XMM0)
            a.shl_r64_i8(RAX, 16)
            a.cqo()
            a.idiv_r64(RCX)
            a.cvtsi2ss_r64(XMM0, RAX)
            a.divss(XMM0, XMM2)
            a.label(f"qdiv_dn_{pc}")
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} QDIV (Q16.16 shl16+idiv64)")
            pc += 1

        elif op == ucat.OP_SCREEN_TARGET:
            tgt = code[pc + 1]
            a.mov_mem32_i32(R15, OFF_SCREEN_TARGET, tgt)
            pc += 2

        elif op == ucat.OP_PRINT_STR:
            soff = struct.unpack_from("<H", code, pc + 1)[0]
            a.mov_r64_mem(RCX, R15, OFF_STRINGS_PTR)
            if soff:
                a.add_r64_i32(RCX, soff)
            a.call("rt_print_str")
            pc += 3

        elif op == ucat.OP_PRINT_VAR:
            ridx = code[pc + 1] & 3
            a.movss_xmm_xmm(XMM0, UCAT_XMM_REGS[ridx])
            a.call("rt_print_num")
            pc += 2

        elif op == ucat.OP_PRINT_VAL:
            a.ucat_pop_xmm(XMM0)
            a.call("rt_print_num")
            pc += 1

        elif op == ucat.OP_CLS:
            a.call("rt_cls")
            pc += 1

        elif op == ucat.OP_SET_RGB:
            a.ucat_pop_xmm(XMM2)  # b
            a.ucat_pop_xmm(XMM1)  # g
            a.ucat_pop_xmm(XMM0)  # r
            a.cvttss2si(RAX, XMM0)
            a.cvttss2si(RCX, XMM1)
            a.cvttss2si(RDX, XMM2)
            a.and_r32_i32(RAX, 0xFF)
            a.and_r32_i32(RCX, 0xFF)
            a.and_r32_i32(RDX, 0xFF)
            a.shl_r32_i8(RAX, 16)
            a.shl_r32_i8(RCX, 8)
            a.or_r32_r32(RAX, RCX)
            a.or_r32_r32(RAX, RDX)
            a.mov_r32_i32(RCX, -16777216)  # 0xFF000000
            a.or_r32_r32(RAX, RCX)
            a.mov_mem_r32(R15, OFF_DRAW_ARGB, RAX)
            if not is_pe_exe:
                a.mov_r64_mem(RAX, R15, OFF_JIT_DRAW_FN)
                a.test_r64_r64(RAX, RAX)
                a.je(f"rgb_nd_{pc}")
                a.cvttss2si(RAX, XMM0)
                a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RAX)
                a.cvttss2si(RAX, XMM1)
                a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RAX)
                a.cvttss2si(RAX, XMM2)
                a.mov_mem_r32(R15, OFF_PPU_ARGS + 8, RAX)
                a.mov_r32_i32(RDX, 7)
                a.xor_r32_r32(R9, R9)
                a.call("rt_jit_draw")
                a.label(f"rgb_nd_{pc}")
            pc += 1

        elif op in (ucat.OP_SET_COLOR, ucat.OP_CLR_COLOR):
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RAX, XMM0)
            a.and_r32_i32(RAX, 0xFF)
            if not is_pe_exe:
                a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RAX)
            a.lea_r64_rip(RCX, "DATA_COLOR_LUT")
            a.mov_r32_idx4(RAX, RCX, RAX, 0)
            a.mov_mem_r32(R15, OFF_DRAW_ARGB, RAX)
            if not is_pe_exe:
                a.mov_r64_mem(RCX, R15, OFF_JIT_DRAW_FN)
                a.test_r64_r64(RCX, RCX)
                a.je(f"col_nd_{pc}")
                a.mov_r32_i32(RDX, 9 if op == ucat.OP_CLR_COLOR else 8)
                a.xor_r32_r32(R9, R9)
                a.call("rt_jit_draw")
                a.jmp(f"col_dn_{pc}")
                a.label(f"col_nd_{pc}")
            if op == ucat.OP_CLR_COLOR:
                a.mov_mem_r32(R15, OFF_BG_ARGB, RAX)
                a.call("rt_cls")
            if not is_pe_exe:
                a.label(f"col_dn_{pc}")
            pc += 1

        elif op == ucat.OP_BG:
            a.ucat_pop_xmm(XMM2)
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.mov_r32_i32(RCX, 1)
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
                a.call("rt_jit_ppu")
            pc += 1

        elif op == ucat.OP_RAYCAST:
            map_id = code[pc + 1]
            zb_id = code[pc + 2]
            a.ucat_pop_xmm(XMM3)  # anim
            a.ucat_pop_xmm(XMM2)  # pa
            a.ucat_pop_xmm(XMM1)  # py
            a.ucat_pop_xmm(XMM0)  # px
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 12, XMM3)
                a.mov_r32_i32(RCX, 2)
                a.mov_r32_i32(R8, map_id)
                a.mov_r32_i32(R9, zb_id)
                a.call("rt_jit_ppu")
            pc += 3

        elif op in (ucat.OP_SPRITE3D, ucat.OP_BLIT2D, ucat.OP_SET_FOG, ucat.OP_SCARE):
            cmd_map = {
                ucat.OP_SPRITE3D: 3,
                ucat.OP_BLIT2D: 4,
                ucat.OP_SET_FOG: 6,
                ucat.OP_SCARE: 7,
            }
            a.ucat_pop_xmm(XMM3)
            a.ucat_pop_xmm(XMM2)
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 12, XMM3)
                a.mov_r32_i32(RCX, cmd_map[op])
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
                a.call("rt_jit_ppu")
            pc += 1

        elif op == ucat.OP_SET_PACK:
            a.ucat_pop_xmm(XMM0)
            if not is_pe_exe:
                a.cvttss2si(R8, XMM0)
                a.mov_r32_i32(RCX, 5)
                a.xor_r32_r32(R9, R9)
                a.call("rt_jit_ppu")
            pc += 1

        elif op == ucat.OP_TILEMAP:
            map_id = code[pc + 1]
            tiles_id = code[pc + 2]
            a.ucat_pop_xmm(XMM3)  # opt
            a.ucat_pop_xmm(XMM2)  # tile_sz
            a.ucat_pop_xmm(XMM1)  # cam_y
            a.ucat_pop_xmm(XMM0)  # cam_x
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 12, XMM3)
                a.mov_r32_i32(RCX, 8)
                a.mov_r32_i32(R8, map_id)
                a.mov_r32_i32(R9, tiles_id)
                a.call("rt_jit_ppu")
            pc += 3

        elif op == ucat.OP_SPRITE2D:
            sheet_id = code[pc + 1]
            a.ucat_pop_xmm(XMM3)  # flags
            a.ucat_pop_xmm(XMM2)  # size_px
            a.ucat_pop_xmm(XMM1)  # sy
            a.ucat_pop_xmm(XMM0)  # sx
            a.ucat_pop_xmm(XMM4)  # spr_id
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 12, XMM3)
                a.mov_r32_i32(RCX, 9)
                a.mov_r32_i32(R8, sheet_id)
                a.cvttss2si(R9, XMM4)
                a.call("rt_jit_ppu")
            pc += 2

        elif op == ucat.OP_DSP:
            a.ucat_pop_xmm(XMM1)  # y
            a.ucat_pop_xmm(XMM0)  # x
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.mov_mem_r32(R15, OFF_LAST_X, RCX)
            a.mov_mem_r32(R15, OFF_LAST_Y, RDX)
            a.call("rt_pixel")
            pc += 1

        elif op == ucat.OP_UH:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RDX, XMM0)              # x1
            a.mov_r32_mem(RCX, R15, OFF_LAST_X) # x0
            a.mov_r32_mem(R8, R15, OFF_LAST_Y)  # y
            a.mov_mem_r32(R15, OFF_LAST_X, RDX)
            a.call("rt_hline")
            pc += 1

        elif op == ucat.OP_UV:
            a.ucat_pop_xmm(XMM1)
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(R8, XMM1)               # y1
            a.mov_r32_mem(RCX, R15, OFF_LAST_X) # x
            a.mov_r32_mem(RDX, R15, OFF_LAST_Y) # y0
            a.mov_mem_r32(R15, OFF_LAST_Y, R8)
            a.call("rt_vline")
            pc += 1

        elif op == ucat.OP_LINE:
            a.ucat_pop_xmm(XMM3)  # y1
            a.ucat_pop_xmm(XMM2)  # x1
            a.ucat_pop_xmm(XMM1)  # y0
            a.ucat_pop_xmm(XMM0)  # x0
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.cvttss2si(R8, XMM2)
            a.cvttss2si(R9, XMM3)
            a.mov_mem_r32(R15, OFF_LAST_X, R8)
            a.mov_mem_r32(R15, OFF_LAST_Y, R9)
            a.call("rt_line")
            pc += 1

        elif op in (ucat.OP_RECT, ucat.OP_BOX):
            a.ucat_pop_xmm(XMM3)  # h
            a.ucat_pop_xmm(XMM2)  # w
            a.ucat_pop_xmm(XMM1)  # y
            a.ucat_pop_xmm(XMM0)  # x
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.cvttss2si(R8, XMM2)
            a.cvttss2si(R9, XMM3)
            a.call("rt_rect" if op == ucat.OP_RECT else "rt_box")
            pc += 1

        elif op == ucat.OP_CIRCLE:
            filled = code[pc + 1]
            a.ucat_pop_xmm(XMM2)  # r
            a.ucat_pop_xmm(XMM1)  # cy
            a.ucat_pop_xmm(XMM0)  # cx
            a.cvttss2si(RCX, XMM0)
            a.cvttss2si(RDX, XMM1)
            a.cvttss2si(R8, XMM2)
            a.mov_r32_i32(R9, 1 if filled else 0)
            a.call("rt_circle")
            pc += 2

        elif op == ucat.OP_WPRINT_STR:
            has_xy = code[pc + 1]
            soff = struct.unpack_from("<H", code, pc + 2)[0]
            if has_xy:
                a.ucat_pop_xmm(XMM1)  # y
                a.ucat_pop_xmm(XMM0)  # x
                a.cvttss2si(R8, XMM0)
                a.cvttss2si(R9, XMM1)
                a.mov_r32_i32(RDX, 1)
            else:
                a.xor_r32_r32(RDX, RDX)
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
            a.mov_r64_mem(RCX, R15, OFF_STRINGS_PTR)
            if soff:
                a.add_r64_i32(RCX, soff)
            a.call("rt_wprint_str")
            pc += 4

        elif op == ucat.OP_WPRINT_VAL:
            has_xy = code[pc + 1]
            a.ucat_pop_xmm(XMM0)
            if has_xy:
                a.ucat_pop_xmm(XMM2)  # y
                a.ucat_pop_xmm(XMM1)  # x
                a.cvttss2si(R8, XMM1)
                a.cvttss2si(R9, XMM2)
                a.push_r64(R8)
                a.push_r64(R9)
                a.call("rt_fmt_float")
                a.pop_r64(R9)
                a.pop_r64(R8)
                a.mov_r32_i32(RDX, 1)
            else:
                a.call("rt_fmt_float")
                a.xor_r32_r32(RDX, RDX)
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
            a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
            a.call("rt_wprint_str")
            pc += 2

        elif op == ucat.OP_DISPLAY_UNTIL:
            a.call("rt_flush_u")
            a.note(ns, f"@{pc:04X} U -> native GDI blit")
            pc += 1

        elif op == ucat.OP_UCW:
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RCX, XMM0)
            a.call("rt_delay_ms")
            pc += 1

        elif op in (ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
            target = struct.unpack_from("<H", code, pc + 1)[0]
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RDX, XMM0)
            a.lea_r64_rip(RCX, f"uc_{target}")
            a.mov_r32_i32(R8, 1 if op == ucat.OP_UWC_CALL else 0)
            a.xor_r32_r32(R9, R9)
            a.call("rt_arm_timer")
            a.note(ns, f"@{pc:04X} UWC non-blocking -> {target:04X}")
            pc += 3

        elif op == ucat.OP_KEY:
            kid = code[pc + 1]
            a.mov_r32_i32(RCX, kid)
            a.call("rt_key_pressed")
            a.cvtsi2ss(XMM0, RAX)
            a.ucat_push_xmm(XMM0)
            pc += 2

        elif op == ucat.OP_SOUND:
            mode = code[pc + 1]
            if mode == 0:
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RDX, XMM0)
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
            elif mode == 1:
                a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RDX, XMM0)
                a.cvttss2si(R8, XMM1)
                a.xor_r32_r32(R9, R9)
            else:
                a.ucat_pop_xmm(XMM2)
                a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RDX, XMM0)
                a.cvttss2si(R8, XMM1)
                a.cvttss2si(R9, XMM2)
            a.mov_r32_i32(RCX, mode)
            a.call("rt_sound")
            pc += 2

        elif op == ucat.OP_MML:
            soff = struct.unpack_from("<H", code, pc + 1)[0]
            a.mov_r32_i32(RCX, 4)
            a.mov_r32_i32(RDX, soff)
            a.xor_r32_r32(R8, R8)
            a.xor_r32_r32(R9, R9)
            a.call("rt_sound")
            a.mov_xmm_f32(XMM12, 1.0, RAX)
            pc += 3

        elif op == ucat.OP_COMM_BUF:
            bus = code[pc + 1] & 1
            aid = code[pc + 2]
            a.ucat_pop_xmm(XMM2)  # ch
            a.ucat_pop_xmm(XMM1)  # len_p
            a.ucat_pop_xmm(XMM0)  # mode
            if not is_pe_exe:
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 0, XMM0)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 4, XMM1)
                a.movss_mem_xmm(R15, OFF_PPU_ARGS + 8, XMM2)
                a.mov_r64_mem(RAX, R15, OFF_JIT_SYS_FN)
                a.test_r64_r64(RAX, RAX)
                a.je(f"cm_fb_{pc}")
                a.mov_r32_i32(RDX, 10 + bus)
                a.mov_r32_i32(R8, aid)
                a.call("rt_jit_sys")
                a.jmp(f"cm_dn_{pc}")
                a.label(f"cm_fb_{pc}")
                a.mov_xmm_f32(XMM12, 1.0, RAX)
                a.label(f"cm_dn_{pc}")
            else:
                a.mov_xmm_f32(XMM12, 1.0, RAX)
            pc += 3

        elif op == ucat.OP_MUSIC:
            a.ucat_pop_xmm(XMM0)
            a.cvttss2si(RDX, XMM0)
            a.mov_r32_i32(RCX, 3)
            a.xor_r32_r32(R8, R8)
            a.xor_r32_r32(R9, R9)
            a.call("rt_sound")
            pc += 1

        elif op == ucat.OP_RAND:
            a.ucat_pop_xmm(XMM0)
            a.call("rt_rand")
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_INPUT_VAL:
            kind = code[pc + 1]
            if kind == 0:  # #time
                a.call("rt_get_time_ms")
                a.cvtsi2ss(XMM0, RAX)
                a.ucat_push_xmm(XMM0)
            elif kind == 1:  # #mousex
                a.call("rt_update_mouse")
                a.mov_r32_mem(RAX, R15, OFF_MOUSE_X)
                a.cvtsi2ss(XMM0, RAX)
                a.ucat_push_xmm(XMM0)
            elif kind == 2:  # #mousey
                a.call("rt_update_mouse")
                a.mov_r32_mem(RAX, R15, OFF_MOUSE_Y)
                a.cvtsi2ss(XMM0, RAX)
                a.ucat_push_xmm(XMM0)
            else:  # #lastkey
                a.mov_r32_mem(RAX, R15, OFF_LAST_KEY)
                a.cvtsi2ss(XMM0, RAX)
                a.ucat_push_xmm(XMM0)
            pc += 2

        elif op == ucat.OP_SYSCALL:
            sys_id = code[pc + 1]
            str_off = struct.unpack_from("<H", code, pc + 2)[0]
            if not is_pe_exe:
                a.mov_r64_mem(RAX, R15, OFF_JIT_SYS_FN)
                a.test_r64_r64(RAX, RAX)
                a.je(f"sys_fb_{pc}")
                a.mov_r32_i32(RDX, sys_id)
                a.mov_r32_i32(R8, str_off)
                a.call("rt_jit_sys")
                a.jmp(f"sys_dn_{pc}")
                a.label(f"sys_fb_{pc}")
            if sys_id == ucat.SYSCALLS["mus"]:
                a.cvttss2si(RDX, XMM12)
                a.mov_r32_i32(RCX, 3)
                a.xor_r32_r32(R8, R8)
                a.xor_r32_r32(R9, R9)
                a.call("rt_sound")
            if not is_pe_exe:
                a.label(f"sys_dn_{pc}")
            pc += 4

        elif op == ucat.OP_DUP:
            a.movss_xmm_mem(XMM0, R14, -4)
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_RET_VAL:
            a.ucat_pop_xmm(XMM0)
            a.movss_mem_xmm(R15, OFF_RET_VAL, XMM0)
            a.ret()
            pc += 1

        elif op == ucat.OP_PUSH_RET:
            a.movss_xmm_mem(XMM0, R15, OFF_RET_VAL)
            a.ucat_push_xmm(XMM0)
            pc += 1

        elif op == ucat.OP_NOT:
            a.ucat_pop_xmm(XMM0)
            a.xorps(XMM1, XMM1)
            a.ucomiss(XMM0, XMM1)
            a.jne(f"not0_{pc}")
            a.ucat_push_f32(1.0)
            a.jmp(f"notd_{pc}")
            a.label(f"not0_{pc}")
            a.ucat_push_f32(0.0)
            a.label(f"notd_{pc}")
            pc += 1

        elif op == ucat.OP_BITWISE:
            sub = code[pc + 1]
            if sub == 6:  # BNT
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RAX, XMM0)
                a.not_r32(RAX)
            else:
                a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RCX, XMM1)
                a.cvttss2si(RAX, XMM0)
                if sub == 0:
                    a.and_r32_r32(RAX, RCX)
                elif sub == 1:
                    a.or_r32_r32(RAX, RCX)
                elif sub == 2:
                    a.or_r32_r32(RAX, RCX)
                    a.not_r32(RAX)
                elif sub == 3:
                    a.xor_r32_r32(RAX, RCX)
                elif sub == 4:
                    a.and_r32_i32(RCX, 31)
                    a.shl_r32_cl(RAX)
                elif sub == 5:
                    a.and_r32_i32(RCX, 31)
                    a.shr_r32_cl(RAX)
                else:
                    a.xor_r32_r32(RAX, RAX)
            a.cvtsi2ss(XMM0, RAX)
            a.ucat_push_xmm(XMM0)
            pc += 2

        elif op == ucat.OP_MATH_EXT:
            sub = code[pc + 1]
            if sub in (0, 4, 11, 12):
                a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                if sub == 0:
                    a.call("rt_pow_xmm")
                elif sub == 4:
                    a.call("rt_atan2_xmm")
                elif sub == 11:
                    a.minss(XMM0, XMM1)
                else:
                    a.maxss(XMM0, XMM1)
                a.ucat_push_xmm(XMM0)
            elif sub in (13, 14):
                a.ucat_pop_xmm(XMM2)
                a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                if sub == 13:  # CLP(a, lo, hi)
                    a.maxss(XMM0, XMM1)
                    a.minss(XMM0, XMM2)
                else:  # LRP(a, b, t)
                    a.subss(XMM1, XMM0)
                    a.mulss(XMM1, XMM2)
                    a.addss(XMM0, XMM1)
                a.ucat_push_xmm(XMM0)
            else:
                a.ucat_pop_xmm(XMM0)
                if sub == 1:
                    a.xor_r32_r32(RCX, RCX)
                    a.call("rt_asin_acos_xmm")
                elif sub == 2:
                    a.mov_r32_i32(RCX, 1)
                    a.call("rt_asin_acos_xmm")
                elif sub == 3:
                    a.mov_xmm_f32(XMM1, 1.0)
                    a.call("rt_atan2_xmm")
                elif sub == 5:
                    a.xor_r32_r32(RCX, RCX)
                    a.call("rt_ln_xmm")
                elif sub == 6:
                    a.mov_r32_i32(RCX, 1)
                    a.call("rt_ln_xmm")
                elif sub == 7:
                    a.call("rt_exp_xmm")
                elif sub == 8:  # RND
                    a.xorps(XMM1, XMM1)
                    a.ucomiss(XMM0, XMM1)
                    a.jb(f"rndn_{pc}")
                    a.mov_xmm_f32(XMM2, 0.5)
                    a.jmp(f"rndc_{pc}")
                    a.label(f"rndn_{pc}")
                    a.mov_xmm_f32(XMM2, -0.5)
                    a.label(f"rndc_{pc}")
                    a.addss(XMM0, XMM2)
                    a.cvttss2si(RAX, XMM0)
                    a.cvtsi2ss(XMM0, RAX)
                elif sub == 9:  # CEL
                    a.cvttss2si(RAX, XMM0)
                    a.cvtsi2ss(XMM1, RAX)
                    a.ucomiss(XMM0, XMM1)
                    a.jbe(f"celk_{pc}")
                    a.add_r32_i32(RAX, 1)
                    a.cvtsi2ss(XMM1, RAX)
                    a.label(f"celk_{pc}")
                    a.movss_xmm_xmm(XMM0, XMM1)
                elif sub == 10:  # SGN
                    a.xorps(XMM1, XMM1)
                    a.ucomiss(XMM0, XMM1)
                    a.ja(f"sgnp_{pc}")
                    a.jb(f"sgnn_{pc}")
                    a.xorps(XMM0, XMM0)
                    a.jmp(f"sgnd_{pc}")
                    a.label(f"sgnp_{pc}")
                    a.mov_xmm_f32(XMM0, 1.0)
                    a.jmp(f"sgnd_{pc}")
                    a.label(f"sgnn_{pc}")
                    a.mov_xmm_f32(XMM0, -1.0)
                    a.label(f"sgnd_{pc}")
                a.ucat_push_xmm(XMM0)
            pc += 2

        elif op == ucat.OP_STR_LIT:
            mode, sid = code[pc + 1], code[pc + 2]
            soff = struct.unpack_from("<H", code, pc + 3)[0]
            if is_pe_exe:
                a.mov_r32_i32(RCX, mode)
                a.mov_r32_i32(RDX, sid)
                a.mov_r32_i32(R8, soff)
                a.call("rt_pe_str_lit")
            else:
                a.mov_r32_i32(RCX, 1)
                a.mov_r32_i32(RDX, mode)
                a.mov_r32_i32(R8, sid)
                a.mov_r32_i32(R9, soff)
                a.call("rt_jit_v7")
            pc += 5

        elif op == ucat.OP_STR_OP:
            sub, asid, bsid = code[pc + 1], code[pc + 2], code[pc + 3]
            if sub == 11:
                if bsid != 0:
                    a.ucat_pop_xmm(XMM1)
                    a.ucat_pop_xmm(XMM0)
                    a.cvttss2si(RAX, XMM0)
                    a.cvttss2si(RCX, XMM1)
                    a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RAX)
                    a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RCX)
                if is_pe_exe:
                    a.mov_r32_i32(RCX, 11)
                    a.mov_r32_i32(RDX, asid)
                    a.mov_r32_i32(R8, bsid)
                    a.call("rt_pe_str_op")
                else:
                    a.mov_r32_i32(RCX, 2)
                    a.mov_r32_i32(RDX, 11)
                    a.mov_r32_i32(R8, asid)
                    a.mov_r32_i32(R9, bsid)
                    a.call("rt_jit_v7")
                    a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
                    a.mov_r32_i32(RDX, 1 if bsid else 0)
                    a.mov_r32_mem(R8, R15, OFF_PPU_ARGS + 0)
                    a.mov_r32_mem(R9, R15, OFF_PPU_ARGS + 4)
                    a.call("rt_wprint_str")
            else:
                if is_pe_exe:
                    a.mov_r32_i32(RCX, sub)
                    a.mov_r32_i32(RDX, asid)
                    a.mov_r32_i32(R8, bsid)
                    a.call("rt_pe_str_op")
                else:
                    a.mov_r32_i32(RCX, 2)
                    a.mov_r32_i32(RDX, sub)
                    a.mov_r32_i32(R8, asid)
                    a.mov_r32_i32(R9, bsid)
                    a.call("rt_jit_v7")
            pc += 4

        elif op == ucat.OP_FMT:
            sub, arg = code[pc + 1], code[pc + 2]
            soff = struct.unpack_from("<H", code, pc + 3)[0]
            if sub == 5:
                if arg != 0:
                    a.ucat_pop_xmm(XMM1)
                    a.ucat_pop_xmm(XMM0)
                    a.cvttss2si(RAX, XMM0)
                    a.cvttss2si(RCX, XMM1)
                    a.mov_mem_r32(R15, OFF_PPU_ARGS + 0, RAX)
                    a.mov_mem_r32(R15, OFF_PPU_ARGS + 4, RCX)
                if is_pe_exe:
                    a.mov_r32_i32(RCX, 5)
                    a.mov_r32_i32(RDX, arg)
                    a.mov_r32_i32(R8, soff)
                    a.call("rt_pe_fmt")
                else:
                    a.mov_r32_i32(RCX, 3)
                    a.mov_r32_i32(RDX, 5)
                    a.mov_r32_i32(R8, arg)
                    a.mov_r32_i32(R9, soff)
                    a.call("rt_jit_v7")
                    a.lea_r64_mem(RCX, R15, OFF_TEXT_BUF)
                    a.mov_r32_i32(RDX, 1 if arg else 0)
                    a.mov_r32_mem(R8, R15, OFF_PPU_ARGS + 0)
                    a.mov_r32_mem(R9, R15, OFF_PPU_ARGS + 4)
                    a.call("rt_wprint_str")
            else:
                if is_pe_exe:
                    a.mov_r32_i32(RCX, sub)
                    a.mov_r32_i32(RDX, arg)
                    a.mov_r32_i32(R8, soff)
                    a.call("rt_pe_fmt")
                else:
                    a.mov_r32_i32(RCX, 3)
                    a.mov_r32_i32(RDX, sub)
                    a.mov_r32_i32(R8, arg)
                    a.mov_r32_i32(R9, soff)
                    a.call("rt_jit_v7")
            pc += 5

        elif op == ucat.OP_ARY_UTIL:
            sub, aid0, aid1 = code[pc + 1], code[pc + 2], code[pc + 3]
            if aid0 >= len(prog.arrays):
                if sub in (0, 3):
                    a.ucat_pop_xmm(XMM0)
                elif sub == 1:
                    a.ucat_pop_xmm(XMM0)
                a.ucat_push_f32(-1.0 if sub == 3 else 0.0)
            else:
                a0 = prog.arrays[aid0]
                if sub == 2:
                    a.ucat_push_f32(float(a0.size))
                elif sub == 1:
                    a.ucat_pop_xmm(XMM0)
                    a.cvttss2si(R9, XMM0)
                    if aid1 < len(prog.arrays):
                        a1 = prog.arrays[aid1]
                        a.mov_mem32_i32(R15, OFF_PPU_ARGS + 0, a1.base)
                        a.mov_mem32_i32(R15, OFF_PPU_ARGS + 4, a1.size)
                        a.mov_r32_i32(RCX, 1)
                        a.mov_r32_i32(RDX, a0.base)
                        a.mov_r32_i32(R8, a0.size)
                        a.call("rt_ary_util")
                        a.ucat_push_xmm(XMM0)
                    else:
                        a.ucat_push_f32(0.0)
                else:
                    if sub in (0, 3):
                        a.ucat_pop_xmm(XMM0)
                    a.mov_r32_i32(RCX, sub)
                    a.mov_r32_i32(RDX, a0.base)
                    a.mov_r32_i32(R8, a0.size)
                    a.call("rt_ary_util")
                    a.ucat_push_xmm(XMM0)
            pc += 4

        elif op == ucat.OP_TRY_BEGIN:
            catch_pc = struct.unpack_from("<H", code, pc + 1)[0]
            a.mov_r32_mem(RAX, R15, OFF_TRY_DEPTH)
            a.cmp_r32_i32(RAX, 8)
            a.jge(f"try_ovf_{pc}")
            a.mov_r32_r32(RCX, RAX)
            a.shl_r32_i8(RCX, 5)
            a.lea_r64_mem(RDX, R15, OFF_TRY_STACK)
            a.add_r64_r64(RDX, RCX)
            a.lea_r64_rip(R8, f"uc_{catch_pc}")
            a.mov_mem_r64(RDX, 0, R8)
            a.mov_mem_r64(RDX, 8, R14)
            a.mov_mem_r64(RDX, 16, RSP)
            a.mov_r32_mem(R8, R15, OFF_CSP_DEPTH)
            a.mov_mem_r32(RDX, 24, R8)
            a.add_r32_i32(RAX, 1)
            a.mov_mem_r32(R15, OFF_TRY_DEPTH, RAX)
            a.label(f"try_ovf_{pc}")
            pc += 3

        elif op == ucat.OP_TRY_END:
            a.mov_r32_mem(RAX, R15, OFF_TRY_DEPTH)
            a.cmp_r32_i32(RAX, 0)
            a.jle(f"trye_dn_{pc}")
            a.sub_r32_i32(RAX, 1)
            a.mov_mem_r32(R15, OFF_TRY_DEPTH, RAX)
            a.label(f"trye_dn_{pc}")
            pc += 1

        elif op == ucat.OP_SYS_IO:
            sub, arg0, arg1 = code[pc + 1], code[pc + 2], code[pc + 3]
            if sub in (6, 7):  # #pack8/16/32, #unpack8/16/32
                if sub == 6:
                    a.ucat_pop_xmm(XMM1)
                a.ucat_pop_xmm(XMM0)
                if arg0 < len(prog.arrays):
                    ary = prog.arrays[arg0]
                    a.mov_r32_i32(RCX, ary.base)
                    a.mov_r32_i32(RDX, ary.size)
                    a.mov_r32_i32(R8, arg1)
                    a.call("rt_pack_bits" if sub == 6 else "rt_unpack_bits")
                    a.ucat_push_xmm(XMM0)
                else:
                    a.ucat_push_f32(0.0)
            elif sub == 11:  # #every / #stoptimer
                if arg0 < len(prog.labels):
                    lbl = prog.labels[arg0]
                    if arg1 == 0:
                        a.ucat_pop_xmm(XMM0)
                        a.cvttss2si(RDX, XMM0)
                        a.lea_r64_rip(RCX, f"uc_{lbl.start_pc}")
                        a.mov_r32_i32(R8, 1 if lbl.is_func else 0)
                        a.mov_r32_i32(R9, 1)
                        a.call("rt_arm_timer")
                    else:
                        a.lea_r64_rip(RCX, f"uc_{lbl.start_pc}")
                        a.call("rt_cancel_timer")
                    a.cvtsi2ss(XMM0, RAX)
                    a.ucat_push_xmm(XMM0)
                else:
                    if arg1 == 0:
                        a.ucat_pop_xmm(XMM0)
                    a.ucat_push_f32(0.0)
            elif sub == 12:  # #dt
                a.movss_xmm_mem(XMM0, R15, OFF_FRAME_DT_MS)
                a.ucat_push_xmm(XMM0)
            elif sub == 16:  # #throw
                a.ucat_pop_xmm(XMM0)
                a.cvttss2si(RCX, XMM0)
                a.jmp("rt_trap_err")
            elif is_pe_exe:
                a.mov_r32_i32(RCX, sub)
                a.mov_r32_i32(RDX, arg0)
                a.mov_r32_i32(R8, arg1)
                a.call("rt_pe_sys_io")
            else:
                a.mov_r32_i32(RCX, 4)
                a.mov_r32_i32(RDX, sub)
                a.mov_r32_i32(R8, arg0)
                a.mov_r32_i32(R9, arg1)
                a.call("rt_jit_v7")
            pc += 4

        else:
            raise ucat.UcatCompileError(f"Unsupported opcode 0x{op:02X} in x64 backend", 1, 1)

    a.label(f"uc_{len(code)}")
    a.ret()
    if not is_pe_exe:
        a.align(16, 0x90)
        a.label("DATA_FONT_5X7")
        a.emit(build_font_5x7_bytes())
        a.align(16, 0x00)
        a.label("DATA_COLOR_LUT")
        a.emit(build_color_bgra_lut())
    return entry_offset, warnings


# ---------------------------------------------------------------------------
# Standalone Windows PE32+ (x64 .exe) Image Builder
# ---------------------------------------------------------------------------

def _align_up(v: int, align: int) -> int:
    return (v + align - 1) & ~(align - 1)


def _synthesize_sfx_wavs() -> Dict[int, bytes]:
    """Pre-bake compact mono 16-bit 11025Hz PCM WAVs for #sfx(1..8) inside .rdata."""
    engine = ucat.UcatAudioEngine()
    out: Dict[int, bytes] = {}
    for sid in range(1, 9):
        wav = engine.build_sfx(sid)
        if wav:
            out[sid] = wav
    return out


def build_pe64_exe(prog: ucat.UcatProgram, subsystem: int = 3) -> SiliconBuild:
    """
    Assemble UCAT directly into native x86-64 machine code and package into
    a valid standalone Windows PE32+ executable (.exe) with zero VM/runtime.
    """
    a = X64Asm()
    include_sfx = _collect_sfx_used(bytes(prog.code))
    sfx_wavs = _synthesize_sfx_wavs() if include_sfx else {}
    sfx_labels = {sid: f"DATA_WAV_{sid}" for sid in sfx_wavs}

    entry_off, warnings = _emit_program_x64(
        a, prog, is_pe_exe=True, sfx_wav_labels=sfx_labels
    )

    # First layout pass: compute exact RVAs for .text, .rdata, and .data
    file_align = 0x200
    sect_align = 0x1000
    image_base = 0x0000000140000000
    num_sections = 3
    headers_size = _align_up(0x40 + 4 + 20 + 240 + num_sections * 40, file_align)

    # Imports specification
    imports: List[Tuple[str, List[str]]] = [
        ("kernel32.dll", [
            "GetStdHandle", "WriteFile", "ExitProcess",
            "Sleep", "GetTickCount64", "Beep", "GetModuleHandleA",
            "ReadFile", "CreateFileA", "CloseHandle", "DeleteFileA",
            "GetFileAttributesA", "GetLocalTime", "GetCommandLineA", "GetTempPathA",
        ]),
        ("user32.dll", [
            "RegisterClassExA", "CreateWindowExA", "DefWindowProcA",
            "PeekMessageA", "TranslateMessage", "DispatchMessageA",
            "PostQuitMessage", "ShowWindow", "GetDC", "ReleaseDC",
            "GetAsyncKeyState", "GetCursorPos", "ScreenToClient",
            "LoadCursorA", "SetWindowTextA", "AdjustWindowRect",
        ]),
        ("gdi32.dll", ["StretchDIBits"]),
        ("winmm.dll", ["PlaySoundA"]),
    ]

    # Build .rdata blob symbolically (relative offsets within .rdata)
    rdata = bytearray()
    rdata_syms: Dict[str, int] = {}

    def rdata_add(sym: str, payload: bytes, align: int = 4) -> int:
        rem = len(rdata) % align
        if rem:
            rdata.extend(b"\x00" * (align - rem))
        off = len(rdata)
        rdata_syms[sym] = off
        rdata.extend(payload)
        return off

    rdata_add("DATA_VK_MAP", build_vk_table(), 16)
    rdata_add("DATA_FONT_5X7", build_font_5x7_bytes(), 16)
    rdata_add("DATA_COLOR_LUT", build_color_bgra_lut(), 16)
    rdata_add("DATA_WND_CLASS", b"UCATSiliconClass\x00", 4)
    rdata_add("DATA_WND_TITLE", b"UCAT Native Silicon (No VM) - developed by deepdev\x00", 4)
    pstrs = bytes(prog.string_bytes) if prog.string_bytes else b"\x00"
    rdata_add("DATA_PROG_STRINGS", pstrs, 4)
    for sid, wav in sfx_wavs.items():
        rdata_add(sfx_labels[sid], wav, 4)

    # Import metadata placed in .rdata; IAT placed at start of writable .data
    ilt_offs: List[int] = []
    dll_name_offs: List[int] = []
    hint_name_offs: Dict[str, int] = {}

    for dll, funcs in imports:
        dll_name_offs.append(rdata_add(f"DLL_{dll}", dll.encode("ascii") + b"\x00", 2))
        for fn in funcs:
            hn_payload = b"\x00\x00" + fn.encode("ascii") + b"\x00"
            if len(hn_payload) & 1:
                hn_payload += b"\x00"
            hint_name_offs[fn] = rdata_add(f"HN_{fn}", hn_payload, 2)

    # Reserve Import Directory (20 bytes per DLL + 20 terminator)
    while len(rdata) % 8:
        rdata.append(0)
    imp_dir_rdata_off = len(rdata)
    rdata.extend(b"\x00" * ((len(imports) + 1) * 20))
    imp_dir_size = len(imports) * 20

    # Reserve ILT arrays in .rdata
    for idx, (_dll, funcs) in enumerate(imports):
        ilt_offs.append(len(rdata))
        rdata.extend(b"\x00" * ((len(funcs) + 1) * 8))

    # Layout .data: [IAT slots][RT_STATE + Win32 structs][OP_STACK (4096B)][ARY_POOL (8192B)][FB (76800B)]
    data_syms: Dict[str, int] = {}
    data_cursor = 0
    iat_offs: Dict[str, int] = {}
    iat_table_offs: List[int] = []
    for _dll, funcs in imports:
        iat_table_offs.append(data_cursor)
        for fn in funcs:
            iat_offs[f"IAT_{fn}"] = data_cursor
            data_syms[f"IAT_{fn}"] = data_cursor
            data_cursor += 8
        data_cursor += 8  # null terminator
    iat_total_size = data_cursor

    def data_alloc(sym: str, sz: int, align: int = 16) -> int:
        nonlocal data_cursor
        data_cursor = _align_up(data_cursor, align)
        data_syms[sym] = data_cursor
        data_cursor += sz
        return data_syms[sym]

    data_alloc("DATA_RT_STATE", RT_DATA_TOTAL_FIXED, 16)
    data_alloc("DATA_OP_STACK", 4096, 16)
    data_alloc("DATA_ARY_POOL", max(2048, prog.array_pool_used) * 4, 16)
    data_alloc("DATA_FB", RT_MAX_FB_PIXELS * 4, 16)
    data_virtual_size = data_cursor

    # Calculate section RVAs once raw code size is known (fixups don't change code length!)
    text_raw_len = len(a.buf)
    text_rva = sect_align  # 0x1000
    text_vsize = max(text_raw_len, 1)
    rdata_rva = text_rva + _align_up(text_vsize, sect_align)
    rdata_vsize = max(len(rdata), 1)
    data_rva = rdata_rva + _align_up(rdata_vsize, sect_align)
    size_of_image = data_rva + _align_up(data_virtual_size, sect_align)

    # Patch ILT + IAT initial Hint/Name RVAs AND Import Directory descriptors
    iat_init_blob = bytearray(iat_total_size)
    for idx, (_dll, funcs) in enumerate(imports):
        ilt_off = ilt_offs[idx]
        iat_off = iat_table_offs[idx]
        desc_off = imp_dir_rdata_off + idx * 20
        struct.pack_into(
            "<IIIII",
            rdata,
            desc_off,
            rdata_rva + ilt_off,          # OriginalFirstThunk
            0,                            # TimeDateStamp
            0,                            # ForwarderChain
            rdata_rva + dll_name_offs[idx],  # Name RVA
            data_rva + iat_off,           # FirstThunk (IAT RVA)
        )
        for fi, fn in enumerate(funcs):
            hn_rva = rdata_rva + hint_name_offs[fn]
            struct.pack_into("<Q", rdata, ilt_off + fi * 8, hn_rva)
            struct.pack_into("<Q", iat_init_blob, iat_off + fi * 8, hn_rva)

    # Compute exact virtual positions inside flat RVA space relative to .text base (`text_rva`)
    # Remember: rel32 inside X64Asm computes (target_pos - (fixup_off + 4)),
    # so target_pos for a .rdata or .data label = (section_rva - text_rva) + local_off!
    extra_labels: Dict[str, int] = {}
    for sym, off in rdata_syms.items():
        extra_labels[sym] = (rdata_rva - text_rva) + off
    for sym, off in data_syms.items():
        extra_labels[sym] = (data_rva - text_rva) + off

    text_bytes = a.resolve_fixups(extra_labels)

    # Section raw byte blocks padded to FileAlignment (0x200)
    text_raw = text_bytes + b"\x00" * (_align_up(len(text_bytes), file_align) - len(text_bytes))
    rdata_raw = bytes(rdata) + b"\x00" * (_align_up(len(rdata), file_align) - len(rdata))
    # Only initialized IAT portion needs raw bytes on disk; rest of .data is zero-filled BSS virtual space
    data_raw = bytes(iat_init_blob) + b"\x00" * (_align_up(len(iat_init_blob), file_align) - len(iat_init_blob))

    text_ptr_raw = headers_size
    rdata_ptr_raw = text_ptr_raw + len(text_raw)
    data_ptr_raw = rdata_ptr_raw + len(rdata_raw)

    # Assemble DOS stub + NT Headers + Optional Header + Section Headers
    dos_hdr = bytearray(0x40)
    dos_hdr[0:2] = b"MZ"
    struct.pack_into("<I", dos_hdr, 0x3C, 0x40)

    file_hdr = struct.pack(
        "<HHIIIHH",
        0x8664,        # Machine = AMD64
        num_sections,
        int(time.time()) & 0xFFFFFFFF,
        0, 0,
        240,           # SizeOfOptionalHeader (PE32+)
        0x0022,        # Characteristics: EXECUTABLE_IMAGE | LARGE_ADDRESS_AWARE
    )

    opt_hdr = bytearray(240)
    struct.pack_into("<HBB", opt_hdr, 0, 0x020B, 1, 0)         # Magic=PE32+
    struct.pack_into("<II", opt_hdr, 4, len(text_raw), len(rdata_raw) + data_virtual_size)
    struct.pack_into("<III", opt_hdr, 16, text_rva + entry_off, text_rva, 0)
    struct.pack_into("<QII", opt_hdr, 24, image_base, sect_align, file_align)
    struct.pack_into("<HHHHHH", opt_hdr, 40, 6, 0, 1, 0, 6, 0) # OS/Subsys 6.0 (Vista+)
    struct.pack_into("<IIII", opt_hdr, 56, size_of_image, headers_size, 0, (subsystem & 0xFFFF) | (0x8160 << 16))
    # 0x8160 = HIGH_ENTROPY_VA? Keep 0x8140 (NX_COMPAT | TERMINAL_SERVER_AWARE) WITHOUT DYNAMIC_BASE so static rel32 holds (Wait: DYNAMIC_BASE=0!)
    struct.pack_into("<HH", opt_hdr, 68, subsystem, 0x8100)  # NX_COMPAT | TERMINAL_SERVER_AWARE, fixed ImageBase (no ASLR relocation needed)
    struct.pack_into("<QQQQII", opt_hdr, 72, 0x100000, 0x10000, 0x100000, 0x1000, 0, 16)
    # DataDirectory[1] = Import Table, DataDirectory[12] = IAT
    struct.pack_into("<II", opt_hdr, 112 + 1 * 8, rdata_rva + imp_dir_rdata_off, imp_dir_size)
    struct.pack_into("<II", opt_hdr, 112 + 12 * 8, data_rva, iat_total_size)

    def make_sec_hdr(name: bytes, vsize: int, rva: int, raw_sz: int, ptr_raw: int, chars: int) -> bytes:
        nm = name[:8].ljust(8, b"\x00")
        return nm + struct.pack("<IIIIIIHHI", vsize, rva, raw_sz, ptr_raw, 0, 0, 0, 0, chars)

    sec_hdrs = (
        make_sec_hdr(b".text", text_vsize, text_rva, len(text_raw), text_ptr_raw, 0x60000020)
        + make_sec_hdr(b".rdata", rdata_vsize, rdata_rva, len(rdata_raw), rdata_ptr_raw, 0x40000040)
        + make_sec_hdr(b".data", data_virtual_size, data_rva, len(data_raw), data_ptr_raw, 0xC0000040)
    )

    all_hdrs = bytes(dos_hdr) + b"PE\x00\x00" + file_hdr + bytes(opt_hdr) + sec_hdrs
    all_hdrs += b"\x00" * (headers_size - len(all_hdrs))

    pe_bytes = all_hdrs + text_raw + rdata_raw + data_raw
    return SiliconBuild(
        target="x64-exe",
        program=prog,
        native_bytes=text_bytes,
        output_bytes=pe_bytes,
        entry_offset=entry_off,
        color_mode_hint=_detect_color_hint(prog),
        warnings=warnings,
        notes=a.notes,
    )


# ---------------------------------------------------------------------------
# In-Process x86-64 Bare-Silicon JIT Execution (VirtualAlloc + ctypes)
# ---------------------------------------------------------------------------

def _v7_jit_dispatch(
    host: ucat.UcatVM,
    rt_addr: int,
    stack_buf,
    kind: int,
    sub: int,
    arg0: int,
    arg1: int,
    log_fn=None,
) -> int:
    """Shared JIT host bridge for OP_STR_LIT, OP_STR_OP, OP_FMT, and OP_SYS_IO."""
    base_sp = ctypes.c_uint64.from_address(rt_addr + OFF_OP_STACK_PTR).value
    cur_sp = ctypes.c_uint64.from_address(rt_addr + OFF_JIT_V7_SP).value
    depth = max(0, min(1023, (cur_sp - base_sp) // 4))
    host.stack = [float(stack_buf[i]) for i in range(depth)]

    def emit_log(msg: str) -> None:
        host._log_screen(msg)
        if log_fn is not None and msg not in host.logs[-1:]:
            pass
        if log_fn is not None:
            log_fn(msg)

    def stage_text_buf(s: str) -> None:
        raw = s.encode("utf-8", errors="replace")[:127] + b"\x00"
        ctypes.memmove(rt_addr + OFF_TEXT_BUF, raw, len(raw))

    if kind == 1:  # OP_STR_LIT
        mode, sid, soff = sub, arg0, arg1
        txt = host._read_str(soff)
        if sid < ucat.UCAT_MAX_STR_VARS:
            if mode == 0:
                host.str_vars[sid] = txt[:ucat.UCAT_STR_VAR_LEN - 1]
            else:
                host.str_vars[sid] = (host.str_vars[sid] + txt)[:ucat.UCAT_STR_VAR_LEN - 1]
        if mode != 0:
            host.stack.append(float(len(host.str_vars[sid])) if sid < ucat.UCAT_MAX_STR_VARS else 0.0)
    elif kind == 2:  # OP_STR_OP
        asid, bsid = arg0, arg1
        if sub == 0 and asid < ucat.UCAT_MAX_STR_VARS and bsid < ucat.UCAT_MAX_STR_VARS:
            host.str_vars[asid] = host.str_vars[bsid]
        elif sub == 1:
            src = host.str_vars[bsid] if bsid < ucat.UCAT_MAX_STR_VARS else host.fmt_buf
            if asid < ucat.UCAT_MAX_STR_VARS:
                host.str_vars[asid] = (host.str_vars[asid] + src)[:ucat.UCAT_STR_VAR_LEN - 1]
            host.stack.append(float(len(host.str_vars[asid])) if asid < ucat.UCAT_MAX_STR_VARS else 0.0)
        elif sub == 2:
            host.stack.append(float(len(host.str_vars[asid])) if asid < ucat.UCAT_MAX_STR_VARS else 0.0)
        elif sub == 3:
            cnt, st = int(host.stack.pop()), int(host.stack.pop())
            if asid < ucat.UCAT_MAX_STR_VARS and bsid < ucat.UCAT_MAX_STR_VARS:
                st = max(0, st)
                host.str_vars[asid] = host.str_vars[bsid][st:st + max(0, cnt)][:ucat.UCAT_STR_VAR_LEN - 1]
                host.stack.append(float(len(host.str_vars[asid])))
            else:
                host.stack.append(0.0)
        elif sub == 4:
            hay = host.str_vars[asid] if asid < ucat.UCAT_MAX_STR_VARS else ""
            ndl = host.str_vars[bsid] if bsid < ucat.UCAT_MAX_STR_VARS else host.fmt_buf
            host.stack.append(float(hay.find(ndl)))
        elif sub == 5:
            sa = host.str_vars[asid] if asid < ucat.UCAT_MAX_STR_VARS else ""
            sb = host.str_vars[bsid] if bsid < ucat.UCAT_MAX_STR_VARS else host.fmt_buf
            host.stack.append(-1.0 if sa < sb else (1.0 if sa > sb else 0.0))
        elif sub == 6:
            c = int(host.stack.pop()) & 0xFF
            if asid < ucat.UCAT_MAX_STR_VARS:
                host.str_vars[asid] = chr(c)
            host.stack.append(1.0)
        elif sub == 7:
            idx = int(host.stack.pop())
            s = host.str_vars[asid] if asid < ucat.UCAT_MAX_STR_VARS else ""
            host.stack.append(float(ord(s[idx])) if 0 <= idx < len(s) else -1.0)
        elif sub == 8:
            v = host.stack.pop()
            if asid < ucat.UCAT_MAX_STR_VARS:
                host.str_vars[asid] = host._fmt_num(v)[:ucat.UCAT_STR_VAR_LEN - 1]
            host.stack.append(float(len(host.str_vars[asid])) if asid < ucat.UCAT_MAX_STR_VARS else 0.0)
        elif sub == 9:
            s = host.str_vars[asid].strip() if asid < ucat.UCAT_MAX_STR_VARS else ""
            try:
                host.stack.append(ucat.f32(float(s)))
            except ValueError:
                host.stack.append(0.0)
        elif sub == 10 and asid < ucat.UCAT_MAX_STR_VARS:
            emit_log(host.str_vars[asid])
        elif sub == 11:
            stage_text_buf(host.str_vars[asid] if asid < ucat.UCAT_MAX_STR_VARS else "")
        elif sub in (12, 13):
            prm = (host.str_vars[bsid] if bsid < ucat.UCAT_MAX_STR_VARS else host.fmt_buf) if sub == 13 else ""
            if sub == 13 and prm:
                emit_log(prm)
            if asid < ucat.UCAT_MAX_STR_VARS:
                if host.input_queue:
                    line_in = host.input_queue.pop(0)
                elif host.input_prompt_fn is not None:
                    line_in = str(host.input_prompt_fn(prm) or "")
                else:
                    try:
                        line_in = input(prm) if sys.stdin and not sys.stdin.closed else ""
                    except Exception:
                        line_in = ""
                host.str_vars[asid] = line_in[:ucat.UCAT_STR_VAR_LEN - 1]
                host.stack.append(float(len(host.str_vars[asid])))
            else:
                host.stack.append(0.0)
    elif kind == 3:  # OP_FMT
        arg, soff = arg0, arg1
        if sub == 0:
            host.fmt_buf = ""
        elif sub == 1:
            host.fmt_buf = (host.fmt_buf + host._read_str(soff))[:ucat.UCAT_STR_VAR_LEN - 1]
        elif sub == 2:
            host.fmt_buf = (host.fmt_buf + host._fmt_num(host.stack.pop()))[:ucat.UCAT_STR_VAR_LEN - 1]
        elif sub == 3 and arg < ucat.UCAT_MAX_STR_VARS:
            host.fmt_buf = (host.fmt_buf + host.str_vars[arg])[:ucat.UCAT_STR_VAR_LEN - 1]
        elif sub == 4:
            emit_log(host.fmt_buf)
        elif sub == 5:
            stage_text_buf(host.fmt_buf)
        elif sub == 6:
            if arg < ucat.UCAT_MAX_STR_VARS:
                host.str_vars[arg] = host.fmt_buf[:ucat.UCAT_STR_VAR_LEN - 1]
            host.stack.append(float(len(host.fmt_buf)))
    elif kind == 4:  # OP_SYS_IO
        err_str, res_val = host._exec_sys_io(sub, arg0, arg1)
        if err_str is not None:
            return -int(ucat.UCAT_ERR_CODES.get(err_str, 26))
        host.stack.append(float(res_val))

    new_depth = min(1023, len(host.stack))
    for i in range(new_depth):
        stack_buf[i] = ctypes.c_float(host.stack[i]).value
    ctypes.c_uint64.from_address(rt_addr + OFF_JIT_V7_SP).value = base_sp + new_depth * 4
    return 0


def run_x64_jit(
    prog: ucat.UcatProgram,
    *,
    keys: Optional[Dict[int, bool]] = None,
    max_ticks: int = 2000,
    no_sleep: bool = False,
    cli_args: Optional[List[str]] = None,
    input_lines: Optional[List[str]] = None,
) -> Dict[str, object]:
    """
    Compile UCAT directly into x86-64 machine code in executable RAM and invoke it
    straight on the host CPU (no bytecode interpreter loop).
    """
    if sys.platform != "win32" or struct.calcsize("P") != 8:
        raise RuntimeError("x64-jit native execution requires 64-bit Windows")

    a = X64Asm()
    entry_off, warnings = _emit_program_x64(a, prog, is_pe_exe=False, sfx_wav_labels={})
    raw_code = a.resolve_fixups()

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
    kernel32.VirtualAlloc.restype = ctypes.c_void_p
    kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
    kernel32.VirtualFree.restype = ctypes.c_int

    MEM_COMMIT_RESERVE = 0x3000
    PAGE_EXECUTE_READWRITE = 0x40
    code_size = max(4096, _align_up(len(raw_code), 4096))
    code_ptr = kernel32.VirtualAlloc(None, code_size, MEM_COMMIT_RESERVE, PAGE_EXECUTE_READWRITE)
    if not code_ptr:
        raise OSError("VirtualAlloc(PAGE_EXECUTE_READWRITE) failed")

    # Backing buffers for native execution
    rt_buf = (ctypes.c_uint8 * RT_DATA_TOTAL_FIXED)()
    stack_buf = (ctypes.c_float * 1024)()
    ary_buf = (ctypes.c_float * max(2048, ucat.UCAT_MAX_ARRAY_POOL))()
    for _a in prog.arrays:
        if _a.init_data:
            for _di, _dv in enumerate(_a.init_data[:_a.size]):
                ary_buf[_a.base + _di] = float(_dv)
    fb_buf = (ctypes.c_uint32 * RT_MAX_FB_PIXELS)()
    str_bytes = bytes(prog.string_bytes) if prog.string_bytes else b"\x00"
    str_buf = ctypes.create_string_buffer(str_bytes)

    logs: List[str] = []
    flushes = [0]
    sounds: List[Tuple[int, int, int, int]] = []
    keys_state = dict(keys or {})
    t_start = time.monotonic()

    @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p)
    def cb_print_str(_ctx, s_ptr):
        if s_ptr:
            logs.append(s_ptr.decode("utf-8", errors="replace"))

    @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_float)
    def cb_print_num(_ctx, val):
        iv = int(val)
        logs.append(str(iv) if float(iv) == val else f"{val:.3f}")

    @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
    def cb_key(_ctx, kid):
        if keys_state.get(kid, False):
            return 1
        if kid == ucat.KEYS["any"] and any(keys_state.values()):
            return 1
        return 0

    @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
    def cb_flush(_ctx, _fb, _w, _h):
        flushes[0] += 1

    @ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
    def cb_time(_ctx):
        return int((time.monotonic() - t_start) * 1000.0) & 0xFFFFFFFF

    @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)
    def cb_delay(_ctx, ms):
        if not no_sleep:
            time.sleep(min(ms, 250) / 1000.0)

    @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
    def cb_sound(_ctx, mode, a0, b0, c0):
        sounds.append((mode, a0, b0, c0))

    v7_host = ucat.UcatVM(prog)
    v7_host.ary_pool = ary_buf
    if cli_args is not None:
        v7_host.set_cli_args(cli_args)
    if input_lines:
        for _ln in input_lines:
            v7_host.push_input(_ln)

    try:
        ctypes.memmove(code_ptr, raw_code, len(raw_code))
        rt_addr = ctypes.addressof(rt_buf)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
        def cb_v7(_ctx, kind, sub, arg0, arg1):
            return _v7_jit_dispatch(v7_host, rt_addr, stack_buf, kind, sub, arg0, arg1, log_fn=logs.append)

        def write_u64(off: int, val: int) -> None:
            ctypes.c_uint64.from_address(rt_addr + off).value = val

        def write_i32(off: int, val: int) -> None:
            ctypes.c_int32.from_address(rt_addr + off).value = val

        write_u64(OFF_OP_STACK_PTR, ctypes.addressof(stack_buf))
        write_u64(OFF_STRINGS_PTR, ctypes.addressof(str_buf))
        write_u64(OFF_ARY_PTR, ctypes.addressof(ary_buf))
        write_u64(OFF_FB_PTR, ctypes.addressof(fb_buf))
        write_i32(OFF_IS_JIT, 1)
        write_i32(OFF_MAX_FLUSHES, int(max_ticks))
        write_u64(OFF_JIT_PRINT_STR, ctypes.cast(cb_print_str, ctypes.c_void_p).value)
        write_u64(OFF_JIT_PRINT_NUM, ctypes.cast(cb_print_num, ctypes.c_void_p).value)
        write_u64(OFF_JIT_KEY_FN, ctypes.cast(cb_key, ctypes.c_void_p).value)
        write_u64(OFF_JIT_FLUSH_FN, ctypes.cast(cb_flush, ctypes.c_void_p).value)
        write_u64(OFF_JIT_TIME_FN, ctypes.cast(cb_time, ctypes.c_void_p).value)
        write_u64(OFF_JIT_DELAY_FN, ctypes.cast(cb_delay, ctypes.c_void_p).value)
        write_u64(OFF_JIT_SOUND_FN, ctypes.cast(cb_sound, ctypes.c_void_p).value)
        write_u64(OFF_JIT_V7_FN, ctypes.cast(cb_v7, ctypes.c_void_p).value)

        entry_fn = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(code_ptr + entry_off)
        t0 = time.perf_counter()
        entry_fn(rt_addr)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        err_code = int(ctypes.c_int32.from_address(rt_addr + OFF_LAST_ERR_CODE).value)

        regs = {
            "N": ctypes.c_float.from_address(rt_addr + OFF_TEMP_REGS + 0).value,
            "X": ctypes.c_float.from_address(rt_addr + OFF_TEMP_REGS + 4).value,
            "Y": ctypes.c_float.from_address(rt_addr + OFF_TEMP_REGS + 8).value,
            "Z": ctypes.c_float.from_address(rt_addr + OFF_TEMP_REGS + 12).value,
        }
        return {
            "regs": regs,
            "logs": logs,
            "flushes": flushes[0],
            "sounds": sounds,
            "elapsed_ms": elapsed_ms,
            "code_bytes": len(raw_code),
            "ary_pool": [ary_buf[i] for i in range(max(0, prog.array_pool_used))],
            "str_vars": list(v7_host.str_vars),
            "err_code": err_code,
            "fb": [fb_buf[i] for i in range((RT_DISP_CW * RT_DISP_CH) if _detect_color_hint(prog) else (RT_DISP_W * RT_DISP_H))],
            "warnings": warnings,
        }
    finally:
        v7_host.close()
        kernel32.VirtualFree(code_ptr, 0, 0x8000)


# ---------------------------------------------------------------------------
# Zero-VM Native x86-64 Silicon Interactive Engine (Full PPU + 2D + Audio)
# ---------------------------------------------------------------------------

def is_native_silicon_supported() -> bool:
    return sys.platform == "win32" and struct.calcsize("P") == 8


def _detect_uses_ppu(prog: ucat.UcatProgram) -> bool:
    code = prog.code
    pc = 0
    while pc < len(code):
        if code[pc] in (
            ucat.OP_BG, ucat.OP_RAYCAST, ucat.OP_SPRITE3D, ucat.OP_BLIT2D,
            ucat.OP_SET_PACK, ucat.OP_SET_FOG, ucat.OP_SCARE,
            ucat.OP_TILEMAP, ucat.OP_SPRITE2D,
        ):
            return True
        pc = _next_bc_pc(code, pc)
    return False


class NativeSiliconRunner:
    """
    Executes ANY compiled UcatProgram (including Spooky's Mansion, DOOM E1M1,
    Snake, and Game Studio apps) natively on x86-64 CPU machine code (`VirtualAlloc`)
    with ZERO bytecode switch interpreter loop!
    """

    def __init__(
        self,
        prog: ucat.UcatProgram,
        hd_mode: bool = False,
        no_sleep: bool = True,
    ) -> None:
        if not is_native_silicon_supported():
            raise RuntimeError("NativeSiliconRunner requires 64-bit Windows")
        if not prog.valid:
            raise RuntimeError("Cannot execute invalid UcatProgram natively")

        import numpy as np
        self.np = np
        self.prog = prog
        self.is_native = True
        self.no_sleep = bool(no_sleep)
        self.uses_ppu = _detect_uses_ppu(prog)
        self.color_hint = _detect_color_hint(prog)

        # Host PPU/framebuffer/sprite container ONLY (host.run() is NEVER invoked!)
        self.host = ucat.UcatVM(prog, hd_mode=hd_mode)
        if self.color_hint:
            self.host.color_mode = True
            self.host._ensure_color()

        pool_len = max(2048, ucat.UCAT_MAX_ARRAY_POOL)
        self._ary_np = np.zeros(pool_len, dtype=np.float32)
        for a_info in prog.arrays:
            if a_info.init_data:
                n_init = min(len(a_info.init_data), a_info.size, pool_len - a_info.base)
                self._ary_np[a_info.base:a_info.base + n_init] = a_info.init_data[:n_init]
        self.host.ary_pool = self._ary_np

        a = X64Asm()
        self.entry_off, self.warnings = _emit_program_x64(
            a, prog, is_pe_exe=False, sfx_wav_labels={}
        )
        self.raw_code = a.resolve_fixups()
        self.native_code_bytes = len(self.raw_code)

        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._kernel32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
        self._kernel32.VirtualAlloc.restype = ctypes.c_void_p
        self._kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32]
        self._kernel32.VirtualFree.restype = ctypes.c_int

        code_size = max(4096, _align_up(len(self.raw_code), 4096))
        self._code_ptr = self._kernel32.VirtualAlloc(None, code_size, 0x3000, 0x40)
        if not self._code_ptr:
            raise OSError("VirtualAlloc(PAGE_EXECUTE_READWRITE) failed")
        ctypes.memmove(self._code_ptr, self.raw_code, len(self.raw_code))

        self._rt_buf = (ctypes.c_uint8 * RT_DATA_TOTAL_FIXED)()
        self._rt_addr = ctypes.addressof(self._rt_buf)
        self._stack_buf = (ctypes.c_float * 1024)()
        self._fb_buf = (ctypes.c_uint32 * RT_MAX_FB_PIXELS)()
        self._fb_np = np.ctypeslib.as_array(self._fb_buf)
        str_bytes = bytes(prog.string_bytes) if prog.string_bytes else b"\x00"
        self._str_buf = ctypes.create_string_buffer(str_bytes)

        self.halted = False
        self.last_err = "OK"
        self.wait_remaining_ms = 0
        self._started = False
        self._closed = False
        self._has_yielded_frame = False
        self._frame_ready = threading.Event()
        self._next_frame = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._t_start = time.monotonic()

        self._init_callbacks()
        self._write_rt_pointers()
        try:
            self.host._mc_x64_fn = get_mc_dda_x64()
        except Exception:
            self.host._mc_x64_fn = None

    def _w64(self, off: int, val: int) -> None:
        ctypes.c_uint64.from_address(self._rt_addr + off).value = val

    def _w32(self, off: int, val: int) -> None:
        ctypes.c_int32.from_address(self._rt_addr + off).value = val

    def _r32(self, off: int) -> int:
        return int(ctypes.c_int32.from_address(self._rt_addr + off).value)

    def _rf32(self, off: int) -> float:
        return float(ctypes.c_float.from_address(self._rt_addr + off).value)

    def _wf32(self, off: int, val: float) -> None:
        ctypes.c_float.from_address(self._rt_addr + off).value = float(val)

    def _init_callbacks(self) -> None:
        h = self.host
        np = self.np

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_char_p)
        def cb_print_str(_ctx, s_ptr):
            tgt = self._r32(OFF_SCREEN_TARGET)
            self._w32(OFF_SCREEN_TARGET, 3)
            msg = s_ptr.decode("utf-8", errors="replace") if s_ptr else ""
            h.logs.append(msg)
            h.log_targets.append(tgt)

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_float)
        def cb_print_num(_ctx, val):
            tgt = self._r32(OFF_SCREEN_TARGET)
            self._w32(OFF_SCREEN_TARGET, 3)
            msg = h._fmt_num(float(val))
            h.logs.append(msg)
            h.log_targets.append(tgt)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int)
        def cb_key(_ctx, kid):
            if kid == 255:
                for kidx in range(1, 255):
                    if h.keys[kidx] or h.latched_keys[kidx]:
                        h.latched_keys[kidx] = False
                        h.last_key = kidx
                        self._w32(OFF_LAST_KEY, kidx)
                        return 1
                return 0
            if 0 <= kid < 256:
                pressed = h.keys[kid] or h.latched_keys[kid]
                h.latched_keys[kid] = False
                if pressed:
                    h.last_key = kid
                    self._w32(OFF_LAST_KEY, kid)
                    return 1
            return 0

        @ctypes.CFUNCTYPE(ctypes.c_uint32, ctypes.c_void_p)
        def cb_time(_ctx):
            return int((time.monotonic() - self._t_start) * 1000.0) & 0xFFFFFFFF

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_uint32)
        def cb_delay(_ctx, ms):
            if self.no_sleep:
                self.wait_remaining_ms = min(1000, int(self.wait_remaining_ms) + max(0, int(ms)))
            elif not self._closed:
                time.sleep(min(int(ms), 120) / 1000.0)

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
        def cb_sound(_ctx, mode, a0, b0, c0):
            if mode == 0:
                h.audio_events.append(("sfx", int(a0)))
                h.syscalls.append(f"#sfx({int(a0)})")
            elif mode == 1:
                h.audio_events.append(("tone", float(a0), float(b0), 0))
                h.syscalls.append(f"#beep({int(a0)}, {int(b0)})")
            elif mode == 2:
                h.audio_events.append(("tone", float(a0), float(b0), int(c0)))
                h.syscalls.append(f"#tone({int(a0)}, {int(b0)}, w={int(c0)})")
            elif mode == 3:
                h.music_track = int(a0)
                h.audio_events.append(("mus", int(a0)))
                h.syscalls.append(f"#mus({int(a0)})")
            elif mode == 4:
                mml_txt = h._read_str(int(a0))
                h.mml_active = mml_txt.strip().lower() not in ("stop", "off", "")
                h.audio_events.append(("mml", mml_txt))
                h.syscalls.append(f"#mml({mml_txt!r})")

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_float), ctypes.c_int)
        def cb_ppu(_ctx, cmd, args, packed):
            if cmd == 1:  # Bg(pa, mode, tint)
                h._ppu_bg(float(args[0]), int(args[1]), int(args[2]))
            elif cmd == 2:  # Rc(map, zb, px, py, pa, anim)
                mid = packed & 0xFFFF
                zid = (packed >> 16) & 0xFFFF
                h._ppu_raycast(mid, zid, float(args[0]), float(args[1]), float(args[2]), int(args[3]))
            elif cmd == 3:  # Sp(sid, wx, wy, shade)
                h._ppu_sprite3d(int(args[0]), float(args[1]), float(args[2]), int(args[3]))
            elif cmd == 4:  # Bl(iid, sx, sy, opt)
                h._ppu_blit2d(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
            elif cmd == 5:  # #pack(id)
                pid = max(0, packed & 0xFFFF)
                old = h.ppu_pack
                h.ppu_pack = pid
                if pid != old:
                    h.cfb = None
                    h.display_cfb = None
                    h.rgb_fb = None
                    h.display_rgb_fb = None
                    if pid == 1:
                        h._ensure_spooky_pack()
                        h._init_grid_cache()
                    elif pid == 2:
                        h._ensure_minecraft_pack()
                        h._init_grid_cache()
                    h.audio_events.append(("pack", pid))
            elif cmd == 6:  # #fog(dist, r, g, b)
                h.fog_dist = float(args[0])
                h.fog_rgb = (
                    max(0, min(255, int(args[1]))),
                    max(0, min(255, int(args[2]))),
                    max(0, min(255, int(args[3]))),
                )
            elif cmd == 7:  # #scare(uid, sx, sy, opt)
                h._sp_scare(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
            elif cmd == 8:  # #tilemap(map, tiles, cam_x, cam_y, tile_sz, opt)
                mid = packed & 0xFFFF
                tid = (packed >> 16) & 0xFFFF
                h._ppu_tilemap(mid, tid, float(args[0]), float(args[1]), int(args[2]), int(args[3]))
            elif cmd == 9:  # #sprite2d(sheet, id, sx, sy, size_px, flags)
                sid = packed & 0xFFFF
                spr_id = (packed >> 16) & 0xFFFF
                h._ppu_sprite2d(sid, spr_id, float(args[0]), float(args[1]), int(args[2]), int(args[3]))

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.POINTER(ctypes.c_int32), ctypes.c_void_p)
        def cb_draw(_ctx, op, args, ptr):
            if op == 0:  # cls
                h.text_x, h.text_y, h.last_x, h.last_y = 2, 2, 0, 0
                h.fb[:] = b"\x00" * len(h.fb)
                if h.color_mode and h.cfb is not None:
                    h.cfb.fill(0)
                    if h.pc_rgb_mode and h.rgb_fb is not None:
                        h.rgb_fb.fill(0)
            elif op == 1:  # wprint_str
                has_xy = int(args[0])
                sx = int(args[1]) if has_xy else h.text_x
                sy = int(args[2]) if has_xy else h.text_y
                s = ctypes.cast(ptr, ctypes.c_char_p).value.decode("utf-8", errors="replace") if ptr else ""
                h._draw_text(sx, sy, s, advance_cursor=(has_xy == 0))
            elif op == 2:  # rect
                h._draw_rect(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
            elif op == 3:  # box
                h._draw_box(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
            elif op == 4:  # line
                h._draw_line(int(args[0]), int(args[1]), int(args[2]), int(args[3]))
                h.last_x, h.last_y = int(args[2]), int(args[3])
            elif op == 5:  # pixel
                h.last_x, h.last_y = int(args[0]), int(args[1])
                h._set_pixel(h.last_x, h.last_y)
            elif op == 6:  # circle
                h._draw_circle(int(args[0]), int(args[1]), int(args[2]), bool(args[3]))
            elif op == 7:  # set_rgb
                h._set_rgb_color(int(args[0]), int(args[1]), int(args[2]))
            elif op == 8:  # set_color
                h.color_mode = True
                h.draw_color = int(args[0]) & 0xFF
                h._ensure_color()
                h.draw_rgb = tuple(int(c) for c in h._pack.PLAYPAL_RGB[h.draw_color])
            elif op == 9:  # clr_color
                cf = int(args[0]) & 0xFF
                h.color_mode = True
                h._ensure_color()
                h.cfb.fill(cf)
                if h.pc_rgb_mode and h.rgb_fb is not None:
                    h.rgb_fb[:, :] = h._pack.PLAYPAL_RGB[cf]
            elif op == 10:  # hline (DSP -> UH)
                x0, x1, y = int(args[0]), int(args[1]), int(args[2])
                h._draw_hline(x0, x1, y)
                h.last_x = x1
            elif op == 11:  # vline (DSP -> UV)
                x, y0, y1 = int(args[0]), int(args[1]), int(args[2])
                if y0 > y1:
                    y0, y1 = y1, y0
                for py in range(y0, y1 + 1):
                    h._set_pixel(x, py)
                h.last_y = int(args[2])

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
        def cb_sys(_ctx, sys_id, str_off):
            if sys_id in (10, 11):
                c_mode = int(self._rf32(OFF_PPU_ARGS + 0))
                c_len = int(self._rf32(OFF_PPU_ARGS + 4))
                c_ch = int(self._rf32(OFF_PPU_ARGS + 8))
                h._handle_comm_buf(sys_id - 10, str_off, c_mode, c_len, c_ch)
                self._wf32(OFF_TEMP_REGS + 0, h.regs[0])
                return
            n_val = self._rf32(OFF_TEMP_REGS + 0)
            x_val = self._rf32(OFF_TEMP_REGS + 4)
            y_val = self._rf32(OFF_TEMP_REGS + 8)
            z_val = self._rf32(OFF_TEMP_REGS + 12)
            sname = {
                1: "wlan", 2: "gpio", 3: "i2c", 4: "spi", 5: "uart",
                6: "adc", 7: "pwm", 8: "ble", 9: "mus", 0: "custom",
            }.get(sys_id, "custom")
            if sys_id == 0:
                sname = h._read_str(str_off)
            if sys_id == ucat.SYSCALLS["pwm"]:
                sid = int(round(n_val))
                if sid > 0:
                    h.audio_events.append(("sfx", sid))
            elif sys_id == ucat.SYSCALLS["mus"]:
                tid = int(round(n_val))
                h.music_track = tid
                h.audio_events.append(("mus", tid))
            h.syscalls.append(f"O(#{sname}) [id={sys_id}] N={n_val:g} X={x_val:g} Y={y_val:g} Z={z_val:g}")

        @ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_int, ctypes.c_int)
        def cb_flush(_ctx, _fb_p, disp_w, disp_h):
            if self._closed:
                self._w32(OFF_QUIT_FLAG, 1)
                return
            if self.uses_ppu or self.color_hint:
                if h.color_mode and h.cfb is not None:
                    if h.display_cfb is None or h.display_cfb.shape != h.cfb.shape:
                        h.display_cfb = h.cfb.copy()
                    else:
                        np.copyto(h.display_cfb, h.cfb)
                    if h.pc_rgb_mode and h.rgb_fb is not None:
                        if h.display_rgb_fb is None or h.display_rgb_fb.shape != h.rgb_fb.shape:
                            h.display_rgb_fb = h.rgb_fb.copy()
                        else:
                            np.copyto(h.display_rgb_fb, h.rgb_fb)
                elif self.color_hint:
                    # Copy 32-bit 0xFFRRGGBB native buffer directly into True-RGB display array
                    w = disp_w or RT_DISP_CW
                    ht = disp_h or RT_DISP_CH
                    arr32 = self._fb_np[:w * ht].reshape((ht, w))
                    r = ((arr32 >> 16) & 0xFF).astype(np.uint8)
                    g = ((arr32 >> 8) & 0xFF).astype(np.uint8)
                    b = (arr32 & 0xFF).astype(np.uint8)
                    rgb = np.stack([r, g, b], axis=2)
                    h.color_mode = True
                    h.pc_rgb_mode = True
                    if h.cfb is None or h.cfb.shape != (ht, w):
                        h.cfb = np.where((r | g | b) > 0, np.uint8(1), np.uint8(0))
                        h.display_cfb = h.cfb.copy()
                    else:
                        h.display_cfb[:] = np.where((r | g | b) > 0, 1, 0)
                    h.display_rgb_fb = rgb
            else:
                # Monochrome 128x64 native ARGB -> 1-bit host.display_fb
                self._sync_mono_to_host_fb(to_display=True)
            h.frames += 1
            self._next_frame.clear()
            self._frame_ready.set()
            # Park native thread cleanly until caller requests the next frame
            while not self._closed and not self._next_frame.wait(timeout=0.05):
                pass
            if self._closed:
                self._w32(OFF_QUIT_FLAG, 1)

        @ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int)
        def cb_v7(_ctx, kind, sub, arg0, arg1):
            return _v7_jit_dispatch(h, self._rt_addr, self._stack_buf, kind, sub, arg0, arg1)

        self._cbs = (cb_print_str, cb_print_num, cb_key, cb_flush, cb_time, cb_delay, cb_sound, cb_ppu, cb_draw, cb_sys, cb_v7)

    def _sync_mono_to_host_fb(self, to_display: bool = False) -> None:
        arr32 = self._fb_np[:RT_DISP_W * RT_DISP_H].reshape((RT_DISP_H, RT_DISP_W))
        bits = (arr32 & 0x00FFFFFF) != 0
        packed = self.np.packbits(bits.reshape((-1, 8)), axis=1, bitorder="little").tobytes()
        if to_display:
            self.host.display_fb[:] = packed
        else:
            self.host.fb[:] = packed

    def sync_unbuffered_fb(self) -> None:
        """Copy monochrome native framebuffer into host.fb when halted before first U flush."""
        if self.halted and self.host.frames == 0 and not (self.uses_ppu or self.color_hint):
            self._sync_mono_to_host_fb(to_display=False)

    def _write_rt_pointers(self) -> None:
        self._w64(OFF_OP_STACK_PTR, ctypes.addressof(self._stack_buf))
        self._w64(OFF_STRINGS_PTR, ctypes.addressof(self._str_buf))
        self._w64(OFF_ARY_PTR, int(self._ary_np.ctypes.data))
        self._w64(OFF_FB_PTR, ctypes.addressof(self._fb_buf))
        self._w32(OFF_IS_JIT, 1)
        self._w32(OFF_MAX_FLUSHES, 0)  # Infinite interactive frames until halted/closed
        cb_pstr, cb_pnum, cb_k, cb_f, cb_t, cb_d, cb_s, cb_ppu, cb_drw, cb_sys, cb_v7 = self._cbs
        self._w64(OFF_JIT_PRINT_STR, ctypes.cast(cb_pstr, ctypes.c_void_p).value)
        self._w64(OFF_JIT_PRINT_NUM, ctypes.cast(cb_pnum, ctypes.c_void_p).value)
        self._w64(OFF_JIT_KEY_FN, ctypes.cast(cb_k, ctypes.c_void_p).value)
        self._w64(OFF_JIT_FLUSH_FN, ctypes.cast(cb_f, ctypes.c_void_p).value)
        self._w64(OFF_JIT_TIME_FN, ctypes.cast(cb_t, ctypes.c_void_p).value)
        self._w64(OFF_JIT_DELAY_FN, ctypes.cast(cb_d, ctypes.c_void_p).value)
        self._w64(OFF_JIT_SOUND_FN, ctypes.cast(cb_s, ctypes.c_void_p).value)
        self._w64(OFF_JIT_PPU_FN, ctypes.cast(cb_ppu, ctypes.c_void_p).value)
        self._w64(OFF_JIT_DRAW_FN, ctypes.cast(cb_drw, ctypes.c_void_p).value if (self.uses_ppu or self.color_hint) else 0)
        self._w64(OFF_JIT_SYS_FN, ctypes.cast(cb_sys, ctypes.c_void_p).value)
        self._w64(OFF_JIT_V7_FN, ctypes.cast(cb_v7, ctypes.c_void_p).value)

    def _native_worker(self) -> None:
        try:
            entry_fn = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(self._code_ptr + self.entry_off)
            entry_fn(self._rt_addr)
        except Exception as exc:
            self.last_err = f"SILICON_TRAP: {exc}"
        finally:
            self.halted = True
            self._frame_ready.set()

    def _sync_registers(self) -> None:
        for i in range(4):
            self.host.regs[i] = self._rf32(OFF_TEMP_REGS + i * 4)

    def step_frame(self, max_steps: int = 0, yield_on_frame: bool = True) -> str:
        _ = (max_steps, yield_on_frame)
        if self._closed or self.halted:
            return self.last_err
        self.wait_remaining_ms = 0
        # Sync host input cursor directly into native state
        self._w32(OFF_MOUSE_X, int(self.host.mouse_x))
        self._w32(OFF_MOUSE_Y, int(self.host.mouse_y))
        self._frame_ready.clear()
        if not self._started:
            self._started = True
            self._thread = threading.Thread(target=self._native_worker, name="UCATNativeSilicon", daemon=True)
            self._thread.start()
        else:
            self._next_frame.set()
        self._frame_ready.wait(timeout=3.0)
        self._sync_registers()
        if self.halted:
            ec = self._r32(OFF_LAST_ERR_CODE)
            if ec != 0 and self.last_err == "OK":
                inv = {v: k for k, v in ucat.UCAT_ERR_CODES.items() if k != "UCAT_OK"}
                return inv.get(ec, "UCAT_ERR_IO")
            return "OK" if self.last_err == "OK" else self.last_err
        return "FRAME"

    def push_input(self, line: str) -> None:
        self.host.push_input(line)

    def set_cli_args(self, args: List[str]) -> None:
        self.host.set_cli_args(args)

    def run(self, max_steps: int = 0, yield_on_frame: bool = True) -> str:
        if yield_on_frame:
            return self.step_frame(max_steps=max_steps, yield_on_frame=True)
        # Run until halt or frame cap (non-yielding mode)
        for _ in range(10000):
            res = self.step_frame(yield_on_frame=True)
            if res != "FRAME":
                return res
        return "STEP_LIMIT"

    def trigger_irq(self, irq_num: int = 0) -> None:
        if int(irq_num) == 0:
            self._w32(OFF_PREV_F1, 2)

    def set_hd_mode(self, enabled: bool) -> None:
        self.host.set_hd_mode(enabled)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._w32(OFF_QUIT_FLAG, 1)
        self._next_frame.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        if getattr(self, "_code_ptr", 0):
            self._kernel32.VirtualFree(self._code_ptr, 0, 0x8000)
            self._code_ptr = 0

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def __getattr__(self, name: str):
        return getattr(self.host, name)


# ---------------------------------------------------------------------------
# Bare-Metal TI-83 Premium CE Zilog eZ80 (ADL 24-bit) Assembly Translator
# ---------------------------------------------------------------------------

def translate_to_ez80(prog: ucat.UcatProgram) -> SiliconBuild:
    """
    Translate UCAT directly to standalone Zilog eZ80 ADL assembly (.asm)
    for TI-83 Premium CE / CEdev without any UCAT bytecode interpreter.
    """
    code = bytes(prog.code)
    lines: List[str] = [
        "; ============================================================================",
        "; UCAT -> Bare-Metal Zilog eZ80 ADL (24-bit) Silicon Assembly",
        "; Target: TI-83 Premium CE / TI-84 Plus CE (Zero VM, direct LCD + KB)",
        "; developed by deepdev",
        "; ============================================================================",
        "\tassume adl=1",
        "\torg $D1A881",
        "\tdb $EF, $7B",
        "",
        "include 'ti84pceg.inc'",
        "",
        "ucat_main:",
        "\tld iy, flags",
        "\tld ix, ucat_state",
        "\tld (ucat_saved_sp), sp",
        "\txor a",
        "\tld (ix+0), a",
        "\tcall uc_0000",
        "\tret",
        "",
    ]

    pc = 0
    while pc < len(code):
        op = code[pc]
        lines.append(f"uc_{pc:04X}:")
        if op == ucat.OP_NOP:
            lines.append("\tnop")
            pc += 1
        elif op == ucat.OP_HALT:
            lines.append("\tld sp, (ucat_saved_sp)")
            lines.append("\tret")
            pc += 1
        elif op == ucat.OP_PUSH_0:
            lines.append("\tld hl, 0\n\tpush hl")
            pc += 1
        elif op == ucat.OP_PUSH_1:
            lines.append("\tld hl, $3F800000\n\tpush hl ; 1.0f")
            pc += 1
        elif op == ucat.OP_PUSH_I8:
            imm = struct.unpack("b", code[pc + 1:pc + 2])[0]
            lines.append(f"\tld hl, {imm}\n\tcall ez80_i24_to_f32\n\tpush hl")
            pc += 2
        elif op == ucat.OP_PUSH_F32:
            bits = struct.unpack_from("<I", code, pc + 1)[0]
            lines.append(f"\tld hl, ${bits:06X}\n\tpush hl ; ieee754 f32")
            pc += 5
        elif op == ucat.OP_POP:
            lines.append("\tpop hl")
            pc += 1
        elif op in (ucat.OP_LOAD_N, ucat.OP_LOAD_X, ucat.OP_LOAD_Y, ucat.OP_LOAD_Z):
            r = op - ucat.OP_LOAD_N
            lines.append(f"\tld hl, (ix+{r * 4}) ; load {'NXYZ'[r]}\n\tpush hl")
            pc += 1
        elif op in (ucat.OP_STORE_N, ucat.OP_STORE_X, ucat.OP_STORE_Y, ucat.OP_STORE_Z):
            r = op - ucat.OP_STORE_N
            lines.append(f"\tpop hl\n\tld (ix+{r * 4}), hl ; store {'NXYZ'[r]}")
            pc += 1
        elif op in (ucat.OP_ADD, ucat.OP_SUB, ucat.OP_MUL, ucat.OP_DIV, ucat.OP_MOD):
            fn = {
                ucat.OP_ADD: "ez80_fadd",
                ucat.OP_SUB: "ez80_fsub",
                ucat.OP_MUL: "ez80_fmul",
                ucat.OP_DIV: "ez80_fdiv",
                ucat.OP_MOD: "ez80_fmod",
            }[op]
            lines.append(f"\tpop de\n\tpop hl\n\tcall {fn}\n\tpush hl")
            pc += 1
        elif op in (ucat.OP_EQ, ucat.OP_NEQ, ucat.OP_LT, ucat.OP_GT, ucat.OP_AND, ucat.OP_OR):
            fn = {
                ucat.OP_EQ: "ez80_feq",
                ucat.OP_NEQ: "ez80_fne",
                ucat.OP_LT: "ez80_flt",
                ucat.OP_GT: "ez80_fgt",
                ucat.OP_AND: "ez80_fand",
                ucat.OP_OR: "ez80_for",
            }[op]
            lines.append(f"\tpop de\n\tpop hl\n\tcall {fn}\n\tpush hl")
            pc += 1
        elif op in (ucat.OP_NEG, ucat.OP_SQRT, ucat.OP_ABS, ucat.OP_FLOOR, ucat.OP_SIN, ucat.OP_COS, ucat.OP_TAN):
            fn = {
                ucat.OP_NEG: "ez80_fneg",
                ucat.OP_SQRT: "ez80_fsqrt",
                ucat.OP_ABS: "ez80_fabs",
                ucat.OP_FLOOR: "ez80_ffloor",
                ucat.OP_SIN: "ez80_fsin",
                ucat.OP_COS: "ez80_fcos",
                ucat.OP_TAN: "ez80_ftan",
            }[op]
            lines.append(f"\tpop hl\n\tcall {fn}\n\tpush hl")
            pc += 1
        elif op == ucat.OP_ARY_LOAD:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            lines.append(f"\tpop hl\n\tcall ez80_f32_to_u24\n\tld de, ucat_ary_{ary.name}\n\tadd hl, hl\n\tadd hl, hl\n\tadd hl, de\n\tld hl, (hl)\n\tpush hl")
            pc += 2
        elif op == ucat.OP_ARY_STORE:
            aid = code[pc + 1]
            ary = prog.arrays[aid]
            lines.append(f"\tpop bc ; val\n\tpop hl ; idx\n\tcall ez80_f32_to_u24\n\tld de, ucat_ary_{ary.name}\n\tadd hl, hl\n\tadd hl, hl\n\tadd hl, de\n\tld (hl), bc")
            pc += 2
        elif op == ucat.OP_JMP:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"\tjp uc_{tgt:04X}")
            pc += 3
        elif op == ucat.OP_JZ:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"\tpop hl\n\tcall ez80_fiszero\n\tjp z, uc_{tgt:04X}")
            pc += 3
        elif op == ucat.OP_CALL:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"\tcall uc_{tgt:04X}")
            pc += 3
        elif op == ucat.OP_RET:
            lines.append("\tret")
            pc += 1
        elif op == ucat.OP_CRA:
            lines.append("\tcall ez80_cra ; N,X,Y,Z=0 & clear LCD VRAM $D40000")
            pc += 1
        elif op == ucat.OP_DSP:
            lines.append("\tpop de ; y\n\tpop hl ; x\n\tcall ez80_lcd_pixel")
            pc += 1
        elif op == ucat.OP_UH:
            lines.append("\tpop de\n\tpop hl\n\tcall ez80_lcd_hline")
            pc += 1
        elif op == ucat.OP_UV:
            lines.append("\tpop de\n\tpop hl\n\tcall ez80_lcd_vline")
            pc += 1
        elif op == ucat.OP_DISPLAY_UNTIL:
            lines.append("\tcall ez80_lcd_swap ; present VRAM framebuffer")
            pc += 1
        elif op == ucat.OP_KEY:
            kid = code[pc + 1]
            lines.append(f"\tld a, {kid}\n\tcall ez80_kb_scan ; read $F50010 matrix\n\tpush hl")
            pc += 2
        elif op == ucat.OP_UCW:
            lines.append("\tpop hl\n\tcall ez80_wait_ms ; hardware timer3 delay")
            pc += 1
        elif op == ucat.OP_PRINT_STR:
            soff = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"\tld hl, ucat_str_{soff:04X}\n\tcall ez80_puts_lcd")
            pc += 3
        elif op == ucat.OP_DUP:
            lines.append("\tpop hl\n\tpush hl\n\tpush hl")
            pc += 1
        elif op == ucat.OP_RET_VAL:
            lines.append("\tpop hl\n\tld (ucat_ret_val), hl\n\tret")
            pc += 1
        elif op == ucat.OP_PUSH_RET:
            lines.append("\tld hl, (ucat_ret_val)\n\tpush hl")
            pc += 1
        elif op == ucat.OP_NOT:
            lines.append("\tpop hl\n\tcall ez80_lnot\n\tpush hl")
            pc += 1
        elif op == ucat.OP_BITWISE:
            lines.append(f"\tcall ez80_bitwise_{code[pc + 1]}")
            pc += 2
        elif op == ucat.OP_MATH_EXT:
            lines.append(f"\tcall ez80_math_ext_{code[pc + 1]}")
            pc += 2
        else:
            lines.append(f"\t; op 0x{op:02X} hardware helper")
            lines.append(f"\tcall ez80_op_{op:02X}")
            pc = _next_bc_pc(code, pc)

    lines.append(f"uc_{len(code):04X}:\n\tret\n")
    lines.append("; --- Static Array RAM & Read-Only Strings ---")
    lines.append("ucat_saved_sp:\n\tdl 0")
    lines.append("ucat_state:\n\trb 64")
    for ary in prog.arrays:
        if ary.init_data:
            lines.append(f"ucat_ary_{ary.name}: ; #DATA ROM table ({ary.dim_x}x{ary.dim_y})")
            vals = list(ary.init_data) + [0.0] * max(0, ary.size - len(ary.init_data))
            for idx in range(0, len(vals), 4):
                chunk = vals[idx:idx + 4]
                hx = ", ".join(f"${struct.unpack('<I', struct.pack('<f', float(v)))[0]:08X}" for v in chunk)
                lines.append(f"\tdd {hx}")
        else:
            lines.append(f"ucat_ary_{ary.name}:\n\trb {ary.size * 4}")
    if prog.string_bytes:
        sraw = bytes(prog.string_bytes)
        pos = 0
        while pos < len(sraw):
            end = sraw.find(b"\x00", pos)
            if end < 0:
                end = len(sraw)
            txt = sraw[pos:end].decode("utf-8", errors="replace").replace('"', '\\"')
            lines.append(f'ucat_str_{pos:04X}:\n\tdb "{txt}", 0')
            pos = end + 1

    asm_text = "\n".join(lines) + "\n"
    return SiliconBuild(target="ez80", program=prog, source_text=asm_text)


# ---------------------------------------------------------------------------
# Bare-Metal Standalone Zero-VM C99 AOT Translator
# ---------------------------------------------------------------------------

def translate_to_c_aot(prog: ucat.UcatProgram) -> SiliconBuild:
    """
    Transpile compiled UCAT program directly to standalone C99 with ZERO VM loop,
    zero bytecode array, and register-allocated N, X, Y, Z. Compatible with
    gcc/clang/MSVC/ESP32/CEdev including Doom Rc/Sp/Bl if linked with UCAT HAL.
    """
    code = bytes(prog.code)
    sraw = bytes(prog.string_bytes)

    def read_str(off: int) -> str:
        end = sraw.find(b"\x00", off)
        if end < 0:
            end = len(sraw)
        s = sraw[off:end].decode("utf-8", errors="replace")
        return s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")

    lines: List[str] = [
        "/* ==========================================================================",
        " * UCAT Zero-VM Bare-Metal C99 AOT Translation — developed by deepdev",
        " * Generated directly from UCAT source: NO bytecode table, NO VM switch loop!",
        " * Compile natively with: gcc -O3 -std=c99 prog.c -lm -o prog",
        " * ========================================================================== */",
        "#include <math.h>",
        "#include <stdint.h>",
        "#include <stdio.h>",
        "#include <stdlib.h>",
        "#include <string.h>",
        "#include <time.h>",
        "",
        "#ifndef UCAT_DISP_W",
        "#define UCAT_DISP_W 128",
        "#endif",
        "#ifndef UCAT_DISP_H",
        "#define UCAT_DISP_H 64",
        "#endif",
        "#ifndef UCAT_DISP_CW",
        "#define UCAT_DISP_CW 160",
        "#endif",
        "#ifndef UCAT_DISP_CH",
        "#define UCAT_DISP_CH 120",
        "#endif",
        "",
        "static float reg_n = 0.0f, reg_x = 0.0f, reg_y = 0.0f, reg_z = 0.0f;",
        f"static float ary_pool[{max(1, prog.array_pool_used)}];",
        "static float local_frames[32 * 12];",
        "static int fixed_mode = 0, mml_active = 0;",
        "static uint32_t fb_argb[UCAT_DISP_CW * UCAT_DISP_CH];",
        "static float sp_stack[256];",
        "static int sp_top = 0;",
        "static int last_x = 0, last_y = 0, text_x = 2, text_y = 2;",
        "static uint32_t draw_argb = 0xFFFFFFFFU, bg_argb = 0xFF000000U;",
        "static uint32_t rng_state = 0x13579BDFUL;",
        "static int last_key = 0, mouse_x = 0, mouse_y = 0, screen_target = 3;",
        "static float aot_ret_val = 0.0f, aot_dt_ms = 0.0f;",
        "static uint32_t aot_prev_ms = 0U;",
        "static char aot_strs[16][128];",
        "static char aot_fmt[128];",
        "static FILE *aot_files[4] = { NULL, NULL, NULL, NULL };",
        "static char aot_vf_names[4][64];",
        "static char aot_vf_data[4][128];",
        "static int aot_vf_len[4] = { 0, 0, 0, 0 };",
        "static int aot_fh_vidx[4] = { -1, -1, -1, -1 };",
        "static int aot_fh_app[4] = { 0, 0, 0, 0 };",
        "static int aot_argc_val = 0;",
        "static char **aot_argv_ptr = NULL;",
        "typedef struct { uint16_t tgt; uint32_t fire_ms; uint32_t period_ms; uint8_t is_call; uint8_t active; uint8_t repeat; } aot_timer_t;",
        "static aot_timer_t aot_timers[8];",
        "static int aot_timers_active = 0;",
        "static uint32_t aot_wait_end = 0U;",
        "",
        "static inline void pushf(float v) { sp_stack[sp_top++] = v; }",
        "static inline float popf(void) { return sp_stack[--sp_top]; }",
        "static inline float aot_clampf(float v, float lo, float hi) { return (v < lo) ? lo : ((v > hi) ? hi : v); }",
        "static inline uint32_t aot_now_ms(void) { return (uint32_t)((double)clock() * 1000.0 / (double)CLOCKS_PER_SEC); }",
        "static inline void aot_cstrcpy(char *dst, const char *src, size_t max_len) {",
        "    size_t i = 0U; if (max_len == 0U) return;",
        "    while (i + 1U < max_len && src[i] != '\\0') { dst[i] = src[i]; i++; }",
        "    dst[i] = '\\0';",
        "}",
        "static inline size_t aot_cstrcat(char *dst, const char *src, size_t max_len) {",
        "    size_t d = strlen(dst), i = 0U; if (max_len == 0U) return 0U;",
        "    while (d + 1U < max_len && src[i] != '\\0') { dst[d++] = src[i++]; }",
        "    dst[d] = '\\0'; return d;",
        "}",
        "static inline void aot_fmt_num(float v, char *out, size_t sz) {",
        "    int32_t iv = (int32_t)v;",
        '    if ((float)iv == v) snprintf(out, sz, "%ld", (long)iv); else snprintf(out, sz, "%.3f", (double)v);',
        "}",
        "static inline uint32_t aot_rand32(void) {",
        "    uint32_t r = rng_state ? rng_state : 0x13579BDFUL;",
        "    r ^= r << 13; r ^= r >> 17; r ^= r << 5;",
        "    return rng_state = r;",
        "}",
        "static inline void aot_print_num(float v) {",
        "    int32_t iv = (int32_t)v;",
        '    if ((float)iv == v) printf("%ld\\n", (long)iv); else printf("%.3f\\n", (double)v);',
        "}",
        "static inline void aot_cls(void) {",
        "    text_x = 2; text_y = 2; last_x = 0; last_y = 0;",
        "    for (int i = 0; i < UCAT_DISP_CW * UCAT_DISP_CH; i++) fb_argb[i] = bg_argb;",
        "}",
        "static inline void aot_pixel(int x, int y) {",
        "    if (x >= 0 && x < UCAT_DISP_CW && y >= 0 && y < UCAT_DISP_CH)",
        "        fb_argb[y * UCAT_DISP_CW + x] = draw_argb;",
        "}",
        "static inline float aot_arm_timer(uint16_t tgt, int delay_ms, uint8_t is_call, uint8_t repeat) {",
        "    uint32_t d = (delay_ms < 0) ? 0U : (uint32_t)delay_ms;",
        "    if (repeat && d < 1U) d = 1U;",
        "    uint32_t fire = aot_now_ms() + d;",
        "    for (int i = 0; i < 8; i++) {",
        "        if (aot_timers[i].active && aot_timers[i].tgt == tgt) {",
        "            aot_timers[i].fire_ms = fire; aot_timers[i].period_ms = d; aot_timers[i].is_call = is_call; aot_timers[i].repeat = repeat;",
        "            return 1.0f;",
        "        }",
        "    }",
        "    for (int i = 0; i < 8; i++) {",
        "        if (!aot_timers[i].active) {",
        "            aot_timers[i].active = 1U; aot_timers[i].tgt = tgt; aot_timers[i].fire_ms = fire;",
        "            aot_timers[i].period_ms = d; aot_timers[i].is_call = is_call; aot_timers[i].repeat = repeat;",
        "            aot_timers_active++; return 1.0f;",
        "        }",
        "    }",
        "    return 0.0f;",
        "}",
        "static inline float aot_cancel_timer(uint16_t tgt) {",
        "    int stopped = 0;",
        "    for (int i = 0; i < 8; i++) {",
        "        if (aot_timers[i].active && aot_timers[i].tgt == tgt) {",
        "            aot_timers[i].active = 0U; aot_timers[i].repeat = 0U;",
        "            if (aot_timers_active > 0) aot_timers_active--;",
        "            stopped = 1;",
        "        }",
        "    }",
        "    return stopped ? 1.0f : 0.0f;",
        "}",
        "static inline int aot_vfile_slot(const char *path, int create) {",
        "    for (int i = 0; i < 4; i++) if (aot_vf_names[i][0] && strcmp(aot_vf_names[i], path) == 0) return i;",
        "    if (!create) return -1;",
        "    for (int i = 0; i < 4; i++) if (!aot_vf_names[i][0]) { aot_cstrcpy(aot_vf_names[i], path, 64U); aot_vf_len[i] = 0; return i; }",
        "    return -1;",
        "}",
        "static inline int aot_has_due_timer(uint32_t now) {",
        "    for (int i = 0; i < 8; i++) {",
        "        if (aot_timers[i].active && (int32_t)(now - aot_timers[i].fire_ms) >= 0) return 1;",
        "    }",
        "    return 0;",
        "}",
        "static inline float aot_exec_sys_io(uint8_t sub, uint8_t arg0, uint8_t arg1) {",
        "    if (sub == 0U) {",
        "        int h = (int)popf();",
        "        const char *path = (arg0 < 16U) ? aot_strs[arg0] : aot_fmt;",
        "        uint8_t bm = (uint8_t)(arg1 & 3U);",
        "        if (h < 0 || h >= 4) return 0.0f;",
        "        if (aot_files[h]) { fclose(aot_files[h]); aot_files[h] = NULL; }",
        "        aot_fh_vidx[h] = -1; aot_fh_app[h] = (bm == 2U) ? 1 : 0;",
        "        if (strncmp(path, \"appvar:\", 7U) == 0U) {",
        "            int vs = aot_vfile_slot(path, (bm == 1U || bm == 2U) ? 1 : 0);",
        "            if (vs < 0) return 0.0f;",
        "            if (bm == 1U) { aot_vf_len[vs] = 0; aot_vf_data[vs][0] = '\\0'; }",
        "            aot_fh_vidx[h] = vs; return 1.0f;",
        "        }",
        "        const char *mstr = (bm == 1U) ? ((arg1 & 4U) ? \"wb\" : \"w\") : ((bm == 2U) ? ((arg1 & 4U) ? \"ab\" : \"a\") : ((bm == 3U) ? \"r+b\" : ((arg1 & 4U) ? \"rb\" : \"r\")));",
        "        aot_files[h] = fopen(path, mstr);",
        "        return aot_files[h] ? 1.0f : 0.0f;",
        "    } else if (sub == 1U) {",
        "        int cnt = (int)popf(), h = (int)popf();",
        "        if (h < 0 || h >= 4 || cnt <= 0) return 0.0f;",
        "        if (aot_fh_vidx[h] >= 0 && arg0 < 16U) {",
        "            int vs = aot_fh_vidx[h]; int n = aot_vf_len[vs];",
        "            if (cnt < n) n = cnt;",
        "            if (n > 127) n = 127;",
        "            memcpy(aot_strs[arg0], aot_vf_data[vs], (size_t)n); aot_strs[arg0][n] = '\\0'; return (float)n;",
        "        }",
        "        if (aot_files[h] && arg0 < 16U) {",
        "            int n = (cnt > 127) ? 127 : cnt;",
        "            size_t nr = fread(aot_strs[arg0], 1U, (size_t)n, aot_files[h]);",
        "            aot_strs[arg0][nr] = '\\0'; return (float)nr;",
        "        }",
        "        return 0.0f;",
        "    } else if (sub == 2U) {",
        "        int cnt = (int)popf(), h = (int)popf();",
        "        if (h < 0 || h >= 4 || cnt <= 0) return 0.0f;",
        "        const char *src = (arg0 < 16U) ? aot_strs[arg0] : \"\";",
        "        int sl = (int)strlen(src);",
        "        if (cnt > sl) cnt = sl;",
        "        if (cnt > 127) cnt = 127;",
        "        if (aot_fh_vidx[h] >= 0) {",
        "            int vs = aot_fh_vidx[h], base = aot_fh_app[h] ? aot_vf_len[vs] : 0;",
        "            if (base + cnt > 127) cnt = 127 - base;",
        "            if (cnt > 0) memcpy(aot_vf_data[vs] + base, src, (size_t)cnt);",
        "            aot_vf_len[vs] = base + cnt; aot_vf_data[vs][base + cnt] = '\\0'; return (float)cnt;",
        "        }",
        "        if (aot_files[h]) { size_t nw = fwrite(src, 1U, (size_t)cnt, aot_files[h]); return (float)nw; }",
        "        return 0.0f;",
        "    } else if (sub == 3U) {",
        "        int h = (int)popf();",
        "        if (h >= 0 && h < 4) { if (aot_files[h]) { fclose(aot_files[h]); aot_files[h] = NULL; } aot_fh_vidx[h] = -1; return 1.0f; }",
        "        return 0.0f;",
        "    } else if (sub == 4U || sub == 5U) {",
        "        const char *p = (arg0 < 16U) ? aot_strs[arg0] : aot_fmt;",
        "        if (strncmp(p, \"appvar:\", 7U) == 0U) {",
        "            int vs = aot_vfile_slot(p, 0); if (vs < 0) return 0.0f;",
        "            if (sub == 5U) aot_vf_names[vs][0] = '\\0';",
        "            return 1.0f;",
        "        }",
        "        if (sub == 5U) return (remove(p) == 0) ? 1.0f : 0.0f;",
        "        FILE *tf = fopen(p, \"rb\");",
        "        if (tf) { fclose(tf); return 1.0f; }",
        "        return 0.0f;",
        "    } else if (sub == 9U) {",
        "        int m = (int)popf(); const char *u = (arg0 < 16U) ? aot_strs[arg0] : aot_fmt;",
        "        if (m == 2 && arg1 < 16U) {",
        "            const char *s = strchr(u, ' '); const char *e = s ? strchr(s + 1, ' ') : NULL;",
        "            if (s) { size_t n = e ? (size_t)(e - (s + 1)) : strlen(s + 1); n = (n > 127U) ? 127U : n; memcpy(aot_strs[arg1], s + 1, n); aot_strs[arg1][n] = '\\0'; }",
        "            else aot_cstrcpy(aot_strs[arg1], \"/\", 128U);",
        "            return 200.0f;",
        "        }",
        "        if (m == 3 && arg1 < 16U) { snprintf(aot_strs[arg1], 128U, \"HTTP/1.1 200 OK\\r\\nContent-Length: %lu\\r\\nConnection: close\\r\\n\\r\\n%s\", (unsigned long)strlen(u), u); return 200.0f; }",
        "        return 0.0f;",
        "    } else if (sub == 10U && arg0 < 16U && arg1 < 16U) {",
        "        char qkey[72]; snprintf(qkey, sizeof(qkey), \"\\\"%.64s\\\"\", aot_fmt);",
        "        const char *hit = strstr(aot_strs[arg0], qkey); if (!hit) { aot_strs[arg1][0] = '\\0'; return 0.0f; }",
        "        hit += strlen(qkey); while (*hit && *hit != ':') hit++; if (*hit == ':') hit++;",
        "        while (*hit == ' ' || *hit == '\\t') hit++;",
        "        if (*hit == '\\\"') { hit++; size_t n = 0U; while (hit[n] && hit[n] != '\\\"' && n < 127U) { aot_strs[arg1][n] = hit[n]; n++; } aot_strs[arg1][n] = '\\0'; return 1.0f; }",
        "        size_t n = 0U;",
        "        while (hit[n] && hit[n] != ',' && hit[n] != '}' && hit[n] != ']' && hit[n] != ' ' && hit[n] != '\\t' && hit[n] != '\\r' && hit[n] != '\\n' && n < 127U) { aot_strs[arg1][n] = hit[n]; n++; }",
        "        aot_strs[arg1][n] = '\\0';",
        "        if (strncmp(hit, \"true\", 4U) == 0) return 1.0f;",
        "        if (strncmp(hit, \"false\", 5U) == 0) return 0.0f;",
        "        return (float)strtod(aot_strs[arg1], NULL);",
        "    } else if (sub == 13U) {",
        "        int part = (int)popf(); time_t nt = time(NULL); struct tm *lt = localtime(&nt);",
        "        if (!lt) return 0.0f;",
        "        if (part == 0) return (float)(lt->tm_year + 1900);",
        "        if (part == 1) return (float)(lt->tm_mon + 1);",
        "        if (part == 2) return (float)lt->tm_mday;",
        "        if (part == 3) return (float)lt->tm_hour;",
        "        if (part == 4) return (float)lt->tm_min;",
        "        if (part == 5) return (float)lt->tm_sec;",
        "        return (float)(nt & 0xFFFFFFL);",
        "    } else if (sub == 14U) {",
        "        return (float)aot_argc_val;",
        "    } else if (sub == 15U) {",
        "        int idx = (int)popf();",
        "        if (arg0 < 16U && aot_argv_ptr && idx >= 0 && idx < aot_argc_val) { aot_cstrcpy(aot_strs[arg0], aot_argv_ptr[idx], 128U); return (float)strlen(aot_strs[arg0]); }",
        "        if (arg0 < 16U) aot_strs[arg0][0] = '\\0';",
        "        return 0.0f;",
        "    } else if (sub == 8U) {",
        "        (void)popf(); (void)popf(); (void)popf(); return 0.0f;",
        "    }",
        "    return 0.0f;",
        "}",
        "",
        "int main(int argc, char **argv) {",
        "    float a, b, c, d;",
        "    static uint32_t ret_sp = 0;",
        "    static void *ret_stack[64];",
        "    static uint16_t aot_try_pc[8];",
        "    static int aot_try_sp[8];",
        "    static int aot_try_rsp[8];",
        "    static int aot_try_depth = 0, aot_err_code = 0;",
        "    static int aot_poll_ret = 0, aot_poll_ti = 0;",
        "    aot_argc_val = argc; aot_argv_ptr = argv;",
        "    (void)a; (void)b; (void)c; (void)d; (void)ret_sp; (void)ret_stack;",
        "    (void)reg_n; (void)reg_x; (void)reg_y; (void)reg_z; (void)ary_pool; (void)fb_argb;",
        "    (void)last_x; (void)last_y; (void)text_x; (void)text_y; (void)draw_argb; (void)bg_argb;",
        "    (void)rng_state; (void)last_key; (void)mouse_x; (void)mouse_y; (void)screen_target;",
        "    (void)local_frames; (void)fixed_mode; (void)mml_active;",
        "    (void)aot_ret_val; (void)aot_dt_ms; (void)aot_prev_ms; (void)aot_strs; (void)aot_fmt;",
        "    (void)aot_try_pc; (void)aot_try_sp; (void)aot_try_rsp; (void)aot_try_depth; (void)aot_err_code;",
        "    (void)aot_timers; (void)aot_timers_active; (void)aot_wait_end; (void)aot_poll_ret; (void)aot_poll_ti;",
        "    (void)&aot_arm_timer; (void)&aot_cancel_timer; (void)&aot_has_due_timer; (void)&aot_exec_sys_io; (void)&aot_clampf;",
        "    (void)&aot_cstrcpy; (void)&aot_cstrcat; (void)&aot_fmt_num; (void)&aot_now_ms;",
    ]
    for ary in prog.arrays:
        for d_i, dv in enumerate(ary.init_data):
            _lit = f"{float(dv):.9g}"
            if not any(ch in _lit for ch in ".eE"):
                _lit += ".0"  # C99 requires a decimal point before the 'f' suffix
            lines.append(f"    ary_pool[{ary.base + d_i}] = {_lit}f;")

    # Pre-scan exact branch/call/timer/try targets so zero unused labels trigger -Wunused-label
    targets = set()
    catch_targets = set()
    timer_targets: Dict[int, bool] = {}
    has_calls = False
    has_timers = False
    has_try = False
    scan_pc = 0
    while scan_pc < len(code):
        sop = code[scan_pc]
        if sop in (ucat.OP_JMP, ucat.OP_JZ, ucat.OP_CALL, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
            tgt_s = struct.unpack_from("<H", code, scan_pc + 1)[0]
            targets.add(tgt_s)
            if sop == ucat.OP_CALL:
                has_calls = True
            elif sop in (ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
                has_timers = True
                is_c = (sop == ucat.OP_UWC_CALL)
                timer_targets[tgt_s] = timer_targets.get(tgt_s, False) or is_c
                if is_c:
                    has_calls = True
        elif sop == ucat.OP_TRY_BEGIN:
            ct_s = struct.unpack_from("<H", code, scan_pc + 1)[0]
            targets.add(ct_s)
            catch_targets.add(ct_s)
            has_try = True
        elif sop == ucat.OP_TRY_END:
            has_try = True
        elif sop == ucat.OP_SYS_IO and scan_pc + 3 < len(code):
            sub_s, a0_s, a1_s = code[scan_pc + 1], code[scan_pc + 2], code[scan_pc + 3]
            if sub_s == 11:
                has_timers = True
                if a0_s < len(prog.labels):
                    tl = prog.labels[a0_s]
                    targets.add(tl.start_pc)
                    timer_targets[tl.start_pc] = timer_targets.get(tl.start_pc, False) or tl.is_func
                    if tl.is_func:
                        has_calls = True
            elif sub_s == 16:
                has_try = True
        scan_pc = _next_bc_pc(code, scan_pc)

    pc = 0
    call_id = 0
    poll_id = 0
    while pc < len(code):
        op = code[pc]
        if pc in targets:
            lines.append(f"L_{pc:04X}:;")
        if op == ucat.OP_NOP:
            pc += 1
        elif op == ucat.OP_HALT:
            lines.append("    return 0;")
            pc += 1
        elif op == ucat.OP_CLEARED:
            lines.append("    return 1;")
            pc += 1
        elif op == ucat.OP_PUSH_0:
            lines.append("    pushf(0.0f);")
            pc += 1
        elif op == ucat.OP_PUSH_1:
            lines.append("    pushf(1.0f);")
            pc += 1
        elif op == ucat.OP_PUSH_I8:
            imm = struct.unpack("b", code[pc + 1:pc + 2])[0]
            lines.append(f"    pushf({imm}.0f);")
            pc += 2
        elif op == ucat.OP_PUSH_F32:
            v = struct.unpack_from("<f", code, pc + 1)[0]
            lines.append(f"    pushf({v!r}f);")
            pc += 5
        elif op == ucat.OP_POP:
            lines.append("    (void)popf();")
            pc += 1
        elif op in (ucat.OP_LOAD_N, ucat.OP_LOAD_X, ucat.OP_LOAD_Y, ucat.OP_LOAD_Z):
            rn = "nxyz"[op - ucat.OP_LOAD_N]
            lines.append(f"    pushf(reg_{rn});")
            pc += 1
        elif op in (ucat.OP_STORE_N, ucat.OP_STORE_X, ucat.OP_STORE_Y, ucat.OP_STORE_Z):
            rn = "nxyz"[op - ucat.OP_STORE_N]
            lines.append(f"    reg_{rn} = popf();")
            pc += 1
        elif op == ucat.OP_ARY_LOAD:
            ary = prog.arrays[code[pc + 1]]
            lines.append(f"    {{ int idx = (int)popf(); pushf((idx >= 0 && idx < {ary.size}) ? ary_pool[{ary.base} + idx] : 0.0f); }}")
            pc += 2
        elif op == ucat.OP_ARY_STORE:
            ary = prog.arrays[code[pc + 1]]
            lines.append(f"    {{ float v = popf(); int idx = (int)popf(); if (idx >= 0 && idx < {ary.size}) ary_pool[{ary.base} + idx] = v; }}")
            pc += 2
        elif op == ucat.OP_ARY_LOAD2D:
            ary = prog.arrays[code[pc + 1]]
            lines.append(f"    {{ int iy = (int)popf(); int ix = (int)popf(); pushf((ix >= 0 && iy >= 0 && ix < {ary.dim_x} && iy < {ary.dim_y}) ? ary_pool[{ary.base} + iy * {ary.dim_x} + ix] : 0.0f); }}")
            pc += 2
        elif op == ucat.OP_ARY_STORE2D:
            ary = prog.arrays[code[pc + 1]]
            lines.append(f"    {{ float v = popf(); int iy = (int)popf(); int ix = (int)popf(); if (ix >= 0 && iy >= 0 && ix < {ary.dim_x} && iy < {ary.dim_y}) ary_pool[{ary.base} + iy * {ary.dim_x} + ix] = v; }}")
            pc += 2
        elif op == ucat.OP_CRA:
            lines.append("    reg_n = reg_x = reg_y = reg_z = 0.0f; aot_cls();")
            pc += 1
        elif op == ucat.OP_ADD:
            lines.append("    b = popf(); a = popf(); pushf(a + b);")
            pc += 1
        elif op == ucat.OP_SUB:
            lines.append("    b = popf(); a = popf(); pushf(a - b);")
            pc += 1
        elif op == ucat.OP_MUL:
            lines.append("    b = popf(); a = popf(); pushf(a * b);")
            pc += 1
        elif op == ucat.OP_DIV:
            if has_try:
                lines.append("    b = popf(); a = popf(); if (aot_try_depth > 0 && b == 0.0f) { aot_err_code = 20; goto aot_trap; } pushf(a / b);")
            else:
                lines.append("    b = popf(); a = popf(); pushf(a / b);")
            pc += 1
        elif op == ucat.OP_MOD:
            lines.append("    b = popf(); a = popf(); pushf(fmodf(a, b));")
            pc += 1
        elif op == ucat.OP_NEG:
            lines.append("    pushf(-popf());")
            pc += 1
        elif op == ucat.OP_SQRT:
            lines.append("    pushf(sqrtf(popf()));")
            pc += 1
        elif op == ucat.OP_ABS:
            lines.append("    pushf(fabsf(popf()));")
            pc += 1
        elif op == ucat.OP_FLOOR:
            lines.append("    pushf(floorf(popf()));")
            pc += 1
        elif op == ucat.OP_SIN:
            lines.append("    pushf(sinf(popf()));")
            pc += 1
        elif op == ucat.OP_COS:
            lines.append("    pushf(cosf(popf()));")
            pc += 1
        elif op == ucat.OP_TAN:
            lines.append("    pushf(tanf(popf()));")
            pc += 1
        elif op == ucat.OP_EQ:
            lines.append("    b = popf(); a = popf(); pushf(a == b ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_NEQ:
            lines.append("    b = popf(); a = popf(); pushf(a != b ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_LT:
            lines.append("    b = popf(); a = popf(); pushf(a < b ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_GT:
            lines.append("    b = popf(); a = popf(); pushf(a > b ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_AND:
            lines.append("    b = popf(); a = popf(); pushf((a != 0.0f && b != 0.0f) ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_OR:
            lines.append("    b = popf(); a = popf(); pushf((a != 0.0f || b != 0.0f) ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_JMP:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            if has_timers and tgt <= pc:
                poll_id += 1
                lines.append(f"    if (aot_timers_active > 0) {{ aot_poll_ret = {poll_id}; goto aot_poll_timers; POLL_RET_{poll_id}:; }}")
            lines.append(f"    goto L_{tgt:04X};")
            pc += 3
        elif op == ucat.OP_JZ:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"    if (popf() == 0.0f) goto L_{tgt:04X};")
            pc += 3
        elif op == ucat.OP_CALL:
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            call_id += 1
            lines.append(f"    {{ ret_stack[ret_sp++] = (void*)(uintptr_t){call_id}; goto L_{tgt:04X}; RET_{call_id}:; }}")
            pc += 3
        elif op == ucat.OP_RET:
            if has_calls:
                lines.append("    if (ret_sp == 0U) return 0;")
                lines.append("    goto dispatch_ret;")
            else:
                lines.append("    return 0;")
            pc += 1
        elif op == ucat.OP_PRINT_STR:
            soff = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f'    puts("{read_str(soff)}"); screen_target = 3;')
            pc += 3
        elif op == ucat.OP_PRINT_VAR:
            rn = "nxyz"[code[pc + 1] & 3]
            lines.append(f"    aot_print_num(reg_{rn}); screen_target = 3;")
            pc += 2
        elif op == ucat.OP_PRINT_VAL:
            lines.append("    aot_print_num(popf()); screen_target = 3;")
            pc += 1
        elif op == ucat.OP_CLS:
            lines.append("    aot_cls();")
            pc += 1
        elif op == ucat.OP_DSP:
            lines.append("    b = popf(); a = popf(); last_x = (int)a; last_y = (int)b; aot_pixel(last_x, last_y);")
            pc += 1
        elif op == ucat.OP_RAND:
            lines.append("    a = popf(); pushf((a >= 1.0f) ? (float)(aot_rand32() % (uint32_t)a) : ((float)(aot_rand32() & 0xFFFFU) / 65536.0f));")
            pc += 1
        elif op == ucat.OP_SET_FIXED:
            lines.append("    fixed_mode = (popf() != 0.0f) ? 1 : 0;")
            pc += 1
        elif op == ucat.OP_TO_INT:
            lines.append("    pushf((float)(int32_t)popf());")
            pc += 1
        elif op == ucat.OP_IMUL:
            lines.append("    b = popf(); a = popf(); pushf((float)(int32_t)((uint32_t)(int32_t)a * (uint32_t)(int32_t)b));")
            pc += 1
        elif op == ucat.OP_IDIV:
            lines.append("    b = popf(); a = popf(); pushf((int32_t)b ? (float)((int32_t)a / (int32_t)b) : 0.0f);")
            pc += 1
        elif op == ucat.OP_QMUL:
            lines.append("    b = popf(); a = popf(); pushf((float)(((int64_t)((double)a * 65536.0) * (int64_t)((double)b * 65536.0)) >> 16) / 65536.0f);")
            pc += 1
        elif op == ucat.OP_QDIV:
            lines.append("    b = popf(); a = popf(); { int64_t qb = (int64_t)((double)b * 65536.0); pushf(qb ? (float)(((int64_t)((double)a * 65536.0) << 16) / qb) / 65536.0f : 0.0f); }")
            pc += 1
        elif op == ucat.OP_ENTER_ARGS:
            argc = min(12, code[pc + 1])
            for ai in range(argc - 1, -1, -1):
                lines.append(f"    local_frames[(ret_sp & 31U) * 12U + {ai}U] = popf();")
            pc += 2
        elif op == ucat.OP_LOAD_LOCAL:
            slot = code[pc + 1]
            if slot < 12:
                lines.append(f"    pushf(local_frames[(ret_sp & 31U) * 12U + {slot}U]);")
            else:
                lines.append("    pushf(0.0f);")
            pc += 2
        elif op == ucat.OP_STORE_LOCAL:
            slot = code[pc + 1]
            if slot < 12:
                lines.append(f"    local_frames[(ret_sp & 31U) * 12U + {slot}U] = popf();")
            else:
                lines.append("    (void)popf();")
            pc += 2
        elif op == ucat.OP_MML:
            soff = struct.unpack_from("<H", code, pc + 1)[0]
            s_mml = read_str(soff)
            act = 0 if s_mml.strip().lower() in ("stop", "off", "") else 1
            lines.append(f"    mml_active = {act}; reg_n = (float){act};")
            pc += 3
        elif op == ucat.OP_TILEMAP:
            lines.append("    d = popf(); c = popf(); b = popf(); a = popf();")
            pc += 3
        elif op == ucat.OP_SPRITE2D:
            lines.append("    d = popf(); c = popf(); b = popf(); a = popf(); (void)popf();")
            pc += 2
        elif op == ucat.OP_COMM_BUF:
            lines.append("    c = popf(); b = popf(); a = popf(); reg_n = 1.0f;")
            pc += 3
        elif op == ucat.OP_DUP:
            lines.append("    pushf(sp_stack[sp_top - 1]);")
            pc += 1
        elif op == ucat.OP_RET_VAL:
            lines.append("    aot_ret_val = popf();")
            if has_calls:
                lines.append("    if (ret_sp == 0U) return 0;")
                lines.append("    goto dispatch_ret;")
            else:
                lines.append("    return 0;")
            pc += 1
        elif op == ucat.OP_PUSH_RET:
            lines.append("    pushf(aot_ret_val);")
            pc += 1
        elif op == ucat.OP_NOT:
            lines.append("    pushf(popf() == 0.0f ? 1.0f : 0.0f);")
            pc += 1
        elif op == ucat.OP_BITWISE:
            sub = code[pc + 1]
            if sub == 6:
                lines.append("    pushf((float)(int32_t)(~(uint32_t)(int32_t)popf()));")
            else:
                ops = {
                    0: "(ua & ub)", 1: "(ua | ub)", 2: "(~(ua | ub))",
                    3: "(ua ^ ub)", 4: "(ua << (ub & 31U))", 5: "(ua >> (ub & 31U))",
                }
                lines.append(f"    {{ uint32_t ub = (uint32_t)(int32_t)popf(); uint32_t ua = (uint32_t)(int32_t)popf(); pushf((float)(int32_t){ops.get(sub, '0U')}); }}")
            pc += 2
        elif op == ucat.OP_MATH_EXT:
            sub = code[pc + 1]
            if sub == 0:
                lines.append("    b = popf(); a = popf(); pushf(powf(a, b));")
            elif sub == 1:
                if has_try:
                    lines.append("    a = popf(); if (aot_try_depth > 0 && (a < -1.0001f || a > 1.0001f)) { aot_err_code = 21; goto aot_trap; } pushf(asinf(aot_clampf(a, -1.0f, 1.0f)));")
                else:
                    lines.append("    a = popf(); pushf(asinf(aot_clampf(a, -1.0f, 1.0f)));")
            elif sub == 2:
                if has_try:
                    lines.append("    a = popf(); if (aot_try_depth > 0 && (a < -1.0001f || a > 1.0001f)) { aot_err_code = 21; goto aot_trap; } pushf(acosf(aot_clampf(a, -1.0f, 1.0f)));")
                else:
                    lines.append("    a = popf(); pushf(acosf(aot_clampf(a, -1.0f, 1.0f)));")
            elif sub == 3:
                lines.append("    pushf(atanf(popf()));")
            elif sub == 4:
                lines.append("    b = popf(); a = popf(); pushf(atan2f(a, b));")
            elif sub == 5:
                if has_try:
                    lines.append("    a = popf(); if (aot_try_depth > 0 && a <= 0.0f) { aot_err_code = 21; goto aot_trap; } pushf(logf(a));")
                else:
                    lines.append("    pushf(logf(popf()));")
            elif sub == 6:
                if has_try:
                    lines.append("    a = popf(); if (aot_try_depth > 0 && a <= 0.0f) { aot_err_code = 21; goto aot_trap; } pushf(log10f(a));")
                else:
                    lines.append("    pushf(log10f(popf()));")
            elif sub == 7:
                lines.append("    pushf(expf(popf()));")
            elif sub == 8:
                lines.append("    a = popf(); pushf(a >= 0.0f ? floorf(a + 0.5f) : ceilf(a - 0.5f));")
            elif sub == 9:
                lines.append("    pushf(ceilf(popf()));")
            elif sub == 10:
                lines.append("    a = popf(); pushf(a > 0.0f ? 1.0f : (a < 0.0f ? -1.0f : 0.0f));")
            elif sub == 11:
                lines.append("    b = popf(); a = popf(); pushf(a < b ? a : b);")
            elif sub == 12:
                lines.append("    b = popf(); a = popf(); pushf(a > b ? a : b);")
            elif sub == 13:
                lines.append("    c = popf(); b = popf(); a = popf(); pushf(aot_clampf(a, b, c));")
            elif sub == 14:
                lines.append("    c = popf(); b = popf(); a = popf(); pushf(a + (b - a) * c);")
            pc += 2
        elif op == ucat.OP_STR_LIT:
            mode, sid = code[pc + 1], code[pc + 2]
            soff = struct.unpack_from("<H", code, pc + 3)[0]
            lit = read_str(soff)
            if sid < 16:
                if mode == 0:
                    lines.append(f'    aot_cstrcpy(aot_strs[{sid}], "{lit}", 128U);')
                else:
                    lines.append(f'    pushf((float)aot_cstrcat(aot_strs[{sid}], "{lit}", 128U));')
            elif mode != 0:
                lines.append("    pushf(0.0f);")
            pc += 5
        elif op == ucat.OP_STR_OP:
            sub, asid, bsid = code[pc + 1], code[pc + 2], code[pc + 3]
            bsrc = f"aot_strs[{bsid}]" if bsid < 16 else "aot_fmt"
            if sub == 0 and asid < 16 and bsid < 16:
                lines.append(f"    aot_cstrcpy(aot_strs[{asid}], aot_strs[{bsid}], 128U);")
            elif sub == 1:
                lines.append(f"    pushf({asid}U < 16U ? (float)aot_cstrcat(aot_strs[{asid}], {bsrc}, 128U) : 0.0f);" if asid < 16 else "    pushf(0.0f);")
            elif sub == 2:
                lines.append(f"    pushf((float)strlen(aot_strs[{asid}]));" if asid < 16 else "    pushf(0.0f);")
            elif sub == 3:
                lines.append(f"    {{ int cnt = (int)popf(), st = (int)popf(); if ({asid}U < 16U && {bsid}U < 16U) {{ st = (st < 0) ? 0 : st; int sl = (int)strlen(aot_strs[{bsid}]); if (st >= sl || cnt <= 0) aot_strs[{asid}][0] = '\\0'; else {{ int nc = sl - st; nc = (cnt < nc) ? cnt : nc; nc = (nc > 127) ? 127 : nc; memmove(aot_strs[{asid}], aot_strs[{bsid}] + st, (size_t)nc); aot_strs[{asid}][nc] = '\\0'; }} pushf((float)strlen(aot_strs[{asid}])); }} else pushf(0.0f); }}")
            elif sub == 4:
                lines.append(f"    {{ const char *h = {asid}U < 16U ? aot_strs[{asid}] : \"\"; const char *p = strstr(h, {bsrc}); pushf(p ? (float)(p - h) : -1.0f); }}" if asid < 16 else "    pushf(-1.0f);")
            elif sub == 5:
                lines.append(f"    {{ int cm = strcmp({asid}U < 16U ? aot_strs[{asid}] : \"\", {bsrc}); pushf(cm < 0 ? -1.0f : (cm > 0 ? 1.0f : 0.0f)); }}")
            elif sub == 6:
                lines.append(f"    {{ int ch = (int)popf() & 0xFF; if ({asid}U < 16U) {{ aot_strs[{asid}][0] = (char)ch; aot_strs[{asid}][1] = '\\0'; }} pushf(1.0f); }}")
            elif sub == 7:
                lines.append(f"    {{ int idx = (int)popf(); if ({asid}U < 16U && idx >= 0 && (size_t)idx < strlen(aot_strs[{asid}])) pushf((float)(unsigned char)aot_strs[{asid}][idx]); else pushf(-1.0f); }}")
            elif sub == 8:
                lines.append(f"    {{ float v = popf(); if ({asid}U < 16U) {{ aot_fmt_num(v, aot_strs[{asid}], 128U); pushf((float)strlen(aot_strs[{asid}])); }} else pushf(0.0f); }}")
            elif sub == 9:
                lines.append(f"    pushf({asid}U < 16U ? (float)strtod(aot_strs[{asid}], NULL) : 0.0f);" if asid < 16 else "    pushf(0.0f);")
            elif sub == 10 and asid < 16:
                lines.append(f"    puts(aot_strs[{asid}]); screen_target = 3;")
            elif sub == 11:
                if bsid:
                    lines.append("    b = popf(); a = popf();")
                lines.append("    screen_target = 3;")
            elif sub in (12, 13):
                if sub == 13:
                    lines.append(f"    if ({bsrc}[0]) {{ puts({bsrc}); fflush(stdout); }}")
                lines.append(f"    if ({asid}U < 16U) {{ if (fgets(aot_strs[{asid}], 128, stdin)) {{ size_t l = strlen(aot_strs[{asid}]); while (l > 0U && (aot_strs[{asid}][l-1U] == '\\n' || aot_strs[{asid}][l-1U] == '\\r')) aot_strs[{asid}][--l] = '\\0'; }} else aot_strs[{asid}][0] = '\\0'; pushf((float)strlen(aot_strs[{asid}])); }} else pushf(0.0f);")
            pc += 4
        elif op == ucat.OP_FMT:
            sub, arg = code[pc + 1], code[pc + 2]
            soff = struct.unpack_from("<H", code, pc + 3)[0]
            if sub == 0:
                lines.append("    aot_fmt[0] = '\\0';")
            elif sub == 1:
                lines.append(f'    aot_cstrcat(aot_fmt, "{read_str(soff)}", 128U);')
            elif sub == 2:
                lines.append("    { char nb[32]; aot_fmt_num(popf(), nb, sizeof(nb)); aot_cstrcat(aot_fmt, nb, 128U); }")
            elif sub == 3 and arg < 16:
                lines.append(f"    aot_cstrcat(aot_fmt, aot_strs[{arg}], 128U);")
            elif sub == 4:
                lines.append("    puts(aot_fmt); screen_target = 3;")
            elif sub == 5:
                if arg:
                    lines.append("    b = popf(); a = popf();")
                lines.append("    screen_target = 3;")
            elif sub == 6:
                if arg < 16:
                    lines.append(f"    aot_cstrcpy(aot_strs[{arg}], aot_fmt, 128U); pushf((float)strlen(aot_fmt));")
                else:
                    lines.append("    pushf(0.0f);")
            pc += 5
        elif op == ucat.OP_ARY_UTIL:
            sub, aid0, aid1 = code[pc + 1], code[pc + 2], code[pc + 3]
            if aid0 >= len(prog.arrays):
                if sub in (0, 1, 3):
                    lines.append("    (void)popf();")
                lines.append(f"    pushf({'-1.0f' if sub == 3 else '0.0f'});")
            else:
                a0 = prog.arrays[aid0]
                if sub == 0:
                    lines.append(f"    {{ float fv = popf(); for (int i = 0; i < {a0.size}; i++) ary_pool[{a0.base} + i] = fv; pushf({float(a0.size)!r}f); }}")
                elif sub == 1:
                    if aid1 < len(prog.arrays):
                        a1 = prog.arrays[aid1]
                        lines.append(f"    {{ int cnt = (int)popf(); cnt = (cnt < 0) ? 0 : cnt; cnt = (cnt > {a0.size}) ? {a0.size} : cnt; cnt = (cnt > {a1.size}) ? {a1.size} : cnt; for (int i = 0; i < cnt; i++) ary_pool[{a0.base} + i] = ary_pool[{a1.base} + i]; pushf((float)cnt); }}")
                    else:
                        lines.append("    (void)popf(); pushf(0.0f);")
                elif sub == 2:
                    lines.append(f"    pushf({float(a0.size)!r}f);")
                elif sub == 3:
                    lines.append(f"    {{ float tv = popf(); int hit = -1; for (int i = 0; i < {a0.size}; i++) if (ary_pool[{a0.base} + i] == tv) {{ hit = i; break; }} pushf((float)hit); }}")
                elif sub == 4:
                    lines.append(f"    {{ for (int i = 1; i < {a0.size}; i++) {{ float k = ary_pool[{a0.base} + i]; int j = i - 1; while (j >= 0 && ary_pool[{a0.base} + j] > k) {{ ary_pool[{a0.base} + j + 1] = ary_pool[{a0.base} + j]; j--; }} ary_pool[{a0.base} + j + 1] = k; }} pushf({float(a0.size)!r}f); }}")
                else:
                    lines.append("    pushf(0.0f);")
            pc += 4
        elif op == ucat.OP_TRY_BEGIN:
            ct = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"    if (aot_try_depth < 8) {{ aot_try_pc[aot_try_depth] = 0x{ct:04X}U; aot_try_sp[aot_try_depth] = sp_top; aot_try_rsp[aot_try_depth] = (int)ret_sp; aot_try_depth++; }}")
            pc += 3
        elif op == ucat.OP_TRY_END:
            lines.append("    if (aot_try_depth > 0) aot_try_depth--;")
            pc += 1
        elif op == ucat.OP_SYS_IO:
            sub, arg0, arg1 = code[pc + 1], code[pc + 2], code[pc + 3]
            if sub == 6:  # #pack8/16/32
                lines.append("    { uint32_t uv = (uint32_t)(int32_t)popf(); int off = (int)popf();")
                if arg0 < len(prog.arrays):
                    a0 = prog.arrays[arg0]
                    lines.append(f"      if (off >= 0 && off + {arg1} <= {a0.size}) {{ for (int wi = 0; wi < {arg1}; wi++) ary_pool[{a0.base} + off + wi] = (float)((uv >> (8 * wi)) & 0xFFU); pushf(1.0f); }} else pushf(0.0f); }}")
                else:
                    lines.append("      (void)uv; (void)off; pushf(0.0f); }")
            elif sub == 7:  # #unpack8/16/32
                lines.append("    { int off = (int)popf();")
                if arg0 < len(prog.arrays):
                    a0 = prog.arrays[arg0]
                    sx = "(int16_t)(uint16_t)uv" if arg1 == 2 else ("(int32_t)uv" if arg1 == 4 else "uv")
                    lines.append(f"      if (off >= 0 && off + {arg1} <= {a0.size}) {{ uint32_t uv = 0U; for (int wi = 0; wi < {arg1}; wi++) uv |= ((uint32_t)(int32_t)ary_pool[{a0.base} + off + wi] & 0xFFU) << (8 * wi); pushf((float){sx}); }} else pushf(0.0f); }}")
                else:
                    lines.append("      (void)off; pushf(0.0f); }")
            elif sub == 11:
                if arg0 < len(prog.labels):
                    tl = prog.labels[arg0]
                    if arg1 == 0:
                        lines.append(f"    pushf(aot_arm_timer(0x{tl.start_pc:04X}U, (int)popf(), {1 if tl.is_func else 0}U, 1U));")
                    else:
                        lines.append(f"    pushf(aot_cancel_timer(0x{tl.start_pc:04X}U));")
                else:
                    if arg1 == 0:
                        lines.append("    (void)popf();")
                    lines.append("    pushf(0.0f);")
            elif sub == 12:
                lines.append("    pushf(aot_dt_ms);")
            elif sub == 16:
                lines.append("    aot_err_code = (int)popf(); goto aot_trap;")
            else:
                lines.append(f"    pushf(aot_exec_sys_io({sub}U, {arg0}U, {arg1}U));")
            pc += 4
        elif op in (ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
            tgt = struct.unpack_from("<H", code, pc + 1)[0]
            lines.append(f"    (void)aot_arm_timer(0x{tgt:04X}U, (int)popf(), {1 if op == ucat.OP_UWC_CALL else 0}U, 0U);")
            pc += 3
        elif op == ucat.OP_DISPLAY_UNTIL:
            lines.append("    { uint32_t nw = aot_now_ms(); aot_dt_ms = aot_prev_ms ? (float)(nw - aot_prev_ms) : 0.0f; aot_prev_ms = nw; }")
            if has_timers:
                poll_id += 1
                lines.append(f"    if (aot_timers_active > 0) {{ aot_poll_ret = {poll_id}; goto aot_poll_timers; POLL_RET_{poll_id}:; }}")
            pc += 1
        elif op == ucat.OP_UCW:
            lines.append("    a = popf();")
            if has_timers:
                poll_id += 1
                lines.append("    aot_wait_end = aot_now_ms() + (uint32_t)(a > 0.0f ? a : 0.0f);")
                lines.append(
                    f"    while ((int32_t)(aot_now_ms() - aot_wait_end) < 0) {{ "
                    f"if (aot_has_due_timer(aot_now_ms())) {{ aot_poll_ret = {poll_id}; goto aot_poll_timers; POLL_RET_{poll_id}:; }} }}"
                )
            pc += 1
        else:
            if op in (ucat.OP_UH, ucat.OP_UV):
                lines.append("    b = popf(); a = popf();")
            elif op in (ucat.OP_LINE, ucat.OP_RECT, ucat.OP_BOX, ucat.OP_SET_FOG, ucat.OP_SCARE):
                lines.append("    d = popf(); c = popf(); b = popf(); a = popf();")
            elif op in (ucat.OP_SET_RGB, ucat.OP_BG, ucat.OP_CIRCLE):
                lines.append("    c = popf(); b = popf(); a = popf();")
            elif op in (ucat.OP_SET_COLOR, ucat.OP_CLR_COLOR, ucat.OP_MUSIC, ucat.OP_SET_PACK):
                lines.append("    a = popf();")
            elif op == ucat.OP_KEY:
                lines.append("    pushf(0.0f);")
            elif op == ucat.OP_INPUT_VAL:
                lines.append("    pushf(0.0f);")
            elif op == ucat.OP_WPRINT_VAL:
                has_xy = code[pc + 1]
                lines.append("    a = popf();" + (" b = popf(); c = popf();" if has_xy else ""))
            elif op == ucat.OP_WPRINT_STR and code[pc + 1]:
                lines.append("    b = popf(); a = popf();")
            elif op == ucat.OP_SOUND:
                m = code[pc + 1]
                for _ in range(1 if m == 0 else (2 if m == 1 else 3)):
                    lines.append("    (void)popf();")
            pc = _next_bc_pc(code, pc)

    if len(code) in targets:
        lines.append(f"L_{len(code):04X}:;")
    lines.append("    return 0;")
    if has_timers:
        lines.append("aot_poll_timers:")
        lines.append("    { uint32_t nw = aot_now_ms();")
        lines.append("      for (aot_poll_ti = 0; aot_poll_ti < 8; aot_poll_ti++) {")
        lines.append("          if (aot_timers[aot_poll_ti].active && (int32_t)(nw - aot_timers[aot_poll_ti].fire_ms) >= 0) {")
        lines.append("              uint16_t tp = aot_timers[aot_poll_ti].tgt; uint8_t ic = aot_timers[aot_poll_ti].is_call;")
        lines.append("              if (aot_timers[aot_poll_ti].repeat) aot_timers[aot_poll_ti].fire_ms = nw + aot_timers[aot_poll_ti].period_ms;")
        lines.append("              else { aot_timers[aot_poll_ti].active = 0U; aot_timers[aot_poll_ti].repeat = 0U; if (aot_timers_active > 0) aot_timers_active--; }")
        for tp, is_c in sorted(timer_targets.items()):
            lines.append(f"              if (tp == 0x{tp:04X}U) {{")
            if is_c:
                call_id += 1
                lines.append(f"                  if (ic) {{ ret_stack[ret_sp++] = (void*)(uintptr_t){call_id}; goto L_{tp:04X}; RET_{call_id}:; }}")
                lines.append(f"                  else {{ ret_sp = 0U; goto L_{tp:04X}; }}")
            else:
                lines.append(f"                  (void)ic; ret_sp = 0U; goto L_{tp:04X};")
            lines.append("              }")
        lines.append("          }")
        lines.append("      }")
        lines.append("    }")
        for pi in range(1, poll_id + 1):
            lines.append(f"    if (aot_poll_ret == {pi}) goto POLL_RET_{pi};")
        lines.append("    return 0;")
    if has_try:
        lines.append("aot_trap:")
        lines.append("    if (aot_try_depth <= 0) return aot_err_code ? aot_err_code : 1;")
        lines.append("    aot_try_depth--;")
        lines.append("    sp_top = aot_try_sp[aot_try_depth];")
        lines.append("    ret_sp = (uint32_t)aot_try_rsp[aot_try_depth];")
        lines.append("    pushf((float)aot_err_code);")
        lines.append("    { uint16_t cp = aot_try_pc[aot_try_depth];")
        for ct in sorted(catch_targets):
            lines.append(f"      if (cp == 0x{ct:04X}U) goto L_{ct:04X};")
        lines.append("    }")
        lines.append("    return 1;")
    if has_calls:
        lines.append("dispatch_ret:")
        lines.append("    if (ret_sp > 0U) {")
        lines.append("        uintptr_t cid = (uintptr_t)ret_stack[--ret_sp];")
        for cid in range(1, call_id + 1):
            lines.append(f"        if (cid == {cid}U) goto RET_{cid};")
        lines.append("    }")
        lines.append("    return 0;")
    lines.append("}")
    return SiliconBuild(target="c-aot", program=prog, source_text="\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Unified Public Compiler Entry Point
# ---------------------------------------------------------------------------

def compile_to_silicon(
    src: str,
    target: str = "x64-exe",
    *,
    subsystem: int = 3,
) -> SiliconBuild:
    """Compile UCAT source straight to a VM-free silicon target."""
    prog = ucat.compile_ucat(src)
    tgt = target.lower().strip()
    if tgt == "x64-exe":
        return build_pe64_exe(prog, subsystem=subsystem)
    if tgt == "x64-asm":
        a = X64Asm()
        sfx_labels = {i: f"DATA_WAV_{i}" for i in range(1, 9)} if _collect_sfx_used(bytes(prog.code)) else {}
        entry_off, warnings = _emit_program_x64(a, prog, is_pe_exe=False, sfx_wav_labels=sfx_labels)
        raw = a.resolve_fixups({f"DATA_WAV_{i}": 0 for i in range(1, 9)})
        return SiliconBuild(
            target="x64-asm",
            program=prog,
            native_bytes=raw,
            entry_offset=entry_off,
            color_mode_hint=_detect_color_hint(prog),
            warnings=warnings,
            notes=a.notes,
        )
    if tgt == "ez80":
        return translate_to_ez80(prog)
    if tgt == "c-aot":
        return translate_to_c_aot(prog)
    raise ValueError(f"Unsupported silicon target: {target}")


# ---------------------------------------------------------------------------
# Comprehensive Self-Tests (JIT + Real Compiled Standalone PE64 .EXEs)
# ---------------------------------------------------------------------------

def run_self_tests() -> int:
    print("Running UCAT Direct-to-Silicon Compiler self-tests (Zero VM)...")

    # 1. Arithmetic, x87 hardware trig (Si/Co/Ta), sqrt, floor, abs, mod, logic
    math_src = (
        "_ Native CPU register + x87 trig verification _\n"
        "N = V(10) W V(5) M V(2)\n"       # 20
        "X = Sq(V(81)) W Ab(-V(6))\n"    # 9 + 6 = 15
        "Y = Fl(-V(2.3)) W (V(17) Mo V(5))\n"  # -3 + 2 = -1
        "Z = Si(V(0)) W Co(V(0)) W Ta(V(0))\n" # 0 + 1 + 0 = 1
        "(N E V(20) An X E V(15)) If( #screen E(MATH OK) )\n"
        "#screen E(N)\n"
        "#screen E(X)\n"
        "#screen E(Y)\n"
        "#screen E(Z)\n"
        "#halt\n"
    )
    prog_math = ucat.compile_ucat(math_src)

    # 2. Arrays (1D + 2D), Loops, Subroutines @func/@end, #rand, #IUC
    algo_src = (
        "#ARY(fib) X=V(12) Y=V(1)\n"
        "#ARY(grid) X=V(4) Y=V(3)\n"
        "fib[0] = V(0)  fib[1] = V(1)\n"
        "N = V(2)\n"
        "J(run_fib)\n"
        "J(calc_grid)\n"
        "Z = fib[9] W grid[2, 1]\n"   # fib[9]=34, grid[2,1]=99 -> 133
        "#screen E(Z)\n"
        "IUC(Shift) If( #screen E(SHIFT HELD) )\n"
        "#halt\n"
        "@run_fib\n"
        "(N St V(10)) If(\n"
        "    X = N A V(1)  Y = N A V(2)\n"
        "    fib[N] = fib[X] W fib[Y]\n"
        "    N = N W V(1)\n"
        "    J(run_fib)\n"
        ")\n"
        "@end\n"
        "@calc_grid\n"
        "    grid[2, 1] = V(99)\n"
        "@end\n"
    )
    prog_algo = ucat.compile_ucat(algo_src)

    gui_src = (
        "#cls\n"
        "#color(cyan)\n"
        "#rect(8, 8, 64, 24)\n"
        "#rgb(255, 80, 40)\n"
        "#circle(90, 40, 14)\n"
        "#disc(120, 40, 10)\n"
        "#w(10, 14, \"SILICON\")\n"
        "#w(10, 80, V(42))\n"
        "#sfx(1)\n"
        "#screenti83 E(TI LINE)\n"
        "#screenpc E(PC LINE)\n"
        "N = #rand(50) W #time\n"
        "U\n"
        "#halt\n"
    )
    build_math_pe = compile_to_silicon(math_src, target="x64-exe")
    build_algo_pe = compile_to_silicon(algo_src, target="x64-exe")
    build_gui_pe = compile_to_silicon(gui_src, target="x64-exe")
    for bchk in (build_math_pe, build_algo_pe, build_gui_pe):
        assert bchk.output_bytes[:2] == b"MZ" and b"PE\x00\x00" in bchk.output_bytes[:256]

    snake_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "snake_ti83ce.ucat")
    if os.path.exists(snake_path):
        with open(snake_path, "r", encoding="utf-8") as sf:
            snake_build = compile_to_silicon(sf.read(), target="x64-exe")
        assert snake_build.output_bytes[:2] == b"MZ" and len(snake_build.output_bytes) > 4096
        print(f"  [PASS] Snake compiled directly to native x64 PE64 .exe ({len(snake_build.output_bytes)} bytes)")

    try:
        import ucat_game_studio as gs
        for _gname, gsrc in gs.GAME_TEMPLATES.items():
            gb = compile_to_silicon(gsrc, target="x64-exe", subsystem=2)
            assert gb.output_bytes[:2] == b"MZ" and len(gb.output_bytes) > 4096
        print(f"  [PASS] Game Studio templates ({len(gs.GAME_TEMPLATES)}) compiled to standalone PE64 .exe")
    except ImportError:
        pass

    # 3. Live host CPU execution (Windows x64 JIT + standalone PE64 subprocesses)
    if sys.platform == "win32" and struct.calcsize("P") == 8:
        res_jit = run_x64_jit(prog_math)
        assert abs(res_jit["regs"]["N"] - 20.0) < 1e-4, res_jit
        assert abs(res_jit["regs"]["X"] - 15.0) < 1e-4, res_jit
        assert abs(res_jit["regs"]["Y"] - (-1.0)) < 1e-4, res_jit
        assert abs(res_jit["regs"]["Z"] - 1.0) < 1e-4, res_jit
        assert res_jit["logs"] == ["MATH OK", "20", "15", "-1", "1"], res_jit
        print(f"  [PASS] x64-jit math/x87-trig ({res_jit['code_bytes']}B native code, {res_jit['elapsed_ms']:.3f} ms)")

        res_algo = run_x64_jit(prog_algo, keys={ucat.KEYS["shift"]: True})
        assert abs(res_algo["regs"]["Z"] - 133.0) < 1e-4, res_algo
        assert res_algo["logs"] == ["133", "SHIFT HELD"], res_algo
        print(f"  [PASS] x64-jit 1D/2D arrays + loops + @func/@end ({res_algo['code_bytes']}B)")

        with tempfile.TemporaryDirectory() as td:
            exe_path = os.path.join(td, "math_silicon.exe")
            with open(exe_path, "wb") as f:
                f.write(build_math_pe.output_bytes)
            proc = subprocess.run([exe_path], capture_output=True, text=True, timeout=15)
            assert proc.returncode == 0, (proc.returncode, proc.stderr)
            out_lines = [ln.strip() for ln in proc.stdout.strip().splitlines() if ln.strip()]
            assert out_lines == ["MATH OK", "20", "15", "-1", "1"], out_lines
            print(f"  [PASS] standalone x64 PE64 .exe executed natively! ({len(build_math_pe.output_bytes)} bytes, zero VM)")

            gui_exe_path = os.path.join(td, "gui_silicon.exe")
            with open(gui_exe_path, "wb") as f:
                f.write(build_gui_pe.output_bytes)
            proc_gui = subprocess.run([gui_exe_path], capture_output=True, text=True, timeout=15)
            assert proc_gui.returncode == 0, (proc_gui.returncode, proc_gui.stderr)
            gui_lines = [ln.strip() for ln in proc_gui.stdout.strip().splitlines() if ln.strip()]
            assert gui_lines == ["TI LINE", "PC LINE"], gui_lines
            print(f"  [PASS] standalone Win32 GDI+Audio PE64 .exe executed natively! ({len(build_gui_pe.output_bytes)} bytes)")

            algo_exe_path = os.path.join(td, "algo_silicon.exe")
            with open(algo_exe_path, "wb") as f:
                f.write(build_algo_pe.output_bytes)
            proc_algo = subprocess.run([algo_exe_path], capture_output=True, text=True, timeout=15)
            assert proc_algo.returncode == 0, (proc_algo.returncode, proc_algo.stderr)
            assert [ln.strip() for ln in proc_algo.stdout.strip().splitlines() if ln.strip()] == ["133"]
            print(f"  [PASS] standalone Algo/Subroutine PE64 .exe executed natively! ({len(build_algo_pe.output_bytes)} bytes)")

        gui_jit_src = (
            "#cls\n#color(cyan)\n#rect(8, 8, 20, 10)\n#w(10, 14, \"HI\")\n#sfx(2)\nU\n#halt\n"
        )
        res_gui_jit = run_x64_jit(ucat.compile_ucat(gui_jit_src))
        assert res_gui_jit["flushes"] == 1 and res_gui_jit["sounds"] == [(0, 2, 0, 0)], res_gui_jit["sounds"]
        assert res_gui_jit["fb"][10 * RT_DISP_CW + 10] != 0
        print("  [PASS] x64-jit Win64 RGB framebuffer & audio callback verification")

        v6_pe_src = (
            "#fixed(on)\n"
            "#DATA(tbl) { 10, 20, -5, 42 }\n"
            "X = #qmul(V(1.5), V(2.0)) W #qdiv(V(9), V(2))\n"
            "Y = I(V(3.9)) W #imul(V(4), V(5)) W #idiv(V(17), V(3))\n"
            "Z = V(0)\n"
            "J(accum(V(4), V(10)))\n"
            "Z = Z W tbl[2] W tbl[3]\n"
            "#screen E(X)\n#screen E(Y)\n#screen E(Z)\n"
            "#halt\n"
            "@accum(cnt, step)\n"
            "    (cnt Bt V(0)) If(\n"
            "        Z = Z W step\n"
            "        J(accum(cnt A V(1), step))\n"
            "    )\n"
            "@end\n"
        )
        v6_pe_build = compile_to_silicon(v6_pe_src, target="x64-exe", subsystem=3)
        with tempfile.TemporaryDirectory() as td6:
            v6_exe = os.path.join(td6, "v6_silicon.exe")
            with open(v6_exe, "wb") as f:
                f.write(v6_pe_build.output_bytes)
            proc_v6 = subprocess.run([v6_exe], capture_output=True, text=True, timeout=15)
            assert proc_v6.returncode == 0, (proc_v6.returncode, proc_v6.stderr)
            v6_out = [ln.strip() for ln in proc_v6.stdout.strip().splitlines() if ln.strip()]
            assert v6_out == ["7.500", "28", "77"], v6_out
        print(f"  [PASS] standalone UCAT v6 (Fixed+Q16+#DATA+Recursion) PE64 .exe executed natively! ({len(v6_pe_build.output_bytes)} bytes)")

        v6_runner_src = (
            "#DATA(lvl) X=V(6) Y=V(4) {\n"
            "  0,0,0,0,0,0, 0,4,0,0,8,0, 2,2,2,0,2,2, 1,1,1,6,1,1\n"
            "}\n"
            "#DATA(tx) { 11, 22, 33, 99 }\n"
            "#ARY(rx) X=V(4) Y=V(1)\n"
            "#tilemap(lvl, lvl, V(0), V(0), V(16), V(0))\n"
            "#sprite2d(lvl, V(6), V(40), V(16), V(16), V(20))\n"
            "#mml(\"t145 @0 l8 o4 c e g ; @2 l4 o2 c g\")\n"
            "#net(0, rx, V(17788), V(0))\n"
            "#net(1, tx, V(4), V(17788))\n"
            "#net(2, rx, V(4), V(17788))\n"
            "Z = N W rx[3]\n"
            "#net(3, rx, V(17788), V(0))\n"
            "U\n#halt\n"
        )
        v6_r = NativeSiliconRunner(ucat.compile_ucat(v6_runner_src), hd_mode=False, no_sleep=True)
        try:
            assert v6_r.run(yield_on_frame=True) in ("FRAME", "OK")
            assert abs(v6_r.regs[3] - 103.0) < 1e-4, v6_r.regs
            assert v6_r.display_rgb_fb is not None and int(v6_r.display_rgb_fb.max()) > 0
            assert v6_r.mml_active
        finally:
            v6_r.close()
        print("  [PASS] Zero-VM Native x64 UCAT v6 (#tilemap + #sprite2d + #mml + #net)")

        spooky_p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "spooky_mansion.ucat")
        if os.path.exists(spooky_p):
            sp_prog = ucat.compile_ucat(open(spooky_p, encoding="utf-8").read())
            runner = NativeSiliconRunner(sp_prog, hd_mode=True, no_sleep=True)
            try:
                assert runner.run(yield_on_frame=True) == "FRAME"
                runner.keys[ucat.KEYS["enter"]] = True
                for _ in range(5):
                    assert runner.run(yield_on_frame=True) == "FRAME"
                assert runner.ppu_pack == 1 and runner.display_rgb_fb is not None
                assert runner.display_rgb_fb.shape == (360, 640, 3) and int(runner.display_rgb_fb.max()) > 10
                print(f"  [PASS] Zero-VM Native x64 Spooky's Mansion execution ({runner.native_code_bytes}B native x64)")
            finally:
                runner.close()

        doom_p = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "doom_ti83ce.ucat")
        if os.path.exists(doom_p):
            dm_prog = ucat.compile_ucat(open(doom_p, encoding="utf-8").read())
            d_runner = NativeSiliconRunner(dm_prog, hd_mode=True, no_sleep=True)
            try:
                assert d_runner.run(yield_on_frame=True) == "FRAME"
                assert d_runner.display_cfb is not None and int(d_runner.display_cfb.max()) > 0
                print(f"  [PASS] Zero-VM Native x64 DOOM E1M1 execution ({d_runner.native_code_bytes}B native x64)")
            finally:
                d_runner.close()

    # 4. v7 Standalone PE64 + JIT + Non-blocking UWC Timer + eZ80 + C-AOT checks
    if sys.platform == "win32" and struct.calcsize("P") == 8:
        # 4a) Non-blocking UWC + Studio "ESP32 Hardware & UWC Timer" verification
        uwc_src = (
            "Z = V(0) X = V(0)\n"
            "UWC(25) E J(hb)\n"
            "(( X = X W V(1) U (Z Bt V(0)) If( #halt ) ))\n"
            "@hb\n"
            "    Z = Z W V(10) W X\n"
            "@end\n"
        )
        uwc_r = NativeSiliconRunner(ucat.compile_ucat(uwc_src), no_sleep=False)
        try:
            st_u = uwc_r.run(yield_on_frame=False)
            assert st_u == "OK", st_u
            assert uwc_r.regs[1] >= 1.0 and uwc_r.regs[3] >= 11.0, uwc_r.regs
        finally:
            uwc_r.close()

        # Verify Studio's exact ESP32/UWC template yields frames cleanly without blocking!
        try:
            import ucat_studio as stmod
            hw_tpl = stmod.TEMPLATES.get("ESP32 Hardware & UWC Timer")
            if hw_tpl:
                hw_r = NativeSiliconRunner(ucat.compile_ucat(hw_tpl), no_sleep=True)
                try:
                    t_hw = time.monotonic()
                    for _ in range(5):
                        assert hw_r.run(yield_on_frame=True) == "FRAME"
                    dt_hw = time.monotonic() - t_hw
                    assert dt_hw < 0.8, f"UWC template blocked {dt_hw:.2f}s!"
                    assert abs(hw_r.regs[1] - 2.0) < 1e-4
                    assert "HARDWARE TEST RUNNING" in hw_r.host.logs
                    hw_r.trigger_irq(0)
                    assert hw_r.run(yield_on_frame=True) == "FRAME"
                    assert abs(hw_r.regs[0] - 1.0) < 1e-4
                    assert any("IRQ0" in l for l in hw_r.host.logs), hw_r.host.logs
                finally:
                    hw_r.close()
        except ImportError:
            pass
        print("  [PASS] Zero-VM Native x64 Non-blocking UWC Timer & ESP32 template verified!")

        # 4b) Full UCAT v7 PE64 standalone EXE + JIT + NativeSiliconRunner
        v7_exe_src = (
            "#ENUM(ST) { IDLE, RUN = 10, DONE }\n"
            "#STRUCT(Hero) { x, y, hp }\n"
            "#ARY(party) X=V(3) as Hero\n"
            "#ARY(nums)  X=V(5) Y=V(1)\n"
            "#ARY(copy)  X=V(3) Y=V(1)\n"
            "#ARY(pkt)   X=V(4) Y=V(1)\n"
            "#STR(s0) = \"HI\"\n"
            "#STR(s1)\n"
            "#STR(jraw) = \"{\\\"val\\\":321,\\\"nm\\\":\\\"UCAT\\\"}\"\n"
            "#STR(jnm)\n"
            "@mix(a, b, c, d, e, f, g, h)\n"
            "    #loc(i = V(9), j = V(10), sm, prod)\n"
            "    sm = a W b W c W d W e W f W g W h W i W j\n"
            "    prod = sm M V(2)\n"
            "    Ret(prod)\n"
            "@end\n"
            "@tck\n"
            "    Z = Z W V(100)\n"
            "    #stoptimer(tck)\n"
            "@end\n"
            "N = J(mix(V(1), V(2), V(3), V(4), V(5), V(6), V(7), V(8)))\n"
            "party[1].x = V(7) party[1].hp = ST.RUN\n"
            "FILL(nums, V(8)) nums[0] = V(5) nums[1] = V(2) SORT(nums) COPY(copy, nums, V(3))\n"
            "X = FIND(copy, V(5)) W LENGTH(nums)\n"
            "Z = (V(6) AND V(3)) W (V(5) XOR V(3)) W (V(1) SHL V(2)) W NOT(V(0))\n"
            "For(Y, V(0), V(5))(\n"
            "    (Y E V(2)) If( Cnt )\n"
            "    (Y E V(4)) If( Brk )\n"
            "    Z = Z W V(1)\n"
            ")\n"
            "Swt(party[1].hp)(\n"
            "    Cas(ST.RUN)( Z = Z W RND(Pw(V(2), V(3))) )\n"
            "    Def( Z = Z W V(999) )\n"
            ")\n"
            "If(ST.DONE E V(99))( Z = Z W V(1) ) Elf(ST.DONE E V(11))( Z = Z W CLP(MAX(V(4), V(9)), V(0), V(10)) ) Els( Z = Z W V(0) )\n"
            "TRY( X = X W (V(5) R V(0)) ) CATCH(Y)( Z = Z W Y )\n"
            "STRCAT(s0, \"7\")\n"
            "FMT(s1, \"{s0}-{Z}\")\n"
            "#pack16(pkt, V(0), V(500))\n"
            "Z = Z W #unpack16(pkt, V(0))\n"
            "X = #json(jraw, \"val\", jnm)\n"
            "#json(jraw, \"nm\", jnm)\n"
            "#every(15, tck)\n"
            "UCW(45)\n"
            "#screen E(N)\n"
            "#screen E(s1)\n"
            "#screen E(jnm)\n"
            "#screen E(Z)\n"
            "#halt\n"
        )
        # Verify JIT first (fast)
        res_v7_jit = run_x64_jit(ucat.compile_ucat(v7_exe_src), no_sleep=False)
        assert abs(res_v7_jit["regs"]["N"] - 110.0) < 1e-4, res_v7_jit
        assert abs(res_v7_jit["regs"]["X"] - 321.0) < 1e-4, res_v7_jit
        assert res_v7_jit["logs"][:3] == ["110", "HI7-53", "UCAT"], res_v7_jit["logs"]
        assert abs(float(res_v7_jit["logs"][3]) - 653.0) < 1e-4, res_v7_jit["logs"]
        print(f"  [PASS] x64-jit UCAT v7 (12 locals + TRY/CATCH + x87 math + FMT + JSON + #every) ({res_v7_jit['code_bytes']}B)")

        # Verify Standalone PE64 EXE!
        v7_pe_build = compile_to_silicon(v7_exe_src, target="x64-exe", subsystem=3)
        with tempfile.TemporaryDirectory() as td7:
            v7_exe = os.path.join(td7, "v7_silicon.exe")
            with open(v7_exe, "wb") as f:
                f.write(v7_pe_build.output_bytes)
            proc_v7 = subprocess.run([v7_exe], capture_output=True, text=True, timeout=15)
            assert proc_v7.returncode == 0, (proc_v7.returncode, proc_v7.stderr)
            v7_out = [ln.strip() for ln in proc_v7.stdout.strip().splitlines() if ln.strip()]
            assert v7_out == ["110", "HI7-53", "UCAT", "653"], v7_out
        print(f"  [PASS] standalone UCAT v7 PE64 .exe executed natively! ({len(v7_pe_build.output_bytes)} bytes, zero VM)")

        # Verify PE64 hardware x87 math (Pw/As/Ac/At/At2/Ln/Lg/Ex/RND/CEL/SGN/LRP), Win32 files & #clock
        with tempfile.TemporaryDirectory() as td7f:
            fp7 = os.path.join(td7f, "pe7.txt").replace("\\", "/")
            math_pe_src = (
                f"#STR(w)=\"OK7\"\n#STR(r)\n"
                f"N = RND(-V(2.6)) W CEL(V(2.1)) W SGN(-V(9)) W LRP(V(10), V(20), V(0.5))\n"  # -3 + 3 - 1 + 15 = 14
                f"X = RND(Pw(-V(2), V(3)) W Ln(Ex(V(2))) W Lg(V(1000)) W (As(V(1)) W Ac(-V(1)) W At(V(1)) W At2(V(1), -V(1))) M V(0) W #clock(0))\n"
                f"#fopen(0, \"{fp7}\", \"w\")\n#fwrite(0, w, V(3))\n#fclose(0)\n"
                f"Y = #fexists(\"{fp7}\")\n"
                f"#fopen(0, \"{fp7}\", \"r\")\n#fread(0, r, V(3))\n#fclose(0)\n"
                f"#fdelete(\"{fp7}\")\n"
                f"Z = #fexists(\"{fp7}\")\n"
                f"#screen E(N)\n#screen E(r)\n#screen E(Y)\n#screen E(Z)\n#halt\n"
            )
            mpe_b = compile_to_silicon(math_pe_src, target="x64-exe", subsystem=3)
            mpe_p = os.path.join(td7f, "mpe7.exe")
            with open(mpe_p, "wb") as f:
                f.write(mpe_b.output_bytes)
            p_mpe = subprocess.run([mpe_p], capture_output=True, text=True, timeout=15)
            assert p_mpe.returncode == 0, (p_mpe.returncode, p_mpe.stderr)
            mout = [ln.strip() for ln in p_mpe.stdout.strip().splitlines() if ln.strip()]
            assert mout == ["14", "OK7", "1", "0"], mout
        print("  [PASS] standalone UCAT v7 PE64 hardware x87 math + Win32 File I/O + #clock verified!")

    # 5. eZ80 & C-AOT & x64-asm listing checks
    dis = compile_to_silicon(math_src, target="x64-asm").format_disassembly()
    assert "x87 fsin" in dis and "XMM12" in dis
    ez = translate_to_ez80(prog_math).source_text
    assert "assume adl=1" in ez and "ez80_fsin" in ez
    import re as _re
    caot = translate_to_c_aot(prog_algo).source_text
    assert "float reg_n" in caot and "ary_pool" in caot and "switch (" not in caot
    v6_aot = translate_to_c_aot(ucat.compile_ucat("#DATA(t){1,2,3}\n#fixed(1)\nZ = I(V(3.8))\nJ(fn(V(4)))\n#halt\n@fn(a)\n  N = a W t[2]\n@end\n")).source_text
    assert "local_frames" in v6_aot and "ary_pool[2] = 3" in v6_aot and "switch (" not in v6_aot
    v7_aot_prog = ucat.compile_ucat(
        "#ENUM(EM){ST_A,ST_B=5}\n#STRUCT(Pt){x,y}\n#ARY(pts) X=V(2) as Pt\n#STR(s)=\"ok\"\n"
        "@fn(a,b,c,d,e,f,g,h)\n  #loc(i=V(9))\n  Ret(a W i)\n@end\n"
        "@hb\n  Z=Z W V(1)\n  #stoptimer(hb)\n@end\n"
        "X=J(fn(V(1),V(0),V(0),V(0),V(0),V(0),V(0),V(0)))\n"
        "For(Y,V(0),V(3))( Z=Z W Y )\n"
        "TRY( #throw(7) ) CATCH(N)( Z=Z W N )\n"
        "UWC(5) E J(hb)\n"
        "X=Pw(V(2),V(3)) W At2(V(1),V(1)) W CLP(V(5),V(0),V(3))\n"
        "#halt\n"
    )
    v7_aot = translate_to_c_aot(v7_aot_prog).source_text
    assert "32 * 12" in v7_aot and "powf" in v7_aot and "aot_arm_timer" in v7_aot and "aot_trap:" in v7_aot
    v6_ez = translate_to_ez80(ucat.compile_ucat("#DATA(t){1,2}\nX=t[1]\n#halt\n")).source_text
    assert "ucat_ary_t:" in v6_ez and "dd " in v6_ez
    for chk_c in (caot, v7_aot, translate_to_c_aot(snake_build.program).source_text if os.path.exists(snake_path) else caot):
        used_lbls = set(_re.findall(r"goto (L_[0-9A-F]+);", chk_c))
        def_lbls = set(_re.findall(r"^(L_[0-9A-F]+):;", chk_c, _re.MULTILINE))
        missing = used_lbls - def_lbls
        assert not missing, f"Undefined C-AOT labels: {missing}"
    print("  [PASS] x64-asm disassembly, TI-83 eZ80 ADL assembly, and Zero-VM v7 C-AOT translation")
    print("ALL SILICON SELF-TESTS PASSED!")
    return 0


_MC_DDA_X64_CACHE: Optional[Tuple[object, int, object]] = None


def get_mc_dda_x64():
    """Compile and cache bare-silicon x86-64 3D Voxel DDA raycaster kernel (~2ms for 320x180)."""
    global _MC_DDA_X64_CACHE
    if _MC_DDA_X64_CACHE is not None:
        return _MC_DDA_X64_CACHE[0]
    if not is_native_silicon_supported():
        return None

    a = X64Asm()
    # Save nonvolatile GPRs & XMM6..XMM15 (Windows x64 ABI)
    for r in (RBX, RBP, RSI, RDI, R12, R13, R14, R15):
        a.push_r64(r)
    a.sub_r64_i32(RSP, 0x100)
    for xi, xr in enumerate((XMM6, XMM7, XMM8, XMM9, XMM10, XMM11, XMM12, XMM13, XMM14, XMM15)):
        a.movdqu_mem_xmm(RSP, 0x40 + xi * 16, xr)

    a.mov_r64_r64(R15, RCX)             # R15 = ctx
    a.mov_r64_mem(R12, R15, 0x00)       # R12 = world float*
    a.movss_xmm_mem(XMM12, R15, 0x58)   # XMM12 = ox
    a.movss_xmm_mem(XMM13, R15, 0x5C)   # XMM13 = oy
    a.movss_xmm_mem(XMM14, R15, 0x60)   # XMM14 = oz
    a.mov_r32_i32(RAX, 0x7FFFFFFF)
    a.movd_xmm_r32(XMM15, RAX)          # XMM15 = abs_mask

    a.xor_r32_r32(R14, R14)             # idx = 0
    a.label("pix_loop")
    a.mov_r32_mem(RAX, R15, 0x50)       # n_pix
    a.cmp_r32_r32(R14, RAX)
    a.jge("pix_done")

    # Initialize pixel defaults
    a.xor_r32_r32(RCX, RCX)
    a.mov_r64_mem(RAX, R15, 0x28)
    a.mov_idx4_r32(RAX, R14, 0, RCX)    # out_id[idx] = 0
    a.mov_r64_mem(RAX, R15, 0x48)
    a.mov_idx4_r32(RAX, R14, 0, RCX)    # out_wat_uv[idx] = 0
    a.mov_xmm_f32(XMM3, 34.0)
    a.mov_r64_mem(RAX, R15, 0x30)
    a.movss_idx4_xmm(RAX, R14, 0, XMM3) # out_t[idx] = 34.0
    a.mov_r64_mem(RAX, R15, 0x40)
    a.movss_idx4_xmm(RAX, R14, 0, XMM3) # out_wat_t[idx] = 34.0
    a.mov_mem32_i32(RSP, 0x0C, 0)       # water_flag = 0

    # Load ray (dx, dy, dz) -> XMM0..2 and save to [RSP+0x24..0x2C]
    a.mov_r64_mem(RAX, R15, 0x10); a.movss_xmm_idx4(XMM0, RAX, R14, 0); a.movss_mem_xmm(RSP, 0x24, XMM0)
    a.mov_r64_mem(RAX, R15, 0x18); a.movss_xmm_idx4(XMM1, RAX, R14, 0); a.movss_mem_xmm(RSP, 0x28, XMM1)
    a.mov_r64_mem(RAX, R15, 0x20); a.movss_xmm_idx4(XMM2, RAX, R14, 0); a.movss_mem_xmm(RSP, 0x2C, XMM2)

    # Compute tdx, tdy, tdz -> XMM6, XMM7, XMM8
    for tag, dx_reg, td_reg in (("x", XMM0, XMM6), ("y", XMM1, XMM7), ("z", XMM2, XMM8)):
        a.movss_xmm_xmm(XMM3, dx_reg)
        a.andps(XMM3, XMM15)
        a.movss_xmm_mem(XMM4, R15, 0x68)  # 1e-6
        a.ucomiss(XMM3, XMM4)
        a.ja(f"td_{tag}_nz")
        a.movss_xmm_mem(td_reg, R15, 0x64)  # 1e12
        a.jmp(f"td_{tag}_ok")
        a.label(f"td_{tag}_nz")
        a.movss_xmm_mem(td_reg, R15, 0x78)  # 1.0
        a.divss(td_reg, XMM3)
        a.label(f"td_{tag}_ok")

    # Fast check if (ox, oy, oz) strictly inside [0.001..31.999, 0.001..13.999, 0.001..31.999]
    a.movss_xmm_mem(XMM3, R15, 0x8C)  # 0.001
    a.ucomiss(XMM12, XMM3); a.jb("clip_box")
    a.ucomiss(XMM13, XMM3); a.jb("clip_box")
    a.ucomiss(XMM14, XMM3); a.jb("clip_box")
    a.movss_xmm_mem(XMM4, R15, 0x80)  # 31.999
    a.ucomiss(XMM12, XMM4); a.jae("clip_box")
    a.ucomiss(XMM14, XMM4); a.jae("clip_box")
    a.movss_xmm_mem(XMM4, R15, 0x84)  # 13.999
    a.ucomiss(XMM13, XMM4); a.jae("clip_box")
    a.movss_mem_xmm(RSP, 0x10, XMM12)
    a.movss_mem_xmm(RSP, 0x14, XMM13)
    a.movss_mem_xmm(RSP, 0x18, XMM14)
    a.xorps(XMM3, XMM3)
    a.movss_mem_xmm(RSP, 0x1C, XMM3)  # t_off = 0.0
    a.jmp("dda_init")

    # Box slab clip for eyes outside / above Y=14
    a.label("clip_box")
    a.xorps(XMM3, XMM3)               # XMM3 = t_min = 0.0
    a.movss_xmm_mem(XMM4, R15, 0x6C)  # XMM4 = t_max = 32.0
    for tag, o_reg, d_off, hi_disp, td_reg in (
        ("x", XMM12, 0x24, 0x80, XMM6),
        ("y", XMM13, 0x28, 0x84, XMM7),
        ("z", XMM14, 0x2C, 0x80, XMM8),
    ):
        a.movss_xmm_mem(XMM5, RSP, d_off)
        a.movss_xmm_xmm(XMM9, XMM5)
        a.andps(XMM9, XMM15)
        a.movss_xmm_mem(XMM10, R15, 0x68)  # 1e-6
        a.ucomiss(XMM9, XMM10)
        a.ja(f"cb_{tag}_nz")
        a.movss_xmm_mem(XMM9, R15, 0x8C)
        a.ucomiss(o_reg, XMM9); a.jb("next_pix")
        a.movss_xmm_mem(XMM9, R15, hi_disp)
        a.ucomiss(o_reg, XMM9); a.jae("next_pix")
        a.jmp(f"cb_{tag}_ok")
        a.label(f"cb_{tag}_nz")
        # inv_d signed = 1/d = td if d>=0 else -td
        a.movss_xmm_mem(XMM9, R15, 0x8C)
        a.subss(XMM9, o_reg)
        a.divss(XMM9, XMM5)               # t0
        a.movss_xmm_mem(XMM10, R15, hi_disp)
        a.subss(XMM10, o_reg)
        a.divss(XMM10, XMM5)              # t1
        a.ucomiss(XMM9, XMM10)
        a.jbe(f"cb_{tag}_ord")
        a.movss_xmm_xmm(XMM11, XMM9); a.movss_xmm_xmm(XMM9, XMM10); a.movss_xmm_xmm(XMM10, XMM11)
        a.label(f"cb_{tag}_ord")
        a.maxss(XMM3, XMM9)
        a.minss(XMM4, XMM10)
        a.label(f"cb_{tag}_ok")

    a.ucomiss(XMM4, XMM3); a.jbe("next_pix")
    a.movss_xmm_mem(XMM5, R15, 0x6C)  # 32.0
    a.ucomiss(XMM3, XMM5); a.jae("next_pix")
    a.addss(XMM3, a_eps := XMM5) if False else None
    a.movss_xmm_mem(XMM5, R15, 0x7C)  # 0.0001
    a.addss(XMM3, XMM5)
    a.movss_mem_xmm(RSP, 0x1C, XMM3)  # t_off
    a.movss_xmm_xmm(XMM9, XMM0); a.mulss(XMM9, XMM3); a.addss(XMM9, XMM12); a.movss_mem_xmm(RSP, 0x10, XMM9)
    a.movss_xmm_xmm(XMM9, XMM1); a.mulss(XMM9, XMM3); a.addss(XMM9, XMM13); a.movss_mem_xmm(RSP, 0x14, XMM9)
    a.movss_xmm_xmm(XMM9, XMM2); a.mulss(XMM9, XMM3); a.addss(XMM9, XMM14); a.movss_mem_xmm(RSP, 0x18, XMM9)

    # Init vx(RBP), vy(RSI), vz(RDI), step_x/y/z, tmx(XMM9), tmy(XMM10), tmz(XMM11)
    a.label("dda_init")
    for s_off, v_reg, mx_v in ((0x10, RBP, 31), (0x14, RSI, 13), (0x18, RDI, 31)):
        a.movss_xmm_mem(XMM3, RSP, s_off)
        a.cvttss2si(v_reg, XMM3)
        a.cmp_r32_i32(v_reg, 0); a.jge(f"cl_hi_{v_reg}")
        a.xor_r32_r32(v_reg, v_reg)
        a.label(f"cl_hi_{v_reg}")
        a.cmp_r32_i32(v_reg, mx_v); a.jle(f"cl_ok_{v_reg}")
        a.mov_r32_i32(v_reg, mx_v)
        a.label(f"cl_ok_{v_reg}")

    for tag, d_off, s_off, v_reg, step_off, td_reg, tm_reg in (
        ("x", 0x24, 0x10, RBP, 0x00, XMM6, XMM9),
        ("y", 0x28, 0x14, RSI, 0x04, XMM7, XMM10),
        ("z", 0x2C, 0x18, RDI, 0x08, XMM8, XMM11),
    ):
        a.movss_xmm_mem(XMM0, RSP, d_off)
        a.movss_xmm_xmm(XMM3, XMM0); a.andps(XMM3, XMM15)
        a.movss_xmm_mem(XMM4, R15, 0x68)
        a.ucomiss(XMM3, XMM4); a.ja(f"tm_{tag}_nz")
        a.mov_mem32_i32(RSP, step_off, 1)
        a.movss_xmm_mem(tm_reg, R15, 0x64)
        a.jmp(f"tm_{tag}_done")
        a.label(f"tm_{tag}_nz")
        a.cvtsi2ss(XMM4, v_reg)
        a.movss_xmm_mem(XMM5, RSP, s_off)
        a.movss_xmm_mem(XMM3, R15, 0x74)  # 0.0
        a.ucomiss(XMM0, XMM3); a.jb(f"tm_{tag}_neg")
        a.mov_mem32_i32(RSP, step_off, 1)
        a.movss_xmm_mem(XMM3, R15, 0x78)  # 1.0
        a.addss(XMM4, XMM3)
        a.subss(XMM4, XMM5)
        a.jmp(f"tm_{tag}_mul")
        a.label(f"tm_{tag}_neg")
        a.mov_mem32_i32(RSP, step_off, -1)
        a.subss(XMM5, XMM4)
        a.movss_xmm_xmm(XMM4, XMM5)
        a.label(f"tm_{tag}_mul")
        a.mulss(XMM4, td_reg)
        a.movss_xmm_mem(XMM3, RSP, 0x1C)  # t_off
        a.addss(XMM4, XMM3)
        a.movss_xmm_xmm(tm_reg, XMM4)
        a.label(f"tm_{tag}_done")

    # Initial cell water check (if in_water == 0)
    a.mov_r32_mem(RAX, R15, 0x54)
    a.test_r32_r32(RAX, RAX)
    a.jne("dda_start")
    a.mov_r32_r32(RAX, RSI); a.shl_r32_i8(RAX, 10)
    a.mov_r32_r32(RCX, RDI); a.shl_r32_i8(RCX, 5)
    a.or_r32_r32(RAX, RCX); a.or_r32_r32(RAX, RBP)
    a.movss_xmm_idx4(XMM0, R12, RAX, 0)
    a.cvttss2si(RCX, XMM0)
    a.cmp_r32_i32(RCX, 10)
    a.jne("dda_start")
    a.mov_mem32_i32(RSP, 0x0C, 1)
    a.mov_r32_i32(RCX, 0x100)
    a.mov_r64_mem(RAX, R15, 0x48); a.mov_idx4_r32(RAX, R14, 0, RCX)
    a.mov_xmm_f32(XMM0, 0.05)
    a.mov_r64_mem(RAX, R15, 0x40); a.movss_idx4_xmm(RAX, R14, 0, XMM0)

    a.label("dda_start")
    a.mov_r32_i32(R13, 44)            # step limit = 44
    a.label("dda_loop")
    a.test_r32_r32(R13, R13)
    a.jle("next_pix")
    a.add_r32_i32(R13, -1)

    # Find min(tmx=XMM9, tmy=XMM10, tmz=XMM11) -> RBX=sd (0,1,2), XMM3=t_cur
    a.xor_r32_r32(RBX, RBX)
    a.movss_xmm_xmm(XMM3, XMM9)
    a.ucomiss(XMM10, XMM3); a.jae("chk_z")
    a.mov_r32_i32(RBX, 1)
    a.movss_xmm_xmm(XMM3, XMM10)
    a.label("chk_z")
    a.ucomiss(XMM11, XMM3); a.jae("step_axis")
    a.mov_r32_i32(RBX, 2)
    a.movss_xmm_xmm(XMM3, XMM11)

    a.label("step_axis")
    a.movss_xmm_mem(XMM4, R15, 0x6C)  # t >= 32.0 -> break
    a.ucomiss(XMM3, XMM4); a.jae("next_pix")

    a.cmp_r32_i32(RBX, 0); a.jne("step_not_x")
    a.addss(XMM9, XMM6)
    a.mov_r32_mem(RAX, RSP, 0x00)
    a.add_r32_r32(RBP, RAX)
    a.cmp_r32_i32(RBP, 0); a.jl("next_pix")
    a.cmp_r32_i32(RBP, 32); a.jge("next_pix")
    a.jmp("sample_cell")

    a.label("step_not_x")
    a.cmp_r32_i32(RBX, 1); a.jne("step_z")
    a.addss(XMM10, XMM7)
    a.mov_r32_mem(RAX, RSP, 0x04)
    a.add_r32_r32(RSI, RAX)
    a.cmp_r32_i32(RSI, 0); a.jl("next_pix")
    a.cmp_r32_i32(RSI, 14); a.jge("next_pix")
    a.jmp("sample_cell")

    a.label("step_z")
    a.addss(XMM11, XMM8)
    a.mov_r32_mem(RAX, RSP, 0x08)
    a.add_r32_r32(RDI, RAX)
    a.cmp_r32_i32(RDI, 0); a.jl("next_pix")
    a.cmp_r32_i32(RDI, 32); a.jge("next_pix")

    a.label("sample_cell")
    a.mov_r32_r32(RAX, RSI); a.shl_r32_i8(RAX, 10)
    a.mov_r32_r32(RCX, RDI); a.shl_r32_i8(RCX, 5)
    a.or_r32_r32(RAX, RCX); a.or_r32_r32(RAX, RBP)
    a.movss_xmm_idx4(XMM0, R12, RAX, 0)
    a.cvttss2si(RCX, XMM0)            # RCX = cid
    a.cmp_r32_i32(RCX, 0); a.jle("dda_loop")

    # Compute exact face UV -> RAX=ui (0..15), RDX=vi (0..15)
    # XMM4 = u_flt, XMM5 = v_flt
    a.movss_xmm_mem(XMM0, RSP, 0x24)  # dx
    a.movss_xmm_mem(XMM1, RSP, 0x28)  # dy
    a.movss_xmm_mem(XMM2, RSP, 0x2C)  # dz

    a.cmp_r32_i32(RBX, 1); a.je("uv_y")
    a.cmp_r32_i32(RBX, 0); a.je("uv_x")
    # Z face: u = ox + t*dx - vx, v = 1 - (oy + t*dy - vy)
    a.mulss(XMM0, XMM3); a.addss(XMM0, XMM12); a.cvtsi2ss(XMM4, RBP); a.subss(XMM0, XMM4)
    a.mulss(XMM1, XMM3); a.addss(XMM1, XMM13); a.cvtsi2ss(XMM5, RSI); a.subss(XMM1, XMM5)
    a.movss_xmm_mem(XMM5, R15, 0x78); a.subss(XMM5, XMM1)
    a.movss_xmm_xmm(XMM4, XMM0)
    a.jmp("uv_quant")

    a.label("uv_x")
    # X face: u = oz + t*dz - vz, v = 1 - (oy + t*dy - vy)
    a.mulss(XMM2, XMM3); a.addss(XMM2, XMM14); a.cvtsi2ss(XMM4, RDI); a.subss(XMM2, XMM4)
    a.mulss(XMM1, XMM3); a.addss(XMM1, XMM13); a.cvtsi2ss(XMM5, RSI); a.subss(XMM1, XMM5)
    a.movss_xmm_mem(XMM5, R15, 0x78); a.subss(XMM5, XMM1)
    a.movss_xmm_xmm(XMM4, XMM2)
    a.jmp("uv_quant")

    a.label("uv_y")
    # Y face: u = ox + t*dx - vx, v = oz + t*dz - vz
    a.mulss(XMM0, XMM3); a.addss(XMM0, XMM12); a.cvtsi2ss(XMM4, RBP); a.subss(XMM0, XMM4)
    a.mulss(XMM2, XMM3); a.addss(XMM2, XMM14); a.cvtsi2ss(XMM5, RDI); a.subss(XMM2, XMM5)
    a.movss_xmm_xmm(XMM4, XMM0)
    a.movss_xmm_xmm(XMM5, XMM2)

    a.label("uv_quant")
    a.movss_xmm_mem(XMM0, R15, 0x74)  # 0.0
    a.movss_xmm_mem(XMM1, R15, 0x88)  # 0.9999
    a.movss_xmm_mem(XMM2, R15, 0x70)  # 16.0
    a.maxss(XMM4, XMM0); a.minss(XMM4, XMM1); a.mulss(XMM4, XMM2); a.cvttss2si(RAX, XMM4); a.and_r32_i32(RAX, 15)
    a.maxss(XMM5, XMM0); a.minss(XMM5, XMM1); a.mulss(XMM5, XMM2); a.cvttss2si(RDX, XMM5); a.and_r32_i32(RDX, 15)

    # Water pass-through (cid == 10)
    a.cmp_r32_i32(RCX, 10); a.jne("not_wat")
    a.mov_r32_mem(R8, R15, 0x54)      # in_water
    a.test_r32_r32(R8, R8); a.jne("dda_loop")
    a.mov_r32_mem(R8, RSP, 0x0C)      # water_flag
    a.test_r32_r32(R8, R8); a.jne("dda_loop")
    a.mov_mem32_i32(RSP, 0x0C, 1)
    a.mov_r64_mem(R8, R15, 0x40); a.movss_idx4_xmm(R8, R14, 0, XMM3) # out_wat_t[idx] = t_cur
    a.shl_r32_i8(RAX, 4); a.or_r32_r32(RAX, RDX); a.add_r32_i32(RAX, 0x100)
    a.mov_r64_mem(R8, R15, 0x48); a.mov_idx4_r32(R8, R14, 0, RAX)
    a.jmp("dda_loop")

    a.label("not_wat")
    # f_idx -> R8 (0=top, 1=side, 2=bot), shade_face -> R9 (0=top, 1=sideX, 2=sideZ, 3=bot)
    a.cmp_r32_i32(RBX, 1); a.je("face_y")
    a.mov_r32_i32(R8, 1)
    a.cmp_r32_i32(RBX, 0); a.jne("face_z")
    a.mov_r32_i32(R9, 1); a.jmp("chk_cut")
    a.label("face_z")
    a.mov_r32_i32(R9, 2); a.jmp("chk_cut")
    a.label("face_y")
    a.movss_xmm_mem(XMM0, RSP, 0x28)  # dy
    a.movss_xmm_mem(XMM1, R15, 0x74)  # 0.0
    a.ucomiss(XMM0, XMM1); a.jae("face_bot")
    a.xor_r32_r32(R8, R8); a.xor_r32_r32(R9, R9); a.jmp("chk_cut")
    a.label("face_bot")
    a.mov_r32_i32(R8, 2); a.mov_r32_i32(R9, 3)

    a.label("chk_cut")
    a.cmp_r32_i32(RCX, 11); a.je("do_cut")
    a.cmp_r32_i32(RCX, 24); a.je("do_cut")
    a.cmp_r32_i32(RCX, 25); a.jne("commit_hit")
    a.label("do_cut")
    # offset = (((cid * 3 + f_idx) * 256) + v * 16 + u) * 4 + 3
    a.imul_r32_r32_i32(R10, RCX, 3)
    a.add_r32_r32(R10, R8)
    a.shl_r32_i8(R10, 8)
    a.mov_r32_r32(R11, RDX); a.shl_r32_i8(R11, 4); a.add_r32_r32(R10, R11)
    a.add_r32_r32(R10, RAX)
    a.shl_r32_i8(R10, 2); a.add_r32_i32(R10, 3)
    a.mov_r64_mem(R11, R15, 0x08)     # blocks_ptr
    a.movzx_r32_mem8_idx1(R10, R11, R10, 0)
    a.cmp_r32_i32(R10, 100); a.jl("dda_loop")

    a.label("commit_hit")
    a.mov_r64_mem(R8, R15, 0x28); a.mov_idx4_r32(R8, R14, 0, RCX)    # out_id[idx] = cid
    a.mov_r64_mem(R8, R15, 0x30); a.movss_idx4_xmm(R8, R14, 0, XMM3) # out_t[idx] = t_cur
    # pack = (R9<<28) | (u<<24) | (v<<20) | (vy<<12) | (vz<<6) | vx
    a.shl_r32_i8(R9, 28)
    a.shl_r32_i8(RAX, 24); a.or_r32_r32(R9, RAX)
    a.shl_r32_i8(RDX, 20); a.or_r32_r32(R9, RDX)
    a.mov_r32_r32(RAX, RSI); a.shl_r32_i8(RAX, 12); a.or_r32_r32(R9, RAX)
    a.mov_r32_r32(RAX, RDI); a.shl_r32_i8(RAX, 6); a.or_r32_r32(R9, RAX)
    a.or_r32_r32(R9, RBP)
    a.mov_r64_mem(R8, R15, 0x38); a.mov_idx4_r32(R8, R14, 0, R9)     # out_pack[idx]

    a.label("next_pix")
    a.add_r32_i32(R14, 1)
    a.jmp("pix_loop")

    a.label("pix_done")
    for xi, xr in enumerate((XMM6, XMM7, XMM8, XMM9, XMM10, XMM11, XMM12, XMM13, XMM14, XMM15)):
        a.movdqu_xmm_mem(xr, RSP, 0x40 + xi * 16)
    a.add_r64_i32(RSP, 0x100)
    for r in reversed((RBX, RBP, RSI, RDI, R12, R13, R14, R15)):
        a.pop_r64(r)
    a.ret()

    raw = a.resolve_fixups()
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.VirtualAlloc.argtypes = [ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_uint32]
    k32.VirtualAlloc.restype = ctypes.c_void_p
    sz = max(4096, _align_up(len(raw), 4096))
    ptr = k32.VirtualAlloc(None, sz, 0x3000, 0x40)
    if not ptr:
        return None
    ctypes.memmove(ptr, raw, len(raw))
    fn = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(ptr)
    _MC_DDA_X64_CACHE = (fn, ptr, k32)
    return fn


_MC_DDA_X64_CACHE_KEEPALIVE = True


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="UCAT Direct-to-Silicon Compiler (No VM)")
    parser.add_argument("action", nargs="?", choices=["build", "run", "asm"], help="Action to perform")
    parser.add_argument("input", nargs="?", help="Path to .ucat source file")
    parser.add_argument("-o", "--output", help="Output file path (.exe / .asm / .c)")
    parser.add_argument(
        "--target",
        choices=["x64-exe", "x64-asm", "ez80", "c-aot"],
        default="x64-exe",
        help="Target silicon output format",
    )
    parser.add_argument("--gui", action="store_true", help="Build Windows GUI subsystem (no console window)")
    parser.add_argument("--self-test", action="store_true", help="Run native silicon compiler self-tests")

    args = parser.parse_args(argv)
    if args.self_test:
        return run_self_tests()

    if not args.action or not args.input:
        parser.print_help()
        return 1

    with open(args.input, "r", encoding="utf-8") as f:
        src = f.read()

    if args.action == "run":
        prog = ucat.compile_ucat(src)
        res = run_x64_jit(prog)
        for line in res["logs"]:
            print(line)
        print(
            f"[SILICON JIT] {res['code_bytes']}B native x86-64 in {res['elapsed_ms']:.3f}ms | "
            f"N={res['regs']['N']:g} X={res['regs']['X']:g} Y={res['regs']['Y']:g} Z={res['regs']['Z']:g}"
        )
        return 0

    if args.action == "build":
        subsys = 2 if args.gui else 3
        b = compile_to_silicon(src, target="x64-exe", subsystem=subsys)
        out_path = args.output or (os.path.splitext(args.input)[0] + "_silicon.exe")
        with open(out_path, "wb") as f:
            f.write(b.output_bytes)
        print(f"Built zero-VM standalone PE64 executable: {out_path} ({len(b.output_bytes)} bytes, {len(b.native_bytes)}B native x64)")
        return 0

    if args.action == "asm":
        b = compile_to_silicon(src, target=args.target)
        txt = b.format_disassembly() if args.target == "x64-asm" else b.source_text
        if args.output:
            with open(args.output, "w", encoding="utf-8") as f:
                f.write(txt)
            print(f"Wrote {args.target} translation to {args.output} ({len(txt)} chars)")
        else:
            print(txt)
        return 0

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
