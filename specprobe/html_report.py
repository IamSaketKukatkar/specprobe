"""A self-contained HTML report.

Everything that came from the API under test (names, messages, bodies) is
escaped. The page has no scripts, no external resources and no links, and a
Content-Security-Policy that allows nothing except its own stylesheet (pinned
by hash), so even a missed escape could not run code.
"""

from __future__ import annotations

import base64
import hashlib
import html

from . import __version__
from .report import _statuses, clean
from .runner import RunResult

__all__ = ["render_html"]

_CSS = """
:root{color-scheme:light dark}
body{font:15px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:16px;
max-width:1100px;margin:auto;color:#1b1f24;background:#fff}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:28px 0 8px}
.sub{color:#57606a;margin:0 0 16px}
.cards{display:flex;flex-wrap:wrap;gap:10px;margin:12px 0}
.card{border:1px solid #d0d7de;border-radius:8px;padding:8px 14px;min-width:110px}
.card b{display:block;font-size:20px}
.tw{overflow-x:auto}
table{border-collapse:collapse;width:100%}
td,th{border-bottom:1px solid #d0d7de;padding:6px 8px;text-align:left;vertical-align:top;
overflow-wrap:anywhere}
th{font-size:13px;color:#57606a}
.f{border:1px solid #d0d7de;border-radius:8px;padding:10px 14px;margin:10px 0}
.f h3{font-size:15px;margin:0 0 4px}
.tag{display:inline-block;border-radius:10px;padding:0 8px;font-size:12px;font-weight:600;
margin-right:6px}
.error{background:#ffebe9;color:#a40e26}.warning{background:#fff8c5;color:#7d4e00}
.ok{color:#1a7f37;font-weight:600}
pre{background:#f6f8fa;border-radius:6px;padding:8px;overflow-x:auto;white-space:pre-wrap;
overflow-wrap:anywhere;font:12.5px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
margin:6px 0}
details{margin:4px 0}summary{cursor:pointer;color:#57606a}
@media (prefers-color-scheme:dark){body{background:#0d1117;color:#e6edf3}
.card,.f,td,th{border-color:#30363d}pre{background:#161b22}.sub,th,summary{color:#8b949e}
.error{background:#4c1d24;color:#ffb3b8}.warning{background:#3d2f00;color:#f2cc60}
.ok{color:#56d364}}
"""


def _e(text: object) -> str:
    return html.escape(clean(str(text)), quote=True)


def render_html(result: RunResult) -> str:
    digest = base64.b64encode(hashlib.sha256(_CSS.encode("utf-8")).digest()).decode("ascii")
    csp = (
        f"default-src 'none'; style-src 'sha256-{digest}'; img-src 'none'; "
        "base-uri 'none'; form-action 'none'"
    )
    errors, warnings = len(result.errors), len(result.warning_findings)
    parts = [
        "<!doctype html>",
        '<html lang="en"><head><meta charset="utf-8">',
        f'<meta http-equiv="Content-Security-Policy" content="{csp}">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<meta name="referrer" content="no-referrer">',
        f"<title>specprobe report: {_e(result.title or result.base_url)}</title>",
        f"<style>{_CSS}</style></head><body>",
        "<h1>specprobe report</h1>",
        f'<p class="sub">{_e(result.title)} &middot; target {_e(result.base_url)} &middot; '
        f"seed {result.seed} &middot; {_e(result.started)} &middot; specprobe {__version__}</p>",
        '<div class="cards">',
        f'<div class="card"><b>{result.requests}</b>requests</div>',
        f'<div class="card"><b>{result.cases_generated}</b>cases generated</div>',
        f'<div class="card"><b>{len(result.operations)}</b>operations</div>',
        f'<div class="card"><b>{errors}</b>errors</div>',
        f'<div class="card"><b>{warnings}</b>warnings</div>',
        f'<div class="card"><b>{result.requests_per_second:.0f}</b>requests / s</div>',
        "</div>",
    ]
    parts.append("<h2>Findings</h2>")
    if not result.findings:
        parts.append('<p class="ok">No findings: every response matched the description.</p>')
    for number, finding in enumerate(result.findings, 1):
        parts.append('<div class="f">')
        parts.append(
            f'<h3>{number}. <span class="tag {_e(finding.severity)}">{_e(finding.severity)}</span>'
            f"{_e(finding.check)} &middot; {_e(finding.operation)}</h3>"
        )
        parts.append(
            f"<div>{_e(finding.message)}</div>"
            f'<div class="sub">seen {finding.count} time(s), first at request '
            f"{finding.found_at_request}; shrunk using {finding.shrink_requests} "
            "extra request(s)</div>"
        )
        if finding.status is not None:
            parts.append(
                f"<div>Response: {finding.status} {_e(finding.content_type or 'no content type')}"
                f"</div><pre>{_e(finding.body_excerpt)}</pre>"
            )
        curl = "\n".join([*finding.setup_curl, finding.curl])
        parts.append(f"<div>Smallest failing request</div><pre>{_e(curl)}</pre>")
        parts.append(
            f"<details><summary>pytest test</summary><pre>{_e(finding.pytest)}</pre></details>"
        )
        parts.append("</div>")
    parts.append('<h2>Operations</h2><div class="tw"><table>')
    parts.append(
        "<tr><th>Operation</th><th>Cases</th><th>Valid</th><th>Invalid</th>"
        "<th>Status codes</th><th>Findings</th></tr>"
    )
    for op in result.operations:
        if op.skipped:
            parts.append(
                f'<tr><td>{_e(op.label)}</td><td colspan="5">skipped: {_e(op.skipped)}</td></tr>'
            )
            continue
        parts.append(
            f"<tr><td>{_e(op.label)}</td><td>{op.cases}</td><td>{op.valid_cases}</td>"
            f"<td>{op.invalid_cases}</td><td>{_e(_statuses(op.statuses))}</td>"
            f"<td>{op.findings}</td></tr>"
        )
    parts.append("</table></div>")
    if result.warnings:
        parts.append("<h2>Notes</h2><ul>")
        parts += [f"<li>{_e(w)}</li>" for w in result.warnings]
        parts.append("</ul>")
    parts.append(f'<p class="sub">Checks run: {_e(", ".join(result.checks))}</p>')
    parts.append("</body></html>")
    return "\n".join(parts) + "\n"
