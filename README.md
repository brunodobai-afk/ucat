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
- **Official Desktop IDEs ([`ucat_studio.py`](ucat_studio.py) & [`ucat_game_studio.py`](ucat_game_studio.py)):**
  - **UCAT Studio (`UCATStudio.exe`):** Runs on **Zero-VM Native x64 Silicon** by default on 64-bit Windows (`NativeSiliconRunner`), with dual-output simulation (**PC Output** desktop display + **TI-83 Premium CE Emulator** LCD with per-panel **`✕`** buttons & **`? Which #screen`**), **Settings & 5 live Themes**, clickable **Meow Cat Logo**, **`Search Cmd:`** lookup bar (with exact expected outputs & descriptions), smart **`"Did you mean ...?"` Coding Helper**, pre-run safety guard, **`Update`** downloader, strict verifier, single-step disassembler (`F10`), and C `.h` / **`Silicon .EXE`** exporter.
  - **UCAT Game Studio (`UCATGameStudio.exe`):** Native x64 PC 2D/3D Game IDE with True 24-bit RGB graphics (`#rgb` / `#color`), 640x360 HD DOOM, clickable Color Palette Swatches, real-time **Synth Audio & SFX Studio** (`#sfx` / `#tone` / `#mus`), **`Settings` & Themes**, **`Search Cmd:`**, clickable **Cat Logo Meow**, and full Keyboard + Mouse tracking.
  - **Two-Pass Zero-Allocation Compiler & VM ([`ucat.h`](ucat.h) / [`ucat.c`](ucat.c)):**
  - Full pre-flight validation pass refuses to compile unclosed parentheses `( )`, braces `{ }`, loops `(( ))`, comments `_..._`, strings `"..."`, blocks `@name...@end`, or undefined labels/arrays.
  - `104` compact bytecode opcodes (`0x00`–`0x67`), `4` CPU-register scalars (`N, X, Y, Z`), **v6 + v7 language suite** (`Elf`/`Els`, `RUL`, `For`/`Brk`/`Cnt`, `Swt`/`Cas`/`Def`, `@fn(args)`/`#loc`/`Ret`, bitwise + math extensions, `#STR`/`FMT`/`INPUT` with `{expr}` interpolation, `#STRUCT`/`#ENUM`/`#DATA`, `FILL`/`COPY`/`LENGTH`/`FIND`/`SORT`, `#define`/`#if`/`#elif`/`#else`/`#endif` preprocessor, `TRY`/`CATCH`/`#throw`, `#fopen`+`"appvar:"`, `#pack8/16/32`, `#tcp`/`#http`/`#json`, non-blocking `UWC` & `#every`/`#stoptimer`/`#dt`, `#fixed`/`I()`, `#tilemap`/`#sprite2d`, `#mml`, `#net`/`#ser`), `#screenti83`/`#screenpc`, `#w` bitmap text, `#rect`/`#box`/`#line`/`#circle`/`#disc`/`#cls`, `#rgb`/`#color`, `#sfx`/`#beep`/`#tone`/`#mus`, full keyboard + mouse `IUC(...)`, IRQs (`#IUCAT0/1`), and `O(#cmd)`.
- **TI-83 Plus CE Real-Hardware Ports:**
  - **Snake (`1,079 B` bytecode):** [`ti83ce/bin/UCATSNAK.8xp`](ti83ce/bin/UCATSNAK.8xp) (`examples/snake_ti83ce.ucat`)
  - **DOOM E1M1 256-Color (`7,381 B` bytecode):** [`ti83ce_doom/bin/UCATDOOM.8xp`](ti83ce_doom/bin/UCATDOOM.8xp) (`examples/doom_ti83ce.ucat`) — downscaled `80x50` native 24-bit `12.12` fixed-point renderer for smooth 48 MHz eZ80 speed with crisp `160x20` STBAR HUD (`2x` on `320x240`).
- **PC 1080p HD Minecraft, DOOM & Spooky's Mansion Runtimes ([`minecraft_pc.py`](minecraft_pc.py), [`doom_pc.py`](doom_pc.py), [`spooky_pc.py`](spooky_pc.py)):**
  - All three games execute via **`NativeSiliconRunner` (Zero-VM raw x86-64 Silicon)** on 64-bit Windows (`--vm` optional fallback) with vectorized `640x360` widescreen `16:9` True-RGB PPU upscaled pixel-sharp to **`1920x1080`** (`F11` / `--1080p`), plus Retro mode (`--retro`), live telemetry console, relative Mouse Look, and WAV/PCM/MIDI audio. **`Minecraft [UCAT]`** adds a bare-silicon x64 **3D Voxel DDA Raycaster**, all Minecraft PC controls (`WASD`, `Mouse`, `Sprint`/`2x-W`, `Sneak`, `Jump`/`2x-Space Fly`, `L/R/M-Click`, `Wheel`, `1-9`, `E`, `G`, `F`, `Q`, `C`, `F1`, `F3`, `F5`), live **FPS counter**, and real local 1.20.2 textures/OGG sounds (`tools/import_minecraft_assets.py`).

