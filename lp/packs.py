"""Installing and removing vinyl packs from the web UI.

``lpcore.vinyl.packs`` knows what the packs are and which are on the box;
``lp.update`` moves the files. This sits between them and the API: it runs a
download in the background, says how it is going, and says what would go black
if a pack were removed.

Only a release install can change its packs. A git checkout has every image
because they are committed, so there is nothing to download, and removing one
would delete tracked files.
"""
import json
import logging
import os
import threading

from lp.update import UpdateError
from lpcore.paths import repo_dir
from lpcore.vinyl import packs

log = logging.getLogger('lp.packs')

SIZES_FILE = 'PACK_SIZES.json'       # written into a release by lp/release.py


class PackBusy(Exception):
    """Another pack is still being installed."""


class PackManager:
    def __init__(self, updater=None, managed=False, looks=None, state=None):
        self.updater = updater
        self.managed = bool(managed and updater)
        self.looks = looks
        self.state = state
        self.installing = None      # id of the pack being downloaded
        self.error = None
        self._lock = threading.Lock()
        self._thread = None

    # --- reporting ---------------------------------------------------------

    @staticmethod
    def _download_sizes():
        try:
            with open(os.path.join(repo_dir(), SIZES_FILE)) as f:
                return json.load(f)
        except (OSError, ValueError):
            return {}

    def _uses(self):
        """{pack id: {'starred', 'albums', 'everywhere'}} for the choices that
        need a pack: starred styles, albums with a look of their own, and the
        look for all albums."""
        uses = {p['id']: {'starred': 0, 'albums': 0, 'everywhere': False}
                for p in packs.definitions()}
        for style_id in self.state.get_vinyl_favorites() if self.state else ():
            pack_id = packs.pack_of_style(style_id)
            if pack_id:
                uses[pack_id]['starred'] += 1
        if self.looks:
            everywhere, albums = self.looks.chosen_styles()
            for pack_id in {packs.pack_of_style(s) for s in everywhere} - {None}:
                uses[pack_id]['everywhere'] = True
            for chosen in albums:
                for pack_id in {packs.pack_of_style(s) for s in chosen} - {None}:
                    uses[pack_id]['albums'] += 1
        return uses

    def status(self):
        sizes, uses = self._download_sizes(), self._uses()
        listed = []
        for p in packs.definitions():
            here = packs.is_installed(p['id'])
            size = (sum(os.path.getsize(i) for i in packs.images(p['id'])) if here
                    else sizes.get(p['id']))
            listed.append({'id': p['id'], 'name': p['name'], 'description': p['description'],
                           'default': p['default'], 'installed': here, 'size': size,
                           'styles': packs.style_count(p['id']), 'uses': uses[p['id']]})
        progress = dict(self.updater.progress) if self.installing else {}
        return {'managed': self.managed, 'installing': self.installing, 'error': self.error,
                'progress': progress, 'packs': listed}

    # --- actions -----------------------------------------------------------

    def _claim(self, pack_id):
        if packs.get(pack_id) is None:
            raise KeyError(pack_id)
        if self.installing:
            raise PackBusy(f'{packs.get(self.installing)["name"]} is still being installed')

    def install(self, pack_id):
        """Download a pack in the background; returns status()."""
        with self._lock:
            self._claim(pack_id)
            self.installing, self.error = pack_id, None
            self._thread = threading.Thread(target=self._install_worker, args=(pack_id,), daemon=True)
            self._thread.start()
        return self.status()

    def _install_worker(self, pack_id):
        error = None
        try:
            self.updater.install_pack(pack_id)
            log.info('pack %s installed', pack_id)
        except (UpdateError, OSError) as e:
            log.error('pack %s: %s', pack_id, e)
            error = str(e)
        packs.refresh()
        with self._lock:
            self.installing, self.error = None, error

    def remove(self, pack_id):
        """Delete a pack's images; returns status(). Starred styles and saved
        looks that use it are left as they are and work again once it is back."""
        with self._lock:
            self._claim(pack_id)
            self.error = None
            try:
                self.updater.remove_pack(pack_id)
                log.info('pack %s removed', pack_id)
            except (UpdateError, OSError) as e:
                log.error('pack %s: %s', pack_id, e)
                self.error = str(e)
            packs.refresh()
        return self.status()
