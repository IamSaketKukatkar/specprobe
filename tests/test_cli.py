import json
import xml.etree.ElementTree as ET

import pytest

from specprobe import __version__
from specprobe.cli import main
from specprobe.demo_server import DemoServer, demo_spec


@pytest.fixture()
def spec_file(tmp_path):
    path = tmp_path / "openapi.json"
    path.write_text(json.dumps(demo_spec()), encoding="utf-8")
    return str(path)


def run_cli(capsys, *argv):
    code = main(list(argv))
    captured = capsys.readouterr()
    return code, captured.out, captured.err


def test_version_and_missing_command(capsys):
    code, out, _ = run_cli(capsys, "--version")
    assert code == 0 and out.strip() == f"specprobe {__version__}"
    code, _, err = run_cli(capsys)
    assert code == 2 and "a command is required" in err


def test_run_against_correct_server_exits_zero(capsys, spec_file, correct_server):
    code, out, err = run_cli(
        capsys,
        "run",
        "--spec",
        spec_file,
        "--base-url",
        correct_server.url,
        "--max-cases",
        "20",
        "--rate",
        "5000",
    )
    assert code == 0 and "No findings" in out
    assert "GET /items: " in err, "progress goes to stderr"


def test_run_finds_bugs_writes_every_report_and_exits_one(capsys, spec_file, tmp_path):
    outputs = {name: str(tmp_path / f"report.{name}") for name in ("json", "xml", "html", "py")}
    with DemoServer(frozenset({"unicode-500", "rejects-max-length"})) as server:
        code, out, err = run_cli(
            capsys, "run", "--spec", spec_file, "--base-url", server.url, "--include", "POST /items$", "--rate", "5000", "-q",
            "--json-out", outputs["json"], "--junit-out", outputs["xml"], "--html-out", outputs["html"], "--pytest-out", outputs["py"],
        )  # fmt: skip
    assert code == 1 and err == ""
    assert (
        "[error] server-error  POST /items" in out
        and "[warning] valid-rejected  POST /items" in out
    )
    doc = json.loads(open(outputs["json"], encoding="utf-8").read())
    assert doc["summary"]["errors"] >= 1 and doc["summary"]["warnings"] >= 1
    assert ET.parse(outputs["xml"]).getroot().find("testsuite").get("failures") == "1"  # noqa: S314
    assert "<!doctype html>" in open(outputs["html"], encoding="utf-8").read()
    compile(open(outputs["py"], encoding="utf-8").read(), outputs["py"], "exec")


def test_fail_on_gate(capsys, spec_file):
    with DemoServer(frozenset({"rejects-max-length"})) as server:
        base = [
            "run",
            "--spec",
            spec_file,
            "--base-url",
            server.url,
            "--include",
            "POST /items$",
            "--rate",
            "5000",
            "-q",
            "--no-stateful",
        ]
        assert run_cli(capsys, *base)[0] == 0, "warnings do not fail the default gate"
        assert run_cli(capsys, *base, "--fail-on", "warning")[0] == 1
        assert run_cli(capsys, *base, "--fail-on", "none")[0] == 0
    with DemoServer(frozenset({"unicode-500"})) as server:
        base[4] = server.url
        assert run_cli(capsys, *base, "--fail-on", "none")[0] == 0
        assert run_cli(capsys, *base, "--skip-checks", "server-error")[0] == 0
        assert run_cli(capsys, *base, "--checks", "server-error")[0] == 1


def test_json_to_stdout_and_dash_output(capsys, spec_file, correct_server):
    base = [
        "run",
        "--spec",
        spec_file,
        "--base-url",
        correct_server.url,
        "--max-cases",
        "3",
        "--rate",
        "5000",
        "-q",
        "--no-stateful",
    ]
    code, out, _ = run_cli(capsys, *base, "--json")
    assert code == 0 and json.loads(out)["summary"]["errors"] == 0
    code, out, _ = run_cli(capsys, *base, "--junit-out", "-")
    assert code == 0 and out.startswith("<?xml") and "No findings" not in out
    code, _, err = run_cli(capsys, *base, "--junit-out", "-", "--html-out", "-")
    assert code == 2 and "only one report" in err


def test_spec_can_be_fetched_from_the_server_itself(capsys, correct_server):
    code, out, _ = run_cli(
        capsys,
        "run",
        "--spec",
        correct_server.url + "/openapi.json",
        "--max-cases",
        "3",
        "--rate",
        "5000",
        "-q",
        "--no-stateful",
    )
    assert code == 0 and "specprobe demo shop" in out
    code, _, err = run_cli(capsys, "run", "--spec", correct_server.url + "/nope.json", "-q")
    assert code == 2 and "answered 404" in err


