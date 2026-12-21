"""Input formats: which values each MIME type can carry, and how to generate them (`encode` writes them).

Generators mix plain random values with edge cases that break DataWeave scripts in practice: empty and blank strings,
strings that look like numbers, booleans or null, huge and very precise numbers, negative zero, leap days, time zone
offsets, absent optional fields. Hypothesis shrinks failures towards the simplest of them.
"""

import base64
import decimal
import math
import re
import unicodedata
from datetime import UTC, date, time, timedelta, timezone
from decimal import Decimal
from enum import StrEnum
from fractions import Fraction
from typing import override

from hypothesis import strategies as st

from weavecheck.limits import Limits
from weavecheck.types import Arr, Field, Lit, Obj, Opaque, Prim, Ref, Type, Union, generable, show, walk
from weavecheck.values import Element, QName, Repeated, Tagged, Value


class Format(StrEnum):
    JSON = "application/json"
    XML = "application/xml"
    CSV = "application/csv"
    DW = "application/dw"  # DataWeave values: function arguments, with real dates, attributes, ranges...
    JAVA = "application/java"
    TEXT = "text/plain"
    BINARY = "application/octet-stream"
    FORM = "application/x-www-form-urlencoded"
    MULTIPART = "multipart/form-data"
    YAML = "application/yaml"
    NDJSON = "application/x-ndjson"

    @classmethod
    @override
    def _missing_(cls, value: object) -> Format | None:
        if not isinstance(value, str):
            return None
        if value.startswith("application/") and value.endswith(("+json", "+xml")):
            return cls.JSON if value.endswith("+json") else cls.XML
        return ALIASES.get(value)


ALIASES = {
    "text/json": Format.JSON,
    "application/x-json": Format.JSON,
    "text/xml": Format.XML,
    "text/csv": Format.CSV,
    "application/x-csv": Format.CSV,
    "text/yaml": Format.YAML,
    "text/x-yaml": Format.YAML,
    "application/x-yaml": Format.YAML,
    "application/ndjson": Format.NDJSON,
}
EXTENSIONS = {
    Format.JSON: "json",
    Format.XML: "xml",
    Format.CSV: "csv",
    Format.DW: "dwl",
    Format.JAVA: "json",
    Format.TEXT: "txt",
    Format.BINARY: "bin",
    Format.FORM: "urlencoded",
    Format.MULTIPART: "multipart",
    Format.YAML: "yaml",
    Format.NDJSON: "ndjson",
}
MAX_DEPTH = 3  # recursive types: below this depth, arrays are empty and optional fields absent
TEXT_ONLY = ("Range",)  # tagged kinds that only DataWeave values carry


class UnsupportedType(ValueError):
    pass


def input_type(type_: Type, fmt: Format) -> Type:
    """Choose values the reader can consume when an input has no declared shape."""
    if type_ == Prim("Any"):
        if fmt is Format.TEXT:
            return Prim("String")
        if fmt is Format.BINARY:
            return Prim("Binary")
        if fmt is Format.NDJSON:
            return Arr(type_)
    if type_ in (Prim("Any"), Prim("Object")):
        if fmt is Format.FORM:
            return Obj((), Field("_", Prim("String"), optional=True))
        if fmt is Format.MULTIPART:
            return Obj((Field("text", Prim("String")), Field("file", Prim("Binary"), optional=True)))
    return type_


def validate(type_: Type, fmt: Format) -> None:
    """Reject types weavecheck cannot generate or the format cannot represent, before generating anything."""
    if part := generable(type_):
        raise UnsupportedType(f"cannot generate {part} values (in {show(type_)})")
    needs_dw = (t.name for t in walk(type_) if isinstance(t, Prim) and t.name in TEXT_ONLY)
    if fmt is not Format.DW and (kind := next(needs_dw, None)):
        raise UnsupportedType(f"{fmt} cannot carry {kind} values; use application/dw")
    if fmt is Format.TEXT and not _string(type_):
        raise UnsupportedType("text/plain input needs String")
    if fmt is Format.BINARY and type_ != Prim("Binary"):
        raise UnsupportedType("application/octet-stream input needs Binary")
    if fmt is Format.NDJSON and not isinstance(type_, Arr):
        raise UnsupportedType("NDJSON input needs Array<T>, one item per line")
    if fmt in (Format.JAVA, Format.YAML) and any(
        f.repeated for t in walk(type_) if isinstance(t, Obj) for f in t.fields
    ):
        raise UnsupportedType(f"{fmt} cannot represent repeated keys")
    if fmt is Format.FORM and (
        not isinstance(type_, Obj)
        or any(not _scalar(f.type) for f in type_.fields)
        or (type_.rest is not None and not _scalar(type_.rest.type))
    ):
        raise UnsupportedType("URL-encoded input needs an object with scalar fields")
    if fmt is Format.MULTIPART:
        _multipart_fields(type_)
    if fmt is Format.XML:
        if not (isinstance(type_, Obj) and len(type_.fields) == 1 and not type_.fields[0].optional and not type_.rest):
            raise UnsupportedType(f"XML input needs one root element, as `{{root: ...}}`, not {show(type_)}")
        if type_.fields[0].repeated or isinstance(type_.fields[0].type, Arr):
            raise UnsupportedType(f"the XML root element cannot repeat: {show(type_)}")
        _check_xml(type_.fields[0].type)
    elif fmt is Format.CSV:
        if not (isinstance(type_, Arr) and isinstance(type_.item, Obj)):
            raise UnsupportedType(f"CSV input needs Array<{{column: ...}}>, not {show(type_)}")
        if type_.item.rest is not None:
            raise UnsupportedType("CSV columns must be named, not `_`")
        for f in type_.item.fields:
            if not _scalar(f.type) or f.repeated:
                raise UnsupportedType(f"CSV column {f.key!r} must be scalar, not {show(f.type)}")


