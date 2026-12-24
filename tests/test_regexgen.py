import random
import re

import pytest

from specprobe.regexgen import UnsupportedPattern, generate_from_pattern, parse

PATTERNS = [
    r"^[A-Z]{3}-[0-9]{4}$",
    r"^\d{3}-\d{2}-\d{4}$",
    r"^(cat|dog|bird)s?$",
    r"^[a-z0-9_.+-]+@[a-z0-9-]+\.[a-z]{2,6}$",
    r"^#[0-9a-fA-F]{6}$",
    r"^(?:\+|00)[1-9][0-9]{6,14}$",
    r"^[^@\s]+$",
    r"^v\d+\.\d+(\.\d+)?$",
    r"abc",
    r"^.{5,10}$",
    r"^\w+\s\w+$",
    r"^[\w.-]+$",
    r"^a{2,}b*c+?$",
    r"^\x41B\.\$\{$",
    r"^[a-c-]+$",
    r"^[]x]+$",
    r"^$",
    r"^x{3}$",
    r"^(a(b(c|d))?)+$",
]


@pytest.mark.parametrize("pattern", PATTERNS)
def test_generated_strings_match_the_real_regex_engine(pattern):
    rng = random.Random(7)
    for _ in range(60):
        text = generate_from_pattern(pattern, rng)
        assert re.search(pattern, text), (pattern, text)


def test_generation_is_deterministic_for_a_seed():
    a = [generate_from_pattern(r"^[a-z]{5,9}\d+$", random.Random(3)) for _ in range(5)]
    b = [generate_from_pattern(r"^[a-z]{5,9}\d+$", random.Random(3)) for _ in range(5)]
    assert a == b


@pytest.mark.parametrize(
    "pattern",
    [
        r"(?=x)x",
        r"(?<!a)b",
        r"(a)\1",
        r"\bword\b",
        r"\p{L}+",
        r"(?i)abc",
        r"(?P<n>a)",
        r"a{99999}",
        r"(",
        r"[a-",
        r"*a",
        r"[z-a]",
        "a" * 3000,
    ],
)
def test_unsupported_or_broken_patterns_are_refused_cleanly(pattern):
    with pytest.raises(UnsupportedPattern):
        generate_from_pattern(pattern, random.Random(0))


def test_unbounded_repeats_stay_small_and_nested_repeats_terminate():
    rng = random.Random(1)
    assert len(generate_from_pattern(r"^a*$", rng)) <= 4
    text = generate_from_pattern(r"^((a+)+)+$", rng)
    assert re.fullmatch(r"a+", text) and len(text) < 500


def test_deep_nesting_is_refused_not_a_crash():
    with pytest.raises(UnsupportedPattern):
        parse("(" * 1500 + "a" + ")" * 1500 + "x" * 100)
