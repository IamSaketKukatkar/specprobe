"""A small demo API with switchable, deliberately planted bugs.

It exists to answer one question honestly: *does specprobe find real kinds of
bugs, and how quickly?* The server is written with ``http.server`` only, binds
to loopback, keeps everything in memory, and checks its input by hand (it does
not reuse specprobe's own validator, so the test is not circular).

With no bugs switched on, the server follows its OpenAPI description exactly.
Each name in :data:`BUGS` switches on one realistic mistake.
"""

from __future__ import annotations

import json
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

__all__ = ["BUGS", "demo_spec", "DemoServer", "make_server"]

# name -> (what is wrong, operation it shows up on, check that should catch it)
BUGS: dict[str, tuple[str, str, str]] = {
    "limit-off-by-one": (
        "GET /items accepts limit=51 although the maximum is 50 (wrote > 51 instead of > 50)",
        "GET /items",
        "invalid-accepted",
    ),
    "unicode-500": (
        "POST /items crashes when the name has a non-ASCII character",
        "POST /items",
        "server-error",
    ),
    "missing-field": (
        "the item serializer drops fields whose value is 0, so price or quantity can vanish",
        "POST /items",
        "response-schema",
    ),
    "wrong-status": (
        "DELETE /items/{itemId} answers 200 with a body instead of the documented 204",
        "DELETE /items/{itemId}",
        "undocumented-status",
    ),
    "negative-quantity": (
        "POST /orders forgets the lower bound and accepts quantity 0 or below",
        "POST /orders",
        "invalid-accepted",
    ),
    "leak-field": (
        "item responses include an undocumented internal_cost field",
        "GET /items",
        "response-schema",
    ),
    "empty-array-crash": (
        "POST /stats divides by zero when values is an empty array",
        "POST /stats",
        "server-error",
    ),
    "html-404": (
        "an unknown item id answers 404 as text/html instead of the documented JSON error",
        "GET /items/{itemId}",
        "content-type",
    ),
    "null-crash": (
        "POST /items crashes when the optional description is null (allowed by the schema)",
        "POST /items",
        "server-error",
    ),
    "use-after-delete": (
        "DELETE answers 204 but the item can still be fetched afterwards",
        "GET /items/{itemId}",
        "use-after-delete",
    ),
    "ignores-enum": (
        "GET /search silently accepts a sort value that is not in the enum",
        "GET /search",
        "invalid-accepted",
    ),
    "rejects-max-length": (
        "POST /items refuses a name of exactly 40 characters (the documented maximum)",
        "POST /items",
        "valid-rejected",
    ),
}

CATEGORIES = ("tool", "part", "misc")
_INT_TEXT = re.compile(r"^-?(0|[1-9][0-9]*)\Z")
_SKU = re.compile(r"^[A-Z]{3}-[0-9]{4}\Z")
_COUPON = re.compile(r"^[A-Z]{4}-[0-9]{2}\Z")
MAX_REQUEST_BODY = 5 * 1024 * 1024


