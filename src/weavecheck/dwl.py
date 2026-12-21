"""Reading DataWeave sources: header and body, `input` directives, module functions, and the scripts weavecheck
generates around them. A light textual reading, enough for well-formed scripts; the engine reports the rest."""

import re
from dataclasses import dataclass
from pathlib import Path

SEPARATOR = re.compile(r"^---[ \t]*$", re.M)
OUTPUT = re.compile(r"^[ \t]*output[ \t]+[^\n]*$", re.M)
INPUT = re.compile(
    r"^[ \t]*input[ \t]+(?P<name>\w+)(?:[ \t]*:[ \t]*(?P<type>.*?))?\s+(?P<mime>[a-z]+/[a-z0-9.+-]+)(?P<props>[^\n]*)$",
    re.M | re.S,
)
PROPERTY = re.compile(r"""(\w+)\s*=\s*("[^"]*"|'[^']*'|\S+)""")
ANNOTATIONS = re.compile(r"^(@\w+(\([^)]*\))?\s*)+")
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

    def positioned(self) -> str:
        """The header without `input` and `output` directives, blanked so later lines keep their numbers: generated
        scripts start with it, so engine errors point at the spec's own lines."""
        return OUTPUT.sub(_blank, INPUT.sub(_blank, self.header))

    def assumes(self) -> bool:
        """Whether the header declares `var assume`: a condition on the inputs, false for inputs to skip."""
        return re.search(r"^[ \t]*var[ \t]+assume\b", _top_level(self.header), re.M) is not None

    def functions(self) -> tuple[list[str], list[str]]:
        """Public function names declared once, and those declared more than once (overloads)."""
        top = _top_level(self.header)
        names = [m["name"] for m in FUNCTION.finditer(top) if not m["private"]]
        single = [name for name in dict.fromkeys(names) if names.count(name) == 1]
        return single, sorted({name for name in names if names.count(name) > 1})

    def imports(self) -> list[str]:
        """Top-level `import` directives: declared types may name types the module imports."""
        return [m[0].strip() for m in re.finditer(r"^[ \t]*import[ \t][^\n]*", _top_level(self.header), re.M)]

    def signatures(self, function: str) -> list[Signature]:
        """`function`'s declared signatures (several when overloaded), read from the text, type parameters replaced by
        their bounds (or `Any`)."""
        top = _top_level(self.header)
        found = (_signature(self.header[m.end() :]) for m in re.finditer(rf"^[ \t]*fun[ \t]+{function}\b", top, re.M))
        return [signature for signature in found if signature]


def _signature(rest: str) -> Signature | None:
    """The signature at the start of `rest`, the text after `fun name`."""
    rest = rest.lstrip()
    bounds: dict[str, str] = {}
    if rest.startswith("<"):
        inner, rest = _balanced(rest)
        for param in _split(inner):
            name, _, bound = param.partition("<:")
            bounds[name.strip()] = bound.strip() or "Any"
    rest = rest.lstrip()
    if not rest.startswith("("):
        return None
    inner, rest = _balanced(rest)
    params = []
    for text in _split(inner):
        declared, default, _ = text.partition("=")
        name, colon, type_ = declared.partition(":")
        name = ANNOTATIONS.sub("", name.strip())  # e.g. `@StreamCapable() items`
        params.append(Param(name, _bind(type_.strip(), bounds) if colon else None, bool(default)))
    returns = None
    if (rest := rest.lstrip()).startswith(":"):
        returns = _bind(_split(rest[1:], until="=")[0].strip(), bounds)
    return Signature(params, returns)


@dataclass(frozen=True)
class Param:
    name: str
    type: str | None  # None: untyped
    optional: bool  # has a default


@dataclass(frozen=True)
class Signature:
    params: list[Param]
    returns: str | None


def _top_level(text: str) -> str:
    """`text` with comments, strings and everything nested in brackets blanked (same length): top-level declarations
    stay, local functions in `do` blocks go."""
    out, depth, i = list(text), 0, 0
    while i < len(text):
        two = text[i : i + 2]
        end = i + 1
        if two == "//":
            end = len(text) if (found := text.find("\n", i)) < 0 else found
        elif two == "/*":
            end = len(text) if (found := text.find("*/", i + 2)) < 0 else found + 2
        elif text[i] in "\"'`":
            end = i + 1
            while end < len(text) and text[end] != text[i]:
                end += 2 if text[end] == "\\" else 1
            end += 1
        else:
            depth += (text[i] in "([{") - (text[i] in ")]}")
            if depth == 0 and text[i] not in ")]}":
                i += 1
                continue
        for j in range(i, min(end, len(text))):
            if out[j] != "\n":
                out[j] = " "
        i = end
    return "".join(out)


def _balanced(text: str) -> tuple[str, str]:
    """Contents of the bracket group `text` starts with, and the text after it."""
    depth = 0
    for i in range(len(text)):
        depth += _depth(text, i)
        if depth == 0:
            return text[1:i], text[i + 1 :]
    return text[1:], ""


