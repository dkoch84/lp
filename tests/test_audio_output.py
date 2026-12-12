"""Tests for choosing the kiosk's audio output (HDMI, optical, ...).

GET /api/settings/audio lists the player's outputs with friendly names from
config.yml's audio_labels; POST switches the player and saves the choice in
the user state, so the next start uses it. POST .../outputs switches an output
on or off: off ones stay out of the switcher, and the one playing and the last
one on cannot go off. The speaker button in the header opens a sheet with
both, and shows whenever more than one output is connected.

    .venv/bin/python -m pytest tests/test_audio_output.py
"""
import contextlib
import json
import os
import socket
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lp.api import create_app
from lp.state import UserState

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")
HDMI = "alsa_output.platform-sound.stereo-fallback"
OPTICAL = "alsa_output.usb-Generic_USB_SPDIF_Adapter-00.analog-stereo"
LABELS = {HDMI: "HDMI"}


class _Library:
    albums_by_path = {}

    def get_artists(self):
        return []

    def get_artist(self, name):
        return None

    def get_album_by_path(self, path):
        return None


class _Player:
    def __init__(self, devices):
        self.devices = devices
        self.output_device = None

    def on(self, event, cb):
        pass

    def output_devices(self):
        return list(self.devices)

    def set_output_device(self, device_id):
        self.output_device = device_id or None

    def get_status(self):
        return {"playing": False, "artist": None, "album": None, "track_title": None,
                "track_number": 0, "total_tracks": 0, "date": None, "progress": {}}


TWO = [(HDMI, "Built-in Audio Stereo"), (OPTICAL, "USB SPDIF Adapter Analog Stereo")]


@pytest.fixture
def setup(tmp_path):
    player = _Player(TWO)
    state = UserState(str(tmp_path / "state.json"))
    client = TestClient(create_app(player, _Library(), str(tmp_path / "no-static"),
                                   state=state, audio_labels=LABELS))
    return client, player, state, tmp_path


def test_lists_outputs_with_labels_and_none_chosen(setup):
    client, *_ = setup
    r = client.get("/api/settings/audio").json()
    assert r["device"] == ""
    assert r["connected"] is True
    assert r["outputs"] == [
        {"id": HDMI, "label": "HDMI", "enabled": True},
        {"id": OPTICAL, "label": "USB SPDIF Adapter Analog Stereo", "enabled": True}]


def test_choosing_switches_the_player_and_is_saved(setup):
    client, player, state, tmp_path = setup
    r = client.post("/api/settings/audio", json={"device": OPTICAL}).json()
    assert r["device"] == OPTICAL
    assert player.output_device == OPTICAL
    assert state.get_audio_device() == OPTICAL
    saved = json.load(open(tmp_path / "state.json"))
    assert saved["audio_device"] == OPTICAL
    assert UserState(str(tmp_path / "state.json")).get_audio_device() == OPTICAL

    client.post("/api/settings/audio", json={"device": ""})
    assert player.output_device is None
    assert UserState(str(tmp_path / "state.json")).get_audio_device() is None


def test_an_unknown_output_is_refused(setup):
    client, player, state, _ = setup
    r = client.post("/api/settings/audio", json={"device": "no-such-sink"})
    assert r.status_code == 400
    assert player.output_device is None
    assert state.get_audio_device() is None


def test_switching_an_output_off_and_on(setup):
    client, player, state, tmp_path = setup
    r = client.post("/api/settings/audio/outputs", json={"id": HDMI, "enabled": False})
    assert r.status_code == 200
    assert [o["enabled"] for o in r.json()["outputs"]] == [False, True]
    assert UserState(str(tmp_path / "state.json")).get_audio_disabled() == {HDMI}

    # an output that is off cannot be picked
    r = client.post("/api/settings/audio", json={"device": HDMI})
    assert r.status_code == 400
    assert player.output_device is None

    client.post("/api/settings/audio/outputs", json={"id": HDMI, "enabled": True})
    assert client.post("/api/settings/audio", json={"device": HDMI}).status_code == 200
    assert UserState(str(tmp_path / "state.json")).get_audio_disabled() == set()


def test_the_output_playing_cannot_go_off(setup):
    client, player, state, _ = setup
    client.post("/api/settings/audio", json={"device": OPTICAL})
    r = client.post("/api/settings/audio/outputs", json={"id": OPTICAL, "enabled": False})
    assert r.status_code == 400
    assert "playing" in r.json()["detail"]
    assert state.get_audio_disabled() == set()


