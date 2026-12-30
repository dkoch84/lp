"""Browser tests for the vinyl page's packs: remove one, see its styles go,
install it, see them come back. Skips without playwright and a browser.

    .venv/bin/python -m pytest tests/test_web_packs.py
"""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

pytest.importorskip("playwright.sync_api", reason="playwright not installed (requirements-dev.txt)")

from lp.api import create_app
from test_packs import ROOT, home, kiosk  # noqa: F401 (fixtures)
from test_api_play import _Library, _Player
from test_web_looks import _free_port


@pytest.fixture
def page(chromium, kiosk):  # noqa: F811
    import uvicorn
    _client, manager, looks, state = kiosk
    state.set_vinyl_favorite('nebula-teal-marble', True)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        create_app(_Player(), _Library(), os.path.join(ROOT, 'static'), state=state, looks=looks,
                   packs=manager), host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    ctx = chromium.new_context(viewport={"width": 420, "height": 860}, is_mobile=True, has_touch=True)
    p = ctx.new_page()
    p.errors = []
    p.on("pageerror", lambda e: p.errors.append(str(e)))
    p.goto(f"http://127.0.0.1:{port}/vinyl.html", wait_until="networkidle")
    yield p
    ctx.close()
    server.should_exit = True


def _headings(page):
    return page.locator("#style-root h2").all_text_contents()


def test_remove_and_install_a_pack(page):
    assert _headings(page) == ["Basic", "Colored", "Marbles"]
    page.click("#packs-root summary")
    marbles = page.locator('[data-pack="marbles"]')
    assert "1 starred style" in marbles.inner_text()

    asked = []
    page.once("dialog", lambda d: (asked.append(d.message), d.dismiss()))
    marbles.get_by_role("button").click()
    assert "black vinyl" in asked[0]
    assert _headings(page) == ["Basic", "Colored", "Marbles"], "saying no changes nothing"

    page.once("dialog", lambda d: d.accept())
    marbles.get_by_role("button").click()
    page.wait_for_selector('#style-root:not(:has(h2:text-is("Marbles")))')
    assert _headings(page) == ["Basic", "Colored"]
    assert page.locator("#packs-root details").evaluate("d => d.open"), "it stays open"

    page.locator('[data-pack="mandelbrot"]').get_by_role("button").click()
    page.wait_for_selector('#style-root h2:text-is("Mandelbrot")')
    assert page.locator('[data-pack="mandelbrot"] button').inner_text() == "Remove"
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.errors == []
