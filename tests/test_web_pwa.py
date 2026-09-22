"""Browser test for the PWA service worker and the caching around it.

What can break silently here is only visible in a real browser: the service
worker answering /api/* (freezing the live UI), or the first load after an
update pairing the new index.html with the previous release's app.js. The
second one happened: static files went out without Cache-Control, so Chrome
cached app.js heuristically for days, and a cache-first service worker would
have added a stale load of its own on top.

So this serves a COPY of static/ with its files backdated (a release from
`git archive` carries its commit's mtimes, which is what makes the heuristic
bite), fakes a release by rewriting index.html and app.js, and checks the very
next load runs both. It also takes the server down to check the offline shell.

Requirements as for the other browser tests: see the `chromium` fixture in
conftest.py; without a browser the module skips.

    .venv/bin/python -m pytest tests/test_web_pwa.py
"""
import contextlib
import os
import shutil
import socket
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

playwright_api = pytest.importorskip(
    "playwright.sync_api", reason="playwright not installed (requirements-dev.txt)")

from lp.api import create_app

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


class _Library:
    albums_by_path = {}

    def get_artists(self):
        return []


class _Player:
    def get_status(self):
        return {"playing": False}


def _free_port():
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def served(chromium, tmp_path):
    """A server over a backdated copy of static/, and a page it controls."""
    import uvicorn

    static_dir = tmp_path / "static"
    shutil.copytree(STATIC, static_dir)
    two_weeks_ago = time.time() - 14 * 86400
    for dirpath, _, files in os.walk(static_dir):
        for name in files:
            os.utime(os.path.join(dirpath, name), (two_weeks_ago, two_weeks_ago))

    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        create_app(_Player(), _Library(), str(static_dir)),
        host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        pytest.skip("test server did not start")

    ctx = chromium.new_context(viewport={"width": 412, "height": 900})
    page = ctx.new_page()
    base = f"http://127.0.0.1:{port}"
    page.goto(base + "/", wait_until="networkidle")
    page.evaluate("navigator.serviceWorker.ready")
    # The first load installs the worker; from the second it controls the page.
    page.reload(wait_until="networkidle")
    assert page.evaluate("!!navigator.serviceWorker.controller")

    yield page, base, static_dir, server, thread
    ctx.close()
    server.should_exit = True
    thread.join(timeout=5)


def test_the_service_worker_never_answers_the_api(served):
    page, _, _, _, _ = served
    responses = []
    page.on("response", lambda r: responses.append(r))
    page.reload(wait_until="networkidle")

    api = [r for r in responses if "/api/" in r.url]
    assert api, "the page should have called the API"
    assert not [r.url for r in api if r.from_service_worker]
    # ...while the shell does go through it, so the check above means something.
    assert any(r.url.endswith("/app.js") and r.from_service_worker for r in responses)


def test_the_first_load_after_a_release_runs_the_new_release(served):
    page, _, static_dir, _, _ = served
    index = static_dir / "index.html"
    index.write_text(index.read_text().replace(
        "<title>lp</title>", '<title>lp</title><meta name="release" content="next">'))
    with open(static_dir / "app.js", "a") as f:
        f.write("\nwindow.__release = 'next';\n")

    page.reload(wait_until="networkidle")
    html = page.evaluate("document.querySelector('meta[name=release]')?.content")
    js = page.evaluate("window.__release")
    assert (html, js) == ("next", "next"), "index.html and app.js came from different releases"


def test_offline_it_falls_back_to_the_cached_shell(served):
    page, base, _, server, thread = served
    server.should_exit = True
    thread.join(timeout=5)

    # A URL never cached still gets the shell, with its script.
    page.goto(base + "/?artist=Nobody", wait_until="load")
    assert page.title() == "lp"
    assert page.evaluate("typeof pollStatus") == "function"
