"""MusicBrainz: a polite client, a cache, and the credits a release carries.

The web service allows one request per second per client and asks for a
User-Agent naming the application and a way to reach its author. ``Client``
spaces requests at least ``interval`` apart across threads and backs off when
the service answers 503 (its rate limiter), honouring Retry-After.

Every answer is kept in ``mb_cache`` as fetched, so credits can be rebuilt
without asking again, and a 404 is remembered so a release that is gone from
MusicBrainz is not asked for on every run.

``release_credits`` turns one release's JSON into credit rows at three levels:
the release itself (producer, engineer, art direction), each recording on it
(instruments, vocals, mix), and the work each recording performs (composer,
lyricist, writer).
"""
import json
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

API = "https://musicbrainz.org/ws/2"
USER_AGENT = "lp-discover/{version} ( https://github.com/dkoch84/lp )"

RELEASE_INC = ("artist-credits+labels+recordings+release-groups+media+artist-rels"
               "+recording-level-rels+work-rels+work-level-rels")
ARTIST_INC = "artist-rels+url-rels"


class Client:
    def __init__(self, version="dev", interval=1.1, opener=None, sleep=time.sleep, headers=None):
        self.user_agent = USER_AGENT.format(version=version)
        self.headers = headers or {}             # e.g. a ListenBrainz Authorization
        self.interval = interval
        self._open = opener or urllib.request.urlopen
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next = 0.0

    def _wait_turn(self):
        with self._lock:
            now = time.monotonic()
            delay = self._next - now
            self._next = max(now, self._next) + self.interval
        if delay > 0:
            self._sleep(delay)

    def get(self, kind, mbid, inc, tries=5):
        """(status, parsed JSON or None) for one MusicBrainz entity."""
        return self.fetch(f"{API}/{kind}/{urllib.parse.quote(mbid)}?inc={inc}&fmt=json", tries=tries)

    def browse(self, kind, query, tries=5):
        """A MusicBrainz browse, e.g. browse("release-group", "artist=...")."""
        return self.fetch(f"{API}/{kind}?{query}&fmt=json", tries=tries)

    def fetch(self, url, body=None, tries=5):
        """(status, parsed JSON or None) for any JSON URL, POSTing body as
        JSON when given. Retries a 503 or a network error with growing
        pauses; any other HTTP error is returned as its status."""
        pause = 2.0
        data = json.dumps(body).encode() if body is not None else None
        for attempt in range(tries):
            self._wait_turn()
            headers = {"User-Agent": self.user_agent, "Accept": "application/json",
                       **self.headers}
            if data is not None:
                headers["Content-Type"] = "application/json"
            req = urllib.request.Request(url, data=data, headers=headers)
            try:
                with self._open(req, timeout=30) as res:
                    return res.status, json.load(res)
            except urllib.error.HTTPError as e:
                if e.code not in (429, 503) or attempt == tries - 1:
                    return e.code, None
                retry = e.headers.get("Retry-After") if e.headers else None
                self._sleep(float(retry) if retry and retry.isdigit() else pause)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                if attempt == tries - 1:
                    return 0, None
                self._sleep(pause)
            pause = min(pause * 2, 60.0)
        return 0, None


def cached(db, kind, mbid):
    """(status, data) from the cache, or None if never fetched."""
    row = db.con.execute("SELECT status, json FROM mb_cache WHERE kind=? AND mbid=?",
                         (kind, mbid)).fetchone()
    if row is None:
        return None
    return row["status"], (json.loads(row["json"]) if row["json"] else None)


def store(db, kind, mbid, status, data):
    with db.con:
        db.con.execute(
            "INSERT INTO mb_cache(kind, mbid, status, json, fetched_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(kind, mbid) DO UPDATE SET status=excluded.status, "
            "json=excluded.json, fetched_at=excluded.fetched_at",
            (kind, mbid, status, json.dumps(data) if data is not None else None, time.time()))


# --- credits from a release ---

def _detail(rel):
    attrs = [a for a in rel.get("attributes", []) if a]
    return ", ".join(attrs)


