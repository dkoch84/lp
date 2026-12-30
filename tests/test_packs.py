"""Tests for vinyl packs: what is in them, what a missing one does to the rest
of lp, and how a kiosk installs, removes and updates them.

What must hold: every fractal style is in exactly one pack; a style whose pack
is gone is in no list and draws black, never a substitute; an update does not
bring a removed pack back, nor install an optional one nobody asked for; and a
starred style or saved look outlives its pack.

    .venv/bin/python -m pytest tests/test_packs.py
"""
import json
import os
import shutil
import sys

import pytest
from fastapi.testclient import TestClient

os.environ.setdefault('SDL_VIDEODRIVER', 'dummy')

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from lp.api import create_app
from lp.looks import Looks
from lp.packs import PackManager
from lp.state import UserState
from lp.update import MANIFEST_NAME, UpdateError
from lpcore.vinyl import cache, packs
from lpcore.vinyl.fractals import _pick_vinyl_style
from lpcore.vinyl.render import VinylRenderer
from lpcore.vinyl.settings import VinylSettings
from test_api_play import _Library, _Player
from test_update import FakeGitHub, _updater, home  # noqa: F401 (home is a fixture)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ALBUMS = [f'/music/artist/album {i}' for i in range(300)]


@pytest.fixture
def box(tmp_path, monkeypatch):
    """An empty image folder; box('marbles', ...) sets which packs are in it."""
    root = tmp_path / 'cache'
    monkeypatch.setattr(cache, 'CACHE_ROOT', str(root))

    def have(*ids):
        shutil.rmtree(root, ignore_errors=True)
        for pack_id in ids:
            (root / pack_id).mkdir(parents=True)
            (root / pack_id / 'x.png').write_bytes(b'x')
        packs.refresh()
    have()
    yield have
    monkeypatch.undo()
    packs.refresh()


def _pack_ids():
    return [p['id'] for p in packs.definitions()]


# --- the packs themselves ---------------------------------------------------------

def test_every_style_has_its_image_in_its_own_pack():
    for kind in packs.KINDS:
        for v in packs._all_variants(kind):
            assert os.path.isfile(packs.image_path(kind, v)), (kind, packs.image_name(kind, v))
    assert {p: packs.style_count(p) for p in _pack_ids()} == {
        'marbles': 15, 'nebula': 19, 'clouds': 12, 'munafo': 3, 'mandelbrot': 84,
        'cloudy': 12, 'splatter': 8, 'blend': 8, 'core': 8, 'split': 12, 'wisp': 8, 'torn': 12}


def test_a_new_install_gets_four_packs():
    assert [p['id'] for p in packs.definitions() if p['default']] == [
        'marbles', 'nebula', 'clouds', 'munafo']


def test_every_pack_has_a_preview_strip_of_styles_it_holds():
    for p in packs.definitions():
        assert os.path.isfile(os.path.join(ROOT, 'static', 'packs', f"{p['id']}.png"))
        for name in p['preview']:
            assert os.path.isfile(os.path.join(packs.folder(p['id']), f'{name}.png')), name


def test_a_style_id_finds_its_pack():
    assert packs.pack_of_style('nebula-teal-marble') == 'marbles'
    assert packs.pack_of_style('nebula-seafoam') == 'clouds'
    assert packs.pack_of_style('pattern-nebula-molten') == 'nebula'
    assert packs.pack_of_style('munafo-deep6_v1') == 'munafo'
    assert packs.pack_of_style('pattern-pressed-wisp-smoke') == 'wisp'
    assert packs.pack_of_style('mandelbrot-seahorse-deep-fire') == 'mandelbrot'
    for plain in ('black', 'random', 'color-teal', 'nebula', 'art', 'label-white', 'pattern'):
        assert packs.pack_of_style(plain) is None, plain


# --- what a missing pack does -----------------------------------------------------

def test_a_style_without_its_pack_is_black_not_a_substitute(box):
    box('nebula')
    for style in ('nebula-teal-marble', 'pattern-nebula-teal-marble', 'munafo-deep6_v1',
                  'munafo-deep6', 'pressed', 'pressed-cloudy-moss', 'pattern-pressed', 'mandelbrot', 'mandelbrot-fire', 'pattern-munafo'):
        assert _pick_vinyl_style('/a', style) == {'type': 'black'}, style
    assert _pick_vinyl_style('/a', 'nebula-molten')['variant'][2] == 'molten'


def test_random_only_picks_from_installed_packs(box):
    box('clouds')
    clouds = {v[2] for v in packs.variants('nebula')}
    assert len(clouds) == 12
    seen = set()
    for style in ('random', 'nebula', 'pattern'):
        for album in ALBUMS:
            s = _pick_vinyl_style(album, style)
            seen.add(s['type'])
            s = s.get('sub', s)
            if 'variant' in s:
                assert s['type'] == 'nebula' and s['variant'][2] in clouds
    assert {'nebula', 'pattern', 'black', 'color'} <= seen
    assert not {'mandelbrot', 'munafo'} & seen


