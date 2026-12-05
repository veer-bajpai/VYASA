"""The hex hive face for terminals: the same 3D model, states and colours as ui/shared/hive.js,
drawn with Braille characters (2 x 4 dots per character) in 24-bit colour.

`HiveRenderer.frame(t, cols, rows)` returns a list of `rows` strings of exactly `cols` visible
characters each (ANSI colour codes included), ready to print.
"""
from __future__ import annotations

import math

TAU = math.pi * 2
STYLE = {"idle": (.08, (60, 255, 150)), "listening": (.40, (60, 255, 150)), "thinking": (.60, (60, 255, 150)),
         "speaking": (.30, (60, 255, 150)), "acting": (.35, (60, 255, 150)), "confirm": (0.0, (255, 176, 32)),
         "error": (.10, (255, 77, 77)), "muted": (0.0, (107, 114, 128))}
K, CX, CY = 2.2, 340.0, 340.0
_BRAILLE = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))   # [row][col] dot bits


def _cells():
    out = []
    for i in range(1, 13):
        ph = i / 13 * math.pi
        n = max(4, round(24 * math.sin(ph)))
        out += [(j / n * TAU + (i % 2) * math.pi / n, ph) for j in range(n)]
    return out


CELLS = _cells()


def _rot(p, ay, ax):
    x, y, z = p
    cy, sy = math.cos(ay), math.sin(ay)
    x1, z1 = x * cy + z * sy, -x * sy + z * cy
    cx, sx = math.cos(ax), math.sin(ax)
    return x1, y * cx - z1 * sx, y * sx + z1 * cx


def _proj(p):
    f = 900 / (900 - p[2] * .5)
    return CX + p[0] * f, CY + p[1] * f, p[2]


