/* Finds and fills watermarks in a stream of small RGB pictures cut from a video.
 *
 * find():  a watermark stays put while the picture behind it moves, so edges that are there in most frames belong to it.
 * fill():  rebuilds the marked pixels from similar texture close by (PatchMatch), coarse to fine. It starts each frame
 *          from the matches of the frame before, which is quicker and keeps the result from flickering.
 *
 * No libc and no float arguments, so one source builds for Windows and every Android processor (build.py). */
typedef unsigned char u8;
typedef unsigned int u32;
typedef __SIZE_TYPE__ usize;
#ifdef _WIN32
#define API __declspec(dllexport)
int DllMainCRTStartup(void *module, u32 why, void *extra) { (void)module; (void)why; (void)extra; return 1; }
#else
#define API __attribute__((visibility("default")))
#endif

void *memset(void *to, int value, usize n) { volatile u8 *p = to; while (n--) *p++ = (u8)value; return to; }
void *memcpy(void *to, const void *from, usize n) { u8 *d = to; const u8 *s = from; while (n--) { *d++ = *s++; __asm__ volatile("" ::: "memory"); } return to; }

enum { LEVELS = 6, R = 3, SIDE = 2 * R + 1, FAR = 0x7fffffff };
static int min(int a, int b) { return a < b ? a : b; }
static int max(int a, int b) { return a > b ? a : b; }
static int gap(int a, int b) { return a < b ? b - a : a - b; }

/* ------------------------------------------------------------------ find */

static int luma(const u8 *p) { return (77 * p[0] + 150 * p[1] + 29 * p[2]) >> 8; }

/* Median of n differences in -255..255. */
static int middle(const short *values, int n) {
    short count[511];
    for (int i = 0; i < 511; i++) count[i] = 0;
    for (int i = 0; i < n; i++) count[values[i] + 255]++;
    for (int i = 0, seen = 0; i < 511; i++) if ((seen += count[i]) * 2 > n) return i - 255;
    return 0;
}

static void grow(u8 *mask, u8 *spare, int w, int h, int by) {
    for (int turn = 0; turn < by; turn++) {
        for (int i = 0; i < w * h; i++) spare[i] = mask[i];
        for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) if (spare[y * w + x])
            for (int dy = -1; dy <= 1; dy++) for (int dx = -1; dx <= 1; dx++) {
                int nx = x + dx, ny = y + dy;
                if (nx >= 0 && ny >= 0 && nx < w && ny < h) mask[ny * w + nx] = 1;
            }
    }
}

/* frames: n pictures of w*h RGB. box: x, y, w, h of the marked area. mask gets 1 where the watermark is.
 * Returns 1 if its exact shape was found, 0 if the whole box is marked instead. spare: w*h*5 bytes. */
