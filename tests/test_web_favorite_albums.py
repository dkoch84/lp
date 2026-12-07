"""Browser tests for favorite albums in the web UI.

Albums carry the star (on each tile of an artist's albums); artists do not.
The sort menu's Favorites shows the starred albums in place of the artist
grid, where a cover plays the album and the star takes it off the list.

    .venv/bin/python -m pytest tests/test_web_favorite_albums.py
"""
import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

pytest.importorskip("playwright.sync_api",
                    reason="playwright not installed (requirements-dev.txt)")

from lp.api import create_app
from lp.state import UserState
from test_web_routing import _Display, _Library, _Player, _free_port


@pytest.fixture
def page(chromium, tmp_path):
    import uvicorn

    state = UserState(str(tmp_path / "state.json"))
    static_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        create_app(_Player(), _Library(), static_dir, display=_Display(), state=state),
        host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        pytest.skip("test server did not start")

    ctx = chromium.new_context(viewport={"width": 420, "height": 860},
                               is_mobile=True, has_touch=True)
    pg = ctx.new_page()
    pg.on("dialog", lambda d: d.dismiss())
    pg.base = f"http://127.0.0.1:{port}"
    pg.state = state
    yield pg
    ctx.close()
    server.should_exit = True


def _open(page, path="/"):
    page.goto(page.base + path, wait_until="networkidle")
    page.wait_for_timeout(300)


def _starred(page):
    return [(e["artist"], e["folder"]) for e in page.state.get_favorite_albums()]


def _show_favorites(page):
    page.select_option("#sort", "favorites")
    page.wait_for_timeout(300)


def _star_on(page, title):
    tile = page.locator("#album-grid .album-tile", has_text=title).first
    return tile.locator(".fav-btn")


def test_artist_tiles_have_no_star(page):
    _open(page)
    assert page.locator("#artist-grid .artist-tile").count() > 0
    assert page.locator("#artist-grid .fav-btn").count() == 0


def test_starring_an_album_from_its_artist(page):
    _open(page, "/?artist=Pallbearer")
    star = _star_on(page, "Heartless")
    assert star.get_attribute("aria-pressed") == "false"
    star.click()
    page.wait_for_timeout(300)
    assert _starred(page) == [("Pallbearer", "Heartless")]
    assert _star_on(page, "Heartless").get_attribute("aria-pressed") == "true"
    # the star is not a play button
    assert page.locator("#play-sheet:not(.hidden)").count() == 0


def test_the_favorites_view_lists_starred_albums_only(page):
    page.state.set_album_favorite("Pallbearer", "Heartless", True)
    page.state.set_album_favorite("Sunn O)))", "Monoliths", True)
    _open(page)
    _show_favorites(page)
    titles = page.locator("#artist-grid .album-title").all_inner_texts()
    assert titles == ["Heartless", "Monoliths"]
    assert page.locator("#artist-grid .artist-tile").count() == 0
    assert page.locator("#recent-section:not(.hidden)").count() == 0


def test_the_search_box_filters_favorites_by_artist(page):
    page.state.set_album_favorite("Pallbearer", "Heartless", True)
    page.state.set_album_favorite("Sunn O)))", "Monoliths", True)
    _open(page)
    _show_favorites(page)
    page.fill("#search", "sunn")
    page.wait_for_timeout(200)
    assert page.locator("#artist-grid .album-title").all_inner_texts() == ["Monoliths"]


def test_unstarring_in_the_favorites_view_removes_it(page):
    page.state.set_album_favorite("Pallbearer", "Heartless", True)
    _open(page)
    _show_favorites(page)
    page.locator("#artist-grid .fav-btn").first.click()
    page.wait_for_timeout(300)
    assert _starred(page) == []
    assert page.locator("#artist-grid .album-tile").count() == 0
    assert page.locator("#artist-grid .grid-empty").count() == 1


def test_the_favorites_view_is_remembered_across_a_reload(page):
    page.state.set_album_favorite("Pallbearer", "Heartless", True)
    _open(page)
    _show_favorites(page)
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(300)
    assert page.input_value("#sort") == "favorites"
    assert page.locator("#artist-grid .album-title").all_inner_texts() == ["Heartless"]


