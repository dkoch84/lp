"""lp-discover's HTTP API (JSON under /api/, album covers as images).

The web UI is static files that only talk to this API. In production they are
served by a separate web server that forwards /api/ here; ``web_dir`` serves
them from this process too, for development.

People are addressed by a key: a MusicBrainz artist id, or 'n:' and a name
for someone known only from tags. Album artists and credited people share
those keys, so a band and its members link to each other.

Artists and albums carry what lpdiscover/info.py found about them (genres,
origin, the Wikipedia introduction, an artist photo) once it has run.
"""
import datetime
import mimetypes
import os
import random
import threading
import time
import urllib.parse
from collections import Counter, OrderedDict

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from lpdiscover import info
from lpdiscover import listens
from lpdiscover import mb
from lpdiscover import outside
from lpdiscover import thumbs
from lpdiscover import vibe
from lpdiscover.db import RATING_KEY, rating_key
from lpdiscover.graph import Graph, artist_key, by_weight

# How credits are grouped on an album page, in this order. A role not listed
# lands in "Other".
ROLE_GROUPS = OrderedDict([
    ("Musicians", {"instrument", "vocal", "performer", "performing orchestra",
                   "conductor", "chorus master", "concertmaster", "vocal supporting musician",
                   "instrumental supporting musician"}),
    ("Production", {"producer", "co-producer", "recording", "engineer", "audio",
                    "sound", "mix", "mastering", "programming", "editor", "balance",
                    "remixer", "dj-mix", "misc"}),
    ("Writing", {"composer", "lyricist", "writer", "arranger", "orchestrator",
                 "librettist", "translator"}),
    ("Artwork", {"art direction", "graphic design", "design", "illustration",
                 "photography", "artwork", "booklet editor", "design/illustration"}),
])

YEAR = "COALESCE(NULLIF(a.original_date, ''), a.date)"
ADDED = "(SELECT MIN(t.mtime) FROM tracks t WHERE t.album_id = a.id)"
RATING = f"(SELECT r.rating FROM ratings r WHERE r.key = {RATING_KEY})"
ALBUM_COLS = f"a.*, {ADDED} AS added, {RATING} AS rating"
ORDER_ARTIST = f"LOWER(COALESCE(NULLIF(a.artist_sort, ''), a.artist)), {YEAR}, a.title"
# An album's release group: from its tags, else from its cached release.
RELEASE_GROUP = ("COALESCE(NULLIF(a.releasegroup_mbid, ''), (SELECT json_extract(c.json, "
                 "'$.\"release-group\".id') FROM mb_cache c WHERE c.kind='release' "
                 "AND c.mbid=a.release_mbid AND c.status=200))")
FACETS = ("genre", "decade", "label", "type", "media")


CAA = "https://coverartarchive.org/release-group/{}/front-250"
# For "albums like this one": how much each kind of tie to its artist says
# about the sound. A side project often sounds like something else.
SOUNDS_LIKE = {"similar": 1.0, "fans": 1.0, "tour": 0.7, "member": 0.3, "festival": 0.25}
LESSER = 25000          # listeners on ListenBrainz below which an artist counts as lesser known

# Where to hear someone, by the host of a MusicBrainz URL relation. Only
# these: no links to other streaming services, ever.
LISTEN_HOSTS = [("bandcamp.com", "Bandcamp"), ("music.youtube.com", "YouTube Music"),
                ("youtube.com", "YouTube")]
NOT_LISTENED = ("spotify.com", "apple.com", "tidal.com", "deezer.com", "soundcloud.com",
                "amazon.com", "qobuz.com", "napster.com", "pandora.com", "audiomack.com")


def listen_links(mbid, name, data):
    """[{name, url}]: where to hear an artist, from their MusicBrainz URL
    relations, then searches and the MusicBrainz pages."""
    out, seen = [], set()

    def add(label, url):
        if label not in seen:
            seen.add(label)
            out.append({"name": label, "url": url})
    for r in (data or {}).get("relations") or ():
        url = ((r.get("url") or {}).get("resource")) or ""
        host = urllib.parse.urlsplit(url).netloc.lower()
        for suffix, label in LISTEN_HOSTS:
            if host == suffix or host.endswith("." + suffix):
                add(label, url)
                break
        else:
            # a "homepage" that is really another streaming service is not one
            if r.get("type") == "official homepage" and not any(
                    host == h or host.endswith("." + h) for h in NOT_LISTENED):
                add("Website", url)
    q = urllib.parse.quote(name or "")
    if "Bandcamp" not in seen:
        add("Bandcamp", f"https://bandcamp.com/search?q={q}&item_type=b")
    if "YouTube" not in seen:
        # "band" keeps a name like Distant or Lethargy from finding everything else
        band = urllib.parse.quote(f"{name} band" if name else "")
        add("YouTube", f"https://www.youtube.com/results?search_query={band}")
    add("ListenBrainz", f"https://listenbrainz.org/artist/{mbid}")
    add("MusicBrainz", f"https://musicbrainz.org/artist/{mbid}")
    return out


def role_group(role):
    for group, roles in ROLE_GROUPS.items():
        if role in roles:
            return group
    return "Other"


def _ranges(numbers):
    """[1, 2, 3, 5] -> '1-3, 5'."""
    out, start, prev = [], None, None
    for n in sorted(set(numbers)):
        if start is None:
            start = prev = n
        elif n == prev + 1:
            prev = n
        else:
            out.append(f"{start}-{prev}" if prev > start else str(start))
            start = prev = n
    if start is not None:
        out.append(f"{start}-{prev}" if prev > start else str(start))
    return ", ".join(out)


def _album_summary(r, key=None):
    return {"id": r["id"], "title": r["title"], "artist": r["artist"],
            "artist_key": key or artist_key(r),
            "year": (r["original_date"] or r["date"])[:4],
            "release_type": r["release_type"], "label": r["label"], "genre": r["genre"],
            "media": r["media"], "has_cover": bool(r["cover_path"]), "tracks": r["track_count"],
            "added": r["added"] if "added" in r.keys() else None,
            "rating": r["rating"] if "rating" in r.keys() else None}


