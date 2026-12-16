import argparse

from strata import __version__


def parser():
    p = argparse.ArgumentParser(prog="strata", description="Stress-test an Android app on a connected device.")
    p.add_argument("--version", action="version", version=f"strata {__version__}")
    return p


def main(argv):
    parser().parse_args(argv)
    return 0