class Canvas:
    """Additive light buffer at Braille-dot resolution; each dot keeps its brightest colour."""

    def __init__(self, cols: int, rows: int, dot_aspect: float = 1.0) -> None:
        self.cols, self.rows = cols, rows
        self.w, self.h = cols * 2, rows * 4
        self.val = [0.0] * (self.w * self.h)
        self.col = [(0, 0, 0)] * (self.w * self.h)
        # dot_aspect = on-screen width / height of one dot; x is squeezed by it so circles stay round
        self.sy = min(self.w * dot_aspect, self.h) / 680.0
        self.sx = self.sy / dot_aspect
        self.scale = self.sy
        self.ox = (self.w - 680 * self.sx) / 2
        self.oy = (self.h - 680 * self.sy) / 2

    def _xy(self, x, y):
        return self.ox + x * self.sx, self.oy + y * self.sy

    def dot(self, x, y, b, rgb):
        px, py = self._xy(x, y)
        ix, iy = int(px), int(py)
        if 0 <= ix < self.w and 0 <= iy < self.h and b > 0:
            k = iy * self.w + ix
            if b > self.val[k]:
                self.col[k] = rgb
            self.val[k] = min(1.5, self.val[k] + b)

    def line(self, x0, y0, x1, y1, b, rgb):
        (ax, ay), (bx, by) = self._xy(x0, y0), self._xy(x1, y1)
        n = max(1, int(max(abs(bx - ax), abs(by - ay))))
        for i in range(n + 1):
            t = i / n
            px, py = ax + (bx - ax) * t, ay + (by - ay) * t
            ix, iy = int(px), int(py)
            if 0 <= ix < self.w and 0 <= iy < self.h:
                k = iy * self.w + ix
                if b > self.val[k]:
                    self.col[k] = rgb
                self.val[k] = min(1.5, self.val[k] + b)

    def hexagon(self, x, y, s, b, rgb, rot=math.pi / 6):
        pts = [(x + math.cos(k / 6 * TAU + rot) * s, y + math.sin(k / 6 * TAU + rot) * s) for k in range(6)]
        for k in range(6):
            self.line(*pts[k], *pts[(k + 1) % 6], b, rgb)

    def render(self, threshold: float = .12, boost: float = 1.0) -> list[str]:
        lines = []
        for r in range(self.rows):
            out, last = [], None
            for c in range(self.cols):
                bits, best, rgb = 0, 0.0, (0, 0, 0)
                for dy in range(4):
                    base = (r * 4 + dy) * self.w + c * 2
                    for dx in range(2):
                        v = self.val[base + dx]
                        if v > threshold:
                            bits |= _BRAILLE[dy][dx]
                            if v > best:
                                best, rgb = v, self.col[base + dx]
                if not bits:
                    out.append(" ")
                    continue
                k = min(1.0, (.35 + best * .65) * boost)
                q = tuple(min(255, int(ch * k) // 8 * 8) for ch in rgb)
                if q != last:
                    out.append(f"\x1b[38;2;{q[0]};{q[1]};{q[2]}m")
                    last = q
                out.append(chr(0x2800 + bits))
            out.append("\x1b[0m")
            lines.append("".join(out))
        return lines


KALI = {"idle": (.08, (54, 123, 240)), "listening": (.40, (76, 226, 106)), "thinking": (.60, (54, 123, 240)),
        "speaking": (.30, (88, 198, 240)), "acting": (.35, (54, 123, 240)), "confirm": (0.0, (243, 199, 75)),
        "error": (.10, (255, 92, 87)), "muted": (0.0, (127, 133, 146))}
# Horizon (from the Horizon eDEX-UI theme, MIT, colours from jolaleye's Horizon VS Code theme)
HORIZON = {"idle": (.08, (33, 191, 194)), "listening": (.40, (41, 211, 152)), "thinking": (.60, (38, 187, 217)),
           "speaking": (.30, (89, 225, 227)), "acting": (.35, (238, 100, 172)), "confirm": (0.0, (250, 183, 149)),
           "error": (.10, (233, 86, 120)), "muted": (0.0, (108, 111, 147))}
PALETTES = {"hive": STYLE, "kali": KALI, "horizon": HORIZON}


class HiveRenderer:
    def __init__(self, palette: str = "hive") -> None:
        self.styles = PALETTES.get(palette, STYLE)
        self.boost = 1.35 if palette in ("kali", "horizon") else 1.0
        self.state, self.target = "idle", self.styles["idle"]
        self.speed, self.col, self.angle = .08, [float(c) for c in self.target[1]], 0.0
        self.level, self.level_target, self.error_at, self.last_t = 0.0, 0.0, -9.0, None

    def set_state(self, s: str, now: float) -> None:
        if s in self.styles:
            self.state, self.target = s, self.styles[s]
            if s == "error":
                self.error_at = now

    def set_level(self, v: float) -> None:
        self.level_target = max(0.0, min(1.0, float(v)))

    def _brightness(self, th, ph, t, front):
        s = self.state
        if s == "idle":
            breath = max(0.0, math.sin((t % 6) / 6 * TAU - math.pi / 2)) ** 3
            return .14 + .4 * breath * (.5 + .5 * math.sin(ph * 6 - t * 2))
        if s == "listening":
            return .28 + self.level * 1.3 * front * (.6 + .4 * math.sin(ph * 6 + th * 2 - t * 4))
        if s == "thinking":
            band = (t * .6) % 1 * math.pi
            return .22 + .85 * math.exp(-((ph - band) ** 2) * 40)
        if s == "speaking":
            d = abs(ph - math.pi / 2) + abs(math.sin(th / 2))
            return .28 + self.level * 1.4 * max(0.0, math.sin(d * 7 - t * 9))
        if s == "acting":
            eq = math.exp(-((ph - math.pi / 2) ** 2) * 18)
            return .2 + .95 * eq * (1 if math.cos(th - t * 3) > .7 else 0)
        if s == "confirm":
            p = t % 1.6
            return .25 + .6 * (math.exp(-((p - .2) ** 2) * 60) + math.exp(-((p - .55) ** 2) * 60))
        if s == "error":
            return .3 + .7 * max(0.0, 1 - (t - self.error_at) / .3)
        return .1

    def frame(self, t: float, cols: int, rows: int, dot_aspect: float = 1.0) -> list[str]:
        dt = 0.0 if self.last_t is None else min(.1, t - self.last_t)
        self.last_t = t
        sp, tc = self.target
        self.speed += (sp - self.speed) * .05
        self.col = [c + (g - c) * .08 for c, g in zip(self.col, tc)]
        k = .5 if self.level_target > self.level else .12
        self.level += (self.level_target - self.level) * k
        self.angle += self.speed * dt
        if self.state == "error" and t - self.error_at > 1.4:
            self.set_state("idle", t)
        r, g, b = (int(c) for c in self.col)
        C, C2 = (r, g, b), (min(255, r + 60), g, min(255, b + 40))
        tinted = self.state in ("confirm", "error", "muted")
        band_rgb = C2 if tinted else ((88, 198, 240) if self.styles is KALI else (89, 225, 227) if self.styles is HORIZON else (80, 230, 255))
        still = self.state in ("muted", "confirm")
        cv = Canvas(cols, rows, dot_aspect)
        R, R2 = 98 * K, 86 * K

        for th, ph in CELLS:                                     # 1. hexagon prisms
            v = (math.sin(ph) * math.cos(th), math.cos(ph), math.sin(ph) * math.sin(th))
            p = _proj(_rot((v[0] * R, v[1] * R, v[2] * R), self.angle, .35))
            zn = p[2] / R
            if zn < -.1:
                continue
            front = max(0.0, zn)
            sz = 10 * K * (.35 + .65 * front)
            br = min(1.2, self._brightness(th + self.angle, ph, t, front)) * (.25 + .75 * front)
            cv.hexagon(p[0], p[1], sz, br * .95 + .06, C2)
            if br > .45:
                q = _proj(_rot((v[0] * R2, v[1] * R2, v[2] * R2), self.angle, .35))
                cv.hexagon(q[0], q[1], sz * .9, br * .3, C)
            if br > .6:
                cv.hexagon(p[0], p[1], sz * .45, (br - .6) * 1.4, (220, 255, 235))

        band_speed, blink = (4, 14) if self.state == "acting" else ((0, 6) if still else (1.8, 6))
        for i in range(72):                                      # 2. data band
            u = i / 72 * TAU + t * band_speed * .6
            on = (i + int(t * blink)) % 5 == 0
            p = _proj(_rot((math.cos(u) * 112 * K, math.sin(i * 1.7) * 3 * K, math.sin(u) * 112 * K), 0, .35))
            z = (p[2] / (112 * K) + 1) / 2
            kk = .4 if self.state == "muted" else .7 + .3 * self.level
            bb = (.9 if on else .22) * (.2 + .8 * z) * kk
            cv.line(p[0] - 5, p[1], p[0] + 5, p[1], bb, band_rgb)

        for rad, tilt, yaw, spd in ((132, 1, .4, .9), (150, -.7, 1.1, -.6)):   # 3. orbits + nodes
            RR, prev = rad * K, None
            for i in range(0, 121, 2):
                u = i / 120 * TAU
                p = _proj(_rot(_rot((math.cos(u) * RR, 0, math.sin(u) * RR), yaw, tilt), self.angle * .3, .2))
                if prev:
                    cv.line(prev[0], prev[1], p[0], p[1], .08 + .4 * ((p[2] / RR + 1) / 2), C2)
                prev = p
            uu = spd if still else t * spd
            q = _proj(_rot(_rot((math.cos(uu) * RR, 0, math.sin(uu) * RR), yaw, tilt), self.angle * .3, .2))
            for s in (5, 3.5, 2):
                cv.hexagon(q[0], q[1], (s + self.level * 1.5) * K, .3 if self.state == "muted" else .9, (220, 255, 235), t)

        gap = .35 if self.state == "muted" else 0.0                # 4. rim + dashed ring
        steps = 240
        for i in range(steps):
            a0, a1 = i / steps * TAU, (i + 1) / steps * TAU
            if gap and (a0 < gap or a0 > TAU - gap):
                continue
            cv.line(CX + math.cos(a0) * 300, CY + math.sin(a0) * 300, CX + math.cos(a1) * 300, CY + math.sin(a1) * 300, .35, C)
        for i in range(48):
            a = self.angle * 3 + i / 48 * TAU
            cv.line(CX + math.cos(a) * 318, CY + math.sin(a) * 318,
                    CX + math.cos(a + .03) * 318, CY + math.sin(a + .03) * 318, .35, C)
        return cv.render(boost=self.boost)
