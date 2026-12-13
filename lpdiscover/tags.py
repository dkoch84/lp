"""Read a track's tags into one shape, whatever the container.

Picard writes the same information three ways: Vorbis comments (FLAC, Ogg,
Opus) with plain names, ID3 frames (MP3) with TXXX descriptions and a UFID for
the recording, and iTunes freeform atoms (MP4). ``read`` maps all three onto
Picard's Vorbis names, lists of strings, plus the credits as
``[role, name, detail]`` triples.
"""
from mutagen import File as MutagenFile
from mutagen.id3 import ID3
from mutagen.mp4 import MP4Tags

# Vorbis-style names this app uses, and where ID3 and MP4 keep them.
_ID3 = {
    "TIT2": "title", "TPE1": "artist", "TPE2": "albumartist", "TALB": "album",
    "TRCK": "tracknumber", "TPOS": "discnumber", "TDRC": "date",
    "TDOR": "originaldate", "TPUB": "label", "TCON": "genre", "TMED": "media",
    "TSO2": "albumartistsort", "TSOP": "artistsort",
}
_ID3_TXXX = {
    "MusicBrainz Album Id": "musicbrainz_albumid",
    "MusicBrainz Release Group Id": "musicbrainz_releasegroupid",
    "MusicBrainz Artist Id": "musicbrainz_artistid",
    "MusicBrainz Album Artist Id": "musicbrainz_albumartistid",
    "MusicBrainz Album Type": "releasetype",
    "MusicBrainz Album Release Country": "releasecountry",
    "CATALOGNUMBER": "catalognumber",
}
_MP4 = {
    "\xa9nam": "title", "\xa9ART": "artist", "aART": "albumartist",
    "\xa9alb": "album", "\xa9day": "date", "\xa9gen": "genre",
    "\xa9wrt": "composer", "soaa": "albumartistsort",
}
_MP4_FREEFORM = "----:com.apple.iTunes:"

# Credit tags: Vorbis name -> role. "performer" values read "Name (instrument)".
CREDIT_TAGS = {
    "performer": "instrument", "composer": "composer", "lyricist": "lyricist",
    "writer": "writer", "arranger": "arranger", "conductor": "conductor",
    "producer": "producer", "engineer": "engineer", "mixer": "mix",
    "remixer": "remixer", "djmixer": "dj-mix",
}
# ID3 TIPL roles (Picard's involved people) -> role.
_TIPL_ROLES = {"producer": "producer", "engineer": "engineer", "mix": "mix",
               "dj-mix": "dj-mix", "arranger": "arranger"}
_ID3_CREDIT_FRAMES = {"TCOM": "composer", "TEXT": "lyricist", "TPE3": "conductor",
                      "TPE4": "remixer"}


def _text(v):
    if isinstance(v, bytes):
        return v.decode("utf-8", "replace")
    return str(v)


def _split_performer(value):
    """'Jane Doe (guitar, vocals)' -> ('Jane Doe', 'guitar, vocals')."""
    value = value.strip()
    if value.endswith(")") and " (" in value:
        name, _, detail = value[:-1].rpartition(" (")
        return name.strip(), detail.strip()
    return value, ""


def _from_vorbis(tags):
    out = {}
    for k, v in tags.items():
        out.setdefault(k.lower(), []).extend(_text(x) for x in (v if isinstance(v, list) else [v]))
    return out


def _from_id3(tags):
    out, credits = {}, []
    for frame in tags.values():
        fid = frame.FrameID
        if fid in _ID3:
            out.setdefault(_ID3[fid], []).extend(_text(x) for x in frame.text)
        elif fid == "TXXX":
            key = _ID3_TXXX.get(frame.desc, frame.desc.lower())
            out.setdefault(key, []).extend(_text(x) for x in frame.text)
        elif fid == "UFID" and frame.owner == "http://musicbrainz.org":
            out["musicbrainz_trackid"] = [_text(frame.data)]
        elif fid == "TIPL":
            # Picard keeps instruments in TMCL, but other taggers put
            # musicians in TIPL with the instrument as the role.
            for role, name in frame.people:
                r = role.lower()
                if r in _TIPL_ROLES:
                    credits.append([_TIPL_ROLES[r], name, ""])
                else:
                    credits.append(["instrument", name, r])
        elif fid == "TMCL":
            for instrument, name in frame.people:
                credits.append(["instrument", name, instrument])
        elif fid in _ID3_CREDIT_FRAMES:
            for name in frame.text:
                credits.append([_ID3_CREDIT_FRAMES[fid], _text(name), ""])
    # Some ID3 tags keep the release track and track ids in TXXX as well.
    if "musicbrainz track id" in out and "musicbrainz_trackid" not in out:
        out["musicbrainz_trackid"] = out["musicbrainz track id"]
    return out, credits


def _from_mp4(tags):
    out = {}
    for k, v in tags.items():
        if k in _MP4:
            out.setdefault(_MP4[k], []).extend(_text(x) for x in v)
        elif k == "trkn" and v:
            out["tracknumber"] = [str(v[0][0])]
        elif k == "disk" and v:
            out["discnumber"] = [str(v[0][0])]
        elif k.startswith(_MP4_FREEFORM):
            name = k[len(_MP4_FREEFORM):].lower().replace(" ", "_")
            out.setdefault(name, []).extend(_text(x) for x in v)
    return out


def _number(values):
    """'3/12' -> 3; nothing or junk -> 0."""
    for v in values or ():
        head = v.split("/")[0].strip()
        if head.isdigit():
            return int(head)
    return 0


def split_names(value):
    """'A One/B Two; C' -> ['A One', 'B Two', 'C']. Taggers join several
    people into one value. ';' always separates; '/' only when every part has
    a space (looks like a full name), so a band like 'AC/DC' stays whole."""
    out = []
    for part in value.split(";"):
        pieces = [x.strip() for x in part.split("/")]
        if len(pieces) > 1 and all(" " in x for x in pieces):
            out.extend(pieces)
        else:
            out.append(part.strip())
    return [x for x in out if x]


def read(path):
    """Tags of one file: (fields, credits, duration). Never raises; an
    unreadable file gives empty fields."""
    try:
        mf = MutagenFile(path)
    except Exception:
        return {}, [], 0.0
    if mf is None:
        return {}, [], 0.0
    duration = float(getattr(mf.info, "length", 0) or 0)
    tags = mf.tags
    if tags is None:
        return {}, [], duration
    credits = []
    # ID3 covers MP3 and also WAV and AIFF, whose tag classes subclass it.
    is_id3 = isinstance(tags, ID3)
    if is_id3:
        fields, credits = _from_id3(tags)
    elif isinstance(tags, MP4Tags):
        fields = _from_mp4(tags)
    else:
        fields = _from_vorbis(tags)
    for tag, role in CREDIT_TAGS.items():
        if is_id3 and tag in ("composer", "lyricist", "conductor", "remixer"):
            continue                    # already read from their own frames
        for value in fields.get(tag, ()):
            if role == "instrument":
                name, detail = _split_performer(value)
                credits.append([role, name, detail])
            else:
                credits.extend([role, name, ""] for name in split_names(value))
    credits = [[r, n, d] for r, n0, d in credits
               for n in (split_names(n0) if r != "instrument" else [n0.strip()]) if n]
    return fields, credits, duration


def first(fields, key, default=""):
    v = fields.get(key)
    return v[0].strip() if v else default


def number(fields, key):
    return _number(fields.get(key))
