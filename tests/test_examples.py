"""End-to-end runs of the bundled examples; DataWeave jars from `WEAVECHECK_DW_LIB` or downloaded."""

from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from weavecheck import dwl, report
from weavecheck.check import check
from weavecheck.engine import Engine, find_lib
from weavecheck.targets import FunctionTarget, Runner, Values, function_targets, spec_target
from weavecheck.values import Repeated, Tagged

EXAMPLES = Path(__file__).parents[1] / "examples"


@pytest.fixture(scope="module")
def runner() -> Iterator[Runner]:
    roots = [EXAMPLES / "orders-xml", EXAMPLES / "modules", EXAMPLES / "feed-xml"]
    with Engine(find_lib(None), roots) as engine:
        yield Runner(engine)


def failures(runner: Runner, spec: str, against: str | None = None) -> dict[str, str]:
    target = spec_target(runner, EXAMPLES / spec, EXAMPLES / against if against else None)
    return {o.name: o.reason or "" for o in check(target, runner, examples=100, seed=0) if not o.passed}


def function_targets_of(runner: Runner, module: str) -> list[FunctionTarget]:
    """A module's function targets in `examples/modules`, without the skipped functions' notes."""
    found = function_targets(runner, EXAMPLES / f"modules/{module}.dwl", EXAMPLES / "modules")
    return [t for t in found if isinstance(t, FunctionTarget)]


def test_finds_single_element_and_empty_xml_bugs(runner: Runner) -> None:
    found = failures(runner, "orders-xml/transform.spec.dwl")
    assert set(found) == {"runs without errors", "output is Array<{id: Number, customer: String}>"}
    assert "map" in found["runs without errors"]  # one <order> reads as an object, not an array
    assert found["output is Array<{id: Number, customer: String}>"].endswith("got null")  # no <order> at all


def test_fixed_script_holds(runner: Runner) -> None:
    assert failures(runner, "orders-xml/fixed.spec.dwl") == {}


def test_native_readers(runner: Runner, tmp_path: Path) -> None:
    path = tmp_path / "readers.spec.dwl"
    path.write_text(r"""%dw 2.0
input obj: {items: Array<Number>, enabled: Boolean, nil: Null} application/java
input note: String text/plain
input data: Binary application/octet-stream
input form: {q: String, tag*: String} application/x-www-form-urlencoded
input upload: {parts: {file: {content: Binary}, note: {content: String}}} multipart/form-data boundary="wc"
input doc: {id: String, active: Boolean} application/x-yaml
input records: Array<{id: String}> application/ndjson
input csvRows: Array<{name: String}> text/csv
input xmlDoc: {root: String} text/xml
---
() -> {
    "native Java": obj.^class == "java.util.LinkedHashMap" and obj.items[0] == 1.234567890123456789
        and obj.enabled and obj.nil == null,
    "plain": note == "é\r\n--wc\r\n",
    "binary": data is Binary and (data as String {base: "64"}) == "AP8=",
    "form": form.q == "x & é=+" and form.*tag == ["one", "two"],
    "upload": upload.parts.file.content is Binary and upload.parts.file.content == data
        and upload.parts.note.content == note,
    "yaml": doc.id == "001" and doc.active,
    "ndjson": records == [{id: "a\nb"}, {id: "2"}],
    "aliases": csvRows[0].name == "a,b" and xmlDoc.root == "<"
}
""")
    target = spec_target(runner, path, None)
    binary = Tagged("Binary", "AP8=")
    note = "é\r\n--wc\r\n"
    values: Values = {
        "obj": {"items": [Decimal("1.234567890123456789")], "enabled": True, "nil": None},
        "note": note,
        "data": binary,
        "form": {"q": "x & é=+", "tag": Repeated(["one", "two"])},
        "upload": {"parts": {"file": {"content": binary}, "note": {"content": note}}},
        "doc": {"id": "001", "active": True},
        "records": [{"id": "a\nb"}, {"id": "2"}],
        "csvRows": [{"name": "a,b"}],
        "xmlDoc": {"root": "<"},
    }
    checks = target.checks(runner, values)
    assert checks and len(checks) == 8 and not any(checks.values()), checks


