"""Run the whole test: generate, send, check, shrink, and collect findings."""

from __future__ import annotations

import datetime
import random
import re
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from .cases import NO_BODY, Case, Request, build_cases, classify
from .checks import CHECKS, ERROR, Failure, run_checks
from .client import Client, Response, TransportError
from .generator import CannotGenerate, Generator
from .loader import Operation, Spec
from .repro import curl_command, pytest_function, redact
from .shrink import shrink
from .validator import SchemaError, Validator, resolve_pointer

__all__ = ["Config", "Finding", "OpStats", "RunResult", "run", "DEFAULT_CHECKS"]

DEFAULT_CHECKS = frozenset(CHECKS)
STABLE_SAMPLES = 3  # how many successful GETs per operation are sent twice
SHRINKABLE = frozenset(
    {
        "server-error",
        "no-response",
        "undocumented-status",
        "content-type",
        "response-schema",
        "invalid-accepted",
        "valid-rejected",
    }
)


@dataclass
class Config:
    seed: int = 0
    max_cases: int = 100  # per operation
    checks: frozenset[str] = DEFAULT_CHECKS
    time_budget_ms: float = 2000.0
    shrink: bool = True
    shrink_budget: int = 60  # extra requests allowed per finding
    stateful: int = 2  # create/get/delete sequences per "create" operation; 0 = off
    stateful_cases: int = 12  # requests sent at each resource a sequence creates
    include: str | None = None  # regex on "METHOD /path"
    exclude: str | None = None
    methods: frozenset[str] | None = None
    spec_path: str = "openapi.json"
    secret_headers: frozenset[str] = frozenset()


@dataclass
class Finding:
    check: str
    severity: str
    operation: str
    message: str
    signature: str
    kind: str
    label: str
    original: dict
    minimal: dict
    status: int | None
    content_type: str
    body_excerpt: str
    elapsed_ms: float
    curl: str
    pytest: str
    count: int = 1
    found_at_request: int = 0  # how many requests had been sent when it first showed up
    case_number: int = 0  # 1-based position of the failing case within its operation
    shrink_requests: int = 0
    setup_curl: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return dict(self.__dict__)


@dataclass
class OpStats:
    label: str
    cases: int = 0
    valid_cases: int = 0
    invalid_cases: int = 0
    statuses: Counter = field(default_factory=Counter)
    skipped: str | None = None
    findings: int = 0


@dataclass
class RunResult:
    title: str
    base_url: str
    seed: int
    started: str
    duration_s: float = 0.0
    generation_s: float = 0.0
    cases_generated: int = 0
    requests: int = 0
    shrink_requests: int = 0
    operations: list[OpStats] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    checks: list[str] = field(default_factory=list)

    @property
    def errors(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == ERROR]

    @property
    def warning_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.severity != ERROR]

    @property
    def requests_per_second(self) -> float:
        return self.requests / self.duration_s if self.duration_s > 0 else 0.0

    def to_dict(self) -> dict:
        return {
            "tool": "specprobe",
            "title": self.title,
            "base_url": self.base_url,
            "seed": self.seed,
            "started": self.started,
            "duration_s": round(self.duration_s, 3),
            "generation_s": round(self.generation_s, 3),
            "cases_generated": self.cases_generated,
            "requests": self.requests,
            "shrink_requests": self.shrink_requests,
            "requests_per_second": round(self.requests_per_second, 1),
            "checks": self.checks,
            "summary": {
                "operations": len(self.operations),
                "errors": len(self.errors),
                "warnings": len(self.warning_findings),
            },
            "operations": [
                {
                    "operation": op.label,
                    "cases": op.cases,
                    "valid_cases": op.valid_cases,
                    "invalid_cases": op.invalid_cases,
                    "statuses": {str(k): v for k, v in sorted(op.statuses.items())},
                    "skipped": op.skipped,
                    "findings": op.findings,
                }
                for op in self.operations
            ],
            "findings": [f.to_dict() for f in self.findings],
            "warnings": self.warnings,
        }


