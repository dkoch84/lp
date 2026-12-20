#!/usr/bin/env python
"""Generate the PWA icons from the release disc art.

PIL-only, no music-library dependency (unlike gen_release_icon.py, which reads
/mnt/share/... and can't run in CI/sandbox). Reads the already-rendered disc at
static/release-the-complexity-of-light.png and writes the stable icon filenames the
manifest points at, so the manifest never changes across releases.

    python gen_pwa_icons.py

Re-run whenever the release disc art changes; installed apps pick up the new
icons on their next service-worker refresh.
"""
import os

from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, 'static', 'release-the-complexity-of-light.png')
ICONS = os.path.join(HERE, 'static', 'icons')

# Matches the shell background (style.css `body{background:#111}`), so the
# opaque icons blend into the app chrome and the splash screen.
BG = (17, 17, 17, 255)

# Android's maskable safe zone is the centre 80% (the platform may clip the
# outer 10% to a circle/squircle). Scale the disc to sit inside it.
MASKABLE_SAFE = 0.8


def _resample():
    # Pillow moved the enum to Image.Resampling in 9.1; fall back for older.
    return getattr(Image, 'Resampling', Image).LANCZOS


def _fit(src, size):
    """Downscale the disc to a square `size`, preserving aspect + transparency."""
    return src.resize((size, size), _resample())


def _on_opaque(disc, size, scale=1.0):
    """Composite the disc, scaled by `scale`, centred on an opaque #111 square.

    Used for maskable (safe-zone inset) and Apple (iOS ignores transparency)."""
    canvas = Image.new('RGBA', (size, size), BG)
    inner = max(1, round(size * scale))
    scaled = disc.resize((inner, inner), _resample())
    off = (size - inner) // 2
    canvas.alpha_composite(scaled, (off, off))
    return canvas


def main():
    os.makedirs(ICONS, exist_ok=True)
    disc = Image.open(SRC).convert('RGBA')

    outputs = [
        # "any" icons keep the disc's transparency.
        ('icon-192.png', _fit(disc, 192)),
        ('icon-512.png', _fit(disc, 512)),
        # Maskable: opaque bg, disc inset into the safe zone.
        ('icon-maskable-512.png', _on_opaque(disc, 512, MASKABLE_SAFE)),
        # Apple touch icon: opaque bg (iOS drops alpha to black otherwise).
        ('apple-touch-icon.png', _on_opaque(disc, 180)),
    ]
    for name, img in outputs:
        path = os.path.join(ICONS, name)
        img.save(path)
        print(f'wrote {path} ({img.width}x{img.height})')


if __name__ == '__main__':
    main()
