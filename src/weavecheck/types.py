"""DataWeave types as the engine describes them (`dw::core::Types`, see `introspect.py`), and checking values."""

import json
import re
from dataclasses import dataclass
from typing import Any

type Value = bool | int | float | str | list[Value] | dict[str, Value] | None


class Temporal(str):
    """A date or time in ISO form: written as `|...|` in DataWeave literals, as a string elsewhere."""

    __slots__ = ()


@dataclass(frozen=True)
class Prim:
    """`String`, `Number`, `Boolean`, `Null`, `Any`, `Object` (any object) or a temporal type."""

    name: str


@dataclass(frozen=True)
class Opaque:
    """A type weavecheck cannot generate (functions, type parameters, binaries...); checks accept any value."""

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


@dataclass(frozen=True)
class Obj:
    fields: tuple[Field, ...]


@dataclass(frozen=True)
class Union:
    options: tuple[Type, ...]


type Type = Prim | Opaque | Lit | Arr | Obj | Union

SIMPLE = ("String", "Number", "Boolean", "Null", "Any", "Date", "DateTime", "LocalDateTime", "Time", "LocalTime")


def from_description(description: dict[str, Any]) -> Type:
    """The type of a `weavecheckDescribe` result."""
    kind = description["kind"]
    match kind:
        case "Literal":
            return Lit(description["value"])
        case "Union":
            return Union(tuple(from_description(option) for option in description["options"]))
        case "Intersection":
            options = [from_description(option) for option in description["options"]]
            if all(isinstance(option, Obj) for option in options):
                return Obj(tuple(field for option in options for field in option.fields))  # type: ignore[union-attr]
            return Opaque("intersection")
        case "Array":
            return Arr(from_description(description["item"]))
        case "Object":
            fields = description["fields"]
            if not fields:
                return Prim("Object")
            return Obj(tuple(Field(f["key"], from_description(f["type"]), f["optional"]) for f in fields))
        case _ if kind in SIMPLE:
            return Prim(kind)
        case _:
            return Opaque(kind)


def show(type_: Type) -> str:
    match type_:
        case Prim(name) | Opaque(name):
            return name
        case Lit(value):
            return json.dumps(value)
        case Arr(item):
            return f"Array<{show(item)}>"
        case Obj(fields):
            return "{" + ", ".join(f"{f.key}{'?' if f.optional else ''}: {show(f.type)}" for f in fields) + "}"
        case Union(options):
            return " | ".join(show(option) for option in options)


def generable(type_: Type) -> str | None:
    """The part of `type_` weavecheck cannot generate values for, or None."""
    match type_:
        case Opaque(name):
            return name
        case Arr(item):
            return generable(item)
        case Obj(fields):
            return next((found for f in fields if (found := generable(f.type))), None)
        case Union(options):
            return next((found for option in options if (found := generable(option))), None)
        case _:
            return None


TEMPORAL = {
    "Date": re.compile(r"-?\d{4,}-\d{2}-\d{2}"),
    "DateTime": re.compile(r"-?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})(\[[^\]]+\])?"),
    "LocalDateTime": re.compile(r"-?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?"),
    "Time": re.compile(r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})"),
    "LocalTime": re.compile(r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?"),
}


def mismatch(value: Value, type_: Type, path: str = "$") -> str | None:
    """Why `value` (as read from JSON) does not conform to `type_`, or None. Temporal values are ISO strings.
    Objects are open: keys beyond the declared ones are allowed."""
    match type_:
        case Prim("Any") | Opaque():
            return None
        case Prim("String"):
            ok = isinstance(value, str)
        case Prim("Number"):
            ok = isinstance(value, int | float) and not isinstance(value, bool)
        case Prim("Boolean"):
            ok = isinstance(value, bool)
        case Prim("Null"):
            ok = value is None
        case Prim("Object"):
            ok = isinstance(value, dict)
        case Prim(name):
            ok = isinstance(value, str) and TEMPORAL[name].fullmatch(value) is not None
        case Lit(literal):
            ok = value == literal and isinstance(value, bool) == isinstance(literal, bool)
        case Arr(item):
            if not isinstance(value, list):
                return _expected(path, type_, value)
            return next((m for i, v in enumerate(value) if (m := mismatch(v, item, f"{path}[{i}]"))), None)
        case Obj(fields):
            if not isinstance(value, dict):
                return _expected(path, type_, value)
            for field in fields:
                if field.key in value:
                    if found := mismatch(value[field.key], field.type, f"{path}.{field.key}"):
                        return found
                elif not field.optional:
                    return f"{path}: missing key {field.key!r}"
            return None
        case Union(options):
            ok = any(mismatch(value, option, path) is None for option in options)
    return None if ok else _expected(path, type_, value)


def _expected(path: str, type_: Type, value: Value) -> str:
    shown = json.dumps(value, ensure_ascii=False)
    return f"{path}: expected {show(type_)}, got {shown if len(shown) <= 80 else shown[:77] + '...'}"
