"""Turn one API operation into a list of concrete test requests ("cases")."""

from __future__ import annotations

import json
import math
import random
import re
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import quote

from .generator import CannotGenerate, Generator
from .loader import Operation, Parameter, Spec
from .validator import SchemaError, Validator

__all__ = ["NO_BODY", "Case", "Request", "build_cases", "classify", "param_is_valid", "PHASES"]

PHASES = ("random", "boundary", "invalid", "hostile")
_INT = re.compile(r"^-?(0|[1-9][0-9]*)\Z")
_NUM = re.compile(r"^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][-+]?[0-9]+)?\Z")
_UNSAFE_IN_PATH = re.compile(r"[/\\?#%\x00-\x1f\x7f]")
_HEADER_SAFE = re.compile(r"^[\x21-\x7e]([\x20-\x7e]*[\x21-\x7e])?\Z")


class _NoBody:
    """Marker for "this request has no body" (``None`` is a real JSON value)."""

    def __repr__(self) -> str:
        return "NO_BODY"

    def __bool__(self) -> bool:
        return False


NO_BODY = _NoBody()


@dataclass(frozen=True)
class Request:
    """The exact bytes-on-the-wire view of a case."""

    method: str
    target: str  # path plus query string, already percent-encoded
    headers: dict[str, str]
    body: bytes | None


