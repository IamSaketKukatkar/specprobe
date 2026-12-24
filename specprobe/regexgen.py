"""Generate a string that matches a regular expression (practical subset).

Supported: literals, ``.``, escapes (``\\d \\w \\s \\D \\W \\S`` and escaped
punctuation), character classes with ranges and negation, groups (capturing and
``(?:...)``), alternation, and the quantifiers ``* + ? {n} {n,} {n,m}`` (lazy
forms too). Anchors ``^`` and ``$`` are accepted and produce nothing.

Not supported: look-ahead / look-behind, back-references, ``\\b``, Unicode
property classes, inline flags. Those raise :class:`UnsupportedPattern`, and the
caller falls back to guessing. Every generated string is checked against the
real ``re`` engine by the caller, so a mistake here can only cost a retry.
"""

from __future__ import annotations

import random
import string

__all__ = ["UnsupportedPattern", "generate_from_pattern", "parse"]

_DIGITS = string.digits
_WORD = string.ascii_letters + string.digits + "_"
_SPACE = " \t"
_PRINTABLE = string.ascii_letters + string.digits + " !#$%&()*+,-./:;<=>?@[]^_{|}~"
MAX_REPEAT_EXTRA = 4
MAX_NODES = 5000


class UnsupportedPattern(Exception):
    """The pattern uses a feature outside the supported subset."""


