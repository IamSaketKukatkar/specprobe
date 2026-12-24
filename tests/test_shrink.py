import json
import random

import pytest

from specprobe.cases import NO_BODY, Case, classify
from specprobe.generator import Generator
from specprobe.loader import load_spec
from specprobe.shrink import case_rank, shrink, shrink_value

SPEC = load_spec(
    {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "paths": {
            "/orders/{id}": {
                "post": {
                    "parameters": [
                        {
                            "name": "id",
                            "in": "path",
                            "required": True,
                            "schema": {"type": "integer", "minimum": 1},
                        },
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1, "maximum": 50},
                        },
                        {"name": "note", "in": "query", "schema": {"type": "string"}},
                        {"name": "X-Flag", "in": "header", "schema": {"type": "string"}},
                    ],
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["name"],
                                    "properties": {
                                        "name": {"type": "string", "minLength": 1},
                                        "qty": {"type": "integer"},
                                        "tags": {"type": "array", "items": {"type": "string"}},
                                        "meta": {"type": "object"},
                                    },
                                }
                            }
                        },
                    },
                    "responses": {"200": {"description": "ok"}},
                }
            }
        },
    }
)
OP = SPEC.operations[0]
GEN = Generator(SPEC.raw, random.Random(0))


def big_case():
    return Case(
        OP,
        path_params={"id": 4711},
        query={"limit": 37, "note": "hello world"},
        headers={"X-Flag": "abc"},
        body={
            "name": "Zo\u00eb \u00d8rsted",
            "qty": 912,
            "tags": ["red", "green", "blue"],
            "meta": {"a": {"b": [1, 2, 3]}},
        },
    )


def test_shrink_value_candidates_are_simpler_and_cover_each_type():
    assert (
        list(shrink_value(0)) == []
        and list(shrink_value("")) == []
        and list(shrink_value(None)) == []
    )
    assert list(shrink_value(True)) == [False] and list(shrink_value(False)) == []
    assert list(shrink_value(100)) == [0, 50, 99] and list(shrink_value(-7)) == [0, -3, -6]
    assert list(shrink_value(2.5)) == [0, 2, 1.25]
    assert list(shrink_value("abcd"))[:4] == ["", "a", "ab", "cd"]
    assert (
        [] in list(shrink_value([1, 2]))
        and [1] in list(shrink_value([1, 2]))
        and [2] in list(shrink_value([1, 2]))
    )
    assert {"a": 1} in list(shrink_value({"a": 1, "b": 2})) and {"a": 0, "b": 2} in list(
        shrink_value({"a": 1, "b": 2})
    )


def test_shrinks_to_the_single_character_that_matters():
    def fails(case):
        return case.body is not NO_BODY and any(ord(ch) > 127 for ch in case.body.get("name", ""))

    minimal, used = shrink(big_case(), fails, GEN, budget=200)
    assert minimal.body == {"name": "\u00d8"} or minimal.body == {"name": "\u00eb"}
    assert minimal.query == {} and minimal.headers == {} and minimal.path_params == {"id": 1}
    assert 0 < used <= 200


def test_shrinks_a_number_to_the_exact_threshold():
    def fails(case):
        return case.path_params["id"] >= 1000

    minimal, _ = shrink(big_case(), fails, GEN, budget=400)
    assert minimal.path_params == {"id": 1000}
    assert minimal.body == {"name": "a"}


def test_shrinking_keeps_valid_requests_valid_and_invalid_ones_invalid():
    seen = []

    def always(case):
        seen.append(case)
        return True

    minimal, _ = shrink(big_case(), always, GEN, budget=300)
    assert all(classify(c, GEN) == "valid" for c in seen)
    assert minimal.body == {"name": "a"}, "name is required and must stay non-empty"
    invalid = big_case()
    invalid.query["limit"] = 51
    invalid.kind = "invalid"
    seen.clear()
    minimal, _ = shrink(invalid, always, GEN, budget=300)
    assert all(classify(c, GEN) == "invalid" for c in seen)
    assert classify(minimal, GEN) == "invalid"


def test_budget_is_respected_and_nothing_is_sent_twice():
    sent = []

    def never(case):
        sent.append(json.dumps(case.to_dict(), sort_keys=True))
        return False

    minimal, used = shrink(big_case(), never, GEN, budget=15)
    assert used == 15 == len(sent) and len(set(sent)) == 15
    assert minimal.to_dict() == big_case().to_dict()
    assert shrink(big_case(), never, GEN, budget=0)[1] == 0


def test_shrinking_always_terminates_and_never_grows():
    rng = random.Random(4)

    def flaky(case):
        return rng.random() < 0.6

    start = big_case()
    minimal, used = shrink(start, flaky, GEN, budget=5000)
    assert case_rank(minimal) <= case_rank(start) and used < 5000


def test_path_values_stay_routable_while_shrinking():
    spec = load_spec(
        {
            "openapi": "3.0.3",
            "info": {"title": "t", "version": "1"},
            "paths": {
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
            },
        }
    )
    seen = []

    def always(case):
        seen.append(case.path_params["name"])
        return True

    minimal, _ = shrink(
        Case(spec.operations[0], path_params={"name": "report-2024.final"}),
        always,
        Generator(spec.raw, random.Random(0)),
        100,
    )
    assert minimal.path_params == {"name": "a"} and "" not in seen and "." not in seen


@pytest.mark.parametrize(
    "value", [10**40, -(2**63) - 1, 1e308, "\U0001f600" * 50, [[[]]], {"a": {"b": {"c": None}}}]
)
def test_shrink_value_handles_extreme_inputs(value):
    for candidate in shrink_value(value):
        json.dumps(candidate)
