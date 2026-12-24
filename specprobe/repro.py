"""Turn a failing request into something a person can run: curl and pytest."""

from __future__ import annotations

import re

from .cases import Request

__all__ = ["REDACTED", "redact", "sh_quote", "curl_command", "pytest_function", "replay_name"]

REDACTED = "<REDACTED>"
# Header names whose values never appear in a report, whoever supplied them.
SECRET_HEADERS = frozenset(
    {
        "authorization",
        "proxy-authorization",
        "cookie",
        "x-api-key",
        "api-key",
        "x-auth-token",
        "x-csrf-token",
    }
)


def redact(headers: dict[str, str], secret_names: frozenset[str] | set[str] = frozenset()) -> dict:
    """Replace secret header values. ``secret_names`` are lower-case header names."""
    out = {}
    for name, value in headers.items():
        low = name.lower()
        secret = low in SECRET_HEADERS or low in secret_names
        out[name] = REDACTED if secret else value
    return out


def sh_quote(text: str) -> str:
    """Quote for a POSIX shell so the text arrives unchanged."""
    return "'" + text.replace("'", "'\\''") + "'"


def curl_command(url: str, request: Request, extra_headers: dict[str, str] | None = None) -> str:
    """A ready-to-run curl command (POSIX shell quoting) for one request."""
    parts = ["curl", "-sS", "-i", "-X", request.method, sh_quote(url)]
    headers = dict(extra_headers or {})
    headers.update(request.headers)
    for name, value in headers.items():
        parts += ["-H", sh_quote(f"{name}: {value}")]
    if request.body is not None:
        parts += ["--data-raw", sh_quote(request.body.decode("utf-8"))]
    return " ".join(parts)


def replay_name(method: str, path: str, check: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", f"{method} {path} {check}".lower()).strip("_")
    return f"test_{slug}"


_ASSERTS = {
    "server-error": 'assert status < 500, f"server error {status}: {body[:200]!r}"',
    "invalid-accepted": ('assert 400 <= status < 500, f"invalid input was accepted with {status}"'),
    "valid-rejected": 'assert status not in (400, 422), f"valid input was refused with {status}"',
    "use-after-delete": 'assert status in (404, 410), f"deleted resource still answers {status}"',
    "created-not-found": 'assert status != 404, "resource that was just created is missing"',
}


def pytest_function(
    *,
    url: str,
    request: Request,
    path_template: str,
    check: str,
    message: str,
    seed: int,
    observed_status: int | None,
    spec_path: str = "openapi.json",
    extra_headers: dict[str, str] | None = None,
    setup: list[tuple[str, Request]] | None = None,
) -> str:
    """Source code of a pytest test (standard library only) that replays the request."""
    headers = dict(extra_headers or {})
    headers.update(request.headers)
    lines = [
        f"def {replay_name(request.method, path_template, check)}():",
        f'    """Found by specprobe (seed {seed}): {_one_line(message)}"""',
        "    import urllib.error",
        "    import urllib.request",
        "",
        "    def send(method, url, headers, data=None):",
        "        req = urllib.request.Request(url, data=data, method=method, headers=headers)",
        "        try:",
        "            with urllib.request.urlopen(req, timeout=10) as resp:",
        '                return resp.status, resp.headers.get("Content-Type", ""), resp.read()',
        "        except urllib.error.HTTPError as err:",
        '            return err.code, err.headers.get("Content-Type", ""), err.read()',
        "",
    ]
    for step_url, step in setup or []:
        step_headers = dict(extra_headers or {})
        step_headers.update(step.headers)
        data = "" if step.body is None else f", {step.body.decode('utf-8')!r}.encode('utf-8')"
        lines.append("    # setup step; ids in the next URL come from this response")
        lines.append(f"    send({step.method!r}, {step_url!r}, {step_headers!r}{data})")
    data = "" if request.body is None else f", {request.body.decode('utf-8')!r}.encode('utf-8')"
    lines.append(
        f"    status, content_type, body = send({request.method!r}, {url!r}, {headers!r}{data})"
    )
    if check in _ASSERTS:
        lines.append("    " + _ASSERTS[check])
    elif check == "undocumented-status" and observed_status is not None:
        lines.append(
            f'    assert status != {observed_status}, "status {observed_status} is not documented"'
        )
    elif check in ("response-schema", "content-type"):
        lines += [
            "    import specprobe",
            "",
            "    problems = specprobe.check_response(",
            f"        {spec_path!r}, {request.method!r}, {path_template!r},",
            "        status, content_type, body,",
            "    )",
            "    assert not problems, problems",
        ]
    else:
        lines.append(f"    assert False, {_one_line(message)!r}  # {check}: see the report")
    return "\n".join(lines) + "\n"


def _one_line(text: str) -> str:
    return " ".join(text.replace('"""', "'''").replace("\\", "/").split())[:300]