def _string(type_: Type) -> bool:
    if isinstance(type_, Union):
        return all(_string(t) for t in type_.options)
    return (isinstance(type_, Prim) and type_.name == "String") or (
        isinstance(type_, Lit) and isinstance(type_.value, str)
    )


def _multipart_fields(type_: Type) -> None:
    if not isinstance(type_, Obj) or type_.rest:
        raise UnsupportedType("multipart input needs an object with named parts")
    if any(f.key == "parts" for f in type_.fields):
        if len(type_.fields) != 1:
            raise UnsupportedType("multipart input cannot mix the parts wrapper and named fields")
        parts = type_.fields[0]
        if parts.optional or parts.repeated or not isinstance(parts.type, Obj) or parts.type.rest:
            raise UnsupportedType("multipart parts must be an object with named parts")
        for field in parts.type.fields:
            match field.type:
                case Obj((Field("content", _, False, False),), None):
                    pass
                case _:
                    raise UnsupportedType(
                        "multipart parts need a content field, e.g. {parts: {file: {content: Binary}}}"
                    )
        type_ = parts.type
    for field in type_.fields:
        if not re.fullmatch(r"[ -~]+", field.key) or '"' in field.key or "\\" in field.key:
            raise UnsupportedType(f"invalid multipart field name {field.key!r}")


def _check_xml(type_: Type) -> None:
    for t in walk(type_):
        match t:
            case Arr(Arr()):
                raise UnsupportedType(f"XML cannot hold an array directly in an array: {show(t)}")
            case Obj(fields):
                if f := next((f for f in fields if f.repeated and isinstance(f.type, Arr)), None):
                    raise UnsupportedType(f"XML cannot repeat an array key: {f.key}")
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
    shortest = int(limits.lower[0]) if limits.lower else 0
    longest = int(limits.upper[0]) if limits.upper else None
    if limits.patterns:
        found: st.SearchStrategy[str] = st.from_regex(limits.patterns[0])
    else:
        found = st.text(_characters(fmt), min_size=shortest, max_size=longest if longest is not None else shortest + 12)
        if longest is None:
            found |= st.text(_characters(fmt), min_size=shortest + 50, max_size=shortest + 300)
    edges = [e for e in EDGE_TEXT if limits.violation(e) is None and _carried(e, fmt)]
    found = found | st.sampled_from(edges) if edges else found
    return found.filter(lambda text: limits.violation(text) is None and _carried(text, fmt))


def _limited_numbers(limits: Limits) -> st.SearchStrategy[Value]:
    """Numbers within `minimum`, `maximum`, their exclusive forms and `multipleOf`, plus the bounds themselves."""
    least = limits.lower[0] if limits.lower else None
    most = limits.upper[0] if limits.upper else None
    if limits.steps:
        step = Fraction(limits.steps[0])
        first = math.ceil(Fraction(least) / step) if least is not None else None
        last = math.floor(Fraction(most) / step) if most is not None else None
        exact = decimal.Context(prec=100_000)  # k * step without rounding
        found: st.SearchStrategy[Value] = st.integers(first, last).map(
            lambda k: _exact(exact.multiply(k, limits.steps[0]))
        )
    else:
        found = st.decimals(least, most, allow_nan=False, allow_infinity=False)
        first = math.ceil(least) if least is not None else None
        last = math.floor(most) if most is not None else None
        if first is None or last is None or first <= last:
            found |= st.integers(first, last)
    candidates = (*EDGE_NUMBERS, 0, 1, -1, *(_exact(b[0]) for b in (limits.lower, limits.upper) if b))
    edges = [n for n in candidates if limits.violation(n) is None]
    found = found | st.sampled_from(edges) if edges else found
    return found.filter(lambda n: limits.violation(n) is None)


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


def _iso(value: date | time) -> str:
    return value.isoformat().replace("+00:00", "Z")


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
            fewest = int(limits.lower[0]) if limits.lower else 0
            most = fewest if deep else int(limits.upper[0]) if limits.upper else max(fewest, 6)
            if most == 0:  # recursive types: no item strategy below the depth limit
                return st.just([])
            return st.lists(strategy(item, fmt, depth), min_size=fewest, max_size=most)
        case Obj(fields, rest):
            return _object(fields, rest, fmt, depth)
        case Union(options):
            if deep and (finite := [o for o in options if not _recursive(o, frozenset())]):
                options = tuple(finite)
            either: st.SearchStrategy[Value] = st.one_of(*(strategy(option, fmt, depth) for option in options))
            return either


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
        value = st.builds(Element.of, attributes, value)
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
    nested: st.SearchStrategy[Value] = st.recursive(
        scalars,
        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_keys(fmt), inner, max_size=3),
        max_leaves=8,
    )
    return nested