def test_untyped_input_defaults_and_multipart_shorthand(runner: Runner, tmp_path: Path) -> None:
    path = tmp_path / "formats.spec.dwl"
    path.write_text("""%dw 2.0
input text text/plain
input data application/octet-stream
input form application/x-www-form-urlencoded
input upload: {note: String, photo: Binary, order: {id: Number}} multipart/form-data
input rows application/x-ndjson
input doc: {amount: Number, name: String} application/yaml
---
() -> {
    "text": text is String,
    "binary": data is Binary,
    "form": form is Object,
    "multipart": upload.parts.note.content is String and upload.parts.photo.content is Binary
        and upload.parts.order.content.id is Number,
    "ndjson": rows is Array,
    "yaml": doc.amount is Number and doc.name is String
}
""")
    outcomes = check(spec_target(runner, path, None), runner, examples=25, seed=0)
    assert len(outcomes) == 6 and all(o.passed for o in outcomes), outcomes


def test_binary_counterexample_is_saved_verbatim(runner: Runner, tmp_path: Path) -> None:
    path = tmp_path / "bytes.spec.dwl"
    path.write_text("%dw 2.0\ninput data: Binary application/octet-stream\n---\n() -> {empty: sizeOf(data) == 0}")
    [failed] = check(spec_target(runner, path, None), runner, examples=30, seed=0)
    assert failed.name == "empty" and not failed.passed
    assert "base64:" in "\n".join(report.details(failed))
    report.save(failed, tmp_path)
    assert (tmp_path / "empty/data.bin").read_bytes() == failed.inputs[0].data != b""


def test_against_binds_old_output(runner: Runner) -> None:
    assert failures(runner, "refactor/new.spec.dwl", "refactor/old.dwl") == {"same as old": "is false"}


def test_module_spec_without_script(runner: Runner) -> None:
    assert failures(runner, "modules/Strings.spec.dwl") == {"no leading dash": "is false"}


def test_module_functions_from_signatures(runner: Runner) -> None:
    path = EXAMPLES / "modules/Strings.dwl"
    targets = list(function_targets(runner, path, dwl.module_root(path)))
    shout = next(t for t in targets if isinstance(t, FunctionTarget) and t.function == "shout")  # untyped: Any
    assert "'++'" in next(o.reason or "" for o in check(shout, runner, examples=100, seed=0) if not o.passed)
    percent = next(t for t in targets if isinstance(t, FunctionTarget) and t.function == "percent")
    [failed] = [o for o in check(percent, runner, examples=100, seed=0) if not o.passed]
    assert "Division by zero" in (failed.reason or "")
    assert [i.name for i in failed.inputs] == ["part", "total"]


def test_new_types_from_signatures(runner: Runner) -> None:
    found_targets = function_targets(runner, EXAMPLES / "modules/Calendar.dwl", EXAMPLES / "modules")
    targets = {t.function: t for t in found_targets if isinstance(t, FunctionTarget)}
    found = {o.name: o for o in check(targets["due"], runner, examples=100, seed=0) if not o.passed}
    assert "Unsupported unit" in (found["runs without errors"].reason or "")
    for name in ("totalSize", "inZone"):  # recursive type; time zones with second offsets (LMT)
        assert all(o.passed for o in check(targets[name], runner, examples=100, seed=0)), name


def test_xml_attributes_and_repeated_keys(runner: Runner) -> None:
    found = failures(runner, "feed-xml/titles.spec.dwl")
    assert found == {"output is Array<{id: Number, title: String}>": "$[0].title: expected String, got null"}


