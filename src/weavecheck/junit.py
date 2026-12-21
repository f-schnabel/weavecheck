"""JUnit XML reports, for CI systems: a test suite per target, a test case per check."""

from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from weavecheck.check import Outcome


@dataclass(frozen=True)
class Suite:
    name: str
    outcomes: list[Outcome]
    seconds: float


def write(suites: list[Suite], path: Path) -> None:
    root = ET.Element("testsuites", name="weavecheck")
    for suite in suites:
        failures = sum(not o.passed for o in suite.outcomes)
        element = ET.SubElement(
            root,
            "testsuite",
            name=suite.name,
            tests=str(len(suite.outcomes)),
            failures=str(failures),
            time=f"{suite.seconds:.3f}",
        )
        for outcome in suite.outcomes:
            case = ET.SubElement(element, "testcase", classname=suite.name, name=outcome.name)
            if not outcome.passed:
                failure = ET.SubElement(case, "failure", message=(outcome.reason or "").splitlines()[0][:200])
                failure.text = _details(outcome)
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)


def _details(outcome: Outcome) -> str:
    lines = [outcome.reason or ""] + (["", "minimal input:"] if outcome.inputs else [])
    for item in outcome.inputs:
        lines += [f"{item.name} ({item.mime}):", item.data.decode(errors="replace")]
    if outcome.output is not None and outcome.output.ok:
        lines += ["", f"output: {outcome.output.describe()}"]
    return "\n".join(lines)