def demo_spec() -> dict:
    """The OpenAPI 3.0 description the demo server promises to follow."""
    error = {"$ref": "#/components/responses/Error"}
    item_id = {"$ref": "#/components/parameters/itemId"}
    item_body = {
        "required": True,
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/NewItem"}}},
    }
    item_ok = {
        "description": "The item",
        "content": {"application/json": {"schema": {"$ref": "#/components/schemas/Item"}}},
    }
    new_item_props = {
        "name": {"type": "string", "minLength": 1, "maxLength": 40},
        "price": {"type": "number", "minimum": 0, "maximum": 100000},
        "quantity": {"type": "integer", "minimum": 0, "maximum": 10000},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "tags": {
            "type": "array",
            "maxItems": 5,
            "uniqueItems": True,
            "items": {"type": "string", "minLength": 1, "maxLength": 20},
        },
        "description": {"type": "string", "maxLength": 200, "nullable": True},
    }
    return {
        "openapi": "3.0.3",
        "info": {"title": "specprobe demo shop", "version": "1.0.0"},
        "paths": {
            "/health": {
                "get": {
                    "operationId": "health",
                    "responses": {
                        "200": {
                            "description": "Alive",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["status"],
                                        "properties": {
                                            "status": {"type": "string", "enum": ["ok"]}
                                        },
                                        "additionalProperties": False,
                                    }
                                }
                            },
                        }
                    },
                }
            },
            "/items": {
                "get": {
                    "operationId": "listItems",
                    "parameters": [
                        {
                            "name": "limit",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 1, "maximum": 50},
                        },
                        {
                            "name": "offset",
                            "in": "query",
                            "schema": {"type": "integer", "minimum": 0, "maximum": 100000},
                        },
                        {
                            "name": "category",
                            "in": "query",
                            "schema": {"type": "string", "enum": list(CATEGORIES)},
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "A page of items",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/ItemList"}
                                }
                            },
                        },
                        "400": error,
                    },
                },
                "post": {
                    "operationId": "createItem",
                    "requestBody": item_body,
                    "responses": {
                        "201": {
                            **item_ok,
                            "links": {
                                "GetItem": {
                                    "operationId": "getItem",
                                    "parameters": {"itemId": "$response.body#/id"},
                                }
                            },
                        },
                        "400": error,
                    },
                },
            },
            "/items/{itemId}": {
                "parameters": [item_id],
                "get": {
                    "operationId": "getItem",
                    "responses": {"200": item_ok, "400": error, "404": error},
                },
                "put": {
                    "operationId": "replaceItem",
                    "requestBody": item_body,
                    "responses": {"200": item_ok, "400": error, "404": error},
                },
                "delete": {
                    "operationId": "deleteItem",
                    "responses": {
                        "204": {"description": "Deleted"},
                        "400": error,
                        "404": error,
                    },
                },
            },
            "/orders": {
                "post": {
                    "operationId": "createOrder",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {"$ref": "#/components/schemas/NewOrder"}
                            }
                        },
                    },
                    "responses": {
                        "201": {
                            "description": "The order",
                            "content": {
                                "application/json": {
                                    "schema": {"$ref": "#/components/schemas/Order"}
                                }
                            },
                        },
                        "400": error,
                    },
                }
            },
            "/search": {
                "get": {
                    "operationId": "search",
                    "parameters": [
                        {
                            "name": "q",
                            "in": "query",
                            "required": True,
                            "schema": {"type": "string", "minLength": 1, "maxLength": 50},
                        },
                        {
                            "name": "sort",
                            "in": "query",
                            "schema": {"type": "string", "enum": ["name", "price"]},
                        },
                    ],
                    "responses": {
                        "200": {
                            "description": "Matching items",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["query", "results"],
                                        "properties": {
                                            "query": {"type": "string"},
                                            "results": {
                                                "type": "array",
                                                "items": {"$ref": "#/components/schemas/Item"},
                                            },
                                        },
                                        "additionalProperties": False,
                                    }
                                }
                            },
                        },
                        "400": error,
                    },
                }
            },
            "/stats": {
                "post": {
                    "operationId": "stats",
                    "requestBody": {
                        "required": True,
                        "content": {
                            "application/json": {
                                "schema": {
                                    "type": "object",
                                    "required": ["values"],
                                    "properties": {
                                        "values": {
                                            "type": "array",
                                            "maxItems": 100,
                                            "items": {
                                                "type": "number",
                                                "minimum": -1000000,
                                                "maximum": 1000000,
                                            },
                                        }
                                    },
                                    "additionalProperties": False,
                                }
                            }
                        },
                    },
                    "responses": {
                        "200": {
                            "description": "Summary numbers",
                            "content": {
                                "application/json": {
                                    "schema": {
                                        "type": "object",
                                        "required": ["count", "sum", "mean"],
                                        "properties": {
                                            "count": {"type": "integer", "minimum": 0},
                                            "sum": {"type": "number"},
                                            "mean": {"type": "number", "nullable": True},
                                        },
                                        "additionalProperties": False,
                                    }
                                }
                            },
                        },
                        "400": error,
                    },
                }
            },
        },
        "components": {
            "parameters": {
                "itemId": {
                    "name": "itemId",
                    "in": "path",
                    "required": True,
                    "schema": {"type": "integer", "minimum": 1},
                }
            },
            "responses": {
                "Error": {
                    "description": "What went wrong",
                    "content": {
                        "application/json": {"schema": {"$ref": "#/components/schemas/Error"}}
                    },
                }
            },
            "schemas": {
                "NewItem": {
                    "type": "object",
                    "required": ["name", "price", "quantity", "category"],
                    "properties": new_item_props,
                    "additionalProperties": False,
                },
                "Item": {
                    "type": "object",
                    "required": ["id", "name", "price", "quantity", "category", "tags"],
                    "properties": {"id": {"type": "integer", "minimum": 1}, **new_item_props},
                    "additionalProperties": False,
                },
                "ItemList": {
                    "type": "object",
                    "required": ["items", "total"],
                    "properties": {
                        "items": {
                            "type": "array",
                            "maxItems": 50,
                            "items": {"$ref": "#/components/schemas/Item"},
                        },
                        "total": {"type": "integer", "minimum": 0},
                    },
                    "additionalProperties": False,
                },
                "NewOrder": {
                    "type": "object",
                    "required": ["lines"],
                    "properties": {
                        "lines": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 10,
                            "items": {
                                "type": "object",
                                "required": ["sku", "quantity", "unitPrice"],
                                "properties": {
                                    "sku": {"type": "string", "pattern": "^[A-Z]{3}-[0-9]{4}$"},
                                    "quantity": {"type": "integer", "minimum": 1, "maximum": 100},
                                    "unitPrice": {"type": "number", "minimum": 0, "maximum": 10000},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "coupon": {"type": "string", "pattern": "^[A-Z]{4}-[0-9]{2}$"},
                        "note": {"type": "string", "maxLength": 100},
                    },
                    "additionalProperties": False,
                },
                "Order": {
                    "type": "object",
                    "required": ["id", "total", "status"],
                    "properties": {
                        "id": {"type": "integer", "minimum": 1},
                        "total": {"type": "number"},
                        "status": {"type": "string", "enum": ["placed"]},
                        "coupon": {"type": "string"},
                    },
                    "additionalProperties": False,
                },
                "Error": {
                    "type": "object",
                    "required": ["error"],
                    "properties": {"error": {"type": "string"}},
                    "additionalProperties": False,
                },
            },
        },
    }


class _BadRequest(Exception):
    pass


def _is_int(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def _is_num(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise _BadRequest(message)


def _only_keys(data: dict, allowed: tuple[str, ...]) -> None:
    extra = [k for k in data if k not in allowed]
    _need(not extra, f"unknown field {extra[0]!r}" if extra else "")


class Shop:
    """The in-memory state and business rules of the demo API."""

    def __init__(self, bugs: frozenset[str] = frozenset()) -> None:
        unknown = sorted(set(bugs) - set(BUGS))
        if unknown:
            raise ValueError(f"unknown bug name: {unknown[0]}")
        self.bugs = frozenset(bugs)
        self.lock = threading.Lock()
        self.items: dict[int, dict] = {}
        self.deleted: dict[int, dict] = {}
        self.next_item = 1
        self.next_order = 1
        for name, price, quantity, category in (
            ("hammer", 12.5, 30, "tool"),
            ("M4 bolt", 0.2, 5000, "part"),
            ("gift card", 25, 1, "misc"),
        ):
            self._store({"name": name, "price": price, "quantity": quantity, "category": category})

    def _store(self, clean: dict, item_id: int | None = None) -> dict:
        if item_id is None:
            item_id = self.next_item
            self.next_item += 1
        item = {"id": item_id, "tags": [], **clean}
        self.items[item_id] = item
        return item

    def show(self, item: dict) -> dict:
        out = dict(item)
        if "leak-field" in self.bugs:
            out["internal_cost"] = round(float(out["price"]) * 0.6, 2)
        if "missing-field" in self.bugs:
            out = {k: v for k, v in out.items() if not (_is_num(v) and v == 0)}
        return out

    # validation --------------------------------------------------------
    def clean_item(self, data: Any) -> dict:
        _need(isinstance(data, dict), "body must be a JSON object")
        _only_keys(data, ("name", "price", "quantity", "category", "tags", "description"))
        for key in ("name", "price", "quantity", "category"):
            _need(key in data, f"{key} is required")
        name = data["name"]
        _need(isinstance(name, str), "name must be a string")
        longest = 39 if "rejects-max-length" in self.bugs else 40
        _need(1 <= len(name) <= longest, "name must be 1 to 40 characters")
        if "unicode-500" in self.bugs:
            name.encode("ascii")  # planted bug: raises on any non-ASCII character
        price = data["price"]
        _need(_is_num(price) and 0 <= price <= 100000, "price must be a number from 0 to 100000")
        quantity = data["quantity"]
        _need(_is_int(quantity) and 0 <= quantity <= 10000, "quantity must be a whole number")
        _need(data["category"] in CATEGORIES and isinstance(data["category"], str), "bad category")
        clean = {
            "name": name,
            "price": price,
            "quantity": int(quantity),
            "category": data["category"],
            "tags": [],
        }
        if "tags" in data:
            tags = data["tags"]
            _need(isinstance(tags, list) and len(tags) <= 5, "tags must be a list of at most 5")
            for tag in tags:
                _need(
                    isinstance(tag, str) and 1 <= len(tag) <= 20, "each tag is 1 to 20 characters"
                )
            _need(len(set(tags)) == len(tags), "tags must be unique")
            clean["tags"] = list(tags)
        if "description" in data:
            description = data["description"]
            if "null-crash" in self.bugs:
                description = description.strip()  # planted bug: None has no strip()
            _need(description is None or isinstance(description, str), "bad description")
            _need(description is None or len(description) <= 200, "description is too long")
            clean["description"] = description
        return clean

    def clean_order(self, data: Any) -> dict:
        _need(isinstance(data, dict), "body must be a JSON object")
        _only_keys(data, ("lines", "coupon", "note"))
        lines = data.get("lines")
        _need(isinstance(lines, list) and 1 <= len(lines) <= 10, "lines must hold 1 to 10 entries")
        total = 0.0
        lowest = -(10**9) if "negative-quantity" in self.bugs else 1
        for line in lines:
            _need(isinstance(line, dict), "each line must be an object")
            _only_keys(line, ("sku", "quantity", "unitPrice"))
            for key in ("sku", "quantity", "unitPrice"):
                _need(key in line, f"{key} is required")
            _need(isinstance(line["sku"], str) and bool(_SKU.match(line["sku"])), "bad sku")
            quantity = line["quantity"]
            _need(_is_int(quantity) and lowest <= quantity <= 100, "quantity must be 1 to 100")
            price = line["unitPrice"]
            _need(_is_num(price) and 0 <= price <= 10000, "unitPrice must be 0 to 10000")
            total += quantity * price
        out: dict[str, Any] = {"total": round(total, 2), "status": "placed"}
        if "coupon" in data:
            coupon = data["coupon"]
            _need(isinstance(coupon, str) and bool(_COUPON.match(coupon)), "bad coupon")
            out["coupon"] = coupon
        if "note" in data:
            _need(isinstance(data["note"], str) and len(data["note"]) <= 100, "bad note")
        return out

    # operations ----------------------------------------------------------
    def list_items(self, query: dict[str, list[str]]) -> tuple[int, Any]:
        limit = _int_param(query, "limit", 20)
        offset = _int_param(query, "offset", 0)
        top = 51 if "limit-off-by-one" in self.bugs else 50
        _need(1 <= limit <= top, "limit must be 1 to 50")
        _need(0 <= offset <= 100000, "offset must be 0 to 100000")
        category = _text_param(query, "category")
        _need(category is None or category in CATEGORIES, "bad category")
        with self.lock:
            rows = [i for i in self.items.values() if category in (None, i["category"])]
        page = rows[offset : offset + limit]
        return 200, {"items": [self.show(i) for i in page], "total": len(rows)}

    def create_item(self, body: Any) -> tuple[int, Any]:
        clean = self.clean_item(body)
        with self.lock:
            item = self._store(clean)
        return 201, self.show(item)

    def get_item(self, item_id: int) -> tuple[int, Any]:
        with self.lock:
            item = self.items.get(item_id)
            if item is None and "use-after-delete" in self.bugs:
                item = self.deleted.get(item_id)
        if item is None:
            return 404, None
        return 200, self.show(item)

    def replace_item(self, item_id: int, body: Any) -> tuple[int, Any]:
        clean = self.clean_item(body)
        with self.lock:
            if item_id not in self.items:
                return 404, None
            item = self._store(clean, item_id)
        return 200, self.show(item)

    def delete_item(self, item_id: int) -> tuple[int, Any]:
        with self.lock:
            item = self.items.pop(item_id, None)
            if item is not None:
                self.deleted[item_id] = item
        if item is None:
            return 404, None
        if "wrong-status" in self.bugs:
            return 200, {"deleted": True}
        return 204, None

    def create_order(self, body: Any) -> tuple[int, Any]:
        order = self.clean_order(body)
        with self.lock:
            order["id"] = self.next_order
            self.next_order += 1
        return 201, order

    def search(self, query: dict[str, list[str]]) -> tuple[int, Any]:
        text = _text_param(query, "q")
        _need(text is not None and 1 <= len(text) <= 50, "q must be 1 to 50 characters")
        sort = _text_param(query, "sort")
        if "ignores-enum" not in self.bugs:
            _need(sort in (None, "name", "price"), "sort must be name or price")
        needle = text.lower()
        with self.lock:
            rows = [i for i in self.items.values() if needle in i["name"].lower()]
        if sort in ("name", "price"):
            rows.sort(key=lambda i: i[sort])
        return 200, {"query": text, "results": [self.show(i) for i in rows[:50]]}

    def stats(self, body: Any) -> tuple[int, Any]:
        _need(isinstance(body, dict), "body must be a JSON object")
        _only_keys(body, ("values",))
        values = body.get("values")
        _need(isinstance(values, list) and len(values) <= 100, "values must be a list (max 100)")
        for value in values:
            _need(_is_num(value) and -1000000 <= value <= 1000000, "values must be numbers")
        total = sum(values)
        if "empty-array-crash" in self.bugs:
            mean = total / len(values)  # planted bug: ZeroDivisionError on []
        else:
            mean = total / len(values) if values else None
        return 200, {"count": len(values), "sum": total, "mean": mean}


def _text_param(query: dict[str, list[str]], name: str) -> str | None:
    values = query.get(name)
    return values[-1] if values else None


def _int_param(query: dict[str, list[str]], name: str, default: int) -> int:
    text = _text_param(query, name)
    if text is None:
        return default
    _need(bool(_INT_TEXT.match(text)) and len(text) <= 20, f"{name} must be a whole number")
    return int(text)


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "specprobe-demo"
    sys_version = ""
    shop: Shop

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        return  # stay quiet; the tester prints what matters

    def _send(self, status: int, payload: Any, content_type: str = "application/json") -> None:
        if payload is None:
            body = b""
        elif isinstance(payload, bytes):
            body = payload
        else:
            body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        if body:
            self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _error(self, status: int, message: str) -> None:
        self._send(status, {"error": message})

    def _body(self) -> Any:
        _need(bool(self._raw), "a JSON body is required")
        try:
            return json.loads(self._raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError, RecursionError):
            raise _BadRequest("body is not valid JSON") from None

    def _route(self) -> tuple[int, Any]:
        shop = self.shop
        parts = urlsplit(self.path)
        path = parts.path.rstrip("/") or "/"
        method = self.command
        query = parse_qs(parts.query, keep_blank_values=True)
        if path == "/health" and method == "GET":
            return 200, {"status": "ok"}
        if path == "/openapi.json" and method == "GET":
            return 200, demo_spec()
        if path == "/items":
            if method == "GET":
                return shop.list_items(query)
            if method == "POST":
                return shop.create_item(self._body())
        if path.startswith("/items/") and path.count("/") == 2:
            text = unquote(path[len("/items/") :])
            if method in ("GET", "PUT", "DELETE"):
                ok = bool(_INT_TEXT.match(text)) and int(text) >= 1
                _need(ok, "itemId must be a whole number, 1 or more")
                item_id = int(text)
                if method == "GET":
                    return shop.get_item(item_id)
                if method == "PUT":
                    return shop.replace_item(item_id, self._body())
                return shop.delete_item(item_id)
        if path == "/orders" and method == "POST":
            return shop.create_order(self._body())
        if path == "/search" and method == "GET":
            return shop.search(query)
        if path == "/stats" and method == "POST":
            return shop.stats(self._body())
        return 404, None

    def _handle(self) -> None:
        # Read the whole request body first, so the kept-alive connection stays
        # in sync even when the request is refused before the body is needed.
        self._raw = b""
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = -1
        if not 0 <= length <= MAX_REQUEST_BODY:
            self.close_connection = True
            self._error(400, "missing, bad or too large Content-Length")
            return
        if length:
            self._raw = self.rfile.read(length)
        try:
            status, payload = self._route()
        except _BadRequest as exc:
            self._error(400, str(exc))
            return
        except Exception as exc:  # noqa: BLE001 - a planted bug surfaces as a 500, like a real app
            self._error(500, f"internal error: {type(exc).__name__}")
            return
        if status == 404:
            if "html-404" in self.shop.bugs and self.path.startswith("/items/"):
                self._send(404, b"<html><body><h1>Not Found</h1></body></html>", "text/html")
            else:
                self._error(404, "not found")
            return
        self._send(status, payload)

    def do_GET(self) -> None:  # noqa: N802
        self._handle()

    do_POST = do_PUT = do_DELETE = do_PATCH = do_GET  # noqa: N815


class _QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request: Any, client_address: Any) -> None:
        return  # a client that hangs up mid-request is normal for a fuzz target


class DemoServer:
    """The demo API running on a background thread. Use as a context manager."""

    def __init__(self, bugs: frozenset[str] | set[str] = frozenset(), port: int = 0) -> None:
        self.shop = Shop(frozenset(bugs))
        handler = type("Handler", (_Handler,), {"shop": self.shop})
        self.httpd = _QuietServer(("127.0.0.1", port), handler)
        self.port = self.httpd.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread: threading.Thread | None = None

    def start(self) -> DemoServer:
        self._thread = threading.Thread(
            target=self.httpd.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
        )
        self._thread.start()
        return self

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    def __enter__(self) -> DemoServer:
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()


def make_server(bugs: frozenset[str] | set[str] = frozenset(), port: int = 0) -> DemoServer:
    return DemoServer(bugs, port)
