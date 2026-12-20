"""What you listen to, from ListenBrainz, and how much each library artist counts.

With a ListenBrainz token the scout copies your listens into the listens
table: everything the first time, then only what is newer. Each library
artist then gets a weight from them: plays fade with a half-life (a play
three months ago counts half as much as one today) and a little of the
all-time count stays, so old favourites do not vanish. An artist you never
play counts for very little, whatever the library holds of them.
"""
import math
import time
import urllib.parse

LB_VALIDATE = "https://api.listenbrainz.org/1/validate-token"
LB_LISTENS = "https://api.listenbrainz.org/1/user/{}/listens?count=1000"
HALF_LIFE = 90 * 86400          # a play this long ago counts half
NEVER = 0.1                     # weight of a library artist you never play
PLAYED = 0.3                    # floor for one you have played at all
ALL_TIME = 0.2                  # how much the all-time count adds


def _row(listen):
    meta = listen.get("track_metadata") or {}
    mapping = meta.get("mbid_mapping") or {}
    extra = meta.get("additional_info") or {}
    ids = mapping.get("artist_mbids") or extra.get("artist_mbids") or []
    recording = (mapping.get("recording_mbid") or extra.get("recording_mbid")
                 or meta.get("track_name") or "")
    return (int(listen["listened_at"]), recording, " ".join(ids), meta.get("artist_name") or "")


def sync(db, lb):
    """Fetch listens newer than the newest held. Returns how many were added,
    or None when the token is missing or refused. Pages are kept until the
    whole gap is fetched, so a failure halfway leaves no hole."""
    user = db.get_meta("listenbrainz_user")
    if not user:
        status, data = lb.fetch(LB_VALIDATE)
        if status != 200 or not data or not data.get("valid"):
            return None
        user = data["user_name"]
        db.set_meta("listenbrainz_user", user)
    newest = db.con.execute("SELECT MAX(listened_at) FROM listens").fetchone()[0] or 0
    rows, max_ts = [], None
    while True:
        url = LB_LISTENS.format(urllib.parse.quote(user, safe=""))
        if max_ts:
            url += f"&max_ts={max_ts}"
        status, data = lb.fetch(url)
        if status != 200 or not data:
            raise RuntimeError(f"listens: HTTP {status}")
        page = data.get("payload", {}).get("listens") or []
        new = [_row(x) for x in page if int(x["listened_at"]) > newest]
        rows += new
        if not page or len(new) < len(page):
            break
        max_ts = min(int(x["listened_at"]) for x in page)
    with db.con:
        db.con.executemany("INSERT OR IGNORE INTO listens VALUES (?, ?, ?, ?)", rows)
    return len(rows)


def plays(db, lib, now=None):
    """{library mbid: (recent, total)} where recent is plays faded by
    HALF_LIFE. lib is {mbid: (name, ...)}; a listen without ids is matched
    by artist name. None when no listens are held at all."""
    now = now or time.time()
    from lpdiscover.outside import norm
    by_name = {norm(v[0]): k for k, v in lib.items()}
    out, any_rows = {}, False
    for at, ids, artist in db.con.execute("SELECT listened_at, artist_mbids, artist FROM listens"):
        any_rows = True
        hits = [i for i in ids.split() if i in lib]
        if not hits and norm(artist) in by_name:
            hits = [by_name[norm(artist)]]
        fade = 0.5 ** (max(now - at, 0) / HALF_LIFE)
        for h in hits:
            recent, total = out.get(h, (0.0, 0))
            out[h] = (recent + fade, total + 1)
    return out if any_rows else None


def weight(played):
    """A library artist's weight from (recent, total), or None for never."""
    if not played:
        return NEVER
    recent, total = played
    return PLAYED + math.log1p(recent) + ALL_TIME * math.log1p(total)


SESSION_GAP = 3600     # seconds between two plays of one album that still make one sitting
ALBUM_PLAYS = 3        # tracks of an album heard in one sitting to count as playing it


def recent_albums(db, limit=24, gap=SESSION_GAP, need=ALBUM_PLAYS):
    """[(album id, when)] of the library albums played lately, newest
    first. A listen finds its track by recording id, else by title and
    artist; a recording on several albums goes to the one played around the
    same time (else the one played most). An album counts as played in a
    sitting where `need` of its tracks were heard, gaps under `gap` apart
    (all of them, for shorter albums); when is that sitting's last play."""
    from lpdiscover.outside import norm
    by_rec, by_name, size = {}, {}, {}
    for album_id, rec, title, artist, album_artist, count in db.con.execute(
            "SELECT t.album_id, t.recording_mbid, t.title, t.artist, a.artist, a.track_count "
            "FROM tracks t JOIN albums a ON a.id = t.album_id"):
        size[album_id] = count
        if rec:
            by_rec.setdefault(rec, set()).add(album_id)
        for who in {norm(artist), norm(album_artist)} - {""}:
            by_name.setdefault((norm(title), who), set()).add(album_id)
    plays = []                             # (when, what was played, candidate albums)
    for at, rec, artist in db.con.execute(
            "SELECT listened_at, recording, artist FROM listens ORDER BY listened_at"):
        found = by_rec.get(rec) or by_name.get((norm(rec), norm(artist)))
        if found:
            plays.append((at, rec, found))
    sure = {}                              # album id -> times it alone could be
    for at, _rec, found in plays:
        if len(found) == 1:
            sure.setdefault(next(iter(found)), []).append(at)
    heard = {}                             # album id -> [(when, recording)]
    for at, rec, found in plays:
        if len(found) > 1:
            found = [max(sorted(found), key=lambda a: (
                any(abs(t - at) < gap for t in sure.get(a, ())), len(sure.get(a, ()))))]
        heard.setdefault(next(iter(found)), []).append((at, rec))
    last = {}
    for album_id, times in heard.items():
        want = min(need, size.get(album_id) or need)
        sitting, prev = set(), None
        for at, rec in times:              # oldest first
            if prev is not None and at - prev > gap:
                sitting = set()
            sitting.add(rec)
            prev = at
            if len(sitting) >= want:
                last[album_id] = at
    return sorted(last.items(), key=lambda x: -x[1])[:limit]
