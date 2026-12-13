"""lp-discover: see what is in the library, how it all connects, and what to
look for next.

Runs on the NAS next to the music, as two pieces: an API (this package, run as
a user service) that owns the tag index and the MusicBrainz cache, and a static
web UI (``lpdiscover/web``) served from anywhere that can forward ``/api/`` to
it. ``python -m lpdiscover serve --web`` runs both in one process for
development. Never imports Qt, and never writes to the music files.
"""