def test_a_favorite_cover_plays_and_its_caption_opens_the_tracks(page):
    page.state.set_album_favorite("Pallbearer", "Heartless", True)
    _open(page)
    _show_favorites(page)
    page.locator("#artist-grid .album-caption").first.click()
    page.wait_for_timeout(500)
    assert page.locator("#track-sheet:not(.hidden)").count() == 1
    assert "artist=Pallbearer" in page.url


# --- rearranging favorites by hand ----------------------------------------

THREE = [("Pallbearer", "Heartless"), ("Sunn O)))", "Monoliths"),
         ("Pallbearer", "Forgotten Days")]


def _favorites_shown(page):
    return page.locator("#artist-grid .album-title").all_inner_texts()


def _three_favorites(page):
    for artist, folder in THREE:
        page.state.set_album_favorite(artist, folder, True)
    _open(page)
    _show_favorites(page)
    assert _favorites_shown(page) == ["Heartless", "Monoliths", "Forgotten Days"]


def test_favorites_show_in_the_order_starred(page):
    _three_favorites(page)


def test_dragging_a_favorite_reorders_them(page):
    page.set_viewport_size({"width": 1200, "height": 900})   # all three in view
    _three_favorites(page)
    grip = page.locator("#artist-grid .fav-drag").nth(2).bounding_box()
    first = page.locator("#artist-grid .album-tile").nth(0).bounding_box()
    page.mouse.move(grip["x"] + 10, grip["y"] + 10)
    page.mouse.down()
    page.mouse.move(first["x"] + 10, first["y"] + first["height"] / 2, steps=10)
    page.mouse.up()
    page.wait_for_timeout(400)
    assert _starred(page) == [THREE[2], THREE[0], THREE[1]]
    assert _favorites_shown(page) == ["Forgotten Days", "Heartless", "Monoliths"]
    assert page.locator("#play-sheet:not(.hidden)").count() == 0   # no play on drop


def test_a_finger_drag_scrolls_to_reach_the_top(page):
    """On a phone the tiles are one per row and tall: dragging the last one to
    the top needs the view to scroll while the finger rests at the top edge."""
    _three_favorites(page)
    grip = page.locator("#artist-grid .fav-drag").nth(2)
    grip.scroll_into_view_if_needed()
    box = grip.bounding_box()
    top = page.evaluate("document.querySelector('#content').getBoundingClientRect().top")
    x, y0, y1 = box["x"] + 10, box["y"] + 10, top + 10

    cdp = page.context.new_cdp_session(page)

    def touch(kind, y):
        points = [] if kind == "touchEnd" else [{"x": x, "y": y}]
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", y0)
    for i in range(1, 11):
        touch("touchMove", y0 + (y1 - y0) * i / 10)
        page.wait_for_timeout(20)
    for _ in range(40):                      # hold at the top edge: it scrolls
        touch("touchMove", y1)
        page.wait_for_timeout(50)
    touch("touchEnd", y1)
    page.wait_for_timeout(500)
    assert _starred(page)[0] == THREE[2]


def test_arrow_keys_on_a_grip_move_a_favorite(page):
    _three_favorites(page)
    page.locator("#artist-grid .fav-drag").nth(0).focus()
    page.keyboard.press("ArrowDown")
    page.wait_for_timeout(400)
    assert _favorites_shown(page) == ["Monoliths", "Heartless", "Forgotten Days"]
    page.keyboard.press("ArrowDown")                 # focus followed the tile
    page.wait_for_timeout(400)
    assert _favorites_shown(page) == ["Monoliths", "Forgotten Days", "Heartless"]
    page.keyboard.press("ArrowDown")                 # already last: nothing
    page.wait_for_timeout(300)
    assert _starred(page) == [THREE[1], THREE[2], THREE[0]]


def test_tapping_the_grip_does_not_play(page):
    _three_favorites(page)
    page.locator("#artist-grid .fav-drag").nth(0).click()
    page.wait_for_timeout(300)
    assert page.locator("#play-sheet:not(.hidden)").count() == 0
    assert _starred(page) == THREE
