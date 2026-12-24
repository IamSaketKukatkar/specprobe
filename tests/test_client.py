import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from specprobe.cases import Request
from specprobe.client import Client, SafetyError, TransportError, check_target, is_loopback_host


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    seen: list = []

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.seen.append((self.path, dict(self.headers)))
        if self.path == "/slow":
            time.sleep(1.5)
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "http://example.com/elsewhere")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/close":
            self.close_connection = True
        body = b"x" * 5000 if self.path == "/big" else b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "Application/JSON; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture()
def server():
    _Handler.seen = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    httpd.handle_error = lambda *args: None
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _get(path):
    return Request("GET", path, {}, None)


@pytest.mark.parametrize("host", ["127.0.0.1", "127.8.9.10", "::1", "[::1]", "localhost"])
def test_loopback_hosts(host):
    assert is_loopback_host(host)


@pytest.mark.parametrize(
    "host",
    [
        "example.com",
        "10.0.0.5",
        "192.168.1.1",
        "169.254.169.254",
        "0.0.0.0",
        "localhost.evil.example",
        "127.0.0.1.nip.io",
        "2130706433",
        "::ffff:10.0.0.1",
    ],
)
def test_non_loopback_hosts(host):
    assert not is_loopback_host(host)


def test_default_target_must_be_loopback():
    assert check_target("http://127.0.0.1:8000/api/").base_path == "/api"
    assert check_target("http://[::1]:9000").origin == "http://[::1]:9000"
    with pytest.raises(SafetyError, match="--allow-host api.example.com"):
        check_target("https://api.example.com")
    with pytest.raises(SafetyError, match="not a loopback"):
        check_target("http://169.254.169.254/latest/meta-data")


def test_allow_host_must_name_the_exact_host():
    assert (
        check_target("https://API.example.com/v1", ["api.example.com"]).origin
        == "https://api.example.com"
    )
    with pytest.raises(SafetyError):
        check_target("https://evil.example.com", ["example.com"])
    with pytest.raises(SafetyError):
        check_target("https://api.example.com.evil.net", ["api.example.com"])
    with pytest.raises(SafetyError, match="plain http"):
        check_target("http://api.example.com", ["api.example.com"])
    assert (
        check_target("http://api.example.com", ["api.example.com"], allow_plain_http=True).port
        == 80
    )


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("ftp://127.0.0.1/x", "http:// or https://"),
        ("file:///etc/passwd", "http:// or https://"),
        ("127.0.0.1:8000", "http:// or https://"),
        ("http://", "no host"),
        ("http://user:secret@127.0.0.1/", "credentials inside the URL"),
        ("http://127.0.0.1:99999/", "not a valid URL"),
        ("http://127.0.0.1/?a=1", "must not contain"),
        ("http://127.0.0.1@evil.example/", "credentials inside the URL"),
    ],
)
def test_bad_base_urls(url, message):
    with pytest.raises(SafetyError, match=message):
        check_target(url)
    assert "secret" not in str(pytest.raises(SafetyError, check_target, url).value)


def test_sends_only_what_it_was_given(server, monkeypatch):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:3128")
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:3128")
    client = Client(server, rate=0, headers={"X-Api-Key": "k-123"})
    response = client.send(Request("GET", "/a?b=1", {"X-Trace": "t"}, None))
    assert response.status == 200 and response.content_type == "application/json"
    assert response.json() == (True, {"ok": True})
    path, headers = _Handler.seen[-1]
    assert path == "/a?b=1"
    names = {name.lower() for name in headers}
    assert names == {"host", "accept-encoding", "user-agent", "accept", "x-api-key", "x-trace"}
    assert headers["User-Agent"].startswith("specprobe/")
    assert "authorization" not in names and "cookie" not in names
    client.close()


def test_redirects_are_not_followed(server):
    response = Client(server, rate=0).send(_get("/redirect"))
    assert response.status == 302 and response.header("location") == "http://example.com/elsewhere"


def test_response_size_cap(server):
    client = Client(server, rate=0, max_body=1000)
    response = client.send(_get("/big"))
    assert response.truncated and len(response.body) == 1000
    assert client.send(_get("/ok")).status == 200, "the next request still works"


def test_timeout_is_reported_not_raised_as_a_crash(server):
    client = Client(server, rate=0, timeout=0.3)
    with pytest.raises(TransportError) as info:
        client.send(_get("/slow"))
    assert info.value.kind == "timeout" and "0.3 seconds" in str(info.value)


def test_connection_refused_and_reconnect_after_server_close(server):
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        free_port = probe.getsockname()[1]
    with pytest.raises(TransportError) as info:
        # Windows needs about 2 s to refuse a closed loopback port, so allow more.
        Client(f"http://127.0.0.1:{free_port}", rate=0, timeout=15).send(_get("/"))
    assert info.value.kind == "connection"
    client = Client(server, rate=0)
    assert client.send(_get("/close")).status == 200
    assert client.send(_get("/again")).status == 200
    assert client.requests_sent == 2


def test_unsendable_request_is_a_transport_error(server):
    client = Client(server, rate=0)
    with pytest.raises(TransportError) as info:
        client.send(Request("GET", "/x", {"X-Bad": "line1\r\nInjected: yes"}, None))
    assert info.value.kind == "unsendable"
    assert all("Injected" not in headers for _, headers in _Handler.seen)


def test_rate_cap_spaces_requests(server):
    client = Client(server, rate=20)
    started = time.perf_counter()
    for _ in range(5):
        client.send(_get("/ok"))
    assert time.perf_counter() - started >= 0.15, "5 requests at 20/s need at least ~0.2 s"


def test_excerpt_is_safe_for_binary_bodies():
    from specprobe.client import Response

    response = Response(200, [], b"\xff\xfe" + b"a" * 5000, 1.0)
    assert len(response.excerpt(100)) == 103 and response.json() == (False, None)
    assert response.content_type == ""
