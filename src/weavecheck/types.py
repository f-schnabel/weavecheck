"""DataWeave types as the engine describes them (`dw::core::Types`, see `dwl.DESCRIBE`), the values weavecheck
generates for them, and checking values against types."""

import json
import re
import sys
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

type Value = bool | int | float | Decimal | str | Tagged | Element | Repeated | list[Value] | dict[str, Value] | None


@dataclass(frozen=True)
class Tagged:
    """A value JSON has no type for: a temporal, period or time zone (ISO text), a binary (base64 text) or a range
    (`[from, to]`). Written as text where a format has no such type, as a DataWeave value elsewhere."""

    kind: str
    value: str | tuple[int, int]

    @property
    def text(self) -> str:
        return f"{self.value[0]} to {self.value[1]}" if isinstance(self.value, tuple) else self.value


class Element(dict[str, Value]):
    """A value with XML attributes: `{"attributes": {...}, "value": ...}`."""


class Repeated(list[Value]):
    """The values of a key that occurs several times in one object (`key*:` in a type, repeated XML elements)."""


class QName(str):
    """An object key with an XML namespace."""

    __slots__ = ("namespace",)
    namespace: str | None

    def __new__(cls, name: str, namespace: str | None = None) -> QName:
        key = super().__new__(cls, name)
        key.namespace = namespace
        return key


@dataclass(frozen=True)
class Prim:
    """`String`, `Number`, `Boolean`, `Null`, `Any`, `Object` (any object) or a type in `TAGGED`."""

    name: str


@dataclass(frozen=True)
class Opaque:
    """A type weavecheck cannot generate (functions, type parameters, regexes...); checks accept any value."""

    name: str


@dataclass(frozen=True)
class Lit:
    value: str | int | float | bool


@dataclass(frozen=True)
class Arr:
    item: Type


@dataclass(frozen=True)
class Field:
    key: str
    type: Type
    optional: bool = False
    repeated: bool = False  # `key*:`
    namespace: str | None = None
    attributes: tuple[Field, ...] = ()  # `key @(name: Type)`


@dataclass(frozen=True)
class Obj:
    fields: tuple[Field, ...]
    rest: Field | None = None  # `_: Type` (at least one other key) or `_?: Type`: other keys, with these values


@dataclass(frozen=True)
class Union:
    options: tuple[Type, ...]


@dataclass(eq=False)
class Ref:
    """A recursive reference to the named type `target` (resolved once the whole type is read)."""

    name: str
    target: Type | None = field(default=None, repr=False)

    def resolved(self) -> Type:
        assert self.target is not None, f"unresolved type reference {self.name}"
        return self.target


type Type = Prim | Opaque | Lit | Arr | Obj | Union | Ref

TEMPORAL = {
    "Date": r"[+-]?\d{4,}-\d{2}-\d{2}",
    "DateTime": r"[+-]?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2}(:\d{2})?)(\[[^\]]+\])?",
    "LocalDateTime": r"[+-]?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?",
    "Time": r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2}(:\d{2})?)",
    "LocalTime": r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?",
}
TAGGED = {
    **{name: re.compile(pattern) for name, pattern in TEMPORAL.items()},
    "Period": re.compile(r"-?P(?=.)(-?\d+Y)?(-?\d+M)?(-?\d+W)?(-?\d+D)?(T(?=.)(-?\d+H)?(-?\d+M)?(-?\d+(\.\d+)?S)?)?"),
    "TimeZone": re.compile(r"Z|[+-]\d{2}:\d{2}|[A-Za-z_]+(/[A-Za-z0-9_+-]+)*"),
    "Binary": re.compile(r".*", re.S),  # JSON output: raw bytes as text (invalid UTF-8 replaced), not base64
}
SIMPLE = {"String", "Number", "Boolean", "Null", "Any", "Range", *TAGGED}
ALIASES = {"Uri": "String", "Key": "String"}  # read and written as strings


