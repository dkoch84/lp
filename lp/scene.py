"""The kiosk's screen around the record: layout, background and font.

Three independent choices, each a VinylSettings field, so they are saved and
kept per album exactly like a vinyl style:

  layout      where the cover, the words and the record go
  background  what is behind the record, coloured from the album's own cover
  font        the typeface of the words

PRESETS names a few combinations that were designed together; everything else
may be mixed freely.

Everything here is numpy arithmetic on small arrays and plain pygame surfaces:
no renderer, no window. A backdrop is built once per album (and look) and then
drawn as one texture, so a frame costs what it always did. Backgrounds are
computed at 1/12 size and scaled up with a smooth spline, which is what makes
a blur this wide affordable on an ARM board.

Arrays are indexed [x, y, channel], the way pygame.surfarray has them. Colour
decisions are made in OKLCH, where equal lightness looks equally light in every
hue: a blue cover and a yellow one come out equally dark behind the words.
"""
import functools
import math
import os
from dataclasses import dataclass

import numpy as np
import pygame

from lpcore.vinyl.catalog import SCREEN_BACKGROUNDS, SCREEN_FONTS

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fonts')

PANEL_BG = (22, 22, 22)     # the panel beside the art when no colour is chosen

# Combinations designed together, offered as one tap each in the web UI.
PRESETS = {
    'original': ('Original', 'side', 'plain', 'classic'),
    'tint': ('Tint', 'side', 'tint', 'figtree'),
    'afterglow': ('Afterglow', 'side', 'afterglow', 'bricolage'),
    'glass': ('Glass', 'side', 'glass', 'space'),
    'bleed': ('Bleed', 'fade', 'tint', 'instrument'),
    'paper': ('Paper', 'side', 'paper', 'fraunces'),
    'block': ('Block', 'side', 'block', 'league'),
    'sleeve': ('Sleeve', 'sleeve', 'afterglow', 'outfit'),
}

# Words must reach this contrast against the lightest and darkest parts of the
# background behind them (WCAG's bar for body text).
MIN_CONTRAST = 4.5


# --- colour -----------------------------------------------------------------

_LMS = np.array([[.4122214708, .5363325363, .0514459929],
                 [.2119034982, .6806995451, .1073969566],
                 [.0883024619, .2817188376, .6299787005]])
_LAB = np.array([[.2104542553, .7936177850, -.0040720468],
                 [1.9779984951, -2.4285922050, .4505937099],
                 [.0259040371, .7827717662, -.8086757660]])
_LMS_INV, _LAB_INV = np.linalg.inv(_LMS), np.linalg.inv(_LAB)
_LUMA = np.array([.2126, .7152, .0722])


def to_linear(rgb):
    c = np.asarray(rgb, dtype=np.float64) / 255.0
    return np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)


def from_linear(c):
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= .0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - .055) * 255.0


def to_oklab(rgb):
    return np.cbrt(to_linear(rgb) @ _LMS.T) @ _LAB.T


def to_lch(rgb):
    lightness, a, b = to_oklab(rgb)
    return float(lightness), math.hypot(a, b), math.atan2(b, a)


def lch(lightness, chroma, hue):
    """An OKLCH colour as an rgb tuple, with chroma lowered until it exists."""
    while True:
        lab = np.array([lightness, chroma * math.cos(hue), chroma * math.sin(hue)])
        c = (lab @ _LAB_INV.T) ** 3 @ _LMS_INV.T
        if chroma < .002 or (c.min() >= -.002 and c.max() <= 1.002):
            return tuple(int(round(v)) for v in from_linear(c))
        chroma *= .95


def parse_color(value, fallback):
    """'#rrggbb' as an (r, g, b) tuple; anything else ('auto') is ``fallback``."""
    if isinstance(value, str) and len(value) == 7 and value[0] == '#':
        try:
            return tuple(int(value[i:i + 2], 16) for i in (1, 3, 5))
        except ValueError:
            pass
    return fallback


def luminance(rgb):
    return float(to_linear(rgb) @ _LUMA)


