from decimal import Decimal
from typing import Any

import pytest

from weavecheck.limits import Keywords, Limits
from weavecheck.types import Arr, Field, Lit, Obj, Opaque, Prim, Type, Union, from_description, mismatch, show
from weavecheck.values import Value, read_json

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
def test_mismatch(value: Value, type_: Type, expected: str | None) -> None:
    assert mismatch(value, type_) == expected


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


def _obj(**fields: str) -> dict[str, Any]:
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
def test_intersections(options: list[dict[str, Any]], expected: str) -> None:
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
def test_limits(value: Value, limits: Keywords, broken: str | None) -> None:
    assert Limits.of(limits).violation(value) == broken


def test_reads_limits_from_metadata() -> None:
    number = from_description({"kind": "Number", "metadata": {"minimum": 0, "format": "#", "maxLength": 3}})
    assert number == Prim("Number", Limits.of((("minimum", 0),)))  # other metadata and other kinds' keywords: ignored
    assert show(number) == "Number {minimum: 0}"
    empty = from_description({"kind": "Number", "metadata": {"minimum": 2, "exclusiveMaximum": 2}})
    java = from_description({"kind": "String", "metadata": {"pattern": r"\p{Alpha}"}})
    assert isinstance(empty, Opaque) and "no value is in range" in empty.name
    assert isinstance(java, Opaque) and "not a Python regex" in java.name
