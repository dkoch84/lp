"""A status line in the service's log every few minutes, for whatever
watches the log: one logfmt line (key=value) with the counts and which
pipelines are failing, and a line whenever a pipeline starts or stops
failing. No line for a while means the service is down or stuck.

    status ok=1 scan_age_s=3600 albums=760 ... degraded=scout
    pipeline_error stage=scout error="listens: HTTP 0"
    pipeline_recovered stage=scout

A pipeline is failing when a whole step of it fails (the listens sync, a
round that ended in an exception, a round in which every outside album
failed), not when one album or one lookup does: those are only in
/api/status's last_error."""

import sys
import threading
import time

INTERVAL = 300


def _value(v):
    s = str(v)
    if all(c.isalnum() or c in "._:/,-" for c in s):    # empty too: key=
        return s
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def logfmt(event, **fields):
    return " ".join([event] + [f"{k}={_value(v)}" for k, v in fields.items()])


def failing(status):
    """{stage: error} for the pipelines failing now."""
    out = {}
    if (status.get("scan") or {}).get("error"):
        out["scan"] = status["scan"]["error"]
    mb = status.get("musicbrainz") or {}
    if mb.get("failing"):
        out["musicbrainz"] = mb["failing"]
    for stage in ("scout", "vibe"):
        if (status.get(stage) or {}).get("failing"):
            out[stage] = status[stage]["failing"]
    return out


def status_line(status, now=None):
    now = time.time() if now is None else now
    scanned = status.get("scanned_at") or 0
    vibe = status.get("vibe") or {}
    fields = {"ok": 1,
              "scan_age_s": int(now - scanned) if scanned else -1}
    for k in ("albums", "tracks", "artists", "credits", "people", "described"):
        fields[k] = status.get(k, 0)
    if vibe:
        fields.update(vibe_library=vibe.get("library", 0), vibe_outside=vibe.get("outside", 0),
                      vibe_today=vibe.get("today", 0), vibe_cap=vibe.get("daily", 0))
    fields["degraded"] = ",".join(sorted(failing(status)))
    return logfmt("status", **fields)


class Heartbeat:
    """Logs status_line every INTERVAL seconds, and pipeline_error /
    pipeline_recovered as soon as it notices a change."""

    def __init__(self, get_status, interval=INTERVAL, out=None, check=30):
        self.get_status = get_status
        self.interval = interval
        self.check = check
        self.out = out or sys.stderr
        self._failing = {}
        self._last_line = None
        self._stop = threading.Event()

    def _print(self, line):
        print(line, file=self.out, flush=True)

    def tick(self, now=None):
        now = time.time() if now is None else now
        try:
            status = self.get_status()
        except Exception as e:      # say so, and the missing ok=1 line tells the rest
            self._print(logfmt("status_failed", error=repr(e)))
            return
        now_failing = failing(status)
        for stage, err in now_failing.items():
            if self._failing.get(stage) != err:
                self._print(logfmt("pipeline_error", stage=stage, error=err))
        for stage in self._failing:
            if stage not in now_failing:
                self._print(logfmt("pipeline_recovered", stage=stage))
        self._failing = now_failing
        if self._last_line is None or now - self._last_line >= self.interval:
            self._print(status_line(status, now))
            self._last_line = now

    def start(self):
        def loop():
            while not self._stop.is_set():
                self.tick()
                self._stop.wait(self.check)
        threading.Thread(target=loop, name="heartbeat", daemon=True).start()

    def stop(self):
        self._stop.set()