API int find(const u8 *frames, int n, int w, int h, const int *box, u8 *mask, u8 *spare) {
    int x0 = box[0], y0 = box[1], x1 = x0 + box[2], y1 = y0 + box[3], still = 0, around = 0, found = 0, area = box[2] * box[3];
    int loose = max(3, min(24, min(box[2], box[3]) / 5));      /* boxes drawn by finger often cut a mark off a little */
    short dx[64], dy[64];
    int *queue = (int *)spare;
    u8 *lively = spare + (usize)w * h * 4;     /* how much each pixel changes over time */
    long long life = 0;
    if (n > 64) n = 64;
    for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
        int inside = x >= x0 && x < x1 && y >= y0 && y < y1, at = y * w + x;
        int mean = 0, swing = 0;
        for (int f = 0; f < n; f++) mean += luma(frames + ((usize)f * w * h + at) * 3);
        for (int f = 0; f < n; f++) swing += gap(luma(frames + ((usize)f * w * h + at) * 3) * n, mean);
        lively[at] = (u8)(n ? min(swing / (n * n), 255) : 0);
        mask[at] = 0;
        if (!x || !y || x == w - 1 || y == h - 1) continue;
        for (int f = 0; f < n; f++) {
            const u8 *p = frames + ((usize)f * w * h + at) * 3;
            dx[f] = (short)((luma(p + 3) - luma(p - 3)) / 2);
            dy[f] = (short)((luma(p + 3 * w) - luma(p - 3 * w)) / 2);
        }
        int strong = gap(middle(dx, n), 0) + gap(middle(dy, n), 0) >= 7;
        if (inside) { mask[at] = (u8)strong; found += strong; }
        else {
            if (x >= x0 - loose && x < x1 + loose && y >= y0 - loose && y < y1 + loose) { if (strong) mask[at] = 9; }
            else { around++; still += strong; life += lively[at]; }
        }
    }
    /* A picture that hardly moves has lasting edges everywhere, and too few frames say nothing. */
    int exact = n >= 5 && around && still * 100 < around * 6 && found * 200 > area;
    if (exact) {
        /* Follow what sticks out of the box, but only from what is inside it. */
        int first = 0, last = 0;
        for (int y = y0; y < y1; y++) for (int x = x0; x < x1; x++) if (mask[y * w + x]) queue[last++] = y * w + x;
        while (first < last) {
            int at = queue[first++], x = at % w, y = at / w;
            for (int ny = max(y - 2, 0); ny <= min(y + 2, h - 1); ny++) for (int nx = max(x - 2, 0); nx <= min(x + 2, w - 1); nx++)
                if (mask[ny * w + nx] == 9) { mask[ny * w + nx] = 1; queue[last++] = ny * w + nx; }
        }
        for (int i = 0; i < w * h; i++) if (mask[i] == 9) mask[i] = 0;
        x0 = max(x0 - loose, 0); y0 = max(y0 - loose, 0); x1 = min(x1 + loose, w); y1 = min(y1 + loose, h);
        int by = max(2, min(4, min(box[2], box[3]) / 24));
        grow(mask, spare, w, h, by);
        /* What can't be reached from the edge of the box is the inside of a letter or logo, unless it changes
         * as much as the picture around the box: then the picture shows through there. */
        int real = (int)(life * 7 / (max(around, 1) * 10LL));
        int head = 0, tail = 0;
        for (int y = y0; y < y1; y++) for (int x = x0; x < x1; x++)
            if ((x == x0 || y == y0 || x == x1 - 1 || y == y1 - 1) && !mask[y * w + x]) { mask[y * w + x] = 2; queue[tail++] = y * w + x; }
        while (head < tail) {
            int at = queue[head++], x = at % w, y = at / w;
            if (x > x0 && !mask[at - 1]) { mask[at - 1] = 2; queue[tail++] = at - 1; }
            if (x < x1 - 1 && !mask[at + 1]) { mask[at + 1] = 2; queue[tail++] = at + 1; }
            if (y > y0 && !mask[at - w]) { mask[at - w] = 2; queue[tail++] = at - w; }
            if (y < y1 - 1 && !mask[at + w]) { mask[at + w] = 2; queue[tail++] = at + w; }
        }
        int covered = 0;
        for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
            int inside = x >= x0 && x < x1 && y >= y0 && y < y1, at = y * w + x;
            mask[at] = mask[at] == 1 || (inside && !mask[at] && (real < 4 || lively[at] < real));
            covered += mask[at];
        }
        if (covered * 100 >= area * 85)                            /* it fills the box, so miss none of it */
            for (int y = box[1]; y < box[1] + box[3]; y++) for (int x = box[0]; x < box[0] + box[2]; x++) mask[y * w + x] = 1;
    }
    if (!exact) { loose = max(2, min(10, loose / 2)); x0 -= loose; y0 -= loose; x1 += loose; y1 += loose; }
    if (!exact) for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) mask[y * w + x] = x >= x0 && x < x1 && y >= y0 && y < y1;
    return exact;
}

/* ------------------------------------------------------------------ fill */

typedef struct {
    int w, h, holes;
    int *hole;          /* the pixels to rebuild */
    int patches;
    int *patch;         /* centres of patches that touch the hole */
    int *match;         /* per pixel: centre of the most similar known patch */
    int *cost;
    u8 *mask, *usable;  /* usable: a patch around here is known entirely */
    u8 *near;           /* some usable patch exists */
    u8 *rgb;
} Level;

