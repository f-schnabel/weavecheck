from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from weavecheck.encode import dw_literal, encode
from weavecheck.formats import Format, UnsupportedType, strategy, validate
from weavecheck.limits import Limits
from weavecheck.types import Arr, Field, Lit, Obj, Opaque, Prim, Ref, Type, Union, from_description, mismatch
from weavecheck.values import Element, QName, Repeated, Tagged, Value, read_json, to_json

N, S = Prim("Number"), Prim("String")


TYPES = [
    Obj((Field("a", N), Field("b", Union((S, Prim("Null"))), optional=True))),
    Arr(Obj((Field("x", Arr(Prim("Boolean"))), Field("y", Prim("Date"))))),
    Prim("Any"),
    Prim("Object"),
    Union((Lit("a"), Lit(1))),
    Prim("Number", Limits.of((("exclusiveMinimum", 0), ("maximum", 1)))),
    Prim("Number", Limits.of((("multipleOf", 0.25), ("minimum", -2)))),
    Prim("String", Limits.of((("pattern", r"^[A-Z]{3}$"),))),
    Prim("String", Limits.of((("minLength", 2), ("maxLength", 3), ("pattern", "[0-9]")))),
    Arr(N, Limits.of((("minItems", 2), ("maxItems", 2)))),
]


@pytest.mark.parametrize("type_", TYPES)
@given(data=st.data())
def test_generated_values_conform(type_: Type, data: st.DataObject) -> None:
    assert mismatch(read_json(to_json(data.draw(strategy(type_, Format.JSON)))), type_) is None


def test_xml_repeats_array_items_as_elements() -> None:
    type_ = Obj((Field("r", Obj((Field("item", Arr(Obj((Field("id", N),)))), Field("note", Prim("Null"))))),))
    xml = encode({"r": {"item": [{"id": 1}, {"id": 2}], "note": None}}, type_, Format.XML).decode()
    assert xml.endswith("<r><item><id>1</id></item><item><id>2</id></item><note/></r>")


def test_csv_writes_header_and_empty_nulls() -> None:
    type_ = Arr(Obj((Field("a", N), Field("b", Union((S, Prim("Null")))))))
    assert encode([{"a": 1, "b": None}, {"a": 2, "b": "x,y"}], type_, Format.CSV) == b'a,b\n1,\n2,"x,y"\n'


def test_dw_literals_keep_dates_and_escape_interpolation() -> None:
    value: Value = {
        "a $b": [Tagged("Date", "2020-01-01"), "$(x)", 1.5e-7, None, Decimal("1E+400"), Tagged("Range", (1, 3))]
    }
    assert dw_literal(value) == '{"a \\$b": [|2020-01-01|, "\\$(x)", 1.5e-07, null, 1E+400, (1 to 3)]}'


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


RECURSIVE = {
    "kind": "Object",
    "name": "Tree",
    "fields": [
        {"key": "v", "optional": False, "type": {"kind": "Number"}},
        {"key": "kids", "optional": False, "type": {"kind": "Array", "item": {"kind": "Ref", "name": "Tree"}}},
    ],
}


def test_recursive_types_resolve_and_generate_finite_values() -> None:
    tree = from_description(RECURSIVE)
    assert isinstance(tree, Obj)
    kids = tree.fields[1].type
    assert isinstance(kids, Arr) and isinstance(kids.item, Ref) and kids.item.resolved() is tree

    @given(strategy(tree, Format.JSON))
    def conforms(value: Value) -> None:
        assert mismatch(read_json(to_json(value)), tree) is None

    conforms()


def test_xml_writes_attributes_namespaces_and_repeats() -> None:
    root: Value = {"r": {QName("a", "urn:x"): Repeated([Element(attributes={"id": 1}, value="x"), "y"])}}
    xml = encode(root, Obj(()), Format.XML).decode()
    assert xml.endswith('<r><ns0:a id="1" xmlns:ns0="urn:x">x</ns0:a><ns0:a>y</ns0:a></r>')


def test_range_needs_dataweave_values() -> None:
    with pytest.raises(UnsupportedType, match="application/dw"):
        validate(Prim("Range"), Format.JSON)
