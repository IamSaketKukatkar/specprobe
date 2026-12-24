import pytest

from specprobe.yamlmini import YamlError, loads

PETSTORE = """\
openapi: "3.0.0"
info:
  version: 1.0.0
  title: Swagger Petstore   # trailing comment
  description: |
    Multi-line
      indented text.

    Second paragraph.
paths:
  /pets/{petId}:
    get:
      summary: Info for a specific pet
      operationId: showPetById
      tags:
        - pets
      parameters:
        - name: petId
          in: path
          required: true
          schema:
            type: string
        - $ref: '#/components/parameters/limit'
      responses:
        '200':
          description: >-
            Expected response
            to a valid request
        default: {description: unexpected error, x-codes: [1, 2.5, -3, true, null, ~, "a,b"]}
"""


def test_reads_a_typical_openapi_document():
    doc = loads(PETSTORE)
    assert doc["openapi"] == "3.0.0" and doc["info"]["version"] == "1.0.0"
    assert doc["info"]["title"] == "Swagger Petstore"
    assert doc["info"]["description"] == "Multi-line\n  indented text.\n\nSecond paragraph.\n"
    get = doc["paths"]["/pets/{petId}"]["get"]
    assert get["tags"] == ["pets"]
    assert get["parameters"][0] == {
        "name": "petId",
        "in": "path",
        "required": True,
        "schema": {"type": "string"},
    }
    assert get["parameters"][1] == {"$ref": "#/components/parameters/limit"}
    assert get["responses"]["200"]["description"] == "Expected response to a valid request"
    assert get["responses"]["default"]["x-codes"] == [1, 2.5, -3, True, None, None, "a,b"]


def test_crlf_bom_and_trailing_whitespace():
    text = "\ufeff" + PETSTORE.replace("\n", "\r\n")
    assert loads(text) == loads(PETSTORE)


@pytest.mark.parametrize(
    ("text", "want"),
    [
        ("a: 1", {"a": 1}),
        ("a: 0x1F", {"a": "0x1F"}),
        ("a: 1.5e3", {"a": 1500.0}),
        ("a: 012", {"a": 12}),
        ("a: yes", {"a": "yes"}),
        ("a: No", {"a": "No"}),
        ("a: 12:30", {"a": "12:30"}),
        ("a: 2024-01-01", {"a": "2024-01-01"}),
        ("a: 'it''s'", {"a": "it's"}),
        ('a: "tab\\t\\u00e9\\x41\\n"', {"a": "tab\t\u00e9A\n"}),
        ("a: http://example.com/x#frag", {"a": "http://example.com/x#frag"}),
        ("a: b # c", {"a": "b"}),
        ("'200': ok", {"200": "ok"}),
        ("200: ok", {"200": "ok"}),
        ("true: 1", {"true": 1}),
        ("/a/{b}#c: 1", {"/a/{b}#c": 1}),
        ("a:\n- 1\n- 2", {"a": [1, 2]}),
        ("a:\n  - b: 1\n    c: 2\n  -\n    d: 3", {"a": [{"b": 1, "c": 2}, {"d": 3}]}),
        ("- - 1\n  - 2\n- 3", [[1, 2], 3]),
        ("a: []\nb: {}", {"a": [], "b": {}}),
        ("a: [1, [2, {b: c}], 'x, y']", {"a": [1, [2, {"b": "c"}], "x, y"]}),
        ('a:\n  {\n    "k": [1,\n      2]\n  }', {"a": {"k": [1, 2]}}),
        ("a: |\n  x\n  y\n", {"a": "x\ny\n"}),
        ("a: |-\n  x\n", {"a": "x"}),
        ("a: |+\n  x\n\nb: 1", {"a": "x\n\n", "b": 1}),
        ("a: >\n  x\n  y\n\n  z\n", {"a": "x y\nz\n"}),
        ("a: long\n  plain\n  text\nb: 1", {"a": "long plain text", "b": 1}),
        ("a:\n  plain on next line", {"a": "plain on next line"}),
        ("---\na: 1\n...", {"a": 1}),
        ("a:", {"a": None}),
        ("emoji: \U0001f600 \u65e5\u672c", {"emoji": "\U0001f600 \u65e5\u672c"}),
        ('{"json": [1, 2]}', {"json": [1, 2]}),
        ("", None),
        ("# only a comment\n", None),
        ("just a scalar", "just a scalar"),
    ],
)
def test_scalars_and_shapes(text, want):
    assert loads(text) == want


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("a: &anchor 1", "anchors"),
        ("a: *alias", "anchors"),
        ("a: !!python/object/apply:os.system ['id']", "tags"),
        ("<<: {a: 1}", "merge keys"),
        ("a:\n\tb: 1", "tabs"),
        ("a: 1\na: 2", "duplicate key"),
        ("a: [1, 2", "never closed"),
        ('a: "open', "never closed"),
        ("a: 1\n   b: 2", "indentation"),
        ("a: 1\n---\nb: 2", "second YAML document"),
        ("%YAML 1.2\n---\na: 1", "directives"),
        ('a: "bad \\q escape"', "unknown escape"),
        ("? complex\n: key", "complex mapping keys"),
        ("a: 1\nb", "expected 'key: value'"),
    ],
)
def test_unsupported_or_broken_yaml_gives_a_clear_error(text, message):
    with pytest.raises(YamlError, match=message):
        loads(text)


def test_error_messages_carry_the_line_number():
    with pytest.raises(YamlError, match="line 3"):
        loads("a: 1\nb: 2\nc: &x 3")


def test_billion_laughs_cannot_expand():
    bomb = 'a: &a ["lol","lol"]\nb: &b [*a,*a]\nc: [*b,*b]'
    with pytest.raises(YamlError, match="anchors"):
        loads(bomb)


def test_deep_nesting_is_refused():
    with pytest.raises(YamlError, match="deep"):
        loads("a: " + "[" * 500 + "]" * 500)
    deep_block = "".join("  " * i + "k:\n" for i in range(300))
    with pytest.raises(YamlError, match="deep"):
        loads(deep_block)


def test_large_document_parses_in_reasonable_time():
    rows = "".join(f"  /p{i}:\n    get:\n      summary: path {i}\n" for i in range(20000))
    doc = loads("paths:\n" + rows)
    assert len(doc["paths"]) == 20000 and doc["paths"]["/p19999"]["get"]["summary"] == "path 19999"
