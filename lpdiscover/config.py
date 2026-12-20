"""lp-discover's settings: one YAML file, every key optional.

    ~/.config/lp-discover/config.yml   (or --config PATH, or LP_DISCOVER_CONFIG)

    music_path: /srv/music        # the library; required for a scan
    data_dir: ~/.local/share/lp-discover   # index, MusicBrainz cache, covers
    host: 127.0.0.1               # what the API listens on
    port: 8420
    musicbrainz:
      fetch: true                 # fill the credits cache in the background
    listenbrainz:
      token: ""                   # a ListenBrainz user token (listenbrainz.org/settings):
                                  # lets recommendations start with each artist's most
                                  # played album
    vibe:
      enabled: true               # hear albums to match them by sound (lpdiscover/vibe.py);
                                  # needs requirements-vibe.txt
      models_dir: ~/.cache/lp-discover/models
      daily: 400                  # albums beyond the library heard per day, at most
      youtube: true               # hear an album on YouTube when Bandcamp has no stream
      threads: 4                  # CPU threads for the models
      not_into: []                # styles you are not into, as the model names them
                                  # (e.g. [hardcore, black metal]): how much of them an
                                  # album has stops counting as closeness, and albums
                                  # mostly made of them are held back
"""
import os

import yaml

DEFAULTS = {
    "music_path": "",
    "data_dir": "~/.local/share/lp-discover",
    "host": "127.0.0.1",
    "port": 8420,
    "musicbrainz": {"fetch": True},
    "listenbrainz": {"token": ""},
    "vibe": {"enabled": True, "models_dir": "~/.cache/lp-discover/models", "daily": 400,
             "youtube": True, "threads": 4, "not_into": []},
}


def default_path():
    return os.environ.get("LP_DISCOVER_CONFIG",
                          os.path.expanduser("~/.config/lp-discover/config.yml"))


def load(path=None):
    path = path or default_path()
    data = {}
    if os.path.isfile(path):
        with open(path) as f:
            data = yaml.safe_load(f) or {}
    cfg = {**DEFAULTS, **data}
    cfg["musicbrainz"] = {**DEFAULTS["musicbrainz"], **(data.get("musicbrainz") or {})}
    cfg["listenbrainz"] = {**DEFAULTS["listenbrainz"], **(data.get("listenbrainz") or {})}
    cfg["vibe"] = {**DEFAULTS["vibe"], **(data.get("vibe") or {})}
    cfg["vibe"]["models_dir"] = os.path.expanduser(cfg["vibe"]["models_dir"])
    cfg["music_path"] = os.path.expanduser(cfg["music_path"] or "")
    cfg["data_dir"] = os.path.expanduser(cfg["data_dir"])
    cfg["config_path"] = path
    return cfg
