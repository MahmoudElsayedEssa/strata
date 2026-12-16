class Refused(Exception):
    """A refusal: Strata will not run until the person fixes what the message names (FR-R8)."""

    exit_code = 2
