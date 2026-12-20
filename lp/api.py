import functools
import mimetypes
import os
import threading
from urllib.parse import quote

from fastapi import FastAPI, HTTPException, Request
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel

from lpcore.vinyl.settings import VinylSettings
from lpcore.vinyl.catalog import (
    DECOR_EMOJI, LABEL_TEXT_MODES, SCREEN_ARMS, SCREEN_BACKGROUNDS, SCREEN_FONTS, SCREEN_LAYOUTS)
from lp import arms, scene
from lp.queue import AlbumQueue
from lp.looks import Looks

# StaticFiles derives content-type from `mimetypes`, which doesn't know
# `.webmanifest` and would serve it as application/octet-stream (browsers
# may reject the PWA manifest). Register the conventional type.
mimetypes.add_type('application/manifest+json', '.webmanifest')


class _RevalidatedStaticFiles(StaticFiles):
    """StaticFiles that makes the browser revalidate on every use.

    Without Cache-Control the browser caches heuristically off Last-Modified
    (about 10% of the file's age), and a release extracted from `git archive`
    carries its commit's mtimes, so after an update the UI could run the
    previous release's app.js against the new index.html for hours or days.
    `no-cache` keeps the cached copy but asks first; the ETag makes that a
    304 when nothing changed, which is nothing on the LAN.
    """

    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers['Cache-Control'] = 'no-cache'
        return response


class PlayRequest(BaseModel):
    path: str
    start: int = 0


# Every look edit carries a scope: 'global' (all albums) or 'album' (the one
# playing now). See lp/looks.py.
class VinylStyleRequest(BaseModel):
    style: str
    scope: str = 'global'


class LabelRequest(BaseModel):
    label: str
    scope: str = 'global'


class ColorsRequest(BaseModel):
    frame_color: str | None = None
    panel_color: str | None = None
    scope: str = 'global'


class ScreenRequest(BaseModel):
    layout: str | None = None
    background: str | None = None
    font: str | None = None
    arm: str | None = None
    scope: str = 'global'


class LabelTextRequest(BaseModel):
    scope: str = 'global'
    mode: str = None
    font: str = None
    artist_color: str = None
    album_color: str = None
    decor1: str = None
    decor1_color: str = None
    decor2: str = None
    decor2_color: str = None


class EffectsRequest(BaseModel):
    effects: list[str] | None = None
    grooves: str | None = None
    scope: str = 'global'


class BrightnessRequest(BaseModel):
    brightness: int
    scope: str = 'global'


class LastfmAuthRequest(BaseModel):
    username: str
    password: str


class LastfmToggleRequest(BaseModel):
    enabled: bool


class FavoriteRequest(BaseModel):
    favorite: bool


class GridRequest(BaseModel):
    folders: list[str]


class QueueRequest(BaseModel):
    path: str
    next: bool = False        # first in line ("Play next") rather than last


class FavoriteMoveRequest(BaseModel):
    artist: str
    folder: str
    before_artist: str | None = None    # move before this album; none = last
    before_folder: str | None = None


class QueueMoveRequest(BaseModel):
    src: int
    dst: int
    path: str                 # the album the UI saw at src; see AlbumQueue.move


class AudioOutputRequest(BaseModel):
    device: str = ''        # a device id from GET /api/settings/audio; '' = system default


class AudioEnableRequest(BaseModel):
    id: str
    enabled: bool


class UpdateInstallRequest(BaseModel):
    when: str = 'idle'      # now | idle (after the album ends) | cancel


