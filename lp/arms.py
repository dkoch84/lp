"""The tonearms: what reads the record on the kiosk's screen.

An arm is drawn once, as a few sprites at twice their size, and from then on
only moved: the GPU turns the swinging ones about their pivot and slides the
linear one along its rail. Drawing them afresh for every pixel of needle
travel would stop the record for a moment every few seconds on a small board.

The swinging arms have one length and one pivot, like a real one, so the
needle crosses the record on an arc. ``groove`` has no arm at all: a light
sits in the groove and trails off behind. ``line`` is the thin line the kiosk
always had and is drawn by lp.display itself.

Everything is measured in record radii, so an arm fits any screen. Sprites
are alpha-blended surfaces; lp.display turns them into textures and
``picture`` composes them in software for the web page's previews.
"""
import functools
import math
import threading
from dataclasses import dataclass

import numpy as np
import pygame
from pygame import Vector2, Vector3

from lp import scene
from lpcore.vinyl.catalog import INNER_GROOVE, OUTER_GROOVE

DETAIL = 2                 # sprite pixels per screen pixel: turning stays sharp
SOFT = 4                   # blurs are done this much smaller: they look the same

PIVOT = Vector2(1.0, -0.74)          # from the record's centre
LENGTH = 1.13
TRAIL = math.radians(150)            # of the groove light
HEAD = -60                           # where the light sits, degrees

# (edge, body, highlight)
CHROME = ((70, 74, 80), (176, 181, 188), (250, 252, 255))
STEEL = ((96, 99, 104), (190, 193, 197), (240, 241, 243))
IRON = ((60, 62, 66), (140, 143, 148), (205, 207, 210))
BLACK = ((10, 10, 12), (38, 39, 43), (105, 108, 115))
BRASS = ((96, 66, 24), (196, 152, 78), (255, 232, 170))
WOOD = ((50, 26, 14), (112, 62, 34), (176, 112, 66))
WHITE = (255, 255, 255)
IVORY = (246, 244, 238)
INK = (28, 28, 31)

# Arms that wear a colour from the cover.
COLOURED = {'carbon', 'accent', 'laser', 'groove'}
PLAIN_ACCENT = (200, 200, 200)


def _mix(a, b, t):
    return tuple(int(x + (y - x) * t) for x, y in zip(a, b))


def _shade(color, f):
    return tuple(int(min(max(x * f, 0), 255)) for x in color)


def _tones(color):
    return _shade(color, .55), color, _mix(color, WHITE, .5)


def accent_color(pal, ground=None):
    """A colour from the cover that shows against ``ground``, an rgb. None for
    the groove light, which lies on the record and not on the background."""
    def distance(rgb):
        a, b = (scene.to_oklab(np.array([c], float))[0] for c in (rgb, ground))
        return float(((a - b) ** 2).sum()) ** .5
    found = []
    first = pal.accent if pal.accent.chroma > .03 else pal.hero
    for tone in (first, pal.hero, pal.second):
        rgb = tuple(int(c) for c in tone.rgb())
        rgb = _shade(rgb, max(200 / max(*rgb, 1), 1))       # bright enough to glow
        if ground is None or distance(rgb) >= .2:
            return rgb
        found.append(rgb)
    # The background already is the cover's colour: keep the hue, go light or dark.
    return max((_mix(found[0], WHITE, .75), _shade(found[0], .25)), key=distance)


# --- drawing ----------------------------------------------------------------------

