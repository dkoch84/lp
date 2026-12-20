"""Index the library from its tags.

An album is a folder of audio files; disc subfolders ("CD1", "Disc 2") fold
into their parent so a two-disc set is one album. A folder whose files have
not changed since the last scan (same names, same mtimes) is not read again,
so a rescan of an unchanged library only lists folders.

Album fields come from the first track that has them (album tags are the same
on every track of a Picard-tagged release); credits found in tags are written
to ``credits`` with source 'tag'. A reread album gets its MusicBrainz credits
again from the cache, since its tracks, or its release, may have changed.
"""
import json
import os
import re
import time

from lpcore.covers import find_cover
from lpcore.tracks import AUDIO_EXTENSIONS, natural_key

from lpdiscover import mb
from lpdiscover import tags as tagmod

_DISC_DIR = re.compile(r"^(cd|disc|disk|side)\s*[-_ ]?\s*\w{1,3}$", re.I)



def _label(name):
    """MusicBrainz's placeholder labels ('[no label]') are no label."""
    return "" if name.startswith("[") and name.endswith("]") else name

def _audio(name):
    return os.path.splitext(name)[1].lower() in AUDIO_EXTENSIONS


def album_folders(root):
    """{album folder: [track paths in order]}, disc subfolders folded in."""
    albums = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort(key=natural_key)
        files = sorted((f for f in filenames if _audio(f)), key=natural_key)
        if not files:
            continue
        key = dirpath
        if _DISC_DIR.match(os.path.basename(dirpath)) and os.path.dirname(dirpath) != root:
            key = os.path.dirname(dirpath)
        albums.setdefault(key, []).extend(os.path.join(dirpath, f) for f in files)
    return albums


def _mtime(path):
    try:
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


# Bump when what is read from tags changes: the next scan rereads everything.
INDEX_VERSION = 2

# A scan that would drop more than this share of a library at least
# MASS_MIN albums big keeps them instead: an unmounted or half-mounted music
# share reads as missing folders, not as albums deleted. Emptying the whole
# index is held back at any size.
MASS_SHARE = 0.5
MASS_MIN = 20


def scan(db, root, covers_dir=None, progress=None, full=False, force=False):
    """Bring the index in line with the folder tree under root.

    Returns {"albums", "read", "removed", "held"}: albums found, album
    folders whose tags were (re)read, albums dropped because their folder is
    gone, and why missing albums were kept instead ('' when none were). An
    empty or mostly missing tree is held back (see MASS_SHARE) unless force.
    progress(done, total) is called as folders are visited."""
    con = db.con
    if str(db.get_meta("index_version", "")) != str(INDEX_VERSION):
        full = True
    folders = album_folders(root)
    known = {r["path"]: r["id"] for r in con.execute("SELECT id, path FROM albums")}
    indexed = {}                       # album folder -> {track path: mtime}
    for r in con.execute("SELECT a.path AS folder, t.path, t.mtime "
                         "FROM tracks t JOIN albums a ON a.id = t.album_id"):
        indexed.setdefault(r["folder"], {})[r["path"]] = r["mtime"]
    now = time.time()
    read = 0
    total = len(folders)
    for n, (folder, paths) in enumerate(sorted(folders.items())):
        if progress:
            progress(n, total)
        current = {p: _mtime(p) for p in paths}
        if not full and indexed.get(folder) == current:
            continue
        album_id, release = _index_album(con, folder, paths, current, covers_dir, now)
        status, data = (release and mb.cached(db, "release", release)) or (None, None)
        if status == 200 and data:
            mb.apply_release(db, album_id, data)
        read += 1
    gone = [p for p in known if p not in folders]
    held = "" if force else _hold(root, len(known), len(gone))
    if held:
        gone = []
    with con:
        for p in gone:
            con.execute("DELETE FROM albums WHERE path=?", (p,))
    if progress:
        progress(total, total)
    db.set_meta("scanned_at", time.time())
    db.set_meta("index_version", INDEX_VERSION)
    return {"albums": total, "read": read, "removed": len(gone), "held": held}


