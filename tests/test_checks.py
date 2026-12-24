import json

import pytest

from specprobe.cases import Case
from specprobe.checks import CHECKS, run_checks
from specprobe.client import Response
from specprobe.loader import load_spec
from specprobe.validator import Validator

DOC = {
    "openapi": "3.0.3",
    "info": {"title": "t", "version": "1"},
    "paths": {
        "/things/{id}": {
            "get": {
                "parameters": [
                    {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}}
                ],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["id", "name"],
                                    "properties": {
                                        "id": {"type": "integer"},
                                        "name": {"type": "string"},
                                        "tags": {"type": "array", "items": {"type": "string"}},
                                    },
                                    "additionalProperties": False,
                                }
                            }
                        },
                    },
                    "204": {"description": "nothing"},
                    "404": {"description": "missing", "content": {"application/problem+json": {}}},
                    "4XX": {"description": "client error", "content": {"text/*": {}}},
                },
            },
            "delete": {"responses": {"default": {"description": "anything"}}},
            "head": {
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {"application/json": {"schema": {"type": "object"}}},
                    }
                }
            },
        }
    },
}
SPEC = load_spec(DOC)
GET, DELETE, HEAD = SPEC.operations[0], SPEC.operations[1], SPEC.operations[2]


def check(
    status,
    body=b"",
    content_type="application/json",
    *,
    op=GET,
    kind="valid",
    elapsed=5.0,
    truncated=False,
    label="random valid input",
):
    raw = json.dumps(body).encode() if not isinstance(body, bytes) else body
    headers = [("Content-Type", content_type)] if content_type else []
    response = Response(status, headers, raw, elapsed, truncated)
    case = Case(op, path_params={"id": 1}, kind=kind, label=label)
    failures = run_checks(
        case, response, Validator(SPEC.raw), enabled=frozenset(CHECKS), time_budget_ms=1000
    )
    return {f.check: f for f in failures}


def test_a_conforming_response_has_no_failures():
    assert check(200, {"id": 1, "name": "x", "tags": ["a"]}) == {}
    assert check(204) == {}
    assert check(200, {"id": 1, "name": "x"}, "application/json; charset=utf-8") == {}


@pytest.mark.parametrize("status", [500, 502, 503, 599])
def test_any_5xx_is_a_server_error(status):
    found = check(status, {"detail": "boom"})
    assert set(found) == {"server-error"} and str(status) in found["server-error"].message


def test_server_errors_group_by_the_part_of_the_request_that_caused_them():
    a = check(500, label="body: name: emoji")["server-error"].signature
    b = check(500, label="body: name: CJK text")["server-error"].signature
    c = check(500, label="path parameter id = 2^63")["server-error"].signature
    d = check(500, label="stateful: body: name: emoji")["server-error"].signature
    assert a == b == d and a != c


def test_undocumented_status_respects_ranges_and_default():
    assert "undocumented-status" in check(201, {"id": 1, "name": "x"})
    assert "undocumented-status" in check(302, b"")
    assert "undocumented-status" not in check(418, b"teapot", "text/plain"), "4XX covers it"
    assert check(500, b"", op=DELETE).keys() == {"server-error"}
    assert check(302, b"", op=DELETE) == {}, "'default' documents every status"


def test_response_schema_violations_are_explained():
    found = check(200, {"id": "1", "extra": True})
    message = found["response-schema"].message
    assert (
        "expected integer" in message
        and "'name' is missing" in message
        and "'extra' is not allowed" in message
    )
    first = check(200, {"id": 1, "name": "x", "tags": ["a", 5]})["response-schema"]
    second = check(200, {"id": 1, "name": "x", "tags": [7]})["response-schema"]
    assert first.signature == second.signature == "200 type /tags/*"


def test_body_that_claims_json_but_is_not():
    assert "does not parse" in check(200, b"<html>oops</html>")["response-schema"].message
    assert "does not parse" in check(200, b"\xff\xfe")["response-schema"].message
    assert "empty body" in check(200, b"")["response-schema"].message


def test_truncated_bodies_and_head_requests_are_not_schema_checked():
    assert check(200, b'{"id": 1, "na', truncated=True) == {}
    assert check(200, b"", op=HEAD) == {}


def test_content_type_check():
    found = check(200, b"<html></html>", "text/html")
    assert set(found) == {"content-type"} and "text/html" in found["content-type"].message
    assert "no Content-Type header" in check(200, b"{}", "")["content-type"].message
    assert check(404, {"title": "gone"}, "application/problem+json") == {}
    assert check(404, {"title": "gone"}, "application/json") == {}, (
        "any JSON type matches a documented JSON type"
    )
    assert check(418, b"bad", "text/plain") == {}, "text/* range"
    assert "content-type" in check(418, b"{}", "application/json")


def test_invalid_accepted_and_valid_rejected():
    body = {"id": 1, "name": "x"}
    assert "invalid-accepted" in check(200, body, kind="invalid", label="body: qty: below minimum")
    assert "invalid-accepted" in check(204, kind="invalid")
    assert "invalid-accepted" not in check(400, b"no", "text/plain", kind="invalid")
    assert "invalid-accepted" not in check(404, {}, kind="invalid")
    assert check(400, b"no", "text/plain", kind="valid").keys() == {"valid-rejected"}
    assert "valid-rejected" in check(422, b"no", "text/plain", kind="valid")
    assert "valid-rejected" not in check(404, {}, kind="valid"), "404 for a random id is normal"


def test_slow_response_and_severity_levels():
    found = check(200, {"id": 1, "name": "x"}, elapsed=1500.0)
    assert set(found) == {"slow-response"} and found["slow-response"].severity == "warning"
    assert check(500, {})["server-error"].severity == "error"


def test_disabled_checks_do_not_fire():
    response = Response(500, [("Content-Type", "text/html")], b"x", 9999.0)
    case = Case(GET, kind="invalid")
    only = run_checks(
        case, response, Validator(SPEC.raw), enabled=frozenset({"slow-response"}), time_budget_ms=10
    )
    assert [f.check for f in only] == ["slow-response"]


def test_broken_response_schema_is_reported_not_raised():
    doc = json.loads(json.dumps(DOC))
    doc["paths"]["/things/{id}"]["get"]["responses"]["200"]["content"]["application/json"][
        "schema"
    ] = {"type": "object", "properties": {"id": {"pattern": "("}}}
    spec = load_spec(doc)
    response = Response(200, [("Content-Type", "application/json")], b'{"id": "x"}', 1.0)
    failures = run_checks(
        Case(spec.operations[0]),
        response,
        Validator(spec.raw),
        enabled=frozenset(CHECKS),
        time_budget_ms=1e9,
    )
    assert [f.check for f in failures] == [
        "response-schema"
    ] and "could not be applied" in failures[0].message
