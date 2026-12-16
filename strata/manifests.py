"""Writes `tests/<tN>/manifest.json` for every test of a run, from the hooks and the event stream (FR-F6, FR-K5).

`ManifestWriter` is both a hook part (`test_started`, `opened`, `test_ended`) and a recorder listener (`__call__`).
The file layout and the atomic write are `manifest.Manifest`'s.
"""
import re

from . import ready
from .manifest import Manifest

_SIZE = re.compile(r"(\d+)x(\d+)")


def manifest_app(app):
    """The app fields of a manifest; the build type is `debug` because Strata runs only debuggable builds."""
    return {"package": getattr(app, "package", None), "versionName": getattr(app, "version_name", None),
            "versionCode": getattr(app, "version_code", None), "buildType": "debug",
            "installTime": getattr(app, "last_update_time", None)}


def manifest_device(facts, environment):
    """The device fields: size and density as the app sees them (an override wins), then the environment read."""
    size = _SIZE.fullmatch(getattr(facts, "size_override", None) or getattr(facts, "size", None) or "")
    environment = environment or {}
    device = {"model": getattr(facts, "model", None) or None, "android": getattr(facts, "android", None) or None,
              "widthPx": int(size.group(1)) if size else None, "heightPx": int(size.group(2)) if size else None,
              "density": getattr(facts, "density_override", None) or getattr(facts, "density", None)}
    for key in ("rotation", "fontScale", "darkMode", "language", "navigation"):
        device[key] = environment.get(key)
    return device


def _backend(backend):
    """`{"class", "evidence"}` from that dict or from a `backend.Backend`."""
    if isinstance(backend, dict) or backend is None:
        return backend or {}
    return {"class": backend.cls, "evidence": [{"host": host, "kind": kind} for host, kind in backend.evidence]}


class ManifestWriter:
    def __init__(self, app, backend, facts, environment, profile):
        self.app = manifest_app(app)
        self.backend = _backend(backend)
        self.device = manifest_device(facts, environment)
        self.emulator = bool(getattr(facts, "emulator", False))
        self.profile = profile or {}
        self.snapshot = None       # the snapshot loaded after a logout; later tests start from it
        self.manifests = {}        # test id -> Manifest
        self._stressors = {}       # test id -> stressors counted so far
        self._opened = set()       # tests whose first opened screen was recorded
        self._reported = set()     # tests whose failed write was already raised
        self._last_stressor = {}   # test id -> (burst, name) of the last one counted
        self._started = 0

    # -- hooks ----------------------------------------------------------------------------------

    def test_started(self, test, folder):
        screen = test.get("screen") or {}
        manifest = Manifest(folder, app=self.app, backend=self.backend, device=self.device,
                            start={"cold": self._started == 0, "snapshot": self.snapshot, "loggedIn": None,
                                   "screen": {"id": screen.get("id"), "confirmed": None}},
                            recipe=test.get("recipe"), seed=test.get("seed"))
        self._started += 1
        self.manifests[test["id"]] = manifest
        self._stressors[test["id"]] = 0
        self._check(test["id"], manifest.write(), manifest)

    def opened(self, test_id, opened):
        manifest = self.manifests.get(test_id)
        if manifest is None or test_id in self._opened:
            return
        self._opened.add(test_id)
        logged_in = not ready.on_login_screen(getattr(opened, "activity", None), self.profile)
        self._check(test_id, manifest.set_start(loggedIn=logged_in, screen={"confirmed": getattr(opened, "state", None)}),
                    manifest)

    def test_ended(self, result):
        if result.get("signal") == "logged-out" and self.profile.get("snapshot") and self.emulator:
            self.snapshot = self.profile["snapshot"]

    # -- listener -------------------------------------------------------------------------------

    def __call__(self, record):
        test_id = record.get("test")
        manifest = self.manifests.get(test_id)
        if manifest is None:
            return
        kind = record.get("type")
        if kind == "burst":
            written = manifest.add_burst(record.get("burst"), record.get("seed"), record.get("eventsFile"),
                                         record.get("injected"))
        elif kind == "stressor":
            key = (record.get("burst"), record.get("name"))
            if self._last_stressor.get(test_id) == key and str(record.get("detail") or "").startswith("undo:"):
                return  # the note of a failed undo repeats the stressor; counting it would replay it twice
            self._last_stressor[test_id] = key
            self._stressors[test_id] += 1
            written = manifest.add_stressor(self._stressors[test_id], record.get("burst"), record.get("name"),
                                            record.get("values"), record.get("effect"))
        elif kind == "recovery":
            written = manifest.add_recovery(record.get("burst"), record.get("detail"))
        elif kind == "test-ended":
            written = manifest.end(record.get("state"), record.get("reason"))
        else:
            return
        self._check(test_id, written, manifest)

    def _check(self, test_id, written, manifest):
        """A failed write is raised once per test (the recorder makes it one strata-error); the next write retries."""
        if not written and test_id not in self._reported:
            self._reported.add(test_id)
            raise OSError(manifest.error)
