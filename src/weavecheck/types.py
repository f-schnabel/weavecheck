"""DataWeave types as the engine describes them (`dw::core::Types`, see the `weavecheck::Describe` module), and
checking values against them."""

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from weavecheck.limits import KEYWORDS, NO_LIMITS, InvalidLimits, Limits
from weavecheck.values import Repeated, Value, is_number, occurrences, to_json


@dataclass(frozen=True)
class Prim:
    """`String`, `Number`, `Boolean`, `Null`, `Any`, `Object` (any object) or a type in `TAGGED`."""

    name: str
    limits: Limits = NO_LIMITS  # Number, String: e.g. `Number {minimum: 0}`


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
    limits: Limits = NO_LIMITS  # `minItems`, `maxItems`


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
    "Binary": re.compile(r".*", re.DOTALL),  # JSON output: raw bytes as text (invalid UTF-8 replaced), not base64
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
    if metadata := description.get("metadata"):
        type_ = _limited(type_, metadata)
    if name := description.get("name"):
        named.setdefault(name, type_)
    return type_


def _limited(type_: Type, metadata: dict[str, Any]) -> Type:
    kind = "Array" if isinstance(type_, Arr) else type_.name if isinstance(type_, Prim) else ""
    keywords = tuple((k, metadata[k]) for k in KEYWORDS.get(kind, ()) if k in metadata)
    if not keywords or not isinstance(type_, Prim | Arr):
        return type_
    try:
        limits = Limits.of(keywords)
    except InvalidLimits as error:
        return Opaque(f"{show(type_)} {Limits(keywords)} ({error})")
    return Arr(type_.item, limits) if isinstance(type_, Arr) else Prim(type_.name, limits)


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
    return _either(*combined)


def _both(a: Type, b: Type) -> Type | None:
    """The intersection of two non-union types, None if no value has both."""
    if isinstance(a, Opaque | Ref | Union) or isinstance(b, Opaque | Ref | Union):
        raise _Unsupported
    if a == b or b == Prim("Any") or (b == Prim("Object") and isinstance(a, Obj)):
        return a
    if a == Prim("Any") or (a == Prim("Object") and isinstance(b, Obj)):
        return b
    match a, b:
        case Prim(x, la), Prim(y, lb) if x == y:
            limits = _both_limits(la, lb)
            return None if limits is None else Prim(x, limits)
        case Obj(), Obj():
            return _merged(a, b)
        case Arr(x, la), Arr(y, lb):
            item = _intersection([x, y])
            limits = _both_limits(la, lb)
            empty = isinstance(item, Opaque) and item.name == "empty intersection"
            return None if empty or limits is None else Arr(item, limits)
        case (Lit(value), Prim(name)) | (Prim(name), Lit(value)):
            return Lit(value) if _literal_kind(value) == name else None
        case _:
            return None


def _both_limits(a: Limits, b: Limits) -> Limits | None:
    try:
        return a & b
    except InvalidLimits:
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
        fields[key] = Field(
            f.key,
            _either(seen.type, f.type),
            seen.optional and f.optional,
            seen.repeated or f.repeated,
            f.namespace,
            seen.attributes + tuple(x for x in f.attributes if x not in seen.attributes),
        )
    rest = a.rest or b.rest
    if a.rest is not None and b.rest is not None:
        rest = Field("_", _either(a.rest.type, b.rest.type), a.rest.optional and b.rest.optional)
    return Obj(tuple(fields.values()), rest)


def _either(*types: Type) -> Type:
    """The union of `types`, flat and without duplicates."""
    options = tuple(dict.fromkeys(o for t in types for o in (t.options if isinstance(t, Union) else (t,))))
    return options[0] if len(options) == 1 else Union(options)


def show(type_: Type) -> str:
    match type_:
        case Prim(name, limits):
            return f"{name} {limits}" if limits else name
        case Opaque(name) | Ref(name):
            return name
        case Lit(value):
            return json.dumps(value)
        case Arr(item, limits):
            return f"Array<{show(item)}>" + (f" {limits}" if limits else "")
        case Obj(fields, rest):
            parts = [_show_field(f) for f in fields + ((rest,) if rest is not None else ())]
            return "{" + ", ".join(parts) + "}"
        case Union(options):
            return " | ".join(show(option) for option in options)


def _show_field(f: Field) -> str:
    attributes = f" @({', '.join(_show_field(a) for a in f.attributes)})" if f.attributes else ""
    return f"{f.key}{attributes}{'?' if f.optional else ''}{'*' if f.repeated else ''}: {show(f.type)}"


def walk(type_: Type, seen: set[int] | None = None) -> Iterator[Type]:
    """`type_` and the types in it (fields, attributes, items, options), each recursive reference followed once."""
    seen = set() if seen is None else seen
    if isinstance(type_, Ref):
        if id(type_) not in seen:
            seen.add(id(type_))
            yield from walk(type_.resolved(), seen)
        return
    yield type_
    match type_:
        case Arr(item):
            yield from walk(item, seen)
        case Obj(fields, rest):
            for f in fields + ((rest,) if rest else ()):
                for t in (f.type, *(a.type for a in f.attributes)):
                    yield from walk(t, seen)
        case Union(options):
            for option in options:
                yield from walk(option, seen)
        case _:
            pass


def generable(type_: Type) -> str | None:
    """The part of `type_` weavecheck cannot generate values for, or None."""
    return next((t.name for t in walk(type_) if isinstance(t, Opaque)), None)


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
            ok = is_number(value)
        case Prim("Boolean"):
            ok = isinstance(value, bool)
        case Prim("Null"):
            ok = value is None
        case Prim("Object"):
            ok = isinstance(value, dict)
        case Prim("Range"):
            ok = isinstance(value, list) and all(is_number(v) for v in value)
        case Prim(name):
            ok = isinstance(value, str) and TAGGED[name].fullmatch(value) is not None
        case Lit(literal):
            ok = is_number(value) and is_number(literal) and Decimal(str(value)) == Decimal(str(literal))
            ok = ok or (value == literal and type(value) is type(literal))
        case Arr(item, limits):
            if not isinstance(value, list) or isinstance(value, Repeated) or limits.violation(value):
                return _expected(path, type_, value)
            return next((m for i, v in enumerate(value) if (m := mismatch(v, item, f"{path}[{i}]"))), None)
        case Obj(fields, rest):
            if not isinstance(value, dict):
                return _expected(path, type_, value)
            return _object_mismatch(value, fields, rest, path)
        case Union(options):
            ok = any(mismatch(value, option, path) is None for option in options)
    if ok and isinstance(type_, Prim) and type_.limits:
        ok = type_.limits.violation(value) is None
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
        for i, item in enumerate(occurrences(found)):
            at = f"{path}.{f.key}" + (f"({i})" if isinstance(found, Repeated) else "")
            if reason := mismatch(item, f.type, at):
                return reason
    if rest is not None:
        declared = {f.key for f in fields}
        others = [key for key in value if key not in declared]
        if not others and not rest.optional:
            return f"{path}: needs a key besides {sorted(declared)}" if declared else f"{path}: needs a key"
        for key in others:
            for item in occurrences(value[key]):
                if reason := mismatch(item, rest.type, f"{path}.{key}"):
                    return reason
    return None


def _expected(path: str, type_: Type, value: Value) -> str:
    try:
        shown = to_json(value)
    except TypeError:
        shown = repr(value)
    return f"{path}: expected {show(type_)}, got {shown if len(shown) <= 80 else shown[:77] + '...'}"
