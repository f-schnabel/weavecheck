from decimal import Decimal

import pytest

from weavecheck.values import Element, Repeated, Tagged, Value, read_json, to_json


def test_infinity_is_not_json() -> None:
    with pytest.raises(ValueError, match="Infinity"):
        read_json("[Infinity]")


def test_json_keeps_repeated_keys_and_exact_numbers() -> None:
    value: Value = {"a": Repeated([1, 2]), "n": Decimal("1E+400"), "d": Tagged("Date", "2020-02-29")}
    assert to_json(value) == '{"a": 1, "a": 2, "n": 1E+400, "d": "2020-02-29"}'


def test_tagged_json_wraps_objects_and_special_values() -> None:
    value: Value = {"$wc": Element(attributes={"id": 1}, value=Tagged("Range", (1, 2)))}
    assert to_json(value, tagged=True) == (
        '{"$wc": "Obj", "pairs": [{"k": "$wc", "a": {"$wc": "Obj", "pairs": [{"k": "id", "a": {"$wc": "Obj", '
        '"pairs": []}, "v": 1}]}, "v": {"$wc": "Range", "from": 1, "to": 2}}]}'
    )


def test_reads_integers_past_4300_digits() -> None:
    assert read_json("1" * 5000) == int("1" * 5000)
