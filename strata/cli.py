import argparse
import json
import sys

from strata import __version__
from strata.errors import Refused
from strata import build_profile
from strata import profile as profiles


def parser():
    p = argparse.ArgumentParser(prog="strata", description="Stress-test an Android app on a connected device.")
    p.add_argument("--version", action="version", version=f"strata {__version__}")
    sub = p.add_subparsers(dest="command")
    screens = sub.add_parser("screens", help="List and search the screens of a profile's catalogue.")
    screens.add_argument("search", nargs="?", default="", help="Text to find in a screen's id, name or keywords.")
    screens.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    screens.add_argument("--json", action="store_true", help="Print JSON.")
    prof = sub.add_parser("profile", help="Work on a profile.")
    prof_sub = prof.add_subparsers(dest="profile_command", required=True)
    build = prof_sub.add_parser("build", help="Propose a screen catalogue from the app's source files.")
    build.add_argument("name", nargs="?", help="Profile name (same as --profile).")
    build.add_argument("--profile", help="Profile name or folder (default: the only installed profile).")
    build.add_argument("--repo", required=True, help="The app's source folder (only read, never written).")
    build.add_argument("--json", action="store_true", help="Print JSON.")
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


def _plural(count, word):
    return f"{count} {word}{'' if count == 1 else 's'}"


def run_profile_build(args):
    profile = profiles.load_profile(args.profile or args.name or profiles.default_profile_name())
    path = build_profile.write_proposed(profile, args.repo)
    proposal = json.loads(path.read_text(encoding="utf-8"))
    counts = {
        "screens": len(proposal["screens"]),
        "unconfirmed": sum(1 for s in proposal["screens"] if s["confirm"] == "unconfirmed"),
        "duplicatesDropped": len(proposal["duplicatesDropped"]),
        "blockedTexts": len(proposal["blockedTexts"]),
        "noCaptureCandidates": len(proposal["noCaptureCandidates"]),
        "endpoints": len(proposal["endpoints"]),
    }
    if args.json:
        print(json.dumps({"schema": profiles.SCHEMA, "file": str(path), "counts": counts,
                          "notes": proposal["notes"]}, indent=2, ensure_ascii=False))
        return 0
    print(f"Wrote {path}")
    print(f"{_plural(counts['screens'], 'screen')} ({counts['unconfirmed']} unconfirmed), "
          f"{_plural(counts['duplicatesDropped'], 'duplicate')} dropped, "
          f"{_plural(counts['blockedTexts'], 'blocked text')}, "
          f"{_plural(counts['noCaptureCandidates'], 'no-capture candidate')}, "
          f"{_plural(counts['endpoints'], 'endpoint')}.")
    for note in proposal["notes"]:
        print(f"- {note}")
    print("Review it, then copy it to catalogue.json; Strata never does that for you.")
    return 0


def main(argv):
    _utf8_output()
    args = parser().parse_args(argv)
    try:
        if args.command == "screens":
            return run_screens(args)
        if args.command == "profile" and args.profile_command == "build":
            return run_profile_build(args)
    except Refused as refusal:
        print(f"strata: {refusal}", file=sys.stderr)
        return refusal.exit_code
    return 0
