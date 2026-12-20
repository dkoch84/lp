"""Tests for lp-discover's vibe engine (lpdiscover/vibe.py) that need neither
the models nor the network: Bandcamp pages are canned HTML, vibes are made-up
vectors, and the ranking and the API are checked on those.

    .venv/bin/python -m pytest tests/test_vibe.py
"""
import html
import json
import os
import time

import numpy as np
import pytest
from fastapi.testclient import TestClient

from lpdiscover import vibe
from lpdiscover.api import create_app
from lpdiscover.db import Database


def _tralbum(**extra):
    data = {"artist": "Pijn and Conjurer", "art_id": 123456,
            "current": {"title": "Curse These Metal Hands",
                        "release_date": "26 Apr 2019 00:00:00 GMT"},
            "trackinfo": [{"title": "High Spirits", "duration": 452.1,
                           "file": {"mp3-128": "https://t4.bcbits.com/stream/a/1"}},
                          {"title": "The Pall", "duration": 30.0, "file": None}],
            **extra}
    return html.escape(json.dumps(data), quote=True)


ALBUM_PAGE = f"""<html><head>
<meta property="og:url" content="https://pijn.bandcamp.com/album/curse-these-metal-hands">
</head><body>
<script data-tralbum="{_tralbum()}"></script>
<a class="tag" href="https://bandcamp.com/discover/post-metal">post-metal</a>
<a class="tag" href="https://bandcamp.com/discover/drone">drone</a>
<ul>
<li class="recommended-album footer-cc">
  <a href="https://svalbard.bandcamp.com/album/its-hard-to-have-hope?from=footer">
  <div class="release-title">It&#39;s Hard To Have Hope</div>
  <div class="by-artist">by Svalbard</div></a>
</li>
<li class="recommended-album footer-cc">
  <a href="https://www.example.com/album/not-bandcamp">
  <div class="release-title">Elsewhere</div><div class="by-artist">by Someone</div></a>
</li>
</ul></body></html>"""


def test_an_album_page_gives_streams_tags_and_what_fans_also_bought():
    page = vibe.parse_album(ALBUM_PAGE, "https://pijn.bandcamp.com/album/curse-these-metal-hands?x=1")
    assert page["url"] == "https://pijn.bandcamp.com/album/curse-these-metal-hands"
    assert (page["title"], page["artist"], page["art"], page["year"]) == \
        ("Curse These Metal Hands", "Pijn and Conjurer", "123456", "2019")
    assert [t["stream"] for t in page["tracks"]] == ["https://t4.bcbits.com/stream/a/1", None]
    assert page["tags"] == ["post-metal", "drone"]
    # only Bandcamp album pages are followed
    assert page["also"] == [{"url": "https://svalbard.bandcamp.com/album/its-hard-to-have-hope",
                             "title": "It's Hard To Have Hope", "artist": "Svalbard"}]


def test_an_artists_albums_and_finding_one_by_title():
    music = ('<a href="/album/loss">Loss</a><a href="/album/floodlit?x">F</a>'
             '<a href="/album/curse-these-metal-hands-2">C</a><a href="/track/song">s</a>')
    urls = vibe.parse_music(music, "https://pijn.bandcamp.com")
    assert urls == ["https://pijn.bandcamp.com/album/loss", "https://pijn.bandcamp.com/album/floodlit",
                    "https://pijn.bandcamp.com/album/curse-these-metal-hands-2"]
    assert vibe.match_album(urls, "Loss") == "https://pijn.bandcamp.com/album/loss"
    assert vibe.match_album(urls, "Curse These Metal Hands").endswith("-hands-2")
    assert vibe.match_album(urls, "Tanzaro House") is None
    # one release: the front page is that album
    one = vibe.parse_music(ALBUM_PAGE, "https://pijn.bandcamp.com")
    assert one == ["https://pijn.bandcamp.com/album/curse-these-metal-hands"]


