"""Input formats: which values each MIME type can carry, how to generate them and how to write them.

Generators mix plain random values with edge cases that break DataWeave scripts in practice: empty and blank strings,
strings that look like numbers, booleans or null, huge and very precise numbers, negative zero, leap days, time zone
offsets, absent optional fields. Hypothesis shrinks failures towards the simplest of them.
"""

import base64
import csv
import decimal
import io
import math
import unicodedata
from datetime import UTC, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from xml.sax.saxutils import escape, quoteattr

from hypothesis import strategies as st

from weavecheck.types import (
    Arr,
    Element,
    Field,
    Limits,
    Lit,
    Obj,
    Opaque,
    Prim,
    QName,
    Ref,
    Repeated,
    Tagged,
    Type,
    Union,
    Value,
    bounds,
    generable,
    regex,
    show,
    to_json,
    violation,
)


class Format(StrEnum):
    JSON = "application/json"
    XML = "application/xml"
    CSV = "application/csv"
    DW = "application/dw"  # DataWeave values: function arguments, with real dates, attributes, ranges...


EXTENSIONS = {Format.JSON: "json", Format.XML: "xml", Format.CSV: "csv", Format.DW: "dwl"}
MAX_DEPTH = 3  # recursive types: below this depth, arrays are empty and optional fields absent
TEXT_ONLY = ("Range",)  # tagged kinds that only DataWeave values carry


class UnsupportedType(ValueError):
    pass


def validate(type_: Type, fmt: Format) -> None:
    """Reject types weavecheck cannot generate or the format cannot represent, before generating anything."""
    if part := generable(type_):
        raise UnsupportedType(f"cannot generate {part} values (in {show(type_)})")
    if fmt is not Format.DW and (kind := _needs_dw(type_, frozenset())):
        raise UnsupportedType(f"{fmt} cannot carry {kind} values; use application/dw")
    if fmt is Format.XML:
        if not (isinstance(type_, Obj) and len(type_.fields) == 1 and not type_.fields[0].optional and not type_.rest):
            raise UnsupportedType(f"XML input needs one root element, as `{{root: ...}}`, not {show(type_)}")
        if type_.fields[0].repeated or isinstance(type_.fields[0].type, Arr):
            raise UnsupportedType(f"the XML root element cannot repeat: {show(type_)}")
        _check_xml(type_.fields[0].type, frozenset())
    elif fmt is Format.CSV:
        if not (isinstance(type_, Arr) and isinstance(type_.item, Obj)):
            raise UnsupportedType(f"CSV input needs Array<{{column: ...}}>, not {show(type_)}")
        if type_.item.rest is not None:
            raise UnsupportedType("CSV columns must be named, not `_`")
        for f in type_.item.fields:
            if not _scalar(f.type) or f.repeated:
                raise UnsupportedType(f"CSV column {f.key!r} must be scalar, not {show(f.type)}")


def _needs_dw(type_: Type, seen: frozenset[int]) -> str | None:
    match type_:
        case Prim(name) if name in TEXT_ONLY:
            return name
        case Ref() if id(type_) not in seen:
            return _needs_dw(type_.resolved(), seen | {id(type_)})
        case Arr(item):
            return _needs_dw(item, seen)
        case Obj(fields, rest):
            types = [f.type for f in fields] + ([rest.type] if rest else [])
            return next((k for t in types if (k := _needs_dw(t, seen))), None)
        case Union(options):
            return next((k for t in options if (k := _needs_dw(t, seen))), None)
        case _:
            return None


def _check_xml(type_: Type, seen: frozenset[int]) -> None:
    match type_:
        case Ref() if id(type_) not in seen:
            _check_xml(type_.resolved(), seen | {id(type_)})
        case Arr(Arr()):
            raise UnsupportedType(f"XML cannot hold an array directly in an array: {show(type_)}")
        case Arr(item):
            _check_xml(item, seen)
        case Obj(fields, rest):
            for f in fields:
                if f.repeated and isinstance(f.type, Arr):
                    raise UnsupportedType(f"XML cannot repeat an array key: {f.key}")
                _check_xml(f.type, seen)
            if rest is not None:
                _check_xml(rest.type, seen)
        case Union(options):
            for option in options:
                _check_xml(option, seen)
        case _:
            pass


def _scalar(type_: Type) -> bool:
    match type_:
        case Prim(name):
            return name not in ("Object", "Any", "Range")
        case Lit():
            return True
        case Union(options):
            return all(_scalar(option) for option in options)
        case _:
            return False


