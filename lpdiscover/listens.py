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
