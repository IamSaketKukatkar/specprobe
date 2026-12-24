# specprobe walkthrough

This file explains every source file in plain English, in the order the data
flows, and ends with five interview questions and honest answers.

## The one-paragraph picture

An OpenAPI file describes an API. `loader.py` turns it into a list of
operations. For each operation `cases.py` asks `generator.py` for values and
builds concrete requests, each labelled "valid" or "invalid" by
`validator.py`. `runner.py` sends them through `client.py`, passes every answer
to `checks.py`, and gives each failure to `shrink.py` to make it small.
`repro.py` turns the small request into a `curl` line and a pytest function,
and `report.py` / `html_report.py` write the results.

## Files

### `specprobe/__init__.py`, `__main__.py`

`__init__.py` holds `__version__` and re-exports `load`, `cases` and
`check_response`. `__main__.py` makes `python -m specprobe` work.

### `specprobe/yamlmini.py`: a small, safe YAML reader

OpenAPI files are usually YAML, and Python has no YAML reader built in. This
one reads the part of YAML that API descriptions use: nested mappings and
lists by indentation, `[a, b]` and `{a: b}` on one or more lines, quoted
strings, `|` and `>` text blocks, comments.

* `loads(text)` is the entry point.
* `_Reader.block / mapping / sequence` walk the lines by indentation.
* `_Reader.block_scalar` handles `|` and `>` with their `+` / `-` endings.
* `_Flow` parses the bracket forms.
* `_plain` decides what an unquoted word is: `true`, `null`, a number, or text.
  It follows YAML 1.2, so `on`, `yes` and `2020-01-01` stay text.

It refuses, with a line number, anything it does not support: anchors (`&a`),
aliases (`*a`), tags (`!!x`), merge keys (`<<`), tabs for indentation,
duplicate keys, a second document. Refusing is safer than guessing. It was
compared against PyYAML on real files (`scripts/yaml_diff.py`).

### `specprobe/loader.py`: OpenAPI into operations

* `parse_spec_text` picks JSON or YAML and returns a dict.
* `load_spec_file` reads a file (20 MB limit) and calls `load_spec`.
* `load_spec` checks the version (3.0 or 3.1), then builds `Operation` objects.
  Each has a method, a path, `Parameter`s, an optional JSON body schema and
  `ResponseDef`s by status code (`200`, `4XX`, `default`).
* `_scan_schemas` walks every schema once, up front. It refuses a `$ref` that
  does not start with `#` (see "Safety" in the README), checks that local
  references point at something, and collects unsupported keywords as warnings.
* `Operation.response_for(status)` finds the documented answer for a status:
  exact code first, then the `2XX` style range, then `default`.
* Operations whose required body is not JSON get a `skip_reason` instead of
  being dropped silently.

### `specprobe/validator.py`: is this value allowed by this schema?

A JSON Schema validator written from scratch.

* `Validator.validate(instance, schema)` returns a list of `Violation`s
  (path, keyword, message), at most 20. `is_valid` returns a bool.
* It works by the shape of the schema, not by a version switch, so it accepts
  both OpenAPI 3.0 style (`nullable: true`, `exclusiveMinimum: true`) and 3.1
  style (`type: ["string", "null"]`, `exclusiveMinimum: 5`).
* `json_equal` compares the way JSON does: `1` equals `1.0`, but `True` does
  not equal `1` (in Python it would).
* `multipleOf` is computed with fractions, so `0.3` is a multiple of `0.1`.
* `resolve_pointer` follows `#/components/schemas/X`. A depth limit stops
  schemas that refer to themselves forever.
* `check_format` checks `date`, `date-time`, `time`, `uuid`, `ipv4`, `ipv6`,
  `email`, `uri`, `hostname`, `byte`, `int32`, `int64`.

Its tests include 1,208 tests from the official JSON-Schema-Test-Suite.

### `specprobe/regexgen.py`: a string that matches a pattern

Schemas often say `pattern: "^[A-Z]{3}-[0-9]{4}$"`. To produce a valid value
you need a string that matches. `parse` turns the pattern into a small tree
(literal, class, group, alternation, repeat) and `generate_from_pattern` walks
the tree making random choices. Lookarounds and backreferences raise
`UnsupportedPattern`, and the generator then falls back to guessing.

### `specprobe/generator.py`: values from a schema

`Generator(root, rng)` has four jobs:

* `valid(schema)`: a random value that satisfies the schema.
* `boundaries(schema)`: the edge values that are still valid: minimum,
  maximum, empty string, longest allowed string, empty list, each enum member,
  `null` if allowed, only the required properties, every property.
