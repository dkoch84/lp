"""Tests for favorite albums, which replaced favorite artists.

The star moved from the artist to the album: POST
/api/albums/{artist}/{folder}/favorite sets it, an artist's album list carries
it, GET /api/favorites lists the starred albums for the Favorites view in your
own order, and POST /api/favorites/move rearranges them.
Artists no longer carry a star, but the old list in the state file is kept.

    .venv/bin/python -m pytest tests/test_api_favorite_albums.py
"""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lp.api import create_app
from lp.state import UserState

ALBUMS = {
    "Sunn O)))": [("Monoliths", "2009"), ("Life Metal", "2019")],
    "Pallbearer": [("Heartless", "2017"), ("Forgotten Days", "2020"),
                   ("Demos", None)],
}


class _Album:
    def __init__(self, artist, name, year):
        self.artist = artist
        self.name = self.display_name = self.folder_name = name
        self.year = year
        self.path = f"/music/{artist}/{name}"
        self.cover_path = None
        self.track_count = 3


class _Artist:
    def __init__(self, name):
        self.name = name
        self.albums = [_Album(name, n, y) for n, y in ALBUMS[name]]


class _Library:
    albums_by_path = {}

    def __init__(self):
        self.missing = set()          # artists to pretend are gone

    def get_artists(self):
        return [_Artist(n) for n in ALBUMS if n not in self.missing]

    def get_artist(self, name):
        if name in ALBUMS and name not in self.missing:
            return _Artist(name)
        return None


class _Player:
    def get_status(self):
        return {"playing": False}


@pytest.fixture
def rig(tmp_path):
    library = _Library()
    state = UserState(str(tmp_path / "state.json"))
    client = TestClient(create_app(_Player(), library, "/nonexistent", state=state))
    return client, library, state


def _star(client, artist, folder, on=True):
    return client.post(f"/api/albums/{artist}/{folder}/favorite",
                       json={"favorite": on})


def _favs(client):
    return [(a["artist"], a["folder"]) for a in client.get("/api/favorites").json()]


# --- the store -------------------------------------------------------------

def test_starring_twice_keeps_one_entry_and_its_date(tmp_path):
    s = UserState(str(tmp_path / "s.json"))
    s.set_album_favorite("A", "a1", True)
    ts = s.get_favorite_albums()[0]["ts"]
    s.set_album_favorite("A", "a1", True)
    assert len(s.get_favorite_albums()) == 1
    assert s.get_favorite_albums()[0]["ts"] == ts


def test_unstarring_one_not_starred_is_harmless(tmp_path):
    s = UserState(str(tmp_path / "s.json"))
    s.set_album_favorite("A", "a1", False)
    assert s.get_favorite_albums() == []
    assert not os.path.exists(tmp_path / "s.json")   # nothing to save


def test_favorite_albums_survive_a_reload(tmp_path):
    path = str(tmp_path / "s.json")
    s = UserState(path)
    s.set_album_favorite("A", "a1", True)
    s.set_album_favorite("B", "b1", True)
    s.set_album_favorite("A", "a1", False)
    again = UserState(path)
    assert [(e["artist"], e["folder"]) for e in again.get_favorite_albums()] == [("B", "b1")]
    assert again.is_album_favorite("B", "b1")
    assert not again.is_album_favorite("A", "a1")


def test_old_favorite_artists_stay_in_the_file(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps({"favorites": ["Pallbearer"]}))
    s = UserState(str(path))
    s.set_album_favorite("A", "a1", True)              # forces a save
    assert json.loads(path.read_text())["favorites"] == ["Pallbearer"]


# --- the API ---------------------------------------------------------------

def test_artists_no_longer_carry_a_star(rig):
    client, _, _ = rig
    assert all("favorite" not in a for a in client.get("/api/artists").json())
    assert client.post("/api/artists/Pallbearer/favorite",
                       json={"favorite": True}).status_code in (404, 405)


def test_starring_an_album_shows_in_its_artists_list(rig):
    client, _, _ = rig
    assert _star(client, "Pallbearer", "Heartless").status_code == 200
    albums = {a["folder"]: a["favorite"]
              for a in client.get("/api/artists/Pallbearer/albums").json()}
    assert albums == {"Heartless": True, "Forgotten Days": False, "Demos": False}