class _Pen:
    """Draws in record radii onto a sprite whose ``anchor`` is the origin."""

    def __init__(self, radius, left, top, right, bottom):
        self.unit = radius * DETAIL
        self.origin = Vector2(-left, -top)
        size = (max(int(math.ceil((right - left) * self.unit)), 1),
                max(int(math.ceil((bottom - top) * self.unit)), 1))
        self.surf = pygame.Surface(size, pygame.SRCALPHA)

    def at(self, p):
        return (Vector2(p) + self.origin) * self.unit

    def stroke(self, path, width, color, end_width=None, shift=(0, 0)):
        """A round-ended line through ``path``, tapering to ``end_width``."""
        end_width = width if end_width is None else end_width
        pts = [self.at(Vector2(p) + Vector2(shift)) for p in path]
        total = sum(a.distance_to(b) for a, b in zip(pts, pts[1:])) or 1
        run = 0
        for a, b in zip(pts, pts[1:]):
            length = a.distance_to(b)
            w0 = width + (end_width - width) * run / total
            run += length
            w1 = width + (end_width - width) * run / total
            if length:
                across = Vector2(a.y - b.y, b.x - a.x) / length * self.unit / 2
                pygame.draw.polygon(self.surf, color, (a + across * w0, b + across * w1,
                                                       b - across * w1, a - across * w0))
            pygame.draw.circle(self.surf, color, a, w0 * self.unit / 2)
            pygame.draw.circle(self.surf, color, b, w1 * self.unit / 2)

    def dot(self, p, diameter, color):
        pygame.draw.circle(self.surf, color, self.at(p), diameter * self.unit / 2)

    def bar(self, a, b, width, color):
        """A square-ended flat bar."""
        a, b = self.at(a), self.at(b)
        across = Vector2(a.y - b.y, b.x - a.x).normalize() * width * self.unit / 2
        pygame.draw.polygon(self.surf, color, (a + across, b + across, b - across, a - across))

    def tube(self, path, width, tones, end_width=None):
        """A round tube: a dark edge, its body, a highlight up and left."""
        edge, body, light = tones
        taper = (end_width or width) / width
        self.stroke(path, width, edge, width * taper)
        for part, color, shift in ((.72, body, (-.07, -.05)), (.22, light, (-.2, -.08))):
            self.stroke(path, width * part, color, width * part * taper,
                        (shift[0] * width, shift[1] * width))

    def cylinder(self, a, b, width, tones):
        """A square-ended cylinder lying along a-b, lit from the upper left."""
        edge, body, light = (Vector3(c) for c in tones)
        a, b = self.at(a), self.at(b)
        across = Vector2(a.y - b.y, b.x - a.x).normalize() * width * self.unit / 2
        if across.x > 0 or (across.x == 0 and across.y > 0):
            across = -across
        n = max(int(width * self.unit), 2)
        for i in range(n):
            t = i / (n - 1) * 2 - 1
            lit = max(0, 1 - abs(t - .35) * 1.15)
            color = edge.lerp(body, min(lit * 1.6, 1)).lerp(light, max(0, lit - .72) / .28)
            pygame.draw.line(self.surf, [int(c) for c in color], a + across * t, b + across * t, 2)

    def dome(self, p, radius, tones):
        edge, body, light = (Vector3(c) for c in tones)
        centre, n = self.at(p), max(int(radius * self.unit), 1)
        for i in range(n, 0, -1):
            t = i / n
            color = body.lerp(edge, t ** 3) if t > .45 else light.lerp(body, t / .45)
            nudge = -radius * .22 * (1 - t) * self.unit
            pygame.draw.circle(self.surf, [int(c) for c in color], centre + Vector2(nudge, nudge), i)

    def ring(self, p, radius, color):
        pygame.draw.circle(self.surf, color, self.at(p), radius * self.unit, DETAIL)


