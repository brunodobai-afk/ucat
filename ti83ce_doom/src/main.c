/**
 * @file main.c
 * @brief TI-83 Premium CE / TI-84 Plus CE 256-Color UCAT DOOM v3 Runtime.
 *
 * Loads the full 256-color Doom PLAYPAL palette into TI-83 CE hardware
 * palette registers, scales 160x120 UCAT v3 color output 2x edge-to-edge
 * (320x240) directly into gfx_vbuffer, and overlays timed #screen status msgs.
 */

#include <graphx.h>
#include <keypadc.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>
#include <sys/timers.h>
#include <time.h>

#include "ucat.h"
#include "doom_assets.h"
#include "doom_precompiled.h"

typedef struct ce_ctx {
    char     last_msg[42];
    uint16_t dup16[256];
    uint32_t last_frame_ms;
    uint8_t  msg_ttl;
    uint8_t  fg_white;
    uint8_t  fg_red;
    uint8_t  fg_gold;
    uint8_t  exit_requested;
    uint8_t  prev_alpha;
} ce_ctx_t;

static ucat_program_t g_prog;
static ucat_vm_t      g_vm;
static ce_ctx_t       g_ce;

static uint8_t ce_find_closest_pal(uint8_t r, uint8_t g, uint8_t b) {
    uint8_t best = 0U;
    uint32_t best_d = 0xFFFFFFFFUL;
    uint16_t i;
    for (i = 0U; i < 255U; i++) {
        int32_t dr = (int32_t)r - (int32_t)g_doom_playpal_rgb[i * 3U + 0U];
        int32_t dg = (int32_t)g - (int32_t)g_doom_playpal_rgb[i * 3U + 1U];
        int32_t db = (int32_t)b - (int32_t)g_doom_playpal_rgb[i * 3U + 2U];
        uint32_t d = (uint32_t)(dr * dr + dg * dg + db * db);
        if (d < best_d) {
            best_d = d;
            best = (uint8_t)i;
        }
    }
    return best;
}

static void ce_push_log(ce_ctx_t *c, const char *str) {
    if (!str || !str[0]) return;
    strncpy(c->last_msg, str, sizeof(c->last_msg) - 1U);
    c->last_msg[sizeof(c->last_msg) - 1U] = '\0';
    c->msg_ttl = 75U;
}

static void ce_print_str(void *ctx, const char *str) {
    ce_push_log((ce_ctx_t *)ctx, str);
}

static char *ce_fmt_int(char *p, int32_t v) {
    char tmp[12];
    uint8_t n = 0U;
    uint32_t uv;
    if (v < 0) {
        *p++ = '-';
        uv = (uint32_t)(-v);
    } else {
        uv = (uint32_t)v;
    }
    do {
        tmp[n++] = (char)('0' + (uv % 10UL));
        uv /= 10UL;
    } while (uv > 0UL);
    while (n > 0U) {
        *p++ = tmp[--n];
    }
    *p = '\0';
    return p;
}

static void ce_print_num(void *ctx, ucat_num_t val) {
    char buf[24];
    (void)ce_fmt_int(buf, (int32_t)val);
    ce_push_log((ce_ctx_t *)ctx, buf);
}

static uint32_t ce_millis(void *ctx) {
    (void)ctx;
    uint32_t t = (uint32_t)clock();
    return (uint32_t)(((t >> 15) * 1000UL) + (((t & 32767UL) * 1000UL) >> 15));
}

static void ce_poll_sys_keys(ce_ctx_t *c) {
    kb_Scan();

    if (kb_Data[1] & kb_Mode) {
        c->exit_requested = 1;
        g_vm.halted = 1;
        return;
    }

    uint8_t alpha_now = (kb_Data[2] & kb_Alpha) ? 1U : 0U;
    if (alpha_now && !c->prev_alpha) {
        ucat_vm_trigger_irq(&g_vm, 0U);
    }
    c->prev_alpha = alpha_now;
}