* `hostile(schema)`: valid values built from a fixed list of 20 awkward
  strings (emoji, right-to-left text, a NUL character, `' OR 1=1 --`,
  `../../etc/passwd`, very long text).
* `mutations(schema, value)`: invalid values, each breaking one rule, each
  with a label such as `quantity: below minimum`.

`resolve` follows `$ref` and merges `allOf`. The key rule: nothing leaves this
file without passing `ok()`, which asks the validator. If the generator thinks
a value is valid and the validator disagrees, the value is thrown away.

### `specprobe/cases.py`: from operation to concrete requests

* `Case` is one test: path values, query values, header values, a body, a
  kind (`valid` / `invalid`) and a label saying what is special about it.
* `Request` is the wire form: method, target, headers, body bytes.
* `build_cases(spec, op, seed, max_cases)` produces the list, interleaving
  random, boundary, invalid and hostile cases so that a small `--max-cases`
  still gets some of each. The random generator is seeded with
  `"specprobe|seed|METHOD|path"`, so each operation is repeatable alone.
* `param_is_valid` is a subtle one. A query parameter travels as text. The
  text `5` is a valid integer; the text `true` is a valid string. So a
  parameter value is judged by turning it to text and asking whether any
  reading of that text satisfies the schema.
* `classify(case)` re-labels a case as valid or invalid. The shrinker uses it
  so a shrunk "invalid" case is still invalid.

### `specprobe/client.py`: the HTTP client and its fences

Built on `http.client`.

* `check_target` runs before anything is sent: loopback only unless the host
  is named with `--allow-host`; HTTPS for non-loopback unless
  `--allow-plain-http`; no username/password inside the URL.
* `Client.send` waits for the rate cap, sends, reads at most
  `max_response_bytes`, measures the time. It reconnects once if a kept-alive
  connection was closed. Redirects are returned as answers, never followed.
* `TransportError` has a `kind` (`timeout`, `connection`), which becomes the
  `no-response` finding.
* The User-Agent is `specprobe/<version>`.

### `specprobe/checks.py`: the rules

`run_checks(op, case, response, ...)` returns `Failure`s. Each has a check id,
a message, and a *signature*. The signature decides what counts as "the same
problem": for a schema failure it is the failing path and keyword with list
positions replaced by `*`, so `/items/0/price` and `/items/7/price` are one
finding.

### `specprobe/shrink.py`: make the failing request small

* `shrink_value` proposes simpler versions of one value: `0`, half, shorter
  string, `"a"`, a list without one element, an object without one optional
  property.
* `case_rank` orders cases by (length of the JSON, the JSON text), so
  "smaller" is well defined and shrinking always ends.
* `shrink(case, still_fails, gen, budget)` is a greedy loop: try a smaller
  candidate; if `still_fails` says yes, keep it and start again.

### `specprobe/runner.py`: the loop

* `Config` holds the settings; `RunResult` holds findings and per-operation
  statistics.
* `main_pass` builds the cases for each selected operation and calls
  `run_case` for each.
* `record` is where a failure becomes a `Finding`: skip it if the same
  signature was seen (count it), otherwise shrink it, build the curl line and
  the pytest function, and store it. Two failures that shrink to the same
  request are merged.
* `check_stable` re-sends a successful GET once and compares the two answers.
* `stateful_pass` / `sequence` run create, fetch, update, delete, fetch again.
  `linked_item` uses OpenAPI `links`; `_evaluate` understands
  `$response.body#/id` and `$request.path.x`; `_guess_id` is the fallback.

### `specprobe/repro.py`: evidence a person can run

`curl_command` writes a POSIX-quoted one-liner. `pytest_function` writes a
test that uses only the standard library, so it runs anywhere. `redact`
replaces the values of `Authorization`, `Cookie`, API-key style headers and any
header passed with `--header-env`.

### `specprobe/report.py`, `html_report.py`

`render_text`, `render_json`, `render_junit` (one test case per operation and
check, so CI systems show a familiar red/green list), `render_pytest`.
`clean` escapes control characters before anything from a server reaches the
terminal. `write_output` writes to a temporary file and renames it, so a
half-written report never appears. `render_html` builds one file with no
scripts; its only `<style>` block is allowed by a hash in the
Content-Security-Policy.

### `specprobe/api.py`: use from pytest

