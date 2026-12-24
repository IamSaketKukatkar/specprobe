"""A JSON Schema validator written from scratch, for the subset OpenAPI uses.

One validator handles both OpenAPI dialects by looking at the *shape* of each
keyword instead of asking which draft is in use:

* OpenAPI 3.0 (JSON Schema draft-04 style): ``nullable: true``, boolean
  ``exclusiveMinimum`` / ``exclusiveMaximum`` next to ``minimum`` / ``maximum``,
  ``items`` given as a list.
* OpenAPI 3.1 (JSON Schema 2020-12): ``type`` given as a list, numeric
  ``exclusiveMinimum``, ``prefixItems``, ``const``, boolean schemas.

``$ref`` is supported for local JSON pointers only (``#/components/...``).
Anything else raises :class:`SchemaError`; nothing is ever fetched.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import ipaddress
import math
import re
import uuid
from dataclasses import dataclass
from fractions import Fraction
from typing import Any
from urllib.parse import unquote

__all__ = [
    "SchemaError",
    "Violation",
    "Validator",
    "validate",
    "is_valid",
    "json_equal",
    "resolve_pointer",
    "type_name",
    "SUPPORTED_KEYWORDS",
    "UNSUPPORTED_KEYWORDS",
    "ASSERTED_FORMATS",
]

# Keywords the validator acts on.
SUPPORTED_KEYWORDS = frozenset(
    {
        "$ref",
        "type",
        "nullable",
        "enum",
        "const",
        "multipleOf",
        "maximum",
        "minimum",
        "exclusiveMaximum",
        "exclusiveMinimum",
        "maxLength",
        "minLength",
        "pattern",
        "format",
        "items",
        "prefixItems",
        "additionalItems",
        "maxItems",
        "minItems",
        "uniqueItems",
        "contains",
        "minContains",
        "maxContains",
        "properties",
        "patternProperties",
        "additionalProperties",
        "required",
        "maxProperties",
        "minProperties",
        "propertyNames",
        "dependentRequired",
        "allOf",
        "anyOf",
        "oneOf",
        "not",
        "if",
        "then",
        "else",
    }
)

# Keywords that change validation but are NOT implemented. The loader warns
# when a description uses one, because ignoring them makes checks weaker.
UNSUPPORTED_KEYWORDS = frozenset(
    {
        "unevaluatedProperties",
        "unevaluatedItems",
        "dependentSchemas",
        "dependencies",
        "$dynamicRef",
        "$dynamicAnchor",
        "$recursiveRef",
        "$anchor",
        "$id",
        "contentSchema",
    }
)

MAX_VIOLATIONS = 20
MAX_DEPTH = 200


class SchemaError(Exception):
    """The schema itself is broken or uses something that is not supported."""


@dataclass(frozen=True)
class Violation:
    """One reason an instance does not match a schema."""

    path: str  # JSON pointer into the instance, "" for the root
    keyword: str  # the schema keyword that failed, e.g. "required"
    message: str

    def __str__(self) -> str:
        return f"{self.path or '(root)'}: {self.message}"


def type_name(value: Any) -> str:
    """JSON type name of a Python value (``1.0`` is reported as ``number``)."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_integer(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    return isinstance(value, float) and math.isfinite(value) and value == int(value)


def _matches_type(value: Any, name: str) -> bool:
    if name == "null":
        return value is None
    if name == "boolean":
        return isinstance(value, bool)
    if name == "integer":
        return _is_integer(value)
    if name == "number":
        return _is_number(value)
    if name == "string":
        return isinstance(value, str)
    if name == "array":
        return isinstance(value, list)
    if name == "object":
        return isinstance(value, dict)
    raise SchemaError(f"unknown type {name!r}")


