"""End-to-end runs of the bundled examples; need DataWeave jars in `WEAVECHECK_DW_LIB`."""

import os
from collections.abc import Iterator
from pathlib import Path

import pytest

from weavecheck.check import check
from weavecheck.engine import Engine, find_lib
from weavecheck.spec import load

EXAMPLES = Path(__file__).parents[1] / "examples"
pytestmark = pytest.mark.skipif(not os.environ.get("WEAVECHECK_DW_LIB"), reason="WEAVECHECK_DW_LIB not set")


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    with Engine(find_lib(None)) as running:
        yield running


def failures(engine: Engine, spec: str) -> dict[str, str]:
    outcomes = check(load(EXAMPLES / spec), engine, examples=100, seed=0)
    return {o.name: o.reason for o in outcomes if not o.passed}


def test_finds_single_element_and_empty_xml_bugs(engine: Engine) -> None:
    found = failures(engine, "orders-xml/transform.toml")
    assert "map" in found["runs without errors"]  # one <order> reads as an object, not an array
    assert found["output conforms to its type"].endswith("got null")  # no <order> at all
    assert set(found) == {"runs without errors", "output conforms to its type", "one row per order"}


def test_fixed_script_holds(engine: Engine) -> None:
    assert failures(engine, "orders-xml/fixed.toml") == {}


def test_finds_refactor_difference(engine: Engine) -> None:
    found = failures(engine, "refactor/refactor.toml")
    assert found == {
        "same output as `against`": "script gives application/json: []\nagainst gives application/json: [null]"
    }
