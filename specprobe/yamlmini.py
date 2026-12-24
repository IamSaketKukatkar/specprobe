"""A small, safe reader for the YAML subset that OpenAPI files actually use.

Why not PyYAML? The project has no runtime dependencies, and a hand-written
reader for a subset cannot do the dangerous things full YAML can: there are no
tags (so nothing can construct Python objects) and no anchors or aliases (so
the "billion laughs" memory bomb is impossible). Those features raise a clear
error instead.

Supported: block mappings and sequences, flow ``[a, b]`` and ``{a: b}``,
plain / single-quoted / double-quoted scalars, ``|`` and ``>`` block scalars
(with ``-`` and ``+`` chomping), multi-line plain scalars, comments, and one
document per file. Numbers, ``true``/``false`` and ``null``/``~`` follow the
YAML 1.2 core schema (so ``yes``/``no``/``on``/``off`` stay strings).
"""

from __future__ import annotations

import json
import re
from typing import Any

__all__ = ["YamlError", "loads"]

MAX_DEPTH = 100
_INT = re.compile(r"^[-+]?[0-9]+\Z")
_FLOAT = re.compile(r"^[-+]?(\.[0-9]+|[0-9]+(\.[0-9]*)?)([eE][-+]?[0-9]+)?\Z")
_KEY = re.compile(
    r"""^(?P<key>"(?:[^"\\]|\\.)*"|'(?:[^']|'')*'|[^\s#'"\[\]{},&*!|>%@`-].*?|-\S.*?)"""
    r"""\s*:(?:\s+(?P<rest>.*))?$"""
)


class YamlError(ValueError):
    """The text is not in the supported YAML subset."""


class _Line:
    __slots__ = ("indent", "text", "number")

    def __init__(self, indent: int, text: str, number: int) -> None:
        self.indent = indent
        self.text = text
        self.number = number


def _strip_comment(text: str) -> str:
    """Remove a trailing ``# comment`` that is outside quotes."""
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'" and (i == 0 or text[i - 1] in " \t:[{,"):
            quote = ch
        elif ch == "#" and (i == 0 or text[i - 1] in " \t"):
            return text[:i].rstrip()
        i += 1
    return text.rstrip()


