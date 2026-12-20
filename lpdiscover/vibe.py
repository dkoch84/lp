"""The vibe of an album, from its sound, and albums beyond the library that
share it.

Every album is described by listening to it: up to TRACKS tracks spread over
the record, three CLIP second clips of each (a quarter, half and three
quarters in). Each clip goes through Discogs-EffNet (Essentia's model trained
on four million records), which gives a 1280 number description of the sound
(texture, weight, density, movement) and 400 style scores; a small head on
top gives MTG-Jamendo's mood and theme scores, which only name what is found.
An album's vibe is the mean over its clips.

Library albums are heard from their files. Albums beyond it are heard from
Bandcamp's streams (only the bytes of the clips are fetched) or, failing
that, from YouTube; nothing but the numbers is kept.

Candidates come from Bandcamp's "fans also bought" on your albums' pages,
followed a few steps out from the ones that sound like you, and from the
outside artists lpdiscover/outside.py finds (similar, members, shows).

Matching happens in a space shaped by the library: the main directions in
which your albums differ from each other (so a difference that never comes
up in your collection counts for nothing), stretched where your ratings and
plays say a direction matters to you (the lens). Close in that space is
close in vibe; near what you love most is what you will probably like.

The models (Essentia, CC BY-NC-SA 4.0: personal use) are downloaded into the
models folder on first use. essentia and onnxruntime are optional
(requirements-vibe.txt): without them nothing here runs and the vibe rows
stay empty.
"""
import html
import json
import math
import os
import re
import subprocess
import threading
import time
import urllib.parse
import urllib.request

import numpy as np

MODELS_URL = "https://essentia.upf.edu/models/"
EFFNET = "feature-extractors/discogs-effnet/discogs-effnet-bsdynamic-1"
MOODS = "classification-heads/mtg_jamendo_moodtheme/mtg_jamendo_moodtheme-discogs-effnet-1"
RATE = 16000                    # the models hear 16 kHz mono
CLIP = 30                       # seconds per clip
SPOTS = (0.25, 0.5, 0.75)       # where in a track the clips start, as a fraction
TRACKS = 5                      # tracks heard per album
MIN_TRACK = 45                  # shorter tracks (intros, interludes) only if nothing else
KBPS = 128                      # Bandcamp streams are 128 kbit/s MP3
DIMS = 48                       # directions of the library's own space
WHITEN = 0.5                    # how much quiet directions are lifted (0 none, 1 fully)
LENS_GAIN = 6.0                 # how far your ratings and plays stretch a direction
LOVED = 0.15                    # the share of your albums that count as most loved
NEAR_LOVED = 0.3                # how much nearness to what you love counts, against the album
MAX_DEPTH = 3                   # also-bought steps from the library
DAILY = 400                     # albums heard from outside per day, at most
RETRY_AFTER = 7 * 86400         # try an album that failed again after a week
BANDCAMP_AGAIN = 90 * 86400     # look for a library album on Bandcamp again
SAME_RECORD = 0.99              # raw sound this close to a library album: the same record
NOT_INTO_FREE = 0.18            # a style you are not into, up to this much, costs nothing
NOT_INTO_PENALTY = 1.0          # past that, how hard an album is held back for it
# The mood and theme words that say something about how music sounds (the
# rest are uses: film, advertising, sport, christmas), as they are shown.
SOUND_WORDS = {"calm": "calm", "cool": "cool", "dark": "dark", "deep": "deep",
               "dramatic": "dramatic", "dream": "dreamy", "emotional": "emotional",
               "energetic": "energetic", "epic": "epic", "fast": "fast", "groovy": "groovy",
               "happy": "happy", "heavy": "heavy", "hopeful": "hopeful",
               "meditative": "meditative", "melancholic": "melancholic", "melodic": "melodic",
               "powerful": "powerful", "relaxing": "relaxed", "retro": "retro",
               "romantic": "romantic", "sad": "sad", "slow": "slow", "soft": "soft",
               "soundscape": "atmospheric", "space": "spacey", "uplifting": "uplifting",
               "upbeat": "upbeat"}


# ---------- models ----------

def model_files():
    return [EFFNET + ".onnx", EFFNET + ".json", MOODS + ".onnx", MOODS + ".json"]


