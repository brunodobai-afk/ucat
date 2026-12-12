<div align="center">
  <img src="assets/ucat_logo.svg" alt="UCAT Logo — Big U with Pixel Cat" width="160" />
  <h1>UCAT Programming Language &amp; Studio</h1>
  <p>
    <strong>Ultra-fast, zero-malloc, stack/register hybrid bytecode language, IDE &amp; hardware VM</strong><br/>
    <em>Developed by <strong>deepdev</strong></em> · <a href="GUIDE.md"><strong>Read the Complete Guide (GUIDE.md)</strong></a>
  </p>
  <p>
    <img src="https://img.shields.io/badge/Developed%20by-deepdev-38bdf8?style=for-the-badge" alt="Developed by deepdev" />
    <img src="https://img.shields.io/badge/Core-C99%20Zero--Malloc-3fb950?style=for-the-badge" alt="C99 Zero Malloc" />
    <img src="https://img.shields.io/badge/Hardware-TI--83%20Plus%20CE%20%7C%20ESP32-f2cc60?style=for-the-badge" alt="TI-83 CE and ESP32" />
    <img src="https://img.shields.io/badge/License-MIT-d2a8ff?style=for-the-badge" alt="MIT License" />
  </p>
</div>

---

## Overview

**UCAT** is a compact, deterministic programming language built for **microcontrollers (ESP32, TI-83 Premium CE / TI-84 Plus CE eZ80)** and lightweight servers.  
The exact same `.ucat` codebase runs on bare-metal calculators and in full **1080p HD on PC** — demonstrated by **TI-83 CE Snake** and a complete **256-Color E1M1 DOOM port** inside `7,381` bytes of UCAT bytecode.

### Highlights
- **Official Desktop IDE & Verifier ([`ucat_studio.py`](ucat_studio.py)):**
  - Write, live syntax-highlight, **strictly verify** (exact two-pass compiler parity + static safety & TI-83 CE budget audit), disassemble, step-debug, and export precompiled C `.h` snapshots.
  - Dual-output simulator showing both **PC Output** (desktop OLED console/graphics) and **TI-83 Premium CE Emulator** (`128x64` mono LCD & `160x120` 256-Color PLAYPAL PPU) side-by-side or one-at-a-time via per-screen **`✕`** close buttons, with `#screen -> BOTH / TI-83 / PC` routing, `? Which #screen` labels, mock GPIO/ADC sliders (`O(#gpio)`, `O(#adc)`), and `#IUCAT0` / `#IUCAT1` interrupts.
- **Two-Pass Zero-Allocation Compiler & VM ([`ucat.h`](ucat.h) / [`ucat.c`](ucat.c)):**
  - Full pre-flight validation pass refuses to compile unclosed parentheses `( )`, loops `(( ))`, comments `_..._`, strings `"..."`, blocks `@name...@end`, or undefined labels/arrays.
  - `62` compact bytecode opcodes (`0x00`–`0x3D`), `4` CPU-register scalars (`N, X, Y, Z`), dense 1D/2D arrays (`#ARY`), compile-time aliases (`#De`), live block RAM wiping (`CR`), timers (`UWC`), IRQs (`#IUCAT0/1`), and hardware HAL syscalls (`O(#cmd)`).
- **TI-83 Plus CE Real-Hardware Ports:**
  - **Snake (`1,079 B` bytecode):** [`ti83ce/bin/UCATSNAK.8xp`](ti83ce/bin/UCATSNAK.8xp) (`examples/snake_ti83ce.ucat`)
  - **DOOM E1M1 256-Color (`7,381 B` bytecode):** [`ti83ce_doom/bin/UCATDOOM.8xp`](ti83ce_doom/bin/UCATDOOM.8xp) (`examples/doom_ti83ce.ucat`) — downscaled `80x50` native 24-bit `12.12` fixed-point renderer for smooth 48 MHz eZ80 speed with crisp `160x20` STBAR HUD (`2x` on `320x240`).
- **PC 1080p HD DOOM Runtime & Classic MIDI Jukebox ([`doom_pc.py`](doom_pc.py)):**
  - Vectorized `640x360` widescreen `16:9` renderer upscaled pixel-sharp `3x` to **`1920x1080`** (`F11` / `--1080p`), plus `1280x720` windowed HD and `160x120` Retro mode (`--retro`), live HAL/telemetry console, mouse-look aim, WAV SFX (`O(#pwm)`), and a 9-track General MIDI Jukebox (`O(#mus)`, press `N` to cycle).

---

## Quick Start

