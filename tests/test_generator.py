import json
import random

import pytest

from specprobe.generator import HOSTILE_STRINGS, CannotGenerate, Generator
from specprobe.validator import is_valid

ROOT = {
    "components": {
        "schemas": {
            "Tree": {
                "type": "object",
                "required": ["value"],
                "properties": {
                    "value": {"type": "integer"},
                    "children": {"type": "array", "items": {"$ref": "#/components/schemas/Tree"}},
                },
                "additionalProperties": False,
            },
            "Forever": {
                "type": "object",
                "required": ["next"],
                "properties": {"next": {"$ref": "#/components/schemas/Forever"}},
            },
            "Base": {
                "type": "object",
                "required": ["id"],
                "properties": {"id": {"type": "integer", "minimum": 1}},
            },
        }
    }
}

SCHEMAS = {
    "integer-range": {"type": "integer", "minimum": -3, "maximum": 3},
    "integer-exclusive-30": {
        "type": "integer",
        "minimum": 0,
        "exclusiveMinimum": True,
        "maximum": 2,
        "exclusiveMaximum": True,
    },
    "integer-exclusive-31": {"type": "integer", "exclusiveMinimum": 10, "exclusiveMaximum": 12},
    "integer-multiple": {"type": "integer", "multipleOf": 7, "minimum": 1, "maximum": 50},
    "int32": {"type": "integer", "format": "int32"},
    "number-range": {"type": "number", "minimum": 0.5, "maximum": 0.75},
    "number-multiple": {"type": "number", "multipleOf": 0.25, "minimum": 0, "maximum": 2},
    "number-exclusive": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 0.001},
    "string-length": {"type": "string", "minLength": 3, "maxLength": 5},
    "string-pattern": {"type": "string", "pattern": "^[A-Z]{2}[0-9]{3}$"},
    "string-pattern-length": {
        "type": "string",
        "pattern": "^[a-z]+$",
        "minLength": 4,
        "maxLength": 6,
    },
    "string-date": {"type": "string", "format": "date"},
    "string-date-time": {"type": "string", "format": "date-time"},
    "string-uuid": {"type": "string", "format": "uuid"},
    "string-email": {"type": "string", "format": "email"},
    "string-uri": {"type": "string", "format": "uri"},
    "string-ipv4": {"type": "string", "format": "ipv4"},
    "string-ipv6": {"type": "string", "format": "ipv6"},
    "string-byte": {"type": "string", "format": "byte"},
    "enum": {"enum": ["a", 1, None, [1], {"k": True}]},
    "const": {"const": {"fixed": [1, 2]}},
    "boolean": {"type": "boolean"},
    "null": {"type": "null"},
    "nullable-30": {"type": "string", "nullable": True, "minLength": 1},
    "type-list-31": {"type": ["integer", "null"], "minimum": 0},
    "array-bounds": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 4},
    "array-unique": {
        "type": "array",
        "items": {"type": "integer", "minimum": 0, "maximum": 5},
        "minItems": 4,
        "uniqueItems": True,
    },
    "array-prefix": {
        "type": "array",
        "prefixItems": [{"type": "string"}, {"type": "integer"}],
        "items": False,
        "minItems": 2,
    },
    "object": {
        "type": "object",
        "required": ["id", "name"],
        "properties": {
            "id": {"type": "integer", "minimum": 1},
            "name": {"type": "string", "minLength": 1},
            "tags": {"type": "array", "items": {"type": "string"}},
        },
        "additionalProperties": False,
    },
    "object-map": {
        "type": "object",
        "additionalProperties": {"type": "integer"},
        "minProperties": 2,
    },
    "object-required-undeclared": {
        "type": "object",
        "required": ["x"],
        "additionalProperties": {"type": "boolean"},
    },
    "allOf": {
        "allOf": [
            {"$ref": "#/components/schemas/Base"},
            {
                "type": "object",
                "required": ["name"],
                "properties": {"name": {"type": "string", "maxLength": 4}},
            },
        ]
    },
    "allOf-tighten": {"allOf": [{"type": "integer", "minimum": 0}, {"maximum": 3}, {"minimum": 2}]},
    "oneOf": {"oneOf": [{"type": "string", "maxLength": 3}, {"type": "integer", "minimum": 100}]},
    "oneOf-overlap": {
        "oneOf": [{"type": "integer", "multipleOf": 2}, {"type": "integer", "multipleOf": 3}]
    },
    "anyOf": {"anyOf": [{"type": "string", "format": "date"}, {"type": "null"}]},
    "not": {"type": "integer", "minimum": 0, "maximum": 3, "not": {"const": 2}},
    "ref-recursive": {"$ref": "#/components/schemas/Tree"},
    "no-type-object": {"properties": {"a": {"type": "integer"}}, "required": ["a"]},
    "no-type-string": {"minLength": 2, "maxLength": 2},
    "empty": {},
    "true": True,
}


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_valid_values_always_validate(name):
    schema = SCHEMAS[name]
    for seed in range(40):
        gen = Generator(ROOT, random.Random(seed))
        value = gen.valid(schema)
        json.dumps(value, allow_nan=False)
        assert is_valid(value, schema, ROOT), (name, seed, value)


@pytest.mark.parametrize("name", sorted(SCHEMAS))
def test_boundaries_hostile_and_mutations_are_classified_by_the_validator(name):
    schema = SCHEMAS[name]
    gen = Generator(ROOT, random.Random(11))
    for label, value in gen.boundaries(schema):
        assert is_valid(value, schema, ROOT), ("boundary", label, value)
    for label, value in gen.hostile(schema):
        assert is_valid(value, schema, ROOT), ("hostile", label)
    base = gen.valid(schema)
    for label, value in gen.mutations(schema, base):
        assert not is_valid(value, schema, ROOT), ("mutation", label, value)


