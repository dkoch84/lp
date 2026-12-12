import json
import os
import threading
import time


# How many recently-played albums the "Recently Played" section keeps.
RECENT_ALBUMS_LIMIT = 8


class UserState:
    """Persists per-user library state: favorited albums, favorited vinyl
    styles, last-played times, and the most recently played albums.

    Stored as JSON; safe to read/write from multiple threads.
    """

    def __init__(self, path):
        self.path = path
        self._lock = threading.Lock()
        # Favorited artists: replaced by favorite albums and no longer shown,
        # but still loaded and saved so the list in the file is left as it was.
        self.favorites = set()
        # Favorited albums as {"artist", "folder", "ts"}, oldest first.
        self.favorite_albums = []
        self.vinyl_favorites = set()  # favorited vinyl style ids (color/fractal)
        self.last_played = {}
        self.grid_covers = {}  # artist -> ordered list of album folder names
        # Most-recent-first list of {"artist", "folder", "ts"}; capped at
        # RECENT_ALBUMS_LIMIT, deduped by (artist, folder).
        self.recent_albums = []
        # Chosen audio output (a device id from PlayerBackend.output_devices),
        # or None for the system default.
        self.audio_device = None
        # Outputs switched off in the web UI: left out of the switcher. Kept by
        # id, so an unplugged adapter stays off when it comes back.
        self.audio_disabled = set()
        self._load()

    def _load(self):
        if not os.path.isfile(self.path):
            return
        try:
            with open(self.path) as f:
                data = json.load(f)
            self.favorites = set(data.get('favorites', []))
            self.favorite_albums = [
                {'artist': e['artist'], 'folder': e['folder'],
                 'ts': float(e.get('ts', 0))}
                for e in data.get('favorite_albums', [])
                if e.get('artist') and e.get('folder')
            ]
            self.vinyl_favorites = set(data.get('vinyl_favorites', []))
            self.last_played = {
                k: float(v) for k, v in data.get('last_played', {}).items()
            }
            self.grid_covers = {
                k: list(v) for k, v in data.get('grid_covers', {}).items()
            }
            self.recent_albums = [
                {'artist': e['artist'], 'folder': e['folder'],
                 'ts': float(e.get('ts', 0))}
                for e in data.get('recent_albums', [])
                if e.get('artist') and e.get('folder')
            ][:RECENT_ALBUMS_LIMIT]
            self.audio_device = data.get('audio_device') or None
            self.audio_disabled = set(data.get('audio_disabled', []))
        except Exception as e:
            print(f"Failed to load user state: {e}")

    def _save_locked(self):
        try:
            tmp = self.path + '.tmp'
            with open(tmp, 'w') as f:
                json.dump({
                    'favorites': sorted(self.favorites),
                    'favorite_albums': self.favorite_albums,
                    'vinyl_favorites': sorted(self.vinyl_favorites),
                    'last_played': self.last_played,
                    'grid_covers': self.grid_covers,
                    'recent_albums': self.recent_albums,
                    'audio_device': self.audio_device,
                    'audio_disabled': sorted(self.audio_disabled),
                }, f, indent=2)
            os.replace(tmp, self.path)
        except Exception as e:
            print(f"Failed to save user state: {e}")

    def is_album_favorite(self, artist, folder):
        with self._lock:
            return any(e['artist'] == artist and e['folder'] == folder
                       for e in self.favorite_albums)

    def set_album_favorite(self, artist, folder, value):
        """Star or unstar an album. Starring one already starred keeps its
        original date; unstarring one that is not starred changes nothing."""
        with self._lock:
            here = [e for e in self.favorite_albums
                    if e['artist'] == artist and e['folder'] == folder]
            if value and not here:
                self.favorite_albums.append(
                    {'artist': artist, 'folder': folder, 'ts': time.time()})
            elif not value and here:
                self.favorite_albums = [e for e in self.favorite_albums
                                        if e not in here]
            else:
                return
            self._save_locked()

    def move_album_favorite(self, artist, folder, before=None):
        """Reorder by hand: put the album just before ``before`` (an
        ``(artist, folder)`` pair), or last when ``before`` is None. Keyed by
        album rather than position, so favorites hidden from the list (their
        files missing) do not throw the positions off. Returns False when the
        album, or ``before``, is not a favorite."""
        with self._lock:
            key = lambda e: (e['artist'], e['folder'])
            moving = next((e for e in self.favorite_albums
                           if key(e) == (artist, folder)), None)
            if moving is None:
                return False
            rest = [e for e in self.favorite_albums if e is not moving]
            if before is None:
                rest.append(moving)
            else:
                at = next((i for i, e in enumerate(rest)
                           if key(e) == tuple(before)), None)
                if at is None:
                    return False
                rest.insert(at, moving)
            self.favorite_albums = rest
            self._save_locked()
            return True

    def get_favorite_albums(self):
        """Copy of the favorited albums, in their order: as starred (new ones
        last) until rearranged by hand."""
        with self._lock:
            return [dict(e) for e in self.favorite_albums]

    def get_vinyl_favorites(self):
        """Sorted list of favorited vinyl style ids."""
        with self._lock:
            return sorted(self.vinyl_favorites)

    def is_vinyl_favorite(self, style_id):
        with self._lock:
            return style_id in self.vinyl_favorites

    def set_vinyl_favorite(self, style_id, value):
        with self._lock:
            if value:
                self.vinyl_favorites.add(style_id)
            else:
                self.vinyl_favorites.discard(style_id)
            self._save_locked()

    def get_audio_device(self):
        with self._lock:
            return self.audio_device

    def set_audio_device(self, device_id):
        with self._lock:
            self.audio_device = device_id or None
            self._save_locked()

    def get_audio_disabled(self):
        with self._lock:
            return set(self.audio_disabled)

    def set_audio_enabled(self, device_id, enabled):
        with self._lock:
            if enabled:
                self.audio_disabled.discard(device_id)
            else:
                self.audio_disabled.add(device_id)
            self._save_locked()

    def get_grid_covers(self, artist):
        with self._lock:
            return list(self.grid_covers.get(artist, []))

    def set_grid_covers(self, artist, folders):
        with self._lock:
            if folders:
                self.grid_covers[artist] = list(folders)
            else:
                self.grid_covers.pop(artist, None)  # empty → revert to default
            self._save_locked()

    def mark_played(self, artist):
        with self._lock:
            self.last_played[artist] = time.time()
            self._save_locked()

    def get_last_played(self, artist):
        with self._lock:
            return self.last_played.get(artist)

    def mark_album_played(self, artist, folder):
        """Record an album play at the front of the recently-played list.

        Re-playing an album moves it back to the top rather than duplicating
        it, and the list is capped at RECENT_ALBUMS_LIMIT.
        """
        if not artist or not folder:
            return
        with self._lock:
            self.recent_albums = [
                e for e in self.recent_albums
                if not (e['artist'] == artist and e['folder'] == folder)
            ]
            self.recent_albums.insert(
                0, {'artist': artist, 'folder': folder, 'ts': time.time()})
            del self.recent_albums[RECENT_ALBUMS_LIMIT:]
            self._save_locked()

    def remove_recent_album(self, artist, folder):
        """Take an album off the recently-played list (a mis-tap, or one you
        would rather not be reminded of). Returns True if it was there."""
        with self._lock:
            before = len(self.recent_albums)
            self.recent_albums = [
                e for e in self.recent_albums
                if not (e['artist'] == artist and e['folder'] == folder)
            ]
            removed = len(self.recent_albums) != before
            if removed:
                self._save_locked()
            return removed

    def get_recent_albums(self):
        """Most-recent-first copy of the recently-played albums."""
        with self._lock:
            return [dict(e) for e in self.recent_albums]
