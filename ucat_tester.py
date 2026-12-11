#!/usr/bin/env python3
"""
UCAT Language Checker, Compiler, Disassembler, and TI-83 CE Simulator.

Mirrors the ucat.h / ucat.c opcode specification, two-pass syntax validator,
and bytecode VM so you can check and play-test UCAT programs interactively
on Windows/macOS/Linux.

Usage:
    python ucat_tester.py                      # Launch GUI tester (loads Snake)
    python ucat_tester.py my_prog.ucat         # Launch GUI tester with file
    python ucat_tester.py check my_prog.ucat   # Strict syntax & compile check
    python ucat_tester.py watch my_prog.ucat   # Auto-check whenever file saves
    python ucat_tester.py run my_prog.ucat     # Headless CLI execution
    python ucat_tester.py --self-test          # Run built-in test suite + Snake smoke test
"""

from __future__ import annotations

import argparse
import math
import os
import struct
import sys
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# Constants matching ucat.h
# ---------------------------------------------------------------------------

UCAT_MAX_CODE_SIZE = 8192
UCAT_MAX_STRINGS_SIZE = 2048
UCAT_MAX_LABELS = 128
UCAT_MAX_NAME_LEN = 24
UCAT_MAX_ARRAYS = 24
UCAT_MAX_ARRAY_POOL = 2048
UCAT_MAX_ALIASES = 64
UCAT_MAX_ALIAS_LEN = 64
UCAT_STACK_SIZE = 64
UCAT_CALL_STACK_SIZE = 32
UCAT_MAX_TIMERS = 8
UCAT_MAX_NESTING = 16
UCAT_DISP_W = 128
UCAT_DISP_H = 64
UCAT_DISP_CW = 160
UCAT_DISP_CH = 120
UCAT_INVALID_PC = 0xFFFF

# Opcodes (exact numeric match with ucat.h)
OP_NOP = 0x00
OP_HALT = 0x01
OP_CLEARED = 0x02
OP_PUSH_0 = 0x03
OP_PUSH_1 = 0x04
OP_PUSH_I8 = 0x05
OP_PUSH_F32 = 0x06
OP_POP = 0x07
OP_LOAD_N = 0x08
OP_LOAD_X = 0x09
OP_LOAD_Y = 0x0A
OP_LOAD_Z = 0x0B
OP_STORE_N = 0x0C
OP_STORE_X = 0x0D
OP_STORE_Y = 0x0E
OP_STORE_Z = 0x0F
OP_ARY_LOAD = 0x10
OP_ARY_STORE = 0x11
OP_ARY_LOAD2D = 0x12
OP_ARY_STORE2D = 0x13
OP_CRA = 0x14
OP_CR_BLOCK = 0x15
OP_ADD = 0x16
OP_SUB = 0x17
OP_MUL = 0x18
OP_DIV = 0x19
OP_NEG = 0x1A
OP_SQRT = 0x1B
OP_SIN = 0x1C
OP_COS = 0x1D
OP_TAN = 0x1E
OP_EQ = 0x1F
OP_LT = 0x20
OP_GT = 0x21
OP_PRINT_STR = 0x22
OP_PRINT_VAR = 0x23
OP_PRINT_VAL = 0x24
OP_DSP = 0x25
OP_UH = 0x26
OP_UV = 0x27
OP_DISPLAY_UNTIL = 0x28
OP_UCW = 0x29
OP_UWC_JMP = 0x2A
OP_UWC_CALL = 0x2B
OP_KEY = 0x2C
OP_JMP = 0x2D
OP_JZ = 0x2E
OP_CALL = 0x2F
OP_RET = 0x30
OP_SYSCALL = 0x31
OP_MOD = 0x32
OP_NEQ = 0x33
OP_AND = 0x34
OP_OR = 0x35
OP_FLOOR = 0x36
OP_ABS = 0x37
OP_CLR_COLOR = 0x38
OP_SET_COLOR = 0x39
OP_BG = 0x3A
OP_RAYCAST = 0x3B
OP_SPRITE3D = 0x3C
OP_BLIT2D = 0x3D

OP_NAMES = {
    OP_NOP: "OP_NOP", OP_HALT: "OP_HALT", OP_CLEARED: "OP_CLEARED",
    OP_PUSH_0: "OP_PUSH_0", OP_PUSH_1: "OP_PUSH_1", OP_PUSH_I8: "OP_PUSH_I8",
    OP_PUSH_F32: "OP_PUSH_F32", OP_POP: "OP_POP",
    OP_LOAD_N: "OP_LOAD_N", OP_LOAD_X: "OP_LOAD_X", OP_LOAD_Y: "OP_LOAD_Y", OP_LOAD_Z: "OP_LOAD_Z",
    OP_STORE_N: "OP_STORE_N", OP_STORE_X: "OP_STORE_X", OP_STORE_Y: "OP_STORE_Y", OP_STORE_Z: "OP_STORE_Z",
    OP_ARY_LOAD: "OP_ARY_LOAD", OP_ARY_STORE: "OP_ARY_STORE",
    OP_ARY_LOAD2D: "OP_ARY_LOAD2D", OP_ARY_STORE2D: "OP_ARY_STORE2D",
    OP_CRA: "OP_CRA", OP_CR_BLOCK: "OP_CR_BLOCK",
    OP_ADD: "OP_ADD", OP_SUB: "OP_SUB", OP_MUL: "OP_MUL", OP_DIV: "OP_DIV",
    OP_NEG: "OP_NEG", OP_SQRT: "OP_SQRT", OP_SIN: "OP_SIN", OP_COS: "OP_COS", OP_TAN: "OP_TAN",
    OP_EQ: "OP_EQ", OP_LT: "OP_LT", OP_GT: "OP_GT",
    OP_PRINT_STR: "OP_PRINT_STR", OP_PRINT_VAR: "OP_PRINT_VAR", OP_PRINT_VAL: "OP_PRINT_VAL",
    OP_DSP: "OP_DSP", OP_UH: "OP_UH", OP_UV: "OP_UV", OP_DISPLAY_UNTIL: "OP_DISPLAY_UNTIL",
    OP_UCW: "OP_UCW", OP_UWC_JMP: "OP_UWC_JMP", OP_UWC_CALL: "OP_UWC_CALL", OP_KEY: "OP_KEY",
    OP_JMP: "OP_JMP", OP_JZ: "OP_JZ", OP_CALL: "OP_CALL", OP_RET: "OP_RET",
    OP_SYSCALL: "OP_SYSCALL",
    OP_MOD: "OP_MOD", OP_NEQ: "OP_NEQ", OP_AND: "OP_AND", OP_OR: "OP_OR",
    OP_FLOOR: "OP_FLOOR", OP_ABS: "OP_ABS",
    OP_CLR_COLOR: "OP_CLR_COLOR", OP_SET_COLOR: "OP_SET_COLOR",
    OP_BG: "OP_BG", OP_RAYCAST: "OP_RAYCAST",
    OP_SPRITE3D: "OP_SPRITE3D", OP_BLIT2D: "OP_BLIT2D",
}

REG_N, REG_X, REG_Y, REG_Z = 0, 1, 2, 3

KEYS = {
    "up": 1, "down": 2, "left": 3, "right": 4, "enter": 5, "space": 6,
    "esc": 7, "back": 8, "clear": 9, "2nd": 10, "alpha": 11, "mode": 12,
    "del": 13, "f1": 14, "f2": 15, "f3": 16, "f4": 17,
}

SYSCALLS = {
    "wlan": 1, "gpio": 2, "i2c": 3, "spi": 4, "uart": 5, "adc": 6, "pwm": 7, "ble": 8, "mus": 9
}


def f32(val: float) -> float:
    return struct.unpack("<f", struct.pack("<f", float(val)))[0]


class UcatError(Exception):
    def __init__(self, code: str, line: int, col: int, message: str):
        super().__init__(message)
        self.code = code
        self.line = line
        self.col = col
        self.message = message


# ---------------------------------------------------------------------------
# Lexer
# ---------------------------------------------------------------------------

def is_space(c: str) -> bool:
    return c in (" ", "\t", "\r", "\n")


def is_alpha(c: str) -> bool:
    return ("a" <= c <= "z") or ("A" <= c <= "Z")


def is_digit(c: str) -> bool:
    return "0" <= c <= "9"


def is_ident_cont(c: str) -> bool:
    return is_alpha(c) or is_digit(c) or c == "_"


KEYWORDS = {
    "N": ("REG", REG_N), "X": ("REG", REG_X), "Y": ("REG", REG_Y), "Z": ("REG", REG_Z),
    "V": ("KW_V", 0), "W": ("KW_W", 0), "A": ("KW_A", 0), "M": ("KW_M", 0), "R": ("KW_R", 0),
    "Mo": ("KW_MO", 0),
    "Si": ("KW_SI", 0), "Co": ("KW_CO", 0), "Ta": ("KW_TA", 0),
    "Sq": ("KW_SQ", 0), "Fl": ("KW_FL", 0), "Ab": ("KW_AB", 0),
    "E": ("KW_E", 0), "Ne": ("KW_NE", 0), "St": ("KW_ST", 0), "Bt": ("KW_BT", 0),
    "An": ("KW_AN", 0), "Or": ("KW_OR", 0), "If": ("KW_IF", 0),
    "CRA": ("KW_CRA", 0), "CR": ("KW_CR", 0),
    "DSP": ("KW_DSP", 0), "UH": ("KW_UH", 0), "UV": ("KW_UV", 0), "U": ("KW_U", 0),
    "Cf": ("KW_CF", 0), "Cl": ("KW_CL", 0), "Bg": ("KW_BG", 0),
    "Rc": ("KW_RC", 0), "Sp": ("KW_SP", 0), "Bl": ("KW_BL", 0),
    "UCW": ("KW_UCW", 0), "UWC": ("KW_UWC", 0), "IUC": ("KW_IUC", 0),
    "J": ("KW_J", 0), "O": ("KW_O", 0),
}


@dataclass
class Token:
    type: str
    offset: int
    length: int
    line: int
    col: int
    text: str = ""
    sub: int = 0
    num_val: float = 0.0


class Lexer:
    def __init__(self, src: str, aliases: Optional[Dict[str, str]] = None):
        self.src = src
        self.n = len(src)
        self.pos = 0
        self.line = 1
        self.col = 1
        self.aliases = aliases if aliases is not None else {}
        self.exp: List[List] = []  # [str, len, pos]

    def clone(self) -> "Lexer":
        lx = Lexer(self.src, self.aliases)
        lx.pos, lx.line, lx.col = self.pos, self.line, self.col
        lx.exp = [list(f) for f in self.exp]
        return lx

    def _cur_buf(self) -> Tuple[str, int, int]:
        if self.exp:
            f = self.exp[-1]
            return f[0], f[2], f[1]
        return self.src, self.pos, self.n

    def peek(self) -> str:
        s, p, n = self._cur_buf()
        return s[p] if p < n else ""

    def advance(self) -> str:
        if self.exp:
            f = self.exp[-1]
            c = f[0][f[2]]
            f[2] += 1
            return c
        c = self.src[self.pos]
        self.pos += 1
        if c == "\n":
            self.line += 1
            self.col = 1
        else:
            self.col += 1
        return c

    def next_token(self) -> Token:
        while True:
            while self.exp and self.exp[-1][2] >= self.exp[-1][1]:
                self.exp.pop()

            while True:
                while self.exp and self.exp[-1][2] >= self.exp[-1][1]:
                    self.exp.pop()
                s, p, n = self._cur_buf()
                if p >= n:
                    break
                c = self.peek()
                if is_space(c):
                    self.advance()
                    continue
                if c == "_":
                    sl, sc = self.line, self.col
                    self.advance()
                    while True:
                        s2, p2, n2 = self._cur_buf()
                        if p2 >= n2:
                            raise UcatError("UCAT_ERR_UNCLOSED_COMMENT", sl, sc, "Unclosed '_comment_' block")
                        if self.peek() == "_":
                            break
                        self.advance()
                    self.advance()
                    continue
                break

            s, off, n = self._cur_buf()
            line, col = self.line, self.col
            if off >= n:
                return Token("EOF", off, 0, line, col)

            c = self.peek()
            single = {
                "(": "LPAREN", ")": "RPAREN", "[": "LBRACK", "]": "RBRACK",
                "=": "EQ_ASSIGN", ",": "COMMA", "-": "MINUS",
            }
            if c in single:
                self.advance()
                return Token(single[c], off, 1, line, col, c)

            if c == "#":
                self.advance()
                s2, p2, n2 = self._cur_buf()
                if p2 < n2 and is_alpha(self.peek()):
                    tp, tl, tc = p2, self.line, self.col
                    ident_start = p2
                    while True:
                        _, pn, nn = self._cur_buf()
                        if pn >= nn or not is_ident_cont(self.peek()):
                            break
                        self.advance()
                    _, pend, _ = self._cur_buf()
                    ident = s2[ident_start:pend]
                    if ident == "ARY":
                        return Token("DIR_ARY", off, pend - off, line, col, "#ARY")
                    if ident == "De":
                        return Token("DIR_DE", off, pend - off, line, col, "#De")
                    if ident == "screen":
                        return Token("DIR_SCREEN", off, pend - off, line, col, "#screen")
                    if ident == "IUCAT0":
                        return Token("DIR_IUCAT0", off, pend - off, line, col, "#IUCAT0")
                    if ident == "IUCAT1":
                        return Token("DIR_IUCAT1", off, pend - off, line, col, "#IUCAT1")
                    if self.exp:
                        self.exp[-1][2] = tp
                    else:
                        self.pos, self.line, self.col = tp, tl, tc
                return Token("HASH", off, 1, line, col, "#")

            if c == "@":
                self.advance()
                s2, ns, _ = self._cur_buf()
                while True:
                    _, pn, nn = self._cur_buf()
                    if pn >= nn or not is_ident_cont(self.peek()):
                        break
                    self.advance()
                _, pe, _ = self._cur_buf()
                name = s2[ns:pe]
                if not name:
                    raise UcatError("UCAT_ERR_SYNTAX", line, col, "Expected label name after '@'")
                if name == "end":
                    return Token("AT_END", ns, len(name), line, col, name)
                return Token("AT_LABEL", ns, len(name), line, col, name)

            if c == '"':
                self.advance()
                s2, cs, _ = self._cur_buf()
                while True:
                    _, pn, nn = self._cur_buf()
                    if pn >= nn:
                        break
                    sc = self.advance()
                    if sc == "\\":
                        _, pn2, nn2 = self._cur_buf()
                        if pn2 < nn2:
                            self.advance()
                        continue
                    if sc == '"':
                        _, pe, _ = self._cur_buf()
                        return Token("STRING", cs, pe - 1 - cs, line, col, s2[cs:pe - 1])
                raise UcatError("UCAT_ERR_UNCLOSED_STRING", line, col, "Unclosed string literal")

            if is_digit(c) or (c == "." and off + 1 < n and is_digit(s[off + 1])):
                dots = 0
                while True:
                    _, pn, nn = self._cur_buf()
                    if pn >= nn:
                        break
                    nc = self.peek()
                    if is_digit(nc):
                        self.advance()
                    elif nc == ".":
                        dots += 1
                        if dots > 1:
                            raise UcatError("UCAT_ERR_SYNTAX", line, col, "Malformed number literal")
                        self.advance()
                    else:
                        break
                _, pe, ne = self._cur_buf()
                if s[pe - 1] == "." or (pe < ne and is_ident_cont(self.peek())):
                    raise UcatError("UCAT_ERR_SYNTAX", line, col, "Malformed number literal")
                raw_num = s[off:pe]
                return Token("NUM", off, pe - off, line, col, raw_num, num_val=f32(float(raw_num)))

            if is_alpha(c):
                while True:
                    _, pn, nn = self._cur_buf()
                    if pn >= nn or not is_ident_cont(self.peek()):
                        break
                    self.advance()
                _, pe, _ = self._cur_buf()
                word = s[off:pe]
                if word in KEYWORDS:
                    kt, ks = KEYWORDS[word]
                    return Token(kt, off, len(word), line, col, word, sub=ks)
                if word in self.aliases:
                    if len(self.exp) >= 4:
                        raise UcatError("UCAT_ERR_CAPACITY", line, col, "Cyclic #De alias expansion")
                    body = self.aliases[word]
                    self.exp.append([body, len(body), 0])
                    continue
                return Token("IDENT", off, len(word), line, col, word)

            raise UcatError("UCAT_ERR_SYNTAX", line, col, f"Unexpected character {c!r}")


