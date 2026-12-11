# SPDX-License-Identifier: AGPL-3.0-or-later
"""python -m bench register | run <benchmark> --model <m> [--limit N] [--yes] | publish"""
from __future__ import annotations

import argparse
import pathlib
import sys

from bench import adapters, register, results, runner


def _register(args) -> int:
    for e in register.load(args.register).values():
        state = f"checked {e.checked_on} by {e.checked_by}" if e.checked else "NOT CHECKED (runs are refused)"
        print(f"{e.key}: {e.version}\n  licence: {e.licence}\n  {state}")
    return 0


def _run(args, *, llm=None, out=print) -> int:
    try:
        entry = register.require(args.benchmark, args.register)
        adapter = adapters.get(entry.adapter)
        p = runner.plan(entry, adapter, model_id=args.model, provider_id=args.provider, limit=args.limit,
                        data=args.data, presets=args.preset, studio_prompt=args.studio_prompt, seed=args.seed,
                        width=args.width, height=args.height, max_retries=args.max_retries)
    except (register.RegisterError, ValueError) as e:
        out(f"Not run: {e}")
        return 2
    from studio.evals.offline import provider_account
    provider, account = provider_account(p.provider_id)
    if llm is None:
        from studio.llm.gateway import get_adapter
        llm = get_adapter()
    est = runner.estimate(p, provider, account, judge_source=getattr(llm, "name", None))
    out("Estimate:")
    for line in est.lines:
        out("  " + line)
    out(f"  total up to ${est.total_usd:.2f}")
    if not args.yes:
        out("Not run: nothing was generated. Accept the estimate with --yes to run.")
        return 2
    folder = args.out or results.run_dir(entry.key, p.model_id)
    rows, facts = runner.run(p, provider, account, llm, folder, yes=True, log=out)
    s = results.write(folder, rows, facts, est.total_usd)
    docs = results.publish(folder.parent, args.docs)
    out(f"{entry.key} on {p.model_id}: plain {s['means']['plain']}, Studio {s['means']['studio']}, lift "
        f"{s['lift']['mean']:+} [{s['lift']['ci95'][0]:+}, {s['lift']['ci95'][1]:+}] ({s['verdict']})")
    out(f"Results in {folder}; {docs} regenerated.")
    return 0


def _publish(args) -> int:
    print(f"Wrote {results.publish(args.results, args.docs)}")
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="python -m bench", description=__doc__)
    ap.add_argument("--register", type=pathlib.Path, default=None, help="register file (default bench/register.yaml)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("register", help="list the register and each entry's check")
    r = sub.add_parser("run", help="estimate, then (with --yes) run a paired plain-vs-Studio benchmark")
    r.add_argument("benchmark")
    r.add_argument("--model", required=True, help="generation model id, e.g. mock:image")
    r.add_argument("--provider", default=None, help="provider id (default: the model id's prefix)")
    r.add_argument("--limit", type=int, default=None, help="first N items only")
    r.add_argument("--data", type=pathlib.Path, default=None, help="the benchmark's local data folder")
    r.add_argument("--studio-prompt", default=None, help="library prompt key for the Studio arm")
    r.add_argument("--preset", action="append", default=None, help="preset chip <pack>/<entry> (repeatable)")
    r.add_argument("--max-retries", type=int, default=2)
    r.add_argument("--seed", type=int, default=1000, help="seed of the first item; item n uses seed + n")
    r.add_argument("--width", type=int, default=1024)
    r.add_argument("--height", type=int, default=1024)
    r.add_argument("--out", type=pathlib.Path, default=None, help="results folder (default bench/results/...)")
    r.add_argument("--docs", type=pathlib.Path, default=None, help="docs page (default docs/benchmarks/index.md)")
    r.add_argument("--yes", action="store_true", help="accept the estimate and run")
    pb = sub.add_parser("publish", help="regenerate docs/benchmarks/index.md from the results")
    pb.add_argument("--results", type=pathlib.Path, default=None)
    pb.add_argument("--docs", type=pathlib.Path, default=None)
    return ap


def main(argv: list[str] | None = None, **kw) -> int:
    args = parser().parse_args(argv)
    if args.cmd == "register":
        return _register(args)
    if args.cmd == "run":
        return _run(args, **kw)
    return _publish(args)


if __name__ == "__main__":
    sys.exit(main())