static void ce_flush_display(void *ctx, const uint8_t *fb, uint16_t w, uint16_t h) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
    ce_poll_sys_keys(c);
    if (c->exit_requested) return;

    if (w == UCAT_DISP_CW && h == UCAT_DISP_CH) {
        /* Edge-to-edge 2x pixel doubling (160x120 -> 320x240) into VRAM buffer */
        const uint8_t *src = fb;
        uint16_t y;
        for (y = 0U; y < UCAT_DISP_CH; y++) {
            uint8_t *row0 = gfx_vbuffer[(uint16_t)(y << 1)];
            uint8_t *row1 = gfx_vbuffer[(uint16_t)(y << 1) + 1U];
            uint16_t *d0 = (uint16_t *)row0;
            uint16_t x;
            for (x = 0U; x < UCAT_DISP_CW; x++) {
                d0[x] = c->dup16[*src++];
            }
            memcpy(row1, row0, 320U);
        }
        /* Classic Doom floating top-left pickup / frag / alert text */
        if (c->msg_ttl > 0U && c->last_msg[0]) {
            c->msg_ttl--;
            gfx_SetTextBGColor(0U);
            gfx_SetTextTransparentColor(0U);
            gfx_SetTextFGColor(c->fg_gold);
            gfx_PrintStringXY(c->last_msg, 4, 4);
        }
    } else {
        /* Legacy 128x64 1-bpp fallback */
        gfx_FillScreen(0);
        uint16_t y;
        for (y = 0U; y < h; y++) {
            uint16_t row_off = (uint16_t)(y * (w >> 3));
            uint8_t *dst0 = &gfx_vbuffer[34U + (y << 1)][32U];
            uint8_t *dst1 = &gfx_vbuffer[35U + (y << 1)][32U];
            uint8_t bx;
            for (bx = 0U; bx < (uint8_t)(w >> 3); bx++) {
                uint8_t bits = fb[row_off + bx];
                uint8_t b;
                for (b = 0U; b < 8U; b++) {
                    if ((bits >> b) & 1U) {
                        dst0[0] = c->fg_white;
                        dst0[1] = c->fg_white;
                        dst1[0] = c->fg_white;
                        dst1[1] = c->fg_white;
                    }
                    dst0 += 2;
                    dst1 += 2;
                }
            }
        }
    }

    c->last_frame_ms = ce_millis(ctx);
    gfx_SwapDraw();
}

static void ce_clear_display(void *ctx) {
    (void)ctx;
}

static void ce_delay_ms(void *ctx, uint32_t ms) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
    if (c->exit_requested) return;

    uint32_t elapsed = ce_millis(ctx) - c->last_frame_ms;
    if (ms > elapsed) {
        uint32_t rem = ms - elapsed;
        if (rem > 25UL) rem = 25UL;
        msleep((uint16_t)rem);
        ce_poll_sys_keys(c);
    }
}

static uint8_t ce_key_pressed(void *ctx, ucat_key_t key) {
    (void)ctx;
    /* Keypad is scanned once per frame by ce_poll_sys_keys() to avoid 16x matrix stall */
    switch ((uint8_t)key) {
        case UCAT_KEY_UP:     return (kb_Data[7] & kb_Up)    ? 1U : 0U;
        case UCAT_KEY_DOWN:   return (kb_Data[7] & kb_Down)  ? 1U : 0U;
        case UCAT_KEY_LEFT:   return (kb_Data[7] & kb_Left)  ? 1U : 0U;
        case UCAT_KEY_RIGHT:  return (kb_Data[7] & kb_Right) ? 1U : 0U;
        case UCAT_KEY_ENTER:  return (kb_Data[6] & kb_Enter) ? 1U : 0U;
        case UCAT_KEY_SPACE:  return ((kb_Data[1] & kb_Graph) || (kb_Data[6] & kb_Enter)) ? 1U : 0U;
        case UCAT_KEY_2ND:    return (kb_Data[1] & kb_2nd)   ? 1U : 0U;
        case UCAT_KEY_CLEAR:  return (kb_Data[6] & kb_Clear) ? 1U : 0U;
        case UCAT_KEY_ALPHA:  return (kb_Data[2] & kb_Alpha) ? 1U : 0U;
        case UCAT_KEY_MODE:   return (kb_Data[1] & kb_Mode)  ? 1U : 0U;
        case UCAT_KEY_DEL:    return (kb_Data[1] & kb_Del)   ? 1U : 0U;
        case (uint8_t)'A':    return (kb_Data[3] & kb_4)     ? 1U : 0U;
        case (uint8_t)'D':    return (kb_Data[5] & kb_6)     ? 1U : 0U;
        case (uint8_t)'1':    return (kb_Data[3] & kb_1)     ? 1U : 0U;
        case (uint8_t)'2':    return (kb_Data[4] & kb_2)     ? 1U : 0U;
        case (uint8_t)'3':    return (kb_Data[5] & kb_3)     ? 1U : 0U;
        case (uint8_t)'4':    return (kb_Data[4] & kb_5)     ? 1U : 0U;
        default:              return 0U;
    }
}

