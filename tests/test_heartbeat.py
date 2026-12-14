"""lp-discover's status lines in its log (lpdiscover/heartbeat.py)."""
import io

from lpdiscover import heartbeat


def status(**over):
    s = {"albums": 500, "tracks": 5000, "artists": 150, "credits": 20000, "people": 1500,
         "described": 1200, "scanned_at": 1000.0, "scan": {"running": False, "error": None},
         "musicbrainz": {"failing": None, "last_error": "one release: HTTP 404"},
         "scout": {"failing": None, "last_error": None},
         "vibe": {"failing": None, "library": 500, "outside": 300, "today": 12, "daily": 400}}
    s.update(over)
    return s


def parse(line):
    event, *rest = line.split(" ")
    return event, dict(p.split("=", 1) for p in rest)


def test_the_status_line_is_logfmt_with_ages_counts_and_nothing_degraded():
    event, f = parse(heartbeat.status_line(status(), now=4600.0))
    assert event == "status"
    assert f["ok"] == "1" and f["scan_age_s"] == "3600"
    assert f["albums"] == "500" and f["vibe_outside"] == "300" and f["vibe_cap"] == "400"
    # one release's 404 is only a last_error: the pipeline is not failing
    assert f["degraded"] == ""


def test_failing_pipelines_are_listed_and_errors_quoted():
    s = status(scout={"failing": "listens: RuntimeError('listens: HTTP 0')"},
               scan={"error": "OSError()"})
    assert heartbeat.status_line(s, now=2000.0).endswith("degraded=scan,scout")
    assert heartbeat.logfmt("pipeline_error", stage="scout", error='say "hi" now') == \
        'pipeline_error stage=scout error="say \\"hi\\" now"'


def test_errors_and_recoveries_are_logged_once_and_status_every_interval():
    out = io.StringIO()
    current = {"s": status()}
    hb = heartbeat.Heartbeat(lambda: current["s"], interval=300, out=out)
    hb.tick(now=0)
    current["s"] = status(scout={"failing": "listens: HTTP 0"})
    hb.tick(now=30)
    hb.tick(now=60)
    current["s"] = status()
    hb.tick(now=300)
    lines = out.getvalue().splitlines()
    assert [ln.split(" ")[0] for ln in lines] == \
        ["status", "pipeline_error", "pipeline_recovered", "status"]
    assert lines[1] == 'pipeline_error stage=scout error="listens: HTTP 0"'


def test_a_broken_status_is_said_and_gives_no_ok_line():
    out = io.StringIO()

    def broken():
        raise RuntimeError("database is locked")
    heartbeat.Heartbeat(broken, out=out).tick(now=0)
    assert out.getvalue().startswith("status_failed error=")
