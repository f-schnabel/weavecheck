"""Checks each property of a spec: Hypothesis searches for inputs that break it and shrinks the first it finds."""

import json
import random
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

from hypothesis import HealthCheck, Phase, find, settings
from hypothesis import strategies as st
from hypothesis.errors import NoSuchExample

from weavecheck.engine import Engine, Input, Result
from weavecheck.formats import encode, strategy
from weavecheck.spec import Spec, SpecError
from weavecheck.types import Value, mismatch

type Values = dict[str, Value]


@dataclass
class Context:
    spec: Spec
    engine: Engine
    cache: dict[tuple[str, tuple[Input, ...]], Result] = field(default_factory=dict)

    def inputs(self, values: Values) -> list[Input]:
        return [Input(i.name, i.format, encode(values[i.name], i.type, i.format)) for i in self.spec.inputs]

    def run(self, script: str, inputs: list[Input], *, what: str) -> Result:
        key = (script, tuple(inputs))
        if key not in self.cache:
            result = self.engine.run(script, inputs)
            if result.status == "COMPILE":
                raise SpecError(f"{what} does not compile:\n{result.error}")
            self.cache[key] = result
        return self.cache[key]

    def output(self, values: Values) -> Result:
        return self.run(self.spec.script, self.inputs(values), what="the script")


type Failure = Callable[[Context, Values], str | None]


def no_error(context: Context, values: Values) -> str | None:
    result = context.output(values)
    return None if result.ok else result.describe()


def output_type(context: Context, values: Values) -> str | None:
    assert context.spec.output is not None
    if not context.output(values).ok:
        return None  # the error property's concern
    converted = context.engine.as_json(context.output(values))
    if not converted.ok:
        return f"output cannot be read as JSON: {converted.describe()}"
    return mismatch(json.loads(converted.data), context.spec.output)


def holds(expr: str) -> Failure:
    script = f"%dw 2.0\noutput application/json\n---\n{expr}"

    def failure(context: Context, values: Values) -> str | None:
        output = context.output(values)
        if not output.ok:
            return None
        inputs = [*context.inputs(values), Input("out", output.mime, output.data)]
        result = context.run(script, inputs, what=f"property {expr!r}")
        if not result.ok:
            return f"property failed with {result.describe()}"
        return None if result.data.strip() == b"true" else f"property is {result.data.decode().strip()}"

    return failure


def equivalent(context: Context, values: Values) -> str | None:
    assert context.spec.against is not None
    new = context.output(values)
    old = context.run(context.spec.against, context.inputs(values), what="the `against` script")
    if new.ok != old.ok:
        return f"script gives {new.describe()}\nagainst gives {old.describe()}"
    if not new.ok:
        return None
    new_json, old_json = context.engine.as_json(new), context.engine.as_json(old)
    if json.loads(new_json.data) == json.loads(old_json.data):
        return None
    return f"script gives {new_json.describe()}\nagainst gives {old_json.describe()}"


def properties(spec: Spec) -> Iterator[tuple[str, Failure]]:
    if not spec.allow_errors:
        yield "runs without errors", no_error
    if spec.output is not None:
        yield "output conforms to its type", output_type
    if spec.against is not None:
        yield "same output as `against`", equivalent
    for prop in spec.properties:
        yield prop.name, holds(prop.expr)


@dataclass(frozen=True)
class Outcome:
    name: str
    counterexample: Values | None = None
    reason: str = ""
    inputs: tuple[Input, ...] = ()
    output: Result | None = None

    @property
    def passed(self) -> bool:
        return self.counterexample is None


def check(spec: Spec, engine: Engine, *, examples: int, seed: int) -> Iterator[Outcome]:
    context = Context(spec, engine)
    inputs = st.fixed_dictionaries({i.name: strategy(i.type, i.format) for i in spec.inputs})
    config = settings(
        max_examples=examples,
        deadline=None,
        database=None,
        phases=[Phase.generate, Phase.shrink],
        suppress_health_check=list(HealthCheck),
    )
    for name, failure in properties(spec):
        try:
            values = find(
                inputs, lambda v, f=failure: f(context, v) is not None, settings=config, random=random.Random(seed)
            )
        except NoSuchExample:
            yield Outcome(name)
            continue
        reason = failure(context, values) or ""
        yield Outcome(name, values, reason, tuple(context.inputs(values)), context.output(values))
