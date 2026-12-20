import pytest
from hypothesis import given
from hypothesis import strategies as st

from weavecheck.formats import Format, UnsupportedType, encode, strategy, validate
from weavecheck.types import Arr, Field, Lit, Obj, Prim, TypeSyntaxError, Union, mismatch, parse_aliases, parse_type


def test_parses_nested_types() -> None:
    assert parse_type('{| a?: Array<Number | "x">, "b c": Null |}') == Obj(
        (Field("a", Arr(Union((Prim("Number"), Lit("x")))), optional=True), Field("b c", Prim("Null"))), closed=True
    )


def test_aliases_build_on_earlier_ones() -> None:
    aliases = parse_aliases({"Id": "Number", "Item": "{id: Id}"})
    assert parse_type("Array<Item>", aliases) == Arr(Obj((Field("id", Prim("Number")),)))


@pytest.mark.parametrize("text", ["Array<", "{a Number}", "Foo", "Number Number"])
def test_rejects_bad_syntax(text: str) -> None:
    with pytest.raises(TypeSyntaxError):
        parse_type(text)


@pytest.mark.parametrize(
    ("value", "type_", "expected"),
    [
        ({"a": 1, "z": 2}, "{a: Number}", None),
        ({"a": 1, "z": 2}, "{| a: Number |}", "$: unexpected key 'z' in closed object"),
        ({}, "{a?: Number}", None),
        ({"a": [1, "2"]}, "{a: Array<Number>}", '$.a[1]: expected Number, got "2"'),
        (True, "Number", "$: expected Number, got true"),
        (1, "1 | 2", None),
        (1.0, "1", "$: expected 1, got 1.0"),
        ("2024-02-29", "Date", None),
    ],
)
def test_mismatch(value: object, type_: str, expected: str | None) -> None:
    assert mismatch(value, parse_type(type_)) == expected  # type: ignore[arg-type]


TYPES = ["{a: Number, b?: String | Null}", "Array<{x: Array<Boolean>, y: Date}>", "Any", "Object", '"a" | 1']


@pytest.mark.parametrize("text", TYPES)
@given(data=st.data())
def test_generated_json_values_conform(text: str, data: st.DataObject) -> None:
    type_ = parse_type(text)
    assert mismatch(data.draw(strategy(type_, Format.JSON)), type_) is None


def test_xml_repeats_array_items_as_elements() -> None:
    type_ = parse_type("{r: {item: Array<{id: Number}>, note: String | Null}}")
    value = {"r": {"item": [{"id": 1}, {"id": 2}], "note": None}}
    assert (
        encode(value, type_, Format.XML)
        .decode()
        .endswith("<r><item><id>1</id></item><item><id>2</id></item><note/></r>")
    )


def test_csv_writes_header_and_empty_nulls() -> None:
    type_ = parse_type("Array<{a: Number, b: String | Null}>")
    assert encode([{"a": 1, "b": None}, {"a": 2, "b": "x,y"}], type_, Format.CSV) == b'a,b\n1,\n2,"x,y"\n'


@pytest.mark.parametrize(
    ("text", "fmt"),
    [
        ("Array<Number>", Format.XML),  # no single root
        ("{r: Array<Array<Number>>}", Format.XML),
        ("{r: {a: Array<Array<Number>>}}", Format.XML),
        ("Array<{a: Array<Number>}>", Format.CSV),
        ("{a: Number}", Format.CSV),
    ],
)
def test_rejects_unrepresentable_types(text: str, fmt: Format) -> None:
    with pytest.raises(UnsupportedType):
        validate(parse_type(text), fmt)