def test_bandcamp_is_asked_politely_and_never_followed_off_site():
    asked, slept = [], []

    class Response:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self, n=None):
            return self.body[:n] if n else self.body

    def opener(req, timeout):
        asked.append((req.full_url, dict(req.header_items())))
        return Response(ALBUM_PAGE.encode())
    bc = vibe.Bandcamp("lp-discover/test", interval=2.0, opener=opener, sleep=slept.append)
    bc.album("https://pijn.bandcamp.com/album/curse-these-metal-hands")
    bc.album("https://pijn.bandcamp.com/album/curse-these-metal-hands")
    assert len(asked) == 2 and asked[0][1]["User-agent"] == "lp-discover/test"
    assert slept and slept[0] > 1.5            # the second waited its turn
    assert not vibe.is_album_url("http://pijn.bandcamp.com/album/x")
    assert not vibe.is_album_url("https://pijn.bandcamp.com.evil.example/album/x")


def test_which_tracks_and_where_in_them():
    # intros and interludes are skipped while there are enough real songs
    durations = [40, 300, 20, 280, 310, 260, 290, 30, 300]
    picked = vibe.pick_tracks(durations, 5)
    assert len(picked) == 5 and all(durations[i] >= vibe.MIN_TRACK for i in picked)
    assert picked[0] == 1 and picked[-1] == 8
    assert vibe.pick_tracks([30, 40], 5) == [0, 1]
    assert vibe.clip_starts(60) == [0.0]
    starts = vibe.clip_starts(400)
    assert len(starts) == 3 and starts[0] == pytest.approx(400 * 0.25 - vibe.CLIP / 2)


# ---------- ranking, on made-up vibes ----------

DIM = 1280


def _found(vec, moods=None):
    return {"vec": np.asarray(vec, np.float32), "styles": np.zeros(400, np.float16),
            "moods": np.asarray(moods if moods is not None else np.zeros(56), np.float16),
            "spread": 0.1, "tracks": 3}


@pytest.fixture
def heard(tmp_path):
    """Ten library albums by five bands and a few albums heard on Bandcamp:
    one that sounds just like Pijn's Loss, one by a band in the library,
    one that is already owned, and noise."""
    db = Database(str(tmp_path / "discover.db"))
    rng = np.random.default_rng(7)
    base = rng.normal(size=(10, DIM))
    bands = ["Pijn", "Conjurer", "Gojira", "Stolas", "Deftones"]
    lib = {}
    for i in range(10):
        artist, title = bands[i % 5], f"Album {i}"
        path = f"/m/{artist}/{title}"
        db.con.execute("INSERT INTO albums (id, path, title, artist, releasegroup_mbid) "
                       "VALUES (?, ?, ?, ?, ?)", (i + 1, path, title, artist, f"rg-{i}"))
        vibe.save(db, vibe.lib_key(path), _found(base[i]), source="file", artist=artist,
                  title=title, rg_mbid=f"rg-{i}")
        lib[i] = path
    db.con.commit()
    near = base[0] + 0.2 * rng.normal(size=DIM)          # Pijn's Album 0, nearly
    vibe.save(db, "bc:https://a.bandcamp.com/album/twin", _found(near), source="bandcamp",
              artist="Twin Band", title="Twin", url="https://a.bandcamp.com/album/twin", art="9")
    vibe.save(db, "bc:https://c.bandcamp.com/album/other", _found(base[0] + 0.3 * rng.normal(size=DIM)),
              source="bandcamp", artist="Conjurer", title="Unowned Conjurer")
    vibe.save(db, "bc:https://d.bandcamp.com/album/owned", _found(near), source="bandcamp",
              artist="Gojira", title="Album 2")
    for n in range(6):
        vibe.save(db, f"bc:https://n{n}.bandcamp.com/album/x", _found(rng.normal(size=DIM)),
                  source="bandcamp", artist=f"Noise {n}", title="X")
    return db, lib


