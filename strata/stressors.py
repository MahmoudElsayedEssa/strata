"""Every stressor in one table (spec 5.5): what applies it, which devices can (FR-D5) and what it changes (FR-S14).

A new stressor is one entry here; recipes, the dry run, the consent question, the engine and the page read this table.
Its key is the name a recipe uses. In an entry:
- `pick(rng, facts)` draws the values, `apply(session, values)` applies them and says what they did (never raises for a
  device problem), `undo(session, values)` takes it back after the next burst (else the journal does, after the test);
- `display`: it may change where input can go on the screen, so the area is read again;
- `changes`: the setting it changes, in the words of the consent question (None: it changes none);
- `min_api`: the first Android API level that has it.
"""
from strata.device import MIN_API
from strata.stress_app import background, dont_keep_activities, offline, offline_method, permission_revoke, process_death
from strata.stress_display import dark_mode, font_size, large_screen, rotation

STRESSORS = {
    "rotation": {**rotation, "display": True, "changes": "auto-rotate and rotation"},
    "large_screen": {**large_screen, "display": True, "changes": "screen size and density"},
    "process_death": process_death,
    "dont_keep_activities": {**dont_keep_activities, "changes": "don't keep activities"},
    "background": background,
    "dark_mode": {**dark_mode, "min_api": 29, "changes": "dark mode"},
    "font_size": {**font_size, "changes": "font scale"},
    "offline": {**offline, "changes": "Wi-Fi and mobile data"},
    "permission_revoke": {**permission_revoke, "changes": "app permissions"},
}


def skipped(facts, stressors=None):
    """`[(name, reason)]` of the stressors this device cannot do (FR-D5, FR-S6)."""
    result = []
    for name, stressor in (STRESSORS if stressors is None else stressors).items():
        if stressor.get("min_api", MIN_API) > facts.api:
            result.append((name, f"needs Android API {stressor.get('min_api', MIN_API)}; this device runs API {facts.api}"))
        elif name == "offline" and offline_method(facts) is None:
            result.append((name, "connected over network adb with no mobile data: turning Wi-Fi off would cut Strata off"))
    return result