# ---------------------------------------------------------------------------
# Compiler (Two-Pass Syntax Validation + Bytecode Gen)
# ---------------------------------------------------------------------------

@dataclass
class LabelInfo:
    name: str
    start_pc: int = UCAT_INVALID_PC
    end_pc: int = UCAT_INVALID_PC
    is_func: bool = False


@dataclass
class ArrayInfo:
    name: str
    base: int
    dim_x: int
    dim_y: int
    size: int


@dataclass
class UcatProgram:
    code: bytearray = field(default_factory=bytearray)
    strings: List[str] = field(default_factory=list)
    string_offsets: Dict[str, int] = field(default_factory=dict)
    string_bytes: bytearray = field(default_factory=bytearray)
    labels: List[LabelInfo] = field(default_factory=list)
    arrays: List[ArrayInfo] = field(default_factory=list)
    array_pool_used: int = 0
    isr_pc: List[int] = field(default_factory=lambda: [UCAT_INVALID_PC, UCAT_INVALID_PC])
    valid: bool = False


class Compiler:
    def __init__(self, src: str):
        self.src = src
        self.prog = UcatProgram()
        self.aliases: Dict[str, str] = {}
        self.lex = Lexer(src, self.aliases)
        self.cur: Token = Token("EOF", 0, 0, 1, 1)
        self.next_tok: Optional[Token] = None
        self.pass_num = 1
        self.emit = False
        self.active_func_id = -1
        self.active_isr = -1
        self.isr_label_id = [-1, -1]
        self.isr_ref_loc = [(1, 1), (1, 1)]
        self.active_skip_patch_pc = 0
        self.loop_depth = 0
        self.patches: List[Tuple[int, int]] = []

    def rewind(self, pos: int, line: int, col: int) -> None:
        self.lex.pos = pos
        self.lex.line = line
        self.lex.col = col
        self.next_tok = None

    def advance(self) -> Token:
        if self.next_tok is not None:
            self.cur = self.next_tok
            self.next_tok = None
        else:
            self.cur = self.lex.next_token()
        return self.cur

    def peek_next(self) -> Token:
        if self.next_tok is None:
            self.next_tok = self.lex.next_token()
        return self.next_tok

    def expect(self, ttype: str, err_code: str, msg: str) -> Token:
        if self.cur.type != ttype:
            raise UcatError(err_code, self.cur.line, self.cur.col, f"{msg} (got {self.cur.type})")
        tok = self.cur
        self.advance()
        return tok

    def emit_u8(self, b: int) -> None:
        if not self.emit:
            return
        if len(self.prog.code) >= UCAT_MAX_CODE_SIZE:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Bytecode buffer overflow")
        self.prog.code.append(b & 0xFF)

    def emit_u16(self, v: int) -> None:
        if not self.emit:
            return
        if len(self.prog.code) + 2 > UCAT_MAX_CODE_SIZE:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Bytecode buffer overflow")
        self.prog.code.extend(struct.pack("<H", v & 0xFFFF))

    def emit_push_num(self, val: float) -> None:
        if not self.emit:
            return
        v = f32(val)
        if v == 0.0:
            self.emit_u8(OP_PUSH_0)
        elif v == 1.0:
            self.emit_u8(OP_PUSH_1)
        elif -128.0 <= v <= 127.0 and float(int(v)) == v:
            self.emit_u8(OP_PUSH_I8)
            self.emit_u8(int(v) & 0xFF)
        else:
            self.emit_u8(OP_PUSH_F32)
            if len(self.prog.code) + 4 > UCAT_MAX_CODE_SIZE:
                raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Bytecode buffer overflow")
            self.prog.code.extend(struct.pack("<f", v))

    def add_string(self, s: str, unescape: bool) -> int:
        if unescape:
            out = []
            i = 0
            while i < len(s):
                if s[i] == "\\" and i + 1 < len(s):
                    i += 1
                    esc = {"n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"'}.get(s[i], s[i])
                    out.append(esc)
                else:
                    out.append(s[i])
                i += 1
            s = "".join(out)
        if not self.emit:
            return 0
        if s in self.prog.string_offsets:
            return self.prog.string_offsets[s]
        raw = s.encode("utf-8") + b"\x00"
        if len(self.prog.string_bytes) + len(raw) > UCAT_MAX_STRINGS_SIZE:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "String pool overflow")
        off = len(self.prog.string_bytes)
        self.prog.string_bytes.extend(raw)
        self.prog.string_offsets[s] = off
        return off

    def find_label(self, name: str) -> int:
        for i, l in enumerate(self.prog.labels):
            if l.name == name:
                return i
        return -1

    def find_array(self, name: str) -> int:
        for i, a in enumerate(self.prog.arrays):
            if a.name == name:
                return i
        return -1

    def is_loop_scope_open(self) -> bool:
        nxt = self.peek_next()
        scan = Lexer(self.src)
        scan.pos = nxt.offset + nxt.length
        scan.line = nxt.line
        scan.col = nxt.col + nxt.length
        depth = 2
        stmt_toks = {
            "EQ_ASSIGN", "DIR_SCREEN", "DIR_ARY", "DIR_DE", "KW_CRA", "KW_CR",
            "KW_DSP", "KW_UH", "KW_UV", "KW_CF", "KW_CL", "KW_BG", "KW_RC", "KW_SP", "KW_BL",
            "KW_U", "KW_UCW", "KW_UWC",
            "KW_J", "KW_O", "KW_IF", "AT_LABEL"
        }
        while depth > 0:
            try:
                t = scan.next_token()
            except UcatError:
                return True
            if t.type == "EOF":
                return True
            if t.type == "LPAREN":
                depth += 1
            elif t.type == "RPAREN":
                depth -= 1
                if depth == 1:
                    after = scan.next_token()
                    if after.type == "RPAREN" and after.offset == t.offset + 1:
                        after2 = scan.next_token()
                        if after2.type in (
                            "KW_W", "KW_A", "KW_M", "KW_R", "KW_MO",
                            "KW_E", "KW_NE", "KW_ST", "KW_BT", "KW_AN", "KW_OR"
                        ):
                            return False
                        return True
                    return False
            elif t.type in stmt_toks:
                return True
        return False

    def is_cond_block_paren(self) -> bool:
        scan = self.lex.clone()
        try:
            t = scan.next_token()
        except UcatError:
            return False
        if t.type in (
            "RPAREN", "DIR_SCREEN", "DIR_ARY", "DIR_DE", "KW_CRA", "KW_CR", "KW_DSP",
            "KW_UH", "KW_UV", "KW_CF", "KW_CL", "KW_BG", "KW_RC", "KW_SP", "KW_BL",
            "KW_U", "KW_UCW", "KW_UWC", "KW_J", "KW_O", "KW_IF",
            "AT_LABEL", "AT_END"
        ):
            return True
        pdepth = 1
        stmt_toks = {
            "EQ_ASSIGN", "KW_J", "DIR_SCREEN", "DIR_ARY", "DIR_DE", "KW_CRA", "KW_CR",
            "KW_DSP", "KW_UH", "KW_UV", "KW_CF", "KW_CL", "KW_BG", "KW_RC", "KW_SP", "KW_BL",
            "KW_U", "KW_UCW", "KW_UWC", "KW_O", "KW_IF", "AT_LABEL"
        }
        while pdepth > 0:
            if t.type == "EOF":
                return False
            if t.type == "LPAREN":
                pdepth += 1
            elif t.type == "RPAREN":
                pdepth -= 1
                if pdepth == 0:
                    break
            elif t.type in stmt_toks:
                return True
            try:
                t = scan.next_token()
            except UcatError:
                return False
        return False

    def parse_paren_ident(self) -> Tuple[str, int, int]:
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '('")
        sp, sl, sc = self.cur.offset + self.cur.length, self.cur.line, self.cur.col + self.cur.length
        self.rewind(sp, sl, sc)
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        nl, nc = self.lex.line, self.lex.col
        ns = self.lex.pos
        while self.lex.pos < self.lex.n and is_ident_cont(self.lex.peek()):
            self.lex.advance()
        name = self.src[ns:self.lex.pos]
        if not name:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, "Expected identifier inside '()'")
        if len(name) >= UCAT_MAX_NAME_LEN:
            raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Identifier exceeds maximum length")
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        if self.lex.pos >= self.lex.n:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", sl, sc, "Unclosed '('")
        if self.lex.peek() != ")":
            raise UcatError("UCAT_ERR_SYNTAX", self.lex.line, self.lex.col, "Expected ')' after identifier")
        self.lex.advance()
        self.advance()
        return name, nl, nc

    def parse_iuc_key(self) -> int:
        self.expect("KW_IUC", "UCAT_ERR_SYNTAX", "Expected 'IUC'")
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after IUC")
        sp, sl, sc = self.cur.offset + self.cur.length, self.cur.line, self.cur.col + self.cur.length
        self.rewind(sp, sl, sc)
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        kl, kc = self.lex.line, self.lex.col
        ks = self.lex.pos
        while self.lex.pos < self.lex.n and is_ident_cont(self.lex.peek()):
            self.lex.advance()
        kname = self.src[ks:self.lex.pos]
        if not kname:
            raise UcatError("UCAT_ERR_SYNTAX", kl, kc, "Expected key inside IUC()")
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        if self.lex.pos >= self.lex.n:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", sl, sc, "Unclosed '(' in IUC")
        if self.lex.peek() != ")":
            raise UcatError("UCAT_ERR_SYNTAX", self.lex.line, self.lex.col, "Expected ')' in IUC")
        self.lex.advance()
        self.advance()

        low = kname.lower()
        if low in KEYS:
            return KEYS[low]
        if len(kname) == 1 and (is_alpha(kname) or is_digit(kname)):
            return ord(kname.upper())
        if kname.isdigit() and int(kname) <= 255:
            return int(kname)
        raise UcatError("UCAT_ERR_SYNTAX", kl, kc, f"Unknown key {kname!r} in IUC()")

    def parse_v_literal(self) -> float:
        self.expect("KW_V", "UCAT_ERR_SYNTAX", "Expected 'V'")
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after V")
        sign = 1.0
        if self.cur.type == "MINUS":
            sign = -1.0
            self.advance()
        if self.cur.type != "NUM":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected numeric literal inside V()")
        val = f32(sign * self.cur.num_val)
        self.advance()
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in V()")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after value in V()")
        return val

    def parse_primary(self, depth: int) -> None:
        if depth >= UCAT_MAX_NESTING:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Expression nesting depth exceeded")
        t = self.cur.type
        if t == "KW_V":
            self.emit_push_num(self.parse_v_literal())
        elif t == "NUM":
            v = self.cur.num_val
            self.advance()
            self.emit_push_num(v)
        elif t == "REG":
            r = self.cur.sub
            self.advance()
            self.emit_u8(OP_LOAD_N + r)
        elif t == "IDENT":
            nl, nc, name = self.cur.line, self.cur.col, self.cur.text
            self.advance()
            if self.cur.type != "LBRACK":
                raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Unknown identifier {name!r}")
            aid = self.find_array(name)
            if aid < 0:
                raise UcatError("UCAT_ERR_UNDEFINED_ARRAY", nl, nc, f"Undeclared array {name!r}")
            lb = self.cur
            self.advance()
            self.parse_expr(False, depth + 1)
            is_2d = False
            if self.cur.type == "COMMA":
                is_2d = True
                self.advance()
                self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lb.line, lb.col, "Unclosed '['")
            self.expect("RBRACK", "UCAT_ERR_SYNTAX", "Expected ']'")
            self.emit_u8(OP_ARY_LOAD2D if is_2d else OP_ARY_LOAD)
            self.emit_u8(aid)
        elif t == "KW_IUC":
            key = self.parse_iuc_key()
            self.emit_u8(OP_KEY)
            self.emit_u8(key)
        elif t in ("KW_SI", "KW_CO", "KW_TA", "KW_SQ", "KW_FL", "KW_AB", "KW_R"):
            self.advance()
            if self.cur.type == "LPAREN":
                lp = self.cur
                self.advance()
                self.parse_expr(False, depth + 1)
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in math call")
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            else:
                self.parse_primary(depth + 1)
            op = {
                "KW_SI": OP_SIN, "KW_CO": OP_COS, "KW_TA": OP_TAN,
                "KW_SQ": OP_SQRT, "KW_R": OP_SQRT, "KW_FL": OP_FLOOR, "KW_AB": OP_ABS,
            }[t]
            self.emit_u8(op)
        elif t == "MINUS":
            self.advance()
            self.parse_primary(depth + 1)
            self.emit_u8(OP_NEG)
        elif t == "LPAREN":
            lp = self.cur
            self.advance()
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
            self.expect("RPAREN", "UCAT_ERR_UNCLOSED_PAREN", "Expected matching ')'")
        else:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected operand in expression")

    def parse_mul_tail(self, depth: int) -> None:
        while self.cur.type in ("KW_M", "KW_R", "KW_MO"):
            op = {"KW_M": OP_MUL, "KW_R": OP_DIV, "KW_MO": OP_MOD}[self.cur.type]
            self.advance()
            self.parse_primary(depth)
            self.emit_u8(op)

    def parse_add_tail(self, depth: int) -> None:
        while self.cur.type in ("KW_W", "KW_A"):
            op = OP_ADD if self.cur.type == "KW_W" else OP_SUB
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.emit_u8(op)

    def parse_cmp_tail(self, stmt_top: bool, depth: int) -> None:
        had_cmp = False
        while self.cur.type in ("KW_E", "KW_NE", "KW_ST", "KW_BT"):
            if stmt_top and self.cur.type == "KW_E":
                nxt = self.peek_next()
                if nxt.type == "KW_J":
                    break
                if nxt.type == "LPAREN" and (had_cmp or self.is_cond_block_paren()):
                    break
            op = {"KW_E": OP_EQ, "KW_NE": OP_NEQ, "KW_ST": OP_LT, "KW_BT": OP_GT}[self.cur.type]
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.parse_add_tail(depth)
            self.emit_u8(op)
            had_cmp = True

    def parse_and_tail(self, stmt_top: bool, depth: int) -> None:
        while self.cur.type == "KW_AN":
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.parse_add_tail(depth)
            self.parse_cmp_tail(stmt_top, depth)
            self.emit_u8(OP_AND)

    def parse_or_tail(self, stmt_top: bool, depth: int) -> None:
        while self.cur.type == "KW_OR":
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.parse_add_tail(depth)
            self.parse_cmp_tail(stmt_top, depth)
            self.parse_and_tail(stmt_top, depth)
            self.emit_u8(OP_OR)

    def parse_expr(self, stmt_top: bool, depth: int) -> None:
        self.parse_primary(depth)
        self.parse_mul_tail(depth)
        self.parse_add_tail(depth)
        self.parse_cmp_tail(stmt_top, depth)
        self.parse_and_tail(stmt_top, depth)
        self.parse_or_tail(stmt_top, depth)

    def parse_jump_target(self, is_uwc: bool) -> None:
        self.expect("KW_J", "UCAT_ERR_SYNTAX", "Expected 'J'")
        name, nl, nc = self.parse_paren_ident()
        if not self.emit:
            return
        lid = self.find_label(name)
        if lid < 0:
            raise UcatError("UCAT_ERR_UNDEFINED_LABEL", nl, nc, f"Undefined label @{name} in J()")
        lbl = self.prog.labels[lid]
        if is_uwc:
            op = OP_UWC_CALL if lbl.is_func else OP_UWC_JMP
        else:
            op = OP_CALL if lbl.is_func else OP_JMP
        self.emit_u8(op)
        patch_pc = len(self.prog.code)
        if lbl.start_pc != UCAT_INVALID_PC:
            self.emit_u16(lbl.start_pc)
        else:
            self.emit_u16(0)
            self.patches.append((patch_pc, lid))

    def parse_screen(self) -> None:
        self.advance()  # #screen
        self.expect("KW_E", "UCAT_ERR_SYNTAX", "Expected 'E' after #screen")
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after #screen E")
        lp = self.cur
        self.rewind(lp.offset + lp.length, lp.line, lp.col + lp.length)
        while self.lex.pos < self.lex.n and self.lex.peek() in (" ", "\t"):
            self.lex.advance()

        if self.lex.pos < self.lex.n and self.lex.peek() == '"':
            ql, qc = self.lex.line, self.lex.col
            self.lex.advance()
            ss = self.lex.pos
            closed = False
            while self.lex.pos < self.lex.n:
                sc = self.lex.advance()
                if sc == "\\" and self.lex.pos < self.lex.n:
                    self.lex.advance()
                    continue
                if sc == '"':
                    closed = True
                    break
            if not closed:
                raise UcatError("UCAT_ERR_UNCLOSED_STRING", ql, qc, "Unclosed string in #screen E()")
            raw = self.src[ss:self.lex.pos - 1]
            while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
                self.lex.advance()
            if self.lex.pos >= self.lex.n or self.lex.peek() != ")":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Expected ')' in #screen E()")
            self.lex.advance()
            soff = self.add_string(raw, True)
            self.emit_u8(OP_PRINT_STR)
            self.emit_u16(soff)
            self.advance()
            return

        rs = self.lex.pos
        pdepth = 1
        while self.lex.pos < self.lex.n and pdepth > 0:
            sc = self.lex.advance()
            if sc == "(":
                pdepth += 1
            elif sc == ")":
                pdepth -= 1
        if pdepth != 0:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #screen E()")
        raw = self.src[rs:self.lex.pos - 1].rstrip()
        if raw in ("N", "X", "Y", "Z"):
            self.emit_u8(OP_PRINT_VAR)
            self.emit_u8({"N": REG_N, "X": REG_X, "Y": REG_Y, "Z": REG_Z}[raw])
            self.advance()
            return
        if raw.endswith("]") and "[" in raw:
            aname = raw[:raw.index("[")]
            if self.find_array(aname) >= 0:
                saved = self.lex.clone()
                self.rewind(rs, lp.line, lp.col)
                self.lex.n = rs + len(raw)
                self.advance()
                self.parse_primary(0)
                if self.cur.type != "EOF":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad array expression in #screen E()")
                self.lex = saved
                self.next_tok = None
                self.emit_u8(OP_PRINT_VAL)
                self.advance()
                return
        if raw in self.aliases:
            saved = self.lex.clone()
            self.lex = Lexer(self.aliases[raw], self.aliases)
            self.next_tok = None
            self.advance()
            self.parse_expr(False, 0)
            if self.cur.type != "EOF":
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad alias in #screen E()")
            self.lex = saved
            self.next_tok = None
            self.emit_u8(OP_PRINT_VAL)
            self.advance()
            return
        soff = self.add_string(raw, False)
        self.emit_u8(OP_PRINT_STR)
        self.emit_u16(soff)
        self.advance()

    def parse_draw_cmd(self, cmd: str) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after graphics command")
        seen_x = seen_y = False
        first_axis = -1
        while self.cur.type != "RPAREN":
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in graphics command")
            if self.cur.type != "REG" or self.cur.sub not in (REG_X, REG_Y):
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected 'X=' or 'Y='")
            axis = self.cur.sub
            if (axis == REG_X and seen_x) or (axis == REG_Y and seen_y):
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Duplicate coordinate")
            if first_axis < 0:
                first_axis = axis
            if axis == REG_X:
                seen_x = True
            else:
                seen_y = True
            self.advance()
            self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '='")
            is_empty = self.cur.type in ("RPAREN", "COMMA") or (
                self.cur.type == "REG" and self.cur.sub in (REG_X, REG_Y) and self.peek_next().type == "EQ_ASSIGN"
            )
            if is_empty:
                self.emit_u8(OP_LOAD_X if axis == REG_X else OP_LOAD_Y)
            else:
                self.parse_expr(False, 0)
            if self.cur.type == "COMMA":
                self.advance()
        self.advance()
        if cmd == "KW_DSP" and not (seen_x and seen_y):
            raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "DSP requires X= and Y=")
        if cmd == "KW_UH":
            if not seen_x:
                raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "UH requires X=")
            if not seen_y:
                self.emit_u8(OP_LOAD_Y)
        if seen_x and seen_y and first_axis == REG_Y:
            raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "Specify X= before Y=")
        if cmd == "KW_UV" and not (seen_x and seen_y):
            raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "UV requires X= Y=")
        self.emit_u8({"KW_DSP": OP_DSP, "KW_UH": OP_UH, "KW_UV": OP_UV}[cmd])

    def parse_ary_dim(self) -> int:
        if self.cur.type == "KW_V":
            val = self.parse_v_literal()
        else:
            sign = -1.0 if self.cur.type == "MINUS" else 1.0
            if sign < 0:
                self.advance()
            if self.cur.type != "NUM":
                raise UcatError("UCAT_ERR_BAD_ARRAY_DIM", self.cur.line, self.cur.col, "Expected array size constant")
            val = sign * self.cur.num_val
            self.advance()
        if val < 1 or val > UCAT_MAX_ARRAY_POOL or float(int(val)) != val:
            raise UcatError("UCAT_ERR_BAD_ARRAY_DIM", self.cur.line, self.cur.col, "Array dimension must be integer >= 1")
        return int(val)

    def parse_ary_decl(self) -> None:
        self.advance()  # #ARY
        name, nl, nc = self.parse_paren_ident()
        if self.cur.type != "REG" or self.cur.sub != REG_X:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected 'X=' after #ARY(name)")
        self.advance()
        self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '='")
        dx = self.parse_ary_dim()
        if self.cur.type == "COMMA":
            self.advance()
        if self.cur.type != "REG" or self.cur.sub != REG_Y:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected 'Y='")
        self.advance()
        self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '='")
        dy = self.parse_ary_dim()
        if self.pass_num == 1:
            if self.find_array(name) >= 0:
                raise UcatError("UCAT_ERR_DUPLICATE_ARRAY", nl, nc, f"Duplicate #ARY({name})")
            if len(self.prog.arrays) >= UCAT_MAX_ARRAYS or dx * dy > UCAT_MAX_ARRAY_POOL - self.prog.array_pool_used:
                raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Array capacity exceeded")
            self.prog.arrays.append(ArrayInfo(name, self.prog.array_pool_used, dx, dy, dx * dy))
            self.prog.array_pool_used += dx * dy

    def parse_cond_suffix(self, depth: int) -> None:
        self.advance()  # E
        if self.cur.type == "KW_J":
            self.emit_u8(OP_JZ)
            jz_patch = len(self.prog.code)
            self.emit_u16(0)
            self.parse_jump_target(False)
            if self.emit:
                struct.pack_into("<H", self.prog.code, jz_patch, len(self.prog.code))
            return
        if self.cur.type == "LPAREN":
            lp = self.cur
            self.advance()
            self.emit_u8(OP_JZ)
            jz_patch = len(self.prog.code)
            self.emit_u16(0)
            while self.cur.type != "RPAREN":
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in E() block")
                self.parse_statement(depth + 1)
            self.advance()
            if self.emit:
                struct.pack_into("<H", self.prog.code, jz_patch, len(self.prog.code))
            return
        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' or 'J()' after 'E'")

    def parse_de_decl(self) -> None:
        self.advance()  # #De
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after #De")
        lp = self.cur
        self.rewind(lp.offset + lp.length, lp.line, lp.col + lp.length)
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        nl, nc = self.lex.line, self.lex.col
        ns = self.lex.pos
        while self.lex.pos < self.lex.n and is_ident_cont(self.lex.peek()):
            self.lex.advance()
        name = self.src[ns:self.lex.pos]
        if not name or not is_alpha(name[0]):
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, "Expected alias identifier in #De()")
        if len(name) >= UCAT_MAX_NAME_LEN:
            raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Alias name too long")
        if name in KEYWORDS:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Cannot redefine reserved keyword {name!r}")
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        if self.lex.pos >= self.lex.n or self.lex.peek() != ",":
            raise UcatError("UCAT_ERR_SYNTAX", self.lex.line, self.lex.col, "Expected ',' in #De(name, body)")
        self.lex.advance()
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        bs = self.lex.pos
        pdepth = 1
        while self.lex.pos < self.lex.n and pdepth > 0:
            sc = self.lex.advance()
            if sc == "(":
                pdepth += 1
            elif sc == ")":
                pdepth -= 1
        if pdepth != 0:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #De()")
        body = self.src[bs:self.lex.pos - 1].rstrip()
        if not body:
            raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "Empty #De alias body")
        if len(body) >= UCAT_MAX_ALIAS_LEN:
            raise UcatError("UCAT_ERR_CAPACITY", lp.line, lp.col, "Alias body exceeds max length")
        if name in self.aliases:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Duplicate #De alias {name!r}")
        if len(self.aliases) >= UCAT_MAX_ALIASES:
            raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Too many #De aliases")
        self.aliases[name] = body
        self.advance()

    def _parse_ppu_args(self, op: int, arg_count: int, depth: int) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after graphics command")
        for i in range(arg_count):
            self.parse_expr(False, depth + 1)
            if i + 1 < arg_count:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in graphics call")
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' between arguments")
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in graphics call")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after arguments")
        self.emit_u8(op)

    def _parse_ppu_ary_arg(self) -> int:
        if self.cur.type != "IDENT":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected array identifier in Rc()")
        if self.emit:
            aid = self.find_array(self.cur.text)
            if aid < 0:
                raise UcatError("UCAT_ERR_UNDEFINED_ARRAY", self.cur.line, self.cur.col, f"Undeclared array {self.cur.text!r} in Rc()")
        else:
            aid = 0
        self.advance()
        return aid

    def _parse_ppu_rc(self, depth: int) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after Rc")
        map_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after map array in Rc()")
        zb_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after zb array in Rc()")
        for i in range(4):
            self.parse_expr(False, depth + 1)
            if i < 3:
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' between Rc() coordinates")
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in Rc()")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after Rc()")
        self.emit_u8(OP_RAYCAST)
        self.emit_u8(map_id)
        self.emit_u8(zb_id)

    def parse_statement(self, depth: int) -> None:
        if depth >= UCAT_MAX_NESTING:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Nesting depth exceeded")
        t = self.cur.type

        if t == "DIR_ARY":
            self.parse_ary_decl()
        elif t == "DIR_DE":
            self.parse_de_decl()
        elif t == "DIR_SCREEN":
            self.parse_screen()
        elif t in ("DIR_IUCAT0", "DIR_IUCAT1"):
            irq = 0 if t == "DIR_IUCAT0" else 1
            if self.loop_depth > 0 or self.active_func_id >= 0 or self.active_isr >= 0:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "#IUCAT must be at top level")
            self.advance()
            if self.cur.type == "KW_J":
                self.advance()
                name, nl, nc = self.parse_paren_ident()
                if self.emit:
                    lid = self.find_label(name)
                    if lid < 0:
                        raise UcatError("UCAT_ERR_UNDEFINED_LABEL", nl, nc, f"Undefined @{name} in #IUCAT")
                    self.isr_label_id[irq] = lid
                    self.isr_ref_loc[irq] = (nl, nc)
                return
            if self.emit:
                self.emit_u8(OP_JMP)
                self.active_skip_patch_pc = len(self.prog.code)
                self.emit_u16(0)
                self.prog.isr_pc[irq] = len(self.prog.code)
            self.active_isr = irq
        elif t == "AT_LABEL":
            name, nl, nc = self.cur.text, self.cur.line, self.cur.col
            if self.pass_num == 1:
                if self.find_label(name) >= 0:
                    raise UcatError("UCAT_ERR_DUPLICATE_LABEL", nl, nc, f"Duplicate @{name}")
                if len(self.prog.labels) >= UCAT_MAX_LABELS:
                    raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Too many labels")
                lid = len(self.prog.labels)
                self.prog.labels.append(LabelInfo(name))
                if self.loop_depth == 0 and self.active_isr < 0 and self.active_func_id < 0:
                    self.active_func_id = lid
            else:
                lid = self.find_label(name)
                lbl = self.prog.labels[lid]
                if lbl.is_func:
                    if self.active_func_id >= 0 or self.active_isr >= 0:
                        raise UcatError("UCAT_ERR_UNCLOSED_BLOCK", nl, nc, "Previous block missing @end")
                    self.emit_u8(OP_JMP)
                    self.active_skip_patch_pc = len(self.prog.code)
                    self.emit_u16(0)
                    self.active_func_id = lid
                lbl.start_pc = len(self.prog.code)
            self.advance()
        elif t == "AT_END":
            if self.loop_depth > 0:
                raise UcatError("UCAT_ERR_UNEXPECTED_END", self.cur.line, self.cur.col, "Unexpected @end inside (( ))")
            if self.active_isr >= 0:
                self.emit_u8(OP_RET)
                if self.emit:
                    struct.pack_into("<H", self.prog.code, self.active_skip_patch_pc, len(self.prog.code))
                self.active_isr = -1
            elif self.active_func_id >= 0:
                if self.pass_num == 1:
                    self.prog.labels[self.active_func_id].is_func = True
                else:
                    self.emit_u8(OP_RET)
                    self.prog.labels[self.active_func_id].end_pc = len(self.prog.code)
                    struct.pack_into("<H", self.prog.code, self.active_skip_patch_pc, len(self.prog.code))
                self.active_func_id = -1
            else:
                raise UcatError("UCAT_ERR_UNEXPECTED_END", self.cur.line, self.cur.col, "@end without @block")
            self.advance()
        elif t == "KW_CRA":
            self.advance()
            self.emit_u8(OP_CRA)
        elif t == "KW_CR":
            self.advance()
            name, nl, nc = self.parse_paren_ident()
            if self.emit:
                lid = self.find_label(name)
                if lid < 0 and name.startswith("J_") and len(name) > 2:
                    lid = self.find_label(name[2:])
                if lid < 0:
                    raise UcatError("UCAT_ERR_UNDEFINED_LABEL", nl, nc, f"Undefined block {name!r} in CR()")
                self.emit_u8(OP_CR_BLOCK)
                self.emit_u8(lid)
        elif t in ("KW_DSP", "KW_UH", "KW_UV"):
            self.parse_draw_cmd(t)
        elif t == "KW_CF":
            self._parse_ppu_args(OP_CLR_COLOR, 1, depth)
        elif t == "KW_CL":
            self._parse_ppu_args(OP_SET_COLOR, 1, depth)
        elif t == "KW_BG":
            self._parse_ppu_args(OP_BG, 3, depth)
        elif t == "KW_RC":
            self._parse_ppu_rc(depth)
        elif t == "KW_SP":
            self._parse_ppu_args(OP_SPRITE3D, 4, depth)
        elif t == "KW_BL":
            self._parse_ppu_args(OP_BLIT2D, 4, depth)
        elif t == "KW_U":
            self.advance()
            self.emit_u8(OP_DISPLAY_UNTIL)
        elif t == "KW_UCW":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after UCW")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in UCW")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' in UCW")
            self.emit_u8(OP_UCW)
        elif t == "KW_UWC":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after UWC")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in UWC")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' in UWC")
            self.expect("KW_E", "UCAT_ERR_SYNTAX", "Expected 'E' after UWC(ms)")
            self.parse_jump_target(True)
        elif t == "KW_J":
            self.parse_jump_target(False)
        elif t == "KW_O":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after O")
            self.expect("HASH", "UCAT_ERR_SYNTAX", "Expected '#' command in O()")
            if self.cur.type != "IDENT":
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected command name after '#'")
            cmd = self.cur.text
            sys_id = SYSCALLS.get(cmd.lower(), 0)
            soff = self.add_string(cmd, False)
            self.advance()
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in O(#cmd)")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_SYSCALL)
            self.emit_u8(sys_id)
            self.emit_u16(soff)
        elif t == "REG":
            if self.peek_next().type == "EQ_ASSIGN":
                reg = self.cur.sub
                self.advance()
                self.advance()
                self.parse_expr(False, depth + 1)
                self.emit_u8(OP_STORE_N + reg)
            else:
                self.parse_expr(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
        elif t == "IDENT":
            nl, nc, name = self.cur.line, self.cur.col, self.cur.text
            if self.peek_next().type != "LBRACK":
                raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Unknown statement or identifier {name!r}")
            aid = self.find_array(name)
            if aid < 0:
                raise UcatError("UCAT_ERR_UNDEFINED_ARRAY", nl, nc, f"Undeclared array {name!r}")
            self.advance()
            lb = self.cur
            self.advance()
            self.parse_expr(False, depth + 1)
            is_2d = False
            if self.cur.type == "COMMA":
                is_2d = True
                self.advance()
                self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lb.line, lb.col, "Unclosed '['")
            self.expect("RBRACK", "UCAT_ERR_SYNTAX", "Expected ']'")
            if self.cur.type == "EQ_ASSIGN":
                self.advance()
                self.parse_expr(False, depth + 1)
                self.emit_u8(OP_ARY_STORE2D if is_2d else OP_ARY_STORE)
                self.emit_u8(aid)
            else:
                self.emit_u8(OP_ARY_LOAD2D if is_2d else OP_ARY_LOAD)
                self.emit_u8(aid)
                self.parse_mul_tail(depth + 1)
                self.parse_add_tail(depth + 1)
                self.parse_cmp_tail(True, depth + 1)
                self.parse_and_tail(True, depth + 1)
                self.parse_or_tail(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
        elif t == "LPAREN":
            nxt = self.peek_next()
            if nxt.type == "LPAREN" and nxt.offset == self.cur.offset + 1 and self.is_loop_scope_open():
                lp = self.cur
                if self.active_isr >= 0:
                    raise UcatError("UCAT_ERR_UNCLOSED_BLOCK", lp.line, lp.col, "#IUCAT missing @end before '(('")
                self.active_func_id = -1
                self.advance()
                self.advance()
                loop_start = len(self.prog.code)
                self.loop_depth += 1
                while True:
                    if self.cur.type == "EOF":
                        raise UcatError("UCAT_ERR_UNCLOSED_LOOP", lp.line, lp.col, "Unclosed '((' loop scope")
                    if self.cur.type == "RPAREN":
                        r2 = self.peek_next()
                        if r2.type == "RPAREN" and r2.offset == self.cur.offset + 1:
                            self.advance()
                            self.advance()
                            break
                        raise UcatError("UCAT_ERR_UNMATCHED_PAREN", self.cur.line, self.cur.col, "Unexpected ')' inside '(('")
                    self.parse_statement(depth + 1)
                self.loop_depth -= 1
                self.emit_u8(OP_JMP)
                self.emit_u16(loop_start)
            else:
                self.parse_expr(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
        elif t == "RPAREN":
            nxt = self.peek_next()
            if nxt.type == "RPAREN" and nxt.offset == self.cur.offset + 1:
                raise UcatError("UCAT_ERR_UNMATCHED_LOOP", self.cur.line, self.cur.col, "Unmatched '))' without '(('")
            raise UcatError("UCAT_ERR_UNMATCHED_PAREN", self.cur.line, self.cur.col, "Unmatched ')'")
        elif t == "RBRACK":
            raise UcatError("UCAT_ERR_UNMATCHED_PAREN", self.cur.line, self.cur.col, "Unmatched ']'")
        elif t in ("KW_V", "KW_IUC", "KW_SI", "KW_CO", "KW_TA", "KW_SQ", "KW_FL", "KW_AB", "KW_R", "MINUS", "NUM"):
            self.parse_expr(True, depth + 1)
            if self.cur.type in ("KW_E", "KW_IF"):
                self.parse_cond_suffix(depth)
        else:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Unexpected token {t}")

    def compile(self) -> UcatProgram:
        # Pass 1: validate + collect labels/arrays
        self.pass_num, self.emit = 1, False
        self.aliases.clear()
        self.lex = Lexer(self.src, self.aliases)
        self.next_tok = None
        self.advance()
        while self.cur.type != "EOF":
            self.parse_statement(0)
        if self.active_isr >= 0:
            raise UcatError("UCAT_ERR_UNCLOSED_BLOCK", self.lex.line, self.lex.col, "#IUCAT missing @end")
        if self.loop_depth > 0:
            raise UcatError("UCAT_ERR_UNCLOSED_LOOP", self.lex.line, self.lex.col, "Unclosed '((' loop")

        # Pass 2: bytecode emission + patch jumps
        self.pass_num, self.emit = 2, True
        self.active_func_id = -1
        self.active_isr = -1
        self.loop_depth = 0
        self.patches.clear()
        self.aliases.clear()
        self.lex = Lexer(self.src, self.aliases)
        self.next_tok = None
        self.advance()
        while self.cur.type != "EOF":
            self.parse_statement(0)
        if self.active_isr >= 0 or self.active_func_id >= 0:
            raise UcatError("UCAT_ERR_UNCLOSED_BLOCK", self.lex.line, self.lex.col, "Unclosed block missing @end")

        for patch_pc, lid in self.patches:
            if self.prog.labels[lid].start_pc == UCAT_INVALID_PC:
                raise UcatError("UCAT_ERR_UNDEFINED_LABEL", 1, 1, "Unresolved jump target")
            struct.pack_into("<H", self.prog.code, patch_pc, self.prog.labels[lid].start_pc)

        for irq in (0, 1):
            if self.isr_label_id[irq] >= 0:
                lid = self.isr_label_id[irq]
                pc_val = self.prog.labels[lid].start_pc
                if pc_val == UCAT_INVALID_PC:
                    raise UcatError("UCAT_ERR_UNDEFINED_LABEL", *self.isr_ref_loc[irq], "Unresolved #IUCAT label")
                self.prog.isr_pc[irq] = pc_val

        self.emit_u8(OP_HALT)
        self.prog.valid = True
        return self.prog


def compile_ucat(src: str) -> UcatProgram:
    return Compiler(src).compile()


def disassemble_ucat(prog: UcatProgram) -> str:
    lines: List[str] = []
    label_by_pc: Dict[int, List[str]] = {}
    for l in prog.labels:
        label_by_pc.setdefault(l.start_pc, []).append(l.name)
    code = prog.code
    pc = 0
    while pc < len(code):
        if pc in label_by_pc:
            for lname in label_by_pc[pc]:
                lines.append(f"@{lname}:")
        op = code[pc]
        name = OP_NAMES.get(op, f"OP_0x{op:02X}")
        arg = ""
        npc = pc + 1
        if op == OP_PUSH_I8 and npc < len(code):
            val = struct.unpack("<b", bytes([code[npc]]))[0]
            arg = f" {val}"
            npc += 1
        elif op == OP_PUSH_F32 and npc + 4 <= len(code):
            val = struct.unpack("<f", code[npc:npc + 4])[0]
            arg = f" {val:g}"
            npc += 4
        elif op in (OP_ARY_LOAD, OP_ARY_STORE, OP_ARY_LOAD2D, OP_ARY_STORE2D, OP_CR_BLOCK, OP_KEY, OP_PRINT_VAR):
            b = code[npc] if npc < len(code) else 0
            if op == OP_PRINT_VAR:
                arg = " " + ["N", "X", "Y", "Z"][b & 3]
            elif op in (OP_ARY_LOAD, OP_ARY_STORE, OP_ARY_LOAD2D, OP_ARY_STORE2D) and b < len(prog.arrays):
                arg = f" {prog.arrays[b].name} (#{b})"
            elif op == OP_CR_BLOCK and b < len(prog.labels):
                arg = f" @{prog.labels[b].name}"
            else:
                arg = f" {b}"
            npc += 1
        elif op == OP_RAYCAST and npc + 2 <= len(code):
            mid, zid = code[npc], code[npc + 1]
            mname = prog.arrays[mid].name if mid < len(prog.arrays) else f"#{mid}"
            zname = prog.arrays[zid].name if zid < len(prog.arrays) else f"#{zid}"
            arg = f" {mname}, {zname}"
            npc += 2
        elif op in (OP_JMP, OP_JZ, OP_CALL, OP_UWC_JMP, OP_UWC_CALL, OP_PRINT_STR):
            u16 = struct.unpack("<H", code[npc:npc + 2])[0]
            if op == OP_PRINT_STR:
                end = prog.string_bytes.find(b"\x00", u16)
                s = prog.string_bytes[u16:end].decode("utf-8", errors="replace")
                arg = f" {s!r}"
            else:
                arg = f" 0x{u16:04X}"
            npc += 2
        elif op == OP_SYSCALL:
            sid = code[npc]
            u16 = struct.unpack("<H", code[npc + 1:npc + 3])[0]
            end = prog.string_bytes.find(b"\x00", u16)
            s = prog.string_bytes[u16:end].decode("utf-8", errors="replace")
            arg = f" id={sid} #{s}"
            npc += 3
        lines.append(f"  {pc:04X}: {name:<17}{arg}")
        pc = npc
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Virtual Machine
# ---------------------------------------------------------------------------

class UcatVM:
    def __init__(self, prog: UcatProgram, hd_mode: bool = False):
        self.prog = prog
        self.regs: List[float] = [0.0, 0.0, 0.0, 0.0]
        self.stack: List[float] = []
        self.call_stack: List[Tuple[int, int]] = []  # (pc, irq_id_plus_1)
        self.pc = 0
        self.last_x = 0
        self.last_y = 0
        self.fb = bytearray((UCAT_DISP_W * UCAT_DISP_H + 7) // 8)
        self.display_fb = bytearray(len(self.fb))
        self.color_mode = False
        self.hd_mode = bool(hd_mode)
        self.draw_color = 4
        self.cfb = None
        self.display_cfb = None
        self._pack = None
        self._hd = None
        self._np = None
        self._hd_zbuf = None
        self.cam_zb_ary = 0
        self.cam_px = 0.0
        self.cam_py = 0.0
        self.cam_pa = 0.0
        self.ary_pool: List[float] = [0.0] * UCAT_MAX_ARRAY_POOL
        self.timers: List[Dict] = [{"active": False, "fire_ms": 0, "target_pc": 0, "is_call": False} for _ in range(UCAT_MAX_TIMERS)]
        self.irq_req = [False, False]
        self.irq_active = 0
        self.halted = not prog.valid
        self.last_err = "OK" if prog.valid else "INVALID_PROGRAM"
        self.keys = [False] * 256
        self.latched_keys = [False] * 256
        self.now_ms_fn = lambda: int(time.monotonic() * 1000)
        self.sleep_ms_fn = None
        self.logs: List[str] = []
        self.syscalls: List[str] = []
        self.frames = 0
        self.wait_remaining_ms = 0

    def trigger_irq(self, irq: int) -> None:
        if irq in (0, 1):
            self.irq_req[irq] = True

    def get_pixel(self, x: int, y: int, front: bool = True) -> int:
        if 0 <= x < UCAT_DISP_W and 0 <= y < UCAT_DISP_H:
            buf = self.display_fb if front else self.fb
            idx = y * UCAT_DISP_W + x
            return (buf[idx >> 3] >> (idx & 7)) & 1
        return 0

    def _set_pixel(self, x: int, y: int) -> None:
        if self.color_mode:
            self._ensure_color()
            if self.hd_mode:
                if 77 <= x <= 83 and 47 <= y <= 53:
                    hx, hy = 320 + (x - 80) * 3, 150 + (y - 50) * 3
                    self.cfb[max(0, hy):min(300, hy + 2), max(0, hx):min(640, hx + 2)] = self.draw_color
                elif y < 100:
                    hx, hy = x * 3, y * 3
                    if 0 <= hx < 640 and 0 <= hy < 300:
                        self.cfb[hy:min(300, hy + 3), hx:min(640, hx + 3)] = self.draw_color
                else:
                    hx, hy = x * 4, 300 + (y - 100) * 3
                    if 0 <= hx < 640 and 300 <= hy < 360:
                        self.cfb[hy:min(360, hy + 4), hx:min(640, hx + 5)] = self.draw_color
                return
            if 0 <= x < UCAT_DISP_CW and 0 <= y < UCAT_DISP_CH:
                self.cfb[y, x] = self.draw_color
            return
        if 0 <= x < UCAT_DISP_W and 0 <= y < UCAT_DISP_H:
            idx = y * UCAT_DISP_W + x
            self.fb[idx >> 3] |= 1 << (idx & 7)

    def set_hd_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self.hd_mode:
            return
        self.hd_mode = enabled
        self.cfb = None
        self.display_cfb = None
        self._init_grid_cache()

    def _init_grid_cache(self) -> None:
        if self._np is None or self._pack is None:
            return
        np = self._np
        dp = self._pack
        if self.hd_mode and self._hd is not None:
            cw, ch, vp_h, vh = 640, 360, 300, 150
            sky_h = int(self._hd_sky.shape[1])
        else:
            cw, ch, vp_h, vh = UCAT_DISP_CW, UCAT_DISP_CH, 100, 50
            sky_h = dp.SKY_H
        self._cw, self._ch, self._vp_h, self._vh = cw, ch, vp_h, vh
        self._xs_norm = np.linspace(0.0, 1.0, cw, dtype=np.float32)
        self._cams = np.linspace(-1.0, 1.0, cw, dtype=np.float32)
        self._dy_rows = np.arange(1, vh, dtype=np.float32)[:, None]
        self._ys_vp = np.arange(vp_h, dtype=np.int32)[:, None]
        self._sky_sy = (np.arange(vh, dtype=np.int32) * sky_h) // vh
        rd = float(vh) / self._dy_rows
        self._sh_rows = np.where(rd < 2.2, 0, np.where(rd < 4.2, 1, np.where(rd < 6.8, 2, np.where(rd < 10.0, 3, 4))))
        self._row_dist = rd
        self.cfb = np.zeros((ch, cw), dtype=np.uint8)
        self.display_cfb = np.zeros((ch, cw), dtype=np.uint8)

    def _ensure_color(self) -> None:
        if self._np is None:
            import numpy as np
            self._np = np
        if self._pack is None:
            here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
            if here not in sys.path:
                sys.path.insert(0, here)
            import assets.doom_pack as dp
            self._pack = dp
        if self.hd_mode and self._hd is None:
            here = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
            hd_path = os.path.join(here, "assets", "doom_hd.npz")
            if os.path.exists(hd_path):
                z = self._np.load(hd_path)
                self._hd = z
                self._hd_walls = z["walls"]
                self._hd_flats = z["flats"]
                self._hd_sky = z["sky"]
                self._hd_sprites = [z[f"spr_{i}"] for i in range(len(self._pack.SPRITES))]
                self._hd_huds = [z[f"hud_{i}"] for i in range(len(self._pack.HUDS))]
            else:
                self.hd_mode = False
        if self.cfb is None:
            self._init_grid_cache()

    @staticmethod
    def _ppu_dist_shade(dist: float) -> int:
        if dist < 2.2:
            return 0
        if dist < 4.2:
            return 1
        if dist < 6.8:
            return 2
        if dist < 10.0:
            return 3
        return 4

    def _ppu_bg(self, pa: float, mode: int, tint: int) -> None:
        self.color_mode = True
        self._ensure_color()
        dp = self._pack
        np = self._np
        cw, vp_h, vh = self._cw, self._vp_h, self._vh
        if tint == 1:
            self.cfb[:vp_h, :] = dp.TINT_RED[self.cfb[:vp_h, :]]
            return
        if tint == 2:
            self.cfb[:vp_h, :] = dp.TINT_GOLD[self.cfb[:vp_h, :]]
            return
        sky_arr = self._hd_sky if (self.hd_mode and self._hd is not None) else dp.SKY
        sky_w = int(sky_arr.shape[0])
        yaw_off = int(pa * (sky_w / 6.2831853)) % sky_w
        cm = dp.COLORMAP[1 if mode > 0 else 0]
        sx = (np.arange(cw, dtype=np.int32) + yaw_off) % sky_w
        self.cfb[:vh, :] = cm[sky_arr[np.ix_(sx, self._sky_sy)].T]
        self.cfb[vh:vp_h, :] = dp.COLORMAP[4][dp.FLATS[0, 0, 0]]

    def _ppu_raycast(self, map_id: int, zb_id: int, px: float, py: float, pa: float, anim: int) -> None:
        self.color_mode = True
        self._ensure_color()
        dp = self._pack
        np = self._np
        if map_id >= len(self.prog.arrays) or zb_id >= len(self.prog.arrays):
            return
        mi = self.prog.arrays[map_id]
        zi = self.prog.arrays[zb_id]
        self.cam_px = px
        self.cam_py = py
        self.cam_pa = pa
        self.cam_zb_ary = zb_id

        cw, vp_h, vh = self._cw, self._vp_h, self._vh
        use_hd = self.hd_mode and (self._hd is not None)
        plane_scale = 1.0 if use_hd else 0.62
        walls = self._hd_walls if use_hd else dp.WALLS
        flats = self._hd_flats if use_hd else dp.FLATS
        tex_sz = int(walls.shape[1])
        flat_sz = int(flats.shape[1])
        tex_mask = tex_sz - 1
        flat_mask = flat_sz - 1
        cmap = dp.COLORMAP

        mgrid = np.array(self.ary_pool[mi.base:mi.base + mi.dim_x * mi.dim_y], dtype=np.float32).reshape((mi.dim_y, mi.dim_x))
        dir_x = math.cos(pa)
        dir_y = math.sin(pa)
        plane_x = -dir_y * plane_scale
        plane_y = dir_x * plane_scale

        # 1. Vectorized Textured Floor, Nukage Acid, Steel Ceiling & Outdoor Sky
        row_dist = self._row_dist
        rx0, ry0 = dir_x - plane_x, dir_y - plane_y
        rx1, ry1 = dir_x + plane_x, dir_y + plane_y
        fx = px + row_dist * (rx0 + (rx1 - rx0) * self._xs_norm[None, :])
        fy = py + row_dist * (ry0 + (ry1 - ry0) * self._xs_norm[None, :])
        gx_arr = np.floor(fx).astype(np.int32)
        gy_arr = np.floor(fy).astype(np.int32)
        in_b = (gx_arr >= 0) & (gx_arr < mi.dim_x) & (gy_arr >= 0) & (gy_arr < mi.dim_y)
        cell_i = np.zeros_like(gx_arr)
        cell_i[in_b] = np.floor(mgrid[gy_arr[in_b], gx_arr[in_b]]).astype(np.int32)
        tu = np.floor(fx * float(flat_sz)).astype(np.int32) & flat_mask
        tv = np.floor(fy * float(flat_sz)).astype(np.int32) & flat_mask

        sh_rows = self._sh_rows
        fl_pix = cmap[sh_rows, flats[0, tv, tu]]
        nuk_off = (anim if use_hd else (anim >> 1)) & flat_mask
        nuk_pix = flats[2, (tv + nuk_off) & flat_mask, (tu + (nuk_off >> 1)) & flat_mask]
        self.cfb[vh + 1:vp_h, :] = np.where(cell_i == -2, nuk_pix, fl_pix)

        ce_pix = cmap[sh_rows, flats[1, tv, tu]]
        self.cfb[vh - 1:0:-1, :] = np.where(cell_i >= 0, ce_pix, self.cfb[vh - 1:0:-1, :])

        # 2. Vectorized All-Column DDA Wall & Sliding Door Raycaster
        dim_x, dim_y = mi.dim_x, mi.dim_y
        rrx = dir_x + plane_x * self._cams
        rry = dir_y + plane_y * self._cams
        rrx = np.where(np.abs(rrx) < 1e-5, np.where(rrx < 0.0, -1e-5, 1e-5), rrx)
        rry = np.where(np.abs(rry) < 1e-5, np.where(rry < 0.0, -1e-5, 1e-5), rry)
        ddx = np.abs(1.0 / rrx)
        ddy = np.abs(1.0 / rry)
        gx = np.full(cw, int(math.floor(px)), dtype=np.int32)
        gy = np.full(cw, int(math.floor(py)), dtype=np.int32)
        sx = np.where(rrx < 0.0, -1, 1)
        sy = np.where(rry < 0.0, -1, 1)
        sdx = np.where(rrx < 0.0, (px - gx) * ddx, (gx + 1 - px) * ddx)
        sdy = np.where(rry < 0.0, (py - gy) * ddy, (gy + 1 - py) * ddy)

        active = np.ones(cw, dtype=bool)
        dist = np.full(cw, 24.0, dtype=np.float32)
        side = np.zeros(cw, dtype=np.int32)
        tex_id = np.zeros(cw, dtype=np.int32)
        u_norm = np.zeros(cw, dtype=np.float32)

        for _ in range(38):
            if not np.any(active):
                break
            go_x = (sdx < sdy) & active
            go_y = (~(sdx < sdy)) & active
            sdx[go_x] += ddx[go_x]
            gx[go_x] += sx[go_x]
            side[go_x] = 0
            sdy[go_y] += ddy[go_y]
            gy[go_y] += sy[go_y]
            side[go_y] = 1

            oob = active & ((gx < 0) | (gx >= dim_x) | (gy < 0) | (gy >= dim_y))
            if np.any(oob):
                dist[oob] = np.where(side[oob] == 0, sdx[oob] - ddx[oob], sdy[oob] - ddy[oob])
                active[oob] = False

            in_a = active
            if np.any(in_a):
                cells = mgrid[gy[in_a], gx[in_a]]
                tiles = np.floor(cells).astype(np.int32)
                hits = tiles >= 1
                if np.any(hits):
                    idx = np.flatnonzero(in_a)[hits]
                    perp = np.maximum(0.05, np.where(side[idx] == 0, sdx[idx] - ddx[idx], sdy[idx] - ddy[idx]))
                    wx = np.where(side[idx] == 0, py + perp * rry[idx], px + perp * rrx[idx])
                    un = wx - np.floor(wx)
                    ht = tiles[hits]
                    fr = cells[hits] - ht
                    is_dr = (ht == 9) | (ht == 10)
                    keep = ~(is_dr & (un < fr))
                    idx, perp, un, ht, fr, is_dr = idx[keep], perp[keep], un[keep], ht[keep], fr[keep], is_dr[keep]
                    if len(idx):
                        un = np.where(
                            is_dr,
                            un - fr,
                            np.where(((side[idx] == 0) & (rrx[idx] < 0.0)) | ((side[idx] == 1) & (rry[idx] > 0.0)), 1.0 - un, un),
                        )
                        dist[idx] = perp
                        u_norm[idx] = un
                        tex_id[idx] = np.where(ht == 9, 4, np.where(ht == 10, 5, np.clip(ht - 1, 0, len(walls) - 1)))
                        active[idx] = False

        dist = np.maximum(0.12, dist)
        self._hd_zbuf = dist
        if use_hd:
            n_cpy = min(zi.size, cw // 4)
            self.ary_pool[zi.base:zi.base + n_cpy] = [float(v) for v in dist[:n_cpy * 4:4]]
        else:
            n_cpy = min(zi.size, cw)
            self.ary_pool[zi.base:zi.base + n_cpy] = [float(v) for v in dist[:n_cpy]]

        lh = np.maximum(1, (float(vp_h) / dist).astype(np.int32))
        wt = vh - (lh >> 1)
        wb = wt + lh - 1
        sh = np.where(dist < 2.2, 0, np.where(dist < 4.2, 1, np.where(dist < 6.8, 2, np.where(dist < 10.0, 3, 4))))
        sh = np.where((side == 1) & (sh < 4), sh + 1, sh)
        bright_wall = (tex_id == 6) | (tex_id == 7)
        sh = np.where(bright_wall & (sh > 1), 1, sh)

        ui = (u_norm * float(tex_sz)).astype(np.int32) & tex_mask
        wm = (self._ys_vp >= wt[None, :]) & (self._ys_vp <= wb[None, :])
        vi = (((self._ys_vp - wt[None, :]) * tex_sz) // lh[None, :]) & tex_mask
        wcols = cmap[sh[None, :], walls[tex_id[None, :], ui[None, :], vi]]
        np.copyto(self.cfb[:vp_h, :], wcols, where=wm)

    def _ppu_sprite3d(self, spr_id: int, wx: float, wy: float, shade_arg: int) -> None:
        self.color_mode = True
        self._ensure_color()
        dp = self._pack
        np = self._np
        use_hd = self.hd_mode and (self._hd is not None)
        sprites = self._hd_sprites if use_hd else dp.SPRITES
        if spr_id < 0 or spr_id >= len(sprites) or self.cam_zb_ary >= len(self.prog.arrays):
            return

        cw, vp_h, vh = self._cw, self._vp_h, self._vh
        plane_scale = 1.0 if use_hd else 0.62
        ref_dh = 64.0 if use_hd else 32.0
        zb_full = self._hd_zbuf

        dx = wx - self.cam_px
        dy = wy - self.cam_py
        dir_x = math.cos(self.cam_pa)
        dir_y = math.sin(self.cam_pa)
        tz = dir_x * dx + dir_y * dy
        if tz <= 0.22:
            return
        tx = (dir_x * dy - dir_y * dx) / plane_scale
        sx_center = int((1.0 + tx / tz) * (cw * 0.5))

        sarr = sprites[spr_id]
        dh, dw = sarr.shape
        sh_px = int((float(vp_h) / tz) * (dh / ref_dh))
        if sh_px < 2:
            return
        sw_px = max(1, int(sh_px * (dw / dh)))

        if spr_id == 10:
            y0 = vh - (sh_px >> 1)
            y1 = y0 + sh_px
        else:
            y1 = int(float(vh) + float(vh) / tz)
            y0 = y1 - sh_px

        x0 = sx_center - (sw_px >> 1)
        x1 = x0 + sw_px
        if x1 <= 0 or x0 >= cw:
            return

        cx_s, cx_e = max(0, x0), min(cw, x1)
        cy_s, cy_e = max(0, y0), min(vp_h, y1)
        if cx_e <= cx_s or cy_e <= cy_s:
            return

        sh = shade_arg if 0 <= shade_arg <= 4 else self._ppu_dist_shade(tz)
        cm = dp.COLORMAP[sh]

        cols = np.arange(cx_s, cx_e, dtype=np.int32)
        if zb_full is not None and len(zb_full) == cw:
            cols = cols[tz < zb_full[cols]]
        if not len(cols):
            return
        us = ((cols - x0) * dw) // sw_px
        rows = np.arange(cy_s, cy_e, dtype=np.int32)
        vs = ((rows - y0) * dh) // sh_px
        patch = sarr[np.ix_(vs, us)]
        alpha_mask = patch != dp.TRANSPARENT_IDX
        sub = self.cfb[cy_s:cy_e, cols]
        sub[alpha_mask] = cm[patch[alpha_mask]]
        self.cfb[cy_s:cy_e, cols] = sub

    def _ppu_blit_single(self, img_id: int, sx: int, sy: int) -> None:
        dp = self._pack
        use_hd = self.hd_mode and (self._hd is not None)
        img = self._hd_huds[img_id] if use_hd else dp.HUDS[img_id]
        cw, ch = self._cw, self._ch
        h, w = img.shape
        dx0, dy0 = max(0, sx), max(0, sy)
        dx1, dy1 = min(cw, sx + w), min(ch, sy + h)
        if dx1 <= dx0 or dy1 <= dy0:
            return
        sub_src = img[(dy0 - sy):(dy1 - sy), (dx0 - sx):(dx1 - sx)]
        mask = sub_src != dp.TRANSPARENT_IDX
        dst = self.cfb[dy0:dy1, dx0:dx1]
        dst[mask] = sub_src[mask]

    def _ppu_blit2d(self, img_id: int, sx: int, sy: int, opt: int) -> None:
        self.color_mode = True
        self._ensure_color()
        use_hd = self.hd_mode and (self._hd is not None)
        if use_hd:
            if img_id == -1:
                val = min(999, max(0, opt))
                cur_x = sx * 4
                hy = 300 + (sy - 100) * 3
                while True:
                    cur_x -= 22
                    self._ppu_blit_single(20 + (val % 10), cur_x, hy)
                    val //= 10
                    if val <= 0:
                        break
                return
            if img_id == 10:
                self._ppu_blit_single(10, 0, 300)
            elif 11 <= img_id <= 16:
                self._ppu_blit_single(img_id, 294, 303)
            elif img_id == 17:
                self._ppu_blit_single(17, sx * 4, 300 + (sy - 100) * 3)
            elif img_id == 18:
                self._ppu_blit_single(18, sx * 4, 300 + (sy - 100) * 3)
            elif img_id == 19:
                self._ppu_blit_single(19, 160, 18)
            elif 0 <= img_id <= 9:
                lh, lw = self._pack.HUDS[img_id].shape
                hh, hw = self._hd_huds[img_id].shape
                hx = 320 + int((sx + lw * 0.5 - 80.0) * 3.0) - (hw // 2)
                hy = 300 + int((sy + lh - 100.0) * 3.0) - hh
                self._ppu_blit_single(img_id, hx, hy)
            return
        if img_id == -1:
            val = min(999, max(0, opt))
            cur_x = sx
            while True:
                cur_x -= 6
                self._ppu_blit_single(20 + (val % 10), cur_x, sy)
                val //= 10
                if val <= 0:
                    break
            return
        if 0 <= img_id < len(self._pack.HUDS):
            self._ppu_blit_single(img_id, sx, sy)

    def _service_events(self) -> Optional[str]:
        for irq in (0, 1):
            if self.irq_req[irq] and not (self.irq_active & (1 << irq)):
                self.irq_req[irq] = False
                isr_pc = self.prog.isr_pc[irq]
                if isr_pc != UCAT_INVALID_PC:
                    if len(self.call_stack) >= UCAT_CALL_STACK_SIZE:
                        return "UCAT_ERR_CALL_OVERFLOW"
                    self.call_stack.append((self.pc, irq + 1))
                    self.irq_active |= 1 << irq
                    self.pc = isr_pc
                    return None
        now = self.now_ms_fn()
        for t in self.timers:
            if t["active"] and now >= t["fire_ms"]:
                t["active"] = False
                if t["is_call"]:
                    if len(self.call_stack) >= UCAT_CALL_STACK_SIZE:
                        return "UCAT_ERR_CALL_OVERFLOW"
                    self.call_stack.append((self.pc, 0))
                self.pc = t["target_pc"]
                return None
        return None

    def _read_str(self, off: int) -> str:
        end = self.prog.string_bytes.find(b"\x00", off)
        return self.prog.string_bytes[off:end].decode("utf-8", errors="replace")

    def run(self, max_steps: int = 5000, yield_on_frame: bool = False) -> str:
        if not self.prog.valid:
            return "UCAT_ERR_INVALID_PROGRAM"
        if self.halted:
            return self.last_err

        code = self.prog.code
        steps = 0
        while max_steps == 0 or steps < max_steps:
            ev_err = self._service_events()
            if ev_err:
                self.last_err = ev_err
                return ev_err
            if self.pc >= len(code):
                self.halted = True
                self.last_err = "OK"
                return "OK"

            op = code[self.pc]
            self.pc += 1
            steps += 1

            if op == OP_NOP:
                pass
            elif op == OP_HALT:
                self.halted = True
                self.last_err = "OK"
                return "OK"
            elif op == OP_CLEARED:
                self.halted = True
                self.last_err = "UCAT_ERR_CLEARED_FUNC"
                return self.last_err
            elif op == OP_PUSH_0:
                self.stack.append(0.0)
            elif op == OP_PUSH_1:
                self.stack.append(1.0)
            elif op == OP_PUSH_I8:
                iv = struct.unpack("<b", bytes([code[self.pc]]))[0]
                self.pc += 1
                self.stack.append(float(iv))
            elif op == OP_PUSH_F32:
                fv = struct.unpack("<f", code[self.pc:self.pc + 4])[0]
                self.pc += 4
                self.stack.append(fv)
            elif op == OP_POP:
                self.stack.pop()
            elif OP_LOAD_N <= op <= OP_LOAD_Z:
                self.stack.append(self.regs[op - OP_LOAD_N])
            elif OP_STORE_N <= op <= OP_STORE_Z:
                self.regs[op - OP_STORE_N] = f32(self.stack.pop())
            elif op == OP_ARY_LOAD:
                aid = code[self.pc]
                self.pc += 1
                idx = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if idx < 0 or idx >= ary.size:
                    self.last_err = "UCAT_ERR_ARRAY_OOB"
                    return self.last_err
                self.stack.append(self.ary_pool[ary.base + idx])
            elif op == OP_ARY_STORE:
                aid = code[self.pc]
                self.pc += 1
                val = f32(self.stack.pop())
                idx = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if idx < 0 or idx >= ary.size:
                    self.last_err = "UCAT_ERR_ARRAY_OOB"
                    return self.last_err
                self.ary_pool[ary.base + idx] = val
            elif op == OP_ARY_LOAD2D:
                aid = code[self.pc]
                self.pc += 1
                iy = int(self.stack.pop())
                ix = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if ix < 0 or iy < 0 or ix >= ary.dim_x or iy >= ary.dim_y:
                    self.last_err = "UCAT_ERR_ARRAY_OOB"
                    return self.last_err
                self.stack.append(self.ary_pool[ary.base + iy * ary.dim_x + ix])
            elif op == OP_ARY_STORE2D:
                aid = code[self.pc]
                self.pc += 1
                val = f32(self.stack.pop())
                iy = int(self.stack.pop())
                ix = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if ix < 0 or iy < 0 or ix >= ary.dim_x or iy >= ary.dim_y:
                    self.last_err = "UCAT_ERR_ARRAY_OOB"
                    return self.last_err
                self.ary_pool[ary.base + iy * ary.dim_x + ix] = val
            elif op == OP_CRA:
                self.regs = [0.0, 0.0, 0.0, 0.0]
                self.last_x = 0
                self.last_y = 0
                self.fb[:] = b"\x00" * len(self.fb)
                self.color_mode = False
                if self.cfb is not None:
                    self.cfb.fill(0)
            elif op == OP_CR_BLOCK:
                lid = code[self.pc]
                self.pc += 1
                lbl = self.prog.labels[lid]
                bs, be = lbl.start_pc, lbl.end_pc
                if bs != UCAT_INVALID_PC:
                    self_clear = (be != UCAT_INVALID_PC and bs < self.pc <= be)
                    code[bs] = OP_CLEARED
                    if be != UCAT_INVALID_PC and be > bs + 1:
                        code[bs + 1:be] = b"\x00" * (be - bs - 1)
                    if self_clear:
                        if not self.call_stack:
                            self.halted = True
                            return "OK"
                        ret_pc, irq_flag = self.call_stack.pop()
                        if irq_flag:
                            self.irq_active &= ~(1 << (irq_flag - 1))
                        self.pc = ret_pc
            elif op == OP_ADD:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(f32(a + b))
            elif op == OP_SUB:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(f32(a - b))
            elif op == OP_MUL:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(f32(a * b))
            elif op == OP_DIV:
                b, a = self.stack.pop(), self.stack.pop()
                if b == 0.0:
                    self.last_err = "UCAT_ERR_DIV_ZERO"
                    return self.last_err
                self.stack.append(f32(a / b))
            elif op == OP_NEG:
                self.stack.append(f32(-self.stack.pop()))
            elif op == OP_SQRT:
                a = self.stack.pop()
                if a < 0.0:
                    self.last_err = "UCAT_ERR_DOMAIN"
                    return self.last_err
                self.stack.append(f32(math.sqrt(a)))
            elif op == OP_SIN:
                self.stack.append(f32(math.sin(self.stack.pop())))
            elif op == OP_COS:
                self.stack.append(f32(math.cos(self.stack.pop())))
            elif op == OP_TAN:
                self.stack.append(f32(math.tan(self.stack.pop())))
            elif op == OP_EQ:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if a == b else 0.0)
            elif op == OP_LT:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if a < b else 0.0)
            elif op == OP_GT:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if a > b else 0.0)
            elif op == OP_MOD:
                b, a = self.stack.pop(), self.stack.pop()
                if b == 0.0:
                    self.last_err = "UCAT_ERR_DIV_ZERO"
                    return self.last_err
                self.stack.append(f32(math.fmod(a, b)))
            elif op == OP_NEQ:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if a != b else 0.0)
            elif op == OP_AND:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if (a != 0.0 and b != 0.0) else 0.0)
            elif op == OP_OR:
                b, a = self.stack.pop(), self.stack.pop()
                self.stack.append(1.0 if (a != 0.0 or b != 0.0) else 0.0)
            elif op == OP_FLOOR:
                self.stack.append(f32(math.floor(self.stack.pop())))
            elif op == OP_ABS:
                self.stack.append(f32(math.fabs(self.stack.pop())))
            elif op == OP_PRINT_STR:
                soff = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                self.logs.append(self._read_str(soff))
            elif op == OP_PRINT_VAR:
                rid = code[self.pc]
                self.pc += 1
                v = self.regs[rid]
                self.logs.append(str(int(v)) if float(int(v)) == v else f"{v:g}")
            elif op == OP_PRINT_VAL:
                v = self.stack.pop()
                self.logs.append(str(int(v)) if float(int(v)) == v else f"{v:g}")
            elif op == OP_DSP:
                py, px = int(self.stack.pop()), int(self.stack.pop())
                self._set_pixel(px, py)
                self.last_x, self.last_y = px, py
            elif op == OP_UH:
                _py, px = int(self.stack.pop()), int(self.stack.pop())
                x0, x1 = min(self.last_x, px), max(self.last_x, px)
                for x in range(x0, x1 + 1):
                    self._set_pixel(x, self.last_y)
                self.last_x = px
            elif op == OP_UV:
                py, _px = int(self.stack.pop()), int(self.stack.pop())
                y0, y1 = min(self.last_y, py), max(self.last_y, py)
                for y in range(y0, y1 + 1):
                    self._set_pixel(self.last_x, y)
                self.last_y = py
            elif op == OP_CLR_COLOR:
                cf = int(self.stack.pop()) & 0xFF
                self.color_mode = True
                self._ensure_color()
                self.cfb.fill(cf)
            elif op == OP_SET_COLOR:
                self.color_mode = True
                self.draw_color = int(self.stack.pop()) & 0xFF
            elif op == OP_BG:
                tint = int(self.stack.pop())
                mode = int(self.stack.pop())
                pa = self.stack.pop()
                self._ppu_bg(pa, mode, tint)
            elif op == OP_RAYCAST:
                map_id = code[self.pc]
                zb_id = code[self.pc + 1]
                self.pc += 2
                anim = int(self.stack.pop())
                pa = self.stack.pop()
                py = self.stack.pop()
                px = self.stack.pop()
                self._ppu_raycast(map_id, zb_id, px, py, pa, anim)
            elif op == OP_SPRITE3D:
                sh = int(self.stack.pop())
                wy = self.stack.pop()
                wx = self.stack.pop()
                sid = int(self.stack.pop())
                self._ppu_sprite3d(sid, wx, wy, sh)
            elif op == OP_BLIT2D:
                opt = int(self.stack.pop())
                sy = int(self.stack.pop())
                sx = int(self.stack.pop())
                iid = int(self.stack.pop())
                self._ppu_blit2d(iid, sx, sy, opt)
            elif op == OP_DISPLAY_UNTIL:
                if self.color_mode and self.cfb is not None:
                    self._np.copyto(self.display_cfb, self.cfb)
                else:
                    self.display_fb[:] = self.fb
                self.frames += 1
                if yield_on_frame:
                    return "FRAME"
            elif op == OP_UCW:
                ms = int(self.stack.pop())
                if ms > 0:
                    if self.sleep_ms_fn is not None:
                        self.sleep_ms_fn(ms)
                    elif yield_on_frame:
                        self.wait_remaining_ms = ms
                        return "WAIT"
                    else:
                        time.sleep(ms / 1000.0)
            elif op in (OP_UWC_JMP, OP_UWC_CALL):
                target = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                ms = max(0, int(self.stack.pop()))
                fire = self.now_ms_fn() + ms
                if not any(t["active"] and t["target_pc"] == target for t in self.timers):
                    for t in self.timers:
                        if not t["active"]:
                            t["active"] = True
                            t["fire_ms"] = fire
                            t["target_pc"] = target
                            t["is_call"] = (op == OP_UWC_CALL)
                            break
            elif op == OP_KEY:
                kid = code[self.pc]
                self.pc += 1
                pressed = self.keys[kid] or self.latched_keys[kid]
                self.latched_keys[kid] = False
                self.stack.append(1.0 if pressed else 0.0)
            elif op == OP_JMP:
                self.pc = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
            elif op == OP_JZ:
                target = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                if self.stack.pop() == 0.0:
                    self.pc = target
            elif op == OP_CALL:
                target = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                if len(self.call_stack) >= UCAT_CALL_STACK_SIZE:
                    self.last_err = "UCAT_ERR_CALL_OVERFLOW"
                    return self.last_err
                self.call_stack.append((self.pc, 0))
                self.pc = target
            elif op == OP_RET:
                if not self.call_stack:
                    self.halted = True
                    self.last_err = "OK"
                    return "OK"
                ret_pc, irq_flag = self.call_stack.pop()
                if irq_flag:
                    self.irq_active &= ~(1 << (irq_flag - 1))
                self.pc = ret_pc
            elif op == OP_SYSCALL:
                sid = code[self.pc]
                soff = struct.unpack("<H", code[self.pc + 1:self.pc + 3])[0]
                self.pc += 3
                cmd = self._read_str(soff)
                self.syscalls.append(f"O(#{cmd}) [id={sid}] N={self.regs[0]:g} X={self.regs[1]:g} Y={self.regs[2]:g} Z={self.regs[3]:g}")
            else:
                self.last_err = "UCAT_ERR_SYNTAX"
                return self.last_err
        return "STEP_LIMIT"


# ---------------------------------------------------------------------------
# Self-test suite (verifies compiler errors, VM ops, and TI-83 CE Snake)
# ---------------------------------------------------------------------------

def run_self_tests() -> int:
    # 1. Math, order of operations, arrays, calls, CR(), interrupts
    prog = compile_ucat("""
        _Test math & arrays_
        #ARY(arr) X=V(5) Y=V(1)
        X = (V(2) W V(3)) M V(4)
        Y = R(V(16))
        Z = V(10) R V(2)
        N = Si(V(0)) W Co(V(0))
        arr[Y] = X
        J(add_ten)
        CR(J_add_ten)
        #screen E(Done)
        #screen E(arr[Y])
        @add_ten
            Z = Z W V(10)
        @end
    """)
    vm = UcatVM(prog)
    assert vm.run(1000) == "OK"
    assert vm.regs == [1.0, 20.0, 4.0, 15.0], f"Unexpected regs: {vm.regs}"
    assert vm.logs == ["Done", "20"], f"Unexpected logs: {vm.logs}"

    # Jumping to cleared function must fail safely
    p2 = compile_ucat("J(f) CR(J_f) J(f) @f X = V(1) @end")
    vm2 = UcatVM(p2)
    assert vm2.run(1000) == "UCAT_ERR_CLEARED_FUNC"

    # 2. Syntax rejection checks
    bad_cases = [
        ("J(missing)", "UCAT_ERR_UNDEFINED_LABEL"),
        ("CR(J_missing)", "UCAT_ERR_UNDEFINED_LABEL"),
        ("X = (V(1) W V(2)", "UCAT_ERR_UNCLOSED_PAREN"),
        ("(( X = V(1)", "UCAT_ERR_UNCLOSED_LOOP"),
        ("))", "UCAT_ERR_UNMATCHED_LOOP"),
        ("_unclosed comment", "UCAT_ERR_UNCLOSED_COMMENT"),
        ('#screen E("unclosed)', "UCAT_ERR_UNCLOSED_STRING"),
        ("X = V(1) W", "UCAT_ERR_SYNTAX"),
        ("foo[V(0)] = V(1)", "UCAT_ERR_UNDEFINED_ARRAY"),
    ]
    for bad_src, expected_code in bad_cases:
        try:
            compile_ucat(bad_src)
            raise AssertionError(f"Expected error for {bad_src!r}")
        except UcatError as e:
            assert e.code == expected_code, f"For {bad_src!r}: got {e.code}, expected {expected_code}"

    # 3. Snake game automated smoke test
    snake_path = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "examples", "snake_ti83ce.ucat")
    with open(snake_path, "r", encoding="utf-8") as f:
        snake_src = f.read()
    snake_prog = compile_ucat(snake_src)
    assert len(snake_prog.code) < UCAT_MAX_CODE_SIZE, f"Snake code too large: {len(snake_prog.code)}"

    svm = UcatVM(snake_prog)
    fake_ms = [0]
    svm.now_ms_fn = lambda: fake_ms[0]
    svm.sleep_ms_fn = lambda ms: fake_ms.__setitem__(0, fake_ms[0] + ms)

    # Boot and run 5 ticks moving right
    for _ in range(5):
        res = svm.run(10000, yield_on_frame=True)
        assert res in ("FRAME", "STEP_LIMIT"), res
    assert svm.frames >= 5
    # Verify arena border pixel (0,0) and (127,63) drawn
    assert svm.get_pixel(0, 0) == 1 and svm.get_pixel(127, 63) == 1
    # Verify snake moved right from x=16 to x=21
    st_base = svm.prog.arrays[2].base
    sx_base = svm.prog.arrays[0].base
    assert svm.ary_pool[sx_base + 0] > 16.0

    # Test #IUCAT0 hardware pause interrupt
    svm.trigger_irq(0)
    svm.run(10000, yield_on_frame=True)
    assert svm.ary_pool[st_base + 11] == 1.0, "IRQ0 should toggle pause to 1"
    svm.trigger_irq(0)
    svm.run(10000, yield_on_frame=True)
    assert svm.ary_pool[st_base + 11] == 0.0, "IRQ0 should toggle pause back to 0"

    # Run until wall hit -> Game Over (state == 1 or 2)
    for _ in range(30):
        svm.run(10000, yield_on_frame=True)
        if svm.ary_pool[st_base + 9] >= 1.0:
            break
    assert svm.ary_pool[st_base + 9] >= 1.0, "Expected snake to hit right wall"

    # Press Enter -> resets game
    svm.keys[KEYS["enter"]] = True
    svm.run(10000, yield_on_frame=True)
    svm.keys[KEYS["enter"]] = False
    svm.run(10000, yield_on_frame=True)
    assert svm.ary_pool[st_base + 9] == 0.0, "Enter should restart game"
    assert svm.ary_pool[sx_base + 0] <= 18.0

    # 4. UCAT v2 feature & #De macro tests
    v2_src = """
    #ARY(v2mem) X=V(4) Y=V(1)
    #De(px, v2mem[0])
    #De(py, v2mem[1])
    px = V(17) Mo V(5)
    py = Ab(-V(3)) W Fl(V(2.9)) W Sq(V(16))
    (px E V(2) An py Ne V(0)) If( Z = V(42) )
    (px St V(0) Or Z E V(42)) If J(v2_pass)
    Z = V(0)
    @v2_pass
    #screen E(px)
    #screen E(Z)
    X = V(10) Mo V(4)
    """
    v2_prog = compile_ucat(v2_src)
    v2_vm = UcatVM(v2_prog)
    v2_res = v2_vm.run(500)
    assert v2_res == "OK", v2_res
    assert abs(v2_vm.ary_pool[0] - 2.0) < 1e-4, v2_vm.ary_pool[0]
    assert abs(v2_vm.ary_pool[1] - 9.0) < 1e-4, v2_vm.ary_pool[1]
    assert abs(v2_vm.regs[3] - 42.0) < 1e-4, v2_vm.regs[3]
    assert abs(v2_vm.regs[1] - 2.0) < 1e-4, v2_vm.regs[1]
    assert v2_vm.logs == ["2", "42"], v2_vm.logs

    # Validate #De keyword protection & cyclic alias detection
    for bad_v2 in (
        "#De(Mo, V(1))\n",
        "#De(If, V(1))\n",
        "#De(loopa, loopb)\n#De(loopb, loopa)\nX = loopa\n",
    ):
        try:
            compile_ucat(bad_v2)
            assert False, f"Expected v2 compile error for: {bad_v2!r}"
        except UcatError:
            pass

    # 5. Doom E1M1 256-color PPU raycaster automated smoke test (UCAT v3 full integration)
    doom_path = os.path.join(getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__))), "examples", "doom_ti83ce.ucat")
    with open(doom_path, "r", encoding="utf-8") as f:
        doom_src = f.read()
    doom_prog = compile_ucat(doom_src)
    assert len(doom_prog.code) < UCAT_MAX_CODE_SIZE, f"Doom code too large: {len(doom_prog.code)}"
    assert len(doom_prog.labels) < UCAT_MAX_LABELS, f"Too many Doom labels: {len(doom_prog.labels)}"

    dvm = UcatVM(doom_prog)
    dms = [0]
    dvm.now_ms_fn = lambda: dms[0]
    dvm.sleep_ms_fn = lambda ms: dms.__setitem__(0, dms[0] + ms)

    # Frame 1: full 160x120 256-color PLAYPAL render + STBAR + initial entities
    assert dvm.run(200000, yield_on_frame=True) == "FRAME"
    assert dvm.frames == 1
    assert dvm.color_mode and dvm.display_cfb is not None and dvm.display_cfb.shape == (120, 160)
    assert any("UCAT DOOM" in line for line in dvm.logs), dvm.logs
    assert any("O(#wlan)" in sc for sc in dvm.syscalls), dvm.syscalls
    assert any("O(#mus)" in sc for sc in dvm.syscalls), dvm.syscalls

    # Switch to Shotgun ('3'), blast explosive barrel (kills Trooper), toggle #IUCAT0 automap, move East
    for frame_i in range(1, 28):
        dvm.keys[ord("3")] = (frame_i == 1)
        dvm.keys[KEYS["space"]] = frame_i in (3, 19)
        if frame_i in (3, 19):
            dvm.latched_keys[KEYS["space"]] = True
        dvm.keys[ord("W")] = frame_i >= 21
        if frame_i == 19:
            dvm.trigger_irq(0)
        res = dvm.run(200000, yield_on_frame=True)
        assert res == "FRAME", (frame_i, res, dvm.last_err)

    dv_base = doom_prog.arrays[2].base
    assert dvm.ary_pool[dv_base + 5] == 3.0, f"Expected Shotgun (3), got {dvm.ary_pool[dv_base + 5]}"
    assert dvm.ary_pool[dv_base + 10] >= 1.0, f"Expected >= 1 kill from barrel blast, got {dvm.ary_pool[dv_base + 10]}"
    assert dvm.ary_pool[dv_base + 17] == 1.0, "Expected #IUCAT0 to toggle automap ON"
    assert dvm.ary_pool[dv_base + 0] > 2.5, "Expected player to move East"
    assert any("SHOTGUN SELECTED" in line for line in dvm.logs), dvm.logs
    assert any("KABOOM! BARREL EXPLODED" in line for line in dvm.logs), dvm.logs
    assert any("AUTOMAP ON" in line for line in dvm.logs), dvm.logs

    # Verify v3 PPU Cf/Cl primitives
    c_prog = compile_ucat("Cf(V(200)) Cl(V(4)) DSP(X=V(10) Y=V(10)) UH(X=V(20) Y=V(10)) U")
    c_vm = UcatVM(c_prog)
    assert c_vm.run(100, yield_on_frame=True) == "FRAME"
    assert c_vm.color_mode and int(c_vm.display_cfb[0, 0]) == 200 and int(c_vm.display_cfb[10, 15]) == 4

    print(f"ALL SELF-TESTS PASSED! (Snake: {len(snake_prog.code)}B, Doom: {len(doom_prog.code)}B, labels: {len(doom_prog.labels)})")
    return 0