def _split(text: str, until: str = "") -> list[str]:
    """`text` split at top-level commas; stops at a top-level `until` character."""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(text):
        depth += _depth(text, i)
        if depth == 0 and char == until:
            return [*parts, text[start:i]]
        if depth == 0 and char == ",":
            parts.append(text[start:i])
            start = i + 1
    return [part for part in [*parts, text[start:]] if part.strip()]


def _depth(text: str, i: int) -> int:
    char = text[i]
    if (char == ">" and text[i - 1 : i] == "-") or (char == "<" and text[i + 1 : i + 2] == ":"):  # `->`, `<:`
        return 0
    return (char in "([{<") - (char in ")]}>")


def _bind(type_: str, bounds: dict[str, str]) -> str:
    for name, bound in bounds.items():
        type_ = re.sub(rf"\b{name}\b", f"({bound})", type_)
    return type_


def module_root(path: Path) -> Path:
    """Where imports resolve: the nearest `src/main/resources` above `path` (a Mule project), else its folder."""
    for parent in path.resolve().parents:
        if parent.name == "resources" and parent.parent.name == "main" and parent.parent.parent.name == "src":
            return parent
    return path.resolve().parent


def module_name(path: Path, root: Path) -> str:
    return "::".join(path.resolve().relative_to(root).with_suffix("").parts)


DESCRIBE = """
fun weavecheckDescribe(t: Type, seen: Array<String>): Any =
  if (Types::isReferenceType(t) and (seen contains Types::nameOf(t))) {kind: "Ref", name: Types::nameOf(t)}
  else if (Types::isReferenceType(t))
    weavecheckStructure(t, seen << Types::nameOf(t)) ++ {name: Types::nameOf(t)} ++ weavecheckMetadata(t)
  else weavecheckStructure(t, seen) ++ weavecheckMetadata(t)

fun weavecheckMetadata(t: Type): Object = do {
  var metadata = Types::metadataOf(t) default {}
  ---
  if (isEmpty(metadata)) {} else {metadata: metadata}
}

fun weavecheckStructure(t: Type, seen: Array<String>): Any =
  if (sizeOf(seen) > 32) {kind: "Any"}
  else if (Types::isLiteralType(t)) {kind: "Literal", value: Types::literalValueOf(t)}
  else if (Types::isUnionType(t)) {kind: "Union", options: Types::unionItems(t) map weavecheckDescribe($, seen)}
  else if (Types::isIntersectionType(t))
    {kind: "Intersection", options: Types::intersectionItems(t) map weavecheckDescribe($, seen)}
  else if (Types::isArrayType(t)) {kind: "Array", item: weavecheckDescribe(Types::arrayItem(t), seen)}
  else if (Types::isObjectType(t)) {kind: "Object", fields: Types::objectFields(t) map (f) -> {
    key: f.key.name.localName,
    namespace: f.key.name.namespace,
    optional: not f.required,
    repeated: f.repeated,
    attributes: f.key.attributes map (a) -> {
      key: a.name.localName, optional: not a.required, "type": weavecheckDescribe(a.value, seen)},
    "type": weavecheckDescribe(f.value, seen)}}
  else if (Types::isStringType(t)) {kind: "String"}
  else if (Types::isNumberType(t)) {kind: "Number"}
  else if (Types::isBooleanType(t)) {kind: "Boolean"}
  else if (Types::isNullType(t)) {kind: "Null"}
  else if (Types::isDateType(t)) {kind: "Date"}
  else if (Types::isDateTimeType(t)) {kind: "DateTime"}
  else if (Types::isLocalDateTimeType(t)) {kind: "LocalDateTime"}
  else if (Types::isTimeType(t)) {kind: "Time"}
  else if (Types::isLocalTimeType(t)) {kind: "LocalTime"}
  else if (Types::isPeriodType(t)) {kind: "Period"}
  else if (Types::isTimeZoneType(t)) {kind: "TimeZone"}
  else if (Types::isBinaryType(t)) {kind: "Binary"}
  else if (Types::isRangeType(t)) {kind: "Range"}
  else if (Types::isUriType(t)) {kind: "Uri"}
  else if (Types::isKeyType(t)) {kind: "Key"}
  else if (Types::isRegexType(t)) {kind: "Regex"}
  else if (Types::isNamespaceType(t)) {kind: "Namespace"}
  else if (Types::isAnyType(t)) {kind: "Any"}
  else if (Types::isFunctionType(t)) {kind: "Function"}
  else if (Types::isNothingType(t)) {kind: "Nothing"}
  else if (Types::isTypeType(t)) {kind: "Type"}
  else {kind: "type " ++ (Types::nameOf(t) default "parameter")}

fun weavecheckSignature(f: Any): Any = do {
  var t = typeOf(f)
  var returns = Types::functionReturnType(t)
  ---
  if (not Types::isFunctionType(t)) null
  else {
    params: Types::functionParamTypes(t) map (p) -> {
      name: p.name, optional: p.optional, "type": weavecheckDescribe(p.paramType default Any, [])},
    returns: if (returns == null) {kind: "Any"} else weavecheckDescribe(returns, [])
  }
}
"""