class _Reader:
    def __init__(self, text: str) -> None:
        self.raw = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
        if self.raw and self.raw[0].startswith("\ufeff"):
            self.raw[0] = self.raw[0][1:]
        self.pos = 0  # index into self.raw
        self.started = False  # has any content line been seen yet?

    def error(self, message: str, number: int | None = None) -> YamlError:
        line = (number if number is not None else self.pos) + 1
        return YamlError(f"YAML line {line}: {message}")

    def next_line(self) -> _Line | None:
        """Peek at the next line that has content (skipping blanks and comments)."""
        while self.pos < len(self.raw):
            raw = self.raw[self.pos]
            body = raw.lstrip(" ")
            if body.startswith("\t"):
                raise self.error("tabs cannot be used for indentation")
            if body.strip() == "" or body.startswith("#"):
                self.pos += 1
                continue
            if body.startswith("---") and raw == body and body[3:4] in ("", " "):
                if self.started:
                    raise self.error("a second YAML document is not supported")
                if body[3:].strip():
                    self.raw[self.pos] = body[4:]
                    continue
                self.pos += 1
                continue
            if raw == body and body.startswith("...") and body.strip() == "...":
                self.pos = len(self.raw)
                return None
            if body.startswith("%") and raw == body:
                raise self.error("YAML directives are not supported")
            if body.startswith("? ") or body == "?":
                raise self.error("complex mapping keys ('? key') are not supported")
            self.started = True
            return _Line(len(raw) - len(body), body, self.pos)
        return None

    # ------------------------------------------------------------ blocks
    def block(self, indent: int, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise self.error("nesting is deeper than 100 levels")
        line = self.next_line()
        if line is None or line.indent < indent:
            return None
        if line.text.startswith("- ") or line.text == "-":
            return self.sequence(line.indent, depth)
        if line.text[0] in "[{":  # a flow collection that starts on its own line
            self.pos += 1
            return self.value(_strip_comment(line.text), line.indent - 1, line.number, depth)
        if _KEY.match(_strip_comment(line.text)):
            return self.mapping(line.indent, depth)
        return self.plain_multiline(line.indent)

    def sequence(self, indent: int, depth: int) -> list:
        out: list = []
        while True:
            line = self.next_line()
            if line is None or line.indent != indent:
                if line is not None and line.indent > indent:
                    raise self.error("unexpected indentation", line.number)
                return out
            if not (line.text.startswith("- ") or line.text == "-"):
                return out
            rest = line.text[1:]
            stripped = rest.lstrip(" ")
            if _strip_comment(stripped) == "":
                self.pos += 1
                nxt = self.next_line()
                if nxt is not None and nxt.indent > indent:
                    out.append(self.block(nxt.indent, depth + 1))
                else:
                    out.append(None)
                continue
            # Re-read "- key: value" as a line indented to where the key starts.
            inner = indent + 1 + (len(rest) - len(stripped))
            self.raw[self.pos] = " " * inner + stripped
            content = _strip_comment(stripped)
            if content.startswith("- ") or content == "-":
                out.append(self.sequence(inner, depth + 1))
            elif _KEY.match(content) and content[0] not in "[{":
                out.append(self.mapping(inner, depth + 1))
            else:
                self.pos += 1
                out.append(self.value(content, inner, line.number, depth, in_seq=True))

    def mapping(self, indent: int, depth: int) -> dict:
        out: dict = {}
        while True:
            line = self.next_line()
            if line is None or line.indent != indent:
                if line is not None and line.indent > indent:
                    raise self.error("unexpected indentation", line.number)
                return out
            match = _KEY.match(_strip_comment(line.text))
            if not match:
                if line.text.startswith("- ") or line.text == "-":
                    return out
                raise self.error("expected 'key: value'", line.number)
            key = self.scalar(match["key"].strip(), line.number)
            if isinstance(key, (dict, list)):
                raise self.error("complex mapping keys are not supported", line.number)
            key = _key_text(key)
            if key in out:
                raise self.error(f"duplicate key {key!r}", line.number)
            if key == "<<":
                raise self.error("merge keys (<<) are not supported", line.number)
            rest = (match["rest"] or "").strip()
            self.pos += 1
            if rest == "":
                nxt = self.next_line()
                if nxt is not None and nxt.indent > indent:
                    out[key] = self.block(nxt.indent, depth + 1)
                elif (
                    nxt is not None
                    and nxt.indent == indent
                    and (nxt.text.startswith("- ") or nxt.text == "-")
                ):
                    out[key] = self.sequence(indent, depth + 1)
                else:
                    out[key] = None
            else:
                out[key] = self.value(rest, indent, line.number, depth)

    def plain_multiline(self, indent: int) -> Any:
        parts: list[str] = []
        first = self.pos
        while True:
            line = self.next_line()
            if line is None or line.indent < indent:
                break
            parts.append(_strip_comment(line.text))
            self.pos += 1
        text = " ".join(parts)
        return self.scalar(text, first) if len(parts) == 1 else text

    # ------------------------------------------------------------ values
    def value(self, text: str, indent: int, number: int, depth: int, in_seq: bool = False) -> Any:
        """Parse what follows ``key:`` or ``-`` on the same line."""
        head = text[0]
        if head in "|>":
            return self.block_scalar(text, indent, number)
        if head in "&*":
            raise self.error("anchors and aliases are not supported", number)
        if head == "!":
            raise self.error("tags are not supported", number)
        if head in "[{":
            # A flow collection may span lines: keep reading until it balances.
            while not _balanced(text):
                if self.pos >= len(self.raw):
                    raise self.error("flow collection is never closed", number)
                text += " " + _strip_comment(self.raw[self.pos].strip())
                self.pos += 1
            parser = _Flow(text, self, number)
            result = parser.parse(depth)
            return result
        if head in "\"'":
            return self.scalar(text, number)
        # Plain scalar: following lines that are indented deeper continue it.
        parts = [text]
        while True:
            line = self.next_line()
            if line is None or line.indent <= indent:
                break
            more = _strip_comment(line.text)
            if _KEY.match(more) or more.startswith("- "):
                raise self.error("unexpected indentation", line.number)
            parts.append(more)
            self.pos += 1
        if len(parts) > 1:
            return " ".join(parts)
        return self.scalar(text, number)

    def block_scalar(self, header: str, indent: int, number: int) -> str:
        match = re.match(r"^([|>])([-+]?)([1-9]?)([-+]?)\s*$", header)
        if not match:
            raise self.error("bad block scalar header", number)
        style, chomp = match[1], match[2] or match[4]
        explicit = int(match[3]) if match[3] else 0
        lines: list[str] = []
        block_indent = indent + explicit if explicit else None
        while self.pos < len(self.raw):
            raw = self.raw[self.pos]
            if raw.strip(" ") == "":
                # A blank line keeps any spaces beyond the block's indentation.
                lines.append(raw[block_indent:] if block_indent is not None else "")
                self.pos += 1
                continue
            current = len(raw) - len(raw.lstrip(" "))
            if block_indent is None:
                if current <= indent:
                    break
                block_indent = current
            if current < block_indent:
                break
            lines.append(raw[block_indent:])
            self.pos += 1
        trailing = 0
        while lines and lines[-1].strip(" ") == "":
            lines.pop()
            trailing += 1
        if style == "|":
            body = "\n".join(lines)
        else:
            body = ""
            for i, line in enumerate(lines):
                if i == 0:
                    body = line
                elif line == "":
                    body += "\n"
                elif lines[i - 1] == "" or line.startswith(" ") or lines[i - 1].startswith(" "):
                    body += ("" if lines[i - 1] == "" else "\n") + line
                else:
                    body += " " + line
        if not lines:
            return "\n" * trailing if chomp == "+" else ""
        if chomp == "-":
            return body
        if chomp == "+":
            return body + "\n" * (trailing + 1)
        return body + "\n"

    def scalar(self, text: str, number: int) -> Any:
        text = text.strip()
        if text == "":
            return None
        head = text[0]
        if head == '"':
            if len(text) < 2 or text[-1] != '"':
                raise self.error("double-quoted string is never closed", number)
            return _unescape_double(text[1:-1], self, number)
        if head == "'":
            if len(text) < 2 or text[-1] != "'":
                raise self.error("single-quoted string is never closed", number)
            return text[1:-1].replace("''", "'")
        if head in "&*":
            raise self.error("anchors and aliases are not supported", number)
        if head == "!":
            raise self.error("tags are not supported", number)
        if head in "[{":
            return _Flow(text, self, number).parse(0)
        return _plain(text)


def _key_text(key: Any) -> str:
    if key is None:
        return "null"
    if isinstance(key, bool):
        return "true" if key else "false"
    return str(key)


def _plain(text: str) -> Any:
    if text in ("null", "Null", "NULL", "~"):
        return None
    if text in ("true", "True", "TRUE"):
        return True
    if text in ("false", "False", "FALSE"):
        return False
    if _INT.match(text):
        return int(text)
    if _FLOAT.match(text):
        return float(text)
    return text


_ESCAPES = {
    "0": "\0", "a": "\a", "b": "\b", "t": "\t", "n": "\n", "v": "\v", "f": "\f", "r": "\r",
    "e": "\x1b", " ": " ", '"': '"', "/": "/", "\\": "\\", "N": "\x85", "_": "\xa0",
}  # fmt: skip


def _unescape_double(body: str, reader: _Reader, number: int) -> str:
    out: list[str] = []
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == '"':
            raise reader.error("unexpected text after a quoted string", number)
        if ch != "\\":
            out.append(ch)
            i += 1
            continue
        i += 1
        if i >= len(body):
            raise reader.error("bad escape at end of string", number)
        code = body[i]
        width = {"x": 2, "u": 4, "U": 8}.get(code)
        if width:
            digits = body[i + 1 : i + 1 + width]
            if len(digits) != width or not re.fullmatch(r"[0-9a-fA-F]+", digits):
                raise reader.error("bad \\x / \\u escape", number)
            value = int(digits, 16)
            if value > 0x10FFFF:
                raise reader.error("escape is not a Unicode character", number)
            out.append(chr(value))
            i += 1 + width
        elif code in _ESCAPES:
            out.append(_ESCAPES[code])
            i += 1
        else:
            raise reader.error(f"unknown escape \\{code}", number)
    return "".join(out)


def _balanced(text: str) -> bool:
    depth = 0
    quote = ""
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if quote == '"' and ch == "\\":
                i += 1
            elif ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch in "[{":
            depth += 1
        elif ch in "]}":
            depth -= 1
        i += 1
    return depth <= 0 and not quote


class _Flow:
    """Parser for ``[a, b]`` and ``{a: b}`` collections."""

    def __init__(self, text: str, reader: _Reader, number: int) -> None:
        self.t = text
        self.i = 0
        self.reader = reader
        self.number = number

    def error(self, message: str) -> YamlError:
        return self.reader.error(message, self.number)

    def skip(self) -> None:
        while self.i < len(self.t) and self.t[self.i] in " \t":
            self.i += 1

    def parse(self, depth: int) -> Any:
        value = self.node(depth)
        self.skip()
        if self.i != len(self.t):
            raise self.error("unexpected text after a flow collection")
        return value

    def node(self, depth: int) -> Any:
        if depth > MAX_DEPTH:
            raise self.error("nesting is deeper than 100 levels")
        self.skip()
        if self.i >= len(self.t):
            raise self.error("flow collection is never closed")
        ch = self.t[self.i]
        if ch == "[":
            self.i += 1
            out: list = []
            while True:
                self.skip()
                if self.i < len(self.t) and self.t[self.i] == "]":
                    self.i += 1
                    return out
                out.append(self.node(depth + 1))
                self.skip()
                if self.i < len(self.t) and self.t[self.i] == ",":
                    self.i += 1
                elif self.i >= len(self.t) or self.t[self.i] != "]":
                    raise self.error("expected ',' or ']'")
        if ch == "{":
            self.i += 1
            mapping: dict = {}
            while True:
                self.skip()
                if self.i < len(self.t) and self.t[self.i] == "}":
                    self.i += 1
                    return mapping
                key = self.atom(stop=":,}")
                self.skip()
                if self.i < len(self.t) and self.t[self.i] == ":":
                    self.i += 1
                    self.skip()
                    if self.i < len(self.t) and self.t[self.i] in ",}":
                        value = None
                    else:
                        value = self.node(depth + 1)
                else:
                    value = None
                mapping[_key_text(key)] = value
                self.skip()
                if self.i < len(self.t) and self.t[self.i] == ",":
                    self.i += 1
                elif self.i >= len(self.t) or self.t[self.i] != "}":
                    raise self.error("expected ',' or '}'")
        return self.atom(stop=",]}")

    def atom(self, stop: str) -> Any:
        self.skip()
        if self.i >= len(self.t):
            raise self.error("flow collection is never closed")
        ch = self.t[self.i]
        if ch in "\"'":
            end = self.i + 1
            while end < len(self.t):
                if ch == '"' and self.t[end] == "\\":
                    end += 2
                    continue
                if self.t[end] == ch:
                    if ch == "'" and self.t[end + 1 : end + 2] == "'":
                        end += 2
                        continue
                    break
                end += 1
            if end >= len(self.t):
                raise self.error("quoted string is never closed")
            raw = self.t[self.i : end + 1]
            self.i = end + 1
            return self.reader.scalar(raw, self.number)
        if ch in "&*!":
            raise self.error("anchors, aliases and tags are not supported")
        end = self.i
        while end < len(self.t):
            c = self.t[end]
            if c in ",]}" and c in stop:
                break
            if c == ":" and ":" in stop and self.t[end + 1 : end + 2] in ("", " ", ",", "}"):
                break
            end += 1
        raw = self.t[self.i : end].strip()
        self.i = end
        return _plain(raw) if raw else None


def loads(text: str) -> Any:
    """Parse one YAML document from ``text``. JSON is accepted too."""
    stripped = text.lstrip("\ufeff \t\r\n")
    if stripped[:1] in ("{", "["):
        try:
            return json.loads(stripped)
        except (json.JSONDecodeError, RecursionError):
            pass  # fall through: it may be a YAML flow collection
    reader = _Reader(text)
    try:
        first = reader.next_line()
        if first is None:
            return None
        content = _strip_comment(first.text)
        is_block = first.text.startswith("- ") or first.text == "-" or bool(_KEY.match(content))
        if not is_block or content[0] in "[{":
            reader.pos += 1
            value = reader.value(_strip_comment(first.text), -1, first.number, 0)
        else:
            value = reader.block(first.indent, 0)
        extra = reader.next_line()
    except RecursionError:
        raise YamlError("YAML is nested too deeply") from None
    if extra is not None:
        raise reader.error(
            "unexpected content (bad indentation or a second document)", extra.number
        )
    return value
