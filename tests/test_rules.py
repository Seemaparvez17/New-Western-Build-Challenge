"""What each rule may change, and what it must refuse to guess."""

from collections import Counter

import pytest

from app.engine.rules import clean_address, clean_city, clean_number, clean_zip, date_conventions, read_date

from .conftest import TODAY


@pytest.mark.parametrize("text, expected", [
    ("696 Poplar Lane", "696 Poplar Ln"),
    ("  8302  ASH AVE ", "8302 Ash Ave"),
    ("100 N. Main Street", "100 N Main St"),
    ("5 Court Street", "5 Court St"),            # only the last street word is shortened
    ("410 Cypress Rd Apt 2", "410 Cypress Rd Unit 2"),
    ("410 Cypress Road #2", "410 Cypress Rd Unit 2"),
])
def test_addresses_are_written_one_way(text, expected):
    assert clean_address(text)[0] == expected


@pytest.mark.parametrize("text", ["", "TBD", "Main Street", "12"])
def test_unusable_addresses_are_refused(text):
    assert clean_address(text)[0] is None


@pytest.mark.parametrize("text, state, expected", [
    ("75236", "TX", "75236"), ("75236-9363", "TX", "75236"), ("75236.0", "TX", "75236"),
    ("2139", "MA", "02139"),                      # a spreadsheet ate the zero
    ("6414", "MO", None),                         # Missouri ZIPs never start with zero, so this is cut short
    ("30301", "TX", None), ("", "TX", None),
])
def test_zip(text, state, expected):
    assert clean_zip(text, state)[0] == expected


@pytest.mark.parametrize("name, text, expected", [
    ("list_price", "$144,000.0", 144000), ("list_price", "$189K", 189000), ("sqft", "2,630 sqft", 2630),
    ("baths", "2.5", 2.5), ("list_price", "12", None), ("list_price", "9999999", None), ("sqft", "120", None),
    ("sqft", "45000", None), ("beds", "N/A", None), ("beds", "2.5", None), ("list_price", "call me", None),
])
def test_numbers(name, text, expected):
    assert clean_number(name, text, TODAY)[0] == expected


def test_city_spelling_is_corrected_only_toward_a_close_match():
    assert clean_city("Kansas Cty", "MO", Counter())[0] == "Kansas City"
    assert clean_city("Ft Worth", "TX", Counter())[0] == "Fort Worth"
    assert clean_city("Waco", "TX", Counter())[0] == "Waco"


def test_ambiguous_date_needs_evidence_from_the_file():
    assert read_date("03-04-2026", {})[1] == "ambiguous_date"
    day_first = [f"{d}-11-2026" for d in range(13, 18)]
    learned = date_conventions(day_first)
    assert read_date("03-04-2026", learned)[0].isoformat() == "2026-04-03"
    assert date_conventions(day_first + ["11-25-2026"]) == {}      # mixed evidence teaches nothing


def test_future_dates_are_not_believed(clean):
    row, = clean({"listed_date": "2027-02-01"})
    assert row.clean["listed_date"] is None and row.problem_for("listed_date").rule == "future_date"


def test_a_lost_zero_is_caught_by_comparing_with_the_after_repair_value(clean):
    row, = clean({"list_price": "20000"})
    assert row.clean["list_price"] is None
    assert row.problem_for("list_price").rule == "suspicious_price"


def test_every_change_keeps_the_original(clean):
    row, = clean({"list_price": "$200,000", "city": "DALLAS"})
    assert {(f.field, f.before, f.after) for f in row.fixes} >= {
        ("list_price", "$200,000", 200000), ("city", "DALLAS", "Dallas")}
    assert row.raw["list_price"] == "$200,000"
