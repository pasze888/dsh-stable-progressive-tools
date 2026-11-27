"""Command-line entry point for zero-spend micro verification."""
import argparse
import json
from pathlib import Path

from .runner import run_suite


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    check = subparsers.add_parser("self-check", help="verify all deterministic tasks on both arms")
    check.add_argument("--out", help="optional JSON report destination")
    smoke = subparsers.add_parser("real-smoke", help="run representative real headless DSH smoke")
    smoke.add_argument("--out", default="eval/runs/micro-real-smoke")
    args = parser.parse_args(argv)
    if args.command == "real-smoke":
        from .real_smoke import run_real_smoke
        report = run_real_smoke(args.out)
    else:
        report = run_suite()
        if args.out:
            destination = Path(args.out)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_text(json.dumps(report, indent=2) + chr(10), encoding="utf-8")
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
