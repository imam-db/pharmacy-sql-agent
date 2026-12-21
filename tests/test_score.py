import datetime as dt
from decimal import Decimal

import pytest

from evals.score import results_match

GOLD = [("JKT-01", Decimal("112381250.00")), ("BDG-01", Decimal("105064800.00"))]


def test_identical_results_match():
    assert results_match(GOLD, list(GOLD), mode="set")
    assert results_match(GOLD, list(GOLD), mode="ordered")


def test_row_order_matters_only_when_ordered():
    swapped = [GOLD[1], GOLD[0]]
    assert results_match(GOLD, swapped, mode="set")
    assert not results_match(GOLD, swapped, mode="ordered")


def test_column_order_is_ignored():
    flipped = [(net, code) for code, net in GOLD]
    assert results_match(GOLD, flipped, mode="set")
    assert results_match(GOLD, flipped, mode="ordered")


def test_number_types_and_float_noise_do_not_matter():
    got = [("JKT-01", 112381250), ("BDG-01", 105064800.00000001)]
    assert results_match(GOLD, got, mode="set")
    assert results_match([(0.1 + 0.2,)], [(Decimal("0.3"),)], mode="set")


def test_a_real_difference_is_a_mismatch():
    assert not results_match(GOLD, [("JKT-01", 112381250), ("BDG-01", 105064900)], mode="set")
    assert not results_match([(0.25,)], [(25.0,)], mode="set")  # fraction vs. percentage
    # One missing sale of Rp 5,000 in a total of Rp 7.9 billion must not pass as noise.
    assert not results_match([(7_919_080_365,)], [(7_919_075_365,)], mode="set")
    assert results_match([(7_919_080_365.0,)], [(7_919_080_365.000001,)], mode="set")


def test_extra_columns_are_allowed_missing_ones_are_not():
    wider = [("JKT-01", "Jakarta", 112381250, 1), ("BDG-01", "Bandung", 105064800, 2)]
    assert results_match(GOLD, wider, mode="set")
    assert results_match(GOLD, wider, mode="ordered")
    assert not results_match(GOLD, [("JKT-01",), ("BDG-01",)], mode="set")


def test_row_count_must_match():
    assert not results_match(GOLD, [GOLD[0]], mode="set")
    assert not results_match(GOLD, [*GOLD, ("SBY-01", 1)], mode="set")
    assert not results_match(GOLD, [], mode="set")


def test_duplicate_rows_are_counted():
    assert results_match([("a",), ("a",), ("b",)], [("a",), ("b",), ("a",)], mode="set")
    assert not results_match([("a",), ("a",), ("b",)], [("a",), ("b",), ("b",)], mode="set")


def test_columns_are_matched_by_value_even_when_several_look_alike():
    gold = [(1, 2), (2, 1), (3, 3)]
    assert results_match(gold, [(2, 1), (1, 2), (3, 3)], mode="set")  # same pairs
    assert not results_match(gold, [(1, 1), (2, 2), (3, 3)], mode="set")  # same column values, different pairs
    # Each gold column needs its own agent column.
    assert not results_match([(5, 5)], [(5, 7)], mode="set")
    assert results_match([(5, 5)], [(5, 7, 5)], mode="set")


def test_nulls_booleans_dates_and_strings():
    gold = [(None, True, dt.date(2025, 3, 1), "keras")]
    assert results_match(gold, [("keras", dt.date(2025, 3, 1), True, None)], mode="set")
    assert not results_match(gold, [(None, True, dt.date(2025, 3, 2), "keras")], mode="set")
    assert not results_match(gold, [(None, True, dt.date(2025, 3, 1), "Keras")], mode="set")  # strings are exact
    assert not results_match([(True,)], [(1,)], mode="set")  # a boolean is not a number
    assert not results_match([(None,)], [(0,)], mode="set")
    assert not results_match([("1",)], [(1,)], mode="set")


def test_datetime_and_date_are_different_values():
    assert results_match([(dt.datetime(2025, 3, 1, 8, 0),)], [(dt.datetime(2025, 3, 1, 8, 0),)], mode="set")
    assert not results_match([(dt.date(2025, 3, 1),)], [(dt.datetime(2025, 3, 1, 0, 0),)], mode="set")


def test_a_date_matches_its_yyyymmdd_key():
    gold = [(dt.date(2025, 12, 25), Decimal("22072000.00")), (dt.date(2025, 12, 26), Decimal("21842400.00"))]
    by_key = [(20251226, 21842400), (20251225, 22072000)]
    assert results_match(gold, by_key, mode="set")
    assert results_match(by_key, gold, mode="set")
    assert results_match(gold, [by_key[1], by_key[0]], mode="ordered")
    assert not results_match(gold, [(20251225, 22072000), (20251227, 21842400)], mode="set")
    assert not results_match([(dt.date(2025, 12, 25),)], [("2025-12-25",)], mode="set")  # a string is not a date
    assert not results_match([(dt.date(2025, 12, 25),)], [(20251225.5,)], mode="set")
    assert results_match([(dt.date(2025, 1, 23),)], [(20250123, 67790)], mode="first")


def test_empty_results_match_each_other():
    assert results_match([], [], mode="set")
    assert results_match([], [], mode="ordered")


def test_scalar_mode():
    gold = [(Decimal("8"),)]
    assert results_match(gold, [(8,)], mode="scalar")
    assert results_match(gold, [("stores", 8)], mode="scalar")  # one row with the value somewhere
    assert not results_match(gold, [(9,)], mode="scalar")
    assert not results_match(gold, [(8,), (8,)], mode="scalar")  # the answer must be one row
    assert not results_match(gold, [], mode="scalar")
    with pytest.raises(ValueError):
        results_match([(1, 2)], [(1, 2)], mode="scalar")


def test_first_mode_accepts_a_ranking_with_the_winner_on_top():
    gold = [("BDG-01",)]
    assert results_match(gold, [("BDG-01",)], mode="first")
    assert results_match(gold, [("BDG-01", 1281989690), ("JKT-01", 1275172830)], mode="first")
    assert not results_match(gold, [("JKT-01", 1275172830), ("BDG-01", 1281989690)], mode="first")
    assert not results_match(gold, [], mode="first")
    with pytest.raises(ValueError):
        results_match([("a",), ("b",)], [("a",)], mode="first")


def test_unknown_mode_is_an_error():
    with pytest.raises(ValueError):
        results_match(GOLD, GOLD, mode="fuzzy")
