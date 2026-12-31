/* Fills watermarks with a neural network (LaMa), without running it on every frame.
 *
 * The network paints key frames. The frames between them get that painting moved along with the picture: motion is
 * measured around the mark and carried into it. A painting is kept for as long as it still fits what surrounds it, so a
 * calm scene is painted once and can't flicker; wild ones are painted more often.
 *
 * Runs on ONNX Runtime, which the caller has loaded. No libc and no float arguments, like clean.c. */
#include "onnxruntime_c_api.h"
typedef unsigned char u8;
typedef __SIZE_TYPE__ usize;
#ifdef _WIN32
#define API __declspec(dllexport)
#else
#define API __attribute__((visibility("default")))
#endif

enum { N = 256, STEP = 8, HALF = 5, LEVELS = 4, PULL = 9, FITS = 5, WILD = 10 };
static int min(int a, int b) { return a < b ? a : b; }
static int max(int a, int b) { return a > b ? a : b; }
static float fmin2(float a, float b) { return a < b ? a : b; }
static float fmax2(float a, float b) { return a > b ? a : b; }
static float size1(float a) { return a < 0 ? -a : a; }
static int down(float v) { int i = (int)v; return i > v ? i - 1 : i; }
static u8 tone(float v) { return v <= 0 ? 0 : v >= 255 ? 255 : (u8)(v + .5f); }

/* --------------------------------------------------------------- network */

typedef struct { const OrtApi *api; OrtEnv *env; OrtSession *session; OrtMemoryInfo *info; float in[3 * N * N], mask[N * N], sum[4]; } Brain;

API int brain_size(void) { return (int)sizeof(Brain); }

/* Returns null when it's ready, or the reason it isn't. */
API const char *brain_open(Brain *b, const OrtApiBase *base, const ORTCHAR_T *path, int threads) {
    const OrtApi *a = b->api = base->GetApi(16);
    OrtSessionOptions *options;
    OrtStatus *bad;
    if (!a) return "ONNX Runtime is too old";
    if ((bad = a->CreateEnv(ORT_LOGGING_LEVEL_FATAL, "clean", &b->env))) return a->GetErrorMessage(bad);
    if ((bad = a->CreateSessionOptions(&options))) return a->GetErrorMessage(bad);
    bad = a->SetIntraOpNumThreads(options, threads);
    if (!bad) bad = a->SetSessionGraphOptimizationLevel(options, ORT_ENABLE_ALL);
    if (!bad) bad = a->AddSessionConfigEntry(options, "session.disable_quant_qdq", "1");        /* unpack the 8-bit weights once, now */
    if (!bad) bad = a->AddSessionConfigEntry(options, "session.intra_op.allow_spinning", "0");   /* idle threads shouldn't warm a phone */
    if (!bad) bad = a->CreateSession(b->env, path, options, &b->session);
    a->ReleaseSessionOptions(options);
    if (bad) return a->GetErrorMessage(bad);
    if ((bad = a->CreateCpuMemoryInfo(OrtArenaAllocator, OrtMemTypeDefault, &b->info))) return a->GetErrorMessage(bad);
    return 0;
}

API void brain_close(Brain *b) {
    if (b->info) b->api->ReleaseMemoryInfo(b->info);
    if (b->session) b->api->ReleaseSession(b->session);
    if (b->env) b->api->ReleaseEnv(b->env);
    b->info = 0; b->session = 0; b->env = 0;
}

/* ------------------------------------------------------------------ state */

typedef struct { int w, h; u8 *grey, *hole; } Small;      /* one step of a shrinking picture */
typedef struct { float x, y; } Move;

typedef struct {
    Brain *brain;
    int w, h, gw, gh, ready, runs;
    int left, top, right, bottom;                           /* around the mark */
    u8 *mask, *soft, *rim;                                  /* rim: the known pixels right around the mark */
    u8 *key, *next;                                         /* finished key frames */
    Small now[LEVELS], old[LEVELS];
    Move *flow, *map, *map2, *spare;                        /* on a grid of every STEP pixels */
    u8 *sure;
    float *paint, *pull[PULL];                              /* RGB and weight */
    int pw[PULL], ph[PULL];
} State;

