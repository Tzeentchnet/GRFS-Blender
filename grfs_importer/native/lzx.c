/*
 * Minimal LZX decoder for Xbox 360 XMemCompress ("native" LZX) streams.
 *
 * Written from the public LZX format description (Microsoft CAB/LZX spec):
 *   - 16-bit little-endian words, read MSB first
 *   - block types: 1 verbatim, 2 aligned-offset, 3 uncompressed
 *   - delta-coded tree lengths through a 20 symbol pre-tree
 *   - repeated-offset queue R0/R1/R2
 *
 * The caller splits the XMem container into frames (each a separately
 * byte-aligned chunk of LZX bits); decoder state (window, trees, offsets,
 * current block) is carried across frames.
 *
 * Build (macOS):  cc -O2 -shared -fPIC -o liblzx.dylib lzx.c
 * Build (Linux):  cc -O2 -shared -fPIC -o liblzx.so lzx.c
 * Build (Win):    cl /O2 /LD lzx.c /Fe:lzx.dll
 */
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#ifdef LZX_DEBUG
#include <stdio.h>
#endif

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT __attribute__((visibility("default")))
#endif

#define NUM_CHARS 256
#define PRETREE_SYMS 20
#define ALIGNED_SYMS 8
#define LENGTH_SYMS 249
#define MAX_MAIN_SYMS (256 + 50 * 8)
#define TABLE_BITS 16
#ifndef LZX_PAD_ODD
#define LZX_PAD_ODD 0 /* XMemCompress does not pad odd raw blocks */
#endif

typedef struct {
    const uint8_t *p, *end;
    uint32_t buf;
    int bits;
} bitreader;

typedef struct {
    int window_bits;
    uint32_t window_size;
    uint8_t *window;
    uint32_t pos; /* absolute decode position (wraps through window) */
    uint32_t out_pos; /* absolute position of next byte handed to caller */
    int raw_odd;

    uint32_t R0, R1, R2;
    int main_syms;
    int header_read;
    int intel;
    int block_type;
    uint32_t block_remaining;
    int pad_pending;

    uint8_t main_len[MAX_MAIN_SYMS];
    uint8_t len_len[LENGTH_SYMS];
    uint8_t aligned_len[ALIGNED_SYMS];
    uint16_t *main_table;
    uint16_t *len_table;
    uint16_t aligned_table[1 << 7];
    int len_tree_empty;

    uint32_t pos_base[52];
    uint8_t extra[52];
} lzx_ctx;

/* ---------------- bit reader ---------------- */
static inline void br_fill(bitreader *b) {
    while (b->bits <= 16) {
        uint32_t w = 0;
        if (b->p + 1 < b->end) {
            w = (uint32_t)b->p[0] | ((uint32_t)b->p[1] << 8);
            b->p += 2;
        } else if (b->p < b->end) {
            w = b->p[0];
            b->p += 1;
        } else {
            /* past end: feed zeros, but still advance "virtually" */
            b->p += 2;
        }
        b->buf |= w << (16 - b->bits);
        b->bits += 16;
    }
}
static inline uint32_t br_peek(bitreader *b, int n) { return b->buf >> (32 - n); }
static inline void br_drop(bitreader *b, int n) { b->buf <<= n; b->bits -= n; }
static inline uint32_t br_read(bitreader *b, int n) {
    if (n == 0) return 0;
    br_fill(b);
    uint32_t v = br_peek(b, n);
    br_drop(b, n);
    return v;
}

