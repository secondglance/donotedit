"""Command-line entry point for DoNotEdit."""

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="donotedit",
        description="Guard generated files against hand edits.",
    )
    parser.parse_args()
    parser.print_help()
