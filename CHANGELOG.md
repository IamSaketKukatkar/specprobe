# Changelog

## 0.1.0 (2026-12-24)

First release.

* OpenAPI 3.0 / 3.1 loader for JSON and a safe YAML subset; `$ref` is followed
  only inside the document.
* JSON Schema validator written from scratch (passes 1,208 of the official
  JSON-Schema-Test-Suite tests for the supported keywords).
* JSON Schema data generator: valid, boundary, hostile and invalid values, with
  the validator as the judge of every value.
* Checks: server errors, undocumented status codes, response schema, content
  type, invalid input accepted, valid input rejected, GET stability, response
  time, create/fetch/delete sequences.
* Shrinking of every failure to a minimal request, printed as a `curl` command
  and a pytest test.
* Loopback-only by default, explicit host allow list, rate cap, header
  redaction.
* Reports: terminal, JSON, JUnit XML, self-contained HTML, replay tests.
* Built-in demo API with 12 planted bugs; `specprobe.cases()` for pytest.
