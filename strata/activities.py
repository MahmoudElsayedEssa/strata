"""The names of activities. Android, a catalogue and a profile write one in several ways: `pkg/.a.Cls`, `pkg/pkg.a.Cls`,
`pkg.a.Cls`, `.a.Cls` or `Cls`. Every list of screens (blocked, login, no capture, expected) is matched here."""


def full(activity, package=""):
    """The full class name, the key of a screen: two classes with one simple name in two packages stay two screens. `package`
    is whose `.a.Cls` it is when the name does not say; None or blank gives ""."""
    name = str(activity or "").strip()
    if "/" in name:
        package, name = name.split("/", 1)
    return package + name if name.startswith(".") else name


def simple(activity):
    """`Cls`: the name for people."""
    return full(activity).rsplit(".", 1)[-1]


def listed(names, activity):
    """True when a name of the list is this activity: its full name, or the end of it after a dot."""
    shown = full(activity)
    wanted = [full(name).lstrip(".") for name in names or ()]
    return any(want and (shown == want or shown.endswith("." + want)) for want in wanted)
