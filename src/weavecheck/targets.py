"""What weavecheck tests: a spec (`x.spec.dwl`, optionally of a script `x.dwl`), or each function of a module.

A spec is a DataWeave script. Its `input` directives say which inputs to generate; its body is a function from the
script's output (first parameter, its type the output contract) and the `--against` script's output (optional second
parameter) to an object of named checks that must all be `true`. A spec without a script takes no parameters and
tests whatever its body calls, typically module functions.
"""

import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, override

from hypothesis import strategies as st

from weavecheck import dwl
from weavecheck.encode import encode
from weavecheck.engine import Engine, Input, Result
from weavecheck.formats import Format, UnsupportedType, input_type, strategy, validate
from weavecheck.types import Opaque, Prim, Type, from_description, mismatch, show
from weavecheck.values import Value, read_json, to_json

type Values = dict[str, Value]
type Checks = dict[str, str | None]  # check name: why it failed, or None
RUNS = "runs without errors"
ASSUME_RUNS = "assume evaluates"
ACTUAL, EXPECTED = "weavecheckActual", "weavecheckExpected"


class SpecError(ValueError):
    pass


@dataclass(frozen=True)
class Generated:
    name: str
    format: Format
    type: Type
    properties: tuple[tuple[str, str], ...] = ()


@dataclass
class Runner:
    """Runs scripts on the engine, once per script and inputs."""

    engine: Engine
    cache: dict[tuple[str, tuple[Input, ...]], Result] = field(default_factory=dict)

    def run(self, script: str, inputs: list[Input], *, what: str) -> Result:
        key = (script, tuple(inputs))
        if key not in self.cache:
            if len(self.cache) > 10_000:
                self.cache.clear()
            result = self.engine.run(script, inputs)
            if result.status == "COMPILE":
                raise SpecError(f"{what} does not compile:\n{result.error}")
            self.cache[key] = result
        return self.cache[key]

    def json(self, result: Result) -> tuple[Value, str | None]:
        """An OK result's value as JSON, or why it cannot be read as JSON."""
        converted = self.engine.as_json(result)
        if not converted.ok:
            return None, f"output cannot be read as JSON: {converted.describe()}"
        try:
            return read_json(converted.data), None
        except ValueError as error:
            return None, f"output is not valid JSON ({error}): {converted.describe()}"


@dataclass(frozen=True)
class Target:
    """Generated inputs and the checks to run on them."""

    name: str
    generated: tuple[Generated, ...]

    def strategy(self) -> st.SearchStrategy[Values]:
        return st.fixed_dictionaries({g.name: strategy(g.type, g.format) for g in self.generated})

    def inputs(self, values: Values) -> list[Input]:
        """The inputs as the engine reads them."""
        return self.shown(values)

    def shown(self, values: Values) -> list[Input]:
        """The inputs as people read them."""
        return [
            Input(g.name, g.format, encode(values[g.name], g.type, g.format, g.properties), g.properties)
            for g in self.generated
        ]

    def output(self, runner: Runner, values: Values) -> Result | None:
        """The output a counterexample's report shows, if any."""
        raise NotImplementedError

    def checks(self, runner: Runner, values: Values) -> Checks | None:
        """Each check's outcome; None: the spec's `assume` skips these inputs."""
        raise NotImplementedError

    @property
    def assumes(self) -> bool:
        return False