def _blur(surf, radius):
    """A wide blur, cheaply: shrink, blur, grow."""
    w, h = surf.get_size()
    small = pygame.transform.smoothscale(surf, (max(w // SOFT, 1), max(h // SOFT, 1)))
    small = pygame.transform.gaussian_blur(small, max(round(radius / SOFT), 1))
    return pygame.transform.smoothscale(small, (w, h))


@dataclass(frozen=True)
class Sprite:
    surface: object
    anchor: tuple          # in sprite pixels: the point it is placed and turned by
    moves: bool            # with the needle; False for the base and the rail
    shift: tuple = (0, 0)  # in screen pixels: shadows fall the same way at any angle
    glow: bool = False     # light: added to what is below, not laid over it


def _sprites(pen, moves, radius, cast=(.022, .03, .02, 150)):
    """The drawing and, below it, the shadow it casts."""
    surf = pen.surf
    anchor = tuple(pen.origin * radius * DETAIL)
    dx, dy, soft, strength = cast
    dark = surf.copy()
    dark.fill((0, 0, 0, strength), special_flags=pygame.BLEND_RGBA_MULT)
    dark = _blur(dark, soft * radius * DETAIL)
    return (Sprite(dark, anchor, moves, (dx * radius, dy * radius)), Sprite(surf, anchor, moves))


def _curve(points, n=60):
    """A Bezier curve through any number of control points."""
    out = []
    for i in range(n + 1):
        q = [Vector2(p) for p in points]
        while len(q) > 1:
            q = [a.lerp(b, i / n) for a, b in zip(q, q[1:])]
        out.append(q[0])
    return out


def _head(pen, tip, along, width, length, tones, cartridge):
    """The headshell, its front over the needle, with screws and finger lift."""
    back = tip - along * length
    side = Vector2(along.y, -along.x)
    pen.bar(back + along * length * .28, tip + along * width * .12, width, cartridge)
    pen.cylinder(back, tip - along * length * .12, width * .82, tones)
    pen.stroke([back + along * length * .55 + side * width * .4,
                back + along * length * .62 + side * width * 1.25], width * .14, tones[1])
    for k in (.45, .68):
        pen.dot(back + along * length * k, width * .2, _shade(tones[0], .7))


# --- the arms ----------------------------------------------------------------------
# Swinging arms are drawn with the pivot at the origin and the needle at ``tip``,
# where it is halfway through an album; turning them from there keeps the light
# on the metal about right.

def _base(radius, size, tones, cap):
    m = size * 1.6
    pen = _Pen(radius, -m, -m, m, m)
    pen.dome((0, 0), size, tones)
    pen.ring((0, 0), size * .74, _shade(tones[0], .8))
    pen.dome((0, 0), size * .42, cap)
    return _sprites(pen, False, radius)


def _swing_pen(radius, tip):
    """Room for an arm with its counterweight, whichever way it leans."""
    m = .3
    return _Pen(radius, min(tip.x, 0) - m, -m, max(tip.x, 0) + m, tip.y + m)


def _straight(radius, tip, tube, base, weight, shell, cartridge, width=.034, band=None):
    along = tip.normalize()
    neck = tip - along * .19
    pen = _swing_pen(radius, tip)
    pen.cylinder(-along * .1, -along * .2, .12, weight)
    if band:
        pen.cylinder(-along * .115, -along * .15, .123, _tones(band))
    pen.tube([-along * .11, neck + along * .02], width, tube)
    pen.dome((0, 0), .048, tube)
    _head(pen, tip, along, .075, .19, shell, cartridge)
    if band:
        pen.cylinder(neck - along * .06, neck - along * .012, width * 1.4, _tones(band))
    return _base(radius, .115, base, tube) + _sprites(pen, True, radius)


def _aluminium(radius, tip, accent):
    return _straight(radius, tip, STEEL, IRON, BLACK, STEEL, (24, 24, 27))


def _carbon(radius, tip, accent):
    return _straight(radius, tip, BLACK, BLACK, BLACK, BLACK, (18, 18, 20), .04, accent)


def _s_curve(radius, tip, accent):
    along, length = tip.normalize(), tip.length()
    head = along.rotate(20)                 # the shell is angled in to the groove
    neck = tip - head * .2
    side = Vector2(-along.y, along.x)
    side = side if side.x > 0 else -side
    pen = _swing_pen(radius, tip)
    pen.cylinder(-along * .1, -along * .205, .13, CHROME)
    pen.cylinder(-along * .1, -along * .12, .135, BLACK)
    pen.tube([-along * .12, (0, 0)], .036, CHROME)
    pen.tube(_curve([(0, 0), along * length * .3, along * length * .42 + side * .02,
                     along * length * .52 + side * .22, neck - head * .28, neck]), .036, CHROME)
    pen.dome((0, 0), .055, CHROME)
    pen.cylinder(neck - head * .035, neck, .05, CHROME)
    _head(pen, tip, head, .085, .2, BLACK, (30, 30, 33))
    return _base(radius, .13, STEEL, CHROME) + _sprites(pen, True, radius)


def _walnut(radius, tip, accent):
    along = tip.normalize()
    side = Vector2(-along.y, along.x)
    pen = _swing_pen(radius, tip)
    pen.cylinder(-along * .09, -along * .2, .115, BRASS)
    pen.tube([-along * .1, tip - along * .1], .072, WOOD, .04)
    for q, w in ((-.012, .0034), (.008, .0028), (.018, .0022)):       # the grain
        pen.stroke([side * q, tip - along * .12 + side * q * .55], w, (84, 44, 24))
    pen.dome((0, 0), .042, BRASS)
    pen.cylinder(tip - along * .15, tip - along * .125, .05, BRASS)
    _head(pen, tip, along, .066, .13, WOOD, BRASS[1])
    return _base(radius, .12, BRASS, BRASS) + _sprites(pen, True, radius)


def _flat_shape(radius, tip, color):
    pen = _swing_pen(radius, tip)
    pen.stroke([(0, 0), tip], .05, color, .026)
    for p, outer, hole in (((0, 0), .2, .075), (tip, .076, .03)):
        pen.dot(p, outer, color)
        pen.dot(p, hole, INK)
    return _sprites(pen, True, radius, (.012, .018, .014, 120))


def _flat(radius, tip, accent):
    return _flat_shape(radius, tip, IVORY)


def _accent(radius, tip, accent):
    return _flat_shape(radius, tip, accent)


def _laser(radius, tip, accent):
    lamp = _base(radius, .07, BLACK, BLACK)
    glow = _swing_pen(radius, tip)
    glow.stroke([(0, 0), tip], .05, (*accent, 90))
    glow.dot(tip, .2, (*accent, 170))
    halo = _blur(glow.surf, .03 * radius * DETAIL)
    pen = _swing_pen(radius, tip)
    pen.stroke([(0, 0), tip], .019, accent)                  # reads on a pale panel
    pen.stroke([(0, 0), tip], .008, _mix(accent, WHITE, .8))
    pen.dot(tip, .06, accent)
    pen.dot(tip, .036, WHITE)
    pen.dot((0, 0), .03, _mix(accent, WHITE, .8))
    anchor = tuple(pen.origin * radius * DETAIL)
    return lamp + (Sprite(halo, anchor, True), Sprite(pen.surf, anchor, True))


def _linear(radius, tip, accent):
    """Anchored above the record's centre; the carriage slides by needle radius."""
    rail = _Pen(radius, .1, -.15, 1.25, .15)
    rail.cylinder((.22, 0), (1.1, 0), .05, STEEL)
    for x in (.22, 1.1):
        rail.dome((x, 0), .036, BLACK)
    pen = _Pen(radius, -.2, -.15, .2, 1.1)
    for x in (-.026, .026):
        pen.cylinder((x, 0), (x, .91), .02, STEEL)
    pen.cylinder((-.085, 0), (.085, 0), .1, BLACK)
    _head(pen, Vector2(0, 1), Vector2(0, 1), .085, .15, BLACK, INK)
    return _sprites(rail, False, radius) + _sprites(pen, True, radius)


def _groove(radius, tip, accent, r=None):
    """The light's trail for a groove of radius ``r``: a thin bright line that
    narrows and fades, the glow it throws on the record, and the light itself.
    Anchored at the record's centre. Drawn at screen size: it is only ever
    scaled a little (see Arm.refit)."""
    r = (needle_radius(.5) if r is None else r) * radius
    pad = int(radius * .12) + 2
    n = int(math.ceil(r)) + pad
    x, y = np.meshgrid(np.arange(-n, n + 1, dtype=np.float32),
                       np.arange(-n, pad + int(r * .1), dtype=np.float32), indexing='ij')
    off = np.abs(np.hypot(x, y) - r)
    behind = (math.radians(HEAD) - np.arctan2(y, x)) % (2 * math.pi)
    left = 1 - behind / TRAIL                       # 1 at the light, 0 at the tail
    left[left < 0] = 0

    def line(width, color):
        surf = pygame.Surface(x.shape, pygame.SRCALPHA)
        half = width * radius * (.35 + .65 * left) / 2
        cover = np.clip(half - off + .33, 0, 1)
        # The edge fades in colour as well as alpha, which keeps the line fine
        # and, blurred, the haze close to it.
        pygame.surfarray.blit_array(
            surf, (cover[..., None] * np.array(color, np.float32)).astype(np.uint8))
        pygame.surfarray.pixels_alpha(surf)[:] = (255 * left * cover).astype(np.uint8)
        return surf

    haze = pygame.transform.gaussian_blur(line(.05, accent), max(int(.02 * radius), 1))
    centre = (n, n)
    pen = _Pen(radius, -.1, -.1, .1, .1)
    pen.dot((0, 0), .045, WHITE)
    return (Sprite(haze, centre, True, glow=True),
            Sprite(line(.012, _mix(accent, WHITE, .65)), centre, True),
            *_sprites(pen, True, radius, (.008, .01, .015, 150)))


_DRAW = {'aluminium': _aluminium, 's-curve': _s_curve, 'carbon': _carbon, 'walnut': _walnut,
         'linear': _linear, 'flat': _flat, 'accent': _accent, 'laser': _laser, 'groove': _groove}


# --- moving them --------------------------------------------------------------------

def needle_radius(frac):
    """Of the groove being played, in record radii."""
    return OUTER_GROOVE - min(max(frac, 0.0), 1.0) * (OUTER_GROOVE - INNER_GROOVE)


def _needle(frac):
    """The needle of a swinging arm: where its arc crosses the groove, down
    the right of the record. In record radii from the centre."""
    r, d = needle_radius(frac), PIVOT.length()
    angle = (math.atan2(PIVOT.y, PIVOT.x)
             + math.acos((d * d + r * r - LENGTH * LENGTH) / (2 * d * r)))
    return Vector2(math.cos(angle), math.sin(angle)) * r


def _lean(frac):
    v = _needle(frac) - PIVOT
    return math.degrees(math.atan2(v.y, v.x))


class Arm:
    """One arm at one size. ``poses`` says where its sprites go."""

    def __init__(self, kind, radius, accent=PLAIN_ACCENT, frac=.5):
        self.kind = kind
        self.radius = radius
        self.accent = accent
        self._drawn_for = needle_radius(frac)
        self._next = None           # (groove radius, [sprites once drawn], thread)
        if kind == 'groove':
            self.sprites = _groove(radius, None, accent, self._drawn_for)
        else:
            self.sprites = _DRAW[kind](radius, _needle(.5) - PIVOT, accent)

    def refit(self, frac, wait=True):
        """Redraw what merely moving cannot keep right; True when ``sprites``
        changed. Only the groove light needs it: its trail is scaled to follow
        the needle in, and drawn again once that changes its width by 3%.

        That takes a small board half a second, so with ``wait`` False it is
        done on a thread while the old trail is stretched a little further.
        A jump too far to stretch is drawn at once all the same."""
        if self.kind != 'groove':
            return False
        r = needle_radius(frac)
        if self._next and not self._next[2].is_alive():
            drawn_for, done, _ = self._next
            self._next = None
            if done and abs(r / drawn_for - 1) < abs(r / self._drawn_for - 1):
                self._drawn_for, self.sprites = drawn_for, done[0]
                return True
        off = abs(r / self._drawn_for - 1)
        if off < .03:
            return False
        if wait or off > .15:
            self._next = None
            self._drawn_for = r
            self.sprites = _groove(self.radius, None, self.accent, r)
            return True
        if self._next is None:
            done = []
            thread = threading.Thread(
                target=lambda: done.append(_groove(self.radius, None, self.accent, r)),
                name='groove-light', daemon=True)
            self._next = (r, done, thread)
            thread.start()
        return False

    def poses(self, centre, frac):
        """[(sprite index, x, y, degrees clockwise, scale)]: the sprite's
        anchor goes to x, y, and it is turned and scaled about that."""
        c, R = Vector2(centre), self.radius
        unit = 1 / DETAIL
        if self.kind == 'groove':
            r = needle_radius(frac)
            at = c + Vector2(r * R, 0).rotate(HEAD)
            fit = r / self._drawn_for
            return [(0, c.x, c.y, 0, fit), (1, c.x, c.y, 0, fit)] + [
                (i, at.x + s.shift[0], at.y + s.shift[1], 0, unit)
                for i, s in enumerate(self.sprites) if i > 1]
        if self.kind == 'linear':
            home, turn = c + Vector2(0, -1) * R, 0
            at = home + Vector2(needle_radius(frac) * R, 0)
        else:
            home = at = c + PIVOT * R
            turn = _lean(frac) - _lean(.5)
        return [(i, (at if s.moves else home).x + s.shift[0], (at if s.moves else home).y + s.shift[1],
                 turn if s.moves else 0, unit) for i, s in enumerate(self.sprites)]


def blit(arm, target, centre, frac):
    """Compose the arm onto a Surface, without a renderer."""
    arm.refit(frac)
    for i, x, y, turn, scale in arm.poses(centre, frac):
        s = arm.sprites[i]
        w, h = s.surface.get_size()
        turned = pygame.transform.rotozoom(s.surface, -turn, scale)
        # rotozoom turns about the middle and grows the surface to fit.
        off = (Vector2(w / 2, h / 2) - Vector2(s.anchor)).rotate(turn) * scale
        rect = turned.get_rect(center=(x + off.x, y + off.y))
        if s.glow:
            light = pygame.Surface(turned.get_size())
            light.blit(turned, (0, 0))
            target.blit(light, rect, special_flags=pygame.BLEND_RGB_ADD)
        else:
            target.blit(turned, rect)


@functools.lru_cache(maxsize=64)
def picture(kind, accent=PLAIN_ACCENT, size=200):
    """A preview for the web page: the arm on a plain black record. PNG bytes."""
    import io
    k = 2                                           # for smooth record edges
    surf = pygame.Surface((size * k, size * k), pygame.SRCALPHA)
    radius = size * .55
    c = Vector2(size * .3, size * .62)
    pygame.draw.circle(surf, (16, 16, 16), c * k, radius * k)
    for i in range(14):
        pygame.draw.circle(surf, (31, 31, 31), c * k, radius * k * (.4 + .04 * i), k)
    pygame.draw.circle(surf, (205, 205, 205), c * k, radius * k * .3)
    pygame.draw.circle(surf, (16, 16, 16), c * k, radius * k * .05)
    surf = pygame.transform.smoothscale(surf, (size, size))
    if kind == 'line':
        from lp.display import arm_surface, tonearm_points
        drawn, at = arm_surface(*tonearm_points(c.x, c.y, radius, .35))
        surf.blit(drawn, at)
    else:
        blit(Arm(kind, radius, accent), surf, c, .35)
    out = io.BytesIO()
    pygame.image.save(surf, out, 'arm.png')
    return out.getvalue()
