#!/usr/bin/env python3
"""news-image-20261127 v3: one-page newspaper of Friday 27 Nov 2026.

Stdlib only. Draws a 1024x1024 newspaper image with a pure-Python
TrueType parser, scanline glyph rasterizer, flat geometric scenes and
a dotted world map, then writes a deterministic PNG to $MAKEFUN_OUTPUT_DIR.
No network, no randomness, no clock.
"""
import os
import struct
import sys
import zlib

W = 1024
H = 1024

PAPER = (247, 243, 232)
INK = (18, 18, 18)
RED = (139, 26, 26)
NAVY = (15, 42, 68)
GOLD = (201, 162, 39)
GREY = (110, 108, 100)
LIGHT = (235, 231, 220)
CREAM2 = (238, 233, 218)

REGION = {
    "EUROPE": (31, 78, 121),
    "ASIA": (176, 58, 46),
    "AMERICAS": (106, 61, 154),
    "MIDDLE EAST": (17, 122, 101),
    "AFRICA": (30, 132, 73),
    "WORLD": (93, 109, 126),
    "OCEANIA": (154, 125, 10),
}

BASE = os.path.dirname(os.path.abspath(__file__))


# ---------------------------------------------------------------- TTF font
def _u16(b, o):
    return struct.unpack_from(">H", b, o)[0]


def _i16(b, o):
    return struct.unpack_from(">h", b, o)[0]


def _u32(b, o):
    return struct.unpack_from(">I", b, o)[0]


class Font:
    def __init__(self, path):
        data = open(path, "rb").read()
        self.data = data
        n = _u16(data, 4)
        tables = {}
        for i in range(n):
            off = 12 + 16 * i
            tag = data[off:off + 4].decode("latin-1")
            tables[tag] = (_u32(data, off + 8), _u32(data, off + 12))
        self.tables = tables
        head = tables["head"][0]
        self.upem = _u16(data, head + 18)
        self.loc_fmt = _i16(data, head + 50)
        self.num_glyphs = _u16(data, tables["maxp"][0] + 4)
        hhea = tables["hhea"][0]
        self.num_hmtx = _u16(data, hhea + 34)
        self.cmap = self._parse_cmap()
        self._glyph_cache = {}

    def _parse_cmap(self):
        data = self.data
        off = self.tables["cmap"][0]
        n = _u16(data, off + 2)
        fmt12 = None
        fmt4 = None
        for i in range(n):
            sub = off + 4 + 8 * i
            plat = _u16(data, sub)
            enc = _u16(data, sub + 2)
            soff = off + _u32(data, sub + 4)
            fmt = _u16(data, soff)
            if fmt == 12 and plat in (0, 3):
                fmt12 = soff
            elif fmt == 4 and plat in (0, 3) and fmt4 is None:
                fmt4 = soff
        cmap = {}
        if fmt12 is not None:
            ngroups = _u32(data, fmt12 + 12)
            for i in range(ngroups):
                go = fmt12 + 16 + 12 * i
                start = _u32(data, go)
                end = _u32(data, go + 4)
                gid = _u32(data, go + 8)
                for cp in range(start, end + 1):
                    cmap[cp] = gid + (cp - start)
        elif fmt4 is not None:
            seg = _u16(data, fmt4 + 6) // 2
            end_off = fmt4 + 14
            start_off = end_off + 2 * seg + 2
            delta_off = start_off + 2 * seg
            range_off = delta_off + 2 * seg
            for i in range(seg):
                end = _u16(data, end_off + 2 * i)
                start = _u16(data, start_off + 2 * i)
                delta = _i16(data, delta_off + 2 * i)
                ro = _u16(data, range_off + 2 * i)
                for cp in range(start, end + 1):
                    if cp == 0xFFFF:
                        continue
                    if ro == 0:
                        gid = (cp + delta) & 0xFFFF
                    else:
                        goff = range_off + 2 * i + ro + 2 * (cp - start)
                        gid = _u16(data, goff)
                        if gid:
                            gid = (gid + delta) & 0xFFFF
                    cmap[cp] = gid
        return cmap

    def glyph_id(self, ch):
        return self.cmap.get(ord(ch), 0)

    def advance(self, gid):
        hmtx = self.tables["hmtx"][0]
        if gid < self.num_hmtx:
            return _u16(self.data, hmtx + 4 * gid)
        return _u16(self.data, hmtx + 4 * (self.num_hmtx - 1))

    def _loc(self, gid):
        data = self.data
        off = self.tables["loca"][0]
        if self.loc_fmt == 1:
            a = _u32(data, off + 4 * gid)
            b = _u32(data, off + 4 * (gid + 1))
        else:
            a = 2 * _u16(data, off + 2 * gid)
            b = 2 * _u16(data, off + 2 * (gid + 1))
        return a, b

    def outline(self, gid):
        """Return list of contours; each contour is a list of
        (x, y, on_curve) points in font units, y up."""
        data = self.data
        a, b = self._loc(gid)
        if b <= a:
            return []
        goff = self.tables["glyf"][0] + a
        ncont = _i16(data, goff)
        if ncont < 0:
            return self._composite(goff)
        if ncont == 0:
            return []
        ends = [_u16(data, goff + 10 + 2 * i) for i in range(ncont)]
        npts = ends[-1] + 1
        ioff = goff + 10 + 2 * ncont
        instr_len = _u16(data, ioff)
        p = ioff + 2 + instr_len
        flags = []
        while len(flags) < npts:
            f = data[p]
            p += 1
            flags.append(f)
            if f & 0x08:
                rep = data[p]
                p += 1
                flags.extend([f] * rep)
        xs = []
        x = 0
        for f in flags:
            if f & 0x02:
                d = data[p]
                p += 1
                x += d if (f & 0x10) else -d
            elif not (f & 0x10):
                x += _i16(data, p)
                p += 2
            xs.append(x)
        ys = []
        y = 0
        for f in flags:
            if f & 0x04:
                d = data[p]
                p += 1
                y += d if (f & 0x20) else -d
            elif not (f & 0x20):
                y += _i16(data, p)
                p += 2
            ys.append(y)
        contours = []
        start = 0
        for end in ends:
            pts = [(xs[i], ys[i], bool(flags[i] & 0x01))
                   for i in range(start, end + 1)]
            contours.append(pts)
            start = end + 1
        return contours

    def _composite(self, goff):
        data = self.data
        p = goff + 10
        out = []
        while True:
            flags = _u16(data, p)
            comp = _u16(data, p + 2)
            p += 4
            if flags & 0x01:
                ax = _i16(data, p)
                ay = _i16(data, p + 2)
                p += 4
            else:
                ax = data[p]
                ay = data[p + 1]
                p += 2
                if not (flags & 0x02):
                    ax = 0
                    ay = 0
            sx = sy = 1.0
            s01 = s10 = 0.0
            if flags & 0x08:
                sx = sy = _i16(data, p) / 16384.0
                p += 2
            elif flags & 0x40:
                sx = _i16(data, p) / 16384.0
                sy = _i16(data, p + 2) / 16384.0
                p += 4
            elif flags & 0x80:
                sx = _i16(data, p) / 16384.0
                s01 = _i16(data, p + 2) / 16384.0
                s10 = _i16(data, p + 4) / 16384.0
                sy = _i16(data, p + 6) / 16384.0
                p += 8
            sub = self.outline(comp)
            for contour in sub:
                pts = []
                for (px, py, on) in contour:
                    nx = px * sx + py * s10 + ax
                    ny = px * s01 + py * sy + ay
                    pts.append((nx, ny, on))
                out.append(pts)
            if not (flags & 0x20):
                break
        return out


