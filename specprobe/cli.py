"""Command line interface.

Exit codes: 0 = no findings at or above the gate, 1 = findings (gate failed),
2 = usage error or the description / target could not be used, 130 = Ctrl-C.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import sys
import time
from typing import Any

from . import __version__
from .cases import Request, build_cases
from .checks import CHECKS, ERROR
from .client import Client, SafetyError, TransportError, check_target
from .demo_server import BUGS, DemoServer, demo_spec
from .generator import CannotGenerate
from .html_report import render_html
from .loader import MAX_SPEC_BYTES, Spec, SpecError, load_spec, load_spec_file, parse_spec_text
from .report import render_json, render_junit, render_pytest, render_text, write_output
from .runner import Config, RunResult, run
from .validator import SchemaError, validate

EXIT_OK, EXIT_FINDINGS, EXIT_USAGE, EXIT_INTERRUPT = 0, 1, 2, 130
_HEADER_NAME = re.compile(r"^[A-Za-z0-9!#$%&'*+.^_`|~-]+\Z")
_PUBLIC_HEADERS = frozenset({"accept", "accept-language", "user-agent"})


class UsageError(Exception):
    """Bad input from the user; printed as one line, exit code 2."""


def _int_arg(name: str, low: int, high: int):
    def parse(text: str) -> int:
        try:
            value = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError(
                f"{name} must be a whole number, got {text!r}"
            ) from None
        if not low <= value <= high:
            raise argparse.ArgumentTypeError(
                f"{name} must be between {low} and {high}, got {value}"
            )
        return value

    return parse


def _float_arg(name: str, low: float, high: float):
    def parse(text: str) -> float:
        try:
            value = float(text)
        except ValueError:
            raise argparse.ArgumentTypeError(f"{name} must be a number, got {text!r}") from None
        if value != value or not low < value <= high:
            raise argparse.ArgumentTypeError(
                f"{name} must be greater than {low:g} and at most {high:g}, got {text}"
            )
        return value

    return parse


def _regex_arg(text: str) -> str:
    try:
        re.compile(text)
    except re.error as exc:
        raise argparse.ArgumentTypeError(f"not a valid regular expression: {exc}") from None
    return text


def _add_generation(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=_int_arg("--seed", 0, 2**32), default=0, metavar="N")
    parser.add_argument(
        "--max-cases",
        type=_int_arg("--max-cases", 1, 100000),
        default=100,
        metavar="N",
        help="requests to generate per operation (default 100)",
    )
    parser.add_argument(
        "--include", type=_regex_arg, metavar="REGEX", help="only 'METHOD /path' matching"
    )
    parser.add_argument(
        "--exclude", type=_regex_arg, metavar="REGEX", help="skip 'METHOD /path' matching"
    )
    parser.add_argument("--methods", metavar="LIST", help="only these HTTP methods, e.g. GET,POST")


def _add_run_options(parser: argparse.ArgumentParser) -> None:
    _add_generation(parser)
    parser.add_argument(
        "--checks", metavar="LIST", help="only run these checks (comma separated; see 'checks')"
    )
    parser.add_argument("--skip-checks", metavar="LIST", help="run every check except these")
    parser.add_argument(
        "--time-budget-ms",
        type=_float_arg("--time-budget-ms", 0, 3_600_000),
        default=2000.0,
        metavar="MS",
        help="slow-response check threshold (default 2000)",
    )
    parser.add_argument("--no-shrink", action="store_true", help="report failures as first seen")
    parser.add_argument(
        "--shrink-budget",
        type=_int_arg("--shrink-budget", 1, 10000),
        default=60,
        metavar="N",
        help="extra requests allowed to shrink one finding (default 60)",
    )
    parser.add_argument(
        "--stateful",
        type=_int_arg("--stateful", 1, 1000),
        default=2,
        metavar="N",
        help="create/fetch/delete sequences per POST operation (default 2)",
    )
    parser.add_argument("--no-stateful", action="store_true", help="skip stateful sequences")
    parser.add_argument(
        "--fail-on",
        choices=("error", "warning", "none"),
        default="error",
        help="exit 1 when findings of this severity exist (default error)",
    )
    parser.add_argument("--json-out", metavar="FILE", help="write the JSON report ('-' = stdout)")
    parser.add_argument("--junit-out", metavar="FILE", help="write JUnit XML ('-' = stdout)")
    parser.add_argument("--html-out", metavar="FILE", help="write the HTML report ('-' = stdout)")
    parser.add_argument("--pytest-out", metavar="FILE", help="write replay tests ('-' = stdout)")
    parser.add_argument("--json", action="store_true", help="print JSON instead of the text report")
    parser.add_argument("-q", "--quiet", action="store_true", help="no progress lines on stderr")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="specprobe",
        description="Property-based API tester driven by an OpenAPI 3 description.",
    )
    parser.add_argument("--version", action="version", version=f"specprobe {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    run_p = sub.add_parser("run", help="test a running server against its description")
    run_p.add_argument(
        "--spec", required=True, metavar="FILE|URL", help="OpenAPI 3.0/3.1, JSON or YAML"
    )
    run_p.add_argument(
        "--base-url", metavar="URL", help="where the API runs (default: from the spec)"
    )
    run_p.add_argument(
        "--allow-host",
        action="append",
        default=[],
        metavar="HOST",
        help="allow this non-loopback host (repeatable); without it only 127.0.0.1/localhost",
    )
    run_p.add_argument(
        "--allow-plain-http",
        action="store_true",
        help="allow http:// to an allowed non-loopback host",
    )
    run_p.add_argument(
        "--rate",
        type=_float_arg("--rate", 0, 100000),
        default=100.0,
        metavar="N",
        help="most requests per second (default 100)",
    )
    run_p.add_argument(
        "--timeout",
        type=_float_arg("--timeout", 0, 600),
        default=10.0,
        metavar="SEC",
        help="per-request timeout (default 10)",
    )
    run_p.add_argument(
        "--max-response-bytes",
        type=_int_arg("--max-response-bytes", 1024, 1024**3),
        default=2 * 1024 * 1024,
        metavar="N",
    )
    run_p.add_argument(
        "--header",
        action="append",
        default=[],
        metavar="'Name: value'",
        help="send this header with every request (repeatable)",
    )
    run_p.add_argument(
        "--header-env",
        action="append",
        default=[],
        metavar="Name=ENVVAR",
        help="send a header whose value is read from an environment variable",
    )
    _add_run_options(run_p)

    demo_p = sub.add_parser("demo", help="run against the built-in demo API (with planted bugs)")
    demo_p.add_argument(
        "--bugs",
        default="all",
        metavar="LIST",
        help="'all', 'none', or comma separated bug names (see demo-server --list-bugs)",
    )
    _add_run_options(demo_p)

    server_p = sub.add_parser("demo-server", help="serve the built-in demo API on 127.0.0.1")
    server_p.add_argument("--port", type=_int_arg("--port", 1, 65535), default=8765)
    server_p.add_argument("--bugs", default="none", metavar="LIST")
    server_p.add_argument(
        "--list-bugs", action="store_true", help="print the planted bugs and exit"
    )
    server_p.add_argument(
        "--print-spec", action="store_true", help="print the OpenAPI JSON and exit"
    )

    cases_p = sub.add_parser("cases", help="print generated requests as JSON lines (sends nothing)")
    cases_p.add_argument("--spec", required=True, metavar="FILE")
    _add_generation(cases_p)

    inspect_p = sub.add_parser("inspect", help="list the operations found in a description")
    inspect_p.add_argument("--spec", required=True, metavar="FILE")
    inspect_p.add_argument("--json", action="store_true")

    validate_p = sub.add_parser("validate", help="check a JSON file against a JSON Schema file")
    validate_p.add_argument("--schema", required=True, metavar="FILE")
    validate_p.add_argument("--instance", required=True, metavar="FILE")
    validate_p.add_argument("--json", action="store_true")

    sub.add_parser("checks", help="list every check and what it means")
    return parser


# ---------------------------------------------------------------- helpers


def _split(text: str | None) -> list[str]:
    return [part.strip() for part in (text or "").split(",") if part.strip()]


def _checks(args: argparse.Namespace) -> frozenset[str]:
    chosen = set(CHECKS)
    if args.checks:
        chosen = set(_split(args.checks))
    skipped = set(_split(args.skip_checks))
    unknown = sorted((chosen | skipped) - set(CHECKS))
    if unknown:
        raise UsageError(f"unknown check {unknown[0]!r}; run 'specprobe checks' for the list")
    chosen -= skipped
    if not chosen:
        raise UsageError("no checks left to run")
    return frozenset(chosen)


def _methods(text: str | None) -> frozenset[str] | None:
    if not text:
        return None
    names = {m.upper() for m in _split(text)}
    known = {"GET", "PUT", "POST", "DELETE", "OPTIONS", "HEAD", "PATCH", "TRACE"}
    unknown = sorted(names - known)
    if unknown or not names:
        raise UsageError(f"unknown HTTP method {unknown[0] if unknown else text!r}")
    return frozenset(names)


def _headers(args: argparse.Namespace) -> tuple[dict[str, str], frozenset[str]]:
    """Headers the user asked for, and which of them must be hidden in reports."""
    headers: dict[str, str] = {}
    secret: set[str] = set()
    for item in args.header:
        name, sep, value = item.partition(":")
        name, value = name.strip(), value.strip()
        if not sep or not _HEADER_NAME.match(name):
            raise UsageError(f"--header needs 'Name: value', got {item!r}")
        headers[name] = value
    for item in args.header_env:
        name, sep, variable = item.partition("=")
        name, variable = name.strip(), variable.strip()
        if not sep or not _HEADER_NAME.match(name) or not variable:
            raise UsageError(f"--header-env needs 'Name=ENVVAR', got {item!r}")
        if variable not in os.environ:
            raise UsageError(f"environment variable {variable} (for header {name}) is not set")
        headers[name] = os.environ[variable]
    for name, value in headers.items():
        if not value.isprintable() or not value.isascii():
            raise UsageError(f"header {name} has a value that cannot be sent (non-printable)")
        if name.lower() not in _PUBLIC_HEADERS:
            secret.add(name.lower())
    return headers, frozenset(secret)


def _read_json_file(path: str, what: str) -> Any:
    if os.path.isdir(path):
        raise UsageError(f"{path} is a folder, not a {what} file")
    try:
        if os.path.getsize(path) > MAX_SPEC_BYTES:
            raise UsageError(f"{path} is larger than {MAX_SPEC_BYTES // (1024 * 1024)} MB")
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        raise UsageError(f"{path} does not exist") from None
    except PermissionError:
        raise UsageError(f"{path} cannot be read (permission denied)") from None
    except OSError as exc:
        raise UsageError(f"{path} cannot be read ({exc.strerror or exc})") from None
    try:
        return json.loads(raw.decode("utf-8"))
    except UnicodeDecodeError:
        raise UsageError(f"{path} is not UTF-8 text") from None
    except (ValueError, RecursionError) as exc:
        raise UsageError(f"{path} is not valid JSON ({exc})") from None


def _fetch_spec(url: str, args: argparse.Namespace, headers: dict[str, str]) -> Spec:
    """Download a description from the (allow-listed) server itself."""
    client = Client(
        url,
        allow_hosts=args.allow_host,
        allow_plain_http=args.allow_plain_http,
        timeout=args.timeout,
        rate=0,
        max_body=MAX_SPEC_BYTES,
        headers=headers,
    )
    try:
        response = client.send(Request("GET", "", {}, None))
    except TransportError as exc:
        raise UsageError(f"could not download the description from {url}: {exc}") from None
    finally:
        client.close()
    if response.status != 200:
        raise UsageError(f"could not download the description: {url} answered {response.status}")
    if response.truncated:
        raise UsageError(f"the description at {url} is larger than 20 MB")
    try:
        text = response.body.decode("utf-8")
    except UnicodeDecodeError:
        raise UsageError(f"the description at {url} is not UTF-8 text") from None
    return load_spec(parse_spec_text(text, url))


def _reachable(client: Client) -> None:
    target = client.target
    try:
        socket.create_connection((target.host, target.port), timeout=client.timeout).close()
    except OSError as exc:
        reason = getattr(exc, "strerror", None) or str(exc)
        raise UsageError(
            f"cannot connect to {target.origin} ({reason}); is the server running?"
        ) from None


def _config(args: argparse.Namespace, spec_path: str, secret: frozenset[str]) -> Config:
    return Config(
        seed=args.seed,
        max_cases=args.max_cases,
        checks=_checks(args),
        time_budget_ms=args.time_budget_ms,
        shrink=not args.no_shrink,
        shrink_budget=args.shrink_budget,
        stateful=0 if args.no_stateful else args.stateful,
        include=args.include,
        exclude=args.exclude,
        methods=_methods(args.methods),
        spec_path=spec_path,
        secret_headers=secret,
    )


def _finish(result: RunResult, args: argparse.Namespace) -> int:
    outputs = [
        (args.json_out, lambda: render_json(result)),
        (args.junit_out, lambda: render_junit(result, args.fail_on)),
        (args.html_out, lambda: render_html(result)),
        (args.pytest_out, lambda: render_pytest(result)),
    ]
    to_stdout = [path for path, _ in outputs if path == "-"]
    if len(to_stdout) > 1 or (to_stdout and args.json):
        raise UsageError("only one report can be written to stdout ('-') at a time")
    for path, render in outputs:
        if path:
            try:
                write_output(path, render())
            except OSError as exc:
                raise UsageError(f"cannot write {path} ({exc.strerror or exc})") from None
    if args.json:
        sys.stdout.write(render_json(result))
    elif not to_stdout:
        sys.stdout.write(render_text(result))
    if args.fail_on == "none":
        return EXIT_OK
    failing = result.findings if args.fail_on == "warning" else result.errors
    return EXIT_FINDINGS if failing else EXIT_OK


def _progress(args: argparse.Namespace):
    if args.quiet:
        return None

    def show(line: str) -> None:
        print(f"  {line}", file=sys.stderr, flush=True)

    return show


# ---------------------------------------------------------------- commands


def cmd_run(args: argparse.Namespace) -> int:
    headers, secret = _headers(args)
    spec_is_url = re.match(r"^https?://", args.spec) is not None
    spec = _fetch_spec(args.spec, args, headers) if spec_is_url else load_spec_file(args.spec)
    base_url = args.base_url
    if not base_url:
        if spec_is_url:
            base_url = check_target(args.spec, args.allow_host, args.allow_plain_http).origin
        elif spec.servers and re.match(r"^https?://", spec.servers[0]):
            base_url = spec.servers[0]
        else:
            raise UsageError(
                "--base-url is required (the description names no absolute server URL)"
            )
    client = Client(
        base_url,
        allow_hosts=args.allow_host,
        allow_plain_http=args.allow_plain_http,
        timeout=args.timeout,
        rate=args.rate,
        max_body=args.max_response_bytes,
        headers=headers,
    )
    config = _config(args, args.spec, secret)
    if not any(not op.skip_reason for op in spec.operations):
        raise UsageError("the description has no operations that can be tested")
    _reachable(client)
    result = run(spec, client, config, _progress(args))
    return _finish(result, args)


def _bug_set(text: str) -> frozenset[str]:
    if text == "all":
        return frozenset(BUGS)
    if text in ("none", ""):
        return frozenset()
    names = _split(text)
    unknown = sorted(set(names) - set(BUGS))
    if unknown:
        raise UsageError(f"unknown bug {unknown[0]!r}; see 'specprobe demo-server --list-bugs'")
    return frozenset(names)


def cmd_demo(args: argparse.Namespace) -> int:
    bugs = _bug_set(args.bugs)
    config = _config(args, "openapi.json", frozenset())
    with DemoServer(bugs) as server:
        client = Client(server.url, rate=0)
        result = run(load_spec(demo_spec()), client, config, _progress(args))
    return _finish(result, args)


def cmd_demo_server(args: argparse.Namespace) -> int:
    if args.list_bugs:
        for name, (text, operation, check) in BUGS.items():
            print(f"{name:20} {text}  [{operation}: {check}]")
        return EXIT_OK
    if args.print_spec:
        print(json.dumps(demo_spec(), indent=2))
        return EXIT_OK
    bugs = _bug_set(args.bugs)
    try:
        server = DemoServer(bugs, args.port)
    except OSError as exc:
        raise UsageError(f"cannot listen on port {args.port} ({exc.strerror or exc})") from None
    server.start()
    names = ", ".join(sorted(bugs)) or "none"
    print(f"demo API on {server.url} (description at /openapi.json); bugs: {names}", flush=True)
    print("press Ctrl-C to stop", flush=True)
    try:
        while True:
            time.sleep(3600)
    finally:
        server.stop()


def cmd_cases(args: argparse.Namespace) -> int:
    spec = load_spec_file(args.spec)
    methods = _methods(args.methods)
    for op in spec.operations:
        if methods is not None and op.method not in methods:
            continue
        if args.include and not re.search(args.include, op.label):
            continue
        if args.exclude and re.search(args.exclude, op.label):
            continue
        try:
            built = build_cases(spec, op, args.seed, args.max_cases)
        except (CannotGenerate, SchemaError) as exc:
            print(f"specprobe: note: {op.label} skipped: {exc}", file=sys.stderr)
            continue
        for case in built:
            request = case.request()
            row = case.to_dict()
            row["method"] = request.method
            row["target"] = request.target
            sys.stdout.write(json.dumps(row, ensure_ascii=True, default=repr) + "\n")
    return EXIT_OK


def cmd_inspect(args: argparse.Namespace) -> int:
    spec = load_spec_file(args.spec)
    if args.json:
        rows = [
            {
                "operation": op.label,
                "operationId": op.operation_id,
                "parameters": [f"{p.location}:{p.name}" for p in op.parameters],
                "json_body": op.body_schema is not None,
                "responses": sorted(op.responses),
                "skipped": op.skip_reason,
            }
            for op in spec.operations
        ]
        doc = {
            "title": spec.title,
            "openapi": spec.version,
            "operations": rows,
            "warnings": spec.warnings,
        }
        print(json.dumps(doc, indent=2))
        return EXIT_OK
    print(
        f"{spec.title or '(no title)'}  OpenAPI {spec.version}  {len(spec.operations)} operations"
    )
    for op in spec.operations:
        body = " +json body" if op.body_schema is not None else ""
        skipped = f"  SKIPPED: {op.skip_reason}" if op.skip_reason else ""
        print(
            f"  {op.label}  params={len(op.parameters)}{body}  "
            f"responses={','.join(sorted(op.responses)) or '-'}{skipped}"
        )
    for warning in spec.warnings:
        print(f"note: {warning}")
    return EXIT_OK


def cmd_validate(args: argparse.Namespace) -> int:
    schema = _read_json_file(args.schema, "schema")
    instance = _read_json_file(args.instance, "JSON")
    violations = validate(instance, schema, schema)
    if args.json:
        rows = [{"path": v.path, "keyword": v.keyword, "message": v.message} for v in violations]
        print(json.dumps({"valid": not violations, "violations": rows}, indent=2))
    elif not violations:
        print("valid")
    else:
        for violation in violations:
            print(violation)
    return EXIT_FINDINGS if violations else EXIT_OK


def cmd_checks(_: argparse.Namespace) -> int:
    for name, (severity, meaning) in CHECKS.items():
        flag = "error  " if severity == ERROR else "warning"
        print(f"{name:20} {flag}  {meaning}")
    return EXIT_OK


COMMANDS = {
    "run": cmd_run,
    "demo": cmd_demo,
    "demo-server": cmd_demo_server,
    "cases": cmd_cases,
    "inspect": cmd_inspect,
    "validate": cmd_validate,
    "checks": cmd_checks,
}


def _safe_streams() -> None:
    """Never crash because the console cannot show a character (for example an
    emoji in a failing request on a Windows code page): print an escape instead."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError, OSError):
            pass


def main(argv: list[str] | None = None) -> int:
    _safe_streams()
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:  # argparse already printed its one-line message
        return int(exc.code) if isinstance(exc.code, int) else EXIT_USAGE
    if not args.command:
        parser.print_usage(sys.stderr)
        print("specprobe: error: a command is required (try 'specprobe demo')", file=sys.stderr)
        return EXIT_USAGE
    try:
        return COMMANDS[args.command](args)
    except KeyboardInterrupt:
        print("specprobe: interrupted", file=sys.stderr)
        return EXIT_INTERRUPT
    except BrokenPipeError:
        try:
            sys.stdout.close()
        except OSError:
            pass
        return EXIT_OK
    except (UsageError, SpecError, SafetyError) as exc:
        print(f"specprobe: error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except SchemaError as exc:
        print(f"specprobe: error: the description has a broken schema: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":
    sys.exit(main())
