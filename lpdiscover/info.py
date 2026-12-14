"""What the library's artists and albums are, beyond their tags: MusicBrainz
artist and release-group records (type, origin, years active, genres) and,
where MusicBrainz links one, the English Wikipedia article (an introduction
to read and, for artists, a photo).

``Enricher`` works through the library in the background after the release
credits: album artists first, then every album's release group, then people
credited on two or more albums, most credited first. Each answer lands in the
``info`` table as the few fields the UI shows; MusicBrainz's own JSON is kept
in ``mb_cache`` like the releases. Photos are saved under ``images/artist/``
in the data directory.

Wikipedia's text is CC BY-SA and the photos carry their own licences, so the
UI links back to the article each came from.
"""
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from lpdiscover import mb

INC = "genres+tags+url-rels"
WIKI_API = "https://en.wikipedia.org/w/api.php"
WIKIDATA = "https://www.wikidata.org/wiki/Special:EntityData/{}.json"
FILE_PATH = "https://en.wikipedia.org/wiki/Special:FilePath/{}?width=1200"
IMAGE_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}


class Wiki:
    """Wikidata and Wikipedia, with the same User-Agent rules as
    MusicBrainz and a short pause between requests."""

    def __init__(self, user_agent, interval=0.25, opener=None, sleep=time.sleep):
        self.user_agent = user_agent
        self.interval = interval
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def _fetch(self, url, accept="application/json"):
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            self._sleep(delay)
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent,
                                                   "Accept": accept})
        try:
            with self._open(req, timeout=30) as res:
                return res.headers.get("Content-Type", ""), res.read()
        except (urllib.error.URLError, TimeoutError, OSError):
            return None, None

    def json(self, url):
        _, body = self._fetch(url)
        try:
            return json.loads(body) if body else None
        except ValueError:
            return None

    def wikidata(self, qid):
        """(English Wikipedia title, image file name) of a Wikidata item."""
        data = self.json(WIKIDATA.format(urllib.parse.quote(qid)))
        item = ((data or {}).get("entities") or {}).get(qid) or {}
        title = ((item.get("sitelinks") or {}).get("enwiki") or {}).get("title")
        images = (item.get("claims") or {}).get("P18") or []
        image = None
        for claim in images:
            value = ((claim.get("mainsnak") or {}).get("datavalue") or {}).get("value")
            if isinstance(value, str):
                image = value
                break
        return title, image

    def article(self, title):
        """The introduction of an English Wikipedia article as plain text,
        its lead image's file name, its URL and short description."""
        q = urllib.parse.urlencode({
            "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
            "prop": "extracts|pageimages|description|info", "exintro": 1,
            "explaintext": 1, "piprop": "name", "inprop": "url", "titles": title})
        data = self.json(f"{WIKI_API}?{q}")
        pages = ((data or {}).get("query") or {}).get("pages") or []
        page = pages[0] if pages else {}
        if not page or page.get("missing") or "disambiguation" in (page.get("description") or ""):
            return None
        return {"text": (page.get("extract") or "").strip(), "image": page.get("pageimage"),
                "url": page.get("fullurl") or "", "description": page.get("description") or ""}

    def image(self, filename):
        """(extension, bytes) of a file, scaled to at most 1200 px wide."""
        ctype, body = self._fetch(FILE_PATH.format(urllib.parse.quote(filename.replace(" ", "_"))),
                                  accept="image/*")
        ext = IMAGE_TYPES.get((ctype or "").split(";")[0].strip())
        return (ext, body) if ext and body else (None, None)


# --- what MusicBrainz says ---

def _names(items, limit=8):
    ranked = sorted((i for i in items or () if i.get("name") and i.get("count", 0) > 0),
                    key=lambda i: (-i.get("count", 0), i["name"]))
    return [i["name"] for i in ranked[:limit]]


def genres_of(data):
    """A record's genres, most voted first; its tags when it has no genres."""
    return _names(data.get("genres")) or _names(data.get("tags"), limit=5)


def wiki_links(data):
    """(Wikidata id, English Wikipedia title) from a record's URL relations."""
    qid = title = None
    for r in data.get("relations") or ():
        url = ((r.get("url") or {}).get("resource")) or ""
        if r.get("type") == "wikidata" and "/wiki/Q" in url:
            qid = qid or url.rsplit("/", 1)[1]
        elif r.get("type") == "wikipedia" and "://en.wikipedia.org/wiki/" in url:
            title = title or urllib.parse.unquote(url.split("/wiki/", 1)[1]).replace("_", " ")
    return qid, title


def artist_fields(data):
    span = data.get("life-span") or {}
    area = lambda key: (data.get(key) or {}).get("name") or ""   # noqa: E731
    return {"name": data.get("name") or "", "type": data.get("type") or "",
            "gender": data.get("gender") or "", "disambiguation": data.get("disambiguation") or "",
            "country": data.get("country") or "", "area": area("area"),
            "begin_area": area("begin-area"), "end_area": area("end-area"),
            "begin": span.get("begin") or "", "end": span.get("end") or "",
            "ended": bool(span.get("ended")), "genres": genres_of(data)}


def release_group_fields(data):
    return {"title": data.get("title") or "", "type": data.get("primary-type") or "",
            "secondary": data.get("secondary-types") or [],
            "first_release": data.get("first-release-date") or "", "genres": genres_of(data)}


# --- the background pass ---