def _flatten(contour):
    """Quadratic outlines -> polyline of (x, y) float points."""
    pts = contour
    if not pts:
        return []
    # expand off-curve runs into implied on-curve midpoints
    exp = []
    n = len(pts)
    for i in range(n):
        x, y, on = pts[i]
        if on:
            exp.append((float(x), float(y)))
        else:
            px, py, pon = pts[i - 1]
            nx, ny, non = pts[(i + 1) % n]
            if pon and non:
                exp.append((float(x), float(y)))
            elif not pon and not non:
                exp.append(((px + x) / 2.0, (py + y) / 2.0))
                exp.append((float(x), float(y)))
            else:
                exp.append((float(x), float(y)))
    # walk segments; quadratic when a control point sits between two
    # expanded points: detect via original flags is complex, so treat
    # every expanded point as a vertex except midpoints already handled.
    # Rebuild properly: use original contour with curve subdivision.
    out = []
    n = len(pts)
    # start point: first on-curve, else midpoint of last/first
    def start_pt():
        for i in range(n):
            if pts[i][2]:
                return i
        return -1
    si = start_pt()
    if si < 0:
        # all off-curve: implied points are midpoints
        mids = []
        for i in range(n):
            x0, y0, _ = pts[i]
            x1, y1, _ = pts[(i + 1) % n]
            mids.append(((x0 + x1) / 2.0, (y0 + y1) / 2.0))
        return mids
    # ordered walk from si
    order = [pts[(si + i) % n] for i in range(n)]
    cur = (float(order[0][0]), float(order[0][1]))
    out.append(cur)
    i = 1
    while i < len(order):
        x, y, on = order[i]
        if on:
            out.append((float(x), float(y)))
            cur = (float(x), float(y))
            i += 1
        else:
            cx, cy = float(x), float(y)
            j = i + 1
            if j < len(order) and order[j][2]:
                ex, ey = float(order[j][0]), float(order[j][1])
                j += 1
            else:
                nx, ny, _ = order[j % len(order)]
                ex, ey = (cx + nx) / 2.0, (cy + ny) / 2.0
            # subdivide quadratic
            steps = 8
            for s in range(1, steps + 1):
                t = s / steps
                mt = 1 - t
                qx = mt * mt * cur[0] + 2 * mt * t * cx + t * t * ex
                qy = mt * mt * cur[1] + 2 * mt * t * cy + t * t * ey
                out.append((qx, qy))
            cur = (ex, ey)
            i = j
    return out


class Glyph:
    __slots__ = ("w", "h", "xoff", "yoff", "adv", "rows")

    def __init__(self, w, h, xoff, yoff, adv, rows):
        self.w = w
        self.h = h
        self.xoff = xoff
        self.yoff = yoff
        self.adv = adv
        self.rows = rows