def from_description(description: dict[str, Any]) -> Type:
    """The type of a `weavecheckDescribe` result."""
    named: dict[str, Type] = {}
    refs: list[Ref] = []
    type_ = _read(description, named, refs)
    for ref in refs:
        ref.target = named.get(ref.name, Opaque(f"type {ref.name}"))
    return type_


def _read(description: dict[str, Any], named: dict[str, Type], refs: list[Ref]) -> Type:
    kind = description["kind"]
    match kind:
        case "Ref":
            ref = Ref(description["name"])
            refs.append(ref)
            return ref
        case "Literal":
            type_: Type = Lit(description["value"])
        case "Union":
            type_ = Union(tuple(_read(option, named, refs) for option in description["options"]))
        case "Intersection":
            type_ = _intersection([_read(option, named, refs) for option in description["options"]])
        case "Array":
            type_ = Arr(_read(description["item"], named, refs))
        case "Object":
            fields = []
            rest: Field | None = None
            for f in description["fields"]:
                value = _read(f["type"], named, refs)
                if f["key"] == "_" and f.get("namespace") is None:  # `{_: T}`: any key
                    rest = Field("_", value, f["optional"])
                    continue
                attributes = tuple(
                    Field(a["key"], _read(a["type"], named, refs), a["optional"]) for a in f.get("attributes", ())
                )
                fields.append(
                    Field(f["key"], value, f["optional"], f.get("repeated", False), f.get("namespace"), attributes)
                )
            type_ = Obj(tuple(fields), rest) if fields or rest is not None else Prim("Object")
        case _ if kind in SIMPLE:
            type_ = Prim(kind)
        case _ if kind in ALIASES:
            type_ = Prim(ALIASES[kind])
        case _:
            type_ = Opaque(kind)
    if name := description.get("name"):
        named.setdefault(name, type_)
    return type_


class _Unsupported(Exception):
    pass


def _intersection(options: list[Type]) -> Type:
    """`A & B & ...` as DataWeave's runtime checks it: unions distribute, `Any` and `Object` add nothing, objects
    merge (a key on both sides takes either type, required if either requires it); no values: `Opaque`."""
    combined: list[Type] = [Prim("Any")]
    for option in options:
        alternatives = option.options if isinstance(option, Union) else (option,)
        try:
            found = [both for c in combined for a in alternatives if (both := _both(c, a)) is not None]
        except _Unsupported:
            return Opaque("intersection")
        combined = list(dict.fromkeys(found))
    if not combined:
        return Opaque("empty intersection")
    return combined[0] if len(combined) == 1 else Union(tuple(combined))


def _both(a: Type, b: Type) -> Type | None:
    """The intersection of two non-union types, None if no value has both."""
    if isinstance(a, Opaque | Ref | Union) or isinstance(b, Opaque | Ref | Union):
        raise _Unsupported
    if a == b or b == Prim("Any") or (b == Prim("Object") and isinstance(a, Obj)):
        return a
    if a == Prim("Any") or (a == Prim("Object") and isinstance(b, Obj)):
        return b
    match a, b:
        case Obj(), Obj():
            return _merged(a, b)
        case Arr(x), Arr(y):
            item = _intersection([x, y])
            return None if isinstance(item, Opaque) and item.name == "empty intersection" else Arr(item)
        case (Lit(value), Prim(name)) | (Prim(name), Lit(value)):
            return Lit(value) if _literal_kind(value) == name else None
    return None


def _literal_kind(value: object) -> str:
    return "Boolean" if isinstance(value, bool) else "Number" if isinstance(value, int | float) else "String"


def _merged(a: Obj, b: Obj) -> Obj:
    fields: dict[tuple[str, str | None], Field] = {}
    for f in a.fields + b.fields:
        key = (f.key, f.namespace)
        if (seen := fields.get(key)) is None:
            fields[key] = f
            continue
        types = tuple(dict.fromkeys((*_options(seen.type), *_options(f.type))))
        fields[key] = Field(
            f.key,
            types[0] if len(types) == 1 else Union(types),
            seen.optional and f.optional,
            seen.repeated or f.repeated,
            f.namespace,
            seen.attributes + tuple(x for x in f.attributes if x not in seen.attributes),
        )
    rest = a.rest or b.rest
    if a.rest is not None and b.rest is not None:
        types = tuple(dict.fromkeys((*_options(a.rest.type), *_options(b.rest.type))))
        rest = Field("_", types[0] if len(types) == 1 else Union(types), a.rest.optional and b.rest.optional)
    return Obj(tuple(fields.values()), rest)


