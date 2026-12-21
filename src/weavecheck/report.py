"""Reporting outcomes: on the console, as saved counterexamples, and as JUnit XML for CI systems (a test suite per
target, a test case per check)."""

import base64
import json
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

from weavecheck.check import Outcome
from weavecheck.formats import EXTENSIONS, Format
from weavecheck.values import plain


def details(outcome: Outcome) -> list[str]:
    """A failure's reason, minimal input and output."""
    lines = (outcome.reason or "").splitlines() + (["minimal input:"] if outcome.inputs else [])
    for item in outcome.inputs:
        lines.append(f"  {item.name} ({item.mime}):")
        if item.mime == Format.BINARY:
            lines.append(f"    base64: {base64.b64encode(item.data).decode()}")
        elif item.mime == Format.TEXT:
            lines.append(f"    {json.dumps(item.data.decode(), ensure_ascii=False)}")
        else:
            lines += [f"    {line}" for line in item.data.decode(errors="replace").splitlines() or [""]]
    if outcome.output is not None and outcome.output.ok:
        lines.append(f"output: {outcome.output.describe()}")
    return lines


def show(outcome: Outcome) -> None:
    print(f"  {'ok  ' if outcome.passed else 'FAIL'}  {outcome.name}")
    if not outcome.passed:
        for line in details(outcome):
            print(f"        {line}")


def save(outcome: Outcome, folder: Path) -> None:
    """Writes a counterexample's inputs (one file each), the reason and the generated values."""
    target = folder / ("".join(c if c.isalnum() else "-" for c in outcome.name).strip("-") or "check")
    target.mkdir(parents=True, exist_ok=True)
    for item in outcome.inputs:
        (target / f"{item.name}.{EXTENSIONS.get(Format(item.mime), 'txt')}").write_bytes(item.data)
    (target / "reason.txt").write_text(f"{outcome.reason}\n", encoding="utf-8", newline="\n")
    (target / "values.json").write_text(
        json.dumps(plain(outcome.counterexample), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n"
    )


@dataclass(frozen=True)
class Suite:
    name: str
    outcomes: list[Outcome]
    seconds: float


def write_junit(suites: list[Suite], path: Path) -> None:
    root = ET.Element("testsuites", name="weavecheck")
    for suite in suites:
        element = ET.SubElement(
            root,
            "testsuite",
            name=suite.name,
            tests=str(len(suite.outcomes)),
            failures=str(sum(not o.passed for o in suite.outcomes)),
            time=f"{suite.seconds:.3f}",
        )
        for outcome in suite.outcomes:
            case = ET.SubElement(element, "testcase", classname=suite.name, name=outcome.name)
            if not outcome.passed:
                failure = ET.SubElement(case, "failure", message=(outcome.reason or "").splitlines()[0][:200])
                failure.text = "\n".join(details(outcome))
    path.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(root)
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
