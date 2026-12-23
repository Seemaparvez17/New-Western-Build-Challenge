"""Row-level rules: what we fix, what we distrust, and what we refuse.

Three outcomes, on purpose:
  fix      the meaning is certain and only the format changes ("$144,000.0" -> 144000)
  distrust the value is missing or cannot be right, so it is set aside, never "corrected"
  reject   the row has no usable address, so it cannot be tied to a house
"""

import re
from collections import Counter
from datetime import date
from difflib import SequenceMatcher

from .types import Note, Row

# Rule id -> (plain-English name, what happens). Shown as-is on the Rules page.
RULES = {
    "trim_case": ("Tidy spacing and capitals", "Fixed automatically"),
    "street_suffix": ("Shorten street words (Street to St)", "Fixed automatically"),
    "city_spelling": ("Correct a city nickname or misspelling", "Fixed automatically"),
    "number_format": ("Remove $, commas and units from numbers", "Fixed automatically"),
    "zip_plus4": ("Shorten ZIP+4 to five digits", "Fixed automatically"),
    "zip_leading_zero": ("Restore a leading zero lost by a spreadsheet", "Fixed automatically"),
    "label": ("Use one name for each source, status and type", "Fixed automatically"),
    "date_format": ("Convert dates to YYYY-MM-DD", "Fixed automatically"),
    "date_convention": ("Read an ambiguous date the way the rest of the file is written",
                        "Fixed automatically, only if the file is consistent"),
    "missing": ("Value is missing", "Filled from a matching row, or asked"),
    "bad_zip": ("ZIP is cut short or not in that state", "Filled from a matching row, or asked"),
    "impossible": ("Number cannot be real", "Set aside, then filled from a matching row, or asked"),
    "suspicious_price": ("Price is far from the after-repair value",
                         "Set aside until another row or a person confirms it"),
    "unreadable": ("Value cannot be understood", "Set aside"),
    "ambiguous_date": ("Date could be read two ways", "Left blank and noted"),
    "future_date": ("Listing date is in the future", "Left blank and noted"),
}

# Limits a person can read and argue with. (lowest, highest) believable value.
LIMITS = {
    "beds": (0, 20), "baths": (0.5, 20), "sqft": (300, 15_000), "year_built": (1800, None),
    "lot_sqft": (300, 5_000_000), "list_price": (10_000, 5_000_000),
    "arv_estimate": (10_000, 10_000_000), "repair_estimate": (0, 2_000_000),
    "rent_estimate_monthly": (100, 50_000), "days_listed": (0, 3650),
}
PRICE_TO_ARV = (0.25, 1.5)      # outside this, a digit has probably been lost or added
MIN_DATE_EVIDENCE = 5           # unambiguous dates needed before trusting a file's convention
CITY_MATCH = 0.85               # how alike two spellings must be

HEADER_ALIASES = {
    "street": "address", "street_address": "address", "property_address": "address",
    "zip_code": "zip", "zipcode": "zip", "postal_code": "zip", "type": "property_type",
    "bedrooms": "beds", "bed": "beds", "bathrooms": "baths", "bath": "baths",
    "square_feet": "sqft", "sq_ft": "sqft", "square_footage": "sqft", "lot_size": "lot_sqft",
    "price": "list_price", "asking_price": "list_price", "arv": "arv_estimate",
    "repairs": "repair_estimate", "repair_cost": "repair_estimate", "rent": "rent_estimate_monthly",
    "rent_estimate": "rent_estimate_monthly", "dom": "days_listed", "days_on_market": "days_listed",
    "date_listed": "listed_date", "list_date": "listed_date", "data_source": "source",
}
REQUIRED = ["address", "city", "state", "list_price"]

SUFFIXES = {
    "street": "St", "st": "St", "avenue": "Ave", "ave": "Ave", "av": "Ave", "drive": "Dr", "dr": "Dr",
    "lane": "Ln", "ln": "Ln", "court": "Ct", "ct": "Ct", "boulevard": "Blvd", "blvd": "Blvd",
    "road": "Rd", "rd": "Rd", "place": "Pl", "pl": "Pl", "circle": "Cir", "cir": "Cir",
    "terrace": "Ter", "ter": "Ter", "parkway": "Pkwy", "pkwy": "Pkwy", "highway": "Hwy", "hwy": "Hwy",
    "trail": "Trl", "trl": "Trl", "way": "Way",
}
DIRECTIONS = {"n", "s", "e", "w", "ne", "nw", "se", "sw"}
UNIT_WORDS = {"apt", "unit", "suite", "ste", "#"}

