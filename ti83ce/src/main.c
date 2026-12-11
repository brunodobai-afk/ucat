/**
 * @file main.c
 * @brief TI-83 Premium CE / TI-84 Plus CE runtime host for UCAT + built-in Snake.
 *
 * Uses graphx for double-buffered 2x scaled 128x64 rendering, keypadc for
 * D-Pad / 2nd / Enter / Clear input, Alpha for #IUCAT0 pause interrupt,
 * and Mode to exit cleanly back to TI-OS.
 */

#include <graphx.h>
#include <keypadc.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/timers.h>
#include <time.h>

#include "ucat.h"

typedef struct ce_ctx {
    char    last_msg[42];
    uint8_t exit_requested;
    uint8_t prev_alpha;
} ce_ctx_t;

static ucat_program_t g_prog;
static ucat_vm_t      g_vm;
static ucat_diag_t    g_diag;
static ce_ctx_t       g_ce;

static void ce_print_str(void *ctx, const char *str) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
    size_t n = strlen(str);
    if (n >= sizeof(c->last_msg)) {
        n = sizeof(c->last_msg) - 1U;
    }
    memcpy(c->last_msg, str, n);
    c->last_msg[n] = '\0';
}

static void ce_print_num(void *ctx, ucat_num_t val) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
    int32_t iv = (int32_t)val;
    if ((ucat_num_t)iv == val) {
        sprintf(c->last_msg, "VAL: %ld", (long)iv);
    } else {
        sprintf(c->last_msg, "VAL: %d.%02d", (int)iv, (int)((val - (float)iv) * 100.0f));
    }
}

static void ce_flush_display(void *ctx, const uint8_t *fb, uint16_t w, uint16_t h) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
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

    gfx_FillScreen(0);

    /* Top bar */
    gfx_SetTextFGColor(2);
    gfx_PrintStringXY("UCAT TI-83 CE", 8, 8);
    gfx_SetTextFGColor(1);
    gfx_PrintStringXY(c->last_msg, 8, 22);

    /* Scaled 128x64 -> 256x128 LCD viewport centered at (32, 48) */
    gfx_SetColor(3);
    gfx_FillRectangle_NoClip(32, 48, 256, 128);
    gfx_SetColor(1);

    uint16_t y, x;
    for (y = 0; y < h; y++) {
        uint32_t row = (uint32_t)y * w;
        for (x = 0; x < w; x++) {
            uint32_t idx = row + x;
            if ((fb[idx >> 3] >> (idx & 7U)) & 1U) {
                gfx_FillRectangle_NoClip(32 + (uint24_t)x * 2U, 48 + (uint24_t)y * 2U, 2, 2);
            }
        }
    }

    /* Footer controls hint */
    gfx_SetTextFGColor(2);
    gfx_PrintStringXY("ARROWS:MOVE  ENTER/2ND:RETRY", 8, 198);
    gfx_PrintStringXY("ALPHA:PAUSE(IRQ0) CLEAR:RST MODE:QUIT", 8, 214);

    gfx_SwapDraw();
}

static void ce_clear_display(void *ctx) {
    (void)ctx;
}

static uint32_t ce_millis(void *ctx) {
    (void)ctx;
    /* CEdev CLOCKS_PER_SEC is 32768 Hz */
    return (uint32_t)(((uint32_t)clock() * 1000UL) >> 15);
}

static void ce_delay_ms(void *ctx, uint32_t ms) {
    ce_ctx_t *c = (ce_ctx_t *)ctx;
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
    if (ms > 0) {
        msleep((uint16_t)(ms > 65535UL ? 65535U : ms));
    }
}

static uint8_t ce_key_pressed(void *ctx, ucat_key_t key) {
    (void)ctx;
    kb_Scan();
    switch (key) {
        case UCAT_KEY_UP:    return (kb_Data[7] & kb_Up)    ? 1U : 0U;
        case UCAT_KEY_DOWN:  return (kb_Data[7] & kb_Down)  ? 1U : 0U;
        case UCAT_KEY_LEFT:  return (kb_Data[7] & kb_Left)  ? 1U : 0U;
        case UCAT_KEY_RIGHT: return (kb_Data[7] & kb_Right) ? 1U : 0U;
        case UCAT_KEY_ENTER: return (kb_Data[6] & kb_Enter) ? 1U : 0U;
        case UCAT_KEY_2ND:   return (kb_Data[1] & kb_2nd)   ? 1U : 0U;
        case UCAT_KEY_CLEAR: return (kb_Data[6] & kb_Clear) ? 1U : 0U;
        case UCAT_KEY_ALPHA: return (kb_Data[2] & kb_Alpha) ? 1U : 0U;
        case UCAT_KEY_MODE:  return (kb_Data[1] & kb_Mode)  ? 1U : 0U;
        case UCAT_KEY_DEL:   return (kb_Data[1] & kb_Del)   ? 1U : 0U;
        default:             return 0U;
    }
}

