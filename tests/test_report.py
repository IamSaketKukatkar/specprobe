import json
import re
import xml.etree.ElementTree as ET

import pytest

from specprobe.html_report import render_html
from specprobe.report import (
    clean,
    render_json,
    render_junit,
    render_pytest,
    render_text,
    write_output,
)
from specprobe.runner import Finding, OpStats, RunResult

NASTY = "<script>alert(\"x\")</script> & 'q' \x00\x1b[31m ‮ ]]> \U0001f600"


def make_result(with_findings=True):
    result = RunResult(
        title=f"Shop {NASTY}",
        base_url="http://127.0.0.1:8000",
        seed=4,
        started="2026-01-02T03:04:05Z",
    )
    result.duration_s, result.requests, result.cases_generated, result.shrink_requests = (
        2.0,
        400,
        380,
        20,
    )
    result.checks = ["server-error", "response-schema", "valid-rejected"]
    ok = OpStats("GET /items", cases=100, valid_cases=80, invalid_cases=20)
    ok.statuses.update({200: 80, 400: 20})
    bad = OpStats(f"POST /items/{NASTY}", cases=100, valid_cases=70, invalid_cases=30, findings=2)
    bad.statuses.update({201: 60, 400: 30, 500: 10})
    skipped = OpStats(
        "POST /upload", skipped=f"request body is only described as image/png {NASTY}"
    )
    result.operations = [ok, bad, skipped]
    result.warnings = [f"schema keyword 'unevaluatedProperties' is ignored {NASTY}"]
    if with_findings:
        common = dict(
            operation=bad.label, kind="valid", label="body: name: emoji", original={"body": {"name": NASTY}}, minimal={"body": {"name": "x"}},
            status=500, content_type="text/html", body_excerpt=f"Traceback {NASTY}", elapsed_ms=3.2,
            curl=f"curl -sS -i -X POST 'http://127.0.0.1:8000/items' --data-raw '{NASTY}'", pytest=f"def test_post_items_server_error():\n    assert False, {NASTY!r}\n",
        )  # fmt: skip
        result.findings = [
            Finding(
                check="server-error",
                severity="error",
                message=f"server answered 500 {NASTY}",
                signature="500",
                count=10,
                found_at_request=42,
                shrink_requests=12,
                **common,
            ),
            Finding(
                check="valid-rejected",
                severity="warning",
                message="valid input was refused with 400",
                signature="x",
                setup_curl=["curl -sS -i -X POST 'http://127.0.0.1:8000/items'"],
                **common,
            ),
        ]
    return result


def test_clean_makes_control_characters_visible():
    assert clean("a\x00b\x1b[0m\x7f \x85") == "a\\x00b\\x1b[0m\\x7f\\u2028\\x85"
    assert clean("tab\tnew\nline \U0001f600 é") == "tab\tnew\nline \U0001f600 é"


def test_text_report_content_and_no_raw_control_characters():
    text = render_text(make_result())
    assert "Sent 400 requests in 2.00 s (200 requests/s), 20 of them while shrinking." in text
    assert "FINDINGS: 1 error, 1 warning" in text
    assert "1. [error] server-error" in text and "(seen 10 times, first at request 42)" in text
    assert "smallest failing request (shrunk using 12 extra request(s)):" in text
    assert "# setup step" in text and "skipped" in text and "200x80 400x20" in text
    assert "\x00" not in text and "\x1b" not in text and "\u202e" not in text
    clean_run = render_text(make_result(with_findings=False))
    assert "No findings: every response matched the description." in clean_run


def test_text_report_truncates_long_lists():
    result = make_result()
    result.findings = result.findings * 30
    text = render_text(result, max_findings=5)
    assert "... 55 more in the JSON / HTML report" in text