def _artist_rels(relations):
    for r in relations or ():
        if r.get("target-type") == "artist" and r.get("artist"):
            yield r


def release_credits(data):
    """Credits in a release's JSON: a list of dicts with keys
    recording (mbid or None for the whole release), disc, track (positions),
    person_mbid, person, role, detail."""
    out = []
    for r in _artist_rels(data.get("relations")):
        out.append(dict(recording=None, disc=0, track=0, person_mbid=r["artist"]["id"],
                        person=r["artist"]["name"], role=r["type"], detail=_detail(r)))
    for medium in data.get("media", []):
        disc = medium.get("position") or 0
        for t in medium.get("tracks", []):
            rec = t.get("recording") or {}
            pos = t.get("position") or 0
            base = dict(recording=rec.get("id"), disc=disc, track=pos)
            for r in _artist_rels(rec.get("relations")):
                out.append(dict(base, person_mbid=r["artist"]["id"], person=r["artist"]["name"],
                                role=r["type"], detail=_detail(r)))
            for r in rec.get("relations", []):
                work = r.get("work") if r.get("target-type") == "work" else None
                if not work:
                    continue
                for w in _artist_rels(work.get("relations")):
                    out.append(dict(base, person_mbid=w["artist"]["id"],
                                    person=w["artist"]["name"], role=w["type"],
                                    detail=_detail(w)))
    return out


def _same_track(ours, theirs):
    """Whether a file and the release's track at its position are the same
    recording, by title or by length (within 5 seconds)."""
    def plain(s):
        return "".join(c for c in unicodedata.normalize("NFKD", s.casefold()) if c.isalnum())
    title = plain(ours["title"])
    if title and title == plain(theirs.get("title") or ""):
        return True
    length = theirs.get("length") or (theirs.get("recording") or {}).get("length")
    return bool(length and ours["duration"] and abs(length / 1000 - ours["duration"]) <= 5)


def apply_release(db, album_id, data):
    """Replace an album's MusicBrainz credits with those in data. Tracks are
    matched by recording id, else by disc and track number: a track with an id
    the release does not have must also agree in title or length."""
    con = db.con
    tracks = con.execute("SELECT id, recording_mbid, disc_no, track_no, title, duration "
                         "FROM tracks WHERE album_id=?", (album_id,)).fetchall()
    release = {(m.get("position") or 1, t.get("position") or 0): t
               for m in data.get("media", []) for t in m.get("tracks", [])}
    recordings = {(t.get("recording") or {}).get("id") for t in release.values()}
    by_rec = {t["recording_mbid"]: t["id"] for t in tracks if t["recording_mbid"]}
    # MusicBrainz merges duplicate recordings, so a file tagged before a merge
    # has an id the release no longer lists. Another title and length at that
    # position is a different recording, and its credits differ.
    by_pos = {}
    for t in tracks:
        pos = (t["disc_no"] or 1, t["track_no"])
        if not t["recording_mbid"] or (t["recording_mbid"] not in recordings and pos in release
                                       and _same_track(t, release[pos])):
            by_pos[pos] = t["id"]
    rows = []
    for c in release_credits(data):
        track_id = None
        if c["recording"]:
            track_id = by_rec.get(c["recording"]) or by_pos.get((c["disc"] or 1, c["track"]))
            if track_id is None:
                continue                # a track this copy of the album does not have
        rows.append((album_id, track_id, c["person_mbid"], c["person"], c["role"], c["detail"]))
    with con:
        con.execute("DELETE FROM credits WHERE album_id=? AND source='mb'", (album_id,))
        con.executemany("INSERT INTO credits(album_id, track_id, person_mbid, person, role, "
                        "detail, source) VALUES (?,?,?,?,?,?, 'mb')", rows)
    return len(rows)


# --- background fill ---

# Bump to write every album's credits from the cache once more. 1: rescans used
# to drop the credits on a retagged album's tracks and not put them back.
# 2: tracks whose recording was merged into another on MusicBrainz match too.
CREDITS_VERSION = 2


