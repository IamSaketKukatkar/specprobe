import json

import pytest

import specprobe
from specprobe.client import SafetyError
from specprobe.demo_server import DemoServer, demo_spec
from specprobe.loader import SpecError

CASES = list(specprobe.cases(demo_spec(), seed=2, max_cases=6))


@pytest.fixture(scope="module")
def server():
    with DemoServer() as running:
        yield running


@pytest.mark.parametrize("case", CASES, ids=str)
def test_generated_cases_pass_against_the_correct_server(case, server):
    """This is the exact pattern the README shows for use in a real suite."""
    response = case.call(server.url)
    case.assert_conforms(response)


def test_cases_cover_every_operation_and_can_be_filtered():
    assert len({c.case.operation.label for c in CASES}) == 9
    only = list(specprobe.cases(demo_spec(), operation="POST /orders", max_cases=5))
    assert len(only) == 5 and all(c.case.operation.label == "POST /orders" for c in only)
    by_id = list(specprobe.cases(demo_spec(), operation="createOrder", max_cases=5))
    assert [str(c) for c in by_id] == [str(c) for c in only]
    assert list(specprobe.cases(demo_spec(), operation="GET /nothing")) == []


def test_assert_conforms_fails_with_a_readable_message():
    with DemoServer(frozenset({"empty-array-crash"})) as buggy:
        cases = specprobe.cases(demo_spec(), operation="POST /stats", max_cases=40)
        failures = []
        for case in cases:
            try:
                case.assert_conforms(case.call(buggy.url))
            except AssertionError as exc:
                failures.append(str(exc))
    assert (
        failures
        and "server-error: server answered 500" in failures[0]
        and "POST /stats" in failures[0]
    )


def test_call_obeys_the_loopback_rule():
    with pytest.raises(SafetyError):
        CASES[0].call("https://api.example.com")


def test_load_accepts_path_dict_and_spec(tmp_path):
    path = tmp_path / "s.json"
    path.write_text(json.dumps(demo_spec()), encoding="utf-8")
    from_path = specprobe.load(path)
    assert specprobe.load(from_path) is from_path
    assert len(specprobe.load(demo_spec()).operations) == len(from_path.operations) == 9


def test_check_response_for_responses_obtained_elsewhere():
    spec = demo_spec()
    good = json.dumps(
        {"id": 1, "name": "x", "price": 1, "quantity": 1, "category": "tool", "tags": []}
    )
    assert (
        specprobe.check_response(spec, "get", "/items/{itemId}", 200, "application/json", good)
        == []
    )
    problems = specprobe.check_response(
        spec, "GET", "/items/{itemId}", 200, "application/json", b'{"id": 1}'
    )
    assert (
        len(problems) == 1
        and problems[0].startswith("response-schema:")
        and "'name' is missing" in problems[0]
    )
    assert specprobe.check_response(spec, "GET", "/items/{itemId}", 302, "", b"")[0].startswith(
        "undocumented-status"
    )
    assert specprobe.check_response(spec, "GET", "/items/{itemId}", 404, "text/html", "<p>no</p>")[
        0
    ].startswith("content-type")
    with pytest.raises(SpecError, match="not in the description"):
        specprobe.check_response(spec, "PATCH", "/items/{itemId}", 200, "", b"")
