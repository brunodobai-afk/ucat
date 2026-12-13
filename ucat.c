/**
 * @file ucat.c
 * @brief Two-pass Tokenizer/Compiler and Switch-Based Virtual Machine for UCAT.
 *
 * Design highlights for ESP32, TI-83 (eZ80/Z80), and lightweight servers:
 *  - Zero dynamic memory allocation (static pools, zero heap fragmentation).
 *  - Strict two-pass validation: Pass 1 checks all syntax, parentheses,
 *    comments, strings, blocks, and declarations before Pass 2 emits bytecode.
 *  - Unaligned-safe bytecode encoding using explicit memcpy loads/stores.
 *  - Global variables N, X, Y, Z cached in local CPU register variables inside
 *    the VM dispatch loop.
 */

#include "ucat.h"

#include <math.h>
#include <string.h>

#ifndef UCAT_NO_STDIO
#include <stdio.h>
#endif

#ifndef UCAT_NO_TIME
#include <time.h>
#endif

#if UCAT_ENABLE_COLOR
#include "doom_assets.h"
#endif

static uint16_t uc_read_u16(const uint8_t *p) {
    return (uint16_t)p[0] | (uint16_t)((uint16_t)p[1] << 8);
}

static float uc_read_f32(const uint8_t *p) {
    float v;
    memcpy(&v, p, sizeof(float));
    return v;
}

#ifndef UCAT_NO_COMPILER

/* --------------------------------------------------------------------------
 * Internal Character & Endian-Safe Bytecode Helpers
 * -------------------------------------------------------------------------- */

static int uc_is_space(char c) {
    return c == ' ' || c == '\t' || c == '\r' || c == '\n';
}

static int uc_is_digit(char c) {
    return c >= '0' && c <= '9';
}

static int uc_is_alpha(char c) {
    return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z');
}

static int uc_is_ident_cont(char c) {
    return uc_is_alpha(c) || uc_is_digit(c) || c == '_';
}

static char uc_tolower(char c) {
    if (c >= 'A' && c <= 'Z') {
        return (char)(c + ('a' - 'A'));
    }
    return c;
}

static int uc_strcasecmp_n(const char *a, uint16_t alen, const char *b) {
    uint16_t i = 0;
    while (i < alen && b[i] != '\0') {
        char ca = uc_tolower(a[i]);
        char cb = uc_tolower(b[i]);
        if (ca != cb) {
            return (int)(unsigned char)ca - (int)(unsigned char)cb;
        }
        i++;
    }
    if (i == alen && b[i] == '\0') {
        return 0;
    }
    return (i < alen) ? 1 : -1;
}

static int uc_streq_n(const char *a, uint16_t alen, const char *b) {
    size_t blen = strlen(b);
    if ((size_t)alen != blen) {
        return 0;
    }
    return memcmp(a, b, blen) == 0;
}

static void uc_write_u16(uint8_t *p, uint16_t v) {
    p[0] = (uint8_t)(v & 0xFFU);
    p[1] = (uint8_t)((v >> 8) & 0xFFU);
}

static void uc_write_f32(uint8_t *p, float v) {
    memcpy(p, &v, sizeof(float));
}

/* --------------------------------------------------------------------------
 * Tokenizer / Lexer
 * -------------------------------------------------------------------------- */

typedef struct ucat_alias {
    char     name[UCAT_MAX_NAME_LEN];
    char     body[UCAT_MAX_ALIAS_LEN];
    uint16_t body_len;
} ucat_alias_t;

typedef struct ucat_lex_frame {
    const char *src;
    uint16_t    len;
    uint16_t    pos;
} ucat_lex_frame_t;

typedef struct ucat_lexer {
    const char         *src;
    uint16_t            len;
    uint16_t            pos;
    uint16_t            line;
    uint16_t            col;
    const ucat_alias_t *aliases;
    uint8_t             alias_count;
    uint8_t             exp_depth;
    ucat_lex_frame_t    exp[4];
    char                defines[UCAT_MAX_DEFINES][UCAT_MAX_NAME_LEN];
    uint8_t             define_count;
    uint8_t             pp_depth;
    uint8_t             pp_active[16];
    uint8_t             pp_taken[16];
} ucat_lexer_t;

static void lex_add_define(ucat_lexer_t *lex, const char *name, uint16_t len) {
    if (len == 0U || len >= UCAT_MAX_NAME_LEN) return;
    uint8_t i;
    for (i = 0; i < lex->define_count; i++) {
        if (uc_streq_n(name, len, lex->defines[i])) return;
    }
    if (lex->define_count < UCAT_MAX_DEFINES) {
        memcpy(lex->defines[lex->define_count], name, len);
        lex->defines[lex->define_count][len] = '\0';
        lex->define_count++;
    }
}

static void lex_del_define(ucat_lexer_t *lex, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < lex->define_count; i++) {
        if (uc_streq_n(name, len, lex->defines[i])) {
            uint8_t j;
            for (j = i; (uint8_t)(j + 1U) < lex->define_count; j++) {
                memcpy(lex->defines[j], lex->defines[j + 1U], UCAT_MAX_NAME_LEN);
            }
            lex->define_count--;
            return;
        }
    }
}

static int lex_has_define(const ucat_lexer_t *lex, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < lex->define_count; i++) {
        if (uc_streq_n(name, len, lex->defines[i])) return 1;
    }
    return 0;
}

static void lexer_init(ucat_lexer_t *lex, const char *src, uint16_t len) {
    memset(lex, 0, sizeof(*lex));
    lex->src  = src;
    lex->len  = len;
    lex->pos  = 0;
    lex->line = 1;
    lex->col  = 1;
    lex_add_define(lex, "UCAT", 4U);
    lex_add_define(lex, "C99", 3U);
#if UCAT_ENABLE_COLOR
    lex_add_define(lex, "COLOR", 5U);
#endif
#if defined(UCAT_TI_FAST) || (defined(UCAT_NO_STDIO) && defined(UCAT_NO_TIME))
    lex_add_define(lex, "TI83", 4U);
#else
    lex_add_define(lex, "PC", 2U);
#endif
}

static char lexer_peek(const ucat_lexer_t *lex) {
    if (lex->exp_depth > 0U) {
        const ucat_lex_frame_t *f = &lex->exp[lex->exp_depth - 1U];
        return (f->pos < f->len) ? f->src[f->pos] : '\0';
    }
    return (lex->pos < lex->len) ? lex->src[lex->pos] : '\0';
}

static char lexer_advance(ucat_lexer_t *lex) {
    if (lex->exp_depth > 0U) {
        ucat_lex_frame_t *f = &lex->exp[lex->exp_depth - 1U];
        return f->src[f->pos++];
    }
    char c = lex->src[lex->pos++];
    if (c == '\n') {
        lex->line++;
        lex->col = 1;
    } else {
        lex->col++;
    }
    return c;
}

static const char *lexer_cur_buf(const ucat_lexer_t *lex, uint16_t *out_pos, uint16_t *out_len) {
    if (lex->exp_depth > 0U) {
        const ucat_lex_frame_t *f = &lex->exp[lex->exp_depth - 1U];
        *out_pos = f->pos;
        *out_len = f->len;
        return f->src;
    }
    *out_pos = lex->pos;
    *out_len = lex->len;
    return lex->src;
}

static ucat_tok_type_t classify_keyword(const char *s, uint16_t len, uint8_t *out_sub) {
    *out_sub = 0;
    if (len == 1) {
        switch (s[0]) {
            case 'N': *out_sub = UCAT_REG_N; return TOK_REG;
            case 'X': *out_sub = UCAT_REG_X; return TOK_REG;
            case 'Y': *out_sub = UCAT_REG_Y; return TOK_REG;
            case 'Z': *out_sub = UCAT_REG_Z; return TOK_REG;
            case 'V': return TOK_KW_V;
            case 'W': return TOK_KW_W;
            case 'A': return TOK_KW_A;
            case 'M': return TOK_KW_M;
            case 'R': return TOK_KW_R;
            case 'E': return TOK_KW_E;
            case 'U': return TOK_KW_U;
            case 'J': return TOK_KW_J;
            case 'O': return TOK_KW_O;
            case 'I': return TOK_KW_I;
            default:  return TOK_IDENT;
        }
    }
    if (len == 2) {
        if (s[0] == 'M' && s[1] == 'o') return TOK_KW_MO;
        if (s[0] == 'S' && s[1] == 'i') return TOK_KW_SI;
        if (s[0] == 'C' && s[1] == 'o') return TOK_KW_CO;
        if (s[0] == 'T' && s[1] == 'a') return TOK_KW_TA;
        if (s[0] == 'S' && s[1] == 'q') return TOK_KW_SQ;
        if (s[0] == 'F' && s[1] == 'l') return TOK_KW_FL;
        if (s[0] == 'A' && s[1] == 'b') return TOK_KW_AB;
        if (s[0] == 'N' && s[1] == 'e') return TOK_KW_NE;
        if (s[0] == 'S' && s[1] == 't') return TOK_KW_ST;
        if (s[0] == 'B' && s[1] == 't') return TOK_KW_BT;
        if (s[0] == 'A' && s[1] == 'n') return TOK_KW_AN;
        if (s[0] == 'O' && s[1] == 'r') return TOK_KW_OR;
        if (s[0] == 'I' && s[1] == 'f') return TOK_KW_IF;
        if (s[0] == 'C' && s[1] == 'R') return TOK_KW_CR;
        if (s[0] == 'U' && s[1] == 'H') return TOK_KW_UH;
        if (s[0] == 'U' && s[1] == 'V') return TOK_KW_UV;
        if (s[0] == 'C' && s[1] == 'f') return TOK_KW_CF;
        if (s[0] == 'C' && s[1] == 'l') return TOK_KW_CL;
        if (s[0] == 'B' && s[1] == 'g') return TOK_KW_BG;
        if (s[0] == 'R' && s[1] == 'c') return TOK_KW_RC;
        if (s[0] == 'S' && s[1] == 'p') return TOK_KW_SP;
        if (s[0] == 'B' && s[1] == 'l') return TOK_KW_BL;
        if (s[0] == 'O' && s[1] == 'R') return TOK_KW_BIT_OR;
        if (s[0] == 'P' && s[1] == 'w') return TOK_KW_PW;
        if (s[0] == 'A' && s[1] == 's') return TOK_KW_AS;
        if (s[0] == 'A' && s[1] == 'c') return TOK_KW_AC;
        if (s[0] == 'A' && s[1] == 't') return TOK_KW_AT;
        if (s[0] == 'L' && s[1] == 'n') return TOK_KW_LN;
        if (s[0] == 'L' && s[1] == 'g') return TOK_KW_LG;
        if (s[0] == 'E' && s[1] == 'x') return TOK_KW_EX;
        return TOK_IDENT;
    }
    if (len == 3) {
        if (memcmp(s, "CRA", 3) == 0) return TOK_KW_CRA;
        if (memcmp(s, "DSP", 3) == 0) return TOK_KW_DSP;
        if (memcmp(s, "UCW", 3) == 0) return TOK_KW_UCW;
        if (memcmp(s, "UWC", 3) == 0) return TOK_KW_UWC;
        if (memcmp(s, "IUC", 3) == 0) return TOK_KW_IUC;
        if (memcmp(s, "Els", 3) == 0) return TOK_KW_ELS;
        if (memcmp(s, "Elf", 3) == 0) return TOK_KW_ELF;
        if (memcmp(s, "RUL", 3) == 0) return TOK_KW_RUL;
        if (memcmp(s, "For", 3) == 0) return TOK_KW_FOR;
        if (memcmp(s, "Brk", 3) == 0) return TOK_KW_BRK;
        if (memcmp(s, "Cnt", 3) == 0) return TOK_KW_CNT;
        if (memcmp(s, "Swt", 3) == 0) return TOK_KW_SWT;
        if (memcmp(s, "Cas", 3) == 0) return TOK_KW_CAS;
        if (memcmp(s, "Def", 3) == 0) return TOK_KW_DEF;
        if (memcmp(s, "Ret", 3) == 0) return TOK_KW_RET;
        if (memcmp(s, "NOT", 3) == 0) return TOK_KW_NOT;
        if (memcmp(s, "AND", 3) == 0) return TOK_KW_BIT_AND;
        if (memcmp(s, "NOR", 3) == 0) return TOK_KW_BIT_NOR;
        if (memcmp(s, "XOR", 3) == 0) return TOK_KW_BIT_XOR;
        if (memcmp(s, "SHL", 3) == 0) return TOK_KW_SHL;
        if (memcmp(s, "SHR", 3) == 0) return TOK_KW_SHR;
        if (memcmp(s, "BNT", 3) == 0) return TOK_KW_BNT;
        if (memcmp(s, "At2", 3) == 0) return TOK_KW_AT2;
        if (memcmp(s, "RND", 3) == 0) return TOK_KW_RND;
        if (memcmp(s, "CEL", 3) == 0) return TOK_KW_CEL;
        if (memcmp(s, "SGN", 3) == 0) return TOK_KW_SGN;
        if (memcmp(s, "MIN", 3) == 0) return TOK_KW_MIN;
        if (memcmp(s, "MAX", 3) == 0) return TOK_KW_MAX;
        if (memcmp(s, "CLP", 3) == 0) return TOK_KW_CLP;
        if (memcmp(s, "LRP", 3) == 0) return TOK_KW_LRP;
        if (memcmp(s, "CHR", 3) == 0) return TOK_KW_CHR;
        if (memcmp(s, "ORD", 3) == 0) return TOK_KW_ORD;
        if (memcmp(s, "FMT", 3) == 0) return TOK_KW_FMT;
        if (memcmp(s, "TRY", 3) == 0) return TOK_KW_TRY;
    }
    if (len >= 4) {
        static const struct { const char *name; ucat_tok_type_t type; } kw4_tbl[] = {
            { "Else",    TOK_KW_ELS     },
            { "Elif",    TOK_KW_ELF     },
            { "CATCH",   TOK_KW_CATCH   },
            { "STRCAT",  TOK_KW_STRCAT  },
            { "STRLEN",  TOK_KW_STRLEN  },
            { "SUBSTR",  TOK_KW_SUBSTR  },
            { "STRFIND", TOK_KW_STRFIND },
            { "STRCMP",  TOK_KW_STRCMP  },
            { "TOSTR",   TOK_KW_TOSTR   },
            { "TONUM",   TOK_KW_TONUM   },
            { "INPUT",   TOK_KW_INPUT   },
            { "FILL",    TOK_KW_FILL    },
            { "COPY",    TOK_KW_COPY    },
            { "LENGTH",  TOK_KW_LENGTH  },
            { "FIND",    TOK_KW_FIND    },
            { "SORT",    TOK_KW_SORT    }
        };
        size_t ki;
        for (ki = 0; ki < sizeof(kw4_tbl) / sizeof(kw4_tbl[0]); ki++) {
            if (uc_streq_n(s, len, kw4_tbl[ki].name)) {
                return kw4_tbl[ki].type;
            }
        }
    }
    return TOK_IDENT;
}

static int find_alias(const ucat_lexer_t *lex, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < lex->alias_count; i++) {
        if (uc_streq_n(name, len, lex->aliases[i].name)) {
            return (int)i;
        }
    }
    return -1;
}

static ucat_token_t lexer_make_err(uint16_t off, uint16_t line, uint16_t col, ucat_err_t err) {
    ucat_token_t t;
    memset(&t, 0, sizeof(t));
    t.type     = TOK_ERR;
    t.offset   = off;
    t.line     = line;
    t.col      = col;
    t.err_code = err;
    return t;
}

static int lex_eval_pp_cond(ucat_lexer_t *lex, uint8_t invert_default) {
    while (lex->pos < lex->len && (lex->src[lex->pos] == ' ' || lex->src[lex->pos] == '\t')) {
        (void)lexer_advance(lex);
    }
    uint8_t inv = invert_default;
    if (lex->pos + 3U <= lex->len && memcmp(lex->src + lex->pos, "NOT", 3) == 0 &&
        (lex->pos + 3U == lex->len || !uc_is_ident_cont(lex->src[lex->pos + 3U]))) {
        (void)lexer_advance(lex);
        (void)lexer_advance(lex);
        (void)lexer_advance(lex);
        inv = (uint8_t)(inv ^ 1U);
        while (lex->pos < lex->len && (lex->src[lex->pos] == ' ' || lex->src[lex->pos] == '\t')) {
            (void)lexer_advance(lex);
        }
    }
    if (lex->pos >= lex->len || !uc_is_alpha(lex->src[lex->pos])) {
        return -1;
    }
    uint16_t s0 = lex->pos;
    while (lex->pos < lex->len && uc_is_ident_cont(lex->src[lex->pos])) {
        (void)lexer_advance(lex);
    }
    int has = lex_has_define(lex, lex->src + s0, (uint16_t)(lex->pos - s0));
    return inv ? (has ? 0 : 1) : has;
}

static int lex_skip_inactive_pp(ucat_lexer_t *lex) {
    uint16_t nest = 0U;
    while (lex->pos < lex->len) {
        char c = lexer_peek(lex);
        if (uc_is_alpha(c)) {
            while (lex->pos < lex->len && uc_is_ident_cont(lexer_peek(lex))) (void)lexer_advance(lex);
            continue;
        }
        if (c == '_') {
            (void)lexer_advance(lex);
            while (lex->pos < lex->len && lexer_peek(lex) != '_') (void)lexer_advance(lex);
            if (lex->pos < lex->len) (void)lexer_advance(lex);
            continue;
        }
        if (c == '"') {
            (void)lexer_advance(lex);
            while (lex->pos < lex->len) {
                char sc = lexer_advance(lex);
                if (sc == '\\' && lex->pos < lex->len) { (void)lexer_advance(lex); continue; }
                if (sc == '"') break;
            }
            continue;
        }
        if (c == '#') {
            (void)lexer_advance(lex);
            if (lex->pos < lex->len && uc_is_alpha(lexer_peek(lex))) {
                uint16_t s0 = lex->pos;
                while (lex->pos < lex->len && uc_is_ident_cont(lexer_peek(lex))) (void)lexer_advance(lex);
                const char *dn = lex->src + s0;
                uint16_t dl = (uint16_t)(lex->pos - s0);
                if (uc_streq_n(dn, dl, "if") || uc_streq_n(dn, dl, "ifdef") || uc_streq_n(dn, dl, "ifndef")) {
                    nest++;
                } else if (uc_streq_n(dn, dl, "endif")) {
                    if (nest == 0U) {
                        if (lex->pp_depth > 0U) lex->pp_depth--;
                        return 1;
                    }
                    nest--;
                } else if (nest == 0U && uc_streq_n(dn, dl, "else")) {
                    uint8_t top = (uint8_t)(lex->pp_depth - 1U);
                    if (!lex->pp_taken[top]) {
                        lex->pp_active[top] = 1U;
                        lex->pp_taken[top]  = 1U;
                        return 1;
                    }
                } else if (nest == 0U && uc_streq_n(dn, dl, "elif")) {
                    uint8_t top = (uint8_t)(lex->pp_depth - 1U);
                    int ok = lex_eval_pp_cond(lex, 0U);
                    if (ok < 0) return 0;
                    if (!lex->pp_taken[top] && ok) {
                        lex->pp_active[top] = 1U;
                        lex->pp_taken[top]  = 1U;
                        return 1;
                    }
                }
            }
            continue;
        }
        (void)lexer_advance(lex);
    }
    return 0;
}

static ucat_token_t lexer_next(ucat_lexer_t *lex) {
    ucat_token_t tok;
    memset(&tok, 0, sizeof(tok));

next_loop:
    /* Pop finished #De macro frames */
    while (lex->exp_depth > 0U &&
           lex->exp[lex->exp_depth - 1U].pos >= lex->exp[lex->exp_depth - 1U].len) {
        lex->exp_depth--;
    }

    /* Skip whitespace and _comment_ blocks */
    while (1) {
        while (lex->exp_depth > 0U &&
               lex->exp[lex->exp_depth - 1U].pos >= lex->exp[lex->exp_depth - 1U].len) {
            lex->exp_depth--;
        }
        uint16_t cpos, clen;
        (void)lexer_cur_buf(lex, &cpos, &clen);
        if (cpos >= clen) {
            break;
        }
        char c = lexer_peek(lex);
        if (uc_is_space(c)) {
            (void)lexer_advance(lex);
            continue;
        }
        if (c == '_') {
            uint16_t start_off  = cpos;
            uint16_t start_line = lex->line;
            uint16_t start_col  = lex->col;
            (void)lexer_advance(lex); /* consume opening '_' */
            while (1) {
                (void)lexer_cur_buf(lex, &cpos, &clen);
                if (cpos >= clen) {
                    return lexer_make_err(start_off, start_line, start_col, UCAT_ERR_UNCLOSED_COMMENT);
                }
                if (lexer_peek(lex) == '_') {
                    break;
                }
                (void)lexer_advance(lex);
            }
            (void)lexer_advance(lex); /* consume closing '_' */
            continue;
        }
        break;
    }

    uint16_t cpos, clen;
    const char *cbuf = lexer_cur_buf(lex, &cpos, &clen);

    tok.offset = cpos;
    tok.ptr    = cbuf + cpos;
    tok.line   = lex->line;
    tok.col    = lex->col;

    if (cpos >= clen) {
        if (lex->pp_depth > 0U && lex->exp_depth == 0U) {
            return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
        }
        tok.type = TOK_EOF;
        return tok;
    }

    char c = lexer_peek(lex);

    if (c == '.' && !(cpos + 1U < clen && uc_is_digit(cbuf[cpos + 1U]))) {
        (void)lexer_advance(lex);
        tok.type = TOK_DOT;
        tok.len  = 1;
        return tok;
    }

    /* Single-character punctuation */
    switch (c) {
        case '(': (void)lexer_advance(lex); tok.type = TOK_LPAREN;    tok.len = 1; return tok;
        case ')': (void)lexer_advance(lex); tok.type = TOK_RPAREN;    tok.len = 1; return tok;
        case '[': (void)lexer_advance(lex); tok.type = TOK_LBRACK;    tok.len = 1; return tok;
        case ']': (void)lexer_advance(lex); tok.type = TOK_RBRACK;    tok.len = 1; return tok;
        case '{': (void)lexer_advance(lex); tok.type = TOK_LBRACE;    tok.len = 1; return tok;
        case '}': (void)lexer_advance(lex); tok.type = TOK_RBRACE;    tok.len = 1; return tok;
        case '=': (void)lexer_advance(lex); tok.type = TOK_EQ_ASSIGN; tok.len = 1; return tok;
        case ',': (void)lexer_advance(lex); tok.type = TOK_COMMA;     tok.len = 1; return tok;
        case '-': (void)lexer_advance(lex); tok.type = TOK_MINUS;     tok.len = 1; return tok;
        default: break;
    }

    /* Directives (#ARY, #De, #screen, #IUCAT0, #IUCAT1) or standalone '#' */
    if (c == '#') {
        (void)lexer_advance(lex);
        uint16_t ident_start, ilen_unused;
        const char *ibuf = lexer_cur_buf(lex, &ident_start, &ilen_unused);
        if (ident_start < ilen_unused && uc_is_alpha(lexer_peek(lex))) {
            uint16_t tmp_pos  = ident_start;
            uint16_t tmp_line = lex->line;
            uint16_t tmp_col  = lex->col;
            while (1) {
                uint16_t pnow, lnow;
                (void)lexer_cur_buf(lex, &pnow, &lnow);
                if (pnow >= lnow || !uc_is_ident_cont(lexer_peek(lex))) break;
                (void)lexer_advance(lex);
            }
            uint16_t pend, lpend;
            (void)lexer_cur_buf(lex, &pend, &lpend);
            uint16_t id_len = (uint16_t)(pend - ident_start);
            const char *id  = ibuf + ident_start;
            if (lex->exp_depth == 0U) {
                if (uc_streq_n(id, id_len, "define")) {
                    while (lex->pos < lex->len && (lex->src[lex->pos] == ' ' || lex->src[lex->pos] == '\t')) (void)lexer_advance(lex);
                    if (lex->pos >= lex->len || !uc_is_alpha(lex->src[lex->pos])) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    uint16_t d0 = lex->pos;
                    while (lex->pos < lex->len && uc_is_ident_cont(lex->src[lex->pos])) (void)lexer_advance(lex);
                    lex_add_define(lex, lex->src + d0, (uint16_t)(lex->pos - d0));
                    goto next_loop;
                }
                if (uc_streq_n(id, id_len, "undef")) {
                    while (lex->pos < lex->len && (lex->src[lex->pos] == ' ' || lex->src[lex->pos] == '\t')) (void)lexer_advance(lex);
                    if (lex->pos >= lex->len || !uc_is_alpha(lex->src[lex->pos])) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    uint16_t d0 = lex->pos;
                    while (lex->pos < lex->len && uc_is_ident_cont(lex->src[lex->pos])) (void)lexer_advance(lex);
                    lex_del_define(lex, lex->src + d0, (uint16_t)(lex->pos - d0));
                    goto next_loop;
                }
                if (uc_streq_n(id, id_len, "if") || uc_streq_n(id, id_len, "ifdef") || uc_streq_n(id, id_len, "ifndef")) {
                    uint8_t inv = uc_streq_n(id, id_len, "ifndef") ? 1U : 0U;
                    int ok = lex_eval_pp_cond(lex, inv);
                    if (ok < 0 || lex->pp_depth >= 16U) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    uint8_t top = lex->pp_depth++;
                    lex->pp_active[top] = ok ? 1U : 0U;
                    lex->pp_taken[top]  = ok ? 1U : 0U;
                    if (!ok) {
                        if (!lex_skip_inactive_pp(lex)) {
                            return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                        }
                    }
                    goto next_loop;
                }
                if (uc_streq_n(id, id_len, "elif") || uc_streq_n(id, id_len, "else")) {
                    if (lex->pp_depth == 0U) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    if (uc_streq_n(id, id_len, "elif")) {
                        int ok = lex_eval_pp_cond(lex, 0U);
                        if (ok < 0) return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    lex->pp_active[lex->pp_depth - 1U] = 0U;
                    if (!lex_skip_inactive_pp(lex)) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    goto next_loop;
                }
                if (uc_streq_n(id, id_len, "endif")) {
                    if (lex->pp_depth == 0U) {
                        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                    }
                    lex->pp_depth--;
                    goto next_loop;
                }
            }
            static const struct { const char *name; ucat_tok_type_t type; } dir_tbl[] = {
                { "ARY",        TOK_DIR_ARY        },
                { "De",         TOK_DIR_DE         },
                { "screen",     TOK_DIR_SCREEN     },
                { "screenti83", TOK_DIR_SCREENTI83 },
                { "screenpc",   TOK_DIR_SCREENPC   },
                { "IUCAT0",     TOK_DIR_IUCAT0     },
                { "IUCAT1",     TOK_DIR_IUCAT1     },
                { "w",          TOK_DIR_W          },
                { "cls",        TOK_DIR_CLS        },
                { "rgb",        TOK_DIR_RGB        },
                { "color",      TOK_DIR_COLOR      },
                { "rect",       TOK_DIR_RECT       },
                { "box",        TOK_DIR_BOX        },
                { "line",       TOK_DIR_LINE       },
                { "circle",     TOK_DIR_CIRCLE     },
                { "disc",       TOK_DIR_DISC       },
                { "sfx",        TOK_DIR_SFX        },
                { "beep",       TOK_DIR_BEEP       },
                { "tone",       TOK_DIR_TONE       },
                { "mus",        TOK_DIR_MUS        },
                { "pack",       TOK_DIR_PACK       },
                { "fog",        TOK_DIR_FOG        },
                { "scare",      TOK_DIR_SCARE      },
                { "rand",       TOK_DIR_RAND       },
                { "time",       TOK_DIR_TIME       },
                { "mousex",     TOK_DIR_MOUSEX     },
                { "mousey",     TOK_DIR_MOUSEY     },
                { "lastkey",    TOK_DIR_LASTKEY    },
                { "halt",       TOK_DIR_HALT       },
                { "stop",       TOK_DIR_HALT       },
                { "wait",       TOK_DIR_WAIT       },
                { "fixed",      TOK_DIR_FIXED      },
                { "qmul",       TOK_DIR_QMUL       },
                { "qdiv",       TOK_DIR_QDIV       },
                { "imul",       TOK_DIR_IMUL       },
                { "idiv",       TOK_DIR_IDIV       },
                { "DATA",       TOK_DIR_DATA       },
                { "tilemap",    TOK_DIR_TILEMAP    },
                { "sprite2d",   TOK_DIR_SPRITE2D   },
                { "mml",        TOK_DIR_MML        },
                { "net",        TOK_DIR_NET        },
                { "ser",        TOK_DIR_SER        },
                { "STR",        TOK_DIR_STR        },
                { "STRUCT",     TOK_DIR_STRUCT     },
                { "loc",        TOK_DIR_LOC        },
                { "ENUM",       TOK_DIR_ENUM       },
                { "fopen",      TOK_DIR_FOPEN      },
                { "fread",      TOK_DIR_FREAD      },
                { "fwrite",     TOK_DIR_FWRITE     },
                { "fclose",     TOK_DIR_FCLOSE     },
                { "fexists",    TOK_DIR_FEXISTS    },
                { "fdelete",    TOK_DIR_FDELETE    },
                { "pack8",      TOK_DIR_PACK8      },
                { "pack16",     TOK_DIR_PACK16     },
                { "pack32",     TOK_DIR_PACK32     },
                { "unpack8",    TOK_DIR_UNPACK8    },
                { "unpack16",   TOK_DIR_UNPACK16   },
                { "unpack32",   TOK_DIR_UNPACK32   },
                { "tcp",        TOK_DIR_TCP        },
                { "http",       TOK_DIR_HTTP       },
                { "json",       TOK_DIR_JSON       },
                { "every",      TOK_DIR_EVERY      },
                { "stoptimer",  TOK_DIR_STOPTIMER  },
                { "dt",         TOK_DIR_DT         },
                { "clock",      TOK_DIR_CLOCK      },
                { "argc",       TOK_DIR_ARGC       },
                { "argv",       TOK_DIR_ARGV       },
                { "throw",      TOK_DIR_THROW      }
            };
            size_t di;
            for (di = 0; di < sizeof(dir_tbl) / sizeof(dir_tbl[0]); di++) {
                if (uc_streq_n(id, id_len, dir_tbl[di].name)) {
                    tok.type = dir_tbl[di].type;
                    tok.len  = (uint16_t)(pend - tok.offset);
                    return tok;
                }
            }
            /* Rewind if not a built-in directive */
            if (lex->exp_depth > 0U) {
                lex->exp[lex->exp_depth - 1U].pos = tmp_pos;
            } else {
                lex->pos  = tmp_pos;
                lex->line = tmp_line;
                lex->col  = tmp_col;
            }
        }
        tok.type = TOK_HASH;
        tok.len  = 1;
        return tok;
    }

    /* Labels & @end */
    if (c == '@') {
        (void)lexer_advance(lex);
        uint16_t name_start, nlen_lim;
        const char *nbuf = lexer_cur_buf(lex, &name_start, &nlen_lim);
        while (1) {
            uint16_t pnow, lnow;
            (void)lexer_cur_buf(lex, &pnow, &lnow);
            if (pnow >= lnow || !uc_is_ident_cont(lexer_peek(lex))) break;
            (void)lexer_advance(lex);
        }
        uint16_t name_end, ne_lim;
        (void)lexer_cur_buf(lex, &name_end, &ne_lim);
        uint16_t name_len = (uint16_t)(name_end - name_start);
        if (name_len == 0) {
            return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
        }
        tok.offset = name_start;
        tok.ptr    = nbuf + name_start;
        tok.len    = name_len;
        if (uc_streq_n(tok.ptr, name_len, "end")) {
            tok.type = TOK_AT_END;
        } else {
            tok.type = TOK_AT_LABEL;
        }
        return tok;
    }

    /* Quoted string literal */
    if (c == '"') {
        (void)lexer_advance(lex); /* opening '"' */
        uint16_t content_start, slim;
        const char *sbuf = lexer_cur_buf(lex, &content_start, &slim);
        while (1) {
            uint16_t pnow, lnow;
            (void)lexer_cur_buf(lex, &pnow, &lnow);
            if (pnow >= lnow) break;
            char sc = lexer_advance(lex);
            if (sc == '\\') {
                (void)lexer_cur_buf(lex, &pnow, &lnow);
                if (pnow < lnow) (void)lexer_advance(lex);
                continue;
            }
            if (sc == '"') {
                (void)lexer_cur_buf(lex, &pnow, &lnow);
                tok.type   = TOK_STRING;
                tok.offset = content_start;
                tok.ptr    = sbuf + content_start;
                tok.len    = (uint16_t)(pnow - 1U - content_start);
                return tok;
            }
        }
        return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_UNCLOSED_STRING);
    }

    /* Numeric literal (integer or float) */
    if (uc_is_digit(c) || (c == '.' && (cpos + 1U) < clen && uc_is_digit(cbuf[cpos + 1U]))) {
        uint8_t dots = 0;
        while (1) {
            uint16_t pnow, lnow;
            (void)lexer_cur_buf(lex, &pnow, &lnow);
            if (pnow >= lnow) break;
            char nc = lexer_peek(lex);
            if (uc_is_digit(nc)) {
                (void)lexer_advance(lex);
            } else if (nc == '.') {
                dots++;
                if (dots > 1U) {
                    return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
                }
                (void)lexer_advance(lex);
            } else {
                break;
            }
        }
        uint16_t pend, lpend;
        (void)lexer_cur_buf(lex, &pend, &lpend);
        if (cbuf[pend - 1U] == '.' ||
            (pend < lpend && uc_is_ident_cont(lexer_peek(lex)))) {
            return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
        }
        uint16_t nlen = (uint16_t)(pend - tok.offset);
        if (nlen == 0U || nlen >= 48U) {
            return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
        }
        double int_part  = 0.0;
        double frac_part = 0.0;
        double frac_div  = 1.0;
        uint8_t in_frac  = 0;
        uint16_t ni;
        for (ni = 0; ni < nlen; ni++) {
            char nc = cbuf[tok.offset + ni];
            if (nc == '.') {
                in_frac = 1;
            } else if (in_frac) {
                frac_part = frac_part * 10.0 + (double)(nc - '0');
                frac_div *= 10.0;
            } else {
                int_part = int_part * 10.0 + (double)(nc - '0');
            }
        }
        tok.num_val = (ucat_num_t)(int_part + (frac_part / frac_div));
        tok.type = TOK_NUM;
        tok.len  = nlen;
        return tok;
    }

    /* Identifiers, #De aliases, and UCAT Keywords */
    if (uc_is_alpha(c)) {
        while (1) {
            uint16_t pnow, lnow;
            (void)lexer_cur_buf(lex, &pnow, &lnow);
            if (pnow >= lnow || !uc_is_ident_cont(lexer_peek(lex))) break;
            (void)lexer_advance(lex);
        }
        uint16_t pend, lpend;
        (void)lexer_cur_buf(lex, &pend, &lpend);
        tok.len  = (uint16_t)(pend - tok.offset);
        tok.type = classify_keyword(tok.ptr, tok.len, &tok.sub);
        if (tok.type == TOK_IDENT && lex->aliases != NULL) {
            int aid = find_alias(lex, tok.ptr, tok.len);
            if (aid >= 0) {
                if (lex->exp_depth >= 4U) {
                    return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_CAPACITY);
                }
                ucat_lex_frame_t *f = &lex->exp[lex->exp_depth++];
                f->src = lex->aliases[aid].body;
                f->len = lex->aliases[aid].body_len;
                f->pos = 0;
                goto next_loop;
            }
        }
        return tok;
    }

    return lexer_make_err(tok.offset, tok.line, tok.col, UCAT_ERR_SYNTAX);
}

/* --------------------------------------------------------------------------
 * Two-Pass Syntax Validator & Bytecode Compiler
 * -------------------------------------------------------------------------- */

typedef struct ucat_patch {
    uint16_t patch_pc;
    uint8_t  label_id;
} ucat_patch_t;

typedef struct ucat_struct_def {
    char    name[UCAT_MAX_NAME_LEN];
    char    fields[UCAT_MAX_STRUCT_FIELDS][UCAT_MAX_NAME_LEN];
    uint8_t field_count;
} ucat_struct_def_t;

typedef struct ucat_enum_def {
    char       name[UCAT_MAX_NAME_LEN];
    char       members[UCAT_MAX_STRUCT_FIELDS][UCAT_MAX_NAME_LEN];
    ucat_num_t values[UCAT_MAX_STRUCT_FIELDS];
    uint8_t    count;
} ucat_enum_def_t;

typedef struct ucat_loop_ctx {
    uint16_t cont_pc;
    uint8_t  can_cont;
    uint16_t brk_patches[32];
    uint8_t  brk_count;
    uint16_t cont_patches[32];
    uint8_t  cont_count;
} ucat_loop_ctx_t;

typedef struct ucat_lval {
    uint8_t kind;     /* 0=reg, 1=local, 2=ary1d, 3=ary2d */
    uint8_t id;       /* reg_id, local_slot, or ary_id */
    uint8_t has_iy;
    int32_t const_iy; /* >=0 for static struct field offset */
} ucat_lval_t;

typedef struct ucat_parser {
    ucat_lexer_t      lex;
    ucat_token_t      cur;
    ucat_token_t      next;
    uint8_t           has_next;

    ucat_program_t   *prog;
    ucat_diag_t      *diag;
    uint8_t           pass; /* 1 = validate + collect symbols, 2 = emit bytecode */
    uint8_t           emit;

    int8_t            active_func_id;        /* >=0 when inside @name, -1 when outside */
    int8_t            active_isr;            /* 0/1 inside inline #IUCAT0/1, -1 when none */
    int16_t           isr_label_id[2];       /* Label id for #IUCATn J(name), or -1 */
    uint16_t          isr_ref_line[2];
    uint16_t          isr_ref_col[2];
    uint16_t          active_skip_patch_pc;  /* JMP placeholder before @func / #IUCAT block */
    uint16_t          loop_depth;            /* Active (( ... )) nesting */

    ucat_patch_t      patches[UCAT_MAX_PATCHES];
    uint16_t          patch_count;

    ucat_alias_t      aliases[UCAT_MAX_ALIASES];
    uint8_t           alias_count;

    char              lbl_params[UCAT_MAX_LABELS][UCAT_MAX_FRAME_LOCALS][UCAT_MAX_NAME_LEN];
    uint8_t           lbl_local_count[UCAT_MAX_LABELS];
    char              top_locals[UCAT_MAX_FRAME_LOCALS][UCAT_MAX_NAME_LEN];
    uint8_t           top_local_count;

    char              str_names[UCAT_MAX_STR_VARS][UCAT_MAX_NAME_LEN];
    uint8_t           str_var_count;

    ucat_struct_def_t structs[UCAT_MAX_STRUCTS];
    uint8_t           struct_count;
    int8_t            ary_struct_id[UCAT_MAX_ARRAYS];

    ucat_enum_def_t   enums[UCAT_MAX_STRUCTS];
    uint8_t           enum_count;

    ucat_loop_ctx_t   loop_ctx[UCAT_MAX_NESTING];
    uint8_t           loop_ctx_depth;
} ucat_parser_t;

static ucat_err_t parse_error(ucat_parser_t *p, ucat_err_t err, uint16_t line, uint16_t col, const char *msg) {
    if (p->diag && p->diag->err == UCAT_OK) {
        p->diag->err  = err;
        p->diag->line = line;
        p->diag->col  = col;
        if (msg) {
            size_t mlen = strlen(msg);
            if (mlen >= sizeof(p->diag->message)) {
                mlen = sizeof(p->diag->message) - 1U;
            }
            memcpy(p->diag->message, msg, mlen);
            p->diag->message[mlen] = '\0';
        }
    }
    return err;
}

static ucat_err_t parse_err_cur(ucat_parser_t *p, ucat_err_t err, const char *msg) {
    if (p->cur.type == TOK_ERR) {
        return parse_error(p, p->cur.err_code, p->cur.line, p->cur.col, ucat_err_str(p->cur.err_code));
    }
    return parse_error(p, err, p->cur.line, p->cur.col, msg);
}

static void parser_rewind(ucat_parser_t *p, uint16_t pos, uint16_t line, uint16_t col) {
    p->lex.pos  = pos;
    p->lex.line = line;
    p->lex.col  = col;
    p->has_next = 0;
}

static ucat_err_t parser_advance(ucat_parser_t *p) {
    if (p->has_next) {
        p->cur      = p->next;
        p->has_next = 0;
    } else {
        p->cur = lexer_next(&p->lex);
    }
    if (p->cur.type == TOK_ERR) {
        return parse_err_cur(p, p->cur.err_code, ucat_err_str(p->cur.err_code));
    }
    return UCAT_OK;
}

static ucat_token_t parser_peek_next(ucat_parser_t *p) {
    if (!p->has_next) {
        p->next     = lexer_next(&p->lex);
        p->has_next = 1;
    }
    return p->next;
}

static ucat_err_t parser_expect(ucat_parser_t *p, ucat_tok_type_t type, ucat_err_t err, const char *msg) {
    if (p->cur.type != type) {
        return parse_err_cur(p, err, msg);
    }
    return parser_advance(p);
}

/* Bytecode emission helpers */
static ucat_err_t emit_u8(ucat_parser_t *p, uint8_t b) {
    if (!p->emit) {
        return UCAT_OK;
    }
    if (p->prog->code_len >= UCAT_MAX_CODE_SIZE) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Bytecode buffer overflow");
    }
    p->prog->code[p->prog->code_len++] = b;
    return UCAT_OK;
}

static ucat_err_t emit_u16(ucat_parser_t *p, uint16_t v) {
    if (!p->emit) {
        return UCAT_OK;
    }
    if ((uint32_t)p->prog->code_len + 2U > UCAT_MAX_CODE_SIZE) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Bytecode buffer overflow");
    }
    uc_write_u16(p->prog->code + p->prog->code_len, v);
    p->prog->code_len = (uint16_t)(p->prog->code_len + 2U);
    return UCAT_OK;
}

static ucat_err_t emit_push_num(ucat_parser_t *p, ucat_num_t val) {
    if (!p->emit) {
        return UCAT_OK;
    }
    if (val == 0.0f) {
        return emit_u8(p, OP_PUSH_0);
    }
    if (val == 1.0f) {
        return emit_u8(p, OP_PUSH_1);
    }
    if (val >= -128.0f && val <= 127.0f) {
        int8_t iv = (int8_t)val;
        if ((ucat_num_t)iv == val) {
            ucat_err_t err = emit_u8(p, OP_PUSH_I8);
            if (err != UCAT_OK) return err;
            return emit_u8(p, (uint8_t)iv);
        }
    }
    if ((uint32_t)p->prog->code_len + 5U > UCAT_MAX_CODE_SIZE) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Bytecode buffer overflow");
    }
    p->prog->code[p->prog->code_len++] = OP_PUSH_F32;
    uc_write_f32(p->prog->code + p->prog->code_len, (float)val);
    p->prog->code_len = (uint16_t)(p->prog->code_len + 4U);
    return UCAT_OK;
}

static ucat_err_t add_string(ucat_parser_t *p, const char *s, uint16_t len, uint8_t unescape, uint16_t *out_off) {
    char tmp[256];
    uint16_t out_len = 0;

    if (unescape) {
        uint16_t i;
        for (i = 0; i < len && out_len < sizeof(tmp) - 1U; i++) {
            if (s[i] == '\\' && (i + 1U) < len) {
                char esc = s[++i];
                switch (esc) {
                    case 'n': tmp[out_len++] = '\n'; break;
                    case 'r': tmp[out_len++] = '\r'; break;
                    case 't': tmp[out_len++] = '\t'; break;
                    case '\\': tmp[out_len++] = '\\'; break;
                    case '"': tmp[out_len++] = '"'; break;
                    default: tmp[out_len++] = esc; break;
                }
            } else {
                tmp[out_len++] = s[i];
            }
        }
        s   = tmp;
        len = out_len;
    }

    if (!p->emit) {
        *out_off = 0;
        return UCAT_OK;
    }

    /* Deduplicate identical NUL-terminated strings in pool */
    uint16_t off = 0;
    while (off < p->prog->strings_len) {
        size_t slen = strlen(p->prog->strings + off);
        if (slen == (size_t)len && memcmp(p->prog->strings + off, s, len) == 0) {
            *out_off = off;
            return UCAT_OK;
        }
        off = (uint16_t)(off + (uint16_t)slen + 1U);
    }

    if ((uint32_t)p->prog->strings_len + (uint32_t)len + 1U > UCAT_MAX_STRINGS_SIZE) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "String pool overflow");
    }
    *out_off = p->prog->strings_len;
    if (len > 0) {
        memcpy(p->prog->strings + p->prog->strings_len, s, len);
    }
    p->prog->strings[p->prog->strings_len + len] = '\0';
    p->prog->strings_len = (uint16_t)(p->prog->strings_len + len + 1U);
    return UCAT_OK;
}

static int find_label(const ucat_program_t *prog, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < prog->label_count; i++) {
        if (uc_streq_n(name, len, prog->labels[i].name)) {
            return (int)i;
        }
    }
    return -1;
}

static int find_array(const ucat_program_t *prog, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < prog->array_count; i++) {
        if (uc_streq_n(name, len, prog->arrays[i].name)) {
            return (int)i;
        }
    }
    return -1;
}

static int find_active_local(const ucat_parser_t *p, const char *name, uint16_t len) {
    if (p->active_func_id >= 0 && (uint8_t)p->active_func_id < p->prog->label_count) {
        uint8_t lid = (uint8_t)p->active_func_id;
        uint8_t cnt = p->lbl_local_count[lid];
        uint8_t i;
        for (i = 0; i < cnt; i++) {
            if (uc_streq_n(name, len, p->lbl_params[lid][i])) {
                return (int)i;
            }
        }
        return -1;
    }
    uint8_t i;
    for (i = 0; i < p->top_local_count; i++) {
        if (uc_streq_n(name, len, p->top_locals[i])) {
            return (int)i;
        }
    }
    return -1;
}

static int find_str_var(const ucat_parser_t *p, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < p->str_var_count; i++) {
        if (uc_streq_n(name, len, p->str_names[i])) {
            return (int)i;
        }
    }
    return -1;
}

static int find_struct(const ucat_parser_t *p, const char *name, uint16_t len) {
    uint8_t i;
    for (i = 0; i < p->struct_count; i++) {
        if (uc_streq_n(name, len, p->structs[i].name)) {
            return (int)i;
        }
    }
    return -1;
}

static int find_struct_field(const ucat_struct_def_t *sd, const char *name, uint16_t len) {
    uint8_t i;
    if (!sd) return -1;
    for (i = 0; i < sd->field_count; i++) {
        if (uc_streq_n(name, len, sd->fields[i])) {
            return (int)i;
        }
    }
    return -1;
}

static int find_enum_val(const ucat_parser_t *p, const char *ename, uint16_t elen,
                         const char *mname, uint16_t mlen, ucat_num_t *out_v) {
    uint8_t i;
    for (i = 0; i < p->enum_count; i++) {
        if (p->enums[i].name[0] != '\0' && uc_streq_n(ename, elen, p->enums[i].name)) {
            uint8_t j;
            for (j = 0; j < p->enums[i].count; j++) {
                if (uc_streq_n(mname, mlen, p->enums[i].members[j])) {
                    *out_v = p->enums[i].values[j];
                    return 1;
                }
            }
            return -1;
        }
    }
    return 0;
}

static int find_unqual_enum(const ucat_parser_t *p, const char *mname, uint16_t mlen, ucat_num_t *out_v) {
    uint8_t i;
    for (i = 0; i < p->enum_count; i++) {
        uint8_t j;
        for (j = 0; j < p->enums[i].count; j++) {
            if (uc_streq_n(mname, mlen, p->enums[i].members[j])) {
                *out_v = p->enums[i].values[j];
                return 1;
            }
        }
    }
    return 0;
}

static ucat_err_t add_patch(ucat_parser_t *p, uint16_t patch_pc, uint8_t label_id) {
    if (p->patch_count >= UCAT_MAX_PATCHES) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many forward jump references");
    }
    p->patches[p->patch_count].patch_pc = patch_pc;
    p->patches[p->patch_count].label_id = label_id;
    p->patch_count++;
    return UCAT_OK;
}

/* Forward declarations for recursive-descent parser */
static ucat_err_t parse_expr(ucat_parser_t *p, uint8_t stmt_top, uint16_t depth);
static ucat_err_t parse_primary(ucat_parser_t *p, uint16_t depth);
static ucat_err_t parse_statement(ucat_parser_t *p, uint16_t depth);

static int is_stmt_tok_type(ucat_tok_type_t tt) {
    switch (tt) {
        case TOK_EQ_ASSIGN:
        case TOK_DIR_SCREEN:
        case TOK_DIR_SCREENTI83:
        case TOK_DIR_SCREENPC:
        case TOK_DIR_ARY:
        case TOK_DIR_DE:
        case TOK_DIR_W:
        case TOK_DIR_CLS:
        case TOK_DIR_RGB:
        case TOK_DIR_COLOR:
        case TOK_DIR_RECT:
        case TOK_DIR_BOX:
        case TOK_DIR_LINE:
        case TOK_DIR_CIRCLE:
        case TOK_DIR_DISC:
        case TOK_DIR_SFX:
        case TOK_DIR_BEEP:
        case TOK_DIR_TONE:
        case TOK_DIR_MUS:
        case TOK_DIR_HALT:
        case TOK_DIR_WAIT:
        case TOK_DIR_FIXED:
        case TOK_DIR_DATA:
        case TOK_DIR_TILEMAP:
        case TOK_DIR_SPRITE2D:
        case TOK_DIR_MML:
        case TOK_DIR_NET:
        case TOK_DIR_SER:
        case TOK_KW_CRA:
        case TOK_KW_CR:
        case TOK_KW_DSP:
        case TOK_KW_UH:
        case TOK_KW_UV:
        case TOK_KW_CF:
        case TOK_KW_CL:
        case TOK_KW_BG:
        case TOK_KW_RC:
        case TOK_KW_SP:
        case TOK_KW_BL:
        case TOK_KW_U:
        case TOK_KW_UCW:
        case TOK_KW_UWC:
        case TOK_KW_J:
        case TOK_KW_O:
        case TOK_KW_IF:
        case TOK_KW_ELS:
        case TOK_KW_ELF:
        case TOK_KW_RUL:
        case TOK_KW_FOR:
        case TOK_KW_BRK:
        case TOK_KW_CNT:
        case TOK_KW_SWT:
        case TOK_KW_CAS:
        case TOK_KW_DEF:
        case TOK_KW_RET:
        case TOK_KW_TRY:
        case TOK_KW_CATCH:
        case TOK_KW_FILL:
        case TOK_KW_COPY:
        case TOK_KW_SORT:
        case TOK_KW_STRCAT:
        case TOK_KW_SUBSTR:
        case TOK_KW_CHR:
        case TOK_KW_TOSTR:
        case TOK_KW_FMT:
        case TOK_DIR_STR:
        case TOK_DIR_STRUCT:
        case TOK_DIR_LOC:
        case TOK_DIR_ENUM:
        case TOK_DIR_EVERY:
        case TOK_DIR_STOPTIMER:
        case TOK_DIR_THROW:
        case TOK_AT_LABEL:
            return 1;
        default:
            return 0;
    }
}

/* Helper: check whether `((` at cur is a loop scope `(( ... ))` rather than
 * nested arithmetic grouping like `((V(1) W V(2)) M V(3))`.
 * Precondition: cur == TOK_LPAREN and peek_next == TOK_LPAREN with adjacent offset. */
static int is_loop_scope_open(ucat_parser_t *p) {
    ucat_token_t nxt = parser_peek_next(p);
    ucat_lexer_t scan = p->lex;
    scan.pos  = (uint16_t)(nxt.offset + nxt.len);
    scan.line = nxt.line;
    scan.col  = (uint16_t)(nxt.col + nxt.len);

    uint16_t depth = 2;
    while (depth > 0) {
        ucat_token_t t = lexer_next(&scan);
        if (t.type == TOK_EOF || t.type == TOK_ERR) {
            /* Unclosed paren/loop will be diagnosed cleanly by statement parser */
            return 1;
        }
        if (t.type == TOK_LPAREN) {
            depth++;
        } else if (t.type == TOK_RPAREN) {
            depth--;
            if (depth == 1) {
                /* Wait for the matching outer ')' right after this inner ')' */
                ucat_token_t after = lexer_next(&scan);
                if (after.type == TOK_RPAREN && after.offset == (uint16_t)(t.offset + 1U)) {
                    /* If followed by an arithmetic/comparison op, it is a grouped expr */
                    ucat_token_t after2 = lexer_next(&scan);
                    if (after2.type == TOK_KW_W || after2.type == TOK_KW_A ||
                        after2.type == TOK_KW_M || after2.type == TOK_KW_R ||
                        after2.type == TOK_KW_MO ||
                        after2.type == TOK_KW_SHL || after2.type == TOK_KW_SHR ||
                        after2.type == TOK_KW_BIT_AND || after2.type == TOK_KW_BIT_OR ||
                        after2.type == TOK_KW_BIT_NOR || after2.type == TOK_KW_BIT_XOR ||
                        after2.type == TOK_KW_E || after2.type == TOK_KW_NE ||
                        after2.type == TOK_KW_ST || after2.type == TOK_KW_BT ||
                        after2.type == TOK_KW_AN || after2.type == TOK_KW_OR) {
                        return 0;
                    }
                    return 1;
                }
                /* Inner closed, outer still open (e.g. ((a W b) M c)) */
                return 0;
            }
        } else if (is_stmt_tok_type(t.type)) {
            return 1;
        }
    }
    return 0;
}

/* Helper: check whether `E(` at statement level starts a conditional block `E( stmts )`
 * vs binary equality comparison `E (expr)`. */
static int is_cond_block_paren(ucat_parser_t *p) {
    ucat_lexer_t scan = p->lex;
    ucat_token_t t    = lexer_next(&scan); /* first token inside '(' */
    if (t.type == TOK_RPAREN || t.type == TOK_AT_END || is_stmt_tok_type(t.type)) {
        return 1;
    }
    /* Scan balanced block for any statement-only construct at any depth */
    uint16_t pdepth = 1;
    while (pdepth > 0) {
        if (t.type == TOK_EOF || t.type == TOK_ERR) return 0;
        if (t.type == TOK_LPAREN) {
            pdepth++;
        } else if (t.type == TOK_RPAREN) {
            pdepth--;
            if (pdepth == 0) break;
        } else if (is_stmt_tok_type(t.type)) {
            return 1;
        }
        t = lexer_next(&scan);
    }
    return 0;
}

/* Parse an identifier inside parentheses such as J(name), CR(J_name), #ARY(name) */
static ucat_err_t parse_paren_ident(ucat_parser_t *p, char *out_buf, uint16_t max_len, uint16_t *out_line, uint16_t *out_col) {
    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '('");
    }
    /* Scan raw identifier between '(' and ')' so single-letter names like J(A) work */
    uint16_t start_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t start_line = p->cur.line;
    uint16_t start_col  = (uint16_t)(p->cur.col + p->cur.len);
    parser_rewind(p, start_pos, start_line, start_col);

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    *out_line = p->lex.line;
    *out_col  = p->lex.col;
    uint16_t name_start = p->lex.pos;
    while (p->lex.pos < p->lex.len && uc_is_ident_cont(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t name_len = (uint16_t)(p->lex.pos - name_start);
    if (name_len == 0) {
        return parse_error(p, UCAT_ERR_SYNTAX, *out_line, *out_col, "Expected identifier inside '()'");
    }
    if (name_len >= max_len) {
        return parse_error(p, UCAT_ERR_CAPACITY, *out_line, *out_col, "Identifier exceeds maximum length");
    }
    memcpy(out_buf, p->lex.src + name_start, name_len);
    out_buf[name_len] = '\0';

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    if (p->lex.pos >= p->lex.len) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, start_line, start_col, "Unclosed '('");
    }
    if (lexer_peek(&p->lex) != ')') {
        return parse_error(p, UCAT_ERR_SYNTAX, p->lex.line, p->lex.col, "Expected ')' after identifier");
    }
    (void)lexer_advance(&p->lex); /* consume ')' */
    return parser_advance(p);
}

/* Parse key name inside IUC(Key) */
static ucat_err_t parse_iuc_key(ucat_parser_t *p, uint8_t *out_key) {
    ucat_err_t err = parser_expect(p, TOK_KW_IUC, UCAT_ERR_SYNTAX, "Expected 'IUC'");
    if (err != UCAT_OK) return err;
    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after IUC");
    }

    uint16_t start_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t start_line = p->cur.line;
    uint16_t start_col  = (uint16_t)(p->cur.col + p->cur.len);
    parser_rewind(p, start_pos, start_line, start_col);

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t kstart = p->lex.pos;
    uint16_t kline  = p->lex.line;
    uint16_t kcol   = p->lex.col;
    while (p->lex.pos < p->lex.len && uc_is_ident_cont(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t klen = (uint16_t)(p->lex.pos - kstart);
    if (klen == 0) {
        return parse_error(p, UCAT_ERR_SYNTAX, kline, kcol, "Expected key name inside IUC()");
    }
    const char *ks = p->lex.src + kstart;

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    if (p->lex.pos >= p->lex.len) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, start_line, start_col, "Unclosed '(' in IUC");
    }
    if (lexer_peek(&p->lex) != ')') {
        return parse_error(p, UCAT_ERR_SYNTAX, p->lex.line, p->lex.col, "Expected ')' in IUC");
    }
    (void)lexer_advance(&p->lex);

    static const struct { const char *name; uint8_t code; } key_tbl[] = {
        { "Up",         (uint8_t)UCAT_KEY_UP     },
        { "Down",       (uint8_t)UCAT_KEY_DOWN   },
        { "Left",       (uint8_t)UCAT_KEY_LEFT   },
        { "Right",      (uint8_t)UCAT_KEY_RIGHT  },
        { "Enter",      (uint8_t)UCAT_KEY_ENTER  },
        { "Return",     (uint8_t)UCAT_KEY_ENTER  },
        { "Space",      (uint8_t)UCAT_KEY_SPACE  },
        { "Esc",        (uint8_t)UCAT_KEY_ESC    },
        { "Escape",     (uint8_t)UCAT_KEY_ESC    },
        { "Back",       (uint8_t)UCAT_KEY_BACK   },
        { "Backspace",  (uint8_t)UCAT_KEY_BACK   },
        { "Clear",      (uint8_t)UCAT_KEY_CLEAR  },
        { "2nd",        (uint8_t)UCAT_KEY_2ND    },
        { "Alpha",      (uint8_t)UCAT_KEY_ALPHA  },
        { "Mode",       (uint8_t)UCAT_KEY_MODE   },
        { "Del",        (uint8_t)UCAT_KEY_DEL    },
        { "Delete",     (uint8_t)UCAT_KEY_DEL    },
        { "F1",         (uint8_t)UCAT_KEY_F1     },
        { "F2",         (uint8_t)UCAT_KEY_F2     },
        { "F3",         (uint8_t)UCAT_KEY_F3     },
        { "F4",         (uint8_t)UCAT_KEY_F4     },
        { "F5",         (uint8_t)UCAT_KEY_F5     },
        { "F6",         (uint8_t)UCAT_KEY_F6     },
        { "F7",         (uint8_t)UCAT_KEY_F7     },
        { "F8",         (uint8_t)UCAT_KEY_F8     },
        { "F9",         (uint8_t)UCAT_KEY_F9     },
        { "F10",        (uint8_t)UCAT_KEY_F10    },
        { "F11",        (uint8_t)UCAT_KEY_F11    },
        { "F12",        (uint8_t)UCAT_KEY_F12    },
        { "Shift",      (uint8_t)UCAT_KEY_SHIFT  },
        { "Ctrl",       (uint8_t)UCAT_KEY_CTRL   },
        { "Control",    (uint8_t)UCAT_KEY_CTRL   },
        { "Alt",        (uint8_t)UCAT_KEY_ALT    },
        { "Tab",        (uint8_t)UCAT_KEY_TAB    },
        { "Caps",       (uint8_t)UCAT_KEY_CAPS   },
        { "CapsLock",   (uint8_t)UCAT_KEY_CAPS   },
        { "Ins",        (uint8_t)UCAT_KEY_INS    },
        { "Insert",     (uint8_t)UCAT_KEY_INS    },
        { "Home",       (uint8_t)UCAT_KEY_HOME   },
        { "End",        (uint8_t)UCAT_KEY_END    },
        { "PgUp",       (uint8_t)UCAT_KEY_PGUP   },
        { "PageUp",     (uint8_t)UCAT_KEY_PGUP   },
        { "PgDn",       (uint8_t)UCAT_KEY_PGDN   },
        { "PageDown",   (uint8_t)UCAT_KEY_PGDN   },
        { "Click",      (uint8_t)UCAT_KEY_CLICK  },
        { "MouseLeft",  (uint8_t)UCAT_KEY_CLICK  },
        { "RClick",     (uint8_t)UCAT_KEY_RCLICK },
        { "MouseRight", (uint8_t)UCAT_KEY_RCLICK },
        { "Any",        (uint8_t)UCAT_KEY_ANY    },
        { "Plus",       (uint8_t)'+'             },
        { "Minus",      (uint8_t)'-'             },
        { "Comma",      (uint8_t)','             },
        { "Period",     (uint8_t)'.'             },
        { "Dot",        (uint8_t)'.'             },
        { "Slash",      (uint8_t)'/'             },
        { "Equal",      (uint8_t)'='             },
        { "Semi",       (uint8_t)';'             }
    };
    uint8_t matched_key = 0U;
    size_t ki;
    for (ki = 0; ki < sizeof(key_tbl) / sizeof(key_tbl[0]); ki++) {
        if (uc_strcasecmp_n(ks, klen, key_tbl[ki].name) == 0) {
            *out_key = key_tbl[ki].code;
            matched_key = 1U;
            break;
        }
    }
    if (!matched_key) {
        if (klen == 1U && ks[0] >= 33 && ks[0] <= 126) {
            char ch = ks[0];
            if (ch >= 'a' && ch <= 'z') ch = (char)(ch - 'a' + 'A');
            *out_key = (uint8_t)ch;
        } else {
            /* Numeric key code */
            uint16_t i;
            uint32_t v = 0;
            for (i = 0; i < klen; i++) {
                if (!uc_is_digit(ks[i])) {
                    return parse_error(p, UCAT_ERR_SYNTAX, kline, kcol, "Unknown key identifier in IUC()");
                }
                v = v * 10U + (uint32_t)(ks[i] - '0');
                if (v > 255U) {
                    return parse_error(p, UCAT_ERR_SYNTAX, kline, kcol, "Key code out of 0..255 range");
                }
            }
            *out_key = (uint8_t)v;
        }
    }

    return parser_advance(p);
}

/* Parse V(number) */
static ucat_err_t parse_v_literal(ucat_parser_t *p, ucat_num_t *out_val) {
    ucat_err_t err = parser_expect(p, TOK_KW_V, UCAT_ERR_SYNTAX, "Expected 'V'");
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after V");
    if (err != UCAT_OK) return err;

    int sign = 1;
    if (p->cur.type == TOK_MINUS) {
        sign = -1;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
    }
    if (p->cur.type != TOK_NUM) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected numeric literal inside V()");
    }
    *out_val = (sign < 0) ? -p->cur.num_val : p->cur.num_val;
    err = parser_advance(p);
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in V()");
    }
    return parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after value in V()");
}

static ucat_err_t parse_lvalue(ucat_parser_t *p, uint16_t depth, ucat_lval_t *out_lv, int *out_str_id) {
    ucat_err_t err;
    *out_str_id = -1;
    memset(out_lv, 0, sizeof(*out_lv));
    out_lv->const_iy = -1;
    if (p->cur.type == TOK_REG) {
        out_lv->kind = 0U;
        out_lv->id   = p->cur.sub;
        return parser_advance(p);
    }
    if (p->cur.type != TOK_IDENT) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected variable, array, or struct field");
    }
    char name[UCAT_MAX_NAME_LEN];
    uint16_t nl = p->cur.line, nc = p->cur.col;
    if (p->cur.len >= sizeof(name)) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Identifier too long");
    memcpy(name, p->cur.ptr, p->cur.len);
    name[p->cur.len] = '\0';
    err = parser_advance(p);
    if (err != UCAT_OK) return err;

    int sid = find_str_var(p, name, (uint16_t)strlen(name));
    if (sid >= 0 && p->cur.type != TOK_LBRACK && p->cur.type != TOK_DOT) {
        *out_str_id = sid;
        return UCAT_OK;
    }

    if (p->cur.type != TOK_LBRACK && p->cur.type != TOK_DOT) {
        int lid = find_active_local(p, name, (uint16_t)strlen(name));
        if (lid >= 0) {
            out_lv->kind = 1U;
            out_lv->id   = (uint8_t)lid;
            return UCAT_OK;
        }
        return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Unknown variable identifier");
    }

    int aid = find_array(p->prog, name, (uint16_t)strlen(name));
    if (aid < 0) return parse_error(p, UCAT_ERR_UNDEFINED_ARRAY, nl, nc, "Undeclared array or struct");
    out_lv->id = (uint8_t)aid;

    if (p->cur.type == TOK_LBRACK) {
        uint16_t lbl = p->cur.line, lbc = p->cur.col;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U));
        if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_COMMA) {
            out_lv->kind   = 3U;
            out_lv->has_iy = 1U;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
        } else {
            out_lv->kind = 2U;
        }
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lbl, lbc, "Unclosed '['");
        }
        err = parser_expect(p, TOK_RBRACK, UCAT_ERR_SYNTAX, "Expected ']'");
        if (err != UCAT_OK) return err;
    } else {
        /* bare struct.field -> index 0 */
        err = emit_u8(p, OP_PUSH_0);
        if (err != UCAT_OK) return err;
        out_lv->kind = 2U;
    }

    if (p->cur.type == TOK_DOT) {
        int8_t stid = p->ary_struct_id[aid];
        if (stid < 0 || (uint8_t)stid >= p->struct_count) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "'.field' requires #ARY ... as StructName");
        }
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type != TOK_IDENT) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected struct field name after '.'");
        }
        int fi = find_struct_field(&p->structs[(uint8_t)stid], p->cur.ptr, p->cur.len);
        if (fi < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown struct field");
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        out_lv->kind     = 3U;
        out_lv->const_iy = (int32_t)fi;
    }
    return UCAT_OK;
}

static ucat_err_t emit_load_lval(ucat_parser_t *p, const ucat_lval_t *lv) {
    ucat_err_t err;
    if (lv->kind == 0U) return emit_u8(p, (uint8_t)(OP_LOAD_N + lv->id));
    if (lv->kind == 1U) {
        err = emit_u8(p, OP_LOAD_LOCAL);
        return (err != UCAT_OK) ? err : emit_u8(p, lv->id);
    }
    if (lv->kind == 3U && lv->const_iy >= 0) {
        err = emit_push_num(p, (ucat_num_t)lv->const_iy);
        if (err != UCAT_OK) return err;
    }
    err = emit_u8(p, (lv->kind == 3U) ? OP_ARY_LOAD2D : OP_ARY_LOAD);
    return (err != UCAT_OK) ? err : emit_u8(p, lv->id);
}

static ucat_err_t emit_store_lval_after_idx_val(ucat_parser_t *p, const ucat_lval_t *lv) {
    ucat_err_t err;
    if (lv->kind == 0U) return emit_u8(p, (uint8_t)(OP_STORE_N + lv->id));
    if (lv->kind == 1U) {
        err = emit_u8(p, OP_STORE_LOCAL);
        return (err != UCAT_OK) ? err : emit_u8(p, lv->id);
    }
    err = emit_u8(p, (lv->kind == 3U) ? OP_ARY_STORE2D : OP_ARY_STORE);
    return (err != UCAT_OK) ? err : emit_u8(p, lv->id);
}

static int has_fmt_braces(const char *s, uint16_t len) {
    uint16_t i;
    for (i = 0; i < len; i++) {
        if (s[i] == '\\' && (uint16_t)(i + 1U) < len) {
            if (s[i + 1U] == '{') return 1;
            i++;
            continue;
        }
        if (s[i] == '{') {
            uint16_t k = (uint16_t)(i + 1U);
            while (k < len && uc_is_space(s[k])) k++;
            if ((k < len && s[k] == '"') || ((uint16_t)(k + 1U) < len && s[k] == '\\' && s[k + 1U] == '"')) {
                continue;
            }
            return 1;
        }
    }
    return 0;
}

static ucat_err_t emit_fmt_op(ucat_parser_t *p, uint8_t sub, uint8_t arg, uint16_t str_off) {
    ucat_err_t err = emit_u8(p, OP_FMT);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, sub);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, arg);
    if (err != UCAT_OK) return err;
    return emit_u16(p, str_off);
}

static ucat_err_t emit_fmt_string(
    ucat_parser_t *p, const char *raw, uint16_t raw_len, uint8_t unescape, uint16_t line, uint16_t col
) {
    char tmp[256];
    uint16_t ulen = 0U;
    if (unescape) {
        uint16_t i;
        for (i = 0; i < raw_len && ulen < sizeof(tmp) - 1U; i++) {
            if (raw[i] == '\\' && (uint16_t)(i + 1U) < raw_len) {
                char e = raw[++i];
                switch (e) {
                    case 'n': tmp[ulen++] = '\n'; break;
                    case 'r': tmp[ulen++] = '\r'; break;
                    case 't': tmp[ulen++] = '\t'; break;
                    case '\\': tmp[ulen++] = '\\'; break;
                    case '"': tmp[ulen++] = '"'; break;
                    case '{': tmp[ulen++] = '\x01'; break;
                    default: tmp[ulen++] = e; break;
                }
            } else {
                tmp[ulen++] = raw[i];
            }
        }
    } else {
        ulen = (raw_len < sizeof(tmp) - 1U) ? raw_len : (uint16_t)(sizeof(tmp) - 1U);
        if (ulen > 0U) memcpy(tmp, raw, ulen);
    }
    tmp[ulen] = '\0';

    ucat_err_t err = emit_fmt_op(p, 0U, 0U, 0U); /* clear fmt_buf */
    if (err != UCAT_OK) return err;

    char lit[256];
    uint16_t ll = 0U;
    uint16_t pos = 0U;
    while (pos < ulen) {
        char ch = tmp[pos];
        if (ch == '\x01') {
            if (ll < sizeof(lit) - 1U) lit[ll++] = '{';
            pos++;
            continue;
        }
        if (ch == '{' && (uint16_t)(pos + 1U) < ulen && tmp[pos + 1U] == '{') {
            if (ll < sizeof(lit) - 1U) lit[ll++] = '{';
            pos += 2U;
            continue;
        }
        if (ch == '{') {
            uint16_t k = (uint16_t)(pos + 1U);
            while (k < ulen && uc_is_space(tmp[k])) k++;
            if (k < ulen && tmp[k] == '"') {
                if (ll < sizeof(lit) - 1U) lit[ll++] = '{';
                pos++;
                continue;
            }
            if (ll > 0U) {
                uint16_t off = 0U;
                err = add_string(p, lit, ll, 0U, &off);
                if (err != UCAT_OK) return err;
                err = emit_fmt_op(p, 1U, 0U, off);
                if (err != UCAT_OK) return err;
                ll = 0U;
            }
            pos++;
            uint16_t es = pos;
            uint16_t bd = 1U;
            while (pos < ulen && bd > 0U) {
                if (tmp[pos] == '{') bd++;
                else if (tmp[pos] == '}') { bd--; if (bd == 0U) break; }
                pos++;
            }
            if (bd != 0U) {
                return parse_error(p, UCAT_ERR_SYNTAX, line, col, "Unclosed '{' in formatted string");
            }
            uint16_t ee = pos;
            pos++; /* skip '}' */
            while (es < ee && uc_is_space(tmp[es])) es++;
            while (ee > es && uc_is_space(tmp[ee - 1U])) ee--;
            uint16_t el = (uint16_t)(ee - es);
            if (el == 0U) {
                return parse_error(p, UCAT_ERR_SYNTAX, line, col, "Empty '{}' format placeholder");
            }
            int sid = find_str_var(p, tmp + es, el);
            if (sid >= 0) {
                err = emit_fmt_op(p, 3U, (uint8_t)sid, 0U);
                if (err != UCAT_OK) return err;
            } else {
                ucat_lexer_t sl = p->lex;
                ucat_token_t sc = p->cur, sn = p->next;
                uint8_t sh = p->has_next;
                lexer_init(&p->lex, tmp + es, el);
                p->lex.aliases     = p->aliases;
                p->lex.alias_count = p->alias_count;
                memcpy(p->lex.defines, sl.defines, sizeof(sl.defines));
                p->lex.define_count = sl.define_count;
                p->has_next        = 0;
                err = parser_advance(p);
                if (err != UCAT_OK) { p->lex = sl; p->cur = sc; p->next = sn; p->has_next = sh; return err; }
                err = parse_expr(p, 0, 1U);
                if (err != UCAT_OK) { p->lex = sl; p->cur = sc; p->next = sn; p->has_next = sh; return err; }
                if (p->cur.type != TOK_EOF) {
                    p->lex = sl; p->cur = sc; p->next = sn; p->has_next = sh;
                    return parse_error(p, UCAT_ERR_SYNTAX, line, col, "Invalid expression inside '{...}'");
                }
                p->lex = sl; p->cur = sc; p->next = sn; p->has_next = sh;
                err = emit_fmt_op(p, 2U, 0U, 0U);
                if (err != UCAT_OK) return err;
            }
            continue;
        }
        if (ch == '}' && (uint16_t)(pos + 1U) < ulen && tmp[pos + 1U] == '}') {
            if (ll < sizeof(lit) - 1U) lit[ll++] = '}';
            pos += 2U;
            continue;
        }
        if (ll < sizeof(lit) - 1U) lit[ll++] = ch;
        pos++;
    }
    if (ll > 0U) {
        uint16_t off = 0U;
        err = add_string(p, lit, ll, 0U, &off);
        if (err != UCAT_OK) return err;
        err = emit_fmt_op(p, 1U, 0U, off);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_str_ident(ucat_parser_t *p, uint8_t *out_sid) {
    if (p->cur.type != TOK_IDENT) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected #STR string variable");
    }
    int sid = find_str_var(p, p->cur.ptr, p->cur.len);
    if (sid < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Undeclared #STR variable");
    *out_sid = (uint8_t)sid;
    return parser_advance(p);
}

static ucat_err_t parse_str_or_fmt_arg(ucat_parser_t *p, uint8_t *out_sid) {
    if (p->cur.type == TOK_IDENT) {
        int sid = find_str_var(p, p->cur.ptr, p->cur.len);
        if (sid >= 0) {
            *out_sid = (uint8_t)sid;
            return parser_advance(p);
        }
    }
    if (p->cur.type == TOK_STRING) {
        uint16_t sl = p->cur.line, sc = p->cur.col;
        ucat_err_t err = emit_fmt_string(p, p->cur.ptr, p->cur.len, 1U, sl, sc);
        if (err != UCAT_OK) return err;
        *out_sid = 0xFFU;
        return parser_advance(p);
    }
    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected string literal or #STR variable");
}

static ucat_err_t parse_ary_ident(ucat_parser_t *p, uint8_t *out_aid) {
    if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected #ARY identifier");
    int aid = find_array(p->prog, p->cur.ptr, p->cur.len);
    if (aid < 0) return parse_err_cur(p, UCAT_ERR_UNDEFINED_ARRAY, "Undeclared array");
    *out_aid = (uint8_t)aid;
    return parser_advance(p);
}

static ucat_err_t parse_jump_target_opt(ucat_parser_t *p, uint8_t is_uwc, uint8_t expr_call);

static ucat_err_t parse_v7_call_expr(ucat_parser_t *p, uint16_t depth) {
    ucat_tok_type_t tok = p->cur.type;
    ucat_err_t err;

    /* 0-arg directives usable with or without () */
    if (tok == TOK_DIR_DT || tok == TOK_DIR_ARGC) {
        uint8_t sub = (tok == TOK_DIR_DT) ? 12U : 14U;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_LPAREN) {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
            if (err != UCAT_OK) return err;
        }
        err = emit_u8(p, OP_SYS_IO);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, sub);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, 0U);
        return (err != UCAT_OK) ? err : emit_u8(p, 0U);
    }

    /* Unary keyword expressions (parentheses optional like Si(x)) */
    if (tok == TOK_KW_NOT || tok == TOK_KW_BNT ||
        tok == TOK_KW_AS || tok == TOK_KW_AC || tok == TOK_KW_AT ||
        tok == TOK_KW_LN || tok == TOK_KW_LG || tok == TOK_KW_EX ||
        tok == TOK_KW_RND || tok == TOK_KW_CEL || tok == TOK_KW_SGN) {
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_LPAREN) {
            uint16_t ll = p->cur.line, lc = p->cur.col;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
            if (err != UCAT_OK) return err;
        } else {
            err = parse_primary(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
        }
        if (tok == TOK_KW_NOT) return emit_u8(p, OP_NOT);
        if (tok == TOK_KW_BNT) {
            err = emit_u8(p, OP_BITWISE);
            return (err != UCAT_OK) ? err : emit_u8(p, 6U);
        }
        uint8_t msub = 1U;
        if (tok == TOK_KW_AC) msub = 2U;
        else if (tok == TOK_KW_AT) msub = 3U;
        else if (tok == TOK_KW_LN) msub = 5U;
        else if (tok == TOK_KW_LG) msub = 6U;
        else if (tok == TOK_KW_EX) msub = 7U;
        else if (tok == TOK_KW_RND) msub = 8U;
        else if (tok == TOK_KW_CEL) msub = 9U;
        else if (tok == TOK_KW_SGN) msub = 10U;
        err = emit_u8(p, OP_MATH_EXT);
        return (err != UCAT_OK) ? err : emit_u8(p, msub);
    }

    /* All remaining calls require '(' ... ')' */
    err = parser_advance(p);
    if (err != UCAT_OK) return err;
    uint16_t ll = p->cur.line, lc = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '('");
    if (err != UCAT_OK) return err;

    /* 2-3 arg math extensions */
    if (tok == TOK_KW_PW || tok == TOK_KW_AT2 || tok == TOK_KW_MIN ||
        tok == TOK_KW_MAX || tok == TOK_KW_CLP || tok == TOK_KW_LRP) {
        uint8_t nreq = (tok == TOK_KW_CLP || tok == TOK_KW_LRP) ? 3U : 2U;
        uint8_t ai;
        for (ai = 0; ai < nreq; ai++) {
            if (ai > 0U) {
                err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','");
                if (err != UCAT_OK) return err;
            }
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
        }
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
        if (err != UCAT_OK) return err;
        uint8_t msub = 0U;
        if (tok == TOK_KW_AT2) msub = 4U;
        else if (tok == TOK_KW_MIN) msub = 11U;
        else if (tok == TOK_KW_MAX) msub = 12U;
        else if (tok == TOK_KW_CLP) msub = 13U;
        else if (tok == TOK_KW_LRP) msub = 14U;
        err = emit_u8(p, OP_MATH_EXT);
        return (err != UCAT_OK) ? err : emit_u8(p, msub);
    }

    /* String operations */
    if (tok == TOK_KW_STRCAT || tok == TOK_KW_STRLEN || tok == TOK_KW_SUBSTR ||
        tok == TOK_KW_STRFIND || tok == TOK_KW_STRCMP || tok == TOK_KW_CHR ||
        tok == TOK_KW_ORD || tok == TOK_KW_TOSTR || tok == TOK_KW_TONUM ||
        tok == TOK_KW_FMT || tok == TOK_KW_INPUT) {
        uint8_t a_sid = 0U, b_sid = 0U;
        err = parse_str_ident(p, &a_sid);
        if (err != UCAT_OK) return err;
        uint8_t sub = 2U;
        if (tok == TOK_KW_STRCAT) {
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' in STRCAT");
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_STRING && !has_fmt_braces(p->cur.ptr, p->cur.len)) {
                uint16_t off = 0U;
                err = add_string(p, p->cur.ptr, p->cur.len, 1U, &off);
                if (err != UCAT_OK) return err;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
                if (err != UCAT_OK) return err;
                err = emit_u8(p, OP_STR_LIT); if (err != UCAT_OK) return err;
                err = emit_u8(p, 1U); if (err != UCAT_OK) return err;
                err = emit_u8(p, a_sid); if (err != UCAT_OK) return err;
                return emit_u16(p, off);
            }
            err = parse_str_or_fmt_arg(p, &b_sid);
            if (err != UCAT_OK) return err;
            sub = 1U;
        } else if (tok == TOK_KW_STRLEN) {
            sub = 2U;
        } else if (tok == TOK_KW_SUBSTR) {
            sub = 3U;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_str_ident(p, &b_sid); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        } else if (tok == TOK_KW_STRFIND || tok == TOK_KW_STRCMP) {
            sub = (tok == TOK_KW_STRFIND) ? 4U : 5U;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_str_or_fmt_arg(p, &b_sid); if (err != UCAT_OK) return err;
        } else if (tok == TOK_KW_CHR || tok == TOK_KW_ORD || tok == TOK_KW_TOSTR) {
            sub = (tok == TOK_KW_CHR) ? 6U : ((tok == TOK_KW_ORD) ? 7U : 8U);
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        } else if (tok == TOK_KW_TONUM) {
            sub = 9U;
        } else if (tok == TOK_KW_FMT) {
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            if (p->cur.type != TOK_STRING) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected format string");
            err = emit_fmt_string(p, p->cur.ptr, p->cur.len, 1U, p->cur.line, p->cur.col);
            if (err != UCAT_OK) return err;
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'"); if (err != UCAT_OK) return err;
            return emit_fmt_op(p, 6U, a_sid, 0U);
        } else { /* TOK_KW_INPUT */
            sub = 12U;
            if (p->cur.type == TOK_COMMA) {
                err = parser_advance(p); if (err != UCAT_OK) return err;
                err = parse_str_or_fmt_arg(p, &b_sid); if (err != UCAT_OK) return err;
                err = emit_u8(p, OP_STR_OP); if (err != UCAT_OK) return err;
                err = emit_u8(p, 13U); if (err != UCAT_OK) return err; /* prompt arg in b_sid/fmt */
                err = emit_u8(p, a_sid); if (err != UCAT_OK) return err;
                err = emit_u8(p, b_sid); if (err != UCAT_OK) return err;
                if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
                return parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
            }
        }
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_STR_OP); if (err != UCAT_OK) return err;
        err = emit_u8(p, sub); if (err != UCAT_OK) return err;
        err = emit_u8(p, a_sid); if (err != UCAT_OK) return err;
        return emit_u8(p, b_sid);
    }

    /* Bulk array utilities */
    if (tok == TOK_KW_FILL || tok == TOK_KW_COPY || tok == TOK_KW_LENGTH ||
        tok == TOK_KW_FIND || tok == TOK_KW_SORT) {
        uint8_t aid0 = 0U, aid1 = 0U, sub = 0U;
        if (tok == TOK_KW_LENGTH && p->cur.type == TOK_IDENT && find_str_var(p, p->cur.ptr, p->cur.len) >= 0) {
            err = parse_str_ident(p, &aid0); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'"); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_STR_OP); if (err != UCAT_OK) return err;
            err = emit_u8(p, 2U); if (err != UCAT_OK) return err;
            err = emit_u8(p, aid0); if (err != UCAT_OK) return err;
            return emit_u8(p, 0U);
        }
        err = parse_ary_ident(p, &aid0); if (err != UCAT_OK) return err;
        if (tok == TOK_KW_FILL) {
            sub = 0U;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        } else if (tok == TOK_KW_COPY) {
            sub = 1U;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_ary_ident(p, &aid1); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        } else if (tok == TOK_KW_LENGTH) {
            sub = 2U;
        } else if (tok == TOK_KW_FIND) {
            sub = 3U;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        } else {
            sub = 4U;
        }
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'"); if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_ARY_UTIL); if (err != UCAT_OK) return err;
        err = emit_u8(p, sub); if (err != UCAT_OK) return err;
        err = emit_u8(p, aid0); if (err != UCAT_OK) return err;
        return emit_u8(p, aid1);
    }

    /* OP_SYS_IO directives: Files, Pack/Unpack, TCP/HTTP/JSON, Timers, Clock, Argv, Throw */
    uint8_t ssub = 0U, arg0 = 0U, arg1 = 0U;
    if (tok == TOK_DIR_FOPEN) {
        ssub = 0U;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_str_or_fmt_arg(p, &arg0); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_STRING && p->cur.len > 0U) {
            char m0 = p->cur.ptr[0];
            uint8_t plus = (p->cur.len > 1U && (p->cur.ptr[1] == '+' || (p->cur.len > 2U && p->cur.ptr[2] == '+'))) ? 1U : 0U;
            uint8_t bin = (p->cur.len > 1U && p->cur.ptr[1] == 'b') ? 4U : 0U;
            if (m0 == 'w') arg1 = (uint8_t)(1U + bin);
            else if (m0 == 'a') arg1 = (uint8_t)(2U + bin);
            else arg1 = (uint8_t)((plus ? 3U : 0U) + bin);
            err = parser_advance(p); if (err != UCAT_OK) return err;
        } else {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected file mode string (\"r\",\"w\",\"a\",\"rb\",\"wb\")");
        }
    } else if (tok == TOK_DIR_FREAD || tok == TOK_DIR_FWRITE) {
        ssub = (tok == TOK_DIR_FREAD) ? 1U : 2U;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_IDENT && find_str_var(p, p->cur.ptr, p->cur.len) >= 0) {
            err = parse_str_ident(p, &arg0); if (err != UCAT_OK) return err;
            arg1 = 1U;
        } else {
            err = parse_ary_ident(p, &arg0); if (err != UCAT_OK) return err;
            arg1 = 0U;
        }
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_FCLOSE || tok == TOK_DIR_CLOCK || tok == TOK_DIR_THROW) {
        ssub = (tok == TOK_DIR_FCLOSE) ? 3U : ((tok == TOK_DIR_CLOCK) ? 13U : 16U);
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_FEXISTS || tok == TOK_DIR_FDELETE) {
        ssub = (tok == TOK_DIR_FEXISTS) ? 4U : 5U;
        err = parse_str_or_fmt_arg(p, &arg0); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_PACK8 || tok == TOK_DIR_PACK16 || tok == TOK_DIR_PACK32) {
        ssub = 6U;
        arg1 = (tok == TOK_DIR_PACK8) ? 1U : ((tok == TOK_DIR_PACK16) ? 2U : 4U);
        err = parse_ary_ident(p, &arg0); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_UNPACK8 || tok == TOK_DIR_UNPACK16 || tok == TOK_DIR_UNPACK32) {
        ssub = 7U;
        arg1 = (tok == TOK_DIR_UNPACK8) ? 1U : ((tok == TOK_DIR_UNPACK16) ? 2U : 4U);
        err = parse_ary_ident(p, &arg0); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_TCP) {
        ssub = 8U;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_IDENT && find_str_var(p, p->cur.ptr, p->cur.len) >= 0) {
            err = parse_str_ident(p, &arg0); if (err != UCAT_OK) return err;
            arg1 = 1U;
        } else {
            err = parse_ary_ident(p, &arg0); if (err != UCAT_OK) return err;
            arg1 = 0U;
        }
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_HTTP) {
        ssub = 9U;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_str_or_fmt_arg(p, &arg0); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_str_ident(p, &arg1); if (err != UCAT_OK) return err;
    } else if (tok == TOK_DIR_JSON) {
        ssub = 10U;
        err = parse_str_ident(p, &arg0); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        uint8_t ksid = 0xFFU;
        err = parse_str_or_fmt_arg(p, &ksid); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_str_ident(p, &arg1); if (err != UCAT_OK) return err;
        if (ksid != 0xFFU) {
            /* Move string var into fmt_buf before OP_SYS_IO JSON lookup */
            err = emit_fmt_op(p, 0U, 0U, 0U); if (err != UCAT_OK) return err;
            err = emit_fmt_op(p, 3U, ksid, 0U); if (err != UCAT_OK) return err;
        }
    } else if (tok == TOK_DIR_EVERY || tok == TOK_DIR_STOPTIMER) {
        ssub = 11U;
        arg1 = (tok == TOK_DIR_EVERY) ? 0U : 1U;
        if (tok == TOK_DIR_EVERY) {
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        }
        if (p->cur.type == TOK_KW_J) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            char lname[UCAT_MAX_NAME_LEN];
            uint16_t lnl = 0, lnc = 0;
            err = parse_paren_ident(p, lname, sizeof(lname), &lnl, &lnc); if (err != UCAT_OK) return err;
            if (p->emit) {
                int lid = find_label(p->prog, lname, (uint16_t)strlen(lname));
                if (lid < 0) return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, lnl, lnc, "Undefined timer label");
                arg0 = (uint8_t)lid;
            }
        } else if (p->cur.type == TOK_IDENT) {
            int lid = p->emit ? find_label(p->prog, p->cur.ptr, p->cur.len) : 0;
            if (p->emit && lid < 0) return parse_err_cur(p, UCAT_ERR_UNDEFINED_LABEL, "Undefined timer label");
            arg0 = (uint8_t)lid;
            err = parser_advance(p); if (err != UCAT_OK) return err;
        } else {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected timer @label name");
        }
    } else { /* TOK_DIR_ARGV */
        ssub = 15U;
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ','"); if (err != UCAT_OK) return err;
        err = parse_str_ident(p, &arg0); if (err != UCAT_OK) return err;
    }

    if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '('");
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'"); if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_SYS_IO); if (err != UCAT_OK) return err;
    err = emit_u8(p, ssub); if (err != UCAT_OK) return err;
    err = emit_u8(p, arg0); if (err != UCAT_OK) return err;
    return emit_u8(p, arg1);
}

/* Parse primary expression */
static ucat_err_t parse_primary(ucat_parser_t *p, uint16_t depth) {
    if (depth >= UCAT_MAX_NESTING) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Expression nesting depth exceeded");
    }

    switch (p->cur.type) {
        case TOK_KW_V: {
            ucat_num_t val = 0.0f;
            ucat_err_t err = parse_v_literal(p, &val);
            if (err != UCAT_OK) return err;
            return emit_push_num(p, val);
        }

        case TOK_NUM: {
            ucat_num_t val = p->cur.num_val;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_push_num(p, val);
        }

        case TOK_REG: {
            uint8_t reg = p->cur.sub;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_u8(p, (uint8_t)(OP_LOAD_N + reg));
        }

        case TOK_IDENT: {
            /* Frame local parameter, enum.member, struct/array read */
            char name[UCAT_MAX_NAME_LEN];
            uint16_t nline = p->cur.line;
            uint16_t ncol  = p->cur.col;
            if (p->cur.len >= sizeof(name)) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "Identifier too long");
            }
            memcpy(name, p->cur.ptr, p->cur.len);
            name[p->cur.len] = '\0';
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;

            if (p->cur.type == TOK_DOT) {
                err = parser_advance(p); /* consume '.' */
                if (err != UCAT_OK) return err;
                if (p->cur.type != TOK_IDENT) {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected member name after '.'");
                }
                ucat_num_t ev = 0.0f;
                int eres = find_enum_val(p, name, (uint16_t)strlen(name), p->cur.ptr, p->cur.len, &ev);
                if (eres == 1) {
                    err = parser_advance(p);
                    return (err != UCAT_OK) ? err : emit_push_num(p, ev);
                }
                if (eres < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown #ENUM member");
                int aid = find_array(p->prog, name, (uint16_t)strlen(name));
                if (aid >= 0 && p->ary_struct_id[aid] >= 0) {
                    int fi = find_struct_field(&p->structs[(uint8_t)p->ary_struct_id[aid]], p->cur.ptr, p->cur.len);
                    if (fi < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown struct field");
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_PUSH_0); if (err != UCAT_OK) return err;
                    err = emit_push_num(p, (ucat_num_t)fi); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_ARY_LOAD2D); if (err != UCAT_OK) return err;
                    return emit_u8(p, (uint8_t)aid);
                }
                return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Unknown struct or enum prefix before '.'");
            }

            if (p->cur.type != TOK_LBRACK) {
                int loc_id = find_active_local(p, name, (uint16_t)strlen(name));
                if (loc_id >= 0) {
                    err = emit_u8(p, OP_LOAD_LOCAL);
                    if (err != UCAT_OK) return err;
                    return emit_u8(p, (uint8_t)loc_id);
                }
                ucat_num_t ev = 0.0f;
                if (find_unqual_enum(p, name, (uint16_t)strlen(name), &ev)) {
                    return emit_push_num(p, ev);
                }
                return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Unknown identifier in expression");
            }
            int ary_id = find_array(p->prog, name, (uint16_t)strlen(name));
            if (ary_id < 0) {
                return parse_error(p, UCAT_ERR_UNDEFINED_ARRAY, nline, ncol, "Undeclared array");
            }
            uint16_t lb_line = p->cur.line;
            uint16_t lb_col  = p->cur.col;
            err = parser_advance(p); /* consume '[' */
            if (err != UCAT_OK) return err;

            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;

            uint8_t is_2d = 0;
            if (p->cur.type == TOK_COMMA) {
                is_2d = 1;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
            }
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lb_line, lb_col, "Unclosed '[' in array access");
            }
            err = parser_expect(p, TOK_RBRACK, UCAT_ERR_SYNTAX, "Expected ']' after array index");
            if (err != UCAT_OK) return err;

            if (p->cur.type == TOK_DOT) {
                int8_t stid = p->ary_struct_id[ary_id];
                if (is_2d || stid < 0 || (uint8_t)stid >= p->struct_count) {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "'.field' requires #ARY ... as StructName");
                }
                err = parser_advance(p); if (err != UCAT_OK) return err;
                if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected field name");
                int fi = find_struct_field(&p->structs[(uint8_t)stid], p->cur.ptr, p->cur.len);
                if (fi < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown struct field");
                err = parser_advance(p); if (err != UCAT_OK) return err;
                err = emit_push_num(p, (ucat_num_t)fi); if (err != UCAT_OK) return err;
                is_2d = 1U;
            }

            err = emit_u8(p, is_2d ? OP_ARY_LOAD2D : OP_ARY_LOAD);
            if (err != UCAT_OK) return err;
            return emit_u8(p, (uint8_t)ary_id);
        }

        case TOK_KW_J:
            return parse_jump_target_opt(p, 0, 1U);

        case TOK_KW_NOT: case TOK_KW_BNT:
        case TOK_KW_PW: case TOK_KW_AS: case TOK_KW_AC: case TOK_KW_AT: case TOK_KW_AT2:
        case TOK_KW_LN: case TOK_KW_LG: case TOK_KW_EX:
        case TOK_KW_RND: case TOK_KW_CEL: case TOK_KW_SGN:
        case TOK_KW_MIN: case TOK_KW_MAX: case TOK_KW_CLP: case TOK_KW_LRP:
        case TOK_KW_STRCAT: case TOK_KW_STRLEN: case TOK_KW_SUBSTR:
        case TOK_KW_STRFIND: case TOK_KW_STRCMP: case TOK_KW_CHR: case TOK_KW_ORD:
        case TOK_KW_TOSTR: case TOK_KW_TONUM: case TOK_KW_FMT: case TOK_KW_INPUT:
        case TOK_KW_FILL: case TOK_KW_COPY: case TOK_KW_LENGTH: case TOK_KW_FIND: case TOK_KW_SORT:
        case TOK_DIR_FOPEN: case TOK_DIR_FREAD: case TOK_DIR_FWRITE: case TOK_DIR_FCLOSE:
        case TOK_DIR_FEXISTS: case TOK_DIR_FDELETE:
        case TOK_DIR_PACK8: case TOK_DIR_PACK16: case TOK_DIR_PACK32:
        case TOK_DIR_UNPACK8: case TOK_DIR_UNPACK16: case TOK_DIR_UNPACK32:
        case TOK_DIR_TCP: case TOK_DIR_HTTP: case TOK_DIR_JSON:
        case TOK_DIR_EVERY: case TOK_DIR_STOPTIMER: case TOK_DIR_DT:
        case TOK_DIR_CLOCK: case TOK_DIR_ARGC: case TOK_DIR_ARGV: case TOK_DIR_THROW:
            return parse_v7_call_expr(p, depth);

        case TOK_KW_IUC: {
            uint8_t key = 0;
            ucat_err_t err = parse_iuc_key(p, &key);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_KEY);
            if (err != UCAT_OK) return err;
            return emit_u8(p, key);
        }

        case TOK_KW_SI:
        case TOK_KW_CO:
        case TOK_KW_TA:
        case TOK_KW_SQ:
        case TOK_KW_FL:
        case TOK_KW_AB:
        case TOK_KW_I:
        case TOK_KW_R: {
            /* Unary prefix math: Si(x), Co(x), Ta(x), Sq(x), Fl(x), Ab(x), I(x), R(x) */
            ucat_tok_type_t kw = p->cur.type;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_LPAREN) {
                uint16_t lp_line = p->cur.line;
                uint16_t lp_col  = p->cur.col;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
                if (p->cur.type == TOK_EOF) {
                    return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in math call");
                }
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after math argument");
                if (err != UCAT_OK) return err;
            } else {
                err = parse_primary(p, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
            }
            switch (kw) {
                case TOK_KW_SI: return emit_u8(p, OP_SIN);
                case TOK_KW_CO: return emit_u8(p, OP_COS);
                case TOK_KW_TA: return emit_u8(p, OP_TAN);
                case TOK_KW_SQ:
                case TOK_KW_R:  return emit_u8(p, OP_SQRT);
                case TOK_KW_FL: return emit_u8(p, OP_FLOOR);
                case TOK_KW_AB: return emit_u8(p, OP_ABS);
                case TOK_KW_I:  return emit_u8(p, OP_TO_INT);
                default:        return UCAT_ERR_SYNTAX;
            }
        }

        case TOK_DIR_QMUL:
        case TOK_DIR_QDIV:
        case TOK_DIR_IMUL:
        case TOK_DIR_IDIV: {
            uint8_t op = OP_QMUL;
            if (p->cur.type == TOK_DIR_QDIV) op = OP_QDIV;
            else if (p->cur.type == TOK_DIR_IMUL) op = OP_IMUL;
            else if (p->cur.type == TOK_DIR_IDIV) op = OP_IDIV;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after fixed/int op");
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in fixed/int op");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' between arguments");
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in fixed/int op");
            }
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after fixed/int op");
            if (err != UCAT_OK) return err;
            return emit_u8(p, op);
        }

        case TOK_DIR_RAND: {
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #rand");
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_RPAREN) {
                err = emit_u8(p, OP_PUSH_0);
                if (err != UCAT_OK) return err;
            } else {
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
            }
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #rand");
            }
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #rand()");
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_RAND);
        }

        case TOK_DIR_TIME:
        case TOK_DIR_MOUSEX:
        case TOK_DIR_MOUSEY:
        case TOK_DIR_LASTKEY: {
            uint8_t kind = 0U;
            if (p->cur.type == TOK_DIR_MOUSEX) kind = 1U;
            else if (p->cur.type == TOK_DIR_MOUSEY) kind = 2U;
            else if (p->cur.type == TOK_DIR_LASTKEY) kind = 3U;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_LPAREN) {
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')'");
                if (err != UCAT_OK) return err;
            }
            err = emit_u8(p, OP_INPUT_VAL);
            if (err != UCAT_OK) return err;
            return emit_u8(p, kind);
        }

        case TOK_MINUS: {
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_primary(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_NEG);
        }

        case TOK_LPAREN: {
            uint16_t lp_line = p->cur.line;
            uint16_t lp_col  = p->cur.col;
            ucat_err_t err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '('");
            }
            return parser_expect(p, TOK_RPAREN, UCAT_ERR_UNCLOSED_PAREN, "Expected matching ')'");
        }

        default:
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected operand in expression");
    }
}

/* Shared tail helpers for expressions (used both after parse_primary and array reads) */
static ucat_err_t parse_mul_tail(ucat_parser_t *p, uint16_t depth) {
    while (p->cur.type == TOK_KW_M || p->cur.type == TOK_KW_R || p->cur.type == TOK_KW_MO) {
        uint8_t op = OP_MUL;
        if (p->cur.type == TOK_KW_R) op = OP_DIV;
        else if (p->cur.type == TOK_KW_MO) op = OP_MOD;
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, op);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_add_tail(ucat_parser_t *p, uint16_t depth) {
    while (p->cur.type == TOK_KW_W || p->cur.type == TOK_KW_A) {
        uint8_t op = (p->cur.type == TOK_KW_W) ? OP_ADD : OP_SUB;
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, op);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_shift_tail(ucat_parser_t *p, uint16_t depth) {
    while (p->cur.type == TOK_KW_SHL || p->cur.type == TOK_KW_SHR) {
        uint8_t sub = (p->cur.type == TOK_KW_SHL) ? 4U : 5U;
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_add_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_BITWISE);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, sub);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_bit_tail(ucat_parser_t *p, uint16_t depth) {
    while (p->cur.type == TOK_KW_BIT_AND || p->cur.type == TOK_KW_BIT_OR ||
           p->cur.type == TOK_KW_BIT_NOR || p->cur.type == TOK_KW_BIT_XOR) {
        uint8_t sub = 0U;
        if (p->cur.type == TOK_KW_BIT_OR) sub = 1U;
        else if (p->cur.type == TOK_KW_BIT_NOR) sub = 2U;
        else if (p->cur.type == TOK_KW_BIT_XOR) sub = 3U;
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_add_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_shift_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_BITWISE);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, sub);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_cmp_tail(ucat_parser_t *p, uint8_t stmt_top, uint16_t depth) {
    uint8_t had_cmp = 0;
    while (p->cur.type == TOK_KW_E || p->cur.type == TOK_KW_NE ||
           p->cur.type == TOK_KW_ST || p->cur.type == TOK_KW_BT) {
        if (stmt_top && p->cur.type == TOK_KW_E) {
            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type == TOK_KW_J) {
                break;
            }
            if (nxt.type == TOK_LPAREN && (had_cmp || is_cond_block_paren(p))) {
                break;
            }
        }
        uint8_t op = OP_EQ;
        if (p->cur.type == TOK_KW_NE) op = OP_NEQ;
        else if (p->cur.type == TOK_KW_ST) op = OP_LT;
        else if (p->cur.type == TOK_KW_BT) op = OP_GT;

        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_add_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_shift_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_bit_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, op);
        if (err != UCAT_OK) return err;
        had_cmp = 1;
    }
    return UCAT_OK;
}

static ucat_err_t parse_and_tail(ucat_parser_t *p, uint8_t stmt_top, uint16_t depth) {
    while (p->cur.type == TOK_KW_AN) {
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_add_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_shift_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_bit_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_cmp_tail(p, stmt_top, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_AND);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_or_tail(ucat_parser_t *p, uint8_t stmt_top, uint16_t depth) {
    while (p->cur.type == TOK_KW_OR) {
        ucat_err_t err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parse_primary(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_mul_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_add_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_shift_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_bit_tail(p, depth);
        if (err != UCAT_OK) return err;
        err = parse_cmp_tail(p, stmt_top, depth);
        if (err != UCAT_OK) return err;
        err = parse_and_tail(p, stmt_top, depth);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_OR);
        if (err != UCAT_OK) return err;
    }
    return UCAT_OK;
}

static ucat_err_t parse_expr(ucat_parser_t *p, uint8_t stmt_top, uint16_t depth) {
    ucat_err_t err = parse_primary(p, depth);
    if (err != UCAT_OK) return err;
    err = parse_mul_tail(p, depth);
    if (err != UCAT_OK) return err;
    err = parse_add_tail(p, depth);
    if (err != UCAT_OK) return err;
    err = parse_shift_tail(p, depth);
    if (err != UCAT_OK) return err;
    err = parse_bit_tail(p, depth);
    if (err != UCAT_OK) return err;
    err = parse_cmp_tail(p, stmt_top, depth);
    if (err != UCAT_OK) return err;
    err = parse_and_tail(p, stmt_top, depth);
    if (err != UCAT_OK) return err;
    return parse_or_tail(p, stmt_top, depth);
}

/* Parse jump/call emit for J(name), J(name(arg0, ...)), or UWC(ms) E J(name) */
static ucat_err_t parse_jump_target_opt(ucat_parser_t *p, uint8_t is_uwc, uint8_t expr_call) {
    ucat_err_t err = parser_expect(p, TOK_KW_J, UCAT_ERR_SYNTAX, "Expected 'J'");
    if (err != UCAT_OK) return err;

    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after J");
    }

    uint16_t start_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t start_line = p->cur.line;
    uint16_t start_col  = (uint16_t)(p->cur.col + p->cur.len);
    parser_rewind(p, start_pos, start_line, start_col);

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    if (p->lex.pos < p->lex.len && lexer_peek(&p->lex) == '@') {
        (void)lexer_advance(&p->lex);
    }
    uint16_t nline = p->lex.line, ncol = p->lex.col;
    uint16_t name_start = p->lex.pos;
    while (p->lex.pos < p->lex.len && uc_is_ident_cont(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t name_len = (uint16_t)(p->lex.pos - name_start);
    if (name_len == 0U) {
        return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Expected target label in J()");
    }
    if (name_len >= UCAT_MAX_NAME_LEN) {
        return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Label name too long in J()");
    }
    char name[UCAT_MAX_NAME_LEN];
    memcpy(name, p->lex.src + name_start, name_len);
    name[name_len] = '\0';

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    if (p->lex.pos >= p->lex.len) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, start_line, start_col, "Unclosed '(' in J()");
    }

    uint8_t arg_count = 0U;
    if (lexer_peek(&p->lex) == '(') {
        uint16_t ap_line = p->lex.line, ap_col = p->lex.col;
        (void)lexer_advance(&p->lex); /* consume inner '(' */
        err = parser_advance(p);
        if (err != UCAT_OK) return err;

        if (p->cur.type != TOK_RPAREN) {
            for (;;) {
                if (arg_count >= UCAT_MAX_FUNC_ARGS) {
                    return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many arguments in J(func(...))");
                }
                err = parse_expr(p, 0, 0);
                if (err != UCAT_OK) return err;
                arg_count++;
                if (p->cur.type == TOK_COMMA) {
                    err = parser_advance(p);
                    if (err != UCAT_OK) return err;
                } else {
                    break;
                }
            }
        }
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ap_line, ap_col, "Unclosed '(' in J(func(...))");
        }
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after call arguments");
        if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, start_line, start_col, "Unclosed '(' in J()");
        }
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected closing ')' of J()");
        if (err != UCAT_OK) return err;
    } else if (lexer_peek(&p->lex) == ')') {
        (void)lexer_advance(&p->lex);
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
    } else {
        return parse_error(p, UCAT_ERR_SYNTAX, p->lex.line, p->lex.col, "Expected '(' or ')' in J()");
    }

    if (p->emit) {
        int lid = find_label(p->prog, name, (uint16_t)strlen(name));
        if (lid < 0) {
            return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nline, ncol, "Undefined label in J()");
        }

        const ucat_label_info_t *lbl = &p->prog->labels[lid];
        if (arg_count != lbl->argc) {
            return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Argument count mismatch in J(func(...))");
        }
        if ((arg_count > 0U || expr_call) && (!lbl->is_func || is_uwc)) {
            return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Parameterized/expression calls require @name ... @end");
        }
        uint8_t op;
        if (is_uwc) {
            op = lbl->is_func ? OP_UWC_CALL : OP_UWC_JMP;
        } else {
            op = lbl->is_func ? OP_CALL : OP_JMP;
        }

        err = emit_u8(p, op);
        if (err != UCAT_OK) return err;

        uint16_t patch_pc = p->prog->code_len;
        if (lbl->start_pc != UCAT_INVALID_PC) {
            err = emit_u16(p, lbl->start_pc);
        } else {
            err = emit_u16(p, 0x0000U);
            if (err == UCAT_OK) err = add_patch(p, patch_pc, (uint8_t)lid);
        }
        if (err != UCAT_OK) return err;
    }
    if (expr_call) {
        return emit_u8(p, OP_PUSH_RET);
    }
    return UCAT_OK;
}

static ucat_err_t parse_jump_target(ucat_parser_t *p, uint8_t is_uwc) {
    return parse_jump_target_opt(p, is_uwc, 0U);
}

/* Shared body parser for #screen / #screenti83 / #screenpc / single-arg #w */
static ucat_err_t parse_screen_body(
    ucat_parser_t *p, uint8_t target, uint8_t is_w, uint16_t lp_line, uint16_t lp_col
) {
    ucat_err_t err;

    if (!is_w && target != 3U) {
        err = emit_u8(p, OP_SCREEN_TARGET);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, target);
        if (err != UCAT_OK) return err;
    }

    while (p->lex.pos < p->lex.len && (lexer_peek(&p->lex) == ' ' || lexer_peek(&p->lex) == '\t')) {
        (void)lexer_advance(&p->lex);
    }

    /* Quoted string literal inside E("...") or #w("...") */
    if (p->lex.pos < p->lex.len && lexer_peek(&p->lex) == '"') {
        uint16_t q_line = p->lex.line;
        uint16_t q_col  = p->lex.col;
        (void)lexer_advance(&p->lex);
        uint16_t str_start = p->lex.pos;
        uint8_t closed = 0;
        while (p->lex.pos < p->lex.len) {
            char sc = lexer_advance(&p->lex);
            if (sc == '\\' && p->lex.pos < p->lex.len) {
                (void)lexer_advance(&p->lex);
                continue;
            }
            if (sc == '"') {
                closed = 1;
                break;
            }
        }
        if (!closed) {
            return parse_error(p, UCAT_ERR_UNCLOSED_STRING, q_line, q_col, "Unclosed string literal");
        }
        uint16_t str_len = (uint16_t)(p->lex.pos - 1U - str_start);
        while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
            (void)lexer_advance(&p->lex);
        }
        if (p->lex.pos >= p->lex.len || lexer_peek(&p->lex) != ')') {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Expected ')' after string");
        }
        (void)lexer_advance(&p->lex);

        if (has_fmt_braces(p->lex.src + str_start, str_len)) {
            ucat_lexer_t after_lex = p->lex;
            err = emit_fmt_string(p, p->lex.src + str_start, str_len, 1U, q_line, q_col);
            p->lex = after_lex;
            if (err != UCAT_OK) return err;
            err = emit_fmt_op(p, is_w ? 5U : 4U, 0U, 0U);
            if (err != UCAT_OK) return err;
            return parser_advance(p);
        }

        uint16_t str_off = 0;
        err = add_string(p, p->lex.src + str_start, str_len, 1, &str_off);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, is_w ? OP_WPRINT_STR : OP_PRINT_STR);
        if (err != UCAT_OK) return err;
        if (is_w) {
            err = emit_u8(p, 0U);
            if (err != UCAT_OK) return err;
        }
        err = emit_u16(p, str_off);
        if (err != UCAT_OK) return err;
        return parser_advance(p);
    }

    /* Unquoted argument: scan up to balanced ')' */
    uint16_t raw_start = p->lex.pos;
    uint16_t pdepth    = 1;
    while (p->lex.pos < p->lex.len && pdepth > 0) {
        char sc = lexer_advance(&p->lex);
        if (sc == '(') pdepth++;
        else if (sc == ')') pdepth--;
    }
    if (pdepth != 0) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '('");
    }
    uint16_t raw_end = (uint16_t)(p->lex.pos - 1U);

    while (raw_end > raw_start && uc_is_space(p->lex.src[raw_end - 1U])) {
        raw_end--;
    }
    uint16_t raw_len = (uint16_t)(raw_end - raw_start);
    const char *raw  = p->lex.src + raw_start;

    /* Check single global register N, X, Y, Z */
    if (raw_len == 1 && (raw[0] == 'N' || raw[0] == 'X' || raw[0] == 'Y' || raw[0] == 'Z')) {
        uint8_t reg = UCAT_REG_N;
        if (raw[0] == 'X') reg = UCAT_REG_X;
        else if (raw[0] == 'Y') reg = UCAT_REG_Y;
        else if (raw[0] == 'Z') reg = UCAT_REG_Z;
        if (is_w) {
            err = emit_u8(p, (uint8_t)(OP_LOAD_N + reg));
            if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_WPRINT_VAL);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, 0U);
            if (err != UCAT_OK) return err;
        } else {
            err = emit_u8(p, OP_PRINT_VAR);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, reg);
            if (err != UCAT_OK) return err;
        }
        return parser_advance(p);
    }

    /* Check #STR string variable */
    if (raw_len > 0U) {
        int str_sid = find_str_var(p, raw, raw_len);
        if (str_sid >= 0) {
            err = emit_u8(p, OP_STR_OP);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, is_w ? 11U : 10U);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)str_sid);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, 0U);
            if (err != UCAT_OK) return err;
            return parser_advance(p);
        }
    }

    /* Check array element access, struct field, or enum.member */
    if ((raw_len >= 4 && memchr(raw, '[', raw_len) != NULL) || memchr(raw, '.', raw_len) != NULL) {
        const char *lbr = (const char *)memchr(raw, '[', raw_len);
        const char *dot = (const char *)memchr(raw, '.', raw_len);
        uint16_t pfx_len = raw_len;
        if (lbr != NULL) pfx_len = (uint16_t)(lbr - raw);
        else if (dot != NULL) pfx_len = (uint16_t)(dot - raw);
        int ary_id = find_array(p->prog, raw, pfx_len);
        int is_enum_dot = 0;
        if (ary_id < 0 && dot != NULL) {
            uint8_t ei;
            for (ei = 0; ei < p->enum_count; ei++) {
                if (uc_streq_n(raw, pfx_len, p->enums[ei].name)) { is_enum_dot = 1; break; }
            }
        }
        if (ary_id >= 0 || is_enum_dot) {
            ucat_lexer_t saved_lex = p->lex;
            parser_rewind(p, raw_start, lp_line, lp_col);
            p->lex.len = raw_end;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_primary(p, 0);
            if (err != UCAT_OK) return err;
            if (p->cur.type != TOK_EOF) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token in array/struct print expression");
            }
            p->lex      = saved_lex;
            p->has_next = 0;
            err = emit_u8(p, is_w ? OP_WPRINT_VAL : OP_PRINT_VAL);
            if (err != UCAT_OK) return err;
            if (is_w) {
                err = emit_u8(p, 0U);
                if (err != UCAT_OK) return err;
            }
            return parser_advance(p);
        }
    }

    /* Check compile-time #De / #ENUM alias */
    if (raw_len > 0U && p->lex.aliases != NULL) {
        int alid = find_alias(&p->lex, raw, raw_len);
        if (alid >= 0) {
            ucat_lexer_t saved_lex = p->lex;
            lexer_init(&p->lex, p->aliases[alid].body, p->aliases[alid].body_len);
            p->lex.aliases     = p->aliases;
            p->lex.alias_count = p->alias_count;
            memcpy(p->lex.defines, saved_lex.defines, sizeof(saved_lex.defines));
            p->lex.define_count = saved_lex.define_count;
            p->has_next        = 0;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, 0);
            if (err != UCAT_OK) return err;
            if (p->cur.type != TOK_EOF) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token in alias print expression");
            }
            p->lex      = saved_lex;
            p->has_next = 0;
            err = emit_u8(p, is_w ? OP_WPRINT_VAL : OP_PRINT_VAL);
            if (err != UCAT_OK) return err;
            if (is_w) {
                err = emit_u8(p, 0U);
                if (err != UCAT_OK) return err;
            }
            return parser_advance(p);
        }
    }

    /* Check active subroutine parameter */
    if (raw_len > 0U) {
        int loc_id = find_active_local(p, raw, raw_len);
        if (loc_id >= 0) {
            err = emit_u8(p, OP_LOAD_LOCAL);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)loc_id);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, is_w ? OP_WPRINT_VAL : OP_PRINT_VAL);
            if (err != UCAT_OK) return err;
            if (is_w) {
                err = emit_u8(p, 0U);
                if (err != UCAT_OK) return err;
            }
            return parser_advance(p);
        }
    }

    /* Otherwise treat as literal text string */
    uint16_t str_off = 0;
    err = add_string(p, raw, raw_len, 0, &str_off);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, is_w ? OP_WPRINT_STR : OP_PRINT_STR);
    if (err != UCAT_OK) return err;
    if (is_w) {
        err = emit_u8(p, 0U);
        if (err != UCAT_OK) return err;
    }
    err = emit_u16(p, str_off);
    if (err != UCAT_OK) return err;
    return parser_advance(p);
}

/* Parse #screen E(...), #screenti83 E(...), #screenpc E(...) */
static ucat_err_t parse_screen(ucat_parser_t *p, uint8_t target) {
    ucat_err_t err = parser_advance(p); /* consume #screen* */
    if (err != UCAT_OK) return err;

    err = parser_expect(p, TOK_KW_E, UCAT_ERR_SYNTAX, "Expected 'E' after #screen");
    if (err != UCAT_OK) return err;
    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after #screen E");
    }

    uint16_t lp_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = (uint16_t)(p->cur.col + p->cur.len);
    parser_rewind(p, lp_pos, lp_line, lp_col);
    return parse_screen_body(p, target, 0U, lp_line, lp_col);
}

/* Parse #w("text"), #w E(...), or #w(x, y, "text"/expr) */
static ucat_err_t parse_w_cmd(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #w */
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_KW_E) {
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type != TOK_LPAREN) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after #w E");
        }
        uint16_t lp_pos  = (uint16_t)(p->cur.offset + p->cur.len);
        uint16_t lp_line = p->cur.line;
        uint16_t lp_col  = (uint16_t)(p->cur.col + p->cur.len);
        parser_rewind(p, lp_pos, lp_line, lp_col);
        return parse_screen_body(p, 3U, 1U, lp_line, lp_col);
    }

    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after #w");
    }
    uint16_t lp_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = (uint16_t)(p->cur.col + p->cur.len);

    /* Count top-level commas inside #w(...) outside quotes */
    uint16_t scan = lp_pos;
    uint16_t pd = 1U;
    uint8_t in_q = 0U;
    uint8_t commas = 0U;
    while (scan < p->lex.len && pd > 0U) {
        char c = p->lex.src[scan++];
        if (in_q) {
            if (c == '\\' && scan < p->lex.len) {
                scan++;
            } else if (c == '"') {
                in_q = 0U;
            }
        } else {
            if (c == '"') in_q = 1U;
            else if (c == '(') pd++;
            else if (c == ')') pd--;
            else if (c == ',' && pd == 1U) commas++;
        }
    }
    if (pd != 0U) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #w()");
    }
    if (commas == 0U) {
        parser_rewind(p, lp_pos, lp_line, lp_col);
        return parse_screen_body(p, 3U, 1U, lp_line, lp_col);
    }
    if (commas != 2U) {
        return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "Expected #w(text) or #w(x, y, text_or_expr)");
    }

    parser_rewind(p, lp_pos, lp_line, lp_col);
    err = parser_advance(p);
    if (err != UCAT_OK) return err;
    err = parse_expr(p, 0, (uint16_t)(depth + 1U));
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after x in #w(x, y, text)");
    if (err != UCAT_OK) return err;
    err = parse_expr(p, 0, (uint16_t)(depth + 1U));
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after y in #w(x, y, text)");
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_STRING) {
        if (has_fmt_braces(p->cur.ptr, p->cur.len)) {
            err = emit_fmt_string(p, p->cur.ptr, p->cur.len, 1U, p->cur.line, p->cur.col);
            if (err != UCAT_OK) return err;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #w(x, y, \"text\")");
            if (err != UCAT_OK) return err;
            return emit_fmt_op(p, 5U, 1U, 0U);
        }
        uint16_t str_off = 0U;
        err = add_string(p, p->cur.ptr, p->cur.len, 1, &str_off);
        if (err != UCAT_OK) return err;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #w(x, y, \"text\")");
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_WPRINT_STR);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, 1U);
        if (err != UCAT_OK) return err;
        return emit_u16(p, str_off);
    }

    if (p->cur.type == TOK_IDENT) {
        int w_sid = find_str_var(p, p->cur.ptr, p->cur.len);
        if (w_sid >= 0) {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #w(x, y, str)");
            if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_STR_OP);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, 11U);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)w_sid);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 1U);
        }
    }

    err = parse_expr(p, 0, (uint16_t)(depth + 1U));
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #w(x, y, expr)");
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_WPRINT_VAL);
    if (err != UCAT_OK) return err;
    return emit_u8(p, 1U);
}

/* Parse #color(name) or #color(r, g, b) */
static ucat_err_t parse_color_cmd(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #color */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #color");
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_IDENT && parser_peek_next(p).type == TOK_RPAREN) {
        static const struct { const char *name; uint8_t r, g, b; } pal_names[] = {
            { "black",   0,   0,   0   },
            { "white",   255, 255, 255 },
            { "red",     235, 55,  55  },
            { "green",   48,  209, 88  },
            { "blue",    56,  139, 253 },
            { "cyan",    56,  189, 248 },
            { "yellow",  255, 214, 10  },
            { "orange",  255, 140, 26  },
            { "purple",  168, 85,  247 },
            { "pink",    247, 120, 186 },
            { "magenta", 232, 62,  255 },
            { "lime",    126, 231, 135 },
            { "gold",    242, 204, 96  },
            { "gray",    130, 139, 150 },
            { "grey",    130, 139, 150 },
            { "brown",   150, 90,  48  },
            { "sky",     96,  178, 255 },
            { "navy",    22,  48,  96  },
            { "crimson", 200, 28,  48  },
            { "mint",    88,  240, 180 }
        };
        size_t i;
        for (i = 0; i < sizeof(pal_names) / sizeof(pal_names[0]); i++) {
            if (uc_strcasecmp_n(p->cur.ptr, p->cur.len, pal_names[i].name) == 0) {
                uint8_t r = pal_names[i].r, g = pal_names[i].g, b = pal_names[i].b;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after color name");
                if (err != UCAT_OK) return err;
                err = emit_push_num(p, (ucat_num_t)r); if (err != UCAT_OK) return err;
                err = emit_push_num(p, (ucat_num_t)g); if (err != UCAT_OK) return err;
                err = emit_push_num(p, (ucat_num_t)b); if (err != UCAT_OK) return err;
                return emit_u8(p, OP_SET_RGB);
            }
        }
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown named color in #color()");
    }

    uint8_t i;
    for (i = 0; i < 3U; i++) {
        err = parse_expr(p, 0, (uint16_t)(depth + 1U));
        if (err != UCAT_OK) return err;
        if (i < 2U) {
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #color");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' in #color(r, g, b)");
            if (err != UCAT_OK) return err;
        }
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #color");
    if (err != UCAT_OK) return err;
    return emit_u8(p, OP_SET_RGB);
}

/* Parse DSP(X= Y=), UH(X= Y=), UV(X= Y=) */
static ucat_err_t parse_draw_cmd(ucat_parser_t *p, ucat_tok_type_t cmd) {
    ucat_err_t err = parser_advance(p); /* consume DSP / UH / UV */
    if (err != UCAT_OK) return err;

    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after graphics command");
    if (err != UCAT_OK) return err;

    uint8_t seen_x = 0, seen_y = 0;
    uint8_t first_axis = 0xFFU;

    while (p->cur.type != TOK_RPAREN) {
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in graphics command");
        }
        if (p->cur.type != TOK_REG || (p->cur.sub != UCAT_REG_X && p->cur.sub != UCAT_REG_Y)) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected 'X=' or 'Y=' parameter");
        }
        uint8_t axis = p->cur.sub;
        if ((axis == UCAT_REG_X && seen_x) || (axis == UCAT_REG_Y && seen_y)) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Duplicate coordinate parameter");
        }
        if (first_axis == 0xFFU) first_axis = axis;
        if (axis == UCAT_REG_X) seen_x = 1;
        else seen_y = 1;

        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after coordinate register");
        if (err != UCAT_OK) return err;

        /* Empty RHS like DSP(X= Y=) defaults to current register X or Y */
        uint8_t is_empty = 0;
        if (p->cur.type == TOK_RPAREN || p->cur.type == TOK_COMMA) {
            is_empty = 1;
        } else if (p->cur.type == TOK_REG && (p->cur.sub == UCAT_REG_X || p->cur.sub == UCAT_REG_Y)) {
            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type == TOK_EQ_ASSIGN) {
                is_empty = 1;
            }
        }

        if (is_empty) {
            err = emit_u8(p, (axis == UCAT_REG_X) ? OP_LOAD_X : OP_LOAD_Y);
            if (err != UCAT_OK) return err;
        } else {
            err = parse_expr(p, 0, 0);
            if (err != UCAT_OK) return err;
        }

        if (p->cur.type == TOK_COMMA) {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
        }
    }

    err = parser_advance(p); /* consume ')' */
    if (err != UCAT_OK) return err;

    /* Enforce coordinate requirements and stack order [x, y] */
    if (cmd == TOK_KW_DSP && (!seen_x || !seen_y)) {
        return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "DSP requires both X= and Y=");
    }
    if (cmd == TOK_KW_UH) {
        if (!seen_x) return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "UH requires X=");
        if (!seen_y) {
            err = emit_u8(p, OP_LOAD_Y);
            if (err != UCAT_OK) return err;
        }
    }
    if (seen_x && seen_y && first_axis == UCAT_REG_Y) {
        return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "Specify X= before Y=");
    }
    if (cmd == TOK_KW_UV && (!seen_x || !seen_y)) {
        return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "UV requires X= Y= (e.g. UV(X= Y=40))");
    }

    if (cmd == TOK_KW_DSP) return emit_u8(p, OP_DSP);
    if (cmd == TOK_KW_UH)  return emit_u8(p, OP_UH);
    return emit_u8(p, OP_UV);
}

/* Parse constant positive integer dimension in #ARY(name) X=V(1) Y=V(1) */
static ucat_err_t parse_ary_dim(ucat_parser_t *p, uint16_t *out_dim) {
    int sign = 1;
    ucat_num_t val = 0.0f;
    ucat_err_t err;

    if (p->cur.type == TOK_KW_V) {
        err = parse_v_literal(p, &val);
        if (err != UCAT_OK) return err;
    } else {
        if (p->cur.type == TOK_MINUS) {
            sign = -1;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
        }
        if (p->cur.type != TOK_NUM) {
            return parse_err_cur(p, UCAT_ERR_BAD_ARRAY_DIM, "Expected constant dimension value in #ARY");
        }
        val = (sign < 0) ? -p->cur.num_val : p->cur.num_val;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
    }

    if (val < 1.0f || val > (ucat_num_t)UCAT_MAX_ARRAY_POOL) {
        return parse_err_cur(p, UCAT_ERR_BAD_ARRAY_DIM, "Array dimension out of valid range");
    }
    uint16_t iv = (uint16_t)val;
    if ((ucat_num_t)iv != val) {
        return parse_err_cur(p, UCAT_ERR_BAD_ARRAY_DIM, "Array dimension must be an integer");
    }
    *out_dim = iv;
    return UCAT_OK;
}

/* Parse #ARY(name) X=V(1) Y=V(1) */
static ucat_err_t parse_ary_decl(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume #ARY */
    if (err != UCAT_OK) return err;

    char name[UCAT_MAX_NAME_LEN];
    uint16_t nline = 0, ncol = 0;
    err = parse_paren_ident(p, name, sizeof(name), &nline, &ncol);
    if (err != UCAT_OK) return err;

    uint16_t dim_x = 1U, dim_y = 1U;
    int8_t struct_id = -1;

    if (p->cur.type == TOK_IDENT && uc_streq_n(p->cur.ptr, p->cur.len, "as")) {
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected struct type after 'as'");
        int sid = find_struct(p, p->cur.ptr, p->cur.len);
        if (sid < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Undefined #STRUCT type");
        struct_id = (int8_t)sid;
        dim_y = p->structs[(uint8_t)sid].field_count;
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
    } else {
        if (p->cur.type != TOK_REG || p->cur.sub != UCAT_REG_X) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected 'X=' or 'as Struct' after #ARY(name)");
        }
        err = parser_advance(p); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after X in #ARY"); if (err != UCAT_OK) return err;
        err = parse_ary_dim(p, &dim_x); if (err != UCAT_OK) return err;

        if (p->cur.type == TOK_COMMA) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
        }
        if (p->cur.type == TOK_IDENT && uc_streq_n(p->cur.ptr, p->cur.len, "as")) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected struct type after 'as'");
            int sid = find_struct(p, p->cur.ptr, p->cur.len);
            if (sid < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Undefined #STRUCT type");
            struct_id = (int8_t)sid;
            dim_y = p->structs[(uint8_t)sid].field_count;
            err = parser_advance(p); if (err != UCAT_OK) return err;
        } else {
            if (p->cur.type != TOK_REG || p->cur.sub != UCAT_REG_Y) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected 'Y=' or 'as Struct' after X= in #ARY");
            }
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after Y in #ARY"); if (err != UCAT_OK) return err;
            err = parse_ary_dim(p, &dim_y); if (err != UCAT_OK) return err;
        }
    }

    if (p->pass == 1) {
        if (find_array(p->prog, name, (uint16_t)strlen(name)) >= 0) {
            return parse_error(p, UCAT_ERR_DUPLICATE_ARRAY, nline, ncol, "Duplicate #ARY declaration");
        }
        if (p->prog->array_count >= UCAT_MAX_ARRAYS) {
            return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Exceeded maximum number of arrays");
        }
        uint32_t total = (uint32_t)dim_x * (uint32_t)dim_y;
        if (total > (uint32_t)(UCAT_MAX_ARRAY_POOL - p->prog->array_pool_used)) {
            return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Array pool capacity exceeded");
        }
        uint8_t aid = p->prog->array_count++;
        ucat_array_info_t *ary = &p->prog->arrays[aid];
        memcpy(ary->name, name, strlen(name) + 1U);
        ary->base  = p->prog->array_pool_used;
        ary->dim_x = dim_x;
        ary->dim_y = dim_y;
        ary->size  = (uint16_t)total;
        p->ary_struct_id[aid] = struct_id;
        p->prog->array_pool_used = (uint16_t)(p->prog->array_pool_used + (uint16_t)total);
    }
    return UCAT_OK;
}

/* Parse #De(alias, replacement) compile-time macro alias */
static ucat_err_t parse_de_decl(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume #De */
    if (err != UCAT_OK) return err;
    if (p->cur.type != TOK_LPAREN) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' after #De");
    }

    uint16_t lp_pos  = (uint16_t)(p->cur.offset + p->cur.len);
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = (uint16_t)(p->cur.col + p->cur.len);
    parser_rewind(p, lp_pos, lp_line, lp_col);

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t nl = p->lex.line, nc = p->lex.col;
    uint16_t nstart = p->lex.pos;
    while (p->lex.pos < p->lex.len && uc_is_ident_cont(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t nlen = (uint16_t)(p->lex.pos - nstart);
    if (nlen == 0U || !uc_is_alpha(p->lex.src[nstart])) {
        return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Expected alias identifier inside #De()");
    }
    if (nlen >= UCAT_MAX_NAME_LEN) {
        return parse_error(p, UCAT_ERR_CAPACITY, nl, nc, "Alias name exceeds maximum length");
    }
    uint8_t kw_sub = 0;
    if (classify_keyword(p->lex.src + nstart, nlen, &kw_sub) != TOK_IDENT) {
        return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Cannot redefine reserved UCAT keyword in #De");
    }

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    if (p->lex.pos >= p->lex.len || lexer_peek(&p->lex) != ',') {
        return parse_error(p, UCAT_ERR_SYNTAX, p->lex.line, p->lex.col, "Expected ',' after alias name in #De");
    }
    (void)lexer_advance(&p->lex); /* consume ',' */

    while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
        (void)lexer_advance(&p->lex);
    }
    uint16_t bstart = p->lex.pos;
    uint16_t pdepth = 1;
    while (p->lex.pos < p->lex.len && pdepth > 0U) {
        char sc = lexer_advance(&p->lex);
        if (sc == '(') pdepth++;
        else if (sc == ')') pdepth--;
    }
    if (pdepth != 0U) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #De()");
    }
    uint16_t bend = (uint16_t)(p->lex.pos - 1U);
    while (bend > bstart && uc_is_space(p->lex.src[bend - 1U])) {
        bend--;
    }
    uint16_t blen = (uint16_t)(bend - bstart);
    if (blen == 0U) {
        return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "Empty alias body in #De()");
    }
    if (blen >= UCAT_MAX_ALIAS_LEN) {
        return parse_error(p, UCAT_ERR_CAPACITY, lp_line, lp_col, "Alias replacement exceeds UCAT_MAX_ALIAS_LEN");
    }
    if (find_alias(&p->lex, p->lex.src + nstart, nlen) >= 0) {
        return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Duplicate #De alias name");
    }
    if (p->alias_count >= UCAT_MAX_ALIASES) {
        return parse_error(p, UCAT_ERR_CAPACITY, nl, nc, "Exceeded maximum number of #De aliases");
    }

    ucat_alias_t *al = &p->aliases[p->alias_count++];
    memcpy(al->name, p->lex.src + nstart, nlen);
    al->name[nlen] = '\0';
    memcpy(al->body, p->lex.src + bstart, blen);
    al->body[blen] = '\0';
    al->body_len   = blen;

    p->lex.aliases     = p->aliases;
    p->lex.alias_count = p->alias_count;
    return parser_advance(p);
}

/* Parse O(#command) */
static ucat_err_t parse_syscall(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume O */
    if (err != UCAT_OK) return err;

    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after O");
    if (err != UCAT_OK) return err;

    const char *cmd = NULL;
    uint16_t cmd_len = 0U;
    if (p->cur.type == TOK_HASH) {
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
        if (p->cur.type != TOK_IDENT) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected command name after '#' in O(#cmd)");
        }
        cmd = p->cur.ptr;
        cmd_len = p->cur.len;
    } else if (p->cur.len > 1U && p->cur.ptr != NULL && p->cur.ptr[0] == '#') {
        cmd = p->cur.ptr + 1;
        cmd_len = (uint16_t)(p->cur.len - 1U);
    } else {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '#' command inside O()");
    }

    uint8_t sys_id = UCAT_SYS_CUSTOM;
    if (uc_strcasecmp_n(cmd, cmd_len, "wlan") == 0)      sys_id = UCAT_SYS_WLAN;
    else if (uc_strcasecmp_n(cmd, cmd_len, "gpio") == 0) sys_id = UCAT_SYS_GPIO;
    else if (uc_strcasecmp_n(cmd, cmd_len, "i2c") == 0)  sys_id = UCAT_SYS_I2C;
    else if (uc_strcasecmp_n(cmd, cmd_len, "spi") == 0)  sys_id = UCAT_SYS_SPI;
    else if (uc_strcasecmp_n(cmd, cmd_len, "uart") == 0) sys_id = UCAT_SYS_UART;
    else if (uc_strcasecmp_n(cmd, cmd_len, "adc") == 0)  sys_id = UCAT_SYS_ADC;
    else if (uc_strcasecmp_n(cmd, cmd_len, "pwm") == 0)  sys_id = UCAT_SYS_PWM;
    else if (uc_strcasecmp_n(cmd, cmd_len, "ble") == 0)  sys_id = UCAT_SYS_BLE;
    else if (uc_strcasecmp_n(cmd, cmd_len, "mus") == 0)  sys_id = UCAT_SYS_MUS;

    uint16_t str_off = 0;
    err = add_string(p, cmd, cmd_len, 0, &str_off);
    if (err != UCAT_OK) return err;

    err = parser_advance(p);
    if (err != UCAT_OK) return err;
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in O(#command)");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after O(#command)");
    if (err != UCAT_OK) return err;

    err = emit_u8(p, OP_SYSCALL);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, sys_id);
    if (err != UCAT_OK) return err;
    return emit_u16(p, str_off);
}

static ucat_err_t parse_paren_block(ucat_parser_t *p, uint16_t depth, const char *err_ctx) {
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    ucat_err_t err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '('");
    if (err != UCAT_OK) return err;
    while (p->cur.type != TOK_RPAREN) {
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, err_ctx);
        }
        err = parse_statement(p, (uint16_t)(depth + 1U));
        if (err != UCAT_OK) return err;
    }
    return parser_advance(p);
}

static ucat_err_t parse_if_tail(ucat_parser_t *p, uint16_t jz_patch, uint16_t depth) {
    ucat_err_t err;
    uint16_t end_patches[16];
    uint8_t ep_cnt = 0U;

    while (p->cur.type == TOK_KW_ELF || p->cur.type == TOK_KW_ELS) {
        if (ep_cnt >= 16U) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many Elf branches");
        err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
        end_patches[ep_cnt++] = p->prog->code_len;
        err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
        if (p->emit && jz_patch != UCAT_INVALID_PC) {
            uc_write_u16(p->prog->code + jz_patch, p->prog->code_len);
        }
        if (p->cur.type == TOK_KW_ELF) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t cl = p->cur.line, cc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after Elf"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, cl, cc, "Unclosed '(' in Elf");
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after Elf condition"); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_JZ); if (err != UCAT_OK) return err;
            jz_patch = p->prog->code_len;
            err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
            err = parse_paren_block(p, depth, "Unclosed '(' in Elf block");
            if (err != UCAT_OK) return err;
        } else {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            jz_patch = UCAT_INVALID_PC;
            err = parse_paren_block(p, depth, "Unclosed '(' in Els block");
            if (err != UCAT_OK) return err;
            break;
        }
    }
    if (p->emit) {
        if (jz_patch != UCAT_INVALID_PC) uc_write_u16(p->prog->code + jz_patch, p->prog->code_len);
        uint8_t i;
        for (i = 0; i < ep_cnt; i++) uc_write_u16(p->prog->code + end_patches[i], p->prog->code_len);
    }
    return UCAT_OK;
}

/* Parse conditional suffix `E( block )`, `If( block ) [Elf... Els...]`, or `E J(name)` */
static ucat_err_t parse_cond_suffix(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume 'E' or 'If' */
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_KW_J) {
        err = emit_u8(p, OP_JZ);
        if (err != UCAT_OK) return err;
        uint16_t jz_patch = p->prog->code_len;
        err = emit_u16(p, 0x0000U);
        if (err != UCAT_OK) return err;

        err = parse_jump_target(p, 0);
        if (err != UCAT_OK) return err;

        if (p->emit) {
            uc_write_u16(p->prog->code + jz_patch, p->prog->code_len);
        }
        return UCAT_OK;
    }

    if (p->cur.type == TOK_LPAREN) {
        err = emit_u8(p, OP_JZ);
        if (err != UCAT_OK) return err;
        uint16_t jz_patch = p->prog->code_len;
        err = emit_u16(p, 0x0000U);
        if (err != UCAT_OK) return err;

        err = parse_paren_block(p, depth, "Unclosed '(' in E()/If() conditional block");
        if (err != UCAT_OK) return err;
        return parse_if_tail(p, jz_patch, depth);
    }

    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' or 'J(label)' after 'E'/'If'");
}

static ucat_err_t parse_ppu_args(ucat_parser_t *p, uint8_t op, uint8_t arg_count, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume keyword */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after graphics command");
    if (err != UCAT_OK) return err;

    uint8_t i;
    for (i = 0; i < arg_count; i++) {
        err = parse_expr(p, 0, (uint16_t)(depth + 1U));
        if (err != UCAT_OK) return err;
        if (i + 1U < arg_count) {
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in graphics call");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' between arguments");
            if (err != UCAT_OK) return err;
        }
    }
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in graphics call");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after arguments");
    if (err != UCAT_OK) return err;
    return emit_u8(p, op);
}

static ucat_err_t parse_ppu_ary_arg(ucat_parser_t *p, uint8_t *out_ary_id) {
    if (p->cur.type != TOK_IDENT) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected array identifier in Rc()");
    }
    if (p->emit) {
        int aid = find_array(p->prog, p->cur.ptr, p->cur.len);
        if (aid < 0) {
            return parse_err_cur(p, UCAT_ERR_UNDEFINED_ARRAY, "Undeclared array in Rc()");
        }
        *out_ary_id = (uint8_t)aid;
    } else {
        *out_ary_id = 0U;
    }
    return parser_advance(p);
}

static ucat_err_t parse_ppu_rc(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume Rc */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line;
    uint16_t lp_col  = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after Rc");
    if (err != UCAT_OK) return err;

    uint8_t map_id = 0U, zb_id = 0U;
    err = parse_ppu_ary_arg(p, &map_id);
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after map array in Rc()");
    if (err != UCAT_OK) return err;
    err = parse_ppu_ary_arg(p, &zb_id);
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after zb array in Rc()");
    if (err != UCAT_OK) return err;

    uint8_t i;
    for (i = 0; i < 4U; i++) {
        err = parse_expr(p, 0, (uint16_t)(depth + 1U));
        if (err != UCAT_OK) return err;
        if (i < 3U) {
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' between Rc() coordinates");
            if (err != UCAT_OK) return err;
        }
    }
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in Rc()");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after Rc()");
    if (err != UCAT_OK) return err;

    err = emit_u8(p, OP_RAYCAST);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, map_id);
    if (err != UCAT_OK) return err;
    return emit_u8(p, zb_id);
}

/* Parse #DATA(name) [X=w Y=h] { v0, v1, ... } compile-time ROM table */
static ucat_err_t parse_data_decl(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume #DATA */
    if (err != UCAT_OK) return err;

    char name[UCAT_MAX_NAME_LEN];
    uint16_t nline = 0, ncol = 0;
    err = parse_paren_ident(p, name, sizeof(name), &nline, &ncol);
    if (err != UCAT_OK) return err;

    uint8_t kw_sub = 0;
    if (classify_keyword(name, (uint16_t)strlen(name), &kw_sub) != TOK_IDENT) {
        return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Cannot name #DATA table after reserved keyword");
    }

    uint8_t has_dims = 0U;
    uint16_t dim_x = 0U, dim_y = 1U;
    if (p->cur.type == TOK_REG && p->cur.sub == UCAT_REG_X) {
        has_dims = 1U;
        err = parser_advance(p); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after X in #DATA");
        if (err != UCAT_OK) return err;
        err = parse_ary_dim(p, &dim_x); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_COMMA) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
        }
        if (p->cur.type == TOK_REG && p->cur.sub == UCAT_REG_Y) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after Y in #DATA");
            if (err != UCAT_OK) return err;
            err = parse_ary_dim(p, &dim_y); if (err != UCAT_OK) return err;
        }
    }

    uint16_t lb_line = p->cur.line, lb_col = p->cur.col;
    err = parser_expect(p, TOK_LBRACE, UCAT_ERR_SYNTAX, "Expected '{' for #DATA values");
    if (err != UCAT_OK) return err;

    uint16_t start_init = p->prog->init_data_used;
    uint16_t count = 0U;
    while (p->cur.type != TOK_RBRACE) {
        if (p->cur.type == TOK_EOF) {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lb_line, lb_col, "Unclosed '{' in #DATA");
        }
        int sign = 1;
        ucat_num_t val = 0.0f;
        if (p->cur.type == TOK_KW_V) {
            err = parse_v_literal(p, &val);
            if (err != UCAT_OK) return err;
        } else {
            if (p->cur.type == TOK_MINUS) {
                sign = -1;
                err = parser_advance(p); if (err != UCAT_OK) return err;
            }
            if (p->cur.type != TOK_NUM) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected numeric literal in #DATA { ... }");
            }
            val = (sign < 0) ? -p->cur.num_val : p->cur.num_val;
            err = parser_advance(p); if (err != UCAT_OK) return err;
        }
        if (p->pass == 1) {
            if ((uint32_t)start_init + (uint32_t)count >= UCAT_MAX_INIT_DATA) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "#DATA ROM init pool capacity exceeded");
            }
            p->prog->init_data[start_init + count] = val;
        }
        count++;
        if (p->cur.type == TOK_COMMA) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
        }
    }
    err = parser_advance(p); /* consume '}' */
    if (err != UCAT_OK) return err;

    if (count == 0U) {
        return parse_error(p, UCAT_ERR_BAD_ARRAY_DIM, lb_line, lb_col, "#DATA table cannot be empty");
    }
    if (!has_dims) {
        dim_x = count;
        dim_y = 1U;
    }
    uint32_t total = (uint32_t)dim_x * (uint32_t)dim_y;
    if ((uint32_t)count > total) {
        return parse_error(p, UCAT_ERR_CAPACITY, lb_line, lb_col, "More #DATA values than declared array dimensions");
    }
    if (p->pass == 1) {
        if (find_array(p->prog, name, (uint16_t)strlen(name)) >= 0) {
            return parse_error(p, UCAT_ERR_DUPLICATE_ARRAY, nline, ncol, "Duplicate #DATA/#ARY declaration");
        }
        if (p->prog->array_count >= UCAT_MAX_ARRAYS) {
            return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Exceeded maximum number of arrays");
        }
        if (total > (uint32_t)(UCAT_MAX_ARRAY_POOL - p->prog->array_pool_used)) {
            return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Array pool capacity exceeded");
        }
        ucat_array_info_t *ary = &p->prog->arrays[p->prog->array_count++];
        memcpy(ary->name, name, strlen(name) + 1U);
        ary->base       = p->prog->array_pool_used;
        ary->dim_x      = dim_x;
        ary->dim_y      = dim_y;
        ary->size       = (uint16_t)total;
        ary->init_off   = start_init;
        ary->init_count = count;
        p->prog->init_data_used  = (uint16_t)(start_init + count);
        p->prog->array_pool_used = (uint16_t)(p->prog->array_pool_used + (uint16_t)total);
    }
    return UCAT_OK;
}

static ucat_err_t parse_fixed_cmd(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #fixed */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #fixed");
    if (err != UCAT_OK) return err;
    if (p->cur.type == TOK_IDENT && parser_peek_next(p).type == TOK_RPAREN) {
        uint8_t on_val = (uc_strcasecmp_n(p->cur.ptr, p->cur.len, "on") == 0 ||
                          uc_strcasecmp_n(p->cur.ptr, p->cur.len, "true") == 0) ? 1U : 0U;
        if (!on_val && uc_strcasecmp_n(p->cur.ptr, p->cur.len, "off") != 0 &&
            uc_strcasecmp_n(p->cur.ptr, p->cur.len, "false") != 0) {
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected on/off or numeric expression in #fixed()");
        }
        err = parser_advance(p); if (err != UCAT_OK) return err;
        err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #fixed");
        if (err != UCAT_OK) return err;
        err = emit_u8(p, on_val ? OP_PUSH_1 : OP_PUSH_0);
        if (err != UCAT_OK) return err;
        return emit_u8(p, OP_SET_FIXED);
    }
    err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #fixed");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #fixed");
    if (err != UCAT_OK) return err;
    return emit_u8(p, OP_SET_FIXED);
}

static ucat_err_t parse_tilemap_cmd(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #tilemap */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #tilemap");
    if (err != UCAT_OK) return err;
    uint8_t map_id = 0U, tiles_id = 0U;
    err = parse_ppu_ary_arg(p, &map_id); if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after map array in #tilemap");
    if (err != UCAT_OK) return err;
    err = parse_ppu_ary_arg(p, &tiles_id); if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after tiles array in #tilemap");
    if (err != UCAT_OK) return err;
    uint8_t i;
    for (i = 0; i < 4U; i++) {
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        if (i < 3U) {
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #tilemap");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' in #tilemap");
            if (err != UCAT_OK) return err;
        }
    }
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #tilemap");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #tilemap");
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_TILEMAP); if (err != UCAT_OK) return err;
    err = emit_u8(p, map_id);     if (err != UCAT_OK) return err;
    return emit_u8(p, tiles_id);
}

static ucat_err_t parse_sprite2d_cmd(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #sprite2d */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #sprite2d");
    if (err != UCAT_OK) return err;
    uint8_t sheet_id = 0U;
    err = parse_ppu_ary_arg(p, &sheet_id); if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after sheet array in #sprite2d");
    if (err != UCAT_OK) return err;
    uint8_t i;
    for (i = 0; i < 5U; i++) {
        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
        if (i < 4U) {
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #sprite2d");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' in #sprite2d");
            if (err != UCAT_OK) return err;
        }
    }
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #sprite2d");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #sprite2d");
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_SPRITE2D); if (err != UCAT_OK) return err;
    return emit_u8(p, sheet_id);
}

static ucat_err_t parse_mml_cmd(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume #mml */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #mml");
    if (err != UCAT_OK) return err;
    uint16_t str_off = 0U;
    if (p->cur.type == TOK_STRING) {
        err = add_string(p, p->cur.ptr, p->cur.len, 1U, &str_off);
        if (err != UCAT_OK) return err;
        err = parser_advance(p); if (err != UCAT_OK) return err;
    } else if (p->cur.type == TOK_IDENT && parser_peek_next(p).type == TOK_RPAREN) {
        err = add_string(p, p->cur.ptr, p->cur.len, 0U, &str_off);
        if (err != UCAT_OK) return err;
        err = parser_advance(p); if (err != UCAT_OK) return err;
    } else {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected quoted MML string or 'stop' inside #mml()");
    }
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #mml");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #mml");
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_MML); if (err != UCAT_OK) return err;
    return emit_u16(p, str_off);
}

static ucat_err_t parse_comm_cmd(ucat_parser_t *p, uint8_t bus_id, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume #net / #ser */
    if (err != UCAT_OK) return err;
    uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after comm directive");
    if (err != UCAT_OK) return err;
    err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err; /* mode */
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after mode");
    if (err != UCAT_OK) return err;
    uint8_t ary_id = 0U;
    err = parse_ppu_ary_arg(p, &ary_id); if (err != UCAT_OK) return err; /* ary */
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after buffer array");
    if (err != UCAT_OK) return err;
    err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err; /* len_or_port */
    err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after count/port");
    if (err != UCAT_OK) return err;
    err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err; /* channel/flags */
    if (p->cur.type == TOK_EOF) {
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in comm directive");
    }
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after comm arguments");
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_COMM_BUF); if (err != UCAT_OK) return err;
    err = emit_u8(p, bus_id);      if (err != UCAT_OK) return err;
    return emit_u8(p, ary_id);
}

/* Parse a single statement */
static ucat_err_t parse_str_decl(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* #STR */
    if (err != UCAT_OK) return err;
    uint16_t nl = 0, nc = 0, ll = p->cur.line, lc = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #STR"); if (err != UCAT_OK) return err;
    if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected string variable name in #STR");
    char name[UCAT_MAX_NAME_LEN];
    if (p->cur.len >= sizeof(name)) return parse_err_cur(p, UCAT_ERR_CAPACITY, "String name too long");
    nl = p->cur.line; nc = p->cur.col;
    memcpy(name, p->cur.ptr, p->cur.len);
    name[p->cur.len] = '\0';
    err = parser_advance(p); if (err != UCAT_OK) return err;
    if (p->cur.type == TOK_COMMA) {
        err = parser_advance(p); if (err != UCAT_OK) return err;
        ucat_num_t unused_len = 0;
        if (p->cur.type == TOK_KW_V) err = parse_v_literal(p, &unused_len);
        else if (p->cur.type == TOK_NUM) err = parser_advance(p);
        else return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected optional length in #STR(name, len)");
        if (err != UCAT_OK) return err;
    }
    if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '(' in #STR");
    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' in #STR"); if (err != UCAT_OK) return err;

    uint8_t sid = 0U;
    if (p->pass == 1) {
        if (find_str_var(p, name, (uint16_t)strlen(name)) >= 0) {
            return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Duplicate #STR declaration");
        }
        if (p->str_var_count >= UCAT_MAX_STR_VARS) {
            return parse_error(p, UCAT_ERR_CAPACITY, nl, nc, "Exceeded UCAT_MAX_STR_VARS");
        }
        sid = p->str_var_count++;
        memcpy(p->str_names[sid], name, strlen(name) + 1U);
    } else {
        sid = (uint8_t)find_str_var(p, name, (uint16_t)strlen(name));
    }

    if (p->cur.type == TOK_EQ_ASSIGN) {
        err = parser_advance(p); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_STRING) {
            if (has_fmt_braces(p->cur.ptr, p->cur.len)) {
                err = emit_fmt_string(p, p->cur.ptr, p->cur.len, 1U, p->cur.line, p->cur.col);
                if (err != UCAT_OK) return err;
                err = parser_advance(p); if (err != UCAT_OK) return err;
                err = emit_fmt_op(p, 6U, sid, 0U);
                if (err != UCAT_OK) return err;
                return emit_u8(p, OP_POP);
            }
            uint16_t off = 0U;
            err = add_string(p, p->cur.ptr, p->cur.len, 1U, &off); if (err != UCAT_OK) return err;
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_STR_LIT); if (err != UCAT_OK) return err;
            err = emit_u8(p, 0U); if (err != UCAT_OK) return err;
            err = emit_u8(p, sid); if (err != UCAT_OK) return err;
            return emit_u16(p, off);
        }
        (void)depth;
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected quoted string initializer for #STR");
    }
    return UCAT_OK;
}

static ucat_err_t parse_struct_decl(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* #STRUCT */
    if (err != UCAT_OK) return err;
    char name[UCAT_MAX_NAME_LEN];
    uint16_t nl = 0, nc = 0;
    err = parse_paren_ident(p, name, sizeof(name), &nl, &nc); if (err != UCAT_OK) return err;
    uint16_t bl = p->cur.line, bc = p->cur.col;
    err = parser_expect(p, TOK_LBRACE, UCAT_ERR_SYNTAX, "Expected '{' after #STRUCT(name)"); if (err != UCAT_OK) return err;

    ucat_struct_def_t tmp;
    memset(&tmp, 0, sizeof(tmp));
    memcpy(tmp.name, name, strlen(name) + 1U);
    while (p->cur.type != TOK_RBRACE) {
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_SYNTAX, bl, bc, "Unclosed '{' in #STRUCT");
        if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected field identifier in #STRUCT");
        if (tmp.field_count >= UCAT_MAX_STRUCT_FIELDS) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many #STRUCT fields");
        if (p->cur.len >= UCAT_MAX_NAME_LEN) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Struct field name too long");
        memcpy(tmp.fields[tmp.field_count], p->cur.ptr, p->cur.len);
        tmp.fields[tmp.field_count][p->cur.len] = '\0';
        tmp.field_count++;
        err = parser_advance(p); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_COMMA) { err = parser_advance(p); if (err != UCAT_OK) return err; }
    }
    if (tmp.field_count == 0U) return parse_error(p, UCAT_ERR_SYNTAX, bl, bc, "Empty #STRUCT definition");
    err = parser_advance(p); if (err != UCAT_OK) return err;

    if (p->pass == 1) {
        if (find_struct(p, tmp.name, (uint16_t)strlen(tmp.name)) >= 0) {
            return parse_error(p, UCAT_ERR_SYNTAX, nl, nc, "Duplicate #STRUCT definition");
        }
        if (p->struct_count >= UCAT_MAX_STRUCTS) {
            return parse_error(p, UCAT_ERR_CAPACITY, nl, nc, "Exceeded UCAT_MAX_STRUCTS");
        }
        p->structs[p->struct_count++] = tmp;
    }
    return UCAT_OK;
}

static ucat_err_t parse_enum_decl(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* #ENUM */
    if (err != UCAT_OK) return err;
    char ename[UCAT_MAX_NAME_LEN];
    ename[0] = '\0';
    uint16_t nl = p->cur.line, nc = p->cur.col;
    if (p->cur.type == TOK_LPAREN) {
        err = parse_paren_ident(p, ename, sizeof(ename), &nl, &nc); if (err != UCAT_OK) return err;
    }
    uint16_t bl = p->cur.line, bc = p->cur.col;
    err = parser_expect(p, TOK_LBRACE, UCAT_ERR_SYNTAX, "Expected '{' in #ENUM"); if (err != UCAT_OK) return err;

    ucat_enum_def_t ed;
    memset(&ed, 0, sizeof(ed));
    if (ename[0]) memcpy(ed.name, ename, strlen(ename) + 1U);

    ucat_num_t next_val = 0.0f;
    while (p->cur.type != TOK_RBRACE) {
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_SYNTAX, bl, bc, "Unclosed '{' in #ENUM");
        if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected member name in #ENUM");
        if (ed.count >= UCAT_MAX_STRUCT_FIELDS) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many #ENUM members");
        if (p->cur.len >= UCAT_MAX_NAME_LEN) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Enum member name too long");
        char mname[UCAT_MAX_NAME_LEN];
        memcpy(mname, p->cur.ptr, p->cur.len);
        mname[p->cur.len] = '\0';
        err = parser_advance(p); if (err != UCAT_OK) return err;

        if (p->cur.type == TOK_EQ_ASSIGN) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint8_t neg = 0U;
            if (p->cur.type == TOK_MINUS) { neg = 1U; err = parser_advance(p); if (err != UCAT_OK) return err; }
            if (p->cur.type == TOK_KW_V) { err = parse_v_literal(p, &next_val); if (err != UCAT_OK) return err; }
            else if (p->cur.type == TOK_NUM) { next_val = p->cur.num_val; err = parser_advance(p); if (err != UCAT_OK) return err; }
            else return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected number after '=' in #ENUM");
            if (neg) next_val = -next_val;
        }
        memcpy(ed.members[ed.count], mname, strlen(mname) + 1U);
        ed.values[ed.count] = next_val;
        ed.count++;

        next_val = next_val + 1.0f;
        if (p->cur.type == TOK_COMMA) { err = parser_advance(p); if (err != UCAT_OK) return err; }
    }
    err = parser_advance(p); if (err != UCAT_OK) return err;
    if (p->pass == 1) {
        if (p->enum_count >= UCAT_MAX_STRUCTS) return parse_error(p, UCAT_ERR_CAPACITY, nl, nc, "Exceeded max #ENUM groups");
        p->enums[p->enum_count++] = ed;
    }
    return UCAT_OK;
}

static ucat_err_t parse_loc_decl(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* #loc */
    if (err != UCAT_OK) return err;
    uint16_t ll = p->cur.line, lc = p->cur.col;
    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after #loc"); if (err != UCAT_OK) return err;
    while (p->cur.type != TOK_RPAREN) {
        if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, ll, lc, "Unclosed '(' in #loc");
        if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected identifier in #loc");
        if (p->cur.len >= UCAT_MAX_NAME_LEN) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Local name too long");
        char lname[UCAT_MAX_NAME_LEN];
        memcpy(lname, p->cur.ptr, p->cur.len);
        lname[p->cur.len] = '\0';

        int slot = find_active_local(p, lname, p->cur.len);
        if (p->pass == 1 && slot < 0) {
            if (p->active_func_id >= 0) {
                uint8_t lid = (uint8_t)p->active_func_id;
                if (p->lbl_local_count[lid] >= UCAT_MAX_FRAME_LOCALS) {
                    return parse_err_cur(p, UCAT_ERR_CAPACITY, "Exceeded max local slots in @fn");
                }
                slot = (int)p->lbl_local_count[lid]++;
                memcpy(p->lbl_params[lid][slot], lname, strlen(lname) + 1U);
            } else {
                if (p->top_local_count >= UCAT_MAX_FRAME_LOCALS) {
                    return parse_err_cur(p, UCAT_ERR_CAPACITY, "Exceeded max top-level #loc vars");
                }
                slot = (int)p->top_local_count++;
                memcpy(p->top_locals[slot], lname, strlen(lname) + 1U);
            }
        }
        err = parser_advance(p); if (err != UCAT_OK) return err;
        if (p->cur.type == TOK_EQ_ASSIGN) {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_STORE_LOCAL); if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)(slot >= 0 ? slot : 0)); if (err != UCAT_OK) return err;
        }
        if (p->cur.type == TOK_COMMA) { err = parser_advance(p); if (err != UCAT_OK) return err; }
        else break;
    }
    return parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after #loc");
}

static ucat_err_t loop_ctx_push(ucat_parser_t *p, uint8_t can_cont, uint16_t cont_pc) {
    if (p->loop_ctx_depth >= UCAT_MAX_NESTING) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Control loop nesting exceeded");
    }
    ucat_loop_ctx_t *ctx = &p->loop_ctx[p->loop_ctx_depth++];
    memset(ctx, 0, sizeof(*ctx));
    ctx->can_cont = can_cont;
    ctx->cont_pc  = cont_pc;
    return UCAT_OK;
}

static void loop_ctx_patch_cont(ucat_parser_t *p, uint16_t target_pc) {
    if (p->loop_ctx_depth == 0U || !p->emit) return;
    ucat_loop_ctx_t *ctx = &p->loop_ctx[p->loop_ctx_depth - 1U];
    uint8_t i;
    for (i = 0; i < ctx->cont_count; i++) {
        uc_write_u16(p->prog->code + ctx->cont_patches[i], target_pc);
    }
    ctx->cont_count = 0U;
}

static void loop_ctx_pop_patch_brk(ucat_parser_t *p, uint16_t end_pc) {
    if (p->loop_ctx_depth == 0U) return;
    ucat_loop_ctx_t *ctx = &p->loop_ctx[--p->loop_ctx_depth];
    if (p->emit) {
        uint8_t i;
        for (i = 0; i < ctx->brk_count; i++) {
            uc_write_u16(p->prog->code + ctx->brk_patches[i], end_pc);
        }
    }
}

static ucat_err_t parse_statement(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err;

    if (depth >= UCAT_MAX_NESTING) {
        return parse_err_cur(p, UCAT_ERR_CAPACITY, "Control flow nesting limit exceeded");
    }

    switch (p->cur.type) {
        case TOK_DIR_ARY:
            return parse_ary_decl(p);

        case TOK_DIR_DE:
            return parse_de_decl(p);

        case TOK_DIR_SCREEN:
            return parse_screen(p, 3U);

        case TOK_DIR_SCREENTI83:
            return parse_screen(p, 1U);

        case TOK_DIR_SCREENPC:
            return parse_screen(p, 2U);

        case TOK_DIR_W:
            return parse_w_cmd(p, depth);

        case TOK_DIR_CLS:
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_CLS);

        case TOK_DIR_HALT:
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_HALT);

        case TOK_DIR_WAIT:
            return parse_ppu_args(p, OP_UCW, 1U, depth);

        case TOK_DIR_RGB:
            return parse_ppu_args(p, OP_SET_RGB, 3U, depth);

        case TOK_DIR_COLOR:
            return parse_color_cmd(p, depth);

        case TOK_DIR_LINE:
            return parse_ppu_args(p, OP_LINE, 4U, depth);

        case TOK_DIR_RECT:
            return parse_ppu_args(p, OP_RECT, 4U, depth);

        case TOK_DIR_BOX:
            return parse_ppu_args(p, OP_BOX, 4U, depth);

        case TOK_DIR_CIRCLE:
            err = parse_ppu_args(p, OP_CIRCLE, 3U, depth);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 0U);

        case TOK_DIR_DISC:
            err = parse_ppu_args(p, OP_CIRCLE, 3U, depth);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 1U);

        case TOK_DIR_SFX:
            err = parse_ppu_args(p, OP_SOUND, 1U, depth);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 0U);

        case TOK_DIR_BEEP:
            err = parse_ppu_args(p, OP_SOUND, 2U, depth);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 1U);

        case TOK_DIR_TONE:
            err = parse_ppu_args(p, OP_SOUND, 3U, depth);
            if (err != UCAT_OK) return err;
            return emit_u8(p, 2U);

        case TOK_DIR_MUS:
            return parse_ppu_args(p, OP_MUSIC, 1U, depth);

        case TOK_DIR_PACK:
            return parse_ppu_args(p, OP_SET_PACK, 1U, depth);

        case TOK_DIR_FOG:
            return parse_ppu_args(p, OP_SET_FOG, 4U, depth);

        case TOK_DIR_SCARE:
            return parse_ppu_args(p, OP_SCARE, 4U, depth);

        case TOK_DIR_FIXED:
            return parse_fixed_cmd(p, depth);

        case TOK_DIR_DATA:
            return parse_data_decl(p);

        case TOK_DIR_TILEMAP:
            return parse_tilemap_cmd(p, depth);

        case TOK_DIR_SPRITE2D:
            return parse_sprite2d_cmd(p, depth);

        case TOK_DIR_MML:
            return parse_mml_cmd(p);

        case TOK_DIR_NET:
            return parse_comm_cmd(p, 0U, depth);

        case TOK_DIR_SER:
            return parse_comm_cmd(p, 1U, depth);

        case TOK_DIR_STR:
            return parse_str_decl(p, depth);

        case TOK_DIR_STRUCT:
            return parse_struct_decl(p);

        case TOK_DIR_LOC:
            return parse_loc_decl(p, depth);

        case TOK_DIR_ENUM:
            return parse_enum_decl(p);

        case TOK_KW_IF: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t cl = p->cur.line, cc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after If"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, cl, cc, "Unclosed '(' in If");
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after If condition"); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_JZ); if (err != UCAT_OK) return err;
            uint16_t jz_patch = p->prog->code_len;
            err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
            err = parse_paren_block(p, depth, "Unclosed '(' in If block"); if (err != UCAT_OK) return err;
            return parse_if_tail(p, jz_patch, depth);
        }

        case TOK_KW_RUL: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t cl = p->cur.line, cc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after RUL"); if (err != UCAT_OK) return err;
            uint16_t cstart = p->cur.offset, cline = p->cur.line, ccol = p->cur.col;
            uint16_t pdepth = 1U;
            while (pdepth > 0U) {
                if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, cl, cc, "Unclosed '(' in RUL condition");
                if (p->cur.type == TOK_LPAREN) pdepth++;
                else if (p->cur.type == TOK_RPAREN) { pdepth--; if (pdepth == 0U) break; }
                err = parser_advance(p); if (err != UCAT_OK) return err;
            }
            uint16_t cend = (uint16_t)(p->cur.offset);
            err = parser_advance(p); if (err != UCAT_OK) return err; /* consume ')' */

            uint16_t body_pc = p->prog->code_len;
            err = loop_ctx_push(p, 1U, UCAT_INVALID_PC); if (err != UCAT_OK) return err;
            err = parse_paren_block(p, depth, "Unclosed '(' in RUL body");
            if (err != UCAT_OK) return err;

            loop_ctx_patch_cont(p, p->prog->code_len);

            /* Evaluate RUL exit condition (loops back while cond == 0) */
            ucat_lexer_t after_lex = p->lex;
            ucat_token_t after_cur = p->cur, after_nxt = p->next;
            uint8_t after_hn = p->has_next;
            parser_rewind(p, cstart, cline, ccol);
            p->lex.len = cend;
            err = parser_advance(p);
            if (err == UCAT_OK) err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err == UCAT_OK && p->cur.type != TOK_EOF) err = parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token in RUL condition");
            p->lex = after_lex; p->cur = after_cur; p->next = after_nxt; p->has_next = after_hn;
            if (err != UCAT_OK) return err;

            err = emit_u8(p, OP_JZ); if (err != UCAT_OK) return err;
            err = emit_u16(p, body_pc); if (err != UCAT_OK) return err;
            loop_ctx_pop_patch_brk(p, p->prog->code_len);
            return UCAT_OK;
        }

        case TOK_KW_FOR: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t hl = p->cur.line, hc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after For"); if (err != UCAT_OK) return err;
            ucat_lval_t lv; int lsid = -1;
            err = parse_lvalue(p, depth, &lv, &lsid); if (err != UCAT_OK) return err;
            if (lsid >= 0 || lv.kind > 1U) {
                /* Wait: support scalar register/local/1D var cleanly */
                if (lsid >= 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "For loop variable cannot be a string");
            }
            if (lv.kind == 2U || lv.kind == 3U) {
                /* Keep For simple on registers & locals OR 0-index arrays */
                return parse_error(p, UCAT_ERR_SYNTAX, hl, hc, "Use register (N,X,Y,Z) or #loc var for For loop counter");
            }
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after For variable"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            err = emit_store_lval_after_idx_val(p, &lv); if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_COMMA, UCAT_ERR_SYNTAX, "Expected ',' after For start"); if (err != UCAT_OK) return err;

            /* Record end token span + optional step expression */
            uint8_t step_neg = 0U, has_step = 0U;
            uint16_t end_start = (uint16_t)p->cur.offset, end_line = p->cur.line, end_col = p->cur.col;
            uint16_t step_start = 0U, step_line = 0U, step_col = 0U, step_end = 0U;
            uint16_t pd = 1U;
            uint16_t end_stop = end_start;
            while (pd > 0U) {
                if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, hl, hc, "Unclosed '(' in For()");
                if (p->cur.type == TOK_LPAREN) pd++;
                else if (p->cur.type == TOK_RPAREN) {
                    pd--;
                    if (pd == 0U) {
                        if (!has_step) end_stop = p->cur.offset;
                        else step_end = p->cur.offset;
                        break;
                    }
                } else if (p->cur.type == TOK_COMMA && pd == 1U && !has_step) {
                    end_stop = p->cur.offset;
                    has_step = 1U;
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    step_start = p->cur.offset; step_line = p->cur.line; step_col = p->cur.col;
                    if (p->cur.type == TOK_MINUS) step_neg = 1U;
                    continue;
                }
                err = parser_advance(p); if (err != UCAT_OK) return err;
            }
            err = parser_advance(p); if (err != UCAT_OK) return err; /* ')' */

            uint16_t hdr_pc = p->prog->code_len;
            err = emit_load_lval(p, &lv); if (err != UCAT_OK) return err;
            /* Sub-parse end expression */
            ucat_lexer_t slex = p->lex;
            ucat_token_t scur = p->cur, snxt = p->next;
            uint8_t shn = p->has_next;
            parser_rewind(p, end_start, end_line, end_col);
            p->lex.len = end_stop;
            err = parser_advance(p);
            if (err == UCAT_OK) err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err == UCAT_OK && p->cur.type != TOK_EOF) err = parse_err_cur(p, UCAT_ERR_SYNTAX, "Invalid For end expression");
            p->lex = slex; p->cur = scur; p->next = snxt; p->has_next = shn;
            if (err != UCAT_OK) return err;
            err = emit_u8(p, step_neg ? OP_GT : OP_LT); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_JZ); if (err != UCAT_OK) return err;
            uint16_t for_exit_patch = p->prog->code_len;
            err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;

            err = loop_ctx_push(p, 1U, UCAT_INVALID_PC); if (err != UCAT_OK) return err;
            err = parse_paren_block(p, depth, "Unclosed '(' in For loop body");
            if (err != UCAT_OK) return err;

            loop_ctx_patch_cont(p, p->prog->code_len);
            err = emit_load_lval(p, &lv); if (err != UCAT_OK) return err;
            if (has_step) {
                slex = p->lex; scur = p->cur; snxt = p->next; shn = p->has_next;
                parser_rewind(p, step_start, step_line, step_col);
                p->lex.len = step_end;
                err = parser_advance(p);
                if (err == UCAT_OK) err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err == UCAT_OK && p->cur.type != TOK_EOF) err = parse_err_cur(p, UCAT_ERR_SYNTAX, "Invalid For step expression");
                p->lex = slex; p->cur = scur; p->next = snxt; p->has_next = shn;
                if (err != UCAT_OK) return err;
            } else {
                err = emit_u8(p, OP_PUSH_1); if (err != UCAT_OK) return err;
            }
            err = emit_u8(p, OP_ADD); if (err != UCAT_OK) return err;
            err = emit_store_lval_after_idx_val(p, &lv); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
            err = emit_u16(p, hdr_pc); if (err != UCAT_OK) return err;
            if (p->emit) uc_write_u16(p->prog->code + for_exit_patch, p->prog->code_len);
            loop_ctx_pop_patch_brk(p, p->prog->code_len);
            return UCAT_OK;
        }

        case TOK_KW_BRK: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            if (p->loop_ctx_depth == 0U) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Brk used outside loop or Swt");
            ucat_loop_ctx_t *ctx = &p->loop_ctx[p->loop_ctx_depth - 1U];
            if (ctx->brk_count >= 32U) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many Brk statements in loop");
            err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
            ctx->brk_patches[ctx->brk_count++] = p->prog->code_len;
            return emit_u16(p, 0x0000U);
        }

        case TOK_KW_CNT: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            int found = -1;
            int di = (int)p->loop_ctx_depth - 1;
            while (di >= 0) {
                if (p->loop_ctx[di].can_cont) { found = di; break; }
                di--;
            }
            if (found < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Cnt used outside loop");
            ucat_loop_ctx_t *ctx = &p->loop_ctx[found];
            err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
            if (ctx->cont_pc != UCAT_INVALID_PC) return emit_u16(p, ctx->cont_pc);
            if (ctx->cont_count >= 32U) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many Cnt statements in loop");
            ctx->cont_patches[ctx->cont_count++] = p->prog->code_len;
            return emit_u16(p, 0x0000U);
        }

        case TOK_KW_SWT: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t sl = p->cur.line, sc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after Swt"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, sl, sc, "Unclosed '(' in Swt");
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after Swt value"); if (err != UCAT_OK) return err;
            uint16_t bl = p->cur.line, bc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' for Swt body"); if (err != UCAT_OK) return err;

            err = loop_ctx_push(p, 0U, UCAT_INVALID_PC); if (err != UCAT_OK) return err;
            uint16_t end_patches[32];
            uint8_t ep_cnt = 0U, saw_def = 0U;
            while (p->cur.type != TOK_RPAREN) {
                if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, bl, bc, "Unclosed '(' in Swt body");
                if (p->cur.type == TOK_KW_CAS) {
                    if (saw_def) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Cas cannot follow Def in Swt");
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    uint16_t cl = p->cur.line, cc = p->cur.col;
                    err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after Cas"); if (err != UCAT_OK) return err;
                    uint8_t val_i = 0U;
                    for (;;) {
                        err = emit_u8(p, OP_DUP); if (err != UCAT_OK) return err;
                        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
                        err = emit_u8(p, OP_EQ); if (err != UCAT_OK) return err;
                        if (val_i > 0U) { err = emit_u8(p, OP_OR); if (err != UCAT_OK) return err; }
                        val_i++;
                        if (p->cur.type == TOK_COMMA) { err = parser_advance(p); if (err != UCAT_OK) return err; }
                        else break;
                    }
                    if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, cl, cc, "Unclosed '(' in Cas");
                    err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after Cas value"); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_JZ); if (err != UCAT_OK) return err;
                    uint16_t next_cas = p->prog->code_len;
                    err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_POP); if (err != UCAT_OK) return err; /* pop matched switch value */
                    err = parse_paren_block(p, depth, "Unclosed '(' in Cas block"); if (err != UCAT_OK) return err;
                    if (ep_cnt >= 32U) return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many Cas arms");
                    err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
                    end_patches[ep_cnt++] = p->prog->code_len;
                    err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
                    if (p->emit) uc_write_u16(p->prog->code + next_cas, p->prog->code_len);
                } else if (p->cur.type == TOK_KW_DEF) {
                    if (saw_def) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Duplicate Def in Swt");
                    saw_def = 1U;
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_POP); if (err != UCAT_OK) return err; /* discard unmatched switch value */
                    err = parse_paren_block(p, depth, "Unclosed '(' in Def block"); if (err != UCAT_OK) return err;
                } else {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected Cas(...) or Def(...) inside Swt");
                }
            }
            err = parser_advance(p); if (err != UCAT_OK) return err; /* ')' */
            if (!saw_def) {
                err = emit_u8(p, OP_POP); if (err != UCAT_OK) return err;
            }
            if (p->emit) {
                uint8_t i;
                for (i = 0; i < ep_cnt; i++) uc_write_u16(p->prog->code + end_patches[i], p->prog->code_len);
            }
            loop_ctx_pop_patch_brk(p, p->prog->code_len);
            return UCAT_OK;
        }

        case TOK_KW_RET: {
            if (p->active_func_id < 0 && p->active_isr < 0) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Ret() must be inside an @func ... @end subroutine");
            }
            err = parser_advance(p); if (err != UCAT_OK) return err;
            uint16_t rl = p->cur.line, rc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after Ret"); if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, rl, rc, "Unclosed '(' in Ret");
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after Ret expression"); if (err != UCAT_OK) return err;
            return emit_u8(p, OP_RET_VAL);
        }

        case TOK_KW_TRY: {
            err = parser_advance(p); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_TRY_BEGIN); if (err != UCAT_OK) return err;
            uint16_t catch_patch = p->prog->code_len;
            err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;
            err = parse_paren_block(p, depth, "Unclosed '(' in TRY block"); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_TRY_END); if (err != UCAT_OK) return err;
            err = emit_u8(p, OP_JMP); if (err != UCAT_OK) return err;
            uint16_t after_catch = p->prog->code_len;
            err = emit_u16(p, 0x0000U); if (err != UCAT_OK) return err;

            if (p->emit) uc_write_u16(p->prog->code + catch_patch, p->prog->code_len);
            err = parser_expect(p, TOK_KW_CATCH, UCAT_ERR_SYNTAX, "Expected CATCH after TRY block"); if (err != UCAT_OK) return err;
            uint16_t cl = p->cur.line, cc = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after CATCH"); if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_RPAREN) {
                err = emit_u8(p, OP_POP); if (err != UCAT_OK) return err;
                err = parser_advance(p); if (err != UCAT_OK) return err;
            } else {
                ucat_lval_t lv; int lsid = -1;
                err = parse_lvalue(p, depth, &lv, &lsid); if (err != UCAT_OK) return err;
                if (lsid >= 0 || lv.kind > 1U) {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "CATCH variable must be register (N,X,Y,Z) or #loc var");
                }
                if (p->cur.type == TOK_EOF) return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, cl, cc, "Unclosed '(' in CATCH");
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after CATCH variable"); if (err != UCAT_OK) return err;
                err = emit_store_lval_after_idx_val(p, &lv); if (err != UCAT_OK) return err;
            }
            err = parse_paren_block(p, depth, "Unclosed '(' in CATCH block"); if (err != UCAT_OK) return err;
            if (p->emit) uc_write_u16(p->prog->code + after_catch, p->prog->code_len);
            return UCAT_OK;
        }

        case TOK_DIR_IUCAT0:
        case TOK_DIR_IUCAT1: {
            uint8_t irq = (p->cur.type == TOK_DIR_IUCAT0) ? 0U : 1U;
            uint16_t line = p->cur.line;
            uint16_t col  = p->cur.col;
            if (p->loop_depth > 0 || p->active_func_id >= 0 || p->active_isr >= 0) {
                return parse_error(p, UCAT_ERR_SYNTAX, line, col, "#IUCAT vector must be defined at top level");
            }
            err = parser_advance(p);
            if (err != UCAT_OK) return err;

            /* Form 1: #IUCAT0 J(isr_name) */
            if (p->cur.type == TOK_KW_J) {
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                char name[UCAT_MAX_NAME_LEN];
                uint16_t nl = 0, nc = 0;
                err = parse_paren_ident(p, name, sizeof(name), &nl, &nc);
                if (err != UCAT_OK) return err;
                if (p->emit) {
                    int lid = find_label(p->prog, name, (uint16_t)strlen(name));
                    if (lid < 0) {
                        return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nl, nc, "Undefined ISR label in #IUCAT");
                    }
                    p->isr_label_id[irq] = (int16_t)lid;
                    p->isr_ref_line[irq] = nl;
                    p->isr_ref_col[irq]  = nc;
                }
                return UCAT_OK;
            }

            /* Form 2: inline block `#IUCAT0 ... @end` */
            if (p->emit) {
                /* Emit skip-jump around inline ISR body so normal execution doesn't fall into it */
                err = emit_u8(p, OP_JMP);
                if (err != UCAT_OK) return err;
                p->active_skip_patch_pc = p->prog->code_len;
                err = emit_u16(p, 0x0000U);
                if (err != UCAT_OK) return err;
                p->prog->isr_pc[irq] = p->prog->code_len;
            }
            p->active_isr = (int8_t)irq;
            return UCAT_OK;
        }

        case TOK_AT_LABEL: {
            char name[UCAT_MAX_NAME_LEN];
            uint16_t nline = p->cur.line;
            uint16_t ncol  = p->cur.col;
            uint16_t label_end = (uint16_t)(p->cur.offset + p->cur.len);
            if (p->cur.len >= sizeof(name)) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "Label name too long");
            }
            memcpy(name, p->cur.ptr, p->cur.len);
            name[p->cur.len] = '\0';

            uint8_t cur_lid = 0U;
            if (p->pass == 1) {
                if (find_label(p->prog, name, p->cur.len) >= 0) {
                    return parse_error(p, UCAT_ERR_DUPLICATE_LABEL, nline, ncol, "Duplicate @label definition");
                }
                if (p->prog->label_count >= UCAT_MAX_LABELS) {
                    return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Maximum number of labels exceeded");
                }
                cur_lid = p->prog->label_count++;
                ucat_label_info_t *lbl = &p->prog->labels[cur_lid];
                memcpy(lbl->name, name, p->cur.len + 1U);
                lbl->start_pc = UCAT_INVALID_PC;
                lbl->end_pc   = UCAT_INVALID_PC;
                lbl->is_func  = 0;
                lbl->argc     = 0U;
                if (p->loop_depth == 0 && p->active_isr < 0 && p->active_func_id < 0) {
                    p->active_func_id = (int8_t)cur_lid;
                }
            } else {
                int lid = find_label(p->prog, name, p->cur.len);
                if (lid < 0) {
                    return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nline, ncol, "Internal label lookup failure");
                }
                cur_lid = (uint8_t)lid;
                ucat_label_info_t *lbl = &p->prog->labels[cur_lid];
                if (lbl->is_func) {
                    if (p->active_func_id >= 0 || p->active_isr >= 0) {
                        return parse_error(p, UCAT_ERR_UNCLOSED_BLOCK, nline, ncol, "Previous block missing @end");
                    }
                    err = emit_u8(p, OP_JMP);
                    if (err != UCAT_OK) return err;
                    p->active_skip_patch_pc = p->prog->code_len;
                    err = emit_u16(p, 0x0000U);
                    if (err != UCAT_OK) return err;
                    p->active_func_id = (int8_t)cur_lid;
                }
                lbl->start_pc = p->prog->code_len;
            }
            err = parser_advance(p);
            if (err != UCAT_OK) return err;

            /* Optional formal parameter list attached directly to @name(...) */
            if (p->cur.type == TOK_LPAREN && p->cur.line == nline && p->cur.offset == label_end &&
                (parser_peek_next(p).type == TOK_RPAREN || parser_peek_next(p).type == TOK_IDENT)) {
                uint16_t lp_line = p->cur.line, lp_col = p->cur.col;
                if (p->loop_depth > 0 || p->active_isr >= 0) {
                    return parse_error(p, UCAT_ERR_SYNTAX, lp_line, lp_col, "Parameterized @fn(...) must be top-level");
                }
                err = parser_advance(p); /* consume '(' */
                if (err != UCAT_OK) return err;
                uint8_t argc = 0U;
                if (p->cur.type != TOK_RPAREN) {
                    for (;;) {
                        if (p->cur.type != TOK_IDENT) {
                            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected parameter identifier in @fn()");
                        }
                        if (argc >= UCAT_MAX_FUNC_ARGS) {
                            return parse_err_cur(p, UCAT_ERR_CAPACITY, "Too many subroutine parameters (max 8)");
                        }
                        if (p->cur.len >= UCAT_MAX_NAME_LEN) {
                            return parse_err_cur(p, UCAT_ERR_CAPACITY, "Parameter name too long");
                        }
                        if (p->pass == 1) {
                            uint8_t pi;
                            for (pi = 0; pi < argc; pi++) {
                                if (uc_streq_n(p->cur.ptr, p->cur.len, p->lbl_params[cur_lid][pi])) {
                                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Duplicate parameter name");
                                }
                            }
                            memcpy(p->lbl_params[cur_lid][argc], p->cur.ptr, p->cur.len);
                            p->lbl_params[cur_lid][argc][p->cur.len] = '\0';
                        }
                        argc++;
                        err = parser_advance(p);
                        if (err != UCAT_OK) return err;
                        if (p->cur.type == TOK_COMMA) {
                            err = parser_advance(p);
                            if (err != UCAT_OK) return err;
                        } else {
                            break;
                        }
                    }
                }
                if (p->cur.type == TOK_EOF) {
                    return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in @fn()");
                }
                err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after subroutine parameters");
                if (err != UCAT_OK) return err;
                if (p->pass == 1) {
                    p->prog->labels[cur_lid].argc    = argc;
                    p->prog->labels[cur_lid].is_func = 1U;
                    p->lbl_local_count[cur_lid]      = argc;
                } else if (argc > 0U) {
                    err = emit_u8(p, OP_ENTER_ARGS);
                    if (err != UCAT_OK) return err;
                    err = emit_u8(p, argc);
                    if (err != UCAT_OK) return err;
                }
            } else if (p->pass == 2 && p->prog->labels[cur_lid].argc > 0U) {
                err = emit_u8(p, OP_ENTER_ARGS);
                if (err != UCAT_OK) return err;
                err = emit_u8(p, p->prog->labels[cur_lid].argc);
                if (err != UCAT_OK) return err;
            }
            return UCAT_OK;
        }

        case TOK_AT_END: {
            uint16_t line = p->cur.line;
            uint16_t col  = p->cur.col;
            if (p->loop_depth > 0) {
                return parse_error(p, UCAT_ERR_UNEXPECTED_END, line, col, "Unexpected @end inside (( ... )) loop");
            }
            if (p->active_isr >= 0) {
                err = emit_u8(p, OP_RET);
                if (err != UCAT_OK) return err;
                if (p->emit) {
                    uc_write_u16(p->prog->code + p->active_skip_patch_pc, p->prog->code_len);
                }
                p->active_isr = -1;
            } else if (p->active_func_id >= 0) {
                if (p->pass == 1) {
                    p->prog->labels[p->active_func_id].is_func = 1;
                } else {
                    err = emit_u8(p, OP_RET);
                    if (err != UCAT_OK) return err;
                    p->prog->labels[p->active_func_id].end_pc = p->prog->code_len;
                    uc_write_u16(p->prog->code + p->active_skip_patch_pc, p->prog->code_len);
                }
                p->active_func_id = -1;
            } else {
                return parse_error(p, UCAT_ERR_UNEXPECTED_END, line, col, "@end without matching @name or #IUCAT block");
            }
            return parser_advance(p);
        }

        case TOK_KW_CRA:
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_CRA);

        case TOK_KW_CR: {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            char name[UCAT_MAX_NAME_LEN];
            uint16_t nl = 0, nc = 0;
            err = parse_paren_ident(p, name, sizeof(name), &nl, &nc);
            if (err != UCAT_OK) return err;
            if (!p->emit) {
                return UCAT_OK;
            }
            int lid = find_label(p->prog, name, (uint16_t)strlen(name));
            if (lid < 0 && name[0] == 'J' && name[1] == '_' && name[2] != '\0') {
                lid = find_label(p->prog, name + 2, (uint16_t)strlen(name + 2));
            }
            if (lid < 0) {
                return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nl, nc, "Undefined block in CR()");
            }
            err = emit_u8(p, OP_CR_BLOCK);
            if (err != UCAT_OK) return err;
            return emit_u8(p, (uint8_t)lid);
        }

        case TOK_KW_DSP:
        case TOK_KW_UH:
        case TOK_KW_UV:
            return parse_draw_cmd(p, p->cur.type);

        case TOK_KW_CF:
            return parse_ppu_args(p, OP_CLR_COLOR, 1U, depth);

        case TOK_KW_CL:
            return parse_ppu_args(p, OP_SET_COLOR, 1U, depth);

        case TOK_KW_BG:
            return parse_ppu_args(p, OP_BG, 3U, depth);

        case TOK_KW_RC:
            return parse_ppu_rc(p, depth);

        case TOK_KW_SP:
            return parse_ppu_args(p, OP_SPRITE3D, 4U, depth);

        case TOK_KW_BL:
            return parse_ppu_args(p, OP_BLIT2D, 4U, depth);

        case TOK_KW_U:
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_DISPLAY_UNTIL);

        case TOK_KW_UCW: {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            uint16_t lp_line = p->cur.line;
            uint16_t lp_col  = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after UCW");
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in UCW");
            }
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after UCW duration");
            if (err != UCAT_OK) return err;
            return emit_u8(p, OP_UCW);
        }

        case TOK_KW_UWC: {
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            uint16_t lp_line = p->cur.line;
            uint16_t lp_col  = p->cur.col;
            err = parser_expect(p, TOK_LPAREN, UCAT_ERR_SYNTAX, "Expected '(' after UWC");
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in UWC");
            }
            err = parser_expect(p, TOK_RPAREN, UCAT_ERR_SYNTAX, "Expected ')' after UWC duration");
            if (err != UCAT_OK) return err;
            err = parser_expect(p, TOK_KW_E, UCAT_ERR_SYNTAX, "Expected 'E' after UWC(ms)");
            if (err != UCAT_OK) return err;
            return parse_jump_target(p, 1);
        }

        case TOK_KW_J:
            return parse_jump_target(p, 0);

        case TOK_KW_O:
            return parse_syscall(p);

        case TOK_REG: {
            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type == TOK_EQ_ASSIGN) {
                uint8_t reg = p->cur.sub;
                err = parser_advance(p); /* reg */
                if (err != UCAT_OK) return err;
                err = parser_advance(p); /* '=' */
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
                return emit_u8(p, (uint8_t)(OP_STORE_N + reg));
            }
            goto parse_expr_stmt;
        }

        case TOK_IDENT: {
            /* #STR assignment, local assignment, struct.field, array access, or enum expression */
            char name[UCAT_MAX_NAME_LEN];
            uint16_t nline = p->cur.line;
            uint16_t ncol  = p->cur.col;
            if (p->cur.len >= sizeof(name)) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "Identifier too long");
            }
            memcpy(name, p->cur.ptr, p->cur.len);
            name[p->cur.len] = '\0';

            ucat_token_t nxt = parser_peek_next(p);
            int str_sid = find_str_var(p, name, (uint16_t)strlen(name));
            if (str_sid >= 0 && nxt.type == TOK_EQ_ASSIGN) {
                err = parser_advance(p); if (err != UCAT_OK) return err;
                err = parser_advance(p); if (err != UCAT_OK) return err;
                if (p->cur.type == TOK_STRING) {
                    if (has_fmt_braces(p->cur.ptr, p->cur.len)) {
                        err = emit_fmt_string(p, p->cur.ptr, p->cur.len, 1U, p->cur.line, p->cur.col);
                        if (err != UCAT_OK) return err;
                        err = parser_advance(p); if (err != UCAT_OK) return err;
                        err = emit_fmt_op(p, 6U, (uint8_t)str_sid, 0U);
                        if (err != UCAT_OK) return err;
                        return emit_u8(p, OP_POP);
                    }
                    uint16_t off = 0U;
                    err = add_string(p, p->cur.ptr, p->cur.len, 1U, &off); if (err != UCAT_OK) return err;
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_STR_LIT); if (err != UCAT_OK) return err;
                    err = emit_u8(p, 0U); if (err != UCAT_OK) return err;
                    err = emit_u8(p, (uint8_t)str_sid); if (err != UCAT_OK) return err;
                    return emit_u16(p, off);
                }
                if (p->cur.type == TOK_IDENT) {
                    int rsid = find_str_var(p, p->cur.ptr, p->cur.len);
                    if (rsid >= 0) {
                        err = parser_advance(p); if (err != UCAT_OK) return err;
                        err = emit_u8(p, OP_STR_OP); if (err != UCAT_OK) return err;
                        err = emit_u8(p, 0U); if (err != UCAT_OK) return err;
                        err = emit_u8(p, (uint8_t)str_sid); if (err != UCAT_OK) return err;
                        return emit_u8(p, (uint8_t)rsid);
                    }
                }
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected string literal or #STR variable after '='");
            }

            int loc_id = find_active_local(p, name, (uint16_t)strlen(name));
            if (loc_id >= 0 && nxt.type != TOK_LBRACK && nxt.type != TOK_DOT) {
                if (nxt.type == TOK_EQ_ASSIGN) {
                    err = parser_advance(p); /* ident */
                    if (err != UCAT_OK) return err;
                    err = parser_advance(p); /* '=' */
                    if (err != UCAT_OK) return err;
                    err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                    if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_STORE_LOCAL);
                    if (err != UCAT_OK) return err;
                    return emit_u8(p, (uint8_t)loc_id);
                }
                goto parse_expr_stmt;
            }
            if (nxt.type == TOK_DOT) {
                int aid0 = find_array(p->prog, name, (uint16_t)strlen(name));
                if (aid0 >= 0 && p->ary_struct_id[aid0] >= 0) {
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected struct field name");
                    int fi = find_struct_field(&p->structs[(uint8_t)p->ary_struct_id[aid0]], p->cur.ptr, p->cur.len);
                    if (fi < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown struct field");
                    err = parser_advance(p); if (err != UCAT_OK) return err;
                    err = emit_u8(p, OP_PUSH_0); if (err != UCAT_OK) return err;
                    err = emit_push_num(p, (ucat_num_t)fi); if (err != UCAT_OK) return err;
                    if (p->cur.type == TOK_EQ_ASSIGN) {
                        err = parser_advance(p); if (err != UCAT_OK) return err;
                        err = parse_expr(p, 0, (uint16_t)(depth + 1U)); if (err != UCAT_OK) return err;
                        err = emit_u8(p, OP_ARY_STORE2D); if (err != UCAT_OK) return err;
                        return emit_u8(p, (uint8_t)aid0);
                    }
                    err = emit_u8(p, OP_ARY_LOAD2D); if (err != UCAT_OK) return err;
                    err = emit_u8(p, (uint8_t)aid0); if (err != UCAT_OK) return err;
                    goto parse_ary_expr_tail;
                }
                goto parse_expr_stmt;
            }
            if (nxt.type != TOK_LBRACK) {
                ucat_num_t uev = 0.0f;
                if (find_unqual_enum(p, name, (uint16_t)strlen(name), &uev)) {
                    goto parse_expr_stmt;
                }
                return parse_error(p, UCAT_ERR_SYNTAX, nline, ncol, "Unknown statement or identifier");
            }
            int ary_id = find_array(p->prog, name, (uint16_t)strlen(name));
            if (ary_id < 0) {
                return parse_error(p, UCAT_ERR_UNDEFINED_ARRAY, nline, ncol, "Undeclared array");
            }

            err = parser_advance(p); /* ident */
            if (err != UCAT_OK) return err;
            uint16_t lb_line = p->cur.line;
            uint16_t lb_col  = p->cur.col;
            err = parser_advance(p); /* '[' */
            if (err != UCAT_OK) return err;

            err = parse_expr(p, 0, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;

            uint8_t is_2d = 0;
            if (p->cur.type == TOK_COMMA) {
                is_2d = 1;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
            }
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lb_line, lb_col, "Unclosed '[' in array access");
            }
            err = parser_expect(p, TOK_RBRACK, UCAT_ERR_SYNTAX, "Expected ']'");
            if (err != UCAT_OK) return err;

            if (p->cur.type == TOK_DOT) {
                int8_t stid = p->ary_struct_id[ary_id];
                if (is_2d || stid < 0 || (uint8_t)stid >= p->struct_count) {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "'.field' requires #ARY ... as StructName");
                }
                err = parser_advance(p); if (err != UCAT_OK) return err;
                if (p->cur.type != TOK_IDENT) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected field name");
                int fi = find_struct_field(&p->structs[(uint8_t)stid], p->cur.ptr, p->cur.len);
                if (fi < 0) return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unknown struct field");
                err = parser_advance(p); if (err != UCAT_OK) return err;
                err = emit_push_num(p, (ucat_num_t)fi); if (err != UCAT_OK) return err;
                is_2d = 1U;
            }

            if (p->cur.type == TOK_EQ_ASSIGN) {
                err = parser_advance(p); /* consume '=' */
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
                err = emit_u8(p, is_2d ? OP_ARY_STORE2D : OP_ARY_STORE);
                if (err != UCAT_OK) return err;
                return emit_u8(p, (uint8_t)ary_id);
            }

            /* It was an array/struct read starting an expression (e.g., arr[X] E V(1) E(...)) */
            err = emit_u8(p, is_2d ? OP_ARY_LOAD2D : OP_ARY_LOAD);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)ary_id);
            if (err != UCAT_OK) return err;

        parse_ary_expr_tail:
            err = parse_mul_tail(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_add_tail(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_shift_tail(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_bit_tail(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_cmp_tail(p, 1, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_and_tail(p, 1, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_or_tail(p, 1, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;

            if (p->cur.type == TOK_KW_E || p->cur.type == TOK_KW_IF) {
                return parse_cond_suffix(p, depth);
            }
            return UCAT_OK;
        }

        case TOK_LPAREN: {
            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type == TOK_LPAREN && nxt.offset == (uint16_t)(p->cur.offset + 1U) && is_loop_scope_open(p)) {
                uint16_t loop_line = p->cur.line;
                uint16_t loop_col  = p->cur.col;
                if (p->active_isr >= 0) {
                    return parse_error(p, UCAT_ERR_UNCLOSED_BLOCK, loop_line, loop_col, "#IUCAT block missing @end before '(('");
                }
                p->active_func_id = -1;
                err = parser_advance(p); /* first '(' */
                if (err != UCAT_OK) return err;
                err = parser_advance(p); /* second '(' */
                if (err != UCAT_OK) return err;

                uint16_t loop_start_pc = p->prog->code_len;
                p->loop_depth++;
                err = loop_ctx_push(p, 1U, loop_start_pc);
                if (err != UCAT_OK) return err;

                while (1) {
                    if (p->cur.type == TOK_EOF) {
                        return parse_error(p, UCAT_ERR_UNCLOSED_LOOP, loop_line, loop_col, "Unclosed '((' loop scope");
                    }
                    if (p->cur.type == TOK_RPAREN) {
                        ucat_token_t r2 = parser_peek_next(p);
                        if (r2.type == TOK_RPAREN && r2.offset == (uint16_t)(p->cur.offset + 1U)) {
                            err = parser_advance(p);
                            if (err != UCAT_OK) return err;
                            err = parser_advance(p);
                            if (err != UCAT_OK) return err;
                            break;
                        }
                        return parse_err_cur(p, UCAT_ERR_UNMATCHED_PAREN, "Unexpected ')' inside '((' loop (expected '))' to close loop)");
                    }
                    err = parse_statement(p, (uint16_t)(depth + 1U));
                    if (err != UCAT_OK) return err;
                }

                p->loop_depth--;
                err = emit_u8(p, OP_JMP);
                if (err != UCAT_OK) return err;
                err = emit_u16(p, loop_start_pc);
                if (err != UCAT_OK) return err;
                loop_ctx_pop_patch_brk(p, p->prog->code_len);
                return UCAT_OK;
            }
            goto parse_expr_stmt;
        }

        case TOK_RPAREN: {
            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type == TOK_RPAREN && nxt.offset == (uint16_t)(p->cur.offset + 1U)) {
                return parse_err_cur(p, UCAT_ERR_UNMATCHED_LOOP, "Unmatched '))' with no matching '(('");
            }
            return parse_err_cur(p, UCAT_ERR_UNMATCHED_PAREN, "Unmatched ')'");
        }

        case TOK_RBRACK:
            return parse_err_cur(p, UCAT_ERR_UNMATCHED_PAREN, "Unmatched ']'");

        case TOK_KW_V:
        case TOK_KW_IUC:
        case TOK_DIR_RAND:
        case TOK_DIR_TIME:
        case TOK_DIR_MOUSEX:
        case TOK_DIR_MOUSEY:
        case TOK_DIR_LASTKEY:
        case TOK_KW_SI:
        case TOK_KW_CO:
        case TOK_KW_TA:
        case TOK_KW_SQ:
        case TOK_KW_FL:
        case TOK_KW_AB:
        case TOK_KW_I:
        case TOK_KW_R:
        case TOK_DIR_QMUL:
        case TOK_DIR_QDIV:
        case TOK_DIR_IMUL:
        case TOK_DIR_IDIV:
        case TOK_KW_NOT: case TOK_KW_BNT:
        case TOK_KW_PW: case TOK_KW_AS: case TOK_KW_AC: case TOK_KW_AT: case TOK_KW_AT2:
        case TOK_KW_LN: case TOK_KW_LG: case TOK_KW_EX:
        case TOK_KW_RND: case TOK_KW_CEL: case TOK_KW_SGN:
        case TOK_KW_MIN: case TOK_KW_MAX: case TOK_KW_CLP: case TOK_KW_LRP:
        case TOK_KW_STRCAT: case TOK_KW_STRLEN: case TOK_KW_SUBSTR:
        case TOK_KW_STRFIND: case TOK_KW_STRCMP: case TOK_KW_CHR: case TOK_KW_ORD:
        case TOK_KW_TOSTR: case TOK_KW_TONUM: case TOK_KW_FMT: case TOK_KW_INPUT:
        case TOK_KW_FILL: case TOK_KW_COPY: case TOK_KW_LENGTH: case TOK_KW_FIND: case TOK_KW_SORT:
        case TOK_DIR_FOPEN: case TOK_DIR_FREAD: case TOK_DIR_FWRITE: case TOK_DIR_FCLOSE:
        case TOK_DIR_FEXISTS: case TOK_DIR_FDELETE:
        case TOK_DIR_PACK8: case TOK_DIR_PACK16: case TOK_DIR_PACK32:
        case TOK_DIR_UNPACK8: case TOK_DIR_UNPACK16: case TOK_DIR_UNPACK32:
        case TOK_DIR_TCP: case TOK_DIR_HTTP: case TOK_DIR_JSON:
        case TOK_DIR_EVERY: case TOK_DIR_STOPTIMER: case TOK_DIR_DT:
        case TOK_DIR_CLOCK: case TOK_DIR_ARGC: case TOK_DIR_ARGV: case TOK_DIR_THROW:
        case TOK_MINUS:
        case TOK_NUM:
        parse_expr_stmt:
            err = parse_expr(p, 1, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_KW_E || p->cur.type == TOK_KW_IF) {
                return parse_cond_suffix(p, depth);
            }
            return emit_u8(p, OP_POP);

        default:
            return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token at statement start");
    }
}

ucat_err_t ucat_compile(const char *source, ucat_program_t *out_prog, ucat_diag_t *out_diag) {
    if (!source || !out_prog) {
        return UCAT_ERR_INVALID_ARG;
    }

    memset(out_prog, 0, sizeof(*out_prog));
    out_prog->isr_pc[0] = UCAT_INVALID_PC;
    out_prog->isr_pc[1] = UCAT_INVALID_PC;
    out_prog->valid     = 0;

    if (out_diag) {
        memset(out_diag, 0, sizeof(*out_diag));
        out_diag->err = UCAT_OK;
    }

    size_t src_len_full = strlen(source);
    if (src_len_full > 65534U) {
        if (out_diag) {
            const char msg[] = "Source exceeds 64KB limit";
            out_diag->err = UCAT_ERR_CAPACITY;
            memcpy(out_diag->message, msg, sizeof(msg));
        }
        return UCAT_ERR_CAPACITY;
    }
    uint16_t src_len = (uint16_t)src_len_full;

    ucat_parser_t parser;
    memset(&parser, 0, sizeof(parser));
    memset(parser.ary_struct_id, -1, sizeof(parser.ary_struct_id));
    parser.prog           = out_prog;
    parser.diag           = out_diag;
    parser.active_func_id  = -1;
    parser.active_isr      = -1;
    parser.isr_label_id[0] = -1;
    parser.isr_label_id[1] = -1;

    /* ---------------- PASS 1: Full Syntax Validation & Symbol Collection ---------------- */
    parser.pass = 1;
    parser.emit = 0;
    parser.alias_count = 0;
    lexer_init(&parser.lex, source, src_len);
    parser.lex.aliases     = parser.aliases;
    parser.lex.alias_count = 0;
    ucat_err_t err = parser_advance(&parser);
    if (err != UCAT_OK) return err;

    while (parser.cur.type != TOK_EOF) {
        err = parse_statement(&parser, 0);
        if (err != UCAT_OK) return err;
    }

    if (parser.active_isr >= 0) {
        return parse_error(&parser, UCAT_ERR_UNCLOSED_BLOCK, parser.lex.line, parser.lex.col, "#IUCAT interrupt block missing @end");
    }
    if (parser.loop_depth > 0) {
        return parse_error(&parser, UCAT_ERR_UNCLOSED_LOOP, parser.lex.line, parser.lex.col, "Unclosed '((' loop scope");
    }

    /* ---------------- PASS 2: Bytecode Generation & Jump Backpatching ---------------- */
    parser.pass           = 2;
    parser.emit           = 1;
    parser.active_func_id  = -1;
    parser.active_isr      = -1;
    parser.isr_label_id[0] = -1;
    parser.isr_label_id[1] = -1;
    parser.loop_depth     = 0;
    parser.loop_ctx_depth = 0;
    parser.patch_count    = 0;
    parser.has_next       = 0;
    parser.alias_count    = 0;

    lexer_init(&parser.lex, source, src_len);
    parser.lex.aliases     = parser.aliases;
    parser.lex.alias_count = 0;
    err = parser_advance(&parser);
    if (err != UCAT_OK) return err;

    while (parser.cur.type != TOK_EOF) {
        err = parse_statement(&parser, 0);
        if (err != UCAT_OK) return err;
    }

    if (parser.active_isr >= 0 || parser.active_func_id >= 0) {
        return parse_error(&parser, UCAT_ERR_UNCLOSED_BLOCK, parser.lex.line, parser.lex.col, "Unclosed block missing @end");
    }

    /* Resolve any remaining forward jump targets */
    uint16_t i;
    for (i = 0; i < parser.patch_count; i++) {
        uint8_t lid = parser.patches[i].label_id;
        if (lid >= out_prog->label_count || out_prog->labels[lid].start_pc == UCAT_INVALID_PC) {
            return parse_error(&parser, UCAT_ERR_UNDEFINED_LABEL, 1, 1, "Unresolved jump target");
        }
        uc_write_u16(out_prog->code + parser.patches[i].patch_pc, out_prog->labels[lid].start_pc);
    }

    /* Resolve #IUCAT0 / #IUCAT1 J(name) vectors (supports forward label definitions) */
    uint8_t irq_idx;
    for (irq_idx = 0; irq_idx < 2U; irq_idx++) {
        if (parser.isr_label_id[irq_idx] >= 0) {
            uint8_t lid = (uint8_t)parser.isr_label_id[irq_idx];
            if (out_prog->labels[lid].start_pc == UCAT_INVALID_PC) {
                return parse_error(&parser, UCAT_ERR_UNDEFINED_LABEL,
                                   parser.isr_ref_line[irq_idx], parser.isr_ref_col[irq_idx],
                                   "Unresolved ISR label in #IUCAT");
            }
            out_prog->isr_pc[irq_idx] = out_prog->labels[lid].start_pc;
        }
    }

    /* Append final OP_HALT */
    err = emit_u8(&parser, OP_HALT);
    if (err != UCAT_OK) return err;

    out_prog->valid = 1;
    return UCAT_OK;
}

#endif /* UCAT_NO_COMPILER */

/* --------------------------------------------------------------------------
 * Default Host Fallbacks (when HAL pointers are NULL)
 * -------------------------------------------------------------------------- */

static uint32_t default_millis(void *ctx) {
    (void)ctx;
#ifndef UCAT_NO_TIME
    return (uint32_t)(((double)clock() * 1000.0) / (double)CLOCKS_PER_SEC);
#else
    return 0U;
#endif
}

static void default_delay_ms(void *ctx, uint32_t ms) {
    uint32_t start = default_millis(ctx);
    while ((uint32_t)(default_millis(ctx) - start) < ms) {
        /* busy wait fallback */
    }
}

static void default_print_str(void *ctx, const char *s) {
    (void)ctx;
#ifndef UCAT_NO_STDIO
    printf("%s\n", s);
#else
    (void)s;
#endif
}

static void default_print_num(void *ctx, ucat_num_t v) {
    (void)ctx;
#ifndef UCAT_NO_STDIO
    int32_t iv = (int32_t)v;
    if ((ucat_num_t)iv == v) {
        printf("%ld\n", (long)iv);
    } else {
        printf("%g\n", (double)v);
    }
#else
    (void)v;
#endif
}

/* --------------------------------------------------------------------------
 * Framebuffer Drawing Helpers (1-bpp packed bitmap)
 * -------------------------------------------------------------------------- */

static inline void fb_set_pixel(uint8_t *fb, int32_t x, int32_t y) {
    if ((uint32_t)x < (uint32_t)UCAT_DISP_W && (uint32_t)y < (uint32_t)UCAT_DISP_H) {
        uint32_t idx = (uint32_t)y * (uint32_t)UCAT_DISP_W + (uint32_t)x;
        fb[idx >> 3] |= (uint8_t)(1U << (idx & 7U));
    }
}

static inline void vm_set_pixel(ucat_vm_t *vm, int32_t x, int32_t y) {
#if UCAT_ENABLE_COLOR
    if (vm->color_mode) {
        if ((uint32_t)x < (uint32_t)UCAT_DISP_CW && (uint32_t)y < (uint32_t)UCAT_DISP_CH) {
            vm->cfb[(uint32_t)y * (uint32_t)UCAT_DISP_CW + (uint32_t)x] = vm->draw_color;
        }
        return;
    }
#endif
    fb_set_pixel(vm->fb, x, y);
}

static void fb_draw_hline(ucat_vm_t *vm, int32_t x0, int32_t x1, int32_t y) {
    if (x0 > x1) {
        int32_t tmp = x0;
        x0 = x1;
        x1 = tmp;
    }
    int32_t x;
    for (x = x0; x <= x1; x++) {
        vm_set_pixel(vm, x, y);
    }
}

static void fb_draw_vline(ucat_vm_t *vm, int32_t x, int32_t y0, int32_t y1) {
    if (y0 > y1) {
        int32_t tmp = y0;
        y0 = y1;
        y1 = tmp;
    }
    int32_t y;
    for (y = y0; y <= y1; y++) {
        vm_set_pixel(vm, x, y);
    }
}

static void fb_draw_line(ucat_vm_t *vm, int32_t x0, int32_t y0, int32_t x1, int32_t y1) {
    int32_t dx = (x1 > x0) ? (x1 - x0) : (x0 - x1);
    int32_t dy = (y1 > y0) ? (y1 - y0) : (y0 - y1);
    int32_t sx = (x0 < x1) ? 1 : -1;
    int32_t sy = (y0 < y1) ? 1 : -1;
    int32_t err = dx - dy;
    for (;;) {
        vm_set_pixel(vm, x0, y0);
        if (x0 == x1 && y0 == y1) break;
        int32_t e2 = err * 2;
        if (e2 > -dy) { err -= dy; x0 += sx; }
        if (e2 < dx)  { err += dx; y0 += sy; }
    }
}

static void fb_draw_rect(ucat_vm_t *vm, int32_t x, int32_t y, int32_t w, int32_t h) {
    if (w <= 0 || h <= 0) return;
    int32_t row;
    for (row = 0; row < h; row++) {
        fb_draw_hline(vm, x, x + w - 1, y + row);
    }
}

static void fb_draw_box(ucat_vm_t *vm, int32_t x, int32_t y, int32_t w, int32_t h) {
    if (w <= 0 || h <= 0) return;
    int32_t x2 = x + w - 1;
    int32_t y2 = y + h - 1;
    fb_draw_hline(vm, x, x2, y);
    fb_draw_hline(vm, x, x2, y2);
    fb_draw_vline(vm, x, y, y2);
    fb_draw_vline(vm, x2, y, y2);
}

static void fb_draw_circle(ucat_vm_t *vm, int32_t cx, int32_t cy, int32_t r, uint8_t filled) {
    if (r < 0) return;
    int32_t x = r, y = 0, err = 1 - r;
    while (x >= y) {
        if (filled) {
            fb_draw_hline(vm, cx - x, cx + x, cy + y);
            fb_draw_hline(vm, cx - x, cx + x, cy - y);
            fb_draw_hline(vm, cx - y, cx + y, cy + x);
            fb_draw_hline(vm, cx - y, cx + y, cy - x);
        } else {
            vm_set_pixel(vm, cx + x, cy + y); vm_set_pixel(vm, cx - x, cy + y);
            vm_set_pixel(vm, cx + x, cy - y); vm_set_pixel(vm, cx - x, cy - y);
            vm_set_pixel(vm, cx + y, cy + x); vm_set_pixel(vm, cx - y, cy + x);
            vm_set_pixel(vm, cx + y, cy - x); vm_set_pixel(vm, cx - y, cy - x);
        }
        y++;
        if (err < 0) {
            err += 2 * y + 1;
        } else {
            x--;
            err += 2 * (y - x + 1);
        }
    }
}

static const uint8_t k_ucat_font5x7[64][5] = {
    {0x00,0x00,0x00,0x00,0x00}, /*   */
    {0x00,0x00,0x5F,0x00,0x00}, /* ! */
    {0x00,0x07,0x00,0x07,0x00}, /* " */
    {0x14,0x7F,0x14,0x7F,0x14}, /* # */
    {0x24,0x2A,0x7F,0x2A,0x12}, /* $ */
    {0x23,0x13,0x08,0x64,0x62}, /* % */
    {0x36,0x49,0x55,0x22,0x50}, /* & */
    {0x00,0x05,0x03,0x00,0x00}, /* ' */
    {0x00,0x1C,0x22,0x41,0x00}, /* ( */
    {0x00,0x41,0x22,0x1C,0x00}, /* ) */
    {0x14,0x08,0x3E,0x08,0x14}, /* * */
    {0x08,0x08,0x3E,0x08,0x08}, /* + */
    {0x00,0x50,0x30,0x00,0x00}, /* , */
    {0x08,0x08,0x08,0x08,0x08}, /* - */
    {0x00,0x60,0x60,0x00,0x00}, /* . */
    {0x20,0x10,0x08,0x04,0x02}, /* / */
    {0x3E,0x51,0x49,0x45,0x3E}, /* 0 */
    {0x00,0x42,0x7F,0x40,0x00}, /* 1 */
    {0x42,0x61,0x51,0x49,0x46}, /* 2 */
    {0x21,0x41,0x45,0x4B,0x31}, /* 3 */
    {0x18,0x14,0x12,0x7F,0x10}, /* 4 */
    {0x27,0x45,0x45,0x45,0x39}, /* 5 */
    {0x3C,0x4A,0x49,0x49,0x30}, /* 6 */
    {0x01,0x71,0x09,0x05,0x03}, /* 7 */
    {0x36,0x49,0x49,0x49,0x36}, /* 8 */
    {0x06,0x49,0x49,0x29,0x1E}, /* 9 */
    {0x00,0x36,0x36,0x00,0x00}, /* : */
    {0x00,0x56,0x36,0x00,0x00}, /* ; */
    {0x08,0x14,0x22,0x41,0x00}, /* < */
    {0x14,0x14,0x14,0x14,0x14}, /* = */
    {0x00,0x41,0x22,0x14,0x08}, /* > */
    {0x02,0x01,0x51,0x09,0x06}, /* ? */
    {0x32,0x49,0x79,0x41,0x3E}, /* @ */
    {0x7E,0x11,0x11,0x11,0x7E}, /* A */
    {0x7F,0x49,0x49,0x49,0x36}, /* B */
    {0x3E,0x41,0x41,0x41,0x22}, /* C */
    {0x7F,0x41,0x41,0x22,0x1C}, /* D */
    {0x7F,0x49,0x49,0x49,0x41}, /* E */
    {0x7F,0x09,0x09,0x09,0x01}, /* F */
    {0x3E,0x41,0x49,0x49,0x7A}, /* G */
    {0x7F,0x08,0x08,0x08,0x7F}, /* H */
    {0x00,0x41,0x7F,0x41,0x00}, /* I */
    {0x20,0x40,0x41,0x3F,0x01}, /* J */
    {0x7F,0x08,0x14,0x22,0x41}, /* K */
    {0x7F,0x40,0x40,0x40,0x40}, /* L */
    {0x7F,0x02,0x0C,0x02,0x7F}, /* M */
    {0x7F,0x04,0x08,0x10,0x7F}, /* N */
    {0x3E,0x41,0x41,0x41,0x3E}, /* O */
    {0x7F,0x09,0x09,0x09,0x06}, /* P */
    {0x3E,0x41,0x51,0x21,0x5E}, /* Q */
    {0x7F,0x09,0x19,0x29,0x46}, /* R */
    {0x46,0x49,0x49,0x49,0x31}, /* S */
    {0x01,0x01,0x7F,0x01,0x01}, /* T */
    {0x3F,0x40,0x40,0x40,0x3F}, /* U */
    {0x1F,0x20,0x40,0x20,0x1F}, /* V */
    {0x3F,0x40,0x38,0x40,0x3F}, /* W */
    {0x63,0x14,0x08,0x14,0x63}, /* X */
    {0x07,0x08,0x70,0x08,0x07}, /* Y */
    {0x61,0x51,0x49,0x45,0x43}, /* Z */
    {0x00,0x7F,0x41,0x41,0x00}, /* [ */
    {0x02,0x04,0x08,0x10,0x20}, /* \ */
    {0x00,0x41,0x41,0x7F,0x00}, /* ] */
    {0x04,0x02,0x01,0x02,0x04}, /* ^ */
    {0x40,0x40,0x40,0x40,0x40}  /* _ */
};

static void fb_draw_text(ucat_vm_t *vm, int32_t sx, int32_t sy, const char *s, uint8_t advance_cursor) {
    int32_t max_w =
#if UCAT_ENABLE_COLOR
        vm->color_mode ? (int32_t)UCAT_DISP_CW :
#endif
        (int32_t)UCAT_DISP_W;
    int32_t max_h =
#if UCAT_ENABLE_COLOR
        vm->color_mode ? (int32_t)UCAT_DISP_CH :
#endif
        (int32_t)UCAT_DISP_H;
    int32_t cx = sx, cy = sy;
    while (*s) {
        char ch = *s++;
        if (ch == '\n' || cx + 5 > max_w) {
            cx = 2;
            cy += 8;
            if (ch == '\n') continue;
        }
        if (cy + 7 > max_h) cy = 2;
        if (ch >= 'a' && ch <= 'z') ch = (char)(ch - 'a' + 'A');
        if (ch >= 32 && ch <= 95) {
            const uint8_t *gl = k_ucat_font5x7[(uint8_t)(ch - 32)];
            int32_t c, r;
            for (c = 0; c < 5; c++) {
                uint8_t col_bits = gl[c];
                for (r = 0; r < 7; r++) {
                    if ((col_bits >> r) & 1U) {
                        vm_set_pixel(vm, cx + c, cy + r);
                    }
                }
            }
        }
        cx += 6;
    }
    if (advance_cursor) {
        vm->text_x = 2;
        vm->text_y = (int16_t)(cy + 8);
        if (vm->text_y + 7 > max_h) vm->text_y = 2;
    }
}

static void vm_fmt_num(ucat_num_t v, char *buf, size_t sz) {
    if (sz < 4U) return;
    int32_t iv = (int32_t)v;
    if ((ucat_num_t)iv == v) {
        int pos = 0;
        uint32_t uv;
        char tmp[16];
        uint8_t ti = 0U;
        if (iv < 0) {
            buf[pos++] = '-';
            uv = (uint32_t)(-iv);
        } else {
            uv = (uint32_t)iv;
        }
        do {
            tmp[ti++] = (char)('0' + (uv % 10UL));
            uv /= 10UL;
        } while (uv > 0UL && ti < 15U);
        while (ti > 0U && (size_t)pos + 1U < sz) {
            buf[pos++] = tmp[--ti];
        }
        buf[pos] = '\0';
        return;
    }
    int32_t scaled = (int32_t)(v * 100.0f + (v >= 0.0f ? 0.5f : -0.5f));
    uint8_t neg = (scaled < 0) ? 1U : 0U;
    uint32_t mag = (uint32_t)(neg ? -scaled : scaled);
    uint32_t whole = mag / 100UL;
    uint32_t frac = mag % 100UL;
    char tmp[16];
    uint8_t ti = 0U;
    size_t pos = 0U;
    if (neg && pos + 1U < sz) buf[pos++] = '-';
    do {
        tmp[ti++] = (char)('0' + (whole % 10UL));
        whole /= 10UL;
    } while (whole > 0UL && ti < 15U);
    while (ti > 0U && pos + 4U < sz) buf[pos++] = tmp[--ti];
    if (pos + 3U < sz) {
        buf[pos++] = '.';
        buf[pos++] = (char)('0' + (frac / 10UL));
        buf[pos++] = (char)('0' + (frac % 10UL));
    }
    buf[pos] = '\0';
}

static void vm_set_rgb_color(ucat_vm_t *vm, int32_t r, int32_t g, int32_t b) {
    if (r < 0) r = 0; else if (r > 255) r = 255;
    if (g < 0) g = 0; else if (g > 255) g = 255;
    if (b < 0) b = 0; else if (b > 255) b = 255;
    vm->draw_r = (uint8_t)r;
    vm->draw_g = (uint8_t)g;
    vm->draw_b = (uint8_t)b;
#if UCAT_ENABLE_COLOR
    vm->color_mode = 1U;
    uint8_t best = 0U;
    uint32_t best_d = 0xFFFFFFFFUL;
    uint16_t i;
    for (i = 0U; i < 255U; i++) {
        int32_t dr = r - (int32_t)g_doom_playpal_rgb[i * 3U + 0U];
        int32_t dg = g - (int32_t)g_doom_playpal_rgb[i * 3U + 1U];
        int32_t db = b - (int32_t)g_doom_playpal_rgb[i * 3U + 2U];
        uint32_t d = (uint32_t)(dr * dr + dg * dg + db * db);
        if (d < best_d) {
            best_d = d;
            best = (uint8_t)i;
        }
    }
    vm->draw_color = best;
#endif
}

static uint32_t vm_next_rand(ucat_vm_t *vm) {
    uint32_t x = vm->rng_state ? vm->rng_state : 0x13579BDFUL;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    vm->rng_state = x;
    return x;
}

#if UCAT_ENABLE_COLOR
#ifndef UCAT_TI_FAST
#define UCAT_TI_FAST 0
#endif

#if UCAT_TI_FAST && (defined(__GNUC__) || defined(__clang__))
#define UCAT_NOINLINE __attribute__((noinline))
#else
#define UCAT_NOINLINE
#endif

static int ppu_fast_floor(float v) {
    int i = (int)v;
    return ((float)i > v) ? (i - 1) : i;
}

static uint8_t ppu_dist_shade(float dist) {
    if (dist < 2.2f) return 0U;
    if (dist < 4.2f) return 1U;
    if (dist < 6.8f) return 2U;
    if (dist < 10.0f) return 3U;
    return 4U;
}

static int8_t   s_ppu_tiles[512];
static uint8_t  s_ppu_door_q8[512];
static uint16_t s_ppu_row_off[32];

static UCAT_NOINLINE void ppu_cache_map(const ucat_num_t *mdata, uint16_t dim_x, uint16_t dim_y) {
    uint16_t total = (uint16_t)(dim_x * dim_y);
    uint16_t i;
    uint16_t r;
    if (total > 512U) total = 512U;
    for (i = 0U; i < total; i++) {
        float v = (float)mdata[i];
        int ti = ppu_fast_floor(v);
        s_ppu_tiles[i] = (int8_t)ti;
        if (ti == 9 || ti == 10) {
            int q = (int)((v - (float)ti) * 256.0f);
            s_ppu_door_q8[i] = (q < 0) ? 0U : ((q > 255) ? 255U : (uint8_t)q);
        }
    }
    for (r = 0U; r < dim_y && r < 32U; r++) {
        s_ppu_row_off[r] = (uint16_t)(r * dim_x);
    }
}

static UCAT_NOINLINE void ppu_bg(ucat_vm_t *vm, float pa, int32_t mode, int32_t tint) {
    vm->color_mode = 1U;
    uint16_t vp_pixels = (uint16_t)(UCAT_DISP_CW * 100U);
    if (tint == 1) {
        uint16_t i;
        for (i = 0U; i < vp_pixels; i++) {
            vm->cfb[i] = g_doom_tint_red[vm->cfb[i]];
        }
        return;
    }
    if (tint == 2) {
        uint16_t i;
        for (i = 0U; i < vp_pixels; i++) {
            vm->cfb[i] = g_doom_tint_gold[vm->cfb[i]];
        }
        return;
    }

    int32_t yaw_raw = (int32_t)(pa * ((float)DOOM_SKY_W / 6.2831853f));
    const uint8_t *cm = (mode > 0) ? &g_doom_colormap[256U] : &g_doom_colormap[0U];
#if UCAT_TI_FAST
    uint16_t yaw_off = (uint16_t)(yaw_raw & (int32_t)(DOOM_SKY_W - 1U));
    uint16_t y;
    for (y = 0U; y < 50U; y += 2U) {
        uint16_t sy = (uint16_t)(((uint32_t)y * DOOM_SKY_H) / 50U);
        uint8_t *d0 = &vm->cfb[(uint16_t)y * UCAT_DISP_CW];
        uint8_t *d1 = d0 + UCAT_DISP_CW;
        uint16_t x;
        for (x = 0U; x < UCAT_DISP_CW; x += 2U) {
            uint16_t sx = (uint16_t)((x + yaw_off) & (DOOM_SKY_W - 1U));
            uint8_t px = cm[g_doom_sky[sx * DOOM_SKY_H + sy]];
            *d0++ = px; *d0++ = px;
            *d1++ = px; *d1++ = px;
        }
    }
    (void)vp_pixels;
#else
    int32_t yaw_off = yaw_raw % (int32_t)DOOM_SKY_W;
    if (yaw_off < 0) yaw_off += (int32_t)DOOM_SKY_W;
    uint16_t y;
    for (y = 0U; y < 50U; y++) {
        uint32_t sy = ((uint32_t)y * DOOM_SKY_H) / 50U;
        uint8_t *dst = &vm->cfb[(uint32_t)y * UCAT_DISP_CW];
        uint16_t x;
        for (x = 0U; x < UCAT_DISP_CW; x++) {
            uint32_t sx = ((uint32_t)x + (uint32_t)yaw_off) & (DOOM_SKY_W - 1U);
            dst[x] = cm[g_doom_sky[sx * DOOM_SKY_H + sy]];
        }
    }
    uint8_t floor_base = g_doom_colormap[4U * 256U + g_doom_flats[0]];
    memset(&vm->cfb[50U * UCAT_DISP_CW], floor_base, 50U * UCAT_DISP_CW);
#endif
}

#if UCAT_TI_FAST
static const float k_ti_row_dist[25] = {
    33.33333f, 16.66667f, 10.00000f,  7.14286f,  5.55556f,
     4.54545f,  3.84615f,  3.33333f,  2.94118f,  2.63158f,
     2.38095f,  2.17391f,  2.00000f,  1.85185f,  1.72414f,
     1.61290f,  1.51515f,  1.42857f,  1.35135f,  1.28205f,
     1.21951f,  1.16279f,  1.11111f,  1.06383f,  1.02041f
};
static const uint8_t k_ti_row_sh[25] = {
    4U, 4U, 4U, 3U, 2U, 2U, 1U, 1U, 1U, 1U, 1U, 0U, 0U,
    0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U, 0U
};
#endif

static UCAT_NOINLINE void ppu_raycast(ucat_vm_t *vm, uint8_t map_id, uint8_t zb_id,
                                      float px, float py, float pa, int32_t anim) {
    vm->color_mode = 1U;
    if (map_id >= vm->prog->array_count || zb_id >= vm->prog->array_count) {
        return;
    }
    const ucat_array_info_t *mi = &vm->prog->arrays[map_id];
    const ucat_array_info_t *zi = &vm->prog->arrays[zb_id];
    const ucat_num_t *mdata = vm->ary_pool + mi->base;
    ucat_num_t *zb = vm->ary_pool + zi->base;
    uint16_t dim_x = mi->dim_x;
    uint16_t dim_y = mi->dim_y;

    float dir_x = cosf(pa);
    float dir_y = sinf(pa);
    float plane_x = -dir_y * 0.62f;
    float plane_y = dir_x * 0.62f;

    vm->cam_px = (ucat_num_t)px;
    vm->cam_py = (ucat_num_t)py;
    vm->cam_pa = (ucat_num_t)pa;
    vm->cam_dx = dir_x;
    vm->cam_dy = dir_y;
    vm->cam_zb_ary = zb_id;

    ppu_cache_map(mdata, dim_x, dim_y);

    float rx0 = dir_x - plane_x;
    float ry0 = dir_y - plane_y;
    float rx1 = dir_x + plane_x;
    float ry1 = dir_y + plane_y;
    uint16_t nuk_off = (uint16_t)((anim >> 1) & 31);

#if UCAT_TI_FAST
    /* 1. Downscaled 80x50 Fixed-Point 12.12 Visplane Pass (native 24-bit int on eZ80, ZERO floorf) */
    uint8_t ri;
    for (ri = 0U; ri < 25U; ri++) {
        float row_dist = k_ti_row_dist[ri];
        const uint8_t *cm = &g_doom_colormap[(uint16_t)k_ti_row_sh[ri] * 256U];

        int fx  = (int)((px + row_dist * rx0) * 4096.0f);
        int fy  = (int)((py + row_dist * ry0) * 4096.0f);
        int dfx = (int)(row_dist * (rx1 - rx0) * (4096.0f / 80.0f));
        int dfy = (int)(row_dist * (ry1 - ry0) * (4096.0f / 80.0f));

        uint16_t fy_row = (uint16_t)(50U + (uint16_t)ri * 2U);
        uint16_t cy_row = (uint16_t)(48U - (uint16_t)ri * 2U);
        uint8_t *fp0 = &vm->cfb[fy_row * UCAT_DISP_CW];
        uint8_t *fp1 = fp0 + UCAT_DISP_CW;
        uint8_t *cp0 = &vm->cfb[cy_row * UCAT_DISP_CW];
        uint8_t *cp1 = cp0 + UCAT_DISP_CW;

        uint8_t col;
        for (col = 0U; col < 80U; col++) {
            int mgx = fx >> 12;
            int mgy = fy >> 12;
            int8_t cell_i = 0;
            if ((unsigned int)mgx < (unsigned int)dim_x && (unsigned int)mgy < (unsigned int)dim_y) {
                cell_i = s_ppu_tiles[s_ppu_row_off[mgy] + (uint16_t)mgx];
            }
            uint16_t tu = (uint16_t)(((unsigned int)fx >> 7) & 31U);
            uint16_t tv = (uint16_t)(((unsigned int)fy >> 7) & 31U);
            uint8_t fpix;
            if (cell_i == -2) {
                uint16_t nu = (uint16_t)((tu + (nuk_off >> 1)) & 31U);
                uint16_t nv = (uint16_t)((tv + nuk_off) & 31U);
                fpix = g_doom_flats[2048U + (nv << 5) + nu];
            } else {
                fpix = cm[g_doom_flats[(tv << 5) + tu]];
            }
            *fp0++ = fpix; *fp0++ = fpix;
            *fp1++ = fpix; *fp1++ = fpix;
            if (cell_i >= 0) {
                uint8_t cpix = cm[g_doom_flats[1024U + (tv << 5) + tu]];
                *cp0++ = cpix; *cp0++ = cpix;
                *cp1++ = cpix; *cp1++ = cpix;
            } else {
                cp0 += 2;
                cp1 += 2;
            }
            fx += dfx;
            fy += dfy;
        }
    }

    /* 2. Downscaled 80-Column 12.12 Fixed-Point Wall DDA (2x1 crisp vertical strips) */
    int gx0 = ppu_fast_floor(px);
    int gy0 = ppu_fast_floor(py);
    float px_rem_l = px - (float)gx0;
    float px_rem_r = (float)(gx0 + 1) - px;
    float py_rem_l = py - (float)gy0;
    float py_rem_r = (float)(gy0 + 1) - py;

    uint16_t col;
    for (col = 0U; col < 80U; col++) {
        uint16_t x = (uint16_t)(col << 1);
        float cam = ((float)col * (2.0f / 79.0f)) - 1.0f;
        float rrx = dir_x + plane_x * cam;
        float rry = dir_y + plane_y * cam;
        if (fabsf(rrx) < 0.004f) rrx = (rrx < 0.0f) ? -0.004f : 0.004f;
        if (fabsf(rry) < 0.004f) rry = (rry < 0.0f) ? -0.004f : 0.004f;

        int ddx = (int)fabsf(4096.0f / rrx);
        int ddy = (int)fabsf(4096.0f / rry);
        int gx = gx0, gy = gy0;
        int sx, sy, sdx, sdy;
        if (rrx < 0.0f) { sx = -1; sdx = (int)(px_rem_l * (float)ddx); }
        else            { sx =  1; sdx = (int)(px_rem_r * (float)ddx); }
        if (rry < 0.0f) { sy = -1; sdy = (int)(py_rem_l * (float)ddy); }
        else            { sy =  1; sdy = (int)(py_rem_r * (float)ddy); }

        uint8_t hit = 0U, side = 0U;
        uint8_t tex_id = 0U;
        int perp_q12 = 65536;
        float u_norm = 0.0f;
        uint8_t step_n;
        for (step_n = 0U; step_n < 36U; step_n++) {
            if (sdx < sdy) {
                sdx += ddx;
                gx += sx;
                side = 0U;
            } else {
                sdy += ddy;
                gy += sy;
                side = 1U;
            }
            if ((unsigned int)gx >= (unsigned int)dim_x || (unsigned int)gy >= (unsigned int)dim_y) {
                perp_q12 = (side == 0U) ? (sdx - ddx) : (sdy - ddy);
                hit = 1U;
                tex_id = 0U;
                break;
            }
            uint16_t tidx = (uint16_t)(s_ppu_row_off[gy] + (uint16_t)gx);
            int8_t tile = s_ppu_tiles[tidx];
            if (tile >= 1) {
                int pq = (side == 0U) ? (sdx - ddx) : (sdy - ddy);
                if (pq < 205) pq = 205;
                float perp = (float)pq * (1.0f / 4096.0f);
                float wall_x = (side == 0U) ? (py + perp * rry) : (px + perp * rrx);
                u_norm = wall_x - (float)ppu_fast_floor(wall_x);
                if (tile == 9 || tile == 10) {
                    float frac = (float)s_ppu_door_q8[tidx] * (1.0f / 256.0f);
                    if (u_norm < frac) continue;
                    u_norm -= frac;
                    tex_id = (tile == 9) ? 4U : 5U;
                } else {
                    if ((side == 0U && rrx < 0.0f) || (side == 1U && rry > 0.0f)) {
                        u_norm = 1.0f - u_norm;
                    }
                    tex_id = (uint8_t)(tile - 1);
                    if (tex_id >= DOOM_WALL_COUNT) tex_id = 0U;
                }
                perp_q12 = pq;
                hit = 1U;
                break;
            }
        }

        if (!hit) {
            if (x + 1U < zi->size) {
                zb[x] = 24.0f;
                zb[x + 1U] = 24.0f;
            }
            continue;
        }
        if (perp_q12 < 492) perp_q12 = 492;
        float dist = (float)perp_q12 * (1.0f / 4096.0f);
        if (x + 1U < zi->size) {
            zb[x] = (ucat_num_t)dist;
            zb[x + 1U] = (ucat_num_t)dist;
        }

        int line_h = (int)(409600L / (long)perp_q12);
        if (line_h < 1) line_h = 1;
        int wtop = 50 - (line_h >> 1);
        int wbot = wtop + line_h - 1;
        int y_s = (wtop < 0) ? 0 : wtop;
        int y_e = (wbot > 99) ? 99 : wbot;

        uint8_t sh = ppu_dist_shade(dist);
        if (side == 1U && sh < 4U) sh++;
        if (tex_id == 6U || tex_id == 7U) {
            if (sh > 1U) sh = 1U;
        }

        uint16_t u_idx = (uint16_t)((int)(u_norm * (float)DOOM_WALL_SIZE)) & (DOOM_WALL_SIZE - 1U);
        const uint8_t *tcol = &g_doom_walls[((uint16_t)tex_id * DOOM_WALL_SIZE + u_idx) * DOOM_WALL_SIZE];
        const uint8_t *cm = &g_doom_colormap[(uint16_t)sh * 256U];

        int dv = (int)(((long)DOOM_WALL_SIZE << 12) / (long)line_h);
        int v_pos = (y_s - wtop) * dv;
        uint8_t *dp = &vm->cfb[(uint16_t)y_s * UCAT_DISP_CW + x];
        int cy;
        for (cy = y_s; cy <= y_e; cy++) {
            uint8_t px_w = cm[tcol[((unsigned int)v_pos >> 12) & (DOOM_WALL_SIZE - 1U)]];
            dp[0] = px_w;
            dp[1] = px_w;
            dp += UCAT_DISP_CW;
            v_pos += dv;
        }
    }
#else
    /* 1. Symmetric Textured Visplane Pass (Full 160x100 PC/Reference) */
    uint16_t dy_row;
    for (dy_row = 1U; dy_row <= 49U; dy_row++) {
        float row_dist = 50.0f / (float)dy_row;
        uint8_t sh = ppu_dist_shade(row_dist);
        const uint8_t *cm = &g_doom_colormap[(uint32_t)sh * 256U];

        int32_t fx = (int32_t)((px + row_dist * rx0) * 65536.0f);
        int32_t fy = (int32_t)((py + row_dist * ry0) * 65536.0f);
        int32_t dfx = (int32_t)(row_dist * (rx1 - rx0) * (65536.0f / (float)UCAT_DISP_CW));
        int32_t dfy = (int32_t)(row_dist * (ry1 - ry0) * (65536.0f / (float)UCAT_DISP_CW));

        uint8_t *f_row = &vm->cfb[(50U + dy_row) * UCAT_DISP_CW];
        uint8_t *c_row = &vm->cfb[(50U - dy_row) * UCAT_DISP_CW];
        uint16_t x;
        for (x = 0U; x < UCAT_DISP_CW; x++) {
            int32_t mgx = fx >> 16;
            int32_t mgy = fy >> 16;
            int32_t cell_i = 0;
            if ((uint32_t)mgx < (uint32_t)dim_x && (uint32_t)mgy < (uint32_t)dim_y) {
                cell_i = s_ppu_tiles[s_ppu_row_off[mgy] + (uint16_t)mgx];
            }
            uint32_t tu = ((uint32_t)(fx >> 11)) & 31U;
            uint32_t tv = ((uint32_t)(fy >> 11)) & 31U;
            if (cell_i == -2) {
                uint32_t nu = (tu + (nuk_off >> 1)) & 31U;
                uint32_t nv = (tv + nuk_off) & 31U;
                f_row[x] = g_doom_flats[2U * 1024U + (nv << 5) + nu];
            } else {
                f_row[x] = cm[g_doom_flats[(tv << 5) + tu]];
            }
            if (cell_i >= 0) {
                c_row[x] = cm[g_doom_flats[1024U + (tv << 5) + tu]];
            }
            fx += dfx;
            fy += dfy;
        }
    }

    /* 2. 160-Column Textured Wall & Sliding Door Raycaster */
    uint16_t x;
    for (x = 0U; x < UCAT_DISP_CW; x++) {
        float cam = ((float)x * (2.0f / (float)(UCAT_DISP_CW - 1U))) - 1.0f;
        float rrx = dir_x + plane_x * cam;
        float rry = dir_y + plane_y * cam;
        if (fabsf(rrx) < 1e-5f) rrx = (rrx < 0.0f) ? -1e-5f : 1e-5f;
        if (fabsf(rry) < 1e-5f) rry = (rry < 0.0f) ? -1e-5f : 1e-5f;

        float ddx = fabsf(1.0f / rrx);
        float ddy = fabsf(1.0f / rry);
        int32_t gx = ppu_fast_floor(px);
        int32_t gy = ppu_fast_floor(py);

        int32_t sx = 1, sy = 1;
        float sdx, sdy;
        if (rrx < 0.0f) {
            sx = -1;
            sdx = (px - (float)gx) * ddx;
        } else {
            sdx = ((float)(gx + 1) - px) * ddx;
        }
        if (rry < 0.0f) {
            sy = -1;
            sdy = (py - (float)gy) * ddy;
        } else {
            sdy = ((float)(gy + 1) - py) * ddy;
        }

        uint8_t hit = 0U, side = 0U;
        uint32_t tex_id = 0U;
        float dist = 16.0f;
        float u_norm = 0.0f;
        uint8_t step_n;
        for (step_n = 0U; step_n < 38U; step_n++) {
            if (sdx < sdy) {
                sdx += ddx;
                gx += sx;
                side = 0U;
            } else {
                sdy += ddy;
                gy += sy;
                side = 1U;
            }
            if ((uint32_t)gx >= (uint32_t)dim_x || (uint32_t)gy >= (uint32_t)dim_y) {
                dist = (side == 0U) ? (sdx - ddx) : (sdy - ddy);
                hit = 1U;
                tex_id = 0U;
                break;
            }
            uint16_t tidx = (uint16_t)(s_ppu_row_off[gy] + (uint16_t)gx);
            int32_t tile = s_ppu_tiles[tidx];
            if (tile >= 1) {
                float perp = (side == 0U) ? (sdx - ddx) : (sdy - ddy);
                if (perp < 0.05f) perp = 0.05f;
                float wall_x = (side == 0U) ? (py + perp * rry) : (px + perp * rrx);
                u_norm = wall_x - (float)ppu_fast_floor(wall_x);
                if (tile == 9 || tile == 10) {
                    float frac = (float)s_ppu_door_q8[tidx] * (1.0f / 256.0f);
                    if (u_norm < frac) {
                        continue;
                    }
                    u_norm -= frac;
                    tex_id = (tile == 9) ? 4U : 5U;
                } else {
                    if ((side == 0U && rrx < 0.0f) || (side == 1U && rry > 0.0f)) {
                        u_norm = 1.0f - u_norm;
                    }
                    tex_id = (uint32_t)(tile - 1);
                    if (tex_id >= DOOM_WALL_COUNT) tex_id = 0U;
                }
                dist = perp;
                hit = 1U;
                break;
            }
        }

        if (!hit) {
            if (x < zi->size) zb[x] = 24.0f;
            continue;
        }
        if (dist < 0.12f) dist = 0.12f;
        if (x < zi->size) zb[x] = (ucat_num_t)dist;

        int32_t line_h = (int32_t)(100.0f / dist);
        if (line_h < 1) line_h = 1;
        int32_t wtop = 50 - (line_h >> 1);
        int32_t wbot = wtop + line_h - 1;
        int32_t y_s = (wtop < 0) ? 0 : wtop;
        int32_t y_e = (wbot > 99) ? 99 : wbot;

        uint8_t sh = ppu_dist_shade(dist);
        if (side == 1U && sh < 4U) sh++;
        if (tex_id == 6U || tex_id == 7U) {
            if (sh > 1U) sh = 1U;
        }

        uint32_t u_idx = (uint32_t)(u_norm * (float)DOOM_WALL_SIZE) & (DOOM_WALL_SIZE - 1U);
        const uint8_t *tcol = &g_doom_walls[(tex_id * DOOM_WALL_SIZE + u_idx) * DOOM_WALL_SIZE];
        const uint8_t *cm = &g_doom_colormap[(uint32_t)sh * 256U];

        int32_t dv = (int32_t)(((float)DOOM_WALL_SIZE / (float)line_h) * 65536.0f);
        int32_t v_pos = (y_s - wtop) * dv;
        int32_t cy;
        for (cy = y_s; cy <= y_e; cy++) {
            vm->cfb[(uint32_t)cy * UCAT_DISP_CW + x] = cm[tcol[((uint32_t)v_pos >> 16) & (DOOM_WALL_SIZE - 1U)]];
            v_pos += dv;
        }
    }
#endif
}

static UCAT_NOINLINE void ppu_sprite3d(ucat_vm_t *vm, int32_t spr_id, float wx, float wy, int32_t shade_arg) {
    vm->color_mode = 1U;
    if (spr_id < 0 || (uint32_t)spr_id >= DOOM_SPR_COUNT) return;
    if (vm->cam_zb_ary >= vm->prog->array_count) return;

    const ucat_array_info_t *zi = &vm->prog->arrays[vm->cam_zb_ary];
    const ucat_num_t *zb = vm->ary_pool + zi->base;

    float px = (float)vm->cam_px;
    float py = (float)vm->cam_py;
    float dir_x = vm->cam_dx;
    float dir_y = vm->cam_dy;
    float dx = wx - px;
    float dy = wy - py;

    float tz = dir_x * dx + dir_y * dy;
    if (tz <= 0.22f) return;

    float tx = (dir_x * dy - dir_y * dx) / 0.62f;
    int32_t sx_center = (int32_t)((1.0f + tx / tz) * ((float)UCAT_DISP_CW * 0.5f));

    const doom_img_desc_t *desc = &g_doom_spr_desc[spr_id];
    int32_t dw = (int32_t)desc->w;
    int32_t dh = (int32_t)desc->h;

    int32_t sh_px = (int32_t)((100.0f / tz) * ((float)dh / 32.0f));
    if (sh_px < 2) return;
    int32_t sw_px = (int32_t)((float)sh_px * ((float)dw / (float)dh));
    if (sw_px < 1) sw_px = 1;

    int32_t y0, y1;
    if (spr_id == 10) {
        y0 = 50 - (sh_px >> 1);
        y1 = y0 + sh_px;
    } else {
        y1 = (int32_t)(50.0f + 50.0f / tz);
        y0 = y1 - sh_px;
    }

    int32_t x0 = sx_center - (sw_px >> 1);
    int32_t x1 = x0 + sw_px;
    if (x1 <= 0 || x0 >= (int32_t)UCAT_DISP_CW) return;

    int32_t cx_s = (x0 < 0) ? 0 : x0;
    int32_t cx_e = (x1 > (int32_t)UCAT_DISP_CW) ? (int32_t)UCAT_DISP_CW : x1;
    int32_t cy_s = (y0 < 0) ? 0 : y0;
    int32_t cy_e = (y1 > 100) ? 100 : y1;
    if (cx_s >= cx_e || cy_s >= cy_e) return;

#if UCAT_TI_FAST
    cx_s &= ~1;
    if (cx_s >= cx_e) return;
    uint8_t visible = 0U;
    int32_t chk;
    for (chk = cx_s; chk < cx_e; chk += 2) {
        if ((uint16_t)chk < zi->size && tz < (float)zb[chk]) {
            visible = 1U;
            break;
        }
    }
    if (!visible) return;
#else
    uint8_t visible = 0U;
    int32_t chk;
    for (chk = cx_s; chk < cx_e; chk++) {
        if ((uint16_t)chk < zi->size && tz < (float)zb[chk]) {
            visible = 1U;
            break;
        }
    }
    if (!visible) return;
#endif

    const uint8_t *sdata = &g_doom_spr_pixels[desc->off];
#ifdef DOOM_ASSET_PACKBITS
    static uint8_t s_spr_scratch[1024];
    uint16_t total_px = (uint16_t)((uint16_t)dw * (uint16_t)dh);
    uint16_t out_p = 0U, in_p = 0U;
    while (out_p < total_px) {
        uint8_t hdr = sdata[in_p++];
        if (hdr < 128U) {
            uint16_t cnt = (uint16_t)hdr + 1U;
            while (cnt-- > 0U && out_p < total_px) {
                s_spr_scratch[out_p++] = sdata[in_p++];
            }
        } else {
            uint16_t cnt = 257U - (uint16_t)hdr;
            uint8_t val = sdata[in_p++];
            while (cnt-- > 0U && out_p < total_px) {
                s_spr_scratch[out_p++] = val;
            }
        }
    }
    sdata = s_spr_scratch;
#endif

    uint8_t sh = (shade_arg >= 0 && shade_arg <= 4) ? (uint8_t)shade_arg : ppu_dist_shade(tz);
    const uint8_t *cm = &g_doom_colormap[(uint16_t)sh * 256U];

    int dv = (int)(((long)dh << 12) / (long)sh_px);
    int du = (int)(((long)dw << 12) / (long)sw_px);
    int v_start = (int)(cy_s - y0) * dv;

#if UCAT_TI_FAST
    int u_pos = (int)(cx_s - x0) * du;
    int du2 = du * 2;
    int32_t cx;
    for (cx = cx_s; cx < cx_e; cx += 2) {
        if ((uint16_t)cx < zi->size && tz < (float)zb[cx]) {
            int u = u_pos >> 12;
            if ((unsigned int)u < (unsigned int)dw) {
                int v_pos = v_start;
                uint8_t *dp = &vm->cfb[(uint16_t)cy_s * UCAT_DISP_CW + (uint16_t)cx];
                uint8_t write_pair = (cx + 1 < (int32_t)UCAT_DISP_CW) ? 1U : 0U;
                int32_t cy;
                for (cy = cy_s; cy < cy_e; cy++) {
                    int v = v_pos >> 12;
                    if ((unsigned int)v < (unsigned int)dh) {
                        uint8_t pix = sdata[v * dw + u];
                        if (pix != DOOM_TRANSPARENT_IDX) {
                            uint8_t col_c = cm[pix];
                            dp[0] = col_c;
                            if (write_pair) dp[1] = col_c;
                        }
                    }
                    dp += UCAT_DISP_CW;
                    v_pos += dv;
                }
            }
        }
        u_pos += du2;
    }
#else
    int u_pos = (int)(cx_s - x0) * du;
    int32_t cx;
    for (cx = cx_s; cx < cx_e; cx++) {
        if ((uint16_t)cx < zi->size && tz < (float)zb[cx]) {
            int u = u_pos >> 12;
            if ((unsigned int)u < (unsigned int)dw) {
                int v_pos = v_start;
                uint8_t *dp = &vm->cfb[(uint32_t)cy_s * UCAT_DISP_CW + (uint32_t)cx];
                int32_t cy;
                for (cy = cy_s; cy < cy_e; cy++) {
                    int v = v_pos >> 12;
                    if ((unsigned int)v < (unsigned int)dh) {
                        uint8_t pix = sdata[v * dw + u];
                        if (pix != DOOM_TRANSPARENT_IDX) {
                            *dp = cm[pix];
                        }
                    }
                    dp += UCAT_DISP_CW;
                    v_pos += dv;
                }
            }
        }
        u_pos += du;
    }
#endif
}

static UCAT_NOINLINE void ppu_blit_single(ucat_vm_t *vm, uint8_t img_id, int32_t sx, int32_t sy) {
    const doom_img_desc_t *desc = &g_doom_hud_desc[img_id];
    const uint8_t *sdata = &g_doom_hud_pixels[desc->off];
    int32_t w = (int32_t)desc->w;
    int32_t h = (int32_t)desc->h;
#ifdef DOOM_ASSET_PACKBITS
    if (img_id == 10U && sx == 0 && sy >= 0 && (sy + h) <= (int32_t)UCAT_DISP_CH && w == (int32_t)UCAT_DISP_CW) {
        static uint8_t s_stbar_cache[3200];
        static uint8_t s_stbar_ready = 0U;
        if (!s_stbar_ready) {
            uint16_t out_p = 0U, in_p = 0U;
            while (out_p < 3200U) {
                uint8_t hdr = sdata[in_p++];
                if (hdr < 128U) {
                    uint16_t cnt = (uint16_t)hdr + 1U;
                    while (cnt-- > 0U && out_p < 3200U) {
                        s_stbar_cache[out_p++] = sdata[in_p++];
                    }
                } else {
                    uint16_t cnt = 257U - (uint16_t)hdr;
                    uint8_t val = sdata[in_p++];
                    while (cnt-- > 0U && out_p < 3200U) {
                        s_stbar_cache[out_p++] = val;
                    }
                }
            }
            s_stbar_ready = 1U;
        }
        memcpy(&vm->cfb[(uint16_t)sy * UCAT_DISP_CW], s_stbar_cache, 3200U);
        return;
    }

    int32_t lx = 0, ly = 0;
    uint16_t in_p = 0U;
    while (ly < h) {
        uint8_t hdr = sdata[in_p++];
        if (hdr < 128U) {
            uint16_t cnt = (uint16_t)hdr + 1U;
            while (cnt-- > 0U && ly < h) {
                uint8_t pix = sdata[in_p++];
                if (pix != DOOM_TRANSPARENT_IDX) {
                    int32_t dx = sx + lx, dy = sy + ly;
                    if ((uint32_t)dx < (uint32_t)UCAT_DISP_CW && (uint32_t)dy < (uint32_t)UCAT_DISP_CH) {
                        vm->cfb[(uint32_t)dy * UCAT_DISP_CW + (uint32_t)dx] = pix;
                    }
                }
                if (++lx >= w) { lx = 0; ly++; }
            }
        } else {
            uint16_t cnt = 257U - (uint16_t)hdr;
            uint8_t val = sdata[in_p++];
            if (val == DOOM_TRANSPARENT_IDX) {
                int32_t adv = lx + (int32_t)cnt;
                ly += adv / w;
                lx = adv % w;
            } else {
                while (cnt-- > 0U && ly < h) {
                    int32_t dx = sx + lx, dy = sy + ly;
                    if ((uint32_t)dx < (uint32_t)UCAT_DISP_CW && (uint32_t)dy < (uint32_t)UCAT_DISP_CH) {
                        vm->cfb[(uint32_t)dy * UCAT_DISP_CW + (uint32_t)dx] = val;
                    }
                    if (++lx >= w) { lx = 0; ly++; }
                }
            }
        }
    }
#else
    int32_t y;
    for (y = 0; y < h; y++) {
        int32_t dy = sy + y;
        if ((uint32_t)dy >= (uint32_t)UCAT_DISP_CH) continue;
        int32_t x;
        for (x = 0; x < w; x++) {
            int32_t dx = sx + x;
            if ((uint32_t)dx >= (uint32_t)UCAT_DISP_CW) continue;
            uint8_t pix = sdata[y * w + x];
            if (pix != DOOM_TRANSPARENT_IDX) {
                vm->cfb[(uint32_t)dy * UCAT_DISP_CW + (uint32_t)dx] = pix;
            }
        }
    }
#endif
}

static UCAT_NOINLINE void ppu_blit2d(ucat_vm_t *vm, int32_t img_id, int32_t sx, int32_t sy, int32_t opt) {
    vm->color_mode = 1U;
    if (img_id == -1) {
        int32_t val = (opt < 0) ? 0 : opt;
        if (val > 999) val = 999;
        int32_t cur_x = sx;
        do {
            uint8_t digit = (uint8_t)(val % 10);
            cur_x -= 6;
            ppu_blit_single(vm, (uint8_t)(20U + digit), cur_x, sy);
            val /= 10;
        } while (val > 0);
        return;
    }
    if (img_id >= 0 && (uint32_t)img_id < DOOM_HUD_COUNT) {
        (void)opt;
        ppu_blit_single(vm, (uint8_t)img_id, sx, sy);
    }
}
#endif /* UCAT_ENABLE_COLOR */

/* --------------------------------------------------------------------------
 * Virtual Machine Initialization, Interrupts & Execution Loop
 * -------------------------------------------------------------------------- */

static uint32_t vm_now_ms(ucat_vm_t *vm) {
    if (vm->hal && vm->hal->millis) {
        return vm->hal->millis(vm->user_ctx);
    }
    return default_millis(vm->user_ctx);
}

static void vm_sleep_ms(ucat_vm_t *vm, uint32_t ms) {
    if (vm->hal && vm->hal->delay_ms) {
        vm->hal->delay_ms(vm->user_ctx, ms);
    } else {
        default_delay_ms(vm->user_ctx, ms);
    }
}

static void vm_draw_tilemap(ucat_vm_t *vm, uint8_t map_id, uint8_t tiles_id,
                            int32_t cam_x, int32_t cam_y, int32_t tile_sz, int32_t opt) {
    if (!vm || !vm->prog || map_id >= vm->prog->array_count) return;
    const ucat_array_info_t *mi = &vm->prog->arrays[map_id];
    const ucat_array_info_t *ti = (tiles_id < vm->prog->array_count) ? &vm->prog->arrays[tiles_id] : mi;
    const ucat_num_t *mdata = vm->ary_pool + mi->base;
    const ucat_num_t *tdata = vm->ary_pool + ti->base;
    uint8_t use_custom = (uint8_t)((tiles_id != map_id) && (ti->size >= (uint16_t)(tile_sz * tile_sz * 2)));
    if (tile_sz < 4) tile_sz = 4;
    if (tile_sz > 32) tile_sz = 32;
#if UCAT_ENABLE_COLOR
    if ((opt & 1) == 0) vm->color_mode = 1U;
    int32_t vw = vm->color_mode ? (int32_t)UCAT_DISP_CW : (int32_t)UCAT_DISP_W;
    int32_t vh = vm->color_mode ? (int32_t)UCAT_DISP_CH : (int32_t)UCAT_DISP_H;
#else
    int32_t vw = (int32_t)UCAT_DISP_W;
    int32_t vh = (int32_t)UCAT_DISP_H;
#endif
    int32_t sy;
    for (sy = 0; sy < vh; sy++) {
        int32_t wy = sy + cam_y;
        if (wy < 0) continue;
        int32_t ty = wy / tile_sz;
        if (ty >= (int32_t)mi->dim_y) continue;
        int32_t py = wy % tile_sz;
        int32_t sx;
        for (sx = 0; sx < vw; sx++) {
            int32_t wx = sx + cam_x;
            if (wx < 0) continue;
            int32_t tx = wx / tile_sz;
            if (tx >= (int32_t)mi->dim_x) continue;
            int32_t tid = (int32_t)mdata[(uint32_t)ty * mi->dim_x + (uint32_t)tx];
            if (tid <= 0 && (opt & 2) == 0) continue;
            if (tid < 0) tid = 0;
            int32_t px = wx % tile_sz;
            uint8_t pix = 0U;
            uint8_t border = (uint8_t)(px == 0 || py == 0 || px == tile_sz - 1 || py == tile_sz - 1);
            if (use_custom) {
                uint32_t idx = (uint32_t)tid * (uint32_t)(tile_sz * tile_sz) + (uint32_t)py * (uint32_t)tile_sz + (uint32_t)px;
                if (idx < ti->size) {
                    int32_t iv = (int32_t)tdata[idx];
                    if (iv <= 0 && (opt & 2) == 0) continue;
                    pix = (uint8_t)(iv & 0xFF);
                }
            } else {
                if (tid == 1) pix = border ? 186U : 178U;      /* brick */
                else if (tid == 2) pix = (py < 3) ? 114U : 134U; /* grass + soil */
                else if (tid == 3) pix = border ? 94U : 102U;    /* stone block */
                else if (tid == 4) pix = border ? 160U : 231U;   /* gold block */
                else if (tid == 5) pix = (px < 2 || px >= tile_sz - 2) ? 112U : 120U; /* pipe */
                else if (tid == 6) pix = (((px + py) & 2) ? 176U : 224U); /* hazard/lava */
                else pix = (uint8_t)((48 + tid * 29 + (border ? 12 : 0)) & 0xFF);
            }
#if UCAT_ENABLE_COLOR
            if (vm->color_mode) {
                vm->cfb[(uint32_t)sy * UCAT_DISP_CW + (uint32_t)sx] = pix;
                continue;
            }
#endif
            (void)pix;
            if ((tid == 1 && !border) || (tid == 2 && py < 3) || ((tid >= 3) && (((px ^ py) & 1) == 0 || border))) {
                fb_set_pixel(vm->fb, sx, sy);
            }
        }
    }
}

static void vm_draw_sprite2d(ucat_vm_t *vm, uint8_t sheet_id, int32_t spr_id,
                             int32_t sx, int32_t sy, int32_t sz, int32_t flags) {
    if (!vm || !vm->prog) return;
    if (sz < 4) sz = 8;
    if (sz > 32) sz = 32;
    int32_t scale = (flags & 4) ? 2 : 1;
    uint8_t flip_x = (uint8_t)(flags & 1);
    uint8_t flip_y = (uint8_t)(flags & 2);
    const ucat_array_info_t *si = (sheet_id < vm->prog->array_count) ? &vm->prog->arrays[sheet_id] : NULL;
    uint8_t has_sheet = (uint8_t)(si && (flags & 16) == 0 && si->size >= (uint16_t)(sz * sz));
#if UCAT_ENABLE_COLOR
    vm->color_mode = 1U;
    int32_t vw = (int32_t)UCAT_DISP_CW, vh = (int32_t)UCAT_DISP_CH;
#else
    int32_t vw = (int32_t)UCAT_DISP_W, vh = (int32_t)UCAT_DISP_H;
#endif
    int32_t py;
    for (py = 0; py < sz; py++) {
        int32_t src_y = flip_y ? (sz - 1 - py) : py;
        int32_t px;
        for (px = 0; px < sz; px++) {
            int32_t src_x = flip_x ? (sz - 1 - px) : px;
            uint8_t pix = 0U;
            if (has_sheet) {
                uint32_t idx = (uint32_t)((spr_id < 0 ? 0 : spr_id) * (sz * sz) + src_y * sz + src_x);
                if (idx >= si->size) continue;
                int32_t iv = (int32_t)vm->ary_pool[si->base + idx];
                if (iv <= 0) continue;
                pix = (uint8_t)(iv & 0xFF);
            } else {
                int32_t nx = (src_x * 8) / sz;
                int32_t ny = (src_y * 8) / sz;
                static const uint8_t hero_mask[8] = { 0x3C, 0x7E, 0x5A, 0x7E, 0x3C, 0x7E, 0x3C, 0x24 };
                static const uint8_t blob_mask[8] = { 0x00, 0x3C, 0x7E, 0xDB, 0xFF, 0xFF, 0x7E, 0x42 };
                static const uint8_t coin_mask[8] = { 0x18, 0x3C, 0x66, 0x66, 0x66, 0x66, 0x3C, 0x18 };
                const uint8_t *bm = (spr_id == 2 || spr_id == 6) ? blob_mask : ((spr_id == 3) ? coin_mask : hero_mask);
                if (((bm[ny & 7] >> (7 - (nx & 7))) & 1U) == 0U) continue;
                pix = (spr_id == 3) ? 231U : ((spr_id == 2) ? 176U : 200U);
            }
            int32_t dy_i;
            for (dy_i = 0; dy_i < scale; dy_i++) {
                int32_t dx_i;
                for (dx_i = 0; dx_i < scale; dx_i++) {
                    int32_t ox = sx + px * scale + dx_i;
                    int32_t oy = sy + py * scale + dy_i;
                    if ((uint32_t)ox >= (uint32_t)vw || (uint32_t)oy >= (uint32_t)vh) continue;
#if UCAT_ENABLE_COLOR
                    vm->cfb[(uint32_t)oy * UCAT_DISP_CW + (uint32_t)ox] = pix;
#else
                    (void)pix;
                    fb_set_pixel(vm->fb, ox, oy);
#endif
                }
            }
        }
    }
}

static void vm_cstr_copy(char *dst, size_t max_sz, const char *src) {
    if (!dst || max_sz == 0U) return;
    if (!src) { dst[0] = '\0'; return; }
    size_t slen = strlen(src);
    if (slen >= max_sz) slen = max_sz - 1U;
    if (slen > 0U) memcpy(dst, src, slen);
    dst[slen] = '\0';
}

static void vm_cstr_cat(char *dst, size_t max_sz, const char *src) {
    if (!dst || max_sz == 0U || !src) return;
    size_t dlen = strlen(dst);
    if (dlen + 1U >= max_sz) return;
    size_t rem = max_sz - 1U - dlen;
    size_t slen = strlen(src);
    if (slen > rem) slen = rem;
    if (slen > 0U) memcpy(dst + dlen, src, slen);
    dst[dlen + slen] = '\0';
}

static ucat_num_t vm_parse_num(const char *s) {
    if (!s) return 0.0f;
    while (*s == ' ' || *s == '\t' || *s == '\n' || *s == '\r') s++;
    double sign = 1.0;
    if (*s == '-') { sign = -1.0; s++; }
    else if (*s == '+') { s++; }
    double val = 0.0;
    while (*s >= '0' && *s <= '9') {
        val = val * 10.0 + (double)(*s - '0');
        s++;
    }
    if (*s == '.') {
        s++;
        double div = 10.0;
        while (*s >= '0' && *s <= '9') {
            val += (double)(*s - '0') / div;
            div *= 10.0;
            s++;
        }
    }
    return (ucat_num_t)(sign * val);
}

static ucat_num_t vm_exec_math_ext(uint8_t sub, ucat_num_t *stack, unsigned int *sp_io, ucat_err_t *out_err) {
    unsigned int sp = *sp_io;
    ucat_num_t a = 0.0f, b = 0.0f, c = 0.0f;
    *out_err = UCAT_OK;
    if (sub == 0U || sub == 4U || sub == 11U || sub == 12U) {
        if (sp < 2U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
        b = stack[--sp];
        a = stack[--sp];
    } else if (sub == 13U || sub == 14U) {
        if (sp < 3U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
        c = stack[--sp];
        b = stack[--sp];
        a = stack[--sp];
    } else {
        if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
        a = stack[--sp];
    }
    *sp_io = sp;

    float fa = (float)a, fb = (float)b, fc = (float)c;
    switch (sub) {
        case 0U: return (ucat_num_t)powf(fa, fb);
        case 1U:
            if (fa < -1.0001f || fa > 1.0001f) { *out_err = UCAT_ERR_DOMAIN; return 0.0f; }
            if (fa < -1.0f) fa = -1.0f; else if (fa > 1.0f) fa = 1.0f;
            return (ucat_num_t)asinf(fa);
        case 2U:
            if (fa < -1.0001f || fa > 1.0001f) { *out_err = UCAT_ERR_DOMAIN; return 0.0f; }
            if (fa < -1.0f) fa = -1.0f; else if (fa > 1.0f) fa = 1.0f;
            return (ucat_num_t)acosf(fa);
        case 3U: return (ucat_num_t)atanf(fa);
        case 4U: return (ucat_num_t)atan2f(fa, fb);
        case 5U:
            if (fa <= 0.0f) { *out_err = UCAT_ERR_DOMAIN; return 0.0f; }
            return (ucat_num_t)logf(fa);
        case 6U:
            if (fa <= 0.0f) { *out_err = UCAT_ERR_DOMAIN; return 0.0f; }
            return (ucat_num_t)log10f(fa);
        case 7U: return (ucat_num_t)expf(fa);
        case 8U: return (ucat_num_t)((fa >= 0.0f) ? floorf(fa + 0.5f) : ceilf(fa - 0.5f));
        case 9U: return (ucat_num_t)ceilf(fa);
        case 10U: return (fa > 0.0f) ? 1.0f : ((fa < 0.0f) ? -1.0f : 0.0f);
        case 11U: return (a < b) ? a : b;
        case 12U: return (a > b) ? a : b;
        case 13U: return (a < b) ? b : ((a > c) ? c : a);
        case 14U: return (ucat_num_t)(fa + (fb - fa) * fc);
        default: return 0.0f;
    }
}

static ucat_num_t g_ucat_comm_ring[2][64];
static uint16_t   g_ucat_comm_len[2] = { 0U, 0U };

static ucat_num_t vm_exec_sys_io(
    ucat_vm_t *vm, const ucat_program_t *prog, uint8_t sub, uint8_t arg0, uint8_t arg1,
    ucat_num_t *stack, unsigned int *sp_io, ucat_err_t *out_err
) {
    unsigned int sp = *sp_io;
    *out_err = UCAT_OK;
    const ucat_hal_t *hal = vm->hal;
    (void)prog;

    switch (sub) {
        case 0U: { /* FOPEN */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t h = (int32_t)stack[--sp];
            *sp_io = sp;
            if (h < 0 || (uint32_t)h >= UCAT_MAX_FILES) return 0.0f;
            const char *path = (arg0 < UCAT_MAX_STR_VARS) ? vm->str_vars[arg0] : vm->fmt_buf;
            if (strncmp(path, "appvar:", 7) == 0) {
                vm_cstr_copy(vm->vfile_names[h], sizeof(vm->vfile_names[h]), path);
                if ((arg1 & 3U) == 1U) vm->vfile_len[h] = 0U;
                vm->file_handles[h] = NULL;
                return 1.0f;
            }
#ifndef UCAT_NO_STDIO
            static const char * const modes[8] = { "r", "w", "a", "r+", "rb", "wb", "ab", "r+b" };
            if (vm->file_handles[h] != NULL) {
                fclose((FILE *)vm->file_handles[h]);
                vm->file_handles[h] = NULL;
            }
            FILE *fp = fopen(path, modes[arg1 & 7U]);
            if (!fp) return 0.0f;
            vm->file_handles[h] = (void *)fp;
            vm->vfile_names[h][0] = '\0';
            return 1.0f;
#else
            vm_cstr_copy(vm->vfile_names[h], sizeof(vm->vfile_names[h]), path);
            if ((arg1 & 3U) == 1U) vm->vfile_len[h] = 0U;
            return 1.0f;
#endif
        }

        case 1U: { /* FREAD */
            if (sp < 2U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t cnt = (int32_t)stack[--sp];
            int32_t h   = (int32_t)stack[--sp];
            *sp_io = sp;
            if (h < 0 || (uint32_t)h >= UCAT_MAX_FILES || cnt <= 0) return 0.0f;
#ifndef UCAT_NO_STDIO
            if (vm->file_handles[h] != NULL) {
                FILE *fp = (FILE *)vm->file_handles[h];
                if (arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                    size_t cap = (size_t)cnt;
                    if (cap >= UCAT_STR_VAR_LEN) cap = UCAT_STR_VAR_LEN - 1U;
                    size_t nread = fread(vm->str_vars[arg0], 1U, cap, fp);
                    vm->str_vars[arg0][nread] = '\0';
                    return (ucat_num_t)nread;
                }
                if (arg1 == 0U && arg0 < prog->array_count) {
                    const ucat_array_info_t *ary = &prog->arrays[arg0];
                    uint16_t lim = ((uint32_t)cnt > ary->size) ? ary->size : (uint16_t)cnt;
                    uint16_t i;
                    for (i = 0U; i < lim; i++) {
                        int ch = fgetc(fp);
                        if (ch == EOF) break;
                        vm->ary_pool[ary->base + i] = (ucat_num_t)(uint8_t)ch;
                    }
                    return (ucat_num_t)i;
                }
            }
#endif
            if (vm->vfile_names[h][0] != '\0') {
                uint16_t avail = vm->vfile_len[h];
                if ((uint16_t)cnt < avail) avail = (uint16_t)cnt;
                if (arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                    if (avail >= UCAT_STR_VAR_LEN) avail = UCAT_STR_VAR_LEN - 1U;
                    if (avail > 0U) memcpy(vm->str_vars[arg0], vm->vfile_data[h], avail);
                    vm->str_vars[arg0][avail] = '\0';
                    return (ucat_num_t)avail;
                }
                if (arg1 == 0U && arg0 < prog->array_count) {
                    const ucat_array_info_t *ary = &prog->arrays[arg0];
                    if (avail > ary->size) avail = ary->size;
                    uint16_t i;
                    for (i = 0U; i < avail; i++) vm->ary_pool[ary->base + i] = (ucat_num_t)vm->vfile_data[h][i];
                    return (ucat_num_t)avail;
                }
            }
            return 0.0f;
        }

        case 2U: { /* FWRITE */
            if (sp < 2U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t cnt = (int32_t)stack[--sp];
            int32_t h   = (int32_t)stack[--sp];
            *sp_io = sp;
            if (h < 0 || (uint32_t)h >= UCAT_MAX_FILES || cnt <= 0) return 0.0f;
#ifndef UCAT_NO_STDIO
            if (vm->file_handles[h] != NULL) {
                FILE *fp = (FILE *)vm->file_handles[h];
                if (arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                    size_t sl = strlen(vm->str_vars[arg0]);
                    size_t nw = ((size_t)cnt < sl) ? (size_t)cnt : sl;
                    size_t written = fwrite(vm->str_vars[arg0], 1U, nw, fp);
                    fflush(fp);
                    return (ucat_num_t)written;
                }
                if (arg1 == 0U && arg0 < prog->array_count) {
                    const ucat_array_info_t *ary = &prog->arrays[arg0];
                    uint16_t lim = ((uint32_t)cnt > ary->size) ? ary->size : (uint16_t)cnt;
                    uint16_t i;
                    for (i = 0U; i < lim; i++) {
                        fputc((int)(uint8_t)(int32_t)vm->ary_pool[ary->base + i], fp);
                    }
                    fflush(fp);
                    return (ucat_num_t)lim;
                }
            }
#endif
            if (vm->vfile_names[h][0] != '\0') {
                uint16_t lim = ((uint16_t)cnt > 256U) ? 256U : (uint16_t)cnt;
                if (arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                    size_t sl = strlen(vm->str_vars[arg0]);
                    if (sl < lim) lim = (uint16_t)sl;
                    if (lim > 0U) memcpy(vm->vfile_data[h], vm->str_vars[arg0], lim);
                    vm->vfile_len[h] = lim;
                    return (ucat_num_t)lim;
                }
                if (arg1 == 0U && arg0 < prog->array_count) {
                    const ucat_array_info_t *ary = &prog->arrays[arg0];
                    if (ary->size < lim) lim = ary->size;
                    uint16_t i;
                    for (i = 0U; i < lim; i++) vm->vfile_data[h][i] = (uint8_t)(int32_t)vm->ary_pool[ary->base + i];
                    vm->vfile_len[h] = lim;
                    return (ucat_num_t)lim;
                }
            }
            return 0.0f;
        }

        case 3U: { /* FCLOSE */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t h = (int32_t)stack[--sp];
            *sp_io = sp;
            if (h < 0 || (uint32_t)h >= UCAT_MAX_FILES) return 0.0f;
#ifndef UCAT_NO_STDIO
            if (vm->file_handles[h] != NULL) {
                fclose((FILE *)vm->file_handles[h]);
                vm->file_handles[h] = NULL;
            }
#endif
            return 1.0f;
        }

        case 4U: /* FEXISTS */
        case 5U: { /* FDELETE */
            const char *path = (arg0 < UCAT_MAX_STR_VARS) ? vm->str_vars[arg0] : vm->fmt_buf;
            if (sub == 4U) {
                uint8_t fi;
                for (fi = 0U; fi < UCAT_MAX_FILES; fi++) {
                    if (vm->vfile_names[fi][0] != '\0' && strcmp(vm->vfile_names[fi], path) == 0) return 1.0f;
                }
#ifndef UCAT_NO_STDIO
                FILE *fp = fopen(path, "rb");
                if (fp) { fclose(fp); return 1.0f; }
#endif
                return 0.0f;
            }
            {
                uint8_t fi;
                uint8_t found = 0U;
                for (fi = 0U; fi < UCAT_MAX_FILES; fi++) {
                    if (vm->vfile_names[fi][0] != '\0' && strcmp(vm->vfile_names[fi], path) == 0) {
                        vm->vfile_names[fi][0] = '\0';
                        vm->vfile_len[fi] = 0U;
                        found = 1U;
                    }
                }
                if (found) return 1.0f;
            }
#ifndef UCAT_NO_STDIO
            return (remove(path) == 0) ? 1.0f : 0.0f;
#else
            return 0.0f;
#endif
        }

        case 6U: { /* PACK8/16/32 */
            if (sp < 2U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t val = (int32_t)stack[--sp];
            int32_t off = (int32_t)stack[--sp];
            *sp_io = sp;
            if (arg0 >= prog->array_count || off < 0) return 0.0f;
            const ucat_array_info_t *ary = &prog->arrays[arg0];
            uint32_t uv = (uint32_t)val;
            uint8_t wi;
            for (wi = 0U; wi < arg1; wi++) {
                uint32_t idx = (uint32_t)off + wi;
                if (idx >= ary->size) return 0.0f;
                vm->ary_pool[ary->base + idx] = (ucat_num_t)((uv >> (8U * wi)) & 0xFFU);
            }
            return 1.0f;
        }

        case 7U: { /* UNPACK8/16/32 */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t off = (int32_t)stack[--sp];
            *sp_io = sp;
            if (arg0 >= prog->array_count || off < 0) return 0.0f;
            const ucat_array_info_t *ary = &prog->arrays[arg0];
            if ((uint32_t)off + arg1 > ary->size) return 0.0f;
            uint32_t uv = 0U;
            uint8_t wi;
            for (wi = 0U; wi < arg1; wi++) {
                uint32_t b = (uint32_t)(uint8_t)(int32_t)vm->ary_pool[ary->base + (uint32_t)off + wi];
                uv |= (b << (8U * wi));
            }
            if (arg1 == 2U && (uv & 0x8000U)) return (ucat_num_t)(int32_t)(uv | 0xFFFF0000U);
            if (arg1 == 4U) return (ucat_num_t)(int32_t)uv;
            return (ucat_num_t)uv;
        }

        case 8U: { /* TCP loopback/syscall */
            if (sp < 3U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            ucat_num_t chf = stack[--sp], lenf = stack[--sp], modf = stack[--sp];
            *sp_io = sp;
            int32_t mode = (int32_t)modf, cnt = (int32_t)lenf;
            ucat_num_t ret = 1.0f;
            if (mode == 3 && arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                size_t sl = strlen(vm->str_vars[arg0]);
                uint16_t ncpy = (cnt <= 0 || (size_t)cnt > sl) ? (uint16_t)sl : (uint16_t)cnt;
                if (ncpy > 64U) ncpy = 64U;
                uint16_t i;
                for (i = 0U; i < ncpy; i++) g_ucat_comm_ring[0][i] = (ucat_num_t)(uint8_t)vm->str_vars[arg0][i];
                g_ucat_comm_len[0] = ncpy;
                ret = (ucat_num_t)ncpy;
            } else if (mode == 4 && arg1 == 1U && arg0 < UCAT_MAX_STR_VARS) {
                uint16_t avail = g_ucat_comm_len[0];
                if (cnt > 0 && (uint16_t)cnt < avail) avail = (uint16_t)cnt;
                if (avail >= UCAT_STR_VAR_LEN) avail = UCAT_STR_VAR_LEN - 1U;
                uint16_t i;
                for (i = 0U; i < avail; i++) vm->str_vars[arg0][i] = (char)(uint8_t)(int32_t)g_ucat_comm_ring[0][i];
                vm->str_vars[arg0][avail] = '\0';
                g_ucat_comm_len[0] = 0U;
                ret = (ucat_num_t)avail;
            } else if (mode == 3 && arg1 == 0U && arg0 < prog->array_count) {
                const ucat_array_info_t *ary = &prog->arrays[arg0];
                uint16_t ncpy = (cnt <= 0) ? 0U : ((uint16_t)cnt > ary->size ? ary->size : (uint16_t)cnt);
                if (ncpy > 64U) ncpy = 64U;
                if (ncpy > 0U) memcpy(g_ucat_comm_ring[0], vm->ary_pool + ary->base, (size_t)ncpy * sizeof(ucat_num_t));
                g_ucat_comm_len[0] = ncpy;
                ret = (ucat_num_t)ncpy;
            } else if (mode == 4 && arg1 == 0U && arg0 < prog->array_count) {
                const ucat_array_info_t *ary = &prog->arrays[arg0];
                uint16_t avail = g_ucat_comm_len[0];
                uint16_t lim = (cnt <= 0) ? 0U : ((uint16_t)cnt > ary->size ? ary->size : (uint16_t)cnt);
                if (avail > lim) avail = lim;
                if (avail > 0U) memcpy(vm->ary_pool + ary->base, g_ucat_comm_ring[0], (size_t)avail * sizeof(ucat_num_t));
                g_ucat_comm_len[0] = 0U;
                ret = (ucat_num_t)avail;
            }
            if (hal && hal->syscall) {
                ucat_num_t tr[4] = { modf, (ucat_num_t)arg0, lenf, chf };
                hal->syscall(vm->user_ctx, UCAT_SYS_WLAN, "tcp", tr);
            }
            return ret;
        }

        case 9U: { /* HTTP */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            ucat_num_t meth = stack[--sp];
            *sp_io = sp;
            const char *url = (arg0 < UCAT_MAX_STR_VARS) ? vm->str_vars[arg0] : vm->fmt_buf;
            if ((int32_t)meth == 2 && arg1 < UCAT_MAX_STR_VARS) {
                /* Extract request path from "GET /path HTTP/..." */
                const char *sp1 = strchr(url, ' ');
                if (sp1) {
                    sp1++;
                    const char *sp2 = strchr(sp1, ' ');
                    size_t pl = sp2 ? (size_t)(sp2 - sp1) : strlen(sp1);
                    if (pl >= UCAT_STR_VAR_LEN) pl = UCAT_STR_VAR_LEN - 1U;
                    memcpy(vm->str_vars[arg1], sp1, pl);
                    vm->str_vars[arg1][pl] = '\0';
                    return 200.0f;
                }
            }
            if (hal && hal->syscall) {
                ucat_num_t tr[4] = { meth, (ucat_num_t)arg0, (ucat_num_t)arg1, 0.0f };
                hal->syscall(vm->user_ctx, UCAT_SYS_WLAN, "http", tr);
                return tr[0];
            }
            if (arg1 < UCAT_MAX_STR_VARS && vm->str_vars[arg1][0] == '\0') {
                vm_cstr_copy(vm->str_vars[arg1], UCAT_STR_VAR_LEN, "HTTP/1.1 200 OK\r\n\r\nOK");
            }
            return 200.0f;
        }

        case 10U: { /* JSON lookup */
            if (arg0 >= UCAT_MAX_STR_VARS || arg1 >= UCAT_MAX_STR_VARS) return 0.0f;
            const char *js = vm->str_vars[arg0];
            const char *key = vm->fmt_buf;
            size_t klen = strlen(key);
            if (klen == 0U) return 0.0f;
            const char *p = js;
            while ((p = strstr(p, key)) != NULL) {
                if (p > js && p[-1] == '"' && p[klen] == '"') {
                    const char *q = p + klen + 1U;
                    while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
                    if (*q == ':') {
                        q++;
                        while (*q == ' ' || *q == '\t') q++;
                        if (*q == '"') {
                            q++;
                            size_t oi = 0U;
                            while (*q && *q != '"' && oi + 1U < UCAT_STR_VAR_LEN) {
                                vm->str_vars[arg1][oi++] = *q++;
                            }
                            vm->str_vars[arg1][oi] = '\0';
                            return 1.0f;
                        }
                        size_t oi = 0U;
                        const char *vs = q;
                        while (*q && *q != ',' && *q != '}' && *q != ']' &&
                               *q != ' ' && *q != '\t' && *q != '\r' && *q != '\n' &&
                               oi + 1U < UCAT_STR_VAR_LEN) {
                            vm->str_vars[arg1][oi++] = *q++;
                        }
                        vm->str_vars[arg1][oi] = '\0';
                        if (strncmp(vs, "true", 4) == 0) return 1.0f;
                        if (strncmp(vs, "false", 5) == 0) return 0.0f;
                        return vm_parse_num(vm->str_vars[arg1]);
                    }
                }
                p += klen;
            }
            vm->str_vars[arg1][0] = '\0';
            return 0.0f;
        }

        case 11U: { /* TIMER_CTRL: 0=every, 1=stoptimer */
            if (arg0 >= prog->label_count) return 0.0f;
            uint16_t tgt = prog->labels[arg0].start_pc;
            uint8_t is_call = prog->labels[arg0].is_func;
            if (arg1 == 0U) {
                if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
                ucat_num_t msf = stack[--sp];
                *sp_io = sp;
                uint32_t ms = (msf > 1.0f) ? (uint32_t)msf : 1U;
                uint32_t fire = vm_now_ms(vm) + ms;
                int8_t free_slot = -1;
                uint8_t ti;
                for (ti = 0U; ti < UCAT_MAX_TIMERS; ti++) {
                    if (vm->timers[ti].active && vm->timers[ti].target_pc == tgt) {
                        vm->timers[ti].fire_ms = fire;
                        vm->timers[ti].period_ms = ms;
                        vm->timers[ti].repeat = 1U;
                        return 1.0f;
                    }
                    if (!vm->timers[ti].active && free_slot < 0) free_slot = (int8_t)ti;
                }
                if (free_slot < 0) { *out_err = UCAT_ERR_CAPACITY; return 0.0f; }
                vm->timers[free_slot].fire_ms   = fire;
                vm->timers[free_slot].period_ms = ms;
                vm->timers[free_slot].target_pc = tgt;
                vm->timers[free_slot].is_call   = is_call;
                vm->timers[free_slot].repeat    = 1U;
                vm->timers[free_slot].active    = 1U;
                vm->active_timers++;
                return 1.0f;
            }
            uint8_t ti;
            uint8_t stopped = 0U;
            for (ti = 0U; ti < UCAT_MAX_TIMERS; ti++) {
                if (vm->timers[ti].active && vm->timers[ti].target_pc == tgt) {
                    vm->timers[ti].active = 0U;
                    vm->timers[ti].repeat = 0U;
                    if (vm->active_timers > 0U) vm->active_timers--;
                    stopped = 1U;
                }
            }
            return stopped ? 1.0f : 0.0f;
        }

        case 12U: /* DT */
            return vm->frame_dt_ms;

        case 13U: { /* CLOCK */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t part = (int32_t)stack[--sp];
            *sp_io = sp;
#ifndef UCAT_NO_TIME
            time_t now = time(NULL);
            struct tm *lt = localtime(&now);
            if (!lt) return 0.0f;
            switch (part) {
                case 0: return (ucat_num_t)(lt->tm_year + 1900);
                case 1: return (ucat_num_t)(lt->tm_mon + 1);
                case 2: return (ucat_num_t)lt->tm_mday;
                case 3: return (ucat_num_t)lt->tm_hour;
                case 4: return (ucat_num_t)lt->tm_min;
                case 5: return (ucat_num_t)lt->tm_sec;
                case 6: return (ucat_num_t)(uint32_t)(now & 0xFFFFFFUL);
                default: return 0.0f;
            }
#else
            (void)part;
            return 0.0f;
#endif
        }

        case 14U: /* ARGC */
            return (ucat_num_t)vm->cli_argc;

        case 15U: { /* ARGV */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t idx = (int32_t)stack[--sp];
            *sp_io = sp;
            if (arg0 >= UCAT_MAX_STR_VARS) return 0.0f;
            if (idx < 0 || idx >= vm->cli_argc || !vm->cli_argv || !vm->cli_argv[idx]) {
                vm->str_vars[arg0][0] = '\0';
                return 0.0f;
            }
            vm_cstr_copy(vm->str_vars[arg0], UCAT_STR_VAR_LEN, vm->cli_argv[idx]);
            return (ucat_num_t)strlen(vm->str_vars[arg0]);
        }

        case 16U: { /* THROW */
            if (sp < 1U) { *out_err = UCAT_ERR_STACK_UNDERFLOW; return 0.0f; }
            int32_t code_val = (int32_t)stack[--sp];
            *sp_io = sp;
            *out_err = (code_val > 0) ? (ucat_err_t)code_val : UCAT_ERR_IO;
            return 0.0f;
        }

        default:
            return 0.0f;
    }
}

void ucat_vm_init(ucat_vm_t *vm, ucat_program_t *prog, const ucat_hal_t *hal, void *user_ctx) {
    if (!vm) return;
    memset(vm, 0, sizeof(*vm));
    vm->prog          = prog;
    vm->hal           = hal;
    vm->user_ctx      = user_ctx;
    vm->halted        = (prog && prog->valid) ? 0U : 1U;
    vm->text_x        = 2;
    vm->text_y        = 2;
    vm->screen_target = 3U;
    vm->draw_r        = 255U;
    vm->draw_g        = 255U;
    vm->draw_b        = 255U;
    vm->rng_state     = 0x13579BDFUL;
    vm->start_ms      = vm_now_ms(vm);
    vm->prev_flush_ms = vm->start_ms;
    vm->frame_dt_ms   = 16.0f;
    if (prog && prog->valid) {
        uint8_t ai;
        for (ai = 0; ai < prog->array_count; ai++) {
            const ucat_array_info_t *a = &prog->arrays[ai];
            if (a->init_count > 0U && (uint32_t)a->base + a->init_count <= UCAT_MAX_ARRAY_POOL &&
                (uint32_t)a->init_off + a->init_count <= UCAT_MAX_INIT_DATA) {
                memcpy(vm->ary_pool + a->base, prog->init_data + a->init_off,
                       (size_t)a->init_count * sizeof(ucat_num_t));
            }
        }
    }
#if UCAT_ENABLE_COLOR
    vm->draw_color = 4U;
    vm->cam_dx     = 1.0f;
    vm->cam_dy     = 0.0f;
#endif
}

void ucat_vm_trigger_irq(ucat_vm_t *vm, uint8_t irq_num) {
    if (vm && irq_num < 2U) {
        vm->irq_req[irq_num] = 1U;
    }
}

void ucat_vm_set_args(ucat_vm_t *vm, int argc, const char * const *argv) {
    if (!vm) return;
    vm->cli_argc = argc;
    vm->cli_argv = argv;
}

void ucat_vm_push_input(ucat_vm_t *vm, const char *line) {
    if (!vm || !line || vm->input_q_count >= 4U) return;
    vm_cstr_copy(vm->input_queue[vm->input_q_count], UCAT_STR_VAR_LEN, line);
    vm->input_q_count++;
}

/* Check pending hardware IRQs and scheduled UWC timers */
static ucat_err_t vm_service_events(ucat_vm_t *vm, uint16_t *pc, uint16_t *csp) {
    const ucat_program_t *prog = vm->prog;
    uint8_t irq;

    for (irq = 0; irq < 2U; irq++) {
        if (vm->irq_req[irq] && !(vm->irq_active & (1U << irq))) {
            vm->irq_req[irq] = 0U;
            if (prog->isr_pc[irq] != UCAT_INVALID_PC) {
                if (*csp >= UCAT_CALL_STACK_SIZE) {
                    return UCAT_ERR_CALL_OVERFLOW;
                }
                vm->call_stack[*csp] = *pc;
                vm->irq_stack[*csp]  = (uint8_t)(irq + 1U);
                (*csp)++;
                vm->irq_active |= (uint8_t)(1U << irq);
                *pc = prog->isr_pc[irq];
                return UCAT_OK;
            }
        }
    }

    if (vm->active_timers != 0U) {
        uint32_t now = vm_now_ms(vm);
        uint8_t i;
        for (i = 0; i < UCAT_MAX_TIMERS; i++) {
            if (vm->timers[i].active && (int32_t)(now - vm->timers[i].fire_ms) >= 0) {
                uint16_t target  = vm->timers[i].target_pc;
                uint8_t  is_call = vm->timers[i].is_call;
                if (vm->timers[i].repeat) {
                    vm->timers[i].fire_ms = now + vm->timers[i].period_ms;
                } else {
                    vm->timers[i].active = 0U;
                    vm->active_timers--;
                }
                if (is_call) {
                    if (*csp >= UCAT_CALL_STACK_SIZE) {
                        return UCAT_ERR_CALL_OVERFLOW;
                    }
                    vm->call_stack[*csp] = *pc;
                    vm->irq_stack[*csp]  = 0U;
                    (*csp)++;
                }
                *pc = target;
                return UCAT_OK;
            }
        }
    }
    return UCAT_OK;
}

#define VM_PUSH(val)                                  \
    do {                                              \
        if (sp >= UCAT_STACK_SIZE) {                  \
            err = UCAT_ERR_STACK_OVERFLOW;            \
            goto vm_exit;                             \
        }                                             \
        stack[sp++] = (val);                          \
    } while (0)

#define VM_POP(out_var)                               \
    do {                                              \
        if (sp == 0U) {                               \
            err = UCAT_ERR_STACK_UNDERFLOW;           \
            goto vm_exit;                             \
        }                                             \
        (out_var) = stack[--sp];                      \
    } while (0)

static const ucat_num_t k_ucat_small_ints[48] = {
     0.0f,  1.0f,  2.0f,  3.0f,  4.0f,  5.0f,  6.0f,  7.0f,
     8.0f,  9.0f, 10.0f, 11.0f, 12.0f, 13.0f, 14.0f, 15.0f,
    16.0f, 17.0f, 18.0f, 19.0f, 20.0f, 21.0f, 22.0f, 23.0f,
    24.0f, 25.0f, 26.0f, 27.0f, 28.0f, 29.0f, 30.0f, 31.0f,
    32.0f, 33.0f, 34.0f, 35.0f, 36.0f, 37.0f, 38.0f, 39.0f,
    40.0f, 41.0f, 42.0f, 43.0f, 44.0f, 45.0f, 46.0f, 47.0f
};

ucat_err_t ucat_vm_run(ucat_vm_t *vm, uint32_t max_steps) {
    if (!vm || !vm->prog || !vm->prog->valid) {
        return UCAT_ERR_INVALID_PROGRAM;
    }
    if (vm->halted) {
        return vm->last_err;
    }

    ucat_program_t *prog       = vm->prog;
    const uint8_t  *code       = prog->code;
    const unsigned int code_len = prog->code_len;
    ucat_num_t     *stack      = vm->stack;
    uint16_t       *call_stack = vm->call_stack;
    const ucat_hal_t *hal      = vm->hal;

    /* Store the 4 global UCAT variables in fast CPU register locals */
    register ucat_num_t reg_n = vm->regs[UCAT_REG_N];
    register ucat_num_t reg_x = vm->regs[UCAT_REG_X];
    register ucat_num_t reg_y = vm->regs[UCAT_REG_Y];
    register ucat_num_t reg_z = vm->regs[UCAT_REG_Z];

    register unsigned int pc  = vm->pc;
    register unsigned int sp  = vm->sp;
    register unsigned int csp = vm->csp;

    uint32_t steps = 0;
    ucat_err_t err = UCAT_OK;

    for (;;) {
    vm_loop_top:
        if (max_steps != 0U && steps >= max_steps) {
            err = UCAT_ERR_STEP_LIMIT;
            goto vm_exit;
        }

        if (sp == 0U && (vm->irq_req[0] || vm->irq_req[1] || vm->active_timers != 0U)) {
            uint16_t tmp_pc  = (uint16_t)pc;
            uint16_t tmp_csp = (uint16_t)csp;
            err = vm_service_events(vm, &tmp_pc, &tmp_csp);
            pc  = tmp_pc;
            csp = tmp_csp;
            if (err != UCAT_OK) {
                goto vm_exit;
            }
        }

        if (pc >= code_len) {
            vm->halted = 1U;
            err = UCAT_OK;
            goto vm_exit;
        }

        uint8_t op = code[pc++];
        steps++;

        switch ((ucat_opcode_t)op) {
            case OP_NOP:
                break;

            case OP_HALT:
                vm->halted = 1U;
                err = UCAT_OK;
                goto vm_exit;

            case OP_CLEARED:
                err = UCAT_ERR_CLEARED_FUNC;
                vm->halted = 1U;
                goto vm_exit;

            case OP_PUSH_0:
                VM_PUSH(0.0f);
                break;

            case OP_PUSH_1:
                VM_PUSH(1.0f);
                break;

            case OP_PUSH_I8: {
                int8_t iv = (int8_t)code[pc++];
                VM_PUSH((iv >= 0 && iv < 48) ? k_ucat_small_ints[(uint8_t)iv] : (ucat_num_t)iv);
                break;
            }

            case OP_PUSH_F32: {
                float fv = uc_read_f32(code + pc);
                pc += 4U;
                VM_PUSH((ucat_num_t)fv);
                break;
            }

            case OP_POP: {
                ucat_num_t discard;
                VM_POP(discard);
                (void)discard;
                break;
            }

            case OP_LOAD_N: VM_PUSH(reg_n); break;
            case OP_LOAD_X: VM_PUSH(reg_x); break;
            case OP_LOAD_Y: VM_PUSH(reg_y); break;
            case OP_LOAD_Z: VM_PUSH(reg_z); break;

            case OP_STORE_N: VM_POP(reg_n); break;
            case OP_STORE_X: VM_POP(reg_x); break;
            case OP_STORE_Y: VM_POP(reg_y); break;
            case OP_STORE_Z: VM_POP(reg_z); break;

            case OP_ARY_LOAD: {
                uint8_t aid = code[pc++];
                ucat_num_t idxf;
                VM_POP(idxf);
                const ucat_array_info_t *ary = &prog->arrays[aid];
                int idx = (int)idxf;
                if (idx < 0 || (unsigned int)idx >= (unsigned int)ary->size) {
                    err = UCAT_ERR_ARRAY_OOB;
                    goto vm_exit;
                }
                VM_PUSH(vm->ary_pool[ary->base + (unsigned int)idx]);
                break;
            }

            case OP_ARY_STORE: {
                uint8_t aid = code[pc++];
                ucat_num_t val, idxf;
                VM_POP(val);
                VM_POP(idxf);
                const ucat_array_info_t *ary = &prog->arrays[aid];
                int idx = (int)idxf;
                if (idx < 0 || (unsigned int)idx >= (unsigned int)ary->size) {
                    err = UCAT_ERR_ARRAY_OOB;
                    goto vm_exit;
                }
                vm->ary_pool[ary->base + (unsigned int)idx] = val;
                break;
            }

            case OP_ARY_LOAD2D: {
                uint8_t aid = code[pc++];
                ucat_num_t iyf, ixf;
                VM_POP(iyf);
                VM_POP(ixf);
                const ucat_array_info_t *ary = &prog->arrays[aid];
                int ix = (int)ixf;
                int iy = (int)iyf;
                if (ix < 0 || iy < 0 || (unsigned int)ix >= ary->dim_x || (unsigned int)iy >= ary->dim_y) {
                    err = UCAT_ERR_ARRAY_OOB;
                    goto vm_exit;
                }
                VM_PUSH(vm->ary_pool[ary->base + (unsigned int)iy * ary->dim_x + (unsigned int)ix]);
                break;
            }

            case OP_ARY_STORE2D: {
                uint8_t aid = code[pc++];
                ucat_num_t val, iyf, ixf;
                VM_POP(val);
                VM_POP(iyf);
                VM_POP(ixf);
                const ucat_array_info_t *ary = &prog->arrays[aid];
                int ix = (int)ixf;
                int iy = (int)iyf;
                if (ix < 0 || iy < 0 || (unsigned int)ix >= ary->dim_x || (unsigned int)iy >= ary->dim_y) {
                    err = UCAT_ERR_ARRAY_OOB;
                    goto vm_exit;
                }
                vm->ary_pool[ary->base + (unsigned int)iy * ary->dim_x + (unsigned int)ix] = val;
                break;
            }

            case OP_CRA:
                reg_n = 0.0f;
                reg_x = 0.0f;
                reg_y = 0.0f;
                reg_z = 0.0f;
                vm->last_x = 0;
                vm->last_y = 0;
                vm->fog_dist = 0.0f;
                vm->fog_rgb[0] = 0U;
                vm->fog_rgb[1] = 0U;
                vm->fog_rgb[2] = 0U;
                memset(vm->fb, 0, sizeof(vm->fb));
#if UCAT_ENABLE_COLOR
                vm->color_mode = 0U;
                memset(vm->cfb, 0, sizeof(vm->cfb));
#endif
                if (hal && hal->clear_display) {
                    hal->clear_display(vm->user_ctx);
                }
                break;

            case OP_CR_BLOCK: {
                uint8_t lid = code[pc++];
                if (lid < prog->label_count) {
                    const ucat_label_info_t *lbl = &prog->labels[lid];
                    uint16_t b_start = lbl->start_pc;
                    uint16_t b_end   = lbl->end_pc;
                    vm->cleared_bits[lid >> 5] |= (1UL << (lid & 31U));
                    if (b_start != UCAT_INVALID_PC) {
                        if (b_end != UCAT_INVALID_PC && b_end > b_start) {
                            uint8_t self_clear = (pc > b_start && pc <= b_end) ? 1U : 0U;
                            prog->code[b_start] = OP_CLEARED;
                            if (b_end > (uint16_t)(b_start + 1U)) {
                                memset(prog->code + b_start + 1U, OP_NOP, (size_t)(b_end - b_start - 1U));
                            }
                            if (self_clear) {
                                if (csp == 0U) {
                                    vm->halted = 1U;
                                    err = UCAT_OK;
                                    goto vm_exit;
                                }
                                --csp;
                                pc = call_stack[csp];
                                if (vm->irq_stack[csp] != 0U) {
                                    vm->irq_active &= (uint8_t)~(1U << (vm->irq_stack[csp] - 1U));
                                }
                            }
                        } else {
                            prog->code[b_start] = OP_CLEARED;
                        }
                    }
                }
                break;
            }

            case OP_ADD: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH(a + b);
                break;
            }

            case OP_SUB: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH(a - b);
                break;
            }

            case OP_MUL: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH(a * b);
                break;
            }

            case OP_DIV: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                if (b == 0.0f) {
                    err = UCAT_ERR_DIV_ZERO;
                    goto vm_exit;
                }
                VM_PUSH(a / b);
                break;
            }

            case OP_NEG: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH(-a);
                break;
            }

            case OP_SQRT: {
                ucat_num_t a;
                VM_POP(a);
                if (a < 0.0f) {
                    err = UCAT_ERR_DOMAIN;
                    goto vm_exit;
                }
                VM_PUSH((ucat_num_t)sqrtf((float)a));
                break;
            }

            case OP_SIN: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH((ucat_num_t)sinf((float)a));
                break;
            }

            case OP_COS: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH((ucat_num_t)cosf((float)a));
                break;
            }

            case OP_TAN: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH((ucat_num_t)tanf((float)a));
                break;
            }

            case OP_EQ: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a == b) ? 1.0f : 0.0f);
                break;
            }

            case OP_LT: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a < b) ? 1.0f : 0.0f);
                break;
            }

            case OP_GT: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a > b) ? 1.0f : 0.0f);
                break;
            }

            case OP_MOD: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                if (b == 0.0f) {
                    err = UCAT_ERR_DIV_ZERO;
                    goto vm_exit;
                }
                VM_PUSH((ucat_num_t)fmodf((float)a, (float)b));
                break;
            }

            case OP_NEQ: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a != b) ? 1.0f : 0.0f);
                break;
            }

            case OP_AND: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a != 0.0f && b != 0.0f) ? 1.0f : 0.0f);
                break;
            }

            case OP_OR: {
                ucat_num_t b, a;
                VM_POP(b);
                VM_POP(a);
                VM_PUSH((a != 0.0f || b != 0.0f) ? 1.0f : 0.0f);
                break;
            }

            case OP_FLOOR: {
                ucat_num_t a;
                VM_POP(a);
#if UCAT_ENABLE_COLOR && UCAT_TI_FAST
                VM_PUSH((ucat_num_t)ppu_fast_floor((float)a));
#else
                VM_PUSH((ucat_num_t)floorf((float)a));
#endif
                break;
            }

            case OP_ABS: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH((ucat_num_t)fabsf((float)a));
                break;
            }

            case OP_PRINT_STR: {
                uint16_t soff = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                const char *s = prog->strings + soff;
                if (hal && hal->print_str) {
                    hal->print_str(vm->user_ctx, s);
                } else {
                    default_print_str(vm->user_ctx, s);
                }
                vm->screen_target = 3U;
                break;
            }

            case OP_PRINT_VAR: {
                uint8_t rid = code[pc++];
                ucat_num_t val = 0.0f;
                switch (rid) {
                    case UCAT_REG_N: val = reg_n; break;
                    case UCAT_REG_X: val = reg_x; break;
                    case UCAT_REG_Y: val = reg_y; break;
                    case UCAT_REG_Z: val = reg_z; break;
                    default: break;
                }
                if (hal && hal->print_num) {
                    hal->print_num(vm->user_ctx, val);
                } else {
                    default_print_num(vm->user_ctx, val);
                }
                vm->screen_target = 3U;
                break;
            }

            case OP_PRINT_VAL: {
                ucat_num_t val;
                VM_POP(val);
                if (hal && hal->print_num) {
                    hal->print_num(vm->user_ctx, val);
                } else {
                    default_print_num(vm->user_ctx, val);
                }
                vm->screen_target = 3U;
                break;
            }

            case OP_DSP: {
                ucat_num_t yf, xf;
                VM_POP(yf);
                VM_POP(xf);
                int32_t px = (int32_t)xf;
                int32_t py = (int32_t)yf;
                vm_set_pixel(vm, px, py);
                vm->last_x = (int16_t)px;
                vm->last_y = (int16_t)py;
                break;
            }

            case OP_UH: {
                ucat_num_t yf, xf;
                VM_POP(yf);
                VM_POP(xf);
                (void)yf; /* Horizontal line stays anchored at last_y */
                int32_t px = (int32_t)xf;
                fb_draw_hline(vm, (int32_t)vm->last_x, px, (int32_t)vm->last_y);
                vm->last_x = (int16_t)px;
                break;
            }

            case OP_UV: {
                ucat_num_t yf, xf;
                VM_POP(yf);
                VM_POP(xf);
                (void)xf; /* Vertical line stays anchored at last_x */
                int32_t py = (int32_t)yf;
                fb_draw_vline(vm, (int32_t)vm->last_x, (int32_t)vm->last_y, py);
                vm->last_y = (int16_t)py;
                break;
            }

            case OP_CLR_COLOR: {
                ucat_num_t cf;
                VM_POP(cf);
#if UCAT_ENABLE_COLOR
                vm->color_mode = 1U;
                memset(vm->cfb, (uint8_t)(int32_t)cf, sizeof(vm->cfb));
#else
                (void)cf;
#endif
                break;
            }

            case OP_SET_COLOR: {
                ucat_num_t cf;
                VM_POP(cf);
#if UCAT_ENABLE_COLOR
                vm->color_mode = 1U;
                vm->draw_color = (uint8_t)(int32_t)cf;
#else
                (void)cf;
#endif
                break;
            }

            case OP_BG: {
                ucat_num_t tf, mf, pf;
                VM_POP(tf);
                VM_POP(mf);
                VM_POP(pf);
#if UCAT_ENABLE_COLOR
                ppu_bg(vm, (float)pf, (int32_t)mf, (int32_t)tf);
#else
                (void)pf; (void)mf; (void)tf;
#endif
                break;
            }

            case OP_RAYCAST: {
                uint8_t map_id = code[pc++];
                uint8_t zb_id  = code[pc++];
                ucat_num_t tf, pf, yf, xf;
                VM_POP(tf);
                VM_POP(pf);
                VM_POP(yf);
                VM_POP(xf);
#if UCAT_ENABLE_COLOR
                ppu_raycast(vm, map_id, zb_id, (float)xf, (float)yf, (float)pf, (int32_t)tf);
#else
                (void)map_id; (void)zb_id; (void)xf; (void)yf; (void)pf; (void)tf;
#endif
                break;
            }

            case OP_SPRITE3D: {
                ucat_num_t shf, wyf, wxf, idf;
                VM_POP(shf);
                VM_POP(wyf);
                VM_POP(wxf);
                VM_POP(idf);
#if UCAT_ENABLE_COLOR
                ppu_sprite3d(vm, (int32_t)idf, (float)wxf, (float)wyf, (int32_t)shf);
#else
                (void)idf; (void)wxf; (void)wyf; (void)shf;
#endif
                break;
            }

            case OP_BLIT2D: {
                ucat_num_t opf, syf, sxf, idf;
                VM_POP(opf);
                VM_POP(syf);
                VM_POP(sxf);
                VM_POP(idf);
#if UCAT_ENABLE_COLOR
                ppu_blit2d(vm, (int32_t)idf, (int32_t)sxf, (int32_t)syf, (int32_t)opf);
#else
                (void)idf; (void)sxf; (void)syf; (void)opf;
#endif
                break;
            }

            case OP_DISPLAY_UNTIL: {
#ifndef UCAT_NO_TIME
                uint32_t now_fl = vm_now_ms(vm);
                vm->frame_dt_ms   = (ucat_num_t)(uint32_t)(now_fl - vm->prev_flush_ms);
                vm->prev_flush_ms = now_fl;
#endif
                if (hal && hal->flush_display) {
#if UCAT_ENABLE_COLOR
                    if (vm->color_mode) {
                        hal->flush_display(vm->user_ctx, vm->cfb, UCAT_DISP_CW, UCAT_DISP_CH);
                    } else
#endif
                    {
                        hal->flush_display(vm->user_ctx, vm->fb, UCAT_DISP_W, UCAT_DISP_H);
                    }
                }
                break;
            }

            case OP_UCW: {
                ucat_num_t msf;
                VM_POP(msf);
                if (msf > 0.0f) {
                    uint32_t total_ms = (uint32_t)msf;
                    uint32_t waited   = 0;
                    while (waited < total_ms) {
                        uint32_t rem = total_ms - waited;
                        uint32_t slice = (rem > 10U) ? 10U : rem;
                        vm_sleep_ms(vm, slice);
                        waited += slice;
                        /* Service pending IRQs / timed UWC jumps while waiting */
                        if (sp == 0U && (vm->irq_req[0] || vm->irq_req[1] || vm->active_timers != 0U)) {
                            uint16_t prev_pc = pc;
                            uint16_t tmp_pc  = pc;
                            uint16_t tmp_csp = csp;
                            err = vm_service_events(vm, &tmp_pc, &tmp_csp);
                            pc  = tmp_pc;
                            csp = tmp_csp;
                            if (err != UCAT_OK) {
                                goto vm_exit;
                            }
                            if (pc != prev_pc) {
                                break;
                            }
                        }
                    }
                }
                break;
            }

            case OP_UWC_JMP:
            case OP_UWC_CALL: {
                uint16_t target = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                ucat_num_t msf;
                VM_POP(msf);
                uint32_t delay = (msf > 0.0f) ? (uint32_t)msf : 0U;
                uint32_t fire  = vm_now_ms(vm) + delay;
                uint8_t  is_call = (op == OP_UWC_CALL) ? 1U : 0U;

                /* Do not reset an already-armed timer for the same target inside a loop */
                int8_t free_slot = -1;
                uint8_t already_armed = 0;
                uint8_t ti;
                for (ti = 0; ti < UCAT_MAX_TIMERS; ti++) {
                    if (vm->timers[ti].active && vm->timers[ti].target_pc == target) {
                        already_armed = 1;
                        break;
                    }
                    if (!vm->timers[ti].active && free_slot < 0) {
                        free_slot = (int8_t)ti;
                    }
                }
                if (!already_armed) {
                    if (free_slot < 0) {
                        err = UCAT_ERR_CAPACITY;
                        goto vm_exit;
                    }
                    vm->timers[free_slot].fire_ms   = fire;
                    vm->timers[free_slot].period_ms = 0U;
                    vm->timers[free_slot].target_pc = target;
                    vm->timers[free_slot].is_call   = is_call;
                    vm->timers[free_slot].repeat    = 0U;
                    vm->timers[free_slot].active    = 1U;
                    vm->active_timers++;
                }
                break;
            }

            case OP_KEY: {
                uint8_t key = code[pc++];
                uint8_t pressed = 0U;
                if (hal && hal->key_pressed) {
                    pressed = hal->key_pressed(vm->user_ctx, (ucat_key_t)key) ? 1U : 0U;
                    if (!pressed && key == (uint8_t)UCAT_KEY_ANY) {
                        uint16_t kchk;
                        for (kchk = 1U; kchk < 128U; kchk++) {
                            if (hal->key_pressed(vm->user_ctx, (ucat_key_t)kchk)) {
                                pressed = 1U;
                                vm->last_key = (uint8_t)kchk;
                                break;
                            }
                        }
                    } else if (pressed && key != (uint8_t)UCAT_KEY_ANY) {
                        vm->last_key = key;
                    }
                }
                VM_PUSH(pressed ? 1.0f : 0.0f);
                break;
            }

            case OP_SCREEN_TARGET:
                vm->screen_target = code[pc++];
                break;

            case OP_CLS:
                vm->text_x = 2;
                vm->text_y = 2;
                vm->last_x = 0;
                vm->last_y = 0;
                vm->fog_dist = 0.0f;
                vm->fog_rgb[0] = 0U;
                vm->fog_rgb[1] = 0U;
                vm->fog_rgb[2] = 0U;
                memset(vm->fb, 0, sizeof(vm->fb));
#if UCAT_ENABLE_COLOR
                if (vm->color_mode) {
                    memset(vm->cfb, 0, sizeof(vm->cfb));
                }
#endif
                if (hal && hal->clear_display) {
                    hal->clear_display(vm->user_ctx);
                }
                break;

            case OP_SET_RGB: {
                ucat_num_t bf, gf, rf;
                VM_POP(bf);
                VM_POP(gf);
                VM_POP(rf);
                vm_set_rgb_color(vm, (int32_t)rf, (int32_t)gf, (int32_t)bf);
                break;
            }

            case OP_WPRINT_STR: {
                uint8_t has_xy = code[pc++];
                uint16_t soff = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                int32_t wx = vm->text_x, wy = vm->text_y;
                if (has_xy) {
                    ucat_num_t yf, xf;
                    VM_POP(yf);
                    VM_POP(xf);
                    wx = (int32_t)xf;
                    wy = (int32_t)yf;
                }
                fb_draw_text(vm, wx, wy, prog->strings + soff, has_xy ? 0U : 1U);
                break;
            }

            case OP_WPRINT_VAL: {
                uint8_t has_xy = code[pc++];
                ucat_num_t val;
                VM_POP(val);
                int32_t wx = vm->text_x, wy = vm->text_y;
                if (has_xy) {
                    ucat_num_t yf, xf;
                    VM_POP(yf);
                    VM_POP(xf);
                    wx = (int32_t)xf;
                    wy = (int32_t)yf;
                }
                char nbuf[24];
                vm_fmt_num(val, nbuf, sizeof(nbuf));
                fb_draw_text(vm, wx, wy, nbuf, has_xy ? 0U : 1U);
                break;
            }

            case OP_LINE: {
                ucat_num_t y1f, x1f, y0f, x0f;
                VM_POP(y1f); VM_POP(x1f); VM_POP(y0f); VM_POP(x0f);
                fb_draw_line(vm, (int32_t)x0f, (int32_t)y0f, (int32_t)x1f, (int32_t)y1f);
                vm->last_x = (int16_t)x1f;
                vm->last_y = (int16_t)y1f;
                break;
            }

            case OP_RECT: {
                ucat_num_t hf, wf, yf, xf;
                VM_POP(hf); VM_POP(wf); VM_POP(yf); VM_POP(xf);
                fb_draw_rect(vm, (int32_t)xf, (int32_t)yf, (int32_t)wf, (int32_t)hf);
                break;
            }

            case OP_BOX: {
                ucat_num_t hf, wf, yf, xf;
                VM_POP(hf); VM_POP(wf); VM_POP(yf); VM_POP(xf);
                fb_draw_box(vm, (int32_t)xf, (int32_t)yf, (int32_t)wf, (int32_t)hf);
                break;
            }

            case OP_CIRCLE: {
                uint8_t filled = code[pc++];
                ucat_num_t rf, cyf, cxf;
                VM_POP(rf); VM_POP(cyf); VM_POP(cxf);
                fb_draw_circle(vm, (int32_t)cxf, (int32_t)cyf, (int32_t)rf, filled);
                break;
            }

            case OP_SOUND: {
                uint8_t mode = code[pc++];
                ucat_num_t tmp_regs[4] = {0.0f, 0.0f, 0.0f, 0.0f};
                if (mode == 0U) {
                    VM_POP(tmp_regs[0]);
                } else if (mode == 1U) {
                    VM_POP(tmp_regs[1]); VM_POP(tmp_regs[0]);
                } else {
                    VM_POP(tmp_regs[2]); VM_POP(tmp_regs[1]); VM_POP(tmp_regs[0]);
                }
                if (hal && hal->syscall) {
                    hal->syscall(vm->user_ctx, (uint8_t)UCAT_SYS_PWM, "pwm", tmp_regs);
                }
                break;
            }

            case OP_MUSIC: {
                ucat_num_t tmp_regs[4] = {0.0f, 0.0f, 0.0f, 0.0f};
                VM_POP(tmp_regs[0]);
                if (hal && hal->syscall) {
                    hal->syscall(vm->user_ctx, (uint8_t)UCAT_SYS_MUS, "mus", tmp_regs);
                }
                break;
            }

            case OP_RAND: {
                ucat_num_t mx;
                VM_POP(mx);
                uint32_t rv = vm_next_rand(vm);
                if (mx >= 1.0f) {
                    uint32_t lim = (uint32_t)mx;
                    VM_PUSH((ucat_num_t)(rv % lim));
                } else {
                    VM_PUSH((ucat_num_t)(rv & 0xFFFFUL) / 65536.0f);
                }
                break;
            }

            case OP_INPUT_VAL: {
                uint8_t kind = code[pc++];
                if (kind == 0U) {
                    VM_PUSH((ucat_num_t)(vm_now_ms(vm) - vm->start_ms));
                } else if (kind == 1U) {
                    VM_PUSH((ucat_num_t)vm->mouse_x);
                } else if (kind == 2U) {
                    VM_PUSH((ucat_num_t)vm->mouse_y);
                } else {
                    VM_PUSH((ucat_num_t)vm->last_key);
                }
                break;
            }

            case OP_SET_PACK: {
                ucat_num_t pf;
                VM_POP(pf);
                vm->ppu_pack = (pf < 0.0f) ? 0U : (uint8_t)((int32_t)pf);
                break;
            }

            case OP_SET_FOG: {
                ucat_num_t bf, gf, rf, df;
                int32_t ri, gi, bi;
                VM_POP(bf);
                VM_POP(gf);
                VM_POP(rf);
                VM_POP(df);
                ri = (int32_t)rf; if (ri < 0) ri = 0; else if (ri > 255) ri = 255;
                gi = (int32_t)gf; if (gi < 0) gi = 0; else if (gi > 255) gi = 255;
                bi = (int32_t)bf; if (bi < 0) bi = 0; else if (bi > 255) bi = 255;
                vm->fog_dist   = df;
                vm->fog_rgb[0] = (uint8_t)ri;
                vm->fog_rgb[1] = (uint8_t)gi;
                vm->fog_rgb[2] = (uint8_t)bi;
                break;
            }

            case OP_SCARE: {
                ucat_num_t of, yf, xf, idf;
                VM_POP(of);
                VM_POP(yf);
                VM_POP(xf);
                VM_POP(idf);
                (void)xf;
                (void)yf;
                if ((int32_t)idf == -1 && (int32_t)of > 0) {
                    int32_t mode_c = (int32_t)xf;
                    vm_set_rgb_color(vm,
                        (mode_c == 0 || mode_c == 2) ? 200 : 12,
                        (mode_c == 2) ? 200 : 8,
                        (mode_c == 2) ? 220 : 14);
                }
#if UCAT_ENABLE_COLOR
                vm->color_mode = 1U;
#endif
                break;
            }

            case OP_SET_FIXED: {
                ucat_num_t mf;
                VM_POP(mf);
                vm->fixed_mode = (mf != 0.0f) ? 1U : 0U;
                break;
            }

            case OP_TO_INT: {
                ucat_num_t af;
                VM_POP(af);
                VM_PUSH((ucat_num_t)(int32_t)af);
                break;
            }

            case OP_QMUL: {
                ucat_num_t bf, af;
                VM_POP(bf);
                VM_POP(af);
                int64_t qa = (int64_t)((double)af * 65536.0);
                int64_t qb = (int64_t)((double)bf * 65536.0);
                int64_t qprod = (qa * qb) >> 16;
                VM_PUSH((ucat_num_t)((double)qprod / 65536.0));
                break;
            }

            case OP_QDIV: {
                ucat_num_t bf, af;
                VM_POP(bf);
                VM_POP(af);
                int64_t qa = (int64_t)((double)af * 65536.0);
                int64_t qb = (int64_t)((double)bf * 65536.0);
                if (qb == 0) {
                    err = UCAT_ERR_DIV_ZERO;
                    goto vm_exit;
                }
                int64_t qres = (qa << 16) / qb;
                VM_PUSH((ucat_num_t)((double)qres / 65536.0));
                break;
            }

            case OP_IMUL: {
                ucat_num_t bf, af;
                VM_POP(bf);
                VM_POP(af);
                int32_t prod = (int32_t)((uint32_t)(int32_t)af * (uint32_t)(int32_t)bf);
                VM_PUSH((ucat_num_t)prod);
                break;
            }

            case OP_IDIV: {
                ucat_num_t bf, af;
                VM_POP(bf);
                VM_POP(af);
                int32_t ib = (int32_t)bf;
                if (ib == 0) {
                    err = UCAT_ERR_DIV_ZERO;
                    goto vm_exit;
                }
                VM_PUSH((ucat_num_t)((int32_t)af / ib));
                break;
            }

            case OP_ENTER_ARGS: {
                uint8_t argc = code[pc++];
                uint32_t base = (csp < UCAT_CALL_STACK_SIZE) ? (uint32_t)csp * UCAT_MAX_FRAME_LOCALS : 0U;
                if (argc > UCAT_MAX_FUNC_ARGS) argc = UCAT_MAX_FUNC_ARGS;
                int16_t ai;
                for (ai = (int16_t)argc - 1; ai >= 0; ai--) {
                    ucat_num_t av;
                    VM_POP(av);
                    vm->locals[base + (uint32_t)ai] = av;
                }
                break;
            }

            case OP_LOAD_LOCAL: {
                uint8_t slot = code[pc++];
                uint32_t base = (csp < UCAT_CALL_STACK_SIZE) ? (uint32_t)csp * UCAT_MAX_FRAME_LOCALS : 0U;
                uint32_t off  = (slot < UCAT_MAX_FRAME_LOCALS) ? (uint32_t)slot : 0U;
                VM_PUSH(vm->locals[base + off]);
                break;
            }

            case OP_STORE_LOCAL: {
                uint8_t slot = code[pc++];
                ucat_num_t vv;
                VM_POP(vv);
                uint32_t base = (csp < UCAT_CALL_STACK_SIZE) ? (uint32_t)csp * UCAT_MAX_FRAME_LOCALS : 0U;
                uint32_t off  = (slot < UCAT_MAX_FRAME_LOCALS) ? (uint32_t)slot : 0U;
                vm->locals[base + off] = vv;
                break;
            }

            case OP_TILEMAP: {
                uint8_t mid = code[pc++];
                uint8_t tid = code[pc++];
                ucat_num_t optf, tsf, cyf, cxf;
                VM_POP(optf);
                VM_POP(tsf);
                VM_POP(cyf);
                VM_POP(cxf);
                vm_draw_tilemap(vm, mid, tid, (int32_t)cxf, (int32_t)cyf, (int32_t)tsf, (int32_t)optf);
                break;
            }

            case OP_SPRITE2D: {
                uint8_t sid = code[pc++];
                ucat_num_t flgf, szf, syf, sxf, sprf;
                VM_POP(flgf);
                VM_POP(szf);
                VM_POP(syf);
                VM_POP(sxf);
                VM_POP(sprf);
                vm_draw_sprite2d(vm, sid, (int32_t)sprf, (int32_t)sxf, (int32_t)syf, (int32_t)szf, (int32_t)flgf);
                break;
            }

            case OP_MML: {
                uint16_t soff = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                const char *mml = prog->strings + soff;
                vm->mml_active = (uc_strcasecmp_n(mml, (uint16_t)strlen(mml), "stop") == 0) ? 0U : 1U;
                if (hal && hal->syscall) {
                    /* Scratch block for the HAL hook so the live X/Y/Z registers are never clobbered. */
                    ucat_num_t mml_regs[4];
                    mml_regs[UCAT_REG_N] = (ucat_num_t)vm->mml_active;
                    mml_regs[UCAT_REG_X] = (ucat_num_t)soff;
                    mml_regs[UCAT_REG_Y] = 0.0f;
                    mml_regs[UCAT_REG_Z] = 0.0f;
                    hal->syscall(vm->user_ctx, UCAT_SYS_MUS, "mml", mml_regs);
                }
                reg_n = (ucat_num_t)vm->mml_active;
                break;
            }

            case OP_COMM_BUF: {
                uint8_t bus = code[pc++] & 1U;
                uint8_t aid = code[pc++];
                ucat_num_t chf, lenf, modf;
                VM_POP(chf);
                VM_POP(lenf);
                VM_POP(modf);
                int32_t mode = (int32_t)modf;
                int32_t cnt  = (int32_t)lenf;
                const ucat_array_info_t *ary = (aid < prog->array_count) ? &prog->arrays[aid] : NULL;
                /* Scratch argument block for the HAL hook: user N/X/Y/Z stay untouched, only N gets the result. */
                ucat_num_t comm_regs[4];
                comm_regs[UCAT_REG_N] = modf;
                comm_regs[UCAT_REG_X] = (ucat_num_t)aid;
                comm_regs[UCAT_REG_Y] = lenf;
                comm_regs[UCAT_REG_Z] = chf;
                if (mode == 1 && ary) {
                    uint16_t ncpy = (cnt <= 0) ? 0U : ((uint16_t)cnt > ary->size ? ary->size : (uint16_t)cnt);
                    if (ncpy > 64U) ncpy = 64U;
                    if (ncpy > 0U) {
                        memcpy(g_ucat_comm_ring[bus], vm->ary_pool + ary->base, (size_t)ncpy * sizeof(ucat_num_t));
                    }
                    g_ucat_comm_len[bus] = ncpy;
                    comm_regs[UCAT_REG_N] = (ucat_num_t)ncpy;
                } else if (mode == 2 && ary) {
                    uint16_t avail = g_ucat_comm_len[bus];
                    uint16_t lim = (cnt <= 0) ? 0U : ((uint16_t)cnt > ary->size ? ary->size : (uint16_t)cnt);
                    if (avail > lim) avail = lim;
                    if (avail > 0U) {
                        memcpy(vm->ary_pool + ary->base, g_ucat_comm_ring[bus], (size_t)avail * sizeof(ucat_num_t));
                    }
                    g_ucat_comm_len[bus] = 0U;
                    comm_regs[UCAT_REG_N] = (ucat_num_t)avail;
                } else {
                    if (mode == 3) g_ucat_comm_len[bus] = 0U;
                    comm_regs[UCAT_REG_N] = 1.0f;
                }
                if (hal && hal->syscall) {
                    hal->syscall(vm->user_ctx, (bus == 0U) ? UCAT_SYS_WLAN : UCAT_SYS_UART,
                                 (bus == 0U) ? "net" : "ser", comm_regs);
                }
                reg_n = comm_regs[UCAT_REG_N];
                break;
            }

            case OP_DUP: {
                if (sp == 0U) { err = UCAT_ERR_STACK_UNDERFLOW; goto vm_exit; }
                ucat_num_t dup_v = stack[sp - 1U];
                VM_PUSH(dup_v);
                break;
            }

            case OP_RET_VAL: {
                ucat_num_t rv;
                VM_POP(rv);
                vm->ret_val = rv;
                if (csp == 0U) {
                    vm->halted = 1U;
                    err = UCAT_OK;
                    goto vm_exit;
                }
                csp--;
                pc = call_stack[csp];
                if (vm->irq_stack[csp] != 0U) {
                    vm->irq_active &= (uint8_t)~(1U << (vm->irq_stack[csp] - 1U));
                }
                break;
            }

            case OP_PUSH_RET:
                VM_PUSH(vm->ret_val);
                break;

            case OP_NOT: {
                ucat_num_t a;
                VM_POP(a);
                VM_PUSH((a == 0.0f) ? 1.0f : 0.0f);
                break;
            }

            case OP_BITWISE: {
                uint8_t sub = code[pc++];
                if (sub == 6U) {
                    ucat_num_t a;
                    VM_POP(a);
                    VM_PUSH((ucat_num_t)(~(int32_t)a));
                } else {
                    ucat_num_t bf, af;
                    VM_POP(bf);
                    VM_POP(af);
                    uint32_t ua = (uint32_t)(int32_t)af;
                    uint32_t ub = (uint32_t)(int32_t)bf;
                    int32_t res = 0;
                    switch (sub) {
                        case 0U: res = (int32_t)(ua & ub); break;
                        case 1U: res = (int32_t)(ua | ub); break;
                        case 2U: res = (int32_t)(~(ua | ub)); break;
                        case 3U: res = (int32_t)(ua ^ ub); break;
                        case 4U: res = (int32_t)(ua << (ub & 31U)); break;
                        case 5U: res = (int32_t)(ua >> (ub & 31U)); break;
                        default: break;
                    }
                    VM_PUSH((ucat_num_t)res);
                }
                break;
            }

            case OP_MATH_EXT: {
                uint8_t sub = code[pc++];
                unsigned int tmp_sp = sp;
                ucat_num_t res = vm_exec_math_ext(sub, stack, &tmp_sp, &err);
                sp = tmp_sp;
                if (err != UCAT_OK) goto vm_exit;
                VM_PUSH(res);
                break;
            }

            case OP_STR_LIT: {
                uint8_t mode  = code[pc++];
                uint8_t sid   = code[pc++];
                uint16_t soff = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                if (sid < UCAT_MAX_STR_VARS) {
                    if (mode == 0U) vm_cstr_copy(vm->str_vars[sid], UCAT_STR_VAR_LEN, prog->strings + soff);
                    else vm_cstr_cat(vm->str_vars[sid], UCAT_STR_VAR_LEN, prog->strings + soff);
                }
                if (mode != 0U) {
                    VM_PUSH((sid < UCAT_MAX_STR_VARS) ? (ucat_num_t)strlen(vm->str_vars[sid]) : 0.0f);
                }
                break;
            }

            case OP_STR_OP: {
                uint8_t sub  = code[pc++];
                uint8_t asid = code[pc++];
                uint8_t bsid = code[pc++];
                switch (sub) {
                    case 0U:
                        if (asid < UCAT_MAX_STR_VARS && bsid < UCAT_MAX_STR_VARS) {
                            vm_cstr_copy(vm->str_vars[asid], UCAT_STR_VAR_LEN, vm->str_vars[bsid]);
                        }
                        break;
                    case 1U: {
                        const char *src = (bsid < UCAT_MAX_STR_VARS) ? vm->str_vars[bsid] : vm->fmt_buf;
                        if (asid < UCAT_MAX_STR_VARS) vm_cstr_cat(vm->str_vars[asid], UCAT_STR_VAR_LEN, src);
                        VM_PUSH((asid < UCAT_MAX_STR_VARS) ? (ucat_num_t)strlen(vm->str_vars[asid]) : 0.0f);
                        break;
                    }
                    case 2U:
                        VM_PUSH((asid < UCAT_MAX_STR_VARS) ? (ucat_num_t)strlen(vm->str_vars[asid]) : 0.0f);
                        break;
                    case 3U: {
                        ucat_num_t cntf, startf;
                        VM_POP(cntf); VM_POP(startf);
                        int32_t st = (int32_t)startf, ct = (int32_t)cntf;
                        if (asid < UCAT_MAX_STR_VARS && bsid < UCAT_MAX_STR_VARS) {
                            size_t sl = strlen(vm->str_vars[bsid]);
                            if (st < 0) st = 0;
                            if ((size_t)st >= sl || ct <= 0) {
                                vm->str_vars[asid][0] = '\0';
                            } else {
                                size_t ncpy = sl - (size_t)st;
                                if ((size_t)ct < ncpy) ncpy = (size_t)ct;
                                if (ncpy >= UCAT_STR_VAR_LEN) ncpy = UCAT_STR_VAR_LEN - 1U;
                                memmove(vm->str_vars[asid], vm->str_vars[bsid] + st, ncpy);
                                vm->str_vars[asid][ncpy] = '\0';
                            }
                            VM_PUSH((ucat_num_t)strlen(vm->str_vars[asid]));
                        } else {
                            VM_PUSH(0.0f);
                        }
                        break;
                    }
                    case 4U: {
                        const char *hay = (asid < UCAT_MAX_STR_VARS) ? vm->str_vars[asid] : "";
                        const char *ndl = (bsid < UCAT_MAX_STR_VARS) ? vm->str_vars[bsid] : vm->fmt_buf;
                        const char *hit = strstr(hay, ndl);
                        VM_PUSH(hit ? (ucat_num_t)(size_t)(hit - hay) : -1.0f);
                        break;
                    }
                    case 5U: {
                        const char *sa = (asid < UCAT_MAX_STR_VARS) ? vm->str_vars[asid] : "";
                        const char *sb = (bsid < UCAT_MAX_STR_VARS) ? vm->str_vars[bsid] : vm->fmt_buf;
                        int cmp = strcmp(sa, sb);
                        VM_PUSH((cmp < 0) ? -1.0f : ((cmp > 0) ? 1.0f : 0.0f));
                        break;
                    }
                    case 6U: {
                        ucat_num_t cf;
                        VM_POP(cf);
                        if (asid < UCAT_MAX_STR_VARS) {
                            vm->str_vars[asid][0] = (char)(uint8_t)(int32_t)cf;
                            vm->str_vars[asid][1] = '\0';
                        }
                        VM_PUSH(1.0f);
                        break;
                    }
                    case 7U: {
                        ucat_num_t idxf;
                        VM_POP(idxf);
                        int32_t idx = (int32_t)idxf;
                        if (asid < UCAT_MAX_STR_VARS && idx >= 0 && (size_t)idx < strlen(vm->str_vars[asid])) {
                            VM_PUSH((ucat_num_t)(uint8_t)vm->str_vars[asid][idx]);
                        } else {
                            VM_PUSH(-1.0f);
                        }
                        break;
                    }
                    case 8U: {
                        ucat_num_t vf;
                        VM_POP(vf);
                        if (asid < UCAT_MAX_STR_VARS) vm_fmt_num(vf, vm->str_vars[asid], UCAT_STR_VAR_LEN);
                        VM_PUSH((asid < UCAT_MAX_STR_VARS) ? (ucat_num_t)strlen(vm->str_vars[asid]) : 0.0f);
                        break;
                    }
                    case 9U:
                        VM_PUSH((asid < UCAT_MAX_STR_VARS) ? vm_parse_num(vm->str_vars[asid]) : 0.0f);
                        break;
                    case 10U:
                        if (asid < UCAT_MAX_STR_VARS && hal && hal->print_str) {
                            hal->print_str(vm->user_ctx, vm->str_vars[asid]);
                        }
                        break;
                    case 11U: {
                        int32_t wx = vm->text_x, wy = vm->text_y;
                        if (bsid) {
                            ucat_num_t yf, xf;
                            VM_POP(yf); VM_POP(xf);
                            wx = (int32_t)xf; wy = (int32_t)yf;
                        }
                        if (asid < UCAT_MAX_STR_VARS) fb_draw_text(vm, wx, wy, vm->str_vars[asid], bsid ? 0U : 1U);
                        break;
                    }
                    case 12U:
                    case 13U: {
                        if (sub == 13U && hal && hal->print_str) {
                            const char *prm = (bsid < UCAT_MAX_STR_VARS) ? vm->str_vars[bsid] : vm->fmt_buf;
                            hal->print_str(vm->user_ctx, prm);
                        }
                        if (asid < UCAT_MAX_STR_VARS) {
                            if (vm->input_q_count > 0U) {
                                vm_cstr_copy(vm->str_vars[asid], UCAT_STR_VAR_LEN, vm->input_queue[0]);
                                uint8_t qi;
                                for (qi = 1U; qi < vm->input_q_count; qi++) {
                                    vm_cstr_copy(vm->input_queue[qi - 1U], UCAT_STR_VAR_LEN, vm->input_queue[qi]);
                                }
                                vm->input_q_count--;
                            } else {
#ifndef UCAT_NO_STDIO
                                if (fgets(vm->str_vars[asid], UCAT_STR_VAR_LEN, stdin) != NULL) {
                                    size_t sl = strlen(vm->str_vars[asid]);
                                    while (sl > 0U && (vm->str_vars[asid][sl - 1U] == '\n' || vm->str_vars[asid][sl - 1U] == '\r')) {
                                        vm->str_vars[asid][--sl] = '\0';
                                    }
                                } else {
                                    vm->str_vars[asid][0] = '\0';
                                }
#else
                                vm->str_vars[asid][0] = '\0';
#endif
                            }
                            VM_PUSH((ucat_num_t)strlen(vm->str_vars[asid]));
                        } else {
                            VM_PUSH(0.0f);
                        }
                        break;
                    }
                    default:
                        break;
                }
                break;
            }

            case OP_FMT: {
                uint8_t sub  = code[pc++];
                uint8_t arg  = code[pc++];
                uint16_t soff = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                switch (sub) {
                    case 0U: vm->fmt_buf[0] = '\0'; break;
                    case 1U: vm_cstr_cat(vm->fmt_buf, UCAT_STR_VAR_LEN, prog->strings + soff); break;
                    case 2U: {
                        ucat_num_t v;
                        VM_POP(v);
                        char nbuf[24];
                        vm_fmt_num(v, nbuf, sizeof(nbuf));
                        vm_cstr_cat(vm->fmt_buf, UCAT_STR_VAR_LEN, nbuf);
                        break;
                    }
                    case 3U:
                        if (arg < UCAT_MAX_STR_VARS) vm_cstr_cat(vm->fmt_buf, UCAT_STR_VAR_LEN, vm->str_vars[arg]);
                        break;
                    case 4U:
                        if (hal && hal->print_str) hal->print_str(vm->user_ctx, vm->fmt_buf);
                        break;
                    case 5U: {
                        int32_t wx = vm->text_x, wy = vm->text_y;
                        if (arg) {
                            ucat_num_t yf, xf;
                            VM_POP(yf); VM_POP(xf);
                            wx = (int32_t)xf; wy = (int32_t)yf;
                        }
                        fb_draw_text(vm, wx, wy, vm->fmt_buf, arg ? 0U : 1U);
                        break;
                    }
                    case 6U:
                        if (arg < UCAT_MAX_STR_VARS) vm_cstr_copy(vm->str_vars[arg], UCAT_STR_VAR_LEN, vm->fmt_buf);
                        VM_PUSH((ucat_num_t)strlen(vm->fmt_buf));
                        break;
                    default:
                        break;
                }
                break;
            }

            case OP_ARY_UTIL: {
                uint8_t sub  = code[pc++];
                uint8_t aid0 = code[pc++];
                uint8_t aid1 = code[pc++];
                if (aid0 >= prog->array_count) {
                    if (sub == 3U) VM_PUSH(-1.0f); else VM_PUSH(0.0f);
                    break;
                }
                const ucat_array_info_t *a0 = &prog->arrays[aid0];
                if (sub == 0U) {
                    ucat_num_t val; VM_POP(val);
                    uint16_t i;
                    for (i = 0U; i < a0->size; i++) vm->ary_pool[a0->base + i] = val;
                    VM_PUSH((ucat_num_t)a0->size);
                } else if (sub == 1U) {
                    ucat_num_t cntf; VM_POP(cntf);
                    if (aid1 >= prog->array_count) { VM_PUSH(0.0f); break; }
                    const ucat_array_info_t *a1 = &prog->arrays[aid1];
                    int32_t cnt = (int32_t)cntf;
                    uint16_t lim = (cnt <= 0) ? 0U : (uint16_t)cnt;
                    if (lim > a0->size) lim = a0->size;
                    if (lim > a1->size) lim = a1->size;
                    if (lim > 0U) memmove(vm->ary_pool + a0->base, vm->ary_pool + a1->base, (size_t)lim * sizeof(ucat_num_t));
                    VM_PUSH((ucat_num_t)lim);
                } else if (sub == 2U) {
                    VM_PUSH((ucat_num_t)a0->size);
                } else if (sub == 3U) {
                    ucat_num_t val; VM_POP(val);
                    int32_t hit = -1;
                    uint16_t i;
                    for (i = 0U; i < a0->size; i++) {
                        if (vm->ary_pool[a0->base + i] == val) { hit = (int32_t)i; break; }
                    }
                    VM_PUSH((ucat_num_t)hit);
                } else if (sub == 4U) {
                    uint16_t i;
                    for (i = 1U; i < a0->size; i++) {
                        ucat_num_t key = vm->ary_pool[a0->base + i];
                        int32_t j = (int32_t)i - 1;
                        while (j >= 0 && vm->ary_pool[a0->base + (uint32_t)j] > key) {
                            vm->ary_pool[a0->base + (uint32_t)j + 1U] = vm->ary_pool[a0->base + (uint32_t)j];
                            j--;
                        }
                        vm->ary_pool[a0->base + (uint32_t)(j + 1)] = key;
                    }
                    VM_PUSH((ucat_num_t)a0->size);
                }
                break;
            }

            case OP_TRY_BEGIN: {
                uint16_t catch_pc = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                if (vm->try_depth >= UCAT_TRY_STACK_SIZE) {
                    err = UCAT_ERR_CALL_OVERFLOW;
                    goto vm_exit;
                }
                ucat_try_frame_t *tf = &vm->try_stack[vm->try_depth++];
                tf->catch_pc = catch_pc;
                tf->sp       = (uint16_t)sp;
                tf->csp      = (uint16_t)csp;
                break;
            }

            case OP_TRY_END:
                if (vm->try_depth > 0U) vm->try_depth--;
                break;

            case OP_SYS_IO: {
                uint8_t sub  = code[pc++];
                uint8_t arg0 = code[pc++];
                uint8_t arg1 = code[pc++];
                unsigned int tmp_sp = sp;
                ucat_num_t res = vm_exec_sys_io(vm, prog, sub, arg0, arg1, stack, &tmp_sp, &err);
                sp = tmp_sp;
                if (err != UCAT_OK) goto vm_exit;
                VM_PUSH(res);
                break;
            }

            case OP_JMP:
                pc = uc_read_u16(code + pc);
                break;

            case OP_JZ: {
                uint16_t target = uc_read_u16(code + pc);
                pc += 2U;
                ucat_num_t cond;
                VM_POP(cond);
                if (cond == 0.0f) {
                    pc = target;
                }
                break;
            }

            case OP_CALL: {
                uint16_t target = uc_read_u16(code + pc);
                pc += 2U;
                if (csp >= UCAT_CALL_STACK_SIZE) {
                    err = UCAT_ERR_CALL_OVERFLOW;
                    goto vm_exit;
                }
                call_stack[csp]    = (uint16_t)pc;
                vm->irq_stack[csp] = 0U;
                csp++;
                pc = target;
                break;
            }

            case OP_RET:
                if (csp == 0U) {
                    vm->halted = 1U;
                    err = UCAT_OK;
                    goto vm_exit;
                }
                csp--;
                pc = call_stack[csp];
                if (vm->irq_stack[csp] != 0U) {
                    vm->irq_active &= (uint8_t)~(1U << (vm->irq_stack[csp] - 1U));
                }
                break;

            case OP_SYSCALL: {
                uint8_t  sys_id  = code[pc++];
                uint16_t str_off = uc_read_u16(code + pc);
                pc = (uint16_t)(pc + 2U);
                const char *cmd_name = prog->strings + str_off;

                /* Sync fast CPU register variables to vm->regs before C hardware hooks */
                vm->regs[UCAT_REG_N] = reg_n;
                vm->regs[UCAT_REG_X] = reg_x;
                vm->regs[UCAT_REG_Y] = reg_y;
                vm->regs[UCAT_REG_Z] = reg_z;

                /*
                 * Hardware Bridge Switch Statement (O(#command))
                 * Define platform-specific C hooks for ESP32, TI-83, or server HAL here.
                 */
                switch ((ucat_syscall_t)sys_id) {
                    case UCAT_SYS_WLAN:
                        /* TODO: Add ESP32/Wi-Fi C driver hook using vm->regs[N..Z] */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_GPIO:
                        /* TODO: Add GPIO read/write C driver hook (e.g. X=pin, Y=state) */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_I2C:
                        /* TODO: Add I2C peripheral C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_SPI:
                        /* TODO: Add SPI peripheral C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_UART:
                        /* TODO: Add UART serial C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_ADC:
                        /* TODO: Add ADC analog read C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_PWM:
                        /* TODO: Add PWM duty-cycle C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_BLE:
                        /* TODO: Add Bluetooth LE C hook */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_MUS:
                        /* Soundtrack/MIDI driver hook (N = track_id: 0=stop, 1=E1M1, 2=Intermission, 3=Death/Finale) */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;

                    case UCAT_SYS_CUSTOM:
                    default:
                        /* Custom O(#command) hooks dispatched by cmd_name string */
                        if (hal && hal->syscall) {
                            hal->syscall(vm->user_ctx, sys_id, cmd_name, vm->regs);
                        }
                        break;
                }

                /* Reload registers in case hardware C hook modified N, X, Y, or Z */
                reg_n = vm->regs[UCAT_REG_N];
                reg_x = vm->regs[UCAT_REG_X];
                reg_y = vm->regs[UCAT_REG_Y];
                reg_z = vm->regs[UCAT_REG_Z];
                break;
            }

            default:
                err = UCAT_ERR_SYNTAX;
                vm->halted = 1U;
                goto vm_exit;
        }
    }

vm_exit:
    if (err != UCAT_OK && vm->try_depth > 0U && sp < UCAT_STACK_SIZE) {
        ucat_try_frame_t tf = vm->try_stack[--vm->try_depth];
        sp  = tf.sp;
        csp = tf.csp;
        pc  = tf.catch_pc;
        stack[sp++] = (ucat_num_t)err;
        err = UCAT_OK;
        vm->halted = 0U;
        goto vm_loop_top;
    }
    vm->regs[UCAT_REG_N] = reg_n;
    vm->regs[UCAT_REG_X] = reg_x;
    vm->regs[UCAT_REG_Y] = reg_y;
    vm->regs[UCAT_REG_Z] = reg_z;
    vm->pc       = (uint16_t)pc;
    vm->sp       = (uint16_t)sp;
    vm->csp      = (uint16_t)csp;
    vm->last_err = err;
    return err;
}

const char *ucat_err_str(ucat_err_t err) {
    switch (err) {
        case UCAT_OK:                  return "OK";
        case UCAT_ERR_INVALID_ARG:     return "Invalid argument";
        case UCAT_ERR_SYNTAX:          return "Syntax error";
        case UCAT_ERR_UNCLOSED_PAREN:  return "Unclosed parenthesis or bracket";
        case UCAT_ERR_UNMATCHED_PAREN: return "Unmatched closing parenthesis or bracket";
        case UCAT_ERR_UNCLOSED_LOOP:   return "Unclosed '((' infinite loop scope";
        case UCAT_ERR_UNMATCHED_LOOP:  return "Unmatched '))' without '(('";
        case UCAT_ERR_UNCLOSED_COMMENT:return "Unclosed '_comment_' block";
        case UCAT_ERR_UNCLOSED_STRING: return "Unclosed string literal";
        case UCAT_ERR_UNCLOSED_BLOCK:  return "Unclosed function or interrupt block (missing @end)";
        case UCAT_ERR_UNDEFINED_LABEL: return "Undefined @label reference";
        case UCAT_ERR_DUPLICATE_LABEL: return "Duplicate @label definition";
        case UCAT_ERR_UNEXPECTED_END:  return "Unexpected @end outside function/interrupt block";
        case UCAT_ERR_UNDEFINED_ARRAY: return "Undeclared array access";
        case UCAT_ERR_DUPLICATE_ARRAY: return "Duplicate #ARY declaration";
        case UCAT_ERR_BAD_ARRAY_DIM:   return "Invalid #ARY dimension";
        case UCAT_ERR_CAPACITY:        return "Compiler/VM static capacity exceeded";
        case UCAT_ERR_STACK_OVERFLOW:  return "VM operand stack overflow";
        case UCAT_ERR_STACK_UNDERFLOW: return "VM operand stack underflow";
        case UCAT_ERR_CALL_OVERFLOW:   return "VM call stack overflow";
        case UCAT_ERR_DIV_ZERO:        return "Division by zero";
        case UCAT_ERR_DOMAIN:          return "Math domain error (negative radical)";
        case UCAT_ERR_ARRAY_OOB:       return "Array index out of bounds";
        case UCAT_ERR_CLEARED_FUNC:    return "Attempted jump to CR()-cleared function block";
        case UCAT_ERR_STEP_LIMIT:      return "VM execution step budget reached";
        case UCAT_ERR_INVALID_PROGRAM: return "Invalid or uncompiled program";
        case UCAT_ERR_IO:              return "Runtime I/O or user-thrown error";
        default:                       return "Unknown error";
    }
}
