"""Input formats: which values each MIME type can carry, how to generate them and how to write them."""

import csv
import io
import json
from datetime import UTC
from enum import StrEnum
from xml.sax.saxutils import escape

from hypothesis import strategies as st

from weavecheck.types import Arr, Lit, Obj, Opaque, Prim, Temporal, Type, Union, Value, generable, show


class Format(StrEnum):
    JSON = "application/json"
    XML = "application/xml"
    CSV = "application/csv"
    DW = "application/dw"  # DataWeave literals: function arguments, with real dates and times


EXTENSIONS = {Format.JSON: "json", Format.XML: "xml", Format.CSV: "csv", Format.DW: "dwl"}


class UnsupportedType(ValueError):
    pass


def validate(type_: Type, fmt: Format) -> None:
    """Reject types weavecheck cannot generate or the format cannot represent, before generating anything."""
    if part := generable(type_):
        raise UnsupportedType(f"cannot generate {part} values (in {show(type_)})")
    if fmt is Format.XML:
        if not (isinstance(type_, Obj) and len(type_.fields) == 1 and not type_.fields[0].optional):
            raise UnsupportedType(f"XML input needs one root element, as `{{root: ...}}`, not {show(type_)}")
        _check_xml(type_.fields[0].type, top=True)
    elif fmt is Format.CSV:
        if not (isinstance(type_, Arr) and isinstance(type_.item, Obj)):
            raise UnsupportedType(f"CSV input needs Array<{{column: ...}}>, not {show(type_)}")
        for field in type_.item.fields:
            if not _scalar(field.type):
                raise UnsupportedType(f"CSV column {field.key!r} must be scalar, not {show(field.type)}")


def _check_xml(type_: Type, *, top: bool = False) -> None:
    match type_:
        case Arr(Arr()):
            raise UnsupportedType(f"XML cannot hold an array directly in an array: {show(type_)}")
        case Arr(item):
            if top:
                raise UnsupportedType(f"the XML root element cannot repeat: {show(type_)}")
            _check_xml(item)
        case Obj(fields):
            for field in fields:
                _check_xml(field.type)
        case Union(options):
            for option in options:
                _check_xml(option, top=top)
        case _:
            pass


def _scalar(type_: Type) -> bool:
    match type_:
        case Prim(name):
            return name not in ("Object", "Any")
        case Lit():
            return True
        case Union(options):
            return all(_scalar(option) for option in options)
        case _:
            return False


def _text(fmt: Format) -> st.SearchStrategy[str]:
    if fmt is Format.XML:  # XML 1.0 cannot carry control characters other than tab/newline
        characters = st.characters(exclude_categories=("Cs", "Cn", "Cc")) | st.sampled_from("\t\n")
    else:
        characters = st.characters(exclude_categories=("Cs", "Cn"))
    return st.text(characters, max_size=12)


def _keys(fmt: Format) -> st.SearchStrategy[str]:
    return st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True) if fmt is Format.XML else st.text(max_size=6)


NUMBERS: st.SearchStrategy[Value] = st.integers() | st.floats(allow_nan=False, allow_infinity=False)
TEMPORAL: dict[str, st.SearchStrategy[Value]] = {
    "Date": st.dates().map(lambda d: Temporal(d.isoformat())),
    "DateTime": st.datetimes(timezones=st.just(UTC)).map(lambda d: Temporal(d.isoformat().replace("+00:00", "Z"))),
    "LocalDateTime": st.datetimes().map(lambda d: Temporal(d.isoformat())),
    "Time": st.times(timezones=st.just(UTC)).map(lambda t: Temporal(t.isoformat().replace("+00:00", "Z"))),
    "LocalTime": st.times().map(lambda t: Temporal(t.isoformat())),
}


def strategy(type_: Type, fmt: Format) -> st.SearchStrategy[Value]:
    """Values of `type_` that `fmt` can carry."""
    match type_:
        case Prim("String"):
            return _text(fmt)
        case Prim("Number"):
            return NUMBERS
        case Prim("Boolean"):
            return st.booleans()
        case Prim("Null"):
            return st.none()
        case Prim("Any"):
            return _any(fmt)
        case Prim("Object"):
            return st.dictionaries(_keys(fmt), _any(fmt), max_size=4)
        case Prim(name):
            return TEMPORAL[name]
        case Opaque(name):
            raise UnsupportedType(f"cannot generate {name} values")
        case Lit(value):
            return st.just(value)
        case Arr(item):
            return st.lists(strategy(item, fmt), max_size=6)
        case Obj(fields):
            required = {f.key: strategy(f.type, fmt) for f in fields if not f.optional}
            optional = {f.key: strategy(f.type, fmt) for f in fields if f.optional}
            order = [f.key for f in fields]
            return st.fixed_dictionaries(required, optional=optional).map(
                lambda d: {key: d[key] for key in order if key in d}
            )
        case Union(options):
            return st.one_of(*(strategy(option, fmt) for option in options))


def _any(fmt: Format) -> st.SearchStrategy[Value]:
    if fmt is Format.XML:  # no arrays in arrays, and no way to tell an array of one from its item
        return st.recursive(_text(fmt), lambda inner: st.dictionaries(_keys(fmt), inner, max_size=3), max_leaves=8)
    scalars = st.none() | st.booleans() | NUMBERS | _text(fmt)
    return st.recursive(
        scalars,
        lambda inner: st.lists(inner, max_size=3) | st.dictionaries(_keys(fmt), inner, max_size=3),
        max_leaves=8,
    )


def encode(value: Value, type_: Type, fmt: Format) -> bytes:
    match fmt:
        case Format.JSON:
            return json.dumps(value, ensure_ascii=False).encode()
        case Format.DW:
            return dw_literal(value).encode()
        case Format.XML:
            assert isinstance(value, dict) and len(value) == 1
            [(root, content)] = value.items()
            return ('<?xml version="1.0" encoding="UTF-8"?>\n' + _element(root, content)).encode()
        case Format.CSV:
            assert isinstance(type_, Arr) and isinstance(type_.item, Obj) and isinstance(value, list)
            columns = [field.key for field in type_.item.fields]
            out = io.StringIO()
            writer = csv.writer(out, lineterminator="\n")
            writer.writerow(columns)
            for row in value:
                assert isinstance(row, dict)
                writer.writerow([_scalar_text(row.get(column)) for column in columns])
            return out.getvalue().encode()


def dw_literal(value: Value) -> str:
    match value:
        case None:
            return "null"
        case bool():
            return str(value).lower()
        case int() | float():
            return repr(value)
        case Temporal():
            return f"|{value}|"
        case str():
            return _dw_string(value)
        case list():
            return "[" + ", ".join(dw_literal(item) for item in value) + "]"
        case dict():
            return "{" + ", ".join(f"{_dw_string(k)}: {dw_literal(v)}" for k, v in value.items()) + "}"


def _dw_string(text: str) -> str:
    return json.dumps(text, ensure_ascii=False).replace("$", "\\$")  # `$` starts interpolation in DataWeave strings


def _element(name: str, value: Value) -> str:
    if isinstance(value, list):
        return "".join(_element(name, item) for item in value)
    if value is None:
        return f"<{name}/>"
    if isinstance(value, dict):
        return f"<{name}>{''.join(_element(key, child) for key, child in value.items())}</{name}>"
    return f"<{name}>{escape(_scalar_text(value))}</{name}>"


def _scalar_text(value: Value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value).lower()
    return str(value)