static void *take(u8 **room, usize bytes) { u8 *at = *room; *room += (bytes + 15) & ~(usize)15; return at; }

static usize lay(State *s, u8 *room, int w, int h) {
    u8 *start = room;
    usize all = (usize)w * h;
    s->w = w; s->h = h; s->gw = w / STEP + 2; s->gh = h / STEP + 2;
    s->mask = take(&room, all); s->soft = take(&room, all); s->rim = take(&room, all);
    s->key = take(&room, all * 3); s->next = take(&room, all * 3);
    for (int n = 0, a = w, b = h; n < LEVELS; n++, a = (a + 1) / 2, b = (b + 1) / 2) {
        s->now[n].w = s->old[n].w = a; s->now[n].h = s->old[n].h = b;
        s->now[n].grey = take(&room, a * b); s->old[n].grey = take(&room, a * b); s->now[n].hole = s->old[n].hole = take(&room, a * b);
    }
    usize grid = (usize)s->gw * s->gh * sizeof(Move);
    s->flow = take(&room, grid); s->map = take(&room, grid); s->map2 = take(&room, grid); s->spare = take(&room, grid); s->sure = take(&room, grid);
    s->paint = take(&room, all * 4 * sizeof(float));
    for (int n = 0, a = w, b = h; n < PULL; n++, a = (a + 1) / 2, b = (b + 1) / 2) { s->pw[n] = a; s->ph[n] = b; s->pull[n] = take(&room, (usize)a * b * 4 * sizeof(float)); }
    return room - start;
}

API int paint_space(int w, int h) { State s; return (int)(sizeof(State) + 64 + lay(&s, 0, w, h)); }

API void paint_prepare(void *memory, Brain *brain, int w, int h, const u8 *mask) {
    State *s = memory;
    lay(s, (u8 *)memory + ((sizeof(State) + 15) & ~(usize)15), w, h);
    s->brain = brain; s->ready = 0; s->runs = 0;
    s->left = w; s->top = h; s->right = s->bottom = 0;
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        int sum = 0, wide = 0;
        for (int dy = -5; dy <= 5; dy++) for (int dx = -5; dx <= 5; dx++) {
            int on = mask[min(max(y + dy, 0), h - 1) * w + min(max(x + dx, 0), w - 1)] != 0;
            wide |= on; if (dx * dx <= 1 && dy * dy <= 1) sum += on;
        }
        int at = y * w + x, on = mask[at] != 0;
        s->mask[at] = (u8)on; s->rim[at] = (u8)(!on && wide); s->soft[at] = on ? 255 : (u8)(sum * 28);
        if (on) { s->left = min(s->left, x); s->right = max(s->right, x + 1); s->top = min(s->top, y); s->bottom = max(s->bottom, y + 1); }
    }
    for (int i = 0; i < w * h; i++) s->now[0].hole[i] = s->mask[i];
    for (int n = 1; n < LEVELS; n++) {
        Small *l = &s->now[n], *up = &s->now[n - 1];
        for (int y = 0; y < l->h; y++) for (int x = 0; x < l->w; x++) {
            int any = 0;
            for (int j = 0; j < 4; j++) any |= up->hole[min(2 * y + j / 2, up->h - 1) * up->w + min(2 * x + j % 2, up->w - 1)];
            l->hole[y * l->w + x] = (u8)any;
        }
    }
}

/* --------------------------------------------------------------- painting */

static void sample(const u8 *rgb, int w, int h, float x, float y, float *out) {
    x = fmin2(fmax2(x, 0), w - 1.001f); y = fmin2(fmax2(y, 0), h - 1.001f);
    int ix = (int)x, iy = (int)y;
    float a = x - ix, b = y - iy;
    const u8 *p = rgb + (iy * w + ix) * 3, *q = p + (iy < h - 1 ? w * 3 : 0);
    for (int k = 0; k < 3; k++) out[k] = (p[k] * (1 - a) + p[k + 3] * a) * (1 - b) + (q[k] * (1 - a) + q[k + 3] * a) * b;
}