EDGE_TEXT = [
    " ", "  a ", "0", "007", "-1", "1.50", "1e3", "true", "false", "null", "NaN", "Infinity",
    "\n", "\t", "a,b", '"', "'", "<a>", "&amp;", "]]>", "$(x)", "${x}", "\\", "ä", "ß", "İ", "😀", "\u200b", "\u05d0",
]  # fmt: skip
EDGE_NUMBERS = [
    Decimal("0.1"), Decimal("-0.0"), Decimal("0.30000000000000004"), Decimal("1E+400"), Decimal("1E-400"),
    Decimal("123456789012345678901234567890.123456789"), 2**31, -(2**31) - 1, 2**53 + 1, 2**63, -(2**64),
]  # fmt: skip
OFFSETS = [UTC] + [timezone(timedelta(minutes=m)) for m in (60, -300, 330, 345, 840, -720)]


def _characters(fmt: Format) -> st.SearchStrategy[str]:
    if fmt is Format.XML:  # XML 1.0 cannot carry control characters other than tab/newline
        return st.characters(exclude_categories=("Cs", "Cn", "Cc")) | st.sampled_from("\t\n")
    return st.characters(exclude_categories=("Cs", "Cn"))


def _carried(text: str, fmt: Format) -> bool:
    """Whether `fmt` carries `text` (XML 1.0: no control characters other than tab and newline)."""
    return fmt is not Format.XML or all(unicodedata.category(c) != "Cc" or c in "\t\n" for c in text)


def _text(fmt: Format) -> st.SearchStrategy[str]:
    characters = _characters(fmt)
    edges = [e for e in EDGE_TEXT if _carried(e, fmt)]
    return st.text(characters, max_size=12) | st.sampled_from(edges) | st.text(characters, min_size=50, max_size=300)


def _limited_text(fmt: Format, limits: Limits) -> st.SearchStrategy[Value]:
    """Strings within `minLength`, `maxLength` and `pattern` (unanchored: other text around a match)."""
    low, high = bounds(limits)
    shortest, longest = int(low[0]) if low else 0, int(high[0]) if high else None
    patterns = [value for key, value in limits if key == "pattern"]
    if patterns:
        found: st.SearchStrategy[str] = st.from_regex(regex(patterns[0]))
    else:
        found = st.text(_characters(fmt), min_size=shortest, max_size=longest if longest is not None else shortest + 12)
        if longest is None:
            found |= st.text(_characters(fmt), min_size=shortest + 50, max_size=shortest + 300)
    edges = [e for e in EDGE_TEXT if violation(e, limits) is None and _carried(e, fmt)]
    found = found | st.sampled_from(edges) if edges else found
    return found.filter(lambda text: violation(text, limits) is None and _carried(text, fmt))


def _limited_numbers(limits: Limits) -> st.SearchStrategy[Value]:
    """Numbers within `minimum`, `maximum`, their exclusive forms and `multipleOf`, plus the bounds themselves."""
    low, high = bounds(limits)
    least, most = (low[0] if low else None), (high[0] if high else None)
    steps = [Decimal(str(value)) for key, value in limits if key == "multipleOf"]
    if steps:
        step = Fraction(steps[0])
        first = math.ceil(Fraction(least) / step) if least is not None else None
        last = math.floor(Fraction(most) / step) if most is not None else None
        exact = decimal.Context(prec=100_000)  # k * step without rounding
        found: st.SearchStrategy[Value] = st.integers(first, last).map(lambda k: _exact(exact.multiply(k, steps[0])))
    else:
        found = st.decimals(least, most, allow_nan=False, allow_infinity=False)
        whole = (math.ceil(least) if least is not None else None, math.floor(most) if most is not None else None)
        if None in whole or whole[0] <= whole[1]:  # type: ignore[operator]
            found |= st.integers(*whole)
    candidates = (*EDGE_NUMBERS, 0, 1, -1, *(_exact(b[0]) for b in (low, high) if b))
    edges = [n for n in candidates if violation(n, limits) is None]
    found = found | st.sampled_from(edges) if edges else found
    return found.filter(lambda n: violation(n, limits) is None)


def _exact(number: Decimal) -> Value:
    return int(number) if number == number.to_integral_value() else number


def _keys(fmt: Format) -> st.SearchStrategy[str]:
    if fmt is Format.XML:
        return st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True)
    return st.text(max_size=6) | st.sampled_from(["", " ", "a b", "$", "@", "1"])


NUMBERS: st.SearchStrategy[Value] = (
    st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.sampled_from(EDGE_NUMBERS)
    | st.decimals(allow_nan=False, allow_infinity=False)
)


def _iso(value: object) -> str:
    return value.isoformat().replace("+00:00", "Z")  # type: ignore[attr-defined]


