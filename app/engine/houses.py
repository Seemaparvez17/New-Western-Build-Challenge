"""Turn cleaned rows plus human decisions into houses, histories and open questions.

Clean data is never edited in place. It is rebuilt from the untouched rows and the
recorded decisions every time, so undoing an import or a decision is just leaving it out.
"""

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from itertools import combinations

from .rules import RULES
from .types import HOUSE_FIELDS, LABELS, MARKET_FIELDS, PHYSICAL_FIELDS, Change, House, Issue, Row

# When sources disagree and there is no majority, the earlier source in the list wins.
# County offices measure buildings. The people selling a house know its price.
TRUST_PHYSICAL = ["County Records", "Partner Feed", "Agent Spreadsheet", "Legacy System", "Manual Entry"]
TRUST_MARKET = ["Partner Feed", "Agent Spreadsheet", "Manual Entry", "County Records", "Legacy System"]

# A blank here is worth a person's time. Blanks elsewhere are only noted.
ASK_IF_BLANK = PHYSICAL_FIELDS + ["list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly"]
# Without a believable price a listing is useless, so it stays out of the clean file.
BLOCKING = {"list_price"}
# Two addresses matching on all of these, to the exact dollar and square foot, look like one house.
FINGERPRINT = ["lot_sqft", "year_built", "arv_estimate", "rent_estimate_monthly"]
STREET_MATCH = 0.8


@dataclass
class Result:
    houses: list[House]
    issues: list[Issue]
    rows: list[Row]
    by_id: dict[str, House] = field(default_factory=dict)

    def issue(self, key: str) -> Issue | None:
        return next((i for i in self.issues if i.key == key), None)


def short_id(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:10]


def house_key(clean: dict) -> str:
    return f"{clean['address']}, {clean['city']}, {clean['state']}"


def show(name: str, value) -> str:
    """Format a value the way people read it."""
    if value is None or value == "":
        return "blank"
    if name in {"list_price", "arv_estimate", "repair_estimate", "rent_estimate_monthly"}:
        return f"${float(value):,.0f}"
    if name in {"sqft", "lot_sqft"}:
        return f"{float(value):,.0f}"
    return str(value)


def build(rows: list[Row], decisions: list[dict], import_dates: dict | None = None) -> Result:
    """The whole engine. `decisions` are active human decisions, oldest first."""
    import_dates = import_dates or {}
    merged_into = _merges(decisions)
    groups: dict[str, list[Row]] = defaultdict(list)
    for row in rows:
        if not row.rejected:
            key = house_key(row.clean)
            groups[merged_into.get(key, key)].append(row)

    houses = [_make_house(key, members, merged_into, import_dates) for key, members in groups.items()]
    pending: dict[tuple, Issue] = {}
    for house in houses:
        for name in HOUSE_FIELDS:
            issue = _resolve(house, name)
            if issue:
                pending[(house.key, name)] = issue

    lookalikes = _find_lookalikes(houses, decisions)
    _suggest_from_lookalikes(houses, pending, lookalikes)
    _apply_value_decisions(houses, pending, decisions, merged_into)
    _record_merges(houses, decisions)

    by_key = {h.key: h for h in houses}
    for (key, _), issue in pending.items():
        by_key[key].issues.append(issue)
    group_issues = [_lookalike_issue(group) for group in lookalikes]
    for issue in group_issues:
        for member in issue.evidence:
            by_key[member["key"]].issues.append(issue)

    houses.sort(key=lambda h: (h.state, h.city, h.address))
    issues = sorted(pending.values(), key=lambda i: (not i.blocks, i.house_key, HOUSE_FIELDS.index(i.field)))
    return Result(houses, issues + group_issues, rows, {h.id: h for h in houses})


# --- building one house --------------------------------------------------------------------

def _make_house(key, members, merged_into, import_dates) -> House:
    members.sort(key=lambda r: (r.import_id, r.number))
    own = next((r for r in members if house_key(r.clean) == key), None)
    parts = own.clean if own else dict(zip(("address", "city", "state"), key.rsplit(", ", 2)))
    house = House(key, short_id(key), parts["address"], parts["city"], parts["state"], rows=members)
    house.aliases = sorted(k for k, main in merged_into.items() if main == key)
    for row in members:
        for note in row.fixes + row.problems:
            house.changes.append(Change(note.field, note.before, note.after, note.rule, "Rule", note.reason,
                                        import_dates.get(row.import_id), f"{row.label}, {row.source}"))
    if len(members) > 1:
        house.changes.append(Change(
            "address", f"{len(members)} rows", "1 house", "merge_rows", "Rule",
            "These rows have the same address, city and state after tidying."
            if not house.aliases else "These rows share an address, or a person confirmed they are one house.",
            import_dates.get(members[-1].import_id)))
    return house


