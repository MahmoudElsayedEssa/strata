import argparse
import json
import sys

from strata import __version__
from strata.errors import Refused
from strata import profile as profiles


def parser():
    p = argparse.ArgumentParser(prog="strata", description="Stress-test an Android app on a connected device.")
    p.add_argument("--version", action="version", version=f"strata {__version__}")
    sub = p.add_subparsers(dest="command")
    screens = sub.add_parser("screens", help="List and search the screens of a profile's catalogue.")
    screens.add_argument("search", nargs="?", default="", help="Text to find in a screen's id, name or keywords.")
    screens.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    screens.add_argument("--json", action="store_true", help="Print JSON.")
    return p


def _utf8_output():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure") and (stream.encoding or "").lower().replace("-", "") != "utf8":
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass  # a stream that cannot change keeps its encoding; never stop for that


def run_screens(args):
    profile = profiles.load_profile(args.profile or profiles.default_profile_name())
    found = profiles.search(profiles.load_catalogue(profile), args.search)
    if args.json:
        print(json.dumps({"schema": profiles.SCHEMA, "screens": found}, indent=2))
        return 0
    for screen in found:
        line = f"{screen['id']}\t{screen['name']}\t{screen['open']['kind']}"
        if screen.get("expectedActivity"):
            line += "\t" + screen["expectedActivity"]
        print(line)
    print(f"{len(found)} screen(s) in profile {profile['name']}.")
    return 0


def main(argv):
    _utf8_output()
    args = parser().parse_args(argv)
    try:
        if args.command == "screens":
            return run_screens(args)
    except Refused as refusal:
        print(f"strata: {refusal}", file=sys.stderr)
        return refusal.exit_code
    return 0