def _hold(root, known, gone):
    """Why removing gone of known albums looks like a missing share, not a
    deletion: '' when it does not."""
    if not gone:
        return ""
    if not os.path.isdir(root):
        return f"{root} is missing: kept {gone} albums"
    if gone == known:
        return f"no albums under {root}: kept all {gone}"
    if known >= MASS_MIN and gone > known * MASS_SHARE:
        return f"{gone} of {known} albums missing under {root}: kept them"
    return ""


def _index_album(con, folder, paths, mtimes, covers_dir, now):
    """Read one album's tags into the index; its (id, release id)."""
    rows = []
    album = {}
    for p in paths:
        fields, credits, duration = tagmod.read(p)
        rows.append((p, fields, credits, duration))
        if not album.get("title") and tagmod.first(fields, "album"):
            album = fields
    f = album or (rows[0][1] if rows else {})
    first = tagmod.first
    values = dict(
        path=folder,
        title=first(f, "album") or os.path.basename(folder),
        artist=first(f, "albumartist") or first(f, "artist"),
        artist_sort=first(f, "albumartistsort") or first(f, "artistsort"),
        artist_mbids=" ".join(f.get("musicbrainz_albumartistid")
                              or f.get("musicbrainz_artistid") or []),
        release_mbid=first(f, "musicbrainz_albumid"),
        releasegroup_mbid=first(f, "musicbrainz_releasegroupid"),
        date=first(f, "date"),
        original_date=first(f, "originaldate") or first(f, "originalyear"),
        label=_label(first(f, "label") or first(f, "organization") or first(f, "publisher")),
        catalog_number=first(f, "catalognumber"),
        release_type=first(f, "releasetype").lower(),
        country=first(f, "releasecountry"),
        media=first(f, "media"),
        genre=first(f, "genre"),
        cover_path=find_cover(folder, [r[0] for r in rows[:1]], cache_dir=covers_dir),
        track_count=len(rows),
        duration=sum(r[3] for r in rows),
        seen_at=now,
    )
    with con:
        cols = ", ".join(values)
        marks = ", ".join("?" for _ in values)
        updates = ", ".join(f"{k}=excluded.{k}" for k in values if k != "path")
        con.execute(f"INSERT INTO albums({cols}) VALUES ({marks}) "
                    f"ON CONFLICT(path) DO UPDATE SET {updates}", list(values.values()))
        album_id = con.execute("SELECT id FROM albums WHERE path=?", (folder,)).fetchone()["id"]
        con.execute("DELETE FROM tracks WHERE album_id=?", (album_id,))
        con.execute("DELETE FROM credits WHERE album_id=?", (album_id,))
        for i, (p, fields, credits, duration) in enumerate(rows):
            cur = con.execute(
                "INSERT INTO tracks(album_id, path, mtime, title, artist, artist_mbids, "
                "recording_mbid, disc_no, track_no, duration, tag_credits) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(path) DO UPDATE SET "
                "album_id=excluded.album_id, mtime=excluded.mtime, title=excluded.title, "
                "artist=excluded.artist, artist_mbids=excluded.artist_mbids, "
                "recording_mbid=excluded.recording_mbid, disc_no=excluded.disc_no, "
                "track_no=excluded.track_no, duration=excluded.duration, "
                "tag_credits=excluded.tag_credits",
                (album_id, p, mtimes.get(p, 0.0),
                 first(fields, "title") or os.path.splitext(os.path.basename(p))[0],
                 first(fields, "artist"),
                 " ".join(fields.get("musicbrainz_artistid", [])),
                 first(fields, "musicbrainz_trackid"),
                 tagmod.number(fields, "discnumber"),
                 tagmod.number(fields, "tracknumber") or i + 1,
                 duration, json.dumps(credits)))
            track_id = cur.lastrowid or con.execute(
                "SELECT id FROM tracks WHERE path=?", (p,)).fetchone()["id"]
            for role, name, detail in credits:
                con.execute("INSERT INTO credits(album_id, track_id, person, role, detail, source) "
                            "VALUES (?,?,?,?,?, 'tag')", (album_id, track_id, name, role, detail))
    return album_id, values["release_mbid"]