/* Paint every hole pixel of a w*h picture. A long mark takes a few overlapping squares, to keep detail. */
static int dream(State *s, u8 *rgb) {
    Brain *b = s->brain;
    const OrtApi *a = b->api;
    const u8 *hole = s->mask;
    int w = s->w, h = s->h, left = s->left, top = s->top, right = s->right, bottom = s->bottom;
    if (right <= left) return 1;
    int bw = right - left, bh = bottom - top, big = max(bw, bh), small = min(bw, bh);
    int side = max(N, max(min(small * 5 / 2, big * 3 / 2), big * 2 / 5)), count = 1;
    if (big * 3 / 2 <= max(side, N * 3 / 2)) side = max(side, big * 3 / 2);
    else count = (big * 5 + side * 3 - 1) / (side * 3);
    int cw = min(side, w), ch = min(side, h);
    for (int i = 0; i < w * h * 4; i++) s->paint[i] = 0;
    for (int n = 0; n < count; n++) {
        int part = count > 1 ? big * (2 * n + 1) / (2 * count) : big / 2;
        int cx = bw >= bh ? left + part : left + bw / 2, cy = bw >= bh ? top + bh / 2 : top + part;
        int x0 = min(max(cx - cw / 2, 0), w - cw), y0 = min(max(cy - ch / 2, 0), h - ch);
        float kx = (float)cw / N, ky = (float)ch / N;
        int fine = max(1, min(4, (int)(fmax2(kx, ky) + .99f)));
        for (int y = 0; y < N; y++) for (int x = 0; x < N; x++) {
            float sum[3] = {0, 0, 0}, c[3];
            int on = 0;
            for (int j = 0; j < fine; j++) for (int i = 0; i < fine; i++) {
                float px = x0 + (x + (i + .5f) / fine) * kx - .5f, py = y0 + (y + (j + .5f) / fine) * ky - .5f;
                sample(rgb, w, h, px, py, c);
                for (int k = 0; k < 3; k++) sum[k] += c[k];
                int ix = min(max(down(px), 0), w - 1), iy = min(max(down(py), 0), h - 1);
                on |= hole[iy * w + ix] | hole[iy * w + min(ix + 1, w - 1)] | hole[min(iy + 1, h - 1) * w + ix] | hole[min(iy + 1, h - 1) * w + min(ix + 1, w - 1)];
            }
            for (int k = 0; k < 3; k++) b->in[(k * N + y) * N + x] = sum[k] / (fine * fine * 255);
            b->mask[y * N + x] = on ? 1 : 0;
        }
        const int64_t shape[4] = {1, 3, N, N}, flat[4] = {1, 1, N, N};
        const char *names[2] = {"image", "mask"}, *result[1] = {"output"};
        OrtValue *in[2] = {0, 0}, *out = 0;
        float *made = 0;
        OrtStatus *bad = a->CreateTensorWithDataAsOrtValue(b->info, b->in, sizeof b->in, shape, 4, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[0]);
        if (!bad) bad = a->CreateTensorWithDataAsOrtValue(b->info, b->mask, sizeof b->mask, flat, 4, ONNX_TENSOR_ELEMENT_DATA_TYPE_FLOAT, &in[1]);
        if (!bad) bad = a->Run(b->session, 0, names, (const OrtValue *const *)in, 2, result, 1, &out);
        if (!bad) bad = a->GetTensorMutableData(out, (void **)&made);
        if (!bad) for (int y = max(y0, top); y < min(y0 + ch, bottom); y++) for (int x = max(x0, left); x < min(x0 + cw, right); x++) if (hole[y * w + x]) {
            float px = fmin2(fmax2((x - x0 + .5f) / kx - .5f, 0), N - 1.001f), py = fmin2(fmax2((y - y0 + .5f) / ky - .5f, 0), N - 1.001f);
            int ix = (int)px, iy = (int)py;
            float u = px - ix, v = py - iy, near = count == 1 ? 1 : .02f + fmax2(0, 1 - size1(bw >= bh ? 2 * (x - cx) / (float)cw : 2 * (y - cy) / (float)ch));
            near *= near;
            float *to = s->paint + (y * w + x) * 4;
            for (int k = 0; k < 3; k++) {
                const float *p = made + (k * N + iy) * N + ix;
                to[k] += near * ((p[0] * (1 - u) + p[1] * u) * (1 - v) + (p[N] * (1 - u) + p[N + 1] * u) * v);
            }
            to[3] += near;
        }
        for (int i = 0; i < 2; i++) if (in[i]) a->ReleaseValue(in[i]);
        if (out) a->ReleaseValue(out);
        if (bad) { a->ReleaseStatus(bad); return 0; }
        s->runs++;
    }
    for (int i = 0; i < w * h; i++) if (hole[i] && s->paint[i * 4 + 3] > 0) for (int k = 0; k < 3; k++) rgb[i * 3 + k] = tone(s->paint[i * 4 + k] / s->paint[i * 4 + 3]);
    return 1;
}

