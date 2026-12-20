"""Artists beyond the library: who to listen to next.

Two sources, both keyed by MusicBrainz artist id:

    similar     ListenBrainz's similar artists (from what people listen to in
                the same sessions) for every artist in the library
    members     the other bands of the members of every band in the library
                (MusicBrainz "member of band" relationships)

    shows       artists who shared a bill with a library artist (MusicBrainz
                events): a small bill is a tour or a support slot and counts a
                lot; a festival counts a little

    fans        what Bandcamp's fans of a library album also bought (the vibe
                worker keeps those lists in vibe_links), found on MusicBrainz
                by their Bandcamp address: small bands the other sources
                barely know

A candidate scores for every library artist that points at it, weighted by
how close the match is, by how much and how lately you play that artist
(lpdiscover/listens.py; without listens, by how many of their albums the
library holds), and by how you rate their albums (rating_factor).
Anything already in the library is left out. ``Scout`` fetches what is
missing on its own thread: the sources first, then for the best candidates
their MusicBrainz and Wikipedia details (lpdiscover/info.py), their albums
and how many people listen to them.

Everything fetched lands in mb_cache under its own kind:

    lb-similar   ListenBrainz similar artists of a library artist
    artist-rels  an artist's MusicBrainz relationships (bands and members)
    rg-browse    an artist's albums and EPs, with ratings
    lb-pop       an artist's ListenBrainz listen and listener counts
    lb-top-rg    an artist's albums by ListenBrainz listeners (needs a token)
    events       a library artist's MusicBrainz events, with who played
    bc-artist    the MusicBrainz artist of a band on a Bandcamp page, keyed by
                 "<host>|<name>" (a label's page carries many bands)
"""
import json
import math
import re
import threading
import time
import urllib.parse

from lpdiscover import listens, mb
from lpdiscover.db import RATING_KEY

LB_SIMILAR = ("https://labs.api.listenbrainz.org/similar-artists/json?artist_mbids={}"
              "&algorithm=session_based_days_7500_session_300_contribution_5_threshold_10"
              "_limit_100_filter_True_skip_30")
LB_POPULARITY = "https://api.listenbrainz.org/1/popularity/artist"
LB_TOP_ALBUMS = "https://api.listenbrainz.org/1/popularity/top-release-groups-for-artist/{}"
SHOW_WEIGHT = 0.7                # one shared bill of a few acts
SMALL_BILL = 6                   # acts on a bill that is still a tour, not a festival
VARIOUS = "89ad4ac3-39f7-470e-963a-56509c546377"
SIMILAR_PER_ARTIST = 30          # the rest of ListenBrainz's 100 is mostly noise
REFRESH_AFTER = 30 * 86400      # fetch an answer again after this long
LISTENS_EVERY = 15 * 60         # new listens are fetched this often (Recently played)
MEMBER_WEIGHT = 0.8              # a member's other band, against a perfect similarity
FANS_WEIGHT = 0.9                # bought by the fans of every one of an artist's albums
FAME = 50000                     # listeners at which an artist's score is halved: the
                                 # point is what you have not heard yet


def tour_weight(total):
    """Shows shared with one library artist, summed, with diminishing
    returns: a whole tour together counts about 2.7 shows, not 30."""
    if total <= SHOW_WEIGHT:
        return total
    return SHOW_WEIGHT * (1 + 0.5 * math.log(total / SHOW_WEIGHT))


def rating_factor(rating):
    """What your rating of an artist's albums (their mean, 0 to 10) does to
    how much they count: 5 changes nothing, 10 is four times, 0 a quarter."""
    if rating is None:
        return 1.0
    return 2 ** ((rating - 5) / 2.5)


def artist_ratings(db):
    """{library artist mbid: mean rating of their rated albums}."""
    sums = {}
    artists = album_artists(db)
    for album_id, rating in db.con.execute(
            f"SELECT a.id, r.rating FROM albums a JOIN ratings r ON r.key = {RATING_KEY}"):
        mbid = artists.get(album_id, (None,))[0]
        if mbid:
            total, n = sums.get(mbid, (0, 0))
            sums[mbid] = (total + rating, n + 1)
    return {k: total / n for k, (total, n) in sums.items()}


def fame_factor(listeners):
    """How much an artist's popularity holds its score back."""
    return 1 / (1 + (listeners or 0) / FAME)


