"""Load an OpenAPI 3.0 / 3.1 description and turn it into a list of operations.

Security notes (see README "Safety"):

* ``$ref`` is followed only inside the same document (``#/...``). A reference to
  a URL or another file is refused. An API description is input data, and if a
  tool fetches whatever a description points at, the author of the description
  can make the tool call internal addresses (server-side request forgery) or
  read local files.
* Files are size-capped and parsed with ``json`` or the small YAML subset
  reader in :mod:`specprobe.yamlmini` (no tags, no anchors).
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .validator import UNSUPPORTED_KEYWORDS, SchemaError, resolve_pointer
from .yamlmini import YamlError
from .yamlmini import loads as yaml_loads

__all__ = [
    "SpecError",
    "Parameter",
    "ResponseDef",
    "Operation",
    "Spec",
    "load_spec",
    "load_spec_file",
    "parse_spec_text",
    "MAX_SPEC_BYTES",
]

MAX_SPEC_BYTES = 20 * 1024 * 1024
METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")
_JSON_MEDIA = re.compile(r"^application/(.+\+)?json$", re.IGNORECASE)
# Headers OpenAPI says must not be described as parameters, plus ones the
# HTTP client must control itself.
_IGNORED_HEADERS = {"accept", "content-type", "authorization", "host", "content-length"}


class SpecError(Exception):
    """The API description cannot be used. The message is one plain line."""


@dataclass
class Parameter:
    name: str
    location: str  # "path", "query" or "header"
    required: bool
    schema: Any


@dataclass
class ResponseDef:
    status: str  # "200", "4XX" or "default"
    content: dict[str, Any]  # media type -> schema (or None when no schema is given)
    links: dict[str, Any] = field(default_factory=dict)


@dataclass
class Operation:
    method: str  # upper case
    path: str  # template, e.g. /items/{itemId}
    operation_id: str | None
    parameters: list[Parameter]
    body_schema: Any = None
    body_required: bool = False
    body_media_type: str | None = None
    responses: dict[str, ResponseDef] = field(default_factory=dict)
    skip_reason: str | None = None
    secured: bool = False

    @property
    def label(self) -> str:
        return f"{self.method} {self.path}"

    def response_for(self, status: int) -> ResponseDef | None:
        """The documented response for a status code (exact, then 2XX, then default)."""
        exact = self.responses.get(str(status))
        if exact is not None:
            return exact
        wide = self.responses.get(f"{status // 100}XX") or self.responses.get(f"{status // 100}xx")
        return wide if wide is not None else self.responses.get("default")


@dataclass
class Spec:
    raw: dict
    version: str
    title: str
    operations: list[Operation]
    servers: list[str]
    warnings: list[str]

    def find(self, operation_id: str) -> Operation | None:
        for op in self.operations:
            if op.operation_id == operation_id:
                return op
        return None


def is_json_media(media_type: str) -> bool:
    return bool(_JSON_MEDIA.match(media_type.split(";")[0].strip()))


def parse_spec_text(text: str, source: str = "<text>") -> dict:
    """Parse JSON or YAML text into a dict, with a plain error on failure."""
    stripped = text.lstrip("﻿ \t\r\n")
    if not stripped:
        raise SpecError(f"{source} is empty")
    try:
        if stripped[0] in "{[":
            try:
                doc = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise SpecError(
                    f"{source} is not valid JSON (line {exc.lineno}: {exc.msg})"
                ) from None
        else:
            doc = yaml_loads(text)
    except YamlError as exc:
        raise SpecError(f"{source} could not be read as YAML: {exc}") from None
    except RecursionError:
        raise SpecError(f"{source} is nested too deeply to read") from None
    if not isinstance(doc, dict):
        raise SpecError(f"{source} is not an OpenAPI description (top level must be an object)")
    return doc


def load_spec_file(path: str | os.PathLike) -> Spec:
    """Read and parse a description from a local file."""
    path = os.fspath(path)
    if os.path.isdir(path):
        raise SpecError(f"{path} is a folder, not an OpenAPI file")
    try:
        size = os.path.getsize(path)
        if size > MAX_SPEC_BYTES:
            raise SpecError(f"{path} is larger than {MAX_SPEC_BYTES // (1024 * 1024)} MB")
        with open(path, "rb") as handle:
            data = handle.read(MAX_SPEC_BYTES + 1)
    except FileNotFoundError:
        raise SpecError(f"{path} does not exist") from None
    except PermissionError:
        raise SpecError(f"{path} cannot be read (permission denied)") from None
    except OSError as exc:
        raise SpecError(f"{path} cannot be read ({exc.strerror or exc})") from None
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise SpecError(f"{path} is not UTF-8 text") from None
    return load_spec(parse_spec_text(text, path))


def _deref(root: dict, node: Any, what: str) -> Any:
    """Follow ``$ref`` on a parameter / response / request body object."""
    seen: set[str] = set()
    while isinstance(node, dict) and "$ref" in node:
        ref = node["$ref"]
        if not isinstance(ref, str) or not ref.startswith("#"):
            raise SpecError(
                f"{what} uses $ref {ref!r}; only references inside the same document ('#/...') "
                "are followed (bundle the description into one file first)"
            )
        if ref in seen:
            raise SpecError(f"{what}: $ref {ref!r} refers to itself")
        seen.add(ref)
        try:
            node = resolve_pointer(root, ref)
        except SchemaError as exc:
            raise SpecError(f"{what}: {exc}") from None
    return node


_DATA_KEYS = ("example", "examples", "default", "enum", "const")
_NAME_MAPS = frozenset(
    {
        "properties", "patternProperties", "$defs", "definitions", "schemas", "responses",
        "paths", "content", "headers", "links", "callbacks", "requestBodies", "parameters",
        "securitySchemes", "variables", "mapping", "encoding", "dependentRequired",
    }
)  # fmt: skip


def _scan_schemas(
    node: Any, warnings: set[str], problems: list[str], root: dict, depth: int = 0, names=False
) -> None:
    """Walk the whole document once: refuse remote refs, note ignored keywords.

    ``names`` is true when the keys of ``node`` are user-chosen names (for
    example property names), which must not be mistaken for keywords.
    """
    if depth > 200:
        raise SpecError("the description is nested deeper than 200 levels")
    if isinstance(node, dict):
        for key, value in node.items():
            if names:
                _scan_schemas(value, warnings, problems, root, depth + 1)
                continue
            if key in _DATA_KEYS:
                continue  # sample data, not schema
            if key == "$ref" and isinstance(value, str):
                if not value.startswith("#"):
                    raise SpecError(
                        f"$ref {value!r} points outside the document; remote and file references "
                        "are not followed (bundle the description into one file first)"
                    )
                try:
                    resolve_pointer(root, value)
                except SchemaError as exc:
                    problems.append(str(exc))
            elif key in UNSUPPORTED_KEYWORDS and key != "$id":
                warnings.add(key)
            _scan_schemas(value, warnings, problems, root, depth + 1, key in _NAME_MAPS)
    elif isinstance(node, list):
        for value in node:
            _scan_schemas(value, warnings, problems, root, depth + 1)


def _parameters(root: dict, raw: Any, where: str) -> list[Parameter]:
    out: list[Parameter] = []
    if raw is None:
        return out
    if not isinstance(raw, list):
        raise SpecError(f"{where}: 'parameters' must be a list")
    for item in raw:
        item = _deref(root, item, f"{where} parameter")
        if not isinstance(item, dict):
            raise SpecError(f"{where}: a parameter must be an object")
        name, location = item.get("name"), item.get("in")
        if not isinstance(name, str) or location not in ("path", "query", "header", "cookie"):
            raise SpecError(f"{where}: a parameter needs a 'name' and a valid 'in'")
        schema = item.get("schema")
        if schema is None and isinstance(item.get("content"), dict):
            schema = "content"  # marker: parameter serialised as a document
        out.append(
            Parameter(
                name=name,
                location=location,
                required=bool(item.get("required")) or location == "path",
                schema=schema if schema is not None else {},
            )
        )
    return out


def _responses(root: dict, raw: Any, where: str) -> dict[str, ResponseDef]:
    out: dict[str, ResponseDef] = {}
    if raw is None:
        return out
    if not isinstance(raw, dict):
        raise SpecError(f"{where}: 'responses' must be an object")
    for status, item in raw.items():
        item = _deref(root, item, f"{where} response {status}")
        if not isinstance(item, dict):
            raise SpecError(f"{where}: response {status} must be an object")
        content: dict[str, Any] = {}
        raw_content = item.get("content")
        if isinstance(raw_content, dict):
            for media, body in raw_content.items():
                content[str(media).lower()] = body.get("schema") if isinstance(body, dict) else None
        links = item.get("links") if isinstance(item.get("links"), dict) else {}
        links = {name: _deref(root, link, f"{where} link {name}") for name, link in links.items()}
        out[str(status)] = ResponseDef(str(status), content, links)
    return out


def _operation(root: dict, method: str, path: str, raw: dict, shared: list[Parameter]) -> Operation:
    where = f"{method.upper()} {path}"
    own = _parameters(root, raw.get("parameters"), where)
    merged = {(p.name, p.location): p for p in shared}
    merged.update({(p.name, p.location): p for p in own})
    params = []
    skip: str | None = None
    for param in merged.values():
        if param.location == "cookie":
            continue  # cookies are never sent
        if param.location == "header" and param.name.lower() in _IGNORED_HEADERS:
            continue
        if param.schema == "content":
            if param.required:
                skip = f"required parameter {param.name!r} uses 'content', which is not supported"
            continue
        params.append(param)
    declared = set(re.findall(r"\{([^{}/]+)\}", path))
    have = {p.name for p in params if p.location == "path"}
    if declared - have:
        missing = ", ".join(sorted(declared - have))
        skip = skip or f"path parameter(s) {missing} are not described"
    params = [p for p in params if p.location != "path" or p.name in declared]

    op = Operation(
        method=method.upper(),
        path=path,
        operation_id=raw.get("operationId") if isinstance(raw.get("operationId"), str) else None,
        parameters=params,
        responses=_responses(root, raw.get("responses"), where),
    )
    body = _deref(root, raw.get("requestBody"), f"{where} requestBody")
    if isinstance(body, dict) and isinstance(body.get("content"), dict) and body["content"]:
        op.body_required = bool(body.get("required"))
        for media, item in body["content"].items():
            if is_json_media(str(media)):
                op.body_media_type = str(media)
                op.body_schema = item.get("schema", {}) if isinstance(item, dict) else {}
                if op.body_schema is None:
                    op.body_schema = {}
                break
        else:
            kinds = ", ".join(str(m) for m in body["content"])
            if op.body_required:
                skip = skip or f"request body is only described as {kinds} (JSON bodies only)"
    op.skip_reason = skip
    security = raw.get("security", root.get("security"))
    op.secured = bool(security) and any(bool(item) for item in security if isinstance(item, dict))
    return op


def load_spec(doc: dict) -> Spec:
    """Check a parsed description and list its operations."""
    if not isinstance(doc, dict):
        raise SpecError("the description must be an object")
    version = doc.get("openapi")
    if not isinstance(version, str):
        if "swagger" in doc:
            raise SpecError(
                "this is a Swagger 2.0 description; only OpenAPI 3.0 and 3.1 are supported"
            )
        raise SpecError("not an OpenAPI description (no 'openapi' version field)")
    if not re.match(r"^3\.[01](\.|$)", version):
        raise SpecError(f"OpenAPI version {version!r} is not supported (3.0 and 3.1 are)")
    paths = doc.get("paths")
    if paths is None:
        paths = {}
    if not isinstance(paths, dict):
        raise SpecError("'paths' must be an object")

    ignored: set[str] = set()
    problems: list[str] = []
    try:
        _scan_schemas(doc, ignored, problems, doc)
    except RecursionError:
        raise SpecError("the description is nested too deeply to read") from None
    if problems:
        more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise SpecError(f"broken reference: {problems[0]}{more}")
    warnings = [
        f"schema keyword '{name}' is not supported and is ignored" for name in sorted(ignored)
    ]

    operations: list[Operation] = []
    for path, item in paths.items():
        if not isinstance(path, str) or not path.startswith("/"):
            raise SpecError(f"path {path!r} must start with '/'")
        item = _deref(doc, item, f"path {path}")
        if not isinstance(item, dict):
            raise SpecError(f"path {path} must be an object")
        shared = _parameters(doc, item.get("parameters"), path)
        for method in METHODS:
            raw = item.get(method)
            if raw is None:
                continue
            if not isinstance(raw, dict):
                raise SpecError(f"{method.upper()} {path} must be an object")
            operations.append(_operation(doc, method, path, raw, shared))
    for op in operations:
        if op.skip_reason:
            warnings.append(f"{op.label} is skipped: {op.skip_reason}")
        if not op.responses:
            warnings.append(f"{op.label} documents no responses")

    info = doc.get("info") if isinstance(doc.get("info"), dict) else {}
    servers = []
    for server in doc.get("servers") or []:
        if isinstance(server, dict) and isinstance(server.get("url"), str):
            servers.append(server["url"])
    return Spec(
        raw=doc,
        version=version,
        title=str(info.get("title", "")),
        operations=operations,
        servers=servers,
        warnings=warnings,
    )