def test_generic_and_any_parameters_are_tested(runner: Runner) -> None:
    found = function_targets_of(runner, "Generics")
    names = ["Generics::between", "Generics::describe", "Generics::first", "Generics::larger"]
    names += ["Generics::size(Null)", "Generics::size(String)"]
    assert sorted(t.name for t in found) == names
    for target in found:
        assert all(o.passed for o in check(target, runner, examples=100, seed=0)), target


def test_worker_spill_folder_is_removed() -> None:
    with Engine(find_lib(None)) as engine:
        folder = engine.tmp
        assert folder is not None and folder.is_dir()
    assert not folder.exists()


def test_finds_easter_on_march_31(runner: Runner) -> None:
    [target] = function_targets_of(runner, "Holidays")
    [failed] = [o for o in check(target, runner, examples=100, seed=0) if not o.passed]
    assert "-03-00) to Date" in (failed.reason or "")


def test_overloads_with_imported_types(runner: Runner) -> None:
    found = function_targets_of(runner, "Trees")
    assert [t.name for t in found] == [
        "Trees::count(Tree)",
        "Trees::count(Array<Tree>)",
    ]
    for target in found:
        assert all(o.passed for o in check(target, runner, examples=100, seed=0)), target


def test_intersection_parameters(runner: Runner) -> None:
    found = function_targets(runner, EXAMPLES / "modules/Blocks.dwl", EXAMPLES / "modules")
    failed = {
        t.function
        for t in found
        if isinstance(t, FunctionTarget)
        for o in check(t, runner, examples=100, seed=0)
        if not o.passed
    }
    assert failed == {"label"}  # generated values are Sections to DataWeave (`checked`, `focus`)


def test_metadata_limits_arguments_and_results(runner: Runner) -> None:
    found = function_targets(runner, EXAMPLES / "modules/Pricing.dwl", EXAMPLES / "modules")
    failed = {
        (t.function, o.name, o.reason)
        for t in found
        if isinstance(t, FunctionTarget)
        for o in check(t, runner, examples=100, seed=0)
        if not o.passed
    }
    assert failed == {
        (
            "discount",
            "returns Number {minimum: 0, multipleOf: 1}",
            "$: expected Number {minimum: 0, multipleOf: 1}, got 0.99",
        )
    }


def test_assume_skips_inputs(runner: Runner) -> None:
    found = failures(runner, "stays/nights.spec.dwl")
    assert found == {"at least one night": "is false", "nights are the days between": "is false"}
    target = spec_target(runner, EXAMPLES / "stays/nights.spec.dwl", None)
    [first, *_] = [o for o in check(target, runner, examples=100, seed=0) if not o.passed]
    assert first.counterexample == {
        "payload": {"checkIn": Tagged("Date", "2000-01-01"), "checkOut": Tagged("Date", "2000-02-01")}
    }


def test_assume_false_for_every_input(runner: Runner, tmp_path: Path) -> None:
    spec = tmp_path / "never.spec.dwl"
    spec.write_text("%dw 2.0\ninput n: Number application/json\nvar assume = false\n---\n() -> {small: n < 10}\n")
    [outcome] = check(spec_target(runner, spec, None), runner, examples=50, seed=0)
    assert outcome.name == "assume holds for some inputs" and not outcome.passed


def test_spec_errors_point_at_spec_lines(runner: Runner, tmp_path: Path) -> None:
    spec = tmp_path / "plus.spec.dwl"
    spec.write_text(
        "%dw 2.0\ninput n: Number application/json\noutput application/json\nvar assume =\n  n.x > 1\n"
        '---\n() -> {\n  "ok": n + "x" == 1\n}\n'
    )
    [outcome] = check(spec_target(runner, spec, None), runner, examples=5, seed=0)
    assert "\n5|   n.x > 1\n" in (outcome.reason or "")
    spec.write_text(spec.read_text().replace("var assume =\n  n.x > 1\n", ""))
    [outcome] = check(spec_target(runner, spec, None), runner, examples=5, seed=0)
    assert '\n6|   "ok": n + "x" == 1\n' in (outcome.reason or "")
