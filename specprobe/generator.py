"""Generate JSON data from a JSON Schema: valid, boundary, hostile and invalid.

The one rule that keeps this honest: **the validator is the judge**. Every
value this module hands out is run through :mod:`specprobe.validator` first.

* ``valid`` / ``boundaries`` / ``hostile`` only return values the validator
  accepts, so they are inputs the API description says must work.
* ``mutations`` only returns values the validator rejects, so they are inputs
  the description says must be refused.

That means a generator bug can waste a retry, but it cannot mislabel a request.
"""

from __future__ import annotations

import base64
import json
import math
import random
from fractions import Fraction
from typing import Any

from .regexgen import UnsupportedPattern, generate_from_pattern
from .validator import SchemaError, Validator, json_equal, resolve_pointer, type_name

__all__ = ["CannotGenerate", "Generator", "HOSTILE_STRINGS"]

MAX_TRIES = 40
OVERSIZED = 10_000
MAX_BOUNDARY_STRING = 20_000
MAX_BOUNDARY_ITEMS = 500

# Strings that are perfectly legal JSON but that sloppy code trips over.
# They are sent as *valid* input: the only acceptable outcomes are "handled"
# or a clean 4xx. Nothing here is an exploit; it is a robustness check.
HOSTILE_STRINGS: tuple[tuple[str, str], ...] = (
    ("non-ASCII letters", "Zoë Ørsted ça va"),
    ("CJK text", "日本語テキスト"),
    ("emoji", "ok \U0001f600\U0001f680"),
    ("combining accent", "éà"),
    ("right-to-left text", "مرحبا"),
    ("zero-width space", "a​b"),
    ("NUL character", "a\u0000b"),
    ("newline and tab", "line1\nline2\tend"),
    ("carriage return", "a\r\nb"),
    ("control character", "a\u001fb\u007f"),
    ("only spaces", "   "),
    ("looks like SQL", "' OR '1'='1' --"),
    ("looks like HTML", "<script>alert(1)</script>"),
    ("looks like a path", "../../etc/passwd"),
    ("looks like a template", "{{7*7}}${7*7}"),
    ("looks like a shell command", "; cat /etc/hosts #"),
    ("percent signs", "%00%s%n%x"),
    ("quotes and backslash", "\"'\\"),
    ("looks like null", "null"),
    ("looks like a number", "0"),
)

_HOSTILE_NUMBERS: tuple[tuple[str, Any], ...] = (
    ("zero", 0),
    ("negative zero", -0.0),
    ("minus one", -1),
    ("2^31", 2**31),
    ("2^53 + 1", 2**53 + 1),
    ("2^63", 2**63),
    ("-(2^63) - 1", -(2**63) - 1),
    ("very large float", 1e308),
    ("very small float", 1e-7),
)

_WRONG_TYPE_SAMPLES: tuple[tuple[str, Any], ...] = (
    ("string", "specprobe"),
    ("integer", 7),
    ("number", 1.5),
    ("boolean", True),
    ("null", None),
    ("array", []),
    ("object", {}),
)

_ASCII = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_MIXED = _ASCII + " -_.éüñ中文\U0001f600"
_INT_FORMAT_BOUNDS = {"int32": (-(2**31), 2**31 - 1), "int64": (-(2**63), 2**63 - 1)}


