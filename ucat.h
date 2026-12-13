/**
 * @file ucat.h
 * @brief Bytecode opcodes, compiler diagnostics, and VM definitions for UCAT.
 *
 * UCAT is an ultra-fast, low-memory stack/register hybrid language designed
 * for microcontrollers (ESP32, TI-83 / eZ80) and lightweight servers.
 */

#ifndef UCAT_H
#define UCAT_H

#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/* --------------------------------------------------------------------------
 * Tunable Static Memory Limits (override via compiler -D flags if desired)
 * -------------------------------------------------------------------------- */

#ifndef UCAT_MAX_CODE_SIZE
#define UCAT_MAX_CODE_SIZE 32768U
#endif

#ifndef UCAT_MAX_STRINGS_SIZE
#define UCAT_MAX_STRINGS_SIZE 8192U
#endif

#ifndef UCAT_MAX_LABELS
#define UCAT_MAX_LABELS 250U
#endif

#ifndef UCAT_MAX_NAME_LEN
#define UCAT_MAX_NAME_LEN 24U
#endif

#ifndef UCAT_MAX_ARRAYS
#define UCAT_MAX_ARRAYS 48U
#endif

#ifndef UCAT_MAX_ARRAY_POOL
#define UCAT_MAX_ARRAY_POOL 16384U
#endif

#ifndef UCAT_MAX_ALIASES
#define UCAT_MAX_ALIASES 128U
#endif

#ifndef UCAT_MAX_ALIAS_LEN
#define UCAT_MAX_ALIAS_LEN 64U
#endif

#ifndef UCAT_STACK_SIZE
#define UCAT_STACK_SIZE 64U
#endif

#ifndef UCAT_CALL_STACK_SIZE
#define UCAT_CALL_STACK_SIZE 32U
#endif

#ifndef UCAT_MAX_TIMERS
#define UCAT_MAX_TIMERS 8U
#endif

#ifndef UCAT_MAX_PATCHES
#define UCAT_MAX_PATCHES 1024U
#endif

#ifndef UCAT_MAX_NESTING
#define UCAT_MAX_NESTING 16U
#endif

#ifndef UCAT_MAX_FUNC_ARGS
#define UCAT_MAX_FUNC_ARGS 8U
#endif

#ifndef UCAT_MAX_FRAME_LOCALS
#define UCAT_MAX_FRAME_LOCALS 12U
#endif

#define UCAT_MAX_LOCAL_SLOTS ((uint32_t)UCAT_CALL_STACK_SIZE * (uint32_t)UCAT_MAX_FRAME_LOCALS)

#ifndef UCAT_MAX_INIT_DATA
#define UCAT_MAX_INIT_DATA UCAT_MAX_ARRAY_POOL
#endif

#ifndef UCAT_MAX_STR_VARS
#define UCAT_MAX_STR_VARS 16U
#endif

#ifndef UCAT_STR_VAR_LEN
#define UCAT_STR_VAR_LEN 128U
#endif

#ifndef UCAT_MAX_FILES
#define UCAT_MAX_FILES 4U
#endif

#ifndef UCAT_TRY_STACK_SIZE
#define UCAT_TRY_STACK_SIZE 8U
#endif

#ifndef UCAT_MAX_STRUCTS
#define UCAT_MAX_STRUCTS 16U
#endif

#ifndef UCAT_MAX_STRUCT_FIELDS
#define UCAT_MAX_STRUCT_FIELDS 16U
#endif

#ifndef UCAT_MAX_DEFINES
#define UCAT_MAX_DEFINES 32U
#endif

#ifndef UCAT_DISP_W
#define UCAT_DISP_W 128U
#endif

#ifndef UCAT_DISP_H
#define UCAT_DISP_H 64U
#endif

#ifndef UCAT_ENABLE_COLOR
#define UCAT_ENABLE_COLOR 0
#endif

#ifndef UCAT_DISP_CW
#define UCAT_DISP_CW 160U
#endif

#ifndef UCAT_DISP_CH
#define UCAT_DISP_CH 120U
#endif

#define UCAT_FB_BYTES   (((uint32_t)UCAT_DISP_W * (uint32_t)UCAT_DISP_H + 7U) / 8U)
#define UCAT_CFB_BYTES  ((uint32_t)UCAT_DISP_CW * (uint32_t)UCAT_DISP_CH)
#define UCAT_INVALID_PC 0xFFFFU

#ifndef UCAT_NUM_T
typedef float ucat_num_t;
#else
typedef UCAT_NUM_T ucat_num_t;
#endif

/* --------------------------------------------------------------------------
 * Bytecode Opcodes (1 byte each; 0x00 is NOP so wiped blocks are valid NOPs)
 * -------------------------------------------------------------------------- */