static const ucat_hal_t g_ce_hal = {
    ce_print_str,
    ce_print_num,
    ce_flush_display,
    ce_clear_display,
    ce_millis,
    ce_delay_ms,
    ce_key_pressed,
    NULL
};

static const char k_snake_ucat[] =
    "#ARY(sx) X=V(128) Y=V(1)\n"
    "#ARY(sy) X=V(128) Y=V(1)\n"
    "#ARY(st) X=V(16) Y=V(1)\n"
    "st[V(8)] = V(37)\n"
    "#IUCAT0\n"
    "    st[V(11)] = V(1) A st[V(11)]\n"
    "    (st[V(11)] E V(1)) E( #screen E(PAUSED) )\n"
    "    (st[V(11)] E V(0)) E( #screen E(RESUMED) )\n"
    "@end\n"
    "@restart\n"
    "    CRA\n"
    "    st[V(0)] = V(3) st[V(1)] = V(0) st[V(4)] = V(0)\n"
    "    st[V(9)] = V(0) st[V(10)] = V(0) st[V(11)] = V(0)\n"
    "    sx[V(0)] = V(16) sy[V(0)] = V(8)\n"
    "    sx[V(1)] = V(15) sy[V(1)] = V(8)\n"
    "    sx[V(2)] = V(14) sy[V(2)] = V(8)\n"
    "    J(spawn_food)\n"
    "    #screen E(TI-83 CE SNAKE - GO!)\n"
    "((\n"
    "    IUC(Clear) E J(restart)\n"
    "    (st[V(9)] Bt V(0)) E(\n"
    "        (st[V(9)] E V(1)) E(\n"
    "            #screen E(GAME OVER! SCORE:)\n"
    "            X = st[V(4)]\n"
    "            #screen E(X)\n"
    "            st[V(9)] = V(2)\n"
    "        )\n"
    "        IUC(Enter) E J(restart)\n"
    "        IUC(2nd)   E J(restart)\n"
    "        U UCW(60) J(tick_done)\n"
    "    )\n"
    "    (st[V(11)] E V(1)) E( U UCW(60) J(tick_done) )\n"
    "    st[V(10)] = V(0)\n"
    "    IUC(Right) E( (st[V(10)] E V(0)) E( ((st[V(1)] A V(2)) M (st[V(1)] A V(2)) Bt V(0)) E( st[V(1)] = V(0) st[V(10)] = V(1) ) ) )\n"
    "    IUC(Down)  E( (st[V(10)] E V(0)) E( ((st[V(1)] A V(3)) M (st[V(1)] A V(3)) Bt V(0)) E( st[V(1)] = V(1) st[V(10)] = V(1) ) ) )\n"
    "    IUC(Left)  E( (st[V(10)] E V(0)) E( ((st[V(1)] A V(0)) M (st[V(1)] A V(0)) Bt V(0)) E( st[V(1)] = V(2) st[V(10)] = V(1) ) ) )\n"
    "    IUC(Up)    E( (st[V(10)] E V(0)) E( ((st[V(1)] A V(1)) M (st[V(1)] A V(1)) Bt V(0)) E( st[V(1)] = V(3) st[V(10)] = V(1) ) ) )\n"
    "    st[V(5)] = sx[V(0)] st[V(6)] = sy[V(0)]\n"
    "    (st[V(1)] E V(0)) E( st[V(5)] = st[V(5)] W V(1) )\n"
    "    (st[V(1)] E V(1)) E( st[V(6)] = st[V(6)] W V(1) )\n"
    "    (st[V(1)] E V(2)) E( st[V(5)] = st[V(5)] A V(1) )\n"
    "    (st[V(1)] E V(3)) E( st[V(6)] = st[V(6)] A V(1) )\n"
    "    (st[V(5)] St V(1))  E( st[V(9)] = V(1) )\n"
    "    (st[V(5)] Bt V(30)) E( st[V(9)] = V(1) )\n"
    "    (st[V(6)] St V(1))  E( st[V(9)] = V(1) )\n"
    "    (st[V(6)] Bt V(14)) E( st[V(9)] = V(1) )\n"
    "    (st[V(9)] E V(0)) E J(check_self)\n"
    "    (st[V(9)] E V(0)) E(\n"
    "        (st[V(5)] E st[V(2)]) E( (st[V(6)] E st[V(3)]) E J(eat_food) )\n"
    "        J(shift_body)\n"
    "        sx[V(0)] = st[V(5)] sy[V(0)] = st[V(6)]\n"
    "    )\n"
    "    N = st[V(8)] W V(3)\n"
    "    (N Bt V(250)) E( N = N A V(251) )\n"
    "    st[V(8)] = N\n"
    "    J(render_frame)\n"
    "    UCW(95)\n"
    "    @tick_done\n"
    "))\n"
    "@check_self\n"
    "    Z = V(0) X = st[V(0)] A V(1)\n"
    "    @self_loop\n"
    "    (Z St X) E( (sx[Z] E st[V(5)]) E( (sy[Z] E st[V(6)]) E( st[V(9)] = V(1) ) ) Z = Z W V(1) J(self_loop) )\n"
    "@end\n"
    "@eat_food\n"
    "    (st[V(0)] St V(120)) E( st[V(0)] = st[V(0)] W V(1) )\n"
    "    st[V(4)] = st[V(4)] W V(1)\n"
    "    #screen E(SCORE:) X = st[V(4)] #screen E(X)\n"
    "    J(spawn_food)\n"
    "@end\n"
    "@shift_body\n"
    "    Z = st[V(0)] A V(1)\n"
    "    @shift_loop\n"
    "    (Z Bt V(0)) E( X = Z A V(1) sx[Z] = sx[X] sy[Z] = sy[X] Z = Z A V(1) J(shift_loop) )\n"
    "@end\n"
    "@spawn_food\n"
    "    @food_retry\n"
    "    N = st[V(8)] M V(13) W V(7)\n"
    "    @seed_mod1 (N Bt V(250)) E( N = N A V(251) J(seed_mod1) )\n"
    "    st[V(8)] = N X = N\n"
    "    @mod_fx (X Bt V(29)) E( X = X A V(30) J(mod_fx) )\n"
    "    st[V(2)] = X W V(1)\n"
    "    N = st[V(8)] M V(17) W V(11)\n"
    "    @seed_mod2 (N Bt V(250)) E( N = N A V(251) J(seed_mod2) )\n"
    "    st[V(8)] = N Y = N\n"
    "    @mod_fy (Y Bt V(13)) E( Y = Y A V(14) J(mod_fy) )\n"
    "    st[V(3)] = Y W V(1)\n"
    "    Z = V(0)\n"
    "    @food_chk\n"
    "    (Z St st[V(0)]) E( (sx[Z] E st[V(2)]) E( (sy[Z] E st[V(3)]) E( st[V(8)] = st[V(8)] W V(5) J(food_retry) ) ) Z = Z W V(1) J(food_chk) )\n"
    "@end\n"
    "@render_frame\n"
    "    CRA\n"
    "    DSP(X=0 Y=0) UH(X=127 Y=0) UV(X=127 Y=63) UH(X=0 Y=63) UV(X=0 Y=0)\n"
    "    X = st[V(2)] M V(4) Y = st[V(3)] M V(4)\n"
    "    DSP(X=X W V(1) Y=Y) DSP(X=X W V(1) Y=Y W V(2)) DSP(X=X Y=Y W V(1)) UH(X=X W V(2) Y=Y W V(1))\n"
    "    st[V(7)] = V(0)\n"
    "    @draw_loop\n"
    "    (st[V(7)] St st[V(0)]) E(\n"
    "        N = st[V(7)] X = sx[N] M V(4) Y = sy[N] M V(4)\n"
    "        DSP(X=X Y=Y) UH(X=X W V(2) Y=Y)\n"
    "        Y = Y W V(1) DSP(X=X Y=Y) UH(X=X W V(2) Y=Y)\n"
    "        Y = Y W V(1) DSP(X=X Y=Y) UH(X=X W V(2) Y=Y)\n"
    "        st[V(7)] = st[V(7)] W V(1) J(draw_loop)\n"
    "    )\n"
    "    U\n"
    "@end\n";