def ensure_models(folder, fetch=None):
    """Download the models into folder unless they are there. True when all are."""
    os.makedirs(folder, exist_ok=True)
    fetch = fetch or (lambda url: urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": "lp-discover"}), timeout=300).read())
    for f in model_files():
        path = os.path.join(folder, os.path.basename(f))
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            continue
        data = fetch(MODELS_URL + f)
        tmp = path + ".part"
        with open(tmp, "wb") as out:
            out.write(data)
        os.replace(tmp, path)
    return True


def mood_names(folder):
    """The mood and theme words, in the order the scores are stored."""
    path = os.path.join(folder, os.path.basename(MOODS) + ".json")
    try:
        with open(path) as f:
            return json.load(f)["classes"]
    except (OSError, ValueError, KeyError):
        return []


def style_names(folder):
    path = os.path.join(folder, os.path.basename(EFFNET) + ".json")
    try:
        with open(path) as f:
            return [c.split("---")[-1] for c in json.load(f)["classes"]]
    except (OSError, ValueError, KeyError):
        return []


def available():
    """True when essentia and onnxruntime can be imported."""
    try:
        import essentia  # noqa: F401
        import onnxruntime  # noqa: F401
    except ImportError:
        return False
    return True


class Analyzer:
    """Clips of audio in, an album's vibe out."""

    def __init__(self, folder, threads=4):
        import essentia
        import essentia.standard as es
        import onnxruntime as ort
        essentia.log.warningActive = False
        essentia.log.infoActive = False
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        self._effnet = ort.InferenceSession(
            os.path.join(folder, os.path.basename(EFFNET) + ".onnx"), opts)
        self._moods = ort.InferenceSession(
            os.path.join(folder, os.path.basename(MOODS) + ".onnx"), opts)
        self._frames = es.FrameCutter(frameSize=512, hopSize=256, startFromZero=True,
                                      validFrameThresholdRatio=1)
        self._mel = es.TensorflowInputMusiCNN()
        self._lock = threading.Lock()

    def _patches(self, audio):
        """Mel patches of 128 frames, a second apart, as EffNet wants them."""
        self._frames.reset()
        bands = []
        while True:
            frame = self._frames(audio)
            if not len(frame):
                break
            bands.append(self._mel(frame))
        if len(bands) < 128:
            return np.zeros((0, 128, 96), np.float32)
        bands = np.asarray(bands, np.float32)
        return np.stack([bands[s:s + 128] for s in range(0, len(bands) - 127, 62)])

    def album(self, tracks):
        """tracks: [[clip, ...], ...], each clip float32 mono at RATE. The
        album's vibe, or None when nothing could be heard."""
        with self._lock:
            per_track = []
            for clips in tracks:
                x = [self._patches(np.asarray(c, np.float32)) for c in clips if len(c) >= RATE * 3]
                x = [p for p in x if len(p)]
                if not x:
                    continue
                x = np.concatenate(x)
                styles, emb = self._effnet.run(None, {self._effnet.get_inputs()[0].name: x})
                moods = self._moods.run(None, {self._moods.get_inputs()[0].name:
                                               emb.astype(np.float32)})[0]
                per_track.append((emb.mean(0), styles.mean(0), moods.mean(0)))
        if not per_track:
            return None
        vecs = np.array([t[0] for t in per_track])
        mean = vecs.mean(0)
        unit = vecs / np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)
        centre = mean / max(np.linalg.norm(mean), 1e-9)
        return {"vec": mean.astype(np.float32),
                "styles": np.mean([t[1] for t in per_track], 0).astype(np.float16),
                "moods": np.mean([t[2] for t in per_track], 0).astype(np.float16),
                "spread": float(np.mean(1 - unit @ centre)),
                "tracks": len(per_track)}


# ---------- audio ----------

def decode(src, start=None, length=None, data=None, timeout=120):
    """Mono float32 at RATE from a file or URL (src) or bytes (data), by ffmpeg."""
    cmd = ["ffmpeg", "-nostdin", "-v", "error"]
    if start is not None and data is None:
        cmd += ["-ss", f"{max(start, 0):.2f}"]
    if length:
        cmd += ["-t", f"{length:.2f}"]
    cmd += ["-i", "pipe:0" if data is not None else src,
            "-f", "f32le", "-ac", "1", "-ar", str(RATE), "pipe:1"]
    out = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout)
    return np.frombuffer(out.stdout, np.float32)


def clip_starts(duration):
    """Where clips start in a track of this many seconds."""
    if not duration or duration <= CLIP * len(SPOTS) + CLIP:
        return [0.0]
    return [duration * s - CLIP / 2 for s in SPOTS]


def pick_tracks(durations, n=TRACKS):
    """Indexes of up to n tracks spread over the record, skipping short ones
    while there are enough long ones."""
    idx = [i for i, d in enumerate(durations) if (d or 0) >= MIN_TRACK]
    if len(idx) < min(n, len(durations)):
        idx = list(range(len(durations)))
    if len(idx) <= n:
        return idx
    return sorted({idx[round(k * (len(idx) - 1) / (n - 1))] for k in range(n)})


def file_clips(path, duration):
    return [decode(path, start, CLIP) for start in clip_starts(duration)]


# ---------- Bandcamp ----------

def _attr_json(text, attr):
    m = re.search(attr + r'="([^"]+)"', text)
    if not m:
        return None
    try:
        return json.loads(html.unescape(m.group(1)))
    except ValueError:
        return None


def is_album_url(url):
    """A Bandcamp album page: the only kind of page this follows."""
    u = urllib.parse.urlsplit(url or "")
    return u.scheme == "https" and u.netloc.endswith(".bandcamp.com") and \
        u.path.startswith("/album/")


def clean_url(url):
    u = urllib.parse.urlsplit(url)
    return f"https://{u.netloc.lower()}{u.path.rstrip('/')}"


def parse_album(text, url):
    """An album page: title, artist, art, year, tracks with their streams,
    tags, and what its fans also bought."""
    tralbum = _attr_json(text, "data-tralbum") or {}
    current = tralbum.get("current") or {}
    tracks = []
    for t in tralbum.get("trackinfo") or []:
        stream = (t.get("file") or {}).get("mp3-128")
        tracks.append({"title": t.get("title") or "", "duration": t.get("duration") or 0,
                       "stream": stream})
    also = []
    for m in re.finditer(r'<li class="recommended-album[^"]*"(.*?)</li>', text, re.S):
        block = m.group(1)
        link = re.search(r'href="([^"?#]+)', block)
        title = re.search(r'class="release-title">([^<]+)', block)
        by = re.search(r'class="by-artist">\s*(?:by\s+)?([^<]+)', block)
        if link and is_album_url(link.group(1)):
            also.append({"url": clean_url(link.group(1)),
                         "title": html.unescape(title.group(1).strip()) if title else "",
                         "artist": html.unescape(by.group(1).strip()) if by else ""})
    released = current.get("release_date") or tralbum.get("album_release_date") or ""
    year = re.search(r"\b(19|20)\d\d\b", released)
    return {"url": clean_url(url), "title": current.get("title") or "",
            "artist": tralbum.get("artist") or "", "art": str(tralbum.get("art_id") or ""),
            "year": year.group(0) if year else "",
            "tracks": tracks,
            "tags": [html.unescape(t.strip()) for t in
                     re.findall(r'class="tag"[^>]*>([^<]+)<', text)],
            "also": also}


