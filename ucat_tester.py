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
import datetime
import io
import json
import math
import os
import socket
import struct
import sys
import threading
import time
import urllib.request
import wave
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

try:
    import winsound
except ImportError:
    winsound = None

# ---------------------------------------------------------------------------
# Constants matching ucat.h
# ---------------------------------------------------------------------------

UCAT_MAX_CODE_SIZE = 32768
UCAT_MAX_STRINGS_SIZE = 8192
UCAT_MAX_LABELS = 250
UCAT_MAX_NAME_LEN = 24
UCAT_MAX_ARRAYS = 48
UCAT_MAX_ARRAY_POOL = 16384
UCAT_MAX_ALIASES = 128
UCAT_MAX_ALIAS_LEN = 64
UCAT_STACK_SIZE = 64
UCAT_CALL_STACK_SIZE = 32
UCAT_MAX_TIMERS = 8
UCAT_MAX_NESTING = 16
UCAT_MAX_FUNC_ARGS = 8
UCAT_MAX_FRAME_LOCALS = 12
UCAT_MAX_LOCAL_SLOTS = UCAT_CALL_STACK_SIZE * UCAT_MAX_FRAME_LOCALS
UCAT_MAX_STR_VARS = 16
UCAT_STR_VAR_LEN = 128
UCAT_MAX_FILES = 4
UCAT_TRY_STACK_SIZE = 8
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
OP_SCREEN_TARGET = 0x3E
OP_CLS = 0x3F
OP_SET_RGB = 0x40
OP_WPRINT_STR = 0x41
OP_WPRINT_VAL = 0x42
OP_LINE = 0x43
OP_RECT = 0x44
OP_BOX = 0x45
OP_CIRCLE = 0x46
OP_SOUND = 0x47
OP_MUSIC = 0x48
OP_RAND = 0x49
OP_INPUT_VAL = 0x4A
OP_SET_PACK = 0x4B
OP_SET_FOG = 0x4C
OP_SCARE = 0x4D
OP_SET_FIXED = 0x4E
OP_TO_INT = 0x4F
OP_QMUL = 0x50
OP_QDIV = 0x51
OP_IMUL = 0x52
OP_IDIV = 0x53
OP_ENTER_ARGS = 0x54
OP_LOAD_LOCAL = 0x55
OP_STORE_LOCAL = 0x56
OP_TILEMAP = 0x57
OP_SPRITE2D = 0x58
OP_MML = 0x59
OP_COMM_BUF = 0x5A
OP_DUP = 0x5B
OP_RET_VAL = 0x5C
OP_PUSH_RET = 0x5D
OP_NOT = 0x5E
OP_BITWISE = 0x5F
OP_MATH_EXT = 0x60
OP_STR_LIT = 0x61
OP_STR_OP = 0x62
OP_FMT = 0x63
OP_ARY_UTIL = 0x64
OP_TRY_BEGIN = 0x65
OP_TRY_END = 0x66
OP_SYS_IO = 0x67

UCAT_ERR_CODES = {
    "OK": 0, "UCAT_OK": 0, "UCAT_ERR_INVALID_ARG": 1, "UCAT_ERR_SYNTAX": 2,
    "UCAT_ERR_UNCLOSED_PAREN": 3, "UCAT_ERR_UNMATCHED_PAREN": 4,
    "UCAT_ERR_UNCLOSED_LOOP": 5, "UCAT_ERR_UNMATCHED_LOOP": 6,
    "UCAT_ERR_UNCLOSED_COMMENT": 7, "UCAT_ERR_UNCLOSED_STRING": 8,
    "UCAT_ERR_UNCLOSED_BLOCK": 9, "UCAT_ERR_UNDEFINED_LABEL": 10,
    "UCAT_ERR_DUPLICATE_LABEL": 11, "UCAT_ERR_UNEXPECTED_END": 12,
    "UCAT_ERR_UNDEFINED_ARRAY": 13, "UCAT_ERR_DUPLICATE_ARRAY": 14,
    "UCAT_ERR_BAD_ARRAY_DIM": 15, "UCAT_ERR_CAPACITY": 16,
    "UCAT_ERR_STACK_OVERFLOW": 17, "UCAT_ERR_STACK_UNDERFLOW": 18,
    "UCAT_ERR_CALL_OVERFLOW": 19, "UCAT_ERR_DIV_ZERO": 20,
    "UCAT_ERR_DOMAIN": 21, "UCAT_ERR_ARRAY_OOB": 22,
    "UCAT_ERR_CLEARED_FUNC": 23, "UCAT_ERR_STEP_LIMIT": 24,
    "UCAT_ERR_INVALID_PROGRAM": 25, "UCAT_ERR_IO": 26,
}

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
    OP_SCREEN_TARGET: "OP_SCREEN_TARGET", OP_CLS: "OP_CLS", OP_SET_RGB: "OP_SET_RGB",
    OP_WPRINT_STR: "OP_WPRINT_STR", OP_WPRINT_VAL: "OP_WPRINT_VAL",
    OP_LINE: "OP_LINE", OP_RECT: "OP_RECT", OP_BOX: "OP_BOX", OP_CIRCLE: "OP_CIRCLE",
    OP_SOUND: "OP_SOUND", OP_MUSIC: "OP_MUSIC", OP_RAND: "OP_RAND", OP_INPUT_VAL: "OP_INPUT_VAL",
    OP_SET_PACK: "OP_SET_PACK", OP_SET_FOG: "OP_SET_FOG", OP_SCARE: "OP_SCARE",
    OP_SET_FIXED: "OP_SET_FIXED", OP_TO_INT: "OP_TO_INT",
    OP_QMUL: "OP_QMUL", OP_QDIV: "OP_QDIV", OP_IMUL: "OP_IMUL", OP_IDIV: "OP_IDIV",
    OP_ENTER_ARGS: "OP_ENTER_ARGS", OP_LOAD_LOCAL: "OP_LOAD_LOCAL", OP_STORE_LOCAL: "OP_STORE_LOCAL",
    OP_TILEMAP: "OP_TILEMAP", OP_SPRITE2D: "OP_SPRITE2D",
    OP_MML: "OP_MML", OP_COMM_BUF: "OP_COMM_BUF",
    OP_DUP: "OP_DUP", OP_RET_VAL: "OP_RET_VAL", OP_PUSH_RET: "OP_PUSH_RET", OP_NOT: "OP_NOT",
    OP_BITWISE: "OP_BITWISE", OP_MATH_EXT: "OP_MATH_EXT",
    OP_STR_LIT: "OP_STR_LIT", OP_STR_OP: "OP_STR_OP", OP_FMT: "OP_FMT",
    OP_ARY_UTIL: "OP_ARY_UTIL", OP_TRY_BEGIN: "OP_TRY_BEGIN", OP_TRY_END: "OP_TRY_END",
    OP_SYS_IO: "OP_SYS_IO",
}

REG_N, REG_X, REG_Y, REG_Z = 0, 1, 2, 3

KEYS = {
    "up": 1, "down": 2, "left": 3, "right": 4, "enter": 5, "return": 5, "space": 6,
    "esc": 7, "escape": 7, "back": 8, "backspace": 8, "clear": 9, "2nd": 10, "alpha": 11,
    "mode": 12, "del": 13, "delete": 13,
    "f1": 14, "f2": 15, "f3": 16, "f4": 17,
    "shift": 18, "ctrl": 19, "control": 19, "alt": 20, "tab": 21, "caps": 22, "capslock": 22,
    "f5": 23, "f6": 24, "f7": 25, "f8": 26, "f9": 27, "f10": 28, "f11": 29, "f12": 30,
    "ins": 31, "insert": 31, "home": 32, "end": 33, "pgup": 34, "pageup": 34, "pgdn": 35, "pagedown": 35,
    "click": 36, "mouseleft": 36, "rclick": 37, "mouseright": 37,
    "mclick": 38, "mousemid": 38, "wheelup": 39, "wheeldown": 40,
    "any": 255,
    "plus": ord("+"), "minus": ord("-"), "comma": ord(","), "period": ord("."), "dot": ord("."),
    "slash": ord("/"), "equal": ord("="), "semi": ord(";"),
}

SYSCALLS = {
    "wlan": 1, "gpio": 2, "i2c": 3, "spi": 4, "uart": 5, "adc": 6, "pwm": 7, "ble": 8, "mus": 9
}

COLOR_PRESETS: Dict[str, Tuple[int, int, int]] = {
    "black": (0, 0, 0), "white": (255, 255, 255), "red": (235, 55, 55),
    "green": (48, 209, 88), "blue": (56, 139, 253), "cyan": (56, 189, 248),
    "yellow": (255, 214, 10), "orange": (255, 140, 26), "purple": (168, 85, 247),
    "pink": (247, 120, 186), "magenta": (232, 62, 255), "lime": (126, 231, 135),
    "gold": (242, 204, 96), "gray": (130, 139, 150), "grey": (130, 139, 150),
    "brown": (150, 90, 48), "sky": (96, 178, 255), "navy": (22, 48, 96),
    "crimson": (200, 28, 48), "mint": (88, 240, 180),
}

FONT_5X7: Tuple[Tuple[int, ...], ...] = (
    (0x00, 0x00, 0x00, 0x00, 0x00), (0x00, 0x00, 0x5F, 0x00, 0x00),
    (0x00, 0x07, 0x00, 0x07, 0x00), (0x14, 0x7F, 0x14, 0x7F, 0x14),
    (0x24, 0x2A, 0x7F, 0x2A, 0x12), (0x23, 0x13, 0x08, 0x64, 0x62),
    (0x36, 0x49, 0x55, 0x22, 0x50), (0x00, 0x05, 0x03, 0x00, 0x00),
    (0x00, 0x1C, 0x22, 0x41, 0x00), (0x00, 0x41, 0x22, 0x1C, 0x00),
    (0x14, 0x08, 0x3E, 0x08, 0x14), (0x08, 0x08, 0x3E, 0x08, 0x08),
    (0x00, 0x50, 0x30, 0x00, 0x00), (0x08, 0x08, 0x08, 0x08, 0x08),
    (0x00, 0x60, 0x60, 0x00, 0x00), (0x20, 0x10, 0x08, 0x04, 0x02),
    (0x3E, 0x51, 0x49, 0x45, 0x3E), (0x00, 0x42, 0x7F, 0x40, 0x00),
    (0x42, 0x61, 0x51, 0x49, 0x46), (0x21, 0x41, 0x45, 0x4B, 0x31),
    (0x18, 0x14, 0x12, 0x7F, 0x10), (0x27, 0x45, 0x45, 0x45, 0x39),
    (0x3C, 0x4A, 0x49, 0x49, 0x30), (0x01, 0x71, 0x09, 0x05, 0x03),
    (0x36, 0x49, 0x49, 0x49, 0x36), (0x06, 0x49, 0x49, 0x29, 0x1E),
    (0x00, 0x36, 0x36, 0x00, 0x00), (0x00, 0x56, 0x36, 0x00, 0x00),
    (0x08, 0x14, 0x22, 0x41, 0x00), (0x14, 0x14, 0x14, 0x14, 0x14),
    (0x00, 0x41, 0x22, 0x14, 0x08), (0x02, 0x01, 0x51, 0x09, 0x06),
    (0x32, 0x49, 0x79, 0x41, 0x3E), (0x7E, 0x11, 0x11, 0x11, 0x7E),
    (0x7F, 0x49, 0x49, 0x49, 0x36), (0x3E, 0x41, 0x41, 0x41, 0x22),
    (0x7F, 0x41, 0x41, 0x22, 0x1C), (0x7F, 0x49, 0x49, 0x49, 0x41),
    (0x7F, 0x09, 0x09, 0x09, 0x01), (0x3E, 0x41, 0x49, 0x49, 0x7A),
    (0x7F, 0x08, 0x08, 0x08, 0x7F), (0x00, 0x41, 0x7F, 0x41, 0x00),
    (0x20, 0x40, 0x41, 0x3F, 0x01), (0x7F, 0x08, 0x14, 0x22, 0x41),
    (0x7F, 0x40, 0x40, 0x40, 0x40), (0x7F, 0x02, 0x0C, 0x02, 0x7F),
    (0x7F, 0x04, 0x08, 0x10, 0x7F), (0x3E, 0x41, 0x41, 0x41, 0x3E),
    (0x7F, 0x09, 0x09, 0x09, 0x06), (0x3E, 0x41, 0x51, 0x21, 0x5E),
    (0x7F, 0x09, 0x19, 0x29, 0x46), (0x46, 0x49, 0x49, 0x49, 0x31),
    (0x01, 0x01, 0x7F, 0x01, 0x01), (0x3F, 0x40, 0x40, 0x40, 0x3F),
    (0x1F, 0x20, 0x40, 0x20, 0x1F), (0x3F, 0x40, 0x38, 0x40, 0x3F),
    (0x63, 0x14, 0x08, 0x14, 0x63), (0x07, 0x08, 0x70, 0x08, 0x07),
    (0x61, 0x51, 0x49, 0x45, 0x43), (0x00, 0x7F, 0x41, 0x41, 0x00),
    (0x02, 0x04, 0x08, 0x10, 0x20), (0x00, 0x41, 0x41, 0x7F, 0x00),
    (0x04, 0x02, 0x01, 0x02, 0x04), (0x40, 0x40, 0x40, 0x40, 0x40),
)

HASH_DIRECTIVES = {
    "ARY": "DIR_ARY",
    "De": "DIR_DE",
    "screen": "DIR_SCREEN",
    "screenti83": "DIR_SCREENTI83",
    "screenpc": "DIR_SCREENPC",
    "IUCAT0": "DIR_IUCAT0",
    "IUCAT1": "DIR_IUCAT1",
    "w": "DIR_W",
    "cls": "DIR_CLS",
    "rgb": "DIR_RGB",
    "color": "DIR_COLOR",
    "rect": "DIR_RECT",
    "box": "DIR_BOX",
    "line": "DIR_LINE",
    "circle": "DIR_CIRCLE",
    "disc": "DIR_DISC",
    "sfx": "DIR_SFX",
    "beep": "OP_BEEP_KW",
    "tone": "DIR_TONE",
    "mus": "DIR_MUS",
    "pack": "DIR_PACK",
    "fog": "DIR_FOG",
    "scare": "DIR_SCARE",
    "rand": "DIR_RAND",
    "time": "DIR_TIME",
    "mousex": "DIR_MOUSEX",
    "mousey": "DIR_MOUSEY",
    "lastkey": "DIR_LASTKEY",
    "halt": "DIR_HALT",
    "stop": "DIR_HALT",
    "wait": "DIR_WAIT",
    "fixed": "DIR_FIXED",
    "qmul": "DIR_QMUL",
    "qdiv": "DIR_QDIV",
    "imul": "DIR_IMUL",
    "idiv": "DIR_IDIV",
    "DATA": "DIR_DATA",
    "tilemap": "DIR_TILEMAP",
    "sprite2d": "DIR_SPRITE2D",
    "mml": "DIR_MML",
    "net": "DIR_NET",
    "ser": "DIR_SER",
    "STR": "DIR_STR",
    "STRUCT": "DIR_STRUCT",
    "loc": "DIR_LOC",
    "ENUM": "DIR_ENUM",
    "fopen": "DIR_FOPEN",
    "fread": "DIR_FREAD",
    "fwrite": "DIR_FWRITE",
    "fclose": "DIR_FCLOSE",
    "fexists": "DIR_FEXISTS",
    "fdelete": "DIR_FDELETE",
    "pack8": "DIR_PACK8",
    "pack16": "DIR_PACK16",
    "pack32": "DIR_PACK32",
    "unpack8": "DIR_UNPACK8",
    "unpack16": "DIR_UNPACK16",
    "unpack32": "DIR_UNPACK32",
    "tcp": "DIR_TCP",
    "http": "DIR_HTTP",
    "json": "DIR_JSON",
    "every": "DIR_EVERY",
    "stoptimer": "DIR_STOPTIMER",
    "dt": "DIR_DT",
    "clock": "DIR_CLOCK",
    "argc": "DIR_ARGC",
    "argv": "DIR_ARGV",
    "throw": "DIR_THROW",
}