typedef struct { int w, h, levels, started; u32 seed; Level level[LEVELS]; u8 *before, *soft; } State;

static u32 roll(State *s) { s->seed ^= s->seed << 13; s->seed ^= s->seed >> 17; s->seed ^= s->seed << 5; return s->seed; }

static u8 *take(u8 **room, usize bytes) { u8 *at = *room; *room += (bytes + 15) & ~(usize)15; return at; }

/* Bytes fill() needs for a w*h picture. */
API int space(int w, int h) { return (int)sizeof(State) + 64 + w * h * 48 + LEVELS * 256; }

API int prepare(void *memory, int w, int h, const u8 *mask) {
    State *s = memory;
    u8 *room = (u8 *)memory + ((sizeof(State) + 15) & ~(usize)15);
    s->w = w; s->h = h; s->started = 0; s->seed = 2463534242u; s->levels = 0;
    s->before = take(&room, w * h * 3);
    s->soft = take(&room, w * h);
    for (int i = 0; i < w * h; i++) {   /* a soft rim hides the join */
        int x = i % w, y = i / w, sum = 0;
        for (int dy = -1; dy <= 1; dy++) for (int dx = -1; dx <= 1; dx++) sum += mask[min(max(y + dy, 0), h - 1) * w + min(max(x + dx, 0), w - 1)];
        s->soft[i] = mask[i] ? 255 : (u8)(sum * 28);
    }
    for (int n = 0; n < LEVELS; n++) {
        Level *l = &s->level[n];
        l->w = w; l->h = h;
        l->mask = take(&room, w * h); l->usable = take(&room, w * h); l->rgb = take(&room, w * h * 3);
        l->hole = (int *)take(&room, w * h * 4); l->patch = (int *)take(&room, w * h * 4);
        l->match = (int *)take(&room, w * h * 4); l->cost = (int *)take(&room, w * h * 4);
        l->holes = l->patches = 0;
        int deep = 0, usable = 0;
        for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
            int at = y * w + x;
            if (!n) l->mask[at] = mask[at];
            else {
                Level *up = &s->level[n - 1];
                l->mask[at] = 0;
                for (int j = 0; j < 4; j++) l->mask[at] |= up->mask[min(2 * y + j / 2, up->h - 1) * up->w + min(2 * x + j % 2, up->w - 1)];
            }
        }
        for (int y = 0; y < h; y++) for (int x = 0; x < w; x++) {
            int at = y * w + x, touched = 0, all = 1;
            for (int dy = -R; dy <= R; dy++) for (int dx = -R; dx <= R; dx++) {
                int nx = x + dx, ny = y + dy;
                if (nx < 0 || ny < 0 || nx >= w || ny >= h) { all = all && 0; continue; }
                if (l->mask[ny * w + nx]) touched++;
            }
            l->usable[at] = x >= R && y >= R && x < w - R && y < h - R && !touched;
            usable += l->usable[at];
            if (touched == SIDE * SIDE) deep = 1;
            if (l->mask[at]) l->hole[l->holes++] = at;
            if (touched) l->patch[l->patches++] = at;
            l->match[at] = -1;
        }
        if (!usable) break;
        s->levels = n + 1;
        if (!deep || min(w, h) < 8 * R) break;
        w = (w + 1) / 2; h = (h + 1) / 2;
    }
    return s->levels;
}

/* Sum of squared differences between two patches; gives up once it passes the limit. */
static int distance(const Level *l, int at, int from, int limit) {
    int x = at % l->w, y = at / l->w, w = l->w, sum = 0, used = 0;
    if (x >= R && y >= R && x < w - R && y < l->h - R) {   /* the usual case, written so compilers use vector code */
        const u8 *a = l->rgb + (at - R * w - R) * 3, *b = l->rgb + (from - R * w - R) * 3;
        for (int row = 0; row < SIDE; row++, a += w * 3, b += w * 3) {
            for (int i = 0; i < SIDE * 3; i++) { int d = a[i] - b[i]; sum += d * d; }
            if (sum >= limit) return FAR;
        }
        return sum;
    }
    int left = max(-R, -x), right = min(R, w - 1 - x);
    for (int dy = -R; dy <= R; dy++) {
        if (y + dy < 0 || y + dy >= l->h) continue;
        const u8 *a = l->rgb + ((y + dy) * w + x + left) * 3, *b = l->rgb + (from + dy * w + left) * 3;
        for (int i = 0; i < (right - left + 1) * 3; i++) { int d = a[i] - b[i]; sum += d * d; }
        used += right - left + 1;
    }
    return (int)((long long)sum * SIDE * SIDE / used);
}

