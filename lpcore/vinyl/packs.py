"""Vinyl packs: the fractal styles, in groups that can be installed or left out.

Black, clear, album art and the colours are drawn from code and always there.
Every other style is a rendered image, and those come in packs. A pack is

  * a definition, ``lpcore/vinyl/packs/<id>.json``: its name, a line about it,
    whether a new install gets it, and which ``family`` of styles it holds;
  * a folder of images, ``<cache>/<id>/<style>.png``. The pack is installed
    when that folder has images in it. There is no other record.

A pack holds a whole family, so a style shipped from lp-studio lands in the
right pack by itself. Style ids do not name the pack (``nebula-teal-marble`` is
in Marbles): saved looks and starred styles stay valid as packs come and go.

A style whose pack is not installed is left out of every list, and an album
that asks for it gets black vinyl until the pack is back.

Installing and removing is the kiosk's job (lp/packs.py). This module only
answers questions, and needs nothing but the standard library until asked
about the nebula and pressed styles, whose tables live in fractals.py and
pressed.py.
"""
import functools
import json
import os

from lpcore.vinyl import cache
from lpcore.vinyl.catalog import MANDELBROT_VARIANTS, MUNAFO_VARIANTS

PACKS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'packs')

# How a style id starts, and so which renderer draws it.
KINDS = ('mandelbrot', 'nebula', 'munafo', 'pressed')

# The nebula renderer draws three families, told apart by the variant's marker.
_NEBULA_FAMILIES = {'layers': 'smoke', 'clouds': 'clouds'}

_revision = 0


@functools.lru_cache(maxsize=1)
def definitions():
    """Every pack there is, installed or not, as dicts in display order."""
    found = []
    for name in os.listdir(PACKS_DIR):
        if name.endswith('.json'):
            with open(os.path.join(PACKS_DIR, name)) as f:
                found.append(json.load(f))
    return sorted(found, key=lambda p: p['order'])


def get(pack_id):
    """The definition with this id, or None."""
    return next((p for p in definitions() if p['id'] == pack_id), None)


# --- what is installed -------------------------------------------------------

def folder(pack_id):
    return os.path.join(cache.CACHE_ROOT, pack_id)


def images(pack_id):
    """Paths of a pack's images; empty when it is not installed."""
    try:
        names = sorted(os.listdir(folder(pack_id)))
    except OSError:
        return []
    return [os.path.join(folder(pack_id), n) for n in names
            if n.endswith('.png') and not n.startswith('.')]


@functools.lru_cache(maxsize=1)
def _installed(root):
    return frozenset(p['id'] for p in definitions() if images(p['id']))


def installed():
    """Ids of the installed packs. Remembered until refresh(), since the
    renderer asks for every record it draws."""
    return _installed(cache.CACHE_ROOT)


def is_installed(pack_id):
    return pack_id in installed()


def refresh():
    """Look at the folders again, after a pack came or went."""
    global _revision
    _installed.cache_clear()
    _revision += 1


def revision():
    """Changes with every refresh(). Anything that keeps a drawn record puts
    this in its key, so a pack coming or going redraws it."""
    return _revision


# --- which style is in which pack ----------------------------------------------

def _all_variants(kind):
    if kind == 'mandelbrot':
        return MANDELBROT_VARIANTS
    if kind == 'munafo':
        return MUNAFO_VARIANTS
    if kind == 'pressed':
        from lpcore.vinyl.pressed import PRESSED_VARIANTS
        return PRESSED_VARIANTS
    from lpcore.vinyl.fractals import NEBULA_VARIANTS
    return NEBULA_VARIANTS


def pack_of(kind, variant):
    """Id of the pack that holds this style."""
    family = variant[1] if kind == 'pressed' else kind
    if kind == 'nebula':
        family = _NEBULA_FAMILIES.get(variant[6] if len(variant) > 6 else None, 'nebula')
    return next(p['id'] for p in definitions() if p['family'] == family)


def variants(kind):
    """The installed styles of a kind, in catalog order."""
    have = installed()
    return [v for v in _all_variants(kind) if pack_of(kind, v) in have]


def image_name(kind, variant):
    """A style's own name: its image file, and its id after the kind."""
    if kind == 'mandelbrot':
        return f'{variant[4]}-{variant[5]}'
    return variant[2] if kind == 'nebula' else variant[0]


def image_path(kind, variant):
    return os.path.join(folder(pack_of(kind, variant)), f'{image_name(kind, variant)}.png')


def find(style_id):
    """(kind, variant) for the id of one fractal style, installed or not, as a
    vinyl, a picture disc (``pattern-...``) or a label. None for anything else:
    black, a colour, or a whole family."""
    if style_id.startswith('pattern-'):
        style_id = style_id[len('pattern-'):]
    for kind in KINDS:
        if style_id.startswith(kind + '-'):
            name = style_id[len(kind) + 1:]
            for v in _all_variants(kind):
                if image_name(kind, v) == name:
                    return kind, v
    return None


def pack_of_style(style_id):
    """Id of the pack a style id needs, or None when it needs none."""
    hit = find(style_id)
    return pack_of(*hit) if hit else None


def missing_pack(style_id):
    """The pack this style needs and does not have, or None."""
    pack_id = pack_of_style(style_id)
    return None if pack_id is None or is_installed(pack_id) else get(pack_id)


def style_options():
    """Every installed fractal style as {id, label, category, pack}, for
    the pickers: grouped by pack, in catalog order within one."""
    out = []
    for kind in KINDS:
        for v in variants(kind):
            name = image_name(kind, v)
            title = name.partition('-')[2] if kind == 'pressed' else name    # the pack says the rest
            out.append({'id': f'{kind}-{name}',
                        'label': v[2] if kind == 'munafo' else title.replace('-', ' ').title(),
                        'category': kind, 'pack': pack_of(kind, v)})
    order = {p['id']: p['order'] for p in definitions()}
    return sorted(out, key=lambda o: order[o['pack']])


def style_count(pack_id):
    """How many styles a pack holds, installed or not."""
    return sum(pack_of(kind, v) == pack_id for kind in KINDS for v in _all_variants(kind))