STMT_TOKS = {
    "EQ_ASSIGN", "DIR_SCREEN", "DIR_SCREENTI83", "DIR_SCREENPC",
    "DIR_ARY", "DIR_DE", "DIR_W", "DIR_CLS", "DIR_RGB", "DIR_COLOR",
    "DIR_RECT", "DIR_BOX", "DIR_LINE", "DIR_CIRCLE", "DIR_DISC",
    "DIR_SFX", "OP_BEEP_KW", "DIR_TONE", "DIR_MUS", "DIR_PACK", "DIR_FOG", "DIR_SCARE", "DIR_HALT", "DIR_WAIT",
    "DIR_FIXED", "DIR_DATA", "DIR_TILEMAP", "DIR_SPRITE2D", "DIR_MML", "DIR_NET", "DIR_SER",
    "DIR_STR", "DIR_STRUCT", "DIR_LOC", "DIR_ENUM", "DIR_EVERY", "DIR_STOPTIMER", "DIR_THROW",
    "KW_CRA", "KW_CR", "KW_DSP", "KW_UH", "KW_UV", "KW_CF", "KW_CL",
    "KW_BG", "KW_RC", "KW_SP", "KW_BL", "KW_U", "KW_UCW", "KW_UWC",
    "KW_J", "KW_O", "KW_IF", "KW_ELS", "KW_ELF", "KW_RUL", "KW_FOR",
    "KW_BRK", "KW_CNT", "KW_SWT", "KW_CAS", "KW_DEF", "KW_RET",
    "KW_TRY", "KW_CATCH", "KW_FILL", "KW_COPY", "KW_SORT",
    "KW_STRCAT", "KW_SUBSTR", "KW_CHR", "KW_TOSTR", "KW_FMT",
    "AT_LABEL",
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
    "Sq": ("KW_SQ", 0), "Fl": ("KW_FL", 0), "Ab": ("KW_AB", 0), "I": ("KW_I", 0),
    "E": ("KW_E", 0), "Ne": ("KW_NE", 0), "St": ("KW_ST", 0), "Bt": ("KW_BT", 0),
    "An": ("KW_AN", 0), "Or": ("KW_OR", 0), "If": ("KW_IF", 0),
    "CRA": ("KW_CRA", 0), "CR": ("KW_CR", 0),
    "DSP": ("KW_DSP", 0), "UH": ("KW_UH", 0), "UV": ("KW_UV", 0), "U": ("KW_U", 0),
    "Cf": ("KW_CF", 0), "Cl": ("KW_CL", 0), "Bg": ("KW_BG", 0),
    "Rc": ("KW_RC", 0), "Sp": ("KW_SP", 0), "Bl": ("KW_BL", 0),
    "UCW": ("KW_UCW", 0), "UWC": ("KW_UWC", 0), "IUC": ("KW_IUC", 0),
    "J": ("KW_J", 0), "O": ("KW_O", 0),
    "Els": ("KW_ELS", 0), "Else": ("KW_ELS", 0),
    "Elf": ("KW_ELF", 0), "Elif": ("KW_ELF", 0),
    "RUL": ("KW_RUL", 0), "For": ("KW_FOR", 0), "Brk": ("KW_BRK", 0), "Cnt": ("KW_CNT", 0),
    "Swt": ("KW_SWT", 0), "Cas": ("KW_CAS", 0), "Def": ("KW_DEF", 0), "Ret": ("KW_RET", 0),
    "NOT": ("KW_NOT", 0), "AND": ("KW_BIT_AND", 0), "OR": ("KW_BIT_OR", 0),
    "NOR": ("KW_BIT_NOR", 0), "XOR": ("KW_BIT_XOR", 0), "SHL": ("KW_SHL", 0), "SHR": ("KW_SHR", 0),
    "BNT": ("KW_BNT", 0),
    "Pw": ("KW_PW", 0), "As": ("KW_AS", 0), "Ac": ("KW_AC", 0), "At": ("KW_AT", 0),
    "At2": ("KW_AT2", 0), "Ln": ("KW_LN", 0), "Lg": ("KW_LG", 0), "Ex": ("KW_EX", 0),
    "RND": ("KW_RND", 0), "CEL": ("KW_CEL", 0), "SGN": ("KW_SGN", 0),
    "MIN": ("KW_MIN", 0), "MAX": ("KW_MAX", 0), "CLP": ("KW_CLP", 0), "LRP": ("KW_LRP", 0),
    "TRY": ("KW_TRY", 0), "CATCH": ("KW_CATCH", 0),
    "STRCAT": ("KW_STRCAT", 0), "STRLEN": ("KW_STRLEN", 0), "SUBSTR": ("KW_SUBSTR", 0),
    "STRFIND": ("KW_STRFIND", 0), "STRCMP": ("KW_STRCMP", 0), "CHR": ("KW_CHR", 0), "ORD": ("KW_ORD", 0),
    "TOSTR": ("KW_TOSTR", 0), "TONUM": ("KW_TONUM", 0), "FMT": ("KW_FMT", 0), "INPUT": ("KW_INPUT", 0),
    "FILL": ("KW_FILL", 0), "COPY": ("KW_COPY", 0), "LENGTH": ("KW_LENGTH", 0),
    "FIND": ("KW_FIND", 0), "SORT": ("KW_SORT", 0),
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
    def __init__(self, src: str, aliases: Optional[Dict[str, str]] = None, defines: Optional[set] = None):
        self.src = src
        self.n = len(src)
        self.pos = 0
        self.line = 1
        self.col = 1
        self.aliases = aliases if aliases is not None else {}
        self.exp: List[List] = []  # [str, len, pos]
        self.defines = set(defines) if defines is not None else {"UCAT", "PYTHON", "PC", "COLOR", "SILICON"}
        self.pp_stack: List[List[bool]] = []  # [active, taken]

    def clone(self) -> "Lexer":
        lx = Lexer(self.src, self.aliases, self.defines)
        lx.pos, lx.line, lx.col = self.pos, self.line, self.col
        lx.exp = [list(f) for f in self.exp]
        lx.pp_stack = [list(b) for b in self.pp_stack]
        return lx

    def _eval_pp_cond(self, line: int, col: int, invert_default: bool = False) -> bool:
        while self.pos < self.n and self.src[self.pos] in (" ", "\t"):
            self.advance()
        inv = invert_default
        if self.src[self.pos:self.pos + 3] == "NOT" and (self.pos + 3 == self.n or not is_ident_cont(self.src[self.pos + 3])):
            self.advance(); self.advance(); self.advance()
            inv = not inv
            while self.pos < self.n and self.src[self.pos] in (" ", "\t"):
                self.advance()
        if self.pos >= self.n or not is_alpha(self.src[self.pos]):
            raise UcatError("UCAT_ERR_SYNTAX", line, col, "Expected symbol name in conditional directive")
        s0 = self.pos
        while self.pos < self.n and is_ident_cont(self.src[self.pos]):
            self.advance()
        has = self.src[s0:self.pos] in self.defines
        return (not has) if inv else has

    def _skip_inactive_pp(self, start_line: int, start_col: int) -> None:
        nest = 0
        while self.pos < self.n:
            c = self.peek()
            if is_alpha(c):
                while self.pos < self.n and is_ident_cont(self.peek()):
                    self.advance()
                continue
            if c == "_":
                self.advance()
                while self.pos < self.n and self.peek() != "_":
                    self.advance()
                if self.pos < self.n:
                    self.advance()
                continue
            if c == '"':
                self.advance()
                while self.pos < self.n:
                    sc = self.advance()
                    if sc == "\\" and self.pos < self.n:
                        self.advance()
                        continue
                    if sc == '"':
                        break
                continue
            if c == "#":
                dl, dc = self.line, self.col
                self.advance()
                if self.pos < self.n and is_alpha(self.peek()):
                    s0 = self.pos
                    while self.pos < self.n and is_ident_cont(self.peek()):
                        self.advance()
                    dn = self.src[s0:self.pos]
                    if dn in ("if", "ifdef", "ifndef"):
                        nest += 1
                    elif dn == "endif":
                        if nest == 0:
                            self.pp_stack.pop()
                            return
                        nest -= 1
                    elif nest == 0 and dn == "else":
                        top = self.pp_stack[-1]
                        if not top[1]:
                            top[0], top[1] = True, True
                            return
                    elif nest == 0 and dn == "elif":
                        top = self.pp_stack[-1]
                        ok = self._eval_pp_cond(dl, dc)
                        if not top[1] and ok:
                            top[0], top[1] = True, True
                            return
                continue
            self.advance()
        raise UcatError("UCAT_ERR_SYNTAX", start_line, start_col, "Unclosed '#if' directive missing '#endif'")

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
                if self.pp_stack and not self.exp:
                    raise UcatError("UCAT_ERR_SYNTAX", line, col, "Unclosed '#if' missing '#endif'")
                return Token("EOF", off, 0, line, col)

            c = self.peek()
            if c == "." and not (off + 1 < n and is_digit(s[off + 1])):
                self.advance()
                return Token("DOT", off, 1, line, col, ".")
            single = {
                "(": "LPAREN", ")": "RPAREN", "[": "LBRACK", "]": "RBRACK",
                "{": "LBRACE", "}": "RBRACE",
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
                    if not self.exp:
                        if ident == "define":
                            while self.pos < self.n and self.src[self.pos] in (" ", "\t"):
                                self.advance()
                            if self.pos >= self.n or not is_alpha(self.src[self.pos]):
                                raise UcatError("UCAT_ERR_SYNTAX", line, col, "Expected symbol after #define")
                            d0 = self.pos
                            while self.pos < self.n and is_ident_cont(self.src[self.pos]):
                                self.advance()
                            self.defines.add(self.src[d0:self.pos])
                            continue
                        if ident == "undef":
                            while self.pos < self.n and self.src[self.pos] in (" ", "\t"):
                                self.advance()
                            if self.pos >= self.n or not is_alpha(self.src[self.pos]):
                                raise UcatError("UCAT_ERR_SYNTAX", line, col, "Expected symbol after #undef")
                            d0 = self.pos
                            while self.pos < self.n and is_ident_cont(self.src[self.pos]):
                                self.advance()
                            self.defines.discard(self.src[d0:self.pos])
                            continue
                        if ident in ("if", "ifdef", "ifndef"):
                            ok = self._eval_pp_cond(line, col, invert_default=(ident == "ifndef"))
                            self.pp_stack.append([ok, ok])
                            if not ok:
                                self._skip_inactive_pp(line, col)
                            continue
                        if ident in ("elif", "else"):
                            if not self.pp_stack:
                                raise UcatError("UCAT_ERR_SYNTAX", line, col, f"Unexpected '#{ident}' without '#if'")
                            if ident == "elif":
                                self._eval_pp_cond(line, col)
                            self.pp_stack[-1][0] = False
                            self._skip_inactive_pp(line, col)
                            continue
                        if ident == "endif":
                            if not self.pp_stack:
                                raise UcatError("UCAT_ERR_SYNTAX", line, col, "Unexpected '#endif' without '#if'")
                            self.pp_stack.pop()
                            continue
                    if ident in HASH_DIRECTIVES:
                        return Token(HASH_DIRECTIVES[ident], off, pend - off, line, col, f"#{ident}")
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
    argc: int = 0
    params: List[str] = field(default_factory=list)


@dataclass
class ArrayInfo:
    name: str
    base: int
    dim_x: int
    dim_y: int
    size: int
    init_data: List[float] = field(default_factory=list)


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
    def __init__(self, src: str, defines: Optional[set] = None):
        self.src = src
        self.defines = set(defines) if defines is not None else None
        self.prog = UcatProgram()
        self.aliases: Dict[str, str] = {}
        self.lex = Lexer(src, self.aliases, self.defines)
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
        self.top_locals: List[str] = []
        self.str_names: List[str] = []
        self.structs: Dict[str, List[str]] = {}
        self.ary_struct: Dict[int, Optional[str]] = {}
        self.enums: Dict[str, Dict[str, float]] = {}
        self.unqual_enums: Dict[str, float] = {}
        self.loop_ctx: List[Dict] = []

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

    def find_active_local(self, name: str) -> int:
        if 0 <= self.active_func_id < len(self.prog.labels):
            params = self.prog.labels[self.active_func_id].params
            for idx, pname in enumerate(params):
                if pname == name:
                    return idx
            return -1
        for idx, pname in enumerate(self.top_locals):
            if pname == name:
                return idx
        return -1

    def find_str_var(self, name: str) -> int:
        for i, sn in enumerate(self.str_names):
            if sn == name:
                return i
        return -1

    def _emit_fmt_op(self, sub: int, arg: int, soff: int) -> None:
        self.emit_u8(OP_FMT)
        self.emit_u8(sub)
        self.emit_u8(arg)
        self.emit_u16(soff)

    @staticmethod
    def _has_fmt_braces(s: str) -> bool:
        i = 0
        n = len(s)
        while i < n:
            if s[i] == "\\" and i + 1 < n:
                if s[i + 1] == "{":
                    return True
                i += 2
                continue
            if s[i] == "{":
                k = i + 1
                while k < n and s[k] in " \t\r\n":
                    k += 1
                if (k < n and s[k] == '"') or (k + 1 < n and s[k] == "\\" and s[k + 1] == '"'):
                    i += 1
                    continue
                return True
            i += 1
        return False

    @staticmethod
    def _unescape_str(s: str) -> str:
        out: List[str] = []
        i = 0
        while i < len(s):
            if s[i] == "\\" and i + 1 < len(s):
                e = s[i + 1]
                out.append({
                    "n": "\n", "r": "\r", "t": "\t", "\\": "\\", '"': '"', "{": "\x01"
                }.get(e, e))
                i += 2
            else:
                out.append(s[i])
                i += 1
        return "".join(out)

    def _emit_fmt_string(self, raw: str, unescape: bool, line: int, col: int) -> None:
        txt = self._unescape_str(raw) if unescape else raw
        self._emit_fmt_op(0, 0, 0)
        lit: List[str] = []
        i = 0
        n = len(txt)
        while i < n:
            ch = txt[i]
            if ch == "\x01":
                lit.append("{")
                i += 1
                continue
            if ch == "{" and i + 1 < n and txt[i + 1] == "{":
                lit.append("{")
                i += 2
                continue
            if ch == "{":
                k = i + 1
                while k < n and txt[k] in " \t\r\n":
                    k += 1
                if k < n and txt[k] == '"':
                    lit.append("{")
                    i += 1
                    continue
                if lit:
                    self._emit_fmt_op(1, 0, self.add_string("".join(lit), False))
                    lit.clear()
                i += 1
                es = i
                bd = 1
                while i < n and bd > 0:
                    if txt[i] == "{":
                        bd += 1
                    elif txt[i] == "}":
                        bd -= 1
                        if bd == 0:
                            break
                    i += 1
                if bd != 0:
                    raise UcatError("UCAT_ERR_SYNTAX", line, col, "Unclosed '{' in formatted string")
                inner = txt[es:i].strip()
                i += 1
                if not inner:
                    raise UcatError("UCAT_ERR_SYNTAX", line, col, "Empty '{}' placeholder")
                sid = self.find_str_var(inner)
                if sid >= 0:
                    self._emit_fmt_op(3, sid, 0)
                else:
                    saved = (self.lex.clone(), self.cur, self.next_tok)
                    self.lex = Lexer(inner, self.aliases, saved[0].defines)
                    self.next_tok = None
                    self.advance()
                    self.parse_expr(False, 1)
                    if self.cur.type != "EOF":
                        self.lex, self.cur, self.next_tok = saved
                        raise UcatError("UCAT_ERR_SYNTAX", line, col, f"Bad expression in format {{{inner}}}")
                    self.lex, self.cur, self.next_tok = saved
                    self._emit_fmt_op(2, 0, 0)
                continue
            if ch == "}" and i + 1 < n and txt[i + 1] == "}":
                lit.append("}")
                i += 2
                continue
            lit.append(ch)
            i += 1
        if lit:
            self._emit_fmt_op(1, 0, self.add_string("".join(lit), False))

    def _parse_str_ident(self) -> int:
        if self.cur.type != "IDENT":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected #STR variable")
        sid = self.find_str_var(self.cur.text)
        if sid < 0:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Undeclared #STR {self.cur.text!r}")
        self.advance()
        return sid

    def _parse_str_or_fmt_arg(self) -> int:
        if self.cur.type == "IDENT":
            sid = self.find_str_var(self.cur.text)
            if sid >= 0:
                self.advance()
                return sid
        if self.cur.type == "STRING":
            self._emit_fmt_string(self.cur.text, True, self.cur.line, self.cur.col)
            self.advance()
            return 0xFF
        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected string literal or #STR variable")

    def _parse_ary_ident(self) -> int:
        if self.cur.type != "IDENT":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected array identifier")
        aid = self.find_array(self.cur.text)
        if aid < 0:
            raise UcatError("UCAT_ERR_UNDEFINED_ARRAY", self.cur.line, self.cur.col, f"Undeclared array {self.cur.text!r}")
        self.advance()
        return aid

    def _parse_lvalue(self, depth: int) -> Tuple[str, int, int, int]:
        if self.cur.type == "REG":
            reg = self.cur.sub
            self.advance()
            return ("reg", reg, 0, -1)
        if self.cur.type != "IDENT":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected variable identifier")
        nl, nc, name = self.cur.line, self.cur.col, self.cur.text
        self.advance()
        if self.cur.type not in ("LBRACK", "DOT"):
            lid = self.find_active_local(name)
            if lid >= 0:
                return ("loc", lid, 0, -1)
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Unknown variable {name!r}")
        aid = self.find_array(name)
        if aid < 0:
            raise UcatError("UCAT_ERR_UNDEFINED_ARRAY", nl, nc, f"Undeclared array {name!r}")
        kind = "ary1d"
        const_iy = -1
        if self.cur.type == "LBRACK":
            lb = self.cur
            self.advance()
            self.parse_expr(False, depth + 1)
            if self.cur.type == "COMMA":
                kind = "ary2d"
                self.advance()
                self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lb.line, lb.col, "Unclosed '['")
            self.expect("RBRACK", "UCAT_ERR_SYNTAX", "Expected ']'")
        else:
            self.emit_u8(OP_PUSH_0)
        if self.cur.type == "DOT":
            sname = self.ary_struct.get(aid)
            if not sname or sname not in self.structs:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "'.field' requires #ARY ... as StructName")
            self.advance()
            if self.cur.type != "IDENT" or self.cur.text not in self.structs[sname]:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Unknown struct field")
            const_iy = self.structs[sname].index(self.cur.text)
            kind = "ary2d"
            self.advance()
        return (kind, aid, 0, const_iy)

    def _emit_load_lval(self, lv: Tuple[str, int, int, int]) -> None:
        kind, lid, _, ciy = lv
        if kind == "reg":
            self.emit_u8(OP_LOAD_N + lid)
        elif kind == "loc":
            self.emit_u8(OP_LOAD_LOCAL); self.emit_u8(lid)
        else:
            if ciy >= 0:
                self.emit_push_num(float(ciy))
            self.emit_u8(OP_ARY_LOAD2D if kind == "ary2d" else OP_ARY_LOAD); self.emit_u8(lid)

    def _emit_store_lval(self, lv: Tuple[str, int, int, int]) -> None:
        kind, lid, _, _ = lv
        if kind == "reg":
            self.emit_u8(OP_STORE_N + lid)
        elif kind == "loc":
            self.emit_u8(OP_STORE_LOCAL); self.emit_u8(lid)
        else:
            self.emit_u8(OP_ARY_STORE2D if kind == "ary2d" else OP_ARY_STORE); self.emit_u8(lid)

    def _loop_push(self, can_cont: bool, cont_pc: int) -> None:
        if len(self.loop_ctx) >= UCAT_MAX_NESTING:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Loop nesting exceeded")
        self.loop_ctx.append({"can_cont": can_cont, "cont_pc": cont_pc, "brk": [], "cont": []})

    def _loop_patch_cont(self, target_pc: int) -> None:
        if not self.loop_ctx or not self.emit:
            return
        ctx = self.loop_ctx[-1]
        for pc_off in ctx["cont"]:
            struct.pack_into("<H", self.prog.code, pc_off, target_pc)
        ctx["cont"].clear()

    def _loop_pop_patch_brk(self, end_pc: int) -> None:
        if not self.loop_ctx:
            return
        ctx = self.loop_ctx.pop()
        if self.emit:
            for pc_off in ctx["brk"]:
                struct.pack_into("<H", self.prog.code, pc_off, end_pc)

    def is_loop_scope_open(self) -> bool:
        nxt = self.peek_next()
        scan = self.lex.clone()
        scan.exp = []
        scan.pos = nxt.offset + nxt.length
        scan.line = nxt.line
        scan.col = nxt.col + nxt.length
        depth = 2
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
                            "KW_SHL", "KW_SHR", "KW_BIT_AND", "KW_BIT_OR", "KW_BIT_NOR", "KW_BIT_XOR",
                            "KW_E", "KW_NE", "KW_ST", "KW_BT", "KW_AN", "KW_OR"
                        ):
                            return False
                        return True
                    return False
            elif t.type in STMT_TOKS:
                return True
        return False

    def is_cond_block_paren(self) -> bool:
        scan = self.lex.clone()
        try:
            t = scan.next_token()
        except UcatError:
            return False
        if t.type in STMT_TOKS or t.type in ("RPAREN", "AT_END"):
            return True
        pdepth = 1
        while pdepth > 0:
            if t.type == "EOF":
                return False
            if t.type == "LPAREN":
                pdepth += 1
            elif t.type == "RPAREN":
                pdepth -= 1
                if pdepth == 0:
                    break
            elif t.type in STMT_TOKS:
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
        while self.lex.pos < self.lex.n and not is_space(self.lex.peek()) and self.lex.peek() != ")":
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
        if len(kname) == 1 and 33 <= ord(kname) <= 126:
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
            if self.cur.type == "DOT":
                self.advance()
                if self.cur.type != "IDENT":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected member name after '.'")
                mname = self.cur.text
                if name in self.enums:
                    if mname not in self.enums[name]:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Unknown enum member {name}.{mname}")
                    self.advance()
                    self.emit_push_num(self.enums[name][mname])
                    return
                aid = self.find_array(name)
                if aid >= 0 and self.ary_struct.get(aid) in self.structs:
                    fields = self.structs[self.ary_struct[aid]]
                    if mname not in fields:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Unknown struct field {mname}")
                    self.advance()
                    self.emit_u8(OP_PUSH_0)
                    self.emit_push_num(float(fields.index(mname)))
                    self.emit_u8(OP_ARY_LOAD2D)
                    self.emit_u8(aid)
                    return
                raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Unknown struct or enum {name!r}")
            if self.cur.type != "LBRACK":
                loc_id = self.find_active_local(name)
                if loc_id >= 0:
                    self.emit_u8(OP_LOAD_LOCAL)
                    self.emit_u8(loc_id)
                    return
                if name in self.unqual_enums:
                    self.emit_push_num(self.unqual_enums[name])
                    return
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
            if self.cur.type == "DOT":
                sname = self.ary_struct.get(aid)
                if is_2d or not sname or sname not in self.structs:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "'.field' requires #ARY ... as Struct")
                self.advance()
                if self.cur.type != "IDENT" or self.cur.text not in self.structs[sname]:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Unknown struct field")
                self.emit_push_num(float(self.structs[sname].index(self.cur.text)))
                is_2d = True
                self.advance()
            self.emit_u8(OP_ARY_LOAD2D if is_2d else OP_ARY_LOAD)
            self.emit_u8(aid)
        elif t == "KW_J":
            self.parse_jump_target(False, expr_call=True)
        elif t in (
            "KW_NOT", "KW_BNT", "KW_PW", "KW_AS", "KW_AC", "KW_AT", "KW_AT2",
            "KW_LN", "KW_LG", "KW_EX", "KW_RND", "KW_CEL", "KW_SGN",
            "KW_MIN", "KW_MAX", "KW_CLP", "KW_LRP",
            "KW_STRCAT", "KW_STRLEN", "KW_SUBSTR", "KW_STRFIND", "KW_STRCMP",
            "KW_CHR", "KW_ORD", "KW_TOSTR", "KW_TONUM", "KW_FMT", "KW_INPUT",
            "KW_FILL", "KW_COPY", "KW_LENGTH", "KW_FIND", "KW_SORT",
            "DIR_FOPEN", "DIR_FREAD", "DIR_FWRITE", "DIR_FCLOSE", "DIR_FEXISTS", "DIR_FDELETE",
            "DIR_PACK8", "DIR_PACK16", "DIR_PACK32", "DIR_UNPACK8", "DIR_UNPACK16", "DIR_UNPACK32",
            "DIR_TCP", "DIR_HTTP", "DIR_JSON", "DIR_EVERY", "DIR_STOPTIMER", "DIR_DT",
            "DIR_CLOCK", "DIR_ARGC", "DIR_ARGV", "DIR_THROW",
        ):
            self._parse_v7_call_expr(depth)
        elif t == "KW_IUC":
            key = self.parse_iuc_key()
            self.emit_u8(OP_KEY)
            self.emit_u8(key)
        elif t == "DIR_RAND":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #rand")
            if self.cur.type == "RPAREN":
                self.emit_u8(OP_PUSH_0)
            else:
                self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #rand")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #rand()")
            self.emit_u8(OP_RAND)
        elif t in ("DIR_TIME", "DIR_MOUSEX", "DIR_MOUSEY", "DIR_LASTKEY"):
            kind = {"DIR_TIME": 0, "DIR_MOUSEX": 1, "DIR_MOUSEY": 2, "DIR_LASTKEY": 3}[t]
            self.advance()
            if self.cur.type == "LPAREN":
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_INPUT_VAL)
            self.emit_u8(kind)
        elif t in ("KW_SI", "KW_CO", "KW_TA", "KW_SQ", "KW_FL", "KW_AB", "KW_I", "KW_R"):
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
                "KW_I": OP_TO_INT,
            }[t]
            self.emit_u8(op)
        elif t in ("DIR_QMUL", "DIR_QDIV", "DIR_IMUL", "DIR_IDIV"):
            op = {"DIR_QMUL": OP_QMUL, "DIR_QDIV": OP_QDIV, "DIR_IMUL": OP_IMUL, "DIR_IDIV": OP_IDIV}[t]
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after fixed/int op")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in fixed/int op")
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' between arguments")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in fixed/int op")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after arguments")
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

    def _parse_v7_call_expr(self, depth: int) -> None:
        t = self.cur.type
        if t in ("DIR_DT", "DIR_ARGC"):
            sub = 12 if t == "DIR_DT" else 14
            self.advance()
            if self.cur.type == "LPAREN":
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_SYS_IO); self.emit_u8(sub); self.emit_u8(0); self.emit_u8(0)
            return

        if t in ("KW_NOT", "KW_BNT", "KW_AS", "KW_AC", "KW_AT", "KW_LN", "KW_LG", "KW_EX", "KW_RND", "KW_CEL", "KW_SGN"):
            self.advance()
            if self.cur.type == "LPAREN":
                lp = self.cur
                self.advance()
                self.parse_expr(False, depth + 1)
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            else:
                self.parse_primary(depth + 1)
            if t == "KW_NOT":
                self.emit_u8(OP_NOT); return
            if t == "KW_BNT":
                self.emit_u8(OP_BITWISE); self.emit_u8(6); return
            msub = {"KW_AS": 1, "KW_AC": 2, "KW_AT": 3, "KW_LN": 5, "KW_LG": 6, "KW_EX": 7, "KW_RND": 8, "KW_CEL": 9, "KW_SGN": 10}[t]
            self.emit_u8(OP_MATH_EXT); self.emit_u8(msub); return

        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", f"Expected '(' after {t}")

        if t in ("KW_PW", "KW_AT2", "KW_MIN", "KW_MAX", "KW_CLP", "KW_LRP"):
            nreq = 3 if t in ("KW_CLP", "KW_LRP") else 2
            for ai in range(nreq):
                if ai > 0:
                    self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
                self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            msub = {"KW_PW": 0, "KW_AT2": 4, "KW_MIN": 11, "KW_MAX": 12, "KW_CLP": 13, "KW_LRP": 14}[t]
            self.emit_u8(OP_MATH_EXT); self.emit_u8(msub); return

        if t in ("KW_STRCAT", "KW_STRLEN", "KW_SUBSTR", "KW_STRFIND", "KW_STRCMP", "KW_CHR", "KW_ORD", "KW_TOSTR", "KW_TONUM", "KW_FMT", "KW_INPUT"):
            a_sid = self._parse_str_ident()
            b_sid = 0
            sub = 2
            if t == "KW_STRCAT":
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
                if self.cur.type == "STRING" and not self._has_fmt_braces(self.cur.text):
                    soff = self.add_string(self.cur.text, True)
                    self.advance()
                    self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
                    self.emit_u8(OP_STR_LIT); self.emit_u8(1); self.emit_u8(a_sid); self.emit_u16(soff)
                    return
                b_sid = self._parse_str_or_fmt_arg()
                sub = 1
            elif t == "KW_SUBSTR":
                sub = 3
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); b_sid = self._parse_str_ident()
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            elif t in ("KW_STRFIND", "KW_STRCMP"):
                sub = 4 if t == "KW_STRFIND" else 5
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); b_sid = self._parse_str_or_fmt_arg()
            elif t in ("KW_CHR", "KW_ORD", "KW_TOSTR"):
                sub = {"KW_CHR": 6, "KW_ORD": 7, "KW_TOSTR": 8}[t]
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            elif t == "KW_TONUM":
                sub = 9
            elif t == "KW_FMT":
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
                if self.cur.type != "STRING":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected format string")
                self._emit_fmt_string(self.cur.text, True, self.cur.line, self.cur.col)
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
                self._emit_fmt_op(6, a_sid, 0)
                return
            elif t == "KW_INPUT":
                sub = 12
                if self.cur.type == "COMMA":
                    self.advance()
                    b_sid = self._parse_str_or_fmt_arg()
                    sub = 13
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_STR_OP); self.emit_u8(sub); self.emit_u8(a_sid); self.emit_u8(b_sid); return

        if t in ("KW_FILL", "KW_COPY", "KW_LENGTH", "KW_FIND", "KW_SORT"):
            if t == "KW_LENGTH" and self.cur.type == "IDENT" and self.find_str_var(self.cur.text) >= 0:
                sid = self._parse_str_ident()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
                self.emit_u8(OP_STR_OP); self.emit_u8(2); self.emit_u8(sid); self.emit_u8(0); return
            aid0 = self._parse_ary_ident()
            aid1 = 0
            sub = {"KW_FILL": 0, "KW_COPY": 1, "KW_LENGTH": 2, "KW_FIND": 3, "KW_SORT": 4}[t]
            if t in ("KW_FILL", "KW_FIND"):
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            elif t == "KW_COPY":
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); aid1 = self._parse_ary_ident()
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_ARY_UTIL); self.emit_u8(sub); self.emit_u8(aid0); self.emit_u8(aid1); return

        ssub, arg0, arg1 = 0, 0, 0
        if t == "DIR_FOPEN":
            ssub = 0
            self.parse_expr(False, depth + 1)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); arg0 = self._parse_str_or_fmt_arg()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
            if self.cur.type == "STRING" and self.cur.text:
                mtxt = self.cur.text
                bin_f = 4 if len(mtxt) > 1 and "b" in mtxt else 0
                plus_f = 1 if "+" in mtxt else 0
                base_m = 1 if mtxt[0] == "w" else (2 if mtxt[0] == "a" else (3 if plus_f else 0))
                arg1 = base_m + bin_f
                self.advance()
            else:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected file mode string")
        elif t in ("DIR_FREAD", "DIR_FWRITE"):
            ssub = 1 if t == "DIR_FREAD" else 2
            self.parse_expr(False, depth + 1); self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
            if self.cur.type == "IDENT" and self.find_str_var(self.cur.text) >= 0:
                arg0, arg1 = self._parse_str_ident(), 1
            else:
                arg0, arg1 = self._parse_ary_ident(), 0
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
        elif t in ("DIR_FCLOSE", "DIR_CLOCK", "DIR_THROW"):
            ssub = {"DIR_FCLOSE": 3, "DIR_CLOCK": 13, "DIR_THROW": 16}[t]
            self.parse_expr(False, depth + 1)
        elif t in ("DIR_FEXISTS", "DIR_FDELETE"):
            ssub = 4 if t == "DIR_FEXISTS" else 5
            arg0 = self._parse_str_or_fmt_arg()
        elif t in ("DIR_PACK8", "DIR_PACK16", "DIR_PACK32"):
            ssub, arg1 = 6, {"DIR_PACK8": 1, "DIR_PACK16": 2, "DIR_PACK32": 4}[t]
            arg0 = self._parse_ary_ident()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
        elif t in ("DIR_UNPACK8", "DIR_UNPACK16", "DIR_UNPACK32"):
            ssub, arg1 = 7, {"DIR_UNPACK8": 1, "DIR_UNPACK16": 2, "DIR_UNPACK32": 4}[t]
            arg0 = self._parse_ary_ident()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
        elif t == "DIR_TCP":
            ssub = 8
            self.parse_expr(False, depth + 1); self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
            if self.cur.type == "IDENT" and self.find_str_var(self.cur.text) >= 0:
                arg0, arg1 = self._parse_str_ident(), 1
            else:
                arg0, arg1 = self._parse_ary_ident(), 0
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); self.parse_expr(False, depth + 1)
        elif t == "DIR_HTTP":
            ssub = 9
            self.parse_expr(False, depth + 1)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); arg0 = self._parse_str_or_fmt_arg()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); arg1 = self._parse_str_ident()
        elif t == "DIR_JSON":
            ssub = 10
            arg0 = self._parse_str_ident()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); ksid = self._parse_str_or_fmt_arg()
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); arg1 = self._parse_str_ident()
            if ksid != 0xFF:
                self._emit_fmt_op(0, 0, 0); self._emit_fmt_op(3, ksid, 0)
        elif t in ("DIR_EVERY", "DIR_STOPTIMER"):
            ssub = 11
            arg1 = 0 if t == "DIR_EVERY" else 1
            if t == "DIR_EVERY":
                self.parse_expr(False, depth + 1); self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','")
            if self.cur.type == "KW_J":
                self.advance()
                lname, lnl, lnc = self.parse_paren_ident()
                lid = self.find_label(lname) if self.emit else 0
                if self.emit and lid < 0:
                    raise UcatError("UCAT_ERR_UNDEFINED_LABEL", lnl, lnc, f"Undefined @{lname}")
                arg0 = lid
            elif self.cur.type == "IDENT":
                lid = self.find_label(self.cur.text) if self.emit else 0
                if self.emit and lid < 0:
                    raise UcatError("UCAT_ERR_UNDEFINED_LABEL", self.cur.line, self.cur.col, f"Undefined @{self.cur.text}")
                arg0 = lid
                self.advance()
            else:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected timer @label name")
        elif t == "DIR_ARGV":
            ssub = 15
            self.parse_expr(False, depth + 1)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ','"); arg0 = self._parse_str_ident()
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
        self.emit_u8(OP_SYS_IO); self.emit_u8(ssub); self.emit_u8(arg0); self.emit_u8(arg1)

    def parse_shift_tail(self, depth: int) -> None:
        while self.cur.type in ("KW_SHL", "KW_SHR"):
            sub = 4 if self.cur.type == "KW_SHL" else 5
            self.advance(); self.parse_primary(depth); self.parse_mul_tail(depth); self.parse_add_tail(depth)
            self.emit_u8(OP_BITWISE); self.emit_u8(sub)

    def parse_bit_tail(self, depth: int) -> None:
        while self.cur.type in ("KW_BIT_AND", "KW_BIT_OR", "KW_BIT_NOR", "KW_BIT_XOR"):
            sub = {"KW_BIT_AND": 0, "KW_BIT_OR": 1, "KW_BIT_NOR": 2, "KW_BIT_XOR": 3}[self.cur.type]
            self.advance(); self.parse_primary(depth); self.parse_mul_tail(depth); self.parse_add_tail(depth); self.parse_shift_tail(depth)
            self.emit_u8(OP_BITWISE); self.emit_u8(sub)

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
            self.parse_shift_tail(depth)
            self.parse_bit_tail(depth)
            self.emit_u8(op)
            had_cmp = True

    def parse_and_tail(self, stmt_top: bool, depth: int) -> None:
        while self.cur.type == "KW_AN":
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.parse_add_tail(depth)
            self.parse_shift_tail(depth)
            self.parse_bit_tail(depth)
            self.parse_cmp_tail(stmt_top, depth)
            self.emit_u8(OP_AND)

    def parse_or_tail(self, stmt_top: bool, depth: int) -> None:
        while self.cur.type == "KW_OR":
            self.advance()
            self.parse_primary(depth)
            self.parse_mul_tail(depth)
            self.parse_add_tail(depth)
            self.parse_shift_tail(depth)
            self.parse_bit_tail(depth)
            self.parse_cmp_tail(stmt_top, depth)
            self.parse_and_tail(stmt_top, depth)
            self.emit_u8(OP_OR)

    def parse_expr(self, stmt_top: bool, depth: int) -> None:
        self.parse_primary(depth)
        self.parse_mul_tail(depth)
        self.parse_add_tail(depth)
        self.parse_shift_tail(depth)
        self.parse_bit_tail(depth)
        self.parse_cmp_tail(stmt_top, depth)
        self.parse_and_tail(stmt_top, depth)
        self.parse_or_tail(stmt_top, depth)

    def parse_jump_target(self, is_uwc: bool, expr_call: bool = False) -> None:
        self.expect("KW_J", "UCAT_ERR_SYNTAX", "Expected 'J'")
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after 'J'")
        sp, sl, sc = self.cur.offset + self.cur.length, self.cur.line, self.cur.col + self.cur.length
        self.rewind(sp, sl, sc)
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        if self.lex.pos < self.lex.n and self.lex.peek() == "@":
            self.lex.advance()
        nl, nc = self.lex.line, self.lex.col
        ns = self.lex.pos
        while self.lex.pos < self.lex.n and is_ident_cont(self.lex.peek()):
            self.lex.advance()
        name = self.src[ns:self.lex.pos]
        if not name:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, "Expected target label in J()")
        if len(name) >= UCAT_MAX_NAME_LEN:
            raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Label name too long in J()")
        while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
            self.lex.advance()
        if self.lex.pos >= self.lex.n:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", sl, sc, "Unclosed '(' in J()")
        argc = 0
        if self.lex.peek() == "(":
            al, ac = self.lex.line, self.lex.col
            self.lex.advance()
            self.advance()
            if self.cur.type != "RPAREN":
                while True:
                    if argc >= UCAT_MAX_FUNC_ARGS:
                        raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Too many arguments in J(func(...))")
                    self.parse_expr(False, 0)
                    argc += 1
                    if self.cur.type == "COMMA":
                        self.advance()
                    else:
                        break
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", al, ac, "Unclosed '(' in J(func(...))")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after call arguments")
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", sl, sc, "Unclosed '(' in J()")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected closing ')' of J()")
        elif self.lex.peek() == ")":
            self.lex.advance()
            self.advance()
        else:
            raise UcatError("UCAT_ERR_SYNTAX", self.lex.line, self.lex.col, "Expected '(' or ')' in J()")

        if not self.emit:
            if expr_call:
                self.emit_u8(OP_PUSH_RET)
            return
        lid = self.find_label(name)
        if lid < 0:
            raise UcatError("UCAT_ERR_UNDEFINED_LABEL", nl, nc, f"Undefined label @{name} in J()")
        lbl = self.prog.labels[lid]
        if argc != lbl.argc:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Expected {lbl.argc} args for @{name}, got {argc}")
        if (argc > 0 or expr_call) and (not lbl.is_func or is_uwc):
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Parameterized/expr call J({name}()) requires @name ... @end")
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
        if expr_call:
            self.emit_u8(OP_PUSH_RET)

    def _parse_screen_body(self, lp: Token, is_w: bool) -> None:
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
                raise UcatError("UCAT_ERR_UNCLOSED_STRING", ql, qc, "Unclosed string literal")
            raw = self.src[ss:self.lex.pos - 1]
            while self.lex.pos < self.lex.n and is_space(self.lex.peek()):
                self.lex.advance()
            if self.lex.pos >= self.lex.n or self.lex.peek() != ")":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Expected ')' after string")
            self.lex.advance()
            if self._has_fmt_braces(raw):
                after_lex = self.lex.clone()
                self._emit_fmt_string(raw, True, ql, qc)
                self.lex = after_lex
                self._emit_fmt_op(5 if is_w else 4, 0, 0)
                self.advance()
                return
            soff = self.add_string(raw, True)
            self.emit_u8(OP_WPRINT_STR if is_w else OP_PRINT_STR)
            if is_w:
                self.emit_u8(0)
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
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '('")
        raw = self.src[rs:self.lex.pos - 1].rstrip()
        if raw in ("N", "X", "Y", "Z"):
            reg = {"N": REG_N, "X": REG_X, "Y": REG_Y, "Z": REG_Z}[raw]
            if is_w:
                self.emit_u8(OP_LOAD_N + reg)
                self.emit_u8(OP_WPRINT_VAL)
                self.emit_u8(0)
            else:
                self.emit_u8(OP_PRINT_VAR)
                self.emit_u8(reg)
            self.advance()
            return
        str_sid = self.find_str_var(raw)
        if str_sid >= 0:
            self.emit_u8(OP_STR_OP)
            self.emit_u8(11 if is_w else 10)
            self.emit_u8(str_sid)
            self.emit_u8(0)
            self.advance()
            return
        if ("[" in raw and raw.endswith("]")) or "." in raw:
            pfx = raw[:raw.index("[")] if "[" in raw else raw[:raw.index(".")]
            if self.find_array(pfx) >= 0 or pfx in self.enums:
                saved = self.lex.clone()
                self.rewind(rs, lp.line, lp.col)
                self.lex.n = rs + len(raw)
                self.advance()
                self.parse_primary(0)
                if self.cur.type != "EOF":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad array/struct expression in print")
                self.lex = saved
                self.next_tok = None
                self.emit_u8(OP_WPRINT_VAL if is_w else OP_PRINT_VAL)
                if is_w:
                    self.emit_u8(0)
                self.advance()
                return
        if raw in self.aliases:
            saved = self.lex.clone()
            self.lex = Lexer(self.aliases[raw], self.aliases, saved.defines)
            self.next_tok = None
            self.advance()
            self.parse_expr(False, 0)
            if self.cur.type != "EOF":
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad alias expression in print")
            self.lex = saved
            self.next_tok = None
            self.emit_u8(OP_WPRINT_VAL if is_w else OP_PRINT_VAL)
            if is_w:
                self.emit_u8(0)
            self.advance()
            return
        loc_id = self.find_active_local(raw)
        if loc_id >= 0:
            self.emit_u8(OP_LOAD_LOCAL)
            self.emit_u8(loc_id)
            self.emit_u8(OP_WPRINT_VAL if is_w else OP_PRINT_VAL)
            if is_w:
                self.emit_u8(0)
            self.advance()
            return
        soff = self.add_string(raw, False)
        self.emit_u8(OP_WPRINT_STR if is_w else OP_PRINT_STR)
        if is_w:
            self.emit_u8(0)
        self.emit_u16(soff)
        self.advance()

    def parse_screen(self, target: int = 3) -> None:
        self.advance()  # #screen / #screenti83 / #screenpc
        self.expect("KW_E", "UCAT_ERR_SYNTAX", "Expected 'E' after #screen")
        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after #screen E")
        if target != 3:
            self.emit_u8(OP_SCREEN_TARGET)
            self.emit_u8(target)
        lp = self.cur
        self.rewind(lp.offset + lp.length, lp.line, lp.col + lp.length)
        self._parse_screen_body(lp, is_w=False)

    def parse_w_cmd(self, depth: int) -> None:
        self.advance()  # #w
        if self.cur.type == "KW_E":
            self.advance()
            if self.cur.type != "LPAREN":
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after #w E")
            lp = self.cur
            self.rewind(lp.offset + lp.length, lp.line, lp.col + lp.length)
            self._parse_screen_body(lp, is_w=True)
            return

        if self.cur.type != "LPAREN":
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' after #w")
        lp = self.cur
        lp_pos = lp.offset + lp.length
        scan = lp_pos
        pd = 1
        in_q = False
        commas = 0
        while scan < len(self.src) and pd > 0:
            c = self.src[scan]
            scan += 1
            if in_q:
                if c == "\\" and scan < len(self.src):
                    scan += 1
                elif c == '"':
                    in_q = False
            else:
                if c == '"':
                    in_q = True
                elif c == "(":
                    pd += 1
                elif c == ")":
                    pd -= 1
                elif c == "," and pd == 1:
                    commas += 1
        if pd != 0:
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #w()")
        if commas == 0:
            self.rewind(lp_pos, lp.line, lp.col + lp.length)
            self._parse_screen_body(lp, is_w=True)
            return
        if commas != 2:
            raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "Expected #w(text) or #w(x, y, text_or_expr)")
        self.rewind(lp_pos, lp.line, lp.col + lp.length)
        self.advance()
        self.parse_expr(False, depth + 1)
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after x in #w()")
        self.parse_expr(False, depth + 1)
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after y in #w()")
        if self.cur.type == "STRING":
            if self._has_fmt_braces(self.cur.text):
                self._emit_fmt_string(self.cur.text, True, self.cur.line, self.cur.col)
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #w(x, y, \"text\")")
                self._emit_fmt_op(5, 1, 0)
                return
            soff = self.add_string(self.cur.text, True)
            self.advance()
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #w(x, y, \"text\")")
            self.emit_u8(OP_WPRINT_STR)
            self.emit_u8(1)
            self.emit_u16(soff)
        elif self.cur.type == "IDENT" and self.find_str_var(self.cur.text) >= 0:
            wsid = self.find_str_var(self.cur.text)
            self.advance()
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #w(x, y, str)")
            self.emit_u8(OP_STR_OP); self.emit_u8(11); self.emit_u8(wsid); self.emit_u8(1)
        else:
            self.parse_expr(False, depth + 1)
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #w(x, y, expr)")
            self.emit_u8(OP_WPRINT_VAL)
            self.emit_u8(1)

    def parse_color_cmd(self, depth: int) -> None:
        self.advance()  # #color
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #color")
        if self.cur.type == "IDENT" and self.peek_next().type == "RPAREN":
            cname = self.cur.text.lower()
            if cname not in COLOR_PRESETS:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Unknown color name {self.cur.text!r}")
            r, g, b = COLOR_PRESETS[cname]
            self.advance()
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after color name")
            for cval in (r, g, b):
                self.emit_push_num(float(cval))
            self.emit_u8(OP_SET_RGB)
            return
        for i in range(3):
            self.parse_expr(False, depth + 1)
            if i < 2:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #color")
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' between #color RGB values")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #color")
        self.emit_u8(OP_SET_RGB)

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
        dx, dy = 1, 1
        sname: Optional[str] = None
        if self.cur.type == "IDENT" and self.cur.text == "as":
            self.advance()
            if self.cur.type != "IDENT" or self.cur.text not in self.structs:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected valid #STRUCT name after 'as'")
            sname = self.cur.text
            dy = len(self.structs[sname])
            self.advance()
        else:
            if self.cur.type != "REG" or self.cur.sub != REG_X:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected 'X=' or 'as Struct' after #ARY(name)")
            self.advance(); self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '='")
            dx = self.parse_ary_dim()
            if self.cur.type == "COMMA":
                self.advance()
            if self.cur.type == "IDENT" and self.cur.text == "as":
                self.advance()
                if self.cur.type != "IDENT" or self.cur.text not in self.structs:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected valid #STRUCT name after 'as'")
                sname = self.cur.text
                dy = len(self.structs[sname])
                self.advance()
            else:
                if self.cur.type != "REG" or self.cur.sub != REG_Y:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected 'Y=' or 'as Struct'")
                self.advance(); self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '='")
                dy = self.parse_ary_dim()
        if self.pass_num == 1:
            if self.find_array(name) >= 0:
                raise UcatError("UCAT_ERR_DUPLICATE_ARRAY", nl, nc, f"Duplicate #ARY({name})")
            if len(self.prog.arrays) >= UCAT_MAX_ARRAYS or dx * dy > UCAT_MAX_ARRAY_POOL - self.prog.array_pool_used:
                raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Array capacity exceeded")
            aid = len(self.prog.arrays)
            self.prog.arrays.append(ArrayInfo(name, self.prog.array_pool_used, dx, dy, dx * dy))
            self.ary_struct[aid] = sname
            self.prog.array_pool_used += dx * dy

    def _parse_paren_block(self, depth: int, msg: str = "Unclosed '('") -> None:
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '('")
        while self.cur.type != "RPAREN":
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, msg)
            self.parse_statement(depth + 1)
        self.advance()

    def _parse_if_tail(self, jz_patch: int, depth: int) -> None:
        end_patches: List[int] = []
        while self.cur.type in ("KW_ELF", "KW_ELS"):
            self.emit_u8(OP_JMP)
            end_patches.append(len(self.prog.code))
            self.emit_u16(0)
            if self.emit and jz_patch != UCAT_INVALID_PC:
                struct.pack_into("<H", self.prog.code, jz_patch, len(self.prog.code))
            if self.cur.type == "KW_ELF":
                self.advance()
                lp = self.cur
                self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after Elf")
                self.parse_expr(False, depth + 1)
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in Elf")
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after Elf condition")
                self.emit_u8(OP_JZ)
                jz_patch = len(self.prog.code)
                self.emit_u16(0)
                self._parse_paren_block(depth, "Unclosed '(' in Elf block")
            else:
                self.advance()
                jz_patch = UCAT_INVALID_PC
                self._parse_paren_block(depth, "Unclosed '(' in Els block")
                break
        if self.emit:
            if jz_patch != UCAT_INVALID_PC:
                struct.pack_into("<H", self.prog.code, jz_patch, len(self.prog.code))
            for ep in end_patches:
                struct.pack_into("<H", self.prog.code, ep, len(self.prog.code))

    def parse_cond_suffix(self, depth: int) -> None:
        self.advance()  # E or If
        if self.cur.type == "KW_J":
            self.emit_u8(OP_JZ)
            jz_patch = len(self.prog.code)
            self.emit_u16(0)
            self.parse_jump_target(False)
            if self.emit:
                struct.pack_into("<H", self.prog.code, jz_patch, len(self.prog.code))
            return
        if self.cur.type == "LPAREN":
            self.emit_u8(OP_JZ)
            jz_patch = len(self.prog.code)
            self.emit_u16(0)
            self._parse_paren_block(depth, "Unclosed '(' in E()/If() block")
            self._parse_if_tail(jz_patch, depth)
            return
        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '(' or 'J()' after 'E'/'If'")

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

    def parse_data_decl(self) -> None:
        self.advance()  # #DATA
        name, nl, nc = self.parse_paren_ident()
        if name in KEYWORDS:
            raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Cannot name #DATA table after reserved keyword {name!r}")
        has_dims = False
        dx, dy = 0, 1
        if self.cur.type == "REG" and self.cur.sub == REG_X:
            has_dims = True
            self.advance()
            self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '=' after X in #DATA")
            dx = self.parse_ary_dim()
            if self.cur.type == "COMMA":
                self.advance()
            if self.cur.type == "REG" and self.cur.sub == REG_Y:
                self.advance()
                self.expect("EQ_ASSIGN", "UCAT_ERR_SYNTAX", "Expected '=' after Y in #DATA")
                dy = self.parse_ary_dim()
        lb = self.cur
        self.expect("LBRACE", "UCAT_ERR_SYNTAX", "Expected '{' for #DATA values")
        vals: List[float] = []
        while self.cur.type != "RBRACE":
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lb.line, lb.col, "Unclosed '{' in #DATA")
            if self.cur.type == "KW_V":
                v = self.parse_v_literal()
            else:
                sign = 1.0
                if self.cur.type == "MINUS":
                    sign = -1.0
                    self.advance()
                if self.cur.type != "NUM":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected numeric literal in #DATA { ... }")
                v = f32(sign * self.cur.num_val)
                self.advance()
            vals.append(v)
            if self.cur.type == "COMMA":
                self.advance()
        self.advance()  # consume '}'
        if not vals:
            raise UcatError("UCAT_ERR_BAD_ARRAY_DIM", lb.line, lb.col, "#DATA table cannot be empty")
        if not has_dims:
            dx, dy = len(vals), 1
        total = dx * dy
        if len(vals) > total:
            raise UcatError("UCAT_ERR_CAPACITY", lb.line, lb.col, "More #DATA values than declared array dimensions")
        if self.pass_num == 1:
            if self.find_array(name) >= 0:
                raise UcatError("UCAT_ERR_DUPLICATE_ARRAY", nl, nc, f"Duplicate #DATA/#ARY({name})")
            if len(self.prog.arrays) >= UCAT_MAX_ARRAYS or total > UCAT_MAX_ARRAY_POOL - self.prog.array_pool_used:
                raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Array capacity exceeded")
            self.prog.arrays.append(ArrayInfo(name, self.prog.array_pool_used, dx, dy, total, init_data=vals))
            self.prog.array_pool_used += total

    def _parse_fixed_cmd(self, depth: int) -> None:
        self.advance()  # #fixed
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #fixed")
        if self.cur.type == "IDENT" and self.peek_next().type == "RPAREN":
            word = self.cur.text.lower()
            if word in ("on", "true", "yes"):
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #fixed")
                self.emit_u8(OP_PUSH_1)
                self.emit_u8(OP_SET_FIXED)
                return
            if word in ("off", "false", "no"):
                self.advance()
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #fixed")
                self.emit_u8(OP_PUSH_0)
                self.emit_u8(OP_SET_FIXED)
                return
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected on/off or numeric expression in #fixed()")
        self.parse_expr(False, depth + 1)
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #fixed")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #fixed")
        self.emit_u8(OP_SET_FIXED)

    def _parse_tilemap_cmd(self, depth: int) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #tilemap")
        map_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after map array in #tilemap")
        tiles_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after tiles array in #tilemap")
        for i in range(4):
            self.parse_expr(False, depth + 1)
            if i < 3:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #tilemap")
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' in #tilemap")
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #tilemap")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #tilemap")
        self.emit_u8(OP_TILEMAP)
        self.emit_u8(map_id)
        self.emit_u8(tiles_id)

    def _parse_sprite2d_cmd(self, depth: int) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #sprite2d")
        sheet_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after sheet array in #sprite2d")
        for i in range(5):
            self.parse_expr(False, depth + 1)
            if i < 4:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #sprite2d")
                self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' in #sprite2d")
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #sprite2d")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #sprite2d")
        self.emit_u8(OP_SPRITE2D)
        self.emit_u8(sheet_id)

    def _parse_mml_cmd(self) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #mml")
        if self.cur.type in ("STRING", "IDENT"):
            soff = self.add_string(self.cur.text, self.cur.type == "STRING")
            self.advance()
        else:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected quoted MML string or 'stop' in #mml()")
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #mml")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after #mml")
        self.emit_u8(OP_MML)
        self.emit_u16(soff)

    def _parse_comm_cmd(self, bus_id: int, depth: int) -> None:
        self.advance()
        lp = self.cur
        self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after comm directive")
        self.parse_expr(False, depth + 1)  # mode
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after mode")
        ary_id = self._parse_ppu_ary_arg()
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after buffer array")
        self.parse_expr(False, depth + 1)  # len_or_port
        self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after count/port")
        self.parse_expr(False, depth + 1)  # ch/flags
        if self.cur.type == "EOF":
            raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in comm directive")
        self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after comm arguments")
        self.emit_u8(OP_COMM_BUF)
        self.emit_u8(bus_id)
        self.emit_u8(ary_id)

    def parse_statement(self, depth: int) -> None:
        if depth >= UCAT_MAX_NESTING:
            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Nesting depth exceeded")
        t = self.cur.type

        if t == "DIR_ARY":
            self.parse_ary_decl()
        elif t == "DIR_DE":
            self.parse_de_decl()
        elif t == "DIR_SCREEN":
            self.parse_screen(3)
        elif t == "DIR_SCREENTI83":
            self.parse_screen(1)
        elif t == "DIR_SCREENPC":
            self.parse_screen(2)
        elif t == "DIR_W":
            self.parse_w_cmd(depth)
        elif t == "DIR_CLS":
            self.advance()
            self.emit_u8(OP_CLS)
        elif t == "DIR_HALT":
            self.advance()
            self.emit_u8(OP_HALT)
        elif t == "DIR_WAIT":
            self._parse_ppu_args(OP_UCW, 1, depth)
        elif t == "DIR_RGB":
            self._parse_ppu_args(OP_SET_RGB, 3, depth)
        elif t == "DIR_COLOR":
            self.parse_color_cmd(depth)
        elif t == "DIR_LINE":
            self._parse_ppu_args(OP_LINE, 4, depth)
        elif t == "DIR_RECT":
            self._parse_ppu_args(OP_RECT, 4, depth)
        elif t == "DIR_BOX":
            self._parse_ppu_args(OP_BOX, 4, depth)
        elif t in ("DIR_CIRCLE", "DIR_DISC"):
            filled = 1 if t == "DIR_DISC" else 0
            self._parse_ppu_args(OP_CIRCLE, 3, depth)
            self.emit_u8(filled)
        elif t == "DIR_SFX":
            self._parse_ppu_args(OP_SOUND, 1, depth)
            self.emit_u8(0)
        elif t == "OP_BEEP_KW":
            self._parse_ppu_args(OP_SOUND, 2, depth)
            self.emit_u8(1)
        elif t == "DIR_TONE":
            self._parse_ppu_args(OP_SOUND, 3, depth)
            self.emit_u8(2)
        elif t == "DIR_MUS":
            self._parse_ppu_args(OP_MUSIC, 1, depth)
        elif t == "DIR_PACK":
            self._parse_ppu_args(OP_SET_PACK, 1, depth)
        elif t == "DIR_FOG":
            self._parse_ppu_args(OP_SET_FOG, 4, depth)
        elif t == "DIR_SCARE":
            self._parse_ppu_args(OP_SCARE, 4, depth)
        elif t == "DIR_FIXED":
            self._parse_fixed_cmd(depth)
        elif t == "DIR_DATA":
            self.parse_data_decl()
        elif t == "DIR_TILEMAP":
            self._parse_tilemap_cmd(depth)
        elif t == "DIR_SPRITE2D":
            self._parse_sprite2d_cmd(depth)
        elif t == "DIR_MML":
            self._parse_mml_cmd()
        elif t == "DIR_NET":
            self._parse_comm_cmd(0, depth)
        elif t == "DIR_SER":
            self._parse_comm_cmd(1, depth)
        elif t == "DIR_STR":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #STR")
            if self.cur.type != "IDENT":
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected string variable name")
            nl, nc, sname = self.cur.line, self.cur.col, self.cur.text
            self.advance()
            if self.cur.type == "COMMA":
                self.advance()
                if self.cur.type == "KW_V":
                    self.parse_v_literal()
                elif self.cur.type == "NUM":
                    self.advance()
                else:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected length in #STR")
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #STR")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' in #STR")
            if self.pass_num == 1:
                if sname in self.str_names:
                    raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Duplicate #STR({sname})")
                if len(self.str_names) >= UCAT_MAX_STR_VARS:
                    raise UcatError("UCAT_ERR_CAPACITY", nl, nc, "Exceeded UCAT_MAX_STR_VARS")
                sid = len(self.str_names)
                self.str_names.append(sname)
            else:
                sid = self.find_str_var(sname)
            if self.cur.type == "EQ_ASSIGN":
                self.advance()
                if self.cur.type != "STRING":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected string initializer")
                if self._has_fmt_braces(self.cur.text):
                    self._emit_fmt_string(self.cur.text, True, self.cur.line, self.cur.col)
                    self.advance(); self._emit_fmt_op(6, sid, 0); self.emit_u8(OP_POP)
                else:
                    soff = self.add_string(self.cur.text, True)
                    self.advance()
                    self.emit_u8(OP_STR_LIT); self.emit_u8(0); self.emit_u8(sid); self.emit_u16(soff)
        elif t == "DIR_STRUCT":
            self.advance()
            sname, nl, nc = self.parse_paren_ident()
            lb = self.cur
            self.expect("LBRACE", "UCAT_ERR_SYNTAX", "Expected '{' after #STRUCT")
            fields: List[str] = []
            while self.cur.type != "RBRACE":
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_SYNTAX", lb.line, lb.col, "Unclosed '{' in #STRUCT")
                if self.cur.type != "IDENT":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected field name")
                fields.append(self.cur.text); self.advance()
                if self.cur.type == "COMMA":
                    self.advance()
            if not fields:
                raise UcatError("UCAT_ERR_SYNTAX", lb.line, lb.col, "Empty #STRUCT")
            self.advance()
            if self.pass_num == 1:
                if sname in self.structs:
                    raise UcatError("UCAT_ERR_SYNTAX", nl, nc, f"Duplicate #STRUCT({sname})")
                self.structs[sname] = fields
        elif t == "DIR_ENUM":
            self.advance()
            ename = ""
            if self.cur.type == "LPAREN":
                ename, _, _ = self.parse_paren_ident()
            lb = self.cur
            self.expect("LBRACE", "UCAT_ERR_SYNTAX", "Expected '{' in #ENUM")
            members: Dict[str, float] = {}
            next_v = 0.0
            while self.cur.type != "RBRACE":
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_SYNTAX", lb.line, lb.col, "Unclosed '{' in #ENUM")
                if self.cur.type != "IDENT":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected enum member")
                mname = self.cur.text; self.advance()
                if self.cur.type == "EQ_ASSIGN":
                    self.advance()
                    neg = False
                    if self.cur.type == "MINUS":
                        neg = True; self.advance()
                    if self.cur.type == "KW_V":
                        next_v = self.parse_v_literal()
                    elif self.cur.type == "NUM":
                        next_v = self.cur.num_val; self.advance()
                    else:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected number in #ENUM")
                    if neg:
                        next_v = -next_v
                members[mname] = next_v
                next_v += 1.0
                if self.cur.type == "COMMA":
                    self.advance()
            self.advance()
            if self.pass_num == 1:
                for k, v in members.items():
                    self.unqual_enums.setdefault(k, v)
                if ename:
                    self.enums[ename] = members
        elif t == "DIR_LOC":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after #loc")
            while self.cur.type != "RPAREN":
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in #loc")
                if self.cur.type != "IDENT":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected variable in #loc")
                lname = self.cur.text
                slot = self.find_active_local(lname)
                if self.pass_num == 1 and slot < 0:
                    if 0 <= self.active_func_id < len(self.prog.labels):
                        plist = self.prog.labels[self.active_func_id].params
                        if len(plist) >= UCAT_MAX_FRAME_LOCALS:
                            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Exceeded frame local slots")
                        slot = len(plist); plist.append(lname)
                    else:
                        if len(self.top_locals) >= UCAT_MAX_FRAME_LOCALS:
                            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Exceeded top-level #loc vars")
                        slot = len(self.top_locals); self.top_locals.append(lname)
                self.advance()
                if self.cur.type == "EQ_ASSIGN":
                    self.advance(); self.parse_expr(False, depth + 1)
                    self.emit_u8(OP_STORE_LOCAL); self.emit_u8(slot if slot >= 0 else 0)
                if self.cur.type == "COMMA":
                    self.advance()
                else:
                    break
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' in #loc")
        elif t == "KW_IF":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after If")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in If")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            self.emit_u8(OP_JZ)
            jz_patch = len(self.prog.code); self.emit_u16(0)
            self._parse_paren_block(depth, "Unclosed '(' in If block")
            self._parse_if_tail(jz_patch, depth)
        elif t == "KW_RUL":
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after RUL")
            cstart, cl, cc = self.cur.offset, self.cur.line, self.cur.col
            pd = 1
            while pd > 0:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in RUL")
                if self.cur.type == "LPAREN":
                    pd += 1
                elif self.cur.type == "RPAREN":
                    pd -= 1
                    if pd == 0:
                        break
                self.advance()
            cend = self.cur.offset
            self.advance()
            body_pc = len(self.prog.code)
            self._loop_push(True, UCAT_INVALID_PC)
            self._parse_paren_block(depth, "Unclosed '(' in RUL body")
            self._loop_patch_cont(len(self.prog.code))
            saved = (self.lex.clone(), self.cur, self.next_tok)
            self.rewind(cstart, cl, cc); self.lex.n = cend
            self.advance(); self.parse_expr(False, depth + 1)
            if self.cur.type != "EOF":
                self.lex, self.cur, self.next_tok = saved
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad RUL condition")
            self.lex, self.cur, self.next_tok = saved
            self.emit_u8(OP_JZ); self.emit_u16(body_pc)
            self._loop_pop_patch_brk(len(self.prog.code))
        elif t == "KW_FOR":
            self.advance()
            hl, hc = self.cur.line, self.cur.col
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after For")
            lv = self._parse_lvalue(depth)
            if lv[0] not in ("reg", "loc"):
                raise UcatError("UCAT_ERR_SYNTAX", hl, hc, "Use N/X/Y/Z or #loc variable as For loop counter")
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after For variable")
            self.parse_expr(False, depth + 1)
            self._emit_store_lval(lv)
            self.expect("COMMA", "UCAT_ERR_SYNTAX", "Expected ',' after For start")
            step_neg, has_step = False, False
            end_snap = (self.lex.clone(), self.cur, self.next_tok)
            step_snap = None
            pd = 1
            while pd > 0:
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", hl, hc, "Unclosed '(' in For")
                if self.cur.type == "LPAREN":
                    pd += 1
                elif self.cur.type == "RPAREN":
                    pd -= 1
                    if pd == 0:
                        break
                elif self.cur.type == "COMMA" and pd == 1 and not has_step:
                    has_step = True
                    self.advance()
                    step_snap = (self.lex.clone(), self.cur, self.next_tok)
                    if self.cur.type == "MINUS":
                        step_neg = True
                    continue
                self.advance()
            self.advance()
            hdr_pc = len(self.prog.code)
            self._emit_load_lval(lv)
            saved = (self.lex.clone(), self.cur, self.next_tok)
            self.lex, self.cur, self.next_tok = end_snap[0].clone(), end_snap[1], end_snap[2]
            self.parse_expr(False, depth + 1)
            want_tok = "COMMA" if has_step else "RPAREN"
            if self.cur.type != want_tok:
                self.lex, self.cur, self.next_tok = saved
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad For end expression")
            self.lex, self.cur, self.next_tok = saved
            self.emit_u8(OP_GT if step_neg else OP_LT)
            self.emit_u8(OP_JZ)
            for_exit_patch = len(self.prog.code); self.emit_u16(0)
            self._loop_push(True, UCAT_INVALID_PC)
            self._parse_paren_block(depth, "Unclosed '(' in For body")
            self._loop_patch_cont(len(self.prog.code))
            self._emit_load_lval(lv)
            if has_step and step_snap is not None:
                saved = (self.lex.clone(), self.cur, self.next_tok)
                self.lex, self.cur, self.next_tok = step_snap[0].clone(), step_snap[1], step_snap[2]
                self.parse_expr(False, depth + 1)
                if self.cur.type != "RPAREN":
                    self.lex, self.cur, self.next_tok = saved
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Bad For step expression")
                self.lex, self.cur, self.next_tok = saved
            else:
                self.emit_u8(OP_PUSH_1)
            self.emit_u8(OP_ADD); self._emit_store_lval(lv)
            self.emit_u8(OP_JMP); self.emit_u16(hdr_pc)
            if self.emit:
                struct.pack_into("<H", self.prog.code, for_exit_patch, len(self.prog.code))
            self._loop_pop_patch_brk(len(self.prog.code))
        elif t == "KW_BRK":
            self.advance()
            if not self.loop_ctx:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Brk used outside loop/Swt")
            self.emit_u8(OP_JMP)
            self.loop_ctx[-1]["brk"].append(len(self.prog.code))
            self.emit_u16(0)
        elif t == "KW_CNT":
            self.advance()
            tgt_ctx = next((c for c in reversed(self.loop_ctx) if c["can_cont"]), None)
            if tgt_ctx is None:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Cnt used outside loop")
            self.emit_u8(OP_JMP)
            if tgt_ctx["cont_pc"] != UCAT_INVALID_PC:
                self.emit_u16(tgt_ctx["cont_pc"])
            else:
                tgt_ctx["cont"].append(len(self.prog.code))
                self.emit_u16(0)
        elif t == "KW_SWT":
            self.advance()
            sl, sc = self.cur.line, self.cur.col
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after Swt")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", sl, sc, "Unclosed '(' in Swt")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
            bl, bc = self.cur.line, self.cur.col
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' for Swt body")
            self._loop_push(False, UCAT_INVALID_PC)
            end_patches: List[int] = []
            saw_def = False
            while self.cur.type != "RPAREN":
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", bl, bc, "Unclosed '(' in Swt")
                if self.cur.type == "KW_CAS":
                    if saw_def:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Cas cannot follow Def")
                    self.advance()
                    cl, cc = self.cur.line, self.cur.col
                    self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after Cas")
                    vi = 0
                    while True:
                        self.emit_u8(OP_DUP)
                        self.parse_expr(False, depth + 1)
                        self.emit_u8(OP_EQ)
                        if vi > 0:
                            self.emit_u8(OP_OR)
                        vi += 1
                        if self.cur.type == "COMMA":
                            self.advance()
                        else:
                            break
                    if self.cur.type == "EOF":
                        raise UcatError("UCAT_ERR_UNCLOSED_PAREN", cl, cc, "Unclosed '(' in Cas")
                    self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after Cas value")
                    self.emit_u8(OP_JZ)
                    next_cas = len(self.prog.code); self.emit_u16(0)
                    self.emit_u8(OP_POP)
                    self._parse_paren_block(depth, "Unclosed '(' in Cas block")
                    self.emit_u8(OP_JMP); end_patches.append(len(self.prog.code)); self.emit_u16(0)
                    if self.emit:
                        struct.pack_into("<H", self.prog.code, next_cas, len(self.prog.code))
                elif self.cur.type == "KW_DEF":
                    if saw_def:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Duplicate Def in Swt")
                    saw_def = True
                    self.advance()
                    self.emit_u8(OP_POP)
                    self._parse_paren_block(depth, "Unclosed '(' in Def block")
                else:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected Cas() or Def() inside Swt")
            self.advance()
            if not saw_def:
                self.emit_u8(OP_POP)
            if self.emit:
                for ep in end_patches:
                    struct.pack_into("<H", self.prog.code, ep, len(self.prog.code))
            self._loop_pop_patch_brk(len(self.prog.code))
        elif t == "KW_RET":
            if self.active_func_id < 0 and self.active_isr < 0:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Ret() must be inside @func ... @end")
            self.advance()
            lp = self.cur
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after Ret")
            self.parse_expr(False, depth + 1)
            if self.cur.type == "EOF":
                raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in Ret")
            self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' in Ret")
            self.emit_u8(OP_RET_VAL)
        elif t == "KW_TRY":
            self.advance()
            self.emit_u8(OP_TRY_BEGIN)
            catch_patch = len(self.prog.code); self.emit_u16(0)
            self._parse_paren_block(depth, "Unclosed '(' in TRY")
            self.emit_u8(OP_TRY_END)
            self.emit_u8(OP_JMP); after_catch = len(self.prog.code); self.emit_u16(0)
            if self.emit:
                struct.pack_into("<H", self.prog.code, catch_patch, len(self.prog.code))
            self.expect("KW_CATCH", "UCAT_ERR_SYNTAX", "Expected CATCH after TRY")
            cl, cc = self.cur.line, self.cur.col
            self.expect("LPAREN", "UCAT_ERR_SYNTAX", "Expected '(' after CATCH")
            if self.cur.type == "RPAREN":
                self.emit_u8(OP_POP); self.advance()
            else:
                lv = self._parse_lvalue(depth)
                if lv[0] not in ("reg", "loc"):
                    raise UcatError("UCAT_ERR_SYNTAX", cl, cc, "CATCH variable must be register or #loc")
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", cl, cc, "Unclosed '(' in CATCH")
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')'")
                self._emit_store_lval(lv)
            self._parse_paren_block(depth, "Unclosed '(' in CATCH block")
            if self.emit:
                struct.pack_into("<H", self.prog.code, after_catch, len(self.prog.code))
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
            label_end = self.cur.offset + self.cur.length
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

            if (
                self.cur.type == "LPAREN"
                and self.cur.line == nl
                and self.cur.offset == label_end
                and self.peek_next().type in ("RPAREN", "IDENT")
            ):
                lp = self.cur
                if self.loop_depth > 0 or self.active_isr >= 0:
                    raise UcatError("UCAT_ERR_SYNTAX", lp.line, lp.col, "Parameterized @fn(...) must be top-level")
                self.advance()
                params: List[str] = []
                if self.cur.type != "RPAREN":
                    while True:
                        if self.cur.type != "IDENT":
                            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected parameter identifier")
                        if len(params) >= UCAT_MAX_FUNC_ARGS:
                            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Too many subroutine parameters (max 8)")
                        if len(self.cur.text) >= UCAT_MAX_NAME_LEN:
                            raise UcatError("UCAT_ERR_CAPACITY", self.cur.line, self.cur.col, "Parameter name too long")
                        if self.cur.text in params:
                            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Duplicate parameter {self.cur.text!r}")
                        params.append(self.cur.text)
                        self.advance()
                        if self.cur.type == "COMMA":
                            self.advance()
                        else:
                            break
                if self.cur.type == "EOF":
                    raise UcatError("UCAT_ERR_UNCLOSED_PAREN", lp.line, lp.col, "Unclosed '(' in @fn()")
                self.expect("RPAREN", "UCAT_ERR_SYNTAX", "Expected ')' after parameters")
                if self.pass_num == 1:
                    self.prog.labels[lid].argc = len(params)
                    self.prog.labels[lid].params = params
                    self.prog.labels[lid].is_func = True
                elif params:
                    self.emit_u8(OP_ENTER_ARGS)
                    self.emit_u8(len(params))
            elif self.pass_num == 2 and self.prog.labels[lid].argc > 0:
                self.emit_u8(OP_ENTER_ARGS)
                self.emit_u8(self.prog.labels[lid].argc)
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
            if self.cur.type == "HASH":
                self.advance()
                if self.cur.type != "IDENT":
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected command name after '#'")
                cmd = self.cur.text
            elif self.cur.text.startswith("#") and len(self.cur.text) > 1:
                cmd = self.cur.text[1:]
            else:
                raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected '#' command in O()")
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
            nxt = self.peek_next()
            str_sid = self.find_str_var(name)
            if str_sid >= 0 and nxt.type == "EQ_ASSIGN":
                self.advance(); self.advance()
                if self.cur.type == "STRING":
                    if self._has_fmt_braces(self.cur.text):
                        self._emit_fmt_string(self.cur.text, True, self.cur.line, self.cur.col)
                        self.advance(); self._emit_fmt_op(6, str_sid, 0); self.emit_u8(OP_POP)
                    else:
                        soff = self.add_string(self.cur.text, True)
                        self.advance()
                        self.emit_u8(OP_STR_LIT); self.emit_u8(0); self.emit_u8(str_sid); self.emit_u16(soff)
                elif self.cur.type == "IDENT" and self.find_str_var(self.cur.text) >= 0:
                    rsid = self.find_str_var(self.cur.text); self.advance()
                    self.emit_u8(OP_STR_OP); self.emit_u8(0); self.emit_u8(str_sid); self.emit_u8(rsid)
                else:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Expected string after '='")
                return
            loc_id = self.find_active_local(name)
            if loc_id >= 0 and nxt.type not in ("LBRACK", "DOT"):
                if nxt.type == "EQ_ASSIGN":
                    self.advance()
                    self.advance()
                    self.parse_expr(False, depth + 1)
                    self.emit_u8(OP_STORE_LOCAL)
                    self.emit_u8(loc_id)
                else:
                    self.parse_expr(True, depth + 1)
                    if self.cur.type in ("KW_E", "KW_IF"):
                        self.parse_cond_suffix(depth)
                    else:
                        self.emit_u8(OP_POP)
                return
            if nxt.type == "DOT":
                aid0 = self.find_array(name)
                if aid0 >= 0 and self.ary_struct.get(aid0) in self.structs:
                    fields = self.structs[self.ary_struct[aid0]]
                    self.advance(); self.advance()
                    if self.cur.type != "IDENT" or self.cur.text not in fields:
                        raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Unknown struct field")
                    fi = fields.index(self.cur.text); self.advance()
                    self.emit_u8(OP_PUSH_0); self.emit_push_num(float(fi))
                    if self.cur.type == "EQ_ASSIGN":
                        self.advance(); self.parse_expr(False, depth + 1)
                        self.emit_u8(OP_ARY_STORE2D); self.emit_u8(aid0); return
                    self.emit_u8(OP_ARY_LOAD2D); self.emit_u8(aid0)
                    self.parse_mul_tail(depth + 1); self.parse_add_tail(depth + 1)
                    self.parse_shift_tail(depth + 1); self.parse_bit_tail(depth + 1)
                    self.parse_cmp_tail(True, depth + 1); self.parse_and_tail(True, depth + 1); self.parse_or_tail(True, depth + 1)
                    if self.cur.type in ("KW_E", "KW_IF"):
                        self.parse_cond_suffix(depth)
                    else:
                        self.emit_u8(OP_POP)
                    return
                self.parse_expr(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
                else:
                    self.emit_u8(OP_POP)
                return
            if nxt.type != "LBRACK":
                if name in self.unqual_enums:
                    self.parse_expr(True, depth + 1)
                    if self.cur.type in ("KW_E", "KW_IF"):
                        self.parse_cond_suffix(depth)
                    else:
                        self.emit_u8(OP_POP)
                    return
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
            if self.cur.type == "DOT":
                sname = self.ary_struct.get(aid)
                if is_2d or not sname or sname not in self.structs:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "'.field' requires #ARY ... as Struct")
                self.advance()
                if self.cur.type != "IDENT" or self.cur.text not in self.structs[sname]:
                    raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, "Unknown struct field")
                self.emit_push_num(float(self.structs[sname].index(self.cur.text)))
                is_2d = True
                self.advance()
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
                self.parse_shift_tail(depth + 1)
                self.parse_bit_tail(depth + 1)
                self.parse_cmp_tail(True, depth + 1)
                self.parse_and_tail(True, depth + 1)
                self.parse_or_tail(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
                else:
                    self.emit_u8(OP_POP)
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
                self._loop_push(True, loop_start)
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
                self._loop_pop_patch_brk(len(self.prog.code))
            else:
                self.parse_expr(True, depth + 1)
                if self.cur.type in ("KW_E", "KW_IF"):
                    self.parse_cond_suffix(depth)
                else:
                    self.emit_u8(OP_POP)
        elif t == "RPAREN":
            nxt = self.peek_next()
            if nxt.type == "RPAREN" and nxt.offset == self.cur.offset + 1:
                raise UcatError("UCAT_ERR_UNMATCHED_LOOP", self.cur.line, self.cur.col, "Unmatched '))' without '(('")
            raise UcatError("UCAT_ERR_UNMATCHED_PAREN", self.cur.line, self.cur.col, "Unmatched ')'")
        elif t == "RBRACK":
            raise UcatError("UCAT_ERR_UNMATCHED_PAREN", self.cur.line, self.cur.col, "Unmatched ']'")
        elif t in (
            "KW_V", "KW_IUC", "DIR_RAND", "DIR_TIME", "DIR_MOUSEX", "DIR_MOUSEY",
            "DIR_LASTKEY", "KW_SI", "KW_CO", "KW_TA", "KW_SQ", "KW_FL", "KW_AB", "KW_I", "KW_R",
            "DIR_QMUL", "DIR_QDIV", "DIR_IMUL", "DIR_IDIV", "MINUS", "NUM",
            "KW_NOT", "KW_BNT", "KW_PW", "KW_AS", "KW_AC", "KW_AT", "KW_AT2",
            "KW_LN", "KW_LG", "KW_EX", "KW_RND", "KW_CEL", "KW_SGN",
            "KW_MIN", "KW_MAX", "KW_CLP", "KW_LRP",
            "KW_STRCAT", "KW_STRLEN", "KW_SUBSTR", "KW_STRFIND", "KW_STRCMP",
            "KW_CHR", "KW_ORD", "KW_TOSTR", "KW_TONUM", "KW_FMT", "KW_INPUT",
            "KW_FILL", "KW_COPY", "KW_LENGTH", "KW_FIND", "KW_SORT",
            "DIR_FOPEN", "DIR_FREAD", "DIR_FWRITE", "DIR_FCLOSE", "DIR_FEXISTS", "DIR_FDELETE",
            "DIR_PACK8", "DIR_PACK16", "DIR_PACK32", "DIR_UNPACK8", "DIR_UNPACK16", "DIR_UNPACK32",
            "DIR_TCP", "DIR_HTTP", "DIR_JSON", "DIR_EVERY", "DIR_STOPTIMER", "DIR_DT",
            "DIR_CLOCK", "DIR_ARGC", "DIR_ARGV", "DIR_THROW",
        ):
            self.parse_expr(True, depth + 1)
            if self.cur.type in ("KW_E", "KW_IF"):
                self.parse_cond_suffix(depth)
            else:
                self.emit_u8(OP_POP)
        else:
            raise UcatError("UCAT_ERR_SYNTAX", self.cur.line, self.cur.col, f"Unexpected token {t}")

    def compile(self) -> UcatProgram:
        # Pass 1: validate + collect labels/arrays
        self.pass_num, self.emit = 1, False
        self.aliases.clear()
        self.lex = Lexer(self.src, self.aliases, self.defines)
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
        self.loop_ctx.clear()
        self.patches.clear()
        self.aliases.clear()
        self.lex = Lexer(self.src, self.aliases, self.defines)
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


def compile_ucat(src: str, defines: Optional[set] = None) -> UcatProgram:
    return Compiler(src, defines=defines).compile()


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
        elif op in (
            OP_ARY_LOAD, OP_ARY_STORE, OP_ARY_LOAD2D, OP_ARY_STORE2D, OP_CR_BLOCK, OP_KEY, OP_PRINT_VAR,
            OP_SCREEN_TARGET, OP_WPRINT_VAL, OP_CIRCLE, OP_SOUND, OP_INPUT_VAL,
            OP_ENTER_ARGS, OP_LOAD_LOCAL, OP_STORE_LOCAL, OP_SPRITE2D,
            OP_BITWISE, OP_MATH_EXT
        ):
            b = code[npc] if npc < len(code) else 0
            if op == OP_PRINT_VAR:
                arg = " " + ["N", "X", "Y", "Z"][b & 3]
            elif op in (OP_ARY_LOAD, OP_ARY_STORE, OP_ARY_LOAD2D, OP_ARY_STORE2D, OP_SPRITE2D) and b < len(prog.arrays):
                arg = f" {prog.arrays[b].name} (#{b})"
            elif op == OP_CR_BLOCK and b < len(prog.labels):
                arg = f" @{prog.labels[b].name}"
            elif op == OP_SCREEN_TARGET:
                arg = " " + {1: "TI-83", 2: "PC", 3: "BOTH"}.get(b, str(b))
            else:
                arg = f" {b}"
            npc += 1
        elif op in (OP_STR_OP, OP_ARY_UTIL, OP_SYS_IO) and npc + 3 <= len(code):
            arg = f" sub={code[npc]} a={code[npc + 1]} b={code[npc + 2]}"
            npc += 3
        elif op in (OP_STR_LIT, OP_FMT) and npc + 4 <= len(code):
            b0, b1 = code[npc], code[npc + 1]
            u16 = struct.unpack("<H", code[npc + 2:npc + 4])[0]
            arg = f" sub={b0} id={b1} off=0x{u16:04X}"
            npc += 4
        elif op in (OP_TILEMAP, OP_COMM_BUF) and npc + 2 <= len(code):
            b0, b1 = code[npc], code[npc + 1]
            if op == OP_TILEMAP:
                n0 = prog.arrays[b0].name if b0 < len(prog.arrays) else f"#{b0}"
                n1 = prog.arrays[b1].name if b1 < len(prog.arrays) else f"#{b1}"
                arg = f" {n0}, {n1}"
            else:
                bus_lbl = "net" if b0 == 0 else "ser"
                an = prog.arrays[b1].name if b1 < len(prog.arrays) else f"#{b1}"
                arg = f" #{bus_lbl} {an}"
            npc += 2
        elif op == OP_MML and npc + 2 <= len(code):
            u16 = struct.unpack("<H", code[npc:npc + 2])[0]
            end = prog.string_bytes.find(b"\x00", u16)
            s = prog.string_bytes[u16:end].decode("utf-8", errors="replace")
            arg = f" {s!r}"
            npc += 2
        elif op == OP_WPRINT_STR and npc + 3 <= len(code):
            hxy = code[npc]
            u16 = struct.unpack("<H", code[npc + 1:npc + 3])[0]
            end = prog.string_bytes.find(b"\x00", u16)
            s = prog.string_bytes[u16:end].decode("utf-8", errors="replace")
            arg = f" xy={hxy} {s!r}"
            npc += 3
        elif op == OP_RAYCAST and npc + 2 <= len(code):
            mid, zid = code[npc], code[npc + 1]
            mname = prog.arrays[mid].name if mid < len(prog.arrays) else f"#{mid}"
            zname = prog.arrays[zid].name if zid < len(prog.arrays) else f"#{zid}"
            arg = f" {mname}, {zname}"
            npc += 2
        elif op in (OP_JMP, OP_JZ, OP_CALL, OP_UWC_JMP, OP_UWC_CALL, OP_PRINT_STR, OP_TRY_BEGIN):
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

_COMM_LOCK = threading.Lock()
_COMM_QUEUES: Dict[Tuple[int, int], List[List[float]]] = {}


class _UcatCommHub:
    """Thread-safe packet queue + non-blocking UDP localhost/LAN socket bridge for #net/#ser."""

    def __init__(self) -> None:
        self.udp_rx: Dict[int, socket.socket] = {}
        self._udp_tx: Optional[socket.socket] = None

    def io(self, bus: int, mode: int, channel_or_port: int, payload: Optional[List[float]] = None, max_len: int = 0) -> Tuple[int, List[float]]:
        key = (int(bus) & 1, int(channel_or_port))
        port = int(channel_or_port)
        if mode == 0:
            if bus == 0 and 1024 <= port <= 65535 and port not in self.udp_rx:
                try:
                    sk = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                    sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sk.setblocking(False)
                    sk.bind(("127.0.0.1", port))
                    self.udp_rx[port] = sk
                except OSError:
                    pass
            return 1, []
        if mode == 3:
            if bus == 0 and port in self.udp_rx:
                try:
                    self.udp_rx.pop(port).close()
                except Exception:
                    pass
            with _COMM_LOCK:
                _COMM_QUEUES.pop(key, None)
            return 1, []
        if mode == 1:
            vals = list(payload or [])
            with _COMM_LOCK:
                q = _COMM_QUEUES.setdefault(key, [])
                if len(q) >= 64:
                    q.pop(0)
                q.append(vals)
            if bus == 0 and 1024 <= port <= 65535 and vals:
                try:
                    if self._udp_tx is None:
                        self._udp_tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                        self._udp_tx.setblocking(False)
                    pkt = struct.pack(f"<H{len(vals)}f", len(vals), *vals)
                    self._udp_tx.sendto(pkt, ("127.0.0.1", port))
                except OSError:
                    pass
            return len(vals), []
        if mode == 2:
            if bus == 0 and port in self.udp_rx:
                try:
                    data, _ = self.udp_rx[port].recvfrom(4096)
                    if len(data) >= 2:
                        cnt = struct.unpack_from("<H", data, 0)[0]
                        avail = min(cnt, max(0, max_len), (len(data) - 2) // 4)
                        vals = list(struct.unpack_from(f"<{avail}f", data, 2)) if avail > 0 else []
                        # Drain duplicate local queue packet if we sent to ourselves on loopback
                        with _COMM_LOCK:
                            lq = _COMM_QUEUES.get(key)
                            if lq:
                                lq.pop(0)
                        return avail, vals
                except (BlockingIOError, OSError):
                    pass
            with _COMM_LOCK:
                q = _COMM_QUEUES.get(key)
                if q:
                    pkt_vals = q.pop(0)
                    take = pkt_vals[:max(0, max_len)]
                    return len(take), take
            return 0, []
        return 0, []

    def close(self) -> None:
        for sk in list(self.udp_rx.values()):
            try:
                sk.close()
            except Exception:
                pass
        self.udp_rx.clear()
        if self._udp_tx is not None:
            try:
                self._udp_tx.close()
            except Exception:
                pass
            self._udp_tx = None


class UcatVM:
    def __init__(self, prog: UcatProgram, hd_mode: bool = False):
        self.prog = prog
        self.regs: List[float] = [0.0, 0.0, 0.0, 0.0]
        self.stack: List[float] = []
        self.call_stack: List[Tuple[int, int]] = []  # (pc, irq_id_plus_1)
        self.pc = 0
        self.last_x = 0
        self.last_y = 0
        self.text_x = 2
        self.text_y = 2
        self.mouse_x = 0
        self.mouse_y = 0
        self.last_key = 0
        self.screen_target = 3
        self.draw_rgb = (255, 255, 255)
        self.pc_rgb_mode = False
        self.rgb_fb = None
        self.display_rgb_fb = None
        self.fb = bytearray((UCAT_DISP_W * UCAT_DISP_H + 7) // 8)
        self.display_fb = bytearray(len(self.fb))
        self.color_mode = False
        self.hd_mode = bool(hd_mode)
        self.draw_color = 4
        self.cfb = None
        self.display_cfb = None
        self._pack = None
        self._hd = None
        self._sp = None
        self._mc = None
        self._np = None
        self._hd_zbuf = None
        self._mc_zbuf = None
        self._mc_tod = 0.22
        self._mc_u = None
        self._mc_v = None
        self._mc_mw = 320
        self._mc_mh = 180
        self._mc_pt_cache = None
        self._mc_pt_step = -1
        self.ppu_pack = 0
        self.fixed_mode = False
        self.mml_active = False
        self.fog_dist = 0.0
        self.fog_rgb = (6, 4, 10)
        self._tiles2d_rgb = None
        self._tiles2d_pal = None
        self._sprites2d_rgb = None
        self._sprites2d_pal = None
        self._sp_floor_id = 0
        self._sp_roof_id = 0
        self._sp_door_tex_cache: Dict[Tuple[int, int], object] = {}
        self._sp_5x7 = {
            ch: [int(b) for b in FONT_5X7[ord(ch) - 32]]
            for ch in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ:- "
        }
        self.cam_zb_ary = 0
        self.cam_px = 0.0
        self.cam_py = 0.0
        self.cam_pa = 0.0
        self.ary_pool: List[float] = [0.0] * UCAT_MAX_ARRAY_POOL
        for a in prog.arrays:
            if a.init_data:
                n_init = min(len(a.init_data), a.size, UCAT_MAX_ARRAY_POOL - a.base)
                self.ary_pool[a.base:a.base + n_init] = a.init_data[:n_init]
        self.locals: List[float] = [0.0] * UCAT_MAX_LOCAL_SLOTS
        self._comm = _UcatCommHub()
        self.timers: List[Dict] = [{"active": False, "fire_ms": 0, "period_ms": 0, "repeat": False, "target_pc": 0, "is_call": False} for _ in range(UCAT_MAX_TIMERS)]
        self.irq_req = [False, False]
        self.irq_active = 0
        self.halted = not prog.valid
        self.last_err = "OK" if prog.valid else "INVALID_PROGRAM"
        self.keys = [False] * 256
        self.latched_keys = [False] * 256
        self.now_ms_fn = lambda: int(time.monotonic() * 1000)
        self.sleep_ms_fn = None
        self.start_ms = self.now_ms_fn()
        self.prev_flush_ms = self.start_ms
        self.frame_dt_ms = 16.0
        self.rng_state = 0x13579BDF
        self.logs: List[str] = []
        self.log_targets: List[int] = []
        self.audio_events: List[Tuple] = []
        self.music_track: Optional[int] = None
        self.syscalls: List[str] = []
        self.frames = 0
        self.wait_remaining_ms = 0
        self.ret_val = 0.0
        self.str_vars: List[str] = [""] * UCAT_MAX_STR_VARS
        self.fmt_buf = ""
        self.input_queue: List[str] = []
        self.input_prompt_fn = None
        self.try_stack: List[Tuple[int, int, int]] = []
        self.cli_args: List[str] = list(sys.argv)
        self._files: Dict[int, object] = {}
        self._vfiles: Dict[str, bytes] = {}
        self._vfile_names: Dict[int, tuple] = {}
        self._tcp_listeners: Dict[int, socket.socket] = {}
        self._tcp_conns: Dict[int, socket.socket] = {}

    def trigger_irq(self, irq: int) -> None:
        if irq in (0, 1):
            self.irq_req[irq] = True

    def close(self) -> None:
        self._comm.close()
        for fp in list(self._files.values()):
            try:
                fp.close()
            except Exception:
                pass
        self._files.clear()
        for sk in list(self._tcp_listeners.values()) + list(self._tcp_conns.values()):
            try:
                sk.close()
            except Exception:
                pass
        self._tcp_listeners.clear()
        self._tcp_conns.clear()

    def push_input(self, line: str) -> None:
        self.input_queue.append(str(line))

    def set_cli_args(self, args: List[str]) -> None:
        self.cli_args = [str(a) for a in args]

    def _trap_or_return(self, err_str: str) -> Optional[str]:
        if self.try_stack:
            catch_pc, saved_sp, saved_csp = self.try_stack.pop()
            del self.stack[saved_sp:]
            del self.call_stack[saved_csp:]
            self.stack.append(float(UCAT_ERR_CODES.get(err_str, 26)))
            self.pc = catch_pc
            self.halted = False
            return None
        self.last_err = err_str
        return err_str

    def _exec_math_ext(self, sub: int) -> Optional[float]:
        try:
            if sub in (0, 4, 11, 12):
                b, a = self.stack.pop(), self.stack.pop()
                if sub == 0:
                    return f32(math.pow(a, b))
                if sub == 4:
                    return f32(math.atan2(a, b))
                return a if (a < b if sub == 11 else a > b) else b
            if sub in (13, 14):
                c, b, a = self.stack.pop(), self.stack.pop(), self.stack.pop()
                if sub == 13:
                    return b if a < b else (c if a > c else a)
                return f32(a + (b - a) * c)
            a = self.stack.pop()
            if sub == 1:
                if a < -1.0001 or a > 1.0001:
                    return None
                return f32(math.asin(max(-1.0, min(1.0, a))))
            if sub == 2:
                if a < -1.0001 or a > 1.0001:
                    return None
                return f32(math.acos(max(-1.0, min(1.0, a))))
            if sub == 3:
                return f32(math.atan(a))
            if sub == 5:
                if a <= 0.0:
                    return None
                return f32(math.log(a))
            if sub == 6:
                if a <= 0.0:
                    return None
                return f32(math.log10(a))
            if sub == 7:
                return f32(math.exp(a))
            if sub == 8:
                return float(math.floor(a + 0.5) if a >= 0.0 else math.ceil(a - 0.5))
            if sub == 9:
                return float(math.ceil(a))
            if sub == 10:
                return 1.0 if a > 0.0 else (-1.0 if a < 0.0 else 0.0)
        except (ValueError, OverflowError):
            return None
        return 0.0

    def _exec_sys_io(self, sub: int, arg0: int, arg1: int) -> Tuple[Optional[str], float]:
        if sub == 0:  # FOPEN
            h = int(self.stack.pop())
            if not (0 <= h < UCAT_MAX_FILES):
                return None, 0.0
            path = self.str_vars[arg0] if arg0 < UCAT_MAX_STR_VARS else self.fmt_buf
            modes = ("r", "w", "a", "r+", "rb", "wb", "ab", "r+b")
            mstr = modes[arg1 & 7]
            if h in self._files:
                try:
                    self._files.pop(h).close()
                except Exception:
                    pass
            self._vfile_names.pop(h, None)
            if path.startswith("appvar:"):
                self._vfile_names[h] = (path, "a" in mstr)
                if "w" in mstr:
                    self._vfiles[path] = b""
                elif path not in self._vfiles:
                    if "r" in mstr and "+" not in mstr:
                        return None, 0.0
                    self._vfiles[path] = b""
                return None, 1.0
            try:
                enc = None if "b" in mstr else "utf-8"
                self._files[h] = open(path, mstr, encoding=enc)
                return None, 1.0
            except OSError:
                return None, 0.0
        if sub == 1:  # FREAD
            cnt, h = int(self.stack.pop()), int(self.stack.pop())
            if not (0 <= h < UCAT_MAX_FILES) or cnt <= 0:
                return None, 0.0
            if h in self._vfile_names:
                vp, _ = self._vfile_names[h]
                raw = self._vfiles.get(vp, b"")[:cnt]
                if arg1 == 1 and arg0 < UCAT_MAX_STR_VARS:
                    self.str_vars[arg0] = raw[:UCAT_STR_VAR_LEN - 1].decode("utf-8", errors="replace")
                    return None, float(len(raw))
                if arg1 == 0 and arg0 < len(self.prog.arrays):
                    ary = self.prog.arrays[arg0]
                    n = min(len(raw), ary.size)
                    for i in range(n):
                        self.ary_pool[ary.base + i] = float(raw[i])
                    return None, float(n)
            if h in self._files:
                try:
                    data = self._files[h].read(cnt)
                    raw = data.encode("utf-8") if isinstance(data, str) else bytes(data)
                    if arg1 == 1 and arg0 < UCAT_MAX_STR_VARS:
                        self.str_vars[arg0] = raw[:UCAT_STR_VAR_LEN - 1].decode("utf-8", errors="replace")
                        return None, float(len(self.str_vars[arg0]))
                    if arg1 == 0 and arg0 < len(self.prog.arrays):
                        ary = self.prog.arrays[arg0]
                        n = min(len(raw), ary.size)
                        for i in range(n):
                            self.ary_pool[ary.base + i] = float(raw[i])
                        return None, float(n)
                except OSError:
                    return None, 0.0
            return None, 0.0
        if sub == 2:  # FWRITE
            cnt, h = int(self.stack.pop()), int(self.stack.pop())
            if not (0 <= h < UCAT_MAX_FILES) or cnt <= 0:
                return None, 0.0
            if arg1 == 1 and arg0 < UCAT_MAX_STR_VARS:
                payload_b = self.str_vars[arg0][:cnt].encode("utf-8")
            elif arg1 == 0 and arg0 < len(self.prog.arrays):
                ary = self.prog.arrays[arg0]
                n = min(cnt, ary.size)
                payload_b = bytes(int(self.ary_pool[ary.base + i]) & 0xFF for i in range(n))
            else:
                return None, 0.0
            if h in self._vfile_names:
                vp, is_app = self._vfile_names[h]
                self._vfiles[vp] = (self._vfiles.get(vp, b"") + payload_b) if is_app else payload_b
                return None, float(len(payload_b))
            if h in self._files:
                fp = self._files[h]
                try:
                    if hasattr(fp, "encoding") and fp.encoding:
                        fp.write(payload_b.decode("utf-8", errors="replace"))
                    else:
                        fp.write(payload_b)
                    fp.flush()
                    return None, float(len(payload_b))
                except OSError:
                    return None, 0.0
            return None, 0.0
        if sub == 3:  # FCLOSE
            h = int(self.stack.pop())
            if h in self._files:
                try:
                    self._files.pop(h).close()
                except Exception:
                    pass
            self._vfile_names.pop(h, None)
            return None, 1.0
        if sub in (4, 5):  # FEXISTS / FDELETE
            path = self.str_vars[arg0] if arg0 < UCAT_MAX_STR_VARS else self.fmt_buf
            if sub == 4:
                if path in self._vfiles or os.path.exists(path):
                    return None, 1.0
                return None, 0.0
            if path in self._vfiles:
                self._vfiles.pop(path, None)
                return None, 1.0
            try:
                if os.path.exists(path):
                    os.remove(path)
                    return None, 1.0
            except OSError:
                pass
            return None, 0.0
        if sub == 6:  # PACK8/16/32
            val, off = int(self.stack.pop()), int(self.stack.pop())
            if arg0 >= len(self.prog.arrays) or off < 0:
                return None, 0.0
            ary = self.prog.arrays[arg0]
            uv = val & 0xFFFFFFFF
            for wi in range(arg1):
                if off + wi >= ary.size:
                    return None, 0.0
                self.ary_pool[ary.base + off + wi] = float((uv >> (8 * wi)) & 0xFF)
            return None, 1.0
        if sub == 7:  # UNPACK8/16/32
            off = int(self.stack.pop())
            if arg0 >= len(self.prog.arrays) or off < 0:
                return None, 0.0
            ary = self.prog.arrays[arg0]
            if off + arg1 > ary.size:
                return None, 0.0
            uv = 0
            for wi in range(arg1):
                uv |= (int(self.ary_pool[ary.base + off + wi]) & 0xFF) << (8 * wi)
            if arg1 == 2 and (uv & 0x8000):
                uv -= 0x10000
            elif arg1 == 4 and (uv & 0x80000000):
                uv -= 0x100000000
            return None, float(uv)
        if sub == 8:  # TCP
            ch, lp, mode = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
            if mode == 0:  # listen(port)
                if lp in self._tcp_listeners:
                    return None, 1.0
                try:
                    sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sk.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    sk.bind(("127.0.0.1", lp))
                    sk.listen(4)
                    sk.setblocking(False)
                    self._tcp_listeners[ch] = sk
                    self.syscalls.append(f"#tcp(listen, ch={ch}, port={lp})")
                    return None, 1.0
                except OSError:
                    return None, 0.0
            if mode == 1:  # connect(port)
                try:
                    sk = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    sk.settimeout(1.0)
                    sk.connect(("127.0.0.1", lp))
                    sk.setblocking(False)
                    self._tcp_conns[ch] = sk
                    return None, 1.0
                except OSError:
                    return None, 0.0
            if mode == 2:  # accept(listen_ch -> new conn at ch=len_or_port or same)
                lsk = self._tcp_listeners.get(ch)
                if lsk is None and ch in self._tcp_listeners:
                    pass
                for srv in ([lsk] if lsk is not None else list(self._tcp_listeners.values())):
                    if srv is None:
                        continue
                    try:
                        conn, _ = srv.accept()
                        conn.setblocking(False)
                        dst_ch = lp if lp > 0 else ch + 1
                        self._tcp_conns[dst_ch] = conn
                        return None, float(dst_ch)
                    except (BlockingIOError, OSError):
                        pass
                return None, 0.0
            if mode == 3:  # send
                sk = self._tcp_conns.get(ch)
                if arg1 == 1 and arg0 < UCAT_MAX_STR_VARS:
                    raw = self.str_vars[arg0][:lp if lp > 0 else UCAT_STR_VAR_LEN].encode("utf-8")
                elif arg1 == 0 and arg0 < len(self.prog.arrays):
                    ary = self.prog.arrays[arg0]
                    n = min(max(0, lp), ary.size)
                    raw = bytes(int(self.ary_pool[ary.base + i]) & 0xFF for i in range(n))
                else:
                    return None, 0.0
                if sk is None:
                    return None, 0.0
                try:
                    sent = sk.send(raw)
                    return None, float(sent)
                except OSError:
                    return None, 0.0
            if mode == 4:  # recv
                sk = self._tcp_conns.get(ch)
                if sk is None:
                    return None, 0.0
                data = b""
                for attempt in range(3):
                    try:
                        data = sk.recv(max(1, min(lp if lp > 0 else UCAT_STR_VAR_LEN, 4096)))
                        break
                    except BlockingIOError:
                        if attempt < 2:
                            time.sleep(0.004)
                    except OSError:
                        break
                if not data:
                    return None, 0.0
                if arg1 == 1 and arg0 < UCAT_MAX_STR_VARS:
                    self.str_vars[arg0] = data[:UCAT_STR_VAR_LEN - 1].decode("utf-8", errors="replace")
                    return None, float(len(self.str_vars[arg0]))
                if arg1 == 0 and arg0 < len(self.prog.arrays):
                    ary = self.prog.arrays[arg0]
                    n = min(len(data), ary.size)
                    for i in range(n):
                        self.ary_pool[ary.base + i] = float(data[i])
                    return None, float(n)
                return None, 0.0
            if mode == 5:  # close
                for dct in (self._tcp_conns, self._tcp_listeners):
                    if ch in dct:
                        try:
                            dct.pop(ch).close()
                        except Exception:
                            pass
                return None, 1.0
            return None, 0.0
        if sub == 9:  # HTTP
            meth = int(self.stack.pop())
            url = self.str_vars[arg0] if arg0 < UCAT_MAX_STR_VARS else self.fmt_buf
            if meth == 2 and arg1 < UCAT_MAX_STR_VARS:  # parse request path
                parts = url.split(" ", 2)
                self.str_vars[arg1] = parts[1][:UCAT_STR_VAR_LEN - 1] if len(parts) >= 2 else "/"
                return None, 200.0
            if meth == 3 and arg1 < UCAT_MAX_STR_VARS:  # build HTTP/1.1 200 reply wrapping url body
                resp = f"HTTP/1.1 200 OK\r\nContent-Length: {len(url)}\r\nConnection: close\r\n\r\n{url}"
                self.str_vars[arg1] = resp[:UCAT_STR_VAR_LEN - 1]
                return None, 200.0
            if url.startswith(("http://", "https://")) and arg1 < UCAT_MAX_STR_VARS:
                try:
                    data = self.str_vars[arg1].encode("utf-8") if meth == 1 else None
                    req = urllib.request.Request(url, data=data, method=("POST" if meth == 1 else "GET"))
                    with urllib.request.urlopen(req, timeout=2.0) as r:
                        body = r.read(UCAT_STR_VAR_LEN - 1).decode("utf-8", errors="replace")
                        self.str_vars[arg1] = body
                        return None, float(r.status)
                except Exception as exc:
                    self.str_vars[arg1] = str(exc)[:UCAT_STR_VAR_LEN - 1]
                    return None, 0.0
            if arg1 < UCAT_MAX_STR_VARS:
                self.str_vars[arg1] = "HTTP/1.1 200 OK\r\n\r\nOK"
            return None, 200.0
        if sub == 10:  # JSON
            if arg0 >= UCAT_MAX_STR_VARS or arg1 >= UCAT_MAX_STR_VARS:
                return None, 0.0
            key = self.fmt_buf
            js = self.str_vars[arg0]
            try:
                obj = json.loads(js)
                if isinstance(obj, dict) and key in obj:
                    val = obj[key]
                    if isinstance(val, bool):
                        self.str_vars[arg1] = "true" if val else "false"
                        return None, 1.0 if val else 0.0
                    if isinstance(val, (int, float)):
                        self.str_vars[arg1] = str(val)[:UCAT_STR_VAR_LEN - 1]
                        return None, f32(float(val))
                    self.str_vars[arg1] = str(val)[:UCAT_STR_VAR_LEN - 1]
                    return None, 1.0
            except Exception:
                pass
            self.str_vars[arg1] = ""
            return None, 0.0
        if sub == 11:  # TIMER_CTRL (#every / #stoptimer)
            if arg0 >= len(self.prog.labels):
                return None, 0.0
            lbl = self.prog.labels[arg0]
            tgt = lbl.start_pc
            if arg1 == 0:
                ms = max(1, int(self.stack.pop()))
                fire = self.now_ms_fn() + ms
                for t in self.timers:
                    if t["active"] and t["target_pc"] == tgt:
                        t["fire_ms"] = fire; t["period_ms"] = ms; t["repeat"] = True
                        return None, 1.0
                for t in self.timers:
                    if not t["active"]:
                        t["active"] = True; t["fire_ms"] = fire; t["period_ms"] = ms
                        t["repeat"] = True; t["target_pc"] = tgt; t["is_call"] = lbl.is_func
                        return None, 1.0
                return "UCAT_ERR_CAPACITY", 0.0
            stopped = False
            for t in self.timers:
                if t["active"] and t["target_pc"] == tgt:
                    t["active"] = False; t["repeat"] = False; stopped = True
            return None, (1.0 if stopped else 0.0)
        if sub == 12:  # DT
            return None, f32(self.frame_dt_ms)
        if sub == 13:  # CLOCK
            part = int(self.stack.pop())
            dt = datetime.datetime.now()
            vals = (dt.year, dt.month, dt.day, dt.hour, dt.minute, dt.second, int(dt.timestamp()) & 0xFFFFFF)
            return None, float(vals[part]) if 0 <= part < len(vals) else 0.0
        if sub == 14:  # ARGC
            return None, float(len(self.cli_args))
        if sub == 15:  # ARGV
            idx = int(self.stack.pop())
            if arg0 >= UCAT_MAX_STR_VARS:
                return None, 0.0
            if 0 <= idx < len(self.cli_args):
                self.str_vars[arg0] = self.cli_args[idx][:UCAT_STR_VAR_LEN - 1]
                return None, float(len(self.str_vars[arg0]))
            self.str_vars[arg0] = ""
            return None, 0.0
        if sub == 16:  # THROW
            code_v = int(self.stack.pop())
            inv = {v: k for k, v in UCAT_ERR_CODES.items() if k != "UCAT_OK"}
            return inv.get(code_v, "UCAT_ERR_IO"), 0.0
        return None, 0.0

    def _rgb_to_pal_idx(self, rgb_arr):
        np = self._np
        pal = self._pack.PLAYPAL_RGB[:255].astype(np.int32)
        flat = rgb_arr.reshape(-1, 3).astype(np.int32)
        d = ((flat[:, None, 0] - pal[None, :, 0]) ** 2) + ((flat[:, None, 1] - pal[None, :, 1]) ** 2) + ((flat[:, None, 2] - pal[None, :, 2]) ** 2)
        return np.argmin(d, axis=1).astype(np.uint8).reshape(rgb_arr.shape[:-1])

    def _ensure_tile_and_sprite_banks(self) -> None:
        np = self._np
        if self._tiles2d_rgb is not None:
            return
        yy, xx = np.mgrid[0:16, 0:16]
        tiles = np.zeros((16, 16, 16, 3), dtype=np.uint8)
        # 1: Red Brick
        t1 = np.full((16, 16, 3), (182, 72, 46), dtype=np.uint8)
        t1[(yy % 8 == 0) | (((yy // 8 == 0) & (xx % 8 == 0)) | ((yy // 8 == 1) & ((xx + 4) % 8 == 0)))] = (110, 42, 28)
        tiles[1] = t1
        # 2: Grass + Dirt
        t2 = np.full((16, 16, 3), (124, 78, 42), dtype=np.uint8)
        t2[(xx + yy * 3) % 7 == 0] = (96, 58, 30)
        t2[:4, :] = (46, 204, 88)
        t2[4:6, ::2] = (36, 164, 68)
        tiles[2] = t2
        # 3: Stone Block
        t3 = np.full((16, 16, 3), (112, 122, 134), dtype=np.uint8)
        t3[:2, :] = (162, 174, 188)
        t3[:, :2] = (146, 158, 172)
        t3[14:, :] = (72, 78, 86)
        t3[:, 14:] = (72, 78, 86)
        tiles[3] = t3
        # 4: Gold Coin Block
        t4 = np.full((16, 16, 3), (242, 194, 48), dtype=np.uint8)
        t4[(xx == 0) | (xx == 15) | (yy == 0) | (yy == 15)] = (168, 108, 22)
        t4[4:12, 6:10] = (255, 246, 160)
        tiles[4] = t4
        # 5: Emerald Pipe / Metal
        t5 = np.full((16, 16, 3), (36, 184, 76), dtype=np.uint8)
        t5[:, 3:6] = (120, 244, 148)
        t5[:, 12:] = (18, 108, 42)
        t5[:2, :] = (24, 134, 52)
        tiles[5] = t5
        # 6: Lava / Hazards
        t6 = np.full((16, 16, 3), (228, 46, 36), dtype=np.uint8)
        t6[((xx + yy) % 4) == 0] = (255, 174, 42)
        tiles[6] = t6
        # 7: Ice / Crystal
        t7 = np.full((16, 16, 3), (56, 189, 248), dtype=np.uint8)
        t7[((xx - yy) % 5) == 0] = (210, 244, 255)
        tiles[7] = t7
        # 8: Portal / Goal Door
        t8 = np.full((16, 16, 3), (156, 72, 238), dtype=np.uint8)
        t8[(xx >= 4) & (xx <= 11) & (yy >= 3)] = (42, 20, 74)
        t8[7:9, 9:11] = (250, 204, 21)
        tiles[8] = t8
        for tid in range(9, 16):
            c = np.array([(55 + tid * 37) % 200 + 40, (85 + tid * 53) % 200 + 40, (125 + tid * 29) % 200 + 40], dtype=np.uint8)
            tiles[tid] = c
            tiles[tid, 0, :] = c // 2
            tiles[tid, :, 0] = c // 2
        self._tiles2d_rgb = tiles
        self._tiles2d_pal = self._rgb_to_pal_idx(tiles.reshape(-1, 16, 3)).reshape(16, 16, 16)

        sprs = np.zeros((8, 16, 16, 4), dtype=np.uint8)
        hero_mask = [
            "....BBBBBB......",
            "...BBBBBBBB.....",
            "...CCCCCCCC.....",
            "...CCWCCWCC.....",
            "...CCCCCCCC.....",
            "....GGGGGG......",
            "..BBCCCCCCBB....",
            "..BBCCCCCCBB....",
            "....CCCCCC......",
            "....CCCCCC......",
            "....BBBBBB......",
            "....BB..BB......",
            "...BB....BB.....",
            "...WW....WW.....",
            "................",
            "................",
        ]
        hero_step = list(hero_mask)
        hero_step[12] = "..BB......BB...."
        hero_step[13] = "..WW......WW...."
        slime_mask = [
            "................",
            "................",
            ".....RRRRRR.....",
            "...RRRRRRRRRR...",
            "..RRRRRRRRRRRR..",
            "..RRWWRRRRWWRR..",
            ".RRRRRRRRRRRRRR.",
            ".RRRRRRRRRRRRRR.",
            ".RRRRRRRRRRRRRR.",
            "..RRRRRRRRRRRR..",
            "..RRBBBBBBBBRR..",
            "....RRRRRRRR....",
            "................",
            "................",
            "................",
            "................",
        ]
        coin_mask = [
            "................",
            ".....GGGGGG.....",
            "...GGGGGGGGGG...",
            "..GGGGWWWWGGGG..",
            "..GGGWWWWWGGGG..",
            ".GGGGWWWWGGGGGG.",
            ".GGGGWWWWGGGGGG.",
            ".GGGGWWWWGGGGGG.",
            ".GGGGWWWWGGGGGG.",
            "..GGGGGGGGGGGG..",
            "..GGGGGGGGGGGG..",
            "...GGGGGGGGGG...",
            ".....GGGGGG.....",
            "................",
            "................",
            "................",
        ]
        cat_mask = [
            "..WW........WW..",
            "..WWW......WWW..",
            "..WWWWWWWWWWWW..",
            ".WWWWWWWWWWWWWW.",
            ".WWCCWWWWWWCCWW.",
            ".WWCCWWWWWWCCWW.",
            ".WWWWWWPPWWWWWW.",
            ".WWWWWWWWWWWWWW.",
            "..WWWWWWWWWWWW..",
            "...VVVVVVVVVV...",
            "..VVVVVVVVVVVV..",
            "..VVVVVVVVVVVV..",
            "...VVVVVVVVVV...",
            "...VV......VV...",
            "................",
            "................",
        ]
        cmap_sp = {
            "B": (42, 118, 245, 255), "C": (56, 189, 248, 255), "W": (245, 250, 255, 255),
            "G": (242, 204, 64, 255), "R": (235, 58, 72, 255), "P": (247, 120, 186, 255),
            "V": (168, 85, 247, 255),
        }
        masks = [hero_mask, hero_step, slime_mask, coin_mask, slime_mask, coin_mask, cat_mask, hero_mask]
        for si, m in enumerate(masks):
            for ry in range(16):
                row_s = m[ry]
                for rx in range(16):
                    ch = row_s[rx]
                    if ch in cmap_sp:
                        rgba = cmap_sp[ch]
                        if si == 4 and ch == "R":
                            rgba = (247, 90, 148, 255)
                        elif si == 5 and ch == "G":
                            rgba = (126, 231, 135, 255)
                        sprs[si, ry, rx] = rgba
        self._sprites2d_rgb = sprs
        self._sprites2d_pal = self._rgb_to_pal_idx(sprs[:, :, :, :3].reshape(-1, 16, 3)).reshape(8, 16, 16)

    def _ppu_tilemap(self, map_id: int, tiles_id: int, cam_x: float, cam_y: float, tile_sz: int, opt: int) -> None:
        self.color_mode = True
        self._ensure_pc_rgb()
        self._ensure_tile_and_sprite_banks()
        if map_id >= len(self.prog.arrays):
            return
        np = self._np
        mi = self.prog.arrays[map_id]
        ti = self.prog.arrays[tiles_id] if tiles_id < len(self.prog.arrays) else mi
        mgrid = np.array(self.ary_pool[mi.base:mi.base + mi.size], dtype=np.int32).reshape((mi.dim_y, mi.dim_x))
        tsz = max(4, min(32, int(tile_sz) if tile_sz > 0 else 16))
        use_custom = (tiles_id != map_id) and (ti.size >= tsz * tsz * 2)

        ch, cw = self.rgb_fb.shape[0], self.rgb_fb.shape[1]
        ys = (np.arange(ch, dtype=np.int32) * UCAT_DISP_CH) // ch
        xs = (np.arange(cw, dtype=np.int32) * UCAT_DISP_CW) // cw
        wy = ys + int(cam_y)
        wx = xs + int(cam_x)
        ty = np.clip(wy // tsz, 0, mi.dim_y - 1)
        tx = np.clip(wx // tsz, 0, mi.dim_x - 1)
        in_map = (wy[:, None] >= 0) & (wy[:, None] < mi.dim_y * tsz) & (wx[None, :] >= 0) & (wx[None, :] < mi.dim_x * tsz)
        tids = mgrid[np.ix_(ty, tx)]
        vis = in_map & ((tids > 0) | ((opt & 2) != 0))
        if not np.any(vis):
            return
        py = wy % tsz
        px = wx % tsz

        if use_custom:
            tdata = np.array(self.ary_pool[ti.base:ti.base + ti.size], dtype=np.int32)
            idx = np.clip(tids, 0, max(0, (ti.size // (tsz * tsz)) - 1)) * (tsz * tsz) + py[:, None] * tsz + px[None, :]
            raw_v = tdata[np.clip(idx, 0, len(tdata) - 1)]
            vis = vis & ((raw_v > 0) | ((opt & 2) != 0))
            if (opt & 4) != 0:
                rgb_t = np.stack([(raw_v >> 16) & 0xFF, (raw_v >> 8) & 0xFF, raw_v & 0xFF], axis=2).astype(np.uint8)
                self.rgb_fb[vis] = rgb_t[vis]
                self.cfb[vis] = 1
            else:
                pidx = np.clip(raw_v, 0, 254).astype(np.uint8)
                self.cfb[vis] = pidx[vis]
                self.rgb_fb[vis] = self._pack.PLAYPAL_RGB[pidx][vis]
            return

        uy = (py * 16) // tsz
        ux = (px * 16) // tsz
        tidx = np.clip(tids, 0, 15)
        tile_rgb = self._tiles2d_rgb[tidx, uy[:, None], ux[None, :]]
        tile_pal = self._tiles2d_pal[tidx, uy[:, None], ux[None, :]]
        self.rgb_fb[vis] = tile_rgb[vis]
        self.cfb[vis] = tile_pal[vis]

    def _ppu_sprite2d(self, sheet_id: int, spr_id: int, sx: float, sy: float, sz: int, flags: int) -> None:
        self.color_mode = True
        self._ensure_pc_rgb()
        self._ensure_tile_and_sprite_banks()
        np = self._np
        lsz = max(4, min(32, int(sz) if sz > 0 else 16))
        scale = 2 if (flags & 4) else 1
        out_w = lsz * scale
        ch, cw = self.rgb_fb.shape[0], self.rgb_fb.shape[1]
        scx = cw / float(UCAT_DISP_CW)
        scy = ch / float(UCAT_DISP_CH)
        dx0 = int(round(sx * scx))
        dy0 = int(round(sy * scy))
        pw = max(1, int(round(out_w * scx)))
        ph = max(1, int(round(out_w * scy)))
        x0, x1 = max(0, dx0), min(cw, dx0 + pw)
        y0, y1 = max(0, dy0), min(ch, dy0 + ph)
        if x1 <= x0 or y1 <= y0:
            return

        ux = ((np.arange(x0, x1, dtype=np.int32) - dx0) * lsz) // pw
        uy = ((np.arange(y0, y1, dtype=np.int32) - dy0) * lsz) // ph
        if flags & 1:
            ux = (lsz - 1) - ux
        if flags & 2:
            uy = (lsz - 1) - uy

        si = self.prog.arrays[sheet_id] if sheet_id < len(self.prog.arrays) else None
        has_custom = bool(si is not None and (flags & 16) == 0 and si.size >= lsz * lsz)
        if has_custom:
            stride = lsz * lsz
            max_spr = max(0, (si.size // stride) - 1)
            sid_c = max(0, min(max_spr, int(spr_id)))
            frame = np.array(self.ary_pool[si.base + sid_c * stride:si.base + (sid_c + 1) * stride], dtype=np.int32).reshape((lsz, lsz))
            vals = frame[np.ix_(uy, ux)]
            mask = vals > 0
            if not np.any(mask):
                return
            if flags & 8:
                rgb_p = np.stack([(vals >> 16) & 0xFF, (vals >> 8) & 0xFF, vals & 0xFF], axis=2).astype(np.uint8)
                sub = self.rgb_fb[y0:y1, x0:x1]
                sub[mask] = rgb_p[mask]
                self.cfb[y0:y1, x0:x1][mask] = 1
            else:
                pal_p = np.clip(vals, 0, 254).astype(np.uint8)
                self.cfb[y0:y1, x0:x1][mask] = pal_p[mask]
                self.rgb_fb[y0:y1, x0:x1][mask] = self._pack.PLAYPAL_RGB[pal_p][mask]
            return

        sid_b = int(spr_id) % 8
        bx = (ux * 16) // lsz
        by = (uy * 16) // lsz
        patch_rgba = self._sprites2d_rgb[sid_b][np.ix_(by, bx)]
        mask = patch_rgba[:, :, 3] > 0
        if not np.any(mask):
            return
        self.rgb_fb[y0:y1, x0:x1][mask] = patch_rgba[:, :, :3][mask]
        self.cfb[y0:y1, x0:x1][mask] = self._sprites2d_pal[sid_b][np.ix_(by, bx)][mask]

    def _handle_comm_buf(self, bus: int, ary_id: int, mode: int, len_or_port: int, ch: int) -> None:
        ary = self.prog.arrays[ary_id] if ary_id < len(self.prog.arrays) else None
        bname = "net" if bus == 0 else "ser"
        if mode == 1 and ary is not None:
            cnt = max(0, min(ary.size, len_or_port))
            vals = [f32(v) for v in self.ary_pool[ary.base:ary.base + cnt]]
            st, _ = self._comm.io(bus, 1, ch, payload=vals)
            self.regs[REG_N] = float(st)
        elif mode == 2 and ary is not None:
            cnt = max(0, min(ary.size, len_or_port))
            got, vals = self._comm.io(bus, 2, ch, max_len=cnt)
            for i in range(got):
                self.ary_pool[ary.base + i] = f32(vals[i])
            self.regs[REG_N] = float(got)
        elif mode in (0, 3):
            target_ch = ch if bus == 1 else (len_or_port if len_or_port >= 1024 else ch)
            st, _ = self._comm.io(bus, mode, target_ch)
            self.regs[REG_N] = float(st)
        else:
            self.regs[REG_N] = 0.0
        self.syscalls.append(f"O(#{'wlan' if bus == 0 else 'uart'}) #{bname}(m={mode}, ary={ary.name if ary else ary_id}, len={len_or_port}, ch={ch}) -> N={self.regs[REG_N]:g}")

    def get_pixel(self, x: int, y: int, front: bool = True) -> int:
        if 0 <= x < UCAT_DISP_W and 0 <= y < UCAT_DISP_H:
            buf = self.display_fb if front else self.fb
            idx = y * UCAT_DISP_W + x
            return (buf[idx >> 3] >> (idx & 7)) & 1
        return 0

    def _ensure_pc_rgb(self) -> None:
        self._ensure_color()
        if self.rgb_fb is None or self.rgb_fb.shape[:2] != self.cfb.shape:
            if self.ppu_pack == 1:
                self.rgb_fb = self._np.zeros((self.cfb.shape[0], self.cfb.shape[1], 3), dtype=self._np.uint8)
            else:
                self.rgb_fb = self._pack.PLAYPAL_RGB[self.cfb].copy()
            self.display_rgb_fb = self.rgb_fb.copy()
        self.pc_rgb_mode = True

    def _set_pixel(self, x: int, y: int) -> None:
        if self.color_mode:
            self._ensure_color()
            if self.hd_mode:
                if self.ppu_pack >= 1:
                    hx, hy = x * 4, y * 3
                    if 0 <= hx < 640 and 0 <= hy < 360:
                        self.cfb[hy:min(360, hy + 3), hx:min(640, hx + 4)] = self.draw_color
                        if self.pc_rgb_mode and self.rgb_fb is not None:
                            self.rgb_fb[hy:min(360, hy + 3), hx:min(640, hx + 4)] = self.draw_rgb
                    return
                if 77 <= x <= 83 and 47 <= y <= 53:
                    hx, hy = 320 + (x - 80) * 3, 150 + (y - 50) * 3
                    self.cfb[max(0, hy):min(300, hy + 2), max(0, hx):min(640, hx + 2)] = self.draw_color
                    if self.pc_rgb_mode and self.rgb_fb is not None:
                        self.rgb_fb[max(0, hy):min(300, hy + 2), max(0, hx):min(640, hx + 2)] = self.draw_rgb
                elif y < 100:
                    hx, hy = x * 3, y * 3
                    if 0 <= hx < 640 and 0 <= hy < 300:
                        self.cfb[hy:min(300, hy + 3), hx:min(640, hx + 3)] = self.draw_color
                        if self.pc_rgb_mode and self.rgb_fb is not None:
                            self.rgb_fb[hy:min(300, hy + 3), hx:min(640, hx + 3)] = self.draw_rgb
                else:
                    hx, hy = x * 4, 300 + (y - 100) * 3
                    if 0 <= hx < 640 and 300 <= hy < 360:
                        self.cfb[hy:min(360, hy + 4), hx:min(640, hx + 5)] = self.draw_color
                        if self.pc_rgb_mode and self.rgb_fb is not None:
                            self.rgb_fb[hy:min(360, hy + 4), hx:min(640, hx + 5)] = self.draw_rgb
                return
            if 0 <= x < UCAT_DISP_CW and 0 <= y < UCAT_DISP_CH:
                self.cfb[y, x] = self.draw_color
                if self.pc_rgb_mode and self.rgb_fb is not None:
                    self.rgb_fb[y, x] = self.draw_rgb
            return
        if 0 <= x < UCAT_DISP_W and 0 <= y < UCAT_DISP_H:
            idx = y * UCAT_DISP_W + x
            self.fb[idx >> 3] |= 1 << (idx & 7)

    def _draw_hline(self, x0: int, x1: int, y: int) -> None:
        if x0 > x1:
            x0, x1 = x1, x0
        if self.color_mode and self.ppu_pack >= 1 and self.hd_mode:
            self._ensure_color()
            hy = y * 3
            if 0 <= hy < 360:
                cx0 = max(0, x0 * 4)
                cx1 = min(640, (x1 + 1) * 4)
                if cx0 < cx1:
                    self.cfb[hy:min(360, hy + 3), cx0:cx1] = self.draw_color
                    if self.pc_rgb_mode and self.rgb_fb is not None:
                        self.rgb_fb[hy:min(360, hy + 3), cx0:cx1] = self.draw_rgb
            return
        if self.color_mode and not self.hd_mode:
            self._ensure_color()
            if 0 <= y < UCAT_DISP_CH:
                cx0 = max(0, x0)
                cx1 = min(UCAT_DISP_CW - 1, x1)
                if cx0 <= cx1:
                    self.cfb[y, cx0:cx1 + 1] = self.draw_color
                    if self.pc_rgb_mode and self.rgb_fb is not None:
                        self.rgb_fb[y, cx0:cx1 + 1] = self.draw_rgb
            return
        for x in range(x0, x1 + 1):
            self._set_pixel(x, y)

    def _draw_line(self, x0: int, y0: int, x1: int, y1: int) -> None:
        dx = abs(x1 - x0)
        dy = abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx - dy
        while True:
            self._set_pixel(x0, y0)
            if x0 == x1 and y0 == y1:
                break
            e2 = err * 2
            if e2 > -dy:
                err -= dy
                x0 += sx
            if e2 < dx:
                err += dx
                y0 += sy

    def _draw_rect(self, x: int, y: int, w: int, h: int) -> None:
        if w <= 0 or h <= 0:
            return
        for row in range(h):
            self._draw_hline(x, x + w - 1, y + row)

    def _draw_box(self, x: int, y: int, w: int, h: int) -> None:
        if w <= 0 or h <= 0:
            return
        x2, y2 = x + w - 1, y + h - 1
        self._draw_hline(x, x2, y)
        self._draw_hline(x, x2, y2)
        for py in range(y, y2 + 1):
            self._set_pixel(x, py)
            self._set_pixel(x2, py)

    def _draw_circle(self, cx: int, cy: int, r: int, filled: bool) -> None:
        if r < 0:
            return
        x, y, err = r, 0, 1 - r
        while x >= y:
            if filled:
                self._draw_hline(cx - x, cx + x, cy + y)
                self._draw_hline(cx - x, cx + x, cy - y)
                self._draw_hline(cx - y, cx + y, cy + x)
                self._draw_hline(cx - y, cx + y, cy - x)
            else:
                for px, py in (
                    (cx + x, cy + y), (cx - x, cy + y), (cx + x, cy - y), (cx - x, cy - y),
                    (cx + y, cy + x), (cx - y, cy + x), (cx + y, cy - x), (cx - y, cy - x),
                ):
                    self._set_pixel(px, py)
            y += 1
            if err < 0:
                err += 2 * y + 1
            else:
                x -= 1
                err += 2 * (y - x + 1)

    def _draw_text(self, sx: int, sy: int, text: str, advance_cursor: bool) -> None:
        max_w = UCAT_DISP_CW if self.color_mode else UCAT_DISP_W
        max_h = UCAT_DISP_CH if self.color_mode else UCAT_DISP_H
        cx, cy = sx, sy
        for ch in text:
            if ch == "\n" or cx + 5 > max_w:
                cx = 2
                cy += 8
                if ch == "\n":
                    continue
            if cy + 7 > max_h:
                cy = 2
            oc = ord(ch.upper()) if "a" <= ch <= "z" else ord(ch)
            if 32 <= oc <= 95:
                gl = FONT_5X7[oc - 32]
                for c_i in range(5):
                    bits = gl[c_i]
                    for r_i in range(7):
                        if (bits >> r_i) & 1:
                            self._set_pixel(cx + c_i, cy + r_i)
            cx += 6
        if advance_cursor:
            self.text_x = 2
            self.text_y = cy + 8
            if self.text_y + 7 > max_h:
                self.text_y = 2

    def _set_rgb_color(self, r: int, g: int, b: int) -> None:
        r = max(0, min(255, r))
        g = max(0, min(255, g))
        b = max(0, min(255, b))
        self.color_mode = True
        self._ensure_pc_rgb()
        self.draw_rgb = (r, g, b)
        pal = self._pack.PLAYPAL_RGB[:255].astype(self._np.int32)
        d = ((pal[:, 0] - r) ** 2) + ((pal[:, 1] - g) ** 2) + ((pal[:, 2] - b) ** 2)
        self.draw_color = int(self._np.argmin(d))

    @staticmethod
    def _fmt_num(v: float) -> str:
        return str(int(v)) if float(int(v)) == v else f"{v:g}"

    def _log_screen(self, msg: str) -> None:
        self.logs.append(msg)
        self.log_targets.append(self.screen_target)
        self.screen_target = 3

    def set_hd_mode(self, enabled: bool) -> None:
        enabled = bool(enabled)
        if enabled == self.hd_mode:
            return
        self.hd_mode = enabled
        self.cfb = None
        self.display_cfb = None
        self.rgb_fb = None
        self.display_rgb_fb = None
        self._init_grid_cache()

    def _init_grid_cache(self) -> None:
        if self._np is None or self._pack is None:
            return
        np = self._np
        dp = self._pack
        is_spooky = (self.ppu_pack == 1)
        is_mc = (self.ppu_pack == 2)
        if self.hd_mode and (self._hd is not None or is_spooky or is_mc):
            cw, ch = 640, 360
            vp_h, vh = (360, 180) if (is_spooky or is_mc) else (300, 150)
            sky_h = int(self._hd_sky.shape[1]) if self._hd is not None else dp.SKY_H
        else:
            cw, ch = UCAT_DISP_CW, UCAT_DISP_CH
            vp_h, vh = (120, 60) if (is_spooky or is_mc) else (100, 50)
            sky_h = dp.SKY_H
        self._cw, self._ch, self._vp_h, self._vh = cw, ch, vp_h, vh
        has_x64 = getattr(self, "_mc_x64_fn", None) is not None
        if cw == 640 and ch == 360:
            self._mc_mw, self._mc_mh = (320, 180) if has_x64 else (160, 90)
        else:
            self._mc_mw, self._mc_mh = cw, ch
        mw, mh = self._mc_mw, self._mc_mh
        n_pix = mw * mh
        asp = mw / float(max(1, mh))
        mxs = np.linspace(-1.0, 1.0, mw, dtype=np.float32) * asp
        mys = np.linspace(1.0, -1.0, mh, dtype=np.float32)
        self._mc_u = np.broadcast_to(mxs[None, :], (mh, mw)).ravel().copy()
        self._mc_v = np.broadcast_to(mys[:, None], (mh, mw)).ravel().copy()
        self._mc_dx = np.empty(n_pix, dtype=np.float32)
        self._mc_dy = np.empty(n_pix, dtype=np.float32)
        self._mc_dz = np.empty(n_pix, dtype=np.float32)
        self._mc_out_id = np.empty(n_pix, dtype=np.int32)
        self._mc_out_t = np.empty(n_pix, dtype=np.float32)
        self._mc_out_pack = np.empty(n_pix, dtype=np.uint32)
        self._mc_out_wat_t = np.empty(n_pix, dtype=np.float32)
        self._mc_out_wat_uv = np.empty(n_pix, dtype=np.uint32)
        self._mc_x64_ctx = None
        self._mc_lmap = None
        self._mc_lmap_key = None
        self._mc_hud_cache = None
        self._xs_norm = np.linspace(0.0, 1.0, cw, dtype=np.float32)
        self._cams = np.linspace(-1.0, 1.0, cw, dtype=np.float32)
        self._dy_rows = np.arange(1, vh, dtype=np.float32)[:, None]
        self._ys_vp = np.arange(vp_h, dtype=np.int32)[:, None]
        self._sky_sy = (np.arange(vh, dtype=np.int32) * sky_h) // vh
        rd = float(vh) / self._dy_rows
        self._sh_rows = np.where(rd < 2.2, 0, np.where(rd < 4.2, 1, np.where(rd < 6.8, 2, np.where(rd < 10.0, 3, 4))))
        self._row_dist = rd
        self._hd_zbuf = None
        self.cfb = np.zeros((ch, cw), dtype=np.uint8)
        self.display_cfb = np.zeros((ch, cw), dtype=np.uint8)
        if self.pc_rgb_mode or is_spooky or is_mc:
            self.rgb_fb = np.zeros((ch, cw, 3), dtype=np.uint8)
            self.display_rgb_fb = np.zeros((ch, cw, 3), dtype=np.uint8)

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
        if self.ppu_pack == 1:
            self._sp_bg(pa, mode, tint)
            return
        if self.ppu_pack == 2:
            self._mc_bg(pa, mode, tint)
            return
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
        if self.ppu_pack == 1:
            self._sp_raycast(map_id, zb_id, px, py, pa, anim)
            return
        if self.ppu_pack == 2:
            self._mc_raycast(map_id, zb_id, px, py, pa, anim)
            return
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
        if self.ppu_pack == 1:
            self._sp_sprite3d(spr_id, wx, wy, shade_arg)
            return
        if self.ppu_pack == 2:
            self._mc_sprite3d(spr_id, wx, wy, shade_arg)
            return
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
        if self.ppu_pack == 2:
            self._mc_blit2d(img_id, sx, sy, opt)
            return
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

    def _build_spooky_fallback(self) -> Dict[str, object]:
        """Procedural fallback pack when local Steam assets have not been imported yet (e.g. CI)."""
        np = self._np
        walls = np.zeros((32, 128, 128, 3), dtype=np.uint8)
        yy, xx = np.mgrid[0:128, 0:128]
        for i in range(32):
            base = np.array([(54 + i * 19) % 140 + 40, (42 + i * 31) % 120 + 30, (48 + i * 23) % 130 + 35], dtype=np.uint8)
            grain = (((xx * 3 + yy * 5 + i * 17) % 24) - 12)[:, :, None]
            panel = np.clip(base[None, None, :].astype(np.int16) + grain, 12, 240).astype(np.uint8)
            if 16 <= i <= 20:
                panel[:, :6] = [45, 28, 18]
                panel[:, -6:] = [45, 28, 18]
                panel[:6, :] = [45, 28, 18]
                panel[60:68, 100:110] = [210, 185, 65]
            walls[i] = panel
        floors = np.full((16, 128, 128, 3), [52, 42, 34], dtype=np.uint8)
        floors[:, (yy // 16 + xx // 16) % 2 == 0] = [74, 58, 46]
        roofs = np.full((16, 128, 128, 3), [36, 30, 38], dtype=np.uint8)
        sprs = [np.zeros((64, 48, 4), dtype=np.uint8) for _ in range(90)]
        for sid in range(90):
            s = np.zeros((64, 48, 4), dtype=np.uint8)
            cy, cx = np.mgrid[0:64, 0:48]
            mask = ((cx - 24) ** 2) * 2 + (cy - 32) ** 2 < 520
            col = ((40 + sid * 37) % 210 + 45, (70 + sid * 53) % 180 + 45, (90 + sid * 29) % 165 + 45, 255)
            s[mask] = col
            s[18:24, 16:20] = (255, 40, 40, 255)
            s[18:24, 28:32] = (255, 40, 40, 255)
            sprs[sid] = s
        uis = [np.zeros((16, 16, 4), dtype=np.uint8) for _ in range(44)]
        uis[0] = np.full((120, 160, 4), [22, 10, 28, 255], dtype=np.uint8)
        uis[5] = np.full((42, 42, 4), [190, 225, 255, 255], dtype=np.uint8)
        uis[6] = np.full((32, 140, 4), [30, 22, 36, 220], dtype=np.uint8)
        uis[7] = np.full((10, 120, 4), [55, 165, 255, 255], dtype=np.uint8)
        uis[8] = np.full((12, 120, 4), [220, 45, 55, 255], dtype=np.uint8)
        uis[9] = np.full((260, 220, 4), [235, 220, 182, 245], dtype=np.uint8)
        for uid in range(16, 44):
            u = np.full((120, 160, 4), [180, 15, 25, 235], dtype=np.uint8)
            u[35:50, 45:65] = (255, 255, 255, 255)
            u[35:50, 95:115] = (255, 255, 255, 255)
            uis[uid] = u
        return {"walls": walls, "floors": floors, "roofs": roofs, "spr": sprs, "ui": uis}

    def _ensure_spooky_pack(self) -> Dict[str, object]:
        self._ensure_color()
        if self._sp is None:
            np = self._np
            sp_path = ""
            for root_c in (
                os.getcwd(),
                os.path.dirname(os.path.abspath(sys.executable)),
                getattr(sys, "_MEIPASS", ""),
                os.path.dirname(os.path.abspath(__file__)),
            ):
                if root_c:
                    cand = os.path.join(root_c, "assets", "spooky_pack.npz")
                    if os.path.exists(cand):
                        sp_path = cand
                        break
            if sp_path:
                z = np.load(sp_path)
                self._sp = {
                    "walls": z["walls"],
                    "floors": z["floors"],
                    "roofs": z["roofs"],
                    "spr": [z[f"spr_{i}"] for i in range(90)],
                    "ui": [z[f"ui_{i}"] for i in range(44)],
                }
            else:
                self._sp = self._build_spooky_fallback()
        self.pc_rgb_mode = True
        self._ensure_pc_rgb()
        return self._sp

    def _sp_door_wall_tex(self, tid: int, room_num: int) -> object:
        key = (tid, room_num)
        cached = self._sp_door_tex_cache.get(key)
        if cached is not None:
            return cached
        sp = self._ensure_spooky_pack()
        tex = sp["walls"][tid].copy()
        if room_num > 0 and tid in (16, 17, 18, 20):
            s = str(room_num)
            pw = max(24, len(s) * 9 + 10)
            x0 = max(4, 64 - pw // 2)
            x1 = min(124, x0 + pw)
            tex[22:42, x0:x1] = [235, 224, 194]
            tex[22:24, x0:x1] = [48, 32, 20]
            tex[40:42, x0:x1] = [48, 32, 20]
            tex[22:42, x0:x0 + 2] = [48, 32, 20]
            tex[22:42, x1 - 2:x1] = [48, 32, 20]
            cx = x0 + (pw - (len(s) * 9 - 2)) // 2
            for ch in s:
                gl = self._sp_5x7.get(ch)
                if gl:
                    for ci in range(5):
                        bits = gl[ci]
                        for ri in range(7):
                            if (bits >> ri) & 1:
                                py0, py1 = 26 + ri * 2, 28 + ri * 2
                                px0, px1 = cx + ci * 2, cx + ci * 2 + 2
                                if px0 < 124:
                                    tex[py0:py1, px0:min(124, px1)] = [28, 16, 22]
                cx += 10
        if len(self._sp_door_tex_cache) > 64:
            self._sp_door_tex_cache.clear()
        self._sp_door_tex_cache[key] = tex
        return tex

    def _sp_fog_reach(self, xs_norm):
        np = self._np
        fd = float(self.fog_dist)
        if fd == 0.0:
            return np.full_like(xs_norm, 6.2)
        if fd > 0.0:
            return np.full_like(xs_norm, max(1.6, fd))
        base = max(1.15, -fd * 0.36)
        boost = max(2.2, -fd * 1.12)
        beam = np.exp(-(((xs_norm - 0.5) * 2.1) ** 2) * 2.5).astype(np.float32)
        return base + boost * beam

    def _sp_bg(self, _pa: float, mode: int, tint: int) -> None:
        self.color_mode = True
        self._ensure_spooky_pack()
        self._sp_floor_id = int(mode) % 16
        self._sp_roof_id = int(tint) % 16
        self.cfb.fill(1)
        self.rgb_fb[:, :] = self.fog_rgb

    def _sp_raycast(self, map_id: int, zb_id: int, px: float, py: float, pa: float, anim: int) -> None:
        self.color_mode = True
        sp = self._ensure_spooky_pack()
        np = self._np
        if map_id >= len(self.prog.arrays) or zb_id >= len(self.prog.arrays):
            return
        mi = self.prog.arrays[map_id]
        zi = self.prog.arrays[zb_id]
        self.cam_px, self.cam_py, self.cam_pa = px, py, pa
        self.cam_zb_ary = zb_id

        cw, vp_h, vh = self._cw, self._vp_h, self._vh
        plane_scale = 0.66
        room_num = int(anim) & 0xFFF
        door_open = (int(anim) >> 12) & 0x3F
        door_frac = door_open / 64.0

        mgrid = np.array(
            self.ary_pool[mi.base:mi.base + mi.dim_x * mi.dim_y], dtype=np.float32
        ).reshape((mi.dim_y, mi.dim_x))
        map_w, map_h = mi.dim_x, mi.dim_y

        dir_x = math.cos(pa)
        dir_y = math.sin(pa)
        plane_x = -dir_y * plane_scale
        plane_y = dir_x * plane_scale

        xs_norm = self._xs_norm
        reach_col = self._sp_fog_reach(xs_norm)
        fog_u16 = np.array(self.fog_rgb, dtype=np.uint16).reshape((1, 1, 3))

        # 1) Textured Perspective Ceiling & Floor with Distance Fog + Flashlight Cone
        row_cnt = vh - 1
        rd = (float(vh) / self._dy_rows)[:row_cnt, :]
        r0x = dir_x - plane_x
        r0y = dir_y - plane_y
        step_x = (2.0 * plane_x) * xs_norm[None, :]
        step_y = (2.0 * plane_y) * xs_norm[None, :]
        fx = px + rd * (r0x + step_x)
        fy = py + rd * (r0y + step_y)
        uf = ((fx * 128.0).astype(np.int32)) & 127
        vf = ((fy * 128.0).astype(np.int32)) & 127

        att = np.clip(1.0 - rd / reach_col[None, :], 0.06, 1.0)
        if self.fog_dist < 0:
            v_falloff = np.clip(0.38 + 0.62 * (self._dy_rows[:row_cnt, :] / max(1.0, float(vh))), 0.25, 1.0)
            att = np.clip(att * v_falloff, 0.06, 1.0)
        q8 = (att * 255.0).astype(np.uint16)[:, :, None]
        inv_q8 = (255 - q8).astype(np.uint16)

        floor_tex = sp["floors"][self._sp_floor_id].astype(np.uint16)
        roof_tex = sp["roofs"][self._sp_roof_id].astype(np.uint16)
        fl_rgb = ((floor_tex[vf, uf] * q8 + fog_u16 * inv_q8) >> 8).astype(np.uint8)
        rf_rgb = ((roof_tex[vf, uf] * q8 + fog_u16 * inv_q8) >> 8).astype(np.uint8)

        self.rgb_fb[vh - 1:vh + 1, :] = self.fog_rgb
        self.rgb_fb[:row_cnt, :] = rf_rgb[::-1]
        self.rgb_fb[vh + 1:vp_h, :] = fl_rgb

        # 2) Vectorized DDA Raycast with Sliding Doors & Dynamic Room Number Plaques
        cams = self._cams
        rdx = dir_x + plane_x * cams
        rdy = dir_y + plane_y * cams
        ddx = np.where(np.abs(rdx) < 1e-6, 1e30, np.abs(1.0 / np.where(np.abs(rdx) < 1e-6, 1e-6, rdx)))
        ddy = np.where(np.abs(rdy) < 1e-6, 1e30, np.abs(1.0 / np.where(np.abs(rdy) < 1e-6, 1e-6, rdy)))

        mx = np.full(cw, int(px), dtype=np.int32)
        my = np.full(cw, int(py), dtype=np.int32)
        sx = np.where(rdx < 0.0, -1, 1).astype(np.int32)
        sy = np.where(rdy < 0.0, -1, 1).astype(np.int32)
        sdx = np.where(rdx < 0.0, (px - mx) * ddx, (mx + 1.0 - px) * ddx)
        sdy = np.where(rdy < 0.0, (py - my) * ddy, (my + 1.0 - py) * ddy)

        active = np.ones(cw, dtype=bool)
        dist = np.full(cw, 20.0, dtype=np.float32)
        tex_id = np.zeros(cw, dtype=np.int32)
        side = np.zeros(cw, dtype=np.int32)
        ux = np.zeros(cw, dtype=np.int32)
        hit = np.zeros(cw, dtype=np.int32)

        for _ in range(28):
            if not np.any(active):
                break
            step_x_m = active & (sdx < sdy)
            step_y_m = active & ~step_x_m
            sdx = np.where(step_x_m, sdx + ddx, sdx)
            mx = np.where(step_x_m, mx + sx, mx)
            sdy = np.where(step_y_m, sdy + ddy, sdy)
            my = np.where(step_y_m, my + sy, my)
            sd_step = np.where(step_y_m, 1, 0)

            oob = active & ((mx < 0) | (mx >= map_w) | (my < 0) | (my >= map_h))
            active &= ~oob
            if not np.any(active):
                break
            cx = np.clip(mx, 0, map_w - 1)
            cy = np.clip(my, 0, map_h - 1)
            cell = mgrid[cy, cx].astype(np.int32)
            cand = active & (cell > 0)
            if np.any(cand):
                dp_c = np.maximum(0.05, np.where(sd_step == 0, sdx - ddx, sdy - ddy))
                wx = np.where(sd_step == 0, py + dp_c * rdy, px + dp_c * rdx)
                wx = wx - np.floor(wx)
                if door_frac > 0.0:
                    is_door = (cell == 17) | (cell == 18) | (cell == 19) | (cell == 21)
                    slid_past = cand & is_door & (wx < door_frac)
                    cand &= ~slid_past
                    wx = np.where(cand & is_door, np.maximum(0.0, wx - door_frac), wx)
                if np.any(cand):
                    uc = ((wx * 128.0).astype(np.int32)) & 127
                    flip = ((sd_step == 0) & (rdx > 0.0)) | ((sd_step == 1) & (rdy < 0.0))
                    uc = np.where(flip, 127 - uc, uc)
                    hit = np.where(cand, 1, hit)
                    dist = np.where(cand, dp_c, dist)
                    tex_id = np.where(cand, np.clip(cell - 1, 0, 31), tex_id)
                    side = np.where(cand, sd_step, side)
                    ux = np.where(cand, uc, ux)
                    active &= ~cand

        self._hd_zbuf = dist
        if self.hd_mode:
            n_cpy = min(zi.size, cw // 4)
            self.ary_pool[zi.base:zi.base + n_cpy] = [float(v) for v in dist[:n_cpy * 4:4]]
        else:
            n_cpy = min(zi.size, cw)
            self.ary_pool[zi.base:zi.base + n_cpy] = [float(v) for v in dist[:n_cpy]]

        lh = np.maximum(1, (float(vp_h) / dist).astype(np.int32))
        wt = vh - (lh >> 1)
        wb = wt + lh - 1

        col_att = np.clip(1.0 - dist / reach_col, 0.06, 1.0)
        col_att = np.where(side == 1, col_att * 0.84, col_att)
        col_q8 = (col_att * 255.0).astype(np.uint16)[None, :, None]
        col_inv = (255 - col_q8).astype(np.uint16)

        ys = self._ys_vp
        valid = (ys >= wt[None, :]) & (ys <= wb[None, :]) & (hit[None, :] > 0)
        vy = np.clip(((ys - wt[None, :]) * 128) // lh[None, :], 0, 127)

        walls_arr = sp["walls"]
        unique_tids = np.unique(tex_id[hit > 0])
        sampled = walls_arr[tex_id[None, :], vy, ux[None, :]].astype(np.uint16)
        if room_num > 0:
            for d_tid in (16, 17, 18, 20):
                if d_tid in unique_tids:
                    dtex = self._sp_door_wall_tex(d_tid, room_num).astype(np.uint16)
                    cmask = (tex_id == d_tid) & (hit > 0)
                    sampled[:, cmask] = dtex[vy[:, cmask], ux[cmask][None, :]]

        shaded = ((sampled * col_q8 + fog_u16 * col_inv) >> 8).astype(np.uint8)
        self.rgb_fb[:vp_h][valid] = shaded[valid]
        self.cfb[:vp_h][valid] = 1

    def _sp_sprite3d(self, spr_id: int, wx: float, wy: float, opt: int) -> None:
        self.color_mode = True
        sp = self._ensure_spooky_pack()
        np = self._np
        sprs = sp["spr"]
        if spr_id < 0 or spr_id >= len(sprs):
            return
        cw, vp_h, vh = self._cw, self._vp_h, self._vh
        plane_scale = 0.66
        zb_full = self._hd_zbuf

        dx = wx - self.cam_px
        dy = wy - self.cam_py
        dir_x = math.cos(self.cam_pa)
        dir_y = math.sin(self.cam_pa)
        tz = dir_x * dx + dir_y * dy
        if tz <= 0.18:
            return
        tx = (dir_x * dy - dir_y * dx) / plane_scale
        sx_center = int((1.0 + tx / tz) * (cw * 0.5))

        sarr = sprs[spr_id]
        dh, dw, _ = sarr.shape
        scale_mul = 1.32 if opt == 1 else (0.58 if opt == 2 else 0.94)
        sh_px = int((float(vp_h) / tz) * scale_mul)
        if sh_px < 2:
            return
        sw_px = max(1, int(sh_px * (dw / float(max(1, dh)))))

        y1 = int(float(vh) + (0.50 * vp_h) / tz)
        y0 = y1 - sh_px

        x0 = sx_center - (sw_px >> 1)
        x1 = x0 + sw_px
        if x1 <= 0 or x0 >= cw:
            return

        cx_s, cx_e = max(0, x0), min(cw, x1)
        cy_s, cy_e = max(0, y0), min(vp_h, y1)
        if cx_e <= cx_s or cy_e <= cy_s:
            return

        cols = np.arange(cx_s, cx_e, dtype=np.int32)
        if zb_full is not None and len(zb_full) == cw:
            cols = cols[tz < zb_full[cols]]
        if not len(cols):
            return
        us = ((cols - x0) * dw) // sw_px
        rows = np.arange(cy_s, cy_e, dtype=np.int32)
        vs = ((rows - y0) * dh) // sh_px
        patch = sarr[np.ix_(vs, us)]

        xs_cols = cols.astype(np.float32) / max(1.0, float(cw))
        reach_c = self._sp_fog_reach(xs_cols)
        att = np.clip(1.0 - tz / reach_c, 0.08, 1.0)[None, :, None]
        if opt == 3:
            att = np.maximum(att, 0.72)

        alpha = patch[:, :, 3].astype(np.float32) / 255.0
        if 0 <= spr_id <= 3:
            alpha = alpha * 0.78
        mask = alpha > 0.08
        if not np.any(mask):
            return
        fog_rgb = np.array(self.fog_rgb, dtype=np.float32).reshape((1, 1, 3))
        lit_rgb = patch[:, :, :3].astype(np.float32) * att + fog_rgb * (1.0 - att)

        sub = self.rgb_fb[cy_s:cy_e, cols].astype(np.float32)
        a3 = alpha[:, :, None]
        blended = np.clip(lit_rgb * a3 + sub * (1.0 - a3), 0, 255).astype(np.uint8)
        sub_out = self.rgb_fb[cy_s:cy_e, cols]
        sub_out[mask] = blended[mask]
        self.rgb_fb[cy_s:cy_e, cols] = sub_out

    def _sp_scare(self, uid: int, sx: int, sy: int, opt: int) -> None:
        self.color_mode = True
        sp = self._ensure_spooky_pack()
        np = self._np
        cw, ch = self._cw, self._ch
        scale_x = cw / 640.0
        scale_y = ch / 360.0

        if uid == -1:
            alpha = max(0, min(100, int(opt))) / 100.0
            if alpha <= 0.0:
                return
            fx_type = int(sx)
            if fx_type == 0:
                tint = np.array([185, 10, 18], dtype=np.float32)
            elif fx_type == 1:
                tint = np.array([4, 2, 6], dtype=np.float32)
            else:
                tint = np.array([225, 232, 255], dtype=np.float32)
            cur = self.rgb_fb.astype(np.float32)
            self.rgb_fb[:, :] = np.clip(tint * alpha + cur * (1.0 - alpha), 0, 255).astype(np.uint8)
            self.cfb.fill(1)
            return

        uis = sp["ui"]
        if uid < 0 or uid >= len(uis):
            return
        img = uis[uid]
        ih, iw, _ = img.shape

        if uid in (7, 8) and opt >= 0:
            pct = max(0, min(100, int(opt)))
            if pct == 0:
                return
            crop_w = max(1, (iw * pct) // 100)
            img = img[:, :crop_w, :]
            zoom = 100
            vx, vy = int(sx), int(sy)
        elif opt == 0 or opt < 0:
            zoom = 100 if opt == 0 else min(180, abs(opt))
            tw = max(1, int(round(iw * (zoom / 100.0) * scale_x)))
            th = max(1, int(round(ih * (zoom / 100.0) * scale_y)))
            dx_c = (cw - tw) // 2 + int(round(sx * scale_x))
            dy_c = (ch - th) // 2 + int(round(sy * scale_y))
            self._sp_blit_rgba(img, dx_c, dy_c, tw, th, alpha_mul=1.0)
            self.cfb.fill(1)
            return
        else:
            zoom = opt
            vx, vy = int(sx), int(sy)

        tw = max(1, int(round(img.shape[1] * (zoom / 100.0) * scale_x)))
        th = max(1, int(round(img.shape[0] * (zoom / 100.0) * scale_y)))
        self._sp_blit_rgba(img, int(round(vx * scale_x)), int(round(vy * scale_y)), tw, th, alpha_mul=1.0)
        self.cfb.fill(1)

    def _sp_blit_rgba(self, img, x0: int, y0: int, tw: int, th: int, alpha_mul: float = 1.0) -> None:
        np = self._np
        cw, ch = self._cw, self._ch
        ih, iw, _ = img.shape
        dx0, dy0 = max(0, x0), max(0, y0)
        dx1, dy1 = min(cw, x0 + tw), min(ch, y0 + th)
        if dx1 <= dx0 or dy1 <= dy0:
            return
        ux = np.clip(((np.arange(dx0, dx1, dtype=np.int32) - x0) * iw) // max(1, tw), 0, iw - 1)
        vy = np.clip(((np.arange(dy0, dy1, dtype=np.int32) - y0) * ih) // max(1, th), 0, ih - 1)
        patch = img[np.ix_(vy, ux)]
        a = (patch[:, :, 3].astype(np.float32) / 255.0) * alpha_mul
        mask = a > 0.05
        if not np.any(mask):
            return
        sub = self.rgb_fb[dy0:dy1, dx0:dx1].astype(np.float32)
        a3 = a[:, :, None]
        blended = np.clip(patch[:, :, :3].astype(np.float32) * a3 + sub * (1.0 - a3), 0, 255).astype(np.uint8)
        dst = self.rgb_fb[dy0:dy1, dx0:dx1]
        dst[mask] = blended[mask]
        self.rgb_fb[dy0:dy1, dx0:dx1] = dst

    # ------------------------------------------------------------------
    # Minecraft Java-Compat 3D Voxel PPU (ppu_pack == 2)
    # ------------------------------------------------------------------
    _MC_ITEM_NAMES = (
        "Air", "Grass Block", "Dirt", "Stone", "Cobblestone",
        "Oak Planks", "Oak Log", "Oak Leaves", "Sand", "Gravel",
        "Water", "Glass", "Bricks", "Coal Ore", "Iron Ore",
        "Gold Ore", "Diamond Ore", "Crafting Table", "Furnace", "Bookshelf",
        "Glowstone", "TNT", "Bedrock", "Obsidian", "Torch",
        "Poppy", "Diamond Pickaxe", "Diamond Sword", "Apple", "Bread",
    )

    def _build_minecraft_fallback(self) -> Dict[str, object]:
        """Procedural fallback voxel/HUD pack when local .minecraft pack has not been imported."""
        np = self._np
        blocks = np.zeros((26, 3, 16, 16, 4), dtype=np.uint8)
        yy, xx = np.mgrid[0:16, 0:16]
        noise = ((xx * 17 + yy * 31) ^ (xx * 7 - yy * 13)) & 15

        def fill_blk(bid: int, top_rgb, side_rgb, bot_rgb, spek: int = 12, alpha: int = 255):
            for fi, base in enumerate((top_rgb, side_rgb, bot_rgb)):
                arr = np.zeros((16, 16, 4), dtype=np.uint8)
                for c in range(3):
                    arr[:, :, c] = np.clip(base[c] + (noise - 7) * (spek / 8.0), 0, 255).astype(np.uint8)
                arr[:, :, 3] = alpha
                blocks[bid, fi] = arr

        fill_blk(1, (110, 178, 72), (126, 92, 58), (126, 92, 58), 14)
        blocks[1, 1, :4, :, :3] = blocks[1, 0, :4, :, :3]
        blocks[1, 1, 4, ::2, :3] = blocks[1, 0, 4, ::2, :3]
        fill_blk(2, (134, 96, 62), (134, 96, 62), (120, 84, 52), 16)
        fill_blk(3, (128, 128, 130), (125, 125, 128), (112, 112, 115), 14)
        fill_blk(4, (112, 112, 116), (112, 112, 116), (100, 100, 104), 22)
        blocks[4, :, ::4, :, :3] = (82, 82, 86)
        fill_blk(5, (162, 130, 78), (162, 130, 78), (146, 116, 68), 10)
        blocks[5, :, ::4, :, :3] = (120, 92, 54)
        fill_blk(6, (176, 144, 92), (104, 82, 52), (176, 144, 92), 10)
        blocks[6, 1, :, ::3, :3] = (78, 60, 38)
        fill_blk(7, (76, 148, 44), (68, 136, 40), (60, 124, 34), 20)
        fill_blk(8, (220, 208, 160), (218, 206, 158), (210, 198, 150), 10)
        fill_blk(9, (132, 128, 130), (128, 124, 126), (120, 116, 118), 22)
        fill_blk(10, (52, 112, 224), (52, 112, 224), (52, 112, 224), 10, alpha=175)
        # Glass (id 11) transparent inside with icy border
        blocks[11, :] = (0, 0, 0, 0)
        for edge in (0, 15):
            blocks[11, :, edge, :, :] = (195, 232, 245, 235)
            blocks[11, :, :, edge, :] = (195, 232, 245, 235)
        blocks[11, :, 3:6, 3:5, :] = (230, 246, 255, 210)
        fill_blk(12, (152, 82, 66), (152, 82, 66), (140, 74, 58), 10)
        blocks[12, :, ::4, :, :3] = (196, 190, 182)
        for bid, spot_c in ((13, (32, 32, 36)), (14, (214, 178, 148)), (15, (248, 216, 62)), (16, (72, 232, 224))):
            fill_blk(bid, (125, 125, 128), (125, 125, 128), (118, 118, 122), 14)
            blocks[bid, :, 3:6, 4:7, :3] = spot_c
            blocks[bid, :, 9:12, 9:13, :3] = spot_c
            blocks[bid, :, 5:7, 11:13, :3] = spot_c
        fill_blk(17, (170, 124, 72), (148, 102, 60), (156, 122, 74), 10)
        blocks[17, 0, 3:13, 3:13, :3] = (108, 72, 40)
        fill_blk(18, (118, 118, 122), (112, 112, 116), (112, 112, 116), 14)
        blocks[18, 1, 9:14, 5:11, :3] = (235, 125, 36)
        fill_blk(19, (162, 130, 78), (142, 106, 60), (162, 130, 78), 10)
        blocks[19, 1, 2:6, 2:14, :3] = (192, 66, 62)
        blocks[19, 1, 9:13, 2:14, :3] = (68, 118, 192)
        fill_blk(20, (245, 206, 112), (242, 198, 98), (245, 206, 112), 20)
        fill_blk(21, (198, 62, 52), (192, 48, 42), (170, 44, 38), 10)
        blocks[21, 1, 5:11, :, :] = (236, 236, 236, 255)
        fill_blk(22, (48, 48, 52), (48, 48, 52), (42, 42, 46), 34)
        fill_blk(23, (32, 24, 48), (32, 24, 48), (28, 20, 42), 18)
        # Torch (24) and Poppy (25) with transparent silhouettes
        blocks[24, :, 5:15, 7:9, :] = (138, 92, 46, 255)
        blocks[24, :, 2:6, 6:10, :] = (255, 220, 80, 255)
        blocks[25, :, 6:16, 7:9, :] = (54, 152, 46, 255)
        blocks[25, :, 2:7, 5:11, :] = (224, 38, 38, 255)

        cracks = np.zeros((10, 16, 16, 4), dtype=np.uint8)
        for st in range(10):
            r = 2 + st // 2
            cracks[st, 8 - r:8 + r, 8, :] = (15, 15, 15, 190)
            cracks[st, 8, 8 - r:8 + r, :] = (15, 15, 15, 190)

        items = np.zeros((30, 16, 16, 4), dtype=np.uint8)
        items[1:26] = blocks[1:26, 1]
        items[1] = blocks[1, 1]
        # Diamond Pickaxe (26), Sword (27), Apple (28), Bread (29)
        for idx_k in range(3, 13):
            items[26, idx_k, 15 - idx_k, :] = (120, 84, 48, 255)
            items[27, idx_k, 15 - idx_k, :] = (56, 232, 224, 255)
        items[26, 2:5, 9:14, :] = (56, 232, 224, 255)
        items[26, 5:9, 12:14, :] = (56, 232, 224, 255)
        items[27, 10:14, 2:6, :] = (120, 84, 48, 255)
        items[28, 4:13, 4:13, :] = (220, 42, 42, 255)
        items[28, 2:4, 7:9, :] = (88, 162, 52, 255)
        items[29, 5:11, 2:14, :] = (196, 138, 66, 255)

        hotbar = np.full((22, 182, 4), (48, 48, 52, 215), dtype=np.uint8)
        hotbar[0:2, :, :] = (130, 130, 136, 240)
        hotbar[20:22, :, :] = (24, 24, 28, 240)
        for s_i in range(10):
            x = min(180, s_i * 20)
            hotbar[:, x:x + 2, :] = (90, 90, 96, 235)
        hotbar_sel = np.zeros((23, 24, 4), dtype=np.uint8)
        hotbar_sel[0:2, :, :] = (248, 248, 252, 255)
        hotbar_sel[21:23, :, :] = (248, 248, 252, 255)
        hotbar_sel[:, 0:2, :] = (248, 248, 252, 255)
        hotbar_sel[:, 22:24, :] = (248, 248, 252, 255)

        crosshair = np.zeros((15, 15, 4), dtype=np.uint8)
        crosshair[7, 3:12, :] = (245, 245, 245, 225)
        crosshair[3:12, 7, :] = (245, 245, 245, 225)

        heart_bg = np.full((9, 9, 4), (24, 24, 24, 220), dtype=np.uint8)
        heart_full = np.full((9, 9, 4), (225, 38, 42, 255), dtype=np.uint8)
        heart_half = heart_full.copy()
        heart_half[:, 5:, :] = (24, 24, 24, 220)
        food_bg = np.full((9, 9, 4), (24, 24, 24, 220), dtype=np.uint8)
        food_full = np.full((9, 9, 4), (206, 138, 62, 255), dtype=np.uint8)
        food_half = food_full.copy()
        food_half[:, 5:, :] = (24, 24, 24, 220)

        sun = np.full((32, 32, 4), (255, 246, 175, 255), dtype=np.uint8)
        sun[4:28, 4:28, :] = (255, 255, 225, 255)
        moon = np.full((32, 32, 4), (218, 226, 245, 255), dtype=np.uint8)
        moon[6:26, 8:26, :] = (196, 206, 232, 255)

        mobs = np.zeros((4, 48, 32, 4), dtype=np.uint8)
        # 0:Pig (pink), 1:Sheep (white wool), 2:Creeper (green+face), 3:Zombie (green+cyan)
        mobs[0, 12:44, 6:26, :] = (240, 165, 178, 255)
        mobs[0, 16:22, 11:21, :] = (248, 195, 205, 255)
        mobs[1, 10:42, 5:27, :] = (242, 242, 242, 255)
        mobs[1, 12:22, 10:22, :] = (224, 196, 176, 255)
        mobs[2, 4:46, 7:25, :] = (78, 174, 72, 255)
        mobs[2, 8:11, 10:14, :] = (16, 16, 16, 255)
        mobs[2, 8:11, 18:22, :] = (16, 16, 16, 255)
        mobs[2, 12:17, 13:19, :] = (16, 16, 16, 255)
        mobs[3, 4:16, 9:23, :] = (88, 148, 72, 255)
        mobs[3, 16:32, 7:25, :] = (42, 152, 168, 255)
        mobs[3, 32:47, 9:23, :] = (52, 56, 138, 255)

        return {
            "blocks": blocks, "cracks": cracks, "items": items,
            "hotbar": hotbar, "hotbar_sel": hotbar_sel, "crosshair": crosshair,
            "heart_full": heart_full, "heart_half": heart_half, "heart_bg": heart_bg,
            "food_full": food_full, "food_half": food_half, "food_bg": food_bg,
            "sun": sun, "moon": moon, "mobs": mobs,
        }

    @staticmethod
    def _find_local_asset(*parts: str) -> str:
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        for root_c in (
            os.getcwd(),
            exe_dir,
            os.path.dirname(exe_dir),
            getattr(sys, "_MEIPASS", ""),
            os.path.dirname(os.path.abspath(__file__)),
        ):
            if root_c:
                cand = os.path.join(root_c, *parts)
                if os.path.exists(cand):
                    return cand
        return ""

    def _ensure_minecraft_pack(self) -> Dict[str, object]:
        self._ensure_color()
        if self._mc is None:
            np = self._np
            mc_path = self._find_local_asset("assets", "minecraft_pack.npz")
            if mc_path:
                z = np.load(mc_path)
                self._mc = {k: z[k] for k in z.files}
            else:
                self._mc = self._build_minecraft_fallback()
        self.pc_rgb_mode = True
        self._ensure_pc_rgb()
        return self._mc

    def _mc_draw_text(self, x: int, y: int, text: str, rgb=(255, 255, 255), scale: int = 1, shadow: bool = True) -> None:
        if self.rgb_fb is None or not text:
            return
        np = self._np
        fmask = getattr(self, "_mc_font_mask", None)
        if fmask is None:
            fmask = np.zeros((96, 7, 5), dtype=bool)
            for gi, cols in enumerate(FONT_5X7):
                for ci in range(5):
                    bits = cols[ci]
                    for ri in range(7):
                        if (bits >> ri) & 1:
                            fmask[gi, ri, ci] = True
            self._mc_font_mask = fmask
        ch_fb, cw_fb, _ = self.rgb_fb.shape
        sc = 1 if cw_fb < 320 else max(1, int(scale))
        cy = int(y)
        sx0 = int(x)
        s_txt = str(text)
        g_idx = [max(0, min(95, (ord(ch.upper()) if "a" <= ch <= "z" else ord(ch)) - 32)) for ch in s_txt]
        strip = fmask[g_idx]  # (L, 7, 5)
        n_ch = len(g_idx)
        pad = np.zeros((n_ch, 7, 6), dtype=bool)
        pad[:, :, :5] = strip
        bm = np.transpose(pad, (1, 0, 2)).reshape((7, n_ch * 6))
        if sc > 1:
            bm = bm.repeat(sc, axis=0).repeat(sc, axis=1)
        bh, bw = bm.shape
        if shadow:
            sh_y0, sh_x0 = max(0, cy + 1), max(0, sx0 + 1)
            sh_y1, sh_x1 = min(ch_fb, cy + 1 + bh), min(cw_fb, sx0 + 1 + bw)
            if sh_y1 > sh_y0 and sh_x1 > sh_x0:
                sub_bm = bm[sh_y0 - (cy + 1):sh_y1 - (cy + 1), sh_x0 - (sx0 + 1):sh_x1 - (sx0 + 1)]
                self.rgb_fb[sh_y0:sh_y1, sh_x0:sh_x1][sub_bm] = (24, 24, 28)
        dy0, dx0 = max(0, cy), max(0, sx0)
        dy1, dx1 = min(ch_fb, cy + bh), min(cw_fb, sx0 + bw)
        if dy1 > dy0 and dx1 > dx0:
            sub_bm = bm[dy0 - cy:dy1 - cy, dx0 - sx0:dx1 - sx0]
            self.rgb_fb[dy0:dy1, dx0:dx1][sub_bm] = rgb

    def _mc_bg(self, pa: float, mode: int, tint: int) -> None:
        self.color_mode = True
        self._ensure_minecraft_pack()
        self._mc_tod = float(pa) % 1.0
        self.cfb.fill(1)

    def _mc_raycast(self, map_id: int, zb_id: int, _px: float, _pz: float, _yaw: float, anim: int) -> None:
        self.color_mode = True
        mc = self._ensure_minecraft_pack()
        np = self._np
        if map_id >= len(self.prog.arrays) or zb_id >= len(self.prog.arrays):
            return
        wi = self.prog.arrays[map_id]
        vi = self.prog.arrays[zb_id]
        if wi.size < 32 * 32 * 14 or vi.size < 40:
            return

        w3 = np.asarray(self.ary_pool[wi.base:wi.base + 14336], dtype=np.int32).reshape((14, 32, 32))
        v = self.ary_pool[vi.base:vi.base + 48]

        px, py, pz = float(v[0]), float(v[1]), float(v[2])
        yaw, pitch = float(v[3]), max(-1.46, min(1.46, float(v[4])))
        eye_h = float(v[5]) if float(v[5]) > 0.4 else 1.62
        tod = float(v[6]) % 1.0
        hit_ok = int(round(float(v[7])))
        hx, hy, hz = int(round(float(v[8]))), int(round(float(v[9]))), int(round(float(v[10])))
        break_prog = max(0.0, min(1.0, float(v[15])))
        in_water = int(round(float(v[30])))
        sprinting = int(round(float(v[32])))
        view3p = int(round(float(v[34])))

        cy_a, sy_a = math.cos(yaw), math.sin(yaw)
        cp_a, sp_a = math.cos(pitch), math.sin(pitch)
        fwd_x, fwd_y, fwd_z = cy_a * cp_a, sp_a, sy_a * cp_a
        rig_x, rig_y, rig_z = -sy_a, 0.0, cy_a
        up_x, up_y, up_z = -cy_a * sp_a, cp_a, -sy_a * sp_a

        ox, oy, oz = px, py + eye_h, pz
        if view3p == 1:
            back = 0.0
            for step_b in range(1, 14):
                tb = step_b * 0.2
                cx_t = px - fwd_x * tb
                cy_t = py + eye_h - fwd_y * tb
                cz_t = pz - fwd_z * tb
                ix_t, iy_t, iz_t = int(math.floor(cx_t)), int(math.floor(cy_t)), int(math.floor(cz_t))
                if 0 <= ix_t < 32 and 0 <= iy_t < 14 and 0 <= iz_t < 32 and w3[iy_t, iz_t, ix_t] not in (0, 10, 11, 24, 25):
                    break
                back = tb
            ox -= fwd_x * back
            oy -= fwd_y * back
            oz -= fwd_z * back

        self._mc_cam = (ox, oy, oz, fwd_x, fwd_y, fwd_z, rig_x, rig_y, rig_z, up_x, up_y, up_z, tod, in_water, view3p, px, py, pz)

        mw, mh = self._mc_mw, self._mc_mh
        n_pix = mw * mh
        tan_hf = np.float32(0.78 if sprinting else 0.70)
        uu = self._mc_u * tan_hf
        vv = self._mc_v * tan_hf

        dx = self._mc_dx
        dy = self._mc_dy
        dz = self._mc_dz
        np.copyto(dx, fwd_x + uu * rig_x + vv * up_x)
        np.copyto(dy, fwd_y + uu * rig_y + vv * up_y)
        np.copyto(dz, fwd_z + uu * rig_z + vv * up_z)

        blocks_tex = mc["blocks"]
        x64_fn = getattr(self, "_mc_x64_fn", None)
        if x64_fn is not None and isinstance(self.ary_pool, np.ndarray) and self.ary_pool.dtype == np.float32:
            import ctypes
            if self._mc_x64_ctx is None:
                self._mc_x64_ctx = (ctypes.c_uint8 * 160)()
                ctx_b = self._mc_x64_ctx
                ad = ctypes.addressof(ctx_b)
                if not blocks_tex.flags["C_CONTIGUOUS"]:
                    blocks_tex = np.ascontiguousarray(blocks_tex)
                    mc["blocks"] = blocks_tex
                ctypes.c_uint64.from_address(ad + 0x08).value = int(blocks_tex.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x10).value = int(dx.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x18).value = int(dy.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x20).value = int(dz.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x28).value = int(self._mc_out_id.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x30).value = int(self._mc_out_t.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x38).value = int(self._mc_out_pack.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x40).value = int(self._mc_out_wat_t.ctypes.data)
                ctypes.c_uint64.from_address(ad + 0x48).value = int(self._mc_out_wat_uv.ctypes.data)
                ctypes.c_int32.from_address(ad + 0x50).value = int(n_pix)
                for off_c, fval in (
                    (0x64, 1e12), (0x68, 1e-6), (0x6C, 32.0), (0x70, 16.0),
                    (0x74, 0.0), (0x78, 1.0), (0x7C, 0.0001), (0x80, 31.999),
                    (0x84, 13.999), (0x88, 0.9999), (0x8C, 0.001),
                ):
                    ctypes.c_float.from_address(ad + off_c).value = float(fval)
            ctx_b = self._mc_x64_ctx
            ad = ctypes.addressof(ctx_b)
            ctypes.c_uint64.from_address(ad + 0x00).value = int(self.ary_pool.ctypes.data) + wi.base * 4
            ctypes.c_int32.from_address(ad + 0x54).value = int(in_water)
            ctypes.c_float.from_address(ad + 0x58).value = float(ox)
            ctypes.c_float.from_address(ad + 0x5C).value = float(oy)
            ctypes.c_float.from_address(ad + 0x60).value = float(oz)
            x64_fn(ad)

            hit_id = self._mc_out_id
            hit_t = self._mc_out_t
            pk = self._mc_out_pack
            hit_face = ((pk >> 28) & 3).astype(np.int32)
            hit_u = ((pk >> 24) & 15).astype(np.int32)
            hit_v = ((pk >> 20) & 15).astype(np.int32)
            hit_vy = ((pk >> 12) & 31).astype(np.int32)
            hit_vz = ((pk >> 6) & 63).astype(np.int32)
            hit_vx = (pk & 63).astype(np.int32)
            wuv = self._mc_out_wat_uv
            water_hit = (wuv & 0x100) != 0
            water_t = self._mc_out_wat_t
            water_u = ((wuv >> 4) & 15).astype(np.int32)
            water_v = (wuv & 15).astype(np.int32)
        else:
            inv_dx = np.where(np.abs(dx) > 1e-6, 1.0 / np.where(np.abs(dx) > 1e-6, dx, 1e-6), 1e12).astype(np.float32)
            inv_dy = np.where(np.abs(dy) > 1e-6, 1.0 / np.where(np.abs(dy) > 1e-6, dy, 1e-6), 1e12).astype(np.float32)
            inv_dz = np.where(np.abs(dz) > 1e-6, 1.0 / np.where(np.abs(dz) > 1e-6, dz, 1e-6), 1e12).astype(np.float32)
            tdx = np.abs(inv_dx)
            tdy = np.abs(inv_dy)
            tdz = np.abs(inv_dz)

            sx_o = np.full(n_pix, ox, dtype=np.float32)
            sy_o = np.full(n_pix, oy, dtype=np.float32)
            sz_o = np.full(n_pix, oz, dtype=np.float32)
            t_off = np.zeros(n_pix, dtype=np.float32)
            active_mask = np.ones(n_pix, dtype=bool)
            if oy >= 14.0 or oy < 0.0 or ox < 0.0 or ox >= 32.0 or oz < 0.0 or oz >= 32.0:
                tx0, tx1 = (0.001 - ox) * inv_dx, (31.999 - ox) * inv_dx
                ty0, ty1 = (0.001 - oy) * inv_dy, (13.999 - oy) * inv_dy
                tz0, tz1 = (0.001 - oz) * inv_dz, (31.999 - oz) * inv_dz
                t_min = np.maximum(np.maximum(np.minimum(tx0, tx1), np.minimum(ty0, ty1)), np.minimum(tz0, tz1))
                t_max = np.minimum(np.minimum(np.maximum(tx0, tx1), np.maximum(ty0, ty1)), np.maximum(tz0, tz1))
                t_ent = np.maximum(0.0, t_min + 1e-4)
                active_mask = (t_max > t_ent) & (t_ent < 32.0)
                sx_o = np.where(active_mask, ox + t_ent * dx, sx_o)
                sy_o = np.where(active_mask, oy + t_ent * dy, sy_o)
                sz_o = np.where(active_mask, oz + t_ent * dz, sz_o)
                t_off = np.where(active_mask, t_ent, t_off)

            vx = np.clip(np.floor(sx_o).astype(np.int32), 0, 31)
            vy = np.clip(np.floor(sy_o).astype(np.int32), 0, 13)
            vz = np.clip(np.floor(sz_o).astype(np.int32), 0, 31)
            step_x = np.where(dx >= 0.0, 1, -1).astype(np.int32)
            step_y = np.where(dy >= 0.0, 1, -1).astype(np.int32)
            step_z = np.where(dz >= 0.0, 1, -1).astype(np.int32)
            tmx = np.where(dx >= 0.0, (vx + 1.0 - sx_o) * inv_dx, (sx_o - vx) * (-inv_dx)).astype(np.float32) + t_off
            tmy = np.where(dy >= 0.0, (vy + 1.0 - sy_o) * inv_dy, (sy_o - vy) * (-inv_dy)).astype(np.float32) + t_off
            tmz = np.where(dz >= 0.0, (vz + 1.0 - sz_o) * inv_dz, (sz_o - vz) * (-inv_dz)).astype(np.float32) + t_off

            hit_id = np.zeros(n_pix, dtype=np.int32)
            hit_t = np.full(n_pix, 34.0, dtype=np.float32)
            hit_vx = np.zeros(n_pix, dtype=np.int32)
            hit_vy = np.zeros(n_pix, dtype=np.int32)
            hit_vz = np.zeros(n_pix, dtype=np.int32)
            hit_face = np.zeros(n_pix, dtype=np.int32)
            hit_u = np.zeros(n_pix, dtype=np.int32)
            hit_v = np.zeros(n_pix, dtype=np.int32)
            water_hit = np.zeros(n_pix, dtype=bool)
            water_t = np.full(n_pix, 34.0, dtype=np.float32)
            water_u = np.zeros(n_pix, dtype=np.int32)
            water_v = np.zeros(n_pix, dtype=np.int32)
            act = np.flatnonzero(active_mask)

            for _ in range(44):
                if not len(act):
                    break
                txa, tya, tza = tmx[act], tmy[act], tmz[act]
                go_x = (txa <= tya) & (txa <= tza)
                go_y = (~go_x) & (tya <= tza)
                go_z = (~go_x) & (~go_y)
                t_cur = np.where(go_x, txa, np.where(go_y, tya, tza))
                sd = np.where(go_x, 0, np.where(go_y, 1, 2))
                tmx[act] = np.where(go_x, txa + tdx[act], txa)
                tmy[act] = np.where(go_y, tya + tdy[act], tya)
                tmz[act] = np.where(go_z, tza + tdz[act], tza)
                vx[act] += np.where(go_x, step_x[act], 0)
                vy[act] += np.where(go_y, step_y[act], 0)
                vz[act] += np.where(go_z, step_z[act], 0)
                nvx, nvy, nvz = vx[act], vy[act], vz[act]
                in_b = (nvx >= 0) & (nvx < 32) & (nvy >= 0) & (nvy < 14) & (nvz >= 0) & (nvz < 32) & (t_cur < 32.0)
                if not np.any(in_b):
                    break
                act = act[in_b]; t_cur = t_cur[in_b]; sd = sd[in_b]; nvx = nvx[in_b]; nvy = nvy[in_b]; nvz = nvz[in_b]
                cid = w3[nvy, nvz, nvx]
                non_air = cid > 0
                if not np.any(non_air):
                    continue
                ha, hc, ht, hs = act[non_air], cid[non_air], t_cur[non_air], sd[non_air]
                hvx, hvy, hvz = nvx[non_air], nvy[non_air], nvz[non_air]
                px_h = np.clip((ox + ht * dx[ha]) - hvx, 0.0, 0.9999)
                py_h = np.clip((oy + ht * dy[ha]) - hvy, 0.0, 0.9999)
                pz_h = np.clip((oz + ht * dz[ha]) - hvz, 0.0, 0.9999)
                uf = np.where(hs == 0, pz_h, px_h)
                vf = np.where(hs == 1, pz_h, 1.0 - py_h)
                ui = (uf * 16.0).astype(np.int32) & 15
                vi_t = (vf * 16.0).astype(np.int32) & 15
                is_wat = (hc == 10)
                if np.any(is_wat):
                    if in_water == 0:
                        nw_m = is_wat & (~water_hit[ha])
                        if np.any(nw_m):
                            wa = ha[nw_m]
                            water_hit[wa] = True; water_t[wa] = ht[nw_m]; water_u[wa] = ui[nw_m]; water_v[wa] = vi_t[nw_m]
                    non_wat = ~is_wat
                    ha, hc, ht, hs = ha[non_wat], hc[non_wat], ht[non_wat], hs[non_wat]
                    hvx, hvy, hvz, ui, vi_t = hvx[non_wat], hvy[non_wat], hvz[non_wat], ui[non_wat], vi_t[non_wat]
                    if not len(ha):
                        continue
                f_idx = np.where(hs == 1, np.where(dy[ha] < 0.0, 0, 2), 1)
                is_cut = (hc == 11) | (hc == 24) | (hc == 25)
                solid_stop = np.ones(len(ha), dtype=bool)
                if np.any(is_cut):
                    solid_stop[is_cut] = blocks_tex[hc[is_cut], f_idx[is_cut], vi_t[is_cut], ui[is_cut], 3] >= 100
                if np.any(solid_stop):
                    sa = ha[solid_stop]
                    hit_id[sa] = hc[solid_stop]; hit_t[sa] = ht[solid_stop]
                    hit_vx[sa] = hvx[solid_stop]; hit_vy[sa] = hvy[solid_stop]; hit_vz[sa] = hvz[solid_stop]
                    hit_face[sa] = np.where(hs[solid_stop] == 1, np.where(dy[sa] < 0.0, 0, 3), np.where(hs[solid_stop] == 0, 1, 2))
                    hit_u[sa] = ui[solid_stop]; hit_v[sa] = vi_t[solid_stop]
                    stopped_map = np.zeros(n_pix, dtype=bool); stopped_map[sa] = True
                    act = act[~stopped_map[act]]

        # Day / Sunset / Night light & sky calculation
        sun_a = tod * 2.0 * math.pi
        sun_x, sun_y, sun_z = math.cos(sun_a), math.sin(sun_a), 0.24
        s_norm = math.sqrt(sun_x * sun_x + sun_y * sun_y + sun_z * sun_z)
        sun_x, sun_y, sun_z = sun_x / s_norm, sun_y / s_norm, sun_z / s_norm

        day_f = max(0.0, min(1.0, (sun_y + 0.16) / 0.44))
        sunset_f = max(0.0, 1.0 - abs(sun_y) / 0.28)
        ambient = 0.22 + 0.78 * day_f

        sky_zen = np.array([
            9.0 * (1.0 - day_f) + 108.0 * day_f,
            13.0 * (1.0 - day_f) + 166.0 * day_f,
            30.0 * (1.0 - day_f) + 255.0 * day_f,
        ], dtype=np.float32)
        sky_hor = np.array([
            16.0 * (1.0 - day_f) + 174.0 * day_f + 65.0 * sunset_f,
            24.0 * (1.0 - day_f) + 212.0 * day_f - 45.0 * sunset_f,
            52.0 * (1.0 - day_f) + 255.0 * day_f - 105.0 * sunset_f,
        ], dtype=np.float32)
        sky_hor = np.clip(sky_hor, 8.0, 255.0)

        out_rgb = np.zeros((n_pix, 3), dtype=np.float32)

        # 1) Sky + Sun/Moon + Drifting Clouds
        sky_m = (hit_id == 0)
        if np.any(sky_m):
            si = np.flatnonzero(sky_m)
            inv_n = 1.0 / np.sqrt(dx[si] ** 2 + dy[si] ** 2 + dz[si] ** 2)
            udx, udy, udz = dx[si] * inv_n, dy[si] * inv_n, dz[si] * inv_n
            st_g = np.clip(udy * 1.65, 0.0, 1.0)[:, None]
            sky_col = sky_hor[None, :] * (1.0 - st_g) + sky_zen[None, :] * st_g

            # Blocky clouds at Y = 13.8
            cld_m = (udy > 0.04) & (oy < 13.6)
            if np.any(cld_m):
                tc = (13.8 - oy) / np.where(cld_m, udy, 1.0)
                cb = cld_m & (tc > 0.0) & (tc < 52.0)
                if np.any(cb):
                    cx_c = np.floor((ox + tc[cb] * udx[cb]) * 0.25 + tod * 24.0).astype(np.int32)
                    cz_c = np.floor((oz + tc[cb] * udz[cb]) * 0.25).astype(np.int32)
                    chash = ((cx_c * 73856093) ^ (cz_c * 19349663)) & 7
                    is_cl = (chash <= 2)
                    if np.any(is_cl):
                        ci_idx = np.flatnonzero(cb)[is_cl]
                        cloud_c = np.array([250.0, 250.0, 255.0], dtype=np.float32) * (0.30 + 0.70 * day_f)
                        cf_w = np.clip(1.0 - tc[ci_idx] / 52.0, 0.0, 0.85)[:, None]
                        sky_col[ci_idx] = sky_col[ci_idx] * (1.0 - cf_w) + cloud_c[None, :] * cf_w

            # Sun & Moon discs
            s_dot = udx * sun_x + udy * sun_y + udz * sun_z
            sun_m = s_dot > 0.96
            if np.any(sun_m):
                # Local tangent basis around sun_dir
                rx_s, ry_s, rz_s = -sun_z, 0.0, sun_x
                rn_s = math.sqrt(rx_s * rx_s + rz_s * rz_s) + 1e-6
                rx_s, rz_s = rx_s / rn_s, rz_s / rn_s
                ux_s = sun_y * rz_s
                uy_s = sun_z * rx_s - sun_x * rz_s
                uz_s = -sun_y * rx_s
                su = ((udx[sun_m] * rx_s + udz[sun_m] * rz_s) * 145.0 + 16.0).astype(np.int32)
                sv = ((udx[sun_m] * ux_s + udy[sun_m] * uy_s + udz[sun_m] * uz_s) * 145.0 + 16.0).astype(np.int32)
                in_sun = (su >= 0) & (su < 32) & (sv >= 0) & (sv < 32)
                if np.any(in_sun):
                    stex = mc["sun"][np.clip(sv[in_sun], 0, 31), np.clip(su[in_sun], 0, 31)]
                    sa_m = stex[:, 3] > 30
                    if np.any(sa_m):
                        idx_s = np.flatnonzero(sun_m)[in_sun][sa_m]
                        sky_col[idx_s] = stex[sa_m, :3].astype(np.float32)

            m_dot = -s_dot
            moon_m = m_dot > 0.965
            if np.any(moon_m):
                rx_s, rz_s = sun_z, -sun_x
                rn_s = math.sqrt(rx_s * rx_s + rz_s * rz_s) + 1e-6
                rx_s, rz_s = rx_s / rn_s, rz_s / rn_s
                ux_s = -sun_y * rz_s
                uy_s = (-sun_z) * rx_s - (-sun_x) * rz_s
                uz_s = sun_y * rx_s
                mu = ((udx[moon_m] * rx_s + udz[moon_m] * rz_s) * 165.0 + 16.0).astype(np.int32)
                mv = ((udx[moon_m] * ux_s + udy[moon_m] * uy_s + udz[moon_m] * uz_s) * 165.0 + 16.0).astype(np.int32)
                in_mn = (mu >= 0) & (mu < 32) & (mv >= 0) & (mv < 32)
                if np.any(in_mn):
                    mtex = mc["moon"][np.clip(mv[in_mn], 0, 31), np.clip(mu[in_mn], 0, 31)]
                    ma_m = mtex[:, 3] > 30
                    if np.any(ma_m):
                        idx_mn = np.flatnonzero(moon_m)[in_mn][ma_m]
                        sky_col[idx_mn] = mtex[ma_m, :3].astype(np.float32)

            out_rgb[si] = sky_col

        # 2) Solid Textured Voxels + Lighting + Point Torches + Target Cracks & Wireframe
        blk_m = (hit_id > 0)
        if np.any(blk_m):
            bi = np.flatnonzero(blk_m)
            bids = hit_id[bi]
            bf = np.where(hit_face[bi] == 0, 0, np.where(hit_face[bi] == 3, 2, 1))
            tex_cols = blocks_tex[bids, bf, hit_v[bi], hit_u[bi], :3].astype(np.float32)

            # Target block selection outline & mining crack overlay
            if hit_ok == 1:
                tgt_m = (hit_vx[bi] == hx) & (hit_vy[bi] == hy) & (hit_vz[bi] == hz)
                if np.any(tgt_m):
                    if break_prog > 0.02:
                        cstage = max(0, min(9, int(break_prog * 9.9)))
                        ck = mc["cracks"][cstage, hit_v[bi[tgt_m]], hit_u[bi[tgt_m]]].astype(np.float32)
                        ca = ck[:, 3:4] / 255.0
                        tex_cols[tgt_m] = tex_cols[tgt_m] * (1.0 - ca) + ck[:, :3] * ca
                    wire_m = tgt_m & ((hit_u[bi] == 0) | (hit_u[bi] == 15) | (hit_v[bi] == 0) | (hit_v[bi] == 15))
                    if np.any(wire_m):
                        tex_cols[wire_m] = tex_cols[wire_m] * 0.25 + np.array([18.0, 18.0, 22.0], dtype=np.float32)

            # Directional shading + O(1) cached Torch/Glowstone point-light lookup
            face_mul = np.where(hit_face[bi] == 0, 1.0, np.where(hit_face[bi] == 1, 0.82, np.where(hit_face[bi] == 2, 0.70, 0.54))).astype(np.float32)
            cave_dim = np.where(hit_vy[bi] < 5, np.clip(0.32 + hit_vy[bi] * 0.14, 0.30, 1.0), 1.0).astype(np.float32)
            sun_lit = np.clip(ambient * cave_dim, 0.12, 1.0)

            lights = np.argwhere((w3 == 20) | (w3 == 24))
            lkey = tuple(lights.ravel().tolist()) if len(lights) else ()
            if lkey != getattr(self, "_mc_lmap_key", None):
                self._mc_lmap_key = lkey
                if len(lights):
                    gy, gz, gx = np.mgrid[0:14, 0:32, 0:32]
                    d2_g = np.full((14, 32, 32), 100.0, dtype=np.float32)
                    for ly, lz, lx in lights[:24]:
                        d2_g = np.minimum(d2_g, (gx - lx) ** 2 + (gy - ly) ** 2 + (gz - lz) ** 2)
                    self._mc_lmap = np.clip(1.0 - np.sqrt(d2_g) / 6.5, 0.0, 1.0).astype(np.float32)
                else:
                    self._mc_lmap = None

            if self._mc_lmap is not None:
                pl = self._mc_lmap[hit_vy[bi], hit_vz[bi], hit_vx[bi]]
                is_emissive = (bids == 20) | (bids == 24)
                lt_r = np.where(is_emissive, 1.0, np.clip(sun_lit + pl * 1.05, 0.14, 1.15)) * face_mul
                lt_g = np.where(is_emissive, 1.0, np.clip(sun_lit + pl * 0.84, 0.14, 1.10)) * face_mul
                lt_b = np.where(is_emissive, 1.0, np.clip(sun_lit + pl * 0.52, 0.14, 1.05)) * face_mul
            else:
                base_lt = np.where((bids == 20) | (bids == 24), 1.0, sun_lit) * face_mul
                lt_r = lt_g = lt_b = base_lt

            tex_cols[:, 0] *= lt_r
            tex_cols[:, 1] *= lt_g
            tex_cols[:, 2] *= lt_b
            fog_amt = np.clip((hit_t[bi] - 20.0) / 12.0, 0.0, 0.72)[:, None]
            out_rgb[bi] = np.clip(tex_cols * (1.0 - fog_amt) + sky_hor[None, :] * fog_amt, 0.0, 255.0)

        # 3) Translucent Water composite over riverbed / underwater tint
        wat_m = water_hit & (water_t < hit_t)
        if np.any(wat_m):
            wi_idx = np.flatnonzero(wat_m)
            wtex = blocks_tex[10, 0, water_v[wi_idx], water_u[wi_idx]].astype(np.float32)
            wcol = wtex[:, :3] * max(0.28, ambient)
            wa = np.clip(wtex[:, 3:4] / 255.0, 0.45, 0.78)
            out_rgb[wi_idx] = out_rgb[wi_idx] * (1.0 - wa) + wcol * wa
        if in_water == 1:
            uw_rgb = np.array([28.0, 74.0, 178.0], dtype=np.float32)
            out_rgb = out_rgb * 0.58 + uw_rgb[None, :] * 0.42

        fb_small = np.clip(out_rgb.reshape((mh, mw, 3)), 0, 255).astype(np.uint8)
        self._mc_zbuf = hit_t.reshape((mh, mw))

        if mw != self._cw or mh != self._ch:
            rx_sc = self._cw // mw
            ry_sc = self._ch // mh
            self.rgb_fb[:, :] = fb_small.repeat(ry_sc, axis=0).repeat(rx_sc, axis=1)
        else:
            self.rgb_fb[:, :] = fb_small
        self.cfb.fill(1)

    def _mc_sprite3d(self, kind_and_hurt: int, wx: float, wy_and_hurt: float, pz_arg: int) -> None:
        self.color_mode = True
        mc = self._ensure_minecraft_pack()
        cam = getattr(self, "_mc_cam", None)
        if cam is None or self._mc_zbuf is None:
            return
        np = self._np
        ox, oy, oz, fx, fy, fz, rx, ry, rz, ux, uy, uz, tod, _iw, _v3p, _px, _py, _pz = cam

        # Support Sp(mob_type, wx, wy_packed, wz) or Sp(kind + hurt*16, wx, wy, wz*100)
        kind = int(kind_and_hurt) & 15
        hurt = (int(kind_and_hurt) >> 4) & 1
        wz = float(pz_arg) / 100.0
        wy = float(wy_and_hurt)

        dx, dy, dz = wx - ox, (wy + 0.9) - oy, wz - oz
        tz = dx * fx + dy * fy + dz * fz
        if tz <= 0.35 or tz > 28.0:
            return
        tx = dx * rx + dy * ry + dz * rz
        ty = dx * ux + dy * uy + dz * uz

        mw, mh = self._mc_mw, self._mc_mh
        cw, ch = self._cw, self._ch
        tan_hf = 0.70
        asp = mw / float(max(1, mh))
        sx_small = int((1.0 + tx / (tz * tan_hf * asp)) * (mw * 0.5))
        sy_small = int((1.0 - ty / (tz * tan_hf)) * (mh * 0.5))

        mobs = mc["mobs"]
        m_id = max(0, min(len(mobs) - 1, kind))
        sarr = mobs[m_id]
        dh, dw, _ = sarr.shape
        scale_h = 1.05 if m_id in (0, 1) else 1.75
        sh_small = int((mh / (tz * 2.0 * tan_hf)) * scale_h)
        if sh_small < 3:
            return
        sw_small = max(2, int(sh_small * (dw / float(dh)) * (1.28 if m_id in (0, 1) else 1.0)))

        scale_x = cw / float(mw)
        scale_y = ch / float(mh)
        x0_s = sx_small - (sw_small >> 1)
        x1_s = x0_s + sw_small
        y0_s = sy_small - (sh_small >> 1)
        y1_s = y0_s + sh_small
        cs0, cs1 = max(0, x0_s), min(mw, x1_s)
        rs0, rs1 = max(0, y0_s), min(mh, y1_s)
        if cs1 <= cs0 or rs1 <= rs0:
            return

        sun_y = math.sin(tod * 2.0 * math.pi)
        amb = 0.25 + 0.75 * max(0.0, min(1.0, (sun_y + 0.16) / 0.44))

        zb = self._mc_zbuf
        cols_s = np.arange(cs0, cs1, dtype=np.int32)
        rows_s = np.arange(rs0, rs1, dtype=np.int32)
        us = np.clip(((cols_s - x0_s) * dw) // max(1, sw_small), 0, dw - 1)
        vs = np.clip(((rows_s - y0_s) * dh) // max(1, sh_small), 0, dh - 1)
        patch = sarr[np.ix_(vs, us)]
        alpha_m = (patch[:, :, 3] > 64) & (tz < zb[np.ix_(rows_s, cols_s)])
        if not np.any(alpha_m):
            return
        rgb_m = patch[:, :, :3].astype(np.float32) * amb
        if hurt:
            rgb_m = np.clip(rgb_m * 0.45 + np.array([220.0, 28.0, 28.0], dtype=np.float32) * 0.55, 0, 255)
        rgb_u8 = np.clip(rgb_m, 0, 255).astype(np.uint8)

        if scale_x == 2.0 and scale_y == 2.0:
            r2 = rows_s * 2
            c2 = cols_s * 2
            patch2 = rgb_u8.repeat(2, axis=0).repeat(2, axis=1)
            mask2 = alpha_m.repeat(2, axis=0).repeat(2, axis=1)
            sub = self.rgb_fb[r2[0]:r2[-1] + 2, c2[0]:c2[-1] + 2]
            sub[mask2] = patch2[mask2]
            self.rgb_fb[r2[0]:r2[-1] + 2, c2[0]:c2[-1] + 2] = sub
        else:
            sub = self.rgb_fb[np.ix_(rows_s, cols_s)]
            sub[alpha_m] = rgb_u8[alpha_m]
            self.rgb_fb[np.ix_(rows_s, cols_s)] = sub

    def _mc_ensure_hud_cache(self):
        np = self._np
        cw, ch = self._cw, self._ch
        c = getattr(self, "_mc_hud_cache", None)
        if c is not None and c.get("shape") == (cw, ch):
            return c
        mc = self._ensure_minecraft_pack()
        sx_sc, sy_sc = cw / 640.0, ch / 360.0

        def rs(arr, tw, th):
            tw, th = max(1, int(round(tw * sx_sc))), max(1, int(round(th * sy_sc)))
            ih, iw = arr.shape[:2]
            uy = (np.arange(th, dtype=np.int32) * ih) // th
            ux = (np.arange(tw, dtype=np.int32) * iw) // tw
            p = arr[np.ix_(uy, ux)]
            return (p[:, :, :3].copy(), (p[:, :, 3] > 30).copy(), tw, th)

        c = {
            "shape": (cw, ch),
            "hotbar": rs(mc["hotbar"], 364, 44),
            "hotbar_sel": rs(mc["hotbar_sel"], 48, 46),
            "crosshair": rs(mc["crosshair"], 22, 22),
            "heart_bg": rs(mc["heart_bg"], 15, 15),
            "heart_full": rs(mc["heart_full"], 15, 15),
            "heart_half": rs(mc["heart_half"], 15, 15),
            "food_bg": rs(mc["food_bg"], 15, 15),
            "food_full": rs(mc["food_full"], 15, 15),
            "food_half": rs(mc["food_half"], 15, 15),
            "items32": [rs(mc["items"][i], 32, 32) for i in range(len(mc["items"]))],
            "items96": [rs(mc["items"][i], 96, 96) for i in range(len(mc["items"]))],
        }
        self._mc_hud_cache = c
        return c

    def _mc_paste(self, cached, x0: int, y0: int) -> None:
        rgb, m, tw, th = cached
        cw, ch = self._cw, self._ch
        dx0, dy0 = max(0, x0), max(0, y0)
        dx1, dy1 = min(cw, x0 + tw), min(ch, y0 + th)
        if dx1 <= dx0 or dy1 <= dy0:
            return
        sub_m = m[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0]
        dst = self.rgb_fb[dy0:dy1, dx0:dx1]
        dst[sub_m] = rgb[dy0 - y0:dy1 - y0, dx0 - x0:dx1 - x0][sub_m]

    def _mc_blit2d(self, iid: int, a0: int, a1: int, a2: int) -> None:
        self.color_mode = True
        mc = self._ensure_minecraft_pack()
        hc = self._mc_ensure_hud_cache()
        np = self._np
        cw, ch = self._cw, self._ch
        sx_sc = cw / 640.0
        sy_sc = ch / 360.0

        def px(val: float) -> int:
            return int(round(val * sx_sc))

        def py(val: float) -> int:
            return int(round(val * sy_sc))

        if iid == 0:
            # Hotbar + Items + Stack Counts + Survival Hearts & Hunger
            inv_id, mode, slot = int(a0), int(a1), max(0, min(8, int(a2)))
            hb_w, hb_h = hc["hotbar"][2], hc["hotbar"][3]
            hb_x = (cw - hb_w) // 2
            hb_y = ch - hb_h - py(6)
            self._mc_paste(hc["hotbar"], hb_x, hb_y)
            sel_x = hb_x - px(4) + px(slot * 40)
            self._mc_paste(hc["hotbar_sel"], sel_x, hb_y - py(1))

            if 0 <= inv_id < len(self.prog.arrays):
                ia = self.prog.arrays[inv_id]
                inv_slice = self.ary_pool[ia.base:ia.base + min(ia.size, 36)]
                items32 = hc["items32"]
                for s_i in range(9):
                    it_id = int(round(float(inv_slice[s_i]))) if s_i < len(inv_slice) else 0
                    cnt = int(round(float(inv_slice[9 + s_i]))) if (9 + s_i) < len(inv_slice) else 0
                    if 1 <= it_id < len(items32) and (mode == 1 or cnt > 0):
                        ix = hb_x + px(6 + s_i * 40)
                        iy = hb_y + py(6)
                        self._mc_paste(items32[it_id], ix, iy)
                        if mode == 0 and cnt > 1:
                            self._mc_draw_text(ix + px(16), iy + py(20), str(min(99, cnt)), (255, 255, 255), scale=1)
                act_id = int(round(float(inv_slice[slot]))) if slot < len(inv_slice) else 0
                if 1 <= act_id < len(self._MC_ITEM_NAMES):
                    anm = self._MC_ITEM_NAMES[act_id]
                    self._mc_draw_text((cw - len(anm) * 6 * (2 if cw >= 480 else 1)) // 2, hb_y - py(38), anm, (255, 245, 190), scale=2 if cw >= 480 else 1)

            if mode == 0 and hasattr(self, "_mc_last_v_id"):
                va = self.prog.arrays[self._mc_last_v_id]
                vv = self.ary_pool[va.base:va.base + 24]
                hp = max(0, min(20, int(round(float(vv[17])))))
                hung = max(0, min(20, int(round(float(vv[18])))))
                hy_bar = hb_y - py(20)
                for hi in range(10):
                    hx_pos = hb_x + px(hi * 16)
                    if hp >= (hi + 1) * 2:
                        self._mc_paste(hc["heart_full"], hx_pos, hy_bar)
                    elif hp == hi * 2 + 1:
                        self._mc_paste(hc["heart_half"], hx_pos, hy_bar)
                    else:
                        self._mc_paste(hc["heart_bg"], hx_pos, hy_bar)

                    fx_pos = hb_x + hb_w - px(16 + hi * 16)
                    if hung >= (hi + 1) * 2:
                        self._mc_paste(hc["food_full"], fx_pos, hy_bar)
                    elif hung == hi * 2 + 1:
                        self._mc_paste(hc["food_half"], fx_pos, hy_bar)
                    else:
                        self._mc_paste(hc["food_bg"], fx_pos, hy_bar)

        elif iid == 1:
            # Center Crosshair + Hurt Flash + Held 1st-Person Block/Tool in Bottom-Right Hand
            held_id, swing_c, bob_c = int(a0), float(a1) / 100.0, float(a2) / 100.0
            chw, chh = hc["crosshair"][2], hc["crosshair"][3]
            self._mc_paste(hc["crosshair"], (cw - chw) // 2, (ch - chh) // 2)
            if bob_c < 0.0:
                self.rgb_fb[:, :] = np.clip(self.rgb_fb.astype(np.float32) * 0.72 + np.array([210.0, 20.0, 20.0], dtype=np.float32) * 0.28, 0, 255).astype(np.uint8)
                bob_c = 0.0
            bob_x = int(math.sin(bob_c) * px(8))
            bob_y = int(abs(math.cos(bob_c)) * py(7))
            sw_y = int(math.sin(min(1.0, max(0.0, swing_c)) * math.pi) * py(48))
            sw_x = int(math.sin(min(1.0, max(0.0, swing_c)) * math.pi) * px(36))
            items96 = hc["items96"]
            if 1 <= held_id < len(items96):
                hx_hand = cw - px(124) - sw_x + bob_x
                hy_hand = ch - py(122) + bob_y + sw_y
                self._mc_paste(items96[held_id], hx_hand, hy_hand)
            else:
                ax0 = max(0, cw - px(96) - sw_x + bob_x)
                ay0 = max(0, ch - py(78) + bob_y + sw_y)
                self.rgb_fb[ay0:min(ch, ay0 + py(84)), ax0:min(cw, ax0 + px(46))] = (196, 146, 118)

        elif iid == 2:
            # Always-visible crisp FPS counter + full F3 Debug Screen
            fps_v, v_id, f3_on = max(0, int(a0)), int(a1), int(a2)
            self._mc_last_v_id = v_id
            sc = 2 if cw >= 480 else 1
            if 0 <= v_id < len(self.prog.arrays):
                va = self.prog.arrays[v_id]
                vv = self.ary_pool[va.base:va.base + min(va.size, 40)]
                mode = int(round(float(vv[16])))
                flying = int(round(float(vv[31])))
                tag = f"FPS: {fps_v} - {'CREATIVE' if mode else 'SURVIVAL'}{' [FLY]' if flying else ''}"
                bw, bh = px(8 + len(tag) * 6 * sc), py(10 * sc)
                self.rgb_fb[py(4):py(4) + bh, px(4):px(4) + bw] = (self.rgb_fb[py(4):py(4) + bh, px(4):px(4) + bw].astype(np.uint16) >> 1).astype(np.uint8)
                fps_col = (110, 245, 120) if fps_v >= 28 else ((250, 210, 75) if fps_v >= 15 else (255, 100, 100))
                self._mc_draw_text(px(8), py(7), tag, fps_col, scale=sc)

                if f3_on == 1:
                    px_f, py_f, pz_f = float(vv[0]), float(vv[1]), float(vv[2])
                    yaw_d = (math.degrees(float(vv[3])) % 360.0)
                    pit_d = math.degrees(float(vv[4]))
                    card = "EAST (+X)" if (yaw_d < 45 or yaw_d >= 315) else ("SOUTH (+Z)" if yaw_d < 135 else ("WEST (-X)" if yaw_d < 225 else "NORTH (-Z)"))
                    lines_f3 = [
                        "MINECRAFT 1.20.2-COMPAT (UCAT V7 ENGINE)",
                        f"{fps_v} FPS / DT: {float(vv[39]):.1f} MS / NATIVE X64",
                        f"XYZ: {px_f:.2f} / {py_f:.2f} / {pz_f:.2f}",
                        f"FACING: {card} ({yaw_d:.1f} / {pit_d:.1f})",
                        f"TARGET: [{int(vv[8])},{int(vv[9])},{int(vv[10])}] ID={int(vv[14])} BRK={int(float(vv[15])*100)}%",
                        f"WORLD: 32X14X32 / TOD={float(vv[6]):.2f} / MOBS={int(vv[35])}",
                        "F1=HUD F3=DBG F5=CAM G=MODE F=FLY E=INV C=TIME ESC=PAUSE",
                    ]
                    box_h = py(12 + len(lines_f3) * 11)
                    self.rgb_fb[py(26):py(26) + box_h, px(4):px(425)] = (self.rgb_fb[py(26):py(26) + box_h, px(4):px(425)].astype(np.uint16) * 2 // 5).astype(np.uint8)
                    for li, lt in enumerate(lines_f3):
                        self._mc_draw_text(px(8), py(29 + li * 11), lt, (235, 240, 248) if li else (255, 224, 96), scale=1)

        elif iid == 3:
            # Creative / Block Palette Overlay (E)
            inv_cursor, slot, inv_id = max(1, min(29, int(a0))), int(a1), int(a2)
            gx, gy, gw, gh = px(108), py(38), px(424), py(244)
            self.rgb_fb[gy:gy + gh, gx:gx + gw] = (self.rgb_fb[gy:gy + gh, gx:gx + gw].astype(np.uint16) // 3 + 12).astype(np.uint8)
            self.rgb_fb[gy:gy + py(2), gx:gx + gw] = (210, 215, 224)
            self.rgb_fb[gy + gh - py(2):gy + gh, gx:gx + gw] = (210, 215, 224)
            self.rgb_fb[gy:gy + gh, gx:gx + px(2)] = (210, 215, 224)
            self.rgb_fb[gy:gy + gh, gx + gw - px(2):gx + gw] = (210, 215, 224)
            self._mc_draw_text(gx + px(14), gy + py(10), f"INVENTORY & BLOCKS -> SLOT {slot + 1}: {self._MC_ITEM_NAMES[inv_cursor].upper()}", (255, 224, 96), scale=1)
            self._mc_draw_text(gx + px(14), gy + py(22), "ARROWS=MOVE  ENTER/SPACE=EQUIP  1-9=SLOT  E=CLOSE", (185, 215, 248), scale=1)
            items_arr = mc["items"]
            for idx_b in range(1, 30):
                cell_i = idx_b - 1
                col_c = cell_i % 8
                row_r = cell_i // 8
                bx = gx + px(24 + col_c * 48)
                by = gy + py(44 + row_r * 46)
                bg_c = (120, 156, 215) if idx_b == inv_cursor else (64, 68, 76)
                self.rgb_fb[by:by + py(38), bx:bx + px(38)] = bg_c
                self._sp_blit_rgba(items_arr[idx_b], bx + px(3), by + py(3), px(32), py(32), 1.0)

        elif iid == 4:
            # Pause / Respawn Overlay
            paused, hp, _mode = int(a0), int(a1), int(a2)
            if hp <= 0:
                self.rgb_fb[:, :] = (self.rgb_fb.astype(np.uint16) // 3 + np.array([64, 8, 8], dtype=np.uint16)).clip(0, 255).astype(np.uint8)
                self._mc_draw_text(px(230), py(128), "YOU DIED!", (255, 85, 85), scale=2)
                self._mc_draw_text(px(190), py(168), "PRESS [R] TO RESPAWN AT SPAWN", (245, 245, 245), scale=1)
            elif paused == 1:
                gx, gy, gw, gh = px(110), py(48), px(420), py(224)
                self.rgb_fb[:, :] = (self.rgb_fb.astype(np.uint16) // 2).astype(np.uint8)
                self.rgb_fb[gy:gy + gh, gx:gx + gw] = (28, 32, 42)
                self._mc_draw_text(px(230), py(66), "MINECRAFT PAUSED", (255, 224, 96), scale=2)
                help_lns = [
                    "WASD: MOVE   CTRL: SPRINT   SHIFT: SNEAK",
                    "SPACE: JUMP / 2X FLY   MOUSE / ARROWS: LOOK",
                    "L-CLICK: BREAK / ATTACK   R-CLICK: PLACE / EAT",
                    "1-9 / WHEEL: HOTBAR   B / M-CLICK: PICK BLOCK",
                    "E: BLOCK PALETTE   G: SURVIVAL/CREATIVE   F: FLY",
                    "Q: DROP   C: TIME   F1: HUD   F3: DEBUG   F5: 3RD-P",
                    "PRESS [ESC] TO RESUME   [R] RESET POS",
                ]
                for hi, hl in enumerate(help_lns):
                    self._mc_draw_text(gx + px(22), gy + py(52 + hi * 22), hl, (220, 230, 245), scale=1)

    def _service_events(self) -> Optional[str]:
        if self.stack:
            return None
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
                if t.get("repeat"):
                    t["fire_ms"] = now + max(1, int(t.get("period_ms", 1)))
                else:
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
                res = self._trap_or_return("UCAT_ERR_CLEARED_FUNC")
                if res is not None:
                    self.halted = True
                    return res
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
                    res = self._trap_or_return("UCAT_ERR_ARRAY_OOB")
                    if res is not None:
                        return res
                    continue
                self.stack.append(self.ary_pool[ary.base + idx])
            elif op == OP_ARY_STORE:
                aid = code[self.pc]
                self.pc += 1
                val = f32(self.stack.pop())
                idx = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if idx < 0 or idx >= ary.size:
                    res = self._trap_or_return("UCAT_ERR_ARRAY_OOB")
                    if res is not None:
                        return res
                    continue
                self.ary_pool[ary.base + idx] = val
            elif op == OP_ARY_LOAD2D:
                aid = code[self.pc]
                self.pc += 1
                iy = int(self.stack.pop())
                ix = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if ix < 0 or iy < 0 or ix >= ary.dim_x or iy >= ary.dim_y:
                    res = self._trap_or_return("UCAT_ERR_ARRAY_OOB")
                    if res is not None:
                        return res
                    continue
                self.stack.append(self.ary_pool[ary.base + iy * ary.dim_x + ix])
            elif op == OP_ARY_STORE2D:
                aid = code[self.pc]
                self.pc += 1
                val = f32(self.stack.pop())
                iy = int(self.stack.pop())
                ix = int(self.stack.pop())
                ary = self.prog.arrays[aid]
                if ix < 0 or iy < 0 or ix >= ary.dim_x or iy >= ary.dim_y:
                    res = self._trap_or_return("UCAT_ERR_ARRAY_OOB")
                    if res is not None:
                        return res
                    continue
                self.ary_pool[ary.base + iy * ary.dim_x + ix] = val
            elif op == OP_CRA:
                self.regs = [0.0, 0.0, 0.0, 0.0]
                self.last_x = 0
                self.last_y = 0
                self.text_x = 2
                self.text_y = 2
                self.fog_dist = 0.0
                self.fog_rgb = (6, 4, 10)
                self.fb[:] = b"\x00" * len(self.fb)
                self.color_mode = False
                self.pc_rgb_mode = False
                if self.cfb is not None:
                    self.cfb.fill(0)
                if self.rgb_fb is not None:
                    self.rgb_fb.fill(0)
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
                    res = self._trap_or_return("UCAT_ERR_DIV_ZERO")
                    if res is not None:
                        return res
                    continue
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
                    res = self._trap_or_return("UCAT_ERR_DIV_ZERO")
                    if res is not None:
                        return res
                    continue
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
                self._log_screen(self._read_str(soff))
            elif op == OP_PRINT_VAR:
                rid = code[self.pc]
                self.pc += 1
                self._log_screen(self._fmt_num(self.regs[rid]))
            elif op == OP_PRINT_VAL:
                self._log_screen(self._fmt_num(self.stack.pop()))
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
                if self.pc_rgb_mode and self.rgb_fb is not None:
                    self.rgb_fb[:, :] = self._pack.PLAYPAL_RGB[cf]
            elif op == OP_SET_COLOR:
                self.color_mode = True
                self.draw_color = int(self.stack.pop()) & 0xFF
                self._ensure_color()
                self.draw_rgb = tuple(int(c) for c in self._pack.PLAYPAL_RGB[self.draw_color])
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
            elif op == OP_SET_PACK:
                pid = max(0, int(self.stack.pop()))
                old = self.ppu_pack
                self.ppu_pack = pid
                if pid != old:
                    self.cfb = None
                    self.display_cfb = None
                    self.rgb_fb = None
                    self.display_rgb_fb = None
                    if pid == 1:
                        self._ensure_spooky_pack()
                        self._init_grid_cache()
                    elif pid == 2:
                        self._ensure_minecraft_pack()
                        self._init_grid_cache()
                    self.audio_events.append(("pack", pid))
            elif op == OP_SET_FOG:
                bf = int(max(0, min(255, int(self.stack.pop()))))
                gf = int(max(0, min(255, int(self.stack.pop()))))
                rf = int(max(0, min(255, int(self.stack.pop()))))
                df = float(self.stack.pop())
                self.fog_dist = df
                self.fog_rgb = (rf, gf, bf)
            elif op == OP_SCARE:
                opt = int(self.stack.pop())
                sy = int(self.stack.pop())
                sx = int(self.stack.pop())
                uid = int(self.stack.pop())
                self._sp_scare(uid, sx, sy, opt)
            elif op == OP_SET_FIXED:
                self.fixed_mode = (self.stack.pop() != 0.0)
            elif op == OP_TO_INT:
                self.stack.append(float(int(self.stack.pop())))
            elif op == OP_QMUL:
                b, a = self.stack.pop(), self.stack.pop()
                qa = int(round(a * 65536.0))
                qb = int(round(b * 65536.0))
                self.stack.append(f32(((qa * qb) >> 16) / 65536.0))
            elif op == OP_QDIV:
                b, a = self.stack.pop(), self.stack.pop()
                qb = int(round(b * 65536.0))
                if qb == 0:
                    self.last_err = "UCAT_ERR_DIV_ZERO"
                    return self.last_err
                qa = int(round(a * 65536.0))
                qres = int((qa << 16) / qb)
                self.stack.append(f32(qres / 65536.0))
            elif op == OP_IMUL:
                b, a = self.stack.pop(), self.stack.pop()
                ia, ib = int(a), int(b)
                prod = ((ia * ib) & 0xFFFFFFFF)
                if prod & 0x80000000:
                    prod -= 0x100000000
                self.stack.append(f32(prod))
            elif op == OP_IDIV:
                b, a = self.stack.pop(), self.stack.pop()
                ib = int(b)
                if ib == 0:
                    self.last_err = "UCAT_ERR_DIV_ZERO"
                    return self.last_err
                self.stack.append(f32(int(int(a) / ib)))
            elif op == OP_ENTER_ARGS:
                argc = min(UCAT_MAX_FUNC_ARGS, code[self.pc])
                self.pc += 1
                csp_i = len(self.call_stack)
                base = csp_i * UCAT_MAX_FRAME_LOCALS if csp_i < UCAT_CALL_STACK_SIZE else 0
                for ai in range(argc - 1, -1, -1):
                    self.locals[base + ai] = self.stack.pop()
            elif op == OP_LOAD_LOCAL:
                slot = code[self.pc]
                self.pc += 1
                csp_i = len(self.call_stack)
                base = csp_i * UCAT_MAX_FRAME_LOCALS if csp_i < UCAT_CALL_STACK_SIZE else 0
                self.stack.append(self.locals[base + (slot if slot < UCAT_MAX_FRAME_LOCALS else 0)])
            elif op == OP_STORE_LOCAL:
                slot = code[self.pc]
                self.pc += 1
                csp_i = len(self.call_stack)
                base = csp_i * UCAT_MAX_FRAME_LOCALS if csp_i < UCAT_CALL_STACK_SIZE else 0
                self.locals[base + (slot if slot < UCAT_MAX_FRAME_LOCALS else 0)] = f32(self.stack.pop())
            elif op == OP_TILEMAP:
                map_id = code[self.pc]
                tiles_id = code[self.pc + 1]
                self.pc += 2
                opt = int(self.stack.pop())
                tsz = int(self.stack.pop())
                cy = self.stack.pop()
                cx = self.stack.pop()
                self._ppu_tilemap(map_id, tiles_id, cx, cy, tsz, opt)
            elif op == OP_SPRITE2D:
                sid = code[self.pc]
                self.pc += 1
                flags = int(self.stack.pop())
                sz = int(self.stack.pop())
                sy = self.stack.pop()
                sx = self.stack.pop()
                spr_id = int(self.stack.pop())
                self._ppu_sprite2d(sid, spr_id, sx, sy, sz, flags)
            elif op == OP_MML:
                soff = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                mml_txt = self._read_str(soff)
                self.mml_active = mml_txt.strip().lower() not in ("stop", "off", "")
                self.regs[REG_N] = 1.0 if self.mml_active else 0.0
                self.audio_events.append(("mml", mml_txt))
                self.syscalls.append(f"#mml({mml_txt!r})")
            elif op == OP_COMM_BUF:
                bus = code[self.pc] & 1
                aid = code[self.pc + 1]
                self.pc += 2
                ch = int(self.stack.pop())
                len_p = int(self.stack.pop())
                mode = int(self.stack.pop())
                self._handle_comm_buf(bus, aid, mode, len_p, ch)
            elif op == OP_DUP:
                self.stack.append(self.stack[-1])
            elif op == OP_RET_VAL:
                self.ret_val = f32(self.stack.pop())
                if not self.call_stack:
                    self.halted = True; self.last_err = "OK"; return "OK"
                ret_pc, irq_flag = self.call_stack.pop()
                if irq_flag:
                    self.irq_active &= ~(1 << (irq_flag - 1))
                self.pc = ret_pc
            elif op == OP_PUSH_RET:
                self.stack.append(self.ret_val)
            elif op == OP_NOT:
                self.stack.append(1.0 if self.stack.pop() == 0.0 else 0.0)
            elif op == OP_BITWISE:
                sub = code[self.pc]; self.pc += 1
                if sub == 6:
                    iv = ~int(self.stack.pop())
                    self.stack.append(f32(iv))
                else:
                    b, a = int(self.stack.pop()), int(self.stack.pop())
                    ua, ub = a & 0xFFFFFFFF, b & 0xFFFFFFFF
                    if sub == 0:
                        rv = ua & ub
                    elif sub == 1:
                        rv = ua | ub
                    elif sub == 2:
                        rv = (~(ua | ub)) & 0xFFFFFFFF
                    elif sub == 3:
                        rv = ua ^ ub
                    elif sub == 4:
                        rv = (ua << (ub & 31)) & 0xFFFFFFFF
                    elif sub == 5:
                        rv = (ua >> (ub & 31)) & 0xFFFFFFFF
                    else:
                        rv = 0
                    if rv & 0x80000000:
                        rv -= 0x100000000
                    self.stack.append(f32(rv))
            elif op == OP_MATH_EXT:
                sub = code[self.pc]; self.pc += 1
                val = self._exec_math_ext(sub)
                if val is None:
                    res = self._trap_or_return("UCAT_ERR_DOMAIN")
                    if res is not None:
                        return res
                    continue
                self.stack.append(val)
            elif op == OP_STR_LIT:
                mode, sid = code[self.pc], code[self.pc + 1]
                soff = struct.unpack("<H", code[self.pc + 2:self.pc + 4])[0]
                self.pc += 4
                txt = self._read_str(soff)
                if sid < UCAT_MAX_STR_VARS:
                    if mode == 0:
                        self.str_vars[sid] = txt[:UCAT_STR_VAR_LEN - 1]
                    else:
                        self.str_vars[sid] = (self.str_vars[sid] + txt)[:UCAT_STR_VAR_LEN - 1]
                if mode != 0:
                    self.stack.append(float(len(self.str_vars[sid])) if sid < UCAT_MAX_STR_VARS else 0.0)
            elif op == OP_STR_OP:
                sub, asid, bsid = code[self.pc], code[self.pc + 1], code[self.pc + 2]
                self.pc += 3
                if sub == 0 and asid < UCAT_MAX_STR_VARS and bsid < UCAT_MAX_STR_VARS:
                    self.str_vars[asid] = self.str_vars[bsid]
                elif sub == 1:
                    src = self.str_vars[bsid] if bsid < UCAT_MAX_STR_VARS else self.fmt_buf
                    if asid < UCAT_MAX_STR_VARS:
                        self.str_vars[asid] = (self.str_vars[asid] + src)[:UCAT_STR_VAR_LEN - 1]
                    self.stack.append(float(len(self.str_vars[asid])) if asid < UCAT_MAX_STR_VARS else 0.0)
                elif sub == 2:
                    self.stack.append(float(len(self.str_vars[asid])) if asid < UCAT_MAX_STR_VARS else 0.0)
                elif sub == 3:
                    cnt, st = int(self.stack.pop()), int(self.stack.pop())
                    if asid < UCAT_MAX_STR_VARS and bsid < UCAT_MAX_STR_VARS:
                        st = max(0, st)
                        self.str_vars[asid] = self.str_vars[bsid][st:st + max(0, cnt)][:UCAT_STR_VAR_LEN - 1]
                        self.stack.append(float(len(self.str_vars[asid])))
                    else:
                        self.stack.append(0.0)
                elif sub == 4:
                    hay = self.str_vars[asid] if asid < UCAT_MAX_STR_VARS else ""
                    ndl = self.str_vars[bsid] if bsid < UCAT_MAX_STR_VARS else self.fmt_buf
                    self.stack.append(float(hay.find(ndl)))
                elif sub == 5:
                    sa = self.str_vars[asid] if asid < UCAT_MAX_STR_VARS else ""
                    sb = self.str_vars[bsid] if bsid < UCAT_MAX_STR_VARS else self.fmt_buf
                    self.stack.append(-1.0 if sa < sb else (1.0 if sa > sb else 0.0))
                elif sub == 6:
                    c = int(self.stack.pop()) & 0xFF
                    if asid < UCAT_MAX_STR_VARS:
                        self.str_vars[asid] = chr(c)
                    self.stack.append(1.0)
                elif sub == 7:
                    idx = int(self.stack.pop())
                    s = self.str_vars[asid] if asid < UCAT_MAX_STR_VARS else ""
                    self.stack.append(float(ord(s[idx])) if 0 <= idx < len(s) else -1.0)
                elif sub == 8:
                    v = self.stack.pop()
                    if asid < UCAT_MAX_STR_VARS:
                        self.str_vars[asid] = self._fmt_num(v)[:UCAT_STR_VAR_LEN - 1]
                    self.stack.append(float(len(self.str_vars[asid])) if asid < UCAT_MAX_STR_VARS else 0.0)
                elif sub == 9:
                    s = self.str_vars[asid].strip() if asid < UCAT_MAX_STR_VARS else ""
                    try:
                        self.stack.append(f32(float(s)))
                    except ValueError:
                        self.stack.append(0.0)
                elif sub == 10 and asid < UCAT_MAX_STR_VARS:
                    self._log_screen(self.str_vars[asid])
                elif sub == 11 and asid < UCAT_MAX_STR_VARS:
                    if bsid:
                        wy, wx = int(self.stack.pop()), int(self.stack.pop())
                    else:
                        wx, wy = self.text_x, self.text_y
                    self._draw_text(wx, wy, self.str_vars[asid], not bool(bsid))
                elif sub in (12, 13):
                    prm = (self.str_vars[bsid] if bsid < UCAT_MAX_STR_VARS else self.fmt_buf) if sub == 13 else ""
                    if sub == 13 and prm:
                        self._log_screen(prm)
                    if asid < UCAT_MAX_STR_VARS:
                        if self.input_queue:
                            line_in = self.input_queue.pop(0)
                        elif self.input_prompt_fn is not None:
                            line_in = str(self.input_prompt_fn(prm) or "")
                        else:
                            try:
                                line_in = input(prm) if sys.stdin and not sys.stdin.closed else ""
                            except Exception:
                                line_in = ""
                        self.str_vars[asid] = line_in[:UCAT_STR_VAR_LEN - 1]
                        self.stack.append(float(len(self.str_vars[asid])))
                    else:
                        self.stack.append(0.0)
            elif op == OP_FMT:
                sub, arg = code[self.pc], code[self.pc + 1]
                soff = struct.unpack("<H", code[self.pc + 2:self.pc + 4])[0]
                self.pc += 4
                if sub == 0:
                    self.fmt_buf = ""
                elif sub == 1:
                    self.fmt_buf = (self.fmt_buf + self._read_str(soff))[:UCAT_STR_VAR_LEN - 1]
                elif sub == 2:
                    self.fmt_buf = (self.fmt_buf + self._fmt_num(self.stack.pop()))[:UCAT_STR_VAR_LEN - 1]
                elif sub == 3 and arg < UCAT_MAX_STR_VARS:
                    self.fmt_buf = (self.fmt_buf + self.str_vars[arg])[:UCAT_STR_VAR_LEN - 1]
                elif sub == 4:
                    self._log_screen(self.fmt_buf)
                elif sub == 5:
                    if arg:
                        wy, wx = int(self.stack.pop()), int(self.stack.pop())
                    else:
                        wx, wy = self.text_x, self.text_y
                    self._draw_text(wx, wy, self.fmt_buf, not bool(arg))
                elif sub == 6:
                    if arg < UCAT_MAX_STR_VARS:
                        self.str_vars[arg] = self.fmt_buf[:UCAT_STR_VAR_LEN - 1]
                    self.stack.append(float(len(self.fmt_buf)))
            elif op == OP_ARY_UTIL:
                sub, aid0, aid1 = code[self.pc], code[self.pc + 1], code[self.pc + 2]
                self.pc += 3
                if aid0 >= len(self.prog.arrays):
                    self.stack.append(-1.0 if sub == 3 else 0.0)
                else:
                    a0 = self.prog.arrays[aid0]
                    if sub == 0:
                        val = f32(self.stack.pop())
                        for i in range(a0.size):
                            self.ary_pool[a0.base + i] = val
                        self.stack.append(float(a0.size))
                    elif sub == 1:
                        cnt = max(0, int(self.stack.pop()))
                        if aid1 < len(self.prog.arrays):
                            a1 = self.prog.arrays[aid1]
                            lim = min(cnt, a0.size, a1.size)
                            self.ary_pool[a0.base:a0.base + lim] = list(self.ary_pool[a1.base:a1.base + lim])
                            self.stack.append(float(lim))
                        else:
                            self.stack.append(0.0)
                    elif sub == 2:
                        self.stack.append(float(a0.size))
                    elif sub == 3:
                        val = f32(self.stack.pop())
                        hit = -1
                        for i in range(a0.size):
                            if self.ary_pool[a0.base + i] == val:
                                hit = i; break
                        self.stack.append(float(hit))
                    elif sub == 4:
                        seg = sorted(self.ary_pool[a0.base:a0.base + a0.size])
                        self.ary_pool[a0.base:a0.base + a0.size] = seg
                        self.stack.append(float(a0.size))
            elif op == OP_TRY_BEGIN:
                catch_pc = struct.unpack("<H", code[self.pc:self.pc + 2])[0]
                self.pc += 2
                if len(self.try_stack) >= UCAT_TRY_STACK_SIZE:
                    self.last_err = "UCAT_ERR_CALL_OVERFLOW"
                    return self.last_err
                self.try_stack.append((catch_pc, len(self.stack), len(self.call_stack)))
            elif op == OP_TRY_END:
                if self.try_stack:
                    self.try_stack.pop()
            elif op == OP_SYS_IO:
                sub, arg0, arg1 = code[self.pc], code[self.pc + 1], code[self.pc + 2]
                self.pc += 3
                err_s, val = self._exec_sys_io(sub, arg0, arg1)
                if err_s is not None:
                    res = self._trap_or_return(err_s)
                    if res is not None:
                        return res
                    continue
                self.stack.append(val)
            elif op == OP_DISPLAY_UNTIL:
                now_fl = self.now_ms_fn()
                self.frame_dt_ms = float(max(0, now_fl - self.prev_flush_ms))
                self.prev_flush_ms = now_fl
                if self.color_mode and self.cfb is not None:
                    self._np.copyto(self.display_cfb, self.cfb)
                    if self.pc_rgb_mode and self.rgb_fb is not None and self.display_rgb_fb is not None:
                        self._np.copyto(self.display_rgb_fb, self.rgb_fb)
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
                if kid == 255:
                    pressed = False
                    for kidx in range(1, 255):
                        if self.keys[kidx] or self.latched_keys[kidx]:
                            self.latched_keys[kidx] = False
                            self.last_key = kidx
                            pressed = True
                            break
                else:
                    pressed = self.keys[kid] or self.latched_keys[kid]
                    self.latched_keys[kid] = False
                    if pressed:
                        self.last_key = kid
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
                if sid == SYSCALLS.get("pwm"):
                    self.audio_events.append(("sfx", int(self.regs[0])))
                elif sid == SYSCALLS.get("mus"):
                    self.music_track = int(self.regs[0])
                    self.audio_events.append(("mus", self.music_track))
                self.syscalls.append(f"O(#{cmd}) [id={sid}] N={self.regs[0]:g} X={self.regs[1]:g} Y={self.regs[2]:g} Z={self.regs[3]:g}")
            elif op == OP_SCREEN_TARGET:
                self.screen_target = code[self.pc]
                self.pc += 1
            elif op == OP_CLS:
                self.text_x = 2
                self.text_y = 2
                self.last_x = 0
                self.last_y = 0
                self.fb[:] = b"\x00" * len(self.fb)
                if self.color_mode and self.cfb is not None:
                    self.cfb.fill(0)
                    if self.pc_rgb_mode and self.rgb_fb is not None:
                        self.rgb_fb.fill(0)
            elif op == OP_SET_RGB:
                b_c, g_c, r_c = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
                self._set_rgb_color(r_c, g_c, b_c)
            elif op == OP_WPRINT_STR:
                hxy = code[self.pc]
                soff = struct.unpack("<H", code[self.pc + 1:self.pc + 3])[0]
                self.pc += 3
                wx, wy = (int(self.stack.pop()), int(self.stack.pop())) if hxy else (self.text_y, self.text_x)
                # Note stack order when hxy=1: first pop=y, second pop=x
                if hxy:
                    wy, wx = wx, wy
                self._draw_text(wx, wy, self._read_str(soff), not bool(hxy))
            elif op == OP_WPRINT_VAL:
                hxy = code[self.pc]
                self.pc += 1
                val = self.stack.pop()
                if hxy:
                    wy, wx = int(self.stack.pop()), int(self.stack.pop())
                else:
                    wx, wy = self.text_x, self.text_y
                self._draw_text(wx, wy, self._fmt_num(val), not bool(hxy))
            elif op == OP_LINE:
                y1, x1, y0, x0 = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
                self._draw_line(x0, y0, x1, y1)
                self.last_x, self.last_y = x1, y1
            elif op == OP_RECT:
                h, w, y, x = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
                self._draw_rect(x, y, w, h)
            elif op == OP_BOX:
                h, w, y, x = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
                self._draw_box(x, y, w, h)
            elif op == OP_CIRCLE:
                filled = bool(code[self.pc])
                self.pc += 1
                r, cy, cx = int(self.stack.pop()), int(self.stack.pop()), int(self.stack.pop())
                self._draw_circle(cx, cy, r, filled)
            elif op == OP_SOUND:
                mode = code[self.pc]
                self.pc += 1
                if mode == 0:
                    sid = int(self.stack.pop())
                    self.audio_events.append(("sfx", sid))
                    self.syscalls.append(f"#sfx({sid})")
                elif mode == 1:
                    ms, freq = float(self.stack.pop()), float(self.stack.pop())
                    self.audio_events.append(("tone", freq, ms, 0))
                    self.syscalls.append(f"#beep({freq:g}, {ms:g})")
                else:
                    wv, ms, freq = int(self.stack.pop()), float(self.stack.pop()), float(self.stack.pop())
                    self.audio_events.append(("tone", freq, ms, wv))
                    self.syscalls.append(f"#tone({freq:g}, {ms:g}, w={wv})")
            elif op == OP_MUSIC:
                tid = int(self.stack.pop())
                self.music_track = tid
                self.audio_events.append(("mus", tid))
                self.syscalls.append(f"#mus({tid})")
            elif op == OP_RAND:
                mx = self.stack.pop()
                rv = self.rng_state or 0x13579BDF
                rv ^= (rv << 13) & 0xFFFFFFFF
                rv ^= (rv >> 17) & 0xFFFFFFFF
                rv ^= (rv << 5) & 0xFFFFFFFF
                self.rng_state = rv
                if mx >= 1.0:
                    self.stack.append(float(rv % int(mx)))
                else:
                    self.stack.append(f32((rv & 0xFFFF) / 65536.0))
            elif op == OP_INPUT_VAL:
                kind = code[self.pc]
                self.pc += 1
                if kind == 0:
                    self.stack.append(f32(max(0, self.now_ms_fn() - self.start_ms)))
                elif kind == 1:
                    self.stack.append(float(self.mouse_x))
                elif kind == 2:
                    self.stack.append(float(self.mouse_y))
                else:
                    self.stack.append(float(self.last_key))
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

    # 5. UCAT v4 Screen routing, #w bitmap text, geometry, true RGB colors, sound & full keyboard
    v4_prog = compile_ucat("""
        #screenti83 E(TI ONLY)
        #screenpc E(PC ONLY)
        #screen E(BOTH TARGETS)
        #cls
        #color(cyan)
        #rgb(255, 100, 50)
        #rect(4, 4, 20, 12)
        #box(2, 2, 24, 16)
        #line(0, 0, 40, 20)
        #circle(60, 25, 8)
        #disc(80, 25, 6)
        #w("UCAT V4")
        #w(10, 40, V(77))
        #sfx(1)
        #beep(440, 30)
        #tone(880, 30, 2)
        #mus(6)
        N = #rand(10)
        X = #time
        Y = #mousex W #mousey
        IUC(Shift) If( Z = V(9) )
        IUC(Any)   If( Z = Z W V(1) )
        Z = Z W #lastkey
        U
        #halt
    """)
    v4_vm = UcatVM(v4_prog)
    v4_vm.mouse_x = 12
    v4_vm.mouse_y = 18
    v4_vm.keys[KEYS["shift"]] = True
    assert v4_vm.run(2000, yield_on_frame=True) in ("FRAME", "OK")
    assert v4_vm.run(2000, yield_on_frame=False) == "OK"
    assert v4_vm.logs == ["TI ONLY", "PC ONLY", "BOTH TARGETS"]
    assert v4_vm.log_targets == [1, 2, 3]
    assert v4_vm.pc_rgb_mode and v4_vm.display_rgb_fb is not None
    assert tuple(int(c) for c in v4_vm.display_rgb_fb[8, 10]) == (255, 100, 50)
    assert v4_vm.regs[REG_Y] == 30.0
    assert v4_vm.regs[REG_Z] == 10.0 + KEYS["shift"]
    assert len(v4_vm.audio_events) == 4 and v4_vm.music_track == 6

    # v5 Spooky Mansion PPU Pack 1 + Fog / Flashlight Cone + RGBA Scares self-test
    v5_src = """
    #ARY(mp) X=V(5) Y=V(5)
    #ARY(zb) X=V(160) Y=V(1)
    @init
        X = V(0)
        @m_lp
            N = X Mo V(5)
            Y = (X A N) R V(5)
            mp[N, Y] = V(0)
            (N E V(0) Or N E V(4) Or Y E V(0) Or Y E V(4)) If( mp[N, Y] = V(17) )
            X = X W V(1)
            (X St V(25)) If J(m_lp)
    @end
    J(init)
    #pack(1)
    #fog(-4.5, 8, 6, 12)
    Bg(V(0), V(2), V(2))
    Rc(mp, zb, V(2.5), V(2.5), V(0), V(42))
    Sp(V(0), V(3.2), V(2.5), V(0))
    #scare(5, 18, 17, 100)
    #scare(-1, 0, 0, 20)
    X = V(1)
    U
    #halt
    """
    v5_prog = compile_ucat(v5_src)
    v5_vm = UcatVM(v5_prog, hd_mode=True)
    assert v5_vm.run(10000, yield_on_frame=False) == "OK"
    assert v5_vm.ppu_pack == 1 and v5_vm.fog_dist == -4.5

    # v6 Fixed-point ALU, Parameterized Recursion, #DATA ROM, 2D Tilemap+Sprites, MML & #net/#ser
    v6_src = """
    #fixed(on)
    #DATA(lvl) X=V(6) Y=V(4) {
        0, 0, 0, 0, 0, 0,
        0, 4, 0, 0, 8, 0,
        2, 2, 2, 0, 2, 2,
        1, 1, 1, 6, 1, 1
    }
    #DATA(tx) { 10, 20, -5, 42 }
    #ARY(rx) X=V(4) Y=V(1)
    X = #qmul(V(1.5), V(2.0)) W #qdiv(V(9), V(2))
    Y = I(V(3.9)) W #imul(V(4), V(5)) W #idiv(V(17), V(3))
    Z = V(0)
    J(accum(V(4), V(10)))
    #tilemap(lvl, lvl, V(0), V(0), V(16), V(0))
    #sprite2d(lvl, V(0), V(24), V(16), V(16), V(17))
    #sprite2d(lvl, V(6), V(56), V(16), V(16), V(20))
    #mml("t140 @0 l8 o4 e e r e r c e g ; @2 l4 o2 c g c g")
    #net(0, rx, V(17777), V(0))
    #net(1, tx, V(4), V(17777))
    #net(2, rx, V(4), V(17777))
    Z = Z W N
    #net(3, rx, V(17777), V(0))
    U
    #halt
    @accum(cnt, step)
        (cnt Bt V(0)) If(
            Z = Z W step
            J(accum(cnt A V(1), step))
        )
    @end
    """
    v6_prog = compile_ucat(v6_src)
    assert len(v6_prog.arrays[0].init_data) == 24
    v6_vm = UcatVM(v6_prog, hd_mode=False)
    try:
        assert v6_vm.run(10000, yield_on_frame=False) == "OK"
        assert v6_vm.fixed_mode and v6_vm.mml_active
        assert abs(v6_vm.regs[REG_X] - 7.5) < 1e-4, v6_vm.regs
        assert abs(v6_vm.regs[REG_Y] - 28.0) < 1e-4, v6_vm.regs
        assert abs(v6_vm.regs[REG_Z] - 44.0) < 1e-4, v6_vm.regs
        assert abs(v6_vm.regs[REG_N] - 1.0) < 1e-4, v6_vm.regs
        assert v6_vm.ary_pool[v6_prog.arrays[2].base + 2] == -5.0
        assert v6_vm.ary_pool[v6_prog.arrays[2].base + 3] == 42.0
        assert v6_vm.pc_rgb_mode and v6_vm.display_rgb_fb is not None and int(v6_vm.display_rgb_fb.max()) > 0
        pcm_mml = UcatAudioEngine.compile_mml_pcm("t140 @0 l8 o4 c e g ; @2 l4 o2 c g")
        assert pcm_mml is not None and len(pcm_mml) > 1000 and int(abs(pcm_mml).max()) > 100
    finally:
        v6_vm.close()
    assert v5_vm.pc_rgb_mode and v5_vm.display_rgb_fb is not None
    assert v5_vm.display_rgb_fb.shape == (360, 640, 3)
    assert int(v5_vm.display_rgb_fb.max()) > 10

    # 7. UCAT v7 Comprehensive Language Verification (Control Flow, Bitwise, Math Ext, Strings, Structs, Enums, Files, Pack, TCP/HTTP/JSON, Try/Catch, Timers, Preprocessor)
    v7_src = """
    #define FEATURE_ON
    #if FEATURE_ON
        #ENUM(STATE) { IDLE, RUN = 10, DONE }
    #else
        #ENUM(STATE) { IDLE = 99 }
    #endif
    #STRUCT(Mob) { x, y, hp }
    #ARY(mobs) X=V(4) as Mob
    #ARY(arr)  X=V(5) Y=V(1)
    #ARY(dst)  X=V(5) Y=V(1)
    #ARY(pkt)  X=V(8) Y=V(1)
    #STR(greeting) = "HI"
    #STR(name)
    #STR(jtxt) = "{\\"score\\":777, \\"tag\\":\\"PRO\\"}"
    #STR(jout)
    #STR(req) = "GET /api/hi HTTP/1.1"
    #STR(resp)

    @compute(a, b)
        #loc(t)
        t = a W b
        Ret(t M V(2))
    @end

    @tick_fn
        Z = Z W V(1)
        #stoptimer(tick_fn)
    @end

    X = J(compute(V(3), V(4)))
    mobs[1].x = V(12)
    mobs[1].hp = STATE.RUN
    Y = mobs[1].hp W mobs[1].x
    FILL(arr, V(9))
    arr[0] = V(5) arr[1] = V(2) arr[2] = V(8)
    SORT(arr)
    COPY(dst, arr, V(3))
    N = FIND(dst, V(5)) W (LENGTH(arr) M V(10))

    Z = (V(6) AND V(3)) W (V(5) XOR V(3)) W (V(1) SHL V(3))
    Z = Z W NOT(V(0)) W CLP(Pw(V(2), V(4)), V(0), V(10)) W MIN(V(7), V(4)) W RND(V(2.6))

    For(X, V(0), V(5))(
        (X E V(2)) If( Cnt )
        (X E V(4)) If( Brk )
        Z = Z W V(1)
    )
    X = V(0)
    RUL(X E V(3))(
        X = X W V(1)
    )
    Swt(V(2))(
        Cas(V(1))( X = V(100) )
        Cas(V(2), V(3))( X = V(200) )
        Def( X = V(300) )
    )
    If(STATE.DONE E V(12))(
        Z = Z W V(1000)
    ) Elf(STATE.DONE E V(11))(
        Z = Z W V(500)
    ) Els(
        Z = Z W V(1)
    )

    TRY(
        X = X W (V(10) R V(0))
    ) CATCH(Y)(
        Z = Z W Y
    )

    STRCAT(greeting, " DEV")
    INPUT(name, "NAME?")
    FMT(resp, "{greeting} {name} X={X}")
    #screen E("LOG {name} {X}")

    #pack16(pkt, V(0), V(1234))
    Z = Z W #unpack16(pkt, V(0))
    X = #json(jtxt, "score", jout)
    #json(jtxt, "tag", name)
    #fopen(0, "appvar:s7", "w")
    #fwrite(0, name, V(3))
    #fclose(0)
    #fopen(0, "appvar:s7", "r")
    #fread(0, jout, V(3))
    #fclose(0)

    #http(2, req, resp)
    #every(5, tick_fn)
    UCW(20)
    #halt
    """
    v7_prog = compile_ucat(v7_src)
    v7_vm = UcatVM(v7_prog)
    try:
        v7_vm.push_input("HERO")
        v7_vm.set_cli_args(["ucat", "arg1"])
        assert v7_vm.run(5000, yield_on_frame=False) == "OK"
        assert v7_vm.str_vars[0] == "HI DEV", v7_vm.str_vars
        assert v7_vm.str_vars[1] == "PRO", v7_vm.str_vars
        assert v7_vm.str_vars[3] == "PRO", v7_vm.str_vars
        assert v7_vm.str_vars[5] == "/api/hi", v7_vm.str_vars
        assert abs(v7_vm.regs[REG_X] - 777.0) < 1e-4, v7_vm.regs
        assert abs(v7_vm.regs[REG_Y] - 20.0) < 1e-4, v7_vm.regs
        assert abs(v7_vm.regs[REG_N] - 51.0) < 1e-4, v7_vm.regs
        # Note: Z accumulated bitwise(2+6+8=16) + NOT(1)+CLP(10)+MIN(4)+RND(3)(=34) + For(0,1,3=3 ->37) + Elf(500 ->537) + CATCH(20 ->557) + unpack16(1234 ->1791) + tick_fn(>=1 ->1792)
        assert v7_vm.regs[REG_Z] >= 1792.0, v7_vm.regs
        assert any("LOG HERO 200" in l for l in v7_vm.logs), v7_vm.logs
        assert v7_vm.stack == [], v7_vm.stack
    finally:
        v7_vm.close()

    # v7 Extended Systems & Preprocessor checks: #clock, #argc/#argv, #dt, #pack8/32, #throw, #tcp, real #fopen/#fexists/#fdelete, #if TI83/PC
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    free_port = s.getsockname()[1]
    s.close()

    import tempfile
    with tempfile.TemporaryDirectory() as tmpd:
        fpath = os.path.join(tmpd, "v7_io.dat").replace("\\", "/")
        ext_src = f"""
        #define EX_ON
        #if TI83
            N = V(83)
        #elif EX_ON
            N = V(77)
        #else
            N = V(1)
        #endif
        #undef EX_ON
        #ifdef EX_ON
            N = V(999)
        #endif
        #ARY(b) X=V(12) Y=V(1)
        #STR(a) = "PING"
        #STR(r)
        #STR(sv)
        #STR(av)
        X = #clock(0)
        Y = #argc
        #argv(1, av)
        U
        Z = #dt
        #pack8(b, V(0), V(205))
        #pack32(b, V(4), V(70000))
        Z = #unpack8(b, V(0)) W #unpack32(b, V(4)) W Z
        TRY(
            #throw(7)
        ) CATCH(Y)(
            N = N W Y
        )
        Y = #argc W STRLEN(a)
        #fopen(0, "{fpath}", "w")
        #fwrite(0, a, V(4))
        #fclose(0)
        Z = Z W (#fexists("{fpath}") M V(1000))
        #fopen(0, "{fpath}", "r")
        #fread(0, r, V(4))
        #fclose(0)
        #fdelete("{fpath}")
        Z = Z W (#fexists("{fpath}") M V(10000))
        #tcp(0, sv, V({free_port}), V(0))
        #tcp(1, a, V({free_port}), V(1))
        #tcp(2, sv, V(2), V(0))
        #tcp(3, a, V(4), V(1))
        #tcp(4, sv, V(8), V(2))
        #tcp(5, sv, V(0), V(2))
        #tcp(5, sv, V(0), V(1))
        #tcp(5, sv, V(0), V(0))
        STRLEN(sv) E (Z = Z W V(1))
        Y = #clock(0)
        #halt
        """
        ext_pc = compile_ucat(ext_src)
        evm = UcatVM(ext_pc)
        try:
            evm.set_cli_args(["prog", "hello_v7"])
            assert evm.run(5000, yield_on_frame=False) == "OK"
            assert evm.stack == [], evm.stack
            assert abs(evm.regs[REG_N] - 84.0) < 1e-4, evm.regs
            assert evm.regs[REG_Y] >= 2024.0, evm.regs
            assert evm.str_vars[1] == "PING", evm.str_vars
            assert evm.str_vars[2] == "PING", evm.str_vars
            assert evm.str_vars[3] == "hello_v7", evm.str_vars
            assert 71205.0 <= evm.regs[REG_Z] < 72000.0, evm.regs
            assert abs(ext_vm_val := evm.regs[REG_Z] - int(evm.regs[REG_Z])) < 10.0
        finally:
            evm.close()

        ext_ti = compile_ucat(ext_src, defines={"UCAT", "TI83"})
        tvm = UcatVM(ext_ti)
        try:
            tvm.set_cli_args(["ti", "arg"])
            assert tvm.run(5000, yield_on_frame=False) == "OK"
            assert abs(tvm.regs[REG_N] - 90.0) < 1e-4, tvm.regs
        finally:
            tvm.close()

    for bad_v7 in [
        "#if PC\nX = V(1)\n",
        "TRY( X = V(1) )\n",
        "Brk\n",
        '#screen E("bad {foo bar}")\n',
        '#screen E("bad {unclosed")\n',
    ]:
        try:
            compile_ucat(bad_v7)
            raise AssertionError(f"Expected compile error for: {bad_v7!r}")
        except UcatError:
            pass

    assert len(UcatAudioEngine(enabled=False).build_meow()) > 1000
    print(f"ALL SELF-TESTS PASSED! (Snake: {len(snake_prog.code)}B, Doom: {len(doom_prog.code)}B, labels: {len(doom_prog.labels)})")
    return 0


class _WinmmMixer:
    """Real-time 22050 Hz Stereo int16 multi-voice PCM audio mixer over winmm waveOut."""

    def __init__(self, rate: int = 22050, chunk_frames: int = 1024, num_bufs: int = 3):
        self.rate = rate
        self.chunk_frames = chunk_frames
        self.num_bufs = num_bufs
        self.lock = threading.Lock()
        self.voices: List[List] = []
        self.music_pcm = None
        self.music_pos = 0
        self.music_vol = 0.55
        self.muted = False
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self._hwo = None
        self._np = None
        self._failed = (os.name != "nt")

    def _ensure_started(self) -> bool:
        if self._failed:
            return False
        if self._thread is not None and self._thread.is_alive():
            return True
        try:
            import ctypes
            import ctypes.wintypes as wt
            import numpy as np
            self._np = np
            winmm = ctypes.windll.winmm

            class WAVEFORMATEX(ctypes.Structure):
                _fields_ = [
                    ("wFormatTag", wt.WORD), ("nChannels", wt.WORD),
                    ("nSamplesPerSec", wt.DWORD), ("nAvgBytesPerSec", wt.DWORD),
                    ("nBlockAlign", wt.WORD), ("wBitsPerSample", wt.WORD),
                    ("cbSize", wt.WORD),
                ]

            class WAVEHDR(ctypes.Structure):
                _fields_ = [
                    ("lpData", ctypes.c_char_p), ("dwBufferLength", wt.DWORD),
                    ("dwBytesRecorded", wt.DWORD), ("dwUser", ctypes.POINTER(ctypes.c_ulong)),
                    ("dwFlags", wt.DWORD), ("dwLoops", wt.DWORD),
                    ("lpNext", ctypes.c_void_p), ("reserved", ctypes.POINTER(ctypes.c_ulong)),
                ]

            fmt = WAVEFORMATEX(1, 2, self.rate, self.rate * 4, 4, 16, 0)
            hwo = ctypes.c_void_p()
            rc = winmm.waveOutOpen(ctypes.byref(hwo), -1, ctypes.byref(fmt), 0, 0, 0)
            if rc != 0:
                self._failed = True
                return False
            self._hwo = hwo
            self._winmm = winmm
            self._WAVEHDR = WAVEHDR
        except Exception:
            self._failed = True
            return False

        self._stop.clear()
        self._thread = threading.Thread(target=self._pump, name="UCATWaveOutMixer", daemon=True)
        self._thread.start()
        return True

    def _fill_chunk(self) -> bytes:
        np = self._np
        n = self.chunk_frames
        if self.muted:
            return b"\x00" * (n * 4)
        mix = np.zeros((n, 2), dtype=np.float32)
        with self.lock:
            mpcm = self.music_pcm
            if mpcm is not None and len(mpcm) > 0:
                mlen = len(mpcm)
                idx = (self.music_pos + np.arange(n)) % mlen
                mix += mpcm[idx].astype(np.float32) * self.music_vol
                self.music_pos = int((self.music_pos + n) % mlen)
            alive = []
            for v in self.voices:
                vpcm, vpos, vvol = v
                rem = len(vpcm) - vpos
                take = min(n, rem)
                if take > 0:
                    mix[:take] += vpcm[vpos:vpos + take].astype(np.float32) * vvol
                    v[1] = vpos + take
                    if v[1] < len(vpcm):
                        alive.append(v)
            self.voices = alive
        clipped = np.clip(mix, -32767.0, 32767.0).astype(np.int16)
        return clipped.tobytes()

    def _pump(self) -> None:
        import ctypes
        n_bytes = self.chunk_frames * 4
        hdr_size = ctypes.sizeof(self._WAVEHDR)
        bufs = [ctypes.create_string_buffer(n_bytes) for _ in range(self.num_bufs)]
        hdrs = [self._WAVEHDR() for _ in range(self.num_bufs)]
        for i in range(self.num_bufs):
            hdrs[i].lpData = ctypes.cast(bufs[i], ctypes.c_char_p)
            hdrs[i].dwBufferLength = n_bytes
            hdrs[i].dwFlags = 0
            self._winmm.waveOutPrepareHeader(self._hwo, ctypes.byref(hdrs[i]), hdr_size)
            raw = self._fill_chunk()
            ctypes.memmove(bufs[i], raw, n_bytes)
            self._winmm.waveOutWrite(self._hwo, ctypes.byref(hdrs[i]), hdr_size)
        try:
            while not self._stop.is_set():
                did_work = False
                for i in range(self.num_bufs):
                    if hdrs[i].dwFlags & 0x00000001:  # WHDR_DONE
                        raw = self._fill_chunk()
                        ctypes.memmove(bufs[i], raw, n_bytes)
                        hdrs[i].dwFlags &= ~0x00000001
                        self._winmm.waveOutWrite(self._hwo, ctypes.byref(hdrs[i]), hdr_size)
                        did_work = True
                if not did_work:
                    time.sleep(0.012)
        finally:
            try:
                self._winmm.waveOutReset(self._hwo)
                for i in range(self.num_bufs):
                    self._winmm.waveOutUnprepareHeader(self._hwo, ctypes.byref(hdrs[i]), hdr_size)
                self._winmm.waveOutClose(self._hwo)
            except Exception:
                pass
            self._hwo = None

    def set_music(self, pcm, vol: float = 0.55) -> None:
        if not self._ensure_started():
            return
        with self.lock:
            self.music_pcm = pcm
            self.music_pos = 0
            self.music_vol = vol

    def clear_music(self) -> None:
        with self.lock:
            self.music_pcm = None
            self.music_pos = 0

    def add_voice(self, pcm, vol: float = 0.90) -> None:
        if pcm is None or len(pcm) == 0 or not self._ensure_started():
            return
        with self.lock:
            if len(self.voices) >= 8:
                self.voices.pop(0)
            self.voices.append([pcm, 0, vol])

    def stop_all(self) -> None:
        self._stop.set()
        with self.lock:
            self.voices.clear()
            self.music_pcm = None
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=0.35)
        self._thread = None


class UcatAudioEngine:
    """Zero-dependency retro synth, SFX & looping stereo PCM/Spooky audio engine."""

    SFX_NAMES = {
        1: "Laser Zap", 2: "Coin / Pickup", 3: "Jump Slide", 4: "Explosion",
        5: "Hit / Crunch", 6: "Powerup", 7: "Victory Fanfare", 8: "Menu Blip",
    }

    def __init__(self, enabled: bool = True):
        self.enabled = bool(enabled) and ((winsound is not None) or (os.name == "nt"))
        self.muted = False
        self.ppu_pack = 0
        self._sfx_cache: Dict[int, bytes] = {}
        self._meow_cache: Optional[bytes] = None
        self._spooky_pcm_cache: Dict[str, object] = {}
        self._mc_pcm_cache: Dict[str, object] = {}
        self._mus_stop = threading.Event()
        self._mus_thread: Optional[threading.Thread] = None
        self._cur_track = 0
        self._mixer = _WinmmMixer() if self.enabled else None

    def _load_pack_pcm(self, folder: str, cache: Dict[str, object], key: str):
        cached = cache.get(key)
        if cached is not None:
            return cached
        wav_path = UcatVM._find_local_asset("assets", folder, f"{key}.wav")
        if not wav_path:
            return None
        try:
            import numpy as np
            with wave.open(wav_path, "rb") as wf:
                ch = wf.getnchannels()
                raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16)
            if ch == 1:
                arr = np.stack([arr, arr], axis=1)
            else:
                arr = arr.reshape(-1, ch)[:, :2]
            cache[key] = arr
            return arr
        except Exception:
            return None

    def _load_spooky_pcm(self, key: str):
        return self._load_pack_pcm("spooky_audio", self._spooky_pcm_cache, key)

    def _load_mc_pcm(self, key: str):
        return self._load_pack_pcm("minecraft_audio", self._mc_pcm_cache, key)

    def _wav_bytes_to_pcm(self, data: bytes):
        try:
            import numpy as np
            with wave.open(io.BytesIO(data), "rb") as wf:
                ch = wf.getnchannels()
                raw = wf.readframes(wf.getnframes())
            arr = np.frombuffer(raw, dtype=np.int16)
            return np.stack([arr, arr], axis=1) if ch == 1 else arr.reshape(-1, ch)[:, :2]
        except Exception:
            return None

    @staticmethod
    def _synth_wav(duration_ms: float, fn, rate: int = 22050) -> bytes:
        n_samples = max(160, int(rate * max(10.0, min(duration_ms, 2500.0)) / 1000.0))
        pcm = bytearray(n_samples * 2)
        fade_len = max(1, min(n_samples // 6, int(rate * 0.015)))
        for i in range(n_samples):
            t = i / rate
            val = fn(i, t, n_samples)
            env = 1.0
            if i < int(rate * 0.004):
                env = i / max(1, int(rate * 0.004))
            elif i > n_samples - fade_len:
                env = max(0.0, (n_samples - i) / fade_len)
            sample = max(-32767, min(32767, int(val * env * 14000)))
            struct.pack_into("<h", pcm, i * 2, sample)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(rate)
            wf.writeframes(bytes(pcm))
        return buf.getvalue()

    @staticmethod
    def _wave_sample(phase: float, wave_type: int, idx: int) -> float:
        p = phase % 1.0
        if wave_type == 0:  # Square
            return 0.7 if p < 0.5 else -0.7
        if wave_type == 1:  # Sawtooth
            return 1.6 * p - 0.8
        if wave_type == 2:  # Triangle
            return 4.0 * p - 1.0 if p < 0.5 else 3.0 - 4.0 * p
        if wave_type == 3:  # Sine
            return math.sin(2.0 * math.pi * p)
        # White / LFSR chip noise
        x = ((idx * 1103515245 + 12345) >> 16) & 0x7FFF
        return (x / 16384.0) - 1.0

    def build_sfx(self, sfx_id: int) -> bytes:
        if sfx_id in self._sfx_cache:
            return self._sfx_cache[sfx_id]

        def gen_fn(i: int, t: float, total: int) -> float:
            prog = i / max(1, total)
            if sfx_id == 1:  # Laser
                f = 980.0 - 720.0 * prog
                return self._wave_sample(t * f, 1, i)
            if sfx_id == 2:  # Coin / Pickup
                f = 988.0 if prog < 0.35 else 1318.5
                return self._wave_sample(t * f, 0, i)
            if sfx_id == 3:  # Jump
                f = 240.0 + 420.0 * prog
                return self._wave_sample(t * f, 0, i)
            if sfx_id == 4:  # Explosion
                return self._wave_sample(t * 70.0, 4, i // 3) * (1.0 - 0.65 * prog)
            if sfx_id == 5:  # Hit
                return self._wave_sample(t * 140.0, 4, i // 2) * (1.0 - prog)
            if sfx_id == 6:  # Powerup arpeggio
                notes = (523.25, 659.25, 783.99, 1046.5)
                f = notes[min(3, int(prog * 4))]
                return self._wave_sample(t * f, 2, i)
            if sfx_id == 7:  # Fanfare
                notes = (523.25, 659.25, 783.99, 1046.5, 1318.5)
                f = notes[min(4, int(prog * 5))]
                return self._wave_sample(t * f, 0, i)
            return self._wave_sample(t * 680.0, 2, i)

        dur_map = {1: 110, 2: 140, 3: 130, 4: 260, 5: 100, 6: 240, 7: 360, 8: 75}
        data = self._synth_wav(dur_map.get(sfx_id, 110), gen_fn)
        self._sfx_cache[sfx_id] = data
        return data

    def build_meow(self) -> bytes:
        """Synthesize a cute formant-swept cat meow WAV for logo touch feedback."""
        if self._meow_cache is not None:
            return self._meow_cache
        rate = 22050
        phase = [0.0]

        def gen_meow(i: int, t: float, total: int) -> float:
            u = i / max(1, total - 1)
            if u < 0.20:
                f0 = 370.0 + (710.0 - 370.0) * (u / 0.20)
            elif u < 0.48:
                f0 = 710.0 + 20.0 * math.sin(2.0 * math.pi * 6.5 * t)
            else:
                f0 = 710.0 - (710.0 - 340.0) * ((u - 0.48) / 0.52)
            phase[0] = (phase[0] + f0 / rate) % 1.0
            ph = phase[0]
            vowel = (
                0.58 * math.sin(2.0 * math.pi * ph)
                + 0.30 * math.sin(2.0 * math.pi * ph * 2.0 + 0.35)
                + 0.17 * math.sin(2.0 * math.pi * ph * 3.05 + 0.7)
            )
            env = math.sin(math.pi * (u ** 0.72))
            return vowel * (0.35 + 0.65 * env)

        data = self._synth_wav(460.0, gen_meow, rate=rate)
        self._meow_cache = data
        return data

    def play_meow(self) -> None:
        """Play synthesized cat meow sound when the cat logo is touched."""
        if not self.enabled or self.muted:
            return
        self._play_wav_bytes(self.build_meow())

    def _play_wav_bytes(self, data: bytes) -> None:
        if not self.enabled or self.muted:
            return
        if self._mixer is not None:
            pcm = self._wav_bytes_to_pcm(data)
            if pcm is not None:
                self._mixer.add_voice(pcm, vol=0.85)
                return
        if winsound is not None:
            try:
                winsound.PlaySound(data, winsound.SND_MEMORY | winsound.SND_ASYNC)
            except Exception:
                pass

    def play_sfx(self, sfx_id: int) -> None:
        if not self.enabled or self.muted:
            return
        sid = int(sfx_id)
        if self.ppu_pack == 1 and self._mixer is not None:
            pcm = self._load_spooky_pcm(f"sfx_{sid}")
            if pcm is not None:
                self._mixer.add_voice(pcm, vol=0.92)
                return
        if self.ppu_pack == 2 and self._mixer is not None:
            pcm = self._load_mc_pcm(f"sfx_{sid}")
            if pcm is not None:
                self._mixer.add_voice(pcm, vol=0.88)
                return
        self._play_wav_bytes(self.build_sfx(sid))

    def play_tone(self, freq: float, ms: float, wave_type: int = 0) -> None:
        freq = max(40.0, min(4000.0, float(freq)))
        ms = max(15.0, min(1500.0, float(ms)))
        wv = int(wave_type) % 5
        data = self._synth_wav(ms, lambda i, t, _n: self._wave_sample(t * freq, wv, i))
        self._play_wav_bytes(data)

    def _build_horror_drone_pcm(self, tid: int):
        try:
            import numpy as np
            sr = 22050
            dur = 4.0
            n = int(sr * dur)
            t = np.arange(n, dtype=np.float32) / sr
            base_f = 55.0 + (tid % 5) * 6.5
            wave_f = (
                0.45 * np.sin(2.0 * np.pi * base_f * t)
                + 0.28 * np.sin(2.0 * np.pi * (base_f * 1.498) * t + 0.3 * np.sin(2.0 * np.pi * 0.5 * t))
                + 0.15 * np.sin(2.0 * np.pi * (base_f * 2.01) * t) * (0.5 + 0.5 * np.sin(2.0 * np.pi * 0.25 * t))
            )
            env = np.sin(np.pi * (t / dur)) * 0.3 + 0.7
            mono = np.clip(wave_f * env * 9000.0, -32767.0, 32767.0).astype(np.int16)
            return np.stack([mono, mono], axis=1)
        except Exception:
            return None

    def play_music(self, track_id: int) -> None:
        tid = int(track_id)
        if tid <= 0:
            self.stop_music()
            return
        if tid == self._cur_track:
            return
        self._cur_track = tid
        if not self.enabled or self.muted:
            return
        self._mus_stop.set()
        if self._mus_thread is not None and self._mus_thread.is_alive():
            self._mus_thread.join(timeout=0.3)
        if self.ppu_pack == 1 and self._mixer is not None:
            pcm = self._load_spooky_pcm(f"mus_{tid}")
            if pcm is None:
                pcm = self._build_horror_drone_pcm(tid)
            if pcm is not None:
                self._mixer.muted = self.muted
                self._mixer.set_music(pcm, vol=0.52)
                return
        if self.ppu_pack == 2 and self._mixer is not None:
            pcm = self._load_mc_pcm(f"mus_{tid}")
            if pcm is not None:
                self._mixer.muted = self.muted
                self._mixer.set_music(pcm, vol=0.38)
                return
        self._mus_stop.clear()
        scales = {
            1: (164.81, 196.00, 220.00, 246.94, 329.63),
            2: (261.63, 329.63, 392.00, 523.25),
            3: (220.00, 261.63, 293.66, 329.63, 392.00),
        }
        seq = scales.get(((tid - 1) % 3) + 1)

        def _loop() -> None:
            step = 0
            while not self._mus_stop.wait(0.24):
                if self.muted or not self.enabled:
                    continue
                f = seq[step % len(seq)]
                wav = self._synth_wav(160, lambda i, t, _n, fr=f: 0.45 * self._wave_sample(t * fr, 2, i))
                self._play_wav_bytes(wav)
                step += 1

        self._mus_thread = threading.Thread(target=_loop, name="UCATChiptune", daemon=True)
        self._mus_thread.start()

    @staticmethod
    def compile_mml_pcm(mml_text: str, rate: int = 22050):
        """Parse polyphonic MML string (semicolon-separated voices) -> stereo int16 PCM."""
        txt = (mml_text or "").strip().lower()
        if not txt or txt in ("stop", "off"):
            return None
        try:
            import numpy as np
        except Exception:
            return None
        semi_offsets = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
        tracks = [t.strip() for t in txt.replace(",", ";").split(";") if t.strip()]
        if not tracks:
            return None
        max_samples = int(rate * 16.0)
        rendered_tracks: List[object] = []

        for tr in tracks:
            bpm = 120
            octave = 4
            def_len = 4
            wave_t = 0
            chunks: List[object] = []
            tot_samp = 0
            i = 0
            n = len(tr)
            while i < n and tot_samp < max_samples:
                ch = tr[i]
                if ch in " \t\r\n":
                    i += 1
                    continue
                if ch == "t":
                    i += 1
                    num_s = ""
                    while i < n and tr[i].isdigit():
                        num_s += tr[i]; i += 1
                    if num_s:
                        bpm = max(40, min(280, int(num_s)))
                    continue
                if ch == "o":
                    i += 1
                    if i < n and tr[i].isdigit():
                        octave = max(1, min(7, int(tr[i]))); i += 1
                    continue
                if ch == ">":
                    octave = min(7, octave + 1); i += 1; continue
                if ch == "<":
                    octave = max(1, octave - 1); i += 1; continue
                if ch == "l":
                    i += 1
                    num_s = ""
                    while i < n and tr[i].isdigit():
                        num_s += tr[i]; i += 1
                    if num_s:
                        def_len = max(1, min(64, int(num_s)))
                    continue
                if ch == "@":
                    i += 1
                    if i < n and tr[i].isdigit():
                        wave_t = int(tr[i]) % 5; i += 1
                    continue

                midi = None
                if ch in semi_offsets:
                    i += 1
                    acc = 0
                    if i < n and tr[i] in ("+", "#"):
                        acc = 1; i += 1
                    elif i < n and tr[i] == "-":
                        acc = -1; i += 1
                    midi = (octave + 1) * 12 + semi_offsets[ch] + acc
                elif ch == "n":
                    i += 1
                    num_s = ""
                    while i < n and tr[i].isdigit():
                        num_s += tr[i]; i += 1
                    midi = int(num_s) if num_s else 60
                elif ch in ("r", "p"):
                    i += 1
                    midi = -1
                else:
                    i += 1
                    continue

                num_s = ""
                while i < n and tr[i].isdigit():
                    num_s += tr[i]; i += 1
                nlen = max(1, min(64, int(num_s))) if num_s else def_len
                dur_sec = (240.0 / float(bpm)) / float(nlen)
                while i < n and tr[i] == ".":
                    dur_sec *= 1.5; i += 1
                ns = min(max(80, int(dur_sec * rate)), max_samples - tot_samp)
                if ns <= 0:
                    break
                if midi < 0:
                    chunks.append(np.zeros(ns, dtype=np.float32))
                else:
                    freq = 440.0 * (2.0 ** ((midi - 69) / 12.0))
                    ph = (np.arange(ns, dtype=np.float32) * (freq / rate)) % 1.0
                    if wave_t == 0:
                        w = np.where(ph < 0.5, 0.7, -0.7).astype(np.float32)
                    elif wave_t == 1:
                        w = (1.6 * ph - 0.8).astype(np.float32)
                    elif wave_t == 2:
                        w = np.where(ph < 0.5, 4.0 * ph - 1.0, 3.0 - 4.0 * ph).astype(np.float32)
                    elif wave_t == 3:
                        w = np.sin(2.0 * np.pi * ph).astype(np.float32)
                    else:
                        idx = np.arange(ns, dtype=np.int64)
                        w = ((((idx * 1103515245 + 12345) >> 16) & 0x7FFF) / 16384.0 - 1.0).astype(np.float32)
                    env = np.ones(ns, dtype=np.float32)
                    att = min(ns // 4, int(rate * 0.008))
                    rel = min(ns // 3, int(rate * 0.025))
                    if att > 1:
                        env[:att] = np.linspace(0.0, 1.0, att, dtype=np.float32)
                    if rel > 1:
                        env[-rel:] = np.linspace(1.0, 0.0, rel, dtype=np.float32)
                    chunks.append(w * env)
                tot_samp += ns
            if chunks:
                rendered_tracks.append(np.concatenate(chunks))

        if not rendered_tracks:
            return None
        total_len = max(len(c) for c in rendered_tracks)
        mix = np.zeros(total_len, dtype=np.float32)
        for c in rendered_tracks:
            mix[:len(c)] += c
        mix /= max(1.0, float(len(rendered_tracks)) * 0.85)
        mono = np.clip(mix * 13000.0, -32767.0, 32767.0).astype(np.int16)
        return np.stack([mono, mono], axis=1)

    def play_mml(self, mml_text: str) -> None:
        pcm = self.compile_mml_pcm(mml_text)
        if pcm is None:
            self.stop_music()
            return
        self._mus_stop.set()
        if self._mus_thread is not None and self._mus_thread.is_alive():
            self._mus_thread.join(timeout=0.3)
        self._cur_track = -1
        if not self.enabled or self.muted:
            return
        if self._mixer is not None:
            self._mixer.muted = self.muted
            self._mixer.set_music(pcm, vol=0.58)

    def handle_vm_audio(self, vm: "UcatVM") -> None:
        self.ppu_pack = getattr(vm, "ppu_pack", self.ppu_pack)
        if self._mixer is not None:
            self._mixer.muted = self.muted
        while vm.audio_events:
            ev = vm.audio_events.pop(0)
            kind = ev[0]
            if kind == "pack":
                self.ppu_pack = int(ev[1])
                self.stop_music()
            elif kind == "sfx":
                self.play_sfx(ev[1])
            elif kind == "tone":
                self.play_tone(ev[1], ev[2], ev[3])
            elif kind == "mus":
                self.play_music(ev[1])
            elif kind == "mml":
                self.play_mml(str(ev[1]))

    def stop_music(self) -> None:
        self._mus_stop.set()
        self._cur_track = 0
        if self._mixer is not None:
            self._mixer.clear_music()
        if winsound is not None:
            try:
                winsound.PlaySound(None, winsound.SND_PURGE)
            except Exception:
                pass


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
