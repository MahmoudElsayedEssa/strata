import os
import re


class DeviceTrouble(Exception):
    """adb, the connection or the device: nothing Strata did wrong, and nothing it can go on with."""


class Refused(Exception):
    """A refusal: Strata will not run until the person fixes what the message names (FR-R8)."""

    exit_code = 2


class NotRestored(Refused):
    """Changes from an earlier run are still on the device and could not be put back (FR-S5, FR-R8)."""

    exit_code = 4


def home_as_tilde(text, home=None, os_name=os.name):
    """The home folder shown as `~`, only where it is a whole path start (a shareable report keeps these lines).

    On Windows the folder also shows doubled backslashes (an `OSError` text) and forward slashes, in any case, and
    after the long-path prefix `\\\\?\\`."""
    if home is None:
        home = os.path.expanduser("~")
    home = home.rstrip("/\\")
    if len(home) <= 1 or re.fullmatch(r"[A-Za-z]:", home):  # a drive root would match every path on that drive
        return text
    forms = [home]
    if os_name == "nt":
        forms += [home.replace("\\", "\\\\"), home.replace("\\", "/")]
    forms = sorted(set(forms), key=len, reverse=True)
    start = r"(?<![\w.~/\\-])"
    if os_name == "nt":
        start = r"(?:" + start + r"|(?<=\\\\\?\\))"
    pattern = start + r"(?:" + "|".join(re.escape(form) for form in forms) + r")(?![\w-])(?!\.\w)"
    return re.sub(pattern, "~", text, flags=re.IGNORECASE if os_name == "nt" else 0)


def said(error):
    """What an error says, never raising, the home folder shown as `~` (the text of an error may hold a path)."""
    try:
        return home_as_tilde(str(error))
    except Exception:
        return "<unprintable>"