def _resolve(house: House, name: str) -> Issue | None:
    """Pick one value for a field, or explain why a person must."""
    rows = house.rows
    if name in MARKET_FIELDS:       # last week's price is history, not a disagreement
        newest = max(r.import_id for r in rows)
        rows = [r for r in rows if r.import_id == newest]
    votes = [(r.clean.get(name), r) for r in rows if r.clean.get(name) is not None]
    choices = Counter(value for value, _ in votes)
    evidence = [{"row": r.label, "source": r.source, "received": r.raw.get(name) or "",
                 "value": r.clean.get(name),
                 "reason": (r.problem_for(name).reason if r.problem_for(name) else "")} for r in rows]

    if not choices:
        house.values[name] = None
        if name not in ASK_IF_BLANK:
            return None
        issue = _blank_issue(house, name, rows, evidence)
        older = [r for r in house.rows if r.clean.get(name) is not None]
        if older and issue.suggestion is None:
            issue.suggestion = older[-1].clean[name]
            issue.suggestion_why = "This is the value from the previous import."
        return issue

    if len(choices) > 1 and name in BLOCKING:
        best, why = _preferred(votes, name)
        house.values[name] = None
        listed = " and ".join(show(name, v) for v in sorted(choices))
        return Issue(f"value:{house.id}:{name}", "value", house.key, name,
                     f"Sources disagree on the {LABELS[name].lower()}",
                     f"The rows for this house say {listed}.", best, why, evidence, True)

    value, why = _preferred(votes, name)
    house.values[name] = value
    if len(choices) > 1:
        others = ", ".join(show(name, v) for v in choices if v != value)
        house.changes.append(Change(name, others, value, "choose_source", "Rule", why))
    elif len(votes) < len(rows):
        giver = votes[0][1]
        house.changes.append(Change(name, "blank or unusable in another row", value, "fill_from_match", "Rule",
                                    f"Filled from {giver.label} ({giver.source}), the same house."))
    return None


def _blank_issue(house, name, rows, evidence) -> Issue:
    problems = [p for r in rows if (p := r.problem_for(name))]
    doubtful = next((p for p in problems if p.rule == "suspicious_price"), None)
    real = next((p for p in problems if p.rule != "missing"), None)
    label = LABELS[name].lower() if name != "zip" else "ZIP"
    title = f"No usable {label}" if real else f"Missing {label}"
    issue = Issue(f"value:{house.id}:{name}", "value", house.key, name, title,
                  (doubtful or real or problems[0]).reason if problems else "No row gives this value.",
                  evidence=evidence, blocks=name in BLOCKING)
    if doubtful:
        number = re.sub(r"[^\d.]", "", doubtful.before)
        issue.suggestion = int(float(number)) if number else None
        issue.suggestion_why = "This is the value received. Approve it only if you have checked it is real."
    return issue


def _preferred(votes, name):
    """Most rows wins. A tie goes to the source most likely to know."""
    counts = Counter(value for value, _ in votes)
    top = max(counts.values())
    leaders = [value for value, n in counts.items() if n == top]
    if len(leaders) == 1 and len(counts) > 1:
        return leaders[0], f"{top} of {len(votes)} rows agree on this value."
    order = TRUST_MARKET if name in MARKET_FIELDS else TRUST_PHYSICAL
    rank = {source: i for i, source in enumerate(order)}
    value, row = min((v for v in votes if v[0] in leaders), key=lambda v: rank.get(v[1].source, len(order)))
    kind = "listing details" if name in MARKET_FIELDS else "building facts"
    return value, f"No majority, so we use {row.source}, the most trusted source here for {kind}."


# --- different addresses that may be one house -------------------------------------------------

def _street_parts(address: str) -> tuple[str, str]:
    number, _, street = address.partition(" ")
    return number, street.lower()


