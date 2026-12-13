#include "ucat.h"
#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct mock_hal_ctx {
    uint32_t now_ms;
    uint8_t  keys[256];
    char     out[512];
    size_t   out_len;
    uint32_t flushes;
    uint32_t clears;
    uint32_t syscalls;
    uint8_t  last_sys_id;
    char     last_sys_cmd[32];
} mock_hal_ctx_t;

static void mock_print_str(void *ctx, const char *s) {
    mock_hal_ctx_t *m = (mock_hal_ctx_t *)ctx;
    int n = snprintf(m->out + m->out_len, sizeof(m->out) - m->out_len, "%s\n", s);
    if (n > 0) m->out_len += (size_t)n;
}

static void mock_print_num(void *ctx, ucat_num_t v) {
    mock_hal_ctx_t *m = (mock_hal_ctx_t *)ctx;
    int32_t iv = (int32_t)v;
    int n;
    if ((ucat_num_t)iv == v) {
        n = snprintf(m->out + m->out_len, sizeof(m->out) - m->out_len, "%ld\n", (long)iv);
    } else {
        n = snprintf(m->out + m->out_len, sizeof(m->out) - m->out_len, "%.3f\n", (double)v);
    }
    if (n > 0) m->out_len += (size_t)n;
}

static void mock_flush_display(void *ctx, const uint8_t *fb, uint16_t w, uint16_t h) {
    (void)fb;
    (void)w;
    (void)h;
    ((mock_hal_ctx_t *)ctx)->flushes++;
}

static void mock_clear_display(void *ctx) {
    ((mock_hal_ctx_t *)ctx)->clears++;
}

static uint32_t mock_millis(void *ctx) {
    return ((mock_hal_ctx_t *)ctx)->now_ms;
}

static void mock_delay_ms(void *ctx, uint32_t ms) {
    ((mock_hal_ctx_t *)ctx)->now_ms += ms;
}

static uint8_t mock_key_pressed(void *ctx, ucat_key_t key) {
    return ((mock_hal_ctx_t *)ctx)->keys[(uint8_t)key];
}

static int mock_syscall(void *ctx, uint8_t sys_id, const char *cmd_name, ucat_num_t regs[4]) {
    mock_hal_ctx_t *m = (mock_hal_ctx_t *)ctx;
    m->syscalls++;
    m->last_sys_id = sys_id;
    snprintf(m->last_sys_cmd, sizeof(m->last_sys_cmd), "%s", cmd_name);
    if (sys_id == UCAT_SYS_GPIO) {
        regs[UCAT_REG_N] = 1.0f;
    }
    return 0;
}

static const ucat_hal_t g_mock_hal = {
    mock_print_str,
    mock_print_num,
    mock_flush_display,
    mock_clear_display,
    mock_millis,
    mock_delay_ms,
    mock_key_pressed,
    mock_syscall
};

static int fb_get_pixel(const uint8_t *fb, uint16_t x, uint16_t y) {
    uint32_t idx = (uint32_t)y * UCAT_DISP_W + x;
    return (fb[idx >> 3] >> (idx & 7U)) & 1U;
}