def _options(type_: Type) -> tuple[Type, ...]:
    return type_.options if isinstance(type_, Union) else (type_,)


def show(type_: Type) -> str:
    match type_:
        case Prim(name) | Opaque(name) | Ref(name):
            return name
        case Lit(value):
            return json.dumps(value)
        case Arr(item):
            return f"Array<{show(item)}>"
        case Obj(fields, rest):
            parts = [_show_field(f) for f in fields + ((rest,) if rest is not None else ())]
            return "{" + ", ".join(parts) + "}"
        case Union(options):
            return " | ".join(show(option) for option in options)


def _show_field(f: Field) -> str:
    attributes = f" @({', '.join(_show_field(a) for a in f.attributes)})" if f.attributes else ""
    return f"{f.key}{attributes}{'?' if f.optional else ''}{'*' if f.repeated else ''}: {show(f.type)}"


def generable(type_: Type, seen: frozenset[int] = frozenset()) -> str | None:
    """The part of `type_` weavecheck cannot generate values for, or None."""
    match type_:
        case Opaque(name):
            return name
        case Ref():
            return None if id(type_) in seen else generable(type_.resolved(), seen | {id(type_)})
        case Arr(item):
            return generable(item, seen)
        case Obj(fields, rest):
            types = [t for f in fields for t in (f.type, *(a.type for a in f.attributes))]
            types += [rest.type] if rest is not None else []
            return next((found for t in types if (found := generable(t, seen))), None)
        case Union(options):
            return next((found for option in options if (found := generable(option, seen))), None)
        case _:
            return None


sys.set_int_max_str_digits(0)  # DataWeave numbers are unbounded: read every JSON integer


def read_json(text: str | bytes) -> Value:
    """JSON as DataWeave writes it: exact decimals, repeated keys kept (as `Repeated`), and no NaN or Infinity
    (DataWeave can write them, but they are not JSON)."""

    def pairs(items: list[tuple[str, Value]]) -> dict[str, Value]:
        out: dict[str, Value] = {}
        for key, value in items:
            if key not in out:
                out[key] = value
            elif isinstance(previous := out[key], Repeated):
                previous.append(value)
            else:
                out[key] = Repeated([previous, value])
        return out

    def constant(name: str) -> Value:
        raise ValueError(f"{name} is not a JSON number")

    return json.loads(text, parse_float=Decimal, object_pairs_hook=pairs, parse_constant=constant)


def mismatch(value: Value, type_: Type, path: str = "$") -> str | None:
    """Why `value` (as `read_json` reads it) does not conform to `type_`, or None. Tagged values are text; objects
    are open (keys beyond the declared ones are allowed); attributes are not checked (JSON has none)."""
    match type_:
        case Prim("Any") | Opaque():
            return None
        case Ref():
            return mismatch(value, type_.resolved(), path)
        case Prim("String"):
            ok = isinstance(value, str)
        case Prim("Number"):
            ok = _number(value)
        case Prim("Boolean"):
            ok = isinstance(value, bool)
        case Prim("Null"):
            ok = value is None
        case Prim("Object"):
            ok = isinstance(value, dict)
        case Prim("Range"):
            ok = isinstance(value, list) and all(_number(v) for v in value)
        case Prim(name):
            ok = isinstance(value, str) and TAGGED[name].fullmatch(value) is not None
        case Lit(literal):
            ok = _number(value) and _number(literal) and Decimal(str(value)) == Decimal(str(literal))
            ok = ok or (value == literal and type(value) is type(literal))
        case Arr(item):
            if not isinstance(value, list) or isinstance(value, Repeated):
                return _expected(path, type_, value)
            return next((m for i, v in enumerate(value) if (m := mismatch(v, item, f"{path}[{i}]"))), None)
        case Obj(fields, rest):
            if not isinstance(value, dict):
                return _expected(path, type_, value)
            return _object_mismatch(value, fields, rest, path)
        case Union(options):
            ok = any(mismatch(value, option, path) is None for option in options)
    return None if ok else _expected(path, type_, value)