def _same_house_reason(a: House, b: House) -> str | None:
    if (a.city, a.state) != (b.city, b.state):
        return None
    if all(a.values[f] is not None and a.values[f] == b.values[f] for f in FINGERPRINT):
        return "same lot size, year built, after-repair value and rent"
    (number_a, street_a), (number_b, street_b) = _street_parts(a.address), _street_parts(b.address)
    if number_a == number_b and "unit" not in street_a + street_b \
            and SequenceMatcher(None, street_a, street_b).ratio() >= STREET_MATCH:
        return "same house number and a nearly identical street name"
    return None


def _find_lookalikes(houses, decisions) -> list[dict]:
    kept_apart = [set(d["keys"]) for d in decisions if d["kind"] == "same_house" and d["action"] == "separate"]
    # Compare only houses that share a lot-and-year or a house number, not every pair.
    buckets = defaultdict(list)
    for house in houses:
        place = (house.city, house.state)
        buckets[(place, "number", _street_parts(house.address)[0])].append(house)
        if house.values["lot_sqft"]:
            buckets[(place, "lot", house.values["lot_sqft"], house.values["year_built"])].append(house)

    parent = {h.key: h.key for h in houses}

    def root(key):
        while parent[key] != key:
            key = parent[key]
        return key

    reasons = {}
    for bucket in buckets.values():
        for a, b in combinations(bucket, 2):
            if any(a.key in s and b.key in s for s in kept_apart):
                continue
            reason = _same_house_reason(a, b)
            if reason:
                parent[root(a.key)] = root(b.key)
                reasons[a.key] = reasons[b.key] = reason
    groups = defaultdict(list)
    for house in houses:
        if house.key in reasons:
            groups[root(house.key)].append(house)
    found = [{"houses": sorted(g, key=lambda h: (-len(h.rows), h.address)), "reason": reasons[g[0].key]}
             for g in groups.values()]
    return sorted(found, key=lambda g: g["houses"][0].key)


def _lookalike_issue(group) -> Issue:
    houses = group["houses"]
    keys = sorted(h.key for h in houses)
    evidence = [{"key": h.key, "id": h.id, "address": h.address, "rows": len(h.rows), "sources": h.sources,
                 "source_ids": sorted({r.raw.get("id") for r in h.rows if r.raw.get("id")}),
                 "values": h.values} for h in houses]
    lead, second = houses[0], houses[1]
    clear = len(lead.rows) > len(second.rows)
    return Issue(f"same:{short_id('|'.join(keys))}", "same_house", lead.key, "address",
                 f"{len(houses)} addresses in {lead.city} may be one house",
                 f"They have the {group['reason']}. The street addresses differ, so we kept them apart.",
                 lead.key if clear else None,
                 f"{lead.address} appears in {len(lead.rows)} rows, more than any other." if clear else "",
                 evidence)


def _suggest_from_lookalikes(houses, pending, lookalikes):
    for group in lookalikes:
        for house in group["houses"]:
            for name in HOUSE_FIELDS:
                issue = pending.get((house.key, name))
                if not issue or issue.suggestion is not None:
                    continue
                offers = {h.values[name] for h in group["houses"] if h.values[name] is not None}
                if len(offers) != 1:
                    continue
                offer = offers.pop()
                received = [re.sub(r"\D", "", e["received"]) for e in issue.evidence]
                if name == "zip" and any(r and not offer.startswith(r) for r in received):
                    continue
                issue.suggestion = offer
                issue.suggestion_why = f"Look-alike addresses in {house.city} all say this. They have the {group['reason']}."


# --- what people decided -----------------------------------------------------------------------

def _merges(decisions) -> dict[str, str]:
    merged = {}
    for d in decisions:
        if d["kind"] == "same_house" and d["action"] == "merge":
            target = merged.get(d["into"], d["into"])
            for key in d["keys"]:
                if key != target:
                    merged[key] = target
            for key, main in list(merged.items()):      # follow chains: A into B, then B into C
                merged[key] = merged.get(main, main)
    return merged


def _record_merges(houses, decisions):
    by_key = {h.key: h for h in houses}
    for d in decisions:
        if d["kind"] != "same_house":
            continue
        for key in ([d["into"]] if d["action"] == "merge" else d["keys"]):
            if key in by_key:
                others = ", ".join(k.split(",")[0] for k in d["keys"] if k != key)
                text = f"Merged with {others}" if d["action"] == "merge" else f"Confirmed as a different house from {others}"
                by_key[key].changes.append(Change("address", "possible same house", text, "decision", d["actor"],
                                                  d.get("note") or "Decided in review.", d.get("at")))


DID = {"approve": "Approved in review.", "edit": "Edited in review.", "reject": "Marked unknown in review."}