static int ce_syscall(void *ctx, uint8_t sys_id, const char *cmd_name, ucat_num_t regs[4]) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
    (void)cmd_name;
    if (sys_id == UCAT_SYS_MUS && regs) {
        int trk = (int)regs[UCAT_REG_N];
        if (trk == 2) ce_push_log(c, "OST [O(#mus)]: D_INTER VICTORY");
        else if (trk == 3) ce_push_log(c, "OST [O(#mus)]: D_VICTOR FINALE");
    }
    return 0;
}

static const ucat_hal_t g_ce_hal = {
    ce_print_str,
    ce_print_num,
    ce_flush_display,
    ce_clear_display,
    ce_millis,
    ce_delay_ms,
    ce_key_pressed,
    ce_syscall
};

int main(void) {
    gfx_Begin();
    gfx_SetDrawBuffer();

    memset(&g_ce, 0, sizeof(g_ce));

    /* Load full 256-color Freedoom PLAYPAL into TI-83 CE hardware LCD palette */
    uint16_t i;
    for (i = 0U; i < 256U; i++) {
        uint8_t r = g_doom_playpal_rgb[i * 3U + 0U];
        uint8_t g = g_doom_playpal_rgb[i * 3U + 1U];
        uint8_t b = g_doom_playpal_rgb[i * 3U + 2U];
        gfx_palette[i] = gfx_RGBTo1555(r, g, b);
        g_ce.dup16[i]  = (uint16_t)i | ((uint16_t)i << 8);
    }

    g_ce.fg_white = ce_find_closest_pal(255U, 255U, 255U);
    g_ce.fg_red   = ce_find_closest_pal(235U, 40U, 40U);
    g_ce.fg_gold  = ce_find_closest_pal(255U, 220U, 64U);

    doom_load_precompiled(&g_prog);
    ucat_vm_init(&g_vm, &g_prog, &g_ce_hal, &g_ce);
    ce_poll_sys_keys(&g_ce);
    ucat_err_t run_err = ucat_vm_run(&g_vm, 0U);
    if (run_err != UCAT_OK && !g_ce.exit_requested) {
        char ebuf[40];
        memcpy(ebuf, "VM ERR ", 7U);
        char *ep = ce_fmt_int(ebuf + 7, (int32_t)run_err);
        memcpy(ep, " PC=", 4U);
        (void)ce_fmt_int(ep + 4, (int32_t)g_vm.pc);
        gfx_FillScreen(0);
        gfx_SetTextFGColor(g_ce.fg_red);
        gfx_PrintStringXY(ebuf, 8, 40);
        gfx_PrintStringXY("PRESS CLEAR OR MODE TO EXIT", 8, 56);
        gfx_SwapDraw();
        while (!(kb_Data[6] & kb_Clear) && !(kb_Data[1] & kb_Mode)) {
            kb_Scan();
        }
    }

    gfx_End();
    return 0;
}
