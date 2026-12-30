"""The colour of the label's outer ring.

A real label reaches further than its artwork: a band of paper runs from there
to where the grooves stop. Here it takes a colour of its own, worked out from
the label or from the vinyl:

    a source with colour    the hue across the wheel from its main one, or a
                            second hue it really has, if that is far enough away
    a source without        grey

How light it is, is whatever stands out best from both the label inside it and
the vinyl outside it.
"""
import colorsys

import numpy as np

_BINS = 36
_FAR = 9                # bins, so 90 degrees: how far off a second hue must be
_ENOUGH = 0.10          # and how much of it there must be, next to the main one
_GREY = 0.07            # average colourfulness under which a source has no hue
_LIGHTNESS = (.16, .26, .36, .46, .56, .66, .76, .86)


def _lab(rgb):
    c = np.asarray(rgb, np.float64) / 255
    c = np.where(c <= .04045, c / 12.92, ((c + .055) / 1.055) ** 2.4)
    xyz = c @ np.array([[.4124, .2126, .0193], [.3576, .7152, .1192], [.1805, .0722, .9505]])
    f = xyz / (.9505, 1, 1.089)
    f = np.where(f > .008856, np.cbrt(f), 7.787 * f + 16 / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]), 200 * (f[..., 1] - f[..., 2])], -1)


def _hue(pixels):
    """(hue 0..1, colourfulness 0..1) to give the ring for these pixels; the
    colourfulness is 0 when they are grey."""
    p = np.asarray(pixels, np.float64).reshape(-1, 3) / 255
    top, low = p.max(1), p.min(1)
    chroma = top - low
    if chroma.mean() < _GREY:
        return 0.0, 0.0
    r, g, b = p.T
    safe = np.maximum(chroma, 1e-6)
    hue = np.where(top == r, ((g - b) / safe) % 6, np.where(top == g, (b - r) / safe + 2, (r - g) / safe + 4)) / 6
    weight = np.bincount((hue * _BINS).astype(int) % _BINS, chroma ** 1.5, _BINS)
    weight = (np.roll(weight, 1) + 2 * weight + np.roll(weight, -1)) / 4
    main = int(weight.argmax())
    away = np.abs((np.arange(_BINS) - main + _BINS // 2) % _BINS - _BINS // 2)
    others = np.where(away >= _FAR, weight, 0)
    second = int(others.argmax())
    vivid = float((chroma ** 2).sum() / chroma.sum())
    if others[second] >= _ENOUGH * weight[main]:
        return (second + .5) / _BINS, vivid
    return ((main + .5) / _BINS + .5) % 1, vivid


def ring_color(source, label, vinyl):
    """The ring's rgb. ``source`` is the pixels it takes its colour from;
    ``label`` and ``vinyl`` are the pixels on either side of it."""
    hue, vivid = _hue(source)
    saturation = min(.75, .30 + .6 * vivid) if vivid else 0
    sides = np.array([np.asarray(s, np.float64).reshape(-1, 3).mean(0) for s in (label, vinyl)])
    choices = [tuple(round(c * 255) for c in colorsys.hls_to_rgb(hue, light, saturation)) for light in _LIGHTNESS]
    apart = np.linalg.norm(_lab(np.array(choices))[:, None] - _lab(sides)[None], axis=-1)
    return choices[int(apart.min(1).argmax())]