def test_the_last_output_on_cannot_go_off(setup):
    client, *_ = setup
    assert client.post("/api/settings/audio/outputs",
                       json={"id": HDMI, "enabled": False}).status_code == 200
    r = client.post("/api/settings/audio/outputs", json={"id": OPTICAL, "enabled": False})
    assert r.status_code == 400
    assert "at least one" in r.json()["detail"]


def test_an_unplugged_choice_is_reported_not_connected(setup):
    client, player, *_ = setup
    client.post("/api/settings/audio", json={"device": OPTICAL})
    player.devices = TWO[:1]          # the adapter is pulled out
    r = client.get("/api/settings/audio").json()
    assert r["device"] == OPTICAL
    assert r["connected"] is False
    assert [o["id"] for o in r["outputs"]] == [HDMI]


def test_a_state_file_without_the_key_still_loads(tmp_path):
    path = tmp_path / "state.json"
    path.write_text(json.dumps({"favorites": ["Sunn O)))"], "recent_albums": []}))
    s = UserState(str(path))
    assert s.get_audio_device() is None
    assert s.get_audio_disabled() == set()
    assert s.favorites == {"Sunn O)))"}


# --- the sheet, in a real browser ---

def _free_port():
    with contextlib.closing(socket.socket()) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="module")
def ui(request, tmp_path_factory):
    # Skips without playwright and a browser, but only these tests: the API
    # tests above still run.
    pytest.importorskip("playwright.sync_api",
                        reason="playwright not installed (requirements-dev.txt)")
    chromium = request.getfixturevalue("chromium")
    import uvicorn

    player = _Player(TWO)
    port = _free_port()
    server = uvicorn.Server(uvicorn.Config(
        create_app(player, _Library(), STATIC, audio_labels=LABELS,
                   state=UserState(str(tmp_path_factory.mktemp("audio") / "state.json"))),
        host="127.0.0.1", port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        pytest.skip("test server did not start")

    ctx = chromium.new_context(viewport={"width": 420, "height": 860},
                               is_mobile=True, has_touch=True, device_scale_factor=2)
    page = ctx.new_page()
    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
    yield page, player
    ctx.close()
    server.should_exit = True


def _open(page):
    page.wait_for_selector("#audio-btn:not(.hidden)", timeout=10000)
    page.locator("#audio-btn").tap()
    page.wait_for_selector("#audio-sheet:not(.hidden) #audio-sheet-list button")


def _close(page):
    page.locator("#audio-sheet-close").tap()
    assert page.locator("#audio-sheet.hidden").count() == 1


def test_the_sheet_switches_and_marks_the_output_in_use(ui):
    page, player = ui
    _open(page)
    buttons = page.locator("#audio-sheet-list button")
    assert buttons.all_inner_texts() == ["HDMI", "USB SPDIF Adapter Analog Stereo"]
    assert page.locator("#audio-sheet-list button.active").count() == 0

    buttons.nth(1).tap()
    page.wait_for_selector("#audio-sheet-list button.active")
    assert player.output_device == OPTICAL
    assert page.locator("#audio-sheet-list button.active").inner_text().startswith("USB SPDIF")
    # the output playing cannot be switched off
    assert page.locator(f'.audio-switch[data-device="{OPTICAL}"]').is_disabled()
    _close(page)


def test_an_output_switched_off_leaves_the_switcher(ui):
    page, player = ui
    _open(page)
    hdmi = page.locator(f'.audio-switch[data-device="{HDMI}"]')
    assert hdmi.get_attribute("aria-checked") == "true"
    hdmi.tap()
    page.wait_for_selector(f'.audio-switch[data-device="{HDMI}"][aria-checked="false"]')
    assert page.locator("#audio-sheet-list button").all_inner_texts() == [
        "USB SPDIF Adapter Analog Stereo"]
    # still listed below, so it can come back; the button stays too
    assert page.locator("#audio-outputs li").count() == 2
    assert page.locator("#audio-btn:not(.hidden)").count() == 1

    page.locator(f'.audio-switch[data-device="{HDMI}"]').tap()
    page.wait_for_selector(f'.audio-switch[data-device="{HDMI}"][aria-checked="true"]')
    assert page.locator("#audio-sheet-list button").count() == 2
    _close(page)


def test_with_one_output_there_is_no_button(ui):
    page, player = ui
    player.devices = TWO[:1]
    try:
        page.evaluate("loadAudio()")
        page.wait_for_timeout(300)
        assert page.locator("#audio-btn.hidden").count() == 1
    finally:
        player.devices = TWO
        page.evaluate("loadAudio()")