def _period() -> st.SearchStrategy[str]:
    small = st.integers(0, 40)
    date = st.builds(lambda y, m, d: f"P{y}Y{m}M{d}D", small, small, small)
    time = st.builds(lambda h, m, s: f"PT{h}H{m}M{s}S", small, small, small)
    return date | time | st.sampled_from(["P0D", "P1D", "PT0S", "P1W", "-P1D"])


TAGGED: dict[str, st.SearchStrategy[str | tuple[int, int]]] = {
    "Date": st.dates().map(_iso),
    "DateTime": st.datetimes(timezones=st.sampled_from(OFFSETS)).map(_iso),
    "LocalDateTime": st.datetimes().map(_iso),
    "Time": st.times(timezones=st.sampled_from(OFFSETS)).map(_iso),
    "LocalTime": st.times().map(_iso),
    "Period": _period(),
    "TimeZone": st.sampled_from(["Z", "+00:00", "+01:00", "-05:00", "+05:30", "+14:00", "-12:00", "Europe/Berlin"]),
    "Binary": st.binary(max_size=16).map(lambda b: base64.b64encode(b).decode()),
    "Range": st.tuples(st.integers(-5, 20), st.integers(-5, 20)),
}


def strategy(type_: Type, fmt: Format, depth: int = 0) -> st.SearchStrategy[Value]:
    """Values of `type_` that `fmt` can carry."""
    deep = depth >= MAX_DEPTH
    match type_:
        case Prim("String", limits):
            return _limited_text(fmt, limits) if limits else _text(fmt)
        case Prim("Number", limits):
            return _limited_numbers(limits) if limits else NUMBERS
        case Prim("Boolean"):
            return st.booleans()
        case Prim("Null"):
            return st.none()
        case Prim("Any"):
            return _any(fmt)
        case Prim("Object"):
            return st.dictionaries(_keys(fmt), _any(fmt), max_size=4)
        case Prim(name):
            return TAGGED[name].map(lambda v, kind=name: Tagged(kind, v))
        case Opaque(name):
            raise UnsupportedType(f"cannot generate {name} values")
        case Ref():
            if depth > 4 * MAX_DEPTH:
                raise UnsupportedType(f"recursive type {type_.name} has no finite values")
            return strategy(type_.resolved(), fmt, depth + 1)
        case Lit(value):
            return st.just(value)
        case Arr(item, limits):
            low, high = bounds(limits)
            fewest = int(low[0]) if low else 0
            most = fewest if deep else int(high[0]) if high else max(fewest, 6)
            if most == 0:  # recursive types: no item strategy below the depth limit
                return st.just([])
            return st.lists(strategy(item, fmt, depth), min_size=fewest, max_size=most)
        case Obj(fields, rest):
            return _object(fields, rest, fmt, depth)
        case Union(options):
            if deep and (finite := [o for o in options if not _recursive(o, frozenset())]):
                options = tuple(finite)
            return st.one_of(*(strategy(option, fmt, depth) for option in options))


def _object(fields: tuple[Field, ...], rest: Field | None, fmt: Format, depth: int) -> st.SearchStrategy[Value]:
    deep = depth >= MAX_DEPTH
    required = {f.key: _field(f, fmt, depth) for f in fields if not f.optional}
    optional = {} if deep else {f.key: _field(f, fmt, depth) for f in fields if f.optional}
    keys = {f.key: QName(f.key, f.namespace) if f.namespace and fmt is Format.XML else f.key for f in fields}
    extra: st.SearchStrategy[dict[str, Value]] = st.just({})
    if rest is not None:
        least = 0 if rest.optional else 1
        extra = st.dictionaries(
            _keys(fmt).filter(lambda k: k not in keys),
            strategy(rest.type, fmt, depth),
            min_size=least,
            max_size=least if deep else 3,
        )

    def build(found: dict[str, Value], more: dict[str, Value]) -> dict[str, Value]:
        return {keys[key]: found[key] for key in keys if key in found} | more

    return st.builds(build, st.fixed_dictionaries(required, optional=optional), extra)


def _field(f: Field, fmt: Format, depth: int) -> st.SearchStrategy[Value]:
    value = strategy(f.type, fmt, depth)
    if f.attributes and fmt in (Format.XML, Format.DW):
        attributes = _object(f.attributes, None, fmt, depth)
        value = st.builds(lambda a, v: Element(attributes=a, value=v), attributes, value)
    if f.repeated:
        return st.lists(value, min_size=1, max_size=1 if depth >= MAX_DEPTH else 3).map(
            lambda items: items[0] if len(items) == 1 else Repeated(items)
        )
    return value


