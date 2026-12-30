"""Filesystem locations for the pre-rendered vinyl caches.

The fractal vinyl bodies/labels are expensive to generate, so they're rendered
once and cached as PNGs under ``lpcore/cache/`` (or ``$LP_CACHE_DIR``, see
``lpcore.paths``), one folder per vinyl pack. ``lpcore.vinyl.packs`` knows which
style is in which folder; ask it for an image's path.
"""
import os

from lpcore.paths import cache_dir, repo_dir

_REPO = repo_dir()

# LP_CACHE_DIR moves the whole tree (a release install shares one cache across
# releases); by default it is lpcore/cache/ in the checkout.
CACHE_ROOT = cache_dir()
JULIA_CACHE_DIR = os.path.join(CACHE_ROOT, 'julia')

# The 9000×9000 gold archives live in the sibling `bongsweat` repo. This path is
# only used by prerender_all() to regenerate the vinyl cache; at runtime, lp
# reads the downsampled snapshots from the munafo pack.
MUNAFO_SOURCE_DIR = os.path.join(os.path.dirname(_REPO), 'bongsweat', 'configs')