def parse_music(text, base):
    """An artist's albums from their /music page (or front page): [url]."""
    host = urllib.parse.urlsplit(base).netloc.lower()
    found = []
    for path in re.findall(r'href="(/album/[^"?#]+)', text):
        url = f"https://{host}{path.rstrip('/')}"
        if url not in found:
            found.append(url)
    # an artist with one release lands straight on its page
    if not found and _attr_json(text, "data-tralbum"):
        page = re.search(r'<meta property="og:url" content="([^"]+)"', text)
        if page and is_album_url(page.group(1)):
            found.append(clean_url(page.group(1)))
    return found


def parse_photo(text):
    """The band photo on an artist's Bandcamp page, or None."""
    m = re.search(r'class="artists-bio-pic[^"]*".*?<a class="popupImage" href="([^"]+)"', text, re.S)
    if not m:
        return None
    url = m.group(1)
    host = urllib.parse.urlsplit(url).netloc
    return url if url.startswith("https://") and host.endswith(".bcbits.com") else None


def slug(text):
    """How Bandcamp spells a title in a URL, near enough: for matching."""
    return re.sub(r"[^a-z0-9]+", "-", (text or "").casefold()).strip("-")


def match_album(urls, title):
    """Of an artist's album pages, the one for this title, or None."""
    want = slug(title)
    if not want:
        return None
    paths = {u: u.rsplit("/album/", 1)[-1] for u in urls}
    for u, p in paths.items():
        if p == want:
            return u
    for u, p in paths.items():          # "-remastered", "-2", a reissue
        if p.startswith(want + "-") or want.startswith(p + "-"):
            return u
    return None


class Bandcamp:
    """Bandcamp pages and stream clips, politely: one request at a time,
    interval seconds apart, under lp-discover's own name."""

    def __init__(self, user_agent, interval=2.0, opener=None, sleep=time.sleep):
        self.user_agent = user_agent
        self.interval = interval
        self.opener = opener or urllib.request.urlopen
        self.sleep = sleep
        self._last = 0.0
        self._lock = threading.Lock()

    def _get(self, url, headers=None, limit=None):
        with self._lock:
            wait = self._last + self.interval - time.monotonic()
            if wait > 0:
                self.sleep(wait)
            self._last = time.monotonic()
        req = urllib.request.Request(url, headers={"User-Agent": self.user_agent,
                                                   **(headers or {})})
        with self.opener(req, timeout=60) as r:
            return r.read(limit) if limit else r.read()

    def page(self, url):
        text = self._get(url).decode("utf-8", "replace")
        if "Client Challenge" in text[:3000]:
            raise RuntimeError("Bandcamp asked for a browser check")
        return text

    def album(self, url):
        return parse_album(self.page(url), url)

    def music_page(self, artist_url):
        u = urllib.parse.urlsplit(artist_url)
        base = f"https://{u.netloc.lower()}"
        return base, self.page(base + "/music")

    def music(self, artist_url):
        base, text = self.music_page(artist_url)
        return parse_music(text, base)

    def image(self, url, limit=8_000_000):
        return self._get(url, limit=limit)

    def clips(self, stream, duration):
        """The clips of one track, fetching only their bytes."""
        out = []
        per_second = KBPS * 1000 // 8
        for start in clip_starts(duration):
            first = int(start * per_second)
            last = first + (CLIP + 2) * per_second
            data = self._get(stream, {"Range": f"bytes={first}-{last}"},
                             limit=last - first + 1)
            out.append(decode(None, data=data, length=CLIP))
        return out


