"""The library as a graph of people, for discovery.

Every album artist and every credited person is a node, keyed as the API keys
people (a MusicBrainz id, or 'n:' and a name). An edge joins an album's artist
to each person credited on it, so a producer links the bands they produced, a
singer links their bands, and a chain of edges links two artists who never
worked together.

Credits that say little about the music (mastering, artwork, copyright) are
left out of the graph: half the library shares a mastering engineer.
"""
import random
from collections import defaultdict, deque


WEAK_ROLES = {"mastering", "phonographic copyright", "copyright", "misc", "photography",
              "design", "illustration", "art direction", "graphic design", "artwork",
              "design/illustration", "booklet editor", "editor", "legal representation",
              "publisher", "label", "transfer", "audio"}


def artist_key(row):
    """The person key of an album's artist: its first MusicBrainz id, else
    its name."""
    mbids = (row["artist_mbids"] or "").split()
    return mbids[0] if mbids else "n:" + row["artist"]


def role_text(role, detail):
    """What someone did, as a few words: the instrument for musicians."""
    if role not in ("instrument", "vocal"):
        return role
    noun = "vocals" if role == "vocal" else "instrument"
    what = (detail or noun).split(",")[0].strip()
    if role == "vocal" and "vocal" not in what:
        what = f"{what} vocals"                 # "guest" -> "guest vocals"
    elif what in ("guest", "additional", "solo"):
        what = f"{what} {noun}"
    return what


# The roles that say most about someone, first: producing and playing before
# writing, mixing before engineering.
ROLE_RANK = {"producer": 0, "co-producer": 0, "composer": 2, "writer": 2, "lyricist": 2,
             "arranger": 3, "mix": 4, "recording": 5, "engineer": 5, "programming": 5}


def by_weight(roles):
    return sorted(roles, key=lambda r: (ROLE_RANK.get(r, 1), r))


class Graph:
    def __init__(self, db, keys=None):
        """keys: {album id: artist key} where the tags alone would get it
        wrong (an album tagged without an artist id); else artist_key."""
        keys = keys or {}
        self.albums = {}                       # id -> row
        self.artist_of = {}                    # album id -> artist key
        self.names = {}                        # key -> display name
        self.artists = defaultdict(set)        # artist key -> album ids
        self.edges = defaultdict(dict)         # key -> {key: set(album ids)}
        self.roles = defaultdict(lambda: defaultdict(set))  # (key, album) -> roles
        for r in db.con.execute("SELECT * FROM albums"):
            k = keys.get(r["id"]) or artist_key(r)
            self.albums[r["id"]] = r
            self.artist_of[r["id"]] = k
            self.artists[k].add(r["id"])
            self.names.setdefault(k, r["artist"])
        for r in db.con.execute("SELECT DISTINCT album_id, person_key, person, role, detail "
                                "FROM credit_people"):
            if r["role"] in WEAK_ROLES or r["album_id"] not in self.artist_of:
                continue
            a, p = self.artist_of[r["album_id"]], r["person_key"]
            self.names.setdefault(p, r["person"])
            self.roles[p][r["album_id"]].add(role_text(r["role"], r["detail"]))
            if a == p:
                continue
            self.edges[a].setdefault(p, set()).add(r["album_id"])
            self.edges[p].setdefault(a, set()).add(r["album_id"])

    def is_artist(self, key):
        return key in self.artists

    def threads(self, min_artists=3):
        """People who link several artists, most artists first: (key,
        {artist key: album ids})."""
        out = []
        for key, near in self.edges.items():
            linked = {k: ids for k, ids in near.items() if self.is_artist(k)
                      and any(self.artist_of[i] == k for i in ids)}
            if len(linked) >= min_artists:
                out.append((key, linked))
        out.sort(key=lambda kv: (-len(kv[1]), -sum(map(len, kv[1].values())),
                                 self.names.get(kv[0], "").lower()))
        return out

    def neighbours(self, key):
        """Artists one person away (or directly credited), most shared
        people first: {artist key: {person key: album ids}}."""
        out = defaultdict(dict)
        for p, ids in self.edges.get(key, {}).items():
            if self.is_artist(p):
                out[p][p] = ids
            for a, ids2 in self.edges.get(p, {}).items():
                if a != key and self.is_artist(a):
                    out[a][p] = ids | ids2
        return dict(sorted(out.items(), key=lambda kv: (-len(kv[1]), self.names[kv[0]].lower())))

    def path(self, start, goal, avoid=()):
        """The shortest chain of keys from start to goal, or None."""
        if start not in self.edges or goal not in self.edges:
            return None
        seen = {start: None}
        queue = deque([start])
        while queue:
            node = queue.popleft()
            if node == goal:
                chain = [node]
                while seen[chain[-1]] is not None:
                    chain.append(seen[chain[-1]])
                return chain[::-1]
            for nxt in sorted(self.edges[node]):
                if nxt not in seen and nxt not in avoid:
                    seen[nxt] = node
                    queue.append(nxt)
        return None

    def hop_albums(self, a, b):
        """The albums that join two neighbouring keys."""
        return self.edges[a][b]

    def random_paths(self, count, rng=None, min_steps=2):
        """Chains between random pairs of artists with at least min_steps
        others in between: the long way round is the fun one."""
        rng = rng or random.Random()
        linked = [k for k in self.artists if k in self.edges]
        out, used = [], set()
        for _ in range(count * 40):
            if len(out) >= count or len(linked) < 2:
                break
            a, b = rng.sample(linked, 2)
            if a in used or b in used:
                continue
            chain = self.path(a, b)
            if not chain or len(chain) - 2 < min_steps or len(chain) > 9:
                continue
            out.append(chain)
            used.update((a, b))
        return out