class Enricher:
    """Fills ``info`` for the library's artists and release groups.
    ``run_once`` does everything still missing; failures are tried again
    after ``retry_after`` seconds."""

    def __init__(self, db, client, wiki, images_dir, retry_after=86400, min_albums=2):
        self.db = db
        self.client = client
        self.wiki = wiki
        self.images_dir = images_dir
        self.retry_after = retry_after
        self.min_albums = min_albums
        self.stop_event = threading.Event()
        self.done = self.failed = self.total = 0
        self.current = None
        self.last_error = None

    def pending(self):
        """(kind, mbid) still to fetch, in the order they matter."""
        con = self.db.con
        cutoff = time.time() - self.retry_after
        have = {(r[0], r[1]) for r in con.execute(
            "SELECT kind, mbid FROM info WHERE status = 200 OR fetched_at >= ?", (cutoff,))}
        out, seen = [], set()

        def add(kind, mbid):
            if mbid and (kind, mbid) not in have and (kind, mbid) not in seen:
                seen.add((kind, mbid))
                out.append((kind, mbid))
        for (mbids,) in con.execute("SELECT artist_mbids FROM albums ORDER BY id"):
            for m in mbids.split():
                add("artist", m)
        for (rg,) in con.execute(
                "SELECT COALESCE(NULLIF(a.releasegroup_mbid, ''), "
                "json_extract(c.json, '$.\"release-group\".id')) FROM albums a "
                "LEFT JOIN mb_cache c ON c.kind='release' AND c.mbid=a.release_mbid "
                "AND c.status=200 ORDER BY a.id"):
            add("release-group", rg)
        for (key,) in con.execute(
                "SELECT person_key FROM credit_people WHERE person_key NOT LIKE 'n:%' "
                "GROUP BY person_key HAVING COUNT(DISTINCT album_id) >= ? "
                "ORDER BY COUNT(DISTINCT album_id) DESC, person_key", (self.min_albums,)):
            add("artist", key)
        return out

    def _save_image(self, mbid, filename):
        ext, body = self.wiki.image(filename)
        if not ext:
            return ""
        folder = os.path.join(self.images_dir, "artist")
        os.makedirs(folder, exist_ok=True)
        name = mbid + ext
        tmp = os.path.join(folder, f".{name}.part")
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, os.path.join(folder, name))
        return name

    def fetch_one(self, kind, mbid):
        status, data = self.client.get(kind, mbid, INC)
        if status not in (200, 404):
            held = self.db.con.execute("SELECT status FROM info WHERE kind=? AND mbid=?",
                                       (kind, mbid)).fetchone()
            if held and held[0] == 200:    # a failed refresh keeps what we had
                self.last_error = f"{kind} {mbid}: HTTP {status}"
                return False
        mb.store(self.db, kind, mbid, status, data)
        fields, image = None, ""
        if status == 200 and data is not None:
            fields = artist_fields(data) if kind == "artist" else release_group_fields(data)
            qid, title = wiki_links(data)
            picture = None
            if qid and not title:
                title, picture = self.wiki.wikidata(qid)
            article = self.wiki.article(title) if title else None
            if article:
                fields["wiki"] = {"text": article["text"], "url": article["url"],
                                  "description": article["description"]}
                picture = article["image"] or picture
            if kind == "artist" and picture:
                image = self._save_image(mbid, picture)
                if image:
                    fields["image_source"] = ("https://commons.wikimedia.org/wiki/File:"
                                              + urllib.parse.quote(picture.replace(" ", "_")))
            if kind == "artist" and not image:
                # no photo on Wikipedia: keep one found on Bandcamp (lpdiscover/vibe.py)
                found = mb.cached(self.db, "bc-photo", mbid)
                name = f"{mbid}.bandcamp.jpg"
                if found and found[0] == 200 and os.path.isfile(
                        os.path.join(self.images_dir, "artist", name)):
                    image = name
                    fields["image_source"] = (found[1] or {}).get("page", "")
        else:
            self.last_error = f"{kind} {mbid}: HTTP {status}"
        with self.db.con:
            self.db.con.execute(
                "INSERT INTO info(kind, mbid, status, data, image, fetched_at) "
                "VALUES (?,?,?,?,?,?) ON CONFLICT(kind, mbid) DO UPDATE SET "
                "status=excluded.status, data=excluded.data, image=excluded.image, "
                "fetched_at=excluded.fetched_at",
                (kind, mbid, status, json.dumps(fields) if fields else None, image, time.time()))
        return status == 200

    def run_once(self):
        todo = self.pending()
        self.total, self.done, self.failed = len(todo), 0, 0
        for kind, mbid in todo:
            if self.stop_event.is_set():
                break
            self.current = f"{kind} {mbid}"
            try:
                ok = self.fetch_one(kind, mbid)
            except Exception as e:          # one bad record must not stop the rest
                self.last_error = f"{kind} {mbid}: {e!r}"
                ok = False
            if ok:
                self.done += 1
            else:
                self.failed += 1
        self.current = None

    def status(self):
        return {"running": bool(self.current), "done": self.done, "failed": self.failed,
                "total": self.total, "last_error": self.last_error}


def load(db, kind, mbids):
    """{mbid: fields} for the records of one kind that have been fetched."""
    mbids = [m for m in set(mbids) if m]
    out = {}
    for i in range(0, len(mbids), 500):
        part = mbids[i:i + 500]
        marks = ",".join("?" * len(part))
        for r in db.con.execute(
                f"SELECT mbid, data, image FROM info WHERE kind=? AND status=200 "
                f"AND mbid IN ({marks})", (kind, *part)):
            data = json.loads(r["data"]) if r["data"] else {}
            data["image"] = r["image"] or ""
            out[r["mbid"]] = data
    return out
