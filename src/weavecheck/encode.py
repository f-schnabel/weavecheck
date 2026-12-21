"""Writing generated values: as the engine reads them and as people read them, per input format."""

import csv
import io
from decimal import Decimal
from xml.sax.saxutils import escape, quoteattr

from weavecheck.formats import Format
from weavecheck.types import Arr, Obj, Type
from weavecheck.values import Element, QName, Tagged, Value, occurrences, to_json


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
            return dw_literal(value.value)
        case list():
            return "[" + ", ".join(dw_literal(item) for item in value) + "]"
        case dict():
            entries = []
            for key, found in value.items():
                for item in occurrences(found):
                    attributes = ""
                    if isinstance(item, Element) and item.attributes:
                        inner = ", ".join(f"{_dw_string(k)}: {dw_literal(v)}" for k, v in item.attributes.items())
                        attributes = f" @({inner})"
                    entries.append(f"{_dw_string(key)}{attributes}: {dw_literal(item)}")
            return "{" + ", ".join(entries) + "}"


def _dw_string(text: str) -> str:
    return to_json(text).replace("$", "\\$")  # `$` starts interpolation in DataWeave strings


def _element(name: str, value: Value, prefixes: dict[str, str] | None = None) -> str:
    prefixes = {} if prefixes is None else prefixes
    given: dict[str, Value] = {}
    if isinstance(value, Element):
        given, value = value.attributes, value.value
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
        children = "".join(_element(key, item, prefixes) for key, found in value.items() for item in occurrences(found))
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