def _apply_value_decisions(houses, pending, decisions, merged_into):
    """Apply each decision for as long as the facts behind it still hold.

    A listing fact (price) holds until a newer import mentions the house. A building fact
    holds until a row brings a value the person never saw, and then we ask again.
    """
    by_key = {h.key: h for h in houses}
    latest = {}
    for d in decisions:
        if d["kind"] == "value":
            latest[(merged_into.get(d["house_key"], d["house_key"]), d["field"])] = d
    for (key, name), d in latest.items():
        house = by_key.get(key)
        if not house:
            continue
        if name in MARKET_FIELDS and max(r.import_id for r in house.rows) > d["import_id"]:
            continue
        house.changes.append(Change(name, ", ".join(sorted(d["evidence"])) or "blank", d["value"], "decision",
                                    d["actor"], d.get("note") or DID[d["action"]], d.get("at")))
        known = {str(r.clean[name]) for r in house.rows if r.clean.get(name) is not None}
        unseen = known - set(d["evidence"]) - {str(d["value"])}
        if name in PHYSICAL_FIELDS and unseen:
            pending[(key, name)] = _reopened_issue(house, name, d, unseen)
            continue
        pending.pop((key, name), None)
        house.values[name] = d["value"]
        if d["action"] == "reject" and name in BLOCKING:
            house.excluded = f"{d['actor']} found no trustworthy {LABELS[name].lower()}."


def _reopened_issue(house, name, decision, unseen) -> Issue:
    evidence = [{"row": r.label, "source": r.source, "received": r.raw.get(name) or "",
                 "value": r.clean.get(name), "reason": ""} for r in house.rows]
    newer = ", ".join(show(name, v) for v in sorted(unseen))
    return Issue(f"value:{house.id}:{name}", "value", house.key, name, "New data disagrees with an earlier decision",
                 f"{decision['actor']} chose {show(name, decision['value'])}. Another row says {newer}.",
                 decision["value"], "This is the earlier decision.", evidence, name in BLOCKING)


# --- numbers for the overview --------------------------------------------------------------------

SCORE_FIELDS = ["address", "city", "zip", "beds", "baths", "sqft", "list_price", "listed_date"]


def quality(rows: list[Row]) -> float | None:
    """Share of key values that arrived usable. Formatting alone is never counted against a source."""
    if not rows:
        return None
    good = 0
    for row in rows:
        if row.rejected:
            continue
        misspelled = any(f.rule == "city_spelling" for f in row.fixes)
        good += sum(1 for name in SCORE_FIELDS
                    if row.clean.get(name) is not None and not (name == "city" and misspelled))
    return 100 * good / (len(rows) * len(SCORE_FIELDS))


def unusable(rows: list[Row], houses: list[House]) -> tuple[int, int]:
    """How many key values were missing or wrong on arrival, and how many are still blank now."""
    before = sum(1 for r in rows for n in SCORE_FIELDS if r.clean.get(n) is None)
    after = sum(1 for h in houses for n in SCORE_FIELDS[2:] if h.values.get(n) is None)
    return before, after


def problem_table(result: Result, import_id: int | None = None) -> list[dict]:
    """Count every problem by type and by what became of it."""
    table = defaultdict(lambda: Counter())
    for row in result.rows:
        if row.rejected and (import_id is None or row.import_id == import_id):
            table["rejected_row"]["found"] += 1
            table["rejected_row"]["blank"] += 1
    for house in result.houses:
        open_fields = {i.field for i in house.issues if i.kind == "value"}
        decided = {c.field for c in house.changes if c.rule == "decision"}
        for row in house.rows:
            if import_id is not None and row.import_id != import_id:
                continue
            for note in row.fixes:
                table[note.rule]["found"] += 1
                table[note.rule]["auto"] += 1
            for note in row.problems:
                outcome = ("waiting" if note.field in open_fields else "person" if note.field in decided
                           else "auto" if house.values.get(note.field) is not None else "blank")
                table[note.rule]["found"] += 1
                table[note.rule][outcome] += 1
    names = {rule: name for rule, (name, _) in RULES.items()} | {"rejected_row": "Row has no usable address"}
    lines = [{"rule": rule, "name": names[rule], **{k: c[k] for k in ("found", "auto", "person", "waiting", "blank")}}
             for rule, c in table.items()]
    return sorted(lines, key=lambda line: (-line["waiting"], -line["found"]))