int main(void) {
    ucat_program_t prog;
    ucat_vm_t vm;
    ucat_diag_t diag;
    mock_hal_ctx_t ctx;

    /* 1. Full language integration test */
    const char *src =
        "_UCAT Integration Test_\n"
        "#ARY(grid) X=V(4) Y=V(4)\n"
        "X = (V(2) W V(3)) M V(4)\n"
        "Y = R(V(16))\n"
        "Z = V(10) R V(2)\n"
        "N = Si(V(0)) W Co(V(0))\n"
        "grid[Y] = X\n"
        "DSP(X=10 Y=10)\n"
        "UH(X=14 Y=10)\n"
        "UV(X=14 Y=13)\n"
        "U\n"
        "O(#wlan)\n"
        "O(#gpio)\n"
        "O(#mus)\n"
        "#screen E(Hello UCAT!)\n"
        "#screen E(X)\n"
        "#screen E(grid[Y])\n"
        "J(sub_fn)\n"
        "CR(J_sub_fn)\n"
        "UWC(50) E J(timer_cb)\n"
        "(( IUC(Right) E( X = X W V(1) ) UCW(25) ))\n"
        "@sub_fn\n"
        "    Z = Z W V(100)\n"
        "@end\n"
        "@timer_cb\n"
        "    N = N W V(10)\n"
        "@end\n"
        "#IUCAT0\n"
        "    Y = Y W V(1)\n"
        "@end\n";

    if (ucat_compile(src, &prog, &diag) != UCAT_OK) {
        printf("Compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 1;
    }

    memset(&ctx, 0, sizeof(ctx));
    ctx.keys[UCAT_KEY_RIGHT] = 1U;
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    ucat_vm_trigger_irq(&vm, 0U);
    ucat_vm_run(&vm, 400U);

    if (fb_get_pixel(vm.fb, 12, 10) != 1 || fb_get_pixel(vm.fb, 14, 12) != 1) {
        return 2;
    }

    /* 2. Syntax validation failure tests (must refuse to compile) */
    const char *bad_missing_label = "J(nowhere)\n";
    if (ucat_compile(bad_missing_label, &prog, &diag) != UCAT_ERR_UNDEFINED_LABEL || prog.valid) {
        return 3;
    }
    const char *bad_unclosed_paren = "X = (V(1) W V(2)\n";
    if (ucat_compile(bad_unclosed_paren, &prog, &diag) == UCAT_OK || prog.valid) {
        return 4;
    }
    const char *bad_unclosed_loop = "(( X = V(1)\n";
    if (ucat_compile(bad_unclosed_loop, &prog, &diag) != UCAT_ERR_UNCLOSED_LOOP || prog.valid) {
        return 5;
    }
    const char *bad_unclosed_comment = "_oops";
    if (ucat_compile(bad_unclosed_comment, &prog, &diag) != UCAT_ERR_UNCLOSED_COMMENT || prog.valid) {
        return 6;
    }

    /* 3. UCAT v2 integration & validation tests */
    const char *v2_src =
        "#ARY(v2mem) X=V(4) Y=V(1)\n"
        "#De(px, v2mem[0])\n"
        "#De(py, v2mem[1])\n"
        "px = V(17) Mo V(5)\n"
        "py = Ab(-V(3)) W Fl(V(2.9)) W Sq(V(16))\n"
        "(px E V(2) An py Ne V(0)) If( Z = V(42) )\n"
        "(px St V(0) Or Z E V(42)) If J(v2_pass)\n"
        "Z = V(0)\n"
        "@v2_pass\n"
        "#screen E(px)\n"
        "#screen E(Z)\n"
        "X = V(10) Mo V(4)\n";
    if (ucat_compile(v2_src, &prog, &diag) != UCAT_OK) {
        printf("v2 compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 7;
    }
    memset(&ctx, 0, sizeof(ctx));
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    if (ucat_vm_run(&vm, 500U) != UCAT_OK) {
        return 8;
    }
    if (fabsf((float)vm.ary_pool[0] - 2.0f) > 1e-4f ||
        fabsf((float)vm.ary_pool[1] - 9.0f) > 1e-4f ||
        fabsf((float)vm.regs[UCAT_REG_Z] - 42.0f) > 1e-4f ||
        fabsf((float)vm.regs[UCAT_REG_X] - 2.0f) > 1e-4f) {
        return 9;
    }
    if (strcmp(ctx.out, "2\n42\n") != 0) {
        return 10;
    }

    const char *bad_de_kw = "#De(Mo, V(1))\n";
    if (ucat_compile(bad_de_kw, &prog, &diag) != UCAT_ERR_SYNTAX || prog.valid) {
        return 11;
    }
    const char *bad_de_cyc = "#De(loopa, loopb)\n#De(loopb, loopa)\nX = loopa\n";
    if (ucat_compile(bad_de_cyc, &prog, &diag) != UCAT_ERR_CAPACITY || prog.valid) {
        return 12;
    }

#if UCAT_ENABLE_COLOR
    /* 4. UCAT v3 Color PPU smoke check */
    const char *v3_src =
        "#ARY(map) X=V(8) Y=V(8)\n"
        "#ARY(zb)  X=V(160) Y=V(1)\n"
        "map[0, 0] = V(1)\n"
        "map[4, 2] = V(9.5)\n"
        "Cf(V(200))\n"
        "Cl(V(4))\n"
        "DSP(X=V(10) Y=V(10))\n"
        "Bg(V(0), V(0), V(0))\n"
        "Rc(map, zb, V(2.5), V(2.5), V(0), V(4))\n"
        "Sp(V(5), V(5.5), V(2.5), -V(1))\n"
        "Bl(V(10), V(0), V(100), V(0))\n"
        "Bl(-V(1), V(40), V(105), V(100))\n"
        "U\n";
    if (ucat_compile(v3_src, &prog, &diag) != UCAT_OK) {
        return 13;
    }
    memset(&ctx, 0, sizeof(ctx));
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    if (ucat_vm_run(&vm, 500U) != UCAT_OK || !vm.color_mode || ctx.flushes != 1U) {
        return 14;
    }
#endif

    /* 5. UCAT v4 Screen routing, #w bitmap text, geometry, colors, sound & extended keyboard */
    const char *v4_src =
        "#screenti83 E(TI LINE)\n"
        "#screenpc E(PC LINE)\n"
        "#cls\n"
        "#color(cyan)\n"
        "#rgb(255, 120, 40)\n"
        "#rect(4, 4, 20, 12)\n"
        "#box(2, 2, 24, 16)\n"
        "#line(0, 0, 40, 20)\n"
        "#circle(60, 25, 8)\n"
        "#disc(80, 25, 6)\n"
        "#w(\"UCAT V4\")\n"
        "#w(10, 40, V(77))\n"
        "#sfx(1)\n"
        "#beep(440, 20)\n"
        "#tone(880, 20, 2)\n"
        "#mus(6)\n"
        "N = #rand(10)\n"
        "X = #time\n"
        "Y = #mousex W #mousey\n"
        "IUC(Shift) If( Z = V(9) )\n"
        "IUC(Any)   If( Z = Z W V(1) )\n"
        "Z = Z W #lastkey\n"
        "U\n"
        "#halt\n";
    if (ucat_compile(v4_src, &prog, &diag) != UCAT_OK) {
        printf("v4 compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 15;
    }
    memset(&ctx, 0, sizeof(ctx));
    ctx.keys[UCAT_KEY_SHIFT] = 1U;
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    vm.mouse_x = 12;
    vm.mouse_y = 18;
    if (ucat_vm_run(&vm, 2000U) != UCAT_OK) {
        return 16;
    }
    if (strcmp(ctx.out, "TI LINE\nPC LINE\n") != 0 ||
        fabsf((float)vm.regs[UCAT_REG_Y] - 30.0f) > 1e-4f ||
        fabsf((float)vm.regs[UCAT_REG_Z] - (10.0f + (float)UCAT_KEY_SHIFT)) > 1e-4f ||
        ctx.flushes != 1U || ctx.syscalls < 4U) {
        printf("v4 runtime mismatch: out=%s Y=%g Z=%g sys=%u\n",
               ctx.out, (double)vm.regs[UCAT_REG_Y], (double)vm.regs[UCAT_REG_Z], (unsigned)ctx.syscalls);
        return 17;
    }

    /* Test 6: v5 Spooky pack / atmospheric fog & flashlight / jump scare overlay */
    const char *v5_src =
        "#pack(1)\n"
        "#fog(-5.5, 8, 6, 12)\n"
        "#scare(-1, 0, 0, 45)\n"
        "X = V(7)\n"
        "U\n"
        "#halt\n";
    if (ucat_compile(v5_src, &prog, &diag) != UCAT_OK) {
        printf("v5 compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 18;
    }
    memset(&ctx, 0, sizeof(ctx));
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    if (ucat_vm_run(&vm, 2000U) != UCAT_OK) {
        return 19;
    }
    if (vm.ppu_pack != 1U || fabsf((float)vm.fog_dist + 5.5f) > 1e-4f ||
        vm.fog_rgb[0] != 8U || vm.fog_rgb[1] != 6U || vm.fog_rgb[2] != 12U ||
        fabsf((float)vm.regs[UCAT_REG_X] - 7.0f) > 1e-4f || ctx.flushes != 1U) {
        printf("v5 runtime mismatch: pack=%u fog=%g\n",
               (unsigned)vm.ppu_pack, (double)vm.fog_dist);
        return 20;
    }

    /* Test 7: v6 Fixed-point, Parameterized Recursion, #DATA ROM, 2D Tile/Sprite, MML & #net/#ser */
    const char *v6_src =
        "#fixed(on)\n"
        "#DATA(lvl) X=V(4) Y=V(2) { 1, 2, 3, 4, 0, 5, 0, 1 }\n"
        "#DATA(tx) { 42, -7, 99, 12 }\n"
        "#ARY(rx) X=V(4) Y=V(1)\n"
        "X = #qmul(V(1.5), V(2.0)) W #qdiv(V(9), V(2))\n"
        "Y = I(V(3.9)) W #imul(V(4), V(5)) W #idiv(V(17), V(3))\n"
        "Z = V(0)\n"
        "J(accum(V(4), V(10)))\n"
        "#tilemap(lvl, lvl, V(0), V(0), V(8), V(0))\n"
        "#sprite2d(lvl, V(0), V(16), V(16), V(8), V(17))\n"
        "#mml(\"t140 o4 l8 c e g\")\n"
        "#net(1, tx, V(4), V(7777))\n"
        "#net(2, rx, V(4), V(7777))\n"
        "U\n"
        "#halt\n"
        "@accum(cnt, step)\n"
        "    (cnt Bt V(0)) If(\n"
        "        Z = Z W step\n"
        "        J(accum(cnt A V(1), step))\n"
        "    )\n"
        "@end\n";
    if (ucat_compile(v6_src, &prog, &diag) != UCAT_OK) {
        printf("v6 compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 21;
    }
    memset(&ctx, 0, sizeof(ctx));
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    if (ucat_vm_run(&vm, 4000U) != UCAT_OK) {
        printf("v6 runtime err=%d\n", (int)vm.last_err);
        return 22;
    }
    if (!vm.fixed_mode || !vm.mml_active ||
        fabsf((float)vm.regs[UCAT_REG_X] - 7.5f) > 1e-3f ||
        fabsf((float)vm.regs[UCAT_REG_Y] - 28.0f) > 1e-3f ||
        fabsf((float)vm.regs[UCAT_REG_Z] - 40.0f) > 1e-3f ||
        fabsf((float)vm.regs[UCAT_REG_N] - 4.0f) > 1e-3f ||
        fabsf((float)vm.ary_pool[prog.arrays[0].base + 5] - 5.0f) > 1e-3f ||
        fabsf((float)vm.ary_pool[prog.arrays[2].base + 1] + 7.0f) > 1e-3f ||
        ctx.flushes != 1U) {
        printf("v6 mismatch: X=%g Y=%g Z=%g N=%g fixed=%u mml=%u\n",
               (double)vm.regs[UCAT_REG_X], (double)vm.regs[UCAT_REG_Y],
               (double)vm.regs[UCAT_REG_Z], (double)vm.regs[UCAT_REG_N],
               (unsigned)vm.fixed_mode, (unsigned)vm.mml_active);
        return 23;
    }

    /* 8. UCAT v7 comprehensive test: control flow, 12 locals, bitwise/math, #STR/FMT/INPUT, structs/enums, #if, pack, JSON, AppVar, TRY/CATCH, timers */
    const char *v7_src =
        "#define C7_ON\n"
        "#if C7_OFF\n  N = V(999)\n#elif C7_ON\n"
        "  #ENUM(ST8) { S_IDLE, S_RUN = 10, S_DONE }\n"
        "#else\n  #ENUM(ST8) { S_IDLE = 99 }\n#endif\n"
        "#STRUCT(Hero8) { x, y, hp }\n"
        "#ARY(hlist) X=V(3) as Hero8\n"
        "#ARY(nums)  X=V(5) Y=V(1)\n"
        "#ARY(dst)   X=V(3) Y=V(1)\n"
        "#ARY(pkt)   X=V(4) Y=V(1)\n"
        "#STR(s0) = \"HI\"\n#STR(nm)\n#STR(resp)\n"
        "#STR(jtxt) = \"{\\\"score\\\":777,\\\"tag\\\":\\\"PRO\\\"}\"\n"
        "#STR(jout)\n#STR(out2)\n#STR(av)\n#STR(sreq) = \"GET /v7 HTTP/1.1\"\n"
        "@mix8(a, b, c, d, e, f, g, h)\n"
        "  #loc(i = V(9), j = V(10), sm)\n"
        "  sm = a W b W c W d W e W f W g W h W i W j\n"
        "  Ret(sm M V(2))\n"
        "@end\n"
        "@uwc8\n  Z = Z W V(1000)\n@end\n"
        "@tck8\n  Z = Z W V(500)\n  #stoptimer(tck8)\n@end\n"
        "N = J(mix8(V(1), V(2), V(3), V(4), V(5), V(6), V(7), V(8)))\n"
        "hlist[1].x = V(7) hlist[1].hp = ST8.S_RUN\n"
        "FILL(nums, V(8)) nums[0] = V(5) nums[1] = V(2) SORT(nums) COPY(dst, nums, V(3))\n"
        "X = FIND(dst, V(5)) W (LENGTH(nums) M V(10))\n"
        "Z = (V(6) AND V(3)) W (V(5) XOR V(3)) W (V(1) SHL V(2)) W NOT(V(0))\n"
        "Z = Z W (V(4) OR V(1)) W BNT(V(0))\n"
        "Z = Z W RND(Pw(-V(2), V(3)))\n"
        "Z = Z W CEL(V(2.1)) W SGN(-V(5)) W MIN(V(9), V(4)) W CLP(V(15), V(0), V(10)) W LRP(V(0), V(10), V(0.5))\n"
        "For(Y, V(0), V(5))(\n  (Y E V(2)) If( Cnt )\n  (Y E V(4)) If( Brk )\n  Z = Z W V(1)\n)\n"
        "Y = V(0) RUL(Y E V(3))( Y = Y W V(1) )\n"
        "Swt(S_DONE)( Cas(S_RUN)( X = V(10) ) Cas(V(11))( X = V(200) ) Def( X = V(99) ) )\n"
        "If(S_IDLE E V(99))( Z = Z W V(1) ) Elf(S_RUN E V(10))( Z = Z W V(100) ) Els( Z = Z W V(0) )\n"
        "TRY( X = X W (V(10) R V(0)) ) CATCH(Y)( Z = Z W Y )\n"
        "TRY( #throw(7) ) CATCH(Y)( Z = Z W Y )\n"
        "INPUT(nm, \"WHO?\") STRCAT(s0, \"7\") FMT(resp, \"{s0}-{nm} X={X}\")\n"
        "#screen E(\"LOG {nm} {X}\")\n"
        "#pack16(pkt, V(0), V(1234)) Z = Z W #unpack16(pkt, V(0))\n"
        "X = #json(jtxt, \"score\", jout)\n"
        "#json(jtxt, \"tag\", jout)\n"
        "#fopen(0, \"appvar:c7\", \"w\") #fwrite(0, nm, V(3)) #fclose(0)\n"
        "#fopen(0, \"appvar:c7\", \"r\") #fread(0, out2, V(3)) #fclose(0)\n"
        "Y = #fexists(\"appvar:c7\")\n"
        "#fdelete(\"appvar:c7\")\n"
        "Y = Y A #fexists(\"appvar:c7\")\n"
        "#http(2, sreq, s0)\n"
        "#argv(1, av) Y = Y W #argc\n"
        "UWC(10) E J(uwc8) #every(10, tck8) U UCW(30)\n"
        "Y = Y W (#dt M V(0)) W (#clock(0) M V(0))\n"
        "#halt\n";

    if (ucat_compile(v7_src, &prog, &diag) != UCAT_OK) {
        printf("v7 compile failed: %s at %u:%u\n", diag.message, diag.line, diag.col);
        return 24;
    }
    memset(&ctx, 0, sizeof(ctx));
    ucat_vm_init(&vm, &prog, &g_mock_hal, &ctx);
    const char *c_args[] = { "ucat_c", "c_arg1" };
    ucat_vm_set_args(&vm, 2, c_args);
    ucat_vm_push_input(&vm, "ADA");
    if (ucat_vm_run(&vm, 8000U) != UCAT_OK) {
        printf("v7 runtime err=%d\n", (int)vm.last_err);
        return 25;
    }
    if (vm.sp != 0U ||
        fabsf((float)vm.regs[UCAT_REG_N] - 110.0f) > 1e-3f ||
        fabsf((float)vm.regs[UCAT_REG_X] - 777.0f) > 1e-3f ||
        fabsf((float)vm.regs[UCAT_REG_Y] - 3.0f) > 1e-3f ||
        (float)vm.regs[UCAT_REG_Z] < 2893.5f ||
        strcmp(vm.str_vars[0], "/v7") != 0 ||
        strcmp(vm.str_vars[1], "ADA") != 0 ||
        strcmp(vm.str_vars[2], "HI7-ADA X=200") != 0 ||
        strcmp(vm.str_vars[4], "PRO") != 0 ||
        strcmp(vm.str_vars[5], "ADA") != 0 ||
        strcmp(vm.str_vars[6], "c_arg1") != 0 ||
        strstr(ctx.out, "LOG ADA 200") == NULL ||
        ctx.flushes != 1U) {
        printf("v7 mismatch: sp=%u N=%g X=%g Y=%g Z=%g s0=%s nm=%s resp=%s jout=%s out2=%s av=%s\n",
               (unsigned)vm.sp, (double)vm.regs[UCAT_REG_N], (double)vm.regs[UCAT_REG_X],
               (double)vm.regs[UCAT_REG_Y], (double)vm.regs[UCAT_REG_Z],
               vm.str_vars[0], vm.str_vars[1], vm.str_vars[2],
               vm.str_vars[4], vm.str_vars[5], vm.str_vars[6]);
        return 26;
    }

    const char *bad_v7_cases[] = {
        "#if PC\nX = V(1)\n",
        "TRY( X = V(1) )\n",
        "Brk\n",
        "#screen E(\"bad {foo bar}\")\n",
        "#screen E(\"bad {unclosed\")\n"
    };
    size_t bi;
    for (bi = 0; bi < sizeof(bad_v7_cases) / sizeof(bad_v7_cases[0]); bi++) {
        if (ucat_compile(bad_v7_cases[bi], &prog, &diag) == UCAT_OK) {
            printf("v7 negative case %u compiled unexpectedly\n", (unsigned)bi);
            return 27;
        }
    }

    printf("All compile & structural checks passed!\n");
    return 0;
}