def load_kind(db, kind, mbids=None):
    """{mbid: data} for the 200 answers of one cache kind."""
    sql = "SELECT mbid, json FROM mb_cache WHERE kind=? AND status=200"
    rows = db.con.execute(sql, (kind,)).fetchall()
    want = set(mbids) if mbids is not None else None
    out = {}
    for mbid, text in rows:
        if text and (want is None or mbid in want):
            data = json.loads(text)
            if data is not None:
                out[mbid] = data
    return out


def fetched(db, kind, retry_after, refresh_after=None, table="mb_cache"):
    """mbids of one kind that need no fetch: answered within refresh_after
    (bands tour and release; answers go stale), or tried within
    retry_after. table is mb_cache, or info for artists' details."""
    now = time.time()
    refresh_after = REFRESH_AFTER if refresh_after is None else refresh_after
    return {r[0] for r in db.con.execute(
        f"SELECT mbid FROM {table} WHERE kind=? AND ((status IN (200, 404) AND fetched_at >= ?) "
        "OR fetched_at >= ?)", (kind, now - refresh_after, now - retry_after))}


def store(db, kind, mbid, status, data):
    """mb.store, except that a failed refresh keeps the answer already held
    (it is tried again on the next round)."""
    if status not in (200, 404):
        held = mb.cached(db, kind, mbid)
        if held and held[0] == 200:
            return
    mb.store(db, kind, mbid, status, data)


def norm(name):
    """A name to compare by: case, spaces and punctuation aside."""
    return re.sub(r"[\W_]+", "", (name or "").casefold())


def album_artists(db):
    """{album id: (artist mbid or None, artist name)}. An album whose tags
    carry no artist id gets the id another album by the same name carries,
    else the one your listens of that name were matched to (the most
    common, when they disagree)."""
    rows = db.con.execute("SELECT id, artist, artist_mbids FROM albums").fetchall()
    known = {}
    for r in rows:
        ids = r["artist_mbids"].split()
        if ids:
            known.setdefault(norm(r["artist"]), ids[0])
    heard = {}
    for artist, ids, n in db.con.execute(
            "SELECT artist, artist_mbids, COUNT(*) FROM listens WHERE artist_mbids != '' "
            "AND instr(artist_mbids, ' ') = 0 GROUP BY artist, artist_mbids"):
        key = norm(artist)
        if n > heard.get(key, (None, 0))[1]:
            heard[key] = (ids, n)
    out = {}
    for r in rows:
        ids = r["artist_mbids"].split()
        key = norm(r["artist"])
        mbid = ids[0] if ids else known.get(key) or heard.get(key, (None,))[0]
        out[r["id"]] = (mbid, r["artist"])
    return out


def album_keys(db):
    """{album id: artist key}: the resolved artist id (see album_artists),
    else "n:" and the name, as graph.artist_key spells it."""
    return {i: mbid or "n:" + name for i, (mbid, name) in album_artists(db).items()}


def library_artists(db):
    """{mbid: (name, albums)} for the album artists the library knows by id
    (their own, or one album_artists found for them)."""
    out = {}
    for mbid, artist in album_artists(db).values():
        if not mbid or mbid == VARIOUS:
            continue
        name, n = out.get(mbid, (artist, 0))
        out[mbid] = (name, n + 1)
    return out


def bandcamp_key(url, name):
    """The bc-artist cache key of a band on a Bandcamp page."""
    return f"{urllib.parse.urlsplit(url).netloc.lower()}|{norm(name)}"


def fans_bought(db):
    """{library artist mbid: {bc-artist key: (url, name, share)}}: what the
    Bandcamp fans of the artist's albums also bought, share being the part
    of their albums (found on Bandcamp) whose fans bought it."""
    paths = dict(db.con.execute("SELECT path, id FROM albums"))
    artists = album_artists(db)
    albums, bought = {}, {}
    for src, dst, name in db.con.execute(
            "SELECT src, dst, artist FROM vibe_links WHERE src LIKE 'lib:%'"):
        album_id = paths.get(src[4:])
        mbid = artists.get(album_id, (None,))[0]
        if not mbid or mbid == VARIOUS or not norm(name):
            continue
        albums.setdefault(mbid, set()).add(album_id)
        got = bought.setdefault(mbid, {}).setdefault(bandcamp_key(dst, name), [dst, name, set()])
        got[2].add(album_id)
    return {m: {k: (url, name, len(ids) / len(albums[m])) for k, (url, name, ids) in per.items()}
            for m, per in bought.items()}


def _members(rels):
    """(person mbid, name) for the members of a band."""
    return [(r["artist"]["id"], r["artist"]["name"]) for r in rels.get("relations", [])
            if r.get("type") == "member of band" and r.get("direction") == "backward"
            and r.get("artist")]


