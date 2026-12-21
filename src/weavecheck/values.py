"""Values weavecheck generates and reads: JSON data plus what JSON has no type for (temporals, attributes, repeated
keys); JSON text as DataWeave writes and reads it."""

import json
import sys
from dataclasses import dataclass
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

    @classmethod
    def of(cls, attributes: dict[str, Value], value: Value) -> Element:
        return cls(attributes=attributes, value=value)

    @property
    def attributes(self) -> dict[str, Value]:
        found = self["attributes"]
        assert isinstance(found, dict)
        return found

    @property
    def value(self) -> Value:
        return self["value"]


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


def occurrences(found: Value) -> list[Value]:
    """A key's values: several for a repeated key."""
    return list(found) if isinstance(found, Repeated) else [found]


def is_number(value: object) -> bool:
    return isinstance(value, int | float | Decimal) and not isinstance(value, bool)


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


def to_json(value: Value, *, tagged: bool = False) -> str:
    """JSON text of `value`. Repeated keys are written repeatedly (DataWeave reads them back so). `tagged` keeps
    what JSON cannot say, for the `weavecheck::Decode` module: objects become `{"$wc": "Obj", pairs: [{k, a, v}]}`
    (so attributes fit and no generated key is mistaken for a tag), and tagged values `{"$wc": kind, v}`."""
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
            return to_json(value.value, tagged=tagged)
        case list():
            return "[" + ", ".join(to_json(item, tagged=tagged) for item in value) + "]"
        case dict():
            entries = [(key, item) for key, found in value.items() for item in occurrences(found)]
            if not tagged:
                return "{" + ", ".join(f"{json.dumps(k, ensure_ascii=False)}: {to_json(v)}" for k, v in entries) + "}"
            pairs = []
            for key, item in entries:
                attributes: dict[str, Value] = item.attributes if isinstance(item, Element) else {}
                pairs.append(
                    f'{{"k": {json.dumps(key, ensure_ascii=False)}, "a": {to_json(attributes, tagged=True)}, '
                    f'"v": {to_json(item, tagged=True)}}}'
                )
            return '{"$wc": "Obj", "pairs": [' + ", ".join(pairs) + "]}"


def plain(value: Value) -> Any:
    """`value` as plain JSON data, for saving counterexamples: tagged values as text, attributes kept."""
    match value:
        case Tagged():
            return value.text
        case Decimal():
            return json.loads(str(value)) if value.is_finite() and abs(value) < Decimal("1e300") else str(value)
        case Element():
            return {"attributes": plain(value.attributes), "value": plain(value.value)}
        case list():
            return [plain(item) for item in value]
        case dict():
            return {key: plain(item) for key, item in value.items()}
        case _:
            return value
