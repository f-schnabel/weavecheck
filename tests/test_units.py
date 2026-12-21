from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from weavecheck import dwl
from weavecheck.encode import dw_literal, encode
from weavecheck.formats import Format, UnsupportedType, strategy, validate
from weavecheck.limits import Limits
from weavecheck.types import Arr, Field, Lit, Obj, Opaque, Prim, Ref, Type, Union, from_description, mismatch, show
from weavecheck.values import Element, QName, Repeated, Tagged, Value, read_json, to_json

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
    value = {"a $b": [Tagged("Date", "2020-01-01"), "$(x)", 1.5e-7, None, Decimal("1E+400"), Tagged("Range", (1, 3))]}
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
    assert source.positioned() == "%dw 2.0\nimport * from types::A\n\n\n\n\nfun f() = 1\n"  # same line numbers
    assert source.body == "\n(x) -> {}\n"


def test_lists_public_functions(tmp_path: Path) -> None:
    path = tmp_path / "M.dwl"
    path.write_text("%dw 2.0\nfun a(x: Number) = x\nprivate fun b() = 1\nfun c() = 1\nfun c(x: String) = x\n")
    assert dwl.Source.read(path).functions() == (["a"], ["c"])
    path.write_text('%dw 2.0\nfun a() = do {\n  fun local() = 1\n  ---\n  "fun s()"\n}\n// fun d()\nfun e() = 1\n')
    assert dwl.Source.read(path).functions() == (["a", "e"], [])


def test_reads_declared_signatures(tmp_path: Path) -> None:
    path = tmp_path / "M.dwl"
    path.write_text(
        "%dw 2.0\nfun id<T, N <: Number>(x: Array<T>, n: N = 1): {a: N} = x\n"
        "fun f(g: (Number) -> String, y, z: {a: Number} = {a: 1}) = y\n"
    )
    source = dwl.Source.read(path)
    assert source.signatures("id") == [
        dwl.Signature([dwl.Param("x", "Array<(Any)>", False), dwl.Param("n", "(Number)", True)], "{a: (Number)}")
    ]
    assert source.signatures("f") == [
        dwl.Signature(
            [
                dwl.Param("g", "(Number) -> String", False),
                dwl.Param("y", None, False),
                dwl.Param("z", "{a: Number}", True),
            ],
            None,
        )
    ]


def test_module_root_is_mule_resources(tmp_path: Path) -> None:
    module = tmp_path / "src/main/resources/lib/text/Strings.dwl"
    module.parent.mkdir(parents=True)
    root = dwl.module_root(module)
    assert root == (tmp_path / "src/main/resources").resolve()
    assert dwl.module_name(module, root) == "lib::text::Strings"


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
    def conforms(value: object) -> None:
        assert mismatch(read_json(to_json(value)), tree) is None  # type: ignore[arg-type]

    conforms()


def test_reads_attributes_repetition_and_wildcard_keys() -> None:
    description = {
        "kind": "Object",
        "fields": [
            {
                "key": "a",
                "namespace": "urn:x",
                "optional": False,
                "repeated": True,
                "attributes": [{"key": "id", "optional": True, "type": {"kind": "Number"}}],
                "type": {"kind": "String"},
            },
            {"key": "_", "optional": False, "type": {"kind": "Boolean"}},
        ],
    }
    assert from_description(description) == Obj(
        (Field("a", S, repeated=True, namespace="urn:x", attributes=(Field("id", N, optional=True),)),),
        rest=Field("_", Prim("Boolean")),
    )


@pytest.mark.parametrize(
    ("text", "type_", "expected"),
    [
        ('{"a": 1, "a": 2}', Obj((Field("a", N, repeated=True),)), None),
        ('{"a": 1, "a": 2}', Obj((Field("a", N),)), "$: key 'a' occurs 2 times"),
        ('{"a": 1, "b": "x"}', Obj((Field("a", N),), rest=Field("_", N)), '$.b: expected Number, got "x"'),
        ('{"a": 1}', Obj((Field("a", N),), rest=Field("_", N)), "$: needs a key besides ['a']"),
        ("{}", Obj((), rest=Field("_", N, optional=True)), None),
        ('"1893-01-01T00:53:28+00:53:28"', Prim("DateTime"), None),
        ("[1E+400, 0.1]", Arr(N), None),
        ("1.0", Lit(1), None),
        ('"P1Y2M"', Prim("Period"), None),
    ],
)
def test_mismatch_on_engine_json(text: str, type_: Type, expected: str | None) -> None:
    assert mismatch(read_json(text), type_) == expected


