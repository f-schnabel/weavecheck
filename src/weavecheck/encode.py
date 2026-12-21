"""Writing generated values: as the engine reads them and as people read them, per input format."""

import base64
import csv
import io
import re
from decimal import Decimal
from urllib.parse import urlencode
from xml.sax.saxutils import escape, quoteattr

from weavecheck.formats import Format
from weavecheck.types import Arr, Obj, Type
from weavecheck.values import Element, QName, Tagged, Value, occurrences, to_json


def encode(value: Value, type_: Type, fmt: Format, properties: tuple[tuple[str, str], ...] = ()) -> bytes:
    """The input bytes sent to the engine and saved for reproduction."""
    match fmt:
        case Format.JSON | Format.JAVA:  # the worker converts Java inputs to native objects
            return to_json(value).encode()
        case Format.TEXT:
            assert isinstance(value, str)
            return value.encode()
        case Format.BINARY:
            assert isinstance(value, Tagged) and value.kind == "Binary"
            return base64.b64decode(value.text)
        case Format.YAML:
            # YAML flow style. Escape additional YAML control characters and line breaks inside strings.
            flow = re.sub(r"[\x7f-\x9f\u2028\u2029\ufeff\ufffe\uffff]", lambda m: f"\\u{ord(m[0]):04x}", to_json(value))
            return f"---\n{flow}\n".encode()
        case Format.NDJSON:
            assert isinstance(value, list)
            return b"".join(to_json(item).encode() + b"\n" for item in value)
        case Format.FORM:
            assert isinstance(value, dict)
            pairs = [(k, _scalar_text(v)) for k, found in value.items() for v in occurrences(found)]
            return urlencode(pairs).encode()
        case Format.MULTIPART:
            assert isinstance(value, dict)
            return _multipart(value, dict(properties).get("boundary", "weavecheck"))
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


def _multipart(value: dict[str, Value], boundary: str) -> bytes:
    """Accept named fields or DataWeave's {parts: {name: {content: ...}}} representation."""
    wrapped = value.keys() == {"parts"}
    fields = value["parts"] if wrapped else value
    assert isinstance(fields, dict)
    delimiter = b"--" + boundary.encode()
    out = bytearray()
    for name, found in fields.items():
        for item in occurrences(found):
            if wrapped:
                assert isinstance(item, dict)
                item = item["content"]
            out.extend(delimiter + b"\r\n")
            out.extend(f'Content-Disposition: form-data; name="{name}"\r\n'.encode())
            if isinstance(item, Tagged) and item.kind == "Binary":
                mime, body = "application/octet-stream", base64.b64decode(item.text)
            elif isinstance(item, str):
                mime, body = "text/plain; charset=UTF-8", item.encode()
            else:
                mime, body = "application/json", to_json(item).encode()
            out.extend(f"Content-Type: {mime}\r\n".encode())
            # Keep boundary-like lines and raw control bytes out of the envelope and failure reports.
            if (
                delimiter in body
                or mime == "application/octet-stream"
                or re.search(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]", body)
            ):
                out.extend(b"Content-Transfer-Encoding: base64\r\n")
                body = base64.b64encode(body)
            out.extend(b"\r\n" + body + b"\r\n")
    return bytes(out) + delimiter + b"--\r\n"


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