def _object_mismatch(value: dict[str, Value], fields: tuple[Field, ...], rest: Field | None, path: str) -> str | None:
    for f in fields:
        if f.key not in value:
            if not f.optional:
                return f"{path}: missing key {f.key!r}"
            continue
        found = value[f.key]
        if isinstance(found, Repeated) and not f.repeated:
            return f"{path}: key {f.key!r} occurs {len(found)} times"
        for i, item in enumerate(found if isinstance(found, Repeated) else [found]):
            at = f"{path}.{f.key}" + (f"({i})" if isinstance(found, Repeated) else "")
            if reason := mismatch(item, f.type, at):
                return reason
    if rest is not None:
        declared = {f.key for f in fields}
        others = [key for key in value if key not in declared]
        if not others and not rest.optional:
            return f"{path}: needs a key besides {sorted(declared)}" if declared else f"{path}: needs a key"
        for key in others:
            found = value[key]
            for item in found if isinstance(found, Repeated) else [found]:
                if reason := mismatch(item, rest.type, f"{path}.{key}"):
                    return reason
    return None


def _number(value: object) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


def to_json(value: Value, *, tagged: bool = False) -> str:
    """JSON text of `value`. Repeated keys are written repeatedly (DataWeave reads them back so). `tagged` keeps
    what JSON cannot say, for `dwl.DECODE`: objects become `{"$wc": "Obj", pairs: [{k, a, v}]}` (so attributes fit and
    no generated key is mistaken for a tag), and tagged values `{"$wc": kind, v}`."""
    match value:
        case None:
            return "null"
        case bool():
            return "true" if value else "false"
        case int() | Decimal():
            return str(value)
        case float():
            return repr(value)
        case str():
            return json.dumps(value, ensure_ascii=False)
        case Tagged(kind, inner):
            if not tagged:
                return json.dumps(value.text)
            body = f'"from": {inner[0]}, "to": {inner[1]}' if isinstance(inner, tuple) else f'"v": {json.dumps(inner)}'
            return f'{{"$wc": "{kind}", {body}}}'
        case Element():
            return to_json(value["value"], tagged=tagged)
        case list():
            return "[" + ", ".join(to_json(item, tagged=tagged) for item in value) + "]"
        case dict():
            entries = [(key, item) for key, found in value.items() for item in _occurrences(found)]
            if not tagged:
                return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {to_json(v)}" for k, v in entries) + "}"
            pairs = []
            for key, item in entries:
                attributes = item["attributes"] if isinstance(item, Element) else {}
                pairs.append(
                    f'{{"k": {json.dumps(key, ensure_ascii=False)}, "a": {to_json(dict(attributes), tagged=True)}, '
                    f'"v": {to_json(item, tagged=True)}}}'
                )
            return '{"$wc": "Obj", "pairs": [' + ", ".join(pairs) + "]}"


def _occurrences(found: Value) -> list[Value]:
    return list(found) if isinstance(found, Repeated) else [found]


def plain(value: Value) -> Any:
    """`value` as plain JSON data, for saving counterexamples: tagged values as text, attributes kept."""
    match value:
        case Tagged():
            return value.text
        case Decimal():
            return json.loads(str(value)) if value.is_finite() and abs(value) < Decimal("1e300") else str(value)
        case Element():
            return {"attributes": plain(dict(value["attributes"])), "value": plain(value["value"])}
        case list():
            return [plain(item) for item in value]
        case dict():
            return {key: plain(item) for key, item in value.items()}
        case _:
            return value


def _expected(path: str, type_: Type, value: Value) -> str:
    try:
        shown = to_json(value)
    except TypeError:
        shown = repr(value)
    return f"{path}: expected {show(type_)}, got {shown if len(shown) <= 80 else shown[:77] + '...'}"
