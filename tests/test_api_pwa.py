"""Tests for the PWA surface served out of static/.

The point: an installable PWA needs three things reachable and well-typed:
a linked manifest with the right content-type and icons, a registered service
worker, and the icon PNGs the manifest names. StaticFiles derives content-type
from `mimetypes`, which doesn't know `.webmanifest`; create_app registers it,
and these pin that down so a MIME regression can't quietly break install.

The app is mounted over the REAL static/ dir (not a tmp fixture): these assets
are committed and ship via git archive, so testing the real files is the point.
No headless browser here: tests/test_web_pwa.py drives the service worker
in Chrome, and installability itself is a manual Lighthouse check.

    .venv/bin/python -m pytest tests/test_api_pwa.py
"""
import json
import os
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from lp.api import create_app

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(REPO, "static")


class _Player:
    def get_status(self):
        return {"playing": False}


class _Library:
    albums_by_path = {}


@pytest.fixture
def client():
    app = create_app(_Player(), _Library(), STATIC)
    return TestClient(app)


def test_manifest_is_served_with_the_right_content_type(client):
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200
    # Not application/octet-stream: browsers may reject the manifest otherwise.
    assert r.headers["content-type"].startswith("application/manifest+json")


def test_manifest_has_the_installability_fields(client):
    manifest = json.loads(client.get("/manifest.webmanifest").text)
    assert manifest["name"]
    assert manifest["start_url"] == "/"
    assert manifest["display"] == "standalone"

    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert "192x192" in sizes, "PWA needs a 192px icon"
    assert "512x512" in sizes, "PWA needs a 512px icon"
    assert any(icon.get("purpose") == "maskable" for icon in manifest["icons"])

    # Every icon the manifest names must actually be served.
    for icon in manifest["icons"]:
        got = client.get(icon["src"])
        assert got.status_code == 200, f"missing icon {icon['src']}"
        assert got.headers["content-type"] == "image/png"


def test_service_worker_is_served_as_javascript(client):
    r = client.get("/sw.js")
    assert r.status_code == 200
    assert "javascript" in r.headers["content-type"]


def test_service_worker_never_caches_the_api(client):
    """The one rule that must not break: caching /api/* freezes the live UI."""
    body = client.get("/sw.js").text
    assert "/api/" in body, "sw.js should mention /api/ to bypass it"


def test_index_links_the_manifest_and_theme_color(client):
    html = client.get("/").text
    assert 'rel="manifest"' in html
    assert 'name="theme-color"' in html
    assert 'rel="apple-touch-icon"' in html


def test_index_has_viewport_fit_cover(client):
    """Standalone mode on notched phones needs viewport-fit=cover for edge-to-edge."""
    html = client.get("/").text
    assert "viewport-fit=cover" in html


def test_apple_touch_icon_is_served(client):
    """The iOS icon referenced in <head> must actually exist."""
    r = client.get("/icons/apple-touch-icon.png")
    assert r.status_code == 200
    assert r.headers["content-type"] == "image/png"


def test_service_worker_registers_from_root_scope(client):
    """SW is registered at /sw.js so its scope is '/' and it controls all navigations."""
    html = client.get("/").text
    # app.js appended at the bottom; the script tag brings it in.
    assert "/sw.js" in html or "sw.js" in client.get("/app.js").text


def test_manifest_theme_color_matches_dark_shell(client):
    """theme_color and background_color should be the dark #111 matching style.css."""
    manifest = json.loads(client.get("/manifest.webmanifest").text)
    assert manifest.get("theme_color") == "#111111"
    assert manifest.get("background_color") == "#111111"


def test_service_worker_precaches_key_shell_assets(client):
    """sw.js must reference the main shell files it precaches on install."""
    body = client.get("/sw.js").text
    for asset in ("/index.html", "/style.css", "/app.js", "/manifest.webmanifest"):
        assert asset in body, f"sw.js should precache {asset}"


def test_static_files_are_revalidated_on_every_use(client):
    """Without Cache-Control the browser caches static files heuristically off
    Last-Modified, so after an update it can keep running the old app.js."""
    for path in ("/", "/app.js", "/style.css", "/sw.js", "/manifest.webmanifest"):
        r = client.get(path)
        assert r.headers.get("cache-control") == "no-cache", path
        # The 304 a revalidation gets must say the same, or the browser keeps
        # whatever caching policy it last had.
        again = client.get(path, headers={"If-None-Match": r.headers["etag"]})
        assert again.status_code == 304, path
        assert again.headers.get("cache-control") == "no-cache", path