class _Run:
    def __init__(self, spec: Spec, client: Client, config: Config) -> None:
        self.spec = spec
        self.client = client
        self.config = config
        self.validator = Validator(spec.raw)
        self.gen = Generator(spec.raw, random.Random(config.seed))
        self.result = RunResult(
            title=spec.title,
            base_url=client.target.origin + client.target.base_path,
            seed=config.seed,
            started=datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            warnings=list(spec.warnings),
            checks=sorted(config.checks),
        )
        self.index: dict[tuple[str, str, str], Finding] = {}
        self.by_request: dict[tuple, Finding] = {}
        self.stats: dict[str, OpStats] = {}
        self.stable_done: Counter = Counter()
        self.shrink_requests = 0

    # ------------------------------------------------------------ sending
    def exchange(self, case: Case) -> tuple[Response | None, list[Failure]]:
        """Send one case and return (response, failures). Never raises for I/O."""
        try:
            response = self.client.send(case.request())
        except TransportError as exc:
            if exc.kind == "unsendable":
                return None, []
            failures = []
            if "no-response" in self.config.checks:
                failures.append(Failure("no-response", str(exc), exc.kind))
            return None, failures
        failures = run_checks(
            case,
            response,
            self.validator,
            enabled=self.config.checks,
            time_budget_ms=self.config.time_budget_ms,
        )
        return response, failures

    def run_case(self, case: Case, setup: list[Request] | None = None) -> Response | None:
        """Send, check, and record any findings for one case."""
        stats = self.stats[case.operation.label]
        response, failures = self.exchange(case)
        if response is not None:
            stats.statuses[response.status] += 1
            if (
                case.operation.method == "GET"
                and case.kind == "valid"
                and 200 <= response.status < 300
                and "get-not-stable" in self.config.checks
                and self.stable_done[case.operation.label] < STABLE_SAMPLES
            ):
                self.stable_done[case.operation.label] += 1
                failures += self.check_stable(case, response)
        for failure in failures:
            self.record(case, response, failure, setup)
        return response

    def check_stable(self, case: Case, first: Response) -> list[Failure]:
        try:
            second = self.client.send(case.request())
        except TransportError:
            return []
        if second.status != first.status:
            what = f"status changed from {first.status} to {second.status}"
        elif second.body != first.body:
            what = "the body changed"
        else:
            return []
        return [Failure("get-not-stable", f"same GET sent twice, {what}", "changed")]

    # ------------------------------------------------------------ findings
    def record(
        self, case: Case, response: Response | None, failure: Failure, setup: list[Request] | None
    ) -> None:
        key = (case.operation.label, failure.check, failure.signature)
        known = self.index.get(key)
        if known is not None:
            known.count += 1
            return
        found_at = self.client.requests_sent - self.shrink_requests
        minimal, used, final, message = case, 0, response, failure.message
        if self.config.shrink and failure.check in SHRINKABLE:
            # The message is taken from the smallest request, so that the text,
            # the response excerpt and the curl line all describe the same exchange.
            minimal, used, final, message = self.shrink_case(case, response, failure)
        request = minimal.request()
        # Two failures that shrink to the very same request are one finding.
        twin_key = (case.operation.label, failure.check, request.target, request.body)
        twin = self.by_request.get(twin_key)
        if twin is not None:
            twin.count += 1
            twin.shrink_requests += used
            self.index[key] = twin
            return
        extra = redact(self.client.extra_headers, self.config.secret_headers)
        url = self.client.url_for(request)
        status = final.status if final is not None else None
        setup_pairs = [(self.client.url_for(step), step) for step in setup or []]
        finding = Finding(
            check=failure.check,
            severity=failure.severity,
            operation=case.operation.label,
            message=message,
            signature=failure.signature,
            kind=case.kind,
            label=case.label,
            original=case.to_dict(),
            minimal=minimal.to_dict(),
            status=status,
            content_type=final.content_type if final is not None else "",
            body_excerpt=final.excerpt() if final is not None else "",
            elapsed_ms=round(final.elapsed_ms, 1) if final is not None else 0.0,
            curl=curl_command(url, request, extra),
            pytest=pytest_function(
                url=url,
                request=request,
                path_template=case.operation.path,
                check=failure.check,
                message=message,
                seed=self.config.seed,
                observed_status=status,
                spec_path=self.config.spec_path,
                extra_headers=extra,
                setup=setup_pairs,
            ),
            found_at_request=found_at,
            case_number=self.stats[case.operation.label].cases,
            shrink_requests=used,
            setup_curl=[curl_command(step_url, step, extra) for step_url, step in setup_pairs],
        )
        self.index[key] = finding
        self.by_request[twin_key] = finding
        self.result.findings.append(finding)
        self.stats[case.operation.label].findings += 1

    def shrink_case(
        self, case: Case, response: Response | None, failure: Failure
    ) -> tuple[Case, int, Response | None, str]:
        last: dict[str, Any] = {"response": response, "message": failure.message}
        strict_status = failure.check in ("server-error", "undocumented-status")

        def still_fails(candidate: Case) -> bool:
            got, failures = self.exchange(candidate)
            for other in failures:
                if other.check != failure.check:
                    continue
                if strict_status and other.signature != failure.signature:
                    continue
                last["response"] = got
                last["message"] = other.message
                return True
            return False

        before = self.client.requests_sent
        minimal, _ = shrink(case, still_fails, self.gen, self.config.shrink_budget)
        used = self.client.requests_sent - before
        self.shrink_requests += used
        return minimal, used, last["response"], last["message"]

    # ------------------------------------------------------------ main pass
    def selected(self, op: Operation) -> bool:
        config = self.config
        if config.methods is not None and op.method not in config.methods:
            return False
        if config.include and not re.search(config.include, op.label):
            return False
        if config.exclude and re.search(config.exclude, op.label):
            return False
        return True

    def main_pass(self, progress: Callable[[str], None] | None) -> list[Operation]:
        ops = [op for op in self.spec.operations if self.selected(op)]
        for op in ops:
            stats = self.stats.setdefault(op.label, OpStats(op.label))
            self.result.operations.append(stats)
            if op.skip_reason:
                stats.skipped = op.skip_reason
                continue
            started = time.perf_counter()
            try:
                cases = build_cases(self.spec, op, self.config.seed, self.config.max_cases)
            except (CannotGenerate, SchemaError) as exc:
                stats.skipped = f"could not generate a valid request: {exc}"
                self.result.warnings.append(f"{op.label} is skipped: {stats.skipped}")
                continue
            finally:
                self.result.generation_s += time.perf_counter() - started
            self.result.cases_generated += len(cases)
            for case in cases:
                stats.cases += 1
                if case.kind == "valid":
                    stats.valid_cases += 1
                else:
                    stats.invalid_cases += 1
                self.run_case(case)
            if progress:
                progress(f"{op.label}: {stats.cases} cases, {stats.findings} findings")
        return ops

    # ------------------------------------------------------------ stateful
    def stateful_pass(self, ops: list[Operation], progress: Callable[[str], None] | None) -> None:
        by_path: dict[str, dict[str, Operation]] = {}
        for op in ops:
            if not op.skip_reason:
                by_path.setdefault(op.path, {})[op.method] = op
        for creator in ops:
            if creator.method != "POST" or creator.skip_reason:
                continue
            for round_number in range(self.config.stateful):
                self.sequence(creator, by_path, round_number)
            if progress:
                progress(f"{creator.label}: {self.config.stateful} stateful sequences")

    def sequence(self, creator: Operation, by_path: dict, round_number: int) -> None:
        seed = self.config.seed * 1000 + 500 + round_number
        try:
            built = build_cases(self.spec, creator, seed, 2)
        except (CannotGenerate, SchemaError):
            return
        create = next((c for c in built if c.kind == "valid"), None)
        if create is None:
            return
        create.label = "stateful: create"
        response = self.run_case(create)
        if response is None or not 200 <= response.status < 300:
            return
        parsed, body = response.json()
        target = self.linked_item(creator, create, response, body if parsed else None, by_path)
        if target is None:
            return
        item_path, params = target
        family = by_path.get(item_path, {})
        setup = [create.request()]

        def at_item(op: Operation, label: str) -> Case | None:
            try:
                base = build_cases(self.spec, op, seed, 1)
            except (CannotGenerate, SchemaError):
                return None
            if not base:
                return None
            case = base[0]
            case.path_params.update(params)
            case.label = label
            case.kind = classify(case, self.gen)
            return case if case.kind == "valid" else None

        getter = family.get("GET")
        if getter is not None:
            case = at_item(getter, "stateful: fetch what was just created")
            if case is not None:
                got = self.run_case(case, setup)
                if (
                    got is not None
                    and got.status == 404
                    and "created-not-found" in self.config.checks
                ):
                    failure = Failure(
                        "created-not-found",
                        f"{creator.label} answered {response.status}, "
                        f"but {getter.label} for the new resource answered 404",
                        "404",
                    )
                    self.record(case, got, failure, setup)
        # Exercise every operation on the item while it exists (real ids reach
        # code paths that random ids never do).
        for method in ("GET", "PUT", "PATCH"):
            op = family.get(method)
            if op is None:
                continue
            try:
                extra = build_cases(self.spec, op, seed + 7, self.config.stateful_cases)
            except (CannotGenerate, SchemaError):
                continue
            for case in extra:
                if not set(params) <= set(case.path_params):
                    continue
                case.path_params.update(params)
                if classify(case, self.gen) != case.kind:
                    continue  # the case was about a bad id; with a real id it no longer applies
                case.label = f"stateful: {case.label}"
                self.stats[op.label].cases += 1
                self.run_case(case, setup)
        deleter = family.get("DELETE")
        if deleter is None or getter is None:
            return
        delete = at_item(deleter, "stateful: delete what was just created")
        if delete is None:
            return
        deleted = self.run_case(delete, setup)
        if deleted is None or not 200 <= deleted.status < 300:
            return
        again = at_item(getter, "stateful: fetch after delete")
        if again is None:
            return
        steps = setup + [delete.request()]
        got = self.run_case(again, steps)
        if got is not None and 200 <= got.status < 300 and "use-after-delete" in self.config.checks:
            failure = Failure(
                "use-after-delete",
                f"{deleter.label} answered {deleted.status}, "
                f"but {getter.label} still answers {got.status} afterwards",
                str(got.status),
            )
            self.record(again, got, failure, steps)

    def linked_item(
        self, creator: Operation, create: Case, response: Response, body: Any, by_path: dict
    ) -> tuple[str, dict[str, Any]] | None:
        """Find the "item" path for a create call, and the path parameters to use.

        First choice: an OpenAPI ``links`` entry on the response. Fallback: the
        common REST shape ``POST /things`` + ``GET /things/{id}``.
        """
        definition = creator.response_for(response.status)
        for link in (definition.links if definition else {}).values():
            if not isinstance(link, dict):
                continue
            target = self.link_target(link)
            if target is None or target.method != "GET":
                continue
            params = {}
            raw = link.get("parameters") if isinstance(link.get("parameters"), dict) else {}
            for name, expression in raw.items():
                name = name.split(".", 1)[1] if name.startswith("path.") else name
                value = _evaluate(expression, create, response, body)
                if value is not None:
                    params[name] = value
            needed = {p.name for p in target.parameters if p.location == "path"}
            if needed and needed <= set(params):
                return target.path, {k: v for k, v in params.items() if k in needed}
        prefix = creator.path.rstrip("/") + "/"
        for path, family in by_path.items():
            match = re.fullmatch(re.escape(prefix) + r"\{([^{}/]+)\}", path)
            if not match or "GET" not in family:
                continue
            name = match[1]
            value = _guess_id(name, body, response)
            if value is None:
                continue
            params = dict(create.path_params)
            params[name] = value
            return path, params
        return None

    def link_target(self, link: dict) -> Operation | None:
        if isinstance(link.get("operationId"), str):
            return self.spec.find(link["operationId"])
        ref = link.get("operationRef")
        if isinstance(ref, str) and ref.startswith("#/paths/"):
            try:
                resolve_pointer(self.spec.raw, ref)
            except SchemaError:
                return None
            tokens = ref[len("#/paths/") :].split("/")
            if len(tokens) == 2:
                path = tokens[0].replace("~1", "/").replace("~0", "~")
                for op in self.spec.operations:
                    if op.path == path and op.method == tokens[1].upper():
                        return op
        return None


