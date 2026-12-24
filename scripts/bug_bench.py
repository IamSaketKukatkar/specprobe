"""How quickly does specprobe find each planted bug in the demo API?

For every bug and every seed, a fresh demo server is started with only that
bug switched on, and a normal full run (all operations, default settings) is
made. The script records whether the expected check fired on the expected
operation, and how many requests had been sent when it first did.

It also runs the bug-free server with every seed and counts findings there:
that number must be 0, otherwise the tool is producing false alarms.

    python scripts/bug_bench.py --seeds 20 --out examples/bug-bench
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from specprobe import __version__  # noqa: E402
from specprobe.client import Client  # noqa: E402
from specprobe.demo_server import BUGS, DemoServer, demo_spec  # noqa: E402
from specprobe.loader import load_spec  # noqa: E402
from specprobe.runner import Config, run  # noqa: E402


def one_run(spec, bugs: frozenset[str], seed: int, max_cases: int):
    with DemoServer(bugs) as server:
        # A generous time budget: this script measures bug finding, not speed, and
        # must not report a "slow response" because a CI machine hiccupped.
        config = Config(seed=seed, max_cases=max_cases, time_budget_ms=60_000)
        return run(spec, Client(server.url, rate=0), config)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seeds", type=int, default=20)
    parser.add_argument("--max-cases", type=int, default=100)
    parser.add_argument("--out", default=None, help="folder for results.json and results.md")
    args = parser.parse_args()
    if args.seeds < 1 or args.max_cases < 1:
        parser.error("--seeds and --max-cases must be at least 1")
    spec = load_spec(demo_spec())
    seeds = list(range(1, args.seeds + 1))
    started = time.time()

    clean_findings = clean_requests = 0
    for seed in seeds:
        result = one_run(spec, frozenset(), seed, args.max_cases)
        clean_findings += len(result.findings)
        clean_requests += result.requests
    rows = []
    for bug, (text, operation, check) in BUGS.items():
        found_at, within, extra = [], [], 0
        for seed in seeds:
            result = one_run(spec, frozenset({bug}), seed, args.max_cases)
            hits = [f for f in result.findings if f.operation == operation and f.check == check]
            if hits:
                first = min(hits, key=lambda f: f.found_at_request)
                found_at.append(first.found_at_request)
                within.append(first.case_number)
            extra += len(result.findings) - len(hits)
        rows.append(
            {
                "bug": bug,
                "what": text,
                "operation": operation,
                "check": check,
                "seeds_found": len(found_at),
                "seeds": len(seeds),
                "requests_to_find_min": min(found_at) if found_at else None,
                "requests_to_find_median": statistics.median(found_at) if found_at else None,
                "requests_to_find_max": max(found_at) if found_at else None,
                "case_number_in_operation_median": statistics.median(within) if within else None,
                "case_number_in_operation_max": max(within) if within else None,
            }
        )
        print(
            f"{bug:20} found in {len(found_at)}/{len(seeds)} seeds; first seen at request "
            f"min {rows[-1]['requests_to_find_min']} / median {rows[-1]['requests_to_find_median']}"
            f" / max {rows[-1]['requests_to_find_max']}",
            flush=True,
        )
    doc = {
        "specprobe": __version__,
        "date": time.strftime("%Y-%m-%d"),
        "python": platform.python_version(),
        "machine": f"{platform.system()} {platform.machine()}",
        "seeds": len(seeds),
        "max_cases_per_operation": args.max_cases,
        "correct_server": {
            "runs": len(seeds),
            "requests": clean_requests,
            "findings": clean_findings,
        },
        "bugs": rows,
        "wall_seconds": round(time.time() - started, 1),
    }
    print(
        f"correct server: {clean_findings} findings in {len(seeds)} runs "
        f"({clean_requests} requests)"
    )
    if args.out:
        os.makedirs(args.out, exist_ok=True)
        with open(os.path.join(args.out, "results.json"), "w", encoding="utf-8") as handle:
            json.dump(doc, handle, indent=2)
            handle.write("\n")
        lines = [
            "| Planted bug | Caught by | Seeds that found it | Requests sent in the run until "
            "first seen (min / median / max) | Case number within its own operation "
            "(median / max) |",
            "|---|---|---|---|---|",
        ]
        for row in rows:
            lines.append(
                f"| `{row['bug']}`: {row['what']} | `{row['check']}` on `{row['operation']}` | "
                f"{row['seeds_found']}/{row['seeds']} | {row['requests_to_find_min']} / "
                f"{row['requests_to_find_median']:g} / {row['requests_to_find_max']} | "
                f"{row['case_number_in_operation_median']:g} / "
                f"{row['case_number_in_operation_max']} |"
                if row["seeds_found"]
                else f"| `{row['bug']}`: {row['what']} | `{row['check']}` on `{row['operation']}` "
                f"| 0/{row['seeds']} | not found | - |"
            )
        with open(os.path.join(args.out, "results.md"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(lines) + "\n")
    missed = [row["bug"] for row in rows if row["seeds_found"] < row["seeds"]]
    return 1 if missed or clean_findings else 0


if __name__ == "__main__":
    raise SystemExit(main())