typedef enum ucat_opcode {
    OP_NOP           = 0x00, /* No-op (CR() fills cleared RAM blocks with 0x00) */
    OP_HALT          = 0x01, /* Clean program termination */
    OP_CLEARED       = 0x02, /* Trap: jump into CR()-cleared function block */

    /* Values & Operand Stack */
    OP_PUSH_0        = 0x03, /* Push 0.0 */
    OP_PUSH_1        = 0x04, /* Push 1.0 */
    OP_PUSH_I8       = 0x05, /* [int8_t imm] Push signed 8-bit integer */
    OP_PUSH_F32      = 0x06, /* [float f32]  Push 32-bit IEEE-754 float */
    OP_POP           = 0x07, /* Discard top stack item */

    /* 4 Fast Register Variables: N, X, Y, Z */
    OP_LOAD_N        = 0x08, /* Push N */
    OP_LOAD_X        = 0x09, /* Push X */
    OP_LOAD_Y        = 0x0A, /* Push Y */
    OP_LOAD_Z        = 0x0B, /* Push Z */
    OP_STORE_N       = 0x0C, /* Pop -> N */
    OP_STORE_X       = 0x0D, /* Pop -> X */
    OP_STORE_Y       = 0x0E, /* Pop -> Y */
    OP_STORE_Z       = 0x0F, /* Pop -> Z */

    /* Arrays & Memory Clear */
    OP_ARY_LOAD      = 0x10, /* [uint8_t ary_id]             [idx] -> [val] */
    OP_ARY_STORE     = 0x11, /* [uint8_t ary_id]        [idx, val] -> []    */
    OP_ARY_LOAD2D    = 0x12, /* [uint8_t ary_id]          [ix, iy] -> [val] */
    OP_ARY_STORE2D   = 0x13, /* [uint8_t ary_id]     [ix, iy, val] -> []    */
    OP_CRA           = 0x14, /* Clear All: N,X,Y,Z = 0 + clear display buffer */
    OP_CR_BLOCK      = 0x15, /* [uint8_t block_id] Wipe function block memory */

    /* Math Commands */
    OP_ADD           = 0x16, /* W:  [a, b] -> [a + b] */
    OP_SUB           = 0x17, /* A:  [a, b] -> [a - b] */
    OP_MUL           = 0x18, /* M:  [a, b] -> [a * b] */
    OP_DIV           = 0x19, /* R:  [a, b] -> [a / b] */
    OP_NEG           = 0x1A, /* -x: [a]    -> [-a]    */
    OP_SQRT          = 0x1B, /* R(x): [a]  -> [sqrt(a)] */
    OP_SIN           = 0x1C, /* Si: [a]    -> [sin(a)]  */
    OP_COS           = 0x1D, /* Co: [a]    -> [cos(a)]  */
    OP_TAN           = 0x1E, /* Ta: [a]    -> [tan(a)]  */

    /* Logic & Comparisons */
    OP_EQ            = 0x1F, /* E:  [a, b] -> [a == b ? 1 : 0] */
    OP_LT            = 0x20, /* St: [a, b] -> [a <  b ? 1 : 0] */
    OP_GT            = 0x21, /* Bt: [a, b] -> [a >  b ? 1 : 0] */

    /* Output & Graphics */
    OP_PRINT_STR     = 0x22, /* [uint16_t str_off]          #screen E(text) */
    OP_PRINT_VAR     = 0x23, /* [uint8_t reg_id]            #screen E(X)    */
    OP_PRINT_VAL     = 0x24, /* [val] -> []                 #screen E(expr) */
    OP_DSP           = 0x25, /* [x, y] -> []                Draw pixel      */
    OP_UH            = 0x26, /* [x, y] -> []                Horiz line      */
    OP_UV            = 0x27, /* [x, y] -> []                Vert line       */
    OP_DISPLAY_UNTIL = 0x28, /* U: Flush & hold graphics buffer */

    /* Timing & Input */
    OP_UCW           = 0x29, /* [ms] -> []                  Pause execution */
    OP_UWC_JMP       = 0x2A, /* [uint16_t pc]  [ms] -> []   Timed jump      */
    OP_UWC_CALL      = 0x2B, /* [uint16_t pc]  [ms] -> []   Timed call      */
    OP_KEY           = 0x2C, /* [uint8_t key_id]            Push 1 if pressed */

    /* Control Flow */
    OP_JMP           = 0x2D, /* [uint16_t pc] Unconditional jump */
    OP_JZ            = 0x2E, /* [uint16_t pc] Jump if popped value == 0 */
    OP_CALL          = 0x2F, /* [uint16_t pc] Subroutine call */
    OP_RET           = 0x30, /* @end: Return from subroutine/ISR, or halt */

    /* System Calls & Hardware Bridge */
    OP_SYSCALL       = 0x31, /* [uint8_t sys_id, uint16_t str_off] O(#cmd) */

    /* UCAT v2 Extensions (first+second letter commands) */
    OP_MOD           = 0x32, /* Mo: [a, b] -> [fmod(a, b)] */
    OP_NEQ           = 0x33, /* Ne: [a, b] -> [a != b ? 1 : 0] */
    OP_AND           = 0x34, /* An: [a, b] -> [(a && b) ? 1 : 0] */
    OP_OR            = 0x35, /* Or: [a, b] -> [(a || b) ? 1 : 0] */
    OP_FLOOR         = 0x36, /* Fl: [a]    -> [floor(a)] */
    OP_ABS           = 0x37, /* Ab: [a]    -> [fabs(a)] */

    /* UCAT v3 Color & PPU Graphics */
    OP_CLR_COLOR     = 0x38, /* Cf(c): clear 160x120 color buffer to palette index c */
    OP_SET_COLOR     = 0x39, /* Cl(c): set active 8-bit draw color index (0..254) */
    OP_BG            = 0x3A, /* Bg(pa, mode, tint): sky/horizon fill or red/gold LUT tint */
    OP_RAYCAST       = 0x3B, /* Rc(map, zb, px, py, pa, tick): textured 160x100 Doom cast */
    OP_SPRITE3D      = 0x3C, /* Sp(id, wx, wy, shade): Z-buffered 3D sprite projection */
    OP_BLIT2D        = 0x3D, /* Bl(id, sx, sy, opt): 2D HUD/weapon blit or red digits (id=-1) */

    /* UCAT v4 Extended Outputs, True RGB Color, Sound & Utility */
    OP_SCREEN_TARGET = 0x3E, /* [uint8_t target]: 1=TI-83, 2=PC, 3=both (#screenti83/#screenpc) */
    OP_CLS           = 0x3F, /* #cls: clear screen pixels & text cursor without resetting N,X,Y,Z */
    OP_SET_RGB       = 0x40, /* #rgb(r,g,b) / #color(...): enable color mode & set RGB ink */
    OP_WPRINT_STR    = 0x41, /* [uint8_t has_xy, uint16_t str_off]: draw bitmap text on screen */
    OP_WPRINT_VAL    = 0x42, /* [uint8_t has_xy]: draw formatted number on screen */
    OP_LINE          = 0x43, /* #line(x0,y0,x1,y1): draw Bresenham line */
    OP_RECT          = 0x44, /* #rect(x,y,w,h): draw filled rectangle */
    OP_BOX           = 0x45, /* #box(x,y,w,h): draw outline rectangle */
    OP_CIRCLE        = 0x46, /* [uint8_t filled]: #circle / #disc(cx,cy,r) */
    OP_SOUND         = 0x47, /* [uint8_t mode]: 0=#sfx(id), 1=#beep(f,ms), 2=#tone(f,ms,wave) */
    OP_MUSIC         = 0x48, /* #mus(track): start/stop synthesized/MIDI soundtrack */
    OP_RAND          = 0x49, /* #rand(max): push pseudo-random number */
    OP_INPUT_VAL     = 0x4A, /* [uint8_t kind]: 0=#time, 1=#mousex, 2=#mousey, 3=#lastkey */
    OP_SET_PACK      = 0x4B, /* #pack(id): select PPU asset pack (0=DOOM, 1=Spooky Mansion) */
    OP_SET_FOG       = 0x4C, /* #fog(dist, r, g, b): atmospheric depth fog / flashlight */
    OP_SCARE         = 0x4D, /* #scare(id, x, y, opt): fullscreen scare / HUD / FX overlay */

    /* UCAT v6 Extensions: Fixed-Point ALU, Locals, 2D Tile/Sprite, MML, Comm Buffers */
    OP_SET_FIXED     = 0x4E, /* #fixed(mode): toggle Q16.16 fixed-point fast mode */
    OP_TO_INT        = 0x4F, /* I(x): fast signed 32-bit integer truncation */
    OP_QMUL          = 0x50, /* #qmul(a, b): Q16.16 fixed-point multiply */
    OP_QDIV          = 0x51, /* #qdiv(a, b): Q16.16 fixed-point divide */
    OP_IMUL          = 0x52, /* #imul(a, b): fast 32-bit integer multiply */
    OP_IDIV          = 0x53, /* #idiv(a, b): fast 32-bit integer divide */
    OP_ENTER_ARGS    = 0x54, /* [uint8_t argc]: pop call args into current frame locals */
    OP_LOAD_LOCAL    = 0x55, /* [uint8_t slot]: push frame local parameter */
    OP_STORE_LOCAL   = 0x56, /* [uint8_t slot]: pop into frame local parameter */
    OP_TILEMAP       = 0x57, /* [uint8_t map_id, uint8_t tiles_id]: 2D scrolling tilemap */
    OP_SPRITE2D      = 0x58, /* [uint8_t sheet_id]: 2D flipped/scaled sprite blitter */
    OP_MML           = 0x59, /* [uint16_t str_off]: MML music tracker string */
    OP_COMM_BUF      = 0x5A, /* [uint8_t bus, uint8_t ary_id]: #net / #ser buffer IO */

    /* UCAT v7 Complete Language Extensions */
    OP_DUP           = 0x5B, /* [a] -> [a, a] Duplicate top of stack */
    OP_RET_VAL       = 0x5C, /* [val] -> [] Store return value and return from subroutine */
    OP_PUSH_RET      = 0x5D, /* [] -> [vm->ret_val] Push return value after J(fn()) */
    OP_NOT           = 0x5E, /* [a] -> [(a == 0) ? 1 : 0] Logical NOT */
    OP_BITWISE       = 0x5F, /* [uint8_t sub]: 0=AND 1=OR 2=NOR 3=XOR 4=SHL 5=SHR 6=BNT */
    OP_MATH_EXT      = 0x60, /* [uint8_t sub]: Pw As Ac At At2 Ln Lg Ex RND CEL SGN MIN MAX CLP LRP */
    OP_STR_LIT       = 0x61, /* [uint8_t mode, uint8_t sid, uint16_t str_off]: string literal ops */
    OP_STR_OP        = 0x62, /* [uint8_t sub, uint8_t a_sid, uint8_t b_sid]: string operations */
    OP_FMT           = 0x63, /* [uint8_t sub, uint8_t arg, uint16_t str_off]: formatted text/screen */
    OP_ARY_UTIL      = 0x64, /* [uint8_t sub, uint8_t ary0, uint8_t ary1]: FILL COPY LENGTH FIND SORT */
    OP_TRY_BEGIN     = 0x65, /* [uint16_t catch_pc]: Push TRY/CATCH trap frame */
    OP_TRY_END       = 0x66, /* Pop TRY/CATCH trap frame cleanly */
    OP_SYS_IO        = 0x67  /* [uint8_t sub, uint8_t arg0, uint8_t arg1]: Files/Pack/TCP/HTTP/JSON/Timer/Clock/CLI/Throw */
} ucat_opcode_t;