def _bands(rels):
    """(band mbid, name) a person is or was a member of."""
    return [(r["artist"]["id"], r["artist"]["name"]) for r in rels.get("relations", [])
            if r.get("type") == "member of band" and r.get("direction") == "forward"
            and r.get("artist")]


def candidates(db):
    """Artists not in the library, best first: [{mbid, name, score, match,
    listeners, because: [library mbid], members: [{member, band}]}]. match
    is how well they fit; score is match held back by fame_factor."""
    lib = library_artists(db)
    # every album artist's name, ids or not: what you have is never suggested
    lib_names = {norm(a) for (a,) in db.con.execute("SELECT DISTINCT artist FROM albums")}
    heard = listens.plays(db, lib)
    rated = artist_ratings(db)
    out = {}

    def counts(ref):
        """How much a library artist's pointers count."""
        base = 1 + math.log(lib[ref][1]) if heard is None else listens.weight(heard.get(ref))
        return base * rating_factor(rated.get(ref))

    def add(mbid, name, weight, because=None, member=None, show=None, kind=None):
        if mbid in lib or mbid == VARIOUS or norm(name) in lib_names:
            return
        c = out.setdefault(mbid, {"mbid": mbid, "name": name, "score": 0.0,
                                  "because": {}, "members": [], "shows": [], "sources": {}})
        c["score"] += weight
        if because:
            c["because"][because] = c["because"].get(because, 0) + weight
            got = c["sources"].setdefault(because, {})
            got[kind] = got.get(kind, 0) + weight
        if member:
            c["members"].append(member)
        if show:
            c["shows"].append(show)

    for ref, data in load_kind(db, "lb-similar", lib).items():
        rows = [r for r in data if isinstance(r, dict) and r.get("artist_mbid")]
        rows = rows[:SIMILAR_PER_ARTIST]
        if not rows:
            continue
        top = max(r.get("score") or 0 for r in rows) or 1
        held = counts(ref)
        for r in rows:
            add(r["artist_mbid"], r.get("name") or "", (r.get("score") or 0) / top * held,
                because=ref, kind="similar")

    rels = load_kind(db, "artist-rels")
    for band in lib:
        for person, person_name in _members(rels.get(band, {})):
            for other, other_name in _bands(rels.get(person, {})):
                if other != band:
                    add(other, other_name, MEMBER_WEIGHT * counts(band), because=band, kind="member",
                        member={"key": person, "name": person_name,
                                "of": {"key": band, "name": lib[band][0]}})

    for ref, data in load_kind(db, "events", lib).items():
        billed = {}                     # candidate: (name, summed show weight, [show])
        for e in data.get("events", []):
            lineup = {r["artist"]["id"]: r["artist"]["name"] for r in e.get("relations", [])
                      if r.get("target-type") == "artist" and r.get("artist")}
            if ref not in lineup or len(lineup) < 2:
                continue
            small = len(lineup) <= SMALL_BILL and e.get("type") != "Festival"
            weight = SHOW_WEIGHT if small else SHOW_WEIGHT * 2 / len(lineup)
            show = {"name": e.get("name", ""), "date": (e.get("life-span") or {}).get("begin", ""),
                    "small": small, "with": {"key": ref, "name": lib[ref][0]}}
            for mbid, name in lineup.items():
                if mbid != ref:
                    _, total, shows = billed.get(mbid, (name, 0.0, []))
                    billed[mbid] = (name, total + weight, shows + [show])
        for mbid, (name, total, shows) in billed.items():
            kind = "tour" if any(sh["small"] for sh in shows) else "festival"
            add(mbid, name, tour_weight(total) * counts(ref), because=ref, kind=kind)
            for show in shows:
                add(mbid, name, 0, show=show)

    found = load_kind(db, "bc-artist")
    for ref, per in fans_bought(db).items():
        if ref not in lib:
            continue
        held = counts(ref)
        for key, (_, _, share) in per.items():
            hit = found.get(key)
            if hit and hit.get("id"):
                add(hit["id"], hit.get("name") or "", FANS_WEIGHT * share * held,
                    because=ref, kind="fans")

    pops = load_kind(db, "lb-pop", out)
    for c in out.values():
        c["listeners"] = (pops.get(c["mbid"]) or {}).get("total_user_count")
        c["match"] = c["score"]
        c["score"] *= fame_factor(c["listeners"])

    ranked = sorted(out.values(), key=lambda c: (-c["score"], c["name"].lower()))
    for c in ranked:
        c["because"] = [k for k, _ in sorted(c["because"].items(), key=lambda kv: -kv[1])]
        seen, members = set(), []
        for m in c["members"]:
            if (m["key"], m["of"]["key"]) not in seen:
                seen.add((m["key"], m["of"]["key"]))
                members.append(m)
        c["members"] = members
        c["shows"].sort(key=lambda sh: (not sh["small"], sh["date"] or ""), reverse=False)
    return ranked


