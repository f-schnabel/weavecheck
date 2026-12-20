"""Reading DataWeave sources: header and body, `input` directives, module functions, and the scripts weavecheck
generates around them. A light textual reading, enough for well-formed scripts; the engine reports the rest."""

import re
from dataclasses import dataclass
from pathlib import Path

SEPARATOR = re.compile(r"^---[ \t]*$", re.M)
VERSION = re.compile(r"^[ \t]*%dw[ \t]+[\d.]+[ \t]*$", re.M)
OUTPUT = re.compile(r"^[ \t]*output[ \t]+[^\n]*$", re.M)
INPUT = re.compile(
    r"^[ \t]*input[ \t]+(?P<name>\w+)(?:[ \t]*:[ \t]*(?P<type>.*?))?\s+(?P<mime>[a-z]+/[a-z0-9.+-]+)(?P<props>[^\n]*)$",
    re.M | re.S,
)
PROPERTY = re.compile(r"""(\w+)\s*=\s*("[^"]*"|'[^']*'|\S+)""")
FUNCTION = re.compile(r"^[ \t]*(?P<private>private[ \t]+)?fun[ \t]+(?P<name>\w+)", re.M)


@dataclass(frozen=True)
class InputDirective:
    name: str
    type: str  # DataWeave type text; `Any` when the directive has none
    mime: str
    properties: dict[str, str]


@dataclass(frozen=True)
class Source:
    """A script (header `---` body) or a module (declarations only)."""

    path: Path
    header: str
    body: str | None

    @classmethod
    def read(cls, path: Path) -> Source:
        text = path.read_text(encoding="utf-8")
        match = SEPARATOR.search(text)
        if match is None:
            return cls(path, text, None)
        return cls(path, text[: match.start()], text[match.end() :])

    def inputs(self) -> list[InputDirective]:
        return [
            InputDirective(
                m["name"],
                (m["type"] or "Any").strip(),
                m["mime"],
                {k: v.strip("\"'") for k, v in PROPERTY.findall(m["props"])},
            )
            for m in INPUT.finditer(self.header)
        ]

    def declarations(self) -> str:
        """The header without `%dw`, `input` and `output` directives: types, imports, variables and functions."""
        return OUTPUT.sub("", INPUT.sub("", VERSION.sub("", self.header))).strip()

    def functions(self) -> tuple[list[str], list[str]]:
        """Public function names declared once, and those declared more than once (overloads)."""
        names = [m["name"] for m in FUNCTION.finditer(self.header) if not m["private"]]
        single = [name for name in dict.fromkeys(names) if names.count(name) == 1]
        return single, sorted({name for name in names if names.count(name) > 1})


def module_root(path: Path) -> Path:
    """Where imports resolve: the nearest `src/main/resources` above `path` (a Mule project), else its folder."""
    for parent in path.resolve().parents:
        if parent.name == "resources" and parent.parent.name == "main" and parent.parent.parent.name == "src":
            return parent
    return path.resolve().parent


def module_name(path: Path, root: Path) -> str:
    return "::".join(path.resolve().relative_to(root).with_suffix("").parts)


DESCRIBE = """
fun weavecheckDescribe(t: Type, depth: Number): Any =
  if (depth > 8) {kind: "Any"}
  else if (Types::isLiteralType(t)) {kind: "Literal", value: Types::literalValueOf(t)}
  else if (Types::isUnionType(t)) {kind: "Union", options: Types::unionItems(t) map weavecheckDescribe($, depth + 1)}
  else if (Types::isIntersectionType(t))
    {kind: "Intersection", options: Types::intersectionItems(t) map weavecheckDescribe($, depth + 1)}
  else if (Types::isArrayType(t)) {kind: "Array", item: weavecheckDescribe(Types::arrayItem(t), depth + 1)}
  else if (Types::isObjectType(t)) {kind: "Object", fields: Types::objectFields(t) map (f) -> {
    key: f.key.name.localName, optional: not f.required, "type": weavecheckDescribe(f.value, depth + 1)}}
  else if (Types::isStringType(t)) {kind: "String"}
  else if (Types::isNumberType(t)) {kind: "Number"}
  else if (Types::isBooleanType(t)) {kind: "Boolean"}
  else if (Types::isNullType(t)) {kind: "Null"}
  else if (Types::isDateType(t)) {kind: "Date"}
  else if (Types::isDateTimeType(t)) {kind: "DateTime"}
  else if (Types::isLocalDateTimeType(t)) {kind: "LocalDateTime"}
  else if (Types::isTimeType(t)) {kind: "Time"}
  else if (Types::isLocalTimeType(t)) {kind: "LocalTime"}
  else if (Types::isAnyType(t)) {kind: "Any"}
  else if (Types::isFunctionType(t)) {kind: "Function"}
  else if (Types::isNothingType(t)) {kind: "Nothing"}
  else if (Types::isBinaryType(t)) {kind: "Binary"}
  else {kind: "type " ++ (Types::nameOf(t) default "parameter")}

fun weavecheckSignature(f: Any): Any = do {
  var t = typeOf(f)
  var returns = Types::functionReturnType(t)
  ---
  if (not Types::isFunctionType(t)) null
  else {
    params: Types::functionParamTypes(t) map (p) -> {
      name: p.name, optional: p.optional, "type": weavecheckDescribe(p.paramType default Any, 0)},
    returns: if (returns == null) {kind: "Any"} else weavecheckDescribe(returns, 0)
  }
}
"""

SPEC_VALUE = "weavecheckSpec"


def spec_introspection(spec: Source) -> str:
    """A script describing a spec's input types and its body function's signature."""
    inputs = spec.inputs()
    aliases = "\n".join(f"type WeavecheckIn_{i.name} = {i.type}" for i in inputs)
    described = ", ".join(f'"{i.name}": weavecheckDescribe(WeavecheckIn_{i.name}, 0)' for i in inputs)
    return (
        f"%dw 2.0\nimport dw::core::Types\n{spec.declarations()}\n{aliases}\n{DESCRIBE}\n"
        f"var {SPEC_VALUE} = {spec.body}\noutput application/json\n---\n"
        f"{{inputs: {{{described}}}, signature: weavecheckSignature({SPEC_VALUE})}}"
    )


def spec_call(spec: Source, arguments: list[str]) -> str:
    """A script applying a spec's body function to `arguments` (binding names)."""
    return (
        f"%dw 2.0\n{spec.declarations()}\nvar {SPEC_VALUE} = {spec.body}\noutput application/json\n---\n"
        f"{SPEC_VALUE}({', '.join(arguments)})"
    )


def module_introspection(module: str, functions: list[str]) -> str:
    described = ", ".join(f'"{name}": weavecheckSignature({name})' for name in functions)
    return (
        f"%dw 2.0\nimport dw::core::Types\nimport * from {module}\n{DESCRIBE}\noutput application/json\n---\n"
        f"{{{described}}}"
    )


def function_call(module: str, function: str, arguments: list[str]) -> str:
    return f"%dw 2.0\nimport {function} from {module}\noutput application/json\n---\n{function}({', '.join(arguments)})"
