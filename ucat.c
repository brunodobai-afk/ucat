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
} ucat_lexer_t;

static void lexer_init(ucat_lexer_t *lex, const char *src, uint16_t len) {
    memset(lex, 0, sizeof(*lex));
    lex->src  = src;
    lex->len  = len;
    lex->pos  = 0;
    lex->line = 1;
    lex->col  = 1;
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
        return TOK_IDENT;
    }
    if (len == 3) {
        if (memcmp(s, "CRA", 3) == 0) return TOK_KW_CRA;
        if (memcmp(s, "DSP", 3) == 0) return TOK_KW_DSP;
        if (memcmp(s, "UCW", 3) == 0) return TOK_KW_UCW;
        if (memcmp(s, "UWC", 3) == 0) return TOK_KW_UWC;
        if (memcmp(s, "IUC", 3) == 0) return TOK_KW_IUC;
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
        tok.type = TOK_EOF;
        return tok;
    }

    char c = lexer_peek(lex);

    /* Single-character punctuation */
    switch (c) {
        case '(': (void)lexer_advance(lex); tok.type = TOK_LPAREN;    tok.len = 1; return tok;
        case ')': (void)lexer_advance(lex); tok.type = TOK_RPAREN;    tok.len = 1; return tok;
        case '[': (void)lexer_advance(lex); tok.type = TOK_LBRACK;    tok.len = 1; return tok;
        case ']': (void)lexer_advance(lex); tok.type = TOK_RBRACK;    tok.len = 1; return tok;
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
            if (uc_streq_n(id, id_len, "ARY")) {
                tok.type = TOK_DIR_ARY;
                tok.len  = (uint16_t)(pend - tok.offset);
                return tok;
            }
            if (uc_streq_n(id, id_len, "De")) {
                tok.type = TOK_DIR_DE;
                tok.len  = (uint16_t)(pend - tok.offset);
                return tok;
            }
            if (uc_streq_n(id, id_len, "screen")) {
                tok.type = TOK_DIR_SCREEN;
                tok.len  = (uint16_t)(pend - tok.offset);
                return tok;
            }
            if (uc_streq_n(id, id_len, "IUCAT0")) {
                tok.type = TOK_DIR_IUCAT0;
                tok.len  = (uint16_t)(pend - tok.offset);
                return tok;
            }
            if (uc_streq_n(id, id_len, "IUCAT1")) {
                tok.type = TOK_DIR_IUCAT1;
                tok.len  = (uint16_t)(pend - tok.offset);
                return tok;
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

typedef struct ucat_parser {
    ucat_lexer_t    lex;
    ucat_token_t    cur;
    ucat_token_t    next;
    uint8_t         has_next;

    ucat_program_t *prog;
    ucat_diag_t    *diag;
    uint8_t         pass; /* 1 = validate + collect symbols, 2 = emit bytecode */
    uint8_t         emit;

    int8_t          active_func_id;        /* >=0 when inside @name, -1 when outside */
    int8_t          active_isr;            /* 0/1 inside inline #IUCAT0/1, -1 when none */
    int16_t         isr_label_id[2];       /* Label id for #IUCATn J(name), or -1 */
    uint16_t        isr_ref_line[2];
    uint16_t        isr_ref_col[2];
    uint16_t        active_skip_patch_pc;  /* JMP placeholder before @func / #IUCAT block */
    uint16_t        loop_depth;            /* Active (( ... )) nesting */

    ucat_patch_t    patches[UCAT_MAX_PATCHES];
    uint16_t        patch_count;

    ucat_alias_t    aliases[UCAT_MAX_ALIASES];
    uint8_t         alias_count;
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
static ucat_err_t parse_statement(ucat_parser_t *p, uint16_t depth);

/* Helper: check whether `((` at cur is a loop scope `(( ... ))` rather than
 * nested arithmetic grouping like `((V(1) W V(2)) M V(3))`.
 * Precondition: cur == TOK_LPAREN and peek_next == TOK_LPAREN with adjacent offset. */
static int is_loop_scope_open(ucat_parser_t *p) {
    ucat_token_t nxt = parser_peek_next(p);
    ucat_lexer_t scan;
    lexer_init(&scan, p->lex.src, p->lex.len);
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
        } else if (t.type == TOK_EQ_ASSIGN || t.type == TOK_DIR_SCREEN ||
                   t.type == TOK_DIR_ARY || t.type == TOK_DIR_DE ||
                   t.type == TOK_KW_CRA || t.type == TOK_KW_CR ||
                   t.type == TOK_KW_DSP || t.type == TOK_KW_UH ||
                   t.type == TOK_KW_UV || t.type == TOK_KW_U ||
                   t.type == TOK_KW_CF || t.type == TOK_KW_CL ||
                   t.type == TOK_KW_BG || t.type == TOK_KW_RC ||
                   t.type == TOK_KW_SP || t.type == TOK_KW_BL ||
                   t.type == TOK_KW_UCW || t.type == TOK_KW_UWC ||
                   t.type == TOK_KW_J || t.type == TOK_KW_O ||
                   t.type == TOK_KW_IF || t.type == TOK_AT_LABEL) {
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
    if (t.type == TOK_RPAREN || t.type == TOK_DIR_SCREEN || t.type == TOK_DIR_ARY ||
        t.type == TOK_DIR_DE || t.type == TOK_KW_CRA || t.type == TOK_KW_CR ||
        t.type == TOK_KW_DSP || t.type == TOK_KW_UH || t.type == TOK_KW_UV ||
        t.type == TOK_KW_CF || t.type == TOK_KW_CL || t.type == TOK_KW_BG ||
        t.type == TOK_KW_RC || t.type == TOK_KW_SP || t.type == TOK_KW_BL ||
        t.type == TOK_KW_U || t.type == TOK_KW_UCW || t.type == TOK_KW_UWC ||
        t.type == TOK_KW_J || t.type == TOK_KW_O || t.type == TOK_KW_IF ||
        t.type == TOK_AT_LABEL || t.type == TOK_AT_END) {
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
        } else if (t.type == TOK_EQ_ASSIGN || t.type == TOK_KW_J ||
                   t.type == TOK_DIR_SCREEN || t.type == TOK_DIR_ARY ||
                   t.type == TOK_DIR_DE || t.type == TOK_KW_CRA ||
                   t.type == TOK_KW_CR || t.type == TOK_KW_DSP ||
                   t.type == TOK_KW_UH || t.type == TOK_KW_UV ||
                   t.type == TOK_KW_CF || t.type == TOK_KW_CL ||
                   t.type == TOK_KW_BG || t.type == TOK_KW_RC ||
                   t.type == TOK_KW_SP || t.type == TOK_KW_BL ||
                   t.type == TOK_KW_U || t.type == TOK_KW_UCW ||
                   t.type == TOK_KW_UWC || t.type == TOK_KW_O ||
                   t.type == TOK_KW_IF || t.type == TOK_AT_LABEL) {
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

    if (uc_strcasecmp_n(ks, klen, "Up") == 0)         *out_key = UCAT_KEY_UP;
    else if (uc_strcasecmp_n(ks, klen, "Down") == 0)  *out_key = UCAT_KEY_DOWN;
    else if (uc_strcasecmp_n(ks, klen, "Left") == 0)  *out_key = UCAT_KEY_LEFT;
    else if (uc_strcasecmp_n(ks, klen, "Right") == 0) *out_key = UCAT_KEY_RIGHT;
    else if (uc_strcasecmp_n(ks, klen, "Enter") == 0) *out_key = UCAT_KEY_ENTER;
    else if (uc_strcasecmp_n(ks, klen, "Space") == 0) *out_key = UCAT_KEY_SPACE;
    else if (uc_strcasecmp_n(ks, klen, "Esc") == 0)   *out_key = UCAT_KEY_ESC;
    else if (uc_strcasecmp_n(ks, klen, "Back") == 0)  *out_key = UCAT_KEY_BACK;
    else if (uc_strcasecmp_n(ks, klen, "Clear") == 0) *out_key = UCAT_KEY_CLEAR;
    else if (uc_strcasecmp_n(ks, klen, "2nd") == 0)   *out_key = UCAT_KEY_2ND;
    else if (uc_strcasecmp_n(ks, klen, "Alpha") == 0) *out_key = UCAT_KEY_ALPHA;
    else if (uc_strcasecmp_n(ks, klen, "Mode") == 0)  *out_key = UCAT_KEY_MODE;
    else if (uc_strcasecmp_n(ks, klen, "Del") == 0)   *out_key = UCAT_KEY_DEL;
    else if (uc_strcasecmp_n(ks, klen, "F1") == 0)    *out_key = UCAT_KEY_F1;
    else if (uc_strcasecmp_n(ks, klen, "F2") == 0)    *out_key = UCAT_KEY_F2;
    else if (uc_strcasecmp_n(ks, klen, "F3") == 0)    *out_key = UCAT_KEY_F3;
    else if (uc_strcasecmp_n(ks, klen, "F4") == 0)    *out_key = UCAT_KEY_F4;
    else if (klen == 1 && uc_is_alpha(ks[0])) {
        char up = (ks[0] >= 'a' && ks[0] <= 'z') ? (char)(ks[0] - 'a' + 'A') : ks[0];
        *out_key = (uint8_t)up;
    } else if (klen == 1 && uc_is_digit(ks[0])) {
        *out_key = (uint8_t)ks[0];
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
            /* Array read: name[idx] or name[ix, iy] */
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

            if (p->cur.type != TOK_LBRACK) {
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

            err = emit_u8(p, is_2d ? OP_ARY_LOAD2D : OP_ARY_LOAD);
            if (err != UCAT_OK) return err;
            return emit_u8(p, (uint8_t)ary_id);
        }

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
        case TOK_KW_R: {
            /* Unary prefix math: Si(x), Co(x), Ta(x), Sq(x), Fl(x), Ab(x), R(x) */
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
                default:        return UCAT_ERR_SYNTAX;
            }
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
    err = parse_cmp_tail(p, stmt_top, depth);
    if (err != UCAT_OK) return err;
    err = parse_and_tail(p, stmt_top, depth);
    if (err != UCAT_OK) return err;
    return parse_or_tail(p, stmt_top, depth);
}

/* Parse jump/call emit for J(name) or UWC(ms) E J(name) */
static ucat_err_t parse_jump_target(ucat_parser_t *p, uint8_t is_uwc) {
    ucat_err_t err = parser_expect(p, TOK_KW_J, UCAT_ERR_SYNTAX, "Expected 'J'");
    if (err != UCAT_OK) return err;

    char name[UCAT_MAX_NAME_LEN];
    uint16_t nline = 0, ncol = 0;
    err = parse_paren_ident(p, name, sizeof(name), &nline, &ncol);
    if (err != UCAT_OK) return err;

    if (!p->emit) {
        return UCAT_OK;
    }

    int lid = find_label(p->prog, name, (uint16_t)strlen(name));
    if (lid < 0) {
        return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nline, ncol, "Undefined label in J()");
    }

    const ucat_label_info_t *lbl = &p->prog->labels[lid];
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
        return emit_u16(p, lbl->start_pc);
    }
    err = emit_u16(p, 0x0000U);
    if (err != UCAT_OK) return err;
    return add_patch(p, patch_pc, (uint8_t)lid);
}

/* Parse #screen E(...) */
static ucat_err_t parse_screen(ucat_parser_t *p) {
    ucat_err_t err = parser_advance(p); /* consume #screen */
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

    while (p->lex.pos < p->lex.len && (lexer_peek(&p->lex) == ' ' || lexer_peek(&p->lex) == '\t')) {
        (void)lexer_advance(&p->lex);
    }

    /* Quoted string literal inside #screen E("...") */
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
            return parse_error(p, UCAT_ERR_UNCLOSED_STRING, q_line, q_col, "Unclosed string in #screen E()");
        }
        uint16_t str_len = (uint16_t)(p->lex.pos - 1U - str_start);
        while (p->lex.pos < p->lex.len && uc_is_space(lexer_peek(&p->lex))) {
            (void)lexer_advance(&p->lex);
        }
        if (p->lex.pos >= p->lex.len || lexer_peek(&p->lex) != ')') {
            return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Expected ')' after string in #screen E()");
        }
        (void)lexer_advance(&p->lex);

        uint16_t str_off = 0;
        err = add_string(p, p->lex.src + str_start, str_len, 1, &str_off);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, OP_PRINT_STR);
        if (err != UCAT_OK) return err;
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
        return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in #screen E()");
    }
    uint16_t raw_end = (uint16_t)(p->lex.pos - 1U);

    /* Trim trailing whitespace */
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
        err = emit_u8(p, OP_PRINT_VAR);
        if (err != UCAT_OK) return err;
        err = emit_u8(p, reg);
        if (err != UCAT_OK) return err;
        return parser_advance(p);
    }

    /* Check array element access: arr[idx] */
    if (raw_len >= 4 && raw[raw_len - 1U] == ']') {
        const char *lbr = (const char *)memchr(raw, '[', raw_len);
        if (lbr != NULL && lbr > raw) {
            uint16_t aname_len = (uint16_t)(lbr - raw);
            int ary_id = find_array(p->prog, raw, aname_len);
            if (ary_id >= 0) {
                /* Sub-parse arr[...] as a primary expression using a saved lexer state */
                ucat_lexer_t saved_lex = p->lex;
                parser_rewind(p, raw_start, lp_line, lp_col);
                p->lex.len = raw_end;
                err = parser_advance(p);
                if (err != UCAT_OK) return err;
                err = parse_primary(p, 0);
                if (err != UCAT_OK) return err;
                if (p->cur.type != TOK_EOF) {
                    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token in #screen E() array expression");
                }
                p->lex      = saved_lex;
                p->has_next = 0;
                err = emit_u8(p, OP_PRINT_VAL);
                if (err != UCAT_OK) return err;
                return parser_advance(p);
            }
        }
    }

    /* Check compile-time #De alias */
    if (raw_len > 0U && p->lex.aliases != NULL) {
        int alid = find_alias(&p->lex, raw, raw_len);
        if (alid >= 0) {
            ucat_lexer_t saved_lex = p->lex;
            lexer_init(&p->lex, p->aliases[alid].body, p->aliases[alid].body_len);
            p->lex.aliases     = p->aliases;
            p->lex.alias_count = p->alias_count;
            p->has_next        = 0;
            err = parser_advance(p);
            if (err != UCAT_OK) return err;
            err = parse_expr(p, 0, 0);
            if (err != UCAT_OK) return err;
            if (p->cur.type != TOK_EOF) {
                return parse_err_cur(p, UCAT_ERR_SYNTAX, "Unexpected token in #screen E() alias");
            }
            p->lex      = saved_lex;
            p->has_next = 0;
            err = emit_u8(p, OP_PRINT_VAL);
            if (err != UCAT_OK) return err;
            return parser_advance(p);
        }
    }

    /* Otherwise treat as literal text string */
    uint16_t str_off = 0;
    err = add_string(p, raw, raw_len, 0, &str_off);
    if (err != UCAT_OK) return err;
    err = emit_u8(p, OP_PRINT_STR);
    if (err != UCAT_OK) return err;
    err = emit_u16(p, str_off);
    if (err != UCAT_OK) return err;
    return parser_advance(p);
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

    if (p->cur.type != TOK_REG || p->cur.sub != UCAT_REG_X) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected 'X=' after #ARY(name)");
    }
    err = parser_advance(p);
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after X in #ARY");
    if (err != UCAT_OK) return err;
    uint16_t dim_x = 0;
    err = parse_ary_dim(p, &dim_x);
    if (err != UCAT_OK) return err;

    if (p->cur.type == TOK_COMMA) {
        err = parser_advance(p);
        if (err != UCAT_OK) return err;
    }

    if (p->cur.type != TOK_REG || p->cur.sub != UCAT_REG_Y) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected 'Y=' after X= in #ARY");
    }
    err = parser_advance(p);
    if (err != UCAT_OK) return err;
    err = parser_expect(p, TOK_EQ_ASSIGN, UCAT_ERR_SYNTAX, "Expected '=' after Y in #ARY");
    if (err != UCAT_OK) return err;
    uint16_t dim_y = 0;
    err = parse_ary_dim(p, &dim_y);
    if (err != UCAT_OK) return err;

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
        ucat_array_info_t *ary = &p->prog->arrays[p->prog->array_count++];
        memcpy(ary->name, name, strlen(name) + 1U);
        ary->base  = p->prog->array_pool_used;
        ary->dim_x = dim_x;
        ary->dim_y = dim_y;
        ary->size  = (uint16_t)total;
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
    err = parser_expect(p, TOK_HASH, UCAT_ERR_SYNTAX, "Expected '#' command inside O()");
    if (err != UCAT_OK) return err;

    if (p->cur.type != TOK_IDENT) {
        return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected command name after '#' in O(#cmd)");
    }
    const char *cmd = p->cur.ptr;
    uint16_t cmd_len = p->cur.len;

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

/* Parse conditional suffix `E( block )` or `E J(name)` after an expression */
static ucat_err_t parse_cond_suffix(ucat_parser_t *p, uint16_t depth) {
    ucat_err_t err = parser_advance(p); /* consume 'E' */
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
        uint16_t lp_line = p->cur.line;
        uint16_t lp_col  = p->cur.col;
        err = parser_advance(p); /* consume '(' */
        if (err != UCAT_OK) return err;

        err = emit_u8(p, OP_JZ);
        if (err != UCAT_OK) return err;
        uint16_t jz_patch = p->prog->code_len;
        err = emit_u16(p, 0x0000U);
        if (err != UCAT_OK) return err;

        while (p->cur.type != TOK_RPAREN) {
            if (p->cur.type == TOK_EOF) {
                return parse_error(p, UCAT_ERR_UNCLOSED_PAREN, lp_line, lp_col, "Unclosed '(' in E() conditional block");
            }
            err = parse_statement(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
        }
        err = parser_advance(p); /* consume ')' */
        if (err != UCAT_OK) return err;

        if (p->emit) {
            uc_write_u16(p->prog->code + jz_patch, p->prog->code_len);
        }
        return UCAT_OK;
    }

    return parse_err_cur(p, UCAT_ERR_SYNTAX, "Expected '(' or 'J(label)' after 'E'");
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

/* Parse a single statement */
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
            return parse_screen(p);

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
            if (p->cur.len >= sizeof(name)) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "Label name too long");
            }
            memcpy(name, p->cur.ptr, p->cur.len);
            name[p->cur.len] = '\0';

            if (p->pass == 1) {
                if (find_label(p->prog, name, p->cur.len) >= 0) {
                    return parse_error(p, UCAT_ERR_DUPLICATE_LABEL, nline, ncol, "Duplicate @label definition");
                }
                if (p->prog->label_count >= UCAT_MAX_LABELS) {
                    return parse_error(p, UCAT_ERR_CAPACITY, nline, ncol, "Maximum number of labels exceeded");
                }
                uint8_t lid = p->prog->label_count++;
                ucat_label_info_t *lbl = &p->prog->labels[lid];
                memcpy(lbl->name, name, p->cur.len + 1U);
                lbl->start_pc = UCAT_INVALID_PC;
                lbl->end_pc   = UCAT_INVALID_PC;
                lbl->is_func  = 0;
                if (p->loop_depth == 0 && p->active_isr < 0 && p->active_func_id < 0) {
                    p->active_func_id = (int8_t)lid;
                }
            } else {
                int lid = find_label(p->prog, name, p->cur.len);
                if (lid < 0) {
                    return parse_error(p, UCAT_ERR_UNDEFINED_LABEL, nline, ncol, "Internal label lookup failure");
                }
                ucat_label_info_t *lbl = &p->prog->labels[lid];
                if (lbl->is_func) {
                    if (p->active_func_id >= 0 || p->active_isr >= 0) {
                        return parse_error(p, UCAT_ERR_UNCLOSED_BLOCK, nline, ncol, "Previous block missing @end");
                    }
                    err = emit_u8(p, OP_JMP);
                    if (err != UCAT_OK) return err;
                    p->active_skip_patch_pc = p->prog->code_len;
                    err = emit_u16(p, 0x0000U);
                    if (err != UCAT_OK) return err;
                    p->active_func_id = (int8_t)lid;
                }
                lbl->start_pc = p->prog->code_len;
            }
            return parser_advance(p);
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
            /* Check array assignment name[idx] = expr vs expression read */
            char name[UCAT_MAX_NAME_LEN];
            uint16_t nline = p->cur.line;
            uint16_t ncol  = p->cur.col;
            if (p->cur.len >= sizeof(name)) {
                return parse_err_cur(p, UCAT_ERR_CAPACITY, "Identifier too long");
            }
            memcpy(name, p->cur.ptr, p->cur.len);
            name[p->cur.len] = '\0';

            ucat_token_t nxt = parser_peek_next(p);
            if (nxt.type != TOK_LBRACK) {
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

            if (p->cur.type == TOK_EQ_ASSIGN) {
                err = parser_advance(p); /* consume '=' */
                if (err != UCAT_OK) return err;
                err = parse_expr(p, 0, (uint16_t)(depth + 1U));
                if (err != UCAT_OK) return err;
                err = emit_u8(p, is_2d ? OP_ARY_STORE2D : OP_ARY_STORE);
                if (err != UCAT_OK) return err;
                return emit_u8(p, (uint8_t)ary_id);
            }

            /* It was an array read starting an expression (e.g., arr[X] E V(1) E(...)) */
            err = emit_u8(p, is_2d ? OP_ARY_LOAD2D : OP_ARY_LOAD);
            if (err != UCAT_OK) return err;
            err = emit_u8(p, (uint8_t)ary_id);
            if (err != UCAT_OK) return err;

            err = parse_mul_tail(p, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            err = parse_add_tail(p, (uint16_t)(depth + 1U));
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
                return emit_u16(p, loop_start_pc);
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
        case TOK_KW_SI:
        case TOK_KW_CO:
        case TOK_KW_TA:
        case TOK_KW_SQ:
        case TOK_KW_FL:
        case TOK_KW_AB:
        case TOK_KW_R:
        case TOK_MINUS:
        case TOK_NUM:
        parse_expr_stmt:
            err = parse_expr(p, 1, (uint16_t)(depth + 1U));
            if (err != UCAT_OK) return err;
            if (p->cur.type == TOK_KW_E || p->cur.type == TOK_KW_IF) {
                return parse_cond_suffix(p, depth);
            }
            return UCAT_OK;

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

void ucat_vm_init(ucat_vm_t *vm, ucat_program_t *prog, const ucat_hal_t *hal, void *user_ctx) {
    if (!vm) return;
    memset(vm, 0, sizeof(*vm));
    vm->prog     = prog;
    vm->hal      = hal;
    vm->user_ctx = user_ctx;
    vm->halted   = (prog && prog->valid) ? 0U : 1U;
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
                vm->timers[i].active = 0U;
                vm->active_timers--;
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
        if (max_steps != 0U && steps >= max_steps) {
            err = UCAT_ERR_STEP_LIMIT;
            goto vm_exit;
        }

        if (vm->irq_req[0] || vm->irq_req[1] || vm->active_timers != 0U) {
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

            case OP_DISPLAY_UNTIL:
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
                        if (vm->irq_req[0] || vm->irq_req[1] || vm->active_timers != 0U) {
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
                    vm->timers[free_slot].target_pc = target;
                    vm->timers[free_slot].is_call   = is_call;
                    vm->timers[free_slot].active    = 1U;
                    vm->active_timers++;
                }
                break;
            }

            case OP_KEY: {
                uint8_t key = code[pc++];
                uint8_t pressed = 0;
                if (hal && hal->key_pressed) {
                    pressed = hal->key_pressed(vm->user_ctx, (ucat_key_t)key) ? 1U : 0U;
                }
                VM_PUSH(pressed ? 1.0f : 0.0f);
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
        default:                       return "Unknown error";
    }
}
