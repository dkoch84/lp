"""Browser tests for the tiles-per-row setting.

One setting for every tile grid, kept per device, with one value for narrow
screens (under 700px: a phone held upright) and one for wide. Auto is the
original layout, as many 320px tiles as fit.

    .venv/bin/python -m pytest tests/test_web_per_row.py
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

pytest.importorskip("playwright.sync_api",
                    reason="playwright not installed (requirements-dev.txt)")

import test_web_routing as _routing

# The routing tests' server and per-test page (a fresh context, mobile size).
browser_ctx = _routing.browser_ctx
page = _routing.page


def _open(page, path="/"):
    page.goto(page.base + path, wait_until="networkidle")
    page.wait_for_timeout(300)


def _per_row(page, selector):
    """How many tiles share the first row of the grid."""
    tops = page.evaluate(
        """sel => [...document.querySelectorAll(sel)].map(t =>
               Math.round(t.getBoundingClientRect().top))""", selector)
    return tops.count(tops[0])


def _choose(page, value):
    page.select_option("#per-row", value)
    page.wait_for_timeout(150)


def test_auto_is_the_old_layout_one_per_row_on_a_phone(page):
    _open(page)
    assert page.input_value("#per-row") == "auto"
    assert _per_row(page, "#artist-grid .artist-tile") == 1


def test_choosing_three_applies_to_artists_and_albums(page):
    _open(page)
    _choose(page, "3")
    assert _per_row(page, "#artist-grid .artist-tile") == 3
    page.locator(".artist-tile", has_text="Pallbearer").first.click()
    page.wait_for_timeout(400)
    assert _per_row(page, "#album-grid .album-tile") == 2      # only two albums
    columns = page.evaluate("getComputedStyle(document.querySelector('#album-grid'))"
                            ".gridTemplateColumns.split(' ').length")
    assert columns == 3


def test_narrow_and_wide_screens_keep_their_own_value(page):
    _open(page)
    _choose(page, "2")
    page.set_viewport_size({"width": 1400, "height": 900})
    page.wait_for_timeout(200)
    assert page.input_value("#per-row") == "auto"               # wide has its own
    _choose(page, "6")
    assert _per_row(page, "#artist-grid .artist-tile") == 6
    page.set_viewport_size({"width": 420, "height": 860})       # back upright
    page.wait_for_timeout(200)
    assert page.input_value("#per-row") == "2"
    assert _per_row(page, "#artist-grid .artist-tile") == 2


def test_the_choice_survives_a_reload(page):
    _open(page)
    _choose(page, "4")
    page.reload(wait_until="networkidle")
    page.wait_for_timeout(300)
    assert page.input_value("#per-row") == "4"
    assert _per_row(page, "#artist-grid .artist-tile") == 4


def test_back_to_auto(page):
    _open(page)
    _choose(page, "3")
    _choose(page, "auto")
    assert _per_row(page, "#artist-grid .artist-tile") == 1