CITY_NICKNAMES = {
    "ft worth": "Fort Worth", "ft. worth": "Fort Worth", "kc": "Kansas City", "k.c.": "Kansas City",
    "indy": "Indianapolis", "atl": "Atlanta", "htx": "Houston",
}
KNOWN_CITIES = {
    "TX": ["Dallas", "Fort Worth", "Houston", "Austin", "San Antonio", "Arlington", "Plano", "Denton"],
    "GA": ["Atlanta"], "MO": ["Kansas City", "Saint Louis"], "TN": ["Memphis", "Nashville"],
    "IN": ["Indianapolis"],
}
STATE_NAMES = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR", "california": "CA",
    "colorado": "CO", "connecticut": "CT", "delaware": "DE", "district of columbia": "DC",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID", "illinois": "IL",
    "indiana": "IN", "iowa": "IA", "kansas": "KS", "kentucky": "KY", "louisiana": "LA",
    "maine": "ME", "maryland": "MD", "massachusetts": "MA", "michigan": "MI", "minnesota": "MN",
    "mississippi": "MS", "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK", "oregon": "OR",
    "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC", "south dakota": "SD",
    "tennessee": "TN", "texas": "TX", "utah": "UT", "vermont": "VT", "virginia": "VA",
    "washington": "WA", "west virginia": "WV", "wisconsin": "WI", "wyoming": "WY",
}
STATES = set(STATE_NAMES.values())
# First digits of the ZIP codes used in the states this company's feeds cover today.
# A state that is not listed is simply not checked.
ZIP_PREFIXES = {"TX": ("75", "76", "77", "78", "79", "885"), "GA": ("30", "31", "398", "399"),
                "MO": ("63", "64", "65"), "TN": ("37", "38"), "IN": ("46", "47")}
LEADING_ZERO_STATES = {"CT", "MA", "ME", "NH", "NJ", "RI", "VT"}

LABEL_VALUES = {
    "source": {"legacy": "Legacy System", "legacy system": "Legacy System",
               "county records": "County Records", "county": "County Records",
               "partner feed": "Partner Feed", "partner": "Partner Feed",
               "agent spreadsheet": "Agent Spreadsheet", "agent listing": "Agent Spreadsheet",
               "manual entry": "Manual Entry", "manual": "Manual Entry"},
    "status": {"new": "New", "active": "Active", "pending": "Pending", "sold": "Sold"},
    "property_type": {"single family": "Single Family", "sfr": "Single Family", "single-family": "Single Family",
                      "duplex": "Duplex", "townhouse": "Townhouse", "townhome": "Townhouse"},
}


