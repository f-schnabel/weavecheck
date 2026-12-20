from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from weavecheck import dwl
from weavecheck.formats import Format, UnsupportedType, dw_literal, encode, strategy, validate
from weavecheck.types import Arr, Field, Lit, Obj, Opaque, Prim, Temporal, Type, Union, from_description, mismatch

N, S = Prim("Number"), Prim("String")


def test_reads_engine_descriptions() -> None:
    description = {
        "kind": "Object",
        "fields": [
            {"key": "a", "optional": True, "type": {"kind": "Array", "item": {"kind": "Number"}}},
            {"key": "b", "optional": False, "type": {"kind": "Union", "options": [{"kind": "Literal", "value": "x"}]}},
            {"key": "c", "optional": False, "type": {"kind": "Object", "fields": []}},
            {"key": "d", "optional": False, "type": {"kind": "Function"}},
        ],
    }
    assert from_description(description) == Obj(
        (
            Field("a", Arr(N), optional=True),
            Field("b", Union((Lit("x"),))),
            Field("c", Prim("Object")),
            Field("d", Opaque("Function")),
        )
    )


@pytest.mark.parametrize(
    ("value", "type_", "expected"),
    [
        ({"a": 1, "z": 2}, Obj((Field("a", N),)), None),
        ({}, Obj((Field("a", N, optional=True),)), None),
        ({}, Obj((Field("a", N),)), "$: missing key 'a'"),
        ({"a": [1, "2"]}, Obj((Field("a", Arr(N)),)), '$.a[1]: expected Number, got "2"'),
        (True, N, "$: expected Number, got true"),
        (True, Lit(1), "$: expected 1, got true"),
        ("2024-02-29", Prim("Date"), None),
        ("x", Opaque("Function"), None),
    ],
)
def test_mismatch(value: object, type_: Type, expected: str | None) -> None:
    assert mismatch(value, type_) == expected  # type: ignore[arg-type]


TYPES = [
    Obj((Field("a", N), Field("b", Union((S, Prim("Null"))), optional=True))),
    Arr(Obj((Field("x", Arr(Prim("Boolean"))), Field("y", Prim("Date"))))),
    Prim("Any"),
    Prim("Object"),
    Union((Lit("a"), Lit(1))),
]


@pytest.mark.parametrize("type_", TYPES)
@given(data=st.data())
def test_generated_values_conform(type_: Type, data: st.DataObject) -> None:
    assert mismatch(data.draw(strategy(type_, Format.JSON)), type_) is None


def test_xml_repeats_array_items_as_elements() -> None:
    type_ = Obj((Field("r", Obj((Field("item", Arr(Obj((Field("id", N),)))), Field("note", Prim("Null"))))),))
    xml = encode({"r": {"item": [{"id": 1}, {"id": 2}], "note": None}}, type_, Format.XML).decode()
    assert xml.endswith("<r><item><id>1</id></item><item><id>2</id></item><note/></r>")


def test_csv_writes_header_and_empty_nulls() -> None:
    type_ = Arr(Obj((Field("a", N), Field("b", Union((S, Prim("Null")))))))
    assert encode([{"a": 1, "b": None}, {"a": 2, "b": "x,y"}], type_, Format.CSV) == b'a,b\n1,\n2,"x,y"\n'


def test_dw_literals_keep_dates_and_escape_interpolation() -> None:
    value = {"a $b": [Temporal("2020-01-01"), "$(x)", 1.5e-7, None]}
    assert dw_literal(value) == '{"a \\$b": [|2020-01-01|, "\\$(x)", 1.5e-07, null]}'


@pytest.mark.parametrize(
    ("type_", "fmt"),
    [
        (Arr(N), Format.XML),  # no single root
        (Obj((Field("r", Arr(Arr(N))),)), Format.XML),
        (Arr(Obj((Field("a", Arr(N)),))), Format.CSV),
        (Obj((Field("f", Opaque("Function")),)), Format.JSON),
    ],
)
def test_rejects_unrepresentable_types(type_: Type, fmt: Format) -> None:
    with pytest.raises(UnsupportedType):
        validate(type_, fmt)


def test_reads_spec_directives(tmp_path: Path) -> None:
    path = tmp_path / "x.spec.dwl"
    path.write_text(
        "%dw 2.0\nimport * from types::A\ninput payload: {a: Array<\n  Number>} application/csv separator=';'\n"
        "input other application/json\noutput application/json\nfun f() = 1\n---\n(x) -> {}\n",
        encoding="utf-8",
    )
    source = dwl.Source.read(path)
    assert source.inputs() == [
        dwl.InputDirective("payload", "{a: Array<\n  Number>}", "application/csv", {"separator": ";"}),
        dwl.InputDirective("other", "Any", "application/json", {}),
    ]
    assert source.declarations() == "import * from types::A\n\n\n\nfun f() = 1"
    assert source.body == "\n(x) -> {}\n"


def test_lists_public_functions(tmp_path: Path) -> None:
    path = tmp_path / "M.dwl"
    path.write_text("%dw 2.0\nfun a(x: Number) = x\nprivate fun b() = 1\nfun c() = 1\nfun c(x: String) = x\n")
    assert dwl.Source.read(path).functions() == (["a"], ["c"])


def test_module_root_is_mule_resources(tmp_path: Path) -> None:
    module = tmp_path / "src/main/resources/lib/text/Strings.dwl"
    module.parent.mkdir(parents=True)
    root = dwl.module_root(module)
    assert root == (tmp_path / "src/main/resources").resolve()
    assert dwl.module_name(module, root) == "lib::text::Strings"