def test_the_album_that_sounds_like_this_one_comes_first(heard):
    db, _ = heard
    c = TestClient(create_app(db))
    got = c.get("/api/vibe/album/1").json()
    titles = [x["title"] for x in got["albums"]]
    assert titles[0] == "Twin"
    first = got["albums"][0]
    assert first["url"] == "https://a.bandcamp.com/album/twin"
    assert first["cover"] == "api/images/bc/9"
    assert "Album 2" not in titles                # owned already, whoever made it
    # this album's own band never; another band you have, now and then
    assert "Unowned Conjurer" in titles and all(x["artist"] != "Pijn" for x in got["albums"])


def test_an_album_you_have_never_comes_back_under_another_name(heard):
    """A split credited the other way round, or the same record under another
    name (the same sound), is still the album you have."""
    db, lib = heard
    rng = np.random.default_rng(11)
    mine = rng.normal(size=DIM)
    db.con.execute("INSERT INTO albums (id, path, title, artist) VALUES "
                   "(11, '/m/split', 'Curse These Metal Hands', 'Pijn & Conjurer')")
    db.con.commit()
    vibe.save(db, vibe.lib_key("/m/split"), _found(mine), source="file",
              artist="Pijn & Conjurer", title="Curse These Metal Hands")
    # credited the other way round, heard from a different master
    vibe.save(db, "bc:https://s.bandcamp.com/album/curse",
              _found(mine + 0.3 * rng.normal(size=DIM)), source="bandcamp",
              artist="Conjurer and Pijn", title="Curse These Metal Hands")
    # Album 3 again, under names nobody would match
    vibe.save(db, "bc:https://r.bandcamp.com/album/re",
              _found(vibe.load(db)[vibe.lib_key(lib[3])]["vec"] * 1.01),
              source="bandcamp", artist="Somebody Else", title="Remastered Retitled")
    c = TestClient(create_app(db))
    got = [x["title"] for x in c.get("/api/vibe/album/11").json()["albums"]]
    assert got and "Curse These Metal Hands" not in got
    got = [x["title"] for x in c.get("/api/vibe/album/4").json()["albums"]]
    assert got and "Remastered Retitled" not in got
    assert vibe.name_key("Pijn & Conjurer") == vibe.name_key("Conjurer and Pijn")


def test_styles_you_are_not_into_hold_an_album_back(heard, tmp_path):
    """Two albums as close to Pijn's Album 0; the one that is mostly
    hardcore comes first until you say you are not into hardcore."""
    db, _ = heard
    classes = [f"Rock---Style {i}" for i in range(400)]
    classes[7] = "Rock---Hardcore"
    models = tmp_path / "models"
    models.mkdir()
    (models / (os.path.basename(vibe.EFFNET) + ".json")).write_text(json.dumps({"classes": classes}))
    rng = np.random.default_rng(5)
    base = vibe.load(db)[vibe.lib_key("/m/Pijn/Album 0")]["vec"]
    for name, hc, noise in (("Loud", 0.6, 0.25), ("Wide", 0.0, 0.3)):
        found = _found(base + noise * rng.normal(size=DIM))
        found["styles"] = np.zeros(400, np.float16)
        found["styles"][7] = hc
        vibe.save(db, f"bc:https://{name.lower()}.bandcamp.com/album/x", found,
                  source="bandcamp", artist=name, title=name)
    def first(not_into):
        sp = vibe.Space(db, str(models), not_into)
        ranked = sp.match(sp.u[vibe.lib_key("/m/Pijn/Album 0")], exclude_artists={"pijn"})
        names = [sp.rows[k]["artist"] for _, k in ranked]
        return names.index("Loud") < names.index("Wide")
    assert first(())
    assert not first(["Hardcore"])
    # and the page asking for it gets plain numbers
    cfg = {"vibe": {"models_dir": str(models), "not_into": ["hardcore"]}}
    got = TestClient(create_app(db, cfg)).get("/api/vibe/album/1")
    assert got.status_code == 200 and isinstance(got.json()["albums"][0]["score"], float)


