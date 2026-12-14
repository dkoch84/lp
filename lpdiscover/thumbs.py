"""Covers and photos at the size they are shown, made once and kept.

A folder's cover can be a 15 MB scan and a Wikipedia photo several
megabytes; a tile shows them a few hundred pixels wide. Each image is
scaled down to one of SIZES the first time it is asked for (JPEG decodes at
a fraction of its size, so a big scan takes a few tens of milliseconds) and
written under the thumbs folder, named by the source's path, modification
time and the size: a changed file gets a new thumbnail, and nothing has to
be invalidated. warm() makes the small ones for a whole library ahead of
time.

Without Pillow (requirements-discover.txt) the originals are served.
"""
import hashlib
import os

SIZES = (512, 1200)        # tiles; the big cover and banners
SMALL = SIZES[0]
QUALITY = 82


def available():
    try:
        import PIL  # noqa: F401
    except ImportError:
        return False
    return True


def size_for(w):
    """The thumbnail size for an asked width: the smallest that covers it."""
    try:
        w = int(w)
    except (TypeError, ValueError):
        return SMALL
    return next((s for s in SIZES if s >= w), SIZES[-1])


def path_for(src, size, folder):
    st = os.stat(src)
    name = hashlib.sha1(f"{src}|{st.st_mtime_ns}|{st.st_size}|{size}".encode()).hexdigest()
    return os.path.join(folder, name[:2], name + ".jpg")


def make(src, size, folder):
    """The thumbnail of src at size (its longer side), made if missing; src
    itself when it is already that small, or cannot be read."""
    from PIL import Image, ImageOps
    out = path_for(src, size, folder)
    if os.path.isfile(out):
        return out
    try:
        with Image.open(src) as im:
            if max(im.size) <= size and os.path.getsize(src) < 400_000:
                return src
            im.draft("RGB", (size, size))           # JPEG: decode at a fraction
            im = ImageOps.exif_transpose(im)
            im = im.convert("RGB")
            im.thumbnail((size, size), Image.LANCZOS)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = f"{out}.{os.getpid()}.part"
            im.save(tmp, "JPEG", quality=QUALITY, optimize=True, progressive=True)
            os.replace(tmp, out)
    except (OSError, ValueError, SyntaxError):
        return src
    return out


def serve(src, w, folder):
    """What to send for src asked at width w: a thumbnail when Pillow is
    there, else the original."""
    if not available():
        return src
    return make(src, size_for(w), folder)


def warm(paths, folder, stop=None):
    """Make the small thumbnails of these images; how many were made."""
    if not available():
        return 0
    made = 0
    for src in paths:
        if stop is not None and stop.is_set():
            break
        try:
            if os.path.isfile(src) and not os.path.isfile(path_for(src, SMALL, folder)):
                made += make(src, SMALL, folder) != src
        except OSError:
            continue
    return made