/* ---------------- huffman ---------------- */
/* Fill a direct lookup table of 2^tbits entries. Returns 0 ok, 1 empty, -1 bad */
static int build_table(const uint8_t *lens, int nsyms, int tbits, uint16_t *table) {
    uint32_t count[17] = {0}, next[17];
    int i, any = 0;
    for (i = 0; i < nsyms; i++) {
        if (lens[i] > tbits) return -1;
        count[lens[i]]++;
        if (lens[i]) any = 1;
    }
    if (!any) {
        memset(table, 0xFF, sizeof(uint16_t) << tbits);
        return 1;
    }
    uint32_t code = 0;
    count[0] = 0;
    for (i = 1; i <= tbits; i++) {
        code = (code + count[i - 1]) << 1;
        next[i] = code;
    }
    uint32_t filled = 0;
    for (i = 0; i < nsyms; i++) {
        int l = lens[i];
        if (!l) continue;
        uint32_t c = next[l]++;
        uint32_t start = c << (tbits - l);
        uint32_t n = 1u << (tbits - l);
        if (start + n > (1u << tbits)) return -1;
        for (uint32_t k = 0; k < n; k++) table[start + k] = (uint16_t)i;
        filled += n;
    }
    (void)filled;
    return 0;
}

static inline int decode_sym(bitreader *b, const uint16_t *table, int tbits, const uint8_t *lens) {
    br_fill(b);
    uint16_t s = table[br_peek(b, tbits)];
    if (s == 0xFFFF) return -1;
    br_drop(b, lens[s]);
    return s;
}

static int read_lengths(lzx_ctx *c, bitreader *b, uint8_t *lens, int first, int last) {
    uint8_t pre_len[PRETREE_SYMS];
    uint16_t pre_table[1 << 10];
    int i;
    for (i = 0; i < PRETREE_SYMS; i++) pre_len[i] = (uint8_t)br_read(b, 4);
    memset(pre_table, 0xFF, sizeof(pre_table));
    if (build_table(pre_len, PRETREE_SYMS, 10, pre_table) < 0) return -1;
    for (i = first; i < last;) {
        int z = decode_sym(b, pre_table, 10, pre_len);
        if (z < 0) return -1;
        if (z == 17) {
            int y = (int)br_read(b, 4) + 4;
            while (y-- && i < last) lens[i++] = 0;
        } else if (z == 18) {
            int y = (int)br_read(b, 5) + 20;
            while (y-- && i < last) lens[i++] = 0;
        } else if (z == 19) {
            int y = (int)br_read(b, 1) + 4;
            z = decode_sym(b, pre_table, 10, pre_len);
            if (z < 0) return -1;
            int v = lens[i] - z;
            if (v < 0) v += 17;
            while (y-- && i < last) lens[i++] = (uint8_t)v;
        } else {
            int v = lens[i] - z;
            if (v < 0) v += 17;
            lens[i++] = (uint8_t)v;
        }
    }
    (void)c;
    return 0;
}

/* ---------------- public API ---------------- */
EXPORT void *lzx_create(int window_bits) {
    if (window_bits < 15 || window_bits > 21) return NULL;
    lzx_ctx *c = (lzx_ctx *)calloc(1, sizeof(lzx_ctx));
    if (!c) return NULL;
    c->window_bits = window_bits;
    c->window_size = 1u << window_bits;
    c->window = (uint8_t *)calloc(c->window_size, 1);
    c->main_table = (uint16_t *)malloc(sizeof(uint16_t) << TABLE_BITS);
    c->len_table = (uint16_t *)malloc(sizeof(uint16_t) << TABLE_BITS);
    if (!c->window || !c->main_table || !c->len_table) {
        free(c->window); free(c->main_table); free(c->len_table); free(c);
        return NULL;
    }
    /* position slots */
    uint32_t base = 0;
    for (int i = 0; i < 52; i++) {
        int e = (i < 4) ? 0 : (i - 2) / 2;
        if (e > 17) e = 17;
        c->extra[i] = (uint8_t)e;
        c->pos_base[i] = base;
        base += 1u << e;
    }
    int slots;
    switch (window_bits) {
        case 20: slots = 42; break;
        case 21: slots = 50; break;
        default: slots = window_bits * 2; break;
    }
    c->main_syms = NUM_CHARS + slots * 8;
    return c;
}

