"""Tests for lp.arms, the tonearms.

    .venv/bin/python -m pytest tests/test_arms.py
"""
import os
import sys

import numpy as np
import pytest

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')
os.environ.setdefault('SDL_AUDIODRIVER', 'dummy')

import pygame

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lp import arms, scene
from lp.shot import headless_display
from lpcore.vinyl.catalog import INNER_GROOVE, OUTER_GROOVE, SCREEN_ARMS
from lpcore.vinyl.settings import VinylSettings

DRAWN = [k for k in SCREEN_ARMS if k != 'line']
SWINGING = [k for k in DRAWN if k not in ('linear', 'groove')]
R = 100


@pytest.fixture(scope='module', autouse=True)
def _pygame():
    pygame.init()


def _status(elapsed):
    return {'playing': True, 'artist': 'A', 'album': 'B', 'track_title': 'C', 'track_number': 1,
            'total_tracks': 1, 'date': '2009',
            'progress': {'album_duration': 600.0, 'elapsed': elapsed, 'track_boundaries': [0.0]}}


def test_every_choice_is_drawn():
    assert set(DRAWN) == set(arms._DRAW)


@pytest.mark.parametrize('frac', [0, .25, .5, .75, 1])
def test_the_swinging_needle_is_on_the_groove_and_the_arm_keeps_its_length(frac):
    tip = arms._needle(frac)
    assert tip.length() == pytest.approx(OUTER_GROOVE - frac * (OUTER_GROOVE - INNER_GROOVE))
    assert (tip - arms.PIVOT).length() == pytest.approx(arms.LENGTH)


@pytest.mark.parametrize('kind', SWINGING)
@pytest.mark.parametrize('frac', [0, 1])
def test_turning_the_sprite_puts_its_tip_at_the_needle(kind, frac):
    arm = arms.Arm(kind, R)
    i, x, y, turn, _ = arm.poses((0, 0), frac)[-1]
    tip = (arms._needle(.5) - arms.PIVOT) * R
    got = pygame.Vector2(x, y) + tip.rotate(turn)
    assert got.distance_to(arms._needle(frac) * R) < .5


@pytest.mark.parametrize('kind', DRAWN)
@pytest.mark.parametrize('frac', [0, .5, 1])
def test_arms_stay_on_a_side_by_side_screen_and_off_the_label(kind, frac):
    # The panel beside the art ends 1.18 radii from the record's centre, and
    # the words above it start about 1.1 up.
    surf = pygame.Surface((400, 400), pygame.SRCALPHA)
    arm = arms.Arm(kind, R)
    arm.sprites = tuple(s for s in arm.sprites if s.shift == (0, 0))      # shadows may spill
    arms.blit(arm, surf, (200, 200), frac)
    box = pygame.mask.from_surface(surf, 100).get_bounding_rects()
    box = box[0].unionall(box[1:])
    assert box.right <= 200 + 1.19 * R, box
    assert box.top >= 200 - 1.1 * R, box
    assert surf.get_at((200, 200)).a == 0, 'the spindle stays clear'


def test_the_accent_shows_against_its_background():
    def lab(c):
        return scene.to_oklab(np.array([c], float))[0]
    for rgb in ((20, 60, 220), (250, 120, 20), (200, 200, 200), (0, 0, 0), (255, 255, 255)):
        cover = pygame.Surface((64, 64), 0, 24)
        cover.fill(rgb)
        pal = scene.cover_palette(cover)
        for ground in (rgb, (22, 22, 22), (240, 235, 220), (128, 128, 128)):
            got = arms.accent_color(pal, ground)
            assert all(isinstance(c, int) and 0 <= c <= 255 for c in got)
            assert np.linalg.norm(lab(got) - lab(ground)) >= .15, (rgb, ground, got)


@pytest.fixture(scope='module')
def rig(tmp_path_factory):
    art = str(tmp_path_factory.mktemp('arms') / 'cover.png')
    cover = pygame.Surface((80, 80), 0, 24)
    cover.fill((30, 90, 200))
    cover.fill((240, 140, 40), (0, 0, 80, 40))
    pygame.image.save(cover, art)
    settings = VinylSettings()
    return headless_display(640, 360, settings, art, '/music/album'), settings


