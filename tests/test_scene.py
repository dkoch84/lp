"""Tests for lp.scene: the layouts, backgrounds and fonts around the record.

The properties that matter from across a room: the words can be read over any
cover, nothing runs off the screen or under the record, and the look the kiosk
always had is untouched by all of this.

    .venv/bin/python -m pytest tests/test_scene.py
"""
import itertools
import os
import sys

import numpy as np
import pytest

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')

import pygame

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lp import scene
from lp.shot import headless_display
from lpcore.vinyl.catalog import SCREEN_BACKGROUNDS, SCREEN_FONTS, SCREEN_LAYOUTS
from lpcore.vinyl.settings import VinylSettings

LONG = "No More Stories Are Told Today I'm Sorry They Washed Away No More Stories"
COMBOS = list(itertools.product(SCREEN_LAYOUTS, SCREEN_BACKGROUNDS, SCREEN_FONTS))


def _status(**changes):
    return {'playing': True, 'artist': 'Children of Nova', 'album': 'The Complexity of Light',
            'track_title': 'We Collide', 'track_number': 6, 'total_tracks': 6, 'date': '2009',
            'progress': {'album_duration': 600.0, 'elapsed': 300.0,
                         'track_boundaries': [0.0, 200.0, 400.0]}, **changes}


def _cover(kind):
    a = np.zeros((120, 120, 3), np.uint8)
    if kind == 'white':
        a[:] = 255
    elif kind == 'grey':
        a[:] = np.linspace(0, 255, 120, dtype=np.uint8)[:, None, None]
    elif kind == 'yellow':
        a[:] = (255, 240, 40)
    elif kind == 'split':
        a[:60], a[60:] = (20, 60, 220), (250, 120, 20)
    elif kind == 'noise':
        a[:] = np.random.default_rng(1).integers(0, 256, a.shape)
    surf = pygame.Surface((120, 120), 0, 24)
    pygame.surfarray.blit_array(surf, a)
    return surf


@pytest.fixture(scope='module', autouse=True)
def _pygame():
    pygame.init()


@pytest.mark.parametrize('kind', SCREEN_BACKGROUNDS)
@pytest.mark.parametrize('cover', ['white', 'black', 'grey', 'yellow', 'split', 'noise', None])
def test_words_are_readable_over_any_cover(kind, cover):
    surf = _cover(cover) if cover else None
    for panel in ((22, 22, 22), (0, 0, 0), (240, 240, 240), (120, 120, 120)):
        a, inks = scene.background(kind, surf, scene.cover_palette(surf), 840, 1080, True, panel)
        luma = scene.to_linear(a) @ scene._LUMA
        for ink in (inks.ink, inks.album, inks.dim):
            for end in (float(luma.min()), float(luma.max())):
                assert scene.contrast(ink, end) >= scene.MIN_CONTRAST, (kind, cover, panel, ink)


def test_the_palette_finds_both_colours_and_does_not_wander():
    cover = _cover('split')
    pal = scene.cover_palette(cover)
    assert pal == scene.cover_palette(cover)
    r, _, b = pal.ground.rgb()
    assert b > r, 'the cooler colour goes behind'
    r, _, b = pal.accent.rgb()
    assert r > b, 'the warmer one stands out'


@pytest.mark.parametrize('size', [(1920, 1080), (1280, 720), (1024, 768), (3840, 2160)])
@pytest.mark.parametrize('layout', SCREEN_LAYOUTS)
def test_nothing_leaves_the_screen_or_runs_into_the_record(layout, size):
    w, h = size
    fonts = scene.Fonts()
    inks = scene.Inks((255,) * 3, (255,) * 3, (255,) * 3)
    for face, changes in itertools.product(SCREEN_FONTS, (
            {}, {'album': LONG, 'artist': LONG, 'track_title': LONG}, {'date': ''},
            {'album': 'Aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'})):
        status = _status(**changes)
        spot = scene.place(layout, face, fonts, inks, status, w, h)
        record = pygame.Rect(0, 0, 2 * spot.radius, 2 * spot.radius)
        record.center = spot.centre
        assert pygame.Rect(0, 0, w, h).contains(record), (face, record)
        boxes = []
        for word in spot.words + scene.track_words(spot, face, fonts, inks, status):
            tw = word.font.size(word.text)[0]
            x = word.x - tw if word.right else word.x
            box = pygame.Rect(x, word.baseline - int(word.font.get_ascent() * .7), tw,
                              int(word.font.get_ascent() * .7))
            assert 0 <= box.left and box.right <= w and box.top >= 0 and box.bottom <= h, (
                face, word.slot, box)
            assert not box.colliderect(record), (face, word.slot)
            assert box.collidelist(boxes) < 0, (face, word.slot, 'overlaps another word')
            boxes.append(box)


