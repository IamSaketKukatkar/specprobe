"""The small public API for use inside an existing pytest suite.

import pytest, specprobe

@pytest.mark.parametrize("case", specprobe.cases("openapi.json", max_cases=40), ids=str)
def test_api_contract(case):
    response = case.call("http://127.0.0.1:8000")
    case.assert_conforms(response)
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from typing import Any

from .cases import Case, build_cases
from .checks import CHECKS, ERROR, run_checks
from .client import Client, Response
from .generator import CannotGenerate
from .loader import Spec, SpecError, load_spec, load_spec_file
from .validator import SchemaError, Validator

__all__ = ["load", "cases", "check_response", "BoundCase"]


def load(spec: str | os.PathLike | dict | Spec) -> Spec:
    """Load a description from a file path, a parsed dict, or pass a Spec through."""
    if isinstance(spec, Spec):
        return spec
    if isinstance(spec, dict):
        return load_spec(spec)
    return load_spec_file(spec)


class BoundCase:
    """A generated case plus the helpers needed to send and check it."""

    def __init__(self, case: Case, spec: Spec) -> None:
        self.case = case
        self.spec = spec

    def __str__(self) -> str:
        return str(self.case)

    __repr__ = __str__

    @property
    def kind(self) -> str:
        return self.case.kind

    def call(self, base_url: str, *, headers: dict[str, str] | None = None, **options: Any):
        """Send the request. The same loopback-only rule as the CLI applies;
        pass ``allow_hosts=["api.staging.example"]`` to test another host."""
        client = Client(base_url, headers=headers, rate=options.pop("rate", 0), **options)
        try:
            return client.send(self.case.request())
        finally:
            client.close()

    def problems(self, response: Response, *, time_budget_ms: float = 1e12) -> list[str]:
        """Every broken promise in ``response`` as plain sentences (errors only)."""
        errors = frozenset(name for name, (severity, _) in CHECKS.items() if severity == ERROR)
        failures = run_checks(
            self.case,
            response,
            Validator(self.spec.raw),
            enabled=errors,
            time_budget_ms=time_budget_ms,
        )
        return [f"{f.check}: {f.message}" for f in failures]

    def assert_conforms(self, response: Response) -> None:
        problems = self.problems(response)
        assert not problems, f"{self.case}: " + "; ".join(problems)  # noqa: S101


def cases(
    spec: str | os.PathLike | dict | Spec,
    *,
    seed: int = 0,
    max_cases: int = 50,
    operation: str | None = None,
) -> Iterator[BoundCase]:
    """Yield generated cases for every operation (or the one named like "GET /items")."""
    loaded = load(spec)
    for op in loaded.operations:
        if operation is not None and op.label != operation and op.operation_id != operation:
            continue
        try:
            built = build_cases(loaded, op, seed=seed, max_cases=max_cases)
        except (CannotGenerate, SchemaError):
            continue
        for case in built:
            yield BoundCase(case, loaded)


def check_response(
    spec: str | os.PathLike | dict | Spec,
    method: str,
    path: str,
    status: int,
    content_type: str,
    body: bytes | str,
) -> list[str]:
    """Check one response you obtained yourself against the description.

    ``path`` is the template from the description, e.g. ``/items/{itemId}``.
    Returns a list of problems (empty means the response conforms).
    """
    loaded = load(spec)
    for op in loaded.operations:
        if op.method == method.upper() and op.path == path:
            break
    else:
        raise SpecError(f"{method.upper()} {path} is not in the description")
    raw = body.encode("utf-8") if isinstance(body, str) else bytes(body)
    response = Response(int(status), [("Content-Type", content_type)], raw, 0.0)
    enabled = frozenset({"server-error", "undocumented-status", "content-type", "response-schema"})
    failures = run_checks(
        Case(operation=op), response, Validator(loaded.raw), enabled=enabled, time_budget_ms=1e12
    )
    return [f"{f.check}: {f.message}" for f in failures]
