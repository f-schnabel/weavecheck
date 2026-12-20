"""Property specs: a TOML file naming a script, its typed inputs and the properties it must keep.

```toml
script = "transform.dwl"          # the script under test
against = "transform-old.dwl"     # optional: must give the same output for every input
allow_errors = false              # optional: whether the script may fail on valid inputs

[types]                           # optional aliases, usable in later aliases and below
Item = "{id: Number, name?: String}"

[inputs.payload]
mime = "application/json"         # application/json, application/xml or application/csv
type = "Array<Item>"

[output]
type = "Array<{id: Number}>"      # optional: the output (read as JSON) must conform

[[property]]                      # DataWeave expressions over the inputs and `out`; must be true
name = "keeps every item"
expr = "sizeOf(out) == sizeOf(payload)"
```
"""

import tomllib
from dataclasses import dataclass
from pathlib import Path

from weavecheck.formats import Format, validate
from weavecheck.types import Type, parse_aliases, parse_type


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class InputSpec:
    name: str
    format: Format
    type: Type


@dataclass(frozen=True)
class ExprProperty:
    name: str
    expr: str


@dataclass(frozen=True)
class Spec:
    path: Path
    script: str
    against: str | None
    allow_errors: bool
    inputs: tuple[InputSpec, ...]
    output: Type | None
    properties: tuple[ExprProperty, ...]


def load(path: Path) -> Spec:
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
        aliases = parse_aliases(raw.get("types", {}))
        inputs = tuple(_input(name, table, aliases) for name, table in raw.get("inputs", {}).items())
        output = raw.get("output", {}).get("type")
        return Spec(
            path=path,
            script=_read(path, raw["script"]),
            against=_read(path, raw["against"]) if "against" in raw else None,
            allow_errors=bool(raw.get("allow_errors", False)),
            inputs=inputs,
            output=parse_type(output, aliases) if output else None,
            properties=tuple(ExprProperty(p.get("name", p["expr"]), p["expr"]) for p in raw.get("property", [])),
        )
    except (KeyError, ValueError, OSError) as error:
        raise SpecError(f"{path}: {error}") from error


def _read(spec: Path, relative: str) -> str:
    return (spec.parent / relative).read_text(encoding="utf-8")


def _input(name: str, table: dict[str, str], aliases: dict[str, Type]) -> InputSpec:
    fmt = Format(table.get("mime", Format.JSON))
    type_ = parse_type(table.get("type", "Any"), aliases)
    validate(type_, fmt)
    return InputSpec(name, fmt, type_)
