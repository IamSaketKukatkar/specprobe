"""Differential test: specprobe's small YAML reader against PyYAML on real files.

PyYAML is NOT a dependency of specprobe. Install it in a scratch environment
only to run this comparison:

    pip install pyyaml
    python scripts/yaml_diff.py PATH_TO_A_FOLDER_OF_YAML_FILES

Differences are sorted into two piles:

* "YAML 1.1 typing": PyYAML follows YAML 1.1 and turns unquoted ``2020-01-01``
  into a date, ``on``/``off``/``yes``/``no`` into booleans and ``12:00`` into
  the number 720. specprobe follows the YAML 1.2 core schema, where all of
  those stay strings (which is what an API description almost always means).
* "other": anything else. This pile must be empty.
"""

from __future__ import annotations

import collections
import datetime
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from specprobe.yamlmini import YamlError, loads  # noqa: E402

YAML11_WORDS = ("yes", "no", "on", "off", "y", "n")


def key_text(key: object) -> str:
    if key is True:
        return "true"
    if key is False:
        return "false"
    return "null" if key is None else str(key)


def compare(want: object, got: object, path: str, out: list) -> None:
    if len(out) > 5000:
        return
    if isinstance(want, (datetime.date, datetime.datetime)) and isinstance(got, str):
        out.append(("yaml1.1", path))
    elif isinstance(want, dict) and isinstance(got, dict):
        named = {key_text(k): v for k, v in want.items()}
        for key in sorted(named.keys() | got.keys()):
            if key in named and key in got:
                compare(named[key], got[key], f"{path}/{key}", out)
            elif key in ("true", "false") or key.lower() in YAML11_WORDS:
                out.append(("yaml1.1", f"{path}/{key}"))  # e.g. the key `on`
            else:
                out.append(("other", f"{path}/{key} only on one side"))
    elif isinstance(want, list) and isinstance(got, list):
        if len(want) != len(got):
            out.append(("other", f"{path}: list length {len(want)} vs {len(got)}"))
            return
        for index, (left, right) in enumerate(zip(want, got, strict=True)):
            compare(left, right, f"{path}/{index}", out)
    elif type(want) is type(got) and want == got:
        return
    elif isinstance(want, bool) and isinstance(got, str) and got.lower() in YAML11_WORDS:
        out.append(("yaml1.1", path))
    elif isinstance(want, (int, float)) and not isinstance(want, bool) and isinstance(got, str):
        out.append(("yaml1.1", f"{path}: {want!r} vs {got!r}"))
    elif isinstance(want, (int, float)) and isinstance(got, (int, float)) and want == got:
        return
    else:
        out.append(("other", f"{path}: {str(want)[:60]!r} vs {str(got)[:60]!r}"))


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not os.path.isdir(argv[1]):
        print("usage: yaml_diff.py FOLDER", file=sys.stderr)
        return 2
    try:
        import yaml
    except ImportError:
        print("PyYAML is needed for this comparison only: pip install pyyaml", file=sys.stderr)
        return 2
    files = sorted(
        glob.glob(os.path.join(argv[1], "**", "*.yaml"), recursive=True)
        + glob.glob(os.path.join(argv[1], "**", "*.yml"), recursive=True)
    )
    tally: collections.Counter = collections.Counter()
    size = 0
    seconds = 0.0
    for path in files:
        with open(path, encoding="utf-8") as handle:
            text = handle.read()
        want = yaml.safe_load(text)
        started = time.perf_counter()
        try:
            got = loads(text)
        except YamlError as exc:
            tally["refused"] += 1
            print(f"REFUSED {os.path.relpath(path, argv[1])}: {exc}")
            continue
        seconds += time.perf_counter() - started
        size += len(text.encode("utf-8"))
        out: list = []
        compare(want, got, "", out)
        kinds = collections.Counter(kind for kind, _ in out)
        if not out:
            tally["identical"] += 1
        elif set(kinds) == {"yaml1.1"}:
            tally["only YAML 1.1 typing differences"] += 1
        else:
            tally["other differences"] += 1
            for kind, where in out:
                if kind == "other":
                    print(f"OTHER {os.path.relpath(path, argv[1])} {where}")
    print(f"{len(files)} files: {dict(tally)}")
    if seconds:
        rate = size / 1e6 / seconds
        print(f"specprobe read {size / 1e6:.1f} MB in {seconds:.1f} s ({rate:.1f} MB/s)")
    return 1 if tally["other differences"] else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