# ---------------------------------------------------------------------------
# Interactive GUI (Tkinter TI-83 CE Simulator + Live UCAT Checker)
# ---------------------------------------------------------------------------

def launch_gui(initial_file: Optional[str] = None) -> int:
    import tkinter as tk
    from tkinter import filedialog, ttk

    root = tk.Tk()
    root.title("UCAT Studio & TI-83 CE Simulator")
    root.geometry("1180x760")
    root.configure(bg="#181a20")

    default_path = initial_file
    if not default_path:
        candidate = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "snake_ti83ce.ucat")
        if os.path.exists(candidate):
            default_path = candidate

    state = {
        "file_path": default_path,
        "vm": None,
        "prog": None,
        "running": False,
        "tick_job": None,
        "check_job": None,
        "play_focus": False,
    }

    # Layout
    main = tk.PanedWindow(root, orient=tk.HORIZONTAL, bg="#181a20", sashwidth=6, sashrelief=tk.FLAT)
    main.pack(fill=tk.BOTH, expand=True, padx=8, pady=8)

    left = tk.Frame(main, bg="#1e222a")
    right = tk.Frame(main, bg="#1e222a")
    main.add(left, minsize=520)
    main.add(right, minsize=560)

    # Top Toolbar
    tb = tk.Frame(left, bg="#282c34", pady=4)
    tb.pack(fill=tk.X)

    status_var = tk.StringVar(value="Ready")
    mode_var = tk.StringVar(value="Editor Focus (F5 or click LCD to play)")

    editor_frame = tk.Frame(left, bg="#1e222a")
    editor_frame.pack(fill=tk.BOTH, expand=True)

    line_nums = tk.Text(
        editor_frame, width=5, padx=6, takefocus=0, border=0,
        background="#21252b", foreground="#636d83", state=tk.DISABLED,
        font=("Consolas", 11)
    )
    line_nums.pack(side=tk.LEFT, fill=tk.Y)

    editor = tk.Text(
        editor_frame, wrap=tk.NONE, undo=True, border=0, padx=8, pady=6,
        background="#1b1e24", foreground="#abb2bf", insertbackground="#ffffff",
        selectbackground="#3e4451", font=("Consolas", 11)
    )
    scroll_y = tk.Scrollbar(editor_frame, command=lambda *a: (editor.yview(*a), line_nums.yview(*a)))
    editor.configure(yscrollcommand=lambda *a: (scroll_y.set(*a), line_nums.yview_moveto(a[0])))
    scroll_y.pack(side=tk.RIGHT, fill=tk.Y)
    editor.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

    status_lbl = tk.Label(
        left, textvariable=status_var, anchor="w", padx=8, pady=5,
        bg="#21252b", fg="#98c379", font=("Consolas", 10, "bold")
    )
    status_lbl.pack(fill=tk.X)

    def refresh_lines(*_args) -> None:
        line_nums.configure(state=tk.NORMAL)
        line_nums.delete("1.0", tk.END)
        total = int(editor.index("end-1c").split(".")[0])
        line_nums.insert("1.0", "\n".join(str(i) for i in range(1, total + 1)))
        line_nums.configure(state=tk.DISABLED)

    def check_source(show_ok: bool = True) -> Optional[UcatProgram]:
        editor.tag_remove("err_line", "1.0", tk.END)
        src = editor.get("1.0", "end-1c")
        try:
            prog = compile_ucat(src)
            if show_ok:
                status_lbl.configure(fg="#98c379", bg="#1f2d23")
                status_var.set(
                    f"VALID | Code: {len(prog.code)}/{UCAT_MAX_CODE_SIZE} B | "
                    f"Labels: {len(prog.labels)} | Arrays: {len(prog.arrays)} ({prog.array_pool_used} vals)"
                )
            disasm_txt.configure(state=tk.NORMAL)
            disasm_txt.delete("1.0", tk.END)
            disasm_txt.insert("1.0", disassemble_ucat(prog))
            disasm_txt.configure(state=tk.DISABLED)
            return prog
        except UcatError as e:
            status_lbl.configure(fg="#ff6b6b", bg="#331e22")
            status_var.set(f"ERROR [Line {e.line}, Col {e.col}] {e.code}: {e.message}")
            editor.tag_configure("err_line", background="#4d1f24")
            editor.tag_add("err_line", f"{e.line}.0", f"{e.line}.end+1c")
            return None

    # Right Pane: TI-83 CE Bezel + Screen + Controls + Tabs
    bezel = tk.Frame(right, bg="#111318", bd=6, relief=tk.RIDGE, padx=10, pady=8)
    bezel.pack(fill=tk.X, padx=6, pady=4)

    tk.Label(
        bezel, text="TI-83 PREMIUM CE  •  UCAT VIRTUAL LCD (128x64)",
        bg="#111318", fg="#7f8899", font=("Segoe UI", 9, "bold")
    ).pack(anchor="w")

    SCALE = 4
    LCD_BG = "#c7d6b5"
    LCD_FG = "#182416"
    canvas = tk.Canvas(
        bezel, width=UCAT_DISP_W * SCALE, height=UCAT_DISP_H * SCALE,
        bg=LCD_BG, highlightthickness=2, highlightbackground="#3a4150"
    )
    canvas.pack(pady=4)

    focus_lbl = tk.Label(bezel, textvariable=mode_var, bg="#111318", fg="#61afef", font=("Segoe UI", 9))
    focus_lbl.pack(anchor="w")

    # Controls + Keypad row
    ctrl_bar = tk.Frame(right, bg="#282c34", pady=4)
    ctrl_bar.pack(fill=tk.X, padx=6, pady=2)

    kpad = tk.Frame(right, bg="#21252b", pady=6, padx=6)
    kpad.pack(fill=tk.X, padx=6, pady=2)

    def set_play_focus(active: bool) -> None:
        state["play_focus"] = active
        if active:
            canvas.focus_set()
            canvas.configure(highlightbackground="#61afef")
            mode_var.set("TI-83 Keypad ACTIVE (Arrows/Enter/Space/Esc | Click editor to edit)")
        else:
            canvas.configure(highlightbackground="#3a4150")
            mode_var.set("Editor Focus (Press F5 or click LCD screen to play)")

    canvas.bind("<Button-1>", lambda _e: set_play_focus(True))
    editor.bind("<Button-1>", lambda _e: set_play_focus(False))

    def bind_key_btn(btn: tk.Button, key_id: int) -> None:
        def on_press(_e=None) -> None:
            vm = state["vm"]
            if vm:
                vm.keys[key_id] = True
                vm.latched_keys[key_id] = True
            set_play_focus(True)

        def on_release(_e=None) -> None:
            vm = state["vm"]
            if vm:
                vm.keys[key_id] = False

        btn.bind("<ButtonPress-1>", on_press)
        btn.bind("<ButtonRelease-1>", on_release)

    dpad = tk.Frame(kpad, bg="#21252b")
    dpad.pack(side=tk.LEFT, padx=8)
    b_up = tk.Button(dpad, text="▲", width=4, bg="#333842", fg="#fff")
    b_lt = tk.Button(dpad, text="◀", width=4, bg="#333842", fg="#fff")
    b_dn = tk.Button(dpad, text="▼", width=4, bg="#333842", fg="#fff")
    b_rt = tk.Button(dpad, text="▶", width=4, bg="#333842", fg="#fff")
    b_up.grid(row=0, column=1, padx=2, pady=1)
    b_lt.grid(row=1, column=0, padx=2, pady=1)
    b_dn.grid(row=1, column=1, padx=2, pady=1)
    b_rt.grid(row=1, column=2, padx=2, pady=1)
    bind_key_btn(b_up, KEYS["up"])
    bind_key_btn(b_dn, KEYS["down"])
    bind_key_btn(b_lt, KEYS["left"])
    bind_key_btn(b_rt, KEYS["right"])

    fn_pad = tk.Frame(kpad, bg="#21252b")
    fn_pad.pack(side=tk.LEFT, padx=10)
    for col_i, (label, kid, bg) in enumerate([
        ("2nd", KEYS["2nd"], "#2c5f9e"),
        ("Enter", KEYS["enter"], "#3b6e52"),
        ("Clear", KEYS["clear"], "#7c3b3b"),
        ("Space", KEYS["space"], "#333842"),
    ]):
        b = tk.Button(fn_pad, text=label, width=6, bg=bg, fg="#fff")
        b.grid(row=0, column=col_i, padx=3, pady=2)
        bind_key_btn(b, kid)

    tk.Button(
        fn_pad, text="IRQ0 (#IUCAT0)", bg="#5c427a", fg="#fff",
        command=lambda: state["vm"] and state["vm"].trigger_irq(0)
    ).grid(row=1, column=0, columnspan=2, padx=3, pady=3, sticky="ew")
    tk.Button(
        fn_pad, text="IRQ1 (#IUCAT1)", bg="#5c427a", fg="#fff",
        command=lambda: state["vm"] and state["vm"].trigger_irq(1)
    ).grid(row=1, column=2, columnspan=2, padx=3, pady=3, sticky="ew")

    # Inspector Notebook
    nb = ttk.Notebook(right)
    nb.pack(fill=tk.BOTH, expand=True, padx=6, pady=4)

    tab_console = tk.Frame(nb, bg="#1b1e24")
    tab_regs = tk.Frame(nb, bg="#1b1e24")
    tab_disasm = tk.Frame(nb, bg="#1b1e24")
    nb.add(tab_console, text="#screen & Syscalls")
    nb.add(tab_regs, text="Registers & State")
    nb.add(tab_disasm, text="Bytecode")

    console_txt = tk.Text(tab_console, bg="#1b1e24", fg="#e5c07b", font=("Consolas", 10), state=tk.DISABLED)
    console_txt.pack(fill=tk.BOTH, expand=True)

    regs_txt = tk.Text(tab_regs, bg="#1b1e24", fg="#56b6c2", font=("Consolas", 10), state=tk.DISABLED)
    regs_txt.pack(fill=tk.BOTH, expand=True)

    disasm_txt = tk.Text(tab_disasm, bg="#1b1e24", fg="#abb2bf", font=("Consolas", 10), state=tk.DISABLED)
    disasm_txt.pack(fill=tk.BOTH, expand=True)

    last_log_idx = [0]
    img_ref = [None]
    canvas_img_id = canvas.create_image(0, 0, anchor=tk.NW)
    PPM_HDR = f"P6\n{UCAT_DISP_W} {UCAT_DISP_H}\n255\n".encode("ascii")
    BG_RGB = bytes((199, 214, 181))
    FG_RGB = bytes((24, 36, 22))
    BYTE_LUT = []
    for bval in range(256):
        row = bytearray()
        for bit in range(8):
            row.extend(FG_RGB if ((bval >> bit) & 1) else BG_RGB)
        BYTE_LUT.append(bytes(row))

    def render_vm_ui() -> None:
        vm = state["vm"]
        if not vm:
            return
        if vm.color_mode and vm.display_cfb is not None:
            rgb_bytes = vm._pack.PLAYPAL_RGB[vm.display_cfb].tobytes()
            ppm = f"P6\n{UCAT_DISP_CW} {UCAT_DISP_CH}\n255\n".encode("ascii") + rgb_bytes
            raw_img = tk.PhotoImage(data=ppm)
            scaled = raw_img.zoom(3)
            canvas.configure(width=UCAT_DISP_CW * 3, height=UCAT_DISP_CH * 3, bg="#080a0c")
            img_ref[0] = (raw_img, scaled)
            canvas.itemconfigure(canvas_img_id, image=scaled)
        else:
            canvas.configure(width=UCAT_DISP_W * SCALE, height=UCAT_DISP_H * SCALE, bg=LCD_BG)
            fb = vm.display_fb
            rgb = bytearray(PPM_HDR)
            for byte_val in fb:
                rgb.extend(BYTE_LUT[byte_val])
            raw_img = tk.PhotoImage(data=bytes(rgb))
            scaled = raw_img.zoom(SCALE)
            img_ref[0] = (raw_img, scaled)
            canvas.itemconfigure(canvas_img_id, image=scaled)

        if len(vm.logs) > last_log_idx[0] or vm.syscalls:
            console_txt.configure(state=tk.NORMAL)
            for msg in vm.logs[last_log_idx[0]:]:
                console_txt.insert(tk.END, f"[#screen] {msg}\n")
            last_log_idx[0] = len(vm.logs)
            while vm.syscalls:
                sc = vm.syscalls.pop(0)
                console_txt.insert(tk.END, f"[SYSCALL] {sc}\n")
            console_txt.see(tk.END)
            console_txt.configure(state=tk.DISABLED)

        regs_txt.configure(state=tk.NORMAL)
        regs_txt.delete("1.0", tk.END)
        regs_txt.insert(
            "1.0",
            f"Registers (CPU cached):\n"
            f"  N = {vm.regs[0]:g}\n"
            f"  X = {vm.regs[1]:g}\n"
            f"  Y = {vm.regs[2]:g}\n"
            f"  Z = {vm.regs[3]:g}\n\n"
            f"VM State:\n"
            f"  PC = 0x{vm.pc:04X} | SP = {len(vm.stack)} | CSP = {len(vm.call_stack)}\n"
            f"  Frames = {vm.frames} | Halted = {vm.halted} | Status = {vm.last_err}\n"
            f"  Last DSP = ({vm.last_x}, {vm.last_y})\n"
        )
        if vm.prog.arrays:
            regs_txt.insert(tk.END, "\nArrays:\n")
            for a in vm.prog.arrays:
                preview = ", ".join(f"{v:g}" for v in vm.ary_pool[a.base:a.base + min(a.size, 12)])
                suffix = " ..." if a.size > 12 else ""
                regs_txt.insert(tk.END, f"  {a.name}[{a.dim_x}x{a.dim_y}]: [{preview}{suffix}]\n")
        regs_txt.configure(state=tk.DISABLED)

    def stop_vm() -> None:
        state["running"] = False
        if state["tick_job"] is not None:
            root.after_cancel(state["tick_job"])
            state["tick_job"] = None

    def vm_tick() -> None:
        if not state["running"] or state["vm"] is None:
            return
        vm = state["vm"]
        res = vm.run(25000, yield_on_frame=True)
        render_vm_ui()
        if res == "FRAME":
            state["tick_job"] = root.after(1, vm_tick)
        elif res == "WAIT":
            delay = max(1, min(vm.wait_remaining_ms, 200))
            vm.wait_remaining_ms = 0
            state["tick_job"] = root.after(delay, vm_tick)
        elif res == "STEP_LIMIT":
            state["tick_job"] = root.after(1, vm_tick)
        else:
            state["running"] = False
            if res != "OK":
                status_lbl.configure(fg="#ff6b6b", bg="#331e22")
                status_var.set(f"RUNTIME ERROR: {res}")

    def compile_and_run() -> None:
        stop_vm()
        prog = check_source(True)
        if not prog:
            return
        vm = UcatVM(prog)
        state["prog"] = prog
        state["vm"] = vm
        last_log_idx[0] = 0
        console_txt.configure(state=tk.NORMAL)
        console_txt.delete("1.0", tk.END)
        console_txt.configure(state=tk.DISABLED)
        state["running"] = True
        set_play_focus(True)
        vm_tick()

    def step_vm() -> None:
        stop_vm()
        if state["vm"] is None:
            prog = check_source(True)
            if not prog:
                return
            state["prog"] = prog
            state["vm"] = UcatVM(prog)
            last_log_idx[0] = 0
        state["vm"].run(1, yield_on_frame=False)
        render_vm_ui()

    def open_file() -> None:
        p = filedialog.askopenfilename(filetypes=[("UCAT files", "*.ucat"), ("All files", "*.*")])
        if p:
            load_file(p)

    def save_file() -> None:
        p = state["file_path"]
        if not p:
            p = filedialog.asksaveasfilename(defaultextension=".ucat", filetypes=[("UCAT files", "*.ucat")])
        if p:
            state["file_path"] = p
            with open(p, "w", encoding="utf-8") as f:
                f.write(editor.get("1.0", "end-1c"))
            check_source(True)

    def load_file(path: str) -> None:
        stop_vm()
        state["file_path"] = path
        with open(path, "r", encoding="utf-8") as f:
            txt = f.read()
        editor.delete("1.0", tk.END)
        editor.insert("1.0", txt)
        refresh_lines()
        check_source(True)

    # Toolbar buttons
    for text, cmd, bg in [
        ("Open", open_file, "#333842"),
        ("Save", save_file, "#333842"),
        ("Check Syntax", lambda: check_source(True), "#2c5f9e"),
        ("Run (F5)", compile_and_run, "#3b6e52"),
        ("Pause", stop_vm, "#7c653b"),
        ("Step", step_vm, "#333842"),
    ]:
        tk.Button(tb, text=text, command=cmd, bg=bg, fg="#fff", padx=8).pack(side=tk.LEFT, padx=3)

    # Control bar below LCD
    tk.Button(ctrl_bar, text="Reset & Run", command=compile_and_run, bg="#3b6e52", fg="#fff").pack(side=tk.LEFT, padx=4)
    tk.Button(ctrl_bar, text="Pause", command=stop_vm, bg="#7c653b", fg="#fff").pack(side=tk.LEFT, padx=4)
    tk.Button(ctrl_bar, text="Focus Editor", command=lambda: (editor.focus_set(), set_play_focus(False)), bg="#333842", fg="#fff").pack(side=tk.RIGHT, padx=4)

    # Keyboard routing when LCD is active
    TK_KEYMAP = {
        "Up": KEYS["up"], "Down": KEYS["down"], "Left": KEYS["left"], "Right": KEYS["right"],
        "Return": KEYS["enter"], "space": KEYS["space"], "Escape": KEYS["esc"],
        "BackSpace": KEYS["clear"], "Delete": KEYS["del"],
        "F1": KEYS["f1"], "F2": KEYS["f2"], "F3": KEYS["f3"], "F4": KEYS["f4"],
        "Shift_L": KEYS["2nd"], "Control_L": KEYS["2nd"],
    }

    def on_key_down(ev) -> Optional[str]:
        if ev.keysym == "F5":
            compile_and_run()
            return "break"
        if not state["play_focus"] or state["vm"] is None:
            return None
        kid = TK_KEYMAP.get(ev.keysym)
        if kid is None and len(ev.keysym) == 1 and (ev.keysym.isalnum()):
            kid = ord(ev.keysym.upper())
        if kid is not None:
            state["vm"].keys[kid] = True
            state["vm"].latched_keys[kid] = True
            return "break"
        return None

    def on_key_up(ev) -> Optional[str]:
        if not state["play_focus"] or state["vm"] is None:
            return None
        kid = TK_KEYMAP.get(ev.keysym)
        if kid is None and len(ev.keysym) == 1 and (ev.keysym.isalnum()):
            kid = ord(ev.keysym.upper())
        if kid is not None:
            state["vm"].keys[kid] = False
            return "break"
        return None

    root.bind_all("<KeyPress>", on_key_down)
    root.bind_all("<KeyRelease>", on_key_up)

    def on_edit(_ev=None) -> None:
        refresh_lines()
        if state["check_job"] is not None:
            root.after_cancel(state["check_job"])
        state["check_job"] = root.after(250, lambda: check_source(True))

    editor.bind("<KeyRelease>", on_edit)

    if default_path and os.path.exists(default_path):
        load_file(default_path)
    else:
        editor.insert("1.0", '_ Write UCAT code here _\nX = V(10) W V(5)\n#screen E(X)\n')
        refresh_lines()
        check_source(True)

    root.mainloop()
    return 0


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def cli_check(path: str, show_asm: bool = False) -> int:
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    try:
        prog = compile_ucat(src)
        print(
            f"PASS: {path} | bytecode={len(prog.code)} bytes, "
            f"labels={len(prog.labels)}, arrays={len(prog.arrays)}, strings={len(prog.string_bytes)} bytes"
        )
        if show_asm:
            print(disassemble_ucat(prog))
        return 0
    except UcatError as e:
        print(f"FAIL: {path}:{e.line}:{e.col}: {e.code}: {e.message}", file=sys.stderr)
        return 1


