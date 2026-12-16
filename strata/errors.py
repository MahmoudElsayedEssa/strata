class Refused(Exception):
    """A refusal: Strata will not run until the person fixes what the message names (FR-R8)."""

    exit_code = 2


class NotRestored(Refused):
    """Changes from an earlier run are still on the device and could not be put back (FR-S5, FR-R8)."""

    exit_code = 4
