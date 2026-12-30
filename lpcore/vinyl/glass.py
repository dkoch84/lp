"""Clear vinyl: a body you can see through, and the light on its grooves.

The body turns with the record and is nearly nothing: a faint grey, thicker at
the rim, over whatever the screen has behind it. What makes it look like a
record is the light, and that does not turn. A groove is a mirror bent round the
disc, so a lamp shows in it as a fan on either side of the middle, breaking into
colour along its edges.

``light_fans`` is for any see-through record: the clear style here, and the
pressed-vinyl packs, whose shaders draw the same body (pressed/common.wgsl).
"""
import numpy as np
import pygame

from lpcore.vinyl.catalog import LABEL_RADIUS

BODY = 0.28                 # opacity; under about 0.15 it passes for black vinyl

# The lamps: direction in degrees, half width of the fan, brightness, colour.
_LAMPS = ((-68, 0.105, 0.62, 0.55), (-24, 0.07, 0.20, 0.80), (-112, 0.16, 0.16, 0.40))
_FAR_SIDE = 0.72            # how bright a fan is across the middle from its lamp


def _polar(size):
    y, x = np.mgrid[0:2 * size, 0:2 * size].astype(np.float32)
    dx, dy = (x - size + 0.5) / size, (y - size + 0.5) / size
    return dx, dy, np.hypot(dx, dy), np.arctan2(dy, dx)


def _step(a, b, x):
    t = np.clip((x - a) / (b - a), 0, 1)
    return t * t * (3 - 2 * t)


def _music(r):
    """1 where there are grooves; the lead-in and run-out are smooth."""
    return _step(0.35, 0.36, r) * (1 - _step(0.955, 0.965, r))


def _grooves(r, seed, count):
    """No two grooves catch the light quite alike."""
    lines = np.random.default_rng(seed).normal(0, 1, count)
    lines = np.convolve(lines, np.ones(3) / 3, 'same').astype(np.float32)
    return np.interp(np.clip(r, 0, 1) * (count - 1), np.arange(count), lines).astype(np.float32)


def _line(r, at, width):
    return np.exp(-((r - at) / width) ** 2)


def _surface(rgb, alpha):
    h, w = alpha.shape
    rgba = np.empty((h, w, 4), np.uint8)
    rgba[..., :3] = np.clip(rgb, 0, 255)
    rgba[..., 3] = np.clip(alpha * 255 + 0.5, 0, 255)
    return pygame.image.frombuffer(rgba.tobytes(), (w, h), 'RGBA').copy()


def clear_body(size):
    """The clear disc without its light, ``size`` pixels in radius."""
    _dx, _dy, r, _a = _polar(size)
    music = _music(r)
    alpha = BODY * (1 + 0.10 * _grooves(r, 3, 4096) * music) * (0.65 + 0.35 * music)
    edge = _line(r, 0.985, 0.012)               # you look through more vinyl here
    alpha = np.clip(alpha + edge * 0.28, 0, 1)
    ridges = np.clip(0.6 * (_line(r, 0.9965, 0.0022) + 0.35 * _line(r, 0.968, 0.002)
                            + 0.25 * _line(r, 0.352, 0.002)), 0, 1)
    rgb = (np.array([188, 204, 210], np.float32) * (1 - edge[..., None])
           + np.array([120, 150, 156], np.float32) * edge[..., None])
    total = alpha + ridges * (1 - alpha)
    rgb = (rgb * (alpha * (1 - ridges))[..., None] + 255 * ridges[..., None]) / np.maximum(total, 1e-4)[..., None]
    return _surface(rgb, total * np.clip((1 - r) * size + 0.5, 0, 1))


def light_fans(size, strength=1.0, label=LABEL_RADIUS):
    """The light on the record, to draw over it without turning. ``label`` is
    the radius of the middle it stays off, which is paper; 0 for none."""
    dx, dy, r, a = _polar(size)
    music, lines = _music(r), _grooves(r, 8, 2048)
    out = np.zeros(r.shape + (3,), np.float32)
    along = 0.45 + 0.55 * np.sin(np.pi * np.clip((r - 0.25) / 0.8, 0, 1))
    for degrees, width, bright, colour in _LAMPS:
        for across, share in ((0.0, 1.0), (np.pi, _FAR_SIDE)):
            off = a - np.float32(np.radians(degrees) + across)
            u = np.abs((off + np.pi) % (2 * np.pi) - np.pi) / width
            core = np.exp(-u ** 1.7) * along * (1 + 0.22 * lines)
            # Red lies furthest out, and the colours spread towards the rim.
            for channel, at in enumerate((2.05, 1.6, 1.15)):
                fringe = np.exp(-((u - at - 0.5 * (r - 0.6)) / 0.42) ** 2)
                out[..., channel] += bright * share * music * (
                    core + colour * 0.42 * fringe * (0.6 + 0.4 * r) * (1 + 0.3 * lines))
    out += (0.05 * np.clip(1 - np.hypot(dx + 0.35, dy + 0.55) / 1.1, 0, 1))[..., None]
    main = np.float32(np.radians(_LAMPS[0][0]))
    rim = _line(r, 0.992, 0.004) * (0.12 + 0.6 * np.clip(np.cos(a - main), 0, 1) ** 6
                                    + 0.3 * np.clip(-np.cos(a - main), 0, 1) ** 10)
    out += rim[..., None]
    out *= (strength * np.clip((1 - r) * size + 0.5, 0, 1))[..., None]
    if label:
        out *= np.clip((r - label) * size + 0.5, 0, 1)[..., None]
    alpha = np.clip(out.max(-1), 0, 1)
    return _surface(out / np.maximum(out.max(-1), 1e-4)[..., None] * 255, alpha)
