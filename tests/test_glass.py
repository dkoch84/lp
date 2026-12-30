"""Tests for clear vinyl (lpcore.vinyl.glass): you can see through it, its light
is in the overlay that does not turn, and the pressed packs share both.

    .venv/bin/python -m pytest tests/test_glass.py
"""
import os
import re
import sys

import pytest

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')

import numpy as np
import pygame

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lpcore.vinyl import glass, pressed
from lpcore.vinyl.render import VinylRenderer
from lpcore.vinyl.settings import VinylSettings

R = 200


def _record(style, **settings):
    pygame.init()
    r = VinylRenderer(VinylSettings(style=style, label='label-cream', label_text='none', **settings))
    body = r.build_record(R, [], 100, album_path='/a')
    return (pygame.surfarray.array_alpha(body),
            pygame.surfarray.array_alpha(r.build_shine_overlay(R, r.get_vinyl_style('/a'))))


def test_clear_vinyl_is_see_through_and_its_label_is_not():
    alpha, _light = _record('clear')
    assert 40 < alpha[R + int(R * 0.6), R] < 110
    assert alpha[R + int(R * 0.15), R] == 255
    assert alpha[0, 0] == 0


def test_the_body_looks_the_same_at_every_angle_so_no_light_turns_with_it():
    body = pygame.surfarray.array3d(glass.clear_body(R)).astype(int)
    assert np.abs(body - np.rot90(body)).max() <= 1


def test_the_light_stays_off_a_paper_label_but_not_a_picture_disc():
    _alpha, light = _record('clear')
    assert light[R - 20:R + 20, R - 20:R + 20].max() == 0 and light.max() > 100
    _alpha, light = _record('pattern-pressed-cloudy-iceberg')
    assert light[R - 20:R + 20, R - 20:R + 20].max() > 0


def test_brightness_dims_the_light():
    assert _record('clear', brightness=40)[1].max() < _record('clear')[1].max() * 0.5


@pytest.mark.parametrize('style, see_through', [
    ('pressed-splatter-confetti', True), ('pressed-core-iris', True), ('pressed-core-eclipse', False)])
def test_a_pressed_style_is_see_through_where_its_vinyl_is_clear(style, see_through):
    alpha, _light = _record(style)
    turns = np.linspace(0, 2 * np.pi, 360)          # right round, since a drop may lie anywhere
    rim = alpha[(R + 0.9 * R * np.cos(turns)).astype(int), (R + 0.9 * R * np.sin(turns)).astype(int)]
    assert (np.median(rim) < 130) == see_through


def test_the_shaders_clear_vinyl_is_as_clear_as_the_clear_style():
    said = re.search(r'CLEAR_ALPHA = ([\d.]+);', pressed.shader_source('cloudy')).group(1)
    assert float(said) == glass.BODY