def _tag_genres(text):
    return [g.strip().lower() for g in (text or "").replace(";", ",").split(",") if g.strip()]


def _facet_values(album, facet):
    if facet == "genre":
        return album["genres"]
    if facet == "decade":
        y = album["year"]
        return [y[:3] + "0s"] if len(y) == 4 and y.isdigit() else []
    if facet == "type":
        return [album["release_type"] or "unknown"]
    value = album[facet]
    return [value] if value else []


def _matches(album, filters):
    return all(value in _facet_values(album, facet) for facet, value in filters.items())


def _sort_albums(rows, sort):
    if sort == "added":
        return sorted(rows, key=lambda a: (-(a["added"] or 0), -a["id"]))
    if sort == "year":
        return sorted(rows, key=lambda a: (a["year"] or "0000", a["title"].lower()), reverse=True)
    if sort == "title":
        return sorted(rows, key=lambda a: a["title"].lower())
    if sort == "rating":                         # best first, the unrated last in artist order
        return sorted(rows, key=lambda a: -1 if a["rating"] is None else -a["rating"])
    return rows                                  # the library's own order: artist


def _public_info(data):
    """An info record as the UI gets it: no file names."""
    if not data:
        return None
    return {k: v for k, v in data.items() if k != "image"}


def _credit_text(role, detail):
    if role in ("instrument", "vocal"):
        return detail or ("vocals" if role == "vocal" else "instrument")
    return f"{role} ({detail})" if detail else role


