import json
import math
from pathlib import Path

import pytest

from specprobe.validator import (
    SchemaError,
    Validator,
    check_format,
    is_valid,
    json_equal,
    resolve_pointer,
    validate,
)

SUITE = Path(__file__).parent / "fixtures" / "json-schema-test-suite"
SUITE_FILES = sorted(p for p in SUITE.rglob("*.json") if p.name != "MANIFEST.json")


def test_suite_is_present_and_matches_manifest():
    manifest = json.loads((SUITE / "MANIFEST.json").read_text(encoding="utf-8"))
    assert len(SUITE_FILES) == len(manifest["files"]) >= 30
    total = 0
    for path in SUITE_FILES:
        doc = json.loads(path.read_text(encoding="utf-8"))
        total += sum(len(case["tests"]) for case in doc["tests"])
    assert total == manifest["kept_tests"] > 1000


@pytest.mark.parametrize("path", SUITE_FILES, ids=lambda p: p.stem)
def test_official_json_schema_test_suite(path):
    """Every kept case of the official suite must give the official answer."""
    doc = json.loads(path.read_text(encoding="utf-8"))
    wrong = []
    for case in doc["tests"]:
        for test in case["tests"]:
            got = Validator(case["schema"]).is_valid(test["data"], case["schema"])
            if got != test["valid"]:
                wrong.append(f"{case['description']} / {test['description']}")
    assert not wrong


# ---- OpenAPI 3.0 shapes (not in the JSON Schema suite) -------------------


def test_nullable_allows_null_only_when_true():
    assert is_valid(None, {"type": "string", "nullable": True})
    assert not is_valid(None, {"type": "string", "nullable": False})
    assert not is_valid(None, {"type": "string"})
    assert not is_valid(5, {"type": "string", "nullable": True})


def test_boolean_exclusive_bounds_openapi_30():
    schema = {
        "type": "integer",
        "minimum": 1,
        "exclusiveMinimum": True,
        "maximum": 5,
        "exclusiveMaximum": True,
    }
    assert [n for n in range(0, 7) if is_valid(n, schema)] == [2, 3, 4]
    loose = {"minimum": 1, "exclusiveMinimum": False}
    assert is_valid(1, loose)


def test_numeric_exclusive_bounds_openapi_31():
    schema = {"exclusiveMinimum": 0, "exclusiveMaximum": 1}
    assert is_valid(0.5, schema) and not is_valid(0, schema) and not is_valid(1, schema)


def test_type_list_and_integer_valued_float():
    assert is_valid(None, {"type": ["string", "null"]})
    assert is_valid(3.0, {"type": "integer"})
    assert not is_valid(3.5, {"type": "integer"})
    assert not is_valid(True, {"type": "integer"})
    assert not is_valid(True, {"type": "number"})


def test_nan_and_infinity_are_not_numbers():
    assert not is_valid(math.nan, {"type": "number"})
    assert not is_valid(math.inf, {"minimum": 0})


def test_multiple_of_is_exact_for_decimals():
    assert is_valid(0.0075, {"multipleOf": 0.0001})
    assert not is_valid(0.00751, {"multipleOf": 0.0001})
    assert is_valid(19.99, {"multipleOf": 0.01})


def test_min_length_counts_characters_not_bytes():
    assert is_valid("\U0001f600\U0001f600", {"maxLength": 2})
    assert not is_valid("\U0001f600\U0001f600\U0001f600", {"maxLength": 2})


def test_violation_reports_path_keyword_and_message():
    schema = {
        "type": "object",
        "required": ["items"],
        "properties": {"items": {"type": "array", "items": {"type": "object", "required": ["id"]}}},
    }
    found = validate({"items": [{"id": 1}, {}]}, schema)
    assert len(found) == 1
    assert found[0].path == "/items/1" and found[0].keyword == "required"
    assert "id" in str(found[0])


def test_json_pointer_escapes_in_paths():
    found = validate(
        {"a/b": {"c~d": 1}}, {"properties": {"a/b": {"properties": {"c~d": {"type": "string"}}}}}
    )
    assert found[0].path == "/a~1b/c~0d"


def test_violations_are_capped():
    data = list(range(1000))
    assert len(validate(data, {"items": {"type": "string"}})) == 20


def test_local_ref_into_root_document():
    root = {"components": {"schemas": {"Pet": {"type": "object", "required": ["name"]}}}}
    schema = {"$ref": "#/components/schemas/Pet"}
    assert is_valid({"name": "x"}, schema, root)
    assert not is_valid({}, schema, root)


