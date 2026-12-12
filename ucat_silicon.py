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
RT_STATE_SIZE = 704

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
OFF_LOCALS = RT_DATA_BASE_END + 16
RT_DATA_TOTAL_FIXED = OFF_LOCALS + 1024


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
    ):
        return pc + 2
    if op in (
        ucat.OP_PRINT_STR, ucat.OP_JMP, ucat.OP_JZ, ucat.OP_CALL,
        ucat.OP_UWC_JMP, ucat.OP_UWC_CALL, ucat.OP_RAYCAST,
        ucat.OP_TILEMAP, ucat.OP_MML, ucat.OP_COMM_BUF,
    ):
        return pc + 3
    if op in (ucat.OP_SYSCALL, ucat.OP_WPRINT_STR):
        return pc + 4
    if op == ucat.OP_PUSH_F32:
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
        a.mov_mem32_i32(R15, OFF_FIXED_MODE, 0)
        a.mov_mem32_i32(R15, OFF_CSP_DEPTH, 0)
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
        a.ret()
    else:
        enter_aligned(0x80)
        a.call("rt_ensure_window")
        a.call("rt_pump_events")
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
        leave_aligned()

    # 18) rt_delay_ms(ecx=ms)
    a.align(16, 0x90)
    a.label("rt_delay_ms")
    a.cmp_r32_i32(RCX, 0)
    a.jg("rt_dl_go")
    a.ret()
    a.label("rt_dl_go")
    if not is_pe_exe:
        enter_aligned(0x40)
        a.mov_r32_r32(RDX, RCX)
        a.mov_r64_mem(RCX, R15, OFF_JIT_CTX)
        a.mov_r64_mem(RAX, R15, OFF_JIT_DELAY_FN)
        a.call_reg(RAX)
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
            argc = min(8, code[pc + 1])
            if argc > 0:
                a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
                a.and_r32_i32(RAX, 31)
                a.shl_r32_i8(RAX, 3)
                for ai in range(argc - 1, -1, -1):
                    a.ucat_pop_xmm(XMM0)
                    a.movss_idx4_xmm(R15, RAX, OFF_LOCALS + ai * 4, XMM0)
            a.note(ns, f"@{pc:04X} ENTER_ARGS {argc}")
            pc += 2

        elif op == ucat.OP_LOAD_LOCAL:
            slot = code[pc + 1] & 7
            a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
            a.and_r32_i32(RAX, 31)
            a.shl_r32_i8(RAX, 3)
            a.movss_xmm_idx4(XMM0, R15, RAX, OFF_LOCALS + slot * 4)
            a.ucat_push_xmm(XMM0)
            a.note(ns, f"@{pc:04X} LOAD_LOCAL #{slot}")
            pc += 2

        elif op == ucat.OP_STORE_LOCAL:
            slot = code[pc + 1] & 7
            a.ucat_pop_xmm(XMM0)
            a.mov_r32_mem(RAX, R15, OFF_CSP_DEPTH)
            a.and_r32_i32(RAX, 31)
            a.shl_r32_i8(RAX, 3)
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
            a.cvttss2si(RCX, XMM0)
            a.call("rt_delay_ms")
            if op == ucat.OP_UWC_CALL:
                a.call(f"uc_{target}")
            else:
                a.jmp(f"uc_{target}")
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

