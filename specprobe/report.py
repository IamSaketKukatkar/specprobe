"""Terminal, JSON and JUnit XML output."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import xml.etree.ElementTree as ET  # noqa: S405 - only used to *write* XML  # nosec B405

from . import __version__
from .checks import CHECKS, ERROR
from .runner import Finding, RunResult

__all__ = ["render_text", "render_json", "render_junit", "render_pytest", "write_output"]


# Line separators, non-characters, and the bidirectional overrides that can
# make text display in a different order than it is stored.
_INVISIBLE = frozenset(
    [0x2028, 0x2029, 0xFFFE, 0xFFFF, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
)


def clean(text: str) -> str:
    """Make any string safe to print: control characters become visible escapes."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch in "\n\t":
            out.append(ch)
        elif code < 0x20 or 0x7F <= code < 0xA0 or code in _INVISIBLE:
            out.append(f"\\x{code:02x}" if code < 0x100 else f"\\u{code:04x}")
        elif 0xD800 <= code <= 0xDFFF:
            out.append(f"\\u{code:04x}")
        else:
            out.append(ch)
    return "".join(out)


def _table(headers: list[str], rows: list[list[str]]) -> list[str]:
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    lines = ["  ".join(h.ljust(widths[i]) for i, h in enumerate(headers)).rstrip()]
    lines.append("  ".join("-" * w for w in widths))
    for row in rows:
        lines.append("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip())
    return lines


def _statuses(counter: dict) -> str:
    return " ".join(f"{code}x{count}" for code, count in sorted(counter.items())) or "-"


def _finding_lines(number: int, finding: Finding) -> list[str]:
    seen = f"seen {finding.count} time{'s' if finding.count != 1 else ''}"
    lines = [
        f"{number}. [{finding.severity}] {finding.check}  {clean(finding.operation)}  "
        f"({seen}, first at request {finding.found_at_request})",
        f"   {clean(finding.message)}",
    ]
    if finding.status is not None:
        body = clean(finding.body_excerpt).replace("\n", " ")
        if len(body) > 160:
            body = body[:160] + "..."
        kind = finding.content_type or "no content type"
        lines.append(f"   response: {finding.status} {kind} {body}".rstrip())
    if finding.shrink_requests:
        used = finding.shrink_requests
        lines.append(f"   smallest failing request (shrunk using {used} extra request(s)):")
    else:
        lines.append("   failing request:")
    for step in finding.setup_curl:
        lines.append(f"     {clean(step)}   # setup step")
    lines.append(f"     {clean(finding.curl)}")
    return lines


def render_text(result: RunResult, *, max_findings: int = 50) -> str:
    """The human-readable report printed to the terminal."""
    title = f" ({result.title})" if result.title else ""
    lines = [
        f"specprobe {__version__}  seed {result.seed}  target {result.base_url}{clean(title)}",
        f"Sent {result.requests} requests in {result.duration_s:.2f} s "
        f"({result.requests_per_second:.0f} requests/s), {result.shrink_requests} of them while "
        f"shrinking. Generated {result.cases_generated} cases for "
        f"{len(result.operations)} operations.",
        "",
    ]
    rows = []
    for op in result.operations:
        if op.skipped:
            rows.append([clean(op.label), "skipped", "", "", clean(op.skipped), ""])
        else:
            rows.append(
                [
                    clean(op.label),
                    str(op.cases),
                    str(op.valid_cases),
                    str(op.invalid_cases),
                    _statuses(op.statuses),
                    str(op.findings),
                ]
            )
    lines += _table(["Operation", "Cases", "Valid", "Invalid", "Statuses", "Findings"], rows)
    for warning in result.warnings:
        lines.append(f"note: {clean(warning)}")
    errors, warnings = result.errors, result.warning_findings
    lines.append("")
    if not result.findings:
        lines.append("No findings: every response matched the description.")
        return "\n".join(lines) + "\n"
    lines.append(
        f"FINDINGS: {len(errors)} error{'s' if len(errors) != 1 else ''}, "
        f"{len(warnings)} warning{'s' if len(warnings) != 1 else ''}"
    )
    for number, finding in enumerate(result.findings[:max_findings], 1):
        lines.append("")
        lines += _finding_lines(number, finding)
    if len(result.findings) > max_findings:
        lines.append("")
        lines.append(f"... {len(result.findings) - max_findings} more in the JSON / HTML report")
    return "\n".join(lines) + "\n"


def render_json(result: RunResult) -> str:
    return json.dumps(result.to_dict(), indent=2, ensure_ascii=True, default=repr) + "\n"


def render_pytest(result: RunResult) -> str:
    """A test module with one replay test per finding."""
    lines = [
        '"""Regression tests written by specprobe. Each test replays one finding."""',
        f"# target: {clean(result.base_url)}  seed: {result.seed}",
        "",
    ]
    used: dict[str, int] = {}
    for finding in result.findings:
        source = finding.pytest
        name = source.split("(", 1)[0][len("def ") :]
        used[name] = used.get(name, 0) + 1
        if used[name] > 1:
            source = source.replace(f"def {name}(", f"def {name}_{used[name]}(", 1)
        lines += ["", source.rstrip("\n"), ""]
    if not result.findings:
        lines.append("# no findings")
    return "\n".join(lines).rstrip("\n") + "\n"


def render_junit(result: RunResult, fail_on: str = "error") -> str:
    """JUnit XML: one test case per (operation, check), so CI shows a clear grid."""
    by_key: dict[tuple[str, str], list[Finding]] = {}
    for finding in result.findings:
        by_key.setdefault((finding.operation, finding.check), []).append(finding)
    suite = ET.Element("testsuite", name="specprobe", hostname="localhost")
    tests = failures = skipped = 0
    for op in result.operations:
        if op.skipped:
            case = ET.SubElement(suite, "testcase", classname=_x(op.label), name="skipped")
            ET.SubElement(case, "skipped", message=_x(op.skipped))
            tests += 1
            skipped += 1
            continue
        for check in result.checks:
            severity = CHECKS[check][0]
            case = ET.SubElement(suite, "testcase", classname=_x(op.label), name=check)
            tests += 1
            found = by_key.get((op.label, check), [])
            if not found:
                continue
            text = "\n\n".join(f"{f.message}\nseen {f.count} time(s)\n{f.curl}" for f in found)
            counts = severity == ERROR or fail_on == "warning"
            if counts and fail_on != "none":
                failures += 1
                node = ET.SubElement(case, "failure", message=_x(found[0].message), type=check)
            else:
                node = ET.SubElement(case, "system-out")
            node.text = _x(text)
    suite.set("tests", str(tests))
    suite.set("failures", str(failures))
    suite.set("errors", "0")
    suite.set("skipped", str(skipped))
    suite.set("time", f"{result.duration_s:.3f}")
    suite.set("timestamp", result.started.rstrip("Z"))
    root = ET.Element("testsuites")
    root.append(suite)
    ET.indent(root)
    return '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="unicode") + "\n"


def _x(text: str) -> str:
    """XML 1.0 cannot hold most control characters at all, even escaped."""
    return clean(text)


def write_output(path: str, text: str) -> None:
    """Write a report atomically; ``-`` means standard output.

    The file is created readable by its owner only (reports can quote response
    bodies from the tested server).
    """
    if path == "-":
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    folder = os.path.dirname(os.path.abspath(path))
    if os.path.isdir(path):
        raise OSError(f"{path} is a folder")
    handle, temp = tempfile.mkstemp(dir=folder, prefix=".specprobe-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as out:
            out.write(text)
        os.replace(temp, path)
    except BaseException:
        try:
            os.unlink(temp)
        except OSError:
            pass
        raise