static void attempt(const Level *l, int at, int from) {
    if (from < 0 || from >= l->w * l->h || !l->usable[from]) return;
    int d = distance(l, at, from, l->cost[at]);
    if (d < l->cost[at]) { l->cost[at] = d; l->match[at] = from; }
}

static void search(State *s, Level *l, int turn) {
    int w = l->w, h = l->h;
    for (int i = 0; i < l->patches; i++) {
        int at = l->patch[turn & 1 ? l->patches - 1 - i : i], x = at % w, y = at / w, step = turn & 1 ? 1 : -1;
        int beside = x + step >= 0 && x + step < w ? l->match[at + step] : -1, above = y + step >= 0 && y + step < h ? l->match[at + step * w] : -1;
        if (beside >= 0) attempt(l, at, beside - step);
        if (above >= 0) attempt(l, at, above - step * w);
        for (int reach = max(w, h); reach >= 1; reach /= 2) {
            int from = l->match[at] >= 0 ? l->match[at] : at;
            int nx = from % w + (int)(roll(s) % (2 * reach + 1)) - reach, ny = from / w + (int)(roll(s) % (2 * reach + 1)) - reach;
            if (nx >= R && ny >= R && nx < w - R && ny < h - R) attempt(l, at, ny * w + nx);
        }
    }
}

/* Each hole pixel becomes the average of what the patches over it suggest, good matches counting most. */
static void vote(Level *l, int sharp) {
    int w = l->w, h = l->h;
    for (int i = 0; i < l->holes; i++) {
        int at = l->hole[i], x = at % w, y = at / w, best = FAR;
        long long sum[3] = {0, 0, 0}, total = 0;
        int reach = sharp ? 1 : R;
        for (int dy = -reach; dy <= reach; dy++) for (int dx = -reach; dx <= reach; dx++)
            if (x + dx >= 0 && y + dy >= 0 && x + dx < w && y + dy < h) best = min(best, l->cost[at + dy * w + dx]);
        for (int dy = -reach; dy <= reach; dy++) for (int dx = -reach; dx <= reach; dx++) {
            int nx = x + dx, ny = y + dy, p = ny * w + nx;
            if (nx < 0 || ny < 0 || nx >= w || ny >= h || l->match[p] < 0) continue;
            int from = l->match[p] - dy * w - dx;
            long long ratio = ((long long)best + 400) * 256 / ((long long)l->cost[p] + 400), weight = ratio * ratio * ratio >> 12;
            const u8 *c = l->rgb + from * 3;
            for (int k = 0; k < 3; k++) sum[k] += weight * c[k];
            total += weight;
        }
        if (total) for (int k = 0; k < 3; k++) l->rgb[at * 3 + k] = (u8)((sum[k] + total / 2) / total);
    }
}

/* A smooth first guess: every hole pixel settles at the average of its neighbours. */
static void smooth(Level *l) {
    int w = l->w, h = l->h, sum[3] = {0, 0, 0}, known = 0;
    for (int i = 0; i < w * h; i++) if (!l->mask[i]) { known++; for (int k = 0; k < 3; k++) sum[k] += l->rgb[i * 3 + k]; }
    for (int i = 0; i < l->holes; i++) for (int k = 0; k < 3; k++) l->rgb[l->hole[i] * 3 + k] = (u8)(sum[k] / max(known, 1));
    for (int turn = 0; turn < 60; turn++) for (int j = 0; j < l->holes; j++) {
        int at = l->hole[turn & 1 ? l->holes - 1 - j : j], x = at % w, y = at / w;
        for (int k = 0; k < 3; k++) {
            int total = 0, n = 0;
            if (x) total += l->rgb[at * 3 - 3 + k], n++;
            if (y) total += l->rgb[(at - w) * 3 + k], n++;
            if (x < w - 1) total += l->rgb[at * 3 + 3 + k], n++;
            if (y < h - 1) total += l->rgb[(at + w) * 3 + k], n++;
            l->rgb[at * 3 + k] = (u8)((total + n / 2) / n);
        }
    }
}

