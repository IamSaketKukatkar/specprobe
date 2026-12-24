"""Measure specprobe's own speed: cases generated per second and requests per second.

    python scripts/bench.py                      # demo description + demo server
    python scripts/bench.py --spec big-api.yaml  # also time loading and generating for a real file

Requests per second is measured against the demo server running in a separate
process (so the server does not share this process's interpreter lock). The
number is mostly a property of the server being tested; it is a ceiling for
this client on this machine, not a promise.
"""

from __future__ import annotations

import argparse
import os
import platform
import socket
import subprocess  # nosec B404 - starts this project's own demo server with a fixed argv
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from specprobe.cases import build_cases  # noqa: E402
from specprobe.client import Client  # noqa: E402
from specprobe.demo_server import demo_spec  # noqa: E402
from specprobe.generator import CannotGenerate  # noqa: E402
from specprobe.loader import load_spec, load_spec_file  # noqa: E402
from specprobe.runner import Config, run  # noqa: E402
from specprobe.validator import SchemaError  # noqa: E402


def generation(spec, max_cases: int, limit_ops: int | None = None) -> tuple[int, int, float]:
    ops = [op for op in spec.operations if not op.skip_reason][:limit_ops]
    started = time.perf_counter()
    total = done = 0
    for op in ops:
        try:
            total += len(build_cases(spec, op, 1, max_cases))
            done += 1
        except (CannotGenerate, SchemaError):
            continue
    return done, total, time.perf_counter() - started


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--spec", help="also time a real description file")
    parser.add_argument("--repeat", type=int, default=3)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    print(f"python {platform.python_version()} on {platform.system()} {platform.machine()}")

    spec = load_spec(demo_spec())
    best = min((generation(spec, 1000) for _ in range(args.repeat)), key=lambda r: r[2])
    print(
        f"generation (demo, 9 operations, up to 1000 cases each): {best[1]} cases in "
        f"{best[2]:.2f} s = {best[1] / best[2]:.0f} cases/s"
    )

    if args.spec:
        size = os.path.getsize(args.spec) / 1e6
        started = time.perf_counter()
        real = load_spec_file(args.spec)
        loaded = time.perf_counter() - started
        usable = sum(1 for op in real.operations if not op.skip_reason)
        print(
            f"load {args.spec}: {size:.1f} MB, {len(real.operations)} operations "
            f"({usable} testable) in {loaded:.2f} s"
        )
        done, total, seconds = generation(real, 20)
        print(
            f"generation (real file, {done} operations generated, 20 cases each): "
            f"{total} cases in {seconds:.2f} s = {total / seconds:.0f} cases/s"
        )

    port = free_port()
    server = subprocess.Popen(  # nosec B603
        [sys.executable, "-m", "specprobe", "demo-server", "--port", str(port)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        url = f"http://127.0.0.1:{port}"
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", port), timeout=0.2).close()
                break
            except OSError:
                time.sleep(0.05)
        results = []
        for _ in range(args.repeat):
            result = run(spec, Client(url, rate=0), Config(seed=1, max_cases=300, shrink=False))
            results.append(result)
        top = max(results, key=lambda r: r.requests_per_second)
        sending = top.duration_s - top.generation_s
        print(
            f"requests (demo server, separate process): {top.requests} requests in "
            f"{top.duration_s:.2f} s = {top.requests_per_second:.0f} requests/s end to end "
            f"({top.requests / sending:.0f} requests/s not counting {top.generation_s:.2f} s "
            f"of case generation); findings: {len(top.findings)}"
        )
    finally:
        server.terminate()
        server.wait(timeout=10)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
