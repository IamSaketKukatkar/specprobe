import os
import shlex
import subprocess
import sys

import pytest

from specprobe.cases import Request
from specprobe.repro import REDACTED, curl_command, pytest_function, redact, replay_name, sh_quote


def test_curl_command_round_trips_through_a_real_shell_parser():
    body = '{"name":"O\'Brien \U0001f600 \\"q\\" $HOME `id` \\\\ \\u0000","n":1}'.encode()
    request = Request(
        "POST", "/items?q=a%20b&x=%27", {"Content-Type": "application/json", "X-Note": "it's"}, body
    )
    command = curl_command(
        "http://127.0.0.1:8000/items?q=a%20b&x=%27", request, {"X-Api-Key": REDACTED}
    )
    argv = shlex.split(command)
    assert argv[:5] == ["curl", "-sS", "-i", "-X", "POST"]
    assert argv[5] == "http://127.0.0.1:8000/items?q=a%20b&x=%27"
    assert "X-Note: it's" in argv and "X-Api-Key: <REDACTED>" in argv
    assert argv[-2] == "--data-raw" and argv[-1] == body.decode("utf-8")


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shell quoting is checked with /bin/sh")
def test_quoting_survives_a_real_shell():
    nasty = "a'b\"c $(echo pwned) `id` \\ ; | & > < * ? ~ \n newline \t tab \U0001f600"
    out = subprocess.run(
        ["/bin/sh", "-c", f"printf %s {sh_quote(nasty)}"], capture_output=True, check=True
    )  # noqa: S603
    assert out.stdout.decode("utf-8") == nasty


def test_redaction_of_secret_and_user_headers():
    headers = {
        "Authorization": "Bearer abc.def",
        "Cookie": "sid=1",
        "X-API-Key": "k",
        "X-Tenant": "acme",
        "Accept": "application/json",
    }
    clean = redact(headers, frozenset({"x-tenant"}))
    assert clean == {
        "Authorization": REDACTED,
        "Cookie": REDACTED,
        "X-API-Key": REDACTED,
        "X-Tenant": REDACTED,
        "Accept": "application/json",
    }
    assert redact({"X-Tenant": "acme"}) == {"X-Tenant": "acme"}


def test_replay_name_is_a_valid_identifier():
    name = replay_name("DELETE", "/items/{itemId}/sub-things", "undocumented-status")
    assert name == "test_delete_items_itemid_sub_things_undocumented_status" and name.isidentifier()


CHECKS = [
    "server-error",
    "invalid-accepted",
    "valid-rejected",
    "undocumented-status",
    "response-schema",
    "content-type",
    "use-after-delete",
    "created-not-found",
    "get-not-stable",
    "no-response",
]


@pytest.mark.parametrize("check", CHECKS)
def test_generated_pytest_source_compiles(check):
    request = Request(
        "PUT",
        "/items/7",
        {"Content-Type": "application/json"},
        '{"name":"\\n\'\\"\\"\\" \U0001f600"}'.encode(),
    )
    source = pytest_function(
        url="http://127.0.0.1:8000/items/7",
        request=request,
        path_template="/items/{itemId}",
        check=check,
        message='server said """boom""" \\ and\nmore',
        seed=3,
        observed_status=500,
        spec_path="C:\\specs\\open api.json",
        extra_headers={"Authorization": REDACTED},
        setup=[("http://127.0.0.1:8000/items", Request("POST", "/items", {}, b'{"a":1}'))],
    )
    code = compile(source, "<generated>", "exec")
    namespace: dict = {}
    exec(code, namespace)  # noqa: S102 - our own generated source, compiled to prove it is valid Python
    assert callable(namespace["test_put_items_itemid_" + check.replace("-", "_")])
    assert "Bearer" not in source and REDACTED in source


def test_generated_test_really_fails_against_a_buggy_server_and_passes_when_fixed(tmp_path):
    from specprobe.demo_server import DemoServer

    for bugs, expected in ((frozenset({"unicode-500"}), 1), (frozenset(), 0)):
        with DemoServer(bugs) as server:
            request = Request(
                "POST",
                "/items",
                {"Content-Type": "application/json"},
                '{"name":"\u00eb","price":0,"quantity":0,"category":"part"}'.encode(),
            )
            source = pytest_function(
                url=server.url + "/items",
                request=request,
                path_template="/items",
                check="server-error",
                message="500",
                seed=1,
                observed_status=500,
            )
            path = tmp_path / f"test_replay_{expected}.py"
            path.write_text(source, encoding="utf-8")
            env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
            done = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", str(path)],
                capture_output=True,
                env=env,
                cwd=tmp_path,
            )  # noqa: S603
            assert done.returncode == expected, done.stdout.decode("utf-8", "replace")