def contrast(a, b):
    """WCAG contrast between two colours, or a colour and a luminance."""
    la, lb = (v if isinstance(v, float) else luminance(v) for v in (a, b))
    return (max(la, lb) + .05) / (min(la, lb) + .05)


def readable(rgb, darkest, lightest, ratio=MIN_CONTRAST):
    """``rgb`` moved towards white or black, keeping its hue, until it reads
    against everything between the two background luminances. Where even white
    or black cannot, the better of the two is returned."""
    def worst(c):
        return min(contrast(c, darkest), contrast(c, lightest))
    if worst(rgb) >= ratio:
        return tuple(rgb)
    white, black = (255, 255, 255), (0, 0, 0)
    end = white if worst(white) >= worst(black) else black
    start, chroma, hue = to_lch(rgb)
    goal = 1.0 if end is white else 0.0
    for step in range(1, 20):
        t = step / 20.0
        c = lch(start + (goal - start) * t, chroma * (1 - t), hue)
        if worst(c) >= ratio:
            return c
    return end


# --- what colours a cover is made of ----------------------------------------

@dataclass(frozen=True)
class Tone:
    weight: float        # share of the cover, 0..1
    light: float         # OKLCH
    chroma: float
    hue: float

    def rgb(self):
        return lch(self.light, self.chroma, self.hue)


@dataclass(frozen=True)
class Palette:
    hero: Tone           # the colour the eye goes to
    second: Tone         # the strongest colour of a clearly different hue
    light: Tone          # the lightest colour, for paper
    ground: Tone         # hero or second, whichever is cooler: sits behind
    accent: Tone         # the other one: stands out


def _hue_distance(a, b):
    d = abs(a - b) % (2 * math.pi)
    return min(d, 2 * math.pi - d)


def _tones(pixels, count=16, rounds=10):
    """k-means in OKLab, seeded farthest-point first so it is deterministic."""
    lab = to_oklab(pixels.reshape(-1, 3))
    centres = [lab.mean(0)]
    near = ((lab - centres[0]) ** 2).sum(1)
    while len(centres) < count and near.max() > 1e-4:
        centres.append(lab[near.argmax()])
        near = np.minimum(near, ((lab - centres[-1]) ** 2).sum(1))
    centres = np.array(centres)
    for _ in range(rounds):
        owner = ((lab[:, None] - centres[None]) ** 2).sum(2).argmin(1)
        for i in range(len(centres)):
            mine = owner == i
            if mine.any():
                centres[i] = lab[mine].mean(0)
    owner = ((lab[:, None] - centres[None]) ** 2).sum(2).argmin(1)
    share = np.bincount(owner, minlength=len(centres)) / len(lab)
    return [Tone(float(w), float(c[0]), math.hypot(c[1], c[2]), math.atan2(c[2], c[1]))
            for w, c in zip(share, centres) if w > 0]


def palette_of(pixels):
    """The Palette of an [x, y, 3] array of cover pixels."""
    tones = _tones(pixels)
    vivid = [t for t in tones if t.weight > .012 and .25 < t.light < .93] or tones

    def pull(t):
        return t.chroma * t.weight ** .35
    hero = max(vivid, key=pull)
    others = [t for t in vivid if t.chroma > .045 and _hue_distance(t.hue, hero.hue) > .9]
    second = max(others, key=pull) if others else hero
    light = max(tones, key=lambda t: t.light - (.3 if t.weight < .01 else 0)
                + 1.5 * min(t.chroma, .07))
    cool = sorted((hero, second), key=lambda t: -math.cos(t.hue - math.radians(250)))
    return Palette(hero, second, light, cool[0], cool[1])


NO_COVER = Palette(*[Tone(1.0, .5, .03, math.radians(250))] * 2,
                   Tone(1.0, .95, .01, math.radians(90)),
                   *[Tone(1.0, .5, .03, math.radians(250))] * 2)


def load_cover(path):
    """The cover as a plain 24-bit surface, or None. Greyscale and indexed
    covers come out of SDL_image with 8 bits, which smoothscale refuses."""
    if not path:
        return None
    try:
        img = pygame.image.load(path)
        surf = pygame.Surface(img.get_size(), 0, 24)
        surf.blit(img, (0, 0))
        return surf
    except Exception:
        return None


