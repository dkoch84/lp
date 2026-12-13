"""Shared test setup: where temp files go, and the browser fixture.

Temp files: every test writes its scratch files under .test-tmp/ in the repo
(gitignored), never the system /tmp. On machines where /tmp is a tmpfs with
per-user quotas, a full run (Chrome profiles, rendered frames, pytest's
tmp_path) used to exhaust the quota and break unrelated programs. Setting
TMPDIR here, before any test imports tempfile, covers tempfile.mkdtemp(),
Chrome (which reads TMPDIR) and pytest's tmp_path alike.

Browser: launching is shared because "which Chromium" differs per machine and
getting it wrong is silent: a fixture that insists on channel="chrome" SKIPS on
a box with only Playwright's bundled browser, so the browser tests quietly do
not run and the suite still reports green.
"""
import os
import re
import tempfile

import pytest

TEST_TMP = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        ".test-tmp")
os.makedirs(TEST_TMP, exist_ok=True)
os.environ["TMPDIR"] = TEST_TMP
tempfile.tempdir = TEST_TMP


def pytest_configure(config):
    # tmp_path / tmp_path_factory: under .test-tmp/pytest unless the run named
    # its own --basetemp. pytest clears this folder at the start of each run.
    if not config.option.basetemp:
        config.option.basetemp = os.path.join(TEST_TMP, "pytest")
    config.addinivalue_line("markers", "deck: tests lp-deck (the desktop Qt player)")
    config.addinivalue_line("markers", "studio: tests lp-studio (the vinyl authoring tool)")
    config.addinivalue_line("markers", "discover: tests lp-discover (library credits and discovery)")


# Which app a test file covers, from what it imports, so the Makefile can run
# each app's tests on their own (make test-kiosk / test-deck / test-studio) and
# a new file sorts itself. Files that import neither test the kiosk (lp) or the
# shared lpcore, and run under test-kiosk.
_APP_IMPORT = {
    "deck": re.compile(r"^\s*(from|import)\s+lpdeck\b", re.M),
    "studio": re.compile(r"^\s*(from|import)\s+lpstudio\b", re.M),
    "discover": re.compile(r"^\s*(from|import)\s+lpdiscover\b", re.M),
}
_marks_by_file = {}


def _marks_for(path):
    if path not in _marks_by_file:
        with open(path, encoding="utf-8") as f:
            text = f.read()
        _marks_by_file[path] = [m for m, rx in _APP_IMPORT.items() if rx.search(text)]
    return _marks_by_file[path]


def pytest_collection_modifyitems(items):
    for item in items:
        for mark in _marks_for(str(item.path)):
            item.add_marker(getattr(pytest.mark, mark))


@pytest.fixture(scope="session")
def chromium():
    """A launched Chromium, preferring the system Chrome.

    The system Chrome is first so the tests exercise the browser the kiosk is
    actually driven from; the bundled build is the fallback so a machine without
    Chrome still runs them. Skips only when neither exists, and says which.
    """
    api = pytest.importorskip(
        "playwright.sync_api",
        reason="playwright not installed (requirements-dev.txt)")

    with api.sync_playwright() as p:
        problems = []
        for label, kwargs in (("system Chrome", {"channel": "chrome"}),
                              ("bundled Chromium", {})):
            try:
                browser = p.chromium.launch(**kwargs)
            except Exception as e:
                problems.append(f"{label}: {str(e).splitlines()[0]}")
                continue
            yield browser
            browser.close()
            return
        pytest.skip("no usable browser (" + "; ".join(problems) + ")")
