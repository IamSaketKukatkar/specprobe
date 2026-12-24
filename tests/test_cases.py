import json
import random

import pytest

from specprobe.cases import NO_BODY, Case, build_cases, classify, param_is_valid, to_texts
from specprobe.generator import CannotGenerate, Generator
from specprobe.loader import load_spec


def _spec(paths, **extra):
    return load_spec(
        {"openapi": "3.0.3", "info": {"title": "t", "version": "1"}, "paths": paths, **extra}
    )


SEARCH = {
    "/search/{kind}": {
        "get": {
            "parameters": [
                {
                    "name": "kind",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "string", "enum": ["a", "b"]},
                },
                {
                    "name": "q",
                    "in": "query",
                    "required": True,
                    "schema": {"type": "string", "minLength": 1, "maxLength": 8},
                },
                {
                    "name": "limit",
                    "in": "query",
                    "schema": {"type": "integer", "minimum": 1, "maximum": 50},
                },
                {
                    "name": "ids",
                    "in": "query",
                    "schema": {"type": "array", "items": {"type": "integer"}, "maxItems": 3},
                },
                {
                    "name": "X-Trace",
                    "in": "header",
                    "schema": {"type": "string", "pattern": "^[a-f0-9]{8}$"},
                },
            ],
            "responses": {"200": {"description": "ok"}},
        }
    }
}


def test_request_encoding_of_path_query_header_and_body(demo):
    op = _spec(SEARCH).operations[0]
    case = Case(
        op,
        path_params={"kind": "a b/c"},
        query={"q": "x&y=é", "ids": [1, 2], "limit": 5.0, "flag": True},
        headers={"X-Trace": "deadbeef"},
    )
    request = case.request()
    assert request.method == "GET"
    assert request.target == "/search/a%20b%2Fc?q=x%26y%3D%C3%A9&ids=1&ids=2&limit=5&flag=true"
    assert request.headers == {"X-Trace": "deadbeef"} and request.body is None
    post = next(o for o in demo.operations if o.label == "POST /items")
    body = Case(post, body={"name": "café \U0001f600", "n": None}).request()
    assert body.body == '{"name":"café \U0001f600","n":null}'.encode()
    assert body.headers["Content-Type"] == "application/json"
    assert Case(post, body=None).request().body == b"null", (
        "null is a real JSON body, not 'no body'"
    )


def test_to_texts():
    assert to_texts(True) == ["true"] and to_texts(None) == ["null"] and to_texts(1.5) == ["1.5"]
    assert to_texts(-0.0) == ["0"] and to_texts(2.0**70) == [str(2**70)]
    assert to_texts([1, "a"]) == ["1", "a"] and to_texts([]) == []
    assert to_texts({"a": 1}) is None and to_texts([[1]]) is None


def test_parameters_are_judged_by_their_text_form():
    gen = Generator(None, random.Random(0))
    integer = {"type": "integer", "minimum": 1}
    assert param_is_valid(7, integer, gen) and param_is_valid("7", integer, gen)
    assert not param_is_valid("abc", integer, gen) and not param_is_valid(1.5, integer, gen)
    assert not param_is_valid(0, integer, gen) and not param_is_valid("", integer, gen)
    assert param_is_valid(123, {"type": "string"}, gen), "123 is the text '123', a fine string"
    assert param_is_valid(True, {"type": "boolean"}, gen) and not param_is_valid(
        "yes", {"type": "boolean"}, gen
    )
    ids = {"type": "array", "items": {"type": "integer"}, "maxItems": 2}
    assert param_is_valid([1, 2], ids, gen) and not param_is_valid([1, "x"], ids, gen)
    assert not param_is_valid([1, 2, 3], ids, gen)
    assert not param_is_valid({"a": 1}, {"type": "object"}, gen)


def test_cases_are_deterministic_per_seed_and_differ_across_seeds():
    spec = _spec(SEARCH)
    op = spec.operations[0]

    def dump(seed):
        return [json.dumps(c.to_dict(), sort_keys=True) for c in build_cases(spec, op, seed, 80)]

    assert dump(5) == dump(5)
    assert dump(5) != dump(6)


def test_every_case_is_labelled_correctly_and_phases_are_interleaved(demo):
    for op in demo.operations:
        cases = build_cases(demo, op, seed=3, max_cases=60)
        gen = Generator(demo.raw, random.Random(0))
        assert cases and [c.index for c in cases] == list(range(len(cases)))
        for case in cases:
            assert classify(case, gen) == case.kind, str(case)
            assert (case.phase == "invalid") == (case.kind == "invalid")
        targets = [(c.request().target, c.request().body) for c in cases]
        assert len(set(targets)) == len(targets), "no request is sent twice"
    post = next(o for o in demo.operations if o.label == "POST /items")
    first = [c.phase for c in build_cases(demo, post, 1, 8)]
    assert set(first) == {"random", "boundary", "invalid", "hostile"}


def test_invalid_cases_include_missing_required_parts(demo):
    spec = _spec(SEARCH)
    labels = [c.label for c in build_cases(spec, spec.operations[0], 1, 500)]
    assert "query parameter q: missing required parameter" in labels
    assert "query parameter limit = above maximum" in labels
    assert "query parameter q = longer than maxLength" in labels
    assert not any("wrong type" in label and "parameter q" in label for label in labels)
    post = next(o for o in demo.operations if o.label == "POST /items")
    labels = [c.label for c in build_cases(demo, post, 1, 500)]
    assert "body: missing required body" in labels
    assert "body: name: missing required property" in labels
    assert "body: unknown extra property" in labels


def test_path_values_never_change_the_route():
    spec = _spec(
        {
            "/f/{name}": {
                "get": {
                    "parameters": [
                        {
                            "name": "name",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        }
    )
    for case in build_cases(spec, spec.operations[0], 2, 300):
        target = case.request().target
        tail = target[len("/f/") :]
        assert (
            tail
            and "/" not in tail
            and tail not in (".", "..")
            and "%2F" not in tail
            and "%00" not in tail
        )


def test_header_values_are_always_sendable():
    spec = _spec(
        {
            "/h": {
                "get": {
                    "parameters": [
                        {
                            "name": "X-Note",
                            "in": "header",
                            "required": True,
                            "schema": {"type": "string"},
                        }
                    ],
                    "responses": {"200": {"description": "ok"}},
                }
            }
        }
    )
    for case in build_cases(spec, spec.operations[0], 2, 300):
        for value in case.request().headers.values():
            assert value.isascii() and value.isprintable() and value == value.strip()


def test_operation_with_no_parameters_yields_one_case(demo):
    health = next(o for o in demo.operations if o.label == "GET /health")
    assert len(build_cases(demo, health, 1, 100)) == 1


def test_unsatisfiable_operation_raises_and_skipped_operation_is_empty():
    spec = _spec(
        {
            "/x": {
                "post": {
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"type": "integer", "minimum": 2, "maximum": 1}
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            },
            "/y/{gone}": {"get": {"responses": {"200": {"description": "ok"}}}},
        }
    )
    with pytest.raises(CannotGenerate):
        build_cases(spec, spec.operations[0])
    assert build_cases(spec, spec.operations[1]) == []


def test_optional_body_can_be_absent():
    spec = _spec(
        {
            "/x": {
                "post": {
                    "requestBody": {
                        "content": {"application/json": {"schema": {"type": "object"}}}
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        }
    )
    cases = build_cases(spec, spec.operations[0], 1, 30)
    assert any(c.body is NO_BODY and c.kind == "valid" for c in cases)
    assert any(c.body is not NO_BODY for c in cases)