/* --------------------------------------------------------------------------
 * Registers, Input Keys, Hardware Syscalls, Error Codes
 * -------------------------------------------------------------------------- */

typedef enum ucat_reg {
    UCAT_REG_N = 0,
    UCAT_REG_X = 1,
    UCAT_REG_Y = 2,
    UCAT_REG_Z = 3
} ucat_reg_t;

typedef enum ucat_key {
    UCAT_KEY_NONE  = 0,
    UCAT_KEY_UP    = 1,
    UCAT_KEY_DOWN  = 2,
    UCAT_KEY_LEFT  = 3,
    UCAT_KEY_RIGHT = 4,
    UCAT_KEY_ENTER = 5,
    UCAT_KEY_SPACE = 6,
    UCAT_KEY_ESC   = 7,
    UCAT_KEY_BACK  = 8,
    UCAT_KEY_CLEAR = 9,
    UCAT_KEY_2ND   = 10,
    UCAT_KEY_ALPHA = 11,
    UCAT_KEY_MODE  = 12,
    UCAT_KEY_DEL    = 13,
    UCAT_KEY_F1     = 14,
    UCAT_KEY_F2     = 15,
    UCAT_KEY_F3     = 16,
    UCAT_KEY_F4     = 17,
    UCAT_KEY_SHIFT  = 18,
    UCAT_KEY_CTRL   = 19,
    UCAT_KEY_ALT    = 20,
    UCAT_KEY_TAB    = 21,
    UCAT_KEY_CAPS   = 22,
    UCAT_KEY_F5     = 23,
    UCAT_KEY_F6     = 24,
    UCAT_KEY_F7     = 25,
    UCAT_KEY_F8     = 26,
    UCAT_KEY_F9     = 27,
    UCAT_KEY_F10    = 28,
    UCAT_KEY_F11    = 29,
    UCAT_KEY_F12    = 30,
    UCAT_KEY_INS    = 31,
    UCAT_KEY_HOME   = 32,
    UCAT_KEY_END    = 33,
    UCAT_KEY_PGUP   = 34,
    UCAT_KEY_PGDN   = 35,
    UCAT_KEY_CLICK     = 36,
    UCAT_KEY_RCLICK    = 37,
    UCAT_KEY_MCLICK    = 38,
    UCAT_KEY_WHEELUP   = 39,
    UCAT_KEY_WHEELDOWN = 40,
    UCAT_KEY_ANY       = 255
    /* Printable ASCII '0'..'9' (48..57), 'A'..'Z' (65..90), and symbols (33..126) are also valid */
} ucat_key_t;