def json_equal(a: Any, b: Any) -> bool:
    """Equality as JSON defines it: ``1 == 1.0`` but ``True != 1``."""
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if _is_number(a) and _is_number(b):
        return a == b
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(json_equal(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(json_equal(v, b[k]) for k, v in a.items())
    return type(a) is type(b) and a == b


def resolve_pointer(root: Any, ref: str) -> Any:
    """Follow a local ``#/a/b`` reference inside ``root``."""
    if not isinstance(ref, str):
        raise SchemaError("$ref must be a string")
    if not ref.startswith("#"):
        raise SchemaError(
            f"$ref {ref!r} points outside this document; only local '#/...' references are followed"
        )
    pointer = unquote(ref[1:])
    if pointer == "":
        return root
    if not pointer.startswith("/"):
        raise SchemaError(f"$ref {ref!r} is not a JSON pointer (anchors are not supported)")
    node = root
    for raw in pointer[1:].split("/"):
        token = raw.replace("~1", "/").replace("~0", "~")
        if isinstance(node, dict) and token in node:
            node = node[token]
        elif isinstance(node, list) and token.isdigit() and int(token) < len(node):
            node = node[int(token)]
        else:
            raise SchemaError(f"$ref {ref!r} does not resolve (no {token!r})")
    return node


_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


def compile_pattern(pattern: str) -> re.Pattern[str]:
    """Compile a schema ``pattern``. Python's ``re`` is close to, but not the same
    as, the ECMA-262 dialect JSON Schema names; see the README limitations."""
    try:
        return _PATTERN_CACHE[pattern]
    except KeyError:
        pass
    if not isinstance(pattern, str):
        raise SchemaError("pattern must be a string")
    if len(pattern) > 2000:
        raise SchemaError("pattern is longer than 2000 characters")
    try:
        compiled = re.compile(pattern)
    except (re.error, RecursionError, OverflowError) as exc:
        raise SchemaError(
            f"pattern {pattern!r} is not a regular expression Python accepts: {exc}"
        ) from None
    if len(_PATTERN_CACHE) < 4096:
        _PATTERN_CACHE[pattern] = compiled
    return compiled


# ---------------------------------------------------------------- formats

_DATE_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})\Z", re.ASCII)
_TIME_RE = re.compile(
    r"^(\d{2}):(\d{2}):(\d{2})(\.\d+)?([zZ]|([+-])(\d{2}):(\d{2}))\Z",
    re.ASCII,
)
_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z", re.ASCII | re.IGNORECASE
)
_EMAIL_RE = re.compile(
    r"^[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+(\.[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+)*"
    r"@[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*\Z"
)
_URI_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:[\x21-\x7e]*\Z")
_URI_BAD = re.compile(r'[<>"{}|\\^`]|%(?![0-9A-Fa-f]{2})')
_HOST_LABEL = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?\Z")


def _fmt_date(value: str) -> bool:
    match = _DATE_RE.match(value)
    if not match:
        return False
    try:
        datetime.date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        return False
    return True


def _time_parts(value: str) -> tuple[int, int, int, int] | None:
    """Return (hour, minute, second, offset_minutes) or None if malformed."""
    match = _TIME_RE.match(value)
    if not match:
        return None
    hour, minute, second = int(match[1]), int(match[2]), int(match[3])
    if hour > 23 or minute > 59 or second > 60:
        return None
    offset = 0
    if match[6]:
        off_h, off_m = int(match[7]), int(match[8])
        if off_h > 23 or off_m > 59:
            return None
        offset = (off_h * 60 + off_m) * (1 if match[6] == "+" else -1)
    return hour, minute, second, offset


def _leap_second_ok(hour: int, minute: int, offset: int) -> bool:
    # A leap second only exists at 23:59:60 UTC.
    utc = (hour * 60 + minute - offset) % (24 * 60)
    return utc == 23 * 60 + 59


def _fmt_time(value: str) -> bool:
    parts = _time_parts(value)
    if parts is None:
        return False
    hour, minute, second, offset = parts
    return second < 60 or _leap_second_ok(hour, minute, offset)


def _fmt_date_time(value: str) -> bool:
    if len(value) < 20 or value[10] not in "Tt":
        return False
    if not _fmt_date(value[:10]):
        return False
    return _fmt_time(value[11:])


def _fmt_uuid(value: str) -> bool:
    if not _UUID_RE.match(value):
        return False
    try:
        uuid.UUID(value)
    except ValueError:
        return False
    return True


def _fmt_ipv4(value: str) -> bool:
    if not value.isascii():
        return False
    try:
        ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return True


def _fmt_ipv6(value: str) -> bool:
    if not value.isascii() or "%" in value:
        return False
    try:
        ipaddress.IPv6Address(value)
    except ValueError:
        return False
    return True


def _fmt_email(value: str) -> bool:
    if len(value) > 254:
        return False
    local, _, _domain = value.rpartition("@")
    return bool(_EMAIL_RE.match(value)) and 0 < len(local) <= 64