def albums_of(browse, top=None):
    """An artist's studio albums and EPs from a release-group browse, oldest
    first, each with its rating votes and (from top, a compact lb-top-rg)
    its ListenBrainz listeners: the guesses at where to start."""
    heard = {t["id"]: t["listeners"] for t in (top or [])}
    out = []
    for g in browse.get("release-groups", []):
        if g.get("primary-type") not in ("Album", "EP") or g.get("secondary-types"):
            continue
        rating = g.get("rating") or {}
        out.append({"id": g["id"], "title": g.get("title", ""),
                    "year": (g.get("first-release-date") or "")[:4],
                    "type": g["primary-type"].lower(),
                    "votes": rating.get("votes-count") or 0,
                    "listeners": heard.get(g["id"]),
                    "rating": rating.get("value")})
    out.sort(key=lambda a: (a["year"] or "9999", a["title"].lower()))
    return out


def start_here(albums):
    """The album to try first: the most listened to, else the most rated,
    else the first."""
    full = [a for a in albums if a["type"] == "album"] or albums
    if not full:
        return None
    return max(full, key=lambda a: (a.get("listeners") or 0, a["votes"],
                                    -int(a["year"] or 9999)))


class Scout:
    """Fetches what ``candidates`` needs, on its own thread."""

    def __init__(self, db, client, lb, enricher, describe=120, retry_after=86400,
                 lb_token=False, refresh_after=REFRESH_AFTER):
        self.db = db
        self.client = client          # mb.Client for MusicBrainz
        self.lb = lb                  # mb.Client with its own pace for ListenBrainz
        self.enricher = enricher      # info.Enricher, for candidates' details
        self.describe = describe      # how many candidates get the full treatment
        self.retry_after = retry_after
        self.refresh_after = refresh_after
        self.lb_token = lb_token      # lb has a token: albums by listeners
        self.stage = None
        self.done = self.total = 0
        self.last_error = None
        self.failing = None            # a whole step failing now (see heartbeat)
        self._wanted = set()           # asked for by a page: details first
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None

    def _each(self, stage, todo, fetch):
        self.stage, self.done, self.total = stage, 0, len(todo)
        for item in todo:
            if self._stop.is_set():
                return
            try:
                fetch(item)
            except Exception as e:      # one bad answer must not stop the rest
                self.last_error = f"{stage} {item}: {e!r}"
            self.done += 1

    def _have(self, kind, table="mb_cache"):
        return fetched(self.db, kind, self.retry_after, self.refresh_after, table)

    def _similar(self, mbid):
        status, data = self.lb.fetch(LB_SIMILAR.format(mbid))
        store(self.db, "lb-similar", mbid, status, data)

    def _rels(self, mbid):
        status, data = self.client.get("artist", mbid, "artist-rels")
        store(self.db, "artist-rels", mbid, status, data)

    def _albums(self, mbid):
        status, data = self.client.browse(
            "release-group", f"artist={mbid}&type=album|ep&inc=ratings&limit=100")
        store(self.db, "rg-browse", mbid, status, data)

    def _events(self, mbid):
        status, data = self.client.browse("event", f"artist={mbid}&inc=artist-rels&limit=100")
        store(self.db, "events", mbid, status, data)

    def _top_albums(self, mbid):
        status, data = self.lb.fetch(LB_TOP_ALBUMS.format(mbid))
        compact = [{"id": r["release_group_mbid"], "listeners": r.get("total_user_count") or 0}
                   for r in (data or []) if isinstance(r, dict) and r.get("release_group_mbid")]
        store(self.db, "lb-top-rg", mbid, status, compact if status == 200 else None)

    def _fans(self, item):
        """The MusicBrainz artist of a band on a Bandcamp page: by the page's
        address (an artist's own Bandcamp), else, for a label's page, by a
        name only one artist has."""
        key, url, name = item
        host = urllib.parse.urlsplit(url).netloc.lower()
        resource = urllib.parse.quote(f"https://{host}/", safe="")
        status, data = self.client.fetch(f"{mb.API}/url?resource={resource}&inc=artist-rels&fmt=json")
        found = None
        if status == 200:
            artists = [r["artist"] for r in (data or {}).get("relations", []) if r.get("artist")]
            same = [a for a in artists if norm(a.get("name")) == norm(name)]
            found = (same or (artists if len(artists) == 1 else [None]))[0]
        if found is None and status in (200, 404):
            query = urllib.parse.quote(f'artist:"{name}"')
            status, data = self.client.fetch(f"{mb.API}/artist?query={query}&limit=5&fmt=json")
            exact = [a for a in (data or {}).get("artists", []) if norm(a.get("name")) == norm(name)]
            found = exact[0] if status == 200 and len(exact) == 1 else None
        if found:
            store(self.db, "bc-artist", key, 200, {"id": found["id"], "name": found.get("name", name)})
        else:
            store(self.db, "bc-artist", key, 404 if status in (200, 404) else status, None)

    def _describe(self, mbid):
        self.enricher.fetch_one("artist", mbid)

    def _popularity(self, mbids):
        for i in range(0, len(mbids), 50):
            if self._stop.is_set():
                return
            part = mbids[i:i + 50]
            self.done = i
            status, data = self.lb.fetch(LB_POPULARITY, {"artist_mbids": part})
            got = {r["artist_mbid"]: r for r in (data or []) if isinstance(r, dict)}
            for m in part:
                store(self.db, "lb-pop", m, status if m in got or status != 200 else 404,
                         got.get(m))

    def run_once(self):
        if self.lb_token:
            self.stage, self.done, self.total = "listens", 0, 1
            try:
                listens.sync(self.db, self.lb)
                self.failing = None
            except Exception as e:      # recommendations still work on what is held
                self.last_error = self.failing = f"listens: {e!r}"
        lib = list(library_artists(self.db))
        have = self._have("lb-similar")
        self._each("similar", [m for m in lib if m not in have], self._similar)
        self._details()
        have = self._have("events")
        self._each("shows", [m for m in lib if m not in have], self._events)
        self._details()
        have = self._have("artist-rels")
        self._each("bands", [m for m in lib if m not in have], self._rels)
        rels = load_kind(self.db, "artist-rels")
        people = {p for band in lib for p, _ in _members(rels.get(band, {}))}
        have = self._have("artist-rels")
        self._each("members", sorted(people - have), self._rels)
        self._details()
        have = self._have("bc-artist")
        todo = {k: (k, url, name) for per in fans_bought(self.db).values()
                for k, (url, name, _) in per.items() if k not in have}
        self._each("fans", sorted(todo.values()), self._fans)
        self._details()
        self.stage = None

    def _details(self):
        """Details, albums and listeners for the best candidates."""
        if self._stop.is_set():
            return
        popular = self._have("lb-pop")
        missing = [c["mbid"] for c in candidates(self.db) if c["mbid"] not in popular]
        if missing:
            self.stage, self.done, self.total = "listeners", 0, len(missing)
            self._popularity(missing)
        best = [c["mbid"] for c in candidates(self.db)[:self.describe]]
        best += sorted(self._wanted - set(best))
        described = self._have("artist", table="info")
        have = self._have("rg-browse")
        todo = [m for m in best if m not in described or m not in have]

        def one(mbid):
            if mbid not in described:
                self._describe(mbid)
            if mbid not in have:
                self._albums(mbid)
        self._each("details", todo, one)
        if self.lb_token:
            have = self._have("lb-top-rg")
            self._each("albums", [m for m in best if m not in have], self._top_albums)

    def start(self):
        if self._thread and self._thread.is_alive():
            self._wake.set()
            return

        def loop():
            while not self._stop.is_set():
                try:
                    self.run_once()
                except Exception as e:
                    self.last_error = self.failing = repr(e)
                    self.stage = None
                self._wake.wait(6 * 3600)
                self._wake.clear()
        self._thread = threading.Thread(target=loop, name="scout", daemon=True)
        self._thread.start()
        if self.lb_token:
            threading.Thread(target=self._listen_loop, name="listens", daemon=True).start()

    def _listen_loop(self):
        """Keep the listens current between the scout's rounds, so the home
        page's Recently played follows what you play. Usually one request; a
        failure here is left to the scout's own sync to report."""
        while not self._stop.wait(LISTENS_EVERY):
            try:
                listens.sync(self.db, self.lb)
            except Exception:
                pass

    def wake(self):
        self._wake.set()

    def want(self, mbids):
        """Fetch details and albums for these candidates soon (a page is
        waiting for them), whatever their rank."""
        new = set(mbids) - self._wanted
        if new:
            self._wanted |= new
            self.wake()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def status(self):
        return {"stage": self.stage, "done": self.done, "total": self.total,
                "last_error": self.last_error, "failing": self.failing}