typedef enum ucat_syscall {
    UCAT_SYS_CUSTOM = 0,
    UCAT_SYS_WLAN   = 1, /* #wlan */
    UCAT_SYS_GPIO   = 2, /* #gpio */
    UCAT_SYS_I2C    = 3, /* #i2c  */
    UCAT_SYS_SPI    = 4, /* #spi  */
    UCAT_SYS_UART   = 5, /* #uart */
    UCAT_SYS_ADC    = 6, /* #adc  */
    UCAT_SYS_PWM    = 7, /* #pwm  */
    UCAT_SYS_BLE    = 8, /* #ble  */
    UCAT_SYS_MUS    = 9  /* #mus  (Music/Soundtrack MIDI & synth driver) */
} ucat_syscall_t;

typedef enum ucat_err {
    UCAT_OK = 0,
    UCAT_ERR_INVALID_ARG,
    UCAT_ERR_SYNTAX,
    UCAT_ERR_UNCLOSED_PAREN,
    UCAT_ERR_UNMATCHED_PAREN,
    UCAT_ERR_UNCLOSED_LOOP,
    UCAT_ERR_UNMATCHED_LOOP,
    UCAT_ERR_UNCLOSED_COMMENT,
    UCAT_ERR_UNCLOSED_STRING,
    UCAT_ERR_UNCLOSED_BLOCK,
    UCAT_ERR_UNDEFINED_LABEL,
    UCAT_ERR_DUPLICATE_LABEL,
    UCAT_ERR_UNEXPECTED_END,
    UCAT_ERR_UNDEFINED_ARRAY,
    UCAT_ERR_DUPLICATE_ARRAY,
    UCAT_ERR_BAD_ARRAY_DIM,
    UCAT_ERR_CAPACITY,
    UCAT_ERR_STACK_OVERFLOW,
    UCAT_ERR_STACK_UNDERFLOW,
    UCAT_ERR_CALL_OVERFLOW,
    UCAT_ERR_DIV_ZERO,
    UCAT_ERR_DOMAIN,
    UCAT_ERR_ARRAY_OOB,
    UCAT_ERR_CLEARED_FUNC,
    UCAT_ERR_STEP_LIMIT,
    UCAT_ERR_INVALID_PROGRAM,
    UCAT_ERR_IO
} ucat_err_t;

