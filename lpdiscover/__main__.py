"""python -m lpdiscover [serve|scan|fetch] [--config PATH]

serve   the API (a quick scan runs at start, then MusicBrainz fills in the
        background); --web also serves the UI from this process
scan    index the library now and print what changed (--full rereads every file;
        --force drops missing albums even when most of the library is missing)
fetch   fetch missing MusicBrainz releases, then artist and album details
        (MusicBrainz and Wikipedia), in the foreground, with progress

serve also looks beyond the library on a thread of its own: similar artists
from ListenBrainz and band members' other bands (lpdiscover/outside.py); and,
with requirements-vibe.txt installed, hears albums to match them by sound
(lpdiscover/vibe.py) on another.
"""
import argparse
import os
import sys
import threading
import time

from lpcore.version import get_version

from lpdiscover import config as cfgmod
from lpdiscover import heartbeat
from lpdiscover import info
from lpdiscover import mb
from lpdiscover import outside
from lpdiscover import thumbs
from lpdiscover import tidy
from lpdiscover import vibe
from lpdiscover.db import Database
from lpdiscover.scan import scan

HERE = os.path.dirname(os.path.abspath(__file__))
WEB_DIR = os.path.join(HERE, "web")
RESCAN_EVERY = 12 * 3600   # seconds between library rescans while serving


def _open(cfg):
    os.makedirs(cfg["data_dir"], exist_ok=True)
    return Database(os.path.join(cfg["data_dir"], "discover.db"))


def _scanner(db, cfg, full=False, progress=None, force=False):
    """A scan, then a sweep of what removed albums left behind (unless the
    scan held removals back: then the share is suspect, not the albums)."""
    if not cfg["music_path"]:
        return None
    covers = os.path.join(cfg["data_dir"], "covers")

    def run():
        result = scan(db, cfg["music_path"], covers_dir=covers, full=full,
                      progress=progress, force=force)
        if result["held"]:
            print(f"scan: {result['held']}", file=sys.stderr, flush=True)
        else:
            result["tidied"] = tidy.orphans(db, cfg["data_dir"])
        return result
    return run


def _client():
    return mb.Client(version=get_version().get("release") or "dev")


def _enricher(db, cfg, client):
    return info.Enricher(db, client, info.Wiki(client.user_agent),
                         os.path.join(cfg["data_dir"], "images"))


def fill_covers(db, cfg):
    """A cover from the Cover Art Archive for albums whose folder and tags
    have none (by release, else release group); how many were found."""
    rows = db.con.execute("SELECT id, release_mbid, releasegroup_mbid FROM albums "
                          "WHERE (cover_path IS NULL OR cover_path = '') "
                          "AND (release_mbid != '' OR releasegroup_mbid != '')").fetchall()
    if not rows:
        return 0
    fetcher = info.Wiki(mb.USER_AGENT.format(version=get_version().get("release") or "dev"))
    folder = os.path.join(cfg["data_dir"], "covers")
    os.makedirs(folder, exist_ok=True)
    found = 0
    for r in rows:
        for kind, mbid in (("release", r["release_mbid"]), ("release-group", r["releasegroup_mbid"])):
            if not mbid:
                continue
            ctype, body = fetcher._fetch(f"https://coverartarchive.org/{kind}/{mbid}/front-500",
                                         accept="image/*")
            if body and (ctype or "").startswith("image/"):
                path = os.path.join(folder, f"caa-{r['id']}.jpg")
                with open(path, "wb") as f:
                    f.write(body)
                with db.con:
                    db.con.execute("UPDATE albums SET cover_path=? WHERE id=?", (path, r["id"]))
                found += 1
                break
    return found


def cmd_scan(cfg, args):
    db = _open(cfg)

    def progress(done, total):
        if total and (done % 50 == 0 or done == total):
            print(f"\r  {done}/{total} folders", end="", file=sys.stderr, flush=True)
    run = _scanner(db, cfg, full=args.full, progress=progress, force=args.force)
    if run is None:
        sys.exit(f"no music_path in {cfg['config_path']}")
    result = run()
    print(file=sys.stderr)
    print(f"{result['albums']} albums, {result['read']} read, {result['removed']} removed")
    t = result.get("tidied")
    if t and any(t.values()):
        print(f"tidied: {t['vibes']} vibes, {t['covers']} covers, {t['thumbs']} thumbnails")


def cmd_fetch(cfg, args):
    db = _open(cfg)
    fetcher = mb.Fetcher(db, _client())
    print(f"{fetcher.apply_cached()} albums credited from the cache")
    todo = fetcher.pending()
    print(f"{len(todo)} releases to fetch (about {len(todo) * 1.1 / 60:.0f} min)")
    for n, mbid in enumerate(todo, 1):
        ok = fetcher.fetch_one(mbid)
        print(f"\r  {n}/{len(todo)} {'ok ' if ok else 'ERR'} {mbid}", end="",
              file=sys.stderr, flush=True)
    print(file=sys.stderr)
    if fetcher.last_error:
        print(f"last error: {fetcher.last_error}")
    enricher = _enricher(db, cfg, fetcher.client)
    todo = enricher.pending()
    print(f"{len(todo)} artists and albums to describe")
    for n, (kind, mbid) in enumerate(todo, 1):
        ok = enricher.fetch_one(kind, mbid)
        print(f"\r  {n}/{len(todo)} {'ok ' if ok else 'ERR'} {kind} {mbid}", end="",
              file=sys.stderr, flush=True)
    print(file=sys.stderr)