int main(void) {
    memset(&g_ce, 0, sizeof(g_ce));

    gfx_Begin();
    gfx_SetDrawBuffer();
    gfx_palette[0] = gfx_RGBTo1555(16, 20, 24);
    gfx_palette[1] = gfx_RGBTo1555(150, 230, 120);
    gfx_palette[2] = gfx_RGBTo1555(230, 240, 230);
    gfx_palette[3] = gfx_RGBTo1555(24, 34, 28);
    gfx_SetTextBGColor(0);
    gfx_SetTextTransparentColor(0);

    if (ucat_compile(k_snake_ucat, &g_prog, &g_diag) != UCAT_OK) {
        gfx_FillScreen(0);
        gfx_SetTextFGColor(2);
        gfx_PrintStringXY("UCAT COMPILE ERROR:", 8, 20);
        gfx_PrintStringXY(g_diag.message, 8, 36);
        gfx_SwapDraw();
        while (!(kb_Data[6] & kb_Clear) && !(kb_Data[1] & kb_Mode)) {
            kb_Scan();
        }
        gfx_End();
        return 1;
    }

    ucat_vm_init(&g_vm, &g_prog, &g_ce_hal, &g_ce);
    ucat_vm_run(&g_vm, 0U);

    gfx_End();
    return 0;
}