class CannotGenerate(Exception):
    """No valid value could be produced for a schema (it may be unsatisfiable)."""


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True)


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class Generator:
    """Schema-driven data generator. ``root`` is the document ``$ref`` points into."""

    def __init__(self, root: Any, rng: random.Random, *, max_depth: int = 4) -> None:
        self.root = root
        self.rng = rng
        self.max_depth = max_depth
        self.validator = Validator(root)

    # ------------------------------------------------------------ helpers
    def ok(self, value: Any, schema: Any) -> bool:
        try:
            return self.validator.is_valid(value, schema)
        except RecursionError:
            return False

    def resolve(self, schema: Any) -> Any:
        """Follow ``$ref`` chains and fold ``allOf`` into one flat schema."""
        seen: set[str] = set()
        return self._resolve(schema, seen, 0)

    def _resolve(self, schema: Any, seen: set, depth: int) -> Any:
        if not isinstance(schema, dict):
            return schema
        if depth > 50:
            raise SchemaError("allOf / $ref nesting is deeper than 50 levels")
        out = schema
        if "$ref" in schema:
            ref = schema["$ref"]
            if ref in seen:
                raise SchemaError(f"$ref {ref!r} refers to itself")
            target = self._resolve(resolve_pointer(self.root, ref), seen | {ref}, depth + 1)
            rest = {k: v for k, v in schema.items() if k != "$ref"}
            if target is False:
                return False
            out = _merge(target if isinstance(target, dict) else {}, rest)
        if isinstance(out, dict) and "allOf" in out:
            parts = out["allOf"]
            if not isinstance(parts, list):
                raise SchemaError("allOf must be a list")
            flat = {k: v for k, v in out.items() if k != "allOf"}
            for part in parts:
                part = self._resolve(part, seen, depth + 1)
                if part is False:
                    return False
                if isinstance(part, dict):
                    flat = _merge(flat, part)
            out = flat
        return out

    # ------------------------------------------------------------ valid data
    def valid(self, schema: Any) -> Any:
        """Return one random value the schema accepts."""
        last_error: Exception | None = None
        for _ in range(MAX_TRIES):
            try:
                value = self._gen(schema, 0)
            except CannotGenerate as exc:
                last_error = exc
                continue
            if self.ok(value, schema):
                return value
        detail = f" ({last_error})" if last_error else ""
        raise CannotGenerate(f"no valid value found after {MAX_TRIES} tries{detail}")

    def _gen(self, schema: Any, depth: int) -> Any:
        if depth > self.max_depth + 12:
            raise CannotGenerate("schema requires unbounded nesting")
        schema = self.resolve(schema)
        if schema is False:
            raise CannotGenerate("schema is 'false'")
        if schema is True or schema is None or schema == {}:
            return self.rng.choice([self._plain_string(1, 8), self.rng.randint(-5, 5), True, None])
        if not isinstance(schema, dict):
            raise SchemaError("a schema must be an object or a boolean")
        rng = self.rng
        if "const" in schema:
            return schema["const"]
        if isinstance(schema.get("enum"), list) and schema["enum"]:
            return rng.choice(schema["enum"])
        for keyword in ("oneOf", "anyOf"):
            options = schema.get(keyword)
            if isinstance(options, list) and options:
                base = {k: v for k, v in schema.items() if k != keyword}
                order = list(range(len(options)))
                rng.shuffle(order)
                for index in order:
                    branch = self.resolve(options[index])
                    if branch is False:
                        continue
                    merged = _merge(base, branch) if isinstance(branch, dict) else base
                    return self._gen(merged, depth + 1)
                raise CannotGenerate(f"every {keyword} branch is 'false'")
        types = schema.get("type")
        if isinstance(types, list):
            names = [t for t in types if t != "null"] or ["null"]
            if "null" in types and rng.random() < 0.1:
                return None
            kind = rng.choice(names)
        elif isinstance(types, str):
            kind = types
        else:
            kind = _infer_type(schema, rng)
        if schema.get("nullable") is True and rng.random() < 0.1:
            return None
        if kind == "null":
            return None
        if kind == "boolean":
            return rng.random() < 0.5
        if kind == "integer":
            return self._number(schema, integer=True)
        if kind == "number":
            return self._number(schema, integer=rng.random() < 0.3)
        if kind == "string":
            return self._string(schema)
        if kind == "array":
            return self._array(schema, depth)
        if kind == "object":
            return self._object(schema, depth)
        raise SchemaError(f"unknown type {kind!r}")

    # numbers -----------------------------------------------------------
    def _bounds(self, schema: dict, integer: bool) -> tuple[Any, Any, bool, bool]:
        """(low, high, low_exclusive, high_exclusive); None means unbounded."""
        low, high = schema.get("minimum"), schema.get("maximum")
        low_x = schema.get("exclusiveMinimum") is True and low is not None
        high_x = schema.get("exclusiveMaximum") is True and high is not None
        ex_low, ex_high = schema.get("exclusiveMinimum"), schema.get("exclusiveMaximum")
        if _is_num(ex_low) and (low is None or ex_low >= low):
            low, low_x = ex_low, True
        if _is_num(ex_high) and (high is None or ex_high <= high):
            high, high_x = ex_high, True
        fmt = schema.get("format")
        if integer and fmt in _INT_FORMAT_BOUNDS:
            f_low, f_high = _INT_FORMAT_BOUNDS[fmt]
            if low is None or low < f_low:
                low, low_x = f_low, False
            if high is None or high > f_high:
                high, high_x = f_high, False
        if integer:
            if low is not None:
                low = math.floor(low) + 1 if low_x else math.ceil(low)
                low_x = False
            if high is not None:
                high = math.ceil(high) - 1 if high_x else math.floor(high)
                high_x = False
        return low, high, low_x, high_x

    def _number(self, schema: dict, *, integer: bool) -> Any:
        rng = self.rng
        low, high, low_x, high_x = self._bounds(schema, integer)
        step = schema.get("multipleOf")
        if low is None and high is None:
            if rng.random() < 0.85:
                low, high = -100, 1000
            else:
                low, high = -(2**31), 2**31 - 1
        elif low is None:
            low = high - 2000
        elif high is None:
            high = low + 2000
        if low > high:
            raise CannotGenerate("minimum is above maximum")
        if _is_num(step) and step > 0:
            unit = Fraction(str(step))
            k_low = math.ceil(Fraction(str(low)) / unit)
            k_high = math.floor(Fraction(str(high)) / unit)
            if k_low > k_high:
                raise CannotGenerate("no multiple fits between minimum and maximum")
            value = rng.randint(k_low, min(k_high, k_low + 10_000)) * unit
            return int(value) if value.denominator == 1 else float(value)
        if integer:
            return rng.randint(int(low), int(high))
        value = round(rng.uniform(low, high), 2)
        if value < low or value > high or (low_x and value == low) or (high_x and value == high):
            value = low + (high - low) / 2
        return value

    # strings -----------------------------------------------------------
    def _plain_string(self, low: int, high: int) -> str:
        rng = self.rng
        alphabet = _ASCII if rng.random() < 0.8 else _MIXED
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(low, high)))

    def _string(self, schema: dict) -> str:
        rng = self.rng
        low = int(schema.get("minLength", 0) or 0)
        high = schema.get("maxLength")
        fmt = schema.get("format")
        pattern = schema.get("pattern")
        if isinstance(pattern, str):
            for _ in range(8):
                try:
                    text = generate_from_pattern(pattern, rng)
                except UnsupportedPattern:
                    break
                if len(text) >= low and (high is None or len(text) <= high):
                    return text
        elif isinstance(fmt, str):
            made = self._formatted(fmt)
            if made is not None:
                return made
        top = low + 12 if high is None else min(int(high), low + 12)
        if top < low:
            raise CannotGenerate("minLength is above maxLength")
        floor = low if low > 0 or top == 0 or rng.random() < 0.05 else 1
        return self._plain_string(floor, max(top, floor))

    def _formatted(self, fmt: str) -> str | None:
        rng = self.rng
        if fmt == "date":
            return (
                f"{rng.randint(1970, 2037):04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
            )
        if fmt == "date-time":
            return (
                f"{rng.randint(1970, 2037):04d}-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}"
                f"T{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"
            )
        if fmt == "time":
            return f"{rng.randint(0, 23):02d}:{rng.randint(0, 59):02d}:{rng.randint(0, 59):02d}Z"
        if fmt == "uuid":
            raw = f"{rng.getrandbits(128):032x}"
            return f"{raw[:8]}-{raw[8:12]}-4{raw[13:16]}-a{raw[17:20]}-{raw[20:]}"
        if fmt == "email":
            return f"{self._word(3, 8)}@{self._word(3, 8)}.example"
        if fmt in ("uri", "url", "iri"):
            return f"https://{self._word(3, 8)}.example/{self._word(1, 6)}"
        if fmt == "hostname":
            return f"{self._word(3, 8)}.example"
        if fmt == "ipv4":
            return ".".join(str(rng.randint(0, 255)) for _ in range(4))
        if fmt == "ipv6":
            return ":".join(f"{rng.randint(0, 65535):x}" for _ in range(8))
        if fmt == "byte":
            raw = bytes(rng.getrandbits(8) for _ in range(rng.randint(0, 12)))
            return base64.b64encode(raw).decode("ascii")
        return None

    def _word(self, low: int, high: int) -> str:
        letters = "abcdefghijklmnopqrstuvwxyz"
        return "".join(self.rng.choice(letters) for _ in range(self.rng.randint(low, high)))

    # arrays and objects --------------------------------------------------
    def _array(self, schema: dict, depth: int, size: int | None = None) -> list:
        rng = self.rng
        low = int(schema.get("minItems", 0) or 0)
        high = schema.get("maxItems")
        prefix = schema.get("prefixItems")
        items = schema.get("items", True)
        if isinstance(items, list):
            prefix, items = items, schema.get("additionalItems", True)
        prefix = prefix if isinstance(prefix, list) else []
        if size is None:
            if depth >= self.max_depth:
                size = low
            else:
                top = low + 3 if high is None else min(int(high), low + 3)
                size = rng.randint(low, max(low, top))
        unique = schema.get("uniqueItems") is True
        out: list = []
        attempts = 0
        while len(out) < size:
            index = len(out)
            sub = prefix[index] if index < len(prefix) else items
            if sub is False:
                break
            value = self._gen(sub, depth + 1)
            attempts += 1
            if unique and any(json_equal(value, other) for other in out):
                if attempts > size * 10 + 20:
                    break
                continue
            out.append(value)
        return out

    def _object(self, schema: dict, depth: int, *, optional: float | None = None) -> dict:
        rng = self.rng
        properties = schema.get("properties")
        properties = properties if isinstance(properties, dict) else {}
        required = schema.get("required")
        required = [r for r in required if isinstance(r, str)] if isinstance(required, list) else []
        chance = optional if optional is not None else (0.0 if depth >= self.max_depth else 0.5)
        out: dict = {}
        for name, sub in properties.items():
            if name in required or rng.random() < chance:
                if sub is False:
                    continue
                try:
                    out[name] = self._gen(sub, depth + 1)
                except CannotGenerate:
                    if name in required:
                        raise
        additional = schema.get("additionalProperties", True)
        for name in required:
            if name not in out:
                out[name] = self._gen(additional if additional is not False else True, depth + 1)
        low = int(schema.get("minProperties", 0) or 0)
        spare = [n for n in properties if n not in out and properties[n] is not False]
        while len(out) < low and spare:
            name = spare.pop()
            out[name] = self._gen(properties[name], depth + 1)
        extra = additional if isinstance(additional, dict) else True
        wants_extra = isinstance(additional, dict) and not properties and chance > 0
        count = 0
        while (len(out) < low or (wants_extra and count < rng.randint(0, 2))) and count < 50:
            if additional is False:
                break
            count += 1
            out.setdefault(f"key{count}", self._gen(extra, depth + 1))
        high = schema.get("maxProperties")
        if _is_num(high):
            for name in [n for n in out if n not in required][: max(0, len(out) - int(high))]:
                del out[name]
        return out

    # ------------------------------------------------------------ boundaries
    def boundaries(self, schema: Any, depth: int = 0) -> list[tuple[str, Any]]:
        """Valid values that sit exactly on the edges the schema allows."""
        out: list[tuple[str, Any]] = []
        try:
            flat = self.resolve(schema)
        except SchemaError:
            return out
        if not isinstance(flat, dict):
            return out
        if isinstance(flat.get("enum"), list):
            out.extend((f"enum value {i + 1}", value) for i, value in enumerate(flat["enum"][:20]))
        for keyword in ("oneOf", "anyOf"):
            options = flat.get(keyword)
            if isinstance(options, list):
                base = {k: v for k, v in flat.items() if k != keyword}
                for i, option in enumerate(options[:8]):
                    try:
                        branch = self.resolve(option)
                        merged = _merge(base, branch) if isinstance(branch, dict) else base
                        out.append((f"{keyword} alternative {i + 1}", self._gen(merged, 1)))
                    except (CannotGenerate, SchemaError):
                        continue
        types = flat.get("type")
        names = types if isinstance(types, list) else [types] if types else []
        if not names and "enum" not in flat and "const" not in flat:
            guess = _infer_type(flat, None)
            names = [guess] if guess else []
        if flat.get("nullable") is True or "null" in names:
            out.append(("null", None))
        try:
            if "integer" in names or "number" in names:
                out.extend(self._number_boundaries(flat, integer="integer" in names))
            if "string" in names:
                out.extend(self._string_boundaries(flat))
            if "boolean" in names:
                out.extend([("true", True), ("false", False)])
            if "array" in names:
                out.extend(self._array_boundaries(flat, depth))
            if "object" in names:
                out.extend(self._object_boundaries(flat, depth))
        except (CannotGenerate, SchemaError):
            pass
        return self._keep(out, schema, want_valid=True)

    def _number_boundaries(self, flat: dict, *, integer: bool) -> list:
        low, high, low_x, high_x = self._bounds(flat, integer)
        out = []
        if low is not None:
            out.append(("minimum", low if not low_x else low + abs(low) * 1e-9 + 1e-9))
            if integer:
                out.append(("minimum + 1", low + 1))
        if high is not None:
            out.append(("maximum", high if not high_x else high - abs(high) * 1e-9 - 1e-9))
            if integer:
                out.append(("maximum - 1", high - 1))
        out.append(("zero", 0))
        return out

    def _string_boundaries(self, flat: dict) -> list:
        out = []
        low = int(flat.get("minLength", 0) or 0)
        high = flat.get("maxLength")
        if "pattern" in flat or "format" in flat:
            return out
        out.append(("shortest allowed string", "a" * low))
        if low == 0:
            out.append(("one character", "a"))
        if _is_num(high) and high <= MAX_BOUNDARY_STRING:
            out.append(("longest allowed string", "a" * int(high)))
        return out

    def _array_boundaries(self, flat: dict, depth: int) -> list:
        out = []
        low = int(flat.get("minItems", 0) or 0)
        high = flat.get("maxItems")
        out.append(
            ("empty array" if low == 0 else "fewest allowed items", self._array(flat, 1, low))
        )
        if low == 0:
            out.append(("one item", self._array(flat, 1, 1)))
        if _is_num(high) and high <= MAX_BOUNDARY_ITEMS:
            out.append(("most allowed items", self._array(flat, self.max_depth, int(high))))
        if depth < 2 and flat.get("items") not in (None, True, False):
            items = flat["items"]
            if not isinstance(items, list):
                for label, value in self.boundaries(items, depth + 1)[:12]:
                    padded = [value] + self._array(flat, self.max_depth, max(low - 1, 0))
                    out.append((f"item: {label}", padded))
        return out

    def _object_boundaries(self, flat: dict, depth: int) -> list:
        out = []
        base = self._object(flat, self.max_depth, optional=0.0)
        out.append(("only required properties", base))
        out.append(("every property", self._object(flat, 1, optional=1.0)))
        properties = flat.get("properties")
        if depth < 2 and isinstance(properties, dict):
            for name, sub in properties.items():
                for label, value in self.boundaries(sub, depth + 1):
                    out.append((f"{name}: {label}", {**base, name: value}))
        return out

    # ------------------------------------------------------------ hostile
    def hostile(self, schema: Any, depth: int = 0) -> list[tuple[str, Any]]:
        """Valid values built to upset careless code (unicode, huge, odd numbers)."""
        out: list[tuple[str, Any]] = []
        try:
            flat = self.resolve(schema)
            if not isinstance(flat, dict) or "enum" in flat or "const" in flat:
                return out
            types = flat.get("type")
            names = types if isinstance(types, list) else [types] if types else []
            if not names:
                guess = _infer_type(flat, None)
                names = [guess] if guess else ["string"]
            if "string" in names:
                out.extend(HOSTILE_STRINGS)
                out.append((f"oversized string ({OVERSIZED} characters)", "A" * OVERSIZED))
            if "integer" in names or "number" in names:
                out.extend(_HOSTILE_NUMBERS)
            if "array" in names and depth < 2:
                low = int(flat.get("minItems", 0) or 0)
                items = flat.get("items", True)
                if not isinstance(items, list) and items is not False:
                    for label, value in self.hostile(items, depth + 1):
                        rest = self._array(flat, self.max_depth, max(low - 1, 0))
                        out.append((f"item: {label}", [value] + rest))
            if "object" in names and depth < 2:
                base = self._object(flat, self.max_depth, optional=0.0)
                properties = flat.get("properties")
                if isinstance(properties, dict):
                    for name, sub in properties.items():
                        for label, value in self.hostile(sub, depth + 1):
                            out.append((f"{name}: {label}", {**base, name: value}))
                out.append(("unknown extra property", {**base, "specprobe_extra": "x"}))
        except (CannotGenerate, SchemaError):
            pass
        return self._keep(out, schema, want_valid=True)

    # ------------------------------------------------------------ invalid
    def mutations(self, schema: Any, value: Any, depth: int = 0) -> list[tuple[str, Any]]:
        """Values close to ``value`` that the schema must reject.

        Each label names the rule that is broken (and where), never the value,
        so equal labels mean "the same kind of mistake".
        """
        out: list[tuple[str, Any]] = []
        try:
            flat = self.resolve(schema)
        except SchemaError:
            return out
        if not isinstance(flat, dict):
            return out
        flat = self._pick_branch(flat, value)
        own = type_name(value)
        wide = depth < 2
        for name, sample in _WRONG_TYPE_SAMPLES:
            if name == own or (own == "integer" and name == "number"):
                continue
            if wide or name in ("string", "integer", "null"):
                label = "null instead of a value" if name == "null" else f"wrong type ({name})"
                out.append((label, sample))
        if isinstance(flat.get("enum"), list):
            out.append(("value outside enum", f"{value}_not_in_enum"))
        if "const" in flat:
            out.append(("value differs from const", f"{value}_changed"))
        if _is_num(value):
            out.extend(self._number_mutations(flat, value))
        if isinstance(value, str):
            out.extend(self._string_mutations(flat, value))
        if isinstance(value, list):
            out.extend(self._array_mutations(flat, value, depth))
        if isinstance(value, dict):
            out.extend(self._object_mutations(flat, value, depth))
        return self._keep(out, schema, want_valid=False)

    def _pick_branch(self, flat: dict, value: Any) -> dict:
        for keyword in ("oneOf", "anyOf"):
            options = flat.get(keyword)
            if isinstance(options, list):
                for option in options:
                    try:
                        branch = self.resolve(option)
                    except SchemaError:
                        continue
                    if isinstance(branch, dict) and self.ok(value, branch):
                        base = {k: v for k, v in flat.items() if k != keyword}
                        return _merge(base, branch)
        return flat

    def _number_mutations(self, flat: dict, value: Any) -> list:
        out = []
        integer = flat.get("type") == "integer"
        low, high, low_x, high_x = self._bounds(flat, integer)
        if low is not None:
            out.append(("below minimum", low - 1))
            if low_x:
                out.append(("equal to exclusive minimum", low))
        if high is not None:
            out.append(("above maximum", high + 1))
            if high_x:
                out.append(("equal to exclusive maximum", high))
        if integer:
            out.append(("fraction instead of integer", int(value) + 0.5))
        step = flat.get("multipleOf")
        if _is_num(step) and step > 0:
            out.append(
                (
                    "not a multiple of multipleOf",
                    float(Fraction(str(value)) + Fraction(str(step)) / 2),
                )
            )
        return out

    def _string_mutations(self, flat: dict, value: str) -> list:
        out = []
        low = int(flat.get("minLength", 0) or 0)
        high = flat.get("maxLength")
        if low > 0:
            out.append(("shorter than minLength", (value or "a")[: low - 1].ljust(low - 1, "a")))
            out.append(("empty string", ""))
        if _is_num(high) and high < 1_000_000:
            out.append(("longer than maxLength", (value + "a" * (int(high) + 1))[: int(high) + 1]))
        if "pattern" in flat:
            out.extend(
                ("does not match pattern", text) for text in ("", "!", value + " !\n", "\u0000")
            )
        if isinstance(flat.get("format"), str):
            out.append((f"not a valid {flat['format']}", f"not-a-{flat['format']}"))
        return out

    def _array_mutations(self, flat: dict, value: list, depth: int) -> list:
        out = []
        low = int(flat.get("minItems", 0) or 0)
        high = flat.get("maxItems")
        if low > 0:
            out.append(("fewer items than minItems", value[: low - 1]))
        if _is_num(high) and high < 2000:
            filler = value[0] if value else "x"
            padded = (value + [filler] * (int(high) + 1))[: int(high) + 1]
            out.append(("more items than maxItems", padded))
        if flat.get("uniqueItems") is True and value:
            out.append(("duplicate items", value + [value[0]]))
        items = flat.get("items")
        if value and depth < 3 and isinstance(items, dict):
            for label, bad in self.mutations(items, value[0], depth + 1):
                out.append((f"item: {label}", [bad] + value[1:]))
        return out

    def _object_mutations(self, flat: dict, value: dict, depth: int) -> list:
        out = []
        required = flat.get("required")
        if isinstance(required, list):
            for name in required:
                if name in value:
                    out.append((f"{name}: missing required property", _without(value, name)))
        out.append(("unknown extra property", {**value, "specprobe_extra": "x"}))
        properties = flat.get("properties")
        if depth < 3 and isinstance(properties, dict):
            for name, sub in properties.items():
                if name in value:
                    for label, bad in self.mutations(sub, value[name], depth + 1):
                        out.append((f"{name}: {label}", {**value, name: bad}))
        return out

    # ------------------------------------------------------------ filter
    def _keep(self, pairs: list, schema: Any, *, want_valid: bool) -> list:
        """Drop duplicates and anything the validator disagrees with."""
        seen: set[str] = set()
        out = []
        for label, value in pairs:
            try:
                key = _dumps(value)
            except (TypeError, ValueError):
                continue
            if key in seen:
                continue
            try:
                valid = self.ok(value, schema)
            except SchemaError:
                continue
            if valid == want_valid:
                seen.add(key)
                out.append((label, value))
        return out


