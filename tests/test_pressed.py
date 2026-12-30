"""Tests for the pressed-vinyl styles (lpcore.vinyl.pressed).

Their images are rendered on a GPU and committed. What must hold without one:
every style file names a real effect and only settings it has, checking for
stale images needs no GPU, and a missing image draws black. With one (and
requirements-render.txt), a render must match the committed image; those tests
skip otherwise.

    .venv/bin/python -m pytest tests/test_pressed.py
"""
import inspect
import os
import random
import sys

import pytest

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')

import pygame

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lpcore.vinyl import cache, packs, prerender, pressed, styles
from lpcore.vinyl.render import VinylRenderer
from lpcore.vinyl.settings import VinylSettings


def test_every_family_is_an_effect_with_a_shader_and_a_pack():
    assert set(styles.PRESSED_FAMILIES) == set(pressed.EFFECTS)
    for effect in pressed.EFFECTS:
        assert 'fn body(' in pressed.shader_source(effect) and packs.get(effect)


@pytest.mark.parametrize('variant', pressed.PRESSED_VARIANTS, ids=lambda v: v[0])
def test_a_style_uses_only_settings_its_effect_has(variant):
    name, effect, seed, params = variant
    assert name.startswith(effect + '-')
    drops = inspect.signature(pressed._drops).parameters
    ours = {k: v for k, v in params.items() if k not in drops}
    colors, nums, items = pressed.EFFECTS[effect](random.Random(seed), **ours)
    assert len(colors) == 3 and len(nums) <= 20
    assert all(len(i) == 8 for i in items)
    assert all(len(pressed._slot(c)) == 4 for c in colors)


def test_retuning_a_style_or_its_shader_makes_its_image_stale(monkeypatch):
    name, effect, seed, params = pressed.PRESSED_VARIANTS[0]
    key = prerender.style_key(pressed.render_surface, (name, effect, seed, params))
    assert prerender.style_key(pressed.render_surface, (name, effect, seed, {**params, 'mist': 0.9})) != key
    monkeypatch.setattr(pressed, 'shader_source', lambda e: 'edited')
    assert prerender.style_key(pressed.render_surface, (name, effect, seed, params)) != key


def test_the_check_never_needs_a_gpu(monkeypatch):
    def gone():
        raise AssertionError('asked for a GPU')
    monkeypatch.setattr(pressed, '_gpu', gone)
    assert prerender.main(['--check']) == 0


def test_a_missing_image_draws_black_vinyl(tmp_path, monkeypatch):
    pygame.init()
    monkeypatch.setattr(cache, 'CACHE_ROOT', str(tmp_path))
    (tmp_path / 'cloudy').mkdir()
    (tmp_path / 'cloudy' / 'other.png').write_bytes(b'x')
    packs.refresh()
    try:
        discs = []
        for style in ('pressed-cloudy-moss', 'black'):
            r = VinylRenderer(VinylSettings(style=style))
            discs.append(pygame.image.tobytes(r.build_record(60, [], 100, album_path='/a'), 'RGBA'))
        assert r is not None and discs[0] == discs[1]
    finally:
        monkeypatch.undo()
        packs.refresh()


@pytest.mark.parametrize('effect', sorted(pressed.EFFECTS))
def test_a_render_matches_the_committed_image(effect):
    pytest.importorskip('wgpu', reason='needs requirements-render.txt')
    np = pytest.importorskip('numpy')
    variant = next(v for v in pressed.PRESSED_VARIANTS if v[1] == effect)
    try:
        now = pressed.render_surface(variant, 800)
    except pressed.NoGPU as e:
        pytest.skip(str(e))
    then = pygame.image.load(packs.image_path('pressed', variant))
    a, b = (pygame.surfarray.array3d(s).astype(int) for s in (now, then))
    assert np.abs(a - b).mean() < 1.0, 'another GPU rounds differently, but not by this much'