class Fetcher:
    """Fetches every release in the library that is not cached yet, one at a
    time, and writes its credits. Runs on its own thread; ``status()`` says
    how far it is."""

    # A transient failure (503, network) is tried again on the next hourly
    # round; a 404 is final until the library changes. enricher (an
    # info.Enricher) runs after the releases in each round.
    def __init__(self, db, client, retry_failed_after=3600, enricher=None):
        self.db = db
        self.client = client
        self.enricher = enricher
        self.retry_failed_after = retry_failed_after
        self._thread = None
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.done = 0
        self.failed = 0
        self.total = 0
        self.current = None
        self.last_error = None
        self.failing = None

    def pending(self):
        """Release ids in the library with no usable cache entry."""
        cutoff = time.time() - self.retry_failed_after
        rows = self.db.con.execute(
            "SELECT DISTINCT a.release_mbid FROM albums a "
            "LEFT JOIN mb_cache c ON c.kind='release' AND c.mbid=a.release_mbid "
            "WHERE a.release_mbid != '' AND (c.mbid IS NULL "
            "  OR (c.status NOT IN (200, 404) AND c.fetched_at < ?)) "
            "ORDER BY a.release_mbid", (cutoff,)).fetchall()
        return [r[0] for r in rows]

    def apply_cached(self):
        """Write credits for every album whose release is already cached but
        has no MusicBrainz credits yet (new folders of a known release, or a
        rebuilt index); for every album, once, after CREDITS_VERSION changes."""
        con = self.db.con
        redo = str(self.db.get_meta("credits_version", "")) != str(CREDITS_VERSION)
        rows = con.execute(
            "SELECT a.id, c.json FROM albums a JOIN mb_cache c "
            "ON c.kind='release' AND c.mbid=a.release_mbid AND c.status=200 "
            "WHERE ? OR NOT EXISTS (SELECT 1 FROM credits WHERE album_id=a.id AND source='mb')",
            (redo,)).fetchall()
        if redo:
            # credits of a release an album was since moved away from
            with con:
                con.execute("DELETE FROM credits WHERE source='mb' AND album_id NOT IN "
                            "(SELECT a.id FROM albums a JOIN mb_cache c ON c.kind='release' "
                            "AND c.mbid=a.release_mbid AND c.status=200)")
        for r in rows:
            apply_release(self.db, r["id"], json.loads(r["json"]))
        if redo:
            self.db.set_meta("credits_version", CREDITS_VERSION)
        return len(rows)

    def fetch_one(self, mbid):
        status, data = self.client.get("release", mbid, RELEASE_INC)
        store(self.db, "release", mbid, status, data)
        if status == 200 and data is not None:
            for row in self.db.con.execute("SELECT id FROM albums WHERE release_mbid=?", (mbid,)):
                apply_release(self.db, row["id"], data)
            return True
        self.last_error = f"{mbid}: HTTP {status}"
        return False

    def run_once(self):
        self.apply_cached()
        todo = self.pending()
        self.total, self.done, self.failed = len(todo), 0, 0
        for mbid in todo:
            if self._stop.is_set():
                break
            self.current = mbid
            if self.fetch_one(mbid):
                self.done += 1
            else:
                self.failed += 1
        self.current = None
        if self.enricher and not self._stop.is_set():
            self.enricher.run_once()

    def start(self):
        if self._thread and self._thread.is_alive():
            self._wake.set()
            return
        self._stop.clear()

        def loop():
            while not self._stop.is_set():
                try:
                    self.run_once()
                    self.failing = None
                except Exception as e:      # keep the service up; say why
                    self.last_error = self.failing = repr(e)
                self._wake.wait(3600)       # look again hourly, or when woken
                self._wake.clear()
        self._thread = threading.Thread(target=loop, name="mb-fetcher", daemon=True)
        self._thread.start()

    def wake(self):
        self._wake.set()

    def stop(self):
        self._stop.set()
        self._wake.set()
        if self.enricher:
            self.enricher.stop_event.set()

    def status(self):
        return {"running": bool(self.current), "done": self.done, "failed": self.failed,
                "total": self.total, "current": self.current, "last_error": self.last_error,
                "failing": self.failing, "info": self.enricher.status() if self.enricher else None}
