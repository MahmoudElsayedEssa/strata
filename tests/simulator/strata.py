"""`python3 -m strata` for the simulated phone: the same program, with the fixed waits for a real one made short."""
import os
import sys

sys.path.insert(0, os.environ.get("STRATA_REPO") or os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from strata import cli, prepare, screens, stress_app, stress_display  # noqa: E402

if not os.environ.get("SIM_COST"):
    prepare.QUIET_S, prepare.READ_STEP_S = 0.3, 0.05  # a slow computer still has the whole time for the first call
    stress_app.SETTLE_S = stress_display.SETTLE_S = 0.02
    stress_app.DEFAULT_WAIT_S = 0.1
    screens.INTERVAL_S = 0.1

sys.exit(cli.main(sys.argv[1:]))