def rasterize(font, gid, size):
    """Render one glyph to a bitmap. rows are bytes of 0/255 alpha."""
    key = (id(font), gid, size)
    if key in font._glyph_cache:
        return font._glyph_cache[key]
    scale = size / font.upem
    contours = font.outline(gid)
    adv = int(round(font.advance(gid) * scale))
    if not contours:
        g = Glyph(0, 0, 0, 0, adv, [])
        font._glyph_cache[key] = g
        return g
    polys = []
    xmin = ymin = 1e18
    xmax = ymax = -1e18
    for c in contours:
        poly = [(x * scale, y * scale) for (x, y) in _flatten(c)]
        if len(poly) < 2:
            continue
        polys.append(poly)
        for (x, y) in poly:
            xmin = min(xmin, x)
            xmax = max(xmax, x)
            ymin = min(ymin, y)
            ymax = max(ymax, y)
    if not polys:
        g = Glyph(0, 0, 0, 0, adv, [])
        font._glyph_cache[key] = g
        return g
    ix0 = int(xmin // 1)
    ix1 = int(xmax // 1) + 1
    iy0 = int(ymin // 1)
    iy1 = int(ymax // 1) + 1
    w = max(1, ix1 - ix0)
    h = max(1, iy1 - iy0)
    rows = [bytearray(w) for _ in range(h)]
    # scanline fill, even-odd, row centre at iy1-1-y + 0.5
    for ry in range(h):
        cy = iy1 - 1 - ry + 0.5
        xs = []
        for poly in polys:
            n = len(poly)
            for i in range(n):
                x0, y0 = poly[i]
                x1, y1 = poly[(i + 1) % n]
                if (y0 <= cy < y1) or (y1 <= cy < y0):
                    t = (cy - y0) / (y1 - y0)
                    xs.append(x0 + t * (x1 - x0))
        xs.sort()
        for k in range(0, len(xs) - 1, 2):
            a = int(xs[k] - ix0)
            b = int(xs[k + 1] - ix0)
            if b < 0 or a >= w:
                continue
            a = max(0, a)
            b = min(w, b)
            for xx in range(a, b):
                rows[ry][xx] = 255
    g = Glyph(w, h, ix0, iy1, adv, rows)
    font._glyph_cache[key] = g
    return g


# ------------------------------------------------------------ framebuffer
class FB:
    def __init__(self, w, h, bg):
        self.w = w
        self.h = h
        self.clip = None
        self.px = bytearray(w * h * 3)
        r, g, b = bg
        for i in range(0, len(self.px), 3):
            self.px[i] = r
            self.px[i + 1] = g
            self.px[i + 2] = b

    def set(self, x, y, c):
        if self.clip is not None:
            cx0, cy0, cx1, cy1 = self.clip
            if not (cx0 <= x < cx1 and cy0 <= y < cy1):
                return
        if 0 <= x < self.w and 0 <= y < self.h:
            i = (y * self.w + x) * 3
            self.px[i] = c[0]
            self.px[i + 1] = c[1]
            self.px[i + 2] = c[2]

    def rect(self, x, y, w, h, c):
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.w, x + w)
        y1 = min(self.h, y + h)
        if self.clip is not None:
            cx0, cy0, cx1, cy1 = self.clip
            x0 = max(x0, cx0)
            y0 = max(y0, cy0)
            x1 = min(x1, cx1)
            y1 = min(y1, cy1)
        if x1 <= x0 or y1 <= y0:
            return
        r, g, b = c
        for yy in range(y0, y1):
            base = (yy * self.w + x0) * 3
            for xx in range(x0, x1):
                i = base + (xx - x0) * 3
                self.px[i] = r
                self.px[i + 1] = g
                self.px[i + 2] = b

    def hline(self, x, y, w, c):
        self.rect(x, y, w, 1, c)

    def vline(self, x, y, h, c):
        self.rect(x, y, 1, h, c)

    def line(self, x0, y0, x1, y1, c, th=1):
        dx = abs(x1 - x0)
        dy = -abs(y1 - y0)
        sx = 1 if x0 < x1 else -1
        sy = 1 if y0 < y1 else -1
        err = dx + dy
        while True:
            for a in range(th):
                for b_ in range(th):
                    self.set(x0 + a, y0 + b_, c)
            if x0 == x1 and y0 == y1:
                break
            e2 = 2 * err
            if e2 >= dy:
                err += dy
                x0 += sx
            if e2 <= dx:
                err += dx
                y0 += sy

    def circle(self, cx, cy, r, c):
        for yy in range(cy - r, cy + r + 1):
            dy = yy - cy
            dx = int((r * r - dy * dy) ** 0.5) if r * r - dy * dy >= 0 else 0
            self.rect(cx - dx, yy, 2 * dx + 1, 1, c)

    def ring(self, cx, cy, r, c, th=2):
        for yy in range(cy - r, cy + r + 1):
            for xx in range(cx - r, cx + r + 1):
                d = ((xx - cx) ** 2 + (yy - cy) ** 2) ** 0.5
                if r - th < d <= r:
                    self.set(xx, yy, c)

    def poly(self, pts, c):
        """Fill polygon (list of (x, y)) with even-odd scanlines."""
        if len(pts) < 3:
            return
        ys = [p[1] for p in pts]
        y0 = max(0, int(min(ys)))
        y1 = min(self.h - 1, int(max(ys)) + 1)
        n = len(pts)
        for yy in range(y0, y1 + 1):
            cy = yy + 0.5
            xs = []
            for i in range(n):
                x0, y0p = pts[i]
                x1, y1p = pts[(i + 1) % n]
                if (y0p <= cy < y1p) or (y1p <= cy < y0p):
                    t = (cy - y0p) / (y1p - y0p)
                    xs.append(x0 + t * (x1 - x0))
            xs.sort()
            for k in range(0, len(xs) - 1, 2):
                a = int(xs[k])
                b = int(xs[k + 1])
                if b >= a:
                    self.rect(a, yy, b - a + 1, 1, c)

    def tri(self, x0, y0, x1, y1, x2, y2, c):
        self.poly([(x0, y0), (x1, y1), (x2, y2)], c)


# ------------------------------------------------------------------- text
FONTS = {}


def load_fonts():
    FONTS["serif"] = Font(os.path.join(BASE, "fonts", "DejaVuSerif.ttf"))
    FONTS["serifb"] = Font(os.path.join(BASE, "fonts", "DejaVuSerif-Bold.ttf"))
    FONTS["sans"] = Font(os.path.join(BASE, "fonts", "DejaVuSans.ttf"))
    FONTS["sansb"] = Font(os.path.join(BASE, "fonts", "DejaVuSans-Bold.ttf"))


def text_w(font, size, s):
    w = 0
    for ch in s:
        w += rasterize(font, font.glyph_id(ch), size).adv
    return w


def draw_text(fb, x, y_top, s, font, size, color, shear=0.0):
    """Draw text with top-left at (x, y_top). Returns width used."""
    cx = x
    baseline = y_top + size  # approx: glyph tops sit ~size above baseline
    for ch in s:
        gid = font.glyph_id(ch)
        g = rasterize(font, gid, size)
        if g.w and g.rows:
            top = baseline - g.yoff
            for ry in range(g.h):
                row = g.rows[ry]
                yy = top + ry
                if yy < 0 or yy >= fb.h:
                    continue
                sh = int(shear * (baseline - yy))
                for xx in range(g.w):
                    if row[xx]:
                        fb.set(cx + g.xoff + xx + sh, yy, color)
        cx += g.adv
    return cx - x


def draw_text_c(fb, cx, y_top, s, font, size, color, shear=0.0):
    w = text_w(font, size, s)
    draw_text(fb, cx - w // 2, y_top, s, font, size, color, shear)


def wrap_text(s, font, size, max_w):
    words = s.split(" ")
    lines = []
    cur = ""
    for wd in words:
        trial = wd if not cur else cur + " " + wd
        if text_w(font, size, trial) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = wd
    if cur:
        lines.append(cur)
    return lines


def wrap_ellipsis(s, font, size, max_w, max_lines):
    lines = wrap_text(s, font, size, max_w)
    if len(lines) <= max_lines:
        return lines
    out = lines[:max_lines]
    while out and text_w(font, size, out[-1] + "…") > max_w:
        out[-1] = out[-1][:-1]
    out[-1] = out[-1] + "…"
    return out


def trunc1(s, font, size, max_w):
    if text_w(font, size, s) <= max_w:
        return s
    while s and text_w(font, size, s + "…") > max_w:
        s = s[:-1]
    return s + "…"


# ------------------------------------------------------------------ scenes
def _sky(fb, x, y, w, h, top, bot):
    # simple two-band sky
    fb.rect(x, y, w, h // 2 + 1, top)
    fb.rect(x, y + h // 2, w, h - h // 2, bot)


def scene_kuwait(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (232, 130, 60), (240, 170, 90))
    fb.rect(x, y + h - 26, w, 26, (90, 60, 40))
    fb.rect(x + 12, y + h - 62, 70, 36, (70, 48, 34))
    fb.rect(x + 100, y + h - 52, 55, 26, (70, 48, 34))
    fb.rect(x + 170, y + h - 70, 48, 44, (70, 48, 34))
    fb.line(x + 140, y + h - 52, x + 150, y + 26, (40, 30, 24), 3)
    fb.circle(x + 150, y + 22, 13, (250, 240, 220))
    fb.line(x + 150, y + 22, x + 150, y + 34, (40, 30, 24), 2)
    # drone silhouette
    fb.rect(x + 60, y + 18, 26, 5, (30, 24, 20))
    fb.rect(x + 52, y + 14, 10, 3, (30, 24, 20))
    fb.rect(x + 84, y + 14, 10, 3, (30, 24, 20))
    # explosion
    fb.circle(x + 205, y + h - 78, 16, (255, 190, 60))
    fb.circle(x + 205, y + h - 78, 9, (255, 120, 30))
    fb.tri(x + 195, y + h - 92, x + 205, y + h - 108, x + 215, y + h - 92,
           (255, 200, 80))


def scene_gaza(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (210, 140, 90), (235, 180, 120))
    fb.rect(x, y + h - 20, w, 20, (80, 60, 48))
    for bx, bh in [(8, 55), (48, 72), (95, 60), (140, 80), (185, 58)]:
        fb.rect(x + bx, y + h - 20 - bh, 38, bh, (60, 48, 42))
    fb.rect(x + 60, y + h - 92, 6, 20, (60, 48, 42))
    fb.rect(x + 152, y + h - 100, 6, 20, (60, 48, 42))
    # smoke columns
    for sx, sw in [(58, 14), (150, 14)]:
        fb.circle(x + sx, y + 18, sw, (150, 148, 142))
        fb.circle(x + sx + 4, y + 34, sw - 2, (165, 162, 155))
        fb.circle(x + sx - 2, y + 50, sw - 4, (150, 148, 142))


def scene_storm(fb, x, y, w, h):
    fb.rect(x, y, w, h, (52, 62, 78))
    fb.circle(x + 55, y + 22, 26, (38, 46, 60))
    fb.circle(x + 110, y + 16, 30, (38, 46, 60))
    fb.circle(x + 175, y + 24, 26, (38, 46, 60))
    fb.circle(x + 85, y + 30, 24, (44, 52, 66))
    # lightning
    fb.poly([(x + 120, y + 34), (x + 132, y + 34), (x + 122, y + 62),
             (x + 134, y + 62), (x + 112, y + 96), (x + 120, y + 62),
             (x + 110, y + 62)], (255, 220, 60))
    # slanted rain
    for rx in range(8, w, 22):
        fb.line(x + rx, y + 44, x + rx - 8, y + 70, (170, 190, 220), 2)
    # small house
    fb.rect(x + 18, y + h - 34, 40, 24, (200, 170, 120))
    fb.tri(x + 14, y + h - 34, x + 38, y + h - 52, x + 62, y + h - 34,
           (150, 60, 50))
    fb.rect(x + 32, y + h - 20, 12, 20, (90, 60, 40))


def scene_jizan(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (200, 170, 120), (225, 200, 150))
    if h < 60:
        fb.rect(x, y + h - 8, w, 8, (90, 80, 70))
        for tx in (20, 80, 145):
            fb.rect(x + tx, y + h - 22, 26, 14, (120, 110, 100))
        fb.tri(x + 100, y + h - 22, x + 112, y + 2, x + 124, y + h - 22,
               (255, 140, 40))
        fb.circle(x + 175, y + 8, 6, (160, 158, 150))
        return
    fb.rect(x, y + h - 18, w, 18, (90, 80, 70))
    for tx in (20, 80, 145):
        fb.rect(x + tx, y + h - 78, 26, 60, (120, 110, 100))
        fb.rect(x + tx + 6, y + h - 92, 14, 14, (100, 92, 84))
        fb.rect(x + tx + 9, y + h - 104, 8, 12, (90, 82, 74))
    fb.tri(x + 100, y + h - 78, x + 118, y + h - 116, x + 136, y + h - 78,
           (255, 140, 40))
    fb.tri(x + 108, y + h - 78, x + 118, y + h - 100, x + 128, y + h - 78,
           (255, 200, 60))
    fb.circle(x + 168, y + 22, 12, (160, 158, 150))
    fb.circle(x + 176, y + 38, 15, (175, 172, 164))
    fb.circle(x + 160, y + 52, 10, (160, 158, 150))


def scene_migration(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (150, 185, 210), (190, 210, 225))
    fb.rect(x, y + h - 16, w, 16, (70, 80, 90))
    # London skyline: Big Ben + dome
    fb.rect(x + 14, y + h - 66, 16, 50, (60, 70, 82))
    fb.tri(x + 12, y + h - 66, x + 22, y + h - 84, x + 32, y + h - 66,
           (60, 70, 82))
    fb.rect(x + 60, y + h - 44, 34, 28, (80, 88, 98))
    fb.circle(x + 77, y + h - 52, 13, (80, 88, 98))
    fb.rect(x + 120, y + h - 56, 22, 40, (60, 70, 82))
    fb.rect(x + 160, y + h - 48, 30, 32, (80, 88, 98))
    # red down arrow
    if h >= 60:
        fb.line(x + 205, y + 18, x + 205, y + 58, RED, 6)
        fb.tri(x + 193, y + 52, x + 217, y + 52, x + 205, y + 72, RED)
        draw_text(fb, x + 8, y + 6, "77,000", FONTS["sansb"], 26, RED)
    else:
        fb.line(x + w - 22, y + 4, x + w - 22, y + 18, RED, 4)
        fb.tri(x + w - 30, y + 15, x + w - 14, y + 15, x + w - 22, y + 26,
               RED)
        draw_text(fb, x + 6, y + 4, "77,000", FONTS["sansb"], 15, RED)


def scene_gdp(fb, x, y, w, h):
    fb.rect(x, y, w, h, (235, 240, 235))
    fb.rect(x, y + h - 14, w, 3, INK)
    k = h / 128.0
    bars = [(18, 26), (58, 40), (98, 52), (138, 68), (178, 86)]
    for bx, bh in bars:
        bh2 = max(4, int(bh * k))
        fb.rect(x + bx, y + h - 14 - bh2, 26, bh2, (31, 78, 121))
    fb.line(x + 18, y + h - int(40 * k), x + 204, y + h - int(100 * k),
            RED, 3)
    draw_text(fb, x + 150, y + 4, "4.3%", FONTS["sansb"],
              26 if h >= 60 else 15, RED)


def scene_court(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (190, 200, 210), (215, 220, 225))
    fb.rect(x, y + h - 14, w, 14, (90, 90, 88))
    fb.tri(x + 40, y + 34, x + 122, y + 8, x + 204, y + 34, (70, 78, 92))
    fb.rect(x + 44, y + 34, w - 88, 8, (70, 78, 92))
    for cx in (56, 92, 128, 164):
        fb.rect(x + cx, y + 42, 12, h - 56, (200, 195, 180))
        fb.rect(x + cx - 3, y + 42, 18, 6, (180, 175, 160))
    # gavel
    fb.line(x + 196, y + 82, x + 226, y + 58, (120, 80, 40), 5)
    fb.rect(x + 188, y + 74, 22, 10, (90, 60, 30))
    fb.rect(x + 186, y + 86, 26, 4, (70, 70, 70))


def scene_ibiza(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (150, 195, 220), (190, 220, 235))
    if h < 60:
        fb.rect(x, y + h - 12, w, 12, (40, 110, 170))
        fb.poly([(x + 30, y + h - 12), (x + 200, y + h - 12),
                 (x + 185, y + h - 22), (x + 45, y + h - 22)],
                (176, 58, 46))
        fb.rect(x + 90, y + h - 28, 50, 6, (120, 40, 34))
        return
    fb.rect(x, y + h - 34, w, 34, (40, 110, 170))
    fb.rect(x, y + h - 26, w, 8, (90, 160, 210))
    # capsized tanker: red hull upside down
    fb.poly([(x + 30, y + h - 40), (x + 200, y + h - 40),
             (x + 185, y + h - 62), (x + 45, y + h - 62)], (176, 58, 46))
    fb.rect(x + 90, y + h - 74, 50, 12, (120, 40, 34))
    fb.rect(x + 105, y + h - 84, 20, 10, (120, 40, 34))
    # waves
    for wx in range(0, w, 40):
        fb.circle(x + wx + 12, y + h - 16, 10, (90, 160, 210))
    fb.circle(x + 60, y + h - 12, 8, (140, 200, 235))


def scene_chess(fb, x, y, w, h):
    fb.rect(x, y, w, h, (225, 210, 180))
    cs = max(6, min(26, h // 4))
    ox = x + (w - 4 * cs) // 2
    oy = y + (h - 4 * cs) // 2
    for r in range(4):
        for c_ in range(4):
            col = (245, 240, 225) if (r + c_) % 2 == 0 else (60, 50, 45)
            fb.rect(ox + c_ * cs, oy + r * cs, cs, cs, col)
    # white king
    kx, ky = ox + 3 * cs + 13, oy + 3 * cs + 13
    fb.circle(kx, ky - 6, 7, (250, 250, 245))
    fb.rect(kx - 8, ky - 2, 16, 12, (250, 250, 245))
    fb.rect(kx - 3, ky - 14, 6, 8, (250, 250, 245))
    # black knight
    nx, ny = ox + 1 * cs + 13, oy + 1 * cs + 13
    fb.tri(nx - 8, ny + 10, nx + 8, ny + 10, nx + 2, ny - 10, (30, 25, 22))
    fb.circle(nx + 2, ny - 8, 6, (30, 25, 22))


def scene_india(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (200, 180, 150), (225, 210, 180))
    fb.rect(x, y + h - 12, w, 12, (90, 80, 70))
    for cx in (52, 96, 140):
        fb.rect(x + cx, y + 40, 12, h - 52, (220, 210, 185))
    fb.rect(x + 40, y + 30, 128, 10, (200, 190, 165))
    fb.tri(x + 36, y + 30, x + 104, y + 6, x + 172, y + 30, (180, 170, 145))
    # scales
    fb.line(x + 196, y + 30, x + 196, y + 84, (60, 50, 40), 3)
    fb.line(x + 178, y + 44, x + 214, y + 44, (60, 50, 40), 3)
    fb.tri(x + 170, y + 44, x + 186, y + 44, x + 178, y + 62, (180, 150, 60))
    fb.tri(x + 206, y + 44, x + 222, y + 44, x + 214, y + 62, (180, 150, 60))


def scene_blackfriday(fb, x, y, w, h):
    fb.rect(x, y, w, h, (245, 235, 220))
    bags = [(24, (176, 58, 46)), (92, (31, 78, 121)), (160, (106, 61, 154))]
    top = y + (46 if h >= 60 else int(h * 0.45))
    for bx, col in bags:
        fb.poly([(x + bx, top), (x + bx + 52, top),
                 (x + bx + 46, y + h - 4), (x + bx + 6, y + h - 4)], col)
        fb.line(x + bx + 14, top, x + bx + 26, top - 12, col, 3)
        fb.line(x + bx + 38, top, x + bx + 26, top - 12, col, 3)
    draw_text(fb, x + 178, y + 6, "-50%", FONTS["sansb"],
              24 if h >= 60 else 14, RED)


def scene_bangkok(fb, x, y, w, h):
    _sky(fb, x, y, w, h, (210, 170, 120), (230, 200, 150))
    fb.rect(x, y + h - 16, w, 16, (90, 80, 70))
    fb.rect(x + 20, y + h - 66, 30, 50, (120, 110, 100))
    fb.rect(x + 70, y + h - 80, 22, 64, (120, 110, 100))
    fb.rect(x + 110, y + h - 56, 40, 40, (120, 110, 100))
    fb.rect(x + 170, y + h - 70, 24, 54, (120, 110, 100))
    fb.circle(x + 130, y + 34, 22, (255, 150, 40))
    fb.circle(x + 130, y + 34, 13, (255, 210, 80))
    fb.tri(x + 118, y + 16, x + 130, y + 2, x + 142, y + 16, (255, 200, 60))
    fb.circle(x + 190, y + 18, 12, (50, 48, 46))
    fb.circle(x + 198, y + 34, 16, (60, 58, 55))
    fb.circle(x + 186, y + 50, 10, (50, 48, 46))


def scene_eu(fb, x, y, w, h):
    fb.rect(x, y, w, h, (225, 230, 240))
    cx, cy = x + w // 2 - 30, y + h // 2
    r = min(52, h // 2 - 2)
    fb.circle(cx, cy, r, (31, 78, 121))
    for k in range(12):
        import math as _m
        a = -_m.pi / 2 + k * _m.pi / 6
        sx = int(cx + (r * 36 / 52) * _m.cos(a))
        sy = int(cy + (r * 36 / 52) * _m.sin(a))
        fb.circle(sx, sy, 3 if h >= 60 else 2, (255, 220, 60))
    # two arrows moving apart (lead size only)
    if h >= 60:
        fb.line(x + w - 78, cy - 26, x + w - 18, cy - 44, RED, 4)
        fb.tri(x + w - 30, cy - 50, x + w - 12, cy - 40, x + w - 30,
               cy - 34, RED)
        fb.line(x + w - 78, cy + 26, x + w - 18, cy + 44, RED, 4)
        fb.tri(x + w - 30, cy + 34, x + w - 12, cy + 40, x + w - 30,
               cy + 50, RED)


SCENES = [scene_kuwait, scene_gaza, scene_storm, scene_jizan,
          scene_migration, scene_gdp, scene_court, scene_ibiza,
          scene_chess, scene_india, scene_blackfriday, scene_bangkok,
          scene_eu]


# --------------------------------------------------------------------- map
CONTINENTS = [
    [(-168, 66), (-140, 70), (-120, 72), (-95, 80), (-80, 73), (-60, 60),
     (-55, 47), (-70, 42), (-75, 35), (-80, 25), (-90, 21), (-97, 16),
     (-105, 20), (-115, 28), (-125, 40), (-125, 49), (-140, 60), (-165, 60)],
    [(-58, 64), (-45, 60), (-40, 70), (-55, 76), (-65, 74)],
    [(-80, 10), (-60, 8), (-50, 0), (-35, -8), (-40, -20), (-48, -28),
     (-58, -35), (-65, -45), (-70, -55), (-73, -40), (-70, -20), (-80, -5)],
    [(-17, 15), (-10, 30), (0, 36), (10, 37), (20, 32), (30, 31),
     (35, 28), (43, 12), (51, 11), (48, 0), (40, -10), (35, -18),
     (32, -26), (20, -35), (15, -30), (12, -18), (9, -2), (9, 4), (-8, 5)],
    [(-10, 36), (-9, 43), (-2, 48), (0, 50), (5, 53), (8, 57), (18, 56),
     (21, 55), (28, 59), (30, 60), (40, 68), (55, 68), (70, 72), (90, 75),
     (110, 74), (130, 72), (150, 70), (170, 66), (178, 65), (170, 60),
     (162, 56), (158, 52), (142, 50), (140, 40), (135, 35), (127, 33),
     (120, 25), (110, 20), (105, 10), (100, 8), (95, 15), (90, 22),
     (80, 15), (75, 8), (72, 20), (66, 25), (60, 25), (55, 26), (50, 29),
     (48, 30), (44, 29), (40, 36), (36, 36), (30, 36), (26, 40), (22, 36),
     (19, 40), (15, 44), (12, 44), (8, 44), (3, 43), (-2, 37), (-6, 36)],
    [(113, -22), (114, -30), (115, -35), (124, -33), (129, -32), (137, -35),
     (140, -38), (147, -39), (150, -37), (153, -27), (146, -19), (142, -11),
     (135, -12), (130, -13), (126, -14), (122, -17), (118, -20)],
    [(95, 5), (105, -5), (115, -8), (120, -10), (130, -3), (140, -8),
     (138, -2), (128, 0), (120, 2), (110, 0)],
    [(-5, 50), (-3, 53), (-5, 56), (-3, 58), (-1, 57), (0, 53), (1, 51)],
    [(130, 31), (132, 33), (135, 34), (137, 35), (139, 37), (140, 39),
     (141, 41), (143, 42), (145, 44), (142, 45), (140, 40), (138, 37),
     (135, 35), (132, 32)],
    [(167, -45), (170, -42), (173, -40), (175, -38), (178, -37),
     (176, -40), (174, -42), (170, -44)],
]


def _in_poly(lon, lat, poly):
    inside = False
    n = len(poly)
    for i in range(n):
        x0, y0 = poly[i]
        x1, y1 = poly[(i + 1) % n]
        if (y0 > lat) != (y1 > lat):
            xi = x0 + (lat - y0) * (x1 - x0) / (y1 - y0)
            if lon < xi:
                inside = not inside
    return inside


def _on_land(lon, lat):
    return any(_in_poly(lon, lat, p) for p in CONTINENTS)


def draw_map(fb, x, y, w, h, pins):
    fb.rect(x, y, w, h, (222, 232, 238))
    fb.rect(x, y, w, h, INK)  # border via outline below
    fb.rect(x + 1, y + 1, w - 2, h - 2, (222, 232, 238))
    step = 9
    lon0, lon1 = -180.0, 180.0
    lat0, lat1 = 84.0, -58.0
    gy = y + 4
    lat = lat0
    while gy < y + h - 4:
        gx = x + 4
        lon = lon0
        while gx < x + w - 4:
            if _on_land(lon, lat):
                fb.circle(gx, gy, 2, (90, 110, 130))
            lon += (lon1 - lon0) * step / w
            gx += step
        lat += (lat1 - lat0) * step / h
        gy += step
    for (lon, lat, label) in pins:
        px = x + int((lon - lon0) / (lon1 - lon0) * w)
        py = y + int((lat0 - lat) / (lat0 - lat1) * h)
        fb.circle(px, py, 11, RED)
        fb.ring(px, py, 11, (255, 255, 255), 2)
        draw_text_c(fb, px, py - 6, label, FONTS["sansb"], 11,
                    (255, 255, 255))


# -------------------------------------------------------------------- data
LEAD = [
    ("MIDDLE EAST", "KUWAIT CITY", "DRONE STRIKE",
     "Kuwait says Iranian drone killed two Italians",
     "Two technicians die at an air-defence site; Tehran denies any role.",
     "Two dead, four hurt.",
     "BBC/NYT", "CONFIRMED"),
    ("MIDDLE EAST", "GAZA CITY", "STRIKES",
     "Israeli strikes kill 10 in Gaza; Hamas weighs its reply",
     "Five strikes and a shooting kill 10 on a third night of raids.",
     "The ceasefire strains again.",
     "Reuters", "CONFIRMED"),
    ("AMERICAS", "NEW YORK", "STORM",
     "Thanksgiving storm leaves 800,000 without power",
     "Winds and floods snarl Thanksgiving travel across the East Coast.",
     "Holiday grid fails.",
     "BBC", "CONFIRMED"),
    ("MIDDLE EAST", "JIZAN", "CONFLICT",
     "Houthi strike hits Saudi Jizan refinery",
     "Partial shutdown at the Red Sea refinery; Brent jumps to $96.44.",
     "", "Longbridge", "REPORTED"),
    ("EUROPE", "LONDON", "MIGRATION",
     "UK net migration at lowest since 1997",
     "77,000 in the year to June as asylum claims also fall.",
     "", "BBC/NYT", "CONFIRMED"),
    ("AMERICAS", "WASHINGTON", "ECONOMY",
     "Trump seeks probe into 'fake' GDP",
     "Growth revised up to 4.3%; president calls the figures a "
     "'massive, purposeful error'.",
     "", "Mint", "CONFIRMED"),
    ("EUROPE", "PARIS", "TRIAL",
     "Depardieu to stand trial over 2018 rape",
     "Paris court orders trial of the French actor over the "
     "2018 allegation.",
     "", "BBC", "CONFIRMED"),
    ("EUROPE", "IBIZA", "DISASTER",
     "Diesel tanker capsizes off Ibiza; one dead",
     "Ship carried up to 7,000 tonnes of diesel; rescue under way.",
     "", "BBC", "REPORTED"),
    ("EUROPE", "GENEVA", "CHESS",
     "Gukesh, Sindarov draw Game 3 in 60 moves",
     "World title match level at 1.5-1.5 after a thriller in Geneva.",
     "", "Chess.com", "CONFIRMED"),
    ("ASIA", "NEW DELHI", "LAW",
     "India's top court: judicial member must sit on PMLA bench",
     "Supreme Court also quashes early release of ex-MP Anand Mohan.",
     "", "Times of India", "REPORTED"),
    ("AMERICAS", "NEW YORK", "SHOPPING",
     "Black Friday deals open as shoppers queue",
     "Shoppers queue as Black Friday deals open.",
     "", "Newsmriti", "REPORTED"),
    ("ASIA", "BANGKOK", "DISASTER",
     "Bangkok refinery blast injures nine",
     "Blast injures nine, four critically, at an oil refinery.",
     "", "Reuters/BBC", "CONFIRMED"),
    ("EUROPE", "BRUSSELS", "POLITICS",
     "EU split over budget and $49bn Ukraine loan",
     "Leaders struggle to agree on the long-term budget and a "
     "$49bn Ukraine loan.",
     "", "Al Jazeera", "REPORTED"),
]

ALSO_ON = [
    (14, "AMERICAS", "WASHINGTON",
     "US plans tariffs of up to 40% on China, 14 partners", "FinScans"),
    (15, "ASIA", "SEOUL",
     "Bank of Korea lifts rate to 3.25%, two-year high", "Stockbiz"),
    (16, "WORLD", "—",
     "Bitcoin tops $60,000 as crypto recovers", "Stockbiz"),
    (17, "EUROPE", "—",
     "European stocks rebound; Stoxx 600 up 1.75%", "Longbridge"),
    (18, "WORLD", "—",
     "Gold near 15-month low at $3,573 an ounce", "Longbridge"),
    (19, "EUROPE", "LILLE",
     "Lille hand Bayern first defeat of the season", "Newsmriti"),
    (20, "EUROPE", "HUNTINGDON",
     "Train attacker guilty of 14 murder bids", "BBC"),
    (21, "EUROPE", "LONDON",
     "Tommy Robinson charged over phone PIN refusal", "BBC"),
    (22, "EUROPE", "LONDON",
     "Mandelson kept shares as ambassador, files show", "NYT"),
    (23, "EUROPE", "LONDON",
     "UK reservists contacted as threat level rises", "BBC"),
    (24, "EUROPE", "LONDON",
     "Gordon Ramsay to host Top Gear return in 2028", "BBC"),
    (25, "EUROPE", "LONDON",
     "Huw Edwards gives first interviews since conviction", "BBC"),
    (26, "AMERICAS", "USA",
     "Musk: every US child to get two SpaceX shares", "The Hindu"),
    (27, "ASIA", "INDIA",
     "India women beat Japan 4-0 in hockey", "JagranJosh"),
    (28, "ASIA", "INDIA",
     "Sooryavanshi stars in Asia Cup Rising Stars", "JagranJosh"),
    (29, "AFRICA", "BISSAU",
     "Guinea-Bissau junta delays election to 2028", "Al Jazeera"),
    (30, "MIDDLE EAST", "BAGHDAD",
     "Iraq jails eight French IS members for life", "Wires"),
    (31, "AFRICA", "CAIRO",
     "Egypt holds man over tanker crash that killed 31", "Wires"),
    (32, "ASIA", "PYONGYANG",
     "North Korea halts military aid to Russia, Kyiv says", "Wires"),
    (33, "ASIA", "HONG KONG",
     "Hong Kong marks fire that killed 168", "Wires"),
    (34, "ASIA", "SEOUL",
     "Seoul fibre senses quake in 0.001 seconds", "Newsmriti"),
    (35, "EUROPE", "LONDON",
     "NHS warns of 'horrible spike' in flu cases", "BBC"),
    (36, "OCEANIA", "SYDNEY",
     "No sanctions in Cricket Australia sandpapergate probe", "BBC"),
]

NUMBERS = [
    ("800,000", "left without power by the storm"),
    ("2", "Italians killed in the Kuwait drone attack"),
    ("7,000 t", "diesel aboard the tanker off Ibiza"),
    ("$96.44", "Brent after the Jizan hit"),
    ("4.3%", "US GDP growth, revised up"),
    ("77,000", "UK net migration, lowest since 1997"),
]

PINS = [
    (47.5, 29.4, "1"), (34.5, 31.5, "2"), (-74, 40.7, "3·11"),
    (42.6, 16.9, "4"), (-0.1, 51.5, "5"), (-77, 38.9, "6"),
    (2.35, 48.85, "7"), (1.4, 38.98, "8"), (6.14, 46.2, "9"),
    (77.2, 28.6, "10"), (100.5, 13.75, "12"), (4.35, 50.85, "13"),
]

CHIPS = [("EUROPE", 14), ("ASIA", 8), ("AMERICAS", 5), ("MIDDLE EAST", 4),
         ("AFRICA", 2), ("WORLD", 2), ("OCEANIA", 1)]

BADGE_COL = {"CONFIRMED": (31, 78, 121), "REPORTED": (154, 125, 10),
             "CLAIM": (176, 58, 46), "OFFICIAL": (30, 132, 73)}


def draw_badge(fb, x, y, label, size=8):
    w = text_w(FONTS["sansb"], size, label) + 8
    fb.rect(x, y, w, 13, BADGE_COL.get(label, (93, 109, 126)))
    draw_text(fb, x + 4, y + 2, label, FONTS["sansb"], size,
              (255, 255, 255))
    return w


def draw_source(fb, x, y, source, badge, size=9):
    draw_text(fb, x, y, "Source: " + source, FONTS["sans"], size, GREY)
    sw = text_w(FONTS["sans"], size, "Source: " + source)
    draw_badge(fb, x + sw + 5, y - 1, badge, 8)


def draw_num_badge(fb, cx, cy, num, r=13, size=14):
    """Dark-red circle with a bold white story number, top-right of a
    scene. Same look as the numbered map pins."""
    fb.circle(cx, cy, r, RED)
    fb.ring(cx, cy, r, (255, 255, 255), 2)
    draw_text_c(fb, cx, cy - size // 2, str(num), FONTS["sansb"], size,
                (255, 255, 255))


# ------------------------------------------------------------------ layout
def build():
    load_fonts()
    fb = FB(W, H, PAPER)
    serif = FONTS["serif"]
    serifb = FONTS["serifb"]
    sans = FONTS["sans"]
    sansb = FONTS["sansb"]

    # top strip
    fb.rect(0, 0, W, 22, INK)
    draw_text(fb, 12, 5, "THE WORLD IN ONE DAY", sansb, 12, GOLD)
    draw_text(fb, 1024 - 12 - text_w(sans, 10,
              "36 STORIES · 7 REGIONS · EVERY ONE FIRST REPORTED "
              "FRI 27 NOV 2026"), 6,
              "36 STORIES · 7 REGIONS · EVERY ONE FIRST REPORTED "
              "FRI 27 NOV 2026", sans, 10, (255, 255, 255))

    # giant date
    d1, d2, d3 = "Friday ", "27", " November 2026"
    dw = (text_w(serifb, 62, d1) + text_w(serifb, 62, d2)
          + text_w(serifb, 62, d3))
    dx = (W - dw) // 2
    draw_text(fb, dx, 30, d1, serifb, 62, INK)
    dx += text_w(serifb, 62, d1)
    draw_text(fb, dx, 30, d2, serifb, 62, RED)
    dx += text_w(serifb, 62, d2)
    draw_text(fb, dx, 30, d3, serifb, 62, INK)
    fb.rect(12, 104, W - 24, 2, INK)

    # sub-headline
    draw_text_c(fb, W // 2, 110,
                "Kuwait drone strike kills two Italians · Thanksgiving "
                "storm cuts power to 800,000 · Ten killed in Gaza",
                serif, 17, INK, shear=0.12)

    # region chips
    chip_texts = ["%s %d" % (name, n) for name, n in CHIPS]
    chip_ws = [text_w(sansb, 11, t) + 16 for t in chip_texts]
    gap = 6
    total = sum(chip_ws) + gap * (len(chip_ws) - 1)
    cx = (W - total) // 2
    for (name, n), t, cw in zip(CHIPS, chip_texts, chip_ws):
        fb.rect(cx, 130, cw, 22, REGION[name])
        draw_text_c(fb, cx + cw // 2, 135, t, sansb, 11, (255, 255, 255))
        cx += cw + gap

    # UTC strip: two lines at 11px so "UTC" reads cleanly (one line at
    # 11px is 1174px wide, wider than the page; 8px misread as "00")
    fb.rect(0, 152, W, 34, INK)
    draw_text_c(fb, W // 2, 155,
                "00 UTC UK migration lowest since 1997 | 01 UTC Kuwait "
                "strike reported | 02 UTC Gaza strikes; Depardieu ruling",
                sans, 11, (255, 255, 255))
    draw_text_c(fb, W // 2, 170,
                "03 UTC Ibiza tanker; India court | 04 UTC India top "
                "court rulings | 07 UTC Brent $96.44 after Jizan hit",
                sans, 11, (255, 255, 255))

    # ---- lead zone: 3 big cards + vertical numbers sidebar
    lead_y = 186
    lead_h = 246
    card_w = 245
    card_xs = [12, 265, 518]
    for i in range(3):
        region, place, topic, head, summ, why, src, badge = LEAD[i]
        x = card_xs[i]
        fb.rect(x, lead_y, card_w, lead_h, (255, 255, 255))
        fb.rect(x, lead_y, card_w, 1, INK)
        fb.rect(x, lead_y + lead_h - 1, card_w, 1, INK)
        fb.rect(x, lead_y, 1, lead_h, INK)
        fb.rect(x + card_w - 1, lead_y, 1, lead_h, INK)
        fb.clip = (x + 1, lead_y + 1, x + card_w - 1, lead_y + 117)
        SCENES[i](fb, x + 1, lead_y + 1, card_w - 2, 116)
        fb.clip = None
        draw_num_badge(fb, x + card_w - 17, lead_y + 17, i + 1)
        draw_text(fb, x + 8, lead_y + 120, place, sansb, 11, INK)
        tw = text_w(sansb, 11, topic)
        draw_text(fb, x + card_w - 8 - tw, lead_y + 120, topic, sansb, 11,
                  RED)
        hl = wrap_ellipsis(head, serifb, 18, card_w - 16, 3)
        hy = lead_y + 134
        for ln in hl:
            draw_text(fb, x + 8, hy, ln, serifb, 18, INK)
            hy += 19
        sy = lead_y + 192
        for ln in wrap_text(summ, sans, 12, card_w - 16)[:2]:
            draw_text(fb, x + 8, sy, ln, sans, 12, (40, 40, 40))
            sy += 13
        draw_text(fb, x + 8, lead_y + 220,
                  trunc1("WHY IT MATTERS: " + why, sansb, 9, card_w - 16),
                  sansb, 9, RED)
        # source line sits at the card bottom
        draw_source(fb, x + 8, lead_y + lead_h - 12, src, badge, 9)

    # numbers sidebar (navy, vertical)
    sb_x, sb_w = 771, 241
    fb.rect(sb_x, lead_y, sb_w, lead_h, NAVY)
    draw_text(fb, sb_x + 12, lead_y + 10, "THE DAY IN NUMBERS", sansb, 13,
              GOLD)
    fb.hline(sb_x + 12, lead_y + 30, sb_w - 24, (90, 120, 150))
    ey = lead_y + 38
    for j, (num, cap) in enumerate(NUMBERS):
        draw_text(fb, sb_x + 12, ey, num, sansb, 24, (255, 255, 255))
        nw = text_w(sansb, 24, num)
        cap_lines = wrap_text(cap, sans, 11, sb_w - 24 - nw - 10)
        cy = ey + 2
        for ln in cap_lines[:2]:
            draw_text(fb, sb_x + 12 + nw + 10, cy, ln, sans, 11,
                      (200, 210, 220))
            cy += 13
        ey += 36
        if j < len(NUMBERS) - 1:
            fb.hline(sb_x + 12, ey - 1, sb_w - 24, (40, 70, 100))

    # ---- small cards 4-13: 2 rows x 5 cols
    for idx in range(10):
        region, place, topic, head, summ, src, badge = LEAD[3 + idx][0], \
            LEAD[3 + idx][1], LEAD[3 + idx][2], LEAD[3 + idx][3], \
            LEAD[3 + idx][4], LEAD[3 + idx][6], LEAD[3 + idx][7]
        row, col = divmod(idx, 5)
        x = 10 + col * (196 + 6)
        y = 436 + row * 104
        cw, ch = 196, 100
        fb.rect(x, y, cw, ch, (255, 255, 255))
        fb.rect(x, y, cw, 1, INK)
        fb.rect(x, y + ch - 1, cw, 1, INK)
        fb.rect(x, y, 1, ch, INK)
        fb.rect(x + cw - 1, y, 1, ch, INK)
        fb.clip = (x + 1, y + 1, x + cw - 1, y + 31)
        SCENES[3 + idx](fb, x + 1, y + 1, cw - 2, 30)
        fb.clip = None
        draw_num_badge(fb, x + cw - 14, y + 16, 4 + idx, r=10, size=11)
        draw_text(fb, x + 6, y + 34, place, sansb, 10, INK)
        tw = text_w(sansb, 10, topic)
        draw_text(fb, x + cw - 6 - tw, y + 34, topic, sansb, 10, RED)
        hl = wrap_ellipsis(head, serifb, 13, cw - 12, 2)
        hy = y + 45
        for ln in hl:
            draw_text(fb, x + 6, hy, ln, serifb, 13, INK)
            hy += 13
        # summary only when a line fits above the source line
        if hy + 12 <= y + ch - 13:
            draw_text(fb, x + 6, hy, trunc1(summ, sans, 11, cw - 12),
                      sans, 11, (40, 40, 40))
        draw_source(fb, x + 6, y + ch - 12, src, badge, 8)

    # ---- map + ALSO ON
    draw_text(fb, 12, 646, "WHERE IT HAPPENED — 13 pictured stories",
              sansb, 12, INK)
    draw_text(fb, 352, 646,
              "ALSO ON FRIDAY — 23 MORE STORIES, NUMBERED AND "
              "COLOUR-MATCHED BY REGION", sansb, 12, INK)
    draw_map(fb, 12, 668, 330, 200, PINS)
    # legend HOW SURE under the map (2 columns x 2 rows)
    draw_text(fb, 12, 874, "HOW SURE:", sansb, 10, INK)
    legend = [(12, "OFFICIAL", "authority's own word"),
              (12, "CONFIRMED", "two or more major outlets"),
              (212, "REPORTED", "one outlet"),
              (212, "CLAIM", "one side's account")]
    for lx, name, desc in legend:
        ly = 890 if name in ("OFFICIAL", "REPORTED") else 906
        bw = draw_badge(fb, lx, ly, name, 8)
        draw_text(fb, lx + bw + 5, ly + 1, desc, sans, 10, (40, 40, 40))
    # ALSO ON: 3 cols x 8 rows
    col_w = 214
    for k, (num, region, place, head, src) in enumerate(ALSO_ON):
        col, row = divmod(k, 8)
        x = 352 + col * (col_w + 8)
        y = 668 + row * 32
        fb.rect(x, y, 18, 18, REGION[region])
        draw_text_c(fb, x + 9, y + 3, str(num), sansb, 10,
                    (255, 255, 255))
        txt = "%s: %s (%s)" % (place, head, src)
        draw_text(fb, x + 23, y + 3,
                  trunc1(txt, sans, 11, col_w - 23), sans, 11, INK)

    # ---- DATE CHECK bar
    fb.rect(12, 930, W - 24, 2, RED)
    draw_text(fb, 12, 936, "DATE CHECK — LEFT OUT, OTHER DAYS' NEWS",
              sansb, 12, RED)
    dc = ("Houthi advance toward Aden (25 Nov) · Netanyahu Case 4000 "
          "(25 Nov) · US Army Iowa detonation (23 Nov) · Russian jets "
          "enter S. Korea air zone (24 Nov) · UN Yemen/Ukraine briefing "
          "(24 Nov) · COP31 items (~25 Nov) · Spanish elections preview "
          "(no 27 Nov event) · 'Claude Opus 5.6' headline (single "
          "unverified listing).")
    dy = 954
    for ln in wrap_text(dc, sans, 11, W - 24):
        draw_text(fb, 12, dy, ln, sans, 11, (40, 40, 40))
        dy += 14

    # ---- footer
    fb.rect(12, 984, W - 24, 1, INK)
    foot = ("Sources: BBC, Reuters, AP, NYT, NDTV, Al Jazeera, Times of "
            "India, Chess.com, Mint, Stockbiz, Longbridge. Every story "
            "happened, or was first reported, on Friday 27 November 2026. "
            "Scenes are drawn illustrations, not photos. HOW SURE: "
            "OFFICIAL = authority's own word · CONFIRMED = two or more "
            "major outlets · REPORTED = one outlet · CLAIM = one side's "
            "account.")
    fy = 990
    for ln in wrap_text(foot, sans, 10, W - 24):
        draw_text(fb, 12, fy, ln, sans, 10, GREY)
        fy += 12
    return fb


# --------------------------------------------------------------------- PNG
def write_png(fb, path):
    raw = bytearray()
    prev = bytearray(W * 3)
    for y in range(H):
        row = fb.px[y * W * 3:(y + 1) * W * 3]
        up = bytes((b - p) & 0xFF for b, p in zip(row, prev))
        s_none = sum(abs(b if b < 128 else b - 256) for b in row)
        s_up = sum(abs(b if b < 128 else b - 256) for b in up)
        if s_up < s_none:
            raw.append(2)
            raw.extend(up)
        else:
            raw.append(0)
            raw.extend(row)
        prev = bytearray(row)
    comp = zlib.compress(bytes(raw), 9)

    def chunk(tag, data):
        c = struct.pack(">I", len(data)) + tag + data
        c += struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        return c

    png = b"\x89PNG\r\n\x1a\n"
    png += chunk(b"IHDR", struct.pack(">IIBBBBB", W, H, 8, 2, 0, 0, 0))
    png += chunk(b"IDAT", comp)
    png += chunk(b"IEND", b"")
    with open(path, "wb") as f:
        f.write(png)
    return len(png)


def main():
    out_dir = os.environ.get("MAKEFUN_OUTPUT_DIR", "/output")
    fb = build()
    path = os.path.join(out_dir, "entry.png")
    size = write_png(fb, path)
    sys.stdout.write("wrote %s (%d bytes)\n" % (path, size))


if __name__ == "__main__":
    main()