/* ---------------------------------------------------------------- motion */

static void shrink(Small *l, const u8 *rgb) {
    for (int i = 0; i < l[0].w * l[0].h; i++) l[0].grey[i] = (u8)((77 * rgb[i * 3] + 150 * rgb[i * 3 + 1] + 29 * rgb[i * 3 + 2]) >> 8);
    for (int n = 1; n < LEVELS; n++) for (int y = 0; y < l[n].h; y++) for (int x = 0; x < l[n].w; x++) {
        const Small *u = &l[n - 1];
        int sum = 2;
        for (int j = 0; j < 4; j++) sum += u->grey[min(2 * y + j / 2, u->h - 1) * u->w + min(2 * x + j % 2, u->w - 1)];
        l[n].grey[y * l[n].w + x] = (u8)(sum / 4);
    }
}

/* Average difference (times 16) between the patch of a at x, y and the one of b that is dx, dy further on; -1 if hardly any of it is known. */
static int compare(const Small *a, const Small *b, int x, int y, int dx, int dy) {
    int sum = 0, seen = 0, w = a->w, h = a->h;
    for (int j = -HALF; j <= HALF; j++) {
        int ay = y + j, by = ay + dy;
        if (ay < 0 || by < 0 || ay >= h || by >= h) continue;
        int from = max(-HALF, max(-x, -x - dx)), to = min(HALF, min(w - 1 - x, w - 1 - x - dx));
        const u8 *p = a->grey + ay * w + x, *q = b->grey + by * w + x + dx, *m = a->hole + ay * w + x, *o = a->hole + by * w + x + dx;
        for (int i = from; i <= to; i++) { int use = !(m[i] | o[i]), d = p[i] - q[i]; sum += use * (d < 0 ? -d : d); seen += use; }
    }
    return seen * 4 < (2 * HALF + 1) * (2 * HALF + 1) ? -1 : sum * 16 / seen;
}

static Move between(const Move *grid, int gw, int gh, float x, float y) {
    x = fmin2(fmax2(x / STEP, 0), gw - 1.001f); y = fmin2(fmax2(y / STEP, 0), gh - 1.001f);
    int ix = (int)x, iy = (int)y;
    float a = x - ix, b = y - iy;
    const Move *p = grid + iy * gw + ix, *q = p + gw;
    Move m = {(p[0].x * (1 - a) + p[1].x * a) * (1 - b) + (q[0].x * (1 - a) + q[1].x * a) * b,
              (p[0].y * (1 - a) + p[1].y * a) * (1 - b) + (q[0].y * (1 - a) + q[1].y * a) * b};
    return m;
}