def squash(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def normalize_header(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (name or "").strip().lower()).strip("_")
    return HEADER_ALIASES.get(slug, slug)


# --- one cleaner per kind of value -----------------------------------------------------

def clean_address(text: str) -> tuple[str | None, str]:
    """Return (standard address, rule used). None means there is no usable street address."""
    tidy = squash(text).replace(",", " ").replace(".", " ")
    words = squash(tidy.replace("#", " # ")).split()
    if len(words) < 2 or not re.match(r"\d", words[0]):
        return None, "unreadable"
    unit_at = next((i for i, w in enumerate(words) if w.lower() in UNIT_WORDS and i > 1), len(words))
    street, unit = words[:unit_at], words[unit_at:]
    out, rule = [street[0].upper()], "trim_case"
    for position, word in enumerate(street[1:], start=1):
        low = word.lower()
        last = position == len(street) - 1 or all(w.lower() in DIRECTIONS for w in street[position + 1:])
        if low in DIRECTIONS:
            out.append(low.upper())
        elif last and position > 1 and low in SUFFIXES:
            out.append(SUFFIXES[low])
            if low != SUFFIXES[low].lower():
                rule = "street_suffix"
        else:
            out.append(low.capitalize())
    if len(unit) > 1:
        out.append("Unit " + " ".join(w.upper() for w in unit if w.lower() not in UNIT_WORDS))
    return " ".join(out), rule


def clean_state(text: str) -> str | None:
    tidy = squash(text).replace(".", "")
    code = STATE_NAMES.get(tidy.lower(), tidy.upper())
    return code if code in STATES else None


def clean_city(text: str, state: str | None, common: Counter) -> tuple[str | None, str]:
    """Correct a city only toward a known city, or one far more common in the same file."""
    tidy = squash(text)
    if not re.search(r"[A-Za-z]", tidy):
        return None, "missing"
    low = tidy.lower()
    if low in CITY_NICKNAMES:
        return CITY_NICKNAMES[low], "city_spelling"
    name = tidy.title()
    known = KNOWN_CITIES.get(state, [])
    if name in known:
        return name, "trim_case"
    seen = common[(state, name)]
    candidates = known + [c for (s, c), n in common.items() if s == state and c != name and n >= 3 * max(seen, 1)]
    best = max(candidates, key=lambda c: SequenceMatcher(None, c.lower(), low).ratio(), default=None)
    if best and SequenceMatcher(None, best.lower(), low).ratio() >= CITY_MATCH:
        return best, "city_spelling"
    return name, "trim_case"


def clean_zip(text: str, state: str | None) -> tuple[str | None, str, str]:
    """Return (zip, rule, reason)."""
    tidy = re.sub(r"\.0$", "", squash(text))
    if not tidy:
        return None, "missing", "No ZIP was given."
    if re.fullmatch(r"\d{5}-?\d{4}", tidy):
        tidy, rule = tidy[:5], "zip_plus4"
    elif re.fullmatch(r"\d{4}", tidy) and state in LEADING_ZERO_STATES:
        tidy, rule = "0" + tidy, "zip_leading_zero"
    else:
        rule = "trim_case"
    if not re.fullmatch(r"\d{5}", tidy):
        return None, "bad_zip", f"“{tidy}” is not a five-digit ZIP."
    allowed = ZIP_PREFIXES.get(state)
    if allowed and not tidy.startswith(allowed):
        return None, "bad_zip", f"{tidy} is not a ZIP in {state}."
    return tidy, rule, ""


def clean_number(name: str, text: str, today: date) -> tuple[float | int | None, str, str]:
    """Return (number, rule, reason)."""
    tidy = squash(text)
    if not tidy or tidy.lower() in {"n/a", "na", "null", "none", "unknown", "-", "tbd"}:
        return None, "missing", "No value was given."
    bare = re.sub(r"(?i)\s*(sq\.?\s*ft\.?|sqft|square feet|sf|usd|beds?|baths?|days?)$", "", tidy)
    bare = bare.replace("$", "").replace(",", "").strip()
    thousands = re.fullmatch(r"(\d+(?:\.\d+)?)[kK]", bare)
    if thousands:
        bare = str(float(thousands[1]) * 1000)
    if not re.fullmatch(r"-?\d+(\.\d+)?", bare):
        return None, "unreadable", f"“{tidy}” is not a number."
    number = float(bare)
    low, high = LIMITS[name]
    high = today.year + 1 if name == "year_built" else high
    if name == "baths" and number * 4 != int(number * 4):
        return None, "impossible", f"{number:g} is not a bath count."
    if name != "baths" and name in {"beds", "year_built", "days_listed"} and number != int(number):
        return None, "impossible", f"{number:g} should be a whole number."
    if number < low or number > high:
        return None, "impossible", f"{number:,.0f} is outside the believable range ({low:,} to {high:,})."
    number = int(number) if number == int(number) else number
    return number, "number_format", ""


def read_date(text: str, conventions: dict[str, str]) -> tuple[date | None, str, str]:
    """Return (date, rule, reason). `conventions` says how this file writes dates."""
    tidy = squash(text)
    if not tidy:
        return None, "missing", "No date was given."
    tidy = re.split(r"[T ]", tidy)[0]
    iso = re.fullmatch(r"(\d{4})[-/](\d{1,2})[-/](\d{1,2})", tidy)
    loose = re.fullmatch(r"(\d{1,2})([-/])(\d{1,2})\2(\d{4})", tidy)
    rule = "date_format"
    try:
        if iso:
            return date(int(iso[1]), int(iso[2]), int(iso[3])), rule, ""
        if loose:
            first, second, year = int(loose[1]), int(loose[3]), int(loose[4])
            if first > 12:
                order = "day_first"
            elif second > 12 or first == second:
                order = "month_first"
            else:
                order, rule = conventions.get(loose[2], ""), "date_convention"
            if not order:
                return None, "ambiguous_date", f"“{tidy}” could be read as day-month or month-day."
            day, month = (first, second) if order == "day_first" else (second, first)
            reason = ""
            if rule == "date_convention":
                reason = f"Every clear “{loose[2]}” date in this file is written {order.replace('_', ' ')}."
            return date(year, month, day), rule, reason
    except ValueError:
        pass
    return None, "unreadable", f"“{tidy}” is not a date."


def date_conventions(texts: list[str]) -> dict[str, str]:
    """Learn how a file writes dates from its unambiguous ones. Mixed evidence teaches nothing."""
    votes = {"-": Counter(), "/": Counter()}
    for text in texts:
        found = re.fullmatch(r"(\d{1,2})([-/])(\d{1,2})\2\d{4}", squash(text))
        if found and int(found[1]) > 12:
            votes[found[2]]["day_first"] += 1
        elif found and int(found[3]) > 12:
            votes[found[2]]["month_first"] += 1
    return {mark: next(iter(c)) for mark, c in votes.items()
            if len(c) == 1 and sum(c.values()) >= MIN_DATE_EVIDENCE}


# --- a whole file ------------------------------------------------------------------------

def clean_rows(import_id: int, raw_rows: list[tuple[int, dict]], today: date) -> list[Row]:
    """Clean every row of one import. Rows are judged together because the file itself is evidence."""
    common = Counter()
    for _, raw in raw_rows:
        city, state = squash(raw.get("city")).title(), clean_state(raw.get("state", ""))
        if city:
            common[(state, city)] += 1
    conventions = date_conventions([raw.get("listed_date", "") for _, raw in raw_rows])
    return [clean_row(import_id, n, raw, common, conventions, today) for n, raw in raw_rows]


def clean_row(import_id, number, raw, common, conventions, today) -> Row:
    row = Row(import_id, number, raw)

    def keep(name, value, rule, reason=""):
        row.clean[name] = value
        before = str(raw.get(name) or "")
        if before != str(value):
            row.fixes.append(Note(name, rule, before, value, reason or RULES[rule][0] + "."))

    def distrust(name, rule, reason):
        row.clean[name] = None
        row.problems.append(Note(name, rule, str(raw.get(name) or ""), None, reason))

    source = squash(raw.get("source")).replace("_", " ")
    row.source = LABEL_VALUES["source"].get(source.lower(), source.title() or "Unknown")
    if source:
        keep("source", row.source, "label")

    address, rule = clean_address(raw.get("address", ""))
    state = clean_state(raw.get("state", ""))
    city, city_rule = clean_city(raw.get("city", ""), state, common)
    for name, value in (("address", address), ("city", city), ("state", state)):
        if not value:
            row.rejected = f"No usable {name}, so this row cannot be tied to a house."
            distrust(name, "unreadable" if raw.get(name) else "missing", row.rejected)
            return row
    keep("address", address, rule)
    keep("city", city, city_rule)
    keep("state", state, "trim_case")

    zip_code, rule, reason = clean_zip(raw.get("zip", ""), state)
    keep("zip", zip_code, rule) if zip_code else distrust("zip", rule, reason)

    for name in ("property_type", "status"):
        text = squash(raw.get(name))
        value = LABEL_VALUES[name].get(text.lower())
        if value:
            keep(name, value, "label")
        else:
            distrust(name, "unreadable" if text else "missing",
                     f"“{text}” is not a value we recognise." if text else "No value was given.")

    for name in LIMITS:
        value, rule, reason = clean_number(name, raw.get(name, ""), today)
        keep(name, value, rule) if value is not None else distrust(name, rule, reason)

    price, arv = row.clean["list_price"], row.clean["arv_estimate"]
    if price and arv and not PRICE_TO_ARV[0] <= price / arv <= PRICE_TO_ARV[1]:
        row.fixes = [f for f in row.fixes if f.field != "list_price"]
        distrust("list_price", "suspicious_price",
                 f"${price:,} is {price / arv:.0%} of the ${arv:,} after-repair value.")

    listed, rule, reason = read_date(raw.get("listed_date", ""), conventions)
    if listed and listed > today:
        listed, rule, reason = None, "future_date", f"{listed} is after the import date."
    keep("listed_date", listed.isoformat(), rule, reason) if listed else distrust("listed_date", rule, reason)
    return row


def clean_answer(name: str, text: str, state: str, today: date):
    """Check a value a person typed with the same rules as a file. Returns (value, problem)."""
    if name == "zip":
        value, _, reason = clean_zip(text, state)
    elif name in LIMITS:
        value, _, reason = clean_number(name, text, today)
    else:
        value = LABEL_VALUES.get(name, {}).get(squash(text).lower())
        reason = "" if value else f"“{squash(text)}” is not a value we recognise."
    return value, reason
