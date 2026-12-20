"""Tests for the scoped settings endpoints and /api/settings/looks.

    .venv/bin/python -m pytest tests/test_api_looks.py
"""
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lp.api import create_app
from lp.looks import Looks
from lpcore.vinyl.settings import VinylSettings
from test_looks import _Player
from test_queue import ALBUMS, _Library


@pytest.fixture
def rig(tmp_path):
    settings = VinylSettings()
    player = _Player()
    looks = Looks(str(tmp_path / 'looks.json'), settings, player)
    client = TestClient(create_app(player, _Library(), '/nonexistent', settings=settings,
                                   looks=looks))
    return client, settings, player


def test_edits_default_to_the_global_scope(rig):
    client, settings, _player = rig
    assert client.post('/api/settings/vinyl', json={'style': 'clear'}).status_code == 200
    assert client.post('/api/settings/brightness', json={'brightness': 60}).status_code == 200
    assert client.post('/api/settings/colors', json={'panel_color': '#000000'}).status_code == 200
    assert settings.style == 'clear' and settings.brightness == 60
    assert client.get('/api/settings/colors').json() == {'frame_color': 'auto',
                                                          'panel_color': '#000000'}


def test_album_scope_keeps_a_look_for_the_playing_album(rig):
    client, settings, player = rig
    r = client.post('/api/settings/vinyl', json={'style': 'clear', 'scope': 'album'})
    assert r.status_code == 400, 'nothing playing'
    player.play(ALBUMS[1].path)
    st = client.get('/api/settings/looks').json()
    assert st['album'] == ALBUMS[1].path and st['album_name'] == 'Pallbearer - Heartless'
    assert st['album_has_look'] is False
    assert client.post('/api/settings/effects', json={'effects': ['glass'], 'scope': 'album'}).status_code == 200
    assert client.get('/api/settings/looks').json()['album_has_look'] is True
    assert settings.effects == ['glass']
    player.play(ALBUMS[0].path)
    assert settings.effects == []
    assert client.delete('/api/settings/looks/album').status_code == 404
    player.play(ALBUMS[1].path)
    assert client.delete('/api/settings/looks/album').status_code == 200
    assert settings.effects == []


def test_bad_scope_and_bad_colors_are_400(rig):
    client, _settings, _player = rig
    assert client.post('/api/settings/brightness', json={'brightness': 10, 'scope': 'x'}).status_code == 400
    assert client.post('/api/settings/colors', json={'frame_color': 'black'}).status_code == 400


def test_the_screen_is_set_per_scope_and_listed_with_its_choices(rig):
    client, settings, player = rig
    got = client.get('/api/settings/screen').json()
    assert (got['layout'], got['background'], got['font']) == ('side', 'plain', 'classic')
    ids = {key: {o['id'] for o in got[key]} for key in ('layouts', 'backgrounds', 'fonts')}
    for preset in got['presets']:
        assert preset['layout'] in ids['layouts'] and preset['font'] in ids['fonts']
        assert preset['background'] in ids['backgrounds']
    assert all(len(o['swatch']['stops']) == 2 for o in got['backgrounds'])

    assert client.post('/api/settings/screen', json={'background': 'tint'}).status_code == 200
    player.play(ALBUMS[0].path)
    assert client.post('/api/settings/screen',
                       json={'layout': 'sleeve', 'scope': 'album'}).json()['layout'] == 'sleeve'
    assert settings.background == 'tint', 'the album look starts from what is on screen'
    player.stop()
    assert (settings.layout, settings.background) == ('side', 'tint')
    for bad in ({'layout': 'upside-down'}, {'background': 'x'}, {'font': 'comic-sans'}):
        assert client.post('/api/settings/screen', json=bad).status_code == 400


def test_every_listed_font_file_is_served(rig):
    client, _, _ = rig
    for font in client.get('/api/settings/screen').json()['fonts']:
        if font['file']:
            assert client.get(f"/fonts/{font['file']}.ttf").status_code == 200, font


def test_previews_use_the_playing_album_then_the_last_one_played(tmp_path):
    from lp.state import UserState
    from lpcore.library import Library
    paths = {}
    for artist, cover in (('Alpha', True), ('Beta', True), ('Gamma', False)):
        folder = tmp_path / 'music' / artist / '2020 - Album'
        folder.mkdir(parents=True)
        (folder / '01 - Song.flac').write_bytes(b'')
        if cover:
            (folder / 'cover.jpg').write_bytes(b'not really a jpeg')
        paths[artist] = str(folder)
    settings, player = VinylSettings(), _Player()
    state = UserState(str(tmp_path / 'state.json'))
    client = TestClient(create_app(
        player, Library(str(tmp_path / 'music')), '/nonexistent', settings=settings,
        state=state, looks=Looks(None, settings, player)))

    def cover():
        return client.get('/api/settings/screen').json()['cover']
    assert '/Alpha/' in cover(), 'nothing played yet: any album with a cover'
    state.mark_album_played('Beta', '2020 - Album')
    assert '/Beta/' in cover()
    player.play(paths['Alpha'])
    assert '/Alpha/' in cover()
    player.play(paths['Gamma'])
    assert cover() is None, 'the playing album has no cover, and the previews say so'


def test_every_arm_has_a_picture_and_can_be_chosen(rig):
    client, settings, _ = rig
    listed = client.get('/api/settings/screen').json()['arms']
    assert len(listed) == 10
    for arm in listed:
        got = client.get(arm['image'])
        assert got.status_code == 200 and got.content.startswith(b'\x89PNG'), arm
        assert client.post('/api/settings/screen', json={'arm': arm['id']}).json()['arm'] == arm['id']
        assert settings.arm == arm['id']
    assert client.post('/api/settings/screen', json={'arm': 'tentacle'}).status_code == 400
    assert client.get('/api/settings/screen/arm/tentacle.png').status_code == 404
