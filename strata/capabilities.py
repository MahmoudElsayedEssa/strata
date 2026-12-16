"""What the device can do: which stressors to skip and why (FR-D5, FR-S6)."""
from typing import List, Optional, Tuple

from strata.device import MIN_API

# name, min_api (default MIN_API, 26), emulator_only (default False).
STRESSORS = [
    {"name": "rotation", "min_api": 26},
    {"name": "large_screen", "min_api": 26},
    {"name": "process_death", "min_api": 26},
    {"name": "dont_keep_activities", "min_api": 26},
    {"name": "background", "min_api": 26},
    {"name": "dark_mode", "min_api": 29},
    {"name": "font_size", "min_api": 26},
    {"name": "offline", "min_api": 26},
    {"name": "permission_revoke", "min_api": 26},
    {"name": "slow_network", "min_api": 26, "emulator_only": True},
]


def offline_method(facts) -> Optional[str]:
    if facts.emulator:
        return "emulator"
    if facts.network_adb:
        return "data_only" if facts.telephony else None
    return "wifi_and_data"


def skipped(stressors: List[dict], facts) -> List[Tuple[str, str]]:
    result = []
    for stressor in stressors:
        name = stressor["name"]
        if stressor.get("emulator_only") and not facts.emulator:
            result.append((name, "works only on an emulator; this device is a real phone"))
        elif stressor.get("min_api", MIN_API) > facts.api:
            result.append((name, f"needs Android API {stressor.get('min_api', MIN_API)}; this device runs API {facts.api}"))
        elif name == "offline" and offline_method(facts) is None:
            result.append((name, "connected over network adb with no mobile data: turning Wi-Fi off would cut Strata off"))
    return result
