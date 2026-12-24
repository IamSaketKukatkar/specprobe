"""The contract checks run on every response."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .cases import Case
from .client import Response
from .loader import ResponseDef, is_json_media
from .validator import SchemaError, Validator

__all__ = ["CHECKS", "Failure", "run_checks", "ERROR", "WARNING"]

ERROR = "error"
WARNING = "warning"

# id -> (severity, one-line meaning)
CHECKS: dict[str, tuple[str, str]] = {
    "server-error": (ERROR, "the server answered 5xx"),
    "no-response": (ERROR, "the server did not answer (timeout or dropped connection)"),
    "undocumented-status": (ERROR, "the status code is not in the description"),
    "content-type": (ERROR, "the Content-Type is not the documented one"),
    "response-schema": (ERROR, "the response body does not match the documented schema"),
    "invalid-accepted": (ERROR, "an input the description forbids was accepted with 2xx"),
    "created-not-found": (ERROR, "a resource that was just created cannot be fetched"),
    "use-after-delete": (ERROR, "a resource can still be fetched after it was deleted"),
    "valid-rejected": (WARNING, "an input the description allows was refused with 400/422"),
    "get-not-stable": (WARNING, "the same GET sent twice gave two different answers"),
    "slow-response": (WARNING, "the response took longer than the time budget"),
}


@dataclass(frozen=True)
class Failure:
    check: str
    message: str
    signature: str  # failures with the same signature are the same finding

    @property
    def severity(self) -> str:
        return CHECKS[self.check][0]


def _schema_for(definition: ResponseDef, content_type: str) -> tuple[bool, object]:
    """(documented?, schema) for a response media type, honouring ``*/*`` ranges."""
    content = definition.content
    if content_type in content:
        return True, content[content_type]
    for media, schema in content.items():
        if media == "*/*" or (media.endswith("/*") and content_type.startswith(media[:-1])):
            return True, schema
    if is_json_media(content_type):
        for media, schema in content.items():
            if is_json_media(media):
                return True, schema
    return False, None


def _generic(path: str) -> str:
    """/items/3/name -> /items/*/name, so the same mistake groups together."""
    return re.sub(r"/\d+(?=/|$)", "/*", path)


def _where(label: str) -> str:
    """Which part of the request a case label is about.

    "body: name: emoji" -> "body: name"; "query parameter limit = zero" ->
    "query parameter limit". Two crashes caused through different parts of the
    request are reported as two findings instead of being merged into one.
    """
    label = label.removeprefix("stateful: ")
    if " = " in label and not label.startswith("body"):
        return label.split(" = ", 1)[0]
    parts = label.split(": ")
    return ": ".join(parts[:-1]) if len(parts) > 1 else label.split(" (")[0]


def run_checks(
    case: Case,
    response: Response,
    validator: Validator,
    *,
    enabled: frozenset[str] | set[str],
    time_budget_ms: float,
) -> list[Failure]:
    """Compare one response with the description; return every broken promise."""
    op = case.operation
    status = response.status
    out: list[Failure] = []

    def fail(check: str, message: str, signature: str) -> None:
        if check in enabled:
            out.append(Failure(check, message, signature))

    if status >= 500:
        fail(
            "server-error",
            f"server answered {status} to a {case.kind} request ({case.label})",
            f"{status} {_where(case.label)}",
        )

    definition = op.response_for(status)
    if definition is None and op.responses and status < 500:
        documented = ", ".join(sorted(op.responses))
        fail(
            "undocumented-status",
            f"status {status} is not documented (documented: {documented})",
            str(status),
        )

    has_body = bool(response.body) and op.method != "HEAD"
    if definition is not None and definition.content and has_body:
        content_type = response.content_type
        documented, schema = _schema_for(definition, content_type)
        if not documented:
            wanted = ", ".join(sorted(definition.content))
            got = content_type or "no Content-Type header"
            fail(
                "content-type",
                f"status {status} came back as {got}, documented: {wanted}",
                f"{status} {content_type}",
            )
        elif schema is not None and is_json_media(content_type) and not response.truncated:
            parsed, value = response.json()
            if not parsed:
                fail(
                    "response-schema",
                    f"status {status} body says it is JSON but does not parse",
                    f"{status} not-json",
                )
            else:
                try:
                    violations = validator.validate(value, schema, limit=5)
                except SchemaError as exc:
                    violations = []
                    fail(
                        "response-schema",
                        f"the schema for status {status} could not be applied: {exc}",
                        f"{status} broken-schema",
                    )
                if violations:
                    first = violations[0]
                    shown = "; ".join(str(v) for v in violations[:3])
                    more = f" (+{len(violations) - 3} more)" if len(violations) > 3 else ""
                    fail(
                        "response-schema",
                        f"status {status} body breaks the schema: {shown}{more}",
                        f"{status} {first.keyword} {_generic(first.path)}",
                    )
    elif definition is not None and definition.content and not has_body:
        if op.method != "HEAD" and status not in (204, 304) and status < 500:
            if any(schema is not None for schema in definition.content.values()):
                fail(
                    "response-schema",
                    f"status {status} has an empty body but a body is documented",
                    f"{status} empty-body",
                )

    if case.kind == "invalid" and 200 <= status < 300:
        fail(
            "invalid-accepted",
            f"invalid input was accepted with {status} ({case.label})",
            case.label,
        )
    if case.kind == "valid" and status in (400, 422):
        fail(
            "valid-rejected",
            f"valid input was refused with {status} ({case.label})",
            case.label,
        )
    if response.elapsed_ms > time_budget_ms:
        fail(
            "slow-response",
            f"took {response.elapsed_ms:.0f} ms, budget is {time_budget_ms:g} ms",
            "slow",
        )
    return out