/* Give the grid points that couldn't be measured the motion of the ones around them. */
static void spread(Move *f, const u8 *sure, int gw, int gh) {
    Move mean = {0, 0};
    int n = 0;
    for (int i = 0; i < gw * gh; i++) if (sure[i]) { mean.x += f[i].x; mean.y += f[i].y; n++; }
    if (n) { mean.x /= n; mean.y /= n; }
    for (int i = 0; i < gw * gh; i++) if (!sure[i]) f[i] = mean;
    for (int turn = 0; turn < 48; turn++) for (int j = 0; j < gw * gh; j++) {
        int i = turn & 1 ? gw * gh - 1 - j : j, x = i % gw, y = i / gw, c = 0;
        if (sure[i]) continue;
        Move sum = {0, 0};
        if (x) sum.x += f[i - 1].x, sum.y += f[i - 1].y, c++;
        if (y) sum.x += f[i - gw].x, sum.y += f[i - gw].y, c++;
        if (x < gw - 1) sum.x += f[i + 1].x, sum.y += f[i + 1].y, c++;
        if (y < gh - 1) sum.x += f[i + gw].x, sum.y += f[i + gw].y, c++;
        f[i].x += 1.7f * (sum.x / c - f[i].x); f[i].y += 1.7f * (sum.y / c - f[i].y);
    }
}

/* Where each grid point of a was in b, improving on what f already says. Works from level `first` down to full size. */
static void track(State *s, const Small *a, const Small *b, Move *f, int first) {
    int gw = s->gw, gh = s->gh;
    for (int n = first; n >= 0; n--) {
        const Small *p = &a[n], *q = &b[n];
        float k = (float)(1 << n);
        int skip = n > 1 ? 1 << (n - 1) : 1;                 /* small levels need fewer points */
        for (int gy = 0; gy < gh; gy += skip) for (int gx = 0; gx < gw; gx += skip) {
            int i = gy * gw + gx, x = min(gx * STEP, s->w - 1) >> n, y = min(gy * STEP, s->h - 1) >> n;
            /* far from the mark a rough answer will do */
            if (!n && (gx * STEP < s->left - 40 || gx * STEP > s->right + 40 || gy * STEP < s->top - 40 || gy * STEP > s->bottom + 40)) { s->sure[i] = 1; continue; }
            int bx = down(f[i].x / k + .5f), by = down(f[i].y / k + .5f), hx = bx, hy = by;
            int best = compare(p, q, x, y, bx, by);
            s->sure[i] = best >= 0;
            if (best < 0) continue;
            best -= 6;                                       /* flat areas should stay put */
            #define TRY(X, Y) { int tx = (X), ty = (Y); if (tx != bx || ty != by) { int d = compare(p, q, x, y, tx, ty); \
                if (d >= 0) { d += 2 * (max(tx - hx, hx - tx) + max(ty - hy, hy - ty)); if (d < best) { best = d; bx = tx; by = ty; } } } }
            if (gx && s->sure[i - skip]) TRY(down(f[i - skip].x / k + .5f), down(f[i - skip].y / k + .5f))
            if (gy && s->sure[i - skip * gw]) TRY(down(f[i - skip * gw].x / k + .5f), down(f[i - skip * gw].y / k + .5f))
            if (n == first && first) for (int dy = -3; dy <= 3; dy++) for (int dx = -3; dx <= 3; dx++) TRY(hx + dx, hy + dy)
            for (int turn = 0; turn < 4; turn++) {
                int ox = bx, oy = by;
                TRY(ox - 1, oy) TRY(ox + 1, oy) TRY(ox, oy - 1) TRY(ox, oy + 1)
                if (bx == ox && by == oy) break;
            }
            float sx = 0, sy = 0;
            if (!n) {                                        /* between whole pixels */
                int c = compare(p, q, x, y, bx, by), l = compare(p, q, x, y, bx - 1, by), r = compare(p, q, x, y, bx + 1, by), u = compare(p, q, x, y, bx, by - 1), d = compare(p, q, x, y, bx, by + 1);
                if (l > c && r > c) sx = .5f * (l - r) / fmax2((float)max(l, r) - c, 1);
                if (u > c && d > c) sy = .5f * (u - d) / fmax2((float)max(u, d) - c, 1);
            }
            f[i].x = (bx + sx) * k; f[i].y = (by + sy) * k;
        }
        if (skip > 1) for (int gy = 0; gy < gh; gy++) for (int gx = 0; gx < gw; gx++) {
            int from = gy / skip * skip * gw + gx / skip * skip, i = gy * gw + gx;
            f[i] = f[from]; s->sure[i] = s->sure[from];
        }
        /* A lone outlier takes the middle value of its neighbours. */
        for (int i = 0; i < gw * gh; i++) s->spare[i] = f[i];
        for (int gy = 0; gy < gh; gy++) for (int gx = 0; gx < gw; gx++) if (s->sure[gy * gw + gx]) {
            float vx[9], vy[9];
            int c = 0;
            for (int dy = -1; dy <= 1; dy++) for (int dx = -1; dx <= 1; dx++) {
                int nx = gx + dx, ny = gy + dy;
                if (nx < 0 || ny < 0 || nx >= gw || ny >= gh || !s->sure[ny * gw + nx]) continue;
                Move m = s->spare[ny * gw + nx];
                int j = c;
                while (j && vx[j - 1] > m.x) { vx[j] = vx[j - 1]; j--; }
                vx[j] = m.x; j = c++;
                while (j && vy[j - 1] > m.y) { vy[j] = vy[j - 1]; j--; }
                vy[j] = m.y;
            }
            f[gy * gw + gx].x = vx[c / 2]; f[gy * gw + gx].y = vy[c / 2];
        }
        spread(f, s->sure, gw, gh);
    }
}