def _fmt_uri(value: str) -> bool:
    return bool(_URI_RE.match(value)) and not _URI_BAD.search(value)


def _fmt_hostname(value: str) -> bool:
    if not value or len(value) > 253 or not value.isascii():
        return False
    return all(_HOST_LABEL.match(label) for label in value.split("."))


def _fmt_byte(value: str) -> bool:
    try:
        base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return True


_STRING_FORMATS = {
    "date": _fmt_date,
    "date-time": _fmt_date_time,
    "time": _fmt_time,
    "uuid": _fmt_uuid,
    "ipv4": _fmt_ipv4,
    "ipv6": _fmt_ipv6,
    "email": _fmt_email,
    "uri": _fmt_uri,
    "hostname": _fmt_hostname,
    "byte": _fmt_byte,
}
_INT_FORMATS = {
    "int32": (-(2**31), 2**31 - 1),
    "int64": (-(2**63), 2**63 - 1),
}
ASSERTED_FORMATS = frozenset(_STRING_FORMATS) | frozenset(_INT_FORMATS)


def check_format(value: Any, fmt: str) -> bool:
    """True when ``value`` satisfies ``fmt`` (unknown formats always pass)."""
    if isinstance(value, str) and fmt in _STRING_FORMATS:
        return _STRING_FORMATS[fmt](value)
    if fmt in _INT_FORMATS and _is_integer(value):
        low, high = _INT_FORMATS[fmt]
        return low <= value <= high
    return True


# ---------------------------------------------------------------- validator


class _Stop(Exception):
    """Raised internally once enough violations were collected."""