def cover_palette(cover):
    if cover is None:
        return NO_COVER
    return palette_of(pygame.surfarray.array3d(pygame.transform.smoothscale(cover, (96, 96))))


# --- small arrays: blur and scale up ----------------------------------------

CELL = 12       # backgrounds are computed at one value per CELL x CELL pixels


@functools.lru_cache(maxsize=16)
def _blur_matrix(n, sigma):
    """n x n gaussian blur that repeats the edge, as a matrix."""
    reach = int(3 * sigma) + 1
    m = np.zeros((n, n), np.float32)
    for k in range(-reach, reach + 1):
        np.add.at(m, (np.arange(n), np.clip(np.arange(n) + k, 0, n - 1)),
                  math.exp(-k * k / (2 * sigma * sigma)))
    return m / m.sum(1, keepdims=True)


@functools.lru_cache(maxsize=8)
def _grow_matrix(n, size):
    """size x n cubic B-spline interpolation: smooth, with no cell pattern."""
    at = (np.arange(size) + .5) * n / size - .5
    base = np.floor(at).astype(int)
    f = at - base
    weights = ((1 - f) ** 3 / 6, (3 * f ** 3 - 6 * f ** 2 + 4) / 6,
               (-3 * f ** 3 + 3 * f ** 2 + 3 * f + 1) / 6, f ** 3 / 6)
    m = np.zeros((size, n), np.float32)
    for k, w in enumerate(weights):
        np.add.at(m, (np.arange(size), np.clip(base + k - 1, 0, n - 1)), w)
    return m


def _apply(mx, my, a):
    """mx along x, my along y, for an [x, y, c] array."""
    a = np.asarray(a, np.float32)
    out = np.tensordot(mx, a, (1, 0))
    return np.tensordot(out, my, (1, 1)).transpose(0, 2, 1)


def _blur(a, sigma):
    """Blur a small array by ``sigma`` full-size pixels."""
    s = max(sigma / CELL, .3)
    return _apply(_blur_matrix(a.shape[0], s), _blur_matrix(a.shape[1], s), a)


def _grow(a, w, h):
    return _apply(_grow_matrix(a.shape[0], w), _grow_matrix(a.shape[1], h), a)


