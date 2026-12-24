"""Build the trimmed copy of the JSON-Schema-Test-Suite used by the tests.

Usage (from the repository root, after cloning the suite somewhere):

    git clone https://github.com/json-schema-org/JSON-Schema-Test-Suite.git /tmp/suite
    python scripts/vendor_schema_suite.py /tmp/suite

It copies only the files for keywords specprobe implements, keeps only the
test cases that apply to the two dialects OpenAPI uses (draft-04 shapes for
OpenAPI 3.0, 2020-12 for OpenAPI 3.1), and drops cases that need a feature
specprobe says it does not have. Every dropped case is counted with a reason
in ``MANIFEST.json`` so nothing is hidden.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess  # nosec B404 - fixed argv, used only to read the suite's commit id
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from specprobe.validator import UNSUPPORTED_KEYWORDS  # noqa: E402

FILES = [
    "additionalProperties", "allOf", "anyOf", "boolean_schema", "const", "contains", "default",
    "dependentRequired", "enum", "if-then-else", "infinite-loop-detection", "items", "maxItems",
    "maxLength", "maxProperties", "maximum", "minItems", "minLength", "minProperties", "minimum",
    "multipleOf", "not", "oneOf", "pattern", "patternProperties", "properties", "propertyNames",
    "ref", "required", "type", "uniqueItems", "format-date", "format-date-time", "format-time",
    "format-uuid", "format-ipv4", "format-ipv6", "optional/float-overflow",
]  # fmt: skip
DIALECTS = (4, 2020)
OUT = os.path.join("tests", "fixtures", "json-schema-test-suite")


def compatible(expression: str | None, version: int) -> bool:
    """The matching algorithm from the suite's README."""
    if expression is None:
        return True
    ok = True
    for constraint in expression.split(","):
        if constraint.startswith("<="):
            bound = int(constraint[2:])
            ok = version <= bound
        elif constraint.startswith("="):
            bound = int(constraint[1:])
            ok = version == bound
        else:
            bound = int(constraint)
            ok = version >= bound
        if version <= bound:
            break
    return ok


def why_unsupported(schema: object, names: bool = False) -> str | None:
    """Reason a schema is outside the supported subset, or None."""
    if isinstance(schema, dict):
        for key, value in schema.items():
            if not names:
                if key in ("enum", "const", "default", "examples"):
                    continue
                if key in UNSUPPORTED_KEYWORDS:
                    return f"uses {key}"
                if key == "$ref" and isinstance(value, str) and not value.startswith("#"):
                    return "uses a non-local $ref"
                if key in ("pattern",) and isinstance(value, str) and "\\p{" in value:
                    return "uses a Unicode property escape (\\p{..}) in a pattern"
            if key == "patternProperties" and isinstance(value, dict):
                if any("\\p{" in k for k in value):
                    return "uses a Unicode property escape (\\p{..}) in a pattern"
            name_map = key in ("properties", "patternProperties", "$defs", "definitions")
            reason = why_unsupported(value, name_map and not names)
            if reason:
                return reason
    elif isinstance(schema, list):
        for value in schema:
            reason = why_unsupported(value)
            if reason:
                return reason
    return None


def main(argv: list[str]) -> int:
    if len(argv) != 2 or not os.path.isdir(argv[1]):
        print("usage: vendor_schema_suite.py PATH_TO_JSON_SCHEMA_TEST_SUITE", file=sys.stderr)
        return 2
    suite = argv[1]
    tests_dir = os.path.join(suite, "validation", "tests")
    commit = subprocess.run(  # nosec B603 B607
        ["git", "-C", suite, "rev-parse", "HEAD"], capture_output=True, text=True, check=False
    ).stdout.strip()
    if os.path.isdir(OUT):
        shutil.rmtree(OUT)
    os.makedirs(os.path.join(OUT, "optional"))
    manifest: dict = {
        "source": "https://github.com/json-schema-org/JSON-Schema-Test-Suite",
        "commit": commit,
        "dialects": list(DIALECTS),
        "files": {},
        "dropped": {},
    }
    kept_cases = kept_tests = 0
    for name in FILES:
        with open(os.path.join(tests_dir, name + ".json"), encoding="utf-8") as handle:
            doc = json.load(handle)
        kept = []
        for case in doc["tests"]:
            if not any(compatible(case.get("compatibility"), d) for d in DIALECTS):
                reason = "applies only to other JSON Schema drafts"
            elif "format-annotation" in case.get("tags", []):
                reason = "expects format to be ignored (specprobe asserts these formats)"
            elif "externalSchemas" in case:
                reason = "uses a non-local $ref"
            else:
                reason = why_unsupported(case["schema"])
            if reason:
                manifest["dropped"][reason] = manifest["dropped"].get(reason, 0) + len(
                    case["tests"]
                )
                continue
            kept.append(case)
        if not kept:
            continue
        kept_cases += len(kept)
        count = sum(len(case["tests"]) for case in kept)
        kept_tests += count
        manifest["files"][name + ".json"] = count
        target = os.path.join(OUT, *name.split("/")) + ".json"
        with open(target, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(
                {"description": doc.get("description", name), "tests": kept}, handle, indent=1
            )
            handle.write("\n")
    manifest["kept_cases"] = kept_cases
    manifest["kept_tests"] = kept_tests
    with open(os.path.join(OUT, "MANIFEST.json"), "w", encoding="utf-8", newline="\n") as handle:
        json.dump(manifest, handle, indent=1)
        handle.write("\n")
    shutil.copy(os.path.join(suite, "LICENSE"), os.path.join(OUT, "LICENSE"))
    print(f"kept {kept_tests} tests in {kept_cases} cases from {len(manifest['files'])} files")
    for reason, count in sorted(manifest["dropped"].items()):
        print(f"dropped {count:4d}: {reason}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