def test_safety_refusals_are_usage_errors_and_send_nothing(capsys, spec_file):
    code, _, err = run_cli(
        capsys, "run", "--spec", spec_file, "--base-url", "https://api.example.com"
    )
    assert code == 2 and "--allow-host api.example.com" in err and "Traceback" not in err
    code, _, err = run_cli(capsys, "run", "--spec", "http://169.254.169.254/openapi.json")
    assert code == 2 and "not a loopback address" in err
    code, _, err = run_cli(
        capsys,
        "run",
        "--spec",
        spec_file,
        "--base-url",
        "http://api.example.com",
        "--allow-host",
        "api.example.com",
    )
    assert code == 2 and "plain http" in err
    code, _, err = run_cli(
        capsys, "run", "--spec", spec_file, "--base-url", "http://u:hunter2@127.0.0.1:1"
    )
    assert code == 2 and "hunter2" not in err


def test_unreachable_server_and_missing_base_url(capsys, spec_file):
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    code, _, err = run_cli(
        capsys,
        "run",
        "--spec",
        spec_file,
        "--base-url",
        f"http://127.0.0.1:{port}",
        "--timeout",
        "2",
    )
    assert code == 2 and "cannot connect" in err and "is the server running?" in err
    code, _, err = run_cli(capsys, "run", "--spec", spec_file)
    assert code == 2 and "--base-url is required" in err


@pytest.mark.parametrize(
    "extra",
    [
        ["--max-cases", "0"],
        ["--max-cases", "-5"],
        ["--max-cases", "many"],
        ["--seed", "-1"],
        ["--rate", "0"],
        ["--rate", "-3"],
        ["--rate", "nan"],
        ["--timeout", "0"],
        ["--timeout", "inf"],
        ["--time-budget-ms", "0"],
        ["--shrink-budget", "0"],
        ["--stateful", "0"],
        ["--max-response-bytes", "10"],
        ["--fail-on", "sometimes"],
        ["--include", "("],
        ["--checks", "no-such-check"],
        [
            "--skip-checks",
            ",".join(
                [
                    "server-error",
                    "no-response",
                    "undocumented-status",
                    "content-type",
                    "response-schema",
                    "invalid-accepted",
                    "created-not-found",
                    "use-after-delete",
                    "valid-rejected",
                    "get-not-stable",
                    "slow-response",
                ]
            ),
        ],
        ["--methods", "FETCH"],
        ["--header", "no-colon"],
        ["--header", "Bad Name: x"],
        ["--header", "X-A: café"],
        ["--header-env", "X-Token=SPECPROBE_TEST_UNSET_VARIABLE"],
        ["--header-env", "X-Token"],
    ],
)
def test_invalid_flag_values_exit_two_with_one_line(capsys, spec_file, extra):
    code, out, err = run_cli(
        capsys, "run", "--spec", spec_file, "--base-url", "http://127.0.0.1:9", *extra
    )
    assert code == 2 and out == ""
    assert "Traceback" not in err and err.strip().splitlines()[-1].startswith("specprobe")


def test_headers_are_sent_but_never_printed(capsys, spec_file, monkeypatch, tmp_path):
    monkeypatch.setenv("SPECPROBE_TEST_TOKEN", "Bearer s3cr3t-value")
    report = tmp_path / "r.json"
    html = tmp_path / "r.html"
    with DemoServer(frozenset({"unicode-500"})) as server:
        code, out, err = run_cli(
            capsys, "run", "--spec", spec_file, "--base-url", server.url, "--include", "POST /items$", "--rate", "5000", "-q", "--no-stateful",
            "--header-env", "Authorization=SPECPROBE_TEST_TOKEN", "--header", "X-Tenant: acme-internal", "--header", "Accept-Language: de",
            "--json-out", str(report), "--html-out", str(html), "--pytest-out", str(tmp_path / "t.py"),
        )  # fmt: skip
    assert code == 1
    everything = (
        out
        + err
        + "".join(
            p.read_text(encoding="utf-8")
            for p in tmp_path.iterdir()
            if p.suffix in (".json", ".html", ".py") and p.name != "openapi.json"
        )
    )
    assert "s3cr3t-value" not in everything and "acme-internal" not in everything
    assert (
        "Authorization: <REDACTED>" in out
        and "X-Tenant: <REDACTED>" in out
        and "Accept-Language: de" in out
    )


