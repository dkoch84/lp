"""Tests for lp-discover: tag reading, the library scan, MusicBrainz credits and
the API that serves them.

The library is built on disk from tiny WAV files with ID3 tags (mutagen tags
WAV the way Picard tags MP3), so the scan reads real files. MusicBrainz is
never called: its answers are canned dicts in the shape the web service
returns.

    .venv/bin/python -m pytest tests/test_discover.py
"""
import io
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import wave

import pytest
from fastapi.testclient import TestClient
from mutagen.id3 import TALB, TIPL, TIT2, TMCL, TPE1, TPE2, TPUB, TRCK, TXXX, UFID
from mutagen.wave import WAVE

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lpdiscover import listens, mb, tags, thumbs, tidy
from lpdiscover.api import create_app
from lpdiscover.db import Database
from lpdiscover.scan import album_folders, scan

REL = "11111111-1111-1111-1111-111111111111"
REC = [f"aaaaaaaa-0000-0000-0000-00000000000{i}" for i in range(1, 4)]
PRODUCER = "pppppppp-0000-0000-0000-000000000001"
GUITARIST = "gggggggg-0000-0000-0000-000000000001"
WRITER = "wwwwwwww-0000-0000-0000-000000000001"


def _wav(path, **frames):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(8000)
        w.writeframes(b"\0\0" * 800)          # 0.1 s of silence
    f = WAVE(path)
    f.add_tags()
    for frame in frames.values():
        f.tags.add(frame)
    f.save()


def _track(path, n, title, album="Mirror", artist="Glass Bell", release=REL, rec=None,
           extra=()):
    frames = {"tit2": TIT2(encoding=3, text=title), "talb": TALB(encoding=3, text=album),
              "tpe1": TPE1(encoding=3, text=artist), "tpe2": TPE2(encoding=3, text=artist),
              "trck": TRCK(encoding=3, text=f"{n}/3"), "tpub": TPUB(encoding=3, text="Echo Hall")}
    if release:
        frames["rel"] = TXXX(encoding=3, desc="MusicBrainz Album Id", text=release)
    if rec:
        frames["ufid"] = UFID(owner="http://musicbrainz.org", data=rec.encode())
    for i, fr in enumerate(extra):
        frames[f"x{i}"] = fr
    _wav(path, **frames)


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "Music"
    mirror = root / "Glass Bell" / "2019 - Mirror"
    for i, title in enumerate(["Open", "Close", "Ajar"]):
        _track(str(mirror / f"0{i + 1} {title}.wav"), i + 1, title, rec=REC[i],
               extra=[TIPL(encoding=3, people=[["producer", "Tag Producer"]])] if i == 0 else [])
    # No MusicBrainz id: its tag credits are all it has. An MP3-style tagger
    # put a musician in TIPL with the instrument as the role.
    demo = root / "Glass Bell" / "2015 - Demos"
    _track(str(demo / "01 Rough.wav"), 1, "Rough", album="Demos", release=None,
           extra=[TMCL(encoding=3, people=[["drums", "Pat Skins"]]),
                  TIPL(encoding=3, people=[["bass guitar", "Lo End"]])])
    # Two discs in subfolders: one album.
    box = root / "Other Band" / "2001 - Box"
    _track(str(box / "CD1" / "01 One.wav"), 1, "One", album="Box", artist="Other Band",
           release="22222222-2222-2222-2222-222222222222")
    _track(str(box / "CD2" / "01 Two.wav"), 1, "Two", album="Box", artist="Other Band",
           release="22222222-2222-2222-2222-222222222222")
    return root


@pytest.fixture
def db(tmp_path):
    return Database(str(tmp_path / "data" / "discover.db"))


def _release_json():
    """A MusicBrainz release with credits at all three levels."""
    def artist(mbid, name):
        return {"id": mbid, "name": name}

    def track(pos, rec, rels):
        return {"position": pos, "number": str(pos), "title": f"t{pos}",
                "recording": {"id": rec, "title": f"t{pos}", "relations": rels}}
    return {
        "id": REL, "title": "Mirror",
        "relations": [
            {"type": "producer", "target-type": "artist", "attributes": [],
             "artist": artist(PRODUCER, "Ann Producer")},
            {"type": "photography", "target-type": "artist", "attributes": [],
             "artist": artist("ph", "Shutter Bug")},
            {"type": "amazon asin", "target-type": "url", "url": {"resource": "x"}},
        ],
        "media": [{"position": 1, "tracks": [
            track(1, REC[0], [
                {"type": "instrument", "target-type": "artist", "attributes": ["guitar", "piano"],
                 "artist": artist(GUITARIST, "Gil Tar")},
                {"type": "performance", "target-type": "work", "attributes": [],
                 "work": {"title": "Open", "relations": [
                     {"type": "composer", "target-type": "artist", "attributes": [],
                      "artist": artist(WRITER, "Wren Writer")}]}},
            ]),
            track(2, REC[1], [
                {"type": "instrument", "target-type": "artist", "attributes": ["guitar", "piano"],
                 "artist": artist(GUITARIST, "Gil Tar")},
            ]),
            track(3, "not-in-this-copy", [
                {"type": "vocal", "target-type": "artist", "attributes": ["lead vocals"],
                 "artist": artist("v", "Val Voice")},
            ]),
        ]}],
    }


# --- tags ---

def test_id3_tags_map_to_picard_names(library):
    path = str(library / "Glass Bell" / "2019 - Mirror" / "01 Open.wav")
    fields, credits, duration = tags.read(path)
    assert tags.first(fields, "album") == "Mirror"
    assert tags.first(fields, "albumartist") == "Glass Bell"
    assert tags.first(fields, "musicbrainz_albumid") == REL
    assert tags.first(fields, "musicbrainz_trackid") == REC[0]
    assert tags.first(fields, "label") == "Echo Hall"
    assert tags.number(fields, "tracknumber") == 1
    assert credits == [["producer", "Tag Producer", ""]]
    assert duration == pytest.approx(0.1, abs=0.02)


def test_musicians_in_tmcl_and_tipl_become_instrument_credits(library):
    fields, credits, _ = tags.read(str(library / "Glass Bell" / "2015 - Demos" / "01 Rough.wav"))
    assert sorted(credits) == [["instrument", "Lo End", "bass guitar"],
                               ["instrument", "Pat Skins", "drums"]]