@dataclass
class Case:
    """One generated request and what the description says about it."""

    operation: Operation
    path_params: dict[str, Any] = field(default_factory=dict)
    query: dict[str, Any] = field(default_factory=dict)
    headers: dict[str, Any] = field(default_factory=dict)
    body: Any = NO_BODY
    kind: str = "valid"  # "valid": must be accepted. "invalid": must be refused.
    phase: str = "random"
    label: str = "random valid input"
    index: int = 0

    def __str__(self) -> str:
        return f"{self.operation.label} #{self.index} [{self.kind}] {self.label}"

    def copy(self, **changes: Any) -> Case:
        base = replace(
            self,
            path_params=dict(self.path_params),
            query=dict(self.query),
            headers=dict(self.headers),
        )
        return replace(base, **changes) if changes else base

    def request(self) -> Request:
        path = self.operation.path
        for name, value in self.path_params.items():
            text = ",".join(to_texts(value) or [""])
            path = path.replace("{" + name + "}", quote(text, safe=""))
        pairs = []
        for name, value in self.query.items():
            for text in to_texts(value) or []:
                pairs.append(f"{quote(name, safe='')}={quote(text, safe='')}")
        target = path + ("?" + "&".join(pairs) if pairs else "")
        headers = {name: ",".join(to_texts(value) or [""]) for name, value in self.headers.items()}
        body = None
        if self.body is not NO_BODY:
            text = json.dumps(self.body, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
            body = text.encode("utf-8")
            headers["Content-Type"] = self.operation.body_media_type or "application/json"
        return Request(self.operation.method, target, headers, body)

    def to_dict(self) -> dict:
        out: dict[str, Any] = {
            "operation": self.operation.label,
            "kind": self.kind,
            "phase": self.phase,
            "label": self.label,
            "index": self.index,
            "path_params": self.path_params,
            "query": self.query,
            "headers": self.headers,
        }
        if self.body is not NO_BODY:
            out["body"] = self.body
        return out


def to_texts(value: Any) -> list[str] | None:
    """How a parameter value is written in a URL or header (None: cannot be)."""
    if isinstance(value, list):
        out = []
        for item in value:
            if isinstance(item, (list, dict)):
                return None
            out.append(_text(item))
        return out
    if isinstance(value, dict):
        return None
    return [_text(value)]


def _text(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        if math.isfinite(value) and value == int(value):
            return str(int(value))  # 5.0 travels as "5", like any client would send it
        return repr(value)
    return str(value)


def _candidates(text: str) -> list[Any]:
    """Every JSON value a server could reasonably read this text as."""
    out: list[Any] = [text]
    if _INT.match(text):
        out.append(int(text))
    elif _NUM.match(text):
        try:
            out.append(float(text))
        except (ValueError, OverflowError):
            pass
    if text in ("true", "false"):
        out.append(text == "true")
    return out


def param_is_valid(value: Any, schema: Any, gen: Generator) -> bool:
    """Would the *text* form of ``value`` satisfy ``schema``?

    Parameters travel as text, so ``7`` and ``"7"`` look identical to the
    server. A value only counts as invalid if no reading of its text fits.
    """
    texts = to_texts(value)
    if texts is None:
        return False
    try:
        flat = gen.resolve(schema)
    except SchemaError:
        return True
    types = flat.get("type") if isinstance(flat, dict) else None
    names = types if isinstance(types, list) else [types]
    if "array" in names and isinstance(flat, dict):
        items = flat.get("items", True)
        decoded = []
        for text in texts:
            options = _candidates(text)
            fit = [c for c in options if not isinstance(items, list) and gen.ok(c, items)]
            decoded.append(fit[0] if fit else options[0])
        return gen.ok(decoded, schema)
    if isinstance(value, list):
        return len(texts) == 1 and any(gen.ok(c, schema) for c in _candidates(texts[0]))
    return any(gen.ok(c, schema) for c in _candidates(texts[0]))


def classify(case: Case, gen: Generator) -> str:
    """ "valid" if the description allows this request, else "invalid"."""
    op = case.operation
    stores = {"path": case.path_params, "query": case.query, "header": case.headers}
    for param in op.parameters:
        store = stores[param.location]
        if param.name not in store:
            if param.required:
                return "invalid"
            continue
        if not param_is_valid(store[param.name], param.schema, gen):
            return "invalid"
    if case.body is NO_BODY:
        return "invalid" if op.body_required and op.body_schema is not None else "valid"
    if op.body_schema is not None and not gen.ok(case.body, op.body_schema):
        return "invalid"
    return "valid"


def _sendable(param: Parameter, value: Any) -> bool:
    """Can this value be put on the wire without changing what the request means?"""
    texts = to_texts(value)
    if not texts:
        return False  # nested values and empty lists have no text form
    if param.location == "path":
        text = ",".join(texts)
        return bool(text) and text not in (".", "..") and not _UNSAFE_IN_PATH.search(text)
    if param.location == "header":
        return bool(_HEADER_SAFE.match(",".join(texts)))
    return True


_TYPE_LABELS = ("wrong type", "null instead")


def _is_text_schema(schema: Any, gen: Generator) -> bool:
    try:
        flat = gen.resolve(schema)
    except SchemaError:
        return False
    return isinstance(flat, dict) and flat.get("type") == "string"


class _Builder:
    def __init__(self, spec: Spec, op: Operation, seed: int) -> None:
        self.op = op
        self.rng = random.Random(f"specprobe|{seed}|{op.method}|{op.path}")
        self.gen = Generator(spec.raw, self.rng)
        self.validator = Validator(spec.raw)

    def param_value(self, param: Parameter) -> Any:
        for _ in range(30):
            value = self.gen.valid(param.schema)
            if _sendable(param, value) and param_is_valid(value, param.schema, self.gen):
                return value
        raise CannotGenerate(f"no usable value for {param.location} parameter {param.name!r}")

    def base(self, optional: float) -> Case:
        op = self.op
        case = Case(operation=op)
        stores = {"path": case.path_params, "query": case.query, "header": case.headers}
        for param in op.parameters:
            if param.required or self.rng.random() < optional:
                try:
                    stores[param.location][param.name] = self.param_value(param)
                except CannotGenerate:
                    if param.required:
                        raise
        if op.body_schema is not None and (op.body_required or self.rng.random() < optional):
            case.body = self.gen.valid(op.body_schema)
        return case

    def slots(self) -> list[tuple[str, Parameter | None, Any]]:
        out: list[tuple[str, Parameter | None, Any]] = [
            (f"{p.location} parameter {p.name}", p, p.schema) for p in self.op.parameters
        ]
        if self.op.body_schema is not None:
            out.append(("body", None, self.op.body_schema))
        return out

    def put(self, case: Case, param: Parameter | None, value: Any) -> Case | None:
        new = case.copy()
        if param is None:
            new.body = value
            return new
        if not _sendable(param, value):
            return None
        {"path": new.path_params, "query": new.query, "header": new.headers}[param.location][
            param.name
        ] = value
        return new

    def current(self, case: Case, param: Parameter | None) -> Any:
        if param is None:
            return case.body
        store = {"path": case.path_params, "query": case.query, "header": case.headers}
        return store[param.location].get(param.name, NO_BODY)

    def variants(self, phase: str) -> list[Case]:
        out: list[Case] = []
        want = "invalid" if phase == "invalid" else "valid"
        try:
            base = self.base(optional=0.0)
        except (CannotGenerate, SchemaError):
            return out
        for where, param, schema in self.slots():
            try:
                if phase == "boundary":
                    pairs = self.gen.boundaries(schema)
                elif phase == "hostile":
                    pairs = self.gen.hostile(schema)
                else:
                    value = self.current(base, param)
                    if value is NO_BODY:
                        value = self.param_value(param) if param else self.gen.valid(schema)
                    pairs = self.gen.mutations(schema, value)
            except (CannotGenerate, SchemaError):
                continue
            for label, value in pairs:
                if param is not None and phase == "invalid" and label.startswith(_TYPE_LABELS):
                    if _is_text_schema(schema, self.gen):
                        continue  # every parameter is text on the wire; "wrong type" means nothing
                case = self.put(base, param, value)
                if case is None:
                    continue
                sep = ": " if where == "body" else " = "
                case.label = f"{where}{sep}{label}"
                case.phase = phase
                out.append(case)
        if phase == "invalid":
            for param in self.op.parameters:
                if param.required and param.location != "path":
                    case = base.copy(phase=phase)
                    store = case.query if param.location == "query" else case.headers
                    store.pop(param.name, None)
                    case.label = (
                        f"{param.location} parameter {param.name}: missing required parameter"
                    )
                    out.append(case)
            if self.op.body_required and self.op.body_schema is not None:
                out.append(
                    base.copy(body=NO_BODY, phase=phase, label="body: missing required body")
                )
        kept = []
        seen: set[str] = set()
        for case in out:
            case.kind = classify(case, self.gen)
            key = json.dumps(case.to_dict(), sort_keys=True, default=repr)
            if case.kind == want and key not in seen:
                seen.add(key)
                kept.append(case)
        return kept

    def randoms(self, count: int) -> list[Case]:
        out = []
        for i in range(count):
            optional = 0.0 if i == 0 else 1.0 if i == 1 else 0.5
            try:
                case = self.base(optional)
            except (CannotGenerate, SchemaError):
                continue
            case.label = (
                "random valid input (required parts only)"
                if i == 0
                else "random valid input (every part)"
                if i == 1
                else "random valid input"
            )
            case.kind = classify(case, self.gen)
            if case.kind == "valid":
                out.append(case)
        return out


def build_cases(spec: Spec, op: Operation, seed: int = 0, max_cases: int = 100) -> list[Case]:
    """Deterministically build up to ``max_cases`` requests for one operation.

    The four phases (random, boundary, invalid, hostile) are interleaved, so a
    small budget still gets some of each. Raises :class:`CannotGenerate` when
    not even one valid request can be built.
    """
    if op.skip_reason:
        return []
    builder = _Builder(spec, op, seed)
    builder.base(optional=0.0)  # fail early, with a reason, if nothing can be generated
    builder = _Builder(spec, op, seed)
    queues = {
        "boundary": builder.variants("boundary"),
        "invalid": builder.variants("invalid"),
        "hostile": builder.variants("hostile"),
    }
    fixed = sum(len(q) for q in queues.values())
    queues["random"] = builder.randoms(max(2, max_cases - min(fixed, max_cases * 3 // 4)))
    out: list[Case] = []
    seen: set[tuple] = set()
    position = dict.fromkeys(PHASES, 0)
    while len(out) < max_cases:
        progressed = False
        for phase in PHASES:
            queue = queues[phase]
            if position[phase] < len(queue) and len(out) < max_cases:
                case = queue[position[phase]]
                position[phase] += 1
                progressed = True
                request = case.request()
                key = (request.target, request.body, tuple(sorted(request.headers.items())))
                if key in seen:
                    continue  # the same bytes would be sent twice
                seen.add(key)
                case.index = len(out)
                out.append(case)
        if not progressed:
            break
    return out
