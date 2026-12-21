"""Searches for inputs that fail a target's checks with Hypothesis, shrinking each failure to a minimal input.

Each search looks for any failure not reported yet; its minimal input reports every new failure it shows. Searches
repeat until none finds another, so each failing check gets its own counterexample.
"""

import random
from dataclasses import dataclass

from hypothesis import HealthCheck, Phase, find, reject, settings
from hypothesis.errors import NoSuchExample, Unsatisfiable

from weavecheck.engine import Input, Result
from weavecheck.targets import Runner, Target, Values

MAX_SEARCHES = 10
ASSUMED = "assume holds for some inputs"


@dataclass(frozen=True)
class Outcome:
    name: str
    reason: str | None = None  # None: held on every example
    counterexample: Values | None = None
    inputs: tuple[Input, ...] = ()
    output: Result | None = None

    @property
    def passed(self) -> bool:
        return self.reason is None


def check(target: Target, runner: Runner, *, examples: int, seed: int) -> list[Outcome]:
    seen: dict[str, None] = {}
    reported: dict[str, Outcome] = {}
    tried = kept = 0

    def new_failure(values: Values) -> bool:
        nonlocal tried, kept
        tried += 1
        checks = target.checks(runner, values)
        if checks is None:
            reject()  # outside the spec's `assume`: neither searched nor shrunk to
        kept += 1
        seen.update(dict.fromkeys(checks))
        return any(reason is not None and name not in reported for name, reason in checks.items())

    config = settings(
        max_examples=examples,
        deadline=None,
        database=None,
        phases=[Phase.generate, Phase.shrink],
        suppress_health_check=list(HealthCheck),
    )
    for search in range(MAX_SEARCHES):
        try:
            values = find(target.strategy(), new_failure, settings=config, random=random.Random(seed + search))
        except NoSuchExample, Unsatisfiable:
            break
        inputs, output = tuple(target.shown(values)), target.output(runner, values)
        for name, reason in (target.checks(runner, values) or {}).items():
            if reason is not None and name not in reported:
                reported[name] = Outcome(name, reason, values, inputs, output)
    outcomes = [reported.get(name, Outcome(name)) for name in seen]
    if target.assumes and not kept:
        why = f"assume was false for all {tried} generated inputs: restrict the input types instead"
        outcomes.append(Outcome(ASSUMED, why))
    return outcomes