/* --------------------------------------------------------------------------
 * Tokenizer Types
 * -------------------------------------------------------------------------- */

typedef enum ucat_tok_type {
    TOK_EOF = 0,
    TOK_ERR,
    TOK_NUM,
    TOK_STRING,
    TOK_IDENT,
    TOK_REG,          /* sub: ucat_reg_t */
    TOK_LPAREN,
    TOK_RPAREN,
    TOK_LBRACK,
    TOK_RBRACK,
    TOK_LBRACE,
    TOK_RBRACE,
    TOK_EQ_ASSIGN,    /* '=' */
    TOK_COMMA,
    TOK_MINUS,        /* '-' unary */
    TOK_HASH,
    TOK_AT,
    TOK_DOT,

    /* Math & Logic Keywords */
    TOK_KW_V,
    TOK_KW_W,
    TOK_KW_A,
    TOK_KW_M,
    TOK_KW_R,
    TOK_KW_MO,        /* Mo (Modulo) */
    TOK_KW_SI,
    TOK_KW_CO,
    TOK_KW_TA,
    TOK_KW_SQ,        /* Sq (Square root) */
    TOK_KW_FL,        /* Fl (Floor) */
    TOK_KW_AB,        /* Ab (Absolute value) */
    TOK_KW_I,         /* I (Integer truncation) */
    TOK_KW_E,
    TOK_KW_NE,        /* Ne (Not equal) */
    TOK_KW_ST,
    TOK_KW_BT,
    TOK_KW_AN,        /* An (Logical AND) */
    TOK_KW_OR,        /* Or (Logical OR) */
    TOK_KW_IF,        /* If (Conditional branch) */
    TOK_KW_ELS,       /* Els (Else branch) */
    TOK_KW_ELF,       /* Elf (Else-If branch) */
    TOK_KW_RUL,       /* RUL (Repeat Until Loop) */
    TOK_KW_FOR,       /* For (Counted loop) */
    TOK_KW_BRK,       /* Brk (Loop/switch break) */
    TOK_KW_CNT,       /* Cnt (Loop continue) */
    TOK_KW_SWT,       /* Swt (Switch) */
    TOK_KW_CAS,       /* Cas (Case) */
    TOK_KW_DEF,       /* Def (Default) */
    TOK_KW_RET,       /* Ret (Return value) */
    TOK_KW_NOT,       /* NOT (Logical NOT) */
    TOK_KW_BIT_AND,   /* AND (Bitwise AND) */
    TOK_KW_BIT_OR,    /* OR  (Bitwise OR) */
    TOK_KW_BIT_NOR,   /* NOR (Bitwise NOR) */
    TOK_KW_BIT_XOR,   /* XOR (Bitwise XOR) */
    TOK_KW_SHL,       /* SHL (Shift left) */
    TOK_KW_SHR,       /* SHR (Shift right) */
    TOK_KW_BNT,       /* BNT (Bitwise NOT) */
    TOK_KW_PW,        /* Pw  (pow) */
    TOK_KW_AS,        /* As  (asin) */
    TOK_KW_AC,        /* Ac  (acos) */
    TOK_KW_AT,        /* At  (atan) */
    TOK_KW_AT2,       /* At2 (atan2) */
    TOK_KW_LN,        /* Ln  (log) */
    TOK_KW_LG,        /* Lg  (log10) */
    TOK_KW_EX,        /* Ex  (exp) */
    TOK_KW_RND,       /* RND (round) */
    TOK_KW_CEL,       /* CEL (ceil) */
    TOK_KW_SGN,       /* SGN (sign) */
    TOK_KW_MIN,       /* MIN (min) */
    TOK_KW_MAX,       /* MAX (max) */
    TOK_KW_CLP,       /* CLP (clamp) */
    TOK_KW_LRP,       /* LRP (lerp) */
    TOK_KW_TRY,       /* TRY */
    TOK_KW_CATCH,     /* CATCH */
    TOK_KW_STRCAT,    /* STRCAT */
    TOK_KW_STRLEN,    /* STRLEN */
    TOK_KW_SUBSTR,    /* SUBSTR */
    TOK_KW_STRFIND,   /* STRFIND */
    TOK_KW_STRCMP,    /* STRCMP */
    TOK_KW_CHR,       /* CHR */
    TOK_KW_ORD,       /* ORD */
    TOK_KW_TOSTR,     /* TOSTR */
    TOK_KW_TONUM,     /* TONUM */
    TOK_KW_FMT,       /* FMT */
    TOK_KW_INPUT,     /* INPUT */
    TOK_KW_FILL,      /* FILL */
    TOK_KW_COPY,      /* COPY */
    TOK_KW_LENGTH,    /* LENGTH */
    TOK_KW_FIND,      /* FIND */
    TOK_KW_SORT,      /* SORT */

    /* Memory, Graphics, Timing, Flow, Syscall */
    TOK_KW_CRA,
    TOK_KW_CR,
    TOK_KW_DSP,
    TOK_KW_UH,
    TOK_KW_UV,
    TOK_KW_CF,        /* Cf (Clear 256-color frame) */
    TOK_KW_CL,        /* Cl (Set 256-color ink) */
    TOK_KW_BG,        /* Bg (Background sky/tint) */
    TOK_KW_RC,        /* Rc (Textured 3D raycast) */
    TOK_KW_SP,        /* Sp (Z-buffered 3D sprite) */
    TOK_KW_BL,        /* Bl (2D HUD/weapon blit) */
    TOK_KW_U,
    TOK_KW_UCW,
    TOK_KW_UWC,
    TOK_KW_IUC,
    TOK_KW_J,
    TOK_KW_O,

    /* Directives & Labels */
    TOK_DIR_ARY,         /* #ARY */
    TOK_DIR_DE,          /* #De (alias) */
    TOK_DIR_SCREEN,      /* #screen */
    TOK_DIR_SCREENTI83,  /* #screenti83 */
    TOK_DIR_SCREENPC,    /* #screenpc */
    TOK_DIR_W,           /* #w */
    TOK_DIR_CLS,         /* #cls */
    TOK_DIR_RGB,         /* #rgb */
    TOK_DIR_COLOR,       /* #color */
    TOK_DIR_RECT,        /* #rect */
    TOK_DIR_BOX,         /* #box */
    TOK_DIR_LINE,        /* #line */
    TOK_DIR_CIRCLE,      /* #circle */
    TOK_DIR_DISC,        /* #disc */
    TOK_DIR_SFX,         /* #sfx */
    TOK_DIR_BEEP,        /* #beep */
    TOK_DIR_TONE,        /* #tone */
    TOK_DIR_MUS,         /* #mus */
    TOK_DIR_PACK,        /* #pack */
    TOK_DIR_FOG,         /* #fog */
    TOK_DIR_SCARE,       /* #scare */
    TOK_DIR_RAND,        /* #rand */
    TOK_DIR_TIME,        /* #time */
    TOK_DIR_MOUSEX,      /* #mousex */
    TOK_DIR_MOUSEY,      /* #mousey */
    TOK_DIR_LASTKEY,     /* #lastkey */
    TOK_DIR_HALT,        /* #halt / #stop */
    TOK_DIR_WAIT,        /* #wait */
    TOK_DIR_IUCAT0,      /* #IUCAT0 */
    TOK_DIR_IUCAT1,      /* #IUCAT1 */
    TOK_DIR_FIXED,       /* #fixed */
    TOK_DIR_QMUL,        /* #qmul */
    TOK_DIR_QDIV,        /* #qdiv */
    TOK_DIR_IMUL,        /* #imul */
    TOK_DIR_IDIV,        /* #idiv */
    TOK_DIR_DATA,        /* #DATA */
    TOK_DIR_TILEMAP,     /* #tilemap */
    TOK_DIR_SPRITE2D,    /* #sprite2d */
    TOK_DIR_MML,         /* #mml */
    TOK_DIR_NET,         /* #net */
    TOK_DIR_SER,         /* #ser */
    TOK_DIR_STR,         /* #STR */
    TOK_DIR_STRUCT,      /* #STRUCT */
    TOK_DIR_LOC,         /* #loc */
    TOK_DIR_ENUM,        /* #ENUM */
    TOK_DIR_FOPEN,       /* #fopen */
    TOK_DIR_FREAD,       /* #fread */
    TOK_DIR_FWRITE,      /* #fwrite */
    TOK_DIR_FCLOSE,      /* #fclose */
    TOK_DIR_FEXISTS,     /* #fexists */
    TOK_DIR_FDELETE,     /* #fdelete */
    TOK_DIR_PACK8,       /* #pack8 */
    TOK_DIR_PACK16,      /* #pack16 */
    TOK_DIR_PACK32,      /* #pack32 */
    TOK_DIR_UNPACK8,     /* #unpack8 */
    TOK_DIR_UNPACK16,    /* #unpack16 */
    TOK_DIR_UNPACK32,    /* #unpack32 */
    TOK_DIR_TCP,         /* #tcp */
    TOK_DIR_HTTP,        /* #http */
    TOK_DIR_JSON,        /* #json */
    TOK_DIR_EVERY,       /* #every */
    TOK_DIR_STOPTIMER,   /* #stoptimer */
    TOK_DIR_DT,          /* #dt */
    TOK_DIR_CLOCK,       /* #clock */
    TOK_DIR_ARGC,        /* #argc */
    TOK_DIR_ARGV,        /* #argv */
    TOK_DIR_THROW,       /* #throw */
    TOK_AT_END,          /* @end */
    TOK_AT_LABEL         /* @name */
} ucat_tok_type_t;