SPEC_VALUE = "weavecheckSpec"


def spec_introspection(spec: Source) -> str:
    """A script describing a spec's input types and its body function's signature."""
    inputs = spec.inputs()
    aliases = "\n".join(f"type WeavecheckIn_{i.name} = {i.type}" for i in inputs)
    described = ", ".join(f'"{i.name}": weavecheckDescribe(WeavecheckIn_{i.name}, [])' for i in inputs)
    return (
        f"{_spec_header(spec)}\nimport dw::core::Types\n{aliases}\n{DESCRIBE}\noutput application/json\n---\n"
        f"{{inputs: {{{described}}}, signature: weavecheckSignature({SPEC_VALUE})}}"
    )


def _blank(match: re.Match[str]) -> str:
    return "\n" * match[0].count("\n")


def _spec_header(spec: Source) -> str:
    """The spec's header, `assume` lazy, and its body as `weavecheckSpec` on the `---` line: same line numbers."""
    return f"{_lazy_assume(spec.positioned())}var {SPEC_VALUE} ={spec.body}"


def _lazy_assume(declarations: str) -> str:
    """`var assume` as a function: evaluated only when weavecheck asks (not on dummy or rejected inputs)."""
    return re.sub(r"^([ \t]*)var([ \t]+assume)\b", r"\1fun\2()", declarations, count=1, flags=re.M)


def assume_call(spec: Source) -> str:
    """A script evaluating a spec's `assume` on the inputs."""
    return f"{spec.positioned()}output application/json\n---\nassume"


def spec_call(spec: Source, arguments: list[str]) -> str:
    """A script applying a spec's body function to `arguments` (binding names)."""
    return f"{_spec_header(spec)}\noutput application/json\n---\n{SPEC_VALUE}({', '.join(arguments)})"


def declared_introspection(module: str, signature: Signature, imports: list[str]) -> str:
    """A script describing a declared signature's types, for functions `dw::core::Types` cannot reflect."""
    types = [p.type or "Any" for p in signature.params] + [signature.returns or "Any"]
    aliases = "\n".join([*imports, *(f"type WeavecheckT{i} = {t}" for i, t in enumerate(types))])
    params = ", ".join(
        f'{{name: "{p.name}", optional: {str(p.optional).lower()}, "type": weavecheckDescribe(WeavecheckT{i}, [])}}'
        for i, p in enumerate(signature.params)
    )
    return (
        f"%dw 2.0\nimport dw::core::Types\nimport * from {module}\n{aliases}\n{DESCRIBE}\noutput application/json\n"
        f"---\n{{params: [{params}], returns: weavecheckDescribe(WeavecheckT{len(types) - 1}, [])}}"
    )


def module_introspection(module: str, functions: list[str]) -> str:
    safe = "then (if ($.success) $.result else {error: $.error.message})"  # reflection fails on some signatures
    described = ", ".join(f'"{name}": try(() -> weavecheckSignature({name})) {safe}' for name in functions)
    return (
        f"%dw 2.0\nimport dw::core::Types\nimport try from dw::Runtime\nimport * from {module}\n{DESCRIBE}\n"
        "output application/json\n---\n"
        f"{{{described}}}"
    )


DECODE = """
fun weavecheckDecode(v: Any): Any = v match {
  case a is Array -> a map weavecheckDecode($)
  case o is Object -> o."\\$wc" match {
    // not `{(pairs)}`: DataWeave 2.13 mischecks such objects against `{c?: T} & {a: U}` (order-dependent)
    case "Obj" -> o.pairs reduce ((p, acc = {}) -> acc ++ {(p.k) @((weavecheckDecode(p.a))): weavecheckDecode(p.v)})
    case "Date" -> o.v as Date
    case "DateTime" -> o.v as DateTime
    case "LocalDateTime" -> o.v as LocalDateTime
    case "Time" -> o.v as Time
    case "LocalTime" -> o.v as LocalTime
    case "Period" -> o.v as Period
    case "TimeZone" -> o.v as TimeZone
    case "Binary" -> o.v as Binary {base: "64"}
    case "Range" -> o."from" to o."to"
    else -> o
  }
  else -> v
}
"""


def function_call(module: str, function: str, arguments: list[str]) -> str:
    """A script calling `function` on `arguments`, bound as `types.to_json(..., tagged=True)` JSON: far faster than
    `application/dw` inputs, which the engine compiles one by one."""
    decoded = ", ".join(f"weavecheckDecode({name})" for name in arguments)
    return f"%dw 2.0\nimport {function} from {module}\n{DECODE}\noutput application/json\n---\n{function}({decoded})"