### 1. Download Ready-to-Run Windows App (`UCATStudio.exe`)
No Python install required! Download **`UCATStudio.exe`** (with the Big-U Pixel Cat app icon, deep OLED dark theme, strict Verifier, dual PC + TI-83 Premium CE outputs, and built-in Snake & DOOM examples) from the **[GitHub Releases](https://github.com/brunodobai-afk/ucat/releases)** page.

> **Windows SmartScreen Note:** Because `UCATStudio.exe` is an unsigned indie `.exe` build, Windows may show *"Windows protected your PC"* on first run — click **More info -> Run anyway** (or run from Python source below).

Or build `dist/UCATStudio.exe` yourself from source:
```powershell
pip install pillow numpy pyinstaller
python tools/build_exe.py
```

### 2. Launch UCAT Studio IDE & Verifier from Source (Windows / macOS / Linux)
Requires **Python 3.10+** (optional `pillow` + `numpy` for 256-color PPU & HD DOOM):
```powershell
pip install pillow numpy
python ucat_studio.py
```
Or double-click `ucat_studio.bat` on Windows.

**Headless CLI Verifier & C Snapshot Exporter:**
```powershell
python ucat_studio.py --verify examples/snake_ti83ce.ucat --strict
python ucat_studio.py --verify examples/doom_ti83ce.ucat --asm
python ucat_studio.py --export-c examples/snake_ti83ce.ucat -o my_app_precompiled.h
```

### 3. Play UCAT DOOM E1M1 on PC (720p / 1080p HD + MIDI Jukebox)
```powershell
python doom_pc.py --verbose            # Windowed 1280x720 HD + live VM logs
python doom_pc.py --1080p --track 6    # Direct 1920x1080 fullscreen + Gate of Iron metal track
python doom_pc.py --retro              # Classic 160x120 retro PPU
python doom_pc.py --midi your.mid      # Load your own MIDI for Track 1
```
**Controls:** `WASD` / `Up`/`Down` move · `Left`/`Right` or `Q`/`E` or click view to mouse-turn · `Space`/`Ctrl`/Click fire · `1`–`4` weapons · `M` automap (`#IUCAT0`) · `N` next soundtrack track · `F11` 1080p toggle · `R` restart.

### 4. Build & Run C99 Engine or TI-83 Plus CE `.8xp` Programs
**Standard C99 Test Suite:**
```bash
gcc -std=c99 -Wall -Wextra -Werror ucat.c test_ucat.c -lm -o test_ucat
./test_ucat
```
**TI-83 Premium CE / TI-84 Plus CE ([CEdev Toolchain](https://ce-programming.github.io/toolchain/)):**
```bash
make -C ti83ce         # Outputs ti83ce/bin/UCATSNAK.8xp
make -C ti83ce_doom    # Outputs ti83ce_doom/bin/UCATDOOM.8xp
```

---

## UCAT Language Quick Reference

| Category | Commands & Syntax |
| --- | --- |
| **Registers & Memory** | `N, X, Y, Z` (CPU registers) · `#ARY(name) X=V(w) Y=V(h)` · `name[i]` / `name[x,y]` · `#De(alias, expr)` · `CRA` · `CR(name)` |
| **Math** | `V(val)` · `W` (`+`) · `A` (`-`) · `M` (`*`) · `R` (`/`) · `Mo` (`%`) · `R(x)` / `Sq(x)` · `Si` / `Co` / `Ta` · `Fl` · `Ab` · `( )` |
| **Logic & Branches** | `E` (`==`) · `Ne` (`!=`) · `St` (`<`) · `Bt` (`>`) · `An` (`&&`) · `Or` (`\|\|`) · `(cond) If( ... )` / `E( ... )` / `If J(lbl)` |
| **Control Flow** | `@name ... @end` (subroutine) · `@label` (jump target) · `J(name)` (auto call/jump) · `(( ... ))` (main loop) |
| **Timing & Input** | `UCW(ms)` · `UWC(ms) E J(name)` · `IUC(Key)` (`Up/Down/Left/Right/Enter/Space/2nd/Alpha/Clear/Del/1..4/...`) · `#IUCAT0` / `#IUCAT1` |
| **Screen & PPU** | `#screen E(...)` · `DSP(X= Y=)` · `UH(X= Y=)` · `UV(X= Y=)` · `U` · `Cf` · `Cl` · `Bg` · `Rc` · `Sp` · `Bl` |
| **Hardware Bridge** | `O(#wlan)` · `O(#gpio)` · `O(#i2c)` · `O(#spi)` · `O(#uart)` · `O(#adc)` · `O(#pwm)` · `O(#ble)` · `O(#mus)` · `O(#custom)` |
| **Comments** | `_anything inside underscores is ignored_` |

> **Full Documentation:** See **[GUIDE.md](GUIDE.md)** for the complete language manual, `#screen E(...)` & `DSP`/`UH`/`UV` + `U` calculator display tutorial (no `#include` needed), PPU commands, hardware bridge hooks, and TI-83 Premium CE deployment instructions.

---

## Repository Layout

- `GUIDE.md` — Complete UCAT language, calculator screen, Studio IDE & hardware manual

- `ucat.h`, `ucat.c` — Zero-malloc two-pass compiler, bytecode VM, and 256-color PPU engine (`UCAT_TI_FAST` supported)
- `ucat_studio.py`, `ucat_studio.bat` — Official UCAT Studio IDE, strict verifier, debugger & C exporter
- `ucat_tester.py`, `check_ucat.bat` — Core reference Python compiler, disassembler, self-tests & headless verifier
- `doom_pc.py`, `doom_pc.bat` — PC 1080p HD & Classic Retro Doom runtime + multi-track `O(#mus)` MIDI Jukebox
- `examples/` — `snake_ti83ce.ucat` and `doom_ti83ce.ucat`
- `ti83ce/`, `ti83ce_doom/` — CEdev C hardware wrappers & `.8xp` calculator builds
- `tools/` — `export_precompiled.py`, `fetch_freedoom_assets.py`, `build_doom_assets.py`, `build_logo.py`
- `assets/` — Official UCAT logo (`ucat_logo.svg/.png/.ico`), `doom_pack.py`, `doom_hd.npz`, and Freedoom BSD-3-Clause source assets

---

<p align="center">
  <strong>Developed by deepdev</strong> · MIT License (<a href="assets/NOTICE.md">Freedoom assets BSD-3-Clause</a>)
</p>
