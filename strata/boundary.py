"""Checks at a burst boundary: did the input escape, is the app still on its screen (FR-I4, FR-S9, FR-SC7, FR-SC8, FR-D9).

Nothing here runs while Monkey runs. "In front" means the package that owns the front activity, never a name prefix.
"""
from strata import captures, ready, screens
from strata.adb import DeviceTimeout

BACK_COMMAND = "input keyevent KEYCODE_BACK"


def _listed(names, activity):
    return any(captures._matches(name, activity, None) for name in names or [])


class Boundary:
    def __init__(self, device, journal, profile, package, policy, entry, stay, guard, marker_every=5):
        self.device = device
        self.journal = journal
        self.profile = profile or {}
        self.package = package
        self.policy = policy
        self.entry = entry
        self.stay = stay
        self.guard = guard
        self.marker_every = max(1, int(marker_every))

    def rebaseline(self):
        """After a stressor changed a setting on purpose (and after its undo)."""
        self.guard.baseline()

    def _expected(self, front):
        wanted = [self.entry.get("expectedActivity")] + list(self.entry.get("alsoActivities") or [])
        return _listed([w for w in wanted if w], front)

    def _marker(self, result):
        try:
            seen, reason = screens.check_marker(self.device, self.journal, self.entry, self.package, self.policy)
        except DeviceTimeout as error:
            result["notes"].append(f"The marker check could not read the device ({error}).")
            return
        if seen is None:
            return
        result["markerChecked"] = True
        if seen is False:
            result["reopen"] = True

    def _leave(self, result):
        """Back, then the front once more: still blocked, unreadable or no longer the app asks for a reopen."""
        try:
            self.device.shell(BACK_COMMAND)
        except DeviceTimeout as error:
            result["notes"].append(f"Back could not be sent ({error}).")
            result["reopen"] = True
            return
        result["back"] = True
        try:
            package, front = screens._front(self.device)
        except DeviceTimeout as error:
            result["notes"].append(f"The front activity after Back could not be read ({error}).")
            result["reopen"] = True
            return
        if package != self.package or _listed(self.profile.get("blocked_screens"), front):
            result["reopen"] = True

    def check(self, n):
        result = {"front": None, "reopen": False, "signal": None, "back": False, "blocked": None,
                  "escapes": [], "markerChecked": False, "notes": []}
        try:
            result["escapes"] = self.guard.check()
        except DeviceTimeout as error:
            result["notes"].append(f"The input guard could not read the device ({error}).")
        result["notes"] += self.guard.take_notes()
        try:
            package, front = screens._front(self.device)
        except DeviceTimeout as error:
            package, front = None, None
            result["notes"].append(f"The front activity could not be read ({error}).")
        result["front"] = front

        if ready.on_login_screen(front, self.profile):
            result["signal"] = "logged-out"
            return result
        if package != self.package:
            try:
                locked = ready.screen_locked(self.device)
            except DeviceTimeout as error:
                locked = True  # fail closed, like ready.screen_locked; 5g waits for the unlock
                result["notes"].append(f"The lock state could not be read ({error}), so the screen counts as locked.")
            if locked:
                result["signal"] = "locked"
            else:
                result["reopen"] = True
            return result
        if _listed(self.profile.get("blocked_screens"), front):
            result["blocked"] = front
            self._leave(result)
        if self.stay and self.entry.get("expectedActivity"):
            if not self._expected(front):
                result["reopen"] = True
            elif self.entry.get("confirm") == "marker" and n % self.marker_every == 0:
                self._marker(result)
        return result