---

## Quick Start

### 1. Download Ready-to-Run Windows Apps (`UCATStudio.exe`, `UCATGameStudio.exe` & `SpookyMansionUCAT.exe`)
No Python install required! Download **`UCATStudio.exe`** (dual PC + TI-83 CE Studio), **`UCATGameStudio.exe`** (PC 2D/3D Game Studio), and **`SpookyMansionUCAT.exe`** (standalone Native x64 horror runtime) from **[GitHub Releases](https://github.com/brunodobai-afk/ucat/releases)** (or click the **`Update`** button inside either IDE).

> **Windows SmartScreen Note:** Because the `.exe` files are unsigned indie PyInstaller builds, Windows may show *"Windows protected your PC"* on first run — click **More info -> Run anyway** (or run from Python source below).

Or build all three EXEs in `dist/` yourself from source:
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
python ucat_studio.py --verify examples/v7_showcase.ucat --strict
python ucat_studio.py --verify examples/doom_ti83ce.ucat --asm
python ucat_studio.py --export-c examples/snake_ti83ce.ucat -o my_app_precompiled.h
```

### 3. Play UCAT DOOM E1M1 on PC (720p / 1080p HD + MIDI Jukebox)
```powershell
python doom_pc.py --verbose            # Windowed 1280x720 HD on Native x64 Silicon + live logs
python doom_pc.py --1080p --track 6    # Direct 1920x1080 fullscreen + Gate of Iron metal track
python doom_pc.py --retro              # Classic 160x120 retro PPU
python doom_pc.py --midi your.mid      # Load your own MIDI for Track 1
```
**Controls:** `WASD` / `Up`/`Down` move · `Left`/`Right` or `Q`/`E` or click view to mouse-turn · `Space`/`Ctrl`/Click fire · `1`–`4` weapons · `M` automap (`#IUCAT0`) · `N` next soundtrack track · `F11` 1080p toggle · `R` restart.

### 4. Direct-to-Silicon Zero-VM Compiler (`ucat_silicon.py`)
Run UCAT **completely standalone without any VM or Python runtime** — translated directly into bare CPU silicon:
```powershell
python ucat_silicon.py build examples/snake_ti83ce.ucat -o snake_native.exe   # Standalone PE64 .exe (23.5 KB, 0 VM)
python ucat_silicon.py run prog.ucat                                         # Execute straight on x86-64 host CPU (JIT)
python ucat_silicon.py asm prog.ucat --target ez80 -o prog.asm               # TI-83 CE Zilog eZ80 ADL assembly
python ucat_silicon.py asm prog.ucat --target c-aot -o prog_native.c         # Zero-VM bare-metal C99 source
```
In **UCAT Studio** and **UCAT Game Studio**, click **`Silicon .EXE`** / **`Native .EXE`** to export a standalone executable directly from the editor.

### 5. Build & Run C99 Engine or TI-83 Plus CE `.8xp` Programs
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
| **Registers, Structs & Arrays** | `N, X, Y, Z` · `#ARY(name)` (`as Type`) · `#STRUCT` · `#ENUM` · `#DATA` · `#loc(...)` · `#De` · `FILL`/`COPY`/`LENGTH`/`FIND`/`SORT` · `CRA` · `CR(name)` |
| **Math, Bitwise & Utility** | `V(val)` · `W`/`A`/`M`/`R`/`Mo` · `AND`/`OR`/`NOR`/`XOR`/`SHL`/`SHR`/`BNT`/`NOT` · `Pw`/`Ln`/`Lg`/`Ex`/`As`/`Ac`/`At`/`At2`/`RND`/`CEL`/`SGN`/`MIN`/`MAX`/`CLP`/`LRP` · `#fixed`/`I()`/`#qmul`/`#imul` · `#rand`/`#time`/`#dt`/`#clock` |
| **Logic, Flow & Errors** | `E`/`Ne`/`St`/`Bt`/`An`/`Or` · `If`/`Elf`/`Els` · `For`/`RUL`/`Brk`/`Cnt` · `Swt`/`Cas`/`Def` · `@fn(args)...Ret(v)@end` · `TRY(...) CATCH(Z)(...)` · `#throw` · `(( ... ))` · `#halt` |
| **Strings, Preprocessor & I/O** | `#STR(s) [= "hi {X}"]` · `STRCAT`/`STRLEN`/`SUBSTR`/`STRFIND`/`STRCMP`/`CHR`/`ORD`/`TOSTR`/`TONUM`/`FMT`/`INPUT` · `#define`/`#if`/`#elif`/`#else`/`#endif` · `#fopen`/`#fread`/`#fwrite`/`#fclose`/`#pack8/16/32` · `#tcp`/`#http`/`#json`/`#argc`/`#argv` |
| **Timers, Keyboard & Comm** | `UCW`/`#wait` · non-blocking `UWC` · `#every`/`#stoptimer` · `IUC(Key)` (`Arrows Space Enter Shift Ctrl Alt Tab F1..F12 Click RClick Any A..Z 0..9`) · `#mousex`/`#mousey`/`#lastkey` · `#IUCAT0/1` · `#net`/`#ser` |
| **Screen, 2D, RGB & Music** | `#screen`/`#screenti83`/`#screenpc E(...)` · `#w(...)` · `#cls` · `#rgb(r,g,b)` · `#color(name)` · `#rect`/`#box`/`#line`/`#circle`/`#disc` · `#tilemap` · `#sprite2d` · `DSP/UH/UV/U` · `#mml("...")` · `#sfx`/`#beep`/`#tone`/`#mus` · `Cf/Cl/Bg/Rc/Sp/Bl` |
| **Hardware Bridge** | `O(#wlan)` · `O(#gpio)` · `O(#i2c)` · `O(#spi)` · `O(#uart)` · `O(#adc)` · `O(#pwm)` · `O(#ble)` · `O(#mus)` · `O(#custom)` |
| **Comments** | `_anything inside underscores is ignored_` |

> **Full Documentation:** See **[GUIDE.md](GUIDE.md)** for the complete language manual, `#screen E(...)` & `DSP`/`UH`/`UV` + `U` calculator display tutorial (no `#include` needed), PPU commands, hardware bridge hooks, and TI-83 Premium CE deployment instructions.

---

## Repository Layout

- `GUIDE.md` — Complete UCAT language, calculator screen, Studio IDE & hardware manual

- `ucat.h`, `ucat.c` — Zero-malloc two-pass compiler, bytecode VM, and 256-color PPU engine (`UCAT_TI_FAST` supported)
- `ucat_silicon.py` — Direct-to-Silicon Zero-VM compiler (`x64-jit`, standalone `x64-exe`, `x64-asm`, `ez80`, `c-aot`) & `NativeSiliconRunner` engine driving all PC desktop apps without a bytecode VM loop
- `ucat_studio.py`, `ucat_studio.bat` — Official UCAT Studio IDE (Native x64 Silicon), dual PC/TI-83 outputs, Corrector, Updater, strict verifier & C exporter
- `ucat_game_studio.py` — Dedicated PC Game Studio IDE (Native x64 Silicon) with True 24-bit RGB graphics, Palette & Synth Audio studio, and full keyboard/mouse support
- `ucat_tester.py`, `check_ucat.bat` — Core reference Python compiler, disassembler, self-tests & headless verifier
- `minecraft_pc.py`, `minecraft_pc.bat` — **Minecraft UCAT v7 Edition** 1080p HD Native x64 3D Voxel runtime with full controls (`MClick`/`Wheel`/Mouse Look/Hotbar/`E`/`F3`), live FPS counter, and local `.minecraft` asset pack support
- `doom_pc.py`, `doom_pc.bat` — PC 1080p HD & Classic Retro Doom runtime + multi-track `O(#mus)` MIDI Jukebox
- `spooky_pc.py`, `spooky_pc.bat` — **Spooky's Jump Scare Mansion** UCAT v5 True-RGB 1080p HD horror runtime with flashlight fog, room plaques, cutout scares, all 13 specimens & multi-voice stereo PCM audio
- `examples/` — `minecraft.ucat` (UCAT v7 3D Voxel Minecraft), `snake_ti83ce.ucat`, `doom_ti83ce.ucat`, `spooky_mansion.ucat`, `platformer_v6.ucat`, and `v7_showcase.ucat`
- `ti83ce/`, `ti83ce_doom/` — CEdev C hardware wrappers & `.8xp` calculator builds
- `tools/` — `import_minecraft_assets.py` (extracts local `.minecraft` textures/sounds into local ignored pack), `import_spooky_assets.py` (extracts local user-owned Spooky's Steam copy into local ignored pack), `export_precompiled.py`, `fetch_freedoom_assets.py`, `build_doom_assets.py`, `build_logo.py`, `build_exe.py`
- `assets/` — Official UCAT logo (`ucat_logo.svg/.png/.ico`), `doom_pack.py`, `doom_hd.npz`, and Freedoom BSD-3-Clause source assets (extracted Steam packs stay `.gitignore`d locally)

---

<p align="center">
  <strong>Developed by deepdev</strong> · MIT License (<a href="assets/NOTICE.md">Freedoom assets BSD-3-Clause</a>)
</p>