def cmd_serve(cfg, args):
    import uvicorn

    from lpdiscover.api import create_app
    db = _open(cfg)
    fetcher = scout = None
    if cfg["musicbrainz"].get("fetch", True):
        client = _client()
        fetcher = mb.Fetcher(db, client, enricher=_enricher(db, cfg, client))
        token = (cfg["listenbrainz"].get("token") or "").strip()
        listenbrainz = mb.Client(version=get_version().get("release") or "dev", interval=0.5,
                                 headers={"Authorization": f"Token {token}"} if token else None)
        scout = outside.Scout(db, client, listenbrainz, _enricher(db, cfg, client),
                              lb_token=bool(token))
    vibes = None
    if cfg["vibe"].get("enabled", True):
        if vibe.available():
            v = cfg["vibe"]
            bandcamp = vibe.Bandcamp(mb.USER_AGENT.format(
                version=get_version().get("release") or "dev"))
            vibes = vibe.VibeScout(db, v["models_dir"], bandcamp, daily=int(v["daily"]),
                                   youtube=bool(v["youtube"]), threads=int(v["threads"]),
                                   images_dir=os.path.join(cfg["data_dir"], "images"),
                                   not_into=v.get("not_into") or ())
        else:
            print("vibe: essentia or onnxruntime missing (pip install -r "
                  "requirements-vibe.txt); no matching by sound", file=sys.stderr)
    run_scan = _scanner(db, cfg)
    app = create_app(db, cfg, fetcher=fetcher, web_dir=WEB_DIR if args.web else None,
                     scanner=run_scan, scout=scout, vibes=vibes)

    def startup():
        if run_scan:
            try:
                run_scan()
            except Exception as e:
                print(f"scan failed: {e!r}", file=sys.stderr)
        if fetcher:
            fetcher.start()
        if scout:
            scout.start()
        if vibes:
            vibes.start()
        try:
            found = fill_covers(db, cfg)
            if found:
                print(f"covers: {found} from the Cover Art Archive", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"covers failed: {e!r}", file=sys.stderr)
        # covers and photos at tile size, ahead of the first page that shows them
        images = os.path.join(cfg["data_dir"], "images", "artist")
        paths = [r[0] for r in db.con.execute(
            "SELECT cover_path FROM albums WHERE cover_path IS NOT NULL")]
        if os.path.isdir(images):
            paths += [os.path.join(images, f) for f in sorted(os.listdir(images))]
        try:
            made = thumbs.warm(paths, os.path.join(cfg["data_dir"], "thumbs"))
            if made:
                print(f"thumbnails: made {made}", file=sys.stderr, flush=True)
        except Exception as e:
            print(f"thumbnails failed: {e!r}", file=sys.stderr)
    threading.Thread(target=startup, name="startup", daemon=True).start()
    heartbeat.Heartbeat(app.state.status).start()

    def rescan():
        # new albums show up without a restart; an unchanged library only lists folders
        while True:
            time.sleep(RESCAN_EVERY)
            try:
                app.state.rescan()
            except Exception as e:
                print(f"scan failed: {e!r}", file=sys.stderr)
    if run_scan:
        threading.Thread(target=rescan, name="rescan", daemon=True).start()

    host = args.host or cfg["host"]
    port = args.port or int(cfg["port"])
    print(f"lp-discover API on http://{host}:{port}/api/"
          + (f"  (web UI at http://{host}:{port}/)" if args.web else ""), flush=True)
    uvicorn.run(app, host=host, port=port, log_level="warning")


def main(argv=None):
    p = argparse.ArgumentParser(prog="lpdiscover")
    p.add_argument("--config", help="config file (default ~/.config/lp-discover/config.yml)")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("serve")
    s.add_argument("--web", action="store_true", help="also serve the web UI")
    s.add_argument("--host")
    s.add_argument("--port", type=int)
    sc = sub.add_parser("scan")
    sc.add_argument("--full", action="store_true", help="reread every file")
    sc.add_argument("--force", action="store_true",
                    help="drop missing albums even when most or all of the library is missing")
    sub.add_parser("fetch")
    args = p.parse_args(argv)
    if args.cmd is None:               # no command: serve, API only
        args.cmd, args.web, args.host, args.port = "serve", False, None, None
    cfg = cfgmod.load(args.config)
    {"serve": cmd_serve, "scan": cmd_scan, "fetch": cmd_fetch}[args.cmd](cfg, args)


if __name__ == "__main__":
    main()
