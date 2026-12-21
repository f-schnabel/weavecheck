"""Limits on values: JSON Schema keywords in DataWeave type metadata, e.g. `Number {minimum: 0}`. weavecheck generates
values within them and checks results against them; other metadata (`format`, `class`...) is ignored."""

import json
import re
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
from typing import Any, override

from weavecheck.values import Value, is_number

KEYWORDS = {
    "Number": ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"),
    "String": ("minLength", "maxLength", "pattern"),
    "Array": ("minItems", "maxItems"),
}
LOWER = {"minimum": False, "exclusiveMinimum": True, "minLength": False, "minItems": False}  # keyword: exclusive
UPPER = {"maximum": False, "exclusiveMaximum": True, "maxLength": False, "maxItems": False}

type Bound = tuple[Decimal, bool]  # value, exclusive
type Keywords = tuple[tuple[str, Any], ...]


class InvalidLimits(ValueError):
    """Limits no value meets, or weavecheck cannot generate values for."""


@dataclass(frozen=True)
class Limits:
    """Keywords as declared (an intersection may give one twice: all apply), and what they mean: the strictest
    bounds of a number or size, the steps (`multipleOf`) and the patterns."""

    keywords: Keywords = ()
    lower: Bound | None = field(default=None, compare=False)
    upper: Bound | None = field(default=None, compare=False)
    steps: tuple[Decimal, ...] = field(default=(), compare=False)
    patterns: tuple[re.Pattern[str], ...] = field(default=(), compare=False)

    @classmethod
    def of(cls, keywords: Keywords) -> Limits:
        keywords = tuple(dict.fromkeys(keywords))
        for key, value in keywords:
            if key == "pattern" and not isinstance(value, str):
                raise InvalidLimits("pattern must be a string")
            if key != "pattern" and (not is_number(value) or (key == "multipleOf" and Decimal(str(value)) <= 0)):
                raise InvalidLimits(f"{key} must be a {'positive ' if key == 'multipleOf' else ''}number")
        try:
            patterns = tuple(regex(value) for key, value in keywords if key == "pattern")
        except re.error as error:
            raise InvalidLimits(f"pattern is not a Python regex: {error}") from error
        lower = max(((Decimal(str(v)), LOWER[k]) for k, v in keywords if k in LOWER), default=None)
        upper = min(
            ((Decimal(str(v)), UPPER[k]) for k, v in keywords if k in UPPER),
            key=lambda b: (b[0], not b[1]),
            default=None,
        )
        if lower and upper and (lower[0] > upper[0] or (lower[0] == upper[0] and (lower[1] or upper[1]))):
            raise InvalidLimits("no value is in range")
        steps = tuple(Decimal(str(value)) for key, value in keywords if key == "multipleOf")
        return cls(keywords, lower, upper, steps, patterns)

    def __bool__(self) -> bool:
        return bool(self.keywords)

    def __and__(self, other: Limits) -> Limits:
        """Both limits; raises `InvalidLimits` if no value meets them."""
        return Limits.of(self.keywords + other.keywords)

    @override
    def __str__(self) -> str:
        return "{" + ", ".join(f"{k}: {json.dumps(v) if isinstance(v, str) else v}" for k, v in self.keywords) + "}"

    def violation(self, value: Value) -> str | None:
        """The keyword `value` breaks, or None. Lengths in UTF-16 units, as DataWeave's `sizeOf`; `pattern` is
        unanchored, as in JSON Schema."""
        if isinstance(value, str):
            size = Decimal(len(value.encode("utf-16-le")) // 2)
            sources = (v for k, v in self.keywords if k == "pattern")
            if broken := next((s for s, p in zip(sources, self.patterns, strict=True) if not p.search(value)), None):
                return f"pattern {broken}"
        elif isinstance(value, list):
            size = Decimal(len(value))
        else:
            size = Decimal(str(value))
            exact = Fraction(size)  # Decimal `%` fails on huge quotients (1E+400 % 0.25)
            if step := next((s for s in self.steps if exact % Fraction(s) != 0), None):
                return f"multipleOf {step}"
        if self.lower and (size < self.lower[0] or (self.lower[1] and size == self.lower[0])):
            return "lower bound"
        if self.upper and (size > self.upper[0] or (self.upper[1] and size == self.upper[0])):
            return "upper bound"
        return None


NO_LIMITS = Limits()


def regex(pattern: str) -> re.Pattern[str]:
    """A `pattern` keyword as Python regex: `$` is the end of the text, as in JSON Schema (not before a final
    newline, as in Python and Java)."""
    out, escaped, in_class = [], False, False
    for c in pattern:
        if escaped:
            escaped = False
        elif c == "\\":
            escaped = True
        elif c == "[":
            in_class = True
        elif c == "]":
            in_class = False
        elif c == "$" and not in_class:
            c = r"\Z"
        out.append(c)
    return re.compile("".join(out))