def test_vorbis_performer_splits_name_and_instrument():
    fields = tags._from_vorbis({"PERFORMER": ["Jane Doe (guitar, vocals)", "Solo"]})
    assert fields["performer"] == ["Jane Doe (guitar, vocals)", "Solo"]
    assert tags._split_performer("Jane Doe (guitar, vocals)") == ("Jane Doe", "guitar, vocals")
    assert tags._split_performer("Solo") == ("Solo", "")


def test_an_unreadable_file_reads_as_empty(tmp_path):
    p = tmp_path / "junk.flac"
    p.write_bytes(b"not audio")
    assert tags.read(str(p)) == ({}, [], 0.0)


def test_joined_names_split_but_bands_with_a_slash_stay_whole():
    assert tags.split_names("Alex One/Brandon Two/Chris Three") == \
        ["Alex One", "Brandon Two", "Chris Three"]
    assert tags.split_names("Ann; Bo") == ["Ann", "Bo"]
    assert tags.split_names("AC/DC") == ["AC/DC"]


# --- scan ---

def test_disc_folders_fold_into_one_album(library):
    folders = album_folders(str(library))
    box = str(library / "Other Band" / "2001 - Box")
    assert box in folders
    assert [os.path.basename(p) for p in folders[box]] == ["01 One.wav", "01 Two.wav"]


def test_scan_indexes_albums_tracks_and_tag_credits(library, db):
    r = scan(db, str(library))
    assert r == {"albums": 3, "read": 3, "removed": 0, "held": ""}
    rows = {a["title"]: a for a in db.con.execute("SELECT * FROM albums")}
    assert rows["Mirror"]["release_mbid"] == REL
    assert rows["Mirror"]["track_count"] == 3
    assert rows["Mirror"]["label"] == "Echo Hall"
    assert rows["Box"]["track_count"] == 2
    credits = db.con.execute("SELECT person, role, source FROM credits ORDER BY person").fetchall()
    assert [tuple(c) for c in credits] == [("Lo End", "instrument", "tag"),
                                           ("Pat Skins", "instrument", "tag"),
                                           ("Tag Producer", "producer", "tag")]


def test_a_rescan_reads_only_what_changed(library, db):
    scan(db, str(library))
    assert scan(db, str(library))["read"] == 0
    db.set_meta("index_version", 1)           # an older reader: reread all
    assert scan(db, str(library))["read"] == 3
    p = library / "Glass Bell" / "2019 - Mirror" / "02 Close.wav"
    os.utime(p, (1, 1))
    assert scan(db, str(library))["read"] == 1
    import shutil
    shutil.rmtree(library / "Other Band")
    r = scan(db, str(library))
    assert r["removed"] == 1
    assert db.con.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 2


def test_a_missing_or_empty_share_keeps_the_index(library, db, tmp_path):
    scan(db, str(library))
    r = scan(db, str(tmp_path / "unmounted"))
    assert r["removed"] == 0 and "missing" in r["held"]
    empty = tmp_path / "empty"
    empty.mkdir()
    r = scan(db, str(empty))
    assert r["removed"] == 0 and r["held"]
    assert db.con.execute("SELECT COUNT(*) FROM albums").fetchone()[0] == 3
    assert scan(db, str(empty), force=True)["removed"] == 3


def test_most_of_a_big_library_missing_is_held_back(db, tmp_path, monkeypatch):
    from lpdiscover import scan as scanmod
    monkeypatch.setattr(scanmod, "MASS_MIN", 2)
    root = tmp_path / "m"
    for name in ("a", "b", "c"):
        (root / name).mkdir(parents=True)
        (root / name / "01.wav").write_bytes(b"")
    scan(db, str(root))
    import shutil
    shutil.rmtree(root / "a")
    shutil.rmtree(root / "b")
    assert scan(db, str(root))["held"]
    shutil.rmtree(root / "c")
    (root / "d").mkdir()
    (root / "d" / "01.wav").write_bytes(b"")
    assert scan(db, str(root))["held"]           # three of three gone
    assert scan(db, str(root), force=True)["removed"] == 3


def test_recently_played_albums_need_a_sitting_of_them(library, db):
    scan(db, str(library))
    ids = {r["title"]: r["id"] for r in db.con.execute("SELECT id, title FROM albums")}
    t = 1_700_000_000
    rows = [(t, REC[0], "", "Glass Bell"), (t + 200, REC[1], "", "Glass Bell"),   # two of three
            (t + 9000, REC[0], "", "Glass Bell"), (t + 9200, REC[1], "", "Glass Bell"),
            (t + 9400, REC[2], "", "Glass Bell"),                                  # a sitting
            (t + 5000, "Rough", "", "glass bell"),        # by name; one track is the album
            (t + 6000, "One", "", "Other Band"),          # one of two: not the album
            (t + 7000, "Elsewhere", "", "Nobody")]
    with db.con:
        db.con.executemany("INSERT INTO listens VALUES (?, ?, ?, ?)", rows)
    assert listens.recent_albums(db) == [(ids["Mirror"], t + 9400), (ids["Demos"], t + 5000)]
    assert listens.recent_albums(db, limit=1) == [(ids["Mirror"], t + 9400)]
    got = TestClient(create_app(db)).get("/api/albums/listened").json()
    assert [(a["title"], a["listened"]) for a in got] == [("Mirror", t + 9400), ("Demos", t + 5000)]


def test_a_recording_on_two_albums_goes_to_the_one_played_then(library, db):
    scan(db, str(library))
    ids = {r["title"]: r["id"] for r in db.con.execute("SELECT id, title FROM albums")}
    with db.con:                       # Box's first track is the same recording as Mirror's
        db.con.execute("UPDATE tracks SET recording_mbid=? WHERE title='One'", (REC[0],))
        db.con.execute("UPDATE tracks SET recording_mbid=? WHERE title='Two'", (REC[2] + "b",))
        db.con.executemany("INSERT INTO listens VALUES (?, ?, '', 'Other Band')",
                           [(100, REC[0]), (300, REC[2] + "b")])
    assert listens.recent_albums(db) == [(ids["Box"], 300)]