def test_random_works_with_no_packs_at_all(box):
    assert {_pick_vinyl_style(a)['type'] for a in ALBUMS} == {'black', 'color', 'clear', 'picture'}


def test_the_record_changes_when_its_pack_comes_and_goes(box):
    r = VinylRenderer(VinylSettings(style='nebula-molten'))
    assert r.get_vinyl_style('/a')['type'] == 'black'
    box('nebula')
    assert r.get_vinyl_style('/a')['type'] == 'nebula'
    box()
    assert r.get_vinyl_style('/a')['type'] == 'black'


def test_the_api_offers_only_what_is_installed(box):
    client = TestClient(create_app(_Player(), _Library(), '/nonexistent'))
    box('marbles')
    options = client.get('/api/settings/vinyl/options').json()['options']
    assert {o['pack'] for o in options if 'pack' in o} == {'marbles'}
    ids = {o['id'] for o in options}
    assert {'nebula', 'pattern-nebula', 'nebula-teal-marble'} <= ids
    assert not [i for i in ids if 'mandelbrot' in i or 'munafo' in i]
    labels = {o['id'] for o in client.get('/api/settings/label/options').json()['options']}
    assert 'nebula-teal-marble' in labels and 'nebula-molten' not in labels
    for path, key in (('vinyl', 'style'), ('label', 'label')):
        assert client.post(f'/api/settings/{path}', json={key: 'nebula-teal-marble'}).status_code == 200
        assert client.post(f'/api/settings/{path}', json={key: 'nebula-molten'}).status_code == 400
    assert client.post('/api/settings/vinyl', json={'style': 'mandelbrot-fire'}).status_code == 400
    box()
    assert client.get('/api/settings/vinyl').json() == {
        'style': 'nebula-teal-marble', 'missing_pack': 'Marbles'}


# --- the updater --------------------------------------------------------------------

DEFAULT = {'marbles': True, 'mandelbrot': False}


def _release(root, tag, files=None):
    """A release with a default pack and an optional one."""
    gh = FakeGitHub(root / f'gh-{tag}', tag, cache=files or {
        'marbles': {'teal.png': b'T'}, 'mandelbrot': {'m.png': b'M'}})
    gh.manifest['packs'] = {f: {'name': f, 'default': DEFAULT[f], **images}
                            for f, images in gh.manifest.pop('cache').items()}
    with open(os.path.join(gh.root, tag, MANIFEST_NAME), 'w') as f:
        json.dump(gh.manifest, f)
    return gh


def _have(home):  # noqa: F811
    return sorted(p for p in ('marbles', 'mandelbrot') if (home / 'cache' / p).is_dir())


def test_a_new_install_gets_the_default_packs(home, tmp_path):  # noqa: F811
    _updater(home, _release(tmp_path, 'one')).install()
    assert _have(home) == ['marbles']


def test_updates_leave_removed_packs_out_and_keep_added_ones(home, tmp_path):  # noqa: F811
    u = _updater(home, _release(tmp_path, 'one'))
    u.install()
    u.remove_pack('marbles')
    u.install_pack('mandelbrot')
    assert _have(home) == ['mandelbrot']

    u._fetch = _release(tmp_path, 'two', {'marbles': {'teal.png': b'T'},
                                          'mandelbrot': {'m.png': b'M2'}}).fetch
    u.install()
    assert _have(home) == ['mandelbrot']
    assert (home / 'cache' / 'mandelbrot' / 'm.png').read_bytes() == b'M2', 'and it is kept current'

    u.install_pack('marbles')
    assert u.removed_packs() == set(), 'installing it again is wanting it again'
    assert _have(home) == ['mandelbrot', 'marbles']


def test_a_pack_comes_from_the_installed_release_not_the_latest(home, tmp_path):  # noqa: F811
    gh = _release(tmp_path, 'one')
    u = _updater(home, gh)
    u.install()
    gh.calls.clear()
    u.install_pack('mandelbrot')
    assert gh.calls == [f'https://github.com/dkoch84/lp/releases/download/one/{n}'
                        for n in (MANIFEST_NAME, 'vinyl-cache-mandelbrot.tar.gz')]
    assert not (home / 'tmp').exists()


def test_a_bad_download_installs_nothing(home, tmp_path):  # noqa: F811
    gh = _release(tmp_path, 'one')
    u = _updater(home, gh)
    u.install()
    gh.corrupt('vinyl-cache-mandelbrot.tar.gz')
    with pytest.raises(UpdateError, match='sha256'):
        u.install_pack('mandelbrot')
    assert _have(home) == ['marbles']