EXPORT void lzx_reset(void *vc) {
    lzx_ctx *c = (lzx_ctx *)vc;
    c->pos = 0;
    c->out_pos = 0;
    c->raw_odd = 0;
    c->R0 = c->R1 = c->R2 = 1;
    c->header_read = 0;
    c->intel = 0;
    c->block_type = 0;
    c->block_remaining = 0;
    c->pad_pending = 0;
    memset(c->main_len, 0, sizeof(c->main_len));
    memset(c->len_len, 0, sizeof(c->len_len));
    memset(c->window, 0, c->window_size);
}

EXPORT void lzx_free(void *vc) {
    lzx_ctx *c = (lzx_ctx *)vc;
    if (!c) return;
    free(c->window); free(c->main_table); free(c->len_table); free(c);
}

/*
 * Decode one frame. `in`/`in_len` is the frame's compressed bytes,
 * `out_len` the number of bytes it must produce.
 * Returns number of bytes written (== out_len) or negative error code.
 */
EXPORT int lzx_decode_frame(void *vc, const uint8_t *in, int in_len, uint8_t *out, int out_len) {
    lzx_ctx *c = (lzx_ctx *)vc;
    bitreader b = {in, in + in_len, 0, 0};
    const uint32_t wmask = c->window_size - 1;
    uint32_t frame_start = c->out_pos;
    int togo = out_len - (int)(c->pos - c->out_pos); /* bytes already produced by an overrun */

    if (!c->header_read) {
        c->intel = (int)br_read(&b, 1);
        if (c->intel) { br_read(&b, 16); br_read(&b, 16); }
        c->header_read = 1;
    }

    while (togo > 0) {
        if (c->block_remaining == 0) {
            c->block_type = (int)br_read(&b, 3);
            uint32_t hi = br_read(&b, 16), lo = br_read(&b, 8);
            c->block_remaining = (hi << 8) | lo;
            c->raw_odd = (int)(c->block_remaining & 1);
#ifdef LZX_DEBUG
            fprintf(stderr, "block type %d len %u (frame togo %d, inpos %ld/%d)\n", c->block_type, c->block_remaining, togo, (long)(b.p - in), in_len);
#endif
            switch (c->block_type) {
                case 2:
                    for (int i = 0; i < ALIGNED_SYMS; i++) c->aligned_len[i] = (uint8_t)br_read(&b, 3);
                    memset(c->aligned_table, 0xFF, sizeof(c->aligned_table));
                    if (build_table(c->aligned_len, ALIGNED_SYMS, 7, c->aligned_table) < 0) return -2;
                    /* fallthrough */
                case 1:
                    if (read_lengths(c, &b, c->main_len, 0, 256)) return -3;
                    if (read_lengths(c, &b, c->main_len, 256, c->main_syms)) return -3;
                    memset(c->main_table, 0xFF, sizeof(uint16_t) << TABLE_BITS);
                    if (build_table(c->main_len, c->main_syms, TABLE_BITS, c->main_table) < 0) return -4;
                    if (read_lengths(c, &b, c->len_len, 0, LENGTH_SYMS)) return -3;
                    memset(c->len_table, 0xFF, sizeof(uint16_t) << TABLE_BITS);
                    {
                        int r = build_table(c->len_len, LENGTH_SYMS, TABLE_BITS, c->len_table);
                        if (r < 0) return -5;
                        c->len_tree_empty = (r == 1);
                    }
                    break;
                case 3: {
                    /* realign to 16 bits; an aligned stream skips a full word */
                    br_fill(&b);
                    int drop = b.bits & 15;
                    if (drop == 0 && b.bits >= 16) drop = 16; /* consumed padding word */
                    br_drop(&b, drop);
                    /* rewind any whole buffered words back into the byte pointer */
                    b.p -= (b.bits / 16) * 2;
                    b.bits = 0; b.buf = 0;
                    if (b.p + 12 > b.end) return -6;
                    c->R0 = b.p[0] | (b.p[1] << 8) | (b.p[2] << 16) | ((uint32_t)b.p[3] << 24);
                    c->R1 = b.p[4] | (b.p[5] << 8) | (b.p[6] << 16) | ((uint32_t)b.p[7] << 24);
                    c->R2 = b.p[8] | (b.p[9] << 8) | (b.p[10] << 16) | ((uint32_t)b.p[11] << 24);
                    b.p += 12;
                    break;
                }
                default:
                    return -7;
            }
        }

        int this_run = (int)c->block_remaining;
        if (this_run > togo) this_run = togo;
        togo -= this_run;
        c->block_remaining -= (uint32_t)this_run;

        if (c->block_type == 3) {
            if (b.p + this_run > b.end) return -8;
            for (int i = 0; i < this_run; i++) {
                c->window[c->pos & wmask] = *b.p++;
                c->pos++;
            }
            if (c->block_remaining == 0 && c->raw_odd && LZX_PAD_ODD) {
                b.p++;
                c->raw_odd = 0;
            }
            /* resume bit reading after raw bytes */
            b.bits = 0; b.buf = 0;
            continue;
        }

        while (this_run > 0) {
            int sym = decode_sym(&b, c->main_table, TABLE_BITS, c->main_len);
            if (sym < 0) return -9;
            if (sym < NUM_CHARS) {
                c->window[c->pos & wmask] = (uint8_t)sym;
                c->pos++;
                this_run--;
                continue;
            }
            sym -= NUM_CHARS;
            int mlen = sym & 7;
            if (mlen == 7) {
                if (c->len_tree_empty) return -10;
                int f = decode_sym(&b, c->len_table, TABLE_BITS, c->len_len);
                if (f < 0) return -10;
                mlen += f;
            }
            mlen += 2;
            int slot = sym >> 3;
            uint32_t off;
            if (slot == 0) {
                off = c->R0;
            } else if (slot == 1) {
                off = c->R1; c->R1 = c->R0; c->R0 = off;
            } else if (slot == 2) {
                off = c->R2; c->R2 = c->R0; c->R0 = off;
            } else {
                int e = c->extra[slot];
                off = c->pos_base[slot] - 2;
                if (c->block_type == 2) {
                    if (e > 3) {
                        off += br_read(&b, e - 3) << 3;
                        int a = decode_sym(&b, c->aligned_table, 7, c->aligned_len);
                        if (a < 0) return -11;
                        off += (uint32_t)a;
                    } else if (e == 3) {
                        int a = decode_sym(&b, c->aligned_table, 7, c->aligned_len);
                        if (a < 0) return -11;
                        off += (uint32_t)a;
                    } else if (e > 0) {
                        off += br_read(&b, e);
                    }
                } else {
                    if (e > 16) {
                        uint32_t hi = br_read(&b, 16);
                        off += (hi << (e - 16)) | br_read(&b, e - 16);
                    } else {
                        off += br_read(&b, e);
                    }
                }
                c->R2 = c->R1; c->R1 = c->R0; c->R0 = off;
            }
            /* copy match through the window */
            uint32_t src = c->pos - off;
            for (int i = 0; i < mlen; i++) {
                c->window[(c->pos) & wmask] = c->window[(src + i) & wmask];
                c->pos++;
            }
            this_run -= mlen;
        }
        if (this_run < 0) {
            /* match overran block; borrow from following block / frame */
            int over = -this_run;
            if ((uint32_t)over > c->block_remaining) return -12;
            c->block_remaining -= (uint32_t)over;
            togo -= over;
        }
    }

    /* copy produced frame out of the window */
    for (int i = 0; i < out_len; i++) out[i] = c->window[(frame_start + (uint32_t)i) & wmask];
    c->out_pos = frame_start + (uint32_t)out_len;
    return out_len;
}