def _small(cover, w, h, flip=False):
    """The cover filling w x h (cropped, not stretched) at 1/CELL size."""
    cw, ch = cover.get_size()
    s = max(w / cw, h / ch)
    part = pygame.Rect(0, 0, max(1, min(cw, round(w / s))), max(1, min(ch, round(h / s))))
    part.center = (cw // 2, ch // 2)
    img = pygame.transform.smoothscale(cover.subsurface(part), _cells(w, h))
    if flip:
        img = pygame.transform.flip(img, True, False)
    return pygame.surfarray.array3d(img).astype(np.float32)


def _cells(w, h):
    return max(4, round(w / CELL)), max(4, round(h / CELL))


def _gradient(w, h, top, bottom):
    """Top to bottom, leaning slightly to the right, mixed in linear light."""
    nx, ny = _cells(w, h)
    x, y = np.mgrid[0:nx, 0:ny].astype(np.float32)
    t = .17 * x / max(nx - 1, 1) + .98 * y / max(ny - 1, 1)
    t = (t / t.max())[..., None]
    a, b = to_linear(top), to_linear(bottom)
    return from_linear(a + (b - a) * t).astype(np.float32)


# --- backgrounds --------------------------------------------------------------
# Each returns (small [x, y, 3] array, ink, album, dim): the picture at 1/CELL
# size and the colours of the words before `readable` has checked them.

def _bg_plain(cover, pal, w, h, flip, panel):
    nx, ny = _cells(w, h)
    a = np.empty((nx, ny, 3), np.float32)
    a[:] = panel
    if luminance(panel) > .3:
        return a, (28, 28, 28), (60, 60, 60), (95, 95, 95)
    return a, (235, 235, 235), (205, 205, 205), (150, 150, 150)


def _bg_tint(cover, pal, w, h, flip, panel):
    g, acc = pal.ground, pal.accent
    c = min(g.chroma, .075)
    return (_gradient(w, h, lch(.30, c, g.hue), lch(.17, c * .75, g.hue)),
            lch(.97, min(c, .012), g.hue), lch(.84, min(acc.chroma, .13), acc.hue),
            lch(.74, min(c, .035), g.hue))


def _bg_afterglow(cover, pal, w, h, flip, panel):
    """The cover blurred until only its colours are left. Pixels vote by how
    colourful they are: a plain blur averages opposite hues, and all the white
    and black in a cover, into brown. Where a region has no colour to offer,
    the cover's overall colour fills in."""
    if cover is None:
        return _bg_tint(cover, pal, w, h, flip, panel)
    px = _small(cover, w, h, flip)
    light = to_linear(px)
    lab = to_oklab(px)
    chroma = np.hypot(lab[..., 1], lab[..., 2])
    vote = (np.clip(chroma - .035, 0, .2) ** 1.6
            * np.clip(lab[..., 0] / .4, 0, 1) ** 2 + 1e-6)[..., None]
    overall = (light * vote).sum((0, 1)) / vote.sum()
    fill = vote.mean() * .35
    sigma = .14 * min(w, h)
    a = (_blur(light * vote, sigma) + fill * overall) / (_blur(vote, sigma) + fill)
    # Same brightness for every cover, with a little of its own light and shade.
    a *= .045 / np.maximum(a @ _LUMA, 1e-4)[..., None]
    shade = _blur((light @ _LUMA)[..., None], sigma)
    a *= .7 + .6 * shade / max(float(shade.max()), 1e-4)
    return from_linear(a).astype(np.float32), (255, 255, 255), (236, 236, 236), (205, 205, 205)


def _bg_glass(cover, pal, w, h, flip, panel):
    """The cover carries on behind a sheet of dark glass in its own tint."""
    if cover is None:
        return _bg_tint(cover, pal, w, h, flip, panel)
    behind = _blur(_small(cover, w, h, flip), 34 * h / 1080.0)
    g = pal.ground
    tint = np.array(lch(.20, min(g.chroma, .06), g.hue), np.float32)
    a = behind * .34 + tint * .66
    luma = np.maximum(a @ _LUMA.astype(np.float32), 1.0)[..., None]
    a *= np.minimum(1.0, 104.0 / luma)
    return a, (255, 255, 255), (238, 238, 238), (220, 220, 220)


def _bg_paper(cover, pal, w, h, flip, panel):
    p, g, hero = pal.light, pal.ground, pal.hero
    c = min(p.chroma, .06)
    if pal.hero.chroma > .03:
        c = max(c, .018)
    return (_gradient(w, h, lch(.945, c, p.hue), lch(.885, c * 1.1, p.hue)),
            lch(.24, min(g.chroma, .05), g.hue), lch(.50, min(hero.chroma, .17), hero.hue),
            lch(.48, min(g.chroma, .03), g.hue))


def _bg_block(cover, pal, w, h, flip, panel):
    t = pal.second if pal.second.chroma > .09 else pal.hero
    c = lch(min(max(t.light, .46), .80), t.chroma * 1.25, t.hue)
    nx, ny = _cells(w, h)
    a = np.empty((nx, ny, 3), np.float32)
    a[:] = c
    ink = max((255, 255, 255), lch(.17, min(t.chroma, .03), t.hue), key=lambda k: contrast(k, c))
    return a, ink, ink, ink


_BACKGROUNDS = {'plain': _bg_plain, 'tint': _bg_tint, 'afterglow': _bg_afterglow,
                'glass': _bg_glass, 'paper': _bg_paper, 'block': _bg_block}
assert set(_BACKGROUNDS) == set(SCREEN_BACKGROUNDS)


@dataclass(frozen=True)
class Inks:
    ink: tuple           # artist and track title
    album: tuple
    dim: tuple           # year, track number


def background(kind, cover, pal, w, h, flip=False, panel=PANEL_BG):
    """(small array, Inks) for a w x h area."""
    a, ink, album, dim = _BACKGROUNDS[kind](cover, pal, w, h, flip, panel)
    luma = to_linear(a) @ _LUMA
    lo, hi = float(luma.min()), float(luma.max())
    return a, Inks(*(readable(c, lo, hi) for c in (ink, album, dim)))


def swatch(kind, cover, pal, panel=PANEL_BG):
    """A background as a few colours, for the web UI's little previews:
    {'stops': [top, bottom], 'ink', 'album'} as #rrggbb."""
    a, inks = background(kind, cover, pal, 420, 540, True, panel)
    third = max(1, a.shape[1] // 3)

    def hexed(c):
        return '#' + ''.join(f'{int(min(max(v, 0), 255)):02x}' for v in c)
    return {'stops': [hexed(a[:, :third].mean((0, 1))), hexed(a[:, -third:].mean((0, 1)))],
            'ink': hexed(inks.ink), 'album': hexed(inks.album)}


# --- fonts ----------------------------------------------------------------------

@dataclass(frozen=True)
class Face:
    """One typeface's files, sizes and line positions, all in pixels on a
    1080-line screen. ``lines`` are the baselines of artist, album and track."""
    artist: tuple        # (file, size)
    album: tuple
    strong: tuple        # track title
    meta: tuple          # track number, year
    lines: tuple = (116, 174, 256)
    upper: bool = False  # artist and album in capitals
    sleeve: float = 1.0  # artist and album size in the sleeve layout


FACES = {
    # None: the system's sans, what the kiosk has always used.
    'classic': Face((None, 46), (None, 36), (None, 30), (None, 30), (110, 168, 252)),
    'figtree': Face(('Figtree-700', 54), ('Figtree-500', 40), ('Figtree-600', 32),
                    ('Figtree-500', 32), (114, 172, 256)),
    'bricolage': Face(('BricolageGrotesque-700', 62), ('BricolageGrotesque-400', 40),
                      ('BricolageGrotesque-600', 32), ('BricolageGrotesque-400', 32),
                      (118, 176, 256), sleeve=.95),
    'space': Face(('SpaceGrotesk-700', 56), ('SpaceGrotesk-400', 38), ('SpaceGrotesk-600', 31),
                  ('SpaceGrotesk-400', 31)),
    'outfit': Face(('Outfit-600', 58), ('Outfit-400', 38), ('Outfit-600', 32), ('Outfit-400', 32)),
    'instrument': Face(('InstrumentSerif-Regular', 82), ('InstrumentSerif-Italic', 54),
                       ('InstrumentSerif-Regular', 40), ('InstrumentSerif-Regular', 40),
                       (122, 186, 264), sleeve=.86),
    'fraunces': Face(('Fraunces-600', 60), ('Fraunces-Italic-450', 42), ('Fraunces-600', 32),
                     ('Fraunces-400', 32), (116, 176, 256), sleeve=.95),
    'league': Face(('LeagueGothic', 132), ('LeagueGothic', 62), ('Archivo-800', 30),
                   ('Archivo-500', 30), (150, 222, 290), upper=True, sleeve=.66),
}
assert set(FACES) == set(SCREEN_FONTS)


class Fonts:
    """Opens the shipped faces, falling back to the system sans for a file
    that is missing and for words a face has no glyphs for."""

    def __init__(self):
        self._open = {}
        self._known = {}

    def get(self, name, size, text=''):
        size = max(int(round(size)), 6)
        font = self._load(name, size)
        if name is not None and not all(self._has(name, c) for c in set(text)):
            font = self._load(None, size)
        return font

    def _has(self, name, char):
        """Whether a face can draw ``char``. SDL draws its "missing" box for
        what it cannot and reports nothing, so compare with that box."""
        key = (name, char)
        if key not in self._known:
            def picture(c):
                surf = self._load(name, 32).render(c, True, (255, 255, 255))
                return surf.get_size(), pygame.image.tobytes(surf, 'RGBA')
            self._known[key] = char.isspace() or picture(char) != picture('\ufffe')
        return self._known[key]

    def _load(self, name, size):
        key = (name, size)
        if key not in self._open:
            path = os.path.join(FONT_DIR, f'{name}.ttf') if name else None
            if path and os.path.isfile(path):
                self._open[key] = pygame.font.Font(path, size)
            else:
                self._open[key] = pygame.font.SysFont('sans', size)
        return self._open[key]


# --- layout -----------------------------------------------------------------------

@dataclass(frozen=True)
class Word:
    """One piece of text: where its baseline starts (or ends, when ``right``)."""
    slot: str
    text: str
    font: object
    color: tuple
    x: int
    baseline: int
    right: bool = False


@dataclass(frozen=True)
class Place:
    """Where things go for one layout at one screen size."""
    cover: pygame.Rect
    panel: pygame.Rect       # the area the background is built for
    centre: tuple            # of the record
    radius: int
    words: tuple             # static words (artist, album, year)
    track: tuple             # the track line: (x, baseline, width)
    scale: float             # of the type, 1.0 on a 1920 x 1080 screen
    stacked: bool = False    # sleeve: track title right aligned, its number below


def fit_text(font, text, max_w):
    """`text`, tail-ellipsized until it renders within `max_w` px.

    Song titles are the one metadata field here that regularly outruns the
    panel, and the kiosk is read from across a room, so a title that slides off
    the edge is worse than one that visibly stops. Binary search rather than a
    character-at-a-time walk: proportional fonts make width non-linear in
    length, but it is monotonic, which is all bisection needs.
    """
    if not text:
        return text
    if max_w <= 0:
        return ''
    if font.size(text)[0] <= max_w:
        return text

    ellipsis = '…'
    if font.size(ellipsis)[0] > max_w:
        return ''

    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.size(text[:mid] + ellipsis)[0] <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis


def _shrink(fonts, name, size, text, width, floor):
    """The font at ``size``, or as small as ``floor`` x size, to fit the text."""
    font = fonts.get(name, size, text)
    have = font.size(text)[0]
    if have > width:
        font = fonts.get(name, max(size * floor, math.floor(size * width / have)), text)
        while font.size(text)[0] > width and font.get_height() > size * floor:
            smaller = fonts.get(name, font.point_size - 1, text)
            if smaller.point_size < size * floor:
                break
            font = smaller
    return font


def _wrap_two(font, text, width):
    """The text on one line, or two: broken at the last space that fits."""
    if font.size(text)[0] <= width:
        return [text]
    words = text.split(' ')
    first = len(words)
    while first > 1 and font.size(' '.join(words[:first]))[0] > width:
        first -= 1
    if first == len(words) or font.size(words[0])[0] > width:
        return [fit_text(font, text, width)]
    return [' '.join(words[:first]), fit_text(font, ' '.join(words[first:]), width)]


def art_width(width, height):
    return min(int(height), int(width * .56))


def place(layout, face_id, fonts, inks, status, width, height):
    """Lay the screen out for one album. The track title is left to the
    caller, since it is the one thing that changes while the record plays."""
    face = FACES[face_id]
    artist, album = status.get('artist') or '', status.get('album') or ''
    if face.upper:
        artist, album = artist.upper(), album.upper()
    date = status.get('date') or ''
    year = date[:4]
    words = []

    if layout == 'sleeve':
        s = min(width / 1920.0, height / 1080.0)
        ox, oy = (width - 1920 * s) / 2, (height - 1080 * s) / 2
        side = int(820 * s)
        cover = pygame.Rect(int(ox + 184 * s), int(oy + 64 * s), side, side)
        radius = max(int(392 * s), 1)
        centre = (int(cover.right + 340 * s), cover.centery)
        left, right = cover.left, centre[0] + radius
        row1, row2 = int(oy + 975 * s), int(oy + 1030 * s)
        half = int((right - left) * .6)
        f = _shrink(fonts, face.artist[0], face.artist[1] * face.sleeve * s, artist, half, .6)
        words.append(Word('artist', fit_text(f, artist, half), f, inks.ink, left, row1))
        f = _shrink(fonts, face.album[0], min(face.album[1] * face.sleeve, 44) * s, album, half, .7)
        words.append(Word('album', fit_text(f, album, half), f, inks.album, left, row2))
        f = fonts.get(face.meta[0], face.meta[1] * s, year)
        if year:
            words.append(Word('year', year, f, inks.dim, right, row2, True))
        return Place(cover, pygame.Rect(0, 0, width, height), centre, radius, tuple(words),
                     (right, row1, int((right - left) * .36)), s, True)

    aw = art_width(width, height)
    pw = width - aw
    s = min(height / 1080.0, pw / 845.0)
    pad = int(67 * s)
    x, inner = aw + pad, max(pw - 2 * pad, 1)
    b1, b2, b3 = (int(v * s) for v in face.lines)
    f = _shrink(fonts, face.artist[0], face.artist[1] * s, artist, inner, .55)
    words.append(Word('artist', fit_text(f, artist, inner), f, inks.ink, x, b1))
    f = _shrink(fonts, face.album[0], face.album[1] * s, album, inner, .72)
    lines = _wrap_two(f, album, inner)
    for i, text in enumerate(lines):
        words.append(Word(f'album{i}', text, f, inks.album, x, b2 + i * int(f.get_height() * .98)))
    if len(lines) > 1:
        b3 = max(b3, words[-1].baseline + int(66 * s))
    f = fonts.get(face.meta[0], face.meta[1] * s, year)
    year_w = f.size(year)[0] if year else 0
    if year:
        words.append(Word('year', year, f, inks.dim, x + inner, b3, True))
    top, bottom = b3 + int(44 * s), height - int(37 * s)
    radius = max(min(inner // 2, (bottom - top) // 2), 1)
    cy = min(top + int(13 * s) + radius, bottom - radius)
    return Place(pygame.Rect(0, 0, aw, height), pygame.Rect(aw, 0, pw, height),
                 (aw + pw // 2, cy), radius, tuple(words),
                 (x, b3, inner - year_w - (int(24 * s) if year else 0)), s)


def track_words(spot, face_id, fonts, inks, status):
    """The track number and title, as Words."""
    title = status.get('track_title')
    if not title:
        return ()
    face = FACES[face_id]
    x, base, width = spot.track
    s = spot.scale
    number, total = status.get('track_number') or 0, status.get('total_tracks') or 0
    count = f'{number}/{total}' if number and total else ''
    if spot.stacked:
        f = _shrink(fonts, face.strong[0], face.strong[1] * 1.3 * s, title, width, .7)
        words = [Word('title', fit_text(f, title, width), f, inks.ink, x, base, True)]
        if count:
            f = fonts.get(face.meta[0], face.meta[1] * s, count)
            year = (status.get('date') or '')[:4]
            gap = f.size(year)[0] + int(28 * s) if year else 0
            words.append(Word('count', count, f, inks.dim, x - gap, base + int(55 * s), True))
        return tuple(words)
    words = []
    if count:
        f = fonts.get(face.meta[0], face.meta[1] * s, count)
        words.append(Word('count', count, f, inks.dim, x, base))
        step = f.size(count)[0] + int(22 * s)
        x, width = x + step, width - step
    f = fonts.get(face.strong[0], face.strong[1] * s, title)
    words.append(Word('title', fit_text(f, title, width), f, inks.ink, x, base))
    return tuple(words)


# --- the backdrop: everything that holds still while the record spins ---------------

def _fall(d, sigma):
    """A blurred edge: 1 well inside (d < 0), 0 well outside."""
    return .5 * (1.0 - np.tanh(d / (1.25 * sigma)))


def _shade_disc(a, w, h, centre, radius, drop, sigma, strength):
    """Darken a small array under a disc, as its soft shadow would."""
    nx, ny = a.shape[:2]
    x = (np.arange(nx) + .5) * w / nx
    y = (np.arange(ny) + .5) * h / ny
    d = np.hypot(x[:, None] - centre[0], y[None, :] - centre[1] - drop) - radius
    return a * (1.0 - strength * _fall(d, sigma))[..., None].astype(np.float32)


def _shade_rect(a, w, h, rect, drop, sigma, strength):
    nx, ny = a.shape[:2]
    x = (np.arange(nx) + .5) * w / nx
    y = (np.arange(ny) + .5) * h / ny
    across = _fall(rect.left - x, sigma) * _fall(x - rect.right, sigma)
    down = _fall(rect.top + drop - y, sigma) * _fall(y - rect.bottom - drop, sigma)
    return a * (1.0 - strength * across[:, None] * down[None, :])[..., None].astype(np.float32)


def _to_pixels(a):
    """8-bit pixels with a little noise: dark gradients band badly on a TV."""
    noise = np.random.default_rng(3).random(a.shape[:2], np.float32)[..., None] * 2.4 - .7
    return np.clip(a + noise, 0, 255).astype(np.uint8)


def backdrop(layout, kind, cover, pal, spot, width, height, panel=PANEL_BG):
    """The finished screen surface without words, record or arm."""
    area = spot.panel
    s = height / 1080.0
    a, _ = background(kind, cover, pal, area.w, area.h, layout != 'sleeve', panel)
    light = kind in ('paper', 'block') or luminance(panel) > .3 and kind == 'plain'
    strength = .42 if light else .6
    centre = (spot.centre[0] - area.x, spot.centre[1] - area.y)
    edge = a[0].copy()
    a = _shade_disc(a, area.w, area.h, centre, spot.radius, 16 * s, 34 * s, strength)
    if layout == 'sleeve':
        a = _shade_rect(a, area.w, area.h, spot.cover, 14 * s, 26 * s, strength)
    full = _grow(a, area.w, area.h)
    if kind == 'glass' and layout == 'side':
        full[:max(1, round(2 * s))] = full[:max(1, round(2 * s))] * .6 + 102    # lit edge
    surf = pygame.Surface((width, height), 0, 24)
    if layout != 'sleeve' and cover is None:
        surf.fill(tuple(int(v) for v in a[0].mean(0)), spot.cover)
    pygame.surfarray.blit_array(surf.subsurface(area), _to_pixels(full))
    if cover is None:
        return surf
    if layout != 'sleeve':
        surf.blit(pygame.transform.smoothscale(cover, spot.cover.size), spot.cover)
    if layout == 'fade':
        # The cover falls into the panel's own colour. Mixed in linear light
        # with the cover dimming first, or pale covers fog over.
        reach = max(2, int(spot.cover.w * .28))
        strip = surf.subsurface(pygame.Rect(spot.cover.right - reach, 0, reach, height))
        k = np.linspace(0, 1, reach)
        k = (k * k * (3 - 2 * k))[:, None, None]
        wall = to_linear(_grow_matrix(edge.shape[0], height) @ edge)[None]
        px = to_linear(pygame.surfarray.array3d(strip))
        pygame.surfarray.blit_array(strip, _to_pixels(from_linear(
            px * (1 - k) ** 1.6 + wall * k).astype(np.float32)))
    return surf


def sleeve_surface(cover, spot, pal):
    """The cover as a sleeve lying over the record, with the shadow it throws
    to its right. Returns (surface with alpha, topleft)."""
    side = spot.cover.w
    reach = max(2, int(side * .06))
    surf = pygame.Surface((side + reach, side), pygame.SRCALPHA)
    d = np.arange(reach, dtype=np.float32) / reach
    alpha = pygame.surfarray.pixels_alpha(surf)
    ends = np.clip(np.minimum(np.arange(side), np.arange(side)[::-1]) / reach, 0, 1)
    alpha[side:] = (170 * (1 - d)[:, None] ** 2 * ends[None] ** .5).astype(np.uint8)
    del alpha
    if cover is not None:
        surf.blit(pygame.transform.smoothscale(cover, (side, side)), (0, 0))
    else:
        surf.fill(lch(.32, min(pal.ground.chroma, .05), pal.ground.hue), (0, 0, side, side))
    return surf, spot.cover.topleft