def cli_watch(path: str) -> int:
    print(f"Watching {path} (Ctrl+C to stop)...")
    last_mtime = -1.0
    try:
        while True:
            try:
                m = os.path.getmtime(path)
            except OSError:
                m = -1.0
            if m != last_mtime and m > 0:
                last_mtime = m
                cli_check(path)
            time.sleep(0.4)
    except KeyboardInterrupt:
        return 0


def cli_run(path: str, max_steps: int) -> int:
    with open(path, "r", encoding="utf-8") as f:
        src = f.read()
    try:
        prog = compile_ucat(src)
    except UcatError as e:
        print(f"COMPILE ERROR: {path}:{e.line}:{e.col}: {e.code}: {e.message}", file=sys.stderr)
        return 1
    vm = UcatVM(prog)
    res = vm.run(max_steps=max_steps, yield_on_frame=False)
    for line in vm.logs:
        print(f"[#screen] {line}")
    for sc in vm.syscalls:
        print(f"[SYSCALL] {sc}")
    print(f"VM status={res} regs={vm.regs} frames={vm.frames} halted={vm.halted}")
    return 0 if res in ("OK", "STEP_LIMIT") else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="UCAT Language Checker & TI-83 CE Simulator")
    parser.add_argument("args", nargs="*", help="[check|watch|run] <file.ucat> or <file.ucat> for GUI")
    parser.add_argument("--asm", action="store_true", help="Print compiled bytecode disassembly in check mode")
    parser.add_argument("--steps", type=int, default=10000, help="Max instructions for CLI run mode")
    parser.add_argument("--self-test", action="store_true", help="Run automated compiler/VM & Snake tests")
    ns = parser.parse_args()

    if ns.self_test:
        return run_self_tests()

    if not ns.args:
        return launch_gui(None)

    cmd = ns.args[0]
    if cmd == "check" and len(ns.args) >= 2:
        return cli_check(ns.args[1], show_asm=ns.asm)
    if cmd == "watch" and len(ns.args) >= 2:
        return cli_watch(ns.args[1])
    if cmd == "run" and len(ns.args) >= 2:
        return cli_run(ns.args[1], ns.steps)
    return launch_gui(cmd)


if __name__ == "__main__":
    raise SystemExit(main())