/* to = first step, then where the older map leads from there. */
static void chain(const State *s, const Move *step, const Move *older, Move *to) {
    for (int gy = 0; gy < s->gh; gy++) for (int gx = 0; gx < s->gw; gx++) {
        int i = gy * s->gw + gx;
        Move a = step[i], m = between(older, s->gw, s->gh, gx * STEP + a.x, gy * STEP + a.y);
        s->spare[i].x = a.x + m.x; s->spare[i].y = a.y + m.y;
    }
    for (int i = 0; i < s->gw * s->gh; i++) to[i] = s->spare[i];
}

/* How badly the moved key frame disagrees with this frame right around the mark, times 16. */
static int misfit(const State *s, const u8 *rgb, const u8 *key, const Move *map) {
    float sum = 0, c[3];
    int seen = 0, w = s->w;
    for (int y = max(s->top - 6, 0); y < min(s->bottom + 6, s->h); y++) for (int x = max(s->left - 6, 0); x < min(s->right + 6, w); x++) if (s->rim[y * w + x]) {
        Move m = between(map, s->gw, s->gh, x, y);
        sample(key, w, s->h, x + m.x, y + m.y, c);
        for (int k = 0; k < 3; k++) sum += size1(c[k] - rgb[(y * w + x) * 3 + k]);
        seen += 3;
    }
    return seen ? (int)(sum * 16 / seen) : 0;
}

/* ------------------------------------------------------------- finishing */