def test_spec_problems_are_usage_errors(capsys, tmp_path):
    missing = str(tmp_path / "nope.json")
    assert run_cli(capsys, "run", "--spec", missing, "--base-url", "http://127.0.0.1:9")[0] == 2
    assert run_cli(capsys, "inspect", "--spec", str(tmp_path))[0] == 2
    swagger = tmp_path / "swagger.json"
    swagger.write_text('{"swagger": "2.0", "paths": {}}', encoding="utf-8")
    code, _, err = run_cli(capsys, "cases", "--spec", str(swagger))
    assert code == 2 and "Swagger 2.0" in err
    empty = tmp_path / "empty.json"
    empty.write_text('{"openapi": "3.0.0", "paths": {}}', encoding="utf-8")
    code, _, err = run_cli(capsys, "run", "--spec", str(empty), "--base-url", "http://127.0.0.1:9")
    assert code == 2 and "no operations" in err


def test_cases_command_is_offline_and_deterministic(capsys, spec_file):
    args = ["cases", "--spec", spec_file, "--seed", "9", "--max-cases", "12", "--include", "orders"]
    code, first, _ = run_cli(capsys, *args)
    _, second, _ = run_cli(capsys, *args)
    rows = [json.loads(line) for line in first.splitlines()]
    assert code == 0 and first == second and len(rows) == 12
    assert {row["kind"] for row in rows} == {"valid", "invalid"} and all(
        row["target"] == "/orders" for row in rows
    )
    _, other, _ = run_cli(
        capsys,
        "cases",
        "--spec",
        spec_file,
        "--seed",
        "10",
        "--max-cases",
        "12",
        "--include",
        "orders",
    )
    assert other != first


def test_inspect_and_checks_commands(capsys, spec_file):
    code, out, _ = run_cli(capsys, "inspect", "--spec", spec_file)
    assert (
        code == 0
        and "9 operations" in out
        and "POST /items  params=0 +json body  responses=201,400" in out
    )
    code, out, _ = run_cli(capsys, "inspect", "--spec", spec_file, "--json")
    assert len(json.loads(out)["operations"]) == 9
    code, out, _ = run_cli(capsys, "checks")
    assert code == 0 and "invalid-accepted" in out and "warning" in out


def test_validate_command(capsys, tmp_path):
    schema = tmp_path / "schema.json"
    schema.write_text(
        '{"type": "object", "required": ["id"], "properties": {"id": {"$ref": "#/$defs/id"}}, "$defs": {"id": {"type": "integer"}}}',
        encoding="utf-8",
    )
    good = tmp_path / "good.json"
    good.write_text('{"id": 1}', encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text('{"id": "x"}', encoding="utf-8")
    assert run_cli(capsys, "validate", "--schema", str(schema), "--instance", str(good)) == (
        0,
        "valid\n",
        "",
    )
    code, out, _ = run_cli(
        capsys, "validate", "--schema", str(schema), "--instance", str(bad), "--json"
    )
    assert code == 1 and json.loads(out)["violations"][0]["path"] == "/id"
    broken = tmp_path / "broken.json"
    broken.write_text("{nope", encoding="utf-8")
    code, _, err = run_cli(capsys, "validate", "--schema", str(schema), "--instance", str(broken))
    assert code == 2 and "not valid JSON" in err
    weird = tmp_path / "weird.json"
    weird.write_text('{"type": "nonsense"}', encoding="utf-8")
    code, _, err = run_cli(capsys, "validate", "--schema", str(weird), "--instance", str(good))
    assert code == 2 and "broken schema" in err


def test_demo_commands(capsys):
    code, out, _ = run_cli(capsys, "demo", "--bugs", "none", "--max-cases", "10", "-q")
    assert code == 0 and "No findings" in out
    code, out, _ = run_cli(
        capsys, "demo", "--bugs", "empty-array-crash", "--include", "stats", "-q"
    )
    assert code == 1 and "--data-raw '{\"values\":[]}'" in out
    code, _, err = run_cli(capsys, "demo", "--bugs", "not-a-bug", "-q")
    assert code == 2 and "unknown bug" in err
    code, out, _ = run_cli(capsys, "demo-server", "--list-bugs")
    assert code == 0 and len(out.strip().splitlines()) == 12
    code, out, _ = run_cli(capsys, "demo-server", "--print-spec")
    assert json.loads(out)["openapi"] == "3.0.3"
    assert run_cli(capsys, "demo-server", "--port", "0")[0] == 2


def test_ctrl_c_exits_130(capsys, spec_file, monkeypatch):
    def interrupt(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr("specprobe.cli.run", interrupt)
    with DemoServer() as server:
        code, _, err = run_cli(capsys, "run", "--spec", spec_file, "--base-url", server.url, "-q")
    assert code == 130 and "interrupted" in err