def test_words_a_font_cannot_spell_use_the_system_font():
    fonts = scene.Fonts()
    ours = fonts.get('LeagueGothic', 40, 'Mew')
    assert fonts.get('LeagueGothic', 40, '\u6b8b\u97ff') is not ours
    assert fonts.get('LeagueGothic', 40, 'Mew') is ours


def test_every_font_file_ships_with_its_licence():
    for face in scene.FACES.values():
        for name, _ in (face.artist, face.album, face.strong, face.meta):
            assert name is None or os.path.isfile(os.path.join(scene.FONT_DIR, f'{name}.ttf')), name
    licences = [f for f in os.listdir(scene.FONT_DIR) if f.startswith('OFL-')]
    assert len(licences) == 8


@pytest.fixture(scope='module')
def rig(tmp_path_factory):
    art = str(tmp_path_factory.mktemp('scene') / 'cover.png')
    pygame.image.save(_cover('split'), art)
    settings = VinylSettings()
    return headless_display(640, 360, settings, art, '/music/album'), settings


@pytest.mark.parametrize('layout,background,font', COMBOS)
def test_every_combination_draws(rig, layout, background, font):
    display, settings = rig
    settings.update(layout=layout, background=background, font=font)
    display._render_playing(_status())
    surf = display.renderer.to_surface()
    assert len(np.unique(pygame.surfarray.array3d(surf).reshape(-1, 3), axis=0)) > 200


def test_the_backdrop_is_built_once_while_a_record_plays(rig, monkeypatch):
    display, settings = rig
    settings.update(layout='side', background='tint', font='figtree')
    display._render_playing(_status())
    monkeypatch.setattr(scene, 'backdrop', lambda *a, **k: pytest.fail('rebuilt'))
    display._render_playing(_status(track_title='Arcaedion', track_number=2))
    with pytest.raises(pytest.fail.Exception):
        display._render_playing(_status(album='Impossible Landscape'))


def test_a_missing_cover_still_draws(rig):
    display, settings = rig
    art, display.player._art_path = display.player._art_path, None
    try:
        for layout, background in itertools.product(SCREEN_LAYOUTS, SCREEN_BACKGROUNDS):
            settings.update(layout=layout, background=background, font='outfit')
            display._render_playing(_status())
    finally:
        display.player._art_path = art


def test_a_greyscale_cover_loads(tmp_path):
    grey = pygame.Surface((50, 50), 0, 8)
    grey.set_palette([(i, i, i) for i in range(256)])
    path = str(tmp_path / 'grey.png')
    pygame.image.save(grey, path)
    assert scene.load_cover(path).get_bitsize() == 24
    assert scene.load_cover(str(tmp_path / 'gone.png')) is None


def test_defaults_are_the_look_the_kiosk_always_had(rig):
    display, settings = rig
    d = VinylSettings()
    settings.update(layout=d.layout, background=d.background, font=d.font)
    assert not display.has_scene


def test_every_font_spells_everyday_names_itself():
    fonts = scene.Fonts()
    for face in scene.FACES.values():
        for name, _ in (face.artist, face.album, face.strong, face.meta):
            if name:
                for text in ("Sigur R\u00f3s & Bj\u00f6rk: \u00c1g\u00e6tis, 'n' (Vol. 2) No. 5/12!",
                             'It\u2019s \u201cquoted\u201d\u2026 caf\u00e9'):
                    assert fonts.get(name, 32, text) is fonts.get(name, 32), (name, text)
