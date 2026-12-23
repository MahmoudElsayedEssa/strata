"""What the device and the app are. Reads only: no command here changes the device (FR-S4)."""
import re
import shlex
from dataclasses import dataclass
from typing import List, Optional

from strata.errors import Refused

MIN_API = 26
LAUNCHER_QUERY = "cmd package query-activities --brief -a android.intent.action.MAIN -c android.intent.category.LAUNCHER {}"


SERIAL_COMMAND = "getprop ro.serialno"
_NO_SERIAL = ("", "unknown", "0123456789ABCDEF")  # what a device without a number of its own says


def device_key(serial: str, own: str) -> str:
    """The name of a device in Strata's files (lock, journal, consent): its own number, `ro.serialno`, so that one phone
    is one device over a cable and over the network; the adb serial when it has none that tells it apart."""
    own = (own or "").strip()
    if serial.startswith("emulator-") or own in _NO_SERIAL or own.upper().startswith("EMULATOR") or len(set(own)) == 1:
        return serial
    return own


@dataclass
class DeviceFacts:
    serial: str
    key: str = ""  # see `device_key`; the serial when it is not given
    model: str = ""
    manufacturer: str = ""
    android: str = ""
    api: int = 0
    abi: str = ""
    size: Optional[str] = None
    size_override: Optional[str] = None
    density: Optional[int] = None
    density_override: Optional[int] = None
    battery_level: Optional[int] = None
    battery_temp_c: Optional[float] = None
    emulator: bool = False
    network_adb: bool = False
    telephony: bool = False

    def __post_init__(self):
        self.key = self.key or self.serial


@dataclass
class AppFacts:
    package: str
    version_name: Optional[str]
    version_code: Optional[int]
    debuggable: bool
    launcher: str
    last_update_time: Optional[str] = None  # `lastUpdateTime=` of dumpsys package; says which build a snapshot holds

    @property
    def launch_command(self) -> str:
        return f"am start -W -n {shlex.quote(self.launcher)}"


def _props(text: str) -> dict:
    return dict(re.findall(r"^\[([^\]]+)\]: \[(.*)\]\s*$", text, re.MULTILINE))


def _first(pattern: str, text: str) -> Optional[str]:
    found = re.search(pattern, text)
    return found.group(1) if found else None


def _int(text: Optional[str]) -> Optional[int]:
    return int(text) if text is not None else None


def read_facts(device, serial: str) -> DeviceFacts:
    props = _props(device.shell("getprop"))
    api_text = props.get("ro.build.version.sdk", "")
    if not api_text.isdigit():
        raise Refused(f"The Android API level of {serial} could not be read, so Strata cannot tell whether it is {MIN_API} or higher.")
    api = int(api_text)
    if api < MIN_API:
        raise Refused(f"{serial} runs API level {api}; Strata needs API {MIN_API} (Android 8.0) or higher. Use a newer device or emulator.")
    size, density = device.shell("wm size"), device.shell("wm density")
    battery = device.shell("dumpsys battery")
    temperature = _first(r"(?m)^\s*temperature:\s*(-?\d+)", battery)
    features = device.shell("pm list features")
    return DeviceFacts(
        serial=serial,
        key=device_key(serial, props.get("ro.serialno", "")),
        model=props.get("ro.product.model", ""),
        manufacturer=props.get("ro.product.manufacturer", ""),
        android=props.get("ro.build.version.release", ""),
        api=api,
        abi=props.get("ro.product.cpu.abi", ""),
        size=_first(r"Physical size:\s*(\S+)", size),
        size_override=_first(r"Override size:\s*(\S+)", size),
        density=_int(_first(r"Physical density:\s*(\d+)", density)),
        density_override=_int(_first(r"Override density:\s*(\d+)", density)),
        battery_level=_int(_first(r"(?m)^\s*level:\s*(\d+)", battery)),
        battery_temp_c=int(temperature) / 10 if temperature is not None else None,
        emulator=serial.startswith("emulator-") or props.get("ro.kernel.qemu") == "1"
        or props.get("ro.boot.qemu") == "1" or props.get("ro.hardware") in ("ranchu", "goldfish"),
        network_adb=":" in serial or "._adb-tls-connect." in serial,
        telephony="feature:android.hardware.telephony" in features.split(),
    )


def installed_packages(device) -> List[str]:
    return [line.strip()[len("package:"):] for line in device.shell("pm list packages").splitlines() if line.strip().startswith("package:")]


def choose_package(device, candidates: List[str], chosen: Optional[str] = None) -> str:
    installed = set(installed_packages(device))
    if chosen:
        if chosen not in candidates:
            raise Refused(f"--package {chosen} is not one of the profile's packages: {', '.join(candidates)}. Choose one of those, or add the package name to the profile.")
        if chosen not in installed:
            raise Refused(f"--package {chosen} is not installed on the device. Install that build or choose one of: {', '.join(candidates)}.")
        return chosen
    found = [name for name in candidates if name in installed]
    if not found:
        raise Refused(f"None of the profile's packages is installed: {', '.join(candidates)}. Install a debug build, or add the package name to the profile.")
    if len(found) > 1:
        raise Refused(f"More than one of the profile's packages is installed: {' and '.join(found)}. Choose one with --package <name>.")
    return found[0]


def find_launcher(device, package: str, launcher_activity: Optional[str] = None) -> str:
    if launcher_activity:
        if "leakcanary" in launcher_activity.lower():
            raise Refused(f"The profile's launcher_activity {launcher_activity} is a LeakCanary activity; Strata never opens LeakCanary's launcher. Set it to {package}/.ClassName.")
        if not launcher_activity.startswith(package + "/"):
            raise Refused(f"The profile's launcher_activity {launcher_activity} belongs to another package than {package}. Set it to {package}/.ClassName.")
        return launcher_activity
    text = device.shell(LAUNCHER_QUERY.format(package))
    found = []
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([\w.]+/\S+)\s*", line)
        if match and "leakcanary" not in match.group(1).lower() and match.group(1) not in found:
            found.append(match.group(1))
    if not found:
        raise Refused(f"No launcher activity was found for {package} (LeakCanary's launcher is never used). Set launcher_activity in the profile, as {package}/.ClassName.")
    if len(found) > 1:
        raise Refused(f"{package} has more than one launcher activity: {' and '.join(found)}. Set launcher_activity in the profile to the one to use.")
    return found[0]


def read_app(device, package: str, launcher_activity: Optional[str] = None) -> AppFacts:
    text = device.shell(f"dumpsys package {package}")
    flags = re.search(r"\bpkgFlags=\[([^\]]*)\]", text)
    if not flags:
        raise Refused(f"Whether {package} is a debuggable build could not be read from the device, and Strata only runs on debuggable builds. Check that the package is installed and try again.")
    if "DEBUGGABLE" not in flags.group(1).split():
        raise Refused(f"{package} is not a debuggable build. Strata only runs on debuggable builds; install a debug variant.")
    return AppFacts(
        package=package,
        version_name=_first(r"\bversionName=(\S+)", text),
        version_code=_int(_first(r"\bversionCode=(\d+)", text)),
        debuggable=True,
        launcher=find_launcher(device, package, launcher_activity),
        last_update_time=(_first(r"\blastUpdateTime=(.+)", text) or "").strip() or None,
    )