def test_an_updater_from_before_packs_is_offered_no_new_ones():
    from lp import release
    assert set(release.BEFORE_PACKS) == {'marbles', 'nebula', 'clouds', 'munafo', 'mandelbrot'}


def test_images_that_left_a_pack_are_cleared_out(home, tmp_path):  # noqa: F811
    u = _updater(home, _release(tmp_path, 'one'))
    u.install()
    (home / 'cache' / 'marbles' / 'moved.png').write_bytes(b'old')
    u._fetch = _release(tmp_path, 'two').fetch
    u.install()
    assert os.listdir(home / 'cache' / 'marbles') == ['teal.png']


def test_packs_wait_for_an_update_in_progress(home, tmp_path):  # noqa: F811
    u = _updater(home, _release(tmp_path, 'one'))
    u.install()
    with u._work:
        with pytest.raises(UpdateError, match='update is being installed'):
            u.remove_pack('marbles')
    assert _have(home) == ['marbles']


def test_a_pack_name_cannot_leave_the_cache_folder(home, tmp_path):  # noqa: F811
    u = _updater(home, _release(tmp_path, 'one'))
    u.install()
    with pytest.raises(UpdateError, match='bad pack name'):
        u.remove_pack('../data')


# --- the manager and its API --------------------------------------------------------

@pytest.fixture
def kiosk(home, tmp_path, monkeypatch):  # noqa: F811
    u = _updater(home, _release(tmp_path, 'one'))
    u.install()
    monkeypatch.setattr(cache, 'CACHE_ROOT', str(home / 'cache'))
    packs.refresh()
    state = UserState(str(tmp_path / 'state.json'))
    looks = Looks(str(tmp_path / 'looks.json'), VinylSettings())
    manager = PackManager(u, True, looks, state)
    client = TestClient(create_app(_Player(), _Library(), '/nonexistent', state=state,
                                   looks=looks, packs=manager))
    yield client, manager, looks, state
    monkeypatch.undo()
    packs.refresh()


def _row(client, pack_id):
    return next(p for p in client.get('/api/packs').json()['packs'] if p['id'] == pack_id)


def test_install_and_remove_through_the_api(kiosk):
    client, manager, _looks, _state = kiosk
    assert _row(client, 'marbles')['installed'] and _row(client, 'marbles')['size'] == 1
    assert not _row(client, 'mandelbrot')['installed']

    assert client.post('/api/packs/mandelbrot').status_code == 200
    manager._thread.join(10)
    assert _row(client, 'mandelbrot')['installed']
    assert client.post('/api/settings/vinyl', json={'style': 'mandelbrot-needle-purple'}).status_code == 200

    assert client.delete('/api/packs/mandelbrot').status_code == 200
    assert not _row(client, 'mandelbrot')['installed']
    assert client.post('/api/packs/no-such-pack').status_code == 404


def test_choices_that_need_a_pack_are_counted_and_outlive_it(kiosk):
    client, _manager, looks, state = kiosk
    state.set_vinyl_favorite('nebula-teal-marble', True)
    state.set_vinyl_favorite('color-teal', True)
    looks.update(style='nebula-teal-marble')
    looks.set_album('/a')
    looks.update('album', label='nebula-pink-marble')
    uses = {'starred': 1, 'albums': 1, 'everywhere': True}
    assert _row(client, 'marbles')['uses'] == uses

    client.delete('/api/packs/marbles')
    assert _row(client, 'marbles')['uses'] == uses
    assert looks.effective.style == 'nebula-teal-marble'
    assert state.get_vinyl_favorites() == ['color-teal', 'nebula-teal-marble']


def test_a_failed_install_says_why_and_can_be_tried_again(kiosk):
    client, manager, _looks, _state = kiosk
    good = manager.updater._fetch

    def down(*_a, **_k):
        raise UpdateError('github.com: no route to host')
    manager.updater._fetch = down
    client.post('/api/packs/mandelbrot')
    manager._thread.join(10)
    s = client.get('/api/packs').json()
    assert 'no route' in s['error'] and s['installing'] is None
    manager.updater._fetch = good
    client.post('/api/packs/mandelbrot')
    manager._thread.join(10)
    assert client.get('/api/packs').json()['error'] is None
    assert _row(client, 'mandelbrot')['installed']


def test_one_pack_at_a_time(kiosk):
    client, manager, _looks, _state = kiosk
    manager.installing = 'mandelbrot'
    assert client.post('/api/packs/marbles').status_code == 409
    assert client.delete('/api/packs/marbles').status_code == 409


def test_a_checkout_cannot_change_its_packs():
    client = TestClient(create_app(_Player(), _Library(), '/nonexistent'))
    s = client.get('/api/packs').json()
    assert s['managed'] is False and all(p['installed'] for p in s['packs'])
    assert client.delete('/api/packs/marbles').status_code == 400
    assert packs.images('marbles'), 'the committed images are untouched'
