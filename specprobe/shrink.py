"""Shrinking: reduce a failing request to the smallest one that still fails.

This is greedy delta debugging. Propose a simpler request, re-send it, keep it
if the same check still fails, repeat until nothing simpler works or the
request budget runs out. Two rules keep the result meaningful:

1. A candidate must be strictly *smaller* (shorter JSON, then alphabetical),
   so the loop always terminates.
2. A candidate must stay on the same side of the contract. A valid request
   that causes a 500 is only replaced by another valid request; otherwise the
   "minimal example" could turn into a different bug.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from typing import Any

from .cases import NO_BODY, Case, classify, to_texts
from .generator import Generator

__all__ = ["shrink", "shrink_value", "case_rank"]

_PATH_BAD = set("/\\?#%")


def shrink_value(value: Any) -> Iterator[Any]:
    """Yield values simpler than ``value``, most aggressive first."""
    if isinstance(value, bool):
        if value:
            yield False
        return
    if isinstance(value, int):
        if value != 0:
            yield 0
            half = int(value / 2)
            if half not in (0, value):
                yield half
            yield value - 1 if value > 0 else value + 1
        return
    if isinstance(value, float):
        if value != 0:
            yield 0
            if value == value and abs(value) < 1e15:
                if int(value) != value:
                    yield int(value)
                half = round(value / 2, 2)
                if half not in (0, value):
                    yield half
        return
    if isinstance(value, str):
        n = len(value)
        if n == 0:
            return
        yield ""
        if value != "a":
            yield "a"
        if n > 1:
            yield value[: n // 2]
            yield value[n // 2 :]
            yield value[1:]
            yield value[:-1]
            plain = "a" * n
            if plain != value:
                yield plain
        return
    if isinstance(value, list):
        n = len(value)
        if n == 0:
            return
        yield []
        if n > 1:
            yield value[: n // 2]
            yield value[n // 2 :]
            for i in range(min(n, 20)):
                yield value[:i] + value[i + 1 :]
        for i in range(min(n, 20)):
            for smaller in shrink_value(value[i]):
                yield value[:i] + [smaller] + value[i + 1 :]
        return
    if isinstance(value, dict):
        for key in value:
            yield {k: v for k, v in value.items() if k != key}
        for key in value:
            for smaller in shrink_value(value[key]):
                yield {**value, key: smaller}


def case_rank(case: Case) -> tuple[int, str]:
    """Smaller rank means a simpler request."""
    parts = {"p": case.path_params, "q": case.query, "h": case.headers}
    if case.body is not NO_BODY:
        parts["b"] = case.body
    text = json.dumps(parts, sort_keys=True, ensure_ascii=True, default=repr)
    return len(text), text


def _candidates(case: Case) -> Iterator[Case]:
    op = case.operation
    required = {(p.location, p.name) for p in op.parameters if p.required}
    for location, store_name in (("query", "query"), ("header", "headers")):
        for name in list(getattr(case, store_name)):
            if (location, name) not in required:
                new = case.copy()
                del getattr(new, store_name)[name]
                yield new
    if case.body is not NO_BODY and not op.body_required:
        yield case.copy(body=NO_BODY)
    for store_name in ("query", "headers", "path_params"):
        for name, value in list(getattr(case, store_name).items()):
            for smaller in shrink_value(value):
                texts = to_texts(smaller)
                if texts is None:
                    continue
                joined = ",".join(texts)
                if store_name == "path_params" and (
                    not joined or joined in (".", "..") or _PATH_BAD & set(joined)
                ):
                    continue
                if store_name == "headers" and (not joined or joined != joined.strip()):
                    continue
                new = case.copy()
                getattr(new, store_name)[name] = smaller
                yield new
    if case.body is not NO_BODY:
        for smaller in shrink_value(case.body):
            yield case.copy(body=smaller)


def shrink(
    case: Case,
    still_fails: Callable[[Case], bool],
    gen: Generator,
    budget: int = 60,
) -> tuple[Case, int]:
    """Return (smallest failing case found, number of requests used)."""
    current = case
    rank = case_rank(current)
    used = 0
    tried: set[tuple[int, str]] = {rank}
    improved = True
    while improved and used < budget:
        improved = False
        for candidate in _candidates(current):
            if used >= budget:
                break
            candidate_rank = case_rank(candidate)
            if candidate_rank >= rank or candidate_rank in tried:
                continue
            tried.add(candidate_rank)
            if classify(candidate, gen) != case.kind:
                continue
            used += 1
            if still_fails(candidate):
                current, rank = candidate, candidate_rank
                improved = True
                break
    return current, used