typedef struct ucat_token {
    ucat_tok_type_t type;
    const char     *ptr;      /* Pointer to token text (main source or #De alias) */
    uint16_t        offset;   /* Byte offset in current buffer */
    uint16_t        len;      /* Token byte length */
    uint16_t        line;     /* 1-based line number */
    uint16_t        col;      /* 1-based column number */
    uint8_t         sub;      /* Sub-code (e.g. ucat_reg_t) */
    ucat_num_t      num_val;  /* Parsed numeric value for TOK_NUM */
    ucat_err_t      err_code; /* Error detail when type == TOK_ERR */
} ucat_token_t;

typedef struct ucat_diag {
    ucat_err_t err;
    uint16_t   line;
    uint16_t   col;
    char       message[96];
} ucat_diag_t;

/* --------------------------------------------------------------------------
 * Compiled Program & VM State
 * -------------------------------------------------------------------------- */

typedef struct ucat_label_info {
    char     name[UCAT_MAX_NAME_LEN];
    uint16_t start_pc; /* Bytecode offset of label / block start */
    uint16_t end_pc;   /* Bytecode offset right after @end (for function blocks) */
    uint8_t  is_func;  /* 1 if closed by @end (subroutine), 0 if plain label */
    uint8_t  argc;     /* Number of formal parameters declared on @name(a, b) */
} ucat_label_info_t;