def _pixels(display, elapsed):
    display._render_playing(_status(elapsed))
    display.renderer.present()
    return pygame.surfarray.array3d(display.renderer.to_surface()).astype(int)


@pytest.mark.parametrize('layout', ['side', 'fade', 'sleeve'])
@pytest.mark.parametrize('kind', list(SCREEN_ARMS))
def test_every_arm_draws_and_moves_in_every_layout(rig, kind, layout):
    display, settings = rig
    settings.update(layout=layout, arm=kind)
    display.draw_arm = False
    bare = _pixels(display, 0)
    display.draw_arm = True
    start, end = _pixels(display, 0), _pixels(display, 600)
    assert (np.abs(start - bare).sum(2) > 30).sum() > 20
    assert (np.abs(start - end).sum(2) > 30).sum() > 20


def test_an_arm_is_drawn_once_and_then_only_moved(rig, monkeypatch):
    display, settings = rig
    settings.update(layout='sleeve', arm='walnut')
    _pixels(display, 0)
    monkeypatch.setattr(arms, 'Arm', lambda *a: pytest.fail('drawn again'))
    for elapsed in (100, 300, 600):
        _pixels(display, elapsed)


def test_the_groove_light_is_redrawn_without_stopping_the_record():
    arm = arms.Arm('groove', R, frac=.2)
    old = arm.sprites
    assert not arm.refit(.21, wait=False) and arm._next is None, 'close enough as it is'
    assert not arm.refit(.27, wait=False) and arm.sprites is old, 'stretched meanwhile'
    arm._next[2].join()
    assert arm.refit(.27, wait=False) and arm.sprites is not old
    assert arm.poses((0, 0), .27)[0][4] == pytest.approx(1)
    assert arm.refit(.9, wait=False), 'too far to stretch: drawn at once'
    assert arm.poses((0, 0), .9)[0][4] == pytest.approx(1)


def test_the_groove_light_is_redrawn_rarely_and_stays_on_the_groove():
    arm = arms.Arm('groove', R)
    redrawn = 0
    for k in range(2001):
        redrawn += arm.refit(k / 2000)
        r = arms.needle_radius(k / 2000)
        assert abs(arm.poses((0, 0), k / 2000)[0][4] - 1) < .03
        _, x, y, _, _ = arm.poses((0, 0), k / 2000)[-1]
        assert pygame.Vector2(x, y).length() == pytest.approx(r * R)
    assert 10 < redrawn < 45, 'a few dozen times an album, not for every pixel'


@pytest.mark.parametrize('kind', DRAWN)
def test_the_video_layer_puts_back_exactly_what_the_kiosk_shows(rig, kind):
    display, settings = rig
    settings.update(layout='side', arm=kind)
    shown = _pixels(display, 200)
    display.draw_arm = False
    _pixels(display, 200)
    frame = display.renderer.to_surface()
    display.draw_arm = True
    layer = display.arm_layer(_status(200), frame.get_rect())
    frame.blit(layer, (0, 0))
    error = np.abs(pygame.surfarray.array3d(frame).astype(int) - shown)
    if kind == 'groove':        # added light has no exact alpha-blended twin
        assert (error.max(2) > 30).mean() < .003
    else:
        assert error.max() <= 6


@pytest.mark.parametrize('kind', DRAWN)
@pytest.mark.parametrize('elapsed', [0, 300, 600])
def test_no_arm_crosses_the_sleeve(rig, kind, elapsed):
    # The groove light's trail reaches round to where the sleeve lies on the
    # record, most of all at the start of an album.
    display, settings = rig
    settings.update(layout='sleeve', arm=kind)
    display.draw_arm = False
    bare = _pixels(display, elapsed).astype(int)
    display.draw_arm = True
    shown = _pixels(display, elapsed).astype(int)
    _, at, over = display._scene[3]
    solid = pygame.Surface(display.renderer.to_surface().get_size(), pygame.SRCALPHA)
    solid.blit(over, at)
    sleeve = pygame.surfarray.array_alpha(solid) == 255
    assert sleeve.any()
    assert np.abs(shown - bare)[sleeve].max() == 0
    layer = display.arm_layer(_status(elapsed), solid.get_rect())
    assert pygame.surfarray.array_alpha(layer)[sleeve].max() == 0, 'nor in a video'