def create_app(player, library, static_dir, scrobbler=None, display=None,
               state=None, settings=None, updates=None, looks=None, audio_labels=None):
    app = FastAPI(title="lp")
    if settings is None:
        settings = VinylSettings()
    if looks is None:                     # unsaved, in-memory: tests and --no-display runs
        looks = Looks(None, settings, player)

    def _edit(scope, **changes):
        """Apply a look edit at scope; a bad value or scope is a 400."""
        try:
            looks.update(scope, **changes)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @app.post("/api/share")
    def share():
        """Capture the current display as a PNG and return it for download."""
        if display is None:
            raise HTTPException(503, "display not available")
        data = display.request_screenshot()
        if not data:
            raise HTTPException(503, "screenshot capture failed or timed out")
        import time as _t
        filename = f"lp-{int(_t.time())}.png"
        return Response(
            content=data,
            media_type="image/png",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # --- Library browsing ---

    def _artist_covers(a):
        """Folder names for the artist's collage: a user-chosen selection if
        set (filtered to covers that still exist), else the first 4 with art."""
        default = [al.folder_name for al in a.albums if al.cover_path][:4]
        if state:
            saved = state.get_grid_covers(a.name)
            if saved:
                have = {al.folder_name for al in a.albums if al.cover_path}
                sel = [f for f in saved if f in have][:4]
                if sel:
                    return sel
        return default

    @app.get("/api/artists")
    def list_artists():
        return [
            {
                "name": a.name,
                "album_count": len(a.albums),
                "covers": _artist_covers(a),
                "last_played": state.get_last_played(a.name) if state else None,
            }
            for a in library.get_artists()
        ]

    @app.get("/api/recent")
    def list_recent():
        """The most recently played albums, most-recent-first.

        Entries whose artist or album no longer exists in the library
        (renamed, moved, or removed) are silently skipped.
        """
        if not state:
            return []
        out = []
        for entry in state.get_recent_albums():
            artist = library.get_artist(entry['artist'])
            if not artist:
                continue
            album = next(
                (al for al in artist.albums
                 if al.folder_name == entry['folder']), None)
            if not album:
                continue
            out.append({
                "artist": entry['artist'],
                "folder": album.folder_name,
                "name": album.display_name,
                "year": album.year,
                "has_cover": album.cover_path is not None,
                "last_played": entry['ts'],
            })
        return out

    @app.delete("/api/recent/{artist}/{folder}")
    def remove_recent(artist: str, folder: str):
        if not state or not state.remove_recent_album(artist, folder):
            raise HTTPException(404, "Not in recently played")
        return {"removed": True}

    @app.post("/api/artists/{name}/grid")
    def set_grid_covers(name: str, req: GridRequest):
        if not state:
            raise HTTPException(503, "state not available")
        artist = library.get_artist(name)
        if not artist:
            raise HTTPException(404, "Artist not found")
        have = {al.folder_name for al in artist.albums if al.cover_path}
        sel = [f for f in req.folders if f in have][:4]  # validate + cap at 4
        state.set_grid_covers(name, sel)
        return {"name": name, "covers": sel}

    def _album_or_404(artist_name, folder):
        artist = library.get_artist(artist_name)
        album = artist and next(
            (al for al in artist.albums if al.folder_name == folder), None)
        if not album:
            raise HTTPException(404, "Album not found")
        return album

    @app.post("/api/albums/{artist}/{folder}/favorite")
    def set_album_favorite(artist: str, folder: str, req: FavoriteRequest):
        if not state:
            raise HTTPException(503, "state not available")
        _album_or_404(artist, folder)
        state.set_album_favorite(artist, folder, req.favorite)
        return {"artist": artist, "folder": folder, "favorite": req.favorite}

    @app.get("/api/favorites")
    def list_favorite_albums():
        """The favorited albums in your order (see /api/favorites/move). Albums
        no longer in the library are skipped but stay starred, so they come
        back with the files (a drive that was not mounted, a folder being
        retagged)."""
        if not state:
            return []
        out = []
        for entry in state.get_favorite_albums():
            artist = library.get_artist(entry['artist'])
            album = artist and next(
                (al for al in artist.albums
                 if al.folder_name == entry['folder']), None)
            if not album:
                continue
            out.append({
                "artist": entry['artist'],
                "folder": album.folder_name,
                "name": album.display_name,
                "year": album.year,
                "has_cover": album.cover_path is not None,
                "favorite": True,
            })
        return out

    @app.post("/api/favorites/move")
    def move_favorite_album(req: FavoriteMoveRequest):
        """Drag to reorder the Favorites view: put an album before another."""
        if not state:
            raise HTTPException(503, "state not available")
        before = ((req.before_artist, req.before_folder)
                  if req.before_artist is not None else None)
        if not state.move_album_favorite(req.artist, req.folder, before):
            raise HTTPException(404, "Not a favorite")
        return {"moved": True}

    @app.get("/api/artists/{name}/albums")
    def artist_albums(name: str):
        artist = library.get_artist(name)
        if not artist:
            raise HTTPException(404, "Artist not found")
        return [
            {
                "name": a.display_name,
                "folder": a.folder_name,
                "year": a.year,
                "track_count": a.track_count,
                "has_cover": a.cover_path is not None,
                "favorite": (state.is_album_favorite(name, a.folder_name)
                             if state else False),
            }
            for a in artist.albums
        ]

    @app.get("/api/albums/{artist}/{folder}/cover")
    def album_cover(artist: str, folder: str, size: str = None):
        artist_obj = library.get_artist(artist)
        if not artist_obj:
            raise HTTPException(404, "Artist not found")
        # Covers rarely change; let the browser hold them for a week so repeat
        # navigation doesn't refetch (or even revalidate) every tile.
        cache = {"Cache-Control": "public, max-age=604800"}
        for album in artist_obj.albums:
            if album.folder_name == folder:
                if not (album.cover_path and os.path.isfile(album.cover_path)):
                    raise HTTPException(404, "No cover art")
                # Grid tiles request a small thumbnail instead of the full,
                # often multi-megabyte, original.
                if size == "thumb":
                    from lp.thumbs import get_thumbnail
                    data = get_thumbnail(album.cover_path)
                    if data:
                        return Response(content=data, media_type="image/jpeg",
                                        headers=cache)
                return FileResponse(album.cover_path, headers=cache)
        raise HTTPException(404, "Album not found")

    @app.get("/api/albums/{artist}/{folder}/tracks")
    def album_tracks(artist: str, folder: str):
        artist_obj = library.get_artist(artist)
        if not artist_obj:
            raise HTTPException(404, "Artist not found")
        for album in artist_obj.albums:
            if album.folder_name == folder:
                tracks = library.get_album_tracks(album.path)
                return {"tracks": tracks, "path": album.path}
        raise HTTPException(404, "Album not found")

    # --- Playback ---

    # Recently played means a song finished, not that play was pressed: a
    # mis-tap on the grid should not sit on the shelf for a week. /api/play
    # notes what went on; the first track boundary (or the end of a one-track
    # album) is what records it. Stopping before then records nothing.
    pending = {}
    pending_lock = threading.Lock()

    def _note_pending(artist, folder):
        with pending_lock:
            pending.clear()
            pending.update(artist=artist, folder=folder)

    def _record_pending():
        with pending_lock:
            entry = dict(pending)
            pending.clear()
        if entry and state:
            state.mark_played(entry['artist'])
            state.mark_album_played(entry['artist'], entry['folder'])

    def _drop_pending():
        with pending_lock:
            pending.clear()

    if state and hasattr(player, 'on'):        # test stubs may not carry events
        player.on('track_change', _record_pending)
        player.on('album_end', _record_pending)
        player.on('stop', _drop_pending)

    # Albums lined up for after this one. Registers its own album_end handler
    # AFTER the recent-shelf one above, so the ending album is recorded before
    # the next one is noted as pending.
    queue = AlbumQueue(player, library,
                       on_play=lambda album: _note_pending(album.artist, album.folder_name))

    @app.post("/api/play")
    def play(req: PlayRequest):
        album = library.get_album_by_path(req.path)
        if not album:
            raise HTTPException(400, "Album path not in library")
        if req.start:
            # Starting mid-album is a build/test affordance, not the normal
            # path: the whole point of lp is that you put the record on. The
            # index counts into the same sorted listing play_album() walks, so
            # it lines up with /tracks.
            count = len(library.get_album_tracks(req.path))
            if not 0 <= req.start < count:
                raise HTTPException(400, f"start out of range (0..{count - 1})")
        player.play_album(req.path, start=req.start)
        _note_pending(album.artist, album.folder_name)
        return {"status": "playing", "album": album.display_name}

    @app.post("/api/stop")
    def stop():
        player.stop()
        queue.clear()           # the player fires 'stop' too; explicit for stubs
        return {"status": "stopped"}

    # --- Queue ---

    @app.get("/api/queue")
    def list_queue():
        return queue.items()

    @app.post("/api/queue")
    def add_to_queue(req: QueueRequest):
        try:
            result = queue.add(req.path, front=req.next)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"status": result, "queue": queue.items()}

    @app.post("/api/queue/move")
    def move_in_queue(req: QueueMoveRequest):
        """Drag to reorder. 409 when the queue changed under the drag (the UI
        re-reads it and the user can try again)."""
        if not queue.move(req.src, req.dst, req.path):
            raise HTTPException(409, "The queue changed; nothing moved")
        return {"queue": queue.items()}

    @app.delete("/api/queue/{index}")
    def remove_from_queue(index: int):
        if not queue.remove(index):
            raise HTTPException(404, "Nothing queued at that position")
        return {"queue": queue.items()}

    @app.post("/api/queue/clear")
    def clear_queue():
        queue.clear()
        return {"queue": []}

    @app.get("/api/status")
    def status():
        s = dict(player.get_status())
        s["queue"] = queue.summary()
        return s

    @app.get("/api/version")
    def version():
        from lpcore.version import get_version
        return get_version()

    # --- Settings ---

    @app.get("/api/settings/vinyl")
    def get_vinyl_style():
        return {"style": settings.style}

    @app.post("/api/settings/vinyl")
    def set_vinyl_style(req: VinylStyleRequest):
        from lpcore.vinyl.catalog import (MANDELBROT_VARIANTS, MANDELBROT_COLORS,
                                          MANDELBROT_ZOOMS, MUNAFO_VARIANTS,
                                          VINYL_COLORS)
        from lpcore.vinyl.fractals import NEBULA_VARIANTS
        mandelbrot_combo = ['mandelbrot-' + v[4] + '-' + v[5] for v in MANDELBROT_VARIANTS]
        mandelbrot_colors = ['mandelbrot-' + c for c in MANDELBROT_COLORS]
        mandelbrot_zooms = ['mandelbrot-' + z[4] for z in MANDELBROT_ZOOMS]
        nebula_names = ['nebula-' + v[2] for v in NEBULA_VARIANTS]
        munafo_names = ['munafo-' + v[0] for v in MUNAFO_VARIANTS]
        color_names = ['color-' + c for c in VINYL_COLORS]
        # Pattern picture-disc: same selectors as the fractal styles, just
        # with a 'pattern-' prefix and no label drawn.
        pattern_basic = ['pattern', 'pattern-mandelbrot', 'pattern-nebula',
                         'pattern-munafo']
        pattern_combo = (['pattern-' + s for s in mandelbrot_combo]
                         + ['pattern-' + s for s in nebula_names]
                         + ['pattern-' + s for s in munafo_names])
        valid = (['random', 'black', 'clear', 'picture',
                  'mandelbrot', 'nebula', 'munafo', 'color']
                 + color_names + mandelbrot_combo + mandelbrot_colors
                 + mandelbrot_zooms + nebula_names + munafo_names
                 + pattern_basic + pattern_combo)
        if req.style not in valid:
            raise HTTPException(400, f"Invalid style. Choose from: {', '.join(valid)}")
        _edit(req.scope, style=req.style)
        return {"style": settings.style}

    @app.get("/api/settings/vinyl/options")
    def get_vinyl_options():
        from lpcore.vinyl.catalog import (MANDELBROT_VARIANTS, MUNAFO_VARIANTS,
                                          VINYL_COLORS)
        from lpcore.vinyl.fractals import NEBULA_VARIANTS
        mandelbrot_combo = [{'id': 'mandelbrot-' + v[4] + '-' + v[5],
                             'label': v[4].replace('-', ' ').title() + ' ' + v[5].title(),
                             'category': 'mandelbrot'}
                            for v in MANDELBROT_VARIANTS]
        nebula_items = [{'id': 'nebula-' + v[2],
                         'label': v[2].replace('-', ' ').title(),
                         'category': 'nebula'}
                        for v in NEBULA_VARIANTS]
        munafo_items = [{'id': 'munafo-' + v[0],
                         'label': v[2] if len(v) > 2 else v[0],
                         'category': 'munafo'}
                        for v in MUNAFO_VARIANTS]
        color_items = [{'id': 'color-' + name,
                        'label': name.replace('-', ' ').title(),
                        'category': 'color'}
                       for name in VINYL_COLORS]
        pattern_basic = [
            {'id': 'pattern', 'label': 'Random Pattern Disc', 'category': 'pattern'},
            {'id': 'pattern-mandelbrot', 'label': 'Random Mandelbrot Pattern', 'category': 'pattern'},
            {'id': 'pattern-nebula', 'label': 'Random Nebula Pattern', 'category': 'pattern'},
            {'id': 'pattern-munafo', 'label': 'Random Munafo Pattern', 'category': 'pattern'},
        ]
        pattern_mandelbrot = [{'id': 'pattern-mandelbrot-' + v[4] + '-' + v[5],
                               'label': v[4].replace('-', ' ').title() + ' ' + v[5].title(),
                               'category': 'pattern'}
                              for v in MANDELBROT_VARIANTS]
        pattern_nebula = [{'id': 'pattern-nebula-' + v[2],
                           'label': v[2].replace('-', ' ').title(),
                           'category': 'pattern'}
                          for v in NEBULA_VARIANTS]
        pattern_munafo = [{'id': 'pattern-munafo-' + v[0],
                           'label': (v[2] if len(v) > 2 else v[0]),
                           'category': 'pattern'}
                          for v in MUNAFO_VARIANTS]
        basic = [
            {'id': 'random', 'label': 'Random', 'category': 'basic'},
            {'id': 'black', 'label': 'Black', 'category': 'basic'},
            {'id': 'clear', 'label': 'Clear', 'category': 'basic'},
            {'id': 'picture', 'label': 'Album Art', 'category': 'basic'},
            {'id': 'color', 'label': 'Random Color', 'category': 'basic'},
            {'id': 'mandelbrot', 'label': 'Random Mandelbrot', 'category': 'basic'},
            {'id': 'nebula', 'label': 'Random Nebula', 'category': 'basic'},
            {'id': 'munafo', 'label': 'Random Munafo Deep-Zoom', 'category': 'basic'},
        ]
        return {'options': (basic + color_items
                            + mandelbrot_combo + nebula_items + munafo_items
                            + pattern_basic + pattern_mandelbrot
                            + pattern_nebula + pattern_munafo)}

    @app.get("/api/settings/vinyl/favorites")
    def get_vinyl_favorites():
        """The set of favorited vinyl style ids (color/fractal variants).

        Used by the web UI to filter the colors, mandelbrot, nebula and
        munafo galleries down to favorites-only. Empty when no state store
        is configured (tests, --no-display runs)."""
        return {"favorites": state.get_vinyl_favorites() if state else []}

    @app.post("/api/settings/vinyl/favorites/{style_id}")
    def set_vinyl_favorite(style_id: str, req: FavoriteRequest):
        if not state:
            raise HTTPException(503, "state not available")
        state.set_vinyl_favorite(style_id, req.favorite)
        return {"id": style_id, "favorite": req.favorite}

    @app.get("/api/vinyl/preview/{style:path}")
    def vinyl_preview(style: str, request: Request):
        from lpcore.vinyl.cache import (CACHE_DIR, NEBULA_CACHE_DIR, JULIA_CACHE_DIR,
                                        MUNAFO_CACHE_DIR)
        # A style keeps its id when it is retuned (purple-marble was), so a
        # preview must not be cached as immutable: the browser kept the old
        # image for a year. Instead it revalidates every time, and an unchanged
        # image costs a 304 with no body. The ETag follows the file's mtime and
        # size, which change whenever an update or prerender replaces it.
        def _serve(path):
            st = os.stat(path)
            headers = {'Cache-Control': 'no-cache', 'ETag': f'"{st.st_mtime_ns:x}-{st.st_size:x}"'}
            if request.headers.get('if-none-match') == headers['ETag']:
                return Response(status_code=304, headers=headers)
            return FileResponse(path, media_type='image/png', headers=headers)

        # Julia previews come in as "julia-dendrite" etc — strip the prefix.
        if style.startswith('julia-'):
            jpath = os.path.join(JULIA_CACHE_DIR, f'{style[len("julia-"):]}.png')
            if os.path.isfile(jpath):
                return _serve(jpath)
        # Munafo previews come in as "munafo-deep5_v1" etc.
        if style.startswith('munafo-'):
            mpath = os.path.join(MUNAFO_CACHE_DIR, f'{style[len("munafo-"):]}.png')
            if os.path.isfile(mpath):
                return _serve(mpath)
        # Try mandelbrot cache: style is "seahorse-purple" etc
        path = os.path.join(CACHE_DIR, f'{style}.png')
        if os.path.isfile(path):
            return _serve(path)
        # Try nebula cache: style is "lava-lamp" etc
        path = os.path.join(NEBULA_CACHE_DIR, f'{style}.png')
        if os.path.isfile(path):
            return _serve(path)
        # Try munafo cache: style is "deep5_v1" etc (UI strips the prefix)
        path = os.path.join(MUNAFO_CACHE_DIR, f'{style}.png')
        if os.path.isfile(path):
            return _serve(path)
        raise HTTPException(404, "No preview available")

    # --- Label settings ---

    @app.get("/api/settings/label")
    def get_label():
        return {"label": settings.label}

    @app.post("/api/settings/label")
    def set_label(req: LabelRequest):
        from lpcore.vinyl.catalog import (LABEL_COLORS, VINYL_COLORS,
                                          MANDELBROT_VARIANTS, MUNAFO_VARIANTS)
        from lpcore.vinyl.fractals import NEBULA_VARIANTS
        valid = (['art']
                 + ['color-' + c for c in VINYL_COLORS]
                 + ['label-' + c for c in LABEL_COLORS]  # legacy, still accepted
                 + ['mandelbrot-' + v[4] + '-' + v[5] for v in MANDELBROT_VARIANTS]
                 + ['nebula-' + v[2] for v in NEBULA_VARIANTS]
                 + ['munafo-' + v[0] for v in MUNAFO_VARIANTS])
        if req.label not in valid:
            raise HTTPException(400, f"Invalid label. Choose from: {', '.join(valid)}")
        _edit(req.scope, label=req.label)
        return {"label": settings.label}

    @app.get("/api/settings/label/options")
    def get_label_options():
        from lpcore.vinyl.catalog import (LABEL_COLORS, MANDELBROT_VARIANTS,
                                          MUNAFO_VARIANTS)
        from lpcore.vinyl.fractals import NEBULA_VARIANTS
        options = [{'id': 'art', 'label': 'Album Art', 'category': 'basic'}]
        for name in LABEL_COLORS:
            options.append({'id': 'label-' + name, 'label': name.title(),
                            'category': 'color'})
        for v in MANDELBROT_VARIANTS:
            options.append({'id': 'mandelbrot-' + v[4] + '-' + v[5],
                            'label': v[4].replace('-', ' ').title() + ' ' + v[5].title(),
                            'category': 'mandelbrot'})
        for v in NEBULA_VARIANTS:
            options.append({'id': 'nebula-' + v[2],
                            'label': v[2].replace('-', ' ').title(),
                            'category': 'nebula'})
        for v in MUNAFO_VARIANTS:
            options.append({'id': 'munafo-' + v[0],
                            'label': v[2] if len(v) > 2 else v[0],
                            'category': 'munafo'})
        return {'options': options}

    # --- Label text (mode + font) ---

    def _label_text_state():
        s = settings
        return {"mode": s.label_text, "font": s.label_font,
                "artist_color": s.artist_color,
                "album_color": s.album_color,
                "decor1": s.decor1, "decor1_color": s.decor1_color,
                "decor2": s.decor2, "decor2_color": s.decor2_color}

    @app.get("/api/settings/label-text")
    def get_label_text():
        return _label_text_state()

    @app.post("/api/settings/label-text")
    def set_label_text(req: LabelTextRequest):
        # VinylSettings.update validates modes, fonts, colors, and decor centrally.
        _edit(req.scope,
              label_text=req.mode, label_font=req.font,
              artist_color=req.artist_color, album_color=req.album_color,
              decor1=req.decor1, decor1_color=req.decor1_color,
              decor2=req.decor2, decor2_color=req.decor2_color)
        return _label_text_state()

    @app.get("/api/settings/label-text/options")
    def get_label_text_options():
        from lpcore.vinyl.render import available_label_fonts
        return {"modes": LABEL_TEXT_MODES, "fonts": available_label_fonts(),
                "decors": ['none', 'random'] + list(DECOR_EMOJI),
                **_label_text_state()}

    # --- Brightness settings ---

    @app.get("/api/settings/brightness")
    def get_brightness():
        return {"brightness": settings.brightness}

    @app.post("/api/settings/brightness")
    def set_brightness(req: BrightnessRequest):
        _edit(req.scope, brightness=req.brightness)
        return {"brightness": settings.brightness}

    # --- Frame and panel colours ---

    @app.get("/api/settings/colors")
    def get_colors():
        return {"frame_color": settings.frame_color, "panel_color": settings.panel_color}

    @app.post("/api/settings/colors")
    def set_colors(req: ColorsRequest):
        _edit(req.scope, frame_color=req.frame_color, panel_color=req.panel_color)
        return {"frame_color": settings.frame_color, "panel_color": settings.panel_color}

    # --- The screen around the record: layout, background, font (lp/scene.py) ---

    @functools.lru_cache(maxsize=4)
    def _screen_swatches(cover_path, _mtime, panel):
        cover = scene.load_cover(cover_path)
        pal = scene.cover_palette(cover)
        swatches = {kind: scene.swatch(kind, cover, pal, panel) for kind in SCREEN_BACKGROUNDS}
        for swatch in swatches.values():          # the arm's colour depends on what is behind it
            ground = scene.parse_color(swatch['stops'][0], panel)
            swatch['arm'] = bytes(arms.accent_color(pal, ground)).hex()
            swatch['light'] = bytes(arms.accent_color(pal)).hex()
        return swatches

    def _screen_state():
        return {"layout": settings.layout, "background": settings.background,
                "font": settings.font, "arm": settings.arm}

    def _preview_album():
        """The album the screen previews are drawn with: the one playing, or
        with nothing on, the last one played, a favorite, or any with a cover."""
        def candidates():
            if looks.current:
                yield library.get_album_by_path(looks.current)
                return
            by_name = {(a.artist, a.folder_name): a for a in library.albums_by_path.values()}
            if state:
                for entry in state.get_recent_albums() + state.get_favorite_albums():
                    yield by_name.get((entry['artist'], entry['folder']))
            yield from by_name.values()
        for album in candidates():
            path = getattr(album, 'cover_path', None)
            if path and os.path.isfile(path):
                return album, path
        return None, None

    @app.get("/api/settings/screen")
    def get_screen():
        """What is chosen, what there is to choose, and what each background
        looks like for a real album, so the page can draw previews."""
        album, path = _preview_album()
        panel = scene.parse_color(settings.panel_color, scene.PANEL_BG)
        swatches = _screen_swatches(path, os.path.getmtime(path) if path else 0, panel)

        def listed(names):
            return [{"id": k, "label": v} for k, v in names.items()]
        return {**_screen_state(),
                "layouts": listed(SCREEN_LAYOUTS),
                "backgrounds": [{**o, "swatch": swatches[o["id"]]}
                                for o in listed(SCREEN_BACKGROUNDS)],
                "fonts": [{"id": k, "label": v, "file": scene.FACES[k].artist[0],
                           "upper": scene.FACES[k].upper} for k, v in SCREEN_FONTS.items()],
                "arms": [{**o, "image": f"/api/settings/screen/arm/{o['id']}.png"
                          + (f"?color={swatches[settings.background]['light' if o['id'] == 'groove' else 'arm']}"
                             if o["id"] in arms.COLOURED else "")} for o in listed(SCREEN_ARMS)],
                "presets": [{"id": k, "label": label, "layout": layout,
                             "background": background, "font": font}
                            for k, (label, layout, background, font) in scene.PRESETS.items()],
                "cover": (f"/api/albums/{quote(album.artist, safe='')}/"
                          f"{quote(album.folder_name, safe='')}/cover?size=thumb"
                          if path else None)}

    @app.get("/api/settings/screen/arm/{kind}.png")
    def arm_picture(kind: str, color: str = ''):
        if kind not in SCREEN_ARMS:
            raise HTTPException(404, "No such arm")
        accent = scene.parse_color('#' + color, arms.PLAIN_ACCENT)
        return Response(arms.picture(kind, accent), media_type="image/png",
                        headers={"Cache-Control": "no-cache"})

    @app.post("/api/settings/screen")
    def set_screen(req: ScreenRequest):
        _edit(req.scope, layout=req.layout, background=req.background, font=req.font,
              arm=req.arm)
        return _screen_state()

    # --- Looks: which album is on, and whether it keeps its own look ---

    @app.get("/api/settings/looks")
    def get_looks():
        s = looks.status()
        album = library.get_album_by_path(s["album"]) if s["album"] else None
        s["album_name"] = album.display_name if album else None
        return s

    @app.delete("/api/settings/looks/album")
    def forget_album_look():
        if not looks.forget_album():
            raise HTTPException(404, "the playing album has no look of its own")
        return looks.status()

    # --- Vinyl Effects (finishes over any style) ---

    @app.get("/api/settings/effects")
    def get_effects():
        from lpcore.vinyl.catalog import GROOVE_TREATMENTS, VINYL_EFFECTS
        return {"effects": settings.effects,
                "options": [{"id": k, "label": v} for k, v in VINYL_EFFECTS.items()],
                "grooves": settings.grooves,
                "groove_options": [{"id": k, "label": v} for k, v in GROOVE_TREATMENTS.items()]}

    @app.post("/api/settings/effects")
    def set_effects(req: EffectsRequest):
        _edit(req.scope, effects=req.effects, grooves=req.grooves)
        return {"effects": settings.effects, "grooves": settings.grooves}

    # --- Audio output: which device the music goes to (HDMI, optical, ...) ---
    # The ids come from the player's audio output (PipeWire sink names under
    # aout=pulse). config.yml's audio_labels can rename them, since the system
    # names ("Built-in Audio Stereo" for HDMI) rarely say where the sound goes.
    # Outputs can be switched off, which keeps them out of the switcher; the
    # one in use, and the last one on, cannot be.
    # Without a state file (tests, --no-display runs) nothing is switched off
    # and nothing is remembered.

    def _audio_state():
        lister = getattr(player, "output_devices", None)
        devices = lister() if lister else []
        labels = audio_labels or {}
        disabled = state.get_audio_disabled() if state else set()
        device = getattr(player, "output_device", None) or ""
        return {"device": device,
                # False: the chosen output is unplugged, so the default plays
                "connected": not device or any(d == device for d, _ in devices),
                "outputs": [{"id": d, "label": labels.get(d) or desc or d,
                             "enabled": d not in disabled}
                            for d, desc in devices]}

    @app.get("/api/settings/audio")
    def get_audio():
        return _audio_state()

    @app.post("/api/settings/audio")
    def set_audio(req: AudioOutputRequest):
        if not hasattr(player, "set_output_device"):
            raise HTTPException(400, "this player cannot change its audio output")
        if req.device:
            out = next((o for o in _audio_state()["outputs"] if o["id"] == req.device), None)
            if out is None:
                raise HTTPException(400, f"no such audio output: {req.device}")
            if not out["enabled"]:
                raise HTTPException(400, f"{out['label']} is switched off")
        player.set_output_device(req.device or None)
        if state:
            state.set_audio_device(req.device or None)
        return _audio_state()

    @app.post("/api/settings/audio/outputs")
    def enable_audio_output(req: AudioEnableRequest):
        if not state:
            raise HTTPException(400, "outputs cannot be switched off without a state file")
        a = _audio_state()
        out = next((o for o in a["outputs"] if o["id"] == req.id), None)
        if out is None:
            raise HTTPException(400, f"no such audio output: {req.id}")
        if not req.enabled:
            if req.id == a["device"]:
                raise HTTPException(400, f"{out['label']} is playing; switch to another output first")
            if not any(o["enabled"] for o in a["outputs"] if o["id"] != req.id):
                raise HTTPException(400, "at least one output has to stay on")
        state.set_audio_enabled(req.id, req.enabled)
        return _audio_state()

    # --- Library management ---

    @app.post("/api/library/rescan")
    def rescan():
        library.scan()
        _prewarm_thumbs()  # warm thumbnails for any newly-found covers
        return {"artists": len(library.artists), "albums": len(library.albums_by_path)}

    # --- Last.fm ---

    @app.get("/api/settings/lastfm")
    def get_lastfm():
        if not scrobbler:
            return {"configured": False, "authenticated": False, "enabled": False,
                    "username": None, "pylast_available": False}
        return scrobbler.get_status()

    @app.post("/api/settings/lastfm/auth")
    def lastfm_auth(req: LastfmAuthRequest):
        if not scrobbler:
            raise HTTPException(400, "Scrobbler not initialized")
        ok, err = scrobbler.authenticate(req.username, req.password)
        if not ok:
            raise HTTPException(400, err or "Authentication failed")
        return scrobbler.get_status()

    @app.post("/api/settings/lastfm/logout")
    def lastfm_logout():
        if not scrobbler:
            raise HTTPException(400, "Scrobbler not initialized")
        scrobbler.logout()
        return scrobbler.get_status()

    @app.post("/api/settings/lastfm/toggle")
    def lastfm_toggle(req: LastfmToggleRequest):
        if not scrobbler:
            raise HTTPException(400, "Scrobbler not initialized")
        scrobbler.enabled = req.enabled
        return scrobbler.get_status()

    # --- Updates ---
    # A release install (lp.update) can fetch and switch to a new release from
    # here; a git checkout reports managed=false and the UI shows nothing.

    @app.get("/api/update")
    def update_status():
        if updates is None:
            return {"managed": False}
        return updates.status()

    @app.post("/api/update/check")
    def update_check():
        if updates is None or not updates.managed:
            raise HTTPException(400, "this install is not managed by the updater")
        return updates.check()

    @app.post("/api/update/install")
    def update_install(req: UpdateInstallRequest):
        if updates is None or not updates.managed:
            raise HTTPException(400, "this install is not managed by the updater")
        try:
            return updates.install(req.when)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    # --- Thumbnail prewarm ---
    # Warm the album-art thumbnail cache in the background so the very first
    # browse is fast, not just repeat visits.
    def _prewarm_thumbs():
        from lp.thumbs import start_prewarm
        start_prewarm(a.cover_path for a in library.albums_by_path.values())

    _prewarm_thumbs()

    # --- Static files ---

    # The screen fonts, so the vinyl page can show each in itself.
    app.mount("/fonts", _RevalidatedStaticFiles(directory=scene.FONT_DIR), name="fonts")

    if os.path.isdir(static_dir):
        app.mount("/", _RevalidatedStaticFiles(directory=static_dir, html=True), name="static")

    return app
