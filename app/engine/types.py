"""The small set of data shapes shared by the cleaning engine.

The engine is pure: rows and human decisions go in, houses and open questions
come out. It never touches the database, which is what makes it easy to test.
"""

from dataclasses import dataclass, field
from typing import Any

# Facts about the building. They rarely change, so every import counts.
PHYSICAL_FIELDS = ["zip", "property_type", "beds", "baths", "sqft", "year_built", "lot_sqft"]
# Facts about the listing. They change weekly, so only the newest import counts.
MARKET_FIELDS = [
    "list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly",
    "days_listed", "status", "listed_date",
]
HOUSE_FIELDS = PHYSICAL_FIELDS + MARKET_FIELDS
ALL_FIELDS = ["address", "city", "state"] + HOUSE_FIELDS

LABELS = {
    "address": "Address", "city": "City", "state": "State", "zip": "ZIP",
    "property_type": "Type", "beds": "Beds", "baths": "Baths", "sqft": "Square feet",
    "year_built": "Year built", "lot_sqft": "Lot size", "list_price": "List price",
    "arv_estimate": "After-repair value (estimate)", "repair_estimate": "Repairs (estimate)",
    "rent_estimate_monthly": "Monthly rent (estimate)", "days_listed": "Days listed",
    "status": "Status", "listed_date": "Listed date", "source": "Source",
}


@dataclass
class Note:
    """One thing a rule did to, or noticed about, one value in one row."""
    field: str
    rule: str
    before: str
    after: Any
    reason: str


@dataclass
class Row:
    """One line of an uploaded file, with the original kept beside the cleaned copy."""
    import_id: int
    number: int
    raw: dict[str, str]
    clean: dict[str, Any] = field(default_factory=dict)
    source: str = "Unknown"
    fixes: list[Note] = field(default_factory=list)      # changed, meaning preserved
    problems: list[Note] = field(default_factory=list)   # value could not be trusted
    rejected: str | None = None                          # why the whole row is unusable

    @property
    def label(self) -> str:
        return self.raw.get("record_id") or f"row {self.number}"

    def problem_for(self, name: str) -> Note | None:
        return next((p for p in self.problems if p.field == name), None)


@dataclass
class Change:
    """One line in a house's history."""
    field: str
    before: str
    after: Any
    rule: str
    actor: str
    reason: str
    at: Any = None
    origin: str = ""


@dataclass
class Issue:
    """A question only a person should answer."""
    key: str
    kind: str                    # "value" or "same_house"
    house_key: str
    field: str
    title: str
    why: str
    suggestion: Any = None
    suggestion_why: str = ""
    evidence: list[dict] = field(default_factory=list)
    blocks: bool = False         # True keeps the house out of the clean file


@dataclass
class House:
    key: str
    id: str
    address: str
    city: str
    state: str
    values: dict[str, Any] = field(default_factory=dict)
    rows: list[Row] = field(default_factory=list)
    changes: list[Change] = field(default_factory=list)
    issues: list[Issue] = field(default_factory=list)
    aliases: list[str] = field(default_factory=list)
    excluded: str | None = None

    @property
    def status(self) -> str:
        if self.excluded:
            return "excluded"
        if any(i.blocks for i in self.issues):
            return "held"
        return "gaps" if self.issues else "ready"

    @property
    def sources(self) -> list[str]:
        return sorted({r.source for r in self.rows})
