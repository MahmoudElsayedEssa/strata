"""Display stressors: rotation, large screen, dark mode, font size (FR-ST0, ST1, ST2, ST6, ST7).

Every change goes through the journal; every effect is read back from the app's own window configuration.
"""
import math
import re
from typing import Optional

from strata.adb import DeviceError

SETTLE_S = 1.0
LATE_S, LATE_TRIES = 0.5, 10  # an app that draws itself again has no window for a moment (seen on a Xiaomi)
CONFIG_COMMAND = ("dumpsys window windows | grep -A80 'Window{{.* {package}/' "
                  "| grep -m6 -E 'mFrame=|Configuration|mAttrs'")
# Android 10 and later: a person switched the theme of an automatic mode by hand, until its next change
OVERRIDE_COMMAND = "dumpsys uimode | grep -m1 -o 'mOverrideOn/Off=[a-z/]*'"
UNREADABLE = "could not read the app's configuration"
DEFAULT_SHORT_SIDE_PX = 1080  # only when the device facts have no size
FONT_SCALES = (1.3, 1.5, 2.0)
ROTATIONS = (90, 180, 270)
FONT_SCALE_RANGE = (0.5, 4.0)   # replayed values outside this are refused, not sent to the device
DENSITY_RANGE = (80, 1000)
NIGHT_WORDS = ("toggle", "yes", "no")
NO_CONFIG = {"fontScale": None, "widthDp": None, "heightDp": None, "orientation": None, "night": None,
             "rotation": None}


def _find(pattern: str, text: str, kind=str):
    found = re.search(pattern, text)
    return kind(found.group(1)) if found else None


def parse_config(text: str) -> dict:
    """The app window's configuration from `CONFIG_COMMAND` output; all None when none is found."""
    found = (re.search(r"mLastReportedConfiguration=\{[^\n]*", text)
             or re.search(r"Configuration=\{[^\n]*", text))
    if not found:
        return dict(NO_CONFIG)
    line = found.group(0)
    return {"fontScale": _find(r"=\{(\d+(?:\.\d+)?)\s", line, float),
            "widthDp": _find(r"\bw(\d+)dp", line, int),
            "heightDp": _find(r"\bh(\d+)dp", line, int),
            "orientation": _find(r"\b(land|port)\b", line),
            "night": re.search(r"(?<![?\w])night\b", line) is not None,
            "rotation": _find(r"mRotation=ROTATION_(\d+)", line, int)}


def _read_config(session) -> dict:
    return parse_config(session.device.shell(CONFIG_COMMAND.format(package=session.app.package)))


def _result(name, label, values, effect, detail="", reopen=False):
    return {"name": name, "label": label, "values": values, "effect": effect, "detail": detail,
            "reopen": reopen, "killed": False}


def _settle(session) -> dict:
    session.sleep(SETTLE_S)
    config = _read_config(session)
    for _ in range(LATE_TRIES):
        if config != NO_CONFIG:
            break
        session.sleep(LATE_S)
        config = _read_config(session)
    return config


def _guarded(name, label, values, run):
    """Run one stressor; a device problem is a failed result, never an exception (FR-K3)."""
    try:
        return run()
    except Exception as error:  # DeviceTimeout or anything else from the device
        return _result(name, label, values, "failed", f"{type(error).__name__}: {error}")


def _invalid(name, label, values, why):
    """A replayed value that makes no sense: failed before any device command."""
    return _result(name, label, values, "failed", f"replayed value refused: {why}")