def youtube_clips(artist, title, run=subprocess.run):
    """Clips of an album found on YouTube by name ("<artist> <title> full
    album"), or None when nothing plausibly theirs turns up."""
    from lpdiscover.outside import norm
    query = f"ytsearch1:{artist} {title} full album"
    out = run(["yt-dlp", "--no-playlist", "--no-warnings", "-f", "bestaudio",
               "--print", "%(title)s", "--print", "%(channel)s", "--print", "%(duration)s",
               "--print", "%(url)s", query], capture_output=True, text=True, timeout=120)
    lines = out.stdout.strip().splitlines()
    if out.returncode or len(lines) < 4:
        return None
    name, channel, duration, url = lines[:4]
    if norm(artist) not in norm(name + channel):
        return None
    try:
        duration = float(duration)
    except ValueError:
        return None
    if duration < 120:
        return None
    # a whole album in one video, or one song: clips spread over all of it
    n = max(3, min(TRACKS * len(SPOTS), int(duration // 120)))
    starts = [duration * (k + 0.5) / n - CLIP / 2 for k in range(n)]
    return [[decode(url, s, CLIP)] for s in starts]


# ---------- the store ----------

def save(db, key, found, **fields):
    """Store an album's vibe (found from Analyzer.album, or None)."""
    row = {"key": key, "status": "ok" if found else fields.pop("status", "none"),
           "analysed_at": time.time(), **fields}
    if found:
        row.update(vec=found["vec"].astype(np.float32).tobytes(),
                   styles=found["styles"].astype(np.float16).tobytes(),
                   moods=found["moods"].astype(np.float16).tobytes(),
                   spread=found["spread"], tracks=found["tracks"])
    if "tags" in row and not isinstance(row["tags"], str):
        row["tags"] = json.dumps(row["tags"])
    cols = ", ".join(row)
    marks = ", ".join("?" * len(row))
    sets = ", ".join(f"{c}=excluded.{c}" for c in row if c != "key")
    with db.con:
        db.con.execute(f"INSERT INTO vibes ({cols}) VALUES ({marks}) "
                       f"ON CONFLICT(key) DO UPDATE SET {sets}", tuple(row.values()))


def load(db):
    """Every album heard: {key: row dict with vec, moods as arrays}."""
    out = {}
    for r in db.con.execute("SELECT * FROM vibes WHERE status='ok'"):
        d = dict(r)
        d["vec"] = np.frombuffer(r["vec"], np.float32)
        d["moods"] = np.frombuffer(r["moods"], np.float16).astype(np.float32)
        d["styles"] = np.frombuffer(r["styles"], np.float16).astype(np.float32)
        d["tags"] = json.loads(r["tags"] or "[]")
        out[r["key"]] = d
    return out


def lib_key(path):
    return "lib:" + path


def name_key(name):
    """A name to compare by that also ignores word order and "&" against
    "and": "Pijn & Conjurer" is "Conjurer and Pijn"."""
    words = re.findall(r"\w+", (name or "").casefold())
    return " ".join(sorted(w for w in words if w not in ("and", "the")))


# ---------- taste and the lens ----------

def album_taste(db, now=None):
    """{album id: how much you like it}, around 0: plays (lately more than
    long ago) and your rating, which counts most when there is one."""
    from lpdiscover import listens, outside
    from lpdiscover.db import RATING_KEY
    now = now or time.time()
    ids = [r[0] for r in db.con.execute("SELECT id FROM albums")]
    if not ids:
        return {}
    recent = dict.fromkeys(ids, 0.0)
    total = dict.fromkeys(ids, 0)
    heard = set()
    for album_id, at in db.con.execute(
            "SELECT t.album_id, l.listened_at FROM listens l JOIN tracks t "
            "ON t.recording_mbid = l.recording WHERE l.recording != ''"):
        recent[album_id] += 0.5 ** (max(now - at, 0) / listens.HALF_LIFE)
        total[album_id] += 1
        heard.add(album_id)
    # albums whose plays did not match a track: their artist's plays, shared out
    artists = outside.album_artists(db)
    lib = outside.library_artists(db)
    per_artist = listens.plays(db, lib, now) or {}
    for album_id in ids:
        mbid = artists.get(album_id, (None,))[0]
        if album_id not in heard and mbid in per_artist and mbid in lib:
            r, t = per_artist[mbid]
            n = lib[mbid][1] or 1
            recent[album_id], total[album_id] = r / n, t / n
    a = np.array([math.log1p(recent[i]) for i in ids])
    b = np.array([math.log1p(total[i]) for i in ids])
    z = lambda x: (x - x.mean()) / (x.std() or 1)   # noqa: E731
    played = 0.6 * z(a) + 0.4 * z(b)
    ratings = dict(db.con.execute(
        f"SELECT a.id, r.rating FROM albums a JOIN ratings r ON r.key = {RATING_KEY}"))
    out = {}
    for i, album_id in enumerate(ids):
        t = float(played[i])
        if album_id in ratings:
            t = 0.4 * t + (ratings[album_id] - 5) / 2.5
        out[album_id] = t
    return out


class Lens:
    """The library's own space, stretched by your taste."""

    def __init__(self, vecs, taste=None, dims=DIMS):
        vecs = np.asarray(vecs, np.float64)
        self.mean = vecs.mean(0)
        x = vecs - self.mean
        _, s, vt = np.linalg.svd(x, full_matrices=False)
        k = max(1, min(dims, len(s), len(vecs) - 1))
        self.basis = vt[:k].T
        spread = s[:k] / math.sqrt(max(len(vecs), 1))
        self.scale = 1 / np.maximum(spread, 1e-9) ** WHITEN
        self.weights = np.ones(k)
        if taste is not None and len(vecs) > 4:
            z = x @ self.basis
            t = np.asarray(taste, np.float64)
            t = t - t.mean()
            if t.std() > 0:
                corr = (z - z.mean(0)).T @ t / (len(t) * z.std(0).clip(1e-9) * t.std())
                self.weights = 1 + LENS_GAIN * corr ** 2

    def __call__(self, vecs):
        """Unit vectors in the lens' space: their dot product is closeness."""
        z = (np.atleast_2d(np.asarray(vecs, np.float64)) - self.mean) @ self.basis
        z = z * self.scale * self.weights
        return z / np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-9)


class Space:
    """Everything heard, seen through the lens: what the API ranks with."""

    def __init__(self, db, models_dir=None, not_into=()):
        """not_into: style names (as Discogs-EffNet spells them, any case,
        such as "hardcore" or "black metal") you are not into. How much of
        them an album has then neither makes it close nor far, and albums
        mostly made of them are held back."""
        from lpdiscover import outside
        self.rows = load(db)
        albums = {r["path"]: r for r in db.con.execute(
            "SELECT id, path, artist, title, releasegroup_mbid FROM albums")}
        self.lib, self.outside = [], []
        for key, r in self.rows.items():
            if key.startswith("lib:"):
                a = albums.get(key[4:])
                if a:
                    r["album_id"] = a["id"]
                    self.lib.append(key)
            else:
                self.outside.append(key)
        self.by_album = {self.rows[k]["album_id"]: k for k in self.lib}
        taste = album_taste(db)
        self.taste = {k: taste.get(self.rows[k]["album_id"], 0.0) for k in self.lib}
        self.ready = len(self.lib) >= 8
        if not self.ready:
            return
        self.lens = Lens([self.rows[k]["vec"] for k in self.lib],
                         [self.taste[k] for k in self.lib])
        keys = self.lib + self.outside
        names = [n.casefold() for n in style_names(models_dir)] if models_dir else []
        unwanted = {w.casefold().strip() for w in not_into or ()}
        self.not_into_idx = [i for i, n in enumerate(names) if n in unwanted]
        self.not_into = {}
        if self.not_into_idx:
            styles = np.array([self.rows[k]["styles"] for k in keys])[:, self.not_into_idx]
            self.not_into = dict(zip(keys, styles.max(1)))
            self.u = dict(zip(keys, self._without(keys, styles)))
        else:
            self.u = dict(zip(keys, self.lens([self.rows[k]["vec"] for k in keys])))
        order = sorted(self.lib, key=lambda k: -self.taste[k])
        self.loved = order[:max(3, int(len(order) * LOVED))]
        self._loved_u = np.array([self.u[k] for k in self.loved])
        moods = np.array([self.rows[k]["moods"] for k in self.lib])
        self.mood_mean, self.mood_std = moods.mean(0), moods.std(0).clip(1e-6)
        self.mood_names = mood_names(models_dir) if models_dir else []
        # what is owned, to keep out
        self.owned_rgs = {a["releasegroup_mbid"] for a in albums.values() if a["releasegroup_mbid"]}
        self.owned_titles = {(outside.norm(a["artist"]), outside.norm(a["title"]))
                             for a in albums.values()}
        self.owned_artists = {outside.norm(a["artist"]) for a in albums.values()}
        self.owned_artists |= {outside.norm(n) for n, _ in outside.library_artists(db).values()}
        self.owned_titles |= {(name_key(a["artist"]), outside.norm(a["title"]))
                              for a in albums.values()}
        self.owned_names = {name_key(a["artist"]) for a in albums.values()}
        self.owned_names |= {name_key(n) for n, _ in outside.library_artists(db).values()}
        # outside albums that are a library album under another name (a split
        # credited the other way round, a retitled reissue): same sound
        lib_v = np.array([self.rows[k]["vec"] for k in self.lib], np.float64)
        lib_v /= np.maximum(np.linalg.norm(lib_v, axis=1, keepdims=True), 1e-9)
        self.same_record = set()
        for k in self.outside:
            v = np.asarray(self.rows[k]["vec"], np.float64)
            if float((lib_v @ v).max()) / max(np.linalg.norm(v), 1e-9) > SAME_RECORD:
                self.same_record.add(k)

    def _without(self, keys, styles):
        """Every album in the lens' space with the directions that carry the
        unwanted styles taken out: unit vectors, as Lens gives them."""
        z = (np.array([self.rows[k]["vec"] for k in keys], np.float64) - self.lens.mean) \
            @ self.lens.basis * self.lens.scale * self.lens.weights
        zc = z - z.mean(0)
        dirs = []
        for col in styles.T.astype(np.float64):
            if col.std() > 1e-3:
                w, *_ = np.linalg.lstsq(zc, col - col.mean(), rcond=None)
                dirs.append(w)
        if dirs:
            q, _ = np.linalg.qr(np.array(dirs).T)
            z = z - (z @ q) @ q.T
        return z / np.maximum(np.linalg.norm(z, axis=1, keepdims=True), 1e-9)

    def near_loved(self, key):
        """How close an album is to the ones you love most (the best few)."""
        sims = self._loved_u @ self.u[key]
        return float(np.sort(sims)[-5:].mean())

    def owned(self, r):
        from lpdiscover.outside import norm
        return (r["rg_mbid"] and r["rg_mbid"] in self.owned_rgs) or \
            (norm(r["artist"]), norm(r["title"])) in self.owned_titles or \
            (name_key(r["artist"]), norm(r["title"])) in self.owned_titles or \
            r["key"] in getattr(self, "same_record", ())

    def artist_owned(self, name):
        from lpdiscover.outside import norm
        return norm(name) in self.owned_artists or name_key(name) in self.owned_names

    def words(self, key, against=None, n=3):
        """The mood words that stand out in an album against your library
        (and, given against, that it shares with that album)."""
        if not self.mood_names:
            return []
        z = (self.rows[key]["moods"] - self.mood_mean) / self.mood_std
        if against is not None:
            z = np.minimum(z, (self.rows[against]["moods"] - self.mood_mean) / self.mood_std)
        top = [i for i in np.argsort(-z) if z[i] > 0.3
               and self.mood_names[i] in SOUND_WORDS][:n]
        return [SOUND_WORDS[self.mood_names[i]] for i in top]

    def closest_mine(self, key, among=None):
        among = among or self.lib
        u = self.u[key]
        return max(among, key=lambda k: float(self.u[k] @ u))

    def match(self, target_u, exclude_artists=(), owned_artists_ok=True):
        """(score, key) for every outside album, best first; one album per
        artist."""
        from lpdiscover.outside import norm
        exclude = {name_key(a) for a in exclude_artists} | set(exclude_artists)
        best = {}
        for key in self.outside:
            r = self.rows[key]
            a = norm(r["artist"])
            if a in exclude or name_key(r["artist"]) in exclude or self.owned(r):
                continue
            mine = self.artist_owned(r["artist"])
            if not owned_artists_ok and mine:
                continue
            sim = float(self.u[key] @ target_u)
            score = (1 - NEAR_LOVED) * sim + NEAR_LOVED * self.near_loved(key)
            score -= NOT_INTO_PENALTY * max(float(self.not_into.get(key, 0)) - NOT_INTO_FREE, 0)
            if mine:
                score -= 0.03                 # a band you have: new to you, not news
            if a not in best or score > best[a][0]:
                best[a] = (score, key)
        return sorted(best.values(), reverse=True)

    def artist_target(self, keys):
        """Where an artist sits: their albums, the ones you like more
        weighing more."""
        w = np.array([1 + max(self.taste[k], 0) for k in keys])
        v = (np.array([self.u[k] for k in keys]) * w[:, None]).sum(0)
        return v / max(np.linalg.norm(v), 1e-9)


# ---------- the worker ----------

def bandcamp_artist_urls(data):
    """An artist's Bandcamp addresses from their MusicBrainz relations."""
    out = []
    for r in (data or {}).get("relations") or ():
        url = ((r.get("url") or {}).get("resource")) or ""
        host = urllib.parse.urlsplit(url).netloc.lower()
        if host.endswith(".bandcamp.com") and host != "bandcamp.com":
            out.append(f"https://{host}")
    return list(dict.fromkeys(out))


class VibeScout:
    """Hears the library, finds it on Bandcamp, and hears what its fans
    also bought, on its own thread."""

    def __init__(self, db, models_dir, bandcamp, daily=DAILY, youtube=True,
                 analyzer=None, threads=4, images_dir=None, not_into=()):
        self.db = db
        self.not_into = not_into
        self.images_dir = images_dir   # where artist photos go (info.Enricher's)
        self.models_dir = models_dir
        self.bandcamp = bandcamp
        self.daily = daily
        self.youtube = youtube
        self.analyzer = analyzer
        self.threads = threads
        self.stage = None
        self.done = self.total = 0
        self.last_error = None
        self.failing = None
        self._wanted = []              # library keys a page asked about
        self._stop = threading.Event()
        self._wake = threading.Event()
        self._thread = None

    # -- bookkeeping --
    def status(self):
        n = dict(self.db.con.execute(
            "SELECT substr(key, 1, 3), COUNT(*) FROM vibes WHERE status='ok' GROUP BY 1"))
        return {"stage": self.stage, "done": self.done, "total": self.total,
                "last_error": self.last_error, "library": n.get("lib", 0),
                "outside": sum(v for k, v in n.items() if k != "lib"),
                "today": self._spent(), "daily": self.daily, "failing": self.failing}

    def _spent(self):
        day = time.strftime("%Y-%m-%d")
        return int(self.db.get_meta("vibe_count", 0)) if self.db.get_meta("vibe_day") == day else 0

    def _spend(self):
        day = time.strftime("%Y-%m-%d")
        n = self._spent() + 1
        self.db.set_meta("vibe_day", day)
        self.db.set_meta("vibe_count", n)

    def want(self, keys):
        """Look for these library albums on Bandcamp and hear their
        neighbours first (a page is waiting)."""
        new = [k for k in keys if k not in self._wanted]
        if new:
            self._wanted = new + self._wanted[:50]
            self._wake.set()

    # -- the steps --
    def _library(self):
        from lpdiscover import outside
        done = {r[0] for r in self.db.con.execute(
            "SELECT key FROM vibes WHERE key LIKE 'lib:%' AND (status='ok' OR analysed_at > ?)",
            (time.time() - RETRY_AFTER,))}
        rows = self.db.con.execute(
            "SELECT id, path, artist, title, releasegroup_mbid, "
            "COALESCE(NULLIF(original_date, ''), date) AS d FROM albums").fetchall()
        todo = [r for r in rows if lib_key(r["path"]) not in done]
        artists = outside.album_artists(self.db)
        self.stage, self.done, self.total = "library", 0, len(todo)
        for r in todo:
            if self._stop.is_set():
                return
            try:
                tracks = self.db.con.execute(
                    "SELECT path, duration FROM tracks WHERE album_id=? "
                    "ORDER BY disc_no, track_no, path", (r["id"],)).fetchall()
                picked = [tracks[i] for i in pick_tracks([t["duration"] for t in tracks])]
                found = self.analyzer.album([file_clips(t["path"], t["duration"]) for t in picked])
                save(self.db, lib_key(r["path"]), found, source="file", artist=r["artist"],
                     title=r["title"], artist_mbid=artists.get(r["id"], (None,))[0] or "",
                     rg_mbid=r["releasegroup_mbid"], year=(r["d"] or "")[:4])
            except Exception as e:
                self.last_error = f"library {r['path']}: {e!r}"
                save(self.db, lib_key(r["path"]), None, status="error", error=repr(e)[:300],
                     artist=r["artist"], title=r["title"])
            self.done += 1

    def _bandcamp_for_library(self, keys):
        """Find library albums on Bandcamp, through their artist's
        MusicBrainz relations, and keep what their fans also bought."""
        from lpdiscover import mb, outside
        artists = outside.album_artists(self.db)
        by_path = {r["path"]: r for r in self.db.con.execute(
            "SELECT id, path, title FROM albums")}
        music = {}
        self.stage, self.done, self.total = "bandcamp", 0, len(keys)
        for key in keys:
            if self._stop.is_set():
                return
            self.done += 1
            a = by_path.get(key[4:])
            mbid = a and artists.get(a["id"], (None,))[0]
            cached = mbid and mb.cached(self.db, "artist", mbid)
            url = ""
            try:
                for base in bandcamp_artist_urls(cached[1] if cached else None):
                    if base not in music:
                        music[base] = self.bandcamp.music(base)
                    url = match_album(music[base], a["title"]) or ""
                    if url:
                        break
                if url:
                    page = self.bandcamp.album(url)
                    self._links(key, page, 0)
                    with self.db.con:
                        self.db.con.execute(
                            "UPDATE vibes SET url=?, art=?, tags=? WHERE key=?",
                            (url, page["art"], json.dumps(page["tags"]), key))
            except Exception as e:
                self.last_error = f"bandcamp {key}: {e!r}"
            with self.db.con:
                self.db.con.execute(
                    "INSERT INTO vibe_bandcamp (key, url, checked_at) VALUES (?, ?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET url=excluded.url, "
                    "checked_at=excluded.checked_at", (key, url, time.time()))

    def _links(self, src, page, depth):
        if depth >= MAX_DEPTH:
            return
        with self.db.con:
            self.db.con.executemany(
                "INSERT OR IGNORE INTO vibe_links (src, dst, artist, title) VALUES (?, ?, ?, ?)",
                [(src, x["url"], x["artist"], x["title"]) for x in page["also"]])

    def _hear_bandcamp(self, url, depth, artist_mbid=""):
        page = self.bandcamp.album(url)
        key = "bc:" + page["url"]
        picked = [page["tracks"][i] for i in
                  pick_tracks([t["duration"] for t in page["tracks"]])]
        clips = [self.bandcamp.clips(t["stream"], t["duration"]) for t in picked if t["stream"]]
        found = self.analyzer.album(clips) if clips else None
        save(self.db, key, found, source="bandcamp", artist=page["artist"], title=page["title"],
             url=page["url"], art=page["art"], tags=page["tags"], year=page["year"],
             depth=depth, artist_mbid=artist_mbid or self._mbid_for(page["url"]))
        self._links(key, page, depth + 1)
        return found is not None

    def _mbid_for(self, url):
        """The MusicBrainz artist whose Bandcamp this page is on, if known."""
        host = urllib.parse.urlsplit(url).netloc.lower()
        row = self.db.con.execute(
            "SELECT mbid FROM mb_cache WHERE kind='artist' AND status=200 AND json LIKE ?",
            (f'%"https://{host}%',)).fetchone()
        return row[0] if row else ""

    def _photos(self, limit=60):
        """Band photos from Bandcamp for artists Wikipedia has none of: the
        library's first, then the ones discover recommends."""
        from lpdiscover import mb, outside
        if not self.images_dir:
            return
        tried = {r[0] for r in self.db.con.execute(
            "SELECT mbid FROM mb_cache WHERE kind='bc-photo' AND fetched_at > ?",
            (time.time() - BANDCAMP_AGAIN,))}
        bare = [r[0] for r in self.db.con.execute(
            "SELECT mbid FROM info WHERE kind='artist' AND status=200 AND image=''")]
        lib = outside.library_artists(self.db)
        bare.sort(key=lambda m: m not in lib)
        todo = []
        for mbid in bare:
            if mbid in tried:
                continue
            cached = mb.cached(self.db, "artist", mbid)
            bases = bandcamp_artist_urls(cached[1] if cached else None)
            if bases:
                todo.append((mbid, bases[0]))
        todo = todo[:limit]
        self.stage, self.done, self.total = "photos", 0, len(todo)
        for mbid, base in todo:
            if self._stop.is_set():
                return
            found = None
            try:
                base, text = self.bandcamp.music_page(base)
                photo = parse_photo(text)
                if photo:
                    found = self._save_photo(mbid, photo, base)
            except Exception as e:
                self.last_error = f"photo {mbid}: {e!r}"
            mb.store(self.db, "bc-photo", mbid, 200 if found else 404,
                     {"photo": found, "page": base} if found else None)
            self.done += 1

    def _save_photo(self, mbid, url, page):
        """Keep a Bandcamp band photo as the artist's picture; its file name."""
        body = self.bandcamp.image(url)
        if not body or body[:3] != b"\xff\xd8\xff":
            return None
        folder = os.path.join(self.images_dir, "artist")
        os.makedirs(folder, exist_ok=True)
        name = f"{mbid}.bandcamp.jpg"
        tmp = os.path.join(folder, f".{name}.part")
        with open(tmp, "wb") as f:
            f.write(body)
        os.replace(tmp, os.path.join(folder, name))
        row = self.db.con.execute("SELECT data FROM info WHERE kind='artist' AND mbid=?",
                                  (mbid,)).fetchone()
        data = json.loads(row[0]) if row and row[0] else {}
        data["image_source"] = page
        with self.db.con:
            self.db.con.execute("UPDATE info SET image=?, data=? WHERE kind='artist' AND mbid=?",
                                (name, json.dumps(data), mbid))
        return name

    def _queue(self, space):
        """Albums to hear next, best first: (kind, what, depth, mbid)."""
        from lpdiscover import outside
        heard = {r[0] for r in self.db.con.execute(
            "SELECT key FROM vibes WHERE status='ok' OR analysed_at > ?",
            (time.time() - RETRY_AFTER,))}
        weight = {}
        if space and space.ready:
            for k in space.lib:
                weight[k] = 1 / (1 + math.exp(-space.taste[k]))
            for k in space.outside:
                weight[k] = max(space.near_loved(k), 0) ** 2
        depth = dict(self.db.con.execute("SELECT key, depth FROM vibes"))
        owned = space.owned_artists if space and space.ready else set()
        links = {}
        for src, dst, artist in self.db.con.execute("SELECT src, dst, artist FROM vibe_links"):
            if "bc:" + dst in heard or outside.norm(artist) in owned:
                continue
            d = depth.get(src, 0) + (0 if src.startswith("lib:") else 1)
            w = weight.get(src, 0.3) * 0.8 ** d + (1.0 if src in self._wanted else 0)
            if dst not in links or w > links[dst][0]:
                links[dst] = (w, d)
        queue = [(w, "bc", dst, d, "") for dst, (w, d) in links.items()]
        # the outside artists the rest of discover found: their start album
        from lpdiscover import mb
        cands = outside.candidates(self.db)[:300]
        browses = outside.load_kind(self.db, "rg-browse", [c["mbid"] for c in cands])
        tops = outside.load_kind(self.db, "lb-top-rg", [c["mbid"] for c in cands])
        top_score = max((c["score"] for c in cands), default=1) or 1
        for c in cands:
            start = outside.start_here(outside.albums_of(browses.get(c["mbid"], {}),
                                                         tops.get(c["mbid"])))
            if not start or f"yt:{c['mbid']}/{start['id']}" in heard:
                continue
            cached = mb.cached(self.db, "artist", c["mbid"])
            bases = bandcamp_artist_urls(cached[1] if cached else None)
            what = {"mbid": c["mbid"], "name": c["name"], "start": start, "bases": bases}
            queue.append((0.5 * c["score"] / top_score, "mb", what, 0, c["mbid"]))
        queue.sort(key=lambda q: -q[0])
        return queue

    def _hear_candidate(self, item):
        _, kind, what, depth, mbid = item
        if kind == "bc":
            return self._hear_bandcamp(what, depth)
        heard = {r[0] for r in self.db.con.execute("SELECT key FROM vibes")}
        for base in what["bases"]:
            url = match_album(self.bandcamp.music(base), what["start"]["title"])
            if url:
                if "bc:" + url in heard:
                    return True
                return self._hear_bandcamp(url, 0, mbid)
        key = f"yt:{mbid}/{what['start']['id']}"
        found = None
        if self.youtube:
            clips = youtube_clips(what["name"], what["start"]["title"])
            found = self.analyzer.album(clips) if clips else None
        save(self.db, key, found, source="youtube", artist=what["name"],
             title=what["start"]["title"], artist_mbid=mbid, rg_mbid=what["start"]["id"],
             year=what["start"]["year"])
        return found is not None

    def run_once(self):
        if self.analyzer is None:
            self.stage = "models"
            ensure_models(self.models_dir)
            self.analyzer = Analyzer(self.models_dir, self.threads)
        self._library()
        space = Space(self.db, self.models_dir, self.not_into)
        # library albums on Bandcamp: asked for first, then the ones you love
        checked = {r[0] for r in self.db.con.execute(
            "SELECT key FROM vibe_bandcamp WHERE checked_at > ?", (time.time() - BANDCAMP_AGAIN,))}
        order = sorted(space.lib, key=lambda k: -space.taste[k]) if space.ready else []
        todo = [k for k in self._wanted if k not in checked]
        todo += [k for k in order if k not in checked and k not in todo]
        self._bandcamp_for_library(todo[:40])
        self._photos()
        # then outside albums, within the day's budget
        queue = self._queue(space)
        budget = max(self.daily - self._spent(), 0)
        self.stage, self.done, self.total = "outside", 0, min(budget, len(queue), 25)
        failed = 0
        for item in queue[:self.total]:
            if self._stop.is_set():
                break
            try:
                self._hear_candidate(item)
            except Exception as e:
                self.last_error = f"outside {item[2] if item[1] == 'bc' else item[4]}: {e!r}"
                failed += 1
                if item[1] == "bc":
                    save(self.db, "bc:" + item[2], None, status="error", error=repr(e)[:300],
                         depth=item[3])
            self._spend()
            self.done += 1
        # every album of the round failing means the sources are out of reach
        self.failing = (f"every outside album failed: {self.last_error}"
                        if self.total >= 3 and failed == self.total else None)
        self.stage = None
        # more to do: go again soon, else rest until something changes
        return bool(queue) and budget > self.total

    def start(self):
        if self._thread and self._thread.is_alive():
            self._wake.set()
            return

        def loop():
            while not self._stop.is_set():
                more = False
                try:
                    more = self.run_once()
                except Exception as e:
                    self.last_error = self.failing = repr(e)
                    self.stage = None
                self._wake.wait(5 if more else 3600)
                self._wake.clear()
        self._thread = threading.Thread(target=loop, name="vibe", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._wake.set()