def _recursive(type_: Type, seen: frozenset[int]) -> bool:
    """Whether every value of `type_` may need another value of a recursive type (outside arrays)."""
    match type_:
        case Ref():
            return True
        case Obj(fields, _):
            return any(not f.optional and _recursive(f.type, seen) for f in fields)
        case Union(options):
            return all(_recursive(option, seen) for option in options)
        case _:
            return False


def _any(fmt: Format) -> st.SearchStrategy[Value]:
    if fmt is Format.XML:  # no arrays in arrays, and no way to tell an array of one from its item
        return st.recursive(_text(fmt), lambda inner: st.dictionaries(_keys(fmt), inner, max_size=3), max_leaves=8)
    scalars = st.none() | st.booleans() | NUMBERS | _text(fmt)
    if fmt is Format.DW:
        scalars |= st.one_of(*(strategy(Prim(kind), fmt) for kind in ("Date", "DateTime", "LocalTime")))
    return st.recursive(
        scalars,
        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_keys(fmt), inner, max_size=3),
        max_leaves=8,
    )


def encode(value: Value, type_: Type, fmt: Format) -> bytes:
    """`value` as `fmt` text, for the engine and for people."""
    match fmt:
        case Format.JSON:
            return to_json(value).encode()
        case Format.DW:
            return dw_literal(value).encode()
        case Format.XML:
            assert isinstance(value, dict) and len(value) == 1
            [(root, content)] = value.items()
            return ('<?xml version="1.0" encoding="UTF-8"?>\n' + _element(root, content)).encode()
        case Format.CSV:
            assert isinstance(type_, Arr) and isinstance(type_.item, Obj) and isinstance(value, list)
            columns = [f.key for f in type_.item.fields]
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(columns)
            for row in value:
                assert isinstance(row, dict)
                writer.writerow([_scalar_text(row.get(column)) for column in columns])
            return out.getvalue().encode()


def dw_literal(value: Value) -> str:
    """`value` as a DataWeave expression."""
    match value:
        case None:
            return "null"
        case bool():
            return str(value).lower()
        case int() | Decimal():
            return str(value)
        case float():
            return repr(value)
        case Tagged(kind, inner):
            if isinstance(inner, tuple):
                return f"({inner[0]} to {inner[1]})"
            if kind == "Binary":
                return f'("{inner}" as Binary {{base: "64"}})'
            return f"|{inner}|"
        case str():
            return _dw_string(value)
        case Element():
            return dw_literal(value["value"])
        case list():
            return "[" + ", ".join(dw_literal(item) for item in value) + "]"
        case dict():
            entries = []
            for key, found in value.items():
                for item in found if isinstance(found, Repeated) else [found]:
                    attributes = ""
                    if isinstance(item, Element) and item["attributes"]:
                        inner = ", ".join(f"{_dw_string(k)}: {dw_literal(v)}" for k, v in item["attributes"].items())
                        attributes = f" @({inner})"
                    entries.append(f"{_dw_string(key)}{attributes}: {dw_literal(item)}")
            return "{" + ", ".join(entries) + "}"


def _dw_string(text: str) -> str:
    return to_json(text).replace("$", "\\$")  # `$` starts interpolation in DataWeave strings


def _element(name: str, value: Value, prefixes: dict[str, str] | None = None) -> str:
    prefixes = {} if prefixes is None else prefixes
    given: dict[str, Value] = {}
    if isinstance(value, Element):
        given, value = value["attributes"], value["value"]  # type: ignore[assignment]
    if isinstance(value, list):  # array items: repeated elements, each with the attributes
        return "".join(_element(name, Element(attributes=given, value=v) if given else v, prefixes) for v in value)
    attributes = "".join(f" {k}={quoteattr(_scalar_text(v))}" for k, v in given.items())
    tag = name
    if isinstance(name, QName) and name.namespace:
        if name.namespace not in prefixes:
            prefixes[name.namespace] = f"ns{len(prefixes)}"
            attributes += f" xmlns:{prefixes[name.namespace]}={quoteattr(name.namespace)}"
        tag = f"{prefixes[name.namespace]}:{name}"
    if value is None:
        return f"<{tag}{attributes}/>"
    if isinstance(value, dict):
        children = "".join(
            _element(key, item, prefixes)
            for key, found in value.items()
            for item in (found if isinstance(found, Repeated) else [found])
        )
        return f"<{tag}{attributes}>{children}</{tag}>"
    return f"<{tag}{attributes}>{escape(_scalar_text(value))}</{tag}>"


def _scalar_text(value: Value) -> str:
    match value:
        case None:
            return ""
        case bool():
            return str(value).lower()
        case Tagged():
            return value.text
        case float():
            return repr(value)
        case _:
            return str(value)