/* The hole from one or two moved key frames, then shifted in colour to meet its surroundings without a seam. share: the second one's, of 256. */
static void compose(State *s, const u8 *rgb, const u8 *k0, const Move *m0, const u8 *k1, const Move *m1, int share, u8 *to, int across) {
    int w = s->w, h = s->h, x0 = max(s->left - 6, 0), x1 = min(s->right + 6, w), y0 = max(s->top - 6, 0), y1 = min(s->bottom + 6, h);
    float part = share / 256.f, c[3], d[3], *fix = s->pull[0];
    part = part * part * (3 - 2 * part);
    for (int i = 0; i < w * h * 4; i++) fix[i] = 0;
    for (int y = y0; y < y1; y++) for (int x = x0; x < x1; x++) {
        int at = y * w + x;
        if (!s->mask[at] && !s->rim[at]) continue;
        Move m = between(m0, s->gw, s->gh, x, y);
        sample(k0, w, h, x + m.x, y + m.y, c);
        if (k1) {
            m = between(m1, s->gw, s->gh, x, y);
            sample(k1, w, h, x + m.x, y + m.y, d);
            for (int k = 0; k < 3; k++) c[k] += (d[k] - c[k]) * part;
        }
        for (int k = 0; k < 3; k++) s->paint[at * 4 + k] = c[k];
        if (s->rim[at]) { for (int k = 0; k < 3; k++) fix[at * 4 + k] = fmin2(fmax2(rgb[at * 3 + k] - c[k], -28), 28); fix[at * 4 + 3] = 1; }
    }
    for (int n = 1; n < PULL; n++) for (int y = 0; y < s->ph[n]; y++) for (int x = 0; x < s->pw[n]; x++) {      /* average outwards */
        float *p = s->pull[n] + (y * s->pw[n] + x) * 4;
        for (int k = 0; k < 4; k++) p[k] = 0;
        for (int j = 0; j < 4; j++) {
            int ux = 2 * x + j % 2, uy = 2 * y + j / 2;
            if (ux < s->pw[n - 1] && uy < s->ph[n - 1]) for (int k = 0; k < 4; k++) p[k] += s->pull[n - 1][(uy * s->pw[n - 1] + ux) * 4 + k];
        }
        if (p[3] > 1) { for (int k = 0; k < 3; k++) p[k] /= p[3]; p[3] = 1; }
    }
    for (int n = PULL - 2; n >= 0; n--) for (int y = 0; y < s->ph[n]; y++) for (int x = 0; x < s->pw[n]; x++) { /* and back in */
        float *p = s->pull[n] + (y * s->pw[n] + x) * 4, *low = s->pull[n + 1];
        if (p[3] >= 1) continue;
        int lw = s->pw[n + 1], lh = s->ph[n + 1];
        float fx = fmax2(x * .5f - .25f, 0), fy = fmax2(y * .5f - .25f, 0);
        int ix = min((int)fx, lw - 1), iy = min((int)fy, lh - 1), jx = min(ix + 1, lw - 1), jy = min(iy + 1, lh - 1);
        float a = fx - ix, b = fy - iy;
        for (int k = 0; k < 3; k++) p[k] += (1 - p[3]) * ((low[(iy * lw + ix) * 4 + k] * (1 - a) + low[(iy * lw + jx) * 4 + k] * a) * (1 - b)
                                                        + (low[(jy * lw + ix) * 4 + k] * (1 - a) + low[(jy * lw + jx) * 4 + k] * a) * b);
        p[3] = 1;
    }
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        int at = y * w + x;
        u8 *o = to + (y * across + x) * 4;
        for (int k = 0; k < 3; k++) o[k] = s->mask[at] ? tone(s->paint[at * 4 + k] + fix[at * 4 + k]) : rgb[at * 3 + k];
        o[3] = s->mask[at] ? 255 : 0;
    }
}

static void clear(const State *s, Move *m) { for (int i = 0; i < s->gw * s->gh; i++) m[i].x = m[i].y = 0; }

/* Make a finished key frame of rgb. */
static int key_frame(State *s, const u8 *rgb, u8 *key) {
    for (int i = 0; i < s->w * s->h * 3; i++) key[i] = rgb[i];
    return dream(s, key);
}

/* n frames, each `apart` bytes after the last and with rows `across` pixels long, to RGBA (4/3 of those distances).
 * room: n * grid bytes and one packed picture per frame, see paint_room. Returns 0 if the network failed. */
API int paint_room(void *memory, int n) { State *s = memory; return n * (int)(s->gw * s->gh * 2 * sizeof(Move) + s->w * s->h * 3) + 64; }
API int paint_runs(void *memory) { return ((State *)memory)->runs; }

