"""Write data/followup-feed.csv: a later delivery with mistakes the first file did not have.

The seed is fixed, so the file is the same every time. Run: python scripts/make_followup.py
"""

import csv
import random
from pathlib import Path

DATA = Path(__file__).parent.parent / "data"
SOURCES = ["Partner Feed", "county_records", "agent spreadsheet", "LEGACY", "manual entry"]
HEADER = ["Record ID", "Street Address", "City", "State", "Zip Code", "Type", "Bedrooms", "Bathrooms", "Square Feet",
          "Year Built", "Lot Size", "Asking Price", "ARV", "Repairs", "Rent", "DOM", "Status", "Data Source",
          "Date Listed", "Agent Notes"]


def main():
    pick = random.Random(7)
    houses = list(csv.DictReader(open(DATA / "properties.csv")))
    rows = []
    for number, house in enumerate(pick.sample(houses, 24) + pick.sample(houses, 12)):
        price = int(float(house["list_price"]))
        if number % 4 == 0:
            price = round(price * 0.95, -3)                 # a genuine price cut
        rows.append([f"F{number + 1:03}", house["address"], house["city"], house["state"], house["zip"],
                     house["property_type"], house["beds"], house["baths"], house["sqft"], house["year_built"],
                     house["lot_sqft"], price, int(float(house["arv_estimate"])), int(float(house["repair_estimate"])),
                     int(float(house["rent_estimate_monthly"])), int(house["days_listed"]) + 7, house["status"],
                     SOURCES[number % 5], f"12/{pick.randint(1, 20)}/2026", ""])

    def by_source(name):
        return [r for r in rows if r[17] == name]

    for row in by_source("manual entry"):                   # this source got worse
        row[6] = row[7] = "N/A"
        row[4] = row[4][:3]
    for row in by_source("agent spreadsheet"):
        row[11] = f"${row[11] // 1000}K"
        row[3] = {"TX": "Texas", "GA": "Georgia", "MO": "Missouri", "TN": "Tennessee", "IN": "Indiana"}[row[3]]
    legacy = by_source("LEGACY")
    legacy[0][11] = legacy[0][11] // 10                     # a lost zero: believable alone, not beside the ARV
    legacy[1][2] = {"Houston": "Huoston", "Dallas": "Dalas", "Atlanta": "Atlnta", "Memphis": "Memfis",
                    "Fort Worth": "Fort Wroth", "Kansas City": "Kansas Ciyt",
                    "Indianapolis": "Indianapols"}[legacy[1][2]]
    typo = list(rows[0])
    typo[0], typo[1] = "F900", "8302 Ahs Ave"               # near-duplicate of 8302 Ash Ave
    typo[2:5] = ["Memphis", "TN", "38174"]
    rows += [
        typo,
        ["F901", "410 Cypress Rd Apt 2", "Dallas", "TX", "75201", "Townhouse", 2, 2, 1200, 2004, 1500, 210000, 280000,
         18000, 2100, 3, "New", "Partner Feed", "12/18/2026", ""],
        ["F902", "410 Cypress Road #3", "Dallas", "TX", "75201", "Townhouse", 2, 2, 1210, 2004, 1500, 214000, 284000,
         18000, 2100, 3, "New", "Partner Feed", "12/18/2026", ""],
        ["F903", "", "Houston", "TX", "77002", "Single Family", 3, 2, 1500, 1990, 6000, 199000, 260000, 20000, 1900, 9,
         "New", "manual entry", "12/01/2026", "call owner for address"],
        ["F904", "77 Harbor St", "Fort Worth", "TX", "30301", "Duplex", 4, 2, 2100, 1985, 7000, 240000, 330000, 25000,
         2600, 12, "Active", "manual entry", "12/02/2026", "=HYPERLINK(\"http://example.com\")"],
    ]
    with open(DATA / "followup-feed.csv", "w", newline="") as out:
        csv.writer(out).writerows([HEADER, *rows])


if __name__ == "__main__":
    main()
