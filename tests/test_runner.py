import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from specprobe.client import Client
from specprobe.demo_server import BUGS, DemoServer
from specprobe.loader import load_spec
from specprobe.runner import Config, run

# The smallest slice of the API that can show each planted bug (keeps tests fast).
SCOPE = {
    "limit-off-by-one": "GET /items$",
    "unicode-500": "POST /items$",
    "missing-field": "POST /items$",
    "wrong-status": "/items",
    "negative-quantity": "POST /orders",
    "leak-field": "GET /items$",
    "empty-array-crash": "POST /stats",
    "html-404": "GET /items/",
    "null-crash": "POST /items$",
    "use-after-delete": "/items",
    "ignores-enum": "GET /search",
    "rejects-max-length": "POST /items$",
}


def _run(spec, bugs=frozenset(), **options):
    options.setdefault("time_budget_ms", 60_000)  # timing is not what these tests are about
    with DemoServer(frozenset(bugs)) as server:
        return run(spec, Client(server.url, rate=0), Config(**options))


def test_correct_server_has_zero_findings(demo):
    result = _run(demo, seed=1)
    assert result.findings == []
    assert result.requests > 500 and result.cases_generated > 500
    assert len(result.operations) == 9 and all(op.cases > 0 for op in result.operations)
    statuses = {code for op in result.operations for code in op.statuses}
    assert statuses <= {200, 201, 204, 400, 404}, "a correct server never answers 5xx"
    assert sum(op.invalid_cases for op in result.operations) > 50


@pytest.mark.parametrize("bug", sorted(BUGS))
def test_each_planted_bug_is_found(demo, bug):
    _, operation, check = BUGS[bug]
    result = _run(demo, {bug}, seed=1, include=SCOPE[bug])
    hits = [f for f in result.findings if f.operation == operation and f.check == check]
    assert hits, [(f.operation, f.check) for f in result.findings]
    assert hits[0].curl.startswith("curl -sS -i -X ") and "def test_" in hits[0].pytest


def test_same_seed_gives_the_same_findings_and_requests(demo):
    def summary(seed):
        result = _run(demo, {"unicode-500", "limit-off-by-one"}, seed=seed, include="/items$")
        rows = [
            (
                f.operation,
                f.check,
                f.signature,
                f.count,
                f.found_at_request,
                json.dumps(f.minimal, sort_keys=True),
            )
            for f in result.findings
        ]
        return rows, result.requests

    assert summary(7) == summary(7)


def test_shrinking_produces_the_minimal_request(demo):
    result = _run(
        demo,
        {"unicode-500", "limit-off-by-one", "negative-quantity"},
        seed=2,
        include="GET /items$|POST /items$|POST /orders",
    )
    by_check = {(f.operation, f.check): f for f in result.findings}
    crash = by_check[("POST /items", "server-error")]
    name = crash.minimal["body"]["name"]
    assert len(name) == 1 and ord(name) > 127, "one non-ASCII character is the whole cause"
    assert set(crash.minimal["body"]) == {"name", "price", "quantity", "category"}, (
        "only required fields remain"
    )
    assert crash.shrink_requests > 0 and len(json.dumps(crash.minimal)) < len(
        json.dumps(crash.original)
    )
    limit = by_check[("GET /items", "invalid-accepted")]
    assert limit.minimal["query"] == {"limit": 51} and limit.curl.endswith("/items?limit=51'")
    order = by_check[("POST /orders", "invalid-accepted")]
    lines = order.minimal["body"]["lines"]
    assert len(lines) == 1 and lines[0]["quantity"] == 0, (
        "0 is the smallest invalid quantity that is accepted"
    )


def test_no_shrink_keeps_the_original_request(demo):
    result = _run(demo, {"unicode-500"}, seed=2, include="POST /items$", shrink=False, stateful=0)
    finding = result.findings[0]
    assert (
        finding.minimal == finding.original
        and finding.shrink_requests == 0
        and result.shrink_requests == 0
    )


def test_stateful_sequence_uses_links_and_reports_setup_steps(demo):
    result = _run(demo, {"use-after-delete"}, seed=1, include="/items", max_cases=5)
    finding = next(f for f in result.findings if f.check == "use-after-delete")
    assert len(finding.setup_curl) == 2
    assert "-X POST" in finding.setup_curl[0] and "-X DELETE" in finding.setup_curl[1]
    assert finding.curl.split("/items/")[1].rstrip("'") == finding.setup_curl[1].split("/items/")[
        1
    ].rstrip("'")
    off = _run(demo, {"use-after-delete"}, seed=1, include="/items", max_cases=5, stateful=0)
    assert not [f for f in off.findings if f.check == "use-after-delete"]


