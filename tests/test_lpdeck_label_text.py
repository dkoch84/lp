"""Tests for lp-deck's label-text controls in the vinyl chooser: what the
controller offers, and that a change lands at the chosen scope without
disturbing the rest of the vinyl look.

    .venv/bin/python -m pytest tests/test_lpdeck_label_text.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

pytest.importorskip('PySide6', reason='lp-deck needs PySide6 (requirements-deck.txt)')

from lpcore.vinyl.catalog import LABEL_TEXT_FONTS, LABEL_TEXT_MODES
from lpdeck import db
from test_lpdeck_features import _controller, _settings
from test_smart_playlists import make_library


@pytest.fixture
def c(tmp_path):
    _settings(tmp_path)
    return _controller(make_library(tmp_path))


def _album_id(c, name='Heartless'):
    return c.con.execute("SELECT id FROM albums WHERE name=?", (name,)).fetchone()['id']


def _album_settings(c, name='Heartless'):
    return db.resolve_vinyl_settings(c.con, album_id=_album_id(c, name))


def _playing(c, monkeypatch, name='Heartless'):
    """Make `name` the now-playing album, as far as the vinyl chooser looks."""
    from lpcore.vinyl.settings import VinylSettings
    album_id = _album_id(c, name)
    monkeypatch.setattr(c, '_np_album_id', album_id)
    monkeypatch.setattr(c, 'vinyl_now', lambda: {
        'settings': VinylSettings.from_dict(db.resolve_vinyl_settings(c.con, album_id=album_id))})


def test_options_cover_every_mode_and_only_known_fonts(c):
    opts = c.labelTextOptions
    assert [m['value'] for m in opts['modes']] == LABEL_TEXT_MODES
    fonts = [f['value'] for f in opts['fonts']]
    assert fonts and set(fonts) <= set(LABEL_TEXT_FONTS)
    decors = [d['value'] for d in opts['decors']]
    assert decors[:2] == ['none', 'random'] and 'owl' in decors


def test_a_change_is_saved_at_album_scope_and_keeps_the_rest(c, monkeypatch):
    _playing(c, monkeypatch)
    db.set_vinyl_override(c.con, 'album', _album_id(c),
                          {'style': 'color-red', 'label': 'art', 'grooves': 'shine'})
    c.setVinylLabelText('album', {'mode': 'straight', 'font': 'dejavusans',
                                  'album_color': '#ff8800', 'decor1': 'owl'})
    s = _album_settings(c)
    assert (s['label_text'], s['label_font'], s['album_color'], s['decor1']) == \
        ('straight', 'dejavusans', '#ff8800', 'owl')
    assert (s['style'], s['label'], s['grooves']) == ('color-red', 'art', 'shine')
    assert _album_settings(c, 'Dopesmoker').get('label_text', 'curved') == 'curved'


def test_bad_values_and_unknown_keys_change_nothing(c, monkeypatch):
    _playing(c, monkeypatch)
    c.setVinylLabelText('album', {'mode': 'straight'})
    c.setVinylLabelText('album', {'mode': 'sideways'})
    c.setVinylLabelText('album', {'artist_color': 'red'})
    c.setVinylLabelText('album', {'style': 'clear'})
    s = _album_settings(c)
    assert s['label_text'] == 'straight' and s['artist_color'] == 'auto'
    assert s.get('style', 'black') != 'clear'