def _evaluate(expression: Any, create: Case, response: Response, body: Any) -> Any:
    """Evaluate the OpenAPI runtime expressions that links normally use."""
    if not isinstance(expression, str) or not expression.startswith("$"):
        return expression  # a constant
    try:
        if expression.startswith("$response.body#"):
            return resolve_pointer(body, expression[len("$response.body") :])
        if expression.startswith("$request.body#") and create.body is not NO_BODY:
            return resolve_pointer(create.body, expression[len("$request.body") :])
    except SchemaError:
        return None
    if expression.startswith("$request.path."):
        return create.path_params.get(expression[len("$request.path.") :])
    if expression.startswith("$request.query."):
        return create.query.get(expression[len("$request.query.") :])
    if expression.startswith("$response.header."):
        return response.header(expression[len("$response.header.") :])
    return None


def _guess_id(name: str, body: Any, response: Response) -> Any:
    if isinstance(body, dict):
        short = re.sub(r"^.*?_?(id|Id|ID)$", "id", name)
        for key in (name, "id", short, "uuid", "_id"):
            value = body.get(key)
            if isinstance(value, (str, int)) and not isinstance(value, bool) and value != "":
                return value
    location = response.header("Location")
    if location:
        tail = location.rstrip("/").rsplit("/", 1)[-1]
        if tail and "?" not in tail:
            return tail
    return None


def run(
    spec: Spec,
    client: Client,
    config: Config | None = None,
    progress: Callable[[str], None] | None = None,
) -> RunResult:
    """Test every selected operation and return the collected result."""
    config = config or Config()
    state = _Run(spec, client, config)
    started = time.perf_counter()
    try:
        ops = state.main_pass(progress)
        if config.stateful > 0:
            state.stateful_pass(ops, progress)
    finally:
        client.close()
        result = state.result
        result.duration_s = time.perf_counter() - started
        result.requests = client.requests_sent
        result.shrink_requests = state.shrink_requests
    order = {name: i for i, name in enumerate(CHECKS)}
    result.findings.sort(key=lambda f: (f.severity != ERROR, f.operation, order[f.check]))
    return result
