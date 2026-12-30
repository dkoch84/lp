import argparse
import logging
import os
import sys
import threading
import webbrowser

import yaml
import uvicorn

from lpcore.player import PlayerBackend
from lpcore.library import Library
from lpcore.scrobbler import Scrobbler
from lp.api import create_app
from lp.state import UserState
from lp.launch import resolve_port, lan_ip
from lpcore.vinyl.settings import VinylSettings
from lpcore.paths import data_file
from lp.update import UpdateManager
from lp.looks import Looks
from lp.packs import PackManager

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    # INFO by default (player logs boundary-gap timing etc.); LP_LOG_LEVEL=debug
    # for more. Goes to stderr → the systemd journal on the deploy.
    logging.basicConfig(
        level=os.environ.get('LP_LOG_LEVEL', 'INFO').upper(),
        format='%(asctime)s %(name)s %(levelname)s: %(message)s',
        datefmt='%H:%M:%S')
    # quiet chatty third-party loggers (scrobbler HTTP) — keep the journal lp-focused
    for noisy in ('pylast', 'httpx', 'httpcore'):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    parser = argparse.ArgumentParser(description='lp — album player')
    parser.add_argument('-c', '--config', default='config.yml', help='Path to config file')
    parser.add_argument('--no-display', action='store_true', help='Run without pygame display')
    parser.add_argument('--port', default=None, metavar='PORT',
                        help="Control-server port: a number, or 'random' to pick "
                             "(and remember) a fresh free port. Default: reuse the "
                             "saved port, else random.")
    parser.add_argument('--no-save', action='store_true',
                        help="Don't persist the resolved port to the launch config.")
    parser.add_argument('--open', dest='open', action='store_true', default=None,
                        help='Open the control UI in a browser on launch.')
    parser.add_argument('--no-open', dest='open', action='store_false',
                        help="Don't open a browser on launch.")
    args = parser.parse_args()

    with open(args.config) as f:
        config = yaml.safe_load(f)

    music_path = config.get('music_library_path', '/mnt/share/media/Music')
    api_config = config.get('api', {})
    host = api_config.get('host', '0.0.0.0')

    launch_store = data_file('.lp_launch.json')
    port, source = resolve_port(args.port, launch_store, host=host,
                                save=not args.no_save, config_port=api_config.get('port'))

    static_dir = os.path.join(HERE, 'static')

    url_local = f"http://localhost:{port}"
    ip = lan_ip()
    url_lan = f"http://{ip}:{port}" if ip else None
    print(f"\n  lp control: {url_local}", flush=True)
    if url_lan:
        print(f"  on your network (phone): {url_lan}", flush=True)
    if source in ('saved', 'config'):
        port_note = source            # reused from a previous launch / set in config.yml
    else:
        port_note = f"{source}, {'not saved' if args.no_save else 'saved'}"
    print(f"  port {port} ({port_note})\n", flush=True)

    # Open a browser when launched interactively at a desktop (a tty + a display),
    # unless told otherwise. A headless/kiosk launch (systemd, --no-display) gets
    # no local browser — it's controlled from a phone.
    open_browser = args.open
    if open_browser is None:
        open_browser = (not args.no_display) and sys.stdout.isatty()
    if open_browser:
        webbrowser.open(url_local)

    player = PlayerBackend(audio_output=config.get('audio_output', 'alsa'))
    library = Library(music_path)
    lastfm_config = config.get('lastfm', {})
    scrobbler = Scrobbler(player, lastfm_config)
    state_path = data_file('.lp_state.json')
    state = UserState(state_path)
    # The audio output picked in the web UI; one that is unplugged right now
    # is skipped by the player until it is back.
    if state.get_audio_device():
        player.set_output_device(state.get_audio_device())
    # Shared vinyl display config: the web API mutates it, the display reads it.
    # Looks keeps it in step with the saved global look and the playing
    # album's own look, and persists every edit.
    settings = VinylSettings()
    looks = Looks(data_file('.lp_looks.json'), settings, player)
    # Self-update: only active on a release install (~/lp/current -> releases/<tag>);
    # a git checkout reports itself unmanaged and the web UI hides the controls.
    updates = UpdateManager(config.get('updates', {}), player)
    updates.start()
    packs = PackManager(updates.updater, updates.managed, looks, state)

    if args.no_display:
        app = create_app(player, library, static_dir, scrobbler, state=state,
                         settings=settings, updates=updates, looks=looks, packs=packs,
                         audio_labels=config.get('audio_labels'))
        uvicorn.run(app, host=host, port=port, log_level="info")
    else:
        from lp.display import Display
        display = Display(config, player, port, settings=settings)
        app = create_app(player, library, static_dir, scrobbler, display, state,
                         settings=settings, updates=updates, looks=looks, packs=packs,
                         audio_labels=config.get('audio_labels'))
        api_thread = threading.Thread(
            target=uvicorn.run,
            args=(app,),
            kwargs={"host": host, "port": port, "log_level": "warning"},
            daemon=True,
        )
        api_thread.start()
        try:
            display.run()
        except KeyboardInterrupt:
            pass
        finally:
            player.shutdown()


if __name__ == '__main__':
    main()
