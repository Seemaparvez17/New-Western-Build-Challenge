"""Merging, disagreement, look-alikes and human decisions."""

from app.engine.houses import build, quality
from app.engine.types import HOUSE_FIELDS


def value_decision(house, field, action, value, evidence=(), import_id=1):
    return {"kind": "value", "action": action, "house_key": house, "field": field, "value": value,
            "evidence": list(evidence), "import_id": import_id, "actor": "Kiki"}


OAK, ELM = "12 Oak St, Dallas, TX", "99 Elm Ave, Dallas, TX"
OTHER = {"address": "99 Elm Ave", "lot_sqft": "7100", "year_built": "1960"}


def test_same_address_in_different_spellings_is_one_house(clean):
    result = build(clean({}, {"address": "12 OAK STREET", "city": "dallas "}), [])
    assert [len(h.rows) for h in result.houses] == [2]


def test_same_street_in_another_city_or_unit_stays_separate(clean):
    rows = clean({}, {"city": "Houston", "zip": "77002"}, {"address": "12 Oak St Unit 4", "lot_sqft": "900"})
    result = build(rows, [])
    assert len(result.houses) == 3 and not result.issues


def test_a_blank_is_filled_only_from_the_same_house(clean):
    house, = build(clean({"beds": ""}, {}), []).houses
    assert house.values["beds"] == 3 and house.status == "ready"
    assert any(c.rule == "fill_from_match" and c.field == "beds" for c in house.changes)


def test_price_disagreement_goes_to_a_person_and_holds_the_house(clean):
    house, = build(clean({}, {"list_price": "210000"}), []).houses
    assert house.status == "held" and house.values["list_price"] is None


def test_other_disagreements_use_the_majority_then_the_trusted_source(clean):
    house, = build(clean({"beds": "4"}, {}, {}), []).houses
    assert house.values["beds"] == 3
    house, = build(clean({"beds": "4", "source": "county_records"}, {}), []).houses
    assert house.values["beds"] == 4


def test_lookalikes_are_asked_about_and_never_merged_by_a_rule(clean):
    result = build(clean({}, {"address": "99 Elm Ave"}), [])
    assert len(result.houses) == 2
    assert [i.kind for i in result.issues] == ["same_house"]


def test_street_typo_is_asked_about(clean):
    result = build(clean({"address": "8302 Ash Ave"}, OTHER | {"address": "8302 Ahs Ave", "rent_estimate_monthly": "1500"}), [])
    assert [i.kind for i in result.issues] == ["same_house"]


def test_merge_and_separate_decisions(clean):
    rows = clean({}, {"address": "99 Elm Ave", "beds": ""})
    merge = {"kind": "same_house", "action": "merge", "keys": [OAK, ELM], "into": OAK, "actor": "Kiki"}
    house, = build(rows, [merge]).houses
    assert house.key == OAK and house.aliases == [ELM] and not house.issues
    apart = {"kind": "same_house", "action": "separate", "keys": [OAK, ELM], "actor": "Kiki"}
    result = build(rows, [apart])
    assert len(result.houses) == 2 and all(i.kind == "value" for i in result.issues)


def test_leaving_out_a_decision_undoes_it(clean):
    rows = clean({"list_price": "12"})
    decided = build(rows, [value_decision(OAK, "list_price", "edit", 205000)]).houses[0]
    assert decided.values["list_price"] == 205000 and decided.status == "ready"
    assert build(rows, []).houses[0].status == "held"


def test_rejecting_a_price_leaves_the_house_out(clean):
    house, = build(clean({"list_price": "12"}), [value_decision(OAK, "list_price", "reject", None)]).houses
    assert house.status == "excluded"


def test_a_newer_file_updates_the_price_without_a_question(clean):
    rows = clean({}) + clean({"list_price": "190000"}, import_id=2)
    house, = build(rows, [value_decision(OAK, "list_price", "edit", 205000)]).houses
    assert house.values["list_price"] == 190000 and house.status == "ready"


def test_a_bad_price_in_a_newer_file_does_not_replace_a_good_one(clean):
    house, = build(clean({}) + clean({"list_price": "12"}, import_id=2), []).houses
    assert house.status == "held" and house.issues[0].suggestion == 200000


def test_new_evidence_reopens_a_building_fact(clean):
    decision = value_decision(OAK, "beds", "edit", 3)
    assert not build(clean({"beds": ""}), [decision]).issues
    issue, = build(clean({"beds": ""}) + clean({"beds": "5"}, import_id=2), [decision]).issues
    assert "earlier decision" in issue.title


# --- the challenge file ---------------------------------------------------------------------

def test_messy_file_becomes_120_houses(messy):
    assert len(messy.rows) == 187 and len(messy.houses) == 120
    assert sum(len(h.rows) for h in messy.houses) == 187


def test_messy_file_matches_the_clean_reference(messy, reference):
    """Every value we publish for the 30 reference houses is right. Doubt shows as a blank, never as a wrong value."""
    by_key = {h.key: h for h in messy.houses}
    assert set(reference) <= set(by_key)
    wrong = []
    for key, truth in reference.items():
        for name in HOUSE_FIELDS:
            if name == "listed_date":           # not in the reference file
                continue
            ours = by_key[key].values[name]
            theirs = truth[name] if name in ("zip", "property_type", "status") else float(truth[name])
            if ours is not None and ours != theirs:
                wrong.append((key, name, ours, theirs))
    assert wrong == []


def test_quality_score_ignores_formatting_but_not_bad_values(clean):
    assert quality(clean({"list_price": "$200,000", "city": "DALLAS"})) == 100
    assert quality(clean({"zip": "", "beds": ""})) == 75