API int paint(void *memory, const u8 *in, u8 *out, int across, int apart, int n, u8 *room) {
    State *s = memory;
    int w = s->w, h = s->h, grid = s->gw * s->gh, start = 0;
    Move *ahead = (Move *)room, *back = ahead + (usize)n * grid;  /* ahead[i]: from frame i to the key before; back[i]: from frame i to frame i + 1 */
    u8 *pictures = (u8 *)(back + (usize)n * grid);
    #define PICTURE(I) (pictures + (usize)(I) * w * h * 3)
    #define SHOW(I) (out + (usize)(I) * apart / 3 * 4)
    #define SWAP(T, A, B) { T swap_ = A; A = B; B = swap_; }
    for (int i = 0; i < n; i++) for (int y = 0; y < h; y++) __builtin_memcpy(PICTURE(i) + y * w * 3, in + (usize)i * apart + (usize)y * across * 3, w * 3);
    while (start < n) {
        int end = start, bad = 0, off = 0;
        if (!s->ready) {                                     /* the first frame of a scene */
            if (!key_frame(s, PICTURE(start), s->key)) return 0;
            clear(s, s->map); clear(s, ahead + (usize)start * grid);
            shrink(s->old, PICTURE(start));
            compose(s, PICTURE(start), s->key, s->map, 0, 0, 0, SHOW(start), across);
            s->ready = 1; start++;
            continue;
        }
        for (; end < n; end++) {                             /* follow the picture until the chunk or the scene ends */
            shrink(s->now, PICTURE(end));
            clear(s, s->flow);
            track(s, s->now, s->old, s->flow, LEVELS - 1);
            long long change = 0; int seen = 0;
            for (int gy = 1; gy < s->gh - 2; gy++) for (int gx = 1; gx < s->gw - 2; gx++) {
                Move m = s->flow[gy * s->gw + gx];
                int d = compare(&s->now[0], &s->old[0], min(gx * STEP, w - 1), min(gy * STEP, h - 1), down(m.x + .5f), down(m.y + .5f));
                if (d >= 0) { change += d; seen++; }
            }
            if (seen && change / seen > 16 * 20) { bad = 1; break; }
            if (end > start) {                               /* the same step the other way round, for the key frame to come */
                Move *b = back + (usize)(end - 1) * grid;
                for (int i = 0; i < grid; i++) { b[i].x = -s->flow[i].x; b[i].y = -s->flow[i].y; }
                track(s, s->old, s->now, b, 0);
            }
            chain(s, s->flow, s->map, s->map);
            /* small steps add up to drift: line it up with the key frame itself */
            Small full = s->old[0];
            for (int i = 0; i < w * h; i++) full.grey[i] = (u8)((77 * s->key[i * 3] + 150 * s->key[i * 3 + 1] + 29 * s->key[i * 3 + 2]) >> 8);
            track(s, s->now, &full, s->map, 0);
            for (int i = 0; i < grid; i++) ahead[(usize)end * grid + i] = s->map[i];
            for (int j = 0; j < LEVELS; j++) SWAP(u8 *, s->now[j].grey, s->old[j].grey)
            off = misfit(s, PICTURE(end), s->key, s->map);
            if (off > 16 * WILD && end > start) { end++; break; }
        }
        int last = end - 1, fits = 1;
        if (last >= start && !bad) {
            fits = off < 16 * FITS;
            if (!fits) {
                if (!key_frame(s, PICTURE(last), s->next)) return 0;
                clear(s, s->map2);
                for (int i = last; i >= start; i--) {
                    if (i < last) chain(s, back + (usize)i * grid, s->map2, s->map2);
                    compose(s, PICTURE(i), s->key, ahead + (usize)i * grid, s->next, s->map2, 256 * (i - start + 1) / (last - start + 1), SHOW(i), across);
                }
                SWAP(u8 *, s->key, s->next)
                clear(s, s->map);
            }
        }
        if (fits) for (int i = start; i <= last; i++) compose(s, PICTURE(i), s->key, ahead + (usize)i * grid, 0, 0, 0, SHOW(i), across);
        if (bad) s->ready = 0;
        start = end;
    }
    return 1;
}