/* in: RGB, out: RGBA with the rebuilt pixels opaque and the rest see-through. Rows are `across` pixels apart. */
API void fill(void *memory, const u8 *in, u8 *out, int across) {
    State *s = memory;
    int size = s->w * s->h;
    for (int y = 0; y < s->h; y++) for (int i = 0; i < s->w * 3; i++) s->level[0].rgb[y * s->w * 3 + i] = in[y * across * 3 + i];
    Level *top = &s->level[0];
    long long moved = 0; int seen = 0;
    if (s->started) for (int i = 0; i < top->patches; i++) {
        int at = top->patch[i];
        if (!top->mask[at]) { for (int k = 0; k < 3; k++) moved += gap(top->rgb[at * 3 + k], s->before[at * 3 + k]); seen += 3; }
    }
    int change = seen ? (int)(moved * 50 / seen) : 0;
    if (change > 1600) {       /* a new scene: nothing from the last one fits */
        s->started = 0;
        for (int n = 0; n < s->levels; n++) for (int i = 0; i < s->level[n].patches; i++) s->level[n].match[s->level[n].patch[i]] = -1;
    }
    for (int n = 1; n < s->levels; n++) {      /* shrink, using only real pixels where there are any */
        Level *l = &s->level[n], *up = &s->level[n - 1];
        for (int y = 0; y < l->h; y++) for (int x = 0; x < l->w; x++) for (int k = 0; k < 3; k++) {
            int sum = 0;
            for (int j = 0; j < 4; j++) sum += up->rgb[(min(2 * y + j / 2, up->h - 1) * up->w + min(2 * x + j % 2, up->w - 1)) * 3 + k];
            l->rgb[(y * l->w + x) * 3 + k] = (u8)((sum + 2) / 4);
        }
    }
    if (s->levels) smooth(&s->level[s->levels - 1]);
    for (int n = s->levels - 1; n >= 0; n--) {
        Level *l = &s->level[n], *low = n + 1 < s->levels ? &s->level[n + 1] : 0;
        if (low) for (int i = 0; i < l->holes; i++) {
            int at = l->hole[i], x = at % l->w, y = at / l->w, from = min(y / 2, low->h - 1) * low->w + min(x / 2, low->w - 1);
            for (int k = 0; k < 3; k++) l->rgb[at * 3 + k] = low->rgb[from * 3 + k];
        }
        for (int turn = 0; turn < (n ? s->started ? 2 : 5 : s->started ? 1 : 3); turn++) {
            for (int i = 0; i < l->patches; i++) {     /* the guess changed, so measure the matches again */
                int at = l->patch[i], old = l->match[at];
                l->cost[at] = FAR; l->match[at] = -1;
                attempt(l, at, old);
                if (low && !turn) {
                    int x = at % l->w, y = at / l->w, found = low->match[min(y / 2, low->h - 1) * low->w + min(x / 2, low->w - 1)];
                    if (found >= 0) attempt(l, at, (found / low->w * 2 + y % 2) * l->w + found % low->w * 2 + x % 2);
                }
            }
            search(s, l, turn);
            vote(l, !n && (turn || s->started));
        }
    }
    /* Where the surroundings stand still, the filling should too. */
    int keep = s->started && seen ? max(0, 200 - change) : 0;    /* of 256 */
    for (int i = 0; i < size; i++) {
        u8 *to = out + (i / s->w * across + i % s->w) * 4;
        for (int k = 0; k < 3; k++) {
            int c = top->rgb[i * 3 + k];
            if (top->mask[i]) c = (c * (256 - keep) + s->before[i * 3 + k] * keep + 128) >> 8;
            to[k] = s->before[i * 3 + k] = (u8)c;
        }
        to[3] = s->soft[i];
    }
    s->started = 1;
}
