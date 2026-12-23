"""Why Strata stopped the input of a burst: the kind decides what happens next, the text is for people."""
from typing import NamedTuple

LEFT_APP = "left-app"          # another app is in front
LEFT_SCREEN = "left-screen"    # another screen of the app, in a test that stays on one
BLOCKED = "blocked"            # a screen of the profile's `blocked_screens`
LOGIN = "login"
BACKEND = "backend"            # the app called a host that is not a test host
UNREADABLE = "unreadable"      # the screen in front or the log cannot be read: no input goes where nobody looks
STUCK = "stuck"                # a followed screen could not be left, or the front did not keep still


class Cut(NamedTuple):
    kind: str
    text: str
    activity: str = ""


def left_app(package, activity):
    return Cut(LEFT_APP, "input left the app: %s/%s came to the front" % (package, activity), activity)


def left_screen(activity):
    return Cut(LEFT_SCREEN, "input left the tested screen: %s is in front" % activity, activity)


def blocked(activity, opened=False):
    """`opened`: the log said so while Monkey ran; else it was seen in front."""
    return Cut(BLOCKED, "blocked screen %s %s" % (activity, "opened" if opened else "is in front"), activity)


def login(activity):
    return Cut(LOGIN, "login screen %s is in front" % activity, activity)
