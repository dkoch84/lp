"""SQLite storage for lp-discover: the tag index, the MusicBrainz cache and the
credits drawn from both.

One file, opened per thread (sqlite3 connections are not shared across
threads). WAL mode lets the web API read while the scanner or the MusicBrainz
fetcher writes.

Tables:
    albums, tracks     the library as its tags describe it
    mb_cache           raw MusicBrainz JSON by (kind, mbid), kept as fetched
    credits            who did what on an album or a track, from tags and
                       from MusicBrainz relationships (source says which)
    info               artists and release groups as MusicBrainz and
                       Wikipedia describe them (lpdiscover/info.py)
"""
import os
import sqlite3
import threading

SCHEMA = """
CREATE TABLE IF NOT EXISTS albums (
    id               INTEGER PRIMARY KEY,
    path             TEXT NOT NULL UNIQUE,   -- folder holding the tracks
    title            TEXT NOT NULL DEFAULT '',
    artist           TEXT NOT NULL DEFAULT '', -- album artist as credited
    artist_sort      TEXT NOT NULL DEFAULT '',
    artist_mbids     TEXT NOT NULL DEFAULT '', -- space separated
    release_mbid     TEXT NOT NULL DEFAULT '',
    releasegroup_mbid TEXT NOT NULL DEFAULT '',
    date             TEXT NOT NULL DEFAULT '',
    original_date    TEXT NOT NULL DEFAULT '',
    label            TEXT NOT NULL DEFAULT '',
    catalog_number   TEXT NOT NULL DEFAULT '',
    release_type     TEXT NOT NULL DEFAULT '',
    country          TEXT NOT NULL DEFAULT '',
    media            TEXT NOT NULL DEFAULT '',
    genre            TEXT NOT NULL DEFAULT '',
    cover_path       TEXT,
    track_count      INTEGER NOT NULL DEFAULT 0,
    duration         REAL NOT NULL DEFAULT 0,
    seen_at          REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_albums_release ON albums(release_mbid);

CREATE TABLE IF NOT EXISTS tracks (
    id             INTEGER PRIMARY KEY,
    album_id       INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    path           TEXT NOT NULL UNIQUE,
    mtime          REAL NOT NULL DEFAULT 0,
    title          TEXT NOT NULL DEFAULT '',
    artist         TEXT NOT NULL DEFAULT '',
    artist_mbids   TEXT NOT NULL DEFAULT '',
    recording_mbid TEXT NOT NULL DEFAULT '',
    disc_no        INTEGER NOT NULL DEFAULT 0,
    track_no       INTEGER NOT NULL DEFAULT 0,
    duration       REAL NOT NULL DEFAULT 0,
    tag_credits    TEXT NOT NULL DEFAULT '[]'  -- JSON [[role, name, detail], ...]
);
CREATE INDEX IF NOT EXISTS idx_tracks_album ON tracks(album_id);
CREATE INDEX IF NOT EXISTS idx_tracks_recording ON tracks(recording_mbid);

CREATE TABLE IF NOT EXISTS mb_cache (
    kind       TEXT NOT NULL,          -- release | artist | ...
    mbid       TEXT NOT NULL,
    status     INTEGER NOT NULL,       -- HTTP status of the last fetch
    json       TEXT,                   -- body when status is 200
    fetched_at REAL NOT NULL,
    PRIMARY KEY (kind, mbid)
);

-- One row per credit. track_id NULL means the whole album. role is the
-- MusicBrainz relationship type or the tag name (producer, engineer, mix,
-- instrument, vocal, composer, ...); detail carries the instrument or other
-- attributes ("guitar", "lead vocals").
CREATE TABLE IF NOT EXISTS credits (
    album_id    INTEGER NOT NULL REFERENCES albums(id) ON DELETE CASCADE,
    track_id    INTEGER REFERENCES tracks(id) ON DELETE CASCADE,
    person_mbid TEXT NOT NULL DEFAULT '',
    person      TEXT NOT NULL,
    role        TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    source      TEXT NOT NULL            -- 'mb' or 'tag'
);
CREATE INDEX IF NOT EXISTS idx_credits_album ON credits(album_id);
CREATE INDEX IF NOT EXISTS idx_credits_person ON credits(person_mbid, person);

-- The credits to show: an album's MusicBrainz credits when it has any (Picard
-- copied its credit tags from there, so tags would only repeat them), else
-- whatever its tags carry.
CREATE VIEW IF NOT EXISTS album_credits AS
    SELECT c.* FROM credits c
    WHERE c.source = 'mb'
       OR NOT EXISTS (SELECT 1 FROM credits m WHERE m.album_id = c.album_id AND m.source = 'mb');

-- album_credits with one key per person: their MusicBrainz id, else the id
-- the same name has elsewhere (a tag credit for someone MusicBrainz knows),
-- else 'n:' and the name.
CREATE VIEW IF NOT EXISTS credit_people AS
    WITH known AS (SELECT person, MIN(person_mbid) AS mbid FROM credits
                   WHERE person_mbid != '' GROUP BY person)
    SELECT ac.*, COALESCE(NULLIF(ac.person_mbid, ''), k.mbid, 'n:' || ac.person) AS person_key
    FROM album_credits ac LEFT JOIN known k ON k.person = ac.person;

-- Artists and release groups beyond the tags: data is the JSON the UI uses
-- (type, origin, genres, the Wikipedia introduction); image is the artist
-- photo's file name under images/artist/, or ''.
CREATE TABLE IF NOT EXISTS info (
    kind       TEXT NOT NULL,          -- artist | release-group
    mbid       TEXT NOT NULL,
    status     INTEGER NOT NULL,       -- HTTP status of the MusicBrainz lookup
    data       TEXT,
    image      TEXT NOT NULL DEFAULT '',
    fetched_at REAL NOT NULL,
    PRIMARY KEY (kind, mbid)
);

-- Your listens from ListenBrainz (with a token), newest synced on top; they
-- weight recommendations by what you actually play, and how lately.
CREATE TABLE IF NOT EXISTS listens (
    listened_at  INTEGER NOT NULL,     -- unix time
    recording    TEXT NOT NULL,        -- recording mbid, else the track name
    artist_mbids TEXT NOT NULL DEFAULT '',   -- space-separated
    artist       TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (listened_at, recording)
);

-- Your album ratings, 0 to 10. Keyed by release group when the tags carry
-- one, else by folder (see RATING_KEY), so a rescan never loses them.
CREATE TABLE IF NOT EXISTS ratings (
    key      TEXT PRIMARY KEY,
    rating   INTEGER NOT NULL CHECK (rating BETWEEN 0 AND 10),
    rated_at REAL NOT NULL
);

-- The vibe of an album, from its sound (lpdiscover/vibe.py). key is
-- lib:<album folder> for the library, bc:<album page> for an album heard on
-- Bandcamp, yt:<artist mbid>/<release group mbid> for one heard on YouTube.
-- vec is the mean Discogs-EffNet embedding (float32), styles its 400 style
-- scores and moods its MTG-Jamendo mood and theme scores (float16).
CREATE TABLE IF NOT EXISTS vibes (
    key         TEXT PRIMARY KEY,
    status      TEXT NOT NULL,         -- ok | none (no audio found) | error
    source      TEXT NOT NULL DEFAULT '',   -- file | bandcamp | youtube
    artist      TEXT NOT NULL DEFAULT '',
    title       TEXT NOT NULL DEFAULT '',
    artist_mbid TEXT NOT NULL DEFAULT '',
    rg_mbid     TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',   -- its Bandcamp page, when known
    art         TEXT NOT NULL DEFAULT '',   -- Bandcamp art id
    tags        TEXT NOT NULL DEFAULT '[]', -- Bandcamp tags (JSON)
    year        TEXT NOT NULL DEFAULT '',
    vec         BLOB,
    styles      BLOB,
    moods       BLOB,
    spread      REAL,                  -- how far its tracks stray from its mean
    tracks      INTEGER NOT NULL DEFAULT 0,
    depth       INTEGER NOT NULL DEFAULT 0, -- also-bought steps from the library
    error       TEXT NOT NULL DEFAULT '',
    analysed_at REAL NOT NULL
);

-- Bandcamp's "fans also bought" from one album (a vibes key) to another
-- (its page), with what the link says about the other.
CREATE TABLE IF NOT EXISTS vibe_links (
    src    TEXT NOT NULL,
    dst    TEXT NOT NULL,
    artist TEXT NOT NULL DEFAULT '',
    title  TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (src, dst)
);

-- Where a library album was looked for on Bandcamp, and when.
CREATE TABLE IF NOT EXISTS vibe_bandcamp (
    key        TEXT PRIMARY KEY,       -- lib:<album folder>
    url        TEXT NOT NULL DEFAULT '',   -- '' when not found
    checked_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


# An album's key in ratings, as SQL over albums aliased a, and in Python.
RATING_KEY = ("CASE WHEN a.releasegroup_mbid != '' THEN 'rg:' || a.releasegroup_mbid "
              "ELSE 'path:' || a.path END")


def rating_key(album):
    rg = album["releasegroup_mbid"]
    return f"rg:{rg}" if rg else f"path:{album['path']}"


def connect(path):
    """Open (and create) the database. Each thread opens its own."""
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    con = sqlite3.connect(path, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA foreign_keys=ON")
    con.executescript(SCHEMA)
    return con


class Database:
    """Hands each thread its own connection to one database file."""

    def __init__(self, path):
        self.path = path
        self._local = threading.local()
        connect(path).close()          # create the schema once, up front

    @property
    def con(self):
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = connect(self.path)
        return con

    def get_meta(self, key, default=None):
        row = self.con.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key, value):
        with self.con:
            self.con.execute("INSERT INTO meta(key, value) VALUES (?, ?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                             (key, str(value)))