def test_tidy_clears_what_deleted_albums_leave(library, db, tmp_path):
    scan(db, str(library))
    data = tmp_path / "data"
    covers, photos = data / "covers", data / "images" / "artist"
    covers.mkdir(parents=True)
    photos.mkdir(parents=True)
    kept_cover, stale_cover, marker = covers / "keep.jpg", covers / "old.jpg", covers / "x.none"
    for f in (kept_cover, stale_cover, marker):
        f.write_bytes(b"x")
    photo = photos / "m.jpg"
    photo.write_bytes(b"x")
    mirror = db.con.execute("SELECT id, path FROM albums WHERE title='Mirror'").fetchone()
    gone = str(library / "Gone Band" / "1999 - Gone")
    with db.con:
        db.con.execute("UPDATE albums SET cover_path=? WHERE id=?", (str(kept_cover), mirror["id"]))
        for key in ("lib:" + mirror["path"], "lib:" + gone, "bc:https://x.bandcamp.com/album/y"):
            db.con.execute("INSERT INTO vibes (key, status, analysed_at) VALUES (?, 'ok', 0)", (key,))
            db.con.execute("INSERT INTO vibe_links (src, dst) VALUES (?, 'https://z')", (key,))
        db.con.execute("INSERT INTO vibe_bandcamp (key, checked_at) VALUES (?, 0)", ("lib:" + gone,))
    folder = str(data / "thumbs")
    live = [thumbs.path_for(str(kept_cover), s, folder) for s in thumbs.SIZES]
    live.append(thumbs.path_for(str(photo), thumbs.SMALL, folder))
    dead = os.path.join(folder, "ab", "ab" + "0" * 38 + ".jpg")
    for f in live + [dead]:
        os.makedirs(os.path.dirname(f), exist_ok=True)
        open(f, "wb").close()
    assert tidy.orphans(db, str(data), min_age=3600) == {"vibes": 1, "covers": 0, "thumbs": 0}
    r = tidy.orphans(db, str(data), min_age=-1)    # old enough now
    assert r == {"vibes": 0, "covers": 1, "thumbs": 1}
    keys = {k for (k,) in db.con.execute("SELECT key FROM vibes")}
    assert keys == {"lib:" + mirror["path"], "bc:https://x.bandcamp.com/album/y"}
    assert db.con.execute("SELECT COUNT(*) FROM vibe_links").fetchone()[0] == 2
    assert db.con.execute("SELECT COUNT(*) FROM vibe_bandcamp").fetchone()[0] == 0
    assert kept_cover.exists() and marker.exists() and not stale_cover.exists()
    assert all(os.path.exists(f) for f in live) and not os.path.exists(dead)


# --- MusicBrainz ---

def test_release_credits_cover_release_recording_and_work_levels():
    credits = mb.release_credits(_release_json())
    seen = {(c["person"], c["role"], c["detail"], c["recording"]) for c in credits}
    assert ("Ann Producer", "producer", "", None) in seen
    assert ("Gil Tar", "instrument", "guitar, piano", REC[0]) in seen
    assert ("Wren Writer", "composer", "", REC[0]) in seen
    assert ("Val Voice", "vocal", "lead vocals", "not-in-this-copy") in seen
    assert not any(c["role"] == "amazon asin" for c in credits)   # url rels are not people


def test_apply_release_matches_tracks_and_skips_ones_not_here(library, db):
    scan(db, str(library))
    album_id = db.con.execute("SELECT id FROM albums WHERE release_mbid=?", (REL,)).fetchone()[0]
    n = mb.apply_release(db, album_id, _release_json())
    rows = db.con.execute("SELECT person, track_id FROM credits WHERE source='mb' "
                          "AND album_id=?", (album_id,)).fetchall()
    assert n == len(rows) == 5            # 2 release + 2 guitar + 1 composer; vocal skipped
    assert "Val Voice" not in {r["person"] for r in rows}


def test_a_merged_recording_matches_by_position_when_title_or_length_agrees(library, db):
    scan(db, str(library))
    album_id = db.con.execute("SELECT id FROM albums WHERE release_mbid=?", (REL,)).fetchone()[0]

    def vocalists(title, length):
        data = _release_json()
        data["media"][0]["tracks"][2].update(title=title, length=length)   # "Ajar", 0.1 s
        mb.apply_release(db, album_id, data)
        return db.con.execute("SELECT COUNT(*) FROM credits WHERE person='Val Voice'").fetchone()[0]
    assert vocalists("AJAR!", 200000) == 1
    assert vocalists("Ajar (remastered)", 2000) == 1
    assert vocalists("Ajar (live)", 200000) == 0
    assert vocalists("Ajar (live)", None) == 0