def _without(mapping: dict, name: str) -> dict:
    return {k: v for k, v in mapping.items() if k != name}


def _infer_type(schema: dict, rng: random.Random | None) -> str | None:
    """Guess the intended type of a schema that has no ``type`` keyword."""
    if any(k in schema for k in ("properties", "required", "additionalProperties")):
        return "object"
    if any(k in schema for k in ("items", "prefixItems", "minItems", "maxItems", "uniqueItems")):
        return "array"
    if any(k in schema for k in ("minLength", "maxLength", "pattern")):
        return "string"
    if any(k in schema for k in ("minimum", "maximum", "multipleOf", "exclusiveMinimum")):
        return "number"
    if schema.get("format") in _INT_FORMAT_BOUNDS:
        return "integer"
    if "format" in schema:
        return "string"
    if rng is None:
        return None
    return rng.choice(["string", "integer", "boolean", "number"])


_TAKE_MAX = ("minimum", "minLength", "minItems", "minProperties")
_TAKE_MIN = ("maximum", "maxLength", "maxItems", "maxProperties")


def _merge(a: dict, b: dict) -> dict:
    """Combine two schemas that must both hold (what ``allOf`` means).

    This is an approximation used only to *guide* generation; the validator
    still checks the result against the original schema.
    """
    out = dict(a)
    for key, value in b.items():
        if key not in out:
            out[key] = value
            continue
        current = out[key]
        if key == "properties" and isinstance(current, dict) and isinstance(value, dict):
            merged = dict(current)
            for name, sub in value.items():
                merged[name] = {"allOf": [merged[name], sub]} if name in merged else sub
            out[key] = merged
        elif key == "required" and isinstance(current, list) and isinstance(value, list):
            out[key] = list(dict.fromkeys([*current, *value]))
        elif key in _TAKE_MAX and _is_num(current) and _is_num(value):
            out[key] = max(current, value)
        elif key in _TAKE_MIN and _is_num(current) and _is_num(value):
            out[key] = min(current, value)
        elif key == "type":
            out[key] = _intersect_types(current, value)
        elif key == "enum" and isinstance(current, list) and isinstance(value, list):
            out[key] = [x for x in current if any(json_equal(x, y) for y in value)]
        elif key == "additionalProperties" and (current is False or value is False):
            out[key] = False
        else:
            out[key] = value
    return out


def _intersect_types(a: Any, b: Any) -> Any:
    left = a if isinstance(a, list) else [a]
    right = b if isinstance(b, list) else [b]
    both = [t for t in left if t in right]
    if not both and "integer" in left + right and "number" in left + right:
        both = ["integer"]
    if not both:
        return b
    return both[0] if len(both) == 1 else both