def run_x64_jit(
    prog: ucat.UcatProgram,
    *,
    keys: Optional[Dict[int, bool]] = None,
    max_ticks: int = 2000,
    no_sleep: bool = False,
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

    try:
        ctypes.memmove(code_ptr, raw_code, len(raw_code))
        rt_addr = ctypes.addressof(rt_buf)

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

        entry_fn = ctypes.CFUNCTYPE(None, ctypes.c_void_p)(code_ptr + entry_off)
        t0 = time.perf_counter()
        entry_fn(rt_addr)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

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
            "fb": [fb_buf[i] for i in range((RT_DISP_CW * RT_DISP_CH) if _detect_color_hint(prog) else (RT_DISP_W * RT_DISP_H))],
            "warnings": warnings,
        }
    finally:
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
            if not self.no_sleep and not self._closed:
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

        self._cbs = (cb_print_str, cb_print_num, cb_key, cb_flush, cb_time, cb_delay, cb_sound, cb_ppu, cb_draw, cb_sys)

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
        cb_pstr, cb_pnum, cb_k, cb_f, cb_t, cb_d, cb_s, cb_ppu, cb_drw, cb_sys = self._cbs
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
            return "OK" if self.last_err == "OK" else self.last_err
        return "FRAME"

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
        "static float local_frames[32 * 8];",
        "static int fixed_mode = 0, mml_active = 0;",
        "static uint32_t fb_argb[UCAT_DISP_CW * UCAT_DISP_CH];",
        "static float sp_stack[128];",
        "static int sp_top = 0;",
        "static int last_x = 0, last_y = 0, text_x = 2, text_y = 2;",
        "static uint32_t draw_argb = 0xFFFFFFFFU, bg_argb = 0xFF000000U;",
        "static uint32_t rng_state = 0x13579BDFUL;",
        "static int last_key = 0, mouse_x = 0, mouse_y = 0, screen_target = 3;",
        "",
        "static inline void pushf(float v) { sp_stack[sp_top++] = v; }",
        "static inline float popf(void) { return sp_stack[--sp_top]; }",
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
        "",
        "int main(void) {",
        "    float a, b, c, d;",
        "    static uint32_t ret_sp = 0;",
        "    static void *ret_stack[64];",
        "    (void)a; (void)b; (void)c; (void)d; (void)ret_sp; (void)ret_stack;",
        "    (void)reg_n; (void)reg_x; (void)reg_y; (void)reg_z; (void)ary_pool; (void)fb_argb;",
        "    (void)last_x; (void)last_y; (void)text_x; (void)text_y; (void)draw_argb; (void)bg_argb;",
        "    (void)rng_state; (void)last_key; (void)mouse_x; (void)mouse_y; (void)screen_target;",
        "    (void)local_frames; (void)fixed_mode; (void)mml_active;",
    ]
    for ary in prog.arrays:
        for d_i, dv in enumerate(ary.init_data):
            _lit = f"{float(dv):.9g}"
            if not any(ch in _lit for ch in ".eE"):
                _lit += ".0"  # C99 requires a decimal point before the 'f' suffix
            lines.append(f"    ary_pool[{ary.base + d_i}] = {_lit}f;")

    # Pre-scan exact branch/call targets so zero unused labels trigger -Wunused-label
    targets = set()
    scan_pc = 0
    while scan_pc < len(code):
        sop = code[scan_pc]
        if sop in (ucat.OP_JMP, ucat.OP_JZ, ucat.OP_CALL, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
            targets.add(struct.unpack_from("<H", code, scan_pc + 1)[0])
        scan_pc = _next_bc_pc(code, scan_pc)

    has_calls = False
    walk_pc = 0
    while walk_pc < len(code):
        if code[walk_pc] == ucat.OP_CALL:
            has_calls = True
            break
        walk_pc = _next_bc_pc(code, walk_pc)

    pc = 0
    call_id = 0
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
            argc = min(8, code[pc + 1])
            for ai in range(argc - 1, -1, -1):
                lines.append(f"    local_frames[(ret_sp & 31U) * 8U + {ai}U] = popf();")
            pc += 2
        elif op == ucat.OP_LOAD_LOCAL:
            slot = code[pc + 1] & 7
            lines.append(f"    pushf(local_frames[(ret_sp & 31U) * 8U + {slot}U]);")
            pc += 2
        elif op == ucat.OP_STORE_LOCAL:
            slot = code[pc + 1] & 7
            lines.append(f"    local_frames[(ret_sp & 31U) * 8U + {slot}U] = popf();")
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
        else:
            if op in (ucat.OP_UH, ucat.OP_UV):
                lines.append("    b = popf(); a = popf();")
            elif op in (ucat.OP_LINE, ucat.OP_RECT, ucat.OP_BOX, ucat.OP_SET_FOG, ucat.OP_SCARE):
                lines.append("    d = popf(); c = popf(); b = popf(); a = popf();")
            elif op in (ucat.OP_SET_RGB, ucat.OP_BG, ucat.OP_CIRCLE):
                lines.append("    c = popf(); b = popf(); a = popf();")
            elif op in (ucat.OP_SET_COLOR, ucat.OP_CLR_COLOR, ucat.OP_UCW, ucat.OP_MUSIC, ucat.OP_SET_PACK, ucat.OP_UWC_JMP, ucat.OP_UWC_CALL):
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

    # 4. eZ80 & C-AOT & x64-asm listing checks
    dis = compile_to_silicon(math_src, target="x64-asm").format_disassembly()
    assert "x87 fsin" in dis and "XMM12" in dis
    ez = translate_to_ez80(prog_math).source_text
    assert "assume adl=1" in ez and "ez80_fsin" in ez
    import re as _re
    caot = translate_to_c_aot(prog_algo).source_text
    assert "float reg_n" in caot and "ary_pool" in caot and "switch (" not in caot
    v6_aot = translate_to_c_aot(ucat.compile_ucat("#DATA(t){1,2,3}\n#fixed(1)\nZ = I(V(3.8))\nJ(fn(V(4)))\n#halt\n@fn(a)\n  N = a W t[2]\n@end\n")).source_text
    assert "local_frames" in v6_aot and "ary_pool[2] = 3" in v6_aot and "switch (" not in v6_aot
    v6_ez = translate_to_ez80(ucat.compile_ucat("#DATA(t){1,2}\nX=t[1]\n#halt\n")).source_text
    assert "ucat_ary_t:" in v6_ez and "dd " in v6_ez
    for chk_c in (caot, translate_to_c_aot(snake_build.program).source_text if os.path.exists(snake_path) else caot):
        used_lbls = set(_re.findall(r"goto (L_[0-9A-F]+);", chk_c))
        def_lbls = set(_re.findall(r"^(L_[0-9A-F]+):;", chk_c, _re.MULTILINE))
        missing = used_lbls - def_lbls
        assert not missing, f"Undefined C-AOT labels: {missing}"
    print("  [PASS] x64-asm disassembly, TI-83 eZ80 ADL assembly, and Zero-VM C-AOT translation")
    print("ALL SILICON SELF-TESTS PASSED!")
    return 0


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