def _whole(value) -> Optional[int]:
    """A replayed whole number (rotation, density): an int, or a string of 1 to 6 digits; anything else None.

    The digit cap keeps `int()` from raising on a huge string (FR-K3).
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return int(value) if isinstance(value, str) and re.fullmatch(r"[0-9]{1,6}", value) else None


def _number(value) -> Optional[float]:
    """A replayed font scale: a JSON number only, never a string (a recorded scale is a number, so "1.3" is refused).

    The range is checked before `float()`, so a huge whole number is refused, not an OverflowError (FR-K3).
    """
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not isinstance(value, float) and not -1e6 < value < 1e6:
        return None
    return float(value) if math.isfinite(value) else None


def _rotation_pick(rng, facts):
    return {"rotation": rng.choice(ROTATIONS)}


def _rotation_apply(session, values):
    degrees = _whole(values.get("rotation"))
    if degrees not in ROTATIONS:
        return _invalid("rotation", f"rotation {values.get('rotation')}", dict(values),
                        f"rotation {values.get('rotation')!r} is not one of {ROTATIONS}")
    label = f"rotation {degrees}"

    def run():
        before = _read_config(session)["rotation"]
        if before is None:  # the app's start is unknown: a later reading would prove nothing
            return _result("rotation", label, {"rotation": degrees}, "failed", UNREADABLE)
        session.journal.change_setting("system", "accelerometer_rotation", 0)
        session.journal.change_setting("system", "user_rotation", degrees // 90)
        after = _settle(session)["rotation"]
        if after is None:
            return _result("rotation", label, {"rotation": degrees}, "failed", UNREADABLE)
        turned = after != before
        return _result("rotation", label, {"rotation": degrees}, "applied" if turned else "no-effect",
                       f"the app is at {after} degrees" if turned else f"the app stayed at {after} degrees")
    return _guarded("rotation", label, {"rotation": degrees}, run)


def _short_side(facts) -> int:
    size = facts.size_override or facts.size
    sides = re.findall(r"\d+", size or "")
    return min(int(s) for s in sides[:2]) if len(sides) >= 2 else DEFAULT_SHORT_SIDE_PX


def _large_pick(rng, facts):
    density = _short_side(facts) * 160 // 720  # a window of 720dp on the short side
    return {"density": min(max(density, DENSITY_RANGE[0]), DENSITY_RANGE[1])}


def _density_back(answer):
    """The command that undoes a change of the density, from what `wm density` said before it."""
    if "Physical density" not in answer:
        raise DeviceError("wm density answered %r, which is no density" % answer[:200])
    override = _find(r"Override density:\s*(\d+)", answer)
    return f"wm density {override}" if override else "wm density reset"


def _large_apply(session, values):
    density = _whole(values.get("density"))
    if density is None or not DENSITY_RANGE[0] <= density <= DENSITY_RANGE[1]:
        return _invalid("large_screen", f"large screen {values.get('density')} dpi", dict(values),
                        f"density {values.get('density')!r} is not a whole number from {DENSITY_RANGE[0]} to {DENSITY_RANGE[1]}")
    label = f"large screen {density} dpi"
    kept = {"density": density}

    def run():
        session.journal.change("wm density", read="wm density", apply=f"wm density {density}", restore=_density_back)
        width = _settle(session)["widthDp"]
        if width is None:
            return _result("large_screen", label, kept, "failed", UNREADABLE)
        wide = width >= 600
        return _result("large_screen", label, kept, "applied" if wide else "no-effect", f"the window is {width}dp wide")
    return _guarded("large_screen", label, kept, run)


def _dark_pick(rng, facts):
    return {"night": "toggle"}


def _dark_apply(session, values):
    wanted = values.get("night", "toggle")
    label = f"dark mode {wanted}"
    if wanted not in NIGHT_WORDS:  # the word goes into a shell command
        return _invalid("dark_mode", label, dict(values), f"night {wanted!r} is not one of {NIGHT_WORDS}")

    def run():
        read = session.device.shell("cmd uimode night")
        word = _find(r"Night mode:\s*(\w+)", read)
        if word is None:
            return _result("dark_mode", label, dict(values), "failed", "could not read the night mode")
        if word not in ("yes", "no") and "true" in session.device.shell(OVERRIDE_COMMAND):
            return _result("dark_mode", label, dict(values), "no-effect",
                           f"left alone: the theme was switched by hand while it is on {word}, and adb cannot bring that back")
        target = ("no" if word == "yes" else "yes") if wanted == "toggle" else wanted
        kept = {"night": target}
        session.journal.change("uimode night", read="cmd uimode night", apply=f"cmd uimode night {target}",
                               restore=f"cmd uimode night {word}")
        night = _settle(session)["night"]
        if night is None:
            return _result("dark_mode", f"dark mode {target}", kept, "failed", UNREADABLE)
        took = night == (target == "yes")
        return _result("dark_mode", f"dark mode {target}", kept, "applied" if took else "no-effect",
                       f"the app reports night {'on' if night else 'off'}")
    return _guarded("dark_mode", label, dict(values), run)


def _font_pick(rng, facts):
    return {"fontScale": rng.choice(FONT_SCALES)}


def _font_apply(session, values):
    scale = _number(values.get("fontScale"))
    if scale is None or not FONT_SCALE_RANGE[0] <= scale <= FONT_SCALE_RANGE[1]:
        return _invalid("font_size", f"font {values.get('fontScale')}", dict(values),
                        f"font scale {values.get('fontScale')!r} is not a number from {FONT_SCALE_RANGE[0]} to {FONT_SCALE_RANGE[1]}")
    label = f"font {scale}"
    kept = {"fontScale": scale}

    def run():
        session.journal.change_setting("system", "font_scale", scale)
        seen: Optional[float] = _settle(session)["fontScale"]
        if seen is None:
            return _result("font_size", label, kept, "failed", UNREADABLE)
        took = seen == scale
        return _result("font_size", label, kept, "applied" if took else "no-effect", f"the app reports font {seen}")
    return _guarded("font_size", label, kept, run)


rotation = {"pick": _rotation_pick, "apply": _rotation_apply}
large_screen = {"pick": _large_pick, "apply": _large_apply}
dark_mode = {"pick": _dark_pick, "apply": _dark_apply}
font_size = {"pick": _font_pick, "apply": _font_apply}
