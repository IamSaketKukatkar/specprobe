import json
import os
import sys

import pytest

from specprobe.loader import SpecError, load_spec, load_spec_file, parse_spec_text

MINIMAL = {
    "openapi": "3.1.0",
    "info": {"title": "T", "version": "1"},
    "paths": {
        "/a/{id}": {
            "parameters": [
                {"name": "id", "in": "path", "required": True, "schema": {"type": "integer"}},
                {"name": "trace", "in": "query", "schema": {"type": "string"}},
            ],
            "get": {
                "operationId": "getA",
                "parameters": [
                    {
                        "name": "trace",
                        "in": "query",
                        "required": True,
                        "schema": {"type": "integer"},
                    },
                    {"$ref": "#/components/parameters/Lang"},
                    {"name": "Authorization", "in": "header", "schema": {"type": "string"}},
                    {"name": "session", "in": "cookie", "schema": {"type": "string"}},
                ],
                "responses": {
                    "200": {"$ref": "#/components/responses/Ok"},
                    "4XX": {"description": "bad"},
                    "default": {"description": "?"},
                },
            },
            "post": {
                "requestBody": {"$ref": "#/components/requestBodies/Body"},
                "responses": {"201": {"description": "made"}},
            },
        }
    },
    "components": {
        "parameters": {"Lang": {"name": "X-Lang", "in": "header", "schema": {"type": "string"}}},
        "responses": {
            "Ok": {
                "description": "ok",
                "content": {"Application/JSON": {"schema": {"type": "object"}}},
            }
        },
        "requestBodies": {
            "Body": {
                "required": True,
                "content": {"application/vnd.api+json": {"schema": {"type": "object"}}},
            }
        },
    },
}


def test_operations_parameters_and_responses_are_resolved():
    spec = load_spec(MINIMAL)
    assert [op.label for op in spec.operations] == ["GET /a/{id}", "POST /a/{id}"]
    get = spec.operations[0]
    params = {(p.location, p.name): p for p in get.parameters}
    assert set(params) == {("path", "id"), ("query", "trace"), ("header", "X-Lang")}
    assert params[("query", "trace")].required and params[("query", "trace")].schema == {
        "type": "integer"
    }
    assert get.response_for(200).content == {"application/json": {"type": "object"}}
    assert get.response_for(404).status == "4XX"
    assert get.response_for(500).status == "default"
    post = spec.operations[1]
    assert post.body_required and post.body_media_type == "application/vnd.api+json"
    assert post.response_for(404) is None
    assert spec.find("getA") is get and spec.find("nope") is None


def _doc(**changes):
    doc = json.loads(json.dumps(MINIMAL))
    doc.update(changes)
    return doc


@pytest.mark.parametrize(
    ("doc", "message"),
    [
        ({"swagger": "2.0", "paths": {}}, "Swagger 2.0"),
        ({"info": {}}, "no 'openapi'"),
        ({"openapi": "4.0.0"}, "not supported"),
        ({"openapi": 3.0}, "no 'openapi'"),
        ({"openapi": "3.0.0", "paths": []}, "'paths' must be an object"),
        ({"openapi": "3.0.0", "paths": {"pets": {}}}, "must start with '/'"),
        ({"openapi": "3.0.0", "paths": {"/p": {"get": []}}}, "must be an object"),
        ({"openapi": "3.0.0", "paths": {"/p": {"get": {"parameters": {}}}}}, "must be a list"),
        (
            {"openapi": "3.0.0", "paths": {"/p": {"get": {"parameters": [{"name": "x"}]}}}},
            "valid 'in'",
        ),
        (
            {"openapi": "3.0.0", "paths": {"/p": {"get": {"responses": []}}}},
            "'responses' must be an object",
        ),
    ],
)
def test_bad_descriptions_give_one_line_errors(doc, message):
    with pytest.raises(SpecError, match=message):
        load_spec(doc)


@pytest.mark.parametrize(
    "ref",
    [
        "http://169.254.169.254/latest/meta-data/iam",
        "https://evil.example/schema.json#/Pet",
        "file:///etc/passwd",
        "../secrets.yaml#/x",
        "schemas/pet.yaml",
    ],
)
def test_remote_and_file_refs_are_refused_at_load_time(ref):
    doc = _doc()
    doc["components"]["schemas"] = {
        "Pet": {"type": "object", "properties": {"owner": {"$ref": ref}}}
    }
    with pytest.raises(SpecError, match="outside the document"):
        load_spec(doc)


def test_ref_strings_inside_examples_are_data_not_references():
    doc = _doc()
    doc["components"]["schemas"] = {
        "Pet": {
            "type": "object",
            "example": {"$ref": "http://example.com/x"},
            "default": {"$ref": "nope"},
        }
    }
    assert load_spec(doc).operations