`cases(spec)` yields `BoundCase` objects for `pytest.mark.parametrize`.
`case.call(base_url)` sends the request with the same safety rules.
`case.assert_conforms(response)` runs the checks and raises `AssertionError`
with the problems listed.

### `specprobe/cli.py`

argparse with subcommands. Numbers are validated when parsed (`--rate 0`,
`--max-cases -1` and `--seed x` all exit with code 2 and one line). `main`
turns every expected error into one line on stderr and the right exit code.

### `specprobe/demo_server.py`

A small shop API on `http.server` with its own OpenAPI description
(`demo_spec()`). `Shop` implements the logic with careful validation. `BUGS`
lists 12 switches; each bug is one `if "name" in self.bugs:` at the place a
real mistake would be made, so the correct and the buggy behaviour sit next to
each other.

### `scripts/`

* `bug_bench.py`: each planted bug alone, many seeds; also the false-alarm
  count on the correct server.
* `bench.py`: cases per second and requests per second.
* `yaml_diff.py`: the YAML reader against PyYAML on a folder of real files.
* `vendor_schema_suite.py`: builds the trimmed copy of the official test suite
  and its `MANIFEST.json`, which records every test left out and why.

### `tests/`

512 tests. One file per module, plus `test_cli.py` for end-to-end runs. They
cover empty and huge inputs, emoji, CRLF line endings, malformed descriptions,
missing and unreadable files, timeouts, dropped connections, refused hosts and
invalid flag values. Servers used in tests listen on 127.0.0.1 with a port
picked by the system.

## Five interview questions

**1. How do you know a generated request is really "valid" or "invalid"? If
that label is wrong, every finding is wrong.**

The generator does not decide. Every value goes through the validator, and the
validator is checked against 1,208 official tests. For parameters I judge the
text form, because that is what the server receives. This design came from a
real mistake: early on, a "wrong type" mutation sent `true` to a string
parameter, the server accepted it (correctly, `"true"` is a string), and the
tool reported a bug that did not exist. Running against the bug-free demo
server with 20 seeds (16,278 requests, 0 findings) is the regression test for
this. The honest limit: the label is only as right as the description. If the
description says "integer" and the author meant "1 to 100", I will call 2^63
valid, and I should, but a person has to read the finding.

**2. How does shrinking work, and where is it weak?**

It is a greedy search. I define an order on requests (shorter JSON first), try
simpler versions one change at a time, and keep a version if the same check
still fails and the request is still of the same kind (valid stays valid).
It ends because each accepted step is strictly smaller. Weak points: it can
stop at a local minimum, since it never tries two changes at once; it costs
real requests (limit 60 per finding); and it can drift to a different bug that
trips the same check. For server errors I require the same status code, for
schema failures I do not, and the README says so. Hypothesis solves this more
cleverly by shrinking the random choices instead of the values.

**3. Why loopback-only, and why refuse remote `$ref`?**

Two different risks. The first is aiming the tool at the wrong thing: it sends
hundreds of odd requests including deletes, so the default must be a server on
your own machine, and anything else has to be named in a flag. The second is
the description itself being hostile. A description is input. If it says
`$ref: http://169.254.169.254/...` and the tool fetches it, the author of that
file has made my machine request an internal address. That is server-side
request forgery. So only `#/...` references are followed, redirects are not
followed, and the HTML report escapes everything because response bodies are
also input.

**4. What did the tool find on real software, and were those real bugs?**

Three example apps from SQLModel, FastAPI and APIFlask: 34 findings from 5
causes. Two causes are crashes I reproduced by hand: an id of 2^63 overflows
SQLite's integer and gives a 500, and a PATCH with `null` for a NOT NULL
column gives a 500. Two causes are description mistakes (404 not documented,
a body not marked required), which matter to client generators but are not
server bugs. One is a judgement call (`true` accepted as an integer). I would
not call any of them vulnerabilities: they are tutorial apps. What I take from
it is that most findings from such a tool are description drift, so the report
must make triage quick. That is why findings are grouped and counted.

**5. What would you do differently, or next?**

Three things. First, the stateful part is shallow: one resource, a fixed
order. RESTler infers which operation produces what another consumes; that is
the right direction. Second, speed: one connection and one request at a time
gives about 1,400 requests per second locally, and a slow server makes that
much worse. A worker pool would help, at the cost of repeatable ordering.
Third, coverage feedback: I generate blindly from the schema. Knowing which
status codes and which response branches have been seen, and steering toward
the unseen ones, would find more with fewer requests. I would also rather
depend on a maintained JSON Schema library in production; I wrote my own here
to learn it and to keep the install empty.