def test_filters_and_check_selection(demo):
    result = _run(
        demo,
        {"unicode-500", "leak-field"},
        seed=1,
        methods=frozenset({"GET"}),
        exclude="search",
        checks=frozenset({"server-error"}),
    )
    assert {op.label.split()[0] for op in result.operations} == {"GET"}
    assert not any("search" in op.label for op in result.operations)
    assert result.findings == [] and result.checks == ["server-error"]


def test_result_serialises_to_json(demo):
    result = _run(demo, {"empty-array-crash"}, seed=1, include="POST /stats")
    doc = json.loads(json.dumps(result.to_dict(), default=repr))
    assert doc["summary"]["errors"] == 1 and doc["findings"][0]["check"] == "server-error"
    assert doc["findings"][0]["minimal"]["body"] == {"values": []}
    assert doc["operations"][0]["statuses"]["500"] >= 1 and doc["requests"] == result.requests


# ---- behaviour against servers that misbehave at the HTTP level -----------

ONE_OP = {
    "openapi": "3.1.0",
    "info": {"title": "odd", "version": "1"},
    "paths": {
        "/thing": {
            "get": {
                "parameters": [
                    {
                        "name": "mode",
                        "in": "query",
                        "required": True,
                        "schema": {"enum": ["ok", "hang", "drop", "flip", "huge"]},
                    }
                ],
                "responses": {
                    "200": {
                        "description": "ok",
                        "content": {
                            "application/json": {"schema": {"type": "object", "required": ["n"]}}
                        },
                    }
                },
            }
        }
    },
}


class _Odd(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    counter = 0

    def log_message(self, *args):
        pass

    def do_GET(self):
        import time

        type(self).counter += 1
        if "mode=hang" in self.path:
            time.sleep(1.0)
        if "mode=drop" in self.path:
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)
            return
        payload = {"n": type(self).counter if "mode=flip" in self.path else 1}
        if "mode=huge" in self.path:
            payload["pad"] = "x" * 50000
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def odd_server():
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Odd)
    httpd.daemon_threads = True
    httpd.handle_error = lambda *args: None
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def test_timeouts_drops_flapping_gets_and_huge_bodies(odd_server):
    spec = load_spec(ONE_OP)
    client = Client(odd_server, rate=0, timeout=0.4, max_body=10000)
    result = run(spec, client, Config(seed=1, max_cases=20, shrink_budget=3, time_budget_ms=1e9))
    found = {(f.check, f.signature) for f in result.findings}
    assert ("no-response", "timeout") in found
    assert ("no-response", "connection") in found
    assert ("get-not-stable", "changed") in found
    assert not any(f.check == "response-schema" for f in result.findings), (
        "a truncated body is not judged"
    )
    timeout = next(f for f in result.findings if f.signature == "timeout")
    assert timeout.status is None and "mode=hang" in timeout.curl


def test_unreachable_server_is_recorded_not_raised():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    result = run(
        load_spec(ONE_OP),
        Client(f"http://127.0.0.1:{port}", rate=0, timeout=1),
        Config(max_cases=3, shrink=False),
    )
    assert {f.check for f in result.findings} == {"no-response"}


def test_operation_that_cannot_be_generated_is_skipped_with_a_reason(correct_server):
    doc = json.loads(json.dumps(ONE_OP))
    doc["paths"]["/impossible"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {
                    "application/json": {
                        "schema": {"type": "string", "minLength": 9, "maxLength": 2}
                    }
                },
            },
            "responses": {"200": {"description": "ok"}},
        }
    }
    doc["paths"]["/upload"] = {
        "post": {
            "requestBody": {"required": True, "content": {"image/png": {}}},
            "responses": {"200": {"description": "ok"}},
        }
    }
    result = run(
        load_spec(doc),
        Client(correct_server.url, rate=0),
        Config(max_cases=2, include="impossible|upload"),
    )
    skipped = {op.label: op.skipped for op in result.operations}
    assert "could not generate" in skipped["POST /impossible"]
    assert "JSON bodies only" in skipped["POST /upload"]
    assert result.requests == 0
