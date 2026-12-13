<div align="center">
  <img src="assets/ucat_logo.svg" alt="UCAT Logo — Big U with Pixel Cat" width="120" />
  <h1>The Complete UCAT Language, Studio &amp; Hardware Guide</h1>
  <p>
    <strong>From zero to pixel graphics, 256-color raycasting, ESP32 hardware &amp; TI-83 Premium CE binaries</strong><br/>
    <em>Developed by <strong>deepdev</strong></em>
  </p>
</div>

---

## Table of Contents

1. [Getting Started & Running `UCATStudio.exe` (Windows SmartScreen Note)](#1-getting-started--running-ucatstudioexe-windows-smartscreen-note)
2. [How to Use the Calculator Screen (`#screen` vs Graphics & `U`)](#2-how-to-use-the-calculator-screen-screen-vs-graphics--u)
3. [Complete UCAT Language Specification](#3-complete-ucat-language-specification)
4. [UCAT Studio IDE, Strict Verifier & CLI Reference](#4-ucat-studio-ide-strict-verifier--cli-reference)
5. [Real Hardware Deployment (TI-83 Premium CE, ESP32 & C99)](#5-real-hardware-deployment-ti-83-premium-ce-esp32--c99)
6. [Full Runnable Example: Interactive Pixel Cursor App](#6-full-runnable-example-interactive-pixel-cursor-app)

---

## 1. Getting Started & Running `UCATStudio.exe` (Windows SmartScreen Note)

### Option A: Standalone Windows Executables (`UCATStudio.exe` & `UCATGameStudio.exe`)
1. Download **`UCATStudio.exe`** (dual PC + TI-83 CE IDE) or **`UCATGameStudio.exe`** (dedicated PC 2D/3D Game Studio) from **[GitHub Releases](https://github.com/brunodobai-afk/ucat/releases)** (or click **`Update`** inside either app).
2. Double-click either `.exe` — no Python installation required.

### Option B: Launch from Source
```powershell
pip install pillow numpy
python ucat_studio.py       # Dual PC + TI-83 Studio
python ucat_game_studio.py  # Dedicated PC Game Studio
```

> [!NOTE]
> **Windows Defender SmartScreen Warning ("Windows protected your PC"):**
> Because `UCATStudio.exe` is an unsigned indie PyInstaller executable downloaded from GitHub, Windows SmartScreen will display a *"Windows protected your PC"* popup on first launch. That is normal for unsigned open-source releases:
> 1. Click **More info**
> 2. Click **Run anyway**
>
> You can also verify the file's SHA-256 hash against the digest listed on the GitHub Release page, or run directly from inspectable Python source above.

### Keyboard Shortcuts in UCAT Studio
| Shortcut / Action | What it does |
| --- | --- |
| `F5` (or click **Run**) | Compiles, verifies, and starts running the program on the `(TI-83 Premium CE Emulator)` |
| `F6` | Pause / Resume VM execution |
| `F7` | Run strict static verification without starting the VM |
| `F10` | Single-step one bytecode instruction (live registers & disassembler update) |
| **Silicon .EXE / Native .EXE** | Compiles `.ucat` straight to native x86-64 PE64 `.exe`, live CPU JIT, eZ80 `.asm`, or Zero-VM C99 (no VM!) |
| **Click inside the LCD** | Switches keyboard focus to the calculator keypad (`Arrows`, `Enter`, `Space`, `Clear`, `Esc`, `1`–`4`, `A`–`Z`, `0`–`9`) |

---

## 2. How to Use the Calculator Screen (`#screen` vs Graphics & `U`)

> **Quick Answer — What `#` directive includes the calculator screen?**
> **None — there is no `#include` in UCAT!** The calculator screen is always built directly into the language and VM.
>
> Depending on *what* you want to show on the calculator screen, UCAT gives you **two tools**:
> 1. **`#screen E(...)`** — prints text, numbers, registers, or variables to the **screen log / status bar**.
> 2. **`DSP` / `UH` / `UV` + `U`** (or `Cf` / `Cl` / `Bg` / `Rc` / `Sp` / `Bl` + `U`) — draws pixels, lines, shapes, and 256-color scenes directly onto the **calculator LCD pixel display**.

### Why `#` exists in UCAT (All `#` Directives at a Glance)
In UCAT, `#` is **never** a comment (comments use `_..._`). `#` is exclusively the prefix for built-in compiler directives and hardware syscall names:

| Syntax | Purpose | Example |
| --- | --- | --- |
| **`#screen E(...)`** | Print to BOTH PC and TI-83 screens | `#screen E(HELLO)` |
| **`#screenti83 E(...)`** | Print EXCLUSIVELY on TI-83 CE screen | `#screenti83 E(TI ONLY)` |
| **`#screenpc E(...)`** | Print EXCLUSIVELY on PC screen | `#screenpc E(PC ONLY)` |
| **`#w(...)` / `#w(x, y, ...)`** | Write 5x7 bitmap text or numbers directly onto pixels | `#w(10, 20, "HI")` |
| **`#cls` / `#rgb` / `#color`** | Clear graphics only (`#cls`), set True RGB (`#rgb(r,g,b)` / `#color(cyan)`) | `#color(gold)` |
| **`#rect` / `#box` / `#line` / `#circle` / `#disc`** | Shapes: filled rect, outline box, Bresenham line, circle, filled disc | `#disc(80, 60, 8)` |
| **`#sfx` / `#beep` / `#tone` / `#mus`** | Synth audio FX (`1..8`), waves (`0..4`), and chiptune/MIDI music | `#sfx(1)` / `#mus(2)` |
| **`#rand` / `#time` / `#mousex` / `#mousey` / `#lastkey`** | PRNG, millisecond timer, mouse pointer X/Y, last key code | `X = #rand(100)` |
| **`#ARY(name) X=V(w) Y=V(h)`** | Allocate a static 1D or 2D array | `#ARY(map) X=V(22) Y=V(22)` |
| **`#DATA(tbl) X=V(w) Y=V(h) { ... }`** | Pack static ROM table into `init_data` (zero init bytecode) | `#DATA(lvl) X=V(4) Y=V(1) { 1, 2, 3, 4 }` |
| **`#fixed(on/off)` / `#qmul` / `#imul`** | Switch integer/Q16.16 fast math (`I(x)` truncates to int) | `#fixed(on)  X = #qmul(N, V(65536))` |
| **`#tilemap(...)` / `#sprite2d(...)`** | Fast 2D scrolling tilemap & flipped/scaled sprite blitter | `#tilemap(lvl, 0, cx, 0, 16, 0)` |
| **`#mml("...")`** | Polyphonic MML chiptune music track (`;` voices) | `#mml("t146 o4 c e g ; o2 c")` |
| **`#net(...)` / `#ser(...)`** | Non-blocking UDP socket (`#wlan`) or UART packet I/O into `#ARY` | `#net(1, pkt, 4, 17777)` |
| **`#STR(s)` / `#STRUCT` / `#ENUM` / `#loc`** | Strings (`16x128B`), record fields (`as T`), enums, function locals | `#STR(s) = "X={X}"` / `#loc(t)` |
| **`#define` / `#if` / `#elif` / `#else` / `#endif`** | Conditional compilation and flag defines | `#if TI83 ... #else ... #endif` |
| **`#every(ms, fn)` / `#stoptimer(fn)` / `#dt`** | Repeating millisecond interval timers + frame delta ms | `#every(1000, tick)` / `#dt` |
| **`#fopen` / `#fread` / `#fwrite` / `#fclose`** | Host file or TI `"appvar:..."` persistent storage | `#fopen(0, "appvar:save", "w")` |
| **`#pack8/16/32` / `#unpack8/16/32`** | Pack/unpack compact binary integers inside arrays | `#pack16(pkt, 0, X)` |
| **`#tcp` / `#http` / `#json` / `#throw`** | TCP sockets, HTTP fetch, JSON field read, `TRY`/`CATCH` throw | `#json(cfg, "mode", dst)` |
| **`#clock(part)` / `#argc` / `#argv`** | Wall-clock date/time (`0..6`) and CLI argument access | `#clock(0)` |
| **`#De(alias, expr)`** | Compile-time macro alias (0 bytes runtime RAM) | `#De(px, state[0])` |
| **`#IUCAT0` / `#IUCAT1`** | Hardware interrupt vector 0 or 1 | `#IUCAT0 ... @end` |
| **`O(#command)`** | Hardware bridge call (`switch` hook in C VM) | `O(#gpio)` or `O(#wlan)` |

---

### Part A: Printing Text & Numbers with `#screen E(...)`

`#screen E(...)` supports five argument forms:

```text
_ 1. Unquoted literal text _
#screen E(HELLO TI-83 CE!)

_ 2. Double-quoted string (required if text contains '(' or ')') _
#screen E("HP = 100 (READY)")

_ 3. Print one of the 4 global registers (N, X, Y, Z) _
X = V(42)
#screen E(X)

_ 4. Print an array element (1D or 2D) _
#ARY(scores) X=V(4) Y=V(1)
scores[0] = V(99)
#screen E(scores[0])

_ 5. Print a #De compile-time alias expression _
#De(hp, scores[0])
#screen E(hp)
```

**Where does `#screen E(...)` appear?**
- In **UCAT Studio (`UCATStudio.exe`):** Rendered directly onto **both** the **PC Output** screen (dark OLED console) and the **TI-83 CE LCD** screen (when no pixels are drawn), in each panel's `[#screen]` ticker, and logged in full inside the **`#screen & HAL`** tab. Use the top bar's **`#screen -> BOTH / TI-83 / PC`** button to route `#screen E(...)` to a specific screen, click **`? Which #screen`** to identify which screen is which, or click the **`✕`** button on either panel to use 1 output at a time! (Single-shot `DSP`/`UH`/`UV` drawings also auto-flush at program end even if `U` is omitted.)
- On a **real TI-83 Premium CE (`ti83ce/` & `ti83ce_doom/`):** Rendered at the top status banner of the calculator screen.
- In **custom C firmware (`ucat.c`):** Routed to `hal->print_str` and `hal->print_num` (defaulting to `stdout` if no custom HAL is supplied).

---

### Part B: Drawing Pixels & Shapes on the Calculator LCD (`128x64` Monochrome)

To draw onto the **actual TI-83 CE LCD screen** (the emulator canvas at the top-right of UCAT Studio, and the `256x128` 2x-scaled viewport on hardware):

1. Use **`CRA`** to clear the framebuffer (note: `CRA` also resets registers `N, X, Y, Z` back to `0`!).
2. Draw pixels and lines with **`DSP(...)`**, **`UH(...)`**, and **`UV(...)`**.
3. Call **`U`** (`Display Until`) at the end of every frame so the framebuffer is flushed to the calculator screen!

```text
_ Draw a 10x10 square starting at (20, 15) on the 128x64 LCD _
CRA
DSP(X=20 Y=15)      _ Move cursor to (20, 15) & plot pixel _
UH(X=30 Y=15)       _ Horizontal line right to X=30 (anchors Y at lastY=15) _
UV(X=30 Y=25)       _ Vertical line down to Y=25 (anchors X at lastX=30) _
UH(X=20 Y=25)       _ Horizontal line left to X=20 _
UV(X=20 Y=15)       _ Vertical line up to Y=15 _
U                   _ Flush framebuffer to the TI-83 Premium CE LCD! _
```

> [!TIP]
> **Coordinate rules for `DSP`, `UH`, and `UV`:**
> - **Always put `X=` before `Y=`** inside `DSP(...)`, `UH(...)`, and `UV(...)`. Specifying `Y=` first triggers a compile error.
> - **Shorthand register reuse:** Leaving the right side blank (like `DSP(X= Y=)`) automatically uses registers `X` and `Y`! This matches the classic `DSP(X= Y=)` spec and saves bytecode:
>   ```text
>   X = V(64)  Y = V(32)
>   DSP(X= Y=)        _ Draws pixel at current (X, Y) _
>   ```
> - **Don't forget `U`!** Drawing without `U` modifies the off-screen buffer only. UCAT Studio's Verifier emits a `NO_DISPLAY_FLUSH` warning if you use draw commands without `U`.

---

### Part C: 256-Color PPU Graphics (`160x120`, Scaled `2x` to `320x240` on TI-83 CE)

UCAT v3 adds a 256-color Pixel Processing Unit using the Doom PLAYPAL palette. Executing any PPU opcode (`Cf`, `Cl`, `Bg`, `Rc`, `Sp`, `Bl`) automatically switches the VM framebuffer to **256-color `160x120` mode** (until `CRA` resets back to monochrome `128x64`).

| Command | Arguments & Purpose |
| --- | --- |
| **`Cf(c)`** | Clears the `160x120` 8-bit color buffer to palette index `c` (`0..255`) without zeroing `N, X, Y, Z` |
| **`Cl(c)`** | Sets active 8-bit draw ink index `c` (`0..254`) for `DSP`, `UH`, and `UV` in color mode |
| **`Bg(pa, mode, tint)`** | Renders parallax Doom sky (`mode=0` day / `mode>0` dim) or applies viewport screen flash (`tint=1` red pain, `tint=2` gold pickup) |
| **`Rc(map, zb, px, py, pa, tk)`** | Fullscreen textured DDA wall raycaster + shaded floor/ceiling/nukage + writes depth buffer into `zb[]` |
| **`Sp(id, wx, wy, shade)`** | Projects a Z-buffered 3D sprite at world coordinates `(wx, wy)` against `zb[]` |
| **`Bl(id, sx, sy, opt)`** | Blits a 2D weapon/HUD sprite at `(sx, sy)`; if `id = -1`, draws right-aligned red HUD digits for value `opt` (`0..999`) |
| **`U`** | Flushes the `160x120` color buffer to the calculator LCD / PC HD window |

---

### Part D: Connecting a Screen in C Firmware (`ucat.h` + `ucat_hal_t`)

When embedding the UCAT C99 VM into C firmware (like TI-83 CE `<graphx.h>` in [`ti83ce/src/main.c`](ti83ce/src/main.c) or an ESP32 OLED/SPI driver), you include `"ucat.h"` in C and wire four HAL callbacks:

```c
#include "ucat.h"

static void my_print_str(void *ctx, const char *str) { /* #screen E(text) */ }
static void my_print_num(void *ctx, ucat_num_t val)  { /* #screen E(X)    */ }
static void my_flush_display(void *ctx, const uint8_t *fb, uint16_t w, uint16_t h) {
    /* For 128x64 mono: pixel (x,y) is bit (idx & 7) of fb[idx >> 3], idx = y*w + x */
    /* For UCAT_ENABLE_COLOR=1 when vm->color_mode==1: w=160, h=120 8-bit palette bytes */
}
static void my_clear_display(void *ctx) { /* called by CRA */ }
```

---

## 3. Complete UCAT Language Specification

### 3.1 Comments & Formatting
- **Comments:** `_anything between underscores is ignored_` (may span multiple lines; avoid extra `_` characters inside comment text because the next `_` closes the comment, and an unclosed `_` is rejected with `UCAT_ERR_UNCLOSED_COMMENT`).
- Statements are whitespace-separated (newlines or spaces). Case matters (`W`, `A`, `M`, `R`, `Mo`, `E`, `Ne`, `St`, `Bt`, `An`, `Or`, `If`).

### 3.2 Variables, Memory & Literals

| Feature | Syntax | Notes |
| --- | --- | --- |
| **4 Global Registers** | `N`, `X`, `Y`, `Z` | Stored in CPU registers inside `ucat_vm_run` (`float` by default). Assigned via `X = expr`. |
| **Numeric Literals** | `V(12.5)`, `-V(4)`, `10` | `V(x)` or bare integer/float constants; `-128..127` integers compact to 2-byte `OP_PUSH_I8` (`0`/`1` compact to 1 byte!). |
| **1D / 2D Arrays** | `#ARY(name) X=V(w) Y=V(h)` | Static pool allocation (`w * h` floats). Use `Y=V(1)` for 1D arrays. |
| **Array Access** | `name[idx]` / `name[ix, iy]` | Bounds-checked at runtime (`UCAT_ERR_ARRAY_OOB`). Expressions allowed inside `[...]`. |
| **Compile-Time Aliases** | `#De(alias, body)` | Text/token macro substitution at zero runtime RAM cost. Up to 64 aliases. |
| **Clear All** | `CRA` | Resets `N = X = Y = Z = 0`, resets `last_x = last_y = 0`, clears mono/color framebuffers, invokes `hal->clear_display`. |
| **Clear Code Block** | `CR(name)` or `CR(J_name)` | Overwrites `@name...@end` bytecode in RAM with `OP_CLEARED` + `OP_NOP`s! Any later jump to `@name` traps with `UCAT_ERR_CLEARED_FUNC` (or returns cleanly if a function clears itself). |

### 3.3 Math Commands & Operator Precedence

Expressions support standard parentheses `( ... )` and follow five precedence levels (highest to lowest):

1. **Multiplicative:** `M` (Multiply `*`), `R` (Divide `/`), `Mo` (Modulo `%` via `fmodf`)
2. **Additive:** `W` (Add `+`), `A` (Subtract `-`)
3. **Comparisons:** `E` (Equal `==`), `Ne` (Not Equal `!=`), `St` (Smaller Than `<`), `Bt` (Bigger Than `>`) — evaluate to `1.0` or `0.0`
4. **Logical AND:** `An` (`&&`)
5. **Logical OR:** `Or` (`||`)

**Unary Functions & Negation:**
- `-expr` — Unary negation (`OP_NEG`)
- `R(expr)` or `Sq(expr)` — Square root (negative inputs trap with `UCAT_ERR_DOMAIN`)
- `Si(expr)` / `Co(expr)` / `Ta(expr)` — Sine, Cosine, Tangent (radians)
- `Fl(expr)` — Floor (`floorf`)
- `Ab(expr)` — Absolute value (`fabsf`)

### 3.4 Conditionals, Subroutines & Loops

**Conditional Execution:**
UCAT offers two interchangeable condition suffixes (`If` or `E`):
```text
_ Execute block when condition is non-zero _
(hp St V(20)) If(
    #screen E(LOW HEALTH!)
)

_ E(...) works identically for backward v1 compatibility _
(X E V(10)) E(
    Z = Z W V(1)
)

_ Conditional jump / subroutine call _
(hp St V(1)) If J(game_over)
IUC(Clear)   E  J(restart)
```

**Subroutines vs Jump Labels:**
- **`@name ... @end`** defines a **subroutine block**. At compile time, the VM skips over the block so boot code doesn't fall into it; calling `J(name)` pushes a return address (`OP_CALL`) and `@end` returns (`OP_RET`).
- **`@label`** (without a matching `@end`) defines a **jump label** (for loops/branches inside code or subroutines). Jumping with `J(label)` emits an unconditional jump (`OP_JMP`).
- **Top-level code & `(( ... ))` Main Loop:** Top-level statements before `((` execute once at boot. `(( ... ))` compiles to an infinite loop scope; code can repeat cleanly until halted (`Clear`/`Mode` on hardware, or Stop in IDE).

### 3.5 Timing, Keyboard Input & Hardware Interrupts

- **`UCW(ms)`** — *Until Clock Wait.* Sleeps `ms` milliseconds while slicing into `<= 10 ms` intervals so pending `UWC` / `#every` timers and `#IUCAT0`/`#IUCAT1` interrupts fire promptly.
- **`UWC(ms) E J(name)`** — *Until Wait Clock.* Non-blocking one-shot timer: schedules a call to `@name` (if subroutine) or jump to `@name` (if label) after `ms` milliseconds (`UCAT_MAX_TIMERS = 8`) and **immediately continues** running subsequent instructions. Services timers cleanly between instructions (`sp == 0`), across `UCW`/`U` frame flushes, and across Native x64 Silicon loops without freezing. Note: keep `E` or `F` between `UWC(ms)` and `J(name)`.
- **`#every(ms, name)` / `#stoptimer(name)`** — Starts or stops a repeating non-blocking interval timer calling `@name` every `ms` milliseconds. `#dt` returns milliseconds elapsed since the previous `U` flush.
- **`IUC(Key)`** — Evaluates to `1.0` if `Key` is currently held or latched since last check, else `0.0`:
  - **Named keys:** `Up`, `Down`, `Left`, `Right`, `Enter` (`Return`), `Space`, `Esc` (`Escape`), `Back` (`Backspace`), `Clear`, `2nd`, `Alpha`, `Mode`, `Del` (`Delete`), `Shift`, `Ctrl` (`Control`), `Alt`, `Tab`, `Caps` (`CapsLock`), `Ins` (`Insert`), `Home`, `End`, `PgUp` (`PageUp`), `PgDn` (`PageDown`), `Click` (`MouseLeft`), `RClick` (`MouseRight`), `Any` (triggers if *any* key is pressed!), `F1`..`F12`
  - **Punctuation & Alphanumeric:** `A`–`Z`, `0`–`9`, symbols (`Plus`, `Minus`, `Comma`, `Period`, `Slash`, `Equal`, `Semi`, or single chars `+`, `-`, etc.)
  - **Pointer & Key State:** `#mousex`, `#mousey` (canvas coordinates) and `#lastkey` (key code of last pressed key).
- **`#IUCAT0` / `#IUCAT1`** — Two hardware interrupt vectors:
  - Inline ISR: `#IUCAT0 ... @end`
  - Handler reference: `#IUCAT0 J(my_handler)` (validates that `@my_handler` exists)
  - Nested calls/timers respect ISR completion via `OP_RET`.

### 3.6 System Calls & Hardware Bridge (`O(#cmd)`)

`O(#command)` bridges UCAT code directly to native C drivers (`hal->syscall` or inline cases inside `ucat.c`), passing and returning values via the 4 registers `N, X, Y, Z`:

| Syscall | ID (`ucat_syscall_t`) | Typical Hardware / Desktop Role |
| --- | --- | --- |
| `O(#wlan)` | `UCAT_SYS_WLAN` (`1`) | ESP32 Wi-Fi init / network status |
| `O(#gpio)` | `UCAT_SYS_GPIO` (`2`) | Digital pin read/write (`X` pin, `Y` state) |
| `O(#i2c)` | `UCAT_SYS_I2C` (`3`) | I2C bus sensor transaction |
| `O(#spi)` | `UCAT_SYS_SPI` (`4`) | SPI peripheral / display transfer |
| `O(#uart)` | `UCAT_SYS_UART` (`5`) | Serial UART TX/RX |
| `O(#adc)` | `UCAT_SYS_ADC` (`6`) | Analog-to-digital voltage sampling |
| `O(#pwm)` | `UCAT_SYS_PWM` (`7`) | PWM duty cycle / WAV SFX trigger |
| `O(#ble)` | `UCAT_SYS_BLE` (`8`) | Bluetooth Low Energy hook |
| `O(#mus)` | `UCAT_SYS_MUS` (`9`) | Music / MIDI soundtrack control (`N` = track ID) |
| `O(#anything)` | `UCAT_SYS_CUSTOM` (`0`) | Custom user-defined string passed to `hal->syscall` |

### 3.7 Two-Pass Validation Rules & Static Memory Limits

Pass 1 parses syntax, collects all `#ARY`, `#De`, `@name`/`@end`, validates balanced `( )`, `[ ]`, `(( ))`, `_..._`, and `"..."`, and enforces structural bounds. Pass 2 emits compact little-endian bytecode and resolves every jump target, refusing to compile if any `J(name)`, `CR(name)`, or `#IUCAT` target is missing.

**Default Static Limits (`ucat.h`, overridable via `-D` flags):**

| Constant | Default | Meaning |
| --- | --- | --- |
| `UCAT_MAX_CODE_SIZE` | `32768` bytes | Maximum compiled bytecode buffer |
| `UCAT_MAX_STRINGS_SIZE` | `8192` bytes | String pool (`1024` on TI DOOM build) |
| `UCAT_MAX_LABELS` | `250` | Max `@labels` / subroutines |
| `UCAT_MAX_NAME_LEN` | `24` chars | Max identifier length |
| `UCAT_MAX_ARRAYS` | `48` | Max `#ARY` declarations |
| `UCAT_MAX_ARRAY_POOL` | `16384` floats | Total array pool elements (`1024` on TI DOOM build) |
| `UCAT_MAX_INIT_DATA` | `16384` items | Compile-time `#DATA` ROM table pool |
| `UCAT_MAX_FUNC_ARGS` | `8` args | Maximum formal parameters on `@fn(a, b, ...)` subroutines |
| `UCAT_MAX_FRAME_LOCALS` | `12` slots | Frame params + `#loc(...)` locals (`384` total across 32 frames) |
| `UCAT_MAX_ALIASES` | `128` | Max `#De` compile-time macros |
| `UCAT_STACK_SIZE` | `64` items | Operand evaluation stack depth |
| `UCAT_CALL_STACK_SIZE` | `32` frames | Subroutine/ISR call depth |
| `UCAT_MAX_TIMERS` | `8` | Simultaneous `UWC` / `#every` timers |
| `UCAT_MAX_STR_VARS` | `16` x `128` B | `#STR` string variables (`UCAT_STR_VAR_LEN = 128`) |
| `UCAT_MAX_FILES` | `4` handles | Concurrent `#fopen` file / `"appvar:"` streams |
| `UCAT_TRY_STACK_SIZE` | `8` levels | Nested `TRY(...) CATCH(err)(...)` blocks |
| `UCAT_MAX_STRUCTS` | `16` x `16` fields | `#STRUCT` types and fields |
| `UCAT_MAX_DEFINES` | `32` | Preprocessor `#define` symbols |
| `UCAT_MAX_NESTING` | `16` | Max nested blocks/expressions |

### 3.8 UCAT v6 Features (`#fixed`, `@fn(args)`, `#DATA`, 2D Tilemaps/Sprites, `#mml`, `#net`/`#ser`)

UCAT v6 adds six high-leverage features built for fast TI-83 CE/ESP32 execution and 2D game development (see [`examples/platformer_v6.ucat`](examples/platformer_v6.ucat)):

- **Integer / Fixed-Point Fast Mode:** Toggle `#fixed(on)` / `#fixed(off)` (`1` / `0`), truncate via `I(expr)`, or execute Q16.16 (`#qmul(a, b)`, `#qdiv(a, b)`) and exact integer (`#imul(a, b)`, `#idiv(a, b)`) operations to skip software float math in tight loops.
- **Parameterized Subroutines & Stack Frames:** Define `@draw_coin(gx, gy, bob) ... @end` (up to `8` parameters) and invoke with `J(draw_coin(X, Y, V(2)))`. Frame locals push/pop cleanly across nested and recursive calls up to `32` frames deep.
- **Structured ROM Data Tables (`#DATA`):** `#DATA(lvl) X=V(24) Y=V(8) { 0, 1, ... }` packs large tilemaps and palettes into `prog->init_data` with **zero init bytecode instructions**, copied into `#ARY` RAM during `ucat_vm_init`.
- **2D Tilemap & Flipped Sprite Blitters:** `#tilemap(map_ary, tileset, cam_x, cam_y, tile_sz, flags)` scrolls large 2D levels and `#sprite2d(sheet, spr_id, sx, sy, size_px, flags)` blits sprites with horizontal/vertical flip flags (`1=HFlip`, `2=VFlip`).
- **Polyphonic MML Chiptune Sequencer:** `#mml("t146 @0 l8 o4 c e g ; @2 l4 o2 c g")` synthesizes multi-voice chiptunes in-source without external audio files (`#mml("")` stops).
- **Hardware Comm & UDP Packet Buffers:** `#net(op, ary, len_or_port, ch)` (`op`: `0=bind`, `1=send`, `2=recv`, `3=close`) and `#ser(op, ary, len_or_baud, ch)` transfer binary/float slices directly between UCAT arrays and UDP/UART sockets.

### 3.9 UCAT v7 Features (Complete Structured Language + Systems Upgrade)

UCAT v7 completes the language across control flow, math, strings, data structures, storage, networking, error handling, and non-blocking timers while keeping `W`/`A`/`M`/`R` expression syntax clean (see [`examples/v7_showcase.ucat`](examples/v7_showcase.ucat)):

- **Rich Control Flow & Value Returns:** `If(...) Elf(...) Els(...)` (and `Elif`/`Else`), `For(v, start, end[, step])(...)` (with `N`/`X`/`Y`/`Z` or `#loc` counter), `RUL(cond)(...)` (Repeat-Until Loop), `Brk` / `Cnt`, `Swt(expr)( Cas(val)(...) Def(...) )`, and `Ret(expr)` (allowing `J(fn(args))` directly inside expressions).
- **Bitwise & Extended Math:** `AND`, `OR`, `NOR`, `XOR`, `SHL`, `SHR`, `BNT`, `NOT`, plus `Pw(b,e)`, `As`, `Ac`, `At`, `At2(y,x)`, `Ln`, `Lg`, `Ex`, `RND`, `CEL`, `SGN`, `MIN(a,b)`, `MAX(a,b)`, `CLP(x,lo,hi)`, and `LRP(a,b,t)`.
- **Strings, Formatting & Console Input:** `#STR(s) [= "val"]`, `{expr}` string interpolation inside `#screen E(...)`, `#w(...)`, and `FMT(dst, "...")`, plus `STRCAT`, `STRLEN`, `SUBSTR`, `STRFIND`, `STRCMP`, `CHR`, `ORD`, `TOSTR`, `TONUM`, and `INPUT(str[, prompt])`.
- **Structs, Enums, Local Scratch & Array Ops:** `#STRUCT(Type) { f0, f1 }` used via `#ARY(objs) X=V(8) as Type` (`objs[i].f0`), `#ENUM(E) { A, B = 10 }` (`A` or `E.A`), `#loc(a, b)` inside subroutines, and fast array utilities `FILL(a, v)`, `COPY(dst, src, n)`, `LENGTH(a)`, `FIND(a, v)`, `SORT(a)`.
- **Preprocessor Directives:** `#define FLAG [val]`, `#undef FLAG`, `#if`, `#ifdef`, `#ifndef`, `#elif`, `#else`, `#endif` for clean calculator/ESP32/PC multi-target code.
- **File / AppVar Storage, Binary Packing, Network, Errors & Timers:** `#fopen`/`#fread`/`#fwrite`/`#fclose`/`#fexists`/`#fdelete` (supporting real host files and `"appvar:name"` virtual TI AppVars), `#pack8`/`#pack16`/`#pack32` & `#unpack*`, `#tcp`/`#http`/`#json`, `TRY( ... ) CATCH(Z)( ... )` + `#throw(code)`, `#every(ms, fn)`/`#stoptimer(fn)`, `#dt`, `#clock(0..6)`, `#argc`, and `#argv(i)`.

---

## 4. UCAT Studio IDE, Strict Verifier & CLI Reference

### UCAT Studio UI Panels
- **Code Editor (Left) + Smart `"Did you mean ...?"` Helper Bar:** Live syntax highlighting, red error highlighting, plus a 2-row smart coding helper (fuzzy `"Did you mean ...?"` repairs for mistyped commands, C/Python idioms like `while`/`print`/`printf`, `@labels`, `#ARY` arrays, `#STRUCT` fields, `#ENUM` constants, plus `#screen` -> **`screenti83`** / **`screenpc`**, `IUC(...)` keys, `#color` swatches, and 1-click **`Fix: ...`** auto-repairs).
- **Pre-Run Safety Check & Paced Games:** Running any program displays the safety prompt (`"ALWAYS DOUBLE CHECK YOUR WORK, SAVE YOUR PROGRESS, CRASHES COMPLETELY CORRUPT YOUR WORK."`) so you can Save & Run cleanly, and both Snake (`UCW(125)`) and frame waits pace smoothly across VM and Native Silicon.
- **Interactive Cat Logo, `Update` & `Sound` Header:** Click/touch the **Pixel Cat Logo** for a playful **Meow! `=^._.^=`** audio synthesis & greeting, click **`Update`** to check GitHub Releases and download the newest `UCATStudio.exe` / `UCATGameStudio.exe`, and toggle chiptune/SFX audio with **`Sound: ON/MUTE`**.
- **PC Game Studio (`ucat_game_studio.py` / `UCATGameStudio.exe`):** Dedicated PC game development studio featuring a larger True 24-bit RGB & 640x360 HD DOOM viewport, clickable RGB Palette Swatches, interactive Synth Audio & Music tester, **Settings & Themes**, **`Search Cmd:`**, **Meow Cat Logo**, and full keyboard + mouse pointer capture.
- **Dual Output Screens — PC & TI-83 CE (Top Right):**
  - **PC Screen:** High-contrast OLED desktop output (`#05080d` cyan pixels / `#screen` terminal + color PPU) labeled `(PC Output — Desktop Display)`.
  - **TI-83 CE Screen:** Hardware calculator LCD (`#97ad86` olive monochrome `128x64` / `160x120` 256-color PLAYPAL PPU) labeled `(TI-83 Premium CE Emulator)`.
  - **One-at-a-Time `✕` Close & `#screen` Routing Bar:** Click **`✕`** in either panel's top corner to close it and enlarge the remaining screen (`2x` dual -> `3x` single); reopen anytime with **`PC Screen`** / **`TI-83 Screen`**. Click **`#screen -> BOTH / TI-83 / PC`** to pick which screen receives `#screen E(...)`, or click **`? Which #screen`** to overlay clear screen identity tags on both displays.
  - Interactive D-Pad, `2nd`/`Enter`/`Space`/`Clear`, **`Run`**, and **`IRQ0 (#IUCAT0)`** / **`IRQ1 (#IUCAT1)`** hardware trigger buttons sit right beneath the screens.
- **`Search Cmd:` Bar & Inspector Notebook (Bottom Right):**
  - **`Search Cmd:` Bar:** Type any command (even mistyped, e.g. `scren`, `uwc`, `sprite`) to get instant `"Did you mean ...?"` matching, exact **expected text/screen output**, what the command **does**, syntax, examples, and 1-click `+ Insert` buttons.
  - **Verifier & Audit:** Exact byte/pool usage progress bars + static audit findings (`UNUSED_FUNC`, `CR_HAZARD`, `NO_DISPLAY_FLUSH`, `TI_DOOM_STR_LIMIT`, `TI_DOOM_POOL_LIMIT`, `SINGLE_SHOT`) + thorough plain-English error advice.
  - **`#screen & HAL`:** Chronological `#screen E(...)` console log plus live GPIO LED toggles and ADC slider injected into `O(#gpio)` / `O(#adc)`.
  - **Registers & Silicon:** Live `N, X, Y, Z`, `PC`, `SP`, `CSP`, active `UWC` timers, operand stack, and array memory dump.
  - **Disassembler:** Complete bytecode table synchronized with the current `PC`.
  - **Cmd Search & Docs:** Searchable UCAT command browser & complete built-in reference card.
  - **Settings:** Switch live across **5 Themes** (*Obsidian Dark*, *Midnight Synthwave*, *Matrix Terminal*, *TI-83 Classic Light*, *Solarized Slate*), adjust editor font size (`A-` / `A+`), toggle the pre-run safety prompt, or pet the cat!

### Headless Verifier, C Exporter & Tester CLI

```powershell
# Strict headless verification (non-zero exit on compile error or warning with --strict)
python ucat_studio.py --verify examples/snake_ti83ce.ucat --strict

# Verify + inspect compiled bytecode disassembly or JSON report
python ucat_studio.py --verify examples/doom_ti83ce.ucat --asm
python ucat_studio.py --verify examples/snake_ti83ce.ucat --json

# Export a zero-compiler C99 header snapshot for TI-83 CE or ESP32
python ucat_studio.py --export-c examples/snake_ti83ce.ucat -o snake_precompiled.h

# File watcher & compiler/VM regression suite (1079B Snake + 7381B DOOM + compiler tests)
python ucat_tester.py check my_app.ucat
python ucat_tester.py watch my_app.ucat
python ucat_tester.py run my_app.ucat
python ucat_tester.py --self-test
```

---

## 5. Real Hardware Deployment (TI-83 Premium CE, ESP32 & C99)

### 5.1 Running Prebuilt `.8xp` Programs on TI-83 Premium CE / TI-84 Plus CE
1. Download [`UCATDOOM.8xp`](https://github.com/brunodobai-afk/ucat/releases/download/v1.0.1/UCATDOOM.8xp) and [`UCATSNAK.8xp`](https://github.com/brunodobai-afk/ucat/releases/download/v1.0.1/UCATSNAK.8xp) from Releases.
2. Send them to your calculator using **TI Connect CE** (or **TilEm / CEmu**).
3. Launch via `Asm(prgmUCATDOOM)` or `Asm(prgmUCATSNAK)` (requires the **CE C Libraries / clibs** if not using OS AppVar bundle — check your CEdev / clibs setup).
4. **Hardware Controls:**
   - **Snake:** Arrows move · `2nd` / `Enter` restart · `Clear` reset · `Alpha` triggers `#IUCAT0` Pause · `Mode` exits cleanly to TI-OS.
   - **DOOM E1M1 (`80x50` native `UCAT_TI_FAST` raycaster + `160x20` STBAR HUD):** Arrows move/turn · `2nd` fire/use · `1`–`4` weapons · `Alpha` triggers `#IUCAT0` automap overlay · `Mode` exits.

### 5.2 Building from Source with CEdev
```bash
make -C ti83ce         # Builds ti83ce/bin/UCATSNAK.8xp
make -C ti83ce_doom    # Builds ti83ce_doom/bin/UCATDOOM.8xp (-DUCAT_TI_FAST=1)
```

### 5.3 Running PC 1080p HD DOOM & Multi-Track MIDI Jukebox
```powershell
python doom_pc.py --verbose            # 1280x720 HD windowed + VM telemetry
python doom_pc.py --1080p --track 6    # Fullscreen 1920x1080 + Gate of Iron metal track
python doom_pc.py --retro              # Classic 160x120 retro PPU
python doom_pc.py --midi custom.mid    # Load custom General MIDI file into Track 1
```
Controls: `WASD` / `Up`/`Down` move · `Left`/`Right`, `Q`/`E`, or mouse-look click to turn · `Space`/`Ctrl`/Click fire · `1`–`4` weapons · `M` automap · `N` next track (9 built-in tracks) · `F11` 1080p toggle · `R` restart.

### 5.4 Embedding UCAT on ESP32 / Microcontrollers / Servers (C99)
Compile and run the full C99 test suite across all three VM profiles:
```bash
gcc -std=c99 -Wall -Wextra -Werror ucat.c test_ucat.c -lm -o test_ucat_mono
gcc -std=c99 -Wall -Wextra -Werror -DUCAT_ENABLE_COLOR=1 -Iti83ce_doom/src ucat.c test_ucat.c -lm -o test_ucat_color
gcc -std=c99 -Wall -Wextra -Werror -DUCAT_ENABLE_COLOR=1 -DUCAT_TI_FAST=1 -Iti83ce_doom/src ucat.c test_ucat.c -lm -o test_ucat_ti_fast
```
For ultra-small flash targets (like TI-83 CE with precompiled bytecode), define `-DUCAT_NO_COMPILER=1` and load the header exported from `ucat_studio.py --export-c`.

---

## 6. Full Runnable Example: Interactive Pixel Cursor App

Paste this straight into **UCAT Studio** and press **`F5`** (or click **Run**), then click the LCD screen and move the box with your **Arrow Keys**, press **Clear** to reset, or click **`IRQ0 (#IUCAT0)`**:

```text
_ Interactive TI-83 CE Screen & Hardware Demo — developed by deepdev _
#ARY(st) X=V(4) Y=V(1)
#De(px, st[0])
#De(py, st[1])
#De(steps, st[2])
#De(paused, st[3])

px = V(60)
py = V(28)
steps = V(0)
paused = V(0)

#screen E("SCREEN & GRAPHICS ACTIVE!")
#screen E(USE ARROWS OR IRQ0)

#IUCAT0
    paused = V(1) A paused
    (paused E V(1)) If( #screen E(PAUSED VIA #IUCAT0) )
    (paused E V(0)) If( #screen E(RESUMED) )
@end

((
    IUC(Clear) If(
        px = V(60)  py = V(28)  steps = V(0)
        #screen E(POSITION RESET)
    )

    (paused E V(0)) If(
        IUC(Right) If( (px St V(116)) If( px = px W V(2)  steps = steps W V(1) ) )
        IUC(Left)  If( (px Bt V(4))   If( px = px A V(2)  steps = steps W V(1) ) )
        IUC(Down)  If( (py St V(52))  If( py = py W V(2)  steps = steps W V(1) ) )
        IUC(Up)    If( (py Bt V(4))   If( py = py A V(2)  steps = steps W V(1) ) )
    )

    J(draw_screen)
    U
    UCW(30)
))

@draw_screen
    CRA

    _ Outer LCD frame (128x64) _
    DSP(X=0 Y=0)     UH(X=127 Y=0)
    UV(X=127 Y=63)   UH(X=0 Y=63)
    UV(X=0 Y=0)

    _ 8x8 Player Cursor at (px, py) _
    X = px  Y = py
    DSP(X=X Y=Y)         UH(X=X W V(7) Y=Y)
    UV(X=X W V(7) Y=Y W V(7))
    UH(X=X Y=Y W V(7))
    UV(X=X Y=Y)
@end
```

---

<p align="center">
  <strong>Developed by deepdev</strong> · MIT License
</p>
