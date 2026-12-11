# SPDX-License-Identifier: AGPL-3.0-or-later
"""`python -m studio.evals offline [--set KEY ...] [--report PATH] [--record --provider ID [--model ID] [--yes]]`"""
from __future__ import annotations

import argparse
import pathlib
import sys


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m studio.evals")
    sub = ap.add_subparsers(dest="cmd", required=True)
    off = sub.add_parser("offline", help="replay the shipped eval sets against their baselines")
    off.add_argument("--set", action="append", dest="sets", help="only this eval set (repeatable)")
    off.add_argument("--dir", type=pathlib.Path, help="library directory (default: the repository's)")
    off.add_argument("--report", type=pathlib.Path, default=pathlib.Path("eval-report.json"))
    off.add_argument("--record", action="store_true", help="call real models and write recordings and baselines")
    off.add_argument("--provider", help="generation provider for --record")
    off.add_argument("--model", help="generation model for --record (default: the provider's first image model)")
    off.add_argument("--yes", action="store_true", help="accept the printed quote without asking")
    args = ap.parse_args(argv)
    from studio.evals import offline
    if args.record:
        if not args.provider or not args.sets:
            ap.error("--record needs --provider and at least one --set")
        done = offline.record(sets=args.sets, provider_id=args.provider, model_id=args.model, yes=args.yes,
                              directory=args.dir)
        return 0 if done is not None else 1
    results = offline.run(sets=args.sets, directory=args.dir)
    offline.report(results, args.report)
    print(offline.summary(results))
    return 0 if all(r.ok for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