def test_broken_and_circular_component_refs():
    doc = _doc()
    doc["components"]["parameters"]["Lang"] = {"$ref": "#/components/parameters/Missing"}
    with pytest.raises(SpecError, match="broken reference"):
        load_spec(doc)
    doc = _doc()
    doc["components"]["parameters"] = {
        "Lang": {"$ref": "#/components/parameters/Loop"},
        "Loop": {"$ref": "#/components/parameters/Lang"},
    }
    with pytest.raises(SpecError, match="refers to itself"):
        load_spec(doc)


def test_recursive_schemas_are_allowed():
    doc = _doc()
    doc["components"]["schemas"] = {
        "Node": {"type": "object", "properties": {"next": {"$ref": "#/components/schemas/Node"}}}
    }
    assert len(load_spec(doc).operations) == 2


def test_unsupported_keywords_and_skipped_operations_are_reported():
    doc = _doc()
    doc["components"]["schemas"] = {
        "A": {
            "type": "object",
            "unevaluatedProperties": False,
            "properties": {"dependencies": {"type": "string"}},
        }
    }
    doc["paths"]["/upload"] = {
        "post": {
            "requestBody": {
                "required": True,
                "content": {"multipart/form-data": {"schema": {"type": "object"}}},
            },
            "responses": {"200": {"description": "ok"}},
        }
    }
    doc["paths"]["/b/{missing}"] = {"get": {"responses": {"200": {"description": "ok"}}}}
    spec = load_spec(doc)
    text = "\n".join(spec.warnings)
    assert "unevaluatedProperties" in text
    assert "'dependencies'" not in text, (
        "a property that happens to be named like a keyword is fine"
    )
    assert "POST /upload is skipped" in text and "JSON bodies only" in text
    assert "GET /b/{missing} is skipped" in text


def test_load_from_json_and_yaml_files_with_unicode(tmp_path):
    doc = _doc(info={"title": "Caf\u00e9 \U0001f600", "version": "1"})
    as_json = tmp_path / "spec.json"
    as_json.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    assert load_spec_file(as_json).title == "Caf\u00e9 \U0001f600"
    as_yaml = tmp_path / "spec.yaml"
    as_yaml.write_bytes(
        b"\xef\xbb\xbfopenapi: 3.0.3\r\ninfo:\r\n  title: Caf\xc3\xa9\r\n  version: '1'\r\n"
        b"paths:\r\n  /x:\r\n    get:\r\n      responses:\r\n        '200':\r\n          description: ok\r\n"
    )
    spec = load_spec_file(str(as_yaml))
    assert spec.title == "Caf\u00e9" and spec.operations[0].label == "GET /x"


def test_file_problems_are_plain_errors(tmp_path):
    with pytest.raises(SpecError, match="does not exist"):
        load_spec_file(tmp_path / "missing.json")
    with pytest.raises(SpecError, match="is a folder"):
        load_spec_file(tmp_path)
    empty = tmp_path / "empty.json"
    empty.write_text("", encoding="utf-8")
    with pytest.raises(SpecError, match="is empty"):
        load_spec_file(empty)
    broken = tmp_path / "broken.json"
    broken.write_text('{"openapi": "3.0.0",', encoding="utf-8")
    with pytest.raises(SpecError, match="not valid JSON"):
        load_spec_file(broken)
    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe\x00\x01")
    with pytest.raises(SpecError, match="not UTF-8"):
        load_spec_file(binary)
    a_list = tmp_path / "list.json"
    a_list.write_text("[1, 2]", encoding="utf-8")
    with pytest.raises(SpecError, match="top level must be an object"):
        load_spec_file(a_list)
    bad_yaml = tmp_path / "bad.yaml"
    bad_yaml.write_text("openapi: 3.0.0\npaths: &x {}\n", encoding="utf-8")
    with pytest.raises(SpecError, match="YAML"):
        load_spec_file(bad_yaml)


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="chmod 000 does not block reads on Windows or as root",
)
def test_unreadable_file(tmp_path):
    secret = tmp_path / "spec.json"
    secret.write_text("{}", encoding="utf-8")
    secret.chmod(0)
    try:
        with pytest.raises(SpecError, match="permission denied"):
            load_spec_file(secret)
    finally:
        secret.chmod(0o600)


def test_oversized_file_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr("specprobe.loader.MAX_SPEC_BYTES", 100)
    big = tmp_path / "big.json"
    big.write_text(json.dumps(MINIMAL), encoding="utf-8")
    with pytest.raises(SpecError, match="larger than"):
        load_spec_file(big)


def test_very_deep_json_is_refused_not_a_crash():
    text = '{"openapi": "3.0.0", "x": ' + "[" * 100000 + "]" * 100000 + "}"
    with pytest.raises(SpecError):
        load_spec(parse_spec_text(text))


def test_large_description_loads():
    paths = {f"/r{i}/{{id}}": MINIMAL["paths"]["/a/{id}"] for i in range(3000)}
    spec = load_spec(_doc(paths=paths))
    assert len(spec.operations) == 6000