def test_infinity_is_not_json() -> None:
    with pytest.raises(ValueError, match="Infinity"):
        read_json("[Infinity]")


def test_json_keeps_repeated_keys_and_exact_numbers() -> None:
    value = {"a": Repeated([1, 2]), "n": Decimal("1E+400"), "d": Tagged("Date", "2020-02-29")}
    assert to_json(value) == '{"a": 1, "a": 2, "n": 1E+400, "d": "2020-02-29"}'


def test_tagged_json_wraps_objects_and_special_values() -> None:
    value = {"$wc": Element(attributes={"id": 1}, value=Tagged("Range", (1, 2)))}
    assert to_json(value, tagged=True) == (
        '{"$wc": "Obj", "pairs": [{"k": "$wc", "a": {"$wc": "Obj", "pairs": [{"k": "id", "a": {"$wc": "Obj", '
        '"pairs": []}, "v": 1}]}, "v": {"$wc": "Range", "from": 1, "to": 2}}]}'
    )


def test_xml_writes_attributes_namespaces_and_repeats() -> None:
    root = {"r": {QName("a", "urn:x"): Repeated([Element(attributes={"id": 1}, value="x"), "y"])}}
    xml = encode(root, Obj(()), Format.XML).decode()
    assert xml.endswith('<r><ns0:a id="1" xmlns:ns0="urn:x">x</ns0:a><ns0:a>y</ns0:a></r>')


def test_range_needs_dataweave_values() -> None:
    with pytest.raises(UnsupportedType, match="application/dw"):
        validate(Prim("Range"), Format.JSON)


def test_reads_integers_past_4300_digits() -> None:
    assert read_json("1" * 5000) == int("1" * 5000)


def _obj(**fields: str) -> dict:
    keys = [{"key": k.rstrip("_"), "optional": k.endswith("_"), "type": {"kind": t}} for k, t in fields.items()]
    return {"kind": "Object", "fields": keys}


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ([_obj(a="Number"), _obj(a="String")], "{a: Number | String}"),  # DataWeave accepts either
        ([_obj(a_="Number"), _obj(a="String")], "{a: Number | String}"),  # required if either requires it
        (
            [{"kind": "Union", "options": [_obj(a="Number"), _obj(b="String")]}, _obj(c_="Boolean")],
            "{a: Number, c?: Boolean} | {b: String, c?: Boolean}",
        ),
        ([_obj(), _obj(a="Number")], "{a: Number}"),
        ([{"kind": "String"}, {"kind": "Any"}], "String"),
        ([{"kind": "Number"}, {"kind": "Literal", "value": 1}], "1"),
        ([{"kind": "String"}, {"kind": "Number"}], "empty intersection"),
        ([{"kind": "Function"}, _obj(a="Number")], "intersection"),
    ],
)
def test_intersections(options: list[dict], expected: str) -> None:
    assert show(from_description({"kind": "Intersection", "options": options})) == expected


@pytest.mark.parametrize(
    ("value", "limits", "broken"),
    [
        (0, (("minimum", 0),), None),
        (0, (("exclusiveMinimum", 0),), "lower bound"),
        (Decimal("1E+400"), (("multipleOf", 0.25),), None),
        (Decimal("0.3"), (("multipleOf", 0.25),), "multipleOf 0.25"),
        ("😀", (("maxLength", 1),), "upper bound"),  # UTF-16 units, as DataWeave's sizeOf
        ("ABC\n", (("pattern", "^[A-Z]{3}$"),), "pattern ^[A-Z]{3}$"),  # `$`: end of text, as in JSON Schema
        ("xABCx", (("pattern", "[A-Z]{3}"),), None),  # unanchored
        ([1], (("minItems", 2),), "lower bound"),
        (5, (("maximum", 9), ("maximum", 4)), "upper bound"),  # the strictest of an intersection's
    ],
)
def test_limits(value: Value, limits: tuple, broken: str | None) -> None:
    assert Limits.of(limits).violation(value) == broken


def test_reads_limits_from_metadata() -> None:
    number = from_description({"kind": "Number", "metadata": {"minimum": 0, "format": "#", "maxLength": 3}})
    assert number == Prim("Number", Limits.of((("minimum", 0),)))  # other metadata and other kinds' keywords: ignored
    assert show(number) == "Number {minimum: 0}"
    empty = from_description({"kind": "Number", "metadata": {"minimum": 2, "exclusiveMaximum": 2}})
    java = from_description({"kind": "String", "metadata": {"pattern": r"\p{Alpha}"}})
    assert isinstance(empty, Opaque) and "no value is in range" in empty.name
    assert isinstance(java, Opaque) and "not a Python regex" in java.name