@dataclass(frozen=True)
class SpecTarget(Target):
    spec: dwl.Source
    script: str | None
    against: str | None
    output_type: Type | None  # None: the body takes no output
    arity: int

    @override
    def output(self, runner: Runner, values: Values) -> Result | None:
        if self.script is None:
            return None
        return runner.run(self.script, self.inputs(values), what="the script")

    @property
    @override
    def assumes(self) -> bool:
        return self.spec.assumes()

    @override
    def checks(self, runner: Runner, values: Values) -> Checks | None:
        inputs = self.inputs(values)
        checks: Checks = {}
        if self.assumes:
            holds = self._assume(runner, inputs)
            if isinstance(holds, str):
                return {ASSUME_RUNS: holds}
            if not holds:
                return None
            checks[ASSUME_RUNS] = None
        arguments = self._script(runner, inputs, checks)
        if arguments is not None:
            self._body(runner, inputs + arguments, checks)
        return checks

    def _assume(self, runner: Runner, inputs: list[Input]) -> bool | str:
        """Whether `assume` holds, or why it cannot tell."""
        assumed = runner.run(dwl.assume_call(self.spec), inputs, what="the spec's assume")
        value, unreadable = runner.json(assumed) if assumed.ok else (None, assumed.describe())
        if unreadable or not isinstance(value, bool):
            return unreadable or f"assume must be a Boolean, got {to_json(value)}"
        return value

    def _script(self, runner: Runner, inputs: list[Input], checks: Checks) -> list[Input] | None:
        """Runs and checks the script (and the --against script): the body's arguments, None if it cannot run."""
        if self.script is None:
            return []
        actual = runner.run(self.script, inputs, what="the script")
        checks[RUNS] = None if actual.ok else actual.describe()
        if not actual.ok:
            return None
        if self.output_type is not None and _checkable(self.output_type):
            value, unreadable = runner.json(actual)
            checks[f"output is {show(self.output_type)}"] = reason = unreadable or mismatch(value, self.output_type)
            if reason is not None:
                return None  # the body's parameter type rejects this output too
        arguments = [Input(ACTUAL, actual.mime, actual.data)]
        if self.arity == 2:
            assert self.against is not None
            expected = runner.run(self.against, inputs, what="the --against script")
            if not expected.ok:
                return None  # nothing to compare with
            arguments.append(Input(EXPECTED, expected.mime, expected.data))
        return arguments[: self.arity]

    def _body(self, runner: Runner, inputs: list[Input], checks: Checks) -> None:
        """Calls the spec body on the inputs and arguments: its named checks."""
        result = runner.run(dwl.spec_call(self.spec, [ACTUAL, EXPECTED][: self.arity]), inputs, what="the spec")
        value, unreadable = runner.json(result) if result.ok else (None, result.describe())
        if unreadable or not isinstance(value, dict):
            checks["checks evaluate"] = unreadable or f"spec body must return an object of checks, got {value!r}"
            return
        for name, outcome in value.items():
            checks[name] = None if outcome is True else f"is {to_json(outcome)}"


@dataclass(frozen=True)
class FunctionTarget(Target):
    module: str
    function: str
    returns: Type

    @override
    def inputs(self, values: Values) -> list[Input]:
        return [
            Input(g.name, "application/json", to_json(values[g.name], tagged=True).encode()) for g in self.generated
        ]

    @override
    def output(self, runner: Runner, values: Values) -> Result | None:
        return runner.run(self._call(), self.inputs(values), what=f"calling {self.function}")

    def _call(self) -> str:
        return dwl.function_call(self.module, self.function, [g.name for g in self.generated])

    @override
    def checks(self, runner: Runner, values: Values) -> Checks:
        result = self.output(runner, values)
        assert result is not None
        checks: Checks = {RUNS: None if result.ok else result.describe()}
        if result.ok and _checkable(self.returns):
            value, unreadable = runner.json(result)
            checks[f"returns {show(self.returns)}"] = unreadable or mismatch(value, self.returns)
        return checks


def _checkable(type_: Type) -> bool:
    return type_ != Prim("Any") and not isinstance(type_, Opaque)