def test_unstarring_takes_it_off_the_list(rig):
    client, _, _ = rig
    _star(client, "Pallbearer", "Heartless")
    _star(client, "Pallbearer", "Heartless", on=False)
    assert _favs(client) == []


def test_favorites_keep_the_order_they_were_starred_in(rig):
    client, _, _ = rig
    for artist, folder in [("Sunn O)))", "Life Metal"), ("Pallbearer", "Demos"),
                           ("Pallbearer", "Heartless")]:
        _star(client, artist, folder)
    assert _favs(client) == [("Sunn O)))", "Life Metal"), ("Pallbearer", "Demos"),
                             ("Pallbearer", "Heartless")]
    first = client.get("/api/favorites").json()[0]
    assert first["name"] == "Life Metal" and first["year"] == "2019"
    assert first["favorite"] is True


def _move(client, artist, folder, before=None):
    body = {"artist": artist, "folder": folder}
    if before:
        body.update(before_artist=before[0], before_folder=before[1])
    return client.post("/api/favorites/move", json=body)


def test_moving_a_favorite_before_another_and_to_the_end(rig):
    client, _, _ = rig
    for artist, folder in [("Pallbearer", "Heartless"), ("Sunn O)))", "Monoliths"),
                           ("Pallbearer", "Demos")]:
        _star(client, artist, folder)
    assert _move(client, "Pallbearer", "Demos", ("Pallbearer", "Heartless")).status_code == 200
    assert _favs(client) == [("Pallbearer", "Demos"), ("Pallbearer", "Heartless"),
                             ("Sunn O)))", "Monoliths")]
    assert _move(client, "Pallbearer", "Demos").status_code == 200       # to the end
    assert _favs(client) == [("Pallbearer", "Heartless"), ("Sunn O)))", "Monoliths"),
                             ("Pallbearer", "Demos")]


def test_the_hand_order_survives_a_reload(tmp_path):
    path = str(tmp_path / "s.json")
    s = UserState(path)
    for f in ("a", "b", "c"):
        s.set_album_favorite("A", f, True)
    assert s.move_album_favorite("A", "c", before=("A", "a"))
    assert [e["folder"] for e in UserState(path).get_favorite_albums()] == ["c", "a", "b"]


def test_moving_something_not_starred_is_a_404(rig):
    client, _, state = rig
    _star(client, "Pallbearer", "Heartless")
    assert _move(client, "Pallbearer", "Demos").status_code == 404
    assert _move(client, "Pallbearer", "Heartless", ("Pallbearer", "Demos")).status_code == 404
    assert _favs(client) == [("Pallbearer", "Heartless")]


def test_a_hidden_favorite_keeps_its_place_when_others_move(rig):
    """Moves are keyed by album, so a starred album whose files are missing
    (hidden from the list) does not throw the others' positions off."""
    client, library, state = rig
    _star(client, "Sunn O)))", "Monoliths")
    _star(client, "Pallbearer", "Heartless")
    _star(client, "Pallbearer", "Demos")
    library.missing.add("Sunn O)))")
    _move(client, "Pallbearer", "Demos", ("Pallbearer", "Heartless"))
    library.missing.clear()
    assert _favs(client) == [("Sunn O)))", "Monoliths"), ("Pallbearer", "Demos"),
                             ("Pallbearer", "Heartless")]


def test_starring_an_unknown_album_is_a_404(rig):
    client, _, state = rig
    assert _star(client, "Pallbearer", "Nope").status_code == 404
    assert _star(client, "Nobody", "Heartless").status_code == 404
    assert state.get_favorite_albums() == []


def test_a_missing_album_is_hidden_but_stays_starred(rig):
    client, library, state = rig
    _star(client, "Pallbearer", "Heartless")
    library.missing.add("Pallbearer")
    assert _favs(client) == []
    library.missing.clear()
    assert _favs(client) == [("Pallbearer", "Heartless")]


def test_no_state_store_means_no_favorites(tmp_path):
    client = TestClient(create_app(_Player(), _Library(), "/nonexistent"))
    assert client.get("/api/favorites").json() == []
    assert _star(client, "Pallbearer", "Heartless").status_code == 503