typedef struct ucat_array_info {
    char     name[UCAT_MAX_NAME_LEN];
    uint16_t base;       /* Offset in vm->ary_pool */
    uint16_t dim_x;
    uint16_t dim_y;
    uint16_t size;       /* dim_x * dim_y */
    uint16_t init_off;   /* Offset in prog->init_data for #DATA tables */
    uint16_t init_count; /* Number of packed ROM floats in init_data */
} ucat_array_info_t;

typedef struct ucat_program {
    uint8_t           code[UCAT_MAX_CODE_SIZE];
    uint16_t          code_len;
    char              strings[UCAT_MAX_STRINGS_SIZE];
    uint16_t          strings_len;
    ucat_label_info_t labels[UCAT_MAX_LABELS];
    uint8_t           label_count;
    ucat_array_info_t arrays[UCAT_MAX_ARRAYS];
    uint8_t           array_count;
    uint16_t          array_pool_used;
    ucat_num_t        init_data[UCAT_MAX_INIT_DATA];
    uint16_t          init_data_used;
    uint16_t          isr_pc[2]; /* #IUCAT0 and #IUCAT1 entry PCs, or UCAT_INVALID_PC */
    uint8_t           valid;     /* 1 only if full syntax & semantic pass succeeded */
} ucat_program_t;

typedef struct ucat_hal {
    void     (*print_str)(void *ctx, const char *str);
    void     (*print_num)(void *ctx, ucat_num_t val);
    void     (*flush_display)(void *ctx, const uint8_t *fb, uint16_t w, uint16_t h);
    void     (*clear_display)(void *ctx);
    uint32_t (*millis)(void *ctx);
    void     (*delay_ms)(void *ctx, uint32_t ms);
    uint8_t  (*key_pressed)(void *ctx, ucat_key_t key);
    int      (*syscall)(void *ctx, uint8_t sys_id, const char *cmd_name, ucat_num_t regs[4]);
} ucat_hal_t;

typedef struct ucat_timer {
    uint32_t fire_ms;
    uint32_t period_ms;
    uint16_t target_pc;
    uint8_t  active;
    uint8_t  is_call;
    uint8_t  repeat;
} ucat_timer_t;

