"""Browser tests for editing the album queue from the web UI.

With a record on, the play sheet offers "Play next" (first in line) and, once
something is already lined up, "Add to queue" (last in line). The Up next
sheet reorders by dragging a row's handle, or with the arrow keys on it.

    .venv/bin/python -m pytest tests/test_web_queue_reorder.py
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
from test_web_routing import ALBUM_PATHS, _Display, _Library, _Player, _free_port


class _PlayingPlayer(_Player):
    """Something is always on, so taps go through the play sheet."""

    def get_status(self):
        s = super().get_status()
        s.update(playing=True, artist="Sunn O)))", album="Monoliths",
                 track_title="Hunting & Gathering", track_number=1, total_tracks=4)
        return s


@pytest.fixture
def page(chromium):
    import uvicorn

    static_dir = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
    port = _free_port()
    app = create_app(_PlayingPlayer(), _Library(), static_dir, display=_Display())
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port,
                                           log_level="error"))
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
    pg.request_ctx = ctx.request
    yield pg
    ctx.close()
    server.should_exit = True


def _queue(page):
    return [a["name"] for a in page.request_ctx.get(page.base + "/api/queue").json()]


def _enqueue(page, artist, name):
    page.request_ctx.post(page.base + "/api/queue",
                          data={"path": ALBUM_PATHS[(artist, name)]})


def _open_sheet(page):
    page.goto(page.base + "/", wait_until="networkidle")
    page.locator("#np-queue").click()              # waits for the footer to show it
    page.wait_for_timeout(300)


def _rows(page):
    return page.locator("#queue-sheet-list .queue-name").all_inner_texts()


def _tap_album(page, name):
    page.goto(page.base + "/?artist=Pallbearer", wait_until="networkidle")
    page.wait_for_function("typeof lastStatus !== 'undefined' && lastStatus && lastStatus.playing")
    page.locator(".album-tile", has_text=name).locator(".album-cover, .album-cover-placeholder").first.click()
    page.wait_for_timeout(300)


def test_play_sheet_hides_add_to_queue_when_nothing_is_queued(page):
    _tap_album(page, "Heartless")
    assert page.locator("#play-sheet-next:not(.hidden)").count() == 1
    assert page.locator("#play-sheet-end:not(.hidden)").count() == 0


def test_play_next_jumps_the_line_and_add_to_queue_goes_last(page):
    _enqueue(page, "Sunn O)))", "Monoliths")
    _tap_album(page, "Heartless")
    page.locator("#play-sheet-next").click()
    page.wait_for_timeout(300)
    assert _queue(page) == ["Heartless", "Monoliths"]

    _tap_album(page, "Forgotten Days")
    page.locator("#play-sheet-end").click()
    page.wait_for_timeout(300)
    assert _queue(page) == ["Heartless", "Monoliths", "Forgotten Days"]


def test_dragging_a_row_reorders_the_queue(page):
    for artist, name in [("Pallbearer", "Heartless"), ("Sunn O)))", "Monoliths"),
                         ("Pallbearer", "Forgotten Days")]:
        _enqueue(page, artist, name)
    _open_sheet(page)
    assert [r.split()[0] for r in _rows(page)] == ["Heartless", "Monoliths", "Forgotten"]

    handle = page.locator("#queue-sheet-list .queue-handle").nth(2)
    target = page.locator("#queue-sheet-list li").nth(0).bounding_box()
    box = handle.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] / 2, target["y"] + 4, steps=8)
    page.mouse.up()
    page.wait_for_timeout(500)

    assert _queue(page) == ["Forgotten Days", "Heartless", "Monoliths"]
    assert _rows(page)[0].startswith("Forgotten Days")
    numbers = page.locator("#queue-sheet-list .track-sheet-no").all_inner_texts()
    assert numbers == ["1", "2", "3"]


def test_arrow_keys_on_a_handle_move_it_one_place(page):
    _enqueue(page, "Pallbearer", "Heartless")
    _enqueue(page, "Sunn O)))", "Monoliths")
    _open_sheet(page)
    page.locator("#queue-sheet-list .queue-handle").nth(0).focus()
    page.keyboard.press("ArrowDown")
    page.wait_for_timeout(400)
    assert _queue(page) == ["Monoliths", "Heartless"]
    page.keyboard.press("ArrowUp")                 # focus followed the row
    page.wait_for_timeout(400)
    assert _queue(page) == ["Heartless", "Monoliths"]


def test_dropping_a_row_where_it_was_changes_nothing(page):
    _enqueue(page, "Pallbearer", "Heartless")
    _enqueue(page, "Sunn O)))", "Monoliths")
    _open_sheet(page)
    box = page.locator("#queue-sheet-list .queue-handle").nth(0).bounding_box()
    page.mouse.move(box["x"] + 5, box["y"] + 5)
    page.mouse.down()
    page.mouse.move(box["x"] + 5, box["y"] + 8, steps=3)
    page.mouse.up()
    page.wait_for_timeout(400)
    assert _queue(page) == ["Heartless", "Monoliths"]


def test_dragging_with_a_finger_reorders_the_queue(page):
    """The phone is what this is for: real touch events, not a mouse."""
    for artist, name in [("Pallbearer", "Heartless"), ("Sunn O)))", "Monoliths"),
                         ("Pallbearer", "Forgotten Days")]:
        _enqueue(page, artist, name)
    _open_sheet(page)
    box = page.locator("#queue-sheet-list .queue-handle").nth(0).bounding_box()
    last = page.locator("#queue-sheet-list li").nth(2).bounding_box()
    x = box["x"] + box["width"] / 2
    y0 = box["y"] + box["height"] / 2
    y1 = last["y"] + last["height"] - 4

    cdp = page.context.new_cdp_session(page)

    def touch(kind, y):
        points = [] if kind == "touchEnd" else [{"x": x, "y": y}]
        cdp.send("Input.dispatchTouchEvent", {"type": kind, "touchPoints": points})

    touch("touchStart", y0)
    for i in range(1, 11):
        touch("touchMove", y0 + (y1 - y0) * i / 10)
        page.wait_for_timeout(20)
    touch("touchEnd", y1)
    page.wait_for_timeout(500)

    assert _queue(page) == ["Monoliths", "Forgotten Days", "Heartless"]
