"""The label's outer ring, and the pictures of black and clear vinyl.

    .venv/bin/python -m pytest tests/test_label_ring.py
"""
import colorsys
import os
import sys

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')

import numpy as np
import pygame
import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lp.api import create_app
from lpcore.vinyl.catalog import INNER_GROOVE, LABEL_RADIUS, LABEL_RINGS, RING_RADIUS
from lpcore.vinyl.render import VinylRenderer
from lpcore.vinyl.ring import ring_color
from lpcore.vinyl.settings import VinylSettings
from test_api_play import _Library, _Player

SIZE = 200
BLACK = (40, 40, 40)


def _record(**settings):
    s = VinylSettings(label_text='none').update(**settings)
    return VinylRenderer(s).build_record(SIZE, [0, 60], 120, None, '/x', 'A', 'B')


def _at(surf, radius):
    return tuple(surf.get_at((SIZE + round(SIZE * radius), SIZE)))[:3]


MIDDLE = (LABEL_RADIUS + RING_RADIUS) / 2


def test_the_ring_fills_the_band_round_the_label():
    assert LABEL_RADIUS < RING_RADIUS <= INNER_GROOVE
    plain = _record(style='color-teal', label='label-red', label_ring='none')
    ringed = _record(style='color-teal', label='label-red', label_ring='label')
    assert _at(ringed, MIDDLE) != _at(plain, MIDDLE)
    for r in (0.2, RING_RADIUS + 0.02, 0.8):
        assert _at(ringed, r) == _at(plain, r), 'the label and the vinyl are left alone'


def test_the_ring_follows_the_side_it_is_told_to():
    def ring(**kw):
        return _at(_record(**kw), MIDDLE)
    a = ring(style='color-teal', label='label-red', label_ring='label')
    b = ring(style='color-teal', label='color-gold', label_ring='label')
    assert a != b
    c = ring(style='nebula-teal-marble', label='label-white', label_ring='vinyl')
    d = ring(style='nebula-crimson-marble', label='label-white', label_ring='vinyl')
    assert c != d


@pytest.mark.parametrize('style', ['picture', 'pattern-nebula-galaxy'])
def test_a_picture_disc_has_no_ring(style):
    a, b = (_record(style=style, label_ring=r) for r in ('label', 'none'))
    assert pygame.image.tobytes(a, 'RGBA') == pygame.image.tobytes(b, 'RGBA')


def _hue(rgb):
    return colorsys.rgb_to_hls(*(c / 255 for c in rgb))[0]


def test_one_colour_gets_the_one_across_the_wheel():
    red = [(200, 30, 30)]
    assert abs(_hue(ring_color(red, red, [BLACK])) - 0.5) < 0.06


def test_a_second_colour_in_the_art_is_used():
    art = [(200, 30, 30)] * 70 + [(40, 180, 60)] * 30
    assert abs(_hue(ring_color(art, art, [BLACK])) - 1 / 3) < 0.08


def test_grey_stays_grey_and_stands_out():
    for label in ((250, 250, 250), (20, 20, 20), (128, 128, 128)):
        c = ring_color([label], [label], [BLACK])
        assert max(c) - min(c) == 0
        assert min(abs(c[0] - label[0]), abs(c[0] - BLACK[0])) > 25


def test_the_setting_is_checked():
    for ring in LABEL_RINGS:
        VinylSettings().update(label_ring=ring)
    with pytest.raises(ValueError):
        VinylSettings().update(label_ring='gold')


@pytest.fixture
def client():
    return TestClient(create_app(_Player(), _Library(), '/nonexistent', settings=VinylSettings()))


def test_the_ring_is_set_over_the_api(client):
    got = client.get('/api/settings/label-text/options').json()
    assert got['ring'] == 'label' and [r['id'] for r in got['rings']] == list(LABEL_RINGS)
    assert client.post('/api/settings/label-text', json={'ring': 'vinyl'}).json()['ring'] == 'vinyl'
    assert client.get('/api/settings/label-text').json()['ring'] == 'vinyl'


@pytest.mark.parametrize('style', ['black', 'clear'])
def test_black_and_clear_have_a_picture(client, style):
    import io
    r = client.get(f'/api/vinyl/preview/{style}')
    assert r.status_code == 200 and r.headers['content-type'] == 'image/png'
    img = pygame.image.load(io.BytesIO(r.content), 'x.png')
    alpha = pygame.surfarray.array_alpha(img)
    assert alpha[0, 0] == 0
    assert alpha[300, 200] == 255 if style == 'black' else 0 < alpha[300, 200] < 200
    assert np.ptp(pygame.surfarray.array3d(img)[60:340, 60:340]) > 60, 'light on it'
    again = client.get(f'/api/vinyl/preview/{style}', headers={'if-none-match': r.headers['etag']})
    assert again.status_code == 304