class _Res(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _opener(answers, seen):
    def open_(req, timeout=None):
        seen.append(req)
        a = answers.pop(0)
        if isinstance(a, int):
            raise urllib.error.HTTPError(req.full_url, a, "x", {"Retry-After": "7"}, None)
        return _Res(json.dumps(a).encode())
    return open_


def test_client_backs_off_on_503_and_names_itself():
    seen, pauses = [], []
    c = mb.Client(version="v1", interval=0, opener=_opener([503, {"id": REL}], seen),
                  sleep=pauses.append)
    assert c.get("release", REL, mb.RELEASE_INC) == (200, {"id": REL})
    assert 7.0 in pauses                   # Retry-After honoured
    assert seen[0].get_header("User-agent").startswith("lp-discover/v1 (")
    assert "inc=" in seen[0].full_url and "fmt=json" in seen[0].full_url


def test_client_returns_other_errors_at_once():
    c = mb.Client(interval=0, opener=_opener([404], []), sleep=lambda s: None)
    assert c.get("release", REL, mb.RELEASE_INC) == (404, None)


def test_fetcher_fills_credits_and_remembers_misses(library, db):
    scan(db, str(library))
    answers = {REL: _release_json()}

    class FakeClient:
        calls = []

        def get(self, kind, mbid, inc):
            self.calls.append(mbid)
            return (200, answers[mbid]) if mbid in answers else (404, None)
    f = mb.Fetcher(db, FakeClient())
    assert sorted(f.pending()) == sorted([REL, "22222222-2222-2222-2222-222222222222"])
    f.run_once()
    assert f.status()["done"] == 1 and f.status()["failed"] == 1
    assert f.pending() == []               # the 404 is remembered too
    assert db.con.execute("SELECT COUNT(*) FROM credits WHERE source='mb'").fetchone()[0] == 5


def _mb_credits(db, release):
    return db.con.execute(
        "SELECT COUNT(*), COUNT(c.track_id) FROM credits c JOIN albums a ON a.id=c.album_id "
        "WHERE c.source='mb' AND a.release_mbid=?", (release,)).fetchone()[:]


def _retag(library, *frames):
    folder = library / "Glass Bell" / "2019 - Mirror"
    for p in folder.glob("*.wav"):
        f = WAVE(str(p))
        for frame in frames:
            f.tags.add(frame)
        f.save()
        os.utime(p, (5, 5))


def test_a_retagged_album_keeps_its_musicbrainz_credits(library, db):
    scan(db, str(library))
    mb.store(db, "release", REL, 200, _release_json())
    mb.Fetcher(db, None).apply_cached()
    assert _mb_credits(db, REL) == (5, 3)
    _retag(library, TALB(encoding=3, text="Mirror, Mirror"))
    assert scan(db, str(library))["read"] == 1
    assert db.con.execute("SELECT title FROM albums WHERE release_mbid=?",
                          (REL,)).fetchone()[0] == "Mirror, Mirror"
    assert _mb_credits(db, REL) == (5, 3)
    scan(db, str(library), full=True)
    assert _mb_credits(db, REL) == (5, 3)


def test_an_album_moved_to_another_release_drops_the_old_credits(library, db):
    scan(db, str(library))
    mb.store(db, "release", REL, 200, _release_json())
    mb.Fetcher(db, None).apply_cached()
    other = "33333333-3333-3333-3333-333333333333"
    _retag(library, TXXX(encoding=3, desc="MusicBrainz Album Id", text=other))
    scan(db, str(library))
    assert db.con.execute("SELECT COUNT(*) FROM credits WHERE source='mb'").fetchone()[0] == 0
    assert other in mb.Fetcher(db, None).pending()


def test_credits_lost_to_older_rescans_come_back_once(library, db):
    scan(db, str(library))
    mb.store(db, "release", REL, 200, _release_json())
    f = mb.Fetcher(db, None)
    f.apply_cached()
    with db.con:
        db.con.execute("DELETE FROM credits WHERE source='mb' AND track_id IS NOT NULL")
        db.con.execute("DELETE FROM meta WHERE key='credits_version'")
    assert f.apply_cached() == 1
    assert _mb_credits(db, REL) == (5, 3)
    assert f.apply_cached() == 0


# --- API ---

@pytest.fixture
def client(library, db):
    scan(db, str(library))
    album_id = db.con.execute("SELECT id FROM albums WHERE release_mbid=?", (REL,)).fetchone()[0]
    mb.apply_release(db, album_id, _release_json())
    return TestClient(create_app(db)), album_id


def test_album_credits_group_and_say_which_tracks(client):
    c, album_id = client
    a = c.get(f"/api/albums/{album_id}").json()
    assert a["title"] == "Mirror" and a["credit_source"] == "mb"
    groups = {g["group"]: g["lines"] for g in a["credits"]}
    assert list(groups) == ["Musicians", "Production", "Writing", "Artwork"]
    gil = groups["Musicians"][0]
    assert (gil["person"], gil["detail"], gil["tracks"]) == ("Gil Tar", "guitar, piano", "1-2")
    assert groups["Production"][0]["tracks"] == ""          # whole album
    # MusicBrainz credits replace the tag ones that repeat them
    assert "Tag Producer" not in json.dumps(a["credits"])
    t1 = a["tracklist"][0]
    assert {x["person"] for x in t1["credits"]} == {"Gil Tar", "Wren Writer"}


def test_an_album_without_mb_shows_its_tag_credits(client):
    c, _ = client
    demo = next(x for x in c.get("/api/albums").json() if x["title"] == "Demos")
    a = c.get(f"/api/albums/{demo['id']}").json()
    assert a["credit_source"] == "tag"
    assert [line["person"] for g in a["credits"] for line in g["lines"]] == ["Lo End", "Pat Skins"]


def test_stats_and_lists(client):
    c, _ = client
    s = c.get("/api/stats").json()
    assert s["people"][0]["albums"] == 1
    assert {"label": "Echo Hall", "albums": 3} in s["labels"]
    assert [x["name"] for x in c.get("/api/artists").json()] == ["Glass Bell", "Other Band"]
    assert [x["title"] for x in c.get("/api/albums", params={"artist": "Glass Bell"}).json()] \
        == ["Demos", "Mirror"]
    st = c.get("/api/status").json()
    assert st["albums"] == 3 and st["tracks"] == 6 and st["with_release_id"] == 2


def test_missing_album_and_cover_are_404(client):
    c, album_id = client
    assert c.get("/api/albums/9999").status_code == 404
    assert c.get(f"/api/albums/{album_id}/cover").status_code == 404   # no art in the fixture


def test_people_link_bands_members_and_albums(client):
    c, album_id = client
    a = c.get(f"/api/albums/{album_id}").json()
    gil = next(p for p in a["cast"] if p["person"] == "Gil Tar")
    assert gil["key"] == GUITARIST and gil["does"] == ["guitar, piano"]
    p = c.get(f"/api/people/{GUITARIST}").json()
    assert p["name"] == "Gil Tar" and p["albums"] == []
    assert [x["title"] for x in p["appears_on"]] == ["Mirror"]
    assert {"role": "guitar", "albums": 1} in p["roles"]      # "guitar, piano" counts as both
    assert "Ann Producer" in {x["person"] for x in p["partners"]}
    # a band known only by name: its albums, and the tag credits on them
    band = c.get("/api/people/n:Glass Bell").json()
    assert [x["title"] for x in band["albums"]] == ["Demos", "Mirror"]
    assert c.get("/api/people/n:Nobody").status_code == 404


def test_a_tag_credit_joins_the_person_musicbrainz_knows(client, db):
    c, album_id = client
    demo = db.con.execute("SELECT id FROM albums WHERE title='Demos'").fetchone()[0]
    db.con.execute("INSERT INTO credits (album_id, track_id, person_mbid, person, role, detail, "
                   "source) VALUES (?, NULL, '', 'Gil Tar', 'instrument', 'guitar', 'tag')",
                   (demo,))
    db.con.commit()
    p = c.get(f"/api/people/{GUITARIST}").json()
    assert {x["title"] for x in p["appears_on"]} == {"Mirror", "Demos"}


def test_related_albums_and_filters(client, db):
    c, album_id = client
    rel = c.get(f"/api/albums/{album_id}/related").json()
    assert [x["title"] for x in rel["more"]] == ["Demos"]
    assert rel["connections"] == []          # nobody else shares people
    assert [x["title"] for x in c.get("/api/albums", params={"label": "Echo Hall",
                                                             "sort": "title"}).json()] \
        == ["Box", "Demos", "Mirror"]
    assert c.get("/api/artists").json()[0]["key"] == "n:Glass Bell"
    assert c.get("/api/labels").json()[0] == {"label": "Echo Hall", "albums": 3, "first": "",
                                              "last": "", "cover": None}


def _graph_library(db):
    """Four bands: A and B share a producer, B and C a singer, D stands alone;
    A and D share only a mastering engineer, which does not count."""
    albums = [(1, "A", "2001-12-12"), (2, "B", "1999-06-01"), (3, "C", "2005-01-01"),
              (4, "D", "2010-01-01")]
    for i, artist, date in albums:
        db.con.execute("INSERT INTO albums (id, path, title, artist, date) VALUES (?, ?, ?, ?, ?)",
                       (i, f"/m/{i}", f"Record {artist}", artist, date))
    credits = [(1, "Pat Producer", "producer", ""), (2, "Pat Producer", "producer", ""),
               (2, "Sam Singer", "vocal", "guest"), (3, "Sam Singer", "vocal", "lead vocals"),
               (1, "Max Master", "mastering", ""), (4, "Max Master", "mastering", "")]
    for album, person, role, detail in credits:
        db.con.execute("INSERT INTO credits (album_id, person, role, detail, source) "
                       "VALUES (?, ?, ?, ?, 'tag')", (album, person, role, detail))
    db.con.commit()


def test_paths_run_through_people_but_not_mastering(db):
    from lpdiscover.graph import Graph
    _graph_library(db)
    g = Graph(db)
    assert g.path("n:A", "n:C") == ["n:A", "n:Pat Producer", "n:B", "n:Sam Singer", "n:C"]
    assert g.path("n:A", "n:D") is None
    assert [k for k, _ in g.threads(min_artists=2)] == ["n:Pat Producer", "n:Sam Singer"]
    assert list(g.neighbours("n:B")) == ["n:A", "n:C"]


def test_discover_api_draws_chains_and_this_week(db, monkeypatch):
    import datetime as dt
    from fastapi.testclient import TestClient
    from lpdiscover.api import create_app

    class Today(dt.date):
        @classmethod
        def today(cls):
            return cls(2026, 12, 10)
    monkeypatch.setattr("lpdiscover.api.datetime.date", Today)
    _graph_library(db)
    c = TestClient(create_app(db))
    p = c.get("/api/path", params={"a": "n:A", "b": "n:C"}).json()
    assert [n["name"] for n in p["nodes"]] == ["A", "Pat Producer", "B", "Sam Singer", "C"]
    assert [link["roles"] for link in p["links"]] == [["producer"], ["producer"],
                                                      ["guest vocals"], ["lead vocals"]]
    assert c.get("/api/path", params={"a": "n:A", "b": "n:D"}).json() is None
    d = c.get("/api/discover", params={"seed": 1}).json()
    assert [(a["title"], a["years"]) for a in d["this_week"]] == [("Record A", 25)]
    assert c.get("/api/people/n:B").json()["neighbours"][0]["name"] == "A"


TOOLISH = "11111111-0000-0000-0000-00000000000a"
SIMILAR_BAND = "22222222-0000-0000-0000-00000000000b"
SIDE_PROJECT = "33333333-0000-0000-0000-00000000000c"
SINGER = "44444444-0000-0000-0000-00000000000d"


def _outside_library(db):
    from lpdiscover import mb
    for i in (1, 2):
        db.con.execute("INSERT INTO albums (id, path, title, artist, artist_mbids) "
                       "VALUES (?, ?, ?, 'Toolish', ?)", (i, f"/m/{i}", f"Record {i}", TOOLISH))
    db.con.commit()
    mb.store(db, "lb-similar", TOOLISH, 200, [
        {"artist_mbid": SIMILAR_BAND, "name": "Similar Band", "score": 900},
        {"artist_mbid": TOOLISH, "name": "Toolish", "score": 800},
        {"artist_mbid": SIDE_PROJECT, "name": "Side Project", "score": 300}])
    mb.store(db, "artist-rels", TOOLISH, 200, {"relations": [
        {"type": "member of band", "direction": "backward",
         "artist": {"id": SINGER, "name": "Sam Singer"}}]})
    mb.store(db, "artist-rels", SINGER, 200, {"relations": [
        {"type": "member of band", "direction": "forward",
         "artist": {"id": TOOLISH, "name": "Toolish"}},
        {"type": "member of band", "direction": "forward",
         "artist": {"id": SIDE_PROJECT, "name": "Side Project"}}]})


def test_candidates_leave_out_the_library_and_add_up_reasons(db):
    from lpdiscover import outside
    _outside_library(db)
    cands = {c["name"]: c for c in outside.candidates(db)}
    assert set(cands) == {"Similar Band", "Side Project"}
    side = cands["Side Project"]
    assert side["because"] == [TOOLISH]
    assert side["members"] == [{"key": SINGER, "name": "Sam Singer",
                                "of": {"key": TOOLISH, "name": "Toolish"}}]


def test_albums_skip_live_and_compilations_and_pick_a_start():
    from lpdiscover import outside
    albums = outside.albums_of({"release-groups": [
        {"id": "a", "title": "Debut", "primary-type": "Album", "first-release-date": "2001",
         "rating": {"votes-count": 3}},
        {"id": "b", "title": "Classic", "primary-type": "Album", "first-release-date": "2004-02-01",
         "rating": {"votes-count": 9}},
        {"id": "c", "title": "Live", "primary-type": "Album", "secondary-types": ["Live"]},
        {"id": "d", "title": "Early", "primary-type": "EP", "first-release-date": "1999"}]})
    assert [a["id"] for a in albums] == ["d", "a", "b"]
    assert outside.start_here(albums)["id"] == "b"


def test_listen_links_prefer_the_artists_own_pages():
    from lpdiscover.api import listen_links
    links = listen_links("m", "A B", {"relations": [
        {"type": "bandcamp", "url": {"resource": "https://ab.bandcamp.com/"}},
        {"type": "free streaming", "url": {"resource": "https://open.spotify.com/artist/x"}},
        {"type": "streaming", "url": {"resource": "https://tidal.com/artist/1"}},
        {"type": "official homepage", "url": {"resource": "https://soundcloud.com/ab"}},
        {"type": "official homepage", "url": {"resource": "https://ab.example/"}}]})
    names = [x["name"] for x in links]
    assert names == ["Bandcamp", "Website", "YouTube", "ListenBrainz", "MusicBrainz"]
    assert [(x["name"], x["url"]) for x in links][:3] == [
        ("Bandcamp", "https://ab.bandcamp.com/"), ("Website", "https://ab.example/"),
        ("YouTube", "https://www.youtube.com/results?search_query=A%20B%20band")]


def test_scout_fetches_sources_then_details(db):
    from lpdiscover import outside

    class Fake:
        def __init__(self):
            self.urls = []

        def fetch(self, url, body=None):
            self.urls.append(url)
            if "similar" in url:
                return 200, [{"artist_mbid": SIMILAR_BAND, "name": "Similar Band", "score": 1}]
            return 200, [{"artist_mbid": SIMILAR_BAND, "total_user_count": 1200}]

        def get(self, kind, mbid, inc):
            self.urls.append(f"{kind}/{mbid}?{inc}")
            return 200, {"relations": []}

        def browse(self, kind, query):
            self.urls.append(f"{kind}?{query}")
            return 200, {"release-groups": []}

    class Describer:
        described = []

        def fetch_one(self, kind, mbid):
            self.described.append(mbid)
            db.con.execute("INSERT INTO info (kind, mbid, status, data, image, fetched_at) "
                           "VALUES (?, ?, 200, '{}', '', ?)", (kind, mbid, __import__("time").time()))
            db.con.commit()
    _outside_library(db)
    db.con.execute("DELETE FROM mb_cache")
    db.con.commit()
    lb, client, desc = Fake(), Fake(), Describer()
    outside.Scout(db, client, lb, desc).run_once()
    assert any(TOOLISH in u and "similar" in u for u in lb.urls)
    assert f"artist/{TOOLISH}?artist-rels" in client.urls
    assert desc.described == [SIMILAR_BAND]
    assert outside.load_kind(db, "lb-pop")[SIMILAR_BAND]["total_user_count"] == 1200


def test_what_bandcamp_fans_also_bought_is_found_on_musicbrainz_and_suggested(db):
    """The fans of Toolish's records also bought an Otolith album (on the
    band's own Bandcamp) and a Grey Band album (on a label's): the scout
    finds both on MusicBrainz, and they come up beyond the library."""
    from fastapi.testclient import TestClient
    from lpdiscover import mb, outside
    from lpdiscover.api import create_app
    otolith, grey = "0707070a-0000-0000-0000-000000000001", "0707070a-0000-0000-0000-000000000002"
    _outside_library(db)
    db.con.executemany("INSERT INTO vibe_links (src, dst, artist, title) VALUES (?, ?, ?, ?)", [
        ("lib:/m/1", "https://theotolith.bandcamp.com/album/folium-limina", "The Otolith", "F"),
        ("lib:/m/2", "https://theotolith.bandcamp.com/album/folium-limina", "The Otolith", "F"),
        ("lib:/m/1", "https://somelabel.bandcamp.com/album/grey", "Grey Band", "Grey"),
        ("lib:/m/1", "https://somelabel.bandcamp.com/album/common", "Common Name", "C"),
        ("lib:/m/1", "https://toolish.bandcamp.com/album/r", "Toolish", "Record 3")])
    db.con.commit()

    class Client:
        urls = []

        def fetch(self, url, body=None):
            self.urls.append(url)
            if "/url?" in url and "theotolith" in url:
                return 200, {"relations": [{"type": "bandcamp",
                                            "artist": {"id": otolith, "name": "The Otolith"}}]}
            if "/url?" in url:
                return 404, None
            if "Grey" in urllib.parse.unquote(url):
                return 200, {"artists": [{"id": grey, "name": "Grey Band"},
                                         {"id": "x", "name": "Grey Band Tribute"}]}
            return 200, {"artists": [{"id": "a", "name": "Common Name"},
                                     {"id": "b", "name": "Common Name"}]}

    scout = outside.Scout(db, Client(), None, None)
    for item in [(outside.bandcamp_key(u, n), u, n) for u, n in (
            ("https://theotolith.bandcamp.com/album/folium-limina", "The Otolith"),
            ("https://somelabel.bandcamp.com/album/grey", "Grey Band"),
            ("https://somelabel.bandcamp.com/album/common", "Common Name"))]:
        scout._fans(item)
    assert mb.cached(db, "bc-artist", "somelabel.bandcamp.com|commonname")[0] == 404   # two of them
    cands = {c["name"]: c for c in outside.candidates(db)}
    both = cands["The Otolith"]["sources"][TOOLISH]["fans"]     # fans of both records
    one = cands["Grey Band"]["sources"][TOOLISH]["fans"]        # fans of one of the two
    assert both > 0 and one == pytest.approx(both / 2)
    assert "Toolish" not in cands and "Common Name" not in cands
    mb.store(db, "rg-browse", otolith, 200, {"release-groups": [
        {"id": "11111111-2222-3333-4444-000000000001", "title": "Folium Limina",
         "primary-type": "Album", "first-release-date": "2022"}]})
    db.con.execute("INSERT INTO info (kind, mbid, status, data, image, fetched_at) "
                   "VALUES ('artist', ?, 200, ?, '', ?)",
                   (otolith, json.dumps({"name": "The Otolith"}), time.time()))
    db.con.commit()
    got = TestClient(create_app(db)).get("/api/albums/1/beyond").json()["albums"]
    assert ("The Otolith", "Folium Limina", "Toolish fans bought it") in \
        [(x["artist"], x["album"]["title"], x["why"]) for x in got]
    assert next(x for x in got if x["artist"] == "The Otolith")["mbid"] == otolith


def test_a_small_bill_counts_more_than_a_festival(db):
    from lpdiscover import mb, outside
    _outside_library(db)
    opener, fest = "55555555-0000-0000-0000-00000000000e", "66666666-0000-0000-0000-00000000000f"
    crowd = [{"target-type": "artist", "artist": {"id": f"77777777-0000-0000-0000-0000000000{i:02d}",
                                                  "name": f"Act {i}"}} for i in range(20)]
    me = {"target-type": "artist", "artist": {"id": TOOLISH, "name": "Toolish"}}
    mb.store(db, "events", TOOLISH, 200, {"events": [
        {"name": "Toolish tour, Leeds", "type": "Concert", "life-span": {"begin": "2019-03-02"},
         "relations": [me, {"target-type": "artist", "artist": {"id": opener, "name": "Opener"}}]},
        {"name": "Big Fest", "type": "Festival", "life-span": {"begin": "2019-07-01"},
         "relations": [me, {"target-type": "artist", "artist": {"id": fest, "name": "Fest Act"}},
                       *crowd]}]})
    cands = {c["name"]: c for c in outside.candidates(db)}
    assert cands["Opener"]["score"] > 10 * cands["Fest Act"]["score"]
    assert cands["Opener"]["shows"][0]["name"] == "Toolish tour, Leeds"
    assert cands["Opener"]["shows"][0]["small"] and not cands["Fest Act"]["shows"][0]["small"]


def test_the_most_played_album_is_where_to_start():
    from lpdiscover import outside
    albums = outside.albums_of({"release-groups": [
        {"id": "a", "title": "Rated", "primary-type": "Album", "rating": {"votes-count": 9}},
        {"id": "b", "title": "Played", "primary-type": "Album"}]},
        [{"id": "b", "listeners": 500}, {"id": "a", "listeners": 20}])
    assert outside.start_here(albums)["id"] == "b"


def test_answers_go_stale_and_a_failed_refresh_keeps_the_old_one(db):
    import time
    from lpdiscover import mb, outside
    mb.store(db, "events", "fresh", 200, {"events": []})
    mb.store(db, "events", "stale", 200, {"events": [{"name": "old"}]})
    mb.store(db, "events", "failed", 503, None)
    db.con.execute("UPDATE mb_cache SET fetched_at=? WHERE mbid='stale'", (time.time() - 40 * 86400,))
    db.con.commit()
    assert outside.fetched(db, "events", retry_after=86400) == {"fresh", "failed"}
    outside.store(db, "events", "stale", 0, None)
    assert mb.cached(db, "events", "stale") == (200, {"events": [{"name": "old"}]})
    outside.store(db, "events", "stale", 200, {"events": []})
    assert "stale" in outside.fetched(db, "events", retry_after=86400)


def test_a_scan_wakes_the_scout(db):
    import time
    from fastapi.testclient import TestClient
    from lpdiscover.api import create_app

    class Scout:
        woken = 0

        def wake(self):
            self.woken += 1

        def status(self):
            return None
    scout = Scout()
    c = TestClient(create_app(db, scanner=lambda: {"albums": 0}, scout=scout))
    c.post("/api/scan")
    for _ in range(100):
        if scout.woken:
            break
        time.sleep(0.02)
    assert scout.woken == 1


def _listen(at, mbid, artist, track="t"):
    return {"listened_at": at, "track_metadata": {
        "artist_name": artist, "track_name": track,
        "mbid_mapping": {"artist_mbids": [mbid] if mbid else [], "recording_mbid": f"r{at}"}}}


def test_listens_sync_fetches_everything_once_then_only_whats_new(db):
    from lpdiscover import listens

    class LB:
        def __init__(self, held):
            self.held, self.urls = held, []

        def fetch(self, url, body=None):
            self.urls.append(url)
            if "validate" in url:
                return 200, {"valid": True, "user_name": "me"}
            max_ts = int(url.split("max_ts=")[1]) if "max_ts=" in url else 10 ** 12
            page = sorted((x for x in self.held if x["listened_at"] < max_ts),
                          key=lambda x: -x["listened_at"])[:1000]
            return 200, {"payload": {"listens": page}}
    held = [_listen(t, TOOLISH, "Toolish") for t in range(1, 2501)]
    lb = LB(held)
    assert listens.sync(db, lb) == 2500
    assert sum("listens?" in u for u in lb.urls) == 4      # three full pages, one empty
    lb.held = held + [_listen(3000, TOOLISH, "Toolish")]
    lb.urls = []
    assert listens.sync(db, lb) == 1
    assert len(lb.urls) == 1 and db.get_meta("listenbrainz_user") == "me"


def _two_artists(db, now):
    """Toolish (3 albums, never played) and Played (1 album) each point at
    one similar band."""
    from lpdiscover import mb
    played = "88888888-0000-0000-0000-000000000001"
    for i, (artist, mbid) in enumerate([("Toolish", TOOLISH)] * 3 + [("Played", played)]):
        db.con.execute("INSERT INTO albums (id, path, title, artist, artist_mbids) "
                       "VALUES (?, ?, ?, ?, ?)", (i + 1, f"/m/{i}", f"R{i}", artist, mbid))
    db.con.commit()
    mb.store(db, "lb-similar", TOOLISH, 200, [{"artist_mbid": SIMILAR_BAND, "name": "Like Toolish",
                                               "score": 1}])
    mb.store(db, "lb-similar", played, 200, [{"artist_mbid": SIDE_PROJECT, "name": "Like Played",
                                              "score": 1}])
    return played


def test_what_you_play_outweighs_what_you_hold(db):
    import time
    from lpdiscover import outside
    now = time.time()
    played = _two_artists(db, now)
    assert [c["name"] for c in outside.candidates(db)] == ["Like Toolish", "Like Played"]
    db.con.executemany("INSERT INTO listens VALUES (?, ?, ?, ?)",
                       [(int(now) - i * 3600, f"r{i}", "", "played") for i in range(20)])
    db.con.commit()                       # no ids: matched by name, case aside
    cands = outside.candidates(db)
    assert [c["name"] for c in cands] == ["Like Played", "Like Toolish"]
    assert cands[0]["because"] == [played]


def test_lately_beats_long_ago(db):
    import time
    from lpdiscover import outside
    now = time.time()
    played = _two_artists(db, now)
    years = 3 * 365 * 86400
    rows = [(int(now) - years - i, f"a{i}", TOOLISH, "Toolish") for i in range(300)]
    rows += [(int(now) - 20 * 86400 - i, f"b{i}", played, "Played") for i in range(30)]
    db.con.executemany("INSERT INTO listens VALUES (?, ?, ?, ?)", rows)
    db.con.commit()
    assert outside.candidates(db)[0]["name"] == "Like Played"


def test_a_long_tour_together_has_diminishing_returns(db):
    from lpdiscover import mb, outside
    _outside_library(db)
    opener = "55555555-0000-0000-0000-00000000000e"
    me = {"target-type": "artist", "artist": {"id": TOOLISH, "name": "Toolish"}}
    them = {"target-type": "artist", "artist": {"id": opener, "name": "Opener"}}
    mb.store(db, "events", TOOLISH, 200, {"events": [
        {"name": f"Toolish tour {i}", "type": "Concert", "relations": [me, them]} for i in range(30)]})
    opener_score = {c["name"]: c for c in outside.candidates(db)}["Opener"]
    assert len(opener_score["shows"]) == 30
    assert 2 * outside.SHOW_WEIGHT < outside.tour_weight(30 * outside.SHOW_WEIGHT) < 3 * outside.SHOW_WEIGHT


def test_rating_an_album_survives_a_rescan_and_sorts(db):
    from fastapi.testclient import TestClient
    from lpdiscover.api import create_app
    for i, rg in ((1, "rg-one"), (2, "")):
        db.con.execute("INSERT INTO albums (id, path, title, artist, releasegroup_mbid) "
                       "VALUES (?, ?, ?, 'A', ?)", (i, f"/m/{i}", f"R{i}", rg))
    db.con.commit()
    c = TestClient(create_app(db))
    assert c.put("/api/albums/2/rating", json={"rating": 9}).json() == {"rating": 9}
    assert c.put("/api/albums/1/rating", json={"rating": 4}).status_code == 200
    for bad in (11, -1, 7.5, "8", True):
        assert c.put("/api/albums/1/rating", json={"rating": bad}).status_code == 422
    assert c.put("/api/albums/9/rating", json={"rating": 3}).status_code == 404
    assert [a["rating"] for a in c.get("/api/albums", params={"sort": "rating"}).json()] == [9, 4]
    # a rescan that gives album 1 a new id (same release group) keeps its rating
    db.con.execute("DELETE FROM albums WHERE id=1")
    db.con.execute("INSERT INTO albums (id, path, title, artist, releasegroup_mbid) "
                   "VALUES (5, '/moved/1', 'R1', 'A', 'rg-one')")
    db.con.commit()
    assert c.get("/api/albums/5").json()["rating"] == 4
    c.put("/api/albums/5/rating", json={"rating": None})
    assert c.get("/api/albums/5").json()["rating"] is None


def test_ratings_weigh_artists_up_and_down(db):
    import time
    from lpdiscover import outside
    now = time.time()
    played = _two_artists(db, now)
    assert [c["name"] for c in outside.candidates(db)] == ["Like Toolish", "Like Played"]
    db.con.execute("INSERT INTO ratings VALUES ('path:/m/3', 10, 0)")     # Played's album
    db.con.execute("INSERT INTO ratings VALUES ('path:/m/0', 1, 0)")      # one of Toolish's
    db.con.commit()
    assert outside.artist_ratings(db) == {played: 10, TOOLISH: 1}
    assert [c["name"] for c in outside.candidates(db)] == ["Like Played", "Like Toolish"]
    assert outside.rating_factor(5) == 1 and outside.rating_factor(10) == 4


def test_an_artist_you_have_is_never_suggested_even_without_ids(db):
    from lpdiscover import mb, outside
    _outside_library(db)
    tides = "99999999-0000-0000-0000-000000000001"
    db.con.execute("INSERT INTO albums (id, path, title, artist) "
                   "VALUES (9, '/m/9', 'Empire Theory', 'Tides Of Man')")
    db.con.commit()
    mb.store(db, "lb-similar", TOOLISH, 200, [
        {"artist_mbid": tides, "name": "Tides of Man", "score": 900},
        {"artist_mbid": SIMILAR_BAND, "name": "Similar Band", "score": 800}])
    assert "Tides of Man" not in [c["name"] for c in outside.candidates(db)]


def test_an_album_without_ids_takes_its_artist_from_your_listens(db):
    from lpdiscover import outside
    tides = "99999999-0000-0000-0000-000000000001"
    db.con.execute("INSERT INTO albums (id, path, title, artist) "
                   "VALUES (9, '/m/9', 'Empire Theory', 'Tides Of Man')")
    db.con.executemany("INSERT INTO listens VALUES (?, ?, ?, 'Tides of Man')",
                       [(i, f"r{i}", tides) for i in range(3)])
    db.con.commit()
    assert outside.library_artists(db) == {tides: ("Tides Of Man", 1)}


def test_an_album_page_suggests_albums_beyond_the_library(db):
    import json
    import time
    from fastapi.testclient import TestClient
    from lpdiscover import mb
    from lpdiscover.api import create_app
    _outside_library(db)
    db.con.execute("INSERT INTO info (kind, mbid, status, data, image, fetched_at) "
                   "VALUES ('artist', ?, 200, ?, '', ?)",
                   (SIMILAR_BAND, json.dumps({"name": "Similar Band", "genres": ["rock"]}), time.time()))
    db.con.commit()
    mb.store(db, "rg-browse", SIMILAR_BAND, 200, {"release-groups": [
        {"id": "11111111-2222-3333-4444-555555555555", "title": "Big One",
         "primary-type": "Album", "first-release-date": "2005", "rating": {"votes-count": 4}}]})

    class Scout:
        wanted = []

        def want(self, mbids):
            self.wanted += mbids
    scout = Scout()
    d = TestClient(create_app(db, scout=scout)).get("/api/albums/1/beyond").json()
    assert [(x["artist"], x["album"]["title"], x["why"]) for x in d["albums"]] == [
        ("Similar Band", "Big One", "Like Toolish")]
    assert d["pending"] == 1 and scout.wanted == [SIDE_PROJECT]   # not fetched yet


def test_album_tagged_without_an_artist_id_is_on_its_artists_page(db):
    """Allomaternal by Stolas had no artist id in its tags; it belongs on the
    page the other Stolas albums are on, and in one artists entry."""
    band = "77777777-0000-0000-0000-000000000001"
    rows = [(1, "/m/0", "Living Creatures", "Stolas", band),
            (2, "/m/1", "Allomaternal", "stolas", ""),
            (3, "/m/2", "Split", "Stolas", f"{band} 77777777-0000-0000-0000-000000000002")]
    db.con.executemany("INSERT INTO albums (id, path, title, artist, artist_mbids) "
                       "VALUES (?, ?, ?, ?, ?)", rows)
    db.con.commit()
    c = TestClient(create_app(db))
    assert {a["title"] for a in c.get(f"/api/people/{band}").json()["albums"]} == \
        {"Living Creatures", "Allomaternal", "Split"}
    assert c.get("/api/albums/2").json()["artist_key"] == band
    assert [(a["key"], a["albums"]) for a in c.get("/api/artists").json()] == [(band, 3)]


def test_covers_are_served_at_the_size_they_are_shown(tmp_path, db):
    """A big scan goes out as a thumbnail, made once and kept; ?w=1200 for
    the album page's own cover."""
    from PIL import Image
    big = tmp_path / "cover.jpg"
    Image.new("RGB", (3000, 3000), (120, 80, 40)).save(big, quality=95)
    db.con.execute("INSERT INTO albums (id, path, title, artist, cover_path) "
                   "VALUES (1, '/m/a', 'A', 'B', ?)", (str(big),))
    db.con.commit()
    c = TestClient(create_app(db, {"data_dir": str(tmp_path / "data")}))
    small = c.get("/api/albums/1/cover")
    assert small.status_code == 200
    assert Image.open(io.BytesIO(small.content)).size == (512, 512)
    assert Image.open(io.BytesIO(c.get("/api/albums/1/cover?w=1200").content)).size == (1200, 1200)
    made = list((tmp_path / "data" / "thumbs").rglob("*.jpg"))
    assert len(made) == 2
    c.get("/api/albums/1/cover")                  # kept, not made again
    assert len(list((tmp_path / "data" / "thumbs").rglob("*.jpg"))) == 2
