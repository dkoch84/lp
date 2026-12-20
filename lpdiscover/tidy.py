"""Clear out what deleted albums leave behind, after a scan.

A scan drops albums whose folder is gone, and their tracks and credits go
with them. This takes the rest:

    vibes, vibe_bandcamp   lib:<folder> rows of folders no longer indexed;
    vibe_links             links out of those rows (they would still feed the
                           listening queue);
    covers/                cover files no album points at (an album deleted,
                           or retagged, which extracts its cover again);
    thumbs/                thumbnails of no current cover or artist photo, at
                           any size (a changed source gets a new one).

Kept on purpose: ratings (they come back with the album), MusicBrainz and
Wikipedia data and artist photos (outside artists use them too), and the
empty '.none' markers of covers with no art. Files younger than min_age are
left alone, since another thread may be writing one whose row is not in yet.
"""
import os
import time

from lpdiscover import thumbs

MIN_AGE = 3600     # seconds


def orphans(db, data_dir, min_age=MIN_AGE):
    """Remove what no indexed album uses; how many of each were removed."""
    con = db.con
    folders = {r[0] for r in con.execute("SELECT path FROM albums")}
    dead = [k for (k,) in con.execute("SELECT key FROM vibes WHERE key LIKE 'lib:%' "
                                      "UNION SELECT key FROM vibe_bandcamp "
                                      "UNION SELECT src FROM vibe_links WHERE src LIKE 'lib:%'")
            if k[4:] not in folders]
    with con:
        for k in dead:
            con.execute("DELETE FROM vibes WHERE key=?", (k,))
            con.execute("DELETE FROM vibe_bandcamp WHERE key=?", (k,))
            con.execute("DELETE FROM vibe_links WHERE src=?", (k,))
    cutoff = time.time() - min_age
    covers = {os.path.abspath(r[0]) for r in con.execute(
        "SELECT cover_path FROM albums WHERE cover_path IS NOT NULL AND cover_path != ''")}
    removed_covers = _sweep(os.path.join(data_dir, "covers"), covers, cutoff,
                            skip=lambda name: name.endswith(".none"))
    sources = set(covers)
    photos = os.path.join(data_dir, "images", "artist")
    if os.path.isdir(photos):
        sources |= {os.path.join(photos, f) for f in os.listdir(photos)}
    wanted = set()
    for src in sources:
        for size in thumbs.SIZES:
            try:
                wanted.add(os.path.abspath(thumbs.path_for(src, size, os.path.join(data_dir, "thumbs"))))
            except OSError:            # the source is gone: its thumbnails go too
                pass
    removed_thumbs = _sweep(os.path.join(data_dir, "thumbs"), wanted, cutoff)
    return {"vibes": len(dead), "covers": removed_covers, "thumbs": removed_thumbs}


def _sweep(folder, keep, cutoff, skip=None):
    """Delete files under folder not in keep and older than cutoff."""
    removed = 0
    for dirpath, _dirs, files in os.walk(folder):
        for name in files:
            path = os.path.abspath(os.path.join(dirpath, name))
            if path in keep or (skip and skip(name)):
                continue
            try:
                if os.stat(path).st_mtime > cutoff:
                    continue
                os.remove(path)
                removed += 1
            except OSError:
                pass
    return removed