def test_bands_you_may_like_are_never_bands_you_have(heard):
    db, _ = heard
    c = TestClient(create_app(db))
    got = c.get("/api/vibe/artist", params={"key": "n:Pijn"}).json()
    names = [x["artist"] for x in got["artists"]]
    assert names[0] == "Twin Band"
    assert "Conjurer" not in names and "Gojira" not in names
    assert got["artists"][0]["closest"]["title"] == "Album 0"


def test_too_little_heard_says_so(tmp_path):
    db = Database(str(tmp_path / "discover.db"))
    db.con.execute("INSERT INTO albums (id, path, title, artist) VALUES (1, '/m/a', 'A', 'B')")
    db.con.commit()
    got = TestClient(create_app(db)).get("/api/vibe/album/1").json()
    assert got["albums"] == [] and got["state"]["heard"] == 0


def test_the_lens_stretches_what_your_ratings_follow():
    rng = np.random.default_rng(3)
    x = rng.normal(size=(60, 20))
    x[:, 0] *= 0.5                  # a quieter direction, still among the kept ...
    taste = x[:, 0] * 5 + 0.1 * rng.normal(size=60)   # ... that your ratings follow
    flat, lens = vibe.Lens(x, dims=20), vibe.Lens(x, taste, dims=20)
    assert lens.weights.max() > 4 and np.allclose(flat.weights, 1)
    # two albums that differ only along it are further apart through the lens
    a, b = x[0].copy(), x[0].copy()
    b[0] += 1.0
    assert float(lens(a)[0] @ lens(b)[0]) < float(flat(a)[0] @ flat(b)[0])


def test_ratings_count_most_in_taste(tmp_path):
    db = Database(str(tmp_path / "discover.db"))
    for i in range(3):
        db.con.execute("INSERT INTO albums (id, path, title, artist) VALUES (?, ?, ?, 'A')",
                       (i + 1, f"/m/{i}", f"T{i}"))
    db.con.execute("INSERT INTO ratings VALUES ('path:/m/0', 10, ?)", (time.time(),))
    db.con.execute("INSERT INTO ratings VALUES ('path:/m/2', 1, ?)", (time.time(),))
    db.con.commit()
    taste = vibe.album_taste(db)
    assert taste[1] > taste[2] > taste[3]


def test_a_band_photo_comes_only_from_bandcamps_own_images():
    page = ('<div class="artists-bio-pic artists-bio-pic-uploaded  landscape"><a class="popupImage" '
            'href="https://f4.bcbits.com/img/0036022757_10.jpg"><img src="x"></a></div>')
    assert vibe.parse_photo(page) == "https://f4.bcbits.com/img/0036022757_10.jpg"
    assert vibe.parse_photo(page.replace("f4.bcbits.com", "evil.example")) is None
    # album art elsewhere on the page is not a band photo
    assert vibe.parse_photo('<a class="popupImage" href="https://f4.bcbits.com/img/a1_10.jpg">') is None


def test_a_refresh_from_wikipedia_keeps_a_bandcamp_photo(tmp_path):
    from lpdiscover import info, mb
    db = Database(str(tmp_path / "discover.db"))
    mbid = "77777777-0000-0000-0000-000000000009"
    (tmp_path / "images" / "artist").mkdir(parents=True)
    (tmp_path / "images" / "artist" / f"{mbid}.bandcamp.jpg").write_bytes(b"\xff\xd8\xffjpeg")
    mb.store(db, "bc-photo", mbid, 200, {"photo": "p", "page": "https://band.bandcamp.com"})

    class Client:
        def get(self, kind, m, inc):
            return 200, {"id": m, "name": "Band", "type": "Group", "relations": []}

    class Wiki:
        def article(self, title):
            return None

        def wikidata(self, qid):
            return None, None
    e = info.Enricher(db, Client(), Wiki(), str(tmp_path / "images"))
    assert e.fetch_one("artist", mbid)
    got = info.load(db, "artist", [mbid])[mbid]
    assert got["image"] == f"{mbid}.bandcamp.jpg"
    assert got["image_source"] == "https://band.bandcamp.com"