def test_json_report_round_trips():
    doc = json.loads(render_json(make_result()))
    assert doc["tool"] == "specprobe" and doc["seed"] == 4
    assert doc["summary"] == {"operations": 3, "errors": 1, "warnings": 1}
    assert doc["findings"][0]["original"]["body"]["name"] == NASTY
    assert doc["operations"][1]["statuses"] == {"201": 60, "400": 30, "500": 10}


@pytest.mark.parametrize(("fail_on", "failures"), [("error", 1), ("warning", 2), ("none", 0)])
def test_junit_is_well_formed_and_counts_follow_the_gate(fail_on, failures):
    xml = render_junit(make_result(), fail_on)
    root = ET.fromstring(xml)  # noqa: S314 - parsing our own output
    suite = root.find("testsuite")
    assert (
        suite.get("tests") == "7"
        and suite.get("failures") == str(failures)
        and suite.get("skipped") == "1"
    )
    assert len(suite.findall("testcase")) == 7
    assert len(suite.findall("testcase/failure")) == failures
    assert len(suite.findall("testcase/skipped")) == 1
    if failures:
        failure = suite.find("testcase/failure")
        assert failure.get("type") == "server-error" and "curl -sS" in failure.text
    assert "\x00" not in xml and "\x1b" not in xml


def test_html_report_is_escaped_and_locked_down():
    page = render_html(make_result())
    assert "<script" not in page.lower()
    assert "&lt;script&gt;alert(&quot;x&quot;)&lt;/script&gt;" in page
    assert "\x00" not in page and "\x1b" not in page and "\u202e" not in page
    csp = re.search(r'http-equiv="Content-Security-Policy" content="([^"]+)"', page).group(1)
    assert "default-src 'none'" in csp and "script-src" not in csp and "unsafe-inline" not in csp
    assert "base-uri 'none'" in csp and "form-action 'none'" in csp
    assert not re.search(r"<(a|img|link|iframe|form|object|embed)\b", page), (
        "no links or external resources at all"
    )
    assert 'http-equiv="refresh"' not in page and " on" not in re.sub(
        r">[^<]*<", "><", page
    ).replace(" one", "")
    assert (
        '<div class="tw"><table>' in page
        and ".tw{overflow-x:auto}" in page
        and "overflow-wrap:anywhere" in page
    )
    assert page.count("<pre>") == page.count("</pre>") and page.count("<div") == page.count(
        "</div>"
    )


def test_html_style_hash_matches_the_style_block():
    import base64
    import hashlib

    page = render_html(make_result(with_findings=False))
    style = re.search(r"<style>(.*?)</style>", page, re.S).group(1)
    digest = base64.b64encode(hashlib.sha256(style.encode("utf-8")).digest()).decode("ascii")
    assert f"style-src 'sha256-{digest}'" in page
    assert "No findings" in page


def test_pytest_module_compiles_and_names_are_unique():
    result = make_result()
    result.findings = [result.findings[0], result.findings[0]]
    source = render_pytest(result)
    compile(source, "<module>", "exec")
    assert (
        "def test_post_items_server_error():" in source
        and "def test_post_items_server_error_2():" in source
    )
    assert "# no findings" in render_pytest(make_result(with_findings=False))


def test_write_output_is_atomic_and_supports_stdout(tmp_path, capsys):
    target = tmp_path / "out" / "report.json"
    target.parent.mkdir()
    target.write_text("old", encoding="utf-8")
    write_output(str(target), "new \U0001f600\n")
    assert target.read_text(encoding="utf-8") == "new \U0001f600\n"
    assert [p.name for p in target.parent.iterdir()] == ["report.json"], "no temp files left behind"
    write_output("-", "to stdout\n")
    assert capsys.readouterr().out == "to stdout\n"
    with pytest.raises(OSError):
        write_output(str(tmp_path / "missing-folder" / "x.json"), "x")
    with pytest.raises(OSError):
        write_output(str(tmp_path / "out"), "x")
    assert [p.name for p in target.parent.iterdir()] == ["report.json"]