def test_recursive_schema_is_followed_through_data():
    root = {
        "$defs": {
            "node": {
                "type": "object",
                "properties": {"next": {"$ref": "#/$defs/node"}},
                "additionalProperties": False,
            }
        }
    }
    deep = {"next": {"next": {"next": {}}}}
    assert is_valid(deep, {"$ref": "#/$defs/node"}, root)
    assert not is_valid({"next": {"next": {"bad": 1}}}, {"$ref": "#/$defs/node"}, root)


def test_ref_cycle_without_progress_is_an_error_not_a_hang():
    root = {"$defs": {"a": {"$ref": "#/$defs/b"}, "b": {"$ref": "#/$defs/a"}}}
    with pytest.raises(SchemaError, match="refers to itself"):
        is_valid(1, {"$ref": "#/$defs/a"}, root)


@pytest.mark.parametrize(
    "ref",
    [
        "http://169.254.169.254/latest/meta-data",
        "https://example.com/s.json",
        "file:///etc/passwd",
        "other.yaml#/Pet",
        "//evil.example/x",
    ],
)
def test_remote_and_file_refs_are_never_followed(ref):
    with pytest.raises(SchemaError, match="only local"):
        is_valid(1, {"$ref": ref})


def test_broken_pointer_and_anchor_refs_are_errors():
    with pytest.raises(SchemaError, match="does not resolve"):
        resolve_pointer({"a": {}}, "#/a/b")
    with pytest.raises(SchemaError, match="anchors"):
        resolve_pointer({}, "#anchor")
    assert resolve_pointer({"a b": [10, 20]}, "#/a%20b/1") == 20


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "strnig"},
        {"enum": "abc"},
        {"minimum": "1"},
        {"multipleOf": 0},
        {"minLength": -1},
        {"pattern": "("},
        {"pattern": "a" * 3000},
        {"allOf": []},
        {"properties": []},
        {"required": "name"},
        {"prefixItems": {}},
        "not a schema",
    ],
)
def test_malformed_schemas_raise_schema_error(schema):
    instance = (
        {"name": 1}
        if isinstance(schema, dict) and "required" in schema
        else "x"
        if "pattern" in str(schema) or "minLength" in str(schema)
        else [1]
        if "prefixItems" in str(schema)
        else 1
    )
    if schema == {"properties": []}:
        instance = {"a": 1}
    with pytest.raises(SchemaError):
        validate(instance, schema)


def test_deeply_nested_instance_does_not_crash():
    deep = current = []
    for _ in range(5000):
        nxt = []
        current.append(nxt)
        current = nxt
    root = {"$defs": {"n": {"type": "array", "items": {"$ref": "#/$defs/n"}}}}
    try:
        assert is_valid(deep, {"$ref": "#/$defs/n"}, root) in (True, False)
    except SchemaError as exc:
        assert "nested too deeply" in str(exc)


@pytest.mark.parametrize(
    ("fmt", "good", "bad"),
    [
        ("date", "2024-02-29", "2023-02-29"),
        ("date-time", "2024-01-01T00:00:00Z", "2024-01-01 00:00:00"),
        ("date-time", "2016-12-31T23:59:60Z", "2016-12-31T12:00:60Z"),
        ("uuid", "2eb8aa08-aa98-11ea-b4aa-73b441d16380", "2eb8aa08aa9811eab4aa73b441d16380"),
        ("ipv4", "192.168.0.1", "256.1.1.1"),
        ("ipv6", "::1", "12345::"),
        ("email", "joe@example.com", "joe.example.com"),
        ("uri", "https://example.com/a?b=c", "//no-scheme"),
        ("hostname", "api.example.com", "-bad-.example"),
        ("byte", "aGVsbG8=", "not base64!"),
    ],
)
def test_string_formats(fmt, good, bad):
    assert check_format(good, fmt)
    assert not check_format(bad, fmt)
    assert not check_format(good + "\n", fmt), "a trailing newline must not slip through"


def test_integer_formats_and_unknown_formats():
    assert check_format(2**31 - 1, "int32") and not check_format(2**31, "int32")
    assert check_format(-(2**63), "int64") and not check_format(2**63, "int64")
    assert check_format("anything", "some-custom-format")
    assert check_format(12, "date"), "formats only apply to their own type"
    assert is_valid("nope", {"format": "date"}, formats=False)
    assert not is_valid("nope", {"format": "date"})


def test_json_equal_follows_json_not_python():
    assert json_equal(1, 1.0) and not json_equal(True, 1) and not json_equal(0, False)
    assert json_equal({"a": [1, {"b": None}]}, {"a": [1.0, {"b": None}]})
    assert not json_equal([1, 2], [2, 1]) and not json_equal("1", 1)


def test_unicode_keys_values_and_patterns():
    schema = {"type": "object", "properties": {"näme": {"pattern": "^日本"}}, "required": ["näme"]}
    assert is_valid({"näme": "日本語"}, schema)
    assert not is_valid({"näme": "nihongo"}, schema)
