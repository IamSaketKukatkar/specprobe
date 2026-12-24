# specprobe

![CI](https://github.com/IamSaketKukatkar/specprobe/actions/workflows/ci.yml/badge.svg)

**An automatic API tester.** Give it an OpenAPI 3 description and a running
server. It writes hundreds of requests by itself (correct ones and deliberately
wrong ones), checks every answer against the description, and hands each
failure back as the smallest request that still fails, as a `curl` command and
a pytest test.

It is property-based testing for REST APIs, written from scratch in Python
with no dependencies.

```
$ specprobe run --spec openapi.json --base-url http://127.0.0.1:8000

1. [error] server-error  GET /heroes/{hero_id}  (seen 3 times, first at request 197)
   server answered 500 to a valid request (path parameter hero_id = 2^63)
   response: 500 text/plain Internal Server Error
   smallest failing request (shrunk using 3 extra request(s)):
     curl -sS -i -X GET 'http://127.0.0.1:18001/heroes/9223372036854775808'
```

(That is a real finding from a real run; see [Real example](#real-example-runs).)

## Headline results

All numbers below are from runs on 24 Dec 2026, Apple M5 laptop, macOS 26.6,
Python 3.12.16. The scripts and raw outputs are in this repository.

* **Planted bugs:** the built-in demo API has 12 realistic bugs behind
  switches. With one bug switched on at a time, specprobe found **12 of 12 bugs
  on 20 of 20 seeds** (240 of 240 runs). With no bug switched on it reported
  **0 findings in 20 runs (16,278 requests)**.
  (`python scripts/bug_bench.py --seeds 20`, results in `examples/bug-bench/`.)
* **Real software:** against three example apps from the SQLModel, FastAPI and
  APIFlask repositories, started locally: 2,104 requests, 33 error findings and
  1 warning, which come down to 5 distinct causes. I replayed each cause by
  hand with `curl`. Details and the honest split between "server bug" and
  "description mistake" are [below](#real-example-runs).
* **Speed:** two runs of `scripts/bench.py` gave **1,351 and 1,565 requests
  per second** end to end against the demo server, and **5,403 and 9,729
  generated cases per second** (3,663 and 4,796 per second on GitHub's public
  API description, 845 operations). The laptop was busy with other work during
  both runs (load average 15 to 23), which is why the two runs differ.

## Why this exists

An API description (OpenAPI) is a promise: "these are the inputs I accept and
these are the answers I give". Hand-written API tests check a few examples of
that promise. The bugs live in the inputs nobody wrote an example for: the
number that is one too big, the empty list, the `null` the description allows,
the name with an accent in it.

A machine can read the promise and try those inputs. Good tools for this
already exist (see [Prior art](#prior-art)). I built this one to understand how
they work inside: every part (the YAML reader, the JSON Schema validator, the
data generator, the regular-expression generator, the shrinker, the HTTP
safety rules) is written from scratch here, with tests, so each part can be
explained and checked.

## Quick start

```
python -m venv .venv
.venv/bin/pip install -e .           # no dependencies are installed

specprobe demo                       # demo API with all 12 planted bugs
specprobe demo --bugs none           # the same API, correct: no findings
specprobe demo --bugs unicode-500    # one bug at a time
```

Against your own server (it must be running on your machine):

```
specprobe run --spec openapi.yaml --base-url http://127.0.0.1:8000 \
    --html-out report.html --junit-out junit.xml --pytest-out test_replay.py
```

Other commands:

```
specprobe inspect --spec openapi.yaml      # list operations, say what is skipped and why
specprobe cases --spec openapi.yaml        # print the generated requests, send nothing
specprobe validate --schema s.json --instance data.json
specprobe checks                           # list every check
specprobe demo-server --port 8080 --bugs leak-field
```

Sending a login header (the value is never printed in any report):

```
export API_TOKEN=...
specprobe run --spec openapi.yaml --header-env "Authorization=API_TOKEN"
```

### Inside an existing pytest suite

```python
import pytest
import specprobe


@pytest.mark.parametrize("case", specprobe.cases("openapi.json", max_cases=40), ids=str)
def test_api_contract(case):
    response = case.call("http://127.0.0.1:8000")
    case.assert_conforms(response)
```

## What it checks

| Check | Level | Meaning |
|---|---|---|
| `server-error` | error | the server answered 5xx |
| `no-response` | error | timeout or dropped connection |
| `undocumented-status` | error | the status code is not in the description |
| `content-type` | error | the Content-Type is not the documented one |
| `response-schema` | error | the response body does not match the documented schema |
| `invalid-accepted` | error | an input the description forbids was accepted with 2xx |
| `created-not-found` | error | a resource that was just created cannot be fetched |
| `use-after-delete` | error | a resource can still be fetched after it was deleted |
| `valid-rejected` | warning | an input the description allows was refused with 400/422 |
| `get-not-stable` | warning | the same GET sent twice gave two different answers |
| `slow-response` | warning | slower than `--time-budget-ms` (default 2000) |

## Real example runs

### 1. The demo API with every planted bug (24 Dec 2026)

`specprobe demo --bugs all --seed 1`: 1,120 requests (311 of them spent on
shrinking), 753 generated cases, 9 operations, **21 errors and 2 warnings**.
Full output in every format: `examples/demo/`. Three of the findings, pasted
from `examples/demo/report.txt` (one long `response:` line left out):

```
4. [error] invalid-accepted  GET /items  (seen 1 time, first at request 20)
   invalid input was accepted with 200 (query parameter limit = above maximum)
   smallest failing request (shrunk using 1 extra request(s)):
     curl -sS -i -X GET 'http://127.0.0.1:60306/items?limit=51'

12. [error] server-error  POST /items  (seen 1 time, first at request 154)
   server answered 500 to a valid request (body: description: null)
   response: 500 application/json {"error": "internal error: AttributeError"}
   smallest failing request (shrunk using 7 extra request(s)):
     curl -sS -i -X POST 'http://127.0.0.1:60306/items' -H 'Content-Type: application/json' --data-raw '{"name":"a","price":0,"quantity":0,"category":"part","description":null}'

15. [error] server-error  POST /stats  (seen 1 time, first at request 686)
   server answered 500 to a valid request (body: only required properties)
   response: 500 application/json {"error": "internal error: ZeroDivisionError"}
   failing request:
     curl -sS -i -X POST 'http://127.0.0.1:60306/stats' -H 'Content-Type: application/json' --data-raw '{"values":[]}'
```

How fast each planted bug is found, over 20 seeds with only that bug on
(`examples/bug-bench/results.md`). "Requests sent" counts from the start of the
whole run, so it mostly shows where the operation sits in the description; the
last column is the position inside that operation's own 100 cases.

| Planted bug | Caught by | Seeds | Requests sent until first seen (min / median / max) | Case number in its operation (median / max) |
|---|---|---|---|---|
| `limit-off-by-one`: accepts limit=51, maximum is 50 | `invalid-accepted` | 20/20 | 19 / 20 / 20 | 15 / 15 |
| `unicode-500`: crash on a non-ASCII name | `server-error` | 20/20 | 80 / 87 / 95 | 4 / 4 |
| `missing-field`: fields with value 0 vanish | `response-schema` | 20/20 | 95 / 101.5 / 109 | 18 / 18 |
| `wrong-status`: DELETE answers 200, documented 204 | `undocumented-status` | 20/20 | 379 / 387.5 / 394 | 2 / 2 |
| `negative-quantity`: order quantity 0 accepted | `invalid-accepted` | 20/20 | 561 / 568 / 580 | 86 / 93 |
| `leak-field`: undocumented `internal_cost` in answers | `response-schema` | 20/20 | 4 / 4 / 4 | 1 / 1 |
| `empty-array-crash`: divide by zero on `[]` | `server-error` | 20/20 | 679 / 687 / 695 | 2 / 2 |
| `html-404`: 404 comes back as HTML, documented JSON | `content-type` | 20/20 | 178 / 185 / 197 | 1 / 4 |
| `null-crash`: crash on an allowed `null` | `server-error` | 20/20 | 84 / 144.5 / 161 | 59 / 70 |
| `use-after-delete`: deleted item can still be fetched | `use-after-delete` | 20/20 | 773 / 788 / 799 | 106 / 108 |
| `ignores-enum`: sort value outside the enum accepted | `invalid-accepted` | 20/20 | 589 / 596 / 604 | 11 / 11 |
| `rejects-max-length`: refuses a name of exactly 40 chars | `valid-rejected` | 20/20 | 91 / 97.5 / 105 | 14 / 14 |

Correct server, same 20 seeds: **0 findings, 16,278 requests.** A caveat I want
to be plain about: I wrote both the bugs and the tool, so this table shows the
tool does what it was designed to do. It is not evidence about bugs I did not
think of. The real-software runs below are the fairer test.

### 2. Real open-source example apps (24 Dec 2026)

I cloned three projects, installed them in a throwaway environment, started one
example app from each on 127.0.0.1 and ran `specprobe run --seed 1` with
default settings. The apps are **teaching examples** that use a local SQLite
file. Nothing here is a security problem and nothing was sent to anyone's
server. The descriptions the apps publish, and all reports, are saved in
`examples/real-runs/`.

| App (source) | Versions | Operations | Requests | Findings |
|---|---|---|---|---|
| SQLModel tutorial `docs_src/tutorial/fastapi/teams/tutorial001` ([fastapi/sqlmodel](https://github.com/fastapi/sqlmodel), commit 6fdfe76) | sqlmodel 0.0.51, fastapi 0.168.4, pydantic 2.14.4 | 10 | 1,161 | 20 errors |
| FastAPI tutorial `docs_src/sql_databases/tutorial002` ([fastapi/fastapi](https://github.com/fastapi/fastapi), commit 1144dfe) | fastapi 0.168.4 | 5 | 563 | 10 errors |
| APIFlask `examples/orm/app.py` ([apiflask/apiflask](https://github.com/apiflask/apiflask), commit e6c26b3) | APIFlask 3.1.3, Flask 3.1.3 | 6 | 380 | 3 errors, 1 warning |

The 34 findings have 5 causes. I replayed every cause by hand with `curl` and
read the server log for the two crashes.

| # | What happens (checked by hand) | Findings | My reading |
|---|---|---|---|
| 1 | An id, `offset` or `limit` just outside the 64-bit range answers **500**. `GET /heroes/9223372036854775808` gives 500, `.../9223372036854775807` gives 404. Server log: `OverflowError: Python int too large to convert to SQLite INTEGER`. Same in all three apps. | 18 | Server side: an unhandled edge case. The description says "integer" with no limit, so the request is valid. |
| 2 | `PATCH /heroes/1` with `{"secret_name": null}` answers **500**. Server log: `IntegrityError: NOT NULL constraint failed`. | 4 | Both sides: the description allows `null` for a column the database does not allow to be empty, and the error is not caught. |
| 3 | `404` for an unknown id is not listed among the documented answers (only 200 and 422 are). | 9 | Description mistake. The server behaves sensibly. |
| 4 | `POST /heroes/` with `"age": true` is accepted with 200 (the description says integer or null). | 2 | A mismatch: the framework quietly reads `true` as 1. Debatable, but the description forbids it. |
| 5 | APIFlask `POST /pets` with no body answers 422, but the description does not mark the body as required. | 1 (warning) | Description mistake. |

So: 22 findings (causes 1 and 2) are real crashes you can reproduce with one
`curl` line, 10 (causes 3 and 5) are the description being incomplete, and 2
(cause 4) are a matter of opinion. I have not reported any of this to the
projects; these are tutorials whose goal is to be short, not to handle 2^63.

### 3. Real public API descriptions (read only, nothing sent)

To test the loader and the generator on descriptions I did not write, I read a
17-file sample (18.9 MB of YAML) from
[APIs-guru/openapi-directory](https://github.com/APIs-guru/openapi-directory)
(commit f04b8d0), from small ones (xkcd, 2 operations) to large ones
(GitHub, 845 operations; Stripe, 452), also including Asana, Box,
DigitalOcean, Twilio and Spotify.

* 14 loaded. 3 were refused with a clear message: 2 are Swagger 2.0, 1 uses a
  `$ref` to another file.
* In the 14: 2,439 operations. Cases were generated for 2,367. 69 were skipped
  because their body is not JSON (mostly Stripe's form bodies), and 3 failed
  generation (a schema the generator could not satisfy).
* The YAML reader was compared against PyYAML on the same 17 files
  (`scripts/yaml_diff.py`): 6 files gave identical data, 11 differed only where
  PyYAML applies old YAML 1.1 typing (unquoted dates, `on`/`off`, `12:30`), and
  0 differed in any other way. On the 26 example files of
  [OAI/learn.openapis.org](https://github.com/OAI/learn.openapis.org) (commit
  e2a7747): 25 identical, 1 with a date difference only.

### 4. The official JSON Schema test suite

The validator is checked against the
[JSON-Schema-Test-Suite](https://github.com/json-schema-org/JSON-Schema-Test-Suite)
(commit 5010d02, drafts 4 and 2020-12, which are the bases of OpenAPI 3.0 and
3.1). A trimmed, attributed copy lives in `tests/fixtures/json-schema-test-suite/`
and runs with the unit tests.

* **1,208 of 1,208 kept tests pass** (269 test groups in 38 files).
* 157 tests in those files were left out, and `MANIFEST.json` lists why: 101
  apply only to other drafts, 25 use `dependencies`, 13 use a non-local `$ref`,
  6 use `\p{..}` in a pattern, 6 expect `format` to be ignored (specprobe checks
  formats on purpose), 3 use `dependentSchemas`, 3 use `unevaluatedProperties`.
  Those are unsupported features, listed under [Limitations](#honest-limitations).

## How it works

1. **Load.** Read the description (JSON, or a safe subset of YAML). Follow
   `$ref` only inside the same document. Turn each path + method into an
   operation with its parameters, body schema and documented answers.
2. **Generate.** For each operation build up to `--max-cases` requests in four
   interleaved groups: random valid values, boundary values (smallest, largest,
   empty, longest allowed), invalid values (each breaks exactly one rule: wrong
   type, missing required field, out of range, extra field, too long, not in
   the enum) and hostile strings (emoji, control characters, text that looks
   like SQL or a path). Everything comes from a random generator seeded with
   the seed and the operation name, so the same seed gives the same requests.
3. **Judge.** The generator never decides by itself whether a value is valid.
   Every value is passed through the validator, and the validator's answer is
   the label. A parameter is judged the way the server will see it: as text.
   (`?limit=true` is a valid value for a string parameter.)
4. **Send and check.** One request at a time, on one connection, under the rate
   cap. Each answer goes through the checks above.
5. **Shrink.** For a failure, try smaller versions of the request (drop
   optional fields, shorten strings, move numbers toward 0) and keep a smaller
   one whenever the same check still fails. Stop when nothing smaller fails or
   the budget (60 extra requests) is used.
6. **Sequences.** For "create" operations: create a resource, fetch it, update
   it, delete it, fetch it again. The id is taken from the create answer using
   OpenAPI `links` when the description has them, otherwise by a naming guess
   (`POST /items` with `GET /items/{itemId}`).
7. **Report.** Terminal text, JSON, JUnit XML, one HTML file, and a pytest file
   that replays each finding.

## Safety

This tool sends strange requests on purpose, so by default it is fenced in.

* **Loopback only.** Without flags it only talks to `127.0.0.1`, `localhost`
  and `::1`. Any other host must be named: `--allow-host api.staging.example`.
  Naming the host is the point: you cannot fuzz something by accident.
* **HTTPS for other hosts** unless you add `--allow-plain-http`.
* **No redirects are followed.** A server cannot bounce the tool to another host.
* **No remote `$ref`.** A description can say "the rest of me is at this URL".
  Fetching that would let whoever wrote the file make your machine (or your CI
  runner) request any address it can reach, including internal ones. This is
  called server-side request forgery
  ([OWASP](https://owasp.org/www-community/attacks/Server_Side_Request_Forgery)).
  specprobe refuses such references and tells you to bundle the file first.
* **Rate cap:** 100 requests per second by default (`--rate`).
* **Size and time caps:** 10 s per request, 2 MB per answer, 20 MB per description.
* **Credentials:** only headers you pass are sent. Their values are replaced
  with `<redacted>` in every report, curl line and generated test.
* **Reports are inert:** the HTML report has no scripts and no external files,
  every value is escaped, and it carries a strict Content-Security-Policy.
  Terminal output has control characters and text-direction overrides escaped.

## Design decisions and trade-offs

* **The validator is the judge.** Writing a generator that is right about
  validity for every schema is hard; writing a validator is well understood and
  can be tested against the official suite. So the generator proposes and the
  validator decides. Cost: every generated value is validated at least once,
  which is a large share of generation time.
* **One mutation at a time.** An invalid request breaks exactly one rule, so
  when a server accepts it the report can name the rule.
* **No dependencies.** Slower to build and narrower than using `jsonschema`,
  `hypothesis` and `PyYAML`, but everything can be read in one sitting and
  installed anywhere.
* **Own YAML subset instead of a full parser.** It refuses what it does not
  support (anchors, tags, merge keys, tabs, duplicate keys) instead of guessing.
* **Sequential requests.** One connection keeps runs repeatable and gentle on
  the server. It also caps the speed.
* **Findings are grouped** by operation, check and cause, so 87 identical 404
  complaints become one finding with "seen 87 times".

## Exit codes

| Code | Meaning |
|---|---|
| 0 | finished, nothing at or above the `--fail-on` level (default: error) |
| 1 | findings at or above the `--fail-on` level |
| 2 | bad usage, unreadable or invalid description, refused target, server unreachable |
| 130 | interrupted with Ctrl-C |

Errors are one plain line on stderr, for example
`specprobe: error: example.com is not a loopback address; specprobe only tests 127.0.0.1 / localhost unless you name the host with --allow-host example.com`.

## Honest limitations

* **A subset of JSON Schema.** Not supported: `unevaluatedProperties`,
  `unevaluatedItems`, `dependentSchemas`, `dependencies`, `$dynamicRef`,
  `$anchor`, `$id`-based references, and references outside the document.
  The loader prints a warning when a description uses one of them.
* **Patterns use Python's `re`,** not JavaScript's regex rules, and `\p{..}`
  is not supported. The pattern generator handles a practical subset
  (classes, groups, alternation, counted repeats); for anything else it falls
  back to trying candidates against the pattern.
* **Formats:** `date`, `date-time`, `time`, `uuid`, `ipv4`, `ipv6` follow the
  official tests. `email`, `uri` and `hostname` are loose checks.
* **Very large numbers** are compared as floats, so integers beyond 2^53
  written as floats can be misjudged.
* **JSON bodies only.** Form, multipart and XML bodies are skipped (and
  listed). Cookie parameters and parameters with `content` are ignored.
* **Auth is static headers only.** No OAuth flows, no login step, no token refresh.
* **Stateful testing is shallow:** create, fetch, update, delete on one
  resource. It does not learn dependencies between different resources the way
  RESTler does. A replay test for a sequence re-creates the resource first, but
  the `curl` lines contain the id from the original run.
* **Shrinking can drift.** While shrinking, any failure of the same check
  counts, so a response-schema finding can end on a different field than it
  started on. Server errors must keep the same status code.
* **No GraphQL, no gRPC, no Swagger 2.0.**
* **YAML subset** as described above; YAML 1.2 typing, so `on` and `2020-01-01`
  stay strings.
* **The `curl` lines use POSIX shell quoting.** On Windows use the pytest file.
* It only finds what the description lets it see. A wrong description gives
  wrong findings, which is why each finding should be read by a person.

## Prior art

These tools do this job, and do more of it. I opened each link below on
24 Dec 2026.

* **Schemathesis** (<https://github.com/schemathesis/schemathesis>): the
  mature tool in this space, for OpenAPI, GraphQL and gRPC, built on
  Hypothesis, with stateful testing and many report formats. The paper is
  Hatfield-Dodds and Dygalo, "Deriving Semantics-Aware Fuzzers from Web API
  Schemas" (<https://arxiv.org/abs/2112.10328>); its abstract reports a
  comparison of eight fuzzers on sixteen open-source web services. The arXiv
  page does not name a venue; the Schemathesis README says the work was
  "described at ICSE 2022". I could not load a publisher page to confirm the
  exact track (dblp refused automated access).
* **Hypothesis** (<https://hypothesis.readthedocs.io/en/latest/>): the
  property-based testing library for Python. Its approach to shrinking, where
  the generator controls how values shrink so shrunk values stay valid, is
  explained in <https://hypothesis.works/articles/integrated-shrinking/>.
  specprobe's shrinker is much simpler: it shrinks the finished value and asks
  the validator whether the result is still of the same kind.
* **RESTler** (<https://github.com/microsoft/restler-fuzzer>): stateful REST
  API fuzzing that works out which requests produce what other requests need.
  Paper: Atlidakis, Godefroid and Polishchuk, "RESTler: Stateful REST API
  Fuzzing", ICSE 2019
  (<https://www.microsoft.com/en-us/research/publication/restler-stateful-rest-api-fuzzing/>).
  specprobe's sequences are a small fraction of that idea.
* **Dredd** (<https://github.com/apiaryio/dredd>): checks a server against the
  examples in its description. The repository was archived on 8 Nov 2024.
* The OpenAPI Specification 3.1.0: <https://spec.openapis.org/oas/v3.1.0.html>.

If you need to test a real API at work, use Schemathesis. specprobe is small
enough to read and learn from.

## Project layout

```
specprobe/
  cli.py            command line
  loader.py         OpenAPI reading, $ref resolution
  yamlmini.py       safe YAML subset reader
  validator.py      JSON Schema validator
  generator.py      values from schemas: valid, boundary, invalid, hostile
  regexgen.py       strings that match a pattern
  cases.py          turns an operation into concrete requests
  client.py         HTTP client with the safety rules
  checks.py         the checks applied to every answer
  shrink.py         makes a failing request smaller
  runner.py         the test loop and the stateful sequences
  repro.py          curl lines, pytest functions, redaction
  report.py         text, JSON, JUnit, pytest file
  html_report.py    the HTML report
  api.py            specprobe.cases() for pytest
  demo_server.py    demo API with 12 planted bugs
scripts/
  bug_bench.py            planted-bug benchmark
  bench.py                speed benchmark
  yaml_diff.py            YAML reader vs PyYAML (PyYAML needed only here)
  vendor_schema_suite.py  builds the trimmed copy of the official test suite
tests/                    512 tests, no network beyond 127.0.0.1
examples/                 saved outputs of the runs quoted above
docs/WALKTHROUGH.md       every file explained, plus interview questions
```

## Running the tests

```
.venv/bin/pip install -e ".[dev]"
.venv/bin/ruff check .
.venv/bin/ruff format --check .
.venv/bin/pytest -q                      # 512 passed
.venv/bin/python scripts/bug_bench.py --seeds 20
.venv/bin/python scripts/bench.py
```

The tests start small servers on 127.0.0.1 and never touch the internet.

## License

MIT. The files under `tests/fixtures/json-schema-test-suite/` come from the
JSON-Schema-Test-Suite project and keep its license (included there). The
`openapi.json` files under `examples/real-runs/` were produced by the example
apps of the projects named above (all MIT licensed).