def create_app(db, cfg=None, fetcher=None, web_dir=None, scanner=None, scout=None, vibes=None):
    """scanner(): runs a library scan; POST /api/scan starts it on a thread.
    scout: an outside.Scout, whose progress /api/status reports. vibes: a
    vibe.VibeScout, likewise."""
    cfg = cfg or {}
    app = FastAPI(title="lp-discover")
    scan_state = {"running": False, "last": None, "error": None}

    def albums_where(where="1", args=(), order=ORDER_ARTIST, limit=None):
        sql = f"SELECT {ALBUM_COLS} FROM albums a WHERE {where} ORDER BY {order}"
        if limit:
            sql += f" LIMIT {int(limit)}"
        k = keys()
        return [_album_summary(r, k.get(r["id"])) for r in db.con.execute(sql, args)]

    keys_cache = {"mark": None, "keys": {}}
    keys_lock = threading.Lock()

    def keys():
        """{album id: artist key}, with artist ids found for albums tagged
        without one (outside.album_keys); worked out again only when the
        albums or the listens change."""
        mark = (tuple(db.con.execute("SELECT COUNT(*), MAX(seen_at) FROM albums").fetchone()),
                tuple(db.con.execute("SELECT COUNT(*), MAX(listened_at) FROM listens")
                      .fetchone()))
        with keys_lock:
            if keys_cache["mark"] != mark:
                keys_cache.update(mark=mark, keys=outside.album_keys(db))
            return keys_cache["keys"]

    def library():
        """Every album with its genres (the release group's from
        MusicBrainz, else the genre tag), in artist order."""
        rows = db.con.execute(f"SELECT {ALBUM_COLS}, {RELEASE_GROUP} AS rg FROM albums a "
                              f"ORDER BY {ORDER_ARTIST}").fetchall()
        groups = info.load(db, "release-group", [r["rg"] for r in rows])
        out = []
        k = keys()
        for r in rows:
            a = _album_summary(r, k.get(r["id"]))
            a["genres"] = (groups.get(r["rg"]) or {}).get("genres") or _tag_genres(r["genre"])
            out.append(a)
        return out

    graph_cache = {"graph": None, "at": 0.0}
    graph_lock = threading.Lock()

    def graph():
        """The people graph (lpdiscover/graph.py), rebuilt at most once a
        minute: credits keep arriving while the fetcher runs."""
        with graph_lock:
            if graph_cache["graph"] is None or time.monotonic() - graph_cache["at"] > 60:
                graph_cache.update(graph=Graph(db, keys()), at=time.monotonic())
            return graph_cache["graph"]

    def summaries(ids):
        ids = list(ids)
        if not ids:
            return {}
        marks = ",".join("?" * len(ids))
        return {x["id"]: x for x in albums_where(f"a.id IN ({marks})", tuple(ids),
                                                f"{YEAR}, a.title")}

    def best_album(ids, rows):
        """Of some albums, the newest with a cover (else the newest)."""
        known = [rows[i] for i in ids if i in rows]
        known.sort(key=lambda x: (x["has_cover"], x["year"] or ""))
        return known[-1] if known else None

    def chain_json(g, chain):
        """A chain of keys as the UI draws it: the people and artists, and
        between each pair the album that joins them and what was done on it."""
        ids = set()
        for a, b in zip(chain, chain[1:]):
            ids |= g.hop_albums(a, b)
        for k in chain:
            ids |= g.artists.get(k, set())
        rows = summaries(ids)
        images = artist_images(chain)
        nodes = []
        for k in chain:
            own = best_album(g.artists.get(k, ()), rows)
            nodes.append({"key": k, "name": g.names.get(k, k), "artist": g.is_artist(k),
                          "image": k in images, "cover": own["id"] if own and own["has_cover"] else None})
        links = []
        for a, b in zip(chain, chain[1:]):
            album = best_album(g.hop_albums(a, b), rows)
            person = b if g.artist_of.get(album["id"]) == a else a
            roles = by_weight(g.roles[person].get(album["id"], ()))
            links.append({"album": album, "person": person, "roles": roles})
        return {"nodes": nodes, "links": links}

    def artist_images(keys):
        found = info.load(db, "artist", [k for k in keys if not k.startswith("n:")])
        return {k: v for k, v in found.items() if v.get("image")}

    @app.get("/api/status")
    def status():
        q = lambda sql: db.con.execute(sql).fetchone()[0]   # noqa: E731
        return {
            "albums": q("SELECT COUNT(*) FROM albums"),
            "tracks": q("SELECT COUNT(*) FROM tracks"),
            "artists": q("SELECT COUNT(DISTINCT artist) FROM albums"),
            "with_release_id": q("SELECT COUNT(*) FROM albums WHERE release_mbid != ''"),
            "credits": q("SELECT COUNT(*) FROM album_credits"),
            "people": q("SELECT COUNT(DISTINCT person_key) FROM credit_people"),
            "duration": q("SELECT COALESCE(SUM(duration), 0) FROM albums"),
            "scanned_at": float(db.get_meta("scanned_at", 0) or 0),
            "scan": scan_state,
            "musicbrainz": fetcher.status() if fetcher else None,
            "described": q("SELECT COUNT(*) FROM info WHERE status = 200"),
            "scout": scout.status() if scout else None,
            "vibe": vibes.status() if vibes else None,
        }

    app.state.status = status

    @app.post("/api/scan")
    def start_scan():
        if scanner is None:
            raise HTTPException(400, "no music_path configured")
        if scan_state["running"]:
            return scan_state

        def run():
            scan_state.update(running=True, error=None)
            try:
                scan_state["last"] = scanner()
                if fetcher:
                    fetcher.wake()
                if scout:
                    scout.wake()          # new artists: look beyond them now
            except Exception as e:
                scan_state["error"] = repr(e)
            finally:
                scan_state["running"] = False
        threading.Thread(target=run, name="scan", daemon=True).start()
        return {**scan_state, "running": True}

    app.state.rescan = start_scan

    @app.get("/api/artists")
    def artists():
        """Album artists, each with a cover to show (their newest album with
        art) and their years."""
        rows = db.con.execute(
            f"SELECT a.*, {YEAR} AS y FROM albums a ORDER BY {ORDER_ARTIST}").fetchall()
        k = keys()
        out = OrderedDict()
        for r in rows:
            # one entry per artist, however each album spells or tags them
            key = k.get(r["id"]) or artist_key(r)
            a = out.setdefault(key, {"name": r["artist"], "key": key,
                                             "albums": 0, "cover": None, "first": "",
                                             "last": ""})
            a["albums"] += 1
            y = (r["y"] or "")[:4]
            if y:
                a["first"] = min(a["first"] or y, y)
                a["last"] = max(a["last"], y)
            if r["cover_path"] and (a["cover"] is None or y >= a["last"]):
                a["cover"] = r["id"]
        described = info.load(db, "artist", [a["key"] for a in out.values()])
        for a in out.values():
            d = described.get(a["key"]) or {}
            a["image"] = bool(d.get("image"))
            a["type"] = d.get("type", "")
            a["origin"] = d.get("begin_area") or d.get("area") or ""
            a["genres"] = d.get("genres", [])[:3]
        return list(out.values())

    def _filters(genre, decade, label, type, media):
        given = {"genre": genre, "decade": decade, "label": label, "type": type, "media": media}
        out = {k: v for k, v in given.items() if v}
        if "decade" in out and not out["decade"].endswith("s"):
            out["decade"] = out["decade"][:3] + "0s"
        return out

    @app.get("/api/albums")
    def albums(artist: str = None, label: str = None, decade: str = None, genre: str = None,
               type: str = None, media: str = None, sort: str = "artist", limit: int = None):
        filters = _filters(genre, decade, label, type, media)
        rows = [a for a in library() if _matches(a, filters)
                and (artist is None or a["artist"] == artist)]
        rows = _sort_albums(rows, sort)
        return rows[:limit] if limit else rows

    @app.get("/api/albums/listened")
    def listened(limit: int = 24):
        """Library albums played lately (from your ListenBrainz listens),
        newest first, each with when: listens.recent_albums."""
        played = listens.recent_albums(db, limit=max(1, min(limit, 200)))
        if not played:
            return []
        when = dict(played)
        rows = {a["id"]: a for a in albums_where(
            f"a.id IN ({','.join('?' * len(when))})", tuple(when))}
        return [{**rows[i], "listened": at} for i, at in played if i in rows]

    @app.get("/api/albums/facets")
    def facets(label: str = None, decade: str = None, genre: str = None, type: str = None,
               media: str = None):
        """For the albums the filters leave: how many have each genre,
        decade, label, release type and format. The UI's Focus panel."""
        rows = [a for a in library() if _matches(a, _filters(genre, decade, label, type, media))]
        out = {"albums": len(rows)}
        for facet in FACETS:
            counts = Counter(v for a in rows for v in _facet_values(a, facet))
            ranked = sorted(counts.items(), key=(lambda kv: kv[0]) if facet == "decade"
                            else (lambda kv: (-kv[1], kv[0].lower())))
            out[facet] = [{"value": v, "albums": n} for v, n in ranked]
        return out

    def _album_row(album_id):
        row = db.con.execute("SELECT * FROM albums WHERE id=?", (album_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "no such album")
        return row

    @app.get("/api/albums/{album_id}")
    def album(album_id: int):
        a = _album_row(album_id)
        rg = db.con.execute(f"SELECT {RELEASE_GROUP} FROM albums a WHERE a.id=?",
                            (album_id,)).fetchone()[0]
        group = info.load(db, "release-group", [rg]).get(rg) or {}
        tracks = db.con.execute("SELECT id, title, artist, disc_no, track_no, duration "
                                "FROM tracks WHERE album_id=? ORDER BY disc_no, track_no, path",
                                (album_id,)).fetchall()
        multi_disc = len({t["disc_no"] for t in tracks}) > 1
        rated = db.con.execute("SELECT rating FROM ratings WHERE key=?", (rating_key(a),)).fetchone()
        label_of = {t["id"]: (f"{t['disc_no']}.{t['track_no']}" if multi_disc else t["track_no"])
                    for t in tracks}
        index_of = {t["id"]: i + 1 for i, t in enumerate(tracks)}
        credits = db.con.execute("SELECT track_id, person_key, person, role, detail, source "
                                 "FROM credit_people WHERE album_id=?", (album_id,)).fetchall()

        # One line per (person, role, detail) with the tracks it covers.
        lines = OrderedDict()
        per_track = {t["id"]: [] for t in tracks}
        for c in credits:
            key = (c["person_key"], c["role"], c["detail"])
            line = lines.setdefault(key, {"person": c["person"], "key": c["person_key"],
                                          "role": c["role"], "detail": c["detail"],
                                          "tracks": set(), "whole": False})
            if c["track_id"] is None:
                line["whole"] = True
            else:
                line["tracks"].add(c["track_id"])
                if c["track_id"] in per_track:
                    per_track[c["track_id"]].append(
                        {"person": c["person"], "key": c["person_key"],
                         "role": c["role"], "detail": c["detail"]})
        groups = OrderedDict((g, []) for g in list(ROLE_GROUPS) + ["Other"])
        for line in lines.values():
            on = line.pop("tracks")
            whole = line.pop("whole") or (tracks and len(on) == len(tracks))
            if whole:
                line["tracks"] = ""
            elif multi_disc:
                line["tracks"] = ", ".join(str(label_of[t]) for t in sorted(on, key=index_of.get))
            else:
                line["tracks"] = _ranges(label_of[t] for t in on)
            groups[role_group(line["role"])].append(line)
        for g in groups.values():
            g.sort(key=lambda x: (x["role"], x["detail"], x["person"].lower()))
        # Each person once, with everything they did here: the album's cast.
        cast = OrderedDict()
        for g in groups.values():
            for line in g:
                p = cast.setdefault(line["key"], {"person": line["person"], "key": line["key"],
                                                  "does": []})
                text = _credit_text(line["role"], line["detail"])
                if text not in p["does"]:
                    p["does"].append(text)
        images = artist_images(list(cast))
        for p in cast.values():
            p["image"] = p["key"] in images
        for g in groups.values():
            for line in g:
                line["image"] = line["key"] in images
        return {
            **_album_summary(a, keys().get(a["id"])),
            "artist_mbids": a["artist_mbids"].split(),
            "release_mbid": a["release_mbid"],
            "releasegroup_mbid": a["releasegroup_mbid"],
            "date": a["date"], "original_date": a["original_date"],
            "catalog_number": a["catalog_number"], "country": a["country"],
            "media": a["media"], "duration": a["duration"],
            "rating": rated["rating"] if rated else None,
            "credit_source": credits[0]["source"] if credits else None,
            "genres": group.get("genres") or _tag_genres(a["genre"]),
            "first_release": group.get("first_release", ""),
            "secondary_types": group.get("secondary", []),
            "about": group.get("wiki"),
            "cast": list(cast.values()),
            "credits": [{"group": g, "lines": ls} for g, ls in groups.items() if ls],
            "tracklist": [{"id": t["id"], "number": label_of[t["id"]], "title": t["title"],
                           "artist": t["artist"], "duration": t["duration"],
                           "credits": per_track[t["id"]]} for t in tracks],
        }

    @app.put("/api/albums/{album_id}/rating")
    def rate(album_id: int, body: dict):
        """Rate an album 0 to 10; a rating of null takes it back."""
        a = _album_row(album_id)
        value = body.get("rating")
        with db.con:
            if value is None:
                db.con.execute("DELETE FROM ratings WHERE key=?", (rating_key(a),))
            elif isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10:
                db.con.execute("INSERT INTO ratings (key, rating, rated_at) VALUES (?, ?, ?) "
                               "ON CONFLICT(key) DO UPDATE SET rating=excluded.rating, "
                               "rated_at=excluded.rated_at", (rating_key(a), value, time.time()))
            else:
                raise HTTPException(422, "rating is a whole number from 0 to 10, or null")
        return {"rating": value}

    @app.get("/api/albums/{album_id}/related")
    def related(album_id: int, limit: int = 12):
        """More by the same artist, and albums by others that share people
        with this one (most shared first, with who they share)."""
        a = _album_row(album_id)
        more = [x for x in albums_where("a.artist = ?", (a["artist"],),
                                        f"{YEAR}, a.title") if x["id"] != album_id]
        keys = {r[0]: r[1] for r in db.con.execute(
            "SELECT DISTINCT person_key, person FROM credit_people WHERE album_id=?",
            (album_id,))}
        shared = {}
        if keys:
            marks = ",".join("?" * len(keys))
            for r in db.con.execute(
                    f"SELECT DISTINCT album_id, person_key FROM credit_people "
                    f"WHERE person_key IN ({marks}) AND album_id != ?", (*keys, album_id)):
                shared.setdefault(r["album_id"], set()).add(r["person_key"])
        conn = []
        if shared:
            marks = ",".join("?" * len(shared))
            rows = {x["id"]: x for x in albums_where(f"a.id IN ({marks}) AND a.artist != ?",
                                                     (*shared, a["artist"]))}
            for aid, ks in sorted(shared.items(), key=lambda kv: -len(kv[1])):
                if aid in rows:
                    conn.append({**rows[aid], "via": sorted(keys[k] for k in ks)})
                if len(conn) >= limit:
                    break
        return {"more": more, "connections": conn}

    thumb_dir = os.path.join(cfg.get("data_dir", ""), "thumbs")

    def picture(path, w):
        """An image at the size it is shown (lpdiscover/thumbs.py): w is the
        width asked for; a tile by default."""
        return FileResponse(thumbs.serve(path, w, thumb_dir),
                            headers={"Cache-Control": "max-age=604800"})

    @app.get("/api/images/artist/{mbid}")
    def artist_image(mbid: str, w: int = None):
        found = info.load(db, "artist", [mbid]).get(mbid) or {}
        path = os.path.join(cfg.get("data_dir", ""), "images", "artist", found.get("image", ""))
        if not found.get("image") or not os.path.isfile(path):
            raise HTTPException(404, "no image")
        return picture(path, w)

    @app.get("/api/albums/{album_id}/cover")
    def cover(album_id: int, w: int = None):
        a = _album_row(album_id)
        if not a["cover_path"] or not os.path.isfile(a["cover_path"]):
            raise HTTPException(404, "no cover")
        return picture(a["cover_path"], w)

    @app.get("/api/people")
    def people(q: str = "", limit: int = 60):
        """Credited people, most albums first; q filters by name."""
        rows = db.con.execute(
            "SELECT person_key, MIN(person) AS person, COUNT(DISTINCT album_id) AS albums, "
            "GROUP_CONCAT(DISTINCT role) AS roles, MIN(album_id) AS some_album "
            "FROM credit_people WHERE person LIKE ? GROUP BY person_key "
            "ORDER BY albums DESC, LOWER(MIN(person)) LIMIT ?",
            (f"%{q}%", limit)).fetchall()
        images = artist_images([r["person_key"] for r in rows])
        return [{"key": r["person_key"], "person": r["person"], "albums": r["albums"],
                 "image": r["person_key"] in images,
                 "roles": sorted(set((r["roles"] or "").split(",")))} for r in rows]

    @app.get("/api/people/{key:path}")
    def person(key: str):
        """One person or band: the albums they made, the albums they are
        credited on (with what they did), and who they work with most."""
        is_name = key.startswith("n:")
        name = key[2:] if is_name else None
        if is_name:
            own = albums_where("a.artist = ?", (name,), f"{YEAR}, a.title")
        else:
            # theirs by id (a collaboration lists several), or found for them
            ids = {r[0] for r in db.con.execute(
                "SELECT id FROM albums WHERE (' ' || artist_mbids || ' ') LIKE ?", (f"% {key} %",))}
            ids |= {i for i, k in keys().items() if k == key}
            marks = ",".join("?" * len(ids))
            own = albums_where(f"a.id IN ({marks})", tuple(ids), f"{YEAR}, a.title") \
                if ids else []
        rows = db.con.execute(
            "SELECT album_id, person, role, detail, track_id FROM credit_people "
            "WHERE person_key = ?", (key,)).fetchall()
        if not own and not rows:
            raise HTTPException(404, "nobody by that key")
        if rows:
            name = Counter(r["person"] for r in rows).most_common(1)[0][0]
        elif own:
            name = own[0]["artist"]
        did = OrderedDict()
        roles = Counter()
        for r in rows:
            d = did.setdefault(r["album_id"], OrderedDict())
            text = _credit_text(r["role"], r["detail"])
            d.setdefault(text, set()).add(r["track_id"])
        for d in did.values():
            # "acoustic guitar, bass" counts as both, once per album
            parts = {part.strip() for text in d
                     for part in text.replace(" and ", ", ").split(",") if part.strip()}
            for part in parts:
                roles[part] += 1
        credited = []
        if did:
            marks = ",".join("?" * len(did))
            for x in albums_where(f"a.id IN ({marks})", tuple(did), f"{YEAR}, a.title"):
                credited.append({**x, "did": list(did[x["id"]])})
        own_ids = {x["id"] for x in own}
        # Who shares the most albums with them.
        album_ids = own_ids | set(did)
        partners = []
        if album_ids:
            marks = ",".join("?" * len(album_ids))
            partners = [{"key": r["person_key"], "person": r["person"], "albums": r["n"]}
                        for r in db.con.execute(
                            f"SELECT person_key, MIN(person) AS person, "
                            f"COUNT(DISTINCT album_id) AS n FROM credit_people "
                            f"WHERE album_id IN ({marks}) AND person_key != ? "
                            f"GROUP BY person_key ORDER BY n DESC, person LIMIT 18",
                            (*album_ids, key))]
        cover = next((x["id"] for x in reversed(own) if x["has_cover"]), None) or \
            next((x["id"] for x in reversed(credited) if x["has_cover"]), None)
        described = None if is_name else info.load(db, "artist", [key]).get(key)
        g = graph()
        near = list(g.neighbours(key).items())[:18]
        neighbour_rows = summaries({i for _, via in near for v in via.values() for i in v}
                                   | {i for k, _ in near for i in g.artists.get(k, ())})
        neighbours = []
        for k, via in near:
            top = best_album(g.artists.get(k, ()), neighbour_rows)
            neighbours.append({"key": k, "name": g.names.get(k, k),
                               "cover": top["id"] if top and top["has_cover"] else None,
                               "via": [{"key": p, "name": g.names.get(p, p)} for p in via]})
        partner_images = artist_images([p["key"] for p in partners] + [n["key"] for n in neighbours])
        for n in neighbours:
            n["image"] = n["key"] in partner_images
        for p in partners:
            p["image"] = p["key"] in partner_images
        return {
            "key": key, "name": name, "mbid": None if is_name else key,
            "cover": cover,
            "image": bool(described and described.get("image")),
            "info": _public_info(described),
            "roles": [{"role": k, "albums": n} for k, n in roles.most_common()],
            "albums": own,
            # credited on albums that are not their own
            "appears_on": [x for x in credited if x["id"] not in own_ids],
            "on_own": {x["id"]: x["did"] for x in credited if x["id"] in own_ids},
            "partners": partners,
            "neighbours": neighbours,
        }

    @app.get("/api/labels")
    def labels():
        rows = db.con.execute(
            f"SELECT a.label, COUNT(*) AS albums, MIN({YEAR}) AS first, MAX({YEAR}) AS last, "
            "MAX(CASE WHEN a.cover_path != '' THEN a.id END) AS cover "
            "FROM albums a WHERE a.label != '' GROUP BY a.label "
            "ORDER BY albums DESC, LOWER(a.label)").fetchall()
        return [{"label": r["label"], "albums": r["albums"], "first": (r["first"] or "")[:4],
                 "last": (r["last"] or "")[:4], "cover": r["cover"]} for r in rows]

    @app.get("/api/stats")
    def stats(limit: int = 20):
        con = db.con
        people_rows = people(limit=limit)
        labels_rows = con.execute(
            "SELECT label, COUNT(*) AS albums FROM albums WHERE label != '' "
            "GROUP BY label ORDER BY albums DESC, label LIMIT ?", (limit,)).fetchall()
        decades = con.execute(
            f"SELECT SUBSTR({YEAR}, 1, 3) || '0s' AS decade, COUNT(*) AS albums FROM albums a "
            f"WHERE {YEAR} GLOB '[12][0-9][0-9][0-9]*' "
            "GROUP BY decade ORDER BY decade").fetchall()
        types = con.execute(
            "SELECT COALESCE(NULLIF(release_type, ''), 'unknown') AS type, COUNT(*) AS albums "
            "FROM albums GROUP BY type ORDER BY albums DESC").fetchall()
        by_genre = {}
        for a in library():
            for g in a["genres"]:
                by_genre.setdefault(g, []).append(a)
        genres = []
        for g, rows in sorted(by_genre.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:limit]:
            covers = [a["id"] for a in rows if a["has_cover"]]
            genres.append({"genre": g, "albums": len(rows), "covers": covers[-4:]})
        return {
            "people": people_rows,
            "labels": [dict(r) for r in labels_rows],
            "decades": [dict(r) for r in decades],
            "release_types": [dict(r) for r in types],
            "genres": genres,
        }

    @app.get("/api/discover")
    def discover(paths: int = 4, threads: int = 12, seed: int = None):
        """Ways into the library: chains of people between two artists,
        the people who link the most artists, and what came out this week
        in other years."""
        g = graph()
        rng = random.Random(seed)
        chains = [chain_json(g, c) for c in g.random_paths(paths, rng)]
        found = g.threads()
        ids = {i for _, linked in found[:threads] for v in linked.values() for i in v}
        rows = summaries(ids)
        images = artist_images([k for k, _ in found[:threads]])
        thread_out = []
        for key, linked in found[:threads]:
            picks = [best_album(v, rows) for v in linked.values()]
            picks = sorted((x for x in picks if x), key=lambda x: (not x["has_cover"], x["year"]))
            roles = Counter(r for i in set().union(*linked.values())
                            for r in g.roles[key].get(i, ()))
            thread_out.append({"key": key, "name": g.names.get(key, key), "image": key in images,
                               "artists": len(linked), "roles": by_weight(r for r, _ in roles.most_common(3)),
                               "albums": picks})
        return {"paths": chains, "threads": thread_out, "this_week": this_week()}

    def this_week(days=3):
        today = datetime.date.today()
        out = []
        for r in db.con.execute(f"SELECT {ALBUM_COLS}, {YEAR} AS full FROM albums a "
                                f"WHERE LENGTH({YEAR}) >= 10"):
            try:
                d = datetime.date.fromisoformat(r["full"][:10])
                there = d.replace(year=today.year)
            except ValueError:
                continue                    # a bad date, or 29 February
            gap = (there - today).days
            if abs(gap) <= days and d.year < today.year:
                out.append({**_album_summary(r, keys().get(r["id"])), "date": r["full"][:10],
                            "years": today.year - d.year})
        out.sort(key=lambda x: (x["date"][5:], x["date"]))
        return out

    @app.get("/api/path")
    def path(a: str, b: str):
        """The shortest chain of people from one artist (or person) to
        another, or null when nothing joins them."""
        g = graph()
        chain = g.path(a, b)
        return chain_json(g, chain) if chain else None

    @app.get("/api/linked")
    def linked():
        """Everyone the graph can start a path from: artists first."""
        g = graph()
        keys = [k for k in g.edges if g.is_artist(k)]
        return sorted(({"key": k, "name": g.names.get(k, k)} for k in keys),
                      key=lambda x: x["name"].lower())

    # ---------- beyond the library (lpdiscover/outside.py) ----------

    cand_cache = {"list": None, "at": 0.0}
    cand_lock = threading.Lock()

    def candidates():
        """outside.candidates, worked out at most once a minute: every
        album page asks for them."""
        with cand_lock:
            if cand_cache["list"] is None or time.monotonic() - cand_cache["at"] > 60:
                cand_cache.update(list=outside.candidates(db), at=time.monotonic())
            return cand_cache["list"]

    def outside_cards(cands):
        """Candidates as the UI lists them, with what has been fetched."""
        ids = [c["mbid"] for c in cands]
        infos = info.load(db, "artist", ids)
        pops = outside.load_kind(db, "lb-pop", ids)
        browses = outside.load_kind(db, "rg-browse", ids)
        tops = outside.load_kind(db, "lb-top-rg", ids)
        lib = outside.library_artists(db)
        out = []
        for c in cands:
            d = infos.get(c["mbid"]) or {}
            albums = outside.albums_of(browses.get(c["mbid"], {}), tops.get(c["mbid"]))
            out.append({
                "mbid": c["mbid"], "name": d.get("name") or c["name"],
                "disambiguation": d.get("disambiguation", ""), "type": d.get("type", ""),
                "area": d.get("area") or d.get("begin_area") or "",
                "begin": d.get("begin", ""), "end": d.get("end", ""),
                "genres": d.get("genres", []), "image": bool(d.get("image")),
                "described": bool(d), "wiki": d.get("wiki"),
                "listeners": (pops.get(c["mbid"]) or {}).get("total_user_count"),
                "match": round(c.get("match", 0), 2),
                "because": [{"key": k, "name": lib[k][0]} for k in c["because"] if k in lib],
                "members": c["members"], "shows": c.get("shows", [])[:12],
                "albums": albums,
                "start": outside.start_here(albums)})
        return out

    @app.get("/api/recommended")
    def recommended(limit: int = 48, lesser: bool = False, genre: str = None,
                    source: str = None):
        """Artists to try, best first. lesser: fewer than LESSER listeners
        on ListenBrainz; source: 'members' for band members' other bands,
        'shows' for acts that shared a small bill with a library artist."""
        cands = candidates()
        if source == "members":
            cands = [c for c in cands if c["members"]]
        elif source == "shows":
            cands = [c for c in cands if any(sh["small"] for sh in c["shows"])]
        cards = [c for c in outside_cards(cands[:400]) if c["described"] and c["start"]]
        genres = Counter(g for c in cards for g in c["genres"][:3])
        if lesser:
            cards = [c for c in cards if c["listeners"] is not None and c["listeners"] < LESSER]
        if genre:
            cards = [c for c in cards if genre in c["genres"]]
        for c in cards:
            c.pop("albums")
            c.pop("wiki")
        return {"artists": cards[:limit], "genres": [g for g, _ in genres.most_common(24)],
                "candidates": len(cands)}

    @app.get("/api/albums/{album_id}/beyond")
    def beyond(album_id: int, limit: int = 12):
        """Albums outside the library for someone who likes this one: the
        best album of each artist that came up through this album's
        artist (similar, toured with, a member's other band, bought by its
        fans on Bandcamp), ranked by
        that link, held back by fame and lifted by genres in common with
        this album. Artists not fetched yet are handed to the scout, and
        pending says how many."""
        a = _album_row(album_id)
        mbid = outside.album_artists(db).get(album_id, (None,))[0]
        if not mbid:
            return {"albums": [], "pending": 0}
        rg = db.con.execute(f"SELECT {RELEASE_GROUP} FROM albums a WHERE a.id=?",
                            (album_id,)).fetchone()[0]
        mine = set((info.load(db, "release-group", [rg]).get(rg) or {}).get("genres")
                   or _tag_genres(a["genre"]))
        def link(c):
            """How strongly c is tied to this artist, by how much each kind
            of tie says about how an album sounds."""
            got = c["sources"].get(mbid, {})
            return sum(w * SOUNDS_LIKE.get(kind, 1) for kind, w in got.items())
        linked = sorted((c for c in candidates() if mbid in c["sources"]),
                        key=lambda c: -link(c) * outside.fame_factor(c["listeners"]) ** 0.5)
        linked = linked[:max(limit * 4, 40)]
        out, waiting = [], []
        for c, card in zip(linked, outside_cards(linked)):
            if not card["start"]:
                if not card["described"] or not card["albums"]:
                    waiting.append(c["mbid"])
                continue
            shared = mine & set(card["genres"])
            if mine and card["genres"]:
                fit = 0.3 + len(shared) / len(mine)      # nothing in common: a third
            else:
                fit = 0.65                               # unknown either side: halfway
            # fame holds back less than in For you: the sound matters most here
            score = link(c) * outside.fame_factor(card["listeners"]) ** 0.5 * fit
            got = c["sources"][mbid]
            strongest = max(got, key=lambda k: got[k] * SOUNDS_LIKE.get(k, 1))
            member = next((m for m in c["members"] if m["of"]["key"] == mbid), None)
            if strongest == "member" and member:
                why = f"{member['name']} of {member['of']['name']}"
            elif strongest == "tour":
                why = f"Toured with {a['artist']}"
            elif strongest == "fans":
                why = f"{a['artist']} fans bought it"
            elif strongest == "festival":
                why = f"Shared a bill with {a['artist']}"
            else:
                why = f"Like {a['artist']}"
            out.append({"score": score, "mbid": c["mbid"], "artist": card["name"],
                        "album": card["start"], "why": why, "shared": sorted(shared),
                        "listeners": card["listeners"]})
        out.sort(key=lambda x: -x["score"])
        if waiting and scout is not None and hasattr(scout, "want"):
            scout.want(waiting[:limit * 2])
        return {"albums": out[:limit], "pending": len(waiting)}

    # ---------- the same vibe (lpdiscover/vibe.py) ----------

    space_cache = {"space": None, "mark": None, "at": 0.0}
    space_lock = threading.Lock()

    def space():
        """Everything heard, through your lens; built again when something
        new has been heard or rated, at most once a minute."""
        q = lambda sql: tuple(db.con.execute(sql).fetchone())   # noqa: E731
        mark = (q("SELECT COUNT(*), MAX(analysed_at) FROM vibes WHERE status='ok'"),
                q("SELECT COUNT(*), MAX(rated_at) FROM ratings"))
        with space_lock:
            cached = space_cache["space"]
            fresh = time.monotonic() - space_cache["at"] < 60
            if cached is None or (space_cache["mark"] != mark and not fresh):
                v = cfg.get("vibe") or {}
                space_cache.update(space=vibe.Space(db, v.get("models_dir"), v.get("not_into") or ()),
                                   mark=mark,
                                   at=time.monotonic())
            return space_cache["space"]

    def vibe_card(sp, key, score, against=None):
        r = sp.rows[key]
        mbid = r["artist_mbid"]
        described = bool(mbid and info.load(db, "artist", [mbid]).get(mbid))
        mine = sp.closest_mine(key)
        return {"key": key, "artist": r["artist"], "title": r["title"], "year": r["year"],
                "score": round(score, 3),
                "cover": (f"api/images/bc/{r['art']}" if r["art"] else
                          f"api/images/rg/{r['rg_mbid']}" if r["rg_mbid"] else None),
                "url": r["url"] or None, "source": r["source"],
                "mbid": mbid if described else None,
                "words": sp.words(key, against),
                "tags": r["tags"][:4],
                "closest": {"id": sp.rows[mine]["album_id"], "title": sp.rows[mine]["title"],
                            "artist": sp.rows[mine]["artist"]},
                "artist_owned": outside.norm(r["artist"]) in sp.owned_artists}

    def vibe_state(sp):
        st = vibes.status() if vibes else None
        return {"enabled": vibes is not None, "heard": len(sp.lib) if sp else 0,
                "pool": len(sp.outside) if sp else 0, "stage": st and st["stage"]}

    @app.get("/api/vibe/album/{album_id}")
    def vibe_album(album_id: int, limit: int = 12):
        """Albums beyond the library that sound like this one, through your
        lens, one per artist (never this album's own)."""
        a = _album_row(album_id)
        sp = space()
        key = vibe.lib_key(a["path"])
        if vibes is not None and not db.con.execute(
                "SELECT 1 FROM vibe_bandcamp WHERE key=?", (key,)).fetchone():
            vibes.want([key])
        if not sp.ready or key not in sp.u:
            return {"albums": [], "state": vibe_state(sp)}
        ranked = sp.match(sp.u[key], exclude_artists={outside.norm(a["artist"]), vibe.name_key(a["artist"])})
        return {"albums": [vibe_card(sp, k, score, against=key) for score, k in ranked[:limit]],
                "words": sp.words(key), "state": vibe_state(sp)}

    @app.get("/api/vibe/artist")
    def vibe_artist(key: str, limit: int = 12):
        """Bands not in the library that sound like this artist's records
        (the ones you like more weighing more), each with its closest album."""
        sp = space()
        k = keys()
        if key.startswith("n:"):
            ids = [r[0] for r in db.con.execute("SELECT id FROM albums WHERE artist=?", (key[2:],))]
        else:
            ids = [i for i, x in k.items() if x == key]
        mine = [sp.by_album[i] for i in ids if sp.ready and i in sp.by_album]
        if vibes is not None and ids:
            paths = [r[0] for r in db.con.execute(
                f"SELECT path FROM albums WHERE id IN ({','.join('?' * len(ids))})", ids)]
            checked = {r[0] for r in db.con.execute("SELECT key FROM vibe_bandcamp")}
            vibes.want([vibe.lib_key(p) for p in paths if vibe.lib_key(p) not in checked])
        if not mine:
            return {"artists": [], "state": vibe_state(sp)}
        ranked = sp.match(sp.artist_target(mine), owned_artists_ok=False)
        out = []
        for score, x in ranked[:limit]:
            card = vibe_card(sp, x, score)
            closest = sp.closest_mine(x, mine)
            card["closest"] = {"id": sp.rows[closest]["album_id"],
                               "title": sp.rows[closest]["title"],
                               "artist": sp.rows[closest]["artist"]}
            card["words"] = sp.words(x, closest)
            out.append(card)
        return {"artists": out, "state": vibe_state(sp)}

    @app.get("/api/images/bc/{art}")
    def bandcamp_cover(art: str):
        """A Bandcamp album's art, kept on disk after the first ask."""
        if not art.isdigit() or len(art) > 16:
            raise HTTPException(404, "no such art")
        folder = os.path.join(cfg.get("data_dir", ""), "images", "bc")
        path = os.path.join(folder, art + ".jpg")
        if not os.path.isfile(path):
            os.makedirs(folder, exist_ok=True)
            ctype, body = cover_fetcher()._fetch(f"https://f4.bcbits.com/img/a{art}_2.jpg",
                                                 accept="image/*")
            if not body or not (ctype or "").startswith("image/"):
                raise HTTPException(404, "no cover")
            tmp = os.path.join(folder, f".{art}.part")
            with open(tmp, "wb") as f:
                f.write(body)
            os.replace(tmp, path)
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "max-age=604800"})

    @app.get("/api/outside/{mbid}")
    def outside_artist(mbid: str):
        """One artist from beyond the library: who they are, why they came
        up, their albums and where to hear them."""
        cand = next((c for c in candidates() if c["mbid"] == mbid), None)
        cand = cand or {"mbid": mbid, "name": "", "because": [], "members": [], "shows": []}
        card = outside_cards([cand])[0]
        if not card["described"] and not card["albums"]:
            raise HTTPException(404, "not fetched yet")
        card["info"] = _public_info(info.load(db, "artist", [mbid]).get(mbid))
        cached = mb.cached(db, "artist", mbid)
        card["links"] = listen_links(mbid, card["name"], cached[1] if cached else None)
        return card

    @app.get("/api/images/rg/{mbid}")
    def release_group_cover(mbid: str):
        """A release group's front cover from the Cover Art Archive, kept on
        disk after the first ask (and a miss remembered for a week)."""
        if not all(ch in "0123456789abcdef-" for ch in mbid) or len(mbid) != 36:
            raise HTTPException(404, "no such release group")
        folder = os.path.join(cfg.get("data_dir", ""), "images", "rg")
        path, miss = os.path.join(folder, mbid + ".jpg"), os.path.join(folder, mbid + ".none")
        if not os.path.isfile(path):
            if os.path.isfile(miss) and time.time() - os.path.getmtime(miss) < 7 * 86400:
                raise HTTPException(404, "no cover")
            os.makedirs(folder, exist_ok=True)
            ctype, body = cover_fetcher()._fetch(CAA.format(mbid), accept="image/*")
            if not body or not (ctype or "").startswith("image/"):
                open(miss, "w").close()
                raise HTTPException(404, "no cover")
            tmp = os.path.join(folder, f".{mbid}.part")
            with open(tmp, "wb") as f:
                f.write(body)
            os.replace(tmp, path)
        return FileResponse(path, media_type="image/jpeg",
                            headers={"Cache-Control": "max-age=604800"})

    cover_state = {}

    def cover_fetcher():
        if "wiki" not in cover_state:
            cover_state["wiki"] = info.Wiki(mb.USER_AGENT.format(version="web"), interval=0.1)
        return cover_state["wiki"]

    if web_dir and os.path.isdir(web_dir):
        mimetypes.add_type("application/manifest+json", ".webmanifest")
        app.mount("/", StaticFiles(directory=web_dir, html=True), name="web")

    return app