def test_same_seed_same_values_different_seed_different_values():
    schema = SCHEMAS["object"]
    first = [Generator(ROOT, random.Random("s|1")).valid(schema) for _ in range(3)]
    again = [Generator(ROOT, random.Random("s|1")).valid(schema) for _ in range(3)]
    other = [Generator(ROOT, random.Random("s|2")).valid(schema) for _ in range(3)]
    assert first == again and first != other


def test_integer_boundaries_hit_both_ends():
    gen = Generator(None, random.Random(0))
    found = dict(gen.boundaries({"type": "integer", "minimum": 1, "maximum": 50}))
    assert found["minimum"] == 1 and found["maximum"] == 50
    assert found["minimum + 1"] == 2 and found["maximum - 1"] == 49
    assert "zero" not in found, "0 is outside the range so it is not a boundary"


def test_string_and_array_boundaries():
    gen = Generator(None, random.Random(0))
    strings = dict(gen.boundaries({"type": "string", "minLength": 2, "maxLength": 40}))
    assert (
        len(strings["shortest allowed string"]) == 2
        and len(strings["longest allowed string"]) == 40
    )
    arrays = dict(gen.boundaries({"type": "array", "items": {"type": "integer"}, "maxItems": 3}))
    assert arrays["empty array"] == [] and len(arrays["most allowed items"]) == 3


def test_object_boundaries_cover_each_property_edge():
    gen = Generator(None, random.Random(0))
    schema = {
        "type": "object",
        "required": ["qty"],
        "properties": {
            "qty": {"type": "integer", "minimum": 0, "maximum": 9},
            "note": {"type": "string"},
        },
    }
    labels = [label for label, _ in gen.boundaries(schema)]
    assert "only required properties" in labels and "every property" in labels
    assert "qty: minimum" in labels and "qty: maximum" in labels


def test_mutations_name_the_broken_rule():
    gen = Generator(None, random.Random(0))
    schema = {
        "type": "object",
        "required": ["qty", "sku"],
        "properties": {
            "qty": {"type": "integer", "minimum": 1, "maximum": 100},
            "sku": {"type": "string", "pattern": "^[A-Z]{3}$"},
            "tags": {
                "type": "array",
                "items": {"type": "string"},
                "maxItems": 2,
                "uniqueItems": True,
            },
        },
        "additionalProperties": False,
    }
    value = {"qty": 5, "sku": "ABC", "tags": ["a"]}
    labels = {label for label, _ in gen.mutations(schema, value)}
    for wanted in (
        "qty: below minimum",
        "qty: above maximum",
        "qty: fraction instead of integer",
        "qty: missing required property",
        "qty: wrong type (string)",
        "qty: null instead of a value",
        "sku: does not match pattern",
        "tags: more items than maxItems",
        "tags: duplicate items",
        "tags: item: wrong type (integer)",
        "unknown extra property",
        "wrong type (array)",
    ):
        assert wanted in labels, wanted


def test_extra_property_is_hostile_when_allowed_and_a_mutation_when_forbidden():
    gen = Generator(None, random.Random(0))
    open_schema = {"type": "object", "properties": {"a": {"type": "integer"}}}
    closed = {**open_schema, "additionalProperties": False}
    assert "unknown extra property" in [label for label, _ in gen.hostile(open_schema)]
    assert "unknown extra property" not in [
        label for label, _ in gen.mutations(open_schema, {"a": 1})
    ]
    assert "unknown extra property" in [label for label, _ in gen.mutations(closed, {"a": 1})]
    assert "unknown extra property" not in [label for label, _ in gen.hostile(closed)]


def test_hostile_strings_respect_length_limits_and_include_unicode_and_control_chars():
    gen = Generator(None, random.Random(0))
    free = dict(gen.hostile({"type": "string"}))
    assert len(free) == len(HOSTILE_STRINGS) + 1
    assert any(len(v) == 10000 for v in free.values())
    assert "\u0000" in free["NUL character"] and "\U0001f600" in free["emoji"]
    short = gen.hostile({"type": "string", "maxLength": 5})
    assert short and all(len(value) <= 5 for _, value in short)
    assert gen.hostile({"type": "string", "enum": ["a"]}) == []


@pytest.mark.parametrize(
    "schema",
    [
        False,
        {"type": "integer", "minimum": 5, "maximum": 4},
        {"type": "string", "minLength": 5, "maxLength": 2},
        {"allOf": [{"type": "string"}, {"type": "integer"}]},
        {"$ref": "#/components/schemas/Forever"},
        {"type": "integer", "multipleOf": 10, "minimum": 1, "maximum": 9},
        {"oneOf": [False, False]},
        {"type": "string", "pattern": "^a$", "minLength": 5},
    ],
)
def test_unsatisfiable_schemas_fail_cleanly(schema):
    with pytest.raises(CannotGenerate):
        Generator(ROOT, random.Random(0)).valid(schema)


def test_recursive_schema_generation_terminates_and_is_bounded():
    gen = Generator(ROOT, random.Random(5))
    for _ in range(30):
        tree = gen.valid({"$ref": "#/components/schemas/Tree"})
        assert len(json.dumps(tree)) < 200_000


def test_unsupported_pattern_falls_back_or_gives_up_without_crashing():
    gen = Generator(None, random.Random(0))
    text = gen.valid({"type": "string", "pattern": "\\b", "minLength": 1})
    assert isinstance(text, str) and text  # \b is unsupported, the plain fallback still fits
    with pytest.raises(CannotGenerate):
        gen.valid({"type": "string", "pattern": "^(?=xyz$)[a-z]{3}$"})