class _Parser:
    def __init__(self, pattern: str) -> None:
        self.p = pattern
        self.i = 0
        self.nodes = 0

    def fail(self, what: str) -> UnsupportedPattern:
        return UnsupportedPattern(f"{what} at position {self.i} in pattern {self.p!r}")

    def peek(self) -> str:
        return self.p[self.i] if self.i < len(self.p) else ""

    def take(self) -> str:
        ch = self.peek()
        if not ch:
            raise self.fail("unexpected end")
        self.i += 1
        return ch

    def parse(self) -> tuple:
        node = self.alternation()
        if self.i != len(self.p):
            raise self.fail("unbalanced ')'")
        return node

    def alternation(self) -> tuple:
        branches = [self.sequence()]
        while self.peek() == "|":
            self.i += 1
            branches.append(self.sequence())
        return ("alt", branches)

    def sequence(self) -> list:
        items = []
        while self.peek() and self.peek() not in "|)":
            atom = self.atom()
            if atom is None:
                continue
            low, high = self.quantifier()
            items.append((atom, low, high))
            self.nodes += 1
            if self.nodes > MAX_NODES:
                raise self.fail("pattern is too large")
        return items

    def atom(self) -> tuple | None:
        ch = self.take()
        if ch in "^$":
            return None
        if ch == ".":
            return ("set", _PRINTABLE)
        if ch == "(":
            if self.peek() == "?":
                if self.p[self.i : self.i + 2] == "?:":
                    self.i += 2
                else:
                    raise self.fail("look-around, named group or inline flag")
            node = self.alternation()
            if self.take() != ")":
                raise self.fail("missing ')'")
            return ("group", node)
        if ch == "[":
            return ("set", self.char_class())
        if ch == "\\":
            return ("set", self.escape(in_class=False))
        if ch in "*+?{":
            if ch == "{":
                return ("set", "{")
            raise self.fail("nothing to repeat")
        return ("set", ch)

    def escape(self, *, in_class: bool) -> str:
        ch = self.take()
        if ch == "d":
            return _DIGITS
        if ch == "w":
            return _WORD
        if ch == "s":
            return _SPACE
        if ch == "D":
            return "".join(c for c in _PRINTABLE if c not in _DIGITS)
        if ch == "W":
            return "".join(c for c in _PRINTABLE if c not in _WORD)
        if ch == "S":
            return "".join(c for c in _PRINTABLE if c not in _SPACE)
        if ch == "n":
            return "\n"
        if ch == "t":
            return "\t"
        if ch == "r":
            return "\r"
        if ch == "x":
            digits = self.p[self.i : self.i + 2]
            if len(digits) == 2 and all(c in string.hexdigits for c in digits):
                self.i += 2
                return chr(int(digits, 16))
            raise self.fail("bad \\x escape")
        if ch == "u":
            digits = self.p[self.i : self.i + 4]
            if len(digits) == 4 and all(c in string.hexdigits for c in digits):
                self.i += 4
                return chr(int(digits, 16))
            raise self.fail("bad \\u escape")
        if ch.isalnum():
            # \b, \B, \A, \Z, \p{..}, back-references and friends
            raise self.fail(f"unsupported escape \\{ch}")
        return ch

    def char_class(self) -> str:
        negate = False
        if self.peek() == "^":
            negate = True
            self.i += 1
        chars: list[str] = []
        first = True
        while True:
            ch = self.take()
            if ch == "]" and not first:
                break
            first = False
            if ch == "\\":
                part = self.escape(in_class=True)
                if len(part) != 1:
                    chars.extend(part)
                    continue
                ch = part
            if self.peek() == "-" and self.p[self.i + 1 : self.i + 2] not in ("]", ""):
                self.i += 1
                end = self.take()
                if end == "\\":
                    end = self.escape(in_class=True)
                    if len(end) != 1:
                        raise self.fail("bad range in character class")
                if ord(end) < ord(ch):
                    raise self.fail("bad range in character class")
                span = range(ord(ch), min(ord(end), ord(ch) + 255) + 1)
                chars.extend(chr(c) for c in span)
            else:
                chars.append(ch)
        if negate:
            banned = set(chars)
            chars = [c for c in _PRINTABLE if c not in banned]
        if not chars:
            raise self.fail("empty character class")
        return "".join(dict.fromkeys(chars))

    def quantifier(self) -> tuple[int, int | None]:
        ch = self.peek()
        low: int
        high: int | None
        if ch == "*":
            self.i += 1
            low, high = 0, None
        elif ch == "+":
            self.i += 1
            low, high = 1, None
        elif ch == "?":
            self.i += 1
            low, high = 0, 1
        elif ch == "{":
            end = self.p.find("}", self.i)
            body = self.p[self.i + 1 : end] if end != -1 else ""
            parts = body.split(",")
            if end == -1 or not parts[0].isdigit() or len(parts) > 2:
                return 1, 1  # a literal "{", handled by atom()
            low = int(parts[0])
            if len(parts) == 1:
                high = low
            elif parts[1] == "":
                high = None
            elif parts[1].isdigit():
                high = int(parts[1])
            else:
                return 1, 1
            if low > 10000 or (high is not None and (high < low or high > 10000)):
                raise self.fail("repeat count out of range")
            self.i = end + 1
        else:
            return 1, 1
        if self.peek() in ("?", "+"):  # lazy / possessive: same set of matches
            self.i += 1
        return low, high


def parse(pattern: str) -> tuple:
    """Parse ``pattern`` into a small tree, or raise :class:`UnsupportedPattern`."""
    if len(pattern) > 2000:
        raise UnsupportedPattern("pattern is longer than 2000 characters")
    try:
        return _Parser(pattern).parse()
    except RecursionError:
        raise UnsupportedPattern("pattern is nested too deeply") from None


def _emit(node: tuple, rng: random.Random, out: list, budget: list) -> None:
    kind = node[0]
    if kind == "set":
        out.append(rng.choice(node[1]))
        return
    if kind == "group":
        _emit(node[1], rng, out, budget)
        return
    for atom, low, high in rng.choice(node[1]):  # "alt"
        top = low + MAX_REPEAT_EXTRA if high is None else min(high, low + MAX_REPEAT_EXTRA)
        count = low if budget[0] <= 0 else rng.randint(low, top)
        for _ in range(count):
            budget[0] -= 1
            _emit(atom, rng, out, budget)
            if len(out) > 20000:
                raise UnsupportedPattern("pattern needs a string longer than 20000 characters")


def generate_from_pattern(pattern: str, rng: random.Random) -> str:
    """Return one string built to match ``pattern``."""
    out: list[str] = []
    _emit(parse(pattern), rng, out, [200])
    return "".join(out)
