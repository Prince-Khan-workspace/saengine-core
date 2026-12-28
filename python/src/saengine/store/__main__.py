"""``python -m saengine.store <project>``: the project's store service.

With ``--start`` it starts the service as a process of its own and returns: the service must not
end with the program that happened to open the project first.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from saengine.store.client import start_service
from saengine.store.service import LINGER, serve


def main() -> int:
    parser = argparse.ArgumentParser(prog="saengine.store", description=__doc__)
    parser.add_argument("project", help="the project folder")
    parser.add_argument("--start", action="store_true", help="start it on its own and return")
    parser.add_argument("--linger", type=float, default=LINGER, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if not Path(args.project).is_dir():
        print(f"{args.project} is not a folder", file=sys.stderr)
        return 2
    if args.start:
        start_service(args.project, args.linger, direct=True)
        return 0
    return 0 if serve(args.project, args.linger) else 3


if __name__ == "__main__":
    sys.exit(main())