def spec_target(runner: Runner, path: Path, against: Path | None) -> SpecTarget:
    spec = dwl.Source.read(path)
    if spec.body is None:
        raise SpecError(f"{path}: a spec needs a body: a function returning an object of checks")
    directives = spec.inputs()
    dummy = [Input(d.name, "application/json", b"null") for d in directives]
    described = runner.run(dwl.spec_introspection(spec), dummy, what=f"spec {path}")
    if not described.ok:
        raise SpecError(f"{path}: {described.describe()}")
    info: dict[str, Any] = json.loads(described.data)
    signature = info["signature"]
    if signature is None:
        raise SpecError(f"{path}: the body must be a function, as `(x: OutputType) -> {{check: ...}}`")
    params = signature["params"]
    script_path = path.with_name(path.name.removesuffix(".spec.dwl") + ".dwl")
    script = script_path.read_text(encoding="utf-8") if script_path.is_file() else None
    if script is not None and dwl.Source.read(script_path).body is None:
        script = None  # a module: the spec tests its functions itself
    if script is None and params:
        raise SpecError(f"{path}: the body takes the script's output, but there is no script {script_path.name}")
    if len(params) > 2:
        raise SpecError(f"{path}: the body takes at most two parameters: the output and the --against output")
    if len(params) == 2 and against is None:
        raise SpecError(f"{path}: the body's second parameter needs --against OLD_SCRIPT")
    generated = []
    for directive in directives:
        type_ = from_description(info["inputs"][directive.name])
        try:
            fmt = Format(directive.mime)
            type_ = input_type(type_, fmt)
            validate(type_, fmt)
            if fmt is Format.MULTIPART and "boundary" in directive.properties:
                boundary = directive.properties["boundary"]
                if not boundary or len(boundary) > 70 or not boundary.isascii() or not boundary.isprintable():
                    raise UnsupportedType("multipart boundary must be 1-70 printable ASCII characters")
        except (UnsupportedType, ValueError) as error:
            raise SpecError(f"{path}: input {directive.name}: {error}") from error
        generated.append(Generated(directive.name, fmt, type_, tuple(directive.properties.items())))
    return SpecTarget(
        name=str(path),
        generated=tuple(generated),
        spec=spec,
        script=script,
        against=against.read_text(encoding="utf-8") if against and len(params) == 2 else None,
        output_type=from_description(params[0]["type"]) if params else None,
        arity=len(params),
    )


def function_targets(runner: Runner, path: Path, root: Path) -> Iterator[FunctionTarget | str]:
    """A target per testable public function (per overload) of a module, or a note on why one is skipped."""
    source = dwl.Source.read(path)
    module = dwl.module_name(path, root)
    functions, overloaded = source.functions()
    for name, signature in _reflected(runner, module, functions).items():
        if "error" in signature:  # `dw::core::Types` fails on 4-parameter functions: read the declared types
            declared = source.signatures(name)
            signature = _declared(runner, module, declared[0], source.imports()) if declared else None
            if signature is None:
                yield f"{module}::{name}: skipped, DataWeave cannot reflect its type"
                continue
        yield _function_target(module, name, name, signature)
    for name in overloaded:  # dispatch picks the overload matching the generated arguments' types
        for signature in source.signatures(name):
            label = f"{name}({', '.join(p.type or 'Any' for p in signature.params if not p.optional)})"
            described = _declared(runner, module, signature, source.imports())
            yield _function_target(module, name, label, described) if described else f"{module}::{label}: skipped"


def _reflected(runner: Runner, module: str, functions: list[str]) -> dict[str, dict[str, Any]]:
    """Signatures via `dw::core::Types`; per function when the module-wide script fails (e.g. restricted functions)."""
    if not functions:
        return {}
    try:
        described = runner.run(dwl.module_introspection(module, functions), [], what=f"module {module}")
    except SpecError as error:
        if len(functions) == 1:
            return {functions[0]: {"error": str(error)}}
        each = {name: sig for f in functions for name, sig in _reflected(runner, module, [f]).items()}
        if all("error" in sig for sig in each.values()):
            raise  # the module itself does not compile
        return each
    return json.loads(described.data)


def _declared(runner: Runner, module: str, signature: dwl.Signature, imports: list[str]) -> dict[str, Any] | None:
    try:
        described = runner.run(dwl.declared_introspection(module, signature, imports), [], what=f"module {module}")
    except SpecError:
        return None
    return json.loads(described.data) if described.ok else None


def _function_target(module: str, function: str, label: str, signature: dict[str, Any]) -> FunctionTarget | str:
    params = [p for p in signature["params"] if not p["optional"]]
    types = [from_description(p["type"]) for p in params]  # untyped: Any
    try:
        for type_ in types:
            validate(type_, Format.DW)
    except UnsupportedType as error:
        return f"{module}::{label}: skipped, {error}"
    names = [p["name"] if p["name"] != function else f"arg{i}" for i, p in enumerate(params)]
    generated = tuple(Generated(n, Format.DW, t) for n, t in zip(names, types, strict=True))
    return FunctionTarget(f"{module}::{label}", generated, module, function, from_description(signature["returns"]))