typedef struct ucat_try_frame {
    uint16_t catch_pc;
    uint16_t sp;
    uint16_t csp;
} ucat_try_frame_t;

typedef struct ucat_vm {
    ucat_program_t   *prog;
    const ucat_hal_t *hal;
    void             *user_ctx;

    ucat_num_t        regs[4]; /* Backed up N, X, Y, Z; kept in CPU registers in ucat_vm_run */
    ucat_num_t        stack[UCAT_STACK_SIZE];
    uint16_t          call_stack[UCAT_CALL_STACK_SIZE];
    uint8_t           irq_stack[UCAT_CALL_STACK_SIZE];

    uint16_t          pc;
    uint16_t          sp;
    uint16_t          csp;

    int16_t           last_x;
    int16_t           last_y;
    int16_t           text_x;
    int16_t           text_y;
    int16_t           mouse_x;
    int16_t           mouse_y;
    uint8_t           last_key;
    uint8_t           screen_target;
    uint8_t           draw_r;
    uint8_t           draw_g;
    uint8_t           draw_b;
    uint8_t           ppu_pack;
    uint8_t           fixed_mode;
    uint8_t           mml_active;
    ucat_num_t        fog_dist;
    uint8_t           fog_rgb[3];
    uint32_t          rng_state;
    uint32_t          start_ms;
    uint8_t           fb[UCAT_FB_BYTES];
    ucat_num_t        ary_pool[UCAT_MAX_ARRAY_POOL];
    ucat_num_t        locals[UCAT_MAX_LOCAL_SLOTS];
#if UCAT_ENABLE_COLOR
    uint8_t           cfb[UCAT_CFB_BYTES];
    uint8_t           color_mode;
    uint8_t           draw_color;
    uint8_t           cam_zb_ary;
    ucat_num_t        cam_px;
    ucat_num_t        cam_py;
    ucat_num_t        cam_pa;
    float             cam_dx;
    float             cam_dy;
#endif

    ucat_timer_t      timers[UCAT_MAX_TIMERS];
    uint8_t           active_timers;
    uint32_t          cleared_bits[(UCAT_MAX_LABELS + 31U) / 32U];

    /* UCAT v7 VM state: return register, dynamic strings, format/try/timer/CLI/files */
    ucat_num_t        ret_val;
    uint32_t          prev_flush_ms;
    ucat_num_t        frame_dt_ms;
    char              str_vars[UCAT_MAX_STR_VARS][UCAT_STR_VAR_LEN];
    char              fmt_buf[UCAT_STR_VAR_LEN];
    char              input_queue[4][UCAT_STR_VAR_LEN];
    uint8_t           input_q_count;
    ucat_try_frame_t  try_stack[UCAT_TRY_STACK_SIZE];
    uint8_t           try_depth;
    int               cli_argc;
    const char * const *cli_argv;
    void             *file_handles[UCAT_MAX_FILES];
    char              vfile_names[UCAT_MAX_FILES][32];
    uint8_t           vfile_data[UCAT_MAX_FILES][256];
    uint16_t          vfile_len[UCAT_MAX_FILES];

    volatile uint8_t  irq_req[2];
    uint8_t           irq_active;
    uint8_t           halted;
    ucat_err_t        last_err;
} ucat_vm_t;

/* --------------------------------------------------------------------------
 * Public API
 * -------------------------------------------------------------------------- */

/**
 * Compile UCAT source code into bytecode after a full syntax validation pass.
 * Sets out_prog->valid = 1 on success, or 0 and populates out_diag on error.
 */
ucat_err_t ucat_compile(const char *source, ucat_program_t *out_prog, ucat_diag_t *out_diag);

/**
 * Initialize a VM instance for a compiled program and optional HAL callbacks.
 */
void ucat_vm_init(ucat_vm_t *vm, ucat_program_t *prog, const ucat_hal_t *hal, void *user_ctx);

/**
 * Execute bytecode in the VM switch loop.
 * @param max_steps Maximum instructions to execute (0 = run until HALT or error).
 */
ucat_err_t ucat_vm_run(ucat_vm_t *vm, uint32_t max_steps);

/**
 * Trigger hardware interrupt vector 0 (#IUCAT0) or 1 (#IUCAT1). Safe from ISR.
 */
void ucat_vm_trigger_irq(ucat_vm_t *vm, uint8_t irq_num);

/**
 * Configure host CLI arguments (#argc / #argv) for server/CLI UCAT apps.
 */
void ucat_vm_set_args(ucat_vm_t *vm, int argc, const char * const *argv);

/**
 * Queue a simulated or GUI text line for UCAT INPUT() calls.
 */
void ucat_vm_push_input(ucat_vm_t *vm, const char *line);

/**
 * Return human-readable description for an error code.
 */
const char *ucat_err_str(ucat_err_t err);

#ifdef __cplusplus
}
#endif

#endif /* UCAT_H */
