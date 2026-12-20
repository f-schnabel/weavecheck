"""A subset of DataWeave's type syntax: parsing and checking JSON-like values against it.

Supported: `String`, `Number`, `Boolean`, `Null`, `Any`, `Object`, `Date`, `DateTime`, `LocalDateTime`, `Time`,
`Array<T>`, open `{k: T, k?: T}` and closed `{| k: T |}` objects, unions `A | B`, string/number/boolean literals,
parentheses, and named aliases.
"""

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

type Value = bool | int | float | str | list[Value] | dict[str, Value] | None


@dataclass(frozen=True)
class Prim:
    """A primitive or opaque named type (`String`, `Any`, `Object`, `Date`...)."""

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
    closed: bool = False


@dataclass(frozen=True)
class Union:
    options: tuple[Type, ...]


type Type = Prim | Lit | Arr | Obj | Union

PRIMITIVES = frozenset(
    {"String", "Number", "Boolean", "Null", "Any", "Object", "Date", "DateTime", "LocalDateTime", "Time"}
)
TOKEN = re.compile(
    r"""\s*(?:(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(?P<num>-?\d+(?:\.\d+)?)|(?P<name>[A-Za-z_][\w]*)"""
    r"""|(?P<sym>\{\||\|\}|[{}()<>,:?|]))"""
)


class TypeSyntaxError(ValueError):
    pass


class _Parser:
    def __init__(self, text: str, aliases: Mapping[str, Type]) -> None:
        self.tokens: list[tuple[str, str]] = []
        position = 0
        text = text.strip()
        while position < len(text):
            match = TOKEN.match(text, position)
            if match is None or match.end() == position:
                raise TypeSyntaxError(f"unexpected {text[position:]!r} in type {text!r}")
            kind = match.lastgroup
            assert kind is not None
            self.tokens.append((kind, match.group(kind)))
            position = match.end()
        self.index = 0
        self.text = text
        self.aliases = aliases

    def peek(self) -> tuple[str, str] | None:
        return self.tokens[self.index] if self.index < len(self.tokens) else None

    def take(self, symbol: str | None = None) -> tuple[str, str]:
        token = self.peek()
        if token is None or (symbol is not None and token != ("sym", symbol)):
            raise TypeSyntaxError(f"expected {symbol or 'a type'} in {self.text!r}")
        self.index += 1
        return token

    def at(self, symbol: str) -> bool:
        return self.peek() == ("sym", symbol)

    def union(self) -> Type:
        options = [self.primary()]
        while self.at("|"):
            self.take("|")
            options.append(self.primary())
        return options[0] if len(options) == 1 else Union(tuple(options))

    def primary(self) -> Type:
        kind, text = self.take()
        if kind == "str":
            return Lit(text[1:-1])
        if kind == "num":
            return Lit(float(text) if "." in text else int(text))
        if kind == "name":
            return self.named(text)
        if text == "(":
            inner = self.union()
            self.take(")")
            return inner
        if text in ("{", "{|"):
            return self.object(closed=text == "{|")
        raise TypeSyntaxError(f"unexpected {text!r} in {self.text!r}")

    def named(self, name: str) -> Type:
        if name in ("true", "false"):
            return Lit(name == "true")
        if name == "Array":
            self.take("<")
            item = self.union()
            self.take(">")
            return Arr(item)
        if name in self.aliases:
            return self.aliases[name]
        if name in PRIMITIVES:
            return Prim(name)
        raise TypeSyntaxError(f"unknown type {name!r} in {self.text!r}")

    def object(self, *, closed: bool) -> Obj:
        end = "|}" if closed else "}"
        fields: list[Field] = []
        while not self.at(end):
            kind, key = self.take()
            if kind not in ("name", "str"):
                raise TypeSyntaxError(f"expected a key, got {key!r} in {self.text!r}")
            key = key[1:-1] if kind == "str" else key
            optional = self.at("?")
            if optional:
                self.take("?")
            self.take(":")
            fields.append(Field(key, self.union(), optional))
            if not self.at(end):
                self.take(",")
        self.take(end)
        return Obj(tuple(fields), closed)


def parse_type(text: str, aliases: Mapping[str, Type] | None = None) -> Type:
    parser = _Parser(text, aliases or {})
    result = parser.union()
    if (rest := parser.peek()) is not None:
        raise TypeSyntaxError(f"trailing {rest[1]!r} in {text!r}")
    return result


def parse_aliases(definitions: Mapping[str, str]) -> dict[str, Type]:
    """Aliases in definition order; each may use the ones before it."""
    aliases: dict[str, Type] = {}
    for name, text in definitions.items():
        aliases[name] = parse_type(text, aliases)
    return aliases


def show(type_: Type) -> str:
    match type_:
        case Prim(name):
            return name
        case Lit(value):
            return f'"{value}"' if isinstance(value, str) else str(value).lower()
        case Arr(item):
            return f"Array<{show(item)}>"
        case Obj(fields, closed):
            inner = ", ".join(f"{f.key}{'?' if f.optional else ''}: {show(f.type)}" for f in fields)
            return f"{{| {inner} |}}" if closed else f"{{{inner}}}"
        case Union(options):
            return " | ".join(show(option) for option in options)


TEMPORAL = {
    "Date": re.compile(r"-?\d{4,}-\d{2}-\d{2}"),
    "DateTime": re.compile(r"-?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})(\[[^\]]+\])?"),
    "LocalDateTime": re.compile(r"-?\d{4,}-\d{2}-\d{2}T\d{2}:\d{2}(:\d{2}(\.\d+)?)?"),
    "Time": re.compile(r"\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:\d{2})?"),
}


def mismatch(value: Value, type_: Type, path: str = "$") -> str | None:
    """Why `value` (as read from JSON) does not conform to `type_`, or None. Temporal types are ISO strings."""
    match type_:
        case Prim("Any"):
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
        case Prim(name) if name in TEMPORAL:
            ok = isinstance(value, str) and TEMPORAL[name].fullmatch(value) is not None
        case Lit(literal):
            ok = value == literal and type(value) is type(literal)
        case Arr(item):
            if not isinstance(value, list):
                return _expected(path, type_, value)
            return next((m for i, v in enumerate(value) if (m := mismatch(v, item, f"{path}[{i}]"))), None)
        case Obj():
            return _object_mismatch(value, type_, path)
        case Union(options):
            ok = any(mismatch(value, option, path) is None for option in options)
        case _:
            raise AssertionError(type_)
    return None if ok else _expected(path, type_, value)


def _object_mismatch(value: Value, type_: Obj, path: str) -> str | None:
    if not isinstance(value, dict):
        return _expected(path, type_, value)
    for field in type_.fields:
        if field.key not in value:
            if not field.optional:
                return f"{path}: missing key {field.key!r}"
            continue
        if found := mismatch(value[field.key], field.type, f"{path}.{field.key}"):
            return found
    if type_.closed:
        known = {field.key for field in type_.fields}
        if extra := [key for key in value if key not in known]:
            return f"{path}: unexpected key {extra[0]!r} in closed object"
    return None


def _expected(path: str, type_: Type, value: Value) -> str:
    shown = json.dumps(value, ensure_ascii=False)
    return f"{path}: expected {show(type_)}, got {shown if len(shown) <= 80 else shown[:77] + '...'}"