class Validator:
    """Validates instances against schemas that live inside ``root``.

    ``root`` is the whole document (for example the full OpenAPI description),
    so ``$ref: '#/components/schemas/Pet'`` can be followed.
    """

    def __init__(self, root: Any = None, *, formats: bool = True) -> None:
        self.root = root
        self.formats = formats

    # public -----------------------------------------------------------
    def validate(self, instance: Any, schema: Any, *, limit: int = MAX_VIOLATIONS) -> list:
        out: list[Violation] = []
        root = self.root if self.root is not None else schema
        try:
            self._check(instance, schema, "", out, limit, root, set(), 0)
        except _Stop:
            pass
        except RecursionError:
            raise SchemaError("schema or instance is nested too deeply") from None
        return out

    def is_valid(self, instance: Any, schema: Any) -> bool:
        return not self.validate(instance, schema, limit=1)

    # internals --------------------------------------------------------
    def _ok(self, instance: Any, schema: Any, root: Any, active: set, depth: int) -> bool:
        out: list[Violation] = []
        try:
            self._check(instance, schema, "", out, 1, root, active, depth)
        except _Stop:
            pass
        return not out

    def _check(
        self,
        inst: Any,
        schema: Any,
        path: str,
        out: list,
        limit: int,
        root: Any,
        active: set,
        depth: int,
    ) -> None:
        if schema is True:
            return
        if schema is False:
            self._add(out, limit, path, "false", "no value is allowed here")
            return
        if not isinstance(schema, dict):
            raise SchemaError(f"a schema must be an object or a boolean, got {type_name(schema)}")
        if depth > MAX_DEPTH:
            raise SchemaError("schema or data is nested too deeply (more than 200 levels)")

        def add(keyword: str, message: str) -> None:
            self._add(out, limit, path, keyword, message)

        def sub(value: Any, subschema: Any, subpath: str = path) -> None:
            self._check(value, subschema, subpath, out, limit, root, active, depth + 1)

        def ok(value: Any, subschema: Any) -> bool:
            return self._ok(value, subschema, root, active, depth + 1)

        if "$ref" in schema:
            ref = schema["$ref"]
            key = (ref, id(inst), path)
            if key in active:
                raise SchemaError(f"$ref {ref!r} refers to itself without consuming any data")
            target = resolve_pointer(root, ref)
            active.add(key)
            try:
                sub(inst, target)
            finally:
                active.discard(key)

        # --- any type -------------------------------------------------
        types = schema.get("type")
        if types is not None:
            names = types if isinstance(types, list) else [types]
            nullable = schema.get("nullable") is True and inst is None
            if not nullable and not any(_matches_type(inst, n) for n in names):
                want = " or ".join(str(n) for n in names)
                add("type", f"expected {want}, got {type_name(inst)}")
        if "enum" in schema:
            options = schema["enum"]
            if not isinstance(options, list):
                raise SchemaError("enum must be a list")
            if not any(json_equal(inst, option) for option in options):
                add("enum", f"{_short(inst)} is not one of the allowed values")
        if "const" in schema and not json_equal(inst, schema["const"]):
            add("const", f"expected exactly {_short(schema['const'])}, got {_short(inst)}")

        # --- numbers --------------------------------------------------
        if _is_number(inst):
            self._check_number(inst, schema, add)

        # --- strings --------------------------------------------------
        if isinstance(inst, str):
            if "minLength" in schema and len(inst) < _count(schema, "minLength"):
                add("minLength", f"string is shorter than {schema['minLength']} characters")
            if "maxLength" in schema and len(inst) > _count(schema, "maxLength"):
                add("maxLength", f"string is longer than {schema['maxLength']} characters")
            if "pattern" in schema and not compile_pattern(schema["pattern"]).search(inst):
                add("pattern", f"string does not match pattern {schema['pattern']!r}")

        if self.formats and isinstance(schema.get("format"), str):
            if not check_format(inst, schema["format"]):
                add("format", f"{_short(inst)} is not a valid {schema['format']}")

        # --- arrays ---------------------------------------------------
        if isinstance(inst, list):
            self._check_array(inst, schema, path, add, sub, ok)

        # --- objects --------------------------------------------------
        if isinstance(inst, dict):
            self._check_object(inst, schema, path, add, sub, ok)

        # --- combinators ----------------------------------------------
        if "allOf" in schema:
            for subschema in _schema_list(schema, "allOf"):
                sub(inst, subschema)
        if "anyOf" in schema:
            if not any(ok(inst, s) for s in _schema_list(schema, "anyOf")):
                add("anyOf", "value does not match any of the allowed alternatives")
        if "oneOf" in schema:
            hits = sum(1 for s in _schema_list(schema, "oneOf") if ok(inst, s))
            if hits != 1:
                add("oneOf", f"value matches {hits} alternatives, expected exactly 1")
        if "not" in schema and ok(inst, schema["not"]):
            add("not", "value matches a schema it must not match")
        if "if" in schema:
            branch = "then" if ok(inst, schema["if"]) else "else"
            if branch in schema:
                sub(inst, schema[branch])

    @staticmethod
    def _add(out: list, limit: int, path: str, keyword: str, message: str) -> None:
        out.append(Violation(path, keyword, message))
        if len(out) >= limit:
            raise _Stop

    @staticmethod
    def _check_number(inst: Any, schema: dict, add: Any) -> None:
        if isinstance(inst, float) and not math.isfinite(inst):
            add("type", "NaN and Infinity are not JSON numbers")
            return
        minimum, maximum = schema.get("minimum"), schema.get("maximum")
        ex_min, ex_max = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
        for name, bound in (("minimum", minimum), ("maximum", maximum)):
            if bound is not None and not _is_number(bound):
                raise SchemaError(f"{name} must be a number")
        if minimum is not None:
            if ex_min is True and inst <= minimum:
                add("exclusiveMinimum", f"{inst} is not greater than {minimum}")
            elif inst < minimum:
                add("minimum", f"{inst} is less than the minimum {minimum}")
        if maximum is not None:
            if ex_max is True and inst >= maximum:
                add("exclusiveMaximum", f"{inst} is not less than {maximum}")
            elif inst > maximum:
                add("maximum", f"{inst} is greater than the maximum {maximum}")
        if _is_number(ex_min) and inst <= ex_min:
            add("exclusiveMinimum", f"{inst} is not greater than {ex_min}")
        if _is_number(ex_max) and inst >= ex_max:
            add("exclusiveMaximum", f"{inst} is not less than {ex_max}")
        if "multipleOf" in schema:
            step = schema["multipleOf"]
            if not _is_number(step) or step <= 0:
                raise SchemaError("multipleOf must be a number greater than 0")
            # Fractions make 0.0075 % 0.0001 exact instead of a float accident.
            if Fraction(str(inst)) % Fraction(str(step)) != 0:
                add("multipleOf", f"{inst} is not a multiple of {step}")

    @staticmethod
    def _check_array(inst: list, schema: dict, path: str, add: Any, sub: Any, ok: Any) -> None:
        if "minItems" in schema and len(inst) < _count(schema, "minItems"):
            add("minItems", f"array has {len(inst)} items, fewer than {schema['minItems']}")
        if "maxItems" in schema and len(inst) > _count(schema, "maxItems"):
            add("maxItems", f"array has {len(inst)} items, more than {schema['maxItems']}")
        if schema.get("uniqueItems") is True:
            for i in range(len(inst)):
                if any(json_equal(inst[i], inst[j]) for j in range(i)):
                    add("uniqueItems", f"item {i} is a duplicate")
                    break
        prefix = schema.get("prefixItems")
        items = schema.get("items")
        if isinstance(items, list):  # draft-04 style positional items
            prefix, items = items, schema.get("additionalItems")
        start = 0
        if prefix is not None:
            if not isinstance(prefix, list):
                raise SchemaError("prefixItems must be a list of schemas")
            for i, subschema in enumerate(prefix[: len(inst)]):
                sub(inst[i], subschema, f"{path}/{i}")
            start = len(prefix)
        if items is not None:
            for i in range(start, len(inst)):
                sub(inst[i], items, f"{path}/{i}")
        if "contains" in schema:
            hits = sum(1 for item in inst if ok(item, schema["contains"]))
            low = _count(schema, "minContains") if "minContains" in schema else 1
            if hits < low:
                add("contains", f"{hits} items match 'contains', at least {low} needed")
            if "maxContains" in schema and hits > _count(schema, "maxContains"):
                add("maxContains", f"{hits} items match 'contains', more than allowed")

    @staticmethod
    def _check_object(inst: dict, schema: dict, path: str, add: Any, sub: Any, ok: Any) -> None:
        if "minProperties" in schema and len(inst) < _count(schema, "minProperties"):
            add("minProperties", f"object has fewer than {schema['minProperties']} properties")
        if "maxProperties" in schema and len(inst) > _count(schema, "maxProperties"):
            add("maxProperties", f"object has more than {schema['maxProperties']} properties")
        required = schema.get("required")
        if isinstance(required, list):
            for name in required:
                if name not in inst:
                    add("required", f"required property {name!r} is missing")
        elif required is not None and not isinstance(required, bool):
            raise SchemaError("required must be a list of property names")
        properties = schema.get("properties")
        if properties is None:
            properties = {}
        if not isinstance(properties, dict):
            raise SchemaError("properties must be an object")
        patterns = schema.get("patternProperties") or {}
        if not isinstance(patterns, dict):
            raise SchemaError("patternProperties must be an object")
        additional = schema.get("additionalProperties")
        names = schema.get("propertyNames")
        for key, value in inst.items():
            child = f"{path}/{_escape(key)}"
            matched = False
            if key in properties:
                matched = True
                sub(value, properties[key], child)
            for pattern, subschema in patterns.items():
                if compile_pattern(pattern).search(key):
                    matched = True
                    sub(value, subschema, child)
            if not matched and additional is not None:
                if additional is False:
                    add("additionalProperties", f"property {key!r} is not allowed")
                else:
                    sub(value, additional, child)
            if names is not None and not ok(key, names):
                add("propertyNames", f"property name {key!r} is not allowed")
        dependent = schema.get("dependentRequired")
        if isinstance(dependent, dict):
            for key, needed in dependent.items():
                if key in inst:
                    for name in needed:
                        if name not in inst:
                            add("dependentRequired", f"{key!r} is present so {name!r} is required")


def _count(schema: dict, keyword: str) -> float:
    value = schema[keyword]
    if not _is_number(value) or value < 0:
        raise SchemaError(f"{keyword} must be a non-negative number")
    return value


def _schema_list(schema: dict, keyword: str) -> list:
    value = schema[keyword]
    if not isinstance(value, list) or not value:
        raise SchemaError(f"{keyword} must be a non-empty list of schemas")
    return value


def _escape(key: str) -> str:
    return key.replace("~", "~0").replace("/", "~1")


def _short(value: Any, limit: int = 60) -> str:
    text = repr(value)
    return text if len(text) <= limit else text[: limit - 3] + "..."


def validate(instance: Any, schema: Any, root: Any = None, *, formats: bool = True) -> list:
    """Return the list of :class:`Violation` (empty means the instance is valid)."""
    return Validator(root, formats=formats).validate(instance, schema)


def is_valid(instance: Any, schema: Any, root: Any = None, *, formats: bool = True) -> bool:
    return Validator(root, formats=formats).is_valid(instance, schema)
